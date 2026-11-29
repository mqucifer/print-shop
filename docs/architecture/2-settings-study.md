# 2 · The settings study

[← The map](README.md)

A **settings study** looks for print settings that make a part strong enough with less filament or time than the profile's defaults. The settings it varies are walls, top and bottom shells, infill density, pattern and angle, wall order, and regions of their own settings round the joints. The local model chooses what to try. Code slices each try through Orca and reads its strength with the bench's `load`, under each of the part's load cases. The result is a table and a recommendation, `study.md`, **for a person to read.** Nothing is printed, armed or sent to the queue. The deep page is [`docs/settings-study.md`](../settings-study.md).

## How a study starts

There are two ways in:

- **By hand:** someone runs `scripts/settings_study.py run PART.stl --assembly A.json --part NAME --nozzle … --filament … --case 'NAME=LOAD ARGS'`.
- **Queued on a design run's approval:** where the approved run has a load need, `rounds.py resume --approve` queues a study per part and starts a detached worker, `settings_study.py work` (`scripts/rounds.py` `_studies`, `study/orders.py` `on_approval` and `start_worker`). A person can also flag a run with `settings_study.py queue RUN --by WHO`, and retry a failed order with `retry`. The worker runs from the main checkout's environment, never from a worktree (`study/orders.py`).

## A study, step by step

```mermaid
flowchart TD
  classDef code fill:#dde7f5,stroke:#3d6aa8,color:#111
  classDef model fill:#fbe9c6,stroke:#b07800,color:#111
  classDef person fill:#d9f0d5,stroke:#2f7d29,color:#111

  A["Check inputs: pose fits the bed,<br/>layers axis, cases, limits"]:::code
  B["Read the profile's defaults first<br/>(slice + load per case)"]:::code
  C["Model chooses a candidate"]:::model
  D{"Bounds, limits, strategy,<br/>duplicate, budget"}:::code
  E["Orca slices it; load reads<br/>each case in a container"]:::code
  F["Model waits for readings,<br/>chooses again or recommends"]:::model
  G{"Recommendation passes<br/>every case? Enough own tries?"}:::code
  H["study.md, study.json,<br/>candidate lessons"]:::code
  I["A person reads it;<br/>a reviewer checks the lessons"]:::person

  A --> B --> C --> D
  D -- "refused: reason back to the model" --> C
  D -- ok --> E --> F
  F --> C
  F -- recommend --> G
  G -- "refused: reason back" --> F
  G -- ok --> H --> I
```

| Step | Who decides | Where |
|---|---|---|
| Whether the pose fits, the layers' axis, which poses may be tried | Code | `scripts/settings_study.py` `run` |
| Which candidates to try, when to wait, which to recommend and why | **The local model** | `study/loop.py` |
| Whether a candidate is allowed at all | Code: setting bounds and region rules (`study/candidate.py`), the Sponsor's limits (`study/limits.py`), the strategy and the read budget (`study/strategy.py`), no repeats | `study/loop.py` `_read` |
| Time and grams | Orca's slice | `study/reading.py` |
| Whether it's strong enough | The bench's `load`, under each case, in a no-network container | `study/reading.py`, `bench/load.py` |
| Whether the recommendation may stand | Code. It refuses a candidate still reading or one that fails a case. It refuses `none` while any candidate passes, and a recommendation before the model has read two candidates of its own, unless the budget is spent | `study/loop.py` `_recommend` |
| What to do with it | **A person.** It isn't wired to any gate | — |

## The model's call

- **The call:** `study/loop.py`, `chat_with_tools` through the proxy, with `setup/model.py` `setup_llm` (`crew-code-think`).
- **What it's told** (`_SYSTEM`): study the trade-off, not the defaults restated; choose for where and which way the part is stressed; work inside a strategy that code holds it to. It ends: "Nothing is printed: the Sponsor decides at the gate." Its first message has the part, the profile's settings, the cases, the limits, the joints, the poses, the defaults' reading, the strategy, and kept study lessons.
- **Its tools:**
  - `published`: read-only text about infill patterns (`study/published.py`).
  - `read`: queues a candidate. **This one has an effect:** it slices in Orca and runs `load` containers, and writes files under `candidates/NAME/`.
  - `wait`: waits for readings.
  - `past_studies`: read-only kept lessons.
  - `recommend`: ends the study.
- **Limits:** 40 calls, 6 hours, 10 candidates, and a budget of strength reads (`study/loop.py`, `study/strategy.py`).
  - A cut-off answer is nudged and counted.
  - A timeout or an unreachable model ends the study with no recommendation.
  - A refusal goes back to the model as the tool's answer.
  - An Orca or `load` failure is that candidate's answer, not a crash.

## What comes out

- `study.md` (the table against the defaults, with each candidate's Orca project linked), `study.json` and `candidates/` in the `--out` folder. A queued study writes under its design run's `studies/` folder.
- Rows in the **shop ledger**: `settings_studies` and `study_reads`. The model's findings, and one lesson code draws from the recommendation, go to `study_lessons` as **candidates** (`study/lessons.py`). A reviewer accepts, edits or rejects them (`settings_study.py lessons …`). A kept lesson reaches later studies of parts with the same traits ([lessons](6-lessons.md)).
- An order in the **design ledger**'s `study_orders`, for a queued study.

**A study's recommendation doesn't reach a print.** Outside `study/`, only `scripts/settings_study.py`, `scripts/rounds.py` (to queue one) and `ledger.py` (for its tables) import it. To use it, a person types the settings as corrections at the job's review, or sends the part with `suggest=` values, which arrive unticked.

## Slicing by region, by hand

`scripts/slice_regions.py PART.stl --nozzle … --filament … --print PRINT.json` is the same region machinery without a model. It slices a part with regions of their own walls, shells and infill, as Orca's own modifiers in an Orca project, and again without them. It reads from the layers what Orca built in each region (`slicer/regions.py`). The regions come from the person's `--print` file, or from `--joints`, where code puts a region round each joint the design run names (`slicer/joints.py`). A joint it can't find becomes a note, not a guess. Nothing goes to the printer.
