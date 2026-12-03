"""A part measured at a point (mqucifer/print-shop#478): the section through it, the nearest edge
or rounded corner, and how deep it lies under its nearest face, read from the part's STEP in
FreeCAD, in the second image.

The settings study's model chose regions from coordinates and figures alone, never measuring the
part: it couldn't tell a sharp inside corner from the middle of a thick section, nor size a region
to the section it sits in. So, at each point given, in the file's own axes:

- **The section** through it: its shortest chord, as `corners.sections` measures a core's section
  at a corner (the operator's ruling on mqucifer/print-shop#471), stepped `SECTION_STEP_MM` at a
  time `SECTION_WAYS` ways round a half turn, in the planes square to each of the file's own axes
  and to the nearest edge's way: in a wall or an arm its thickness, at a corner block the chord
  across it. `SECTION_MOST_MM` at the most. Second check: each of the same chords cut exactly, a
  line through the point common with the solid in OCCT, the least of them; the stepped chord
  lies short of it by no more than two steps.
- **The nearest edges and rounded faces**, `NEAREST` of them, the nearest first: an edge where its
  faces turn by `corners.SHARP_DEG` or more, concave (an inside corner, `corners.concave`) or
  convex (an outside edge); a cylindrical face, concave or convex (`corners.rounded_inside`), a
  fillet or a round where it turns less than `corners.FILLET_MOST_DEG` round its axis
  (`corners.covered_deg`), else a hole or a round boss; each with its radius, the turn of its
  faces, and its distance, OCCT's exact one. Whether the corner rule reads it, and its reach, is
  `corners.inside_corners`' own reading, the corner `load` judges by (mqucifer/print-shop#407,
  mqucifer/print-shop#449): a sharp concave stretch of an edge, or a fillet under
  `CORNER_RADIUS_MM` tangent to the faces it meets, the nearest point on it within its lines'
  spacing of one of that corner's; never a second rule here, so the two can't drift. A concave
  rounded face that isn't one, as a scoop that meets its faces at an angle, is said as a concave
  face, not an inside corner. Second check: the
  nearest one's distance again from points along it, as `corners.polyline_distance` reads a
  corner's, within their spacing.
- **How deep it lies** under the part's nearest face, OCCT's exact distance, and which face that
  is as it prints, by `--up`: a top or a bottom where its normal is within `FACE_DEG` of the
  layers' axis, else a side, as the study's solid pass reads it (`study.solid.depth_in`). The
  skin there is the caller's to say, from the settings it prints with. Second check: steps from
  the point toward that face, to the first outside the part.

A point just off the part, as a reply's figure's point is, rounded, is measured at the nearest
point of its surface, a hair inside, and how far it was moved is said. One more than
`OFF_MOST_MM` off isn't measured, and is said so, each point answered on its own.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .cae import freecad
from .corners import (
    FILLET_MOST_DEG,
    SHARP_DEG,
    STEP_MM,
    Corner,
    _faces,
    _inside,
    _normal,
    _round_key,
    _span,
    concave,
    covered_deg,
    inside_corners,
    polyline_distance,
    rounded_inside,
    sections,
    turn_deg,
)
from .report import NoAnswer, Report

__all__ = [
    "FACE_DEG",
    "NEAREST",
    "POINTS_MOST",
    "SECTION_MOST_MM",
    "Feature",
    "face_of",
    "least_chord",
    "run",
    "ways_of",
]

#: How far a section's chord is measured from the point each way, in mm: past it, it's said as
#: at least this.
SECTION_MOST_MM = 50.0
#: Its steps, and how many ways round a half turn: `corners.sections`' own.
SECTION_STEP_MM = 0.1
SECTION_WAYS = 8
#: How many of the nearest edges and rounded faces are said, the nearest first.
NEAREST = 3
#: The most points one `measure` reads.
POINTS_MOST = 8
#: A face whose normal lies within this of the layers' axis, in degrees, is a top or a bottom as
#: the part prints; past it, a side: `study.solid.FACE_DEG`.
FACE_DEG = 45.0
#: Faces this near a point's nearest, in mm, are as near: at an edge, the side's is taken.
TIE_MM = 1e-6
#: How far inside its surface a point off the part is measured, in mm.
INSIDE_MM = 0.01
#: The depth's second check steps this far at a time, in mm, and agrees within two of them.
DEPTH_STEP_MM = 0.01
#: A point further off the part than this, in mm, isn't measured: it isn't the part's.
OFF_MOST_MM = 2.0
#: The nearest edge's second check reads its points this close to the edge's own curve, in mm.
EDGE_DEFLECTION_MM = 0.005
#: And a rounded face's at this spacing at the most across it, in mm, so many points at the most
#: each way.
FACE_SPACING_MM = 0.05
FACE_POINTS_MOST = 400
#: A feature's nearest point is on one of `corners.inside_corners`' corners where it's this near
#: its line, in mm: a sharp edge's points along it, a fillet's lines `corners.STEP_MM` apart round
#: it at the most.
EDGE_ON_MM = 0.02
ROUND_ON_MM = STEP_MM / 2 + 0.02


@dataclass
class Feature:
    """An edge where its faces turn, or a cylindrical face: what it is, and where."""

    #: `edge`, `rounded` (a fillet or a round, less than `FILLET_MOST_DEG` round), `hole` or
    #: `pin` (a cylinder all the way round, concave or convex).
    kind: str
    concave: bool
    #: How far its faces' normals turn across it, or round it, in degrees.
    turn_deg: float
    #: Its radius, 0 for a sharp edge.
    radius_mm: float
    #: FreeCAD's edge or face, which its distance is read from.
    shape: Any = field(repr=False, default=None)
    #: Its way: an edge's at its middle, a cylinder's axis.
    way: np.ndarray | None = field(repr=False, default=None)

    def said(self, corner: Corner | None = None) -> str:
        """In words: an inside corner only where `corners.inside_corners` reads one there,
        `corner`, or one rounded too large for the corner rule to read."""
        if self.kind == "edge":
            what = "a sharp inside corner" if self.concave else "a sharp outside edge"
            return f"{what}, its faces turning {self.turn_deg:.0f}°"
        if self.kind == "rounded":
            if self.concave and corner is None:
                return (f"a concave rounded face of {self.radius_mm:.3g} mm radius, turning "
                        f"{self.turn_deg:.0f}°, not an inside corner the corner rule reads")
            what = "an inside corner" if self.concave else "an outside edge"
            return (f"{what} rounded at {self.radius_mm:.3g} mm radius, turning "
                    f"{self.turn_deg:.0f}°")
        what = "a hole" if self.concave else "a round boss"
        return f"{what} of {self.radius_mm:.3g} mm radius"


def face_of(normal: np.ndarray, up: str | None) -> str:
    """A face as the part prints, by its outward normal against the layers' axis `up`: `top` or
    `bottom` within `FACE_DEG` of it, else `side`."""
    axis_name = (up or "").lstrip("+-")
    if axis_name not in ("x", "y", "z"):
        return "side"
    sign = -1.0 if (up or "").startswith("-") else 1.0
    n = np.asarray(normal, dtype=float)
    facing = sign * float(n["xyz".index(axis_name)]) / max(float(np.linalg.norm(n)), 1e-12)
    if abs(facing) >= math.cos(math.radians(FACE_DEG)):
        return "top" if facing > 0 else "bottom"
    return "side"


def ways_of(along: np.ndarray, ways: int = SECTION_WAYS) -> np.ndarray:
    """The ways `corners.sections` measures a chord in, in the plane square to `along`: `ways`
    round a half turn, in its own frame."""
    along = np.asarray(along, dtype=float) / np.linalg.norm(along)
    other = np.array([1.0, 0, 0]) if abs(along[0]) < 0.9 else np.array([0.0, 1, 0])
    first = np.cross(along, other)
    first /= np.linalg.norm(first)
    second = np.cross(along, first)
    return np.array([math.cos(math.pi * k / ways) * first + math.sin(math.pi * k / ways) * second
                     for k in range(ways)])


def least_chord(point: np.ndarray, alongs: list[np.ndarray], inside: Any,
                most: float = SECTION_MOST_MM) -> tuple[float, int]:
    """The part's least section through `point`, in mm, as `corners.sections` measures it in the
    plane square to each of `alongs`, and which of them it's in."""
    found = [float(sections(np.asarray(point, dtype=float)[None, :], np.asarray(a)[None, :],
                            inside, most, SECTION_STEP_MM, SECTION_WAYS)[0]) for a in alongs]
    k = int(np.argmin(found))
    return found[k], k


