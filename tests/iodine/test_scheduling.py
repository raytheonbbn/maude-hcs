"""Exercise Iodine send rules with deterministic link delay and loss."""

import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[2]
MODEL = ROOT / "maude_hcs/lib/dns/maude/probabilistic/iodine_dns.maude"
QUERY_ID_INCREMENT = 7727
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


def protocol_case(tmp_path, command, *, model_tcp_acks=False, defer_ack=False):
    """Use real client/server constructors and deterministic timing for isolated exchanges."""
    _, final = run_maude(tmp_path, f'''
sload "{MODEL}"
mod IODINE-EXCHANGE-TEST is
  inc IODINE_DNS .
  ops client server alice bob receiver : -> Address .
  eq LinkData = aaa(client, server, (delayType: "Constant",
    delayConst: 0.125, noiseMin: 0.0, noiseMax: 0.0,
    canDrop: false, dropP: 0.0)) .
  eq rand = 0.5 .
  eq modelIodineTcpAcks = {str(model_tcp_acks).lower()} .
  eq delayedAckProbability = {float(defer_ack)} .
  eq lastFragDelay = 0.03 .

  ops idle polled busy : -> AttributeSet .
  eq idle = getAttrs(makeWClient(client, server, 'test . root, txt, 0.0)) .
  eq polled = getAttributes(sendPing(idle, client, alice, bob)) .
  eq busy = getAttributes(handleAndSend(polled, client,
      packet(alice, bob, file(0, 10), 1, 43, true))) .

  --- Reply to either the earlier poll or the outstanding single-fragment upload.
  op echoed : Bool -> Name .
  eq echoed(false) = nm(fragment(alice, bob, file(0, 0), 0, 0, 0, 0, 0, false, false)) . 'test . root .
  eq echoed(true) = nm(grabCurrentFragment(busy)) . 'test . root .
  op reply : Bool Bool -> Msg .
  eq reply(matched:Bool, data:Bool) = (to client from server :
    response(clientId(client, getQueryCtr(if matched:Bool then busy else polled fi)),
      echoed(matched:Bool), < echoed(matched:Bool), txt, 0.0,
      nm(fragment(bob, alice, file(0, if data:Bool then 50 else 0 fi),
        (if data:Bool then 1 else 0 fi), (if data:Bool then 1 else 0 fi),
        (if matched:Bool then 1 else 0 fi), (if matched:Bool then 1 else 0 fi),
        (if data:Bool then 83 else 0 fi), data:Bool, data:Bool)) >,
      nil, nil, 0)) .

  op upload : Nat -> Msg .
  eq upload(i:Nat) = (to server from client : query(clientId(client, i:Nat),
    nm(fragment(alice, bob, file(0, 167), 1, i:Nat, 0, 0, 100, true, i:Nat == 2))
      . 'test . root, txt)) .
  op serverActor : -> Actor .
  eq serverActor = makeWNameServer(server, 0.0, nil) .
endm
rew {command} .
quit
''')
    return final


def test_duplicate_final_fragment_is_acknowledged_but_delivered_once(tmp_path):
    """Start after fragment one, then present the last fragment twice."""
    final = protocol_case(tmp_path, """
      [2] < server : WNameserver | processQuery(getAttrs(serverActor), upload(1)) >
      mkRcvApp(bob, alice, receiver, server)
      {0.0, upload(2)} {0.0, upload(2)}
    """)
    assert final.count("tobobfromalice:packet(") == 1, final
    assert "packet(alice,bob,file(0,167),1,200,true)" in final
    assert "fragmentsReceived:mtfl" in final and "lastFragment:false" in final
    assert "inSeqNo:1" in final and "inFragNo:2" in final
    assert final.count("fragment(bob,alice,file(0,0),0,0,1,2,0,false,false)") == 2


@pytest.mark.parametrize("data", ["true", "false"])
def test_late_ping_reply_does_not_resend_or_release_busy_upload(tmp_path, data):
    final = protocol_case(tmp_path, f"""
      [1] {{0.1 | nil}} < client : WClient | busy > {{0.1, reply(false, {data})}}
    """)
    assert "response(" not in final and "query(" not in final, final
    assert "ackTimeout(" not in final and "toalice:start" not in final
    assert "pollAfterReply(" not in final
    assert "numAttempts:1" in final and "fragmentsToSend:mtfl" not in final
    assert final.count("toalicefrombob:packet(bob,alice,file(0,50),1,83,true)") == int(data == "true")


