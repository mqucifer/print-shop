"""Specification for a settings study that explores before it ends (mqucifer/print-shop#433): a
thin margin leads to a stronger read at what gives first, though it's heavier; each place the
solid pass found at `MODIFIER_AT` of its limit or more gets a modifier read, the model's or the
study's own; the study doesn't end with reads left in its budget and a target open; and the
review shows the lightest pass and the pass with the most margin side by side, recommending by
the rule.

Every reading here is made up: the bar of `test_slice_regions.py`, a fake Orca
(`test_study_strategy.slicing`), a fake as-printed `load` (`test_study_strategy.Loading`) and a
fake solid one (`test_study_solid.SolidLoad`). Every model is scripted. Nothing reaches Orca,
the bench, LiteLLM, a printer, a ledger or the real `~/print-shop`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from print_shop.bench.assembly import MATERIALS
from print_shop.bench.printed import Settings
from print_shop.ingest.orientation import AXIS_ALIGNED, read_part
from print_shop.study import review
from print_shop.study.candidate import DEFAULTS, Candidate, Shaper
from print_shop.study.limits import Limits
from print_shop.study.loop import StudyLoop, StudyPart, StudyResult, run
from print_shop.study.reading import Case, CaseRead, Figure, Reading, Sliced
from print_shop.study.strategy import MODIFIER_AT, THIN_MARGIN, Strategy, choose, thin
from print_shop.study.table import as_plain, table
from tests.sliced_fixtures import project_file, write_gcode
from tests.test_slice_regions import _assembly, bar
from tests.test_study_solid import DEEP, FAR_END, UNDERSIDE, SolidLoad
from tests.test_study_strategy import CASES, OWN, Loading, Script, slicing

STUDY = "study-20261201T000000Z-explore"
#: A cylinder round the underside's place, up into the bar.
UNDER = {"at": [45.0, 10.0, 0.0], "axis": "z", "radius": 4.0, "length": 4.0}


@pytest.fixture
def part(tmp_path: Path) -> StudyPart:
    stl = bar(tmp_path)
    shaper = Shaper(read_part(stl), tmp_path / "meshes", None, _assembly(tmp_path), "bar")
    return StudyPart(
        name="bar", stl=stl, turn=AXIS_ALIGNED[0], cases=CASES, shaper=shaper,
        slicing=slicing([]), loading=lambda *a: {}, defaults=OWN, material=MATERIALS["petg"],
        workdir=tmp_path / "study" / "candidates", filament="PETG")


class Modified(Loading):
    """`Loading`, where a candidate with a modifier region reads each figure at half, as a
    stronger region there would."""

    def __call__(self, candidate: Candidate, sliced: Sliced, case: Case,
                 out: Path) -> dict[str, Any]:
        record = super().__call__(candidate, sliced, case, out)
        if candidate.regions:
            bar = record["numbers"]["parts"]["bar"]
            bar["across_layers_pct"] /= 2
            for core in bar["cores"]:
                core["across_layers_pct"] /= 2
        return record


def _with(part: StudyPart, solid: SolidLoad | None = None, modified: bool = False,
          **kwargs: float) -> Loading:
    """`load` made up, and an Orca whose project and G-code are where Orca leaves them."""
    loading = (Modified if modified else Loading)(part, **kwargs)  # type: ignore[arg-type]
    sliced = slicing([])

    def orca(candidate: Candidate, out: Path) -> Sliced:
        found = sliced(candidate, out)
        found.project = project_file(out, "regions.3mf" if candidate.regions else "part.3mf")
        found.gcode = write_gcode(out / ("with" if candidate.regions else "without"),
                                  "plate_1.gcode")
        return found

    part.slicing, part.loading, part.solid = orca, loading, solid
    return loading


def _refused(result: StudyResult) -> list[str]:
    return [c.result for c in result.calls if c.result.startswith("refused")]


def _named(result: StudyResult, name: str) -> Reading:
    return next(r for r in result.readings if r.candidate.name == name)


def _read(loading: Loading) -> set[str]:
    return {name for name, _ in loading.seen}


# --------------------------------------------------------------------------
# A thin margin is explored
# --------------------------------------------------------------------------


@pytest.mark.parametrize("stronger", [{"walls": 6}, {"walls": 6, "infill": 12}],
                         ids=["no-lighter-than-a-pass", "heavier-and-slower"])
def test_a_thin_pass_leads_to_a_stronger_read_at_what_gives_first(
    part: StudyPart, stronger: dict[str, float],
) -> None:
    """The skin gives first, spread, and 5 walls pass at 88% of the limit: a margin of 12%,
    under `THIN_MARGIN`. A candidate with more walls is read though it's heavier: 6 walls alone
    would be settled by c1 as no lighter than a pass, and 6 walls at 12% infill dropped as
    heavier and slower than it. Denser infill, which the skin doesn't rest on, is still refused.
    And the rule recommends the stronger pass, as c1's margin is thin."""
    loading = _with(part, skin=4.4, core=6.0)
    result = run(StudyLoop(chat=Script(
        ("read", {"why": "more walls", "settings": {"walls": 5}}), ("wait", {}),
        ("read", {"why": "denser, for margin", "settings": {"infill": 30}}),
        ("read", {"why": "more margin", "settings": stronger}), ("wait", {}),
        ("recommend", {"candidate": "c1", "reason": "the lightest that passes"}),
        ("recommend", {"candidate": "c2", "reason": "the margin"}))), part)
    infill, rule = _refused(result)
    assert infill.startswith("refused: infill 15 to 30 would strengthen what doesn't give first")
    c1, c2 = _named(result, "c1"), _named(result, "c2")
    assert c1.passes and thin(c1) and c1.margin == pytest.approx(0.12)
    assert c2.candidate.explores.startswith("a candidate stronger than c1, the lightest pass, its "
                                            "worst at 88% of its limit")
    assert not c2.skipped and "c2" in _read(loading), "read though it's heavier"
    assert c2.passes and not thin(c2)
    assert c2.candidate.aim.startswith("walls 2 to 6 strengthens its skin")
    assert rule.startswith("refused: the recommendation is the lightest pass with a margin of at "
                           "least 20%, or with none, the pass with the most margin: that's c2")
    assert result.recommended == "c2"


