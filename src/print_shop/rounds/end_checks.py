"""The checks a run gets when it says it's done: each held part's way on, and what bends on the
way (mqucifer/print-shop#150).

mqucifer/print-shop#142 gave the bench `fit-on` and `bend`, and nothing made a run use them. A
design run's lid was approved that could never be fitted, because nothing read its way on. The
Sponsor, 2026-11-15: "we can force the run of these after things are delivered, add that to the
learn ledger and send it back with the learnings. That's what I expected."

So when every need has passed and every standing check too, before the stop for approval is
asked, the harness runs these on what the clean run left. It calls the bench's commands and acts
on what they say: nothing here measures.

**The way on, for every held part.** `holds.py` names each held part. Its slide, `clearance ...
--slide <way out>`, names the file that moves, the files it's slid against and its way out: the
slide a settled need runs, or else the latest one the model ran, or else, for a bought part whose
fact gives its way in, that part against the model's own files. `fit-on` reads that file onto
those, `--from clear`.

**A stained-glass pane's way in, at the pause** (mqucifer/print-shop#424). The frame's lip is
printed over a pane after it's dropped in, so the finished frame traps it, as its hold reads, and
read against that frame its way on is always blocked. A pane `glass` declares is read dropped onto
its frame as printed up to the pause, from the harness's own `pause` at `glass`'s figures, never a
need's (`own_pauses`, `at_pause`), and a flush pane as its file where it sits, not its laid file.
One that can't go in even then still fails.

**The bend, for every place `fit-on` reads `BLOCKED`.** What's in the way has to move. The arm is
looked for on each printed part of the two, by `bench/arm.py` in the second image, from the
place and that part's shape: its box, its root plane and the way it's pushed. `bend` then reads
it, pushed the place's depth, its layers stacked along the axis `on_bed` gives the file.

**What each place comes to:**
- `TAKES`: an arm was found, and `bend` reads `OK`. The place passes.
- `OVER`: a printed arm was found, and `bend` reads `FAIL`. It fails, whether what pushes
  past it is printed or given: a rigid bought part forced past a printed clip that's over its
  limit is the run's design to fix. A design run's fan couldn't be fitted in its slide-in
  pocket for exactly this.
- `STANDS`: between two printed parts, no arm was found, or `bend` had no answer for it. The
  place stands as `BLOCKED`, and fails, saying why no arm was read.
- `SEATED`: the parts overlap where the part sits, which no bend clears. Between two printed
  parts it fails.
- `PERSON`: one of the two is a given, bought part, and no printed arm was read there: none
  was found, or `bend` had no answer for it. Then what has to give way is the given part itself,
  as a flexible strip pushed past a catch does. A given part isn't PETG, so it isn't bent as
  PETG: the reading says how far it has to give, and a person judges it. It doesn't fail.

**A way that couldn't be read** (`fit-on` with no answer, no way out named, a file that isn't a
STEP) is "can't tell", neither a pass nor a fail, as `thin` is, and is shown at the stop.

**When any fails,** `run.py` writes the lesson, sends the run back with `note`, and starts the
conversation again from the record. A person who is asked about a failing pair of files at an
`ask`, and picks anything but `none`, has accepted it: it's shown at the stop as theirs.
"""

from __future__ import annotations

import json
import shlex
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import numpy as np

from print_shop.bench import arm as arm_module
from print_shop.bench import placed as placed_module
from print_shop.rounds import holds, judge, placing
from print_shop.rounds import standing as glass_checks
from print_shop.rounds.box import Box
from print_shop.rounds.needs import UNSURE, Need

#: The standing checks' names, in the ledger's `standing`.
WAY_ON = "way-on"
BEND = "bend"
HEADING = "Each held part's way on, and what bends on the way, by `fit-on` and `bend`"
#: What a place comes to.
TAKES, OVER, STANDS, SEATED, PERSON = "takes", "over", "stands", "seated", "person"
FAILS = (OVER, STANDS, SEATED)
#: The places of one way that are bent, deepest first: each is a solve. The rest stand.
MOST = 12
#: A direction is along an axis within this.
ALONG = 1e-3
AXES = ("x", "y", "z")
STEP = (".step", ".stp")
WHY_CHARS = 600
#: A pocket's ceiling under the pause's top by more than this, in mm, is where the frame is
#: printed up to when the panes go in: `pause` gives its heights to a ten-thousandth.
PAUSE_LEVEL = 1e-3
#: Who the send-back and the lesson are by: never taken for the Sponsor's.
BY = "harness"


