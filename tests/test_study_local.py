"""Specification for a settings study whose defaults pass without the margin
(mqucifer/print-shop#469): the study starts from them and reads the defaults plus a region at
each place that keeps them from the margin first, combines regions where each gives its own place
the margin, tries whole-part changes only where no region gives it, and the review's README shows
the defaults plus regions first, the whole part changed as the alternative.

The Sponsor, 2026-12-02: "What I was kind of expecting is that - because the print generally
passed based on defaults that it would only recommend some locations for modifiers with
different infill".

Every reading here is made up: the bar of `test_slice_regions.py`, a fake Orca
(`test_study_strategy.slicing`) and a fake as-printed `load` (`test_study_strategy.Loading`),
where a region holding a place reads that place by its own settings. Every model is scripted.
Nothing reaches Orca, the bench, LiteLLM, a printer, a ledger or the real `~/print-shop`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from print_shop.bench.assembly import MATERIALS
from print_shop.bench.printed import Region, Settings
from print_shop.ingest.orientation import AXIS_ALIGNED, read_part
from print_shop.study import review
from print_shop.study.candidate import DEFAULTS, Candidate, Shaper
from print_shop.study.loop import StudyLoop, StudyPart, StudyResult, run
from print_shop.study.reading import Case, CaseRead, Figure, Reading, Sliced
from print_shop.study.strategy import (
    GivesFirst,
    Strategy,
    fixes,
    has_margin,
    limiting,
    on_defaults,
    thin,
)
from print_shop.study.table import as_plain, table
from tests.sliced_fixtures import project_file, write_gcode
from tests.test_slice_regions import _assembly, bar
from tests.test_study_strategy import CASES, CORE_AT, OWN, SKIN_AT, Loading, Script, slicing

STUDY = "study-20261202T000000Z-local"


@pytest.fixture
def part(tmp_path: Path) -> StudyPart:
    stl = bar(tmp_path)
    shaper = Shaper(read_part(stl), tmp_path / "meshes", None, _assembly(tmp_path), "bar")
    return StudyPart(
        name="bar", stl=stl, turn=AXIS_ALIGNED[0], cases=CASES, shaper=shaper,
        slicing=slicing([]), loading=lambda *a: {}, defaults=OWN, material=MATERIALS["petg"],
        workdir=tmp_path / "study" / "candidates", filament="PETG")


class Local(Loading):
    """`Loading`, where a region holding a case's worst point reads it by its own settings: the
    skin there over the region's walls, the core over its infill, as a stronger region there
    would. Elsewhere the part's own settings read as before."""

    def __call__(self, candidate: Candidate, sliced: Sliced, case: Case,
                 out: Path) -> dict[str, Any]:
        record = super().__call__(candidate, sliced, case, out)
        k = CASES.index(case)
        bar = record["numbers"]["parts"]["bar"]
        for region in candidate.regions:
            if region.settings.walls and region.contains(SKIN_AT[k]):
                bar["across_layers_pct"] = self.skin / float(region.settings.walls)
            if region.settings.infill and region.contains(CORE_AT[k]):
                for core in bar["cores"]:
                    core["across_layers_pct"] = self.core / float(region.settings.infill)
        over = bar["across_layers_pct"] > 1.0 or any(
            c["across_layers_pct"] > 1.0 for c in bar["cores"])
        record["verdict"] = "FAIL" if over else "OK"
        return record


def _with(part: StudyPart, regions_read: bool = True, **kwargs: float) -> Loading:
    """`load` made up, a region read by its own settings where `regions_read`, else as the
    part; and an Orca whose project and G-code are where Orca leaves them."""
    loading = (Local if regions_read else Loading)(part, **kwargs)  # type: ignore[arg-type]
    sliced = slicing([])

    def orca(candidate: Candidate, out: Path) -> Sliced:
        found = sliced(candidate, out)
        found.project = project_file(out, "regions.3mf" if candidate.regions else "part.3mf")
        found.gcode = write_gcode(out / ("with" if candidate.regions else "without"),
                                  "plate_1.gcode")
        return found

    part.slicing, part.loading = orca, loading
    return loading