@pytest.mark.parametrize("stronger", [{"walls": 6}, {"walls": 6, "infill": 12}],
                         ids=["no-lighter-than-a-pass", "heavier-and-slower"])
def test_without_a_thin_margin_the_same_candidate_isnt_read(
    part: StudyPart, stronger: dict[str, float],
) -> None:
    """The same study where no margin is thin (`thin_margin` 0): what's no lighter than a pass,
    or heavier and slower than one, has no strength read, as before."""
    loading = _with(part, skin=4.4, core=6.0)
    run(StudyLoop(strategy=Strategy(thin_margin=0.0), chat=Script(
        ("read", {"why": "more walls", "settings": {"walls": 5}}), ("wait", {}),
        ("read", {"why": "more margin", "settings": stronger}), ("wait", {}),
        ("recommend", {"candidate": "c1", "reason": "the lightest that passes"}))), part)
    assert "c2" not in _read(loading)


def test_where_the_model_ends_without_a_stronger_read_the_study_reads_one(
    part: StudyPart,
) -> None:
    """The model reads 5 walls, which pass thin, and 4, which fail, and recommends 5: the study
    reads 5 walls +2 itself before it ends, and its margin makes it the rule's choice."""
    loading = _with(part, skin=4.4, core=6.0)
    script = Script(
        ("read", {"why": "more walls", "settings": {"walls": 5}}),
        ("read", {"why": "fewer", "settings": {"walls": 4}}), ("wait", {}), ("wait", {}),
        ("recommend", {"candidate": "c1", "reason": "the lightest that passes"}),
        ("wait", {}),
        ("recommend", {"candidate": "c3", "reason": "the margin"}))
    result = run(StudyLoop(chat=script), part)
    (own,) = _refused(result)
    assert own.startswith("refused: the study isn't done: its budget has reads and these were "
                          "open, which the study queued itself: c3, a candidate stronger than "
                          "c1")
    c3 = _named(result, "c3")
    assert c3.candidate.settings.over(OWN).walls == 7
    assert c3.candidate.why.startswith("the study's own, as the model ended without a candidate "
                                       "stronger than c1") and "c1 with walls 7" in c3.candidate.why
    assert c3.candidate.explores and "c3" in _read(loading) and c3.passes
    assert result.recommended == "c3" and result.ended == "recommended"
    told = next(said for said in script.said if "Open, and read before the study ends" in said)
    assert "a candidate stronger than c1, the lightest pass" in told