def _vector(App: Any, point: Any) -> Any:
    return App.Vector(*(float(v) for v in point))


def _array(q: Any) -> np.ndarray:
    return np.array([q.x, q.y, q.z], dtype=float)


def _outward(face: Any, q: Any, inside: Any) -> np.ndarray:
    """A face's normal at `q`, pointing out of the part."""
    n = _normal(face, q)
    n = n / max(float(np.linalg.norm(n)), 1e-12)
    return -n if inside(_array(q) + 0.02 * n) else n


def features(solid: Any, Part: Any) -> list[Feature]:
    """A solid's edges where its faces turn by `SHARP_DEG` or more at their middles, concave or
    convex, and its cylindrical faces, each with its radius and its turn."""
    inside = _inside(solid)
    found: list[Feature] = []
    for edge in solid.Edges:
        faces = _faces(solid, edge)
        if len(faces) != 2:
            continue
        t = (edge.FirstParameter + edge.LastParameter) / 2
        q = edge.valueAt(t)
        normals = [_normal(face, q) for face in faces]
        turn = turn_deg(*normals)
        if turn < SHARP_DEG:
            continue
        tangent = edge.tangentAt(t)
        found.append(Feature("edge", concave(_array(q), normals[0], normals[1], inside), turn, 0.0,
                             edge, _array(tangent)))
    rounds = [f for f in solid.Faces if isinstance(f.Surface, Part.Cylinder)]
    spans: dict[tuple[Any, ...], list[tuple[float, float]]] = {}
    for face in rounds:
        spans.setdefault(_round_key(face.Surface), []).append(_span(face))
    for face in rounds:
        surface = face.Surface
        u0, u1, v0, v1 = face.ParameterRange
        middle = face.valueAt((u0 + u1) / 2, (v0 + v1) / 2)
        axis = _array(surface.Axis)
        inner = rounded_inside(_array(middle), _array(surface.Center), axis, inside)
        whole = covered_deg(spans[_round_key(surface)]) >= FILLET_MOST_DEG
        kind = ("hole" if inner else "pin") if whole else "rounded"
        found.append(Feature(kind, inner, math.degrees(u1 - u0), float(surface.Radius), face,
                             axis / max(float(np.linalg.norm(axis)), 1e-12)))
    return found


