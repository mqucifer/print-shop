"""A printed part's mesh read as Orca prints it: each element skin, core, or a share of each
(mqucifer/print-shop#363).

`load` meshes a printed part as it meshes a solid one, and then reads each element by where it
lies in the part's own layers. A point is core where Orca lays sparse infill in the layer it
prints in, and skin anywhere else (`Layered.core`): the layer's section, each face of it offset
in by its walls, opened as Orca opens it before it lays infill, less what its top and bottom
shells take, grown across the layer as Orca grows them (`as_printed.layer_core`). So its walls
are a distance in its layer's plane, and its shells a distance along its layers; a thin spot is
all skin by itself, and nothing is refused for its shape. An element's share of core is its 64
points', the middles of its 8 sub-tetrahedra's 8 each (`shares`), as STORMFEA reads an
element's share of its walls' band from sub-tetrahedra (MIT,
github.com/micahtstoll-ai/STORMFEA; its idea, not its code).

An element that's part skin and part core is a blend of the two, and the blend is the weaker
one: the Reuss bound, skin and core in series, their compliances added by their shares
(`reuss`). Voigt's, their stiffnesses added, is the stiffest any mix of them can be, and a
part read by it could read stiffer and stronger than it prints. Each blend's strength is read
from the weaker side too: the element against the core's limits, and against the skin's.
Elements are blended in 17 steps of share, a sixteenth apart, toward core, one CalculiX set each.

The mesh is checked against the layers it's read by (`checked`): at each of the planes
`as_printed.heights` picks, each element crossing the plane is held to the layer's own share
of core across its section there, the share short and the share over, as a share of its walls
along the outline, to `as_printed.SHORT` and `as_printed.AGREE`. That's how well the mesh
resolves the walls, and a finer mesh near the part's faces (`load`) is what meets it.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import as_printed, slices
from .printed import Cylinder, Layers, Mesh, Printed, Region, Settings
from .report import NoAnswer

#: How many steps of share the mixed elements are blended in, past skin, each stepped toward
#: core, the soft side (`step_of`): sixteenths, as eighths read the planted 60% beam 8.9% softer
#: than the sandwich formula, past its 8%, sixteenths 5.7% and thirty-seconds 4.1%, each in the
#: same seconds (mqucifer/print-shop#363's review).
STEPS = 16
#: How far a polygon of a layer's sparse area may be from its curves, in mm.
POLYGON = 1e-3


@dataclass(frozen=True)
class Cell:
    """A piece of a printed part with one set of settings: its name, its settings, and the
    regions round it, in order."""

    name: str
    settings: Settings
    regions: tuple[str, ...]

    @property
    def walls_mm(self) -> float:
        s = self.settings
        return as_printed.wall_thickness(int(s.walls or 0), float(s.line_width or 0),
                                         float(s.layer_height or 0))  # fmt: skip

    @property
    def top_mm(self) -> float:
        return float(self.settings.top or 0) * float(self.settings.layer_height or 0)

    @property
    def bottom_mm(self) -> float:
        return float(self.settings.bottom or 0) * float(self.settings.layer_height or 0)


def _rings(faces: list[Any], first: int, second: int) -> list[np.ndarray]:
    """Each wire of faces in a layer's plane as a closed polygon, in its two axes there."""
    rings = []
    for face in faces:
        for wire in face.Wires:
            points = wire.discretize(Deflection=POLYGON)
            rings.append(np.array([(p[first], p[second]) for p in points]))
    return rings


def inside(rings: list[np.ndarray], points: np.ndarray) -> np.ndarray:
    """Which of `points`, in a layer's two axes, lie inside `rings`, by the even-odd rule: a
    face's holes are rings of their own, so a point in one is crossed twice."""
    hit = np.zeros(len(points), dtype=bool)
    if not len(points):
        return hit
    x, y = points[:, 0][:, None], points[:, 1][:, None]
    for ring in rings:
        a, b = ring, np.roll(ring, -1, axis=0)
        ax, ay, bx, by = a[:, 0][None], a[:, 1][None], b[:, 0][None], b[:, 1][None]
        straddles = (ay > y) != (by > y)
        with np.errstate(divide="ignore", invalid="ignore"):
            cross = ax + (y - ay) * (bx - ax) / (by - ay)
        hit ^= (straddles & (x < cross)).sum(axis=1) % 2 == 1
    return hit


