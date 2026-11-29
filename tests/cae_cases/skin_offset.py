"""OCCT's inward offset of the planted extruded outlines (mqucifer/print-shop#363, the
operator's (a1)): each outline extruded 10 mm, offset 1 mm in with its faces' planes
intersected, and the skin it leaves, the solid less the offset, printed as JSON by name, for
`tests/test_wedges.py`'s outlines held to it."""

import json
import math
import sys

sys.path.append("/opt/conda/lib")

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

OUTLINES = {
    "acute": [(0.0, 0.0), (20.0, 0.0), (20.0, 20.0 / math.sqrt(3))],
    "obtuse": [(10 + 10 * math.cos(k * math.pi / 3), 10 + 10 * math.sin(k * math.pi / 3))
               for k in range(6)],
    "concave": [(0.0, 0.0), (20.0, 0.0), (20.0, 8.0), (8.0, 8.0), (8.0, 20.0), (0.0, 20.0)],
}

found = {}
for name, outline in OUTLINES.items():
    ring = [App.Vector(x, y, 0) for x, y in outline]
    solid = Part.Face(Part.makePolygon([*ring, ring[0]])).extrude(App.Vector(0, 0, 10.0))
    # Join 2: the faces' planes intersected, as a mitre.
    inner = solid.makeOffsetShape(-1.0, 1e-7, join=2)
    found[name] = {"solid_mm3": solid.Volume, "skin_mm3": solid.Volume - abs(inner.Volume)}
print(json.dumps(found))