def _named(result: StudyResult, name: str) -> Reading:
    return next(r for r in result.readings if r.candidate.name == name)


def _refused(result: StudyResult) -> list[str]:
    return [c.result for c in result.calls if c.result.startswith("refused")]


def _read(loading: Loading) -> set[str]:
    return {name for name, _ in loading.seen}


def _put_out(result: StudyResult, part: StudyPart, tmp_path: Path) -> str:
    """The study written and put out for review: its README."""
    study = part.workdir.parent
    (study / "study.json").write_text(json.dumps(as_plain(result, "bar")))
    (study / "study.md").write_text(table(result, "bar", [c.name for c in CASES], study))
    folder = review.put_out(study, STUDY, lambda _line: None, tmp_path / "review")
    return (folder / review.README).read_text()


# --------------------------------------------------------------------------
# One hot place: the defaults plus a region there
# --------------------------------------------------------------------------


def test_defaults_passing_with_one_hot_place_get_a_region_there_lighter_than_a_whole_part(
    part: StudyPart, tmp_path: Path,
) -> None:
    """The defaults' core is at 90% of its limit at one place under both cases: they pass,
    thin. Before the model's first turn the study queues the defaults plus a region there,
    their own pattern at 25%, a density its tests check; it gives the margin. The model reads
    the whole part's infill at 25% too, which passes with the margin but is heavier, so the rule
    recommends the defaults plus the region, the study tries no whole-part change of its own,
    and the README shows the defaults plus regions first, the whole part as the alternative."""
    loading = _with(part, skin=0.6, core=13.5)
    script = Script(
        ("read", {"reason": "the whole part's core, fewer walls",
                  "walls": 1, "infill": 25}),
        ("wait", {}), ("wait", {}),
        ("recommend", {"recommended": "c1", "reason": "the defaults plus a region where it's hot"}))
    result = run(StudyLoop(chat=script), part)
    base, c1, c2 = (_named(result, n) for n in (DEFAULTS, "c1", "c2"))
    assert base.passes and thin(base)
    # The study's own, read first, on the defaults.
    assert c1.candidate.why.startswith("the study's own, read first as the defaults pass without "
                                       "the margin: the defaults plus a region at (40, 10, 5), "
                                       "denser")
    assert on_defaults(c1.candidate, OWN, part.turn)
    (region,) = c1.candidate.regions
    assert region.contains(CORE_AT[0]) and region.contains(CORE_AT[1])
    assert region.settings.infill == 25.0 and region.settings.pattern is None
    assert c1.passes and has_margin(c1) and "c1" in _read(loading)
    # The whole part changed passes with the margin too, but heavier.
    assert not on_defaults(c2.candidate, OWN, part.turn) and c2.passes and has_margin(c2)
    assert c1.sliced is not None and c2.sliced is not None
    assert c1.sliced.grams is not None and c2.sliced.grams is not None
    assert c1.sliced.grams < c2.sliced.grams
    assert result.recommended == "c1" and not _refused(result)
    assert not any("on the whole part" in r.candidate.why for r in result.readings)
    choice = result.choice
    assert choice["chosen"] == "c1"
    assert choice["local"]["name"] == "c1" and choice["whole"]["name"] == "c2"
    assert choice["defaults"]["grams"] == base.sliced.grams  # type: ignore[union-attr]
    assert "c1 gives the margin, so the study tried no whole-part change of its own" in \
        choice["tried"]
    readme = _put_out(result, part, tmp_path)
    local, whole = readme.index("### Defaults + regions"), readme.index(
        "### The alternative: the whole part changed")
    assert readme.index("## The choice") < local < whole < readme.index("| the lightest")
    first = readme[local:whole]
    # Sized to the bar's section there, its whole width and depth, and along it 20 mm, its
    # larger chord, either side, up to the hole (mqucifer/print-shop#481).
    assert "**c1** (the profile's own; region study-1: from (22.5, -0.5, -0.5) to (60, 20.5, " \
        "10.5)" in first
    assert "25% infill) (recommended): 20.5 g" in first and "against the defaults' 20 g" in first
    assert "- region study-1, 25% infill: at (40, 10, 5), its core (its infill) at 90% of its " \
        "limit in defaults under standing\n" in first
    assert "**c2** (1 walls, 25% infill): 22 g" in readme[whole:]
    assert "What was tried, and why: The defaults pass without the 20% margin the rule counts" \
        in readme


