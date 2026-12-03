"""A printed part's elements' blends of skin and core (mqucifer/print-shop#363), without FreeCAD:
the laminate of a band of walls or shells, the column where two bands meet along an edge, and
the series blend, each against the bounds the Sponsor holds them to; and the polygon test a
layer's sparse area is read by."""

from __future__ import annotations

import math

import numpy as np
import pytest

from print_shop.bench import as_printed, classify, infill
from print_shop.bench.assembly import MATERIALS
from print_shop.bench.printed import Settings

UP, ALONG, ACROSS = np.eye(3)[2], np.eye(3)[0], np.eye(3)[1]


@pytest.fixture(scope="module")
def phases() -> tuple[np.ndarray, np.ndarray]:
    """PETG's skin, and a 20% grid's core laid along x, in the assembly's axes."""
    core = infill.core(Settings(pattern="grid", infill=20, infill_angle=0), MATERIALS["petg"])
    skin = infill.isotropic(MATERIALS["petg"].modulus_mpa, MATERIALS["petg"].poisson)
    return skin, core.stiffness(UP, ALONG, ACROSS)


def modulus(tensor: np.ndarray, way: np.ndarray) -> float:
    return float(infill.pulled(tensor, way / np.linalg.norm(way)))


def across(tensor: np.ndarray, turn: np.ndarray, which: list[int]) -> np.ndarray:
    """A stiffness's block of the terms `which`, in axes `turn`, the others' strain held."""
    return np.asarray(classify._mandel(classify._turned(tensor, turn))[np.ix_(which, which)])


def in_series(skin: np.ndarray, core: np.ndarray, share: float, turn: np.ndarray,
              which: list[int]) -> np.ndarray:
    """The two phases' blocks of `which` in series by share: each inverted, added, inverted."""
    soft = share * np.linalg.inv(across(core, turn, which))
    soft += (1 - share) * np.linalg.inv(across(skin, turn, which))
    return np.asarray(np.linalg.inv(soft))


@pytest.mark.parametrize("share", [0.125, 0.25, 0.5, 0.75, 0.875])
@pytest.mark.parametrize("normal", [UP, ACROSS, np.array([0.3, -0.5, 0.81])])
def test_a_band_element_is_in_series_across_its_face_and_no_stiffer_along_it_than_its_skin(
    phases: tuple[np.ndarray, np.ndarray], share: float, normal: np.ndarray
) -> None:
    """The Sponsor's test (mqucifer/print-shop#363): a band element's laminate is in series
    across its face, its stiffness across, with its strain along the face held as its layers
    hold it, the two phases' own in series by share, exactly; and along the face no stiffer
    than its shares side by side, Voigt's, and within 2% of it, Poisson's coupling between.

    Not that a pull across reads no stiffer than Reuss's series of the two free to shrink
    every way: a laminate's layers are held to one another along the face, so its stiff skin
    stops its core shrinking there, as it does in a print, and a pull across reads up to 17%
    stiffer than Reuss's at a core of seven eighths. That's the layers' own, not a mix read
    stiffer than it is. On a face slanted to the core's lines, its across terms are coupled,
    so it's the whole of what's across, held so, that's in series: its block of the stiffness,
    each phase's inverted, added by share and inverted back."""
    skin, core = phases
    normal = normal / np.linalg.norm(normal)
    blend = classify.laminate(skin, core, share, normal)
    turn = classify._frame_of(normal)
    assert np.allclose(across(blend, turn, classify._ACROSS),
                       in_series(skin, core, share, turn, classify._ACROSS), rtol=1e-9)
    side_by_side = share * core + (1 - share) * skin
    assert modulus(blend, normal) <= modulus(side_by_side, normal)
    for way in turn[:2]:
        along = modulus(blend, way)
        assert along <= modulus(side_by_side, way) * (1 + 1e-9)
        assert along == pytest.approx(modulus(side_by_side, way), rel=0.03)
        assert along > 2 * modulus(classify.reuss(skin, core, share), way)


