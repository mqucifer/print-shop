"""`measure` on a planted part, in the bench's second image (mqucifer/print-shop#478): the section
through a point, the nearest edge or rounded corner with its radius and distance, and how deep it
lies, each read two ways (`bench/measure.py`, `cae_cases/measure_part.py`)."""

from __future__ import annotations

import json
import math
import re
import shutil
from pathlib import Path
from typing import Any

import pytest

from print_shop.bench import host

pytestmark = pytest.mark.cae

CASES = Path(__file__).parent / "cae_cases"


@pytest.fixture(scope="module")
def measured(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    if host.image_id(host.CAE_IMAGE) is None:
        pytest.fail(f"{host.missing(host.CAE_IMAGE)} first")
    work = tmp_path_factory.mktemp("measure")
    shutil.copy(CASES / "measure_part.py", work / "measure_part.py")
    made = host.run(["measure_part.py"], work, python=True, image=host.CAE_IMAGE)
    assert made.returncode == 0, made.stdout + made.stderr
    points = ["20,10,1.5", "17.5,10,4.5", "38.5,10,8.5", "5,18,5", "30,10,10.4", "60,10,5"]
    words = ["measure", "measured.step", *[w for p in points for w in ("--at", p)], "--up", "+z"]
    done = host.run(words, work)
    found = re.search(r"saved: (\S+)\.txt and \.json", done.stdout)
    assert found, done.stdout + done.stderr
    record: dict[str, Any] = json.loads((work / f"{found.group(1)}.json").read_text())
    assert done.returncode == 0 and record["verdict"] == "OK", record
    record["work"] = str(work)
    return record


def _ask(work: Path, *words: str) -> dict[str, Any]:
    done = host.run(list(words), work)
    found = re.search(r"saved: (\S+)\.txt and \.json", done.stdout)
    assert found, done.stdout + done.stderr
    return dict(json.loads((work / f"{found.group(1)}.json").read_text()))


def _point(record: dict[str, Any], k: int) -> dict[str, Any]:
    return dict(record["numbers"]["points"][k])


def test_the_section_under_the_slot_is_its_floor_s_4_mm(measured: dict[str, Any]) -> None:
    """Under the slot, its floor 4 mm thick: the shortest chord, stepped as `corners.sections`
    steps it, within two steps of OCCT's exact 4; 1.5 mm over its bottom face; and the nearest
    is the slot's corner rounded 1 mm, 2.69 mm off, then its sharp one."""
    one = _point(measured, 0)
    assert one["section_exact_mm"] == pytest.approx(4.0, abs=1e-3)
    assert 3.8 - 1e-6 <= one["section_mm"] <= 4.0 + 1e-6
    assert one["depth_mm"] == pytest.approx(1.5, abs=1e-3) and one["face"] == "bottom"
    first, second = one["nearest"][:2]
    assert first["kind"] == "rounded" and first["concave"] and first["corner_rule"]
    assert first["radius_mm"] == pytest.approx(1.0, abs=1e-3)
    assert "an inside corner rounded at 1 mm" in first["what"]
    # `corners.reach_of`'s own: a quarter of the floor's 3 mm left beside the fillet.
    assert first["reach_mm"] == pytest.approx(0.75, abs=1e-3)
    assert first["distance_mm"] == pytest.approx(math.hypot(1.0, 2.5), abs=1e-3)
    assert second["kind"] == "edge" and second["concave"]
    assert second["distance_mm"] == pytest.approx(math.hypot(2.0, 2.5), abs=1e-3)


def test_a_point_by_the_slot_s_sharp_corner_names_it(measured: dict[str, Any]) -> None:
    one = _point(measured, 1)
    near = one["nearest"][0]
    assert near["kind"] == "edge" and near["concave"] and near["corner_rule"]
    assert near["turn_deg"] == pytest.approx(90.0, abs=0.1) and near["radius_mm"] == 0.0
    assert near["distance_mm"] == pytest.approx(math.hypot(0.5, 0.5), abs=1e-3)
    assert "sharp inside corner" in near["what"]


def test_a_rounded_outside_edge_is_convex_with_its_radius(measured: dict[str, Any]) -> None:
    """By the outside edge rounded 3 mm: convex, not one the corner rule reads, its distance
    the radius less the point's from its axis."""
    near = _point(measured, 2)["nearest"][0]
    assert near["kind"] == "rounded" and not near["concave"] and not near["corner_rule"]
    assert near["radius_mm"] == pytest.approx(3.0, abs=1e-3)
    assert near["distance_mm"] == pytest.approx(3.0 - math.hypot(1.5, 1.5), abs=1e-3)


def test_by_a_hole_the_section_is_to_the_far_face(measured: dict[str, Any]) -> None:
    """Between the hole and the plate's side 2 mm off: the section 3.5 mm across, the hole the
    nearest, 1.5 mm off, the depth its wall's, a side."""
    one = _point(measured, 3)
    assert one["section_exact_mm"] == pytest.approx(3.5, abs=1e-3)
    assert one["nearest"][0]["kind"] == "hole"
    assert one["nearest"][0]["radius_mm"] == pytest.approx(1.5, abs=1e-3)
    assert one["nearest"][0]["distance_mm"] == pytest.approx(1.5, abs=1e-3)
    assert one["depth_mm"] == pytest.approx(1.5, abs=1e-3) and one["face"] == "side"


def test_a_point_just_off_the_part_is_measured_on_it_and_said_moved(
        measured: dict[str, Any]) -> None:
    """0.4 mm over the plate's top: moved onto it, a hair inside, and said so."""
    one = _point(measured, 4)
    assert one["moved_mm"] == pytest.approx(0.41, abs=1e-3)
    assert one["at"][2] == pytest.approx(9.99, abs=1e-3)
    assert one["face"] == "top"


def test_a_point_far_off_the_part_is_said_and_the_others_measured(
        measured: dict[str, Any]) -> None:
    """The cold review of mqucifer/print-shop#479: 20 mm off the plate, past 2 mm, that point
    alone isn't measured, said with how far off it is, and the call's other points are."""
    off = _point(measured, 5)
    assert off["off_mm"] == pytest.approx(20.0, abs=1e-3)
    assert "isn't the part's" in off["not_measured"] and "section_mm" not in off
    assert "1 off the part, not measured" in measured["why"]


def test_a_scoop_that_meets_its_faces_at_an_angle_is_no_inside_corner(
        measured: dict[str, Any]) -> None:
    """The cold review of mqucifer/print-shop#479: a 2 mm scoop across a plate's top, meeting
    it at an angle. Concave, under 3 mm and less than half a turn, but not tangent to its
    faces, so `corners.inside_corners` reads no corner there, and `measure`, asking it, says
    none: a concave rounded face, not one the corner rule reads."""
    record = _ask(Path(measured["work"]), "measure", "scooped.step", "--at", "120,10,8.5",
                  "--up", "+z")
    assert record["verdict"] == "OK", record
    near = record["numbers"]["points"][0]["nearest"][0]
    assert near["kind"] == "rounded" and near["concave"]
    assert near["radius_mm"] == pytest.approx(2.0, abs=1e-3)
    assert near["distance_mm"] == pytest.approx(0.5, abs=1e-3)
    assert not near["corner_rule"] and near["reach_mm"] is None
    assert "not an inside corner the corner rule reads" in near["what"]
