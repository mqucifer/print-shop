"""Files printed as one object, several materials in one job, are read together for their
downward faces, where `done` declares them so (mqucifer/print-shop#531).

A part of two materials is sent as two files, placed where they sit, and the slicer takes them
as one object. Read alone, a face of one resting on the other looks down at nothing. No Docker:
each part is made here, a made-up core with a cap over each end, standing on one end, and the
bench's laying helper answers with these meshes.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import manifold3d as m3
import numpy as np
import pytest
import trimesh

from print_shop.refine import approved
from print_shop.rounds import downward, standing
from print_shop.rounds import run as run_module
from print_shop.rounds.box import Ran
from print_shop.rounds.run import Refused, Run
from print_shop.setup import features
from tests import test_print_side
from tests.rounds_fakes import Scripted, laid, tool
from tests.test_holding import replies

SAID = 'the request says "It prints standing on one end, with no supports."'
FILES = ["core.step", "low.step", "top.step"]
DECLARED = {"core.step": "PETG", "low.step": "TPU", "top.step": "TPU"}


def _mesh(built: Any) -> trimesh.Trimesh:
    made = built.to_mesh()
    return trimesh.Trimesh(
        np.asarray(made.vert_properties)[:, :3], np.asarray(made.tri_verts), process=True
    )


def _cylinder(r: float, z0: float, z1: float, r1: float | None = None) -> Any:
    top = r if r1 is None else r1
    return m3.Manifold.cylinder(z1 - z0, r, top, 96).translate((0, 0, z0))


def core(gap: float = 0.0) -> trimesh.Trimesh:
    """A core 20 mm across, its top at z 42, its end face on the low cap's floor at z 2, or
    `gap` over it."""
    return _mesh(_cylinder(10, 2 + gap, 42))


#: A cup 24 mm across on the plate, its floor 2 mm, round the core's lower end up to z 8.
LOW = _mesh(_cylinder(12, 0, 8) - _cylinder(10, 2, 9))
#: A cup over the core's upper end, from z 42 to 44, its skirt down to z 35.5 chamfered steeper
#: than 45 degrees so it rises from the core's side. Read alone it lies on its skirt, and its
#: ceiling over the core's top is over air: π 10², less the rim its skirt carries.
TOP = _mesh(_cylinder(12, 38, 44) + _cylinder(10, 35.5, 38, 12) - _cylinder(10, 35, 42))


def test_read_alone_the_top_caps_ceiling_is_over_air_and_the_core_sits_on_the_plate() -> None:
    """The control, as the bed reading reads every file today."""
    assert features.overhang_to_support(TOP)[0] == pytest.approx(289.9, abs=0.1)
    assert features.overhang_to_support(core())[0] == 0.0
    assert features.overhang_to_support(core(1.0))[0] == 0.0, "alone, it's seated on its end"


def test_read_together_a_face_resting_on_another_file_is_carried() -> None:
    together = downward._joined([core(), LOW])
    assert features.overhang_to_support(TOP, together=together) == (0.0, 0.0)
    assert features.overhang_places(TOP, together=together) == ()
    under = downward._joined([LOW, TOP])
    assert features.overhang_to_support(core(), together=under) == (0.0, 0.0)


@pytest.mark.parametrize("gap", [1.0, 0.3])
def test_a_gap_under_the_cores_end_face_is_over_air_read_together(gap: float) -> None:
    """The plate is under the lowest file: the core's end face is `gap` over the low cap's floor,
    and only the rim beside the cup's wall, within a layer of it, is carried. 0.3 mm is past a
    layer, though within the two the slope is read over."""
    under = downward._joined([LOW, TOP])
    area, _ = features.overhang_to_support(core(gap), together=under)
    assert area == pytest.approx(np.pi * 9.8**2, rel=0.01)
    (place,) = features.overhang_places(core(gap), together=under)
    assert place.low[2] == place.high[2] == pytest.approx(2 + gap), "in the file's coordinates"


def test_a_face_over_air_beside_another_file_reads_as_alone() -> None:
    """A ledge on the low cup's outside, at z 5, where the core stands inside the cup: the core
    has a cross-section at that height, 2 mm in from the ledge's root, and carries none of it.
    A file carries only what's right over it, within a layer."""
    ledge = m3.Manifold.cube((6, 6, 1)).translate((10, -3, 5))
    ledged = _mesh(_cylinder(12, 0, 8) - _cylinder(10, 2, 9) + ledge)
    beside = core()
    assert beside.bounds[0][2] < 5 < beside.bounds[1][2], "the core is there at the ledge's height"
    alone, _ = features.overhang_to_support(ledged)
    with_core, _ = features.overhang_to_support(ledged, together=beside)
    assert with_core == pytest.approx(alone, abs=1e-9)
    assert with_core > 10
    assert features.overhang_places(ledged, together=beside) == features.overhang_places(ledged)