@pytest.mark.parametrize("share", [0.25, 0.5, 0.75])
def test_where_two_bands_meet_it_s_side_by_side_along_their_edge_and_in_series_across(
    phases: tuple[np.ndarray, np.ndarray], share: float
) -> None:
    """A column along an edge where two bands meet: along the edge, as stiff as its shares side
    by side and no stiffer; across it in series, all of what's across held with the strain
    along the edge as its bands hold it, each phase's block inverted, added by share and
    inverted back."""
    skin, core = phases
    blend = classify.column(skin, core, share, ALONG)
    series = classify.reuss(skin, core, share)
    side_by_side = share * core + (1 - share) * skin
    assert modulus(blend, ALONG) <= modulus(side_by_side, ALONG) * (1 + 1e-9)
    assert modulus(blend, ALONG) == pytest.approx(modulus(side_by_side, ALONG), rel=0.02)
    turn = classify._frame_of(ALONG)[[2, 0, 1]]
    assert np.allclose(across(blend, turn, classify._AROUND),
                       in_series(skin, core, share, turn, classify._AROUND), rtol=1e-9)
    for way in (UP, ACROSS):
        # A pull across reads above Reuss's free series only by the edge's strain held.
        assert modulus(blend, way) <= modulus(series, way) * 1.15


@pytest.mark.parametrize("share", [0.25, 0.5, 0.75])
def test_in_series_is_the_softest_blend_every_way(
    phases: tuple[np.ndarray, np.ndarray], share: float
) -> None:
    skin, core = phases
    series = classify.reuss(skin, core, share)
    side_by_side = share * core + (1 - share) * skin
    for way in (UP, ALONG, ACROSS, np.array([1.0, 1.0, 1.0])):
        assert modulus(series, way) <= modulus(side_by_side, way)
        assert modulus(series, way) <= modulus(classify.laminate(skin, core, share, UP), way) * (
            1 + 1e-6)


def test_a_blend_of_one_material_is_that_material(phases: tuple[np.ndarray, np.ndarray]) -> None:
    skin, core = phases
    turned = np.array([0.3, 0.5, 0.8]) / np.linalg.norm([0.3, 0.5, 0.8])
    for blend in (classify.laminate, classify.column):
        assert np.allclose(blend(skin, skin, 0.4, turned), skin)
        assert np.allclose(blend(skin, core, 0.0, turned), skin)
        assert np.allclose(blend(skin, core, 1.0, turned), core)
    assert np.allclose(classify.reuss(core, core, 0.3), core)


def test_a_face_s_normal_groups_with_itself_either_way_round() -> None:
    """Ways within a degree group together, and a flat face's own normal is its group's, so
    no laminate's layers lean off its face (mqucifer/print-shop#363)."""
    ways = np.array([UP, -UP, ACROSS, [0.0, -1.0, 0.0], [math.sin(0.001), 0.0, math.cos(0.001)]])
    groups, mean = classify.way_groups(ways)
    assert groups[0] == groups[1] == groups[4] and groups[2] == groups[3]
    assert groups[0] != groups[2]
    assert np.allclose(np.abs(mean[groups[2]]), ACROSS)
    assert abs(float(mean[groups[0]] @ UP)) == pytest.approx(1.0, abs=1e-6)


def test_a_point_is_in_a_layer_s_area_by_its_rings_holes_and_all() -> None:
    outer = np.array([[0, 0], [10, 0], [10, 10], [0, 10]], dtype=float)
    hole = np.array([[4, 4], [6, 4], [6, 6], [4, 6]], dtype=float)
    points = np.array([[1, 1], [5, 5], [11, 5], [5, 9.5], [4.5, 5]], dtype=float)
    assert classify.inside([outer, hole], points).tolist() == [True, False, False, True, False]


def test_a_share_is_its_step_a_sixteenth_apart() -> None:
    # Toward core, the soft side: any core is an eighth at least (mqucifer/print-shop#363's
    # review).
    assert classify.step_of(np.array([0.0, 0.06, 0.07, 0.5, 0.99, 1.0])).tolist() == [
        0, 1, 2, 8, 16, 16]


