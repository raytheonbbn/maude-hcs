"""Exercise Iodine send rules with deterministic link delay and loss."""

import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[2]
MODEL = ROOT / "maude_hcs/lib/dns/maude/probabilistic/iodine_dns.maude"
pytestmark = pytest.mark.skipif(not shutil.which("maude"), reason="Maude CLI required")


def run_maude(tmp_path, source):
    scenario = tmp_path / "scheduling.maude"
    scenario.write_text(source)
    binary = Path(shutil.which("maude")).resolve()
    completed = subprocess.run(
        [str(binary), "-no-banner", "-no-advise", "-random-seed=1234", str(scenario)],
        cwd=ROOT, env=dict(os.environ, MAUDE_LIB=str(binary.parent)),
        capture_output=True, text=True, timeout=20,
    )
    output = completed.stdout + completed.stderr
    (tmp_path / "maude.log").write_text(output)
    assert completed.returncode == 0, output
    assert not re.search(r"Warning:|Error:|Advisory:", output), output
    assert "result Config:" in output, output
    final = re.sub(r"\s+", "", output.split("result Config:", 1)[1])
    assert "run(" not in final, final
    return output, final


CASES = {
    "initial": """
      clientActor {0.0, (to client from alice : testPacket)}
    """,
    "fragment": """
      < client : WClient | sentAttrs > {0.0, firstReply}
    """,
    "ping": """
      clientActor {2.0, (to client : pingTimeout(alice, bob))}
    """,
    "retry": """
      < client : WClient | sentAttrs >
      {2.0, (to client : ackTimeout(grabCurrentFragment(sentAttrs)))}
    """,
    "reply": """
      serverActor mkRcvApp(bob, alice, receiver, server)
      {0.0, incomingQuery(false)}
    """,
    "last_reply": """
      serverActor mkRcvApp(bob, alice, receiver, server)
      {0.0, incomingQuery(true)}
    """,
}


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("drop", [0, 1], ids=["deliver", "drop"])
@pytest.mark.parametrize("udp", [False, True], ids=["plain", "udp"])
def test_one_send_preserves_delay_and_loss(tmp_path, case, drop, udp):
    """Inspect actual rule output before the scheduler consumes the message.

    Plain sends must add link delay to local delay. UDP sends leave link delay
    to the transport, but still use loss settings for the unwrapped addresses.
    Both ordinary and final-fragment replies must occur exactly once.
    """
    transport = """
      eq transport(client) = udp(client) .
      eq transport(server) = udp(server) .
    """ if udp else ""
    _, final = run_maude(tmp_path, f'''
sload "{MODEL}"
mod IODINE-SCHEDULING-TEST is
  inc IODINE_DNS .
  ops client server alice bob receiver : -> Address .
  eq rand = 0.5 .
  {transport}
  eq LinkData = aaa(client, server, (delayType: "Constant",
    delayConst: 0.125, noiseMin: 0.0, noiseMax: 0.0,
    canDrop: true, dropP: {drop}.0)) .
  eq lastFragDelay = 0.25 .

  ops clientActor serverActor : -> Actor .
  eq clientActor = makeWClient(client, server, 'test . root, txt, 0.0) .
  eq serverActor = makeWNameServer(server, 0.0, nil) .
  op testPacket : -> Packet .
  eq testPacket = packet(alice, bob, file(0, 500), 1, 533, true) .
  op firstSend : -> AttributeSetMsgs .
  eq firstSend = handleAndSend(getAttrs(clientActor), client, testPacket) .
  op sentAttrs : -> AttributeSet .
  eq sentAttrs = getAttributes(firstSend) .
  op firstReply : -> Msg .
  eq firstReply = (to client from server : response(clientId(client, 1),
    'test . root, < 'test . root, txt, 0.0,
      nm(fragment(bob, alice, file(0, 0), 0, 0,
        getOutSeqNo(sentAttrs), getOutFragNo(sentAttrs), 0, false, false)) >,
    nil, nil, 0)) .
  op incomingQuery : Bool -> Msg .
  eq incomingQuery(last:Bool) = (to server from client : query(clientId(client, 1),
    nm(fragment(alice, bob, file(0, 100), 1, 0, 0, 0, 100, true, last:Bool))
      . 'test . root, txt)) .
endm
set print attribute on .
rew [1] {CASES[case]} .
quit
''')
    destination, source, kind = (
        ("client", "server", "response") if "reply" in case
        else ("server", "client", "query")
    )
    address = rf"udp\({destination}\)" if udp else destination
    sends = re.findall(
        rf"\[([^,\[\]]+),to{address}from{source}:{kind}\(.*?\),([01])\]",
        final,
    )
    assert len(sends) == 1, final
    delay, loss = sends[0]
    expected_delay = (0.25 if case == "last_reply" else 0.0) + (0.0 if udp else 0.125)
    assert float(delay) == pytest.approx(expected_delay), final
    assert int(loss) == drop, final


def test_cp3_proxy_correlates_single_iodine_reply(tmp_path):
    """Run the CP3 DNS proxy with a real Iodine server and drain its reply."""
    output, final = run_maude(tmp_path, f'''
sload "{MODEL}"
sload "{ROOT / 'maude_hcs/lib/network/net-dns_prob.maude'}"
mod IODINE-PROXY-TEST is
  inc IODINE_DNS .
  inc NET-DNS .
  ops client server proxy alice bob receiver ixp observer : -> Address .
  op Capture : -> ActorType .
  op replies:_ : Nat -> Attribute [ctor] .
  eq LinkData = aaa(server, proxy, (delayType: "Constant",
    delayConst: 0.125, noiseMin: 0.0, noiseMax: 0.0,
    canDrop: false, dropP: 0.0)) .
  rl [capture]:
    < client : Capture | replies: count:Nat >
    {{time:Float, (to client from server : answer:Response)}}
    => < client : Capture | replies: s count:Nat > .
endm
set print attribute on .
rew run({{0.0 | nil}} rCtr(1234)
  < client : Capture | replies: 0 >
  < observer : Adversary | useTcpTPL: false >
  mkPubDnsNetS(proxy, server, ixp)
  makeWNameServer(server, 0.0, nil)
  mkRcvApp(bob, alice, receiver, server)
  [0.0, (to proxy from client : query(clientId(client, 1),
    nm(fragment(alice, bob, file(0, 100), 1, 1, 0, 0, 100, true, false))
      . 'test . root, txt)), 0], 1.0) .
quit
''')
    assert "netDnsSrvResponse proxy failed" not in re.sub(r"\s+", " ", output)
    assert "<client:Capture|replies:1>" in final, final
    assert re.search(r"<proxy:PubDnsNetS\|[^>]*pending:null", final), final
    assert "response(" not in final, final
