"""Where a `load` read can't go on, said so a design run knows what to change
(mqucifer/print-shop#515, mqucifer/print-shop#518).

**A place off the surface, before any mesh** (mqucifer/print-shop#515). `--at` was held to the
assembly's surface only once gmsh had meshed it, as the weight was put on the mesh's triangles
(`load._Model._put`), on every path: the one pass, two passes, a glass band's read and
`optimise`, so a place a little off came back only after the mesh, minutes in on a real part,
where it needs no mesh at all. Now each place is held to the parts'
faces where they're placed (`off_surface`) as soon as they're placed, before anything is joined
or meshed. That needs no join: a place further than `load.ON_SURFACE` from every face of every
part is further from the joined parts' outside too, as the outside is some of those faces. The
check on the mesh stays, for a place on a face where two parts meet, which is inside the joined
parts. Either says how far off the place is and the nearest point on the surface.

**Elements without six mid-side nodes of their own** (mqucifer/print-shop#518). The check of
each element's nodes in FreeCAD's order (`load.misordered`, mqucifer/print-shop#320) ran only
as the solve was read, after CalculiX, which on a real part is most of the read, and it named
only the part. It's the mesh's alone, so it's asked again as soon as the mesh is made,
before anything is solved, the same check on the same mesh; and the reply names where the
elements are (`faces_near`, `wrong_said`): the faces nearest them, each one's part, its
surface's kind and a point on it. A B-spline face where a round was meant is the parts' to
change, as rounding a joined solid's edges all at once leaves them where its rounds meet.

**A mesh past the memory, and what drove it** (mqucifer/print-shop#518). gmsh sizes an element
on a curved face by its curvature, 12 to a turn (`close_faces.PER_TURN`), whatever `--mesh`
is, and spreads that size from the faces' edges across the faces beside them and into the
solid (`MeshSizeExtendFromBoundary`, gmsh's default): the one pass spreads it, and two passes'
first pass doesn't (`load._Model.spread`, mqucifer/print-shop#301). That, not the straight
sides, is why a part rounded all over meshes straight-sided in one pass an order of magnitude
finer than curved in two passes' first, at the same `--mesh`: on a made-up bar 150 by 30 by 20
mm with five small bores, every edge rounded 1 mm at once, gmsh made about two million elements
spread and about 62,000 not, where the mesh's size alone gives 40,000.
Where a read meets the memory, the reply now names the finest features that size the mesh
(`finest`), by kind, radius, the size gmsh takes there, how much of the surface they are and
where, and its shortest edges; the elements gmsh made, or how far it got where it was stopped
(`gmsh_reached`); whether this pass spreads; and the ways out the bench has (`driven_said`).
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence
from typing import Any

import numpy as np

from . import close_faces
from .report import NoAnswer

#: How many of a mesh's wrong elements are placed, at the most: spread over them evenly.
LOOKED = 32
#: How many faces, or groups of features, a reply names.
NAMED = 4


def xyz(point: Any) -> str:
    """A point, to two places, as `load` says one."""
    return (
        "(" + ", ".join(f"{c + 0.0:g}" for c in np.round(np.asarray(point, dtype=float), 2)) + ")"
    )


def _point(vector: Any) -> np.ndarray:
    return np.array([float(vector.x), float(vector.y), float(vector.z)])


# A place off the surface (mqucifer/print-shop#515)


def off_said(point: Any, least: float, nearest: Any, low: Any, high: Any) -> str:
    """Why a place `--at` names takes no weight: how far it is from the surface, the surface's
    nearest point, and the box the assembly fills, `low` to `high`."""
    return (
        f"--at {xyz(point)} is {least:.3f} mm from the assembly's surface, whose nearest point "
        f"is {xyz(nearest)}, and which runs from {xyz(low)} to {xyz(high)}: a weight sits on a "
        "surface"
    )


def off_surface(placed: Sequence[Any], places: Sequence[Any], within: float) -> None:
    """Each place held to the faces of the parts as placed, before anything is joined or
    meshed: one further than `within` from every one of them is refused (`off_said`)."""
    if not places or not placed:
        return
    import FreeCAD as App
    import Part

    faces = Part.Compound([face for solid in placed for face in solid.Faces])
    box = faces.BoundBox
    try:
        for place in places:
            point = np.asarray(place, dtype=float)
            least, pairs, _ = faces.distToShape(Part.Vertex(App.Vector(*point)))
            if least > within:
                raise NoAnswer(
                    off_said(point, float(least), _point(pairs[0][0]),
                             (box.XMin, box.YMin, box.ZMin), (box.XMax, box.YMax, box.ZMax))
                )  # fmt: skip
    finally:
        close_faces._let_go(faces, *placed)


# Elements without six mid-side nodes of their own (mqucifer/print-shop#518)


def spread_over(numbers: Sequence[int], most: int = LOOKED) -> list[int]:
    """At most `most` of `numbers`, spread evenly over them, the first always among them."""
    if len(numbers) <= most:
        return list(numbers)
    return [numbers[int(k)] for k in np.linspace(0, len(numbers) - 1, most).round()]


def faces_near(middles: np.ndarray, faces: Sequence[Any], reach: float
               ) -> list[tuple[int, float, np.ndarray]]:  # fmt: skip
    """The face of `faces` nearest each of `middles`: its index, how far, and its point nearest.
    Only faces whose box is within `reach` of a middle are measured, `reach` grown where none
    is, or where the nearest found is further than it, so no nearer face is passed over."""
    import FreeCAD as App
    import Part

    boxes = np.array(
        [[b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax] for b in (f.BoundBox for f in faces)]
    ).reshape(-1, 6)
    found: list[tuple[int, float, np.ndarray]] = []
    for middle in np.asarray(middles, dtype=float).reshape(-1, 3):
        vertex = Part.Vertex(App.Vector(*middle))
        far = max(reach, 1e-3)
        best: tuple[int, float, np.ndarray] | None = None
        measured: set[int] = set()
        while True:
            close = np.nonzero(
                np.all(boxes[:, :3] - far <= middle, axis=1)
                & np.all(middle <= boxes[:, 3:] + far, axis=1)
            )[0]
            for i in (int(i) for i in close if int(i) not in measured):
                measured.add(i)
                apart, pairs, _ = faces[i].distToShape(vertex)
                if best is None or apart < best[1]:
                    best = (i, float(apart), _point(pairs[0][0]))
            # Every face nearer than the nearest found has its box within that of the middle.
            if (best is not None and best[1] <= far) or len(close) == len(faces):
                break
            far = best[1] if best is not None else far * 4
        if best is not None:
            found.append(best)
    close_faces._let_go(*faces)
    return found


def face_said(face: dict[str, Any]) -> str:
    """A face named for a design run: its parts, its kind, its radius where it has one, and
    its number in the joined parts, as gmsh and FreeCAD number them."""
    radius = face.get("radius_mm")
    return (
        f"{'/'.join(face['parts'])}'s {face['kind']} face {face['face']}"
        + (f" of radius {radius:g} mm" if radius else "")
    )


def wrong_said(found: list[dict[str, Any]], wrong: int, looked: int, before: bool) -> str:
    """Where the elements without six mid-side nodes of their own are, in words: the faces
    nearest them, the most first, each with a point on it; and, where any is a B-spline face,
    what's often meant by one. `found` is each face's `face`, `kind`, `radius_mm`, `parts`,
    `at` and `elements`, the number of those `looked` at it's nearest; `wrong` is them all, and
    `before` whether it's said before anything was solved."""
    if not found:
        return ""
    order = sorted(found, key=lambda f: (-int(f["elements"]), int(f["face"])))
    named = order[:NAMED]
    rest = len(order) - len(named)
    said = (
        "; the faces nearest them"
        + (f", of {looked} of the {wrong} spread over them" if looked < wrong else "")
        + ": "
        + "; ".join(f"{f['elements']} nearest {face_said(f)}, at {xyz(f['at'])}" for f in named)
        + (f"; and {rest} face(s) more" if rest else "")
    )
    if any(f["kind"] == "B-spline" for f in order):
        said += (
            ". A B-spline face where a round was meant is often where a solid's edges, rounded "
            "all at once, meet: rounded a piece at a time before they're joined, its rounds are "
            "cylinders and tori. Or read a copy without the rounds that carry no load, as a copy"
        )
    if before:
        said += ". Found as soon as the mesh was made, before anything was solved"
    return said


