# 1 · Designing a part: the rounds and the bench

[← The map](README.md)

A **design run** is the local model designing one part. The model writes a CadQuery script, runs it, asks the bench about the geometry, and changes the script, round after round. It calls `done` when it thinks the part meets its needs. Then the harness checks everything itself, and a person decides. The deep pages are [`docs/rounds.md`](../rounds.md) and [`docs/bench.md`](../bench.md). This page is the shape of it.

Nothing here touches the printer. No module in `src/print_shop/rounds/`, `src/print_shop/bench/` or `src/print_shop/refine/`, nor `scripts/rounds.py` or `scripts/bench.py`, imports the printer, the arming, the job graph or MQTT.

## A run, start to end

```mermaid
stateDiagram-v2
  direction TB
  [*] --> Intake: rounds.py start
  Intake --> Questions: model asks
  Questions --> Intake: answers, resume
  Intake --> Rounds: breakdown, needs
  Rounds --> Pick: asks
  Pick --> Rounds: picked, resume
  Rounds --> Judged: model calls done
  Judged --> Rounds: a need fails
  Judged --> Rounds: end checks fail
  Judged --> Met: every need passes
  Met --> Rounds: sent back
  Met --> Approved: approved
  Met --> Closed: closed
  Rounds --> Ended: a named ending
  Approved --> AfterAction
  Closed --> AfterAction
  AfterAction --> [*]
  Ended --> [*]
```

Questions, Pick and Met are the stops where a person acts. At Met, the person approves, sends back or closes. At Judged, code decides. Everything else is the model's. A person can also close a run that ended or is waiting at any stop.

Each stop (`questions`, `ask`, `met`) writes what the person must do and **exits** with code 10 (`scripts/rounds.py`, `rounds/run.py` `WAITING` and `what_next`). Nothing in `rounds/` sends a notification. Someone has to see the terminal, or run `rounds.py status NAME`.

| Step | Who decides | Where |
|---|---|---|
| Start a run | A person or a Claude session runs `scripts/rounds.py start`. It refuses a checkout with uncommitted changes, and a proxy that doesn't list the alias | `scripts/rounds.py` `_ready`, `rounds/run.py` `Run.start` |
| Intake: how the part is built, questions, needs | **The local model**, with tools that write the run's own records. `needs` is refused until `breakdown` has named the parts and their joins | `rounds/tools.py`, `rounds/needs.py`, `rounds/breakdown.py` |
| Answers to its questions | **A person**, or someone signed as their stand-in, writes `questions/N.answers.md` and runs `resume` | `rounds/run.py` |
| Rounds: write, run, bench | **The local model** writes Python files in `work/`, and runs them and the bench in containers | `rounds/tools.py` `write`, `edit`, `run`, `bench` |
| A pick by eye | **A person** writes `asks/N/pick.json`, signed `"by": "sponsor"` or `"stand-in: <who>"` | `rounds/run.py` `_who_decides` |
| Whether a need passes | **Code.** At `done` the harness runs the script again from a clean copy, then runs each need's check in a fresh container where no model code ran | `rounds/judge.py`, `rounds/needs.py` |
| Checks no need asked for | **Code**: thin features on every part, downward faces as it lies on the bed, parts printed together overlapping, and the stained-glass checks on every frame | `rounds/standing.py`, `rounds/downward.py`, `rounds/run.py` |
| The lip rule those stained-glass checks hold each pane to | **A person**, from the request, with `start` or `resume --glass-lips [FRAME=]FULL,LEAST,MINVIS`, a frame's own where frames were built at different shares. The model can't set it: a `glass` giving one is refused. With none, `capture`'s own | `scripts/rounds.py`, `rounds/standing.py` `lips_from` |
| Whether a held part goes on and holds | **Code**: the end checks, `fit-on` and `bend`. If they fail, the harness sends the part back itself and restarts the conversation from the record | `rounds/end_checks.py`, `rounds/run.py` `SENT_BACK` |
| Approve, send back, close | **A person** (or a named stand-in), with `resume --approve`, `--send-back` or `--close`. No model call is made to record it | `scripts/rounds.py`, `rounds/run.py` `approve` |
| After-action review | **The local model** writes lessons and scores the lessons it was given. They're kept as candidates for a reviewer | `rounds/after_action.py` |
| Refinement pass | **A person or session** runs `rounds.py refine` after approval. Orca slices the approved parts, and code writes findings and proposals. A person approves or rejects each proposal with `rounds.py proposal`. No model call | `refine/refinement.py`, `refine/proposals.py` |

**Approval also queues settings studies.** Where the run has a load need, `resume --approve` queues a study of each part's settings and starts a worker to run them. It can't undo the approval: whatever goes wrong is only reported (`scripts/rounds.py` `_studies`, `study/orders.py` `on_approval`). See [the settings study](2-settings-study.md).

**What leaves a design run is files.** `review/` is the folder to print from, written when the run stops for approval (`rounds/review.py`). Nothing sends it to the print queue. A session or the person runs `scripts/send.py` on its files ([into the queue](3-into-the-queue.md)), and the part's design context goes with it (`orchestrator/sending.py`, `setup/context.py`).

## The model's call, and what holds it

One transport serves every call: `rounds/send.py` `Sender` streams `POST /chat/completions` to the proxy with the alias `crew-code-think`. It reads the key once, never records it, and drops headers that could name a server.

