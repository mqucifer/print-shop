"""`fit-on`: a part's way on, and what it has to pass through (mqucifer/print-shop#142).

A design run approved a snap-on lid that could never be fitted. `clearance --slide` read it held
once seated, and nothing read the way on, where each clip had to bend several times what the
material takes. `--slide` says what's on the path and how far in it reaches from the part's
outline, which isn't how far anything bends. This reads the bend: the part is placed at each
step along its way, from `--from` mm out to where it sits, and at each step it's intersected with
everything it goes onto.

**Each piece of overlap** has its volume, its box, and its size seen along the way on: `depth_mm`,
its least width across, with the direction that's along, and `along_mm`, its length the other
way. Across a wall the part passes, the depth is how far the wall, or the arm on it, has to move
aside for the part to pass: the bend. The bench doesn't know which way anything bends, so it
gives the direction, and a piece narrower along its wall than it is deep reads the narrower way.
Pieces that lie over each other from step to step are one place, said once, at the step where
it's deepest, with the stretch of the way it lasts. A place's deepest step is then looked for
between the steps, down to `REFINE`.

**The verdict** is `CLEAR` when nothing overlaps at any step, and `BLOCKED` otherwise, naming the
deepest place and the step. A snap fit is meant to be `BLOCKED`: its depth is the `--push` that
`bend` takes, which reads whether the arm survives it.

**Second method.** Rays along the way on, through a mesh of each part, with no boolean. The
moving part only moves along the rays, so one set of rays reads every step: each ray's stretches
inside the moving part slide along it by the step, and what they share with its stretches inside
the other part is that step's overlap. Rays `COARSE` apart over the whole outline look for an
overlap the booleans didn't find, at every step, and rays `FINE` apart over each place read its
depth again, from the outline of the rays that pass through both parts. A depth past `DEPTH`
apart, a place the rays don't find, or an overlap only the rays find is `DISAGREE`.

**A file as printed so far** (mqucifer/print-shop#424). `--printed-to FILE=Z` reads a file of
`--onto` cut at height Z along its own z, what's above taken off: a stained-glass frame at its
pause, where a pane is dropped in before the lip over it is printed. The finished frame traps the
pane, so it always reads `BLOCKED` against it.

**A long way on** (mqucifer/print-shop#430). A tall part's way from `--from clear` ran past
`READINGS` at 0.25 mm, and the harness's end check could only say it couldn't tell. Where
`--step` isn't given, it's read every `STEP` wherever anything of what it goes onto can meet it,
and coarser elsewhere. Seen along the way, over each cell of a grid, each part's solid may only
be at the heights its rays are inside it and its triangles that meet the cell span (`heights`).
The two can only meet where, over some cell, one's heights come level with the other's
(`meeting`). Past those stretches nothing can meet, and a coarser step steps over nothing. A
`--step` given is read the whole way, as asked.

**What it can't read:** friction, how hard the part has to be pushed, whether what's in the way
can bend at all (that's `bend`), a way on that isn't one straight line, and anything thinner
along the way than a step that passes something as thin.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

import numpy as np

from . import assembly as assembly_module
from . import pace, progress
from . import placed as placed_module
from .cae import freecad
from .placed import say_placed
from .report import NoAnswer, Report

AXES = ("x", "y", "z")
#: An overlap under this, in mm³, isn't a piece: two faces that touch share none.
VOLUME = 1e-6
#: The chord the rays' meshes keep to, in mm.
CHORD = 0.005
#: The rays over the whole outline are this far apart, in mm, or further on a large part, to
#: keep to `CELLS` rays. They find an overlap two rays or more across, both ways.
COARSE = 0.1
CELLS = 400_000
#: The rays over one place, in mm apart, or further over a large place, to keep to `PLACE` rays.
FINE = 0.02
PLACE = 250_000
#: A ray inside both parts for less than this, in mm, isn't in an overlap: the chords of two
#: curved faces that touch cross by up to twice `CHORD`.
LENGTH = 0.012
#: How far the two depths may differ, in mm, past twice the place's rays' spacing: the chords.
DEPTH = 0.01
#: A place's deepest step is looked for between the steps, down to this, in mm.
REFINE = 0.02
#: The places a reply says whole. The saved numbers have every one.
SHOWN = 6
#: Offsets, as shares of the spacing, that keep rays off the parts' edges: irrational, and
#: different each way, so a ray lies on no edge at a round figure and on no diagonal.
OFF = (0.3819660112501051, 0.2928932188134524)
#: The step, in mm, where `--step` isn't given: wherever anything of the others can meet it.
STEP = 0.25
#: The most readings a way is read at.
READINGS = 2000
#: Where `--step` isn't given, the readings where nothing of the others can meet it are at most
#: about this many, a whole number of steps apart, and fewer where the cap needs
#: (mqucifer/print-shop#430).
FAR = 100


def hull(points: np.ndarray) -> np.ndarray:
    """The convex outline of points in a plane, anticlockwise: by Qhull, or where the points
    are too few or in a line for it, Andrew's monotone chain."""
    unique = np.unique(np.round(points, 9), axis=0)
    if len(unique) < 3:
        return unique
    try:
        from scipy.spatial import ConvexHull, QhullError
    except ImportError:  # the first image's tests, with no scipy
        return _chain(unique)
    try:
        return np.asarray(unique[ConvexHull(unique).vertices])
    except QhullError:
        return _chain(unique)


def _chain(unique: np.ndarray) -> np.ndarray:
    """Andrew's monotone chain over points with no two alike."""
    order = unique[np.lexsort((unique[:, 1], unique[:, 0]))]

    def half(run: np.ndarray) -> list[np.ndarray]:
        out: list[np.ndarray] = []
        for point in run:
            while len(out) >= 2:
                a, b = out[-2], out[-1]
                if (b[0] - a[0]) * (point[1] - a[1]) - (b[1] - a[1]) * (point[0] - a[0]) > 1e-12:
                    break
                out.pop()
            out.append(point)
        return out

    lower, upper = half(order), half(order[::-1])
    return np.array(lower[:-1] + upper[:-1])


def least_width(points: np.ndarray) -> tuple[float, np.ndarray, float]:
    """The least width of points in a plane, the unit direction it's along, and their length the
    other way: the narrowest pair of parallel lines the points fit between, one of them on a
    side of their convex outline."""
    outline = hull(points)
    if len(outline) < 3:
        length = float(np.linalg.norm(outline[-1] - outline[0])) if len(outline) == 2 else 0.0
        return 0.0, np.array([1.0, 0.0]), length
    best: tuple[float, np.ndarray, float] | None = None
    for index in range(len(outline)):
        side = outline[(index + 1) % len(outline)] - outline[index]
        length = float(np.linalg.norm(side))
        if length < 1e-9:
            continue
        side = side / length
        square = np.array([-side[1], side[0]])
        off = (outline - outline[index]) @ square
        run = (outline - outline[index]) @ side
        width = float(off.max() - off.min())
        if best is None or width < best[0] - 1e-9:
            best = (width, square, float(run.max() - run.min()))
    assert best is not None
    width, square, along = best
    # One way round, so a direction reads alike from step to step.
    lead = square[np.argmax(np.abs(square) > 1e-9)]
    return width, (square if lead > 0 else -square), along


