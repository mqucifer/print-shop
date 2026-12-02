"""An approved part against its tweak, outside the regions the tweak may change, inside the
container, for the harness (mqucifer/print-shop#451).

A tweak changes an approved part in named regions only: a slot widened for a washer, a hole moved
a millimetre. At `done` the harness holds the rest to what was approved, by two readings of each
file that changed, its approved copy against the clean run's, both taken outside every region:

- **By volume.** OCCT's `cut` of each from the other: what the approved part had there and the
  tweak hasn't (`removed`), and what the tweak has that it hadn't (`added`), each with its box,
  so a difference is said where it is. Their `common` too, and each one's volume outside.
- **By surface points.** Points on each one's faces outside the regions, its triangulation's
  nodes, which OCCT puts on the surface itself, each read for its distance to the other's
  surface. A face moved where no volume changes, or a sliver under the volume's noise, is a point
  off.

Each region is read too: each one's volume inside it before and after, and what was removed and
added there, which the stop for approval says. Each file's box and volume, for the harness to
judge what a stop's views showed.

One JSON argument, `{"files": [{"name", "before", "after", "regions": [{"name", "box"}]}],
"answer": FILE}`, a region's box `[[x0, y0, z0], [x1, y1, z1]]` in the file's own frame. Answered
as `answers.say` answers. A file that isn't a B-rep, an STL, is said as unread.
"""

from __future__ import annotations

import json
import sys
import time
from typing import Any

from . import answers

MARK = "ROUNDS_REGIONS "
#: The most surface points read each way, a file: every face gives one first, then evenly over
#: the rest.
POINTS = 600
#: A point this near a region's box, in mm, is the region's: its face may end there.
EDGE_MM = 1e-3
#: The triangulation the points are taken from: its nodes lie on the surface whatever it is.
DEFLECTION_MM = 0.5
#: The most points said off each way, a file.
SAID_POINTS = 5


def _solid_box(low: list[float], high: list[float]) -> Any:
    import cadquery as cq

    size = [h - lo for lo, h in zip(low, high, strict=True)]
    return cq.Solid.makeBox(size[0], size[1], size[2], cq.Vector(*low))


def _volume(shape: Any) -> float:
    return float(shape.Volume()) if shape is not None else 0.0


def _box(shape: Any) -> list[list[float]] | None:
    """A shape's tightest box, by its geometry, or None where it has no volume to have one."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    if shape is None or not shape.Solids() or _volume(shape) <= 0:
        return None
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape.wrapped, box, False, False)
    x0, y0, z0, x1, y1, z1 = box.Get()
    return [[round(x0, 4), round(y0, 4), round(z0, 4)], [round(x1, 4), round(y1, 4), round(z1, 4)]]


def _union(boxes: list[Any]) -> Any:
    whole = boxes[0]
    for one in boxes[1:]:
        whole = whole.fuse(one)
    return whole


def _in_any(point: tuple[float, float, float], regions: list[dict[str, Any]]) -> bool:
    for region in regions:
        low, high = region["box"]
        spans = zip(point, low, high, strict=True)
        if all(lo - EDGE_MM <= v <= hi + EDGE_MM for v, lo, hi in spans):
            return True
    return False


def _on_face(face: Any) -> list[tuple[float, float, float]]:
    """Points on one face: its triangulation's nodes, and the surface itself at each triangle's
    middle in the face's own parameters, so a flat face is read inside as well as at its edges.
    Each is on the surface, as OCCT evaluates it, never on a chord."""
    from OCP.BRep import BRep_Tool
    from OCP.TopLoc import TopLoc_Location

    location = TopLoc_Location()
    mesh = BRep_Tool.Triangulation_s(face.wrapped, location)
    if mesh is None:
        return []
    moved = location.Transformation()
    found = []
    for i in range(1, mesh.NbNodes() + 1):
        at = mesh.Node(i).Transformed(moved)
        found.append((at.X(), at.Y(), at.Z()))
    if mesh.HasUVNodes():
        surface = BRep_Tool.Surface_s(face.wrapped)
        for k in range(1, mesh.NbTriangles() + 1):
            a, b, c = mesh.Triangle(k).Get()
            uv = [mesh.UVNode(i) for i in (a, b, c)]
            u = sum(p.X() for p in uv) / 3
            v = sum(p.Y() for p in uv) / 3
            at = surface.Value(u, v).Transformed(moved)
            found.append((at.X(), at.Y(), at.Z()))
    return found


def _nodes(shape: Any, regions: list[dict[str, Any]]) -> list[tuple[float, float, float]]:
    """Points on a shape's faces outside every region: one from each face first, then evenly
    over the rest, up to `POINTS`."""
    from OCP.BRepMesh import BRepMesh_IncrementalMesh

    BRepMesh_IncrementalMesh(shape.wrapped, DEFLECTION_MM, False, 0.5, True)
    first: list[tuple[float, float, float]] = []
    rest: list[tuple[float, float, float]] = []
    for face in shape.Faces():
        outside = [point for point in _on_face(face) if not _in_any(point, regions)]
        if outside:
            first.append(outside[len(outside) // 2])
            rest += outside
    if len(first) >= POINTS:
        step = len(first) / POINTS
        return [first[int(k * step)] for k in range(POINTS)]
    room = POINTS - len(first)
    if len(rest) <= room:
        return first + rest
    step = len(rest) / room
    return first + [rest[int(k * step)] for k in range(room)]


def _off(points: list[tuple[float, float, float]], other: Any) -> tuple[list[dict[str, Any]], int]:
    """Each point farther than `EDGE_MM` from the other shape's surface, the farthest first, and
    how many were read."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.gp import gp_Pnt

    reader = BRepExtrema_DistShapeShape()
    reader.LoadS2(other.wrapped)
    found: list[tuple[float, list[float]]] = []
    for point in points:
        reader.LoadS1(BRepBuilderAPI_MakeVertex(gp_Pnt(*point)).Vertex())
        reader.Perform()
        # One that can't be read is taken as off, the farthest of all.
        distance = float(reader.Value()) if reader.IsDone() else float("inf")
        if distance > EDGE_MM:
            found.append((distance, [round(v, 4) for v in point]))
    found.sort(key=lambda one: -one[0])
    said = [
        {"at": at, "mm": round(distance, 4) if distance != float("inf") else None}
        for distance, at in found
    ]
    return said, len(points)


