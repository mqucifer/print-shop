"""A settings study: the print loop's model studies a part's settings for strength, filament and
time, with tools, and recommends one set against the profile's own (mqucifer/print-shop#339).

The Sponsor, 2026-11-26: "I was hoping that the model could go through a couple of different
iterations of infill or other strength settings to try and see where the trade off between
strength, material use and time is ... depending on print orientation different infill will
have a different impact. ... Today it's just spitting my defaults back at me." So it's a loop
with tools, as the print loop is (`setup.loop`, mqucifer/print-shop#129), never a fixed sweep:

- **the profile's own settings are read first, by code** (`DEFAULTS`), so every candidate is
  compared with them, and the model starts from where the part is stressed and which way;
- **`published`**: what the published tests say of each pattern, its walls and its wall order
  (`study.published`): direction matters as much as density;
- **`read`**: a candidate (`study.candidate`), queued to be sliced through Orca for its time and
  grams and read by `load` under each of the part's load cases (`study.reading`). It replies at
  once: the slices and reads run in parallel, as many at once as the host's budget holds
  (`bench.budget`, mqucifer/print-shop#364), each single-threaded inside, so every figure is
  what it would be read alone;
- **`wait`**: the readings that have landed, in the candidates' order: each case's worst figures
  against their limits, where and which way, what rests on the infill model, and the trade-off
  so far, which candidates no other beats on time, grams and margin at once;
- **`past_studies`**: the lessons kept from studies of parts with the same traits and joints,
  and what those studies recommended (`study.lessons`);
- **`recommend`**: one candidate read, or none, with the reason, and what it found, as lessons
  for later parts. It ends the loop. Code refuses one that fails a case or has no answer under
  one, and one before the model has read `LEAST_OWN` candidates of its own: it's there to study
  the settings, not to restate them.

**The model proposes inside a stated strategy** (`study.strategy`, mqucifer/print-shop#384):
each candidate is sliced before its strength read, and one heavier and slower than a pass, or
saving too little, is dropped without one; a solid pass, the part read solid under each case
before any as-printed read and outside the budget, says where it gives first, near its surface
or deep (`study.solid`, mqucifer/print-shop#403), and where an as-printed read's worst lies far
from all of them, that's said and targeted too; a candidate may make stronger only what gives
first, there; one the reads so far settle isn't read; the gap
between a pass and a fail is halved; a case read before on the same file and settings is taken
as it was (`study.known`); and the study has a budget of strength reads, ending with its best
pass and what it didn't try.

**A large part's reads start where the memory is** (mqucifer/print-shop#423): where the study's
reads go to remote hosts too (`bench.pool`), and one states a load's larger memory, the solid pass
is read before the defaults' as printed, and its element count under each case projects what a
refined read of the part as printed needs (`PRINTED_MB_PER_SOLID_ELEMENT`). One projected past a
`load`'s own container is read as printed on a host that states the memory for it from the
start, never failing here first (`project`).

Nothing is printed, armed or sent: the result is a table and a recommendation for the Sponsor at
the gate (`study.table`), and the ledger keeps the study and its lessons (`study.lessons`). The
loop has limits on calls, time and candidates, and past one it ends with the table so far and
no recommendation, saying so. Every tool call is kept with its arguments, result and time.
"""

from __future__ import annotations

import contextlib
import json
import queue
import shlex
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from print_shop.bench import host
from print_shop.bench.as_printed import wall_thickness
from print_shop.bench.assembly import Material
from print_shop.bench.budget import LOAD_CORES, SLICE_CORES, Budget, Slots, megabytes
from print_shop.bench.job import HostLost
from print_shop.bench.job import Stopped as JobStopped
from print_shop.bench.pool import NoPlace, NoRoomInTime, Pool
from print_shop.bench.printed import Settings
from print_shop.core.state import Orientation
from print_shop.expert.client import CutOff, LLMConfig, Stopped, TimedOut, chat_with_tools
from print_shop.setup.proposal import LoopCall
from print_shop.study.candidate import (
    DEFAULTS,
    OWN,
    PATTERNS,
    WALL_SEQUENCES,
    Candidate,
    Shaper,
    poses_said,
)
from print_shop.study.known import Known, MemoryKnown
from print_shop.study.limits import Limits, OutOfLimits
from print_shop.study.published import published
from print_shop.study.reading import (
    Case,
    CaseRead,
    Loading,
    Reading,
    Sliced,
    Slicing,
    figures,
    margin_said,
    unchecked,
)
from print_shop.study.solid import (
    Depth,
    Disagreement,
    SolidLoading,
    SolidPass,
    depth_in,
    disagreement,
)
from print_shop.study.solid import places as solid_places
from print_shop.study.strategy import GivesFirst, Strategy, gives_first

__all__ = [
    "LEAST_OWN",
    "MAX_CALLS",
    "MAX_CANDIDATES",
    "MAX_SECONDS",
    "PRINTED_MB_PER_SOLID_ELEMENT",
    "TOOLS",
    "StudyLoop",
    "StudyPart",
    "StudyResult",
    "front",
    "llm_chat",
    "project",
    "projects",
    "read_candidate",
    "read_solid",
    "run",
]

#: The model's calls, the seconds and the candidates of its own the loop takes at most. A
#: candidate is two slices and a `load` for each case, minutes each, so the time is hours.
MAX_CALLS = 40
#: How many hosts a case's `load` is tried on, where the one it ran on failed it or ran past
#: its limit (`job.HostLost`): each such host is passed over after, and this host never fails
#: so, so the last try is here.
HOST_TRIES = 6
MAX_SECONDS = 6 * 3600.0
MAX_CANDIDATES = 10
#: The candidates of its own the model reads before it may recommend.
LEAST_OWN = 2
#: The most characters of one answer (`chat_with_tools`).
ANSWER_CHARS = 16_000
#: What a candidate the study's end cut off says: it wasn't read, which isn't failing.
CUT_OFF = "not read: the study ended before it was"
#: What a refined read of a part as printed is projected to need, in MiB for each element of its
#: solid pass under the same case (mqucifer/print-shop#423). Of the order of a fifth of a MiB: a
#: real part's refined read, its mesh refined at the most places `load` refines, a few times the
#: solid pass's elements, held its whole container and answered at about this, with the solid
#: pass's count, and met a smaller one. Set at the round figure over it, as a read started here
#: that can't answer costs the hour. Linear, where a direct solve's need grows faster than its
#: elements: a larger part projected under what it needs still meets its memory and is offered
#: more (`bench.pool`, mqucifer/print-shop#380).
PRINTED_MB_PER_SOLID_ELEMENT = 0.2

Chat = Callable[[list[dict[str, Any]], list[dict[str, Any]]], dict[str, Any]]

_SYSTEM = (
    "You study how this part should print for strength, filament and time: the trade-off "
    "between them, not the profile's defaults restated. The defaults are read for you first. "
    "Where the part has load cases you choose inside a stated strategy, which code holds you "
    "to: a solid pass, the part read solid under each case before any read as printed, names "
    "where it gives first, near its surface (walls or shells target it) or deep (infill "
    "does), and a modifier region of any settings may go at each of its places; the reads as "
    "printed compare the defaults and your candidates, and where one's worst lies far from "
    "every place the solid pass named, that place is targeted too. Each candidate is sliced "
    "first, and one heavier and slower than a pass, or saving too little, gets no strength "
    "read; make stronger only what gives first, where it does, and anything lighter; a "
    "candidate the reads so far settle isn't read; between a pass and a fail on one setting, "
    "halve the gap; and the strength reads have a budget, so choose each because the last "
    "pointed there. "
    "Read where the part is stressed and which way, and choose candidates for that stress: a "
    "pattern is strongest along its lines (`published` says which way each runs and what the "
    "published tests give it), walls run along the outline, and a pull across the layers is "
    "the layers' bond. Choose walls, top and bottom shells, infill density, pattern and angle, "
    "regions of their own round the joints (a cylinder round each bolt's hole, a mesh of the "
    "joint's own faces, or a band of layers), the wall order only where the finish matters, and "
    "another pose only where it changes what the layers carry. `read` queues each, to be sliced "
    "through Orca for its time and grams and read with load under each of the part's load "
    "cases: several read at once, so queue those you'd read anyway, and `wait` for their "
    "readings as they land. Go on from what you read: where the trade-off is still open, read a "
    "candidate between. Once every candidate you queued has landed, "
    "`recommend` one that passes every case, with your reason against the defaults, and what "
    f"you found as lessons for later parts like this. Read at least {LEAST_OWN} candidates of "
    "your own first. Nothing is printed: the Sponsor decides at the gate."
)


