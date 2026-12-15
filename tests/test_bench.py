"""The bench on planted cases, in its image with no network. Needs `scripts/bench.py build`.

The map's "Never take a tool's word" table is the spec: each row that touches these commands
is a case here that the command must catch, named after the row. Everything's made by
`bench_cases/make_fixtures.py`, and right answers come from arithmetic.
"""

from __future__ import annotations

import json
import math
import re
import shutil
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import trimesh

from print_shop.bench import host
from print_shop.rounds import downward, needs, reports, skills, standing
from print_shop.rounds.box import Box
from print_shop.rounds.needs import Need
from print_shop.setup import features

pytestmark = pytest.mark.bench
CASES = Path(__file__).parent / "bench_cases"


@dataclass
class Answer:
    code: int
    text: str
    record: dict[str, Any]

    @property
    def verdict(self) -> str:
        return str(self.record["verdict"])

    @property
    def numbers(self) -> dict[str, Any]:
        return dict(self.record["numbers"])


@pytest.fixture(scope="session")
def bench(tmp_path_factory: pytest.TempPathFactory) -> Any:
    if host.image_id() is None:
        pytest.fail(f"no image {host.IMAGE}: run `scripts/bench.py build` first")
    work = tmp_path_factory.mktemp("bench")
    for script in CASES.glob("*.py"):
        shutil.copy(script, work / script.name)
    made = host.run(["make_fixtures.py"], work, python=True)
    assert made.returncode == 0, made.stdout + made.stderr

    def ask(*args: str) -> Answer:
        done = host.run([str(a) for a in args], work)
        found = re.search(r"saved: (\S+)\.txt and \.json", done.stdout)
        assert found, f"nothing saved: {done.stdout}{done.stderr}"
        record = json.loads((work / f"{found.group(1)}.json").read_text())
        return Answer(done.returncode, done.stdout, record)

    ask.work = work  # type: ignore[attr-defined]
    return ask


@contextmanager
def png_size(path: Path) -> Iterator[tuple[int, int]]:
    """A PNG's width and height, from its header: nothing here has an image library."""
    head = path.read_bytes()[16:24]
    yield int.from_bytes(head[:4], "big"), int.from_bytes(head[4:], "big")


