# Safety boundaries

[← The map](README.md)

The printer reaches 250 °C in a house. Each line below is something that stands between a model, a message or a mistake and a moving printer. Each names where it's enforced.

## The printer moves only after a person

| Boundary | What it stops | Where |
|---|---|---|
| **One hardware node, behind a gate** | Every edge into `print` must come from a gate, and the tests assert it on the compiled job graph | `core/contracts.py` `HARDWARE_NODES`, `ungated_edges`; `tests/test_graph.py` |
| **Consent is per gate and per moment** | Only the latest decision counts, and only if it was made at that gate | `core/contracts.py` `approved_at` |
| **A person arms** | Approval alone starts nothing. Arming is the phone's one-time Start, or the flag typed on the command's own line. It's never in `.env`, a setting, an MQTT message, a Home Assistant entity or a test. **But the flag arms the whole run, not one start** (next row) | `arming.py`; `printer/centauri.py` `live_printer`; `scripts/print_job.py` `_arming` |
| **Under the flag, the broker can start a print** | Nothing stops it. In a flag-armed run the card's Approve starts a print, and the job id and press word it needs are in the retained discovery config. Any client of the broker, or any Home Assistant automation, can send it. The Start checks still run, except the bed | `core/mqtt.py` `approval_buttons`; `orchestrator/daemon.py` `CARD_STARTS_UNDER_FLAG` |
| **The card's Start is held in an unarmed run** | Any client of the broker can send the card's press. Without the flag it's dropped before anything is read | `orchestrator/daemon.py` `CARD_STARTS_UNDER_FLAG` |
| **The phone's Start is bound to a person** | It needs the page's own host and origin, a paired and signed-in phone, and a connection that comes from the home Wi-Fi itself (no proxy headers, not the router or the hub). Its confirm is bound to the phone, the job, the press word and the G-code's hash, and expires | `phone/server.py`, `phone/home.py`, `phone/confirm.py` |
| **The gate's inbox is strict** | Retained, malformed, wrong-job and spent-press commands are thrown away | `orchestrator/daemon.py` |
| **Start re-checks** | The spool, the G-code, part and profile hashes, the nozzle, a printer snapshot, the bed. A check that can't be made holds the start. **The bed is checked on the phone and the terminal only.** Every card Approve is stamped as if its dialog was answered, unchecked | `orchestrator/start.py`, `orchestrator/graph.py` `why_not_start`; `orchestrator/daemon.py` `BED_ON_CARD` |
| **The print node checks again** | The approval, arming, spool, preflight, hash and upload name, each raising rather than going on. The ledger row is written before the start | `orchestrator/graph.py` `print_node`; `printer/centauri.py` `preflight` |
| **Nothing that prepares has a printer** | The queue builds every job graph with `printer=None` | `orchestrator/print_queue.py` `Preparing` |
| **Approvals aren't kept** | After a restart, jobs are ready again but unarmed | `orchestrator/kept.py` |
| **One job live** | An OS lock across processes, one gate at a time, and no offer while a print runs | `orchestrator/live.py`, `orchestrator/print_queue.py` |
| **Tests can't arm** | The test session refuses an armed connection, the real settings and ledger, the live broker and the model, whatever the environment says | `tests/conftest.py` |
| **Parts that never reach the printer** | Nothing in `rounds/`, `bench/`, `refine/` or `study/`, nor `scripts/rounds.py` or `scripts/bench.py`, imports the printer, arming, the job graph or MQTT. `scripts/settings_study.py` imports `print_shop.runtime` for two profile helpers (`bed_type`, `job_profiles`). That module imports the daemon, the printer client and MQTT, but the study builds no printer and calls nothing that does | grep of those paths; `scripts/settings_study.py` |

**Where the spool check has nothing to hold:** with no spool stock set up, there's nothing to compare the loaded spool against. The job runs on what `--nozzle` and `--filament` say. That's by design: "a job with no stock set up has none" (`orchestrator/graph.py` `why_not_start`, `scripts/print_job.py`).

**What a session can and can't do:** a Claude session at the main computer's terminal could type the flag. The code can't tell its keystrokes from a person's. In a flag-armed run, anything that can publish to the broker can start a print through the card. The rule that a session doesn't is the `send-to-queue` skill's ("you never run `scripts/print_job.py`") and the crew's. What a session can't imitate is the phone's Start, which arms one start and checks the bed.

**The outcome card is open to the broker too.** Any client can send `outcome/set/…` and `outcome/submit`, and so record an outcome or say which spool is on after a swap (`orchestrator/outcome.py`). That can't start a print. But the outcome, and a swap's "what's on now", are the person's only by convention on that path.

## The model is never trusted by itself

| Boundary | Where |
|---|---|
| Every model answer is held to a JSON schema by the server, or arrives as tool calls with typed arguments | `expert/client.py`, `rounds/tools.py` |
| A pose must be one of the measured candidates and pass `validate_orientation` | `expert/orientation.py` |
| A setting outside its bound is refused, never clamped | `setup/bounds.py` |
| What an answer or a kept lesson set, the model can't change | `setup/model.py` |
| Supports where an overhang needs them, always tree; no random seam on a fit | `setup/proposal.py` `guard` |
| Nothing the model proposes is applied until the person takes it | `setup/suggest.py`, `setup/review.py` |
| A design run's need passes only on the harness's own check, run again in a fresh container | `rounds/judge.py`, `rounds/needs.py` |
| A study's candidate passes only on Orca's slice and `load`'s figures | `study/reading.py` |
| A model's lessons are candidates until a person reviews them | `rounds/after_action.py`, `study/lessons.py` |
| The model's time and calls are capped, and it isn't told the caps | `setup/loop.py`, `study/loop.py`, `rounds/session.py` `Limits` |

## Model-written code runs only in a sandbox

| Boundary | Where |
|---|---|
| Every command is its own container: no network, read-only image, no capabilities, no new privileges, limits on CPU, memory, PIDs and file size, run as the invoking user | `bench/host.py` `container`, `rounds/box.py` |
| The container sees only the run's `work/` folder. The records sit beside it, out of reach | `rounds/run.py` |
| The host reads and writes `work/` without following links | `rounds/paths.py` |
| The bench's code is mounted read-only, from the checkout that started the run; a run refuses a checkout with uncommitted changes | `bench/host.py`, `scripts/rounds.py` |
| A script's own bench calls are recorded, and a failure from one is never cleared by a pass from the script | `rounds/box.py` |
| A remote host runs the same image, by ID, or nothing | `bench/remote.py` |

## Secrets and a public repository

| Boundary | Where |
|---|---|
| Settings are parsed, never sourced or exported, and never committed | `env.py` |
| CI fails on any address in a tracked file. On the main computer it also fails on any value from the settings | `scripts/check_addresses.py` |
| The model's key is read once and never recorded. Headers that could name a server are dropped | `rounds/send.py`, `expert/client.py` |
| A job's log is redacted | `joblog.py` |
| Design runs, ledgers and jobs live under `~/print-shop/`, off the repository; a design run refuses a root inside it | `rounds/run.py` |