def _fn(name: str, description: str, properties: dict[str, Any],
        required: list[str]) -> dict[str, Any]:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required,
                       "additionalProperties": False}}}


_TEXT = {"type": "string", "maxLength": 400}
_NUMBER = {"type": "number"}
_OWN: dict[str, Any] = {
    "walls": {"type": "integer"}, "top": {"type": "integer"}, "bottom": {"type": "integer"},
    "infill": _NUMBER, "pattern": {"type": "string", "enum": list(PATTERNS)},
    "infill_angle": _NUMBER,
}
_POINT = {"type": "array", "items": _NUMBER, "minItems": 3, "maxItems": 3}
_REGION = {"type": "object", "properties": {
    "name": {"type": "string", "maxLength": 40}, "why": _TEXT,
    "joints": {"description": "\"all\", or the joints' names, for a region round each"},
    "margin": _NUMBER, "faces": {"type": "boolean"},
    "box": {"type": "array", "items": _POINT, "minItems": 2, "maxItems": 2},
    "cylinder": {"type": "object"},
    "layers": {"type": "array", "items": _NUMBER, "minItems": 2, "maxItems": 2},
    **_OWN,
}}

#: The tools, as the model is given them.
TOOLS: list[dict[str, Any]] = [
    _fn("published", "What the published tests say of a pattern, or of each load reads: which "
        "way its lines run and build walls, how stiff it is at 20, 40 and 60%, what strain it "
        "takes, and from what density a test checks it; the walls' thickness by count; Orca's "
        "own words for each wall order.",
        {"pattern": {"type": "string", "enum": list(PATTERNS)}}, []),
    _fn("read", "Queue a candidate, to be sliced through Orca for its time and grams and read "
        "with load under each of the part's load cases: it replies at once, and `wait` gives its "
        "reading as it lands. Give only what differs from the defaults. A region with walls of "
        "its own is walled round its own outline from every side, so it holds one wall for each "
        "two bead spacings of its depth in the part (a face mesh 1 mm deep holds 1): choose its "
        "depth (margin) and walls together. One asking more than it holds is refused before "
        "it's sliced, saying what fits.",
        {"why": _TEXT,
         "settings": {"type": "object", "properties": _OWN, "additionalProperties": False},
         "wall_sequence": {"type": "string", "enum": list(WALL_SEQUENCES)},
         "turn": {"type": "array", "items": _NUMBER, "minItems": 3, "maxItems": 3},
         "regions": {"type": "array", "maxItems": 8, "items": _REGION}},
        ["why"]),
    _fn("wait", "Wait for a queued candidate to land, and read each that has: its time and "
        "grams, each case's worst figures against their limits, where and which way, what Orca "
        "built in each region, and the trade-off so far.", {}, []),
    _fn("past_studies", "The lessons kept from studies of parts with this part's traits and "
        "joints, and what those studies recommended.", {}, []),
    _fn("recommend", "The candidate to print with, by its name (or \"none\" where none "
        "passes), why against the defaults, and what you found as lessons for later parts. "
        "Ends the study.",
        {"candidate": {"type": "string", "maxLength": 40},
         "reason": {"type": "string", "maxLength": 1200},
         "lessons": {"type": "array", "maxItems": 4, "items": {
             "type": "object", "additionalProperties": False, "required": ["text", "shown_by"],
             "properties": {"text": _TEXT, "shown_by": {"type": "array", "items": {
                 "type": "string", "maxLength": 40}, "maxItems": 6}}}}},
        ["candidate", "reason"]),
]


@dataclass(frozen=True)
class StudyLoop:
    """The study's model and its limits."""

    chat: Chat
    model: str = "fake"
    max_calls: int = MAX_CALLS
    max_seconds: float = MAX_SECONDS
    max_candidates: int = MAX_CANDIDATES
    least_own: int = LEAST_OWN
    #: The strategy the model proposes inside, where the part has load cases
    #: (`study.strategy`): None reads what the model asks, as before it.
    strategy: Strategy | None = field(default_factory=Strategy)


@dataclass
class StudyPart:
    """The part a study reads: its file, pose and load cases, and how each candidate is made,
    sliced and read."""

    name: str
    stl: Path
    turn: tuple[float, float, float]
    cases: tuple[Case, ...]
    shaper: Shaper
    slicing: Slicing
    loading: Loading
    #: The profile's own settings, as the part prints with them in its pose.
    defaults: Settings
    #: The part's plastic as `load` reads it, or None where it knows none (`published`).
    material: Material | None
    workdir: Path
    #: What the part's lessons are keyed by: its traits and its joints (`study.lessons.keys`).
    keys: tuple[str, ...] = ()
    #: The poses it may print in, with their figures, the first its own.
    poses: tuple[Orientation, ...] = ()
    #: The kept lessons from earlier studies of parts with every one of their keys, and those
    #: studies' recommendations, in words (`past_studies`).
    lessons: tuple[str, ...] = ()
    earlier: tuple[str, ...] = ()
    #: The profile's own wall order.
    wall_sequence: str = ""
    filament: str = ""
    #: What the host runs at once: each slice holds a core, and each `load` its memory and a
    #: core (`bench.budget`). One at a time unless given. Or a pool of this host and remote ones
    #: (`bench.pool`), whose `load`s run where there's room, the fastest for each first.
    slots: Slots | Pool = field(default_factory=lambda: Slots(Budget.serial()))
    #: The Sponsor's limits, binding on it (`study.limits`).
    limits: Limits = field(default_factory=Limits)
    #: The cases read before, by what each read (`study.known`): a case of the same key is taken
    #: as it was read, never read again. In memory for this study unless given.
    known: Known = field(default_factory=MemoryKnown)
    #: The parts identical to this one that share its study, by their names in the assembly
    #: (mqucifer/print-shop#384): each printed as the candidate is, and read with it.
    also: tuple[str, ...] = ()
    #: Whether the request lets the part be turned into another pose: not where it fixes the
    #: side it lies on (`--keep-pose`). The bed's own is in `poses`.
    may_turn: bool = True
    #: How the part is read solid under a case, for the solid pass that opens a study with load
    #: cases (`study.solid`, mqucifer/print-shop#403): `BenchLoad.solid`. None reads no solid
    #: pass, and what gives first is the defaults' as-printed read's, as before it.
    solid: SolidLoading | None = None
    #: How deep a point of the part lies under its nearest face, and which: by its mesh in its
    #: pose (`solid.depth_in`) unless given.
    depth: Depth | None = None
    #: The memory, in MiB, each case's reads as printed start in on a host that states it, by
    #: the case's name, as the solid pass projects them past their own (`project`,
    #: mqucifer/print-shop#423): set by the run from its solid pass, none until then.
    larger: dict[str, int] = field(default_factory=dict)


