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
- **`measure`**: the part at points of its own axes, by the bench's `measure`: the section through
  each, the nearest edges and corners with their radius and distance, and how deep each lies
  against the defaults' skin (`study.sees`, mqucifer/print-shop#478). And, where it takes images,
  the model is sent a cut through the part at each limiting place, the defaults' before its
  first turn and each candidate's as it lands, the place marked with its load's way and the
  candidate's regions drawn (`StudyPart.picturing`);
- **`recommend`**: one candidate read, or none, with the reason, and what it found, as lessons
  for later parts. It ends the loop. Code refuses one that fails a case or has no answer under
  one, and one before the model has read `LEAST_OWN` candidates of its own: it's there to study
  the settings, not to restate them.

**The model proposes inside a stated strategy** (`study.strategy`, mqucifer/print-shop#384):
each candidate is sliced before its strength read, and one heavier and slower than a pass, or
saving too little, is dropped without one, but under a thin margin one stronger where the thin
pass gives first is read against the passes with the margin alone, and where the budget can't
read every candidate sliced, the reads go by the model's rank, then the lightest first
(mqucifer/print-shop#440); a solid pass, the part read solid under each case
before any as-printed read and outside the budget, says where it gives first, near its surface
or deep (`study.solid`, mqucifer/print-shop#403), and where an as-printed read's worst lies far
from all of them, that's said and targeted too; a candidate may make stronger only what gives
first, there; where the defaults pass without the margin, the defaults plus a region at each
place that keeps them from it are read first, combined where each gives its own place the
margin, and the whole part's settings only where no region gives it (mqucifer/print-shop#469);
one the reads so far settle isn't read; the gap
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
import math
import queue
import shlex
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from print_shop.bench import host, infill
from print_shop.bench.as_printed import wall_thickness
from print_shop.bench.assembly import Material
from print_shop.bench.budget import LOAD_CORES, SLICE_CORES, Budget, Slots, megabytes
from print_shop.bench.job import HostLost
from print_shop.bench.job import Stopped as JobStopped
from print_shop.bench.pool import NoPlace, NoRoomInTime, Pool
from print_shop.bench.printed import Settings
from print_shop.core.state import Orientation
from print_shop.expert.client import CutOff, LLMConfig, Stopped, TimedOut, chat_with_tools
from print_shop.expert.malformed import MALFORMED_RETRIES, Malformed, with_note
from print_shop.setup.proposal import LoopCall
from print_shop.slicer.regions import (
    INFILL_LINES,
    chords,
    infill_depth,
    walls_depth,
    walls_held,
)
from print_shop.study.candidate import (
    DEFAULTS,
    JOINT_ONLY,
    OWN,
    PATTERNS,
    WALL_SEQUENCES,
    WALLS,
    Candidate,
    Shaper,
    poses_said,
)
from print_shop.study.known import Known, MemoryKnown
from print_shop.study.limits import Limits, OutOfLimits
from print_shop.study.published import published
from print_shop.study.reading import (
    NO_HOST,
    NO_ROOM,
    Case,
    CaseRead,
    Loading,
    Reading,
    Sliced,
    Slicing,
    figures,
    margin_said,
    provisional,
    unchecked,
)
from print_shop.study.sees import (
    MOST_MEASURED,
    MOST_PICTURES,
    MOST_POINTS,
    SHOWN_BEFORE,
    Measuring,
    Picture,
    Picturing,
    Place,
    measured_said,
    merged,
    message,
    toward,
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
from print_shop.study.strategy import (
    NOISE,
    PLACE_MM,
    PROVISIONAL,
    THIN_MARGIN,
    UNCHECKED,
    Choice,
    GivesFirst,
    Strategy,
    choose,
    fixes,
    gives_first,
    has_margin,
    joint_of,
    limiting,
    moves,
    on_defaults,
    provisional_margin,
    read_order,
    rests_said,
    stronger_at,
    thin,
    unchecked_margin,
)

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
    "pointed there, and rank what you queue past it: the reads go by your rank, then the "
    "lightest first. "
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
    "candidate between. Where the lightest pass's worst figure is close to its limit (its "
    "margin thin), read a stronger candidate that targets what gives first in it, though it's "
    "heavier, each such candidate, not only the first; and put a modifier region at each place "
    "the solid pass found loaded, the most "
    "loaded first; where the defaults pass without the margin, the defaults plus a region at "
    "each place that keeps them from it come first, and the whole part's settings only where "
    "no region gives it: the study doesn't end while its budget has reads and one of these is "
    "open, and builds one itself where you recommend without. Once every candidate you queued has "
    "landed, `recommend` the pass the rule picks (the lightest with the margin it asks, else "
    "the one with the most margin), with your reason against the defaults, and what "
    f"you found as lessons for later parts like this. Read at least {LEAST_OWN} candidates of "
    "your own first. Nothing is printed: the Sponsor decides at the gate."
)
#: When to look and to measure (mqucifer/print-shop#478), said where the study has them.
_LOOK = (
    " You're sent a cut through the part at each limiting place, the defaults' first and each "
    "candidate's as it lands, the place ringed and its load's way drawn: look at it before you "
    "propose a region there, for what the place is, a sharp inside corner, a rounded one, a thin "
    "wall or a thick section."
)
_MEASURE = (
    " `measure` a place before you propose a region at it: the section through it, the nearest "
    "edge or corner with its radius and distance, and how deep it lies against the skin. Size "
    "the region to the section measured, its radius and depth to what's there, and say in its "
    "`reason` what you measured."
)


def _fn(name: str, description: str, properties: dict[str, Any],
        required: list[str]) -> dict[str, Any]:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required,
                       "additionalProperties": False}}}


_TEXT = {"type": "string", "maxLength": 400}
_NUMBER = {"type": "number"}
#: The model's reason, under one name in every study tool that asks for one
#: (mqucifer/print-shop#504): `read` and each region called it `why` and `recommend` `reason`,
#: and a model that mixed the two up wrote a call that was refused.
REASON = "reason"
#: The part's own settings, at the top of `read`'s arguments as of each region's: one name and
#: one place for a setting wherever it's given (mqucifer/print-shop#504). Nested under `read`'s
#: `settings`, `pattern` at its top level, as `published` and a region take it, was refused.
_OWN: dict[str, Any] = {
    "walls": {"type": "integer"}, "top": {"type": "integer"}, "bottom": {"type": "integer"},
    "infill": _NUMBER, "pattern": {"type": "string", "enum": list(PATTERNS)},
    "infill_angle": _NUMBER,
}
_POINT = {"type": "array", "items": _NUMBER, "minItems": 3, "maxItems": 3}
#: A region round joints reaches `depth` into the part from their faces: never `margin`, which
#: in the study is a figure's room under its limit.
_REGION = {"type": "object", "properties": {
    "name": {"type": "string", "maxLength": 40}, REASON: _TEXT,
    "joints": {"description": "\"all\", or the joints' names, for a region round each"},
    "depth": {**_NUMBER, "description": "how far a region round joints reaches into the part "
              "from their faces, in mm"},
    "faces": {"type": "boolean"},
    "box": {"type": "array", "items": _POINT, "minItems": 2, "maxItems": 2},
    "cylinder": {"type": "object"},
    "layers": {"type": "array", "items": _NUMBER, "minItems": 2, "maxItems": 2},
    **_OWN,
}, "additionalProperties": False}

