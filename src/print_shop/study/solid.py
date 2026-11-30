"""A settings study's solid pass: where the part gives first, read solid, before any as-printed
read (mqucifer/print-shop#403).

The as-printed read (`load` of the part as sliced, mqucifer/print-shop#363) did two jobs at once:
finding where a part gives first, and comparing which settings hold it best. On a real part it
takes over an hour. The usual practice splits them: a fast read of the solid part finds where
the stress concentrates, and walls, infill and modifiers are placed there; only the comparison
needs the as-printed read. The Sponsor, 2026-11-29, kept the as-printed read and added a solid
pass first. So:

- **The pass** (`SolidPass`): before any as-printed read, the part is read solid under each case
  (`load`'s solid read, the part's `print` left out), in minutes. It's outside the study's
  budget of strength reads, and never a verdict on printed strength: a solid part's figures
  aren't a printed part's.
- **Its places** (`places`): each figure's worst point, a pull across the layers and a stretch
  any way under each case, taken to the part's own axes, and each joint's nearest figure; a
  point within `PLACE_MM` of another of the same kind is the same place, under every case it
  gives in. Each with its share of the limit read solid, its way, its case, and how deep it lies
  under the part's nearest face (`depth_in`): within the defaults' skin there (the walls'
  thickness at a side face, the shells' at the top or the bottom) it's near the surface, the
  skin's, which the walls or shells target; past it, deep, the core's, which the infill does.
  A modifier region at one may take any settings: it's placed by where, not by what.
- **Where the reads disagree** (`disagreement`): an as-printed read's worst more than `FAR_MM`
  from every place the solid pass named, or at a joint it didn't name, is said, and its place
  is targeted too. One within `FAR_MM` of a place but of the other kind, its core where the
  solid pass read its skin or the other way, is said too, and the as-printed kind chooses what
  targets that place: as a solid part's worst lies at its surface, the solid pass rarely says
  deep. Either is the evidence of which way of finding places is right.
- **A case the solid pass had no answer under**, where it answered others, is read as before
  under that case alone: what gives first there is the defaults' as-printed read's, and each
  read's since that fails (`SolidPass.unread`).

Nothing here runs Orca or `load`: it reads replies, as the loop gives them.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from print_shop.bench.as_printed import wall_thickness
from print_shop.bench.printed import Region, Settings
from print_shop.study.candidate import DEFAULTS
from print_shop.study.reading import Case, CaseRead
from print_shop.study.strategy import PLACE_MM, GivesFirst, joint_of, reaches

__all__ = [
    "FAR_MM",
    "SOLID",
    "Depth",
    "Disagreement",
    "SolidLoading",
    "SolidPass",
    "depth_in",
    "disagreement",
    "places",
    "skin_mm",
]

#: An as-printed worst further than this from every place the solid pass named, in mm, is
#: somewhere else: past one place's reach (`strategy.PLACE_MM`), the reads disagree.
FAR_MM = PLACE_MM
#: What a place of the solid pass is said to be found in.
SOLID = "the solid pass"
#: A face whose normal lies within this of the layers' axis, in degrees, is a top or a bottom
#: as the part prints, its shells'; past it, a side, its walls'.
FACE_DEG = 45.0

Point = tuple[float, float, float]
#: How deep a point of the part lies under its nearest face, in mm, and which face that is as
#: it prints (`side`, `top` or `bottom`); None where it can't be said.
Depth = Callable[[Point], tuple[float, str] | None]
#: How the part is read solid under one case: the case, the part's layers' axis as its pose
#: stands it up (`+z`), and a folder; `load`'s saved record (`BenchLoad.solid`).
SolidLoading = Callable[[Case, str, Path], dict[str, Any]]
#: A part's placement: its points from the assembly's axes to its own, and its joints' regions.
Placing = tuple[Callable[[Point], Point], Sequence[Region]]


#: Faces this near a point's nearest, in mm, are as near: at an edge, the side's is taken.
TIE_MM = 1e-6


def depth_in(mesh: Any, up: str | None) -> Depth:
    """How deep a point lies under `mesh`'s nearest face, and which face, by its normal against
    the layers' axis `up` (`+z`, `-y`, ... in the part's own axes) as it prints: each triangle's
    closest point to it, all at once (`trimesh.triangles.closest_point`), with no spatial index
    to build. A point at an edge, as near a side as a top or a bottom, is the side's: its walls
    run along it, past either skin's depth there."""
    import numpy as np
    from trimesh.triangles import closest_point

    axis_name = (up or "").lstrip("+-")
    axis = "xyz".index(axis_name) if axis_name in ("x", "y", "z") else None
    sign = -1.0 if (up or "").startswith("-") else 1.0
    upright = math.cos(math.radians(FACE_DEG))

    def face_of(normal: Any) -> str:
        if axis is not None:
            facing = sign * float(normal[axis])
            if abs(facing) >= upright:
                return "top" if facing > 0 else "bottom"
        return "side"

    def depth(point: Point) -> tuple[float, str] | None:
        try:
            triangles = np.asarray(mesh.triangles, dtype=float)
            where = np.asarray(point, dtype=float)
            closest = closest_point(  # type: ignore[no-untyped-call]
                triangles, np.tile(where, (len(triangles), 1)))
            distance = np.linalg.norm(closest - where, axis=1)
            nearest = float(distance.min())
            tied = np.flatnonzero(distance <= nearest + TIE_MM)
            faces = {face_of(mesh.face_normals[int(k)]) for k in tied}
        except Exception:  # noqa: BLE001 - a point that can't be placed has no depth
            return None
        face = next(f for f in ("side", "top", "bottom") if f in faces)
        return round(nearest, 3), face

    return depth


