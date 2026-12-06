"""`load` and `fit-bed` outside the images (mqucifer/print-shop#156): the assembly file, the
arithmetic that shares a joint's force between its bolts, statics across a joint, and the
furniture toolset. No Docker, and no model. The solve itself is in `test_cae.py`, and `fit-bed`
on planted parts in `test_bench.py`.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from print_shop.bench import assembly, dovetail, factor, host, load, through, way_in
from print_shop.bench.load import (
    MIDS,
    _gmsh_errors,
    beyond,
    bolt_pulls,
    element_forces,
    element_stiffness,
    figures,
    lies_on,
    memory_met,
    misordered,
    oom_kills,
    step,
)
from print_shop.bench.report import NoAnswer
from print_shop.rounds import needs, reports, skills, toolsets

FURNITURE = toolsets.FURNITURE
Z = np.array([0.0, 0.0, 1.0])
#: A face 20 x 10 in the plane z 0, its centre at the origin.
FACE = np.array([[-10.0, -5, 0], [10, -5, 0], [10, 5, 0], [-10, 5, 0]])
REQUEST = """A side table.

## Requirements

- It holds 5 kg at the middle of its top.

## Kind

furniture
"""


def written(tmp_path: Path, **changed: Any) -> str:
    """An assembly file of two halves, bolted, with whatever a test changes."""
    for name in ("a.step", "b.step"):
        (tmp_path / name).write_text("")
    data: dict[str, Any] = {
        "parts": [
            {"name": "a", "file": "a.step", "layers": "z"},
            {"name": "b", "file": "b.step", "at": [60, 0, 0], "turn": [["z", 90]], "layers": "x"},
        ],
        "joints": [
            {"between": ["a", "b"], "kind": "bolted", "bolt": "m4-8.8",
             "insert": "m4-heat-set", "at": [[60, 10, 5]]}
        ],
        "held": [{"plane": "x=0", "how": "fixed"}],
    }  # fmt: skip
    data.update(changed)
    path = tmp_path / "assembly.json"
    path.write_text(json.dumps(data))
    return str(path)


# The assembly file


def test_an_assembly_file_gives_parts_joints_and_where_its_held(tmp_path: Path) -> None:
    read = assembly.read(written(tmp_path))
    first, second = read.parts
    assert (first.name, first.layers, first.at, first.material.name) == (
        "a",
        "z",
        (0, 0, 0),
        "petg",
    )
    assert first.layers_way() == pytest.approx([0, 0, 1])
    # Turned a quarter about z, a part's own x points along the assembly's y.
    assert second.layers_way() == pytest.approx([0, 1, 0])
    joint = read.joints[0]
    assert joint.name == "a+b" and joint.kind == "bolted" and joint.at == ((60.0, 10.0, 5.0),)
    assert read.held[0] == assembly.Held("x", 0.0, "fixed")


def test_a_bolt_s_figure_is_its_proof_load_with_its_source(tmp_path: Path) -> None:
    """ISO 898-1: a class 8.8 bolt's proof stress is 580 MPa, and M4's stress area 8.78 mm².
    An insert has no sourced figure, so the bolt's is the joint's, unless the joint gives its
    own, which is then the least."""
    bolt = assembly.BOLTS["m4-8.8"]
    assert bolt.pull_n == pytest.approx(580 * 8.78) and "ISO 898-1" in bolt.source
    assert assembly.BOLTS["m5-a2-70"].pull_n == pytest.approx(450 * 14.2)
    assert all(i.pull_n is None and i.source for i in assembly.INSERTS.values())
    joint = assembly.read(written(tmp_path)).joints[0]
    assert joint.holds() == (bolt.pull_n, f"the bolt m4-8.8: {bolt.source}")
    own = {"between": ["a", "b"], "kind": "bolted", "bolt": "m4-8.8", "insert": "m4-heat-set",
           "at": [[60, 10, 5]], "pull_n": 400, "source": "a pull test"}  # fmt: skip
    held = assembly.read(written(tmp_path, joints=[own])).joints[0].holds()
    assert held == (400.0, "the joint's own figure: a pull test")


def test_a_material_names_where_its_limits_are_from() -> None:
    petg = assembly.MATERIALS["petg"]
    assert (petg.across_pct, petg.along_pct, petg.modulus_mpa) == (1.0, 5.1, 1500.0)
    assert "Prusament PETG's datasheet" in petg.source


def test_tpu_names_its_datasheet_and_is_never_judged() -> None:
    """Prusament TPU 95A's datasheet (version 1.0, 29-05-2025) gives no small-strain modulus
    and no Poisson's ratio (mqucifer/print-shop#524): its stiffness is the sheet's modulus at
    100% elongation, and its Poisson's ratio a named paper's, for a named, softer grade. It has
    no limit: TPU is never judged, its strain information only (the Sponsor, 2026-12-06). It has
    no figure for a pressure, and isn't read as printed."""
    tpu = assembly.MATERIALS["tpu"]
    assert (tpu.modulus_mpa, tpu.poisson, tpu.across_pct, tpu.along_pct) == (8.9, 0.45, None,
                                                                             None)
    for said in ("Prusament TPU 95A's datasheet", "version 1.0, 29-05-2025",
                 "modulus at 100% elongation", "Xu and Juang", "Polymers 13:1498",
                 "NinjaFlex 85A, a softer grade", "never judged, and has no limit"):  # fmt: skip
        assert said in tpu.source, said
    assert "10%" not in tpu.source
    assert tpu.density_g_cm3 == 1.25 and '"Density [g/cm3] 1.25", by ISO 1183' in (
        tpu.density_source)
    assert not tpu.judged and not tpu.pressed and not tpu.as_printed
    with pytest.raises(NoAnswer, match="tpu is never judged, and has no limit to read against"):
        tpu.across  # noqa: B018
    petg = assembly.MATERIALS["petg"]
    assert petg.judged and petg.pressed and petg.as_printed, "PETG reads as it did"
    assert (petg.across, petg.along) == (1.0, 5.1)


def test_a_tpu_part_is_never_judged_and_judge_can_t_name_it(tmp_path: Path) -> None:
    """The verdict is the PETG parts' alone: a TPU part is read and said, never judged, and
    `--judge` naming one is refused (mqucifer/print-shop#524)."""
    parts = [{"name": "core", "file": "a.step", "layers": "z"},
             {"name": "skin", "file": "b.step", "at": [0, 0, 10], "layers": "z",
              "material": "tpu"}]  # fmt: skip
    read = assembly.read(written(tmp_path, parts=parts,
                                 joints=[{"between": ["core", "skin"], "bonded": True}]))
    assert load.judged_parts(read, None) == {"core"}
    assert load.judged_parts(read, ["core"]) == {"core"}
    with pytest.raises(NoAnswer, match="--judge skin: skin is tpu, which is never judged"):
        load.judged_parts(read, ["skin"])


def test_a_pair_printed_together_is_bonded_true_and_takes_nothing_else(tmp_path: Path) -> None:
    """`"bonded": true` on a pair, with no kind, is two parts printed in one job: one body
    (mqucifer/print-shop#524). A TPU part is read, as `fit-bed` reads it too. A glued joint is
    still `"kind": "bonded"`, and the pair can't be both."""
    parts = [{"name": "a", "file": "a.step", "layers": "z", "material": "petg"},
             {"name": "b", "file": "b.step", "at": [0, 0, 10], "layers": "z",
              "material": "tpu"}]  # fmt: skip
    read = assembly.read(written(tmp_path, parts=parts,
                                 joints=[{"between": ["a", "b"], "bonded": True}]))  # fmt: skip
    assert read.part("b").material.name == "tpu"
    assert read.joints[0].kind == assembly.PRINTED_TOGETHER == "printed"
    glued = assembly.read(written(tmp_path, joints=[{"between": ["a", "b"], "kind": "bonded"}]))
    assert glued.joints[0].kind == "bonded"
    for joint, said in (
        ({"between": ["a", "b"], "bonded": True, "kind": "bonded"}, "not kind"),
        ({"between": ["a", "b"], "bonded": "yes"}, "not 'yes'"),
        ({"between": ["a", "b"], "bonded": False}, "not False"),
        ({"between": ["a", "b"], "kind": "printed"}, "is one of bolted, bonded"),
    ):
        with pytest.raises(NoAnswer, match=said):
            assembly.read(written(tmp_path, joints=[joint]))
    twice = [{"between": ["a", "b"], "bonded": True}, {"between": ["b", "a"], "kind": "touching"}]
    with pytest.raises(NoAnswer, match="given twice"):
        assembly.read(written(tmp_path, parts=parts, joints=twice))
    # Two PETG parts can't be marked printed together: nothing at the joint would be judged.
    with pytest.raises(NoAnswer, match="both are petg: parts of one material printed as one "
                       "are drawn as one part"):
        assembly.read(written(tmp_path, joints=[{"between": ["a", "b"], "bonded": True}]))


def test_a_tpu_part_under_a_bolt_or_read_as_printed_is_refused_before_anything_is_solved(
    tmp_path: Path,
) -> None:
    """TPU's sheet has no figure for it pressed, nor a yield to stand in, so a TPU part in a
    bolted, through or dovetail joint isn't read; and its infill has no published test, so it
    isn't read as printed (mqucifer/print-shop#524). Printed together with PETG, it's read."""
    tpu: list[dict[str, Any]] = [
        {"name": "a", "file": "a.step", "layers": "z", "material": "tpu"},
        {"name": "b", "file": "b.step", "at": [60, 0, 0], "layers": "z"},
    ]
    bolted = assembly.read(written(tmp_path, parts=tpu))
    with pytest.raises(NoAnswer, match="the part a is tpu, and the joint a\\+b presses on it"):
        load.materials_read(bolted)
    printed = {"walls": 2, "line_width": 0.45, "top": 5, "bottom": 3, "infill": 20,
               "pattern": "grid", "infill_angle": 0, "layer_height": 0.2}  # fmt: skip
    as_printed = [{**tpu[0], "print": printed}, tpu[1]]
    one_body = [{"between": ["a", "b"], "bonded": True}]
    with pytest.raises(NoAnswer, match="rigid plastics' infill"):
        load.materials_read(assembly.read(written(tmp_path, parts=as_printed, joints=one_body)))
    load.materials_read(assembly.read(written(tmp_path, parts=tpu, joints=one_body)))
    # PETG under a bolt, printed or not, is read as it was.
    load.materials_read(assembly.read(written(tmp_path)))


@pytest.mark.parametrize(
    ("changed", "said"),
    [
        ({"parts": []}, "has no `parts`"),
        ({"parts": [{"name": "a", "file": "a.step"}]}, "has no `layers`"),
        ({"parts": [{"name": "a", "file": "a.stl", "layers": "z"}]}, "is a STEP file"),
        ({"parts": [{"name": "a", "file": "gone.step", "layers": "z"}]}, "isn't beside"),
        ({"parts": [{"name": "a", "file": "a.step", "layers": "z"}] * 2}, "a name of its own"),
        ({"joints": [{"between": ["a", "c"], "kind": "bonded"}]}, "names the part c"),
        ({"joints": [{"between": ["a", "b"], "kind": "glued"}]}, "is one of bolted, bonded"),
        ({"joints": [{"between": ["a", "b"], "kind": "touching", "nut": "m5-nut"}]}, "only a bolt"),
        ({"joints": [{"between": ["a", "b"], "kind": "bonded", "bolt": "m4-8.8"}]}, "only a bolt"),
        ({"joints": [{"between": ["a", "b"], "kind": "bolted", "bolt": "m4-8.8",
                      "insert": "m5-heat-set", "at": [[0, 0, 0]]}]}, "doesn't go into"),
        ({"joints": [{"between": ["a", "b"], "kind": "bolted", "bolt": "m4-8.8",
                      "insert": "m4-heat-set"}]}, "where each bolt is"),
        ({"joints": [{"between": ["a", "b"], "kind": "bolted", "bolt": "m4-8.8",
                      "insert": "m4-heat-set", "at": [[0, 0, 0]], "pull_n": 300}]}, "its `source`"),
        ({"joints": [{"between": ["a", "b"], "kind": "bonded"},
                     {"between": ["b", "a"], "kind": "touching"}]}, "given twice"),
        ({"held": [{"plane": "w=0"}]}, "a held plane's axis is one of"),
        ({"held": [{"plane": "z=0", "how": "glued"}]}, "`how` it's held is one of"),
        ({"held": [{"how": "fixed"}]}, "a plane and how"),
        ({"held": [{"at": [0, 10, 5], "how": "standing"}]}, "Standing holds a face square"),
        ({"held": [{"at": [0, 10, 5], "plane": "x=0"}]}, "`held` by a point is"),
        ({"held": [{"at": [0, 10]}]}, "`held`'s `at` is three numbers"),
        ({"held": [{"at": [0, 10, 5], "part": "c"}]}, "`held` names the part c"),
    ],
)  # fmt: skip
def test_an_assembly_file_that_cant_be_read_says_why(
    tmp_path: Path, changed: dict[str, Any], said: str
) -> None:
    with pytest.raises(NoAnswer, match=said):
        assembly.read(written(tmp_path, **changed))


def test_held_takes_a_point_on_one_face_fixed(tmp_path: Path) -> None:
    """mqucifer/print-shop#521: a face no axis plane holds, a radial end or a clip's ring, is
    held by a point on it, fixed, and said as that."""
    held = assembly.read(written(tmp_path, held=[{"at": [0.35, 10, 5], "part": "a"}])).held[0]
    assert (held.point, held.how, held.part) == ((0.35, 10.0, 5.0), "fixed", "a")
    assert held.said() == "the face at (0.35, 10, 5)"
    plane = assembly.read(written(tmp_path)).held[0]
    assert plane.point is None and plane.said() == "x=0"


# A through-bolt, its nut and its washers (mqucifer/print-shop#168)

M5 = {"between": ["a", "b"], "kind": "through", "bolt": "m5-8.8", "nut": "m5-nut",
      "washer": "m5-washer", "at": [[60, 10, 5]]}  # fmt: skip


def test_a_nut_s_and_a_washer_s_sizes_are_the_standards_with_their_source() -> None:
    """ISO 4032:2012's table 1 for a hexagon regular nut: M5 is 8 mm across its flats at
    most, 8.79 across its corners at least, 4.7 tall at most, and bears on a face at least 6.9
    across. ISO 7089:2000 for a plain washer: M5's has a hole of 5.3, and is 10 across and 1
    thick. M3 to M8, each naming its standard."""
    nut = assembly.NUTS["m5-nut"]
    assert (nut.flats_mm, nut.corners_mm, nut.height_mm, nut.bears_mm) == (8.0, 8.79, 4.7, 6.9)
    assert "ISO 4032:2012" in nut.source and "table 1" in nut.source
    washer = assembly.WASHERS["m5-washer"]
    assert (washer.hole_mm, washer.outer_mm, washer.thick_mm) == (5.3, 10.0, 1.0)
    assert "ISO 7089:2000" in washer.source
    flats = {n.thread: (n.flats_mm, n.height_mm) for n in assembly.NUTS.values()}
    assert flats == {"m3": (5.5, 2.4), "m4": (7, 3.2), "m5": (8, 4.7), "m6": (10, 5.2),
                     "m8": (13, 6.8)}  # fmt: skip
    outer = {w.thread: (w.outer_mm, w.thick_mm) for w in assembly.WASHERS.values()}
    assert outer == {"m3": (7, 0.5), "m4": (9, 0.8), "m5": (10, 1), "m6": (12, 1.6),
                     "m8": (16, 1.6)}  # fmt: skip
    for thread, width in assembly.DIAMETER.items():
        nut, washer = assembly.NUTS[f"{thread}-nut"], assembly.WASHERS[f"{thread}-washer"]
        # A nut can't turn in a pocket narrower than its corners, and bears inside its flats;
        # a washer's hole clears its bolt.
        assert width < nut.bears_mm < nut.flats_mm < nut.corners_mm
        assert width < washer.hole_mm < washer.outer_mm


def test_a_through_joint_names_its_bolt_its_nut_and_its_washer(tmp_path: Path) -> None:
    joint = assembly.read(written(tmp_path, joints=[M5])).joints[0]
    assert joint.kind == "through" and joint.insert is None and joint.pocket is None
    assert (joint.bolt.name, joint.nut.name, joint.washer.name) == (  # type: ignore[union-attr]
        "m5-8.8",
        "m5-nut",
        "m5-washer",
    )
    assert joint.at == ((60.0, 10.0, 5.0),)
    # What its bolt holds is the bolt's own proof load: nothing here is an insert's.
    assert joint.holds() == (pytest.approx(580 * 14.2), f"the bolt m5-8.8: {joint.bolt.source}")  # type: ignore[union-attr]
    pocketed = assembly.read(written(tmp_path, joints=[{**M5, "pocket": 0.2}])).joints[0]
    assert pocketed.pocket == 0.2


@pytest.mark.parametrize(
    ("changed", "said"),
    [
        ({"nut": "m6-nut"}, "the nut m6-nut doesn't go on the bolt m5-8.8"),
        ({"bolt": "m4-8.8"}, "the nut m5-nut doesn't go on the bolt m4-8.8"),
        ({"washer": "m8-washer"}, "the washer m8-washer isn't the bolt m5-8.8's size"),
        ({"nut": None}, "`nut` is one of m3-nut"),
        ({"washer": "m5"}, "`washer` is one of m3-washer"),
        ({"at": []}, "where each bolt is"),
        ({"insert": "m5-heat-set"}, "goes into a nut, not an insert"),
        ({"pull_n": 300, "source": "made up"}, "what it holds is read"),
        ({"pocket": -0.1}, "`pocket` is the play"),
        ({"pocket": True}, "`pocket` is the play"),
        ({"kind": "bolted", "insert": "m5-heat-set"}, "a bolt with a nut is a `through` joint"),
    ],
)
def test_a_through_joint_of_the_wrong_sizes_is_refused(
    tmp_path: Path, changed: dict[str, Any], said: str
) -> None:
    """A bolt and a nut of different threads, or a washer of another size, is refused before
    anything is read, as a bolt and an insert that don't match are."""
    with pytest.raises(NoAnswer, match=said):
        assembly.read(written(tmp_path, joints=[{**M5, **changed}]))


def test_what_petg_takes_pressed_depends_on_the_way_to_its_layers() -> None:
    """The sheet has no compressive figure, so its figures for a pull stand in, and the source
    says so: 45 MPa pressed across the layers, the low end of its tensile yield printed flat,
    and 14 MPa along them, the low end of its interlayer adhesion."""
    petg = assembly.MATERIALS["petg"]
    x, z = np.array([1.0, 0, 0]), Z
    assert petg.press(z, z) == (45.0, "across its layers")
    assert petg.press(-z, z) == (45.0, "across its layers")
    assert petg.press(x, z) == (14.0, "along its layers")
    assert petg.press((x + 0.9 * z) / np.linalg.norm(x + 0.9 * z), z)[0] == 14.0
    assert "no compressive figure" in petg.press_source
    assert "47 ± 2 MPa" in petg.press_source and "18 ± 4 MPa" in petg.press_source


def cylinder(radius: float, low: float, high: float, hole: bool = True, **more: Any) -> dict:  # type: ignore[type-arg]
    return {"axis": Z, "origin": np.array([20.0, 20, 0]), "radius": radius, "hole": hole,
            "low": low, "high": high, "turns": 2 * np.pi, **more}  # fmt: skip


