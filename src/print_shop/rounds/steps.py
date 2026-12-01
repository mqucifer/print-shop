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
step's own `way`, or the way of the sub-assembly it was split from. With neither, it isn't read:
nothing gives it, and it's never taken as clear.

**Each step is read against only the parts in place at that step**, by `fit-on <first part's file>
--as <it> --with <the rest> --onto <the files in place> --part <the parts in place> --placed
<assembly> --along <its way out> --from clear`. The first step goes onto nothing, and isn't read; a
sub-assembly's own parts are read going together first, each onto those before it. **A step that
doesn't read `CLEAR` is never in an order.** The proposal is read first. Where a step of it
doesn't read `CLEAR`, each step in turn is tried next, as it is or, a sub-assembly, split into its
parts where it stands, its own order first, until every step reads `CLEAR`: so the proposal's
order is kept as far as anything keeps it, and the first found is the nearest to it. Splitting
before reordering matters: on the planted post, the plate first, then the upper piece on it, then
the lower pushed up from under both also reads clear, and nobody builds it so. Every order is
tried before none is said to work. A part blocked against what's in place is blocked against
more, and one clear against more is clear against less, so a reading is used again for those
(`fit-on` reads every step of the way from past every box, so what it reads against fewer parts
is a part of what it reads against more). At most `MOST_READS` readings: past them, no order was
found, and it's said.

**Where no order works,** it's said: the proposal's first step that doesn't read `CLEAR`, its parts
and what's in place, and where it's blocked, deepest first; and at its deepest place, the arm
`bench/arm.py` finds there bent by `bend`, as the end checks read one, on each part's file of the
two: what would have to give way. A bend that reads `OK` is said, and the step still isn't taken.

**It's said, and it's kept.** `done`'s reply and the stop for approval give the order as numbered
steps in plain words, each with its joints and what read it, and a picture a step, the part going
on in orange among those in place (`draw`). `steps.json`, beside a copy of the assembly file, keeps
it at the stop, and the ledger's `assemblies` row keeps it too. Where none works, it's said at the
stop as a check that doesn't pass, with the picture of the step that blocks: the given parts are
each approved, so what's changed, the steps or a part, is a person's to say.

**Not in it:** a part's `with` files, such as a frame's panes, which go with it and aren't read
here; a way on that isn't one straight line; something thinner along the way than `STEP`, 1 mm,
passing something as thin, which the end checks' 0.25 mm reads; and whether a part is held up by
anything while the next goes on, or which way up the person holds it.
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
#: The most `fit-on` readings one `done` reads looking for an order.
MOST_READS = 40
#: The places of a reading kept and said, deepest first.
PLACES = 3
HEADING = "The order to put it together in, each step read against what's in place by `fit-on`"
FIRST = "first"
#: How each step is drawn: the part going on, and what's in place.
MOVING, IN_PLACE = "orange", "grey"
VIEWS = ("iso",)
#: How far a step's part moves between readings, in mm: `fit-on`'s own 0.25 reads a whole leg's
#: way on in more than its 2000 readings. Something thinner than this along the way, passing
#: something as thin, can be stepped over.
STEP = 1.0
SIZE = "512"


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

    @property
    def clear(self) -> bool:
        return self.verdict == "CLEAR" or (not self.onto and self.verdict == FIRST)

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
    #: What's bent at the blocked step's deepest place, as the end checks read it.
    bent: list[dict[str, Any]] = field(default_factory=list)
    readings: int = 0
    #: Every `fit-on` reading the search took, in order.
    reads: list[Read] = field(default_factory=list)
    spent: bool = False
    unread: str = ""
    #: Each step's picture, kept at the stop, by its number; 0 is the blocked step's.
    pictures: dict[int, str] = field(default_factory=dict)
    #: The assembly file as the steps read it.
    found: Shape | None = None

    @property
    def same_as_proposed(self) -> bool:
        return self.works and self.blocked is None

    def plain(self) -> dict[str, Any]:
        return {
            "assembly": self.assembly,
            "works": self.works,
            "proposed": [{"parts": list(s.parts), "way": s.way} for s in self.proposed],
            "proposed_from": self.proposed_from,
            "steps": [one.plain() for one in self.steps],
            "blocked": self.blocked.plain() if self.blocked else None,
            "bent": self.bent,
            "readings": self.readings,
            "reads": [r.plain() for r in self.reads],
            "spent": self.spent,
            "unread": self.unread,
            "pictures": {str(k): v for k, v in self.pictures.items()},
        }


class Unread(ValueError):
    """The assembly's steps can't be read: why."""