@dataclass
class StudyResult:
    """How a study ended, what it read, and what it recommends."""

    ended: str
    readings: list[Reading]
    calls: list[LoopCall]
    model_calls: int
    seconds: float
    model: str
    recommended: str | None = None
    reason: str = ""
    #: What it found, each with the candidates that show it.
    lessons: list[dict[str, Any]] = field(default_factory=list)
    #: The host's budget it read within, and the most jobs that ran at once.
    budget: str = ""
    most_at_once: int = 0
    #: The Sponsor's limits, and each candidate they ruled out before it was sliced, as asked.
    limits: str = ""
    ruled_out: list[str] = field(default_factory=list)
    #: The strategy as stated, what gave first in each reading it was read from, the strength
    #: reads made, and what it didn't try (`study.strategy`).
    strategy: str = ""
    gives_first: list[dict[str, Any]] = field(default_factory=list)
    strength_reads: int = 0
    untried: list[str] = field(default_factory=list)
    #: The solid pass (`SolidPass.plain`), {} where none was read; and each as-printed read
    #: whose worst lay far from every place it named (`Disagreement.plain`).
    solid: dict[str, Any] = field(default_factory=dict)
    disagree: list[dict[str, Any]] = field(default_factory=list)
    #: Each host whose room a read waits for now, and what it needs and has there
    #: (`Pool.waiting`, mqucifer/print-shop#429).
    waiting: list[str] = field(default_factory=list)

    @property
    def best(self) -> Reading | None:
        """The lightest candidate that passes, then the quickest: the study's best pass."""
        return _best(self.readings)

    @property
    def recommendation(self) -> Reading | None:
        return next((r for r in self.readings if r.candidate.name == self.recommended), None)

    @property
    def defaults(self) -> Reading | None:
        return next((r for r in self.readings if r.candidate.name == DEFAULTS), None)


def _best(readings: list[Reading]) -> Reading | None:
    passing = [r for r in readings if r.passes and r.sliced is not None
               and r.sliced.grams is not None and r.sliced.time_s is not None]
    return min(passing, key=lambda r: (float(r.sliced.grams or 0),  # type: ignore[union-attr]
                                       int(r.sliced.time_s or 0)), default=None)  # type: ignore[union-attr]


