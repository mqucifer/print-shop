# 6 · Lessons

[← The map](README.md)

print-shop learns in three separate places: from prints, from design runs, and from settings studies. They share one way of working (`setup/lessons.py` imports its statuses, steps and signatures from `rounds/lessons.py`):

- **Something drafts a candidate.**
- **A person reviews it**, signed `reviewer: <who>`, `sponsor` or `stand-in: <who>`.
- **Code gives kept lessons to later work of the same kind.**
- **Each lesson is scored** by whether it helped.

Nothing reaches later work before a review.

```mermaid
flowchart LR
  classDef code fill:#dde7f5,stroke:#3d6aa8,color:#111
  classDef model fill:#fbe9c6,stroke:#b07800,color:#111
  classDef person fill:#d9f0d5,stroke:#2f7d29,color:#111

  subgraph PRINT["Print lessons (shop ledger)"]
    P1["Code draws them from review<br/>corrections and outcomes"]:::code
    P2["Reviewer:<br/>scripts/print_lessons.py"]:::person
    P3["Kept: sets its setting on a later<br/>part with the same traits"]:::code
    P1 --> P2 --> P3
  end
  subgraph DESIGN["Design lessons (design ledger)"]
    D1["Model's after-action review;<br/>harness after failed end checks"]:::model
    D2["Reviewer:<br/>rounds.py lessons"]:::person
    D3["Kept: in a later run's first<br/>message, within a budget"]:::code
    D1 --> D2 --> D3
  end
  subgraph STUDY["Study lessons (shop ledger)"]
    S1["Model's findings; code's line<br/>from the recommendation"]:::model
    S2["Reviewer:<br/>settings_study.py lessons"]:::person
    S3["Kept: in a later study of a<br/>part with the same keys"]:::code
    S1 --> S2 --> S3
  end
```

## Print lessons

| | |
|---|---|
| **Drafted by** | Code, never the model (`setup/lessons.py` `draw`). Each correction the person made at the review, each slice reading they took, and each outcome with something to say becomes a candidate. It's keyed to the part's traits (long and thin, flat and wide, its overhangs, its bed contact: `setup/traits.py`), with the job as evidence. Pauses and a plate's print order aren't drawn. The same correction on a later part like it adds evidence to the lesson it repeats |
| **When** | When a print's ledger row is written and when its outcome is answered (`ledger.py` `_learn`) |
| **Reviewed by** | A person: `scripts/print_lessons.py accept`, `edit`, `reject`, `retire` or `promote`. A lesson keyed to no trait would reach every part, so it's refused until it's keyed |
| **Given** | `for_part`: a kept lesson reaches a part that has every trait it's keyed to. **It sets its setting, as an intake answer would**, and the model may not change it (`setup/proposal.py` `from_lessons`, `setup/model.py`). A temperature or fan lesson needs the same filament and variety; otherwise it's offered unticked. Orientation lessons go only to the pose (`for_orienting`). A lesson of words only goes to the model's prompt |
| **Scored** | At the review, by what the person did: a setting that stood is `used`, one corrected is `in_the_way` |
| **Promoted** | One used on two good prints is listed to promote into the print-settings skill, by PR (`promote --as skill`). Code retires nothing by itself |
| **Stored** | The shop ledger: `print_lessons`, `print_lesson_steps`, `print_lesson_evidence`, `job_lessons`, `print_lesson_scores` ([`docs/print-lessons.md`](../print-lessons.md)) |

## Design lessons

| | |
|---|---|
| **Drafted by** | **The local model**, in its after-action review once a run is approved or closed (`rounds/after_action.py`). **The harness**, when its end checks send a part back (`rounds/run.py`). A person can write one too. Each is checked against the ledger's calls and readings and kept as a `candidate` |
| **Routes** | Each lesson says who acts on it: the model, the harness, the request, or the operator and stand-in. The model proposes the routes and the reviewer confirms them. A lesson for the harness is accepted only with what it becomes there, and then built (`rounds/lessons.py`) |
| **Reviewed by** | A person (the operator, for now): `scripts/rounds.py lessons` with `accept`, `edit`, `reject`, `retire` or `promote`, signed |
| **Given** | At a run's start, in its first message: the lessons for its kind of part first, then general ones, ordered by the features the request names and by score, up to a character budget. The model can look up the rest with its `lessons` tool (`rounds/lessons.py` `to_give`) |
| **Scored** | By the next run's own after-action review, and by the analysis after delivery |
| **Stored** | The design ledger, beside the runs. A lesson reaches another ledger only by `lessons copy`, as a new candidate |

## Study lessons

| | |
|---|---|
| **Drafted by** | **The local model**'s findings at `recommend`, plus one code draws from the recommendation (`study/lessons.py` `record`) |
| **Reviewed by** | A person: `scripts/settings_study.py lessons`, `accept`, `edit`, `reject` |
| **Given** | To a later study whose part holds all of a lesson's keys, in its prompt and through `past_studies` (`study/lessons.py` `for_part`) |
| **Stored** | The shop ledger: `study_lessons`, `study_lesson_steps` |

## Who does what, in one line each

- **The model** writes design and study lessons. It never writes a print lesson.
- **Code** draws print lessons, checks every lesson's evidence, chooses which kept ones to give, and scores them from what people did.
- **A Claude session** can be the reviewer, signed `reviewer: <who>` or `stand-in: <who>`. Code checks the signature's form, not who typed it.
- **The person** reviews. Only a reviewed lesson reaches later work.