@dataclass(frozen=True)
class Way:
    """One held part's way on: the file that moves, what it goes onto, its way out, and where
    those came from."""

    part: str
    moving: str
    onto: tuple[str, ...]
    along: str
    source: str
    #: The part of the assembly it's read as, where the assembly names the moving file in
    #: several parts: one way for each (mqucifer/print-shop#343).
    moving_as: str = ""
    #: A stained-glass pane's way in, read at the pause (mqucifer/print-shop#424): its frame,
    #: the height it's printed up to when the pane is dropped in, and how that was found.
    paused: tuple[str, float, str] | None = None

    @property
    def command(self) -> str:
        onto = " ".join(shlex.quote(f) for f in self.onto)
        found = f"fit-on {shlex.quote(self.moving)} --onto {onto} --along {self.along} --from clear"
        if self.paused:
            frame, height, _ = self.paused
            found += f" --printed-to {shlex.quote(f'{frame}={height:g}')}"
        return f"{found} --as {shlex.quote(self.moving_as)}" if self.moving_as else found

    @property
    def at_pause(self) -> str:
        """The way in at the pause in words, or nothing where it's read onto finished files."""
        if not self.paused:
            return ""
        frame, height, how = self.paused
        return (
            f"read at the pause, as the pane is dropped in: `{frame}` as it's printed up to "
            f"z={height:g} in its file, {how}"
        )

    @property
    def moved(self) -> str:
        """The moving file as it's read: as its part, where it's one of several."""
        return f"{self.moving} as {self.moving_as}" if self.moving_as else self.moving


@dataclass
class Place:
    """One place `fit-on` read, and what it came to."""

    n: int
    file: str
    box: list[list[float]]
    depth_mm: float
    across: str
    out_mm: float
    seated: bool
    status: str = STANDS
    #: The given file of the two, if one is.
    given: str = ""
    #: The file the arm is on, and the arm as `bench/arm.py` found it.
    arm_file: str = ""
    arm: dict[str, Any] = field(default_factory=dict)
    #: Why no arm was read, for each file it was looked for on.
    no_arm: list[str] = field(default_factory=list)
    command: str = ""
    verdict: str = ""
    why: str = ""
    numbers: dict[str, Any] = field(default_factory=dict)
    #: The copy of `file` it's on, as `fit-on` read it: `FILE as PART` where an assembly names
    #: the file in several parts (mqucifer/print-shop#343), else the file.
    read_as: str = ""

    @property
    def where(self) -> str:
        low, high = self.box
        return " to ".join(
            "(" + ", ".join(f"{c:.4g}" for c in corner) + ")" for corner in (low, high)
        )


@dataclass
class Checked:
    """One way, as read."""

    way: Way
    verdict: str
    why: str
    unsure: bool
    places: list[Place] = field(default_factory=list)
    numbers: dict[str, Any] = field(default_factory=dict)
    #: `fit-on` read none of the moving file's copies: the assembly names it in several parts
    #: and the reading says which to move. That's never a way it can't tell, as copies would go
    #: unread: it fails (mqucifer/print-shop#343).
    refused: bool = False
    #: The solids `fit-on` moved, where the moving file is a given reference of several: a
    #: piece of an orchestrated object slid as one body (mqucifer/print-shop#434). 0 otherwise.
    pieces: int = 0

    @property
    def one_body(self) -> str:
        """Where a given file of several pieces was slid as one body: that the order its
        pieces go on in is the assembly run's to read, and isn't read here."""
        if not self.pieces:
            return ""
        return (
            f"`{self.way.moving}` is {self.pieces} pieces in one file, and `fit-on` slid them as "
            "one body. Whether that's how it goes on depends on the order its pieces go together "
            "in, each against what's in place by then, which this run doesn't read. An assembly "
            "run reads that order where its assembly file names each piece as a part of its own, "
            "its own file (mqucifer/print-shop#434); one file of several pieces is moved as one "
            "body there too. A place on a printed arm of this run's own that bends over its "
            "limit still doesn't pass"
        )

    def failing(self, accepted: Sequence[str] = ()) -> list[Place]:
        """The places that fail, less those a person accepted for their pair of files."""
        return [
            p for p in self.places if p.status in FAILS and key(self.way, p) not in set(accepted)
        ]

    def fails(self, accepted: Sequence[str] = ()) -> bool:
        """Whether the way doesn't pass: a place that fails, or copies left unread."""
        return self.refused or bool(self.failing(accepted))

    def plain(self) -> dict[str, Any]:
        return {
            "part": self.way.part,
            "command": self.way.command,
            "source": self.way.source,
            "at_pause": self.way.at_pause,
            "verdict": self.verdict,
            "why": self.why,
            "unsure": self.unsure,
            "refused": self.refused,
            "pieces": self.pieces,
            "places": [
                {k: v for k, v in place.__dict__.items() if k != "numbers"}
                | {"would_pass": place.numbers.get("would_pass")}
                for place in self.places
            ],
        }