def skin_mm(defaults: Settings, face: str) -> float:
    """How deep the defaults' skin is under a face, in mm: the walls' thickness at a side, n of
    Orca's bead spacings (`as_printed.wall_thickness`), and the top or bottom shells' layers."""
    layer = float(defaults.layer_height or 0.2)
    if face == "top":
        return round(float(defaults.top or 0) * layer, 3)
    if face == "bottom":
        return round(float(defaults.bottom or 0) * layer, 3)
    return round(wall_thickness(int(defaults.walls or 0), float(defaults.line_width or 0.45),
                                layer), 3)


def places(reads: Sequence[CaseRead], defaults: Settings,
           own: Callable[[Point], Point] | None = None, joints: Sequence[Region] = (),
           depth: Depth | None = None, main: str = "",
           others: Mapping[str, Placing] | None = None) -> list[GivesFirst]:
    """The places the part gives first read solid, the highest share first: each case's worst
    pull across the layers and stretch any way, by its point taken to the part's own axes by
    `own` (a part identical to it sharing the study by its own placement, in `others`), at a
    joint where it lies in one's region (`strategy.reaches`); and each joint's nearest figure.
    Near its surface, within the defaults' skin at its nearest face, a point is its skin's;
    deep, its core's; where `depth` can't say, the part's (`solid`). Two of one kind within
    `PLACE_MM` of each other are one place, under each case they give in. Only cases with an
    answer, OK or FAIL, are read: their verdict is the solid part's, never the printed one's."""
    found: list[GivesFirst] = []
    for read in reads:
        if read.verdict not in ("OK", "FAIL"):
            continue
        for figure in read.figures:
            if not math.isfinite(figure.share) or figure.share <= 0:
                continue
            if figure.kind == "joint":
                found.append(GivesFirst(SOLID, "joint", "", read.case, figure.share, "one",
                                        joint=figure.name, solid=True))
                continue
            if figure.kind not in ("solid", "skin", "core") or figure.where is None \
                    or len(figure.where) != 3:
                continue
            to_own, regions = (others or {}).get(figure.name, (own or (lambda p: p), joints))
            raw = to_own((float(figure.where[0]), float(figure.where[1]),
                          float(figure.where[2])))
            at: Point = (float(raw[0]), float(raw[1]), float(raw[2]))
            joint = next((r.name for r in regions if reaches(r, at)), "")
            deep = depth(at) if depth is not None else None
            what, depth_mm, face, skin = "solid", None, "", None
            if deep is not None:
                depth_mm, face = deep
                skin = skin_mm(defaults, face)
                what = "skin" if depth_mm <= skin else "core"
            way = "" if figure.across is None else ("across" if figure.across else "along")
            part = figure.name if figure.name and figure.name != main else ""
            found.append(GivesFirst(SOLID, what, way, read.case, figure.share, "one", at, joint,
                                    "", part, solid=True, depth_mm=depth_mm, face=face,
                                    skin_mm=skin))
    kept: list[GivesFirst] = []
    for place in sorted(found, key=lambda g: -g.share):
        same = next((k for k, other in enumerate(kept) if _same_place(place, other)), None)
        if same is None:
            kept.append(place)
            continue
        other = kept[same]
        if place.case not in other.case.split(", "):
            kept[same] = replace(other, case=f"{other.case}, {place.case}")
    return kept


def _same_place(a: GivesFirst, b: GivesFirst) -> bool:
    if a.what != b.what or a.part != b.part:
        return False
    if a.at is None or b.at is None:
        return a.at is None and b.at is None and a.joint == b.joint
    return math.dist(a.at, b.at) <= PLACE_MM