def llm_chat(config: LLMConfig, stop: threading.Event | None = None) -> Chat:
    """The real model: one chat completion with tools through LiteLLM (`chat_with_tools`)."""

    def chat(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        return chat_with_tools(config, messages, tools, answer_chars=ANSWER_CHARS, stop=stop)[0]

    return chat


def _load_memory(case: Case) -> int:
    """The memory `load` runs in under a case, in MiB: its container's own (`host.memory_for`)."""
    return megabytes(host.memory_for(["load", "-", *case.args]))


#: Whether a candidate, sliced, gets its strength read, by the strategy (`study.strategy`):
#: "" where it does, else why not. Told whether any of its cases would be read by `load`, not
#: taken as read before.
Gate = Callable[[Candidate, Sliced, bool], str]


def read_candidate(part: StudyPart, candidate: Candidate,
                   cancel: threading.Event | None = None, gate: Gate | None = None) -> Reading:
    """A candidate sliced and read under each case. Never raises for Orca or `load`: what fails
    is said, as the reading's error or a case's verdict. Its slice holds a core of the host's
    budget, and each case's `load` its own memory and a core, all its cases at once as the
    budget allows; each is single-threaded inside, so what it reads is what it would alone. Its
    cases are in the part's order, however they land. One `cancel`led before it starts isn't
    read. A case read before on the same file and settings (`part.known`) is taken as it was
    read; and once it's sliced, `gate` says whether it's read at all (`study.strategy`)."""
    out = part.workdir / candidate.name
    reading = Reading(candidate)
    if cancel is not None and cancel.is_set():
        reading.error = CUT_OFF
        return reading
    try:
        with part.slots.take(cpus=SLICE_CORES):
            # Queued, it may have waited for its slot past the study's end.
            if cancel is not None and cancel.is_set():
                reading.error = CUT_OFF
                return reading
            reading.sliced = part.slicing(candidate, out)
    except Exception as exc:  # noqa: BLE001 - Orca failing is the candidate's answer, said
        reading.error = f"Orca couldn't slice it: {type(exc).__name__}: {exc}"[:400]
        return reading
    if past := part.limits.sliced_past(reading.sliced.time_s, reading.sliced.grams):
        reading.ruled_out = past
        if candidate.name != DEFAULTS:
            return reading
    if reading.sliced.unbuilt:
        # `load` reads a region as asked: where Orca built less, it would read the part stronger
        # than it prints, so the candidate fails as not as sliced, and isn't read.
        reading.error = ("not as sliced: Orca didn't build what its regions ask, and load would "
                         "read them as asked, stronger than printed: "
                         + "; ".join(reading.sliced.unbuilt))[:900]
        return reading
    sliced = reading.sliced
    keys, known = _known(part, candidate, sliced)
    if gate is not None and (why := gate(candidate, sliced,
                                         any(c.name not in known for c in part.cases))):
        reading.skipped = why
        return reading

    # The most memory any of its cases takes: its cases are read on one host, which holds it.
    largest = max((part.larger.get(c.name, _load_memory(c)) for c in part.cases
                   if c.name not in known), default=0)
    # Where one of its cases is projected past its own memory, all of them are read on a host
    # that states it: a candidate's cases on one host (mqucifer/print-shop#423).
    on_stated = any(c.name in part.larger for c in part.cases if c.name not in known)

    def one(case: Case) -> CaseRead | str | None:
        if case.name in known:
            record, where = known[case.name]
            found = figures(record, part.name, case, part.also)
            found.reused = where
            return found
        hosted = _hosted(part, case, lambda: part.loading(candidate, sliced, case,
                                                          out / case.name),
                         shlex.join(["load", *case.args]), candidate.name, largest, cancel,
                         part.larger.get(case.name), on_stated)
        if hosted is None or isinstance(hosted, str):
            return hosted
        record = hosted
        # Kept only where its key is what it was as it began: the bench's image or code
        # changed mid-read would key it as what it wasn't read by.
        if case.name in keys and _key_of(part, candidate, sliced, case) == keys[case.name]:
            with contextlib.suppress(Exception):
                part.known.put(keys[case.name], record,
                               f"{candidate.name} under {case.name}, in the study of {part.name} "
                               f"in {part.workdir.parent.name}")
        return figures(record, part.name, case, part.also)

    with ThreadPoolExecutor(max_workers=max(1, len(part.cases)),
                            thread_name_prefix=f"study-{candidate.name}") as cases:
        found = list(cases.map(one, part.cases))
    if any(c is None for c in found):
        # Cut off by the study's end under some of its cases: not a failure, not read.
        reading.error = CUT_OFF
        return reading
    if unplaced := [c for c in found if isinstance(c, str)]:
        reading.error = unplaced[0]
        return reading
    reading.cases = [c for c in found if isinstance(c, CaseRead)]
    return reading


def _waiting(part: StudyPart) -> list[str]:
    """Each host whose room a read waits for now, said (`Pool.waiting`)."""
    return part.slots.waiting() if isinstance(part.slots, Pool) else []


def _hosted(part: StudyPart, case: Case, read: Callable[[], dict[str, Any]], kind: str,
            group: str, largest: int, cancel: threading.Event | None,
            larger: int | None = None, on_stated: bool = False
            ) -> dict[str, Any] | str | None:
    """One case's `load`, `read`, in a slot of the host's budget: its record; or why it wasn't
    read, where no host could take it; or None where it was stopped before it began. `kind` is
    what a pool of hosts measures each host's speed by, the same command for every candidate
    under the case (`bench.pool`), and `group` the reads it shares a host with. `larger`, where
    given, is the memory in MiB it starts in on a host that states it, as projected past its own
    (`project`), and `on_stated` whether its group is read on such a host, as one of its cases
    is: where no host that states it takes it, it's read in its own, said."""
    record: dict[str, Any] = {}
    for tries_left in range(HOST_TRIES - 1, -1, -1):
        stated = larger is not None and isinstance(part.slots, Pool)
        grouped = on_stated and isinstance(part.slots, Pool)
        try:
            # Every case of a group on one host: the last digits of a figure may differ between
            # hosts' processors, never within one (`bench.pool`).
            with part.slots.take(larger if stated and larger else _load_memory(case),
                                 LOAD_CORES, kind=kind, group=group, group_mb=largest,
                                 **({"stated": stated, "group_stated": True} if grouped
                                    else {"stated": True} if stated else {})):
                if cancel is not None and cancel.is_set():
                    return None
                return read()
        except JobStopped:
            # Stopped before it began: cut off with the study, never the part's answer.
            return None
        except NoRoomInTime as exc:
            # Waited its bound for a host's own room (mqucifer/print-shop#429): NO ROOM, never
            # read in a smaller memory or on a host that can't hold it in its place.
            return f"not read: NO ROOM for its {case.name}: {exc}"[:600]
        except NoPlace as exc:
            if (stated or grouped) and isinstance(part.slots, Pool):
                # No host that states it takes it, down or too slow for it: read in its own
                # memory, as before, and offered more where it meets it.
                part.slots.say(f"{group}'s `{kind}` was to be read on a host that states a "
                               f"load's memory, as {'it was' if stated else 'a case of it was'} "
                               f"projected past its own, and {exc}: it was read in its own")
                larger, on_stated = None, False
                continue
            # The study's budget, never the part's answer: it isn't read.
            return f"not read: no host could take its {case.name}: {exc}"[:400]
        except HostLost as exc:
            # The host failed it, or was too slow for its limit: no answer of the part's own,
            # so it runs again on another, which the pool now gives it.
            record = {"verdict": "NO ANSWER", "why": f"{type(exc).__name__}: {exc}"[:400]}
            if not tries_left:
                break
        except Exception as exc:  # noqa: BLE001 - load failing is the case's answer, said
            record = {"verdict": "NO ANSWER", "why": f"{type(exc).__name__}: {exc}"[:400]}
            break
    return record


#: The group the solid pass's reads share a host in: no candidate's name (`c1`, `defaults`).
SOLID_GROUP = "solid pass"


def read_solid(part: StudyPart, cancel: threading.Event | None = None,
               placing: tuple[Callable[[Any], Any], list[Any],
                              dict[str, tuple[Callable[[Any], Any], list[Any]]]] | None = None,
               ) -> SolidPass | None:
    """The solid pass (`study.solid`, mqucifer/print-shop#403): the part read solid under each
    case, all at once as the host's budget allows, each in its own slot as a candidate's are,
    and the places it names, in the part's own axes (`placing`: its placement, its joints, and
    each identical part's). None where the part has no cases or no solid read. Never raises for
    `load`: a case with no answer is said, and names no place."""
    if part.solid is None or not part.cases:
        return None
    solid = part.solid
    began = time.monotonic()
    out = part.workdir / "solid"
    up = part.defaults.up or ""
    largest = max((_load_memory(c) for c in part.cases), default=0)

    def one(case: Case) -> CaseRead | str | None:
        hosted = _hosted(part, case, lambda: solid(case, up, out / case.name),
                         shlex.join(["load", "(solid)", *case.args]), SOLID_GROUP, largest,
                         cancel)
        if hosted is None or isinstance(hosted, str):
            return hosted
        return figures(hosted, part.name, case, part.also)

    with ThreadPoolExecutor(max_workers=max(1, len(part.cases)),
                            thread_name_prefix="study-solid") as cases:
        found = list(cases.map(one, part.cases))
    done = SolidPass(seconds=round(time.monotonic() - began, 1))
    if any(c is None for c in found):
        done.error = CUT_OFF
        return done
    done.cases = [c if isinstance(c, CaseRead) else CaseRead(case.name, "NOT READ", str(c))
                  for c, case in zip(found, part.cases, strict=True)]
    own, joints, others = placing or (_own(part), _joints(part, part.shaper.part), {})
    depth = part.depth
    if depth is None:
        with contextlib.suppress(Exception):
            depth = depth_in(part.shaper.mesh, part.defaults.up)
    done.places = solid_places(done.cases, part.defaults, own, joints, depth, part.name, others)
    return done


def projects(part: StudyPart) -> bool:
    """Whether the study's reads may start on a host for its memory: a pool with a remote host
    that states a load's larger memory (`bench.pool`, mqucifer/print-shop#423)."""
    return isinstance(part.slots, Pool) and part.slots.larger_for(0) > 0


def project(part: StudyPart, solid: SolidPass | None) -> None:
    """Where the solid pass's elements under a case project a refined read as printed past a
    `load`'s own container (`PRINTED_MB_PER_SOLID_ELEMENT`), that case's reads as printed start
    on a host that states a load's memory for it (`part.larger`), the least that holds it, else
    the most stated; each said in the budget line. Where none states more, it's read here as
    before, said, and offered more where it meets its memory (mqucifer/print-shop#423)."""
    part.larger = {}
    if not isinstance(part.slots, Pool) or solid is None:
        return
    by_name = {c.name: c for c in part.cases}
    for read in solid.cases:
        case = by_name.get(read.case)
        if case is None or read.elements is None:
            continue
        need = int(read.elements * PRINTED_MB_PER_SOLID_ELEMENT + 0.999)
        own = _load_memory(case)
        if need <= own:
            continue
        said = (f"the solid pass's {read.elements} elements under {case.name} project its "
                f"refined reads as printed at {need / 1024:.1f} GiB, past a load's own "
                f"{own / 1024:.1f} GiB")
        memory = part.slots.larger_for(need)
        if memory <= own:
            part.slots.say(f"{said}, and no host states more for a load: read in its own, and "
                           "offered more where it meets it")
            continue
        part.larger[case.name] = memory
        part.slots.say(f"{said}: they start on a host that states {memory / 1024:.1f} GiB for "
                       "a load" + ("" if memory >= need else ", the most any states"))


def _key_of(part: StudyPart, candidate: Candidate, sliced: Sliced, case: Case) -> str | None:
    """A case's key now, where its `load` gives one: None where it can't be said."""
    keyer = getattr(part.loading, "key", None)
    if not callable(keyer):
        return None
    try:
        key = keyer(candidate, sliced, case)
    except Exception:  # noqa: BLE001 - one that can't be keyed is kept by none
        return None
    return str(key) if key else None


def _known(part: StudyPart, candidate: Candidate, sliced: Sliced
           ) -> tuple[dict[str, str], dict[str, tuple[dict[str, Any], str]]]:
    """Each case's key, where its `load` gives one (`BenchLoad.key`), and each read before, by
    the case's name: its reply and where it was read."""
    keyer = getattr(part.loading, "key", None)
    keys: dict[str, str] = {}
    known: dict[str, tuple[dict[str, Any], str]] = {}
    if not callable(keyer):
        return keys, known
    for case in part.cases:
        try:
            key = keyer(candidate, sliced, case)
            found = part.known.get(key) if key else None
        except Exception:  # noqa: BLE001 - a case that can't be keyed is read, as before
            continue
        if key:
            keys[case.name] = key
        if found is not None:
            known[case.name] = found
    return keys, known


def front(readings: list[Reading]) -> list[Reading]:
    """The readings that pass every case and that no other passing one beats on time, grams and
    margin at once: the trade-off as it stands."""
    passing = [r for r in readings if r.passes and r.sliced is not None
               and r.sliced.time_s is not None and r.sliced.grams is not None]

    def figures_of(r: Reading) -> tuple[float, float, float]:
        # With no load cases there's no margin: time and grams alone.
        assert r.sliced is not None
        return float(r.sliced.time_s or 0), float(r.sliced.grams or 0), -(r.margin or 0.0)

    found = []
    for r in passing:
        mine = figures_of(r)
        beaten = any(
            all(o <= m for o, m in zip(figures_of(other), mine, strict=True))
            and figures_of(other) != mine
            for other in passing if other is not r
        )
        if not beaten:
            found.append(r)
    return found


def _minutes(seconds: int | None) -> str:
    return "?" if seconds is None else f"{seconds // 60} min {seconds % 60} s"


def _against(reading: Reading, base: Reading | None) -> str:
    s = reading.sliced
    if s is None:
        return ""
    said = f"Orca: {_minutes(s.time_s)}, {s.grams if s.grams is not None else '?'} g"
    b = base.sliced if base is not None and base is not reading else None
    if b is not None and s.time_s is not None and b.time_s is not None:
        said += f" ({(s.time_s - b.time_s) / 60:+.1f} min"
        if s.grams is not None and b.grams is not None:
            said += f", {s.grams - b.grams:+.1f} g"
        said += " against the defaults)"
    if s.base_time_s is not None and s.time_s is not None:
        said += f"; its regions add {s.time_s - s.base_time_s:+d} s"
        if s.base_grams is not None and s.grams is not None:
            said += f" and {s.grams - s.base_grams:+.2f} g"
    return said


def reading_said(reading: Reading, base: Reading | None, most: int = 3) -> list[str]:
    """A reading as the model and the table say it: its time and grams against the defaults, and
    each case's worst figures, where and which way."""
    lines = [f"{reading.candidate.name}: {reading.candidate.said()}"]
    if reading.candidate.aim:
        lines.append(f"  the strategy: {reading.candidate.aim}")
    if reading.candidate.notes:
        lines.append("  before slicing: " + "; ".join(reading.candidate.notes))
    if reading.sliced is not None:
        lines.append("  " + _against(reading, base))
    if reading.error:
        return [*lines, f"  {reading.error}"]
    if reading.skipped:
        return [*lines, f"  not read: {reading.skipped}"]
    for case in reading.cases:
        worst = sorted(case.figures, key=lambda f: -f.share)[:most]
        verdict = case.verdict if case.passes or case.verdict != "OK" else "OVER ITS LIMIT"
        lines.append(f"  {case.case}: {verdict}" + (
            f", {case.why[:300]}" if case.verdict not in ("OK", "FAIL") else "")
            + (f" (read before: {case.reused}, so not read again)" if case.reused else ""))
        lines += [f"    {f.said()}; {margin_said(f.margin)}" for f in worst]
    if reading.sliced is not None:
        lines += [f"  {line}" for line in reading.sliced.band_said()]
        lines += [f"  not read from the layers, so load takes it as asked: {line}"
                  for line in reading.sliced.unread]
        if loose := unchecked(reading.sliced.printed):
            lines.append("  below the densities the published tests reach, so unchecked by "
                         "any: " + "; ".join(loose))
    return lines


@dataclass
class _State:
    readings: list[Reading]
    calls: list[LoopCall]
    by_key: dict[str, Reading] = field(default_factory=dict)
    own: int = 0
    #: The candidates queued that haven't landed, and those landed that the model hasn't been
    #: given yet, by name; and the names as they land, from the reads' threads.
    pending: dict[str, Future[None]] = field(default_factory=dict)
    unsaid: list[str] = field(default_factory=list)
    landed: queue.Queue[str] = field(default_factory=queue.Queue)
    cancel: threading.Event = field(default_factory=threading.Event)
    reads: ThreadPoolExecutor | None = None
    #: Each candidate the Sponsor's limits ruled out before it was sliced, and why.
    ruled_out: list[str] = field(default_factory=list)
    #: Called in the loop's thread as each reading lands: the table as it fills in.
    on_land: Callable[[], None] | None = None
    #: The strategy's own (`study.strategy`): the readings whose fields are all set, which the
    #: reads' threads judge by; those its gate has seen; the strength reads made; and what gave
    #: first in each reading, by name, once read. Each under `lock`.
    lock: threading.Lock = field(default_factory=threading.Lock)
    finished: set[str] = field(default_factory=set)
    gated: set[str] = field(default_factory=set)
    reads_made: int = 0
    firsts: dict[str, GivesFirst | None] = field(default_factory=dict)
    joints: list[Any] | None = None
    places: dict[str, tuple[Callable[[Any], Any], list[Any]]] | None = None
    #: The solid pass, once read (`study.solid`); and each as-printed read whose worst lay far
    #: from every place it named, by the reading's name, each once.
    solid: SolidPass | None = None
    disagree: dict[str, Disagreement] = field(default_factory=dict)

    def done(self) -> list[Reading]:
        """The readings read through, in the candidates' order."""
        with self.lock:
            return [r for r in self.readings if r.candidate.name in self.finished]

    def land(self, name: str) -> None:
        self.pending.pop(name, None)
        self.unsaid.append(name)
        if self.on_land is not None:
            self.on_land()

    def drain(self) -> None:
        """Take what's landed off the queue, in the loop's thread."""
        while True:
            try:
                name = self.landed.get_nowait()
            except queue.Empty:
                return
            self.land(name)


def _own(part: StudyPart, whose: str | None = None
         ) -> Callable[[tuple[float, float, float]], tuple[float, float, float]]:
    """A reply's point, in the assembly's axes, in the part's own: where the assembly places it
    by its `at` and `turn`, or places `whose`, a part identical to it sharing its study. As it
    is where there's no assembly."""
    assembly, name = part.shaper.assembly, whose or part.shaper.part
    if assembly is None or name is None:
        return lambda p: p
    try:
        placed = assembly.part(name)
    except (KeyError, StopIteration, ValueError):
        return lambda p: p
    import numpy as np

    turn, at = placed.matrix(), np.asarray(placed.at, dtype=float)

    def own(point: tuple[float, float, float]) -> tuple[float, float, float]:
        back = turn.T @ (np.asarray(point, dtype=float) - at)
        return (round(float(back[0]), 3), round(float(back[1]), 3), round(float(back[2]), 3))

    return own


def _holds(part: StudyPart, candidate: Candidate) -> Callable[[Any, tuple[float, float, float]],
                                                               bool]:
    """Whether one of a candidate's regions holds a point of the part, in its own axes: a mesh
    region by its mesh."""
    from print_shop.slicer.regions import Pose

    layers = Pose.of(part.shaper.mesh, candidate.turn).layers()

    def holds(region: Any, point: tuple[float, float, float]) -> bool:
        path = candidate.meshes.get(region.name)
        in_mesh = None
        if path is not None:
            import trimesh

            solid = trimesh.load(path, force="mesh")
            if isinstance(solid, trimesh.Trimesh):
                in_mesh = (lambda p: bool(solid.contains([p])[0]))  # noqa: E731
        return bool(region.contains(point, layers, in_mesh))

    return holds


def _placing(part: StudyPart, state: _State
             ) -> tuple[Callable[[Any], Any], list[Any],
                        dict[str, tuple[Callable[[Any], Any], list[Any]]]]:
    """How a reply's points are placed in the part: its own axes, its joints, and each
    identical part's sharing the study, by its own placement, at its own joints."""
    if state.joints is None:
        state.joints = _joints(part, part.shaper.part)
    if state.places is None:
        state.places = {name: (_own(part, name), _joints(part, name)) for name in part.also}
    return _own(part), state.joints, state.places


def _only(reading: Reading, cases: set[str]) -> Reading:
    """A reading under some of its cases alone, as it was read under them."""
    return Reading(reading.candidate, reading.sliced,
                   [c for c in reading.cases if c.case in cases], reading.error,
                   reading.ruled_out, reading.skipped)


def _aims(part: StudyPart, state: _State) -> list[GivesFirst]:
    """What gives first, as the strategy targets it, each once.

    Where the solid pass named places (`study.solid`): each of them; each as-printed read's
    worst, under the cases the solid pass answered, that lies far from all of them, or at one
    but of the other kind, where the as-printed kind chooses what targets that place, each said
    (`state.disagree`); and under each case it had no answer under, as before it. As before it,
    and where it named none: in the defaults' reading, and in each read since that fails."""
    done = state.done()
    own, joints, others = _placing(part, state)
    named = list(state.solid.places) if state.solid is not None else []
    unread = set(state.solid.unread()) if state.solid is not None and named else set()
    answered = {c.name for c in part.cases} - unread
    # Each place of the solid pass's an as-printed read gave the other kind, by its identity:
    # the first such read's kind chooses there.
    relabelled: dict[int, GivesFirst] = {}
    extra: list[GivesFirst] = []
    seen: set[tuple[Any, ...]] = set()

    def first_of(key: str, reading: Reading) -> GivesFirst | None:
        if key not in state.firsts:
            state.firsts[key] = gives_first(reading, own, joints, part.name, others)
        return state.firsts[key]

    def add(first: GivesFirst) -> None:
        # Its place too: a fail at another place is what gives first there.
        at = tuple(round(v, 1) for v in first.at) if first.at is not None else None
        same = (first.what, first.way, first.place, first.joint, first.part, first.cell, at)
        if same not in seen:
            seen.add(same)
            extra.append(first)

    for reading in done:
        name = reading.candidate.name
        if not named:
            if name == DEFAULTS or reading.fails:
                first = first_of(name, reading)
                if first is not None:
                    add(first)
            continue
        if unread:
            # A case the solid pass had no answer under is read as before, alone.
            alone = _only(reading, unread)
            if name == DEFAULTS or alone.fails:
                first = first_of(f"{name} under {', '.join(sorted(unread))}", alone)
                if first is not None:
                    add(first)
        # The as-printed reads compare: only where one's worst, under the cases the solid pass
        # answered, lies far from every place it named, or is of the other kind at one, is it
        # what gives first too.
        compared = _only(reading, answered) if unread else reading
        if not compared.answered or reading.ruled_out or reading.skipped:
            continue
        first = first_of(name if not unread else f"{name} compared", compared)
        if first is None:
            continue
        far = state.disagree.get(name) or disagreement(first, named)
        if far is None:
            continue
        state.disagree[name] = far
        if far.kind == "kind":
            for place in far.near:
                relabelled.setdefault(id(place), replace(
                    place, what=first.what, cell=first.cell, printed_as=name))
        else:
            add(first)
    return [relabelled.get(id(p), p) for p in named] + extra


def _gate(loop: StudyLoop, part: StudyPart, state: _State) -> Gate:
    """Whether a candidate, sliced, gets its strength read: not where the reads so far settle
    it, nor where it's heavier and slower than a pass or saves too little against the best, nor
    past the budget (`study.strategy`). Judged against the readings read through, in the reads'
    threads, under the state's lock, so the budget is never overrun."""

    def gate(candidate: Candidate, sliced: Sliced, reads: bool) -> str:
        with state.lock:
            state.gated.add(candidate.name)
            strategy = loop.strategy
            if strategy is None or not part.cases:
                state.reads_made += int(reads)
                return ""
            done = [r for r in state.readings if r.candidate.name in state.finished]
            if candidate.name != DEFAULTS:
                # What's read before costs no strength read: only one that would is weighed.
                why = (strategy.settled(candidate, done, part.defaults)
                       or (strategy.worth(sliced.time_s, sliced.grams, done) if reads else ""))
                if why:
                    return why
            if reads:
                if state.reads_made >= strategy.most_reads:
                    return (f"its strength read would be past the budget of "
                            f"{strategy.most_reads}, all spent")
                state.reads_made += 1
            return ""

    return gate


def _joints(part: StudyPart, whose: str | None) -> list[Any]:
    """The regions round a part's joints, at the reach a point is at a joint within."""
    from print_shop.bench.printed import Settings as _Settings
    from print_shop.slicer.joints import round_joints
    from print_shop.study.strategy import JOINT_REACH_MM

    try:
        return list(round_joints(_Settings(walls=1), JOINT_REACH_MM, part.shaper.mesh,
                                 part.shaper.context, part.shaper.assembly, whose).regions)
    except Exception:  # noqa: BLE001 - a part with no joints to place has none
        return []


def _strategy_said(loop: StudyLoop, part: StudyPart, state: _State) -> list[str]:
    """The strategy as it stands: its budget, what gives first and what targets it, and each
    gap's next step."""
    strategy = loop.strategy
    if strategy is None or not part.cases:
        return []
    aims = _aims(part, state)
    lines = [f"The strategy: {strategy.said()}. {state.reads_made} of {strategy.most_reads} "
             "strength reads made."]
    if state.solid is not None:
        lines += state.solid.said(each=False)
        if state.solid.places:
            lines.append("Candidates are placed at the solid pass's places: a modifier region "
                         "of any settings at one, and the whole part's walls or shells for one "
                         "near its surface, its infill for one deep. The reads as printed "
                         "compare them.")
    lines += [f"- {a.said()}: {a.targets_said(part.may_turn and len(part.shaper.poses) > 1)} "
              "targets it" for a in aims] or ["- what gives first isn't known yet"]
    lines += [f"- {d.said()}" for d in state.disagree.values()]
    lines += [f"- {s.said()}" for s in strategy.steps(state.done(), part.defaults)]
    if state.reads_made >= strategy.most_reads:
        best = _best(state.readings)
        lines.append("The budget is spent: recommend "
                     + (f"the best pass, {best.candidate.name}" if best else "none, as nothing "
                        "passes") + ", or another that passes.")
    return lines


def _user(part: StudyPart, loop: StudyLoop, base: Reading,
          strategy_lines: list[str] | None = None) -> str:
    d = part.defaults
    joints = part.shaper.joints()
    lines = [
        f"The part: {part.name} ({part.stl.name}), printed in {part.filament or 'its filament'}, "
        f"turned {poses_said([part.turn])}, standing own {d.up or '?'} up.",
        f"Its profile's own settings: {d.said()}; walls laid "
        f"{part.wall_sequence or 'as the profile says'}. A bead's spacing is "
        f"{wall_thickness(1, float(d.line_width or 0.45), float(d.layer_height or 0.2)):.2f} mm: "
        "a region holds one wall of its own for each two of them across its depth in the part.",
        *(["Its load cases, each read by load on the part as printed:",
           *(f"- {c.said()}" for c in part.cases)] if part.cases else [
            "It has no load cases: it's studied for time, grams and finish only, the wall "
            "order and the shells as much as the infill. A candidate passes on its slice, and "
            "the trade-off is time against grams."]),
        *([f"The Sponsor's limits, binding: {part.limits.said()}. A candidate past what's "
           "known before slicing is refused; one Orca slices past the time or grams is ruled "
           "out, and can't be recommended."] if part.limits.given() else []),
        "Its joints, each a region can be put round (`regions: [{\"joints\": [NAME], "
        "\"margin\": MM, \"faces\": true, ...settings}]`):",
        *(f"- {name}: {said}" if name else f"- ({said})" for name, said in joints),
    ]
    if not joints:
        lines.append("- none named in its context or assembly")
    lines.append("The poses it may print in, each that fits the bed, turned about its up axis "
                 "where it must to fit (turn, then overhang, plate contact and height):")
    lines += [f"- {poses_said([p.rotation_deg])}: {p.overhang_area_mm2:g} mm2 overhang, "
              f"{p.bed_contact_area_mm2:g} mm2 on the plate, {p.height_mm:g} mm tall"
              for p in part.poses] or [f"- {poses_said(part.shaper.poses)}"]
    lines += ["", f"The defaults, read ({loop.max_candidates} candidates of your own at most; "
                  f"settings are {', '.join(OWN)}):", *reading_said(base, None, most=6)]
    if strategy_lines:
        lines += ["", *strategy_lines]
    if part.lessons:
        lines += ["", "Kept lessons from studies of parts like this one:",
                  *(f"- {line}" for line in part.lessons)]
    return "\n".join(lines)


def run(loop: StudyLoop, part: StudyPart, stop: threading.Event | None = None,
        progress: Callable[[StudyResult], None] | None = None) -> StudyResult:
    """The study, to `recommend`, a limit or `stop`. It never raises for the model: a failure is
    an ending, with the table read so far."""
    started = time.monotonic()
    first = Candidate(DEFAULTS, Settings(), turn=part.turn,
                      why="the profile's own settings, read first by code")
    state = _State(readings=[Reading(first)], calls=[],
                   reads=ThreadPoolExecutor(max_workers=max(1, loop.max_candidates),
                                            thread_name_prefix="study-read"))
    # The solid pass, beside the defaults' read: neither waits for the other, and the model
    # starts from both (`study.solid`). It's never a strength read, so no gate counts it.
    solid_reads = ThreadPoolExecutor(max_workers=1, thread_name_prefix="study-solid-pass")
    solid = (solid_reads.submit(read_solid, part, state.cancel, _placing(part, state))
             if loop.strategy is not None and part.cases and part.solid is not None else None)
    part.larger = {}
    if progress is not None:
        # The table from the start, every row reading: so a wait for a host's room before the
        # first reading lands is in study.md too (mqucifer/print-shop#429).
        progress(StudyResult("reading", state.readings, state.calls, 0, 0.0, loop.model,
                             budget=part.slots.said(), most_at_once=part.slots.most,
                             limits=part.limits.said(), waiting=_waiting(part)))

    def solid_read() -> None:
        assert solid is not None
        try:
            state.solid = solid.result()
        except Exception as exc:  # noqa: BLE001 - a solid pass that fails is said
            state.solid = SolidPass(error=f"{type(exc).__name__}: {exc}"[:400])
        project(part, state.solid)

    try:
        # Where a host states a load's larger memory, the defaults wait for the solid pass, so a
        # large part's reads as printed start there, never failing here first
        # (mqucifer/print-shop#423); else neither waits for the other.
        first_solid = solid is not None and projects(part)
        if first_solid:
            solid_read()
        base = read_candidate(part, first, gate=_gate(loop, part, state))
        if solid is not None and not first_solid:
            solid_read()
    except BaseException:
        _stop_all(part, state)
        solid_reads.shutdown(wait=True, cancel_futures=True)
        raise
    solid_reads.shutdown(wait=False)
    state.readings[0] = base
    with state.lock:
        state.finished.add(DEFAULTS)
    state.by_key[base.candidate.key()] = base
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": _SYSTEM},
        {"role": "user", "content": _user(part, loop, base, _strategy_said(loop, part, state))},
    ]
    model_calls = 0

    def outcome(why: str, **done: Any) -> StudyResult:
        strategy = loop.strategy if part.cases else None
        aims = _aims(part, state) if strategy is not None else []
        untried = (strategy.untried(state.done(), part.defaults, part.turn, aims,
                                    state.reads_made, lambda c: _holds(part, c),
                                    part.may_turn and len(part.shaper.poses) > 1)
                   if strategy is not None and why != "reading" else [])
        return StudyResult(why, state.readings, state.calls, model_calls,
                           round(time.monotonic() - started, 1), loop.model, **done,
                           budget=part.slots.said(), most_at_once=part.slots.most,
                           limits=part.limits.said(), ruled_out=list(state.ruled_out),
                           strategy=strategy.said() if strategy is not None else "",
                           gives_first=[a.plain() for a in aims],
                           strength_reads=state.reads_made, untried=untried,
                           solid=state.solid.plain() if state.solid is not None else {},
                           disagree=[d.plain() for d in state.disagree.values()],
                           waiting=_waiting(part))

    def so_far() -> None:
        assert progress is not None
        progress(outcome("reading"))

    if progress is not None:
        state.on_land = so_far
        so_far()

    def ended(why: str, **done: Any) -> StudyResult:
        # What's queued and not begun isn't read; what's running is waited for, as a container
        # can't be stopped mid-solve and still say what it read.
        state.cancel.set()
        if state.reads is not None:
            state.reads.shutdown(wait=True, cancel_futures=True)
        for reading in state.readings:
            # Never sliced: a reading whose loads were cut off says so as it's read.
            if reading.sliced is None and not reading.error:
                reading.error = CUT_OFF
        return outcome(why, **done)

    try:
        part.limits.check(Candidate(DEFAULTS, part.defaults), part.defaults, part.wall_sequence)
    except OutOfLimits as exc:
        base.ruled_out = "; ".join(w for w in (base.ruled_out, f"the profile's own: {exc}") if w)
    if base.error:
        # The part and the profiles are every candidate's: what refuses the defaults, such as a
        # plate that won't take the filament, refuses them all. One no host could take, as one
        # that waited its bound for a host's room, wasn't read (mqucifer/print-shop#429).
        how = "weren't read" if base.error.startswith("not read") else "couldn't be sliced"
        return ended(f"the profile's own settings {how}, so nothing was studied: "
                     f"{base.error}"[:800])
    try:
        while True:
            if stop is not None and stop.is_set():
                return ended("stopped")
            if model_calls >= loop.max_calls:
                return ended(f"past its limit of {loop.max_calls} calls, with no recommendation")
            if time.monotonic() - started > loop.max_seconds:
                return ended(f"past its limit of {loop.max_seconds:g} s, with no recommendation")
            try:
                message = loop.chat(messages, TOOLS)
            except CutOff as exc:
                model_calls += 1
                state.calls.append(LoopCall(tool="(model)", arguments={}, result=f"cut off: {exc}",
                                            seconds=exc.info.seconds))
                messages.append({"role": "user", "content": (
                    f"Your last answer was cut off at its output limit ({exc}). Answer with one "
                    "tool call, and keep your reasoning short.")})
                continue
            except Stopped:
                return ended("stopped")
            except TimedOut as exc:
                return ended(f"the model {exc}")
            except Exception as exc:  # noqa: BLE001 - the model failing is an ending, said
                return ended(f"the model couldn't be reached: {type(exc).__name__}: {exc}"[:300])
            model_calls += 1
            calls = list(message.get("tool_calls") or [])
            messages.append({"role": "assistant", "content": message.get("content") or "",
                             **({"tool_calls": calls} if calls else {})})
            if not calls:
                messages.append({"role": "user", "content": "Call a tool. End with `recommend`."})
                continue
            for call in calls:
                if stop is not None and stop.is_set():
                    return ended("stopped")
                name = str(call["function"]["name"])
                began = time.monotonic()
                done: dict[str, Any] | None = None
                try:
                    args = json.loads(call["function"].get("arguments") or "{}")
                    if not isinstance(args, dict):
                        raise ValueError("the arguments are an object")
                    result, done = _tool(loop, part, state, name, args, started, stop)
                except (json.JSONDecodeError, TypeError, KeyError, ValueError,
                        AttributeError) as exc:
                    # Arguments that aren't of the tools' shape are refused to the model, never a
                    # crash: the first real run's lessons came as words alone.
                    said = (str(exc) if isinstance(exc, ValueError)
                            else f"{type(exc).__name__}: {exc}")
                    args, result = {}, f"refused: {said}"
                state.calls.append(LoopCall(tool=name, arguments=args, result=result,
                                            seconds=round(time.monotonic() - began, 2)))
                messages.append({"role": "tool", "tool_call_id": call.get("id", name),
                                 "content": result})
                if done is not None:
                    return ended("recommended", **done)
    except BaseException as exc:
        # An interrupt, or what no tool answers for (a mesh that won't write, a full disk):
        # nothing is left running, and the table so far is written, before it's raised.
        _stop_all(part, state)
        for reading in state.readings:
            # Never sliced: a reading whose loads were cut off says so as it's read.
            if reading.sliced is None and not reading.error:
                reading.error = CUT_OFF
        if progress is not None:
            with contextlib.suppress(Exception):
                progress(outcome(f"stopped by {type(exc).__name__}: {exc}"[:300]))
        raise