def key(way: Way, place: Place) -> str:
    """The pair of files a failing place is between: what a person accepts at an ask. Where
    either is one of several parts made from one file, the part is named too
    (mqucifer/print-shop#343)."""
    return f"{way.moved} onto {place.read_as or place.file}"


def _step(name: str) -> bool:
    return name.lower().endswith(STEP)


def ways(
    held: list[holds.Held],
    wanted: list[Need],
    bench_calls: list[dict[str, Any]],
    present: Sequence[str],
    part: Sequence[str],
) -> tuple[list[Way], list[str]]:
    """Each held part's way on, and each held part with none read, with why. `wanted` are the
    needs as `done` ran them, `bench_calls` the ledger's rows oldest first, `present` what the
    clean run left, and `part` the files to be printed."""
    found: list[Way] = []
    unread: list[str] = []
    here = set(present)
    for one in held:
        slid: tuple[list[str], str, str] | None = None
        for need in wanted:
            if need.by != "bench" or not need.command:
                continue
            read = holds.slide_of(one, need.argv())
            if read is not None:
                slid = (*read, f"the need `{need.id}`'s slide")
                break
        if slid is None:
            for row in reversed(bench_calls):
                try:
                    argv = json.loads(row["argv"]) if isinstance(row["argv"], str) else row["argv"]
                except ValueError:
                    continue
                read = holds.slide_of(one, [str(w) for w in argv])
                if read is not None and all(f in here for f in read[0]):
                    slid = (*read, f"call {row['at_call']}'s slide")
                    break
        if slid is None and not one.printed and one.way_out:
            mine = [f for f in part if _step(f) and not f.startswith(holds.REFERENCES)]
            if mine:
                slid = ([*mine, one.part], one.way_out, "its fact's way in")
        named = f"`{one.part}`" if not one.printed else one.part
        if slid is None:
            unread.append(
                f"- {named}: its way on wasn't read. No slide of it, `clearance ... --slide "
                "<its way out>`, is a need's check or was run, and no fact gives its way in, so "
                "nothing names the file that moves or its way out"
            )
            continue
        files, along, source = slid
        missing = [f for f in files if f not in here]
        not_step = [f for f in files if not _step(f)]
        if missing or not_step or len(files) < 2 or not along:
            why = (
                f"a clean run didn't leave {', '.join(f'`{f}`' for f in missing)}"
                if missing
                else f"`fit-on` reads STEP files, and {', '.join(f'`{f}`' for f in not_step)} "
                "isn't one"
                if not_step
                else "its slide names no way out, or one file alone"
            )
            unread.append(f"- {named}: its way on wasn't read, from {source}: {why}")
            continue
        way = Way(one.part, files[-1], tuple(files[:-1]), along, source)
        if not any((w.moving, w.onto, w.along) == (way.moving, way.onto, way.along) for w in found):
            found.append(way)
    return found, unread


def own_pause(one: glass_checks.Glass) -> str:
    """The harness's own `pause` on a frame, at `glass`'s figures and the bench's layers."""
    return one.commands()[glass_checks.INSERT]


def pause_height(
    one: glass_checks.Glass, read: Sequence[judge.Standing]
) -> tuple[float | None, str]:
    """The height a frame is printed up to when its panes are dropped in, from the harness's own
    `pause` reading of it, and how that was found; or None, and why there's none, or nothing
    where nothing closes over its pockets and a pane goes in once it's printed. A need's reading
    at figures of its own never sets it: a pause put low would let a pane through anything."""
    frame, command = one.frame, own_pause(one)
    paused = [
        r
        for r in read
        if r.check == glass_checks.INSERT and r.file == frame and r.command == command
    ]
    if not paused:
        return None, f"the harness's own `{command}` wasn't read"
    rows = [r for r in paused[0].numbers.get("openings") or [] if isinstance(r, dict)]
    closing = [r for r in rows if isinstance(r.get("pause_top_z"), int | float)]
    if not closing:
        if rows and paused[0].passed and all(r.get("pause_after_layer") is None for r in rows):
            return None, ""
        return None, f"`{paused[0].command}` gave no height to pause at: {paused[0].why}"
    top = min(float(r["pause_top_z"]) for r in closing)
    after = min(int(r["pause_after_layer"]) for r in closing)
    pause = f"the pause `{paused[0].command}` reads, after layer {after}"
    ceilings = [
        float(r["pocket_ceiling_z"])
        for r in closing
        if isinstance(r.get("pocket_ceiling_z"), int | float)
    ]
    # The last layer before the pause takes its outline from its mid-height: where a pocket's
    # ceiling is under the pause's top, none of the lip over it is printed yet.
    if ceilings and min(ceilings) < top - PAUSE_LEVEL:
        return min(ceilings), (
            f"its pockets' ceiling, under {pause} at z={top:g}: the last layer before the pause "
            "takes its outline from below the ceiling, so none of the lip is printed yet"
        )
    return top, f"at {pause}"