# --------------------------------------------------------------------------
# No region gives the margin: the whole part, as before
# --------------------------------------------------------------------------


def test_where_no_region_gives_the_margin_the_study_goes_on_to_the_whole_part(
    part: StudyPart, tmp_path: Path,
) -> None:
    """The same part, where a region at the hot place reads as the part round it, as a core
    that gives as a whole would: the defaults plus 25% there, then plus gyroid at 40%, a stronger
    pattern its tests check, are each read and stay thin; only then does the study build the
    whole part's infill at 25%, which gives the margin and is recommended, and the README says
    which was tried and why."""
    loading = _with(part, regions_read=False, skin=0.6, core=13.5)
    script = Script(
        ("wait", {}),
        ("recommend", {"recommended": DEFAULTS, "reason": "the lightest"}),
        ("wait", {}),
        ("recommend", {"recommended": DEFAULTS, "reason": "the lightest"}),
        ("wait", {}),
        ("recommend", {"recommended": DEFAULTS, "reason": "the lightest"}),
        ("recommend", {"recommended": "c3", "reason": "the rule's"}))
    result = run(StudyLoop(least_own=1, chat=script), part)
    pattern, whole, rule = _refused(result)
    c1, c2, c3 = (_named(result, n) for n in ("c1", "c2", "c3"))
    (dense,) = c1.candidate.regions
    (stronger,) = c2.candidate.regions
    assert dense.settings.infill == 25.0 and dense.settings.pattern is None
    assert stronger.settings.pattern == "gyroid" and stronger.settings.infill == 40.0
    assert "c2, the defaults plus a region at (40, 10, 5), a stronger pattern" in pattern
    assert all(on_defaults(r.candidate, OWN, part.turn) and r.passes and thin(r)
               for r in (c1, c2))
    # Only once no region gave the margin: the whole part's infill.
    assert "c3, a candidate stronger than defaults, the lightest pass" in whole
    assert not on_defaults(c3.candidate, OWN, part.turn)
    assert c3.candidate.settings.over(OWN).infill == 25.0 and "on the whole part" in \
        c3.candidate.why
    assert {"c1", "c2", "c3"} <= _read(loading) and c3.passes and has_margin(c3)
    assert rule.startswith("refused: the recommendation is the lightest pass with a margin of at "
                           "least 20%") and "that's c3" in rule
    assert result.recommended == "c3"
    assert "None gave the margin, so the study tried the whole part's settings: c3" in \
        result.choice["tried"]
    readme = _put_out(result, part, tmp_path)
    assert "### Defaults + regions" in readme and "under the 20% asked" in readme
    assert "**c3** (25% infill) (recommended)" in readme
    assert "None gave the margin, so the study tried the whole part's settings: c3" in readme


# --------------------------------------------------------------------------
# Two places: each a region, then both together
# --------------------------------------------------------------------------


