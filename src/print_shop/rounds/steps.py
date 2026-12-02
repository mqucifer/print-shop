"""An assembly run's steps: the order its parts go together in (mqucifer/print-shop#434).

An assembly run places the approved parts and reads that they sit together (`assembled.py`), and
nothing worked out the order they go together in. A part's way on can be blocked by a part that
isn't in place yet at its step, and two pieces can be fitted round something one rigid piece
couldn't. A design run's end check slid a whole two-piece leg past a shelf as one body and read it
`BLOCKED`; whether that's real depends on the order. The Sponsor, 2026-12-01: "thats what the
orchestrator should have performed in its assembly check and should have determined what the BEST
method is for assembling".

**The proposal.** The assembly file's `steps`, in order, each a part's name, or a sub-assembly put
together first, `{"parts": ["lower", "upper"], "way": "-z"}`: its parts go together in the order
named, and then it goes on as one body. `way` is the way it moves going on, toward its seat, as a
dovetail's `slides` is. A part no step names goes on after them, alone, in the assembly's order.
With no `steps`, each part is a step, in the assembly's order.

**Each step's way on** is from its joints with what's in place: a dovetail's `slides`, its tail
going in along it and its socket against it. Where no dovetail joins it to a part in place it's the
step's own `way`, or the way of the sub-assembly it was split from. A bolt says where it is, not
which way its parts come together. With no way, the step isn't read, and the run is sent back to
give one: it's never taken as clear.

**Each step is read against only the parts in place at that step**, by `fit-on <first part's file>
--as <it> --with <the rest> --onto <the files in place> --part <the parts in place> --placed
<assembly> --along <its way out> --from clear`, at `fit-on`'s own steps: finely wherever the parts
can meet, coarsely elsewhere, within its cap (mqucifer/print-shop#432). The first step goes onto
nothing, and isn't read; a sub-assembly's own parts are read going together first, each onto those
before it.

**A step goes on where it reads `CLEAR`, or where it's a snap:** it reads `BLOCKED`, and at every
place it passes, deepest first, an arm gives way that `bend` reads `OK`, as the end checks pass one
(a dovetail's latch is meant to be `BLOCKED`): the arm `bench/arm.py` finds at the place, on the
file in the way and then on the part that moves, and `bend` on the first found: the end checks'
own `arm_bent`, every given part looked at, as each is a printed part another run approved. Its
layers are the part's as its print pose records them (`print_poses`): a `.part.json` sidecar's
`down` beside it, or the approving run's `on_bed` at its stop for approval, the file matched by
what it holds. Never the assembly file's `layers`, the model's word. Where neither records one,
it's bent at every axis and the worst reading taken. A place where the parts overlap as they sit,
where no arm is found, or where `bend` reads anything but `OK` stops the step, and the places
after it aren't bent. **Never otherwise.**

**The search.** The proposal is read first. Where a step of it doesn't go on, it's mended there: a
sub-assembly is split into its parts where it stands, and a part blocked by parts already in place
is moved to go before the first of them, and the order walked again, reading only what's new. On
twenty blocks with one pair the wrong way round that's about a reading a part. Where mending comes
round to an order it's had, or a step has nothing in place to go before, every order is tried:
each step in turn next, as it is or, a sub-assembly, split where it stands, so the proposal's order
is kept as far as anything keeps it. Splitting before reordering matters: on the planted post, the
plate first, then the upper piece on it, then the lower pushed up from under both also reads clear,
and nobody builds it so. A part blocked against what's in place is blocked against more, and one
clear against more is clear against less, so a reading is used again for those (`fit-on` reads
every step of the way from past every box, so what it reads against fewer parts is a part of what
it reads against more). At most `MOST_READS` readings, or `PER_PART` a part where that's more:
past them, no order was found, "can't tell".

**What it comes to** (`Order.status`). An order that works is said at the stop for approval. Where
none works, a step has no way on, or the `steps` can't be read, the run is sent back to the model,
as for any check that doesn't pass: the round isn't met, the reply says the proposal's first step
that doesn't go on, what's in place, each place it's blocked and what was bent there, and how to
change the `steps`. If the given parts can't go together in any order, the model asks a person, and
the question shows the reading at its top. Past the most readings, or where the bench had no answer
at the step that stops it, it's "can't tell", said at the stop.

**It's said, and it's kept.** `done`'s reply and the stop for approval give the order as numbered
steps in plain words, each with its joints and what read it, and a picture a step, the part going
on in orange among those in place (`draw`). `steps.json`, beside a copy of the assembly file, keeps
it at the stop, `rounds/nnn/steps.json` each `done`'s, the ledger's `assemblies` row its `steps`,
and its `standing` row whether it passed.

**Not in it:** a part's `with` files, such as a frame's panes, which go with it and aren't read
here; a way on that isn't one straight line; a sub-assembly's own arms where it moves as one; and
whether a part is held up by anything while the next goes on, or which way up the person holds it.
"""

from __future__ import annotations

