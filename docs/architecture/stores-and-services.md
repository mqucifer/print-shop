# Stores, processes and services

[← The map](README.md)

## The machines

Everything print-shop runs, runs on **the main computer**. The other machines are reached over the home network, and their addresses live only in the main computer's settings file, never in this repository (`scripts/check_addresses.py`).

| Machine | What's on it | How print-shop reaches it |
|---|---|---|
| **The main computer** | print-shop's scripts, Orca Slicer, Docker (the bench), the LiteLLM proxy, and every store below | — |
| **The GPU machine** | The local model's server | Only through the LiteLLM proxy on the main computer's loopback. Nothing calls the model server directly (`expert/client.py`) |
| **The home hub** | Home Assistant and the MQTT broker | MQTT, under a topic prefix from the settings (`core/mqtt.py`) |
| **The printer** | An FDM printer that speaks SDCP | `pycentauri`, one connection per call. Read freely, controlled only when armed (`printer/centauri.py`) |
| **A phone** | A browser, paired once | HTTP(S) to the phone page, on the home Wi-Fi only (`phone/`) |
| **Other Docker hosts** (optional) | The same bench images, by ID | `docker -H ssh://…` (`bench/remote.py`, `bench/pool.py`) |

## The processes

| Process | Runs | What's inside it, or what it does |
|---|---|---|
| `scripts/print_job.py PART.stl` | Until the job's outcome is recorded | The **daemon** (`orchestrator/daemon.py`): an MQTT bridge to Home Assistant, the job graph on a worker thread, the gate inbox. Also the **watcher** (reads the printer), the **outcome desk** (the outcome card's handler), the model's threads beside the review, and the **phone page** where it's set up (`phone/server.py`) |
| `print_job.py --queue` | Until it's stopped | All of the above, plus the queue: a loop each second that takes up sent jobs, prepares them on threads, and offers the next ready one (`orchestrator/print_queue.py`). It writes a log of its own in `jobs/logs/` (`runlog.py`) |
| `print_job.py --resume`, `--serve`, `--again`, `--sliced` | Like a job | Take up waiting jobs; only watch and ask outcomes; print a finished run again (`reprint.py`); send a hand-sliced file to the gate (`sliced.py`) |
| `print_job.py --list`, `--runs`, `--filaments` | One-shot | Read only. They run beside a live job |
| `scripts/send.py` | One-shot | Queues files into `jobs/`. Takes no lock, starts nothing (`orchestrator/sending.py`) |
| `scripts/stock.py` | One-shot | The spool stock: add, load, list (`inventory.py`) |
| `scripts/phone.py pair` | One-shot, at the main computer's own terminal | Pairs a phone. Refused over SSH or without a terminal |
| `scripts/print_desk.py` | Until it's stopped | The read-only print desk, on loopback (`desk/`) |
| `scripts/print_lessons.py` | One-shot | The print lessons reviewer's tool |
| `scripts/rounds.py` | Until the run's next stop or ending | A design run's session: model calls, a container per command (`rounds/`) |
| `scripts/settings_study.py run` / `work` | Hours; `work` runs detached | A study, or the worker that runs queued studies one after another (`study/`) |
| `scripts/bench.py` | One-shot | One bench command in a container (`bench/host.py`) |
| `scripts/slice_regions.py` | One-shot | Orca with regions, twice (`slicer/regions.py`) |
| Orca Slicer | A subprocess, in its own process group, with a time limit | Slices. Its G-code is read from disk (`slicer/orca.py`, `slicer/gcode.py`) |
| Bench and CAE containers | One per command | No network, read-only image, no capabilities, limits on CPU, memory, PIDs and file size (`bench/host.py` `container`) |

**One job is live at a time.** The job, `--queue` and `--serve` hold an OS lock on `jobs/live.lock`. A second `print_job.py` says what's running and starts nothing (`orchestrator/live.py`). **One design session runs under a root at a time** (`.session.lock`, `rounds/run.py`), and **one study worker** (`studies.lock`, `study/orders.py`).

## MQTT

All topics sit under the settings' prefix (`core/mqtt.py`):

