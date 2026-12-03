"""Specification for a settings study that explores before it ends (mqucifer/print-shop#433): a
thin margin leads to a stronger read at what gives first, though it's heavier; each place the
solid pass found at `MODIFIER_AT` of its limit or more gets a modifier read, the model's or the
study's own; the study doesn't end with reads left in its budget and a target open; and the
review shows the lightest pass and the pass with the most margin side by side, recommending by
the rule. And (mqucifer/print-shop#440): under a thin margin every candidate stronger where the
thin pass gives first is read, not only the first to take it, while a wide margin drops it as
before; the reads go by the model's rank, then the lightest, where the budget can't take every
candidate; and the study's own infill region is deep enough, or asks walls.

Every reading here is made up: the bar of `test_slice_regions.py`, a fake Orca
(`test_study_strategy.slicing`), a fake as-printed `load` (`test_study_strategy.Loading`) and a
fake solid one (`test_study_solid.SolidLoad`). Every model is scripted. Nothing reaches Orca,
the bench, LiteLLM, a printer, a ledger or the real `~/print-shop`.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from print_shop.bench import infill
from print_shop.bench.assembly import MATERIALS
from print_shop.bench.printed import Settings
from print_shop.ingest.orientation import AXIS_ALIGNED, read_part
from print_shop.study import review
from print_shop.study.candidate import DEFAULTS, Candidate, Shaper
from print_shop.study.limits import Limits
from print_shop.study.loop import StudyLoop, StudyPart, StudyResult, run
from print_shop.study.reading import Case, CaseRead, Figure, Reading, Sliced
from print_shop.study.strategy import (
    MODIFIER_AT,
    THIN_MARGIN,
    Strategy,
    choose,
    has_margin,
    thin,
)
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


def test_the_studys_own_modifier_spans_the_section_through_its_place(part: StudyPart) -> None:
    """mqucifer/print-shop#481: a region smaller than load's mesh can't be read, and a small
    dense patch barely stiffens a bent section, so the study's own region at a deep place is a
    box across the bar's whole section there, 20 by 10 mm, and along the bar, the way it runs,
    20 mm, its larger chord, either side, up to the bar's hole; in the pose it builds on, the
    lightest pass's on its side, its box in the part's own axes all the same."""
    from print_shop.slicer.regions import Pose
    from print_shop.study.loop import SECTION_PAST_MM, _proposals, _State, _Target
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
    assert said.startswith("c1 with a box across the section through (40, 10, 5), 20 mm along y "
                           "by 10 along z, and 20 mm either side along x, the way the part runs, "
                           "within it, infill 25"), said
    made = make("c2")
    (region,) = made.regions
    assert made.turn == turn and region.contains(DEEP)
    low, high = region.shape  # type: ignore[misc]
    past = SECTION_PAST_MM
    # Its whole width and depth, and from the hole's edge at 23 mm to 20 mm past the place.
    assert low == pytest.approx((23 - past, -past, -past))
    assert high == pytest.approx((60, 20 + past, 10 + past))


# --------------------------------------------------------------------------
# Under a thin margin, every stronger candidate is read; the study's own regions are deep
# enough; and the reads go by rank, then the lightest (mqucifer/print-shop#440)
# --------------------------------------------------------------------------


def _thin_core(strategy: Strategy | None = None) -> StudyLoop:
    """The defaults' core at 90% of its limit. c1 asks it denser at 16%; then c2 asks grid at
    20%, heavier and slower than the defaults, a pass, and targets the core that gives first in
    them."""
    return StudyLoop(strategy=strategy or Strategy(), least_own=1, chat=Script(
        ("read", {"why": "denser", "settings": {"infill": 16}}), ("wait", {}),
        ("read", {"why": "across the layers, grid", "settings": {"pattern": "grid",
                                                                 "infill": 20}}),
        ("wait", {}),
        ("recommend", {"candidate": "c2", "reason": "the margin"}),
        ("recommend", {"candidate": DEFAULTS, "reason": "the lightest"})))


def test_under_a_thin_margin_a_heavier_grid_at_the_core_is_read_after_another_took_it(
    part: StudyPart,
) -> None:
    """mqucifer/print-shop#440: a real part's study read one stronger candidate, then dropped
    the model's grid candidates at its core as heavier and slower than the defaults, a pass.
    Here the defaults' core is thin at one place, so the study reads the defaults plus a region
    there first, c1 (mqucifer/print-shop#469), which this made-up `load` reads as the part
    round it, thin. The model's c2, denser at 16%, is read and thin too; c3, grid at 20%, is read
    though it's heavier than the defaults, whose margin is thin; and once the study's stronger
    pattern there, c4, is read thin as well, c3's margin is what the rule recommends."""
    loading = _with(part, skin=0.6, core=13.5)
    result = run(StudyLoop(least_own=1, chat=Script(
        ("read", {"why": "denser", "settings": {"infill": 16}}), ("wait", {}),
        ("read", {"why": "across the layers, grid", "settings": {"pattern": "grid",
                                                                 "infill": 20}}),
        ("wait", {}), ("wait", {}),
        ("recommend", {"candidate": "c3", "reason": "the margin"}),
        ("wait", {}),
        ("recommend", {"candidate": "c3", "reason": "the margin"}))), part)
    base, c1, c2, c3, c4 = (_named(result, n) for n in (DEFAULTS, "c1", "c2", "c3", "c4"))
    assert thin(base) and base.passes
    assert c1.candidate.why.startswith("the study's own, read first") and thin(c1)
    assert c4.candidate.why.startswith("the study's own") and thin(c4)
    assert c2.passes and thin(c2) and "c2" in _read(loading)
    assert c3.candidate.explores == "", "no target open: it's read as stronger than a thin pass"
    heavier, lighter = c3.sliced, base.sliced
    assert heavier is not None and lighter is not None
    assert heavier.grams is not None and lighter.grams is not None
    assert heavier.time_s is not None and lighter.time_s is not None
    assert heavier.grams > lighter.grams and heavier.time_s > lighter.time_s
    assert not c3.skipped and "c3" in _read(loading), "read though it's heavier"
    assert c3.passes and not thin(c3)
    queued = next(c.result for c in result.calls if c.result.startswith("queued c3"))
    assert "it's stronger than defaults, the lightest pass, its worst at 90% of its limit, " \
        "where it gives first: infill 15 to 20; pattern rectilinear to grid, so it's read " \
        "though it's heavier than a pass without the margin" in queued
    assert result.recommended == "c3"


def test_with_a_wide_margin_the_same_grid_is_dropped_as_before(part: StudyPart) -> None:
    """The same study where the defaults' margin isn't thin (`thin_margin` 5%): c1, no lighter
    than the defaults, a pass, is refused as settled before it's sliced, and c2, grid at 20%,
    heavier and slower than the defaults, is sliced and dropped without a strength read."""
    loading = _with(part, skin=0.6, core=13.5)
    result = run(_thin_core(Strategy(thin_margin=0.05)), part)
    settled = _refused(result)[0]
    assert settled.startswith("refused: not read, as it's settled by defaults: it's no lighter")
    grid = _named(result, "c1")
    assert grid.candidate.settings.pattern == "grid", "16% refused, the grid is the first queued"
    assert grid.skipped.startswith("heavier and slower than defaults, which passes")
    assert _read(loading) == {DEFAULTS}
    assert result.recommended == DEFAULTS


def test_under_a_thin_margin_a_pass_with_the_margin_still_drops_a_heavier_one(
    part: StudyPart,
) -> None:
    """Grid at 20%, c2, passes with the margin (c1 is the study's own region at the thin core,
    mqucifer/print-shop#469). After it, stronger at the core than the thin defaults too: grid at
    30%, no lighter than it, is settled by it before it's sliced; and grid at 30% at another
    angle, which it doesn't settle, is heavier and slower than it, so dropped. The rule would
    recommend the 20% first."""
    loading = _with(part, skin=0.6, core=13.5)
    result = run(StudyLoop(least_own=1, chat=Script(
        ("read", {"why": "grid", "settings": {"pattern": "grid", "infill": 20}}), ("wait", {}),
        ("wait", {}),
        ("read", {"why": "grid, denser", "settings": {"pattern": "grid", "infill": 30}}),
        ("read", {"why": "grid, denser, turned", "settings": {
            "pattern": "grid", "infill": 30, "infill_angle": 0}}),
        ("wait", {}),
        ("recommend", {"candidate": "c2", "reason": "the margin"}),
        ("wait", {}),
        ("recommend", {"candidate": "c2", "reason": "the margin"}))), part)
    settled, own = _refused(result)
    assert settled.startswith("refused: not read, as it's settled by c2: it's no lighter than "
                              "c2 on any setting, and c2 passes")
    assert own.startswith("refused: the study isn't done") and "a stronger pattern" in own
    c2, c3 = _named(result, "c2"), _named(result, "c3")
    assert c2.passes and not thin(c2)
    assert c3.candidate.settings.infill_angle == 0
    assert c3.skipped.startswith("heavier and slower than c2, which passes")
    assert "c3" not in _read(loading)
    assert result.recommended == "c2"


def test_reads_go_by_the_models_rank_then_the_lightest_where_the_budget_cant_take_every_one(
    part: StudyPart,
) -> None:
    """A budget of 3: the defaults' and two more, for three candidates queued at once. Each is
    sliced. c2, ranked 1, is read though it's the heaviest; of the two unranked, c3, the
    lighter, is read and c1 isn't. c3 fails and c2's margin is thin, so the rule recommends the
    defaults."""
    loading = _with(part, skin=0.6, core=11.0)
    result = run(StudyLoop(strategy=Strategy(most_reads=3), chat=Script(
        ("read", {"why": "lighter", "settings": {"infill": 11}}),
        ("read", {"why": "a little lighter, most likely to keep the margin", "rank": 1,
                  "settings": {"infill": 13}}),
        ("read", {"why": "lightest", "settings": {"infill": 10}}),
        ("wait", {}), ("wait", {}), ("wait", {}),
        ("recommend", {"candidate": DEFAULTS, "reason": "the rule's"}))), part)
    c1, c2, c3 = (_named(result, n) for n in ("c1", "c2", "c3"))
    assert c2.candidate.rank == 1 and c1.candidate.rank is None
    assert all(r.sliced is not None for r in (c1, c2, c3)), "each is sliced"
    assert _read(loading) == {DEFAULTS, "c2", "c3"}
    assert "budget" in c1.skipped and not c1.passes
    assert c3.fails and c2.passes
    queued = next(c.result for c in result.calls if c.result.startswith("queued c3"))
    assert "the 2 strength reads left are fewer than the candidates queued (c1, c2, c3)" in queued
    assert result.strength_reads == 3 and result.recommended == DEFAULTS


def _wall(tmp_path: Path, thick: float) -> StudyPart:
    """A wall 80 mm long, `thick` across and 20 mm tall, standing on its end: made up."""
    import trimesh

    body = trimesh.creation.box((80.0, thick, 20.0))
    body.apply_translation((40.0, thick / 2, 10.0))
    folder = tmp_path / "wall"
    folder.mkdir(parents=True, exist_ok=True)
    stl = folder / "wall.stl"
    body.export(stl)
    shaper = Shaper(read_part(stl), folder / "meshes")
    return StudyPart(name="wall", stl=stl, turn=AXIS_ALIGNED[0], cases=CASES, shaper=shaper,
                     slicing=slicing([]), loading=lambda *a: {}, defaults=OWN,
                     material=MATERIALS["petg"], workdir=folder / "study" / "candidates")


@pytest.mark.parametrize("thick,asks", [(2.5, ("walls", 3.0)), (6.0, ("infill", 25.0))],
                         ids=["too-shallow-for-infill", "deep-enough"])
def test_the_studys_own_infill_region_is_deep_enough_or_asks_walls(
    tmp_path: Path, thick: float, asks: tuple[str, float],
) -> None:
    """The solid pass's core place in a wall `thick` across, deep: the study builds infill +10
    points there first. A region 2.5 mm across in the part is under the 3.43 mm infill of its
    own needs, the part's 2 walls on each face and 4 lines between (`regions.infill_depth`), as
    Orca 2.4.2 laid none through a slab 3 mm thick: so it isn't made, and the region asks the
    walls it holds, 3, more than the part's 2. In a wall 6 mm across, its infill is made."""
    from print_shop.slicer.regions import infill_depth
    from print_shop.study.loop import _proposals, _State, _Target
    from print_shop.study.solid import SOLID
    from print_shop.study.strategy import GivesFirst

    assert infill_depth(2, 0.45, 0.2) == 3.43
    part = _wall(tmp_path, thick)
    base = _figured(DEFAULTS, 20, [0.5])
    state = _State(readings=[base], calls=[])
    state.finished.add(DEFAULTS)
    place = GivesFirst(SOLID, "core", "along", "standing", 0.8, "one", (40.0, thick / 2, 10.0),
                       solid=True)
    made: list[Candidate] = []
    refused: list[str] = []
    for said, make in _proposals(StudyLoop(chat=Script()), part, state,
                                 _Target("modifier at core", "modifier", 0.8, (place,))):
        try:
            made.append(make(f"c{len(made) + 1}"))
        except ValueError as exc:
            refused.append(f"{said}: {exc}")
    first = made[0]
    (region,) = first.regions
    setting, value = asks
    assert getattr(region.settings, setting) == value
    other = "infill" if setting == "walls" else "walls"
    assert getattr(region.settings, other) is None
    if setting == "walls":
        (why,) = refused
        assert "infill 25" in why and "where infill of its own needs 3.43 mm: the part's 2 " \
            "walls on each face and 4 lines' width between them" in why
    else:
        assert not refused


class Unchecked(Loading):
    """`Loading`, where a core below 20% is said unchecked, as `load` says it of a pattern with no
    row below its tests, such as zigzag's (`infill.standing`): planted on the bar's rectilinear,
    which has rows from 10% (mqucifer/print-shop#473)."""

    def __call__(self, candidate: Candidate, sliced: Sliced, case: Case,
                 out: Path) -> dict[str, Any]:
        record = super().__call__(candidate, sliced, case, out)
        for core in record["numbers"]["parts"]["bar"]["cores"]:
            core["unchecked"] = float(sliced.settings.infill or 0) < 20
        return record


def test_a_wide_margin_no_test_checks_doesnt_drop_a_stronger_checked_candidate(
    part: StudyPart,
) -> None:
    """The defaults' core at 60% of its limit, a margin of 40%, but at 15%, below every test of
    rectilinear: the margin isn't counted (`strategy.has_margin`). The study's own regions at
    that core, c1 and c3 (mqucifer/print-shop#469), leave the part's own core round them at 15%,
    unchecked still. Grid at 20%, c2, heavier and slower than the defaults, is read, and its
    checked margin is what the rule recommends, not the defaults with no checked figure."""
    _with(part, skin=0.6, core=9.0)
    loading = Unchecked(part, skin=0.6, core=9.0)
    part.loading = loading
    result = run(StudyLoop(least_own=1, chat=Script(
        ("read", {"why": "checked", "settings": {"pattern": "grid", "infill": 20}}),
        ("wait", {}), ("wait", {}),
        ("recommend", {"candidate": DEFAULTS, "reason": "the lightest"}),
        ("wait", {}),
        ("recommend", {"candidate": DEFAULTS, "reason": "the lightest"}),
        ("recommend", {"candidate": "c2", "reason": "a checked margin"}))), part)
    base, c1, c2, c3 = (_named(result, n) for n in (DEFAULTS, "c1", "c2", "c3"))
    assert base.passes and not thin(base) and base.worst is not None and base.worst.unchecked
    for own in (c1, c3):
        assert own.passes and own.worst is not None and own.worst.unchecked
    queued = next(c.result for c in result.calls if c.result.startswith("queued c2"))
    assert "it's stronger than defaults, the lightest pass, its worst at 60% of its limit, " \
        "unchecked: below its tests' densities" in queued
    assert not c2.skipped and "c2" in _read(loading) and c2.passes
    assert result.recommended == "c2"


# --------------------------------------------------------------------------
# Provisional figures below the published tests count (mqucifer/print-shop#473)
# --------------------------------------------------------------------------


def _patterned(part: StudyPart) -> None:
    """The part's slicer, its `print` with its pattern, as Orca's has it, so the table can name
    each cell's."""
    orca = part.slicing

    def sliced(candidate: Candidate, out: Path) -> Sliced:
        found = orca(candidate, out)
        found.printed = {**found.printed, "pattern": found.settings.pattern}
        return found

    part.slicing = sliced


class Provisional(Modified):
    """`Modified`, where each core says what it rests on as `load` says it (`infill.standing`):
    the bar's rectilinear at 15%, below its tests, is in a provisional row."""

    def __call__(self, candidate: Candidate, sliced: Sliced, case: Case,
                 out: Path) -> dict[str, Any]:
        record = super().__call__(candidate, sliced, case, out)
        s = sliced.settings
        stands = infill.standing(str(s.pattern), float(s.infill or 0))
        for core in record["numbers"]["parts"]["bar"]["cores"]:
            core["unchecked"] = stands == "unchecked"
            core["provisional"] = stands == "provisional"
        return record


def test_a_15_percent_figure_is_provisional_and_its_margin_counts(
    part: StudyPart, tmp_path: Path,
) -> None:
    """The defaults at 15% rectilinear, their core at 60% of its limit: a margin of 40%, resting
    on a provisional row below the tests. It counts, so a heavier grid at 20% isn't read, the
    rule recommends the defaults, and "provisional" is said in its why, the table, study.md's
    choice and the README. The same part planted unchecked
    (`test_a_wide_margin_no_test_checks_doesnt_drop_a_stronger_checked_candidate`) can't."""
    _with(part, skin=0.6, core=9.0)
    _patterned(part)
    loading = Provisional(part, skin=0.6, core=9.0)
    part.loading = loading
    result = run(StudyLoop(least_own=1, chat=Script(
        ("read", {"why": "checked", "settings": {"pattern": "grid", "infill": 20}}),
        ("wait", {}),
        ("recommend", {"candidate": DEFAULTS, "reason": "the lightest, with margin"}))), part)
    base = _named(result, DEFAULTS)
    assert base.worst is not None and base.worst.provisional and not base.worst.unchecked
    assert has_margin(base) and not _refused(result)
    assert result.recommended == DEFAULTS
    assert result.choice["why"] == (
        "defaults is the lightest pass, its worst figure at 60% of its limit, provisional: "
        "extrapolated below the published tests, to be tuned by the home test bed, a margin of "
        "40%: at least the 20% the rule asks")
    (option,) = [o for o in result.choice["options"] if o["name"] == DEFAULTS]
    assert option["provisional"] and not option["unchecked"]
    study = part.workdir.parent
    plain = as_plain(result, "bar")
    (study / "study.json").write_text(json.dumps(plain))
    text = table(result, "bar", [c.name for c in CASES], study)
    (study / "study.md").write_text(text)
    rows = {line.split(" | ")[0]: line for line in text.splitlines()
            if line.startswith(("| c1", "| defaults"))}
    assert "60%† (a margin of 40%)" in rows["| defaults"] and "*" not in rows["| defaults"]
    assert _named(result, "c1").skipped, "heavier and slower than a pass with the margin"
    assert "**Provisional, below the densities the tests reach:** defaults (the part: " \
        "rectilinear at 15%" in text
    assert "and some are provisional, below the densities they reach" in text
    (lightest,) = [line for line in text.splitlines() if line.startswith("| the lightest")]
    assert "provisional: extrapolated below the published tests, counted" in lightest
    folder = review.put_out(study, STUDY, lambda _line: None, tmp_path / "review")
    readme = (folder / review.README).read_text()
    assert "## Recommended: defaults" in readme
    assert "[infill model, provisional: extrapolated below the published tests, to be tuned by " \
        "the home test bed]" in readme
    assert "the core's figures are provisional" in readme
    (lightest,) = [line for line in readme.splitlines() if line.startswith("| the lightest")]
    assert "provisional: extrapolated below the published tests, counted" in lightest


def test_the_defaults_plus_a_region_resting_on_a_provisional_figure_can_be_recommended(
    part: StudyPart,
) -> None:
    """The defaults' core at 90% of its limit at 15%, a thin margin. A region of 25% infill at
    its worst halves it: 45%, a margin of 55% still resting on the provisional row the part's
    15% is in, so it counts and the rule recommends the defaults plus that region, said
    provisional. The study's own region there is c1, read first as the defaults pass thin
    (mqucifer/print-shop#469); the model's like one, c2, ties it, so the rule takes c1."""
    _with(part, skin=0.6, core=13.5)
    _patterned(part)
    loading = Provisional(part, skin=0.6, core=13.5)
    part.loading = loading
    deep = {"at": [40.0, 10.0, 5.0], "axis": "z", "radius": 4.0, "length": 4.0}
    result = run(StudyLoop(least_own=1, chat=Script(
        ("read", {"why": "denser at the core's worst", "regions": [{"cylinder": deep,
                                                                    "infill": 25}]}),
        ("wait", {}), ("wait", {}),
        ("recommend", {"candidate": "c1", "reason": "the lightest with margin"}))), part)
    base, c1 = _named(result, DEFAULTS), _named(result, "c1")
    assert thin(base) and base.worst is not None and base.worst.provisional
    assert c1.candidate.why.startswith("the study's own, read first")
    assert c1.candidate.regions and c1.candidate.settings.over(OWN) == OWN
    assert c1.worst is not None and c1.worst.provisional and has_margin(c1)
    assert result.recommended == "c1"
    assert ("defaults is the lightest pass, its worst figure at 90% of its limit, provisional: "
            "extrapolated below the published tests, to be tuned by the home test bed, a margin "
            "under the 20% the rule asks; c1 is the lightest pass with at least that, its worst "
            "at 45%, provisional: extrapolated below the published tests") in result.choice["why"]


def test_a_provisional_figure_counts_where_an_unchecked_one_doesnt() -> None:
    """The rule alone: the lightest pass's 50% margin counts where it's provisional, not where
    it's unchecked."""
    rough = _figured("a", 20, [0.5])
    rough.cases[0].figures = [replace(f, provisional=True) for f in rough.cases[0].figures]
    checked = _figured("b", 24, [0.7])
    found = choose([checked, rough])
    assert found.chosen is rough
    assert ", provisional: extrapolated below the published tests" in found.why
    assert choose([checked, _figured("a", 20, [0.5], unchecked=True)]).chosen is checked
