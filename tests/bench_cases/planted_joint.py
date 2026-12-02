"""The halves of a made-up panel whose centre join a skeleton gives washers at both ends
(mqucifer/print-shop#450), run in the bench image by `tests/test_joints.py`.

`left` and `right` are `make_fixtures.channels`' halves: x 0 to 20 and 20 to 40, each 30 wide and
20 tall, meeting at x 20, joined by one M5 bolt in a drop-in channel 5.5 mm across round the axis
through (y 15, z 10), open toward +z, from the head's wall at x 12 to the nut's at x 28. Behind
the nut's wall `right` has a slot open at the top, 8 long, from z 3, for the nut. Its width is
the point:

- `right-bare.step`: 8.3 mm across, y 10.85 to 19.15. An M5 nut is 8 mm across its flats, so it
  fits a bare nut with 0.15 mm a side; the skeleton's M5 washer is 10 mm across, and doesn't.
- `right-washer.step`: the same slot widened to 10.6 mm, y 9.7 to 20.3: the washer's 10 mm with
  0.3 mm a side.

And a pocket joint whose head's washer sits in a counterbore (mqucifer/print-shop#457): `foot`, a
plate 40 x 40 x 8 with a 5.5 mm hole through it at (x 20, y 20) and a counterbore 3 mm deep on its
underside, under the head; and `post`, a plate 40 x 40 x 12 on it, with the same hole and a hex
pocket 8.4 mm across and 4 mm deep in its top for the nut, 0.2 mm a side over its 8 mm flats:

- `foot-narrow.step`: the counterbore 9.0 mm across, which takes an M5 hex head, at most 8.79
  across its corners, and not its 10 mm washer.
- `foot-wide.step`: widened to 10.6 mm.

Each is written into the folder it's run in, under `references/`, as a run is given them.
"""

from __future__ import annotations

from pathlib import Path

import cadquery as cq

solid, V = cq.Solid.makeBox, cq.Vector
u = cq.Solid.makeCylinder(2.75, 20, V(10, 15, 10), V(1, 0, 0)).fuse(
    solid(20, 5.5, 11, V(10, 12.25, 10))
)
left = solid(20, 30, 20).cut(solid(8, 16, 18, V(4, 7, 3))).cut(u)
out = Path("references")
out.mkdir(exist_ok=True)
cq.exporters.export(cq.Workplane().add(left), str(out / "left.step"))
for name, width in (("right-bare", 8.3), ("right-washer", 10.6)):
    slot = solid(8, width, 18, V(28, 15 - width / 2, 3))
    right = solid(20, 30, 20, V(20, 0, 0)).cut(slot).cut(u)
    cq.exporters.export(cq.Workplane().add(right), str(out / f"{name}.step"))


def holed(thick: float) -> cq.Solid:
    return solid(40, 40, thick).cut(cq.Solid.makeCylinder(2.75, thick, V(20, 20, 0)))


for name, across in (("foot-narrow", 9.0), ("foot-wide", 10.6)):
    foot = holed(8).cut(cq.Solid.makeCylinder(across / 2, 3, V(20, 20, 0)))
    cq.exporters.export(cq.Workplane().add(foot), str(out / f"{name}.step"))
pocket = cq.Workplane("XY").polygon(6, 8.4, circumscribed=True).extrude(4).translate((20, 20, 8))
post = cq.Workplane().add(holed(12)).cut(pocket)
cq.exporters.export(post, str(out / "post.step"))