#: The tools, as the model is given them.
TOOLS: list[dict[str, Any]] = [
    _fn("published", "What the published tests say of a pattern, or of each load reads: which "
        "way its lines run and build walls, how stiff it is at 20, 40 and 60%, what strain it "
        "takes, and from what density a test checks it; the walls' thickness by count; Orca's "
        "own words for each wall order.",
        {"pattern": {"type": "string", "enum": list(PATTERNS)}}, []),
    _fn("read", "Queue a candidate, to be sliced through Orca for its time and grams and read "
        "with load under each of the part's load cases: it replies at once, and `wait` gives its "
        "reading as it lands. Give only what differs from the defaults: the part's settings "
        "here, and each region's in it. A region with walls of "
        "its own is walled round its own outline from every side, so it holds one wall for each "
        "two bead spacings of its depth in the part (a face mesh 1 mm deep holds 1): choose its "
        "depth and walls together. One asking more than it holds is refused before "
        "it's sliced, saying what fits. A region at a place is read at least 3 of load's "
        "elements across, or has no answer: size it to the section it's in, across its whole "
        "width and depth through the place and along the part by at least its depth either "
        "side, as a small patch barely lowers a bent section's strain. Where the budget can't "
        "read every candidate queued, "
        "each is sliced and the reads go by `rank` (1 first: what most likely gains margin for "
        "each gram), then the lightest first.",
        {REASON: _TEXT, "rank": {"type": "integer", "minimum": 1}, **_OWN,
         "wall_sequence": {"type": "string", "enum": list(WALL_SEQUENCES)},
         "turn": {"type": "array", "items": _NUMBER, "minItems": 3, "maxItems": 3},
         "regions": {"type": "array", "maxItems": 8, "items": _REGION}},
        [REASON]),
    _fn("wait", "Wait for a queued candidate to land, and read each that has: its time and "
        "grams, each case's worst figures against their limits, where and which way, what Orca "
        "built in each region, and the trade-off so far.", {}, []),
    _fn("past_studies", "The lessons kept from studies of parts with this part's traits and "
        "joints, and what those studies recommended.", {}, []),
    _fn("measure", "Measure the part at points of its own axes, as a region's are given: the "
        "part's section through each, its shortest chord; the nearest edges and corners, inside "
        "or outside, sharp or rounded, with their radius and distance; and how deep each lies "
        "under its nearest face, in the defaults' skin or in their core. Measure a place before "
        f"you propose a region at it, and size the region to the section measured. "
        f"{MOST_POINTS} points a call at the most, and {MOST_MEASURED} a study.",
        {"points": {"type": "array", "items": _POINT, "minItems": 1, "maxItems": MOST_POINTS}},
        ["points"]),
    _fn("recommend", "The candidate to print with, `recommended` by its name (or \"none\" "
        "where none passes), your reason against the defaults, and what you found as lessons "
        "for later parts. Ends the study.",
        {"recommended": {"type": "string", "maxLength": 40},
         REASON: {"type": "string", "maxLength": 1200},
         "lessons": {"type": "array", "maxItems": 4, "items": {
             "type": "object", "additionalProperties": False, "required": ["text", "shown_by"],
             "properties": {"text": _TEXT, "shown_by": {"type": "array", "items": {
                 "type": "string", "maxLength": 40}, "maxItems": 6}}}}},
        ["recommended", REASON]),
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
    #: A turn the model answered with a broken tool call, which the server refused, is asked
    #: again this many times running before the study ends on it (mqucifer/print-shop#501).
    malformed_retries: int = MALFORMED_RETRIES
    #: The strategy the model proposes inside, where the part has load cases
    #: (`study.strategy`): None reads what the model asks, as before it.
    strategy: Strategy | None = field(default_factory=Strategy)
    #: Whether the model takes images (mqucifer/print-shop#478): where it doesn't, no picture is
    #: sent, the text says so, and the study runs as before; and where that was read, or why it
    #: couldn't be (LiteLLM's `supports_vision`, `rounds.send.vision_in`). Where it can't be
    #: told, pictures are sent, and a model that rejects them goes on with none (`run`).
    sees: bool = True
    sees_why: str = ""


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
    #: How a candidate's limiting places are drawn (`sees.BenchRender`), and how the part is
    #: measured (`sees.BenchMeasure`), mqucifer/print-shop#478: None draws none, and offers no
    #: `measure`, as before.
    picturing: Picturing | None = None
    measuring: Measuring | None = None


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
    #: The passes the person chooses between, side by side, and the one the rule recommends
    #: (`study.strategy.choose`, mqucifer/print-shop#433): {} where the part has no load cases.
    choice: dict[str, Any] = field(default_factory=dict)
    #: Each host whose room a read waits for now, and what it needs and has there
    #: (`Pool.waiting`, mqucifer/print-shop#429).
    waiting: list[str] = field(default_factory=list)
    #: The part's load cases, by name: each candidate's reads, one a case, as its README counts
    #: them where one found no host (`review.failed_reads`, mqucifer/print-shop#467).
    cases: list[str] = field(default_factory=list)
    #: Where the study had pictures to send but sent none, or stopped sending them, why
    #: (mqucifer/print-shop#478): "" where it sent them, or had none.
    pictures: str = ""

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
            return f"{NO_ROOM} {case.name}: {exc}"[:600]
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
            return f"{NO_HOST} {case.name}: {exc}"[:400]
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
        # A stand-in's worst and its own reasons, beside the part's, never judged
        # (mqucifer/print-shop#497).
        theirs = max(case.stand_ins, key=lambda f: f.share, default=None)
        if theirs is not None:
            lines.append(f"    beside it, a stand-in's, never judged: {theirs.said()}; "
                         f"{margin_said(theirs.margin)}")
        lines += [f"    beside it: {said}"[:600] for said in case.beside]
    if reading.sliced is not None:
        lines += [f"  {line}" for line in reading.sliced.band_said()]
        lines += [f"  not read from the layers, so load takes it as asked: {line}"
                  for line in reading.sliced.unread]
        if loose := unchecked(reading.sliced.printed):
            lines.append("  below the densities the published tests reach, so unchecked by "
                         "any: " + "; ".join(loose))
        if rough := provisional(reading.sliced.printed):
            lines.append(f"  below the densities the published tests reach, {PROVISIONAL}: "
                         + "; ".join(rough))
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
    #: Each open target the study built a candidate for itself, as the model ended without one
    #: (mqucifer/print-shop#433), by its key: the target in words, and the candidate's name, or
    #: why none could be built. Each is built once.
    built: dict[str, tuple[str, str]] = field(default_factory=dict)
    #: Each candidate sliced and weighed that waits for a strength read where the budget may not
    #: read every one, by its place in the reads (`strategy.read_order`); and the condition,
    #: under `lock`, that a gate or a read's end notifies (mqucifer/print-shop#440).
    asking: dict[str, tuple[float, ...]] = field(default_factory=dict)
    ready: threading.Condition = field(init=False)
    #: Where the defaults pass without the margin the rule counts (mqucifer/print-shop#469):
    #: each place that keeps them from it, their worst under each case (`strategy.limiting`),
    #: which the defaults plus a region there target first; and the study's own candidates so
    #: queued as it began.
    regions_first: bool = False
    limiting: list[GivesFirst] = field(default_factory=list)
    queued_first: list[str] = field(default_factory=list)
    #: The readings landed and said whose limiting places aren't drawn for the model yet, by
    #: name; and each `measure` asked, by its points, with what it said (mqucifer/print-shop#478).
    to_show: list[str] = field(default_factory=list)
    measured: dict[str, str] = field(default_factory=dict)
    #: Why the pictures were dropped, where the model rejected a turn with them: "" until then.
    blind: str = ""

    def __post_init__(self) -> None:
        self.ready = threading.Condition(self.lock)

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


def _aims(part: StudyPart, state: _State, done: list[Reading] | None = None
          ) -> list[GivesFirst]:
    """What gives first, as the strategy targets it, each once.

    Where the solid pass named places (`study.solid`): each of them; each as-printed read's
    worst, under the cases the solid pass answered, that lies far from all of them, or at one
    but of the other kind, where the as-printed kind chooses what targets that place, each said
    (`state.disagree`); and under each case it had no answer under, as before it. As before it,
    and where it named none: in the defaults' reading, and in each read since that fails. Of
    `done`, the readings read through, where they're in hand: else the state's own."""
    done = state.done() if done is None else done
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
    found = [relabelled.get(id(p), p) for p in named] + extra
    # Each place that keeps passing defaults from the margin, which a region there alone
    # targets (mqucifer/print-shop#469).
    return found + [p for p in state.limiting if p not in found]


#: What a candidate waiting for its strength read says where the study ends first.
ENDED_FIRST = "the study ended before its strength read"


def _gate(loop: StudyLoop, part: StudyPart, state: _State) -> Gate:
    """Whether a candidate, sliced, gets its strength read: not where the reads so far settle
    it, nor where it's heavier and slower than a pass or saves too little against the best, nor
    past the budget (`study.strategy`). Under a thin margin, one stronger than the thin pass
    where it gives first is weighed only against the passes with the margin
    (mqucifer/print-shop#440). Where the budget may not read every candidate queued, the reads
    go by the model's rank, then the lightest first (`strategy.read_order`): one waits while a
    candidate still to be sliced may come before it, and isn't read where those before it take
    every read left. Judged against the readings read through, in the reads' threads, under the
    state's lock, so the budget is never overrun."""

    def weighed(candidate: Candidate, sliced: Sliced, reads: bool, strategy: Strategy) -> str:
        """Why the reads so far drop it, under the lock; "" where they don't."""
        if candidate.name == DEFAULTS:
            return ""
        done = [r for r in state.readings if r.candidate.name in state.finished]
        # What's read before costs no strength read: only one that would is weighed. One queued
        # to take an open target is read though it's heavier than a pass: what's asked of it is
        # its margin (mqucifer/print-shop#433). And under a thin margin, so is one stronger
        # than the thin pass where it gives first, but against a pass with the margin
        # (mqucifer/print-shop#440).
        exploring = bool(candidate.explores)
        try:
            under_thin = not exploring and bool(_thin_explores(loop, part, state, candidate,
                                                               done))
        except Exception:  # noqa: BLE001 - where it can't be told, it's weighed as any is
            under_thin = False
        return (strategy.settled(candidate, done, part.defaults, exploring, under_thin)
                or (strategy.worth(sliced.time_s, sliced.grams, done, under_thin)
                    if reads and not exploring else ""))

    def gate(candidate: Candidate, sliced: Sliced, reads: bool) -> str:
        name = candidate.name
        with state.ready:
            try:
                strategy = loop.strategy
                if strategy is None or not part.cases:
                    state.reads_made += int(reads)
                    return ""
                if why := weighed(candidate, sliced, reads, strategy):
                    return why
                if not reads:
                    return ""
                asked = next((k for k, r in enumerate(state.readings)
                              if r.candidate.name == name), len(state.readings))
                place = read_order(candidate.rank, sliced.grams, sliced.time_s, asked)
                state.asking[name] = place
                seen = len(state.finished)
                while True:
                    left = strategy.most_reads - state.reads_made
                    if left <= 0:
                        return (f"its strength read would be past the budget of "
                                f"{strategy.most_reads}, all spent")
                    if state.cancel.is_set():
                        return ENDED_FIRST
                    if len(state.finished) != seen:
                        # A reading landed while it waited: it may settle it now.
                        seen = len(state.finished)
                        if why := weighed(candidate, sliced, reads, strategy):
                            return why
                    before = sorted((p, n) for n, p in state.asking.items() if p < place)
                    unsliced = [r.candidate for r in state.readings
                                if r.candidate.name not in state.finished
                                and r.candidate.name not in state.gated
                                and r.candidate.name not in state.asking
                                and r.candidate.name not in (name, DEFAULTS)]
                    may = [c for c in unsliced if _may_come_before(c, place, state)]
                    if len(before) + len(may) < left:
                        state.reads_made += 1
                        return ""
                    if not may:
                        took = ", ".join(n for _, n in before[:left])
                        return (f"the budget's last {left} strength "
                                f"read{'s' if left != 1 else ''} went to {took}, read before it "
                                "by the model's rank, then the lightest first: the budget of "
                                f"{strategy.most_reads} held no more")
                    state.ready.wait(timeout=1.0)
            finally:
                state.gated.add(name)
                state.asking.pop(name, None)
                state.ready.notify_all()

    return gate


def _may_come_before(candidate: Candidate, place: tuple[float, ...], state: _State) -> bool:
    """Whether a candidate not yet sliced may come before `place` in the reads: one the model
    ranked, by its rank; one it didn't, before one it didn't either, as its grams aren't known
    yet."""
    asked = next((k for k, r in enumerate(state.readings)
                  if r.candidate.name == candidate.name), len(state.readings))
    if candidate.rank is not None:
        return read_order(candidate.rank, None, None, asked) < place
    return place[0] > 0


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
    if state.regions_first:
        lines.append("The defaults pass, but without the margin the rule counts: the study "
                     "reads the defaults plus a region at each place that keeps them from it "
                     "first, combining them where each gives its own place the margin, and "
                     "tries the whole part's settings only where no region gives it "
                     "(mqucifer/print-shop#469).")
        if state.queued_first:
            lines.append("Queued by the study as it began: " + "; ".join(state.queued_first)
                         + ".")
    targets = _targets(loop, part, state) if state.reads_made < strategy.most_reads else []
    if targets:
        lines.append("Open, and read before the study ends while its budget has reads, each "
                     "though it's heavier than a pass (where you recommend without, the study "
                     "builds one itself: walls +2 near the surface, infill +10 points deep):")
        lines += [f"- {t.said()}" for t in targets]
    choice = choose(state.done(), strategy.thin_margin)
    if choice.chosen is not None:
        lines.append(f"The rule recommends {strategy.rule()}: as read so far, "
                     f"{choice.chosen.candidate.name}, as {choice.why}.")
    if state.reads_made >= strategy.most_reads:
        lines.append("The budget is spent: recommend " + _by_rule(loop, state) + ".")
    return lines


def _by_rule(loop: StudyLoop, state: _State) -> str:
    """What the rule recommends of the passes read, in words, for the model."""
    thin_margin = loop.strategy.thin_margin if loop.strategy is not None else THIN_MARGIN
    chosen = choose(state.done(), thin_margin).chosen
    return (f"{chosen.candidate.name}, the pass the rule picks" if chosen is not None
            else "none, as nothing read passes")


# --------------------------------------------------------------------------
# The targets the study holds itself to (mqucifer/print-shop#433)
# --------------------------------------------------------------------------


#: A modifier the study builds at a place reaches this far from it each way, in mm: half a
#: place's reach (`strategy.PLACE_MM`).
BOX_MM = PLACE_MM / 2
#: The least margin of a region the study builds round a joint, in mm, as a model's defaults to.
JOINT_MARGIN_MM = 3.0
#: What the study builds: walls +2 near the surface, infill +10 points deep.
MORE_WALLS = 2
MORE_INFILL = 10.0
#: The radii a region the study builds at a place is tried at, where passing defaults are given
#: regions first, the least first: the least whose section in the part is deep enough for its
#: infill (`regions.infill_depth`), so it's sized to the part there (mqucifer/print-shop#469).
RADII_MM = (BOX_MM, 1.5 * BOX_MM, PLACE_MM)


class _Spent(ValueError):
    """The budget of strength reads is spent or held: nothing more is queued."""


@dataclass(frozen=True)
class _Target:
    """What the study reads before it ends while its budget lasts (mqucifer/print-shop#433)."""

    key: str
    #: `thin`: a candidate stronger than the lightest pass, whose margin is thin, at what gives
    #: first in it; `modifier`: a modifier region at a place the solid pass found loaded;
    #: `local`: the defaults, passing without the margin, plus a region at a place that keeps
    #: them from it; `combine`: the defaults plus the regions that each gave their place the
    #: margin, together (mqucifer/print-shop#469).
    kind: str
    share: float
    #: What a candidate targets to take it: at a thin pass, what gives first in it and the
    #: solid pass's places there; at a place, the place; combined, each place.
    aims: tuple[GivesFirst, ...]
    #: The thin pass, where it's one.
    base: Reading | None = None
    #: A local place's step: 0 its own pattern denser, 1 a stronger pattern, where the first
    #: didn't give the place the margin.
    step: int = 0
    #: Combined, the passes on the defaults whose regions it takes together: the lightest that
    #: gives each place the margin.
    parts: tuple[Reading, ...] = ()

    def said(self) -> str:
        first = self.aims[0]
        if self.kind == "local":
            how = "denser" if self.step == 0 else "a stronger pattern"
            return (f"the defaults plus a region at {_where(first)}, {how}, where "
                    f"{first.what_said()} keeps the defaults from the margin under {first.case}, "
                    f"at {100 * first.share:.0f}% of its limit")
        if self.kind == "combine":
            return ("the defaults plus the regions that each gave their place the margin, "
                    f"together: {', '.join(r.candidate.name for r in self.parts)}'s, at "
                    + "; ".join(_where(a) for a in self.aims))
        if self.kind == "thin":
            assert self.base is not None
            return (f"a candidate stronger than {self.base.candidate.name}, the lightest pass, "
                    f"its worst at {100 * self.share:.0f}% of its limit"
                    + rests_said(self.base)
                    + f", at what gives first in it: {first.said()}; "
                    f"{first.targets_said(False)} targets it")
        where = (f"({', '.join(f'{v:g}' for v in first.at)})" if first.at is not None
                 else f"the joint {first.joint}")
        return (f"a modifier region at {where}, where the solid pass found "
                f"{first.what_said()} at {100 * first.share:.0f}% of its limit under "
                f"{first.case}")

    def takes(self, part: StudyPart, candidate: Candidate) -> bool:
        """Whether `candidate` takes it: a region at its place asking more than the part round
        it, or stronger than the thin pass at what gives first in it."""
        if self.kind in ("local", "combine") and not on_defaults(candidate, part.defaults,
                                                                 part.turn):
            return False
        if self.kind == "combine":
            asked = {_region_said(r) for r in candidate.regions}
            return all(_region_said(r) in asked for p in self.parts for r in p.candidate.regions)
        holds = _holds(part, candidate)
        if self.kind in ("modifier", "local"):
            found = [m.region for m in moves(candidate, part.defaults, part.turn)
                     if m.region is not None and m.stronger
                     and self.aims[0].at_place(m.region, holds)]
            if self.kind == "local":
                # Its own pattern denser, or another pattern: each step is its own target.
                own = part.defaults.pattern
                return any((r.settings.pattern in (None, own)) == (self.step == 0)
                           for r in found)
            return bool(found)
        assert self.base is not None
        return bool(stronger_at(candidate, self.base.candidate, part.defaults, self.aims, holds,
                                part.may_turn and len(part.shaper.poses) > 1))


def _read_through(reading: Reading) -> bool:
    """Whether a candidate had its strength read: read under its cases, not refused after its
    slice."""
    return bool(reading.cases) and not reading.error and not reading.skipped \
        and not reading.ruled_out


def _all_targets(loop: StudyLoop, part: StudyPart, state: _State) -> list[_Target]:
    """Every target, open or not: a modifier at each place the solid pass found at
    `modifier_at` of its limit or more; and where the lightest pass is thin, a stronger read at
    what gives first in it. The most loaded first."""
    strategy = loop.strategy
    if strategy is None or not part.cases:
        return []
    done = state.done()
    aims = _aims(part, state, done)
    found = [_Target("modifier at " + (str(a.at) if a.at is not None else a.joint), "modifier",
                     a.share, (a,))
             for a in aims if a.solid and a.share >= strategy.modifier_at - NOISE
             and (a.at is not None or bool(a.joint))]
    if state.regions_first:
        # Passing defaults are given regions first, and the whole part's settings only where no
        # region gives the margin (mqucifer/print-shop#469).
        found += _local_targets(loop, part, state, done)
        whole = _whole_opens(loop, part, state, done, found)
    else:
        whole = True
    if whole and (target := _thin_target(loop, part, state, done, aims)) is not None:
        found.append(target)
    # The most loaded first; a stronger pattern at a place only once every place has had its
    # first region (mqucifer/print-shop#469).
    return sorted(found, key=lambda t: (t.step, -t.share))


def _where(aim: GivesFirst) -> str:
    return (f"({', '.join(f'{v:g}' for v in aim.at)})" if aim.at is not None
            else f"the joint {aim.joint}")


def _region_said(region: Any) -> tuple[str, str]:
    """A region by what it asks, its shape and settings, whatever its name."""
    return repr(region.shape), repr(region.settings)


def _on_defaults(part: StudyPart, reading: Reading) -> bool:
    return reading.candidate.name != DEFAULTS and on_defaults(reading.candidate, part.defaults,
                                                              part.turn)


def _local_reads(part: StudyPart, done: list[Reading]) -> list[Reading]:
    """The passes read on the defaults plus regions, the lightest first."""
    return sorted((r for r in done if _on_defaults(part, r) and _read_through(r) and r.passes
                   and r.sliced is not None),
                  key=lambda r: (float(r.sliced.grams or 0),  # type: ignore[union-attr]
                                 int(r.sliced.time_s or 0)))  # type: ignore[union-attr]


def _fixing(loop: StudyLoop, part: StudyPart, state: _State, place: GivesFirst,
            reads: list[Reading]) -> list[Reading]:
    """Of `reads`, those that give a place the margin (`strategy.fixes`), in their order."""
    own, _, others = _placing(part, state)
    thin_margin = loop.strategy.thin_margin if loop.strategy is not None else THIN_MARGIN
    return [r for r in reads if fixes(r, place, own, part.name, others, thin_margin)]


def _local_targets(loop: StudyLoop, part: StudyPart, state: _State, done: list[Reading]
                   ) -> list[_Target]:
    """The defaults plus a region at each place that keeps them from the margin, its own
    pattern denser; at a core where that was read and nothing on the defaults gives the place
    the margin, a stronger pattern there too; and where every place has a pass on the defaults
    that gives it the margin but none gives the part it, those passes' regions together. None
    once a pass on the defaults has the margin."""
    thin_margin = loop.strategy.thin_margin if loop.strategy is not None else THIN_MARGIN
    reads = _local_reads(part, done)
    if any(has_margin(r, thin_margin) for r in reads):
        return []
    found = []
    fixed: list[Reading | None] = []
    for k, place in enumerate(state.limiting):
        first = _Target(f"local {k}", "local", place.share, (place,))
        found.append(first)
        fixing = _fixing(loop, part, state, place, reads)
        fixed.append(fixing[0] if fixing else None)
        if place.what == "core" and not fixing and any(
                first.takes(part, r.candidate) for r in reads):
            found.append(_Target(f"local {k} pattern", "local", place.share, (place,), step=1))
    chosen: list[Reading] = []
    for reading in fixed:
        if reading is not None and all(reading is not c for c in chosen):
            chosen.append(reading)
    if len(state.limiting) > 1 and all(r is not None for r in fixed) and len(chosen) > 1:
        found.append(_Target("combine", "combine", max(p.share for p in state.limiting),
                             tuple(state.limiting), parts=tuple(chosen)))
    return found


def _whole_opens(loop: StudyLoop, part: StudyPart, state: _State, done: list[Reading],
                 targets: list[_Target]) -> bool:
    """Whether the whole part's settings are tried, where passing defaults are given regions
    first (mqucifer/print-shop#469): only where none on the defaults has the margin, none is
    still reading, and no region is left open to try that the budget spares a read for."""
    thin_margin = loop.strategy.thin_margin if loop.strategy is not None else THIN_MARGIN
    if any(has_margin(r, thin_margin) for r in _local_reads(part, done)):
        return False
    by_name = {r.candidate.name: r for r in state.readings}
    if any(n in by_name and _on_defaults(part, by_name[n]) for n in state.pending):
        return False
    regions = _spare(loop, part, state) > 0
    return not [t for t in _open(part, state, [t for t in targets if t.kind != "thin"])
                if regions or t.kind not in REGIONS]


def _thin_target(loop: StudyLoop, part: StudyPart, state: _State, done: list[Reading],
                 aims: list[GivesFirst] | None = None) -> _Target | None:
    """Where the lightest pass of `done` hasn't the margin the rule counts, thin or resting on a
    figure no test checks (`strategy.has_margin`), a stronger read at what gives first in it and
    the solid pass's places there: None where it has, or nothing gives first in it."""
    strategy = loop.strategy
    if strategy is None:
        return None
    lightest = choose(done, strategy.thin_margin).lightest
    # Thin, or wide on a figure no test checks: either way it hasn't the margin the rule counts
    # (`strategy.has_margin`), so a stronger, checked candidate is read (mqucifer/print-shop#440).
    if lightest is None or has_margin(lightest, strategy.thin_margin):
        return None
    own, joints, others = _placing(part, state)
    first = gives_first(lightest, own, joints, part.name, others)
    if first is None:
        return None
    aims = _aims(part, state, done) if aims is None else aims
    near = tuple(a for a in aims if a.solid and a.part == first.part and (
        (a.at is not None and first.at is not None
         and math.dist(a.at, first.at) <= PLACE_MM)
        or (bool(a.joint) and bool(first.joint)
            and joint_of(a.joint) == joint_of(first.joint))))
    worst = lightest.worst
    assert worst is not None
    return _Target(f"thin {lightest.candidate.name}", "thin", worst.share, (first, *near),
                   lightest)


def _thin_explores(loop: StudyLoop, part: StudyPart, state: _State, candidate: Candidate,
                   done: list[Reading]) -> str:
    """Under a thin margin, how `candidate` is stronger than the thin pass where it gives first,
    in words (mqucifer/print-shop#440): whether or not another candidate took that target
    first, it's read though it's heavier than a pass without the margin. "" where the lightest
    pass isn't thin, or it isn't stronger there."""
    if loop.strategy is None or not part.cases or candidate.name == DEFAULTS:
        return ""
    target = _thin_target(loop, part, state, done)
    if target is None or target.base is None:
        return ""
    base = target.base.candidate
    if candidate.name == base.name:
        return ""
    found = stronger_at(candidate, base, part.defaults, target.aims, _holds(part, candidate),
                        part.may_turn and len(part.shaper.poses) > 1)
    if not found:
        return ""
    loose = rests_said(target.base)
    return (f"stronger than {base.name}, the lightest pass, its worst at "
            f"{100 * target.share:.0f}% of its limit{loose}, where it gives first: "
            f"{'; '.join(found)}")


def _targets(loop: StudyLoop, part: StudyPart, state: _State) -> list[_Target]:
    """The targets still open: none taken by a candidate read or reading, nor built by the
    study before."""
    found = _open(part, state, _all_targets(loop, part, state))
    if state.regions_first and _spare(loop, part, state) <= 0:
        return [t for t in found if t.kind not in REGIONS]
    return found


#: The targets of a region on passing defaults, one place at a time (mqucifer/print-shop#469):
#: read only while the budget spares a read past those it keeps (`_spare`).
REGIONS = ("local", "modifier")


def _whole_tried(loop: StudyLoop, part: StudyPart, state: _State) -> bool:
    """Whether the whole part changed was tried as the fallback the budget keeps a read for
    (mqucifer/print-shop#469): the study's own built for the thin target, a candidate off the
    defaults' own settings, read or reading, that's stronger than the thin pass where it gives
    first (`_thin_explores`), or one read that passes with the margin the rule counts. A lighter
    or weaker one, as the model's fewer walls, isn't: the read stays kept (the review of
    mqucifer/print-shop#470)."""
    if any(key.startswith("thin ") for key in state.built):
        return True
    thin_margin = loop.strategy.thin_margin if loop.strategy is not None else THIN_MARGIN
    done = state.done()
    for reading in state.readings:
        if reading.candidate.name == DEFAULTS or _on_defaults(part, reading):
            continue
        read = _read_through(reading)
        if not read and reading.candidate.name not in state.pending:
            continue
        if read and reading.passes and has_margin(reading, thin_margin):
            return True
        if _thin_explores(loop, part, state, reading.candidate, done):
            return True
    return False


def _kept(loop: StudyLoop, part: StudyPart, state: _State) -> list[str]:
    """The reads the budget keeps from regions one place at a time, where passing defaults are
    given regions first (mqucifer/print-shop#469), each in words: one for the regions together,
    where there's more than one place, until they're read or the whole part is tried; and one
    for the whole part, until it's tried. None once a pass on the defaults has the margin."""
    thin_margin = loop.strategy.thin_margin if loop.strategy is not None else THIN_MARGIN
    if any(has_margin(r, thin_margin) for r in _local_reads(part, state.done())):
        return []
    whole = _whole_tried(loop, part, state)
    kept = []
    if len(state.limiting) > 1 and "combine" not in state.built and not whole:
        kept.append("the regions together")
    if not whole:
        kept.append("the whole part changed")
    return kept


def _spare(loop: StudyLoop, part: StudyPart, state: _State) -> int:
    """The strength reads the budget spares for a region one place at a time
    (mqucifer/print-shop#469): its reads left, less those queued and not yet given one, less
    those it keeps (`_kept`)."""
    strategy = loop.strategy
    if strategy is None:
        return 0
    with state.lock:
        held = len([n for n in state.pending if n not in state.gated])
        left = strategy.most_reads - state.reads_made - held
    return left - len(_kept(loop, part, state))


def _held_back(loop: StudyLoop, part: StudyPart, state: _State) -> list[_Target]:
    """The regions one place at a time the budget held no read for, past those it keeps."""
    if not state.regions_first or _spare(loop, part, state) > 0:
        return []
    return [t for t in _open(part, state, _all_targets(loop, part, state)) if t.kind in REGIONS]


def _open(part: StudyPart, state: _State, targets: list[_Target]) -> list[_Target]:
    """Of `targets`, those none read or reading takes, nor built by the study before. Where
    passing defaults were given regions first, a stronger whole part is what's asked once none
    gave the margin, so those regions don't take it (mqucifer/print-shop#469)."""
    tried = [r for r in state.readings[1:]
             if r.candidate.name in state.pending
             or (r.candidate.name in state.finished and _read_through(r))]
    return [t for t in targets
            if t.key not in state.built and not any(
                t.takes(part, r.candidate) for r in tried
                if not (t.kind == "thin" and state.regions_first and _on_defaults(part, r)))]


def _explores(loop: StudyLoop, part: StudyPart, state: _State, candidate: Candidate) -> str:
    """The open targets a candidate takes, in words; "" where it takes none."""
    return "; ".join(t.said() for t in _targets(loop, part, state) if t.takes(part, candidate))


def _proposals(loop: StudyLoop, part: StudyPart, state: _State, target: _Target
               ) -> list[tuple[str, Callable[[str], Candidate]]]:
    """What the study builds for a target, each in words and how it's made under a name, in
    the order it's tried: that place's region, walls +2 near the surface or infill +10 points
    deep, and the other where the first can't be; at a thin pass, the same on the whole part,
    or round the joint where a joint gives first. A region asking infill is made deep enough in
    the part for Orca to build it as asked (`regions.infill_depth`), or isn't made, and the
    walls are asked in its place; a region asking walls asks what its depth holds, where that's
    more than the base's own, as a region too shallow for infill is too shallow for 2 more
    walls than the part's (mqucifer/print-shop#440).

    Where passing defaults are given regions first (mqucifer/print-shop#469), each region is on
    the defaults: at a place that keeps them from the margin, its skin's walls, or its core's
    own pattern denser, at a density the tests of that pattern check, and at the next step a
    stronger pattern, gyroid (grid where the defaults are gyroid), at a checked density too.
    Combined, the regions of the passes that each gave their place the margin.

    At a point, every such region is a box sized to the part's section there (`_section`,
    mqucifer/print-shop#481); where that section can't be read, a cylinder, on passing defaults
    the least of `RADII_MM` deep enough for its infill."""
    if target.kind == "combine":
        return [_combined(part, state, target)]
    thin_margin = loop.strategy.thin_margin if loop.strategy is not None else THIN_MARGIN
    local = state.regions_first and target.kind in ("local", "modifier")
    base = (state.readings[0] if local
            else target.base or choose(state.done(), thin_margin).lightest or state.readings[0])
    own = base.candidate.settings.over(part.defaults)
    first = target.aims[0]
    changes: list[tuple[str, float, str]] = []
    walls, dense = int(own.walls or 0), float(own.infill or 0)
    width = float(part.defaults.line_width or 0.45)
    height = float(part.defaults.layer_height or 0.2)
    pattern = str(own.pattern or "")
    # The depth a region of infill needs: the base's own walls on each face, and room for its
    # lines between them.
    room = infill_depth(walls, width, height)
    if target.kind == "local" and target.step == 1:
        stronger = "gyroid" if pattern != "gyroid" else "grid"
        changes.append(("infill", _checked(stronger, dense), stronger))
    else:
        if walls < WALLS[1]:
            changes.append(("walls", min(walls + MORE_WALLS, WALLS[1]), ""))
        if dense < infill.MOST:
            changes.append(("infill", _checked(pattern, dense) if local
                            else min(dense + MORE_INFILL, infill.MOST), ""))
        if first.what == "core":
            changes.reverse()
    if target.kind == "local" and first.what in ("skin", "core"):
        # A local place is targeted by what strengthens it alone: its skin's walls, its core's
        # infill (`GivesFirst.region_settings`).
        changes = [c for c in changes if c[0] == ("walls" if first.what == "skin" else "infill")]
    on = base.candidate.name

    def whole(setting: str, value: float) -> Callable[[str], Candidate]:
        def make(name: str) -> Candidate:
            settings = (replace(base.candidate.settings, walls=int(value)) if setting == "walls"
                        else replace(base.candidate.settings, infill=value))
            return replace(base.candidate, name=name, aim="", explores="", settings=settings)
        return make

    def made(name: str, setting: str, value: float, item: dict[str, Any]) -> Candidate:
        asked: float = int(value) if setting == "walls" else value
        args: dict[str, Any] = {**base.candidate.settings.given(),
                                "turn": list(base.candidate.turn),
                                "regions": [{**item, setting: asked}]}
        if base.candidate.wall_sequence:
            args["wall_sequence"] = base.candidate.wall_sequence
        if setting == "walls":
            # As many as its depth holds, up to those asked: more than the base's own, or it
            # isn't stronger there.
            held = _walls_held(part, part.shaper.candidate(name, {
                **args, "regions": [{**item, "infill": float(dense or infill.LEAST)}]}))
            if held is not None and held < asked:
                if held <= walls:
                    raise ValueError(f"its region holds {held} wall{'s' if held != 1 else ''}"
                                     f" of its own, no more than the part's {walls}")
                args["regions"] = [{**item, setting: held}]
        candidate = part.shaper.candidate(name, args)
        if setting == "infill":
            _infill_room(part, candidate, room, walls)
        return candidate

    def region(setting: str, value: float, items: list[dict[str, Any]]
               ) -> Callable[[str], Candidate]:
        def make(name: str) -> Candidate:
            # The least that's made: a cylinder too shallow for its infill is tried wider.
            error: ValueError | None = None
            for item in items:
                try:
                    return made(name, setting, value, item)
                except ValueError as exc:
                    error = exc
            assert error is not None
            raise error
        return make

    found: list[tuple[str, Callable[[str], Candidate]]] = []
    joints = _placing(part, state)[1]
    named = [r.name for r in joints if first.joint and r.name == first.joint] or [
        r.name for r in joints if first.joint and joint_of(r.name) == joint_of(first.joint)]
    for setting, value, other in changes:
        said = f"{setting} {value:g}" + (f", {other}" if other else "")
        extra = {"pattern": other} if other else {}
        if target.kind == "thin" and first.what != "joint":
            found.append((f"{on} with {said} on the whole part", whole(setting, value)))
            continue
        if named:
            depth = walls_depth(int(value), width, height) if setting == "walls" else room
            margin = min(max(JOINT_MARGIN_MM, math.ceil(10 * depth + 5) / 10), 20.0)
            found.append((f"{on} with a region round {', '.join(named)}, {said}", region(
                setting, value, [{"joints": named, "depth": margin, **extra}])))
        if first.at is None:
            continue
        # Sized to the part's section through the place (mqucifer/print-shop#481): a region
        # smaller than load's mesh can't be read, and a small dense patch barely stiffens a bent
        # section, so it spans the section and runs along the part.
        section = _section(part, first.at)
        if section is not None:
            box, words = section
            item = {"name": f"study-{len(state.built) + 1}", "box": box, **extra}
            found.append((f"{on} with {words}, {said}", region(setting, value, [item])))
            continue
        radii = RADII_MM if local else (BOX_MM,)
        items = [{"name": f"study-{len(state.built) + 1}", "cylinder": cylinder, **extra}
                 for radius in radii
                 if (cylinder := _round(part, first.at, base.candidate.turn, radius)) is not None]
        if items:
            size = (f"{BOX_MM:g} mm in radius" if len(radii) == 1 else
                    f"{BOX_MM:g} to {PLACE_MM:g} mm in radius, the least deep enough,")
            at = ", ".join(f"{v:g}" for v in first.at)
            found.append((f"{on} with a cylinder {size} round ({at}), {said}",
                          region(setting, value, items)))
    return found


def _checked(pattern: str, dense: float) -> float:
    """Infill +10 points, at least the density the published tests of `pattern` check it from
    (`infill.checked_from`), so a region's margin is one the rule counts
    (mqucifer/print-shop#469); at most `infill.MOST`."""
    try:
        least = infill.checked_from(pattern)
    except KeyError:
        least = 0.0
    return min(max(dense + MORE_INFILL, least), infill.MOST)


def _combined(part: StudyPart, state: _State, target: _Target
              ) -> tuple[str, Callable[[str], Candidate]]:
    """The defaults plus the regions of the passes that each gave their place the margin,
    together, each once (mqucifer/print-shop#469): a name two share is told apart by its
    candidate's."""
    base = state.readings[0].candidate
    names = ", ".join(r.candidate.name for r in target.parts)

    def make(name: str) -> Candidate:
        regions: list[Any] = []
        meshes: dict[str, Path] = {}
        notes: list[str] = []
        seen: set[tuple[str, str]] = set()
        for reading in target.parts:
            candidate = reading.candidate
            for region in candidate.regions:
                if _region_said(region) in seen:
                    continue
                seen.add(_region_said(region))
                called = region.name
                if any(r.name == called for r in regions):
                    called = f"{region.name}-{candidate.name}"
                regions.append(replace(region, name=called))
                if region.name in candidate.meshes:
                    meshes[called] = candidate.meshes[region.name]
            notes += [n for n in candidate.notes if n not in notes]
        return replace(base, name=name, regions=tuple(regions), meshes=meshes,
                       notes=tuple(notes), why="", aim="", explores="", rank=None)

    return f"the defaults with {names}'s regions together", make


def _walls_held(part: StudyPart, candidate: Candidate) -> int | None:
    """The fewest walls of their own any of a candidate's regions holds, by its depth in the part
    (`regions.walls_held`): None where none is read."""
    from print_shop.slicer.regions import Pose

    layers = Pose.of(part.shaper.mesh, candidate.turn).layers()
    if layers is None:
        return None
    found = [walls_held(part.shaper.mesh, r, layers, part.shaper.folder,
                        float(part.defaults.line_width or 0.45),
                        float(part.defaults.layer_height or 0.2)) for r in candidate.regions]
    held = [d.holds for d in found if d is not None]
    return min(held) if held else None


def _infill_room(part: StudyPart, candidate: Candidate, room: float, walls: int) -> None:
    """Whether each of the study's own regions asking infill lies `room` deep in the part, as
    `walls_held` reads its section (mqucifer/print-shop#440): shallower, Orca lays the part's
    walls through most of it and too little or no infill, so the candidate would fail as not as
    sliced, or its infill go unread.

    Raises:
        ValueError: Naming the region, its depth and the depth it needs.
    """
    from print_shop.slicer.regions import Pose

    layers = Pose.of(part.shaper.mesh, candidate.turn).layers()
    if layers is None:
        raise ValueError("its pose stands no own axis up, so its regions' depth can't be read")
    width = float(part.defaults.line_width or 0.45)
    height = float(part.defaults.layer_height or 0.2)
    for region in candidate.regions:
        if region.settings.infill is None:
            continue
        depth = walls_held(part.shaper.mesh, region, layers, part.shaper.folder, width, height)
        if depth is None or depth.depth_mm < room:
            deep = (f"{depth.depth_mm:.2f} mm deep in the part" if depth is not None
                    else "holds none of the part")
            raise ValueError(
                f"region {region.name} {deep}, where infill of its own needs {room:.2f} mm: the "
                f"part's {walls} walls on each face and {INFILL_LINES} lines' width between "
                "them, or Orca can't build it as asked")


#: How far past the part's faces a region sized to its section reaches, in mm (`_section`): so
#: it holds the whole section, its skin too, whatever Orca's outline rounds.
SECTION_PAST_MM = 0.5


def _section(part: StudyPart, at: tuple[float, float, float]
             ) -> tuple[list[list[float]], str] | None:
    """The region the study builds at a place, sized to the part's section through it
    (mqucifer/print-shop#481), read from the part's own mesh (`regions.chords`): its chords
    through the place along its own axes, the longest the way the part runs, its load path, and
    the other two its section's width and depth. A box across the whole section, both ways,
    `SECTION_PAST_MM` past its faces, and along the part by the section's larger chord either
    side, so at least its depth whichever way it's bent, within the part's chord that way. A
    region smaller than `load`'s mesh is one or two elements across and can't be read, and a
    small dense patch barely changes a bent section's curvature, so barely lowers its strain:
    one that spans the section over a length of the part stiffens it. Its grams and time are
    what Orca slices. None where the place's section can't be read: the cylinders, as before.
    The box and the words that say it."""
    found = chords(part.shaper.mesh, at)
    if found is None:
        return None
    lengths = [high - low for low, high in found]
    path = max(range(3), key=lambda k: lengths[k])
    across = [k for k in range(3) if k != path]
    depth = max(lengths[k] for k in across)
    low, high = [0.0] * 3, [0.0] * 3
    for k in across:
        low[k] = round(found[k][0] - SECTION_PAST_MM, 3)
        high[k] = round(found[k][1] + SECTION_PAST_MM, 3)
    start, end = found[path]
    low[path] = round(max(at[path] - depth, start - SECTION_PAST_MM), 3)
    high[path] = round(min(at[path] + depth, end + SECTION_PAST_MM), 3)
    where = ", ".join(f"{v:g}" for v in at)
    words = (f"a box across the section through ({where}), {lengths[across[0]]:.3g} mm along "
             f"{'xyz'[across[0]]} by {lengths[across[1]]:.3g} along {'xyz'[across[1]]}, and "
             f"{depth:.3g} mm either side along {'xyz'[path]}, the way the part runs, within it")
    return [low, high], words


def _round(part: StudyPart, at: tuple[float, float, float],
           turn: tuple[float, float, float], radius: float = BOX_MM) -> dict[str, Any] | None:
    """A cylinder `radius` round a place, along the layers' axis of the pose `turn`
    (the candidate's it's built on, which may not be the part's own) and `BOX_MM` each way
    along it, within the part's own bounds: that place's region where its section can't be read
    (`_section`). None where the pose stands no own axis up."""
    from print_shop.slicer.regions import Pose

    axis = Pose.of(part.shaper.mesh, turn).layers() or ""
    if axis not in ("x", "y", "z"):
        return None
    k = "xyz".index(axis)
    low, high = (float(b[k]) for b in part.shaper.mesh.bounds)
    start, end = max(at[k] - BOX_MM, low), min(at[k] + BOX_MM, high)
    if end <= start:
        return None
    centre = [float(v) for v in at]
    centre[k] = start
    return {"at": centre, "axis": axis, "radius": radius, "length": round(end - start, 3)}


def _build(loop: StudyLoop, part: StudyPart, state: _State, target: _Target,
           why: str = "as the model ended without") -> str:
    """The study's own candidate for an open target the model ended without, queued: its
    name, or "" where none could be, which is kept with why. Raises `_Spent` where the budget
    has no read for it."""
    errors = []
    for said, make in _proposals(loop, part, state, target):
        name = f"c{state.own + 1}"
        try:
            candidate = make(name)
            if (same := state.by_key.get(candidate.key())) is not None:
                errors.append(f"{said} is {same.candidate.name}, read already")
                continue
            if not target.takes(part, candidate):
                errors.append(f"{said} doesn't take it")
                continue
            candidate = replace(candidate, why=(
                f"the study's own, {why} {target.said()}: {said}")[:600])
            _queue(loop, part, state, candidate)
        except _Spent:
            raise
        except ValueError as exc:
            errors.append(f"{said}: {exc}"[:400])
            continue
        state.built[target.key] = (target.said(), name)
        return name
    state.built[target.key] = (target.said(), "the study couldn't build one: "
                               + ("; ".join(errors) or "no setting is left to raise"))
    return ""


def _start_local(loop: StudyLoop, part: StudyPart, state: _State, base: Reading) -> list[str]:
    """Where the defaults pass without the margin the rule counts (mqucifer/print-shop#469):
    the places that keep them from it, their worst under each case (`strategy.limiting`), and
    the study's own candidates of the defaults plus a region at each, with the solid pass's
    places, the most loaded first, queued before the model's first turn, as many as the budget
    spares past the reads it keeps for their regions together and for the whole part
    (`_spare`): each in words. [] where the defaults fail, or have the margin."""
    strategy = loop.strategy
    if strategy is None or not part.cases or not base.passes \
            or has_margin(base, strategy.thin_margin):
        return []
    own, joints, others = _placing(part, state)
    state.limiting = limiting(base, own, joints, part.name, others, strategy.thin_margin)
    state.regions_first = True
    queued: list[str] = []
    while state.own < loop.max_candidates:
        # Only what the budget spares: `_targets` holds back a region past it.
        target = next((t for t in _targets(loop, part, state)
                       if t.kind in ("local", "modifier")), None)
        if target is None:
            break
        try:
            name = _build(loop, part, state, target,
                          "read first as the defaults pass without the margin:")
        except _Spent:
            break
        if name:
            queued.append(f"{name}, {state.built[target.key][0]}")
    state.queued_first = queued
    return queued


def _untried_targets(loop: StudyLoop, part: StudyPart, state: _State) -> list[str]:
    """Each target the study ended with open, and why: the budget, or what the study's own
    candidate for it came to."""
    strategy = loop.strategy
    if strategy is None or not part.cases:
        return []
    why = ("its budget was spent first" if state.reads_made >= strategy.most_reads
           else f"its limit of {loop.max_candidates} candidates was reached first"
           if state.own >= loop.max_candidates else "the study ended first")
    said = [f"{t.said()}: {why}" for t in _targets(loop, part, state)]
    kept = " and ".join(_kept(loop, part, state))
    held = f"not read, as the budget kept its last reads for {kept}" if kept else why
    said += [f"{t.said()}: {held}" for t in _held_back(loop, part, state)]
    by_name = {r.candidate.name: r for r in state.readings}
    for target, outcome in state.built.values():
        reading = by_name.get(outcome)
        if reading is None:
            said.append(f"{target}: {outcome}")
        elif not _read_through(reading) and reading.candidate.name not in state.pending:
            said.append(f"{target}: the study's own, {outcome}, wasn't read: "
                        f"{reading.why_not()}"[:600])
    return said


def _worst_said(reading: Reading) -> tuple[str, Any]:
    """A reading's worst figure in words, with its case, and the figure."""
    found = [(c.case, c.worst) for c in reading.cases if c.worst is not None]
    if not found:
        return "no figure against a limit", None
    case, worst = max(found, key=lambda cw: cw[1].share)
    share = (f"{100 * worst.share:.0f}% of its limit" if math.isfinite(worst.share)
             else "past its limit")
    # As a figure says it (`Figure.said`): no published test reaches its density, or a
    # provisional row stands below them (mqucifer/print-shop#473).
    rests = (f" [infill model, {UNCHECKED}]" if worst.unchecked
             else f" [infill model, {PROVISIONAL}]" if worst.provisional else "")
    return f"{worst.what} under {case}, {share}{rests}", worst


def _modifiers_said(part: StudyPart, candidate: Candidate, aims: list[GivesFirst]) -> list[str]:
    """Each of a candidate's regions, and the places named that it changes: the solid pass's,
    or where an as-printed read gave first."""
    if not candidate.regions:
        return []
    holds = _holds(part, candidate)
    said = []
    for region in candidate.regions:
        at = [a for a in aims if (a.at is not None or a.joint) and a.at_place(region, holds)]
        # Each place once: a local place is the as-printed worst it was read from too.
        where = "; ".join(dict.fromkeys(
            (f"({', '.join(f'{v:g}' for v in a.at)})" if a.at is not None
             else f"the joint {a.joint}")
            + f", {a.what_said()} at {100 * a.share:.0f}% of its limit"
            + (" read solid" if a.solid else f" in {a.of}") + f" under {a.case}" for a in at))
        said.append(f"region {region.name}, {region.settings.said()}: "
                    + (f"at {where}" if where else "at no place the study named"))
    return said


def _option(part: StudyPart, reading: Reading, role: str, aims: list[GivesFirst],
            strategy: Strategy) -> dict[str, Any]:
    """A pass as the person chooses it: its grams, time, worst figure and margin, each region
    and the place it changed, and its Orca project."""
    said, worst = _worst_said(reading)
    sliced = reading.sliced
    assert sliced is not None
    try:
        modifiers = _modifiers_said(part, reading.candidate, aims)
    except Exception:  # noqa: BLE001 - a region that can't be placed is said as it is
        modifiers = [f"region {r.said()}" for r in reading.candidate.regions]
    return {
        "name": reading.candidate.name, "role": role, "said": reading.candidate.said(),
        "grams": sliced.grams, "time_s": sliced.time_s, "worst": said,
        "share": worst.share if worst is not None and math.isfinite(worst.share) else None,
        "margin": worst.margin if worst is not None and math.isfinite(worst.share) else None,
        "thin": thin(reading, strategy.thin_margin),
        "unchecked": unchecked_margin(reading),
        "provisional": provisional_margin(reading), "modifiers": modifiers,
        "has_margin": has_margin(reading, strategy.thin_margin),
        "project": str(sliced.project) if sliced.project else None}


def _choice_plain(loop: StudyLoop, part: StudyPart, state: _State,
                  aims: list[GivesFirst]) -> dict[str, Any]:
    """The passes the person chooses between, side by side, and the one the rule recommends,
    for the table and the review (mqucifer/print-shop#433): {} with no load cases. Where
    passing defaults were given regions first (mqucifer/print-shop#469), the best pass of the
    defaults plus regions, and of the whole part changed, the alternative, each the lightest
    with the margin else the one with the most, beside the defaults' grams and time, and what
    was tried and why."""
    if not part.cases:
        return {}
    strategy = loop.strategy or Strategy()
    choice: Choice = choose(state.done(), strategy.thin_margin)
    options = [_option(part, reading, role, aims, strategy)
               for role, reading in choice.options()]
    plain: dict[str, Any] = {
        "thin_margin": strategy.thin_margin, "modifier_at": strategy.modifier_at,
        "rule": strategy.rule(), "chosen": choice.chosen.candidate.name
        if choice.chosen is not None else None, "why": choice.why, "options": options}
    if state.regions_first:
        local = _best_of([r for r in choice.passes if _on_defaults(part, r)],
                         strategy.thin_margin)
        whole = _best_of([r for r in choice.passes if r.candidate.name != DEFAULTS
                          and not _on_defaults(part, r)], strategy.thin_margin)
        base = state.readings[0].sliced
        plain.update(
            local=_option(part, local, "defaults + regions", aims, strategy)
            if local is not None else None,
            whole=_option(part, whole, "the whole part changed", aims, strategy)
            if whole is not None else None,
            defaults={"grams": base.grams if base else None,
                      "time_s": base.time_s if base else None},
            tried=_tried_said(loop, part, state))
    return plain


def _best_of(passes: list[Reading], thin_margin: float) -> Reading | None:
    """Of passes, the lightest first, the lightest with the margin the rule counts, else the
    one with the most margin: the rule, among them."""
    if not passes:
        return None
    return choose(passes, thin_margin).chosen


def _tried_said(loop: StudyLoop, part: StudyPart, state: _State) -> str:
    """What was tried where passing defaults were given regions first, and why
    (mqucifer/print-shop#469): the places, the reads on the defaults, and whether whole-part
    changes were tried, and why."""
    strategy = loop.strategy or Strategy()
    done = state.done()
    reads = [r.candidate.name for r in done if _on_defaults(part, r) and _read_through(r)]
    places = "; ".join(f"{_where(p)}, {p.what_said()} under {p.case} at "
                       f"{100 * p.share:.0f}% of its limit" for p in state.limiting)
    said = (f"The defaults pass without the {100 * strategy.thin_margin:g}% margin the rule "
            "counts, so the defaults plus a region at each place that keeps them from it were "
            "tried first" + (f", at {places}" if places else ", but none of them has a place a "
                             "region can take")
            + f"; read on the defaults: {', '.join(reads) or 'none'}.")
    held = [t.said() for t in _held_back(loop, part, state)]
    if held:
        kept = " and ".join(_kept(loop, part, state))
        said += (f" Not tried, as the budget kept its last reads for {kept}: " if kept
                 else " Not tried, as the budget was spent first: ") + "; ".join(held) + "."
    whole = [r.candidate.name for r in done if r.candidate.name != DEFAULTS
             and not _on_defaults(part, r) and _read_through(r)]
    also = f" Read with the whole part changed: {', '.join(whole)}." if whole else ""
    wide = [r for r in _local_reads(part, done) if has_margin(r, strategy.thin_margin)]
    if wide:
        return (said + f" {wide[0].candidate.name} gives the margin, so the study tried no "
                "whole-part change of its own." + also)
    names = {r.candidate.name for r in state.readings}
    own = [name for key, (_, name) in state.built.items()
           if key.startswith("thin ") and name in names]
    if own:
        return (said + " None gave the margin, so the study tried the whole part's settings: "
                f"{', '.join(own)}." + also)
    why = ("its budget was spent first" if state.reads_made >= strategy.most_reads
           else "the study ended first")
    return said + f" None gave the margin; the study tried no whole-part change of its own, as " \
        f"{why}." + also


def _explore_first(loop: StudyLoop, part: StudyPart, state: _State) -> str:
    """Where the model recommends with reads left in the budget and a target open, the study's
    own candidate for each, the most loaded first, as many as the budget holds: why it's
    refused, naming them; "" where there's none to read, and the recommendation stands."""
    strategy = loop.strategy
    if strategy is None or not part.cases:
        return ""
    queued: list[str] = []
    while state.own < loop.max_candidates:
        with state.lock:
            held = len([n for n in state.pending if n not in state.gated])
            left = strategy.most_reads - state.reads_made - held
        if left <= 0:
            break
        target = next(iter(_targets(loop, part, state)), None)
        if target is None:
            break
        try:
            name = _build(loop, part, state, target)
        except _Spent:
            break
        if name:
            queued.append(f"{name}, {state.built[target.key][0]}")
    if not queued:
        return ""
    return ("refused: the study isn't done: its budget has reads and these were open, which "
            "the study queued itself: " + "; ".join(queued)
            + ". `wait` for them, then recommend again.")


# --------------------------------------------------------------------------
# What the model sees and measures (mqucifer/print-shop#478)
# --------------------------------------------------------------------------


#: The most pictures one message sends, the readings' in their order.
MOST_SENT = 2 * MOST_PICTURES


def _tools(part: StudyPart) -> list[dict[str, Any]]:
    """The tools the model is given: `measure` only where the part can be measured."""
    return [t for t in TOOLS if part.measuring is not None or t["function"]["name"] != "measure"]


def _system(loop: StudyLoop, part: StudyPart) -> str:
    """The instructions, with when to look and to measure where the study has them."""
    return (_SYSTEM + (_LOOK if part.picturing is not None and loop.sees else "")
            + (_MEASURE if part.measuring is not None else ""))


def _way(part: StudyPart, case: Case | None, whose: str | None = None
         ) -> tuple[float, float, float] | None:
    """The way a case's load pulls, in the part's own axes: its `--toward` in the assembly's,
    turned back as the assembly places the part, or `whose`, a part identical to it. None with
    no case."""
    if case is None:
        return None
    way = toward(case.args)
    assembly, name = part.shaper.assembly, whose or part.shaper.part
    if assembly is not None and name is not None:
        with contextlib.suppress(KeyError, StopIteration, ValueError):
            way = assembly.part(name).matrix().T @ way
    return (round(float(way[0]), 4) + 0.0, round(float(way[1]), 4) + 0.0,
            round(float(way[2]), 4) + 0.0)


def _places(loop: StudyLoop, part: StudyPart, state: _State, reading: Reading) -> list[Place]:
    """A reading's limiting places, in the part's own axes, the most loaded first
    (`sees.merged`): each case's worst figure that says where; and for the defaults, each place
    the strategy targets that has a point (`_aims`), where it holds the study."""
    by_case = {c.name: c for c in part.cases}
    name = reading.candidate.name
    found: list[Place] = []
    for case in reading.cases:
        placed = [f for f in case.figures if f.where is not None and len(f.where) == 3
                  and math.isfinite(f.share)]
        worst = max(placed, key=lambda f: f.share, default=None)
        if worst is None:
            continue
        whose = worst.name if worst.name and worst.name != part.name else None
        assert worst.where is not None
        at = _own(part, whose)((float(worst.where[0]), float(worst.where[1]),
                                float(worst.where[2])))
        way = f", {worst.way}" if worst.way else ""
        found.append(Place(at, _way(part, by_case.get(case.case), whose),
                           f"{name}'s worst under {case.case}, {worst.what} at "
                           f"{100 * worst.share:.0f}% of its limit{way}", worst.share))
    if name == DEFAULTS and loop.strategy is not None and part.cases:
        with contextlib.suppress(Exception):
            for aim in _aims(part, state):
                if aim.at is None or aim.part:
                    continue
                found.append(Place(aim.at, _way(part, by_case.get(aim.case.split(", ")[0])),
                                   aim.said(), aim.share))
    return merged(found)


def _show(loop: StudyLoop, part: StudyPart, state: _State, messages: list[dict[str, Any]],
          names: list[str]) -> None:
    """Each reading's limiting places drawn and sent to the model, as a message of their own
    after its tools' replies: the pictures sent before are replaced by a note, as the design
    rounds replace theirs. None where the model takes no images, or nothing draws them."""
    state.to_show = [n for n in state.to_show if n not in names]
    if part.picturing is None or not loop.sees or state.blind or not names:
        return
    began = time.monotonic()
    by_name = {r.candidate.name: r for r in state.readings}
    drawn: list[Picture] = []
    for name in names:
        reading = by_name.get(name)
        if reading is None or not reading.cases or len(drawn) >= MOST_SENT:
            continue
        places = _places(loop, part, state, reading)[:MOST_SENT - len(drawn)]
        if not places:
            continue
        try:
            drawn += part.picturing(reading.candidate, places, part.workdir / name / "pictures")
        except Exception as exc:  # noqa: BLE001 - a picture that can't be drawn is said
            why = f"{type(exc).__name__}: {exc}"[:300]
            drawn += [Picture(p, "", p.said, error=why) for p in places]
    if not drawn:
        return
    for index, sent in enumerate(messages):
        if sent.get("role") == "user" and isinstance(sent.get("content"), list):
            messages[index] = {**sent, "content": SHOWN_BEFORE}
    shown = [p for p in drawn if p.path is not None]
    header = (f"A cut through the part at each limiting place of {', '.join(names)}, in its own "
              "axes, as a region's are given: what the place is, a sharp inside corner, a "
              "rounded one, a thin wall or a thick section, before you propose a region there.")
    messages.append(message(drawn, header))
    state.calls.append(LoopCall(
        tool="(pictures)", arguments={"of": names, "cuts": [p.cut for p in drawn]},
        result=f"{len(shown)} of {len(drawn)} drawn and sent" + "".join(
            f"; not drawn, {p.place.said}: {p.error}" for p in drawn if p.path is None)[:1200],
        seconds=round(time.monotonic() - began, 2)))


def _has_pictures(messages: list[dict[str, Any]]) -> bool:
    return any(isinstance(m.get("content"), list) and any(
        p.get("type") == "image_url" for p in m["content"]) for m in messages)


def _blind(messages: list[dict[str, Any]], why: str) -> None:
    """Every picture taken out of the messages, each message's words kept, and a note of why:
    the model rejected a turn with them, so the study goes on with text alone."""
    for index, sent in enumerate(messages):
        content = sent.get("content")
        if isinstance(content, list):
            words = "\n".join(p["text"] for p in content if p.get("type") == "text")
            messages[index] = {**sent, "content": f"{words}\n(The pictures aren't sent: {why}.)"}


def _pictures_said(loop: StudyLoop, part: StudyPart, state: _State) -> str:
    """Why the study sent no picture, or stopped: "" where it sent them, or had none to."""
    if part.picturing is None:
        return ""
    if state.blind:
        return f"the pictures were dropped part way, and it went on with text alone: {state.blind}"
    if not loop.sees:
        return "none was sent, as the model takes no images" + (
            f" ({loop.sees_why})" if loop.sees_why else "")
    return ""


def _points(args: dict[str, Any]) -> list[tuple[float, float, float]]:
    """`measure`'s points, as given.

    Raises:
        ValueError: Saying what a point is, where one isn't.
    """
    given = args.get("points")
    if isinstance(given, list) and len(given) == 3 and all(
            isinstance(v, int | float) for v in given):
        given = [given]
    if not isinstance(given, list) or not given:
        raise ValueError("`points` is a list of points, each [x, y, z] in the part's own axes")
    if len(given) > MOST_POINTS:
        raise ValueError(f"measure takes {MOST_POINTS} points at the most, not {len(given)}")
    found = []
    for point in given:
        if not (isinstance(point, list | tuple) and len(point) == 3 and all(
                isinstance(v, int | float) and math.isfinite(v) for v in point)):
            raise ValueError(f"a point is [x, y, z] in the part's own axes, not {point!r}")
        found.append((float(point[0]), float(point[1]), float(point[2])))
    return found


def _measure(part: StudyPart, state: _State, args: dict[str, Any]) -> str:
    """The part measured at the model's points (`sees.BenchMeasure`): each point measured once
    a study."""
    if part.measuring is None:
        return "refused: this study can't measure the part: it has no STEP file to measure"
    points = _points(args)
    key = json.dumps([[round(v, 3) for v in p] for p in points])
    if key in state.measured:
        return f"measured before:\n{state.measured[key]}"
    spent = sum(len(json.loads(k)) for k in state.measured)
    if spent + len(points) > MOST_MEASURED:
        return (f"refused: a study measures {MOST_MEASURED} points at the most, and "
                f"{spent} are measured: measure where you'll propose a region, or go on "
                "without")
    try:
        record = part.measuring(points, part.workdir / "measure" / f"{len(state.measured) + 1}")
    except Exception as exc:  # noqa: BLE001 - the bench failing is said, never a crash
        return f"measure couldn't: {type(exc).__name__}: {exc}"[:400]
    said = measured_said(record, part.defaults)
    state.measured[key] = said
    return said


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
        "\"depth\": MM, \"faces\": true, \"reason\": \"...\", ...settings}]`):",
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
    if part.picturing is not None and not loop.sees:
        lines += ["", "No picture of the part is sent: the model here takes no images."
                  + (" `measure` a place to see what it is." if part.measuring is not None
                     else "")]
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
                             limits=part.limits.said(), waiting=_waiting(part),
                             cases=[c.name for c in part.cases]))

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
        {"role": "system", "content": _system(loop, part)},
        {"role": "user", "content": _user(part, loop, base, _strategy_said(loop, part, state))},
    ]
    model_calls = 0
    # Broken tool calls running, since the model last answered (mqucifer/print-shop#501), and
    # the last one's kind, whose note the next try carries after the history, never in it
    # (mqucifer/print-shop#505).
    malformed = 0
    noted: str | None = None

    def outcome(why: str, **done: Any) -> StudyResult:
        strategy = loop.strategy if part.cases else None
        aims = _aims(part, state) if strategy is not None else []
        untried = (strategy.untried(state.done(), part.defaults, part.turn, aims,
                                    state.reads_made, lambda c: _holds(part, c),
                                    part.may_turn and len(part.shaper.poses) > 1)
                   + _untried_targets(loop, part, state)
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
                           choice=_choice_plain(loop, part, state, aims),
                           waiting=_waiting(part), cases=[c.name for c in part.cases],
                           pictures=_pictures_said(loop, part, state))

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
    if not base.error and not base.ruled_out:
        try:
            # Passing defaults are given regions first (mqucifer/print-shop#469).
            if _start_local(loop, part, state, base):
                messages[1]["content"] = _user(part, loop, base,
                                               _strategy_said(loop, part, state))
        except BaseException:
            _stop_all(part, state)
            raise
    if not base.error:
        try:
            # The defaults' limiting places, drawn before the model's first turn
            # (mqucifer/print-shop#478).
            _show(loop, part, state, messages, [DEFAULTS])
        except Exception as exc:  # noqa: BLE001 - pictures never end a study
            state.calls.append(LoopCall(tool="(pictures)", arguments={"of": [DEFAULTS]},
                                        result=f"not drawn: {type(exc).__name__}: {exc}"[:400],
                                        seconds=0.0))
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
                message = loop.chat(with_note(messages, noted), _tools(part))
            except CutOff as exc:
                model_calls += 1
                malformed = 0
                noted = None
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
            except Malformed as exc:
                # The model's broken tool call, which the server refused: asked again, as
                # sampling differs, and past the limit the study ends on the model's bad reply,
                # never as the model unreachable, nor with its pictures dropped
                # (mqucifer/print-shop#501). Only the kind is said. Asked again, it's with the
                # note for its kind (mqucifer/print-shop#505).
                model_calls += 1
                malformed += 1
                again = malformed <= loop.malformed_retries
                state.calls.append(LoopCall(
                    tool="(model)", arguments={}, seconds=0.0,
                    result=f"malformed tool call: {exc.kind}, " + (
                        "asked again with a note" if again else f"{malformed} times running")))
                if again:
                    noted = exc.kind
                    continue
                return ended(f"the model's tool call was malformed {malformed} times running "
                             f"({exc.kind}): its own bad reply")
            except Exception as exc:  # noqa: BLE001 - the model failing is an ending, said
                if not state.blind and _has_pictures(messages):
                    # A model that rejects images, where that couldn't be read beforehand: the
                    # pictures go, and the study goes on with text alone, said
                    # (mqucifer/print-shop#478). A model that fails without them ends as before.
                    model_calls += 1
                    state.blind = (f"the model refused a turn with pictures, "
                                   f"{type(exc).__name__}: {exc}"[:300])
                    _blind(messages, state.blind)
                    state.calls.append(LoopCall(tool="(model)", arguments={},
                                                result=f"pictures dropped: {state.blind}",
                                                seconds=0.0))
                    continue
                return ended(f"the model couldn't be reached: {type(exc).__name__}: {exc}"[:300])
            model_calls += 1
            malformed = 0
            noted = None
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
            if state.to_show:
                # The landed readings' places, after the turn's replies: a tool's reply can't
                # carry an image (mqucifer/print-shop#478).
                try:
                    _show(loop, part, state, messages, list(state.to_show))
                except Exception as exc:  # noqa: BLE001 - pictures never end a study
                    state.to_show.clear()
                    state.calls.append(LoopCall(
                        tool="(pictures)", arguments={}, seconds=0.0,
                        result=f"not drawn: {type(exc).__name__}: {exc}"[:400]))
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