def frame_of(way: Way, glass: Sequence[glass_checks.Glass]) -> glass_checks.Glass | None:
    """The frame a way's moving file is a pane of, where it goes onto that frame."""
    return next(
        (
            g
            for g in glass
            if g.frame in way.onto
            and (way.moving in g.panes or way.moving in g.prints_from().values())
        ),
        None,
    )


def own_pauses(
    found: list[Way], glass: Sequence[glass_checks.Glass], read: Sequence[judge.Standing]
) -> tuple[list[judge.Standing], list[glass_checks.Glass]]:
    """The harness's own `pause` readings among `read`, and each frame a pane goes onto that has
    none, to be read: a need's reading at figures of its own is never taken for the cut."""
    own = [
        r
        for r in read
        if r.check == glass_checks.INSERT
        and any(r.file == g.frame and r.command == own_pause(g) for g in glass)
    ]
    wanted = {one.frame: one for w in found if (one := frame_of(w, glass)) is not None}
    return own, [g for f, g in wanted.items() if not any(r.file == f for r in own)]


def at_pause(
    found: list[Way], glass: Sequence[glass_checks.Glass], read: Sequence[judge.Standing]
) -> tuple[list[Way], list[str]]:
    """Each way, with a stained-glass pane's read as it really goes in (mqucifer/print-shop#424):
    dropped along its way onto its frame as printed up to the pause, its flush pane as the file
    where it sits, the body with the face that goes down through the opening, not its laid file,
    which is only how it prints. The finished frame traps the pane, as its hold reads, so read
    against it the way in is always blocked. And each pane whose pause gave no height, unread."""
    kept: list[Way] = []
    unread: list[str] = []
    for way in found:
        one = frame_of(way, glass)
        if one is None:
            kept.append(way)
            continue
        seated = {laid: sits for sits, laid in one.laid}.get(way.moving, way.moving)
        height, how = pause_height(one, read)
        if height is None and how:
            unread.append(
                f"- {way.part}: its way in at the pause wasn't read, from {way.source}: {how}"
            )
            continue
        paused = (one.frame, height, how) if height is not None else None
        moved = replace(way, moving=seated, paused=paused)
        if moved not in kept:
            kept.append(moved)
    return kept, unread


def _axis(vector: Any) -> str:
    """The axis a direction is along, or nothing where it's along none."""
    try:
        values = [abs(float(c)) for c in vector]
    except (TypeError, ValueError):
        return ""
    for axis, value in zip(AXES, values, strict=False):
        if abs(value - 1) < ALONG:
            return axis
    return ""


def _corners(box: list[list[float]]) -> str:
    return ",".join(f"{c:.6g}" for corner in box for c in corner)


def _find_arm(box: Box, file: str, place: list[list[float]], across: str, where: Path) -> Any:
    """`bench/arm.py`'s answer for a place on a file, or why it gave none."""
    ran = box.helper("arm", [file, "--place", _corners(place), "--across", across], where=where)
    for line in reversed(ran.output.splitlines()):
        if line.startswith(arm_module.MARK):
            try:
                found: dict[str, Any] = json.loads(line[len(arm_module.MARK) :])
            except ValueError:
                break
            return found
    return {"found": False, "why": f"the arm couldn't be looked for: {ran.output.strip()[-300:]}"}


def bend_command(file: str, arm: dict[str, Any], push: float, layers: str) -> str:
    """The `bend` that reads an arm as `bench/arm.py` found it, as anyone could run it."""
    low, high = arm["arm"]
    box = ",".join(f"{c:g}" for c in [*low, *high])
    axis, at = arm["root"]
    return (
        f"bend {shlex.quote(file)} --arm {box} --root {axis}={at:g} --push {push:.4g} "
        f"--toward {arm['toward']} --layers {layers}"
    )


def _read(box: Box, name: str, command: str, verdicts: list[str], where: Path, kept: Path) -> Any:
    need = Need(name, "the harness's check at the end", "derived", "bench", command=command)
    need.verdicts = verdicts
    return judge.read_need(box, need, where, kept)


def own_frame(
    corners: list[list[float]], across: str, placed: dict[str, Any]
) -> tuple[list[list[float]], str]:
    """A place's box and the axis it's pushed across, from where `fit-on` placed a file back
    into its own file's frame, where `arm` and `bend` read it (mqucifer/print-shop#201): the
    box round the box's corners turned back, and the axis turned back, or nothing where that's
    along no axis of the file's."""
    one = placed_module.Placed(
        "",
        str(placed.get("part", "")),
        tuple((str(a), float(d)) for a, d in placed.get("turn") or []),
        tuple(float(c) for c in placed.get("at") or (0, 0, 0)),  # type: ignore[arg-type]
        str(placed.get("assembly", "")),
    )
    back = np.linalg.inv(one.matrix())
    low, high = np.asarray(corners[0], dtype=float), np.asarray(corners[1], dtype=float)
    every = np.array([[(low, high)[k >> i & 1][i] for i in range(3)] for k in range(8)])
    moved = every @ back[:3, :3].T + back[:3, 3]
    box = [[float(v) for v in moved.min(axis=0)], [float(v) for v in moved.max(axis=0)]]
    if across not in AXES:
        return box, ""
    unit = back[:3, :3] @ np.eye(3)[AXES.index(across)]
    return box, _axis(unit)