def _stop_all(part: StudyPart, state: _State) -> None:
    """Stop everything the study is reading: Orca's slices, its containers, and its slots."""
    state.cancel.set()
    for stopping in (getattr(part.slicing, "stop", None), getattr(part.loading, "stop", None),
                     getattr(part.solid, "stop", None), getattr(part.slots, "stop", None)):
        if callable(stopping):
            with contextlib.suppress(Exception):
                stopping()
    if state.reads is not None:
        state.reads.shutdown(wait=True, cancel_futures=True)


def _tool(loop: StudyLoop, part: StudyPart, state: _State, name: str, args: dict[str, Any],
          started: float = 0.0, stop: threading.Event | None = None,
          ) -> tuple[str, dict[str, Any] | None]:
    if name == "published":
        pattern = args.get("pattern")
        return published(str(pattern) if pattern else None, part.material,
                         float(part.defaults.line_width or 0.45),
                         float(part.defaults.layer_height or 0.2)), None
    if name == "read":
        return _read(loop, part, state, args), None
    if name == "wait":
        return _wait(loop, state, started, stop, part), None
    if name == "past_studies":
        lines = ["Kept lessons for parts with these keys "
                 f"({', '.join(part.keys) or 'no traits or joints'}):",
                 *(f"- {line}" for line in part.lessons or ("none",)),
                 "Earlier studies of parts with them:",
                 *(f"- {line}" for line in part.earlier or ("none",))]
        return "\n".join(lines), None
    if name == "recommend":
        state.drain()
        if state.pending:
            return (f"refused: {', '.join(state.pending)} still reading: `wait` for "
                    f"{'them' if len(state.pending) > 1 else 'it'} first", None)
        if state.unsaid:
            # Landed, and never seen: each is given now, and the model recommends again.
            return ("refused: these landed and you haven't read them yet; recommend again with "
                    "them in hand:\n" + "\n".join(
                        _landed_said(state, _strategy_said(loop, part, state))), None)
        return _recommend(loop, state, args, part)
    return f"no tool {name!r}: published, read, wait, past_studies or recommend", None


