"""OCCT's 2D offset crashing on a planted section (mqucifer/print-shop#490), in the bench's
second image. Prints one JSON object.

The planted section is made here, from numbers: a rounded outline of B-spline edges with a
B-spline hole near one side, as a section of a curved part with a bore through it would be.
OCCT 7.9.3's 2D offset of it in by 2 walls faults inside `BRepMAT2d_BisectingLocus`, which
FreeCAD's guard catches and gives back as an exception.

- `guard`: the planted section offset in once by FreeCAD itself: what it said, and whether
  SIGSEGV was left blocked in the thread; then `as_printed.unblock_faults`, and whether it's
  blocked after.
- `twice`: the planted section as a prism, its layers along z, and two of its layers' cores
  read in one process (`as_printed.layer_core`), each of which crashes OCCT's 2D offset: the
  first is caught and the second isn't asked of OCCT at all, each layer read as GEOS's polygons.
  With `--fault` the process then faults for real, as a later crash would: faulthandler says its
  stack, as SIGSEGV is no longer blocked.
- `walls`: a planted section OCCT's 2D offset holds, the same outline without its hole, offset
  in by 2 and 4 walls both ways: OCCT's, GEOS's polygon as it is, and GEOS's polygon erring to
  the larger core (`as_printed._geos_offset`); each one's area, and the mean gap between its
  walls and OCCT's, the difference in area over the outline's length, in mm, more than naught
  where GEOS's walls are thicker.
"""

from __future__ import annotations

import importlib
import json
import signal
import sys
from typing import Any

sys.path.insert(0, "/opt/bench")
sys.path.append("/opt/conda/lib")

import FreeCAD as App  # noqa: E402 - before Part, which stops the process loaded first
import Part  # noqa: E402

# The image's own mount of the bench, not this package: mypy can't see it.
as_printed: Any = importlib.import_module("bench.as_printed")
WALLS = as_printed.wall_thickness(2, 0.45, 0.2)
V = App.Vector

#: The planted section's outline: three B-spline edges, each drawn through its four points, in
#: mm, meeting at sharp corners; and its hole, one periodic B-spline drawn through its points
#: and split at its parameters into edges, about 10 mm across, off the outline's middle. Found
#: among made-up sections, not taken from any part: its offset in faults at every wall count
#: from 1 to 10, its numbers given to 0.01 mm or to 3 digits.
OUTLINE = [[(0.13, 18.71), (-12.48, 19.45), (-19.22, 8.96), (-19.02, -4.29)],
           [(-19.02, -4.29), (-17.3, -8.38), (-14.71, -11.99), (-11.86, -15.52)],
           [(-11.86, -15.52), (11.57, -16.82), (19.34, 4.07), (0.13, 18.71)]]
HOLE = [(5.23, 0.3), (4.78, 4.22), (2.83, 5.34), (0.29, 5.89), (-2.29, 5.42), (-3.81, 3.01),
        (-4.77, 0.3), (-4.3, -3.7), (-2.08, -4.4), (0.29, -5.51), (3.81, -5.01), (5.02, -4.22)]
HOLE_SPLITS = [10.04, 13.26, 29.88]


def _curve(points: list[tuple[float, float]], z: float, periodic: bool = False) -> Any:
    curve = Part.BSplineCurve()
    curve.interpolate([V(x, y, z) for x, y in points], PeriodicFlag=periodic)
    return curve


def section(z: float = 0.0, hole: bool = True) -> Any:
    """The planted section, in the plane at `z`; without its hole, a section OCCT offsets."""
    outer = Part.Wire([_curve(points, z).toShape() for points in OUTLINE])
    if not hole:
        return Part.Face(outer)
    curve = _curve(HOLE, z, periodic=True)
    bounds = [curve.FirstParameter, *HOLE_SPLITS, curve.LastParameter]
    inner = Part.Wire([curve.toShape(a, b) for a, b in zip(bounds[:-1], bounds[1:], strict=True)])
    return Part.makeFace([outer, inner], "Part::FaceMakerBullseye").Faces[0]


def blocked() -> bool:
    return signal.SIGSEGV in signal.pthread_sigmask(signal.SIG_BLOCK, [])


def guard() -> dict[str, Any]:
    found: dict[str, Any] = {"blocked_before": blocked()}
    try:
        section().makeOffset2D(-WALLS, 0, False, False, False)
        found["said"] = None
    except Exception as exc:  # noqa: BLE001 - what FreeCAD's guard says is the reading
        found["said"] = str(exc)
    found["blocked_after"] = blocked()
    found["unblocked"] = as_printed.unblock_faults()
    found["blocked_then"] = blocked()
    return found