def test_files_touch_within_a_layer() -> None:
    assert features.touching(core(), LOW) and features.touching(core(1.0), LOW), "its side"
    assert features.touching(core(), TOP)
    assert not features.touching(LOW, TOP)
    apart = LOW.copy().apply_translation((30, 0, 0))
    assert not features.touching(core(), apart)
    assert features.touching(core(), LOW.copy().apply_translation((22.15, 0, 0)))
    assert not features.touching(core(), LOW.copy().apply_translation((22.3, 0, 0)))


# At the bed reading


class Box:
    """A box whose bench lays each file on the bed as the mesh given by its name."""

    def __init__(self, meshes: dict[str, trimesh.Trimesh]) -> None:
        self.meshes = meshes

    def helper(
        self, module: str, args: list[str], timeout: int = 120, where: Path | None = None
    ) -> Ran:
        return laid(args, where, self.meshes)


def _read(
    tmp_path: Path,
    meshes: dict[str, trimesh.Trimesh],
    together: list[dict[str, str]] | None,
    laid_on: dict[str, str] | None = None,
    glass: list[Any] | None = None,
) -> dict[str, Any]:
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    for name in meshes:
        (work / name).write_text("x")
    kept = tmp_path / f"kept{len(list(tmp_path.iterdir()))}"
    box: Any = Box(meshes)
    files = list(meshes)
    found = downward.read(
        box, files, laid_on or {}, work, kept, dict.fromkeys(files, SAID), glass,
        together=together,
    )  # fmt: skip
    return {one.file: one for one in found}


def test_a_declared_core_and_caps_pass_and_each_file_is_said(tmp_path: Path) -> None:
    meshes = {"core.step": core(), "low.step": LOW, "top.step": TOP}
    read = _read(tmp_path, meshes, [DECLARED])
    assert list(read) == FILES
    assert all(one.passed and one.verdict == "NONE" for one in read.values()), read
    top = read["top.step"]
    assert top.command == "downward faces of top.step, on its -z side"
    assert top.numbers["printed_with"] == ["core.step", "low.step"]
    assert top.numbers["alone_mm2"] == pytest.approx(289.9, abs=0.1)
    assert (
        "printed as one object with `core.step`, `low.step` where they sit, as `done`'s "
        "`together` declares" in top.why
    )
    assert "Alone it reads 289.9 mm² to support" in top.why


def test_the_same_files_undeclared_read_as_today(tmp_path: Path) -> None:
    meshes = {"core.step": core(), "low.step": LOW, "top.step": TOP}
    nothing: list[list[dict[str, str]] | None] = [None, []]
    for together in nothing:
        read = _read(tmp_path, meshes, together)
        top = read["top.step"]
        assert not top.passed and top.verdict == "NEEDS SUPPORT"
        assert top.numbers["to_support_mm2"] == pytest.approx(289.9, abs=0.1)
        assert "printed_with" not in top.numbers and "read_alone" not in top.numbers
        assert top == downward.reading("top.step", "-z", TOP, SAID)