def corner_of(feature: Feature, at: np.ndarray, corners: list[Corner]) -> Corner | None:
    """The corner of `corners.inside_corners` a concave feature's point `at` lies on, the one
    `load`'s corner rule judges by: of its kind, sharp or of its radius, within `EDGE_ON_MM` or
    `ROUND_ON_MM` of its line. None where none is, as a convex one never is."""
    if not feature.concave or feature.kind not in ("edge", "rounded"):
        return None
    near = EDGE_ON_MM if feature.kind == "edge" else ROUND_ON_MM
    found = [(float(polyline_distance(np.asarray(at, dtype=float)[None, :], c.line)[0]), k)
             for k, c in enumerate(corners)
             if abs(c.radius_mm - (0.0 if feature.kind == "edge" else feature.radius_mm)) < 1e-6]
    if not found:
        return None
    off, k = min(found)
    return corners[k] if off <= near else None


def _sampled(feature: Feature) -> tuple[np.ndarray, float]:
    """Points along a feature, and how far a point's distance from them may lie past its exact
    one: an edge's within `EDGE_DEFLECTION_MM` of its curve, a face's on a grid."""
    shape = feature.shape
    if feature.kind == "edge":
        points = np.array([_array(q) for q in shape.discretize(Deflection=EDGE_DEFLECTION_MM)])
        return points, 2 * EDGE_DEFLECTION_MM + 1e-6
    u0, u1, v0, v1 = shape.ParameterRange
    across = feature.radius_mm * (u1 - u0)
    long = v1 - v0
    nu = min(FACE_POINTS_MOST, max(2, int(math.ceil(across / FACE_SPACING_MM)) + 1))
    nv = min(FACE_POINTS_MOST, max(2, int(math.ceil(long / FACE_SPACING_MM)) + 1))
    points = np.array([_array(shape.valueAt(float(u), float(v)))
                       for u in np.linspace(u0, u1, nu) for v in np.linspace(v0, v1, nv)])
    spacing = math.hypot(across / (nu - 1), long / (nv - 1))
    return points, spacing / 2 + 1e-6


