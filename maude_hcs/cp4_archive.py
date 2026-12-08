# Generated with the help of AI
# AI Model: GPT-6 (Codex; review revisions)
# Date: 2026-12-08
# Code reviewed and validated by: Dylan Cirimelli-Low
# Intent: Import archived CP4 client identities, workloads, and recorded timing.

"""Resolve a CP4 spotcheck archive without executing any testbed code.

An extracted bundle contains ``logs/instance_map.json``, client logs, and
``logs/adversary_run.json``. Client commands and CSV workloads are under
``instance_artifacts/<instance>/<container>/``. The parsed CP4 configuration
supplies the client order, node types, and networks used to resolve that layout.

Archived CSVs are concrete IRC inputs. HCS ``*_actions.json`` files are concrete
action schedules, not Markov profiles, and are deliberately not substituted for
the profiles used by the existing Maude HCS actors.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import re
import shlex
from typing import Any

import yaml

from .cp4_config import Cp4Config, Cp4ConfigError


def _object(value: Any, location: str) -> dict:
    """Return a mapping or raise ``Cp4ConfigError`` naming its source location."""
    if not isinstance(value, dict):
        raise Cp4ConfigError(f"{location}: expected an object")
    return value


def _read_json(path: Path) -> Any:
    """Decode UTF-8 JSON, reporting file and parse failures as config errors."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise Cp4ConfigError(f"cannot read archive JSON {path}: {error}") from error


def _filename(value: Any, location: str) -> str:
    """Validate a nonempty path component, excluding directories and dot paths."""
    # These values identify files inside the archive, never shell commands or
    # arbitrary paths outside it. Avoid interpreting glob characters as patterns.
    if (not isinstance(value, str) or not value or value in {".", ".."}
            or Path(value).name != value or "/" in value or "\\" in value):
        raise Cp4ConfigError(f"{location}: expected a filename without directories")
    return value


def _utc(value: Any, location: str) -> datetime:
    """Parse an offset-bearing ISO timestamp and normalize it to aware UTC."""
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError) as error:
        raise Cp4ConfigError(f"{location}: expected an ISO UTC timestamp") from error
    if result.tzinfo is None:
        raise Cp4ConfigError(f"{location}: timestamp must include a UTC offset")
    return result.astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    """Format a timestamp for metadata, spelling the UTC offset as ``Z``."""
    return value.isoformat().replace("+00:00", "Z")


def _log_times(path: Path, nickname: str) -> tuple[datetime, datetime]:
    """Return the first registration attempt and workload start from a client log.

    Testbed INFO timestamps have no offset and are interpreted as UTC. The
    workload marker must match the nickname, optionally followed by a run
    suffix. Missing markers or a workload start before registration are errors.
    """
    registration = workload = None
    pattern = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d+) INFO (.*)$")
    start_pattern = re.compile(re.escape(nickname) + r"(?:_\S+)? Starting\.\.\.$")
    try:
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                match = pattern.match(line.rstrip())
                if not match:
                    continue
                message = match[2]
                if registration is None and message.startswith("Attempting to connect"):
                    registration = datetime.fromisoformat(match[1]).replace(tzinfo=timezone.utc)
                if workload is None and start_pattern.fullmatch(message):
                    workload = datetime.fromisoformat(match[1]).replace(tzinfo=timezone.utc)
                if registration is not None and workload is not None:
                    break
    except (OSError, ValueError) as error:
        raise Cp4ConfigError(f"cannot read archive client timing {path}: {error}") from error
    if registration is None or workload is None:
        raise Cp4ConfigError(f"{path}: missing initial connection or workload Starting... timestamp")
    if workload < registration:
        raise Cp4ConfigError(f"{path}: workload starts before the initial connection")
    return registration, workload


def _command_options(path: Path, container: str) -> tuple[str, str]:
    """Read ``(nickname, CSV filename)`` from a container's Compose command.

    Commands may be shell-style strings or token lists; they are only parsed,
    never executed. Require exactly one ``-n`` and ``-a`` value, each a single
    path component, to identify the matching log and workload inside the bundle.
    """
    try:
        compose = _object(yaml.safe_load(path.read_text(encoding="utf-8")), str(path))
        services = _object(compose.get("services"), f"{path}: services")
        service = _object(services.get(container), f"{path}: services.{container}")
        command = service.get("command")
        tokens = shlex.split(command) if isinstance(command, str) else command
    except (OSError, ValueError, yaml.YAMLError) as error:
        raise Cp4ConfigError(f"cannot read archived client command {path}: {error}") from error
    if not isinstance(tokens, list) or any(not isinstance(token, str) for token in tokens):
        raise Cp4ConfigError(f"{path}: client command must be a string or string list")
    options = {}
    for flag in ("-n", "-a"):
        positions = [index for index, token in enumerate(tokens) if token == flag]
        if len(positions) != 1 or positions[0] + 1 >= len(tokens):
            raise Cp4ConfigError(f"{path}: client command must contain exactly one {flag} value")
        options[flag] = _filename(tokens[positions[0] + 1], f"{path}: {flag}")
    return options["-n"], options["-a"]


