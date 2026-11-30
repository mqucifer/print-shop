"""Specification for a settings study's solid pass (mqucifer/print-shop#403): before any
as-printed read, the part read solid under each case names where it gives first; candidates are
placed there; the as-printed reads only compare, within the budget, which doesn't count the
solid pass; and where an as-printed read's worst lies far from every place the solid pass
named, that's said, and its place is targeted too.

Every reading here is made up: the bar of `test_slice_regions.py`, its mesh for how deep a
point lies, a fake Orca (`test_study_strategy.slicing`), a fake as-printed `load`
(`test_study_strategy.Loading`) and a fake solid one, each at points placed in the assembly as
the bar is. Every model is scripted. Nothing reaches Orca, the bench, LiteLLM, a printer or a
ledger.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from print_shop.bench.assembly import MATERIALS
from print_shop.bench.printed import Settings
from print_shop.ingest.orientation import AXIS_ALIGNED, read_part
from print_shop.slicer.joints import round_joints
from print_shop.study.candidate import DEFAULTS, Shaper
from print_shop.study.loop import StudyLoop, StudyPart, StudyResult, run
from print_shop.study.reading import BenchLoad, Case, figures
from print_shop.study.solid import FAR_MM, SOLID, depth_in, disagreement, places, skin_mm
from print_shop.study.strategy import GivesFirst, Strategy
from print_shop.study.table import as_plain, table
from tests.test_slice_regions import _assembly, bar
from tests.test_study_strategy import CASES, CORE_AT, OWN, Loading, Script, slicing

Point = tuple[float, float, float]

#: The solid pass's places, in the bar's own axes (80 x 20 x 10 mm, its layers along z): its
#: underside mid-span, where a pull across the layers is worst under both cases; and a stretch
#: deep in it, 5 mm under its top and its bottom.
UNDERSIDE: Point = (45.0, 10.0, 0.0)
DEEP: Point = (40.0, 10.0, 5.0)
#: Its far end's top, 35 mm from the as-printed core's worst (`CORE_AT`).
FAR_END: Point = (5.0, 10.0, 10.0)


class SolidLoad:
    """`load`'s solid read, made up: under each case by its name, a pull across the layers and
    a stretch any way, each a share of a 1% limit at a point of the bar's own axes, placed in
    the assembly as the bar is; a case of no answer where it's named in `none`."""

    def __init__(self, part: StudyPart, across: dict[str, tuple[float, Point]],
                 stretch: dict[str, tuple[float, Point]] | None = None,
                 none: tuple[str, ...] = ()) -> None:
        self.across, self.stretch, self.none = across, stretch or {}, none
        self.seen: list[tuple[str, str]] = []
        assembly = part.shaper.assembly
        assert assembly is not None
        placed = assembly.part("bar")
        self.turn, self.at = placed.matrix(), np.asarray(placed.at, dtype=float)

    def placed(self, point: Point) -> list[float]:
        return [round(float(v), 3) for v in self.turn @ np.asarray(point) + self.at]

    def __call__(self, case: Case, up: str, out: Path) -> dict[str, Any]:
        self.seen.append((case.name, up))
        if case.name in self.none:
            return {"verdict": "NO ANSWER", "why": "made up: the mesh failed", "numbers": {}}
        bar: dict[str, Any] = {"printed": False}
        if case.name in self.across:
            share, at = self.across[case.name]
            bar.update(across_layers_pct=share, across_limit_pct=1.0, across_at=self.placed(at))
        if case.name in self.stretch:
            share, at = self.stretch[case.name]
            bar.update(stretch_pct=share, stretch_limit_pct=1.0, stretch_at=self.placed(at),
                       stretch_is="pull", stretch_from_layers_deg=10.0)
        return {"verdict": "OK", "why": "made up", "numbers": {"parts": {"bar": bar}}}


@pytest.fixture
def part(tmp_path: Path) -> StudyPart:
    stl = bar(tmp_path)
    shaper = Shaper(read_part(stl), tmp_path / "meshes", None, _assembly(tmp_path), "bar")
    return StudyPart(
        name="bar", stl=stl, turn=AXIS_ALIGNED[0], cases=CASES, shaper=shaper,
        slicing=slicing([]), loading=lambda *a: {}, defaults=OWN, material=MATERIALS["petg"],
        workdir=tmp_path / "study", filament="PETG")


def _set(part: StudyPart, solid: SolidLoad, **loading: Any) -> Loading:
    found = Loading(part, **loading)
    part.slicing, part.loading, part.solid = slicing([]), found, solid
    return found


