"""A printed part's sharp inside corners, and the corner rule `load` reads them by
(mqucifer/print-shop#407).

At a sharp inside corner, a slot's, a step's or a notch's concave edge with no fillet in the
B-rep, a linear elastic read has no one true figure: it grows as the mesh refines there. The
beam test bed's stepped and notched beams, printed, held at least `CORNER_FACTOR` times the load
the as-printed read predicted they'd fail at, and broke where it put their worst figure, at that
corner. So the read finds the right place, and its limit there is far too harsh. The Sponsor
decided to act on that lower bound (mqucifer/print-shop#407): a figure within `CORNER_REACH_MM`
of a sharp concave edge is judged against its limit times `CORNER_FACTOR`, set in `limits`, and
every other figure against its limit, unchanged.

An edge is sharp where its two faces' normals turn by `SHARP_DEG` or more across it: a fillet
meets its faces tangent, turning by nothing. It's concave where the material wraps round it by
more than half a turn: a point just off the edge square to the faces' bisector lies in the part
on both sides (`concave`). Each edge is read at points `STEP_MM` apart along it, and only its
stretches that are sharp and concave are kept, each with how far its faces turn there.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np

from .limits import CORNER_FACTOR

__all__ = [
    "CORNER_FACTOR",
    "CORNER_RADIUS_MM",
    "CORNER_REACH_MM",
    "Corner",
    "concave",
    "nearest",
    "polyline_distance",
    "sharp_concave",
    "turn_deg",
]

#: How far from a sharp concave edge a figure is the corner's, in mm: within it, the read is
#: the singular corner's and grows as the mesh refines; past it, it's the part's own. As the
#: held faces' zone reaches `load.HELD_CORNER_MM` from a held face's singular edge. On the
#: planted slotted bar, read refined, its skin across its layers read twice its limit at the
#: corner, over it out to 1 mm from the edge, and under it from 1.5 mm on, on both meshes.
CORNER_REACH_MM = 2.0
#: The least radius the reply advises rounding a sharp inside corner by, in mm: the finest a
#: read meshes a printed part (`load.HELD_FINEST`), and the radius the planted slotted bar's two
#: meshes read alike at.
CORNER_RADIUS_MM = 1.0
#: The least turn between two faces' normals across an edge for it to be sharp, in degrees:
#: a fillet meets its faces tangent, at none.
SHARP_DEG = 10.0
#: How far apart an edge is read along it, in mm, and how far off it a point is tried for the
#: material round it.
STEP_MM = 0.5
OFF_MM = 0.02


@dataclass
class Corner:
    """A stretch of a sharp concave edge: its points along it, in the assembly's axes, and the
    most its faces' normals turn across it there, in degrees (90 at a slot's square corner)."""

    line: np.ndarray
    turn_deg: float

    def plain(self) -> dict[str, Any]:
        ends = self.line[[0, -1]]
        return {"from": [round(float(v), 3) for v in ends[0]],
                "to": [round(float(v), 3) for v in ends[1]], "turn_deg": round(self.turn_deg, 1)}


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


def sharp_concave(solid: Any) -> list[Corner]:
    """A solid's sharp concave edges, in FreeCAD, each a stretch of an edge between two faces
    where they turn by `SHARP_DEG` or more and the material wraps round it (`concave`). A seam,
    or an edge with one face, is none."""
    import FreeCAD as App
    import Part

    found: list[Corner] = []

    def inside(point: np.ndarray) -> bool:
        return bool(solid.isInside(App.Vector(*map(float, point)), 1e-7, False))

    for edge in solid.Edges:
        faces: list[Any] = []
        for face in solid.ancestorsOfType(edge, Part.Face):
            if not any(face.isSame(f) for f in faces):
                faces.append(face)
        if len(faces) != 2:
            continue
        count = max(3, int(math.ceil(edge.Length / STEP_MM)) + 1)
        run: list[np.ndarray] = []
        most = 0.0
        # Its ends a hair in, so a point off it isn't tried on a third face's boundary.
        low, high = edge.FirstParameter, edge.LastParameter
        nudge = 1e-4 * (high - low)
        for t in np.linspace(low + nudge, high - nudge, count):
            q = edge.valueAt(float(t))
            point = np.array([q.x, q.y, q.z])
            normals = []
            for face in faces:
                u, v = face.Surface.parameter(q)
                n = face.normalAt(u, v)
                normals.append(np.array([n.x, n.y, n.z]))
            turn = turn_deg(*normals)
            if turn >= SHARP_DEG and concave(point, normals[0], normals[1], inside):
                run.append(point)
                most = max(most, turn)
                continue
            if run:
                found.append(Corner(np.array(run), most))
            run, most = [], 0.0
        if run:
            found.append(Corner(np.array(run), most))
    return found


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