def test_a_bolt_s_hole_is_the_round_hole_its_place_is_on() -> None:
    """A 5.5 mm hole from z 0 to 8 under a counterbore to 12: the bolt's shank is in the
    narrower. A place 0.2 mm off its axis, a boss, or a round face that doesn't close isn't a
    hole for it."""
    faces = [cylinder(2.75, 0, 8), cylinder(5.0, 8, 12), cylinder(15.0, 0, 12, hole=False)]
    hole = through.bore(faces, [20, 20, 8])
    assert isinstance(hole, dict)
    assert (hole["radius"], hole["low"], hole["high"]) == (2.75, 0, 8)
    assert "no round hole" in through.bore(faces, [20.2, 20, 8])
    assert "no round hole" in through.bore(faces[2:], [20, 20, 8])
    half, other = (arc(turn, np.pi, 0, 8) for turn in (0.0, np.pi))
    assert "doesn't go all the way round" in through.bore([half], [20, 20, 8])
    # Two halves of one hole are one hole, and the same half twice isn't.
    assert isinstance(through.bore([half, other], [20, 20, 8]), dict)
    assert "doesn't go all the way round" in through.bore([half, half], [20, 20, 8])
    crossed = [*faces, {**cylinder(2.75, 0, 40), "axis": np.array([1.0, 0, 0]),
                        "origin": np.array([0.0, 20, 8])}]  # fmt: skip
    assert "more than one axis" in through.bore(crossed, [20, 20, 8])


def arc(middle: float, turns: float, low: float, high: float) -> dict:  # type: ignore[type-arg]
    """Part of a round hole's face about the axis through (20, 20), its middle `middle` round."""
    out = np.array([math.cos(middle), math.sin(middle), 0.0])
    return cylinder(2.75, low, high, turns=turns, middle=out)


def peaked(rises: float, low: float = 0.0, high: float = 8.0, short: float = 1.0) -> tuple:  # type: ignore[type-arg]
    """A peaked bore's faces as rows, its point toward +y: the round face, and the two flats
    tangent to it, each `short` of the way to the point."""
    half, middle = math.radians(rises), math.pi / 2
    round_ = arc(middle + math.pi, 2 * (math.pi - half), low, high)
    flanks = []
    point = np.array([20.0, 20 + 2.75 / math.cos(half), 0.0])
    for sign in (-1, 1):
        out = np.array([sign * math.sin(half), math.cos(half), 0.0])
        near = np.array([20.0, 20, 0]) + 2.75 * out
        far = near + short * (point - near)
        corners = [near + low * Z, far + low * Z, far + high * Z, near + high * Z]
        outline = np.array([[corners[k], corners[(k + 1) % 4]] for k in range(4)])
        flanks.append({"normal": -out, "at": near, "outline": outline})
    return [round_], flanks


def test_a_peaked_bore_is_one_round_face_and_two_flats_tangent_to_it_up_to_a_point() -> None:
    """mqucifer/print-shop#237: 5.5 mm, its flats rising at 47°, so its point is
    2.75 / cos 47° = 4.032 mm from the axis. 45° is a peak and 44.99 is flatter. A slot's end,
    half a groove, a D, flats short of the point, flats that don't reach along the whole
    stretch, and no flats at all aren't one."""
    round_, flanks = peaked(47)
    found = through.bore(round_, [20, 20, 8], flanks)
    assert isinstance(found, dict) and found["radius"] == 2.75
    peak = found["peak"]
    assert peak["toward"] == pytest.approx([0, 1, 0], abs=1e-9)
    assert peak["rises_deg"] == pytest.approx(47)
    assert peak["point_mm"] == pytest.approx(2.75 / math.cos(math.radians(47)))
    assert "peaked, 5.500 mm across" in through.peak_said(found)
    assert through.bore([cylinder(2.75, 0, 8)], [20, 20, 8])["peak"] is None  # type: ignore[index]
    # The round face split in two, or read the other way along the axis, is the same bore.
    middle, turns = -math.pi / 2, round_[0]["turns"]
    split = [arc(middle + s * turns / 4, turns / 2, 0, 8) for s in (-1, 1)]
    assert isinstance(through.bore(split, [20, 20, 8], flanks), dict)
    over = [{**round_[0], "axis": -Z, "low": -8, "high": 0}]
    assert isinstance(through.bore(over, [20, 20, 8], flanks), dict)

    def refused(cylinders: list, planes: list) -> str:  # type: ignore[type-arg]
        why = through.bore(cylinders, [20, 20, 8], planes)
        assert isinstance(why, str), why
        assert "doesn't go all the way round" in why
        return why

    assert isinstance(through.bore(*_at(peaked(45))), dict)
    assert "flatter than 45°" in refused(*peaked(44.99))
    assert "slot's end" in refused([arc(-math.pi / 2, math.pi, 0, 8)], flanks)
    assert "no flat face tangent" in refused(round_, [])
    assert "no flat face tangent" in refused(round_, flanks[:1])
    nearer = [{**f, "at": f["at"] + 0.01 * f["normal"]} for f in flanks]
    assert "no flat face tangent" in refused(round_, nearer)
    assert "don't rise to a point" in refused(round_, peaked(47, short=0.98)[1])
    assert "don't rise to a point" in refused(round_, peaked(47, high=7.9)[1])
    # A hole through one flank, 1 mm square, is a gap in it.
    flank = flanks[0]
    up = flank["outline"][0][1] - flank["outline"][0][0]
    a, b = flank["at"] + 0.3 * up, flank["at"] + 0.6 * up
    square = [a + 3 * Z, b + 3 * Z, b + 4 * Z, a + 4 * Z]
    holed = np.concatenate([flank["outline"], [[square[k], square[(k + 1) % 4]] for k in range(4)]])
    assert "don't rise" in refused(round_, [{**flank, "outline": holed}, flanks[1]])
    # A flank that runs on past the stretch, into a pocket over it, still covers the stretch.
    assert isinstance(through.bore(round_, [20, 20, 8], peaked(47, high=9)[1]), dict)


def _at(rows: tuple) -> tuple:  # type: ignore[type-arg]
    return rows[0], [20, 20, 8], rows[1]


def test_arcs_apart_along_the_axis_never_add_up_to_a_hole() -> None:
    """mqucifer/print-shop#237: two arcs of 260° from z 0 to 8 and 12 to 20 summed to 520° and
    were a round hole. So were opposite halves one after the other. A bore's round is read at
    each level of the one stretch the bolt's place is at."""
    middle, turns = -math.pi / 2, math.radians(260)
    two = [arc(middle, turns, 0, 8), arc(middle, turns, 12, 20)]
    assert "slot's end" in through.bore(two, [20, 20, 8])
    stacked = [arc(0, np.pi, 0, 4), arc(np.pi, np.pi, 4, 8)]
    assert "slot's end" in through.bore(stacked, [20, 20, 8])
    part_way = [cylinder(2.75, 0, 4), arc(middle, turns, 4, 8)]
    assert "slot's end" in through.bore(part_way, [20, 20, 8])
    # A peaked bore cut in two by a slot is one in each stretch, as long as that stretch.
    below, flanks = peaked(47)
    above, more = peaked(47, 12, 20)
    found = through.bore(below + above, [20, 20, 8], flanks + more)
    assert isinstance(found, dict) and found["peak"] is not None
    assert (found["low"], found["high"]) == (0, 8)


def test_a_peak_takes_from_the_ring_and_from_what_a_shank_leans_on_by_arithmetic() -> None:
    """The ring less the peak's cut, against a count of points on a fine grid; and the bearing
    left for a shank, against the cosine summed round the half it leans on."""
    half = math.radians(47)
    hole = through.bore(*_at(peaked(47)))
    assert isinstance(hole, dict)
    step = 0.005
    x, y = np.meshgrid(*[np.arange(-5, 5, step) + step / 2] * 2)
    off = np.hypot(x, y)
    for inner, outer in ((2.75, 5.0), (2.75, 3.45), (3.0, 3.45)):
        # Open: within both flanks' planes and above where they leave the round.
        in_peak = y >= 2.75 * math.cos(half)
        for sign in (-1, 1):
            in_peak &= sign * math.sin(half) * x + math.cos(half) * y <= 2.75
        cut = float(((off >= inner) & (off <= outer) & in_peak).sum()) * step * step
        assert through.peak_cut(hole, inner, outer) == pytest.approx(cut, abs=0.01)
    assert through.peak_cut({**hole, "peak": None}, 2.75, 5.0) == 0.0

    round_ = np.linspace(-math.pi, math.pi, 200_001)
    for lean in (0, 30, 90, 136, 138, 180):
        toward = np.array([math.sin(math.radians(lean)), math.cos(math.radians(lean)), 0.0])
        square = np.clip(np.cos(round_ - math.radians(lean)), 0, None)
        left = square[np.abs(round_) >= half].sum() / square.sum()
        assert through.lean_share(hole, toward) == pytest.approx(left, abs=1e-3), lean
    assert through.lean_share(hole, np.array([0, 1.0, 0])) == pytest.approx(1 - math.sin(half))
    assert through.lean_share({**hole, "peak": None}, Z) == 1.0


# A drop-in channel (mqucifer/print-shop#302)

CHANNEL = {"axis": "x", "open": "+z", "head_wall": "x=52", "nut_wall": "x=68"}


def test_a_through_joint_declares_its_bolt_s_seat_as_a_drop_in_channel(tmp_path: Path) -> None:
    """Its axis, the way it's open, and the planes of the walls its head and its nut bear on.
    A joint with no `channel` has none, as before."""
    joint = assembly.read(written(tmp_path, joints=[{**M5, "channel": CHANNEL}])).joints[0]
    found = joint.channel
    assert found is not None and joint.pocket is None
    assert (found.axis, found.open, found.head_wall, found.nut_wall) == ("x", "+z", 52, 68)
    assert found.axis_way() == pytest.approx([1, 0, 0])
    assert found.open_way() == pytest.approx([0, 0, 1])
    assert found.wall_said("head") == "the head's wall at x=52"
    assert found.wall_said("nut") == "the nut's wall at x=68"
    assert assembly.read(written(tmp_path, joints=[M5])).joints[0].channel is None


@pytest.mark.parametrize(
    ("changed", "said"),
    [
        ({"channel": {**CHANNEL, "axis": "w"}}, "its `axis` is one of x, y, z"),
        ({"channel": {**CHANNEL, "open": "+x"}}, "its `open` is one of"),
        ({"channel": {**CHANNEL, "open": "up"}}, "square to its axis, not 'up'"),
        ({"channel": {**CHANNEL, "head_wall": "y=52"}}, "its `head_wall` is a plane square"),
        ({"channel": {**CHANNEL, "nut_wall": "x=far"}}, "its `nut_wall` is a plane square"),
        ({"channel": {**CHANNEL, "nut_wall": "x=52"}}, "are one plane, x=52"),
        ({"channel": {**CHANNEL, "play": 0.2}}, "`channel` is"),
        ({"channel": {"axis": "x", "open": "+z"}}, "`channel` is"),
        ({"channel": "x"}, "`channel` is"),
        ({"channel": CHANNEL, "pocket": 0.2}, "gives a `pocket` and a `channel`"),
        ({"kind": "bolted", "insert": "m5-heat-set", "channel": CHANNEL},
         "a bolt with a nut is a `through` joint"),
    ],
)  # fmt: skip
def test_a_channel_that_isn_t_one_is_refused(
    tmp_path: Path, changed: dict[str, Any], said: str
) -> None:
    with pytest.raises(NoAnswer, match=re.escape(said)):
        assembly.read(written(tmp_path, joints=[{**M5, **changed}]))


def test_a_channel_on_a_joint_with_no_bolt_is_refused(tmp_path: Path) -> None:
    touching = {"between": ["a", "b"], "kind": "touching", "channel": CHANNEL}
    with pytest.raises(NoAnswer, match="only a bolted or a through joint has a bolt"):
        assembly.read(written(tmp_path, joints=[touching]))


#: The rows' way up: a channel about the axis z through (20, 20), open toward +y.
Y = np.array([0.0, 1, 0])


def u_channel(turns: float = math.pi, low: float = 0.0, high: float = 8.0) -> dict:  # type: ignore[type-arg]
    """A channel's round as a row, its middle away from +y: half a round where `turns` is π."""
    return arc(-math.pi / 2, turns, low, high)


def test_a_drop_in_channel_is_read_only_where_declared() -> None:
    """Half a round open toward +y is what `bore` refuses as a slot's end, undeclared or not.
    Declared along z and open toward +y it's a channel 5.5 mm across and open as wide. Declared
    any other way, a round hole, a round less than half, and a round open in two places or not
    the same way along its stretch are refused."""
    half = [u_channel()]
    assert "slot's end" in through.bore(half, [20, 20, 8])
    found = through.channel(half, [20, 20, 8], Z, Y)
    assert isinstance(found, dict), found
    assert (found["radius"], found["low"], found["high"], found["peak"]) == (2.75, 0, 8, None)
    gap = found["channel"]
    assert gap["toward"] == pytest.approx(Y) and gap["half"] == pytest.approx(math.pi / 2)
    assert gap["open_mm"] == pytest.approx(5.5)
    assert through.channel_saved(gap) == {
        "toward": [0, 1, 0], "round_deg": pytest.approx(180), "open_mm": pytest.approx(5.5)
    }  # fmt: skip
    assert "a drop-in channel, 5.500 mm across its round, open toward (0, 1, 0)" in (
        through.channel_said(found)
    )
    # Two quarters are one half; read the other way along the axis, the same.
    quarters = [arc(-math.pi / 2 + s * math.pi / 4, math.pi / 2, 0, 8) for s in (-1, 1)]
    assert isinstance(through.channel(quarters, [20, 20, 8], Z, Y), dict)
    over = [{**half[0], "axis": -Z, "low": -8, "high": 0}]
    assert isinstance(through.channel(over, [20, 20, 8], -Z, Y), dict)
    # More than half a round, its walls nearer than its radius: open as wide as they are.
    deep = through.channel([u_channel(1.2 * math.pi)], [20, 20, 8], Z, Y)
    assert isinstance(deep, dict)
    assert deep["channel"]["open_mm"] == pytest.approx(5.5 * math.sin(0.4 * math.pi))

    def refused(rows: list, axis: Any = Z, toward: Any = Y) -> str:  # type: ignore[type-arg]
        why = through.channel(rows, [20, 20, 8], axis, toward)
        assert isinstance(why, str), why
        return why

    assert "not toward its declared open side, (0, -1, 0)" in refused(half, toward=-Y)
    assert "not toward its declared open side" in refused(half, toward=np.array([1.0, 0, 0]))
    assert "not along the channel's axis" in refused(half, axis=np.array([1.0, 0, 0]))
    assert "goes all the way round: a hole" in refused([cylinder(2.75, 0, 8)])
    assert "less than half" in refused([u_channel(0.8 * math.pi)])
    assert "no round face has its axis through that point" in through.channel(
        half, [20, 21, 8], Z, Y
    )
    two = [arc(0, 0.8 * math.pi, 0, 8), arc(math.pi, 0.8 * math.pi, 0, 8)]
    assert "open in more than one place" in refused(two)
    wider = [u_channel(math.pi, 0, 4), u_channel(1.2 * math.pi, 4, 8)]
    assert "the same way and as wide along the whole stretch" in refused(wider)
    part_way = [cylinder(2.75, 0, 4), u_channel(math.pi, 4, 8)]
    assert "closes along some of the stretch" in refused(part_way)


def test_a_channel_takes_from_the_ring_and_from_what_a_shank_leans_on_by_arithmetic() -> None:
    """The ring less the round and the walls straight up from where it leaves off, against a
    count of points on a fine grid; and the shank's bearing: none toward the open side, half
    square to it, all away from it. A round or peaked hole's seat is cut as it always was."""
    step = 0.005
    x, y = np.meshgrid(*[np.arange(-5, 5, step) + step / 2] * 2)
    off = np.hypot(x, y)
    for turns in (math.pi, 1.2 * math.pi):
        hole = through.channel([u_channel(turns)], [20, 20, 8], Z, Y)
        assert isinstance(hole, dict)
        wide = hole["channel"]["open_mm"] / 2
        in_channel = (off <= 2.75) | ((np.abs(x) <= wide) & (y >= 0))
        for inner, outer in ((2.75, 5.0), (2.75, 3.45), (3.0, 3.45)):
            ring = (off >= inner) & (off <= outer)
            cut = float((ring & in_channel).sum()) * step * step
            assert through.channel_cut(hole, inner, outer) == pytest.approx(cut, abs=0.01)
            assert through.seat_cut(hole, inner, outer) == through.channel_cut(hole, inner, outer)
    hole = through.channel([u_channel()], [20, 20, 8], Z, Y)
    assert isinstance(hole, dict)
    assert through.lean_share(hole, Y) == pytest.approx(0, abs=1e-12)
    assert through.lean_share(hole, np.array([1.0, 0, 0])) == pytest.approx(0.5)
    assert through.lean_share(hole, -Y) == 1.0
    assert math.degrees(through.lean_off(hole, -Y)) == pytest.approx(180)
    peaked_hole = through.bore(*_at(peaked(47)))
    round_hole = through.bore([cylinder(2.75, 0, 8)], [20, 20, 8])
    assert isinstance(peaked_hole, dict) and isinstance(round_hole, dict)
    for one in (peaked_hole, round_hole):
        assert "channel" not in one
        assert through.seat_cut(one, 2.75, 5.0) == through.peak_cut(one, 2.75, 5.0)
        assert through.channel_cut(one, 2.75, 5.0) == 0.0


def test_a_channel_s_walls_are_where_it_ends(tmp_path: Path) -> None:
    """The joint's two parts each with half the channel, from z 0 to 8 and 8 to 20: the head
    bears on the wall at z=0 and the nut on the wall at z=20. Declared anywhere else, it says
    where the channel ends. A joint with no channel reads its bores as before."""
    walls = {"axis": "z", "open": "+y", "head_wall": "z=0", "nut_wall": "z=20"}
    entry: dict[str, Any] = {**M5, "channel": walls}
    joint = assembly.read(written(tmp_path, joints=[entry])).joints[0]
    lower, upper = [u_channel(math.pi, 0, 8)], [u_channel(math.pi, 8, 20)]
    holes = [through.seat_of(joint, rows, [20, 20, 8], []) for rows in (lower, upper)]
    assert all(isinstance(h, dict) and h["channel"] for h in holes), holes
    way = through.meet(*holes)  # type: ignore[arg-type]
    assert isinstance(way, dict)
    assert through.walls_met(joint, way) == []
    moved = {**walls, "head_wall": "z=-1"}
    off = assembly.read(written(tmp_path, joints=[{**entry, "channel": moved}])).joints[0]
    wrong = through.walls_met(off, way)
    assert wrong == [
        "the head's wall at z=-1: the channel in a ends at z=0, not there. The wall the head "
        "bears on is where the channel ends, square to it"
    ]
    # Named the other way along the axis, the same walls.
    back = through.meet(holes[1], holes[0])  # type: ignore[arg-type]
    flipped = {"axis": "z", "open": "+y", "head_wall": "z=20", "nut_wall": "z=0"}
    turned = assembly.read(written(tmp_path, joints=[{**entry, "channel": flipped}])).joints[0]
    assert isinstance(back, dict) and through.walls_met(turned, back) == []
    plain = assembly.read(written(tmp_path, joints=[M5])).joints[0]
    why = through.seat_of(plain, lower, [20, 20, 8], [])
    assert isinstance(why, str) and "slot's end, not a hole" in why
    assert "or in a drop-in channel its joint declares" in why
    assert through.walls_met(plain, way) == []
    wrongly = through.seat_of(joint, [cylinder(2.75, 0, 8)], [20, 20, 8], [])
    assert isinstance(wrongly, str) and "goes all the way round: a hole" in wrongly
    assert "declares its bolt in a drop-in channel along z, open toward +y" in wrongly