| Direction | Topic | What it carries |
|---|---|---|
| Out, retained | `state` | Status and attributes, including the phone page's link |
| Out, retained | `gate` | The open gate: the job, what it shows, the press word. Cleared when the daemon starts |
| Out, retained | `availability` | Online, with a last will |
| Out, retained | `outcome`, `outcome/frame` | The print the outcome card asks about |
| Out, not retained | `notice` | A notice. `ha-configs/print_shop_notices.yaml` turns it into a phone notification |
| Out, retained | Home Assistant discovery configs | The entities: sensors, buttons, selects, a text box, an image |
| In | `command` | Approve and Reject from the card. Retained ones are ignored. Only the open gate's job and press word count |
| In | `outcome/set/…`, `outcome/submit` | The outcome card's draft and its Record. Any client of the broker can send them: they record an outcome, or say which spool is on after a swap, and can't start a print |

An inbound message can cause a print only as the card's Approve, at the open gate, with the current press word, in a run armed by the flag, and after the Start checks pass. The press word is in the retained discovery config, so in such a run any broker client can send that Approve. Its bed answer isn't checked ([safety](safety.md)).

## The stores

Paths are the defaults. Every one can be moved by a setting.

| Store | Path | Written by | Read by |
|---|---|---|---|
| **Settings** | `~/.config/print-shop/.env`, mode 600 | The person | Everything, through `env.py` `load_env`, which parses the file and exports nothing. It's never sourced and never committed |
| **The shop ledger** | `~/print-shop/ledger.sqlite` (`ledger.py`) | The print node (the start request, before the start), the watcher, the outcome desk, abandoned jobs, `stock.py`, the phone page (a spool's Load, `phone/shop.py` `load`; an outcome), lessons, studies | Start checks, `--list`, `--runs`, lessons, reprints, the desk (read-only) |
| — prints | `prints`, `slice_readings`, `print_frames`, `unprinted_jobs`, `sliced_prints`, `plate_objects`, `armed_starts` | | |
| — the stock | The inventory's tables, in the same file (`inventory.py`) | | |
| — print lessons | `print_lessons` and their steps, evidence, scores, `job_lessons` (`setup/lessons.py`) | | |
| — studies | `settings_studies`, `study_reads`, `study_lessons`, `study_lesson_steps` (`study/schema.py`) | | |
| **The queue and checkpoints** | `~/print-shop/jobs/jobs.sqlite`: LangGraph's checkpoints and `waiting_jobs` (`orchestrator/daemon.py`, `orchestrator/kept.py`) | The daemon, the queue, `send.py`, the phone page (hold, first, remove, move spool, print again: `phone/shop.py`) | `--resume`, the queue, the phone |
| **A job's folder** | `~/print-shop/jobs/<job>/`: `sent/` (the queue's own copy), `kept.json` (answers, proposals, review), `job.log`, the G-code, turned STLs, `loop/`, `options/`, reprint copies (`orchestrator/kept.py`, `joblog.py`, `reprint.py`) | The job graph, sending | Resume, reprints, the desk |
| **Composed profiles** | `~/print-shop/jobs/composed/`, `jobs/profiles/` | The runtime | Orca |
| **Queue logs** | `~/print-shop/jobs/logs/queue-*.log` (`runlog.py`) | `print_job.py --queue` | The person |
| **Live lock** | `~/print-shop/jobs/live.lock` (`orchestrator/live.py`) | The live process | A second start |
| **Paired phones** | `~/print-shop/phones.sqlite` (`phone/phones.py`). Only a hash of each phone's secret is kept | `phone.py pair`, `forget` | The phone page |
| **Printer recordings** | `~/print-shop/recordings/` (`runtime.py`), with `--record` only | The printer client | The person |
| **Design runs** | `~/print-shop/design-runs/<run>/` ([page 1](1-design-rounds.md)) | `rounds.py`, `settings_study.py` | `send.py` (a part's context), the person |
| **The design ledger** | `~/print-shop/design-runs/ledger.sqlite` (`rounds/ledger.py`): runs, rounds, readings, picks, decisions, design lessons, refinements, `study_orders` | `rounds.py`, the study worker | The same, and `rounds.py lessons` |
| **Replays** | `~/print-shop/replays/` | `rounds.py replay` | The person |
| **The profile store** | `profiles/` in this repository (`slicer/store.py`), changed by PR (`scripts/import_profiles.py`) | — | Orca, and Start re-hashes what a job used (`orchestrator/start.py`) |
| **Skills** | `skills/print-settings/` (read by the local model for print settings), `src/print_shop/rounds/skills/` (read by the local model in design runs), `skills/send-to-queue/` (read by Claude sessions) | By PR | The models, Claude sessions |
| **In memory only** | `OneStart` (the armed start), the phone's Start confirms (`phone/confirm.py`) | The phone page, the daemon | The print node |
