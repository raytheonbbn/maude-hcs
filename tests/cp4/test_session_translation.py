# Generated with the help of AI
# AI Model: GPT-6 (Codex; review revisions)
# Date: 2026-12-08
# Code reviewed and validated by: Dylan Cirimelli-Low
# Intent: Verify IRC session translation, monitoring, timing, and socket semantics.

"""Session translation records only valid chat while retaining socket semantics."""

from collections import Counter
import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest

from maude_hcs.generate_cp4 import generate_experiment


pytestmark = pytest.mark.skipif(not shutil.which("maude"), reason="Maude CLI required")
ROOT = Path(__file__).resolve().parents[2]
IRC = ROOT / "maude_hcs/lib/irc"


def execute_maude(scenario, *, timeout=30):
    executable = Path(shutil.which("maude")).resolve()
    result = subprocess.run(
        [str(executable), "-no-banner", "-no-advise", str(scenario)],
        cwd=ROOT, env={**os.environ, "MAUDE_LIB": str(executable.parent)},
        text=True, capture_output=True, timeout=timeout,
    )
    trace = result.stdout + result.stderr
    scenario.with_suffix(".log").write_text(trace)
    assert result.returncode == 0, trace
    assert not re.search(r"Warning:|Error:|Advisory:", trace), trace
    trace = re.sub(r"\s+", " ", trace)
    assert "result Config:" in trace, trace
    assert not re.search(r"result Config:.*\brun\(", trace), trace
    return trace


def run_maude(tmp_path, body, declarations="", end=2.0):
    scenario = tmp_path / "session-translation.maude"
    scenario.write_text(f'''sload "{IRC / 'cp4_test_topology.maude'}"
sload "{ROOT / 'maude_hcs/lib/obfs4/obfs4_prob.maude'}"
mod IRC-SESSION-TRANSLATION-TEST is
 inc IRC-CP4-TEST-TOPOLOGY .
 inc OBFS4 .
 ops serverA clientA endpointA endpointB backup backupPeer hcsA hcsB
     recipient monitor : -> Address .
 op Capture : -> ActorType .
 {declarations}
endm
set print attribute on .
rew run({{0.0 | nil}} rCtr(10) mkIrcMonitor(monitor)
 {body}, {end}) .
quit
''')
    return execute_maude(scenario)


CAPTURE = """
 op captureOwner:_ : Bool -> Attribute [ctor] .
 op capturedAt : Float Content -> Attribute [ctor] .
 rl [capture-session-owner]:
   < sink:Address : kind:ActorType | attrs:AttributeSet, captureOwner: true >
   {time:Float, (to sink:Address from sender:Address : message:Content)}
  => < sink:Address : kind:ActorType | attrs:AttributeSet, captureOwner: true,
       capturedAt(time:Float, message:Content) > .
"""


def chat(text, *, response=False):
    kind = "PrivMsgRes" if response else "PrivMsgReq"
    return f'{kind}(makeIrcChannelName("#chat"), makeIrcUserName(clientA), "{text}")'


def record(endpoint, owner, peer, *, client=True, hcs=None, epoch=7,
           delay=0.25, registration=0.0, live=True, broken=False, reachable=True):
    channel = (f"hcsSendAddress: {hcs}, hcsReceiveAddress: {hcs}, "
               if hcs else "")
    return f"""sessionEndpoint({endpoint}, (
      localIrcAddress: {owner}, peerEndpointAddress: {peer}, {channel}
      clientSide: {str(client).lower()}, sessionUser: clientA,
      sessionEpoch: {epoch}, sessionLive: {str(live).lower()},
      socketBroken: {str(broken).lower()}, isLinkUp: {str(reachable).lower()},
      wireDelay: {delay}, idleSince: 0.0, pingSent: -1.0,
      registrationUntil: {registration}))"""


def owner(address, endpoint_record, *, client=True):
    kind = "IrcClient" if client else "IrcServer"
    return (f"withIrcSessions(< {address} : {kind} | captureOwner: true >, "
            f"{endpoint_record})")


def final_config(trace):
    # Maude may wrap immediately after an opening parenthesis.
    return re.sub(r"\(\s+", "(", trace.split("result Config:", 1)[1])


def monitor_records(final):
    attrs = re.search(r"< monitor : IrcMonitor \| (.*?) >", final)[1]
    logs = dict(re.findall(
        r"(msgSent|msgRcvd): (.*?)(?=, msg(?:Sent|Rcvd): |$)", attrs))
    records = {}
    for kind, value in logs.items():
        records[kind] = [
            (float(time), source, destination, int(size), int(identity))
            for time, source, destination, size, identity in re.findall(
                r'messageTimestamp\(([^,]+), ([^,]+), ([^,]+), (\d+), '
                r'makeIrcChannelName\("#chat"\), (\d+)\)', value)
        ]
        assert len(records[kind]) == value.count("messageTimestamp("), value
    assert records.keys() == {"msgSent", "msgRcvd"}
    return records


