# How print-shop works

This is the map of print-shop for someone who hasn't followed the details. It covers the whole flow, from an idea for a part to a print on the bed and what was learned from it. Above all, it says **who decides at each step**. The rest of `docs/` goes deep on one area each. This page and the ones beside it go wide.

Everything here was read from the code at the commit this page landed with. Each claim names the file it comes from, so you can check it. Where an older doc or a docstring says something else, the code is what's described here.

## Who decides: the four kinds

Each step in print-shop is decided by one of four kinds of decider. The diagrams use a colour for each.

| Decider | What it is | Can it move the printer? |
|---|---|---|
| **Code** | Plain Python in this repository: measuring, checking, slicing through Orca, bookkeeping Only after a person has armed it: one start from the phone, or a whole run with the flag ([safety](safety.md)) |
| **The local model** | An open-weights model on a GPU machine at home. It's reached only through the LiteLLM proxy on the main computer, which is OpenAI-compatible (`src/print_shop/expert/client.py`, `src/print_shop/rounds/send.py`) | Never. It has no tool that touches the printer, and everything it says is checked by code or a person |
| **A Claude session** | Claude Code, running in this or another repository. It is outside print-shop's code: it runs the scripts, and print-shop never calls it | Never by design. It may *send* files to the queue (`skills/send-to-queue/SKILL.md`) |
| **The person** | The Sponsor, at the main computer's terminal, on their phone, or in Home Assistant Yes. A person arms one start, on the phone, or a whole run, with `PRINT_AGENT_ALLOW_HARDWARE=1` on the command line (`src/print_shop/arming.py`) |

The rule behind all of it is in [`CONTRACTS.md`](../../CONTRACTS.md): **a model proposes, a validator disposes, and nothing reaches the printer without a human.**

## The whole flow

Each box is a stage. Its colour is who has the last word there, and its lines say who does what.

```mermaid
flowchart TD
  classDef code fill:#dde7f5,stroke:#3d6aa8,color:#111
  classDef model fill:#fbe9c6,stroke:#b07800,color:#111
  classDef claude fill:#eadcf5,stroke:#7444a6,color:#111
  classDef person fill:#d9f0d5,stroke:#2f7d29,color:#111

  D["<b>1 · Design a part</b> (optional)<br/>model: writes CadQuery in rounds<br/>code: re-runs it, checks every need<br/>person: approves, sends back, closes"]:::person
  S["<b>2 · Settings study</b> (optional)<br/>model: picks candidate settings<br/>code: slices, reads strength, holds limits<br/>person: reads the table"]:::person
  Q["<b>3 · Into the queue</b><br/>Claude session or person: sends files<br/>code: copies, checks suggestions"]:::claude
  P["<b>4 · Prepare</b> (no printer)<br/>code: measures, slices, applies lessons and guards<br/>model: proposes questions, pose, settings<br/>person: answers, reviews, says ok"]:::person
  G["<b>5 · Approval gate and Start</b><br/>person: bed clear, Start, arms<br/>code: checks spool, files, printer"]:::person
  R["<b>6 · Print</b><br/>code: last checks, ledger row,<br/>upload, start"]:::code
  O["<b>7 · Outcome</b><br/>code: watches the printer<br/>person: says how it came out"]:::person
  L["<b>8 · Lessons</b><br/>code or model: draft candidates<br/>person: reviews them"]:::person

  D -- "approval queues a study<br/>where a need carries load" --> S
  D -. "someone runs send.py" .-> Q
  S -. "someone types it<br/>at the review" .-> P
  Q -- "while the queue is open" --> P
  P -- "ok: ready, not approved" --> G
  G -- "armed" --> R --> O --> L
  D -- "after-action review" --> L
  L -. "kept lessons reach<br/>later work" .-> P
```

