"""Interference and clearance between parts, by OCCT and by a mesh, side by side.

OCCT's booleans go wrong on near-touching faces and say nothing: in the trial 11 of 66 cases
in FreeCAD and 25 of 66 in CadQuery, often as zero overlap, with `common` and `cut` agreeing
with each other. So a STEP pair is measured three ways (OCCT common, OCCT cut, Manifold on
the mesh), and a pair where they differ gets no single answer. An STL has no exact surface,
so its second method is a stack of plane sections clipped by Shapely, and points on one
surface measured to the other.

**A gap range** (mqucifer/print-shop#60). `--min-gap` alone let a lid too loose to stay on pass.
`--max-gap G` fails a pair whose least gap is over G, `TOO LOOSE`, so parts meant to mate are held
from both ends. A pair that touches or overlaps has a least gap of 0, which is never too loose: a
lid resting on its seat touches it, which the reply says.

**The gap a verdict reads** (mqucifer/print-shop#65). On a STEP pair it's OCCT's exact distance,
and the mesh's is its second check, within `2 * FINE`; on an STL pair it's the mesh's, which is the
file's own surface. Both limits hold that figure as it is, to `ARITHMETIC`. The mesh can't be the
verdict on a STEP pair: its chords cut into a concave face, such as a pocket's rounded corner, so
it reads a gap drawn on a curve short. On `eval-fit-2` a pane 0.25 mm from its pocket all round,
by OCCT 0.2500, was `TOO CLOSE` under `--min-gap 0.25` on the mesh's figure. Allowing the chords
under `--min-gap` instead would pass a gap truly short by them; the exact distance passes neither.

**A lift** (mqucifer/print-shop#65). A seated lid touches its seat, so the play round its lip is
read with it lifted off: `--lift D` moves the last file named D mm along `--along` (z unless said)
before measuring, and the file itself stays where it is. The need is then on the printed file. On
`eval-lid-1` the play was read on a copy of the lid lifted 2 mm, as the docs said then, and `done`
refused a need on a file that isn't printed (mqucifer/print-shop#64). D must be more than either
limit, or a lift short of the play would read as the gap; a gap that reads the lift itself is said.

**Places** (mqucifer/print-shop#72). A pair's least gap is its tightest face. On `eval-fit-3` a pane
had 0.25 mm of play round its edge and 0.15 mm on its faces, and the edge's play couldn't be read on
the printed part; on `eval-fan-1` a clip arm's side play couldn't be read apart from the seated
plate's contact. `--box NAME=...` reads each pair's least gap between their surfaces inside a box:
the parts' material in it, whose least distance, as a box is convex, is between their surfaces in
it, never a section or a copy. `--facing NAME=DIR` reads it between faces facing DIR and faces
facing back, on a STEP pair. Each place is read by the pair's own two methods, and with a place
named the gap range holds each place, not the pair's least. Every limit is `limits`' rule.

**A part that can't be read** (mqucifer/print-shop#244). A surface that faces inward gives a
negative overlap, which fell through `overlap > band` to a gap of 0: `TOUCHING`, through a solid
the part reached far into. An overlap under nothing by more than its band, whose size the band
is taken from, is `DISAGREE`, naming whose surface it's down to. And each part is checked before
it's compared, by `info`'s rule (`shapes.cant_read`): one with a negative volume, or a surface
that isn't closed, gives no `CLEAR`, `TOUCHING` or `HELD`. Its pair is `NO ANSWER`, with each
method's figure beside that, or `INTERFERE` where every method still finds the overlap. That
ranks under `INTERFERE`, so an overlap found is still the answer.

**A pair read by its bounds** (mqucifer/print-shop#354). Every pair was read by its exact distance,
about a second a pair, so a whole assembly of alike parts placed by `--placed`, thousands of
pairs, overran the bench's limit. Past `SAID_WHOLE` pairs, a pair whose bounds lie farther apart
than any gap the reading judges, its `--min-gap`, its `--max-gap` with places named, its `--lift`
and touching, is read by them alone: `CLEAR`, with its least bound gap, `bound_gap_mm`, and counted
in one line. A bound is never more than the true gap, tried cheapest first: the gap between the
axis-aligned boxes; the gap between the convex hulls along the way from one to the other or along
either's main axes, which holds a turned part better; and Manifold's least gap between the meshes,
the coarse one of a STEP, for curved bodies whose boxes and hulls reach far past them, as curved
slices that each meet one part, or a pin through a hole. Each STEP body is padded by `HULL_PAD`
for the curve between the chords. The meshes are searched only `MESH_SEARCH` past the gap judged,
as the search costs as the triangles within it, so their bound is at most that. `--plan` says how
the pairs would be read and how long, judging nothing, and as it reads, `clearance` says on the
host's progress lines how many pairs it reads exactly and how many it has read, so a reading
stopped at its limit says where it was. Each exact read says how long each step took
(`seconds`); a pair OCCT's distance and the mesh's gap both read apart, with no overlap by the
mesh, isn't given OCCT's booleans, which then read 0; and a reading whose exact pairs project
past its limit takes up the longer one the host offers, and states its own (`pace`). A pair the
bounds can't rule out, or with a part that can't be read, is read exactly, as before, so no
verdict changes, and a
pair read by its bounds is never anything but `CLEAR`. It has no `gap_mm`: a need's figure is the
exact gap, never a bound. It's read exactly with `--exact`, with `--slide` or `--facing`, and where
`--max-gap` holds each pair's least gap, as a pair far apart is then `TOO LOOSE`. With `--box`
places, each place must lie clear of one of the pair's boxes, so it catches neither surface.
"""

from __future__ import annotations

import math
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cadquery as cq
import manifold3d as m3
import numpy as np
import shapely
import trimesh
from OCP.BRep import BRep_Tool
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.Extrema import Extrema_ExtFlag_MIN
from OCP.GProp import GProp_GProps
from OCP.OSD import OSD_ThreadPool
from OCP.TopLoc import TopLoc_Location

from . import pace, progress
from . import placed as placed_module
from .far import HULL_PAD, PAD_TIMES, Bounds, bounds_from, least_apart
from .limits import ARITHMETIC, over, said, under
from .placed import say_placed
from .report import Report
from .shapes import (
    FINE,
    VOLUME_FLOOR,
    VOLUME_SHARE,
    NoAnswer,
    Part,
    _tessellated,
    cant_read,
    distrusted,
    slice_at,
)
from .slide import summary, what_holds

#: Closer than this is touching, in mm.
TOUCHING = 1e-4
#: How many sections the mesh-only second check stacks, and points it samples.
SECTIONS = 96
SAMPLES = 6000
#: The unit step along each axis `--along` names.
AXES = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}
#: Worst first: the pairs' verdict is the worst of them.
ORDER = ["DISAGREE", "INTERFERE", "NO ANSWER", "TOO CLOSE", "TOO LOOSE", "TOUCHING", "CLEAR"]
#: With `--slide`, worst first: the hold, then an overlap of parts that don't move. A pair's own
#: touch or gap is a reading beside it (mqucifer/print-shop#76). A hold by a body joined to nothing
#: else in its file is a hold the file doesn't make as one piece (mqucifer/print-shop#122), so it
#: ranks with `NOT HELD`, over an overlap of parts that don't move: where a loose body also
#: overlaps the one it belongs to, its being a body of its own is what to fix, and joining the two
#: clears the overlap. The slide gives one verdict, so it and `NOT HELD` never meet.
SLIDE_ORDER = ["DISAGREE", "NOT HELD", "HELD BY A SEPARATE BODY", "INTERFERE", "NO ANSWER",
               "HELD", "TOO CLOSE", "TOO LOOSE", "TOUCHING", "CLEAR"]  # fmt: skip
#: A place that catches no surface of one of a pair: it gives no figure, and judges nothing.
NOT_CAUGHT = "NOT CAUGHT"
#: A face is `--facing` a way where its outward normal stays within this of it, in degrees,
#: everywhere it's read: `edges`' figure, so a rounded corner turning through 90° is neither way.
FACING_DEG = 60.0
#: Over a curved face, its normal is read on a grid of so many points each way.
FACING_GRID = 5
#: The directions `--facing` takes, as `edges` takes them.
DIRECTIONS = {
    "+x": (1.0, 0.0, 0.0),
    "-x": (-1.0, 0.0, 0.0),
    "+y": (0.0, 1.0, 0.0),
    "-y": (0.0, -1.0, 0.0),
    "+z": (0.0, 0.0, 1.0),
    "-z": (0.0, 0.0, -1.0),
}


#: What a pair read by its bounds says it was read by.
BY_BOUNDS = "bounds"


@dataclass
class Trust:
    """What of the parts given can't be read, by each part's `id` (mqucifer/print-shop#244)."""

    unread: dict[int, str] = field(default_factory=dict)

    def why(self, *parts: Part) -> list[str]:
        return list(dict.fromkeys(self.unread[id(p)] for p in parts if id(p) in self.unread))


def trust_of(split: list[tuple[Part, list[Part]]]) -> Trust:
    """Each part checked before it's compared. A STEP is read solid by solid; an STL as the file
    is, as `info` reads it, and body by body."""
    found = Trust()
    for part, pieces in split:
        of_file = None if part.is_brep else cant_read(part)
        said = []
        for piece in pieces:
            why = of_file or cant_read(piece)
            if why:
                found.unread[id(piece)] = why
                said.append(why)
        if said:
            found.unread[id(part)] = "; ".join(dict.fromkeys(said))
    return found


def _apart(a: Part, b: Part, margin: float = 1e-3) -> bool:
    low_a, high_a = a.bounds()
    low_b, high_b = b.bounds()
    return bool(np.any(high_a + margin < low_b) or np.any(high_b + margin < low_a))


