# Generate CP4 IRC/HCS experiments

`generate-cp4` reads the CP4 reference architecture YAML and builds an executable
Maude experiment with IRC clients, primary/backup connections, and the configured
server tree. Both client connections and server-to-server links carry their IRC
traffic through the selected HCS model.

From the repository root, generate the included reference architecture:

```sh
python3 -m maude_hcs.generate_cp4 \
  use-cases/challenge-problem-4/reference_architecture_config.yaml \
  --out-dir results/cp4-reference \
  --scenario-name cp4_reference
maude results/cp4-reference/test-run.maude
```

The installed command accepts the same arguments:

```sh
maude-hcs generate-cp4 \
  use-cases/challenge-problem-4/reference_architecture_config.yaml \
  --out-dir results/cp4-reference \
  --scenario-name cp4_reference
```

To use an external testbed checkout, pass its
`src/reference-architecture/reference_architecture_config.yaml`. User models are
resolved from `user_models/<channel>/` beside that YAML. `--user-models-dir`
overrides this directory. Generation does not require Docker or start the
external testbed. Running the generated file requires the repository's Maude
libraries and dependencies. Use `dns_formalization` branch `PWND-084-flow_models`
at commit `838474f8` or later; its sampler hook supplies the RNG stream used by
the network models. Regenerate older CP4 scenarios after this update:
the separate workload module and `cp4Input` address wrapper have been removed,
and generated server-link names now start with `serverLink` instead of `peer`.

## Archived spotcheck bundles

The positional input also accepts an extracted experiment directory. To build
the December 7 spotcheck from the repository root:

```sh
python3 -m maude_hcs.generate_cp4 \
  ../pwnd_cp4_ref_arch_config_20261207104025 \
  --user-models-dir use-cases/challenge-problem-4/user_models \
  --out-dir results/cp4-spotcheck-20261207104025 \
  --scenario-name cp4_spotcheck
maude results/cp4-spotcheck-20261207104025/test-run.maude
```

The bundle supplies `logs/cp4_config.yml`, `logs/instance_map.json`, the client
logs, and `instance_artifacts/`. The importer maps each generated client to its
archived container and `code/irc_13.csv`; the CSVs retain their payloads, rooms,
and relative timestamps. Client identities come from the instance/container
mapping, not from alphabetical archive traversal or the CSV basename. The
manifest records the resolved sources, their hashes, and timing used for the
run. Imported CSVs are copied into the output's `workloads/` directory. If
`--out-dir` is omitted for a bundle, output goes under the bundle's `maude/`
directory.

The parser accepts both the existing nested channel representation and the
testbed representation with scalar channel names, sibling server-link `config`,
and client `vars.client` settings. Skyhook `fetch_uuid` normalizes to
`initial_fetch_uuid`. Placement `mapping` is retained as metadata; it does not
create AWS hosts or change the modeled network latency.

HCS models must be Markov profile objects containing `actions` and `markov`.
Use the matching `--user-models-dir` tree, or matching named profile files
present in the archive. Archived `*_actions.json` files are already sampled
action schedules and are not substituted for profiles. The supplied profile
tree includes `skyhook_client_scenario_1.json` and
`skyhook_server_scenario_1.json`, alongside the Mastodon profiles referenced by
this spotcheck. Their source definitions are also retained under
`skyhook_action_models/`. Missing or ambiguous model inputs produce a generation
error. IRC traffic is replayed from the recorded CSVs; HCS cover traffic is
sampled from the selected profiles, so the run is not an exact replay of the
archived HCS action schedules or packet captures.

Archive timing uses the earliest recorded client registration attempt as
simulation second 1, and preserves each client's recorded workload start. The
default end is the recorded sleep timeline's end. In this bundle,
`conversation_duration: 900` describes the CSV workload, while
`logs/adversary_run.json` records a 3,720-second observation timeline that starts
after traffic begins. They are separate intervals; the imported run includes
startup and the observation period instead of stopping after 900 seconds.
`--workload-start` explicitly moves the common workload start, and `--run-time`
sets a duration measured from that start. The manifest records the selected
time origin and horizon so overrides remain reviewable.