@dataclass
class Layered:
    """A printed part read layer by layer as Orca slices it, in its own axes: which cell each
    point is in, and whether it's core there (mqucifer/print-shop#363)."""

    part: Any
    printed: Printed
    layers: int
    name: str
    folder: Path
    cells: list[Cell] = field(default_factory=list)
    #: Each region's solid, in Orca's order: the height ranges first, then the volumes.
    regions: list[tuple[Region, Any]] = field(default_factory=list)
    #: Each layer's sparse area by its settings, as rings, and the layers OCCT couldn't read.
    _sparse: dict[tuple[int, tuple[float, ...]], list[np.ndarray] | None] = field(
        default_factory=dict)
    unread: set[int] = field(default_factory=set)
    #: Each layer's sparse area by the sections it's read from (`sparse`), and each section's
    #: profile (`profile`).
    _same: dict[tuple[Any, ...], list[np.ndarray] | None] = field(default_factory=dict)
    _mesh: slices.Mesh | None = None
    _held_sections: dict[int, Any] = field(default_factory=dict)
    _islands: tuple[tuple[slices.Mesh, float], ...] | None = None
    _region_meshes: dict[str, slices.Mesh] = field(default_factory=dict)
    _shared: dict[str, tuple[float, float]] = field(default_factory=dict)
    #: Each region's cells, by its name (`as_printed.extent`).
    extents: dict[str, as_printed.Extent] = field(default_factory=dict)

    def __post_init__(self) -> None:
        settings = self.printed.settings
        left_out = settings.missing()
        if left_out:
            raise NoAnswer(
                f"the part {self.name} is given print settings without {', '.join(left_out)}: "
                "`load` reads a printed part from the settings it's sliced with, all of them "
                "given at the part's own level, as the slice's profile has them, and guesses none"
            )
        up = settings.up
        if up is not None and up[1] != "xyz"[self.layers]:
            raise NoAnswer(
                f"the part {self.name}'s print says it stands own {up} up, and its layers are "
                f"along its own {'xyz'[self.layers]}: `up` is its layers axis with its sign as "
                "it prints"
            )
        self.up = -1.0 if up is not None and up[0] == "-" else 1.0
        self.height = float(settings.layer_height or 0)
        self.low, self.high = as_printed._span(self.part, self.layers)
        self.count = max(1, math.ceil((self.high - self.low) / self.height - 1e-9))
        ordered = [r for r in self.printed.regions if isinstance(r.shape, Layers)]
        ordered += [r for r in self.printed.regions if not isinstance(r.shape, Layers)]
        for region in ordered:
            solid = as_printed.region_solid(region, self.part, self.layers, self.folder)
            shared = (self.part.common(solid) if self.part.BoundBox.intersect(solid.BoundBox)
                      else None)  # fmt: skip
            if shared is None or shared.Volume <= as_printed.NOTHING:
                raise NoAnswer(
                    f"the part {self.name}'s region {region.said()} holds none of the part, in "
                    "the part's own axes as its file has them"
                )
            self.regions.append((region, solid))
            #: Where it holds the part along its layers (`span`).
            self._shared[region.name] = as_printed._span(shared, self.layers)
            #: Its cells' box, narrowest width and volume, which `load` meshes it to
            #: (`load.resolved`, mqucifer/print-shop#481).
            self.extents[region.name] = as_printed.extent(region, shared)
        self.line = float(settings.line_width or 0)
        #: One ring of an island's walls, a bead's spacing (`as_printed.wall_thickness`).
        self.ring = as_printed.wall_thickness(1, self.line, self.height)
        self.cells = [self._cell(())]
        #: Every how many layers its rings are read where no face making shells is near
        #: (`read_at`), and its deepest shells over all its cells, for their reach.
        self.stride = max(1, round(STRIDE_MM / self.height))
        self.top_most = max([settings.top or 0 for settings in self._all_settings()]) * self.height
        self.bottom_most = max([settings.bottom or 0 for settings in self._all_settings()]
                               ) * self.height  # fmt: skip
        self._full: set[int] | None = None
        self._leans: np.ndarray | None = None

    def _all_settings(self) -> list[Settings]:
        base = self.printed.settings
        return [base, *(r.settings.over(base) for r, _ in self.regions)]

    # Which cell

    def _cell(self, labels: tuple[str, ...]) -> Cell:
        own = self.printed.settings
        by_name = {r.name: r for r, _ in self.regions}
        for label in labels:
            own = by_name[label].settings.over(own)
        where = f"the part {self.name}" + (f"'s {' and '.join(labels)}" if labels else "")
        for name in ("walls", "top", "bottom"):
            if not getattr(own, name):
                raise NoAnswer(
                    f"{where} is given {name} 0: its core would reach its outside, which "
                    "`load` doesn't read yet. Give it 1 or more, or leave out its `print` and "
                    "it's read solid"
                )
        if own.top != own.bottom and self.printed.settings.up is None:
            raise NoAnswer(
                f"{where} has {own.top} top layers and {own.bottom} bottom, and its print "
                "doesn't say which way it stands: give `up`, its layers axis with its sign as "
                f"it prints, such as \"+{'xyz'[self.layers]}\" or \"-{'xyz'[self.layers]}\""
            )
        return Cell(" and ".join(labels) if labels else "the part", own, labels)

    def _in_region(self, region: Region, solid: Any, points: np.ndarray) -> np.ndarray:
        """Which of `points`, in the part's own axes, are in a region's shape."""
        import FreeCAD as App

        shape = region.shape
        if isinstance(shape, Layers):
            along = points[:, self.layers]
            return np.asarray((along >= shape.low) & (along <= shape.high), dtype=bool)
        if isinstance(shape, Cylinder):
            axis = np.array(shape.axis, dtype=float)
            axis /= np.linalg.norm(axis)
            off = points - np.array(shape.at, dtype=float)
            along = off @ axis
            apart = np.linalg.norm(off - np.outer(along, axis), axis=1)
            return np.asarray((along >= 0) & (along <= shape.length) & (apart <= shape.radius),
                              dtype=bool)  # fmt: skip
        if isinstance(shape, Mesh):
            return np.array([bool(solid.isInside(App.Vector(*p), 1e-6, True)) for p in points],
                            dtype=bool)  # fmt: skip
        low, high = (np.array(c, dtype=float) for c in shape)
        return np.asarray(np.all((points >= low) & (points <= high), axis=1), dtype=bool)

    def cell_of(self, points: np.ndarray) -> np.ndarray:
        """Each point's cell, by its place in `cells`: the regions round it, in Orca's order,
        a volume's over a height range's, each later over an earlier."""
        labels: list[tuple[str, ...]] = [()] * len(points)
        for region, solid in self.regions:
            hit = self._in_region(region, solid, points)
            for k in np.flatnonzero(hit):
                labels[k] = (*labels[k], region.name)
        known: dict[tuple[str, ...], int] = {c.regions: k for k, c in enumerate(self.cells)}
        found = np.zeros(len(points), dtype=int)
        for at, given in enumerate(labels):
            if given not in known:
                known[given] = len(self.cells)
                self.cells.append(self._cell(given))
            found[at] = known[given]
        return found

    # Whether core

    def layer_of(self, along: np.ndarray) -> np.ndarray:
        """Each height along the part's layers as the layer it prints in, from its low."""
        return np.clip(np.floor((along - self.low) / self.height), 0, self.count - 1).astype(int)

    def _key(self, cell: Cell) -> tuple[float, ...]:
        return (cell.walls_mm, cell.top_mm, cell.bottom_mm)

    def sparse(self, layer: int, cell: Cell) -> list[np.ndarray] | None:
        """A layer's sparse area for a cell's settings, as rings in the layer's two axes: the
        area inside its walls, opened as Orca opens it, less its shells', grown across the
        layer as Orca grows them (`as_printed.layer_core`), and less an island region's ring
        of walls each side of its faces; or None where OCCT can't read it."""
        key = (layer, self._key(cell))
        if key in self._sparse:
            return self._sparse[key]
        at = self.low + (layer + 0.5) * self.height
        walls, top, bottom = self._key(cell)
        # A layer's sparse area is its section's, less what its shells take, by its sections
        # `top` above and `bottom` below, and less its islands': where each of those is the same
        # as a layer already read, so is its sparse area, as on a part that's prismatic between
        # its features, read once (`profile`).
        islands = self.islands()
        shape = (self._key(cell), self.profile(at), self.profile(at + top * self.up),
                 self.profile(at - bottom * self.up),
                 tuple(slices.profile(mesh, at) for mesh, _ in islands))  # fmt: skip
        if shape in self._same:
            self._sparse[key] = self._same[shape]
            if self._same[shape] is None:
                self.unread.add(layer)
            return self._same[shape]
        try:
            # From the part's mesh as Orca slices it, by GEOS (`slices.layer_rings`).
            rings: list[np.ndarray] | None = slices.layer_rings(
                self.mesh(), at, walls, top, bottom, self.up,
                as_printed.open_radius(self.line, self.height),
                as_printed.MARGIN * as_printed.wall_thickness(1, self.line, self.height),
                islands)  # fmt: skip
        except Exception:  # noqa: BLE001 - a layer GEOS can't read is unread, and the check fails
            self.unread.add(layer)
            rings = None
        self._sparse[key] = rings
        self._same[shape] = rings
        return rings

    def mesh(self) -> slices.Mesh:
        """The part's triangle mesh in its own axes, as Orca slices it (`slices.Mesh.of`)."""
        if self._mesh is None:
            self._mesh = slices.Mesh.of(self.part, self.layers)
        return self._mesh

    def holds(self, points: np.ndarray) -> np.ndarray:
        """Whether each of `points`, in the part's own axes, is inside the part: inside its
        section, as Orca slices its mesh, in the layer it's in (`slices.Mesh.section`), or
        failing that inside the section at its own height, `HOLDS_MM` above or below it. A
        layer's section is its middle's, so a point on a step's flat face, at a height the
        layer's middle is past, read as out of it, by as much as the step is wide."""
        import shapely

        first, second = (a for a in range(3) if a != self.layers)
        along = points[:, self.layers]
        layer = self.layer_of(along)
        within = (along >= self.low - HOLDS_MM) & (along <= self.high + HOLDS_MM)
        found = np.zeros(len(points), dtype=bool)
        for k in np.unique(layer[within]):
            mine = within & (layer == k)
            section = self.mesh().section(self.low + (int(k) + 0.5) * self.height)
            if section.is_empty:
                continue
            # On its outline is inside: a wedge's node where a held face meets its neighbour
            # lies on that face's plane, as no wedge on the held face moves it in.
            if k not in self._held_sections:
                self._held_sections[int(k)] = section.buffer(HOLDS_MM)
            found[mine] = shapely.contains_xy(self._held_sections[int(k)], points[mine, first],
                                              points[mine, second])  # fmt: skip
        rest = np.flatnonzero(within & ~found)
        heights = np.round(along[rest], 4)
        for height in np.unique(heights):
            mine = rest[heights == height]
            for at in (height - HOLDS_MM, height + HOLDS_MM):
                section = self.mesh().section(float(at))
                if section.is_empty:
                    continue
                found[mine] |= shapely.contains_xy(section.buffer(HOLDS_MM), points[mine, first],
                                                   points[mine, second])  # fmt: skip
        return found

    def outside_by(self, points: np.ndarray) -> np.ndarray:
        """How far each of `points`, in the part's own axes, is out of the part, in mm, 0 where
        it's in: the nearer of its layer's section and its own height's (`holds`), and past
        its lowest or highest layer by as much as it's past it."""
        import shapely

        first, second = (a for a in range(3) if a != self.layers)
        along = points[:, self.layers]
        past = np.maximum(self.low - along, 0) + np.maximum(along - self.high, 0)
        found = np.zeros(len(points))
        layer = self.layer_of(along)
        for k, point in enumerate(points):
            flat = shapely.Point(point[first], point[second])
            heights = (self.low + (int(layer[k]) + 0.5) * self.height,
                       float(along[k]) - HOLDS_MM, float(along[k]) + HOLDS_MM)
            sections = [self.mesh().section(h) for h in heights]
            near = [float(sec.distance(flat)) for sec in sections if not sec.is_empty]
            found[k] = min(near) if near else float("inf")
        return np.asarray(np.hypot(found, past))

    def against_brep(self, reach: float, samples: int | None = None) -> RingsCheck:
        """Its layers' rings, as GEOS reads them from the mesh Orca slices, held to OCCT's on
        its B-rep (`as_printed.layer_core`), at `samples` layers spread over its height, each
        its own rings, not a layer standing for it (mqucifer/print-shop#363's review): the
        band check's "Orca's" side is the same rings the elements are clipped by, so a wrong
        reading of them it can't see; this, from another library on another shape, can. Each
        of its cells' settings, a region's as the part's, an island region's ring of walls
        taken off OCCT's too (`_less_islands`), so a part with regions is checked, not passed
        unchecked (the cold review).

        Each cell's rings are held where they're read (`place`): the part's own over the whole
        layer, at `samples` layers over the part's height; and a region's at as many over its
        own span of layers (`span`), and one held at none is refused, within its region there,
        grown by `reach`, how far past its
        middle an element read by its middle's cell reaches (`exact`, `reach_of`). Its
        region's settings over the whole layer are rings nothing is read by: a box of 4 walls
        round a latch, so held, refused the part for a 4-wall offset GEOS and OCCT read apart
        far from the box (mqucifer/print-shop#441). Each cell's figures are its own
        (`RingsCheck.cells`), and the part's the most of them."""
        import shapely

        samples = samples or RINGS_SAMPLES
        opening = as_printed.open_radius(self.line, self.height)
        margin = as_printed.MARGIN * as_printed.wall_thickness(1, self.line, self.height)
        # Cells with the same rings are read once, over the union of their places: over the
        # whole layer where the part's own is among them.
        alike: dict[tuple[float, ...], list[Cell]] = {}
        for cell in self.cells:
            alike.setdefault(self._key(cell), []).append(cell)
        # OCCT read in planes across z: its 2D booleans of holed faces across another axis gave
        # nothing or a hole's area less (the beam test bed, on mqucifer/print-shop#363: a part
        # whose layers run along y, a hole through its shells, refused). So the part is turned
        # so its layers run along z, its layer's two axes along x and y in order, a rotation.
        part, solids, sign = self._turned_to_z()
        found = {key: _Held() for key in alike}
        # The part's own at `samples` layers over its height; a region's at as many over its
        # own span of layers, as one between the part's would be held at none (the cold
        # review of mqucifer/print-shop#441).
        whole_layers = {int(k) for k in np.linspace(0, self.count - 1, samples)}
        layers_of: dict[tuple[float, ...], set[int]] = {}
        for key, group in alike.items():
            if any(not cell.regions for cell in group):
                layers_of[key] = whole_layers
                continue
            layers_of[key] = set()
            for cell in group:
                span = self.span(cell)
                if span is not None:
                    layers_of[key] |= {int(k) for k in np.linspace(*span, samples)}
        read = by_polygon = 0
        for k in sorted(set().union(*layers_of.values())):
            at = self.low + (k + 0.5) * self.height
            # Whether any of this layer's offsets were GEOS's polygons, OCCT's 2D offset having
            # crashed in this process (mqucifer/print-shop#490): counted, and said.
            offsets = as_printed.OFFSETS.by_polygon
            for key, group in alike.items():
                if k not in layers_of[key]:
                    continue
                places = [self.place(k, cell, reach) for cell in group]
                place = (None if any(p is None for p in places)
                         else shapely.union_all(places))  # fmt: skip
                if place is not None and place.is_empty:
                    continue
                walls, top, bottom = key
                ours = _shape_of(self.sparse(k, group[0]) or [])
                got = as_printed.layer_core(part, 2, sign * at, walls, top, bottom,
                                            sign * self.up, opening, margin)  # fmt: skip
                faces = [] if got is None or got[0] is None else list(got[0].Faces)
                if faces and self.regions:
                    faces = self._less_islands(faces, sign * at, solids, 2)
                theirs = shapely.Polygon()
                for face in faces:
                    theirs = theirs.symmetric_difference(_brep_shape(face, 2))
                found[key].add(ours, theirs, place, round(at, 4))
            read += 1
            by_polygon += int(as_printed.OFFSETS.by_polygon > offsets)
        cells: dict[str, RingsCheck] = {}
        for key, group in alike.items():
            whole = any(not cell.regions for cell in group)
            named = None if whole else " and ".join(cell.name for cell in group)
            held = found[key].check(named, None if whole else reach)
            cells.update({cell.name: held for cell in group})
        worst = list({id(c): c for c in cells.values()}.values())
        layers = max([c.layers for c in worst], default=read)
        return RingsCheck(layers, max([c.farthest_mm for c in worst], default=0.0),
                          max([c.area_pct for c in worst], default=0.0), None,
                          max([c.apart_mm for c in worst], default=0.0),
                          max([c.area_of_bound for c in worst], default=0.0), cells,
                          by_polygon=by_polygon, read_layers=read,
                          offset_crash=as_printed.OFFSETS.crashed if by_polygon else None)

    def span(self, cell: Cell) -> tuple[int, int] | None:
        """A region's cell's first and last layer, where all its regions meet along the
        part's layers, each by where it holds the part, its common with it, so a layer the
        region and the part don't share isn't held; None where they don't (`against_brep`)."""
        first, last = 0, self.count - 1
        for label in cell.regions:
            low, high = self._shared[label]
            first = max(first, int(self.layer_of(np.array([low]))[0]))
            last = min(last, int(self.layer_of(np.array([high]))[0]))
        return (first, last) if first <= last else None

    def place(self, layer: int, cell: Cell, reach: float) -> Any | None:
        """Where a cell's rings are read in a layer, in its two axes, as a Shapely geometry:
        None for the whole layer, as the part's own cell's are, or a cell's only of bands of
        layers that hold the layer; and empty where it's in none of the layer. Else within each
        of its regions there, by its mesh's sections at the layer's bottom, middle and top, as
        an element's section's middle may lie anywhere in it (`exact`), grown by `reach`: an
        element read by its middle's cell reaches that far past it."""
        import shapely

        bottom = self.low + layer * self.height
        top = min(bottom + self.height, self.high)
        by_name = {region.name: region for region, _ in self.regions}
        found: Any | None = None
        for label in cell.regions:
            shape = by_name[label].shape
            if isinstance(shape, Layers):
                if top < shape.low or bottom > shape.high:
                    return shapely.Polygon()
                continue
            mesh = self._region_mesh(label)
            here = shapely.union_all([mesh.section(at) for at in
                                      (bottom + PLACE_IN_MM, (bottom + top) / 2,
                                       top - PLACE_IN_MM)])  # fmt: skip
            found = here if found is None else found.intersection(here)
        if found is None:
            return None
        return found.buffer(reach, quad_segs=slices.QUAD) if reach > 0 else found

    def _region_mesh(self, name: str) -> slices.Mesh:
        """A region's mesh, in the part's own axes, made once (`place`)."""
        if name not in self._region_meshes:
            solid = next(solid for region, solid in self.regions if region.name == name)
            self._region_meshes[name] = slices.Mesh.of(solid, self.layers)
        return self._region_meshes[name]

    def _turned_to_z(self) -> tuple[Any, list[Any], float]:
        """The part and its regions' solids turned so its layers run along z, for OCCT's reads
        (`against_brep`): its layer's two axes, in order, along x and y, and its layers along z
        or against it, whichever makes it a rotation; and which, +1 or -1. As they are along z."""
        import FreeCAD as App

        solids = [solid for _, solid in self.regions]
        if self.layers == 2:
            return self.part, solids, 1.0
        first, second = (a for a in range(3) if a != self.layers)
        axes = np.eye(3)
        sign = float(np.linalg.det(np.array([axes[first], axes[second], axes[self.layers]])))
        rows = [axes[first], axes[second], sign * axes[self.layers]]
        turn = App.Matrix(*rows[0], 0, *rows[1], 0, *rows[2], 0, 0, 0, 0, 1)
        moved = []
        for shape in [self.part, *solids]:
            copy = shape.copy()
            copy.transformShape(turn)
            moved.append(copy)
        return moved[0], moved[1:], sign

    def islands(self) -> tuple[tuple[slices.Mesh, float], ...]:
        """Each island region's mesh, a region with walls of its own but a band of layers, and
        the ring of walls each side of its faces."""
        if self._islands is None:
            self._islands = tuple(
                (slices.Mesh.of(solid, self.layers), self.ring) for region, solid in self.regions
                if region.settings.walls is not None and not isinstance(region.shape, Layers))
        return self._islands

    def profile(self, at: float) -> tuple[Any, ...]:
        """The part's section at `at` along its layers, as what tells it from another: its
        rings themselves (`slices.profile`)."""
        return slices.profile(self.mesh(), at)

    def _less_islands(self, faces: list[Any], at: float, solids: list[Any] | None = None,
                      layers: int | None = None) -> list[Any]:
        """A layer's sparse area less an island's ring of walls each side of its region's faces
        where they cut the part, for each region with walls of its own but a height range's:
        its regions' `solids` and `layers` axis, where they're turned (`against_brep`)."""
        import Part

        layers = self.layers if layers is None else layers
        solids = [solid for _, solid in self.regions] if solids is None else solids
        left = Part.makeCompound(faces)
        for (region, _), solid in zip(self.regions, solids, strict=True):
            if region.settings.walls is None or isinstance(region.shape, Layers):
                continue
            section = as_printed._section(solid, layers, at)
            if section is None:
                continue
            for face in section.Faces:
                # As polygons, as the faces it's cut from are (`as_printed.layer_core`). Where
                # they're GEOS's polygons, the ring's outside errs small and its inside large,
                # so the ring, cut from the core, leaves it larger (`as_printed._geos_offset`).
                out = [as_printed._polygonal(f, layers, at) for f in
                       as_printed._offset_2d(face, self.ring, layers, larger=False)]  # fmt: skip
                inner = [as_printed._polygonal(f, layers, at)
                         for f in as_printed._offset_2d(face, -self.ring, layers)]  # fmt: skip
                band = Part.makeCompound(out)
                if inner:
                    band = band.cut(Part.makeCompound(inner))
                left = left.cut(band)
        return [f for f in left.Faces if f.Area > 1e-9]

    def core(self, points: np.ndarray, cells: np.ndarray) -> np.ndarray:
        """Whether each of `points`, in the part's own axes, is core: in the sparse area of
        the layer it prints in, for its cell's settings. A layer GEOS can't read is read from
        the nearest one it can, and counted unread, so the band check refuses the read
        (`Bands.fails`)."""
        layer = self.layer_of(points[:, self.layers])
        first, second = (a for a in range(3) if a != self.layers)
        found = np.zeros(len(points), dtype=bool)
        for k in np.unique(layer):
            for c in np.unique(cells[layer == k]):
                mine = (layer == k) & (cells == c)
                rings = self._readable(int(k), self.cells[int(c)])
                if rings:
                    found[mine] = inside(rings, points[mine][:, [first, second]])
        return found

    def read_at(self, layer: int) -> int:
        """The layer whose rings a layer is read by (mqucifer/print-shop#363): itself where a
        face that makes shells, or a band of layers' edge, is within reach of it
        (`full_layers`); else the nearest of every `STRIDE_MM`'s, the part's section changing
        little between them, and the reply saying so."""
        if self._full is None:
            self._full = self.full_layers()
        if layer in self._full or self.stride <= 1:
            return layer
        read = int(min(self.count - 1, round(layer / self.stride) * self.stride))
        if self._leans is None:
            self._leans = self.mesh().leans(self.count, self.low, self.height,
                                            STRIDE_MOVE_MM / STRIDE_MM)  # fmt: skip
        return read if stands_for(self._leans, layer, read, self.height) else layer

    def full_layers(self) -> set[int]:
        """Every layer within reach of a face that makes shells, one leaning `SHELL_DEGREES` or
        more from upright to the layers, its top and bottom shells and a margin either side;
        and of each band of layers' edges."""
        reach = max(1, math.ceil((self.top_most + self.bottom_most) / self.height)) + 2
        lean = math.sin(math.radians(SHELL_DEGREES))
        # Each of the mesh's triangles that leans so far, by its span along the layers.
        spans: list[tuple[float, float]] = [(float(a), float(b))
                                            for a, b in self.mesh().steep(lean)]  # fmt: skip
        for region, _ in self.regions:
            if isinstance(region.shape, Layers):
                spans += [(region.shape.low, region.shape.low), (region.shape.high,
                                                                 region.shape.high)]  # fmt: skip
        full: set[int] = set()
        for low, high in spans:
            first = int(self.layer_of(np.array([low]))[0]) - reach
            last = int(self.layer_of(np.array([high]))[0]) + reach
            full.update(range(max(0, first), min(self.count, last + 1)))
        return full

    def _readable(self, layer: int, cell: Cell) -> list[np.ndarray] | None:
        layer = self.read_at(layer)
        for step in range(self.count):
            for k in (layer - step, layer + step):
                if 0 <= k < self.count:
                    rings = self.sparse(k, cell)
                    if rings is not None:
                        return rings
        return None