def _read(loop: StudyLoop, part: StudyPart, state: _State, args: dict[str, Any]) -> str:
    """Queue a candidate: it's read on the reads' threads, within the host's budget, and the
    model goes on. Its row is in the table from now, so the table's order is the order it was
    asked in, whatever order the readings land in."""
    state.drain()
    if state.own >= loop.max_candidates:
        return (f"refused: {state.own} candidates of your own is the most. Recommend one of "
                "those read.")
    candidate = part.shaper.candidate(f"c{state.own + 1}", args)
    if not part.may_turn and tuple(candidate.turn) != tuple(part.turn):
        # Held whatever the strategy knows: with nothing answered it would allow any move.
        raise ValueError(f"the request holds the part in its pose, {poses_said([part.turn])}: "
                         "no other turn is read")
    try:
        part.limits.check(candidate, part.defaults, part.wall_sequence)
    except OutOfLimits as exc:
        # Kept for the table: what was asked, and the limit that ruled it out.
        state.ruled_out.append(f"{candidate.said()}: {exc}")
        raise
    same = state.by_key.get(candidate.key())
    if same is not None:
        if same.candidate.name in state.pending:
            return f"that's {same.candidate.name}, queued already: `wait` for its reading"
        return (f"that's {same.candidate.name}, read already:\n"
                + "\n".join(reading_said(same, state.readings[0])))
    strategy = loop.strategy if part.cases else None
    if strategy is not None:
        # Inside the strategy: what it makes stronger is what gives first, the reads so far
        # don't settle it, and the budget has room (`study.strategy`).
        aim = strategy.check(candidate, part.defaults, part.turn, _aims(part, state),
                             _holds(part, candidate),
                             part.may_turn and len(part.shaper.poses) > 1)
        candidate = replace(candidate, aim=aim)
        if why := strategy.settled(candidate, state.done(), part.defaults):
            raise ValueError(f"not read, as it's {why}")
        with state.lock:
            waiting = [n for n in state.pending if n not in state.gated]
            made = state.reads_made
        if made + len(waiting) >= strategy.most_reads:
            if waiting:
                raise ValueError(
                    f"the budget of {strategy.most_reads} strength reads is held: {made} made, "
                    f"and {', '.join(waiting)} not yet sliced, which may take the rest. `wait` "
                    "for them: one the strategy drops gives its read back")
            best = _best(state.readings)
            raise ValueError(
                f"the budget of {strategy.most_reads} strength reads is spent: recommend "
                + (f"the best pass, {best.candidate.name}, or another that passes" if best
                   else "none, as nothing read passes"))
    state.own += 1
    reading = Reading(candidate)
    state.readings.append(reading)
    state.by_key[candidate.key()] = reading
    assert state.reads is not None
    name = candidate.name

    def read() -> None:
        try:
            found = read_candidate(part, candidate, state.cancel, _gate(loop, part, state))
            with state.lock:
                # What keeps it from passing first, then what it read.
                reading.skipped, reading.error = found.skipped, found.error
                reading.ruled_out = found.ruled_out
                reading.cases, reading.sliced = found.cases, found.sliced
        finally:
            with state.lock:
                state.finished.add(name)
                state.gated.add(name)
            state.landed.put(name)

    state.pending[name] = state.reads.submit(read)
    notes = [f"  before slicing: {'; '.join(candidate.notes)}"] if candidate.notes else []
    if candidate.aim:
        notes.append(f"  the strategy: {candidate.aim}")
    return "\n".join([
        f"queued {name}: {candidate.said()}", *notes,
        f"Reading or queued: {', '.join(state.pending)}, within the host's budget "
        f"({part.slots.said()}). Queue more you'd read anyway, or `wait` for readings "
        "as they land."])