def test_two_holes_are_one_way_through_where_they_meet_end_to_end() -> None:
    """The first part's hole from z 0 to 8 and the second's from 8 to 20: the bolt runs from
    its head's seat at 0 to its nut's at 20. Named the other way round, the axis turns over.
    Holes 1 mm apart, or side by side, aren't one way through."""
    lower, upper = cylinder(2.75, 0, 8), cylinder(2.75, 8, 20)
    way = through.meet(lower, upper)
    assert isinstance(way, dict)
    assert way["axis"] == pytest.approx(Z) and way["meet"] == 8
    assert way["seats"] == (0, 20) and way["lengths"] == (8, 12)
    back = through.meet(upper, lower)
    assert isinstance(back, dict)
    assert back["axis"] == pytest.approx(-Z) and back["seats"] == (-20, 0)
    assert back["lengths"] == (12, 8)
    # The second part's own faces may say its axis the other way.
    flipped = {**upper, "axis": -Z, "low": -20, "high": -8}
    assert through.meet(lower, flipped)["seats"] == (0, 20)  # type: ignore[index]
    assert "1.000 mm apart" in through.meet(lower, cylinder(2.75, 9, 20))
    aside = {**upper, "origin": np.array([21.0, 20, 0])}
    assert "aren't on one axis" in through.meet(lower, aside)


def test_a_triangle_across_the_stretchs_end_is_loaded_over_the_part_between() -> None:
    """mqucifer/print-shop#245: 12 mm² from z 0 to 6. Between 0 and 6 it's all there, with its
    own middle; cut at 3, the trapezium of 9 under and the 3 over; past it, none."""
    corners = [np.array([0.0, 0, 0]), np.array([4.0, 0, 0]), np.array([0.0, 0, 6])]
    area, middle = through.between(corners, Z, 0, 6)
    assert area == 12 and middle == pytest.approx([4 / 3, 0, 2])
    under, low = through.between(corners, Z, -10, 3 - through.SAME)
    assert under == pytest.approx(9) and low == pytest.approx([14 / 9, 0, 4 / 3])
    over, high = through.between(corners, Z, 3 + through.SAME, 10)
    assert over == pytest.approx(3) and high == pytest.approx([2 / 3, 0, 4])
    assert through.between(corners, Z, 7, 9)[0] == 0
    assert through.between(corners, Z, -9, -1)[0] == 0
    assert through.between(corners, -Z, -6, 0)[0] == 12, "the axis the other way"


def walls(flats: float, sides: int = 6, floor: float = 8.0, top: float = 12.0) -> list[dict]:  # type: ignore[type-arg]
    """A pocket's flat walls round the axis through (20, 20), as rows: each facing the axis
    from half of `flats` away, standing from `floor` to `top`."""
    found = []
    for k in range(sides):
        angle = k * np.pi / 3
        out = np.array([np.cos(angle), np.sin(angle), 0.0])
        found.append({"normal": -out, "at": np.array([20.0, 20, 10]) + flats / 2 * out,
                      "low": floor, "high": top})  # fmt: skip
    return found


def test_a_nut_s_pocket_is_the_walls_that_face_each_other_across_the_hole() -> None:
    """Six walls 4.2 mm from the axis are a hex pocket 8.4 mm across its flats, 4 mm deep:
    0.2 mm of play a side round an M5 nut's 8 mm. Three of them in a row have no two facing
    each other, and hold nothing; walls that don't stand on the hole's end aren't its pocket."""
    hole, nut = cylinder(2.75, 0, 8), assembly.NUTS["m5-nut"]
    found = through.pocket(walls(8.4), hole, 8.0, Z, 2 * nut.corners_mm)
    assert isinstance(found, dict)
    assert found["across_flats_mm"] == pytest.approx(8.4) and found["depth_mm"] == 4.0
    assert (found["walls"], found["pairs"]) == (6, 3)
    assert found["off_middle_mm"] == pytest.approx(0, abs=1e-9)
    assert through.nut_fits(found, nut, 0.2) == []
    # A slot: two walls facing each other, and its closed end.
    slot = [w for k, w in enumerate(walls(8.4)) if k in (1, 3, 4)]
    held = through.pocket(slot, hole, 8.0, Z, 2 * nut.corners_mm)
    assert isinstance(held, dict) and (held["walls"], held["pairs"]) == (3, 1)
    none = through.pocket(walls(8.4, sides=2), hole, 8.0, Z, 2 * nut.corners_mm)
    assert isinstance(none, str) and "2 flat wall(s)" in none and "none faces another" in none
    higher = through.pocket(walls(8.4, floor=9.0), hole, 8.0, Z, 2 * nut.corners_mm)
    assert isinstance(higher, str) and "0 flat wall(s)" in higher


@pytest.mark.parametrize(
    ("flats", "stated", "said"),
    [
        (8.4, 0.2, []),
        (8.0, 0.0, []),
        (7.9, 0.2, ["the nut doesn't go in", "the assembly file states 0.2"]),
        (8.79, 0.395, ["the nut turns in it"]),
        (9.0, 0.5, ["the nut turns in it"]),
        (8.4, 0.3, ["its play is 0.200 mm a side"]),
    ],
)
def test_a_pocket_fits_where_the_nut_goes_in_cant_turn_and_the_play_is_the_file_s(
    flats: float, stated: float, said: list[str]
) -> None:
    """An M5 nut is 8 mm across its flats at most and 8.79 across its corners at least (ISO
    4032): a pocket narrower than 8 doesn't take it, and one 8.79 or wider lets it turn."""
    nut = assembly.NUTS["m5-nut"]
    found = through.pocket(walls(flats), cylinder(2.75, 0, 8), 8.0, Z, 2 * nut.corners_mm)
    assert isinstance(found, dict)
    wrong = through.nut_fits(found, nut, stated)
    assert len(wrong) == len(said), wrong
    for words, line in zip(said, wrong, strict=True):
        assert words in line


def wall(
    start: tuple[float, float], end: tuple[float, float], floor: float = 8.0, top: float = 12.0
) -> dict:  # type: ignore[type-arg]
    """An upright wall from `start` to `end` as a row with its face's four corners, the open
    side on the left of the way from one to the other."""
    run = np.subtract(end, start)
    low = [np.array([*p, floor]) for p in (start, end)]
    high = [np.array([*p, top]) for p in (start, end)]
    return {"normal": np.array([-run[1], run[0], 0.0]) / np.linalg.norm(run),
            "at": (low[0] + high[1]) / 2, "low": floor, "high": top,
            "corners": np.array([*low, *high])}  # fmt: skip


def nut_slot(x: float, y: float, wide: float, long: float = 16.0) -> list[dict]:  # type: ignore[type-arg]
    """A closed slot round (x, y), `long` along x and `wide` along y: its four walls."""
    a, b, c, d = x - long / 2, x + long / 2, y - wide / 2, y + wide / 2
    round_it = [(a, c), (b, c), (b, d), (a, d)]
    return [wall(round_it[k], round_it[(k + 1) % 4]) for k in range(4)]


@pytest.mark.parametrize("step", [0.0, 0.5])
@pytest.mark.parametrize("narrow", [None, 0, 1, 2])
def test_a_pocket_s_walls_are_only_those_whose_faces_are_at_the_hole(
    step: float, narrow: int | None
) -> None:
    """mqucifer/print-shop#204: three slots 70 mm apart along their walls, each 0.15 mm a side
    over an M5 nut, in line or each 0.5 mm off the last. Each is its own four walls, whichever
    way the axis is read, and a slot too narrow is the only one the nut doesn't go into."""
    nut = assembly.NUTS["m5-nut"]
    places = [(20.0 + 70 * k, 20 + step * k) for k in range(3)]
    wide = [7.9 if k == narrow else 8.3 for k in range(3)]
    planes = [w for p, across in zip(places, wide, strict=True) for w in nut_slot(*p, across)]
    for k, (x, y) in enumerate(places):
        hole = {**cylinder(2.75, 0, 8), "origin": np.array([x, y, 0.0])}
        found = through.pocket(planes, hole, 8.0, Z, 2 * nut.corners_mm, nut.corners_mm / 2)
        assert isinstance(found, dict)
        assert found["walls"] == 4 and found["across_flats_mm"] == pytest.approx(wide[k])
        wrong = through.nut_fits(found, nut, 0.15)
        assert any("the nut doesn't go in" in w for w in wrong) is (k == narrow), wrong
        assert (wrong == []) is (k != narrow)
        assert {tuple(np.round(f["at"][:2], 6)) for f in found["facing"]} == {
            (x, round(y - wide[k] / 2, 6)), (x, round(y + wide[k] / 2, 6)),
            (x - 8, y), (x + 8, y),
        }  # fmt: skip
        # The same part, the bolt's way out along -z: the seat is its level that way.
        over = [{**w, "at": w["at"] * [1, 1, -1], "corners": w["corners"] * [1, 1, -1]}
                for w in planes]
        back = through.pocket(over, hole, 8.0, -Z, 2 * nut.corners_mm, nut.corners_mm / 2)
        assert isinstance(back, dict) and back["walls"] == 4
        assert back["across_flats_mm"] == pytest.approx(wide[k])


def test_a_wall_is_at_the_hole_as_far_aside_as_the_nut_reaches() -> None:
    """The point of a wall's plane nearest the axis is (20, 24.2). A wall cut in two by a notch
    over it, and a neck that starts short of it, are walls the nut's corners meet, 4.395 mm
    either side; a neck 4.5 mm aside isn't. With no room given, it's the face's edge itself."""
    nut, hole = assembly.NUTS["m5-nut"], cylinder(2.75, 0, 8)
    reach, aside = 2 * nut.corners_mm, nut.corners_mm / 2
    under = wall((4, 15.8), (36, 15.8))
    notched = [under, wall((36, 24.2), (21.5, 24.2)), wall((18.5, 24.2), (4, 24.2))]
    cut = through.pocket(notched, hole, 8.0, Z, reach, aside)
    assert isinstance(cut, dict) and (cut["walls"], cut["pairs"]) == (3, 2)
    assert cut["across_flats_mm"] == pytest.approx(8.4)

    for start, across in ((22.0, 7.8), (24.39, 7.8), (24.5, 8.4)):
        neck = [under, wall((start, 24.2), (4, 24.2)), wall((36, 23.6), (start, 23.6))]
        found = through.pocket(neck, hole, 8.0, Z, reach, aside)
        assert isinstance(found, dict)
        assert found["across_flats_mm"] == pytest.approx(across), start
        said = any("the nut doesn't go in" in w for w in through.nut_fits(found, nut, 0.2))
        assert said is (across < nut.flats_mm), start
    ends = [wall((20, 15.8), (36, 15.8)), wall((36, 24.2), (20, 24.2))]
    assert isinstance(through.pocket(ends, hole, 8.0, Z, reach), dict)
    short = [wall((20.01, 15.8), (36, 15.8)), wall((36, 24.2), (20.01, 24.2))]
    assert "0 flat wall(s)" in through.pocket(short, hole, 8.0, Z, reach)


def test_a_face_that_comes_over_the_hole_from_a_far_wall_is_still_in_the_nut_s_way() -> None:
    """A far slot's wall that runs on over this hole from 3 mm above its seat, 3.65 mm from the
    axis: one face, with its ends either side of the hole, and the nut doesn't go in past it.
    The same far wall with nothing over the hole isn't this pocket's, and a hole with no pocket
    says the walls it did take."""
    nut, hole = assembly.NUTS["m5-nut"], cylinder(2.75, 0, 8)
    under, far = wall((4, 15.8), (36, 15.8)), wall((80, 23.65), (40, 23.65))
    reach, aside = 2 * nut.corners_mm, nut.corners_mm / 2
    over = [[0.0, 23.65, z] for z in (11.0, 12.0)]
    joined = {**far, "corners": np.array([*far["corners"], *over])}
    found = through.pocket([under, joined], hole, 8.0, Z, reach, aside)
    assert isinstance(found, dict) and found["across_flats_mm"] == pytest.approx(7.85)
    assert any("the nut doesn't go in" in w for w in through.nut_fits(found, nut, 0.2))
    none = through.pocket([under, far], hole, 8.0, Z, reach, aside)
    assert isinstance(none, str) and "1 flat wall(s)" in none
    assert "4.200 mm from the axis toward (0, -1, 0), its face round (20, 15.8, 10)" in none


def sides(across: float, count: int, turn: float = 0.0) -> list[dict]:  # type: ignore[type-arg]
    """A pocket of `count` flat walls round the axis through (20, 20), each `across` / 2 from
    it, the first facing it from `turn` degrees round from x, from z 8 to 12."""
    found = []
    for k in range(count):
        angle = np.radians(turn + k * 360 / count)
        out = np.array([np.cos(angle), np.sin(angle), 0.0])
        found.append({"normal": -out, "at": np.array([20.0, 20, 10]) + across / 2 * out,
                      "low": 8.0, "high": 12.0})  # fmt: skip
    return found


def test_a_nut_goes_in_only_where_its_corners_fit_between_the_walls_in_some_turn() -> None:
    """mqucifer/print-shop#183: eval-table-1's frame pockets were 8.2 mm squares round M5 nuts,
    which hold the nut's 8 mm flats with 0.1 mm of play and passed. The nut is at least 8.79 mm
    across its corners, so in any turn it's at least 8.79 x cos 15° = 8.490 mm wide along one
    side or the other: its corners pass each wall by 0.145, turned 15°. A hex 8.4 across takes
    it square on, and an octagon 8.75 across turned 7.5° off a flat, where a corner reaches
    4.395 x cos 7.5° = 4.357 mm; one 8.6 across doesn't."""
    nut, hole = assembly.NUTS["m5-nut"], cylinder(2.75, 0, 8)
    square = through.pocket(sides(8.2, 4), hole, 8.0, Z, 2 * nut.corners_mm)
    assert isinstance(square, dict) and through.nut_fits(square, nut, 0.1) == []
    found = through.nut_goes_in(square, nut, 0.25)
    assert found["goes_in"] is False and found["least_off_axis_mm"] is None
    assert found["turn_deg"] % 30 == pytest.approx(15, abs=0.01)
    assert len(found["met"]) == 4
    for met in found["met"]:
        assert met["by_mm"] == pytest.approx(8.79 / 2 * math.cos(math.radians(15)) - 4.1, abs=1e-4)
    for across, count, goes in ((8.4, 6, True), (8.0, 6, True), (8.75, 8, True),
                                (8.6, 8, False), (8.5, 4, True)):  # fmt: skip
        walls_ = sides(across, count)
        pocket = through.pocket(walls_, hole, 8.0, Z, 2 * nut.corners_mm)
        assert isinstance(pocket, dict)
        assert through.nut_goes_in(pocket, nut, 0.0)["goes_in"] is goes, (across, count)
    octagon = through.nut_goes_in(
        through.pocket(sides(8.75, 8), hole, 8.0, Z, 2 * nut.corners_mm), nut, 0.0  # type: ignore[arg-type]
    )
    assert octagon["turn_deg"] % 15 == pytest.approx(7.5, abs=0.01)
    assert -octagon["deepest_mm"] > 0


def test_a_nut_goes_in_off_the_axis_only_as_far_as_the_bolt_moves_in_its_hole() -> None:
    """A slot 8.4 mm wide whose closed end is 4.2 mm from the axis, as `bed/pocket-slot` is: with
    its middle on the axis the nut's corners pass all three walls, turned their best, by
    4.395 x cos 15° - 4.2 = 0.045 mm. Moved 0.085 mm toward the open end, which an M5 bolt in a
    5.5 mm hole can, it goes in; a bolt with no room in its hole can't take it there."""
    nut, hole = assembly.NUTS["m5-nut"], cylinder(2.75, 0, 8)
    slot = [s for k, s in enumerate(sides(8.4, 4)) if k != 0]
    pocket = through.pocket(slot, hole, 8.0, Z, 2 * nut.corners_mm)
    assert isinstance(pocket, dict) and pocket["walls"] == 3
    tight = through.nut_goes_in(pocket, nut, 0.0)
    assert tight["goes_in"] is False and len(tight["met"]) == 3
    assert tight["least_off_axis_mm"] == pytest.approx(0.0846, abs=1e-3)
    assert {round(m["by_mm"], 3) for m in tight["met"]} == {0.045}
    loose = through.nut_goes_in(pocket, nut, 0.25)
    assert loose["goes_in"] is True and loose["met"] == []
    assert loose["off_axis_mm"] == pytest.approx(0.0846, abs=1e-3)
    assert loose["deepest_mm"] == pytest.approx(0, abs=1e-6)
    # Toward the open end, +x.
    first, second = (np.array(b) for b in loose["basis"])
    centre = loose["centre"][0] * first + loose["centre"][1] * second
    assert centre[0] == pytest.approx(0.0846, abs=1e-3)


def test_how_far_a_wall_reaches_into_the_nut_is_read_the_same_from_any_segments() -> None:
    """The second method's figure: a straight wall 4.1 mm from the middle of a hexagon 8.79
    across its corners, turned so a corner points at it, cuts that corner off; the deepest
    point of the wall inside is on the corner's line, 4.395 - 4.1 = 0.295 mm in from the
    corner, and cos 30° x that from the sides either side of it."""
    wall = np.array([[[4.1, -3.0], [4.1, 3.0]]])
    depth = through.deepest_in(wall, 8.79, 0.0, (0.0, 0.0))
    assert depth == pytest.approx(0.295 * math.cos(math.radians(30)), abs=1e-9)
    clear = through.deepest_in(wall + [10.0, 0.0], 8.79, 0.0, (0.0, 0.0))
    assert clear < 0


# A joint's force, shared between its bolts


def pulls(force: list[float], moment: list[float], bolts: list[list[float]]) -> list[float]:
    found = bolt_pulls(
        np.array(force, dtype=float), np.array(moment, dtype=float), np.zeros(3), Z,
        np.array(bolts, dtype=float), FACE,
    )  # fmt: skip
    return [b["pull_n"] for b in found]

# A dovetail: its joint in the file, and its faces pushing only (mqucifer/print-shop#170)

DOVETAIL = {"between": ["a", "b"], "kind": "dovetail", "slides": "-z"}
LATCH = {"on": "a", "arm": [[-3, -1, 10], [3, 2, 30]], "root": "z=30"}
#: A tapered tail's flank, as the planted one leans: 2 mm wider at its far face, 6 mm in, and
#: 2 mm narrower over its 40 mm length. Its share along the slide is the taper's slope.
FLANK = np.array([240.0, 80.0, -12.0]) / np.linalg.norm([240.0, 80.0, -12.0])
DOWN = np.array([0.0, 0.0, -1.0])