def _refused(result: StudyResult) -> list[str]:
    return [c.result for c in result.calls if c.result.startswith("refused")]


def _box(at: Point, half: float = 4.0) -> list[list[float]]:
    return [[v - half for v in at], [v + half for v in at]]


# --------------------------------------------------------------------------
# Its places
# --------------------------------------------------------------------------


def test_the_solid_pass_names_each_place_near_its_surface_or_deep_and_under_which_cases(
    part: StudyPart,
) -> None:
    """Each case's worst pull across the layers and stretch, taken to the part's own axes: the
    underside's within the defaults' bottom shells (3 x 0.2 mm), its skin's; the stretch 5 mm
    in, past every skin, its core's; one place under both cases where they lie within
    `PLACE_MM`; and a case with no answer names none."""
    from print_shop.study.loop import _own

    solid = SolidLoad(part, {"standing": (0.8, UNDERSIDE), "lifted": (0.6, (46.0, 10.0, 0.0))},
                      {"standing": (0.5, DEEP)}, none=())
    reads = [figures(solid(c, "+z", Path(".")), "bar", c) for c in CASES]
    depth = depth_in(part.shaper.mesh, "+z")
    found = places(reads, OWN, _own(part), (), depth, "bar")
    assert [(p.what, p.at, p.case) for p in found] == [
        ("skin", UNDERSIDE, "standing, lifted"), ("core", DEEP, "standing")]
    skin, core = found
    assert skin.solid and skin.of == SOLID and skin.way == "across" and skin.share == 0.8
    assert skin.face == "bottom" and skin.depth_mm == pytest.approx(0.0, abs=1e-6)
    assert skin.skin_mm == skin_mm(OWN, "bottom") == 0.6
    assert core.depth_mm == pytest.approx(5.0) and core.face in ("top", "bottom")
    assert core.way == "along", "a stretch 10 degrees out of the layers' plane"
    assert skin.settings == ("walls", "top", "bottom") and core.settings == (
        "infill", "pattern", "infill_angle"), "walls or shells near the surface, infill deep"
    assert set(skin.region_settings) == set(core.region_settings) == {
        "walls", "top", "bottom", "infill", "pattern", "infill_angle"}, \
        "a modifier at a solid place may take any settings"
    assert skin.region and skin.whole and not skin.turned
    assert "read solid" in skin.said() and "near its surface" in skin.said()
    assert "deep" in core.said()
    # A case with no answer names no place; nor does one whose depth can't be said, but its
    # place is still the part's (`solid`), which any of its settings target.
    none = SolidLoad(part, {"standing": (0.8, UNDERSIDE)}, none=("standing",))
    assert places([figures(none(CASES[0], "+z", Path(".")), "bar", CASES[0])], OWN,
                  _own(part)) == []
    (unknown,) = places(reads[:1], OWN, _own(part), (), None, "bar")[:1]
    assert unknown.what == "solid" and unknown.depth_mm is None


def test_a_solid_place_at_a_hole_is_at_its_joint(part: StudyPart) -> None:
    from print_shop.study.loop import _own

    joints = round_joints(Settings(walls=1), 3.0, part.shaper.mesh, None, part.shaper.assembly,
                          "bar").regions
    hole_wall: Point = (17.0, 10.0, 5.0)
    solid = SolidLoad(part, {"standing": (0.9, hole_wall)})
    reads = [figures(solid(CASES[0], "+z", Path(".")), "bar", CASES[0])]
    (found,) = places(reads, OWN, _own(part), joints, depth_in(part.shaper.mesh, "+z"), "bar")
    assert found.joint == "bar+post-bolt-1" and found.what == "skin" and found.face == "side"
    assert found.turned, "across the layers at a hole: a turn targets it"


def test_an_as_printed_worst_far_from_every_solid_place_disagrees() -> None:
    near = GivesFirst(SOLID, "skin", "across", "standing", 0.8, "one", UNDERSIDE, solid=True)
    joint = GivesFirst(SOLID, "joint", "", "lifted", 0.7, "one", joint="bar+post", solid=True)
    close = GivesFirst(DEFAULTS, "core", "across", "standing", 1.3, "one", CORE_AT[0])
    assert disagreement(close, [near]) is None, "7 mm away: within one place's reach"
    far = GivesFirst(DEFAULTS, "core", "across", "standing", 1.3, "one", (75.0, 10.0, 5.0))
    found = disagreement(far, [near, joint])
    assert found is not None and found.nearest_mm == pytest.approx(30.4, abs=0.1)
    assert found.reading == DEFAULTS and f"past {FAR_MM:g} mm" in found.said()
    at_joint = GivesFirst("c1", "joint", "", "lifted", 1.2, "one", joint="bar+post")
    assert disagreement(at_joint, [near, joint]) is None, "a joint it named"
    other = GivesFirst("c1", "joint", "", "lifted", 1.2, "one", joint="bar+lid")
    unnamed = disagreement(other, [near, joint])
    assert unnamed is not None and "which the solid pass didn't name" in unnamed.said()
    need = GivesFirst(DEFAULTS, "need", "", "standing", 1.2, "spread")
    assert disagreement(need, [near]) is None, "the case's own figure has no place"


