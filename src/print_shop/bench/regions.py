"""An approved part against its tweak, outside the regions the tweak may change, inside the
container, for the harness (mqucifer/print-shop#451).

A tweak changes an approved part in named regions only: a slot widened for a washer, a hole moved
a millimetre. At `done` the harness holds the rest to what was approved, by three readings of each
file that changed, its approved copy against the clean run's, both cut by the regions so only
what's outside them is read:

- **By volume.** OCCT's `cut` of each from the other: what the approved part had there and the
  tweak hasn't (`removed`), and what the tweak has that it hadn't (`added`), each with its box,
  so a difference is said where it is, and their `common`. The harness holds each to
  `VOLUME_MM3`, a figure of its own and never a share of the part, which would rise with its
  size.
- **Face by face.** Every face of each, its kind, area, centre and box, matched with one of the
  other's of the same kind, each figure to `FACE_MM` and `AREA_MM2`. A face that finds no match,
  a fillet added or a hole moved, is said with where it is.
- **By points on every face and edge.** Each face's triangulation's nodes, which OCCT puts on the
  surface itself, the surface at each triangle's middle, and `EDGE_POINTS` along each of its
  edges, each read for its distance to its matched face. None is left out, however many faces.

Each region is read too: each one's volume inside it before and after, what was removed and added
there, and from which of the render's views any of its surface faces the camera unhidden by the
file itself, before or after (`visible`), as a ray from each point toward the view's camera. A
pick whose whole views drew a region it can see is asked again.

`{"measure": [{"name", "file", "regions"}]}` reads each approved file's volume and each region's
share of it instead, for a tweak's start.

One JSON argument, `{"files": [{"name", "before", "after", "regions": [{"name", "box"}]}],
"answer": FILE}`, a region's box `[[x0, y0, z0], [x1, y1, z1]]` in the file's own frame. Answered
as `answers.say` answers. A file that isn't a B-rep, an STL, is said as unread. Standard library
only at the top: the harness reads the figures below outside the image.
"""

from __future__ import annotations

import json
import sys
import time
from typing import Any

from . import answers

MARK = "ROUNDS_REGIONS "
#: Volume removed or added outside the regions that counts as a change, in mm³: the bench's own
#: least volume (`shapes.VOLUME_FLOOR`), a cube 0.1 mm a side. Two booleans of the same geometry
#: leave none.
VOLUME_MM3 = 1e-3
#: How far a point may lie off its matched face, and a face's centre and box off its match's, in
#: mm; and how far two matched faces' areas may differ, in mm².
POINT_MM = 1e-3
FACE_MM = 1e-3
AREA_MM2 = 1e-3
#: Points read along each edge of a face, its ends among them.
EDGE_POINTS = 9
#: The triangulation the face points are taken from: its nodes lie on the surface whatever it is.
DEFLECTION_MM = 0.5
#: The mesh a region's visibility is read on, its chord's most, in mm, and how far each ray starts
#: off its surface point toward the camera: past the chord, so a face looking at the camera
#: doesn't hide itself. The bench's fine mesh (`shapes.FINE`) of a plate of hundreds of holes
#: met the container's memory.
RAY_MESH_MM = 0.05
RAY_START_MM = 2 * RAY_MESH_MM
#: The most faces and points said each way, a file.
SAID = 5


def _solid_box(low: list[float], high: list[float]) -> Any:
    import cadquery as cq

    size = [h - lo for lo, h in zip(low, high, strict=True)]
    return cq.Solid.makeBox(size[0], size[1], size[2], cq.Vector(*low))


def _volume(shape: Any) -> float:
    return float(shape.Volume()) if not _empty(shape) else 0.0


def _empty(shape: Any) -> bool:
    """None, a null shape, or one with no solid: what a boolean of nothing leaves."""
    return shape is None or shape.wrapped.IsNull() or not shape.Solids()


def _cut(shape: Any, tool: Any) -> Any:
    """`shape` less `tool`, None where nothing's left: OCCT gives a null shape for an empty
    result, which CadQuery can't cast (mqucifer/print-shop#451)."""
    if _empty(shape):
        return None
    if _empty(tool):
        return shape
    try:
        return shape.cut(tool)
    except ValueError:
        return None


def _common(shape: Any, other: Any) -> Any:
    """What two shapes share, None where they share nothing."""
    if _empty(shape) or _empty(other):
        return None
    try:
        return shape.intersect(other)
    except ValueError:
        return None


def _box_of(wrapped: Any) -> list[list[float]]:
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(wrapped, box, False, False)
    x0, y0, z0, x1, y1, z1 = box.Get()
    return [[x0, y0, z0], [x1, y1, z1]]