def test_an_element_s_64_points_are_each_an_equal_part_of_it() -> None:
    corners = np.array([[[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]]], dtype=float)
    points = classify.fine_middles(corners)
    assert points.shape == (1, 64, 3)
    assert np.allclose(points[0].mean(axis=0), corners[0].mean(axis=0))
    assert len({tuple(np.round(p, 9)) for p in points[0]}) == 64


@pytest.mark.parametrize("share", [0.125, 0.5, 0.875])
@pytest.mark.parametrize("kind", [classify.LAMINATE, classify.COLUMN, classify.SERIES])
def test_a_mixed_element_s_core_strain_is_the_one_its_blend_gives_it(
    phases: tuple[np.ndarray, np.ndarray], share: float, kind: int
) -> None:
    """A mixed element's core is judged at its own strain (`classify.core_strain`,
    mqucifer/print-shop#363), the weaker side by its own limits: with the skin's the rest of
    the element's, the two phases' stresses by share are the blend's at the element's strain;
    along a laminate's face and a column's edge both are strained alike, and what's across
    carries the same stress in both."""
    skin, core = phases
    way = {classify.LAMINATE: np.array([0.3, -0.5, 0.81]), classify.COLUMN: ALONG,
           classify.SERIES: None}[kind]
    if way is not None:
        way = way / np.linalg.norm(way)
    blend = {classify.LAMINATE: classify.laminate, classify.COLUMN: classify.column}
    tensor = (blend[kind](skin, core, share, way) if way is not None
              else classify.reuss(skin, core, share))
    strain = np.array([[1.0, 0.3, 0.2], [0.3, -0.4, 0.1], [0.2, 0.1, -0.2]]) * 1e-3
    own = np.einsum("ijkl,kl->ij", classify.core_strain(kind, skin, core, share, way), strain)
    rest = (strain - share * own) / (1 - share)
    stress_core = np.einsum("ijkl,kl->ij", core, own)
    stress_skin = np.einsum("ijkl,kl->ij", skin, rest)
    assert np.allclose(share * stress_core + (1 - share) * stress_skin,
                       np.einsum("ijkl,kl->ij", tensor, strain), atol=1e-12)
    if way is None:
        assert np.allclose(stress_core, stress_skin, atol=1e-12)
        return
    turn = classify._frame_of(way) if kind == classify.LAMINATE else classify._frame_of(way)[
        [2, 0, 1]]
    along, across = ((classify._ALONG, classify._ACROSS) if kind == classify.LAMINATE
                     else (classify._AXIS, classify._AROUND))

    def mandel(t: np.ndarray) -> np.ndarray:
        """A strain or stress as Mandel's six, in axes `turn`."""
        m = turn @ t @ turn.T
        r = math.sqrt(2)
        return np.array([m[0, 0], m[1, 1], m[2, 2], r * m[1, 2], r * m[0, 2], r * m[0, 1]])

    assert np.allclose(mandel(own)[along], mandel(rest)[along], atol=1e-12)
    assert np.allclose(mandel(stress_core)[across], mandel(stress_skin)[across], atol=1e-12)
    assert np.allclose(classify.core_strain(kind, skin, core, 1.0, way),
                       np.einsum("ik,jl->ijkl", np.eye(3), np.eye(3)))


def grid_points(low: tuple[float, ...], high: tuple[float, ...], step: float) -> np.ndarray:
    axes = [np.arange(a + step / 2, b, step) for a, b in zip(low, high, strict=True)]
    return np.stack(np.meshgrid(*axes, indexing="ij"), axis=-1).reshape(-1, 3)


