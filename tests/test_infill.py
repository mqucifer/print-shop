"""A printed part's infill core, outside the images (mqucifer/print-shop#337): its figures from
the published tests, by arithmetic, its stiffness by its lines, and an assembly file's `print`.
The solve itself is in `test_load_printed_cae.py`.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from print_shop.bench import as_printed, assembly, infill
from print_shop.bench.load import (
    ANISO,
    NODES,
    POINTS,
    _aniso,
    element_forces,
    element_stiffness,
    element_strains,
)
from print_shop.bench.printed import Settings
from print_shop.bench.report import NoAnswer

PETG = assembly.MATERIALS["petg"]
UP, FIRST, SECOND = np.eye(3)[2], np.eye(3)[0], np.eye(3)[1]


def core(pattern: str, density: float, angle: float = 0.0) -> infill.Core:
    return infill.core(Settings(pattern=pattern, infill=density, infill_angle=angle), PETG)


def along(tensor: np.ndarray, degrees: float) -> float:
    way = math.cos(math.radians(degrees)) * FIRST + math.sin(math.radians(degrees)) * SECOND
    return infill.pulled(tensor, way)


def test_each_pattern_s_share_of_its_lines_is_the_least_any_test_of_it_reached() -> None:
    """Ben hadj Hassine et al. 2024, Table 3: grid at 40% with its cells at 45° is "1.28 ± 0.04
    | 78.0 ± 2", the least of grid's against its lines' own reading there; gyroid's and
    triangles' least are theirs."""
    for pattern in ("grid", "gyroid", "triangles"):
        rows = infill.checks(pattern)
        mine = [r for r in rows if r["source"] == "ben-hadj-hassine-2024"]
        assert len(mine) == 9, "three densities, each at three angles"
        assert infill.scale(pattern) == pytest.approx(min(r["scale"] for r in rows))
        for row in rows:
            assert row["scale"] == pytest.approx(row["test_share"] / row["lines_share"])
            # Never stiffer than a test of it.
            assert infill.scale(pattern) * row["lines_share"] <= row["test_share"] + 1e-12
    worst = infill.set_by("grid")
    assert (worst["source"], worst["density_pct"], worst["angle_deg"]) == (
        "ben-hadj-hassine-2024", 40, 45)
    assert worst["test_share"] == pytest.approx(78.0 / 1882)
    assert infill.scale("grid") == pytest.approx(0.218, abs=0.001)
    assert infill.scale("gyroid") == pytest.approx(0.370, abs=0.001)
    assert infill.scale("triangles") == pytest.approx(0.396, abs=0.001)


def test_a_petg_test_whose_angle_isn_t_said_is_read_against_its_lines_stiffest_way() -> None:
    """Alabdli et al. 2026, Table 1: PETG grid at 20%, "18.5 ± 3.7" MPa against its own 100%,
    "418.0 ± 41.8": 0.044 of it, where grid's lines at their stiffest, along one set, are 0.163
    of the solid. So 0.27, above Ben hadj Hassine's least, which stands."""
    rows = {r["density_pct"]: r for r in infill.checks("grid") if r["source"] == "alabdli-2026"}
    assert set(rows) == {20, 40, 60}
    assert rows[20]["test_share"] == pytest.approx(18.5 / 418.0)
    assert rows[20]["lines_share"] == pytest.approx(
        max(infill._lines("grid", 20, a) for a in range(0, 91, 5)))
    assert rows[20]["scale"] == pytest.approx(0.271, abs=0.001)
    assert all(r["scale"] > infill.scale("grid") for r in rows.values())
    assert rows[20]["material"] == "petg"