def test_a_gap_under_the_cores_end_face_fails_declared(tmp_path: Path) -> None:
    read = _read(tmp_path, {"core.step": core(1.0), "low.step": LOW, "top.step": TOP}, [DECLARED])
    bad = read["core.step"]
    assert not bad.passed and bad.verdict == "NEEDS SUPPORT"
    assert bad.numbers["to_support_mm2"] == pytest.approx(np.pi * 9.8**2, rel=0.01)
    assert bad.numbers["alone_mm2"] == 0.0
    assert [p["box"][0][2] for p in bad.numbers["places"]] == [3.0]
    assert read["top.step"].passed and read["low.step"].passed


def test_a_declared_file_that_touches_none_of_the_others_is_read_alone(tmp_path: Path) -> None:
    away = TOP.copy().apply_translation((40, 0, 0))
    read = _read(tmp_path, {"core.step": core(), "low.step": LOW, "top.step": away}, [DECLARED])
    top = read["top.step"]
    assert not top.passed and top.numbers["to_support_mm2"] == pytest.approx(289.9, abs=0.1)
    assert "it touches none of them, within a layer, where they sit" in top.numbers["read_alone"]
    assert read["core.step"].numbers["printed_with"] == ["low.step"]


def test_a_declared_file_on_another_side_is_read_alone(tmp_path: Path) -> None:
    meshes = {"core.step": core(), "low.step": LOW, "top.step": TOP}
    read = _read(tmp_path, meshes, [DECLARED], {"top.step": "+z"})
    top = read["top.step"]
    assert "none of them lies on its +z side and touches it" in top.numbers["read_alone"]
    assert read["core.step"].numbers["printed_with"] == ["low.step"]


def test_a_file_of_glass_is_never_read_together(tmp_path: Path) -> None:
    meshes = {"core.step": core(), "low.step": LOW, "top.step": TOP}
    glass = [standing.Glass("top.step", ("low.step",), 1.3, 0.25, 1.0)]
    read = _read(tmp_path, meshes, [DECLARED], {"top.step": "+x"}, glass)
    assert "a file of `glass`" in read["top.step"].numbers["read_alone"]
    assert "a file of `glass`" in read["low.step"].numbers["read_alone"]


def test_an_undeclared_file_touching_a_declared_object_is_read_alone(tmp_path: Path) -> None:
    """A shim filling the gap under the core's end face, touching both, but not declared: it
    carries nothing, and is read alone."""
    shim = _mesh(_cylinder(9.9, 2, 3))
    meshes = {"core.step": core(1.0), "low.step": LOW, "top.step": TOP, "shim.step": shim}
    read = _read(tmp_path, meshes, [DECLARED])
    assert features.touching(shim, core(1.0)) and features.touching(shim, LOW)
    bad = read["core.step"]
    assert not bad.passed and "shim.step" not in bad.numbers["printed_with"]
    assert bad.numbers["to_support_mm2"] == pytest.approx(np.pi * 9.8**2, rel=0.01)
    assert read["shim.step"] == downward.reading("shim.step", "-z", shim, SAID)


HOLLOW = m3.Manifold.cube((26, 26, 20)).translate((2, 2, 2))
BOX = _mesh(m3.Manifold.cube((30, 30, 20)) - HOLLOW)
LID = _mesh(
    m3.Manifold.cube((30, 30, 4)).translate((0, 0, 20))
    - m3.Manifold.cube((20, 20, 2)).translate((5, 5, 20))
)


def test_a_lid_resting_on_its_box_undeclared_is_unchanged(tmp_path: Path) -> None:
    """Two parts that print apart: the lid's ceiling over its box is still over air."""
    box, lid = BOX, LID
    assert features.touching(box, lid)
    read = _read(tmp_path, {"box.step": box, "lid.step": lid}, None)
    assert read["lid.step"] == downward.reading("lid.step", "-z", lid, SAID)
    assert not read["lid.step"].passed


