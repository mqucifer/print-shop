"""A printed part's sharp inside corners (`bench/corners.py`, mqucifer/print-shop#407), read from
made-up normals and solids: no image. The B-rep's own edges are read in `test_load_printed_cae.py`.
"""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from print_shop.bench import as_printed, corners, limits, load, wedges
from print_shop.bench.report import Report


def _box_minus_quadrant(point: np.ndarray) -> bool:
    """An L in section: all of z < 0 or x < 0, as a slot's inside corner along y at the
    origin, its wall the plane x = 0 and its floor z = 0."""
    return bool(point[0] < 0 or point[2] < 0)


def _quadrant(point: np.ndarray) -> bool:
    """A box's edge along y at the origin: x > 0 and z > 0."""
    return bool(point[0] > 0 and point[2] > 0)


def test_an_inside_corner_is_concave_and_a_box_s_edge_is_not() -> None:
    """At a slot's square inside corner, the material wraps three quarters round the edge, so a
    point just off it square to the faces' bisector is in the part both ways; at a box's edge
    it's out of it both ways. Either way round the faces' normals."""
    edge = np.zeros(3)
    wall, floor = np.array([1.0, 0, 0]), np.array([0, 0, 1.0])  # out of the material
    assert corners.concave(edge, wall, floor, _box_minus_quadrant)
    assert corners.concave(edge, -wall, -floor, _box_minus_quadrant), "both normals in"
    assert corners.concave(edge, floor, wall, _box_minus_quadrant)
    assert not corners.concave(edge, -wall, -floor, _quadrant)
    assert not corners.concave(edge, wall, floor, _quadrant)


@pytest.mark.parametrize("material_deg", [200.0, 225.0, 270.0, 300.0, 350.0])
def test_an_inside_corner_of_any_angle_is_concave(material_deg: float) -> None:
    """A wedge of space `360 - material_deg` wide outside the part, round the edge, its faces at
    ±half that from +x: every inside corner wider than a straight face is concave, and the
    faces' normals turn by `material_deg - 180` across it."""
    half = math.radians((360.0 - material_deg) / 2)

    def inside(point: np.ndarray) -> bool:
        return abs(math.atan2(point[2], point[0])) > half

    out_a = np.array([math.sin(half), 0, -math.cos(half)])
    out_b = np.array([math.sin(half), 0, math.cos(half)])
    assert corners.concave(np.zeros(3), out_a, out_b, inside)
    assert corners.turn_deg(out_a, out_b) == pytest.approx(material_deg - 180.0)


def test_faces_meeting_tangent_turn_by_nothing_so_a_fillet_s_edge_is_never_sharp() -> None:
    up = np.array([0, 0, 1.0])
    assert corners.turn_deg(up, up) == pytest.approx(0.0, abs=1e-6)
    assert corners.turn_deg(up, np.array([1.0, 0, 0])) == pytest.approx(90.0)
    assert corners.turn_deg(up, up) < corners.SHARP_DEG
    assert not corners.concave(np.zeros(3), up, up, _box_minus_quadrant)


def test_a_place_s_distance_is_to_the_nearest_stretch_of_corner() -> None:
    """Each place's distance to the nearest corner's polyline, and which; none, infinite."""
    found = [corners.Corner(np.array([[58.0, 0, 8], [58.0, 20, 8]]), 90.0),
             corners.Corner(np.array([[62.0, 0, 8], [62.0, 20, 8]]), 90.0)]
    places = np.array([[58.0, 10, 8], [59.0, 5, 9], [61.5, 30, 8], [60.0, 10, 20]])
    off, which = corners.nearest(places, found)
    assert off[:3] == pytest.approx([0.0, math.sqrt(2), math.hypot(0.5, 10)])
    assert off[3] == pytest.approx(math.hypot(2, 12))
    assert which.tolist()[:3] == [0, 0, 1]
    none, nobody = corners.nearest(places, [])
    assert np.isinf(none).all() and (nobody == -1).all()


def test_a_fillet_in_an_inside_corner_is_concave_and_a_rounded_outside_edge_is_not() -> None:
    """A cylindrical face round an axis along y at (1, 0, 1), radius 1: in the slot's inside
    corner, the part outside the cylinder and the space on its axis's side; at a box's rounded
    edge, the part on the axis's side."""
    axis_at, axis = np.array([1.0, 0, 1]), np.array([0, 1.0, 0])
    on_face = axis_at + np.array([-math.sqrt(0.5), 0, -math.sqrt(0.5)])

    def filleted(point: np.ndarray) -> bool:
        # The L of `_box_minus_quadrant`, its corner filled out to the round.
        return _box_minus_quadrant(point) or (
            point[0] < 1 and point[2] < 1 and np.hypot(point[0] - 1, point[2] - 1) > 1)

    def rounded_box(point: np.ndarray) -> bool:
        return bool(np.hypot(point[0] - 1, point[2] - 1) < 1 or (
            point[0] > 1 and point[2] > 0) or (point[2] > 1 and point[0] > 0))

    assert corners.rounded_inside(on_face, axis_at, axis, filleted)
    assert not corners.rounded_inside(on_face, axis_at, axis, rounded_box)