def compare(before_name: str, after_name: str, regions: list[dict[str, Any]]) -> dict[str, Any]:
    """One file's approved copy against its tweak, outside and inside the regions."""
    from .shapes import NoAnswer, load

    try:
        before, after = load(before_name), load(after_name)
    except (NoAnswer, OSError, ValueError) as exc:
        return {"unread": str(exc)[:400]}
    if not before.is_brep or not after.is_brep:
        return {
            "unread": "it isn't a B-rep: an STL's triangles can't be cut and read as the "
            "approved part's faces"
        }
    was, now = before.shape, after.shape
    boxes = [_solid_box(*r["box"]) for r in regions]
    # A file no region reaches is held whole.
    was_out, now_out = (was.cut(_union(boxes)), now.cut(_union(boxes))) if boxes else (was, now)
    removed, added, common = was_out.cut(now_out), now_out.cut(was_out), was_out.intersect(now_out)
    off_now, read_was = _off(_nodes(was, regions), now)
    off_was, read_now = _off(_nodes(now, regions), was)
    inside = []
    for region, box in zip(regions, boxes, strict=True):
        was_in, now_in = was.intersect(box), now.intersect(box)
        inside.append(
            {
                "name": region["name"],
                "before_mm3": round(_volume(was_in), 4),
                "after_mm3": round(_volume(now_in), 4),
                "removed_mm3": round(_volume(was_in.cut(now_in)), 4),
                "added_mm3": round(_volume(now_in.cut(was_in)), 4),
            }
        )
    return {
        "volume_mm3": round(_volume(was), 4),
        "volume_after_mm3": round(_volume(now), 4),
        "box": _box(was),
        "outside": {
            "before_mm3": round(_volume(was_out), 4),
            "after_mm3": round(_volume(now_out), 4),
            "common_mm3": round(_volume(common), 4),
            "removed_mm3": round(_volume(removed), 6),
            "removed_at": _box(removed),
            "added_mm3": round(_volume(added), 6),
            "added_at": _box(added),
        },
        "points": {
            "read_before": read_was,
            "read_after": read_now,
            "off_after": len(off_now),
            "off_before": len(off_was),
            "approved_off_tweak": off_now[:SAID_POINTS],
            "tweak_off_approved": off_was[:SAID_POINTS],
            "within_mm": EDGE_MM,
        },
        "regions": inside,
    }


def main(argv: list[str] | None = None) -> None:
    began = time.monotonic()
    request = json.loads((sys.argv[1:] if argv is None else argv)[0])
    found: dict[str, Any] = {}
    for one in request["files"]:
        found[one["name"]] = compare(one["before"], one["after"], one["regions"])
    answer = {"files": found, "seconds": round(time.monotonic() - began, 2)}
    answers.say(MARK, answer, request)