def _named(names: list[str] | tuple[str, ...]) -> str:
    return ", ".join(f"`{n}`" for n in names) or "nothing"


#: The study tools' arguments renamed by mqucifer/print-shop#504, by their old names: the new
#: name, or None where it's gone. A stray of an old name is still refused, saying its new one.
RETIRED: dict[str, str | None] = {"why": REASON, "margin": "depth", "candidate": "recommended",
                                  "settings": None}
#: The 600 characters the loop's other refusals are cut to.
REFUSAL_CHARS = 600


def _stray_where(arg: str, offered: list[dict[str, Any]], shown: str, inside: str | None) -> str:
    """Where on offer an argument is taken, other than where it was given, as a predicate: "is
    `recommend`'s", "goes in a region round joints, in `read`'s `regions`". "" where nowhere."""
    tops, items = [], []
    for tool in offered:
        fn = tool["function"]
        name, properties = fn["name"], fn["parameters"]["properties"]
        if arg in properties and (name != shown or inside is not None):
            tops.append(f"`{name}`'s" if name != shown else f"`{name}`'s own, beside `{inside}`")
        for key, spec in properties.items():
            held = spec.get("items", {}).get("properties", {}) if spec.get("type") == "array" \
                else {}
            if arg in held and (name, key) != (shown, inside):
                items.append(f"a region round joints, in `{name}`'s `{key}`"
                             if (name, key) == ("read", "regions") and arg in JOINT_ONLY
                             else f"each of `{name}`'s `{key}`")
    said = []
    if tops:
        said.append(f"is {' and '.join(tops)}")
    if items:
        said.append(f"goes in {' and '.join(items)}")
    return ", and ".join(said)