def _landed_said(state: _State, strategy: list[str] | None = None) -> list[str]:
    """Each reading landed that the model hasn't been given, in the candidates' order, with what
    Orca built in its regions; then the trade-off so far."""
    order = {r.candidate.name: k for k, r in enumerate(state.readings)}
    names = sorted(state.unsaid, key=lambda n: order[n])
    state.unsaid.clear()
    lines = []
    for name in names:
        reading = state.readings[order[name]]
        lines += reading_said(reading, state.readings[0])
        if reading.sliced is not None and reading.sliced.regions:
            lines += ["  What Orca built in each region:",
                      *(f"    {line}" for line in reading.sliced.regions[:24])]
    best = front(state.readings)
    if best:
        lines.append("The trade-off so far, the candidates no other passing one beats on time, "
                     "grams and margin at once: " + "; ".join(
                         f"{r.candidate.name} ({_minutes(r.sliced.time_s if r.sliced else None)}"
                         f", {r.sliced.grams if r.sliced else '?'} g, "
                         f"{margin_said(r.margin or 0)})" for r in best)
                     + (". It's open between them." if len(best) > 1 else "."))
    else:
        lines.append("Nothing read so far passes every case.")
    if state.pending:
        lines.append(f"Still reading: {', '.join(state.pending)}.")
    return lines + list(strategy or ())