def test_a_dovetail_joint_names_the_way_its_tail_slides_in_and_its_latch(tmp_path: Path) -> None:
    """The tail's part is named first and the socket's second. `slides` is the way the tail
    goes in, toward its seat. A latch is the part its tab is on, a box round the tab and the
    plane of its root, as `bend` takes an arm."""
    joint = assembly.read(written(tmp_path, joints=[DOVETAIL])).joints[0]
    assert (joint.kind, joint.between, joint.slides, joint.latch) == (
        "dovetail", ("a", "b"), "-z", None,
    )  # fmt: skip
    assert joint.slides_way() == pytest.approx([0, 0, -1])
    assert joint.holds() is None, "nothing bought holds it"
    latched = assembly.read(written(tmp_path, joints=[{**DOVETAIL, "latch": LATCH}])).joints[0]
    assert latched.latch == assembly.Latch("a", ((-3, -1, 10), (3, 2, 30)), ("z", 30.0))
    # The box's corners in either order.
    turned = {**LATCH, "arm": [[3, 2, 30], [-3, -1, 10]]}
    again = assembly.read(written(tmp_path, joints=[{**DOVETAIL, "latch": turned}])).joints[0]
    assert again.latch == latched.latch


def test_a_latch_named_in_its_part_s_own_axes_turns_and_moves_with_the_part(
    tmp_path: Path,
) -> None:
    """mqucifer/print-shop#295: a part made in its own frame and placed turned, as a table's
    legs are at its corners, has its latch named in that frame, `"frame": "part"`, and the
    latch is carried by the part's `turn` and `at`. Here the tab is on b, turned 90° about z
    and moved to (60, 0, 0): its own (1, 0, 20) is the assembly's (60, 1, 20), and its own +x
    is the assembly's +y. Unturned, or in the assembly's axes, the box is where `arm` says."""
    own = {**LATCH, "on": "b", "frame": "part"}
    latch = assembly.read(written(tmp_path, joints=[{**DOVETAIL, "latch": own}])).joints[0].latch
    assert latch is not None and latch.own and latch.placed
    assert list(latch.shift) == [60, 0, 0]
    assert latch.unplaced([60, 1, 20]) == pytest.approx([1, 0, 20])
    assert latch.way([0, 1, 0]) == pytest.approx([1, 0, 0])
    assert latch.inside([60, 1, 20]) and not latch.inside([1, 0, 20])
    # The box's own x from -3 to 3 runs along the assembly's y, and its y from -1 to 2 along
    # the assembly's -x, from 61 to 58.
    low, high = latch.bounds()
    assert low == pytest.approx([58, -3, 10]) and high == pytest.approx([61, 3, 30])
    assert "in b's own file's axes" in latch.where()
    # In the assembly's axes, the same box is where it's given, and nothing moves it.
    plain = assembly.read(written(tmp_path, joints=[{**DOVETAIL, "latch": LATCH}])).joints[0]
    assert plain.latch is not None and not plain.latch.placed and not plain.latch.own
    assert plain.latch.unplaced([1, 0, 20]).tolist() == [1, 0, 20]
    assert plain.latch.bounds()[0].tolist() == [-3, -1, 10]
    said = {**LATCH, "frame": "assembly"}
    again = assembly.read(written(tmp_path, joints=[{**DOVETAIL, "latch": said}])).joints[0]
    assert again.latch == plain.latch


def test_a_latch_turned_any_way_is_one_box_with_its_corners_where_the_turn_puts_them(
    tmp_path: Path,
) -> None:
    """At 45° about z, as a leg at a table's corner, the box's corners are its own turned:
    the far corner of a box 2 x 2 x 1 from the origin, (2, 2, 1), is at (0, 2√2, 1)."""
    data = json.loads(Path(written(tmp_path)).read_text())
    data["parts"][1].update(turn=[["z", 45]], at=[0, 0, 0])
    latch = {"on": "b", "arm": [[0, 0, 0], [2, 2, 1]], "root": "z=0", "frame": "part"}
    data["joints"] = [{**DOVETAIL, "latch": latch}]
    path = tmp_path / "turned.json"
    path.write_text(json.dumps(data))
    found = assembly.read(str(path)).joints[0].latch
    assert found is not None
    corners = found.corners()
    assert any(np.allclose(c, [0, 2 * math.sqrt(2), 1]) for c in corners)
    assert found.inside([0, math.sqrt(2), 0.5]) and not found.inside([1.5, 0, 0.5])


def test_rays_inside_a_turned_latch_s_box_are_read_as_its_turned_outline(tmp_path: Path) -> None:
    """The way-in's second method sees the latch's box along the slide (mqucifer/print-shop#295).
    A box 2 x 2 turned 45° about z, seen along z, is a square on its corner: its middle,
    (0, √2), is in it, and (1.2, 0.2), inside the box's own unturned square, isn't. A ray
    `pad` off a side is in."""
    data = json.loads(Path(written(tmp_path)).read_text())
    data["parts"][1].update(turn=[["z", 45]], at=[0, 0, 0])
    latch = {"on": "b", "arm": [[0, 0, 0], [2, 2, 1]], "root": "z=0", "frame": "part"}
    data["joints"] = [{**DOVETAIL, "latch": latch}]
    path = tmp_path / "turned.json"
    path.write_text(json.dumps(data))
    found = assembly.read(str(path)).joints[0].latch
    assert found is not None
    at = np.array([[0, math.sqrt(2)], [1.2, 0.2], [0.75 + 0.05, 0.75]])
    assert way_in._seen_in(found, 2, [0, 1], at, 0.0).tolist() == [True, False, False]
    assert way_in._seen_in(found, 2, [0, 1], at, 0.1).tolist() == [True, False, True]


def cgroup(tmp_path: Path, kills: int | None, peak: int, most: int = 3 * 1024**3) -> Path:
    """A made-up container cgroup: its limit, what it held at the most, and its count of what
    the kernel stopped for memory, where it keeps one."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "memory.max").write_text(f"{most}\n")
    (tmp_path / "memory.peak").write_text(f"{peak}\n")
    if kills is not None:
        (tmp_path / "memory.events").write_text(
            f"low 0\nhigh 0\nmax 3\noom {kills}\noom_kill {kills}\noom_group_kill 0\n"
        )
    return tmp_path


def test_a_solve_is_said_to_meet_the_memory_limit_only_where_something_was_stopped_for_it(
    tmp_path: Path,
) -> None:
    """mqucifer/print-shop#295, the operator's review: what the container held at the most
    counts the files it read since it started, so a solve that fails for anything else in a
    container that's been full is no memory failure. Only a process the kernel stopped for
    memory while the solve ran says so: its count, before and after."""
    most = 3 * 1024**3
    killed = cgroup(tmp_path / "killed", 1, most)
    assert memory_met(0, killed) == most
    # Full, but nothing stopped: another failure.
    full = cgroup(tmp_path / "full", 0, most)
    assert memory_met(0, full) is None
    # Stopped before this solve began, by an earlier one: not this solve's.
    assert memory_met(1, killed) is None
    # No count kept, as on a kernel without one: never said to be memory.
    none = cgroup(tmp_path / "none", None, most)
    assert oom_kills(none) is None and memory_met(None, none) is None
    assert oom_kills(killed) == 1


def test_gmsh_s_own_errors_are_said_without_its_summary() -> None:
    """FreeCAD keeps no mesh where gmsh ends with an error, and says only that there's none:
    `load` says gmsh's own words (mqucifer/print-shop#295), as a traced frame's run printed
    them, less the lines that only count them."""
    said = "\n".join([
        "Info    : Meshing 3D...",
        "Error   : Failed to reach critical value in pass 1 for measure(s): ScaledJac",
        "Error   : Optimization failed (some measures below critical value)",
        "Error   : ------------------------------",
        "Error   : Mesh generation error summary",
        "Error   :     2 warnings",
        "Error   :     2 errors",
        "Error   : Check the full log for details",
        "Error   : Optimization failed (some measures below critical value)",
    ])  # fmt: skip
    assert _gmsh_errors(said) == [
        "Failed to reach critical value in pass 1 for measure(s): ScaledJac",
        "Optimization failed (some measures below critical value)",
    ]


@pytest.mark.parametrize(
    ("joint", "said"),
    [
        ({"between": ["a", "b"], "kind": "dovetail"}, "`slides` is the way the tail, on a"),
        ({**DOVETAIL, "slides": "z"}, r"one of \+x, -x, \+y, -y, \+z, -z"),
        ({**DOVETAIL, "slides": "down"}, "toward its seat"),
        # Glue channels are the parts' shape: no field gives glue, or anything else, a figure.
        ({**DOVETAIL, "glue": "epoxy"}, "gives glue: a dovetail gives `slides`"),
        ({**DOVETAIL, "glue_n": 200}, "no field gives glue, a bolt or the joint a figure"),
        ({**DOVETAIL, "pull_n": 200, "source": "a test"}, "gives pull_n, source"),
        ({**DOVETAIL, "bolt": "m5-8.8"}, "gives bolt"),
        ({**DOVETAIL, "bonded": True}, "gives bonded"),
        # And glue can't stand in for it: a glued joint doesn't slide in, or latch.
        ({"between": ["a", "b"], "kind": "bonded", "slides": "-z"}, "never read as glued"),
        ({"between": ["a", "b"], "kind": "bonded", "latch": LATCH}, "only a dovetail slides in"),
        ({"between": ["a", "b"], "kind": "touching", "slides": "-z"}, "never read as touching"),
        ({**DOVETAIL, "latch": "yes"}, "`latch` is"),
        ({**DOVETAIL, "latch": {**LATCH, "holds_n": 50}}, "`latch` is"),
        ({**DOVETAIL, "latch": {**LATCH, "on": "c"}}, "latch is `on` a or b, not c"),
        ({**DOVETAIL, "latch": {**LATCH, "arm": [[0, 0, 0]]}}, "`latch` is"),
        ({**DOVETAIL, "latch": {**LATCH, "arm": [[-3, -1, 10], [3, -1, 30]]}}, "no room inside"),
        ({**DOVETAIL, "latch": {**LATCH, "root": "z=20"}}, "isn't a side of its `arm`"),
        ({**DOVETAIL, "latch": {**LATCH, "root": "w=30"}}, "`root` axis is one of"),
        ({**DOVETAIL, "latch": {**LATCH, "frame": "leg"}}, "latch's `frame` is one of"),
    ],
)  # fmt: skip
def test_a_dovetail_joint_that_gives_anything_else_is_refused(
    tmp_path: Path, joint: dict[str, Any], said: str
) -> None:
    with pytest.raises(NoAnswer, match=said):
        assembly.read(written(tmp_path, joints=[joint]))


def test_petg_s_density_is_the_datasheet_s_with_its_table() -> None:
    """A part's own weight is its solid volume at this: 1.27 g/cm³, ISO 1183, from the
    sheet's "Typical material properties"."""
    petg = assembly.MATERIALS["petg"]
    assert petg.density_g_cm3 == 1.27
    for said in (
        "Prusament PETG's datasheet",
        "version 1.1, 16-02-2022",
        '"Typical material properties"',
        '"Density [g/cm3] 1.27"',
        "ISO 1183",
    ):
        assert said in petg.density_source, said


def test_a_face_is_a_seat_or_a_flank_by_the_way_the_tail_slides_in() -> None:
    assert dovetail.kind(DOWN, DOWN) == "seat", "square to the slide: it stops the tail"
    assert dovetail.kind(FLANK, DOWN) == "flank", "a taper's flank leans into the way in"
    assert dovetail.kind([0, -1, 0], DOWN) == "flank", "along the slide"
    assert dovetail.kind([0, 0, 1], DOWN) == "against", "it faces the way out"
    assert dovetail.kind(FLANK * [1, 1, -1], DOWN) == "against", "a taper pointing the other way"


def tail(seat: bool = False) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """A tapered tail's faces in small pieces of 1 mm²: its two flanks, the floor of its
    socket under its far face, and with `seat` its tip, square to the slide."""
    along, deep = np.meshgrid(np.linspace(30, 70, 21), np.linspace(-6, 0, 7))
    centres, normals = [], []
    for side in (1.0, -1.0):
        across = side * (3 + (along - 30) / 20 - deep / 3)
        centres.append(np.column_stack([across.ravel(), deep.ravel(), along.ravel()]))
        normals.append(np.tile(FLANK * [side, 1, 1], (along.size, 1)))
    across, along = np.meshgrid(np.linspace(-6, 6, 7), np.linspace(30, 70, 21))
    centres.append(np.column_stack([across.ravel(), np.full(across.size, -6.0), along.ravel()]))
    normals.append(np.tile([0.0, -1.0, 0.0], (across.size, 1)))
    if seat:
        across, deep = np.meshgrid(np.linspace(-3, 3, 7), np.linspace(-6, 0, 7))
        centres.append(np.column_stack([across.ravel(), deep.ravel(), np.full(across.size, 30.0)]))
        normals.append(np.tile(DOWN, (across.size, 1)))
    both = np.vstack(centres)
    return both, np.vstack(normals), np.ones(len(both))


def bedded(faces: Any, force: list[float]) -> tuple[dict[str, Any], np.ndarray]:
    centres, normals, areas = faces
    about = np.array([0.0, -3.0, 50.0])
    found = dovetail.bed(centres, normals, areas, np.array(force), np.zeros(3), about)
    return found, found["pressure"] * areas


def test_a_weight_that_seats_a_taper_is_held_by_its_flanks_as_a_wedge() -> None:
    """A weight W on the tail's part pushes the tail down its taper, so the socket pushes it
    back up with W. With no seat under its tip, only the flanks have a share that way: each
    is pushed square to itself by W over twice the taper's slope, 12/253.3, so about 10.6 W.
    Every push is a push, and together they're what the joint carries."""
    faces = tail()
    found, push = bedded(faces, [0, 0, 49.0])
    # The weak spring that takes what no face can holds a millionth of the weight here.
    assert found["holds"] and np.linalg.norm(found["left_n"]) < 1e-3
    assert (found["pressure"] >= 0).all()
    slope = -float(FLANK @ [0, 0, 1])
    assert slope == pytest.approx(12 / np.linalg.norm([240, 80, 12]))
    flanks = push[:147].sum(), push[147:294].sum()
    assert flanks == pytest.approx([49.0 / (2 * slope)] * 2, rel=1e-5)
    assert -(push[:, None] * faces[1]).sum(axis=0) == pytest.approx([0, 0, 49.0], abs=1e-3)
    # The flanks' undercut pulls the tail into its socket, and the socket's floor pushes back.
    assert push[294:].sum() == pytest.approx(2 * flanks[0] * FLANK[1], rel=1e-5)


def test_a_seat_square_to_the_slide_takes_the_weight_off_the_taper() -> None:
    """Each bit of face pushes back in proportion to how far the tail presses into it, and a
    shift down the slide presses a seat by all of it and a flank by the taper's slope of it.
    So a seat of 49 mm² takes nearly all the weight, and the flanks a few percent."""
    found, push = bedded(tail(seat=True), [0, 0, 49.0])
    assert found["holds"]
    seat, flanks = push[-49:].sum(), push[:294].sum()
    assert 0.9 * 49 < seat < 49
    assert 0 < flanks < 0.1 * 49 / (12 / np.linalg.norm([240, 80, 12]))


def test_a_load_that_draws_the_tail_out_is_left_over_as_no_face_can_pull() -> None:
    """Pulled back up the way it came in, no face of the tail pushes that way, seat or no
    seat: the whole pull is left over, and it's said as not held."""
    for seat in (False, True):
        found, push = bedded(tail(seat), [0, 0, -49.0])
        assert not found["holds"]
        assert found["left_n"] == pytest.approx([0, 0, -49.0], abs=1e-3)
        assert push.sum() == pytest.approx(0, abs=1e-3), "nothing pushes"


def test_a_pull_off_the_socket_is_held_by_the_undercut_and_squeezes_a_taper_out() -> None:
    """Pulled off its socket, +y, the tail is held by its flanks' undercut. But a tapered
    flank's push has a share up the slide too, and with no friction counted nothing pushes
    back against that: it's left over, along the way out. With the weight seating it as well,
    more than that share, the joint holds."""
    found, push = bedded(tail(seat=True), [0, -30.0, 0])
    assert not found["holds"]
    assert push[:294].sum() > 0 and found["left_n"][2] < -1, "squeezed out, +z"
    assert abs(found["left_n"][2]) == pytest.approx(push[:294].sum() * 12 / 253.3, rel=0.02)
    seated, _ = bedded(tail(seat=True), [0, -30.0, 49.0])
    assert seated["holds"]


def test_a_latch_is_one_more_face_that_pushes_the_tail_home() -> None:
    """A latch's catch is a face of the tail's part that looks back along the way in. Added
    to the tail's own, it holds exactly what draws the tail out."""
    centres, normals, areas = tail(seat=True)
    catch = (np.array([[0.0, 0.3, 12.0]]), np.array([[0.0, 0.0, 1.0]]), np.array([3.0]))
    every = [np.concatenate([a, b]) for a, b in zip((centres, normals, areas), catch,
                                                    strict=True)]  # fmt: skip
    about = np.array([0.0, 0.3, 12.0])
    found = dovetail.bed(every[0], every[1], every[2], np.array([0, 0, -4.9]), np.zeros(3), about)
    assert found["holds"]
    assert found["pressure"][-1] * 3.0 == pytest.approx(4.9, rel=1e-3)


# Play (mqucifer/print-shop#188)


def square(
    play: float, latch_at: tuple[float, float] | None = None, latch_play: float = 0.2
) -> Any:
    """A square tail 20 x 20 going 20 mm down into a block 40 x 40, by pieces of 0.25 mm²:
    its tip on the socket's floor at z 20 and the blocks' faces round it at z 40, touching,
    and its four flanks `play` clear of the socket's walls. With `latch_at`, a catch of 3 mm²
    at that x and y, at z 22, that pushes the tail home once its own play has closed. Each
    piece's centre, its way out of the tail, its area and its play, and where each face's
    pieces start."""
    step = 0.5
    centres: list[np.ndarray] = []
    normals: list[np.ndarray] = []
    gaps: list[np.ndarray] = []
    starts: dict[str, int] = {}

    def face(name: str, corner: Any, u: Any, v: Any, size: tuple[float, float],
             normal: Any, gap: float, keep: Any = None) -> None:  # fmt: skip
        a, b = np.meshgrid(np.arange(step / 2, size[0], step), np.arange(step / 2, size[1], step))
        at = np.asarray(corner) + a.ravel()[:, None] * u + b.ravel()[:, None] * v
        if keep is not None:
            at = at[keep(at)]
        starts[name] = sum(len(c) for c in centres)
        centres.append(at)
        normals.append(np.tile(normal, (len(at), 1)))
        gaps.append(np.full(len(at), gap))

    x, y, z = np.eye(3)
    face("tip", [-10, -10, 20], x, y, (20, 20), -z, 0.0)
    face("shoulder", [-20, -20, 40], x, y, (40, 40), -z, 0.0,
         lambda at: np.abs(at[:, :2]).max(axis=1) > 10 + play)  # fmt: skip
    for name, corner, along, normal in (
        ("+x", [10, -10, 20], y, x), ("-x", [-10, -10, 20], y, -x),
        ("+y", [-10, 10, 20], x, y), ("-y", [-10, -10, 20], x, -y),
    ):  # fmt: skip
        face(name, corner, along, z, (20, 20), normal, play)
    if latch_at is not None:
        starts["latch"] = sum(len(c) for c in centres)
        centres.append(np.array([[*latch_at, 22.0]]))
        normals.append(np.array([[0.0, 0.0, 1.0]]))
        gaps.append(np.array([latch_play]))
    areas = np.full(sum(len(c) for c in centres), step**2)
    if latch_at is not None:
        areas[-1] = 3.0
    return np.vstack(centres), np.vstack(normals), areas, np.concatenate(gaps), starts