def bounds_of(part: Part) -> Bounds:
    """A body's bounds: OCCT's box, or an STL's own, and its fine mesh's convex hull, each padded
    on a STEP for the curve between the chords (`pad_of`)."""
    low, high = part.bounds()
    mesh = part.fine()
    try:
        points = np.asarray(mesh.convex_hull.vertices, dtype=float)
    except Exception:  # noqa: BLE001 - where qhull refuses a body, every point of it still bounds it
        points = np.asarray(mesh.vertices, dtype=float)
    return bounds_from(low, high, points, pad_of(part))


def pad_of(part: Part) -> float:
    """How far a body's surface may lie outside its fine mesh, in mm: an STL's mesh is its
    surface, 0; a STEP's, `PAD_TIMES` the most its faces' triangulation says it's off them,
    and at least `HULL_PAD`. BRepMesh says it per face (`Poly_Triangulation::Deflection`), and
    it's 2 to 11 times the nominal 0.002 mm on B-spline faces, at or above the deviation sampled
    on each face. A face with no triangulation can't be bounded: nothing is ruled out by it."""
    if not part.is_brep:
        return 0.0
    part.fine()  # The shape holds the fine mesh's triangulation from here.
    most = 0.0
    for face in part.shape.Faces():
        triangulation = BRep_Tool.Triangulation_s(face.wrapped, TopLoc_Location())
        if triangulation is None:
            return math.inf
        most = max(most, float(triangulation.Deflection()))
    return max(HULL_PAD, PAD_TIMES * most)


def _clear_of(one: Bounds, place: Place) -> bool:
    """Whether a body's padded box lies wholly outside a place's box, so the place can't catch
    its surface."""
    assert place.low is not None and place.high is not None
    margin = one.pad + 1e-3
    return bool(np.any(one.high + margin < place.low) or np.any(place.high + margin < one.low))


def boxes_judge(args: Any, named: list[Place], pairs: int) -> float | None:
    """The farthest gap the reading judges, in mm, past which a pair is read by its bounds; or
    None where every pair is read exactly: with `--exact`, up to `SAID_WHOLE` pairs, with
    `--slide` or `--facing`, and where `--max-gap` holds each pair's least gap, as a pair far
    apart is then `TOO LOOSE` (mqucifer/print-shop#354)."""
    if getattr(args, "exact", False) or pairs <= SAID_WHOLE or getattr(args, "slide", None):
        return None
    if any(place.way is not None for place in named):
        return None
    if args.max_gap is not None and not named:
        return None
    judged = [TOUCHING, args.min_gap or 0.0, args.max_gap or 0.0]
    lift = getattr(args, "lift", None)
    if lift is not None:
        # `_lift_said` reads a gap within the chords of the lift as the lift itself.
        judged.append(abs(lift) + 2 * FINE[0] + TOUCHING)
    return max(judged)


def by_bounds(
    a: Part,
    b: Part,
    bounds: dict[int, Bounds],
    beyond: float,
    named: list[Place],
    trust: Trust,
) -> dict[str, Any] | None:
    """A pair read by its bounds, `CLEAR`, where they lie farther apart than `beyond` and every
    place named lies clear of one of the pair; else None, and it's read exactly. A part that
    can't be read is always read exactly, as its pair is `NO ANSWER`."""
    if trust.why(a, b):
        return None
    one, two = bounds[id(a)], bounds[id(b)]
    outside: dict[str, list[str]] = {}
    for place in named:
        missed = [p.name for p, got in ((a, one), (b, two)) if _clear_of(got, place)]
        if not missed:
            return None
        outside[place.name] = missed
    if math.isinf(one.pad + two.pad):
        return None  # A face with no triangulation: no bound is sure.
    by_box, by_hull = least_apart(one, two)
    gap, by = max((by_box, "box"), (by_hull, "hull"))
    at_search = False
    if gap <= beyond:
        # The meshes, nearest triangle to nearest, where a curved body's box and hull reach far
        # past it: curved slices that each meet one part (mqucifer/print-shop#354).
        (gap, at_search), by = by_meshes(a, b, one.pad + two.pad, beyond), "mesh"
        if gap <= beyond:
            return None
    row: dict[str, Any] = {
        "a": a.name,
        "b": b.name,
        "verdict": "CLEAR",
        "read_by": BY_BOUNDS,
        # Rounded down, so the figure said is never more than the bound.
        "bound_gap_mm": math.floor(gap * 1e4) / 1e4,
        "bound": by,
        # A mesh's bound searched no farther than this: the pair is at least this far apart.
        **({"bound_at_search": True} if by == "mesh" and at_search else {}),
        "untrusted": [],
        "differs": [],
    }
    if named:
        row["places"] = {
            name: {
                "gap_mm": None,
                "gap_by": None,
                "gap_second_mm": None,
                "from": None,
                "to": None,
                "verdict": NOT_CAUGHT,
                "why": (
                    "no surface of both is in the box: "
                    + " and ".join(f"{n} lies all outside the box, by its bounds" for n in missed)
                    + ". Move the box so it holds the faces on both sides of the gap you're reading"
                ),
            }
            for name, missed in outside.items()
        }
    return row


#: How far past the gap it must beat the meshes' nearest triangles are looked for, in mm: their
#: search costs as the triangles within it, 2 ms at 2 mm and a minute at 100 on a sphere of 80k.
MESH_SEARCH = 0.5


def by_meshes(a: Part, b: Part, pads: float, beyond: float) -> tuple[float, bool]:
    """How far apart a pair surely is by Manifold's least gap between their fine meshes, less
    both bodies' pads, as each surface lies within its pad of its mesh (`pad_of`): no more than
    the true gap. One body wholly inside the other reads 0, as an overlap does. It's searched for
    only to `MESH_SEARCH` past `beyond`, so a pair farther than that reads as that, a floor:
    and whether it did."""
    search = beyond + pads + MESH_SEARCH
    found = float(a.manifold(True).min_gap(b.manifold(True), search))
    return found - pads, found >= search


def _stopped(paced: pace.Pace, plan: dict[str, Any], done: int, spent: float) -> str:
    """Why a reading stopped itself before its limit, and how far it got."""
    assert paced.limit is not None
    return (
        f"it stopped itself before its {paced.limit:.0f} s limit, having read {done} of the "
        f"{plan['exact']} pairs it reads exactly, {spent / done:.1f} s each: "
        f"{_plan_words(plan)}. --plan says the split and its time without reading them, and "
        "--part reads fewer parts"
    )


def _limit_said(report: Report, paced: pace.Pace, under: float | None, exact: int) -> None:
    """The longer limit a reading took up, as it stated it, and why."""
    assert paced.took is not None and paced.limit is not None
    projected, after = paced.took
    report.numbers["limit"] = {
        "limit_s": under,
        "offered_s": paced.offer,
        "stated_s": paced.limit,
        "projected_s": round(projected, 1),
        "taken_after": after,
    }
    report.line(
        f"limit: {under:.0f} s, and the {exact} pairs read exactly projected {projected:.0f} s "
        f"after {after} of them, so it took up the longer limit offered, {paced.offer:.0f} s, "
        f"and stated {paced.limit:.0f} s of it, {pace.ROOM:g} times the projection at most"
    )


def _steps_took(rows: list[dict[str, Any] | None]) -> dict[str, float]:
    """Each step's seconds, summed over the pairs read exactly."""
    total: dict[str, float] = {}
    for row in rows:
        for step, seconds in ((row or {}).get("seconds") or {}).items():
            total[step] = total.get(step, 0.0) + seconds
    return {k: round(v, 2) for k, v in sorted(total.items(), key=lambda kv: -kv[1])}


#: How many pairs `--plan` reads exactly, to time them.
PLAN_SAMPLE = 3


def _plan(
    pairs: list[tuple[Part, Part]],
    found: list[dict[str, Any] | None],
    exact: list[int],
    took: dict[str, float],
) -> dict[str, Any]:
    """How the pairs are read: by which bound, and how many exactly, with the time each part of
    the reading took so far, in s (mqucifer/print-shop#354)."""
    by = {w: sum(1 for r in found if r is not None and r["bound"] == w) for w in BOUNDS}
    return {
        "pairs": len(pairs),
        **{f"by_{w}": n for w, n in by.items()},
        "exact": len(exact),
        **{k: round(v, 2) for k, v in took.items()},
    }


#: The bounds a pair is ruled out by, in the order they're tried, and their plurals.
BOUNDS = {"box": "boxes", "hull": "hulls", "mesh": "meshes"}


def _plan_words(plan: dict[str, Any]) -> str:
    by = ", ".join(f"{plan[f'by_{w}']} by their {many}" for w, many in BOUNDS.items())
    return f"{plan['pairs']} pairs: {by}, {plan['exact']} to read exactly"


