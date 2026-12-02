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

And a plate of many faces, x 0 to 150, y 0 to 130, 3 thick, with 625 holes 2 mm across on a
5 mm grid from x 5 and y 5 to 125, and a boss 10 mm across and 5 tall at x 140, y 65:

- `plate.step`: as approved.
- `plate-widened.step`: the hole at x 5, y 5 widened to 2.4 mm, inside its region, and nothing
  else.
- `plate-filleted.step`: that, and a 0.3 mm fillet round the boss's top edge, outside the region:
  a few hundredths of a mm³, on a part of over 600 faces.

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


def plate(first_hole: float, fillet: float = 0.0) -> cq.Workplane:
    points = [(5.0 + 5 * i, 5.0 + 5 * j) for i in range(25) for j in range(25)]
    made = cq.Workplane("XY").box(150, 130, 3, centered=False)
    holes = [cq.Solid.makeCylinder(1.0, 3, V(x, y, 0), V(0, 0, 1)) for x, y in points[1:]]
    first = cq.Solid.makeCylinder(first_hole / 2, 3, V(*points[0], 0), V(0, 0, 1))
    whole = made.val().cut(cq.Compound.makeCompound([first, *holes]))
    boss = cq.Workplane("XY").circle(5).extrude(5)
    if fillet:
        boss = boss.faces(">Z").edges().fillet(fillet)
    return cq.Workplane().add(whole.fuse(boss.translate((140, 65, 3)).val()))


for name, first_hole, fillet in (("plate", 2.0, 0.0), ("plate-widened", 2.4, 0.0),
                                 ("plate-filleted", 2.4, 0.3)):  # fmt: skip
    cq.exporters.export(plate(first_hole, fillet), f"{name}.step")