def test_a_skin_round_a_core_is_an_upper_bound_and_every_core_is_read_under_it() -> None:
    """Racz and Dudescu 2022: ABS rectilinear at 20%, 982.0 MPa over its 40 mm², its core
    (23.85 - 20.50) / 0.2 = 16.75 mm² of it, the rest skin at its own 100%'s 1521.8:
    (982.0 · 40 - 1521.8 · 23.25) / 16.75 = 232.7 MPa, 0.153 of the solid."""
    assert infill.backed_out(982.0, 1521.8, 40.0, 23.25) == pytest.approx(232.7 / 1521.8,
                                                                          rel=1e-3)
    for pattern in ("rectilinear", "zigzag", "line", "crosshatch", "grid"):
        found = infill.bounds(pattern)
        assert found, pattern
        for bound in found:
            assert 0 < bound["read_share"] < bound["bound_share"], (pattern, bound)
    assert infill.bounds("gyroid") == [] and infill.bounds("triangles") == []
    # What's checked, and from what density: grid and the lines by PETG at 20% and the
    # bounds; gyroid and triangles only by the tests of a core alone, from 40%.
    assert infill.checked_from("grid") == infill.checked_from("rectilinear") == 20
    assert infill.checked_from("gyroid") == infill.checked_from("triangles") == 40


def test_the_strain_a_core_takes_is_the_tests_yield_over_their_modulus_at_the_least() -> None:
    """Grid at 40%, its cells at 0°: "1.84 ± 0.09 | 344.5 ± 7.5", 0.534%, against the tested
    PLA's "tensile strength of 20.9 MPa, tensile modulus of 1882 Mpa", 1.11%: 0.481 of it. In
    PETG that's 0.481 of its 47 MPa yield over its 1.5 GPa, 1.51%, and of its 1% across."""
    share = (1.84 / 344.5) / (20.9 / 1882)
    assert infill.strain_share("grid") == pytest.approx(share)
    grid = core("grid", 30)
    assert grid.along_pct == pytest.approx(100 * share * 47 / 1500)
    assert grid.across_pct == pytest.approx(share * PETG.across_pct)
    assert grid.along_pct < PETG.along_pct and grid.across_pct < PETG.across_pct
    # The line patterns take grid's, as the nearest tested: the same straight lines.
    for pattern in ("rectilinear", "zigzag", "line", "crosshatch", "alignedrectilinear"):
        assert core(pattern, 30).strain_share == infill.strain_share("grid")
        assert core(pattern, 30).scale == infill.scale("grid")


@pytest.mark.parametrize("pattern", sorted(infill.LINES))
@pytest.mark.parametrize("density", [10, 20, 40, 60])
def test_a_core_s_stiffness_is_symmetric_and_holds_every_way(pattern: str, density: int) -> None:
    tensor = core(pattern, density, 30).stiffness(UP, FIRST, SECOND)
    assert np.allclose(tensor, tensor.transpose(1, 0, 2, 3))
    assert np.allclose(tensor, tensor.transpose(2, 3, 0, 1))
    matrix = np.array([[tensor[i, j, k, m] for k, m in infill._VOIGT] for i, j in infill._VOIGT])
    assert np.linalg.eigvalsh(matrix).min() > 0
    # Never stiffer than the solid any way, and denser is stiffer.
    for way in (FIRST, SECOND, UP, (FIRST + SECOND) / math.sqrt(2)):
        assert infill.pulled(tensor, way) < PETG.modulus_mpa


def test_a_pattern_strengthens_most_along_its_lines() -> None:
    """Rectilinear's lines run at its angle and square to it: stiffest along them, and least at
    45° to both. Gyroid is the same every way. Grid's lines are laid on the same lines each
    layer, so they wall it through its layers, stiffer across them than rectilinear's, whose
    lines meet the next layer's only where they cross."""
    lines = core("rectilinear", 30, 0).stiffness(UP, FIRST, SECOND)
    assert along(lines, 0) == pytest.approx(along(lines, 90))
    assert along(lines, 0) > 2 * along(lines, 45)
    turned = core("rectilinear", 30, 45).stiffness(UP, FIRST, SECOND)
    assert along(turned, 45) == pytest.approx(along(lines, 0))
    gyroid = core("gyroid", 30).stiffness(UP, FIRST, SECOND)
    assert along(gyroid, 0) == pytest.approx(along(gyroid, 33))
    assert along(gyroid, 0) == pytest.approx(infill.pulled(gyroid, UP))
    grid = core("grid", 30).stiffness(UP, FIRST, SECOND)
    assert infill.pulled(grid, UP) > 3 * infill.pulled(lines, UP)
    for low, high in ((10, 20), (20, 40), (40, 60)):
        for pattern in ("rectilinear", "grid", "gyroid", "triangles"):
            soft = core(pattern, low).stiffness(UP, FIRST, SECOND)
            stiff = core(pattern, high).stiffness(UP, FIRST, SECOND)
            assert along(stiff, 0) > along(soft, 0)