def _plan_said(
    report: Report,
    plan: dict[str, Any],
    exact: list[tuple[Part, Part]],
    read: Callable[[Part, Part], dict[str, Any]],
) -> None:
    """`--plan`: how the pairs would be read and how long, with a few read exactly to time
    them, and no verdict on any (mqucifer/print-shop#354)."""
    # Spread through the pairs read exactly, not the first: neighbours near the start of a ring
    # can be cheaper than the curved pairs later on.
    step = max(1, len(exact) // PLAN_SAMPLE)
    sample = exact[::step][:PLAN_SAMPLE]
    clock = time.monotonic()
    # Under the reading's limit, as the reading is, but never taking up a longer one: a plan
    # stops timing where it would run past it, and says so.
    paced = pace.Pace(pace.Pace.from_env().limit, None)
    rows: list[dict[str, Any] | None] = []
    stopped = False
    with progress.step(f"clearance: timing {len(sample)} exact read(s)"):
        for a, b in sample:
            rows.append(read(a, b))
            left = len(sample) - len(rows)
            if paced.after(progress.since(), len(rows), time.monotonic() - clock, left) == "stop":
                stopped = True
                break
    sample = sample[: len(rows)]
    took = time.monotonic() - clock
    plan["sample_steps_s"] = _steps_took(rows)
    each = took / len(sample) if sample else 0.0
    plan.update(
        sampled=len(sample), sample_s=round(took, 2), exact_estimate_s=round(each * len(exact), 1)
    )
    # The limit the reading would be under: the host's, or one it would state from the offer.
    paced = pace.Pace.from_env()
    projected = plan["load_s"] + plan["meshes_s"] + plan["bounds_s"] + plan["exact_estimate_s"]
    if paced.limit is not None:
        over = projected > paced.limit - paced.margin(paced.limit)
        plan["limit_s"] = paced.stated(projected) if over and paced.offer else paced.limit
    report.numbers["plan"] = plan
    before = plan["load_s"] + plan["meshes_s"] + plan["bounds_s"]
    report.line(
        f"plan: {_plan_words(plan)}. So far {before:.1f} s: loading {plan['load_s']:.1f}, "
        f"meshing and checking the bodies {plan['meshes_s']:.1f}, the bounds "
        f"{plan['bounds_s']:.1f}. {len(sample)} exact read(s) took {took:.1f} s, "
        f"{each:.1f} s each, so the {len(exact)} would take about "
        f"{plan['exact_estimate_s']:.0f} s, {before + plan['exact_estimate_s']:.0f} s in all. "
        "Their steps: "
        + ", ".join(f"{k} {v:.2f} s" for k, v in plan["sample_steps_s"].items())
        + (f". It would be under a limit of {plan['limit_s']:.0f} s" if "limit_s" in plan else "")
    )
    if stopped:
        report.note(
            f"the plan stopped timing after {len(sample)} exact read(s), before its "
            f"{paced.limit:.0f} s limit: the estimate is from those"
        )
    report.verdict(
        "NO ANSWER",
        f"a plan, which judges nothing: {_plan_words(plan)}, about "
        f"{before + plan['exact_estimate_s']:.0f} s in all. Run it without --plan to read them",
    )


def _bounded(pair: dict[str, Any]) -> bool:
    return pair.get("read_by") == BY_BOUNDS


def _occt_volumes(a: Part, b: Part, skip: bool, took: dict[str, float]) -> dict[str, Any]:
    """OCCT's overlap twice over, `common` and `cut`, and the box round `common`'s solid where it
    has one; each 0 where `skip`, as the pair is apart by two other methods. A boolean that
    raises is reported as such."""
    found: dict[str, Any] = {}

    def common() -> float:
        shared = a.shape.intersect(b.shape)
        volume = _volume(shared)
        if volume > VOLUME_FLOOR:
            box = shared.BoundingBox()
            found["common_box"] = [
                _at((box.xmin, box.ymin, box.zmin)),
                _at((box.xmax, box.ymax, box.zmax)),
            ]
        return volume

    measures: dict[str, Callable[[], float]] = {
        "common": common,
        "cut": lambda: _volume(a.shape) - _volume(a.shape.cut(b.shape)),
    }
    for name, measure in measures.items():
        clock = time.monotonic()
        try:
            found[name] = 0.0 if skip else measure()
        except Exception as exc:  # noqa: BLE001 - OCCT's failure is a finding, not a crash
            found[name] = None
            found[f"{name}_error"] = f"{type(exc).__name__}: {exc}"[:200]
        took[f"occt_{name}"] = time.monotonic() - clock
    return found


#: The relative precision OCCT's volumes are integrated to, adaptively. Its default fixed-order
#: Gauss integration is off by about 1e-5 of the whole on B-spline faces, so `cut`, two large
#: volumes subtracted, read a flat washer seated on a NURBS plate 0.41 to 1.61 mm³ under nothing,
#: past the ±0.001 band; at 1e-9 it reads 0.000000, and a real overlap the same as `common`, in a
#: few ms a body (mqucifer/print-shop#354).
VOLUME_PRECISION = 1e-9


def _volume(shape: Any) -> float:
    """A shape's volume by OCCT, integrated adaptively to `VOLUME_PRECISION`."""
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape.wrapped, props, VOLUME_PRECISION)
    return float(props.Mass())


def cpus(cgroup: Path = Path("/sys/fs/cgroup")) -> int:
    """The CPUs the container may use, by its cgroup's quota (`cpu.max`, "200000 100000" for 2),
    or the machine's where it sets none: OCCT counts the machine's, 8 in a 2-CPU container."""
    try:
        quota, period = (cgroup / "cpu.max").read_text().split()[:2]
        if quota != "max":
            return max(1, math.ceil(int(quota) / int(period)))
    except (OSError, ValueError):
        pass
    return max(1, os.cpu_count() or 1)


def set_threads() -> int:
    """OCCT's thread pool sized to the container's CPUs, as its distance runs on it."""
    count = cpus()
    OSD_ThreadPool.DefaultPool_s().Init(count)
    return count


def _distance(one: Any, two: Any) -> BRepExtrema_DistShapeShape:
    """OCCT's exact least distance between two shapes, its minimum alone, on OCCT's thread pool,
    sized to the container's CPUs (`set_threads`): about half the time on curved faces with 2,
    and bit for bit the same figure and points, run after run, as one thread reading both
    extrema (mqucifer/print-shop#354)."""
    distance = BRepExtrema_DistShapeShape()
    distance.SetMultiThread(True)
    distance.SetFlag(Extrema_ExtFlag_MIN)
    distance.LoadS1(one)
    distance.LoadS2(two)
    distance.Perform()
    return distance


def _occt_distance(a: Part, b: Part) -> float | None:
    """OCCT's exact least distance between two solids: 0 where they meet, overlap, or one lies
    wholly inside the other (its inner solution); None where it doesn't finish."""
    distance = _distance(a.shape.wrapped, b.shape.wrapped)
    return float(distance.Value()) if distance.IsDone() else None


def _sections_overlap(a: Part, b: Part) -> float:
    """The overlap's volume from plane sections, clipped in 2D and stacked."""
    low = max(a.bounds()[0][2], b.bounds()[0][2])
    high = min(a.bounds()[1][2], b.bounds()[1][2])
    if high <= low:
        return 0.0
    step = (high - low) / SECTIONS
    total = 0.0
    for k in range(SECTIONS):
        z = low + (k + 0.5) * step
        total += float(
            shapely.intersection(slice_at(a.manifold(), z), slice_at(b.manifold(), z)).area
        )
    return float(total * step)


def _sampled_gap(a: Part, b: Part) -> tuple[float, float]:
    """Points on a's surface measured to b's: (nearest, how far apart the points are)."""
    points, _ = trimesh.sample.sample_surface(a.fine(), SAMPLES, seed=7)
    _, distance, _ = trimesh.proximity.closest_point(b.fine(), points)  # type: ignore[no-untyped-call]
    return float(np.min(distance)), float(np.sqrt(a.fine().area / SAMPLES))