def test_a_one_file_part_reads_as_before(tmp_path: Path) -> None:
    from tests.test_downward import LEDGE

    for together in (None, [], [{"tray.step": "PETG", "other.step": "TPU"}]):
        (read,) = _read(tmp_path, {"tray.step": LEDGE}, together).values()
        assert read == downward.reading("tray.step", "-z", LEDGE, SAID)
        assert read.numbers["to_support_mm2"] == pytest.approx(342.0, abs=1.0)


# `done`'s declaration


@pytest.mark.parametrize(
    ("given", "said"),
    [
        ("core.step", "isn't files with their materials"),
        ({"core.step": "PETG"}, "names one file: one object is two files or more"),
        ({"core.step": "PETG", "low.step": "petg"}, "is all PETG: parts of one material"),
        ({"core.step": "PETG", "lid.step": "TPU"}, "names `lid.step`, which isn't in its"),
        ({"core.step": "PETG", "low.step": ""}, "isn't files with their materials"),
    ],
)
def test_a_together_that_cant_be_true_is_refused(given: Any, said: str) -> None:
    found = run_module._together(given, "two", FILES, REQUEST)
    assert isinstance(found, str) and said in found, found


def test_a_together_is_read_with_each_material_by_its_one_name() -> None:
    found = run_module._together({"core.step": "pet", "low.step": "tpu"}, "two", FILES, REQUEST)
    assert found == {"core.step": "PETG", "low.step": "TPU"}


@pytest.mark.parametrize(
    ("materials", "said"),
    [
        (("PETG", "PETG"), "is all PETG: parts of one material printed as one are drawn as one"),
        (("PET", "petg"), "is all PETG"),
        (("PETG", "ABS"), "gives ABS, which the request doesn't name"),
    ],
)
def test_a_lid_and_its_box_declared_together_is_refused(
    materials: tuple[str, str], said: str
) -> None:
    """Declaring two parts that print apart takes two materials, each the request's."""
    given = dict(zip(("box.step", "lid.step"), materials, strict=True))
    found = run_module._together(given, "two", ["box.step", "lid.step"], REQUEST)
    assert isinstance(found, str) and said in found, found


def test_a_declaration_left_one_material_without_its_given_files_is_read_alone(
    tmp_path: Path,
) -> None:
    """A given file isn't printed, so isn't read: what's left of the declaration is all PETG."""
    meshes = {"core.step": core(), "top.step": TOP}
    declared = {"core.step": "PETG", "top.step": "PETG", "references/low.step": "TPU"}
    read = _read(tmp_path, meshes, [declared])
    top = read["top.step"]
    assert top.numbers["to_support_mm2"] == pytest.approx(289.9, abs=0.1)
    assert "it's no object of two materials" in top.numbers["read_alone"]


def test_a_together_on_two_sides_or_of_glass_is_refused() -> None:
    groups = [{"name": "two", "files": FILES, "together": DECLARED}]
    assert run_module._together_wrong(groups, {f: "-z" for f in FILES}, []) == ""
    sides = run_module._together_wrong(groups, {"core.step": "-z", "top.step": "+z"}, [])
    assert "lies on more than one side (`core.step` on -z, `low.step` on -z, `top.step` on +z)" in (
        sides
    )
    glass = [standing.Glass("top.step", ("low.step",), 1.3, 0.25, 1.0)]
    framed = run_module._together_wrong(groups, {}, glass)
    assert "names `low.step`, a file of `glass`" in framed


# Driven through `done`