def test_the_corner_factor_is_the_test_bed_s_lower_bound() -> None:
    """The Sponsor's decision on mqucifer/print-shop#407: 3, the lower bound the beam test bed
    gave, held in one place."""
    assert limits.CORNER_FACTOR == corners.CORNER_FACTOR == 3.0
    # And a fillet under 3 mm is read by it too (the Sponsor on mqucifer/print-shop#449).
    assert limits.CORNER_RADIUS_MM == corners.CORNER_RADIUS_MM == 3.0


# --------------------------------------------------------------------------
# `load` judging a printed part's corner by the rule
# --------------------------------------------------------------------------


EDGE = [corners.Corner(np.array([[58.0, 0, 8], [58.0, 20, 8]]), 90.0)]


def _skin(across: float, corner: float | None = None,
          corner_stretch: float = 0.5) -> dict[str, Any]:
    """A printed part's skin read away from its corner at `across` across its layers, against
    PETG's 1% and 5.1%; and at its sharp inside corner, `corner` (`load._corner_read`)."""
    read: dict[str, Any] = {
        "material": "petg", "layers": [0.0, 0, 1], "printed": True,
        "across_layers_pct": across, "across_at": [30.0, 10, 20], "across_limit_pct": 1.0,
        "stretch_pct": 0.4, "stretch_is": "pull", "stretch_at": [30.0, 10, 20],
        "stretch_from_layers_deg": 0.0, "stretch_limit_pct": 5.1, "nodes": 10}
    if corner is not None:
        at_corner = {**read, "across_layers_pct": corner, "across_at": [58.0, 0.3, 8.1],
                     "stretch_pct": corner_stretch, "stretch_at": [58.1, 10, 8]}
        read["corner"] = load._corner_read(at_corner, EDGE)
    return read


def _judged(fine: dict[str, Any], coarse: dict[str, Any]
            ) -> tuple[Report, list[str], list[str], list[str]]:
    report = Report("load", [])
    fails: list[str] = []
    apart: list[str] = []
    cornered: list[str] = []
    load._parts(report, {"parts": {"bar": fine}}, {"parts": {"bar": coarse}}, fails, apart,
                0.0, cornered)
    return report, fails, apart, cornered


def test_a_corner_s_reading_is_judged_against_its_limits_times_the_factor() -> None:
    """mqucifer/print-shop#407: what's read within reach of a sharp concave edge keeps its
    figures and places, its limits times `CORNER_FACTOR` and its own beside them, with the
    factor, the reach, the radius advised and how far the faces turn there."""
    corner = _skin(0.5, 1.8)["corner"]
    assert corner["across_layers_pct"] == 1.8 and corner["across_at"] == [58.0, 0.3, 8.1]
    assert corner["across_limit_pct"] == pytest.approx(3.0)
    assert corner["stretch_limit_pct"] == pytest.approx(15.3)
    assert (corner["own_across_limit_pct"], corner["own_stretch_limit_pct"]) == (1.0, 5.1)
    assert corner["factor"] == limits.CORNER_FACTOR == 3.0
    assert corner["reach_mm"] == corners.CORNER_REACH_MM
    assert corner["round_mm"] == corners.ROUND_MM == 1.0 and corner["radius_mm"] == 0.0
    assert corner["under_mm"] == limits.CORNER_RADIUS_MM == 3.0
    assert corner["turn_deg"] == 90.0


def test_a_corner_between_its_limit_and_three_times_it_reads_ok_by_the_corner_rule() -> None:
    """Over its own limit at a sharp inside corner, under 3 times it on both meshes: no
    failure, no disagreement, the part named as resting on the rule, and the reply says so at
    the corner, with the factor, why, and to round it."""
    report, fails, apart, cornered = _judged(_skin(0.6, 2.0), _skin(0.65, 1.6))
    assert not fails and not apart and cornered == ["bar"]
    said = " ".join(report.facts)
    assert "at a sharp inside corner, its faces turning 90° there" in said
    assert "read by the corner rule" in said and "the rule's 3" in said
    assert "so within it by the corner rule" in said
    assert "round it, a radius of 1 mm at least" in said
    # Under its own limit at the corner too: read by the rule, but nothing rests on it.
    report, fails, apart, cornered = _judged(_skin(0.6, 0.9), _skin(0.65, 0.8))
    assert not fails and not apart and cornered == []
    assert "read by the corner rule" in " ".join(report.facts)