def _taken_by(arg: str, offered: list[dict[str, Any]], shown: str, inside: str | None) -> str:
    """Where on offer an argument a call doesn't take is taken, said: another tool's, this tool's
    own beside the list it was given in, or an item's of a tool's list (mqucifer/print-shop#504).
    In a Qwen4 trial `read` was given `candidate`, `recommend`'s, and `pattern`, a setting, where
    neither belonged: the refusal names where each does, so the next try mends it. An old name
    says its new one, and where that's taken where it isn't here. "" where no tool on offer takes
    it, and it was never a study tool's."""
    if arg in RETIRED:
        new = RETIRED[arg]
        if new is None:
            return (f" `{arg}` is no more: give each setting at the top level, as a region's "
                    "are.")
        here = next(t["function"]["parameters"]["properties"] for t in offered
                    if t["function"]["name"] == shown)
        if inside is not None:
            here = here[inside]["items"]["properties"]
        where = "" if new in here else _stray_where(new, offered, shown, inside)
        return f" `{arg}` is now `{new}`" + (f", which {where}" if where else "") + "."
    where = _stray_where(arg, offered, shown, inside)
    return f" `{arg}` {where}." if where else ""


def _strays(name: str, args: dict[str, Any], offered: list[dict[str, Any]]) -> str:
    """Why a call to a study tool on offer isn't run, by its schema: an argument it doesn't take,
    at its top level or in an item of one of its lists, or one it needs left out. Never loosened:
    an argument the schema doesn't name is refused, whatever it holds (mqucifer/print-shop#504).
    The refusal says what the tool takes, and where on offer each stray is taken (`_taken_by`),
    in `REFUSAL_CHARS` at most, as the loop's other refusals are. "" where it's of the tool's
    shape, as far as names go: the tool checks its values."""
    spec = next(t["function"] for t in offered if t["function"]["name"] == name)
    properties = spec["parameters"]["properties"]
    takes = _named(list(properties))
    if unknown := [a for a in args if a not in properties]:
        return (f"refused: `{name}` wasn't run: it doesn't take {_named(unknown)}. It takes "
                f"{takes}." + "".join(_taken_by(a, offered, name, None) for a in unknown)
                )[:REFUSAL_CHARS]
    if missing := [a for a in spec["parameters"].get("required", []) if a not in args]:
        return (f"refused: `{name}` wasn't run: it needs {_named(missing)}. It takes {takes}."
                )[:REFUSAL_CHARS]
    for key, given in args.items():
        held = properties[key].get("items", {})
        if properties[key].get("type") != "array" or held.get("additionalProperties") is not False \
                or not isinstance(given, list):
            continue
        one = key.removesuffix("s")
        for k, item in enumerate(given, 1):
            if not isinstance(item, dict):
                continue
            if unknown := [a for a in item if a not in held["properties"]]:
                return (f"refused: `{name}` wasn't run: its {one} {k} doesn't take "
                        f"{_named(unknown)}. Each of its `{key}` takes "
                        f"{_named(list(held['properties']))}."
                        + "".join(_taken_by(a, offered, name, key) for a in unknown)
                        )[:REFUSAL_CHARS]
    return ""