def test_regions_at_two_places_combine_into_the_lightest_pass_with_the_margin(
    part: StudyPart, tmp_path: Path,
) -> None:
    """The defaults' skin is at 90% under each case, at two places 41 mm apart. The study reads
    the defaults plus walls at each, each giving its own place the margin but not the other's;
    then both regions together, which gives each case the margin and is recommended: lighter
    than any whole-part change, which the study never tries."""
    _with(part, skin=1.8, core=6.0)
    script = Script(
        ("wait", {}), ("wait", {}),
        ("recommend", {"recommended": "c1", "reason": "it passes"}),
        ("wait", {}),
        ("recommend", {"recommended": "c3", "reason": "both places"}))
    result = run(StudyLoop(least_own=1, chat=script), part)
    (combined,) = _refused(result)
    assert "c3, the defaults plus the regions that each gave their place the margin, together: " \
        "c1, c2's" in combined
    c1, c2, c3 = (_named(result, n) for n in ("c1", "c2", "c3"))
    (under,) = c1.candidate.regions
    (over,) = c2.candidate.regions
    assert under.contains(SKIN_AT[0]) and over.contains(SKIN_AT[1])
    assert under.settings.walls == over.settings.walls == 4
    for one in (c1, c2):
        assert one.passes and thin(one) and not has_margin(one)
    assert {r.name for r in c3.candidate.regions} == {under.name, over.name}
    assert on_defaults(c3.candidate, OWN, part.turn) and c3.passes and has_margin(c3)
    assert result.recommended == "c3" and result.strength_reads == 4
    assert not any(not on_defaults(r.candidate, OWN, part.turn) for r in result.readings[1:])
    readme = _put_out(result, part, tmp_path)
    first = readme[readme.index("### Defaults + regions"):readme.index("### The alternative")]
    assert "**c3** (the profile's own; region study-1" in first and "(recommended)" in first
    assert "at (45, 10, 0), its skin (walls or shells) at 90%" in first
    assert "at (5, 10, 10), its skin (walls or shells) at 90%" in first
    assert "None was read that passes." in readme


# --------------------------------------------------------------------------
# The places, and the targeting rule held
# --------------------------------------------------------------------------


def _figure(share: float, at: tuple[float, float, float], unchecked: bool = False,
            kind: str = "core") -> Figure:
    return Figure("its core" if kind == "core" else "its skin", share, 1.0, "%", share, at,
                  infill=kind == "core", unchecked=unchecked, kind=kind, across=True,
                  cell="the part" if kind == "core" else "", name="bar")


def _reading(*cases: tuple[str, list[Figure]]) -> Reading:
    reading = Reading(Candidate(DEFAULTS, Settings()), Sliced(1200, 20.0, OWN, {}))
    reading.cases = [CaseRead(case, "OK", "", figures) for case, figures in cases]
    return reading


def test_the_places_are_each_cases_worst_without_the_margin_once_each() -> None:
    """Each case's worst, where it's over 80% of its limit or below its tests' densities, at its
    point: one under two cases is one place, the more loaded; a case with the margin has none;
    and a pass gives a place the margin where no figure at it lacks it."""
    found = limiting(_reading(
        ("standing", [_figure(0.9, (40.0, 10.0, 5.0)),
                      _figure(0.3, (45.0, 10.0, 0.0), kind="skin")]),
        ("lifted", [_figure(0.85, (41.0, 10.0, 5.0))]),
        ("hung", [_figure(0.5, (5.0, 10.0, 10.0), unchecked=True)]),
        ("rested", [_figure(0.5, (70.0, 10.0, 5.0))])), main="bar")
    assert [(p.case, p.at, p.regional) for p in found] == [
        ("standing", (40.0, 10.0, 5.0), True), ("hung", (5.0, 10.0, 10.0), True)]
    first = found[0]
    assert fixes(_reading(("standing", [_figure(0.5, (40.0, 10.0, 5.0)),
                                        _figure(0.9, (5.0, 10.0, 10.0))])), first, main="bar")
    assert not fixes(_reading(("standing", [_figure(0.85, (44.0, 10.0, 5.0))])), first,
                     main="bar")
    assert not fixes(_reading(("standing", [_figure(0.5, (40.0, 10.0, 5.0), unchecked=True)])),
                     first, main="bar")


