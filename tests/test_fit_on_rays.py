"""`fit-on`'s second method with no FreeCAD: rays through two meshes, read against arithmetic.

The rays are what says a boolean was right, so they're held on their own here, on meshes made by
hand: a block, and a small block that comes down into it.
"""

from __future__ import annotations

import numpy as np
import pytest

from print_shop.bench import fit_on


def block(
    low: tuple[float, float, float], high: tuple[float, float, float]
) -> tuple[np.ndarray, np.ndarray]:
    """A box as a closed mesh of 12 triangles."""
    (x0, y0, z0), (x1, y1, z1) = low, high
    points = np.array(
        [[x, y, z] for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)], dtype=float
    )
    quads = [(0, 1, 3, 2), (4, 5, 7, 6), (0, 1, 5, 4), (2, 3, 7, 6), (0, 2, 6, 4), (1, 3, 7, 5)]
    facets = np.array([t for a, b, c, d in quads for t in ((a, b, c), (a, c, d))])
    return points, facets


def rays_over(
    grid: fit_on.Grid, *meshes: tuple[np.ndarray, np.ndarray]
) -> list[tuple[np.ndarray, np.ndarray]]:
    found = []
    for points, facets in meshes:
        low, high, odd = fit_on.spans(*fit_on.crossings(points, facets, grid), grid.cells)
        assert odd == 0, "no ray runs along an edge"
        found.append((low, high))
    return found


def test_a_rectangle_s_least_width_is_its_short_side_whichever_way_it_s_turned() -> None:
    corners = np.array([[0, 0], [8, 0], [8, 0.6], [0, 0.6]], dtype=float)
    for degrees in (0, 30, 90, 137):
        turn = np.radians(degrees)
        spin = np.array([[np.cos(turn), -np.sin(turn)], [np.sin(turn), np.cos(turn)]])
        width, across, along = fit_on.least_width(corners @ spin.T + [3, -2])
        assert width == pytest.approx(0.6) and along == pytest.approx(8.0)
        assert abs(across @ (spin @ [0, 1])) == pytest.approx(1.0), "across its short side"


def test_points_on_a_line_have_no_width() -> None:
    width, _, along = fit_on.least_width(np.array([[0, 0], [1, 1], [2, 2]], dtype=float))
    assert width == 0 and along == pytest.approx(2 * 2**0.5)


def test_readings_run_from_out_to_seated_and_start_where_asked() -> None:
    assert fit_on.offsets(6, 0.25)[:2] == [6, 5.75] and len(fit_on.offsets(6, 0.25)) == 25
    assert fit_on.offsets(1.1, 0.5) == [1.1, 1.0, 0.5, 0.0]
    assert fit_on.offsets(0.1, 0.25) == [0.1, 0.0]


def test_where_a_part_can_meet_something_is_where_their_extents_overlap_along_the_way() -> None:
    """A part from z 2 to 3.5 and a lip from 10 to 10.5 (mqucifer/print-shop#430). Going out
    along +z it meets the lip from 6.5 mm out to 8.5; along -z, never, as the stretch is before
    where it sits."""
    assert fit_on.stretch(2, 3.5, (10, 10.5), 1) == (6.5, 8.5)
    assert fit_on.stretch(2, 3.5, (10, 10.5), -1) == (-8.5, -6.5)
    assert fit_on.stretch(2, 3.5, (-5, -4), -1) == (6, 8.5)


def test_stretches_that_meet_are_one() -> None:
    assert fit_on.merged([(6, 8), (0, 1), (7.5, 9), (9, 10)]) == [(0, 1), (6, 10)]
    assert fit_on.merged([]) == []


def test_a_long_way_is_read_fine_where_something_lies_in_it_and_coarse_elsewhere() -> None:
    """600.25 mm from clear with a lip in the way from 6.5 to 8.5: every 0.25 mm from a step
    before it to a step past it, and 6 mm apart elsewhere, so 600 mm is 113 readings, not 2402.
    Nothing in the way: 6.25 mm apart, and the start. Short, each 0.25, as before."""
    near = [(6.5, 8.5)]
    far = fit_on.far_step(600.25, 0.25, near)
    assert far == 6.0
    outs = fit_on.planned(600.25, 0.25, near, far)
    assert outs[:3] == [600.25, 600.0, 594.0] and outs[-1] == 0.0
    fine = [o for o in outs if 6 < o < 12]
    assert fine == [6.25 + 0.25 * k for k in range(10, -1, -1)]
    assert len(outs) == 113 < fit_on.READINGS
    assert all(abs(o / far - round(o / far)) < 1e-9 for o in outs if o > 12 and o != 600.25)
    assert fit_on.far_step(600.25, 0.25, []) == 6.25
    assert len(fit_on.planned(600.25, 0.25, [], 6.25)) == 600 / 6.25 + 2
    assert fit_on.far_step(6, 0.25, [(0, 4)]) == 0.25
    assert fit_on.planned(6, 0.25, [(0, 4)], 0.25) == fit_on.offsets(6, 0.25)