# --------------------------------------------------------------------------
# The study, from the solid pass
# --------------------------------------------------------------------------


def test_the_solid_passs_places_become_the_candidates_targets(part: StudyPart) -> None:
    """The solid pass names the underside, near its surface: the whole part's walls target it,
    and a modifier there of any settings; its infill doesn't, though the as-printed defaults'
    worst is its core, 7 mm from it, which agrees on the place; and a region elsewhere is
    refused. Each candidate's reason names the solid pass's place."""
    solid = SolidLoad(part, {"standing": (0.8, UNDERSIDE), "lifted": (0.6, UNDERSIDE)})
    loading = _set(part, solid, skin=0.6, core=20.0)
    result = run(StudyLoop(chat=Script(
        ("read", {"why": "more walls", "settings": {"walls": 4}}),
        ("read", {"why": "denser", "settings": {"infill": 30}}),
        ("read", {"why": "a dense modifier under it", "regions": [
            {"box": _box(UNDERSIDE), "infill": 40}]}),
        ("read", {"why": "a modifier elsewhere", "regions": [
            {"box": [[60, 0, 0], [80, 20, 10]], "infill": 40}]}),
        ("wait", {}), ("wait", {}),
        ("recommend", {"candidate": "none", "reason": "none passes"}))), part)
    infill, elsewhere = _refused(result)
    assert infill.startswith("refused: infill 15 to 30 would strengthen what doesn't give first")
    assert "gives first in the solid pass, across the layers, under standing, lifted" in infill
    assert elsewhere.startswith("refused: region region-1: 40% infill would strengthen")
    c1, c2 = result.readings[1:]
    assert c1.candidate.aim == ("walls 2 to 4 strengthens its skin (walls or shells) at (45, 10, "
                                "0), where the solid pass found it gives first under standing, "
                                "lifted")
    assert c2.candidate.aim.startswith("region region-1: 40% infill strengthens its skin (walls "
                                       "or shells) at (45, 10, 0), where the solid pass found")
    assert [g["of"] for g in result.gives_first] == [SOLID]
    assert result.disagree == [], "the as-printed worst lies within one place's reach"
    assert solid.seen == [("standing", "+z"), ("lifted", "+z")], "read solid, its layers up"
    assert {n for n, _ in loading.seen} == {DEFAULTS, "c1", "c2"}
    text = table(result, "bar", [c.name for c in CASES])
    assert "### The solid pass" in text and "outside the budget of strength reads" in text
    assert f"within {FAR_MM:g} mm of a place the solid pass named" in text


def test_the_budget_doesnt_count_the_solid_pass(part: StudyPart) -> None:
    """A budget of 2 strength reads: the defaults' and one candidate's, as printed, under both
    cases; the solid pass's two reads besides, counted in none of it."""
    solid = SolidLoad(part, {"standing": (0.8, UNDERSIDE), "lifted": (0.6, UNDERSIDE)})
    loading = _set(part, solid, skin=4.4, core=6.0)
    result = run(StudyLoop(chat=Script(
        ("read", {"why": "more walls", "settings": {"walls": 8}}),
        ("wait", {}),
        ("read", {"why": "between", "settings": {"walls": 5}}),
        ("recommend", {"candidate": "c1", "reason": "it passes"})),
        strategy=Strategy(most_reads=2)), part)
    assert result.strength_reads == 2
    assert len(loading.seen) == 2 * len(CASES), "the defaults and c1, under each case"
    assert len(solid.seen) == len(CASES), "and the solid pass, apart from them"
    (spent,) = _refused(result)
    assert spent.startswith("refused: the budget of 2 strength reads is spent")
    assert result.recommended == "c1"
    plain = as_plain(result, "bar")
    assert plain["strength_reads"] == 2 and len(plain["solid"]["cases"]) == len(CASES)
    assert [p["at"] for p in plain["solid"]["places"]] == [list(UNDERSIDE)]