def test_a_local_place_lets_a_region_there_through_and_nothing_else(part: StudyPart) -> None:
    """A place that keeps the defaults from the margin is targeted by a region there alone: the
    whole part's walls, a turn, or a region elsewhere are refused as before, so the targeting
    rule is no wider."""
    place = GivesFirst(DEFAULTS, "skin", "across", "lifted", 0.9, "unsure", SKIN_AT[1],
                       regional=True)
    assert place.region and not place.whole and not place.turned

    def holds(region: Region, point: tuple[float, float, float]) -> bool:
        return region.contains(point)

    def with_box(at: tuple[float, float, float]) -> Candidate:
        return part.shaper.candidate("c1", {"reason": "x", "regions": [{"cylinder": {
            "at": [at[0], at[1], min(at[2], 6.0)], "axis": "z", "radius": 4.0, "length": 4.0},
            "walls": 3}]})

    strategy = Strategy()
    said = strategy.check(with_box(SKIN_AT[1]), OWN, part.turn, [place], holds, True)
    assert said.startswith("region region-1: 3 walls strengthens its skin (walls or shells) at "
                           "(5, 10, 10), where it gives first in defaults under lifted")
    for refused in (Candidate("c1", Settings(walls=4)), with_box(SKIN_AT[0]),
                    Candidate("c1", Settings(), turn=AXIS_ALIGNED[2])):
        with pytest.raises(ValueError, match="would strengthen what doesn't give first"):
            strategy.check(refused, OWN, part.turn, [place], holds, True)


# --------------------------------------------------------------------------
# The budget, planned: a read kept for the whole part (the review of mqucifer/print-shop#470)
# --------------------------------------------------------------------------


#: Three cases, each whose worst is the core at a place of its own along the bar.
THREE = (Case("left", ("--weight", "10", "--at", "10,10,10")),
         Case("middle", ("--weight", "10", "--at", "40,10,10")),
         Case("right", ("--weight", "10", "--at", "70,10,10")))
THREE_AT = {"left": (10.0, 10.0, 5.0), "middle": (40.0, 10.0, 5.0), "right": (70.0, 10.0, 5.0)}


class Cores(Loading):
    """`load`, made up, under `THREE`: each case's core at its own place, at `core` over the
    part's infill, a region there read as the part round it; its skin far under its limit."""

    def __call__(self, candidate: Candidate, sliced: Sliced, case: Case,
                 out: Path) -> dict[str, Any]:
        self.seen.append((candidate.name, case.name))
        s = sliced.settings
        share = self.core / float(s.infill or 1)
        return {"verdict": "FAIL" if share > 1.0 else "OK", "why": "made up", "numbers": {
            "parts": {"bar": {
                "printed": True, "across_layers_pct": 0.3, "across_limit_pct": 1.0,
                "across_at": self.placed(SKIN_AT[0]),
                "cores": [{"cell": "the part", "across_layers_pct": share,
                           "across_limit_pct": 1.0,
                           "across_at": self.placed(THREE_AT[case.name])}]}}}}


def _three(part: StudyPart) -> Cores:
    part.cases = THREE
    loading = Cores(part, skin=0.6, core=13.5)
    part.slicing, part.loading = slicing([]), loading
    return loading