def _tool(loop: StudyLoop, part: StudyPart, state: _State, name: str, args: dict[str, Any],
          started: float = 0.0, stop: threading.Event | None = None,
          ) -> tuple[str, dict[str, Any] | None]:
    offered = _tools(part)
    if any(t["function"]["name"] == name for t in offered) and (
            refused := _strays(name, args, offered)):
        return refused, None
    if name == "published":
        pattern = args.get("pattern")
        return published(str(pattern) if pattern else None, part.material,
                         float(part.defaults.line_width or 0.45),
                         float(part.defaults.layer_height or 0.2)), None
    if name == "read":
        return _read(loop, part, state, args), None
    if name == "wait":
        return _wait(loop, state, started, stop, part), None
    if name == "measure" and part.measuring is not None:
        return _measure(part, state, args), None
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
    return f"no tool {name!r}: {', '.join(t['function']['name'] for t in offered)}", None


def _read(loop: StudyLoop, part: StudyPart, state: _State, args: dict[str, Any]) -> str:
    """Queue a candidate: it's read on the reads' threads, within the host's budget, and the
    model goes on. Its row is in the table from now, so the table's order is the order it was
    asked in, whatever order the readings land in."""
    state.drain()
    if state.own >= loop.max_candidates:
        return (f"refused: {state.own} candidates of your own is the most. Recommend one of "
                "those read.")
    return _queue(loop, part, state, part.shaper.candidate(f"c{state.own + 1}", args))