REQUEST = """\
A pen holder: a PETG core with a soft TPU cap over each end.

## Requirements
- It's one part of two materials, printed in one job.
- It prints standing on one end, with no supports.

## Stops
- no plan
"""
BROKEN_DOWN = tool(
    "breakdown",
    parts=[{"name": "holder", "what": "a core with a cap over each end"}],
    joins=[],
    look=["a plain cylinder"],
    **{"from": "the request"},
)
ONE_JOB = {
    "id": "one-job",
    "what": "one part of two materials, printed in one job",
    "source": "request",
    "quote": "It's one part of two materials, printed in one job.",
    "covers": ["R1"],
    "check": {"by": "bench", "measures": "size", "command": "info " + " ".join(FILES)},
}
ON_END = {
    "id": "on-end",
    "what": "it prints standing on one end",
    "source": "request",
    "quote": "It prints standing on one end, with no supports.",
    "covers": ["R2"],
    "check": {"by": "bed", "file": "low.step", "side": "-z"},
}


class RunBox(test_print_side.Box):
    """Every bench command OK, and each file laid on the bed as its mesh."""

    meshes: dict[str, trimesh.Trimesh] = {}

    def python(self, script: str, where: Path | None = None, timeout: int | None = None) -> Ran:
        for name in FILES:
            (where or self.work).joinpath(name).write_text("x")
        return Ran(0, "ran\n", 0.1)

    def helper(
        self, module: str, args: list[str], timeout: int = 120, where: Path | None = None
    ) -> Ran:
        if module == "refine":
            return laid(args, where, self.meshes)
        return super().helper(module, args, timeout, where)


def _run(root: Path, groups: list[dict[str, Any]], *more: Any) -> Run:
    done = tool(
        "done", script="make.py", part=FILES, fix_shape="first", closing="Here.",
        on_bed=dict.fromkeys(FILES, "-z"), groups=groups,
    )  # fmt: skip
    turns = [BROKEN_DOWN, tool("needs", needs=[ONE_JOB, ON_END]), done, *more]
    model = Scripted(*[[t] for t in turns], [tool("blocked", reason="Out of turns.")])
    run = Run.start(root, "r", REQUEST, [], model, sleep=lambda _: None)
    for name in ("make.py", *FILES):
        (run.work / name).write_text("x")
    box: Any = RunBox(run.work)
    box.meshes = {"core.step": core(), "low.step": LOW, "top.step": TOP}
    run.box = box
    run.tools.box = box
    return run


def test_done_reads_declared_files_together_and_is_met(tmp_path: Path) -> None:
    group = {"name": "one", "files": FILES, "together": DECLARED}
    run = _run(tmp_path, [group])
    assert run.drive().name == "met", replies(run)[-1]["reply"]
    kept = json.loads((run.folder / "rounds" / "001" / "standing.json").read_text())
    top = next(one for one in kept["downward"] if one["file"] == "top.step")
    assert top["passed"] and top["numbers"]["printed_with"] == ["core.step", "low.step"]
    assert run.state.together == [{"core.step": "PETG", "low.step": "TPU", "top.step": "TPU"}]
    # The handoff says it prints as one object, and the pass, which can't, refuses it.
    said = "**Print these as one object, in one job, each file where it sits:** `core.step` in PETG"
    stop = (run.folder / "approvals" / "1" / "stop.md").read_text()
    assert "## Printed as one object" in stop and said in stop
    assert stop.index("## What the model said") < stop.index("## Printed as one object")
    assert said in (run.folder / "review" / "README.md").read_text()
    run.approve("sponsor")
    with pytest.raises(Refused, match="neither the refinement pass nor a settings study runs"):
        approved.read(run.folder, run.ledger)


def test_done_without_the_declaration_reads_each_file_alone(tmp_path: Path) -> None:
    run = _run(tmp_path, [{"name": "one", "files": FILES}])
    assert run.drive().name == "blocked"
    done = replies(run)[2]
    assert done["detail"]["met"] is False, done["reply"]
    assert "- top.step, NEEDS SUPPORT: lying on its -z side" in done["reply"]
    assert run.state.together == []


def test_a_done_refused_after_the_declaration_keeps_none(tmp_path: Path) -> None:
    """A `done` refused later, here for a fault named to fix with no way said, doesn't keep its
    declaration for the asks."""
    group = {"name": "one", "files": FILES, "together": DECLARED}
    run = _run(tmp_path, [group])
    run.state.faults = [{"id": "F1", "fault": "a fault", "ask": 1, "by": "sponsor"}]
    run.drive()
    done = replies(run)[2]
    assert done["outcome"] == "failed" and done["why"] == "fault_way_unsaid", done
    assert run.state.together == []