def test_a_corner_over_three_times_its_limit_on_either_mesh_fails() -> None:
    """Either mesh over its limit times the factor at the corner: FAIL, saying where, the
    rule's limit and to round it; never DISAGREE for the other mesh reading under it."""
    for fine, coarse in ((3.2, 2.5), (2.5, 3.2), (3.5, 3.4)):
        _, fails, apart, cornered = _judged(_skin(0.6, fine), _skin(0.6, coarse))
        assert not apart, (fine, coarse)
        assert len(fails) == 1 and "at a sharp inside corner" in fails[0], fails
        assert "over 3 times its 1% limit there, 3%" in fails[0] and "round it" in fails[0]
        assert cornered == []
    # Its stretch is judged so too.
    _, fails, apart, _ = _judged(_skin(0.6, 0.5, corner_stretch=16.0),
                                 _skin(0.6, 0.5, corner_stretch=10.0))
    assert len(fails) == 1 and "stretched by 16.00% at a sharp inside corner" in fails[0]


def test_a_corner_straddling_its_own_limit_is_judged_by_the_rule_never_disagreeing() -> None:
    """Two meshes either side of its own limit only at a sharp concave corner: judged by the
    corner rule, both under 3 times it, so OK by the rule, never DISAGREE."""
    _, fails, apart, cornered = _judged(_skin(0.6, 1.3), _skin(0.6, 0.9))
    assert not fails and not apart and cornered == ["bar"]


def test_a_disagreement_away_from_any_corner_is_unchanged() -> None:
    """Never loosen a limit away from a sharp concave corner: two meshes either side of its
    own limit there are DISAGREE as before, whatever the corner reads; and over it on both,
    FAIL against its own limit, not three times it."""
    for corner in (None, 1.5):
        _, fails, apart, _ = _judged(_skin(1.1, corner), _skin(0.9, corner))
        assert len(apart) == 1 and "either side of its 1% limit" in apart[0], apart
        assert not fails
        _, fails, apart, _ = _judged(_skin(1.2, corner), _skin(1.1, corner))
        assert not apart and len(fails) == 1 and "over its material's 1% across" in fails[0]


def test_a_core_at_a_corner_is_judged_by_the_rule_against_its_own_limits() -> None:
    """A printed core's figures at a sharp inside corner, against its infill's limits times
    the factor, each mesh's own."""
    def core(stretch: float, at_corner: float) -> dict[str, Any]:
        read = {"cell": "the part", "said": "grid at 60%", "cell_mm": 1.357,
                "across_layers_pct": 0.2,
                "across_at": [30.0, 10, 10], "across_limit_pct": 0.481, "stretch_pct": stretch,
                "stretch_is": "pull", "stretch_at": [30.0, 10, 10],
                "stretch_from_layers_deg": 0.0, "stretch_from_lines_deg": 0.0,
                "stretch_limit_pct": 1.51}
        read["corner"] = load._corner_read({**read, "stretch_pct": at_corner,
                                            "stretch_at": [58.4, 1, 7.9]}, EDGE)
        return read

    fine, coarse = _skin(0.5), _skin(0.5)
    fine["cores"], coarse["cores"] = [core(1.3, 2.65)], [core(1.25, 1.92)]
    _, fails, apart, cornered = _judged(fine, coarse)
    assert not fails and not apart and cornered == ["bar"]
    fine["cores"] = [core(1.3, 4.6)]
    _, fails, _, _ = _judged(fine, coarse)
    assert len(fails) == 1 and "core in the part is stretched by 4.60% at a sharp" in fails[0]
    assert "over 3 times its 1.51% limit there, 4.53%" in fails[0]


def test_a_corner_s_skin_fails_beyond_doubt_only_past_its_rule_s_limit() -> None:
    """`load._fails_beyond_doubt` takes a skin's corner against its limits times the factor:
    twice its own limit at the corner, on both meshes, isn't beyond doubt, so it's still
    refined; past 1.5 times the rule's limit on both, it is."""
    def read(corner: float) -> dict[str, Any]:
        return {"parts": {"bar": _skin(0.5, corner)}}

    assert not load._fails_beyond_doubt(read(2.0), read(2.0))
    assert load._fails_beyond_doubt(read(4.6), read(4.6))


def test_a_skin_s_corner_is_in_doubt_near_the_rule_s_limit_not_its_own() -> None:
    """`load.refined` meshes a printed skin again finer where it's in doubt: at a sharp inside
    corner, within `REFINE_DOUBT` of its limit times the factor, at the corner's place; twice its
    own limit there is no doubt, under a third of the rule's."""
    def read(corner: float) -> dict[str, Any]:
        skin = _skin(0.5, corner)
        skin["cores"] = [{"cell": "the part", "cell_mm": 1.357, "across_layers_pct": 0.1,
                          "across_limit_pct": 0.481, "stretch_pct": 0.2,
                          "stretch_limit_pct": 1.51}]
        return {"parts": {"bar": skin}}

    places = load.refined(read(2.8), read(2.8), 10.0)
    assert [p[0] for p in places] == [[58.0, 0.3, 8.1]], places
    assert places[0][3]["limit_pct"] == pytest.approx(3.0)
    assert load.refined(read(2.0), read(2.0), 10.0) == []