def message_hash(text):
    value = 5381
    for character in text:
        value = value * 33 + ord(character)
    return value


@pytest.mark.parametrize("hcs", [False, True], ids=["direct", "obfs4"])
def test_session_chat_uses_shared_translator_and_logs_once_each_way(tmp_path, hcs):
    upstream, downstream = chat("upstream"), chat("downstream", response=True)
    delay = 0.0 if hcs else 0.25
    client = owner("clientA", record("endpointA", "clientA", "endpointB",
                   hcs="hcsA" if hcs else None, delay=delay))
    server = owner("serverA", record("endpointB", "serverA", "endpointA", client=False,
                   hcs="hcsB" if hcs else None, delay=delay), client=False)
    channel = ("makeObfs4Node(hcsA, endpointA, hcsB) "
               "makeObfs4Node(hcsB, endpointB, hcsA)" if hcs else "")
    trace = run_maude(tmp_path, f"""
 {client} {server} {channel}
 [0.1, (to endpointA from clientA : ClientWrite(7, {upstream})), 0]
 [0.2, (to endpointB from serverA : ServerWrite(7, {downstream})), 0]
""", declarations=CAPTURE)
    final = final_config(trace)
    logs = monitor_records(final)
    assert Counter((src, dst, identity) for _, src, dst, _, identity in logs["msgSent"]) == Counter({
        ("clientA", "endpointB", message_hash("upstream")): 1,
        ("serverA", "endpointA", message_hash("downstream")): 1,
    })
    assert Counter((src, dst, identity) for _, src, dst, _, identity in logs["msgRcvd"]) == Counter({
        ("endpointA", "serverA", message_hash("upstream")): 1,
        ("endpointB", "clientA", message_hash("downstream")): 1,
    })
    assert "IRC Iface transforms" in trace
    assert len(re.findall(r"capturedAt\([^,]+, PrivMsgReq\(", final)) == 1
    assert len(re.findall(r"capturedAt\([^,]+, SessionDelivery\(7,", final)) == 1
    assert f"WriteAccepted(7, {upstream})" in final
    assert "WriteRejected(" not in final
    assert "ircSession" not in re.search(r"< monitor : IrcMonitor \| (.*?) >", final)[1]
    if hcs:
        assert "Obfs4Node hcsA encapsulating" in trace
        assert "Obfs4Node hcsB decapsulating" in trace
    else:
        assert sorted(entry[0] for entry in logs["msgSent"]) == pytest.approx([0.1, 0.2])
        assert sorted(entry[0] for entry in logs["msgRcvd"]) == pytest.approx([0.35, 0.45])


def test_rejected_hcs_frames_do_not_become_monitor_receipts(tmp_path):
    client = owner("clientA", record("endpointA", "clientA", "endpointB", hcs="hcsA"))
    current = chat("current", response=True)
    trace = run_maude(tmp_path, f"""
 {client}
 [0.1, (to endpointA from hcsA : pack(
   IrcHcsFrame(endpointB, endpointA, SessionWire(6, {chat('old', response=True)})) ::
   IrcHcsFrame(backupPeer, endpointA, SessionWire(7, {chat('wrong-peer', response=True)})) ::
   IrcHcsFrame(endpointB, backup, SessionWire(7, {chat('wrong-target', response=True)})) ::
   IrcHcsFrame(endpointB, endpointA, SessionWire(7, {current})) ::
   IrcHcsFrame(endpointB, endpointA, SessionReset(6)) ::
   IrcHcsFrame(endpointB, endpointA, SessionRetired(6)))), 0]
 [0.3, (to endpointA from hcsA : IrcHcsFrame(endpointB, endpointA, SessionRetired(7))), 0]
 [0.4, (to endpointA from hcsA : IrcHcsFrame(endpointB, endpointA,
   SessionWire(7, {chat('retired', response=True)}))), 0]
 [0.5, (to endpointA from hcsA : IrcHcsFrame(endpointB, endpointA,
   SessionWire(8, {chat('future', response=True)}))), 0]
""", declarations=CAPTURE)
    final = final_config(trace)
    logs = monitor_records(final)
    assert logs["msgSent"] == []
    assert len(logs["msgRcvd"]) == 1
    assert logs["msgRcvd"][0][1:3] == ("endpointB", "clientA")
    assert logs["msgRcvd"][0][4] == message_hash("current")
    assert final.count(f"SessionDelivery(7, {current})") == 1
    assert "SessionExpired(clientA, 7)" in final
    assert "sessionLive: false" in final
    for rejected in ("old", "wrong-peer", "wrong-target", "retired", "future"):
        assert f'"{rejected}"' not in final


@pytest.mark.parametrize("transition", ["none", "retire", "reconnect"],
                         ids=["registration-delay", "retired-during-registration",
                              "reconnected-during-registration"])