#: How far apart the layers are read whose rings are taken for those between, in mm, where no
#: face that makes shells is near (`Layered.read_at`, mqucifer/print-shop#363): a tall part
#: whose section moves with its height, as a bowed leg's, has no two layers alike, and each
#: layer's OCCT offsets and booleans were most of its reading.
STRIDE_MM = 1.0
#: How far a part's section may move between a layer and the one read for it, in mm
#: (`stands_for`, mqucifer/print-shop#363's review): a 2-wall skin's 0.87 mm by a twentieth.
STRIDE_MOVE_MM = 0.05
#: How far outside a layer's section, or past the part's lowest or highest layer, a point is
#: still in it (`Layered.holds`), in mm: the sections are the mesh's, within its 0.003 mm chord
#: of the B-rep, and a node mitred onto a held face lands within a micrometre or so of it.
HOLDS_MM = 0.005
#: How far a face leans from upright to the layers before its shells are read layer by layer.
SHELL_DEGREES = 30.0
#: How far inside a layer its bottom and top are read for a region's place there
#: (`Layered.place`), in mm: off the region's own faces, where its section would be a guess.
PLACE_IN_MM = 1e-6

#: Each sub-tetrahedron of a tetrahedron split at its sides' midpoints, by its corners: the 4
#: at its corners and the 4 its middle octahedron makes, each an eighth of it.
_SUB = (
    (0, 4, 6, 7), (4, 1, 5, 8), (6, 5, 2, 9), (7, 8, 9, 3),
    (4, 5, 6, 8), (4, 6, 7, 8), (6, 7, 8, 9), (5, 6, 8, 9),
)
#: The sides' midpoints, by the corners they're between, in the order `_SUB` numbers them 4-9.
_MIDS = ((0, 1), (1, 2), (0, 2), (0, 3), (1, 3), (2, 3))


def sub_middles(corners: np.ndarray) -> np.ndarray:
    """Each element's 8 sub-tetrahedra's middles, from its 4 corners: `[element, 8, 3]`."""
    mids = np.stack([(corners[:, i] + corners[:, j]) / 2 for i, j in _MIDS], axis=1)
    points = np.concatenate([corners, mids], axis=1)
    return np.stack([points[:, list(sub)].mean(axis=1) for sub in _SUB], axis=1)


def fine_middles(corners: np.ndarray) -> np.ndarray:
    """Each element's 64 sub-sub-tetrahedra's middles, from its 4 corners: `[element, 64, 3]`,
    each an eighth of an eighth of it."""
    mids = np.stack([(corners[:, i] + corners[:, j]) / 2 for i, j in _MIDS], axis=1)
    points = np.concatenate([corners, mids], axis=1)
    subs = np.stack([points[:, list(sub)] for sub in _SUB], axis=1)
    return sub_middles(subs.reshape(-1, 4, 3)).reshape(len(corners), 64, 3)


#: How many points each element is read at: the middles of its 8 sub-tetrahedra's 8 each.
POINTS = 64


@dataclass(frozen=True)
class Read:
    """A part's elements as read by their layers (`shares`): each one's cell, its share of
    core, its `POINTS` points in the part's own axes, which of them are core, and each one's
    own cell."""

    cells: np.ndarray
    share: np.ndarray
    points: np.ndarray
    core: np.ndarray
    #: Each point's own cell.
    point_cells: np.ndarray | None = None


def shares(layered: Layered, corners: np.ndarray, to_own: Any) -> Read:
    """Each element's cell and its share of core, from its 4 corners in the assembly's axes,
    `to_own` taking points there to the part's own: its cell is its middle's, and its share
    its `POINTS` points' (`fine_middles`) in the sparse area of their layers, each an equal
    part of it."""
    points = to_own(fine_middles(corners).reshape(-1, 3))
    cells = layered.cell_of(to_own(corners.mean(axis=1)))
    # Each point by its own cell's layers, not its element's: an element across a band's or a
    # box's edge has points in both, and a cell's layers are read within its own region.
    own = layered.cell_of(points)
    core = layered.core(points, own).reshape(len(corners), POINTS)
    return Read(cells, core.mean(axis=1), points.reshape(len(corners), POINTS, 3), core,
                own.reshape(len(corners), POINTS))


# The blend


def _mandel(tensor: np.ndarray) -> np.ndarray:
    """A stiffness C_ijkl as its 6 x 6 Mandel matrix, which inverts as the tensor does."""
    pairs = ((0, 0), (1, 1), (2, 2), (1, 2), (0, 2), (0, 1))
    m = np.zeros((6, 6))
    for a, (i, j) in enumerate(pairs):
        for b, (k, m_) in enumerate(pairs):
            scale = (math.sqrt(2) if a > 2 else 1.0) * (math.sqrt(2) if b > 2 else 1.0)
            m[a, b] = tensor[i, j, k, m_] * scale
    return m


def _tensor(m: np.ndarray) -> np.ndarray:
    pairs = ((0, 0), (1, 1), (2, 2), (1, 2), (0, 2), (0, 1))
    tensor = np.zeros((3, 3, 3, 3))
    for a, (i, j) in enumerate(pairs):
        for b, (k, m_) in enumerate(pairs):
            scale = (math.sqrt(2) if a > 2 else 1.0) * (math.sqrt(2) if b > 2 else 1.0)
            value = m[a, b] / scale
            for p, q in ((i, j), (j, i)):
                for r, s in ((k, m_), (m_, k)):
                    tensor[p, q, r, s] = value
    return tensor


def reuss(skin: np.ndarray, core: np.ndarray, share: float) -> np.ndarray:
    """Skin and core blended in series, `share` of it core: their compliances added by their
    shares and inverted, the Reuss bound, the least stiffness any mix of them can have. Voigt's,
    their stiffnesses added, is the most, and isn't used: a part read by it could read stiffer
    and stronger than it prints (mqucifer/print-shop#363)."""
    if share <= 0:
        return skin
    if share >= 1:
        return core
    compliance = share * np.linalg.inv(_mandel(core)) + (1 - share) * np.linalg.inv(_mandel(skin))
    return _tensor(np.linalg.inv(compliance))


def _turned(tensor: np.ndarray, turn: np.ndarray) -> np.ndarray:
    """A stiffness C_ijkl in axes turned by `turn`, whose rows are the new axes in the old."""
    # One index at a time: einsum's own loop over all eight at once was most of its time.
    turned = np.einsum("dl,ijkl->ijkd", turn, tensor)
    turned = np.einsum("ck,ijkd->ijcd", turn, turned)
    turned = np.einsum("bj,ijcd->ibcd", turn, turned)
    return np.asarray(np.einsum("ai,ibcd->abcd", turn, turned))


def _frame_of(normal: np.ndarray) -> np.ndarray:
    """Axes whose third is `normal`: as rows, in the given axes."""
    third = normal / np.linalg.norm(normal)
    other = np.eye(3)[int(np.argmin(np.abs(third)))]
    first = np.cross(other, third)
    first /= np.linalg.norm(first)
    return np.array([first, np.cross(third, first), third])