def _place(
    box: Box,
    way: Way,
    place: Place,
    on_bed: dict[str, str],
    where: Path,
    kept: Path,
    name: str,
    placed: dict[str, Any] | None = None,
    moving_as: str = "",
) -> None:
    """What one place comes to: the arm looked for on each printed file of the two, and bent.
    `placed` is each file `fit-on` read placed, as its record says: the place is turned back
    into that file's own frame, where `arm` and `bend` read the file."""
    given = [f for f in (place.file, way.moving) if f.startswith(holds.REFERENCES)]
    place.given = given[0] if given else ""
    if place.seated:
        place.status = PERSON if place.given else SEATED
        return
    fallback = PERSON if place.given else STANDS
    place.status = fallback
    if not place.across:
        place.no_arm.append(
            "its depth isn't across x, y or z, and `bend` takes a push along one of them"
        )
        return
    # Each placement is by the name it's read by (mqucifer/print-shop#343): the moving part's is
    # `fit-on`'s `moving`.
    sides = [
        Side(place.file, place.read_as or place.file),
        Side(way.moving, moving_as or way.moving, moves=True),
    ]
    found = arm_bent(
        box,
        sides,
        place,
        way.along,
        placed or {},
        lambda file: [(on_bed.get(file) or "-z")[1]],
        where,
        kept,
        name,
        bend_given=False,
    )
    place.no_arm += found.no_arm
    if not found.command:
        return
    place.arm_file, place.arm, place.command = found.file, found.arm, found.command
    place.verdict, place.why, place.numbers = found.verdict, found.why, found.numbers
    if found.verdict == "OK":
        place.status = TAKES
    elif found.verdict == "FAIL":
        # Whatever pushes past it, printed or given: the printed arm is over its limit.
        place.status = OVER
    else:
        place.status = fallback


@dataclass(frozen=True)
class Side:
    """A file of the two at a place: the file, the name `fit-on` read it by, and whether it's
    the part that moves."""

    file: str
    copy: str
    moves: bool = False


@dataclass
class Bent:
    """The arm at a place, and `bend`'s reading of it: the worst, where it's read at several
    layers. No command where no arm was found, with why on each file."""

    file: str = ""
    arm: dict[str, Any] = field(default_factory=dict)
    command: str = ""
    verdict: str = ""
    why: str = ""
    numbers: dict[str, Any] = field(default_factory=dict)
    layers: str = ""
    #: Each layers axis read and its verdict, where it's read at more than one.
    every: list[dict[str, str]] = field(default_factory=list)
    no_arm: list[str] = field(default_factory=list)


def _worse(verdict: str) -> int:
    """How bad a `bend` verdict is, worst first: over the limit, then no answer, then `OK`."""
    return 0 if verdict == "FAIL" else 2 if verdict == "OK" else 1