@dataclass(frozen=True)
class Grid:
    """Rays along one axis, on a square grid over the other two."""

    axis: int
    low: tuple[float, float]
    spacing: float
    count: tuple[int, int]

    @property
    def across(self) -> tuple[int, int]:
        first, second = (a for a in range(3) if a != self.axis)
        return first, second

    @property
    def cells(self) -> int:
        return self.count[0] * self.count[1]

    def centres(self, cells: np.ndarray) -> np.ndarray:
        """Where each of these rays is, in the grid's two axes."""
        first, second = np.divmod(cells, self.count[1])
        return np.column_stack(
            [self.low[0] + first * self.spacing, self.low[1] + second * self.spacing]
        )


def grid_over(axis: int, low: Any, high: Any, spacing: float, most: int) -> Grid:
    """A grid over a rectangle in the two axes across `axis`, its rays `spacing` apart or
    further, to keep to `most` rays, and off every round figure."""
    size = [max(0.0, b - a) for a, b in zip(low, high, strict=True)]
    spacing = max(spacing, math.sqrt(size[0] * size[1] / most))
    start = (low[0] + OFF[0] * spacing, low[1] + OFF[1] * spacing)
    count = (max(1, math.ceil(size[0] / spacing)), max(1, math.ceil(size[1] / spacing)))
    return Grid(axis, start, spacing, count)


def crossings(points: np.ndarray, facets: np.ndarray, grid: Grid) -> tuple[np.ndarray, np.ndarray]:
    """Where each ray of the grid crosses a mesh: the ray's cell and how far along the axis, for
    every crossing. Each triangle is tried against the rays in its own rectangle."""
    first, second = grid.across
    corners = points[facets]
    u, v, w = corners[:, :, first], corners[:, :, second], corners[:, :, grid.axis]
    span = (v[:, 1] - v[:, 2]) * (u[:, 0] - u[:, 2]) + (u[:, 2] - u[:, 1]) * (v[:, 0] - v[:, 2])
    lows = np.ceil(
        np.column_stack([u.min(axis=1) - grid.low[0], v.min(axis=1) - grid.low[1]]) / grid.spacing
    )
    highs = np.floor(
        np.column_stack([u.max(axis=1) - grid.low[0], v.max(axis=1) - grid.low[1]]) / grid.spacing
    )
    lows = np.maximum(lows, 0).astype(int)
    highs = np.minimum(highs, [grid.count[0] - 1, grid.count[1] - 1]).astype(int)
    met = (np.abs(span) > 1e-12) & (lows[:, 0] <= highs[:, 0]) & (lows[:, 1] <= highs[:, 1])
    cells: list[np.ndarray] = []
    depths: list[np.ndarray] = []
    for index in np.flatnonzero(met):
        i = np.arange(lows[index, 0], highs[index, 0] + 1)
        j = np.arange(lows[index, 1], highs[index, 1] + 1)
        gu = (grid.low[0] + i * grid.spacing)[:, None]
        gv = (grid.low[1] + j * grid.spacing)[None, :]
        uu, vv, ww = u[index], v[index], w[index]
        a = ((vv[1] - vv[2]) * (gu - uu[2]) + (uu[2] - uu[1]) * (gv - vv[2])) / span[index]
        b = ((vv[2] - vv[0]) * (gu - uu[2]) + (uu[0] - uu[2]) * (gv - vv[2])) / span[index]
        c = 1.0 - a - b
        inside = (a >= 0) & (b >= 0) & (c >= 0)
        if not inside.any():
            continue
        ii, jj = np.nonzero(inside)
        cells.append(i[ii] * grid.count[1] + j[jj])
        depths.append((a * ww[0] + b * ww[1] + c * ww[2])[inside])
    if not cells:
        return np.zeros(0, dtype=int), np.zeros(0)
    return np.concatenate(cells), np.concatenate(depths)