#: A stiffness's Mandel entries along a layer's plane, (11, 22, 12), and across it, (33, 23, 13),
#: in axes whose third is the layers' normal; and along a column's axis, (11), and across it,
#: in axes whose first is its axis.
_ALONG, _ACROSS = [0, 1, 5], [2, 3, 4]
_AXIS, _AROUND = [0], [1, 2, 3, 4, 5]


def _mixed(skin: np.ndarray, core: np.ndarray, share: float, turn: np.ndarray,
           along: list[int], across: list[int]) -> np.ndarray:
    """Skin and core mixed, `share` of it core, in axes `turn`: the strains `along` alike in
    both and the stresses `across` the same in both, so those are averaged by share, exactly,
    and turned back into a stiffness."""
    mixed = np.zeros((6, 6))
    for tensor, weight in ((skin, 1 - share), (core, share)):
        m = _mandel(_turned(tensor, turn))
        pp, pn = m[np.ix_(along, along)], m[np.ix_(along, across)]
        np_, nn = m[np.ix_(across, along)], m[np.ix_(across, across)]
        soft = np.linalg.inv(nn)
        block = np.zeros((6, 6))
        a = len(along)
        block[:a, :a] = pp - pn @ soft @ np_
        block[:a, a:] = pn @ soft
        block[a:, :a] = -soft @ np_
        block[a:, a:] = soft
        mixed += weight * block
    a = len(along)
    first, second, third, fourth = mixed[:a, :a], mixed[:a, a:], mixed[a:, :a], mixed[a:, a:]
    stiff = np.linalg.inv(fourth)
    m = np.zeros((6, 6))
    m[np.ix_(across, across)] = stiff
    m[np.ix_(across, along)] = -stiff @ third
    m[np.ix_(along, across)] = second @ stiff
    m[np.ix_(along, along)] = first - second @ stiff @ third
    return np.asarray(_turned(_tensor(m), turn.T))


def laminate(skin: np.ndarray, core: np.ndarray, share: float, normal: np.ndarray) -> np.ndarray:
    """Skin and core as layers square to `normal`, `share` of it core: what's along the layers
    strains alike in both, and what's across them carries the same stress in both, so the
    strain along and the stress across are averaged by share, exactly, and turned back into a
    stiffness (mqucifer/print-shop#363). For a band of walls or shells, layers along the face,
    it's their own mix: across the face as soft as Reuss's series, and along it no stiffer than
    their shares side by side, Voigt's."""
    if share <= 0:
        return skin
    if share >= 1:
        return core
    return _mixed(skin, core, share, _frame_of(np.asarray(normal, dtype=float)), _ALONG,
                  _ACROSS)  # fmt: skip


def column(skin: np.ndarray, core: np.ndarray, share: float, axis: np.ndarray) -> np.ndarray:
    """Skin and core side by side along `axis` and in series every way across it, `share` of
    it core: where two bands meet along an edge, a long edge's walls and shells, both are
    layered along the edge, so a strain along it is alike in both, exactly, as in a laminate
    along it, and across it they're read as the weaker blend, Reuss's (mqucifer/print-shop
    #363)."""
    if share <= 0:
        return skin
    if share >= 1:
        return core
    turn = _frame_of(np.asarray(axis, dtype=float))[[2, 0, 1]]
    return _mixed(skin, core, share, turn, _AXIS, _AROUND)


def _core_part(skin: np.ndarray, core: np.ndarray, share: float, turn: np.ndarray,
               along: list[int], across: list[int]) -> np.ndarray:
    """What of a mixed element's strain is its core's own, as a map from its strain to its
    core's (`_mixed`'s mix, in axes `turn`): the strains `along` its core's, the same in both;
    and across, where both carry the same stress and the element's is their shares' sum, its
    core's, ε_core = M⁻¹((C_s - C_c) ε_along + C_s ε / (1 - f)), M = C_c + C_s f / (1 - f),
    of the across block C_nn and its coupling C_np to the along. As a tensor, in the given
    axes."""
    m_skin, m_core = _mandel(_turned(skin, turn)), _mandel(_turned(core, turn))
    pp = np.ix_(across, across)
    pn = np.ix_(across, along)
    weight = share / (1 - share)
    lead = np.linalg.inv(m_core[pp] + weight * m_skin[pp])
    mapped = np.zeros((6, 6))
    mapped[np.ix_(along, along)] = np.eye(len(along))
    mapped[pn] = lead @ (m_skin[pn] - m_core[pn])
    mapped[pp] = lead @ m_skin[pp] / (1 - share)
    return np.asarray(_turned(_tensor(mapped), turn.T))


def core_strain(kind: int, skin: np.ndarray, core: np.ndarray, share: float,
                way: np.ndarray | None) -> np.ndarray:
    """A map from a mixed element's strain to its core's own (mqucifer/print-shop#363), by the
    blend its stiffness is (`laminate`, `column`, `reuss`): so its core is judged by its own
    limits at its own strain, the weaker side of the element, and not at the element's mean,
    which an element mostly skin holds well under its core's. All core, the strain itself."""
    if share >= 1:
        return np.asarray(np.einsum("ik,jl->ijkl", np.eye(3), np.eye(3)))
    if kind == LAMINATE and way is not None:
        return _core_part(skin, core, share, _frame_of(way), _ALONG, _ACROSS)
    if kind == COLUMN and way is not None:
        return _core_part(skin, core, share, _frame_of(way)[[2, 0, 1]], _AXIS, _AROUND)
    blended = _mandel(reuss(skin, core, share))
    return np.asarray(_tensor(np.linalg.inv(_mandel(core)) @ blended))


#: How finely the ways across mixed elements' bands are told apart, in degrees: a laminate's
#: shear across its layers is its core's, so soft that layers turned a few degrees from a face
#: read far softer along it, and a degree's half costs half a percent (mqucifer/print-shop#363).
WAY_DEGREES = 1.0


def way_groups(ways: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Each way as a group of ways within `WAY_DEGREES` of one another, either way round, and
    each group's own, its members' mean: the faces' own normals on flat faces, which the ways
    are snapped to (`band_normals`), exactly."""
    turned = ways * np.where(ways[np.arange(len(ways)), np.abs(ways).argmax(axis=1)] < 0,
                             -1.0, 1.0)[:, None]  # fmt: skip
    tilt = np.degrees(np.arccos(np.clip(turned[:, 2], -1.0, 1.0)))
    round_ = np.degrees(np.arctan2(turned[:, 1], turned[:, 0]))
    keys = (np.rint(tilt / WAY_DEGREES) * 1000 + np.rint(round_ / WAY_DEGREES)).astype(np.int64)
    _, groups = np.unique(keys, return_inverse=True)
    count = int(groups.max()) + 1 if len(groups) else 0
    mean = np.zeros((count, 3))
    np.add.at(mean, groups, turned)
    mean /= np.maximum(np.linalg.norm(mean, axis=1), 1e-12)[:, None]
    return groups, mean


#: How many of the part's nearest boundary triangles a mixed element's way across its band is
#: chosen from.
NEAREST = 16


#: How far apart two faces' normals must be, in degrees, to be two faces meeting at an edge,
#: and how far a third must lean along their edge to make a corner of three.
EDGE_DEGREES = 30.0

#: A mixed element's blend: a laminate across one face's normal, a column along the edge two
#: faces share, or in series every way where three meet or none is found.
LAMINATE, COLUMN, SERIES = 1, 2, 0


def band_normals(read: Read, mixed: np.ndarray, centres: np.ndarray, faces: np.ndarray,
                 normals: np.ndarray, group_of: Callable[[np.ndarray], np.ndarray] | None = None
                 ) -> tuple[np.ndarray, np.ndarray]:
    """Each mixed element's blend and its way (mqucifer/print-shop#363), in the part's own axes.
    Its core points and its skin points are parted by the way that best parts them, Fisher's,
    their mean apart over their spread. Where that parts every one, as in a band of walls or
    shells, it's a laminate across the normal of whichever of the part's `NEAREST` nearest
    boundary triangles, by their middles `faces` from the element's middle `centres`, lies most
    along it: the nearest face's own, which Fisher's, from 64 points of a skinny element,
    misses by some degrees. Where it doesn't, and one face is all there is near it, it's that
    face's laminate still; where two faces are, two bands meet, and along the edge they share,
    the two nearby normals furthest apart, it's a column (`column`); where a third face leans
    along that edge, a corner of three, it's in series every way (`reuss`).

    With `group_of`, each boundary triangle's face, by their numbers in `faces`, the part's own
    faces grouped where they meet smoothly, two faces and a third are told by it, not by their
    triangles' normals: round a hole's edge, the hole's own triangles further round lean along
    the edge, and read as a third face, where there are two. Each face's way there is its
    nearest triangle's."""
    ways = np.zeros((len(read.share), 3))
    kinds = np.full(len(read.share), SERIES, dtype=int)
    clean = np.zeros(len(read.share), dtype=bool)
    uniform = np.zeros(len(read.share), dtype=bool)
    for e in np.flatnonzero(mixed):
        points, core = read.points[e], read.core[e]
        if core.all() or not core.any():
            # Mixed by its exact share but not at its points: a sliver of skin along a face,
            # that face's laminate, below.
            uniform[e] = True
            continue
        mean_core, mean_skin = points[core].mean(axis=0), points[~core].mean(axis=0)
        spread = np.cov(np.vstack([points[core] - mean_core, points[~core] - mean_skin]).T)
        way = np.linalg.solve(spread + 1e-9 * np.eye(3), mean_skin - mean_core)
        size = np.linalg.norm(way)
        if size == 0:
            continue
        way /= size
        along = points @ way
        ways[e] = way
        clean[e] = bool(along[core].max() < along[~core].min())
    chosen = np.flatnonzero(mixed)
    count = min(NEAREST, len(faces))
    apart_cos = math.cos(math.radians(EDGE_DEGREES))
    lean_sin = math.sin(math.radians(EDGE_DEGREES))
    for start in range(0, len(chosen), 256):
        chunk = chosen[start : start + 256]
        apart = ((centres[chunk][:, None, :] - faces[None]) ** 2).sum(axis=2)
        near = np.argpartition(apart, count - 1, axis=1)[:, :count]
        nearby = normals[near]
        dots = np.abs(np.einsum("nk,nmk->nm", ways[chunk], nearby))
        first = nearby[np.arange(len(chunk)), dots.argmax(axis=1)]
        closest = nearby[np.arange(len(chunk)),
                         np.take_along_axis(apart, near, axis=1).argmin(axis=1)]  # fmt: skip
        for row, e in enumerate(chunk):
            if uniform[e]:
                ways[e], kinds[e] = closest[row], LAMINATE
                continue
            if clean[e]:
                ways[e], kinds[e] = first[row], LAMINATE
                continue
            others = nearby[row]
            cos = np.abs(others @ first[row])
            if group_of is not None and cos.min() <= apart_cos:
                found = _by_faces(group_of(near[row]), others,
                                  apart[row, near[row]], dots[row], lean_sin)  # fmt: skip
                if found is not None:
                    ways[e], kinds[e] = found
                continue
            if cos.min() > apart_cos:
                # One face is all there is near it: its band's, which its 64 points part
                # only roughly, not a corner.
                ways[e], kinds[e] = first[row], LAMINATE
                continue
            second = others[cos.argmin()]
            edge = np.cross(first[row], second)
            edge /= np.linalg.norm(edge)
            if np.abs(others @ edge).max() > lean_sin:
                continue
            ways[e], kinds[e] = edge, COLUMN
    return ways, kinds


def _by_faces(groups: np.ndarray, normals: np.ndarray, apart: np.ndarray, along: np.ndarray,
              lean_sin: float) -> tuple[np.ndarray, int] | None:
    """A mixed element's blend from its nearest triangles' faces (`band_normals`): one face,
    its laminate, across the nearest of its triangles; two, a column along the edge they share
    there, each face's nearest triangle's normal; a third leaning along that edge, None, in
    series every way."""
    faces = list(dict.fromkeys(groups.tolist()))
    local = {f: normals[np.flatnonzero(groups == f)[apart[groups == f].argmin()]] for f in faces}
    # The face its points part best by, and the other face whose normal is furthest from it.
    first = int(groups[along.argmax()])
    if len(faces) == 1:
        return local[first], LAMINATE
    second = min((f for f in faces if f != first), key=lambda f: abs(local[f] @ local[first]))
    edge = np.cross(local[first], local[second])
    size = np.linalg.norm(edge)
    if size < 1e-9:
        return local[first], LAMINATE
    edge /= size
    if any(abs(local[f] @ edge) > lean_sin for f in faces if f not in (first, second)):
        return None
    return edge, COLUMN


def boundary(corners: np.ndarray, numbers: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """A part's boundary triangles, from its elements' corners and their nodes' numbers: each
    element face no other of its elements shares, its middle and its unit normal."""
    seen: dict[tuple[int, ...], tuple[int, int]] = {}
    for e, four in enumerate(numbers.tolist()):
        for skip in range(4):
            face = tuple(sorted(four[:skip] + four[skip + 1 :]))
            seen[face] = (-1, -1) if face in seen else (e, skip)
    kept = [(e, skip) for e, skip in seen.values() if e >= 0]
    if not kept:
        return np.zeros((0, 3)), np.zeros((0, 3))
    tri = np.array([[corners[e, i] for i in range(4) if i != skip] for e, skip in kept])
    normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    normal /= np.linalg.norm(normal, axis=1)[:, None]
    return tri.mean(axis=1), normal


def step_of(share: np.ndarray) -> np.ndarray:
    """Each share as its step, 0 for skin to `STEPS` for core, toward core: the softer side,
    so an element is never read with less core than it has (mqucifer/print-shop#363's
    review); a share within a hair of a step is that step's."""
    return np.clip(np.ceil(share * STEPS - 1e-6), 0, STEPS).astype(int)


# The check


#: How thick each band of layers is that the mesh's core is held to Orca's in, in mm, at the
#: least, and as a share of the mesh's size at the part's faces: an element smears its share
#: of core over its own height, so a band thinner than a few elements reads that smearing,
#: not the core (mqucifer/print-shop#363). The check spreads each share as its element's exact
#: core and cover lie in its layers (`exact_checked`), so what it leaves out is only that: the
#: element's own scale, which the model, one stiffness to an element, can't resolve.
BAND = 2.0
BAND_SHARE = 3.0


def band_for(near: float) -> float:
    """How thick the bands are, for a mesh `near` at the part's faces, in mm."""
    return max(BAND, BAND_SHARE * near)


@dataclass(frozen=True)
class Bands:
    """The mesh's core held to Orca's band by band of layers (`checked`): how many bands, and
    the most any one's core is short of Orca's and over it, as a share of the band's volume."""

    bands: int
    short: float
    over: float
    unread: int
    #: The most a layer read on its own, the farthest in its band from the one standing for
    #: it, differs from it in core, as a share of the layer.
    strided: float = 0.0

    def fails(self) -> str | None:
        """Why it doesn't hold, in words, or None where it does: a layer it couldn't read,
        whose rings a neighbour's would only stand for, unseen by a check held to them; or its
        core short of Orca's past `as_printed.SHORT`, or over it past `as_printed.AGREE`."""
        if self.unread:
            return (f"{self.unread} of its layers couldn't be read from the mesh Orca slices, "
                    "by GEOS, so their core isn't known")
        if self.short > as_printed.SHORT:
            return (f"its mesh's core is short of Orca's in a band of its layers by "
                    f"{100 * self.short:.1f}% of the band, past {100 * as_printed.SHORT:.0f}%: "
                    "the part would read stronger than printed")
        if self.over > as_printed.AGREE:
            return (f"its mesh's core is over Orca's in a band of its layers by "
                    f"{100 * self.over:.1f}% of the band, past {100 * as_printed.AGREE:.0f}%")
        if self.strided > as_printed.SHORT:
            return (f"a layer of its read by another standing for it differs from its own core "
                    f"by {100 * self.strided:.1f}% of the layer, past "
                    f"{100 * as_printed.SHORT:.0f}%: its section moved between them")
        return None


#: How much of its window's spread a line must explain for a core's strain to be read by it
#: (`element_averaged`): a gradient's all of it, a single element's peak little.
FIT_HOLDS = 0.9


@dataclass
class Averaged:
    """A core's strain averaged over its own cell (`element_averaged`): each place's that's
    read, its middle, and the share of its cell that's core."""

    strain: np.ndarray
    at: np.ndarray
    fill: np.ndarray
    #: Each place's entry, by its number in what was averaged.
    rows: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=int))