def twice(fault: bool) -> dict[str, Any]:
    prism = section().extrude(V(0, 0, 20))
    layers = []
    for at in (5.1, 10.1):
        got = as_printed.layer_core(prism, 2, at, WALLS, 1.0, 0.6, 1.0,
                                    as_printed.open_radius(0.45, 0.2), 0.0)
        layers.append(None if got is None or got[0] is None else float(got[0].Area))
    found = {"core_mm2": layers, "crashed": as_printed.OFFSETS.crashed,
             "by_polygon": as_printed.OFFSETS.by_polygon, "blocked": blocked(),
             "section_mm2": float(section().Area)}
    if fault:
        print(json.dumps(found), flush=True)
        import ctypes

        ctypes.string_at(0)
    return found


def walls() -> dict[str, Any]:
    import shapely

    face = section(hole=False)
    outline = float(face.OuterWire.Length)
    found: dict[str, Any] = {"outline_mm": outline, "section_mm2": float(face.Area)}
    for count in (2, 4):
        by = -as_printed.wall_thickness(count, 0.45, 0.2)
        occt = Part.makeCompound(as_printed._offset_2d(face, by, 2))
        # OCCT's core read as a polygon too, `POLYGON` from its curves at most.
        theirs = as_printed._flat(occt, 2)
        raw = as_printed._flat(face, 2).buffer(by, quad_segs=as_printed.slices.QUAD)
        safe = as_printed._flat(Part.makeCompound(as_printed._geos_offset(face, by, 2, True)), 2)
        found[f"walls_{count}"] = {
            "occt_mm2": float(occt.Area), "raw_mm2": float(raw.area),
            "safe_mm2": float(safe.area),
            # The mean gap between GEOS's walls and OCCT's, over the outline: more than naught
            # where GEOS's walls are thicker, its core smaller.
            "raw_thicker_mm": (occt.Area - raw.area) / outline,
            "safe_thicker_mm": (occt.Area - safe.area) / outline,
            # OCCT's core that GEOS's leaves out: none, where GEOS's walls are nowhere thicker.
            "raw_leaves_mm2": float(theirs.difference(raw).area),
            "safe_leaves_mm2": float(theirs.difference(safe).area),
            "raw_farthest_mm": float(shapely.hausdorff_distance(raw.boundary, theirs.boundary)),
            "safe_farthest_mm": float(shapely.hausdorff_distance(safe.boundary,
                                                                 theirs.boundary)),
            "error_mm": as_printed.polygon_error(by),
            "crashed": as_printed.OFFSETS.crashed,
        }
    return found


def part() -> dict[str, Any]:
    """The planted section as a prism 10 mm tall, printed at 2 walls and 20% grid, its layers
    along z, held on its bed face, as `crash/part.step` and `crash/printed.json`; and whether
    its section read back from the file still crashes OCCT's 2D offset."""
    from pathlib import Path

    out = Path("crash")
    out.mkdir(exist_ok=True)
    section().extrude(V(0, 0, 10)).exportStep(str(out / "part.step"))
    settings = {"line_width": 0.45, "top": 5, "bottom": 3, "pattern": "grid",
                "infill_angle": 0, "layer_height": 0.2, "up": "+z", "walls": 2, "infill": 20}
    row = {"name": "planted", "file": "part.step", "layers": "z", "print": settings}
    (out / "printed.json").write_text(json.dumps({
        "parts": [row], "joints": [], "held": [{"plane": "z=0", "how": "fixed"}]}))
    read = Part.read(str(out / "part.step")).Solids[0]
    face = Part.makeFace(read.slice(V(0, 0, 1), 5.1), "Part::FaceMakerBullseye").Faces[0]
    try:
        face.makeOffset2D(-WALLS, 0, False, False, False)
        said = None
    except Exception as exc:  # noqa: BLE001 - what FreeCAD's guard says is the reading
        said = str(exc)
    as_printed.unblock_faults()
    return {"said": said, "volume_mm3": float(read.Volume)}


def main() -> None:
    mode = sys.argv[1]
    if mode == "guard":
        found = guard()
    elif mode == "twice":
        found = twice("--fault" in sys.argv)
    elif mode == "part":
        found = part()
    else:
        found = walls()
    print(json.dumps(found), flush=True)


if __name__ == "__main__":
    main()