def test_a_core_s_strain_is_averaged_over_its_own_cell_and_only_its_core() -> None:
    """mqucifer/print-shop#363: a core's strain is read no finer than its own cell, place by
    place of its elements (`classify.element_averaged`): a strain the same throughout is read
    as it is, every place's cell full of core in the middle; a spike at one place is spread
    over its window, its cell's mean in the core's middle and its eighth's at its corner; and a
    core thinner than its cell is read over what core there is, its fill saying so."""
    cell, step = 4.0, 1.0
    where = grid_points((0, 0, 0), (20, 20, 12), step)
    weights = np.full(len(where), step**3)
    even = np.tile(np.diag([1e-3, -4e-4, 2e-4]), (len(where), 1, 1))
    read = classify.element_averaged(where, even, weights, cell)
    assert np.allclose(read.strain, even[0])
    assert read.fill.max() <= 1 + 1e-9
    middle = np.all(np.abs(read.at - [10, 10, 6]) < 1, axis=1)
    assert np.allclose(read.fill[middle], 1.0)
    # A spike at one place, an element's own peak, is its window's mean, not a line through
    # it: a line explains a window's spread, a spike doesn't (`FIT_HOLDS`). In the core's
    # middle, its cell's mean; at its corner, where an eighth of the cell is core, the mean of
    # that eighth, 8 times the cell's, and no more (mqucifer/print-shop#363's review).
    share = 1e-2 * step**3 / cell**3
    for spot, most in (([10.5, 10.5, 6.5], 1.0), ([0.5, 0.5, 0.5], 8.0)):
        spiked = np.zeros((len(where), 3, 3))
        spiked[np.argmin(np.linalg.norm(where - spot, axis=1))] = np.diag([1e-2, 0, 0])
        peak = classify.element_averaged(where, spiked, weights, cell).strain[:, 0, 0].max()
        assert peak <= most * share * 1.01, (spot, peak / share)
    thin = grid_points((0, 0, 0), (20, 1, 12), step)
    read = classify.element_averaged(thin, np.tile(even[0], (len(thin), 1, 1)),
                                     np.full(len(thin), step**3), cell)  # fmt: skip
    assert np.allclose(read.strain, even[0])
    assert read.fill.max() == pytest.approx(1 / 4, abs=0.06)
    assert np.all(read.at[:, 1] < 1)


def test_a_core_s_cell_is_its_lines_spacing_over_the_density_each_layer_holds() -> None:
    """Grid shares each layer between its two sets, rectilinear lays one a layer at the whole
    density, triangles three a layer (`infill.cell_mm`)."""
    assert infill.cell_mm("grid", 20, 0.407) == pytest.approx(4.07)
    assert infill.cell_mm("rectilinear", 20, 0.407) == pytest.approx(2.035)
    assert infill.cell_mm("triangles", 20, 0.407) == pytest.approx(6.105)
    assert infill.cell_mm("grid", 60, 0.407) == pytest.approx(4.07 / 3)



def _bent_core(cell: float, spacing: float = 1.25) -> tuple[np.ndarray, ...]:
    """A beam's core 8.4 mm across its layers, from 0.6 to 9.0 mm, bent by a strain along it
    that's linear across them: zero at its middle, 1e-3 at its top and bottom. Its places
    `spacing` apart, as sub-tetrahedra's middles are, each weighted alike."""
    xs = np.arange(spacing / 2, 40, spacing)
    ys = np.arange(spacing / 2, 12, spacing)
    zs = np.arange(0.6 + spacing / 2, 9.0, spacing)
    where = np.array([[x, y, z] for x in xs for y in ys for z in zs])
    strain = np.zeros((len(where), 3, 3))
    strain[:, 0, 0] = 1e-3 * (where[:, 2] - 4.8) / 4.2
    return where, strain, np.full(len(where), spacing**3)


def test_a_core_bent_across_its_layers_reads_its_edge_not_half_a_cell_in() -> None:
    """mqucifer/print-shop#363's review: a core's cell is a spacing in its layers' plane, so
    across its layers the strain is the material's own. Averaged over a cube a cell across, a
    linear bending field read half a cell in from the core's edge: 0.525 of the edge's strain
    at a 4.07 mm cell. Fitted across the layers and read at the core's own edge, it reads its
    edge's, to within the layers' own step."""
    for cell in (4.07, 1.36):
        where, strain, weight = _bent_core(cell)

        def core_at(points: np.ndarray) -> np.ndarray:
            return (points[:, 2] >= 0.6) & (points[:, 2] <= 9.0)

        found = classify.element_averaged(where, strain, weight, cell, up=2, core_at=core_at,
                                          step=0.2)  # fmt: skip
        stretch = np.abs(found.strain[:, 0, 0]).max()
        assert stretch >= 0.95e-3, (cell, stretch)
        # And never more than it: the line is the field's own.
        assert stretch <= 1.02e-3, (cell, stretch)