@dataclass(frozen=True)
class ArchiveInputs:
    """Resolved archive sources and default simulation timing, in seconds.

    ``root`` is the absolute bundle directory. ``workloads`` maps configured
    client names to CSV paths; ``clients`` maps the same names to archived
    identities, source paths, and UTC timestamps for the generated manifest.
    ``registration_times`` are absolute simulation times. ``workload_offsets``
    are relative to ``workload_start``, the earliest workload start in simulation
    time. ``duration`` runs from that start to the recorded orchestrator end,
    rather than using the configured CSV conversation duration. ``metadata``
    retains source locations, the UTC origin, and the original timeline details.
    """

    root: Path
    workloads: dict[str, Path]
    clients: dict[str, dict[str, Any]]
    registration_times: dict[str, float]
    workload_offsets: dict[str, float]
    workload_start: float
    duration: float
    metadata: dict[str, Any]

    def profile_path(self, kind: str, filename: str, fallback: Path) -> Path:
        """Return a profile file, preferring the caller's resolved fallback path.

        If ``fallback`` is absent, search ``instance_artifacts`` for the basename
        of ``filename`` (adding ``.json`` when it has no suffix). Multiple copies
        must be byte-identical. Missing, conflicting, or non-object inputs raise
        ``Cp4ConfigError``; ``kind`` labels those diagnostics. Profile schema
        validation remains the caller's responsibility, and sampled action
        arrays cannot substitute for profile objects.
        """
        fallback = Path(fallback)
        if fallback.is_file():
            candidates = [fallback]
        else:
            name = Path(filename).name
            if not Path(name).suffix:
                name += ".json"
            candidates = sorted(path for path in (self.root / "instance_artifacts").rglob("*.json")
                                if path.name == name and path.is_file())
        if not candidates:
            raise Cp4ConfigError(
                f"missing {kind} user model {filename!r} in archive {self.root} or {fallback}; "
                "supply matching profiles with --user-models-dir. Archived *_actions.json "
                "schedules are not Markov profile JSON and cannot replace those profiles")
        contents = [path.read_bytes() for path in candidates]
        if any(content != contents[0] for content in contents[1:]):
            raise Cp4ConfigError(f"ambiguous archived user model {filename!r}: "
                                 + ", ".join(str(path) for path in candidates))
        model = _read_json(candidates[0])
        if not isinstance(model, dict):
            raise Cp4ConfigError(f"{candidates[0]}: expected a {kind} profile object; "
                                 "archived action arrays are not Markov profiles")
        return candidates[0]


