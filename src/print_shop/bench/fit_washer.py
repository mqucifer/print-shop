"""`fit-bed`'s reading of a through-bolt's washers on their seats (mqucifer/print-shop#457).

A through joint names a washer under the bolt's head, in the first part, and one under its nut,
in the second, unless the nut sits in a pocket that holds it by its flats. A drop-in channel's
washers are read on its walls (`fit_channel.py`); every other through joint's are read here, at
each bolt, in each part that's there, from that part's own faces where the assembly puts it:

- **its seat** is where the washer stops, coming in along the bolt from outside the part toward
  the far end of its hole (`through.way`): the first flat face square to the bolt and facing out,
  at the hole's end or out from it, that meets the washer's ring (`stops`). That's the face the
  hole ends on, or round a chamfer at its mouth; the floor of a counterbore or a nut's slot wide
  enough for the washer; or the rim of one too narrow for it.
- **It must take the whole ring:** the washer bears on the ring from the hole, or the washer's
  own hole where that's wider, to its outside, less a peaked bore's cut, by arithmetic
  (`seat_mm2`); and the part's flat faces in the seat's plane, facing out, cut to the ring by
  OpenCascade, must hold that (`bears_mm2`), or the washer overhangs its seat: a counterbore or a
  slot narrower than it, a chamfer, a seat too near an edge, or one that isn't flat and square to
  the bolt. Second method: the fine mesh's triangles in that plane cut to the ring with Shapely
  (`bears_by_mesh_mm2`). A round recess over the hole's end, about its axis and wider than it, is
  said as a counterbore (`counterbore_mm`), and whether the washer goes into it (`recess`).

What it leaves out: only flat faces stop the washer, so a curved or sloped face in its way, such
as a dome round the hole, isn't read as where it stops; and the head and the nut themselves,
which a seat that takes their washer takes.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

import numpy as np

from . import through
from .assembly import AXES, Assembly, Joint
from .fit_channel import SEATED, seat_by_mesh, seat_exact
from .report import NoAnswer, Report


def read_washers(
    assembly: Assembly,
    faces_of: Callable[[str], dict[str, Any]],
    report: Report,
    fails: list[str],
    apart: list[str],
) -> int:
    """Each washer of each through joint not in a channel, on its seat in each part that's
    there; how many washers were read."""
    saved: dict[str, Any] = {}
    here = {p.name for p in assembly.parts}
    for joint in assembly.joints:
        if joint.kind != "through" or joint.channel is not None:
            continue
        # A part that isn't there is another run's: its washer is read there, and this side
        # alone, up to the plane the two meet at (mqucifer/print-shop#450).
        if not washed(joint, here):
            continue
        faces = [faces_of(n) if n in here else None for n in joint.between]
        saved[joint.name] = [
            _bolt(joint, point, faces, report, fails, apart) for point in joint.at
        ]
    if saved:
        report.numbers["washers"] = saved
    return sum(len(bolt["ends"]) for bolts in saved.values() for bolt in bolts)


def washed(joint: Joint, here: Any) -> bool:
    """Whether a through joint not in a channel has a washer in a part that's `here`: under the
    head in the first, or under the nut in the second where it isn't in a pocket."""
    head, nut = joint.between
    return head in here or (nut in here and joint.pocket is None)