# --------------------------------------------------------------------------
# Modifiers at the solid pass's places
# --------------------------------------------------------------------------


def _far_apart(part: StudyPart) -> SolidLoad:
    """The solid pass's places 41 mm apart: the underside's skin at 80% of its limit, and the
    far end's top at 50%."""
    return SolidLoad(part, {"standing": (0.8, UNDERSIDE), "lifted": (0.5, FAR_END)})


def _three_places(part: StudyPart) -> SolidLoad:
    """The solid pass's places: the underside's skin at 80% of its limit, deep mid-bar at 50%,
    and the far end's top at 30%, under `MODIFIER_AT`."""
    return SolidLoad(part, {"standing": (0.8, UNDERSIDE), "lifted": (0.3, FAR_END)},
                     {"standing": (0.5, DEEP)})


def test_each_place_at_40_percent_gets_a_modifier_read_including_one_the_model_didnt_propose(
    part: StudyPart,
) -> None:
    """The model puts a modifier under the bar, at its most loaded place, and recommends a
    lighter pass: the study builds one deep mid-bar itself, infill +10 points on the lightest
    pass, and reads it; the far end's place, under 40%, gets none. The model's modifier halves
    every figure, so it's the pass with the most margin, and the review says the place it
    changed."""
    loading = _with(part, _three_places(part), modified=True, skin=0.6, core=6.0)
    script = Script(
        ("read", {"why": "walls under it", "regions": [{"cylinder": UNDER, "walls": 4}]}),
        ("read", {"why": "lighter", "settings": {"walls": 1}}), ("wait", {}), ("wait", {}),
        ("recommend", {"candidate": "c2", "reason": "the lightest, with margin"}),
        ("wait", {}),
        ("recommend", {"candidate": "c2", "reason": "the lightest, with margin"}))
    result = run(StudyLoop(chat=script), part)
    assert MODIFIER_AT == 0.4
    c1 = _named(result, "c1")
    assert c1.candidate.explores.startswith("a modifier region at (45, 10, 0), where the solid "
                                            "pass found its skin (walls or shells) at 80%")
    (own,) = _refused(result)
    assert own.startswith("refused: the study isn't done") and "c3, a modifier region at (40, "\
        "10, 5), where the solid pass found its core (its infill) at 50%" in own
    c3 = _named(result, "c3")
    (region,) = c3.candidate.regions
    assert region.contains(DEEP) and region.settings.infill == 25.0, "infill 15 +10 points"
    assert c3.candidate.settings.over(OWN).walls == 1, "on the lightest pass, c2"
    assert "c3" in _read(loading) and c3.passes
    assert not any(r.contains(FAR_END) for x in result.readings for r in x.candidate.regions)
    assert result.recommended == "c2"
    told = next(said for said in script.said if "Open, and read before the study ends" in said)
    opened = told.split("Open, and read before the study ends")[1].split("The rule")[0]
    assert "a modifier region at (40, 10, 5)" in opened and "(5, 10, 10)" not in opened
    # The choice, side by side, says which places each modifier changed.
    assert [(o["name"], o["role"]) for o in result.choice["options"]] == [
        ("c2", "the lightest"), ("c3", "between"), (DEFAULTS, "between"),
        ("c1", "the most margin")]
    text = table(result, "bar", [c.name for c in CASES])
    most = next(line for line in text.splitlines() if line.startswith("| the most margin |"))
    assert "region region-1, 4 walls: at (45, 10, 0), its skin (walls or shells) at 80% of its " \
        "limit read solid under standing" in most