def _box(shape: Any) -> list[list[float]] | None:
    """A shape's tightest box, by its geometry, or None where it has no volume to have one."""
    if _empty(shape) or _volume(shape) <= 0:
        return None
    return [[round(v, 4) for v in corner] for corner in _box_of(shape.wrapped)]


def _union(boxes: list[Any]) -> Any:
    whole = boxes[0]
    for one in boxes[1:]:
        whole = whole.fuse(one)
    return whole


def _inside(point: Any, box: list[list[float]]) -> bool:
    low, high = box
    return all(lo <= v <= hi for v, lo, hi in zip(point, low, high, strict=True))


# Faces and edges, matched one to one


def _face(face: Any) -> dict[str, Any]:
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face.wrapped, props)
    at = props.CentreOfMass()
    return {
        "kind": str(face.geomType()),
        "size": float(props.Mass()),
        "centre": [at.X(), at.Y(), at.Z()],
        "box": _box_of(face.wrapped),
    }


def _edge(edge: Any) -> dict[str, Any]:
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    props = GProp_GProps()
    BRepGProp.LinearProperties_s(edge.wrapped, props)
    at = props.CentreOfMass()
    return {
        "kind": str(edge.geomType()),
        "size": float(props.Mass()),
        "centre": [at.X(), at.Y(), at.Z()],
        "box": _box_of(edge.wrapped),
    }


def _edges(shape: Any) -> list[Any]:
    from OCP.BRep import BRep_Tool

    return [edge for edge in shape.Edges() if not BRep_Tool.Degenerated_s(edge.wrapped)]


def _same(a: dict[str, Any], b: dict[str, Any], size: float) -> bool:
    """Two faces or edges the same: their kind, their area or length to `size`, and their centre
    and box to `FACE_MM`."""
    if a["kind"] != b["kind"] or abs(a["size"] - b["size"]) > size:
        return False
    pairs = [(a["centre"], b["centre"]), *zip(a["box"], b["box"], strict=True)]
    return all(abs(u - v) <= FACE_MM for p, q in pairs for u, v in zip(p, q, strict=True))


def _key(one: dict[str, Any], shift: tuple[int, int, int] = (0, 0, 0)) -> tuple[Any, ...]:
    """A face's or edge's bucket: its kind and its centre to a hundredth of a mm, `shift` buckets
    over."""
    return (one["kind"], *(round(v * 100) + s for v, s in zip(one["centre"], shift, strict=True)))


SHIFTS = [(i, j, k) for i in (-1, 0, 1) for j in (-1, 0, 1) for k in (-1, 0, 1)]


def match(was: list[dict[str, Any]], now: list[dict[str, Any]], size: float) -> tuple[
    list[tuple[int, int]], list[int], list[int]
]:  # fmt: skip
    """Each face or edge of `was` with one of `now`'s that's the same, each used once; and those
    of each that found none."""
    buckets: dict[tuple[Any, ...], list[int]] = {}
    for j, one in enumerate(now):
        buckets.setdefault(_key(one), []).append(j)
    used: set[int] = set()
    pairs: list[tuple[int, int]] = []
    alone: list[int] = []
    for i, one in enumerate(was):
        found = None
        for shift in SHIFTS:
            for j in buckets.get(_key(one, shift), []):
                if j not in used and _same(one, now[j], size):
                    found = j
                    break
            if found is not None:
                break
        if found is None:
            alone.append(i)
        else:
            used.add(found)
            pairs.append((i, found))
    return pairs, alone, [j for j in range(len(now)) if j not in used]


def _said(one: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": one["kind"],
        "size": round(one["size"], 4),
        "at": [round(v, 4) for v in one["centre"]],
    }


# Points on every face and edge


def _on_face(face: Any) -> list[tuple[float, float, float]]:
    """Points on one face: its triangulation's nodes, and the surface itself at each triangle's
    middle in the face's own parameters. Each is on the face, as OCCT evaluates it, never on a
    chord."""
    from OCP.BRep import BRep_Tool
    from OCP.TopLoc import TopLoc_Location

    found: list[tuple[float, float, float]] = []
    location = TopLoc_Location()
    mesh = BRep_Tool.Triangulation_s(face.wrapped, location)
    if mesh is None:
        return found
    moved = location.Transformation()
    for i in range(1, mesh.NbNodes() + 1):
        at = mesh.Node(i).Transformed(moved)
        found.append((at.X(), at.Y(), at.Z()))
    if mesh.HasUVNodes():
        surface = BRep_Tool.Surface_s(face.wrapped, location)
        for k in range(1, mesh.NbTriangles() + 1):
            a, b, c = mesh.Triangle(k).Get()
            uv = [mesh.UVNode(i) for i in (a, b, c)]
            u = sum(p.X() for p in uv) / 3
            v = sum(p.Y() for p in uv) / 3
            at = surface.Value(u, v).Transformed(moved)
            found.append((at.X(), at.Y(), at.Z()))
    return found