def _exact_chord(solid: Any, Part: Any, App: Any, point: np.ndarray, way: np.ndarray,
                 most: float) -> float:
    """The chord through `point` along `way`, OCCT's: a line through it common with the solid,
    its piece through the point, `most` each way at the most."""
    a, b = point - most * way, point + most * way
    line = Part.LineSegment(_vector(App, a), _vector(App, b)).toShape()
    common = solid.common(line)
    best = 0.0
    for edge in common.Edges:
        ends = [_array(v.Point) for v in edge.Vertexes]
        if len(ends) != 2:
            continue
        s = sorted(float((e - point) @ way) for e in ends)
        if s[0] - 1e-6 <= 0.0 <= s[1] + 1e-6:
            best = max(best, min(s[1], most) - max(s[0], -most))
    return best


@dataclass
class Measured:
    """One point's measures, and its second checks."""

    asked: list[float]
    at: list[float]
    moved_mm: float
    section_mm: float
    section_capped: bool
    section_normal: list[float]
    exact_section_mm: float
    section_way: list[float]
    depth_mm: float
    face: str
    face_normal: list[float]
    stepped_depth_mm: float | None
    nearest: list[dict[str, Any]]
    sampled_mm: float | None
    sampled_band_mm: float | None
    problems: list[str] = field(default_factory=list)

    def plain(self) -> dict[str, Any]:
        return {"asked": self.asked, "at": self.at, "moved_mm": self.moved_mm,
                "section_mm": self.section_mm, "section_capped": self.section_capped,
                "section_normal": self.section_normal,
                "section_exact_mm": self.exact_section_mm, "section_way": self.section_way,
                "depth_mm": self.depth_mm, "face": self.face, "face_normal": self.face_normal,
                "depth_stepped_mm": self.stepped_depth_mm, "nearest": self.nearest,
                "nearest_sampled_mm": self.sampled_mm, "problems": self.problems}


class OffPart(ValueError):
    """A point further off the part than `OFF_MOST_MM`: not the part's, so not measured."""

    def __init__(self, off_mm: float, why: str) -> None:
        super().__init__(why)
        self.off_mm = off_mm


def _round3(values: Any) -> list[float]:
    return [round(float(v), 3) + 0.0 for v in values]