def test_the_budget_takes_the_most_loaded_place_first_and_the_rest_is_said(
    part: StudyPart,
) -> None:
    """A budget of 3 strength reads: the defaults', the model's lighter pass, and one more,
    which the study spends on the underside, at 80%, its infill as the as-printed core 7 mm
    from it chooses; the far end's place, at 50%, is said
    under what it didn't try."""
    _with(part, _far_apart(part), skin=0.6, core=6.0)
    result = run(StudyLoop(strategy=Strategy(most_reads=3), least_own=1, chat=Script(
        ("read", {"why": "lighter", "settings": {"walls": 1}}), ("wait", {}),
        ("recommend", {"candidate": "c1", "reason": "the lightest"}),
        ("wait", {}),
        ("recommend", {"candidate": "c1", "reason": "the lightest"}))), part)
    (own,) = _refused(result)
    assert "c2, a modifier region at (45, 10, 0)" in own and "(5, 10, 10)" not in own
    (region,) = _named(result, "c2").candidate.regions
    # The as-printed core lies 7 mm from it, so the core's kind chooses there: infill +10.
    assert region.contains(UNDERSIDE) and region.settings.infill == 25.0
    assert result.strength_reads == 3 and result.recommended == "c1"
    assert any(line.startswith("a modifier region at (5, 10, 10)") and line.endswith(
        "its budget was spent first") for line in result.untried), result.untried


# --------------------------------------------------------------------------
# The budget is used while a target is open
# --------------------------------------------------------------------------


def test_the_study_doesnt_end_with_budget_left_and_a_target_open(part: StudyPart) -> None:
    """However often the model recommends, the study reads what's open first: each recommend
    with a target open queues the study's own, and none is accepted until it's read."""
    _with(part, _far_apart(part), skin=4.4, core=6.0)
    result = run(StudyLoop(chat=Script(
        ("read", {"why": "more walls", "settings": {"walls": 5}}),
        ("read", {"why": "fewer", "settings": {"walls": 4}}), ("wait", {}), ("wait", {}),
        ("recommend", {"candidate": "c1", "reason": "it passes"}),
        ("recommend", {"candidate": "c1", "reason": "it passes"}),
        ("wait", {}), ("wait", {}), ("wait", {}),
        ("recommend", {"candidate": "c1", "reason": "it passes"}),
        ("recommend", {"candidate": "c3", "reason": "the rule's"}))), part)
    own, pending, rule = _refused(result)
    # c1 passes at 88%: a stronger c1, then the underside's modifier and the far end's, the most
    # loaded first, each on c1, the lightest pass.
    assert "c3, a candidate stronger than c1" in own
    assert "c4, a modifier region at (45, 10, 0)" in own
    assert "c5, a modifier region at (5, 10, 10)" in own
    assert pending.startswith("refused: c") and "still reading" in pending
    assert rule.startswith("refused: the recommendation is the lightest pass with a margin")
    assert result.strength_reads == 6 and result.recommended == "c3"
    assert not [line for line in result.untried if "modifier region" in line]


def test_a_target_the_study_cant_build_is_said_and_the_recommendation_stands(
    part: StudyPart,
) -> None:
    """The Sponsor's limits hold walls at 2 and infill at 15%: the study can't build a modifier
    under the bar, so it says why, and the model's recommendation stands."""
    part.limits = Limits(most_walls=2, most_infill=15.0)
    _with(part, SolidLoad(part, {"standing": (0.8, UNDERSIDE)}), skin=0.6, core=6.0)
    result = run(StudyLoop(least_own=1, chat=Script(
        ("read", {"why": "lighter", "settings": {"walls": 1}}), ("wait", {}),
        ("recommend", {"candidate": "c1", "reason": "the lightest"}))), part)
    assert not _refused(result) and result.recommended == "c1"
    (line,) = [u for u in result.untried if u.startswith("a modifier region at (45, 10, 0)")]
    assert "the study couldn't build one" in line and "past the Sponsor's most, 2" in line


# --------------------------------------------------------------------------
# The rule, and the review
# --------------------------------------------------------------------------


def _passing(name: str, grams: float, share: float) -> Reading:
    reading = Reading(Candidate(name, Settings()), Sliced(int(60 * grams), grams, OWN, {}))
    reading.cases = [CaseRead("standing", "OK", "", [Figure("its skin", share, 1.0, "%", share)])]
    return reading