def _bolt(
    joint: Joint,
    point: tuple[float, float, float],
    faces: list[dict[str, Any] | None],
    report: Report,
    fails: list[str],
    apart: list[str],
) -> dict[str, Any]:
    assert joint.bolt is not None and joint.washer is not None
    spot = "(" + ", ".join(f"{v:g}" for v in point) + ")"
    what = f"the washers of the through joint {joint.name}'s bolt at {spot}"
    holes: list[dict[str, Any] | None] = []
    for name, found in zip(joint.between, faces, strict=True):
        if found is None:
            holes.append(None)
            continue
        hole = through.bore(found["cylinders"], point, found["planes"])
        if isinstance(hole, str):
            raise NoAnswer(
                f"the through joint {joint.name}'s bolt at {spot}: in {name}, {hole}. A "
                "through-bolt passes right through both parts, in a round or peaked hole in each"
            )
        holes.append(hole)
    way = through.way(holes, joint.meet)
    if isinstance(way, str):
        raise NoAnswer(f"the through joint {joint.name}'s bolt at {spot}: {way}")
    one: dict[str, Any] = {
        "at": list(point),
        "bolt": joint.bolt.name,
        "washer": joint.washer.name,
        "ends": [],
    }
    if None in holes and joint.meet is not None:
        one["alone"] = f"{joint.meet[0]}={joint.meet[1]:g}"
    wrong: list[str] = []
    for k, (name, found, seat) in enumerate(zip(joint.between, faces, holes, strict=True)):
        # Under a nut in a pocket there's no washer: the pocket holds the nut by its flats.
        if found is None or seat is None or (k == 1 and joint.pocket is not None):
            continue
        one["ends"].append(_end(joint, k, name, found, seat, way, report, wrong, apart, what))
    one["fits"] = not wrong
    if wrong:
        fails.append(f"{what}: " + "; and ".join(wrong))
    return one


def _end(
    joint: Joint,
    k: int,
    name: str,
    found: dict[str, Any],
    hole: dict[str, Any],
    way: dict[str, Any],
    report: Report,
    wrong: list[str],
    apart: list[str],
    what: str,
) -> dict[str, Any]:
    """One washer on its seat: where it stops, coming in along the bolt to the part's hole."""
    assert joint.washer is not None
    washer, end = joint.washer, "nut" if k else "head"
    axis = np.asarray(way["axis"], dtype=float)
    out = -axis if k == 0 else axis
    origin = np.asarray(hole["origin"], dtype=float)
    # The hole's far end: a seat there, or anywhere out from it, is the washer's.
    mouth = origin + (way["seats"][k] - float(origin @ axis)) * axis
    radius = float(hole["radius"])
    inner, outer = max(radius, washer.hole_mm / 2), washer.outer_mm / 2
    under = f"the washer {washer.name}, {washer.outer_mm:g} mm across, under the {end}"
    at = f"{what}, in {name}"
    row: dict[str, Any] = {
        "part": name,
        "end": end,
        "plane": plane_said(mouth, axis),
        "hole_mm": 2 * radius,
        "washer_mm": washer.outer_mm,
    }
    if inner >= outer - through.SAME:
        row["seated"] = False
        wrong.append(
            f"in {name}, the hole is {2 * radius:.3f} mm across, and {under} has nothing to "
            "bear on"
        )
        report.line(f"{at}: {under} has nothing to bear on round its {2 * radius:.3f} mm hole")
        return row
    centre, exact = stops(found, mouth, out, inner, outer)
    plane = row["plane"] = plane_said(centre, axis)
    short_of = float((centre - mouth) @ out) > 1e-3
    bored = counterbore(found["cylinders"], hole, way, k)
    recess = ""
    if bored is not None:
        row["counterbore_mm"] = bored
        recess = (
            f"short of the floor of a counterbore {bored:.3f} mm across, which it doesn't go into"
            if short_of
            else f"in a counterbore {bored:.3f} mm across"
        )
        row["recess"] = recess
        recess = f", {recess}"
    ring = math.pi * (outer**2 - inner**2)
    seat = ring - through.seat_cut(hole, inner, outer)
    by_mesh = seat_by_mesh(found["triangles"], centre, out, inner, outer)
    seated = exact >= SEATED * seat
    row.update(ring_mm2=ring, seat_mm2=seat, bears_mm2=exact, bears_by_mesh_mm2=by_mesh,
               seated=seated)  # fmt: skip
    cut = f" less the peak's cut, {seat:.2f}" if hole["peak"] is not None else ""
    report.line(
        f"{at}: {under} bears on {exact:.2f} mm² of its seat at {plane}{recess}, by the part's "
        f"own faces, where its ring is {ring:.2f} mm²{cut}"
    )
    report.second(
        f"{at}: {under}, by the fine mesh's triangles in its seat's plane at {plane} cut to the "
        f"ring: {by_mesh:.3f} mm², where its faces give {exact:.3f}"
    )
    if exact * SEATED > seat:
        apart.append(
            f"{at}: {under} bears on {exact:.3f} mm² by the part's faces, more than the "
            f"{seat:.3f} mm² its ring has"
        )
    elif (by_mesh >= SEATED * seat) != seated:
        apart.append(
            f"{at}: {under} sits on {exact:.3f} mm² of its seat at {plane} by its faces and "
            f"{by_mesh:.3f} by the mesh, either side of the {seat:.3f} mm² it needs"
        )
    elif not seated:
        widen = (
            f"Widen the counterbore to at least {washer.outer_mm:g} mm"
            if bored is not None and bored < washer.outer_mm - through.SAME
            else "Make the seat wider round the hole, or move the bolt"
        )
        wrong.append(
            f"in {name}, {under} has no flat face square to the bolt to sit on, at the hole's end "
            f"at {plane} or out from it: its seat isn't flat. Give the hole's end a flat seat "
            f"{washer.outer_mm:g} mm across or more"
            if exact <= 1e-6
            else f"in {name}, {under} sits on {exact:.2f} mm² of its seat at {plane}{recess}, "
            f"where it needs {seat:.2f}: {seat - exact:.2f} mm² short. The seat is narrower than "
            f"the washer, or isn't flat and square to the bolt there. {widen}"
        )
    return row