def measure_pair(
    a: Part,
    b: Part,
    min_gap: float | None,
    max_gap: float | None = None,
    trust: Trust | None = None,
) -> dict[str, Any]:
    """Every figure for a pair, whether the methods agree, and the pair's verdict, with how long
    each step took, in `seconds` (mqucifer/print-shop#354)."""
    took: dict[str, float] = {}
    clock = time.monotonic()
    fine, coarse = a.manifold(True) ^ b.manifold(True), a.manifold(False) ^ b.manifold(False)
    overlap, overlap_coarse = float(fine.volume()), float(coarse.volume())
    took["overlap_mesh"] = time.monotonic() - clock
    # The chords matter only where the overlap has surface, and at most where the parts curve.
    chords = min(FINE[0] * float(fine.surface_area()), a.chord_band() + b.chord_band())
    trust = trust or Trust()
    size = abs(overlap)
    band = max(VOLUME_FLOOR, VOLUME_SHARE * size, chords, 2 * abs(overlap_coarse - overlap))
    gap_band = 2 * FINE[0] + TOUCHING
    pair: dict[str, Any] = {
        "a": a.name,
        "b": b.name,
        "overlap_mesh_mm3": round(overlap, 4),
        "overlap_band_mm3": round(band, 4),
    }
    differs: list[str] = []
    # Each method's overlap, by its name: they agree there is one, or that there's none, or they
    # don't, and only the last is a disagreement (mqucifer/print-shop#77).
    volumes: dict[str, float] = {"the mesh": overlap}
    #: How far each may be from the mesh's and still agree on the figure.
    tolerance: dict[str, float] = {}
    if a.is_brep and b.is_brep:
        clock = time.monotonic()
        distance = _occt_distance(a, b)
        took["occt_distance"] = time.monotonic() - clock
        # The mesh's gap is searched for only as far as agreeing with OCCT's asks: its search
        # costs as the triangles within it, and a mesh past that disagrees whatever it reads.
        search = (distance + gap_band + SEARCH_PAST) if distance is not None else 1.0
        clock = time.monotonic()
        gap = float(a.manifold().min_gap(b.manifold(), search))
        took["gap_mesh"] = time.monotonic() - clock
        beyond = gap >= search and distance is not None
        # OCCT's booleans aren't run where two other methods say the pair is apart: OCCT's exact
        # distance, which reads 0 for one inside the other, and the mesh's gap, past the chords
        # on both, with no overlap by the mesh, fine or coarse. Each then reads 0, as for a pair
        # whose boxes are apart (`_apart`), and the reply says so.
        apart = (
            distance is not None
            and distance > gap_band
            and gap > gap_band
            and max(overlap, overlap_coarse) <= band
        )
        skip = _apart(a, b) or apart
        occt = _occt_volumes(a, b, skip, took)
        pair.update(
            overlap_occt_common_mm3=occt["common"],
            overlap_occt_cut_mm3=occt["cut"],
            gap_occt_mm=distance,
        )
        if apart and not _apart(a, b):
            pair["occt_booleans"] = "not run: apart by OCCT's distance and the mesh's"
        if "common_box" in occt:
            pair["overlap_occt_box"] = occt["common_box"]
        for name in ("common", "cut"):
            if occt[name] is None:
                differs.append(f"OCCT {name} failed: {occt[f'{name}_error']}")
            else:
                volumes[f"OCCT {name}"] = occt[name]
        if distance is None:
            differs.append("OCCT's distance didn't finish")
        elif beyond:
            differs.append(f"OCCT's gap is {distance:.4f} mm, the mesh's over {gap:.4f}")
        elif abs(distance - gap) > gap_band:
            differs.append(f"OCCT's gap is {distance:.4f} mm, the mesh's {gap:.4f}")
    else:
        clock = time.monotonic()
        stacked = _sections_overlap(a, b)
        took["sections"] = time.monotonic() - clock
        # A stack's error is its steps' outlines: a share of the overlap, and a little at least.
        stack_band = max(0.02, 0.05 * size)
        pair["overlap_sections_mm3"] = round(stacked, 4)
        volumes[f"{SECTIONS} sections"] = stacked
        tolerance[f"{SECTIONS} sections"] = stack_band
        clock = time.monotonic()
        sampled, spacing = _sampled_gap(a, b)
        took["sampled"] = time.monotonic() - clock
        # Sampled points find a gap as large as the mesh's or larger, so the mesh's is searched
        # for only that far: the same figure, sooner.
        clock = time.monotonic()
        gap = float(a.manifold().min_gap(b.manifold(), sampled + gap_band + SEARCH_PAST))
        took["gap_mesh"] = time.monotonic() - clock
        pair["gap_sampled_mm"] = round(sampled, 4)
        # Sampled points only ever find a gap as large or larger, by about their spacing.
        if sampled < gap - gap_band or sampled > gap + 2 * spacing + gap_band:
            differs.append(f"sampled points say {sampled:.4f} mm, the mesh {gap:.4f}")
    pair["gap_mesh_mm"] = round(gap, 4)
    # The verdict's gap: OCCT's exact distance on a STEP pair, the mesh's being only chords of it.
    exact = pair.get("gap_occt_mm")
    read = exact if exact is not None else gap
    # The figure the limits judge, as it is: a need on it reads the same (`limits`).
    pair["gap_mm"] = read
    pair["gap_by"] = "occt" if exact is not None else "mesh"
    under_nothing = {
        n: v for n, v in volumes.items() if v < -max(band, tolerance.get(n, band))
    }
    untrusted = trust.why(a, b)
    if under_nothing:
        whose = distrusted([(a.name, a.manifold()), (b.name, b.manifold())], fine)
        figures = ", ".join(f"{_mm3(v)} mm³ by {n}" for n, v in under_nothing.items())
        where = ""
        if not fine.is_empty():
            x0, y0, z0, x1, y1, z1 = fine.bounding_box()
            where = f", from {_point(_at((x0, y0, z0)))} to {_point(_at((x1, y1, z1)))}"
        said_under = (
            f"{a.name} | {b.name}'s overlap reads {figures}{where}, less than nothing past its "
            f"±{band:.3f} band: {whose} surface can't be trusted"
        )
        differs.append(said_under)
        untrusted.append(said_under)
    pair["untrusted"] = untrusted
    overlapping = _overlap_agreed(volumes, tolerance, band, differs)
    pair["overlap_by"] = {name: round(v, 4) for name, v in volumes.items()}
    if overlapping or overlap > band:
        # Where it is: each separate piece of it, largest first, by the mesh's own intersection.
        pair["overlap_at"] = _pieces_of(fine)
    if overlapping:
        pair["volumes_differ"] = bool(
            max(volumes.values()) - min(volumes.values()) > max([band, *tolerance.values()])
        )
    if differs:
        pair["verdict"] = "DISAGREE"
    elif overlapping:
        pair["verdict"] = "INTERFERE"
    elif untrusted:
        pair["verdict"] = "NO ANSWER"
    elif min_gap is not None and under(read, min_gap):
        pair["verdict"] = "TOO CLOSE"
    elif max_gap is not None and over(read, max_gap):
        pair["verdict"] = "TOO LOOSE"
    elif read <= TOUCHING:
        pair["verdict"] = "TOUCHING"
    else:
        pair["verdict"] = "CLEAR"
    pair["differs"] = differs
    pair["seconds"] = {k: round(v, 3) for k, v in took.items()}
    return pair


#: How far past the gap that settles it a mesh's gap is searched for, in mm.
SEARCH_PAST = 1e-3


def _overlap_agreed(
    volumes: dict[str, float], tolerance: dict[str, float], band: float, differs: list[str]
) -> bool:
    """Whether the pair overlaps, by every method. Where all find an overlap it's one, whatever
    the volumes: on `pi5-case-1` OCCT read 4.000 mm³ and the mesh 3.274, the verdict was DISAGREE,
    and about 1.5 h went on that difference (mqucifer/print-shop#77). Where one finds an overlap
    and another none, further apart than its tolerance, that's a disagreement, said in `differs`.
    Within it, the mesh's figure decides, as it always has."""
    finds = {n: v > max(band, tolerance.get(n, band)) for n, v in volumes.items()}
    if all(finds.values()) or not any(finds.values()):
        return all(finds.values())
    mesh = volumes["the mesh"]
    apart = [n for n, v in volumes.items() if abs(v - mesh) > tolerance.get(n, band)]
    if not apart:
        return finds["the mesh"]
    yes = [f"{n} {_mm3(volumes[n])} mm³" for n in volumes if finds[n]]
    no = [f"{n} {_mm3(volumes[n])}" for n in volumes if not finds[n]]
    differs.append(
        f"one method finds an overlap and another none: {', '.join(yes)}, against "
        f"{', '.join(no)}, so neither is the answer. Render a cut through the pair there"
    )
    return False


def _pieces_of(shared: Any) -> list[dict[str, Any]]:
    """Each separate piece of an overlap, largest first: its volume and the box it fills."""
    rows = []
    for piece in shared.decompose():
        volume = float(piece.volume())
        if volume <= VOLUME_FLOOR:
            continue
        x0, y0, z0, x1, y1, z1 = piece.bounding_box()
        rows.append({"mm3": round(volume, 4), "box": [_at((x0, y0, z0)), _at((x1, y1, z1))]})
    return sorted(rows, key=lambda r: -r["mm3"])


@dataclass
class Place:
    """A place a gap is read at: a box, or the faces facing a way (mqucifer/print-shop#72)."""

    name: str
    low: np.ndarray | None = None
    high: np.ndarray | None = None
    way: str | None = None

    def words(self) -> str:
        if self.way is not None:
            return f"between faces facing {self.way} and faces facing back, within {FACING_DEG:g}°"
        assert self.low is not None and self.high is not None
        return f"in the box from {_point(self.low)} to {_point(self.high)}"

    def plain(self) -> dict[str, Any]:
        if self.way is not None:
            return {"facing": self.way}
        assert self.low is not None and self.high is not None
        return {"box": [_at(self.low), _at(self.high)]}


def places(args: Any) -> list[Place]:
    """Each `--box` and `--facing`, by its name, as `cli` parsed them."""
    found = [
        Place(name, low=np.asarray(low, dtype=float), high=np.asarray(high, dtype=float))
        for name, (low, high) in getattr(args, "boxes", None) or []
    ]
    found += [Place(name, way=way) for name, way in getattr(args, "facings", None) or []]
    return found


def _at(p: Any) -> list[float]:
    return [round(float(v), 4) for v in p]


def _point(p: Any) -> str:
    return "(" + ", ".join(f"{float(v):g}" for v in p) + ")"


def _box_shape(place: Place) -> Any:
    assert place.low is not None and place.high is not None
    size = place.high - place.low
    return cq.Solid.makeBox(*map(float, size), pnt=cq.Vector(*map(float, place.low)))


def _box_manifold(place: Place) -> Any:
    assert place.low is not None and place.high is not None
    size = tuple(map(float, place.high - place.low))
    return m3.Manifold.cube(size).translate(tuple(map(float, place.low)))


def _caught(volume: float, whole: float) -> str:
    """Where a part's surface is against a box: in it ("caught"), where some of the part's
    material is in it and not all of the box; else "outside" it, or the box all "inside" it."""
    if volume <= 0.0:
        return "outside"
    return "inside" if volume >= whole * (1 - VOLUME_SHARE) else "caught"


def _as_mesh(built: Any) -> trimesh.Trimesh:
    mesh = built.to_mesh()
    return trimesh.Trimesh(
        np.asarray(mesh.vert_properties)[:, :3], np.asarray(mesh.tri_verts), process=False
    )