def test_the_rule_recommends_the_lightest_pass_with_the_margin_else_the_most() -> None:
    light, mid, heavy = _passing("a", 20, 0.92), _passing("b", 24, 0.78), _passing("c", 30, 0.5)
    found = choose([heavy, light, mid])
    assert found.lightest is light and found.most is heavy and found.chosen is mid
    assert [(role, r.candidate.name) for role, r in found.options()] == [
        ("the lightest", "a"), ("between", "b"), ("the most margin", "c")]
    assert "a margin under the 20% the rule asks; b is the lightest pass with at least that" in \
        found.why
    at_the_line = _passing("d", 18, 1 - THIN_MARGIN)
    assert not thin(at_the_line) and choose([light, at_the_line]).chosen is at_the_line
    none = choose([light, _passing("e", 26, 0.85)])
    assert none.chosen is not None and none.chosen.candidate.name == "e"
    assert none.why.startswith("no pass has a margin of 20%")
    assert choose([]).chosen is None


def test_the_readme_and_study_md_show_both_options_and_recommend_by_the_rule(
    part: StudyPart, tmp_path: Path,
) -> None:
    """The study of `test_where_the_model_ends_without_a_stronger_read_the_study_reads_one`, put
    out for review: the lightest pass, c1, thin, and the one with the most margin, c3, side by
    side, with grams, time, worst figure and margin, and each one's Orca project; and why the
    rule recommends c3."""
    _with(part, skin=4.4, core=6.0)
    result = run(StudyLoop(chat=Script(
        ("read", {"why": "more walls", "settings": {"walls": 5}}),
        ("read", {"why": "fewer", "settings": {"walls": 4}}), ("wait", {}), ("wait", {}),
        ("recommend", {"candidate": "c1", "reason": "the lightest that passes"}),
        ("wait", {}),
        ("recommend", {"candidate": "c3", "reason": "the margin"}))), part)
    study = part.workdir.parent
    plain = as_plain(result, "bar")
    assert [(o["name"], o["role"]) for o in plain["choice"]["options"]] == [
        ("c1", "the lightest"), ("c3", "the most margin")]
    (study / "study.json").write_text(json.dumps(plain))
    text = table(result, "bar", [c.name for c in CASES], study)
    (study / "study.md").write_text(text)
    assert "## The choice" in text
    assert "| the lightest | c1: 5 walls |" in text and "a margin of 12%, under 20%" in text
    assert "| the most margin (recommended) | c3: 7 walls |" in text
    assert "[part.3mf](<candidates/c1/part.3mf>)" in text and "(<candidates/c3/part.3mf>)" in text
    folder = review.put_out(study, STUDY, lambda _line: None, tmp_path / "review")
    readme = (folder / review.README).read_text()
    assert "## The choice" in readme
    lightest = next(line for line in readme.splitlines() if line.startswith("| the lightest |"))
    most = next(line for line in readme.splitlines() if line.startswith("| the most margin"))
    assert "c1 (5 walls)" in lightest and "12%, under the 20% asked" in lightest
    assert "88% of its limit" in lightest and "part.3mf" in lightest
    assert "c3 (7 walls)" in most and "(recommended)" in most and "37%" in most
    assert "By the rule, the lightest pass with a margin of at least 20%, or with none, the pass " \
        "with the most margin: c1 is the lightest pass, its worst figure at 88% of its limit, a " \
        "margin under the 20% the rule asks; c3 is the lightest pass with at least that" in readme


# --------------------------------------------------------------------------
# The rule: unchecked figures, passes with no figure, ties (the review of
# mqucifer/print-shop#435)
# --------------------------------------------------------------------------


def _figured(name: str, grams: float, shares: list[float], unchecked: bool = False,
             time_s: int | None = None) -> Reading:
    """A pass of made-up figures: none where `shares` is empty, as a case read OK can be."""
    reading = Reading(Candidate(name, Settings()),
                      Sliced(time_s if time_s is not None else int(60 * grams), grams, OWN, {}))
    reading.cases = [CaseRead("standing", "OK", "", [
        Figure("its core", share, 1.0, "%", share, infill=True, unchecked=unchecked)
        for share in shares])]
    return reading