def by_face(push: np.ndarray, starts: dict[str, int]) -> dict[str, float]:
    ends = [*list(starts.values())[1:], len(push)]
    return {k: float(push[a:b].sum()) for (k, a), b in zip(starts.items(), ends, strict=True)}


ABOUT = np.array([0.0, 0.0, 35.0])


def test_a_tail_with_play_shifts_until_a_flank_closes_and_that_flank_takes_the_push() -> None:
    """Pushed sideways, +x, so the socket pushes back -x, a tail whose flanks are clear by
    0.15 mm can't be held by its seats: they only push square to themselves. So it shifts
    0.15 mm, the +x flank closes, and that flank takes the push. Read with no play, nothing
    along x touches, and it's left over."""
    centres, normals, areas, gaps, starts = square(0.15)
    stiff = dovetail.stiffness(1500, centres, ABOUT)
    found = dovetail.bed(centres, normals, areas, np.array([-20.0, 0, 0]), np.zeros(3), ABOUT,
                         gaps, stiff)  # fmt: skip
    push = by_face(found["pressure"] * areas, starts)
    assert found["holds"]
    assert push["+x"] == pytest.approx(20.0, rel=1e-3) and push["-x"] == 0
    assert 0.15 < found["shift_mm"][0] < 0.16, "its play, and a little more as the flank bears"
    assert found["pressed_mm"][starts["+x"]:starts["-x"]].max() > 0.15
    drawn_tight = dovetail.bed(centres[:starts["+x"]], normals[:starts["+x"]],
                               areas[:starts["+x"]], np.array([-20.0, 0, 0]), np.zeros(3),
                               ABOUT)  # fmt: skip
    assert not drawn_tight["holds"], "today's reading: the flanks don't touch, so don't count"


def test_a_weight_on_a_seat_stays_on_it_and_the_flanks_play_doesnt_close() -> None:
    """Pushed straight down its slide, the tail's tip and the blocks' faces round it stop it
    within a few thousandths of a mm, far short of closing 0.15 mm of play: the weight stays on
    the seats, and the flanks carry nothing."""
    centres, normals, areas, gaps, starts = square(0.15)
    stiff = dovetail.stiffness(1500, centres, ABOUT)
    found = dovetail.bed(centres, normals, areas, np.array([0, 0, 49.0]), np.zeros(3), ABOUT,
                         gaps, stiff)  # fmt: skip
    push = by_face(found["pressure"] * areas, starts)
    assert found["holds"]
    assert push["tip"] + push["shoulder"] == pytest.approx(49.0, rel=1e-6)
    assert all(push[k] == 0 for k in ("+x", "-x", "+y", "-y"))
    assert -0.01 < found["shift_mm"][2] < 0, "down, into its seat"
    assert found["pressed_mm"][starts["+x"]:].max() < 0.01


def test_with_no_play_the_faces_stiffness_changes_nothing() -> None:
    """Every face drawn touching: the pushes are the same whatever stiffness they're read at,
    as they always were."""
    centres, normals, areas = tail(seat=True)
    about = np.array([0.0, -3.0, 50.0])
    force, moment = np.array([3.0, -30.0, 49.0]), np.array([100.0, 0, 20.0])
    plain = dovetail.bed(centres, normals, areas, force, moment, about)
    for stiff in (1.0, 1e4):
        again = dovetail.bed(centres, normals, areas, force, moment, about,
                             np.zeros(len(areas)), stiff)  # fmt: skip
        assert again["pressure"] == pytest.approx(plain["pressure"], rel=1e-6, abs=1e-9)
    with pytest.raises(ValueError, match="stiffness"):
        dovetail.bed(centres, normals, areas, force, moment, about, np.full(len(areas), 0.1))


def test_an_off_centre_latch_holds_the_hanging_weight_once_the_tilt_closes_the_flanks() -> None:
    """mqucifer/print-shop#188's lift: the lower part, 1.5 N, hangs on a latch 14 mm and 15 mm
    off the joint's middle. Read with every face where it's drawn, the latch's hook touching,
    the seat beside the latch levers against it and the latch holds several times the weight.
    Read as a print takes it, the lower drops by the latch's 0.2 mm of play, the seats come
    away, and it tilts on the latch until its flanks close: the latch holds the weight, the
    flanks only the turn. With the flanks 1.5 mm clear, the tilt closes the seat beside the
    latch first, and the lever is back."""
    weight = np.array([0.0, 0.0, -1.5])
    for play, latch_play in ((0.15, 0.0), (0.15, 0.2), (1.5, 0.2)):
        centres, normals, areas, gaps, starts = square(play, (14.0, -15.6), latch_play)
        stiff = dovetail.stiffness(1500, centres, ABOUT)
        moment = np.cross(np.array([0, 0, 40.0]) - ABOUT, weight)
        found = dovetail.bed(centres, normals, areas, weight, moment, ABOUT, gaps, stiff)
        push = by_face(found["pressure"] * areas, starts)
        assert found["holds"]
        flanks = sum(push[k] for k in ("+x", "-x", "+y", "-y"))
        if play == 0.15 and latch_play == 0.2:
            assert push["latch"] == pytest.approx(1.5, rel=1e-3)
            assert push["tip"] == push["shoulder"] == 0, "the seats come away"
            assert flanks > 0
            assert all(found["pressed_mm"][starts[k]:starts[k] + 1600].max() >= 0.15
                       for k in ("+x", "-x", "+y", "-y")), "all four close"  # fmt: skip
        else:
            assert push["latch"] > 3 * 1.5, "levered by the seat beside it"
            assert push["shoulder"] > 2 * 1.5 and flanks < 1e-3 * push["latch"]


def test_a_pull_is_shared_between_the_bolts_and_a_push_needs_none() -> None:
    assert pulls([0, 0, 90], [0, 0, 0], [[-5, 0, 0], [5, 0, 0], [0, 3, 0]]) == pytest.approx(
        [30] * 3
    )
    assert pulls([0, 0, -90], [0, 0, 0], [[-5, 0, 0], [5, 0, 0]]) == pytest.approx([0, 0])
    sheared = bolt_pulls(np.array([30.0, 40, 0]), np.zeros(3), np.zeros(3), Z, FACE[:2], FACE)
    assert [b["shear_n"] for b in sheared] == pytest.approx([25, 25])


def test_a_bending_moment_is_held_about_the_face_s_edge_on_the_pushed_side() -> None:
    """A moment of 600 N·mm about y pulls the face's -x side, so the face turns about its edge
    at x +10. One bolt at the middle is 10 mm from it: 60 N.
    Two at x -5 and +5 are 15 and 5 mm from it: 600·15/250 = 36 N and 12 N, which hold 600
    between them. The other way round, the edge is at x -10 and the far bolt is the other."""
    assert pulls([0, 0, 0], [0, 600, 0], [[0, 0, 0]]) == pytest.approx([60])
    two = pulls([0, 0, 0], [0, 600, 0], [[-5, 0, 0], [5, 0, 0]])
    assert two == pytest.approx([36, 12]) and pytest.approx(600) == 36 * 15 + 12 * 5
    assert pulls([0, 0, 0], [0, -600, 0], [[-5, 0, 0], [5, 0, 0]]) == pytest.approx([12, 36])
    # A twist about the faces' normal pulls no bolt.
    assert pulls([0, 0, 0], [0, 0, 600], [[0, 0, 0]]) == pytest.approx([0])


def test_a_push_takes_off_the_moment_and_a_pull_adds_to_it() -> None:
    """A push of 40 N through the middle holds 40 x 10 = 400 N·mm of the 600 about the edge,
    and the bolt the other 200: 20 N. A push of 60 N or more holds it all. A pull of 40 N is the
    bolt's as well as the moment's 60."""
    assert pulls([0, 0, -40], [0, 600, 0], [[0, 0, 0]]) == pytest.approx([20])
    assert pulls([0, 0, -60], [0, 600, 0], [[0, 0, 0]]) == pytest.approx([0])
    assert pulls([0, 0, 40], [0, 600, 0], [[0, 0, 0]]) == pytest.approx([100])


def test_an_element_s_forces_balance_and_do_the_work_its_strain_stores() -> None:
    """One second-order tetrahedron, stretched evenly: 1% along x, shrinking 0.38 of that along
    y and z, which is a plain pull of 15 MPa at 1500 MPa. The forces on its ten nodes add up to
    nothing and turn it no way, and the work they do, Σ f·u, is the stress times the strain
    times its volume. Moved and turned as a whole, it carries nothing."""
    corners = np.array([[0.0, 0, 0], [6, 0, 0], [1, 5, 0], [2, 1, 4]])
    mids = np.array([(corners[i] + corners[j]) / 2 for i, j in MIDS])
    places = np.concatenate([corners, mids])[None]
    stretch = np.diag([0.01, -0.0038, -0.0038])
    forces = element_forces(places, places @ stretch, 1500.0, 0.38)[0]
    assert forces.sum(axis=0) == pytest.approx([0, 0, 0], abs=1e-9)
    assert np.cross(places[0], forces).sum(axis=0) == pytest.approx([0, 0, 0], abs=1e-9)
    volume = abs(np.linalg.det(corners[1:] - corners[0])) / 6
    assert (forces * (places[0] @ stretch)).sum() == pytest.approx(15.0 * 0.01 * volume)
    turn = np.array([[0.0, -1e-3, 0], [1e-3, 0, 0], [0, 0, 0]])
    still = element_forces(places, places @ turn.T + 0.5, 1500.0, 0.38)[0]
    assert still == pytest.approx(np.zeros((10, 3)), abs=1e-9)


def wired_mesh(corners: np.ndarray, elements: list[list[int]], bent: dict[tuple[int, int], Any]
               ) -> tuple[np.ndarray, np.ndarray]:  # fmt: skip
    """Second-order tetrahedra on `corners`, as FreeCAD gives them: each element's four corners
    and then its mid-side nodes in `MIDS`' order, one node to each side, shared by every element
    with that side, halfway along it or moved by `bent[side]`. The nodes, and the elements as
    rows of them."""
    points = [*corners]
    mid: dict[tuple[int, int], int] = {}
    rows = []
    for element in elements:
        row = list(element)
        for i, j in MIDS:
            side = (min(element[i], element[j]), max(element[i], element[j]))
            if side not in mid:
                mid[side] = len(points)
                points.append((corners[side[0]] + corners[side[1]]) / 2 + bent.get(side, 0.0))
            row.append(mid[side])
        rows.append(row)
    return np.array(points), np.array(rows)


def guessed(wired: np.ndarray, points: np.ndarray) -> np.ndarray:
    """The one pass's wiring before mqucifer/print-shop#320: each side the mid-side node
    nearest its straight midpoint."""
    places = points[wired]
    between = np.stack([(places[:, i] + places[:, j]) / 2 for i, j in MIDS], axis=1)
    apart = np.linalg.norm(between[:, :, None, :] - places[:, None, 4:, :], axis=3)
    pick = apart.argmin(axis=2)
    return np.concatenate([wired[:, :4], np.take_along_axis(wired[:, 4:], pick, axis=1)], 1)


def test_each_element_s_mid_side_nodes_are_freecad_s_and_checked_on_their_own_sides() -> None:
    """mqucifer/print-shop#320: the one pass took each mid-side node by where it lies, the one
    nearest its side's straight midpoint. On a small curved element, as on a bolt's bore, that
    gave one side's node to another: a sliver whose two crossing sides' midpoints are 0.1 mm
    apart, one of them bent 0.12 mm off its chord toward the other, had its other node wired
    twice and its own never. FreeCAD's order is taken, and checked: every node distinct, each
    mid-side node its side's in every element with that side, and on its own side's curve. The
    guess's wiring fails that; FreeCAD's passes, and so does a side bent round a quarter circle.
    One node swapped for another, or moved past the middle half of its side, or further off it
    than half its length, or a corner given as a mid-side node, fails."""
    h = 0.1
    sliver = np.array([[0.0, 0, 0], [1, 1, 0], [1, 0, h], [0, 1, h], [1, 1, 1]])
    points, wired = wired_mesh(sliver, [[0, 1, 2, 3], [1, 2, 3, 4]], {(2, 3): [0, 0, -0.12]})
    assert not misordered(wired, points).any()
    guess = guessed(wired, points)
    assert len(set(guess[0].tolist())) == 9, "a node wired twice, and the sixth never"
    assert misordered(guess, points)[0]
    # A side of a bore 2.75 mm round, a quarter circle of it: its node 0.81 mm off its chord.
    r = 2.75
    quarter = np.array([[r, 0, 0], [0, r, 0], [0, 0, 3.0], [r, r, 3]])
    sag = r * (1 - math.cos(math.pi / 4))
    out = np.array([1.0, 1, 0]) / math.sqrt(2)
    points, wired = wired_mesh(quarter, [[0, 1, 2, 3]], {(0, 1): -sag * out})
    assert not misordered(wired, points).any()

    def wrong(change: Any) -> bool:
        points, wired = wired_mesh(sliver, [[0, 1, 2, 3], [1, 2, 3, 4]], {})
        points, wired = points.copy(), wired.copy()
        change(points, wired)
        return bool(misordered(wired, points).any())

    assert not wrong(lambda p, w: None)

    def swapped(p: np.ndarray, w: np.ndarray) -> None:
        w[1, [5, 6]] = w[1, [6, 5]]

    def along(p: np.ndarray, w: np.ndarray) -> None:
        p[w[0, 4]] += 0.26 * (p[w[0, 1]] - p[w[0, 0]])

    def aside(p: np.ndarray, w: np.ndarray) -> None:
        p[w[0, 4]] += [0, 0, 0.75]

    def a_corner(p: np.ndarray, w: np.ndarray) -> None:
        w[1, 9] = 0

    for change in (swapped, along, aside, a_corner):
        assert wrong(change), change.__name__
    assert misordered(wired[:, :9], points).all(), "nine nodes aren't an element's ten"


def test_an_element_s_stiffness_times_its_movement_is_its_forces() -> None:
    """mqucifer/print-shop#320: the one pass's balance holds what's left at each node to what
    the solve's own figures can leave there, through each element's stiffness. On 50 made-up
    second-order tetrahedra, long, flat and with their sides bent, the stiffness times any
    movement is the element's forces (`element_forces`), and it's symmetric."""
    rng = np.random.default_rng(320)
    for _ in range(50):
        corners = rng.normal(size=(4, 3)) * [3.0, 1.0, 0.3]
        mids = np.array([(corners[i] + corners[j]) / 2 for i, j in MIDS])
        places = np.concatenate([corners, mids + rng.normal(size=(6, 3)) * 0.02])[None]
        moved = rng.normal(size=(1, 10, 3))
        stiffness = element_stiffness(places, 1500.0, 0.38)
        forces = np.einsum("naibk,nbk->nai", stiffness, moved)
        assert forces == pytest.approx(element_forces(places, moved, 1500.0, 0.38), rel=1e-9)
        flat = stiffness.reshape(30, 30)
        assert flat == pytest.approx(flat.T, rel=1e-9, abs=1e-9 * float(np.abs(flat).max()))


def test_a_movement_read_back_is_within_half_a_unit_in_its_last_figure() -> None:
    """mqucifer/print-shop#320: CalculiX prints each movement to seven figures, E13.6, and its
    .frd has six, E12.5: one read back is within half a unit in its last figure of what was
    solved, and naught is naught."""
    solved = np.array([1.23456749e-3, -9.99999949e-1, 0.0, 4.4e-12])
    printed = np.array([float(f"{v:.6E}") for v in solved])
    apart = figures(printed)
    assert np.all(np.abs(printed - solved) <= apart)
    assert apart == pytest.approx([5e-10, 5e-8, 0.0, 5e-19], rel=1e-9, abs=0)
    written = np.array([float(f"{v:.5E}") for v in solved])
    assert np.all(np.abs(written - solved) <= figures(written, 6))


# Statics across a joint


def chain(tmp_path: Path, held: str | None = "a", loop: bool = False) -> assembly.Assembly:
    for name in ("a.step", "b.step", "c.step"):
        (tmp_path / name).write_text("")
    joints = [{"between": ["a", "b"], "kind": "bonded"}, {"between": ["b", "c"], "kind": "bonded"}]
    if loop:
        joints.append({"between": ["c", "a"], "kind": "bonded"})
    parts = [{"name": n, "file": f"{n}.step", "layers": "z"} for n in "abc"]
    path = tmp_path / "chain.json"
    path.write_text(json.dumps({"parts": parts, "joints": joints}))
    return assembly.read(str(path))


def test_statics_gives_a_joint_the_load_beyond_it(tmp_path: Path) -> None:
    """a is held, and b and c hang off it in a row. The joint a+b carries both loads, and b+c
    only c's, each with its moment about the joint. With c held too, or the parts joined in a
    ring, statics alone doesn't say."""
    row = chain(tmp_path)
    loads = [
        {"part": "b", "middle": [10.0, 0, 0], "force": [0.0, 0, -3]},
        {"part": "c", "middle": [20.0, 0, 0], "force": [0.0, 0, -5]},
    ]
    centre = np.zeros(3)
    force, moment = beyond(row, row.joints[0], loads, {"a"}, centre)  # type: ignore[misc]
    assert force == pytest.approx([0, 0, -8]) and moment == pytest.approx([0, 130, 0])
    force, moment = beyond(row, row.joints[1], loads, {"a"}, centre)  # type: ignore[misc]
    assert force == pytest.approx([0, 0, -5]) and moment == pytest.approx([0, 100, 0])
    # Held at the far end instead, what the second part puts on the first is the other way.
    force, _ = beyond(row, row.joints[0], loads, {"c"}, centre)  # type: ignore[misc]
    assert force == pytest.approx([0, 0, 0]), "nothing is on a, the free side"
    loads.append({"part": "a", "middle": [0.0, 0, 0], "force": [0.0, 0, -2]})
    force, _ = beyond(row, row.joints[0], loads, {"c"}, centre)  # type: ignore[misc]
    assert force == pytest.approx([0, 0, 2]), "b holds a up against its 2 N"
    assert beyond(row, row.joints[0], loads, {"a", "c"}, centre) is None
    ring = chain(tmp_path, loop=True)
    assert beyond(ring, ring.joints[0], loads, {"a"}, centre) is None


# Where they run, and the toolset


def test_a_dovetail_s_numbers_have_the_shape_a_need_reads() -> None:
    """A need names a dovetail's figures by their path, such as
    `joints.upper+lower.latch.holds_n`, so the shapes say what's there."""
    tab = {"across_at": [0, 0, 0], "across_layers_pct": 0.2, "elements": 9, "mesh_mm": 0.6,
           "stretch_at": [0, 0, 0], "stretch_is": "pull", "stretch_pct": 0.5}  # fmt: skip
    face = {"kind": "seat", "at": [0, 0, 0], "normal": [0, 0, -1], "area_mm2": 48.0,
            "push_n": 46.0, "bears_mm2": 48.0, "pressure_mpa": 1.0, "pressure_limit_mpa": 14.0,
            "pressed": "along its layers", "pressed_part": "lower", "play_mm": 0.15,
            "closed_mm": 0.15}  # fmt: skip
    joint = {"kind": "dovetail", "slides": "-z", "drive_n": 49.0, "opens": False,
             "latched": True, "left_n": [0, 0, 0], "left_nmm": [0, 0, 0], "faces": [face],
             "shift_mm": [0.1, 0, 0], "turn_deg": [0, 0.4, 0], "faces_move_mm": 0.3,
             "latch": {"on": "upper", "catch_mm2": 3.0, "catch_at": [0, 0, 12], "play_mm": 0.2,
                       "holds_n": 5.0, "pressure_mpa": 1.7, "pressure_limit_mpa": 14.0,
                       "tab": tab},
             "neck": tab, "walls": tab}  # fmt: skip
    numbers = {"joints": {"upper+lower": joint}, "lift": "upper"}
    assert reports.unlike("load", numbers) == []
    assert reports.wrong_path("load", "joints.upper+lower.latch.holds_n") is None
    assert reports.wrong_path("load", "joints.upper+lower.drive_n") is None
    assert reports.wrong_path("load", "joints.upper+lower.neck.across_layers_pct") is None
    assert reports.wrong_path("load", "joints.upper+lower.faces_move_mm") is None
    wrong = {"joints": {"upper+lower": {**joint, "faces": [{**face, "glue_n": 9.0}]}}}
    assert "glue_n" in reports.unlike("load", wrong)[0]