def _nearest(a: trimesh.Trimesh, b: trimesh.Trimesh) -> tuple[float, np.ndarray, np.ndarray, float]:
    """Points on each surface measured to the other: (nearest, from, to, how far apart the points
    are). Sampled points find a gap as large as the true one or larger, by about their spacing."""
    best: tuple[float, np.ndarray, np.ndarray] = (math.inf, np.zeros(3), np.zeros(3))
    spacing = 0.0
    for one, other in ((a, b), (b, a)):
        sampled, _ = trimesh.sample.sample_surface(one, SAMPLES, seed=7)
        points = np.vstack([sampled, np.asarray(one.vertices)])
        closest, distance, _ = trimesh.proximity.closest_point(other, points)  # type: ignore[no-untyped-call]
        k = int(np.argmin(distance))
        if float(distance[k]) < best[0]:
            ends = (points[k], closest[k]) if one is a else (closest[k], points[k])
            best = (float(distance[k]), *ends)
        spacing = max(spacing, float(np.sqrt(one.area / SAMPLES)))
    return best[0], best[1], best[2], spacing


def _facing_faces(part: Part, toward: np.ndarray) -> list[Any]:
    """The part's faces whose outward normal stays within `FACING_DEG` of `toward`."""
    from .edges import Face  # the exact surface's normals, as `edges` reads them

    least = math.cos(math.radians(FACING_DEG))
    chosen = []
    for face in part.shape.Faces():
        read = Face(face.wrapped)
        a = read.adaptor
        us = np.linspace(a.FirstUParameter(), a.LastUParameter(), FACING_GRID)
        vs = np.linspace(a.FirstVParameter(), a.LastVParameter(), FACING_GRID)
        grid = [(u, v) for u in us for v in vs if read.contains(u, v)]
        if not grid:
            grid = [(float(np.mean(us)), float(np.mean(vs)))]
        normals = [read.props(u, v)[1] for u, v in grid]
        if all(float(n @ toward) >= least for n in normals if np.any(n)):
            chosen.append(face)
    return chosen


def _gap_of(a: Any, b: Any) -> tuple[float, np.ndarray, np.ndarray] | None:
    """OCCT's exact least distance between two shapes, and the points it's between."""
    distance = _distance(a.wrapped, b.wrapped)
    if not distance.IsDone() or distance.NbSolution() < 1:
        return None
    ends = [distance.PointOnShape1(1), distance.PointOnShape2(1)]
    one, two = (np.array([p.X(), p.Y(), p.Z()]) for p in ends)
    return float(distance.Value()), one, two


def measure_place(
    a: Part,
    b: Part,
    place: Place,
    band: float,
    min_gap: float | None,
    max_gap: float | None,
    trust: Trust | None = None,
) -> dict[str, Any]:
    """The least gap between a pair's surfaces at one place, by two methods, and its verdict
    against the gap range. A place reads the parts' own surfaces where they lie, never a section
    or a copy: inside a box, the least distance between the parts' material in it, which is
    between their surfaces in it, as a box is convex; facing a way, between the faces that face
    each other along it."""
    found: dict[str, Any] = {
        "gap_mm": None,
        "gap_by": None,
        "gap_second_mm": None,
        "from": None,
        "to": None,
        "verdict": NOT_CAUGHT,
        "why": "",
    }
    differs: list[str] = []
    gap_band = 2 * FINE[0] + TOUCHING
    overlap = 0.0
    trust = trust or Trust()
    untrusted = trust.why(a, b)
    if place.way is not None:
        toward = np.asarray(DIRECTIONS[place.way])
        sides = [
            (_facing_faces(one, toward), _facing_faces(other, -toward))
            for one, other in ((a, b), (b, a))
        ]
        sides = [(f, g) for f, g in sides if f and g]
        if not sides:
            if untrusted:
                found.update(verdict="NO ANSWER", why="; ".join(untrusted))
                return found
            found["why"] = (
                f"no face of {a.name} or {b.name} faces {place.way} with a face of the other "
                "facing back. Name a way one faces the other across the gap, or use --box"
            )
            return found
        exact: tuple[float, np.ndarray, np.ndarray] | None = None
        second: tuple[float, np.ndarray, np.ndarray, float] | None = None
        for one, other in sides:
            here = _gap_of(cq.Compound.makeCompound(one), cq.Compound.makeCompound(other))
            if here is None:
                differs.append("OCCT's distance didn't finish")
                continue
            if exact is None or here[0] < exact[0]:
                exact = here
            meshed = (
                _tessellated(cq.Compound.makeCompound(one), FINE),
                _tessellated(cq.Compound.makeCompound(other), FINE),
            )
            sampled = _nearest(*meshed)
            if second is None or sampled[0] < second[0]:
                second = sampled
        if exact is None or second is None:
            found.update(verdict="DISAGREE", why="; ".join(differs))
            return found
        read, start, end = exact
        other_read, spacing = second[0], second[3]
        found["gap_by"] = "occt"
        if other_read < read - gap_band or other_read > read + 2 * spacing + gap_band:
            differs.append(
                f"points sampled on those faces say {other_read:.4f} mm, OCCT {read:.4f}"
            )
    else:
        box = _box_shape(place)
        whole = float(box.Volume())
        clipped = [one.manifold() ^ _box_manifold(place) for one in (a, b)]
        by_mesh = [_caught(float(c.volume()), whole) for c in clipped]
        if a.is_brep and b.is_brep:
            try:
                cut = [one.shape.intersect(box) for one in (a, b)]
                by_occt = [_caught(float(c.Volume()), whole) for c in cut]
            except Exception as exc:  # noqa: BLE001 - OCCT's failure is a finding
                found.update(verdict="DISAGREE", why=f"OCCT couldn't cut the box: {exc}"[:200])
                return found
            if by_occt != by_mesh:
                found.update(
                    verdict="DISAGREE",
                    why=f"OCCT and the mesh differ on which of the pair the box catches: "
                    f"{by_occt} against {by_mesh}",
                )
                return found
        noise = max(VOLUME_FLOOR, VOLUME_SHARE * whole)
        inward = [
            f"{one.name}'s material in the box comes to {float(piece.volume()):.3f} mm³, less "
            f"than nothing: {one.name}'s surface can't be trusted"
            for one, piece in zip((a, b), clipped, strict=True)
            if float(piece.volume()) < -noise
        ]
        if inward:
            found.update(verdict="DISAGREE", why="; ".join([*inward, *untrusted]))
            return found
        where = {"outside": "lies all outside the box", "inside": "fills the box with material"}
        missed = [
            f"{one.name} {where[hit]}"
            for one, hit in zip((a, b), by_mesh, strict=True)
            if hit != "caught"
        ]
        if missed and untrusted:
            found.update(verdict="NO ANSWER", why="; ".join(untrusted))
            return found
        if missed:
            found["why"] = (
                f"no surface of both is in the box: {' and '.join(missed)}. Move the box so it "
                "holds the faces on both sides of the gap you're reading"
            )
            return found
        in_box = clipped[0] ^ clipped[1]
        overlap = float(in_box.volume())
        if overlap < -band:
            whose = distrusted([(a.name, clipped[0]), (b.name, clipped[1])], in_box)
            differs.append(
                f"{overlap:.3f} mm³ of overlap in the box, less than nothing past its "
                f"±{band:.3f} band: {whose} surface can't be trusted"
            )
        search = float(np.linalg.norm(place.high - place.low)) + 1.0  # type: ignore[operator]
        by_manifold = float(clipped[0].min_gap(clipped[1], search))
        if a.is_brep and b.is_brep:
            exact_box = _gap_of(cut[0], cut[1])
            if exact_box is None:
                found.update(verdict="DISAGREE", why="OCCT's distance didn't finish")
                return found
            read, start, end = exact_box
            other_read = by_manifold
            found["gap_by"] = "occt"
            if abs(read - other_read) > gap_band:
                differs.append(f"OCCT's gap is {read:.4f} mm, the mesh's {other_read:.4f}")
        else:
            read = by_manifold
            other_read, start, end, spacing = _nearest(*(_as_mesh(c) for c in clipped))
            found["gap_by"] = "mesh"
            if other_read < read - gap_band or other_read > read + 2 * spacing + gap_band:
                differs.append(f"sampled points say {other_read:.4f} mm, the mesh {read:.4f}")
    # The figure the limits judge, as it is: a need on it reads the same (`limits`).
    found.update(
        gap_mm=read,
        gap_second_mm=round(other_read, 4),
        **{"from": _at(start), "to": _at(end)},
    )
    if differs:
        found.update(verdict="DISAGREE", why="; ".join(differs))
    elif overlap > band:
        found.update(verdict="INTERFERE", why=f"{overlap:.3f} mm³ of overlap in the box")
    elif untrusted:
        found.update(verdict="NO ANSWER", why="; ".join(untrusted))
    elif min_gap is not None and under(read, min_gap):
        found["verdict"] = "TOO CLOSE"
    elif max_gap is not None and over(read, max_gap):
        found["verdict"] = "TOO LOOSE"
    elif read <= TOUCHING:
        found["verdict"] = "TOUCHING"
    else:
        found["verdict"] = "CLEAR"
    return found


def lifted(part: Part, along: str, mm: float) -> Part:
    """The part moved `mm` along an axis, as a new part: its file is untouched."""
    step = np.asarray(AXES[along]) * mm
    if part.is_brep:
        return Part(part.name, shape=part.shape.translate(cq.Vector(*step)), notes=part.notes)
    assert part._mesh is not None
    return Part(part.name, mesh=part._mesh.copy().apply_translation(step), notes=part.notes)