def _wait(loop: StudyLoop, state: _State, started: float,
          stop: threading.Event | None, part: StudyPart | None = None) -> str:
    """The readings landed since the model was last given any, waiting for one where none has:
    no longer than the study's own time, and not past `stop`."""
    state.drain()
    while not state.unsaid and state.pending:
        if (stop is not None and stop.is_set()) or (
                time.monotonic() - started > loop.max_seconds):
            return "nothing landed before the study's limit"
        try:
            name = state.landed.get(timeout=1.0)
        except queue.Empty:
            continue
        state.land(name)
        state.drain()
    if not state.unsaid:
        return "nothing is reading: queue a candidate with `read`, or recommend one"
    return "\n".join(_landed_said(
        state, _strategy_said(loop, part, state) if part is not None else None))


def _recommend(loop: StudyLoop, state: _State, args: dict[str, Any],
               part: StudyPart | None = None) -> tuple[str, dict[str, Any] | None]:
    chosen = str(args["candidate"]).strip()
    names = {r.candidate.name: r for r in state.readings}
    # A budget spent leaves no strength read for candidates of its own.
    spent = (loop.strategy is not None and part is not None and bool(part.cases)
             and state.reads_made >= loop.strategy.most_reads)
    if state.own < loop.least_own and state.own < loop.max_candidates and not spent:
        return (f"refused: read at least {loop.least_own} candidates of your own first "
                f"({state.own} so far): the study is of the settings, not the defaults "
                "restated", None)
    if chosen in state.pending:
        return (f"refused: {chosen} is still reading: `wait` for it first", None)
    if chosen != "none":
        reading = names.get(chosen)
        if reading is None:
            return (f"refused: no candidate {chosen!r} was read: {', '.join(names)}", None)
        if not reading.passes:
            return (f"refused: {chosen} doesn't pass every case: {reading.why_not()}"[:600],
                    None)
    elif any(r.passes for r in state.readings):
        return ("refused: " + ", ".join(r.candidate.name for r in state.readings if r.passes)
                + " pass every case: recommend one of them", None)
    lessons = []
    for item in args.get("lessons") or ():
        if isinstance(item, str):
            # A lesson as words alone, as the real model gave one: its text, shown by the study.
            item = {"text": item, "shown_by": []}
        if not isinstance(item, dict):
            return ("refused: each lesson is {\"text\": ..., \"shown_by\": [candidates]}", None)
        shown = [str(n) for n in item.get("shown_by") or ()]
        if unknown := [n for n in shown if n not in names]:
            return (f"refused: a lesson's shown_by names {', '.join(unknown)}, not read", None)
        if not str(item.get("text", "")).strip():
            return ("refused: a lesson has its text", None)
        lessons.append({"text": str(item["text"]).strip(), "shown_by": shown})
    return (f"recommended: {chosen}", {"recommended": None if chosen == "none" else chosen,
                                        "reason": str(args["reason"]).strip(),
                                        "lessons": lessons})