@pytest.mark.parametrize("model_tcp_acks,defer_ack,upload,download,delay,marker", [
    (False, False, True, False, 0.020, "file(0,0)"),
    (False, False, False, True, 0.005, "file(0,0)"),
    (False, False, True, True, 0.005, "file(0,0)"),
    (True, False, True, False, 0.005, "file(0,0)"),
    (True, True, True, False, 0.020, "fetchUploadAck"),
    (True, False, False, True, 0.0, "ackDownload"),
    (True, True, True, True, 0.0, "ackDownload"),
])
def test_completion_schedules_one_followup(
    tmp_path, model_tcp_acks, defer_ack, upload, download, delay, marker,
):
    """A simultaneous download takes priority over the upload ACK."""
    state = "busy" if upload else "polled"
    reply = f"reply({upload}, {download})".lower()
    final = protocol_case(
        tmp_path, f"[1] < client : WClient | {state} > {{0.1, {reply}}}",
        model_tcp_acks=model_tcp_acks, defer_ack=defer_ack,
    )
    assert "fragmentsToSend:mtfl" in final and final.count("toalice:start") == int(upload), final
    assert final.count("toalicefrombob:packet(") == int(download)
    assert "query(" not in final and "ackTimeout(" not in final
    timers = re.findall(r"\[([^,]+),toclient:pollAfterReply\(alice,bob,(\d+),(.+?)\),0\]", final)
    assert len(timers) == 1, final
    wait, counter, payload = timers[0]
    assert float(wait) == pytest.approx(delay)
    assert f"queryCtr:{counter}" in final and payload == marker


@pytest.mark.parametrize("state,counter_state", [("polled", "idle"), ("busy", "busy")])
def test_newer_query_or_active_upload_cancels_followup(tmp_path, state, counter_state):
    final = protocol_case(tmp_path, f"""
      [1] {{0.1 | nil}} < client : WClient | {state} >
      {{0.1, (to client : pollAfterReply(alice, bob, getQueryCtr({counter_state}), ackDownload))}}
    """, model_tcp_acks=True)
    assert "pollAfterReply(" not in final and "query(" not in final, final


@pytest.mark.parametrize("marker", ["ackDownload", "fetchUploadAck"])
def test_late_control_reply_cannot_restart_polling(tmp_path, marker):
    """The empty control response arrives *after* a newer poll was sent."""
    final = protocol_case(tmp_path, f"""
      [1] {{1.0 | nil}}
      < client : WClient | getAttributes(sendPing(polled, client, alice, bob)) >
      {{1.0, (to client from server : response(clientId(client, getQueryCtr(polled)),
        nm(fragment(alice, bob, {marker}, 0, 0, 0, 0, 0, false, false)) . 'test . root,
        < 'test . root, txt, 0.0, nm(fragment(bob, alice, file(0,0), 0, 0, 0, 0, 0, false, false)) >,
        nil, nil, 0))}}
    """, model_tcp_acks=True)
    assert "response(" not in final and "query(" not in final, final
    assert "pollAfterReply(" not in final and "packet(" not in final


@pytest.mark.parametrize("state,now,remaining,should_send", [
    ("idle", 0.001, 1.01, True),
    ("polled", 1.0, 0.01, False),
    ("polled", 1.01, 1.01, True),
    ("busy", 1.5, 1.01, False),
])
def test_idle_poll_at_interval_boundary(tmp_path, state, now, remaining, should_send):
    """Honor the first tick and the idle interval. A busy sender has its own retry."""
    final = protocol_case(tmp_path, f"""
      [1] < client : WClient | {state} > {{{now}, (to client : pingTimeout(alice, bob))}}
    """)
    assert final.count("toserverfromclient:query(") == int(should_send), final
    timers = re.findall(r"\[([^,]+),toclient:pingTimeout\(alice,bob\),0\]", final)
    assert len(timers) == 1 and float(timers[0]) == pytest.approx(remaining)


def test_repeated_download_fragment_does_not_fork_polling(tmp_path):
    reply = """{0.1, (to client from server : response(clientId(client, getQueryCtr(polled)),
      echoed(false), < 'test . root, txt, 0.0,
      nm(fragment(bob, alice, file(0, 300), 1, 1, 0, 0, 200, true, false)) >,
      nil, nil, 0))}"""
    final = protocol_case(tmp_path, f"""
      [2] < client : WClient | polled > {reply} {reply}
    """)
    assert final.count("toserverfromclient:query(") == 1, final
    assert f"queryCtr:{2 * QUERY_ID_INCREMENT}" in final and "response(" not in final


@pytest.mark.parametrize("marker,extra_delay,queries", [
    ("file(0,0)", 0.0, 1),
    ("ackDownload", 0.030 + 0.020, 2),
    ("fetchUploadAck", 0.005, 2),
])
def test_control_poll_round_trip(tmp_path, marker, extra_delay, queries):
    """Drain an actual poll, its reply, and any one-shot followup to quiescence."""
    final = protocol_case(tmp_path, f"""
      run({{0.0 | nil}} rCtr(1234)
        < client : WClient | idle > serverActor mkRcvApp(bob, alice, receiver, server)
        [0.0, (to client : pollAfterReply(alice, bob, 0, {marker})), 0], 2.0)
    """, model_tcp_acks=True)
    assert "packet(" not in final and "pollAfterReply(" not in final, final
    assert "query(" not in final and "response(" not in final
    assert f"queryCtr:{queries * QUERY_ID_INCREMENT}" in final
    received = re.search(r"timeLastRecvd:([^,>]+)", final)
    assert received and float(received[1]) == pytest.approx(queries * 0.25 + extra_delay)