@dataclass(frozen=True)
class Shape:
    """What of the assembly file the steps read: each part's file, its layers, and its joints."""

    assembly: str
    files: dict[str, str]
    layers: dict[str, str]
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
    layers: dict[str, str] = {}
    for entry in data["parts"]:
        if isinstance(entry, dict) and entry.get("name") and entry.get("file"):
            name = str(entry["name"])
            file = str(entry["file"])
            files[name] = posixpath.join(folder, file) if folder else file
            layers[name] = str(entry.get("layers") or "z")
    joints = [j for j in data.get("joints") or [] if isinstance(j, dict)]
    proposed, said = _proposed(data.get("steps"), list(files))
    return Shape(assembly, files, layers, joints, proposed, said)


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

    def __init__(self, box: Box, where: Path, kept: Path, found: Shape) -> None:
        self.box, self.where, self.kept, self.shape = box, where, kept, found
        #: Each reading by its moving parts and way: the parts in place, and what it read.
        self.read: dict[tuple[tuple[str, ...], str], list[tuple[frozenset[str], Read]]] = {}
        self.readings = 0
        self.taken: list[Read] = []
        self.dead: set[tuple[frozenset[str], frozenset[Step]]] = set()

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
        words += ["--along", opposite(way), "--from", "clear", "--step", f"{STEP:g}"]
        return shlex.join(words)

    def known(self, parts: tuple[str, ...], way: str, in_place: frozenset[str]) -> Read | None:
        """A reading that answers this one: the same, or `BLOCKED` against fewer of what's in
        place, or `CLEAR` against more."""
        for onto, one in self.read.get((parts, way), []):
            if onto == in_place:
                return one
            if one.verdict == "BLOCKED" and onto <= in_place:
                return one
            if one.verdict == "CLEAR" and in_place <= onto:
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
                    f"{named}'s way on isn't given: no dovetail joins it to a part in place, and "
                    f"the assembly's `steps` gives it no `way`. Give it as `{example}`, the way it "
                    "moves going on"
                ),
            )
        known = self.known(parts, way, in_place)
        if known is not None:
            return known
        if self.readings >= MOST_READS:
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
        self.read.setdefault((parts, way), []).append((in_place, found))
        self.taken.append(found)
        return found

    def step(self, step: Step, in_place: frozenset[str]) -> list[Read]:
        """A step's readings: a sub-assembly's own parts going together, each onto those before
        it, then the whole onto what's in place. It's taken where every one reads clear; the
        readings stop at the first that doesn't."""
        reads: list[Read] = []
        for k in range(1, len(step.parts)):
            one = self.one((step.parts[k],), frozenset(step.parts[:k]), step.way)
            reads.append(one)
            if not one.clear:
                return reads
        reads.append(self.one(step.parts, in_place, step.way))
        return reads

    # The search

    def order(
        self, in_place: frozenset[str], units: tuple[Step, ...]
    ) -> list[tuple[Step, frozenset[str], list[Read]]] | None:
        """The nearest order of `units` that reads clear at every step, or None: each unit in
        turn goes on next, as it is, or a sub-assembly split into its parts where it stands, so
        the proposal's order is kept as long as anything keeps it."""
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
        """The proposal's first step that doesn't read clear, read as the search read it."""
        in_place: frozenset[str] = frozenset()
        for step in proposed:
            reads = self.step(step, in_place)
            failing = next((r for r in reads if not r.clear), None)
            if failing is not None:
                return failing
            in_place = in_place | set(step.parts)
        return None


class Spent(RuntimeError):
    """More readings than `MOST_READS`."""


def _place(place: dict[str, Any]) -> dict[str, Any]:
    keep = ("file", "read_as", "box", "depth_mm", "across", "out_mm", "seated")
    return {k: place.get(k) for k in keep}


def find(box: Box, where: Path, kept: Path, assembly: str) -> Order:
    """The order the assembly's parts go together in, read in `where`, every reading kept under
    `kept`."""
    order = Order(assembly)
    try:
        found = shape(where, assembly)
    except Unread as exc:
        order.unread = str(exc)
        return order
    order.found = found
    order.proposed, order.proposed_from = found.proposed, found.proposed_from
    steps = Steps(box, where, kept, found)
    try:
        done = steps.order(frozenset(), tuple(found.proposed))
        order.blocked = steps.proposal_blocked(found.proposed)
    except Spent:
        done = None
        order.spent = True
        try:
            order.blocked = steps.proposal_blocked(found.proposed)
        except Spent:
            order.blocked = None
    order.readings, order.reads = steps.readings, steps.taken
    if done is not None:
        order.works = True
        order.steps = [
            Done(n, step, sorted(onto, key=list(found.files).index), reads)
            for n, (step, onto, reads) in enumerate(done, 1)
        ]
    if not order.works and order.blocked is not None and order.blocked.verdict == "BLOCKED":
        order.bent = bent(box, where, kept, found, order.blocked)
    return order