def test_regions_at_three_places_leave_a_read_for_the_whole_part(part: StudyPart) -> None:
    """Three core places, none of which a region gives the margin. The budget keeps a read for
    the regions together and one for the whole part, so the study reads a region at each place,
    then, as none gives the margin, the whole part's infill, which does and is recommended; the
    read left once the whole part is tried goes to a stronger pattern at the most loaded place.
    Before the plan, the regions took every read and the thin defaults were recommended."""
    loading = _three(part)
    script = Script(
        ("wait", {}), ("wait", {}), ("wait", {}),
        ("recommend", {"recommended": DEFAULTS, "reason": "the lightest"}),
        ("wait", {}), ("wait", {}),
        ("recommend", {"recommended": "c4", "reason": "the margin"}))
    result = run(StudyLoop(least_own=1, chat=script), part)
    (own,) = _refused(result)
    regions = [_named(result, n).candidate.regions for n in ("c1", "c2", "c3")]
    assert [r.contains(THREE_AT[case]) for (r,), case in zip(regions, THREE_AT, strict=True)] \
        == [True, True, True], "a first region at every place, before any stronger pattern"
    assert "c4, a candidate stronger than defaults, the lightest pass" in own
    c4 = _named(result, "c4")
    assert not on_defaults(c4.candidate, OWN, part.turn) and c4.passes and has_margin(c4)
    assert "c5, the defaults plus a region at (10, 10, 5), a stronger pattern" in own
    (gyroid,) = _named(result, "c5").candidate.regions
    assert gyroid.settings.pattern == "gyroid"
    assert result.strength_reads == 6 and _read(loading) >= {"c1", "c2", "c3", "c4", "c5"}
    assert result.recommended == "c4"


def test_a_place_the_budget_holds_no_read_for_is_said(part: StudyPart) -> None:
    """A budget of 4: the defaults', one region, and the two kept. The other places' regions
    aren't read before the whole part is; once it is, the read it kept goes to the next place,
    and the last place is said, not tried."""
    _three(part)
    script = Script(
        ("wait", {}),
        ("recommend", {"recommended": DEFAULTS, "reason": "the lightest"}),
        ("wait", {}), ("wait", {}),
        ("recommend", {"recommended": "c2", "reason": "the margin"}))
    result = run(StudyLoop(strategy=Strategy(most_reads=4), least_own=1, chat=script), part)
    assert result.strength_reads == 4 and result.recommended == "c2"
    assert len(_named(result, "c1").candidate.regions) == 1
    assert not on_defaults(_named(result, "c2").candidate, OWN, part.turn)
    (middle,) = _named(result, "c3").candidate.regions
    assert middle.contains(THREE_AT["middle"])
    (held,) = [line for line in result.untried if line.startswith("the defaults plus a region")
               and "denser" in line]
    assert "(70, 10, 5)" in held and held.endswith("its budget was spent first")
    assert "Not tried, as the budget was spent first: the defaults plus a region at" in \
        result.choice["tried"]


def test_a_lighter_whole_part_read_by_the_model_leaves_the_kept_read_for_the_whole_part(
    part: StudyPart,
) -> None:
    """The model reads one wall first, lighter than the defaults and thin too: a whole-part
    change, but not the stronger one the budget keeps a read for. So the regions at the three
    places don't spend that read, and once none gives the margin the study builds its own
    whole-part candidate, stronger than the thin lightest pass, which gives the margin and is
    recommended (the review of mqucifer/print-shop#470)."""
    _three(part)
    script = Script(
        ("read", {"reason": "lighter", "walls": 1}),
        ("wait", {}), ("wait", {}), ("wait", {}), ("wait", {}),
        ("recommend", {"recommended": DEFAULTS, "reason": "the lightest"}),
        ("wait", {}), ("wait", {}),
        ("recommend", {"recommended": "c5", "reason": "the margin"}))
    result = run(StudyLoop(chat=script), part)
    c4, c5 = _named(result, "c4"), _named(result, "c5")
    assert c4.candidate.settings.walls == 1 and c4.passes and thin(c4)
    (own,) = _refused(result)
    assert "c5, a candidate stronger than c4, the lightest pass" in own
    assert not on_defaults(c5.candidate, OWN, part.turn) and "on the whole part" in \
        c5.candidate.why
    assert c5.passes and has_margin(c5) and result.recommended == "c5"
    assert "None gave the margin, so the study tried the whole part's settings: c5" in \
        result.choice["tried"]


# --------------------------------------------------------------------------
# Provisional figures count on the defaults plus regions (mqucifer/print-shop#473)
# --------------------------------------------------------------------------