def measure_point(solid: Any, Part: Any, App: Any, found: list[Feature], asked: np.ndarray,
                  up: str | None, corners: list[Corner] | None = None) -> Measured:
    """One point measured on `solid`, its features `found` (`features`) and its inside corners
    as the corner rule reads them (`corners.inside_corners`).

    Raises:
        OffPart: Where it lies more than `OFF_MOST_MM` off the part.
    """
    inside = _inside(solid)
    vertex = Part.Vertex(_vector(App, asked))
    faces = [(float(f.distToShape(vertex)[0]), f) for f in solid.Faces]
    nearest = min(d for d, _ in faces)
    point, moved = np.asarray(asked, dtype=float), 0.0
    if not inside(point):
        if nearest > OFF_MOST_MM:
            raise OffPart(nearest, f"({', '.join(f'{v:g}' for v in asked)}) lies {nearest:.2f} mm "
                                   f"off the part, past {OFF_MOST_MM:g} mm: it isn't the part's")
        face = min(faces, key=lambda df: df[0])[1]
        on = _array(face.distToShape(vertex)[1][0][0])
        point = on - INSIDE_MM * _outward(face, _vector(App, on), inside)
        moved = float(np.linalg.norm(point - asked))
        vertex = Part.Vertex(_vector(App, point))
        faces = [(float(f.distToShape(vertex)[0]), f) for f in solid.Faces]
        nearest = min(d for d, _ in faces)
    # The depth, and which face: a side where it ties with a top or a bottom.
    tied = [f for d, f in faces if d <= nearest + TIE_MM]
    named = []
    for face in tied:
        q = face.distToShape(vertex)[1][0][0]
        normal = _outward(face, q, inside)
        named.append((face_of(normal, up), normal, _array(q)))
    which = next(n for kind in ("side", "top", "bottom") for n in named if n[0] == kind)
    problems: list[str] = []
    stepped: float | None = None
    if nearest > 2 * DEPTH_STEP_MM:
        way = which[2] - point
        way /= np.linalg.norm(way)
        steps = 0
        while inside(point + (steps + 1) * DEPTH_STEP_MM * way) \
                and steps * DEPTH_STEP_MM <= nearest + 1.0:
            steps += 1
        stepped = round((steps + 0.5) * DEPTH_STEP_MM, 3)
        if abs(stepped - nearest) > 2 * DEPTH_STEP_MM:
            problems.append(f"its depth is {nearest:.3f} mm by OCCT and {stepped:.3f} mm stepped "
                            "toward that face")
    # The nearest edges and rounded faces.
    distances = []
    for feature in found:
        d, pairs, _ = feature.shape.distToShape(vertex)
        distances.append((float(d), _array(pairs[0][0]), feature))
    distances.sort(key=lambda x: x[0])
    near = []
    for d, q, f in distances[:NEAREST]:
        corner = corner_of(f, q, corners or [])
        near.append({"what": f.said(corner), "kind": f.kind, "concave": f.concave,
                     "turn_deg": round(f.turn_deg, 1), "radius_mm": round(f.radius_mm, 3),
                     "distance_mm": round(d, 3), "nearest_at": _round3(q),
                     "corner_rule": corner is not None,
                     "reach_mm": round(corner.reach_mm, 3) if corner is not None else None})
    sampled = band = None
    if distances:
        d, _, feature = distances[0]
        points, band = _sampled(feature)
        sampled = float(polyline_distance(point[None, :], points)[0]) if feature.kind == "edge" \
            else float(np.linalg.norm(points - point, axis=1).min())
        if sampled < d - 1e-6 or sampled - d > band:
            problems.append(f"the nearest, {near[0]['what']}, is {d:.3f} mm off by OCCT and "
                            f"{sampled:.3f} mm from its points, past {band:.3f} mm")
    # The section: in the planes square to each own axis, and to the nearest's way.
    alongs = [np.eye(3)[k] for k in range(3)]
    if distances and distances[0][2].way is not None:
        alongs.append(np.asarray(distances[0][2].way, dtype=float))

    def held(points: np.ndarray) -> np.ndarray:
        return np.array([inside(p) for p in np.asarray(points)], dtype=bool)

    chord, k = least_chord(point, alongs, held)
    exact = [(_exact_chord(solid, Part, App, point, w, SECTION_MOST_MM), w)
             for w in ways_of(alongs[k])]
    least_exact, way = min(exact, key=lambda e: e[0])
    if not (least_exact - 2 * SECTION_STEP_MM - 1e-6 <= chord <= least_exact + 1e-6):
        problems.append(f"its section is {chord:.2f} mm stepped and {least_exact:.3f} mm by OCCT "
                        "in the same plane")
    return Measured(_round3(asked), _round3(point), round(moved, 3), round(chord, 2),
                    chord >= SECTION_MOST_MM - 1e-6, _round3(alongs[k]), round(least_exact, 3),
                    _round3(way), round(nearest, 3), which[0], _round3(which[1]), stepped, near,
                    None if sampled is None else round(sampled, 3),
                    None if band is None else round(band, 4), problems)