def test_a_layer_that_can_t_be_read_fails_the_band_check_never_borrowed() -> None:
    """mqucifer/print-shop#363's review: a layer GEOS can't read was read from its neighbour's
    rings, and the check, held to those same rings, couldn't see it. It's unread, counted, and
    the check fails on it; short or over past its limits, it fails as before."""
    assert classify.Bands(4, 0.0, 0.0, 0).fails() is None
    unread = classify.Bands(4, 0.0, 0.0, 1).fails()
    assert unread is not None and "1 of its layers" in unread
    assert classify.Bands(4, 1.5 * as_printed.SHORT, 0.0, 0).fails() is not None
    assert classify.Bands(4, 0.0, 1.5 * as_printed.AGREE, 0).fails() is not None


def test_a_share_steps_toward_core_never_away() -> None:
    """mqucifer/print-shop#363's review: a share stepped to the nearest eighth read an element
    with less core than it has, stiffer and stronger. It steps toward core, the soft side: no
    core is none, any is at least a sixteenth, all is all."""
    share = np.array([0.0, 1e-12, 0.01, 0.124, 0.126, 0.51, 0.99, 1.0])
    assert classify.step_of(share).tolist() == [0, 0, 1, 2, 3, 9, 16, 16]


def test_a_core_pulled_hardest_by_its_walls_reads_its_edge_in_the_layers_plane_too() -> None:
    """mqucifer/print-shop#363's review, the operator's ruling: a cell average that sat inside
    the walls' edge, as `FULLEST` read it, missed where the strain is highest, the unsafe side.
    A core whose strain across its layers rises linearly from the middle of its width to its
    walls reads its walls' edge, as it reads its layers' edge."""
    spacing, cell = 1.25, 4.07
    xs = np.arange(spacing / 2, 40, spacing)
    ys = np.arange(1.0 + spacing / 2, 19.0, spacing)
    zs = np.arange(0.6 + spacing / 2, 9.0, spacing)
    where = np.array([[x, y, z] for x in xs for y in ys for z in zs])
    strain = np.zeros((len(where), 3, 3))
    strain[:, 2, 2] = 1e-3 * np.abs(where[:, 1] - 10.0) / 9.0
    weight = np.full(len(where), spacing**3)

    def core_at(points: np.ndarray) -> np.ndarray:
        return ((points[:, 1] >= 1.0) & (points[:, 1] <= 19.0)
                & (points[:, 2] >= 0.6) & (points[:, 2] <= 9.0))  # fmt: skip

    found = classify.element_averaged(where, strain, weight, cell, up=2, core_at=core_at,
                                      step=0.2)  # fmt: skip
    across = found.strain[:, 2, 2].max()
    assert 0.95e-3 <= across <= 1.05e-3, across


def test_a_core_point_is_read_over_its_cell_in_its_layers_plane_at_its_own_height() -> None:
    """The Sponsor's decision on mqucifer/print-shop#363, the middle path: each core point's
    strain is the mean of the core's own points within its cell's square in the layers' plane,
    at its own height, a layer's step either way; no fit and no cap. Across the layers it's the
    point's own: a core bent across them reads its points' own strain at every height. In the
    plane it's the cell's: a single place's spike is spread over the cell's square there."""
    spacing, cell, step = 1.0, 4.0, 0.2
    where = grid_points((0, 0, 0), (20, 20, 8), spacing)
    weights = np.full(len(where), spacing**3)
    bent = np.zeros((len(where), 3, 3))
    bent[:, 0, 0] = 1e-3 * (where[:, 2] - 4.0) / 4.0
    read = classify.in_plane_averaged(where, bent, weights, cell, up=2, step=step)
    assert np.allclose(read[:, 0, 0], bent[:, 0, 0])
    spiked = np.zeros((len(where), 3, 3))
    spot = int(np.argmin(np.linalg.norm(where - [10.5, 10.5, 4.5], axis=1)))
    spiked[spot] = np.diag([1e-2, 0, 0])
    read = classify.in_plane_averaged(where, spiked, weights, cell, up=2, step=step)
    # Its cell's square holds 16 places at its height, the spike one of them.
    assert read[:, 0, 0].max() == pytest.approx(1e-2 / 16, rel=1e-9)


