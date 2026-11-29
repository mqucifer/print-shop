# 4 · Preparing a job

[← The map](README.md)

A job is run by **the job graph**, a LangGraph state machine in `orchestrator/graph.py` `build_graph`. Every step is checkpointed, so a job waiting for a person survives a restart (`--resume`). The job graph is the same for one job at the terminal and for each job in the queue. The queue builds it with no printer, so preparing can never print ([page 3](3-into-the-queue.md)). This page covers everything up to the approval gate. Most of the local model's calls are here.

## The job graph

```mermaid
flowchart TD
  classDef code fill:#dde7f5,stroke:#3d6aa8,color:#111
  classDef gate fill:#d9f0d5,stroke:#2f7d29,color:#111
  classDef hw fill:#f6d5d5,stroke:#a83d3d,color:#111

  START((start)) -->|an STL| ingest:::code
  START -->|"a file sliced by hand"| sliced:::code
  ingest -->|mesh closed| orient:::code
  ingest -->|"mesh not closed (one part)"| GR["gate.review_proposal<br/>(mesh or pose gate)"]:::gate
  orient -->|a pose passed its check| slice:::code
  orient -->|no pose passed| GR
  GR -->|approved| slice
  GR -->|turned down| END1((end))
  slice -->|"questions, settings, review,<br/>all inside this node"| GB["gate.before_print<br/>(the approval gate)"]:::gate
  sliced --> GB
  GB -->|approved, armed, checks pass| print:::hw
  GB -->|turned down| END2((end))
  print --> END3((end))
```

These are the seven nodes and their edges as `build_graph` adds them. The two gates are the graph's only LangGraph `interrupt`s. The questions and the review aren't interrupts: they wait inside the `slice` node, on the terminal's or the phone's answers. `print` is the one node that commands the printer (`core/contracts.py` `HARDWARE_NODES`). The tests assert that every edge into it comes from a gate (`ungated_edges`, `tests/test_graph.py`).

A file sliced by hand takes the short way. `sliced` copies its bytes into the job's folder, reads them, and goes straight to the approval gate. Nothing is asked, proposed or sliced again (`sliced.py`).

## Step by step

```mermaid
sequenceDiagram
  autonumber
  participant C as Code
  participant M as Local model
  participant O as Orca
  participant P as Person
  C->>C: ingest: measure mesh, hash the STL
  C->>C: orient: six candidate poses, context, lessons
  C->>P: two fixed questions (purpose, what's seen)
  C-)M: up to four more questions (on a thread)
  M--)C: questions, options checked against bounds
  C->>O: price each option (time, grams)
  P->>C: answers
  C->>C: settings from answers, kept lessons, guards
  C->>O: slice
  C-)M: print loop or settings call, beside the review
  C->>C: read the slice back, flag what matters
  C->>P: the review
  M--)C: numbered proposals, when they come
  P->>C: take N, key=value, use, orientation, ok
  C->>O: slice again after each change
  C->>P: approval gate (page 5)
```

| Step | Who decides | Where |
|---|---|---|
| **Ingest**: is the mesh closed, its size, its overhang | Code | `ingest/analyzer.py` `analyze` |
| **Candidate poses**: six rotations, each measured | Code | `ingest/orientation.py` `candidates` |
| **The pose shown first** | Code, from `--as-laid`, or the side the design context lays it on, or the file's own pose. With a reviewer, the model can only *propose* a turn | `orchestrator/graph.py` `orient_part` |
| **The pose, with no print loop** | **The local model**, in one call, checked by code; a geometric pose if the call fails | `graph.py` `orient_by_call`, `expert/orientation.py` |
| **Purpose and what's seen** | Code asks them. They're read back from the sender's notes where those answer them | `setup/questions.py` |
| **Other questions** | **The local model** proposes up to four. Code drops what's out of bounds. The person needn't wait for them | `setup/questions.py`, `setup/waiting.py` |
| **Answers** | **The person**, by number or in their own words. Own words are read back for them to confirm | `setup/intake.py`, `setup/own_words.py` |
| **Starting settings** | Code: the preset, the answers, kept lessons, then the guards | `setup/__init__.py` `Proposer.without_model`, `setup/proposal.py` |
| **The model's settings** | **The local model**, beside the review: the print loop, or the one settings call. What it comes to is offered as numbered proposals | `setup/suggest.py`, `setup/loop.py`, `setup/model.py` |
| **From a similar past print** ("Use these") | Code chooses the most similar print and pre-ticks what applies. **The model** can only cast doubt on an item, which unticks it | `setup/similar.py`, `setup/offer.py`, `setup/doubts.py` |
| **Slicing** | Orca, a subprocess on the main computer | `slicer/orca.py` |
| **What the slice shows** | Code reads each change back from the G-code, and flags what matters for this part layer by layer | `setup/proposal.py` `read_back`, `setup/reading.py` |
| **The review** | **The person** | `setup/review.py` |

## The review: what the person can do

The review runs at the terminal, or on the phone with the same code (`setup/review.py`, `phone/session.py`). Each change slices again.

