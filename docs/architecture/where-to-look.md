# Where to look

[← The map](README.md)

From a question to the file that answers it. Paths are under `src/print_shop/` unless they start with `scripts/`, `docs/`, `skills/`, `tests/` or `ha-configs/`.

## The rules

| Question | Look in |
|---|---|
| What's the safety contract? | `CONTRACTS.md`, `core/contracts.py` |
| What does a job's state hold? | `core/state.py` |
| Who can arm a start, and how? | `arming.py` |
| What does Start check? | `orchestrator/start.py`, `orchestrator/graph.py` `why_not_start`, `inventory.py` |
| What does the print node do before the printer moves? | `orchestrator/graph.py` `print_node`, `printer/centauri.py` |
| What keeps tests off the real machine and services? | `tests/conftest.py` |

## The job

| Question | Look in |
|---|---|
| How does one job start, from the command line? | `scripts/print_job.py`, `runtime.py` `build_run` |
| What are the job graph's nodes and edges? | `orchestrator/graph.py` `build_graph` |
| How is a gate published, waited on and resumed? | `orchestrator/daemon.py` (`_handle_interrupt`, `_resume_job`) |
| How is a mesh measured? | `ingest/analyzer.py` |
| Which poses are candidates? | `ingest/orientation.py` |
| How does the model choose a pose, and what checks it? | `expert/orientation.py` |
| How is the model called at all? | `expert/client.py` |
| Which questions are asked, and how are they checked? | `setup/questions.py`, `setup/intake.py`, `setup/own_words.py` |
| How are settings proposed and refused? | `setup/__init__.py` `Proposer`, `setup/model.py`, `setup/proposal.py`, `setup/bounds.py` |
| What does the print loop do with its tools? | `setup/loop.py` |
| How do the model's proposals arrive during the review? | `setup/suggest.py`, `setup/waiting.py` |
| What's offered from a similar past print? | `setup/similar.py`, `setup/offer.py`, `setup/doubts.py` |
| How is a slice read back? | `setup/reading.py`, `slicer/gcode.py` |
| How is Orca run, and with which profiles? | `slicer/orca.py`, `slicer/store.py`, `profiles/` |
| What can the person type at the review? | `setup/review.py` |
| How are several parts put on one plate? | `orchestrator/plate_job.py`, `slicer/arrange.py`, `plate.py` |
| How does a hand-sliced file go through? | `sliced.py` |
| How is a finished run printed again? | `reprint.py`, `desk/again.py` |
| How is a pause, a swap or an insert set? | `setup/pauses.py`, `orchestrator/spools.py` |
| How is the outcome watched and asked? | `orchestrator/outcome.py`, `outcome_words.py` |
| Where is the ledger's schema? | `ledger.py` |
| What's in the spool stock? | `inventory.py`, `scripts/stock.py` |

## The queue and the screens

| Question | Look in |
|---|---|
| How does a file get into the queue? | `scripts/send.py`, `orchestrator/sending.py`, `skills/send-to-queue/SKILL.md` |
| How does the queue prepare, order and offer jobs? | `orchestrator/print_queue.py`, `orchestrator/kept.py` |
| What does the terminal's queue prompt do? | `queue_terminal.py` |
| What does the phone page serve, and who may use it? | `phone/routes.py`, `phone/server.py`, `phone/home.py`, `phone/phones.py`, `phone/confirm.py` |
| How does a phone answer the same questions as the terminal? | `phone/session.py`, `phone/one_job.py` |
| What does Home Assistant see and send? | `core/mqtt.py`, `ha-configs/` |
| What does the read-only desk show? | `desk/`, `scripts/print_desk.py` |
| Why did a queue run stop? | `~/print-shop/jobs/logs/` (`runlog.py`) |

## Designs, the bench and studies

| Question | Look in |
|---|---|
| How does a design run go, end to end? | `docs/rounds.md`, `rounds/run.py`, `scripts/rounds.py` |
| What tools does the design model have? | `rounds/tools.py`, `rounds/toolsets.py` |
| How is a design model call made, retried and compacted? | `rounds/session.py`, `rounds/send.py` |
| What checks a design at `done`? | `rounds/judge.py`, `rounds/needs.py`, `rounds/standing.py`, `rounds/downward.py`, `rounds/end_checks.py` |
| What's in the folder to print from? | `rounds/review.py` |
| What does the design model read about how to design? | `rounds/skills/`, `rounds/skills.py` |
| How is the bench sandboxed? | `bench/host.py`, `rounds/box.py`, `rounds/paths.py` |
| What does each bench command check, and how is it checked twice? | `docs/bench.md`, `bench/cli.py` |
| How are strength checks done? | `bench/load.py`, `bench/bend.py`, `bench/fit_on.py`, `bench/cae-image/` |
| How do remote bench hosts work? | `bench/remote.py`, `bench/pool.py` |
| How does the slicing pass after approval work? | `refine/` |
| How does a settings study run? | `docs/settings-study.md`, `study/loop.py`, `scripts/settings_study.py` |
| How are studies queued from an approval? | `study/orders.py`, `scripts/rounds.py` `_studies` |
| How are regions sliced in Orca? | `slicer/regions.py`, `slicer/joints.py`, `scripts/slice_regions.py` |

## Lessons

| Question | Look in |
|---|---|
| Print lessons: drawn, reviewed, given | `setup/lessons.py`, `scripts/print_lessons.py`, `docs/print-lessons.md` |
| Design lessons | `rounds/lessons.py`, `rounds/after_action.py` |
| Study lessons | `study/lessons.py` |
| The print-settings knowledge the model reads | `skills/print-settings/` |

## The other deep pages

- [`docs/runbook-first-print.md`](../runbook-first-print.md): running a print, the queue and the phone, step by step.
- [`docs/rounds.md`](../rounds.md): design runs in full.
- [`docs/bench.md`](../bench.md), [`docs/pieces.md`](../pieces.md): the bench's commands.
- [`docs/settings-study.md`](../settings-study.md): the settings study in full.
- [`docs/print-lessons.md`](../print-lessons.md): print lessons in full.
