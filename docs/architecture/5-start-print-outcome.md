# 5 · Start, print and outcome

[← The map](README.md)

This is the only stage that moves the machine, so it holds the most checks. **No model takes part in it.** Code checks, a person decides, and the printer is only read until a person has armed a start, or a whole run.

## The approval gate

When a job is sliced and reviewed, the job graph stops at `gate.before_print` (`orchestrator/graph.py` `before_print_node`). The daemon, `orchestrator/daemon.py` `Daemon`, then does three things:

- It publishes the gate as a retained MQTT message, which the Home Assistant card shows.
- It opens an inbox for this gate alone, with a fresh **press word**: a one-time token that a Start must carry.
- It waits for an answer, with no time limit (`_handle_interrupt`).

A job waiting for a person has no deadline. The time limits on a job count only the machine's own work: an hour from the review to the gate, and 15 minutes from a Start to a confirmed start (`scripts/print_job.py` `APPROVAL_WAIT_S`, `FINISH_WAIT_S`). When one runs out, code writes the job down as unprinted, and no gate opens for it (`daemon.py` `abandon`).

In the queue, only the first ready job's gate is opened, and only when no print is running ([page 3](3-into-the-queue.md)).

## Arming: who can start a print

**Approving isn't arming.** A start moves the printer only if a person armed it, in one of two ways, and no others (`arming.py`). The two ways are not alike: one arms a single start, the other a whole run.

| Way | What arms | For how long |
|---|---|---|
| **The phone's Start** | A paired, signed-in phone on the home Wi-Fi, which confirms the Start with the bed ticked clear | One job's one start. Held in memory (`OneStart`), taken once by the print node, and disarmed straight after however the start went. A restart has nothing armed |
| **`PRINT_AGENT_ALLOW_HARDWARE=1` on the command's own line** | That run of `print_job.py`. It's read only from the process's environment, never from `.env` | **The whole run**, every start in it. `_arming` builds the armed printer connection once for the run (`scripts/print_job.py`). Under it, `start` or `y` at the terminal and the card's "Yes, print it" each start a print |

Nothing else arms: no setting, no Home Assistant entity or automation, no MQTT message, no test (`arming.py`, `tests/conftest.py`). In a run the flag didn't arm, the card's Start is held before anything is read, because any client of the broker could send it (`daemon.py` `CARD_STARTS_UNDER_FLAG`).

**But in a run the flag armed, an MQTT message can start a print.** Under the flag, the person arms **the run**, not each start. For that run's life, the card's Approve starts a print. That Approve is an MQTT message, and the job id and press word it must carry are in the button's retained discovery config. So any client of the broker, or any Home Assistant automation, can send it (`core/mqtt.py` `approval_buttons`, `orchestrator/daemon.py` `CARD_STARTS_UNDER_FLAG`). Its bed answer is stamped "on the card's dialog" and isn't checked (`daemon.py` `BED_ON_CARD`). The Start checks below still run: the spool, the files, the nozzle and the printer. The bed is the one check the card doesn't make.

```mermaid
sequenceDiagram
  autonumber
  participant P as Person (phone)
  participant W as Phone page
  participant D as Daemon
  participant G as Job graph
  participant L as Shop ledger
  participant R as Printer
  P->>W: open Start for the job
  W->>W: same host and origin? signed in?<br/>on the home Wi-Fi (by the connection itself)?
  W->>P: what Start checks, and a confirm<br/>bound to phone, job, press word, G-code hash
  P->>W: confirm, bed ticked clear
  W->>D: start_from_phone
  D->>D: press word and G-code hash still match?<br/>spool, files, nozzle, printer ready?
  D->>D: arm OneStart for this job
  D->>G: resume the gate: approved
  G->>G: print node: approval made at this gate?<br/>armed? spool as prepared?
  G->>R: read status, free space (preflight)
  G->>G: G-code hash again
  G->>R: upload, whose name must carry the job id
  G->>L: write the start request (before the start)
  G->>R: start
  G->>L: started, or why it failed
  D->>D: disarm, in any case
```

## What Start checks

Before the gate is resumed, the daemon checks in this order. A check that can't be made holds the start (`orchestrator/daemon.py`, `orchestrator/start.py` `why_not_now`, `graph.py` `why_not_start`):

1. **The spool.** It must be known, and of the variety, colour and tuning the job was prepared for. After a swap, the stock says it doesn't know what's loaded until a person says (`inventory.py`, `orchestrator/spools.py`).
2. **The files.** The G-code, the part and the profiles must have the same hashes as when the job was prepared.
3. **The nozzle** fitted.
4. **The printer.** A snapshot, read only.
5. **The bed.** The person said it's clear: the phone's tick box, or `y` at the terminal. **The card's dialog isn't checked.** Every card Approve is stamped as if the dialog was answered, so an Approve sent any other way passes this check too (`daemon.py` `BED_ON_CARD`).

The MQTT inbox throws a command away if it's retained, doesn't parse, comes while no gate is open, names another job, or carries a press word that's spent (`daemon.py`).

## The print node

`orchestrator/graph.py` `print_node` is the hardware boundary. Each of its checks raises rather than going on:

1. The last decision must be an approval made **at this gate** (`core/contracts.py` `approved_at`). An approval at another gate, or one later turned down, isn't consent.
2. There must be a ledger to write to.
3. It must be armed: the phone's `OneStart` for this job, or a printer connection the flag armed. `printer/centauri.py` `live_printer` is the only constructor that can control the printer.
4. The spool, again.
5. Preflight (`printer/centauri.py` `preflight`): the G-code is there, the printer is in a ready state, and there's room for the file.
6. The G-code's hash, again, just before the upload.
7. The name the printer stored the upload under must carry the job's id.
8. **The ledger row is written before the printer is told to start** (`Ledger.record_start_requested`, with who armed it, how and when). Then `start`, then `record_started` or `record_start_failed`.

The printer is spoken to over SDCP through `pycentauri`, one connection per call (`printer/centauri.py`). The start is confirmed by watching its status. The printer's camera isn't opened (`printer/camera.py`).

## The outcome

```mermaid
flowchart LR
  classDef code fill:#dde7f5,stroke:#3d6aa8,color:#111
  classDef person fill:#d9f0d5,stroke:#2f7d29,color:#111
  W["Watcher: reads the printer<br/>until the print ends"]:::code
  E["Ledger: ended, and the<br/>printer's own end state"]:::code
  A["Outcome card / phone:<br/>usable? symptom? note? spool on now?"]:::person
  R["Ledger: the answer"]:::code
  L["Candidate lessons drafted"]:::code
  W --> E --> A --> R --> L
```

- **The watcher** reads the printer, read-only, until a print the ledger holds as running reaches an end state. It records when and in which state (`orchestrator/outcome.py`).
- **The printer's state is never taken as the outcome.** "Completed" isn't success.
- **The person answers:** on the Home Assistant outcome card (`OutcomeDesk`, over the `outcome/set/…` and `outcome/submit` topics) or on the phone. They say whether the part is usable, its symptom (a minor flaw if it was a success), a note, and after a swap which spool is on now. An answer that doesn't add up is refused, with the reason shown.
- **A print with no answer stays open.** The next job can still be offered.
- When the answer is written, code draws **candidate lessons** from the review's corrections and the outcome ([lessons](6-lessons.md), `ledger.py` `_learn`).