def test_a_part_failing_anyway_doesn_t_rest_on_the_corner_rule() -> None:
    """A part with one corner figure within the rule and another past it, or a figure away from
    its corner over its own limit, fails: its verdict doesn't rest on the rule, so it isn't
    named for it."""
    _, fails, _, cornered = _judged(_skin(0.6, 3.5, corner_stretch=6.0),
                                    _skin(0.6, 3.4, corner_stretch=5.5))
    assert len(fails) == 1 and cornered == []
    _, fails, _, cornered = _judged(_skin(1.2, 2.0), _skin(1.1, 1.8))
    assert len(fails) == 1 and cornered == []


def test_a_corner_rounded_small_is_said_so_and_read_by_the_rule() -> None:
    """The Sponsor on mqucifer/print-shop#449: an inside corner rounded under 3 mm is judged as
    a sharp one, at the factor; the reply says which, with its radius."""
    fillet = [corners.Corner(np.array([[58.3, 0, 8.3], [58.3, 20, 8.3]]), 90.0, 1.0)]
    read = {**_skin(0.5), "across_layers_pct": 2.5, "across_at": [58.3, 5, 8.3]}
    fine, coarse = _skin(0.5), _skin(0.5)
    fine["corner"] = load._corner_read(read, fillet)
    coarse["corner"] = load._corner_read({**read, "across_layers_pct": 2.4}, fillet)
    assert fine["corner"]["radius_mm"] == 1.0 and fine["corner"]["across_limit_pct"] == 3.0
    report, fails, apart, cornered = _judged(fine, coarse)
    assert not fails and not apart and cornered == ["bar"]
    said = " ".join(report.facts)
    assert "at an inside corner rounded 1 mm, under 3 mm" in said
    assert "a radius of 3 mm or more is judged against its own limit" in said


def test_a_round_split_in_pieces_covers_its_whole_turn_and_a_long_fillet_once() -> None:
    """mqucifer/print-shop#449's cold review: a hole split in three faces of 120°, or a slot's
    end in two quarters, covers 360° and 180° together, never a fillet; a fillet split along its
    length covers its 90° once."""
    assert corners.covered_deg([(0, 120), (120, 120), (240, 120)]) == pytest.approx(360)
    assert corners.covered_deg([(90, 90), (180, 90)]) == pytest.approx(180)
    assert corners.covered_deg([(0, 90), (0, 90)]) == pytest.approx(90)
    assert corners.covered_deg([(300, 120)]) == pytest.approx(120), "across 0°"
    assert corners.covered_deg([(350, 20), (5, 10)]) == pytest.approx(25)
    for split in ([(0, 120), (120, 120), (240, 120)], [(90, 90), (180, 90)]):
        assert corners.covered_deg(split) >= corners.FILLET_MOST_DEG


def test_a_corner_reaches_a_quarter_of_its_narrower_face_and_2_mm_at_most() -> None:
    """mqucifer/print-shop#449's cold review: a 4 mm slot's floor corner reaches 1 mm, so the
    floor's middle, 2 mm off, keeps its own limit; a 2 mm bearing ring's 0.5 mm; wide faces
    2 mm; a face with no width, nothing."""
    assert corners.reach_of([4.0, 12.0]) == pytest.approx(1.0)
    assert corners.reach_of([2.0, 5.0]) == pytest.approx(0.5)
    assert corners.reach_of([20.0, 8.0]) == pytest.approx(corners.CORNER_REACH_MM)
    assert corners.reach_of([0.0, 8.0]) == 0.0 and corners.reach_of([]) == 0.0
    floor = corners.Corner(np.array([[58.0, 0, 8], [58.0, 20, 8]]), 90.0, 0.0,
                           corners.reach_of([4.0, 12.0]))
    middle, near = np.array([[60.0, 10, 8]]), np.array([[58.9, 10, 8]])
    assert not corners.within(middle, [floor])[0] and corners.within(near, [floor])[0]


def test_a_face_s_width_across_its_edge_is_where_it_ends() -> None:
    """How far a face runs from its edge, square to it, to `WIDTH_MOST_MM` at the most: a 4 mm
    floor 4, and a ring 2 mm wide 2, whichever way across."""
    def floor(point: np.ndarray) -> bool:
        return bool(58.0 <= point[0] <= 62.0 and abs(point[2] - 8.0) < 1e-9)

    start = np.array([58.0, 10, 8])
    assert corners.width_along(start, np.array([1.0, 0, 0]), floor) == pytest.approx(4.0)
    assert corners.width_along(start, np.array([-1.0, 0, 0]), floor) == 0.0

    def ring(point: np.ndarray) -> bool:
        return bool(3.0 <= np.hypot(point[0], point[1]) <= 5.0 and abs(point[2]) < 1e-9)

    edge = np.array([5.0, 0, 0])
    assert corners.width_along(edge, np.array([-1.0, 0, 0]), ring) == pytest.approx(2.0)
    wide = corners.width_along(np.zeros(3), np.array([1.0, 0, 0]), lambda p: True)
    assert wide == pytest.approx(corners.WIDTH_MOST_MM)