The archived timeline contains only sleep events. Importing it adds no network
attacks. Non-sleep actions require separate adversary integration and are
rejected by this bundle workflow. The six-client, four-server topology still
uses the configured primary/backup connections, Obfs4 and Skyhook server links,
and network delays. Generated files require the same Maude libraries and
dependencies as ordinary YAML generation.

## Generated files

The output directory contains:

- The original YAML filename: an unchanged copy of the input configuration
  (`cp4_config.yml` for archived spotchecks). CLI overrides are recorded in the
  manifest rather than changing this copy.
- `test.maude`: the topology, HCS actors, workload, and `initConfig` term in module `TEST`.
- `test-run.maude`: loads the experiment, rewrites `initConfig`, and exits.
- `test_manifest.json`: source configuration, actor/connection mappings,
  selected parameters, workload timing, and modeling assumptions.
- `models/`: converted Maude user models and their JSON inputs.
- `workloads/`: copies of archived client CSVs when importing a bundle.

The generated scenario names actors by their role, such as `ircClient1Actor`,
`ircServer1Actor`, `serverLink2SkyhookClientContentManagerActor`, and
`client1PrimaryMastodonClientUserModelActor`. Each alias expands to its configured
actor, keeping the initial state readable. Source mapping comments connect the
declarations to the YAML clients, servers, and links; runtime addresses and
endpoint names remain the identifiers used by the manifest and fault events.
`serverLink` connects two IRC servers; its HCS `Client`/`Server` names identify
the initiating and receiving protocol roles, not additional IRC chat clients.

Converted models also retain readable source names, such as
`cp4-irc-irc-13-ma-v2` and `cp4-mastodon-client-mastodon-bidi-ma`. Comments at model
imports and user-model actor definitions identify the source profile. The
manifest's `user_models` table is keyed by model operator and records each
model's `source`, `module`, `operator`, and `generated_file`. Each client's
`user_model` binding records its workload actor, address, model, and target;
it is `null` for imported CSV workloads. Each connection's `user_models`
records the client/server HCS user-model bindings when that channel uses them.

`--scenario-name` sets the scenario label in the manifest; output filenames and
module `TEST` stay fixed. For standalone YAML input, this label defaults to the
YAML filename without its extension, and the output directory defaults to the
YAML's directory. Use separate output directories for separate experiments.
Generated files load the repository libraries by absolute path, so keep the
same checkout available when running them.

## Topology and channels

The included reference has four servers, six clients, and three server links:
Obfs4 between servers 1–2, Skyhook between 1–3, and Skyhook between 2–4. Client
primary and backup connections use Mastodon, Iodine, Obfs4, or Racetunnel.

Each connection gets independent IRC endpoints and session state. Mastodon
clients share one backend per IRC server listener by default, including its
buffers, HTTP, codec, and pacing actors. Set `server_mode: multiple` in that
server's `client_channels.mastodon` configuration to use a separate backend for
each HCS connection. Other HCS connections retain independent channel actors.
Public S3 and Mastodon services are shared. Configured buckets, object streams,
and Mastodon hashtags determine which public content an endpoint can receive.
The generator uses the existing protocol models for these operations.

| YAML channel | Maude model | Configuration behavior |
| --- | --- | --- |
| `obfs` or `obfs4` | Obfs4 | `iat_mode: 0` is supported; other modes are rejected. |
| `racetunnel` or `webtunnel` | Webtunnel | Uses the TLS name and upgrade path; port is metadata. |
| `iodine` | Iodine DNS | Query and response bounds are fixed per DNS endpoint using the existing fragment-length parameters. |
| `skyhook` | Skyhook over S3 | Uses both user models, bucket names, and separate object streams. |
| `mastodon` | Bidirectional Mastodon | Uses both user models and configured hashtags; listener `server_mode` selects `single` (shared backend, default) or `multiple`; username is metadata. |
| `direct` | IRC session/link transport | Provides a direct connection for comparison scenarios. |

