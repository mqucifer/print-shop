"""The planted part `measure` is read on (mqucifer/print-shop#478), written as `measured.step`: a
plate 40 x 20 x 10 mm, a slot 4 mm wide and 6 deep along y from x 18 to 22, so its floor is 4 mm
thick; the slot's inside corner at x 18 sharp, and at x 22 rounded 1 mm; the outside edge along y
at x 40, z 10 rounded 3 mm; and a hole 1.5 mm in radius through it at (5, 15). And `scooped.step`
(the cold review of mqucifer/print-shop#479): a plate 40 x 20 x 10 mm from x 100, with a scoop
across its top along y, a cylinder 2 mm in radius on the axis at x 120, z 11, so 1 mm deep and
meeting the top at an angle, never tangent: concave, rounded under 3 mm and less than half a turn,
but no fillet `corners.small_fillets` reads. Run in the bench's second image."""

from __future__ import annotations

import sys

sys.path.append("/opt/conda/lib")

import FreeCAD as App  # noqa: E402 - before Part
import Part  # noqa: E402


def along_y(shape: Part.Shape, x: float, z: float) -> Part.Edge:
    """The straight edge along y at (x, z)."""
    for edge in shape.Edges:
        ends = [v.Point for v in edge.Vertexes]
        if len(ends) == 2 and all(abs(p.x - x) < 1e-6 and abs(p.z - z) < 1e-6 for p in ends) \
                and abs(ends[0].y - ends[1].y) > 1.0:
            return edge
    raise SystemExit(f"no edge along y at x={x}, z={z}")


def main() -> None:
    plate = Part.makeBox(40, 20, 10)
    slot = Part.makeBox(4, 20, 6, App.Vector(18, 0, 4))
    shape = plate.cut(slot).removeSplitter()
    shape = shape.makeFillet(1.0, [along_y(shape, 22, 4)])
    shape = shape.makeFillet(3.0, [along_y(shape, 40, 10)])
    shape = shape.cut(Part.makeCylinder(1.5, 10, App.Vector(5, 15, 0))).removeSplitter()
    solid = shape.Solids[0]
    solid.exportStep("measured.step")
    print(f"measured.step: {solid.Volume:.3f} mm3, {len(solid.Faces)} faces")
    scoop = Part.makeCylinder(2.0, 20, App.Vector(120, 0, 11), App.Vector(0, 1, 0))
    scooped = Part.makeBox(40, 20, 10, App.Vector(100, 0, 0)).cut(scoop).removeSplitter()
    scooped.Solids[0].exportStep("scooped.step")
    print(f"scooped.step: {scooped.Volume:.3f} mm3, {len(scooped.Faces)} faces")


if __name__ == "__main__":
    main()