def test_a_parts_rings_are_held_to_the_b_rep_by_their_farthest_gap_and_its_area() -> None:
    """mqucifer/print-shop#363, the operator's ruling: a thin bowed plate's rings, 0.011 mm
    from OCCT's at their farthest, read 1.28% apart in area, the mesh's chord along a gently
    sloped face, which Orca prints too: held by their farthest gap, and each layer's areas by
    what that gap all round its outline would make, a thin core as a thick one. A shell's strip
    lost and rings 0.1 mm small all round are refused; a ring within the farthest gap but
    apart in area past its outline's bound is too."""
    thin = classify.RingsCheck(12, 0.011, 1.28, None, 0.0054, 0.2)
    assert thin.fails() is None
    lost = classify.RingsCheck(12, 1.151, 4.38, None, 0.34, 4.3)
    assert lost.fails() is not None and "on the mean" in str(lost.fails())
    assert classify.RingsCheck(12, 0.1, 0.4, None, 0.1, 2.5).fails() is not None
    assert classify.RingsCheck(12, 0.03, 0.4, None, 0.03, 1.2).fails() is not None


def test_layers_offset_as_geos_polygons_after_an_occt_crash_are_said() -> None:
    """mqucifer/print-shop#490: where OCCT's 2D offset crashed in the process, a part's layers
    whose offsets were GEOS's polygons are counted, and said with why, in a refusal as in a
    reply, a cell's refusal too; none, and nothing is said."""
    crash = "OCCT's 2D offset crashed in this process (it has crashed!), SIGSEGV unblocked after it"
    said = classify.polygons_said(7, 12, crash)
    assert said is not None and said.startswith("7 of its 12 layers") and crash in said
    assert "GEOS" in said and "larger core" in said
    assert classify.polygons_said(0, 12, crash) is None
    held = classify.RingsCheck(12, 0.011, 1.28, None, 0.0054, 0.2, by_polygon=7,
                               offset_crash=crash)
    assert held.fails() is None and held.polygons() == said
    lost = classify.RingsCheck(12, 1.151, 4.38, None, 0.34, 4.3, by_polygon=7, offset_crash=crash)
    assert str(lost.fails()).endswith(said)
    bad = classify.RingsCheck(12, 0.0, 0.0, None, cells={"latch": classify._Held().check(
        "latch", 5.0)}, by_polygon=3, offset_crash=crash)  # fmt: skip
    assert "at no layer" in str(bad.fails()) and "3 of its 12 layers" in str(bad.fails())