def _pairs_with(
    report: Report,
    args: Any,
    copies: list[tuple[str, Any]],
    split: list[tuple[Part, list[Part]]],
    pairs: list[tuple[Part, Part]],
) -> list[tuple[Part, Part]]:
    """With `--pairs-with`, only the pairs one of whose parts is from a file it names. With
    `--slide`, a file's own bodies' pairs are read too, whichever file: the slide tells a hold by a
    separate body by them (`_separate`), so its verdict is as with every pair."""
    wanted = list(getattr(args, "pairs_with", None) or [])
    if not wanted:
        return pairs
    unknown = [f for f in wanted if f not in args.files]
    if unknown:
        raise NoAnswer(f"--pairs-with names {', '.join(unknown)}, which isn't a file named")
    owner = {
        id(piece): path for (path, _), (_, pieces) in zip(copies, split, strict=True)
        for piece in pieces
    }  # fmt: skip
    sliding = bool(getattr(args, "slide", None))
    kept = [
        (a, b)
        for a, b in pairs
        if owner[id(a)] in wanted
        or owner[id(b)] in wanted
        or (sliding and owner[id(a)] == owner[id(b)])
    ]
    if not kept:
        raise NoAnswer(f"no pair has a part from {', '.join(wanted)}")
    report.numbers["pairs_with"] = wanted
    own = " and each file's own bodies', for the slide" if sliding else ""
    report.line(
        f"pairs read: the {len(kept)} of {len(pairs)} with a part from {', '.join(wanted)}{own}; "
        "the others aren't read here"
    )
    return kept


def run(args: Any, report: Report) -> None:
    set_threads()
    # A part built flat is read where it sits among the others (mqucifer/print-shop#201).
    # A file the assembly names in several parts is read once for each, by its part
    # (mqucifer/print-shop#343).
    given = getattr(args, "placed", None)
    named_parts = getattr(args, "parts", None) or []
    lift = getattr(args, "lift", None)
    along = getattr(args, "along", "z")
    placed = placed_module.of(args.files, given, named_parts)
    copies = placed_module.each(args.files, placed)
    # `--lift` and `--slide` move one part, the last named: where the assembly names its file in
    # several parts, `--as` says which, and its others stay where they sit.
    moves = "--lift" if lift is not None else "--slide" if getattr(args, "slide", None) else ""
    moving_as = getattr(args, "moving_as", None)
    moved = None
    if moving_as and not moves:
        raise NoAnswer("--as names the part --slide or --lift moves, and neither is given")
    if moves:
        last = args.files[-1]
        mine = placed_module.of([last], given).get(last, [])
        moved = placed_module.one_moving(last, mine, moving_as, given, moves)
    if moved is not None:
        it = (moved.file, moved.part)
        copies = [(f, one) for f, one in copies if one is None or (one.file, one.part) != it]
        copies.append((args.files[-1], moved))
        rest = [one for one in placed.get(args.files[-1], []) if one.part != moved.part]
        placed[args.files[-1]] = [*rest, moved]
    # How long each part of the reading takes, in s, for `--plan` (mqucifer/print-shop#354).
    took: dict[str, float] = {}
    clock = time.monotonic()
    with progress.step(f"clearance: loading {len(copies)} part(s)"):
        parts = [placed_module.load(path, one) for path, one in copies]
    took["load_s"] = time.monotonic() - clock
    say_placed(report, placed, given, args.files, named_parts, moved)
    if lift is not None:
        moved = parts[-1].name
        parts[-1] = lifted(parts[-1], along, lift)
        way = {"z": ("up", "down"), "x": ("+x", "-x"), "y": ("+y", "-y")}[along][lift < 0]
        report.numbers["lift"] = {"file": moved, "along": along, "mm": lift}
        report.line(
            f"lifted: {moved}, moved {abs(lift):g} mm {way} along {along} before measuring, and "
            "only here: its file is where it was, and every figure below is with it moved"
        )
    clock = time.monotonic()
    with progress.step(f"clearance: splitting {len(parts)} part(s) into bodies"):
        split = [(part, part.pieces()) for part in parts]
    for part in parts:
        report.notes += part.notes
    items = [piece for _, pieces in split for piece in pieces]
    lead = _bodies_said(report, split)
    if len(items) < 2:
        raise NoAnswer(f"needs two parts or a file of several solids: found {len(items)}")
    pairs = [(items[i], items[j]) for i in range(len(items)) for j in range(i + 1, len(items))]
    # Every pair's count, which decides which are read by their bounds, before `--pairs-with`
    # leaves out those with no changed part (mqucifer/print-shop#452).
    every = len(pairs)
    pairs = _pairs_with(report, args, copies, split, pairs)
    max_gap = args.max_gap
    named = places(args)
    # With --slide a box names where a contact lies, and reads no gap (mqucifer/print-shop#76).
    way_out: str | None = getattr(args, "slide", None)
    boxes, named = (named, []) if way_out else ([], named)
    if any(place.way for place in named) and not all(one.is_brep for one in items):
        raise NoAnswer(
            "--facing reads the faces of a STEP file, and an STL has none of its own: read an "
            "STL's gap at a place with --box"
        )
    # With a place named, the range holds each place's gap, not the pair's least: a range is the
    # play at one place, and a mated pair has several (mqucifer/print-shop#72).
    low, high = (None, None) if named else (args.min_gap, max_gap)
    with progress.step(f"clearance: meshing and checking {len(items)} bodies"):
        trust = trust_of(split)
    took["meshes_s"] = time.monotonic() - clock
    # A pair farther apart than any gap judged is read by its bounds (mqucifer/print-shop#354).
    started = time.monotonic()
    beyond = boxes_judge(args, named, every)
    found: list[dict[str, Any] | None] = [None] * len(pairs)
    if beyond is not None:
        with progress.step(f"clearance: {len(pairs)} pairs, ruling out by their bounds"):
            bounds = {id(piece): bounds_of(piece) for piece in items}
            for k, (a, b) in enumerate(pairs):
                found[k] = by_bounds(a, b, bounds, beyond, named, trust)
    took["bounds_s"] = time.monotonic() - started
    to_read = [k for k, row in enumerate(found) if row is None]
    plan = _plan(pairs, found, to_read, took)

    def read(a: Part, b: Part) -> dict[str, Any]:
        r = measure_pair(a, b, low, high, trust)
        if named:
            band = r["overlap_band_mm3"]
            clock = time.monotonic()
            r["places"] = {
                p.name: measure_place(a, b, p, band, args.min_gap, max_gap, trust) for p in named
            }
            r["seconds"]["places"] = round(time.monotonic() - clock, 3)
        return r

    if getattr(args, "plan", False):
        _plan_said(report, plan, [pairs[k] for k in to_read], read)
        return
    said = f"clearance: {_plan_words(plan)}; reading the {len(to_read)} exactly"
    # Read in an order spread through them, so the time each takes so far is like the rest's,
    # and the limit is taken up and stated from it (`pace`). The pairs stay in their order.
    paced = pace.Pace.from_env()
    under = paced.limit
    spent = 0.0
    with progress.step(said):
        last = time.monotonic()
        for done, j in enumerate(pace.spread(len(to_read)), 1):
            k = to_read[j]
            clock = time.monotonic()
            found[k] = read(*pairs[k])
            spent += time.monotonic() - clock
            what = paced.after(progress.since(), done, spent, len(to_read) - done)
            if what == "stop":
                raise NoAnswer(_stopped(paced, plan, done, spent))
            if what is not None or time.monotonic() - last > progress.EVERY:
                limit = f", under a limit of {paced.limit:.0f} s" if paced.took else ""
                progress.again(f"{said}: {done} read{limit}")
                last = time.monotonic()
    if paced.took is not None:
        _limit_said(report, paced, under, len(to_read))
    results = [row for row in found if row is not None]
    report.numbers["pairs"] = results
    report.numbers["pairs_s"] = round(time.monotonic() - started, 2)
    # Where an exact read's time goes, step by step, over every pair read exactly.
    report.numbers["exact_s"] = _steps_took([found[k] for k in to_read])
    if named:
        report.numbers["places"] = {p.name: p.plain() for p in named}
    slid = None
    if way_out:
        others = [piece for part, pieces in split[:-1] for piece in pieces]
        alone = _separate(split, results)
        slid = what_holds(
            report, parts[-1], others, way_out, args.hold, boxes, alone, trust.unread
        )
    brep = all(a.is_brep and b.is_brep for a, b in pairs)
    # Many pairs with nothing to report are one counted line: on `pi5-case-1` a lid of 5 bodies
    # gave 15 pairs, about 21k characters a reply (mqucifer/print-shop#77). Every pair whose
    # verdict, or any of whose places', isn't good is said whole.
    folded = len(results) > SAID_WHOLE
    for i, r in enumerate(results):
        if folded and _quiet(r):
            continue
        _pair_said(report, i, r, named)
        for name, place in r.get("places", {}).items():
            if not (folded and place["verdict"] == NOT_CAUGHT):
                _place_said(report, i, r, name, place, args)
    if beyond is not None:
        _by_bounds_counted(report, results, beyond)
    if folded:
        _quiet_said(report, results, named, brep)
    if args.min_gap is not None or max_gap is not None:
        exact = "OCCT's exact distance" if brep else "the mesh's distance"
        held = "each place's least gap" if named else "each pair's least gap"
        report.line(
            f"gap range: {_range(args.min_gap, max_gap)}, holding {held}, by {exact} as it is: a "
            f"gap at a limit, to {ARITHMETIC:g} mm, passes"
            + (
                ". The pairs' own least gaps are read and not held to it: with places named, "
                "the range is the play at those places"
                if named
                else ""
            )
        )
    if named:
        _places_checked(report, results, named)
    if lift is not None:
        _lift_said(report, results, report.numbers["lift"])
    elif not named and (args.min_gap is not None or max_gap is not None):
        seated = [
            r
            for r in results
            if not _bounded(r) and (r["verdict"] == "INTERFERE" or r["gap_mm"] <= TOUCHING)
        ]
        if seated:
            most = max(g for g in (args.min_gap, max_gap) if g is not None)
            report.note(
                f"{len(seated)} pair(s) touch or overlap, so their least gap is 0 and the gap "
                "range can't read them: a part resting on its seat touches it. To read the play "
                "round a lid's lip or a part in its recess, run this again with --lift D: it "
                "moves the last file named D mm along the way it closes (--along, z unless said) "
                f"before measuring, D more than {most:g} mm, so the least gap is the play, and the "
                "need stays on the printed file. Or name a place round the faces whose play it "
                "is, with --box, and read its gap with the parts seated"
            )
    verdicts = [r["verdict"] for r in results]
    read_at = [p for r in results for p in r.get("places", {}).values()]
    verdicts += [p["verdict"] for p in read_at if p["verdict"] != NOT_CAUGHT]
    worst = min(verdicts, key=ORDER.index)
    counts = {w: sum(r["verdict"] == w and not _bounded(r) for r in results) for w in ORDER}
    tally = ", ".join(f"{n} {w.lower()}" for w, n in counts.items() if n)
    bounded_count = sum(map(_bounded, results))
    if bounded_count:
        tally += f"{', ' if tally else ''}{bounded_count} clear by their bounds"
    if read_at:
        at = {w: sum(p["verdict"] == w for p in read_at) for w in [*ORDER, NOT_CAUGHT]}
        tally += "; at the places: " + ", ".join(f"{n} {w.lower()}" for w, n in at.items() if n)
    # What can't be read is said first, with its figure, where it's the answer.
    reasons = list(dict.fromkeys(why for r in results for why in r["untrusted"]))
    if slid is not None:
        # The slide's verdict is the answer's, unless a reading has no answer to rely on, or two
        # parts that don't move overlap: the hold's figures stand beside the pairs'.
        worst = min([*verdicts, slid["verdict"]], key=SLIDE_ORDER.index)
        first = _refusal(worst, reasons)
        report.verdict(worst, f"{first}{summary(slid)}; {lead}{len(results)} pair(s): {tally}")
        return
    report.verdict(worst, f"{_refusal(worst, reasons)}{lead}{len(results)} pair(s): {tally}")