def _queue(loop: StudyLoop, part: StudyPart, state: _State, candidate: Candidate) -> str:
    """Queue a candidate made, the model's or the study's own, inside the strategy: what it
    says. Raises ValueError where it's refused, and `_Spent` where the budget has no read for
    it."""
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
        # An open target it takes reads it though it's no lighter than a pass, or saves too
        # little (mqucifer/print-shop#433); what it makes stronger is still what gives first.
        candidate = replace(candidate, aim=aim, explores=_explores(loop, part, state, candidate))
        done = state.done()
        # Under a thin margin, so does any stronger than the thin pass where it gives first,
        # against a pass without the margin (mqucifer/print-shop#440).
        thin_said = "" if candidate.explores else _thin_explores(loop, part, state, candidate,
                                                                 done)
        if why := strategy.settled(candidate, done, part.defaults, bool(candidate.explores),
                                   bool(thin_said)):
            raise ValueError(f"not read, as it's {why}")
        with state.lock:
            waiting = [n for n in state.pending if n not in state.gated]
            made = state.reads_made
        if made >= strategy.most_reads:
            raise _Spent(f"the budget of {strategy.most_reads} strength reads is spent: "
                         f"recommend {_by_rule(loop, state)}")
        ranked = ""
        if made + len(waiting) >= strategy.most_reads:
            # Sliced, as every candidate is; its read is weighed with the others' as each is
            # sliced, by the model's rank, then the lightest first (mqucifer/print-shop#440).
            ranked = (f"the {strategy.most_reads - made} strength reads left are fewer than the "
                      f"candidates queued ({', '.join([*waiting, candidate.name])}): each is "
                      "sliced, and the reads go by your rank, then the lightest first; the rest "
                      "are sliced only")
    else:
        thin_said = ranked = ""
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
            with state.ready:
                state.finished.add(name)
                state.gated.add(name)
                # A candidate waiting for its read may come next, or be settled by this one.
                state.ready.notify_all()
            state.landed.put(name)

    state.pending[name] = state.reads.submit(read)
    notes = [f"  before slicing: {'; '.join(candidate.notes)}"] if candidate.notes else []
    if candidate.aim:
        notes.append(f"  the strategy: {candidate.aim}")
    if candidate.explores:
        notes.append(f"  it takes what's open, so it's read though it's heavier: "
                     f"{candidate.explores}")
    elif thin_said:
        notes.append(f"  it's {thin_said}, so it's read though it's heavier than a pass without "
                     "the margin")
    if ranked:
        notes.append(f"  {ranked}")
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
    # Each drawn for the model once its turn's replies are in (mqucifer/print-shop#478).
    state.to_show += [n for n in names if n not in state.to_show]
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
    chosen = str(args["recommended"]).strip()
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
    held = loop.strategy is not None and part is not None and bool(part.cases)
    if held and part is not None and (explored := _explore_first(loop, part, state)):
        # Reads left and a target open: the study reads it before it ends
        # (mqucifer/print-shop#433).
        return explored, None
    if chosen != "none":
        reading = names.get(chosen)
        if reading is None:
            return (f"refused: no candidate {chosen!r} was read: {', '.join(names)}", None)
        if not reading.passes:
            return (f"refused: {chosen} doesn't pass every case: {reading.why_not()}"[:600],
                    None)
        if held and loop.strategy is not None:
            choice = choose(state.done(), loop.strategy.thin_margin)
            if choice.chosen is not None and choice.chosen is not reading:
                return (f"refused: the recommendation is {loop.strategy.rule()}: that's "
                        f"{choice.chosen.candidate.name}, as {choice.why}. Recommend it, with "
                        "your reason; the review shows the others beside it", None)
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
                                        "reason": str(args[REASON]).strip(),
                                        "lessons": lessons})