def test_a_disagreement_is_said_and_adds_the_as_printed_worst_place(part: StudyPart) -> None:
    """The solid pass names only the far end's top; the as-printed defaults' worst is its core
    mid-bar, 35 mm away: that's said, in the strategy the model's told and in the table, and
    the core there is targeted too, by a region there and by the whole part's infill."""
    solid = SolidLoad(part, {"standing": (0.8, FAR_END), "lifted": (0.7, FAR_END)})
    _set(part, solid, skin=0.6, core=20.0)
    script = Script(
        ("read", {"why": "a dense modifier at the as-printed worst", "regions": [
            {"box": _box(CORE_AT[0], 3.0), "infill": 40}]}),
        ("read", {"why": "denser", "settings": {"infill": 30}}),
        ("wait", {}), ("wait", {}),
        ("recommend", {"candidate": "c2", "reason": "it passes"}))
    result = run(StudyLoop(chat=script), part)
    assert not _refused(result), [c.result for c in result.calls]
    # Each as-printed read's worst, the core mid-bar, lies there: each is said, once.
    assert [d["reading"] for d in result.disagree] == [DEFAULTS, "c1", "c2"]
    said = result.disagree[0]
    assert said["nearest_mm"] == pytest.approx(35.4, abs=0.1)
    assert "the reads disagree, so its place is targeted too" in said["said"]
    assert [(g["of"], g["what"]) for g in result.gives_first] == [(SOLID, "skin"),
                                                                   (DEFAULTS, "core")]
    c1, c2 = result.readings[1:]
    assert c1.candidate.aim.startswith("region region-1: 40% infill strengthens its core (its "
                                       "infill), which gives first in defaults")
    assert c2.candidate.aim.startswith("infill 15 to 30 strengthens its core")
    assert result.recommended == "c2"
    told = next(said for said in script.said if "the reads disagree" in said)
    assert "the defaults' worst as printed lies 35 mm from the nearest place" in told
    text = table(result, "bar", [c.name for c in CASES])
    assert "### Where the reads disagree" in text and "35 mm from the nearest place" in text


def test_with_no_place_from_the_solid_pass_the_defaults_as_printed_read_says_where(
    part: StudyPart,
) -> None:
    solid = SolidLoad(part, {"standing": (0.8, UNDERSIDE)}, none=("standing", "lifted"))
    _set(part, solid, skin=0.6, core=20.0)
    result = run(StudyLoop(chat=Script(
        ("read", {"why": "denser", "settings": {"infill": 30}}),
        ("read", {"why": "a modifier at it", "regions": [
            {"box": _box(CORE_AT[0], 3.0), "infill": 40}]}),
        ("wait", {}), ("wait", {}),
        ("recommend", {"candidate": "c1", "reason": "it passes"}))), part)
    assert not _refused(result)
    assert [g["of"] for g in result.gives_first] == [DEFAULTS]
    assert result.readings[1].candidate.aim.startswith("infill 15 to 30 strengthens its core "
                                                       "(its infill), which gives first in "
                                                       "defaults")
    assert [c["verdict"] for c in result.solid["cases"]] == ["NO ANSWER", "NO ANSWER"]
    text = table(result, "bar", [c.name for c in CASES])
    assert "it named no place" in text and "no answer under standing" in text


def test_the_solid_read_leaves_the_parts_print_out(tmp_path: Path) -> None:
    for name in ("bar.step", "post.step"):
        (tmp_path / name).write_text(name)
    (tmp_path / "assembly.json").write_text(json.dumps({"parts": [
        {"name": "bar", "file": "bar.step", "layers": "x", "print": {"walls": 3}},
        {"name": "twin", "file": "bar.step", "print": {"walls": 3}},
        {"name": "post", "file": "post.step", "print": {"walls": 4}}]}))
    load = BenchLoad(tmp_path / "assembly.json", "bar", also=("twin",))
    job = load.solid_job(CASES[1], "-z", tmp_path / "solid")
    assert job.args == ("load", "study-assembly.json", *CASES[1].args)
    raw = json.loads((job.folder / "study-assembly.json").read_text())
    assert {p["name"]: (p.get("print"), p.get("layers")) for p in raw["parts"]} == {
        "bar": (None, "z"), "twin": (None, "z"), "post": ({"walls": 4}, None)}
    assert (job.folder / "bar.step").read_text() == "bar.step"
    assert set(job.files) == {"study-assembly.json", "bar.step", "post.step"}