| Command | What it does |
|---|---|
| `key=value because …` | A correction |
| `take` / `take N` | Take the slice reading's flags, or a model proposal by its number |
| `no N because …` | Turn down a model proposal, kept as a correction |
| `use`, `use N`, `clear N`, `from N` | Apply or clear items offered from a past print |
| `orientation` | Send the pose back, with a reason. The part is turned, measured and sliced again |
| `turn` | Take a turn the part needs to fit the bed |
| `find …` | Look a setting up without changing anything |
| `ok` | The first `ok` lists what it would go without; a second one finishes the review |
| `stop` | End the job. Nothing prints |

What's **ticked for the person** already: what a similar past print's corrections, pose and pause were, and kept lessons that apply (unless the model doubts them). What's **offered unticked**: past answers, lessons for another variety of filament, settings for the spool the job was moved from, and **a sender's suggestions** (`setup/offer.py`). **Nothing the model says is applied by arriving.** A proposal is applied only when the person takes it by number (`setup/suggest.py`).

## The model's calls here

All go through `expert/client.py`. A structured call uses `stream_json_call`, with the JSON schema enforced by the server. The print loop uses `chat_with_tools`. There are no retries in the client. A failed call is a failed call, and the caller decides.

### Orientation (`expert/orientation.py`)

- **Asked:** pick the pose from the six candidates' rotation, overhang, bed contact, height and size, with the build volume and kept orientation lessons. The system prompt says what matters (support, fit, bed contact) and that warping and lifting are never a reason to turn a part. The print-settings skill's symptom map is appended.
- **Answer:** `{rotation_deg, rationale, confidence}`. Alias `crew-code` (thinking off), 512 tokens, 120 s (`expert/client.py` `LLMConfig`).
- **Checked:** `validate_orientation`, run through `core/contracts.py` `propose_validate`, up to three tries. A pose that isn't a candidate can't be fixed and stops at once. One that doesn't fit is offered the poses that do. One stood up where a flatter pose exists, or with much more overhang, is corrected to the best pose.
- **On failure:** with no model configured, or when the call fails, `propose_geometric` (code) chooses, and goes through the same check (`graph.py` `orient_by_call`). If nothing passes, the job stops at the pose gate for the person.

### Questions (`setup/questions.py` `propose_questions`)

- **Asked:** at most four questions, each tied to a feature that matters (or to the part's purpose), each with two to four options that name the settings they'd set. Never open-ended, never about time or filament. The input is the filament, the process, the part's features, its context, and every setting with its preset and bound.
- **Checked:** every option's settings through `setup/bounds.py`. An option out of bounds is dropped. An option labelled "no support" is made to set no support. A question left with fewer than two options is dropped. Exactly one option is recommended. Code adds its own two questions if the model left them out.
- **On failure:** only print-shop's two questions are asked, and the person is told why.

### Settings, one call (`setup/model.py` `propose_by_model`)

- **Asked:** change the preset only where the part gives a reason, citing the print-settings skill (`skills/print-settings/`), within bounds. The input is the answers, features, seen faces, lessons and context, and the allowed settings with their bounds. The answer is at most 12 changes and 4 design notes.
- **Checked:** a change is refused, with the reason kept, if it's out of bounds, in a skill group that wasn't loaded, already set by an answer or by a lesson, or a duplicate. Then `proposal.guard` holds over everything.
- **On failure:** recorded, never retried. The proposal goes on without the model, and the review says the model's settings didn't come.

### The print loop (`setup/loop.py`)

- **Asked:** choose the pose and settings for this part, using tools.
- **Tools:**
  - `slice` writes a turned STL and profile copies under the job's `loop/` folder and runs Orca. Nothing reaches the printer.
  - `orca_setting` reads bounds and the skill.
  - `past_prints` reads the ledger and kept lessons.
  - `ask` asks the person, but only where code judges the change big (`loop.big`). Beside a review, or in the queue, it asks nobody, and the question becomes the proposal's words.
  - `propose` ends the loop.
- **Checked:** in `_propose`, the pose must be a candidate and pass `validate_orientation`, every value must pass `bounds.check` and the part's own refusals, and nothing the person said no to. Then the reply is replayed through the same `Proposer` as the one settings call, so the same refusals apply.
- **Limits:** 16 calls and 900 s. Past them, or if the model can't be reached, the job falls back to the orientation call and the settings call, and says so.

### Doubts (`setup/doubts.py`)

- **Asked:** which of the settings offered from a similar past print this part's differences put in doubt. It proposes no values.
- **Effect:** an item it doubts is shown unticked with the model's reason. It can't add anything. If it fails, it's logged, and the review never waits for it.

## Guards that hold whatever the model says

- **Bounds** (`setup/bounds.py`): a value outside its bound is refused, never clamped. The bounds come from the presets (the machine's layer heights, the Sponsor's tuned speeds as a ceiling, the filament maker's temperatures), from sources (at least three shell layers), or from the Sponsor's practice (tree supports only).
- **Supports** (`setup/proposal.py` `guard`): an overhang nothing decided about gets supports, and supports are always tree.
- **Fits** (`setup/proposal.py`, `setup/context.py`): a part with a fit never gets a random seam from the model or a lesson.
- **"Big" is code's word** (`setup/loop.py` `big`): a pose that isn't the kept one, supports turned on, a big temperature or fan change, or a quarter more time. Without a review, a big change is asked first.
- **Not bound-checked, by code fact:** a person's own `key=value` at the review (`setup/review.py`), and a kept lesson's value (`setup/proposal.py` `from_lessons`). These are a person's or a reviewer's, not the model's.