Skyhook's opaque UUID seeds map deterministically to distinct decimal generation
namespaces, which the existing model advances by integer succession. This
preserves the configured streams without implementing the testbed's object-ID
cryptography.

Mastodon `username` and Webtunnel `port` are retained in the connection manifest.
They do not create account authentication or port-level routing behavior in the
current models. Unknown channel parameters are rejected so spelling mistakes
do not silently select defaults.

Server links must be acyclic; disconnected components are allowed. A client
connection must reference an existing server and a compatible client-facing
channel. Multiple clients are numbered in YAML insertion order. Profile
fractions are assigned using largest remainders, with ties resolved by profile
order. The external runner currently selects only the first network/profile
when producing IRC inputs for a node group; its default reference configuration
has one client and one profile per group.

## Workload and timing

The YAML selects two different kinds of user model. IRC workload profiles come
from `nodes.<node>.client_per_network.<network>.profiles`; they control rooms,
message sizes, and chat timing. HCS profiles come from the channel configuration
and control cover-traffic actions such as posting and fetching. An IRC server
does not run an IRC chat workload merely because its HCS endpoint has a user
model.

For Mastodon and Skyhook, an initiating channel's `user_model_client` selects
its client-side HCS profile, with `user_model` as the fallback. A per-connection
`user_model_server` overrides the receiving server's client-channel default
(`user_model_server`, falling back to `user_model`) for independent backends.
A shared Mastodon listener uses its configured server profile for every client;
a conflicting per-connection override is rejected. Server-to-server links
specify their two profiles with `user_model_client` and `user_model_server`.
Primary and backup connections have separate client-side HCS user-model actor
state; Mastodon connections on the same shared listener reuse its server-side
user-model actor. Clients using the same IRC profile have separate workload
actor state; only the converted model definition is shared.

By default, the generator converts each IRC v2 JSON profile into a stochastic
Maude user model. It sends `actionQ` to the existing `IRC-V2` client; CSV replay
sends `PrivMsgReq` directly to that client. Both enter its send queue so registration,
connection failure, failover, and rejoining rooms remain part of the model.
`input_seed` seeds the experiment; `--seed` overrides it and accepts zero or a
positive integer. Python testbed timelines and Maude stochastic profiles use
different random draw sequences, so their individual messages and timestamps
need not coincide.

HCS delivery reuses `irc-byteseq-interface.maude`. Its `IrcHcsFrame` adds source
and destination endpoint addresses around existing IRC bytes, session-control
messages, or packed batches. Those addresses keep connections separate when
they share a Mastodon topic; the wrapper does not replace `IrcMsg`.

Client sessions and server links both use the shared IRC translation and monitor
logging rules. Each session's `SessionWire` retains its connection generation
around one encoded IRC message, so delayed traffic from an earlier connection is
still rejected. Server input waits for the registration gate before decoding and
logging; expired or superseded input is discarded. Monitor records use endpoint
and IRC actor addresses, with one send/receive record per translated chat message
at each hop. Custom configurations must include an `IrcMonitor` actor, as generated
scenarios already do. `set print attribute off` suppresses console tracing only.

For imported input schedules, provide `--workload-dir` with one CSV per client,
named `alice1.csv`, `alice2.csv`, and so on. The first row lists the channels to
join; subsequent rows contain relative time in seconds, channel, and payload:

```csv
#general,#random
0.5,#general,first message
2.0,#random,second message
```

```sh
python3 -m maude_hcs.generate_cp4 architecture.yaml \
  --out-dir results/cp4-replay \
  --workload-dir recorded-inputs \
  --workload-start 30 \
  --run-time 120
```

Imported CSVs preserve their payloads and relative input times. Delivery times
still depend on the simulated transport, queues, and failures. CSVs must have
nondecreasing, nonnegative times and reference channels declared on the first
row. Inputs after the requested conversation duration are excluded.