import json
import posixpath
import shlex
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from print_shop.bench import colours as colours_module
from print_shop.rounds import end_checks, judge, paths
from print_shop.rounds.box import Box
from print_shop.rounds.needs import Need
from print_shop.rounds.tools import recorded

WAYS = ("+x", "-x", "+y", "-y", "+z", "-z")
AXES = ("x", "y", "z")
#: The most `fit-on` readings one `done` reads looking for an order: this many, or `PER_PART` a
#: part, whichever is more. Mending the proposal where it's blocked takes about one a part.
MOST_READS = 40
PER_PART = 6
#: The places of a reading kept and said, deepest first.
PLACES = 3
HEADING = "The order to put it together in, each step read against what's in place by `fit-on`"
FIRST = "first"
#: How each step is drawn: the part going on, and what's in place.
MOVING, IN_PLACE = "orange", "grey"
VIEWS = ("iso",)
#: What an order comes to: it works; it doesn't, which sends the run back to the model, as every
#: check that doesn't pass does; or it can't be told, said at the stop.
WORKS, SENT_BACK, UNSURE = "works", "sent back", "can't tell"
#: The heading an order that couldn't be told leads the stop under.
UNTOLD = "Can't tell the order to put it together in"
#: The ledger's `standing` row for it.
CHECK = "steps"
#: The round's opening where it's what didn't pass.
DIDNT = "and the order its parts go together in doesn't pass."
SIZE = "512"
#: A part's sidecar, beside it, as the print side reads one (`setup/context.py`).
SIDECAR = ".part.json"


def opposite(way: str) -> str:
    return ("-" if way[0] == "+" else "+") + way[1]


@dataclass(frozen=True)
class Step:
    """A part, or a sub-assembly put together first, that goes on in one move."""

    parts: tuple[str, ...]
    #: The way it moves going on, as the steps give it, or nothing.
    way: str = ""

    @property
    def name(self) -> str:
        return "+".join(self.parts)


@dataclass
class Read:
    """One step's reading: what moved, its way on, onto what, and what `fit-on` read."""

    parts: list[str]
    way: str
    onto: list[str]
    way_from: str = ""
    command: str = ""
    verdict: str = ""
    why: str = ""
    places: list[dict[str, Any]] = field(default_factory=list)
    numbers: dict[str, Any] = field(default_factory=dict)
    #: Where it reads `BLOCKED`: each place's arm and `bend`, as the end checks read them, until
    #: one doesn't take it; and whether every place's did, a snap, which goes on.
    bends: list[dict[str, Any]] = field(default_factory=list)
    snaps: bool = False
    #: The round it was read at where it's kept from one before a part's re-approval, as
    #: neither the part going on nor any in place changed since (mqucifer/print-shop#452).
    kept_from: int = 0

    @property
    def clear(self) -> bool:
        """Whether the step goes on: nothing in its way, or a snap, every place it passes an
        arm that `bend` reads `OK`, as the end checks pass one. Never otherwise."""
        if not self.onto and self.verdict == FIRST:
            return True
        return self.verdict == "CLEAR" or (self.verdict == "BLOCKED" and self.snaps)

    def plain(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if k != "numbers"}


@dataclass
class Done:
    """A step of the order found: what goes on, and each reading it took."""

    n: int
    step: Step
    onto: list[str]
    reads: list[Read]

    def plain(self) -> dict[str, Any]:
        return {
            "n": self.n,
            "parts": list(self.step.parts),
            "onto": self.onto,
            "reads": [r.plain() for r in self.reads],
        }


@dataclass
class Order:
    """The order an assembly's parts go together in, or why none was found."""

    assembly: str
    proposed: list[Step] = field(default_factory=list)
    proposed_from: str = ""
    steps: list[Done] = field(default_factory=list)
    works: bool = False
    #: The proposal's first step that doesn't read `CLEAR`, where one doesn't.
    blocked: Read | None = None
    readings: int = 0
    #: The most readings it could take.
    most: int = MOST_READS
    #: Every `fit-on` reading the search took, in order.
    reads: list[Read] = field(default_factory=list)
    spent: bool = False
    unread: str = ""
    #: Each step's picture, kept at the stop, by its number; 0 is the blocked step's.
    pictures: dict[int, str] = field(default_factory=dict)
    #: The assembly file as the steps read it.
    found: Shape | None = None
    #: How many readings it took kept from a round before a part's re-approval.
    kept: int = 0

    @property
    def same_as_proposed(self) -> bool:
        return self.works and self.blocked is None

    @property
    def status(self) -> str:
        """`WORKS`; `SENT_BACK` where the steps can't be read, a step has no way on, or every
        order has a step that reads `BLOCKED` and doesn't bend past; else `UNSURE`: past the
        most readings, or the bench had no answer at the step that stops it."""
        if self.works:
            return WORKS
        if self.unread:
            return SENT_BACK
        if self.blocked is not None and not self.blocked.command:
            return SENT_BACK
        if self.spent or self.blocked is None or self.blocked.verdict != "BLOCKED":
            return UNSURE
        return SENT_BACK

    def plain(self) -> dict[str, Any]:
        return {
            "assembly": self.assembly,
            "works": self.works,
            "proposed": [{"parts": list(s.parts), "way": s.way} for s in self.proposed],
            "proposed_from": self.proposed_from,
            "steps": [one.plain() for one in self.steps],
            "status": self.status,
            "blocked": self.blocked.plain() if self.blocked else None,
            "readings": self.readings,
            "most": self.most,
            "reads": [r.plain() for r in self.reads],
            "spent": self.spent,
            "unread": self.unread,
            "pictures": {str(k): v for k, v in self.pictures.items()},
            "said": said(self),
        }


