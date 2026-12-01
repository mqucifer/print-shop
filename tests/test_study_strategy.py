"""Specification for a settings study's stated strategy, inside which its model proposes
(mqucifer/print-shop#384): slice first, read the defaults first and record what gives first and
where, target candidates at it, narrow by halving between a pass and a fail, never read what the
reads so far settle, reuse what's been read, and keep to a budget of strength reads.

Every reading here is made up: the bar of `test_slice_regions.py`, a fake Orca whose grams and
time grow with walls and infill, and a fake `load` whose skin gives as its walls are few and
whose core gives as its infill is thin, each at points placed in the assembly as the bar is.
Every model is scripted. Nothing reaches Orca, the bench, LiteLLM, a printer or a ledger but a
temporary one.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from print_shop.bench import host
from print_shop.bench.assembly import MATERIALS
from print_shop.bench.printed import Cylinder, Region, Settings
from print_shop.ingest.orientation import AXIS_ALIGNED, read_part
from print_shop.ledger import Ledger
from print_shop.study.candidate import DEFAULTS, Candidate, Shaper
from print_shop.study.known import LedgerKnown, MemoryKnown
from print_shop.study.loop import StudyLoop, StudyPart, StudyResult, run
from print_shop.study.reading import BenchLoad, Case, CaseRead, Figure, Reading, Sliced, figures
from print_shop.study.strategy import (
    LEAST_SAVING,
    GivesFirst,
    Strategy,
    gives_first,
)
from print_shop.study.table import as_plain, table
from tests.test_slice_regions import _assembly, bar

OWN = Settings(walls=2, line_width=0.45, top=5, bottom=3, infill=15.0, pattern="rectilinear",
               infill_angle=45.0, layer_height=0.2, up="+z")
CASES = (Case("standing", ("--weight", "20", "--at", "75,10,10")),
         Case("lifted", ("--lift", "post")))
#: Where each case's worst lies, in the bar's own axes: its skin's far apart and clear of its
#: joints, so spread; its core's at one place, mid-bar under both.
SKIN_AT = ((45.0, 10.0, 0.0), (5.0, 10.0, 10.0))
CORE_AT = ((40.0, 10.0, 5.0), (41.0, 10.0, 5.0))
#: The bar's bolt hole, in its own axes (`test_slice_regions.HOLE`).
HOLE_AT = (20.0, 10.0, 5.0)


def grams_of(s: Settings, regions: int = 0) -> float:
    return round(10 + 2 * (s.walls or 0) + 0.4 * (s.infill or 0) + 0.5 * regions, 2)


def time_of(s: Settings, regions: int = 0) -> int:
    return int(1200 + 120 * (s.walls or 0) + 12 * (s.infill or 0) + 60 * regions)


def slicing(seen: list[str]) -> Callable[[Candidate, Path], Sliced]:
    """Orca, made up: each wall 2 g and 2 min, each point of infill 0.4 g and 12 s."""

    def sliced(candidate: Candidate, out: Path) -> Sliced:
        seen.append(candidate.name)
        s = candidate.settings.over(OWN)
        return Sliced(time_of(s, len(candidate.regions)), grams_of(s, len(candidate.regions)),
                      s, {"walls": s.walls, "infill": s.infill})

    return sliced


class Loading:
    """`load`, made up: its skin pulled across its layers at `skin` over its walls, and its
    core at `core` over its infill, each against a limit of 1%, at points placed in the
    assembly as the bar is. `joint` is the bolt's share where one is given; `across_hole` puts
    the skin's worst at the bolt hole under both cases. Its key, where `keyed`, is what it
    reads, as `BenchLoad.key` is."""

    def __init__(self, part: StudyPart, skin: float, core: float, joint: float | None = None,
                 across_hole: bool = False, keyed: bool = False,
                 core_at_region: tuple[float, float, float] | None = None) -> None:
        self.seen: list[tuple[str, str]] = []
        self.skin, self.core, self.joint, self.across_hole = skin, core, joint, across_hole
        self.core_at_region = core_at_region
        assembly = part.shaper.assembly
        assert assembly is not None
        placed = assembly.part("bar")
        self.turn, self.at = placed.matrix(), np.asarray(placed.at, dtype=float)
        if keyed:
            self.key = self._key

    def placed(self, point: tuple[float, float, float]) -> list[float]:
        return [round(float(v), 3) for v in self.turn @ np.asarray(point) + self.at]

    def _key(self, candidate: Candidate, sliced: Sliced, case: Case) -> str:
        return json.dumps([sliced.printed, list(case.args)], sort_keys=True)

    def __call__(self, candidate: Candidate, sliced: Sliced, case: Case,
                 out: Path) -> dict[str, Any]:
        self.seen.append((candidate.name, case.name))
        s = sliced.settings
        k = CASES.index(case)
        across = self.skin / float(s.walls or 1)
        core = self.core / float(s.infill or 1)
        joint = self.joint if self.joint is None or not candidate.regions else self.joint / 2
        over = across > 1.0 or core > 1.0 or (joint is not None and joint > 1.0)
        skin_at = HOLE_AT if self.across_hole else SKIN_AT[k]
        core_at = CORE_AT[k]
        if self.core_at_region is not None and candidate.regions:
            # A region at the core's place moves its worst to another, 1 mm apart by case.
            x, y, z = self.core_at_region
            core_at = (x + k, y, z)
        numbers: dict[str, Any] = {"parts": {"bar": {
            "printed": True, "across_layers_pct": across, "across_limit_pct": 1.0,
            "across_at": self.placed(skin_at),
            "cores": [{"cell": "the part", "across_layers_pct": core, "across_limit_pct": 1.0,
                       "across_at": self.placed(core_at)}]}}}
        if joint is not None:
            numbers["joints"] = {"bar+post": {"nearest_share": joint, "gives_first": "the bolt"}}
        return {"verdict": "FAIL" if over else "OK", "why": "made up", "numbers": numbers}


@pytest.fixture
def part(tmp_path: Path) -> StudyPart:
    stl = bar(tmp_path)
    shaper = Shaper(read_part(stl), tmp_path / "meshes", None, _assembly(tmp_path), "bar")
    made = StudyPart(
        name="bar", stl=stl, turn=AXIS_ALIGNED[0], cases=CASES, shaper=shaper,
        slicing=slicing([]), loading=lambda *a: {}, defaults=OWN, material=MATERIALS["petg"],
        workdir=tmp_path / "study", filament="PETG")
    return made


def _with(part: StudyPart, **kwargs: Any) -> tuple[Loading, list[str]]:
    sliced: list[str] = []
    loading = Loading(part, **kwargs)
    part.slicing, part.loading = slicing(sliced), loading
    return loading, sliced


def _settings(reading: Reading) -> Settings:
    return reading.candidate.settings.over(OWN)


#: The strategy's halving step, as `wait` says it.
STEP = re.compile(r"- (\w+) between \S+ \(\w+, fails\) and \S+ \(\w+, passes\): (\S+) halves it")
BEST = re.compile(r"recommend (\w+), the pass the rule picks")


def narrowing(first: dict[str, Any], lighter: dict[str, Any]) -> Callable[..., dict[str, Any]]:
    """A model that keeps to the strategy: it reads `first`, then each step the strategy says
    halves a gap, then `lighter`, and recommends the pass the rule picks once the budget is spent
    (mqucifer/print-shop#433)."""
    done = {"first": False, "lighter": False}
    calls = {"n": 0}

    def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
        calls["n"] += 1
        return {"id": f"c{calls['n']}", "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)}}

    def chat(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        said = next((m["content"] for m in reversed(messages) if m["role"] == "tool"),
                    messages[1]["content"])
        if not done["first"]:
            done["first"] = True
            steps = [call("read", {"why": "past what gives first", "settings": first}),
                     call("wait", {})]
        elif (step := STEP.search(said)) is not None:
            value = float(step.group(2))
            steps = [call("read", {"why": "halving it", "settings": {
                step.group(1): int(value) if step.group(1) != "infill" else value}}),
                call("wait", {})]
        elif not done["lighter"]:
            done["lighter"] = True
            steps = [call("read", {"why": "lighter where it has margin", "settings": lighter}),
                     call("wait", {})]
        else:
            best = BEST.search(said)
            steps = [call("recommend", {"candidate": best.group(1) if best else "none",
                                        "reason": "the lightest that passes"})]
        return {"content": "", "tool_calls": steps}

    return chat


# --------------------------------------------------------------------------
# What gives first, and where
# --------------------------------------------------------------------------


def _read(part: StudyPart, loading: Loading, settings: Settings | None = None) -> Reading:
    candidate = Candidate(DEFAULTS, settings or Settings())
    sliced = slicing([])(candidate, Path("."))
    reading = Reading(candidate, sliced)
    reading.cases = [figures(loading(candidate, sliced, c, Path(".")), "bar", c) for c in CASES]
    return reading


def _own(part: StudyPart) -> Callable[[tuple[float, float, float]], tuple[float, float, float]]:
    from print_shop.study.loop import _own as own_of

    return own_of(part)


def test_the_defaults_read_says_what_gives_first_across_or_along_which_case_and_where(
    part: StudyPart,
) -> None:
    skin = gives_first(_read(part, Loading(part, skin=4.4, core=3.0)), _own(part), (), "bar")
    assert skin is not None and skin.what == "skin" and skin.way == "across"
    assert skin.case in ("standing", "lifted") and skin.share == pytest.approx(2.2)
    assert skin.place == "spread", "its two cases' worst lie 40 mm apart"
    assert skin.at in SKIN_AT, "taken back to the part's own axes from the assembly's"
    assert skin.whole and not skin.region and not skin.turned
    core = gives_first(_read(part, Loading(part, skin=0.6, core=20.0)), _own(part), (), "bar")
    assert core is not None and core.what == "core" and core.cell == "the part"
    assert core.place == "one" and core.at == CORE_AT[0], "both cases' worst within 1 mm"
    assert core.whole and core.region, "a place read from worst points alone takes either"
    assert "its core (its infill) gives first in defaults, across the layers" in core.said()
    joint = gives_first(_read(part, Loading(part, skin=0.6, core=3.0, joint=1.4)), _own(part))
    assert joint is not None and joint.what == "joint" and joint.joint == "bar+post"
    assert joint.place == "one" and not joint.whole and joint.region


def test_across_the_layers_at_a_hole_targets_a_turn(part: StudyPart) -> None:
    from print_shop.slicer.joints import round_joints

    joints = round_joints(Settings(walls=1), 3.0, part.shaper.mesh, None, part.shaper.assembly,
                          "bar").regions
    found = gives_first(_read(part, Loading(part, skin=4.4, core=3.0, across_hole=True)),
                        _own(part), joints, "bar")
    assert found is not None and found.joint == "bar+post-bolt-1" and found.place == "one"
    assert found.turned and "a turn of the part" in found.targets_said(may_turn=True)
    assert "a turn" not in found.targets_said(may_turn=False)


# --------------------------------------------------------------------------
# The loop, to the lightest pass within the budget
# --------------------------------------------------------------------------


def _passes(result: StudyResult) -> list[Settings]:
    return [_settings(r) for r in result.readings if r.passes]


def test_a_skin_limited_part_reaches_its_lightest_pass_within_the_budget(
    part: StudyPart,
) -> None:
    """Its skin gives first, spread: walls, never infill, are made stronger; walls are halved
    between 2, which fails, and 8, which passes, to 5; and its infill, with margin, made
    lighter. The lightest that passes, 5 walls at 10%, within 6 strength reads; its margin is
    thin, so the rule recommends 8 walls, the lightest pass with a 20% margin
    (mqucifer/print-shop#433)."""
    loading, sliced = _with(part, skin=4.4, core=6.0)
    result = run(StudyLoop(chat=narrowing({"walls": 8}, {"walls": 5, "infill": 10})), part)
    walls = [int(_settings(r).walls or 0) for r in result.readings]
    assert walls == [2, 8, 5, 3, 4, 5], "8 then halving: 5, 3, 4"
    assert result.strength_reads == 6 and len({n for n, _ in loading.seen}) == 6
    best = result.best
    assert best is not None and (best.candidate.settings.over(OWN).walls,
                                 best.candidate.settings.over(OWN).infill) == (5, 10.0)
    assert result.recommendation is not None and _settings(result.recommendation).walls == 8
    assert result.choice["chosen"] == result.recommended and "a margin under the 20%" in \
        result.choice["why"]
    # Lighter than every other pass, which no candidate within the bounds and the strategy's
    # least saving beats: walls 4 fails at any infill, as its skin is its walls'.
    assert all(grams_of(s) >= grams_of(_settings(best)) for s in _passes(result))
    assert result.gives_first[0]["what"] == "skin" and result.gives_first[0]["place"] == "spread"
    aims = [r.candidate.aim for r in result.readings[1:]]
    assert aims[0] == "walls 2 to 8 strengthens its skin (walls or shells), which gives first " \
                      "in defaults"
    assert "lighter: infill 15 to 10" in aims[-1]
    assert sliced == [r.candidate.name for r in result.readings], "each sliced before its read"


def test_a_core_limited_part_reaches_its_lightest_pass_within_the_budget(
    part: StudyPart,
) -> None:
    """Its core gives first: infill is halved between 15, which fails, and 30, which passes, to
    20; the step to 19 would save under 3% and isn't read; and its walls, with margin, made
    lighter: 1 wall at 20%, within 6 strength reads. Its margin is none, so the rule
    recommends 30%, the lightest pass with a 20% margin (mqucifer/print-shop#433)."""
    loading, sliced = _with(part, skin=0.6, core=20.0)
    result = run(StudyLoop(chat=narrowing({"infill": 30}, {"walls": 1, "infill": 20})), part)
    infill = [float(_settings(r).infill or 0) for r in result.readings]
    assert infill == [15, 30, 22, 18, 20, 19, 20], "30, then halving: 22, 18, 20, 19"
    nineteen = result.readings[5]
    assert nineteen.skipped.startswith("it would save") and f"{100 * LEAST_SAVING:g}%" in \
        nineteen.skipped and not nineteen.passes
    assert nineteen.candidate.name in sliced, "sliced, for its grams and time"
    assert nineteen.candidate.name not in {n for n, _ in loading.seen}, "and never read"
    assert result.strength_reads == 6
    best = result.best
    assert best is not None and (_settings(best).walls, _settings(best).infill) == (1, 20.0)
    assert result.recommendation is not None and _settings(result.recommendation).infill == 30
    assert result.gives_first[0]["what"] == "core"
    text = table(result, "bar", [c.name for c in CASES])
    assert "## The strategy" in text and "Sliced, and given no strength read:" in text
    assert f"Its best pass, the lightest that passes: {best.candidate.name}" in text
    assert "| skipped |" in text
    plain = as_plain(result, "bar")
    assert plain["best"] == best.candidate.name and plain["strength_reads"] == 6


# --------------------------------------------------------------------------
# What a candidate may be
# --------------------------------------------------------------------------


class Script:
    """A model from a script of steps, each turn one tool call."""

    def __init__(self, *steps: tuple[str, dict[str, Any]]) -> None:
        self.steps = list(steps)
        self.said: list[str] = []

    def __call__(self, messages: list[dict[str, Any]],
                 tools: list[dict[str, Any]]) -> dict[str, Any]:
        self.said.append(next((m["content"] for m in reversed(messages) if m["role"] == "tool"),
                              ""))
        assert self.steps, "the script ran out"
        name, args = self.steps.pop(0)
        return {"content": "", "tool_calls": [{"id": f"s{len(self.said)}", "type": "function",
                                               "function": {"name": name,
                                                            "arguments": json.dumps(args)}}]}


def _refused(result: StudyResult) -> list[str]:
    return [c.result for c in result.calls if c.result.startswith("refused")]


def test_a_candidate_making_stronger_what_doesnt_give_first_is_refused(
    part: StudyPart,
) -> None:
    loading, sliced = _with(part, skin=0.6, core=20.0)
    elsewhere = {"box": [[60, 0, 0], [80, 20, 10]], "infill": 40}
    result = run(StudyLoop(chat=Script(
        ("read", {"why": "more walls", "settings": {"walls": 4}}),
        ("read", {"why": "a region away from it", "regions": [elsewhere]}),
        ("read", {"why": "a turn", "turn": list(AXIS_ALIGNED[1])}),
        ("read", {"why": "denser, fewer walls", "settings": {"infill": 30, "walls": 1}}),
        ("read", {"why": "a region at it", "regions": [
            {"box": [[30, 0, 0], [50, 20, 10]], "infill": 40}]}),
        ("wait", {}), ("wait", {}),
        ("recommend", {"candidate": "c1", "reason": "lighter and passes"}),
    )), part)
    refused = _refused(result)
    assert len(refused) == 3
    assert refused[0].startswith("refused: walls 2 to 4 would strengthen what doesn't give "
                                 "first") and "a denser infill or another pattern" in refused[0]
    assert refused[1].startswith("refused: region region-1: 40% infill would strengthen")
    assert refused[2].startswith("refused: turned") and "would strengthen" in refused[2]
    assert [r.candidate.name for r in result.readings] == [DEFAULTS, "c1", "c2"]
    assert sliced == [DEFAULTS, "c1", "c2"], "a refused candidate is never sliced"
    c1, c2 = result.readings[1:]
    assert c1.candidate.aim.startswith("infill 15 to 30 strengthens its core")
    assert "lighter: walls 2 to 1" in c1.candidate.aim
    assert c2.candidate.aim.startswith("region region-1: 40% infill strengthens its core")


def test_a_joint_is_targeted_by_a_region_round_it_and_a_turn_only_where_allowed(
    part: StudyPart,
) -> None:
    _with(part, skin=4.4, core=3.0, across_hole=True)
    ring = {"joints": ["bar+post-bolt-1"], "margin": 4, "walls": 3}
    script = Script(
        ("read", {"why": "a ring round the hole", "regions": [ring]}),
        ("read", {"why": "turned on its side", "turn": list(AXIS_ALIGNED[2])}),
        ("wait", {}), ("wait", {}),
        ("recommend", {"candidate": "none", "reason": "none passes"}))
    result = run(StudyLoop(chat=script), part)
    assert not _refused(result), [c.result for c in result.calls]
    aims = [r.candidate.aim for r in result.readings[1:]]
    assert aims[0].startswith("region bar+post-bolt-1: 3 walls strengthens its skin"), aims
    assert aims[1].startswith("turned") and "strengthens its skin" in aims[1]
    # Where the request holds the side it lies on, no turn targets it.
    part.may_turn, part.workdir = False, part.workdir.parent / "kept"
    _with(part, skin=4.4, core=3.0, across_hole=True)
    kept = run(StudyLoop(chat=Script(
        ("read", {"why": "turned on its side", "turn": list(AXIS_ALIGNED[2])}),
        ("read", {"why": "more walls", "settings": {"walls": 6}}), ("wait", {}),
        ("read", {"why": "fewer walls", "settings": {"walls": 4}}), ("wait", {}),
        ("recommend", {"candidate": "c1", "reason": "passes"}))), part)
    (refused,) = _refused(kept)
    assert refused == ("refused: the request holds the part in its pose, 0,0,0: no other "
                       "turn is read")


# --------------------------------------------------------------------------
# Narrowing: what the reads settle is never read
# --------------------------------------------------------------------------


def test_a_candidate_the_reads_so_far_settle_is_never_read(part: StudyPart) -> None:
    loading, sliced = _with(part, skin=4.4, core=6.0)
    result = run(StudyLoop(chat=Script(
        ("read", {"why": "more walls", "settings": {"walls": 8}}), ("wait", {}),
        ("read", {"why": "lighter than a fail", "settings": {"walls": 2, "infill": 12}}),
        ("read", {"why": "heavier than a pass", "settings": {"walls": 9}}),
        ("read", {"why": "between", "settings": {"walls": 5}}), ("wait", {}),
        ("recommend", {"candidate": "c1", "reason": "the lightest with the margin"}))), part)
    lighter, heavier = _refused(result)
    assert lighter.startswith("refused: not read, as it's settled by defaults: it's no stronger "
                              "than defaults on any setting, and defaults fails (standing: its "
                              "skin pulled across its layers 2.2% of 1%")
    assert heavier == ("refused: not read, as it's settled by c1: it's no lighter than c1 on any "
                       "setting, and c1 passes")
    assert {n for n, _ in loading.seen} == {DEFAULTS, "c1", "c2"}
    assert sliced == [DEFAULTS, "c1", "c2"]


def test_settled_holds_on_ordered_settings_alone_all_else_the_same() -> None:
    strategy = Strategy()

    def read(name: str, passes: bool, **settings: Any) -> Reading:
        reading = Reading(Candidate(name, Settings(**settings)), Sliced(100, 10.0, OWN, {}))
        reading.cases = [CaseRead("standing", "OK" if passes else "FAIL", "", [
            Figure("its skin", 1.0, 1.0, "%", 0.5 if passes else 1.5)])]
        return reading

    fail, ok = read("f", False, walls=3, infill=20.0), read("p", True, walls=6, infill=20.0)
    assert strategy.settled(Candidate("a", Settings(walls=3, infill=15.0)), [fail, ok], OWN)
    assert strategy.settled(Candidate("b", Settings(walls=7, infill=20.0)), [fail, ok], OWN)
    assert not strategy.settled(Candidate("c", Settings(walls=4, infill=20.0)), [fail, ok], OWN)
    assert not strategy.settled(Candidate("d", Settings(walls=2, infill=40.0)), [fail, ok], OWN)
    # Another pattern isn't more or less of one: it isn't settled by either.
    assert not strategy.settled(Candidate("e", Settings(walls=2, infill=15.0, pattern="grid")),
                                [fail, ok], OWN)
    # The same strength in another wall order is read again, as the same read (`study.known`).
    same = Candidate("g", Settings(walls=3, infill=20.0), wall_sequence="outer wall/inner wall")
    assert not strategy.settled(same, [fail, ok], OWN)
    (step,) = strategy.steps([fail, ok], OWN)
    assert (step.key, step.low, step.high, step.next) == ("walls", 3, 6, 4)


def test_a_candidate_heavier_and_slower_than_a_pass_is_sliced_and_dropped_without_a_read(
    part: StudyPart,
) -> None:
    loading, sliced = _with(part, skin=4.4, core=6.0)
    result = run(StudyLoop(chat=Script(
        ("read", {"why": "more walls", "settings": {"walls": 6}}), ("wait", {}),
        # More walls at a thinner infill: not settled by c1, as its infill is under c1's, but
        # heavier and slower than it; and c1's margin isn't thin, so nothing's open.
        ("read", {"why": "more walls, less infill", "settings": {"walls": 7, "infill": 12}}),
        ("wait", {}),
        ("read", {"why": "fewer walls", "settings": {"walls": 4, "infill": 15}}), ("wait", {}),
        ("recommend", {"candidate": "c1", "reason": "the lightest pass"}))), part)
    c1, c2, c3 = result.readings[1:]
    assert c1.passes
    assert c2.candidate.name in sliced and c2.skipped.startswith(
        "heavier and slower than c1, which passes"), c2.skipped
    assert c3.fails, "walls 4 read, and fails"
    assert (c2.candidate.name, "standing") not in loading.seen
    assert "c2" in table(result, "bar", [c.name for c in CASES]).split(
        "Sliced, and given no strength read:")[1]


# --------------------------------------------------------------------------
# The budget, and what it didn't try
# --------------------------------------------------------------------------


def test_a_budget_spent_ends_with_its_best_pass_and_says_what_it_didnt_try(
    part: StudyPart,
) -> None:
    loading, _ = _with(part, skin=4.4, core=6.0)
    result = run(StudyLoop(strategy=Strategy(most_reads=3), chat=Script(
        ("read", {"why": "more walls", "settings": {"walls": 8}}), ("wait", {}),
        ("read", {"why": "halving", "settings": {"walls": 5}}), ("wait", {}),
        ("read", {"why": "halving", "settings": {"walls": 3}}),
        ("recommend", {"candidate": "c1", "reason": "the lightest with the margin"}))), part)
    (refused,) = _refused(result)
    assert refused == ("refused: the budget of 3 strength reads is spent: recommend c1, the "
                       "pass the rule picks")
    assert result.strength_reads == 3 and len({n for n, _ in loading.seen}) == 3
    assert result.best is not None and result.best.candidate.name == "c2"
    assert result.untried == [
        "the step halving it: walls between 2 (defaults, fails) and 5 (c2, passes): 3 halves "
        "it, as c2 with walls 3",
        "anything past its budget of 3 strength reads, all spent"]
    text = table(result, "bar", [c.name for c in CASES])
    assert "What it didn't try:" in text and "all spent" in text


def test_the_first_message_states_the_strategy_and_what_gives_first(part: StudyPart) -> None:
    _with(part, skin=4.4, core=6.0)
    shown: list[list[dict[str, Any]]] = []

    def chat(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        shown.append(messages)
        raise ConnectionError("made up: no model")

    run(StudyLoop(chat=chat), part)
    first = shown[0][1]["content"]
    assert "The strategy: at most 6 strength reads of the part, the defaults' among them" in first
    assert "1 of 6 strength reads made" in first
    assert "its skin (walls or shells) gives first in defaults, across the layers" in first
    assert "more walls or shells targets it" in first


# --------------------------------------------------------------------------
# Reuse
# --------------------------------------------------------------------------


def test_a_case_read_before_on_the_same_file_and_settings_isnt_read_again(
    part: StudyPart, tmp_path: Path,
) -> None:
    known = MemoryKnown()
    part.known = known
    loading, _ = _with(part, skin=4.4, core=6.0, keyed=True)

    def study() -> StudyResult:
        return run(StudyLoop(chat=Script(
            ("read", {"why": "more walls", "settings": {"walls": 5}}), ("wait", {}),
            ("read", {"why": "the same, laid outer first", "settings": {"walls": 5},
                      "wall_sequence": "outer wall/inner wall"}), ("wait", {}),
            ("recommend", {"candidate": "c1", "reason": "it passes"}))), part)

    first = study()
    assert {n for n, _ in loading.seen} == {DEFAULTS, "c1"}, "c2 reads as c1 did"
    assert all(c.reused.startswith("c1 under") for c in first.readings[2].cases)
    assert first.strength_reads == 2
    part.workdir = tmp_path / "again"
    loading, _ = _with(part, skin=4.4, core=6.0, keyed=True)
    again = study()
    assert loading.seen == [], "another study of the same part reads nothing again"
    assert again.strength_reads == 0
    assert [r.passes for r in again.readings] == [r.passes for r in first.readings]
    text = table(again, "bar", [c.name for c in CASES])
    assert "Read before, on the same file and settings, so not read again:" in text


def test_the_ledger_keeps_each_answer_and_no_no_answer(tmp_path: Path) -> None:
    path = tmp_path / "ledger.sqlite"
    Ledger(path).close()
    known = LedgerKnown(path)
    known.put("a", {"verdict": "OK", "numbers": {"x": 1}}, "c1 under standing")
    known.put("b", {"verdict": "NO ANSWER"}, "c2 under standing")
    assert known.get("a") == ({"verdict": "OK", "numbers": {"x": 1}}, "c1 under standing")
    assert known.get("b") is None


def test_a_reads_key_is_its_command_its_files_and_the_benchs_image_and_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("bar.step", "post.step", "lid.step"):
        (tmp_path / name).write_text(name)
    (tmp_path / "assembly.json").write_text(json.dumps({"parts": [
        {"name": "bar", "file": "bar.step", "layers": "z"},
        {"name": "twin", "file": "bar.step", "layers": "z"},
        {"name": "post", "file": "post.step"}]}))
    monkeypatch.setattr(host, "image_id", lambda image=host.IMAGE: "sha256:made-up")
    monkeypatch.setattr(host, "code_version", lambda: "abc1234")
    candidate = Candidate("c1", Settings(walls=3))
    sliced = Sliced(100, 10.0, OWN, {"walls": 3})
    load = BenchLoad(tmp_path / "assembly.json", "bar")
    key = load.key(candidate, sliced, CASES[0])
    assert key is not None and key == BenchLoad(tmp_path / "assembly.json", "bar").key(
        candidate, sliced, CASES[0])
    assert key != load.key(candidate, Sliced(100, 10.0, OWN, {"walls": 4}), CASES[0])
    assert key != load.key(candidate, sliced, CASES[1])
    (tmp_path / "post.step").write_text("another post")
    assert key != load.key(candidate, sliced, CASES[0]), "a file it reads changed"
    monkeypatch.setattr(host, "code_version", lambda: "abc1234+changes")
    assert BenchLoad(tmp_path / "assembly.json", "bar").key(candidate, sliced, CASES[0]) is None
    # Identical parts sharing the study are each printed as the candidate is.
    twins = BenchLoad(tmp_path / "assembly.json", "bar", also=("twin",))
    job = twins.job(candidate, sliced, CASES[0], tmp_path / "job")
    raw = json.loads((job.folder / "study-assembly.json").read_text())
    printed = {p["name"]: p.get("print") for p in raw["parts"]}
    assert printed == {"bar": {"walls": 3}, "twin": {"walls": 3}, "post": None}


def test_identical_parts_are_read_together_each_named_and_each_joint_once() -> None:
    record = {"verdict": "OK", "numbers": {
        "parts": {"leg-1": {"printed": True, "across_layers_pct": 0.5, "across_limit_pct": 1.0},
                  "leg-2": {"printed": True, "across_layers_pct": 0.8, "across_limit_pct": 1.0}},
        "joints": {"leg-1+leg-2": {"nearest_share": 0.4}, "leg-2+top": {"nearest_share": 0.6}}}}
    read = figures(record, "leg-1", CASES[0], ("leg-2",))
    said = [f.what for f in read.figures]
    assert said == ["its skin pulled across its layers", "leg-2's skin pulled across its layers",
                    "joint leg-1+leg-2, its nearest figure", "joint leg-2+top, its nearest figure"]
    assert read.worst is not None and read.worst.share == pytest.approx(0.8)
    first = gives_first(Reading(Candidate(DEFAULTS, Settings()), cases=[read]), main="leg-1")
    assert first is not None and first.part == "leg-2" and "leg-2's skin" in first.said()


def test_a_region_round_a_place_is_at_it_and_one_elsewhere_isnt() -> None:
    aim = GivesFirst("defaults", "core", "across", "standing", 1.3, "one", (40.0, 10.0, 5.0))
    near = Region("r", ((30.0, 0.0, 0.0), (50.0, 20.0, 10.0)), Settings(infill=40.0))
    far = Region("s", Cylinder((70.0, 10.0, 0.0), (0.0, 0.0, 1.0), 3.0, 10.0),
                 Settings(infill=40.0))

    def holds(region: Region, point: tuple[float, float, float]) -> bool:
        return region.contains(point)

    assert aim.at_place(near, holds) and not aim.at_place(far, holds)


# --------------------------------------------------------------------------
# The review of mqucifer/print-shop#385
# --------------------------------------------------------------------------


def _no_answer_first(part: StudyPart) -> Loading:
    """`load` with no answer for the defaults, and a pass for every other."""
    loading = Loading(part, skin=0.6, core=3.0)
    real = loading.__call__

    def load(candidate: Candidate, sliced: Sliced, case: Case, out: Path) -> dict[str, Any]:
        if candidate.name == DEFAULTS:
            return {"verdict": "NO ANSWER", "why": "made up"}
        return real(candidate, sliced, case, out)

    part.loading = load
    return loading


@pytest.mark.parametrize("strategy", [Strategy(), None])
def test_a_pose_the_request_holds_is_never_turned_whatever_the_strategy_knows(
    part: StudyPart, strategy: Strategy | None,
) -> None:
    """The review's repro: --keep-pose, the defaults with no answer, so nothing is known of what
    gives first, and a turn read, passed and recommended."""
    part.may_turn = False
    _no_answer_first(part)
    result = run(StudyLoop(strategy=strategy, chat=Script(
        ("read", {"why": "turned", "turn": list(AXIS_ALIGNED[1])}),
        ("read", {"why": "more walls", "settings": {"walls": 3}}), ("wait", {}),
        ("read", {"why": "fewer walls", "settings": {"walls": 1}}), ("wait", {}),
        ("recommend", {"candidate": "c2", "reason": "passes"}))), part)
    refused = _refused(result)
    assert refused and refused[0].startswith("refused: the request holds the part in its pose")
    assert all(tuple(r.candidate.turn) == tuple(part.turn) for r in result.readings)
    assert result.recommended == "c2"


def test_a_later_fail_at_a_new_place_is_what_gives_first_there_too(part: StudyPart) -> None:
    """The review: a fail at another place was taken as the defaults' own, by what it is alone,
    so a region at the place it failed was refused."""
    _with(part, skin=0.6, core=20.0, core_at_region=(10.0, 10.0, 5.0))
    result = run(StudyLoop(chat=Script(
        ("read", {"why": "a region at it", "regions": [
            {"box": [[30, 0, 0], [50, 20, 10]], "infill": 40}]}), ("wait", {}),
        ("read", {"why": "a region where c1 failed", "regions": [
            {"box": [[0, 0, 0], [16, 20, 10]], "infill": 40}]}), ("wait", {}),
        ("recommend", {"candidate": "none", "reason": "none passes"}))), part)
    assert not _refused(result), [c.result for c in result.calls]
    assert [g["at"] for g in result.gives_first] == [list(CORE_AT[0]), [10.0, 10.0, 5.0]]


def test_a_twins_worst_point_is_taken_to_its_own_axes_by_its_own_placement(
    part: StudyPart, tmp_path: Path,
) -> None:
    from print_shop.bench.assembly import read as read_assembly
    from print_shop.study.loop import _aims, _State

    path = tmp_path / "twins.json"
    path.write_text(json.dumps({"parts": [
        {"name": "bar", "file": "bar.step", "at": [100, 0, 0], "turn": [["z", 90]],
         "layers": "z"},
        {"name": "twin", "file": "bar.step", "at": [0, 200, 0], "layers": "z"}]}))
    part.shaper.assembly, part.also = read_assembly(str(path)), ("twin",)
    record = {"verdict": "FAIL", "numbers": {"parts": {
        "bar": {"printed": True, "across_layers_pct": 0.5, "across_limit_pct": 1.0,
                "across_at": [90.0, 45.0, 0.0]},
        "twin": {"printed": True, "across_layers_pct": 1.5, "across_limit_pct": 1.0,
                 "across_at": [45.0, 210.0, 0.0]}}}}
    reading = Reading(Candidate(DEFAULTS, Settings()), Sliced(100, 10.0, OWN, {}))
    reading.cases = [figures(record, "bar", CASES[0], ("twin",))]
    state = _State(readings=[reading], calls=[])
    state.finished.add(DEFAULTS)
    (first,) = _aims(part, state)
    assert first.part == "twin" and first.at == (45.0, 10.0, 0.0), "by the twin's own `at`"


def test_a_read_whose_key_changed_as_it_was_read_isnt_kept(part: StudyPart) -> None:
    """The review: the bench's image and code were read once a study, so a read by code changed
    mid-study was kept under the key of the code before."""
    loading, _ = _with(part, skin=0.6, core=3.0, keyed=True)
    count = {"n": 0}

    def moving(candidate: Candidate, sliced: Sliced, case: Case) -> str:
        count["n"] += 1
        return f"key {count['n']}"

    loading.key = moving
    part.known = MemoryKnown()
    run(StudyLoop(chat=Script(("recommend", {"candidate": "none", "reason": "r"}))), part)
    assert isinstance(part.known, MemoryKnown) and part.known.reads == {}


def test_the_benchs_image_and_code_are_read_for_each_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "bar.step").write_text("bar")
    (tmp_path / "assembly.json").write_text(json.dumps({"parts": [
        {"name": "bar", "file": "bar.step", "layers": "z"}]}))
    monkeypatch.setattr(host, "image_id", lambda image=host.IMAGE: "sha256:made-up")
    code = {"now": "abc1234"}
    monkeypatch.setattr(host, "code_version", lambda: code["now"])
    load = BenchLoad(tmp_path / "assembly.json", "bar")
    candidate, sliced = Candidate("c1", Settings(walls=3)), Sliced(100, 10.0, OWN, {"walls": 3})
    before = load.key(candidate, sliced, CASES[0])
    code["now"] = "def5678"
    assert load.key(candidate, sliced, CASES[0]) != before


def test_a_candidate_still_reading_is_never_recommended(part: StudyPart) -> None:
    """The review's race: a reading's fields set, and its landing not yet taken."""
    from concurrent.futures import Future

    from print_shop.study.loop import _recommend, _State

    base = Reading(Candidate(DEFAULTS, Settings()), Sliced(100, 10.0, OWN, {}))
    ready = [Reading(Candidate(f"c{k}", Settings(walls=3)), Sliced(100, 10.0, OWN, {}),
                     [CaseRead("standing", "OK", "")]) for k in (1, 2)]
    state = _State(readings=[base, *ready], calls=[], own=2)
    state.pending["c1"] = Future()
    said, done = _recommend(StudyLoop(chat=Script()), state, {"candidate": "c1", "reason": "r"})
    assert done is None and said.startswith("refused: c1 is still reading")