def stops(
    found: dict[str, Any], mouth: np.ndarray, out: np.ndarray, inner: float, outer: float
) -> tuple[np.ndarray, float]:
    """Where a washer stops, coming in along the bolt from outside the part toward its hole's
    end at `mouth`: the first flat face square to the bolt, facing `out`, at the hole's end or
    further out, that meets its ring, as the plane's middle on the axis and what of the ring it
    bears on there, by OpenCascade. So a chamfered mouth seats it on the face round the chamfer,
    and a counterbore or a slot narrower than it on its rim. Where no such face meets the ring,
    the hole's end, bearing on nothing."""
    levels = set()
    for plane in found["planes"]:
        normal = np.asarray(plane["normal"], dtype=float)
        level = float((np.asarray(plane["at"], dtype=float) - mouth) @ out)
        if float(normal @ out) > 1 - through.SQUARE and level >= -1e-3:
            levels.add(round(max(level, 0.0), 6))
    for level in sorted(levels, reverse=True):
        centre = mouth + level * out
        bears = seat_exact(found, centre, out, inner, outer)
        if bears > 1e-6:
            return centre, bears
    return mouth, 0.0


def counterbore(
    cylinders: list[dict[str, Any]], hole: dict[str, Any], way: dict[str, Any], k: int
) -> float | None:
    """The diameter of the narrowest round recess over a hole's seat: a round face about the
    hole's axis, wider than it, that runs out of the part from the seat's level. None where
    there's none."""
    axis = np.asarray(way["axis"], dtype=float)
    origin = np.asarray(hole["origin"], dtype=float)
    seat = way["seats"][k]
    found = []
    for one in cylinders:
        if not one["hole"] or one["radius"] <= hole["radius"] + through.SAME:
            continue
        theirs = np.asarray(one["axis"], dtype=float)
        if abs(abs(float(theirs @ axis)) - 1) > through.SQUARE:
            continue
        off = np.asarray(one["origin"], dtype=float) - origin
        if float(np.linalg.norm(off - (off @ axis) * axis)) > through.ON_AXIS:
            continue
        same = float(theirs @ axis) > 0
        low, high = (one["low"], one["high"]) if same else (-one["high"], -one["low"])
        # The head's seat faces back along the bolt, and the nut's on along it.
        if abs((high if k == 0 else low) - seat) <= 1e-3:
            found.append(2 * float(one["radius"]))
    return min(found, default=None)


def plane_said(centre: Any, axis: Any) -> str:
    """A seat's plane: `z=8` where it's square to an axis of the assembly's."""
    way = np.asarray(axis, dtype=float)
    for i, name in enumerate(AXES):
        if abs(abs(float(way[i])) - 1) <= through.SQUARE:
            return f"{name}={round(float(centre[i]), 6) + 0.0:g}"
    return "the plane square to the bolt through (" + ", ".join(
        f"{round(float(c), 3) + 0.0:g}" for c in centre
    ) + ")"