@dataclass
class SolidPass:
    """The solid pass: each case's reply, read solid, and the places it names."""

    cases: list[CaseRead] = field(default_factory=list)
    places: list[GivesFirst] = field(default_factory=list)
    seconds: float = 0.0
    #: Why it read nothing at all, where it didn't, as a study cut off before it began.
    error: str = ""

    def unread(self) -> list[str]:
        """The cases it had no answer under, by name."""
        return [c.case for c in self.cases if c.verdict not in ("OK", "FAIL")]

    def unanswered(self) -> list[str]:
        """Each case it had no answer under, and why."""
        return [f"{c.case}: {c.verdict}, {c.why}"[:300] for c in self.cases
                if c.verdict not in ("OK", "FAIL")]

    def said(self, each: bool = True) -> list[str]:
        """The pass in words: how long it took, each place (unless not `each`, where they're
        said with what targets them), and each case with no answer."""
        head = (f"The solid pass: the part read solid under each of its {len(self.cases)} cases "
                f"before any as-printed read, in {self.seconds / 60:.1f} min, outside the budget "
                "of strength reads. It says where the part gives first, never whether it holds "
                "as printed.")
        if self.error:
            return [head, f"- it read nothing: {self.error}"]
        lines = [head]
        if not self.places:
            lines.append("- it named no place: what gives first is read from the defaults' "
                         "as-printed read")
        elif each:
            lines += [f"- {p.said()}" for p in self.places]
        under = ("; under it, what gives first is read from the as-printed reads as before: the "
                 "defaults', and each read's since that fails") if self.places else ""
        lines += [f"- no answer under {line}{under}" for line in self.unanswered()]
        return lines

    def plain(self) -> dict[str, Any]:
        return {"seconds": self.seconds, "error": self.error,
                "places": [p.plain() for p in self.places],
                "cases": [c.plain() for c in self.cases],
                "fallback_cases": self.unread() if self.places else [], "said": self.said()}


@dataclass(frozen=True)
class Disagreement:
    """An as-printed read's worst far from every place the solid pass named, or at one of them
    but of the other kind."""

    #: The candidate it was read of.
    reading: str
    first: GivesFirst
    #: How far it lies from the nearest place of the solid pass's with a point, in mm: None
    #: where none of its part has one.
    nearest_mm: float | None
    #: `place`: far from every one; `kind`: at the places `near`, each of the other kind.
    kind: str = "place"
    near: tuple[GivesFirst, ...] = ()

    def said(self) -> str:
        whose = "the defaults'" if self.reading == DEFAULTS else f"{self.reading}'s"
        if self.kind == "kind":
            read = "; ".join(f"{p.what_said()} at ({', '.join(f'{v:g}' for v in p.at or ())})"
                             for p in self.near)
            return (f"{whose} worst as printed is {self.first.what_said()}, "
                    f"{self.nearest_mm:.0f} mm from a place the solid pass named, where it read "
                    f"{read}: the reads disagree in kind, so the as-printed kind chooses what "
                    f"targets it there. {self.first.said()}")
        if self.first.joint and self.first.at is None:
            where = f"at the joint {self.first.joint}, which the solid pass didn't name"
        elif self.nearest_mm is None:
            where = "where the solid pass named no place of its part"
        else:
            where = (f"{self.nearest_mm:.0f} mm from the nearest place the solid pass named, "
                     f"past {FAR_MM:g} mm")
        return (f"{whose} worst as printed lies {where}: the reads disagree, so its place is "
                f"targeted too. {self.first.said()}")

    def plain(self) -> dict[str, Any]:
        return {"reading": self.reading, "nearest_mm": self.nearest_mm, "kind": self.kind,
                "near": [p.plain() for p in self.near], "first": self.first.plain(),
                "said": self.said()}


def disagreement(first: GivesFirst | None, named: Sequence[GivesFirst],
                 far: float = FAR_MM) -> Disagreement | None:
    """Whether an as-printed read's worst, `first`, lies far from every place the solid pass
    named of its part: more than `far` mm from each point, or at a joint none is at, a joint
    and each region round it being one (`strategy.joint_of`: `bar+post-bolt-1` is
    `bar+post`'s). Or, within `far` of places of the skin's or the core's, whether it's of the
    other kind than every one of them: a `kind` disagreement, naming them. None where it's near
    one of its kind, or has no place to compare (the case's own figure)."""
    if first is None or (first.at is None and not first.joint):
        return None
    mine = [p for p in named if p.part == first.part]
    if first.joint and any(p.joint and joint_of(p.joint) == joint_of(first.joint)
                           for p in mine):
        return None
    points = [p for p in mine if p.at is not None]
    if first.at is None or not points:
        return Disagreement(first.of, first, None)
    at = first.at
    nearest = min(math.dist(at, p.at) for p in points if p.at is not None)
    if nearest > far:
        return Disagreement(first.of, first, round(nearest, 1))
    near = [p for p in points if p.at is not None and math.dist(at, p.at) <= far
            and p.what in ("skin", "core")]
    if first.what in ("skin", "core") and near and all(p.what != first.what for p in near):
        closest = min(math.dist(at, p.at) for p in near if p.at is not None)
        return Disagreement(first.of, first, round(closest, 1), "kind", tuple(near))
    return None