# Exact, layer by layer


@dataclass
class Exact:
    """A printed part's elements read exactly by its layers (`exact`, mqucifer/print-shop#363):
    each element's volume, straight-sided between its corners, and what of it is core, lies in
    a wedge of its skin, and lies in a wedge and is core, in mm³; each cell's volume and core;
    and each layer's core by Orca's own rings, its wedges' volume, and each element's volume
    in it, for the check (`exact_checked`)."""

    whole: np.ndarray
    core: np.ndarray
    in_wedges: np.ndarray
    wedges_core: np.ndarray
    cell_whole: dict[int, float]
    cell_core: dict[int, float]
    #: Each layer's core by Orca's rings, where the layer is one cell; else its elements'.
    layer_core: np.ndarray
    layer_wedges: np.ndarray
    #: Each element's volume in each layer, and its core there, as (element, layer, mm³, core
    #: mm³) rows.
    spans: np.ndarray
    #: Whether a region cut a layer across its plane, where each element's part in it is its
    #: section's middle's cell.
    in_plane: bool
    #: What of each element a wedge covers that isn't core, in each layer, as (element, layer,
    #: mm³) rows: with its core there, where its share of core lies (`exact_checked`).
    covered_spans: np.ndarray
    #: Each wedge's own share of its volume: the integral over it of one over how many wedges
    #: cover each place, so a place one other covers too is half its, and the shares of all
    #: the wedges over a place sum to one (mqucifer/print-shop#363, the operator's (a1), and
    #: its cold review): wedges go straight in at a sharp edge, and at a convex one two
    #: overlap. Each wedge's stiffness and its cover of the solid are weighted by it, so the
    #: skin counts once (`_overlaps`).
    wedge_share: np.ndarray


def exact(layered: Layered, corners: np.ndarray, prisms: np.ndarray) -> Exact:
    """Each element of a printed part, by its straight-sided `corners` `[e, 4, 3]` in the part's
    own axes, read exactly by its layers (`areas`): in each layer it spans, its section where
    it spans the layer, inside that layer's core rings for its section's middle's cell, and
    inside each of the skin's wedges, by their straight-sided `prisms` `[w, 6, 3]`, and inside
    both; each by how far it spans the layer. Each layer's own core is its rings' area where
    no region but a band of layers cuts it, else its elements' sum."""
    from . import areas

    axis, low, height = layered.layers, layered.low, layered.height
    first, second = (a for a in range(3) if a != axis)
    whole, core = np.zeros(len(corners)), np.zeros(len(corners))
    in_wedges, wedges_core = np.zeros(len(corners)), np.zeros(len(corners))
    cell_whole: dict[int, float] = {}
    cell_core: dict[int, float] = {}
    layer_core = np.zeros(layered.count)
    layer_wedges = np.zeros(layered.count)
    spans: list[tuple[int, int, float, float]] = []
    covered_spans: list[np.ndarray] = []
    in_plane = any(not isinstance(r.shape, Layers) for r, _ in layered.regions)
    e_low, e_high = corners[..., axis].min(axis=1), corners[..., axis].max(axis=1)
    w_low = prisms[..., axis].min(axis=1) if len(prisms) else np.zeros(0)
    w_high = prisms[..., axis].max(axis=1) if len(prisms) else np.zeros(0)
    rings_of: dict[tuple[int, int], list[np.ndarray]] = {}
    # Wedges that may overlap, as pairs, each once.
    if len(prisms):
        pw_a, pw_b = areas.overlapping(prisms.min(axis=1), prisms.max(axis=1),
                                       prisms.min(axis=1), prisms.max(axis=1))
        keep = pw_a < pw_b
        pw_a, pw_b = pw_a[keep], pw_b[keep]
    else:
        pw_a = pw_b = np.zeros(0, dtype=int)
    wedge_raw = np.zeros(len(prisms))
    wedge_own = np.zeros(len(prisms))

    def rings(k: int, c: int) -> list[np.ndarray]:
        if (k, c) not in rings_of:
            rings_of[(k, c)] = layered._readable(k, layered.cells[c]) or []
        return rings_of[(k, c)]

    for k in range(layered.count):
        bottom = low + k * height
        top = min(low + (k + 1) * height, layered.high)
        if top <= bottom:
            continue
        mine = np.flatnonzero((e_low < top) & (e_high > bottom))
        layer_elements = None
        if len(mine):
            under, over = np.maximum(e_low[mine], bottom), np.minimum(e_high[mine], top)
            at, span = (under + over) / 2, over - under
            poly, count = areas.sections(corners[mine], areas.TET_EDGES, axis, at)
            size = areas.area(poly, count)
            middle = np.zeros((len(mine), 3))
            middle[:, [first, second]] = (poly * (np.arange(poly.shape[1])[None] <
                                          count[:, None])[..., None]).sum(axis=1) / np.maximum(
                count, 1)[:, None]  # fmt: skip
            middle[:, axis] = at
            cells = layered.cell_of(middle)
            held = np.zeros(len(mine))
            for c in np.unique(cells):
                its = cells == c
                held[its] = areas.inside_rings(poly[its], count[its], rings(k, int(c)))
                cell_whole[int(c)] = cell_whole.get(int(c), 0.0) + float((size * span)[its].sum())
                cell_core[int(c)] = cell_core.get(int(c), 0.0) + float((held * span)[its].sum())
            whole[mine] += size * span
            core[mine] += held * span
            layer_elements = (mine, poly, count, span, cells)
            spans += [(int(e), k, float(v), float(c))
                      for e, v, c in zip(mine, size * span, held * span, strict=True)]
            alone = len(np.unique(cells)) == 1 and not in_plane
            layer_core[k] = (areas.rings_area(rings(k, int(cells[0]))) * (top - bottom)
                             if alone else float((held * span).sum()))  # fmt: skip
        live_w: np.ndarray = (np.flatnonzero((w_low < top) & (w_high > bottom)) if len(prisms)
                              else np.zeros(0, dtype=int))  # fmt: skip
        if len(live_w):
            under, over = np.maximum(w_low[live_w], bottom), np.minimum(w_high[live_w], top)
            poly, count = areas.sections(prisms[live_w], areas.PRISM_EDGES, axis,
                                         (under + over) / 2)  # fmt: skip
            raw = areas.area(poly, count) * (over - under)
            np.add.at(wedge_raw, live_w, raw)
            np.add.at(wedge_own, live_w, raw)
            _overlaps(prisms, pw_a, pw_b, w_low, w_high, bottom, top, axis, wedge_own)
            if layer_elements is not None:
                _covered(layered, prisms, live_w, w_low, w_high, bottom, top, layer_elements,
                         rings, k, layer_wedges, in_wedges, wedges_core, covered_spans)
    # Each wedge's own share, for its stiffness; each layer's wedges and each element's cover
    # their union there, their overlaps taken off in place.
    share = np.where(wedge_raw > 1e-12, wedge_own / np.maximum(wedge_raw, 1e-12), 1.0)
    share = np.clip(share, 0.0, 1.0)
    return Exact(whole, core, in_wedges, wedges_core, cell_whole, cell_core, layer_core,
                 layer_wedges, np.array(spans).reshape(-1, 4), in_plane,
                 np.concatenate(covered_spans) if covered_spans else np.zeros((0, 3)), share)