# A mesh past the memory, and what drove it (mqucifer/print-shop#518)

#: gmsh's own words for how far it got: the solid's tetrahedra, made, or its nodes as it
#: refines it, after it's first filled.
_MADE = re.compile(r"(\d+) tetrahedra created")
_FILLED = re.compile(r"Tetrahedrizing (\d+) nodes")
_REFINED = re.compile(r"It\. \d+ - (\d+) nodes created")


def gmsh_reached(said: str | None) -> str:
    """How far gmsh got, in its own words' figures, for a mesh it was stopped in or whose
    mesh wasn't read back: the solid's elements where it had made them, or how many nodes it
    had put in it so far; nothing where it hadn't begun the solid."""
    if not said:
        return ""
    made = [int(n) for n in _MADE.findall(said)]
    if made:
        return f"gmsh had made {sum(made):,} elements of the solid"
    filled = [int(n) for n in _FILLED.findall(said)]
    refined = _REFINED.findall(said)
    if filled or refined:
        nodes = sum(filled) + (int(refined[-1]) if refined else 0)
        return f"gmsh had put {nodes:,} nodes in the solid, and was still adding them"
    return ""


def finest(faces: Sequence[Any], edges: Sequence[Any], size: float,
           owners: Callable[[Any], list[str]], per_turn: int = close_faces.PER_TURN
           ) -> dict[str, Any]:  # fmt: skip
    """What sizes the mesh finer than `size`: each face whose curvature gmsh meshes finer, at
    `per_turn` elements a turn, grouped by its kind and radius, the finest first, with their
    area, their parts and a point on the first; and the edges shorter than the finest of them,
    and than `size`, the shortest first. The radius of a face that isn't a cylinder, a sphere or
    a torus is its tightest found (`close_faces.surface_bend`)."""
    import Part

    groups: dict[tuple[str, float], dict[str, Any]] = {}
    for face in faces:
        bend = close_faces.surface_bend(face)
        if bend <= 0:
            continue
        meshed = 2 * math.pi / (bend * per_turn)
        if meshed >= size:
            continue
        # Measured only for the faces meshed finer: on a whole table, tens of thousands.
        area = float(face.Area)
        radius = round(1.0 / bend, 3)
        key = (close_faces.kind_of(face), radius)
        group = groups.get(key)
        if group is None:
            group = groups[key] = {
                "kind": key[0], "radius_mm": radius, "mesh_mm": round(meshed, 3), "faces": 0,
                "area_mm2": 0.0, "parts": [], "first": face,
            }  # fmt: skip
        group["faces"] += 1
        group["area_mm2"] += area
        for name in owners(face):
            if name not in group["parts"]:
                group["parts"].append(name)
    ordered = sorted(groups.values(), key=lambda g: (g["mesh_mm"], -g["area_mm2"]))
    for group in ordered[:NAMED]:
        first = group.pop("first")
        centre = first.CenterOfMass
        on = first.distToShape(Part.Vertex(centre))[1][0][0]
        group["at"] = [round(float(c), 3) for c in _point(on)]
    for group in ordered[NAMED:]:
        group.pop("first")
    for group in ordered:
        group["area_mm2"] = round(group["area_mm2"], 1)
    least = min([size, *(g["mesh_mm"] for g in ordered)])
    short = sorted(
        ((float(e.Length), e) for e in edges if 0 < float(e.Length) < least),
        key=lambda pair: pair[0],
    )
    found: dict[str, Any] = {
        "mesh_mm": size,
        "per_turn": per_turn,
        "faces": len(faces),
        "finer": ordered,
        "short_edges": len(short),
    }
    if short:
        length, edge = short[0]
        found["shortest_edge_mm"] = round(length, 4)
        found["shortest_edge_at"] = [round(float(c), 3) for c in _point(edge.Vertexes[0].Point)]
    close_faces._let_go(*faces, *edges)
    return found