def test_a_core_s_largest_stretch_is_said_against_its_lines_and_layers() -> None:
    grid = core("grid", 40, 0)
    strain = np.zeros((3, 3, 3))
    strain[0, 0, 0] = 0.001  # along its first lines
    strain[1] = 0.0004 * np.outer(FIRST + SECOND, FIRST + SECOND) / 2  # at 45° to both
    strain[2, 2, 2] = 0.0005  # across its layers
    read = grid.read(strain, UP, FIRST, SECOND)
    assert read["stretch_at"] == 0 and read["stretch_pct"] == pytest.approx(0.1)
    assert read["stretch_from_lines_deg"] == pytest.approx(0, abs=1e-6)
    assert read["across_at"] == 2 and read["across_layers_pct"] == pytest.approx(0.05)
    assert read["stretch_limit_pct"] == pytest.approx(round(grid.along_pct, 4))
    strain[0, 0, 0] = 0.0
    read = grid.read(strain, UP, FIRST, SECOND)
    assert read["stretch_at"] == 2 and read["stretch_from_layers_deg"] == pytest.approx(90)
    strain[2, 2, 2] = 0.0
    read = grid.read(strain, UP, FIRST, SECOND)
    assert read["stretch_from_lines_deg"] == pytest.approx(45)


@pytest.mark.parametrize(
    ("settings", "says"),
    [
        (Settings(pattern="honeycomb", infill=30, infill_angle=0), "isn't read as printed yet"),
        (Settings(pattern="grid", infill=80, infill_angle=0), "read solid"),
        (Settings(pattern="grid", infill=5, infill_angle=0), "from 10% to 60%"),
    ],
)
def test_a_pattern_or_density_no_test_reads_is_refused(settings: Settings, says: str) -> None:
    with pytest.raises(NoAnswer, match=says):
        infill.core(settings, PETG)


def test_an_element_s_own_stiffness_reads_as_the_material_s_where_it_s_the_same() -> None:
    """The balance at each node (`element_forces`) with each element's stiffness given as
    C_ijkl is the one with the material's modulus and Poisson's ratio, where that's isotropic."""
    rng = np.random.default_rng(0)
    corners = np.array([[0.0, 0, 0], [2, 0, 0], [0, 2, 0], [0, 0, 2]])
    places = np.concatenate([corners, [(corners[i] + corners[j]) / 2 for i, j in
                                       ((0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3))]])
    places = np.stack([places, places * 1.5 + 1])
    moved = rng.normal(scale=1e-3, size=places.shape)
    tensor = np.stack([infill.isotropic(1500.0, 0.38)] * 2)
    assert np.allclose(element_forces(places, moved, 1500.0, 0.38),
                       element_forces(places, moved, 0.0, 0.0, tensor))
    assert np.allclose(element_stiffness(places, 1500.0, 0.38),
                       element_stiffness(places, 0.0, 0.0, tensor))


def test_a_core_s_stiffness_is_written_as_calculix_s_21_anisotropic_constants() -> None:
    tensor = core("grid", 40, 30).stiffness(UP, FIRST, SECOND)
    written = _aniso(tensor).splitlines()
    assert written[0] == "*ELASTIC, TYPE=ANISO"
    values = [float(v) for line in written[1:] for v in line.split(",")]
    assert [len(line.split(",")) for line in written[1:]] == [8, 8, 5]
    for key, value in zip(ANISO, values, strict=True):
        assert value == pytest.approx(tensor[tuple(int(c) - 1 for c in key)], rel=1e-8)