def _covered(layered: Layered, prisms: np.ndarray, live_w: np.ndarray, w_low: np.ndarray,
             w_high: np.ndarray, bottom: float, top: float,
             layer_elements: tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray],
             rings: Any, k: int, layer_wedges: np.ndarray, in_wedges: np.ndarray,
             wedges_core: np.ndarray, covered_spans: list[np.ndarray]) -> None:
    """What the wedges cover in one layer, exactly, however many meet at a place: their
    sections at the layer's middle joined (Shapely's union), its area the layer's wedges'; and
    each element's section's part in that union, and in the union and its cell's core rings
    both, its cover and its cover's core. A wedge's share takes its overlaps off its whole, for
    its stiffness; an element's cover is the union in it, never twice what one place holds:
    weighted by the shares instead, an element at a coarse cylinder's rim, four or five facets'
    straight wedges over it, read more than its own volume (mqucifer/print-shop#363)."""
    import shapely

    from . import areas

    axis = layered.layers
    mine, e_poly, e_count, e_span, e_cells = layer_elements
    middle = (bottom + top) / 2
    there = live_w[(w_low[live_w] < middle) & (w_high[live_w] > middle)]
    if not len(there):
        return
    w_poly, w_count = areas.sections(prisms[there], areas.PRISM_EDGES, axis, middle)
    union = shapely.union_all([shapely.Polygon(q[:c]) for q, c in zip(w_poly, w_count,
                                                                       strict=True) if c >= 3])
    if union.is_empty:
        return
    layer_wedges[k] = float(union.area) * (top - bottom)
    shapes = np.array([shapely.Polygon(q[:c]) if c >= 3 else shapely.Polygon()
                       for q, c in zip(e_poly, e_count, strict=True)], dtype=object)
    inside = shapely.intersection(shapes, union)
    cover = shapely.area(inside) * e_span
    cored = np.zeros(len(mine))
    for c in np.unique(e_cells):
        its = e_cells == c
        core_shape = _shape_of(rings(k, int(c)))
        if not core_shape.is_empty:
            cored[its] = shapely.area(shapely.intersection(inside[its], core_shape)) * e_span[its]
    np.add.at(in_wedges, mine, cover)
    np.add.at(wedges_core, mine, cored)
    covered_spans.append(np.column_stack([mine, np.full(len(mine), k), cover - cored]))


def _overlaps(prisms: np.ndarray, pw_a: np.ndarray, pw_b: np.ndarray, w_low: np.ndarray,
              w_high: np.ndarray, bottom: float, top: float, axis: int,
              own: np.ndarray) -> None:
    """What the wedges that overlap in one layer, `bottom` to `top`, share, taken off `own`,
    exactly whatever their count and wherever each starts or stops in the layer: the layer cut
    at each such wedge's ends, so the same wedges are over each slab of it throughout, and in
    each slab their sections at its middle cut into the pieces their outlines make (Shapely's
    polygonize), each piece's area split evenly among the wedges over it, so each wedge owns
    the integral of one over how many cover it, and their shares sum to their union's volume.
    Pairs and triples alone summed the shares past one where four or more wedges met, 2.0 for
    four identical prisms, and a coarse cylinder's rim read stiffer than printed
    (mqucifer/print-shop#363's cold review); and sections at the layer's middle alone missed
    a wedge stopping short of it, which kept its whole share where it overlapped another (the
    delta review). Each involved wedge's own in the layer is its owned volume, in place of
    what `exact` counted, its section at its own span's middle by its span."""
    import shapely

    from . import areas

    if not len(pw_a):
        return
    under = np.maximum.reduce([w_low[pw_a], w_low[pw_b], np.full(len(pw_a), bottom)])
    over = np.minimum.reduce([w_high[pw_a], w_high[pw_b], np.full(len(pw_a), top)])
    live = np.flatnonzero(over > under)
    if not len(live):
        return
    a, b = pw_a[live], pw_b[live]
    at = (under[live] + over[live]) / 2
    sa, ca = areas.sections(prisms[a], areas.PRISM_EDGES, axis, at)
    sb, cb = areas.sections(prisms[b], areas.PRISM_EDGES, axis, at)
    both, cboth = areas.clip(sa, ca, sb, cb)
    hit = areas.area(both, cboth) > 1e-12
    if not hit.any():
        return
    involved = np.unique(np.concatenate([a[hit], b[hit]]))
    starts = np.maximum(w_low[involved], bottom)
    ends = np.minimum(w_high[involved], top)
    # What `exact` counted for each, which its owned volume takes the place of.
    sections, count = areas.sections(prisms[involved], areas.PRISM_EDGES, axis,
                                     (starts + ends) / 2)  # fmt: skip
    counted = areas.area(sections, count) * np.maximum(ends - starts, 0.0)
    cuts = np.unique(np.concatenate([[bottom, top], starts, ends]))
    owned = np.zeros(len(involved))
    for low, high in zip(cuts[:-1], cuts[1:], strict=True):
        thick = high - low
        if thick <= 1e-12:
            continue
        here = np.flatnonzero((starts < high - 1e-12) & (ends > low + 1e-12))
        if not len(here):
            continue
        sections, count = areas.sections(prisms[involved[here]], areas.PRISM_EDGES, axis,
                                         (low + high) / 2)  # fmt: skip
        shapes = [shapely.Polygon(q[:c]) if c >= 3 else shapely.Polygon()
                  for q, c in zip(sections, count, strict=True)]
        if len(here) == 1:
            owned[here[0]] += shapes[0].area * thick
            continue
        pieces = shapely.get_parts(shapely.polygonize(shapely.get_parts(shapely.union_all(
            [g.boundary for g in shapes if not g.is_empty]))))
        tree = shapely.STRtree(shapes)
        for piece in pieces:
            if piece.area <= 1e-12:
                continue
            # Over it: each wedge holding most of it, by area, as a thin piece's one point can
            # lie on a wedge's own side by rounding and be read in none.
            over_it = [int(n) for n in tree.query(piece)
                       if shapes[int(n)].intersection(piece).area > piece.area / 2]
            for n in over_it:
                owned[here[n]] += piece.area / len(over_it) * thick
    np.add.at(own, involved, owned - counted)