def test_a_corner_in_a_through_bolt_s_region_is_the_joint_s() -> None:
    """mqucifer/print-shop#449's cold review: within the cut `load_through` reads round a
    bolt's end, a counterbore's floor or a nut's pocket, the corner is left to the joint's own
    check: within its radius of the axis, from its radius past the seat to its radius past the
    hole's far end."""
    region = corners.JointRegion(np.array([0.0, 0, 10]), np.array([0.0, 0, 1]), 9.0, 10.0)
    assert region.holds(np.array([4.0, 0, 10])), "the counterbore's floor edge"
    assert region.holds(np.array([0.0, 8.9, 0.5])), "by the hole's far end"
    assert not region.holds(np.array([9.5, 0, 10])), "past its radius"
    assert not region.holds(np.array([0.0, 0, 19.5])), "past the seat"
    assert not region.holds(np.array([0.0, 0, -9.5])), "past the far end"



# --------------------------------------------------------------------------
# A core under its skin at a corner (mqucifer/print-shop#468)
# --------------------------------------------------------------------------

#: 2 walls of 0.45 mm lines at 0.2 mm layers, and 5 top layers, as `make_fixtures.PRINT` has it.
WALLS = as_printed.wall_thickness(2, 0.45, 0.2)
TOP = 5 * 0.2
X, Z = np.array([1.0, 0, 0]), np.array([0.0, 0, 1])


def _edge(x: float, z: float, reach: float) -> corners.Corner:
    """An inside corner along y, 20 mm long, at x and z."""
    return corners.Corner(np.array([[x, y, z] for y in np.arange(0.0, 20.5, 0.5)]), 90.0, 0.0,
                          reach)


def _wedges(x: float, z: float, out_a: np.ndarray, deep_a: float, out_b: np.ndarray,
            deep_b: float, end: bool = True) -> tuple[np.ndarray, np.ndarray]:
    """The skin's wedges by a square inside corner along y at x and z, as the read lays them
    (`wedges.layer`): a strip on each face meeting there, face a's normal out of the part
    `out_a` and its skin `deep_a` deep, b's likewise, each running away from the edge along the
    other's normal; their inner nodes under the edge mitred, each face's skin on its own plane
    (`wedges.inner_nodes`), and those off it straight in. Each wedge's 15 nodes, its outer
    three then its inner three, and its triangle's normal. With `end`, a deeper triangle on the
    side the corner runs out at, y 0, its normal along the corner."""
    places, normals = [], []
    for y in np.arange(0.0, 20.0, 1.0):
        edge = [np.array([x, y, z]), np.array([x, y + 1, z])]
        mitred = [e - deep_a * out_a - deep_b * out_b for e in edge]
        for out, deep, away in ((out_a, deep_a, out_b), (out_b, deep_b, out_a)):
            off = (edge[0] + edge[1]) / 2 + away
            nodes = np.zeros((15, 3))
            nodes[:6] = [*edge, off, *mitred, off - deep * out]
            places.append(nodes)
            normals.append(out)
    if end:
        nodes = np.zeros((15, 3))
        corner = np.array([x, 0.0, z])
        nodes[:6] = [corner, corner - out_a, corner - out_b,
                     *(p + np.array([0, 3.0, 0]) for p in (corner, corner - out_a,
                                                          corner - out_b))]
        places.append(nodes)
        normals.append(np.array([0, -1.0, 0]))
    return np.array(places), np.array(normals)


def _laid(corner: corners.Corner, places: np.ndarray, normals: np.ndarray) -> corners.Corner:
    ((corner.inner, corner.skin_mm),) = corners.inner_lines([corner], places, normals)
    return corner


#: The planted stepped bar (`cae_cases/make_fixtures.py`, `edged`): 120 x 20 x 10, its top
#: stepped down to 6 mm from x 60, its one inside corner along y at x 60 and z 6, its riser
#: (out +x) its walls deep and its tread (out +z) its top shells. The riser is 4 mm tall, so
#: the corner reaches 1 mm.
STEP_AT, STEP_TALL = 60.0, 6.0


def _stepped_bar(points: np.ndarray) -> np.ndarray:
    """Which of `points` are in the stepped bar."""
    x, y, z = np.asarray(points, dtype=float).reshape(-1, 3).T
    box = (x >= 0) & (x <= 120) & (y >= 0) & (y <= 20) & (z >= 0) & (z <= 10)
    return np.asarray(box & ~((x > STEP_AT) & (z > STEP_TALL)))


def _slotted_bar(points: np.ndarray) -> np.ndarray:
    """Which of `points` are in the slotted bar: 120 x 20 x 20, its slot 4 mm wide from x 58
    down to its floor at z 8."""
    x, y, z = np.asarray(points, dtype=float).reshape(-1, 3).T
    box = (x >= 0) & (x <= 120) & (y >= 0) & (y <= 20) & (z >= 0) & (z <= 20)
    return np.asarray(box & ~((x > 58) & (x < 62) & (z > 8)))


