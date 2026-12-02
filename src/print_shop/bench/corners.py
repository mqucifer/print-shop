"""A printed part's inside corners, sharp or rounded small, and the corner rule `load` reads
them by (mqucifer/print-shop#407).

At a sharp inside corner, a slot's, a step's or a notch's concave edge with no fillet in the
B-rep, a linear elastic read has no one true figure: it grows as the mesh refines there. The
beam test bed's stepped and notched beams, printed, held at least `CORNER_FACTOR` times the load
the as-printed read predicted they'd fail at, and broke where it put their worst figure, at that
corner. So the read finds the right place, and its limit there is far too harsh. The Sponsor
decided to act on that lower bound (mqucifer/print-shop#407): a figure within `CORNER_REACH_MM`
of a sharp concave edge is judged against its limit times `CORNER_FACTOR`, set in `limits`, and
every other figure against its limit, unchanged. And small fillets get the factor too (the
Sponsor, on mqucifer/print-shop#449): an inside corner rounded by less than `CORNER_RADIUS_MM`,
also in `limits`, is judged as a sharp one, with the same reach, so rounding a corner small is
never judged against a harsher limit than leaving it sharp; from `CORNER_RADIUS_MM` on, it's
judged against its own limit.

An edge is sharp where its two faces' normals turn by `SHARP_DEG` or more across it: a fillet
meets its faces tangent, turning by nothing. It's concave where the material wraps round it by
more than half a turn: a point just off the edge square to the faces' bisector lies in the part
on both sides (`concave`). Each edge is read at points `STEP_MM` apart along it, and only its
stretches that are sharp and concave are kept, each with how far its faces turn there.

A rounded inside corner is a cylindrical face of the B-rep, its radius the cylinder's own, never
the mesh's: concave, the part outside the cylinder and the space on its axis's side; less than
half a turn round, so a hole isn't one; and tangent, within `SHARP_DEG`, to the faces it meets
along its straight sides (`small_fillets`). It's kept as its straight lines across its turn, no
more than `STEP_MM` apart round it, so a place's distance from it is its distance from the face.

A printed part's core lies under its skin, at least the skin's depth from any edge, so a reach
under that depth never reaches it, though the test bed's stepped beam broke by its core at its
corner (mqucifer/print-shop#468). So a core's figure is the corner's within the corner's own
reach of the edge, as a skin's is, or of the skin's inner corner line (`within`,
`under_skin`): the corner as the core meets
it, the edge taken in by each meeting face's own skin, the walls' or the shells', where the
read's wedges put their inner nodes, mitred round a concave edge and thinned where they're
thinned (`inner_lines`). The reach is the skin's, capped as it is, so a core reaches no
further past its corner than a skin past its edge, and a thick wall or a deep shell lends it
no more. And a core's reach is capped too by `REACH_SHARE` of the part's section through its
place (`sections`, the operator's ruling on mqucifer/print-shop#471): the factor was set on
beams whose cores at their corners lay in a thick section, and a thin part's core is all near
its inner corner. A skin's figure is the corner's within the reach of the edge alone, as
before; and a core's where the read lays no wedge at the corner.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from .limits import CORNER_FACTOR, CORNER_RADIUS_MM

__all__ = [
    "CORNER_FACTOR",
    "CORNER_RADIUS_MM",
    "CORNER_REACH_MM",
    "ROUND_MM",
    "Corner",
    "JointRegion",
    "concave",
    "covered_deg",
    "inner_lines",
    "inside_corners",
    "nearest",
    "polyline_distance",
    "reach_of",
    "sections",
    "sharp_concave",
    "small_fillets",
    "turn_deg",
    "width_along",
    "within",
]

#: The most a figure is the corner's, from a sharp concave edge or a small fillet, in mm:
#: within it, the read is the corner's and grows as the mesh refines; past it, it's the part's
#: own. As the held faces' zone reaches `load.HELD_CORNER_MM` from a held face's singular edge.
#: On the planted slotted bar, read refined, its skin across its layers read twice its limit at
#: the corner, over it out to 1 mm from the edge, and under it from 1.5 mm on, on both meshes.
CORNER_REACH_MM = 2.0
#: Each corner's own reach is the lesser of `CORNER_REACH_MM` and this share of the narrower of
#: the faces that meet there, measured across the edge (`reach_of`, the cold review of
#: mqucifer/print-shop#449): a slot 4 mm wide reaches 1 mm from each of its floor's corners, so
#: the floor's middle, bent as the part is, keeps its own limit, and so does a counterbore's
#: bearing ring.
REACH_SHARE = 0.25
#: How far a face is measured across an edge, in mm, and in what steps: past `CORNER_REACH_MM`
#: over `REACH_SHARE`, its width changes nothing.
WIDTH_MOST_MM = CORNER_REACH_MM / REACH_SHARE
WIDTH_STEP_MM = 0.05
#: The least radius the reply advises rounding an inside corner by, in mm: the finest a read
#: meshes a printed part (`load.HELD_FINEST`), so a fillet smaller is never resolved. The
#: planted slot rounded so read its skin there alike on its two meshes, refined, on this Mac
#: (within 3%), and 26% apart on CI's mesh: the least radius a read converges at on every
#: platform is still open.
ROUND_MM = 1.0
#: The least turn between two faces' normals across an edge for it to be sharp, in degrees:
#: a fillet meets its faces tangent, at none.
SHARP_DEG = 10.0
#: How far apart an edge is read along it, in mm, and how far off it a point is tried for the
#: material round it.
STEP_MM = 0.5
OFF_MM = 0.02
#: The most a fillet turns round its axis, in degrees, with every face of the same radius round
#: the same axis taken with it: a hole's faces, or a slot's end's, turn 180 or more however
#: they're split (the cold review of mqucifer/print-shop#449).
FILLET_MOST_DEG = 179.0
#: How near a corner a skin's node must lie to be on it, in mm (`inner_lines`): a mesh's node
#: on a sharp edge lies on its polyline, and one on a fillet within half the `STEP_MM` its lines
#: lie apart round it.
SKIN_ON_MM = STEP_MM / 2
#: The most a skin's triangle's normal may lie along a corner, as the cosine of their angle, for
#: it to be on a face meeting there (`inner_lines`): such a face holds the edge, so its normal
#: is square to it; an end face, the side a slot or a step runs out at, is along it.
MEETING_ALONG = 0.5
#: How a part's section through a core's place is measured (`sections`): in steps of this,
#: in mm, this many ways round a half turn in the plane square to its corner.
SECTION_STEP_MM = 0.1
SECTION_WAYS = 8


@dataclass
class Corner:
    """A stretch of an inside corner: its points along it, in the assembly's axes; the most its
    faces' normals turn across it there, in degrees (90 at a slot's square corner, or round a
    quarter-round fillet); its radius, 0 where it's sharp; how far from it a figure is the
    corner's (`reach_of`); and the skin's inner corner line, a core's figure the corner's
    within the reach of it, and how deep the skin lies there, from the edge to that line, in
    mm (`inner_lines`, mqucifer/print-shop#468): None and 0 where the read lays no skin."""

    line: np.ndarray
    turn_deg: float
    radius_mm: float = 0.0
    reach_mm: float = CORNER_REACH_MM
    inner: np.ndarray | None = None
    skin_mm: float = 0.0

    def plain(self) -> dict[str, Any]:
        ends = self.line[[0, -1]]
        found = {"from": [round(float(v), 3) for v in ends[0]],
                 "to": [round(float(v), 3) for v in ends[1]], "turn_deg": round(self.turn_deg, 1),
                 "radius_mm": round(self.radius_mm, 3), "reach_mm": round(self.reach_mm, 3),
                 "skin_mm": round(self.skin_mm, 3)}
        if self.inner is not None:
            found["inner_from"] = [round(float(v), 3) for v in self.inner[0]]
            found["inner_to"] = [round(float(v), 3) for v in self.inner[-1]]
        return found


@dataclass
class JointRegion:
    """The plastic round one end of a through-bolt that `load` reads on its own, solid
    (`load_through`): within `radius` of the bolt's axis through `seat`, from `radius` past the
    seat along `out` to `radius` past the hole's far end, `length` back. A corner there, a
    counterbore's or a nut's pocket's, bears the joint's load, which the joint's own check
    reads, so the corner rule leaves it out."""

    seat: np.ndarray
    out: np.ndarray
    radius: float
    length: float

    def holds(self, point: np.ndarray) -> bool:
        way = np.asarray(self.out, dtype=float) / np.linalg.norm(self.out)
        along = float((np.asarray(point, dtype=float) - self.seat) @ way)
        off = np.asarray(point, dtype=float) - self.seat - along * way
        return bool(-self.length - self.radius <= along <= self.radius
                    and float(np.linalg.norm(off)) <= self.radius)


def reach_of(widths: list[float]) -> float:
    """A corner's reach, in mm: the lesser of `CORNER_REACH_MM` and `REACH_SHARE` of the
    narrower face meeting there, its width across the edge; none where a face has no width."""
    return float(min(CORNER_REACH_MM, REACH_SHARE * min(widths, default=0.0)))


def width_along(point: np.ndarray, way: np.ndarray, on_face: Callable[[np.ndarray], bool],
                most: float = WIDTH_MOST_MM, step: float = WIDTH_STEP_MM) -> float:
    """How far a face runs from `point`, on its edge, along `way` across it, in mm: to the last
    step still on it (`on_face`), `most` at the most."""
    way = np.asarray(way, dtype=float) / np.linalg.norm(way)
    far = 0.0
    for k in range(1, int(math.ceil(most / step)) + 1):
        if not on_face(point + k * step * way):
            break
        far = min(k * step, most)
    return far


def covered_deg(spans: Sequence[tuple[float, float]]) -> float:
    """How far round a circle `spans`, each (from, turning) in degrees, cover it together, each
    once however they overlap: a fillet split along its length turns once, and a hole split
    round it the whole way."""
    pieces: list[tuple[float, float]] = []
    for start, turn in spans:
        if turn >= 360.0:
            return 360.0
        low = start % 360.0
        high = low + turn
        if high > 360.0:
            pieces += [(low, 360.0), (0.0, high - 360.0)]
        else:
            pieces.append((low, high))
    total, end = 0.0, -1.0
    for low, high in sorted(pieces):
        if high <= end:
            continue
        total += high - max(low, end)
        end = high
    return total


def turn_deg(normal_a: np.ndarray, normal_b: np.ndarray) -> float:
    """How far two faces' normals turn across their edge, in degrees: 0 where they meet
    tangent, 90 at a box's or a slot's square edge."""
    a = normal_a / np.linalg.norm(normal_a)
    b = normal_b / np.linalg.norm(normal_b)
    return math.degrees(math.acos(float(np.clip(a @ b, -1.0, 1.0))))


def concave(point: np.ndarray, normal_a: np.ndarray, normal_b: np.ndarray,
            inside: Callable[[np.ndarray], bool], off: float = OFF_MM) -> bool:
    """Whether the edge at `point` between faces of normals `normal_a` and `normal_b` is
    concave: the material wraps round it by more than half a turn. Square to the faces'
    bisector, a point just off the edge lies in the part both ways at a concave edge, where the
    space outside it is a wedge of less than half a turn round the bisector; and out of it both
    ways at a convex one, where the part is. Either way round, so the faces' normals may both
    point out or both in."""
    a = normal_a / np.linalg.norm(normal_a)
    b = normal_b / np.linalg.norm(normal_b)
    way = a - b
    if np.linalg.norm(way) < 1e-9:
        return False
    way = way / np.linalg.norm(way)
    return bool(inside(point + off * way)) and bool(inside(point - off * way))


def rounded_inside(point: np.ndarray, axis_point: np.ndarray, axis: np.ndarray,
                   inside: Callable[[np.ndarray], bool], off: float = OFF_MM) -> bool:
    """Whether a cylindrical face at `point`, round the axis through `axis_point` along `axis`,
    is concave: the part outside the cylinder there and the space on the axis's side, as a
    fillet in an inside corner is; a rounded outside edge has the part on the axis's side."""
    way = np.asarray(axis, dtype=float) / np.linalg.norm(axis)
    radial = point - axis_point
    radial = radial - (radial @ way) * way
    if np.linalg.norm(radial) < 1e-9:
        return False
    radial = radial / np.linalg.norm(radial)
    return bool(inside(point + off * radial)) and not bool(inside(point - off * radial))


def _faces(solid: Any, edge: Any) -> list[Any]:
    import Part

    found: list[Any] = []
    for face in solid.ancestorsOfType(edge, Part.Face):
        if not any(face.isSame(f) for f in found):
            found.append(face)
    return found


def _normal(face: Any, q: Any) -> np.ndarray:
    u, v = face.Surface.parameter(q)
    n = face.normalAt(u, v)
    return np.array([n.x, n.y, n.z])


def _inside(solid: Any) -> Callable[[np.ndarray], bool]:
    import FreeCAD as App

    def inside(point: np.ndarray) -> bool:
        return bool(solid.isInside(App.Vector(*map(float, point)), 1e-7, False))

    return inside


def _on_face(face: Any) -> Callable[[np.ndarray], bool]:
    """Whether a point lies on `face`: within its own domain, and on its surface to 0.001 mm."""
    import FreeCAD as App

    surface = face.Surface

    def on(point: np.ndarray) -> bool:
        q = App.Vector(*map(float, point))
        u, v = surface.parameter(q)
        return bool(face.isPartOfDomain(u, v)) and (surface.value(u, v) - q).Length <= 1e-3

    return on


def _across(face: Any, point: np.ndarray, along: np.ndarray) -> float:
    """How wide `face` is across its edge at `point`, the edge running `along`, in mm, as far as
    `WIDTH_MOST_MM` (`width_along`): square to the edge in its own plane there, the way that
    lies on it. 0 where neither way does, so its corner reaches nothing."""
    import FreeCAD as App

    way = np.cross(along, _normal(face, App.Vector(*map(float, point))))
    if np.linalg.norm(way) < 1e-9:
        return 0.0
    on = _on_face(face)
    for sign in (1.0, -1.0):
        if on(point + WIDTH_STEP_MM * sign * way / np.linalg.norm(way)):
            return width_along(point, sign * way, on)
    return 0.0


def sharp_concave(solid: Any) -> list[Corner]:
    """A solid's sharp concave edges, in FreeCAD, each a stretch of an edge between two faces
    where they turn by `SHARP_DEG` or more and the material wraps round it (`concave`), with its
    reach, by the narrower of the two faces across it at its middle (`reach_of`). A seam, or an
    edge with one face, is none."""
    found: list[Corner] = []
    inside = _inside(solid)
    for edge in solid.Edges:
        faces = _faces(solid, edge)
        if len(faces) != 2:
            continue
        count = max(3, int(math.ceil(edge.Length / STEP_MM)) + 1)
        run: list[tuple[float, np.ndarray]] = []
        most = 0.0

        def kept(run: list[tuple[float, np.ndarray]], most: float, edge: Any = edge,
                 faces: list[Any] = faces) -> Corner:
            t, middle = run[len(run) // 2]
            tangent = edge.tangentAt(t)
            along = np.array([tangent.x, tangent.y, tangent.z])
            return Corner(np.array([p for _, p in run]), most, 0.0,
                          reach_of([_across(f, middle, along) for f in faces]))

        # Its ends a hair in, so a point off it isn't tried on a third face's boundary.
        low, high = edge.FirstParameter, edge.LastParameter
        nudge = 1e-4 * (high - low)
        for t in np.linspace(low + nudge, high - nudge, count):
            q = edge.valueAt(float(t))
            point = np.array([q.x, q.y, q.z])
            normals = [_normal(face, q) for face in faces]
            turn = turn_deg(*normals)
            if turn >= SHARP_DEG and concave(point, normals[0], normals[1], inside):
                run.append((float(t), point))
                most = max(most, turn)
                continue
            if run:
                found.append(kept(run, most))
            run, most = [], 0.0
        if run:
            found.append(kept(run, most))
    return found


def _round_key(surface: Any) -> tuple[Any, ...]:
    """Which cylinders are the same one: their radius, and their axis's line, either way."""
    way = np.array([surface.Axis.x, surface.Axis.y, surface.Axis.z])
    way = way / np.linalg.norm(way)
    if way[np.argmax(np.abs(way))] < 0:
        way = -way
    centre = np.array([surface.Center.x, surface.Center.y, surface.Center.z])
    foot = centre - (centre @ way) * way
    return (round(float(surface.Radius), 4), *np.round(way, 4).tolist(),
            *np.round(foot, 3).tolist())


def _span(face: Any) -> tuple[float, float]:
    """Where a cylindrical face starts round its axis, and how far it turns, in degrees, in a
    frame its key (`_round_key`) shares with every face of the same cylinder."""
    surface = face.Surface
    way = np.array([surface.Axis.x, surface.Axis.y, surface.Axis.z])
    way = way / np.linalg.norm(way)
    flipped = way[np.argmax(np.abs(way))] < 0
    if flipped:
        way = -way
    other = np.eye(3)[int(np.argmin(np.abs(way)))]
    first = np.cross(way, other)
    first = first / np.linalg.norm(first)
    second = np.cross(way, first)
    centre = np.array([surface.Center.x, surface.Center.y, surface.Center.z])
    u0, u1, v0, v1 = face.ParameterRange
    q = face.valueAt(u1 if flipped else u0, (v0 + v1) / 2)
    off = np.array([q.x, q.y, q.z]) - centre
    return (math.degrees(math.atan2(float(off @ second), float(off @ first))),
            math.degrees(u1 - u0))


def small_fillets(solid: Any, under: float = CORNER_RADIUS_MM) -> list[Corner]:
    """A solid's inside corners rounded by less than `under`, in FreeCAD: each a cylindrical
    face of radius under it, concave (`rounded_inside`), its cylinder's faces together turning
    less than `FILLET_MOST_DEG` round its axis (`covered_deg`), so a hole or a slot's end is
    never one however its face is split, and tangent to each face it meets along its straight
    sides. Each is kept as its straight lines across its turn, `STEP_MM` apart round it at
    most, with its radius, its turn, and its reach, by the narrower of the faces it meets
    across their edges (`reach_of`)."""
    import Part

    rounds = [f for f in solid.Faces
              if isinstance(f.Surface, Part.Cylinder) and f.Surface.Radius < under]
    spans: dict[tuple[Any, ...], list[tuple[float, float]]] = {}
    for face in rounds:
        spans.setdefault(_round_key(face.Surface), []).append(_span(face))
    found: list[Corner] = []
    inside = _inside(solid)
    for face in rounds:
        surface = face.Surface
        if covered_deg(spans[_round_key(surface)]) >= FILLET_MOST_DEG:
            continue
        u0, u1, v0, v1 = face.ParameterRange
        turn = math.degrees(u1 - u0)
        centre, axis = surface.Center, surface.Axis
        middle = face.valueAt((u0 + u1) / 2, (v0 + v1) / 2)
        if not rounded_inside(np.array([middle.x, middle.y, middle.z]),
                              np.array([centre.x, centre.y, centre.z]),
                              np.array([axis.x, axis.y, axis.z]), inside):
            continue
        way = np.array([axis.x, axis.y, axis.z]) / axis.Length
        sides = [e for e in face.Edges if isinstance(e.Curve, Part.Line) and abs(float(
            np.array([*e.Curve.Direction]) @ way)) > 0.999]
        tangent = bool(sides)
        widths = []
        for edge in sides:
            others = [f for f in _faces(solid, edge) if not f.isSame(face)]
            q = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2)
            if len(others) != 1 or turn_deg(_normal(face, q), _normal(others[0], q)) >= SHARP_DEG:
                tangent = False
                break
            widths.append(_across(others[0], np.array([q.x, q.y, q.z]), way))
        if not tangent:
            continue
        radius = float(surface.Radius)
        reach = reach_of(widths)
        count = max(2, int(math.ceil(radius * (u1 - u0) / STEP_MM)) + 1)
        lengthwise = max(2, int(math.ceil((v1 - v0) / STEP_MM)) + 1)
        for u in np.linspace(u0, u1, count):
            line = [face.valueAt(float(u), float(v)) for v in np.linspace(v0, v1, lengthwise)]
            found.append(Corner(np.array([[q.x, q.y, q.z] for q in line]), turn, radius, reach))
    return found


def inside_corners(solid: Any) -> list[Corner]:
    """Every inside corner of a solid the corner rule reads: its sharp concave edges and its
    small fillets."""
    return [*sharp_concave(solid), *small_fillets(solid)]


def polyline_distance(places: np.ndarray, line: np.ndarray) -> np.ndarray:
    """Each of `places`' distance from the polyline `line`, by its segments, in mm."""
    if len(line) == 1:
        return np.asarray(np.linalg.norm(places - line[0], axis=1))
    least = np.full(len(places), np.inf)
    for a, b in zip(line[:-1], line[1:], strict=True):
        way = b - a
        length = float(way @ way)
        t = np.clip((places - a) @ way / length, 0, 1) if length > 0 else np.zeros(len(places))
        least = np.minimum(least, np.linalg.norm(places - (a + t[:, None] * way), axis=1))
    return least


def nearest(places: np.ndarray, corners: list[Corner]) -> tuple[np.ndarray, np.ndarray]:
    """Each of `places`' distance from the nearest of `corners`, in mm, infinite where there's
    none, and which it is, -1 where none."""
    places = np.asarray(places, dtype=float).reshape(-1, 3)
    least = np.full(len(places), np.inf)
    which = np.full(len(places), -1, dtype=int)
    for k, corner in enumerate(corners):
        off = polyline_distance(places, corner.line)
        closer = off < least
        least[closer], which[closer] = off[closer], k
    return least, which


def _along(places: np.ndarray, line: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Each of `places`' distance from the polyline `line`, in mm; the unit way along it at its
    nearest point; and how far along it that point is, in mm."""
    least = np.full(len(places), np.inf)
    way = np.zeros((len(places), 3))
    at = np.zeros(len(places))
    start = 0.0
    for a, b in zip(line[:-1], line[1:], strict=True):
        step = b - a
        length = float(np.linalg.norm(step))
        if length <= 0:
            continue
        t = np.clip((places - a) @ step / length**2, 0, 1)
        off = np.linalg.norm(places - (a + t[:, None] * step), axis=1)
        closer = off < least
        least[closer] = off[closer]
        way[closer] = step / length
        at[closer] = start + t[closer] * length
        start += length
    return least, way, at


def inner_lines(corners: list[Corner], places: np.ndarray, normals: np.ndarray,
                near: float = SKIN_ON_MM) -> list[tuple[np.ndarray | None, float]]:
    """Each corner's skin's inner corner line, and how deep the skin lies there, in mm
    (mqucifer/print-shop#468): the inner nodes the read's wedges put under their nodes on it
    (`wedges.layer`; `places` each wedge's 15 nodes, its outer three first, then the inner
    three under them, and `normals` its triangle's out of the part), in order along it, and the
    farthest one lies from its own. Only a face meeting at the corner's: its triangle's normal
    square to the corner, within `MEETING_ALONG`, so a face it runs out at isn't. Each where
    the read put it, mitred round a concave edge as the skin runs on round it, its walls' depth
    on one face and its shells' on the other, and nearer where a wedge was thinned. None and 0
    where no wedge meets it."""
    places = np.asarray(places, dtype=float).reshape(-1, 15, 3)
    outer = places[:, :3].reshape(-1, 3)
    under = places[:, 3:6].reshape(-1, 3)
    facing = np.repeat(np.asarray(normals, dtype=float).reshape(-1, 3), 3, axis=0)
    found: list[tuple[np.ndarray | None, float]] = []
    for corner in corners:
        if not len(outer) or len(corner.line) < 2:
            found.append((None, 0.0))
            continue
        off, way, at = _along(outer, corner.line)
        meets = (off <= near) & (np.abs(np.einsum("ij,ij->i", facing, way)) <= MEETING_ALONG)
        if not meets.any():
            found.append((None, 0.0))
            continue
        order = np.argsort(at[meets], kind="stable")
        line = under[meets][order]
        kept = np.ones(len(line), dtype=bool)
        kept[1:] = np.linalg.norm(np.diff(line, axis=0), axis=1) > 1e-9
        deep = float(np.linalg.norm(under[meets] - outer[meets], axis=1).max())
        found.append((line[kept], deep))
    return found


def sections(places: np.ndarray, along: np.ndarray, inside: Callable[[np.ndarray], np.ndarray],
             most: float | np.ndarray, step: float = SECTION_STEP_MM,
             ways: int = SECTION_WAYS) -> np.ndarray:
    """The part's section through each of `places`, in mm: its shortest chord through it in
    the plane square to its corner, `along` each one's way along it, `ways` ways round a half
    turn, each as far as the last step both ways still in the part (`inside`, of points in the
    assembly's axes, together); `most` at the most, each place's own where it's given for
    each, past which its chord is no more measured. In a wall or an arm its thickness, and in
    a bracket's corner block the chord across it, corner to corner."""
    places = np.asarray(places, dtype=float).reshape(-1, 3)
    along = np.asarray(along, dtype=float).reshape(-1, 3)
    other = np.where(np.abs(along[:, :1]) < 0.9, np.array([[1.0, 0, 0]]),
                     np.array([[0.0, 1, 0]]))
    first = np.cross(along, other)
    first /= np.maximum(np.linalg.norm(first, axis=1), 1e-12)[:, None]
    second = np.cross(along, first)
    most = np.broadcast_to(np.asarray(most, dtype=float), (len(places),))
    count = int(math.ceil(float(most.max(initial=0.0)) / step))
    least = most.copy()
    for k in range(ways):
        angle = math.pi * k / ways
        way = math.cos(angle) * first + math.sin(angle) * second
        chord = np.zeros(len(places))
        for sign in (1.0, -1.0):
            going = chord < most
            for n in range(1, count + 1):
                if not going.any():
                    break
                hit = np.flatnonzero(going)
                held = np.asarray(inside(places[hit] + sign * n * step * way[hit]), dtype=bool)
                chord[hit[held]] += step
                going[hit[~held]] = False
                going &= chord < most
        least = np.minimum(least, chord)
    return least


def within(places: np.ndarray, corners: list[Corner], under_skin: bool = False,
           inside: Callable[[np.ndarray], np.ndarray] | None = None) -> np.ndarray:
    """Which of `places` lie within some corner's own reach of it (`Corner.reach_mm`); a
    core's, `under_skin`, within that reach of it or of the skin's inner corner line there
    (`Corner.inner`, mqucifer/print-shop#468), as its layers may put core by the edge itself
    where a shell's top meets a wall's; and, where the part is known (`inside`), within
    `REACH_SHARE` of its section through it too (`sections`), so a thin part's core, all near
    its inner corner, isn't the corner's for that (the operator's ruling on
    mqucifer/print-shop#471). A corner with no reach reaches nothing."""
    places = np.asarray(places, dtype=float).reshape(-1, 3)
    found = np.zeros(len(places), dtype=bool)
    for corner in corners:
        if corner.reach_mm <= 0:
            continue
        off, way, _ = _along(places, corner.line) if len(corner.line) > 1 else (
            polyline_distance(places, corner.line), np.zeros((len(places), 3)), None)
        if under_skin and corner.inner is not None:
            off = np.minimum(off, polyline_distance(places, corner.inner))
        near = off <= corner.reach_mm
        if under_skin and inside is not None and near.any() and len(corner.line) > 1:
            hit = np.flatnonzero(near)
            across = sections(places[hit], way[hit], inside, off[hit] / REACH_SHARE + 1e-9)
            near[hit] = off[hit] <= REACH_SHARE * across
        found |= near
    return found
