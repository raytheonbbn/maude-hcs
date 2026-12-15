"""Exercise CP3 IRC user models through the generated scenario and real monitor."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[2]
CONTEXT = ROOT / "tests/contexts/isolated_channel"
IRC_PROFILE = Path("irc_user_models/irc_casualchat.json")
HCS_START_SECONDS = 7
pytestmark = pytest.mark.skipif(not shutil.which("maude"), reason="Maude CLI required")


def generate(tmp_path, duration, model=None, *, channel="iodine"):
    pytest.importorskip("yaml", reason="CP3 generation requires PyYAML")
    scenario = CONTEXT / f"{channel}_isolated.yaml"
    if model is not None:
        scenario = shutil.copy(scenario, tmp_path)
        (tmp_path / IRC_PROFILE).parent.mkdir()
        (tmp_path / IRC_PROFILE).write_text(json.dumps(model))
    subprocess.run(
        [sys.executable, "-m", "maude_hcs.generate_cp3", "--notgens",
         "--yaml-file", str(scenario), "--hcs-delay", str(HCS_START_SECONDS),
         "--run-time", str(duration), "--out-dir", str(tmp_path)],
        cwd=ROOT, check=True, timeout=30,
    )


def run_maude(tmp_path, command, seed=1234):
    binary = Path(shutil.which("maude")).resolve()
    result = subprocess.run(
        [str(binary), "-no-banner", "-no-advise", f"-random-seed={seed}",
         str(tmp_path / "test.maude")],
        cwd=tmp_path, env=dict(os.environ, MAUDE_LIB=str(binary.parent)),
        input=f"{command} .\nquit\n", text=True, capture_output=True, check=True, timeout=30,
    )
    assert "result " in result.stdout and "no parse" not in result.stderr, result.stderr
    return re.sub(r"\s+", "", result.stdout)


def client_sends(tmp_path, seed=1234):
    output = run_maude(tmp_path, "rew initConfig", seed)
    assert "resultConfig:run(" not in output
    # Keep the raw monitor order and precision, including simultaneous sends.
    rows = re.findall(r"messageTimestamp\(([^,]+),iodCl([12])IrcAddr,iodCl\2SendAppAddr,", output)
    assert rows, output[:1000]
    return [(float(t) - HCS_START_SECONDS, int(client)) for t, client in rows]


def test_cp3_iodine_uses_measured_ack_rate_with_default_timers(tmp_path):
    generate(tmp_path, 60)
    output = run_maude(
        tmp_path,
        "red modelIodineTcpAcks and (delayedAckProbability == 0.11)"
        " and (receiveToPingDelay == 0.005) and (initialPingDelay == 0.1)"
        " and (uploadToPingDelay == 0.020) and (pingInterval == 1.01)",
    )
    assert "resultBool:true" in output


def test_other_channels_keep_the_shared_dns_defaults(tmp_path):
    generate(tmp_path, 60, channel="webtunnel")
    output = run_maude(
        tmp_path,
        "red (not modelIodineTcpAcks) and (delayedAckProbability == 0.0)",
    )
    assert "resultBool:true" in output


def test_timeline_sampling_does_not_change_live_actor_parameters(tmp_path):
    generate(tmp_path, 60)
    # The timeline truncates uniform bounds. The live actor keeps its float
    # bounds. Both advance the counter once and preserve literal parameters.
    params = ('("sleep" |-> jo(("random" |-> js("uniform"), '
              '"min" |-> jf(1.9), "max" |-> jf(1.9))), "type" |-> js("wait"))')
    for sampler, expected in [("", 1.9), (", ircTimelineSampler", 1.0)]:
        output = run_maude(
            tmp_path,
            f'red realizeParams({params}, 7{sampler}) == '
            f'{{("sleep" |-> jf({expected}), "type" |-> js("wait")), 8}}',
        )
        assert "resultBool:true" in output


def test_casualchat_uses_independent_integer_clocks(tmp_path):
    generate(tmp_path, 360)
    sends = client_sends(tmp_path)
    assert sends == client_sends(tmp_path)
    assert sends != client_sends(tmp_path, seed=1235)
    assert sends == sorted(sends)
    first, second = [[t for t, src in sends if src == i] for i in (1, 2)]
    assert first != second
    for times in (first, second):
        assert times and 0 <= times[0] <= 16
        assert all(t.is_integer() for t in times)
        assert all(1 <= b - a <= 17 for a, b in zip(times, times[1:]))
        assert 360 - 17 < times[-1] <= 360


@pytest.fixture
def model():
    return json.loads((CONTEXT / IRC_PROFILE).read_text())


@pytest.mark.parametrize("delay,duration,expected", [
    # The timeline builder converts uniform bounds to integers before sampling.
    ({"random": "uniform", "min": 1.9, "max": 1.9}, 4, [0, 1, 2, 3, 4]),
    ({"random": "uniform_float", "min": 0.25, "max": 0.25}, 1, [0, 0.25, 0.5, 0.75, 1]),
])
def test_shared_start_ties_and_inclusive_endpoint(tmp_path, model, delay, duration, expected):
    chat = model["states"]["casual_chat"]
    chat["inter_burst_delay"] = 0
    chat["intra_burst_delay"] = delay
    generate(tmp_path, duration, model)
    assert client_sends(tmp_path) == [(t, client) for t in expected for client in (1, 2)]


@pytest.mark.parametrize("steps,expected", [(11, [3, 4]), (12, [3, 4, 8])])
def test_burst_waits_count_toward_the_step_limit(tmp_path, model, steps, expected):
    # Initialization takes five steps, including three zero waits. The first
    # two-message burst uses steps 6–10. Step 11 waits, then step 12 sends.
    model["parameters"]["model_steps"] = steps
    model["states"]["casual_chat"].update(
        dwell_steps=4, burst_steps=2, inter_burst_delay=3, intra_burst_delay=1,
    )
    generate(tmp_path, 20, model)
    assert client_sends(tmp_path) == [(t, client) for t in expected for client in (1, 2)]


def test_without_bursts_only_actions_count_after_initialization(tmp_path, model):
    model["parameters"]["model_steps"] = 7
    model["states"]["casual_chat"].update(burst_prob=0.0, dwell_steps=3)
    generate(tmp_path, 5, model)
    assert client_sends(tmp_path) == [(0, 1), (0, 1), (0, 2), (0, 2)]


@pytest.mark.parametrize("limit_steps", [True, False])
def test_model_timeout_excludes_actions_at_the_deadline(tmp_path, model, limit_steps):
    model["parameters"]["model_timeout"] = 3
    if not limit_steps:
        del model["parameters"]["model_steps"]
    model["states"]["casual_chat"]["inter_burst_delay"] = 0
    generate(tmp_path, 5, model)
    assert client_sends(tmp_path) == [(t, client) for t in (0, 1, 2) for client in (1, 2)]


def test_explicit_wait_rounds_only_the_emitted_timestamp(tmp_path, model):
    chat = model["states"]["casual_chat"]
    chat["actions"]["wait"] = {"type": "wait", "sleep": 0.125}
    chat.update(initial_action="wait", dwell_steps=2, burst_prob=0.0,
                markov={"wait": {"send_message": 1}, "send_message": {"wait": 1}})
    generate(tmp_path, 1, model)
    sends = client_sends(tmp_path)
    # CP3 uses round(timestamp, 2) when it writes each CSV row.
    assert [t for t, _ in sends] == pytest.approx(
        [round(n / 8, 2) for n in range(1, 9) for _ in range(2)])
    assert [client for _, client in sends] == [1, 2] * 8


def test_prejoin_only_used_rooms_and_truncate_message_lengths(tmp_path, model):
    setup = model["states"]["initialization"]["actions"]
    setup["set_room_numbers"]["rooms"] = {"#unused": 0, "#active": 1}
    setup["select_room"]["choice"] = 1
    chat = model["states"]["casual_chat"]
    chat["actions"]["send_message"]["message_length_bytes"] = 45.9
    chat["inter_burst_delay"] = 0
    generate(tmp_path, 2, model)
    plan = run_maude(tmp_path, "red ircInputs(0)")
    assert 'makeIrcChannelName("#active")' in plan and "#unused" not in plan
    assert plan.count('"#active",45,') == 6
    assert client_sends(tmp_path)[:2] == [(0, 1), (0, 2)]


def test_uncut_casualchat_matches_testbed_action_count(tmp_path):
    # The archived 10,000-step model uses five setup steps, followed by
    # one leading wait, one room message and one trailing wait per burst.
    generate(tmp_path, 100000)
    plan = run_maude(tmp_path, "red ircInputs(0)")
    assert plan.count('"#chat",50,') == 2 * 3332