def _step(walls: float = WALLS, top: float = TOP) -> corners.Corner:
    edge = _edge(STEP_AT, STEP_TALL, corners.reach_of([10.0 - STEP_TALL, 120 - STEP_AT]))
    return _laid(edge, *_wedges(STEP_AT, STEP_TALL, X, walls, Z, top))


#: A core's point just under the skin at the step's inside corner, past its mitred inner node
#: by 0.05 mm each way; and the core under the tread's skin 5 mm along the bar from it.
UNDER = np.array([STEP_AT - WALLS - 0.05, 10.0, STEP_TALL - TOP - 0.05])
AWAY = np.array([STEP_AT + 5.0, 10.0, STEP_TALL - TOP - 0.05])


def test_a_corner_s_inner_line_is_where_its_wedges_take_the_edge_in() -> None:
    """mqucifer/print-shop#468: the stepped bar's skin's inner corner line is its wedges' inner
    nodes under the edge, mitred, its riser's walls in along x and its tread's shells down
    along z, in order along it; how deep the skin lies there, the mitre's. The deeper
    triangle on the side the step runs out at isn't a face meeting there, so it changes
    nothing. No wedge there, none."""
    step = _step()
    assert step.inner is not None and len(step.inner) == 21
    assert np.allclose(step.inner[:, [0, 2]], [STEP_AT - WALLS, STEP_TALL - TOP])
    assert np.allclose(step.inner[:, 1], np.arange(0.0, 21.0))
    assert step.skin_mm == pytest.approx(math.hypot(WALLS, TOP))
    assert corners.inner_lines([_edge(STEP_AT, STEP_TALL, 1.0)], np.zeros((0, 15, 3)),
                               np.zeros((0, 3))) == [(None, 0.0)]
    places, normals = _wedges(80.0, STEP_TALL, X, WALLS, Z, TOP)
    assert corners.inner_lines([_edge(STEP_AT, STEP_TALL, 1.0)], places, normals) == [
        (None, 0.0)], "wedges 20 mm off"


def test_a_thinned_wedge_s_inner_node_is_taken_where_the_read_put_it() -> None:
    """The read halves a wedge's inner offsets where it would turn over (`wedges.layer`): the
    inner corner line is where its inner nodes are, nearer the edge, not its nominal depth."""
    places, normals = _wedges(STEP_AT, STEP_TALL, X, WALLS, Z, TOP, end=False)
    places[:, 3:6] = places[:, :3] + 0.5 * (places[:, 3:6] - places[:, :3])
    edge = _laid(_edge(STEP_AT, STEP_TALL, 1.0), places, normals)
    assert edge.inner is not None
    assert np.allclose(edge.inner[:, [0, 2]], [STEP_AT - WALLS / 2, STEP_TALL - TOP / 2])
    assert edge.skin_mm == pytest.approx(math.hypot(WALLS, TOP) / 2)


def test_a_core_just_under_the_skin_at_a_step_s_corner_is_the_corner_s() -> None:
    """mqucifer/print-shop#468: the core under the stepped bar's skin at its inside corner lies
    past the skin's depth, so past the 1 mm the corner reaches a skin's figure from its edge;
    it's the corner's within that 1 mm of the skin's inner corner line. The core under the
    tread 5 mm along the bar isn't, and a skin's figure as far from the edge as the core's
    isn't either."""
    step = _step()
    assert step.reach_mm == pytest.approx(1.0)
    assert corners.polyline_distance(UNDER[None], step.line)[0] > step.reach_mm
    for inside in (None, _stepped_bar):
        assert corners.within(UNDER[None], [step], True, inside).tolist() == [True]
        assert corners.within(AWAY[None], [step], True, inside).tolist() == [False]
    assert corners.within(UNDER[None], [step]).tolist() == [False], "a skin's reach as before"
    # A core its layers put by the edge itself, within the reach of it and past the reach of
    # the inner corner line, is still the corner's, as it was (mqucifer/print-shop#449).
    by_edge = np.array([[STEP_AT + 0.5, 10, STEP_TALL - 0.8]])
    assert step.inner is not None
    assert corners.polyline_distance(by_edge, step.inner)[0] > step.reach_mm
    assert corners.within(by_edge, [step], True, _stepped_bar).tolist() == [True]
    # A corner with no reach reaches nothing, a core under its skin or not; and with no
    # wedge laid there, a core is reached from the edge, as a skin is.
    bare = _edge(STEP_AT, STEP_TALL, 1.0)
    assert corners.within(UNDER[None], [bare], under_skin=True).tolist() == [False]
    step.reach_mm = 0.0
    assert corners.within(UNDER[None], [step], under_skin=True).tolist() == [False]