def test_an_assembly_part_reads_its_print_and_a_part_without_one_reads_solid(
    tmp_path: Path,
) -> None:
    (tmp_path / "bar.step").write_text("")
    given = {"walls": 2, "line_width": 0.45, "top": 5, "bottom": 3, "infill": 20,
             "pattern": "grid", "infill_angle": 0, "layer_height": 0.2,
             "regions": [{"name": "root", "box": [[0, 0, 0], [30, 20, 10]], "infill": 60}]}
    parts: list[dict[str, Any]] = [
        {"name": "bar", "file": "bar.step", "layers": "z", "print": given},
        {"name": "plain", "file": "bar.step", "at": [0, 30, 0], "layers": "z"},
    ]
    path = tmp_path / "a.json"
    path.write_text(json.dumps({"parts": parts}))
    read = assembly.read(str(path))
    printed = read.part("bar").printed
    assert printed is not None and printed.settings.infill == 20
    assert printed.regions[0].name == "root" and printed.regions[0].settings.infill == 60
    assert read.part("plain").printed is None
    parts[0]["print"] = {**given, "infill": 120}
    path.write_text(json.dumps({"parts": parts}))
    with pytest.raises(NoAnswer, match="the part bar's print's infill"):
        assembly.read(str(path))


def test_walls_are_as_thick_as_orca_s_beads_lay_plastic() -> None:
    """Orca 2.4.2's `Flow.cpp`: a bead's spacing is "width - height * float(1. - 0.25 * PI)",
    and its plastic per mm is its height times that, so n walls are n spacings of plastic: 2
    at 0.45 mm lines and 0.2 mm layers are 0.814 mm, not 0.9, and 4 are 1.628."""
    spacing = 0.45 - 0.2 * (1 - math.pi / 4)
    assert as_printed.wall_thickness(2, 0.45, 0.2) == pytest.approx(2 * spacing)
    assert as_printed.wall_thickness(2, 0.45, 0.2) == pytest.approx(0.814, abs=0.001)
    assert as_printed.wall_thickness(4, 0.45, 0.2) == pytest.approx(1.628, abs=0.001)
    assert as_printed.wall_thickness(0, 0.45, 0.2) == 0


def test_an_element_s_strain_is_its_own_read_from_its_nodes_movement() -> None:
    """A second-order tetrahedron's strain at its four integration points, from its ten nodes'
    movement: a movement linear in place is one strain, exactly, wherever the element is, so a
    core's strain is its own elements' and never its skin's averaged in at a node they share."""
    corners = np.array([[0.0, 0, 0], [2, 0, 0], [0, 3, 0], [0, 0, 1.5]])
    places = np.concatenate([corners, [(corners[i] + corners[j]) / 2 for i, j in
                                       ((0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3))]])
    places = np.stack([places, places * 0.7 + 3])
    grown = np.array([[1e-3, 2e-4, 0], [0, -5e-4, 3e-4], [1e-4, 0, 2e-3]])
    moved = np.einsum("ij,naj->nai", grown, places)
    strain, at = element_strains(places, moved)
    assert strain.shape == (2, 4, 3, 3) and at.shape == (2, 4, 3)
    assert np.allclose(strain, (grown + grown.T) / 2)
    # Its points are inside it: each a mean of its corners with positive weights.
    assert np.allclose(at[0].mean(axis=0), corners.mean(axis=0))