def arm_bent(
    box: Box,
    sides: Sequence[Side],
    place: Place,
    along: str,
    placed: dict[str, Any],
    layers: Callable[[str], Sequence[str]],
    where: Path,
    kept: Path,
    name: str,
    bend_given: bool,
) -> Bent:
    """The arm at a place, looked for on each file of `sides` in turn, and `bend` on the first
    found: the end checks' reading, and an assembly run's steps' (mqucifer/print-shop#434), one
    function with their two differences said.

    - `bend_given`: whether a file under `references/` is looked at. The end checks never bend a
      given file as PETG, a bought part being something else; an assembly run's given parts are
      each a printed part another run approved, and are.
    - `layers`: a file's layers axes to bend it at. The end checks give the one `on_bed` says;
      the steps give the one its print pose records, or every axis where none does, and the
      worst reading is taken, so no axis the model names makes a bend pass.

    `along` is the moving part's way out: in its own file the place is back along it by its
    `out_mm`. `placed` is each file `fit-on` read placed: the place is turned back into the
    file's own frame, where `arm` and `bend` read it."""
    found = Bent()
    for side in sides:
        if side.file.startswith(holds.REFERENCES) and not bend_given:
            continue
        corners = [list(place.box[0]), list(place.box[1])]
        if side.moves:
            # The place is where the part was `out_mm` out: in the part's own file it's back
            # along its way out by that much.
            axis = AXES.index(along[1])
            back = (1 if along[0] == "+" else -1) * place.out_mm
            for corner in corners:
                corner[axis] -= back
        across = place.across
        if side.copy in placed:
            corners, across = own_frame(corners, across, placed[side.copy])
            if not across:
                found.no_arm.append(
                    f"on `{side.file}`: its push isn't along an axis of the file as it's built, "
                    "and `bend` takes a push along one of them"
                )
                continue
        arm = _find_arm(box, side.file, corners, across, where)
        if not arm.get("found"):
            found.no_arm.append(f"on `{side.file}`: {arm.get('why') or 'no arm was found'}")
            continue
        axes = list(dict.fromkeys(layers(side.file)))
        for layer in axes:
            command = bend_command(side.file, arm, place.depth_mm, layer)
            label = name if len(axes) == 1 else f"{name}-{layer}"
            reading = _read(box, label, command, ["OK"], where, kept)
            record = reading.record or {}
            verdict = reading.verdict if not reading.passed else "OK"
            found.every.append({"layers": layer, "command": command, "verdict": verdict})
            if found.command and _worse(verdict) >= _worse(found.verdict):
                continue
            found.file, found.arm, found.command, found.layers = side.file, arm, command, layer
            found.verdict = verdict
            found.why = str(record.get("why") or reading.why)[:WHY_CHARS]
            found.numbers = dict(record.get("numbers") or {})
        if len(axes) < 2:
            found.every = []
        return found
    return found


def copies(box: Box, found: list[Way], where: Path) -> list[Way]:
    """Each way, and where the assembly the box places it by names its moving file in several
    parts, one way for each part, moved `--as` it (mqucifer/print-shop#343): each copy has its
    own way on, and the others stand where they sit."""
    every: list[Way] = []
    placing_of = getattr(box, "placing", None)
    for way in found:
        argv = shlex.split(way.command)
        assembly = placing.assembly_of(placing_of(list(argv), where) if placing_of else argv)
        parts = placing.parts_of(where, assembly, way.moving) if assembly else []
        if len(parts) > 1:
            every += [replace(way, moving_as=part) for part in parts]
        else:
            every.append(way)
    return every


def read(
    box: Box, found: list[Way], on_bed: dict[str, str], where: Path, kept: Path
) -> list[Checked]:
    """Each way read by `fit-on`, and each place it passes by `bend`, in fresh containers over
    `where`, their answers kept under `kept`."""
    checked: list[Checked] = []
    for n, way in enumerate(copies(box, found, where)):
        reading = _read(box, f"way-on-{n}", way.command, ["CLEAR"], where, kept)
        record = reading.record or {}
        numbers = dict(record.get("numbers") or {})
        why = str(record.get("why") or reading.why)[:WHY_CHARS]
        refused = reading.verdict == "NO ANSWER" and placed_module.SEVERAL_MOVING in why
        unsure = not refused and (
            reading.verdict not in ("CLEAR", "BLOCKED") or reading.verdict in UNSURE
        )
        one = Checked(way, reading.verdict, why, unsure, numbers=numbers, refused=refused)
        checked.append(one)
        if reading.verdict != "BLOCKED":
            continue
        solids = numbers.get("moving_solids")
        if way.moving.startswith(holds.REFERENCES) and isinstance(solids, int) and solids > 1:
            one.pieces = solids
        for k, read_place in enumerate(numbers.get("places") or []):
            place = Place(
                k,
                str(read_place["file"]),
                [[float(c) for c in corner] for corner in read_place["box"]],
                float(read_place["depth_mm"]),
                _axis(read_place.get("across")),
                float(read_place["out_mm"]),
                bool(read_place.get("seated")),
                read_as=str(read_place.get("read_as") or ""),
            )
            one.places.append(place)
            if k < MOST:
                _place(
                    box,
                    way,
                    place,
                    on_bed,
                    where,
                    kept,
                    f"bend-{n}-{k}",
                    numbers.get("placed"),
                    str(numbers.get("moving") or ""),
                )
            else:
                given = [f for f in (place.file, way.moving) if f.startswith(holds.REFERENCES)]
                place.given = given[0] if given else ""
                place.status = PERSON if place.given else STANDS
                place.no_arm.append(f"only the {MOST} deepest places of a way are bent")
    return checked


def standing(checked: list[Checked], accepted: Sequence[str] = ()) -> list[judge.Standing]:
    """Each reading as a row of the ledger's `standing`: the way on, and each arm bent."""
    rows: list[judge.Standing] = []
    for one in checked:
        rows.append(
            judge.Standing(
                WAY_ON,
                one.way.moving,
                one.way.command,
                not one.unsure and not one.fails(accepted),
                one.unsure,
                one.verdict,
                one.why,
                {k: v for k, v in one.numbers.items() if k in ("depth_mm", "from_mm", "readings")}
                | {"places": [{"status": p.status, "file": p.file} for p in one.places]},
            )
        )
        for place in one.places:
            if place.command:
                rows.append(
                    judge.Standing(
                        BEND,
                        place.arm_file,
                        place.command,
                        place.status == TAKES,
                        place.status != TAKES and place.verdict != "FAIL",
                        place.verdict,
                        place.why,
                        place.numbers,
                    )
                )
    return rows