def test_done_refuses_a_together_of_one_material(tmp_path: Path) -> None:
    group = {"name": "one", "files": FILES, "together": dict.fromkeys(FILES, "PETG")}
    run = _run(tmp_path, [group])
    run.drive()
    done = replies(run)[2]
    assert done["outcome"] == "failed" and done["why"] == "not_together"
    assert "is all PETG: parts of one material printed as one are drawn as one file" in (
        done["reply"]
    )
    assert run_module.TOGETHER_SHAPE in done["reply"]


@pytest.mark.parametrize("one_row", [True, False])
def test_an_ask_reads_the_latest_declaration_where_one_row_draws_its_files(
    tmp_path: Path, one_row: bool
) -> None:
    rows = (
        [{"name": "A", "files": FILES}]
        if one_row
        else [
            {"name": "A", "files": ["core.step", "low.step"]},
            {"name": "B", "files": ["top.step"]},
        ]
    )
    model = Scripted(
        [BROKEN_DOWN],
        [tool("needs", needs=[ONE_JOB, ON_END])],
        [tool("ask", question="Are the caps right?", variants=rows)],
        [tool("send_ask", says="The core and its caps.")],
        [tool("blocked", reason="Out of turns.")],
    )
    run = Run.start(tmp_path, "r", REQUEST, [], model, sleep=lambda _: None)
    for name in ("make.py", *FILES):
        (run.work / name).write_text("x")
    box: Any = RunBox(run.work)
    box.meshes = {"core.step": core(), "low.step": LOW, "top.step": TOP}
    run.box = box
    run.tools.box = box
    run.state.together = [DECLARED]
    assert run.drive().name == "ask"
    stop = (run.folder / "asks" / "1" / "question.md").read_text()
    if one_row:
        assert "- top.step, ok: lying on its -z side" in stop
        assert "printed as one object with `core.step`, `low.step` where they sit" in stop
    else:
        assert "- top.step, NEEDS SUPPORT: lying on its -z side" in stop
        assert "printed as one object" not in stop


# Each material is a filament the shop knows, and one the request names


def test_a_word_of_the_request_that_isnt_a_filament_is_refused() -> None:
    request = REQUEST + "\nThe LID is soft.\n"
    found = run_module._together({"core.step": "PETG", "low.step": "LID"}, "two", FILES, request)
    assert isinstance(found, str) and "gives LID, which isn't a filament the shop knows" in found
    soft = run_module._together({"core.step": "PETG", "low.step": "soft"}, "two", FILES, request)
    assert isinstance(soft, str) and "gives SOFT, which isn't a filament" in soft


def test_a_filament_the_request_names_only_to_rule_out_is_still_taken() -> None:
    # The word check reads names, not what the request says of them: a material named only to
    # rule it out passes it. The stop for approval shows each file's declared material to a
    # person, who sees the PLA there.
    request = "A core and caps, not in PLA.\n\n## Requirements\n- PETG and TPU.\n"
    found = run_module._together({"core.step": "PLA", "low.step": "TPU"}, "two", FILES, request)
    assert found == {"core.step": "PLA", "low.step": "TPU"}


def test_a_filament_named_with_its_grade_is_named() -> None:
    request = "A PETG core with caps in TPU (95A).\n"
    found = run_module._together({"core.step": "petg", "low.step": "tpu"}, "two", FILES, request)
    assert found == {"core.step": "PETG", "low.step": "TPU"}


def test_the_benchs_materials_are_filaments_the_shop_knows() -> None:
    from print_shop.bench import assembly
    from print_shop.materials import FILAMENTS, material_name

    assert {material_name(name) for name in assembly.MATERIALS} <= set(FILAMENTS)