def test_layers_offset_as_geos_polygons_are_counted_of_every_layer_held_a_region_s_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """mqucifer/print-shop#490, the operator's review: a part with a region's cell is held at
    the part's 12 layers over its height and at 12 over the region's own span, so more layers
    are held than any one cell's 12. With OCCT's 2D offset crashed, each layer held is counted
    once, of all of them: never "24 of its 12 layers". OCCT stood in for, as no FreeCAD's here:
    each layer's core read offsets one face as GEOS's polygon."""
    import shapely

    def read_once(*_: object, **__: object) -> None:
        as_printed.OFFSETS.by_polygon += 1

    crash = "OCCT's 2D offset crashed in this process (planted), SIGSEGV unblocked after it"
    monkeypatch.setattr(as_printed, "OFFSETS", as_printed.Offsets(crashed=crash))
    monkeypatch.setattr(as_printed, "layer_core", read_once)
    print_ = {"line_width": 0.45, "layer_height": 0.2, "top": 5, "bottom": 3}
    part = classify.Cell("the part", Settings(walls=2, **print_), ())  # type: ignore[arg-type]
    latch = classify.Cell("latch", Settings(walls=4, **print_), ("latch",))  # type: ignore[arg-type]
    layered = object.__new__(classify.Layered)
    layered.cells, layered.regions = [part, latch], []
    layered.line, layered.height, layered.low, layered.up, layered.count = 0.45, 0.2, 0.0, 1.0, 60
    monkeypatch.setattr(layered, "_turned_to_z", lambda: (None, [], 1.0))
    monkeypatch.setattr(layered, "span", lambda cell: (40, 50))
    monkeypatch.setattr(layered, "sparse", lambda k, cell: [])
    monkeypatch.setattr(layered, "place", lambda k, cell, reach: (
        None if not cell.regions else shapely.box(0, 0, 5, 5)))
    rings = layered.against_brep(1.0)
    held = {int(k) for k in np.linspace(0, 59, 12)} | {int(k) for k in np.linspace(40, 50, 12)}
    assert rings.by_polygon == rings.read_layers == len(held) > rings.layers == 12
    said = rings.polygons()
    assert said is not None and said.startswith(f"{len(held)} of its {len(held)} layers")
    assert rings.offset_crash == crash


def test_fault_signals_left_blocked_by_freecad_s_guard_are_unblocked() -> None:
    """mqucifer/print-shop#490: FreeCAD's guard round `makeOffset2D` throws out of its SIGSEGV
    handler, leaving the signal blocked in the thread, so the next fault would end the process
    with no stack. `unblock_faults` unblocks each fault signal left so, and says which; in a
    thread of its own, so this process's mask is untouched."""
    import signal
    import threading

    from print_shop.bench import as_printed

    said: list[list[str]] = []
    left: list[set[int]] = []

    def blocked_then_unblocked() -> None:
        signal.pthread_sigmask(signal.SIG_BLOCK, [signal.SIGSEGV, signal.SIGBUS])
        said.append(as_printed.unblock_faults())
        left.append(set(signal.pthread_sigmask(signal.SIG_BLOCK, [])))
        said.append(as_printed.unblock_faults())

    thread = threading.Thread(target=blocked_then_unblocked)
    thread.start()
    thread.join()
    assert said == [["SIGSEGV", "SIGBUS"], []]
    assert not {signal.SIGSEGV, signal.SIGBUS} & left[0]


def test_a_region_s_rings_are_held_where_they_re_read_as_tight_as_the_whole_layer() -> None:
    """mqucifer/print-shop#441: a region's rings are held within its place, not over the whole
    layer, where nothing is read by them. A piece one side keeps and the other doesn't, far
    from the place, isn't held there; the same piece within it is refused, as over the whole
    layer. And within it each outline is its own, never the place's edge, where both are cut
    alike: rings 0.05 mm small all round the place's core are refused by their farthest gap and
    by their areas, past what 0.04 mm all round its own outline would make."""
    import shapely

    core = shapely.box(0, 0, 100, 20)
    sliver = shapely.box(80, 5, 80.5, 15)
    ours, theirs = core.difference(sliver), core
    place = shapely.box(10, -5, 30, 25)
    held = classify._Held()
    held.add(ours, theirs, place)
    assert held.check("latch", 5.0).fails() is None
    whole = classify._Held()
    whole.add(ours, theirs, None)
    assert whole.check(None, None).fails() is not None
    near = classify._Held()
    near.add(ours, theirs, shapely.box(70, -5, 90, 25))
    assert near.check("latch", 5.0).fails() is not None
    # A core inside the place all round, its rings small by 0.05 mm: its own outline only.
    inner = shapely.box(15, 5, 25, 15)
    small = classify._Held()
    small.add(inner.buffer(-0.05, join_style="mitre"), inner, place)
    found = small.check("latch", 5.0)
    assert found.farthest_mm == pytest.approx(0.05 * math.sqrt(2), rel=1e-6)
    assert found.area_of_bound == pytest.approx((100 - 9.9**2) / (40 * 0.04), rel=1e-6)
    said = classify.RingsCheck(12, 0.0, 0.0, None, cells={"the part": classify._Held().check(
        None, None), "latch": found}).fails()  # fmt: skip
    assert said is not None and "for latch's settings, within it and 5 mm round it" in said
    # A region's cell held at no layer is refused, never passed as agreeing (the cold review).
    none = classify._Held().check("latch", 5.0).fails()
    assert none is not None and "at no layer" in none
    assert classify._Held().check(None, None).fails() is None