def _bent(place: Place) -> str:
    """What `bend` read of a place's arm, in a sentence: its strain against the limit, the room
    behind it, and what would pass."""
    numbers = place.numbers
    said = f"`{place.command}` reads {place.verdict or 'no verdict'}"
    strain, limit = numbers.get("across_layers_pct"), numbers.get("limit_pct")
    if strain is not None and limit is not None:
        said += f": {strain:.2f}% across its layers against the {limit:g}% limit"
        room, moves = numbers.get("room_behind_mm"), numbers.get("back_moves_mm")
        if room is None:
            said += ", with nothing behind it"
        elif moves is not None:
            said += f", its back moving {moves:.3f} mm with {room:.3f} mm of room behind it"
    elif place.why:
        said += f": {place.why}"
    passing = numbers.get("would_pass")
    if passing and place.verdict == "FAIL":
        said += (
            f". What would pass: at this push, an arm at most {passing['thickness_mm']:.3f} mm "
            f"thick at its root, or at least {passing['length_mm']:.3f} mm from its root to the "
            f"pushed edge; at this arm, a push of at most {passing['push_mm']:.3f} mm"
        )
    return said


def _arm_said(place: Place, lead: bool = False) -> str:
    low, high = place.arm["arm"]
    box = " to ".join("(" + ", ".join(f"{c:g}" for c in corner) + ")" for corner in (low, high))
    axis, at = place.arm["root"]
    return (
        f"{'The' if lead else 'the'} arm is `{place.arm_file}`'s, in the box {box}, from its "
        f"root at {axis}={at:g}, pushed {place.depth_mm:.4g} mm {place.arm['toward']}"
    )


def place_said(way: Way, place: Place, accepted: dict[str, dict[str, Any]] | None = None) -> str:
    """One place, with its commands and readings, as a reply, a note and a stop say it."""
    at = (
        f"place {place.n}, at {place.where}, {place.depth_mm:.3f} mm deep"
        + (f" across {place.across}" if place.across else "")
        + (", where the part sits" if place.seated else f", with it {place.out_mm:g} mm out")
    )
    no_arm = "; ".join(place.no_arm)
    yes = (accepted or {}).get(key(way, place))
    if place.status == TAKES:
        return f"  - {at}: passes. {_arm_said(place, lead=True)}. {_bent(place)}."
    if place.status == PERSON:
        printed = (
            f"What's printed there wasn't read as an arm that bends: {_arm_said(place)}; "
            f"{_bent(place)}, which is no answer to rely on. "
            if place.command
            else f"No printed arm that could move was read there ({no_arm}). "
            if no_arm
            else ""
        )
        gives = (
            f"`{place.given}` overlaps what it sits in by {place.depth_mm:.3f} mm there"
            if place.seated
            else f"`{place.given}` has to give way by {place.depth_mm:.3f} mm to pass"
        )
        return (
            f"  - {at}: for a person to judge. {printed}`{place.given}` is a given part, not "
            f"printed PETG, so it isn't bent as PETG: {gives}, and whether it can is a person's "
            "to judge."
        )
    said = f"  - {at}: "
    if place.status == SEATED:
        said += (
            "DOESN'T PASS. The parts overlap where the part sits, which no bend clears: "
            "`clearance` reads it"
        )
    elif place.status == OVER:
        said += f"DOESN'T PASS. {_arm_said(place, lead=True)}. {_bent(place)}"
    else:
        said += "DOESN'T PASS: it stands as BLOCKED. " + (
            f"{_arm_said(place, lead=True)}, and {_bent(place)}, which is no answer to rely on"
            if place.command
            else f"No arm that could move aside was found ({no_arm})"
        )
    if yes:
        said += f". Accepted at ask {yes['ask']} by {yes['by']}: {yes['reason']}"
    return said + "."