def test_load_runs_in_the_second_image_and_fit_bed_in_the_first() -> None:
    assert host.image_for(["load", "table.json", "--weight", "5"]) == host.CAE_IMAGE
    assert host.image_for(["fit-bed", "table.json"]) == host.IMAGE


def need(command: str, measures: str) -> dict[str, Any]:
    return {
        "id": "it",
        "what": "what it must do",
        "source": "request",
        "quote": "It holds 5 kg at the middle of its top",
        "check": {"by": "bench", "command": command, "measures": measures},
    }


def test_the_furniture_toolset_gives_load_and_fit_bed_and_its_skill() -> None:
    assert toolsets.named("Furniture") is FURNITURE
    assert FURNITURE.added == ("load", "fit-bed") and set(FURNITURE.added) <= set(needs.COMMANDS)
    assert set(toolsets.CORE.commands) < set(FURNITURE.commands)
    assert FURNITURE.required[0] == "designing-furniture"
    assert "designing-furniture" in skills.registry(FURNITURE.skills)
    assert "designing-furniture" not in skills.registry(toolsets.CORE.skills)
    # An enclosure has them too (mqucifer/print-shop#512).
    assert FURNITURE in toolsets.homes("load") and FURNITURE in toolsets.homes("fit-bed")
    assert "`load`, `fit-bed`" in FURNITURE.said() and "`designing-furniture`" in FURNITURE.said()


def test_a_load_need_takes_its_weight_from_the_request() -> None:
    def read(entry: dict[str, Any], toolset: toolsets.Toolset = FURNITURE) -> list[str]:
        return needs.read([entry], REQUEST, "", toolset)[1]

    assert read(need("load table.json --weight 5 --at 200,200,520", "load")) == []
    assert (
        "its limit 2 isn't in its quote"
        in read(need("load table.json --weight 2 --at 200,200,520", "load"))[0]
    )
    assert read(need("fit-bed table.json", "bed-fit")) == []
    assert (
        "`fit-bed` doesn't measure that: `load` does" in read(need("fit-bed table.json", "load"))[0]
    )
    core = read(need("load table.json --weight 5 --at 200,200,520", "load"), toolsets.CORE)
    assert "`load` is in the enclosure and furniture toolsets, and this run's is the core" in (
        core[0]
    )


def test_a_lift_need_has_no_weight_to_quote() -> None:
    """Lifted by its top, what hangs is the parts' own weight, which the bench works out
    (mqucifer/print-shop#170): a `lift` need gives `--lift` and no figure. A `load` need
    still gives the request's weight, and one given `--lift` is told it's a `lift`
    (mqucifer/print-shop#462)."""

    def read(entry: dict[str, Any]) -> list[str]:
        return needs.read([entry], REQUEST, "", FURNITURE)[1]

    assert read(need("load table.json --lift top", "lift")) == []
    assert "`lift` is read by `load` with `--lift`" in read(
        need("load table.json --weight 5 --at 200,200,520", "lift")
    )[0]
    assert "a `load` need gives its limit, `--weight`" in read(
        need("load table.json --at 200,200,520", "load")
    )[0]
    assert 'which takes no limit. Declare it `"measures": "lift"`' in read(
        need("load table.json --lift top", "load")
    )[0]
    lift = FURNITURE.measure("lift")
    assert lift is not None and not lift.limited


def test_the_skill_says_how_to_split_and_gives_each_check_its_command() -> None:
    body = skills.registry(skills.ALL)["designing-furniture"][1]
    for said in (
        "Split along the load's path, not across it",
        "Put each joint where the load is low",
        "Lay each part so its layers run along its pull",
        "never a printed thread",
        "Never change the weight",
        # mqucifer/print-shop#168: through-bolts hold a printed assembly, and glue doesn't.
        "A printed assembly is held mechanically, never by glue",
        "Don't choose `bonded` to hold printed parts together",
        "`through` where it takes load",
        "A through joint is never `OK` on its bolt alone",
        '"kind": "through", "bolt": "m5-8.8", "nut": "m5-nut"',
        # mqucifer/print-shop#170: a part split for the bed, its dovetail, its latch.
        "a part split for the bed joins with a tapered dovetail",
        "The taper points so the weight seats it",
        "Glue channels are a second hold only",
        "A latch holds the lift",
        "A leg prints on its side, with its curve in the bed's plane",
        '"kind": "dovetail", "slides": "-z"',
        "a dovetail is never named `bonded`",
        "`load assembly.json --lift top`",
    ):
        assert said in body, said
    for measure in FURNITURE.measures:
        if measure.name in ("load", "lift", "bed-fit"):
            assert f"| `{measure.name}` | `{measure.commands[0]} " in body, measure.name
    for term in ("load path", "layers", "split", "joint", "seat", "tail", "latch", "assembly file"):
        assert f"- **{term}**:" in body, term


def test_what_stops_a_step_of_load_is_said_with_the_step_never_as_an_error_alone() -> None:
    """mqucifer/print-shop#319: a lamp's rib read `NO ANSWER: ValueError: attempt to get argmax
    of an empty sequence`, with nothing of which part or what step. Whatever stops a step is said
    with it; a reason `load` gives itself is said as it is."""
    with pytest.raises(NoAnswer) as raised, step("reading the part rib, at a mesh of at most 5 mm"):
        np.array([]).argmax()
    assert str(raised.value) == (
        "load stopped reading the part rib, at a mesh of at most 5 mm: ValueError: attempt to "
        "get argmax of an empty sequence"
    )
    assert isinstance(raised.value.__cause__, ValueError)
    with pytest.raises(NoAnswer) as given, step("joining the parts"):
        raise NoAnswer("joined, the part rib isn't the solid it was")
    assert str(given.value) == "joined, the part rib isn't the solid it was"
    with step("reading the loaded places"):
        pass


def test_a_triangle_taken_by_its_corners_lies_on_the_face_or_is_left_out() -> None:
    """mqucifer/print-shop#319: on a straight-sided mesh a triangle is on a face where its
    corners are, and lies on it. On a peg 3 mm round, a triangle of its side lies on the side;
    one of its end whose corners are all on the round edge, whose middle is nearer the side than
    its longest side's sag, lies square to the side and isn't on it; a flat triangle lies on its
    plane, and not 0.01 mm off it."""
    radius, bend = 3.0, 1 / 3.0

    def rim(degrees: float, z: float = 0.0) -> np.ndarray:
        angle = math.radians(degrees)
        return np.array([radius * math.cos(angle), radius * math.sin(angle), z])

    def on_side(corners: np.ndarray) -> bool:
        middle = corners.mean(axis=0)
        out = np.array([middle[0], middle[1], 0.0]) / math.hypot(middle[0], middle[1])
        return lies_on(corners, out * radius + [0, 0, middle[2]], out, bend)

    assert on_side(np.array([rim(0), rim(30), rim(0, 5)]))
    assert on_side(np.array([rim(0), rim(90), rim(45, 4)])), "a coarse one too"
    end = np.array([rim(-30), rim(0), rim(30)])
    middle = end.mean(axis=0)
    longest = float(np.linalg.norm(end[2] - end[0]))
    assert radius - math.hypot(middle[0], middle[1]) < longest**2 * bend / 8
    assert not on_side(end)
    assert not on_side(np.array([rim(0), rim(120), rim(240)]))
    flat = np.array([[0, 0, 2.0], [4, 0, 2], [0, 3, 2]])
    up = np.array([0, 0, 1.0])
    assert lies_on(flat, flat.mean(axis=0), up, 0.0)
    assert not lies_on(flat + [0, 0, 0.01], flat.mean(axis=0), up, 0.0)


def _read_with(core: dict[str, Any]) -> dict[str, Any]:
    base = {"cell_mm": 1.2, "cell": "the part", "across_layers_pct": 0.1,
            "across_limit_pct": 0.481, "stretch_pct": 0.2, "stretch_limit_pct": 1.51,
            "near_limit": [{"at": [0.0, 0.0, 0.0], "reading": "across", "pct": 0.5,
                            "mesh_mm": 20.0},
                           {"at": [5.0, 5.0, 5.0], "reading": "stretch", "pct": 1.3,
                            "mesh_mm": 20.0}]}  # fmt: skip
    return {"parts": {"leg": {"cores": [{**base, **core}]}}}


def test_a_core_read_near_its_limit_in_coarse_elements_is_meshed_again_finer() -> None:
    """mqucifer/print-shop#363 and its cold review: every place either mesh lists in a core's
    coarse elements (`_Model._near_limit`) at its limit over `REFINE_COARSE_FACTOR` or more, as
    a coarse read's under-reading could take it there, however fine the elements its worst lies
    in, is meshed again finer, at `REFINE_SIZE_CELLS` of its cell, no finer than
    `HELD_FINEST`, out `REFINE_CELLS` cells or `HELD_ZONE`, whichever is more, each with what
    it read first, one to a box; and where its worst lies in coarse elements, its highest
    places whatever their share. A read failing beyond doubt, or whose coarse places can't
    reach its limit, or a mesh no coarser than that, is read as it was."""
    near = max(load.REFINE_SIZE_CELLS * 1.2, load.HELD_FINEST)
    reach = max(load.REFINE_CELLS * 1.2, load.HELD_ZONE)
    # Either side of its limit, as a real leg's core across its layers read: both places.
    over, under = _read_with({"across_layers_pct": 0.55}), _read_with({"across_layers_pct": 0.40})
    found = load.refined(over, under, 20.0)
    assert sorted(p[:3] for p in found) == [([0.0, 0.0, 0.0], near, reach),
                                            ([5.0, 5.0, 5.0], near, reach)]
    # A place in elements no coarser than its aim is said, marked resolved, and not refined:
    # it tells a study's strategy where (mqucifer/print-shop#385).
    marked = _read_with({"across_layers_pct": 0.55, "near_limit": [
        {"at": [0.0, 0.0, 0.0], "reading": "across", "pct": 0.5, "mesh_mm": 20.0},
        {"at": [5.0, 5.0, 5.0], "reading": "stretch", "pct": 1.3, "mesh_mm": near,
         "resolved": True}]})
    assert [p[0] for p in load.refined(marked, marked, 20.0)] == [[0.0, 0.0, 0.0]]
    why = next(p[3] for p in found if p[0] == [0.0, 0.0, 0.0])
    assert why["reading"] == "across" and why["first_pct"] == 0.5
    assert why["limit_pct"] == 0.481 and why["first_cell_mesh_mm"] == 20.0
    # Both under it, one within `REFINE_DOUBT`: in doubt.
    close = _read_with({"stretch_pct": 1.45})
    assert len(load.refined(close, _read_with({"stretch_pct": 1.2}), 20.0)) == 2
    # Both well under it, and its coarse places too far under for a coarse read's
    # under-reading to take them there (0.21 and 0.26 of their limits, under 1/3.2): not in
    # doubt.
    far = {"near_limit": [{"at": [0.0, 0.0, 0.0], "reading": "across", "pct": 0.1,
                           "mesh_mm": 20.0},
                          {"at": [5.0, 5.0, 5.0], "reading": "stretch", "pct": 0.4,
                           "mesh_mm": 20.0}]}  # fmt: skip
    assert load.refined(_read_with({"stretch_pct": 1.23, **far}),
                        _read_with({"stretch_pct": 0.94, **far}), 20.0) == []  # fmt: skip
    # The same places at a third of their limits: refined, a coarse read 3.2 times under.
    third = {"near_limit": [{"at": [0.0, 0.0, 0.0], "reading": "across", "pct": 0.16,
                             "mesh_mm": 20.0}]}  # fmt: skip
    assert len(load.refined(_read_with({"stretch_pct": 0.5, **third}),
                            _read_with({"stretch_pct": 0.5, **third}), 20.0)) == 1
    # Both over it, its elements' size not known: in doubt, refined.
    high = _read_with({"across_layers_pct": 1.5})
    assert load.refined(high, high, 20.0)
    # A coarse cell over its limit by 15% to 30% on both meshes, as a real leg's first read:
    # refined, not a FAIL, as such a cell over-reads.
    for share in (1.15, 1.3):
        reading = share * 0.481
        assert load.refined(_read_with({"across_layers_pct": reading}),
                            _read_with({"across_layers_pct": reading}), 20.0)  # fmt: skip
    # The same, its worst cells already in elements at its aim on both meshes, an aim above
    # the floor (a 4.07 mm cell): a finer mesh wouldn't move them, so it fails beyond doubt.
    at_aim = max(load.REFINE_SIZE_CELLS * 4.07, load.HELD_FINEST)
    sized = {"cell_mm": 4.07, "across_layers_pct": 1.3 * 0.481, "across_cell_mesh_mm": at_aim}
    assert load.refined(_read_with(sized), _read_with(sized), 20.0) == []
    # Over by 3.2 times on both meshes, in coarse elements: refined, not a FAIL, as a coarse
    # read over-reads a core by that much (the planted 4-60 beam's 1.285% read 0.399% refined;
    # the Sponsor's decision, an unresolved reading in doubt whatever its share). Resolved,
    # over by more than `REFINE_DOUBT`: a FAIL beyond doubt.
    coarse_over = _read_with({"across_layers_pct": 3.2 * 0.481, "stretch_pct": 1.45,
                              "across_cell_mesh_mm": 20.0, "stretch_cell_mesh_mm": 20.0})
    assert load.refined(coarse_over, coarse_over, 20.0)
    # Resolved, a cell whose aim is above the floor (4.07 mm, grid at 20%): beyond doubt.
    wide = max(load.REFINE_SIZE_CELLS * 4.07, load.HELD_FINEST)
    sure = _read_with({"cell_mm": 4.07, "across_layers_pct": 1.2 * 0.481, "stretch_pct": 1.45,
                       "across_cell_mesh_mm": wide, "stretch_cell_mesh_mm": wide})
    assert load.refined(sure, sure, 20.0) == []
    # The same, its worst across its layers within a cell of a held face's edge: unresolved,
    # never beyond doubt, refined (the operator's ruling, (B)).
    edged = _read_with({"cell_mm": 4.07, "across_layers_pct": 1.2 * 0.481, "stretch_pct": 1.45,
                        "across_cell_mesh_mm": wide, "stretch_cell_mesh_mm": wide,
                        "held_edge": [{"reading": "across", "off_mm": 2.2, "cell_mm": 4.07}]})
    assert load.refined(edged, edged, 20.0)
    # The same at a 1.2 mm cell, its aim 0.6 mm under the 1 mm floor: unresolved however fine
    # its elements, so never beyond doubt, and refined (the operator's ruling).
    floored = _read_with({"across_layers_pct": 1.2 * 0.481, "stretch_pct": 1.45,
                          "across_cell_mesh_mm": near, "stretch_cell_mesh_mm": near})
    assert load.refined(floored, floored, 20.0)
    # And a skin's: no cell of its own to refine, so only past `REFINE_SURE`.
    skin = {"across_layers_pct": 1.6, "across_limit_pct": 1.0}
    failing = {"parts": {"leg": {**over["parts"]["leg"], **skin}}}
    assert load.refined(failing, {"parts": {"leg": {**under["parts"]["leg"], **skin}}},
                        20.0) == []  # fmt: skip
    nearer = {"parts": {"leg": {**over["parts"]["leg"], "across_layers_pct": 1.3,
                                "across_limit_pct": 1.0}}}
    assert load.refined(nearer, nearer, 20.0)
    # Under its limit and out of doubt, but its worst read in elements many times its aim:
    # refined whatever its share, as such a reading is the mesh's (the Sponsor's decision on
    # mqucifer/print-shop#363). Resolved: not.
    coarse = {"stretch_pct": 0.7 * 1.51, "stretch_cell_mesh_mm": 20.0,
              "across_cell_mesh_mm": 20.0}
    assert load.refined(_read_with(coarse), _read_with(coarse), 20.0)
    # Its worst resolved, but places listed in coarse elements that could reach its limit:
    # refined, as the worst's own elements don't speak for them (the cold review).
    resolved = {**coarse, "stretch_cell_mesh_mm": near, "across_cell_mesh_mm": near}
    assert load.refined(_read_with(resolved), _read_with(resolved), 20.0)
    assert load.refined(_read_with({**resolved, **far}), _read_with({**resolved, **far}),
                        20.0) == []  # fmt: skip
    low = {**coarse, "stretch_pct": 0.3 * 1.51}
    assert load.refined(_read_with(low), _read_with(low), 20.0)
    # The coarser mesh refined at `REFINE_COARSER` times the finer's size, so the second check
    # reads the mesh there, not gmsh's spread at one size.
    places = load.refined(over, under, 20.0)
    assert [p[1] for p in load.coarser_refine(places)] == [
        pytest.approx(load.REFINE_COARSER * p[1]) for p in places]
    # No place near its limit in coarse elements: read as it was.
    bare = _read_with({"across_layers_pct": 0.55, "near_limit": []})
    assert load.refined(bare, bare, 20.0) == []
    # A mesh no coarser than its aim already.
    assert load.refined(over, under, near) == []
    # A solid part, or one with no cell: nothing.
    solid: dict[str, Any] = {"parts": {"leg": {"part": {}}}}
    assert load.refined(solid, solid, 20.0) == []
    none = _read_with({"cell_mm": 0, "across_layers_pct": 0.55})
    assert load.refined(none, none, 20.0) == []


def test_a_held_face_s_coarser_mesh_is_coarser_there_too() -> None:
    """mqucifer/print-shop#363's review: a printed part's held faces were meshed at the same
    size on both meshes, so the second check there read gmsh's spread at one size, not the
    mesh's own. The coarser mesh's held size is `COARSER` times the finer's, as its refined
    places are (`coarser_refine`); its zone's depth the same."""
    from types import SimpleNamespace

    fine = SimpleNamespace(size=5.0, finest_cell=lambda: 1.357, held_scale=1.0)
    held = load._Model.held_mesh(fine)  # type: ignore[arg-type]
    assert held is not None
    near, deep = held
    coarse = SimpleNamespace(size=7.5, finest_cell=lambda: 1.357, held_scale=1.0)
    load.coarser(coarse, ([], 0))  # type: ignore[arg-type]
    assert coarse.held_scale == load.COARSER
    held_coarse = load._Model.held_mesh(coarse)  # type: ignore[arg-type]
    assert held_coarse is not None
    near_coarse, deep_coarse = held_coarse
    assert near_coarse == pytest.approx(load.COARSER * near)
    assert deep_coarse == pytest.approx(deep)