def test_a_core_s_edge_the_place_s_edge_falls_between_is_held_by_its_gap_not_infinitely(
) -> None:
    """The real part on mqucifer/print-shop#443: a region's place whose edge falls between
    the two cores' edges, 0.002 mm apart, holds a hair of the mesh's core and none of OCCT's.
    Cut to the place, that read one side with core and the other none, infinitely apart, and
    refused the part. Each side's outline in the place is held to the other's whole outline,
    as over the whole layer: 0.002 mm, and held. A core one side lacks a millimetre deep, or a
    place one side fills and the other's empty, is still refused."""
    import shapely

    ours = shapely.box(0, 0, 10, 10)
    place = shapely.box(9.999, -5, 30, 15)
    hair = classify._Held()
    hair.add(ours, shapely.box(0, 0, 9.998, 10), place, 1.1)
    found = hair.check("latch", 5.0)
    assert found.farthest_mm == pytest.approx(0.002, abs=1e-6) and found.fails() is None
    assert found.area_of_bound < 1
    short = classify._Held()
    short.add(ours, shapely.box(0, 0, 9, 10), place, 1.1)
    assert short.check("latch", 5.0).fails() is not None
    # The place inside the mesh's core, which OCCT's doesn't reach: no outline in it either side.
    filled = classify._Held()
    filled.add(ours, shapely.box(0, 0, 2, 10), shapely.box(4, 4, 6, 6), 1.1)
    assert filled.check("latch", 5.0).fails() is not None
    # A layer one side reads no core at all where the other does: infinitely apart, saying so.
    none = classify._Held()
    none.add(ours, shapely.Polygon(), place, 2.3)
    said = none.check("latch", 5.0).fails()
    assert said is not None and "the farthest at 2.3 mm along its layers" in said
    assert "where OCCT reads no core there and the mesh does" in said


def test_an_outline_s_farthest_from_another_is_its_hausdorff_one_way() -> None:
    """mqucifer/print-shop#443: the farthest a walked outline is from another's segments, one
    way, both ways their Hausdorff distance, read where a segment's middle is farthest too."""
    import shapely

    square = shapely.box(0, 0, 10, 10).boundary
    bump = shapely.Polygon([(0, 0), (10, 0), (10, 10), (5, 10.3), (0, 10)]).boundary
    assert classify._farthest(bump, square) == pytest.approx(0.3, abs=1e-6)
    assert classify._farthest(square, bump) == pytest.approx(0.3 * 5 / math.hypot(5, 0.3),
                                                             abs=0.006)  # fmt: skip
    assert classify._farthest(shapely.LineString(), square) == 0.0
    assert math.isinf(classify._farthest(square, shapely.LineString()))


def test_an_element_reaches_its_corners_farthest_apart_across_its_layers() -> None:
    """mqucifer/print-shop#441: how far past its section's middle an element read by its cell
    may reach, by its corners across its layers, along z here: 3 and 4 apart, 5."""
    corners = np.array([[[0.0, 0, 0], [3, 0, 0], [0, 4, 0], [0, 0, 9]]])
    assert classify.reach_of(corners, 2) == pytest.approx(5.0)
    assert classify.reach_of(corners, 0) == pytest.approx(math.hypot(4, 9))
    assert classify.reach_of(np.zeros((0, 4, 3)), 2) == 0.0