def said(one: Measured) -> str:
    """A point's measures in a line."""
    at = ", ".join(f"{v:g}" for v in one.at)
    moved = f" (moved {one.moved_mm:.2f} mm onto the part)" if one.moved_mm else ""
    capped = "at least " if one.section_capped else ""
    near = one.nearest[0] if one.nearest else None
    corner = (f"; nearest, {near['what']}, {near['distance_mm']:.2f} mm off"
              + (", which the corner rule reads" if near["corner_rule"] else "")) if near else ""
    return (f"({at}){moved}: section {capped}{one.section_mm:.2f} mm, {one.depth_mm:.2f} mm "
            f"under its nearest face, a {one.face}{corner}")


def run(args: Any, report: Report) -> None:
    App, Part = freecad("measure")
    if not args.file.lower().endswith((".step", ".stp")):
        raise NoAnswer("measure reads a STEP file: an STL has no edges or faces to measure from")
    points = list(args.at or ())
    if not points:
        raise NoAnswer("give a point to measure at: --at X,Y,Z")
    if len(points) > POINTS_MOST:
        raise NoAnswer(f"measure reads {POINTS_MOST} points at the most, not {len(points)}")
    shape = Part.read(args.file)
    solids = list(shape.Solids)
    if not solids:
        raise NoAnswer(f"{args.file} holds no solid")
    by_solid: dict[int, tuple[list[Feature], list[Corner]]] = {}
    measured: list[Measured] = []
    answers: list[dict[str, Any]] = []
    for point in points:
        asked = np.asarray(point, dtype=float)
        vertex = Part.Vertex(_vector(App, asked))
        k = min(range(len(solids)), key=lambda i: float(solids[i].distToShape(vertex)[0]))
        if k not in by_solid:
            # Its inside corners as the corner rule reads them, `load`'s own reading.
            by_solid[k] = (features(solids[k], Part), inside_corners(solids[k]))
        try:
            one = measure_point(solids[k], Part, App, by_solid[k][0], asked, args.up,
                                by_solid[k][1])
        except OffPart as exc:
            # Each point answered on its own: one off the part keeps none of the others.
            answers.append({"asked": _round3(asked), "off_mm": round(exc.off_mm, 3),
                            "not_measured": str(exc)})
            report.line(str(exc))
            continue
        measured.append(one)
        answers.append(one.plain())
        report.line(said(one))
        report.second(
            f"({', '.join(f'{v:g}' for v in one.at)}): section {one.exact_section_mm:.3f} mm by "
            f"OCCT, the least chord cut exactly in the same plane; depth "
            + (f"{one.stepped_depth_mm:.3f} mm stepped toward its face"
               if one.stepped_depth_mm is not None else "none to step, on its face")
            + (f"; the nearest {one.sampled_mm:.3f} mm from its points"
               if one.sampled_mm is not None else ""))
    report.numbers["points"] = answers
    report.numbers["up"] = args.up
    wrong = [f"({', '.join(f'{v:g}' for v in m.at)}): {p}" for m in measured for p in m.problems]
    off = len(answers) - len(measured)
    if not measured:
        raise NoAnswer(f"none of the {len(answers)} point(s) lies on the part: "
                       + "; ".join(a["not_measured"] for a in answers))
    if wrong:
        report.verdict("DISAGREE", "; ".join(wrong))
    else:
        report.verdict("OK", f"{len(measured)} point(s) measured, each read two ways"
                       + (f"; {off} off the part, not measured" if off else ""))