def _regions_read(width: float, low: tuple[float, float, float] = (55.0, 7.0, 0.0),
                  turn: np.ndarray | None = None, at: tuple[float, float, float] = (0, 0, 0),
                  kind: str = "box") -> tuple[Any, dict[str, Any]]:
    """An assembly of one printed part, `turn`ed and placed `at`, with one region whose cells
    are `width` mm across at their narrowest, from `low` in its own axes: as `load.resolved`
    asks of them."""
    from types import SimpleNamespace

    from print_shop.bench.as_printed import Extent

    high = (low[0] + 3 * width, low[1] + width, low[2] + 10.0)
    region = SimpleNamespace(name="middle", kind=kind)
    part = SimpleNamespace(name="bar", at=at,
                           matrix=lambda: np.eye(3) if turn is None else turn)
    layered = SimpleNamespace(regions=[(region, None)], extents={
        "middle": Extent(low, high, width, 3 * width * width * 10.0)})
    return SimpleNamespace(parts=[part]), {"bar": layered}


def test_each_region_is_meshed_three_elements_across_on_the_coarser_mesh() -> None:
    """mqucifer/print-shop#481: a region smaller than the mesh was one or two elements across,
    its figure the mesh's, and its two meshes read it apart, DISAGREE. Each region's cells are
    meshed `REGION_ACROSS` elements across their narrowest width on the coarser mesh and
    `COARSER` times finer on the finer, within their box, an element past it each way, turned
    and placed as the part is; graded out to the mesh's own and never coarser: gmsh's least of
    that and every other size. One the mesh already resolves keeps the mesh's own."""
    from types import SimpleNamespace

    assembly, cores = _regions_read(3.0)
    (one,) = load.resolved(assembly, cores)
    near = 3.0 / (load.REGION_ACROSS * load.COARSER)
    assert (one.part, one.region, one.width_mm) == ("bar", "middle", 3.0)
    assert one.mesh_mm == pytest.approx(near)
    assert one.low == pytest.approx((55 - near, 7 - near, -near))
    assert one.high == pytest.approx((64 + near, 10 + near, 10 + near))
    (rough,) = load.coarser_resolve([one])
    assert rough.mesh_mm == pytest.approx(3.0 / load.REGION_ACROSS)
    # Turned a quarter about z and moved: its box where the part is.
    quarter = np.array([[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
    (turned,) = load.resolved(*_regions_read(3.0, turn=quarter, at=(100.0, 0.0, 0.0)))
    assert turned.low == pytest.approx((90 - near, 55 - near, -near))
    assert turned.high == pytest.approx((93 + near, 64 + near, 10 + near))

    def model(size: float, places: list[Any]) -> Any:
        return SimpleNamespace(size=size, held_mesh=lambda: None, fixed=[], standing={},
                               refine_at=[], resolve_at=places)

    sizes = load._Model._held_fine(model(5.0, [one]), "")
    assert "the region middle, 3 elements across" in sizes
    assert f"VIn = {near:.6g};" in sizes and "VOut = 5;" in sizes
    assert "Background Field = 1;" in sizes
    coarse = load._Model._held_fine(model(7.5, [rough]), "")
    assert "VIn = 1;" in coarse and "VOut = 7.5;" in coarse
    # Among the mesh's other sizes, the least of them all.
    joined = load._Model._held_fine(model(5.0, [one]), (
        "Field[1] = Constant;\nField[2] = Min;\nField[2].FieldsList = {1};\n"))
    assert "Field[2].FieldsList = {1, 3};" in joined
    # A region 30 mm across is resolved by a 5 mm mesh: nothing's added, and it's said so.
    (wide,) = load.resolved(*_regions_read(30.0))
    assert load._Model._held_fine(model(5.0, [wide]), "") == ""
    assert wide.plain(5.0) == {"part": "bar", "region": "middle", "width_mm": 30.0,
                               "mesh_mm": 5.0, "coarse_mesh_mm": 7.5, "meshed_finer": False}
    assert "middle, 30 mm across, at the mesh's own" in load.regions_said([wide], 5.0)
    said = load.regions_said([one], 5.0)
    assert "middle, 3 mm across, at 0.667 mm and 1 on the coarser mesh, about 7,746 elements " \
        "on the finer" in said and "band" not in said
    # A band of layers is meshed so across the whole part, and said so with its cost.
    (band,) = load.resolved(*_regions_read(3.0, kind="layers"))
    assert band.band and "elements on the finer, a band of layers, so across the whole part" \
        in load.regions_said([band], 5.0)


def test_a_region_meshed_to_its_width_past_the_memory_is_no_answer_naming_it() -> None:
    """mqucifer/print-shop#481: a region that can't be meshed `REGION_ACROSS` elements across
    within the container's memory is said plainly, and the read is NO ANSWER for it, never a
    figure, before anything is meshed: its elements, the region's at its size and the rest at
    the mesh's, against the room. Where it fits, or off the container, it's read."""
    from types import SimpleNamespace

    placed = [SimpleNamespace(Volume=24_000.0)]
    (thin,) = load.resolved(*_regions_read(0.5))
    near = 0.5 / (load.REGION_ACROSS * load.COARSER)
    elements = load.TETS_PER_CUBE * ((24_000 - thin.volume_mm3) / 125 + thin.volume_mm3 / near**3)
    need = 0.9 * elements * load.READ_ELEMENT
    with pytest.raises(NoAnswer) as said:
        load.regions_fit([thin], placed, 5.0, room=need - 1)
    text = str(said.value)
    assert text.startswith("no figure for bar's region middle, 0.5 mm across at its narrowest, "
                           "meshed at 0.111 mm and 0.167 mm on the coarser mesh"), text
    assert "under the mesh's 5 mm is one or two elements across" in text
    assert f"about {elements:,.0f} elements" in text and "mqucifer/print-shop#481" in text
    assert "Make it wider, across the section it's in" in text
    load.regions_fit([thin], placed, 5.0, room=need + 1)
    # A region the mesh resolves asks nothing more, whatever the room.
    (wide,) = load.resolved(*_regions_read(30.0))
    load.regions_fit([wide], placed, 5.0, room=0)


def _cores(*cells: tuple[str, float]) -> dict[str, Any]:
    """A read of one printed part, its cores by cell and its stretch, as `refined` reads it."""
    return {"parts": {"bar": {"printed": True, "cores": [
        {"cell": cell, "cell_mm": 4.07, "across_layers_pct": 0.1, "across_limit_pct": 0.481,
         "stretch_pct": stretch, "stretch_limit_pct": 1.507, "across_at": [60.0, 10.0, 6.0],
         "stretch_at": [60.0, 10.0, 6.0], "across_cell_mesh_mm": 2.0,
         "stretch_cell_mesh_mm": 2.0} for cell, stretch in cells]}}}


def test_a_region_with_no_element_on_one_mesh_is_no_answer_naming_it() -> None:
    """mqucifer/print-shop#481: a region under the mesh, not meshed to its width, may have no
    element on the coarser mesh, and its read stopped on "zip() argument 2 is shorter than
    argument 1". Its core, read on one mesh only, has no second check: NO ANSWER naming it and
    the mesh. Each comparison of the two meshes pairs a part's cores by their cell, never by
    their place in the list."""
    both = _cores(("the part", 1.0), ("middle", 1.4))
    one = _cores(("the part", 1.0))
    load.one_mesh_cores(both, both)
    with pytest.raises(NoAnswer) as said:
        load.one_mesh_cores(both, one)
    assert str(said.value).startswith(
        "the part bar's core in middle has no element on the coarser mesh: read on one mesh "
        "only, it has no second check, so no figure for it")
    with pytest.raises(NoAnswer, match="core in middle has no element on the mesh:"):
        load.one_mesh_cores(one, both)
    # Paired by cell: the coarser mesh's cores in another order are each its own cell's.
    turned = {"parts": {"bar": {**both["parts"]["bar"],
                                "cores": both["parts"]["bar"]["cores"][::-1]}}}
    assert [(a["cell"], b and b["cell"]) for a, b in load.paired_cores(
        both["parts"]["bar"]["cores"], turned["parts"]["bar"]["cores"])] == [
        ("the part", "the part"), ("middle", "middle")]
    assert load.paired_cores(both["parts"]["bar"]["cores"], [])[1][1] is None
    # Both over by more than `REFINE_DOUBT` in resolved elements: beyond doubt, by cell.
    over = _cores(("the part", 1.0), ("middle", 1.8))
    assert load._fails_beyond_doubt(over, {"parts": {"bar": {
        "cores": over["parts"]["bar"]["cores"][::-1]}}})


def test_a_core_s_worst_past_every_place_meshed_again_is_meshed_again_once() -> None:
    """mqucifer/print-shop#481, the operator's (b): past `REFINE_MOST` places, a core's worst
    can lie in one left out, read pointwise in coarse elements on both meshes. Where a refined
    read leaves it so, in elements coarser than its aim and in doubt by `refined`'s rule, its
    place is meshed again too, every place kept; where it's in a place meshed again, or in
    elements fine enough, or far under its limit, it's left. Where it lies past them again
    after that one more read, it's said, never read again."""
    read = _cores(("the part", 1.2))
    core = read["parts"]["bar"]["cores"][0]
    core["stretch_cell_mesh_mm"], core["stretch_at"] = 9.0, [8.0, 10.0, 6.0]
    near = max(load.REFINE_SIZE_CELLS * 4.07, load.HELD_FINEST)
    reach = max(load.REFINE_CELLS * 4.07, load.HELD_ZONE)
    kept: list[load.Refine] = [([60.0, 10.0, 6.0], near, reach, {
        "part": "bar", "cell": "the part", "reading": "stretch", "first_pct": 1.3,
        "limit_pct": 1.507, "first_cell_mesh_mm": 9.0})]
    (worst,) = load.worst_unrefined(read, read, kept, 7.5)
    assert worst[:3] == ([8.0, 10.0, 6.0], near, reach)
    assert worst[3]["worst"] and worst[3]["reading"] == "stretch" and worst[3]["cell"] == "the part"
    # In a place meshed again, in fine elements, or under a third of its limit: left.
    assert load.worst_unrefined(read, read, [*kept, worst], 7.5) == []
    core["stretch_cell_mesh_mm"] = load.REFINE_OVER * near
    assert load.worst_unrefined(read, read, kept, 7.5) == []
    core["stretch_cell_mesh_mm"], core["stretch_pct"] = 9.0, 0.4
    assert load.worst_unrefined(read, read, kept, 7.5) == []
    # Said in the reply with the places it was meshed again round, and where it moves again.
    said = load.refined_said([*kept, worst])
    assert "and once more, round 1 place(s) where a core's worst lay past those" in said
    assert "bar's core in the part stretch 1.200% of 1.507% in 9 mm elements" in said
    load.worst_moved(read, [worst])
    assert core["worst_moved"] == [{"reading": "stretch", "at": [8.0, 10.0, 6.0], "mesh_mm": 9.0}]
    # Its verdict NO ANSWER, never OK, naming the place (the operator's review).
    assert load.worst_unread(read) == [
        "the part bar's core in the part has its worst stretch at (8, 10, 6) in 9 mm elements, "
        "past every place meshed again"]
    assert load.worst_unread(_cores(("the part", 1.2))) == []


def _inverted_model(banded: bool, leading: tuple[list[str], int] | Exception) -> Any:
    """A model as far as `_Model._inverted_read` asks: its size, its parts, banded or not, and
    which of the elements turned inside out its `_leading` puts in a band's leading."""
    import types

    def found(numbers: list[int]) -> tuple[list[str], int]:
        if isinstance(leading, Exception):
            raise leading
        return leading

    parts = [
        types.SimpleNamespace(name="frame", band="band.step" if banded else None),
        types.SimpleNamespace(name="block", band=None),
    ]
    return types.SimpleNamespace(
        size=3.0, assembly=types.SimpleNamespace(parts=parts), _leading=found
    )


#: CalculiX's words for two elements turned inside out, the second twice.
INVERTED_SAID = (
    " *ERROR in e_c3d: nonpositive jacobian\n        determinant in element 7\n"
    " *ERROR in e_c3d: nonpositive jacobian\n        determinant in element 9\n"
    " *ERROR in e_c3d: nonpositive jacobian\n        determinant in element 9\n"
)
WHERE = ": 2 element(s), the first in frame"
ADVICE = ". One with a curved side on a small hole or a tight round can be: give a finer --mesh"


def test_elements_turned_inside_out_in_a_glass_band_s_leading_leave_the_whole_unread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """mqucifer/print-shop#382: where each element CalculiX finds turned inside out is in a
    glass band's leading, the whole is unread, not for memory, so the band's lower bound is read
    next, and its why says where they are. No advice to mesh finer goes with it."""
    from print_shop.bench import load

    monkeypatch.setitem(load._by_load, "now", True)
    model = _inverted_model(True, (["frame"], 0))
    found = load._Model._inverted_read(model, INVERTED_SAID, WHERE)
    assert isinstance(found, load._Unread) and not found.memory
    assert found.evidence == (
        "CalculiX solved nothing: an element of the mesh, at most 3 mm, is turned inside out, "
        "and each one it found is in a glass band's leading, frame's, the faces nearest it "
        "within the band: 2 element(s), the first in frame"
    )
    assert str(found).endswith(
        ". The whole is unread, and each part that names its glass band is read next with it "
        "left out, as a lower bound"
    )
    assert "--mesh" not in str(found)


@pytest.mark.parametrize(
    ("banded", "leading", "said"),
    [
        # Away from any band: no band is tried, and the advice stands.
        (True, ([], 2), "; 2 of the 2 in no glass band's leading, so no band is left out for them"),
        # One in the leading and one elsewhere: the one elsewhere isn't the band's.
        (True, (["frame"], 1),
         "; 1 of the 2 in no glass band's leading, so no band is left out for them"),
        # Where it can't be found, it's said, and nothing is left to the band.
        (True, ValueError("forced"),
         "; whether they're in a glass band's leading couldn't be found: load stopped finding "
         "whether the 2 element(s) CalculiX found turned inside out are in a glass band's "
         "leading: ValueError: forced"),
        # No part names a band: as it was.
        (False, (["frame"], 0), ""),
    ],
)  # fmt: skip
def test_an_element_turned_inside_out_outside_any_band_s_leading_is_no_answer(
    banded: bool, leading: tuple[list[str], int] | Exception, said: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """mqucifer/print-shop#382: an element turned inside out away from any glass band's leading
    (a bolt's bore, a tight round elsewhere) stays `NO ANSWER`, with its advice to give a finer
    `--mesh`, as before; and where the assembly names no band, its words are as they were."""
    from print_shop.bench import load

    monkeypatch.setitem(load._by_load, "now", True)
    found = load._Model._inverted_read(_inverted_model(banded, leading), INVERTED_SAID, WHERE)
    assert type(found) is NoAnswer
    assert str(found) == (
        f"CalculiX solved nothing: an element of the mesh, at most 3 mm, is turned inside out"
        f"{WHERE}{said}{ADVICE}"
    )


def test_the_band_s_own_read_never_leaves_an_element_turned_inside_out_to_the_band_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """mqucifer/print-shop#382: with each band left out already, a face where the band was cut
    away lies on its band, so an element turned inside out there is no answer: the band's read
    can't be left to itself."""
    from print_shop.bench import load

    monkeypatch.setitem(load._by_load, "now", True)
    monkeypatch.setitem(load._bands, "frame", object())
    found = load._Model._inverted_read(_inverted_model(True, (["frame"], 0)), INVERTED_SAID, WHERE)
    assert type(found) is NoAnswer and str(found).endswith(WHERE + ADVICE)


def test_an_element_turned_inside_out_outside_load_s_own_read_is_never_left_to_a_band(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The operator's review of mqucifer/print-shop#382: `optimise` solves through `load`'s
    model and places its part with `load._placed`, which empties `_bands`, but never reads a
    band's bound. So outside `load`'s own read an element turned inside out in a band's leading
    is no answer, with the advice to give a finer --mesh, as it was, never the whole unread for
    a band's read that doesn't follow. `load.run` says it's reading while it reads, and after."""
    from print_shop.bench import load

    looked: list[str] = []
    model = _inverted_model(True, (["frame"], 0))

    def leading(numbers: list[int]) -> tuple[list[str], int]:
        looked.append("looked")
        return ["frame"], 0

    model._leading = leading
    found = load._Model._inverted_read(model, INVERTED_SAID, WHERE)
    assert type(found) is NoAnswer and str(found).endswith(WHERE + ADVICE)
    assert looked == [], "nothing is looked for that nothing follows"
    during: list[bool] = []

    def reading(args: Any, report: Any) -> None:
        during.append(load._by_load["now"])

    from print_shop.bench import cae, progress

    monkeypatch.setattr(load, "_read", reading)
    monkeypatch.setattr(progress, "watch", lambda: None)
    monkeypatch.setattr(progress, "stop", lambda: None)
    monkeypatch.setattr(cae, "clear_stale", lambda: None)
    monkeypatch.setattr(cae, "clear_own", lambda: None)
    import types

    nothing: Any = None
    report: Any = types.SimpleNamespace(numbers={})
    load.run(nothing, report)
    assert during == [True] and load._by_load["now"] is False


def test_a_refined_read_too_big_for_the_direct_solver_in_the_time_left_is_solved_iteratively(
) -> None:
    """mqucifer/print-shop#363, the operator's ruling: a refined printed read whose direct
    solve is projected past half the time left, from the first read's solve's seconds scaled by
    its elements' count to the 1.5, the direct solver's usual growth, is solved by the
    iterative solver and corrected, held to the same balance; one that fits, by the direct."""
    assert load.projected_direct_s(100.0, 7_000, 71_736) == pytest.approx(
        100.0 * (71_736 / 7_000) ** 1.5)
    assert load.too_slow(100.0, 7_000, 71_736, left=3600 - 2180)
    assert not load.too_slow(100.0, 7_000, 8_000, left=3000)
    assert not load.too_slow(None, 7_000, 71_736, left=3000)


def test_a_core_the_floor_stops_short_of_half_its_cell_is_unresolved() -> None:
    """mqucifer/print-shop#363, the operator's ruling: where `HELD_FINEST` stops a core's aim,
    half its cell, short, it's unresolved whatever its elements, and the record says so with
    its cell, aim and floor: a 60% grid's 1.36 mm cell, aim 0.68 mm under the 1 mm floor; a 20%
    grid's 4.07 mm cell, aim 2.04 mm, isn't."""
    stopped = load.floor_stopped(1.357)
    assert stopped is not None and stopped["floor_mm"] == load.HELD_FINEST
    assert stopped["cell_mm"] == pytest.approx(1.357) and stopped["aim_mm"] == pytest.approx(
        0.6785, abs=1e-3)
    assert load.floor_stopped(4.071) is None
    assert load.floor_stopped(0.0) is None


class _Point:
    def __init__(self, x: float, y: float, z: float) -> None:
        self.X, self.Y, self.Z = x, y, z
        self.x, self.y, self.z = x, y, z


class _Edge:
    def __init__(self, a: tuple[float, float, float], b: tuple[float, float, float]) -> None:
        self.a, self.b = np.array(a), np.array(b)
        self.Vertexes = [_Point(*a), _Point(*b)]

    def discretize(self, Number: int = 2, Distance: float | None = None) -> list[_Point]:  # noqa: N803
        return [_Point(*(self.a + (self.b - self.a) * t)) for t in np.linspace(0, 1, Number)]


class _Face:
    def __init__(self, outline: list[tuple[float, float, float]]) -> None:
        self.Edges = [_Edge(a, b) for a, b in zip(outline, [*outline[1:], outline[0]],
                                                  strict=True)]
        self.Vertexes = [_Point(*p) for p in outline]


def test_a_held_face_s_corners_are_where_two_of_its_edges_meet_at_an_angle() -> None:
    """mqucifer/print-shop#363's cold review: a held face's zone reaches a cell from its corners,
    where it meets two other faces, not from every vertex: a square face's bottom side split at
    its middle by a vertex, as a mesher or a seam splits a side, has its four corners, not five."""
    square = _Face([(0.0, 0.0, 0.0), (5.0, 0.0, 0.0), (10.0, 0.0, 0.0), (10.0, 10.0, 0.0),
                    (0.0, 10.0, 0.0)])
    corners = sorted(tuple(np.round(p, 6).tolist()) for p in load._corners_of(square))
    assert corners == [(0.0, 0.0, 0.0), (0.0, 10.0, 0.0), (10.0, 0.0, 0.0), (10.0, 10.0, 0.0)]


class _Circle(_Edge):
    """A circle's one edge, round from its seam vertex back to it, as OCCT makes it."""

    def __init__(self, radius: float) -> None:  # noqa: D107
        super().__init__((radius, 0.0, 0.0), (radius, 0.0, 0.0))
        self.radius = radius
        self.Vertexes = [_Point(radius, 0.0, 0.0), _Point(radius, 0.0, 0.0)]

    def discretize(self, Number: int = 2, Distance: float | None = None) -> list[_Point]:  # noqa: N803
        return [_Point(self.radius * math.cos(t), self.radius * math.sin(t), 0.0)
                for t in np.linspace(0, 2 * math.pi, Number)]


def test_a_held_face_s_mere_edge_vertices_are_never_its_corners() -> None:
    """The operator's check on mqucifer/print-shop#363's corner rule: the held zone's spheres go
    only where the held face meets two other faces, never at a vertex an edge runs on through.
    A planar face's edge borders one other face, and a plane meets it in one line, so two of
    its edges at an angle are two other faces: a three-face corner, as an L's six, its inner one
    too. A circle's seam, a polygon's sides split, and a 32-sided circle's facets' vertices, each
    turning 11.25 degrees, are not; nor a kink as shallow as 160 degrees, which the held edge's
    rule takes (a core's worst within a cell of it is unresolved)."""
    circle = _Face([(0.0, 0.0, 0.0)])
    circle.Edges, circle.Vertexes = [_Circle(5.0)], [_Point(5.0, 0.0, 0.0)]
    assert load._corners_of(circle) == []
    facets = _Face([(5 * math.cos(t), 5 * math.sin(t), 0.0)
                    for t in np.linspace(0, 2 * math.pi, 32, endpoint=False)])
    assert load._corners_of(facets) == []
    shallow = _Face([(0.0, 0.0, 0.0), (10.0, 0.0, 0.0),
                     (10.0 + 10 * math.cos(math.radians(20)), 10 * math.sin(math.radians(20)), 0.0),
                     (0.0, 10.0, 0.0)])
    found = {tuple(np.round(p, 6).tolist()) for p in load._corners_of(shallow)}
    assert (10.0, 0.0, 0.0) not in found and len(found) == 3
    ell = _Face([(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (10.0, 4.0, 0.0), (4.0, 4.0, 0.0),
                 (4.0, 10.0, 0.0), (0.0, 10.0, 0.0)])
    assert len(load._corners_of(ell)) == 6


def test_a_core_s_worst_within_its_own_cell_of_a_held_edge_is_said_however_fine_another_s() -> None:
    """The delta review of mqucifer/print-shop#363, on the operator's ruling (B): a core's worst
    within its own cell of a held face's edge is unresolved, said with that cell. A 20% core's
    4.07 mm cell, its worst 2.2 mm from its clamp's edge, is said, though a fine region's 1.36 mm
    cell, the finest, wouldn't reach it; its worst 4.5 mm off isn't."""
    read = {"across_at": [30.0, 10.0, 5.0], "stretch_at": [2.2, 10.0, 0.0]}
    off: dict[tuple[float, ...], float] = {(30.0, 10.0, 5.0): 4.5, (2.2, 10.0, 0.0): 2.2}

    def off_of(place: np.ndarray) -> float | None:
        return off[tuple(float(v) for v in place)]

    said = load.held_edged(read, 4.071, off_of)
    assert said == [{"reading": "stretch", "off_mm": 2.2, "cell_mm": 4.071}]
    assert load.held_edged(read, 1.357, off_of) == []
    assert load.held_edged(read, 4.071, lambda place: None) == []


def test_places_past_the_most_a_read_refines_leave_their_core_unresolved_and_said() -> None:
    """The delta review of mqucifer/print-shop#363: past `REFINE_MOST`, a core's places a coarse
    read could take to its limit aren't meshed again, so its core is marked unresolved with how
    many (`unrefined`), said, and never taken beyond doubt; the places refined are the highest,
    and those left the rest."""
    reach = max(load.REFINE_CELLS * 1.2, load.HELD_ZONE)
    many = load.REFINE_MOST + 5
    # Each in a box of its own, all at least its limit over the coarse factor.
    places = [{"at": [k * 2 * reach, 0.0, 0.0], "reading": "stretch",
               "pct": 1.0 + k / 100, "mesh_mm": 20.0} for k in range(many)]
    read = _read_with({"stretch_pct": 1.4, "near_limit": places})
    kept = load.refined(read, read, 20.0)
    left = load.refined(read, read, 20.0, rest=True)
    assert len(kept) == load.REFINE_MOST and len(left) == 5
    assert min(p[3]["first_pct"] for p in kept) > max(p[3]["first_pct"] for p in left)
    assert all(p[3]["of"] == many for p in [*kept, *left])
    after = _read_with({"stretch_pct": 1.4})
    load.unrefined_said(after, left)
    assert after["parts"]["leg"]["cores"][0]["unrefined"] == {"places": 5,
                                                             "most": load.REFINE_MOST}
    few = _read_with({"stretch_pct": 1.4})
    load.unrefined_said(few, load.refined(_read_with({"stretch_pct": 1.4}), few, 20.0, rest=True))
    assert "unrefined" not in few["parts"]["leg"]["cores"][0]


def test_a_core_s_places_past_the_most_listed_are_counted_unrefined_through_its_read() -> None:
    """The check of mqucifer/print-shop#363's delta review: `_near_limit` lists `REFINE_MOST` of a
    core's coarse places, so `refined` never saw the 25th and later. Thirty places, each in a
    box and an element of its own, coarse, each at its limit over `REFINE_COARSE_FACTOR` or
    more: 24 listed and refined, the other 6 kept apart (`near_limit_beyond`), counted, and the
    core marked unrefined with 6, the reply's "of" 30."""
    from types import SimpleNamespace

    cell = 1.2
    reach = max(load.REFINE_CELLS * cell, load.HELD_ZONE)
    count = load.REFINE_MOST + 6
    at = np.array([[k * 2 * reach + 0.1, 0.1, 0.1] for k in range(count)])
    strain = np.zeros((count, 3, 3))
    strain[:, 0, 0] = 0.01 * (1 + np.arange(count) / 100)
    # Each place's own element, a corner tetrahedron 10 mm on its sides, far coarser than its aim.
    corner = np.array([[0, 0, 0], [10, 0, 0], [0, 10, 0], [0, 0, 10]], dtype=float)
    points = np.concatenate([place + corner for place in at])
    wired = np.arange(4 * count).reshape(count, 4)
    model = SimpleNamespace(points=points, _wired=lambda: wired, _highest=load._Model._highest)
    averaged = SimpleNamespace(rows=np.arange(count), at=at, strain=strain)
    core: dict[str, Any] = {"cell_mm": cell, "cell": "the part", "across_layers_pct": 0.1,
                            "across_limit_pct": 0.481, "stretch_pct": 1.4,
                            "stretch_limit_pct": 1.51}
    core["near_limit"] = load._Model._near_limit(
        model, averaged, np.arange(count), np.array([0.0, 0.0, 1.0]), core, cell)  # type: ignore[arg-type]
    assert len(core["near_limit"]) == load.REFINE_MOST
    assert len(core["near_limit_beyond"]) == 6
    read = {"parts": {"leg": {"cores": [core]}}}
    kept = load.refined(read, read, 20.0)
    left = load.refined(read, read, 20.0, rest=True)
    assert len(kept) == load.REFINE_MOST and len(left) == 6
    assert all(place[3]["of"] == count for place in kept)
    load.unrefined_said(read, left)
    assert core["unrefined"] == {"places": 6, "most": load.REFINE_MOST}


#: The held faces' reaction as CalculiX prints it in a replay's `.dat`: each node's, then the
#: total, each force to seven figures.
REPLAY_REACTION = """
 forces (fx,fy,fz) for set HELDALL and time  0.1000000E+01

         1  {0:13.6E} {1:13.6E} {2:13.6E}
         4  {3:13.6E} {4:13.6E} {5:13.6E}

 total force (fx,fy,fz) for set HELDALL and time  0.1000000E+01

        0.000000E+00  0.000000E+00  0.000000E+00
"""


def test_k_is_held_to_calculix_s_reaction_at_the_held_faces(tmp_path: Path) -> None:
    """mqucifer/print-shop#409's review: K is held to CalculiX's own stiffness by the held faces'
    reaction CalculiX prints for a correction's movement. K's rows there times the movement, to
    the thirteen figures CalculiX is given, agree with CalculiX's seven; a K wrong by a part in
    a hundred doesn't, and the reply's why says how far; a node CalculiX printed no reaction at
    leaves the correction to CalculiX too."""
    from types import SimpleNamespace

    rng = np.random.default_rng(5)
    rows_k = rng.normal(size=(6, 4)) * 1e3
    moved = rng.normal(size=4) * 1e-3
    job = tmp_path / "Mesh_1.inp"
    printed = rows_k @ np.array([float(f"{v:.12e}") for v in moved])
    job.with_suffix(".dat").write_text(REPLAY_REACTION.format(*printed))
    rows, columns = np.nonzero(np.ones_like(rows_k, dtype=bool))

    def model(wrong: float) -> Any:
        reaction = factor.Reaction(rows, columns, (rows_k * wrong).ravel(), 6)
        return SimpleNamespace(factored_reaction=([1, 4], reaction),
                               own_factor={"reaction_apart": []})  # fmt: skip

    right = model(1.0)
    load._Model._reaction_agrees(right, job, moved)
    assert right.own_factor["reaction_apart"][0] < 1e-6
    wrong = model(1.01)
    with pytest.raises(factor.Unused, match=r"is 1\.0\de-02 of the largest from load's "
                       r"stiffness's, more than the \S+ it's held to, so that stiffness isn't "
                       "CalculiX's"):  # fmt: skip
        load._Model._reaction_agrees(wrong, job, moved)
    assert wrong.own_factor["reaction_apart"] == [pytest.approx(0.01, rel=1e-3)]
    unprinted = SimpleNamespace(factored_reaction=([1, 5], right.factored_reaction[1]),
                                own_factor=None)  # fmt: skip
    with pytest.raises(factor.Unused, match="didn't print the held faces' reaction"):
        load._Model._reaction_agrees(unprinted, job, moved)  # type: ignore[arg-type]


def test_a_nearly_singular_stiffness_is_said_after_how_the_corrections_were_solved() -> None:
    from types import SimpleNamespace

    said = load._Model._nearly_singular(SimpleNamespace(  # type: ignore[arg-type]
        own_factor={"nearly_singular": True, "rcond": 3.1e-14}))
    assert said == (
        "; load's stiffness is nearly singular, as a part all but free to move makes it: "
        f"CHOLMOD's estimate of its reciprocal condition is 3.1e-14, under the {factor.RCOND:g} "
        "that's said, and each correction is held to the balance all the same"
    )
    for made in ({"nearly_singular": False, "rcond": 2e-9}, None):
        assert load._Model._nearly_singular(SimpleNamespace(own_factor=made)) == ""  # type: ignore[arg-type]


def test_why_load_s_own_factor_isn_t_used_passes_through_its_step() -> None:
    """mqucifer/print-shop#409's review: `factor.Unused`, raised in `_own_factor`'s steps (K not
    CalculiX's size, its factor refused or not fitting), leaves the corrections to CalculiX, so
    a step passes it on as it is; anything else there still stops the read, said with the
    step."""
    with pytest.raises(factor.Unused, match="^no factor$"), load.step("load's own factor"):
        raise factor.Unused("no factor")
    with pytest.raises(NoAnswer, match="^load stopped load's own factor: ValueError: x"), \
            load.step("load's own factor"):  # fmt: skip
        raise ValueError("x")


def test_where_two_materials_meet_each_part_is_read_by_its_own_elements() -> None:
    """mqucifer/print-shop#524: CalculiX's strain at a node is the mean of every element there,
    and where a PETG core meets a TPU skin the strain across the faces jumps, so that mean is
    neither's. Two ten-node elements share a face, one of each material, each strained its own
    way and moving as one along the face: at the face's six nodes each part reads its own
    element's strain, and away from it CalculiX's, as before. Both of one material, it's
    CalculiX's everywhere."""
    corners = np.array([[0.0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1], [1, 1, 1]])
    points = list(corners)
    rows: dict[tuple[int, int], int] = {}

    def wired(four: list[int]) -> list[int]:
        found = list(four)
        for i, j in MIDS:
            key = tuple(sorted((four[i], four[j])))
            if key not in rows:
                rows[key] = len(points)  # type: ignore[index]
                points.append((corners[four[i]] + corners[four[j]]) / 2)
            found.append(rows[key])  # type: ignore[index]
        return found

    wiring = np.array([wired([0, 1, 2, 3]), wired([4, 1, 2, 3])])
    places = np.array(points)
    # Each element's own way of straining, the same on the face x + y + z = 1 they share.
    grown = np.array([[0.010, 0.002, 0], [0, -0.004, 0.001], [0.003, 0, 0.006]])
    across = np.array([0.02, -0.01, 0.005])
    normal = np.ones(3)
    first = places @ grown.T
    second = first + np.outer(places @ normal - 1, across)
    on_face = np.isclose(places @ normal, 1)
    moved = np.where((places @ normal <= 1 + 1e-9)[:, None], first, second)
    own = [(grown + grown.T) / 2, (grown + np.outer(across, normal)
                                   + (grown + np.outer(across, normal)).T) / 2]
    calculix = np.array([(own[0] + own[1]) / 2 if face else own[0] if p @ normal < 1 else own[1]
                         for p, face in zip(places, on_face, strict=True)])  # fmt: skip

    def model(skin: str) -> Any:
        parts = tuple(
            assembly.PartAt(name, f"{name}.step", (0, 0, 0), (), assembly.MATERIALS[kind], "z")
            for name, kind in (("core", "petg"), ("skin", skin)))  # fmt: skip
        read = load._Model.__new__(load._Model)
        read.assembly = assembly.Assembly("a.json", parts, (), ())
        read.points, read.moved, read.printed = places, moved, None
        read.strain, read._wiring = calculix, wiring
        read.balance_owned = np.array([[True, False], [False, True]])
        return read

    two = model("tpu")
    for k in range(2):
        mine = np.unique(wiring[k])
        read = two._strain_of(two.assembly.parts[k], mine)
        shared = on_face[mine]
        assert shared.sum() == 6, "the face's three corners and three mid-side nodes"
        assert read[shared] == pytest.approx(np.broadcast_to(own[k], read[shared].shape))
        assert read[~shared] == pytest.approx(calculix[mine][~shared]), "as before"
    one = model("petg")
    mine = np.unique(wiring[1])
    assert one._strain_of(one.assembly.parts[1], mine) == pytest.approx(calculix[mine])


def test_a_load_with_no_part_of_a_judged_material_is_refused(tmp_path: Path) -> None:
    """Every part TPU, nothing is judged, and the verdict would be no one's: refused before
    anything is solved (mqucifer/print-shop#524)."""
    parts = [{"name": "a", "file": "a.step", "layers": "z", "material": "tpu"},
             {"name": "b", "file": "b.step", "at": [60, 0, 0], "layers": "z",
              "material": "tpu"}]  # fmt: skip
    read = assembly.read(written(tmp_path, parts=parts,
                                 joints=[{"between": ["a", "b"], "kind": "touching"}]))
    with pytest.raises(NoAnswer, match="no part here is judged: a is tpu, b is tpu, and a TPU "
                       "part's strain is information only, so a load needs a part of a judged "
                       "material"):
        load.judged_parts(read, None)


def test_a_need_on_a_tpu_part_s_figure_is_refused_as_settled_and_as_judged(
    tmp_path: Path,
) -> None:
    """TPU is never judged (the Sponsor, 2026-12-06), so a need can't hold a TPU part's figure
    either (mqucifer/print-shop#524): settled, by the assembly file its `load` names; judged, by
    `load`'s own `numbers.judged`, which it always writes. A need on the PETG part's figure is
    taken and judged as ever."""
    parts = [{"name": "core", "file": "a.step", "layers": "z"},
             {"name": "skin", "file": "b.step", "at": [0, 0, 10], "layers": "z",
              "material": "tpu"}]  # fmt: skip
    path = written(tmp_path, parts=parts, joints=[{"between": ["core", "skin"], "bonded": True}])
    command = "load assembly.json --weight 1 --at 115,10,10"

    def need(number: str) -> needs.Need:
        return needs.Need(number, "it holds 1 kg", "request", "bench", "holds 1 kg", command,
                          ["OK"], number, at_most=5.0)  # fmt: skip

    skin, core = need("parts.skin.stretch_pct"), need("parts.core.stretch_pct")

    def judged_of(file: str) -> dict[str, bool] | None:
        read = assembly.read(str(Path(path).parent / file))
        return {p.name: p.material.judged for p in read.parts}

    wrong = needs.unjudged_wrong([skin, core], judged_of)
    assert wrong == [
        "the need 'parts.skin.stretch_pct': `parts.skin.stretch_pct` is the part skin's, which "
        "`load` never judges: a TPU part's strain is information only (the Sponsor, "
        "2026-12-06), so no need holds it. Hold the PETG part's figures, or its verdict"
    ]
    assert needs.unjudged_wrong([skin], lambda file: None) == [], "unread yet: judged later"
    record = {"numbers": {"judged": ["core"], "parts": {"skin": {"stretch_pct": 0.7},
                                                       "core": {"stretch_pct": 0.6}}}}
    read = needs.judge(skin, 0, "verdict: OK: it holds", record)
    assert not read.passed and "which `load` never judges" in read.why
    assert needs.judge(core, 0, "verdict: OK: it holds", record).passed
    # An answer from before `numbers.judged` is judged as it was.
    del record["numbers"]["judged"]
    assert needs.judge(skin, 0, "verdict: OK: it holds", record).passed
    # A printed pair's TPU stretch at its faces is TPU's figure too, settled or judged.
    faces = need("joints.core+skin.soft_at_faces.skin.stretch_pct")
    record["numbers"]["joints"] = {"core+skin": {"soft_at_faces": {"skin": {"stretch_pct": 0.5}}}}
    assert "a TPU part's stretch where it's printed onto another" in needs.unjudged_wrong(
        [faces], judged_of)[0]
    assert needs.unjudged_wrong([faces], lambda file: None), "whatever the file says"
    read = needs.judge(faces, 0, "verdict: OK: it holds", record)
    assert not read.passed and "which `load` never judges" in read.why