def test_a_far_step_keeps_any_length_of_way_near_the_far_readings() -> None:
    for start in (30.25, 600.25, 5000.0, 12345.5):
        far = fit_on.far_step(start, 0.25, [(0, 10)])
        assert far / 0.25 == round(far / 0.25), "a whole number of steps"
        count = len(fit_on.planned(start, 0.25, [(0, 10)], far))
        assert count <= 10 / 0.25 + 3 + fit_on.FAR + 2, (start, count)


def test_rays_read_how_far_a_block_is_inside_another_at_each_step() -> None:
    """A block 2 x 0.6 mm, 3 mm tall, sitting 1 mm into the top of a block 10 x 10 x 5. Moved
    up by less than 1 mm it's still inside by what's left, and at 1 mm it isn't."""
    base = block((0, 0, 0), (10, 10, 5))
    small = block((4, 4, 4), (6, 4.6, 7))
    grid = fit_on.grid_over(2, (0, 0), (10, 10), 0.02, 400_000)
    under, moving = rays_over(grid, base, small)
    both = np.flatnonzero(~np.isnan(under[0][:, 0]) & ~np.isnan(moving[0][:, 0]))
    assert len(both) == pytest.approx(2 * 0.6 / grid.spacing**2, rel=0.02), "its footprint"
    pick = (moving[0][both], moving[1][both]), (under[0][both], under[1][both])
    for up, inside in ((0.0, 1.0), (0.4, 0.6), (0.98, 0.02), (1.0, 0.0), (2.0, 0.0)):
        lengths = fit_on.shared(*pick, up)
        assert lengths == pytest.approx(inside, abs=1e-9), up
    # The depth the command reads from them: the least width of the rays inside both, and a
    # ray's spacing for the rays' own width.
    cells = both[fit_on.shared(*pick, 0.0) > 0]
    depth = fit_on.least_width(grid.centres(cells))[0] + grid.spacing
    assert depth == pytest.approx(0.6, abs=2 * grid.spacing)


def test_a_block_with_a_hollow_is_read_in_two_stretches() -> None:
    """A ray through a shell goes in, out, in and out: what's inside the hollow isn't inside the
    part."""
    points, facets = block((0, 0, 0), (10, 10, 10))
    hole_points, hole_facets = block((2, 2, 2), (8, 8, 8))
    shell = (np.vstack([points, hole_points]), np.vstack([facets, hole_facets + len(points)]))
    probe = block((4, 4, 3), (6, 6, 7))
    grid = fit_on.grid_over(2, (3, 3), (7, 7), 0.1, 400_000)
    walls, inside = rays_over(grid, shell, probe)
    both = np.flatnonzero(~np.isnan(walls[0][:, 0]) & ~np.isnan(inside[0][:, 0]))
    assert walls[0].shape[1] == 2, "two stretches a ray"
    pick = (inside[0][both], inside[1][both]), (walls[0][both], walls[1][both])
    assert fit_on.shared(*pick, 0.0).max() == 0, "in the hollow, clear of the walls"
    assert fit_on.shared(*pick, 2.0) == pytest.approx(1.0), "1 mm into the top wall"


def test_a_sliver_one_ray_wide_isnt_an_overlap_and_a_block_of_rays_is() -> None:
    grid = fit_on.Grid(2, (0.0, 0.0), 0.1, (6, 6))
    flagged = np.zeros((6, 6), dtype=bool)
    flagged[2, :] = True  # a line of rays: two faces whose chords cross
    assert not fit_on.thick(flagged.reshape(-1), grid).any()
    flagged[3, 1:3] = True
    wide = fit_on.thick(flagged.reshape(-1), grid).reshape(6, 6)
    assert wide.sum() == 4 and wide[2:4, 1:3].all()


def test_a_stretch_shorter_than_the_chords_cross_isnt_counted() -> None:
    low, high = np.array([[0.0]]), np.array([[5.0]])
    just = (np.array([[5.0 - fit_on.LENGTH / 2]]), np.array([[9.0]]))
    assert fit_on.shared(just, (low, high), 0.0) == pytest.approx(0.0)
    assert fit_on.shared(just, (low, high), -1.0) == pytest.approx(1 + fit_on.LENGTH / 2)


def test_a_ray_that_crosses_a_mesh_an_odd_number_of_times_is_dropped_and_counted() -> None:
    cells = np.array([0, 0, 1, 1, 1, 2])
    depths = np.array([1.0, 3.0, 0.0, 2.0, 4.0, 7.0])
    low, high, odd = fit_on.spans(cells, depths, 4)
    assert odd == 2
    assert (low[0, 0], high[0, 0]) == (1.0, 3.0)
    assert np.isnan(low[1:]).all() and np.isnan(high[1:]).all()