def test_a_margin_resting_on_an_unchecked_figure_isnt_counted() -> None:
    """The lightest pass has a 50% margin, but its worst figure is below its tests' densities:
    the rule takes the lightest checked pass with the margin, and says why; where every pass is
    unchecked, the one with the most margin, said unchecked."""
    loose = _figured("a", 20, [0.5], unchecked=True)
    checked = _figured("b", 24, [0.7])
    found = choose([checked, loose])
    assert found.chosen is checked
    assert "a's worst figure, at 50% of its limit, is unchecked: below its tests' densities, so " \
        "its margin isn't counted; b is the lightest pass with at least that" in found.why
    alone = choose([loose, _figured("c", 26, [0.6], unchecked=True)])
    assert alone.chosen is loose
    assert alone.why.startswith("no pass has a margin of 20% that the tests check")
    assert "a has the most margin, its worst at 50%, unchecked: below its tests' densities" in \
        alone.why


def test_a_pass_with_no_figure_has_no_margin_known() -> None:
    """A lighter pass whose cases read OK with no figure doesn't beat one with a margin of 90%:
    its margin isn't known, and that's said."""
    blank, wide = _figured("a", 18, []), _figured("b", 30, [0.1])
    found = choose([blank, wide])
    assert found.lightest is blank and found.most is wide and found.chosen is wide
    assert "a has no figure against a limit, so its margin isn't known" in found.why
    assert choose([blank]).chosen is blank, "with no figure at all, the lightest"


def test_passes_of_the_same_grams_and_time_go_by_their_margin() -> None:
    thin_one, wide = _figured("a", 20, [0.9], time_s=600), _figured("b", 20, [0.5], time_s=600)
    found = choose([thin_one, wide])
    assert found.lightest is wide and found.chosen is wide
    assert found.options() == [("the lightest, and the most margin", wide)]


def test_the_choice_and_the_readme_say_an_unchecked_figure() -> None:
    from print_shop.study.loop import _worst_said

    said, _ = _worst_said(_figured("a", 20, [0.5], unchecked=True))
    assert said == ("its core under standing, 50% of its limit [infill model, unchecked: below "
                    "its tests' densities]")
    plain = {"choice": {"rule": "the rule", "chosen": "b", "why": "why", "thin_margin": 0.2,
                        "options": [
                            {"name": "a", "role": "the lightest", "said": "10% infill",
                             "grams": 20, "time_s": 1200, "worst": said, "margin": 0.5,
                             "thin": False, "unchecked": True, "modifiers": [],
                             "project": None},
                            {"name": "b", "role": "the most margin", "said": "20% infill",
                             "grams": 24, "time_s": 1300, "worst": "its core, 30%",
                             "margin": 0.7, "thin": False, "unchecked": False,
                             "modifiers": [], "project": None}]}}
    lines = review._choice(plain, Path("study"), None)
    (lightest,) = [line for line in lines if line.startswith("| the lightest |")]
    assert "[infill model, unchecked: below its tests' densities]" in lightest
    assert "50%, unchecked by any test, so not counted" in lightest


def test_the_studys_own_modifier_lies_along_the_layers_of_the_pose_it_builds_on(
    part: StudyPart,
) -> None:
    """The lightest pass prints on its side, turned 90 degrees about x, its layers along its own
    y: the study's cylinder at a deep place runs along y, in that pose, not along the part's own
    pose's z."""
    from print_shop.slicer.regions import Pose
    from print_shop.study.loop import _proposals, _State, _Target
    from print_shop.study.solid import SOLID
    from print_shop.study.strategy import GivesFirst

    turn = AXIS_ALIGNED[2]
    assert Pose.of(part.shaper.mesh, turn).layers() == "y"
    side = _figured("c1", 20, [0.5])
    side.candidate = Candidate("c1", Settings(), turn=turn)
    state = _State(readings=[side], calls=[])
    state.finished.add("c1")
    place = GivesFirst(SOLID, "core", "along", "standing", 0.8, "one", DEEP, solid=True)
    said, make = _proposals(StudyLoop(chat=Script()), part, state,
                            _Target("modifier at deep", "modifier", 0.8, (place,)))[0]
    assert said.startswith("c1 with a cylinder 5 mm in radius round (40, 10, 5), infill 25")
    made = make("c2")
    (region,) = made.regions
    assert made.turn == turn and region.shape.axis == (0.0, 1.0, 0.0)  # type: ignore[union-attr]
    assert region.contains(DEEP)