def driven_said(found: dict[str, Any], spread: bool) -> str:
    """What drove a mesh past the memory, in words, and the ways out the bench has: `found`
    from `finest`, and `spread` whether this pass spreads a size from the faces' edges."""
    groups = found.get("finer") or []
    size = found["mesh_mm"]
    if not groups and not found.get("short_edges"):
        return (
            f"; nothing of the parts is meshed finer than {size:g} mm for its curvature or a "
            "short edge, so the mesh is its own size's: give a coarser --mesh, or read fewer of "
            "the parts at once"
        )
    said = "; what sizes the mesh finer than --mesh"
    if groups:
        faces = sum(int(g["faces"]) for g in groups)
        area = sum(float(g["area_mm2"]) for g in groups)
        said += (
            f": {faces} of the parts' {found['faces']} faces, {area:,.0f} mm² in all, curved so "
            f"that gmsh meshes them finer by their curvature, {found['per_turn']} elements a "
            "turn, whatever --mesh is, the finest first: "
            + "; ".join(
                f"{g['faces']} {g['kind']} face(s) of radius {g['radius_mm']:g} mm"
                + (" at the tightest" if g["kind"] not in ("cylindrical", "spherical", "toroidal")
                   else "")
                + f", meshed at about {g['mesh_mm']:g} mm, {g['area_mm2']:,.0f} mm², of "
                f"{', '.join(g['parts'])}"
                + (f", one round {xyz(g['at'])}" if "at" in g else "")
                for g in groups[:NAMED]
            )
            + (f"; and {len(groups) - NAMED} more radii" if len(groups) > NAMED else "")
        )
    if found.get("short_edges"):
        said += (
            f"{',' if groups else ':'} and {found['short_edges']} edge(s) shorter than that, "
            f"the shortest {found['shortest_edge_mm']:g} mm, at "
            f"{xyz(found['shortest_edge_at'])}, each at least one element long"
        )
    said += (
        ". gmsh spreads each such size from the faces' edges across the faces beside them and "
        "into the solid, as this pass asks it to, so they size far more of the mesh than "
        "their own faces"
        if spread
        else ". This pass doesn't spread their sizes past their own faces"
    )
    said += (
        ". The ways out: --mesh sets only the largest element, so a coarser one leaves these "
        "as they are; read a copy of the part(s) without the features that carry no load, such "
        "as these rounds and small holes away from the load's path, and say it's a copy "
        "wherever its reading is used"
    )
    return said
