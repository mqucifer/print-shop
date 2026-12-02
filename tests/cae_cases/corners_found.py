"""Each planted part's inside corners as the corner rule reads them from its B-rep
(`bench/corners.py`, mqucifer/print-shop#407 and mqucifer/print-shop#449), as JSON on the last
line: for each, its sharp concave edges, and its fillets under `CORNER_RADIUS_MM` with each
radius, and each one's reach. Besides the fixtures, shapes of its own (the cold review of
mqucifer/print-shop#449): a hole 1.6 mm round whose face is three of 120°, an obround slot whose
ends are each two quarters, and a counterbore; and whether the slotted bar's floor's middle and
the counterbore's bearing ring are within any corner's reach. Run in the bench's second image,
from the folder `make_fixtures.py` made."""

from __future__ import annotations

import importlib
import json
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, "/opt/bench")
sys.path.append("/opt/conda/lib")

import FreeCAD as App  # noqa: E402 - before Part
import Part  # noqa: E402

corners: Any = importlib.import_module("bench.corners")

NAMES = ("beam", "slotted", "slotted-round", "stepped", "stepped-round-1", "stepped-round-2.9",
         "stepped-round-3")


def arcs(centre: tuple[float, float], radius: float, starts: list[float], turn: float) -> Any:
    """Arcs of a circle round `centre` in z = 0, each from one of `starts` turning `turn`, in
    degrees."""
    found = []
    for start in starts:
        a, b = math.radians(start), math.radians(start + turn)
        middle = (a + b) / 2
        found.append(Part.Arc(*(App.Vector(centre[0] + radius * math.cos(x),
                                           centre[1] + radius * math.sin(x), 0)
                                for x in (a, middle, b))).toShape())
    return found


def through(outline: list[Any], tall: float = 10.0) -> Any:
    """A block 20 x 20 x `tall` with `outline`, a closed wire in z = 0, cut through it."""
    cutter = Part.Face(Part.Wire(Part.__sortEdges__(outline))).extrude(App.Vector(0, 0, tall + 2))
    cutter.translate(App.Vector(0, 0, -1))
    return Part.makeBox(20, 20, tall).cut(cutter)


def split_hole() -> Any:
    """A hole 1.6 mm round, its face three of 120°."""
    return through(arcs((10, 10), 1.6, [0, 120, 240], 120))


def obround() -> Any:
    """A slot 1.5 mm round at each end, 6 mm between their centres, each end two quarters."""
    r, low, high = 1.5, 7.0, 13.0
    sides = [Part.makeLine(App.Vector(low, 10 - r, 0), App.Vector(high, 10 - r, 0)),
             Part.makeLine(App.Vector(high, 10 + r, 0), App.Vector(low, 10 + r, 0))]
    return through([*sides, *arcs((high, 10), r, [-90, 0], 90), *arcs((low, 10), r, [90, 180], 90)])


def counterbore() -> Any:
    """A hole 2 mm round through a block 10 tall, counterbored 4 mm round and 3 deep from its
    top: its floor a ring 2 mm wide, its edge with the counterbore's wall a sharp inside
    corner."""
    block = Part.makeBox(20, 20, 10)
    block = block.cut(Part.makeCylinder(2, 12, App.Vector(10, 10, -1)))
    return block.cut(Part.makeCylinder(4, 4, App.Vector(10, 10, 7)))


def read(solid: Any) -> dict[str, Any]:
    sharp = corners.sharp_concave(solid)
    rounded = corners.small_fillets(solid)
    return {"sharp": [c.plain() for c in sharp],
            "radii": sorted({round(c.radius_mm, 3) for c in rounded}),
            "rounded_turns": sorted({round(c.turn_deg) for c in rounded}),
            "rounded_lines": len(rounded),
            "reaches": sorted({round(c.reach_mm, 3) for c in [*sharp, *rounded]}),
            "cylinder_turns": sorted(round(math.degrees(f.ParameterRange[1]
                                                        - f.ParameterRange[0]))
                                     for f in solid.Faces if isinstance(f.Surface, Part.Cylinder))}


found: dict[str, Any] = {}
solids = {name: Part.read(str(Path("load") / f"{name}.step")).Solids[0] for name in NAMES}
solids.update({"split-hole": split_hole(), "obround": obround(), "counterbore": counterbore()})
for name, solid in solids.items():
    found[name] = read(solid)
# The slotted bar's floor's middle, between its two corners, and the counterbore's ring.
floor = corners.inside_corners(solids["slotted"])
found["slot_floor_middle_within"] = bool(corners.within(np.array([[60.0, 10, 8]]), floor)[0])
found["slot_floor_by_corner_within"] = bool(corners.within(np.array([[58.5, 10, 8]]), floor)[0])
ring = corners.inside_corners(solids["counterbore"])
found["counterbore_ring_within"] = bool(corners.within(np.array([[13.0, 10, 7]]), ring)[0])
print(json.dumps(found))