def spans(cells: np.ndarray, depths: np.ndarray, count: int) -> tuple[np.ndarray, np.ndarray, int]:
    """Each ray's stretches inside a closed mesh, from its crossings in order: in at the first,
    out at the second. Rows are rays, padded with NaN. A ray with an odd number of crossings ran
    along an edge: it's dropped, and counted."""
    if not len(cells):
        return np.full((count, 1), np.nan), np.full((count, 1), np.nan), 0
    order = np.lexsort((depths, cells))
    cells, depths = cells[order], depths[order]
    # A ray through an edge or a corner two or more triangles share crosses each at one place:
    # one crossing, said once. Two along a ray's top and bottom diagonals were in at 0, out at 0,
    # in at 10 and out at 10, and lost the inside between.
    alike = np.zeros(len(cells), dtype=bool)
    alike[1:] = (cells[1:] == cells[:-1]) & (
        np.abs(depths[1:] - depths[:-1]) <= 1e-9 + 1e-12 * np.abs(depths[1:])
    )
    cells, depths = cells[~alike], depths[~alike]
    each = np.bincount(cells, minlength=count)
    rank = np.arange(len(cells)) - (np.cumsum(each) - each)[cells]
    most = max(1, int(each.max()) // 2)
    low = np.full((count, most), np.nan)
    high = np.full((count, most), np.nan)
    odd = each % 2 == 1
    keep = ~odd[cells]
    enters = keep & (rank % 2 == 0)
    leaves = keep & (rank % 2 == 1)
    low[cells[enters], rank[enters] // 2] = depths[enters]
    high[cells[leaves], rank[leaves] // 2] = depths[leaves]
    return low, high, int(odd.sum())


def shared(
    moving: tuple[np.ndarray, np.ndarray], other: tuple[np.ndarray, np.ndarray], shift: float
) -> np.ndarray:
    """For each ray, how far it runs inside both meshes with the moving one `shift` along it:
    the sum of every stretch the two share that's longer than `LENGTH`."""
    low = np.maximum(moving[0][:, :, None] + shift, other[0][:, None, :])
    high = np.minimum(moving[1][:, :, None] + shift, other[1][:, None, :])
    each = np.nan_to_num(high - low, nan=0.0)
    each[each < LENGTH] = 0.0
    return np.asarray(each.sum(axis=(1, 2)))


def thick(flagged: np.ndarray, grid: Grid) -> np.ndarray:
    """The rays, of those flagged, in a block of rays two by two all flagged: an overlap that's
    more than a sliver between two faces that touch."""
    cells = flagged.reshape(grid.count)
    block = cells[:-1, :-1] & cells[1:, :-1] & cells[:-1, 1:] & cells[1:, 1:]
    out = np.zeros_like(cells)
    for di in (0, 1):
        for dj in (0, 1):
            out[di : di + block.shape[0], dj : dj + block.shape[1]] |= block
    return np.asarray(out.reshape(-1))


def offsets(start: float, step: float) -> list[float]:
    """How far out the part is at each reading: from `start` in steps down to 0, where it sits."""
    whole = int(math.floor(start / step + 1e-9))
    out = [round(i * step, 9) for i in range(whole, -1, -1)]
    if start - out[0] > 1e-9:
        out.insert(0, start)
    return out


def planned(
    start: float, step: float, near: list[tuple[float, float]], far: float
) -> list[float]:
    """How far out the part is at each reading where `--step` isn't given: every `step` over each
    stretch in `near`, and a step past each end, and every `far` elsewhere, from `start` down to
    0. Every reading is a whole number of `step`s out, but `start` itself."""
    kept = {round(i * step, 9) for lo, hi in near for i in _between(lo - step, hi + step, step)}
    for out in (round(i * far, 9) for i in range(int(math.floor(start / far + 1e-9)) + 1)):
        kept.add(out)
    kept = {out for out in kept if -1e-9 <= out <= start + 1e-9}
    kept.update({0.0, start})
    return sorted(kept, reverse=True)


def _between(lo: float, hi: float, step: float) -> range:
    """The whole numbers of steps from `lo` to `hi`, both ends in, and none under 0."""
    return range(max(0, math.ceil(lo / step - 1e-9)), math.floor(hi / step + 1e-9) + 1)


def merged(stretches: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Stretches of the way, those that meet or lie over each other made one, nearest first."""
    out: list[tuple[float, float]] = []
    for lo, hi in sorted(stretches):
        if out and lo <= out[-1][1] + 1e-9:
            out[-1] = (out[-1][0], max(out[-1][1], hi))
        else:
            out.append((lo, hi))
    return out


def far_step(start: float, step: float, near: list[tuple[float, float]], most: int = FAR) -> float:
    """The step further out, where nothing of the others can meet it: a whole number of
    `step`s, enough to keep to about `most` readings there."""
    far = max(0.0, start - sum(hi - lo for lo, hi in near))
    return max(1, math.ceil(far / max(1, most) / step - 1e-9)) * step


def readings_for(
    start: float, step: float, near: list[tuple[float, float]]
) -> tuple[list[float], float] | None:
    """Where `--step` isn't given, the readings and the far step, never more than `READINGS`
    readings: the far ones further apart till they're kept to it. None where the near ones,
    the start and where it sits are over it alone."""
    fine = fine_readings(start, step, near)
    if fine > READINGS:
        return None
    far = far_step(start, step, near, min(FAR, READINGS - fine))
    outs = planned(start, step, near, far)
    while len(outs) > READINGS and far < start:
        far += step
        outs = planned(start, step, near, far)
    return (outs, far) if len(outs) <= READINGS else None


def fine_readings(start: float, step: float, near: list[tuple[float, float]]) -> int:
    """How many readings the stretches in `near` take, every `step` and a step past each end."""
    kept = {i for lo, hi in near for i in _between(lo - step, hi + step, step)}
    return len({i for i in kept if i * step <= start + 1e-9})


def stretch(low: Any, high: Any, other: tuple[Any, Any], sign: int) -> tuple[Any, Any]:
    """How far out, along a way out of `sign`, something whose heights along it are `low` to
    `high` can meet something whose heights along it are `other`: past either end the two are
    apart along the way. Figures or arrays of them."""
    if sign > 0:
        return other[0] - high, other[1] - low
    return low - other[1], high - other[0]


def reach_grid(
    moving: tuple[np.ndarray, np.ndarray], others: list[tuple[np.ndarray, np.ndarray]], axis: int
) -> Grid | None:
    """Rays along the way over where the moving part's box overlaps any other's, seen along it,
    and a spacing past it each way, so the squares round the rays cover all of it. None where
    the boxes don't overlap: nothing can meet."""
    across = [a for a in range(3) if a != axis]
    low = np.maximum(moving[0], np.min([o[0] for o in others], axis=0))[across]
    high = np.minimum(moving[1], np.max([o[1] for o in others], axis=0))[across]
    if (high < low - 1e-9).any():
        return None
    size = np.maximum(high - low, 0.0)
    spacing = max(COARSE, math.sqrt(size[0] * size[1] / CELLS))
    grid = grid_over(axis, low - spacing, high + spacing, spacing, CELLS)
    if grid.spacing > spacing:
        grid = grid_over(axis, low - grid.spacing, high + grid.spacing, grid.spacing, CELLS)
    return grid


def heights(
    mesh: tuple[np.ndarray, np.ndarray], grid: Grid, pad: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Each cell of the grid, the square `spacing` across round its ray, and every stretch of
    height along the way that the mesh's solid may have over it, `pad` more each way, merged:
    the cell, from, and to, sorted (mqucifer/print-shop#430).

    A point of the solid over a cell is level with its ray, on a line to it inside the square.
    Either the ray is inside the solid at that height, one of its stretches, or that line
    crosses the solid's surface, a triangle whose outline seen along the way meets the square
    and whose heights span the point's. So both are kept: each ray's stretches inside, and each
    triangle's heights over every square it meets. A ray that ran along an edge keeps the mesh's
    whole height. `pad` widens each square and each stretch, for the mesh's chords."""
    points, facets = mesh
    first, second = grid.across
    hit, depth = crossings(points, facets, grid)
    low, high, _ = spans(hit, depth, grid.cells)
    rows, cols = np.nonzero(~np.isnan(low))
    cells = [rows]
    lows = [low[rows, cols] - pad]
    highs = [high[rows, cols] + pad]
    corners = points[facets]
    u, v, w = corners[:, :, first], corners[:, :, second], corners[:, :, grid.axis]
    if len(hit):
        odd = np.flatnonzero(np.bincount(hit, minlength=grid.cells) % 2 == 1)
        cells.append(odd)
        lows.append(np.full(len(odd), float(w.min()) - pad))
        highs.append(np.full(len(odd), float(w.max()) + pad))
    half = grid.spacing / 2 + pad
    count = np.array(grid.count)
    origin = np.array(grid.low)
    lo_ij = np.ceil((np.column_stack([u.min(1), v.min(1)]) - half - origin) / grid.spacing)
    hi_ij = np.floor((np.column_stack([u.max(1), v.max(1)]) + half - origin) / grid.spacing)
    lo_ij = np.maximum(lo_ij, 0).astype(np.int64)
    hi_ij = np.minimum(hi_ij, count - 1).astype(np.int64)
    sizes = np.maximum(hi_ij - lo_ij + 1, 0)
    total = sizes[:, 0] * sizes[:, 1]
    # Each edge's normal seen along the way, and the triangle's reach along it.
    normals = []
    for a, b in ((0, 1), (1, 2), (2, 0)):
        nx, ny = -(v[:, b] - v[:, a]), u[:, b] - u[:, a]
        along = u * nx[:, None] + v * ny[:, None]
        normals.append((nx, ny, along.min(1), along.max(1)))
    chosen = np.flatnonzero(total > 0)
    start = 0
    while start < len(chosen):
        end = start + 1
        budget = int(total[chosen[start]])
        while end < len(chosen) and budget + total[chosen[end]] <= 2_000_000:
            budget += int(total[chosen[end]])
            end += 1
        tri = np.repeat(chosen[start:end], total[chosen[start:end]])
        k = np.arange(len(tri)) - np.repeat(
            np.cumsum(total[chosen[start:end]]) - total[chosen[start:end]],
            total[chosen[start:end]],
        )
        ii = lo_ij[tri, 0] + k // sizes[tri, 1]
        jj = lo_ij[tri, 1] + k % sizes[tri, 1]
        cx = origin[0] + ii * grid.spacing
        cy = origin[1] + jj * grid.spacing
        meets = np.ones(len(tri), dtype=bool)
        for nx, ny, least, most in normals:
            centre = cx * nx[tri] + cy * ny[tri]
            reach = half * (np.abs(nx[tri]) + np.abs(ny[tri]))
            meets &= (centre + reach >= least[tri]) & (centre - reach <= most[tri])
        cells.append((ii * grid.count[1] + jj)[meets])
        lows.append(w[tri[meets]].min(1) - pad)
        highs.append(w[tri[meets]].max(1) + pad)
        start = end
    return merged_cells(np.concatenate(cells), np.concatenate(lows), np.concatenate(highs))


def merged_cells(
    cells: np.ndarray, low: np.ndarray, high: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Stretches by cell, those of a cell that meet or lie over each other made one, sorted by
    cell and then by height."""
    if not len(cells):
        return cells.astype(np.int64), low, high
    order = np.lexsort((low, cells))
    cells, low, high = cells[order].astype(np.int64), low[order], high[order]
    base = float(low.min())
    room = float(high.max()) - base + 1.0
    # Each cell's heights on a stretch of its own, so one running top serves them all.
    top = np.maximum.accumulate((high - base) + cells * 2 * room)
    starts = np.ones(len(cells), dtype=bool)
    starts[1:] = (cells[1:] != cells[:-1]) | (
        (low[1:] - base) + cells[1:] * 2 * room > top[:-1] + 1e-9
    )
    at = np.flatnonzero(starts)
    return cells[at], low[at], np.maximum.reduceat(high, at)


def meeting(
    moving: tuple[np.ndarray, np.ndarray, np.ndarray],
    other: tuple[np.ndarray, np.ndarray, np.ndarray],
    sign: int,
    start: float,
) -> list[tuple[float, float]]:
    """Where along the way, from where it sits to `start`, the moving part's heights over a
    cell can meet the other's over the same cell: every pair of their stretches there, merged.
    Nowhere else can any of the two meet."""
    cells, low, high = moving
    theirs, their_low, their_high = other
    first = np.searchsorted(cells, theirs, "left")
    count = np.searchsorted(cells, theirs, "right") - first
    pick = np.repeat(np.arange(len(theirs)), count)
    if not len(pick):
        return []
    mine = first[pick] + np.arange(len(pick)) - np.repeat(np.cumsum(count) - count, count)
    lo, hi = stretch(low[mine], high[mine], (their_low[pick], their_high[pick]), sign)
    lo, hi = np.maximum(lo, 0.0), np.minimum(hi, start)
    keep = hi - lo > 1e-6
    lo, hi = lo[keep], hi[keep]
    if not len(lo):
        return []
    order = np.argsort(lo)
    lo, hi = lo[order], hi[order]
    top = np.maximum.accumulate(hi)
    starts = np.ones(len(lo), dtype=bool)
    starts[1:] = lo[1:] > top[:-1] + 1e-9
    at = np.flatnonzero(starts)
    ends = np.maximum.reduceat(hi, at)
    return [(float(a), float(b)) for a, b in zip(lo[at], ends, strict=True)]


def _stretches(near: list[tuple[float, float]]) -> str:
    """Stretches of the way as a reply says them, to a thousandth of a mm."""
    return ", ".join(f"{round(lo, 3):g} to {round(hi, 3):g}" for lo, hi in near)


def _xyz(point: Any) -> str:
    return "(" + ", ".join(f"{c:g}" for c in np.round(np.asarray(point, dtype=float), 3)) + ")"


def _way(vector: Any) -> str:
    """A direction as a reply says it: an axis where it is one, else its three figures."""
    vector = np.asarray(vector, dtype=float)
    for axis, name in enumerate(AXES):
        if abs(abs(vector[axis]) - 1) < 1e-6:
            return name
    return _xyz(vector)


def _mesh(shape: Any) -> tuple[np.ndarray, np.ndarray]:
    points, facets = shape.tessellate(CHORD)
    return np.array([[p.x, p.y, p.z] for p in points]), np.array(facets, dtype=int)


def _box(shape: Any) -> tuple[np.ndarray, np.ndarray]:
    box = shape.BoundBox
    return np.array([box.XMin, box.YMin, box.ZMin]), np.array([box.XMax, box.YMax, box.ZMax])


def printed_to(Part: Any, FreeCAD: Any, shape: Any, name: str, height: float) -> Any:  # noqa: N803
    """A file as it's printed up to `height` along its own z, what's above taken off: a frame at
    its pause, before the lip over its pockets is printed (mqucifer/print-shop#424)."""
    box = shape.BoundBox
    if height <= box.ZMin:
        raise NoAnswer(
            f"--printed-to {name}={height:g} is at or under its underside, z={box.ZMin:g}: none "
            "of it is printed there"
        )
    if height >= box.ZMax:
        return shape
    pad = 1.0
    below = Part.makeBox(
        box.XLength + 2 * pad,
        box.YLength + 2 * pad,
        height - box.ZMin + pad,
        FreeCAD.Vector(box.XMin - pad, box.YMin - pad, box.ZMin - pad),
    )
    return shape.common(below)


def with_parts(
    names: list[str], given: str | None, moving: placed_module.Placed | None
) -> list[placed_module.Placed]:
    """The parts `--with` names, each where the assembly puts its own file: they move with the
    moving part as one body, a sub-assembly (mqucifer/print-shop#434). Not its `with` files."""
    names = list(dict.fromkeys(names))
    if not names:
        return []
    if not given:
        raise NoAnswer(
            f"--with names {', '.join(names)}, parts of an assembly: give it with --placed"
        )
    if moving is None:
        raise NoAnswer(
            f"--with moves {', '.join(names)} with the moving part, and {given} doesn't place "
            "the moving file: name it as a part's file, with --as where it's in several"
        )
    found = assembly_module.read(given)
    every = placed_module.read(given)
    folder = PurePosixPath(given).parent
    out: list[placed_module.Placed] = []
    for name in names:
        part = next((p for p in found.parts if p.name == name), None)
        if part is None:
            raise NoAnswer(
                f"--with names {name}, and {given} has no part of that name: its parts are "
                f"{', '.join(p.name for p in found.parts)}"
            )
        if name == moving.part:
            raise NoAnswer(f"--with names {name}, the part that moves: name the others")
        file = placed_module._plain(str(folder / part.file))
        copies = placed_module.as_named(file, every.get(file, []))
        out += [one for one in copies if one.part == name]
    return out


class Way:
    """The moving part, what it goes onto, and its way on."""

    def __init__(self, args: Any) -> None:
        FreeCAD, Part = freecad("fit-on")
        for name in [args.moving, *args.onto]:
            if not name.lower().endswith((".step", ".stp")):
                raise NoAnswer(f"fit-on reads STEP files, and {name} isn't one")
        clear = args.start == "clear"
        #: Whether `--step` was given: then every reading is that far apart, as asked.
        self.given_step = getattr(args, "step", None) is not None
        #: The step wherever anything of the others can meet it, and the whole way if given.
        self.step = float(args.step) if self.given_step else STEP
        if self.step <= 0 or (not clear and args.start <= 0):
            raise NoAnswer("--from and --step are distances, more than 0")
        self.vector = FreeCAD.Vector
        self._meshes: tuple[Any, list[Any]] | None = None
        # A part built flat is read where it sits among the others (mqucifer/print-shop#201),
        # and a file the assembly names in several parts once as each (mqucifer/print-shop#343).
        given = getattr(args, "placed", None)
        self.parts = list(getattr(args, "parts", None) or [])
        mine = placed_module.of([args.moving], given).get(args.moving, [])
        moving = placed_module.one_moving(
            args.moving, mine, getattr(args, "moving_as", None), given, "fit-on"
        )
        #: The moving file's copy, where it's placed.
        self.moved = moving
        onto = placed_module.of(args.onto, given, self.parts)
        #: Each file read placed, and each place it's read at: the moving part's first.
        self.placed = {f: list(every) for f, every in onto.items()}
        if moving is not None:
            others = [o for o in self.placed.get(args.moving, []) if o.part != moving.part]
            self.placed[args.moving] = [moving, *others]

        #: Each file read as printed up to a height in its own frame (mqucifer/print-shop#424).
        self.printed_to = dict(getattr(args, "printed_to", None) or [])
        for name in self.printed_to:
            if name not in args.onto or name == args.moving:
                raise NoAnswer(
                    f"--printed-to names {name}, which isn't a file the part goes onto: name one "
                    "of --onto"
                )

        def read(name: str, one: Any) -> Any:
            shape = Part.read(name)
            if name in self.printed_to:
                shape = printed_to(Part, FreeCAD, shape, name, self.printed_to[name])
            if one is not None:
                shape = shape.copy()
                shape.transformShape(placed_module.freecad_matrix(FreeCAD, one))
            return shape

        #: The parts of the assembly that move with it as one body, a sub-assembly
        #: (mqucifer/print-shop#434): each by its own file, where it sits.
        self.moving_with = with_parts(getattr(args, "moving_with", None) or [], given, moving)
        for one in self.moving_with:
            self.placed.setdefault(one.file, []).append(one)
        #: The files under the names they're read by, `FILE as PART` where one is read as several.
        self.files: dict[str, str] = {}
        self.moving = read(args.moving, moving)
        self.name = moving.read_as if moving is not None else args.moving
        self.files[self.name] = args.moving
        if self.moving_with:
            pieces = [self.moving, *(read(one.file, one) for one in self.moving_with)]
            self.moving = Part.makeCompound(pieces)
            self.name += " with " + ", ".join(one.part for one in self.moving_with)
        moved_too = {(one.file, one.part) for one in self.moving_with}
        if moving is not None:
            moved_too.add((moving.file, moving.part))
        # Each copy it could meet: its own file's other parts too, never itself or a part that
        # moves with it.
        copies = [
            (f, one)
            for f, one in placed_module.each(args.onto, onto)
            if one is None or (one.file, one.part) not in moved_too
        ]
        if not copies:
            raise NoAnswer(
                f"--onto names only {self.name} itself, the part that moves: name what it goes onto"
            )
        self.onto = [read(f, one) for f, one in copies]
        self.names = [one.read_as if one is not None else f for f, one in copies]
        self.files.update({name: f for name, (f, _) in zip(self.names, copies, strict=True)})
        for name, shape in zip([self.name, *self.names], [self.moving, *self.onto], strict=True):
            if not shape.Solids:
                raise NoAnswer(f"{name} has no solid in it")
        self.axis = AXES.index(args.along[1])
        self.sign = 1 if args.along[0] == "+" else -1
        self.across = tuple(a for a in range(3) if a != self.axis)
        #: Whether `--from` was `clear`, and so read off the boxes.
        self.cleared = clear
        start = self.clear(self.step) if clear else float(args.start)
        #: The stretches of the way read every `step`, nearest first, and the step elsewhere.
        self.near: list[tuple[float, float]] = [(0.0, start)]
        self.far = self.step
        if self.given_step:
            if start / self.step > READINGS:
                raise NoAnswer(
                    f"--from {start:g} in steps of {self.step:g} is over {READINGS} readings: "
                    "give a larger --step"
                )
            self.offsets = offsets(start, self.step)
            return
        self.near = self.in_the_way(start)
        fine = fine_readings(start, self.step, self.near)
        plan = readings_for(start, self.step, self.near)
        if plan is None:
            raise NoAnswer(
                f"--from {start:g}: something of what it goes onto can meet it from "
                f"{_stretches(self.near)} mm out, {fine} readings in steps of {self.step:g}, "
                f"and the start and where it sits, over {READINGS}: give a larger --step"
            )
        self.offsets, self.far = plan

    def meshes(self) -> tuple[tuple[np.ndarray, np.ndarray], list[tuple[np.ndarray, np.ndarray]]]:
        """The moving part's mesh and each other's, made once for both their uses."""
        if self._meshes is None:
            self._meshes = (_mesh(self.moving), [_mesh(shape) for shape in self.onto])
        return self._meshes

    def in_the_way(self, start: float) -> list[tuple[float, float]]:
        """The stretches of the way, from where it sits to `start`, where anything of the others
        can meet it (mqucifer/print-shop#430). Seen along the way, over each cell of a grid,
        each part's heights are those its solid may have there (`heights`); the two can only
        meet where, over some cell, a stretch of one's comes level with a stretch of the
        other's (`meeting`). Past every such stretch nothing of the two can meet, however far
        apart the readings are."""
        moving, onto = self.meshes()
        grid = reach_grid(_box(self.moving), [_box(shape) for shape in self.onto], self.axis)
        if grid is None:
            return []
        # Each mesh is within a chord of its solid, and a hair more for the arithmetic.
        pad = CHORD + 1e-6
        mine = heights(moving, grid, pad)
        found: list[tuple[float, float]] = []
        for mesh in onto:
            found.extend(meeting(mine, heights(mesh, grid, pad), self.sign, start))
        return merged(found)

    def clear(self, step: float) -> float:
        """How far out the moving part's box is past every other file's along its way out, and a
        step more, as a whole number of steps: where `--from clear` starts."""
        low, high = _box(self.moving)
        lows, highs = zip(*(_box(shape) for shape in self.onto), strict=True)
        if self.sign > 0:
            apart = float(np.max(highs, axis=0)[self.axis] - low[self.axis])
        else:
            apart = float(high[self.axis] - np.min(lows, axis=0)[self.axis])
        return (max(0, math.ceil(apart / step - 1e-9)) + 1) * step

    def pieces(self, out: float) -> list[dict[str, Any]]:
        """Each piece of overlap with the moving part `out` mm along its way out, by OCCT's
        `common` of the solids."""
        move = [0.0, 0.0, 0.0]
        move[self.axis] = self.sign * out
        moved = self.moving.copy()
        moved.translate(self.vector(*move))
        found = []
        for name, other in zip(self.names, self.onto, strict=True):
            if not moved.BoundBox.intersect(other.BoundBox):
                continue
            for solid in other.common(moved).Solids:
                if solid.Volume < VOLUME:
                    continue
                points = np.array([[p.x, p.y, p.z] for p in solid.tessellate(0.01)[0]])
                depth, square, along = least_width(points[:, self.across])
                way = np.zeros(3)
                way[list(self.across)] = square
                low, high = _box(solid)
                found.append(
                    {
                        "file": name,
                        "out_mm": out,
                        "volume_mm3": float(solid.Volume),
                        "box": [low.tolist(), high.tolist()],
                        "depth_mm": depth,
                        "across": [round(float(c), 6) for c in way],
                        "along_mm": along,
                        "height_mm": float(high[self.axis] - low[self.axis]),
                    }
                )
        return found


def _read(way: Way, report: Report) -> list[dict[str, Any]]:
    """Every piece at every reading, in the readings' order. They're read in an order spread
    through them, so the time each takes so far is like the rest's, and a way whose readings
    project past the host's limit takes up the longer one offered and states its own, as
    `clearance` does (`pace`, mqucifer/print-shop#430); past any limit it stops itself, saying
    how far it got."""
    paced = pace.Pace.from_env()
    under = paced.limit
    count = len(way.offsets)
    found: dict[int, list[dict[str, Any]]] = {}
    spent = 0.0
    said = f"fit-on: reading {count} steps"
    with progress.step(said):
        last = time.monotonic()
        for done, j in enumerate(pace.spread(count), 1):
            clock = time.monotonic()
            found[j] = way.pieces(way.offsets[j])
            spent += time.monotonic() - clock
            what = paced.after(progress.since(), done, spent, count - done)
            if what == "stop":
                assert paced.limit is not None
                raise NoAnswer(
                    f"it stopped itself before its {paced.limit:.0f} s limit, having read {done} "
                    f"of its {count} readings, {spent / done:.3g} s each: give a larger --step"
                )
            if what is not None or time.monotonic() - last > progress.EVERY:
                limit = f", under a limit of {paced.limit:.0f} s" if paced.took else ""
                progress.again(f"{said}: {done} read{limit}")
                last = time.monotonic()
    if paced.took is not None:
        projected, after = paced.took
        report.numbers["limit"] = {
            "limit_s": under,
            "offered_s": paced.offer,
            "stated_s": paced.limit,
            "projected_s": round(projected, 1),
            "taken_after": after,
        }
        report.line(
            f"limit: {under:.0f} s, and its {count} readings projected {projected:.0f} s after "
            f"{after} of them, so it took up the longer limit offered, {paced.offer:.0f} s, and "
            f"stated {paced.limit:.0f} s of it, {pace.ROOM:g} times the projection at most"
        )
    return [piece for j in range(count) for piece in found[j]]


def _over(one: dict[str, Any], other: dict[str, Any], across: tuple[int, ...]) -> bool:
    """Whether two pieces lie over each other seen along the way on: the same place."""
    return one["file"] == other["file"] and all(
        one["box"][0][a] <= other["box"][1][a] + 1e-6
        and other["box"][0][a] <= one["box"][1][a] + 1e-6
        for a in across
    )


def _places(pieces: list[dict[str, Any]], across: tuple[int, ...]) -> list[list[dict[str, Any]]]:
    """The pieces of every step, gathered into places: those that lie over each other, and
    those over them, as `_over` reads two. Each piece is joined to every earlier one it lies
    over at once, by their roots, so a long way's thousands of pieces gather in seconds."""
    count = len(pieces)
    if not count:
        return []
    names: dict[str, int] = {}
    files = np.array([names.setdefault(p["file"], len(names)) for p in pieces])
    low = np.array([[p["box"][0][a] for a in across] for p in pieces], dtype=float)
    high = np.array([[p["box"][1][a] for a in across] for p in pieces], dtype=float)
    parent = np.arange(count)
    for i in range(1, count):
        over = (
            (files[:i] == files[i])
            & np.all(low[:i] <= high[i] + 1e-6, axis=1)
            & np.all(low[i] <= high[:i] + 1e-6, axis=1)
        )
        joined = np.flatnonzero(over)
        if not len(joined):
            continue
        roots = joined
        while True:
            up = parent[roots]
            if (up == roots).all():
                break
            roots = up
        parent[np.unique(roots)] = i
        parent[joined] = i
    roots = np.arange(count)
    while True:
        up = parent[roots]
        if (up == roots).all():
            break
        roots = up
    gathered: dict[int, list[dict[str, Any]]] = {}
    for i, one in enumerate(pieces):
        gathered.setdefault(int(roots[i]), []).append(one)
    return list(gathered.values())


def _deepest(way: Way, place: list[dict[str, Any]], step: float) -> dict[str, Any]:
    """A place's deepest piece, looked for between the steps too, halving down to `REFINE`."""
    best = max(place, key=lambda p: (p["depth_mm"], p["volume_mm3"]))
    half = step / 2
    while half >= REFINE:
        for out in (best["out_mm"] - half, best["out_mm"] + half):
            if out < 0 or out > way.offsets[0]:
                continue
            for piece in way.pieces(out):
                if _over(piece, best, way.across) and piece["depth_mm"] > best["depth_mm"] + 1e-9:
                    best = piece
        half /= 2
    return best


class Rays:
    """The second method: rays along the way on, through a mesh of each part."""

    def __init__(self, way: Way) -> None:
        self.way = way
        # `fit-on`'s own way has its meshes made already; `load`'s way in (`way_in`) doesn't.
        made = getattr(way, "meshes", None)
        if made is not None:
            self.moving, self.onto = made()
        else:
            self.moving, self.onto = _mesh(way.moving), [_mesh(shape) for shape in way.onto]
        self.dropped = 0
        low, high = _box(way.moving)
        lows, highs = zip(*(_box(shape) for shape in way.onto), strict=True)
        across = list(way.across)
        self.low = np.maximum(low, np.min(lows, axis=0))[across]
        self.high = np.minimum(high, np.max(highs, axis=0))[across]
        self.whole: Grid | None = None
        if (self.high > self.low).all():
            self.whole = grid_over(way.axis, self.low, self.high, COARSE, CELLS)

    def _spans(
        self, mesh: tuple[np.ndarray, np.ndarray], grid: Grid
    ) -> tuple[np.ndarray, np.ndarray]:
        first, second = grid.across
        points, facets = mesh
        corners = points[facets]
        end = (
            grid.low[0] + grid.count[0] * grid.spacing,
            grid.low[1] + grid.count[1] * grid.spacing,
        )
        near = (
            (corners[:, :, first].max(axis=1) >= grid.low[0])
            & (corners[:, :, first].min(axis=1) <= end[0])
            & (corners[:, :, second].max(axis=1) >= grid.low[1])
            & (corners[:, :, second].min(axis=1) <= end[1])
        )
        low, high, odd = spans(*crossings(points, facets[near], grid), grid.cells)
        self.dropped += odd
        return low, high

    def every_step(self) -> list[dict[str, Any]]:
        """At each step, for each file, the rays over the whole outline that run inside both
        parts, where they're two rays or more across."""
        if self.whole is None:
            return []
        grid = self.whole
        moving = self._spans(self.moving, grid)
        found = []
        for name, mesh in zip(self.way.names, self.onto, strict=True):
            other = self._spans(mesh, grid)
            both = np.flatnonzero(~np.isnan(moving[0][:, 0]) & ~np.isnan(other[0][:, 0]))
            if not len(both):
                continue
            mine = (moving[0][both], moving[1][both])
            theirs = (other[0][both], other[1][both])
            for out in self.way.offsets:
                flagged = np.zeros(grid.cells, dtype=bool)
                flagged[both] = shared(mine, theirs, self.way.sign * out) > 0
                wide = thick(flagged, grid)
                if wide.any():
                    found.append(
                        {"file": name, "out_mm": out, "at": grid.centres(np.flatnonzero(wide))}
                    )
        return found

    def depth(self, piece: dict[str, Any]) -> tuple[float | None, float]:
        """A place's depth again: rays `FINE` apart over its box, and the least width of the
        outline of those that run inside both parts, with a ray's spacing for the rays' own
        width. None where no ray runs inside both."""
        across = list(self.way.across)
        low = np.array(piece["box"][0])[across] - 10 * FINE
        high = np.array(piece["box"][1])[across] + 10 * FINE
        grid = grid_over(self.way.axis, low, high, FINE, PLACE)
        moving = self._spans(self.moving, grid)
        other = self._spans(self.onto[self.way.names.index(piece["file"])], grid)
        both = np.flatnonzero(~np.isnan(moving[0][:, 0]) & ~np.isnan(other[0][:, 0]))
        if not len(both):
            return None, grid.spacing
        inside = shared(
            (moving[0][both], moving[1][both]),
            (other[0][both], other[1][both]),
            self.way.sign * piece["out_mm"],
        )
        cells = both[inside > 0]
        if not len(cells):
            return None, grid.spacing
        return least_width(grid.centres(cells))[0] + grid.spacing, grid.spacing


def run(args: Any, report: Report) -> None:
    way = Way(args)
    say_placed(
        report,
        way.placed,
        getattr(args, "placed", None),
        [args.moving, *args.onto],
        way.parts,
        way.moved,
    )
    every = _read(way, report)
    places = []
    for group in _places(every, way.across):
        outs = sorted({p["out_mm"] for p in group})
        best = dict(_deepest(way, group, way.step))
        best.update(first_mm=outs[-1], last_mm=outs[0], readings=len(outs), seated=outs[0] == 0)
        places.append(best)
    places.sort(key=lambda p: (-p["depth_mm"], -p["volume_mm3"]))
    rays = Rays(way)
    apart = []
    for place in places:
        again, spacing = rays.depth(place)
        place["depth_rays_mm"] = again
        place["rays_mm"] = spacing
        if again is None:
            apart.append(
                f"OCCT's common finds an overlap with {place['file']} at "
                f"{_xyz(place['box'][0])} to {_xyz(place['box'][1])}, {place['out_mm']:g} mm "
                f"out, and no ray {spacing:.3g} mm apart runs inside both parts there"
            )
        elif abs(again - place["depth_mm"]) > 2 * spacing + DEPTH:
            apart.append(
                f"the overlap with {place['file']} at {_xyz(place['box'][0])} to "
                f"{_xyz(place['box'][1])}, {place['out_mm']:g} mm out, is "
                f"{place['depth_mm']:.3f} mm deep by OCCT's common and {again:.3f} by rays "
                f"{spacing:.3g} mm apart"
            )
    strays = []
    for met in rays.every_step():
        boxes = [
            p["box"] for p in every if p["file"] == met["file"] and p["out_mm"] == met["out_mm"]
        ]
        pad = rays.whole.spacing if rays.whole else 0.0
        lone = np.ones(len(met["at"]), dtype=bool)
        for low, high in boxes:
            inside = np.ones(len(met["at"]), dtype=bool)
            for column, axis in enumerate(way.across):
                inside &= (met["at"][:, column] >= low[axis] - pad) & (
                    met["at"][:, column] <= high[axis] + pad
                )
            lone &= ~inside
        if lone.any():
            where = met["at"][lone]
            strays.append(
                {
                    "file": met["file"],
                    "out_mm": met["out_mm"],
                    "rays": int(lone.sum()),
                    "from": where.min(axis=0).tolist(),
                    "to": where.max(axis=0).tolist(),
                }
            )
    if strays:
        first = strays[0]
        names = "".join(AXES[a] for a in way.across)
        apart.append(
            f"{first['rays']} rays run inside both {way.name} and {first['file']} with it "
            f"{first['out_mm']:g} mm out, from {names} {_xyz(first['from'])} to "
            f"{_xyz(first['to'])}, where OCCT's common finds no overlap"
            + (f"; and at {len(strays) - 1} more readings" if len(strays) > 1 else "")
        )
    # Each place names its file, as `arm` and `bend` read it, and the copy it's read as.
    for place in places:
        place["read_as"] = place["file"]
        place["file"] = way.files[place["read_as"]]
    _say(args, report, way, places, rays, apart, strays, every)


def _say(
    args: Any,
    report: Report,
    way: Way,
    places: list[dict[str, Any]],
    rays: Rays,
    apart: list[str],
    strays: list[dict[str, Any]],
    every: list[dict[str, Any]],
) -> None:
    """The reply: each place, deepest first, the readings, the second check, and the verdict."""
    outs = way.offsets
    steps = []
    for out in outs:
        here = [p for p in every if p["out_mm"] == out]
        steps.append(
            {
                "out_mm": out,
                "pieces": len(here),
                "overlap_mm3": sum(p["volume_mm3"] for p in here),
                "depth_mm": max((p["depth_mm"] for p in here), default=0.0),
            }
        )
    spacing = rays.whole.spacing if rays.whole else None
    report.numbers["moving"] = way.name
    # The parts that moved with it, and how many solids moved: a file of several pieces slid
    # as one body is said by the end checks (mqucifer/print-shop#434).
    report.numbers["moving_with"] = [one.part for one in way.moving_with]
    report.numbers["moving_solids"] = len(way.moving.Solids)
    report.numbers["onto"] = way.names
    report.numbers["along"] = args.along
    report.numbers["from_mm"] = outs[0]
    report.numbers["from_clear"] = way.cleared
    report.numbers["step_mm"] = way.step
    report.numbers["step_given"] = way.given_step
    report.numbers["near_mm"] = [[lo, hi] for lo, hi in way.near]
    report.numbers["far_step_mm"] = way.far
    report.numbers["readings"] = len(outs)
    report.numbers["places"] = places
    report.numbers["depth_mm"] = places[0]["depth_mm"] if places else 0.0
    report.numbers["steps"] = steps
    report.numbers["rays"] = {
        "over_all_mm": spacing,
        "count": rays.whole.cells if rays.whole else 0,
        "dropped": rays.dropped,
        "strays": strays,
    }
    report.numbers["printed_to"] = way.printed_to
    for name, height in way.printed_to.items():
        report.line(
            f"--printed-to: {name} as it's printed up to z={height:g} in its own frame, what's "
            "above taken off"
        )
    read = f"from {outs[0]:g} mm out along {args.along} to where it sits, read every "
    read += f"{way.step if way.near else way.far:g} mm"
    if way.far > way.step and way.near:
        near = _stretches(way.near)
        read += (
            f" wherever anything of what it goes onto can meet it ({near} mm out), and every "
            f"{way.far:g} mm elsewhere, where nothing can"
        )
        report.line(
            f"--step not given: every {way.step:g} mm from {near} mm out, where something of "
            f"what it goes onto can meet {way.name}, read over each cell seen along "
            f"{args.along}, and every {way.far:g} mm elsewhere, where nothing can: "
            f"{len(outs)} readings"
        )
    elif way.far > way.step:
        read += ", as nothing of what it goes onto can meet it anywhere along it"
        report.line(
            f"--step not given: every {way.far:g} mm, as nothing of what it goes onto can meet "
            f"{way.name} anywhere along {args.along}, read over each cell seen along it: "
            f"{len(outs)} readings"
        )
    if way.cleared:
        report.line(
            f"--from clear: {outs[0]:g} mm out, where {way.name}'s box is past every other "
            f"file's along {args.along}, and a step more"
        )
    for number, place in enumerate(places[:SHOWN]):
        lasts = (
            f"at {place['first_mm']:g} mm out"
            if place["readings"] == 1
            else f"from {place['first_mm']:g} mm out to {place['last_mm']:g}"
        )
        seated = (
            ", where it sits"
            if place["seated"] and place["readings"] == 1
            else (", and still where it sits" if place["seated"] else "")
        )
        report.line(
            f"places.{number}: {way.name} passes through {place['read_as']} {lasts}{seated}; "
            f"deepest {place['out_mm']:g} mm out, {place['depth_mm']:.3f} mm deep across "
            f"{_way(place['across'])} and {place['along_mm']:.3f} mm along, "
            f"{place['height_mm']:.3f} mm of the way and {place['volume_mm3']:.3f} mm³, at "
            f"{_xyz(place['box'][0])} to {_xyz(place['box'][1])}"
        )
    if len(places) > SHOWN:
        report.line(f"and {len(places) - SHOWN} more places, each shallower, in places")
    if places:
        said = "; ".join(
            f"places.{n} {p['depth_mm']:.3f} mm by OCCT's common and "
            + (f"{p['depth_rays_mm']:.3f}" if p["depth_rays_mm"] is not None else "none")
            + f" by rays {p['rays_mm']:.3g} mm apart"
            for n, p in enumerate(places[:SHOWN])
        )
        report.second(
            f"each place's depth again, by rays along the way on through both meshes: {said}"
        )
    if spacing is None:
        report.second(
            f"seen along {args.along}, {way.name}'s box and the others' don't cross, so no ray "
            "passes through both"
        )
    else:
        found = "none" if not strays else f"{len(strays)} readings with one"
        report.second(
            f"{rays.whole.cells if rays.whole else 0} rays {spacing:.3g} mm apart over the whole "
            f"outline, at each of the {len(outs)} readings, looking for an overlap two rays or "
            f"more across that OCCT's common didn't find: {found}"
            + (f" ({rays.dropped} rays ran along an edge and weren't read)" if rays.dropped else "")
        )
    if apart:
        report.verdict("DISAGREE", "; ".join(apart)[:900])
        return
    if not places:
        report.verdict("CLEAR", f"nothing is in {way.name}'s way {read}")
        return
    passing = [p for p in places if not p["seated"]]
    sits = [p for p in places if p["seated"]]
    why = []
    if passing:
        deepest = passing[0]
        why.append(
            f"{way.name} passes through {deepest['read_as']} on its way on, {read}, at "
            f"{len(passing)} place(s): the deepest is {deepest['depth_mm']:.3f} mm deep across "
            f"{_way(deepest['across'])}, as places.{places.index(deepest)}.depth_mm, and "
            f"{deepest['along_mm']:.3f} mm along, at {_xyz(deepest['box'][0])} to "
            f"{_xyz(deepest['box'][1])}, with it {deepest['out_mm']:g} mm out. What's there has "
            "to move aside that far for it to pass"
        )
        report.line(
            "What bends there: read whether it takes it with `bend FILE --arm BOX --root PLANE "
            f"--push {deepest['depth_mm']:.3g} --toward DIR`, the box round the arm that has to "
            "move, DIR the way across that it moves"
        )
    if sits:
        first = sits[0]
        why.append(
            f"{way.name} overlaps {first['read_as']} where it sits, at {_xyz(first['box'][0])} to "
            f"{_xyz(first['box'][1])} with it {first['out_mm']:g} mm out"
            + (f", and at {len(sits) - 1} more place(s)" if len(sits) > 1 else "")
            + ", as places."
            + f"{places.index(first)}: no bend clears an overlap where a part sits, and "
            "`clearance` reads it"
        )
    report.verdict("BLOCKED", "; and ".join(why))