def _on_edge(edge: Any) -> list[tuple[float, float, float]]:
    """`EDGE_POINTS` along an edge, its ends among them."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve

    curve = BRepAdaptor_Curve(edge.wrapped)
    first, last = curve.FirstParameter(), curve.LastParameter()
    found = []
    for k in range(EDGE_POINTS):
        at = curve.Value(first + (last - first) * k / (EDGE_POINTS - 1))
        found.append((at.X(), at.Y(), at.Z()))
    return found


def _off_shape(points: list[tuple[float, float, float]], other: Any) -> list[
    tuple[float, list[float]]
]:  # fmt: skip
    """Each point farther than `POINT_MM` from another shape, with how far: one that can't be
    read is taken as off, the farthest of all."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.gp import gp_Pnt

    reader = BRepExtrema_DistShapeShape()
    reader.LoadS2(other.wrapped)
    found = []
    for point in points:
        reader.LoadS1(BRepBuilderAPI_MakeVertex(gp_Pnt(*point)).Vertex())
        reader.Perform()
        distance = float(reader.Value()) if reader.IsDone() else float("inf")
        if distance > POINT_MM:
            found.append((distance, [round(v, 4) for v in point]))
    return found


def _off_face(points: list[tuple[float, float, float]], face: Any) -> list[
    tuple[float, list[float]]
]:  # fmt: skip
    """Each point farther than `POINT_MM` from its matched face's surface, projected on it: the
    face's trim is held by its edges, matched and read on their own. A point the projection finds
    nowhere is read against the face itself."""
    from OCP.BRep import BRep_Tool
    from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
    from OCP.gp import gp_Pnt

    surface = BRep_Tool.Surface_s(face.wrapped)
    found = []
    again = []
    for point in points:
        projected = GeomAPI_ProjectPointOnSurf(gp_Pnt(*point), surface)
        if projected.NbPoints() == 0:
            again.append(point)
            continue
        distance = float(projected.LowerDistance())
        if distance > POINT_MM:
            found.append((distance, [round(v, 4) for v in point]))
    return found + (_off_shape(again, face) if again else [])


def _points_said(found: list[tuple[float, list[float]]]) -> list[dict[str, Any]]:
    found.sort(key=lambda one: -one[0])
    return [
        {"at": at, "mm": round(distance, 4) if distance != float("inf") else None}
        for distance, at in found[:SAID]
    ]


# Which views see a region


def _mesh(shape: Any) -> Any:
    """A shape as one triangle mesh, by OCCT's own triangulation at `RAY_MESH_MM`."""
    import numpy as np
    import trimesh
    from OCP.BRep import BRep_Tool
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopLoc import TopLoc_Location

    BRepMesh_IncrementalMesh(shape.wrapped, RAY_MESH_MM, False, 0.5, True)
    vertices: list[Any] = []
    faces: list[Any] = []
    for face in shape.Faces():
        location = TopLoc_Location()
        mesh = BRep_Tool.Triangulation_s(face.wrapped, location)
        if mesh is None:
            continue
        moved = location.Transformation()
        start = len(vertices)
        for i in range(1, mesh.NbNodes() + 1):
            at = mesh.Node(i).Transformed(moved)
            vertices.append((at.X(), at.Y(), at.Z()))
        for k in range(1, mesh.NbTriangles() + 1):
            a, b, c = mesh.Triangle(k).Get()
            faces.append((start + a - 1, start + b - 1, start + c - 1))
    return trimesh.Trimesh(np.asarray(vertices), np.asarray(faces), process=False)