def test_a_core_is_read_at_its_own_nodes_never_averaged_with_its_skin_s() -> None:
    """Two elements sharing a face, a stiff skin's barely strained and a soft core's strained
    across: CalculiX's strain at a node they share is the mean of the two, half the core's.
    The core's own at that node, from its own nodes' movement, is the whole of it."""
    corners = np.array([[0.0, 0, 0], [2, 0, 0], [0, 2, 0], [0, 0, 2]])

    def ten(four: np.ndarray) -> np.ndarray:
        return np.concatenate([four, [(four[i] + four[j]) / 2 for i, j in
                                      ((0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3))]])

    skin, core = ten(corners), ten(corners * [1, 1, -1])
    pulled = np.array([[0, 0, 0], [0, 0, 0], [0, 0, 4e-3]])
    moved = np.stack([np.einsum("ij,aj->ai", pulled * 0.05, skin),
                      np.einsum("ij,aj->ai", pulled, core)])
    strain, at = element_strains(np.stack([skin, core]), moved, POINTS + NODES)
    assert strain.shape == (2, 14, 3, 3)
    shared = strain[:, 4, 2, 2]  # the first corner, a node both have
    assert shared[1] == pytest.approx(4e-3) and shared[0] == pytest.approx(2e-4)
    assert shared[1] > 1.9 * shared.mean()
    assert np.allclose(at[:, 4], 0.0), "the corner both share"
    assert len(NODES) == 10


# --------------------------------------------------------------------------
# Below the published tests: provisional rows (mqucifer/print-shop#473)
# --------------------------------------------------------------------------

#: The rows `BELOW` has, by pattern: rectilinear and grid from 10%, gyroid from 20% (the
#: operator's call on mqucifer/print-shop#473).
ROWS = {"rectilinear": [10, 15], "grid": [10, 15], "gyroid": [20, 25, 30, 35]}


def _held(rows: tuple[infill.Below, ...]) -> None:
    """Each row of the table held by its own standing: a provisional one is `lesser`'s,
    rounded down at four figures, and says so; a measured one names the home test bed and its
    day. Every pattern's rows are `ROWS`."""
    for row in rows:
        if row.standing == "provisional":
            assert row.provisional and row.source == infill.PROVISIONAL
            assert row.source == ("provisional: extrapolated below the published tests, to be "
                                  "tuned by the home test bed")
            found = infill.lesser(row.pattern, row.density_pct)
            for figure in ("scale", "strain_share"):
                assert getattr(row, figure) <= found[figure], (row, figure)
                assert getattr(row, figure) == pytest.approx(found[figure], rel=1e-3)
        else:
            assert row.standing == "measured" and not row.provisional
            assert re.fullmatch(r"home test bed, \d{4}-\d{2}-\d{2}", row.source), row
    by = {p: sorted(r.density_pct for r in rows if r.pattern == p)
          for p in {r.pattern for r in rows}}
    assert by == ROWS


def test_each_row_below_the_tests_is_held_by_its_standing() -> None:
    _held(infill.BELOW)
    assert all(r.standing == "provisional" for r in infill.BELOW), "none measured yet"


def test_a_provisional_row_is_the_lesser_of_the_model_and_each_way_s_own_slope() -> None:
    """Rectilinear at 10%: grid's ways, its 0° and 90° from Ben hadj Hassine's 40% on, E^1.99
    and σ^2.20, and Alabdli's from 20%. Grid at 45° runs 78.0 to 403.0 MPa from 40 to 60%,
    E^4.05, past ρ³: said, and not taken. The scale binds at 0°, under the model's 0.218, and
    the strain share at 0°'s strength. Gyroid at 20% binds at 45°, E^2.89."""
    found = infill.lesser("rectilinear", 10)
    ways = {(w["source"], w["angle_deg"]): w for w in found["ways"]}
    flat = ways[("ben-hadj-hassine-2024", 0)]
    assert flat["modulus_power"] == pytest.approx(math.log(773.5 / 344.5) / math.log(1.5))
    assert flat["modulus_power"] == pytest.approx(1.99, abs=0.005)
    assert flat["strength_power"] == pytest.approx(2.20, abs=0.005)
    steep = ways[("ben-hadj-hassine-2024", 45)]
    assert steep["modulus_power"] == pytest.approx(math.log(403.0 / 78.0) / math.log(1.5))
    assert steep["modulus_power"] > infill.STEEPEST and not steep["modulus_taken"]
    assert steep["strength_taken"], "its strength's slope, 2.03, is taken"
    assert found["scale"] == pytest.approx(flat["slope_modulus"] / flat["lines_share"])
    assert found["scale"] < infill.scale("grid")
    assert found["strain_share"] == pytest.approx(
        flat["slope_strength"] / (found["scale"] * flat["lines_share"]))
    assert found["strain_share"] < infill.strain_share("grid")
    for way in found["ways"]:
        read = found["scale"] * way["lines_share"]
        assert read <= way["model_modulus"] + 1e-12
        assert read * found["strain_share"] <= way["model_strength"] + 1e-12
        if way["modulus_taken"]:
            assert read <= way["slope_modulus"] + 1e-12
        if way["strength_taken"]:
            assert read * found["strain_share"] <= way["slope_strength"] + 1e-12
    gyroid = infill.lesser("gyroid", 20)
    (bound,) = [w for w in gyroid["ways"]
                if gyroid["scale"] == pytest.approx(w["slope_modulus"] / w["lines_share"])]
    assert bound["angle_deg"] == 45 and bound["modulus_power"] == pytest.approx(2.89, abs=0.005)
    assert all(w["modulus_taken"] for w in gyroid["ways"])