| Call | Asked | Tools it gets | Checked by | Failure |
|---|---|---|---|---|
| The design session (`rounds/session.py` `Session._call`) | Design the part to the request, through tool calls | Write and read in `work/`. Run scripts and bench commands in containers. Read skills. Write the run's own records: `questions`, `breakdown`, `needs`, `ask`, `send_ask`, `done`, `set_aside`, `restate`, `fact`, `mark_facts`, `lessons` (look-up), `blocked` (`rounds/tools.py`) | The harness at `done`, as above. A `DISAGREE`, `NO ANSWER` or `UNREAD` reading never passes a need (`rounds/needs.py`). The bench refuses any command outside the run's toolset (`rounds/toolsets.py`) | Server errors are retried. A conversation over the model's window is compacted, and if that's not enough a new conversation starts from the record. Replies without a tool call, rounds that change nothing, and the caps on calls, rounds and model time each end the run with a named ending (`rounds/session.py` `Limits`, `rounds/run.py`). The model isn't told the limits |
| The after-action review (`rounds/after_action.py`) | What worked, what didn't, what it would do first next time | `read` and `after_action` only | Each lesson checked against the ledger, kept as `candidate` | A named row in `after_actions`. The decision stands, and `rounds.py after-action NAME` tries again |
| A replay (`rounds/replays.py` `_one_try`, run by `rounds.py replay`) | A recorded call sent again with one change (a skill's text, a reply, a lesson, a tool's spec), a few times over | None run. A skill read is answered with its text | Nothing: a person compares the replies. It writes only under `~/print-shop/replays/`, never in the run | Recorded in the replay's folder |

What the model only *claims* is kept as the model's word and decides nothing. That covers its `fix_shape` and `closing` on `done`, its declaration of glass, and its own `blocked` ending (`rounds/ledger.py`, `rounds/standing.py`).

**Skills** are written for the local model, not for Claude: `src/print_shop/rounds/skills/` (CadQuery, the bench, and designing stained glass, enclosures and furniture). The ones a toolset needs are given whole at the start (`rounds/skills.py`, `rounds/toolsets.py`).

## The bench

The bench is a set of command-line checks on geometry, run as `scripts/bench.py <command>` or from inside a design run. Every answer comes with a second check by a different method. Exit 0 means fine, 1 means both methods agree it's wrong, 2 means no answer, and 3 means a usage error (`bench/cli.py`, `bench/report.py`).

```mermaid
flowchart LR
  H["Host process<br/>(rounds, study, bench.py)"] -- "docker run, per command" --> C
  subgraph C["Container: --network none, read-only,<br/>no capabilities, CPU, memory and PID limits"]
    W["/work<br/>(the run's work folder)"]
    B["/opt/bench<br/>(the checkout's bench code, read-only)"]
  end
  H -. "docker -H ssh://…<br/>same image by ID" .-> R["Another Docker host<br/>(optional)"]
```

- **Two images.** `print-shop/bench` holds CadQuery, Manifold, Shapely and VTK. `print-shop/cae` holds FreeCAD, gmsh and CalculiX for the strength checks (`fit-on`, `bend`, `load`, `optimise`) (`bench/host.py`, `bench/image/`, `bench/cae-image/`). Neither image holds the bench's own code. The checkout's `src/print_shop/bench` is mounted read-only, so a run uses the code it was started from.
- **Every command is its own container** (`bench/host.py` `container`, `rounds/box.py`). Nothing a script starts outlives it. Files go in and out only through the mounted folder, and the host reads them back without following links (`rounds/paths.py`).
- **A script may call the bench itself.** Those calls are recorded, and a `FAIL` from one is held. No pass from a script clears it (`rounds/box.py`).
- **Other hosts** run the same container over SSH, refused unless the image ID matches (`bench/remote.py`, `bench/pool.py`). They're used by settings studies, and by a design run's `load` that ran out of memory when the run was started with `--offer-memory`.

The commands, first method and second check, are tabled in [`docs/bench.md`](../bench.md). In short:

- **Size and shape:** `info`, `faces`, `edges`, `slice`, `thickness`, `wall`.
- **Fit between parts:** `clearance`, `fit-on`, `fit-bed`.
- **Printability:** `thin`, `pause`, `readback`.
- **Stained glass:** `panes`, `capture`, `light`, `layout`, `pieces`.
- **Strength:** `bend`, `load`, and `optimise`, which gives a reference shape only and can't be a need (`rounds/needs.py`).
- **Pictures and parameters:** `render`, `params`, `rays`.

## Where a run's things live

The design runs are under `~/print-shop/design-runs/`, off this repository; `start` refuses a folder inside it (`rounds/run.py`). One session runs under a root at a time (`.session.lock`). For each run:

- `work/` is the only folder a container sees. It holds `references/`, `record/` and `scratch/`.
- Beside `work/`, where no container reaches: `request.md`, `events.jsonl` (every call as sent), `state.json`, `needs/`, `questions/`, `breakdowns/`, `asks/`, `rounds/NNN/` (what was judged and read), `approvals/`, `review/`, `refinements/` and `summary.json`.
- The **design ledger** is `ledger.sqlite` beside the runs. It holds runs, rounds, readings, bench calls, picks, decisions, lessons, refinements and study orders. Its tables are only ever added to (`rounds/ledger.py`).