def load_archive(root: Path, config: Cp4Config) -> ArchiveInputs:
    """Map archived clients and normalize recorded UTC timing to simulation time.

    ``root`` is an extracted bundle directory and ``config`` is its parsed CP4
    configuration. In configuration order, clients of each node type receive
    one-based container ordinals: ``client_<node type>_<ordinal>``. The instance
    map must identify exactly one host containing that container on the client's
    network. Its Compose command supplies the nickname and CSV filename; the
    nickname must identify exactly one client log. Duplicate identities, missing
    inputs, and inconsistent archive metadata raise ``Cp4ConfigError``.

    Simulation second one is the first recorded IRC connection attempt. The
    input offset and client staggering are retained. The default horizon is the
    recorded orchestrator end, including the idle tail after the CSVs finish.
    Only sleep-only orchestrator runs are supported; silently omitting an attack
    would produce a different experiment.

    Return source paths and timing in ``ArchiveInputs`` without modifying the
    archive. CSV parsing and CLI timing overrides are handled by the generator.
    """
    root = Path(root).resolve()
    logs, artifacts = root / "logs", root / "instance_artifacts"
    map_path = logs / "instance_map.json"
    instance_map = _object(_read_json(map_path), str(map_path))
    instances = _object(instance_map.get("instances"), f"{map_path}: instances")
    workloads, clients, registrations, starts = {}, {}, {}, {}
    ordinals: Counter[str] = Counter()
    used_containers, used_nicknames = set(), set()
    for client in config.clients:
        node = client.node_type.removeprefix("node_type_")
        ordinals[node] += 1
        container = _filename(f"client_{node}_{ordinals[node]}", "client container")
        matches = []
        for instance, raw in instances.items():
            item = _object(raw, f"{map_path}: instances.{instance}")
            networks = _object(item.get("networks", {}), f"{map_path}: {instance}.networks")
            if client.network not in networks:
                continue
            network = _object(networks[client.network], f"{map_path}: {instance}.{client.network}")
            containers = _object(network.get("container_info"), f"{map_path}: container_info")
            if container in containers:
                matches.append(instance)
        if len(matches) != 1:
            raise Cp4ConfigError(f"{map_path}: expected one instance for {container} on "
                                 f"{client.network}, found {len(matches)}")
        instance = _filename(matches[0], f"{map_path}: instance name")
        if (instance, container) in used_containers:
            raise Cp4ConfigError(f"duplicate archived client container {instance}/{container}")
        used_containers.add((instance, container))
        directory = artifacts / instance / container
        nickname, csv_name = _command_options(directory / "docker-compose.yml", container)
        if nickname in used_nicknames:
            raise Cp4ConfigError(f"duplicate archived client nickname {nickname!r}")
        used_nicknames.add(nickname)
        csv_path = directory / "code" / csv_name
        if not csv_path.is_file():
            raise Cp4ConfigError(f"missing archived IRC workload: {csv_path}")
        log_files = sorted(path for path in logs.glob("*.log")
                           if path.name.startswith(nickname + "_") and path.is_file())
        if len(log_files) != 1:
            raise Cp4ConfigError(f"{logs}: expected one log for {nickname}, found {len(log_files)}")
        registration, start = _log_times(log_files[0], nickname)
        workloads[client.name] = csv_path
        registrations[client.name], starts[client.name] = registration, start
        clients[client.name] = dict(instance=instance, container=container, nickname=nickname,
            source_csv=str(csv_path), source_log=str(log_files[0]),
            registration_utc=_iso(registration), workload_start_utc=_iso(start))

    timeline_path = logs / "adversary_run.json"
    timeline = _object(_read_json(timeline_path), str(timeline_path))
    run = _object(timeline.get("run"), f"{timeline_path}: run")
    run_start = _utc(run.get("start_utc"), f"{timeline_path}: run.start_utc")
    run_end = _utc(run.get("end_utc"), f"{timeline_path}: run.end_utc")
    events = timeline.get("events")
    if not isinstance(events, list):
        raise Cp4ConfigError(f"{timeline_path}: events must be a list")
    sleep_seconds = 0.0
    for index, event in enumerate(events):
        location = f"{timeline_path}: events[{index}]"
        event = _object(event, location)
        action = _object(event.get("action"), location + ".action")
        if action.get("type") != "sleep":
            raise Cp4ConfigError(f"{location}: archive replay supports sleep-only timelines; "
                                 f"cannot omit action {action.get('type')!r}")
        duration = event.get("duration")
        if (isinstance(duration, bool) or not isinstance(duration, (int, float))
                or not math.isfinite(duration) or duration < 0):
            raise Cp4ConfigError(f"{location}.duration must be finite and nonnegative")
        sleep_seconds += duration
    origin = min(registrations.values()) - timedelta(seconds=1)
    first_input = min(starts.values())
    if run_end <= run_start or run_end <= max(starts.values()):
        raise Cp4ConfigError(f"{timeline_path}: run end must follow run start and all client workload starts")
    return ArchiveInputs(root=root, workloads=workloads, clients=clients,
        registration_times={name: (time - origin).total_seconds() for name, time in registrations.items()},
        workload_offsets={name: (time - first_input).total_seconds() for name, time in starts.items()},
        workload_start=(first_input - origin).total_seconds(),
        duration=(run_end - first_input).total_seconds(),
        metadata=dict(root=str(root), instance_map=str(map_path), timeline=str(timeline_path),
            time_origin_utc=_iso(origin), workload_start_utc=_iso(first_input),
            timeline_start_utc=_iso(run_start), timeline_end_utc=_iso(run_end),
            timeline_start=(run_start - origin).total_seconds(),
            timeline_end=(run_end - origin).total_seconds(),
            timeline_duration=(run_end - run_start).total_seconds(),
            timeline_sleep_seconds=sleep_seconds, timeline_seed=run.get("seed"),
            configured_conversation_duration=config.conversation_duration,
            timing_basis="UTC client logs; earliest initial connection attempt is simulation second 1",
            hcs_workload="Markov profiles; archived HCS action schedules are not replayed",
            timeline_actions="sleep-only"))