def test_a_15_percent_rectilinear_core_is_provisional_and_counted() -> None:
    """Rectilinear at 15%, below the 20% its tests reach: read by its row from 15%, said
    provisional, and not unchecked, so the study counts its margin. Its stiffness is its lines'
    at that density at the row's share."""
    found = core("rectilinear", 15)
    said = found.said()
    (row,) = [r for r in infill.BELOW if (r.pattern, r.density_pct) == ("rectilinear", 15)]
    assert infill.standing("rectilinear", 15) == "provisional"
    assert said["provisional"] and not said["unchecked"] and said["standing"] == "provisional"
    assert said["row"] == {"density_pct": 15, "source": infill.PROVISIONAL}
    assert said["said"].endswith(f"below the 20% the published tests reach, {infill.PROVISIONAL} "
                                 "(its row from 15%)")
    assert found.scale == row.scale and found.strain_share == row.strain_share
    assert found.strain_share < infill.strain_share("grid"), "the lesser, at 0°'s strength"
    assert np.allclose(found.stiffness(UP, FIRST, SECOND), row.scale * infill.lines_stiffness(
        "rectilinear", 15, 0.0, PETG.modulus_mpa, PETG.poisson, UP, FIRST, SECOND))
    # Between rows, the row at or under it: 17.5% reads by 15%'s, 12% by 10%'s.
    assert infill.below("rectilinear", 17.5).density_pct == 15  # type: ignore[union-attr]
    assert infill.below("rectilinear", 12).density_pct == 10  # type: ignore[union-attr]
    assert infill.below("gyroid", 39).density_pct == 35  # type: ignore[union-attr]


def test_a_core_under_its_first_row_or_with_no_row_stays_unchecked() -> None:
    """At 5%, under `LEAST`, no row reads it: unchecked, as before, and `load` refuses it
    (`test_a_pattern_or_density_no_test_reads_is_refused`). Gyroid's rows start at 20%, so at
    10 and 15% it's unchecked; triangles and zigzag have no rows, so at 15% they're unchecked
    too."""
    low = infill.Core("rectilinear", 5.0, 0.0, PETG.modulus_mpa, PETG.poisson, PETG.across_pct)
    said = low.said()
    assert infill.standing("rectilinear", 5) == "unchecked" and infill.below("rectilinear", 5) \
        is None
    assert said["unchecked"] and not said["provisional"] and said["row"] is None
    assert said["said"].endswith("below the 20% the published tests reach, unchecked")
    assert low.scale == infill.scale("grid")
    for pattern, density in (("gyroid", 15), ("gyroid", 10), ("triangles", 15), ("zigzag", 15)):
        assert infill.standing(pattern, density) == "unchecked", (pattern, density)
        said = core(pattern, density).said()
        assert said["unchecked"] and not said["provisional"]
    assert core("gyroid", 15).scale == infill.scale("gyroid")