#: Where the part's own core is read elsewhere, far from the hot place.
ELSEWHERE = (70.0, 10.0, 5.0)


class ProvisionalLocal(Local):
    """`Local`, where each core says what it rests on as `load` says it (`infill.standing`): the
    hot place's by the region's infill where one holds it, else the part's; and the part's own
    core elsewhere, at 60% of its limit at 15%, by the part's, its rectilinear at 15% a
    provisional row below its tests."""

    def __call__(self, candidate: Candidate, sliced: Sliced, case: Case,
                 out: Path) -> dict[str, Any]:
        from print_shop.bench import infill

        record = super().__call__(candidate, sliced, case, out)
        k = CASES.index(case)
        s = sliced.settings
        pattern, own = str(s.pattern), float(s.infill or 0)
        held = next((r for r in candidate.regions
                     if r.settings.infill and r.contains(CORE_AT[k])), None)
        hot = infill.standing(pattern, float(held.settings.infill) if held is not None
                              and held.settings.infill is not None else own)
        bar = record["numbers"]["parts"]["bar"]
        for core in bar["cores"]:
            core["unchecked"], core["provisional"] = hot == "unchecked", hot == "provisional"
        stands = infill.standing(pattern, own)
        bar["cores"].append({"cell": "the part", "across_layers_pct": 9.0 / own,
                             "across_limit_pct": 1.0, "across_at": self.placed(ELSEWHERE),
                             "unchecked": stands == "unchecked",
                             "provisional": stands == "provisional"})
        return record


def test_15_percent_defaults_plus_a_region_are_recommended_on_a_provisional_margin(
    part: StudyPart, tmp_path: Path,
) -> None:
    """The defaults at 15% rectilinear pass with their core at 90% of its limit at one place,
    thin, and at 60% elsewhere, each on the provisional row below the tests. The study's region
    at the hot place, its own pattern at 25%, a density the tests check, takes it to 54%; the
    part's own core elsewhere, 60% and provisional, is then its worst, a margin of 40% that
    counts. So the defaults plus that region are recommended, and the README's "Defaults +
    regions" says the margin is provisional."""
    _with(part, skin=0.6, core=13.5)
    loading = ProvisionalLocal(part, skin=0.6, core=13.5)
    part.loading = loading
    result = run(StudyLoop(least_own=1, chat=Script(
        ("wait", {}),
        ("recommend", {"recommended": "c1", "reason": "the defaults plus a region"}))), part)
    base, c1 = _named(result, DEFAULTS), _named(result, "c1")
    assert base.passes and thin(base) and base.worst is not None and base.worst.provisional
    assert [(p.at, p.case) for p in result_places(result)] == [(CORE_AT[0], "standing")]
    assert on_defaults(c1.candidate, OWN, part.turn)
    (region,) = c1.candidate.regions
    assert region.settings.infill == 25.0
    assert c1.worst is not None and c1.worst.provisional and not c1.worst.unchecked
    assert c1.worst.share == pytest.approx(0.6) and has_margin(c1)
    assert result.recommended == "c1" and not _refused(result)
    assert result.choice["local"]["name"] == "c1" and result.choice["local"]["provisional"]
    readme = _put_out(result, part, tmp_path)
    first = readme[readme.index("### Defaults + regions"):readme.index("### The alternative")]
    assert "(recommended)" in first and "**c1**" in first
    assert "its margin 40%, provisional: extrapolated below the published tests, counted" in first
    assert "[infill model, provisional: extrapolated below the published tests" in first


def result_places(result: StudyResult) -> list[GivesFirst]:
    """The places a study's regions went to first, from what gave first, as `GivesFirst`."""
    return [GivesFirst(g["of"], g["what"], g["way"], g["case"], g["share"] or 0.0, g["place"],
                       tuple(g["at"]) if g["at"] else None, regional=True)
            for g in result.gives_first if g.get("regional")]