@pytest.mark.parametrize("walls", [2, 3, 4])
def test_a_slot_s_floor_s_middle_core_keeps_its_own_limit_however_thick_its_walls(
    walls: int,
) -> None:
    """The cold review of mqucifer/print-shop#471: the planted slotted bar's floor's middle,
    2 mm from each of the 4 mm slot's corners, is its net section's bending fibre, not a
    corner; its core under the floor's skin there is out of reach at 2, 3 or 4 walls, as each
    corner reaches 1 mm of its skin's inner corner line, whatever the walls lend. The core just
    under the skin at a corner is in it."""
    thick = as_printed.wall_thickness(walls, 0.45, 0.2)
    floor = 8.0
    found = []
    for at, out in ((58.0, X), (62.0, -X)):
        edge = _edge(at, floor, corners.reach_of([4.0, 12.0]))
        found.append(_laid(edge, *_wedges(at, floor, out, thick, Z, TOP)))
    middle = np.array([[60.0, 10, floor - TOP - 0.05]])
    assert corners.within(middle, found, True, _slotted_bar).tolist() == [False]
    by = np.array([[58.0 - thick - 0.05, 10, floor - TOP - 0.05]])
    assert corners.within(by, found, True, _slotted_bar).tolist() == [True]


def test_a_thin_tread_s_core_a_few_mm_along_keeps_its_own_limit() -> None:
    """The cold review of mqucifer/print-shop#471: a step with 1.8 mm walls on its riser and
    0.6 mm shells on its tread reaches the core under the tread no further along it than the
    corner reaches from the skin's inner corner, so 3 mm along it the core keeps its own
    limit."""
    step = _step(walls=1.8, top=0.6)
    along = np.array([[STEP_AT + 3.0, 10, STEP_TALL - 0.6 - 0.05]])
    assert corners.within(along, [step], True, _stepped_bar).tolist() == [False]


@pytest.mark.parametrize("arms", [20.0, 5.0])
def test_a_thin_bracket_s_core_at_its_outer_corner_keeps_its_own_limit(arms: float) -> None:
    """The operator's ruling on mqucifer/print-shop#471: a 3 mm thick L-bracket, its skin 1 mm
    deep each way. Its core's outer corner lies 2.83 mm from the edge and √2 mm from the skin's
    inner corner line, within the 2 mm its inside corner reaches with arms 20 mm long; but the
    bracket's section through it, its corner block across, is 2.83 mm, and a core's reach is a
    quarter of that at most, so with neither arm length is it the corner's. A skin's figure at
    the outer corner, 4.24 mm from the edge, is out of reach as before."""
    def bracket(points: np.ndarray) -> np.ndarray:
        x, y, z = np.asarray(points, dtype=float).reshape(-1, 3).T
        span = (y >= 0) & (y <= 20) & (x >= -3) & (z >= -3)
        return np.asarray(span & (((x <= 0) & (z <= arms - 3)) | ((z <= 0) & (x <= arms - 3))))

    edge = _laid(_edge(0.0, 0.0, corners.reach_of([arms - 3.0, arms - 3.0])),
                 *_wedges(0.0, 0.0, X, 1.0, Z, 1.0))
    outer = np.array([[-2.0, 10, -2.0]])
    assert corners.polyline_distance(outer, edge.line)[0] == pytest.approx(2 * math.sqrt(2))
    assert edge.inner is not None
    assert corners.polyline_distance(outer, edge.inner)[0] == pytest.approx(math.sqrt(2))
    across = corners.sections(outer, np.array([[0.0, 1, 0]]), bracket, 8.0)[0]
    assert across == pytest.approx(2 * math.sqrt(2), abs=0.2)
    assert corners.within(outer, [edge], True, bracket).tolist() == [False]
    assert corners.within(np.array([[-3.0, 10, -3.0]]), [edge]).tolist() == [False]
    # Its core just under the skin at its inside corner, a quarter of its section from it,
    # is: the 20 mm arms' corner reaches 0.7 mm of the inner corner there.
    if arms == 20.0:
        by = np.array([[-1.3, 10, -1.3]])
        assert corners.within(by, [edge], True, bracket).tolist() == [True]


def test_the_stepped_bar_s_core_by_its_edge_is_still_the_corner_s() -> None:
    """The operator's ruling on mqucifer/print-shop#471: the stepped bar's section is thick, so
    the cap changes nothing at its corner: its core the read put 0.46 mm from the edge, under
    the tread's shells where they meet the riser's walls, is the corner's, its section through
    it 4 times the reach and more."""
    step = _step()
    place = np.array([[59.554, 10, 5.889]])
    assert corners.polyline_distance(place, step.line)[0] == pytest.approx(0.46, abs=0.01)
    across = corners.sections(place, np.array([[0.0, 1, 0]]), _stepped_bar, 4.0)[0]
    assert across >= 4 * step.reach_mm
    assert corners.within(place, [step], True, _stepped_bar).tolist() == [True]