Client registration starts at simulation second 1. The default common workload
start is `round(10 + Random(input_seed).uniform(0, max_start_delay), 3)` seconds;
`--workload-start` sets an explicit absolute start. The run ends at that start
plus `conversation_duration`, or plus `--run-time` when supplied. This is a
reproducible simulation schedule: the testbed instead staggers process startup,
waits for all rooms to be joined, pauses for a shared random delay, and
synchronizes traffic to a minute boundary.

These startup defaults apply to standalone YAML generation. Bundle import uses
the recorded client registration and workload times described above.

The run limit is the absolute end time, so it includes the startup offset and
the conversation duration. With seed `1234`, `max_start_delay: 90`, and a
1920-second conversation, the start is `96.981` and the limit is `2016.981`
seconds. Only the generated default start is rounded to milliseconds; explicit
start times, conversation durations, CSV timestamps, and network delays retain
their precision. The same start is used for events, the manifest, and the limit.
The generated constant is named `cp4Limit` to avoid the DNS library's existing
`limit` equation. Regenerate older scenarios and use `cp4Limit` in custom runners.

Generated scenario sections have comments and blank lines that identify the
source configuration, protocol actors, workload, and run timing.

Backup Webtunnel connections begin their handshake on the first IRC connection
message after failover selects them; that message waits in the existing tunnel
queue until the handshake completes. Obfs4 already opens its transport on its
first message, so its backups also remain idle until selected. Primary Webtunnel
connections and server links still start at simulation time zero.

Generated sessions use a 120-second server idle threshold followed by a
120-second pong deadline, matching the current testbed's `ngircd.conf`. The
older baseline replay retains its separate 10/20-second calibration. These are
liveness timers, not immediate detection of a lost connection; buffered writes
and failover proceed according to the client's observed session state.

## Add endpoint failures to an experiment

The CLI does not import the testbed's separate fault-action YAML. To explore a
client failover manually, place a new runner beside the generated experiment
and add reachability events to its initial state:

```maude
sload "test.maude"
rew run({0.0 | nil} initState(1234)
  mkDisconnect(120.0, client1PrimaryLeftEp, client1PrimaryRightEp)
  mkReconnect(420.0, client1PrimaryLeftEp, client1PrimaryRightEp), cp4Limit) .
quit
```

Use the endpoint names from the manifest and keep event times within the run's
limit. `mkDisconnect` and `mkReconnect` change both endpoints. For a change to
only one endpoint, add an event such as
`[120.0, (to client1PrimaryLeftEp from client1PrimaryLeftEp : SetLinkState(false)), 0]`.
Repair restores reachability; it does not reopen an expired session or replay
dropped traffic.

These events control IRC endpoint reachability. The HCS's polling and public
service traffic can continue during the partition. Protocol-level network
loss or resets require events in the network/adversary model instead.

## Network and analysis scope

TCP packet-history recording is enabled by default, matching the generated
observer's `useTcpTPL: true` setting. Use `--no-record-tcp-packets` to skip
storage of packet observations while retaining transport timing, delivery,
and IRC message monitoring. `--record-tcp-packets` explicitly enables recording.
The manifest records `record_tcp_packets`. Full packet histories can be large
and substantially increase runtime and memory use for long cover-traffic runs;
the option does not change the simulated workload or network behavior.

Network latency uses the source network's upstream delay and the destination
network's downstream delay, converting `latency_ms` to seconds. The analytical
TCP and DNS models determine transport behavior. Iodine also includes the DNS
network's upstream and downstream delays as a collapsed forwarding hop between
the client and authority. Resolver caches and root/TLD exchanges are not
instantiated; TCP connection setup uses a local authoritative lookup.
Public S3/Mastodon services
add no configured router delay unless `minio_net`/`mastodon_net` is supplied.
Network labels and `nat` settings are retained in the manifest; the generator
does not instantiate container routing or NAT rules.

`one_way_availability` and `analysis_window_size` are retained as analysis
metadata. They do not automatically run an availability validator or create a
QuaTEx query. Nonempty `tgen` and `adversary` sections are rejected, as are
unsupported network parameters. The architecture YAML does not contain the
testbed runner's separate disconnect/reconnect action file; generating an
architecture alone does not apply those fault actions.
