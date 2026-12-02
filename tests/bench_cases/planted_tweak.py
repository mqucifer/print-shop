"""An approved block and its tweaks (mqucifer/print-shop#451), run in the bench image by
`tests/test_tweaks.py`.

The block is x 0 to 40, y 0 to 30, z 0 to 20, with a slot open at the top for a nut, x 28 to 36,
from z 3, centred on y 15, and a hole 3 mm across straight through it at x 8, y 8. The slot's
width is the point, as in `planted_joint.py`:

- `approved.step`: the slot 8.3 mm across, for a bare M5 nut.
- `widened.step`: the slot widened to 10.6 mm, for its washer, and nothing else.
- `moved.step`: the slot widened, and the hole moved 1 mm along y, outside the slot's region.
- `again.step`: the approved block built the other way round, its hole cut before its slot:
  other bytes, the same geometry.

Each is written into the folder it's run in.
"""

from __future__ import annotations

import cadquery as cq

solid, V = cq.Solid.makeBox, cq.Vector


def block(width: float, hole_y: float, hole_first: bool = False) -> cq.Workplane:
    slot = solid(8, width, 18, V(28, 15 - width / 2, 3))
    hole = cq.Solid.makeCylinder(1.5, 20, V(8, hole_y, 0), V(0, 0, 1))
    whole = solid(40, 30, 20)
    made = whole.cut(hole).cut(slot) if hole_first else whole.cut(slot).cut(hole)
    return cq.Workplane().add(made)


for name, width, hole_y in (("approved", 8.3, 8), ("widened", 10.6, 8), ("moved", 10.6, 9)):
    cq.exporters.export(block(width, hole_y), f"{name}.step")
cq.exporters.export(block(8.3, 8, hole_first=True), "again.step")