def test_registration_gate_precedes_delivery_and_receive_logging(tmp_path, transition):
    server = owner("serverA", record("endpointB", "serverA", "endpointA", client=False,
                   registration=0.5), client=False)
    message = chat("registration-gated")
    transition_event = {
        "none": "",
        "retire": "[0.3, (to endpointB from endpointA : SessionRetired(7)), 0]",
        "reconnect": ("[0.3, (to endpointB from endpointA : "
                      "SessionWire(8, ClientConnect(clientA, 8))), 0]"),
    }[transition]
    trace = run_maude(tmp_path, f"""
 {server}
 [0.1, (to endpointB from endpointA : SessionWire(7, {message})), 0]
 {transition_event}
""", declarations=CAPTURE, end=1.0)
    final = final_config(trace)
    logs = monitor_records(final)
    assert logs["msgSent"] == []
    idle_since = float(re.search(r"idleSince: ([^,]+)", final)[1])
    assert idle_since == pytest.approx(0.3 if transition == "reconnect" else 0.1)
    if transition != "none":
        assert logs["msgRcvd"] == []
        assert '"registration-gated"' not in final
        if transition == "retire":
            assert "SessionExpired(clientA, 7)" in final
        else:
            assert "sessionEpoch: 8" in final
            assert "sessionLive: true" in final
            assert "socketBroken: false" in final
            assert "ClientConnect(clientA, 8)" in final
    else:
        assert len(logs["msgRcvd"]) == 1
        assert logs["msgRcvd"][0][0] == pytest.approx(0.5)
        arrival = re.search(r"capturedAt\(([^,]+), PrivMsgReq\(", final)
        assert arrival and float(arrival[1]) == pytest.approx(0.5)


@pytest.mark.parametrize("broken", [False, True], ids=["partition", "known-broken-socket"])
def test_failed_transport_retains_local_write_result_without_logging_send(tmp_path, broken):
    client = owner("clientA", record("endpointA", "clientA", "endpointB",
                   broken=broken, reachable=False))
    message = chat("undeliverable")
    trace = run_maude(tmp_path, f"""
 {client}
 [0.1, (to endpointA from clientA : ClientWrite(7, {message})), 0]
""", declarations=CAPTURE, end=1.0)
    final = final_config(trace)
    assert monitor_records(final) == {"msgSent": [], "msgRcvd": []}
    result = "WriteRejected" if broken else "WriteAccepted"
    assert f"{result}(7, {message})" in final
    assert "SessionWire(" not in final


def test_encoded_session_wire_preserves_legacy_payload_size_and_identity(tmp_path):
    message = chat("wire-metadata")
    declarations = CAPTURE + """
 op legacyCompatible:_ : Bool -> Attribute [ctor] .
 op unchangedSize:_ : Bool -> Attribute [ctor] .
 op unchangedHash:_ : Bool -> Attribute [ctor] .
"""
    trace = run_maude(tmp_path, f"""
 < recipient : Capture |
   legacyCompatible: (SessionWire(7, {message}) == SessionWire(7, ircMsgToByteseq({message}))),
   unchangedSize: (getSize(SessionWire(7, ircMsgToByteseq({message}))) == getSize({message})),
   unchangedHash: (getHashString(SessionWire(7, ircMsgToByteseq({message}))) ==
     "session-7-" + getHashString({message})) >
""", declarations=declarations, end=0.1)
    final = final_config(trace)
    for attribute in ("legacyCompatible", "unchangedSize", "unchangedHash"):
        assert f"{attribute}: true" in final


def test_generated_reference_logs_client_sessions_and_server_links(tmp_path):
    generated = generate_experiment(
        ROOT / "use-cases/challenge-problem-4/reference_architecture_config.yaml",
        tmp_path,
    )
    final = final_config(execute_maude(generated.runner, timeout=50))
    monitor = re.search(r'< ircMonitorAddr : IrcMonitor \|(.*?) >', final)[1]
    for index in range(1, 7):
        actor = re.search(rf'< ircClient{index}Addr : IrcClient \|(.*?) >', final)[1]
        assert 'connState: connected' in actor
        assert 'channelsReady: true' in actor
        assert 'failoverCtr: 0' in actor
        assert 'sendQueue: emptySendQueue' in actor
        assert re.search(
            rf'messageTimestamp\([^,]+, ircClient{index}Addr, client{index}PrimaryRightEp,',
            monitor,
        )
        assert re.search(
            rf'messageTimestamp\([^,]+, client{index}PrimaryRightEp, ircClient{index}Addr,',
            monitor,
        )
    for endpoint in ("serverLink1RightEp", "serverLink2RightEp", "serverLink3RightEp"):
        assert re.search(rf'messageTimestamp\([^)]*{endpoint}', monitor)
    assert 'ircSessionOutput(' not in monitor and 'ircSessionInput(' not in monitor