Solid arrows are made by code. **Dotted arrows are hand-offs nothing in the code makes:** a person or a session has to move the work on ([the seams](#the-seams-where-work-waits-for-someone)). A file can also skip stages 1 to 3: `scripts/print_job.py PART.stl` starts at stage 4.

## The stages, a page each

1. [Designing a part: the rounds and the bench](1-design-rounds.md). The local model writes and changes a part's CAD script in rounds. A sandboxed bench answers its questions about the geometry, and the harness checks the result itself.
2. [The settings study](2-settings-study.md). The local model searches a part's walls, infill and so on for strength, filament and time. Every candidate is sliced and loaded by code. The output is a table for a person, and it never reaches a print by itself.
3. [Into the queue](3-into-the-queue.md). Files are sent by a Claude session or the person. The queue keeps them, prepares them while a print runs, and offers them one at a time.
4. [Preparing a job](4-preparing-a-job.md). The job graph covers measuring, the pose, the questions, the settings, slicing and the review. This is where most of the local model's calls are.
5. [Start, print and outcome](5-start-print-outcome.md), boxes 5 to 7. The approval gate, the ways a person arms a start, the checks before the printer moves, and how the outcome is recorded.
6. [Lessons](6-lessons.md), box 8. Three separate stores of lessons, for prints, designs and studies. Code or the model drafts them, a person reviews them, and code hands kept ones to later work.

Across the stages:

- [Stores, processes and services](stores-and-services.md): what runs where, what talks to what, and every file and database.
- [Safety boundaries](safety.md): each thing that stands between a model, a message or a mistake and a moving printer.
- [Where to look](where-to-look.md): an index from a question to the file that answers it.

## Where the AI sits

There are nine places where print-shop calls the local model, and none where it calls Claude. Eight do work, and each is checked before anything uses its answer. The ninth, a replay, is a tool for testing prompts that changes nothing.

```mermaid
flowchart LR
  classDef model fill:#fbe9c6,stroke:#b07800,color:#111
  classDef code fill:#dde7f5,stroke:#3d6aa8,color:#111
  classDef person fill:#d9f0d5,stroke:#2f7d29,color:#111

  subgraph JOB["A print job (crew-code / crew-code-think)"]
    M1["Orientation call<br/>expert/orientation.py"]:::model --> C1["validate_orientation<br/>via propose_validate"]:::code
    M2["Intake questions<br/>setup/questions.py"]:::model --> C2["bounds.check per option;<br/>two fixed questions added"]:::code
    M3["Settings call<br/>setup/model.py"]:::model --> C3["bounds, skill groups,<br/>answers and lessons win; guard"]:::code
    M4["Print loop with tools<br/>setup/loop.py"]:::model --> C4["_propose checks, then<br/>replayed through Proposer"]:::code
    M5["Doubts on a past print's offer<br/>setup/doubts.py"]:::model --> C5["can only untick"]:::code
  end
  subgraph DES["A design run (crew-code-think)"]
    M6["Design session<br/>rounds/session.py"]:::model --> C6["judge, needs, standing<br/>and end checks"]:::code
    M7["After-action review<br/>rounds/after_action.py"]:::model --> C7["lessons kept as candidates"]:::code
    M9["Replay of a recorded call<br/>rounds/replays.py"]:::model --> C9["no tools run; writes only<br/>under replays/"]:::code
  end
  subgraph ST["A settings study (crew-code-think)"]
    M8["Study loop with tools<br/>study/loop.py"]:::model --> C8["candidate bounds, limits,<br/>strategy; Orca and load decide"]:::code
  end
  C1 --> H1["review or mesh/pose gate"]:::person
  C2 --> H2["person answers"]:::person
  C3 --> H3["review: take N or not"]:::person
  C4 --> H3
  C5 --> H3
  C6 --> H6["approve, send back, close"]:::person
  C7 --> H7["lesson reviewer"]:::person
  C8 --> H8["reads study.md"]:::person
  C9 --> H9["a person compares replies"]:::person
```

| # | Call site | What it's asked | What it can touch | What checks it | When the call fails |
|---|---|---|---|---|---|
| 1 | `expert/orientation.py` `propose_orientation` | Pick one of six candidate poses, from their overhang, bed contact and height | Nothing. It returns `{rotation_deg, rationale, confidence}` | `validate_orientation`, inside `core/contracts.py` `propose_validate` (up to 3 tries; an unfixable fault goes straight to a person) | A geometric pose chosen by code (`propose_geometric`), checked the same way (`orchestrator/graph.py` `orient_by_call`) |
| 2 | `setup/questions.py` `propose_questions`, through `setup/__init__.py` `Proposer` | Up to four multiple-choice questions about features that matter, each option naming what it would set | Nothing. Its JSON is held to a strict schema | `bounds.check` drops any option out of bounds, a question left with fewer than two options is dropped, and exactly one option is recommended. print-shop's own two questions (purpose, what's seen) are added by code | The person gets only the two fixed questions, and is told why |
| 3 | `setup/model.py` `propose_by_model` | Changes to the preset settings where this part gives a reason, citing the print-settings skill | Nothing. At most 12 changes | Refused if out of bounds, outside the skill groups loaded, already set by an answer or a lesson, or a duplicate; then `proposal.guard` | Recorded and never retried. The proposal goes on without the model's changes |
| 4 | `setup/loop.py` `run` (the print loop) | Choose the pose and settings, slicing to see the result | `slice` (Orca on the main computer, files in the job's folder), `orca_setting` and `past_prints` (read-only), `ask`, `propose` | `_propose`: the pose must be a candidate and pass `validate_orientation`, every value must pass `bounds.check`, and nothing the person refused. The reply then goes through the same checks as call 3 | 16 calls or 900 s at most. Past that, or with the model unreachable, the job uses calls 1 and 3 and says so |
| 5 | `setup/doubts.py` | Which settings offered from a similar past print the differences put in doubt | Nothing. It names offered keys only | Keys must be ones offered. A doubt only unticks an item (`setup/offer.py`) | Logged. The offer stands, and the review never waits for it |
| 6 | `rounds/session.py` `Session._call`, sending through `rounds/send.py` | Design the part: write CadQuery scripts and run them, ask the bench, state needs, call `done` | Files in the run's `work/` folder. Scripts and the bench run in fresh containers with no network (`bench/host.py`) | At `done` the harness runs the script again from a clean copy and runs every need's check itself (`rounds/judge.py`, `rounds/needs.py`, `rounds/standing.py`, `rounds/end_checks.py`). The model's word never passes a need | Retried on server errors; a full window is compacted, then a fresh conversation from the record. Each kind of stall has a named ending |
| 7 | `rounds/after_action.py`, on the same session | What worked and what didn't, as lessons, and scores for the lessons it was given | `read` and `after_action` only | Each lesson is checked against the ledger and kept as a `candidate` | A named row in `after_actions`. The decision stands |
| 8 | `study/loop.py` (`chat_with_tools`) | Find settings that pass every load case with less filament or time than the defaults | `read` queues a candidate: Orca slices it and the bench's `load` runs per case. `published`, `past_studies` and `wait` only read or wait. `recommend` ends the study | `study/candidate.py` bounds, `study/limits.py`, `study/strategy.py`. Pass or fail comes from `load`'s figures, not from the model | Cut off: nudged and continued. Timeout: the study ends without a recommendation |
| 9 | `rounds/replays.py` `_one_try`, sending through `rounds/send.py` (`scripts/rounds.py replay`) | A recorded design call, sent again with one change, to see whether the change helps | Nothing. It runs no tool the reply asks for, except answering a skill read with the skill's text. It writes only under `~/print-shop/replays/`, never in the run | Nothing needs to: a person reads the replies. Nothing is decided by them | Recorded in the replay's folder |

Two aliases on the proxy are used. `crew-code` has thinking off, and serves only the orientation call (`expert/client.py` `DEFAULT_MODEL`). `crew-code-think` serves everything else (`setup/model.py` `DEFAULT_MODEL`, `rounds/send.py` `ALIAS`). The model's answers are streamed where a person might be waiting, so each call can be ended (`expert/client.py`).

**What a Claude session does, by code fact:**

- **It sends files to the queue.** `scripts/send.py` takes `--by "Claude, in the … session"`. It has no option to answer, approve, arm or start, and it ignores `PRINT_AGENT_ALLOW_HARDWARE` (`orchestrator/sending.py`).
- **It can run a design run's commands** (`scripts/rounds.py start`, `resume`) and relay its questions.
- **It can sign a design decision or a lesson review** as `stand-in: <who>` or `reviewer: <who>` (`rounds/run.py` `_who_decides`, `rounds/lessons.py` `signed`). Code checks the signature's form, not who typed it. The record keeps who signed, so a stand-in's pick never passes for the Sponsor's.
- **It is told never to run `scripts/print_job.py`** (`skills/send-to-queue/SKILL.md`). That is an instruction, not a lock. The code can't tell a session typing `PRINT_AGENT_ALLOW_HARDWARE=1` from a person. And in a run armed that way, anything that can publish to the broker can start a print through the card's Approve ([safety](safety.md)). What a session can't imitate is the phone's Start: a signed-in phone, on the home Wi-Fi, judged by the network connection itself.

## Who decides, stage by stage

| Stage | Code | Local model | Claude session | Person |
|---|---|---|---|---|
| Design run | Re-runs scripts, runs every check, records everything, sends a part back when its end checks fail | Writes the part, states its needs, asks questions, writes its after-action review | May start and resume runs, relay questions, sign as a stand-in | Writes the request, answers, picks, approves, sends back, closes |
| Settings study | Bounds, limits, slicing, strength readings, pass or fail | Chooses candidates and which to recommend | — | Sets limits, reads the table, uses it or not |
| Into the queue | Copies, refuses duplicates, checks a sender's suggestions against bounds | — | Sends files with notes and suggestions | Sends or adds files, opens the queue, orders and holds jobs |
| Preparing | Measures, slices, reads the slice back, applies kept lessons, guards supports and seams | Proposes questions, a pose and settings, and doubts | — | Answers, takes or turns down each proposal, corrects, says `ok` |
| Start and print | Checks spool, files and printer; writes the ledger row before the start; uploads | — | — | Confirms the bed is clear, presses Start, arms it |
| Outcome and lessons | Watches the printer read-only; drafts candidate lessons | Drafts design and study lessons | May sign a lesson review as `reviewer:` | Records the outcome; accepts, edits, rejects lessons |

## The seams: where work waits for someone

Code never moves work across these. Each waits until a person, or a session acting for them, does something.

1. **A design run stops and exits.** At its questions, at a pick, and when every need passes, the process writes files and exits with code 10 (`scripts/rounds.py`). Nothing notifies anyone. Someone reads the terminal or runs `rounds.py status`, writes the answers, and runs `resume`.
2. **An approved design doesn't reach the queue by itself.** Nothing in `rounds/`, `bench/` or `refine/` imports the queue. A session or the person runs `scripts/send.py` on the approved files. The refinement pass (`rounds.py refine`) is also run by hand.
3. **A study's recommendation doesn't reach a print.** It lives in `study.md`, `study.json` and the shop ledger's `settings_studies`. To use it, a person types it as corrections at a job's review.
4. **The queue prepares only while it's open.** A file sent while no `print_job.py --queue` runs waits as `SENT` (`orchestrator/sending.py`).
5. **Questions and the review need the person.** In the queue, the print loop never asks anyone (`orchestrator/print_queue.py`, `person=_never_asked`). Its questions become words on its proposals, for the person at the review.
6. **The review's `ok` only makes a job ready.** It isn't an approval (`orchestrator/kept.py`). The start is a separate act.
7. **A person arms:** one start from the phone, or a whole run with the flag ([page 5](5-start-print-outcome.md)). Under the flag, the card's Approve, which is an MQTT message, starts a print.
8. **Spools are the person's to say.** After a swap the stock says it doesn't know what's loaded. Start holds until the person says which spool is on (`orchestrator/spools.py`).
9. **The outcome is the person's.** The printer's "completed" is never taken as success (`orchestrator/outcome.py`).
10. **Lessons wait for a reviewer.** Every new lesson is a candidate until someone accepts it ([page 6](6-lessons.md)).

## The machines, in one picture

```mermaid
flowchart LR
  PHONE["Signed-in phone<br/>(home Wi-Fi)"]
  HUB["Home hub:<br/>Home Assistant,<br/>MQTT broker"]
  subgraph MAIN["Main computer"]
    direction TB
    PJ["print_job.py<br/>job, queue, phone page,<br/>MQTT bridge, watcher"]
    RD["rounds.py,<br/>settings_study.py"]
    LL["LiteLLM proxy<br/>(loopback)"]
    ORCA["Orca Slicer<br/>(subprocess)"]
    DOCK["Docker: bench and<br/>CAE containers,<br/>no network"]
    FILES[("~/print-shop/:<br/>ledgers, jobs,<br/>design runs")]
  end
  GPU["GPU machine:<br/>the local model"]
  PRN["Printer"]
  REM["Other Docker hosts<br/>(optional)"]

  PHONE -- "HTTP(S)" --> PJ
  HUB <-- "MQTT" --> PJ
  PJ -- "SDCP: read always,<br/>control only when armed" ---> PRN
  PJ --> LL
  RD --> LL
  LL -- HTTP --> GPU
  PJ --> ORCA
  RD --> ORCA
  RD --> DOCK
  RD -- "docker over SSH" --> REM
```

`send.py`, `print_desk.py` (read-only, loopback) and the other one-shot scripts run on the main computer too, reading and writing `~/print-shop/`. [Stores, processes and services](stores-and-services.md) has the detail.

## Words this doc uses

- **Job:** one print's worth of work, from a file to an outcome. Several parts on one plate are one job (`orchestrator/plate_job.py`).
- **The job graph:** the LangGraph state machine that runs a job (`orchestrator/graph.py`). It has seven nodes, and can be stopped and resumed from a checkpoint.
- **Gate:** a point where the job graph stops and waits for a person. There are two: the approval gate before printing, and a gate for a mesh or pose that failed its check.
- **Arm:** make a start able to move the printer: one start, from the phone, or every start in a run, with the flag. Approving isn't arming.
- **The review:** the person's look at the sliced job, where they take or correct settings. It decides the settings. The gate decides the print.
- **Design run:** one part designed by the local model in rounds, kept in a folder of its own (`rounds/run.py`).
- **The harness:** the code around a design run, which checks what the model did.
- **The bench:** command-line geometry checks run in a sandboxed container, each answer with a second check by another method (`bench/`).
- **A need:** something a design run's part must meet, with the check that proves it.
- **Ledger:** a SQLite file of records. There are two: the **shop ledger** (prints, stock, print and study lessons) and the **design ledger** (design runs and their lessons).
- **Lesson:** a reviewed note from past work that's given to later work of the same kind.