def _stepped_model(monkeypatch: pytest.MonkeyPatch, laid: bool = True) -> Any:
    """`load._Model`'s corner reading on the planted stepped bar, with its skin's wedges as the
    read lays them (`wedges.Layer`), its B-rep's one corner planted in place of FreeCAD's."""
    places, normals = _wedges(STEP_AT, STEP_TALL, X, WALLS, Z, TOP)
    count = len(places)
    layer = wedges.Layer(np.zeros((count, 15), dtype=int), np.zeros((0, 3)), places,
                         np.zeros(count, dtype=int), np.full(count, TOP),
                         places[:, :3].mean(axis=1), normals, np.zeros(count))
    model: Any = object.__new__(load._Model)
    model.assembly = SimpleNamespace(parts=[SimpleNamespace(
        name="bar", matrix=lambda: np.eye(3), at=[0.0, 0, 0])])
    model.solids = [None]
    model.cores = {"bar": SimpleNamespace(holds=_stepped_bar)}
    model.skin_layers = {"bar": layer} if laid else {}
    monkeypatch.setattr(load, "inside_corners", lambda solid: [
        _edge(STEP_AT, STEP_TALL, corners.reach_of([10.0 - STEP_TALL, 120 - STEP_AT]))])
    return model


def test_the_read_judges_a_core_under_its_skin_at_a_corner_by_the_rule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """mqucifer/print-shop#468: the read takes each corner's inner line from the part's own
    wedges, records how deep the skin lies there, and reaches a core's figure under the
    stepped bar's skin at its corner, not the core's 5 mm along the tread nor a skin's beyond
    the reach. With no wedge laid, a core's figure is reached from the edge, as a skin's is."""
    model = _stepped_model(monkeypatch)
    part = model.assembly.parts[0]
    found = model.corners_of(part)
    assert [c.skin_mm for c in found] == [pytest.approx(math.hypot(WALLS, TOP))]
    assert found[0].plain()["skin_mm"] == pytest.approx(math.hypot(WALLS, TOP), abs=1e-3)
    both = np.array([UNDER, AWAY])
    assert model._at_corner(part, both, under_skin=True).tolist() == [True, False]
    assert model._at_corner(part, both).tolist() == [False, False]
    bare = _stepped_model(monkeypatch, laid=False)
    assert bare.corners_of(part)[0].inner is None
    assert bare._at_corner(part, both, under_skin=True).tolist() == [False, False]


def _stepped_core(stretch: float, at_corner: float) -> dict[str, Any]:
    """A 20% grid core in the stepped bar read `stretch` along it away from its corner, and
    `at_corner` just under its skin there, marked with how deep the skin lies there."""
    step = _step()
    read = {"cell": "the part", "said": "grid at 20%", "cell_mm": 4.07,
            "across_layers_pct": 0.1, "across_at": [30.0, 10, 3], "across_limit_pct": 0.481,
            "stretch_pct": stretch, "stretch_is": "pull", "stretch_at": AWAY.tolist(),
            "stretch_from_layers_deg": 0.0, "stretch_from_lines_deg": 0.0,
            "stretch_limit_pct": 1.51}
    read["corner"] = load._corner_read({**read, "stretch_pct": at_corner,
                                        "stretch_at": UNDER.tolist()}, [step], under_skin=True)
    return read


def test_a_core_s_corner_is_marked_with_its_skin_and_said() -> None:
    """mqucifer/print-shop#468: the stepped bar's core at its corner, over its own 1.51% and
    within 3 times it on both meshes: OK by the corner rule, its `corner` keeping how deep the
    skin lies there, and the reply saying it's reached from the skin's inner corner. A skin's
    corner has no such mark. Past 3 times its limit there, it fails as any corner does."""
    fine, coarse = _skin(0.5), _skin(0.5)
    fine["cores"], coarse["cores"] = [_stepped_core(1.2, 1.91)], [_stepped_core(1.1, 1.7)]
    report, fails, apart, cornered = _judged(fine, coarse)
    assert not fails and not apart and cornered == ["bar"]
    corner = fine["cores"][0]["corner"]
    deep = round(math.hypot(WALLS, TOP), 3)
    assert corner["skin_mm"] == pytest.approx(deep) and corner["reach_mm"] == pytest.approx(1.0)
    said = " ".join(report.facts)
    assert (f"within 1 mm of it or of its skin's inner corner, the skin {deep:g} mm deep "
            "there, as a core lies under its skin") in said
    assert "skin_mm" not in _skin(0.5, 1.8)["corner"]
    fine["cores"] = [_stepped_core(1.2, 4.6)]
    _, fails, _, _ = _judged(fine, coarse)
    assert len(fails) == 1 and "over 3 times its 1.51% limit there" in fails[0]


def test_a_core_s_figure_away_from_its_corner_keeps_its_own_limit() -> None:
    """mqucifer/print-shop#468 leaves a core away from corners as it was: the stepped bar's
    core over its own limit under its tread 5 mm from its corner fails against that limit, not
    3 times it, whatever its corner reads."""
    fine, coarse = _skin(0.5), _skin(0.5)
    fine["cores"], coarse["cores"] = [_stepped_core(1.6, 1.0)], [_stepped_core(1.55, 1.0)]
    _, fails, apart, cornered = _judged(fine, coarse)
    assert not apart and cornered == []
    assert len(fails) == 1 and "over its infill's 1.51% that way" in fails[0], fails