def _visible(shapes: list[Any], box: list[list[float]]) -> dict[str, bool]:
    """From each of the render's views, whether any surface point of the shapes inside the box
    looks at the camera unhidden by the shape itself: a ray from it toward the camera that meets
    nothing. A region with no surface in it is seen from none."""
    import numpy as np

    from .render import VIEWS

    seen = dict.fromkeys(VIEWS, False)
    for shape in shapes:
        mesh = _mesh(shape)
        vertices = np.asarray(mesh.vertices)
        centres = np.asarray(mesh.triangles_center)
        points = np.vstack([vertices, centres])
        low, high = np.asarray(box[0]), np.asarray(box[1])
        points = points[np.all((points >= low) & (points <= high), axis=1)]
        if not len(points):
            continue
        for view, (towards, _) in VIEWS.items():
            if seen[view]:
                continue
            way = np.asarray(towards, dtype=float)
            way = way / np.linalg.norm(way)
            origins = points + way * RAY_START_MM
            hit = mesh.ray.intersects_any(origins, np.tile(way, (len(points), 1)))
            seen[view] = bool((~np.asarray(hit)).any())
    return seen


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
    from OCP.BRepMesh import BRepMesh_IncrementalMesh

    was, now = before.shape, after.shape
    boxes = [_solid_box(*r["box"]) for r in regions]
    # A file no region reaches is held whole.
    was_out, now_out = (_cut(was, _union(boxes)), _cut(now, _union(boxes))) if boxes else (was, now)
    removed, added = _cut(was_out, now_out), _cut(now_out, was_out)
    common = _common(was_out, now_out)
    faces_was = was_out.Faces() if not _empty(was_out) else []
    faces_now = now_out.Faces() if not _empty(now_out) else []
    read_was, read_now = [_face(f) for f in faces_was], [_face(f) for f in faces_now]
    pairs, alone_was, alone_now = match(read_was, read_now, AREA_MM2)
    edges_was = _edges(was_out) if not _empty(was_out) else []
    edges_now = _edges(now_out) if not _empty(now_out) else []
    lines_was, lines_now = [_edge(e) for e in edges_was], [_edge(e) for e in edges_now]
    edge_pairs, lone_was, lone_now = match(lines_was, lines_now, FACE_MM)
    for shape in (was_out, now_out):
        if not _empty(shape):
            BRepMesh_IncrementalMesh(shape.wrapped, DEFLECTION_MM, False, 0.5, True)
    off_was: list[tuple[float, list[float]]] = []
    off_now: list[tuple[float, list[float]]] = []
    count_was = count_now = 0
    for i, j in pairs:
        points = _on_face(faces_was[i])
        count_was += len(points)
        off_was += _off_face(points, faces_now[j])
        points = _on_face(faces_now[j])
        count_now += len(points)
        off_now += _off_face(points, faces_was[i])
    for i, j in edge_pairs:
        points = _on_edge(edges_was[i])
        count_was += len(points)
        off_was += _off_shape(points, edges_now[j])
        points = _on_edge(edges_now[j])
        count_now += len(points)
        off_now += _off_shape(points, edges_was[i])
    inside = []
    for region, box in zip(regions, boxes, strict=True):
        # A region that meets nothing of the file reads as empty, never as a fault.
        was_in, now_in = _common(was, box), _common(now, box)
        inside.append(
            {
                "name": region["name"],
                "before_mm3": round(_volume(was_in), 4),
                "after_mm3": round(_volume(now_in), 4),
                "removed_mm3": round(_volume(_cut(was_in, now_in)), 6),
                "added_mm3": round(_volume(_cut(now_in, was_in)), 6),
                "visible": _visible([was, now], region["box"]),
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
        "faces": {
            "before": len(read_was),
            "after": len(read_now),
            "matched": len(pairs),
            "unmatched_before": len(alone_was),
            "unmatched_after": len(alone_now),
            "approved_unmatched": [_said(read_was[i]) for i in alone_was[:SAID]],
            "tweak_unmatched": [_said(read_now[j]) for j in alone_now[:SAID]],
        },
        "edges": {
            "before": len(lines_was),
            "after": len(lines_now),
            "matched": len(edge_pairs),
            "unmatched_before": len(lone_was),
            "unmatched_after": len(lone_now),
            "approved_unmatched": [_said(lines_was[i]) for i in lone_was[:SAID]],
            "tweak_unmatched": [_said(lines_now[j]) for j in lone_now[:SAID]],
        },
        "points": {
            "read_before": count_was,
            "read_after": count_now,
            "off_after": len(off_was),
            "off_before": len(off_now),
            "approved_off_tweak": _points_said(off_was),
            "tweak_off_approved": _points_said(off_now),
            "within_mm": POINT_MM,
        },
        "regions": inside,
    }


def measure(name: str, regions: list[dict[str, Any]]) -> dict[str, Any]:
    """An approved file's volume and each region's volume inside it."""
    from .shapes import NoAnswer, load

    try:
        part = load(name)
    except (NoAnswer, OSError, ValueError) as exc:
        return {"unread": str(exc)[:400]}
    if not part.is_brep:
        return {"unread": "it isn't a B-rep: an STL's volume inside a box isn't read"}
    return {
        "volume_mm3": round(_volume(part.shape), 4),
        "box": _box(part.shape),
        "regions": [
            {
                "name": r["name"],
                "inside_mm3": round(_volume(_common(part.shape, _solid_box(*r["box"]))), 4),
            }
            for r in regions
        ],
    }


def main(argv: list[str] | None = None) -> None:
    began = time.monotonic()
    request = json.loads((sys.argv[1:] if argv is None else argv)[0])
    answer: dict[str, Any] = {}
    if "measure" in request:
        answer["measure"] = {
            one["name"]: measure(one["file"], one["regions"]) for one in request["measure"]
        }
    else:
        answer["files"] = {
            one["name"]: compare(one["before"], one["after"], one["regions"])
            for one in request["files"]
        }
    answer["seconds"] = round(time.monotonic() - began, 2)
    answers.say(MARK, answer, request)