def _refusal(worst: str, reasons: list[str]) -> str:
    """The verdict's first words where what can't be read is why there's no answer."""
    if worst not in ("DISAGREE", "NO ANSWER") or not reasons:
        return ""
    more = f"; and {len(reasons) - BODIES_SAID} more" * (len(reasons) > BODIES_SAID)
    return "; ".join(reasons[:BODIES_SAID]) + more + "; "


#: Up to this many pairs, every pair is said whole; past it, those with nothing to report are one
#: counted line (mqucifer/print-shop#77).
SAID_WHOLE = 3
#: A pair's verdicts with nothing to report, and a place's.
QUIET = ("CLEAR", "TOUCHING")
QUIET_AT = (*QUIET, NOT_CAUGHT)
#: How many bodies of a file, and pieces of an overlap, a reply names; the rest are in the record.
BODIES_SAID = 8
PIECES_SAID = 6


def _quiet(pair: dict[str, Any]) -> bool:
    """Nothing to report: a good verdict, no disagreement, and every place good or not caught."""
    places = pair.get("places", {}).values()
    return (
        pair["verdict"] in QUIET
        and not pair["differs"]
        and all(p["verdict"] in QUIET_AT for p in places)
    )


def _bodies_said(report: Report, split: list[tuple[Part, list[Part]]]) -> str:
    """Each file of more than one body, said first, with where each body is: on `pi5-case-1` a
    lid's clip legs were floating, 5 bodies, and five replies listed its 15 pairs without saying
    so (mqucifer/print-shop#77). The second reading is the file's own mesh, split where nothing
    joins it. Returns the verdict's lead, as "lid.step: 5 bodies; "."""
    rows: list[dict[str, Any]] = []
    for part, pieces in split:
        if len(pieces) < 2:
            continue
        each: list[dict[str, Any]] = []
        for piece in pieces:
            low, high = piece.extent()
            volume = round(float(piece.manifold().volume()), 4)
            each.append({"part": piece.name, "mm3": volume, "box": [_at(low), _at(high)]})
        rows.append({"file": part.name, "bodies": len(pieces), "each": each})
        kind = "solids" if part.is_brep else "closed bodies in its mesh"
        named = "; ".join(
            f"#{e['part'].rsplit('#', 1)[-1]} {e['mm3']:g} mm³ from {_point(e['box'][0])} to "
            f"{_point(e['box'][1])}"
            for e in each[:BODIES_SAID]
        )
        more = f"; and {len(each) - BODIES_SAID} more, in the record" * (len(each) > BODIES_SAID)
        report.line(
            f"{part.name}: {len(pieces)} bodies, {kind} not joined, each its own part: "
            f"{named}{more}. If it's meant to be one piece, join each body to the one it belongs to"
        )
        if part.is_brep:
            meshed = len(part.fine().split(only_watertight=False))
            report.second(
                f"{part.name}: {len(pieces)} solids by OCCT; its mesh splits into {meshed} "
                "separate bodies"
            )
            if meshed < len(pieces):
                report.note(
                    f"{part.name}'s mesh joins some of its {len(pieces)} solids where they touch: "
                    "touching isn't joined, and each is still its own body"
                )
    if rows:
        report.numbers["bodies"] = rows
    return "".join(f"{r['file']}: {r['bodies']} bodies; " for r in rows)