def bent(box: Box, where: Path, kept: Path, found: Shape, read: Read) -> list[dict[str, Any]]:
    """At a blocked step's deepest place, the arm `bench/arm.py` finds there on each part's
    file of the two, bent by `bend` as the end checks read one: what would have to give way. It
    says; it never lets the step by."""
    if not read.places:
        return []
    place = read.places[0]
    if place.get("seated"):
        return [{"why": "the parts overlap where they sit, which no bend clears"}]
    across = end_checks._axis(place.get("across"))
    placed = read.numbers.get("placed") or {}
    moving_name = str(read.numbers.get("moving") or "")
    sides = [(str(place.get("file")), str(place.get("read_as") or place.get("file")), False)]
    if len(read.parts) == 1:
        sides.append((found.files[read.parts[0]], moving_name, True))
    out: list[dict[str, Any]] = []
    for k, (file, copy, moves) in enumerate(sides):
        corners = [list(map(float, place["box"][0])), list(map(float, place["box"][1]))]
        if moves:
            axis = "xyz".index(read.way[1])
            back = (1 if opposite(read.way)[0] == "+" else -1) * float(place.get("out_mm") or 0)
            for corner in corners:
                corner[axis] -= back
        if not across:
            out.append({"file": file, "why": "its depth isn't across x, y or z"})
            continue
        turned_across = across
        if copy in placed:
            corners, turned_across = end_checks.own_frame(corners, across, placed[copy])
        if not turned_across:
            out.append({"file": file, "why": "its push isn't along an axis of the file as built"})
            continue
        arm = end_checks._find_arm(box, file, corners, turned_across, where)
        if not arm.get("found"):
            out.append({"file": file, "why": str(arm.get("why") or "no arm was found")})
            continue
        part = next((p for p, f in found.files.items() if f == file), "")
        layers = found.layers.get(part, "z")
        command = end_checks.bend_command(file, arm, float(place["depth_mm"]), layers)
        reading = end_checks._read(box, f"step-bend-{k}", command, ["OK"], where, kept)
        record = reading.record or {}
        out.append(
            {
                "file": file,
                "command": command,
                "verdict": reading.verdict,
                "why": str(record.get("why") or reading.why)[: end_checks.WHY_CHARS],
            }
        )
    return out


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
        return read.why
    return f"`{read.command}` reads {read.verdict or 'no verdict'}: {read.why}"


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
    return lines


def said(order: Order) -> list[str]:
    """The order, or why there's none, as `done`'s reply and the stop say it."""
    if order.unread:
        return [f"- can't tell: the order wasn't read. {order.unread}."]
    lines: list[str] = []
    if order.works:
        if order.same_as_proposed:
            lines.append(
                f"The steps, from {order.proposed_from}, read CLEAR at every step against what's "
                f"in place, in {order.readings} `fit-on` reading(s):"
            )
        else:
            lines.append(
                f"The steps from {order.proposed_from} don't all read CLEAR, so they were put in "
                f"another order, or a sub-assembly split into its parts: this one reads CLEAR at "
                f"every step, in {order.readings} `fit-on` reading(s)."
            )
            lines += _blocked_lines(order)
            lines.append("The order that works:")
        return lines + step_lines(order)
    lines.append(
        "DOESN'T PASS: no order works. Every order of the steps, and each sub-assembly split into "
        f"its parts, was tried, in {order.readings} `fit-on` reading(s), and in each a step "
        "doesn't read CLEAR. A step that doesn't read CLEAR is never taken."
        if not order.spent
        else f"can't tell: no order was found in {MOST_READS} `fit-on` readings, the most one "
        "`done` reads, and a step that doesn't read CLEAR is never taken."
    )
    lines += _blocked_lines(order)
    for one in order.bent:
        if one.get("command"):
            lines.append(
                f"   - what would have to give way on `{one['file']}`: `{one['command']}` reads "
                f"{one['verdict']}: {one['why']}. It's said, and the step still isn't taken."
            )
        else:
            lines.append(
                "   - no arm that could give way was read"
                + (f" on `{one['file']}`" if one.get("file") else "")
                + f": {one['why']}."
            )
    return lines


def _blocked_lines(order: Order) -> list[str]:
    read = order.blocked
    if read is None:
        return []
    onto = f", onto {_named(read.onto)}" if read.onto else ""
    lines = [
        f"- The first step of the proposal that doesn't: {_named(read.parts)}{onto}. "
        f"{_read_said(read)}."
    ]
    for place in read.places:
        lines.append(f"   - in the way: {_place_said(place)}")
    return lines


def at_stop(order: Order) -> list[str]:
    """The steps under their heading for a person, each with its picture."""
    lines = [
        f"## {HEADING}",
        "",
        "Each step is one part, or a sub-assembly put together first, moving along its way on "
        "into place. Its way on is read by `fit-on` against only the parts in place by then, "
        "from where it's clear of them all to where it sits. A step that doesn't read CLEAR is "
        "never taken. The steps and every reading are kept in `steps.json`, beside the assembly "
        "file.",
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