def legend_px(files: int, width: int) -> int:
    """The legend's height under a sheet, as `render` draws it: a line for each few files."""
    return 18 * -(-files // max(1, width // 440)) + 8


def only_pair(answer: Answer) -> dict[str, Any]:
    pairs = answer.numbers["pairs"]
    assert len(pairs) == 1
    return dict(pairs[0])


# How every answer runs


def test_a_sheet_of_variants_has_a_row_for_each_and_checks_each_picture(bench: Any) -> None:
    answer = bench(
        "render",
        "--variant",
        "A=block.step",
        "--variant",
        "B=block.step,block.step",
        "--views",
        "iso",
        "top",
        "--size",
        "256",
    )
    assert answer.verdict == "OK"
    assert sorted(answer.numbers["views"]) == ["A iso", "A top", "B iso", "B top"]
    assert len(answer.record["second_check"]) == 4
    assert answer.record["files"][-1].endswith("variants-A-B-sheet.png")
    with png_size(bench.work / answer.record["files"][-1]) as size:
        assert size == (512, 512 + legend_px(1, 512)), "two rows, and the legend"


@pytest.mark.parametrize(
    ("args", "says"),
    [
        (("render",), "name a file"),
        (("render", "block.step", "--variant", "A=block.step"), "not both"),
        (("render", "--variant", "A"), "NAME=FILE"),
        (("render", "--variant", "A=block.step", "--variant", "A=block.step"), "two variants"),
    ],
)
def test_a_render_that_cant_be_read_says_so(bench: Any, args: tuple[str, ...], says: str) -> None:
    answer = bench(*args)
    assert answer.verdict == "NO ANSWER"
    assert says in answer.record["why"]


def test_it_runs_with_no_network_inside_its_limits_as_the_invoking_user(bench: Any) -> None:
    ran = bench("info", "block.step").record["ran"]
    assert ran["network_up"] == ["lo"]
    assert ran["network_routes"] == 0
    assert ran["cpu_max"].split()[0] == "200000", "2 CPUs"
    assert int(ran["memory_max"]) == 3 * 1024**3
    assert ran["user"] != 0
    assert ran["image"] == host.IMAGE and ran["image_id"].startswith("sha256:")


def test_generated_code_runs_there_too_and_reaches_nothing(bench: Any) -> None:
    script = bench.work / "reach.py"
    script.write_text(
        "import socket\n"
        "s = socket.socket()\ns.settimeout(3)\n"
        "try:\n    s.connect(('example.com', 80))\n    print('REACHED')\n"
        "except OSError as e:\n    print('refused', e)\n"
        "try:\n    open('/opt/bench/bench/cli.py', 'a')\n    print('WROTE')\n"
        "except OSError as e:\n    print('read-only', e)\n"
    )
    done = host.run(["reach.py"], bench.work, python=True)
    assert "refused" in done.stdout and "REACHED" not in done.stdout
    assert "read-only" in done.stdout and "WROTE" not in done.stdout


@pytest.mark.parametrize(
    "args",
    [
        ("info", "block.step"),
        ("clearance", "cube.step", "cube-gap-0p1.step"),
        ("readback", "block.step", "block-seat.step"),
        ("rays", "block-seat.step", "--centre", "30,20,16", "--d", "22"),
        ("panes", "frame.step", "--pocket-z", "2", "--clearance", "0.1"),
        ("capture", "frame.step", "--pocket-z", "2", "--clearance", "0.1", "--pane-thickness", "2"),
        ("thin", "wall-0p8.step"),
        ("pause", "frame.step", "--pocket-z", "2", "--pane-thickness", "2"),
        ("wall", "hang.step", "--hole", "50,121.5,2"),
        ("render", "block.step", "--views", "iso"),
        ("params", "design.py", "--set", "Thickness=4"),
        ("edges", "block.step"),
        # mqucifer/print-shop#65's: a lifted file and edges by group and by place, held to the
        # shapes `needs` walks a path through (mqucifer/print-shop#66).
        ("clearance", "cube.step", "cube-gap-0p1.step", "--lift", "1"),
        ("edges", "block.step", "--box", "corner=-1,-1,-1,5,5,50", "--facing", "front=-y"),
        ("thickness", "cube.step"),
        ("light", "frame.step", "cube.step"),
        ("faces", "block.step"),
        ("slice", "block.step", "--at", "z=1"),
    ],
)
def test_every_command_says_its_verdict_second_check_and_file(
    bench: Any, args: tuple[str, ...]
) -> None:
    answer = bench(*args)
    assert answer.text.startswith("verdict: ")
    assert answer.record["second_check"], "no answer without a second check"
    assert "second check: " in answer.text
    assert "saved: " in answer.text
    assert answer.verdict in ("OK", "CLEAR", "TOUCHING"), answer.text
    # Each number has the shape `needs` walks a path through (mqucifer/print-shop#66).
    assert not reports.unlike(args[0], answer.numbers), reports.unlike(args[0], answer.numbers)


def test_a_file_that_isnt_there_is_no_answer(bench: Any) -> None:
    answer = bench("info", "nothing.step")
    assert answer.verdict == "NO ANSWER" and answer.code == 2
    assert "nothing.step" in answer.text


def test_a_wrong_command_is_told_so(bench: Any) -> None:
    done = host.run(["rays", "block.step"], bench.work)
    assert done.returncode == 3
    assert "usage error" in done.stderr


# Near-touching faces: results empty or disagreeing, often zero overlap


def test_near_touching_zero_overlap_from_occt_never_reads_as_clear(bench: Any) -> None:
    """A leaf swung over another, faces all but coincident: about 1,920 mm³ of real overlap."""
    answer = bench("clearance", "hinge-a.step", "hinge-b-y06-m3e4.step")
    pair = only_pair(answer)
    assert answer.verdict not in ("CLEAR", "TOUCHING"), answer.text
    assert answer.code != 0
    assert 1900 < pair["overlap_mesh_mm3"] < 1940


@pytest.mark.parametrize("name", ["y03-p3e5", "y03-p1e3", "y06-m3e4"])
def test_near_touching_the_mesh_holds_steady(bench: Any, name: str) -> None:
    pair = only_pair(bench("clearance", "hinge-a.step", f"hinge-b-{name}.step"))
    assert 1900 < pair["overlap_mesh_mm3"] < 1940


def test_near_touching_the_trials_66_cases(bench: Any) -> None:
    """OCCT goes wrong in some, and the mesh stays within 1% of the truth in all of them."""
    done = host.run(["near_touching_sweep.py"], bench.work, python=True)
    assert done.returncode == 0, done.stderr
    found = json.loads(done.stdout)
    assert found["cases"] == 66
    assert found["occt_wrong_or_empty"] > 0, "the plant has stopped biting: no OCCT failure here"
    assert found["mesh_lowest"] > 1900 and found["mesh_highest"] < 1960


@pytest.mark.parametrize(
    ("other", "verdict", "overlap", "gap"),
    [
        ("cube-gap-0p1.step", "CLEAR", 0.0, 0.1),
        ("cube-gap-0p001.step", "CLEAR", 0.0, 0.001),
        ("cube-touch.step", "TOUCHING", 0.0, 0.0),
        ("cube-overlap-0p001.step", "INTERFERE", 0.1, 0.0),
        ("cube-overlap-1.step", "INTERFERE", 100.0, 0.0),
    ],
)
def test_clearance_against_arithmetic(
    bench: Any, other: str, verdict: str, overlap: float, gap: float
) -> None:
    answer = bench("clearance", "cube.step", other)
    pair = only_pair(answer)
    assert answer.verdict == verdict, answer.text
    assert pair["overlap_mesh_mm3"] == pytest.approx(overlap, abs=1e-3)
    assert pair["overlap_occt_common_mm3"] == pytest.approx(overlap, abs=1e-3)
    assert pair["gap_mesh_mm"] == pytest.approx(gap, abs=1e-4)
    assert pair["gap_occt_mm"] == pytest.approx(gap, abs=1e-4)


def test_clearance_of_a_pin_in_its_hole(bench: Any) -> None:
    clear = only_pair(bench("clearance", "plate.step", "pin.step"))
    assert clear["verdict"] == "CLEAR"
    assert clear["gap_occt_mm"] == pytest.approx(0.05, abs=1e-4)
    assert clear["gap_mesh_mm"] == pytest.approx(0.05, abs=2 * 0.002 + 1e-4)
    # A coincident curved wall's chords make no phantom interference.
    assert bench("clearance", "plate.step", "pin-exact.step").verdict == "TOUCHING"
    # (5.1² - 5.05²)π × 8 mm of plate.
    tight = bench("clearance", "plate.step", "pin-tight.step")
    assert tight.verdict == "INTERFERE"
    assert only_pair(tight)["overlap_occt_common_mm3"] == pytest.approx(12.755, abs=0.01)


def test_clearance_holds_a_stated_gap(bench: Any) -> None:
    assert bench("clearance", "plate.step", "pin.step", "--min-gap", "0.04").verdict == "CLEAR"
    answer = bench("clearance", "plate.step", "pin.step", "--min-gap", "0.1")
    assert answer.verdict == "TOO CLOSE" and answer.code == 1


def test_clearance_of_a_file_of_several_solids_reads_each_pair(bench: Any) -> None:
    answer = bench("clearance", "speck.step")
    assert len(answer.numbers["pairs"]) == 1
    assert only_pair(answer)["gap_occt_mm"] == pytest.approx(10.0, abs=1e-3)


def test_clearance_of_one_solid_is_no_answer(bench: Any) -> None:
    assert bench("clearance", "block.step").verdict == "NO ANSWER"


@pytest.mark.parametrize(
    ("other", "verdict", "overlap", "gap"),
    [("cube-gap-0p1.stl", "CLEAR", 0.0, 0.1), ("cube-overlap-1.stl", "INTERFERE", 100.0, 0.0)],
)
def test_clearance_of_meshes_has_its_own_second_method(
    bench: Any, other: str, verdict: str, overlap: float, gap: float
) -> None:
    answer = bench("clearance", "cube.stl", other)
    pair = only_pair(answer)
    assert answer.verdict == verdict
    assert pair["overlap_sections_mm3"] == pytest.approx(overlap, abs=0.5)
    assert pair["gap_sampled_mm"] == pytest.approx(gap, abs=0.5)
    assert "sections" in answer.text


# A pocket that missed the body: "feature valid"


def test_a_pocket_that_missed_the_body_is_caught_by_volume(bench: Any) -> None:
    answer = bench("readback", "block.step", "block-missed.step")
    assert answer.verdict == "NO CHANGE" and answer.code == 1
    assert answer.numbers["change_mm3"] == pytest.approx(0.0, abs=1e-3)


def test_a_pocket_that_missed_the_body_is_caught_by_rays(bench: Any) -> None:
    answer = bench("rays", "block-missed.step", "--centre", "30,20,16", "--d", "22")
    assert answer.verdict == "FAIL"
    assert "in material" in answer.text


def test_a_pocket_that_missed_reads_the_cutter_outside(bench: Any) -> None:
    answer = bench("readback", "block.step", "block-missed.step", "--cutter", "cutter-away.step")
    assert answer.code == 1
    assert answer.numbers["cutter_in_body_share"] == 0


def test_a_pocket_cut_well_passes_with_the_right_volume(bench: Any) -> None:
    answer = bench(
        "readback",
        "block.step",
        "block-seat.step",
        "--cutter",
        "cutter.step",
        "--min-share",
        "0.99",
    )
    assert answer.verdict == "OK", answer.text
    # π × 11² × 7.
    assert answer.numbers["change_mm3"] == pytest.approx(-2660.93, abs=1.0)
    assert answer.numbers["cutter_in_body_share"] == pytest.approx(1.0, abs=1e-3)


def test_a_small_cut_in_a_large_part_isnt_read_as_nothing(bench: Any) -> None:
    answer = bench("readback", "block.step", "block-nick.step")
    assert answer.verdict == "OK", answer.text
    assert answer.numbers["change_mm3"] == pytest.approx(-1.0, abs=1e-3)


def test_an_expected_change_is_held_to(bench: Any) -> None:
    good = bench("readback", "block.step", "block-nick.step", "--expect-delta", "-1")
    assert good.verdict == "OK"
    bad = bench("readback", "block.step", "block-nick.step", "--expect-delta", "-2")
    assert bad.verdict == "FAIL"


# A bearing seat mostly in mid-air: no error, watertight, one body


def test_a_seat_in_mid_air_is_caught_by_rays(bench: Any) -> None:
    answer = bench("rays", "block-seat-air.step", "--centre", "60,20,16", "--d", "22")
    level = answer.numbers["levels"][0]
    assert answer.verdict == "FAIL", answer.text
    assert level["missed"] == pytest.approx(360, abs=2), "half of its 720 rays hit nothing"
    assert level["closed_loop_around_centre"] is False


def test_a_seat_in_mid_air_looks_fine_to_the_things_that_said_so(bench: Any) -> None:
    """The plant is the real failure: the tools' own word on it is all good."""
    answer = bench("info", "block-seat-air.step")
    assert answer.verdict == "OK"
    assert answer.numbers["watertight"] is True
    assert answer.numbers["valid"] is True
    assert answer.numbers["bodies_mesh"] == 1


def test_a_seat_in_mid_air_is_caught_by_the_cutter_share(bench: Any) -> None:
    answer = bench(
        "readback",
        "block.step",
        "block-seat-air.step",
        "--cutter",
        "cutter-air.step",
        "--min-share",
        "0.99",
    )
    assert answer.verdict == "FAIL"
    assert answer.numbers["cutter_in_body_share"] == pytest.approx(0.5, abs=1e-3)


def test_rays_measure_a_good_seat_in_mm(bench: Any) -> None:
    """In mm: Manifold's own `distance` is a fraction of the ray, which read as 0.147 mm."""
    answer = bench("rays", "block-seat.step", "--centre", "30,20,20", "--d", "22", "--depth", "-7")
    assert answer.verdict == "OK", answer.text
    level = answer.numbers["levels"][1]
    assert level["missed"] == 0
    assert level["across_mm"]["mean"] == pytest.approx(22.0, abs=0.01)
    assert level["section_fit_d_mm"] == pytest.approx(22.0, abs=0.01)
    # The block's y walls are 20 mm from its centre, and the seat's radius is 11.
    assert level["wall_beyond_min_mm"] == pytest.approx(9.0, abs=0.01)
    assert answer.numbers["floor_mm"]["min"] == pytest.approx(7.0, abs=0.01)


def test_rays_catch_the_wrong_size_by_both_methods(bench: Any) -> None:
    answer = bench("rays", "block-seat-wide.step", "--centre", "30,20,16", "--d", "22")
    assert answer.verdict == "FAIL", answer.text
    assert answer.numbers["levels"][0]["section_fit_d_mm"] == pytest.approx(23.0, abs=0.01)


def test_rays_catch_the_wrong_depth(bench: Any) -> None:
    answer = bench("rays", "block-seat.step", "--centre", "30,20,20", "--d", "22", "--depth", "-9")
    assert answer.verdict == "FAIL"
    assert "floor" in answer.text


def test_rays_refuse_a_height_on_a_level_face(bench: Any) -> None:
    answer = bench("rays", "block-seat.step", "--centre", "30,20,20", "--d", "22")
    assert answer.verdict == "NO ANSWER"
    assert "level face" in answer.text


def test_rays_work_along_any_axis(bench: Any) -> None:
    answer = bench(
        "rays",
        "block-bore-x.step",
        "--centre",
        "0,20,10",
        "--axis",
        "x",
        "--d",
        "10",
        "--depth",
        "10",
    )
    assert answer.verdict == "OK", answer.text
    assert answer.numbers["levels"][0]["across_mm"]["mean"] == pytest.approx(10.0, abs=0.01)


# Mesh repair that kept 5% of the volume: "watertight"


def test_a_repair_that_kept_5_percent_is_caught(bench: Any) -> None:
    answer = bench("readback", "form.stl", "form-repaired.stl", "--expect-delta", "0")
    assert answer.verdict == "FAIL"
    assert answer.numbers["change_pct"] == pytest.approx(-95.0, abs=0.1)


def test_a_repair_that_kept_5_percent_is_caught_with_nothing_said(bench: Any) -> None:
    assert bench("readback", "form.stl", "form-repaired.stl").verdict == "FAIL"


def test_it_was_watertight_all_the_same(bench: Any) -> None:
    answer = bench("info", "form-repaired.stl")
    assert answer.verdict == "OK" and answer.numbers["watertight"] is True


def test_an_unchanged_repair_passes(bench: Any) -> None:
    assert bench("readback", "form.stl", "form.stl", "--expect-delta", "0").verdict == "OK"


# Thin shelled surface: CAD volume swung, even negative


def test_a_thin_shell_with_a_plain_cad_volume_gets_no_answer(bench: Any) -> None:
    """OCCT calls it valid and gives the solid sphere's volume. Its shell holds about 100 mm³."""
    answer = bench("info", "sphere-shell.step")
    assert answer.verdict == "NO ANSWER" and answer.code == 2
    assert "valid True" in answer.text
    assert "isn't closed" in answer.text


def test_an_inside_out_mesh_isnt_given_a_volume(bench: Any) -> None:
    answer = bench("info", "form-inverted.stl")
    assert answer.verdict == "DISAGREE"
    assert "inside out" in answer.text


def test_an_open_mesh_isnt_given_a_volume(bench: Any) -> None:
    answer = bench("info", "form-holed.stl")
    assert answer.verdict == "NO ANSWER"
    assert answer.numbers["watertight"] is False


# A plain STL as it's given: its second volume, stacked between level faces
# (mqucifer/print-shop#144)


def test_a_plain_watertight_tray_reads_one_volume_by_the_mesh_and_by_sections(bench: Any) -> None:
    """In an eval a given channel letter, watertight and one body, read 60135.386 mm³ by the mesh
    and 59683.300 by sections, 0.75% apart: `DISAGREE`, so every need on `info` or `readback` for
    a part cut from it failed. Its floor's top lay inside one of the sections' steps, which read
    the walls' area where some of it was still floor. Here a tray made like it (`given/tray.stl`),
    its floor's top 0.047 mm into a step: main read 11076.130 by sections against 11171.269,
    0.85%. Stacked between level faces, the sections read the mesh's own figure."""
    answer = bench("info", "given/tray.stl")
    assert answer.verdict == "OK" and answer.code == 0, answer.text
    assert answer.numbers["watertight"] is True and answer.numbers["bodies_mesh"] == 1
    mesh = answer.numbers["volume_mesh_mm3"]
    # The exact shape's 11171.55, short by the chords on its curved walls.
    assert mesh == pytest.approx(11171.55, abs=0.5)
    said = re.search(r"second check: volume by sections: ([\d.]+) mm³, 128 sections stacked "
                     r"between its level faces, within 0\.5% of the mesh's \(([\d.]+) mm³\)",
                     answer.text)  # fmt: skip
    assert said, answer.text
    # Upright walls between level faces: the stack is exact, far inside its 0.5%.
    assert float(said.group(1)) == pytest.approx(mesh, abs=0.01)
    assert float(said.group(2)) == pytest.approx(0.005 * mesh, abs=0.01)
    same = bench("readback", "given/tray.stl", "given/tray.stl", "--expect-delta", "0")
    assert same.verdict == "OK", same.text
    # A slope between level faces is still read by its steps, as before: a sphere has none.
    form = bench("info", "form.stl")
    assert form.verdict == "OK", form.text


def test_a_mesh_that_crosses_itself_still_reads_two_volumes(bench: Any) -> None:
    """Two cubes in one mesh, one into the other (`given/crossing.stl`): watertight, and the
    mesh's own arithmetic counts their shared 350 mm³ twice. The sections read the material,
    1650 mm³, exactly now, and it's `DISAGREE` still."""
    answer = bench("info", "given/crossing.stl")
    assert answer.verdict == "DISAGREE" and answer.code == 2, answer.text
    assert answer.numbers["watertight"] is True
    assert "2000.000 mm³ by the mesh and 1650.000 mm³ by sections" in answer.text, answer.text
    cut = bench("readback", "given/tray.stl", "given/crossing.stl")
    assert cut.verdict == "DISAGREE", cut.text


# Panes from openings


def test_panes_from_openings_measure_their_fit_two_ways(bench: Any) -> None:
    answer = bench(
        "panes", "frame.step", "--pocket-z", "2", "--lip-z", "3.5", "--clearance", "0.1",
        "--pane-thickness", "2",
    )  # fmt: skip
    assert answer.verdict == "OK", answer.text
    panes = answer.numbers["panes"]
    assert len(panes) == 3
    assert panes[0]["pane_mm2"] == pytest.approx(39.8 * 39.8, abs=0.01)
    assert panes[1]["pane_mm2"] == pytest.approx(29.8 * 29.8, abs=0.01)
    for pane in panes:
        assert pane["gap_2d_mm"] == pytest.approx(0.1, abs=1e-3)
        assert pane["gap_3d_mm"] == pytest.approx(0.1, abs=1e-3)
        assert pane["overlap_3d_mm3"] == pytest.approx(0.0, abs=1e-3)


def test_the_clearance_is_a_parameter(bench: Any) -> None:
    answer = bench("panes", "frame.step", "--pocket-z", "2", "--clearance", "0.25")
    pane = answer.numbers["panes"][0]
    assert pane["pane_mm2"] == pytest.approx(39.5 * 39.5, abs=0.01)
    assert pane["gap_3d_mm"] == pytest.approx(0.25, abs=1e-3)


def test_panes_are_written_as_files_of_the_right_size(bench: Any) -> None:
    bench("panes", "frame.step", "--pocket-z", "2", "--clearance", "0.1", "--pane-thickness", "2")
    stl = bench("info", "panes/frame/pane-1.stl")
    assert stl.numbers["volume_mesh_mm3"] == pytest.approx(39.8 * 39.8 * 2, abs=0.1)
    step = bench("info", "panes/frame/pane-1.step")
    assert step.numbers["volume_mesh_mm3"] == pytest.approx(39.8 * 39.8 * 2, abs=0.1)


def test_a_written_pane_fits_its_frame_by_the_clearance_command(bench: Any) -> None:
    """A third way round: the pane's file, read back and measured against the frame's. It rests
    on the pocket's floor, so it touches, and doesn't overlap."""
    bench("panes", "frame.step", "--pocket-z", "2", "--clearance", "0.1", "--pane-thickness", "2")
    answer = bench("clearance", "frame.step", "panes/frame/pane-1.step")
    pair = only_pair(answer)
    assert answer.verdict == "TOUCHING", answer.text
    assert pair["overlap_occt_common_mm3"] == pytest.approx(0.0, abs=1e-3)


def test_a_pane_that_fits_its_section_and_not_its_pocket_is_caught(bench: Any) -> None:
    """Drafted walls: clear at the height it's read, into the wall lower down."""
    answer = bench("panes", "frame-draft.step", "--pocket-z", "2", "--clearance", "0.1")
    pane = answer.numbers["panes"][0]
    assert pane["gap_2d_mm"] == pytest.approx(0.1, abs=1e-3), "the section alone looks right"
    assert answer.verdict == "FAIL", answer.text
    assert pane["overlap_3d_mm3"] > 1


def test_too_small_a_pane_is_caught(bench: Any) -> None:
    answer = bench("panes", "frame-small.step", "--pocket-z", "2", "--clearance", "0.1")
    assert answer.verdict == "FAIL"
    assert "too small" in answer.text
    assert [bool(p.get("too_small")) for p in answer.numbers["panes"]] == [False, True]


def test_edge_with_no_lip_is_measured_two_ways_and_reported_not_judged(bench: Any) -> None:
    answer = bench("panes", "frame.step", "--pocket-z", "2", "--lip-z", "3.5", "--clearance", "0.1")
    assert answer.verdict == "OK"
    panes = answer.numbers["panes"]
    assert panes[1]["no_lip_mm"] == pytest.approx(26.0, abs=0.1)
    assert panes[1]["no_lip_rays_mm"] == pytest.approx(26.0, abs=0.75)
    assert panes[0]["no_lip_mm"] == pytest.approx(0.0, abs=0.01)
    assert panes[0]["no_lip_rays_mm"] == pytest.approx(0.0, abs=0.01)
    assert "may be deliberate" in answer.text


def test_a_plain_hole_isnt_given_a_pane(bench: Any) -> None:
    answer = bench("panes", "frame.step", "--pocket-z", "2", "--lip-z", "3.5", "--clearance", "0.1")
    assert answer.numbers["plain_holes"][0]["mm2"] == pytest.approx(16.0, abs=0.01)
    assert "plain hole" in answer.text


def test_panes_read_a_mesh_as_they_read_a_step(bench: Any) -> None:
    answer = bench("panes", "frame.stl", "--pocket-z", "2", "--lip-z", "3.5", "--clearance", "0.1")
    assert answer.verdict == "OK", answer.text
    assert "triangles cut one by one" in answer.text
    assert answer.numbers["panes"][0]["pane_mm2"] == pytest.approx(39.8 * 39.8, abs=0.01)


def test_a_height_on_a_level_face_is_refused(bench: Any) -> None:
    answer = bench("panes", "frame.step", "--pocket-z", "3", "--clearance", "0.1")
    assert answer.verdict == "NO ANSWER"
    assert "level face" in answer.text


@pytest.mark.parametrize("command", ["capture", "pause"])
def test_a_height_on_a_level_face_is_refused_with_the_pockets_middle(
    bench: Any, command: str
) -> None:
    """On `cup-1` the model and the operator both gave the pocket's floor. The refusal says the
    middle either side, and how many openings each has: the pocket runs from 1 to 3."""
    answer = bench(
        command,
        "frame.step",
        "--pocket-z",
        "1",
        "--pane-thickness",
        "2",
        *(("--clearance", "0.1") if command == "capture" else ()),
    )
    assert answer.verdict == "NO ANSWER"
    assert "above it, z=2 is midway between the faces at 1 and 3 (4 opening(s) there)" in (
        answer.text
    )
    assert "below it, z=0.5 is midway between the faces at 0 and 1" in answer.text


def test_panes_from_an_opening_with_an_island_have_a_hole_round_it(bench: Any) -> None:
    """A 60 by 40 mm opening less a 20 by 16 mm island, at 0.1 mm of play: 59.8 x 39.8 less
    20.2 x 16.2, by arithmetic. The window over it is split by the island's lip and two bridges."""
    answer = bench(
        "panes",
        "island/frame-island.step",
        "--pocket-z",
        "2",
        "--lip-z",
        "3.5",
        "--clearance",
        "0.1",
    )
    assert answer.verdict == "OK", answer.text
    assert "opening 1 has 1 island(s) of frame inside it" in answer.text
    pane = answer.numbers["panes"][0]
    assert pane["holes"] == 1
    assert pane["pane_mm2"] == pytest.approx(59.8 * 39.8 - 20.2 * 16.2, abs=0.01)
    assert pane["gap_3d_mm"] == pytest.approx(0.1, abs=0.005)
    assert pane["overlap_3d_mm3"] == pytest.approx(0.0, abs=1e-3)
    assert pane["window_mm2"] == pytest.approx(56 * 36 - 24 * 20 - 2 * 8 * 2, abs=0.01)
    assert pane["no_lip_mm"] == 0 and pane["no_lip_rays_mm"] == 0
    assert any(f.endswith("pane-1.step") for f in answer.record["files"]), "with its hole"


# Capture: held by the frame's shape, on both faces, with nothing depending on a bond


def capture(bench: Any, frame: str, *more: str, thick: str = "2") -> Answer:
    answer: Answer = bench(
        "capture", frame, "--pocket-z", "2", "--clearance", "0.1", "--pane-thickness", thick, *more
    )
    return answer


def test_a_pane_held_on_both_faces_says_by_how_much_two_ways(bench: Any) -> None:
    """A 39.8 mm pane under a 36 mm window, each way: (39.8 - 36) / 2 of lip, by arithmetic."""
    answer = capture(bench, "held.step")
    assert answer.verdict == "OK", answer.text
    pane = answer.numbers["panes"][0]
    for face in (pane["up"], pane["down"]):
        assert face["least_lip_mm"] == pytest.approx(1.9, abs=1e-3)
        assert face["rays"]["least_lip_mm"] == pytest.approx(1.9, abs=0.03)
        assert face["least_lip_with_play_mm"] == pytest.approx(1.8, abs=1e-3)
        assert face["window_mm2"] == pytest.approx(36 * 36, abs=0.1)
        assert face["lip_thick_mm"] == pytest.approx(1.0, abs=1e-3)
        assert face["lip_thick_sections_mm"] == pytest.approx(1.0, abs=2e-3)
        assert face["passes_at_shifts"] == face["passes_3d_at_shifts"] == 0
        assert face["least_in_path_mm3"] > 0
    assert answer.numbers["least_lip_mm"] == pytest.approx(1.9, abs=1e-3)
    assert pane["overlap_3d_mm3"] == pytest.approx(0.0, abs=1e-3)
    assert "over" not in pane["up"] and "over" not in pane["down"], "held: nothing to say why"
    assert "Over it" not in answer.text and "Under it" not in answer.text


def test_nothing_in_a_capture_answer_rests_on_a_bond(bench: Any) -> None:
    text = capture(bench, "held.step").text
    assert "nothing here reads a material or counts on a bond" in text
    assert "adhesi" not in text.lower()


@pytest.mark.parametrize(
    ("frame", "thick", "way", "face"),
    [("frame-open.step", "2", "upward", "up"), ("frame-bed.step", "2.8", "downward", "down")],
)
def test_a_pane_with_nothing_over_one_face_comes_out_that_way(
    bench: Any, frame: str, thick: str, way: str, face: str
) -> None:
    answer = capture(bench, frame, thick=thick)
    assert answer.verdict == "FAIL", answer.text
    assert f"comes out {way}" in answer.text
    read = answer.numbers["panes"][0][face]
    assert read["passes_at_shifts"] == read["shifts_read"], "at every place its play lets it sit"
    assert read["passes_3d_at_shifts"] == read["shifts_read"], "and as a solid"
    assert read["no_lip_mm"] == pytest.approx(159.2, abs=1)
    # Why: no frame beyond that face at all, with the heights it read.
    assert read["over"]["heights_read"] == 0
    side, end = ("top", "top") if face == "up" else ("floor", "bottom")
    assert f"nothing {'above' if face == 'up' else 'below'} the pane's {side}" in answer.text
    assert f"its {end} is z={read['over']['frame_end_z']:g}" in answer.text


def test_a_lip_narrower_than_the_play_lets_the_pane_through(bench: Any) -> None:
    """A 0.05 mm lip in the pocket, and 0.1 mm of play: a section of the pocket would say it's
    there, and the pane is smaller than the window."""
    answer = capture(bench, "held-through.step")
    assert answer.verdict == "FAIL", answer.text
    assert "comes out upward" in answer.text
    assert answer.numbers["panes"][0]["up"]["passes_3d_at_shifts"] >= 1


def test_a_pane_that_only_passes_once_its_play_has_moved_it_comes_out(bench: Any) -> None:
    answer = capture(bench, "held-shifted.step")
    assert answer.verdict == "FAIL", answer.text
    read = answer.numbers["panes"][0]["up"]
    assert 0 < read["passes_at_shifts"] < read["shifts_read"], "centred, it's held"
    assert 0 < read["passes_3d_at_shifts"] < read["shifts_read"], "by the second method too"
    assert read["least_in_path_mm3"] == pytest.approx(0.0, abs=0.5)
    # Why, edge by edge: 0.1 mm of lip on the left, the pocket's own outline top and bottom, and
    # 0.5 mm wider than the pocket on the right.
    said = {s["what"]: s for s in read["over"]["stretches"] if s["spots"] > 1}
    assert said["thin"]["least_mm"] == pytest.approx(0.1, abs=1e-3)
    assert said["pocket"]["edge_mm"] == pytest.approx(39.8, abs=1)
    assert said["wider"]["beyond_wall_mm"] == pytest.approx(0.5, abs=1e-3)
    assert all(s["rays"]["what"] == s["what"] for s in said.values())


def test_a_pocket_cut_on_through_its_top_face_is_said_to_be_why(bench: Any) -> None:
    """`eval-tip-1`: the pocket's cut ran from its floor through the top face, and `capture` said
    only that the pane comes out. Its hole over the pane is the pocket's outline, all round."""
    answer = capture(bench, "held-pocket-through.step")
    assert answer.verdict == "FAIL", answer.text
    assert "comes out upward" in answer.text
    assert "the frame read from z=3 to its top at z=4: all round its edge, 159.2 mm" in answer.text
    assert "the hole is as wide as the pocket" in answer.text
    assert "the pocket's cut may run through the top face" in answer.text
    pane = answer.numbers["panes"][0]
    (stretch,) = pane["up"]["over"]["stretches"]
    assert stretch["what"] == "pocket" and stretch["whole_ring"]
    assert stretch["least_mm"] == pytest.approx(0.1, abs=1e-3), "out to the pocket's wall"
    assert stretch["rays"]["what"] == "pocket"
    assert stretch["rays"]["mm"] == pytest.approx(0.1, abs=0.01)
    assert "over" not in pane["down"], "held below"


def test_a_top_opening_wider_than_the_pocket_on_one_side_says_which_and_by_how_much(
    bench: Any,
) -> None:
    """2 mm wider than the pocket on the right, and a 0.2 mm lip over the pane on the others."""
    answer = capture(bench, "held-wide-side.step")
    assert answer.verdict == "FAIL", answer.text
    assert "the hole is 2 mm wider than the pocket, so the frame starts 2.1 mm out" in answer.text
    assert "the frame covers it by only 0.2 to 0.283 mm, where 0.5 is needed" in answer.text, (
        "0.2 along each edge, and 0.2 times the square root of 2 square to a corner"
    )
    said = {s["what"]: s for s in answer.numbers["panes"][0]["up"]["over"]["stretches"]}
    wider = said["wider"]
    assert wider["edge_mm"] == pytest.approx(39.8, abs=1)
    assert wider["middle"][0] == pytest.approx(19.9, abs=1e-3), "on the right-hand edge"
    assert wider["beyond_wall_mm"] == pytest.approx(2.0, abs=1e-3)
    assert wider["rays"]["what"] == "wider"
    assert wider["rays"]["mm"] == pytest.approx(2.1, abs=0.01)
    assert said["thin"]["edge_mm"] == pytest.approx(119.4, abs=1)


def test_a_lip_along_one_side_only_lets_it_swing_out(bench: Any) -> None:
    answer = capture(bench, "held-hinge.step")
    assert answer.verdict == "FAIL", answer.text
    assert "swing out upward" in answer.text
    read = answer.numbers["panes"][0]["up"]
    assert read["passes_at_shifts"] == 0, "it can't slide out"
    assert read["surrounds"] is False and read["rays"]["surrounds"] is False


def test_a_thin_stretch_of_lip_is_named_with_where_it_is(bench: Any) -> None:
    answer = capture(bench, "held-thin.step")
    assert answer.verdict == "FAIL", answer.text
    read = answer.numbers["panes"][0]["up"]
    assert read["least_lip_mm"] == pytest.approx(0.1, abs=1e-3)
    assert read["rays"]["least_lip_mm"] == pytest.approx(0.1, abs=0.03)
    assert read["thin_mm"] == pytest.approx(36, abs=2), "the one long edge"
    assert read["thin_at"][0] == pytest.approx(19.9, abs=0.01), "on the right-hand edge"
    assert answer.numbers["panes"][0]["down"]["thin_mm"] == 0
    # The same frame with a smaller limit holds.
    assert capture(bench, "held-thin.step", "--min-lip", "0").verdict == "OK"


def test_a_lip_thinner_than_a_layer_is_caught(bench: Any) -> None:
    answer = capture(bench, "held-thin-lip.step")
    assert answer.verdict == "FAIL", answer.text
    read = answer.numbers["panes"][0]["up"]
    assert read["lip_thick_mm"] == pytest.approx(0.1, abs=1e-3)
    assert read["air_mm"] == pytest.approx(0.9, abs=1e-3), "the pocket's taller than the pane"


def test_a_lip_that_stops_part_way_round_is_reported_and_its_end_isnt_thin(bench: Any) -> None:
    """26 mm of edge with no lip, and the rest of it goes round: held, and said so."""
    answer = capture(bench, "frame.step")
    assert answer.verdict == "OK", answer.text
    open_edge = answer.numbers["panes"][1]["up"]
    assert open_edge["no_lip_mm"] == pytest.approx(26.0, abs=1)
    assert open_edge["rays"]["no_lip_mm"] == pytest.approx(26.0, abs=1)
    assert open_edge["least_lip_mm"] == pytest.approx(1.9, abs=1e-3), "not the lip's falling end"
    assert open_edge["thin_mm"] == 0 and open_edge["surrounds"] is True
    assert "may be deliberate" in answer.text


def test_a_plain_hole_isnt_read_as_a_pane(bench: Any) -> None:
    answer = capture(bench, "frame.step")
    assert len(answer.numbers["panes"]) == 3
    assert answer.numbers["plain_holes"][0]["mm2"] == pytest.approx(16.0, abs=0.01)


def test_a_sloped_lip_is_read_at_its_narrowest_opening(bench: Any) -> None:
    """Sloped back at 45 degrees, from 40 mm at the ceiling to 38 at the top: its section at any
    one height would read a lip of its own, and what holds the pane is the narrowest."""
    answer = capture(bench, "held-sloped.step")
    assert answer.verdict == "OK", answer.text
    read = answer.numbers["panes"][0]["up"]
    assert read["least_lip_mm"] == pytest.approx(0.9, abs=1e-3)
    assert read["rays"]["least_lip_mm"] == pytest.approx(0.9, abs=0.03)


@pytest.mark.parametrize("frame", ["held-round.step", "held-round.stl"])
def test_a_round_pane_reads_the_same_from_a_step_and_a_mesh(bench: Any, frame: str) -> None:
    answer = capture(bench, frame)
    assert answer.verdict == "OK", answer.text
    assert answer.numbers["least_lip_mm"] == pytest.approx(1.9, abs=2e-3)
    read = answer.numbers["panes"][0]["down"]
    assert read["window_mm2"] == pytest.approx(3.14159265 * 18**2, abs=0.5), "less a mesh's chords"


def test_a_pane_too_thick_for_its_pocket_is_in_the_frame(bench: Any) -> None:
    answer = capture(bench, "held.step", thick="2.5")
    assert answer.verdict == "FAIL", answer.text
    assert "too thick" in answer.text
    assert answer.numbers["panes"][0]["overlap_3d_mm3"] > 100


def test_a_pane_whose_height_misses_the_pocket_is_told_so(bench: Any) -> None:
    answer = capture(bench, "held.step", "--pane-floor-z", "2.5")
    assert answer.verdict == "FAIL", answer.text
    assert "misses --pocket-z" in answer.text
    # Where its underside came from, so it isn't taken for the bench moving the pane
    # (mqucifer/print-shop#77, `eval-unnamed-2`).
    assert "its underside is z=2.5, where --pane-floor-z puts it" in answer.text
    read = capture(bench, "held.step")
    assert "is read with its underside at z=" in read.text and "the pocket's floor" in read.text
    assert "its rim above, faces facing down at z=" in read.text, read.text


def test_a_pane_count_a_need_asks_for_is_held(bench: Any) -> None:
    """4 panes read against 5 files exited 0: a hole had joined two openings."""
    answer = capture(bench, "held.step", "--panes", "1")
    assert answer.verdict == "OK", answer.text
    wrong = capture(bench, "held.step", "--panes", "2")
    assert wrong.verdict == "FAIL" and wrong.code == 1
    assert "1 pane(s) read, and 2 were asked for" in wrong.text


def test_capture_on_no_opening_is_no_answer(bench: Any) -> None:
    answer = bench(
        "capture", "cube.step", "--pocket-z", "5", "--clearance", "0.1", "--pane-thickness", "2"
    )
    assert answer.verdict == "NO ANSWER", answer.text


def test_capture_says_so_when_its_two_methods_differ(bench: Any) -> None:
    done = host.run(["planted_capture.py"], bench.work, python=True)
    assert done.returncode == 0, done.stderr
    found = json.loads(done.stdout)
    assert found["alike"] is None
    assert "by rays" in found["rays_thinner"]
    assert "no lip" in found["rays_more_open"]
    assert "goes round" in found["surrounds"]
    assert "sections only" in found["rays_none"]
    assert found["rays_wider_is_natural"] is None
    assert found["ramp"] == {"least": 1.9, "thin": 0.0}
    assert found["slant"] == {"least": 1.9, "thin": 0.0}
    assert found["taper"]["thin"] > 2, "a lip that tapers a long way is thin, not its end"
    assert found["taper"]["least"] < 0.3
    assert found["over_alike"] is None
    assert "the sections read pocket and rays wider" in found["over_kind"]
    assert "the sections read 2.1 mm and rays 1.6" in found["over_figure"]
    assert found["over_lip_wider_by_rays"] is None, "beside a corner, as for the lip"
    assert "a 0.2 mm lip and rays 0.1" in found["over_lip_narrower_by_rays"]


# An island of frame inside an opening: a pane with holes (`cup-1`)


def test_a_pane_with_a_hole_round_an_island_is_held_and_read_two_ways(bench: Any) -> None:
    """Read as one solid pane, it was "in the frame by 253 mm³: too thick for its pocket", the
    island's volume. Every lip is 1.9 mm with 0.1 mm of play, round the island's too."""
    answer = capture(bench, "island/frame-island.step", "--panes", "2")
    assert answer.verdict == "OK", answer.text
    assert "opening 1 has 1 island(s) of frame inside it" in answer.text
    assert "its pane is read with a hole round each" in answer.text
    pane = answer.numbers["panes"][0]
    assert pane["holes"] == 1
    assert pane["overlap_3d_mm3"] == pytest.approx(0.0, abs=1e-3)
    assert pane["pane_mm2"] == pytest.approx(59.8 * 39.8 - 20.2 * 16.2, abs=0.01)
    for face in (pane["up"], pane["down"]):
        assert face["least_lip_mm"] == pytest.approx(1.9, abs=1e-3)
        assert face["rays"]["least_lip_mm"] == pytest.approx(1.9, abs=0.03)
        assert face["no_lip_mm"] == 0 and face["rays"]["no_lip_mm"] == 0
        assert face["passes_at_shifts"] == face["passes_3d_at_shifts"] == 0
        assert face["surrounds"] and face["rays"]["surrounds"]


def test_each_pane_says_where_it_is_and_which_file_it_is(bench: Any) -> None:
    """The bench numbers the larger opening first, so its pane 1 is `pane_2.step`: said with its
    centre and size, and matched by outline and by a point inside it."""
    answer = capture(bench, "island/frame-island.step")
    one, two = answer.numbers["panes"]
    assert one["file"] == "pane_2.step" and two["file"] == "pane_1.step"
    assert one["file_share"] == pytest.approx(1.0, abs=1e-3) and one["file_holds_point"]
    assert one["centre"] == [0.0, 0.0] and one["size_mm"] == [59.8, 39.8]
    assert two["size_mm"] == [15.8, 11.8]
    assert "pane 1 (at 0,0, 59.8 x 39.8 mm, 1 hole(s), pane_2.step)" in answer.text
    assert "pane numbers are the bench's own" in answer.text


def test_panes_whose_files_have_another_play_are_named(bench: Any) -> None:
    """One `--clearance` for two plays (`eval-choice-1`): the pane whose own file has 1.5 mm of
    play, by arithmetic, is named though it doesn't match at 0.1, and the reply says one run can't
    judge them all. At 1.5 the other is named."""
    answer = capture(bench, "plays/frame.step")
    differ = answer.numbers["plays_differ"]
    assert [(d["pane"], d["file"]) for d in differ] == [("2", "pane_2.step")], answer.text
    assert differ[0]["play_mm"] == pytest.approx(1.5, abs=0.005)
    assert differ[0]["by_points_mm"] == pytest.approx(1.5, abs=0.005)
    rows = {row["pane"]: row for row in answer.numbers["panes"]}
    assert rows["1"]["file"] == rows["1"]["play_file"] == "pane_1.step"
    assert rows["1"]["file_play_mm"] == pytest.approx(0.1, abs=0.005)
    assert rows["2"]["file"] is None and rows["2"]["play_file"] == "pane_2.step"
    assert "pane 2 (pane_2.step) has 1.5 mm" in answer.text
    said = "One run can't judge panes of different plays: run capture again at --clearance 1.5"
    assert said in answer.text
    assert answer.verdict != "DISAGREE", "a reading, which judges nothing"
    other = capture(bench, "plays/frame.step", "--clearance", "1.5")
    assert [d["file"] for d in other.numbers["plays_differ"]] == ["pane_1.step"], other.text


def test_info_reads_a_curve_stored_as_flat_strips_and_the_files_size(bench: Any) -> None:
    """Not a failure: a reading of what bloats a file (mqucifer/print-shop#54)."""
    faceted = bench("info", "ring-faceted.step")
    curved = bench("info", "ring-curved.step")
    assert faceted.verdict == curved.verdict == "OK", faceted.text + curved.text
    assert faceted.numbers["flat_faces"] == 770 and faceted.numbers["small_flat_faces"] == 768
    assert faceted.numbers["strip_runs"] == [384, 384] and faceted.numbers["strip_faces"] == 768
    assert "flat faces under 1 mm by points along their edges: 768" in faceted.text
    assert "2 runs of strips (the longest 384 faces), 768 of 768 flat face(s)" in faceted.text
    assert curved.numbers["flat_faces"] == 2 and curved.numbers["small_flat_faces"] == 0
    assert curved.numbers["strip_runs"] == [] and curved.numbers["strip_faces"] == 0
    assert faceted.numbers["file_kb"] > 100 * curved.numbers["file_kb"]
    assert "flat strips" not in curved.text


def test_info_tells_a_polygon_s_strips_from_narrow_flat_faces(bench: Any) -> None:
    """mqucifer/print-shop#85. A circle drawn as 48 points through `polyline` is one run of 48
    strips, each 0.654 mm wide and turning 7.5° to the next. A lid of boxes, one circle and
    fillets, with four 0.6 mm clip beams in slots and feet, has narrow flat faces and no strips,
    by both readings."""
    circle = bench("info", "strips/circle48.step")
    assert circle.verdict == "OK", circle.text
    assert circle.numbers["strip_runs"] == [48] and circle.numbers["strip_faces"] == 48
    assert "1 run of strips (the longest 48 faces)" in circle.text
    assert "by the same points, 1 run of strips (the longest 48 faces) [48]" in circle.text
    beams = bench("info", "strips/beams.step")
    assert beams.verdict == "OK", beams.text
    assert beams.numbers["small_flat_faces"] >= 16, "the beams' and feet's narrow sides"
    assert beams.numbers["strip_runs"] == [] and beams.numbers["strip_faces"] == 0
    assert "narrow flat faces only, no strips" in beams.text
    assert "by the same points, no strips" in beams.text
    assert "the two readings of strips differ" not in beams.text + circle.text
    assert "a curve stored as flat strips" not in beams.text


def test_the_standing_check_blocks_rings_and_a_polygon_and_passes_the_beams(bench: Any) -> None:
    """The check `done` runs on every part file (mqucifer/print-shop#59), counting runs of strips
    now (mqucifer/print-shop#85): rings drawn as polylines, and a circle of 48 points, still fail;
    the lid with clip beams, whose narrow faces failed it before, passes."""
    from print_shop.rounds import standing
    from print_shop.rounds.box import Box

    files = ["ring-faceted.step", "strips/circle48.step", "strips/beams.step", "ring-curved.step"]
    found = standing.curves(Box(bench.work), files, bench.work, bench.work / ".kept", {})
    assert [(one.passed, one.unsure) for one in found] == [
        (False, False),
        (False, False),
        (True, False),
        (True, False),
    ], [one.why for one in found]
    assert found[0].why.startswith("2 runs of strips (the longest 384 faces), 768 of 770")
    assert found[1].why.startswith("1 run of strips (the longest 48 faces), 48 of 50")
    assert found[2].why.endswith("narrow flat faces only, no strips"), found[2].why


def test_the_skills_new_code_runs_in_the_image(bench: Any) -> None:
    """Every Python block print-shop added to the skills that stands alone, run as the model
    would run it: each that builds with CadQuery, and since mqucifer/print-shop#61 each after
    `ADDED` that lays a figure out in Shapely. The stained-glass layout's own step-2 block uses
    the reader's cells, so it doesn't stand alone, and isn't here."""

    def found(name: str, after: bool) -> list[str]:
        text = (skills.SKILLS / name).read_text()
        part = text.split(skills.ADDED)[-1] if after else text
        return re.findall(r"```python\n(.*?)```", part, re.DOTALL)

    names = (
        "cadquery/SKILL.md",
        "cadquery/references/layout-to-arcs.md",
        "cadquery/references/errors.md",
        "designing-stained-glass/SKILL.md",
    )
    measured = ("cadquery/SKILL.md", "cadquery/references/errors.md")
    blocks = [b for n in names for b in found(n, n in measured) if "import cadquery" in b]
    blocks += [
        b
        for n in names
        if skills.ADDED in (skills.SKILLS / n).read_text()
        for b in found(n, True)
        if "import shapely" in b and "import cadquery" not in b
    ]
    # The U from pieces, curves from a layout, the errors' two, the stained-glass cells built as
    # curves, and its figure from pieces.
    assert len(blocks) == 6
    for k, block in enumerate(blocks):
        (bench.work / f"skill_block_{k}.py").write_text(block)
        ran = host.run([f"skill_block_{k}.py"], bench.work, python=True)
        assert ran.returncode == 0, f"block {k}:\n{block}\n{ran.stdout}{ran.stderr}"


def test_a_pane_no_file_matches_says_so(bench: Any) -> None:
    answer = capture(bench, "held.step")
    assert answer.numbers["panes"][0]["file"] is None
    assert "no file beside the frame is it" in answer.text


def test_an_island_too_near_the_edge_for_the_play_is_gone_round_open_and_said(bench: Any) -> None:
    """0.15 mm from the edge, with 0.1 mm of play each side: no pane passes between, so it wraps
    the island as a C, as `cup-1`'s first round did, and is held."""
    answer = capture(bench, "frame-island-open.step")
    assert answer.verdict == "OK", answer.text
    assert "goes round 1 of them open, not with a hole" in answer.text
    assert "0.150 mm from another edge at 29.85" in answer.text
    assert answer.numbers["panes"][0]["holes"] == 0


def test_an_island_a_pane_cant_go_round_is_named(bench: Any) -> None:
    """Within twice the play of the edge top and bottom: the pane comes apart in two, and the
    bench says so, by name, rather than read either piece."""
    answer = capture(bench, "frame-island-split.step")
    assert answer.verdict == "FAIL", answer.text
    assert "opening 1 (at 0.00,0.00, 60.00 x 40.00 mm) leaves 2 piece(s) of pane" in answer.text
    assert "it has 1 island(s) inside it" in answer.text


def test_frame_standing_in_a_panes_place_is_said_with_where(bench: Any) -> None:
    """A pane set below its pocket's floor meets the frame at the bottom only."""
    answer = capture(bench, "held.step", "--pane-floor-z", "0.5", thick="2")
    assert answer.verdict == "FAIL", answer.text
    assert "it's set below the pocket's floor" in answer.text
    assert answer.numbers["panes"][0]["overlap_at"][1][2] == pytest.approx(1.0, abs=0.02)


def test_the_pause_over_a_pane_with_a_hole_is_read_by_both_methods(bench: Any) -> None:
    """Sections read the hole round one point of the opening, which an island could stand on: on
    `cup-1` that was a ceiling mid-pocket, at layer 15 against 21 by the flat faces."""
    answer = bench(
        "pause",
        "island/frame-island.step",
        "--pocket-z",
        "2",
        "--pane-thickness",
        "1.8",
        "--min-room",
        "0.2",
    )
    assert answer.verdict == "OK", answer.text
    assert "opening 1 has 1 island(s) of frame inside it" in answer.text
    rows = answer.numbers["openings"]
    assert [r["islands"] for r in rows] == [1, 0]
    for row in rows:
        assert row["pause_after_layer"] == row["pause_after_layer_faces"] == 15
        assert row["room_over_pane_mm"] == pytest.approx(0.2, abs=1e-4)


def test_a_section_draws_the_island_inside_an_opening(bench: Any) -> None:
    """80 x 60 less the 60 x 40 opening, plus a 20 x 16 island less its 16 x 12 pocket."""
    answer = bench("render", "island/frame-island.step", "--views", "top", "--section", "2")
    assert answer.verdict == "OK", answer.text
    assert answer.numbers["sections"] == [{"z": 2.0, "pieces": 2, "islands": 1, "mm2": 2528.0}]
    assert "1 of them island(s) inside an opening, drawn: 128.0 mm²" in answer.text
    drawn = re.search(r"section z=2: 2528.0 mm² by the mesh, ([\d.]+) mm² by pixels", answer.text)
    assert drawn and float(drawn.group(1)) == pytest.approx(2528, rel=0.02)


def test_a_section_drawing_that_drops_an_island_is_caught_and_the_piece_named(bench: Any) -> None:
    done = host.run(["planted_section.py"], bench.work, python=True)
    assert done.returncode == 0, done.stderr
    found = json.loads(done.stdout)
    assert found["pieces"] == 2
    assert found["now"] == []
    assert found["old_way"] == ["a 128.0 mm² piece at -9.00,3.00"]


# The wall round a hole


def test_the_wall_round_a_hanging_hole_is_read_two_ways(bench: Any) -> None:
    """A 3 mm hole at y=121.5 in a rail from 117 to 125: 2.0 mm to the outside by arithmetic,
    3.0 to the window. `thin`'s thinnest flat was quoted for this on `cup-1`."""
    answer = bench("wall", "hang.step", "--hole", "50,121.5,2", "--min-wall", "2")
    assert answer.verdict == "OK", answer.text
    numbers = answer.numbers
    assert numbers["least_wall_mm"] == pytest.approx(2.0, abs=1e-3)
    assert numbers["least_wall_rays_mm"] == pytest.approx(2.0, abs=0.01)
    assert numbers["least_wall_toward"] == "the part's outside"
    assert numbers["least_wall_from"][:2] == pytest.approx([50.0, 123.0], abs=0.01)
    assert numbers["hole_fit_d_mm"] == pytest.approx(3.0, abs=0.01)
    assert numbers["hole_from"] == pytest.approx(0.1) and numbers["hole_to"] == pytest.approx(3.9)


def test_any_point_inside_the_hole_names_it(bench: Any) -> None:
    """Not its centre: `rays` wanted the axis, and on `cup-1` the model couldn't aim it."""
    answer = bench("wall", "hang.step", "--hole", "49,122.3,3.95")
    assert answer.verdict == "OK", answer.text
    assert answer.numbers["least_wall_mm"] == pytest.approx(2.0, abs=1e-3)


def test_a_wall_under_what_a_need_asks_fails_and_says_toward_what(bench: Any) -> None:
    answer = bench("wall", "hang-thin.step", "--hole", "50,121.5,2", "--min-wall", "2")
    assert answer.verdict == "FAIL" and answer.code == 1, answer.text
    assert answer.numbers["least_wall_mm"] == pytest.approx(1.0, abs=1e-3)
    assert answer.numbers["least_wall_rays_mm"] == pytest.approx(1.0, abs=0.01)
    assert (
        answer.numbers["least_wall_toward"] == "the opening round 50.00,64.50 (80.00 x 109.00 mm)"
    )


def test_the_wall_round_a_hole_along_another_axis(bench: Any) -> None:
    answer = bench("wall", "bore-y.step", "--hole", "10,15,5", "--axis", "y")
    assert answer.verdict == "OK", answer.text
    assert answer.numbers["least_wall_mm"] == pytest.approx(3.5, abs=1e-3)
    assert answer.numbers["least_wall_rays_mm"] == pytest.approx(3.5, abs=0.01)
    assert answer.numbers["hole_from"] == pytest.approx(0.1) and answer.numbers[
        "hole_to"
    ] == pytest.approx(29.9)


def test_a_least_wall_between_corners_is_a_disagreement_said_why(bench: Any) -> None:
    """1.414 mm corner to corner, by arithmetic, and no ray square to the hole's wall crosses it."""
    answer = bench("wall", "corners.step", "--hole", "6,6,2")
    assert answer.verdict == "DISAGREE" and answer.code == 2, answer.text
    assert answer.numbers["least_wall_mm"] == pytest.approx(2**0.5, abs=1e-3)
    assert "isn't square to the hole, as between two corners" in answer.text


def test_a_hole_through_a_thin_floor_reads_the_floor_within_a_range(bench: Any) -> None:
    """mqucifer/print-shop#136. In an eval, screw holes through a 2 mm floor at the bottom of a
    hollow channel read the channel's 1.6 mm side wall, `FAIL`, twice: the hole opens into the
    hollow, and `wall` followed it up. A 3 mm hole through a 2 mm floor, 3.5 mm from the outside
    by arithmetic, under a hollow whose walls are 1.6 mm: its whole run reads the hollow's walls,
    and says where it opens and the range that reads the floor; that range reads the floor."""
    whole = bench("wall", "wall/hollow-floor.step", "--hole", "5,0,1", "--min-wall", "2")
    assert whole.verdict == "FAIL", whole.text
    assert whole.numbers["least_wall_mm"] == pytest.approx(1.6, abs=1e-3)
    assert whole.numbers["hole_opens_at"] == [2.0]
    assert whole.numbers["hole_alone"] == [0.0, 2.0]
    assert (
        "the hole opens into a hollow at 2 along z, and this reads its whole run, the hollow "
        "too: the least wall is at 2.300, in the hollow. To read the wall round the hole alone, "
        "give --z 0,2" in whole.text.splitlines()[0]
    ), whole.text
    assert "OPENS INTO A HOLLOW: at 2 its section goes from 7.07 to 282.24 mm² in one layer" in (
        whole.text
    )
    floor = bench(
        "wall", "wall/hollow-floor.step", "--hole", "5,0,1", "--min-wall", "2", "--z", "0,2"
    )
    assert floor.verdict == "OK" and floor.code == 0, floor.text
    assert floor.numbers["least_wall_mm"] == pytest.approx(3.5, abs=1e-3)
    assert floor.numbers["least_wall_rays_mm"] == pytest.approx(3.5, abs=0.01)
    assert floor.numbers["least_wall_toward"] == "the part's outside"
    assert floor.numbers["hole_fit_d_mm"] == pytest.approx(3.0, abs=0.01)
    assert floor.numbers["hole_from"] == pytest.approx(0.1)
    assert floor.numbers["hole_to"] == pytest.approx(1.9)
    assert floor.numbers["hole_read"] == [0.0, 2.0]
    assert "OPENS INTO A HOLLOW" not in floor.text and "hollow" not in floor.text.splitlines()[0]
    assert "read within --z 0,2 only" in floor.text
    # A range that still reaches into the hollow reads it, and says so.
    deep = bench("wall", "wall/hollow-floor.step", "--hole", "5,0,1", "--z", "3,5")
    assert deep.numbers["least_wall_mm"] == pytest.approx(1.6, abs=1e-3), deep.text
    assert "this reads --z 3,5, the hollow too" in deep.text.splitlines()[0], deep.text


def test_a_hole_with_no_hollow_reads_as_before_and_a_range_past_it_is_no_answer(
    bench: Any,
) -> None:
    """Without a range, a hole that opens into nothing reads as it always has, word for word; a
    range it has no section in is no answer."""
    answer = bench("wall", "hang.step", "--hole", "50,121.5,2", "--min-wall", "2")
    assert answer.text.splitlines()[0] == (
        "verdict: OK: the least wall round the hole is 2.000 mm, toward the part's outside, at "
        "least the 2 mm asked for"
    ), answer.text
    assert "hole_opens_at" not in answer.numbers and "hole_alone" not in answer.numbers
    assert "hollow" not in answer.text and "--z" not in answer.text
    past = bench("wall", "hang.step", "--hole", "50,121.5,2", "--z", "5,6")
    assert past.verdict == "NO ANSWER", past.text
    assert "no section of the hole is within --z 5,6: it runs from 0.100 to 3.900" in past.text
    wrong = host.run(["wall", "hang.step", "--hole", "50,121.5,2", "--z", "2,1"], bench.work)
    assert wrong.returncode == 3 and "FROM,TO: two numbers, the first the lower" in wrong.stderr


@pytest.mark.parametrize(
    ("point", "says"), [("5,5,2", "it's in material"), ("50,130,2", "open to the outside")]
)
def test_a_point_not_in_a_closed_hole_is_no_answer(bench: Any, point: str, says: str) -> None:
    answer = bench("wall", "hang.step", "--hole", point)
    assert answer.verdict == "NO ANSWER", answer.text
    assert says in answer.text


# Thin features and small pieces


def test_several_bodies_fail_when_a_need_asks_for_one(bench: Any) -> None:
    """3 bodies passed "one connected solid"."""
    answer = bench("thin", "two-bodies.step")
    assert answer.verdict == "OK" and answer.numbers["bodies"] == 2, answer.text
    asked = bench("thin", "two-bodies.step", "--one-body")
    assert asked.verdict == "FAIL" and asked.code == 1, asked.text
    assert "2 separate bodies, and one was asked for" in asked.text
    assert "OCCT has 2 solid(s)" in asked.text, "the second method"
    assert bench("thin", "one-body.step", "--one-body").verdict == "OK"


def _heightfield(z: np.ndarray, cell: float) -> trimesh.Trimesh:
    """Heights (rows from +y down) as a closed solid on z = 0: its top, upright sides and a
    flat bottom."""
    rows, cols = z.shape
    jj, ii = np.meshgrid(np.arange(cols), np.arange(rows))
    top = np.column_stack([(jj * cell).ravel(), ((rows - 1 - ii) * cell).ravel(), z.ravel()])
    at = np.arange(rows * cols).reshape(rows, cols)
    nw, ne = at[:-1, :-1].ravel(), at[:-1, 1:].ravel()
    sw, se = at[1:, :-1].ravel(), at[1:, 1:].ravel()
    faces = [np.column_stack([sw, se, ne]), np.column_stack([sw, ne, nw])]
    loop = np.concatenate([at[-1, :], at[-2::-1, -1], at[0, -2::-1], at[1:-1, 0]])
    low = top[loop].copy()
    low[:, 2] = 0.0
    below = rows * cols + np.arange(len(loop))
    after = np.roll(np.arange(len(loop)), -1)
    faces += [np.column_stack([below, below[after], loop[after]]),
              np.column_stack([below, loop[after], loop])]  # fmt: skip
    middle = rows * cols + len(loop)
    faces.append(np.column_stack([np.full(len(loop), middle), below[after], below]))
    vertices = np.vstack([top, low, [[(cols - 1) * cell / 2, (rows - 1) * cell / 2, 0.0]]])
    return trimesh.Trimesh(vertices, np.vstack(faces), process=False)


def _on_a_layer(
    bench: Any, name: str, heights: Callable[[np.ndarray, np.ndarray], np.ndarray]
) -> Answer:
    """`thin` on a 20 mm square of heights at 0.1 mm, with a pillar 4 mm tall in a corner: 20
    layers of 0.2 mm, their mid-heights 0.1, 0.3, ... 2.1, ... 3.7, 3.9."""
    n = 201
    x = np.arange(n) * 0.1
    xx, yy = np.meshgrid(x, x)
    shape = np.where((xx > 15) & (yy > 15), 4.0, heights(xx, yy))
    _heightfield(shape, 0.1).export(bench.work / name)
    answer: Answer = bench("thin", name)
    return answer


def test_a_thick_near_level_floor_on_a_layer_plane_isnt_read_as_thin(bench: Any) -> None:
    """A slab 2.1 mm thick whose top undulates 0.01 mm either way, on a layer's mid-height: the
    plane cuts its top into islands and slits, which read as thin, by sections and by level rays
    alike. Sectioned again a little below and above, the slab reads whole
    (mqucifer/print-shop#536)."""
    answer = _on_a_layer(bench, "near-level-floor.stl", lambda x, y: 2.1 + 0.01 * np.sin(
        2 * np.pi * x / 0.7) * np.sin(2 * np.pi * y / 0.9))
    assert answer.verdict == "OK", answer.text
    assert answer.numbers["thin_spots"] == 0


def test_a_thin_wall_whose_top_is_on_a_layer_plane_still_fails(bench: Any) -> None:
    """A wall 0.25 mm thick standing 1.7 mm on a 2 mm slab, its level top on a layer's
    mid-height: that layer is read again a little below and above, and the thinner reading,
    the wall's, stands."""
    answer = _on_a_layer(bench, "thin-wall-on-layer.stl",
                         lambda x, y: np.where(np.abs(x - 10) < 0.13, 3.7, 2.0))  # fmt: skip
    assert answer.verdict == "FAIL", answer.text
    rows = answer.numbers["thin_at"]
    assert any(abs(r["z"] - 3.7) < 1e-6 for r in rows), rows
    assert any(r.get("read_z") == pytest.approx(3.65) for r in rows), rows
    assert answer.numbers["thin_places"][0]["width_mm"] < 0.4


def test_a_wall_thinner_than_the_nozzle_is_caught_two_ways(bench: Any) -> None:
    answer = bench("thin", "wall-0p3.step")
    assert answer.verdict == "FAIL", answer.text
    assert answer.numbers["thinnest_across_mm"] == pytest.approx(0.3, abs=0.01)
    assert answer.numbers["thinnest_wall_mm"] == pytest.approx(0.3, abs=0.01)
    # 10 × 6 mm, both sides, give or take a sample.
    assert answer.numbers["thin_wall_area_mm2"] == pytest.approx(120, rel=0.25)
    # Where it is (mqucifer/print-shop#77): one place, the wall's own box, its width by rays.
    (place,) = answer.numbers["thin_places"]
    assert place["width_mm"] == pytest.approx(0.3, abs=0.01)
    assert place["box"][0][:2] == pytest.approx([5, 9.85], abs=0.01)
    assert place["box"][1][:2] == pytest.approx([15, 10.15], abs=0.01)
    assert place["box"][0][2] == pytest.approx(2, abs=0.2) and place["box"][1][2] == 8
    assert "1: 0.300 mm across, from (5, 9.85, " in answer.text
    assert "1 place(s), " in answer.record["why"]


def test_a_thin_wall_the_sections_cant_see_is_a_disagreement(bench: Any) -> None:
    """One section misses the fin, and rays through the surface still find it."""
    answer = bench("thin", "fin-low.step", "--max-layers", "1")
    assert answer.verdict == "DISAGREE", answer.text
    assert answer.numbers["thin_spots"] == 0
    assert answer.numbers["thin_rays_not_at_a_point"] >= 5


def test_a_cylinder_on_its_side_isnt_thin_at_its_top(bench: Any) -> None:
    """A level ray there crosses a tiny chord, in a strip no layer prints: five reference parts
    read falsely as thin this way."""
    answer = bench("thin", "lying.step")
    assert answer.verdict == "OK", answer.text
    assert answer.numbers["thin_rays_not_at_a_point"] == 0


def test_a_wire_on_its_side_is_thin_all_the_same(bench: Any) -> None:
    answer = bench("thin", "wire.step", "--layer", "0.1")
    assert answer.verdict == "FAIL", answer.text
    assert answer.numbers["thinnest_across_mm"] < 0.4


def test_a_cusp_where_a_curve_meets_a_flat_is_noted_and_isnt_thin(bench: Any) -> None:
    answer = bench("thin", "cusped.step")
    assert answer.verdict == "OK", answer.text
    assert answer.numbers["thin_spots"] == 0


@pytest.mark.parametrize(
    ("name", "points"),
    [("bored.step", 2), ("turned.step", 2), ("bored.stl", 2), ("blind.step", 1),
     ("counterbore.step", 2)],
)  # fmt: skip
def test_a_one_layer_point_at_a_hole_s_rim_is_noted_and_isnt_thin(
    bench: Any, name: str, points: int
) -> None:
    """mqucifer/print-shop#238: a bore at 45° to the layers, square to a plate 20 mm thick,
    failed for the point one layer's section leaves at each rim, 0.053 mm across."""
    answer = bench("thin", f"rim/{name}", "--one-body")
    assert answer.verdict == "OK", answer.text
    assert answer.numbers["thin_spots"] == 0 and answer.numbers["thin_places"] == []
    assert answer.numbers["rim_points"] == len(answer.numbers["rim_points_at"]) == points
    for point in answer.numbers["rim_points_at"]:
        low, high = point["box"]
        assert high[2] - low[2] == pytest.approx(0.2, abs=0.01), "one layer"
        assert point["width_mm"] < 0.4 <= point["wall_mm"]
    assert f"{points} one-layer point(s) at a hole's rim" in answer.text
    assert "rays square to the surfaces at" in answer.text
    assert reports.unlike("thin", answer.numbers) == []
    if name == "bored.step":
        first, second = answer.numbers["rim_points_at"]
        assert first["width_mm"] == pytest.approx(0.053, abs=0.002)
        assert (first["box"][0][2], first["box"][1][2]) == pytest.approx((8.8, 9.0), abs=1e-3)
        assert (second["box"][0][2], second["box"][1][2]) == pytest.approx((19, 19.2), abs=1e-3)
        assert first["rim_across_mm"] == pytest.approx(5.5, abs=0.01)
        assert first["wall_mm"] == pytest.approx(20, abs=0.01)
        assert "from (8.684, -1.068, 8.8) to (9.042, 1.068, 9)" in answer.text, "where it is"


@pytest.mark.parametrize(
    ("name", "places"), [("side", 4), ("skin", 1), ("skin-up", 1), ("sharp", 2), ("rib", 1)]
)
def test_what_isnt_a_whole_wall_at_a_rim_is_still_thin(bench: Any, name: str, places: int) -> None:
    """0.3 mm between the bore and the plate's side, or over the bore's end; a rim sharper than
    square; and a rib one layer tall round a rim. Each fails, with the places it had."""
    answer = bench("thin", f"rim/{name}.step", "--one-body")
    assert answer.verdict == "FAIL", answer.text
    assert len(answer.numbers["thin_places"]) == places
    assert answer.numbers["rim_points"] == 0 and answer.numbers["rim_points_at"] == []
    if name in ("side", "skin", "skin-up"):
        assert "stays thin: read square to the surfaces, that hole's wall is 0.300 mm" in (
            answer.text
        )


def test_where_a_bore_breaks_out_at_a_slant_its_edge_is_no_wall(bench: Any) -> None:
    """The 45° edge of a bore's slanted far end read 0.199 mm square to the bore and kept the
    square rim's point thin. It's an edge: that point is noted, and the breakout's own still
    fails. With the side 0.3 mm from the bore it's a wall, however near an end it's read."""
    answer = bench("thin", "rim/breakout.step", "--one-body")
    assert answer.verdict == "FAIL", answer.text
    assert answer.numbers["rim_points"] == 1
    (place,) = answer.numbers["thin_places"]
    assert place["box"][0][2] == pytest.approx(24.6, abs=0.01), "the breakout's own"
    assert "stays thin" not in answer.text
    for name in ("breakout-side", "short"):
        walled = bench("thin", f"rim/{name}.step", "--one-body")
        assert walled.verdict == "FAIL" and walled.numbers["rim_points"] == 0, walled.text
        assert "that hole's wall is 0.30" in walled.text, walled.text


def test_a_point_thin_through_two_layers_at_a_rim_is_still_thin(bench: Any) -> None:
    """The same bore in layers 0.05 mm thick, where the wedge runs through two of them; and
    with the heights sampled, when one layer can't be told from more."""
    two = bench("thin", "rim/bored.step", "--layer", "0.05", "--max-layers", "700")
    assert two.verdict == "FAIL", two.text
    assert [p["layers"] for p in two.numbers["thin_places"]] == [2, 2]
    assert two.numbers["rim_points"] == 0
    sampled = bench("thin", "rim/bored.step", "--layer", "0.05")
    assert "sampled" in sampled.numbers["layers_read"]
    assert sampled.verdict == "FAIL" and sampled.numbers["rim_points"] == 0


def test_points_at_rims_dont_quiet_the_rays_wall_reading(bench: Any) -> None:
    answer = bench("thin", "rim/eight.step", "--one-body")
    assert answer.numbers["rim_points"] == 16
    assert answer.numbers["thin_rays_not_at_a_point"] >= 5
    assert answer.verdict == "DISAGREE", answer.text
    assert "away from any sharp point" in answer.record["why"]


def test_a_wall_wider_than_the_nozzle_passes(bench: Any) -> None:
    answer = bench("thin", "wall-0p8.step")
    assert answer.verdict == "OK", answer.text
    assert answer.numbers["thin_spots"] == 0


def test_the_nozzle_is_a_parameter(bench: Any) -> None:
    assert bench("thin", "wall-0p8.step", "--nozzle", "1.0").verdict == "FAIL"


def test_a_floor_thinner_than_a_layer_is_caught(bench: Any) -> None:
    answer = bench("thin", "floor-0p1.step")
    assert answer.verdict == "FAIL", answer.text
    assert answer.numbers["thinnest_flat_mm"] == pytest.approx(0.1, abs=0.01)


def test_a_piece_too_small_to_print_is_caught(bench: Any) -> None:
    answer = bench("thin", "speck.step")
    assert answer.verdict == "FAIL", answer.text
    assert answer.numbers["bodies"] == 2
    assert answer.numbers["body_volumes_mm3"][0] == pytest.approx(0.125, abs=1e-3)


def test_a_sharp_point_is_named_and_isnt_a_thin_wall(bench: Any) -> None:
    answer = bench("thin", "frame-sharp.step")
    assert answer.verdict == "OK", answer.text
    assert answer.numbers["sharp_points"] >= 1
    assert "sharp point" in answer.text


# The pause layer


def test_the_pause_layer_from_the_heights(bench: Any) -> None:
    """A ceiling at z=3 on 0.2 mm layers: layer 15's top."""
    answer = bench("pause", "frame.step", "--pocket-z", "2", "--pane-thickness", "2")
    assert answer.verdict == "OK", answer.text
    row = answer.numbers["openings"][0]
    assert row["pause_after_layer"] == 15
    assert row["pause_after_layer_faces"] == 15, "the second method"
    assert row["pause_top_z"] == pytest.approx(3.0)
    assert row["room_over_pane_mm"] == pytest.approx(0.0)
    assert "Nothing was sliced" in answer.text
    # In the review's own words (mqucifer/print-shop#203).
    said = "pause after layer 15, at z=3, before layer 16, at z=3.2"
    assert answer.text.startswith(f"verdict: OK: {said}:"), answer.text
    assert f", {said}, pane top" in answer.text, "and each opening's line"


def test_a_first_layer_of_a_different_height_shifts_the_count(bench: Any) -> None:
    answer = bench(
        "pause", "frame.step", "--pocket-z", "2", "--pane-thickness", "2", "--first-layer", "0.25"
    )
    # Layer mids are 0.125, then 0.35, 0.55 and on: 3.15 is the first over the ceiling, layer 16.
    assert answer.numbers["openings"][0]["pause_after_layer"] == 15
    assert answer.numbers["openings"][0]["pause_top_z"] == pytest.approx(3.05)


def test_a_pane_with_no_room_over_it_fails_when_a_need_asks_for_room(bench: Any) -> None:
    """0.0 mm under the next layer exited 0 where a need said a 0.2 mm margin."""
    args = ("pause", "frame.step", "--pocket-z", "2", "--pane-thickness")
    answer = bench(*args, "2", "--min-room", "0.2")
    assert answer.verdict == "FAIL" and answer.code == 1, answer.text
    assert "under the 0.2 mm asked for" in answer.text
    assert answer.numbers["least_room_over_pane_mm"] == pytest.approx(0.0)
    held = bench(*args, "1.8", "--min-room", "0.2")
    assert held.verdict == "OK", held.text
    assert held.numbers["least_room_over_pane_mm"] == pytest.approx(0.2)
    assert bench(*args, "2").verdict == "OK", "with nothing asked, a ceiling is still all it reads"


def test_a_pane_too_thick_for_the_pause_is_caught(bench: Any) -> None:
    answer = bench("pause", "frame.step", "--pocket-z", "2", "--pane-thickness", "2.5")
    assert answer.verdict == "FAIL"
    assert "nozzle would hit" in answer.text


def test_a_pane_too_thin_for_the_pause_is_caught(bench: Any) -> None:
    answer = bench("pause", "frame.step", "--pocket-z", "2", "--pane-thickness", "1")
    assert answer.verdict == "FAIL"
    assert "bridges" in answer.text


def test_a_ceiling_between_layers_counts_from_the_layer_that_reaches_it(bench: Any) -> None:
    answer = bench("pause", "frame-between.step", "--pocket-z", "2", "--pane-thickness", "2.1")
    assert answer.verdict == "OK", answer.text
    assert answer.numbers["openings"][0]["pause_after_layer"] == 16


def test_a_ceiling_on_a_mid_height_pauses_at_the_earlier_and_says_so(bench: Any) -> None:
    answer = bench("pause", "frame-tie.step", "--pocket-z", "2", "--pane-thickness", "2")
    assert answer.numbers["openings"][0]["pause_after_layer"] == 15
    assert "could close it there" in answer.text


def test_nothing_closing_over_an_opening_needs_no_pause(bench: Any) -> None:
    answer = bench("pause", "frame-open.step", "--pocket-z", "2", "--pane-thickness", "2")
    assert answer.verdict == "OK"
    assert "no layer closes" in answer.text


def test_a_pane_with_no_floor_stands_on_the_plate(bench: Any) -> None:
    answer = bench("pause", "frame-bed.step", "--pocket-z", "2", "--pane-thickness", "2.8")
    assert answer.verdict == "OK", answer.text
    assert answer.numbers["openings"][0]["pause_after_layer"] == 15
    assert "build plate" in answer.text


def test_a_pane_standing_above_the_next_layer_is_a_fail_by_both_methods(bench: Any) -> None:
    """The next layer's nozzle runs at z=3.2 over a pause at z=3, and this pane stands to 3.5."""
    answer = bench("pause", "frame.step", "--pocket-z", "2", "--pane-thickness", "2.5")
    assert answer.verdict == "FAIL" and answer.code == 1, answer.text
    assert "nozzle would hit" in answer.text
    row = answer.numbers["openings"][0]
    assert row["pause_after_layer"] == row["pause_after_layer_faces"] == 15, "the methods agree"
    assert row["pane_top_z"] == pytest.approx(3.5)
    assert row["nozzle_over_pane_mm"] == pytest.approx(-0.3)


@pytest.mark.parametrize(
    ("thick", "verdict"), [("2", "OK"), ("2.0005", "OK"), ("2.002", "FAIL"), ("2.2", "FAIL")]
)
def test_a_pane_above_the_pause_by_more_than_the_mesh_can_say_is_a_fail(
    bench: Any, thick: str, verdict: str
) -> None:
    """Above the pause and under the nozzle's height still squeezes the next layer into it."""
    answer = bench("pause", "frame.stl", "--pocket-z", "2", "--pane-thickness", thick)
    assert answer.verdict == verdict, answer.text


def test_a_pane_too_tall_on_the_plate_is_a_fail(bench: Any) -> None:
    answer = bench("pause", "frame-bed.step", "--pocket-z", "2", "--pane-thickness", "3.5")
    assert answer.verdict == "FAIL", answer.text
    assert "nozzle would hit" in answer.text


def test_one_pane_too_tall_among_several_is_a_fail(bench: Any) -> None:
    """Both openings close at the one layer, so the answer prints one line: the second's floor is
    higher, so the same pane stands proud of it alone."""
    answer = bench("pause", "frame-floors.step", "--pocket-z", "2", "--pane-thickness", "2")
    assert answer.verdict == "FAIL", answer.text
    assert "opening 2" in answer.record["why"] and "nozzle would hit" in answer.record["why"]
    tops = [row["pane_top_z"] for row in answer.numbers["openings"]]
    assert sorted(tops) == pytest.approx([3.0, 3.5])


def test_an_opening_the_first_layer_closes_has_no_layer_to_pause_after(bench: Any) -> None:
    """`tops[-1]`, the part's top, used to be read as the pause, so this could pass."""
    answer = bench("pause", "frame-first.step", "--pocket-z", "0.05", "--pane-thickness", "7.9")
    assert answer.verdict == "FAIL", answer.text
    assert "no layer to pause" in answer.record["why"]


# Renders


def test_renders_are_written_and_checked_against_arithmetic(bench: Any) -> None:
    answer = bench("render", "frame.step", "--section", "2")
    assert answer.verdict == "OK", answer.text
    for view in ("iso", "top", "front", "side", "section-z2", "sheet"):
        assert (bench.work / f"renders/frame-{view}.png").stat().st_size > 1000
    assert answer.numbers["views"]["top"]["projected_mm"] == [120.0, 60.0]
    assert answer.numbers["views"]["top"]["outline_differs"] < 0.03


def test_a_long_flat_part_isnt_clipped_in_any_view(bench: Any) -> None:
    """A fixed zoom ran the iso view off the picture, and the check caught it."""
    views = bench("render", "frame.step").numbers["views"]
    for facts in views.values():
        assert max(facts["painted_px"]) < 768


def test_an_unknown_view_is_no_answer(bench: Any) -> None:
    assert bench("render", "frame.step", "--views", "underneath").verdict == "NO ANSWER"


def test_a_renders_check_catches_a_wrong_picture(bench: Any) -> None:
    done = host.run(["planted_render.py"], bench.work, python=True)
    assert done.returncode == 0, done.stderr
    found = json.loads(done.stdout)
    assert found["right"] is None
    assert "nothing was drawn" in found["blank"]
    assert "outline" in found["wrong_shape"]
    assert "edge" in found["clipped"]


def test_a_close_up_draws_a_3mm_hole_large_and_checks_it_against_arithmetic(bench: Any) -> None:
    """The first real run's 3 mm holes were 27 px on its sheet, too small to see they were wrong."""
    whole = bench("render", "plate-3mm.step", "--views", "top", "--size", "512")
    assert whole.verdict == "OK", whole.text
    answer = bench(
        "render", "plate-3mm.step", "--views", "--close", "0,0,2,4", "--size", "512",
        "--renders-out", "closes",
    )  # fmt: skip
    assert answer.verdict == "OK", answer.text
    close = answer.numbers["close_ups"][0]
    assert close["px_per_mm"] == 64.0 and close["across_mm"] == 8.0
    # All but the hole, of an 8 mm square: arithmetic, by the picture and by the triangles.
    wanted = 1 - 3.14159265 * 1.5**2 / 8**2
    assert close["painted_share"] == pytest.approx(wanted, abs=0.01)
    assert close["projected_share"] == pytest.approx(wanted, abs=0.01)
    assert close["differs"] == 0
    assert "second check: close 1" in answer.text
    # Across the hole's centre: 3 mm at 64 px per mm, against about 14 px on the whole sheet.
    done = host.run(
        ["read_picture.py", f"{close['file']}:row=256", "renders/plate-3mm-top.png:row=256"],
        bench.work,
        python=True,
    )
    assert done.returncode == 0, done.stderr
    near, far = json.loads(done.stdout)
    assert near == pytest.approx(192, abs=4)
    assert far < 20 < near


def test_a_close_up_off_the_part_says_nothing_is_there(bench: Any) -> None:
    answer = bench("render", "plate-3mm.step", "--views", "--close", "500,500,0,4")
    assert answer.verdict == "FAIL", answer.text
    assert "nothing of the parts" in answer.record["why"]


def test_a_point_left_of_the_origin_isnt_taken_for_an_option(bench: Any) -> None:
    assert bench("render", "plate-3mm.step", "--views", "--close", "-20,0,2,4").verdict == "OK"
    across = bench("rays", "block-bore-x.step", "--centre", "-1,20,10", "--axis", "x")
    assert "usage error" not in across.text


def test_a_close_up_looks_along_the_view_it_names(bench: Any) -> None:
    """A 20 mm window on the plate's 4 mm edge, from the front: a band across its middle."""
    answer = bench("render", "plate-3mm.step", "--views", "--close", "0,-50,0,10,front")
    assert answer.verdict == "OK", answer.text
    assert answer.numbers["close_ups"][0]["projected_share"] == pytest.approx(0.2, abs=0.01)
    assert answer.numbers["close_ups"][0]["painted_share"] == pytest.approx(0.2, abs=0.01)


@pytest.mark.parametrize(
    ("close", "says"),
    [
        ("0,0,2", "X,Y,Z,R"),
        ("a,0,2,4", "X,Y,Z,R"),
        ("0,0,2,0", "over nothing"),
        ("0,0,2,4,underneath", "no view underneath"),
    ],
)
def test_a_close_up_that_cant_be_read_says_so(bench: Any, close: str, says: str) -> None:
    answer = bench("render", "plate-3mm.step", f"--close={close}")
    assert answer.verdict == "NO ANSWER", answer.text
    assert says in answer.record["why"]


def test_a_close_ups_check_catches_a_wrong_picture(bench: Any) -> None:
    done = host.run(["planted_render.py"], bench.work, python=True)
    assert done.returncode == 0, done.stderr
    found = json.loads(done.stdout)
    assert found["close_right"] is None
    assert "differs" in found["close_filled_hole"], "a hole drawn over"
    assert "differs" in found["close_wrong_place"], "a picture aimed elsewhere"
    assert "nothing of the parts" in found["close_blank"]


def test_a_sheet_of_variants_can_hold_a_close_up_of_each(bench: Any) -> None:
    answer = bench(
        "render", "--variant", "A=plate-3mm.step", "--variant", "B=block-seat.step",
        "--views", "top", "--close", "30,20,20,14", "--size", "256",
        "--renders-out", "with-close",
    )  # fmt: skip
    # Variant A's plate reaches 50 mm, and has nothing at z over the point: both are drawn.
    assert sorted(answer.numbers["views"]) == ["A close 1", "A top", "B close 1", "B top"]
    assert answer.verdict == "OK", answer.text
    with png_size(bench.work / answer.record["files"][-1]) as size:
        assert size == (512, 512 + legend_px(2, 512))


def test_a_test_piece_is_drawn_grey_and_marked_and_the_part_isnt(bench: Any) -> None:
    """The first real run's final sheet drew two test cylinders as if they were the part."""
    answer = bench(
        "render", "plate-3mm.step", "--test-piece", "plate-test-piece.step", "--views", "top",
        "--size", "512", "--renders-out", "marked",
    )  # fmt: skip
    assert answer.verdict == "OK", answer.text
    assert answer.numbers["test_pieces"] == ["plate-test-piece.step"]
    assert "not the part" in answer.text
    # Plate to x=50, and the piece from 60 to 80, on a picture 130 x 1.08 mm across.
    scale = 512 / (130 * 1.08)
    plain = bench(
        "render", "plate-3mm.step", "--views", "top", "--size", "512", "--renders-out", "plain",
    )  # fmt: skip
    assert plain.numbers.get("test_pieces") is None
    # The picture's centre is at x=15: the plate at x=-20, and the piece at x=70.
    x_part = int(256 + (-20 - 15) * scale)
    x_piece = int(256 + (70 - 15) * scale)
    done = host.run(
        # The part's point is 60 px, about 16 mm, below the middle: off the box its name is
        # marked in, which is wider than the number it once was (mqucifer/print-shop#54).
        ["read_picture.py", f"marked/plate-3mm-top.png:{x_part},316",
         f"marked/plate-3mm-top.png:{x_piece},256"],
        bench.work,
        python=True,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    part, piece = json.loads(done.stdout)
    assert max(piece) - min(piece) <= 2, f"a test piece is grey: {piece}"
    assert piece[0] > 180, f"and see-through: {piece}"
    assert max(part) - min(part) > 20, f"the part keeps its colour: {part}"


def test_a_file_cant_be_the_part_and_a_test_piece(bench: Any) -> None:
    answer = bench("render", "block.step", "--test-piece", "block.step")
    assert answer.verdict == "NO ANSWER", answer.text
    assert "as the part and as a test piece" in answer.record["why"]


def test_a_sheet_of_variants_marks_a_test_piece_on_every_row(bench: Any) -> None:
    answer = bench(
        "render", "--variant", "A=block.step", "--variant", "B=block-seat.step",
        "--test-piece", "cube.step", "--views", "top", "--size", "256",
    )  # fmt: skip
    assert answer.verdict == "OK", answer.text
    assert answer.numbers["test_pieces"] == ["cube.step"]


def test_a_picture_of_scratch_files_says_so_and_one_without_doesnt(bench: Any) -> None:
    """A run's `scratch/` isn't its part (mqucifer/print-shop#315): each picture of it says so."""
    (bench.work / "scratch").mkdir(exist_ok=True)
    shutil.copy(bench.work / "block.step", bench.work / "scratch" / "turned.step")
    answer = bench(
        "render", "block.step", "scratch/turned.step", "--views", "top", "--cut", "x=30",
        "--size", "256", "--renders-out", "scratch-drawn",
    )  # fmt: skip
    assert answer.verdict == "OK", answer.text
    assert answer.numbers["scratch"] == ["scratch/turned.step"]
    assert "scratch/ files drawn, not the part: scratch/turned.step" in answer.text
    sheet = bench(
        "render", "--variant", "A=block.step", "--variant", "B=block.step,scratch/turned.step",
        "--views", "top", "--cut", "x=30", "--size", "256",
    )  # fmt: skip
    assert sheet.verdict == "OK", sheet.text
    assert sheet.numbers["scratch"] == ["scratch/turned.step"]
    plain = bench("render", "block.step", "--views", "top", "--size", "256")
    assert "scratch" not in plain.numbers and "scratch/" not in plain.text


# The parameter check: a Fusion design reported healthy with its parameter driving part of it


def test_a_parameter_driving_only_part_of_a_design_shows_which(bench: Any) -> None:
    """Like `BaseCircle` on the Fusion copy: the centre follows, the outer ring and motif don't."""
    answer = bench("params", "design.py", "--set", "BaseCircle=25")
    assert answer.verdict == "PARTIAL" and answer.code == 1, answer.text
    assert answer.numbers["pieces_moved"] == 1
    assert answer.numbers["pieces_not_moved"] == 3
    assert len(answer.numbers["pieces_left"]) == 3
    assert "and 3 didn't" in answer.text
    moved = [r for rows in answer.numbers["files"].values() for r in rows if r["moved"]]
    assert "radii [20.0] to [25.0]" in moved[0]["moved"]
    assert any(word.startswith("size x ") for word in moved[0]["moved"])
    assert any(word.startswith("volume ") for word in moved[0]["moved"])


@pytest.mark.parametrize(("left", "verdict"), [("2", "PARTIAL"), ("3", "OK"), ("4", "OK")])
def test_a_need_can_say_how_many_pieces_may_stay_behind(
    bench: Any, left: str, verdict: str
) -> None:
    answer = bench("params", "design.py", "--set", "BaseCircle=25", "--max-left", left)
    assert answer.verdict == verdict, answer.text
    assert answer.numbers["pieces_not_moved"] == 3


def test_a_parameter_that_drives_nothing_shows_up_at_once(bench: Any) -> None:
    answer = bench("params", "design.py", "--set", "Unused=9")
    assert answer.verdict == "NO CHANGE" and answer.code == 1
    assert "drives nothing" in answer.text
    assert answer.numbers["pieces_moved"] == 0


def test_a_feature_that_moved_with_no_figure_changing_is_seen_by_the_second_check(
    bench: Any,
) -> None:
    """A hole slid along a plate: same size, same volume, same radii, same heights."""
    answer = bench("params", "design.py", "--set", "HolePlace=4", "--max-left", "3")
    assert answer.verdict == "OK", answer.text
    assert answer.numbers["pieces_moved"] == 1
    assert "no figure changing" in answer.text


def test_a_parameter_driving_everything_says_so(bench: Any) -> None:
    answer = bench("params", "design.py", "--set", "Thickness=4")
    assert answer.verdict == "OK"
    assert answer.numbers["pieces_not_moved"] == 0


def test_a_script_that_moves_on_its_own_cant_be_read(bench: Any) -> None:
    answer = bench("params", "design-random.py", "--set", "Size=11")
    assert answer.verdict == "DISAGREE"
    assert "nothing changed" in answer.text


def test_a_script_that_fails_at_the_new_value_says_how(bench: Any) -> None:
    answer = bench("params", "design-fails.py", "--set", "Size=25")
    assert answer.verdict == "NO ANSWER"
    assert "too big for the frame" in answer.text


def test_a_parameter_assigned_twice_is_refused(bench: Any) -> None:
    answer = bench("params", "design-twice.py", "--set", "Size=15")
    assert answer.verdict == "NO ANSWER"
    assert "2 times" in answer.text


def test_a_name_that_isnt_a_parameter_lists_those_that_are(bench: Any) -> None:
    answer = bench("params", "design.py", "--set", "Nope=4")
    assert answer.verdict == "NO ANSWER"
    assert "BaseCircle" in answer.text and "Thickness" in answer.text
    assert "derived" not in answer.text, "a calculated name isn't a parameter"


def test_a_script_that_writes_nothing_is_no_answer(bench: Any) -> None:
    assert bench("params", "design-nothing.py", "--set", "Size=15").verdict == "NO ANSWER"


def test_the_design_script_itself_is_left_as_it_was(bench: Any) -> None:
    before = (bench.work / "design.py").read_text()
    bench("params", "design.py", "--set", "BaseCircle=25")
    assert (bench.work / "design.py").read_text() == before
    assert not (bench.work / "design.step").exists(), "its runs stay in scratch"


# A sheet shows what it's asked about (mqucifer/print-shop#26)


def pixels(bench: Any, *where: str) -> list[Any]:
    done = host.run(["read_picture.py", *where], bench.work, python=True)
    assert done.returncode == 0, done.stderr
    return list(json.loads(done.stdout))


def test_each_file_is_drawn_in_the_colour_given_and_named_in_the_legend(bench: Any) -> None:
    """On `cup-1` a cycle of 5 colours drew a pane in the frame's, and nothing said which."""
    answer = bench(
        "render", "glass-frame.step", "glass-pane-1.step", "glass-pane-2.step", "--views", "top",
        "--look", "glass-frame.step=grey:frame", "--look", "glass-pane-1.step=blue:cup",
        "--look", "glass-pane-2.step=amber:steam", "--size", "512", "--renders-out", "looks",
    )  # fmt: skip
    assert answer.verdict == "OK", answer.text
    assert "drawn: glass-pane-1.step: cup (blue)" in answer.text
    files = {f["file"]: f for f in answer.numbers["files"]}
    assert files["glass-pane-1.step"]["rgb"] == [40, 90, 220]
    # 7.9 px a mm about (30, 20): a point on each pane, away from its number.
    cup, steam = pixels(bench, "looks/glass-frame-glass-pane-1-glass-pane-2-top.png:98,319",
                        "looks/glass-frame-glass-pane-1-glass-pane-2-top.png:312,319")  # fmt: skip
    assert cup[2] > cup[0] + 60, f"blue: {cup}"
    assert steam[0] > steam[2] + 60, f"amber: {steam}"
    # Every file was seen in the view drawn, so nothing's said hidden.
    assert all(px > 0 for px in answer.numbers["seen_px"]["top"].values())
    assert "not seen" not in answer.text


def test_each_file_is_marked_by_its_name_and_a_long_legend_wraps(bench: Any) -> None:
    """The approval sheet marked `pane_1.step` "2" beside the model's own numbered layout, and a
    legend was cut at its edge ("none was giv") (mqucifer/print-shop#54)."""
    answer = bench(
        "render", "island/frame-island.step", "island/pane_1.step", "--views", "top",
        "--size", "128", "--look", "island/pane_1.step=blue:the small pane in the middle",
        "--renders-out", "wrapped",
    )  # fmt: skip
    assert answer.verdict == "OK", answer.text
    marks = {f["file"]: f["mark"] for f in answer.numbers["files"]}
    assert marks == {"island/frame-island.step": "frame-island", "island/pane_1.step": "pane_1"}
    assert "drawn: island/pane_1.step: the small pane in the middle (blue)" in answer.text
    assert "drawn: island/frame-island.step (a colour of the sheet's, none was given)" in (
        answer.text
    )
    with png_size(bench.work / answer.record["files"][-1]) as size:
        assert size[0] == 256, "one view and two files: a sheet two pictures wide"
        assert size[1] > 128 + legend_px(2, 256), "each entry's words wrap, and none is cut"


def test_a_file_with_no_colour_never_takes_another_files(bench: Any) -> None:
    rows = [f"row-{k}.step" for k in range(1, 8)]
    answer = bench("render", *rows, "--views", "top", "--size", "256", "--renders-out", "seven")
    assert answer.verdict == "OK", answer.text
    drawn = [tuple(f["rgb"]) for f in answer.numbers["files"]]
    assert len(set(drawn)) == 7
    assert all(
        sum(abs(a - b) for a, b in zip(one, other, strict=True)) > 60
        for i, one in enumerate(drawn)
        for other in drawn[i + 1 :]
    ), drawn
    assert answer.record["files"][-1].endswith("-sheet.png"), "more than one file has a legend"


def test_a_file_no_view_shows_is_said_to_be_hidden(bench: Any) -> None:
    answer = bench("render", "outer.step", "hidden.step", "--views", "top", "iso", "--size", "256")
    assert answer.verdict == "OK", answer.text
    assert answer.numbers["seen_px"]["top"]["hidden.step"] == 0
    assert answer.numbers["seen_px"]["top"]["outer.step"] > 1000
    assert "not seen in any view drawn: hidden.step" in answer.text


def test_a_colour_the_sheet_cant_draw_is_no_answer(bench: Any) -> None:
    answer = bench("render", "outer.step", "--look", "outer.step=sparkly")
    assert answer.verdict == "NO ANSWER"
    assert "isn't a colour the sheet can draw" in answer.record["why"]
    answer = bench("render", "outer.step", "--look", "nothere.step=blue")
    assert answer.verdict == "NO ANSWER" and "isn't drawn here" in answer.record["why"]


def test_a_level_cut_draws_each_file_in_its_pocket_and_an_island_in_its_opening(
    bench: Any,
) -> None:
    """`render --section` dropped an island of frame inside an opening, and drew one file."""
    answer = bench(
        "render", "island-frame.step", "holed-pane.step", "--views", "top", "--cut", "z=2",
        "--look", "island-frame.step=grey", "--look", "holed-pane.step=green:background",
        "--size", "512", "--renders-out", "island",
    )  # fmt: skip
    assert answer.verdict == "OK", answer.text
    cut = answer.numbers["cuts"]["cut z=2"]
    # The ring, 40² less 30², and the 8 mm island; the pane, 29.6² less its 8.4 mm hole.
    assert cut["files"]["island-frame.step"]["area_mm2"] == pytest.approx(1600 - 900 + 64, abs=0.5)
    assert cut["files"]["island-frame.step"]["area_occt_mm2"] == pytest.approx(764, abs=0.5)
    assert cut["files"]["holed-pane.step"]["area_mm2"] == pytest.approx(29.6**2 - 8.4**2, abs=0.5)
    assert cut["overlaps"] == []
    # The island's middle is the frame's grey, drawn over the pane's opening: at (20, 20), the
    # picture's centre, which the numbers stay off.
    (island,) = pixels(bench, "island/island-frame-holed-pane-cut-z-2.png:256,280")
    assert max(island) - min(island) < 12 and island[0] < 200, f"grey: {island}"


def test_an_upright_cut_shows_a_pane_in_its_pocket_over_a_window_of_the_plane(bench: Any) -> None:
    answer = bench(
        "render", "glass-frame.step", "glass-pane-1.step", "--views", "--cut", "y=20,x=100:112",
        "--size", "512", "--renders-out", "upright",
    )  # fmt: skip
    assert answer.verdict == "OK", answer.text
    # The sheet's cases are 100 mm along x.
    cut = answer.numbers["cuts"]["cut y=20, x 100 to 112"]
    assert (cut["right"], cut["up"]) == ("x", "z")
    # Across the whole plane: the frame's 60 x 5 less the two pockets and windows; the pane 2.
    assert cut["files"]["glass-pane-1.step"]["area_mm2"] == pytest.approx(22.6 * 1.8, abs=0.05)
    # 12 mm across the picture: about 39 px a mm, so a 1.8 mm pane is 70 px tall.
    assert cut["px_per_mm"] == pytest.approx(512 / (12 * 1.1), rel=0.01)


def test_a_cut_says_where_two_files_take_the_same_space(bench: Any) -> None:
    answer = bench("render", "share-a.step", "share-b.step", "--views", "--cut", "z=1.5")
    assert answer.verdict == "OK", answer.text
    (overlap,) = answer.numbers["cuts"]["cut z=1.5"]["overlaps"]
    assert overlap["files"] == ["share-a.step", "share-b.step"]
    assert overlap["area_mm2"] == pytest.approx(100, abs=0.1)
    assert "overlap by 100.00 mm²" in answer.text


@pytest.mark.parametrize(
    ("cut", "says"),
    [
        ("w=3", "starts with x, y or z"),
        ("z=3,z=0:4", "a window is x="),
        ("x=50,y=4:2", "low to high"),
    ],
)
def test_a_cut_that_cant_be_read_says_so(bench: Any, cut: str, says: str) -> None:
    answer = bench("render", "outer.step", "--views", "--cut", cut)
    assert answer.verdict == "NO ANSWER" and says in answer.record["why"], answer.text


@pytest.mark.parametrize(
    ("cut", "either"),
    [
        ("z=10", "--cut z=9.95"),
        ("z=0", "--cut z=0.05"),
        ("x=10,y=2:8", "--cut x=9.95,y=2:8"),
    ],
)
def test_a_cut_on_a_face_is_said_to_be_degenerate_with_one_to_copy(
    bench: Any, cut: str, either: str
) -> None:
    """On the runs a cut on a face read as passing through no file, or as a FAIL of the mesh
    against OCCT (mqucifer/print-shop#191). The cube is 0 to 10 mm along each axis, so only the
    side of each face inside it is offered."""
    answer = bench("render", "cube.step", "--views", "--cut", cut)
    assert answer.verdict == "NO ANSWER", answer.text
    why = answer.record["why"]
    assert "lies exactly on a face of cube.step: a section on a face is degenerate" in why
    assert why.endswith(f"Cut a little off it, such as {either}")
    nearby = either.removeprefix("--cut ")
    assert bench("render", "cube.step", "--views", "--cut", nearby).verdict == "OK"


def test_a_sheet_of_variants_draws_cuts_and_colours_on_each_row(bench: Any) -> None:
    answer = bench(
        "render", "--variant", "A=glass-frame.step,glass-pane-1.step",
        "--variant", "B=glass-frame.step,glass-pane-2.step", "--views", "top", "--cut", "z=3",
        "--look", "glass-pane-1.step=red:one", "--size", "256",
    )  # fmt: skip
    assert answer.verdict == "OK", answer.text
    assert set(answer.numbers["cuts"]) == {"A cut z=3", "B cut z=3"}
    numbered = {f["file"]: f["number"] for f in answer.numbers["files"]}
    assert numbered == {"glass-frame.step": 1, "glass-pane-1.step": 2, "glass-pane-2.step": 3}
    with png_size(bench.work / answer.record["files"][-1]) as size:
        assert size == (512, 512 + legend_px(3, 512))


def test_the_overlap_helper_reads_what_two_files_share_by_two_methods(bench: Any) -> None:
    done = host.run(
        ["-I", "-c", "import sys; sys.path.insert(0, '/opt/bench'); from bench.overlap import "
         "main; main()", "share-a.step", "share-b.step", "outer.step", "row-7.step"],
        bench.work,
        python=True,
    )  # fmt: skip
    line = next(x for x in done.stdout.splitlines() if x.startswith("ROUNDS_OVERLAP "))
    found = json.loads(line[len("ROUNDS_OVERLAP ") :])
    pairs = {tuple(p["files"]): p for p in found["pairs"]}
    assert pairs[("share-a.step", "share-b.step")]["mesh_mm3"] == pytest.approx(300, abs=0.5)
    assert pairs[("share-a.step", "share-b.step")]["occt_mm3"] == pytest.approx(300, abs=0.01)
    # outer and share-a share 20 x 10 x 3, and row-7 is far from both.
    assert pairs[("share-a.step", "outer.step")]["mesh_mm3"] == pytest.approx(600, abs=0.5)
    assert not any("row-7.step" in p for p in pairs)
    assert found["files"]["outer.step"]["bounds_mm"][1] == pytest.approx([120, 20, 10], abs=0.01)
    # Given its plates, only the pairs on one are read, and every file's box still comes
    # (mqucifer/print-shop#421).
    done = host.run(
        ["-I", "-c", "import sys; sys.path.insert(0, '/opt/bench'); from bench.overlap import "
         "main; main()", "share-a.step", "share-b.step", "outer.step",
         '--plates=[["share-a.step", "outer.step"], ["share-b.step"]]'],
        bench.work,
        python=True,
    )  # fmt: skip
    line = next(x for x in done.stdout.splitlines() if x.startswith("ROUNDS_OVERLAP "))
    plated = json.loads(line[len("ROUNDS_OVERLAP ") :])
    assert [p["files"] for p in plated["pairs"]] == [["share-a.step", "outer.step"]]
    assert set(plated["files"]) == {"share-a.step", "share-b.step", "outer.step"}
    assert plated["unreached"] == [] and plated["read_pairs"] == 1


# Light through each pane, and each pane's thickness (mqucifer/print-shop#37): the stained-glass
# toolset's readings. In three runs light was measured by hand, and a floor went under panes.


def test_light_through_each_pane_is_read_two_ways_and_a_floor_under_one_fails(bench: Any) -> None:
    answer = bench(
        "light", "glass/frame.step", "glass/pane_a.step", "glass/pane_b.step",
        "glass/pane_c.step", "--min-open", "30",
    )  # fmt: skip
    assert answer.verdict == "FAIL", answer.text
    assert "glass/pane_b.step 0.0%" in answer.record["why"], "the pane with a floor is named"
    shares = {p["file"]: p for p in answer.numbers["panes"]}
    assert shares["glass/pane_a.step"]["open_pct"] == pytest.approx(100 / 132.25 * 100, abs=0.05)
    assert shares["glass/pane_c.step"]["open_pct"] == pytest.approx(4 / 12.25 * 100, abs=0.05)
    for one in shares.values():
        assert abs(one["open_pct"] - one["open_pct_rays"]) <= one["band_pct"]
    assert answer.numbers["least_open_file"] == "glass/pane_b.step"
    assert answer.numbers["narrowest_band_mm"] == pytest.approx(3.0, abs=0.01)


def test_pane_thickness_is_read_two_ways_and_held_to_the_limit_given(bench: Any) -> None:
    within = bench("thickness", "glass/pane_a.step", "glass/pane_ridge.step", "--max", "1.5")
    assert within.verdict == "OK", within.text
    rows = {r["file"]: r for r in within.numbers["files"]}
    assert rows["glass/pane_ridge.step"]["thickest_rays_mm"] == pytest.approx(1.5, abs=0.005)
    assert within.numbers["thinnest_mm"] == pytest.approx(1.0, abs=0.005)
    over = bench("thickness", "glass/pane_a.step", "glass/pane_thick.step", "--max", "1.2")
    assert over.verdict == "FAIL" and "glass/pane_thick.step 2.000 mm" in over.record["why"]
    assert over.numbers["thickest_mm"] == pytest.approx(2.0, abs=0.005)


def test_each_panes_rim_is_sized_to_keep_its_visible_share(bench: Any) -> None:
    """Criterion 6: the full rim where it keeps the share visible, the widest that does where it
    doesn't, and the pane removed where even the smallest can't."""
    share = ("--pocket-z", "2", "--clearance", "0.25", "--pane-thickness", "1",
             "--full-rim", "1.2", "--least-rim", "0.55", "--min-visible", "60")  # fmt: skip
    held = bench("capture", "rims/held.step", *share)
    assert held.verdict == "OK", held.text
    rims = {p["size_mm"][0]: p["rim"] for p in held.numbers["panes"]}
    assert rims[19.5]["needs_mm"] == 1.2
    assert rims[19.5]["visible_pct"] == pytest.approx(81.46, abs=0.1)
    assert rims[5.5]["needs_mm"] == pytest.approx(0.8699, abs=0.001)
    assert rims[5.5]["visible_pct"] == pytest.approx(60.0, abs=0.1)
    # How each was chosen, in three figures (mqucifer/print-shop#61): the full rim, the share it
    # leaves, and the smaller rim that keeps the share wanted.
    assert rims[19.5]["chosen"] == "full" and rims[5.5]["chosen"] == "smaller"
    full = rims[19.5]["visible_at_full_pct"]
    assert (
        f"At the full rim, 1.2 mm before play, {full:.2f}% of it is visible, at least the 60% "
        "wanted, so it keeps the full rim." in held.text
    )
    small = rims[5.5]
    assert small["visible_at_full_pct"] < 60
    assert (
        f"At the full rim, 1.2 mm before play, {small['visible_at_full_pct']:.2f}% of it would be "
        "visible, under the 60% wanted, so its rim is the widest that keeps 60%: "
        f"{small['needs_mm']:g} mm, set as 0.869 mm, which leaves "
        f"{small['visible_at_need_pct']:.2f}%." in held.text
    )
    unheld = bench("capture", "rims/unheld.step", *share)
    assert unheld.verdict == "FAIL", unheld.text
    assert "set this pane's rim to 0.869 mm before play. It has 1.2 mm" in unheld.record["why"]
    assert "42.8% of it is visible, where 60% is wanted" in unheld.record["why"]
    assert "remove this pane. Even the smallest rim, 0.55 mm before play" in unheld.record["why"]
    assert "so it's to be removed." in unheld.text and "both under the 60% wanted" in unheld.text
    assert "under the 60% wanted, so its rim is the widest that keeps 60%" in unheld.record["why"]
    done = host.run(["capture", "rims/held.step", *share[:-2]], bench.work)
    assert done.returncode == 3 and "no default for any of them" in done.stdout + done.stderr
    # Which way each rim moves, and what that leaves visible (mqucifer/print-shop#65): both
    # panes' rims at 1.0 mm, as on `eval-rims-4`.
    both = bench("capture", "rims/both-at-1.step", *share)
    assert (
        "Widen its rim by 0.2 mm, from 1 to 1.2 mm before play: the opening's edge moves 0.2 mm "
        "in, over the pane, which covers more of it, and leaves 81.46% of it visible" in both.text
    )
    assert (
        "Narrow its rim by 0.131 mm, from 1 to 0.869 mm before play: the opening's edge moves "
        "0.131 mm out, off the pane, which shows more of it, and leaves 60.00% of it visible"
        in both.text
    )
    assert "Its rim is the rim it needs: leave it." in held.text


def test_the_rim_a_reply_names_passes_when_its_set(bench: Any) -> None:
    """The figure is the rim needed rounded down to the thousandth: a cell built at it passes, so
    following the reply ends the loop. At the hundredth, 0.5554 mm was told 0.56, which fails."""
    share = ("--pocket-z", "2", "--clearance", "0.25", "--pane-thickness", "1",
             "--full-rim", "1.2", "--least-rim", "0.55", "--min-visible", "60")  # fmt: skip
    answer = bench("capture", "rims/thousandth.step", *share)
    assert answer.verdict == "FAIL", answer.text
    told = [p for p in answer.numbers["panes"] if p["rim"]["has_mm"] > 0.58]
    held = [p for p in answer.numbers["panes"] if p["rim"]["has_mm"] < 0.58]
    assert len(told) == len(held) == 1
    assert held[0]["rim"]["set_mm"] == 0.555 and held[0]["rim"]["visible_pct"] >= 60.0
    assert "set this pane's rim to 0.555 mm before play. It has 0.6 mm" in answer.record["why"]
    assert answer.record["why"].count("set this pane's rim") == 1


def _hold(bench: Any, entry: dict[str, Any], lips: dict[str, Any] | None = None) -> Any:
    """The harness's own `capture` on a frame `glass` declares, as `done` reads it, at the
    person's lip rule where one is set."""
    part = [entry["frame"], *entry["panes"]]
    glass = standing.read([entry], part, bench.work)
    assert isinstance(glass, list), glass
    kept = bench.work / "standing-400"
    read = standing.check(Box(bench.work), glass, bench.work, kept, lips=lips)
    return next(one for one in read if one.check == standing.HOLD)


def test_a_lip_rule_set_by_glass_lips_passes_a_lip_capture_s_own_refuses(bench: Any) -> None:
    """A 0.56 mm rim before play is short at `capture`'s own least lip, 0.4 mm after play; at
    the rule set with `--glass-lips 1.2,0.55,88`, a least rim of 0.55 mm, the same pane passes at
    the rim its share needs (mqucifer/print-shop#400)."""
    entry = {"frame": "rims/lip-0p56.step", "panes": ["rims/pane-10.step"], "pocket_z": 2,
             "clearance": 0.25, "pane_thickness": 1}  # fmt: skip
    own = _hold(bench, entry)
    assert not own.passed and not own.unsure, own.why
    assert own.command == (
        "capture rims/lip-0p56.step --pocket-z 2 --clearance 0.25 --pane-thickness 1 --panes 1"
    ), "read as before"
    assert "under 0.4 mm after 0.25 mm of play" in own.why, own.why
    assert "`rims/lip-0p56.step` at its own lip rule, 0.4 mm after" in standing.said([own])[-1]
    lips = {**standing.lips_from(["1.2,0.55,88"]), "by": "sponsor"}
    held = _hold(bench, entry, lips)
    assert held.command.endswith("--full-rim 1.2 --least-rim 0.55 --min-visible 88")
    assert held.passed, held.why
    (pane,) = held.numbers["panes"]
    assert pane["rim"]["needs_mm"] == pytest.approx(0.5596, abs=0.001)
    assert pane["rim"]["has_mm"] == pytest.approx(0.56, abs=0.005)
    assert "the request's lip rule, set by sponsor" in standing.said([held], lips)[-1]


def test_two_frames_built_at_two_shares_are_each_read_at_their_own(bench: Any) -> None:
    """One run's frames built at different shares: each named with its own rule, each passes
    at it, and swapped, each fails, so one rule for the run couldn't hold both
    (mqucifer/print-shop#400). `rims/held` has rims sized to 60%; the 0.56 mm frame's to 88%."""
    small = {"frame": "rims/lip-0p56.step", "panes": ["rims/pane-10.step"], "pocket_z": 2,
             "clearance": 0.25, "pane_thickness": 1}  # fmt: skip
    big = {**small, "frame": "rims/held.step", "panes": ["glass/pane_a.step", "glass/pane_c.step"]}

    def held(entry: dict[str, Any], lips: dict[str, Any]) -> Any:
        return _hold(bench, entry, lips)

    each = standing.lips_from(["rims/lip-0p56.step=1.2,0.55,88", "rims/held.step=1.2,0.55,60"])
    at_88, at_60 = held(small, each), held(big, each)
    assert at_88.passed and at_88.command.endswith("--min-visible 88"), at_88.why
    assert at_60.passed and at_60.command.endswith("--min-visible 60"), at_60.why
    swapped = standing.lips_from(["rims/lip-0p56.step=1.2,0.55,60", "rims/held.step=1.2,0.55,88"])
    for entry in (small, big):
        wrong = held(entry, swapped)
        assert not wrong.passed and not wrong.unsure, (entry["frame"], wrong.why)
    said = standing.said([at_88, at_60], each)
    assert "reads `rims/lip-0p56.step` at the request's lip rule" in said[-2]
    assert "with 88% of each pane visible" in said[-2]
    assert "reads `rims/held.step` at the request's lip rule" in said[-1]
    assert "with 60% of each pane visible" in said[-1]


# The enclosure (mqucifer/print-shop#60)


def test_clearance_holds_a_lid_from_both_ends(bench: Any) -> None:
    """A lid's lip with 0.2 mm of play, lifted 0.5 mm off its seat, is in a range of 0.1 to
    0.3 mm; one with 0.6 mm of play reads its lift, 0.5, and is too loose. Seated, it touches,
    and the reply says how to read its play."""
    held = bench("clearance", "enclosure/tray.step", "enclosure/lid-lip-0p2-up.step",
                 "--min-gap", "0.1", "--max-gap", "0.3")  # fmt: skip
    assert held.verdict == "CLEAR", held.text
    assert only_pair(held)["gap_mesh_mm"] == pytest.approx(0.2, abs=0.005)
    loose = bench("clearance", "enclosure/tray.step", "enclosure/lid-lip-0p6-up.step",
                  "--min-gap", "0.1", "--max-gap", "0.3")  # fmt: skip
    assert loose.verdict == "TOO LOOSE" and loose.code == 1, loose.text
    assert only_pair(loose)["gap_mesh_mm"] == pytest.approx(0.5, abs=0.005)
    seated = bench("clearance", "enclosure/tray.step", "enclosure/lid-lip-0p2.step",
                   "--max-gap", "0.3")  # fmt: skip
    assert seated.verdict == "TOUCHING"
    assert any("run this again with --lift D" in n for n in seated.record["notes"])


def test_clearance_lifts_a_seated_lid_itself_so_the_need_is_on_the_printed_file(
    bench: Any,
) -> None:
    """mqucifer/print-shop#65: the printed lids, seated, read as the lifted copies do with
    `--lift 0.5`, and the reply says the lid was moved and its file wasn't. A lift that's the gap
    itself is said, and one no more than a limit is refused."""
    lift = ("--lift", "0.5", "--min-gap", "0.1", "--max-gap", "0.3")
    held = bench("clearance", "enclosure/tray.step", "enclosure/lid-lip-0p2.step", *lift)
    assert held.verdict == "CLEAR", held.text
    assert only_pair(held)["gap_mm"] == pytest.approx(0.2, abs=1e-4)
    assert held.numbers["lift"] == {"file": "lid-lip-0p2.step", "along": "z", "mm": 0.5}
    assert "lifted: lid-lip-0p2.step, moved 0.5 mm up along z before measuring" in held.text
    loose = bench("clearance", "enclosure/tray.step", "enclosure/lid-lip-0p6.step", *lift)
    assert loose.verdict == "TOO LOOSE", loose.text
    assert any("the least gap is the lift, 0.5 mm" in n for n in loose.record["notes"])
    short = host.run(
        ["clearance", "enclosure/tray.step", "enclosure/lid-lip-0p2.step", "--lift", "0.3",
         "--max-gap", "0.3"], bench.work)  # fmt: skip
    assert short.returncode == 3 and "lift by more than 0.3 mm" in short.stdout + short.stderr


def test_a_gap_drawn_on_a_curve_is_held_at_both_ends_by_the_exact_distance(bench: Any) -> None:
    """mqucifer/print-shop#65: on `eval-fit-2` a pane 0.25 mm from its pocket all round, round
    its corners too, was TOO CLOSE under `--min-gap 0.25`: the mesh's chords cut into the
    pocket's concave corners and read it short. On a STEP pair the verdict reads OCCT's exact
    distance, at both ends, so 0.25 passes and 0.2501 doesn't."""
    pair = ("clearance", "enclosure/curved-pocket.step", "enclosure/curved-pane.step")
    exact = bench(*pair, "--min-gap", "0.25", "--max-gap", "0.25")
    assert exact.verdict == "CLEAR", exact.text
    found = only_pair(exact)
    # The figure the limits judged, as it is (mqucifer/print-shop#72): 0.24999999999999853.
    assert found["gap_mm"] == pytest.approx(0.25, abs=1e-6) and found["gap_by"] == "occt"
    assert found["gap_mesh_mm"] <= 0.25
    assert bench(*pair, "--min-gap", "0.2501").verdict == "TOO CLOSE"
    assert bench(*pair, "--max-gap", "0.2499").verdict == "TOO LOOSE"


def test_a_gap_drawn_at_the_most_passes_and_a_range_the_wrong_way_round_is_refused(
    bench: Any,
) -> None:
    assert bench("clearance", "cube.step", "cube-gap-0p1.step", "--max-gap", "0.1").verdict == (
        "CLEAR"
    )
    assert bench("clearance", "cube.step", "cube-gap-0p1.step", "--max-gap", "0.09").verdict == (
        "TOO LOOSE"
    )
    done = host.run(
        ["clearance", "cube.step", "cube-gap-0p1.step", "--min-gap", "0.2", "--max-gap", "0.1"],
        bench.work,
    )
    assert done.returncode == 3 and "is over --max-gap" in done.stdout + done.stderr


def test_edges_reads_each_rounding_and_holds_a_radius(bench: Any) -> None:
    """Every edge rounded 2 mm: 2 passes, a rounding drawn at it, and 2.1 fails."""
    at = bench("edges", "enclosure/round2.step", "--min-radius", "2")
    assert at.verdict == "OK", at.text
    assert at.numbers["least_rounded_mm"] == pytest.approx(2.0, abs=0.001)
    assert at.numbers["least_radius_mm"] == pytest.approx(2.0, abs=0.001)
    assert at.numbers["edges"]["sharp_outside"] == 0
    assert any("a circle through the section" in s for s in at.record["second_check"])
    over = bench("edges", "enclosure/round2.step", "--min-radius", "2.1")
    assert over.verdict == "FAIL" and "under 2.1 mm" in over.record["why"]


def test_edges_names_each_sharp_edge_and_where(bench: Any) -> None:
    """Upright edges 3 mm, the top 1.5 and the bottom sharp: 8 sharp edges at z = -10."""
    answer = bench("edges", "enclosure/mixed.step", "--min-radius", "1.5")
    assert answer.verdict == "FAIL", answer.text
    sharp = answer.numbers["sharp_edges"]
    assert len(sharp) == 8
    assert {e["at"][2] for e in sharp} == {-10.0}
    assert {e["turn_deg"] for e in sharp} == {90.0}
    assert answer.numbers["least_radius_mm"] == 0.0
    assert answer.numbers["least_rounded_mm"] == pytest.approx(1.5, abs=0.001)
    assert "8 sharp outside edge(s)" in answer.record["why"]
    assert any("8 turn as the exact surface does" in s for s in answer.record["second_check"])


def test_edges_reads_an_open_tray_and_not_the_inside_of_a_closed_one(bench: Any) -> None:
    """Open, a finger meets the rim's 8 outside edges, its 4 inside and the post's top 4, and
    the 12 inside corners aren't read. Closed by its lid, nothing sharp is in reach: the seat is
    flush. A reference closes it the same, and isn't read."""
    tray = bench("edges", "enclosure/tray.step", "--min-radius", "2")
    assert tray.verdict == "FAIL"
    assert tray.numbers["edges"]["sharp_outside"] == 16
    assert tray.numbers["edges"]["inside_corners"] == 12
    closed = bench("edges", "enclosure/tray.step", "enclosure/tray-lid.step", "--min-radius", "2")
    assert closed.verdict == "OK", closed.text
    assert closed.numbers["edges"]["sharp_outside"] == 0
    given = bench("edges", "enclosure/tray.step", "references/tray-lid.step", "--min-radius", "2")
    assert given.verdict == "OK", given.text
    assert given.numbers["not_read"] == [{"file": "references/tray-lid.step", "why": "a reference"}]
    assert {r["file"] for r in given.numbers["rounded"]} == {"enclosure/tray.step"}
    assert bench("edges", "references/tray-lid.step").verdict == "NO ANSWER"


def test_edges_reads_the_least_of_each_group_and_of_a_place(bench: Any) -> None:
    """mqucifer/print-shop#65: a need names the upright corners' radius by its group, not by an
    index into a list a rebuild can reorder. `mixed` has its upright edges 3 mm, its top 1.5 and
    its bottom sharp. A box round one corner reads its upright rounding and the sharp foot
    beside it; facing -y reads the edges round the front face."""
    answer = bench("edges", "enclosure/mixed.step", "--box", "corner=15,10,-12,25,20,12",
                   "--facing", "front=-y")  # fmt: skip
    groups = answer.numbers["groups"]
    assert groups["upright"]["least_radius_mm"] == pytest.approx(3.0, abs=0.001)
    assert (groups["upright"]["sharp"], groups["upright"]["rounded"]) == (0, 4)
    assert groups["top"]["least_radius_mm"] == pytest.approx(1.5, abs=0.001)
    assert (groups["bottom"]["least_radius_mm"], groups["bottom"]["sharp"]) == (0.0, 8)
    assert groups["side"]["least_radius_mm"] is None
    corner, front = answer.numbers["selected"]["corner"], answer.numbers["selected"]["front"]
    assert corner["least_radius_mm"] == 0.0 and corner["rounded"] >= 1
    x, y, _ = corner["least_at"]
    assert 15 <= x <= 25 and 10 <= y <= 20, "where it's said is in the box"
    assert front["least_radius_mm"] == 0.0 and front["least_at"][1] == pytest.approx(-15.0)
    assert {r["group"] for r in answer.numbers["rounded"]} == {"upright", "top"}
    assert "groups.NAME.least_radius_mm" in answer.text and "as selected.corner" in answer.text
    twice = host.run(["edges", "enclosure/mixed.step", "--box", "a=0,0,0,1,1,1", "--facing",
                      "a=+z"], bench.work)  # fmt: skip
    assert twice.returncode == 3 and "a name of its own" in twice.stdout + twice.stderr


def test_rays_from_a_point_in_air_say_what_across_measures(bench: Any) -> None:
    """mqucifer/print-shop#65: on `eval-edges-1` rays from a rounded corner's centre, which lay
    in the box's hollow, were read as the corner's radius. The tray's corner centre is 1 mm from
    two inside walls: the nearest wall reads 1, and the least across 2√2, the hollow's width."""
    answer = bench("rays", "enclosure/tray.step", "--centre", "17,12,11")
    level = answer.numbers["levels"][0]
    assert level["start_in_material"] == 0.0
    assert level["nearest_wall_mm"] == pytest.approx(1.0, abs=0.01)
    assert level["across_mm"]["min"] == pytest.approx(2 * 2**0.5, abs=0.01)
    told = " ".join(answer.record["notes"])
    assert "the centre is in air, so `across` is the open space's width" in told
    assert "It isn't an outside corner's radius" in told and "`edges`" in told


def test_edges_says_a_rounding_stored_as_strips(bench: Any) -> None:
    """Each rounded corner as 16 flat strips: 17 sharp edges a corner, each turning under 6°."""
    answer = bench("edges", "enclosure/strips.step")
    assert answer.verdict == "OK", answer.text
    assert answer.numbers["faceted_edges"] == 68
    assert answer.numbers["rounded"] == []
    assert any("stored as flat strips" in n for n in answer.record["notes"])


# A flat layout, read in 2D (mqucifer/print-shop#61)


def _layout(work: Path, name: str, pieces: dict[str, Any]) -> str:
    """A layout file as a model's script writes it: GeoJSON or WKT outlines, by name."""
    (work / name).write_text(json.dumps({"pieces": pieces}))
    return name


def _circle(cx: float, cy: float, r: float, n: int = 256) -> list[list[float]]:
    import math

    ring = [[cx + r * math.cos(2 * math.pi * k / n), cy + r * math.sin(2 * math.pi * k / n)]
            for k in range(n)]  # fmt: skip
    return [*ring, ring[0]]


def test_a_layout_says_each_piece_its_least_width_its_tips_and_what_an_inset_leaves(
    bench: Any,
) -> None:
    """Planted pieces whose answers are arithmetic: two squares joined by a bar 1 mm wide, a ring
    3 mm wide, an equilateral triangle, a piece in two parts, and an arm 2 mm wide with a round
    end, which is no narrower than the arm."""
    import math

    # An arm 2 mm wide, 10 mm long, with a round end of radius 1.
    end = [[90 + math.sin(math.pi * k / 64), 1 - math.cos(math.pi * k / 64)] for k in range(1, 64)]
    pieces = {
        "dumbbell": {"type": "Polygon", "coordinates": [[[0, 0], [10, 0], [10, 4.5], [16, 4.5],
                     [16, 0], [26, 0], [26, 10], [16, 10], [16, 5.5], [10, 5.5], [10, 10], [0, 10],
                     [0, 0]]]},  # fmt: skip
        "ring": {"type": "Polygon", "coordinates": [_circle(40, 5, 8), _circle(40, 5, 5)[::-1]]},
        "triangle": {"type": "Polygon",
                     "coordinates": [[[60, 0], [70, 0], [65, 5 * math.sqrt(3)], [60, 0]]]},
        "apart": "MULTIPOLYGON (((0 20, 5 20, 5 25, 0 25, 0 20)), ((8 20, 13 20, 13 25, 8 25, "
        "8 20)))",
        "arm": {"type": "Polygon",
                "coordinates": [[[80, 0], [90, 0], *end, [90, 2], [80, 2], [80, 0]]]},
    }
    name = _layout(bench.work, "flat.json", pieces)
    answer = bench("layout", name, "--inset", "0.6", "--min-width", "0.9")
    rows = answer.numbers["pieces"]
    assert answer.verdict == "FAIL", answer.text
    assert answer.record["why"].count("sharp tip, 60°") == 3, "the triangle's tips, and no width"
    assert "dumbbell" not in answer.record["why"] and "arm" not in answer.record["why"]
    assert rows["dumbbell"]["least_width_mm"] == pytest.approx(1.0, abs=0.002)
    at = rows["dumbbell"]["least_width_at"]
    assert 10 <= at[0] <= 16 and at[1] == pytest.approx(5.0, abs=0.01), "across the bar"
    inset = rows["dumbbell"]["insets"]["0.6"]
    assert inset["parts_count"] == 2, "the bar is cut"
    assert [c["width_mm"] for c in inset["cut_at"]] == [pytest.approx(1.0, abs=0.002)]
    assert inset["cut_at"][0]["runs_mm"] == pytest.approx(6.0, abs=0.1), "one place, all the bar"
    assert rows["ring"]["least_width_mm"] == pytest.approx(3.0, abs=0.002)
    assert rows["ring"]["insets"]["0.6"]["least_width_mm"] == pytest.approx(1.8, abs=0.002)
    assert rows["triangle"]["least_width_mm"] is None and len(rows["triangle"]["tips"]) == 3
    assert rows["apart"]["parts_count"] == 2
    assert "piece apart: NOT one piece: 2 parts" in answer.text
    assert rows["arm"]["least_width_mm"] == pytest.approx(2.0, abs=0.002), "a round end isn't less"
    for row in rows.values():
        second = row["width_by_facing"]
        assert (second is None) == (row["least_width_mm"] is None)
        if second is not None:
            # The nearest facing point reads from cos(20°) of the ray to the ray, and the same
            # across parallel sides: an arm's round end is the one place here they differ.
            first = row["least_width_mm"]
            assert first * math.cos(math.radians(20)) - 0.1 <= second["width_mm"] <= first + 0.1
    assert rows["dumbbell"]["width_by_facing"]["width_mm"] == pytest.approx(1.0, abs=0.002)
    assert rows["ring"]["width_by_facing"]["width_mm"] == pytest.approx(3.0, abs=0.002)
    assert answer.numbers["overlaps"] == []
    picture = bench.work / answer.numbers["picture"]
    with png_size(picture) as (width, height):
        assert max(width, height) >= 1000
    assert len(answer.record["second_check"]) == len(pieces)

    told = bench("layout", _layout(bench.work, "bare.json", {}))
    assert told.verdict == "NO ANSWER" and '{"pieces": {NAME: OUTLINE' in told.record["why"]


# A mated pair's gaps by place, and a figure exactly at its limit (mqucifer/print-shop#72)

#: A box round the pane's +x edge, between its faces: its edge and the pocket's wall, and neither
#: face's play. One round the lip over that edge, above the pane's top face: its face play.
#: One round a rounded corner, between the faces.
EDGE = "edge=9.6,-3,0.1,10.6,3,1.1"
FACE = "face=9.2,-3,1.0,9.8,3,1.5"
CORNER = "corner=8.5,5.5,0.1,10,7,1.1"


def test_a_pairs_gaps_are_read_by_place_round_the_edge_and_round_a_face(bench: Any) -> None:
    """On `eval-fit-3` a pane sat in its pocket with 0.25 mm of play round its edge and 0.15 mm on
    its faces, and `clearance` read only 0.15, the least. On a pair of our own like it, a box round
    the edge reads 0.25, one round a face 0.15, and a rounded corner 0.25, OCCT and the mesh
    agreeing; facing +z reads the face play and +x the edge's. With places named, the range holds
    each place, and the pair's own least gap is read and not held."""
    answer = bench("clearance", "places/pocket.step", "places/pane.step", "--box", EDGE,
                   "--box", FACE, "--box", CORNER, "--facing", "top=+z", "--facing", "side=+x",
                   "--min-gap", "0.25", "--max-gap", "0.25")  # fmt: skip
    pair = only_pair(answer)
    assert pair["gap_mm"] == pytest.approx(0.15, abs=1e-6) and pair["verdict"] == "CLEAR"
    at = pair["places"]
    for name, gap in (("edge", 0.25), ("face", 0.15), ("corner", 0.25), ("top", 0.15),
                      ("side", 0.25)):  # fmt: skip
        assert at[name]["gap_mm"] == pytest.approx(gap, abs=1e-6), (name, answer.text)
        assert at[name]["gap_by"] == "occt"
        assert at[name]["gap_second_mm"] == pytest.approx(gap, abs=2 * 0.002 + 1e-4), name
    assert [at[n]["verdict"] for n in ("edge", "face", "corner")] == ["CLEAR", "TOO CLOSE", "CLEAR"]
    assert answer.verdict == "TOO CLOSE" and answer.code == 1, "a place's verdict counts"
    assert "as pairs.0.places.edge.gap_mm" in answer.text
    assert "the range is the play at those places" in answer.text
    assert answer.numbers["places"]["edge"] == {"box": [[9.6, -3.0, 0.1], [10.6, 3.0, 1.1]]}
    assert answer.numbers["places"]["top"] == {"facing": "+z"}
    assert not reports.unlike("clearance", answer.numbers), reports.unlike(
        "clearance", answer.numbers
    )
    edge = bench("clearance", "places/pocket.step", "places/pane.step", "--box", EDGE,
                 "--min-gap", "0.25", "--max-gap", "0.25")  # fmt: skip
    assert edge.verdict == "CLEAR" and edge.code == 0, edge.text
    close = bench("clearance", "places/pocket.step", "places/pane.step", "--box", EDGE,
                  "--min-gap", "0.2501")  # fmt: skip
    assert close.verdict == "TOO CLOSE", close.text


def test_a_place_on_an_stl_pair_reads_the_mesh_and_samples_it(bench: Any) -> None:
    answer = bench("clearance", "places/pocket.stl", "places/pane.stl", "--box", EDGE,
                   "--box", CORNER)  # fmt: skip
    at = only_pair(answer)["places"]
    assert at["edge"]["gap_by"] == "mesh"
    assert at["edge"]["gap_mm"] == pytest.approx(0.25, abs=1e-4)
    assert at["corner"]["gap_mm"] == pytest.approx(0.25, abs=2 * 0.002 + 1e-4)
    assert "points sampled on the mesh clipped by the box" in answer.text
    facing = bench("clearance", "places/pocket.stl", "places/pane.stl", "--facing", "up=+z")
    assert facing.verdict == "NO ANSWER" and "with --box" in facing.text


def test_a_box_round_a_clip_arm_reads_its_side_play_with_the_plate_seated(bench: Any) -> None:
    """On `eval-fan-1` the clip arms' side play couldn't be read apart from the seated plate's
    contact, and lifted, the barb overlapped. A box round an arm, clear of the seat, reads the
    side play with the plate seated; one at the seat reads its contact, 0."""
    answer = bench("clearance", "places/base.step", "places/plate.step",
                   "--box", "arm=9.8,-3,2.5,12,3,5", "--box", "seat=-5,-5,1.5,5,5,2.5")  # fmt: skip
    pair = only_pair(answer)
    assert pair["verdict"] == "TOUCHING"
    assert pair["places"]["arm"]["gap_mm"] == pytest.approx(0.3, abs=1e-6), answer.text
    assert pair["places"]["arm"]["verdict"] == "CLEAR"
    assert pair["places"]["seat"]["gap_mm"] == pytest.approx(0.0, abs=1e-6)
    assert pair["places"]["seat"]["verdict"] == "TOUCHING"
    assert answer.verdict == "TOUCHING" and answer.code == 0


def test_a_box_that_catches_no_surface_of_one_of_the_pair_says_which_and_gives_no_figure(
    bench: Any,
) -> None:
    inside = "inside=-15,-5,0.5,-14,-4,1.5"
    answer = bench("clearance", "places/base.step", "places/plate.step",
                   "--box", "arm=9.8,-3,2.5,12,3,5", "--box", inside)  # fmt: skip
    found = only_pair(answer)["places"]["inside"]
    assert found["gap_mm"] is None and found["verdict"] == "NOT CAUGHT"
    assert "base.step fills the box with material and plate.step lies all outside" in found["why"]
    assert answer.verdict == "NO ANSWER" and answer.code == 2, "no pair has a figure there"
    assert "second check: arm:" in answer.text, "the other places are still read and checked"
    twice = host.run(["clearance", "places/base.step", "places/plate.step", "--box",
                      "a=0,0,0,1,1,1", "--facing", "a=+z"], bench.work)  # fmt: skip
    assert twice.returncode == 3 and "a name of its own: a" in twice.stdout + twice.stderr
    flat = host.run(["clearance", "places/base.step", "places/plate.step", "--box",
                     "a=0,0,0,1,1,0"], bench.work)  # fmt: skip
    assert flat.returncode == 3 and "has no room inside it" in flat.stdout + flat.stderr


def test_pause_passes_a_room_exactly_at_its_limit_and_fails_past_it(bench: Any) -> None:
    """On `eval-fit-3` `pause` said "0.400 mm above the pane at the pause, over 0.4 mm": the room
    was 0.40000000000000036 by the floats that add up the layers. A 1.6 mm pane under the frame's
    ceiling at z=3 has that room exactly."""
    args = ("pause", "frame.step", "--pocket-z", "2", "--pane-thickness")
    at = bench(*args, "1.6", "--max-gap", "0.4", "--min-room", "0.4")
    assert at.verdict == "OK", at.text
    assert at.numbers["least_room_over_pane_mm"] == pytest.approx(0.4, abs=1e-6)
    over = bench(*args, "1.5999", "--max-gap", "0.4")
    assert over.verdict == "FAIL", over.text
    assert "0.4001 mm above the pane at the pause, over 0.4 mm" in over.text
    assert "Raise the pocket's floor by at least 0.0001 mm" in over.text
    under = bench(*args, "1.6001", "--min-room", "0.4")
    assert under.verdict == "FAIL", under.text
    assert "0.3999 mm above the pane at the pause, under the 0.4 mm asked for" in under.text


def test_thin_passes_a_wall_exactly_the_nozzles_width_and_a_body_exactly_the_least(
    bench: Any,
) -> None:
    """A wall 0.4 mm wide at a 0.4 mm nozzle read DISAGREE: its rays started 1e-5 mm inside it
    and didn't add that back. Its body is 824 mm³."""
    at = bench("thin", "wall-0p4.step", "--nozzle", "0.4", "--min-body", "824")
    assert at.verdict == "OK", at.text
    narrow = bench("thin", "wall-0p4.step", "--nozzle", "0.4001")
    assert narrow.verdict == "FAIL" and "the thinnest 0.4000 mm" in narrow.text, narrow.text
    small = bench("thin", "wall-0p4.step", "--min-body", "824.001")
    assert small.verdict == "FAIL" and "under 824.001 mm³" in small.text, small.text


def test_light_passes_a_share_exactly_at_its_limit_and_fails_past_it(bench: Any) -> None:
    files = ("light", "glass/frame.step", "glass/pane_a.step")
    share = bench(*files).numbers["least_open_pct"]
    assert bench(*files, "--min-open", repr(share)).verdict == "OK"
    past = bench(*files, "--min-open", repr(share + 1e-4))
    assert past.verdict == "FAIL", past.text


def test_thickness_wall_and_capture_pass_at_their_limit_with_their_readings_error(
    bench: Any,
) -> None:
    """Each reads on the mesh, and holds a figure at its limit within its stated error: 2 chords
    of 0.002 mm for `thickness` and `wall`, and for `capture` none past arithmetic's noise, as a
    straight lip reads exactly (mqucifer/print-shop#72's answer: those errors stay as they are)."""
    assert bench("thickness", "cube.step", "--max", "9.996", "--min", "10.004").verdict == "OK"
    assert bench("thickness", "cube.step", "--max", "9.9959").verdict == "FAIL"
    assert bench("thickness", "cube.step", "--min", "10.0041").verdict == "FAIL"
    hole = ("wall", "hang.step", "--hole", "50,121.5,2", "--min-wall")
    held = bench(*hole, "2.004")
    assert held.verdict == "OK" and "within the mesh's 0.004 mm" in held.text, held.text
    assert bench(*hole, "2.0041").verdict == "FAIL"
    assert capture(bench, "held.step", "--min-lip", "1.8").verdict == "OK"
    assert capture(bench, "held.step", "--min-lip", "1.8001").verdict == "FAIL"


def test_edges_passes_a_rounding_at_its_limit_with_its_readings_error(bench: Any) -> None:
    """A rounding drawn at R may read short of it by 0.5% of R: a block rounded 2 mm passes at
    2 / 0.995 mm and fails past it."""
    block = ("edges", "enclosure/round2.step", "--min-radius")
    radius = bench(*block, "2").numbers["least_rounded_mm"]
    held = bench(*block, repr(radius / 0.995))
    assert held.verdict == "OK" and "within 0.01005 mm" in held.text, held.text
    assert bench(*block, repr(radius / 0.995 + 1e-4)).verdict == "FAIL"


def test_layout_readback_and_rays_pass_at_their_limit_and_fail_past_it(bench: Any) -> None:
    name = _layout(bench.work, "bar.json", {"bar": "POLYGON ((0 0, 10 0, 10 1, 0 1, 0 0))"})
    width = bench("layout", name).numbers["least_width_mm"]
    assert bench("layout", name, "--min-width", repr(width)).verdict == "OK"
    assert bench("layout", name, "--min-width", repr(width + 1e-4)).verdict == "FAIL"
    cut = ("readback", "block.step", "block-seat.step")
    change = bench(*cut).numbers["change_mm3"]
    expect = ("--expect-delta", repr(change + 0.5))
    assert bench(*cut, *expect, "--tol", "0.5").verdict == "OK"
    assert bench(*cut, *expect, "--tol", "0.4999").verdict == "FAIL"
    seat = ("rays", "block-seat.step", "--centre", "30,20,16", "--d", "22")
    level = bench(*seat).numbers["levels"][0]["across_mm"]
    tol = max(22 - level["min"], level["max"] - 22)
    assert bench(*seat, "--tol", repr(tol)).verdict == "OK"
    # Past it the rays' span is out while the section's circle fit, the second method, may still
    # be in: FAIL or DISAGREE, and never OK.
    past = bench(*seat, "--tol", repr(tol - 1e-4))
    assert past.verdict in ("FAIL", "DISAGREE"), past.text


# What holds a bought part (mqucifer/print-shop#76)

HOOKS = ("clearance", "hold/hooks.step", "hold/fan.step", "--slide", "-z")
#: The same words every reply with a path gives, as the issue has them.
BACKWARDS = (
    "Read backwards, that is everything fan.step has to pass on its way in, so it is what has to "
    "bend, or be fitted afterwards"
)


def test_a_fan_on_hooks_slid_out_is_held_by_the_hooks_and_they_are_its_path(bench: Any) -> None:
    """A fan block 30 x 30 x 7.5 under a plate, four hooks 0.2 mm under its bottom face reaching
    1 mm in: slid down, its way out, it meets the hooks after 0.2 mm, at all four, and they're
    everything on its path, each reaching 1 mm in. The rays read the same."""
    answer = bench(*HOOKS, "--box", "east=13.5,-4,-1.5,15.5,4,0")
    assert answer.verdict == "HELD" and answer.code == 0, answer.text
    slide = answer.numbers["slide"]
    assert slide["first_mm"] == pytest.approx(0.2, abs=2 * 0.002 + 1e-4), answer.text
    assert slide["first_rays_mm"] == pytest.approx(0.2, abs=1e-4)
    assert slide["meets"] == ["hooks.step"] and slide["hold_mm"] == 1.0
    assert len(slide["contacts"]) == 4
    assert [c["in"] for c in slide["contacts"] if c["box"][0][0] > 13] == [["east"]]
    (path,) = slide["path"]
    assert path["part"] == "hooks.step" and len(path["pieces"]) == 4
    assert path["reach_mm"] == pytest.approx(1.0, abs=0.01)
    assert path["reach_rays_mm"] == pytest.approx(1.0, abs=0.01)
    assert path["box"] == [[-15.0, -15.0, -1.2], [15.0, 15.0, -0.2]]
    assert "fan.step first meets hooks.step after 0.2000 mm, as slide.first_mm" in answer.text
    assert BACKWARDS in answer.text and "in steps of 0.1 mm" in answer.text
    assert not reports.unlike("clearance", answer.numbers), reports.unlike(
        "clearance", answer.numbers
    )
    # A first contact at --hold holds, as any figure at its limit passes; past it, it doesn't.
    first = repr(slide["first_mm"])
    assert bench(*HOOKS, "--hold", first).verdict == "HELD"
    loose = bench(*HOOKS, "--hold", "0.1")
    assert loose.verdict == "NOT HELD" and loose.code == 1, loose.text
    assert "more than 0.1. Bring what holds it within 0.1 mm" in loose.text


def test_a_lid_held_by_snaps_says_its_reach_is_from_its_outline_not_a_bend(bench: Any) -> None:
    """A lid whose hooks catch 0.8 mm under ledges 2 mm inside its footprint: slid off, the ledges
    hold it after 0.2 mm, and each reaches 3 mm in from the lid's edge. The reply says that figure
    is from the outline, and not how far anything bends (mqucifer/print-shop#82's review)."""
    answer = bench("clearance", "hold/snap-base.step", "hold/snap-lid.step", "--slide", "+z")
    assert answer.verdict == "HELD" and answer.code == 0, answer.text
    slide = answer.numbers["slide"]
    assert slide["first_mm"] == pytest.approx(0.2, abs=2 * 0.002 + 1e-4)
    (path,) = slide["path"]
    assert path["part"] == "snap-base.step" and len(path["pieces"]) == 2
    assert path["reach_mm"] == pytest.approx(3.0, abs=0.01), answer.text
    assert path["pieces"][1]["box"] == [[17.0, -3.5, 12.0], [17.8, 3.5, 13.0]]
    said = "reaching 3.000 mm in from the edge of snap-lid.step's outline seen along z"
    assert said in answer.text
    assert "It isn't how far anything bends" in answer.text


def test_toes_inside_the_frame_overlap_where_they_lie_and_hold_nothing(bench: Any) -> None:
    """The design run's fault, on parts of our own: toes 1 mm into the fan's frame at its top
    face, 12 mm³, taken for a catch. The overlap is said first, and the fan slides out."""
    answer = bench("clearance", "hold/toes.step", "hold/fan.step", "--slide", "-z")
    assert answer.verdict == "NOT HELD" and answer.code == 1, answer.text
    lines = answer.text.splitlines()
    assert lines[1].startswith("OVERLAP WHERE IT LIES: fan.step | toes.step: 12.000 mm³"), lines
    assert "An overlap is never a hold" in lines[1]
    assert "an overlap is never a hold; sliding -z, it leaves without meeting anything" in lines[0]
    slide = answer.numbers["slide"]
    assert slide["overlaps"][0]["overlap_mm3"] == pytest.approx(12.0, abs=1e-3)
    assert slide["overlaps"][0]["box"] == [[-15.0, -15.0, 7.0], [15.0, 15.0, 7.5]]
    assert slide["first_mm"] is None and slide["path"] == []


def test_a_plain_plate_and_a_lid_on_its_tray_are_not_held(bench: Any) -> None:
    """Nothing under the fan, and a lid whose lip only fits its walls: both slide out. The bench
    doesn't model friction, and says so."""
    plain = bench("clearance", "hold/plain.step", "hold/fan.step", "--slide", "-z")
    assert plain.verdict == "NOT HELD", plain.text
    assert "fan.step leaves without meeting anything" in plain.text
    lid = bench("clearance", "enclosure/tray.step", "enclosure/lid-lip-0p2.step", "--slide", "+z")
    assert lid.verdict == "NOT HELD" and lid.numbers["slide"]["first_mm"] is None, lid.text
    assert "The bench doesn't model friction" in lid.text


def test_a_fan_on_feet_in_its_pocket_is_held_at_0p1_by_both_methods(bench: Any) -> None:
    """mqucifer/print-shop#84, on parts of our own: a fan block with round holes, its sides on its
    pocket's walls, and four feet 0.1 mm under its bottom face. The sides give the step's band
    its chords, and the step and halving read 0.14, so it was `DISAGREE`. Now both read 0.1."""
    answer = bench("clearance", "hold/feet.step", "hold/holed-fan.step", "--slide", "-z")
    assert answer.verdict == "HELD" and answer.code == 0, answer.text
    slide = answer.numbers["slide"]
    assert slide["first_mm"] == pytest.approx(0.1, abs=2 * 0.002 + 1e-4), answer.text
    assert slide["first_rays_mm"] == pytest.approx(0.1, abs=1e-4)
    assert slide["meets"] == ["feet.step"] and len(slide["contacts"]) == 4
    assert "DISAGREE" not in answer.text and not answer.record["notes"], answer.text
    assert "holed-fan.step first meets feet.step after 0.1000 mm" in answer.text


def test_two_methods_that_differ_on_a_distance_alone_keep_their_verdict(bench: Any) -> None:
    """mqucifer/print-shop#84. Planted on the hooks by making one method read otherwise, in the
    process only (`bench_cases/planted_slide.py`). The step and halving 0.05 mm late, both within
    --hold, at the same four hooks: `HELD`, with both figures and where. Past --hold for one and
    not the other, rays that meet nothing, or rays that first meet the hooks somewhere no contact
    of the step's is: still `DISAGREE`."""
    done = host.run(["planted_slide.py"], bench.work, python=True)
    assert done.returncode == 0, done.stdout + done.stderr
    found = json.loads(done.stdout.strip().splitlines()[-1])
    agreed = found["agreed"]
    assert agreed["verdict"] == "HELD" and agreed["code"] == 0, agreed["text"]
    assert agreed["first_mm"] == pytest.approx(0.25, abs=0.005)
    assert agreed["first_rays_mm"] == pytest.approx(0.2, abs=1e-4)
    said = (
        "both methods find the first contact at east, north, south, west; 0.2000 mm by the rays "
        "and 0.2500 by the step and halving, and both read HELD against --hold 1 mm, so the "
        "verdict stands: their distances differ, not their answer"
    )
    assert said in agreed["text"].splitlines()[0], agreed["text"]
    assert "at the same 4 places on hooks.step; 0.2000 mm" in found["agreed_unnamed"]["text"]
    differ = found["verdicts_differ"]
    assert differ["verdict"] == "DISAGREE" and differ["code"] == 2, differ["text"]
    assert "the step and halving read NOT HELD at 0.2500 mm, the rays HELD at 0.2000" in (
        differ["text"]
    )
    blind = found["rays_meet_nothing"]
    assert blind["verdict"] == "DISAGREE", blind["text"]
    assert "the step and halving say it's met after 0.2000 mm, the rays never" in blind["text"]
    elsewhere = found["rays_elsewhere"]
    assert elsewhere["verdict"] == "DISAGREE", elsewhere["text"]
    assert "the rays first meet hooks.step at (0, 0, 7.5), outside every box" in elsewhere["text"]
    # CI's x86 read `hold/feet`'s walls on the block's sides as a sliver joined to each foot, and
    # its first contacts ran up the walls: walls 1e-6 mm into the block plant it on any machine.
    assert found["sliver_contacts"] == [
        [[-15.0, -4.0, -0.12], [-14.5, 4.0, -0.1]],
        [[-4.0, -15.0, -0.12], [4.0, -14.5, -0.1]],
        [[-4.0, 14.5, -0.12], [4.0, 15.0, -0.1]],
        [[14.5, -4.0, -0.12], [15.0, 4.0, -0.1]],
    ]


def test_a_held_fan_whose_way_in_is_blocked_says_so(bench: Any) -> None:
    """mqucifer/print-shop#100, on parts of our own: a fan block in a pocket with a bump 0.2 mm
    under it reaching 0.5 mm in, and a wall of the same part across its way in, 3.75 mm into the
    path. Sliding out it's `HELD` at the bump, and the wall is named as blocking the way in, by
    both methods. Without the wall it's `HELD` with nothing blocking."""
    walled = bench("clearance", "hold/bump-walled.step", "hold/fan.step", "--slide", "-z")
    assert walled.verdict == "HELD" and walled.code == 0, walled.text
    slide = walled.numbers["slide"]
    assert slide["first_mm"] == pytest.approx(0.2, abs=2 * 0.002 + 1e-4), walled.text
    assert slide["catch_mm"] == pytest.approx(0.5, abs=0.01)
    (blocked,) = slide["blocked"]
    assert blocked["part"] == "bump-walled.step"
    assert blocked["box"] == [[-15.0, -15.0, -3.0], [-11.25, 15.0, -2.0]]
    assert blocked["reach_mm"] == pytest.approx(3.75, abs=0.01)
    assert blocked["reach_rays_mm"] == pytest.approx(3.75, abs=0.05)
    first = walled.text.splitlines()[0]
    assert (
        "but the way in is blocked: bump-walled.step's piece at (-15, -15, -3) to (-11.25, 15, -2) "
        "reaches 3.75 mm into the path, past the catch's 0.50; fan.step can't be fitted this way "
        "unless it bends or is fitted afterwards"
    ) in first, first
    assert "BLOCKED WAY IN: fan.step meets the catch first" in walled.text
    assert "DISAGREE" not in walled.text and not walled.record["notes"], walled.text
    assert not reports.unlike("clearance", walled.numbers)
    open_ = bench("clearance", "hold/bump.step", "hold/fan.step", "--slide", "-z")
    assert open_.verdict == "HELD" and open_.code == 0, open_.text
    assert open_.numbers["slide"]["blocked"] == [] and "blocked" not in open_.text, open_.text
    assert open_.numbers["slide"]["catch_mm"] == pytest.approx(0.5, abs=0.01)
    assert not open_.record["notes"], open_.text
    # Met within the block's 7.5 mm length past the bump: no room to set it in before the wall.
    assert slide["length_mm"] == pytest.approx(7.5, abs=1e-3)
    assert blocked["met_mm"] == pytest.approx(2.0, abs=2 * 0.002 + 1e-4), walled.text
    assert blocked["met_rays_mm"] == pytest.approx(2.0, abs=1e-3)
    assert slide["room"] == []


def test_a_wall_past_the_held_parts_length_leaves_room_to_set_it_in(bench: Any) -> None:
    """The operator's review of mqucifer/print-shop#100: a fan 30 mm long held by a bump in an
    upside-down lid met the lid's far wall after 44.9 mm, and was read as blocked, though it goes
    in set down between the two. Here the same wall 8 mm down, past the block's 7.5 mm length from
    the bump at 0.2: `HELD`, nothing blocking, and the wall said to leave room."""
    roomy = bench("clearance", "hold/bump-roomy.step", "hold/fan.step", "--slide", "-z")
    assert roomy.verdict == "HELD" and roomy.code == 0, roomy.text
    slide = roomy.numbers["slide"]
    assert slide["blocked"] == [] and "way in is blocked" not in roomy.text, roomy.text
    (room,) = slide["room"]
    assert room["box"] == [[-15.0, -15.0, -9.0], [-11.25, 15.0, -8.0]]
    assert room["met_mm"] == pytest.approx(8.0, abs=2 * 0.002 + 1e-4), roomy.text
    assert room["met_rays_mm"] == pytest.approx(8.0, abs=1e-3)
    assert room["reach_mm"] == pytest.approx(3.75, abs=0.01)
    assert (
        "room: bump-roomy.step's piece at (-15, -15, -9) to (-11.25, 15, -8) is met after 8.00 mm, "
        "past fan.step's 7.50 mm length along z from the catch at 0.20 mm: there's room to set "
        "fan.step in before it, so it isn't in the way"
    ) in roomy.text, roomy.text
    assert "DISAGREE" not in roomy.text and not roomy.record["notes"], roomy.text
    assert not reports.unlike("clearance", roomy.numbers), reports.unlike(
        "clearance", roomy.numbers
    )


def test_a_slide_takes_two_files_and_no_gap_range(bench: Any) -> None:
    for args, says in (
        (("hold/fan.step", "--slide", "-z"), "takes two files or more"),
        ((*HOOKS[1:], "--min-gap", "0.1"), "and --min-gap its play"),
        (("hold/hooks.step", "hold/fan.step", "--hold", "1"), "add --slide"),
        ((*HOOKS[1:], "--facing", "top=+z"), "give it as --box"),
    ):
        done = host.run(["clearance", *args], bench.work)
        assert done.returncode == 3 and says in done.stdout + done.stderr, (args, done.stderr)


# A hold by a separate body, and a mesh split into bodies (mqucifer/print-shop#122)

#: A block in a channel, its way out up, under a ledge 0.2 mm over it (`bench_cases`).
def unread(bench: Any, *args: str) -> Answer:
    """`clearance` over the planted parts it can't read (mqucifer/print-shop#244)."""
    files = [f"untrusted/{a}" if a.endswith((".step", ".stl")) else a for a in args]
    answer = bench("clearance", *files)
    assert reports.unlike("clearance", answer.numbers) == []
    return answer  # type: ignore[no-any-return]


@pytest.mark.parametrize(
    "args",
    [("inward.stl", "block.step"),
     ("inward.stl", "block.step", "--box", "B=-5,-5,38,25,25,50"),
     ("block.step", "inward.stl", "--slide", "+z"),
     ("crossed.stl", "in-lobe.step"),
     ("crossed.stl", "in-lobe.step", "--box", "B=5,17.5,1,8,20.5,9")],
)  # fmt: skip
def test_a_negative_overlap_past_its_band_is_never_quiet(bench: Any, args: tuple[str, ...]) -> None:
    """mqucifer/print-shop#244: a surface facing inward, all of it or where it crosses itself,
    gave an overlap under nothing, which read `TOUCHING`. It's a disagreement, naming the part
    and the figure."""
    answer = unread(bench, *args)
    assert answer.verdict == "DISAGREE" and answer.code == 2, answer.text
    culprit = "inward.stl" if "inward.stl" in args else "crossed.stl"
    assert f"{culprit}'s surface can't be trusted" in answer.record["why"], answer.record["why"]
    pair = answer.numbers["pairs"][0]
    assert pair["verdict"] == "DISAGREE" and pair["overlap_mesh_mm3"] < -pair["overlap_band_mm3"]
    assert f"{pair['overlap_mesh_mm3']:.3f} mm³ by the mesh" in answer.record["why"]
    if culprit == "inward.stl":
        assert pair["overlap_mesh_mm3"] == pytest.approx(-3200, abs=0.1)
        assert pair["overlap_band_mm3"] == pytest.approx(0.032, abs=1e-3), "from its size"
    for place in pair.get("places", {}).values():
        assert place["verdict"] == "DISAGREE"


def test_a_negative_overlap_along_a_slide_is_never_a_hold(bench: Any) -> None:
    answer = unread(bench, "crossed.stl", "at-lobe.step", "--slide", "-y", "--hold", "10")
    assert answer.numbers["pairs"][0]["verdict"] == "CLEAR", "apart where they lie"
    assert answer.verdict == "DISAGREE", answer.text
    assert answer.numbers["slide"]["verdict"] == "DISAGREE"
    assert "less than nothing" in answer.record["why"]
    assert "crossed.stl's surface can't be trusted" in answer.record["why"]


def test_a_part_that_can_t_be_read_gives_no_quiet_verdict(bench: Any) -> None:
    """By `info`'s rule, in its words. An overlap every method finds is still the answer."""
    loft = unread(bench, "unclosed-loft.step", "beside.step")
    assert loft.verdict == "NO ANSWER" and loft.code == 2, loft.text
    said = bench("info", "untrusted/unclosed-loft.step").record["why"]
    assert "surface isn't closed" in said and loft.record["why"].startswith(said)
    assert loft.numbers["pairs"][0]["verdict"] == "NO ANSWER"
    assert loft.numbers["pairs"][0]["gap_mm"] > 100, "the figures stay beside the refusal"
    far = unread(bench, "inward.stl", "beside.step")
    assert far.verdict == "NO ANSWER" and "faces inward" in far.record["why"], far.text
    boxed = unread(bench, "unclosed-loft.step", "beside.step", "--box", "B=0,0,20,130,130,50")
    assert boxed.verdict == "NO ANSWER", boxed.text
    place = boxed.numbers["pairs"][0]["places"]["B"]
    assert place["verdict"] == "NO ANSWER" and "isn't closed" in place["why"]
    slid = unread(bench, "beside.step", "inward.stl", "--slide", "+z")
    assert slid.verdict == "NO ANSWER", slid.text
    assert slid.numbers["slide"]["verdict"] == "NO ANSWER", "nor NOT HELD"
    assert "no hold to rely on" in slid.text
    found = unread(bench, "unclosed-loft.step", "block.step")
    assert found.verdict == "INTERFERE", found.text
    assert "found by every one, though a part can't be read" in found.text


def test_a_hold_beside_a_part_that_can_t_be_read_isn_t_held(bench: Any) -> None:
    held = bench("clearance", "bodies/channel-joined.step", *BLOCK)
    assert held.verdict == "HELD", held.text
    beside = bench(
        "clearance", "bodies/channel-joined.step", "untrusted/inward-away.stl", *BLOCK
    )
    assert beside.verdict == "NO ANSWER" and "faces inward" in beside.record["why"], beside.text
    assert beside.numbers["slide"]["verdict"] == "NO ANSWER"


def test_a_need_that_takes_touching_or_held_fails_on_a_part_that_can_t_be_read(bench: Any) -> None:
    for command in (
        "clearance untrusted/inward.stl untrusted/block.step",
        "clearance untrusted/block.step untrusted/inward.stl --slide +z",
        "clearance untrusted/unclosed-loft.step untrusted/beside.step",
    ):
        answer = bench(*command.split())
        quiet = ["CLEAR", "TOUCHING", "HELD"]
        need = Need("fit", "it fits", "chosen", "bench", command=command, verdicts=quiet)
        assert not needs.judge(need, answer.code, answer.text, answer.record).passed, command


def test_what_can_be_read_reads_as_it_did(bench: Any) -> None:
    for name in ("good.step", "good-mesh.stl"):
        answer = unread(bench, name, "block.step")
        assert answer.verdict == "INTERFERE", answer.text
        assert answer.numbers["pairs"][0]["overlap_mesh_mm3"] == pytest.approx(3200, abs=0.01)
        assert answer.numbers["pairs"][0]["untrusted"] == []
        assert unread(bench, name, "on-top.step").verdict == "TOUCHING"
    meet = unread(bench, "crossed.stl", "on-lobe.step")
    pair = meet.numbers["pairs"][0]
    assert -pair["overlap_band_mm3"] <= pair["overlap_mesh_mm3"] <= 0, meet.text
    assert meet.verdict == "TOUCHING", "under nothing inside the band: two faces that only meet"
    # An STL's enclosed hollow splits off as a body that faces inward, and was never quiet.
    assert unread(bench, "hollow.stl", "beside.step").verdict == "DISAGREE"


BLOCK = ("bodies/block.step", "--slide", "+z")
SEPARATE = "HELD BY A SEPARATE BODY"


def test_a_mesh_of_two_bodies_with_an_open_seam_is_split_and_the_slide_answers(bench: Any) -> None:
    """In an eval `clearance --slide` on a file of 2 bodies gave no answer, twice: trimesh fills a
    body's open seam as it splits a mesh, with networkx, and `print-shop/bench:0.12` had none. On
    0.12 each of these read `NO ANSWER: ModuleNotFoundError: No module named 'networkx'`. A hole
    is filled, said, and the slide reads; a T-junction's hole has no area, nothing fills it, and
    the bench says which body isn't closed."""
    answer = bench("clearance", "bodies/channel-seam.stl", *BLOCK)
    assert "networkx" not in answer.text and answer.verdict != "NO ANSWER", answer.text
    (bodies,) = answer.numbers["bodies"]
    assert bodies["file"] == "channel-seam.stl" and bodies["bodies"] == 2, answer.text
    assert answer.verdict == SEPARATE and answer.code == 1, answer.text
    (apart,) = answer.numbers["slide"]["separate"]
    assert apart["part"] == "channel-seam.stl#2" and apart["gap_mm"] == pytest.approx(2.0, abs=1e-3)
    assert answer.numbers["slide"]["first_mm"] == pytest.approx(0.2, abs=2 * 0.002 + 1e-4)
    assert "channel-seam.stl's mesh has edges with one face, an open seam" in answer.text
    assert "The file is as it was" in answer.text
    tee = bench("clearance", "bodies/channel-tee.stl", *BLOCK)
    assert tee.verdict == "NO ANSWER" and "networkx" not in tee.text, tee.text
    assert tee.record["why"].startswith("channel-tee.stl#2 isn't a closed surface"), tee.text


@pytest.mark.parametrize("channel", ["channel-loose.step", "channel-loose.stl"])
def test_a_hold_by_a_body_joined_to_nothing_in_its_file_isnt_held(bench: Any, channel: str) -> None:
    """In an eval a ledge built in a channel, off the wall it should have joined, stayed a second
    body, and `--slide` read it `HELD` six times: the reply's lead said 2 bodies, and the need on
    `HELD` passed. Here the ledge is 2 mm off the wall, 0.2 mm over the block: before, `HELD`."""
    answer = bench("clearance", f"bodies/{channel}", *BLOCK)
    assert answer.verdict == SEPARATE and answer.code == 1, answer.text
    slide = answer.numbers["slide"]
    assert slide["meets"] == [f"{channel}#2"]
    (apart,) = slide["separate"]
    assert apart == {
        "part": f"{channel}#2",
        "file": channel,
        "bodies": 2,
        "nearest": f"{channel}#1",
        "gap_mm": apart["gap_mm"],
        "pair": 0,
    }
    pair = answer.numbers["pairs"][0]
    assert {pair["a"], pair["b"]} == {f"{channel}#1", f"{channel}#2"}
    assert apart["gap_mm"] == pair["gap_mm"] == pytest.approx(2.0, abs=1e-3)
    assert answer.record["why"].startswith(
        f"sliding +z, it first meets {channel}#2 after 0.2000 mm, within --hold 1 mm, but "
        f"{channel}#2 is a separate body, one of {channel}'s 2, joined to nothing else in it; "
        f"{channel}: 2 bodies; "
    ), answer.record["why"]
    assert f"{SEPARATE}: block.step is held by a body joined to nothing else" in answer.text
    assert f"its least gap to {channel}#1 is 2.0000 mm, as pairs.0.gap_mm" in answer.text
    assert not reports.unlike("clearance", answer.numbers), reports.unlike(
        "clearance", answer.numbers
    )
    # A need keyed on HELD isn't met, and none may ask for this verdict.
    command = f"clearance bodies/{channel} {' '.join(BLOCK)}"
    held = Need("hold", "x", "chosen", "bench", command=command, verdicts=["HELD"])
    read = needs.judge(held, answer.code, answer.text, answer.record)
    assert not read.passed and read.why.startswith(f"{SEPARATE}, and it must be HELD"), read.why
    # Past --hold, it's NOT HELD as before: nothing holds it within reach, separate or not.
    far = bench("clearance", f"bodies/{channel}", *BLOCK, "--hold", "0.1")
    assert far.verdict == "NOT HELD" and far.numbers["slide"]["separate"] == [], far.text


def test_a_hold_by_a_joined_body_or_by_a_part_in_its_own_file_reads_as_before(bench: Any) -> None:
    """The controls. The ledge run out to the wall is one body with it: `HELD`, its reply word for
    word as `print-shop/bench:0.12` gave it. The channel and the ledge as two files, parts meant to
    be apart and each passed on its own: `HELD` by the ledge, as before."""
    joined = bench("clearance", "bodies/channel-joined.step", *BLOCK)
    assert joined.verdict == "HELD" and joined.code == 0, joined.text
    assert joined.text.startswith(
        "verdict: HELD: sliding +z, it first meets channel-joined.step after 0.2000 mm, within "
        "--hold 1 mm; 1 pair(s): 1 touching\n"
        "hold: sliding +z, block.step first meets channel-joined.step after 0.2000 mm, as "
        "slide.first_mm, against --hold 1 mm: channel-joined.step holds it\n"
    ), joined.text
    assert joined.numbers["slide"]["separate"] == [] and "bodies" not in joined.numbers
    assert "separate body" not in joined.text
    apart = bench("clearance", "bodies/channel.step", "bodies/ledge.step", *BLOCK)
    assert apart.verdict == "HELD" and apart.code == 0, apart.text
    assert apart.numbers["slide"]["meets"] == ["ledge.step"]
    assert apart.numbers["slide"]["separate"] == [] and "bodies" not in apart.numbers
    assert SEPARATE not in apart.text


# A slide whose first contact is a tie round a ring (mqucifer/print-shop#135)

RING = ("clearance", "ring/channel.step")


def test_a_strip_caught_all_round_by_a_ring_ledge_is_held_and_runs_round(bench: Any) -> None:
    """A sloped ledge meets a strip's top edge all round at one height: both methods catch it
    after 0.8 mm, and the reply says the contact runs round the strip."""
    answer = bench(*RING, "ring/strip.step", "--slide", "+z")
    assert answer.verdict == "HELD" and answer.code == 0, answer.text
    slide = answer.numbers["slide"]
    assert slide["first_rays_mm"] == pytest.approx(0.8, abs=1e-4)
    assert slide["first_mm"] == pytest.approx(0.8, abs=0.02), answer.text
    assert slide["round"] == ["channel.step"] and slide["tie"] is False
    assert "the first contact with channel.step runs round strip.step" in answer.text
    # A face with holes met whole encloses only the moving part's holes: it doesn't run round.
    face = bench("clearance", "hold/plain.step", "hold/holed-fan.step", "--slide", "+z")
    assert face.verdict == "HELD" and face.numbers["slide"]["round"] == [], face.text
    assert "runs round" not in face.text


def test_a_patch_of_a_ring_no_ray_first_met_is_a_tie_not_a_disagreement(bench: Any) -> None:
    """In an eval the step and halving read a 0.03 mm patch of the ring that no ray's first point
    fell in, and `--slide` was `DISAGREE` four times, though both methods caught the strip within
    the chords. Planted on the ring (`bench_cases/planted_tie.py`): the patch is a first contact
    all the same, as the rays meet it within the tie band, and the hold is read. A patch up the
    slope, which the rays meet only past the band, and the step and halving 0.05 mm late, past
    the band from the rays, are still `DISAGREE`."""
    done = host.run(["planted_tie.py"], bench.work, python=True)
    assert done.returncode == 0, done.stdout + done.stderr
    found = json.loads(done.stdout.strip().splitlines()[-1])
    tie = found["patch_on_the_ring"]
    assert tie["verdict"] == "HELD" and tie["code"] == 0, tie["text"]
    assert tie["tie"] is True and tie["contacts"] == 2 and tie["round"] == ["channel.step"]
    assert tie["first_rays_mm"] == pytest.approx(0.8, abs=1e-4)
    said = (
        "both methods find the first contact at one height round strip.step: a tie, its 2 places "
        "on channel.step each met within 0.02 mm of the first by both methods, so any is as first "
        "as another; 0.8000 mm by the rays"
    )
    assert said in tie["text"].splitlines()[0], tie["text"]
    assert "DISAGREE" not in tie["text"], tie["text"]
    up = found["patch_up_the_slope"]
    assert up["verdict"] == "DISAGREE" and up["code"] == 2, up["text"]
    assert re.search(
        r"where the rays find no first contact, and the rays meet it there only after 1\.0\d+ "
        r"mm, past the 0\.02 mm tie band from 0\.8000",
        up["text"],
    ), up["text"]
    late = found["patch_read_late"]
    assert late["verdict"] == "DISAGREE" and late["code"] == 2, late["text"]
    assert "where the rays find no first contact:" in late["text"], late["text"]
    assert late["tie"] is False


def test_a_catch_that_widens_round_a_thin_band_is_held_where_the_rays_read_it(bench: Any) -> None:
    """mqucifer/print-shop#143. In an eval a catch ring 0.2 mm over a strip's top edge, all round a
    letter, read `DISAGREE`: the rays after 0.2000 mm, the step and halving after 0.2263, at a
    first spot no ray first met. The strip touched the channel's walls, so the step read its
    contact back along the overlap's growth, by its slope; the catch's underside sloped, so the
    growth widened, and the slope read it late. Here the same, on parts of our own
    (`catch/`): main read 0.2626 and `DISAGREE` at a tooth of the catch. Followed back by its
    curve, the step reads what the rays do, within the chords: `HELD`, at the larger of the two,
    and the reply says the contact runs round the band, along its outline."""
    answer = bench("clearance", "catch/channel.step", "catch/strip.stl", "--slide", "+z")
    assert answer.verdict == "HELD" and answer.code == 0, answer.text
    slide = answer.numbers["slide"]
    assert slide["first_rays_mm"] == pytest.approx(0.2, abs=1e-4)
    # The larger of the two, and within the fine mesh's chords of the rays'.
    assert slide["first_rays_mm"] <= slide["first_mm"] <= 0.2 + 2 * 0.002 + 1e-4, answer.text
    assert "DISAGREE" not in answer.text and not answer.record["notes"], answer.text
    # Six places, three of them teeth 0.03 mm long: in stretches, along 98% of the outline.
    assert len(slide["contacts"]) == 6 and slide["tie"] is False
    sizes = [max(h - lo for lo, h in zip(*c["box"], strict=True)) for c in slide["contacts"]]
    teeth = [size for size in sizes if size < 0.05]
    assert len(teeth) == 3, slide["contacts"]
    assert slide["round"] == ["channel.step"]
    assert slide["round_along"]["channel.step"] == pytest.approx(0.98, abs=0.01)
    said = (
        "the first contact with channel.step runs round strip.stl: seen along z its 6 places lie "
        "along 98% of strip.stl's outline"
    )
    assert said in answer.text, answer.text


def test_a_catch_round_a_band_read_past_the_tie_band_is_still_a_disagreement(bench: Any) -> None:
    """mqucifer/print-shop#143. The same catch with the step and halving planted 0.05 mm late
    (`bench_cases/planted_tie.py`): the two distances are past the tie band, and a tooth is a
    first spot of the step's that no ray first met, so it's `DISAGREE`, as before."""
    done = host.run(["planted_tie.py"], bench.work, python=True)
    assert done.returncode == 0, done.stdout + done.stderr
    late = json.loads(done.stdout.strip().splitlines()[-1])["catch_read_late"]
    assert late["verdict"] == "DISAGREE" and late["code"] == 2, late["text"]
    assert late["first_mm"] - late["first_rays_mm"] > 0.02 and late["tie"] is False
    assert "where the rays find no first contact:" in late["text"], late["text"]
    assert "runs round" not in late["text"], late["text"]


def test_a_ring_caught_at_hold_by_one_method_and_past_it_by_the_other_says_how_to_hold(
    bench: Any,
) -> None:
    """The same eval hit a hold straddling `--hold`: one method `HELD` at 1.0000, the other
    `NOT HELD` just past it. Neither reading is loosened, so it stays `DISAGREE`, and the reply
    says the two are one contact at the limit, and to bring it inside by the tie band."""
    answer = bench(*RING, "ring/strip-at-hold.step", "--slide", "+z")
    assert answer.verdict == "DISAGREE" and answer.code == 2, answer.text
    slide = answer.numbers["slide"]
    assert slide["first_mm"] > 1.0 and slide["first_rays_mm"] == pytest.approx(1.0, abs=1e-4)
    assert re.search(
        r"the step and halving read NOT HELD at 1\.0\d+ mm, the rays HELD at 1\.0000, against "
        r"--hold 1 mm\. The two are within 0\.02 mm of each other, one first contact, and it lies "
        r"on --hold within the readings' tie band: bring what holds it more than 0\.02 mm inside "
        r"--hold 1 mm, and both read HELD",
        answer.text,
    ), answer.text
    inside = bench(*RING, "ring/strip-at-hold.step", "--slide", "+z", "--hold", "1.03")
    assert inside.verdict == "HELD", inside.text


# A stop's reading of downward faces, by the print loop's own function
# (mqucifer/print-shop#147)


def test_a_stop_reads_a_flat_ledge_and_passes_a_sloped_one_on_the_part_as_the_bench_lays_it(
    bench: Any,
) -> None:
    """The stop's own reading, end to end: the bench lays each STEP file on its side and meshes
    it, in the image, and `features.overhang_to_support` reads the mesh here. A tray whose ledge
    has a flat underside (`ledge/tray-flat`), in a request that says no supports, doesn't pass;
    the same with a 45 degree underside does; and turned over, each is read on that side, said
    where in the file's own coordinates."""
    box = Box(bench.work)
    files = ["ledge/tray-flat.step", "ledge/tray-sloped.step", "references/given.step"]
    said = 'the request says "It prints with no supports."'
    kept = bench.work / "ledge-kept"
    flat, sloped = downward.read(
        box, files, {}, bench.work, kept, {"ledge/tray-flat.step": said, files[1]: said}
    )
    assert flat.check == "downward" and flat.file == "ledge/tray-flat.step"
    assert flat.failed and flat.verdict == "NEEDS SUPPORT", flat.why
    # 396 mm² by arithmetic; the print loop reads it at points 0.5 mm apart, short at its edge.
    assert 300 < flat.numbers["to_support_mm2"] <= 396.0, flat.numbers
    (place,) = flat.numbers["places"]
    assert place["box"][0][2] == place["box"][1][2] == 16.0
    assert place["flat_mm2"] == place["area_mm2"]
    assert said in flat.why and "lying on its -z side" in flat.why
    assert sloped.passed and sloped.verdict == "NONE", sloped.why
    assert sloped.numbers["to_support_mm2"] == 0.0
    over, _ = downward.read(box, files[:2], {files[0]: "+z"}, bench.work, kept, {})
    assert over.passed and over.verdict == "NEEDS SUPPORT", "a reading, with nothing said"
    assert over.numbers["side"] == "+z"
    # Turned over, the floor's inside face is a ceiling: z 2 as the file is stored.
    assert [p["box"][0][2] for p in over.numbers["places"]] == [2.0], over.numbers
    gone = downward.read(box, ["ledge/none.step"], {}, bench.work, kept, {})
    assert gone[0].unsure and not gone[0].failed and "isn't there" in gone[0].why


# Replies that say where (mqucifer/print-shop#77)


def test_a_file_of_several_bodies_is_said_first_and_an_overlap_where_it_lies(bench: Any) -> None:
    """On `pi5-case-1` a lid's clip legs were floating, 5 bodies, and five replies each listed its
    15 pairs, about 21k characters, without saying so, and gave an overlap's volume and nothing of
    where it was. Here a lid of 5 bodies over a fan, one leg's toe 1 mm³ into it, in a box of two
    named: the reply leads with the bodies, places the overlap in its box, says the one pair whole
    and the other 14 in one counted line, and is under 2,200 characters."""
    answer = bench("clearance", "where/lid5.step", "where/fan.step",
                   "--box", "left=13,-3,0,19,3,3", "--box", "right=-19,-3,0,-13,3,3")  # fmt: skip
    assert answer.verdict == "INTERFERE", answer.text
    assert answer.record["why"].startswith("lid5.step: 5 bodies; 15 pair(s): 1 interfere")
    (bodies,) = answer.numbers["bodies"]
    assert bodies["file"] == "lid5.step" and bodies["bodies"] == 5
    assert "lid5.step: 5 bodies, solids not joined" in answer.text
    assert "second check: lid5.step: 5 solids by OCCT; its mesh splits into 5" in answer.text
    bad = [r for r in answer.numbers["pairs"] if r["verdict"] not in ("CLEAR", "TOUCHING")]
    assert len(bad) == 1 and bad[0]["b"] == "fan.step"
    (piece,) = bad[0]["overlap_at"]
    assert piece["mm3"] == pytest.approx(1.0, abs=0.01)
    assert piece["box"][0] == pytest.approx([14.5, -1, 1], abs=1e-3)
    assert piece["box"][1] == pytest.approx([15, 1, 2], abs=1e-3)
    assert "1.000 mm³ from (14.5, -1, 1) to (15, 1, 2), inside the box left" in answer.text
    assert bad[0]["overlap_occt_box"] == [[14.5, -1.0, 1.0], [15.0, 1.0, 2.0]]
    # The 9 pairs clear of both boxes and far apart are read by their bounds
    # (mqucifer/print-shop#354).
    assert "4 touching, 1 clear, 9 clear by their bounds; at the places" in answer.record["why"]
    assert "5 other pair(s) with nothing to report (1 clear, 4 touching" in answer.text
    assert "9 pair(s) farther apart than any gap judged" in answer.text
    assert answer.text.count("pairs.") < 8, "the quiet pairs aren't listed one by one"
    # 2,000 until the 9 far pairs' count and least bound gap joined the quiet line, 171 characters
    # (mqucifer/print-shop#354): still a tenth of the 21k it was.
    assert len(answer.text) < 2200, len(answer.text)
    alone = bench("clearance", "where/lid5.step", "where/fan.step",
                  "--box", "right=-19,-3,0,-13,3,3")  # fmt: skip
    assert "outside every named box" in alone.text


def test_two_methods_that_both_find_an_overlap_read_interfere_with_both_volumes(
    bench: Any,
) -> None:
    """On `pi5-case-1` OCCT read 4.000 mm³ and the mesh 3.274, and about 1.5 h went on a DISAGREE
    that was only a volume. On the hinge turned 3e-5°, OCCT reads about 4 mm³ more than the
    mesh: an overlap by both, so INTERFERE with both volumes. Where OCCT reads none, as it does
    turned -3e-4° at y 0.6, it's still DISAGREE."""
    answer = bench("clearance", "hinge-a.step", "hinge-b-y03-p3e5.step")
    pair = only_pair(answer)
    assert answer.verdict == "INTERFERE" and pair["volumes_differ"], answer.text
    assert pair["overlap_occt_common_mm3"] - pair["overlap_mesh_mm3"] > pair["overlap_band_mm3"]
    assert "Both methods find an overlap; volumes 1933." in answer.text
    assert "so the verdict is INTERFERE, not DISAGREE" in answer.text
    none = bench("clearance", "hinge-a.step", "hinge-b-y06-m3e4.step")
    assert none.verdict == "DISAGREE", none.text
    assert "one method finds an overlap and another none: the mesh 19" in none.text


def test_faces_reads_a_fan_blocks_six_faces_and_four_holes(bench: Any) -> None:
    """The run's own scripts read a bought part's faces and a fan's holes. A fan block 30 x 30 x
    7.5 with four 3.4 mm holes through, 24 mm apart: six planes, and four holes at their centres."""
    answer = bench("faces", "where/fan.step")
    assert answer.verdict == "OK", answer.text
    flats = {f["facing"]: f for f in answer.numbers["flat_faces"]}
    assert sorted(flats) == ["+x", "+y", "+z", "-x", "-y", "-z"]
    hole = math.pi * 1.7**2
    assert flats["+z"]["at_mm"] == pytest.approx(7.5) and flats["-z"]["at_mm"] == pytest.approx(0)
    assert flats["+z"]["area_mm2"] == pytest.approx(900 - 4 * hole, abs=1e-3)
    assert flats["+x"]["area_mm2"] == pytest.approx(225, abs=1e-6)
    assert flats["+x"]["size_mm"] == [0, 30, 7.5]
    holes = answer.numbers["holes"]
    assert sorted(tuple(h["centre"]) for h in holes) == [
        (-12, -12, 3.75), (-12, 12, 3.75), (12, -12, 3.75), (12, 12, 3.75)
    ]  # fmt: skip
    for h in holes:
        assert (h["axis"], h["radius_mm"], h["depth_mm"]) == ("z", 1.7, 7.5)
        assert h["open_ends"] == 2
        assert h["second"]["radius_mm"] == pytest.approx(1.7, abs=0.004)
        assert h["second"]["depth_mm"] == pytest.approx(7.5, abs=0.004)
    assert answer.numbers["bosses"] == []
    assert "facing +z at z=7.5: " in answer.text
    assert "hole at (12, 12, 3.75), axis z, radius 1.7 mm (Ø3.4), 7.5 mm deep" in answer.text
    assert not reports.unlike("faces", answer.numbers)
    stl = bench("faces", "cube.stl")
    assert stl.verdict == "NO ANSWER" and "slice" in stl.text


def test_slice_through_a_fan_block_gives_one_piece_and_its_holes(bench: Any) -> None:
    """The run's 9 cross-section scripts, as one command: at mid-height the fan block is one
    piece, a 30 mm square with its four round holes; upright through two holes, three pieces."""
    answer = bench("slice", "where/fan.step", "--at", "z=3.75", "--at", "y=-12")
    assert answer.verdict == "OK", answer.text
    level, upright = answer.numbers["cuts"]
    (piece,) = level["pieces"]
    assert piece["outline"] == "a rectangle" and piece["rectangle_mm"] == [30, 30]
    assert piece["box"] == [[-15, -15, 3.75], [15, 15, 3.75]]
    assert len(piece["holes"]) == 4
    for h in piece["holes"]:
        assert h["circle_d_mm"] == pytest.approx(3.4, abs=0.004)
        assert [abs(v) for v in h["centre"][:2]] == pytest.approx([12, 12], abs=1e-3)
    assert level["second"]["pieces"] == 1 and level["second"]["holes"] == 4
    assert piece["area_mm2"] == pytest.approx(900 - 4 * math.pi * 1.7**2, abs=0.01)
    assert [p["size_mm"] for p in upright["pieces"]] == [[20.6, 7.5], [1.3, 7.5], [1.3, 7.5]]
    assert "hole at (12, 12, 3.75): a circle Ø3.4" in answer.text
    assert "sizes are along x then z" in answer.text
    missed = bench("slice", "where/fan.step", "--at", "z=9")
    assert missed.verdict == "NO ANSWER" and "runs from z=0 to z=7.5" in missed.text


def test_slice_reads_each_pieces_least_width_and_tabs_standing_free(bench: Any) -> None:
    """mqucifer/print-shop#101, on parts of our own. An open box's 2 mm walls at mid-height are a
    ring 2.000 mm across by both methods. A wall with four tabs cut free of it reads 5 pieces
    between the tabs' root and hook, each tab 1.2 mm across; the same tabs fused to the wall read
    1 piece. A box round one tab names it whatever the pieces' order."""
    box = bench("slice", "slice/open-box.step", "--at", "z=10")
    assert box.verdict == "OK", box.text
    (cut,) = box.numbers["cuts"]
    (ring,) = cut["pieces"]
    assert cut["pieces_count"] == 1 and cut["holes"] == 1
    assert ring["least_width_mm"] == pytest.approx(2.0, abs=1e-3), box.text
    assert ring["least_width_rays_mm"] == pytest.approx(2.0, abs=1e-3)
    assert "least width 2.0000 mm" in box.text
    assert not reports.unlike("slice", box.numbers), reports.unlike("slice", box.numbers)
    east = "east=20,-5,5,22.8,5,15"
    free = bench("slice", "slice/tabs-free.step", "--at", "z=10", "--box", east)
    assert free.verdict == "OK", free.text
    (cut,) = free.numbers["cuts"]
    assert cut["pieces_count"] == 5, free.text
    widths = sorted(p["least_width_mm"] for p in cut["pieces"])
    assert widths == pytest.approx([1.2, 1.2, 1.2, 1.2, 2.0], abs=1e-3), free.text
    tab = cut["places"]["east"]
    assert (tab["pieces"], tab["whole_pieces"]) == (1, 1), free.text
    assert tab["least_width_mm"] == pytest.approx(1.2, abs=1e-3)
    assert tab["size_mm"] == pytest.approx([1.2, 8.0], abs=1e-3)
    assert "east: 1 piece(s) of the section in its box, least width 1.2000 mm" in free.text
    assert not reports.unlike("slice", free.numbers), reports.unlike("slice", free.numbers)
    fused = bench("slice", "slice/tabs-fused.step", "--at", "z=10", "--box", east)
    assert fused.verdict == "OK", fused.text
    (cut,) = fused.numbers["cuts"]
    assert cut["pieces_count"] == 1, fused.text
    assert cut["pieces"][0]["least_width_mm"] == pytest.approx(2.0, abs=1e-3)
    assert cut["places"]["east"]["whole_pieces"] == 0


def test_light_that_disagrees_names_both_figures_their_methods_and_where(bench: Any) -> None:
    """On `suncatcher-3` a `light` DISAGREE named neither figure's method, and was read as the
    frame being wrong. A plate 0.1 mm thick tilted 5° over a pane: sections a layer apart cut it
    into strips, rays meet it everywhere."""
    answer = bench("light", "where/light-slats.step", "where/light-pane.step")
    assert answer.verdict == "DISAGREE", answer.text
    why = answer.record["why"]
    assert "its footprint from (0.00, 0.00) to (10.00, 10.00)" in why
    assert "% open by the first method, its footprint less the frame's shadow" in why
    assert "0.0% by the second, " in why and "rays straight up through the frame" in why
    assert "Neither is the answer: render a cut" in why


# Each part against the bed (mqucifer/print-shop#156)


def test_fit_bed_names_the_side_each_part_lies_on_and_fails_one_too_long(bench: Any) -> None:
    """A 120 mm beam fits as it's drawn, on its largest flat. A 300 mm one fits a 256 mm bed only
    turned toward its corner: at 45° it needs (300 + 30)/√2 = 233.3 mm each way. A 400 mm one
    needs 304.1 at its best, 48.1 over, and fails, saying to split it."""
    answer = bench("fit-bed", "bed/beam.step", "bed/diagonal.step")
    assert answer.verdict == "OK" and answer.code == 0, answer.text
    beam, diagonal = (answer.numbers["parts"][n] for n in ("beam", "diagonal"))
    assert beam["side"] in ("-z", "+z") and beam["turned_deg"] == 0
    assert beam["footprint_mm"] == pytest.approx([120, 20])
    assert beam["height_mm"] == pytest.approx(10)
    assert beam["flat_mm2"] == pytest.approx(2400)
    assert [s["side"] for s in beam["sides"]] == ["-z", "+z", "-y", "+y", "-x", "+x"]
    assert diagonal["fits"] and 0 < diagonal["turned_deg"] < 90
    assert max(diagonal["footprint_mm"]) <= 256
    assert diagonal["exact_mm"][:2] == pytest.approx(diagonal["footprint_mm"], abs=1e-3)
    assert "second check: beam on its -z face, the exact solid turned the same way" in answer.text
    long = bench("fit-bed", "bed/beam.step", "bed/long.step")
    assert long.verdict == "FAIL" and long.code == 1, long.text
    assert long.numbers["parts"]["beam"]["fits"] and not long.numbers["parts"]["long"]["fits"]
    assert long.numbers["parts"]["long"]["footprint_mm"] == pytest.approx(
        [430 / math.sqrt(2)] * 2, abs=1e-3
    )
    assert "long doesn't fit on any flat side" in long.record["why"]
    assert "48.1 mm over" in long.record["why"]
    assert "split it" in long.record["why"]
    # On a longer bed it fits, as it's drawn or turned.
    assert bench("fit-bed", "bed/long.step", "--bed", "400,256,256").verdict == "OK"
    assert reports.unlike("fit-bed", long.numbers) == []


def test_fit_bed_reads_an_assembly_s_parts_on_the_side_their_layers_name(bench: Any) -> None:
    """A rail 300 mm long printed standing on its end is 300 mm tall on a 256 mm bed: it fails
    on its height, where the same rail lying down fits. A part with no flat face square to its
    layers has no side to lie on."""
    standing = bench("fit-bed", "bed/standing.json")
    assert standing.verdict == "FAIL", standing.text
    rail = standing.numbers["parts"]["rail"]
    assert rail["side"] in ("-z", "+z") and rail["height_mm"] == pytest.approx(300)
    assert rail["spare_mm"] == pytest.approx(-44)
    assert "rail doesn't fit on any flat side square to z" in standing.record["why"]
    lying = bench("fit-bed", "bed/lying.json")
    assert lying.verdict == "OK", lying.text
    assert lying.numbers["parts"]["rail"]["side"] in ("-y", "+y")
    assert lying.numbers["parts"]["rail"]["height_mm"] == pytest.approx(20)
    none = bench("fit-bed", "bed/no-side.json")
    assert none.verdict == "FAIL"
    assert "disc has no flat face to lie on square to x" in none.record["why"]
    assert bench("fit-bed", "bed/ball.step").verdict == "FAIL"


def test_a_piece_of_an_arc_is_read_and_laid_on_its_ends_cut_2_degrees_off_x(bench: Any) -> None:
    """mqucifer/print-shop#521: a part that follows a large arc has its ends cut on radial
    planes a couple of degrees off an axis. `faces` took a normal within 1e-3 of an axis by its
    cosine, 2.6°, as facing it, so each end read as -x or +x at its middle's x, and its mesh
    check, in that axis plane, found nothing there. Held to its own 1e-3 rad, each end is read
    in its own plane, and both checks agree. `fit-bed` stood it on neither, "no flat face to lie
    on square to x"; laid on an end itself, it fits, 2° off x."""
    faces = bench("faces", "bed/radial.step")
    assert faces.verdict == "OK", faces.text
    flats = {f["facing"]: f for f in faces.numbers["flat_faces"]}
    assert "-x" not in flats and "+x" not in flats
    end = flats["(-0.999, 0.035, 0.000)"]
    slant = 20 * math.tan(math.radians(2))
    assert end["area_mm2"] == pytest.approx(10 * math.hypot(20, slant), abs=1e-3)
    assert end["at_mm"] == pytest.approx(0, abs=1e-9)
    assert "6 of 6 within 0.01 mm²" in faces.text
    laid = bench("fit-bed", "bed/radial.json")
    assert laid.verdict == "OK", laid.text
    segment = laid.numbers["parts"]["segment"]
    # Named by its normal, never by the axis it's 2° off: a tilted side is read only here.
    assert segment["side"] in ("(0.999, 0.035, 0.000)", "(-0.999, 0.035, 0.000)")
    assert segment["fits"] and segment["nearest"] in ("-x", "+x")
    assert segment["tilt_deg"] == pytest.approx(2.0, abs=1e-6)
    best = segment["sides"][0]
    assert best["tilt_deg"] == pytest.approx(2.0, abs=1e-6)
    assert best["flat_mm2"] == pytest.approx(10 * math.hypot(20, slant), abs=1e-3)
    assert best["height_mm"] == pytest.approx(120 * math.cos(math.radians(2)), abs=0.01)
    assert best["exact_mm"][2] == pytest.approx(best["height_mm"], abs=1e-3)
    assert f"2.00° off {segment['nearest']}" in laid.text
    assert "a tilted side is read only by `fit-bed`" in laid.text
    assert "read off by up to 0.07 of the shear" in laid.text
    assert reports.unlike("fit-bed", laid.numbers) == []
    # A square beam's sides are as they were: square, no tilt.
    beam = bench("fit-bed", "bed/beam.step").numbers["parts"]["beam"]
    assert {s["tilt_deg"] for s in beam["sides"]} == {0.0}
    assert [s["side"] for s in beam["sides"]] == ["-z", "+z", "-y", "+y", "-x", "+x"]
    # A wedge's 45° slope is a side named by its normal, said 45° off the axis nearest it.
    wedge = bench("fit-bed", "bed/wedge.step")
    slope = next(s for s in wedge.numbers["parts"]["wedge"]["sides"] if s["tilt_deg"])
    assert slope["side"] == "(0.707, 0.000, 0.707)" and slope["tilt_deg"] == pytest.approx(45)
    assert f"45.00° off {slope['nearest']}" in wedge.text and "off (" not in wedge.text
    assert slope["nearest"] in ("+x", "+z")


def test_fit_bed_holds_a_nut_s_pocket_to_its_nut(bench: Any) -> None:
    """A through joint that states a pocket (mqucifer/print-shop#168): an M5 nut is 8 mm
    across its flats and at least 8.79 across its corners (ISO 4032). A hex pocket 8.4 mm
    across holds it with 0.2 mm of play a side, as the file states, read by its faces and by
    the mesh's section; so does a slot of the same width. One 7.9 across doesn't take the nut,
    one 9.0 lets it turn, a round one has no flats, and a play that isn't the file's is said."""
    good = bench("fit-bed", "bed/pocket.json")
    assert good.verdict == "OK" and good.code == 0, good.text
    assert good.numbers["pockets"]["lower+upper"][0]["goes_in"] is True
    assert "each of 1 nut's pocket(s) holds its nut by its flats" in good.record["why"]
    pocket = good.numbers["pockets"]["lower+upper"][0]
    assert pocket["across_flats_mm"] == pytest.approx(8.4, abs=1e-6)
    assert pocket["play_mm"] == pytest.approx(0.2, abs=1e-6) and pocket["stated_play_mm"] == 0.2
    assert pocket["depth_mm"] == pytest.approx(4.0) and pocket["walls"] == 6
    assert pocket["nut_flats_mm"] == 8.0 and pocket["part"] == "upper" and pocket["fits"] is True
    assert pocket["nearest_by_mesh_mm"] == pytest.approx(pocket["nearest_wall_mm"], abs=1e-3)
    assert pocket["nearest_wall_mm"] == pytest.approx(4.2, abs=1e-6)
    assert "ISO 4032:2012" in good.text and "the nut stands 0.70 mm proud" in good.text
    assert "by the fine mesh cut square to the bolt" in good.text
    assert reports.unlike("fit-bed", good.numbers) == []
    slot = bench("fit-bed", "bed/pocket-slot.json")
    assert slot.verdict == "OK", slot.text
    assert slot.numbers["pockets"]["lower+upper"][0]["walls"] == 3
    for name, said in (
        ("pocket-tight", "7.900 mm across its flats and the nut m5-nut is 8: the nut doesn't go"),
        ("pocket-loose", "as little as 8.79 across its corners: the nut turns in it"),
        ("pocket-round", "no pocket there holds a nut by its flats"),
        ("pocket-turned", "its play is 0.200 mm a side round the nut's 8 mm, and the assembly "
         "file states 0.3"),
    ):  # fmt: skip
        answer = bench("fit-bed", f"bed/{name}.json")
        assert answer.verdict == "FAIL" and answer.code == 1, answer.text
        assert said in answer.record["why"], answer.record["why"]
        assert answer.numbers["pockets"]["lower+upper"][0]["fits"] is False
        assert all(p["fits"] for p in answer.numbers["parts"].values()), "the parts still fit"
    # Stood on its side in the assembly, the pocket is read where it's put: the same 8.4 mm.
    turned = bench("fit-bed", "bed/pocket-turned.json").numbers["pockets"]["lower+upper"][0]
    assert turned["across_flats_mm"] == pytest.approx(8.4, abs=1e-6)
    assert turned["goes_in"] is True


def test_fit_bed_reads_each_of_a_row_of_nut_slots_by_its_own_walls(bench: Any) -> None:
    """mqucifer/print-shop#204: three slots 8.3 mm wide, 70 mm apart along their walls and
    each 0.5 mm off the last across them. With a wall read as a plane without end, the middle
    one took its neighbours' for a pair 7.3 mm across and the nut didn't go in. Each is read
    by its own four walls, 0.15 mm a side; and with the middle one 7.9 wide, the nut doesn't
    go in there, and there only, and the reply says which walls it took."""
    row = bench("fit-bed", "bed/row.json")
    assert row.verdict == "OK" and row.code == 0, row.text
    pockets = row.numbers["pockets"]["lower+upper"]
    assert len(pockets) == 3
    for pocket in pockets:
        assert pocket["fits"] is True and pocket["walls"] == 4, pocket
        assert pocket["across_flats_mm"] == pytest.approx(8.3, abs=1e-6)
        assert pocket["play_mm"] == pytest.approx(0.15, abs=1e-6)
        assert pocket["nearest_by_mesh_mm"] == pytest.approx(4.15, abs=1e-3)
    assert "the walls it took" not in row.text
    assert reports.unlike("fit-bed", row.numbers) == []

    narrow = bench("fit-bed", "bed/row-narrow.json")
    assert narrow.verdict == "FAIL" and narrow.code == 1, narrow.text
    first, middle, last = narrow.numbers["pockets"]["lower+upper"]
    assert first["fits"] is True and last["fits"] is True and middle["fits"] is False
    assert middle["across_flats_mm"] == pytest.approx(7.9, abs=1e-6) and middle["walls"] == 4
    why = narrow.record["why"]
    assert why.count("the nut doesn't go in") == 1 and "bolt at (100, 20, 8)" in why, why
    assert narrow.text.count("the walls it took") == 1, narrow.text
    assert "3.950 mm from the axis toward (0, 1, 0), its face round (100, 23.95, 18)" in (
        narrow.text
    )
    assert reports.unlike("fit-bed", narrow.numbers) == []


def test_fit_bed_fails_a_pocket_the_nut_s_corners_can_t_enter(bench: Any) -> None:
    """mqucifer/print-shop#183: eval-table-1's frame had 8.2 mm square pockets round M5 nuts,
    and `fit-bed` passed them, 0.1 mm of play a side on the flats. The nut is at least 8.79 mm
    across its corners, so turned its best, 15°, a corner passes each wall by 8.79 / 2 x
    cos 15° - 4.1 = 0.145 mm, and no move of the bolt in its 5.5 mm hole takes it in. The hex
    goes in square on; the slot only with the bolt 0.085 mm toward its open end, of the
    0.25 mm the bolt has; and an octagon 8.75 across turned 7.5° off a flat."""
    square = bench("fit-bed", "bed/pocket-square.json")
    assert square.verdict == "FAIL" and square.code == 1, square.text
    why = square.record["why"]
    assert "is at least 8.79 mm across its corners, and in no turn does it go" in why, why
    assert "turned its best, 15.00°, with its middle on the bolt's axis" in why
    assert why.count("by 0.145 mm") == 4, why
    assert "Nowhere within the 0.250 mm the bolt has in its hole does it go in" in why
    assert "its play" not in why, "the flats' play is the file's"
    pocket = square.numbers["pockets"]["lower+upper"][0]
    assert pocket["goes_in"] is False and pocket["fits"] is False
    assert pocket["into_nut_mm"] == pytest.approx(pocket["into_nut_by_mesh_mm"], abs=1e-3)
    assert pocket["into_nut_mm"] > 0.1
    assert reports.unlike("fit-bed", square.numbers) == []
    # The turn, as far round from the nearest that's the same: a hex every 60°, and with an
    # octagon's walls every 45° as well, every 15°.
    for name, turn, every, off in (("pocket", 0.0, 60, 0.0), ("pocket-slot", None, 60, 0.085),
                                   ("pocket-octagon", 7.5, 15, 0.0)):  # fmt: skip
        answer = bench("fit-bed", f"bed/{name}.json")
        assert answer.verdict == "OK", answer.text
        read = answer.numbers["pockets"]["lower+upper"][0]
        assert read["goes_in"] is True and read["room_in_hole_mm"] == pytest.approx(0.25)
        assert read["off_axis_mm"] == pytest.approx(off, abs=1e-3), name
        if turn is not None:
            folded = read["turn_deg"] % every
            assert min(folded, every - folded) == pytest.approx(turn, abs=0.01), name
        assert max(read["into_nut_by_mesh_mm"], 0) == pytest.approx(0, abs=1e-3), name


# A washer's seat at every through joint not in a channel (mqucifer/print-shop#457)

#: An M5 washer's ring round the 5.5 mm hole: π/4 · (10² − 5.5²), its own hole being 5.3.
WASHER_RING = math.pi / 4 * (10**2 - 5.5**2)


def chord_cut(radius: float, off: float) -> float:
    """What a straight line `off` from a circle's middle cuts from it, on the far side."""
    return radius**2 * math.acos(off / radius) - off * math.sqrt(radius**2 - off**2)


def test_fit_bed_refuses_a_counterbore_that_takes_the_head_but_not_its_washer(bench: Any) -> None:
    """A pocket joint whose head is in a counterbore 3 mm deep: 9.0 mm across takes an M5 hex
    head, at most 8.79 across its corners, and the washer under it, 10 mm across, doesn't go in.
    Coming in along the bolt it stops on the counterbore's rim, the plate's face at z=0, and sits
    on π/4 · (10² − 9²) = 14.92 mm² of its 54.78, by its faces and by the mesh: `FAIL`, naming the
    joint, the end, the plane and the area it lacks, where the nut's pocket still fits. Widened to
    10.6, the washer goes in and sits on its whole ring on the counterbore's floor: `OK`."""
    narrow = bench("fit-bed", "bed/counterbore-narrow.json")
    assert narrow.verdict == "FAIL" and narrow.code == 1, narrow.text
    why = narrow.record["why"]
    rim = math.pi / 4 * (10**2 - 9**2)
    assert why.startswith(
        "the washers of the through joint lower+upper's bolt at (20, 20, 8): in lower, the washer "
        "m5-washer, 10 mm across, under the head sits on 14.92 mm² of its seat at z=0, short of "
        "the floor of a counterbore 9.000 mm across, which it doesn't go into, where it needs "
        "54.78: 39.86 mm² short"
    ), why
    assert "Widen the counterbore to at least 10 mm" in why and "; and " not in why, why
    assert narrow.numbers["pockets"]["lower+upper"][0]["fits"] is True, "the nut still fits"
    (bolt,) = narrow.numbers["washers"]["lower+upper"]
    (head,) = bolt["ends"]
    assert bolt["fits"] is False and bolt["washer"] == "m5-washer"
    assert (head["part"], head["end"], head["plane"]) == ("lower", "head", "z=0")
    assert head["counterbore_mm"] == pytest.approx(9.0) and head["hole_mm"] == pytest.approx(5.5)
    assert head["ring_mm2"] == pytest.approx(WASHER_RING) and head["seated"] is False
    assert head["seat_mm2"] == pytest.approx(WASHER_RING)
    assert head["bears_mm2"] == pytest.approx(rim, rel=1e-6)
    assert head["bears_by_mesh_mm2"] == pytest.approx(rim, rel=1e-3)
    assert reports.unlike("fit-bed", narrow.numbers) == []
    wide = bench("fit-bed", "bed/counterbore-wide.json")
    assert wide.verdict == "OK" and wide.code == 0, wide.text
    assert "each of 1 washer(s) sits flat and whole on its seat" in wide.record["why"]
    (head,) = wide.numbers["washers"]["lower+upper"][0]["ends"]
    assert head["counterbore_mm"] == pytest.approx(10.6) and head["seated"] is True
    assert head["plane"] == "z=3" and head["recess"] == "in a counterbore 10.600 mm across"
    assert head["bears_mm2"] == pytest.approx(WASHER_RING, rel=1e-6)
    assert head["bears_by_mesh_mm2"] == pytest.approx(WASHER_RING, rel=1e-3)
    assert reports.unlike("fit-bed", wide.numbers) == []


def test_fit_bed_seats_a_washer_on_the_face_round_a_chamfered_mouth(bench: Any) -> None:
    """The hole's mouth under the head chamfered 0.5 mm, 6.5 mm across at the face: the washer
    stops on the face at z=0, not at the chamfer's bottom where the round hole ends, and sits on
    π/4 · (10² − 6.5²) = 45.36 mm² of its 54.78, by its faces and the mesh: `FAIL`, 9.42 short."""
    answer = bench("fit-bed", "bed/chamfered.json")
    assert answer.verdict == "FAIL" and answer.code == 1, answer.text
    (head,) = answer.numbers["washers"]["lower+upper"][0]["ends"]
    bears = math.pi / 4 * (10**2 - 6.5**2)
    assert (head["plane"], head["seated"]) == ("z=0", False) and "counterbore_mm" not in head
    assert head["bears_mm2"] == pytest.approx(bears, rel=1e-6)
    assert head["bears_by_mesh_mm2"] == pytest.approx(bears, rel=1e-3)
    assert (
        "in lower, the washer m5-washer, 10 mm across, under the head sits on 45.36 mm² of its "
        "seat at z=0, where it needs 54.78: 9.42 mm² short"
    ) in answer.record["why"], answer.record["why"]
    assert reports.unlike("fit-bed", answer.numbers) == []


def test_fit_bed_reads_both_washers_where_the_nut_isn_t_in_a_pocket(bench: Any) -> None:
    """With no `pocket`, a washer under the nut too. On the upper plate's top face, both sit on
    their whole rings, the head's at z=0 and the nut's at z=20. Over a slot 8.4 mm wide, which
    takes the nut and not its washer, the nut's washer stops on the slot's rim at z=20, on the
    three slices of its circle past 4.2 mm from the bolt, its two sides and the slot's closed
    end, 3 x 2.92 mm²: `FAIL`, naming the nut's end."""
    face = bench("fit-bed", "bed/washers-face.json")
    assert face.verdict == "OK" and face.code == 0, face.text
    assert "each of 2 washer(s) sits flat and whole on its seat" in face.record["why"]
    assert "pockets" not in face.numbers
    head, nut = face.numbers["washers"]["lower+upper"][0]["ends"]
    assert [(e["part"], e["end"], e["plane"]) for e in (head, nut)] == [
        ("lower", "head", "z=0"),
        ("upper", "nut", "z=20"),
    ]
    for end in (head, nut):
        assert end["seated"] is True and "counterbore_mm" not in end
        assert end["bears_mm2"] == pytest.approx(WASHER_RING, rel=1e-6)
    assert reports.unlike("fit-bed", face.numbers) == []
    slot = bench("fit-bed", "bed/washers-slot.json")
    assert slot.verdict == "FAIL" and slot.code == 1, slot.text
    _, nut = slot.numbers["washers"]["lower+upper"][0]["ends"]
    bears = 3 * chord_cut(5, 4.2)
    assert (nut["part"], nut["plane"], nut["seated"]) == ("upper", "z=20", False)
    assert nut["bears_mm2"] == pytest.approx(bears, rel=1e-6)
    assert nut["bears_by_mesh_mm2"] == pytest.approx(bears, rel=1e-3)
    assert (
        f"in upper, the washer m5-washer, 10 mm across, under the nut sits on {bears:.2f} mm² of "
        f"its seat at z=20, where it needs 54.78: {WASHER_RING - bears:.2f} mm² short"
    ) in slot.record["why"], slot.record["why"]
    assert "Make the seat wider round the hole, or move the bolt" in slot.record["why"]
    assert reports.unlike("fit-bed", slot.numbers) == []


def test_fit_bed_holds_a_curved_part_to_the_bed_by_its_exact_solid_too(bench: Any) -> None:
    """A disc 256 mm across is at the bed's size: the mesh's chords read it a hair under, and
    the exact solid at it, and both fit. One 256.2 mm across is over by both."""
    disc = bench("fit-bed", "bed/disc.step")
    assert disc.verdict == "OK", disc.text
    read = disc.numbers["parts"]["disc"]
    assert read["exact_mm"][0] == pytest.approx(256, abs=1e-4)
    assert 255.99 < read["footprint_mm"][0] <= 256 + 1e-6
    wide = bench("fit-bed", "bed/disc-wide.step")
    assert wide.verdict == "FAIL" and "0.2 mm over" in wide.record["why"], wide.text


def test_fit_bed_refuses_what_it_cant_read(bench: Any) -> None:
    both = bench("fit-bed", "bed/beam.step", "bed/lying.json")
    assert both.verdict == "NO ANSWER" and "or one assembly file, not both" in both.record["why"]
    stl = bench("fit-bed", "cube.stl")
    assert stl.verdict == "NO ANSWER" and "an STL has none" in stl.record["why"]


# A bore that lies level on the bed (mqucifer/print-shop#237)

LEVEL_BORE = ("--centre", "10,15,10", "--axis", "x", "--d", "5.5")


def test_rays_read_a_peaked_bore_by_what_s_there(bench: Any) -> None:
    """A 5.5 mm bore whose flats rise at 47° to a point 2.75 / cos 47° = 4.032 mm up read
    `DISAGREE`: rays up to 6.78 mm across and a circle fit of 5.53. It's a bore, whichever way
    its point is, and it still fails a size it isn't."""
    answer = bench("rays", "bore/one-peaked.step", *LEVEL_BORE)
    assert answer.verdict == "OK" and "peaked" in answer.record["why"], answer.text
    level = answer.numbers["levels"][0]
    assert level["peak"]["toward"] == pytest.approx([0, 0, 1], abs=1e-6)
    assert level["peak"]["point_mm"] == pytest.approx(2.75 / math.cos(math.radians(47)), abs=1e-4)
    for key in ("bore_d_mm", "section_bore_d_mm"):
        assert (level[key]["min"], level[key]["max"]) == pytest.approx((5.5, 5.5), abs=0.002)
    assert level["section_fit_d_mm"] == pytest.approx(5.5, abs=0.002)
    assert level["across_mm"]["max"] > 6.7, "the rays' own figure is still said"
    assert reports.unlike("rays", answer.numbers) == []
    for turn, up in ((90, [0, -1, 0]), (180, [0, 0, -1]), (270, [0, 1, 0])):
        turned = bench("rays", f"bore/one-peaked-{turn}.step", *LEVEL_BORE)
        assert turned.verdict == "OK", turned.text
        assert turned.numbers["levels"][0]["peak"]["toward"] == pytest.approx(up, abs=1e-6)
    upright = bench("rays", "bore/one-upright.step", "--centre=-10,15,10", "--d", "5.5")
    assert upright.verdict == "OK" and "peaked" in upright.record["why"], upright.text
    assert bench("rays", "bore/one-45.step", *LEVEL_BORE).verdict == "OK", "45° is a peak"
    for size in ("5.3", "5.7"):
        wrong = bench("rays", "bore/one-peaked.step", *LEVEL_BORE[:-1], size)
        assert wrong.verdict == "FAIL", wrong.text


@pytest.mark.parametrize("name", ["one-end", "one-groove", "one-d", "one-44", "one-short"])
def test_rays_still_refuse_what_is_no_peaked_bore(bench: Any, name: str) -> None:
    centre = "10,15,9.5" if name == "one-groove" else "10,15,10"
    answer = bench("rays", f"bore/{name}.step", "--centre", centre, *LEVEL_BORE[2:])
    assert answer.verdict != "OK", answer.text
    assert all("peak" not in level for level in answer.numbers.get("levels", []))


def test_fit_bed_reads_a_peaked_bore_that_a_nut_s_slot_cuts_in_two(bench: Any) -> None:
    """`fit-bed` found no hole where `load` summed the two arcs to a round one. Both read the
    one peaked bore now, as the assembly turns it too, and where its point runs on into a hex
    pocket. A D cut in two, whose arcs add up past 360°, and a flat peak are refused."""
    for name, up in (("slot", [0, 0, 1]), ("turned", [0, 0, 1]), ("over", [0, 0, -1])):
        answer = bench("fit-bed", f"bore/{name}.json")
        assert answer.verdict == "OK", answer.text
        one, two = answer.numbers["pockets"]["one+two"][0]["bores"]
        assert "peak" not in one and two["hole_mm"] == pytest.approx(5.5)
        assert two["peak"]["toward"] == pytest.approx(up, abs=1e-6)
        assert "the bore in two is peaked, 5.500 mm across" in answer.text
        assert "the peak in two, by the fine mesh" in answer.text
        assert reports.unlike("fit-bed", answer.numbers) == []
    hexed = bench("fit-bed", "bore/hex.json")
    assert hexed.verdict == "OK", hexed.text
    assert hexed.numbers["pockets"]["one+two"][0]["bores"][1]["peak"]["rises_deg"] == (
        pytest.approx(50, abs=1e-4)
    )
    split = bench("fit-bed", "bore/split.json")
    assert split.verdict == "NO ANSWER" and "in two, the round face" in split.record["why"]
    flat = bench("fit-bed", "bore/flat.json")
    assert flat.verdict == "NO ANSWER" and "flatter than 45°" in flat.record["why"]


# A through-bolt in a drop-in channel (mqucifer/print-shop#302)


def channel_seat(radius: float = 2.75, washer: float = 10.0, hole: float = 5.3) -> float:
    """A washer's ring on a channel's wall less the channel's cut, by summing thin rings: at r
    from the axis, the round's walls 2.75 mm either side of the open way take 2 asin(2.75/r)."""
    inner = max(radius, hole / 2)
    edges = np.linspace(inner, washer / 2, 200_001)
    r = (edges[:-1] + edges[1:]) / 2
    return float(((2 * math.pi - 2 * np.arcsin(radius / r)) * r * np.diff(edges)).sum())


def test_fit_bed_reads_two_halves_joined_by_a_bolt_in_a_drop_in_channel(bench: Any) -> None:
    """Two halves of a panel, an M5 through-bolt across the join in a U 5.5 mm across, open
    up: `fit-bed` read it as a slot's end and refused it. Declared a channel, each half's round
    holds the 5 mm shank with 0.25 mm a side, each washer sits on 40.62 mm² of its wall, the
    ring less the channel's cut, by the faces and the mesh, nothing is in the bolt's way in, and
    printed on its bottom each half has its channel up. A half that could lie either way up is
    laid with its channel up, though its top has more flat."""
    seat = channel_seat()
    assert seat == pytest.approx(40.62, abs=0.01)
    for name in ("joined", "hollow"):
        answer = bench("fit-bed", f"channel/{name}.json")
        assert answer.verdict == "OK" and answer.code == 0, answer.text
        assert "each of 1 bolt(s) in a drop-in channel drops in" in answer.record["why"]
        bolt = answer.numbers["channels"]["left+right"][0]
        assert bolt["fits"] is True and bolt["drops_in"] is True and bolt["shank_mm"] == 5
        head, nut = bolt["ends"]
        assert (head["part"], head["wall"], head["plane"]) == ("left", "head", "x=12")
        assert (nut["part"], nut["wall"], nut["plane"]) == ("right", "nut", "x=28")
        for end in (head, nut):
            assert end["round_mm"] == pytest.approx(5.5) and end["play_mm"] == pytest.approx(0.25)
            assert end["toward"] == [0, 0, 1] and end["round_deg"] == pytest.approx(180)
            assert end["open_mm"] == pytest.approx(5.5) and end["length_mm"] == pytest.approx(8)
            assert end["ring_mm2"] == pytest.approx(math.pi / 4 * (10**2 - 5.5**2))
            assert end["seat_mm2"] == pytest.approx(seat, rel=1e-6)
            assert end["bears_mm2"] == pytest.approx(seat, rel=1e-6)
            assert end["bears_by_mesh_mm2"] == pytest.approx(seat, rel=1e-4)
            assert end["seated"] is True and end["over_mm3"] == pytest.approx(0, abs=1e-9)
            assert end["over_by_mesh_mm2"] == 0 and end["drops_in"] is True
            assert (end["side"], end["faces_up"]) == ("-z", True)
        assert reports.unlike("fit-bed", answer.numbers) == []
    hollow = bench("fit-bed", "channel/hollow.json").numbers["parts"]["right"]
    assert hollow["side"] == "-z" and hollow["flat_mm2"] == pytest.approx(96)
    assert hollow["sides"][1]["side"] == "+z" and hollow["sides"][1]["flat_mm2"] > 96


@pytest.mark.parametrize(
    ("name", "said"),
    [
        ("down", "in right, it needs support: it opens down as right is laid on its +z face. Lay "
                 "right so the channel opens up, or open it toward right's -z. Its open side is "
                 "toward (0, 0, 1) of right's own file, and up is (0, 0, -1)"),
        ("narrow", "in right, the washer m5-washer under the nut sits on 37.7 mm² of the nut's "
                   "wall at x=28, of its ring's 54.8 mm², and 40.6 mm² less the channel's cut: "
                   "the wall is too narrow for it"),
        ("bridged", "in right, 19.960 mm³ of the part is over the channel within the bolt's 5 mm"),
        ("walls", "the nut's wall at x=30: the channel in right ends at x=28, not there"),
    ],
)  # fmt: skip
def test_fit_bed_fails_a_channel_that_needs_support_or_doesn_t_take_its_bolt(
    bench: Any, name: str, said: str
) -> None:
    """Laid open side down, a wall 9 mm wide under a 10 mm washer, a bridge over the channel,
    and a wall declared where the channel doesn't end: each fails, naming the joint, the part
    and the wall, and the other half still reads as it did."""
    answer = bench("fit-bed", f"channel/{name}.json")
    assert answer.verdict == "FAIL" and answer.code == 1, answer.text
    why = answer.record["why"]
    assert why.startswith("the channel of the through joint left+right's bolt at (20, 15, 10): ")
    assert said in why, why
    assert "; and " not in why, "nothing else fails"
    bolt = answer.numbers["channels"]["left+right"][0]
    head, nut = bolt["ends"]
    assert bolt["fits"] is False and head["seated"] and head["faces_up"] and head["drops_in"]
    assert all(p["fits"] for p in answer.numbers["parts"].values()), "the parts still fit"
    assert reports.unlike("fit-bed", answer.numbers) == []
    if name == "down":
        assert answer.numbers["parts"]["right"]["side"] == "+z" and nut["faces_up"] is False
    if name == "narrow":
        assert nut["bears_mm2"] == pytest.approx(nut["bears_by_mesh_mm2"], rel=1e-4)
    if name == "bridged":
        assert nut["drops_in"] is False and nut["over_by_mesh_mm2"] > 1


def test_fit_bed_still_refuses_a_channel_with_no_declaration(bench: Any) -> None:
    """The same halves with no `channel`, and the nut stated in a pocket so `fit-bed` reads
    the bolt: a slot's end, as on main."""
    answer = bench("fit-bed", "channel/undeclared.json")
    assert answer.verdict == "NO ANSWER" and answer.code == 2, answer.text
    assert (
        "in left, the round face there doesn't go all the way round: a slot's end, not a hole. "
        "A through-bolt passes right through both parts"
    ) in answer.record["why"]


def test_a_round_bore_level_on_the_bed_still_needs_support_and_a_peaked_one_none(
    bench: Any,
) -> None:
    """Nothing in mqucifer/print-shop#237 moves the downward reading."""
    areas = [
        features.overhang_to_support(trimesh.load_mesh(bench.work / f"bore/one-{kind}.stl"))[0]
        for kind in ("round", "peaked")
    ]
    assert areas == pytest.approx([75.0, 0.0], abs=0.2)