def said(
    checked: list[Checked],
    unread: Sequence[str] = (),
    accepted: dict[str, dict[str, Any]] | None = None,
    only_failing: bool = False,
) -> list[str]:
    """Every way and place read, or with `only_failing`, those that don't pass."""
    lines: list[str] = []
    for one in checked:
        failing = one.failing(list(accepted or {}))
        if only_failing and not one.fails(list(accepted or {})):
            continue
        way = one.way
        mark = (
            "can't tell"
            if one.unsure
            else "DOESN'T PASS"
            if failing or one.refused
            else "for the assembly run to read"
            if one.pieces and any(p.status == PERSON for p in one.places)
            else "for a person to judge"
            if any(p.status == PERSON for p in one.places)
            else "accepted by a person"
            if any(p.status in FAILS for p in one.places)
            else "ok"
        )
        named = way.part if way.part == way.moved else f"{way.part} (`{way.moved}`)"
        lines.append(
            f"- {named} onto {', '.join(f'`{f}`' for f in way.onto)}, its way out {way.along} "
            f"from {way.source}" + (f", {way.at_pause}" if way.at_pause else "") + f", {mark}: "
            f"`{way.command}` reads {one.verdict or 'no verdict'}: {one.why}"
        )
        if one.one_body:
            lines.append(f"  {one.one_body}.")
        shown = failing if only_failing else one.places
        lines += [place_said(way, place, accepted) for place in shown]
    if not only_failing:
        lines += list(unread)
    return lines


def note(checked: list[Checked], accepted: Sequence[str], lessons: Sequence[int]) -> str:
    """The harness's send-back: what didn't pass, with each command and reading, and what
    comes next."""
    yes: dict[str, dict[str, Any]] = {k: {} for k in accepted}
    lines = [
        "The harness's checks at the end sent the part back. This note is the harness's own, not "
        "the Sponsor's or anyone's standing in for them: nobody has seen the part yet.",
        "",
        "Every need passed. Then the harness read each held part's way on with `fit-on`, and "
        "each place it passes with `bend`, on the files your script leaves from a clean start. "
        "These don't pass:",
        "",
        *said(checked, accepted=yes, only_failing=True),
        "",
        "Each command above is the bench's own: run it with `bench` to read the whole answer, "
        "and again after a change. `fit-on`'s depth at a place is how far what's there has to "
        "move for the part to pass, and `bend` reads whether the arm takes that. Change the "
        "part so each place passes, as `bend`'s \"what would pass\" says for an arm over its "
        "limit, then send `done` again: the harness reads them again, and the stop for approval "
        "is asked once they pass.",
        "If a place is meant as it is, ask a person: `ask` with `\"end_checks\": true`, showing "
        "the parts, puts these readings beside your question, and a pick other than none lets "
        "that pair of files by.",
    ]
    if lessons:
        numbers = ", ".join(str(n) for n in lessons)
        lines += [
            "",
            f"It's kept as lesson {numbers} in the ledger, a candidate for a reviewer, with these "
            "readings as its evidence.",
        ]
    return "\n".join(lines)


def lesson(run: str, way: Way, place: Place) -> tuple[str, str]:
    """A failing place as a lesson's text and its fix's shape, naming the commands and
    readings a reviewer can run again."""
    what = {
        OVER: f"the arm it has to push aside takes more than its material does: {_bent(place)}",
        STANDS: "nothing there was read as an arm that could move aside: "
        + (_bent(place) if place.command else "; ".join(place.no_arm)),
        SEATED: "the two overlap where the part sits, which no bend clears",
    }[place.status]
    text = (
        f"On `{run}` every need passed, and `{way.moving}` couldn't be fitted onto "
        f"`{place.file}` as designed: `{way.command}` read BLOCKED at {place.where}, "
        f"{place.depth_mm:.3f} mm deep"
        + (f" across {place.across}" if place.across else "")
        + f", and {what}. Before `done`, read each held part's way on with `fit-on` along its "
        "way out, and each arm it passes with `bend` at `fit-on`'s depth, and size the arm by "
        "`bend`'s \"what would pass\": a hold read `HELD` once the part is seated says nothing "
        "of whether it can get there."
    )
    shape = (
        "the harness's end checks read the way on and the bend after every need passed, and "
        "sent the part back"
    )
    return text, shape


def evidence(way: Way, checked: Checked, place: Place) -> list[dict[str, str]]:
    """The commands and readings a lesson's evidence keeps, for the reviewer."""
    found = [{"command": way.command, "verdict": checked.verdict, "why": checked.why}]
    if place.command:
        found.append({"command": place.command, "verdict": place.verdict, "why": place.why})
    return found


def at_stop(
    checked: list[Checked],
    unread: Sequence[str],
    accepted: dict[str, dict[str, Any]] | None = None,
) -> list[str]:
    """The readings under their heading, for a person at a stop."""
    if not checked and not unread:
        return []
    return [
        f"## {HEADING}",
        "",
        "The harness ran these itself once every need had passed, on the files a clean run "
        "left. `fit-on` reads what a held part passes through on its way on and how deep, and "
        "`bend` the strain that puts on the arm that has to move, against what printed PETG "
        "takes across its layers. Neither reads friction, how a snap feels, or how well it "
        "holds.",
        "",
        *said(checked, unread, accepted),
        "",
    ]