@pytest.mark.parametrize(("pattern", "density"), [("rectilinear", 20), ("grid", 20),
                                                   ("grid", 40), ("gyroid", 40), ("gyroid", 60)])
def test_a_core_at_its_published_tests_reads_as_before(pattern: str, density: float) -> None:
    """From where its tests begin no row is read: its figures are its tests' least share, as
    they were, and it says neither provisional nor unchecked."""
    found = core(pattern, density)
    said = found.said()
    tested = infill.TESTED_AS[pattern]
    assert infill.below(pattern, density) is None and said["standing"] == "published"
    assert found.scale == infill.scale(tested)
    assert found.strain_share == infill.strain_share(tested)
    assert not said["unchecked"] and not said["provisional"] and said["row"] is None
    assert "provisional" not in said["said"] and "unchecked" not in said["said"]


def test_a_measured_row_takes_a_provisional_one_s_place_by_one_data_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The home test bed's row in place of 15% rectilinear's, one row of the table changed: the
    table still holds (`_held`), its figures are read, its source said, and it's neither
    provisional nor unchecked. The other rows stand."""
    measured = infill.Below("rectilinear", 15, 0.25, 0.5, "measured",
                            "home test bed, 2027-01-04")
    swapped = tuple(measured if (r.pattern, r.density_pct) == ("rectilinear", 15) else r
                    for r in infill.BELOW)
    _held(swapped)
    monkeypatch.setattr(infill, "BELOW", swapped)
    found = core("rectilinear", 15)
    said = found.said()
    assert found.scale == 0.25 and found.strain_share == 0.5
    assert said["standing"] == "measured" and not said["provisional"] and not said["unchecked"]
    assert "measured from 15%, home test bed, 2027-01-04" in said["said"]
    assert "provisional" not in said["said"]
    assert core("rectilinear", 10).said()["provisional"]
    assert core("grid", 15).said()["provisional"]


@pytest.mark.parametrize(("row", "says"), [
    (("rectilinear", 15, 0.25, 0.5, "measured", "home testbed, 2027-01-04"), "home test bed"),
    (("rectilinear", 15, 0.25, 0.5, "measured", "home test bed, 2027-13-04"), "home test bed"),
    (("rectilinear", 15, 0.25, 0.5, "measured", "home test bed"), "home test bed"),
    (("rectilinear", 15, 0.25, 0.5, "provisional", "home test bed, 2027-01-04"),
     "provisional row's source"),
    (("rectilinear", 15, 0.25, 0.5, "checked", infill.PROVISIONAL), "provisional or measured"),
    (("rectilinear", 20, 0.25, 0.5, "measured", "home test bed, 2027-01-04"),
     "published tests begin"),
    (("gyroid", 5, 0.25, 0.5, "provisional", infill.PROVISIONAL), "from 10%"),
    (("rectilinear", 15, 1.5, 0.5, "measured", "home test bed, 2027-01-04"), "shares"),
    (("honeycomb", 15, 0.25, 0.5, "measured", "home test bed, 2027-01-04"), "no pattern"),
])
def test_a_row_that_isn_t_provisional_or_measured_as_said_is_refused(
    row: tuple[Any, ...], says: str,
) -> None:
    """A typo in a measured row's source, a standing that's neither, or a row at or past where
    its tests begin (a measurement there doesn't go in `BELOW`) is refused as the table's
    read, never taken as checked."""
    with pytest.raises(ValueError, match=says):
        infill.Below(*row)


def test_docs_bench_md_gives_each_row_as_the_table_has_it() -> None:
    """`docs/bench.md`'s table of the rows below the tests says each row's figures as `BELOW`
    has them, so the two can't part."""
    text = (Path(__file__).parent.parent / "docs" / "bench.md").read_text()
    for row in infill.BELOW:
        (line,) = [t for t in text.splitlines()
                   if t.strip().startswith(f"| {row.pattern} {row.density_pct:g}% |")]
        assert line.rstrip().endswith(
            f"| scale {row.scale:.4g}, strain share {row.strain_share:.4g} |"), line
