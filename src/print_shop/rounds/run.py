"""One run, from a request to a named ending: intake, rounds, and the stops for the Sponsor.

`docs/rounds.md` says what a run is, and what each file in its folder holds. A run lives in
`~/print-shop/design-runs/<name>/`, off this public repository. Model-written code touches only its
`work/`. The records sit beside that, where no container can reach them.

Everything the model says is data here. It stops for the Sponsor at `questions` and `ask`, and
`blocked` ends it. The process exits on each of those: a person writes the answer into a file, and
`resume` goes on from the very message it stopped at.

`met` means every need passed its check, and doesn't mean approved. Every need passing stops the
run for approval, with a sheet of the part and the model's closing words: `done` can't end a run on
its own. A person approves it, or sends it back with a note, and the ledger records which and who.
"""

from __future__ import annotations

import base64
import contextlib
import difflib
import fcntl
import hashlib
import json
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import traceback
import uuid
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Any

from print_shop.bench import colours as colours_module
from print_shop.bench import host
from print_shop.bench import overlap as overlap_module
from print_shop.bench import usage as usage_module
from print_shop.materials import FILAMENTS, material_name
from print_shop.rounds import (
    after_action,
    assembled,
    breakdown,
    by_approval,
    descriptions,
    downward,
    end_checks,
    facts,
    faults,
    figures,
    holding,
    holds,
    joints,
    judge,
    lessons,
    needs,
    nudge,
    paths,
    placing,
    print_sides,
    prompt,
    records,
    review,
    scores,
    skills,
    stuck,
    toolsets,
    transcript,
    tweaks,
    unprintable,
)
from print_shop.rounds import request as forms
from print_shop.rounds import standing as glass_checks
from print_shop.rounds import steps as assembly_steps
from print_shop.rounds.box import Box, Gone, Ran
from print_shop.rounds.judge import SPONSOR, STAND_IN
from print_shop.rounds.ledger import DesignLedger, now
from print_shop.rounds.needs import GEOMETRY, UNSURE, Need, Reading
from print_shop.rounds.send import ALIAS, EFFORT_GIVEN, EFFORTS, UNKNOWN
from print_shop.rounds.session import Ending, Judged, Limits, Session, plain_path
from print_shop.rounds.tools import WorkTools, numbered, recorded

DEFAULT_ROOT = Path("~/print-shop/design-runs").expanduser()
MET = "met"
APPROVED = "approved"
#: A person ended it without approving it: it says the run ended without one.
CLOSED = "closed"
#: `done`'s ending where the harness's end checks sent the part back (`end_checks.py`,
#: mqucifer/print-shop#150): never a run's last, as `drive` starts the conversation again from
#: the record and goes on.
SENT_BACK = "sent_back"
#: Why a conversation started again from the record: it wouldn't fit even compacted, the end
#: checks sent the part back, or a person's send-back asked for it with `--fresh`. `restarts`
#: counts the first, against its limit, and `restart_kinds` and the ledger's timeline say which.
CONTEXT_FULL = "context_full"
END_CHECKS = "end_checks"
FRESH_SEND_BACK = "send_back"
#: A compaction's conversation, rebuilt from the record as a restart's is (mqucifer/print-shop#527).
#: It isn't a restart: `restarts` and `restart_kinds` don't count it.
COMPACTION = "compacted"
#: The most of a main script a compaction gives whole, in characters: one larger is left to
#: `read`. (mqucifer/print-shop#527)
MAIN_COPY_CHARS = 60_000
#: Said in a compaction's note once a breakdown is kept: its `breakdown` call goes with its turn.
BREAKDOWN_KEPT = "Your latest breakdown is in `record/breakdown.md`: `read` it there."
#: How a compaction gives the main script, headed as `read` heads a whole file.
MAIN_COPY = (
    "Your main script, as it stands now, so there's no need to `read` it again:\n\n"
    "`{path}`, lines 1-{lines} of {lines}:\n{shown}"
)
#: The endings an after-action review follows, each a person's decision.
DECIDED = (APPROVED, CLOSED)
#: Stops, which wait for a person and aren't endings. `met` waits for approval.
WAITING = ("questions", "ask", MET)
#: A drafted ask past its limit unsent, in calls or compactions (`Limits.ask_unsent_calls`,
#: mqucifer/print-shop#410).
ASK_UNSENT = "ask_unsent"
#: The same `done` refusal `Limits.done_stuck` times running, and `Limits.thrash_compactions`
#: compactions in a row with no progress between them (mqucifer/print-shop#417).
DONE_STUCK = "done_stuck"
THRASHING = "thrashing"
#: Said under each of `done`'s own refusals, and in the note that keeps the last one: its
#: arguments are kept, so the next `done` needn't rebuild them (mqucifer/print-shop#417).
DONE_KEPT = (
    'Your arguments to this `done` are kept: `done` with `"again": true` alone sends them again, '
    "and any argument given beside it takes the place of its kept one. There's no need to read "
    "or rebuild them."
)
#: How much of a refusal the note that keeps it quotes, its start and its end, where its next
#: steps are.
DONE_REFUSED_HEAD = 600
DONE_REFUSED_TAIL = 900
#: The overlap helper's limit beyond the run's own, in s, for each file it loads and each pair it
#: may read (mqucifer/print-shop#421): a pair whose boxes don't meet reads in no time, and one
#: that does by OCCT's `common`.
OVERLAP_FILE_S = 5
OVERLAP_PAIR_S = 2
#: A call, ask or round's number in a refusal, which moves while the refusal is the same.
NUMBERED = re.compile(r"\b(calls?|asks?|rounds?) \d+")
#: A swapped need's old reading where `needs` didn't read it, as it had its reason
#: (mqucifer/print-shop#494).
NOT_READ = "not read: a reason was given"
#: Who a note is from, unless a person says.
NOTE_FROM = "the people running this"
#: Each check's latest tries a conversation started again from the record is given: the rest
#: are in `record/CHECKS.md`.
AGAIN_TRIES = 6
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
#: A compaction's note when no check's latest try fails: it opens as the failing list does.
NOTHING_FAILING = "Compacted. No check's latest try fails."
#: Every compaction's note says it (mqucifer/print-shop#444): a design run's readings were printed
#: and lost to compaction, and it wrote the same measuring script again, several times over.
KEEP_MEASURED = (
    "Earlier replies, and the figures they printed, are gone from above. Keep what you measure in "
    "a file in your work folder, such as `measured.md`: each figure, what read it and on which "
    "files, added as you read it. Read that file before measuring anything again, rather than "
    "writing the same check again."
)
#: Said once to an assembly run with no needs settled by `Limits.assembly_needs_by` calls
#: (mqucifer/print-shop#444).
ASSEMBLY_NEEDS = (
    "{n} calls in, this assembly run has no needs settled. The request says what they are: set "
    "them now, {how}, before measuring further. Each need's check is what the measuring is for, "
    "so measure against it, and keep what you read in a file in your work folder."
)
#: What a person said that the compaction note names, as the model's told it.
SAID_KINDS = {
    "note": "note",
    "send_back": "send-back note",
    "answers": "answers",
    "pick": "pick",
    "fix_first": "fix-first",
    "tweak": "tweak",
}
#: A round's opening where every need passed and a check of the harness's own didn't.
OWN_CHECKS_DIDNT = "and the harness's own checks on the files to be printed didn't."
#: A request's `## Kind` word that makes its run an assembly run, as `furniture-assembly`
#: (mqucifer/print-shop#365). `assembly` alone names no toolset, so `start` refuses it since
#: mqucifer/print-shop#445; a run started with it before still reads as one.
ASSEMBLY_KIND = "assembly"
#: How much of a person's message the compaction note quotes, where it asks nothing.
SAID_CHARS = 300
VARIANT = re.compile(r"[A-Za-z0-9_-]{1,24}")
#: A question that offers lettered options: "A (...) or B (...)?", "A, B or C?". On
#: `eval-change-2` ask 4 drew A and B in one picture, and the pick "A" was refused, as a picture's
#: picks are yes or none (mqucifer/print-shop#66).
LETTERED = re.compile(r"\b([A-H])\b[^?]*?\bor\s+\(?([A-H])\b")
#: What `set_aside`'s refusal of a need's or the kind's own check says to do instead
#: (mqucifer/print-shop#410). On a design run an operator's answer said to set aside one of the
#: kind's own checks, the refusal said only that it couldn't be, and the model drafted its stop
#: and went round the check for hours without sending it.
AT_THE_STOP = (
    "A held check doesn't hold back a stop: send it with `ask` and `send_ask`, and the check goes "
    "beside the question as it stands. Whether it's wrong is a person's to rule on there, in the "
    "pick, and their ruling is shown with it from then on. If you think the check reads the part "
    "wrongly, say so in the question."
)
RULED_ALREADY = (
    "A person has ruled on it: {said}. It stays shown with that ruling, and needs nothing more "
    "from you: go on, or send the stop."
)
#: A failing need's bench text shown in the reply.
FAILURE_CHARS = 4000
#: The default views on an `ask`'s sheet and on the sheet at approval, and each picture's side.
ASK_VIEWS = ("iso", "top", "front")
ASK_SIZE = "512"
#: The most rows of a sheet at approval the model is shown. The person always has it, and a very
#: tall picture could fail the call that carries it, which isn't worth a run.
SHOWN_ROWS = 4
#: Said where a settled need's files or count followed the part (mqucifer/print-shop#59).
FOLLOWED = (
    "Needs whose files or pane count follow the part, as `glass` declares it, every figure as "
    "settled:"
)
#: A sheet's row name, from a file's name where nobody gave it one.
NOT_IN_A_NAME = re.compile(r"[^A-Za-z0-9_-]+")


class Refused(RuntimeError):
    """A start or a resume that can't go ahead, said in plain words. Nothing has changed."""


@dataclass
class State:
    """What a run has to remember across its stops, beside the conversation in its events."""

    name: str
    request_sha: str
    stage: str = "intake"
    round: int = 0
    needs_version: int = 0
    needs_open: bool = True
    needs: list[dict[str, Any]] = field(default_factory=list)
    picks: dict[str, dict[str, Any]] = field(default_factory=dict)
    asks: int = 0
    questions: int = 0
    stop: dict[str, Any] | None = None
    ending: dict[str, Any] | None = None
    restarts: int = 0
    unchanged: int = 0
    last_files: dict[str, str] = field(default_factory=dict)
    last_readings: dict[str, dict[str, Any]] = field(default_factory=dict)
    said: list[str] = field(default_factory=list)
    harness: list[str] = field(default_factory=list)
    # Relayed notes: a source of their own, and kept for a conversation that starts from the record.
    notes: list[str] = field(default_factory=list)
    approvals: int = 0
    # Needs changed while their old check failed, or with their reason before it was read again
    # (mqucifer/print-shop#494), with the reason: shown at the next stop.
    swaps: list[dict[str, Any]] = field(default_factory=list)
    # An ask drawn and shown to the model, which hasn't said what's in it yet, so it hasn't gone.
    draft: dict[str, Any] | None = None
    # The kind the request names, whose toolset the run has: None for the core only. `toolsets`
    # is false for a run from before them, which keeps every command it had.
    kind: str | None = None
    toolsets: bool = False
    # The toolset line `start` printed: the kind, the toolset it took and its bench commands
    # (mqucifer/print-shop#445). None for a run started before it.
    toolset_line: str | None = None
    # The toolset the conversation's first message was built with, by its kind, `core` for the
    # core: None for a run started before it, read as that start read its kind. And the toolset
    # the model was last told it has now, where that's another (mqucifer/print-shop#445).
    start_toolset: str | None = None
    toolset_told: str | None = None
    # The files the latest `done` named as the part, and the call it was at: a file it left out
    # has left the part, and a failing `thin` on it isn't said any more.
    part: list[str] | None = None
    part_at: int | None = None
    # The request's set form (`request.py`), read at the start. None for a run started before it,
    # which carries on as it began: no lines held, no stops, and no breakdown asked for.
    form: dict[str, Any] | None = None
    breakdowns: int = 0
    # The call the first breakdown was kept at, and the call a reply last said what comes next
    # to a run building at intake, 0 if never (`nudge.py`, mqucifer/print-shop#146).
    breakdown_call: int = 0
    intake_nudged: int = 0
    # Each stop passed: its ask, the pick, who made it and at which call.
    stops: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Who opened the fixed needs, with a note, so they may change at the next `needs`.
    fixed_open: dict[str, Any] | None = None
    # Each failing check the model said doesn't apply, and why: held out of the list of failing
    # checks, and shown at the next stop (`holding.py`). One with `unread_file` is a part file the
    # model says no need has to read (mqucifer/print-shop#52).
    asides: list[dict[str, Any]] = field(default_factory=list)
    # The latest frames and panes `done` or `ask` declared, for the kind's standing checks
    # (`standing.py`).
    glass: list[dict[str, Any]] | None = None
    # The files the latest `done` declared printed as one object, each with its material, one
    # entry an object: an ask reads its downward faces with them (mqucifer/print-shop#531).
    together: list[dict[str, str]] = field(default_factory=list)
    # Each `needs` refused once they were settled, shown beside the next question.
    needs_refused: list[dict[str, Any]] = field(default_factory=list)
    # Who each of `notes` is from, in order: a run from before this has none, and its notes were
    # all from the people running this.
    notes_from: list[str] = field(default_factory=list)
    # Each description of the part the model wrote, by key: what it is, the call it was written
    # at, and the part's files then, by what they hold (`descriptions.py`). A run from before this
    # has none kept, and nothing of it goes stale.
    described: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Each piece of geometry as the harness last saw it, and the call by which it was so.
    geometry: dict[str, list[Any]] = field(default_factory=dict)
    # Each description sent again or said to still hold, shown at the next stop.
    restated: list[dict[str, Any]] = field(default_factory=list)
    # What the model established with `fact`, by name, in the order first set
    # (mqucifer/print-shop#78): `record/FACTS.md` holds them, and every new conversation, every
    # compaction's note and every resume gives them whole.
    facts: dict[str, dict[str, Any]] = field(default_factory=dict)
    # The facts listed beside a person's answers, note or pick, until `mark_facts` marks each
    # kept or changed against it (mqucifer/print-shop#314): who, what they said, the call it came
    # before and the facts' names.
    facts_beside: dict[str, Any] | None = None
    # Each fact changed against a person's word: its name, its old fact, what it is now (None if
    # removed), who and what it was changed against, why, and the call.
    facts_changed: list[dict[str, Any]] = field(default_factory=list)
    # The last thing a person said to the model: its kind, who, the text and the call it came
    # before. Every compaction's note says what it asked.
    last_said: dict[str, Any] | None = None
    # The reasoning-trim switch, as the start or a resume set it: the tokens of past reasoning
    # it trims at and the turns it keeps. None is off (mqucifer/print-shop#527).
    trim_reasoning: dict[str, int] | None = None
    # A note's reopening of the settled needs, until `needs` is taken: who, from what, the needs
    # it set beside the note, and whether they've been shown (mqucifer/print-shop#79).
    reopened: dict[str, Any] | None = None
    # Each overlap with a given part a person accepted at an ask: the need, its command, the ask
    # and who (mqucifer/print-shop#79).
    overlaps: list[dict[str, Any]] = field(default_factory=list)
    # Each new conversation from the record: why, one of `context_full`, `end_checks` and
    # `send_back`, and the call it came before (mqucifer/print-shop#150). `restarts` counts the
    # `context_full` ones alone, against their limit.
    restart_kinds: list[dict[str, Any]] = field(default_factory=list)
    # The end checks' latest send-back, until they pass: its round, its note, the pairs of files
    # that failed and its decision's id (`end_checks.py`). Each compaction's note and each new
    # conversation gives the note again while it stands.
    end_sent: dict[str, Any] | None = None
    # Each failing pair of files a person accepted at an ask that showed the end checks: the
    # pair, the ask, who and their reason.
    end_accepted: list[dict[str, Any]] = field(default_factory=list)
    # The lesson written for each failing pair and what it came to, so a second send-back for
    # the same writes no second lesson.
    end_lessons: dict[str, int] = field(default_factory=dict)
    # Each approval a send-back after it withdrew: its stop, its decision's id, who withdrew it,
    # why, when, and the send-back's own decision (mqucifer/print-shop#150).
    withdrawn: list[dict[str, Any]] = field(default_factory=list)
    # Each fault a pick's `fix_first` named, with the bench check its rule names, its latest
    # reading and the way the model said it took (`faults.py`, mqucifer/print-shop#175). What
    # was suggested with it isn't kept.
    faults: list[dict[str, Any]] = field(default_factory=list)
    # Each reference as it was given, by the sha256 of its bytes at the start: what an assembly
    # run's `done` holds a placed file to (`assembled.py`, mqucifer/print-shop#310). None for a
    # run from before, which holds only the hashes a person states.
    given: dict[str, str] | None = None
    # The assembly file the latest `done` named in `part`, if it named one: a bench reading of a
    # given file it places is given `--placed` with it.
    assembly: str | None = None
    # An assembly run, puts given parts together and makes none: set by whoever starts it, or a
    # person at a resume, never by the model. Only such a run's `done` takes an assembly file in
    # `part` (mqucifer/print-shop#310).
    assembly_run: bool = False
    # The request's lip rules for stained glass's own `capture`, each its full rim and least in
    # mm before play and the share left visible: `all` for every frame not named, `frames` by
    # the frame, and who gave them (`standing.lips_from`). Set by whoever starts the run or a
    # person at a resume, never by the model (mqucifer/print-shop#400). None reads at
    # `capture`'s own.
    glass_lips: dict[str, Any] | None = None
    # The reasoning effort each call's body sends, one of `send.EFFORTS`, from `--effort` at the
    # start or a resume, never the model's to set (mqucifer/print-shop#509). None sends none, and
    # the alias's goes. It holds for every process of the run until a resume gives another.
    effort: str | None = None
    # Each ruling a person made in a pick on a held check (`holding.Ruling`,
    # mqucifer/print-shop#410): the check as they named it, who, their words and the ask. It
    # stays shown with the check, and the model is told it needs nothing more.
    rulings: list[dict[str, Any]] = field(default_factory=list)
    # Each held check dropped as its files are gone, once a stop has said so: its command, files
    # and latest try's call (`holding.key_of`).
    gone_shown: list[list[Any]] = field(default_factory=list)
    # Since when an ask has stood drafted and unsent: the call and the compactions then. A new
    # `ask` before it goes doesn't move it; a stop that goes out, or a resume, clears it
    # (mqucifer/print-shop#410).
    unsent: dict[str, int] | None = None
    # The latest well-formed `done`'s arguments, for `"again": true` (mqucifer/print-shop#417):
    # on a design run the model re-read a long arguments file after every compaction to rebuild
    # them.
    done_args: dict[str, Any] | None = None
    # `done`'s last refusal while it stands: its kind, its reply, its call, and how many times
    # running it came the same (`times`), each call it came at. A `done` that runs clears it, and a
    # resume starts `times` again. It leads every compaction's note and a conversation started
    # again from the record (mqucifer/print-shop#417).
    done_refused: dict[str, Any] | None = None
    # The last call that made progress, and what it's read from, for `thrashing`
    # (mqucifer/print-shop#417): a part file written, a need settled or changed, a stop sent or
    # answered, or `done` with new arguments. A resume or a send-back counts, and a run from
    # before this is read at its current call on load (mqucifer/print-shop#453). `progress_key`
    # is the needs and the stops' counts as they stood, and `progress_files` each part file as
    # `descriptions.seen` keeps it.
    progress_at: int = 0
    progress_key: str = ""
    progress_files: dict[str, list[Any]] = field(default_factory=dict)
    # Each assembly file as it stood, by what it holds (`assembled.in_work`): an assembly run's
    # part is its assembly file, so one written with new contents is progress
    # (mqucifer/print-shop#444). None for a run from before this, kept from its next load.
    progress_assemblies: dict[str, str] | None = None
    # The call an assembly run with no needs settled was told to set them, 0 if never: it's said
    # once (`Limits.assembly_needs_by`, mqucifer/print-shop#444).
    needs_nudged: int = 0
    # The open tweak of an approved part (`tweaks.py`, mqucifer/print-shop#451): who asked, what
    # changes, its regions, the approval and decision it starts from with that ending, each part
    # file as approved by what it holds and kept in `tweaks/n/before/`, the script, each bench
    # need's reading and command at approval, and its stop for approval once asked. None
    # outside a tweak. Each that ended, how, in `tweaks`; each approval a tweak's approval took
    # the place of, in `superseded`.
    tweak: dict[str, Any] | None = None
    tweaks: list[dict[str, Any]] = field(default_factory=list)
    superseded: list[dict[str, Any]] = field(default_factory=list)
    # Each given file taken by its approval, `approved: <run>` or `<run>#<n>`, as it stands: the
    # approval, its decision and round, the file as approved and its sha256, and where it was
    # named (`by_approval.py`, mqucifer/print-shop#452). Each re-approval taken since, with the
    # notes kept before it, so its hash holds after them; and while the next `done` keeps what
    # it doesn't touch, the round read before it.
    by_approval: dict[str, dict[str, Any]] = field(default_factory=dict)
    reapprovals: list[dict[str, Any]] = field(default_factory=list)
    reread: dict[str, Any] | None = None
    # What the model was told of a reopening of the needs, while they're open, and of parts
    # approved again, until the stop for approval: one-off relays every compaction's note gives
    # again, since a compaction drops the turn they came in (mqucifer/print-shop#527).
    reopen_said: str | None = None
    # A reopening of the settled needs, by a note, a pick's fix-first or a `none` at the plan,
    # until `needs` is taken or a stop goes out: what reopened them, the call, and the needs it
    # left open. Each part-file write until then is answered naming them (mqucifer/print-shop#525).
    needs_unsent: dict[str, Any] | None = None
    # The call each check's same-verdict count starts after (mqucifer/print-shop#525): the last
    # `blocked`, or the last word from a person, a resume with answers, a pick or a note, a
    # send-back or a tweak (`_spoken`). An ask sent, its questions and a set-aside are read from
    # the ledger and the asides.
    checks_from: int = 0
    # Each part approved again since the last stop for approval, by its file: its line as the
    # model was told it.
    reapproved_lines: dict[str, str] = field(default_factory=dict)


def repository_version() -> tuple[str, bool]:
    """This checkout's commit, and whether it has uncommitted changes to tracked files."""
    where = str(host.REPOSITORY)
    try:
        commit = subprocess.run(
            ["git", "-C", where, "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        ).stdout.strip()
        changed = subprocess.run(
            ["git", "-C", where, "status", "--porcelain", "--untracked-files=no"],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown", True
    return commit, bool(changed)


def picked_by_words(by: str) -> str:
    """Who picked, as a sentence's subject. "The Sponsor" is said only of the Sponsor."""
    if by == SPONSOR:
        return "The Sponsor"
    return f"A stand-in for the Sponsor ({by[len(STAND_IN) :].strip()})"


def from_words(who: str) -> str:
    """Who sent something, as the model's told it: "the Sponsor" only of the Sponsor, a stand-in
    by name, and anyone else as `--from` gave them (mqucifer/print-shop#53)."""
    if who == SPONSOR:
        return "the Sponsor"
    if who.startswith(STAND_IN) and who[len(STAND_IN) :].strip():
        return f"a stand-in for the Sponsor ({who[len(STAND_IN) :].strip()})"
    return who.strip() or NOTE_FROM


def _decides(by: str) -> bool:
    """The Sponsor, or someone who says they stand in for them and who."""
    return by == SPONSOR or (by.startswith(STAND_IN) and bool(by[len(STAND_IN) :].strip()))


def _who_decides(by: str, path: object) -> None:
    """A pick or a decision says who made it, so someone else's can't pass for the Sponsor's."""
    if not _decides(by):
        raise Refused(
            f'{path}: `by` says who picked: "{SPONSOR}" only if they did, or '
            f'"{STAND_IN} <who>" for anyone standing in. Not {by!r}'
        )


def _effort_known(effort: str | None) -> None:
    """A run's `--effort` is one the served model lists, or none (mqucifer/print-shop#509)."""
    if effort is not None and effort not in EFFORTS:
        raise Refused(f"an effort is one of {', '.join(EFFORTS)}: not {effort!r}")


def _rulings_read(
    given: Any, asked: dict[str, Any], path: object
) -> list[tuple[list[str], str]]:
    """A pick's `rulings`: each a held check the question showed, by its command, and what the
    person makes of it (mqucifer/print-shop#410). A check the question didn't show is refused, so
    a ruling can't land on nothing."""
    if given is None:
        return []
    if not isinstance(given, list):
        raise Refused(f'{path}: `rulings` is a list of {{"check": ..., "ruling": ...}}')
    held = asked.get("held_checks") or []
    shown = [(str(h["command"]), tuple(h["files"])) for h in held]
    found: list[tuple[list[str], str]] = []
    for one in given:
        if not isinstance(one, dict) or set(one) != {"check", "ruling"}:
            raise Refused(f'{path}: each ruling is {{"check": ..., "ruling": ...}}: not {one!r}')
        words = str(one["ruling"] or "").strip()
        if not words:
            raise Refused(f"{path}: the ruling on `{one['check']}` says nothing")
        try:
            argv = shlex.split(str(one["check"] or ""))
        except ValueError as exc:
            raise Refused(f"{path}: `{one['check']}` can't be read: {exc}") from exc
        argv = nudge._words(argv)
        if nudge.check_of(argv) not in shown:
            named = "; ".join(f"`{c}{''.join(' ' + f for f in fs)}`" for c, fs in shown)
            raise Refused(
                f"{path}: `{one['check']}` isn't a held check the question showed, by its command "
                f"and files. It showed: {named or 'none'}"
            )
        of = [h for h in held if (str(h["command"]), tuple(h["files"])) == nudge.check_of(argv)]
        apart = [h for h in of if not h.get("needs")]
        if not apart:
            # A need's own check: `done` reads it whatever's ruled, so a ruling would tell the
            # model the opposite of `done`'s next refusal.
            needs_named = ", ".join(f"`{n}`" for h in of for n in h.get("needs") or [])
            raise Refused(
                f"{path}: `{one['check']}` is {needs_named}'s own check, which `done` reads "
                "whatever is ruled. To change what it asks, reopen the needs with a note "
                "(`resume --reopen-needs --note FILE`), or name it in `fix_first` to have it "
                "fixed."
            )
        if nudge.options(argv) and not any(
            holding._settings(list(t["argv"])) == holding._settings(argv)
            for h in apart
            for t in h["tries"]
        ):
            tried = "; ".join(f"`{shlex.join(t['argv'])}`" for h in apart for t in h["tries"])
            raise Refused(
                f"{path}: `{one['check']}` names figures no held try of it was at, so it would "
                f"mark nothing. The question showed: {tried}. Name one of those, or the check "
                "without figures for every try of it."
            )
        found.append((argv, words))
    return found


def _sheet_line(line: str) -> bool:
    """A line of `render`'s answer that says what's on its sheet."""
    if line.startswith(("verdict:", "drawn:", "variant ", "scratch/")):
        return True
    return "not seen in any view" in line or "overlap by" in line


def _look_args(looks: dict[str, dict[str, str]]) -> list[str]:
    return [
        f"--look={colours_module.argument(name, look['colour'], look.get('label', ''))}"
        for name, look in looks.items()
    ]


def shared_files(groups: list[dict[str, Any]], part: list[str]) -> list[str]:
    """The files of `part` in no group, which print with every group."""
    owned = {f for g in groups for f in g["files"]}
    return [f for f in part if f not in owned]


def plates(
    groups: list[dict[str, Any]], part: list[str], glass: list[glass_checks.Glass]
) -> list[dict[str, Any]]:
    """What prints together, read for the same space: each group with the files in no group,
    as before, but a flush pane where it sits is left out, as it prints as its laid file; and a
    group holding a flush frame or a laid file prints as its plates (mqucifer/print-shop#421):
    each frame with its `with`, any flat panes, and every other printed file of the group, read
    against each other as before; and each flush frame's laid files on a plate of their own, read
    together. A laid file lies at its pane's place, in the frame, by design. One frame is never
    read against another, nor one frame's laid files against another's, because each flush frame
    prints alone, at its own pause: frames built each in their own flat coordinates, as quarters
    of a panel, lie on one another as drawn. Should two ever share a bed, this is the rule to
    change (`docs/rounds.md`). Each is {"group", "plate", "files"}, "plate" None for a group
    read whole."""
    seated = {p for one in glass if one.flush for p in one.panes}
    laid_of = [(one.frame, [laid for _, laid in one.laid]) for one in glass if one.flush]
    laid = {f for _, files in laid_of for f in files}
    shared = shared_files(groups, part)
    found: list[dict[str, Any]] = []
    for group in groups:
        name = group["name"]
        together = [f for f in dict.fromkeys([*group["files"], *shared]) if f not in seated]
        frames = [one for one in glass if one.frame in together]
        if not any(one.flush for one in frames) and not laid & set(together):
            found.append({"group": name, "plate": None, "files": together})
            continue
        owned = {f for one in frames for f in [one.frame, *one.others, *one.panes]}
        others = [f for f in together if f not in owned and f not in laid]
        for one in frames:
            own = [one.frame, *one.others, *one.panes]
            files = [f for f in together if f in own or f in others]
            found.append({"group": name, "plate": f"the frame `{one.frame}`", "files": files})
        if others and not frames:
            found.append({"group": name, "plate": "the other files", "files": others})
        for frame, files in laid_of:
            on = [f for f in together if f in files]
            if on:
                found.append({"group": name, "plate": f"`{frame}`'s laid panes", "files": on})
    return found


def overlap_seconds(base: int, plated: list[dict[str, Any]]) -> int:
    """The overlap helper's limit, by the files it loads and the pairs it may read: the run's own
    limit at least, and the hour at most (mqucifer/print-shop#421)."""
    files = {f for plate in plated for f in plate["files"]}
    pairs = len(overlap_module.pairs_of(sorted(files), [p["files"] for p in plated]))
    wanted = base + OVERLAP_FILE_S * len(files) + OVERLAP_PAIR_S * pairs
    return max(base, min(host.TWO_PASSES, wanted))


def _clashes(plated: list[dict[str, Any]], overlap: dict[str, Any]) -> list[str]:
    """Each pair of files printed together that takes the same space, by both methods, and each
    such pair the helper didn't reach, which isn't taken as clear."""
    if overlap.get("error"):
        return [f"which files take the same space couldn't be read: {overlap['error']}"]
    unread = overlap.get("unread") or {}
    found = [f"`{name}` couldn't be read: {why}" for name, why in unread.items()]
    unreached = {tuple(sorted(p)) for p in overlap.get("unreached") or []}
    # A file on every frame's plate of a group is said with its pair once in that group.
    said_of: set[tuple[str, str, str]] = set()
    for plate in plated:
        together = set(plate["files"])
        on = f" on one plate, {plate['plate']}" if plate["plate"] else ""
        for pair in overlap.get("pairs") or []:
            a, b = pair["files"]
            occt = pair.get("occt_mm3")
            agreed = occt is None or occt > overlap_module.SLIVER_MM3
            key = (plate["group"], *sorted((a, b)))
            if a in together and b in together and agreed and key not in said_of:
                said_of.add(key)
                shown = f"{pair['mesh_mm3']:g} mm³" + (f", {occt:g} by OCCT" if occt else "")
                found.append(
                    f"`{a}` and `{b}` share {shown}, and the group `{plate['group']}` prints them "
                    f"together{on}: files printed together can't take the same space. Name "
                    "`groups`, each with its own files, for the ways it prints"
                )
        missed = [
            p
            for p in unreached
            if p[0] in together and p[1] in together and (plate["group"], *p) not in said_of
        ]
        said_of.update((plate["group"], *p) for p in missed)
        if missed:
            limit = overlap.get("limit_s")
            said = ", ".join(f"`{a}` and `{b}`" for a, b in sorted(missed))
            found.append(
                f"{said}, which the group `{plate['group']}` prints together{on}, weren't read "
                "for the same space before the overlap helper's "
                + (f"{limit:g} s " if limit else "")
                + "limit, so they aren't taken as clear"
            )
    return found


def _same_check(a: Need, b: Need) -> bool:
    return (a.by, a.command, a.verdicts, a.number, a.at_least, a.at_most, a.look_for) == (
        b.by,
        b.command,
        b.verdicts,
        b.number,
        b.at_least,
        b.at_most,
        b.look_for,
    ) and (a.file, a.side) == (b.file, b.side)


#: A word of a command that's a file: a name with an extension of letters, as `assembly.json` or
#: `parts/lid.step`, and never a figure such as `0.2`.
A_FILE = re.compile(r"[^\s=]*[A-Za-z_][^\s=]*\.[A-Za-z][A-Za-z0-9]*")


def _check_files(need: Need) -> list[str]:
    """The files a check names: a bench command's file words, each option's value with them, or
    a bed need's file. None for the Sponsor's eye."""
    if need.by == needs.BED:
        return [need.file] if need.file else []
    if need.by != "bench":
        return []
    try:
        words = need.argv()[1:]
    except ValueError:
        return []
    values = [w.split("=", 1)[-1] for w in words]
    return list(dict.fromkeys(_a_path(w) for w in values if A_FILE.fullmatch(w)))


def _a_path(word: str) -> str:
    """A file as the run's folder has it, however it's spelt: `./lid.step`, `/work/lid.step`
    and `parts/../lid.step` are all `lid.step`."""
    return posixpath.normpath(word.removeprefix("/work/"))


def _files_said(text: str) -> set[str]:
    """Each file words name, as the run's folder has it (`_a_path`)."""
    words = (w.rstrip(".") for w in re.findall(r"[\w./-]+", text))
    return {_a_path(w) for w in words if A_FILE.fullmatch(w)}


def _file_named(said: set[str], file: str) -> bool:
    """Whether a file is among those words name: by its path, or by its name alone where the
    words give no folder."""
    return file in said or posixpath.basename(file) in {f for f in said if "/" not in f}


def _swap_what(instead: Need | None, passes: bool = False) -> str:
    """What a set does to a need whose check fails: where it's a bench check that's read, that it
    passes; where the reason is asked for first, nothing is read of it."""
    if instead is None:
        return "drops it"
    if instead.by == "eye":
        return "gives it to the Sponsor's eye"
    if instead.by == needs.BED:
        return f"checks it by `on_bed`, as `{needs.check_said(instead)}`"
    said = f"changes its check to `{instead.command}` ({instead.limit()})"
    return f"{said}, which passes" if passes else said


def _toolset_key(toolset: toolsets.Toolset) -> str:
    """A toolset as the state keeps it: its kind, or `core`."""
    return toolset.kind or "core"


def _backticked(names: tuple[str, ...]) -> str:
    return ", ".join(f"`{n}`" for n in names)


def _closed(name: str) -> str:
    return (
        "this run is closed: a person ended it without approving it. Nothing goes on from here "
        f"but its after-action review: scripts/rounds.py after-action {name}"
    )


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _write_atomic(path: Path, text: str) -> None:
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


class Run:
    """One run's folder, its state, and the tools that belong to it."""

    def __init__(
        self,
        folder: Path,
        send: Callable[[dict[str, Any]], dict[str, Any]],
        limits: Limits | None = None,
        alias: str = ALIAS,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.folder = folder
        self.work = folder / "work"
        self.limits = limits or Limits()
        self.state: State
        self.ledger = DesignLedger(folder.parent / "ledger.sqlite")
        self.box = Box(self.work, self.limits.command_seconds)
        # A part built flat is placed wherever the harness reads it against a given part
        # (mqucifer/print-shop#201).
        self.box.placing = self._placed_argv
        self.recorder: records.Recorder | None = None
        self.tools = WorkTools(self.work, self.box, self, int(self.limits.work_gb * 10**9))
        self.session = Session(
            tools=self.tools,
            send=send,
            alias=alias,
            events=folder / "events.jsonl",
            limits=self.limits,
            stop_file=folder / "stop",
            work=self.work,
        )
        if sleep is not None:
            self.session.sleep = sleep
        # After a compaction, a note: each check whose latest try fails (`holding.py`), the
        # facts, the open needs and what a person last asked (mqucifer/print-shop#78).
        self.session.after_compaction = self.compaction_note
        # A compaction rebuilds the conversation from the record, as a restart does, and keeps
        # the newest turns whole (mqucifer/print-shop#527).
        self.session.from_the_record = self.compacted_opening
        # What the after-action review says to the model, while it runs: a compaction in it
        # gives it again.
        self._review_opening: list[str] | None = None
        # The call the required skills were last given whole before, so a start given twice
        # before one call is recorded once.
        self._skills_given_at = 0
        self.tools.at_call = lambda: self.session.requests
        # A reply leads with what a stuck model needs said first (`stuck.py`), and the call whose
        # replies have had the line after a call that circled.
        self.session.lead = self.lead
        self._circled_at = 0
        # Each JSON file's reading as an assembly file, by its size and time, so `progress`
        # doesn't parse one unchanged again (mqucifer/print-shop#444).
        self._assemblies_seen: assembled.Seen = {}
        # Each bench command's last answer on the files as they stand, by its words, with the
        # files it ran on: `_read_now` doesn't read it again on the same files
        # (mqucifer/print-shop#482). Kept in the run's folder, so a resumed run starts from the
        # earlier processes' answers (mqucifer/print-shop#492).
        self._answers = judge.answers_kept(folder / judge.ANSWERS)
        # Under the ask-only lock, the stage's own way to a stop stays open
        # (mqucifer/print-shop#192).
        self.session.stage_open = self.stage_open
        # A drafted ask that isn't sent ends the run, past its limit (mqucifer/print-shop#410), and
        # so do compactions with no progress between them (mqucifer/print-shop#417).
        self.session.due = self.due

    # Starting and going on

    @classmethod
    def start(
        cls,
        root: Path,
        name: str,
        request: str,
        references: list[Path],
        send: Callable[[dict[str, Any]], dict[str, Any]],
        limits: Limits | None = None,
        alias: str = ALIAS,
        sleep: Callable[[float], None] | None = None,
        assembly_run: bool = False,
        glass_lips: dict[str, Any] | None = None,
        effort: str | None = None,
    ) -> Run:
        """A new run's folder, made once, before any call. `assembly_run` marks a run given
        approved parts to put together, which finishes with its assembly file
        (mqucifer/print-shop#310). `effort` is the reasoning effort each call's body sends, in
        place of the alias's (mqucifer/print-shop#509)."""
        if not NAME.fullmatch(name):
            raise Refused(f"a run's name is letters, digits, `.`, `_` and `-`: not {name!r}")
        _effort_known(effort)
        resolved = root.expanduser().resolve()
        if resolved.is_relative_to(host.REPOSITORY.resolve()):
            raise Refused(f"{resolved} is inside this repository, which is public")
        if not request.strip():
            raise Refused("the request is empty")
        try:
            form = forms.read(request)
        except forms.NotAForm as exc:
            raise Refused(str(exc)) from exc
        # Said before anything is made, never found mid-run (mqucifer/print-shop#445).
        wrong_kind = toolsets.refusal(form.kind)
        if wrong_kind:
            raise Refused(wrong_kind)
        for reference in references:
            if not reference.is_file():
                raise Refused(f"there's no reference file {reference}")
        if len({r.name for r in references}) != len(references):
            raise Refused("two reference files have the same name")
        folder = resolved / name
        if folder.exists():
            raise Refused(f"{folder} exists: `resume` goes on with it")
        # A part named by its approval, read before anything is made (mqucifer/print-shop#452).
        taken, placings = _by_approval_at_start(resolved, request, references)
        folder.mkdir(parents=True)
        (folder / "work" / "references").mkdir(parents=True)
        (folder / "work" / "record").mkdir()
        (folder / "request.md").write_text(request, encoding="utf-8")
        for reference in references:
            shutil.copyfile(reference, folder / "work" / "references" / reference.name)
        for file, (one, _, _) in taken.items():
            shutil.copyfile(one.source_path, folder / "work" / file)
        for file, data in placings.items():
            (folder / "work" / file).write_text(json.dumps(data, indent=1), encoding="utf-8")
        run = cls(folder, send, limits, alias, sleep)
        commit, dirty = repository_version()
        run.state = State(
            name,
            _sha(request),
            harness=[f"{commit}{'+changes' if dirty else ''}"],
            form=form.plain(),
            kind=toolsets.key(form.kind) if form.kind else None,
            toolsets=True,
            given=assembled.at_start(folder / "work"),
            assembly_run=assembly_run,
            glass_lips={**glass_lips, "by": "start"} if glass_lips else None,
            by_approval={
                file: by_approval.held(named, approval, one, 0)
                for file, (one, named, approval) in taken.items()
            },
        )
        if run.limits.trim_reasoning_at:
            run.state.trim_reasoning = {
                "at": run.limits.trim_reasoning_at,
                "keep": run.limits.trim_keep,
            }
        run.state.toolset_line = run.toolset.line(form.kind)
        run.state.start_toolset = _toolset_key(run.toolset)
        run.tools.use(run.toolset)
        if effort is not None:
            # The run's own, sent in each call's body: the alias's isn't read, as it isn't sent.
            run.state.effort = run.session.effort = effort
            effort_from = EFFORT_GIVEN
        else:
            read = getattr(send, "effort", None)
            effort, effort_from = (
                read(alias) if callable(read) else (UNKNOWN, "its sender doesn't read LiteLLM")
            )
        run.session._record("effort", alias=alias, effort=effort, said=effort_from)
        run._read_window()
        run.ledger.run_started(
            name,
            request_sha=run.state.request_sha,
            events=str(run.session.events),
            harness_commit=run.state.harness[0],
            skills_sha=skills.sha(run.toolset.skills),
            image=host.IMAGE,
            image_id=host.image_id(),
            alias=alias,
            limits=run.limits.recorded(),
            toolset={
                "kind": run.toolset.kind,
                "commands": list(run.toolset.commands),
                "skills": list(run.toolset.skills),
                "line": run.state.toolset_line,
            },
            reasoning_effort=effort,
            reasoning_effort_from=effort_from,
        )
        run.ledger.request_read(name, form)
        run.ledger.given_at_start(name, run.state.given or {})
        for file, held in run.state.by_approval.items():
            run.ledger.approved_part(name, file, held)
        if run.state.by_approval:
            run.session._record("by_approval", at_call=0, given=run.state.by_approval)
        if assembly_run:
            run.session._record("assembly_run", by="start", at_call=0)
        if glass_lips:
            run.session._record("glass_lips", by="start", at_call=0, **glass_lips)
        run._give_lessons()
        run._progress_seed()
        run.save()
        run._listen()
        run.session.begin(
            {"role": "system", "content": prompt.SYSTEM},
            {"role": "user", "content": run._start_text()},
        )
        run._skills_given()
        return run

    def _read_window(self) -> None:
        """The model's window, as LiteLLM's model info says it, so compaction's line is drawn
        from it (mqucifer/print-shop#178): at the start and on every resume, as each process's
        own, with a `window` event saying the line and where the window came from. Where LiteLLM
        doesn't say, the line is `session.WINDOW`'s. A sender that can't read it says nothing."""
        read = getattr(self.session.send, "window", None)
        if not callable(read):
            return
        window, said = read(self.session.alias)
        least = self.limits.max_tokens + self.limits.estimate_margin
        if window is not None and window <= least:
            said = f"{said} gave {window:,}, no more than the answer and the margin: not used"
            window = None
        if window is not None:
            self.limits = replace(self.limits, window=window)
            self.session.limits = self.limits
        else:
            said = f"{said}; `session.WINDOW` instead"
        self.session._record(
            "window",
            alias=self.session.alias,
            window=self.limits.window,
            said=said,
            answer=self.limits.max_tokens,
            margin=self.limits.estimate_margin,
            compact_at=self.limits.line(),
        )

    def _give_lessons(self) -> None:
        """The lessons a reviewer kept for the model, into the first message: its kind's first,
        then the general ones, chosen in each by the features the request names and then by
        score, an unscored one on a prior (mqucifer/print-shop#313), up to the start's budget
        (`Limits.start_lessons_chars`), with how many were left out, each by its number, and how
        to find them (mqucifer/print-shop#155). What's given is shown in the order a start showed
        it before (`lessons.shown`). A row of `run_lessons` for each given, and of
        `run_lessons_left` for each left out. `lessons.md` holds them as given, so a conversation
        started again from the record has the same."""
        kind = self._part_kind()
        budget = self.limits.start_lessons_chars
        found = lessons.to_give(self.ledger, kind, self._features())
        kept, left = lessons.within(found, budget)
        if not kept and not left:
            return
        kept = lessons.shown(self.ledger, kept, kind)
        said = lessons.block(kept, left, kind)
        (self.folder / "lessons.md").write_text(said + "\n", encoding="utf-8")
        lessons.give(self.ledger, self.state.name, kept)
        lessons.leave_out(self.ledger, self.state.name, left, budget)

    def _part_kind(self) -> str | None:
        """The request's kind of part, as it wrote it."""
        form = self._form()
        return form.kind if form is not None else None

    def _features(self) -> tuple[str, ...]:
        """The features the request names, by its words and its kind of part
        (`lessons.features_named`), that a start's lessons are chosen by."""
        request = (self.folder / "request.md").read_text(encoding="utf-8")
        return lessons.features_named(request, self._part_kind())

    def lessons(self, args: dict[str, Any]) -> Judged:
        """The model's `lessons` tool: a kept lesson found by words or by kind, or one whole by
        its number, which this run is then given (`lessons.look_up`). It changes nothing of the
        part, and no lesson's words."""
        found, reply, detail = lessons.look_up(
            self.ledger, self.state.name, self._part_kind(), args, self._features()
        )
        if not found:
            return Judged("lessons", "failed", reply, "no_lesson", detail=detail)
        return Judged("lessons", "ok", reply, detail=detail)

    def _listen(self) -> None:
        """Each event from here on goes to the ledger as it's kept."""
        self.recorder = records.Recorder(
            self.ledger,
            self.state.name,
            self.state.harness,
            self.limits.review_repeat_share,
            self.toolset.skills,
        )
        self.recorder.feed_all(transcript.events_of(self.session.events))
        self.session.heard = self.recorder.feed

    @classmethod
    def load(
        cls,
        folder: Path,
        send: Callable[[dict[str, Any]], dict[str, Any]],
        limits: Limits | None = None,
        alias: str = ALIAS,
        sleep: Callable[[float], None] | None = None,
    ) -> Run:
        if not (folder / "state.json").is_file():
            raise Refused(f"{folder} isn't a run")
        run = cls(folder, send, limits, alias, sleep)
        run.state = State(**json.loads((folder / "state.json").read_text(encoding="utf-8")))
        if run.state.trim_reasoning:
            # The start or a resume turned it on, so every process of the run has it.
            trim = run.state.trim_reasoning
            run.limits = replace(run.limits, trim_reasoning_at=trim["at"], trim_keep=trim["keep"])
            run.session.limits = run.limits
        # Its `--effort` holds for every process of the run (mqucifer/print-shop#509).
        run.session.effort = run.state.effort
        run.tools.use(run.toolset, run._start_toolset().required)
        run.session.restore()
        if not run.state.progress_at:
            # A run from before `thrashing` keeps none, or the default 0 once saved since: it's
            # read at its current call, so its earlier compactions aren't counted as one stretch
            # with no progress (mqucifer/print-shop#453). A run of this code has it past 0 from
            # its first tool, its needs and stops first kept then.
            run.state.progress_at = run.session.requests
        if not run.state.progress_files or run.state.progress_assemblies is None:
            run._progress_seed()
        run._read_window()
        # What the ledger hasn't got yet: an older run's, or what a killed process didn't reach.
        run._listen()
        return run

    def resume(
        self, note: str = "", reopen_needs: bool = False, note_from: str = NOTE_FROM
    ) -> list[str]:
        """Take in what a person wrote, ready to go on. Refused until it's there. What comes back
        is said to whoever resumed, in their terminal: on `eval-lid-1` and `eval-fit-2` a reopening
        with no note left the fixed needs locked, only the model was told, and each lost a round
        (mqucifer/print-shop#66)."""
        ending = (self.state.ending or {}).get("name")
        if ending == MET:
            raise Refused("this run ended at `met`, from before approval was a stop")
        if ending == APPROVED:
            raise Refused("this run is approved: only a send-back or a tweak goes on from here")
        if ending == CLOSED:
            raise Refused(_closed(self.state.name))
        stop = self.state.stop
        if stop and stop["kind"] == MET:
            raise Refused(
                f"this run is waiting for approval: {self.folder / 'approvals' / str(stop['n'])}. "
                "It takes `--approve` or `--send-back`, with `--by`"
            )
        # Read before anything changes, so one that can't be taken refuses the resume whole.
        reapproved = self._reapprovals_found()
        # A drafted ask's count starts again from here: whoever resumed has seen it. So do the
        # same `done` refusal's and, in `_go_on`, the compactions' (mqucifer/print-shop#417); the
        # refusal itself stands, and is said after the next compaction, until a `done` runs.
        self.state.unsent = None
        if self.state.done_refused:
            self.state.done_refused = {**self.state.done_refused, "times": 0, "at_calls": []}
        picked: dict[str, str] | None = None
        fault_told = ""
        # What a person said here, by kind and who, for the facts to be read against.
        arrived: list[tuple[str, str]] = []
        if stop and stop["kind"] == "questions":
            self._take_answers(int(stop["n"]), note_from)
            arrived.append(("answers", note_from))
        elif stop and stop["kind"] == "ask":
            picked = self._take_pick(int(stop["n"]), reopening=reopen_needs)
            fault_told = picked.pop("told")
            arrived.append(("pick", picked["by"]))
        self._go_on()
        told: list[str] = [self._toolset_changed()]
        told.append(self._reapprovals_taken(reapproved, note_from))
        told.append(self._withdrawn_told(note_from))
        if reopen_needs:
            # A note from someone who decides opens the fixed needs, and so does a pick's
            # fix-first, which only someone who decides writes (mqucifer/print-shop#66).
            if note.strip() and _decides(note_from):
                told.append(self._reopen(note_from, True))
            elif picked and picked.get("fix_first"):
                told.append(self._reopen(picked["by"], True, "the pick's fix-first"))
            else:
                told.append(self._reopen(note_from, bool(note.strip())))
        if note.strip():
            self._note(note.strip(), note_from)
            arrived.append(("note", note_from))
        if arrived:
            self._spoken()
        told.append(self._set_beside())
        told.append(self._facts_beside(arrived))
        # How the run holds each fault of a fix-first's list, and any it took the place of
        # (mqucifer/print-shop#175).
        told.append(fault_told)
        self.save()
        return [t for t in told if t]

    def _reopen(self, who: str, noted: bool, whence: str = "the note") -> str:
        """The needs may be settled again. A fixed need, a non-negotiable's, changes only by the
        Sponsor, or someone standing in who says who, with a note or a pick's fix-first: anyone
        else's reopening leaves the fixed needs as they are (mqucifer/print-shop#37). What comes
        back is said to whoever reopened them, as the model is told."""
        self.state.needs_open = True
        fixed = [n.id for n in self._needs() if n.fixed]
        said = (
            "The needs may be settled again: send `needs` with the whole list if they should "
            "change."
        )
        named = ", ".join(f"`{f}`" for f in fixed)
        told = "The needs are open again" + (
            ", with no fixed need among them." if not fixed else ""
        )
        if noted and _decides(who):
            self.state.fixed_open = {"by": who}
            if fixed:
                said += f" The fixed needs may change too, as {whence} says."
                told += f", the fixed needs {named} too, by {whence} from {who}."
        elif fixed:
            said += (
                f" The fixed needs, {named}, stay as they are: a non-negotiable's need changes "
                "only by the Sponsor, with a note."
            )
            why = (
                f"the note is from {who}, who doesn't decide"
                if noted
                else "no `--note` came with it, and no pick's fix-first"
            )
            told += (
                f", but the fixed needs {named} stay locked: {why}. A fixed need opens only with "
                'a note from someone who decides, `--from sponsor` or `--from "stand-in: <who>"`, '
                "or a pick's `fix_first`. The model is told they stay."
            )
        self._relay("reopen_needs", who, said)
        self.state.reopen_said = said
        self._left_unsent(whence if noted else f"{from_words(who)}'s reopening")
        if noted and self.state.needs_version:
            self.state.reopened = {
                "by": who,
                "whence": whence,
                "at_call": self.session.requests + 1,
                "version": self.state.needs_version,
                "needs": [n.id for n in self._needs()],
                "fixed_locked": not self.state.fixed_open,
                "shown": False,
            }
        return told

    def _left_unsent(self, whence: str) -> None:
        """A reopening of settled needs, kept until `needs` is taken or a stop goes out, so each
        part-file write meanwhile names the needs it left open (mqucifer/print-shop#525). On a
        design run a fix-first reopened the needs, the files changed, and the needs never went
        again: at the next stop they described the files as they had been."""
        if not self.state.needs_version:
            return
        self.state.needs_unsent = {
            "whence": whence,
            "at_call": self.session.requests + 1,
            "needs": [n.id for n in self._needs()],
        }

    def _set_beside(self) -> str:
        """After a note that reopened the needs, each settled need set beside it, and `needs`
        held until each is marked kept or changed (mqucifer/print-shop#79). On `pi5-case-1` the
        model's own settled need said the opposite of a stand-in's note, nothing set the two side
        by side, and it sided with its need. Said after the note, so it reads against it. What
        comes back is said to whoever reopened them."""
        reopened = self.state.reopened
        if not reopened or reopened.get("shown"):
            return ""
        ids = set(reopened["needs"])
        settled = [n for n in self._needs() if n.id in ids]
        text = stuck.beside(
            settled,
            self.state.last_readings,
            str(reopened["whence"]),
            bool(reopened.get("fixed_locked")),
            self.state.overlaps,
        )
        self._relay("settled_beside", str(reopened["by"]), text)
        reopened["shown"] = True
        return (
            f"The model is shown its {len(settled)} settled needs beside the note, and `needs` is "
            "refused until each is marked kept or changed against it."
        )

    def _facts_beside(self, arrived: list[tuple[str, str]]) -> str:
        """After a person's answers, note or pick, each fact listed beside them, and `needs` and
        `done` held until `mark_facts` marks each kept or changed (mqucifer/print-shop#314). On a
        design run a stand-in corrected a fact at a questions stop, the model agreed and left the
        fact as it was, and two compactions later the claim was back. A run with no facts lists
        nothing. What comes back is said to whoever resumed."""
        kept = self._facts()
        if not kept or not arrived:
            return ""
        said = facts.whence([kind for kind, _ in arrived])
        who = list(dict.fromkeys(from_words(by) for _, by in arrived))
        text = facts.beside(kept, said)
        self.state.facts_beside = {
            "by": " and ".join(who),
            "whence": said,
            "at_call": self.session.requests + 1,
            "facts": [one.name for one in kept],
        }
        self._relay("facts_beside", arrived[-1][1], text)
        count = f"{len(kept)} fact" + ("s" if len(kept) > 1 else "")
        return (
            f"The model is shown its {count} beside {said}, and `needs` and `done` are refused "
            "until each is marked kept or changed against it."
        )

    def _facts_listed(self) -> list[facts.Fact]:
        """The facts listed beside a person's word and not yet marked, as they stand: one removed
        since with `fact` has nothing left to mark."""
        listed = (self.state.facts_beside or {}).get("facts") or []
        return [one for one in self._facts() if one.name in listed]

    def _facts_unmarked(self, tool: str) -> Judged | None:
        """`needs` or `done` refused while the facts beside a person's word aren't marked."""
        beside = self.state.facts_beside
        listed = self._facts_listed()
        if not beside or not listed:
            return None
        names = [one.name for one in listed]
        reply = facts.unmarked_refused(tool, names, str(beside["whence"]))
        return Judged(tool, "failed", reply, "facts_unmarked")

    def mark_facts(self, args: dict[str, Any]) -> Judged:
        """Each fact listed beside a person's word marked kept or changed against it, a changed
        one rewritten here, and `record/FACTS.md` written again with its old words and who
        changed it (mqucifer/print-shop#314). All or nothing: one mark wrong changes none."""
        beside = self.state.facts_beside
        listed = self._facts_listed()
        if not beside or not listed:
            self.state.facts_beside = None
            reply = (
                "Nothing to mark: your facts are listed beside a person's answers, note or pick "
                "when those come, and none is waiting. To change a fact, set it again with `fact`."
            )
            return Judged("mark_facts", "failed", reply, "nothing_listed")
        said, by = str(beside["whence"]), str(beside["by"])
        source = f"{said} from {by}"[: facts.SOURCE_CHARS]
        found, wrong = facts.marked(args.get("marks"), listed, source, self._references())
        if wrong:
            lines = "\n".join(f"- {w}" for w in wrong)
            reply = (
                f"Nothing was marked:\n{lines}\nMark every fact listed beside {said}, each kept "
                "or changed with a line on why, and send them all again."
            )
            return Judged("mark_facts", "failed", reply, "not_marked")
        n = self.session.requests
        old = {one.name: one for one in listed}
        changed = []
        for mark in found:
            if mark.args is None:
                continue
            shape: dict[str, Any] = {
                k: str(mark.args.get(k) or "").strip() for k in ("box", "way_in", "held_by")
            }
            if facts.fixed_of(mark.args.get("fixed")):
                shape["fixed"] = True
            if facts.loose_of(mark.args.get("loose")):
                shape["loose"] = True
            text = str(mark.args["text"]).strip()
            now: dict[str, Any] | None = None
            if not text and not any(shape.values()):
                del self.state.facts[mark.name]
            else:
                now = asdict(facts.Fact(mark.name, text, source, n, **shape))
                self.state.facts[mark.name] = now
            row = {
                "name": mark.name,
                "was": asdict(old[mark.name]),
                "now": now,
                "by": by,
                "against": said,
                "why": mark.why,
                "at_call": n,
            }
            self.state.facts_changed.append(row)
            changed.append(mark.name)
        self.state.facts_beside = None
        self.session._record(
            "facts_marked",
            against=said,
            by=by,
            at_call=n,
            marks={m.name: {"is": m.said, "why": m.why} for m in found},
        )
        self._facts_written()
        self.save()
        kept = len(found) - len(changed)
        reply = f"Marked against {said}: {kept} kept, {len(changed)} changed."
        if changed:
            named = ", ".join(f"`{name}`" for name in changed)
            reply += (
                f" {named} {'is' if len(changed) == 1 else 'are'} rewritten: every later message "
                f"and compaction's note gives the new words, and `{facts.RECORD}` keeps the old "
                "ones and who changed them."
            )
        detail = {"kept": kept, "changed": changed}
        return Judged("mark_facts", "ok", reply, detail=detail)

    def _facts_written(self) -> None:
        paths.write_inside(
            self.work, facts.RECORD, facts.record(self._facts(), self.state.facts_changed)
        )

    def _spoken(self) -> None:
        """A person's word has come, a pick, answers, a note, a send-back or a tweak: each
        check's same-verdict count starts again (mqucifer/print-shop#525). A resume with nothing
        new, after a crash or a limit, doesn't: restarted often, a run would never have to
        ask."""
        self.state.checks_from = self.session.requests

    def _go_on(self) -> None:
        """A new process's part of the run, under the code it's running on."""
        commit, dirty = repository_version()
        self.state.harness.append(f"{commit}{'+changes' if dirty else ''}")
        self.state.stop = None
        self.state.ending = None
        # A resume or a send-back is progress, for `thrashing`: only compactions after it count
        # (mqucifer/print-shop#417). A send-back of an approved part didn't, and was ended
        # before its first call by its whole history of compactions (mqucifer/print-shop#453).
        self.state.progress_at = self.session.requests
        self.session._record("resumed", commit=self.state.harness[-1])
        self.ledger.run_resumed(self.state.name)
        kept = self._facts()
        if kept:
            # Every resume gives the facts whole: on the pi5 design run, a resume added nothing,
            # and the call before it was replayed as it was (mqucifer/print-shop#78).
            self.session.say(facts.block(kept))

    def _relay(self, kind: str, who: str, text: str, message: str | None = None) -> None:
        """Something a person sent, to the model and into the ledger: it's the largest cause of
        change in a run. `text` is theirs, and `message` how it's put to the model."""
        said = message if message is not None else text
        if kind in SAID_KINDS:
            self.state.last_said = {
                "kind": kind,
                "from": who,
                "text": text,
                "at_call": self.session.requests + 1,
            }
        self.session._record(
            "relayed",
            relay=kind,
            **{"from": who},
            text=text,
            message=said,
            at_call=self.session.requests + 1,
            round=self.state.round,
        )
        self.session.say(said)

    def _note(self, note: str, who: str) -> None:
        self.state.notes.append(note)
        self.state.notes_from.append(who)
        message = _answer_with_facts(f"A note from {from_words(who)}:\n\n{note}", note)
        self._relay("note", who, note, message)

    def _reapprovals_found(self) -> list[by_approval.Change]:
        """Each given part named by its latest approval that's been approved again since it was
        taken (`by_approval.py`, mqucifer/print-shop#452). One that can't be taken refuses."""
        if not self.state.by_approval:
            return []
        try:
            return by_approval.reapproved(
                self.folder.parent, self.ledger, self.state.by_approval, self.session.requests
            )
        except by_approval.Unresolved as exc:
            raise Refused(str(exc)) from exc

    def _reapprovals_taken(self, changes: list[by_approval.Change], who: str) -> str:
        """Each part approved again, taken: its new file under `references/`, its new hash held
        from here on, the model told which part, both approvals and hashes and what changed, and
        the round read before kept for the next `done` to keep what doesn't touch it. What comes
        back is said to whoever resumed."""
        if not changes:
            return ""
        base = self._reread_base()
        for one in changes:
            target = self.work / one.file
            shutil.copyfile(one.source_path, target)
            self.state.reapprovals.append(
                {
                    **one.plain(),
                    "after_notes": len(self.state.notes),
                    "at_call": self.session.requests,
                    "by": who,
                }
            )
            self.state.by_approval[one.file] = one.now
            self.ledger.approved_part(self.state.name, one.file, one.now, one.was, one.what)
        if base is not None and self.state.reread is None:
            first = len(self.state.reapprovals) - len(changes)
            self.state.reread = {"base": base, "at_call": self.session.requests, "first": first}
        kept_from = (self.state.reread or {}).get("base")
        self.session._record(
            "reapproved", at_call=self.session.requests, base=kept_from,
            changes=[one.plain() for one in changes],
        )  # fmt: skip
        for one in changes:
            # Each part's own line, so a later re-approval adds to them (mqucifer/print-shop#527).
            self.state.reapproved_lines[one.file] = by_approval.told([one], None).split("\n")[1]
        self._relay("reapproved", who, by_approval.told(changes, kept_from))
        said = "; ".join(
            f"`{one.file}` is {by_approval.said_approval(one.now)} now, where it was "
            f"{by_approval.said_approval(one.was)} ({one.what}): sha256 {one.was['sha'][:12]} "
            f"to {one.now['sha'][:12]}"
            for one in changes
        )
        then = (
            f" The next `done` keeps round {kept_from}'s readings that don't touch it."
            if kept_from is not None
            else ""
        )
        return f"Approved again, and taken without a new request: {said}.{then}"

    def _reapproved_said(self) -> str:
        """The parts approved again since the last stop for approval, as the model was told, but
        any whose approval has since been withdrawn, which `_withdrawn_said` gives instead."""
        gone = by_approval.withdrawn(self.ledger, self.state.by_approval)
        lines = [line for file, line in self.state.reapproved_lines.items() if file not in gone]
        if not lines:
            return ""
        base = (self.state.reread or {}).get("base")
        told = by_approval.told([], base).split("\n")
        return "\n".join([told[0], *lines, *told[1:]])

    def _withdrawn_said(self) -> str:
        """Each given part whose approval stands withdrawn, as the model was told it."""
        gone = by_approval.withdrawn(self.ledger, self.state.by_approval)
        return "\n".join(by_approval.withdrawn_said(gone)) if gone else ""

    def _withdrawn_told(self, who: str) -> str:
        """Each given part whose approval was withdrawn since it was taken, said to the model and
        to whoever resumed: no `done` is met while the run is given it (mqucifer/print-shop#452)."""
        gone = by_approval.withdrawn(self.ledger, self.state.by_approval)
        if not gone:
            return ""
        self._relay("approval_withdrawn", who, "\n".join(by_approval.withdrawn_said(gone)))
        return f"{by_approval.WITHDRAWN_HEADING}: " + "; ".join(gone.values()) + "."

    def _reread_base(self) -> int | None:
        """The latest round an assembly was read at, whose readings the next `done` keeps where
        they don't touch a part approved again since."""
        found = self.ledger.rows(
            "SELECT round FROM assemblies WHERE run=? AND assembly_sha IS NOT NULL "
            "ORDER BY round DESC LIMIT 1",
            self.state.name,
        )
        return int(found[0]["round"]) if found else None

    def mark_assembly_run(self, who: str) -> None:
        """A person's word that this run puts given parts together and makes none, for a run
        started before it was said (mqucifer/print-shop#310): from here on its `done` takes its
        assembly file in `part`. Kept in its state and its events, never the model's to set."""
        if self.state.assembly_run:
            return
        self.state.assembly_run = True
        self.session._record("assembly_run", by=who, at_call=self.session.requests)
        self.save()

    def set_glass_lips(self, lips: dict[str, Any], who: str) -> None:
        """A person's lip rules for stained glass's own `capture`, from the request, at a resume
        (mqucifer/print-shop#400), as `standing.lips_from` reads them: one for every frame not
        named, and each named frame's. From here on each frame is read at its own, in place of
        any set before. Kept in its state and its events, never the model's to set."""
        self.state.glass_lips = {**lips, "by": who}
        self.session._record("glass_lips", by=who, at_call=self.session.requests, **lips)
        self.save()

    def set_effort(self, effort: str, who: str) -> None:
        """A person's reasoning effort for each call from here on, at a resume, in place of the
        alias's or any given before (mqucifer/print-shop#509). Kept in its state, its events and
        the ledger's `runs` row, never the model's to set. The same effort again changes
        nothing."""
        _effort_known(effort)
        if effort == self.state.effort:
            return
        self.state.effort = self.session.effort = effort
        self.session._record(
            "effort",
            alias=self.session.alias,
            effort=effort,
            said=EFFORT_GIVEN,
            by=who,
            at_call=self.session.requests,
        )
        self.ledger.run_effort(self.state.name, effort, EFFORT_GIVEN)
        self.save()

    def set_trim_reasoning(self, at: int, who: str) -> None:
        """A person's reasoning trim from here on, at a resume (mqucifer/print-shop#527): once
        past turns' reasoning passes `at` tokens, every turn but the last `trim_keep` loses it, in
        one step. 0 turns it off. Kept in its state, for every process of the run, and in its
        events. The same again changes nothing."""
        if at < 0:
            raise Refused("--trim-reasoning-at is a count of tokens: 0 turns it off")
        now = (self.state.trim_reasoning or {}).get("at", 0)
        if at == now:
            return
        keep = self.limits.trim_keep
        self.state.trim_reasoning = {"at": at, "keep": keep} if at else None
        self.limits = replace(self.limits, trim_reasoning_at=at)
        self.session.limits = self.limits
        self.session._record(
            "trim_reasoning", at=at, keep=keep, by=who, at_call=self.session.requests
        )
        self.save()

    def approve(self, by: str, note: str = "") -> Ending:
        """A person's yes. It ends the run: the refinement pass and the delivery come after this."""
        stop = self.state.stop
        if not stop or stop["kind"] != MET:
            raise Refused("this run isn't waiting for approval")
        _who_decides(by, "--by")
        # An assembly placing a part whose approval was withdrawn since isn't approved
        # (mqucifer/print-shop#452).
        gone = by_approval.withdrawn(self.ledger, self.state.by_approval)
        if gone:
            raise Refused("; ".join(gone.values()) + ". Send it back, or close it")
        decision = self.ledger.decided(self.state.name, int(stop["n"]), APPROVED, by, note.strip())
        self.state.stop = None
        said = {"approval": stop["n"], "by": by, "note": note.strip(), "decision": decision}
        if self.state.tweak is not None:
            # A tweak's stop: this approval takes the place of the one it started from
            # (mqucifer/print-shop#451).
            said.update(self._tweak_approved(int(stop["n"]), decision, by))
        return self._close(self.session._ended(Ending(APPROVED, said)))

    def close(self, by: str, note: str) -> Ending:
        """A person ends the run without approving it, so it still gets its after-action review: a
        run that didn't succeed has the most to teach (mqucifer/print-shop#32). It works on any
        run that isn't approved, closed or running: stopped, `blocked`, cut off by a limit, or
        waiting at a stop. That it isn't running is the caller's to hold, as `scripts/rounds.py`
        does with the session's lock. A close isn't an approval, and nothing goes on from it."""
        ending = (self.state.ending or {}).get("name")
        if ending == APPROVED:
            raise Refused("this run is approved: a close is for a run that ended without that")
        if ending == CLOSED:
            raise Refused(_closed(self.state.name))
        _who_decides(by, "--by")
        if not note.strip():
            raise Refused("a close needs its note: it's what the model's lessons start from")
        if self.state.tweak is not None:
            # A tweak is dropped, not the run: its approval stands (mqucifer/print-shop#451).
            (self.folder / "stop").unlink(missing_ok=True)
            return self._tweak_dropped(by, note.strip())
        stop = self.state.stop
        if stop:
            was: dict[str, Any] = {"name": stop["kind"], "said": {"n": stop["n"]}}
        elif self.state.ending:
            was = {"name": self.state.ending["name"], "said": self.state.ending.get("said") or {}}
        else:
            was = {"name": None, "said": {}}
        approval = int(stop["n"]) if stop and stop["kind"] == MET else None
        decision = self.ledger.decided(self.state.name, approval, CLOSED, by, note.strip())
        self.state.stop = None
        self.state.draft = None
        # A `stop` file that ended it has done its work, and would stop the review before its call.
        (self.folder / "stop").unlink(missing_ok=True)
        said = {"by": by, "note": note.strip(), "decision": decision, "was": was}
        if approval is not None:
            said["approval"] = approval
        return self._close(self.session._ended(Ending(CLOSED, said)))

    # The after-action review, after a person's approval or close

    def after_action_review(self) -> Ending:
        """One more turn on this session, after a person's approval or close: the model writes
        its run's lessons and scores those it was given (`after_action.py`). The run stays as the
        person left it whatever happens here. How it ended is a row of `after_actions`, and so is
        a review that couldn't begin."""
        decision, approval = self._reviewable()
        n, first = self._after_action_begun(decision, approval)
        decided = self.ledger.rows("SELECT * FROM decisions WHERE id=?", decision)
        closed = (self.state.ending or {}).get("name") == CLOSED
        # What this review says to the model, for a new conversation if this one won't fit.
        opening: list[str] = []
        if first and decided:
            by, note = str(decided[0]["by"]), str(decided[0]["note"] or "")
            if closed:
                was = (self.state.ending or {}).get("said", {}).get("was") or {}
                said = (
                    f"{picked_by_words(by)} closed this run without approving it. "
                    f"{after_action.how_it_ended(was)} Their note:\n\n{note}"
                )
                self._relay(CLOSED, by, note, said)
            else:
                said = f"{picked_by_words(by)} approved the part."
                if note:
                    said += f" Their note:\n\n{note}"
                self._relay(APPROVED, by, note, said)
            opening.append(said)
        self.tools.only(after_action.TOOLS, after_action.spec())
        asked = after_action.ask(
            self.ledger, self.state.name, self.session.requests, closed=closed
        )
        self.session.say(asked)
        opening.append(asked)
        self._review_opening = opening
        limits = self.session.limits
        # Its own cap on calls, and none on time: a run cut off by `model_time` is reviewed too.
        self.session.limits = replace(
            limits,
            calls=self.session.calls + self.limits.after_action_calls,
            model_seconds=float("inf"),
        )
        try:
            ending = self.session.go()
            # Near its limit, as `suncatcher-2`'s was after many compactions, the review goes on
            # in a new conversation from the record, as a run does: the index is from the
            # ledger, so it has the whole run (mqucifer/print-shop#40).
            while ending.name == "context_full" and self.state.restarts < self.limits.restarts:
                self.state.restarts += 1
                self._from_the_record(opening)
                ending = self.session.go()
        except KeyboardInterrupt:
            ending = self.session._ended(Ending("stopped", {"by": "signal"}))
        except Gone as gone:
            ending = self.session._ended(Ending("container_failed", {"error": str(gone)[:400]}))
        except Exception as exc:  # noqa: BLE001 - it ends named, and the decision stands
            fault = self.folder / f"after-action-fault-{n}.txt"
            fault.write_text(traceback.format_exc(), encoding="utf-8")
            fell = {"error": type(exc).__name__, "trace": fault.name}
            ending = self.session._ended(Ending("harness_fault", fell))
        finally:
            self.session.limits = limits
            self._review_opening = None
        self._after_action_ended(n, ending)
        return ending

    def after_action_not_begun(self, why: str) -> Ending:
        """A review that couldn't begin, such as with no key: said, and the decision stands."""
        decision, approval = self._reviewable()
        n, _ = self._after_action_begun(decision, approval)
        ending = Ending("not_begun", {"why": why[:400]})
        self._after_action_ended(n, ending)
        return ending

    def _reviewable(self) -> tuple[int, int | None]:
        """The decision the review follows, by its id in `decisions`, and its approval if it has
        one. An approval from before a decision's id was kept is found by its approval."""
        ending = self.state.ending or {}
        if ending.get("name") not in DECIDED:
            raise Refused("the after-action review comes after a person's approval or close")
        said = ending.get("said") or {}
        approval = int(said["approval"]) if said.get("approval") is not None else None
        decision = said.get("decision")
        if decision is None:
            found = self.ledger.rows(
                "SELECT id FROM decisions WHERE run=? AND approval IS ? AND decision=? "
                "ORDER BY id DESC LIMIT 1",
                self.state.name,
                approval,
                ending["name"],
            )
            if not found:
                raise Refused(f"the ledger has no decision for this run's {ending['name']} ending")
            decision = found[0]["id"]
        if self.ledger.rows(
            "SELECT 1 FROM after_actions WHERE run=? AND decision=? AND ended=?",
            self.state.name,
            int(decision),
            after_action.REVIEWED,
        ):
            raise Refused(
                f"this run was {ending['name']}, and its after-action review is in: "
                f"scripts/rounds.py lessons {self.state.name}"
            )
        return int(decision), approval

    def _after_action_begun(self, decision: int, approval: int | None) -> tuple[int, bool]:
        """Its row, and whether the decision has yet to reach the model: a try that didn't begin,
        with no key, never told it."""
        tried = self.ledger.rows(
            "SELECT n, decision, ended FROM after_actions WHERE run=? ORDER BY n", self.state.name
        )
        n = len(tried) + 1
        commit, dirty = repository_version()
        self.state.harness.append(f"{commit}{'+changes' if dirty else ''}")
        self.ledger.add(
            "after_actions",
            run=self.state.name,
            n=n,
            approval=approval,
            decision=decision,
            begun_at=now(),
            first_call=self.session.requests + 1,
            harness_commit=self.state.harness[-1],
        )
        self.session._record(
            "after_action",
            n=n,
            approval=approval,
            decision=decision,
            commit=self.state.harness[-1],
        )
        self.save()
        told = [t for t in tried if t["decision"] == decision and t["ended"] != "not_begun"]
        return n, not told

    def _after_action_ended(self, n: int, ending: Ending) -> None:
        self.ledger.change(
            "UPDATE after_actions SET ended=?, ended_said=?, ended_at=?, last_call=? "
            "WHERE run=? AND n=?",
            ending.name,
            json.dumps(ending.said, sort_keys=True),
            now(),
            self.session.requests,
            self.state.name,
            n,
        )
        # Its calls count, and the run's ending stays the person's decision.
        self.ledger.change(
            "UPDATE runs SET calls=?, usage=?, outcomes=? WHERE run=?",
            self.session.calls,
            json.dumps(dict(self.session.usage), sort_keys=True),
            json.dumps(dict(self.session.outcomes), sort_keys=True),
            self.state.name,
        )
        self.save()

    def after_action(self, args: dict[str, Any]) -> Judged:
        """The tool: refused before a person's approval or close, and held to the ledger after."""
        if (self.state.ending or {}).get("name") not in DECIDED:
            reply = "The after-action review comes after a person approves or closes the run."
            return Judged(after_action.NAME, "failed", reply, "not_decided")
        return after_action.take(self.ledger, self.state.name, args, self.session.requests)

    def send_back(
        self, by: str, note: str, reopen_needs: bool = False, fresh: bool = False
    ) -> list[str]:
        """A person's no, with what's wrong, at the stop or by hand after approving it. It goes on
        as a new round. A pick on files that then change is asked again, as ever. With
        `reopen_needs`, the needs may be settled again: on `cup-1` a send-back couldn't add the
        check it found missing, and the model was refused when it tried. With `fresh`, the
        conversation starts again from the record, the note its first message after the start,
        as the end checks' send-back does (mqucifer/print-shop#150): opt-in, until reruns show
        whether it helps."""
        stop = self.state.stop
        ending = (self.state.ending or {}).get("name")
        if ending == CLOSED:
            raise Refused(_closed(self.state.name))
        if not (stop and stop["kind"] == MET) and ending != APPROVED:
            raise Refused("this run isn't waiting for approval, and isn't approved")
        _who_decides(by, "--by")
        if not note.strip():
            raise Refused("a send-back needs its note: it's what the model goes on from")
        reapproved = self._reapprovals_found()
        n = int(stop["n"]) if stop else self.state.approvals
        sent = self.ledger.decided(self.state.name, n, "sent_back", by, note.strip())
        if ending == APPROVED:
            self._withdraw(n, by, note.strip(), sent)
        self._go_on()
        self._spoken()
        if fresh:
            # Before the note is kept, so the new conversation has it once: as the message
            # after its start.
            self._from_the_record(why=FRESH_SEND_BACK)
        changed = self._toolset_changed()
        taken = self._reapprovals_taken(reapproved, by)
        gone = self._withdrawn_told(by)
        self.state.notes.append(note.strip())
        self.state.notes_from.append(by)
        message = _answer_with_facts(
            f"{picked_by_words(by)} looked at the final part and sent it back, with this note:\n\n"
            f"{note.strip()}",
            note.strip(),
        )
        self._relay("send_back", by, note.strip(), message)
        told = [changed, taken, gone, *([self._reopen(by, True)] if reopen_needs else [])]
        told.append(self._set_beside())
        told.append(self._facts_beside([("send_back", by)]))
        self._start_round()
        self.save()
        return [t for t in told if t]

    def tweak(self, by: str, change: str, given: list[str]) -> list[str]:
        """A short round that changes an approved part inside named regions only, from the run's
        approved files and its build script, never from scratch (`tweaks.py`,
        mqucifer/print-shop#451). The approval stands until the tweak's own is given, which then
        supersedes it; it's never withdrawn by a tweak."""
        ending = self.state.ending or {}
        if self.state.tweak is not None:
            raise Refused(f"a tweak is open already: {self.state.tweak['change'][:200]}")
        if ending.get("name") != APPROVED:
            was = ending.get("name") or "not ended"
            raise Refused(f"a tweak is of an approved part: this run is {was}")
        _who_decides(by, "--by")
        if not change.strip():
            raise Refused("a tweak needs its change: what changes, in words and figures")
        said = ending.get("said") or {}
        approval = int(said.get("approval") or self.state.approvals)
        found = self.ledger.rows(
            "SELECT round, part_rows, part_hashes FROM approvals WHERE run=? AND n=?",
            self.state.name,
            approval,
        )
        if not found:
            raise Refused(f"approval {approval} isn't in the ledger, so its files aren't known")
        round_n = int(found[0]["round"])
        hashes: dict[str, str] = json.loads(found[0]["part_hashes"])
        part = list(hashes)
        try:
            regions = tweaks.regions_read(given, part)
        except ValueError as exc:
            raise Refused(str(exc)) from exc
        approved = self.folder / "rounds" / f"{round_n:03}"
        judged = approved / "judged"
        for name, sha in hashes.items():
            kept = paths.inside(judged, name) if judged.is_dir() else None
            if kept is None or not kept.is_file():
                raise Refused(f"`{name}` as approved isn't kept in {judged}")
            if paths.content_hash(name, kept.read_bytes()) != sha:
                raise Refused(f"`{name}` in {judged} isn't what approval {approval} holds")
        judgement = json.loads((approved / "judgement.json").read_text(encoding="utf-8"))
        script = str(judgement["script"])
        if not (self.work / script).is_file():
            raise Refused(f"the approved script `{script}` isn't in {self.work}")
        now_files = paths.snapshot(self.work)
        moved = sorted(
            name
            for name in set(now_files) | set(self.state.last_files)
            if now_files.get(name) != self.state.last_files.get(name)
        )
        if moved:
            named = ", ".join(f"`{name}`" for name in moved[:8])
            raise Refused(f"the work folder isn't as approved: {named} changed since")
        followed = approved / "followed.json"
        commands = json.loads(followed.read_text(encoding="utf-8")) if followed.is_file() else {}
        readings: dict[str, dict[str, Any]] = {}
        for one in judgement.get("readings") or []:
            record = approved / "readings" / f"{one['need']}.json"
            readings[str(one["need"])] = {
                **one,
                "record": json.loads(record.read_text(encoding="utf-8"))
                if record.is_file()
                else {},
            }
        n = len(self.state.tweaks) + 1
        folder = self.folder / "tweaks" / str(n)
        if folder.exists():
            raise Refused(f"{folder} exists: a tweak's folder is made once")
        # A region over its share of the part is the Sponsor's alone to ask for: a box round the
        # whole part would hold nothing outside it.
        measured = tweaks.shares(self.box, judged, part, regions, folder / "shares")
        # A region that meets nothing of the part holds nothing to change, whoever asks.
        astray = measured.outside(regions, part)
        if astray:
            shutil.rmtree(folder, ignore_errors=True)
            raise Refused("; ".join(astray))
        shares, unread = measured.shares, measured.unread
        limit = self.limits.tweak_region_share
        large = []
        for one in regions:
            share = shares[one.name]
            if share is None:
                large.append(f"`{one.name}`'s share of the part couldn't be read: {unread}")
            elif share > limit:
                large.append(f"`{one.name}` is {share:.1%} of the part's volume")
        if large and by != SPONSOR:
            shutil.rmtree(folder, ignore_errors=True)
            raise Refused(
                f"{'; '.join(large)}, where a region holds at most {limit:.0%} of it unless the "
                f"Sponsor asks for it: --by {SPONSOR}"
            )
        for name in hashes:
            target = folder / "before" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(judged / name, target)
        # The work folder as approved, put back if the tweak is dropped.
        paths.copy_plain(self.work, folder / "work")
        (folder / "change.md").write_text(change.strip() + "\n", encoding="utf-8")
        decision = said.get("decision")
        self.state.tweak = {
            "n": n,
            "by": by,
            "by_words": from_words(by),
            "change": change.strip(),
            "regions": [one.plain() for one in regions],
            "shares": shares,
            "approval": approval,
            "decision": decision,
            "round": round_n,
            "approved_ending": ending,
            "approved_files": dict(self.state.last_files),
            "before": hashes,
            "kept": f"tweaks/{n}/before",
            "script": script,
            "rows": json.loads(found[0]["part_rows"]),
            "readings": readings,
            "commands": commands,
            "at_call": self.session.requests,
        }
        (folder / "tweak.json").write_text(
            json.dumps({k: v for k, v in self.state.tweak.items() if k != "readings"}, indent=1),
            encoding="utf-8",
        )
        self.ledger.tweak_started(
            self.state.name,
            n,
            by=by,
            at_call=self.session.requests,
            change=change.strip(),
            regions=[one.plain() for one in regions],
            approval=approval,
            decision=decision,
            before=hashes,
            script=script,
        )
        self._go_on()
        self._spoken()
        self.session._record(
            "tweak", n=n, by=by, approval=approval, regions=[one.plain() for one in regions]
        )
        changed = self._toolset_changed()
        self.state.notes.append(change.strip())
        self.state.notes_from.append(by)
        message = tweaks.relayed(
            picked_by_words(by), approval, change.strip(), regions, script
        )
        self._relay("tweak", by, change.strip(), message)
        self._start_round()
        self.save()
        told = [
            changed,
            f"Tweak {n} of approval {approval}: only {', '.join(r.said() for r in regions)} may "
            "change. The approval stands until the tweak's own is given.",
        ]
        return [t for t in told if t]

    def _tweak_approved(self, approval: int, decision: int, by: str) -> dict[str, Any]:
        """The tweak's stop approved: the approval it started from is superseded, and stands as
        history, never withdrawn (mqucifer/print-shop#451)."""
        tweak = self.state.tweak
        assert tweak is not None
        found = self.ledger.rows(
            "SELECT part_hashes FROM approvals WHERE run=? AND n=?", self.state.name, approval
        )
        hashes = json.loads(found[0]["part_hashes"]) if found else {}
        at = now()
        old = tweak.get("decision")
        if old is not None:
            self.ledger.superseded(int(old), decision, int(tweak["n"]), at)
        one = {
            "approval": tweak["approval"],
            "decision": old,
            "by": approval,
            "by_decision": decision,
            "tweak": tweak["n"],
            "at": at,
        }
        self.state.superseded.append(one)
        self.session._record("approval_superseded", **one)
        self.ledger.tweak_ended(
            self.state.name,
            int(tweak["n"]),
            APPROVED,
            by,
            approval=approval,
            decision=decision,
            hashes=hashes,
        )
        self.state.tweaks.append(
            {"n": tweak["n"], "ended": APPROVED, "approval": approval, "decision": decision}
        )
        self.state.tweak = None
        return {"tweak": one["tweak"], "supersedes": old}

    def _tweak_dropped(self, by: str, why: str) -> Ending:
        """A close while a tweak is open drops the tweak: the work folder is put back as approved,
        the tweaked one kept beside it, and the run is approved as it was, its approval standing.
        Nothing of the part changes, and nothing is withdrawn."""
        tweak = self.state.tweak
        assert tweak is not None
        folder = self.folder / "tweaks" / str(tweak["n"])
        if self.work.exists():
            shutil.move(self.work, folder / "work-dropped")
        shutil.copytree(folder / "work", self.work, symlinks=True)
        self.ledger.tweak_ended(self.state.name, int(tweak["n"]), "dropped", by, why)
        self.state.tweaks.append(
            {"n": tweak["n"], "ended": "dropped", "by": by, "why": why, "at": now()}
        )
        self.session._record("tweak_dropped", n=tweak["n"], by=by, why=why)
        was = tweak["approved_ending"]
        # As approved again, so a later tweak starts from it.
        self.state.last_files = dict(tweak["approved_files"])
        self.state.tweak = None
        self.state.stop = None
        said = {**(was.get("said") or {}), "tweak_dropped": tweak["n"]}
        return self._close(Ending(str(was["name"]), said))

    def _withdraw(self, approval: int, by: str, why: str, sent_back: int) -> None:
        """A send-back after approval withdraws that approval: it doesn't stand as a success
        once new findings contradict it (mqucifer/print-shop#150). The approval's own decision
        row says who withdrew it, why and when, and the state keeps the same for the run's
        summary and for `read-back`."""
        said = (self.state.ending or {}).get("said") or {}
        decision = said.get("decision")
        if decision is None:
            found = self.ledger.rows(
                "SELECT id FROM decisions WHERE run=? AND approval IS ? AND decision=? "
                "ORDER BY id DESC LIMIT 1",
                self.state.name,
                approval,
                APPROVED,
            )
            decision = found[0]["id"] if found else None
        at = now()
        one = {
            "approval": approval,
            "decision": decision,
            "by": by,
            "why": why,
            "at": at,
            "sent_back": sent_back,
        }
        if decision is not None:
            self.ledger.withdrawn(int(decision), by, why, sent_back, at)
        self.state.withdrawn.append(one)
        self.session._record("approval_withdrawn", **one)

    def _take_answers(self, n: int, who: str) -> None:
        """The answers to the model's questions, said as whoever gave them: on `eval-choice-1` a
        stand-in's reached the model as the Sponsor's, and its set-aside reasons then said "the
        Sponsor confirmed" (mqucifer/print-shop#53). So they say who, as a pick does."""
        path = self.folder / "questions" / f"{n}.answers.md"
        if not path.is_file() or not path.read_text(encoding="utf-8").strip():
            raise Refused(f"the answers aren't written yet: {path}")
        if not _decides(who):
            raise Refused(
                f'the answers say who gave them: --from "{SPONSOR}" only if they did, or --from '
                f'"{STAND_IN} <who>" for anyone standing in. Not {who!r}'
            )
        answers = path.read_text(encoding="utf-8").strip()
        if who == SPONSOR:
            said = f"The Sponsor's answers:\n\n{answers}"
        else:
            said = f"Answers from {from_words(who)}:\n\n{answers}"
        self.state.said.append(said)
        self.ledger.answered(self.state.name, n, answers, who)
        self._relay("answers", who, answers, said)

    def _take_pick(self, n: int, reopening: bool = False) -> dict[str, str]:
        folder = self.folder / "asks" / str(n)
        path = folder / "pick.json"
        if not path.is_file():
            raise Refused(
                f'the pick isn\'t written yet: {path}, {{"pick": ..., "reason": ..., "by": ...}}'
            )
        asked = json.loads((folder / "asked.json").read_text(encoding="utf-8"))
        try:
            found = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise Refused(f"{path} isn't JSON: {exc}") from exc
        pick, reason = str(found.get("pick") or ""), str(found.get("reason") or "").strip()
        by = str(found.get("by") or "").strip()
        given = found.get("fix_first")
        try:
            named, suggested = faults.read(given, n, by, self.toolset)
        except ValueError as exc:
            raise Refused(f"{path}: {exc}") from exc
        # The ledger keeps it as written: words, or the list, suggestions and all.
        fix_first = (
            (given.strip() or None)
            if isinstance(given, str)
            else json.dumps(given)
            if given
            else None
        )
        unknown = set(found) - {"pick", "reason", "by", "fix_first", "rulings"}
        if unknown:
            raise Refused(
                f"{path}: a pick holds pick, reason, by, fix_first and rulings: not {unknown}"
            )
        rulings = _rulings_read(found.get("rulings"), asked, path)
        names = [v["name"] for v in asked["variants"] or asked.get("options") or []] or ["yes"]
        if pick not in [*names, "none"]:
            raise Refused(f"{path}: the pick is one of {', '.join(names)}, or none: not {pick!r}")
        if not reason:
            raise Refused(f"{path}: a pick needs its reason, which is what the ledger learns from")
        _who_decides(by, path)
        self.ledger.picked(self.state.name, n, pick, reason, by, fix_first)
        # Every eye need the ask named: one stop answers them all (mqucifer/print-shop#59).
        eyes = asked.get("needs") or ([asked["need"]] if asked.get("need") else [])
        for need in eyes:
            # A "none" takes back any pick before it: the person has just said it isn't this.
            self.state.picks.pop(need, None)
        if pick != "none" and eyes:
            seen = asked.get("seen") or records.seen_by_kept_files(folder)
            files = (seen.get("variants") or {}).get(pick) or {}
            for need in eyes:
                self.state.picks[need] = {
                    "pick": pick,
                    "reason": reason,
                    "ask": n,
                    "by": by,
                    "files": files,
                }
        who = picked_by_words(by)
        if pick == "none":
            said = f"{who} didn't pick any of them. Their reason: {reason}"
        elif not asked["variants"] and not asked.get("options"):
            said = f"{who} said yes to it. Their reason: {reason}"
        else:
            said = f"{who} picked {pick}. Their reason: {reason}"
        said += self._stop_picked(asked.get("stop"), n, pick, by, reopening)
        said += self._overlap_picked(asked.get("overlap"), n, pick, by, reason)
        said += self._end_picked(asked.get("end_checks"), n, pick, by, reason)
        self.state.said.append(f'On your question "{asked["question"]}": {said}')
        self._relay("pick", by, f"{pick}: {reason}", said)
        if rulings:
            self._ruled(rulings, n, by)
        # A fix-first is the faults that stand from this pick on: it takes the place of any
        # before it, and an empty list drops them (mqucifer/print-shop#175).
        dropped: list[faults.Fault] = []
        if named or isinstance(given, list):
            before = self._faults()
            dropped = [one for one in before if one.stands]
            self.state.faults = faults.dump([one for one in before if not one.stands] + named)
        gone = faults.dropped_said(dropped, from_words(by)) if dropped else ""
        if dropped:
            self.session._record(
                "faults_dropped", ask=n, by=by, faults=[one.id for one in dropped], text=gone
            )
        kept = faults.said(named) if isinstance(given, list) else (fix_first or "")
        if named:
            # Apart from the pick, which is about the look: the Sponsor was asked to answer
            # `none` for a build fault on `cup-1`, which mixed two answers. The faults are kept
            # as what the person said. A suggestion is said here, once, and kept nowhere: on
            # `eval-organic-3` each was read as an order, down to its verb.
            first = faults.relay(who, named, suggested)
            if gone:
                first += f"\n\n{gone}"
            self.state.said.append(
                f"Apart from the look, {who[0].lower()}{who[1:]} says to fix this first:\n\n{kept}"
            )
            self._relay("fix_first", by, kept, first)
        elif gone:
            self._relay("fix_first", by, gone)
        told = [faults.told(named)] if named and isinstance(given, list) else []
        told += [gone] if gone else []
        return {"pick": pick, "by": by, "fix_first": kept, "told": " ".join(told)}

    def _ruled(self, rulings: list[tuple[list[str], str]], ask: int, by: str) -> None:
        """A pick's rulings on held checks, kept and said to the model: each check stays held and
        shown, marked with the ruling, and needs nothing more from it (mqucifer/print-shop#410).
        A later ruling on the same check, at the same figures, takes the place of one before."""
        who = picked_by_words(by)
        kept: list[dict[str, Any]] = []
        for argv, words in rulings:
            check = nudge.check_of(argv)
            self.state.rulings = [
                r
                for r in self.state.rulings
                if not (
                    nudge.check_of(list(r["argv"])) == check
                    and holding._settings(list(r["argv"])) == holding._settings(argv)
                )
            ]
            ruling = {
                "argv": argv,
                "by": from_words(by),
                "words": words,
                "ask": ask,
                "at_call": self.session.requests + 1,
            }
            self.state.rulings.append(ruling)
            kept.append(ruling)
        lines = [f"{who} ruled on held checks the question showed:"]
        lines += [f"- `{shlex.join(r['argv'])}`: {r['words']}" for r in kept]
        lines.append(
            "Each stays held and shown at every stop, marked with that ruling, so the person "
            "there sees it: it needs nothing more from you, not a fix, a `set_aside` or a clear, "
            "and it doesn't hold back a stop. A ruling changes no check and no need: the check "
            "is still read as it is, and what's asked changes only as a person changes it."
        )
        text = "\n".join(f"{shlex.join(r['argv'])}: {r['words']}" for r in kept)
        self.state.said.append("\n".join(lines))
        self._relay("rulings", by, text, "\n".join(lines))

    def _overlap_picked(
        self, overlap: dict[str, Any] | None, ask: int, pick: str, by: str, reason: str
    ) -> str:
        """The overlap with a given part an ask showed, accepted by any pick but `none`
        (mqucifer/print-shop#79): its need may then expect it."""
        if not overlap:
            return ""
        accepted = pick != "none"
        if accepted:
            self.state.overlaps.append(
                {
                    "need": overlap["need"],
                    "command": overlap["command"],
                    "ask": ask,
                    "by": by,
                    "reason": reason,
                    "why": overlap.get("why") or "",
                }
            )
        self.session._record(
            "overlap_picked",
            ask=ask,
            need=overlap["need"],
            command=overlap["command"],
            accepted=accepted,
            by=by,
        )
        return stuck.overlap_picked(overlap, picked_by_words(by), accepted)

    def _stop_picked(
        self, stop: str | None, ask: int, pick: str, by: str, reopening: bool = False
    ) -> str:
        """A pick passes the stop its ask showed. `none` leaves it open: what was shown wasn't
        right, so it's shown again before anything's handed over. A `none` at the plan reopens
        the needs, as the plan shows them (mqucifer/print-shop#45): on `eval-tip-1` the reason
        named a need's check, and the model was refused when it moved it. With `reopening`, the
        person reopened them by hand too, which says so itself."""
        form = self._form()
        line = form.stop(stop) if form is not None and stop else None
        if line is None:
            return ""
        if pick == "none":
            said = (
                f"\n\nThe stop `{line.id}`, {line.text}, is still open: show it again with `ask` "
                "when it's ready. `done` waits for it."
            )
            if line.id == forms.PLAN and not self.state.needs_open and not reopening:
                self.state.needs_open = True
                self.session._record("needs_reopened", by=by, at_ask=ask, why="plan_none")
                self._left_unsent("the `none` at the plan")
                fixed = [f"`{n.id}`" for n in self._needs() if n.fixed]
                said += (
                    " The plan shows the needs, so they're open again: if the reason is about one, "
                    "send `needs` with the whole list, changed. If none should change, there's "
                    "nothing to send."
                )
                if fixed:
                    said += (
                        f" The fixed needs, {', '.join(fixed)}, stay as they are: a "
                        "non-negotiable's need changes only by the Sponsor, with a note."
                    )
            return said
        self.state.stops[line.id] = {
            "ask": ask,
            "pick": pick,
            "by": by,
            "at_call": self.session.requests,
        }
        after = self._open_stop()
        then = f" The next is `{after.id}`, {after.text}." if after is not None else ""
        return f"\n\nThe stop `{line.id}`, {line.text}, is passed.{then}"

    def drive(self) -> Ending:
        """Calls until a stop or an ending, every failure a named one."""
        try:
            ending = self._disk_floor()
            if ending is None:
                ending = self.session.go()
                while True:
                    full = ending.name == CONTEXT_FULL
                    if full and self.state.restarts < self.limits.restarts:
                        self.state.restarts += 1
                        self._from_the_record()
                    elif ending.name == SENT_BACK:
                        # The end checks sent the part back: a new conversation from the
                        # record, on purpose, with their readings as its first message after
                        # the start (mqucifer/print-shop#150).
                        self._from_the_record(why=END_CHECKS)
                    else:
                        break
                    ending = self.session.go()
        except KeyboardInterrupt:
            ending = self.session._ended(Ending("stopped", {"by": "signal"}))
        except Gone as gone:
            ending = self.session._ended(Ending("container_failed", {"error": str(gone)[:400]}))
        except Exception as exc:  # noqa: BLE001 - whatever it is, it ends named, with its trace kept
            (self.folder / "harness-fault.txt").write_text(traceback.format_exc(), encoding="utf-8")
            said = {"error": type(exc).__name__, "trace": "harness-fault.txt"}
            ending = self.session._ended(Ending("harness_fault", said))
        return self._close(ending)

    def _close(self, ending: Ending) -> Ending:
        if ending.name not in WAITING:
            self.state.ending = asdict(ending)
        elif ending.name != "ask":
            # Another stop went out instead, so an ask drawn before it is no longer waiting to
            # go: kept, it would end a later stretch `ask_unsent` (mqucifer/print-shop#410).
            self.state.draft = None
            self.state.unsent = None
        self.save()
        # `met` is what the run rests in until a person decides, so the ledger says so.
        resting = ending.name not in WAITING or ending.name == MET
        self.ledger.run_ended(
            self.state.name,
            ending.name if resting else None,
            ending.said,
            calls=self.session.calls,
            usage=dict(self.session.usage),
            outcomes=dict(self.session.outcomes),
        )
        return ending

    def _disk_floor(self) -> Ending | None:
        """Docker's disk is shared, and it filled on 2026-11-01."""
        ending = self._disk_floor_ending()
        return self.session._ended(ending) if ending is not None else None

    def _from_the_record(self, after: list[str] | None = None, why: str = CONTEXT_FULL) -> None:
        """A new conversation, from the record: for one that wouldn't fit even compacted, and on
        purpose where the end checks sent the part back or a person's send-back asked for it
        (`why`, mqucifer/print-shop#150). It keeps the request, the answers, the needs, the
        facts, each check's latest tries and the files, and loses the earlier calls' reasoning.
        Then the end checks' note, while it stands, and `after`, what was said to it since, as
        the after-action review's decision and ask."""
        before = self.session.requests + 1
        self.state.restart_kinds.append({"why": why, "before_call": before})
        self.session._record("restart", why=why, before_call=before)
        self.session.begin(
            {"role": "system", "content": prompt.SYSTEM},
            {"role": "user", "content": self._record_text(why)},
        )
        self._started_again()
        sent = self.state.end_sent
        if sent and why == END_CHECKS:
            # The harness's own note, signed so: kept as what it relayed, and never as what a
            # person last said.
            self._relay(END_CHECKS, end_checks.BY, str(sent["note"]))
        elif sent:
            self.session.say(str(sent["note"]))
        standing = faults.standing_said(self._faults())
        if standing:
            self.session.say(standing)
        if self.state.tweak:
            self.session.say(tweaks.standing(self.state.tweak))
        listed = self._facts_listed()
        if listed:
            # The facts still to be marked against a person's word, listed beside it again.
            said = str((self.state.facts_beside or {}).get("whence"))
            self.session.say(facts.beside(listed, said))
        for said in after or []:
            self.session.say(said)
        self.save()

    def compacted_opening(self) -> list[dict[str, Any]]:
        """What a compaction's conversation starts with (mqucifer/print-shop#527): the record, as
        a restart's first message gives it, and the main script whole. The newest turns follow,
        and then the compaction's note (`compaction_note`), which says the rest: so the record
        here leaves out what the note gives whole, the facts, a drafted stop, `done`'s last
        refusal, the end checks' note, the faults that stand and an open tweak, each said once.
        The facts listed beside a person's word come again, as in a restart, and so does what
        the after-action review was told, while it runs."""
        said = [self._record_text(COMPACTION)]
        self._started_again()
        listed = self._facts_listed()
        if listed:
            said.append(facts.beside(listed, str((self.state.facts_beside or {}).get("whence"))))
        said += self._review_opening or []
        main = self._main_copy()
        if main:
            said.append(main)
        return [
            {"role": "system", "content": prompt.SYSTEM},
            *({"role": "user", "content": one} for one in said),
        ]

    def _record_text(self, why: str) -> str:
        """The first message of a conversation from the record: the start, the answers and
        notes, the needs, the facts, the stage and stops, any drafted stop and `done`'s last
        refusal, and each check's latest tries. A compaction's leaves out the facts, the drafted
        stop and the refusal, which its note gives."""
        state = f"This is round {self.state.round}." if self.state.round else "This is intake."
        state = f"{state} {self._stops_said()}".strip()
        if why != COMPACTION:
            for pending in (self.drafted_said(), self.done_refused_said()):
                if pending:
                    state = f"{state}\n\n{pending}"
        needs_json = json.dumps([n.plain() for n in self._needs()], indent=1)
        # A run from before this kept no sender, and those notes come first.
        older = [NOTE_FROM] * (len(self.state.notes) - len(self.state.notes_from))
        relayed = [
            f"A note from {from_words(who)}:\n\n{note}"
            for note, who in zip(self.state.notes, [*older, *self.state.notes_from], strict=True)
        ]
        tries = self._bench_tries()
        # With no try yet, there's nothing to give, and the message says where they'll be.
        given = any(one.exit != nudge.USAGE for one in tries)
        checks = nudge.record(tries, self._wanted(), last=AGAIN_TRIES) if given else ""
        return prompt.again(
            self._start_text(),
            [*self.state.said, *relayed],
            needs_json,
            state,
            checks,
            facts.block(self._facts()) if why != COMPACTION else "",
            why,
        )

    def _started_again(self) -> None:
        """A conversation's new start is built with the run's toolset, its required skills given
        whole."""
        if not self.toolset.legacy:
            self.state.start_toolset = _toolset_key(self.toolset)
            self.tools.in_start = frozenset(self.toolset.required)
        self._skills_given()

    def _main_script(self) -> str | None:
        """The run's main script: the one its last `done` named, where it's a file, or else the
        `.py` file written and edited most often, the latest of any tied. A `done` refused for a
        file that isn't there kept its name, and it isn't the main script for that. Each is one
        path however it was written (`session.plain_path`). None while there's none."""
        named = (self.state.done_args or {}).get("script")
        if isinstance(named, str) and named.strip():
            path = plain_path(named)
            try:
                if (self.work / path).is_file():
                    return path
            except OSError:
                pass
        changes = self.session.changes
        scripts = [path for path in changes if path.endswith(".py")]
        if not scripts:
            return None
        return max(scripts, key=lambda path: (changes[path], self.session.changed_at[path]))

    def _main_copy(self) -> str:
        """The main script whole, as it stands now and numbered as `read` gives it, so the model
        needn't read it again after each compaction (mqucifer/print-shop#527): the model has it
        whole from here, as after a `read`. Empty when there's none, it isn't text, or it's over
        `MAIN_COPY_CHARS`."""
        path = self._main_script()
        text = self.tools.given(path, MAIN_COPY_CHARS) if path else None
        if text is None or path is None:
            return ""
        lines = text.splitlines()
        shown = "\n".join(numbered(lines, 0, len(lines)))
        return MAIN_COPY.format(path=path, lines=len(lines), shown=shown)

    def _start_text(self) -> str:
        given = sorted(
            (p.name, p.stat().st_size)
            for p in (self.work / "references").iterdir()
            if p.is_file() and not p.is_symlink()
        )
        request = (self.folder / "request.md").read_text(encoding="utf-8")
        kept = self.folder / "lessons.md"
        given_lessons = kept.read_text(encoding="utf-8") if kept.is_file() else ""
        form = self._form()
        lines = forms.said(form) if form is not None else ""
        toolset = self.toolset
        if toolset.legacy:
            line = skills.start_line()
        else:
            asked = form.kind if form is not None else None
            line = f"{toolset.said(asked)} {skills.start_skills(toolset.skills, toolset.required)}"
        return prompt.start(request, given, line, given_lessons, lines)

    def _skills_given(self) -> None:
        """The required skills a conversation's start gives whole, for the ledger's `skill_reads`
        as given, not read (mqucifer/print-shop#61): at the run's start, and again at each new
        conversation from the record, which gives them again."""
        toolset = self.toolset
        if toolset.legacy or not toolset.required:
            return
        at_call = self.session.requests + 1
        if at_call == self._skills_given_at:
            # A compaction's start, then a restart's before the same call, as when the first
            # wouldn't fit (mqucifer/print-shop#527): given once.
            return
        self._skills_given_at = at_call
        given = skills.given(toolset.skills, toolset.required)
        self.session._record(
            "skills_given",
            at_call=at_call,
            skills=[{"name": name, "file": file} for name, file in given],
        )

    @property
    def toolset(self) -> toolsets.Toolset:
        """The run's toolset: its kind's, the core with no kind, or every command from before."""
        return toolsets.of_run(self.state.kind, self.state.toolsets)

    def _start_toolset(self) -> toolsets.Toolset:
        """The toolset the conversation's first message was built with. A run started before
        it was kept took its kind's own toolset, by its exact key, or else the core: a qualified
        kind's base kind's came with mqucifer/print-shop#445."""
        if not self.state.toolsets:
            return toolsets.EVERY
        kept = self.state.start_toolset
        if kept is None:
            return toolsets.KINDS.get(self.state.kind or "") or toolsets.CORE
        return toolsets.KINDS.get(kept) or toolsets.CORE

    def _toolset_changed(self) -> str:
        """Where the run's toolset isn't the one its conversation's first message was built
        with, said once to the model, and to whoever resumed it: a run started with a qualified
        kind before mqucifer/print-shop#445, resumed onto its base kind's toolset. The first
        message doesn't hold the new commands or the kind's skill, so the model is told them,
        and `skill` gives the skill whole. A restart from the record builds a start with it."""
        now, then = self.toolset, self._start_toolset()
        if now.legacy or now is then or self.state.toolset_told == _toolset_key(now):
            return ""
        self.state.toolset_told = _toolset_key(now)
        form = self._form()
        asked = form.kind if form is not None else None
        self.state.toolset_line = now.line(asked or self.state.kind)
        added = tuple(c for c in now.commands if c not in then.commands)
        gone = tuple(c for c in then.commands if c not in now.commands)
        unread = tuple(s for s in now.required if s not in then.required)
        said = [
            f"Your toolset has changed since this conversation began: this run's is {now.title} "
            f"now, where your first message said {then.title}."
        ]
        if added:
            said.append(
                f"It adds the bench commands {_backticked(added)}, in the `bench` tool's "
                "description now."
            )
        if gone:
            said.append(f"It hasn't {_backticked(gone)} any more.")
        if unread:
            said.append(
                f"Its skill{'s' if len(unread) > 1 else ''} {_backticked(unread)}, which say how "
                "to use them for this kind, aren't in your first message: read each whole with "
                "`skill` before you go on."
            )
        self.session._record(
            "toolset_changed", was=_toolset_key(then), now=_toolset_key(now), added=list(added)
        )
        self.session.say(" ".join(said))
        given = f", and `skill` gives {_backticked(unread)} whole" if unread else ""
        return (
            f"The run's toolset changed since its conversation began, from {then.title}: "
            f"{self.state.toolset_line} The model is told{given}."
        )

    def save(self) -> None:
        _write_atomic(self.folder / "state.json", json.dumps(asdict(self.state), indent=1))

    def _faults(self) -> list[faults.Fault]:
        """Each fault a pick's fix-first named, as the run holds it."""
        return faults.load(self.state.faults)

    def _ways_taken(self, name: str, given: Any) -> Judged | None:
        """The way the model says it took for a fault, kept beside it for the next stop
        (mqucifer/print-shop#175). Nothing reads it against what was suggested."""
        found = self._faults()
        wrong = faults.took(found, given, self.session.requests)
        if wrong:
            return Judged(name, "failed", "\n".join(wrong), "ways_wrong")
        self.state.faults = faults.dump(found)
        return None

    def _faults_at_ask(self, n: int) -> list[faults.Fault]:
        """Each standing fault's check read on the files as they stand, for the question to
        show. Only a reading at `done` settles one."""
        found = self._faults()
        reads = [one for one in found if one.command and not one.passed]
        if reads:
            for one, reading in zip(
                reads, self._read_now([one.need() for one in reads]), strict=True
            ):
                faults.took_reading(one, reading, "ask", self.state.round, n)
            self.state.faults = faults.dump(found)
        return faults.to_show(found)

    def _needs(self) -> list[Need]:
        """The needs as settled."""
        return needs.load(self.state.needs)

    def _needs_now(self, glass: list[glass_checks.Glass] | None = None) -> list[Need]:
        """The needs as they read the part now: a settled need's frame, panes and count follow
        the part as `glass` declares it, the latest unless given, and its figures stay as settled
        (mqucifer/print-shop#59)."""
        declared = glass if glass is not None else glass_checks.load(self.state.glass)
        return [needs.on_part(n, declared)[0] for n in self._needs()]

    def _followed_said(self, glass: list[glass_checks.Glass]) -> list[str]:
        """Each need whose files or count followed the part, in words, for a reply or a stop."""
        found = []
        for need in self._needs():
            _, said = needs.on_part(need, glass)
            if said:
                found.append(f"- `{need.id}`: {said}")
        return found

    def _form(self) -> forms.Form | None:
        return forms.load(self.state.form)

    def _open_stop(self) -> forms.Line | None:
        """The first of the request's stops whose ask hasn't had a pick: `done` and the next stop
        wait for it."""
        form = self._form()
        if form is None:
            return None
        return next((one for one in form.stops if one.id not in self.state.stops), None)

    def _stops_said(self) -> str:
        form = self._form()
        if form is None or not form.stops:
            return ""
        passed = [f"`{one.id}`" for one in form.stops if one.id in self.state.stops]
        open_stop = self._open_stop()
        said = f"Stops passed: {', '.join(passed) or 'none yet'}."
        if open_stop is not None:
            said += f" Open: `{open_stop.id}`, {open_stop.text}."
            if (self.state.draft or {}).get("stop") == open_stop.id:
                said += f" `{open_stop.id}` is drafted and not sent: `send_ask` sends it."
        return said

    # The tools that belong to the run

    def bench_said(
        self, argv: list[str], ran: Ran, record: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        """Kept in the ledger, and what its reply gains, if anything (`nudge.py`): that it's a
        need's check run with other arguments, and a nudge once the check has failed
        `nudge.AFTER` times without passing as a need checks it. It's counted from the ledger, so
        a run resumed on newer code counts what it did before."""
        self.ledger.bench_call(
            self.state.name,
            self.state.round,
            self.session.requests,
            argv,
            ran.code,
            record,
            paths.snapshot(self.work),
            ran.seconds,
        )
        self._seen()
        earlier = self._bench_tries()
        wanted = self._wanted()
        paths.write_inside(self.work, "record/CHECKS.md", nudge.record(earlier, wanted))
        if ran.code == nudge.USAGE:
            return None
        lines: list[str] = []
        detail: dict[str, Any] = {}
        n = self.session.requests
        repeated = stuck.rerun(
            [one for one in earlier if one.at_call < n], argv, self.state.geometry
        )
        if repeated is not None:
            # A check whose last try failed, on files unchanged since: one sign a long call went
            # round in circles (mqucifer/print-shop#79), which `lead` weighs.
            detail["rerun"] = {"failed_at": repeated.at_call, "command": " ".join(argv)}
        off = nudge.off_need(argv, wanted)
        lead = nudge.not_the_requirement(off)
        if off:
            said_off = nudge.off_need_said(off)
            if said_off:
                lines.append(said_off)
            detail["off_need"] = off
        if lead:
            detail["not_the_requirement"] = [one["need"] for one in off if one.get("fixed")]
        check = nudge.check_of(argv)
        tries = nudge.streak(earlier, check, wanted)
        failed = nudge.failures(tries)
        failing = self._thin_failing()
        if failing:
            lines.append(unprintable.said(failing))
            detail["thin_failing"] = [one.file for one in failing]
        # A `thin` on a given file isn't held against the part, and the reply says why
        # (mqucifer/print-shop#365).
        on_given = unprintable.on_given(argv)
        if on_given:
            lines.append(unprintable.given_said(on_given))
            detail["thin_on_given"] = on_given
        held = self._holding()
        if held:
            lines.append(holding.said(held))
            detail["held"] = holding.plain(held)
        if tries and failed >= nudge.AFTER and not on_given:
            lines.append(nudge.said(check, tries, wanted))
            detail["nudge"] = {
                "command": check[0],
                "files": list(check[1]),
                "failures": failed,
                "after": nudge.AFTER,
                "calls": [one.at_call for one in tries],
            }
        if not lines and not lead and not detail:
            return None
        return {"said": "\n\n".join(lines), "detail": detail, "lead": lead}

    def bench_refused(self, argv: list[str]) -> Judged | None:
        """A bench command not run: its check has failed `Limits.same_verdict` times with the
        same verdict since it last passed as a need checks it, and since the run last asked a
        person, an ask sent or its questions, or set it aside (mqucifer/print-shop#525). On a
        design run one check failed many times running, nudged each time, and the run never
        asked. The refusal names the check, its tries and the way on: `ask`, or `set_aside`
        where it can take the check. It changes what the model does next, never what a check
        reads: `done` reads each need as ever."""
        check = nudge.check_of(argv)
        if (
            not check[0]
            or nudge.command_of(check) in holding.ON_THE_WAY
            or unprintable.on_given(argv)
        ):
            return None
        wanted = self._wanted()
        asked = self._last_asked_call()
        aside = max(
            (
                int(a["at_call"])
                for a in self.state.asides
                if (str(a.get("command")), tuple(a.get("files") or ())) == check
            ),
            default=0,
        )
        after = self.limits.same_verdict
        went_on = self.state.checks_from
        since_call = max(asked, aside, went_on)
        tries = nudge.same_verdict(self._judged_tries(), check, wanted, since_call, after)
        if not tries:
            return None
        runs = nudge.wanted_for(check, wanted)
        if aside and aside == since_call:
            since = f"since you set it aside at call {aside}"
        elif asked and asked == since_call:
            since = f"since you last asked, at call {asked}"
        elif went_on:
            since = f"since a person last spoke or the run ended `blocked`, at call {went_on}"
        elif runs:
            since = "without passing as a need checks it"
        else:
            since = "without passing"
        ask = (
            "`ask`, showing what you have and what these tries read, and asking for what you "
            "need, then `send_ask`"
        )
        held = [h for h in self._holding() if h.check == check and not h.needs]
        if runs:
            named = ", ".join(f"`{w.need}`" for w in runs)
            way = (
                f"{ask}. `set_aside` can't take it, as {named} runs it and `done` reads it. If it "
                "can't be done, end with `blocked`, saying what's missing."
            )
        elif held:
            way = (
                f"{ask}; or, if it doesn't apply to the part, `set_aside` it with why, for the "
                "person at the next stop. If it can't be done, end with `blocked`, saying what's "
                "missing."
            )
        else:
            way = f"{ask}; or, if it can't be done, end with `blocked`, saying what's missing."
        reply = nudge.same_verdict_said(check, tries, wanted, since, way)
        detail = {
            "same_verdict": {
                "command": check[0],
                "files": list(check[1]),
                "verdict": nudge.verdict_of(tries[-1]),
                "calls": [one.at_call for one in tries],
                "after": after,
                "since": since_call,
                "needs": [w.need for w in runs],
            }
        }
        return Judged("bench", "failed", reply, "same_verdict", detail=detail)

    def _last_asked_call(self) -> int:
        """The call the run last asked a person at, an ask sent or its questions, or 0."""
        found = 0
        for table in ("picks", "questions"):
            rows = self.ledger.rows(
                f"SELECT MAX(at_call) AS at FROM {table} WHERE run=?", self.state.name
            )
            found = max(found, int(rows[0]["at"] or 0) if rows else 0)
        return found

    def _judged_tries(self) -> list[nudge.Try]:
        """The model's own bench calls, oldest first, a need's own command read against its need:
        one that meets it, a verdict its need declares passing among them, is a pass whatever its
        exit, and one that doesn't is a failure (mqucifer/print-shop#525). A try at other figures
        whose verdict its need declares passing isn't a failure either. A command the model's
        script ran isn't a try here: one `run` sweeping figures would spend the count before the
        check was benched once by hand."""
        wanted = self._needs_now()
        found: list[nudge.Try] = []
        for row in self.ledger.rows(
            "SELECT at_call, argv, exit, verdict, why, numbers FROM bench_calls WHERE run=? "
            "AND (via IS NULL OR via != 'run') ORDER BY id",
            self.state.name,
        ):
            argv = json.loads(row["argv"])
            code, verdict, why = int(row["exit"]), row["verdict"], row["why"]
            for need in wanted:
                if (
                    code == nudge.USAGE
                    or need.by != "bench"
                    or not need.command
                    or nudge.check_of(need.argv()) != nudge.check_of(argv)
                ):
                    continue
                if nudge.differences(argv, need.argv()):
                    if code != 0 and verdict and verdict in need.verdicts:
                        code = 0  # its need's verdict, at other figures: not a failure
                    continue
                record = {
                    "verdict": str(verdict or ""),
                    "why": str(why or ""),
                    "numbers": json.loads(row["numbers"]) if row["numbers"] else {},
                }
                reading = needs.judge(need, code, f"verdict: {verdict}: {why}", record)
                if reading.passed:
                    code = 0
                elif code == 0:
                    code, verdict = 1, f"{verdict or 'OK'}, short of `{need.id}`"
                    why = reading.why or why
                break
            found.append(nudge.Try(int(row["at_call"]), argv, code, verdict, why))
        return found

    def script_benched(self, calls: list[dict[str, Any]]) -> None:
        """Each bench command the model's own script ran, kept in the ledger as a bench call at
        that `run`'s call, marked `via` `run` (mqucifer/print-shop#161). On the first eval with
        the `pieces` commands a run chained merges and splits from its scripts, and none was in
        the ledger, the tool counts, the held checks or the stop sheets. What's kept is read
        from the script's own folder, so `_held_tries` holds a `FAIL` from it and lets no pass
        from it clear one."""
        files = paths.snapshot(self.work)
        for one in calls:
            self.ledger.bench_call(
                self.state.name,
                self.state.round,
                self.session.requests,
                [str(word) for word in one["argv"]],
                int(one["code"]),
                one.get("record"),
                files,
                float(one.get("seconds") or 0.0),
                via="run",
            )
        self._seen()
        tries = self._bench_tries()
        paths.write_inside(self.work, "record/CHECKS.md", nudge.record(tries, self._wanted()))

    def breakdown(self, args: dict[str, Any]) -> Judged:
        """How the reference and the request are built, kept before the needs and shown at the
        first stop (mqucifer/print-shop#36)."""
        given = {k: args[k] for k in ("parts", "joins", "look", "from") if k in args}
        found, wrong = breakdown.read(given)
        if wrong:
            said = "\n".join(f"- {w}" for w in wrong)
            return Judged("breakdown", "failed", f"The breakdown wasn't kept:\n{said}", "misses")
        self.state.breakdowns += 1
        if self.state.breakdowns == 1:
            # From here the intake nudge counts toward the needs (mqucifer/print-shop#146).
            self.state.breakdown_call = self.session.requests
        n = self.state.breakdowns
        (self.folder / "breakdowns").mkdir(exist_ok=True)
        (self.folder / "breakdowns" / f"{n}.json").write_text(
            json.dumps(found, indent=1) + "\n", encoding="utf-8"
        )
        text = breakdown.text(found)
        _write_atomic(self.folder / "breakdown.md", text)
        paths.write_inside(self.work, "record/breakdown.md", text)
        self.ledger.broken_down(self.state.name, n, self.session.requests, found)
        self._describe(descriptions.BREAKDOWN, f"breakdown {n}", text)
        self.save()
        reply = (
            f"Kept, as breakdown {n}: `record/breakdown.md` holds it, and the first stop shows it. "
            "Send it again if you find it's wrong."
        )
        return Judged("breakdown", "ok", reply, detail={"breakdown": n})

    # The model's descriptions of the part, each held to the version it was written about

    def _seen(self) -> dict[str, list[Any]]:
        """Each piece of geometry as it is now, and the call by which it was so: kept after every
        run and bench call, so a change is named by the call that made it."""
        now = descriptions.geometry(self.work, self.state.geometry)
        self.state.geometry = descriptions.seen(self.state.geometry, now, self.session.requests)
        at = self.session.requests
        for key in descriptions.stamp(self.state.described, self.state.geometry, at):
            one = self.state.described[key]
            self.ledger.described(
                self.state.name,
                {
                    "key": key,
                    "what": one["what"],
                    "how": descriptions.FIRST_VERSION,
                    "at_call": at,
                    "round": self.state.round,
                    "files": json.dumps(one["files"], sort_keys=True),
                },
            )
        return self.state.geometry

    def _describe(self, key: str, what: str, text: str, how: str = descriptions.WRITTEN) -> None:
        """A description written, with the part's files as they stand (mqucifer/print-shop#53)."""
        files = descriptions.hashes(self._seen())
        self.state.described[key] = {
            "what": what,
            "written_at": self.session.requests,
            "held_at": None,
            "files": files,
            "text": text,
        }
        self.ledger.described(
            self.state.name,
            {
                "key": key,
                "what": what,
                "how": how,
                "at_call": self.session.requests,
                "round": self.state.round,
                "files": json.dumps(files, sort_keys=True),
                "text": text,
            },
        )

    def _needs_described(self, found: list[Need]) -> None:
        """Each need's `what`, as it was settled: a need dropped isn't a description any more."""
        for key in [k for k in self.state.described if k.startswith(descriptions.NEED)]:
            del self.state.described[key]
        for need in found:
            self._describe(descriptions.need_key(need.id), _need_what(need.id), need.what)

    def _plan_described(self, plan: str, ask: int) -> None:
        """The plan, where it gives a figure: "the plan's figures". One without any isn't kept."""
        if descriptions.FIGURE.search(plan):
            self._describe(descriptions.PLAN, f"the plan, sent at ask {ask}", plan)
        else:
            self.state.described.pop(descriptions.PLAN, None)

    def _stale(self, part: list[str] | None) -> list[descriptions.Stale]:
        """Each description written before a file of the part changed: the files named, with the
        given references, or every piece of geometry where nothing names the part yet."""
        return descriptions.stale(
            self.state.described, self._seen(), descriptions.among(part)
        )

    def restate(self, args: dict[str, Any]) -> Judged:
        """A description sent again with new words, or said to still hold with a reason: what
        `done` asks of each stale one. It's shown to the person at the next stop."""
        entries, wrong = descriptions.read(args.get("descriptions"))
        kept = self.state.described
        if not kept and not wrong:
            wrong = [
                "No description is kept yet: `breakdown`, `needs` and the plan's `ask` keep them."
            ]
        tracked = self._seen()
        everything = {one.key: one for one in descriptions.stale(kept, tracked, None)}
        named = ", ".join(_described_name(k) for k in kept)
        plan: list[tuple[str, dict[str, Any]]] = []
        unchanged: list[str] = []
        for entry in entries:
            key = _description_key(entry["of"])
            if key not in kept:
                form = self._form()
                line = form.line(str(entry["of"]).strip()) if form is not None else None
                which = (
                    f" `{line.id}` is a line of the request: name the need that covers it."
                    if line is not None
                    else ""
                )
                wrong.append(
                    f"`{entry['of']}` isn't a description kept. They are: {named}.{which} "
                    "`restate` keeps the breakdown, each need's `what` by the need's id, and the "
                    "plan."
                )
                continue
            if key == descriptions.BREAKDOWN and entry["now"]:
                wrong.append("The breakdown is sent again with `breakdown`, whole.")
                continue
            if entry["holds"] and key not in everything:
                # Nothing to say holds: kept as it was, and said, rather than refusing the rest.
                one = kept[key]
                since = one["held_at"] or one.get("stamped_at") or one["written_at"]
                unchanged.append(
                    f"{one['what']}: no part file has changed since call {since}, so it's kept "
                    "as it was"
                )
                continue
            plan.append((key, entry))
        if wrong:
            said = "\n".join(f"- {w}" for w in dict.fromkeys(wrong))
            return Judged("restate", "failed", f"Nothing was kept:\n{said}", "misses")
        files = descriptions.hashes(tracked)
        done: list[str] = []
        for key, entry in plan:
            one = kept[key]
            stale = everything.get(key)
            changed = [list(c) for c in stale.changed] if stale else []
            row: dict[str, Any] = {
                "key": key,
                "what": one["what"],
                "at_call": self.session.requests,
                "round": self.state.round,
                "changed": changed,
                "shown_at": None,
            }
            if entry["holds"]:
                one["held_at"], one["files"] = self.session.requests, files
                row.update(how=descriptions.HOLDS, why=entry["holds"])
                done.append(f"{one['what']}: said to still hold")
            else:
                was = str(one.get("text") or "")
                if key == descriptions.PLAN:
                    what = f"the plan, sent again at call {self.session.requests}"
                else:
                    self._need_what_now(key.removeprefix(descriptions.NEED), entry["now"])
                    what = one["what"]
                one.update(
                    what=what,
                    written_at=self.session.requests,
                    held_at=None,
                    files=files,
                    text=entry["now"],
                )
                row.update(how=descriptions.SENT_AGAIN, was=was, now=entry["now"])
                done.append(f"{what}: sent again")
            self.state.restated.append(row)
            self.ledger.described(
                self.state.name,
                {
                    "key": key,
                    "what": row["what"],
                    "how": row["how"],
                    "at_call": row["at_call"],
                    "round": row["round"],
                    "files": json.dumps(files, sort_keys=True),
                    "text": row.get("now"),
                    "was": row.get("was"),
                    "why": row.get("why"),
                    "changed": json.dumps(changed),
                },
            )
        self.save()
        left = self._stale(self.state.part)
        reply = (
            "Kept, and the person at the next stop reads each:\n"
            + "\n".join(f"- {one}" for one in done)
            if done
            else "Nothing was kept."
        )
        if unchanged:
            reply += "\n" + "\n".join(f"- {one}" for one in unchanged)
        if left:
            reply += "\n\nStill written before the part changed:\n" + "\n".join(
                descriptions.lines(left)
            )
        return Judged("restate", "ok", reply, detail={"restated": [k for k, _ in plan]})

    def _need_what_now(self, nid: str, what: str) -> None:
        """A need's `what` in new words. Its check, its quote and its marks stay as settled: only
        the model's description of it changes, and the needs' files say it as it is now."""
        for entry in self.state.needs:
            if entry["id"] == nid:
                entry["what"] = what
        text = json.dumps([n.plain() for n in self._needs()], indent=1) + "\n"
        _write_atomic(self.folder / "needs.json", text)
        paths.write_inside(self.work, "record/needs.json", text)

    def _restated_shown(self, where: str) -> None:
        for one in self.state.restated:
            if not one.get("shown_at"):
                one["shown_at"] = where
        self.ledger.change(
            "UPDATE descriptions SET shown_at=? WHERE run=? AND shown_at IS NULL AND how IN (?, ?)",
            where,
            self.state.name,
            descriptions.HOLDS,
            descriptions.SENT_AGAIN,
        )

    def _wanted(self) -> list[nudge.Wanted]:
        """The settled needs that run a bench check."""
        return [
            nudge.Wanted(n.id, n.command, n.argv(), n.fixed, n.quote)
            for n in self._needs_now()
            if n.by == "bench" and n.command
        ]

    def _bench_tries(self) -> list[nudge.Try]:
        """Every bench call of this run, oldest first, as the ledger keeps it."""
        return [
            nudge.Try(
                int(r["at_call"]), json.loads(r["argv"]), int(r["exit"]), r["verdict"], r["why"]
            )
            for r in self.ledger.rows(
                "SELECT at_call, argv, exit, verdict, why FROM bench_calls WHERE run=? ORDER BY id",
                self.state.name,
            )
        ]

    def _thin_failing(self) -> list[unprintable.Thin]:
        """Each part file whose last `thin` failed, the model's or the harness's, and hasn't left
        the part (`unprintable.py`)."""
        readings: list[tuple[int, int, unprintable.Thin]] = []
        for row in self.ledger.rows(
            "SELECT id, at_call, argv, verdict, why FROM bench_calls WHERE run=? ORDER BY id",
            self.state.name,
        ):
            name = unprintable.counted(json.loads(row["argv"]))
            if name is not None:
                thin = unprintable.Thin(
                    int(row["at_call"]), name, str(row["verdict"] or ""), str(row["why"] or "")
                )
                readings.append((thin.at_call, 0, thin))
        for row in self.ledger.rows(
            "SELECT id, at_call, stop, file, verdict, why FROM standing WHERE run=? "
            "AND check_name=? ORDER BY id",
            self.state.name,
            judge.PRINTABLE,
        ):
            thin = unprintable.Thin(
                int(row["at_call"]),
                str(row["file"]),
                str(row["verdict"] or ""),
                str(row["why"] or ""),
                str(row["stop"]),
            )
            readings.append((thin.at_call, 1, thin))
        readings.sort(key=lambda r: (r[0], r[1]))
        present = {str(p) for p in paths.walk_plain(self.work, skip_made=True)}
        return unprintable.failing(
            [r[2] for r in readings], present, self.state.part, self.state.part_at
        )

    def standing_said(self) -> str:
        """What a `run` reply gains: each part file whose last `thin` failed, and each check whose
        latest try failed (`holding.py`). The geometry a run made is seen here, by its call."""
        self._seen()
        said = [unprintable.said(self._thin_failing()), holding.said(self._holding())]
        return "\n\n".join(one for one in said if one)

    def failing_said(self) -> str:
        """Each check whose latest try fails, one or two lines each, from the tries
        `record/CHECKS.md` keeps (mqucifer/print-shop#45). Empty when none does. It opens every
        compaction's note."""
        return holding.after_compaction(self._holding(), self._thin_failing())

    def lead(self, name: Any, judged: Judged) -> Judged:
        """What a tool reply leads with when the model is stuck (mqucifer/print-shop#79): each
        `bench` and `run` reply, while a note's reopening of the needs waits for `needs`; and the
        first reply after a call that went round in circles, which the recorder marked as a
        runaway, or which reasoned `stuck.CIRCLING_TOKENS` or more and re-ran a check whose last
        try failed, on files unchanged since. The call is never cut: only what comes next
        changes. At intake, once a held part's slide reads `HELD`, each `bench` and `run` reply
        leads with what comes next, until `needs` is settled (mqucifer/print-shop#92). Session
        calls it through `lead`. It also marks the call's progress, for `thrashing`
        (mqucifer/print-shop#417)."""
        written = self.progress(name)
        lines: list[str] = []
        said: dict[str, Any] = {}
        more: dict[str, Any] = {}
        reply = str(judged.reply or "")
        ran = name == "run" or (name in ("write", "edit") and "\n\nRan " in reply)
        if self.state.stage == "intake" and self.state.needs_open and (name == "bench" or ran):
            # A hold read `HELD` at intake says what comes next (mqucifer/print-shop#92).
            read = [one for one in self._first_tries()[0] if one.verdict == holds.VERDICT]
            if read:
                lines.append(holds.read_at_intake(read))
                more["hold_read"] = [one.bought for one in read]
        if not lines:
            building = self._building(name)
            if building is not None:
                lines.append(building[0])
                more["intake_nudge"] = building[1]
        needless = self._needless(name)
        if needless is not None:
            lines.append(needless[0])
            more["assembly_needs"] = needless[1]
        # A write, not a check: a `bench` reads the part, and anything it finds new it found,
        # not wrote.
        unsent = self._unsent_said(written if name in ("write", "edit", "run") else [])
        if unsent is not None:
            # Said once a part-file write, in place of `REOPENED` (mqucifer/print-shop#525).
            lines.append(unsent[0])
            said["unsent"] = unsent[1]
        elif self.state.reopened and (name == "bench" or ran):
            lines.append(stuck.REOPENED)
            said["reopened"] = True
        if name == "bench" or ran:
            # `load`'s `layers` against the side `fit-bed` laid each part on
            # (mqucifer/print-shop#192).
            crossed = self._layers_against_fit_bed()
            if crossed:
                lines.append(print_sides.against_said(crossed))
                more["layers_against_fit_bed"] = crossed
        n = self.session.requests
        circled = self._circled(n, judged) if self._circled_at != n else None
        if circled is not None:
            lines.append(stuck.CIRCLED)
            said["circled"] = circled
            self._circled_at = n
        if not lines:
            return judged
        if said:
            more["stuck"] = said
        return replace(
            judged,
            reply="\n".join(lines) + "\n\n" + reply,
            detail={**judged.detail, **more},
        )

    def _unsent_said(self, written: list[str]) -> tuple[str, dict[str, Any]] | None:
        """What a reply leads with when its call wrote a part file while a reopening's needs
        aren't sent again (mqucifer/print-shop#525), and its detail. None otherwise."""
        unsent = self.state.needs_unsent
        if not unsent or not written:
            return None
        ids = list(unsent.get("needs") or [])
        left = [n for n in self._needs() if n.id in ids]
        if not left:
            return None
        text = stuck.unsent(
            left,
            written,
            str(unsent.get("whence") or "the reopening"),
            int(unsent.get("at_call") or 0),
            bool(self.state.reopened),
        )
        return text, {"needs": [n.id for n in left], "written": written}

    def stage_open(self) -> tuple[tuple[str, ...], str]:
        """What the ask-only lock leaves open at this stage, besides the asking tools and its one
        build, run and check: what an `ask` needs to go through here (mqucifer/print-shop#192).
        At intake, the breakdown and the needs the plan stop shows, and `questions`, intake's
        own stop; in the rounds, `done`, and `needs` while a note has reopened them. A lock is
        there to stop a loop, never to end a run that has a design to show: a leg-joint eval was
        locked at intake, its plan `ask` refused for no breakdown and `breakdown` refused as
        ask-only, and it ended `blocked` with a design it said was complete."""
        # The facts listed beside a person's word, which `needs` and `done` wait on, are marked
        # under the lock too (mqucifer/print-shop#314).
        marking = ("mark_facts",) if self.state.facts_beside else ()
        if self.state.stage == "intake":
            return ("questions", "breakdown", "needs", *marking), "at intake"
        rounds = ("needs", "done") if self.state.reopened else ("done",)
        return (*rounds, *marking), "in the rounds"

    def _building(self, name: Any) -> tuple[str, dict[str, Any]] | None:
        """What a reply leads with when the run is building at intake: once it has read a part
        file of its own on the bench, with no breakdown kept, and each `nudge.INTAKE_EVERY` calls
        until the breakdown and the needs come (`nudge.py`, mqucifer/print-shop#146). It's a line
        in a reply, and refuses nothing. A run from before the request's form asks for no
        breakdown, and carries on as it began; and a tool that is the next step isn't told to
        take it."""
        form = self._form()
        if self.state.stage != "intake" or not self.state.needs_open or form is None:
            return None
        if name in ("breakdown", "needs", "ask", "send_ask", "questions", "blocked"):
            return None
        found = nudge.built(self._bench_tries(), self._mine())
        if found is None:
            return None
        if any(one.verdict == holds.VERDICT for one in self._first_tries()[0]):
            # A hold read `HELD` leads each reply with what comes next already
            # (mqucifer/print-shop#92).
            return None
        first, file = found
        n = self.session.requests
        kept = self.state.breakdown_call if self.state.breakdowns else 0
        if not nudge.intake_due(n, first.at_call, self.state.intake_nudged, kept):
            return None
        self.state.intake_nudged = n
        self.save()
        plan = form.stop(forms.PLAN) is not None
        said = nudge.intake_said(first, file, n, bool(self.state.breakdowns), plan)
        detail = {
            "file": file,
            "benched_at": first.at_call,
            "breakdown": bool(self.state.breakdowns),
            "every": nudge.INTAKE_EVERY,
        }
        return said, detail

    def _needless(self, name: Any) -> tuple[str, dict[str, Any]] | None:
        """What a reply leads with, once, when an assembly run has no needs settled by
        `Limits.assembly_needs_by` calls: to set them from the request before measuring further
        (mqucifer/print-shop#444). An assembly run's needs are known from its request, and a
        design run measured for over a hundred calls first, its readings then lost to compaction.
        It's a line in a reply, and refuses nothing; a tool that is the next step isn't told to
        take it."""
        limit = self.limits.assembly_needs_by
        n = self.session.requests
        if limit < 1 or n < limit or self.state.needs_nudged or self.state.needs:
            return None
        if name in ("breakdown", "needs", "ask", "send_ask", "questions", "blocked"):
            return None
        if self._assembly_run_by() is None:
            return None
        self.state.needs_nudged = n
        self.save()
        how = "with `needs`" if self.state.breakdowns else "with `breakdown` and then `needs`"
        return ASSEMBLY_NEEDS.format(n=n, how=how), {"at_call": n, "by": limit}

    def _circled(self, n: int, judged: Judged) -> dict[str, Any] | None:
        """Why call `n` counts as one that went round in circles, or None."""
        recorder = self.recorder
        if recorder is None:
            return None
        marked = recorder.runaway_at.get(n)
        if marked:
            return {"call": n, "why": "runaway", "marked": marked}
        again = judged.detail.get("rerun")
        tokens = recorder.reasoning_at.get(n, 0)
        if again and tokens >= stuck.CIRCLING_TOKENS:
            return {"call": n, "why": "rerun", "reasoning_tokens": tokens, **again}
        return None

    def due(self) -> Ending | None:
        """What ends the run before its next call: a drafted ask past its limit unsent
        (mqucifer/print-shop#410), or compactions in a row with no progress
        (mqucifer/print-shop#417). Session asks it before each call."""
        return self.ask_due() or self.thrash_due()

    def thrash_due(self) -> Ending | None:
        """`thrashing`, where `thrash_compactions` compactions came in a row with no progress
        since the first of them (`progress`): a person sees it at once. On a design run after a
        resume, many compactions inside an hour each lost what the model had just read again,
        and it never reached `done` (mqucifer/print-shop#417). A rate alone would end good runs,
        which compact often while they build."""
        if (self.state.ending or {}).get("name") in DECIDED:
            return None
        many = self.limits.thrash_compactions
        since = [n for n in self.session.compacted_before if n > self.state.progress_at]
        if many < 1 or len(since) < many:
            return None
        written = " or assembly file written" if self._assembly_run_by() else " written"
        why = (
            f"{len(since)} compactions in a row, before calls "
            f"{', '.join(str(n) for n in since)}, came with no progress since call "
            f"{self.state.progress_at}: no part file{written}, no need settled or changed, no "
            "stop sent or answered and no `done` with new arguments. Each compaction loses what "
            "was read since the last, so the run goes round re-reading instead of working"
        )
        return Ending(
            THRASHING,
            {
                "why": why,
                "before_calls": since,
                "progress_at": self.state.progress_at,
                "compactions": self.session.compactions,
                "limit_compactions": many,
                "done_refused": self._done_refused_plain(),
            },
        )

    def _progress_seed(self) -> None:
        """The part files and the assembly files as they stand, so only a later change is
        progress: at the start, and at a load of a run from before this, which has none kept."""
        self.state.progress_files = descriptions.seen(
            {}, descriptions.geometry(self.work), self.session.requests
        )
        self.state.progress_assemblies = self._assemblies()

    def _assemblies(self) -> dict[str, str]:
        """The run's assembly files, by what they place: the one `done` last named, where it
        named one, or each JSON file shaped as one (`assembled.in_work`)."""
        return assembled.in_work(self.work, self.state.assembly, self._assemblies_seen)

    def progress(self, name: Any) -> list[str]:
        """Whether the call just made made progress, for `thrashing`: a part file written (by
        what it holds, read after each `write`, `edit`, `run` and `bench`), a need settled or
        changed, or a stop sent. An assembly run's part is its assembly file, so for one an
        assembly file written with new contents is progress too (mqucifer/print-shop#444): a
        design run rewrote its assembly files between compactions and was ended `thrashing`, as
        only a STEP, STL or BREP file counted. Re-reading files, listing and restating aren't
        progress. `done` with new arguments is marked in `done`, and a resume in `resume`. Lead
        calls it after every tool. It gives the part files this call wrote: the model's own
        geometry, outside `references/`, whose contents changed."""
        n = self.session.requests
        moved = False
        parts: list[str] = []
        key = json.dumps(
            [self.state.needs, self.state.asks, self.state.questions, self.state.approvals],
            sort_keys=True,
        )
        if key != self.state.progress_key:
            self.state.progress_key = key
            moved = True
        if name in ("write", "edit", "run", "bench"):
            before = self.state.progress_files
            now = descriptions.geometry(self.work, before)
            seen = descriptions.seen(before, now, n)
            if seen != before:
                self.state.progress_files = seen
                parts = sorted(
                    name
                    for name, one in seen.items()
                    if one[0] is not None and one[1] == n and not name.startswith("references/")
                )
                moved = moved or any(one[1] == n for one in seen.values())
            # Tracked on every run, so a run that becomes an assembly run by its breakdown
            # doesn't count its assembly file as new; progress only on an assembly run's.
            was = self.state.progress_assemblies or {}
            now_assemblies = self._assemblies()
            if now_assemblies != self.state.progress_assemblies:
                self.state.progress_assemblies = now_assemblies
                self.save()
                written = any(was.get(one) != sha for one, sha in now_assemblies.items())
                moved = moved or (written and self._assembly_run_by() is not None)
        if moved and self.state.progress_at != n:
            self.state.progress_at = n
            self.save()
        return parts

    # `done`'s last refusal, kept across compaction (mqucifer/print-shop#417)

    def done(self, args: dict[str, Any]) -> Judged:
        """`done`, with its arguments kept for `"again": true`, and its refusal kept: said after
        every compaction and in a conversation from the record, and the same one
        `Limits.done_stuck` times running ends the run `done_stuck`. Nothing `done` checks
        changes. New arguments are progress, for `thrashing`; the same again aren't."""
        if args != self.state.done_args:
            self.state.progress_at = self.session.requests
        self.state.done_args = dict(args)
        judged = self._done(args)
        if judged.outcome != "failed":
            self.state.done_refused = None
            self.save()
            return judged
        same = _refusal_key(judged.why, judged.reply)
        before = self.state.done_refused
        times = int(before["times"]) + 1 if before and before.get("key") == same else 1
        earlier = list((before or {}).get("at_calls") or []) if times > 1 else []
        self.state.done_refused = {
            "why": judged.why,
            "reply": judged.reply,
            "key": same,
            "at_call": self.session.requests,
            "times": times,
            "at_calls": [*earlier, self.session.requests][-times:],
        }
        self.save()
        reply = f"{judged.reply}\n\n{DONE_KEPT}"
        limit = self.limits.done_stuck
        if limit < 1 or times < limit:
            return replace(judged, reply=reply)
        said = self._done_refused_plain()
        said["why"] = (
            f"`done` was refused `{judged.why}` {times} times running, the same each time, at "
            f"calls {', '.join(str(n) for n in self.state.done_refused['at_calls'])}, and its "
            "next steps weren't taken"
        )
        said["limit"] = limit
        return replace(judged, reply=reply, ending=Ending(DONE_STUCK, said))

    def done_kept(self) -> dict[str, Any] | None:
        """The latest well-formed `done`'s arguments, for `"again": true`."""
        return self.state.done_args

    def _done_refused_plain(self) -> dict[str, Any]:
        """The last refusal, as an ending keeps it: its kind, calls and words, quoted as the note
        quotes them."""
        kept = self.state.done_refused
        if not kept:
            return {}
        return {
            "refusal": kept["why"],
            "at_calls": list(kept.get("at_calls") or [kept["at_call"]]),
            "reply": _quoted(str(kept["reply"])),
        }

    def done_refused_said(self) -> str:
        """`done`'s last refusal, while it stands, said plainly: its kind, its call and its reply,
        which names what it found and the next steps, and that the arguments are kept. It leads
        every compaction's note and a conversation started again from the record
        (mqucifer/print-shop#417). On a design run each compaction lost the refusal's steps, and
        the model rebuilt its arguments and called `done` again without taking them."""
        kept = self.state.done_refused
        if not kept:
            return ""
        times = int(kept.get("times") or 0)
        running = (
            f", the same {times} times running (at calls "
            f"{', '.join(str(n) for n in kept.get('at_calls') or [])})"
            if times > 1
            else ""
        )
        limit = self.limits.done_stuck
        ends = (
            f" The same refusal {limit} times running ends the run `{DONE_STUCK}`."
            if limit >= 1
            else ""
        )
        return (
            f"DONE REFUSED ({kept['why']}) at call {kept['at_call']}{running}. Nothing was "
            "handed over. Its reply, which says what it found and what to do before `done` "
            f"again:\n\n{_quoted(str(kept['reply']))}\n\n"
            "Next: take those steps first, then `done` again. " + DONE_KEPT + ends
        )

    def ask_due(self) -> Ending | None:
        """`ask_unsent`, where an ask has stood drafted and unsent since its first draft for
        `ask_unsent_calls` calls or `ask_unsent_compactions` compactions: a person sees it at
        once, not hours later (mqucifer/print-shop#410). A new `ask` draws it again, and the
        count goes on from the first."""
        draft = self.state.draft
        if draft is None or (self.state.ending or {}).get("name") in DECIDED:
            return None
        if self.state.unsent is None:
            # A draft from before this, or from before a resume: counted from here.
            self.state.unsent = {
                "at_call": self.session.requests,
                "compactions": self.session.compactions,
            }
            self.save()
        since = self.state.unsent
        calls = self.session.requests - int(since["at_call"])
        compactions = self.session.compactions - int(since["compactions"])
        limits = self.limits
        if calls < limits.ask_unsent_calls and compactions < limits.ask_unsent_compactions:
            return None
        what = f"the stop `{draft['stop']}`" if draft.get("stop") else "an ask"
        why = (
            f"{what} was drafted at call {since['at_call']} and not sent with `send_ask` in "
            f"{calls} calls and {compactions} compactions since"
        )
        return Ending(
            ASK_UNSENT,
            {
                "why": why,
                "drafted_at": int(since["at_call"]),
                "drawn_at": int(draft.get("at_call") or since["at_call"]),
                "calls": calls,
                "compactions": compactions,
                "limit_calls": limits.ask_unsent_calls,
                "limit_compactions": limits.ask_unsent_compactions,
                "stop": draft.get("stop"),
                "question": str(draft.get("question") or "")[:SAID_CHARS],
            },
        )

    def drafted_said(self) -> str:
        """An ask drawn and not sent, said plainly: what it asks, what it shows and that
        `send_ask` is next. It leads every compaction's note and a conversation started again
        from the record (mqucifer/print-shop#410). On a design run each compaction left only the
        open stop's name, and the model started the stop again from nothing each time."""
        draft = self.state.draft
        if not draft:
            return ""
        what = f"the stop `{draft['stop']}`" if draft.get("stop") else "an ask"
        first = int((self.state.unsent or {}).get("at_call") or draft.get("at_call") or 0)
        drawn = int(draft.get("at_call") or first)
        again = f", drawn again at call {drawn}" if drawn != first else ""
        question = " ".join(str(draft.get("question") or "").split())
        if len(question) > SAID_CHARS:
            question = f"{question[:SAID_CHARS]}…"
        shown = [
            f"variant `{v['name']}` ({', '.join(f'`{f}`' for f in v['files'])})"
            for v in draft.get("variants") or []
        ]
        shown += [f"`{p}`" for p in draft.get("pictures") or []]
        if draft.get("plan"):
            shown.append("the plan")
        held = len(draft.get("held_checks") or [])
        beside = (
            f" The {held} held check(s) go beside the question as they stand: they don't hold it "
            "back."
            if held
            else ""
        )
        return (
            f"DRAFTED, NOT SENT: {what} is drawn, and waiting for `send_ask`. Nothing has gone "
            f"out. It was first drafted at call {first}{again}.\n"
            f'Its question: "{question}"\n'
            f"It shows: {', '.join(shown) or 'nothing named'}.\n"
            "Next: `send_ask`, with `says` saying what each picture shows as drawn." + beside
            + " If a file on it has changed since it was drawn, `send_ask` says so, and `ask` "
            "draws it again."
        )

    def compaction_note(self) -> str:
        """The message after every compaction, even when nothing fails (mqucifer/print-shop#78):
        on the pi5 design run two compactions left no note at all, because nothing was failing.
        It says each failing check, the facts whole, the needs not yet met, the stops and what a
        person last asked. Session calls it through `after_compaction`, and keeps only the
        latest whole."""
        parts = [
            # Led by an ask drawn and not sent, until it goes (mqucifer/print-shop#410).
            self.drafted_said(),
            # And by `done`'s last refusal, until a `done` runs (mqucifer/print-shop#417).
            self.done_refused_said(),
            # Led by the needs a note reopened, until `needs` is taken (mqucifer/print-shop#79).
            stuck.REOPENED if self.state.reopened else "",
            # What the reopening said, as whether the fixed needs stay locked, while they're
            # open; parts approved again; and approvals withdrawn, while they are
            # (mqucifer/print-shop#527).
            (self.state.reopen_said or "") if self.state.needs_open else "",
            self._reapproved_said(),
            self._withdrawn_said(),
            # Led by the facts listed beside a person's word, until they're marked
            # (mqucifer/print-shop#314).
            facts.UNMARKED if self._facts_listed() else "",
            self.failing_said() or NOTHING_FAILING,
            # The end checks' send-back, until they pass (mqucifer/print-shop#150).
            str((self.state.end_sent or {}).get("note") or ""),
            # An open tweak's regions, until it's approved or dropped (mqucifer/print-shop#451).
            tweaks.standing(self.state.tweak) if self.state.tweak else "",
            # Each fault that stands, and never a suggestion (mqucifer/print-shop#175).
            faults.standing_said(self._faults()),
            facts.block(self._facts(), facts.NONE_YET),
            # Measurements kept in a file, not measured again (mqucifer/print-shop#444).
            KEEP_MEASURED,
            # The latest breakdown, which compaction drops with its turn (mqucifer/print-shop#527).
            BREAKDOWN_KEPT if (self.work / "record" / "breakdown.md").is_file() else "",
            self._open_needs_said(),
            self._stops_said(),
            self._last_said(),
        ]
        return "\n\n".join(part for part in parts if part)

    def _open_needs_said(self) -> str:
        """The needs the last `done` didn't find met, and those no `done` has read yet."""
        settled = self._needs()
        if not settled:
            return "No needs are settled yet: `needs` settles them, after `breakdown`."
        unread = [f"`{n.id}`" for n in settled if n.id not in self.state.last_readings]
        unmet = [
            (n.id, self.state.last_readings[n.id])
            for n in settled
            if n.id in self.state.last_readings and not self.state.last_readings[n.id]["passed"]
        ]
        if not unread and not unmet:
            return f"Every need of the {len(settled)} settled was met at the last `done`."
        lines = [f"Needs not yet met, of the {len(settled)} settled (`record/needs.json`):"]
        for nid, reading in unmet:
            why = str(reading.get("why") or reading.get("verdict") or "")
            why = why[: holding.AFTER_WHY_CHARS]
            lines.append(f"- `{nid}`, NOT MET at the last `done`: {why}")
        if unread:
            lines.append(f"- not read at a `done` yet: {', '.join(unread)}")
        return "\n".join(lines)

    def _last_said(self) -> str:
        """What a person last said, as the compaction's note gives it: what it asked, or the
        start of it where it asked nothing. It's in the conversation above, whole."""
        last = self.state.last_said
        if not last:
            return ""
        if last.get("kind") == "fix_first" and self.state.faults:
            # Its faults are said above while they stand, and a fixed one isn't said again.
            return ""
        what = SAID_KINDS.get(str(last.get("kind")), "message")
        who = from_words(str(last.get("from") or ""))
        head = f"The last {what}, from {who} before call {last.get('at_call')},"
        found = facts.asks(str(last.get("text") or ""))
        if found:
            return (
                f"{head} asked you {facts.asked_said(found)}. Where no fact answers it yet, "
                "answer it with `fact`."
            )
        text = " ".join(str(last.get("text") or "").split())
        quoted = text if len(text) <= SAID_CHARS else f"{text[:SAID_CHARS]}…"
        return f'{head} said: "{quoted}" It\'s above in full.'

    # Facts the model established (mqucifer/print-shop#78)

    def _facts(self) -> list[facts.Fact]:
        return facts.load(self.state.facts)

    def fact(self, args: dict[str, Any]) -> Judged:
        """One named fact, set, replaced or removed, and `record/FACTS.md` written again."""
        wrong = facts.problem(args, self._references())
        if wrong:
            return Judged("fact", "failed", f"Not kept: {wrong}", "fact")
        name = str(args["name"]).strip()
        text = str(args["text"]).strip()
        shape: dict[str, Any] = {
            k: str(args.get(k) or "").strip() for k in ("box", "way_in", "held_by")
        }
        if facts.fixed_of(args.get("fixed")):
            shape["fixed"] = True
        if facts.loose_of(args.get("loose")):
            shape["loose"] = True
        before = self.state.facts.get(name)
        if not text and not any(shape.values()):
            if before is None:
                named = ", ".join(f"`{k}`" for k in self.state.facts) or "none yet"
                reply = (
                    f"Not kept: an empty `text` removes a fact, and there's no `{name}`. The "
                    f"facts are {named}."
                )
                return Judged("fact", "failed", reply, "fact")
            del self.state.facts[name]
            reply = f"The fact `{name}` is gone, from `{facts.RECORD}` and every later message."
        else:
            one = facts.Fact(name, text, str(args["from"]).strip(), self.session.requests, **shape)
            self.state.facts[name] = asdict(one)
            again = f", replacing the one kept at call {before['at_call']}" if before else ""
            reply = (
                f"Kept, as the fact `{name}`{again}. `{facts.RECORD}` holds it, and it goes "
                "whole into every compaction's note and every new conversation. Set "
                f"`{name}` again to change it, or with an empty `text` to remove it."
            )
        self._facts_written()
        self.save()
        return Judged("fact", "ok", reply, detail={"fact": name, "facts": len(self.state.facts)})

    def _references(self) -> set[str]:
        """The given files, as `references/<name>`."""
        return {
            f"references/{p.name}"
            for p in (self.work / "references").iterdir()
            if p.is_file() and not p.is_symlink()
        }

    # What holds a bought part (mqucifer/print-shop#86, mqucifer/print-shop#87)

    def _breakdown_latest(self) -> dict[str, Any] | None:
        if not self.state.breakdowns:
            return None
        path = self.folder / "breakdowns" / f"{self.state.breakdowns}.json"
        try:
            found = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return found if isinstance(found, dict) else None

    def _lines(self) -> dict[str, str]:
        """The request's lines by id, or none for a request without its form."""
        form = self._form()
        return {line.id: line.text for line in form.lines()} if form is not None else {}

    def _mine(self) -> list[str]:
        """The model's own geometry as the harness last saw it, not the given files."""
        return sorted(
            name
            for name, seen in self.state.geometry.items()
            if seen and seen[0] is not None and not name.startswith(holds.REFERENCES)
        )

    def _holds(self, found: list[Need] | None = None) -> list[holds.Held]:
        """Each part a part of the model's holds: a bought part by its fact or the latest
        breakdown, and a part of the model's by a join of the latest breakdown that the needs'
        words or the join's `how` say holds it (mqucifer/print-shop#90). `found` are the needs
        being sent; the settled needs otherwise."""
        said = holds.words(self._needs() if found is None else found, self._lines())
        return holds.held(self._facts(), self._breakdown_latest(), self._references(), said)

    def _first_tries(self) -> tuple[list[holds.Read], list[holds.Missing]]:
        """Each held part's reading on a part file as it stands, and each held part without one."""
        found = self._holds()
        if not found:
            return [], []
        rows = [
            dict(row)
            for row in self.ledger.rows(
                "SELECT at_call, argv, exit, verdict, why FROM bench_calls WHERE run=? "
                "ORDER BY id",
                self.state.name,
            )
        ]
        return holds.first_tries(found, rows, self._seen())

    def _held_tries(self) -> list[holding.Tried]:
        """Every reading of a check, oldest first: the model's bench calls, each need's own
        command read against its limit, and the harness's readings of the needs at `done` and at
        an ask. `thin` at the harness's settings is `unprintable.py`'s."""
        found: list[tuple[int, int, holding.Tried]] = []
        wanted = self._needs_now()
        for row in self.ledger.rows(
            "SELECT at_call, argv, exit, verdict, why, numbers, via FROM bench_calls WHERE run=? "
            "ORDER BY id",
            self.state.name,
        ):
            argv = json.loads(row["argv"])
            code = int(row["exit"])
            if (
                code == nudge.USAGE
                or unprintable.counted(argv) is not None
                or unprintable.on_given(argv)
            ):
                continue
            verdict, why = str(row["verdict"] or ""), str(row["why"] or "")
            passed: bool | None = {0: True, 1: False}.get(code)
            # A command the model's own script ran (mqucifer/print-shop#161): its answer was
            # read from the script's folder, where the script could have written it. A fail
            # there is held as a call's is; a pass there is no answer to rely on.
            inside = row["via"] == "run"
            check = nudge.check_of(argv)
            for need in wanted:
                if (
                    need.by == "bench"
                    and need.command
                    and nudge.check_of(need.argv()) == check
                    and not nudge.differences(argv, need.argv())
                ):
                    record = {
                        "verdict": verdict,
                        "why": why,
                        "numbers": json.loads(row["numbers"]) if row["numbers"] else {},
                    }
                    reading = needs.judge(need, code, f"verdict: {verdict}: {why}", record)
                    unsure = not verdict or verdict in UNSURE
                    passed = reading.passed or (None if unsure else False)
                    if not reading.passed and not unsure:
                        why = reading.why
                    break
            if inside and passed:
                passed = None
            tried = holding.Tried(int(row["at_call"]), argv, passed, verdict, why)
            found.append((tried.at_call, 0, tried))
        for row in self.ledger.rows(
            "SELECT at_call, command, passed, unsure, verdict, why FROM standing WHERE run=? "
            "AND stop='ask' AND check_name LIKE 'need %' ORDER BY id",
            self.state.name,
        ):
            passed = None if row["unsure"] else bool(row["passed"])
            tried = holding.Tried(
                int(row["at_call"]),
                shlex.split(str(row["command"])),
                passed,
                str(row["verdict"] or ""),
                str(row["why"] or ""),
                "ask",
            )
            found.append((tried.at_call, 1, tried))
        for row in self.ledger.rows(
            "SELECT at_call, stop, command, passed, unsure, verdict, why FROM standing WHERE run=? "
            "AND check_name IN (?, ?, ?) ORDER BY id",
            self.state.name,
            glass_checks.LIGHT,
            glass_checks.HOLD,
            glass_checks.INSERT,
        ):
            # The kind's own, at `done` and each stop (`standing.py`): held as the model's are.
            tried = holding.Tried(
                int(row["at_call"]),
                shlex.split(str(row["command"])),
                None if row["unsure"] else bool(row["passed"]),
                str(row["verdict"] or ""),
                str(row["why"] or ""),
                str(row["stop"]),
            )
            found.append((tried.at_call, 1, tried))
        for row in self.ledger.rows(
            "SELECT r.need, r.round, r.passed, r.verdict, r.why, o.last_call, o.needs_version FROM "
            "readings "
            "AS r JOIN rounds AS o ON o.run = r.run AND o.round = r.round WHERE r.run=? AND "
            "r.by='bench' AND o.last_call IS NOT NULL ORDER BY o.round",
            self.state.name,
        ):
            command = self._need_command(
                int(row["needs_version"]), str(row["need"]), int(row["round"])
            )
            if not command:
                continue
            unsure = not row["passed"] and (not row["verdict"] or row["verdict"] in UNSURE)
            tried = holding.Tried(
                int(row["last_call"]),
                shlex.split(command),
                None if unsure else bool(row["passed"]),
                str(row["verdict"] or ""),
                str(row["why"] or ""),
                "done",
            )
            found.append((tried.at_call, 1, tried))
        found.sort(key=lambda r: (r[0], r[1]))
        return [r[2] for r in found]

    def _need_command(self, version: int, need: str, round_n: int | None = None) -> str:
        """A need's command as `done` ran it in that round, its files following the part
        (mqucifer/print-shop#59), or as a version of the needs had it."""
        ran = self.folder / "rounds" / f"{round_n or 0:03}" / "followed.json"
        if round_n is not None and ran.is_file():
            with contextlib.suppress(ValueError, OSError):
                found = json.loads(ran.read_text(encoding="utf-8")).get(need)
                if found:
                    return str(found)
        kept = self.folder / "needs" / f"{version}.json"
        if not kept.is_file():
            return ""
        for entry in json.loads(kept.read_text(encoding="utf-8")):
            if entry.get("id") == need:
                return str((entry.get("check") or {}).get("command") or entry.get("command") or "")
        return ""

    def _present(self) -> set[str]:
        """Every file in `work/`, made folders and all: a check on `panes/` reads files that are
        there (mqucifer/print-shop#410)."""
        return {str(p) for p in paths.walk_plain(self.work)}

    def _holding(self) -> list[holding.Held]:
        """Each check whose failure is still open (`holding.py`)."""
        present = self._present()
        asides = [
            holding.Aside(int(a["at_call"]), (str(a["command"]), tuple(a["files"])), str(a["why"]))
            for a in self.state.asides
        ]
        return holding.failing(
            self._held_tries(),
            self._wanted(),
            present,
            self.state.part,
            self.state.part_at,
            asides,
            self._rulings(),
        )

    def _rulings(self) -> list[holding.Ruling]:
        return [
            holding.Ruling(list(r["argv"]), str(r["by"]), str(r["words"]), int(r["ask"]))
            for r in self.state.rulings
        ]

    def _gone_held(self) -> list[holding.Held]:
        """Each held check dropped as its files are gone that no stop has said yet
        (mqucifer/print-shop#410)."""
        present = self._present()
        asides = [
            holding.Aside(int(a["at_call"]), (str(a["command"]), tuple(a["files"])), str(a["why"]))
            for a in self.state.asides
        ]
        shown = [list(k) for k in self.state.gone_shown]
        return [
            h
            for h in holding.gone(self._held_tries(), self._wanted(), present, asides)
            if holding.key_of(h) not in shown
        ]

    def _gone_shown(self, gone: list[dict[str, Any]]) -> None:
        """The dropped checks a stop has just said, so the next doesn't say them again."""
        for one in gone:
            key = [one["command"], list(one["files"]), one["at_call"]]
            if key not in self.state.gone_shown:
                self.state.gone_shown.append(key)

    def set_aside(self, args: dict[str, Any]) -> Judged:
        """A failing check the model says doesn't apply, with its reason: out of the list until it
        fails again, and shown to the person at the next stop. A check a settled need runs is
        `done`'s to decide, so it can't be set aside."""
        why = str(args.get("why") or "").strip()
        if args.get("curves") is not None:
            return self._set_aside_curves(str(args["curves"]).strip(), why, args)
        if args.get("file") is not None:
            return self._set_aside_file(str(args["file"]).strip(), why, args.get("check"))
        try:
            argv = shlex.split(str(args.get("check") or ""))
        except ValueError as exc:
            return Judged("set_aside", "failed", f"`check` can't be read: {exc}", "not_a_command")
        check = nudge.check_of(argv)
        held = self._holding()
        mine = [h for h in held if h.check == check]
        # A need's own command is the need's; a try at other figures is held apart from it, and
        # a check named without figures is the part no need runs, where there's one
        # (mqucifer/print-shop#410).
        if len(mine) > 1:
            as_need = holding.own_need(argv, [w for h in mine for w in h.needs])
            mine = sorted(mine, key=lambda h: bool(h.needs) != as_need)
        if not why:
            reply = "`why` says why the check doesn't apply, for the person at the next stop."
            return Judged("set_aside", "failed", reply, "empty")
        if not mine:
            named = "; ".join(
                f"`{h.check[0]}{''.join(' ' + f for f in h.check[1])}`" for h in held
            )
            reply = (
                "That isn't a check whose latest try fails, by its command and files. "
                + (f"The checks that fail: {named}." if named else "No check fails now.")
            )
            return Judged("set_aside", "failed", reply, "not_failing")
        ruled = (
            RULED_ALREADY.format(said=holding.ruled_said(mine[0].ruled[-1]))
            if mine[0].ruled
            else ""
        )
        if mine[0].needs:
            named = ", ".join(f"`{w.need}`" for w in mine[0].needs)
            commands = "; ".join(f"`{w.command}`" for w in mine[0].needs)
            reply = (
                f"{named} runs this check as {commands}, every figure as given, so `done` "
                f"decides it, and it can't be set aside. {ruled or AT_THE_STOP}"
            )
            return Judged("set_aside", "failed", reply, "a_needs_check")
        own = ", ".join(f"`{c}`" for c in self.toolset.standing)
        # A given file is the "before" state only where the piece doesn't print it: a frame given
        # and printed as it is, named in `glass`, is the part.
        printed = {
            _plain_name(f) for one in glass_checks.load(self.state.glass) for f in one.files()
        }
        command = nudge.command_of(check)
        if command in self.toolset.standing and not all(
            _plain_name(f).startswith("references/") and _plain_name(f) not in printed
            for f in check[1]
        ):
            reply = (
                f"`{command}` is one of {self.toolset.title}'s own checks, which every piece of "
                f"this kind passes whatever the request's lines say: {own}. "
                "The harness runs them on every pane at `done` and at each stop, so they can't be "
                'set aside, whoever asked you to. On a given reference the piece doesn\'t print, '
                f'as the "before" state, one can. {ruled or AT_THE_STOP}'
            )
            return Judged("set_aside", "failed", reply, "standing")
        aside = {
            "at_call": self.session.requests,
            "round": self.state.round,
            "command": check[0],
            "files": list(check[1]),
            "tries": [one.at_call for one in mine[0].tries],
            "why": why,
            "shown_at": None,
        }
        self.state.asides.append(aside)
        self.ledger.set_aside(self.state.name, len(self.state.asides), aside)
        self.save()
        reply = (
            "Set aside: it isn't named in your replies until it fails again. The person at the "
            "next stop reads it, with your reason."
        )
        return Judged("set_aside", "ok", reply, detail={"set_aside": aside})

    def _set_aside_curves(self, name: str, why: str, args: dict[str, Any]) -> Judged:
        """A part file whose small flat faces aren't curves stored as strips, by the model's
        reason: `done` and the stops then pass it, and the next stop shows why
        (mqucifer/print-shop#59)."""
        if args.get("check") or args.get("file"):
            reply = "`set_aside` takes one of `check`, `file` and `curves`."
            return Judged("set_aside", "failed", reply, "both")
        if not why:
            reply = "`why` says why the file's small flat faces aren't curves, for the next stop."
            return Judged("set_aside", "failed", reply, "empty")
        plain = _plain_name(name)
        latest = self.ledger.rows(
            "SELECT passed, why FROM standing WHERE run=? AND check_name=? AND file=? "
            "ORDER BY id DESC LIMIT 1",
            self.state.name,
            glass_checks.CURVES,
            plain,
        )
        if not latest or latest[0]["passed"]:
            reply = (
                f"`{name}` hasn't failed the harness's reading of curves stored as strips, at "
                "`done` or a stop, so there's nothing to set aside."
            )
            return Judged("set_aside", "failed", reply, "not_failing")
        aside = {
            "at_call": self.session.requests,
            "round": self.state.round,
            "command": "info",
            "files": [plain],
            "tries": [],
            "why": why,
            "strips_file": plain,
            "shown_at": None,
        }
        self.state.asides = [a for a in self.state.asides if a.get("strips_file") != plain]
        self.state.asides.append(aside)
        self.ledger.set_aside(self.state.name, len(self.state.asides), aside)
        self.save()
        reply = (
            f"Set aside: `done` and the stops pass `{plain}`'s small flat faces with your reason, "
            "which the person at the next stop reads."
        )
        return Judged("set_aside", "ok", reply, detail={"set_aside": aside})

    def _set_aside_file(self, name: str, why: str, check: Any) -> Judged:
        """A part file the model says no need has to read, and why (mqucifer/print-shop#52): out
        of `done`'s refusal, and shown at the next stop."""
        if check:
            reply = "`set_aside` takes a `check` or a `file`, not both."
            return Judged("set_aside", "failed", reply, "both")
        if not why:
            reply = "`why` says why no need reads the file, for the person at the next stop."
            return Judged("set_aside", "failed", reply, "empty")
        plain = _plain_name(name)
        if plain not in {_plain_name(f) for f in self.state.part or []}:
            named = ", ".join(f"`{f}`" for f in self.state.part or []) or "none yet"
            reply = (
                f"`{name}` isn't a file of the part `done` last named ({named}): a `file` set "
                "aside is a part file no need reads."
            )
            return Judged("set_aside", "failed", reply, "not_in_part")
        if plain not in self._unread(self.state.part or []):
            reply = f"A need already reads `{name}`, so there's nothing to set aside."
            return Judged("set_aside", "failed", reply, "read")
        aside = {
            "at_call": self.session.requests,
            "round": self.state.round,
            "command": "",
            "files": [plain],
            "tries": [],
            "why": why,
            "unread_file": plain,
            "shown_at": None,
        }
        self.state.asides.append(aside)
        self.ledger.set_aside(self.state.name, len(self.state.asides), aside)
        self.save()
        reply = (
            f"Set aside: `done` no longer asks for a need to read `{plain}`. The person at the "
            "next stop reads your reason."
        )
        return Judged("set_aside", "ok", reply, detail={"set_aside": aside})

    def _asides_said(self) -> list[str]:
        """The checks set aside since the last stop, and the part files no need reads, for the
        person there."""
        shown = [a for a in self.state.asides if not a.get("shown_at")]
        if not shown:
            return []
        files = [a for a in shown if a.get("unread_file")]
        strips = [a for a in shown if a.get("strips_file")]
        shown = [a for a in shown if not a.get("unread_file") and not a.get("strips_file")]
        lines: list[str] = []
        if strips:
            lines += [
                "## Small flat faces the model says aren't curves stored as strips",
                "",
                f"Each file has {glass_checks.STRIPS_AT} or more flat faces under 1 mm across in "
                "runs, each turning a few degrees to the next, which is how a curve built from a "
                "polygon is stored. The model says why these aren't:",
                "",
                *[
                    f"- `{a['strips_file']}`, set aside at call {a['at_call']}: {a['why']}"
                    for a in strips
                ],
                "",
            ]
        if files:
            lines += [
                "## Part files no need reads, set aside by the model",
                "",
                "`thin` reads every file of the part; no need's check reads these.",
                "",
            ]
            lines += [
                f"- `{a['unread_file']}`, set aside at call {a['at_call']}: {a['why']}"
                for a in files
            ]
            lines.append("")
        if not shown:
            return lines
        lines += ["## Failing checks the model set aside", ""]
        for aside in shown:
            on = " ".join(aside["files"])
            calls = ", ".join(str(c) for c in aside["tries"])
            lines.append(
                f"- `{aside['command']} {on}`, failed at call {calls}, set aside at call "
                f"{aside['at_call']}: {aside['why']}"
            )
        return [*lines, ""]

    def _on_replaced(self, printed: list[str]) -> list[tuple[str, str, str, str]]:
        """Each bench need checked on a given reference that the part replaces, by its name: on
        `eval-through-1` the fit need ran on `references/frame.step` while the part was the
        model's changed `frame.step`. Each is its need, the reference, the part's file and its
        command. A check on the reference, as the "before" state, can still run: it isn't a
        need."""
        mine: dict[str, str] = {}
        for name in printed:
            plain = _plain_name(name)
            if not plain.startswith("references/"):
                mine.setdefault(Path(plain).name, plain)
        found = []
        for need in self._needs_now():
            if need.by != "bench":
                continue
            for name in need.files():
                plain = _plain_name(name)
                if plain.startswith("references/") and Path(plain).name in mine:
                    found.append((need.id, name, mine[Path(plain).name], need.command))
        return found

    def _unread(self, printed: list[str]) -> list[str]:
        """Each file of the part no need's check reads, beyond `thin`'s, and not set aside: on
        `eval-tip-2` the pane's fit need was `panes` on the frame, which builds its own pane and
        never opens `pane.step` (mqucifer/print-shop#52). A run from before toolsets carries on
        as it began."""
        if self.toolset.legacy:
            return []
        # `thin` reads every file whatever the needs say, so a need that runs it reads nothing more,
        # unless it asks for one body: on `eval-tip-2` `pane.step` was read by `thin` alone.
        read = {
            _plain_name(f)
            for n in self._needs_now()
            if n.by == "bench" and (n.argv()[:1] != ["thin"] or "--one-body" in n.argv())
            for f in n.files()
        }
        aside = {str(a["unread_file"]) for a in self.state.asides if a.get("unread_file")}
        found = []
        for name in printed:
            plain = _plain_name(name)
            if plain not in read and plain not in aside and plain not in found:
                found.append(plain)
        return found

    def _part_reading_said(self, draft: dict[str, Any]) -> list[str]:
        """Beside a question: needs on a reference the part replaces, and part files no need
        reads, as `done` would refuse them."""
        lines: list[str] = []
        replaced = draft.get("on_replaced") or []
        if replaced:
            lines += [
                "## Needs checked on a reference the part replaces",
                "",
                "A need is checked on the part. Where the part has its own copy of a given file, "
                "a check on the given one is the \"before\" state, not a need: `done` refuses "
                "these until the needs change, which takes `--reopen-needs`.",
                "",
                *[
                    f"- `{o['need']}`: `{o['file']}`, in `{o['command']}`, where the part has "
                    f"`{o['part_file']}`"
                    for o in replaced
                ],
                "",
            ]
        unread = draft.get("unread") or []
        if unread:
            lines += [
                "## Files no need reads",
                "",
                "`done` asks for each file of the part to be read by a need's check, beyond "
                "`thin`. These, on the sheet or in the part `done` last named, aren't: a need is "
                "added through `--reopen-needs`, or the model sets the file aside with its reason.",
                "",
                *[f"- `{name}`" for name in unread],
                "",
            ]
        return lines

    def _off_part(self, printed: list[str]) -> list[tuple[str, str, str]]:
        """Each bench need whose check names a file that's neither printed nor given: on
        `eval-tip-1` the fit need ran `clearance` on a pocket the model modelled, and passed while
        the frame had almost no lip at the tip. Each is its need, the file and its command."""
        kept = {_plain_name(name) for name in printed}
        found = []
        for need in self._needs_now():
            if need.by != "bench":
                continue
            for name in need.files():
                plain = _plain_name(name)
                if plain not in kept and not plain.startswith("references/"):
                    found.append((need.id, name, need.command))
        return found

    def _needs_refused_said(self) -> list[str]:
        """Each `needs` call refused since the last stop, for the person there: on `eval-tip-1`
        the model tried to move a need onto the frame, was refused, and its ask didn't say so."""
        if not self.state.needs_refused:
            return []
        lines = ["## `needs` calls refused since the last stop", ""]
        for one in self.state.needs_refused:
            lines.append(f"- call {one['at_call']}, refused ({one['why']}): {one['said']}")
            lines += [f"  - {change}" for change in one["changes"]]
        lines += [
            "",
            "If one of these should go ahead, `resume --reopen-needs` with the pick opens them.",
            "",
        ]
        return lines

    def _refused_needs(self, args: dict[str, Any], judged: Judged) -> Judged:
        """A `needs` call refused after the needs were first settled, kept for the next question:
        what it would have changed, need by need."""
        if not self.state.needs_version or args.get("try") is True:
            return judged
        settled = {n.id: n for n in self._needs()}
        sent = args.get("needs")
        if isinstance(sent, str):
            try:
                sent = json.loads(sent)
            except ValueError:
                sent = None
        changes: list[str] = []
        named: set[str] = set()
        for entry in sent if isinstance(sent, list) else []:
            if not isinstance(entry, dict):
                continue
            nid = str(entry.get("id"))
            named.add(nid)
            given = entry.get("check")
            check: dict[str, Any] = given if isinstance(given, dict) else {}
            command = str(check.get("command") or "").strip().removeprefix("bench ").strip()
            old = settled.get(nid)
            if old is None:
                changes.append(f"adds `{nid}`" + (f", checked by `{command}`" if command else ""))
            elif command and command != old.command:
                changes.append(f"`{nid}` from `{old.command}` to `{command}`")
        changes += [f"drops `{nid}`" for nid in settled if sent and nid not in named]
        first = judged.reply.splitlines()[0] if judged.reply else ""
        self.state.needs_refused.append(
            {
                "at_call": self.session.requests,
                "why": judged.why,
                "said": first[:300],
                "changes": changes or ["no check changed"],
            }
        )
        self.save()
        return judged

    def _asides_shown(self, where: str) -> None:
        for aside in self.state.asides:
            if not aside.get("shown_at"):
                aside["shown_at"] = where
        self.ledger.change(
            "UPDATE set_asides SET shown_at=? WHERE run=? AND shown_at IS NULL",
            where,
            self.state.name,
        )

    def questions(self, args: dict[str, Any]) -> Judged:
        if not self.state.needs_open:
            reply = (
                "The needs are settled, so this doesn't stop for the Sponsor. Form goes through "
                f"`ask`, and the rest is yours to decide. If you're stuck: {prompt.STUCK}"
            )
            return Judged("questions", "failed", reply, "needs_settled")
        text = args["questions"].strip()
        if not text:
            return Judged("questions", "failed", "`questions` is empty.", "empty")
        pictures = [str(p) for p in args.get("pictures") or []]
        shown: list[tuple[str, str]] = []
        for path in pictures:
            if Path(path).suffix.lower() not in (".png", ".jpg", ".jpeg"):
                reply = f"`pictures` are PNG or JPEG files you made, and `{path}` isn't one."
                return Judged("questions", "failed", reply, "not_a_picture")
            seen_picture = self.tools.call("read", {"path": path})
            if seen_picture.outcome != "ok":
                return Judged("questions", "failed", seen_picture.reply, seen_picture.why)
            shown += seen_picture.images
        self.state.questions += 1
        n = self.state.questions
        folder = self.folder / "questions"
        folder.mkdir(exist_ok=True)
        kept, said = self._question_pictures(n, pictures)
        lines = [text, ""]
        if kept:
            lines += ["## Pictures", "", *[f"- {path}" for path in kept], ""]
        (folder / f"{n}.md").write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
        self.ledger.question(self.state.name, n, text, self.session.requests)
        self.state.stop = {"kind": "questions", "n": n}
        self.state.needs_unsent = None
        self.state.said.append(f"You asked the Sponsor:\n\n{text}")
        self.save()
        # Who answers isn't known until they do: a stand-in's answers say so, and the reply
        # doesn't name the Sponsor before then (mqucifer/print-shop#59).
        reply = (
            "Your questions have gone out, to the Sponsor or someone standing in for them. The "
            "answers come in your next message, saying who gave them."
        )
        if said:
            reply += f" {said}"
        images = shown or [(f"questions/{n}/{Path(p).name}", self._b64(p)) for p in kept]
        return Judged(
            "questions",
            "ok",
            reply,
            images=images,
            detail={"pictures": len(kept)},
            ending=Ending("questions", {"n": n}),
        )

    def _b64(self, path: Path) -> str:
        return base64.b64encode(path.read_bytes()).decode()

    def _question_pictures(self, n: int, pictures: list[str]) -> tuple[list[Path], str]:
        """What goes with a question (mqucifer/print-shop#54): on `eval-choice-1` a question about
        a cell's size went with no picture, as the request gave only STEP files. The model's own
        pictures go as they are. With none, the harness draws a sheet of the given geometry, one
        row of every STEP or STL under `references/`, so the person sees what's asked about. It's
        what they see, and the model is shown it too."""
        folder = self.folder / "questions" / str(n)
        if pictures:
            folder.mkdir(parents=True, exist_ok=True)
            kept = []
            for path in pictures:
                target = folder / Path(path).name
                target.write_bytes(paths.read_bytes_inside(self.work, path))
                kept.append(target)
            return kept, "Your pictures went with them, as they are."
        given = sorted(
            str(found.relative_to(self.work))
            for found in (self.work / "references").glob("*")
            if found.is_file() and not found.is_symlink() and found.name.lower().endswith(GEOMETRY)
        )
        if not given:
            return [], ""
        out = f".pictures/questions-{n}"
        command = ["render", "--variant", f"given={','.join(given)}"]
        command += ["--views", *ASK_VIEWS, "--size", ASK_SIZE, "--renders-out", out]
        done = self.box.bench(command)
        record = recorded(done.output, self.work)
        sheets = [str(f) for f in (record or {}).get("files") or [] if str(f).endswith(".png")]
        if done.code != 0 or not sheets:
            return [], "The harness couldn't draw the given files, so they went with no picture."
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / "given-sheet.png"
        target.write_bytes(paths.read_bytes_inside(self.work, sheets[-1]))
        named = ", ".join(f"`{name}`" for name in given)
        return [target], f"With them went the harness's sheet of the given files, above: {named}."

    def needs(self, args: dict[str, Any]) -> Judged:
        """The needs, settled or tried. One refused once they were first settled goes beside the
        next question, so a person sees what the model tried to change."""
        judged = self._settle(args)
        if judged.outcome == "failed":
            return self._refused_needs(args, judged)
        return judged

    def _settle(self, args: dict[str, Any]) -> Judged:
        if not self.state.needs_open:
            reply = (
                "The needs are settled: they're what your work is checked against, so they don't "
                f"change from here. If one can't be met or its check is wrong: {prompt.STUCK} "
                "This refusal, with what it would have changed, goes beside your next question, "
                "so the person there sees it."
            )
            return Judged("needs", "failed", reply, "needs_settled")
        trying = args.get("try") is True
        unmarked = None if trying else self._facts_unmarked("needs")
        if unmarked is not None:
            return unmarked
        form = self._form()
        if form is not None and not trying and not self.state.breakdowns:
            reply = (
                "The needs weren't taken: write down how it's built with `breakdown` first, the "
                "parts, what holds or connects what, and what the look rests on. The needs come "
                "from that."
            )
            return Judged("needs", "failed", reply, "no_breakdown")
        request = (self.folder / "request.md").read_text(encoding="utf-8")
        found, wrong = needs.read(
            args["needs"],
            "\n".join([request, *self.state.said]),
            "\n".join(self.state.notes),
            self.toolset,
            picks=self._picks_said(),
            keep=trying,
        )
        if trying:
            # A try reads each check that can be run, beside any mistake: 38 of the 106 `needs`
            # refused for a mistake were tries, refused before a check was read
            # (mqucifer/print-shop#93).
            return self._try_needs(found, wrong)
        if not wrong and not trying:
            wrong = needs.numbers_wrong(found) + needs.verdicts_wrong(found)
            wrong += needs.echoes_wrong(found)
            wrong += needs.unjudged_wrong(found, self._judged_of)
        if not wrong and form is not None and not trying:
            wrong = forms.held(found, form) + figures.wrong(found, form)
            wrong += figures.echoed(found, form)
            wrong += self._fixed_kept(found)
        if found and not trying:
            # A note's reopening answered need by need, and no overlap with a given part taken
            # as right without a person's yes (mqucifer/print-shop#79): said with any other miss,
            # so one refusal names all of it.
            marks = self._against_note(args.get("against_note"), found)
            bought = stuck.overlaps(found, self.state.overlaps)
            # A hold is read on the slide, never by eye (mqucifer/print-shop#86), between two of
            # the model's own parts too (mqucifer/print-shop#90).
            on_hold = holds.eye_on_hold(
                found,
                self._holds(found),
                self._lines(),
                self._mine(),
                sorted(self._references()),
            )
            if wrong:
                wrong += marks + bought + on_hold
            elif marks or bought:
                reply, why = stuck.refused(marks, bought + on_hold)
                return Judged("needs", "failed", reply, why)
            elif on_hold:
                said = "\n".join(f"- {w}" for w in on_hold)
                reply = f"The needs weren't taken:\n{said}"
                return Judged("needs", "failed", reply, "eye_on_hold")
        if not wrong:
            wrong = self._usable(found)
        if wrong:
            said = "\n".join(f"- {w}" for w in wrong)
            return Judged("needs", "failed", f"The needs weren't taken:\n{said}", "misses")
        why_changed = args.get("why_changed") or {}
        declared = glass_checks.load(self.state.glass)
        swaps, refused = self._swaps(
            self._needs_now(declared), [needs.on_part(n, declared)[0] for n in found], why_changed
        )
        if refused:
            said = "\n".join(f"- {w}" for w in refused)
            reply = (
                f"The needs weren't taken:\n{said}\nA need is what the work is checked against, "
                "so one whose check fails can't be swapped for one that passes without a reason a "
                "person will read: give it in `why_changed`, by the old need's id. The swap is "
                "shown at the next stop, beside both checks. The reason is asked for before what "
                "takes its place is read, so give one whether or not that passes. A pick's "
                "fix-first whose rule names the need, or whose words name a file its new check "
                "reads in place of the old one's, is a reason already."
            )
            return Judged("needs", "failed", reply, "swapped_failing")
        self.state.needs = needs.dump(found)
        self.state.needs_open = False
        # The reopening is answered: a later opening, as a "none" pick's, says its own.
        self.state.reopen_said = None
        self.state.needs_version += 1
        version = self.state.needs_version
        for swap in swaps:
            self.ledger.swapped(self.state.name, version, self.session.requests, swap)
        self.state.swaps += [{**swap, "version": version} for swap in swaps]
        text = json.dumps([n.plain() for n in found], indent=1) + "\n"
        (self.folder / "needs").mkdir(exist_ok=True)
        (self.folder / "needs" / f"{version}.json").write_text(text, encoding="utf-8")
        _write_atomic(self.folder / "needs.json", text)
        paths.write_inside(self.work, "record/needs.json", text)
        self.ledger.needs_accepted(self.state.name, version, found, self.session.requests)
        self.ledger.needs_marked(self.state.name, version, found)
        self._needs_described(found)
        self.state.fixed_open = None
        self.state.reopened = None
        self.state.needs_unsent = None
        if self.state.stage == "intake":
            self.state.stage = "rounds"
            self._start_round()
        self.save()
        reply = f"The needs are settled. Round {self.state.round} starts now."
        # Read failing, or not read as its reason was given (mqucifer/print-shop#494).
        yours = [swap for swap in swaps if not swap.get("fault")]
        if yours:
            named = ", ".join(f"`{swap['need']}`" for swap in yours)
            reply += (
                f" {named} changed with your reason, its old check failing or not read again: "
                "the person at the next stop sees both checks and your reason. `done` reads the "
                "new checks."
            )
        theirs = [swap for swap in swaps if swap.get("fault")]
        if theirs:
            named = ", ".join(f"`{swap['need']}` (`{swap['fault']}`)" for swap in theirs)
            reply += (
                f" {named} changed as the pick's fix-first names, its old check failing or not "
                "read again: its words are the reason, and the person at the next stop sees "
                "both checks beside them. `done` reads the new checks."
            )
        return Judged("needs", "ok", reply)

    def _picks_said(self) -> str:
        """Each pick's reason and fix-first, as written in its `pick.json`: what a need with
        `source` `pick` quotes (mqucifer/print-shop#54)."""
        said = []
        for path in sorted((self.folder / "asks").glob("*/pick.json")):
            with contextlib.suppress(ValueError, OSError):
                found = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(found, dict):
                    said += [str(found.get("reason") or ""), faults.quoted(found.get("fix_first"))]
        return "\n".join(one for one in said if one.strip())

    def _fixed_kept(self, found: list[Need]) -> list[str]:
        """Each fixed need settled before, kept as it was: its check, its words and its mark. Only
        the Sponsor changes one, with a note (`_reopen`)."""
        if self.state.fixed_open:
            return []
        # Its files and pane count follow the part, so a list of the part's own files in their
        # roles is the same check (mqucifer/print-shop#59); its figures aren't.
        declared = glass_checks.load(self.state.glass)
        kept = {n.id: needs.on_part(n, declared)[0] for n in found}
        wrong = []
        for old in self._needs_now(declared):
            new = kept.get(old.id)
            if not old.fixed or (
                new is not None
                and new.fixed
                and _same_check(old, new)
                and new.quote == old.quote
                and new.covers == old.covers
                and new.figure == old.figure
            ):
                continue
            check = needs.check_said(old)
            wrong.append(
                f"`{old.id}` is fixed, a non-negotiable of the request, and changes only by the "
                f"Sponsor, through `resume --reopen-needs` with their note. Send it as it was: "
                f"`{check}`" + (f" ({old.limit()})" if old.by == "bench" else "")
            )
        return wrong

    def _against_note(self, marks: Any, found: list[Need]) -> list[str]:
        """Each settled need a note reopened that `against_note` leaves unmarked, or marks against
        what this list sends (mqucifer/print-shop#79). Kept is its check and words as they were,
        each need's files following the part as `glass` declares it."""
        reopened = self.state.reopened
        if not reopened:
            return []
        ids = set(reopened["needs"])
        declared = glass_checks.load(self.state.glass)

        def same(old: Need, new: Need) -> bool:
            was, now = needs.on_part(old, declared)[0], needs.on_part(new, declared)[0]
            return _same_check(was, now) and " ".join(old.what.split()) == " ".join(
                new.what.split()
            )

        return stuck.unmarked(marks, [n for n in self._needs() if n.id in ids], found, same)

    def _read_now(self, found: list[Need]) -> list[Reading]:
        """Each bench need's check against the files as they stand, on a copy, with no clean run
        first: what a check says of what's there now. A command read before on files of the
        same hashes, every one the copy holds, is judged from that answer and says the call it
        was read at (mqucifer/print-shop#482), and whether that was before the resume
        (mqucifer/print-shop#492)."""
        if not found:
            return []
        with self._now() as (scratch, again):
            kept = scratch / ".kept"
            return [judge.read_need(self.box, n, scratch, kept, again) for n in found]

    def _read_free(self, found: list[Need]) -> dict[str, Reading]:
        """Each bench need's reading on the files as they stand where it costs no bench call, by
        its id: a file it names isn't there, or its command was read on the same files."""
        if not found:
            return {}
        with self._now() as (scratch, again):
            kept = scratch / ".kept"
            read = [judge.read_free(self.box, n, scratch, kept, again) for n in found]
        return {n.id: r for n, r in zip(found, read, strict=True) if r is not None}

    @contextlib.contextmanager
    def _now(self) -> Iterator[tuple[Path, judge.Again]]:
        """A copy of the files as they stand, as a clean run starts from, and the run's answers
        to read it from, by the hash of every file the copy holds; taken away after. A new
        answer is kept in the run's folder too (`judge.ANSWERS`)."""
        scratch = self.folder / f".now-{uuid.uuid4().hex[:12]}"
        try:
            paths.copy_plain(self.work, scratch, skip_made=True)
            yield scratch, judge.Again(
                self._answers,
                paths.folder_hash(scratch),
                self.session.requests,
                self.folder / judge.ANSWERS,
            )
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

    def _swaps(
        self, old: list[Need], new: list[Need], why_changed: dict[str, Any]
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """Each bench need changed or dropped while its check fails on the files as they stand,
        where what takes its place passes or there's nothing: on `cup-1` `capture` was swapped
        for `clearance`, and `pause` pointed at a file with no pockets, so both passed. Each
        needs its reason, and what's refused says which.

        The reason is asked for before what takes its place is read (mqucifer/print-shop#482):
        on an assembly each replacement is a whole-assembly `load`, read for hours only to learn
        the set was refused. Where the open pick's fix-first names the change, its words are the
        reason, recorded as the fix-first's: a person wrote it.

        One that has its reason isn't read at all, old check or new, where that costs a bench call
        (mqucifer/print-shop#494): the reading could only decide whether to ask for the reason
        it already has. On an assembly run a note dropped the whole-assembly `load` needs, each
        with its reason, and `needs` read each old one for up to an hour to learn it failed. It's
        recorded as a swap with its last reading on these files where there is one, or
        `NOT_READ`, and shown at the next stop beside both checks; `done` reads the new ones as
        always. An old check read free that passes is no swap, and a new one read free that fails
        too weakens nothing, as before."""
        kept = {n.id: n for n in new}
        changed = [
            n for n in old if n.by == "bench" and not (n.id in kept and _same_check(n, kept[n.id]))
        ]
        if not changed:
            return [], []
        ids = {n.id for n in old} | set(kept)
        reasons: dict[str, tuple[str, faults.Fault | None]] = {}
        for need in changed:
            given = str(why_changed.get(need.id) or "").strip()
            fault = None if given else self._fix_first_naming(need, kept.get(need.id), ids)
            if given:
                reasons[need.id] = (given, None)
            elif fault is not None:
                reasons[need.id] = (faults.as_reason(fault), fault)
        # One with no reason is read, as it may need one (mqucifer/print-shop#483).
        unreasoned = [n for n in changed if n.id not in reasons]
        read = zip(unreasoned, self._read_now(unreasoned), strict=True)
        failing = [(n, r) for n, r in read if not r.passed]
        # What takes the place of one with no reason is read only where that costs no bench call:
        # a file it names isn't there yet, or it was read on the same files. Where it fails too,
        # nothing was weakened, as before; anything else is refused unread.
        benched = [kept[n.id] for n, _ in failing if n.id in kept and kept[n.id].by == "bench"]
        free = self._read_free(benched)
        refused: list[str] = []
        for need, reading in failing:
            after = free.get(need.id)
            if after is not None and not after.passed:
                continue
            passes = after is not None
            refused.append(
                f"`{need.id}`'s check, `{need.command}` ({need.limit()}), fails on your files "
                f"as they stand: {reading.why}. This set {_swap_what(kept.get(need.id), passes)}"
            )
        if refused:
            return [], refused
        reasoned = [n for n in changed if n.id in reasons]
        was = self._read_free(reasoned)
        replacing = [kept[n.id] for n in reasoned if n.id in kept and kept[n.id].by == "bench"]
        now = self._read_free(replacing)
        swaps: list[dict[str, Any]] = []
        for need in reasoned:
            instead = kept.get(need.id)
            last, after = was.get(need.id), now.get(need.id)
            if last is not None and last.passed:
                # Its old check passes, so nothing that failed was changed.
                continue
            if after is not None and not after.passed:
                # What takes its place fails too, so nothing was weakened to pass.
                continue
            reason, fault = reasons[need.id]
            swap: dict[str, Any] = {
                "need": need.id,
                "old": need.plain(),
                "old_reading": last.why if last is not None else NOT_READ,
                "new": instead.plain() if instead else None,
                "new_reading": after.why if after is not None else None,
                "reason": reason,
                "what": _swap_what(instead, passes=after is not None),
            }
            if last is None:
                swap["unread"] = True
            if fault is not None:
                swap.update(fault=fault.id, ask=fault.ask, by=fault.by)
            swaps.append(swap)
        return swaps, []

    def _fix_first_naming(
        self, need: Need, instead: Need | None, ids: set[str]
    ) -> faults.Fault | None:
        """The standing fault of a pick's fix-first that names this change: its rule names the
        need, or its words name a file the new check reads and the old one didn't
        (mqucifer/print-shop#482). On an assembly run the stand-in's fix-first moved the assembly
        file, asking for each need on the new one, and `needs` was refused for wanting that said
        again.

        A file both checks read isn't the change: "thicken `lid.step`" is no reason to loosen
        the check on `lid.step`, however its path is spelt (`./lid.step`, `parts/../lid.step`).
        And a fault's file counts only where its rule names this need or no need of `ids`: a
        fault for another need excuses nothing here by naming a file."""
        was = set(_check_files(need))
        files = [f for f in _check_files(instead) if f not in was] if instead is not None else []
        for one in self._faults():
            if not one.stands:
                continue
            if faults.names(one.rule, need.id):
                return one
            if any(faults.names(one.rule, other) for other in ids):
                continue
            said = _files_said(" ".join((one.fault, one.at, one.rule)))
            if any(_file_named(said, f) for f in files):
                return one
        return None

    def _swaps_said(self) -> list[str]:
        """The needs swapped while their check failed, or with a reason before it was read again
        (mqucifer/print-shop#494), for the person at a stop."""
        if not self.state.swaps:
            return []
        lines = ["## Needs changed while their old check failed, or with a reason", ""]
        for swap in self.state.swaps:
            old = swap["old"]
            new = swap.get("new")
            lines.append(f"- **{swap['need']}** (needs version {swap['version']}):")
            if swap.get("unread"):
                lines.append(f"  - was `{old.get('command')}`, {swap['old_reading']}")
            else:
                lines.append(f"  - was `{old.get('command')}`, which read: {swap['old_reading']}")
            if new:
                check = needs.check_said(Need(**new))
                then = f", which read: {swap['new_reading']}" if swap.get("new_reading") else ""
                lines.append(f"  - is now `{check}`{then}")
            else:
                lines.append("  - is now gone")
            lines.append(f"  - {faults.whose_reason(swap)}")
        return [*lines, ""]

    def _try_needs(self, found: list[Need], wrong: list[str] | None = None) -> Judged:
        """Each bench check against the files as they stand, settling nothing. The first real run
        guessed a number's name, since a check that's wrong once settled would stop the run for a
        person. It runs on a copy, with no clean run first, so it says only that a check works.

        Where the needs have mistakes (`wrong`), it's still refused as settling them would be,
        naming each, and each check that can be run is read beside them, so a try is never spent
        on nothing (mqucifer/print-shop#93). Only a check whose command can't be run is left out:
        one that doesn't parse, names no bench command of this run's, or the bench's own parser
        can't read."""
        wrong = list(wrong or [])
        runnable = [n for n in found if needs.readable(n, self.toolset)]
        unusable = self._unusable(runnable)
        wrong += [said for _, said in unusable]
        if any(need is None for need, _ in unusable):
            runnable = []
        ran = [n for n in runnable if all(n is not need for need, _ in unusable)]
        # A path the answer never has is wrong with or without a file (mqucifer/print-shop#66).
        paths_wrong = needs.numbers_wrong(ran)
        readings: list[dict[str, Any]] = []
        # Read under names of the harness's own: a need's id is a file's name in the scratch copy,
        # and a mistaken one is no name to trust.
        read = iter(self._read_now([replace(n, id=f"try-{k}") for k, n in enumerate(ran)]))
        lines: list[str] = []
        for need in found:
            if need.by == "eye":
                lines.append(f"- {need.id}: for the Sponsor's eye, so there's nothing to read.")
                continue
            if need.by == needs.BED:
                if need.file and need.side in needs.SIDES:
                    lines.append(
                        f"- {need.id}: checked at `done`, against `on_bed`: it has to give "
                        f'{{"{need.file}": "{need.side}"}}.'
                    )
                else:
                    lines.append(f"- {need.id}: checked at `done`, against `on_bed`.")
                continue
            if not any(need is one for one in ran):
                lines.append(f"- {need.id}: not run, as its check can't be run as it stands.")
                continue
            reading = next(read)
            mark = "would pass" if reading.passed else "WOULDN'T PASS"
            lines.append(f"- {need.id}, {mark}: {reading.why}. Limit: {need.limit()}.")
            readings.append(
                {
                    "need": need.id,
                    "command": need.command,
                    "passed": reading.passed,
                    "why": reading.why,
                    "exit": reading.exit,
                    "verdict": reading.verdict,
                    "value": reading.value,
                    "numbers": (reading.record or {}).get("numbers"),
                }
            )
        detail: dict[str, Any] = {"tried": True, "readings": readings}
        if wrong:
            mistakes = "\n".join(f"- {w}" for w in wrong)
            head = [
                f"Nothing is settled, and the needs as sent wouldn't be taken:\n{mistakes}",
                "Each check that can be run, against your files as they stand:"
                if ran
                else "No check can be run as it stands, so none was read:",
            ]
            detail["wrong"] = wrong
        else:
            head = ["Nothing is settled. Each check, against your files as they stand:"]
        lines = head + lines
        if paths_wrong:
            lines.append("Settling these would be refused, file or no file:")
            lines += [f"- {w}" for w in paths_wrong]
            detail["paths_wrong"] = paths_wrong
        if wrong:
            return Judged("needs", "failed", "\n".join(lines), "misses", detail=detail)
        return Judged("needs", "ok", "\n".join(lines), detail=detail)

    def _judged_of(self, path: str) -> dict[str, bool] | None:
        """Each part of the assembly file at `path` in the run's work, and whether `load`
        judges it: a TPU part never is (mqucifer/print-shop#524). None where it can't be read
        yet; the need is judged by `load`'s own `numbers.judged` then."""
        from print_shop.bench import assembly
        from print_shop.bench.report import NoAnswer

        try:
            read = assembly.read(str(self.work / path))
        except (NoAnswer, OSError, ValueError):
            return None
        return {p.name: p.material.judged for p in read.parts}

    def _usable(self, found: list[Need]) -> list[str]:
        """Whether each bench need's command can be read at all, by the bench's own parser."""
        return [said for _, said in self._unusable(found)]

    def _unusable(self, found: list[Need]) -> list[tuple[Need | None, str]]:
        """Each bench need whose command the bench's own parser can't read, and why; with no need,
        where the parser itself couldn't be asked."""
        benched = [n for n in found if n.by == "bench"]
        if not benched:
            return []
        args = [json.dumps(n.argv()) for n in benched]
        done = self.box.helper("usage", args)
        for line in reversed(done.output.splitlines()):
            if line.startswith(usage_module.MARK):
                said = json.loads(line[len(usage_module.MARK) :])
                return [
                    (n, f"the need {n.id!r}: the bench can't read `{n.command}`: {w}")
                    for n, w in zip(benched, said, strict=True)
                    if w
                ]
        return [(None, f"the commands couldn't be read: exit {done.code}: {done.output[-400:]}")]

    def _start_round(self) -> None:
        self.state.round += 1
        n = self.state.round
        folder = self.folder / "rounds" / f"{n:03}"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "start.json").write_text(json.dumps(paths.texts(self.work)), encoding="utf-8")
        failing = [k for k, v in self.state.last_readings.items() if not v["passed"]]
        self.ledger.round_started(
            self.state.name,
            n,
            self.session.requests + 1,
            self.state.needs_version,
            paths.snapshot(self.work),
            failing,
        )

    def _tweak_part(self, part: list[str]) -> Judged | None:
        """A tweak keeps the approved part's files, each held to its approved copy outside the
        regions: `done` naming others is refused before anything runs."""
        tweak = self.state.tweak
        if tweak is None or set(part) == set(tweak["before"]):
            return None
        approved = list(tweak["before"])
        left = [f"`{f}`" for f in approved if f not in part]
        added = [f"`{f}`" for f in part if f not in approved]
        reply = (
            "Nothing was checked: a tweak keeps the approved part's files, "
            f"{', '.join(f'`{f}`' for f in approved)}, each held to its approved copy outside "
            "the regions."
        )
        if left:
            reply += f" This `done` leaves out {', '.join(left)}."
        if added:
            reply += f" It names {', '.join(added)}, which wasn't approved."
        return Judged("done", "failed", reply, "tweak_files")

    def _tweak_check(self, folder: Path) -> tweaks.Check | None:
        """The open tweak's part of this round's `done`, kept in the round's `tweak/`."""
        if self.state.tweak is None:
            return None
        placing = getattr(self.box, "placing", None)
        return tweaks.Check(self.state.tweak, self.folder, folder / "tweak", ASK_VIEWS, placing)

    def _done(self, args: dict[str, Any]) -> Judged:
        if not self.state.needs:
            reply = "There are no needs yet, so there's nothing to check it against: `needs` first."
            return Judged("done", "failed", reply, "no_needs")
        unmarked = self._facts_unmarked("done")
        if unmarked is not None:
            return unmarked
        open_stop = self._open_stop()
        if open_stop is not None:
            reply = (
                f"`done` waits for the stop `{open_stop.id}`, {open_stop.text}: until its `ask` "
                f'has a pick, nothing is handed over. Show it with `ask`, `"stop": '
                f'"{open_stop.id}"`. Writing, running and the bench are open meanwhile.'
            )
            return Judged("done", "failed", reply, "stop_open")
        missing = self.tools._existing("done", args, "script")
        if missing is not None:
            return missing
        if paths.in_scratch(_plain_name(str(args["script"]))):
            return Judged("done", "failed", _scratch_refused("script", args["script"]), "scratch")
        # An assembly run names its assembly file in `part`, placing only given parts
        # (`assembled.py`, mqucifer/print-shop#310). A run that names none reads as before.
        taken = self._assembly_named(args["part"])
        if isinstance(taken, Judged):
            return taken
        assembly, named = taken
        rows = self._part(named) if named or assembly is None else []
        if isinstance(rows, Judged):
            return rows
        given: assembled.Checked | None = None
        if assembly is not None:
            given = self._assembly_checked(self.work, assembly)
            if given.wrong:
                return Judged("done", "failed", given.refused(), _assembly_why(given))
            if len(given.given) < assembled.FEWEST:
                return Judged("done", "failed", given.too_few(), "assembly_too_few")
        self.state.assembly = assembly
        part = list(dict.fromkeys(name for row in rows for name in row["files"]))
        tweak_wrong = self._tweak_part(part)
        if tweak_wrong is not None:
            return tweak_wrong
        self.state.part, self.state.part_at = part, self.session.requests
        looks = self._looks(args.get("looks"), part, "done")
        if isinstance(looks, Judged):
            return looks
        groups = self._groups(args.get("groups"), part)
        if isinstance(groups, Judged):
            return groups
        on_bed = _on_bed(args.get("on_bed"), part)
        if isinstance(on_bed, str):
            return Judged("done", "failed", on_bed, "not_on_bed")
        # A need on the side a file prints on, against `on_bed`, before anything runs
        # (mqucifer/print-shop#73): it's the side the run gives, not its word elsewhere.
        beds = [needs.bed_reading(n, on_bed, part) for n in self._needs() if n.by == needs.BED]
        bed_unmet = [one for one in beds if not one.passed]
        if bed_unmet:
            return Judged("done", "failed", _bed_unmet_refused(bed_unmet), "bed_need_unmet")
        fix_shape, closing = str(args["fix_shape"]).strip(), str(args["closing"]).strip()
        if not fix_shape or not closing:
            reply = "`fix_shape` and `closing` each take your own words, and one is empty."
            return Judged("done", "failed", reply, "empty")
        # The frames and panes' shape first, every fault at once, and nothing run: a flush pane
        # where it sits prints as its laid file, so which files `on_bed` names follows from it
        # (mqucifer/print-shop#395).
        shaped = self._glass_shape(args.get("glass"), part, "done")
        if isinstance(shaped, Judged):
            return shaped
        # Every printed file's side is named, unless the request leaves it to the refinement pass
        # (mqucifer/print-shop#192): a refinement pass printed a lid skirt-down as `done` named
        # no side for it.
        unnamed = self._no_bed_side(part, on_bed, shaped)
        if unnamed:
            reply = self._no_bed_side_refused(unnamed, shaped)
            return Judged("done", "failed", reply, "no_bed_side")
        # Files printed as one object lie on one side, and none is of `glass`
        # (mqucifer/print-shop#531).
        together_wrong = _together_wrong(groups, on_bed, shaped)
        if together_wrong:
            return Judged("done", "failed", together_wrong, "not_together")
        # Each fault named to fix first has the way taken said, before anything runs: the next
        # stop shows it beside the fault (mqucifer/print-shop#175).
        ways_wrong = self._ways_taken("done", args.get("ways"))
        if ways_wrong is not None:
            return ways_wrong
        waiting = faults.unsaid(self._faults())
        if waiting:
            return Judged("done", "failed", faults.unsaid_refused(waiting), "fault_way_unsaid")
        # The frames and panes first: a settled need's files and counts follow them
        # (mqucifer/print-shop#59), so what's off the part is read against the part as it is.
        declared = self._glass_borne(shaped, "done") if self.toolset.standing else shaped
        off = self._off_part(part)
        if off:
            reply = _off_part_refused(off, self._seated_off(off, part, shaped))
            return Judged("done", "failed", reply, "need_off_part")
        replaced = self._on_replaced(part)
        if replaced:
            return Judged("done", "failed", _on_replaced_refused(replaced), "need_on_replaced")
        unread = self._unread(part)
        if unread:
            return Judged("done", "failed", _unread_refused(unread), "part_unread")
        if isinstance(declared, Judged):
            return declared
        glass = declared
        stale = self._stale(part)
        if stale:
            # A description of the part as it was: sent again or said to hold before anything is
            # checked (mqucifer/print-shop#53).
            self.ledger.stale_found(self.state.name, self.session.requests, "done", stale)
            self.save()
            said = {"stale": [one.plain() for one in stale]}
            return Judged(
                "done", "failed", descriptions.refused(stale), "descriptions_stale", detail=said
            )
        # Kept once nothing more refuses this `done`: an ask reads its files with these
        # (mqucifer/print-shop#531).
        together = [g["together"] for g in groups if g.get("together")]
        self.state.together = together
        script = str(args["script"])
        n = self.state.round
        folder = self.folder / "rounds" / f"{n:03}"
        shutil.rmtree(folder / "judged", ignore_errors=True)
        wanted = self._needs_now(glass)
        followed = self._followed_said(glass)
        unplaced = self._unplaced(glass)
        (folder / "followed.json").write_text(
            json.dumps({n.id: n.command for n in wanted if n.by == "bench"}, indent=1),
            encoding="utf-8",
        )
        # A tweak's part is held to the approved one outside its regions first, and a bench
        # need whose files didn't change keeps its reading (mqucifer/print-shop#451).
        tweak_check = self._tweak_check(folder)
        # After a given part's re-approval, what doesn't touch it keeps its reading from the
        # round read before (mqucifer/print-shop#452).
        reread = self._reread(assembly) if tweak_check is None else None
        judgement = judge.check(
            self.box,
            self.work,
            script,
            wanted,
            self.state.picks,
            folder,
            part,
            on_bed,
            asks=self.folder / "asks",
            tweak=tweak_check,
            keep=reread,
        )
        # The assembly as the clean run left it: placing the given parts, unchanged.
        if assembly is not None:
            judged = folder / "judged"
            if paths.inside(judged, assembly) is None or not (judged / assembly).is_file():
                judgement.part_missing.append(assembly)
                given = None
            else:
                given = self._assembly_checked(judged, assembly)
        assembly_wrong = given.refused() if given is not None and given.wrong else ""
        placed_read: list[judge.Standing] = []
        if judgement.met and given is not None and not given.wrong:
            placed_read = self._placed_read(
                given, folder / "judged", folder / "standing", reread
            )
            for one in placed_read:
                self._stood(one, "done", folder / "judged")
        standing: list[judge.Standing] = []
        panes_read: list[judge.Standing] = []
        strips: list[judge.Standing] = []
        faces: list[judge.Standing] = []
        overlap: dict[str, Any] = {}
        clashes: list[str] = []
        if judgement.met:
            # Whatever the needs say: every file to be printed, and what's printed together.
            judged = folder / "judged"
            standing = judge.printable(self.box, part, judged, folder / "standing")
            for one in standing:
                self._stood(one, "done", judged)
            # The kind's own: `light`, `capture` and `pause` on every pane (`standing.py`).
            ran = list(zip(wanted, judgement.readings, strict=True))
            panes_read = glass_checks.check(
                self.box, glass, judged, folder / "standing", ran, self.state.glass_lips
            )
            for one in panes_read:
                self._stood(one, "done", judged)
            # Curves stored as flat strips, beside `thin` (mqucifer/print-shop#59).
            strips = self._curves(part, judged, folder / "standing")
            for one in strips:
                self._stood(one, "done", judged)
            # Each file's downward faces as it lies on the bed, beside `thin`
            # (mqucifer/print-shop#147).
            faces = self._downward(part, judged, folder / "standing", on_bed, together)
            for one in faces:
                self._stood(one, "done", judged)
            # An assembly run that made nothing has no printed files to read together. A flush
            # pane where it sits isn't printed, and a flush frame's group prints as its plates
            # (mqucifer/print-shop#421).
            plated = plates(groups, part, glass)
            overlap = self._overlap(judged, part, plated) if part else {}
            clashes = _clashes(plated, overlap)
            (folder / "standing.json").write_text(
                json.dumps(
                    {
                        "printable": [one.plain() for one in standing],
                        "glass": [one.plain() for one in panes_read],
                        "curves": [one.plain() for one in strips],
                        "downward": [{**one.plain(), "numbers": one.numbers} for one in faces],
                        "overlap": overlap,
                        "clashes": clashes,
                        **({"placed": [one.plain() for one in placed_read]} if given else {}),
                    },
                    indent=1,
                ),
                encoding="utf-8",
            )
        met = (
            judgement.met
            and not assembly_wrong
            and not any(one.failed for one in placed_read)
            and not clashes
            and not any(one.failed for one in standing)
            and not any(one.failed for one in panes_read)
            and not any(one.failed for one in strips)
            and not any(one.failed for one in faces)
        )
        # Each fault a fix-first named, where its rule names a bench check: read again on what
        # the clean run left, whichever way it was fixed, and it stands until that passes
        # (mqucifer/print-shop#175). Nothing reads whether a suggestion was followed.
        named_faults = self._faults()
        faults_read = [one for one in named_faults if one.command and not one.passed]
        for fault in faults_read:
            if judgement.code != 0:
                faults.unread(fault, "the script didn't finish from a clean start", n)
            else:
                kept = folder / "faults"
                reading = judge.read_need(self.box, fault.need(), folder / "judged", kept)
                faults.took_reading(fault, reading, "done", n)
        if faults_read:
            self.state.faults = faults.dump(named_faults)
            (folder / "faults.json").write_text(
                json.dumps([one.plain() for one in faults_read], indent=1), encoding="utf-8"
            )
            self.session._record(
                "faults_read",
                round=n,
                at_call=self.session.requests,
                faults=[
                    {"id": one.id, "command": one.command, **(one.read or {})}
                    for one in faults_read
                ],
            )
        faults_standing = [one for one in faults_read if not one.passed]
        only_faults = met and bool(faults_standing)
        met = met and not faults_standing
        # Each joint of the skeleton's that the run's parts make, read with the hardware the
        # skeleton gives it by `fit-bed`, as an assembly run reads it (`joints.py`,
        # mqucifer/print-shop#450). A run given no skeleton reads none; an assembly run's parts
        # are given, each read in its own run.
        skeleton: joints.Read | None = None
        if met and given is None and not self.toolset.legacy:
            skeleton = self._joints_read(folder)
        joints_failed = skeleton is not None and skeleton.failed
        met = met and not joints_failed
        # Once everything else has passed, before the stop for approval is asked: each held
        # part's way on, and what bends on the way (`end_checks.py`, mqucifer/print-shop#150).
        ends: list[end_checks.Checked] = []
        ends_unread: list[str] = []
        accepted = self._end_accepted()
        if met:
            ends, ends_unread = self._end_checks(
                part, folder / "judged", folder / "end", on_bed, glass, panes_read
            )
            for one in end_checks.standing(ends, list(accepted)):
                self._stood(one, "done", folder / "judged")
            if ends or ends_unread:
                (folder / "end.json").write_text(
                    json.dumps(
                        {
                            "ways": [one.plain() for one in ends],
                            "unread": ends_unread,
                            "accepted": accepted,
                        },
                        indent=1,
                    ),
                    encoding="utf-8",
                )
        end_failed = any(one.fails(list(accepted)) for one in ends)
        met = met and not end_failed
        # An assembly run's steps: the order its parts go together in, each step's way on read
        # against what's in place by then (`steps.py`, mqucifer/print-shop#434). A step that
        # doesn't go on is never in it, and where no order works the run is sent back, as for
        # any check that doesn't pass.
        order: assembly_steps.Order | None = None
        if met and given is not None:
            judged = folder / "judged"
            # Each given part's layers as its print pose records them, never the model's word.
            approved = [(one.file, one.approved_in) for one in given.given]
            poses = assembly_steps.print_poses(approved, judged, self.ledger)
            order = assembly_steps.find(
                self.box,
                judged,
                folder / "steps",
                given.assembly,
                poses,
                self._steps_kept(reread, judged),
            )
            if reread is not None:
                reread.kept_steps = order.kept
            (folder / "steps.json").write_text(
                json.dumps(order.plain(), indent=1), encoding="utf-8"
            )
            self._stood(
                judge.Standing(
                    assembly_steps.CHECK,
                    given.assembly,
                    "the order of steps",
                    order.status == assembly_steps.WORKS,
                    order.status == assembly_steps.UNSURE,
                    order.status,
                    " ".join(assembly_steps.said(order)[:1])[:600],
                    {"readings": order.readings, "steps": len(order.steps)},
                ),
                "done",
                judged,
            )
        steps_failed = order is not None and order.status == assembly_steps.SENT_BACK
        met = met and not steps_failed
        # A part taken by an approval withdrawn since, pinned or not, placed or not, leaves the
        # round unmet, naming it: the same parts `approve` refuses (mqucifer/print-shop#452).
        withdrawn_parts = by_approval.withdrawn(self.ledger, self.state.by_approval)
        met = met and not withdrawn_parts
        files = paths.snapshot(self.work)
        diff = self._diff(folder)
        (folder / "diff.patch").write_text(diff, encoding="utf-8")
        for need, reading in zip(wanted, judgement.readings, strict=True):
            self.ledger.reading(self.state.name, n, need, reading)
        self.ledger.round_ended(
            self.state.name,
            n,
            self.session.requests,
            script,
            diff,
            files,
            judgement.code,
            judgement.seconds,
            met,
            fix_shape,
            part,
            rows,
            closing,
            judgement.left,
        )
        # Against the scenario's right answer, if it was started with one: mqucifer/print-shop#67.
        scores.after_round(self.ledger, self.folder)
        if given is not None or assembly_wrong:
            self.ledger.assembly_read(
                self.state.name,
                n,
                at_call=self.session.requests,
                assembly=assembly,
                assembly_sha=given.assembly_sha if given else None,
                given=[one.plain() for one in given.given] if given else [],
                placed=[one.plain() for one in placed_read] if placed_read else None,
                made=part,
                met=met,
                steps=order.plain() if order is not None else None,
            )
        reply = self._said_of(judgement, wanted, met, standing, clashes)
        if tweak_check is not None:
            reply += "\n\n" + "\n".join(tweaks.said(tweak_check, wanted, judgement.readings))
        reread_said = self._reread_said(reread, folder)
        if reread_said:
            reply += "\n\n" + "\n".join(reread_said)
        if assembly_wrong:
            reply += "\n" + assembly_wrong
        elif given is not None and judgement.met:
            others = sorted(self._references())
            reply += "\n" + "\n".join(_assembly_said(given, placed_read, others))
            if order is not None:
                said_steps = [f"{assembly_steps.HEADING}:", *assembly_steps.said(order)]
                if steps_failed:
                    said_steps.append(assembly_steps.SENT_BACK_SAID)
                reply += "\n" + "\n".join(said_steps)
        if steps_failed:
            reply = reply.replace(OWN_CHECKS_DIDNT, assembly_steps.DIDNT)
        if withdrawn_parts:
            reply = reply.replace(OWN_CHECKS_DIDNT, by_approval.WITHDRAWN_DIDNT)
            reply += "\n\n" + "\n".join(by_approval.withdrawn_said(withdrawn_parts))
        if joints_failed and skeleton is not None:
            reply = reply.replace(OWN_CHECKS_DIDNT, skeleton.didnt)
        if skeleton is not None:
            reply += "\n" + "\n".join([f"{joints.HEADING}:", *joints.said(skeleton)])
        if only_faults:
            reply = reply.replace(OWN_CHECKS_DIDNT, "and a fault named to fix first still stands.")
        if faults_read:
            reply += "\n" + "\n".join(faults.at_done(faults_read))
        if followed:
            reply += "\n" + "\n".join([FOLLOWED, *followed])
        if unplaced:
            reply += "\n" + "\n".join([placing.AT_STOP, *unplaced])
        if panes_read:
            reply += "\n" + "\n".join(
                [glass_checks.HEADING, *glass_checks.said(panes_read, self.state.glass_lips)]
            )
        if any(not one.passed for one in strips):
            reply += "\n" + "\n".join([glass_checks.CURVES_HEADING, *glass_checks.said(strips)])
        if faces:
            reply += "\n" + "\n".join([f"{downward.HEADING}:", *downward.said(faces)])
        if (ends or ends_unread) and not end_failed:
            said_ends = end_checks.said(ends, ends_unread, accepted)
            reply += "\n" + "\n".join([f"{end_checks.HEADING}:", *said_ends])
        held = self._holding()
        if held:
            # Whatever the needs read: a check that failed and hasn't passed since (`holding.py`).
            reply += f"\n\n{holding.said(held)}"
        self._remember(judgement)
        unchanged = files == self.state.last_files
        self.state.unchanged = self.state.unchanged + 1 if unchanged else 0
        self.state.last_files = files
        self._write_record()
        detail: dict[str, Any] = {"round": n, "met": met, "code": judgement.code}
        if judgement.outside is not None:
            detail["outside"] = {
                "held": judgement.outside_held,
                "refused": tweak_check.outside.refused()
                if tweak_check is not None and tweak_check.outside is not None
                else [],
            }
        if faults_standing:
            detail["faults_standing"] = [one.id for one in faults_standing]
        if joints_failed and skeleton is not None:
            detail["joints"] = {
                "skeleton": skeleton.skeleton,
                "failing": [one.id for one in skeleton.joints if one.status == joints.DOESNT],
                "unnamed": skeleton.unnamed,
                "refused": skeleton.refused,
            }
        if withdrawn_parts:
            detail["withdrawn"] = sorted(withdrawn_parts)
        if held:
            detail["held"] = holding.plain(held)
        if met:
            delivered = {
                "groups": groups,
                "looks": looks,
                "on_bed": on_bed,
                "standing": standing,
                "glass": panes_read,
                "curves": strips,
                "downward": faces,
                "overlap": overlap,
                "held": held,
                "end": (ends, ends_unread),
                "unplaced": unplaced,
                "assembly": given,
                "placed": placed_read,
                "steps": order,
                "joints": skeleton,
                "tweak": tweak_check,
                "reread": reread_said,
            }
            self.state.end_sent = None
            # Read whole again from here on: the re-approval's readings went to the stop.
            self.state.reread = None
            self.state.reapproved_lines = {}
            return self._stop_for_approval(
                rows, folder, judgement, wanted, closing, reply, detail, delivered
            )
        if end_failed:
            return self._end_sent_back(reply, detail, ends, on_bed)
        return self._next_round(reply, detail)

    def _steps_failing(self) -> list[str]:
        """The latest `done`'s order of an assembly's steps, where it sent the run back: at the
        top of an ask's question, so a person sees it (mqucifer/print-shop#434)."""
        kept = sorted((self.folder / "rounds").glob("*/steps.json"))
        if not kept:
            return []
        try:
            read = json.loads(kept[-1].read_text(encoding="utf-8"))
        except ValueError:
            return []
        if read.get("status") != assembly_steps.SENT_BACK:
            return []
        heading = f"## {assembly_steps.HEADING}: as the last `done` read it, it doesn't pass"
        return [heading, "", *[str(line) for line in read.get("said") or []], ""]

    def _joints_read(self, folder: Path) -> joints.Read | None:
        """The skeleton's joints the run's parts make, each read by `fit-bed` on what the clean
        run left, kept as the round's `joints.json` and each a `standing` row; None where the
        run was given no skeleton (`joints.py`, mqucifer/print-shop#450)."""
        judged = folder / "judged"
        named = placing.named_assemblies(self._bench_rows())
        request = (self.folder / "request.md").read_text(encoding="utf-8")
        found = joints.read(
            self.box,
            judged,
            folder / "joints",
            named,
            part=list(self.state.part or []),
            assigned=joints.given_this_run(request, self._breakdown_latest()),
            # A furniture run's, by its toolset: an enclosure has `fit-bed` too, and isn't
            # built to a skeleton (mqucifer/print-shop#512).
            expected=self.toolset is toolsets.FURNITURE,
            given=self.state.given or {},
        )
        if found is None:
            return None
        for one in joints.standing(found):
            self._stood(one, "done", judged)
        (folder / "joints.json").write_text(json.dumps(found.plain(), indent=1), encoding="utf-8")
        return found

    def _end_accepted(self) -> dict[str, dict[str, Any]]:
        """Each failing pair of files a person accepted at an ask that showed the end checks."""
        return {str(one["key"]): one for one in self.state.end_accepted}

    def _end_checks(
        self,
        part: list[str],
        where: Path,
        kept: Path,
        on_bed: dict[str, str] | None = None,
        glass: list[glass_checks.Glass] | None = None,
        panes_read: list[judge.Standing] | None = None,
    ) -> tuple[list[end_checks.Checked], list[str]]:
        """Each held part's way on and what bends on the way, read on the files in `where`, and
        each held part whose way on couldn't be read (`end_checks.py`,
        mqucifer/print-shop#150). The holds are the run's own (`holds.py`), and a run from
        before the request's form carries on as it began. A stained-glass pane's way in is read
        at the pause, by the run's own `pause` in `panes_read` (mqucifer/print-shop#424)."""
        if self.toolset.legacy:
            return [], []
        held = self._holds()
        if not held:
            return [], []
        rows = [
            dict(row)
            for row in self.ledger.rows(
                "SELECT at_call, argv FROM bench_calls WHERE run=? ORDER BY id", self.state.name
            )
        ]
        present = [p.as_posix() for p in paths.walk_plain(where)]
        found, unread = end_checks.ways(held, self._needs_now(), rows, present, part)
        if glass is None:
            glass = glass_checks.load(self.state.glass)
        # The cut is from the harness's own `pause` at `glass`'s figures, never a need's at
        # figures of its own: where `done`'s readings have none for a frame, it's read here.
        own, to_read = end_checks.own_pauses(found, glass, panes_read or [])
        if to_read:
            only = (glass_checks.INSERT,)
            own += glass_checks.check(self.box, to_read, where, kept / "pause", only=only)
        found, paused = end_checks.at_pause(found, glass, own)
        return end_checks.read(self.box, found, on_bed or {}, where, kept), unread + paused

    def _end_sent_back(
        self,
        reply: str,
        detail: dict[str, Any],
        ends: list[end_checks.Checked],
        on_bed: dict[str, str],
    ) -> Judged:
        """The end checks didn't pass: a lesson for each failing place not yet written, a
        candidate by the harness with the readings as its evidence; the send-back, the
        harness's own note and decision, `by: "harness"`; and the next round, in a conversation
        `drive` starts again from the record (mqucifer/print-shop#150). The stop for approval
        isn't asked."""
        accepted = list(self._end_accepted())
        n, at = self.state.round, self.session.requests
        failing: list[str] = []
        kept: list[int] = []
        for one in ends:
            for place in one.failing(accepted):
                pair = end_checks.key(one.way, place)
                failing.append(pair)
                named = f"{pair}: {place.status}"
                if named not in self.state.end_lessons:
                    text, shape = end_checks.lesson(self.state.name, one.way, place)
                    keys = [{"command": "fit-on", "verdict": one.verdict}]
                    if place.command:
                        keys.append({"command": "bend", "verdict": place.verdict})
                    self.state.end_lessons[named] = lessons.write(
                        self.ledger,
                        self.state.name,
                        written_by=lessons.HARNESS,
                        fix_shape=shape,
                        kind="verify",
                        text=text,
                        held={
                            "calls": [at],
                            "readings": [],
                            "end_checks": end_checks.evidence(one.way, one, place),
                        },
                        routes=("model",),
                        at_call=at,
                        keys=keys,
                    )
                kept.append(self.state.end_lessons[named])
        failing = list(dict.fromkeys(failing))
        kept = sorted(set(kept))
        note = end_checks.note(ends, accepted, kept)
        decision = self.ledger.decided(self.state.name, None, SENT_BACK, end_checks.BY, note)
        self.state.end_sent = {
            "on_bed": on_bed,
            "round": n,
            "at_call": at,
            "note": note,
            "failing": failing,
            "lessons": kept,
            "decision": decision,
        }
        said = {"by": end_checks.BY, "round": n, "decision": decision, "lessons": kept}
        self.session._record("end_checks", at_call=at, failing=failing, **said)
        detail["end_checks"] = {"sent_back": True, "failing": failing, **said}
        judged = self._next_round(f"{reply}\n\n{note}", detail)
        if judged.ending is None:
            judged.ending = Ending(SENT_BACK, said)
        return judged

    def _curves(self, files: list[str], where: Path, kept: Path) -> list[judge.Standing]:
        """Each file's curves, if it has any, built as curves: `info`'s small flat faces as a
        standing check, unless the model set the file aside with its reason
        (mqucifer/print-shop#59). A run from before toolsets carries on as it began."""
        if self.toolset.legacy:
            return []
        asides = {
            str(a["strips_file"]): str(a["why"]) for a in self.state.asides if a.get("strips_file")
        }
        return glass_checks.curves(self.box, files, where, kept, asides)

    def _downward(
        self,
        files: list[str],
        where: Path,
        kept: Path,
        on_bed: dict[str, str] | None = None,
        together: list[dict[str, str]] | None = None,
    ) -> list[judge.Standing]:
        """Each printed file's downward faces, as it lies on the side its bed need or `on_bed`
        names, by the print loop's own overhang reading (`downward.py`,
        mqucifer/print-shop#147), the files `together` declares printed as one object read
        together (mqucifer/print-shop#531). A run from before the request's form carries on as
        it began."""
        if self.toolset.legacy:
            return []
        wanted = self._needs_now()
        request = (self.folder / "request.md").read_text(encoding="utf-8")
        plain = downward.unsupported(request, wanted, files)
        # An assembly's part lies on a side square to its `layers`, the one `fit-bed` laid it on
        # (mqucifer/print-shop#192); -z only where nothing says, and each reading says which.
        rows = self._bench_rows()
        layered = print_sides.layered(self.work, print_sides.named_assemblies(rows))
        fitted = print_sides.fitted(rows)
        laid = downward.laid_on(
            files,
            wanted,
            on_bed,
            {f: (p.layers, p.assembly) for f, p in layered.items()},
            {f: (one.side, one.at_call) for f, one in fitted.items()},
        )
        return downward.read(
            self.box,
            files,
            {name: side for name, (side, _) in laid.items()},
            where,
            kept,
            plain,
            glass_checks.load(self.state.glass),
            {name: said for name, (_, said) in laid.items()},
            together,
        )

    def _no_bed_side(
        self, part: list[str], on_bed: dict[str, str], glass: list[glass_checks.Glass]
    ) -> list[str]:
        """Each printed file of `part` that `on_bed` names no side for: none where the request
        leaves the side to the refinement pass, or the run is from before the request's form."""
        if self._form() is None:
            return []
        request = (self.folder / "request.md").read_text(encoding="utf-8")
        if print_sides.left_to_the_pass(request):
            return []
        # A flush pane where it sits isn't printed: it prints as its laid file, which `on_bed`
        # names (mqucifer/print-shop#293), read from the declaration once its shape is right.
        sits = glass_checks.prints_as(glass)
        return [
            name
            for name in part
            if name not in on_bed
            and name not in sits
            and not name.startswith("references/")
            and Path(name).suffix.lower() in GEOMETRY
        ]

    def _no_bed_side_refused(self, unnamed: list[str], glass: list[glass_checks.Glass]) -> str:
        """`done`'s refusal of a printed file with no side: what an assembly and `fit-bed` say of
        it, and to read what its first layer lies on and bridges before choosing. With a flush
        frame, each pane where it sits is said as the laid file it prints as, needing no side,
        and the whole form is shown (mqucifer/print-shop#395)."""
        rows = self._bench_rows()
        layered = print_sides.layered(self.work, print_sides.named_assemblies(rows))
        laid = downward.laid_on(
            unnamed,
            [],
            None,
            {f: (p.layers, p.assembly) for f, p in layered.items()},
            {f: (one.side, one.at_call) for f, one in print_sides.fitted(rows).items()},
        )
        said = print_sides.no_side_said(unnamed, laid)
        sits = glass_checks.prints_as(glass)
        if not sits:
            return said
        lines = [
            f"- `{pane}`: prints as `{one}`, so it needs no side of its own."
            for pane, one in sits.items()
        ]
        heading = "A flush pane where it sits is of the part and checked as it is:"
        return "\n".join([said, heading, *lines, glass_checks.FLUSH_FORM])

    def _seated_off(
        self, off: list[tuple[str, str, str]], part: list[str], glass: list[glass_checks.Glass]
    ) -> dict[str, str]:
        """Each file a need reads off the part that's a flush pane where it sits, by the laid file
        it prints as: as `glass` declares it now or last, or as `pieces build --flush` names a
        laid file of the part beside it (mqucifer/print-shop#395)."""
        known = {
            **glass_checks.prints_as(glass_checks.load(self.state.glass)),
            **glass_checks.prints_as(glass),
        }
        found: dict[str, str] = {}
        for _, name, _ in off:
            plain = _plain_name(name)
            beside = glass_checks.laid_beside(plain)
            if plain in known:
                found[plain] = known[plain]
            elif beside in part:
                found[plain] = beside
        return found

    def _unplaced(self, declared: list[glass_checks.Glass]) -> list[str]:
        """What a stop says of each frame `glass` declares that's read against a given file
        where no assembly file places it, or places it without its panes
        (mqucifer/print-shop#201): the bench needs' readings, and the model's own."""
        if not declared or self.toolset.legacy:
            return []
        rows = self._bench_rows()
        commands: list[str | list[str]] = [
            n.command for n in self._needs_now(declared) if n.by == "bench"
        ]
        commands += [argv for _, argv, _ in rows]
        frames = [(one.frame, [*one.panes, *one.others]) for one in declared]
        return placing.unplaced(frames, commands, self.work, placing.of_run(self.work, rows))

    def _placed_argv(self, argv: list[str], where: Path) -> list[str]:
        """A bench command as the harness runs it: with `--placed` and the run's assembly file
        where it reads a given file beside a part the assembly places (`placing.py`)."""
        if not placing.wanted(argv):
            return argv
        found = placing.of_run(self.work, self._bench_rows()).argv(argv, where)
        # An assembly run's own assembly file places given parts alone, so a reading of the given
        # parts it places reads them placed (mqucifer/print-shop#310).
        state = getattr(self, "state", None)
        assembly = state.assembly if state is not None else None
        if found != argv or not assembly or not (where / assembly).is_file():
            return found
        if set(placing.named(argv)) & placing.placed_by(where, assembly):
            return [*argv, placing.FLAG, assembly]
        return argv

    def _bench_rows(self) -> list[tuple[int, list[str], dict[str, Any] | None]]:
        """Every bench call of this run, oldest first: its call, its argv and its numbers."""
        return [
            (int(r["at_call"]), json.loads(r["argv"]), json.loads(r["numbers"] or "null"))
            for r in self.ledger.rows(
                "SELECT at_call, argv, numbers FROM bench_calls WHERE run=? ORDER BY id",
                self.state.name,
            )
        ]

    def _layers_against_fit_bed(self) -> list[dict[str, Any]]:
        """Each part of an assembly `load` read at this call whose `layers` aren't the axis
        `fit-bed` last laid its file on (mqucifer/print-shop#192). A run read every strain
        against the wrong layers until a stand-in caught it."""
        rows = self._bench_rows()
        now = self.session.requests
        loaded = [
            arg
            for at_call, argv, _ in rows
            if at_call == now and argv and argv[0] == "load"
            for arg in argv[1:2]
        ]
        if not loaded:
            return []
        parts = [p for one in loaded for p in print_sides.parts_of(self.work, one)]
        return print_sides.against(parts, print_sides.fitted(rows))

    def _stood(self, one: judge.Standing, stop: str, where: Path, ask: int | None = None) -> None:
        sha = None
        if paths.inside(where, one.file) is not None and (where / one.file).is_file():
            sha = paths.content_hash(one.file, paths.read_bytes_inside(where, one.file))
        self.ledger.stood(
            self.state.name,
            round=self.state.round,
            at_call=self.session.requests,
            stop=stop,
            ask=ask,
            check=one.check,
            file=one.file,
            command=one.command,
            passed=one.passed,
            unsure=one.unsure,
            verdict=one.verdict,
            why=one.why,
            numbers=one.numbers,
            file_sha=sha,
        )

    def _overlap(
        self, where: Path, files: list[str], plated: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Each file's box, and each pair on one plate that takes the same space, read in a fresh
        container given time by its pairs. A flush pane where it sits isn't read: it isn't
        printed, and lies inside its frame's box."""
        read = [f for f in files if any(f in plate["files"] for plate in plated)]
        together = json.dumps([plate["files"] for plate in plated])
        done = self.box.helper(
            "overlap",
            [*read, f"{overlap_module.PLATES}{together}"],
            timeout=overlap_seconds(self.limits.command_seconds, plated),
            where=where,
        )
        for line in reversed(done.output.splitlines()):
            if line.startswith(overlap_module.MARK):
                found: dict[str, Any] = json.loads(line[len(overlap_module.MARK) :])
                return found
        return {"error": f"exit {done.code}: {done.output[-400:]}", "files": {}, "pairs": []}

    def _looks(
        self, given: Any, allowed: list[str], tool: str
    ) -> dict[str, dict[str, str]] | Judged:
        """Each file's colour and short label, as the model gives them: what sheets draw, and
        what the delivered folder names each file by."""
        shape = (
            '`looks` gives files their colour and a short label: {"pane_1.step": {"colour": '
            '"blue", "label": "cup"}}.'
        )
        if not given:
            return {}
        if not isinstance(given, dict):
            return Judged(tool, "failed", shape, "not_a_look")
        if tool == "ask" and not allowed and any(not self._given(str(n)) for n in given):
            # A sheet of pictures alone draws no file of the part, so it has none to colour
            # (mqucifer/print-shop#191). A given file is said and let by, as before
            # (mqucifer/print-shop#54).
            reply = (
                "`looks` colours the files a sheet draws, or a given file under `references/`, "
                "and this one draws none of yours, only your pictures: leave `looks` out, or "
                "show the files as `variants`."
            )
            return Judged(tool, "failed", reply, "not_a_look")
        found: dict[str, dict[str, str]] = {}
        for name, look in given.items():
            if name not in allowed and not self._given(name):
                named = ", ".join(f"`{f}`" for f in allowed) or "none"
                reply = (
                    f"`looks` names `{name}`, which isn't one of the files here ({named}), or a "
                    f"given file under `references/`. {shape}"
                )
                return Judged(tool, "failed", reply, "not_a_look")
            if not isinstance(look, dict) or not set(look) <= {"colour", "label"}:
                return Judged(tool, "failed", shape, "not_a_look")
            colour = str(look.get("colour") or "").strip()
            label = str(look.get("label") or "").strip()
            try:
                colours_module.parse(colours_module.argument(name, colour, label))
            except colours_module.NotAColour as exc:
                return Judged(tool, "failed", f"`{name}`: {exc}. {shape}", "not_a_look")
            found[name] = {"colour": colour, "label": label}
        return found

    def _made_geometry(self) -> list[str]:
        """The STEP and STL files the model made, as they stand: what a refusal's example
        names, so it can be sent as it is."""
        return sorted(
            str(name)
            for name in paths.walk_plain(self.work, skip_made=True)
            if name.suffix.lower() in GEOMETRY and not str(name).startswith("references/")
        )

    def _given(self, name: str) -> bool:
        """A file the run was given, under `references/`: `looks` may name one (on
        `eval-through-1` a plan's `looks` naming the given frame was refused, and on
        `eval-light-3` a `done`'s naming the given panes, mqucifer/print-shop#54)."""
        found = paths.inside(self.work, name)
        return name.startswith("references/") and found is not None and found.is_file()

    def _groups(self, given: Any, part: list[str]) -> list[dict[str, Any]] | Judged:
        """The ways the part is printed, each with its own files. A file of `part` in no group
        is in every group, as the panes are."""
        shape = (
            '`groups` are the ways to print it, each {"name": <short, no spaces>, "files": [...]} '
            'with files of `part`: [{"name": "two-parts", "files": ["frame_base.step", '
            '"cap.step"], "about": "how it prints"}, {"name": "one-frame", "files": '
            '["frame.step"], "about": "with a pause at 4.2 mm"}]. Files of `part` in no group are '
            "printed with every group."
        )
        if not given:
            return [{"name": "part", "about": "", "files": list(part)}]
        if not isinstance(given, list):
            return Judged("done", "failed", shape, "not_a_group")
        groups: list[dict[str, Any]] = []
        for entry in given:
            if not isinstance(entry, dict) or not {"name", "files"} <= set(entry) <= {
                "name",
                "files",
                "about",
                "together",
            }:
                return Judged("done", "failed", shape, "not_a_group")
            name, files = str(entry["name"]), entry["files"]
            if not VARIANT.fullmatch(name) or name in [g["name"] for g in groups]:
                plain = NOT_IN_A_NAME.sub("-", name).strip("-")[:24] or "one"
                why = "two groups have it" if VARIANT.fullmatch(name) else (
                    f"a group's name is short, of letters, digits, `-` or `_`, with no spaces, "
                    f"such as `{plain}`"
                )
                reply = f"`{name}` won't do as a group's name: {why}. {shape}"
                return Judged("done", "failed", reply, "not_a_group")
            if not (isinstance(files, list) and files and all(isinstance(f, str) for f in files)):
                return Judged("done", "failed", shape, "not_a_group")
            outside = [f for f in files if f not in part]
            if outside:
                reply = f"The group `{name}` names `{outside[0]}`, which isn't in `part`. {shape}"
                return Judged("done", "failed", reply, "not_a_group")
            request = (self.folder / "request.md").read_text(encoding="utf-8")
            together = _together(entry.get("together"), name, files, request)
            if isinstance(together, str):
                return Judged("done", "failed", f"{together} {TOGETHER_SHAPE}", "not_together")
            groups.append(
                {
                    "name": name,
                    "about": str(entry.get("about") or ""),
                    "files": files,
                    **({"together": together} if together else {}),
                }
            )
        return groups

    def _assembly_run_by(self) -> str | None:
        """Why this is an assembly run, or None for a part run: marked by whoever started it or a
        person at a resume (mqucifer/print-shop#310); the request's `## Kind` naming an assembly;
        or its latest breakdown naming only given parts, two or more, so nothing of the run's own
        to print (mqucifer/print-shop#365)."""
        if self.state.assembly_run:
            return "marked"
        if self.state.kind and ASSEMBLY_KIND in self.state.kind.split("-"):
            return "kind"
        breakdown = self._breakdown_latest() or {}
        names = [
            str(part["name"])
            for part in breakdown.get("parts") or []
            if isinstance(part, dict) and part.get("name")
        ]
        given = holds.given_names(breakdown, self._references())
        if len(names) >= assembled.FEWEST and all(name in given for name in names):
            return "breakdown"
        return None

    def _assembly_named(self, given: Any) -> tuple[str | None, Any] | Judged:
        """The assembly file `part` names, if it names one, and the rest of `part`: the files
        the run made, each read as a print (mqucifer/print-shop#310). Only an assembly run's
        (`_assembly_run_by`): any other run's `part` is passed on as it was given, and read as
        it always was."""
        if not isinstance(given, list) or self._assembly_run_by() is None:
            return None, given
        found = [e for e in given if isinstance(e, str) and assembled.is_assembly(e)]
        if not found:
            return None, given
        if len(found) > 1:
            named = ", ".join(f"`{f}`" for f in found)
            reply = (
                f"`part` names {named}: an assembly run names one assembly file, which places "
                "every given part it puts together."
            )
            return Judged("done", "failed", reply, "assembly_twice")
        name = _plain_name(found[0])
        if paths.inside(self.work, name) is None or "," in name:
            reply = "Only files inside your directory, and never through a link."
            return Judged("done", "failed", reply, "outside")
        if paths.in_scratch(name):
            return Judged("done", "failed", _scratch_refused("part", found[0]), "scratch")
        return name, [e for e in given if e is not found[0]]

    def _assembly_checked(self, where: Path, assembly: str) -> assembled.Checked:
        """The assembly file in `where`, read against each given file's hash: the start's, or
        the latest a person stated in the request or a note."""
        request = (self.folder / "request.md").read_text(encoding="utf-8")
        # Each re-approval taken, its hash held after the notes kept before it
        # (mqucifer/print-shop#452).
        taken = [
            (
                int(one["after_notes"]),
                assembled.Stated(
                    one["file"],
                    one["now"]["sha"],
                    f"{assembled.REAPPROVAL} at call {one['at_call']}",
                    f"approval {one['now']['approval']} of `{one['now']['run']}`, where it was "
                    f"approval {one['was']['approval']}: {one['what']}",
                    one["now"]["run"],
                ),
            )
            for one in self.state.reapprovals
        ]
        said = assembled.stated(request, list(self.state.notes), taken)
        return assembled.check(
            where, assembly, self.state.given, said, self.state.facts, self.state.by_approval
        )

    def _placed_read(
        self,
        given: assembled.Checked,
        judged: Path,
        kept: Path,
        reread: by_approval.Reread | None = None,
    ) -> list[judge.Standing]:
        """The harness's own reading of the given parts as placed: `clearance` on every pair,
        with `--placed`, so nothing passes into anything, and which pairs touch
        (mqucifer/print-shop#310). One file placed alone has no pair to read. After a part's
        re-approval, only the pairs with a changed part are read, and the others kept from the
        round read before (mqucifer/print-shop#452)."""
        files = given.files()
        if len(files) < 2:
            return []
        argv = ["clearance", *files, placing.FLAG, given.assembly]
        before = self._placed_before(reread, judged, argv)
        if before is not None and reread is not None:
            argv = by_approval.pairs_argv(argv, reread.changed)
        need = Need(
            "placed-" + NOT_IN_A_NAME.sub("_", given.assembly)[:60],
            "nothing placed passes into anything",
            "derived",
            "bench",
            command=shlex.join(argv),
            verdicts=["CLEAR", "TOUCHING"],
        )
        if before is not None and reread is not None and not reread.changed:
            # No given part's bytes changed: nothing to read again.
            reading = Reading(need.id, "bench", True, "kept", 0, str(before[0]), None, "", {})
            numbers = reread.pairs({}, before[1])
        else:
            reading = judge.read_need(self.box, need, judged, kept)
            numbers = dict((reading.record or {}).get("numbers") or {})
            if before is not None and reread is not None:
                numbers = reread.pairs(numbers, before[1])
        into, unsure, contacts = assembled.placed_reading(numbers)
        if into:
            why = "; ".join(into)
        elif unsure:
            why = "can't be told: " + "; ".join(unsure)
        elif not numbers.get("pairs"):
            why = f"not read: {reading.why}"
        else:
            why = "nothing passes into anything" + (
                f"; {'; '.join(contacts)}" if contacts else "; no two parts touch"
            )
        return [
            judge.Standing(
                assembled.CHECK,
                given.assembly,
                need.command,
                not into and not unsure and bool(numbers.get("pairs")),
                not into and bool(unsure),
                reading.verdict,
                why,
                {"contacts": contacts, "into": into, "unsure": unsure},
            )
        ]

    def _placed_before(
        self, reread: by_approval.Reread | None, judged: Path, argv: list[str]
    ) -> tuple[str, dict[str, Any]] | None:
        """The round read before's placed reading, its verdict and numbers, where this `done`
        keeps what doesn't touch a part approved again: the same command, read passing."""
        if reread is None or not reread.read(judged):
            return None
        name = "placed-" + NOT_IN_A_NAME.sub("_", argv[-1])[:60]
        kept = reread.folder / "standing" / f"{name}.json"
        stood = reread.folder / "standing.json"
        if not kept.is_file() or not stood.is_file():
            return None
        record = json.loads(kept.read_text(encoding="utf-8"))
        placed = json.loads(stood.read_text(encoding="utf-8")).get("placed") or []
        if not any(one.get("command") == shlex.join(argv) and one.get("passed") for one in placed):
            return None
        return str(record.get("verdict") or ""), dict(record.get("numbers") or {})

    def _reread(self, assembly: str | None) -> by_approval.Reread | None:
        """While a re-approval is open, the round read before it, to keep what this `done`
        doesn't touch (mqucifer/print-shop#452)."""
        open_one = self.state.reread
        if open_one is None or assembly is None:
            return None
        base = int(open_one["base"])
        found = self.ledger.rows(
            "SELECT assembly, assembly_sha, given FROM assemblies WHERE run=? AND round=?",
            self.state.name,
            base,
        )
        if not found:
            return None
        reread = by_approval.Reread.of(self.folder / "rounds", base, dict(found[0]))
        reread.named = assembly
        return reread

    def _steps_kept(
        self, reread: by_approval.Reread | None, judged: Path
    ) -> list[dict[str, Any]] | None:
        """The round read before's step readings, for those that touch no changed part."""
        if reread is None or not reread.read(judged):
            return None
        kept = reread.folder / "steps.json"
        if not kept.is_file():
            return None
        read = json.loads(kept.read_text(encoding="utf-8"))
        # Every reading the round took, and each it kept itself, as each step's.
        steps = read.get("steps") or []
        reads = [*(read.get("reads") or []), *[r for one in steps for r in one["reads"]]]
        return [
            {**one, "kept_from": one.get("kept_from") or reread.base, "changed": reread.changed}
            for one in reads
        ]

    def _reread_said(self, reread: by_approval.Reread | None, folder: Path) -> list[str]:
        """What `done` says of a re-approval it read for, kept with the round."""
        if reread is None or self.state.reread is None:
            return []
        first = int(self.state.reread.get("first") or 0)
        changes = self.state.reapprovals[first:]
        (folder / "reread.json").write_text(
            json.dumps({**reread.plain(), "reapprovals": changes}, indent=1), encoding="utf-8"
        )
        return by_approval.said(reread, changes)

    def _part(self, given: list[Any]) -> list[dict[str, Any]] | Judged:
        """The files that are the part, as `done` names them, each entry a row of the sheet. It's
        the model's word, and it's what the people's sheet draws: a test piece a script writes is
        left off it, and two parts in one `part` aren't drawn on top of each other."""
        made = [f for f in self._made_geometry() if f not in self._references()]
        example = json.dumps(made[:3] or ["stand.step"])
        shape = (
            f"`part` is a flat list of the files you made to print, without the given references: "
            f"`{example}`. Files seen together may be one entry, "
            '{"name": "wide", "files": ["base.step", "lid.step"]}.'
        )
        if not given:
            return Judged("done", "failed", shape, "no_part")
        # A given reference isn't printed (mqucifer/print-shop#191): a need may still read it.
        given_too = [
            f for e in given for f in (e if isinstance(e, list) else [e])
            if isinstance(f, str) and _plain_name(f).startswith("references/")
        ]
        if given_too:
            named = ", ".join(f"`{f}`" for f in given_too)
            reply = (
                f"`part` names {named}, given to you, which isn't printed: a need's check may "
                f"still read it. {shape}"
            )
            return Judged("done", "failed", reply, "no_part")
        rows: list[dict[str, Any]] = []
        for entry in given:
            if isinstance(entry, str):
                stem = NOT_IN_A_NAME.sub("_", Path(entry).stem)[:24].strip("_") or "part"
                row: dict[str, Any] = {"name": stem, "files": [entry]}
            elif isinstance(entry, dict) and set(entry) == {"name", "files"}:
                row = {"name": str(entry["name"]), "files": entry["files"]}
                if not VARIANT.fullmatch(str(row["name"])):
                    return Judged("done", "failed", f"`{row['name']}` won't do. {shape}", "no_part")
            else:
                return Judged("done", "failed", shape, "no_part")
            files = row["files"]
            if not (isinstance(files, list) and files and all(isinstance(f, str) for f in files)):
                return Judged("done", "failed", shape, "no_part")
            for name in files:
                if not name.lower().endswith(GEOMETRY):
                    reply = f"`part` names STEP or STL files, and `{name}` isn't one."
                    return Judged("done", "failed", reply, "not_geometry")
                if paths.inside(self.work, name) is None or "," in name:
                    reply = "Only files inside your directory, and never through a link."
                    return Judged("done", "failed", reply, "outside")
                if paths.in_scratch(_plain_name(name)):
                    reply = f"{_scratch_refused('part', name)} {shape}"
                    return Judged("done", "failed", reply, "scratch")
            taken = [r["name"] for r in rows]
            row["name"] = next(
                candidate
                for k in range(1, len(rows) + 2)
                if (candidate := row["name"] if k == 1 else f"{row['name']}-{k}") not in taken
            )
            rows.append(row)
        return rows

    def _stop_for_approval(
        self,
        rows: list[dict[str, Any]],
        folder: Path,
        judgement: judge.Judgement,
        wanted: list[Need],
        closing: str,
        reply: str,
        detail: dict[str, Any],
        delivered: dict[str, Any],
    ) -> Judged:
        """Every need passed, and every file to be printed passed `thin`, so a person looks: the
        sheet of the part, the model's words, and `review/`, the folder to print from."""
        self.state.approvals += 1
        n = self.state.approvals
        stop = self.folder / "approvals" / str(n)
        stop.mkdir(parents=True)
        looks = delivered["looks"]
        given: assembled.Checked | None = delivered.get("assembly")
        image, why_not = self._final(rows, folder, looks, given)
        part = list(dict.fromkeys(name for row in rows for name in row["files"]))
        made = review.write(
            stop / "review",
            run=self.state.name,
            round_n=self.state.round,
            approval=n,
            judged=folder / "judged",
            part=part,
            groups=delivered["groups"],
            looks=looks,
            on_bed=delivered.get("on_bed") or {},
            wanted=wanted,
            readings=judgement.readings,
            standing=delivered["standing"],
            overlap=delivered["overlap"],
            swaps=self.state.swaps,
            closing=closing,
        )
        # The latest stop's folder is the run's, for the person who prints it.
        shutil.rmtree(self.folder / "review", ignore_errors=True)
        shutil.copytree(stop / "review", self.folder / "review")
        sheet: Path | None = None
        if image is not None:
            sheet = stop / "sheet.png"
            sheet.write_bytes(image)
        (stop / "closing.md").write_text(closing + "\n", encoding="utf-8")
        order: assembly_steps.Order | None = delivered.get("steps")
        lines = [
            f"# Round {self.state.round}: every need passed its check. It isn't approved yet.",
            "",
            # An order that couldn't be told leads, before anything that passed
            # (mqucifer/print-shop#434).
            *(
                [f"## {assembly_steps.UNTOLD}", "", *assembly_steps.said(order), ""]
                if order is not None and order.status == assembly_steps.UNSURE
                else []
            ),
            f"The sheet: {sheet}" if sheet else f"The sheet couldn't be made: {why_not}",
            "",
            # A tweak's stop shows the change first: each region before and after, and what
            # moved there (mqucifer/print-shop#451).
            *self._tweak_at_stop(delivered.get("tweak"), folder, stop, wanted, judgement),
            # A part approved again since, and what was read again for it
            # (mqucifer/print-shop#452).
            *([*delivered["reread"], ""] if delivered.get("reread") else []),
            "## What the model said",
            "",
            closing,
            "",
            *review.as_one_said(delivered["groups"]),
            "## Each need",
            "",
        ]
        for need, reading in zip(wanted, judgement.readings, strict=True):
            limit = f" Limit: {need.limit()}." if need.by != "eye" else ""
            lines.append(f"- **{need.id}** ({need.what}): {reading.why}.{limit}")
        if given is not None:
            lines += ["", f"## {assembled.HEADING}", "", *assembled.said(given)]
            if delivered.get("placed"):
                lines += ["", f"## {assembled.PLACED_HEADING}", ""]
                lines += [f"- `{one.command}`: {one.why}" for one in delivered["placed"]]
            others = sorted(self._references())
            lines += ["", assembled.not_read_on_given(given, others)]
        if order is not None:
            # A picture a step, and the steps beside the assembly file, at the stop.
            judged = folder / "judged"
            order.pictures = assembly_steps.draw(self.box, judged, order, stop / "steps")
            assembly_steps.keep(order, judged, stop)
            lines += ["", *assembly_steps.at_stop(order)]
        lines += [
            "",
            "## Every file to be printed, by `thin`, whatever the needs say",
            "",
        ]
        if given is not None and not delivered["standing"]:
            lines.append("- none: this run made no file to print.")
        for one in delivered["standing"]:
            mark = "can't tell" if one.unsure else "ok"
            lines.append(f"- `{one.file}`, {mark}: {one.why}")
        lines.append("")
        if delivered.get("glass"):
            panes = glass_checks.said(delivered["glass"], self.state.glass_lips)
            lines += [f"## {glass_checks.HEADING}", "", *panes, ""]
        if delivered.get("curves"):
            lines += [
                f"## {glass_checks.CURVES_HEADING}",
                "",
                *glass_checks.said(delivered["curves"]),
                "",
            ]
        if delivered.get("downward"):
            lines += [f"## {downward.HEADING}", "", *downward.said(delivered["downward"]), ""]
        if delivered.get("unplaced"):
            lines += [f"## {placing.HEADING}", "", placing.AT_STOP, "", *delivered["unplaced"], ""]
        lines += joints.at_stop(delivered.get("joints"))
        ends, ends_unread = delivered.get("end") or ([], [])
        lines += end_checks.at_stop(ends, ends_unread, self._end_accepted())
        if delivered.get("held"):
            lines += [
                "## Checks whose latest try failed, which no need settles",
                "",
                "The model's own bench checks, or a need's at other settings: each failed and "
                "hasn't passed since.",
                "",
                *holding.lines(delivered["held"]),
                "",
            ]
        gone = self._gone_held()
        if gone:
            lines += [
                f"## {holding.GONE_HEADING}",
                "",
                holding.GONE_ABOUT,
                "",
                *holding.lines(gone),
                "",
            ]
            self._gone_shown(holding.plain(gone))
        named_faults = self._faults()
        lines += faults.at_stop(faults.to_show(named_faults), pick=False)
        faults.shown(named_faults, f"approval {n}")
        self.state.faults = faults.dump(named_faults)
        lines += [
            *self._asides_said(),
            *self._swaps_said(),
            *descriptions.since_said(self.state.restated),
        ]
        groups = ", ".join(f"`{g['folder']}`" for g in made["groups"])
        if given is not None and not part:
            lines += [
                "## The folder to print from",
                "",
                "None: this run made no file to print. Its result is the assembly file, "
                f"`{given.assembly}`, placing the given parts, each printed from its own run.",
            ]
        else:
            lines += [
                "## The folder to print from",
                "",
                f"{self.folder / 'review'}: {groups}, with its README. Open one folder only.",
            ]
        (stop / "stop.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        if self.state.swaps:
            self.ledger.swaps_shown(self.state.name, f"approval {n}")
            self.state.swaps = []
        self._asides_shown(f"approval {n}")
        self._restated_shown(f"approval {n}")
        part_hashes = {name: judgement.left.get(name) for row in rows for name in row["files"]}
        self.ledger.approval_asked(
            self.state.name,
            n,
            round=self.state.round,
            at_call=self.session.requests,
            sheet=str(sheet) if sheet else None,
            sheet_sha=hashlib.sha256(image).hexdigest() if image else None,
            part_rows=rows,
            part_hashes=part_hashes,
            closing=closing,
            review={"folder": str(self.folder / "review"), **made},
            tweak=self._tweak_row(part_hashes),
        )
        if given is not None:
            self.ledger.change(
                "UPDATE assemblies SET approval=? WHERE run=? AND round=?",
                n,
                self.state.name,
                self.state.round,
            )
        self.state.stop = {"kind": MET, "n": n}
        self.state.needs_unsent = None
        self.save()
        reply += (
            "\n\nThe run stops here for approval: a person sees the sheet and your closing words. "
            "It isn't approved yet, and if it's sent back, their note comes in your next message."
        )
        said = {"round": self.state.round, "script": judgement.script, "approval": n}
        images = []
        if image and len(rows) <= SHOWN_ROWS:
            images = [(f"approvals/{n}/sheet.png", base64.b64encode(image).decode())]
        return Judged("done", "ok", reply, images=images, detail=detail, ending=Ending(MET, said))

    def _tweak_at_stop(
        self,
        check: tweaks.Check | None,
        folder: Path,
        stop: Path,
        wanted: list[Need],
        judgement: judge.Judgement,
    ) -> list[str]:
        """A tweak's stop for approval: each region before and after, side by side as the
        sheet's two rows, close up, with what changed there and outside, and which needs and
        picks were kept. Nothing outside a tweak."""
        if check is None or check.outside is None or self.state.tweak is None:
            return []
        self.state.tweak["stop"] = self.state.approvals
        drawn = tweaks.pictures(
            self.box,
            check.outside,
            check.regions,
            self.folder / self.state.tweak["kept"],
            folder / "judged",
            stop / "tweak",
            ASK_SIZE,
        )
        lines = tweaks.said(check, wanted, judgement.readings)
        lines += ["", "Each region before and after, the approved part above and the tweak below:"]
        for region, picture, why in drawn:
            shown = str(picture) if picture else f"no picture, {why}"
            lines.append(f"- `{region.name}`: {shown}")
        return [*lines, ""]

    def _tweak_row(self, hashes: dict[str, Any]) -> dict[str, Any] | None:
        """What a stop asked in a tweak keeps in its approval row: the tweak, what changed, its
        regions, the approval it started from and each file's new hash."""
        tweak = self.state.tweak
        if tweak is None:
            return None
        return {
            "tweak": tweak["n"],
            "change": tweak["change"],
            "regions": tweak["regions"],
            "of_approval": tweak["approval"],
            "part_hashes": hashes,
        }

    def _next_round(self, reply: str, detail: dict[str, Any]) -> Judged:
        n = self.state.round
        ending: Ending | None = None
        if self.state.unchanged >= self.limits.stuck_rounds:
            said = {"rounds": self.state.unchanged, "limit": self.limits.stuck_rounds}
            ending = Ending("stuck", said)
        elif n >= self.limits.rounds:
            ending = Ending("round_cap", {"limit": self.limits.rounds})
        else:
            ending = self._disk_floor_ending()
        if ending is None:
            self._start_round()
            reply += (
                f"\n\nRound {self.state.round} starts now, from what's there: your script and part "
                "are as you left them, and `record/ROUNDS.md` holds every round so far."
            )
        self.save()
        return Judged("done", "ok", reply, detail=detail, ending=ending)

    def _disk_floor_ending(self) -> Ending | None:
        try:
            free = host.free_gb()
        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
            raise Gone(f"Docker's disk couldn't be read: {type(exc).__name__}") from exc
        if free < host.FLOOR_GB:
            return Ending("disk_floor", {"free_gb": round(free, 1), "floor_gb": host.FLOOR_GB})
        return None

    def _diff(self, folder: Path) -> str:
        before = json.loads((folder / "start.json").read_text(encoding="utf-8"))
        after = paths.texts(self.work)
        lines: list[str] = []
        for name in sorted(set(before) | set(after)):
            lines += difflib.unified_diff(
                before.get(name, "").splitlines(keepends=True),
                after.get(name, "").splitlines(keepends=True),
                f"a/{name}",
                f"b/{name}",
            )
        return "".join(lines)

    def _said_of(
        self,
        judgement: judge.Judgement,
        wanted: list[Need],
        met: bool | None = None,
        standing: list[judge.Standing] | None = None,
        clashes: list[str] | None = None,
    ) -> str:
        n = self.state.round
        met = judgement.met if met is None else met
        if met:
            opening = f"Round {n}: every need is met."
        elif not judgement.outside_held:
            opening = f"Round {n}: not met yet. {tweaks.OUTSIDE_CHANGED}"
        elif judgement.met:
            opening = (
                f"Round {n}: not met yet. Every need passed, {OWN_CHECKS_DIDNT}"
            )
        else:
            opening = f"Round {n}: not met yet."
        lines = [
            opening,
            f"`{judgement.script}` ran again from a clean start, in a fresh container: exit "
            f"{judgement.code} after {judgement.seconds} s.",
        ]
        if judgement.code != 0:
            lines.append(f"Its output ended:\n{judgement.tail[-FAILURE_CHARS:]}")
        elif judgement.part_missing:
            named = ", ".join(f"`{name}`" for name in judgement.part_missing)
            lines.append(f"`part` names {named}, which a clean run didn't leave.")
        for need, reading in zip(wanted, judgement.readings, strict=True):
            before = self.state.last_readings.get(need.id)
            was = ""
            if before is not None:
                value = before.get("value")
                last = value if value is not None else before.get("verdict") or before["why"][:60]
                was = f" (last round: {last})"
            mark = "met" if reading.passed else "NOT MET"
            limit = f" Limit: {need.limit()}." if need.by != "eye" else ""
            lines.append(f"- {need.id}, {mark}: {reading.why}.{limit}{was}")
            if not reading.passed and reading.text:
                lines.append(reading.text[:FAILURE_CHARS].rstrip())
        if standing:
            lines.append(
                "Every file to be printed, by `thin` at the nozzle's width, whatever the needs say:"
            )
            for one in standing:
                mark = "ok" if one.passed else "can't tell" if one.unsure else "TOO THIN"
                lines.append(f"- {one.file}, {mark}: {one.why}")
        for clash in clashes or []:
            lines.append(f"- {clash}")
        return "\n".join(lines)

    def _remember(self, judgement: judge.Judgement) -> None:
        for reading in judgement.readings:
            self.state.last_readings[reading.need] = {
                "passed": reading.passed,
                "value": reading.value,
                "verdict": reading.verdict,
                "why": reading.why,
            }

    def _write_record(self) -> None:
        """`record/ROUNDS.md`, written by code from the ledger, for the model to go on from. Its
        copy in `work/` is the model's to read: nothing is ever read back from it."""
        run = self.state.name
        lines = ["# The rounds so far, as the harness read them", ""]
        for row in self.ledger.rows("SELECT * FROM rounds WHERE run=? ORDER BY round", run):
            if row["ended_at"] is None:
                continue
            n = row["round"]
            lines.append(
                f"## Round {n}: {'met' if row['met'] else 'not met'}. `{row['script']}` from a "
                f"clean start: exit {row['clean_run_exit']} after {row['clean_run_seconds']} s"
            )
            changed = sum(
                1
                for line in str(row["diff"] or "").splitlines()
                if line[:1] in "+-" and line[:3] not in ("+++", "---")
            )
            lines.append(f"Lines changed in the round: {changed}. See `record/round-{n}.diff`.")
            for one in self.ledger.rows(
                "SELECT * FROM assemblies WHERE run=? AND round=?", run, n
            ):
                lines += assembled.recorded(one["assembly"], one["assembly_sha"], one["given"])
            found = self.ledger.rows(
                "SELECT * FROM readings WHERE run=? AND round=? ORDER BY need", run, n
            )
            for reading in found:
                mark = "met" if reading["passed"] else "NOT MET"
                lines.append(f"- {reading['need']}, {mark}: {reading['why']}")
            lines.append("")
        for row in self.ledger.rows("SELECT * FROM picks WHERE run=? ORDER BY ask", run):
            lines.append(
                f"Asked in round {row['round']}: {row['question']} "
                f"{picked_by_words(row['picked_by'] or SPONSOR)} picked: {row['pick']}. "
                f"Reason: {row['reason']}"
            )
        paths.write_inside(self.work, "record/ROUNDS.md", "\n".join(lines) + "\n")
        n = self.state.round
        diff = (self.folder / "rounds" / f"{n:03}" / "diff.patch").read_text(encoding="utf-8")
        paths.write_inside(self.work, f"record/round-{n}.diff", diff)

    def _final(
        self,
        rows: list[dict[str, Any]],
        folder: Path,
        looks: dict[str, dict[str, str]],
        given: assembled.Checked | None = None,
    ) -> tuple[bytes | None, str]:
        """A sheet of what passed, for the people who see the result: one part a row, not all of
        `part` in one scene. It decides nothing. It draws the part alone: what else a need names is
        a test piece, which isn't what passed. It gives the picture, or why there's none. An
        assembly run's sheet draws the placed whole first, as its assembly file places it, each
        given part in its own colour and labelled with its hash (mqucifer/print-shop#310)."""
        judged = folder / "judged"
        args = ["render", "--renders-out", "final-render", "--size", ASK_SIZE]
        if given is not None:
            whole = assembled.row_name(given, [str(row["name"]) for row in rows])
            args += ["--variant", f"{whole}={','.join(given.files())}"]
        for row in rows:
            args += ["--variant", f"{row['name']}={','.join(row['files'])}"]
        drawn = {name for row in rows for name in row["files"]}
        shown = {name: look for name, look in looks.items() if name in drawn}
        if given is not None:
            shown.update(assembled.looks(given, looks))
        args += _look_args(shown)
        if given is not None:
            args += [placing.FLAG, given.assembly]
        args += ["--views", *ASK_VIEWS]
        done = self.box.bench(args, where=judged)
        record = recorded(done.output, judged) or {}
        sheets = [str(f) for f in record.get("files") or [] if str(f).endswith("-sheet.png")]
        if not sheets or paths.inside(judged, sheets[-1]) is None:
            return None, done.output[-FAILURE_CHARS:]
        image = paths.read_bytes_inside(judged, sheets[-1])
        (self.folder / "final-sheet.png").write_bytes(image)
        return image, ""

    def blocked(self, args: dict[str, Any]) -> Judged:
        reason = args["reason"]
        # A stop: it ends what a reopening's reminder and each check's count were holding
        # (mqucifer/print-shop#525).
        self.state.needs_unsent = None
        self.state.checks_from = self.session.requests
        self.save()
        return Judged("blocked", "ok", "", ending=Ending("blocked", {"reason": reason}))

    def ask(self, args: dict[str, Any]) -> Judged:
        """The sheet is drawn, or the pictures the model made are shown, to the model, and nothing
        goes yet: `send_ask` sends it, with what the model says it shows. On both real runs the
        model described the design it meant to make, not what a bench picture showed. It works at
        any point, with the files as they stand. A stop of the request is shown here, in order,
        and the plan, the first, needs no part file: its text, the breakdown, the needs, and any
        picture the model drew (mqucifer/print-shop#38). Where a part holds a bought part, it
        waits for a first try and its slide reading, which go with it (mqucifer/print-shop#87)."""
        question = args["question"].strip()
        variants = args.get("variants") or []
        eyes = _eyes_named(args.get("need"))
        need = eyes[0] if eyes else None
        later = args.get("later") or {}
        stop = str(args.get("stop") or "").strip() or None
        plan = str(args.get("plan") or "").strip()
        pictures = [str(p) for p in args.get("pictures") or []]
        options = args.get("options") or []
        bad = self._ask_problem(question, variants, eyes)
        if bad is None:
            bad = self._options_problem(question, options, variants)
        if bad is None:
            bad = self._stop_problem(stop, plan)
        if bad is None:
            bad = self._eyes_problem(eyes, later, variants)
        if bad is None and not (variants or pictures or plan):
            bad = (
                "nothing_shown",
                "Show something: `variants` of your files, `pictures` you made, or at the plan "
                "stop, the `plan`.",
            )
        if bad is None:
            bad = _close_problem(args.get("close"))
        if bad is not None:
            return Judged("ask", "failed", bad[1], bad[0])
        # The frames and panes' shape before anything is drawn or read, every fault in it at
        # once: on a design run a plan's `ask` was refused on `glass` a fault at a time, each
        # after the bench had run (mqucifer/print-shop#395).
        shaped = self._glass_shape(args.get("glass"), _variant_files(variants), "ask")
        if isinstance(shaped, Judged):
            return shaped
        ways_wrong = self._ways_taken("ask", args.get("ways"))
        if ways_wrong is not None:
            return ways_wrong
        overlap = self._overlap_asked(args.get("overlap"))
        if isinstance(overlap, Judged):
            return overlap
        ends_asked = self._end_asked(args.get("end_checks"))
        if isinstance(ends_asked, Judged):
            return ends_asked
        named: list[dict[str, Any]] = []
        for variant in variants:
            files = variant["files"] if isinstance(variant["files"], list) else [variant["files"]]
            for path in files:
                missing = self.tools._existing("ask", {"path": str(path)})
                if missing is not None:
                    return missing
            named.append(
                {"name": variant["name"], "files": files, "about": str(variant.get("about") or "")}
            )
        pieces = [str(p) for p in args.get("test_pieces") or []]
        for path in pieces:
            missing = self.tools._existing("ask", {"path": path})
            if missing is not None:
                return missing
        shown: list[tuple[str, str]] = []
        for path in pictures:
            if Path(path).suffix.lower() not in (".png", ".jpg", ".jpeg"):
                reply = f"`pictures` are PNG or JPEG files you made, and `{path}` isn't one."
                return Judged("ask", "failed", reply, "not_a_picture")
            seen_picture = self.tools.call("read", {"path": path})
            if seen_picture.outcome != "ok":
                return Judged("ask", "failed", seen_picture.reply, seen_picture.why)
            shown += seen_picture.images
        seen_now = {
            "variants": {v["name"]: self._held(v["files"]) for v in named},
            "pictures": self._held(pictures),
        }
        repeated = self._already_picked(stop, eyes, seen_now, plan)
        if repeated is not None:
            return Judged("ask", "failed", repeated, "already_picked")
        drawn = _variant_files(named)
        looks = self._looks(args.get("looks"), drawn, "ask")
        if isinstance(looks, Judged):
            return looks
        # A flush frame's steps read before the sheet is drawn: a declaration the files don't
        # bear out is refused before the slowest of the bench's work.
        borne = (
            self._glass_borne(shaped, "ask")
            if args.get("glass") is not None and self.toolset.standing
            else shaped
        )
        if isinstance(borne, Judged):
            return borne
        declared = borne
        n = self.state.asks + 1
        out = f".pictures/ask-{n}"
        sheet: str | None = None
        bench_said: list[str] = []
        images: list[tuple[str, str]] = []
        image = b""
        if named:
            command = ["render"]
            for one in named:
                command += ["--variant", f"{one['name']}={','.join(one['files'])}"]
            for path in pieces:
                command += ["--test-piece", path]
            command += _look_args({name: look for name, look in looks.items() if name in drawn})
            command += [f"--close={close}" for close in str(args.get("close") or "").split()]
            command += [f"--cut={cut}" for cut in str(args.get("cuts") or "").split()]
            views = str(args.get("views") or " ".join(ASK_VIEWS)).split()
            command += ["--views", *views, "--size", ASK_SIZE, "--renders-out", out]
            done = self.box.bench(command)
            record = recorded(done.output, self.work)
            sheets = [str(f) for f in (record or {}).get("files") or [] if str(f).endswith(".png")]
            if done.code != 0 or not sheets:
                reply = f"The sheet couldn't be made, so nothing went:\n{done.output}"
                return Judged("ask", "failed", reply[:FAILURE_CHARS], "no_sheet")
            sheet = sheets[-1]
            image = paths.read_bytes_inside(self.work, sheet)
            bench_said = [line for line in done.output.splitlines() if _sheet_line(line)]
            images.append((f"{out}/sheet.png", base64.b64encode(image).decode()))
        # A file in `scratch/` is drawn, and never read as the part (mqucifer/print-shop#315).
        of_part = [f for f in drawn if not paths.in_scratch(_plain_name(f))]
        # Nor is a given file read for printing (mqucifer/print-shop#365): a need still reads it.
        given_drawn = [f for f in of_part if unprintable.given(f)]
        to_print = [f for f in of_part if f not in given_drawn]
        rows = [list(one["files"]) for one in named]
        standing = self._standing_at_ask(to_print, declared, rows) if of_part else []
        self.state.draft = {
            "question": question,
            "need": need,
            "needs": eyes,
            "later": {k: str(v) for k, v in later.items()} if eyes else {},
            "stop": stop,
            "plan": plan,
            "variants": named,
            "options": [
                {"name": str(o["name"]), "about": str(o.get("about") or "")} for o in options
            ],
            "test_pieces": pieces,
            "pictures": pictures,
            "looks": looks,
            "round": self.state.round,
            "seen": {
                "variants": {v["name"]: self._held(v["files"]) for v in named},
                "test_pieces": self._held(pieces),
                "pictures": self._held(pictures),
                "sheet": hashlib.sha256(image).hexdigest() if sheet else None,
            },
            "sheet": sheet,
            # What the sheet drew of the part, so a tweak can tell whether a pick's stop showed
            # the region it changes (mqucifer/print-shop#451).
            "shown": asdict(tweaks.shown_by(args, ASK_VIEWS)) if named else None,
            "bench_said": bench_said,
            "standing": [one.plain() for one in standing],
            "at_call": self.session.requests,
        }
        if overlap is not None:
            self.state.draft["overlap"] = overlap
        if ends_asked is not None:
            self.state.draft["end_checks"] = ends_asked
        if self.state.unsent is None:
            # The first draft since a stop went out: a new `ask` draws it again, and the clock
            # stays (mqucifer/print-shop#410).
            self.state.unsent = {
                "at_call": self.session.requests,
                "compactions": self.session.compactions,
            }
        first_tries = self._first_tries()[0] if stop == forms.PLAN else []
        self.state.draft["holds"] = holds.plain(first_tries)
        self.save()
        what = "The sheet above is drawn" if sheet else "What's above is ready"
        lines = [
            f"{what}, and nothing has gone out yet. Look at it, and send it with `send_ask`, "
            "saying in `says` what it shows: each picture as drawn, not the design you meant. It "
            "reaches whoever answers, the Sponsor or someone standing in for them, with the "
            "question, in your words."
        ]
        if bench_said:
            lines += ["What the bench says it drew:", *[f"- {line}" for line in bench_said]]
        if len(of_part) < len(drawn):
            lines.append(SCRATCH_DRAWN)
        if given_drawn:
            lines.append(unprintable.given_said(given_drawn))
        if pictures:
            lines.append(f"Your pictures go as they are: {', '.join(f'`{p}`' for p in pictures)}.")
        undrawn = [name for name in looks if name not in drawn]
        if undrawn:
            lines.append(
                f"`looks` names {', '.join(f'`{n}`' for n in undrawn)}, given but not on this "
                "sheet, so it isn't drawn: name it in a variant's `files` to draw it."
            )
        if stop == forms.PLAN:
            lines.append(
                "With your plan go your latest breakdown and the needs as settled, with the "
                "request's lines each covers."
            )
        if first_tries:
            lines.append(
                "With it goes each held part's reading, whatever its verdict:\n"
                + "\n".join(holds.said(first_tries))
            )
        if overlap is not None:
            lines.append(
                stuck.overlap_said(
                    overlap["need"], overlap["command"], overlap["verdict"], overlap["why"]
                )
            )
        if ends_asked is not None:
            lines.append(
                "The end checks that don't pass on your files as they stand go beside the "
                "question, for a person to accept or not:\n" + "\n".join(ends_asked["lines"])
            )
        failing = [one for one in standing if not one.passed]
        if failing:
            lines.append(
                "The harness's own checks on these files, which go beside the question whatever "
                "you say:"
            )
            lines += [f"- {one.command}: {one.why}" for one in failing]
        unprinted = self._thin_failing()
        if unprinted:
            lines.append(
                "Part files whose last `thin` failed, which go beside the question too: "
                + ", ".join(f"`{one.file}` (call {one.at_call})" for one in unprinted)
            )
        self.state.draft["thin_failing"] = [
            {"file": one.file, "at_call": one.at_call, "why": one.why} for one in unprinted
        ]
        held = self._holding()
        if held:
            lines.append(
                "Checks whose latest try failed, which go beside the question too, as they "
                "stand: they don't hold it back.\n" + "\n".join(holding.lines(held))
            )
        self.state.draft["held"] = holding.lines(held)
        # As a pick's `rulings` names them, and as the stop shows them (mqucifer/print-shop#410).
        self.state.draft["held_checks"] = holding.plain(held)
        gone = self._gone_held()
        if gone:
            lines.append(
                f"{holding.GONE_HEADING}, which the question says too:\n"
                + "\n".join(holding.lines(gone))
            )
        self.state.draft["gone"] = holding.plain(gone)
        self.state.draft["gone_lines"] = holding.lines(gone)
        # What's printed is what the sheet shows and the part `done` last named. With neither,
        # as at the plan, each need checked on a file the model made is listed: `done` holds
        # each to the part.
        printed = [*of_part, *(self.state.part or [])]
        off = self._off_part(printed)
        if off:
            what = (
                "on a file that isn't on the sheet, in the part or given"
                if printed
                else "on a file you made, which `done` will hold to the part"
            )
            lines.append(
                f"Needs checked {what}, which go beside the question too:\n"
                + "\n".join(f"- `{need}`: `{file}`, in `{command}`" for need, file, command in off)
            )
        self.state.draft["off_part"] = [
            {"need": need, "file": file, "command": command} for need, file, command in off
        ]
        self.state.draft["off_part_known"] = bool(printed)
        replaced = self._on_replaced(printed)
        unread = self._unread(printed)
        if replaced or unread:
            said = [
                f"- `{need}` reads `{file}`, and the part has `{own}`"
                for need, file, own, _ in replaced
            ] + [f"- no need reads `{name}`" for name in unread]
            lines.append(
                "What `done` would refuse in the needs, which goes beside the question too:\n"
                + "\n".join(said)
            )
        self.state.draft["on_replaced"] = [
            {"need": need, "file": file, "part_file": own, "command": command}
            for need, file, own, command in replaced
        ]
        self.state.draft["unread"] = unread
        followed = self._followed_said(declared or glass_checks.load(self.state.glass))
        if followed:
            lines.append(FOLLOWED + "\n" + "\n".join(followed))
        self.state.draft["followed"] = followed
        unplaced = self._unplaced(declared or glass_checks.load(self.state.glass))
        if unplaced:
            lines.append(placing.AT_STOP + "\n" + "\n".join(unplaced))
        self.state.draft["unplaced"] = unplaced
        stale = self._stale(printed)
        if stale:
            lines.append(
                "Descriptions written before the part changed, which go beside the question too:\n"
                + "\n".join(descriptions.lines(stale))
            )
        self.state.draft["stale"] = [one.plain() for one in stale]
        named_faults = self._faults_at_ask(n)
        if named_faults:
            lines.append(
                "The faults named to fix first go beside the question, each with its check as "
                "it reads now and the way you said you took (`ways`):\n"
                + "\n".join(faults.lines(named_faults))
            )
        self.state.draft["faults"] = faults.at_stop(named_faults)
        if self.state.needs_refused:
            lines.append(
                f"Your {len(self.state.needs_refused)} refused `needs` call(s) since the last stop "
                "go beside the question, so the person sees what you tried to change."
            )
        self.save()
        open_stop = self._open_stop()
        if open_stop is not None and stop != open_stop.id:
            lines.append(
                f"The stop `{open_stop.id}`, {open_stop.text}, is still open: `done` waits for it."
            )
        lines.append("A new `ask` draws a new sheet in place of this one.")
        return Judged(
            "ask",
            "ok",
            "\n".join(lines),
            images=images + shown,
            detail={"drafted": n, "standing_failing": len(failing), "stop": stop},
        )

    def _end_asked(self, given: Any) -> dict[str, Any] | Judged | None:
        """The end checks that don't pass, for an ask to show a person: read by the harness on
        the files as they stand (mqucifer/print-shop#150). A pick other than `none` accepts each
        failing pair of files, and `done` then goes on to the stop for approval with them shown
        as accepted. Only where one fails."""
        if not given:
            return None
        scratch = self.folder / f".now-{uuid.uuid4().hex[:12]}"
        on_bed = dict((self.state.end_sent or {}).get("on_bed") or {})
        try:
            paths.copy_plain(self.work, scratch, skip_made=True)
            part = self.state.part or self._mine()
            ends, _ = self._end_checks(part, scratch, scratch / ".kept", on_bed)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        accepted = self._end_accepted()
        failing = list(
            dict.fromkeys(
                end_checks.key(one.way, place)
                for one in ends
                for place in one.failing(list(accepted))
            )
        )
        if not failing:
            reply = (
                "No end check fails on your files as they stand, so there's nothing for a person "
                "to accept: leave `end_checks` out, and send `done`."
            )
            return Judged("ask", "failed", reply, "no_end_check_fails")
        return {
            "failing": failing,
            "lines": end_checks.said(ends, accepted=accepted, only_failing=True),
        }

    def _end_picked(
        self, asked: dict[str, Any] | None, ask: int, pick: str, by: str, reason: str
    ) -> str:
        """The failing end checks an ask showed, accepted by any pick but `none`
        (mqucifer/print-shop#150): `done` no longer sends the part back for those pairs."""
        if not asked:
            return ""
        yes = pick != "none"
        if yes:
            for pair in asked["failing"]:
                self.state.end_accepted.append(
                    {"key": pair, "ask": ask, "by": by, "reason": reason}
                )
        self.session._record(
            "end_checks_picked", ask=ask, failing=asked["failing"], accepted=yes, by=by
        )
        pairs = ", ".join(asked["failing"])
        who = picked_by_words(by)
        if yes:
            return (
                f"\n\n{who} accepted the end checks that don't pass ({pairs}), as the ask showed "
                "them: `done` no longer sends the part back for those, and the stop for "
                "approval shows them as accepted."
            )
        return (
            f"\n\n{who} didn't accept the end checks that don't pass ({pairs}): change the part "
            "so each passes, then send `done`."
        )

    def _overlap_asked(self, given: Any) -> dict[str, Any] | Judged | None:
        """An overlap with a given part an ask shows, for a person to accept or not: the need
        that expects it and its command, read by the harness on the files as they stand
        (mqucifer/print-shop#79). Only an overlap there is goes."""
        if given in (None, "", {}):
            return None
        shape = '`overlap` is {"need": "<the need\'s id>", "command": "<its check>"}'
        if not isinstance(given, dict):
            return Judged("ask", "failed", f"{shape}.", "overlap_shape")
        nid = str(given.get("need") or "").strip()
        command = str(given.get("command") or "").strip().removeprefix("bench ").strip()
        if not nid or not command:
            return Judged("ask", "failed", f"{shape}: it needs both.", "overlap_shape")
        need = Need(nid, "the overlap asked about", "derived", "bench", command=command)
        need.verdicts = [stuck.OVERLAP]
        try:
            given_parts = stuck.bought(need)
        except ValueError:
            given_parts = []
        if not given_parts:
            reply = (
                f"`{command}` names no file under `references/`, so it's no overlap with a part "
                "you were given, and needs nobody's yes: leave `overlap` out."
            )
            return Judged("ask", "failed", reply, "overlap_not_given")
        reading = self._read_now([need])[0]
        why = str((reading.record or {}).get("why") or reading.why)
        if reading.verdict != stuck.OVERLAP:
            reply = (
                f"`{command}` reads {reading.verdict or 'no verdict'} on your files as they "
                f"stand: {why}. There's no overlap to show, so nothing to accept: leave "
                "`overlap` out, or ask once the files overlap as you mean them to."
            )
            return Judged("ask", "failed", reply, "no_overlap")
        return {
            "need": nid,
            "command": command,
            "verdict": reading.verdict,
            "why": why,
            "text": reading.text[: stuck.OVERLAP_CHARS],
        }

    def _stop_problem(self, stop: str | None, plan: str) -> tuple[str, str] | None:
        """A stop is shown in its turn: the next stop's ask waits for the one before it to have a
        pick, and the plan shows what it rests on."""
        if stop is None:
            return None
        form = self._form()
        if form is None or form.stop(stop) is None:
            named = ", ".join(f"`{one.id}`" for one in (form.stops if form else [])) or "none"
            return "no_such_stop", f"`stop` names one of the request's stops: {named}."
        open_stop = self._open_stop()
        if stop not in self.state.stops and open_stop is not None and open_stop.id != stop:
            return "stop_open", (
                f"The stop `{open_stop.id}`, {open_stop.text}, is open: until its `ask` has a "
                f'pick, `{stop}` waits. Show it first, with `"stop": "{open_stop.id}"`.'
            )
        if stop == forms.PLAN:
            if not self.state.breakdowns:
                return "no_breakdown", (
                    "The plan shows your breakdown: write it with `breakdown` first."
                )
            if not self.state.needs_version:
                return "no_needs", (
                    "The plan shows the needs it'll be checked against: settle them with `needs` "
                    "first."
                )
            if not plan:
                # The method goes in `plan`, and `question` asks: on the runs the method went in
                # `question`, and was refused with no shape to copy (mqucifer/print-shop#191).
                return "no_plan", (
                    "At the plan stop, `plan` says how you'll go about it, in your words, and "
                    '`question` what they judge: {"stop": "plan", "plan": "Profile in 2D first, '
                    'then one test piece, then the whole.", "question": "Is this how to go about '
                    'it?"}. Your method goes in `plan`, which they read beside your breakdown and '
                    "the needs."
                )
            # A held part is built and read before its plan (mqucifer/print-shop#87).
            _, missing = self._first_tries()
            if missing:
                return "hold_unread", holds.plan_waits(missing, sorted(self._references()))
        return None

    def _glass_shape(
        self, given: Any, part: list[str], tool: str
    ) -> list[glass_checks.Glass] | Judged:
        """The frames and panes the kind's standing checks read (`standing.py`), at `done` given,
        with every file of `part`, and at `ask`, the latest unless given. Its shape is read
        against the files with nothing run, and refused for every fault in it at once, before
        anything else of `done` or `ask` reads it or the bench runs (mqucifer/print-shop#395);
        `_glass_borne` then holds a flush frame to its files and keeps it."""
        if not self.toolset.standing:
            return []
        if given is None:
            if tool == "done":
                reply = (
                    f"Nothing was checked: `done` names the frames and panes in `glass`, as "
                    f"{self.toolset.title}'s own checks read every pane. {glass_checks.SHAPE}\n"
                    f"{glass_checks.FLUSH_FORM}"
                )
                return Judged("done", "failed", reply, "no_glass")
            return glass_checks.load(self.state.glass)
        found = glass_checks.read(given, part, self.work, whole=tool == "done")
        if isinstance(found, str):
            return Judged(tool, "failed", found, "not_glass")
        return found

    def _glass_borne(
        self, found: list[glass_checks.Glass], tool: str
    ) -> list[glass_checks.Glass] | Judged:
        """A declaration whose shape is right, kept once its files bear it out."""
        # A flush frame's thicknesses, against its files' steps (mqucifer/print-shop#293).
        if any(one.flush for one in found):
            steps = glass_checks.steps(self.box, found, self.work)
            wrong = steps if isinstance(steps, str) else glass_checks.borne_out(found, steps)
            if wrong:
                return Judged(tool, "failed", wrong, "not_glass")
        self.state.glass = [one.plain() for one in found]
        self.save()
        return found

    def _standing_at_ask(
        self,
        files: list[str],
        glass: list[glass_checks.Glass] | None = None,
        rows: list[list[str]] | None = None,
    ) -> list[judge.Standing]:
        """What an ask shows, read as it stands: each settled need's own check, and `thin` on each
        file. On `cup-1` a question said a pane was split in two where `capture` read one, and no
        need ran `capture` any more."""
        found: list[judge.Standing] = []
        benched = [n for n in self._needs_now(glass) if n.by == "bench"]
        ran = list(zip(benched, self._read_now(benched), strict=True))
        for need, reading in ran:
            unsure = reading.verdict in UNSURE or not reading.verdict
            found.append(
                judge.Standing(
                    f"need {need.id}",
                    ", ".join(need.files()),
                    need.command,
                    reading.passed,
                    unsure and not reading.passed,
                    reading.verdict,
                    reading.why,
                    dict((reading.record or {}).get("numbers") or {}),
                )
            )
        scratch = self.folder / f".now-{uuid.uuid4().hex[:12]}"
        try:
            paths.copy_plain(self.work, scratch, skip_made=True)
            found += judge.printable(self.box, files, scratch, scratch / ".kept")
            # The kind's own, on each frame whose files are all on the sheet or given.
            shown = set(files)
            on_sheet = [
                one
                for one in glass or []
                if all(f in shown or f.startswith("references/") for f in one.files())
                and any(f in shown for f in one.files())
            ]
            found += glass_checks.check(
                self.box, on_sheet, scratch, scratch / ".kept", ran, self.state.glass_lips
            )
            found += self._curves(files, scratch, scratch / ".kept")
            # The latest `done`'s objects of several files, each where one row draws them all
            # (mqucifer/print-shop#531).
            together = [
                one
                for one in self.state.together
                if any(set(one) <= set(row) for row in rows or [])
            ]
            found += self._downward(files, scratch, scratch / ".kept", together=together)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        return found

    def send_ask(self, args: dict[str, Any]) -> Judged:
        """The drawn sheet goes to the Sponsor, with what the model says is on it."""
        draft = self.state.draft
        if draft is None:
            reply = "There's no sheet drawn to send: `ask` draws one, and shows it to you first."
            return Judged("send_ask", "failed", reply, "no_draft")
        says = str(args["says"]).strip()
        if not says:
            reply = "`says` is what the sheet shows, in your words, and it's empty."
            return Judged("send_ask", "failed", reply, "empty")
        named = draft["variants"]
        pictures = draft.get("pictures") or []
        for variant in [*named, {"files": draft["test_pieces"]}, {"files": pictures}]:
            for path in variant["files"]:
                if self.tools._existing("send_ask", {"path": str(path)}) is not None:
                    reply = f"`{path}` is gone since the sheet was drawn: `ask` again."
                    return Judged("send_ask", "failed", reply, "changed")
        now = {
            "variants": {v["name"]: self._held(v["files"]) for v in named},
            "test_pieces": self._held(draft["test_pieces"]),
            "pictures": self._held(pictures),
        }
        seen = draft["seen"]
        if (
            now["variants"] != seen["variants"]
            or now["test_pieces"] != seen["test_pieces"]
            or now["pictures"] != (seen.get("pictures") or {})
        ):
            reply = (
                "Files on the sheet changed since it was drawn, so it isn't what they'd see: "
                "`ask` again."
            )
            return Judged("send_ask", "failed", reply, "changed")
        n = self.state.asks + 1
        self.state.asks = n
        folder = self.folder / "asks" / str(n)
        (folder / "variants").mkdir(parents=True)
        sheet = folder / "sheet.png" if draft.get("sheet") else None
        if sheet is not None:
            sheet.write_bytes(paths.read_bytes_inside(self.work, draft["sheet"]))
        if pictures:
            (folder / "pictures").mkdir()
        for path in pictures:
            kept = folder / "pictures" / Path(path).name
            kept.write_bytes(paths.read_bytes_inside(self.work, path))
        for variant in named:
            kept = folder / "variants" / variant["name"]
            kept.mkdir()
            for path in variant["files"]:
                (kept / Path(path).name).write_bytes(paths.read_bytes_inside(self.work, path))
        if draft["test_pieces"]:
            (folder / "test-pieces").mkdir()
        for path in draft["test_pieces"]:
            kept = folder / "test-pieces" / Path(path).name
            kept.write_bytes(paths.read_bytes_inside(self.work, path))
        stop = draft.get("stop")
        asked = {
            "question": draft["question"],
            "need": draft["need"],
            "needs": draft.get("needs") or ([draft["need"]] if draft["need"] else []),
            "later": draft.get("later") or {},
            "stop": stop,
            "plan": draft.get("plan") or "",
            "pictures": pictures,
            "variants": named,
            "options": draft.get("options") or [],
            "test_pieces": draft["test_pieces"],
            "looks": draft["looks"],
            "round": self.state.round,
            "seen": seen,
            "says_model_said": says,
            "standing": draft["standing"],
            "overlap": draft.get("overlap"),
            "holds": draft.get("holds") or [],
            "end_checks": draft.get("end_checks"),
            "held_checks": draft.get("held_checks") or [],
            **({"shown": draft["shown"]} if draft.get("shown") else {}),
        }
        (folder / "asked.json").write_text(json.dumps(asked, indent=1), encoding="utf-8")
        options = draft.get("options") or []
        about = "\n".join(f"- **{v['name']}**: {v['about']}" for v in [*named, *options])
        form = self._form()
        shown_stop = form.stop(stop) if form is not None and stop else None
        lines = []
        if shown_stop is not None:
            lines += [
                f"# Stop `{shown_stop.id}`: {shown_stop.text}",
                "",
                "The run hands nothing over until this has a pick: `done` and the next stop wait "
                "for it. Writing and running go on meanwhile.",
                "",
            ]
        lines += [draft["question"], ""]
        lines += self._steps_failing()
        lines += self._eyes_said(draft)
        if about:
            lines += [about, ""]
        if sheet is not None:
            lines += [f"The sheet: {sheet}", ""]
        if pictures:
            lines += ["Pictures the model made:", ""]
            lines += [f"- {folder / 'pictures' / Path(p).name}" for p in pictures]
            lines.append("")
        if options:
            picks = ", ".join(f'"{o["name"]}"' for o in options)
            lines += [
                f"The options are drawn in the pictures, and the pick is one of them, {picks}, "
                'or "none", with the reason, if none is right.',
                "",
            ]
        elif not named:
            lines += [
                'With nothing to choose between, the pick is "yes" to go on from this, or '
                '"none", with the reason, if it isn\'t right.',
                "",
            ]
        what = "the sheet shows" if sheet is not None else "it shows"
        lines += [f"## What the model says {what}", "", says, ""]
        if draft["bench_said"]:
            lines += [
                "## What the bench says it drew",
                "",
                *[f"- {line}" for line in draft["bench_said"]],
                "",
            ]
        if stop == forms.PLAN:
            lines += self._plan_said(draft.get("plan") or "")
            lines += holds.at_stop(draft.get("holds") or [])
        faces = [one for one in draft["standing"] if one["check"] == downward.DOWNWARD]
        if faces:
            lines += [
                f"## {downward.HEADING}",
                "",
                *downward.said([judge.Standing(**one) for one in faces]),
                "",
            ]
        if any(one["check"] == glass_checks.HOLD for one in draft["standing"]):
            lines += [
                "## The lip rule for the harness's own `capture`",
                "",
                *glass_checks.lips_said(
                    self.state.glass_lips,
                    [one["file"] for one in draft["standing"] if one["check"] == glass_checks.HOLD],
                ),
                "",
            ]
        failing = [one for one in draft["standing"] if not one["passed"]]
        if failing:
            lines += [
                "## Checks that don't pass on these files",
                "",
                "The harness ran these itself, whatever the needs and the question say.",
                "",
                *[f"- `{one['command']}`: {one['why']}" for one in failing],
                "",
            ]
        unprinted = draft.get("thin_failing") or []
        if unprinted:
            lines += [
                "## Part files whose last `thin` failed",
                "",
                "Each can't be printed as it stands, whatever the other files do.",
                "",
                *[
                    f"- `{one['file']}`, at call {one['at_call']}: {one['why']}"
                    for one in unprinted
                ],
                "",
            ]
        held = draft.get("held") or []
        if held:
            lines += [
                "## Checks whose latest try failed",
                "",
                "The model's own bench checks, or a need's at other settings: each failed and "
                "hasn't passed since, whatever the question says. If one is wrong, say so in "
                '`"rulings"` in pick.json (below): it stays shown, marked with your ruling.',
                "",
                *held,
                "",
            ]
        gone = draft.get("gone") or []
        if gone:
            lines += [
                f"## {holding.GONE_HEADING}",
                "",
                holding.GONE_ABOUT,
                "",
                *draft.get("gone_lines", []),
                "",
            ]
        off = draft.get("off_part") or []
        if off and draft.get("off_part_known", True):
            lines += [
                "## Needs checked on a file that isn't printed or given",
                "",
                "A need is checked on the files that will be printed, or on the given references. "
                "`done` refuses these until the needs change, which takes `--reopen-needs`.",
                "",
            ]
        elif off:
            lines += [
                "## Needs checked on a file the model made",
                "",
                "No part is named yet. A need is checked on the files that will be printed, or on "
                "the given references: at `done`, each of these files has to be one of the part, "
                "or the need is refused. A helper the model made to check against, such as a "
                "pocket it modelled itself, isn't the part; `--reopen-needs` with the pick lets "
                "the need move.",
                "",
            ]
        if off:
            lines += [
                *[f"- `{o['need']}`: `{o['file']}`, in `{o['command']}`" for o in off],
                "",
            ]
        lines += self._part_reading_said(draft)
        if draft.get("followed"):
            lines += [
                "## Needs that follow the part",
                "",
                "A settled need's frame, panes and pane count are the part's, as the model's "
                "latest `glass` names them. Its figures stay as settled: changing one takes "
                "`--reopen-needs` with the Sponsor's note.",
                "",
                *draft["followed"],
                "",
            ]
        if draft.get("unplaced"):
            lines += [f"## {placing.HEADING}", "", placing.AT_STOP, "", *draft["unplaced"], ""]
        if draft.get("overlap"):
            lines += stuck.overlap_at_stop(draft["overlap"])
        if draft.get("end_checks"):
            lines += [
                "## The harness's end checks that don't pass, for you to accept or not",
                "",
                "Once every need had passed, the harness read each held part's way on with "
                "`fit-on` and each place it passes with `bend`, and sent the part back for "
                "these. The model asks you about them as they are. Any pick but `none` accepts "
                "each pair of files below as meant, and the part then comes to you for approval "
                "with them shown as accepted; `none` leaves them for the model to change.",
                "",
                *draft["end_checks"]["lines"],
                "",
            ]
        lines += draft.get("faults") or []
        lines += self._needs_refused_said()
        lines += self._asides_said()
        lines += self._swaps_said()
        stale = [descriptions.Stale.load(one) for one in draft.get("stale") or []]
        lines += descriptions.at_stop(stale)
        lines += descriptions.since_said(self.state.restated)
        lines += [
            "## Answering",
            "",
            "The pick is about the look. A fault to fix first, such as a check above, goes in "
            '`"fix_first"` in pick.json, apart from the pick: a list of faults, each `{"fault": '
            'what must change, "at": where, "rule": the request line, need or bench check that '
            'reads it}`, with `"suggest"`, one way to fix it, if you have one. A bench check '
            "named in backticks in `rule` is read again at `done`, and the fault stands until "
            "it passes. A suggestion is said once, as the model's to take or leave: any fix "
            "that meets every rule will do.",
            "",
            *(
                [
                    'A ruling on a check above goes in `"rulings"`, a list of `{"check": the '
                    'command as it\'s shown, "ruling": what you make of it}`. The check stays '
                    "held and shown at every stop, marked with your ruling, and the model is told "
                    "it needs nothing more from it. To have it fixed instead, it's a fault in "
                    '`"fix_first"`.',
                    "",
                ]
                if held
                else []
            ),
        ]
        (folder / "question.md").write_text("\n".join(lines), encoding="utf-8")
        self.ledger.asked(
            self.state.name,
            n,
            self.state.round,
            ", ".join(draft.get("needs") or []) or draft["need"],
            draft["question"],
            named,
            str(sheet) if sheet is not None else "",
            self.session.requests,
            seen,
        )
        self.ledger.sheet_said(self.state.name, n, says)
        if stop:
            self.ledger.stop_asked(self.state.name, n, stop)
        for one in draft["standing"]:
            self._stood(judge.Standing(**one), "ask", self.work, ask=n)
        if self.state.swaps:
            self.ledger.swaps_shown(self.state.name, f"ask {n}")
            self.state.swaps = []
        self._asides_shown(f"ask {n}")
        self._gone_shown(gone)
        self._restated_shown(f"ask {n}")
        if stale:
            self.ledger.stale_found(self.state.name, self.session.requests, f"ask {n}", stale)
        if stop == forms.PLAN:
            self._plan_described(draft.get("plan") or "", n)
        if draft.get("faults"):
            named_faults = self._faults()
            faults.shown(named_faults, f"ask {n}")
            self.state.faults = faults.dump(named_faults)
        self.state.needs_refused = []
        self.state.draft = None
        self.state.unsent = None
        self.state.stop = {"kind": "ask", "n": n}
        self.state.needs_unsent = None
        self.save()
        reply = (
            "The sheet has gone out with what you said of it, to the Sponsor or someone standing "
            "in for them. The pick and its reason come in your next message, saying who made it."
        )
        return Judged("send_ask", "ok", reply, ending=Ending("ask", {"n": n}))

    def _plan_said(self, plan: str) -> list[str]:
        """The plan, as the person at its stop reads it: the model's words, how it says the part
        is built, and the needs it'll be checked against, each by the request's lines."""
        lines = ["## The plan, in the model's words", "", plan, ""]
        kept = self.folder / "breakdown.md"
        if kept.is_file():
            body = kept.read_text(encoding="utf-8").strip().splitlines()
            lines += ["## How the model says it's built", ""]
            lines += [("#" + line if line.startswith("## ") else line) for line in body[2:]]
            lines.append("")
        lines += ["## The needs", ""]
        for need in self._needs():
            if need.by == "bench":
                check = f"`{need.command}`, {need.limit()}"
            elif need.by == needs.BED:
                check = f"at `done`: {need.limit()}"
            else:
                check = f"by eye: {need.look_for}"
                if need.no_bench:
                    check += f" (no bench command measures it: {need.no_bench})"
            mark = "**fixed** " if need.fixed else ""
            covers = f" covers {', '.join(need.covers)}." if need.covers else ""
            lines.append(f"- {mark}**{need.id}** ({need.what}):{covers} Checked {check}")
            if need.figure:
                lines.append(f"  - its figure is read as: {need.figure}")
        lines.append("")
        form = self._form()
        if form is not None and form.lines():
            lines += ["## The request's lines, and the needs that cover each", ""]
            for line in form.lines():
                by = [n.id for n in self._needs() if line.id in n.covers]
                lines.append(f"- `{line.id}`, covered by {', '.join(by) or 'none'}: {line.text}")
            lines.append("")
            lines += self._figures_left(form)
        return lines

    def _figures_left(self, form: forms.Form) -> list[str]:
        """Each figure of a non-negotiable that no fixed need's check carries, for the person to
        look at: it's said, never refused, as a figure may be one no bench command reads."""
        found = []
        for line in form.non_negotiables:
            figures = re.findall(r"\d+(?:\.\d+)?", line.text)
            carried: set[float] = set()
            for need in self._needs():
                if need.fixed and line.id in need.covers:
                    for word in re.findall(r"-?\d+(?:\.\d+)?", need.command):
                        carried.add(float(word))
                    carried |= {b for b in (need.at_least, need.at_most) if b is not None}
            left = [f for f in figures if float(f) not in carried]
            if left:
                found.append(
                    f"- `{line.id}`: {', '.join(left)} isn't in the check of a fixed need that "
                    "covers it"
                )
        if not found:
            return []
        return ["Figures of the non-negotiables no fixed need's check carries:", "", *found, ""]

    def _held(self, files: list[str]) -> dict[str, str]:
        """Each file as it stands now, by what it holds: what a sheet of them saw."""
        return {
            str(name): paths.content_hash(str(name), paths.read_bytes_inside(self.work, str(name)))
            for name in files
        }

    def _ask_problem(self, question: str, variants: Any, eyes: list[str]) -> tuple[str, str] | None:
        if not question:
            return "empty", "`question` says what they're judging."
        if not isinstance(variants, list):
            return "not_a_variant", 'Each variant is {"name": "A", "files": ["a.step"], ...}.'
        seen: set[str] = set()
        for variant in variants:
            shape = 'Each variant is {"name": "A", "files": ["a.step"], "about": "..."}.'
            if not isinstance(variant, dict) or "name" not in variant or "files" not in variant:
                return "not_a_variant", shape
            if not VARIANT.fullmatch(str(variant["name"])) or variant["name"] in ("none", "yes"):
                letter = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"[min(len(seen), 25)]
                return "not_a_variant", (
                    f"`{variant['name']}` won't do as a variant's name: it's a short name, a "
                    f"letter such as `{letter}`, and what sets it apart goes in `about`. {shape}"
                )
            if variant["name"] in seen:
                return "not_a_variant", f"Two variants are named {variant['name']}."
            seen.add(variant["name"])
        known = [n.id for n in self._needs() if n.by == "eye"]
        for need in eyes:
            if need not in known:
                named = ", ".join(known) or "none yet"
                return "no_such_need", f"`need` names eye needs. They are: {named}."
        return None

    def _options_problem(
        self, question: str, options: Any, variants: Any
    ) -> tuple[str, str] | None:
        """A question with options takes them as picks (mqucifer/print-shop#66). On `eval-change-2`
        ask 4 offered A or B in one picture, and its pick of A was refused: a picture's picks were
        yes or none. Options of the part's own files are `variants`; options drawn in a picture
        are named in `options`, and each is a pick."""
        shape = 'Each option is {"name": "A", "about": "what sets it apart"}.'
        if not isinstance(options, list):
            return "not_an_option", shape
        if options and variants:
            return "not_an_option", (
                "`options` are for choices drawn in your pictures; with `variants`, each variant "
                "is already a pick. Name each choice once, as a variant."
            )
        seen: set[str] = set()
        for option in options:
            if not isinstance(option, dict) or "name" not in option:
                return "not_an_option", shape
            name = str(option["name"])
            if not VARIANT.fullmatch(name) or name in ("none", "yes"):
                return "not_an_option", f"`{name}` won't do as a short name. {shape}"
            if name in seen:
                return "not_an_option", f"Two options are named {name}."
            seen.add(name)
        if options and len(options) < 2:
            return "not_an_option", "One option is no choice: ask yes or none, with no `options`."
        offered = LETTERED.search(question)
        if offered and not options and not variants:
            a, b = offered.groups()
            return "options_unnamed", (
                f"Your question offers {a} or {b}, and with neither `variants` nor `options` the "
                f'only picks are "yes" and "none", so a pick of {a} would be refused. Name each '
                f'in `options`, as {{"name": "{a}", "about": "..."}}, drawn in your pictures, or '
                "make each one's files and show them as `variants`."
            )
        return None

    def _eyes_open(self) -> list[Need]:
        """Each eye need with no pick that holds for the files as they stand."""
        now = paths.geometry_hashes(self.work)
        return [
            n
            for n in self._needs()
            if n.by == "eye"
            and (
                n.id not in self.state.picks
                or judge.not_what_it_saw(self.state.picks[n.id], now, None) is not None
            )
        ]

    def _eyes_problem(self, eyes: list[str], later: Any, variants: Any) -> tuple[str, str] | None:
        """Eye needs judged on one sheet are asked together, so one stop answers them: on
        `suncatcher-3` two were confirmed one stop each on the same layout, and the third set
        went in one only after the stand-in asked (mqucifer/print-shop#59). And an eye need is
        asked on the part's own files, which is all its pick can pass."""
        if not eyes:
            return None
        if not variants:
            files = json.dumps(self.state.part or self._made_geometry()[:2] or ["part.step"])
            named = json.dumps(eyes)
            return "eye_on_picture", (
                "An eye need passes on a pick of the part's own files, which `done` holds it to, "
                "so `need` goes with `variants`: a picture you drew isn't the part, and a pick on "
                "it can't pass the need. Show the files as variants, with your pictures beside "
                f'them if they help: "variants": [{{"name": "A", "files": {files}}}], "need": '
                f"{named}."
            )
        drawn = [v.get("files") for v in variants if isinstance(v, dict)]
        scratch = [
            f
            for files in drawn
            for f in (files if isinstance(files, list) else [files])
            if isinstance(f, str) and paths.in_scratch(_plain_name(f))
        ]
        if scratch:
            named = ", ".join(f"`{f}`" for f in scratch)
            return "eye_on_scratch", (
                f"An eye need passes on a pick of the part's own files, and {named} "
                f"{'is' if len(scratch) == 1 else 'are'} in `scratch/`, which isn't the part. "
                "Show scratch files at an ask with no `need`, or leave them off this sheet."
            )
        if not isinstance(later, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in later.items()
        ):
            return "eyes_apart", EYES_LATER
        left = [
            n.id for n in self._eyes_open() if n.id not in eyes and not later.get(n.id, "").strip()
        ]
        if left:
            named = ", ".join(f"`{one}`" for one in left)
            return "eyes_apart", (
                f"Eye needs judged on one sheet go in one ask, so one stop answers them all: "
                f"{named} {'is' if len(left) == 1 else 'are'} open too. Name each this sheet "
                f"answers in `need`, or {EYES_LATER}"
            )
        return None

    def _eyes_said(self, draft: dict[str, Any]) -> list[str]:
        """What the eye needs asked are, for the person: one pick answers every one."""
        eyes = draft.get("needs") or ([draft["need"]] if draft.get("need") else [])
        if not eyes:
            return []
        found = {n.id: n for n in self._needs()}
        lines = ["One pick answers each of these, judged by eye on the sheet:", ""]
        lines += [f"- **{e}**: {found[e].look_for if e in found else ''}" for e in eyes]
        later = draft.get("later") or {}
        if later:
            lines += ["", "Asked at a later stop, as the model says:", ""]
            lines += [f"- **{k}**: {v}" for k, v in later.items()]
        return [*lines, ""]

    def _already_picked(
        self, stop: str | None, eyes: list[str], seen: dict[str, Any], plan: str
    ) -> str | None:
        """A stop, or eye needs, asked again on what a pick already answered, unchanged since by
        hash: on `suncatcher-3` the layout stop was raised again with the picked picture, byte
        for byte, only to say the fix was understood (mqucifer/print-shop#59)."""
        if not stop and not eyes:
            return None
        mine = _shown(seen, plan if stop == forms.PLAN else "")
        if mine == _shown({}, ""):
            return None
        asks = sorted(
            (int(p.name) for p in (self.folder / "asks").glob("*") if p.name.isdigit()),
            reverse=True,
        )
        for n in asks:
            folder = self.folder / "asks" / str(n)
            try:
                asked = json.loads((folder / "asked.json").read_text(encoding="utf-8"))
                picked = json.loads((folder / "pick.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if picked.get("pick") in (None, "none"):
                continue
            theirs = asked.get("needs") or ([asked["need"]] if asked.get("need") else [])
            same_stop = bool(stop) and asked.get("stop") == stop and stop in self.state.stops
            same_eyes = bool(eyes) and set(eyes) <= set(theirs)
            if not (same_stop or same_eyes):
                continue
            kept = asked.get("plan") or "" if asked.get("stop") == forms.PLAN else ""
            if _shown(asked.get("seen") or {}, kept) != mine:
                continue
            what = f"the stop `{stop}`" if same_stop else ", ".join(f"`{e}`" for e in eyes)
            who = picked_by_words(str(picked.get("by")))
            said = (
                f"Already picked; go on. Ask {n} showed {what} on the same files and pictures, "
                f"unchanged since by their hash, and {who[0].lower()}{who[1:]} picked "
                f"{picked['pick']}: {picked.get('reason') or ''}"
            )
            if picked.get("fix_first"):
                said += f" Fix first: {faults.brief(picked['fix_first'])}"
            return (
                said + "\nAsking again tells them nothing new. Go on with the work, and show it "
                "at the next stop once it's changed."
            )
        return None


#: What an ask's reply says when its sheet draws files in `scratch/` (mqucifer/print-shop#315).
SCRATCH_DRAWN = (
    "Files in `scratch/` are on this sheet, and each picture of them says so: they're drawn, "
    "and no check reads them as the part."
)
EYES_LATER = (
    "say in `later` why it needs another sheet, by its id: "
    '{"hang-hole": "a close-up of the hole, once it\'s cut"}. The person reads it.'
)


def _eyes_named(given: Any) -> list[str]:
    """The eye needs an ask names: one, or a list."""
    if isinstance(given, str):
        given = [given]
    if not isinstance(given, list):
        return []
    return list(dict.fromkeys(str(one).strip() for one in given if str(one).strip()))


def _shown(seen: dict[str, Any], plan: str) -> tuple[Any, ...]:
    """What an ask showed, by hash: each variant's files, whatever its name, each picture, and
    the plan's text at the plan stop."""
    variants = sorted(tuple(sorted(v.values())) for v in (seen.get("variants") or {}).values())
    pictures = sorted((seen.get("pictures") or {}).values())
    return (tuple(variants), tuple(pictures), plan)


def _answer_with_facts(message: str, note: str) -> str:
    """A person's note as the model's told it, and beneath it, where it asks something, that
    each ask is answered with `fact` (mqucifer/print-shop#78): on the pi5 design run a note asked
    how a bought part is fitted, and no answer was ever written down."""
    line = facts.answer_line(note)
    return f"{message}\n\n{line}" if line else message


def _need_what(nid: str) -> str:
    return f"the need `{nid}`'s `what`"


def _described_name(key: str) -> str:
    """How `restate` names a description in `of`."""
    return f"`{key.removeprefix(descriptions.NEED)}`"


def _description_key(of: str) -> str:
    """`breakdown`, `plan`, or a need by its id, as `restate` names it."""
    of = of.strip().strip("`")
    if of in (descriptions.BREAKDOWN, descriptions.PLAN):
        return of
    return descriptions.need_key(of.removeprefix(descriptions.NEED).strip())


def _by_approval_at_start(
    root: Path, request: str, references: list[Path]
) -> tuple[
    dict[str, tuple[by_approval.Taken, by_approval.Named, by_approval.Approval]],
    dict[str, Any],
]:
    """Each part the request or a given assembly file names by its approval, resolved in the
    ledger beside the runs to its file and hash (`by_approval.py`, mqucifer/print-shop#452):
    each by its given name, and each given assembly file with its parts' `file` written in."""
    named: list[by_approval.Named] = []
    placings: dict[str, Any] = {}
    places: dict[str, list[tuple[int, by_approval.Named]]] = {}
    try:
        named += by_approval.in_request(request)
        for reference in references:
            if reference.suffix.lower() != ".json":
                continue
            try:
                data = json.loads(reference.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            file = f"{by_approval.REFERENCES}{reference.name}"
            found = by_approval.in_assembly(data, file)
            if found:
                placings[file], places[file] = data, found
                named += [one for _, one in found]
    except by_approval.Unresolved as exc:
        raise Refused(str(exc)) from exc
    if not named:
        return {}, {}
    ledger = DesignLedger(root / "ledger.sqlite")
    taken: dict[str, tuple[by_approval.Taken, by_approval.Named, by_approval.Approval]] = {}
    given = {f"{by_approval.REFERENCES}{r.name}" for r in references}
    by_named: dict[by_approval.Named, list[by_approval.Taken]] = {}
    try:
        for one in named:
            approval = by_approval.approval_of(ledger, one.run, one.n)
            files = by_approval.files_of(root, approval, one.file)
            by_named[one] = files
            for this in files:
                if this.file in given:
                    raise by_approval.Unresolved(
                        f"`{this.file}` is given as a file and named by `approved: {one.label}`: "
                        "give it one way"
                    )
                held = taken.get(this.file)
                if held is not None and (held[0].sha, held[2].n) != (this.sha, approval.n):
                    raise by_approval.Unresolved(
                        f"`{this.file}` is named by `approved: {held[1].label}` and by "
                        f"`approved: {one.label}`, which aren't the same file"
                    )
                taken[this.file] = (this, one, approval)
    except by_approval.Unresolved as exc:
        raise Refused(str(exc)) from exc
    # A given assembly file's part named by its approval is given its `file`, beside it under
    # `references/`, so the bench reads it as it is.
    for file, found in places.items():
        for k, one in found:
            if len(by_named[one]) != 1:
                raise Refused(
                    f"`{file}`'s part {k + 1} names `approved: {one.label}`, which holds "
                    f"{len(by_named[one])} files: give the one it places as its `file`"
                )
            placings[file]["parts"][k]["file"] = PurePosixPath(by_named[one][0].file).name
    return taken, placings


def _assembly_why(checked: assembled.Checked) -> str:
    """Why `done` refused an assembly file, for the ledger."""
    if checked.unread:
        return "assembly_unread"
    if checked.empty:
        return "assembly_empty"
    if checked.not_given or checked.crooked:
        return "assembly_not_given"
    return "assembly_changed"


def _assembly_said(
    given: assembled.Checked, placed: list[judge.Standing], others: list[str]
) -> list[str]:
    """What `done`'s reply says of an assembly run's result: what it places, the harness's
    placed reading, and the printed-file readings it doesn't run on given files."""
    lines = assembled.said(given)
    if placed:
        lines += [f"{assembled.PLACED_HEADING}:"]
        lines += [f"- `{one.command}`: {one.why}" for one in placed]
    lines.append(assembled.not_read_on_given(given, others))
    return lines


def _scratch_refused(key: str, name: Any) -> str:
    """`done` naming a file in `scratch/` as its part or its script (mqucifer/print-shop#315)."""
    return (
        f"`{key}` names `{name}`, in `scratch/`, which is for what isn't the part and which a "
        "clean run doesn't copy: nothing there is printed or made from a clean start. Write it "
        "outside `scratch/`, from your script, to name it."
    )


def _variant_files(variants: list[dict[str, Any]]) -> list[str]:
    """Every file an ask's variants name, once each, in order: what its sheet draws."""
    found = [
        str(f)
        for v in variants
        for f in (v["files"] if isinstance(v["files"], list) else [v["files"]])
    ]
    return list(dict.fromkeys(found))


def _plain_name(name: str) -> str:
    return str(Path(name.removeprefix("/work/")).as_posix()).removeprefix("./")


def _off_part_refused(
    off: list[tuple[str, str, str]], seated: dict[str, str] | None = None
) -> str:
    """`done`'s refusal of a need checked on a file that's neither of the part nor given. A flush
    pane's file where it sits, by its laid file in `seated`, goes back in `part`, and the whole
    flush form is shown (mqucifer/print-shop#395)."""
    seated = seated or {}
    lines = [
        "Nothing was checked: a need is checked on the files of the part, or on the given "
        "references, and these aren't:"
    ]
    for need, file, command in off:
        plain = _plain_name(file)
        line = f"- `{need}` reads `{file}`, in `{command}`, which isn't in `part` or `references/`"
        if plain in seated:
            line += (
                f": it's a flush pane where it sits, which stays in `part` and is read as it "
                f"sits, and prints as its laid file `{seated[plain]}`, so the need stands"
            )
        lines.append(line + ".")
    lines.append(
        "If the file is of the part, name it in `part`. Otherwise the need's check has to change, "
        "and the needs are settled: show what you have with `ask`, and the need goes beside your "
        "question, so a person can reopen them."
    )
    if seated:
        lines.append(glass_checks.FLUSH_FORM)
    return "\n".join(lines)


def _on_replaced_refused(found: list[tuple[str, str, str, str]]) -> str:
    """`done`'s refusal of a need checked on a given file the part has its own copy of."""
    lines = [
        "Nothing was checked: a need is checked on the part, and these are checked on a given "
        "reference the part replaces:"
    ]
    lines += [
        f"- `{need}` reads `{file}`, in `{command}`, and the part has its own `{own}`."
        for need, file, own, command in found
    ]
    lines.append(
        'A check on the given file, as the "before" state, can still run on the bench: it just '
        "isn't a need. The needs are settled, so show what you have with `ask`: the need goes "
        "beside your question, so a person can reopen them."
    )
    return "\n".join(lines)


def _unread_refused(unread: list[str]) -> str:
    """`done`'s refusal of a part whose files aren't all read by a need's check."""
    lines = [
        "Nothing was checked: each file of the part is read by a need's check, beyond `thin`, "
        "and no need's command reads these:"
    ]
    lines += [f"- `{name}`" for name in unread]
    lines.append(
        "A need that names another file, such as `panes` on the frame, builds its own and never "
        "opens these. If a need should read one, the needs are settled: show it with `ask`, and "
        "it goes beside your question, so a person can reopen them. If none has to, say why with "
        "`set_aside`, giving `file` and `why`: the person at the next stop reads it."
    )
    return "\n".join(lines)


def summarise(folder: Path) -> dict[str, Any]:
    """A run's figures, from its events and nothing else, saved beside them: `summary.json`."""
    events = folder / "events.jsonl"
    calls = [e for e in transcript.events_of(events) if e["kind"] == "call"]
    tools = [e for e in transcript.events_of(events) if e["kind"] == "tool"]
    requests = [e["n"] for e in transcript.events_of(events) if e["kind"] == "request"]
    used: Counter[str] = Counter()
    for call in calls:
        used.update(call.get("usage") or {})
    state = json.loads((folder / "state.json").read_text(encoding="utf-8"))
    tally = Counter(f"{e['name']} {e['outcome']}" for e in tools)
    found = {
        "how_it_ran": "read from events.jsonl and state.json by `scripts/rounds.py summary`",
        "ending": state["ending"],
        "stop": state["stop"],
        "rounds": state["round"],
        "asks": state["asks"],
        "picked_by": {need: pick.get("by") for need, pick in state["picks"].items()},
        "stops": state.get("stops") or {},
        "approvals": state.get("approvals", 0),
        # Each approval a send-back after it withdrew, with who and why
        # (mqucifer/print-shop#150): an approval listed here no longer stands.
        "approvals_withdrawn": state.get("withdrawn") or [],
        # Each tweak of the approved part and how it ended, and each approval a tweak's approval
        # took the place of, which stands as history (mqucifer/print-shop#451).
        "tweaks": [
            *(state.get("tweaks") or []),
            *(
                [{k: state["tweak"][k] for k in ("n", "approval", "change")} | {"ended": None}]
                if state.get("tweak")
                else []
            ),
        ],
        "approvals_superseded": state.get("superseded") or [],
        "questions": state["questions"],
        "restarts": state["restarts"],
        # Every new conversation from the record, by why: `restarts` counts `context_full` alone.
        "restarts_by_kind": dict(
            Counter(str(one["why"]) for one in state.get("restart_kinds") or [])
        ),
        "harness": state["harness"],
        "model_calls": len(calls),
        "requests_recorded": len(requests),
        "requests_rebuilt": sum(1 for n in requests if transcript.rebuild(events, n)["messages"]),
        "model_seconds": round(sum(float(c.get("seconds") or 0) for c in calls), 1),
        "longest_call_seconds": max((float(c.get("seconds") or 0) for c in calls), default=0.0),
        "reasoning_chars": sum(int(c.get("reasoning_chars") or 0) for c in calls),
        "completion_tokens": used["completion_tokens"],
        "reasoning_tokens": used["reasoning_tokens"],
        "largest_prompt_tokens": max(
            (int((c.get("usage") or {}).get("prompt_tokens") or 0) for c in calls), default=0
        ),
        "runaways": sum(1 for c in calls if c.get("finish") in ("length", "runaway")),
        "tool_calls": len(tools),
        "by_tool_and_outcome": dict(sorted(tally.items())),
        "compactions": sum(1 for e in transcript.events_of(events) if e["kind"] == "compacted"),
        # The run's effort as it stands: a resume's `--effort` takes the start's place
        # (mqucifer/print-shop#509), and `calls_by_effort` says which went with which.
        "reasoning_effort": next(
            (
                {"effort": e["effort"], "from": e["said"]}
                for e in reversed(list(transcript.events_of(events)))
                if e["kind"] == "effort"
            ),
            {"effort": UNKNOWN, "from": "not recorded: a run from before mqucifer/print-shop#40"},
        ),
        "call_retries": sum(1 for e in transcript.events_of(events) if e["kind"] == "call_retry"),
        # Compaction's line as the latest process drew it, and the calls refused as over the
        # window (mqucifer/print-shop#178): None for a run from before, at crew's 125,000.
        "compact_at": next(
            (
                e.get("compact_at")
                for e in reversed(list(transcript.events_of(events)))
                if e["kind"] == "window"
            ),
            None,
        ),
        "over_window": sum(1 for e in transcript.events_of(events) if e["kind"] == "over_window"),
        # Calls the model answered with a broken tool call, by kind (mqucifer/print-shop#501).
        "malformed_calls": dict(
            sorted(
                Counter(
                    str(e.get("type"))
                    for e in transcript.events_of(events)
                    if e["kind"] == "malformed_call"
                ).items()
            )
        ),
    }
    # The calls by the effort their body sent, where a run's `--effort` gave one; any other went
    # with the alias's (mqucifer/print-shop#509). A run with no `--effort` has none of it.
    given = Counter(str(c["effort"]) for c in calls if "effort" in c)
    if given:
        found["calls_by_effort"] = {
            **dict(sorted(given.items())),
            **({"alias": len(calls) - given.total()} if given.total() < len(calls) else {}),
        }
    (folder / "summary.json").write_text(json.dumps(found, indent=1) + "\n", encoding="utf-8")
    return found


@contextmanager
def only_session(root: Path) -> Iterator[None]:
    """One live session under a root: the Spark's rule for this work, and a resume's safety."""
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".session.lock").open("w") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Refused(f"another session is running under {root}") from exc
        yield


#: The sides a file can lie on, as `done`'s `on_bed` names them (mqucifer/print-shop#66).
SIDES = needs.SIDES


def _bed_unmet_refused(unmet: list[Reading]) -> str:
    """`done`'s refusal of an `on_bed` that doesn't give a bed need its side
    (mqucifer/print-shop#73)."""
    lines = [
        "Nothing was checked: a need says which side of a file lies on the bed, and `on_bed` "
        "doesn't give it:"
    ]
    lines += [f"- `{one.need}`: {one.why}." for one in unmet]
    lines.append(
        "Send `done` again with `on_bed` giving each file its side, as your script stores it."
    )
    return "\n".join(lines)


#: The views a close-up looks along, as `render` names them (`bench/render.py`'s `VIEWS`).
CLOSE_VIEWS = ("top", "bottom", "front", "side", "iso")
NUMBER = re.compile(r"-?(?:\d+(?:\.\d*)?|\.\d+)")


def _close_problem(given: Any) -> tuple[str, str] | None:
    """`ask`'s close-ups, each `X,Y,Z,R` or `X,Y,Z,R,VIEW`, read before the sheet is drawn: on
    the runs one sent as `10,10,5` or `x=10,y=10,z=5,r=4` cost the sheet, with only the bench's
    usage error to go by (mqucifer/print-shop#191)."""
    if not given:
        return None
    shape = (
        "`close` is close-ups by spaces, each `X,Y,Z,R` or `X,Y,Z,R,VIEW`: R mm all round the "
        f"point x,y,z, along a view, one of {', '.join(CLOSE_VIEWS)} (top unless given), such as "
        '`"close": "12,0,3,4 20,5,3,2,front"`'
    )
    if not isinstance(given, str):
        return "not_a_close", f"{shape}: one string."
    for one in given.split():
        words = one.split(",")
        numbers = words[:4]
        view = words[4] if len(words) == 5 else "top"
        if (
            len(words) not in (4, 5)
            or not all(NUMBER.fullmatch(w) for w in numbers)
            or view not in CLOSE_VIEWS
        ):
            return "not_a_close", f"`{one}` isn't a close-up. {shape}."
        if float(numbers[3]) <= 0:
            return "not_a_close", f"`{one}` reaches over nothing: R is more than 0. {shape}."
    return None


#: What a group's `together` is, said with each refusal of one (mqucifer/print-shop#531).
TOGETHER_SHAPE = (
    'A group\'s `together` names files of its `files` printed as one object in one job, each with '
    'its material: {"core.step": "PETG", "cap.step": "TPU"}, two files or more, of two materials '
    "or more, lying on one side and touching where they sit, none of them a file of `glass`. A "
    "face of one is then read as carried where another lies right under it, within a layer. Leave "
    "it out where they print apart."
)


def _together(
    given: Any, group: str, files: list[str], request: str
) -> dict[str, str] | str:
    """A group's files printed as one object, each with its material, as `done` gives them, or
    what's wrong with it (mqucifer/print-shop#531). Parts of one material printed as one are
    drawn as one file, as `load` holds a bonded pair to two materials
    (mqucifer/print-shop#524): a declaration of one material, or of one file, can't be true.
    Each material is a filament the shop knows (`materials.FILAMENTS`), and one the request
    names, by `material_name`'s spelling of it, so it's the person's, not the model's word."""
    if given is None:
        return {}
    if not isinstance(given, dict) or not all(
        isinstance(f, str) and isinstance(m, str) and m.strip() for f, m in given.items()
    ):
        return f"The group `{group}`'s `together` isn't files with their materials."
    outside = [f for f in given if f not in files]
    if outside:
        return f"The group `{group}`'s `together` names `{outside[0]}`, which isn't in its `files`."
    found = {f: material_name(m) for f, m in given.items()}
    unknown = [m for m in dict.fromkeys(found.values()) if m not in FILAMENTS]
    if unknown:
        return (
            f"The group `{group}`'s `together` gives {', '.join(unknown)}, which isn't a filament "
            f"the shop knows: one of {', '.join(FILAMENTS)}."
        )
    if len(found) < 2:
        return f"The group `{group}`'s `together` names one file: one object is two files or more."
    if len(set(found.values())) < 2:
        return (
            f"The group `{group}`'s `together` is all {next(iter(found.values()))}: parts of one "
            "material printed as one are drawn as one file."
        )
    named = {material_name(word) for word in re.findall(r"[A-Za-z0-9+]+", request)}
    unnamed = [m for m in dict.fromkeys(found.values()) if m not in named]
    if unnamed:
        return (
            f"The group `{group}`'s `together` gives {', '.join(unnamed)}, which the request "
            "doesn't name: each material is one the request asks for, as it names it."
        )
    return found


def _together_wrong(
    groups: list[dict[str, Any]], laid: dict[str, str], glass: list[glass_checks.Glass]
) -> str:
    """A `together` that can't be true of the part as `done` gives it, said, or nothing: a file
    of `glass` in it, or its files on two sides (mqucifer/print-shop#531)."""
    in_glass = {f for one in glass for f in one.files()}
    for group in groups:
        together = group.get("together") or {}
        framed = [f for f in together if f in in_glass]
        if framed:
            return (
                f"The group `{group['name']}`'s `together` names `{framed[0]}`, a file of "
                f"`glass`, which is read as its frame and panes are. {TOGETHER_SHAPE}"
            )
        sides = {f: laid.get(f, "-z") for f in together}
        if len(set(sides.values())) > 1:
            said = ", ".join(f"`{f}` on {side}" for f, side in sides.items())
            return (
                f"The group `{group['name']}`'s `together` lies on more than one side ({said}): "
                f"one object is laid on one. {TOGETHER_SHAPE}"
            )
    return ""


def _on_bed(given: Any, part: list[str]) -> dict[str, str] | str:
    """Which side of each file lies on the bed, as `done` gives it, or what's wrong with it. On
    `eval-lid-1` and `eval-plug-1` the refinement pass printed each part as stored, where the
    closing words said otherwise: the side is data now, for the pass to lay the part by."""
    shape = (
        '`on_bed` gives each file the side of it that lies on the bed: {"lid.step": "+z"}, '
        f"each one of {', '.join(SIDES)}, as your script stores it."
    )
    if not given:
        return {}
    if not isinstance(given, dict):
        return shape
    found: dict[str, str] = {}
    for name, side in given.items():
        if name not in part:
            named = ", ".join(f"`{f}`" for f in part)
            return f"`on_bed` names `{name}`, which isn't a file of `part` ({named}). {shape}"
        side = str(side).strip().lower()
        if side in ("z", "x", "y"):
            side = "+" + side
        if side not in SIDES:
            return f"`{name}`: `{side}` isn't a side. {shape}"
        found[name] = side
    return found


def _refusal_key(why: str, reply: str) -> str:
    """What makes two of `done`'s refusals the same: its kind and its words, with each call, ask
    and round's number left out, as those move while what it names stays."""
    return f"{why}\n{NUMBERED.sub(lambda m: m.group(1) + ' #', reply)}"


def _quoted(reply: str) -> str:
    """A refusal as the note quotes it: whole, or its start and its end, where its next steps
    are, with what's left out said."""
    if len(reply) <= DONE_REFUSED_HEAD + DONE_REFUSED_TAIL:
        return reply
    left = len(reply) - DONE_REFUSED_HEAD - DONE_REFUSED_TAIL
    return (
        f"{reply[:DONE_REFUSED_HEAD]}\n[… {left} characters left out …]\n"
        f"{reply[-DONE_REFUSED_TAIL:]}"
    )


def what_next(run: Run, ending: Ending) -> str:
    """What a person does now, in a line."""
    name = run.state.name
    if ending.name == "questions":
        n = ending.said["n"]
        folder = run.folder / "questions"
        return (
            f"waiting: questions in {folder / f'{n}.md'}. Write the answers to "
            f"{folder / f'{n}.answers.md'}, then: scripts/rounds.py resume {name} --from "
            f'"{SPONSOR}", or --from "{STAND_IN} <who>" if someone stood in for them'
        )
    if ending.name == "ask":
        folder = run.folder / "asks" / str(ending.said["n"])
        asked = json.loads((folder / "asked.json").read_text(encoding="utf-8"))
        choice = (
            "<a variant or none>"
            if asked.get("variants")
            else " or ".join([o["name"] for o in asked["options"]] + ["none"])
            if asked.get("options")
            else "yes or none"
        )
        stop = f"the stop `{asked['stop']}`: " if asked.get("stop") else ""
        return (
            f"waiting at {stop}{folder / 'question.md'}. Write {folder / 'pick.json'}, "
            f'{{"pick": "{choice}", "reason": "...", "by": "{SPONSOR}"}}, or "by": '
            f'"{STAND_IN} <who>" if someone stood in for them. The pick is about the look: a '
            f'fault to fix first goes in "fix_first", apart from it, as the question\'s '
            f'"Answering" says. Then: scripts/rounds.py resume {name}'
        )
    if ending.name == MET:
        # What the person is asked for, and the model's closing words: nowhere else reaches them.
        folder = run.folder / "approvals" / str(ending.said["approval"])
        closing = (folder / "closing.md").read_text(encoding="utf-8").strip()
        return (
            f"waiting for approval: every need passed its check, which doesn't mean it's approved. "
            f"{folder / 'stop.md'} and its sheet. The model's closing words:\n\n{closing}\n\n"
            f'Then: scripts/rounds.py resume {name} --approve --by "{SPONSOR}", or --send-back '
            f'--by "{SPONSOR}" --note FILE. Someone else is --by "{STAND_IN} <who>".'
        )
    if ending.name == ASK_UNSENT:
        return (
            f"ended: {ASK_UNSENT}: {ending.said['why']}. Its question: "
            f'"{ending.said["question"]}". The draft is in {run.folder / "state.json"}, and '
            f"nothing went out. Then: scripts/rounds.py resume {name} --note FILE, saying what "
            "to do with it; the count starts again from the resume"
        )
    if ending.name == DONE_STUCK:
        return (
            f"ended: {DONE_STUCK}: {ending.said['why']}. The refusal, as the model was told it:\n\n"
            f"{ending.said['reply']}\n\nNothing was handed over. Then: scripts/rounds.py resume "
            f"{name} --note FILE, saying what to do about it; the count starts again from the "
            "resume"
        )
    if ending.name == THRASHING:
        refused = ending.said.get("done_refused") or {}
        last = (
            f" `done`'s last refusal, `{refused['refusal']}` at call {refused['at_calls'][-1]}, "
            "stands."
            if refused
            else ""
        )
        return (
            f"ended: {THRASHING}: {ending.said['why']}.{last} The ledger and records are in "
            f"{run.folder}. Then: scripts/rounds.py resume {name} --note FILE, saying what to "
            "do next; compactions before the resume don't count again"
        )
    said = json.dumps(ending.said)
    return f"ended: {ending.name} {said}. The ledger and records are in {run.folder}"