def joined(*meshes: tuple[np.ndarray, np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    """Closed meshes as one, each its own shell."""
    points, facets, at = [], [], 0
    for p, f in meshes:
        points.append(p)
        facets.append(f + at)
        at += len(p)
    return np.concatenate(points), np.concatenate(facets)


def reach(
    moving: tuple[np.ndarray, np.ndarray], other: tuple[np.ndarray, np.ndarray], sign: int,
    start: float,
) -> list[tuple[float, float]]:
    """Where along the way the two can meet, by `fit-on`'s own rule (mqucifer/print-shop#430)."""
    boxes = [(m[0].min(axis=0), m[0].max(axis=0)) for m in (moving, other)]
    grid = fit_on.reach_grid(boxes[0], boxes[1:], 2)
    assert grid is not None
    pad = fit_on.CHORD + 1e-6
    mine = fit_on.heights(moving, grid, pad)
    return fit_on.meeting(mine, fit_on.heights(other, grid, pad), sign, start)


#: An angle-section leg 600 tall, flanges 5 thick and 30 wide, and its way out down, -z.
LEG = joined(block((0, 0, 0), (5, 30, 600)), block((5, 0, 0), (30, 5, 600)))


def test_a_tall_part_passing_a_short_one_inside_its_box_but_not_its_material_meets_it_nowhere(
) -> None:
    """A block in the angle's notch, 1 mm clear of both flanges, near the leg's foot: inside the
    leg's box seen from above, never under its material. Going out down the whole 598 mm the
    leg meets it nowhere, where the boxes alone said everywhere."""
    notch = block((6, 6, 2), (16, 16, 12))
    assert reach(LEG, notch, -1, 598.25) == []


def test_a_short_part_touching_a_tall_one_meets_it_all_along() -> None:
    """The block against the flange: they touch the whole way, and something thin could be
    anywhere on it, so it's in the way until the leg's top passes the block's foot, 598 mm out."""
    touching = block((5, 6, 2), (15, 16, 12))
    ((lo, hi),) = reach(LEG, touching, -1, 598.25)
    assert lo == 0 and hi == pytest.approx(598 + 2 * (fit_on.CHORD + 1e-6))


def test_a_thin_lip_is_met_only_where_the_part_passes_it() -> None:
    """A shelf 1.5 thick going up past a lip from z 10 to 10.5 meets it from 6.5 to 8.5 mm out,
    the chords' pad on each end; under the shelf, its floor only touches it."""
    shelf = block((-27.8, -25, 2), (27.8, 25, 3.5))
    lip = joined(block((-30, -30, 0), (30, 30, 2)), block((-28, -30, 10), (-27.5, 30, 10.5)))
    found = reach(shelf, lip, 1, 600.25)
    pad = 2 * (fit_on.CHORD + 1e-6)
    assert found[-1] == pytest.approx((6.5 - pad, 8.5 + pad))
    assert all(hi <= pad + 1e-9 for lo, hi in found[:-1]), "the floor, touching"


def test_stretches_in_a_cell_that_meet_are_one() -> None:
    cells, low, high = fit_on.merged_cells(
        np.array([3, 1, 3, 3, 1]), np.array([0.0, 5, 1, 9, 0]), np.array([2.0, 6, 4, 10, 1])
    )
    assert cells.tolist() == [1, 1, 3, 3]
    assert low.tolist() == [0, 5, 0, 9] and high.tolist() == [1, 6, 4, 10]


def test_the_readings_are_never_past_the_cap() -> None:
    """Fine readings just under the cap, 1989 to 1999 of them, leave room for few far ones:
    never more than 2000 in all, the far ones further apart till they fit. 2000 fine and the
    start are over it, and so is 2401 fine (mqucifer/print-shop#430)."""
    for fine_mm in (497.0, 498.5, 499.0, 499.25, 499.5):
        near = [(0.0, fine_mm - 0.25)]
        assert fit_on.fine_readings(900.0, 0.25, near) == fine_mm / 0.25 + 1
        plan = fit_on.readings_for(900.0, 0.25, near)
        assert plan is not None, fine_mm
        outs, far = plan
        assert len(outs) <= fit_on.READINGS and outs[0] == 900 and outs[-1] == 0, fine_mm
        assert far / 0.25 == round(far / 0.25)
    assert fit_on.fine_readings(900.0, 0.25, [(0.0, 499.5)]) == fit_on.READINGS
    assert fit_on.readings_for(900.0, 0.25, [(0.0, 499.5)]) is None
    assert fit_on.readings_for(900.0, 0.25, [(0.0, 600.0)]) is None


def test_a_ray_along_a_box_s_diagonals_is_inside_it_once() -> None:
    """The ray at x = y crosses the top's and the bottom's diagonal, each an edge of two
    triangles: at 0, 0, 10 and 10. Said once each, it's inside from 0 to 10, as every other
    ray is."""
    points, facets = block((0, 0, 0), (2, 2, 10))
    grid = fit_on.Grid(2, (0.5, 0.5), 1.0, (1, 1))
    cells, depths = fit_on.crossings(points, facets, grid)
    assert sorted(depths.tolist()) == [0, 0, 10, 10], "both triangles of each face"
    low, high, odd = fit_on.spans(cells, depths, grid.cells)
    assert odd == 0 and (low[0, 0], high[0, 0]) == (0, 10)
    assert np.isnan(low[0, 1:]).all()
    pad = fit_on.CHORD
    cell, lo, hi = fit_on.heights((points, facets), grid, pad)
    assert cell.tolist() == [0] and (lo[0], hi[0]) == (pytest.approx(-pad), pytest.approx(10 + pad))