def _separate(
    split: list[tuple[Part, list[Part]]], results: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """Each body of a file of more than one, by its name: its file, how many bodies that has, and
    the nearest of its other bodies, with the pair that reads the gap between them and checks it
    by its second method. The slide reads a hold by one as by a separate body
    (mqucifer/print-shop#122)."""
    found: dict[str, dict[str, Any]] = {}
    for part, pieces in split:
        if len(pieces) < 2:
            continue
        names = {piece.name for piece in pieces}
        for piece in pieces:
            near = [
                (i, r, r["b"] if r["a"] == piece.name else r["a"])
                for i, r in enumerate(results)
                if piece.name in (r["a"], r["b"]) and {r["a"], r["b"]} <= names
            ]
            i, r, other = min(near, key=lambda n: n[1]["gap_mm"])
            found[piece.name] = {
                "part": piece.name,
                "file": part.name,
                "bodies": len(pieces),
                "nearest": other,
                "gap_mm": r["gap_mm"],
                "pair": i,
            }
    return found


def _within(low: list[float], high: list[float], named: list[Place]) -> str:
    """Which named box a box lies in: all inside one, partly in some, or outside every one."""
    boxes = [(p.name, p.low, p.high) for p in named if p.low is not None and p.high is not None]
    if not boxes:
        return ""
    lo, hi = np.asarray(low), np.asarray(high)
    inside = [n for n, a, b in boxes if np.all(lo >= a - 1e-3) and np.all(hi <= b + 1e-3)]
    if inside:
        return f", inside the box {inside[0]}"
    partly = [n for n, a, b in boxes if np.all(lo < b) and np.all(hi > a)]
    if partly:
        return f", partly in the box {' and '.join(partly)}"
    return ", outside every named box"


def _mm3(value: float) -> str:
    """A volume to 3 places, never "-0.000": a boolean's arithmetic noise round nothing."""
    return f"{round(value, 3) + 0.0:.3f}"


def _volumes(pair: dict[str, Any]) -> str:
    by = pair["overlap_by"]
    shown = [f"{_mm3(v)} ({n})" for n, v in by.items()]
    return ", ".join(shown[:-1]) + f" and {shown[-1]} mm³"


def _pair_said(
    report: Report, index: int, r: dict[str, Any], named: list[Place]
) -> None:
    """One pair whole: its verdict, its figures, where any overlap is, and its second check."""
    by = "OCCT's exact distance" if r["gap_by"] == "occt" else "the mesh, the STL's own surface"
    line = (
        f"pairs.{index}, {r['a']} | {r['b']}: {r['verdict']}, overlap "
        f"{r['overlap_mesh_mm3']:.3f} mm³ ± {r['overlap_band_mm3']:.3f}, gap {r['gap_mm']:.4f} "
        f"mm by {by}"
    )
    if r["gap_by"] == "occt" and not r.get("overlap_at"):
        line += f" (the mesh at {FINE[0]} mm reads {r['gap_mesh_mm']:.4f})"
    if r.get("volumes_differ"):
        line += (
            f". Both methods find an overlap; volumes {_volumes(r)}: they differ only on its "
            "size, so the verdict is INTERFERE, not DISAGREE"
        )
    if r["untrusted"]:
        line += f". By each method the overlap is {_volumes(r)}, " + (
            "found by every one, though a part can't be read"
            if r["verdict"] == "INTERFERE"
            else "and none of it, nor the gap, is to rely on"
        )
        if r["verdict"] == "INTERFERE":  # Else it's the verdict's first words.
            line += f": {'; '.join(r['untrusted'])}"
    report.line(line)
    pieces = r.get("overlap_at") or []
    if pieces:
        report.line(
            f"  the overlap is {len(pieces)} piece(s), by the mesh: "
            + "; ".join(
                f"{p['mm3']:.3f} mm³ from {_point(p['box'][0])} to {_point(p['box'][1])}"
                + _within(p["box"][0], p["box"][1], named)
                for p in pieces[:PIECES_SAID]
            )
            + (f"; and {len(pieces) - PIECES_SAID} more" if len(pieces) > PIECES_SAID else "")
        )
    # By the pair's own methods: STEPs and an STL given together have pairs of both kinds.
    if "overlap_occt_common_mm3" in r:
        common, cut = r["overlap_occt_common_mm3"], r["overlap_occt_cut_mm3"]
        volumes_said = f"OCCT common {_shown(common)} mm³, cut {_shown(cut)} mm³"
        if r.get("occt_booleans"):
            volumes_said = (
                "OCCT's common and cut not run, as its exact distance, which reads 0 for one "
                "inside the other, and the mesh's gap both read it apart, with no overlap by the "
                "mesh"
            )
        text = (
            f"{r['a']} | {r['b']}: {volumes_said}; "
            f"the mesh's gap {r['gap_mesh_mm']:.4f} mm against OCCT's "
            f"{_shown(r['gap_occt_mm'], 4)}, within the chords on both ({2 * FINE[0]:g} mm)"
        )
        if r.get("overlap_occt_box"):
            low, high = r["overlap_occt_box"]
            text += f"; OCCT's common from {_point(low)} to {_point(high)}"
        report.second(text)
    else:
        report.second(
            f"{r['a']} | {r['b']}: {SECTIONS} sections say {r['overlap_sections_mm3']:.3f} "
            f"mm³, {SAMPLES} sampled points say gap {r['gap_sampled_mm']:.4f} mm"
        )
    report.notes += r["differs"]


def _quiet_said(
    report: Report, results: list[dict[str, Any]], named: list[Place], brep: bool
) -> None:
    """The pairs with nothing to report, as one counted line and one second check, with the
    pairs read by their bounds counted at its end (mqucifer/print-shop#354)."""
    quiet = [(i, r) for i, r in enumerate(results) if _quiet(r) and not _bounded(r)]
    boxed = [(i, r) for i, r in enumerate(results) if _bounded(r)]
    if not quiet and not boxed:
        return
    line, second = "", ""
    if quiet:
        tally = ", ".join(
            f"{n} {w.lower()}" for w in QUIET if (n := sum(r["verdict"] == w for _, r in quiet))
        )
        i, least = min(quiet, key=lambda q: q[1]["gap_mm"])
        line = (
            f"{len(quiet)} other pair(s) with nothing to report ({tally}, no overlap; least gap "
            f"{least['gap_mm']:.4f} mm, pairs.{i}, {least['a']} | {least['b']})"
        )
        # A place that catches no surface of one of a pair says nothing of it, whichever pair
        # it is. A pair read by its bounds is caught by none, and counted with them below.
        shown = {i for i, r in enumerate(results) if not _quiet(r)}
        for place in named:
            read = [
                (k, r["places"][place.name]["verdict"])
                for k, r in enumerate(results)
                if not _bounded(r)
            ]
            quiet_read = [v for k, v in read if k not in shown or v == NOT_CAUGHT]
            missed = [v for _, v in read].count(NOT_CAUGHT)
            got = [f"{n} {w.lower()}" for w in QUIET if (n := quiet_read.count(w))]
            line += f"; at {place.name} " + ", ".join(
                [*got, *[f"{missed} not caught"] * bool(missed)]
            )
        unrun = sum(bool(r.get("occt_booleans")) for _, r in quiet)
        second = f"the {len(quiet)} other pair(s): " + (
            "no overlap by OCCT common, by its cut or by the mesh, and the mesh's gaps within "
            f"the chords ({2 * FINE[0]:g} mm) of OCCT's"
            + (
                f"; for {unrun} of them OCCT's common and cut weren't run, its exact distance "
                "and the mesh's gap both reading them apart"
                if unrun
                else ""
            )
            if brep
            else f"no overlap by {SECTIONS} sections or by the mesh, and sampled points agree "
            "with the mesh's gaps"
        )
    if boxed:
        by = report.numbers["by_bounds"]
        # Each bound is a floor on the true gap; a mesh's searched only so far is that far.
        searched = results[by["least"]].get("bound_at_search")
        far_off = (
            f"{len(boxed)} pair(s) farther apart than any gap judged, read by their bounds, "
            f"CLEAR: least bound gap at least {by['least_bound_gap_mm']:.4f} mm"
            + (", as far as its meshes were searched" if searched else "")
            + f", pairs.{by['least']}"
            + (", caught by no place" if named else "")
        )
        line = f"{line}; and {far_off}" if line else far_off
        counted = {w: sum(r["bound"] == w for _, r in boxed) for w in BOUNDS}
        bounds = (
            f"the {len(boxed)} by their bounds: {counted['box']} by axis-aligned boxes, "
            f"{counted['hull']} by hulls, {counted['mesh']} by meshes, each never over the true gap"
        )
        second = f"{second}; {bounds}" if second else bounds
    # A pair read by its bounds has only its bound in the record, not every figure.
    report.line(line + f". Each pair is {'' if boxed else 'whole '}in the record")
    report.second(second)


def _by_bounds_counted(report: Report, results: list[dict[str, Any]], beyond: float) -> None:
    """The record's count of the pairs read by their bounds, past which gap, and the least of
    their bound gaps, at which pair (mqucifer/print-shop#354)."""
    boxed = [(i, r) for i, r in enumerate(results) if _bounded(r)]
    if not boxed:
        report.numbers["by_bounds"] = {"pairs": 0, "beyond_mm": beyond}
        return
    i, least = min(boxed, key=lambda q: q[1]["bound_gap_mm"])
    report.numbers["by_bounds"] = {
        "pairs": len(boxed),
        **{f"by_{w}": sum(r["bound"] == w for _, r in boxed) for w in BOUNDS},
        "beyond_mm": beyond,
        "least_bound_gap_mm": least["bound_gap_mm"],
        "least": i,
    }


def _place_said(
    report: Report,
    index: int,
    pair: dict[str, Any],
    name: str,
    place: dict[str, Any],
    args: Any,
) -> None:
    """One place's line, for one pair: its gap, where, and by which method, or why it has none."""
    head = f"  at {name}, pairs.{index}, {pair['a']} | {pair['b']}:"
    if place["gap_mm"] is None:
        report.line(f"{head} {place['verdict']}, no figure: {place['why']}")
        return
    limit = next((g for g in (args.min_gap, args.max_gap) if g is not None), place["gap_mm"])
    by = "OCCT's exact distance" if place["gap_by"] == "occt" else "the mesh"
    # An overlap's gap is 0 at any point of it: where it is, is the pair's overlap line.
    ends = (
        f", from {_point(place['from'])} to {_point(place['to'])}"
        if place["verdict"] != "INTERFERE"
        else ""
    )
    line = (
        f"{head} {place['verdict']}, gap {said(place['gap_mm'], limit, 4)} mm by {by}{ends}, "
        f"as pairs.{index}.places.{name}.gap_mm"
    )
    if place["why"]:
        line += f": {place['why']}"
    report.line(line)


def _places_checked(report: Report, results: list[dict[str, Any]], named: list[Place]) -> None:
    """What each place is, its second check, and a place no pair has surfaces in. Past
    `SAID_WHOLE` pairs, the second check names the pairs said whole, and counts the rest."""
    empty: str | None = None
    folded = len(results) > SAID_WHOLE
    for place in named:
        # A box is as the command gave it; past `SAID_WHOLE` pairs only a way's words are said.
        if not (folded and place.way is None):
            report.line(f"place {place.name}: {place.words()}")
        read = [r["places"][place.name] for r in results]
        seconds = [p for p in read if p["gap_second_mm"] is not None]
        shown = [
            p
            for r, p in zip(results, read, strict=True)
            if p["gap_second_mm"] is not None and not (folded and _quiet(r))
        ]
        if seconds:
            way = "points sampled on those faces" if place.way else "the mesh clipped by the box"
            if not place.way and not all(p["gap_by"] == "occt" for p in seconds):
                way = "points sampled on the mesh clipped by the box"
            rest = len(seconds) - len(shown)
            agree = f"{rest} other pair(s) agree within the chords"
            if not shown:
                report.second(f"{place.name}: {way} agrees within the chords ({rest} pair(s))")
            else:
                report.second(
                    f"{place.name}: {way} read "
                    + ", ".join(f"{p['gap_second_mm']:.4f}" for p in shown)
                    + " mm, against "
                    + ", ".join(f"{p['gap_mm']:.4f}" for p in shown)
                    + (f"; {agree}" if rest else "")
                )
        if all(p["verdict"] == NOT_CAUGHT for p in read) and empty is None:
            empty = (
                f"the place {place.name}, {place.words()}, holds no pair's surfaces on both sides "
                f"of a gap, so it reads nothing: {read[0]['why']}"
            )
    if empty is not None:
        raise NoAnswer(empty)


def _lift_said(report: Report, results: list[dict[str, Any]], lift: dict[str, Any]) -> None:
    """What a lifted pair's gap is: the play, or the lift itself where a face that seats meets."""
    moved, mm = lift["file"], abs(lift["mm"])
    for r in results:
        if _bounded(r) or moved not in (r["a"].split("#")[0], r["b"].split("#")[0]):
            continue
        if r["verdict"] in ("TOUCHING", "INTERFERE"):
            report.note(
                f"{r['a']} | {r['b']} still touch or overlap with {moved} lifted {mm:g} mm: "
                "it isn't lifted off what it rests on. Lift it the way it comes off"
            )
        elif abs(r["gap_mm"] - mm) <= 2 * FINE[0] + TOUCHING:
            report.note(
                f"{r['a']} | {r['b']}: the least gap is the lift, {mm:g} mm, where the faces "
                f"that seat meet, so the play round the lip is at least {mm:g} mm and isn't read. "
                "Lift it more than the play to read it, while the lip stays in its recess"
            )


def _range(low: float | None, high: float | None) -> str:
    if low is not None and high is not None:
        return f"{low:g} to {high:g} mm"
    return f"at least {low:g} mm" if low is not None else f"at most {high:g} mm"


def _shown(value: float | None, digits: int = 3) -> str:
    return "failed" if value is None else f"{value:.{digits}f}"