def exact_checked(layered: Layered, found: Exact, share: np.ndarray, band: float = BAND,
                  ) -> Bands:
    """The mesh's core held to Orca's, band by band of the part's layers, `band` thick, exactly
    (mqucifer/print-shop#363): in each band, each element's `share` of its core spread over
    its layers as its own core and what its wedges cover lie in them, exactly, less the skin's
    wedges' volume there, against Orca's own core there, its rings' area; what's short and over
    as a share of the band's volume. Its whole skin: the wedges, and what of each element is
    skin by its share. An element's share is spread as its core lies, not by its volume, so
    the check reads its share, not its smearing over its own height: spread by volume, a
    bowed plate's shells covered in a few of an element's layers by a band's edge read one
    band short and the next over by as much as they cover, past `as_printed.SHORT` on a real
    leg's thin foot (mqucifer/print-shop#363). An element with no core or cover is spread by
    its volume. Held to the same rings the elements are clipped by, so a wrong reading of the
    rings it can't see: that's `Layered.against_brep`'s."""
    count = max(1, round((layered.high - layered.low) / band))
    each = max(1, math.ceil(layered.count / count))
    rows = found.spans
    element, layer, volume = rows[:, 0].astype(int), rows[:, 1].astype(int), rows[:, 2]
    bands = np.minimum(layer // each, count - 1)
    whole = np.bincount(bands, weights=volume, minlength=count)
    # Each element's share of core, spread over its layers as its core and cover lie there.
    cover = found.covered_spans
    c_element = cover[:, 0].astype(int)
    c_bands = np.minimum(cover[:, 1].astype(int) // each, count - 1)
    lies = found.core + np.bincount(c_element, weights=cover[:, 2], minlength=len(found.core))
    held = share * found.whole
    some = lies > 1e-12
    spread = np.where(some[element], rows[:, 3] / np.where(some, lies, 1.0)[element],
                      volume / np.maximum(found.whole, 1e-12)[element])
    mesh = np.bincount(bands, weights=held[element] * spread, minlength=count)
    mesh += np.bincount(c_bands, weights=np.where(
        some[c_element], held[c_element] * cover[:, 2] / np.where(some, lies, 1.0)[c_element],
        0.0), minlength=count)  # fmt: skip
    where = np.minimum(np.arange(layered.count) // each, count - 1)
    mesh -= np.bincount(where, weights=found.layer_wedges, minlength=count)
    orca = np.bincount(where, weights=found.layer_core, minlength=count)
    full = whole > 0
    ratio = np.where(full, whole, 1.0)
    short = float(np.max(np.where(full, (orca - mesh) / ratio, 0.0), initial=0.0))
    over = float(np.max(np.where(full, (mesh - orca) / ratio, 0.0), initial=0.0))
    strided = _strided(layered, found, where, count)
    return Bands(int(full.sum()), max(short, 0.0), max(over, 0.0), len(layered.unread),
                 strided)


def _strided(layered: Layered, found: Exact, where: np.ndarray, count: int) -> float:
    """The most, over its bands, that a layer read on its own differs in core from the layer
    standing for it, what's in one and not the other, as a share of the layer's elements'
    volume there (`exact_checked`): in
    each band the layer farthest from its own, its section the furthest moved; for each of its
    cells. None where it's read layer by layer."""
    if not hasattr(layered, "read_at"):
        return 0.0
    rows = found.spans
    layer_volume = np.bincount(rows[:, 1].astype(int), weights=rows[:, 2],
                               minlength=layered.count)  # fmt: skip
    worst = 0.0
    for band in range(count):
        mine = np.flatnonzero(where == band)
        apart = [(abs(k - layered.read_at(int(k))), int(k)) for k in mine]
        far, k = max(apart, default=(0, -1))
        if far == 0 or layer_volume[k] <= 0:
            continue
        stood = layered.read_at(k)
        for cell in layered.cells:
            own = layered.sparse(k, cell) or []
            read = layered.sparse(stood, cell) or []
            moved = _apart(own, read) * layered.height
            worst = max(worst, moved / float(layer_volume[k]))
    return worst


def _apart(one: list[np.ndarray], other: list[np.ndarray]) -> float:
    """The area in one set of rings and not the other, each by the even-odd rule: what a
    layer standing for another moved, shrank or grew by, a section moved alike in area too."""
    return float(_shape_of(one).symmetric_difference(_shape_of(other)).area)


def _edge_of(where: np.ndarray, axis: int, core_at: Callable[[np.ndarray], np.ndarray],
             step: float, reach: float, way: float) -> np.ndarray:
    """How far each place's core goes on along `axis`, `way` up or down it, where it ends within
    `reach` of it: half a `step` short of the first point that isn't core
    (`element_averaged`); infinite where it goes on past that."""
    found = np.full(len(where), np.inf)
    going = np.ones(len(where), dtype=bool)
    for k in range(1, int(math.ceil(reach / step)) + 1):
        if not going.any():
            break
        ahead = where[going].copy()
        ahead[:, axis] += way * k * step
        stops = ~core_at(ahead)
        ended = np.flatnonzero(going)[stops]
        found[ended] = way * (k - 0.5) * step
        going[ended] = False
    return found


#: How many of a part's layers its rings are held to OCCT's B-rep at (`Layered.against_brep`),
#: and how far: the largest distance between their outlines, as `BRepMesh` holds its 0.003 mm
#: deflection only where it samples a B-spline face, 0.018 mm off it on a bowed bar at Orca's
#: own parameters, which Orca prints too, their outlines 0.033 mm apart; and each layer's areas
#: no further apart than its outline's length times that, what a gap at the farthest bound all
#: round would make, so a thin core and a thick one are held alike (the operator's ruling on
#: mqucifer/print-shop#363), not by a fixed share of area. Their mean distance and their areas
#: apart in % are said. A shell's edge lies where the section
#: its shells' depth above or below meets a sloped face, so the mesh's chord, across the
#: layers, moves it along them by the chord over the slope, which Orca prints too: on planted
#: plates 2 and 2.5 mm thick, bowed along their layers, their rings 0.020 and 0.011 mm from
#: OCCT's at the farthest read 0.0093 and 0.0054 mm on the mean, past `layers_bound`'s 0.005
#: on thick parts, and 0.75% and 1.28% apart in area, a thin core's area the same gap's as
#: many times more as it's thinner. A wrong reading is farther and more: a shell's strip lost,
#: 1.151 mm and 21.2 mm² where its outline's length allowed about 5; rings 0.1 mm small all
#: round, 0.1 mm and two and a half times the bound (mqucifer/print-shop#363).
RINGS_SAMPLES = 12
RINGS_FARTHEST_MM = 0.04


def polygons_said(by_polygon: int, layers: int, crash: str | None) -> str | None:
    """How many of the `layers` of a part held to OCCT's B-rep, for any of its cells, had an
    offset made as GEOS's polygon, `by_polygon`, and why, `crash`, in words
    (`RingsCheck.polygons`); None where none had."""
    if not by_polygon:
        return None
    return (f"{by_polygon} of its {layers} layers held to OCCT's B-rep had their walls, opening "
            "or shells offset as polygons in GEOS, not by OCCT's 2D offset, as "
            f"{crash or 'it crashed in this process'}, and a process that has faulted inside "
            "OCCT doesn't ask it again; each such offset errs to the larger core, by a few "
            "microns at most (mqucifer/print-shop#490)")


@dataclass
class RingsCheck:
    """A part's layers' rings held to OCCT's B-rep (`Layered.against_brep`): how many layers,
    the largest distance between their outlines in mm, held to `RINGS_FARTHEST_MM`; the most
    any layer's areas are apart as a share of its outline's length times that, held to 1; the
    largest of their mean distances and of their areas apart in %, said; and why not checked,
    where it isn't."""

    layers: int
    farthest_mm: float
    area_pct: float
    unchecked: str | None
    apart_mm: float = 0.0
    area_of_bound: float = 0.0
    #: Each cell's own, by its name (`Layered.against_brep`); the part's figures the most.
    cells: dict[str, RingsCheck] = field(default_factory=dict)
    #: The cells it's of, where they're held within their regions, not over the whole layer,
    #: and how far past them, in mm (`Layered.place`).
    within: str | None = None
    reach_mm: float | None = None
    #: Where along the part's layers, in its own axes, its farthest was, in mm, and which
    #: side read no core there where the other did, if one did (`_Held`).
    at_mm: float | None = None
    one_sided: str | None = None
    #: How many of its layers had an offset made as GEOS's polygon, not by OCCT's 2D offset, as
    #: that crashed in this process, and what it said (`as_printed.OFFSETS`,
    #: mqucifer/print-shop#490): the part's, not a cell's; of how many layers were held for any
    #: of its cells, a region's over its own span as the part's over its height, which may be
    #: more than any one cell's `layers`.
    by_polygon: int = 0
    offset_crash: str | None = None
    read_layers: int = 0

    def polygons(self) -> str | None:
        """Its layers offset as GEOS's polygons, in words, or None where none were: of all its
        layers held, for any cell."""
        return polygons_said(self.by_polygon, self.read_layers or self.layers, self.offset_crash)

    def fails(self) -> str | None:
        """Why its rings aren't the B-rep's, or None where they are or it isn't checked: a
        cell's own, where one's rings aren't; and its layers offset as GEOS's polygons, where
        any were (`polygons`)."""
        wrong = self._wrong()
        said = self.polygons()
        return wrong if wrong is None or said is None else f"{wrong}; {said}"

    def _wrong(self) -> str | None:
        if self.unchecked is not None:
            return None
        for cell in self.cells.values():
            if cell is not self and cell._wrong() is not None:
                return cell._wrong()
        if self.within is not None and self.layers == 0:
            return (f"its layers' core rings for {self.within}'s settings were held to OCCT's "
                    "on its B-rep at no layer, as no layer read for them holds it, and a cell's "
                    "rings are held where they're read")
        if self.farthest_mm > RINGS_FARTHEST_MM or self.area_of_bound > 1:
            where = (f" for {self.within}'s settings, within it and {self.reach_mm:g} mm round "
                     "it," if self.within is not None and self.reach_mm is not None else "")
            return (f"its layers' core rings{where} read from the mesh Orca slices, are "
                    f"{self.farthest_mm:.3f} mm from OCCT's on its B-rep at their farthest and "
                    f"their areas {self.area_of_bound:.2f} of what a gap of "
                    f"{RINGS_FARTHEST_MM:g} mm all round would make apart "
                    f"({self.apart_mm:.4f} mm on the mean, {self.area_pct:.2f}% apart in area), "
                    f"over {self.layers} layers, past {RINGS_FARTHEST_MM:g} mm and 1"
                    + (f"; the farthest at {self.at_mm:g} mm along its layers"
                       if self.at_mm is not None else "")
                    + (f", where {self.one_sided}" if self.one_sided else ""))
        return None


@dataclass
class _Held:
    """One cell's rings held to OCCT's, layer by layer (`Layered.against_brep`)."""

    layers: int = 0
    farthest: float = 0.0
    area: float = 0.0
    apart: float = 0.0
    bound: float = 0.0
    #: Where along the part's layers its farthest was, in mm, and which side read no core
    #: there where the other did, if one did.
    at: float | None = None
    one_sided: str | None = None

    def add(self, ours: Any, theirs: Any, place: Any | None, at: float | None = None) -> None:
        """A layer's, `at` along the part's layers: its rings as GEOS reads them, `ours`, and
        OCCT's, `theirs`, within `place`, or the whole layer where it's None. Within a place
        each side's own outline there is held to the other's whole outline, as over the whole
        layer, its farthest point from it (`_farthest`): never the place's edge, where both are
        cut alike, nor a core's edge the place's edge falls between, one side's just in it and
        the other's just out, which read one side as having core there and the other none, so
        infinitely apart (the real part on mqucifer/print-shop#443). Their areas within it are
        held to what the gap all round OCCT's outline there would make, or the mesh's where
        OCCT's has none there; and where neither has an outline there, to the same area."""
        self.layers += 1
        if place is None:
            mine, other = ours.boundary, theirs.boundary
            inside, theirs_in = ours, theirs
        else:
            mine = ours.boundary.intersection(place)
            other = theirs.boundary.intersection(place)
            inside, theirs_in = ours.intersection(place), theirs.intersection(place)
        if inside.is_empty and theirs_in.is_empty:
            return
        # Each side's farthest from the other's whole outline: none at all is infinitely far.
        farthest = max(_farthest(mine, theirs.boundary), _farthest(other, ours.boundary))
        if ours.is_empty != theirs.is_empty:
            farthest = float("inf")
        if farthest > self.farthest:
            self.farthest, self.at = farthest, at
            self.one_sided = ("OCCT reads no core there and the mesh does" if theirs.is_empty
                              and not ours.is_empty else "the mesh reads no core there and "
                              "OCCT does" if ours.is_empty and not theirs.is_empty else None)
        apart = abs(float(inside.area) - float(theirs_in.area))
        self.area = max(self.area, apart / max(inside.area, theirs_in.area, 1e-12) * 100)
        length = max(mine.length, other.length)
        self.apart = max(self.apart, float(inside.symmetric_difference(theirs_in).area)
                         / max(length, 1e-9))
        outline = float(other.length) if other.length > 0 else float(mine.length)
        if outline > 0:
            self.bound = max(self.bound, apart / (outline * RINGS_FARTHEST_MM))
        elif apart > slices.SLIVER_MM2:
            # Neither outline there, their areas apart: one fills the place, the other's empty.
            self.bound = float("inf")

    def check(self, within: str | None, reach: float | None) -> RingsCheck:
        return RingsCheck(self.layers, self.farthest, self.area, None, self.apart, self.bound,
                          within=within, reach_mm=reach, at_mm=self.at,
                          one_sided=self.one_sided)


#: How finely an outline is walked for its farthest point from another (`_farthest`), in mm:
#: a quarter of `RINGS_FARTHEST_MM`, each point of it read within half that.
FARTHEST_STEP_MM = 0.01


def _farthest(lines: Any, other: Any) -> float:
    """How far `lines`' farthest point is from `other`, in mm, `lines` walked every
    `FARTHEST_STEP_MM`, each point to its nearest of `other`'s segments: 0 where `lines` is
    nothing, and infinite where `other` is. Both ways round, two outlines' Hausdorff distance."""
    import shapely

    if lines.is_empty:
        return 0.0
    if other.is_empty:
        return float("inf")
    points = shapely.points(shapely.get_coordinates(shapely.segmentize(lines,
                                                                       FARTHEST_STEP_MM)))
    segments = []
    for line in shapely.get_parts(other):
        coords = shapely.get_coordinates(line)
        if len(coords) >= 2:
            segments.append(shapely.linestrings(np.stack([coords[:-1], coords[1:]], axis=1)))
    if not segments:
        return float("inf")
    tree = shapely.STRtree(np.concatenate(segments))
    _, apart = tree.query_nearest(points, return_distance=True, all_matches=False)
    return float(apart.max())


def reach_of(corners: np.ndarray, layers: int) -> float:
    """How far past its section's middle in a layer an element reaches at most, in mm, by
    their straight-sided `corners` `[e, 4, 3]` in the part's own axes: the farthest any two of
    an element's corners are apart across its `layers`, which its section's span is within
    (`exact`, `Layered.place`)."""
    if not len(corners):
        return 0.0
    first, second = (a for a in range(3) if a != layers)
    flat = corners[..., [first, second]]
    found = 0.0
    for i in range(4):
        for j in range(i + 1, 4):
            found = max(found, float(np.linalg.norm(flat[:, i] - flat[:, j], axis=1).max()))
    return found


def _shape_of(rings: list[np.ndarray]) -> Any:
    """Rings as one Shapely geometry, by the even-odd rule."""
    import shapely

    found: Any = shapely.Polygon()
    for ring in rings:
        if len(ring) >= 3:
            found = found.symmetric_difference(shapely.Polygon(ring).buffer(0))
    return found


def _brep_shape(face: Any, layers: int = 2) -> Any:
    """An OCCT face's wires as one Shapely geometry, by the even-odd rule, finely discretised,
    in the two axes across its `layers`, in order, as a layer's rings are (`Layered.sparse`):
    read in x and y alone, a part whose layers run along y read as nothing, and the rings
    check refused it (mqucifer/print-shop#363's beam test bed)."""
    import shapely

    first, second = (a for a in range(3) if a != layers)
    found: Any = shapely.Polygon()
    for f in face.Faces:
        for wire in f.Wires:
            points = wire.discretize(Deflection=1e-4)
            found = found.symmetric_difference(
                shapely.Polygon([((p.x, p.y, p.z)[first], (p.x, p.y, p.z)[second])
                                 for p in points]).buffer(0))
    return found


def stands_for(leans: np.ndarray, layer: int, read: int, height: float) -> bool:
    """Whether the layer `read` may stand for `layer` (`Layered.read_at`): the part's section,
    by the most the layers between lean (`slices.Mesh.leans`), moves less than
    `STRIDE_MOVE_MM` between them."""
    low, high = sorted((layer, read))
    moved = float(leans[low : high + 1].max(initial=0.0)) * abs(layer - read) * height
    return moved < STRIDE_MOVE_MM


#: How many places, by their weights, a core's window must hold for a line to be fitted in it
#: (`element_averaged`): three times a line in three ways' four figures.
FIT_PLACES = 12
#: And how far past its window's own largest strain a read may go, by its norm: a linear field
#: read at its edge goes a little past its nearest place, no further.
FIT_BEYOND = 1.2


def _bounded(strain: np.ndarray, largest: np.ndarray) -> np.ndarray:
    """Each of `strain` scaled down, where its norm is past `FIT_BEYOND` of its window's own
    `largest`, to that: a fit never makes a strain its places don't have."""
    norm = np.sqrt((strain**2).sum(axis=(1, 2)))
    cap = FIT_BEYOND * largest
    scale = np.where(norm > cap, cap / np.maximum(norm, 1e-300), 1.0)
    return strain * scale[:, None, None]


#: A strain's nine components, by row then column, and the six of a symmetric one: each other's
#: sums are those of its mirror, to the bit, so they're summed once and copied.
_UNIQUE = (0, 1, 2, 4, 5, 8)
_MIRROR = (0, 1, 2, 1, 3, 4, 2, 4, 5)


def _components(strains: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Each strain's components to be summed, and where each of the nine is among them: six
    where every strain is symmetric to the bit, else all nine (mqucifer/print-shop#409)."""
    flat = strains.reshape(len(strains), 9)
    if np.array_equal(strains, strains.transpose(0, 2, 1)):
        return flat[:, _UNIQUE], np.array(_MIRROR)
    return flat, np.arange(9)


def element_averaged(middles: np.ndarray, strains: np.ndarray, weights: np.ndarray,
                     cell: float, up: int | None = None,
                     core_at: Callable[[np.ndarray], np.ndarray] | None = None,
                     step: float = 0.0) -> Averaged:
    """A core's strain over its own cell, element by element (mqucifer/print-shop#363): each
    element's core's mean strain at its core's middle, weighted by its core's volume. Its
    stiffness is its cell's mean, so it's read over its cell: each place's neighbours within a
    cube `cell` across centred on it, or a place and a quarter's own size, as its volume's
    cube, whichever is more; its fill the share of that window their core holds. Per element,
    not per voxel, so it holds what the mesh does, whatever the part's size.

    The strain over a place's window is fitted as a field linear in each axis, its neighbours
    weighted as they are, and read at the place itself; and, with `core_at`, where the core
    ends within half its window each way, across its layers (`up`, a layer's `step` at a time)
    and in their plane (an eighth of its cell at a time), at that edge too
    (mqucifer/print-shop#363's review): averaged over a cube, a core bent across its layers read
    half a cell in from its edge, 0.525 of its edge's strain at a 4.07 mm cell; and a cell read
    only where it held near the fullest round it sat inside its walls' edge, where the core is
    pulled hardest. A way its window's places don't spread along has no slope; and a line that
    doesn't explain `FIT_HOLDS` of its window's spread isn't one, as a single element's own
    peak isn't its cell's, so there it's its window's mean, and its edges the same."""
    held = np.flatnonzero(weights > 0)
    if not len(held):
        return Averaged(np.zeros((0, 3, 3)), np.zeros((0, 3)), np.zeros(0),
                        np.zeros(0, dtype=int))
    where, strain, weight = middles[held], strains[held], weights[held]
    size = np.full(3, max(cell, 2.5 * float(np.cbrt(weight.mean()))))
    # Voxels half a window across: the 27 round one hold every place within its window.
    key = np.floor(where / (size / 2)).astype(int)
    key -= key.min(axis=0)
    shape = key.max(axis=0) + 3
    flat = np.ravel_multi_index((key + 1).T, shape)
    order = np.argsort(flat, kind="stable")
    sorted_flat = flat[order]
    offsets = [np.array([dx, dy, dz]) for dx in (-1, 0, 1) for dy in (-1, 0, 1)
               for dz in (-1, 0, 1)]  # fmt: skip

    def pairs(rows: np.ndarray) -> list[tuple[np.ndarray, np.ndarray]]:
        """Each of `rows` with each place within its window, by the 27 voxels round it."""
        found = []
        for offset in offsets:
            other = np.ravel_multi_index((key[rows] + 1 + offset).T, shape)
            low = np.searchsorted(sorted_flat, other, side="left")
            many = np.searchsorted(sorted_flat, other, side="right") - low
            if not many.any():
                continue
            mine = np.repeat(rows, many)
            count = np.arange(len(mine)) - np.repeat(np.cumsum(many) - many, many)
            theirs = order[np.repeat(low, many) + count]
            apart = where[theirs] - where[mine]
            inside = np.all((apart >= -size / 2) & (apart < size / 2), axis=1)
            found.append((mine[inside], theirs[inside]))
        return found

    n = len(where)
    # The weighted sums a field linear in each axis is fitted from, by least squares.
    gram = np.zeros((n, 4, 4))
    right = np.zeros((n, 4, 9))
    squares = np.zeros(n)
    weight_squares = np.zeros(n)
    largest = np.zeros(n)
    per_voxel = max(1, int(np.bincount(flat).max()))
    chunk = max(1, 2_000_000 // (27 * per_voxel))
    # Each chunk's sums binned over its own rows alone, as only they're its places: binned over
    # all n, each chunk added n zeros to every other row, n² in all, and a sparse lines core,
    # its chunks small and many, spent most of its read there (mqucifer/print-shop#363's
    # nightly). The same sums in the same order, so the same figures to the bit.
    # The sums binned as one row a pair, each column as it was binned alone, so each is added in
    # the same order, the same figures to the bit, in one pass where there were 48
    # (mqucifer/print-shop#409): the squares, the weights' squares, the gram's upper triangle
    # and the right-hand sides, six of each strain's nine where they're symmetric
    # (`_components`).
    upper = [(i, j) for i in range(4) for j in range(i, 4)]
    unique, mirror = _components(strain)
    kinds = unique.shape[1]
    wide = 12 + 4 * kinds
    for start in range(0, n, chunk):
        stop = min(start + chunk, n)
        rows = np.arange(start, stop)
        width = stop - start
        for mine, theirs in pairs(rows):
            at = mine - start
            w = weight[theirs]
            basis = np.concatenate([np.ones((len(w), 1)), where[theirs] - where[mine]], axis=1)
            values = strain[theirs].reshape(-1, 9)
            sizes = (values**2).sum(axis=1)
            np.maximum.at(largest, mine, np.sqrt(sizes))
            spread = w[:, None] * basis
            columns = np.concatenate([
                (w * sizes)[:, None], (w * w)[:, None],
                np.stack([spread[:, i] * basis[:, j] for i, j in upper], axis=1),
                (spread[:, :, None] * unique[theirs][:, None, :]).reshape(-1, 4 * kinds),
            ], axis=1)  # fmt: skip
            binned = np.bincount((at[:, None] * wide + np.arange(wide)).ravel(),
                                 weights=columns.ravel(), minlength=wide * width
                                 ).reshape(width, wide)  # fmt: skip
            squares[start:stop] += binned[:, 0]
            weight_squares[start:stop] += binned[:, 1]
            for k, (i, j) in enumerate(upper):
                gram[start:stop, i, j] += binned[:, 2 + k]
            right[start:stop] += binned[:, 12:].reshape(width, 4, kinds)[:, :, mirror]
    for i in range(4):
        for j in range(i):
            gram[:, i, j] = gram[:, j, i]
    summed = gram[:, 0, 0]
    total = np.maximum(summed, 1e-300)
    mean = gram[:, 0, 1:] / total[:, None]
    variance = np.diagonal(gram, axis1=1, axis2=2)[:, 1:] / total[:, None] - mean**2
    # A way the places don't spread along, by a tenth of the window, has no slope: a line
    # through a few places barely apart explains them, and read half a window off, runs away.
    flat_way = variance <= (np.asarray(size) / 10) ** 2
    # Nor one with too few places to fit a line in three ways from: `FIT_PLACES`, by their
    # weights, (Σw)²/Σw², as a line through a few explains them however it's tilted.
    few = summed**2 < FIT_PLACES * np.maximum(weight_squares, 1e-300)
    flat_way |= few[:, None]
    for k in range(3):
        rows = np.flatnonzero(flat_way[:, k])
        gram[rows, k + 1, :] = 0.0
        gram[rows, :, k + 1] = 0.0
        gram[rows, k + 1, k + 1] = 1.0
        right[rows, k + 1, :] = 0.0
    fit = np.linalg.solve(gram, right)
    # The line kept where it explains its window's spread (`FIT_HOLDS`), as a gradient does;
    # else its window's mean, as an element's own peak, a spike, isn't its cell's.
    average = right[:, 0, :] / total[:, None]
    spread_of = squares - summed * (average**2).sum(axis=1)
    left = squares - np.einsum("nic,nic->n", fit, right)
    holds = (spread_of <= 1e-30 * np.maximum(squares, 1e-300)) | (
        left <= (1 - FIT_HOLDS) * np.maximum(spread_of, 1e-300))
    fit[~holds, 0, :] = average[~holds]
    fit[~holds, 1:, :] = 0.0
    at_place = _bounded(fit[:, 0, :].reshape(n, 3, 3), largest)
    slopes = fit[:, 1:, :].reshape(n, 3, 3, 3)
    fill = summed / float(np.prod(size))
    strains_at, places, rows_at, fills = [at_place], [where], [np.arange(n)], [fill]
    if core_at is not None and up is not None:
        for axis in range(3):
            own_step = step if axis == up and step > 0 else cell / 8
            for way in (1.0, -1.0):
                edge = _edge_of(where, axis, core_at, own_step, float(size[axis]) / 2, way)
                # Read at an edge from a place within twice its window's spread of it there,
                # never further: the place nearest the edge reads it.
                spread_at = np.sqrt(np.maximum(variance[:, axis], 0.0))
                near = np.flatnonzero(np.isfinite(edge) & ~flat_way[:, axis]
                                      & (np.abs(edge) <= 2 * spread_at))  # fmt: skip
                strains_at.append(_bounded(at_place[near] + edge[near][:, None, None]
                                           * slopes[near, axis], largest[near]))  # fmt: skip
                moved = where[near].copy()
                moved[:, axis] += edge[near]
                places.append(moved)
                rows_at.append(near)
                fills.append(fill[near])
    rows = np.concatenate(rows_at)
    return Averaged(np.concatenate(strains_at), np.concatenate(places), np.concatenate(fills),
                    held[rows])


def in_plane_averaged(places: np.ndarray, strains: np.ndarray, weights: np.ndarray,
                      cell: float, up: int, step: float) -> np.ndarray:
    """Each core point's strain for its verdict, the Sponsor's decision on
    mqucifer/print-shop#363, the middle path: the mean of the core's own `places` within its
    cell's square in the layers' plane, `cell` across centred on it, and `step` either way of
    its own height across the layers, so across them it's the point's own; each by its
    `weights`; no fit and no cap. Core points only, so a window by the core's edge is the core
    there, never the skin's across it. In the part's own axes, its layers along `up`."""
    n = len(places)
    if not n:
        return np.zeros((0, 3, 3))
    size = np.full(3, float(cell))
    size[up] = 2 * max(step, 1e-9)
    key = np.floor(places / (size / 2)).astype(np.int64)
    key -= key.min(axis=0)
    shape = key.max(axis=0) + 3
    flat = np.asarray(np.ravel_multi_index((key + 1).T, shape))
    order = np.argsort(flat, kind="stable")
    sorted_flat = flat[order]
    # Each place's weight and its weighted strain, as one row: binned together, each sum is
    # added in the same order as when each was binned alone, so the same figures to the bit, in
    # one pass where there were ten, of seven where the strains are symmetric
    # (`_components`, mqucifer/print-shop#409).
    unique, mirror = _components(strains)
    values = np.concatenate([np.ones((n, 1)), unique], axis=1)
    width = values.shape[1]
    weights = np.asarray(weights)
    sums = np.zeros((n, width))
    per_voxel = max(1, int(np.bincount(flat).max()))
    chunk = max(1, 2_000_000 // (27 * per_voxel))
    offsets = [np.array([dx, dy, dz]) for dx in (-1, 0, 1) for dy in (-1, 0, 1)
               for dz in (-1, 0, 1)]  # fmt: skip
    half = size / 2
    # Each chunk's sums binned over its own rows alone, as `element_averaged`'s are.
    for start in range(0, n, chunk):
        stop = min(start + chunk, n)
        rows = np.arange(start, stop)
        for offset in offsets:
            other = np.ravel_multi_index((key[rows] + 1 + offset).T, shape)
            low = np.searchsorted(sorted_flat, other, side="left")
            many = np.searchsorted(sorted_flat, other, side="right") - low
            if not many.any():
                continue
            mine = np.repeat(rows, many)
            count = np.arange(len(mine)) - np.repeat(np.cumsum(many) - many, many)
            theirs = order[np.repeat(low, many) + count]
            apart = places[theirs] - places[mine]
            inside = np.all((apart >= -half) & (apart < half), axis=1)
            mine, theirs = mine[inside], theirs[inside]
            at = mine - start
            weighted = weights[theirs][:, None] * values[theirs]
            sums[start:stop] += np.bincount(
                (at[:, None] * width + np.arange(width)).ravel(), weights=weighted.ravel(),
                minlength=width * (stop - start)).reshape(stop - start, width)
    summed, total = sums[:, 0], sums[:, 1:][:, mirror]
    return (total / np.maximum(summed, 1e-300)[:, None]).reshape(n, 3, 3)