class Unread(ValueError):
    """The assembly's steps can't be read: why."""


@dataclass(frozen=True)
class Shape:
    """What of the assembly file the steps read: each part's file and its joints. Not its
    `layers`, the model's word: a bend reads each part's layers from its print pose."""

    assembly: str
    files: dict[str, str]
    joints: list[dict[str, Any]]
    proposed: list[Step]
    proposed_from: str


def shape(where: Path, assembly: str) -> Shape:
    """The assembly file in `where`, as the steps read it, or `Unread` with why."""
    try:
        data = json.loads(paths.read_bytes_inside(where, assembly).decode("utf-8"))
    except (OSError, ValueError) as exc:
        raise Unread(f"`{assembly}` couldn't be read: {str(exc)[:200]}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("parts"), list):
        raise Unread(f"`{assembly}` has no `parts`")
    folder = posixpath.dirname(assembly)
    files: dict[str, str] = {}
    for entry in data["parts"]:
        if isinstance(entry, dict) and entry.get("name") and entry.get("file"):
            name = str(entry["name"])
            file = str(entry["file"])
            files[name] = posixpath.join(folder, file) if folder else file
    joints = [j for j in data.get("joints") or [] if isinstance(j, dict)]
    proposed, said = _proposed(data.get("steps"), list(files))
    return Shape(assembly, files, joints, proposed, said)


def _proposed(given: Any, names: list[str]) -> tuple[list[Step], str]:
    """The steps the assembly proposes, and where they're from."""
    shape_of = (
        "`steps` is a list, in order, of a part's name or a sub-assembly put together first, "
        '{"parts": ["lower", "upper"], "way": "-z"}, `way` the way it moves going on, one of '
        + ", ".join(WAYS)
    )
    if given is None:
        return [Step((name,)) for name in names], "the assembly's parts, in its order"
    if not isinstance(given, list):
        raise Unread(f"{shape_of}, not {given!r}")
    found: list[Step] = []
    seen: list[str] = []
    for entry in given:
        if isinstance(entry, str):
            parts, way = [entry], ""
        elif isinstance(entry, list):
            parts, way = entry, ""
        elif isinstance(entry, dict) and set(entry) <= {"parts", "way"} and "parts" in entry:
            parts, way = entry["parts"], entry.get("way") or ""
            parts = [parts] if isinstance(parts, str) else parts
        else:
            raise Unread(f"{shape_of}, not {entry!r}")
        if not isinstance(parts, list) or not parts or way not in ("", *WAYS):
            raise Unread(f"{shape_of}, not {entry!r}")
        for part in parts:
            if part not in names:
                raise Unread(
                    f"`steps` names {part!r}, and the assembly's parts are {', '.join(names)}"
                )
            if part in seen:
                raise Unread(f"`steps` names {part} twice: each part goes on once")
            seen.append(str(part))
        found.append(Step(tuple(str(p) for p in parts), str(way)))
    found += [Step((name,)) for name in names if name not in seen]
    return found, "the assembly's `steps`"


class Steps:
    """The order's search, each reading by `fit-on` in a fresh container over `where`."""

    def __init__(
        self,
        box: Box,
        where: Path,
        kept: Path,
        found: Shape,
        poses: dict[str, tuple[str, str]] | None = None,
    ) -> None:
        self.box, self.where, self.kept, self.shape = box, where, kept, found
        #: Each given file's layers axis as its print pose records it, and where that's from.
        self.poses = dict(poses or {})
        #: Each reading by its moving parts and way: the parts in place, and what it read.
        self.read: dict[tuple[tuple[str, ...], str], list[tuple[frozenset[str], Read]]] = {}
        self.readings = 0
        self.bends = 0
        #: The most readings: `MOST_READS`, or `PER_PART` a part, whichever is more.
        self.most = max(MOST_READS, PER_PART * len(found.files))
        self.taken: list[Read] = []
        self.dead: set[tuple[frozenset[str], frozenset[Step]]] = set()
        #: Each reading kept from a round before a re-approval that answered one here.
        self.kept_used: set[int] = set()

    def seed(self, before: list[dict[str, Any]]) -> None:
        """The readings of a round before a part's re-approval, each where neither the parts it
        moved nor those in place are a changed part's (mqucifer/print-shop#452): each answers
        this search as one read here would."""
        files = self.shape.files
        for one in before:
            names = [*(one.get("parts") or []), *(one.get("onto") or [])]
            changed = set(one.get("changed") or [])
            if not one.get("command") or not one.get("verdict") or not names:
                continue
            if any(name not in files or files[name] in changed for name in names):
                continue
            keys = (
                "parts", "way", "onto", "way_from", "command", "verdict", "why", "places",
                "bends", "snaps",
            )  # fmt: skip
            read = Read(**{k: one[k] for k in keys if k in one})
            read.kept_from = int(one.get("kept_from") or 0)
            read.numbers = {"places": list(read.places)}
            key = (tuple(read.parts), read.way)
            self.read.setdefault(key, []).append((frozenset(read.onto), read))

    # Ways

    def way_on(
        self, parts: tuple[str, ...], in_place: frozenset[str], given: str
    ) -> tuple[str, str]:
        """The way a step moves going on, and where that's from: a dovetail joining it to a
        part in place, or the way given, or nothing."""
        for joint in self.shape.joints:
            between = [str(p) for p in joint.get("between") or []]
            slides = joint.get("slides")
            if joint.get("kind") != "dovetail" or len(between) != 2 or slides not in WAYS:
                continue
            tail, socket = between
            if tail in parts and socket in in_place:
                return str(slides), f"the dovetail {tail}+{socket}, its tail going in {slides}"
            if socket in parts and tail in in_place:
                way = opposite(str(slides))
                return way, f"the dovetail {tail}+{socket}, its socket going on {way}"
        if given:
            return given, "the assembly's `steps`"
        return "", ""

    # Readings

    def command(self, parts: tuple[str, ...], onto: list[str], way: str) -> str:
        files = list(dict.fromkeys(self.shape.files[p] for p in onto))
        words = ["fit-on", self.shape.files[parts[0]], "--as", parts[0]]
        if len(parts) > 1:
            words += ["--with", *parts[1:]]
        words += ["--onto", *files, "--part", *onto, "--placed", self.shape.assembly]
        # No `--step`: `fit-on` reads finely wherever parts can meet, coarsely elsewhere, within
        # its cap (mqucifer/print-shop#432), so a whole leg's way on reads as a lid's does.
        words += ["--along", opposite(way), "--from", "clear"]
        return shlex.join(words)

    def known(self, parts: tuple[str, ...], way: str, in_place: frozenset[str]) -> Read | None:
        """A reading that answers this one: the same; or `BLOCKED` and not bent past, against
        fewer of what's in place; or clear, or bent past at every place, against more, as what
        it passes against fewer is some of what it passed then."""
        for onto, one in self.read.get((parts, way), []):
            if onto == in_place:
                return one
            if one.verdict == "BLOCKED" and not one.snaps and onto <= in_place:
                return one
            if one.clear and in_place <= onto:
                return one
        return None

    def one(self, parts: tuple[str, ...], in_place: frozenset[str], given: str) -> Read:
        """One move: `parts` as one body onto what's in place."""
        onto = [p for p in self.shape.files if p in in_place]
        if not onto:
            return Read(list(parts), "", [], verdict=FIRST, why="nothing is in place yet")
        way, source = self.way_on(parts, in_place, given)
        if not way:
            named = parts[0] if len(parts) == 1 else "+".join(parts)
            example = json.dumps({"parts": list(parts), "way": "-z"})
            return Read(
                list(parts),
                "",
                onto,
                verdict="",
                why=(
                    f"no way on for `{named}`: no dovetail joins it to a part in place, and the "
                    f"assembly's `steps` gives it no `way`. Give it as `{example}`, the way it "
                    "moves going on"
                ),
            )
        known = self.known(parts, way, in_place)
        if known is not None:
            if known.kept_from:
                self.kept_used.add(id(known))
            return known
        if self.readings >= self.most:
            raise Spent
        self.readings += 1
        command = self.command(parts, onto, way)
        need = Need(
            f"step-{self.readings}",
            "a step's way on, against what's in place",
            "derived",
            "bench",
            command=command,
            verdicts=["CLEAR"],
        )
        reading = judge.read_need(self.box, need, self.where, self.kept)
        record = reading.record or {}
        numbers = dict(record.get("numbers") or {})
        found = Read(
            list(parts),
            way,
            onto,
            source,
            command,
            reading.verdict,
            str(record.get("why") or reading.why)[: end_checks.WHY_CHARS],
            [_place(p) for p in (numbers.get("places") or [])[:PLACES]],
            numbers,
        )
        if found.verdict == "BLOCKED":
            found.bends, found.snaps = self.bent(found)
        self.read.setdefault((parts, way), []).append((in_place, found))
        self.taken.append(found)
        return found

    def bent(self, read: Read) -> tuple[list[dict[str, Any]], bool]:
        """Each place a step reads `BLOCKED` at, deepest first, as the end checks read a place:
        the arm `bench/arm.py` finds there, on the file in the way and then on the part that
        moves, and `bend` on the first found. A place goes where `bend` reads it `OK`; a place
        where the parts overlap as they sit, where no arm is found, or `bend` reads anything
        else, stops it, and the rest aren't read. Every place going is a snap: the step goes on.
        A sub-assembly's own arms aren't looked for, as which of its parts is at a place isn't
        said."""
        places = list(read.numbers.get("places") or [])
        if not places:
            return [], False
        if len(places) > end_checks.MOST:
            many = f"it passes {len(places)} places, past the {end_checks.MOST} bent"
            return [{"why": many}], False
        out: list[dict[str, Any]] = []
        for place in places:
            one = self.place_bent(read, place)
            out.append(one)
            if one.get("verdict") != "OK":
                return out, False
        return out, True

    def place_bent(self, read: Read, place: dict[str, Any]) -> dict[str, Any]:
        """One place, by the end checks' own `arm_bent`: every file looked at, as each given
        part here is a printed part another run approved, and each bent at the layers its print
        pose records, or at every axis, the worst taken, where none does."""
        where = _place_said(place)
        if place.get("seated"):
            return {"place": where, "why": "the parts overlap where they sit, which no bend clears"}
        across = end_checks._axis(place.get("across"))
        if not across:
            return {"place": where, "why": "its depth isn't across x, y or z"}
        one = end_checks.Place(
            0,
            str(place.get("file")),
            [[float(c) for c in corner] for corner in place["box"]],
            float(place["depth_mm"]),
            across,
            float(place.get("out_mm") or 0),
            False,
            read_as=str(place.get("read_as") or place.get("file")),
        )
        sides = [end_checks.Side(one.file, one.read_as)]
        if len(read.parts) == 1:
            moving = str(read.numbers.get("moving") or "")
            sides.append(end_checks.Side(self.shape.files[read.parts[0]], moving, moves=True))
        self.bends += 1
        found = end_checks.arm_bent(
            self.box,
            sides,
            one,
            opposite(read.way),
            read.numbers.get("placed") or {},
            self.layers,
            self.where,
            self.kept,
            f"step-bend-{self.bends}",
            bend_given=True,
        )
        if not found.command:
            why = "no arm that could give way was found: " + "; ".join(found.no_arm)
            return {"place": where, "why": why}
        file = found.file
        return {
            "place": where,
            "file": file,
            "command": found.command,
            "verdict": found.verdict,
            "why": found.why,
            "layers": found.layers,
            "layers_from": self.poses.get(file, ("", "no print pose is recorded"))[1],
            "every": found.every,
        }

    def layers(self, file: str) -> list[str]:
        """A part's layers axes to bend it at: the one its print pose records, or every axis."""
        pose = self.poses.get(file)
        return [pose[0]] if pose else list(AXES)

    def step(self, step: Step, in_place: frozenset[str]) -> list[Read]:
        """A step's readings: a sub-assembly's own parts going together, each onto those before
        it, then the whole onto what's in place. It's taken where every one goes; the readings
        stop at the first that doesn't."""
        reads: list[Read] = []
        for k in range(1, len(step.parts)):
            one = self.one((step.parts[k],), frozenset(step.parts[:k]), step.way)
            reads.append(one)
            if not one.clear:
                return reads
        reads.append(self.one(step.parts, in_place, step.way))
        return reads

    # The search

    def blockers(self, read: Read) -> set[str]:
        """The parts in place a reading names at a place it's blocked at."""
        found: set[str] = set()
        for place in read.numbers.get("places") or []:
            named = str(place.get("read_as") or place.get("file") or "")
            if " as " in named:
                found.add(named.rsplit(" as ", 1)[1])
                continue
            found |= {p for p in read.onto if self.shape.files.get(p) == named}
        return found

    def mended(self, units: tuple[Step, ...]) -> Walked | None:
        """The proposal, mended where it's blocked, before anything wider is tried: a
        sub-assembly whose step doesn't go is split into its parts where it stands, and a part
        blocked by parts already in place is moved to go before the first of them. Each order is
        walked from the start, reading again only what's new. None where a step has no way on,
        nothing it names is in place, or an order comes round again."""
        order = list(units)
        seen: set[tuple[Step, ...]] = set()
        while tuple(order) not in seen:
            seen.add(tuple(order))
            walked: Walked = []
            in_place: frozenset[str] = frozenset()
            stuck: tuple[int, Read] | None = None
            for k, unit in enumerate(order):
                reads = self.step(unit, in_place)
                bad = next((r for r in reads if not r.clear), None)
                if bad is not None:
                    stuck = (k, bad)
                    break
                walked.append((unit, in_place, reads))
                in_place = in_place | set(unit.parts)
            if stuck is None:
                return walked
            k, bad = stuck
            unit = order[k]
            if not bad.command:
                return None
            if len(unit.parts) > 1:
                order[k : k + 1] = [Step((part,), unit.way) for part in unit.parts]
                continue
            before = [i for i, one in enumerate(order[:k]) if set(one.parts) & self.blockers(bad)]
            if not before:
                return None
            order.insert(before[0], order.pop(k))
        return None

    def order(self, in_place: frozenset[str], units: tuple[Step, ...]) -> Walked | None:
        """The nearest order of `units` that goes at every step, or None, every order tried:
        each unit in turn goes on next, as it is, or a sub-assembly split into its parts where
        it stands, so the proposal's order is kept as long as anything keeps it."""
        if not units:
            return []
        key = (in_place, frozenset(units))
        if key in self.dead:
            return None
        for k, unit in enumerate(units):
            reads = self.step(unit, in_place)
            if all(r.clear for r in reads):
                rest = self.order(in_place | set(unit.parts), units[:k] + units[k + 1 :])
                if rest is not None:
                    return [(unit, in_place, reads), *rest]
            if len(unit.parts) > 1:
                split = tuple(Step((part,), unit.way) for part in unit.parts)
                rest = self.order(in_place, units[:k] + split + units[k + 1 :])
                if rest is not None:
                    return rest
        self.dead.add(key)
        return None

    def proposal_blocked(self, proposed: list[Step]) -> Read | None:
        """The proposal's first step that doesn't go, read as the search read it."""
        in_place: frozenset[str] = frozenset()
        for step in proposed:
            reads = self.step(step, in_place)
            failing = next((r for r in reads if not r.clear), None)
            if failing is not None:
                return failing
            in_place = in_place | set(step.parts)
        return None


#: An order as walked: each step, what was in place, and its readings.
Walked = list[tuple[Step, frozenset[str], list[Read]]]


class Spent(RuntimeError):
    """More readings than the most."""


def _place(place: dict[str, Any]) -> dict[str, Any]:
    keep = ("file", "read_as", "box", "depth_mm", "across", "out_mm", "seated")
    return {k: place.get(k) for k in keep}


def find(
    box: Box,
    where: Path,
    kept: Path,
    assembly: str,
    poses: dict[str, tuple[str, str]] | None = None,
    before: list[dict[str, Any]] | None = None,
) -> Order:
    """The order the assembly's parts go together in, read in `where`, every reading kept under
    `kept`: the proposal; else the proposal mended where it's blocked; else every order. After a
    part's re-approval, `before` is the readings of the round read before it, each kept where it
    touches no changed part (mqucifer/print-shop#452)."""
    order = Order(assembly)
    try:
        found = shape(where, assembly)
    except Unread as exc:
        order.unread = str(exc)
        return order
    order.found = found
    order.proposed, order.proposed_from = found.proposed, found.proposed_from
    steps = Steps(box, where, kept, found, poses)
    steps.seed(before or [])
    order.most = steps.most
    done: Walked | None = None
    try:
        order.blocked = steps.proposal_blocked(found.proposed)
        no_way = order.blocked is not None and not order.blocked.command
        if not no_way:
            done = steps.mended(tuple(found.proposed))
            if done is None:
                done = steps.order(frozenset(), tuple(found.proposed))
    except Spent:
        order.spent = True
    order.readings, order.reads = steps.readings, steps.taken
    order.kept = len(steps.kept_used)
    if done is not None:
        order.works = True
        order.steps = [
            Done(n, step, sorted(onto, key=list(found.files).index), reads)
            for n, (step, onto, reads) in enumerate(done, 1)
        ]
    return order


def print_poses(
    given: list[tuple[str, str | None]], where: Path, ledger: Any
) -> dict[str, tuple[str, str]]:
    """Each given file's layers axis as its print pose records it, and where that's from: the
    run that approved it, its `on_bed` at its latest stop for approval whose files hold what
    this file holds (by `paths.content_hash`); else a `.part.json` sidecar beside it, its
    `down`. A file neither records is left out, and is bent at every axis. `given` is each
    file and the run that approved it."""
    found: dict[str, tuple[str, str]] = {}
    for file, run in given:
        inside = paths.inside(where, file)
        if inside is None or not inside.is_file():
            continue
        holds = paths.content_hash(file, inside.read_bytes())
        rows = (
            ledger.rows(
                "SELECT n, part_hashes, review FROM approvals WHERE run=? ORDER BY n DESC", run
            )
            if run
            else []
        )
        for row in rows:
            try:
                hashes = json.loads(row["part_hashes"] or "{}")
                on_bed = (json.loads(row["review"] or "{}") or {}).get("on_bed") or {}
            except ValueError:
                continue
            named = [n for n, h in hashes.items() if h == holds and on_bed.get(n) in WAYS]
            if named:
                side = on_bed[named[0]]
                found[file] = (
                    side[1],
                    f"`{run}`'s `on_bed` at its stop for approval {row['n']}, `{named[0]}` on "
                    f"its {side} side",
                )
                break
        if file in found:
            continue
        sidecar = posixpath.splitext(file)[0] + SIDECAR
        beside = paths.inside(where, sidecar)
        if beside is None or not beside.is_file():
            continue
        try:
            down = (json.loads(beside.read_text(encoding="utf-8")) or {}).get("down")
        except (ValueError, AttributeError):
            continue
        if down in WAYS:
            found[file] = (str(down)[1], f"its sidecar `{sidecar}`, `down` {down}")
    return found


# What's said


def _named(parts: list[str] | tuple[str, ...]) -> str:
    named = [f"`{p}`" for p in parts]
    return named[0] if len(named) == 1 else ", ".join(named[:-1]) + f" and {named[-1]}"


def _joined(found: Shape, parts: list[str] | tuple[str, ...], onto: list[str]) -> str:
    """How a step's parts are joined to what's in place, from the assembly's joints."""
    kinds = {
        "bolted": "bolted to",
        "through": "bolted through to",
        "bonded": "glued to",
        "dovetail": "slid into its dovetail with",
        "touching": "resting against",
    }
    said = []
    for joint in found.joints:
        between = [str(p) for p in joint.get("between") or []]
        if len(between) != 2:
            continue
        mine = [p for p in between if p in parts]
        theirs = [p for p in between if p in onto]
        if len(mine) == 1 and len(theirs) == 1:
            said.append(f"{kinds.get(str(joint.get('kind')), 'joined to')} `{theirs[0]}`")
    return "; ".join(said)


def _read_said(read: Read) -> str:
    if read.verdict == FIRST:
        return "nothing is in place yet, so nothing is in its way"
    if not read.command:
        return f"can't tell: {read.why}"
    said = f"`{read.command}` reads {read.verdict or 'no verdict'}: {read.why}"
    if read.kept_from:
        said += (
            f" (kept as read at round {read.kept_from}: neither it nor what's in place was "
            "approved again since)"
        )
    if read.snaps:
        said += (
            ". It's a snap: at every place it passes, an arm gives way and `bend` reads it OK, as "
            "the end checks pass one"
        )
    return said


def _bend_said(one: dict[str, Any]) -> str:
    if not one.get("command"):
        return f"at {one.get('place') or 'it'}: {one['why']}"
    said = f"at {one.get('place')}: `{one['command']}` reads {one['verdict']}: {one['why']}"
    every = one.get("every") or []
    if every:
        each = ", ".join(f"{e['layers']} {e['verdict']}" for e in every)
        return (
            f"{said}. No print pose is recorded for `{one['file']}`, so it was bent with its "
            f"layers along each axis, and the worst taken: {each}"
        )
    return f"{said}, its layers along {one.get('layers')} from {one.get('layers_from')}"


def _place_said(place: dict[str, Any]) -> str:
    box = place.get("box") or [[0, 0, 0], [0, 0, 0]]
    where = " to ".join("(" + ", ".join(f"{c:.4g}" for c in corner) + ")" for corner in box)
    how = "where it sits" if place.get("seated") else f"{float(place['out_mm']):g} mm out"
    return (
        f"`{place.get('read_as') or place.get('file')}` at {where}, "
        f"{float(place['depth_mm']):.3f} mm deep, {how}"
    )


def step_lines(order: Order) -> list[str]:
    """Each step of the order, numbered, in plain words, with what read it."""
    found = order.found
    lines: list[str] = []
    for done in order.steps:
        last = done.reads[-1]
        parts = done.step.parts
        files = ", ".join(f"`{found.files[p]}`" for p in parts) if found else ""
        if len(parts) > 1:
            first = f"{done.n}. Put {_named(parts)} together first, in that order"
            inner = done.reads[:-1]
            first += (
                ": " + "; ".join(f"`{r.parts[0]}` on along {r.way}" for r in inner) if inner else ""
            )
            first += ". Then "
            what = "bring them on as one"
        else:
            first = f"{done.n}. "
            them = _named(parts) + (f" ({files})" if files else "")
            what = f"Bring {them} on" if done.onto else f"Stand {them} where it goes"
        if done.onto:
            what += f" along {last.way}, onto {_named(done.onto)}"
            joined = _joined(found, parts, done.onto) if found else ""
            if joined:
                what += f", and fix it: {joined}"
        lines.append(f"{first}{what}.")
        for read in done.reads:
            lines.append(f"   - {_read_said(read)}")
            if read.snaps:
                lines += [f"     - the arm that gives way, {_bend_said(one)}" for one in read.bends]
    return lines


def said(order: Order) -> list[str]:
    """The order, or why there's none, as `done`'s reply, a send-back and the stop say it."""
    if order.unread:
        return [
            f"- DOESN'T PASS: the assembly's `steps` can't be read, so no order was. "
            f"{order.unread}."
        ]
    lines: list[str] = []
    if order.works:
        if order.same_as_proposed:
            lines.append(
                f"The steps, from {order.proposed_from}, each go on against what's in place, in "
                f"{order.readings} `fit-on` reading(s):"
            )
        else:
            lines.append(
                f"The steps from {order.proposed_from} don't all go on, so they were put in "
                "another order, or a sub-assembly split into its parts: in this one every step "
                f"goes on, in {order.readings} `fit-on` reading(s)."
            )
            lines += _blocked_lines(order)
            lines.append("The order that works:")
        return lines + step_lines(order)
    blocked = order.blocked
    if blocked is not None and not blocked.command:
        lines.append(
            f"- DOESN'T PASS: can't tell the order, as a step has no way on. {blocked.why}."
        )
        return lines
    if order.spent:
        lines.append(
            f"- can't tell: no order was found in {order.most} `fit-on` readings, the most this "
            f"`done` reads for {len(order.found.files) if order.found else 0} parts. A step that "
            "doesn't go on is never taken."
        )
    elif order.status == UNSURE:
        lines.append("- can't tell: the bench had no answer at the step that stops the order.")
    else:
        lines.append(
            "- DOESN'T PASS: no order works. The proposal, mended where it's blocked, and then "
            f"every order of its steps, each sub-assembly split too, was tried, in "
            f"{order.readings} `fit-on` reading(s), and in each a step reads BLOCKED and doesn't "
            "bend past. A step like that is never taken."
        )
    return lines + _blocked_lines(order)


def _blocked_lines(order: Order) -> list[str]:
    read = order.blocked
    if read is None:
        return []
    onto = f", onto {_named(read.onto)}" if read.onto else ""
    lines = [
        f"- The first step of the proposal that doesn't go on: {_named(read.parts)}{onto}. "
        f"{_read_said(read)}."
    ]
    for place in read.places:
        lines.append(f"   - in the way: {_place_said(place)}")
    for one in read.bends:
        lines.append(f"   - what would have to give way, {_bend_said(one)}.")
    return lines


SENT_BACK_SAID = (
    "The order isn't one a person can build, so the round isn't met. Change the assembly file's "
    "`steps`, each a part or a sub-assembly put together first, with the `way` it moves going on, "
    "or the placement, and send `done` again. If the given parts can't go together in any order, "
    "that's a person's to know: `ask`, and the question shows this reading at its top."
)


def at_stop(order: Order) -> list[str]:
    """The steps under their heading for a person, each with its picture."""
    lines = [
        f"## {HEADING}",
        "",
        "Each step is one part, or a sub-assembly put together first, moving along its way on "
        "into place. Its way on is read by `fit-on` against only the parts in place by then, "
        "from where it's clear of them all to where it sits. A step goes on where it reads "
        "CLEAR, or where it reads BLOCKED and at every place it passes an arm gives way that "
        "`bend` reads OK, a snap, as the end checks pass one; never otherwise. The steps and "
        "every reading are kept in `steps.json`, beside the assembly file.",
        "",
        *said(order),
    ]
    pictures = order.pictures
    if pictures:
        lines += ["", "The pictures, a step each, the part going on in orange:"]
        lines += [
            f"- {'the step that blocks' if n == 0 else f'step {n}'}: {path}"
            for n, path in sorted(pictures.items())
        ]
    return [*lines, ""]


def draw(box: Box, where: Path, order: Order, out: Path) -> dict[int, str]:
    """A picture of each step: the parts in place after it, the part going on in orange. Where
    no order works, the step that blocks, number 0. Kept under `out` by number."""
    found = order.found
    if found is None:
        return {}
    shown: list[tuple[int, list[str], list[str]]] = [
        (done.n, list(done.step.parts), done.onto) for done in order.steps
    ]
    if not order.works and order.blocked is not None and order.blocked.command:
        shown = [(0, order.blocked.parts, order.blocked.onto)]
    pictures: dict[int, str] = {}
    for n, moving, onto in shown:
        parts = [p for p in found.files if p in moving or p in onto]
        files = list(dict.fromkeys(found.files[p] for p in parts))
        looks = []
        for part in parts:
            colour = MOVING if part in moving else IN_PLACE
            label = f"step {n} {part}" if part in moving else part
            looks.append("--look=" + colours_module.argument(found.files[part], colour, label[:18]))
        argv = [
            "render",
            *files,
            "--part",
            *parts,
            "--placed",
            order.assembly,
            *dict.fromkeys(looks),
            "--views",
            *VIEWS,
            "--size",
            SIZE,
            "--renders-out",
            f"steps-render/{n}",
        ]
        ran = box.bench(argv, where=where)
        record = recorded(ran.output, where) or {}
        made = [str(f) for f in record.get("files") or [] if str(f).endswith(".png")]
        if not made or paths.inside(where, made[0]) is None:
            continue
        out.mkdir(parents=True, exist_ok=True)
        target = out / f"step-{n}.png"
        shutil.copyfile(where / made[0], target)
        pictures[n] = str(target)
    return pictures


def keep(order: Order, where: Path, folder: Path) -> Path:
    """`steps.json` in `folder`, beside a copy of the assembly file as it was read."""
    folder.mkdir(parents=True, exist_ok=True)
    source = paths.inside(where, order.assembly)
    if source is not None and source.is_file():
        shutil.copyfile(source, folder / posixpath.basename(order.assembly))
    target = folder / "steps.json"
    target.write_text(json.dumps(order.plain(), indent=1), encoding="utf-8")
    return target
