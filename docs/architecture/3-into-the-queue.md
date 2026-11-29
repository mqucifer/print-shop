# 3 · Into the queue

[← The map](README.md)

The **print queue** holds the files the person will print. It prepares them while a print runs: answering what code can, slicing, and asking the person the rest. It offers them for printing one at a time, in the queue's order. Every start is still the person's (`orchestrator/print_queue.py`).

## Three ways in, one door

```mermaid
flowchart LR
  classDef code fill:#dde7f5,stroke:#3d6aa8,color:#111
  classDef claude fill:#eadcf5,stroke:#7444a6,color:#111
  classDef person fill:#d9f0d5,stroke:#2f7d29,color:#111

  A["scripts/send.py --by WHO --note …<br/>(a Claude session, or the person)"]:::claude
  B["print_job.py --queue A.stl x2 spool=2,<br/>or add in the open queue"]:::person
  C["Print again, on the phone"]:::person
  Q["sending.queue_one:<br/>refuse what isn't a part or a slice,<br/>copy it with its notes and context,<br/>check suggestions against bounds"]:::code
  W[("jobs.sqlite waiting_jobs:<br/>SENT")]:::code
  A --> Q
  B --> Q
  C --> Q
  Q --> W
```

- **From a Claude session**, with the `send-to-queue` skill (`skills/send-to-queue/SKILL.md`). With each file the session says what it's for (`for=`), how it's loaded (`loaded=`), which faces are seen (`seen=`), and any settings it suggests with why (`suggest=`). Sending is all it can do: `scripts/send.py` has no option to answer, approve, arm or start, and ignores the arming flag (`orchestrator/sending.py`).
- **From the person**, with the same `send.py`, or `scripts/print_job.py --queue …`, or `add` at the open queue's prompt (`orchestrator/print_queue.py` `PrintQueue.add`).
- **From the phone's "Print again"**, which queues a finished run's part again (`phone/shop.py` `Shop.again`).

All three go through `orchestrator/sending.py` `queue_one`. It's plain code:

- It takes an STL, or a file sliced by hand in Orca (`.gcode`, `.gcode.3mf`, `.3mf`).
- It copies the file into the job's own `sent/` folder, with its notes, its design context and its Orca project, so the original can move.
- A sender's suggested settings are checked against `setup/bounds.py`, and kept **unticked** for the review (`orchestrator/kept.py` `Kept.suggest`).
- `send.py` refuses the same bytes for the same spool twice. If the same bytes printed before, the answer says how that print came out.

## A job in the queue

```mermaid
stateDiagram-v2
  [*] --> Sent: queued
  Sent --> Preparing: the queue is open<br/>(print_job.py --queue)
  Preparing --> Questions: needs the person
  Questions --> Preparing: answered
  Preparing --> Review: sliced
  Review --> Preparing: a correction<br/>(slices again)
  Preparing --> Mesh: mesh not closed
  Mesh --> Preparing: person approves
  Preparing --> Look: a hand-sliced file<br/>sent with send.py
  Look --> Ready: person looked
  Review --> Ready: person says ok
  Preparing --> Stopped: over the time limit
  Stopped --> Preparing: person retries
  Ready --> Gate: first ready job,<br/>no print running
  Gate --> [*]: started, or turned down
```

The states are `orchestrator/kept.py` `Waits`. What a job needs from the person is `orchestrator/print_queue.py` `Need`: the questions, the model's follow-up choices, the review, the mesh gate, or a look at what a hand-sliced file prints. That last one is asked of every hand-sliced file sent with `send.py`, whose sender is always named. It isn't asked of one added at the open queue (`print_queue.py` `_looked`, `sending.py` `send`).

| Step | Who decides | Where |
|---|---|---|
| Take up a sent job | Code, every second while the queue is open | `print_queue.py` `_sent_in` |
| Prepare it | The job graph, with **no printer** (`printer=None`), on its own thread. Two prepare at once by default (`PRINT_SHOP_PREPARE_AT_ONCE`). A job waiting on the person gives its slot back | `print_queue.py` `Preparing`, `_graph` |
| Questions, review, mesh gate, look | **The person**, on the terminal or the phone ([page 4](4-preparing-a-job.md)) | `print_queue.py` `give` |
| The print loop's own questions | Nobody. In the queue the loop is set never to ask (`person=_never_asked`), and its questions become words on its proposals | `print_queue.py` `_graph` |
| A job that takes too long | Code stops it after an hour of machine time, and the person retries or removes it | `print_queue.py` `SLICE_LIMIT_S` |
| Order | The order added, unless **the person** changes it with `order`, `first`, `place`, `together` or `hold` | `print_queue.py`, `kept.py` |
| Move to another spool | **The person** asks. Code keeps the slice if the variety and tuning are the same, else prepares again and brings the job back to its review with the answers kept | `print_queue.py` |
| Offer for printing | Code opens the first ready job's approval gate, only when no print is running and no other job is at its gate | `print_queue.py` `_offer`, `next_ready` |
| Start | **The person**, armed ([page 5](5-start-print-outcome.md)) | — |

**The review's `ok` makes a job ready. It isn't an approval.** Approvals are never kept, so after a restart every job is ready again but unarmed (`orchestrator/kept.py`). A restart takes each job up from its checkpoint (`print_queue.py`).

## The person's screens

| Screen | What it is | What it can do |
|---|---|---|
| **The terminal** | `scripts/print_job.py`, one job or `--queue` (`queue_terminal.py`) | Everything: add, answer, review, order, `start` (armed only under the flag) |
| **The phone page** | Served from inside the `print_job.py` run, on the main computer's home Wi-Fi address only, over HTTPS when a certificate is set up (`phone/server.py`, `phone/home.py`). A phone is paired once at the main computer's own terminal (`scripts/phone.py pair`) | The queue, the questions and the review (the same code as the terminal's, `phone/session.py`), hold, first, remove, move spool, print again, load a spool, record an outcome, and **Start**, the one thing it does that arms (`phone/routes.py`). It can't add a new file |
| **Home Assistant** | Entities print-shop publishes over MQTT, and a card in `ha-configs/lovelace_3dprint.yaml` | The approval gate's "Yes, print it" (with a bed-clear dialog) and "No, stop", the outcome card, and a link to the phone page. Notices reach the phone through `ha-configs/print_shop_notices.yaml` |
| **The print desk** | `scripts/print_desk.py`, its own process, on loopback, read-only (`desk/`) | Reads each job's record, log and frames, and gives "run it again" lines to copy. It never acts |

Two different things are called a "desk". The **print desk** is the read-only page in `desk/`. The **outcome desk** is the Home Assistant outcome card's handler, `orchestrator/outcome.py` `OutcomeDesk`.
