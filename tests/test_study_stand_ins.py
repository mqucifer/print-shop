"""A settings study's verdict is the studied part's own (mqucifer/print-shop#497).

A study reads its part inside an assembly, beside stand-ins: neighbours there to hold and load it
as the assembly does, each with a study of its own. `load --judge` judges the part and its
identical parts alone, and says each stand-in's own DISAGREE or FAIL beside the verdict; the
study reads the part's own figures as its verdict, and the stand-ins' beside it, never judged.
Every part, figure and number here is made up.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from print_shop.bench import cli, load
from print_shop.bench.assembly import MATERIALS, Assembly
from print_shop.bench.printed import Settings
from print_shop.bench.report import NoAnswer, Report
from print_shop.rounds import needs, toolsets
from print_shop.study.candidate import Candidate
from print_shop.study.loop import reading_said
from print_shop.study.reading import (
    BESIDE,
    STAND_IN_BODY,
    Case,
    Reading,
    Sliced,
    figures,
)
from print_shop.study.review import OWN_AND_STAND_INS, readme
from print_shop.study.table import _cell_case

CASE = Case("standing", ("--weight", "20", "--at", "75,10,10"))


def _part(across: float) -> dict[str, Any]:
    """A part read solid, pulled across its layers by `across`% against a 1% limit, and
    stretched well within its 5.1%."""
    return {"material": "petg", "layers": [0.0, 0, 1], "across_layers_pct": across,
            "across_at": [1.0, 2, 3], "across_limit_pct": 1.0, "stretch_pct": 0.4,
            "stretch_is": "pull", "stretch_at": [1.0, 2, 3], "stretch_from_layers_deg": 0.0,
            "stretch_limit_pct": 5.1}


def _assembly(names: list[str], joints: tuple[tuple[str, list[str]], ...] = ()) -> Assembly:
    return cast(Assembly, SimpleNamespace(
        parts=[SimpleNamespace(name=n, material=MATERIALS["petg"]) for n in names],
        joints=[SimpleNamespace(name=n, between=b) for n, b in joints]))


def _reasons(fine: dict[str, float], coarse: dict[str, float], judged: set[str],
             ) -> tuple[load.Reasons, Report]:
    """`load`'s parts judged on two meshes (`_parts`), its reasons split by whose they are."""
    read = {"parts": {n: _part(a) for n, a in fine.items()}}
    rough = {"parts": {n: _part(a) for n, a in coarse.items()}}
    report = Report("load", [])
    apart: list[str] = []
    fails: list[str] = []
    whose = load.Whose()
    load._parts(report, read, rough, fails, apart, 0.0, [], whose)
    return load.judged_reasons(_assembly(list(fine)), judged, whose, read, apart, fails,
                               [], []), report


# --------------------------------------------------------------------------
# `load --judge`: the verdict is the judged parts'
# --------------------------------------------------------------------------


def test_a_stand_in_s_disagree_is_said_beside_never_judged() -> None:
    """The case on the issue: the part agrees on both meshes and passes; the stand-in straddles
    its limit between them. Judged alone, the part's reasons are none, and the stand-in's
    DISAGREE is kept as its own."""
    own, _ = _reasons({"bar": 0.5, "post": 1.1}, {"bar": 0.52, "post": 0.9}, {"bar"})
    assert (own.apart, own.fails, own.moved) == ([], [], [])
    (theirs,) = own.beside
    assert theirs["parts"] == ["post"] and theirs["verdict"] == "DISAGREE"
    assert theirs["why"].startswith("the part post is pulled across its layers")


def test_every_part_is_judged_without_judge() -> None:
    """Without --judge, every part is: the stand-in's DISAGREE is the read's, as before."""
    own, _ = _reasons({"bar": 0.5, "post": 1.1}, {"bar": 0.52, "post": 0.9},
                      load.judged_parts(_assembly(["bar", "post"]), None))
    assert len(own.apart) == 1 and "the part post" in own.apart[0]
    assert own.beside == []


def test_the_studied_part_s_own_disagree_is_never_loosened() -> None:
    """The part's own figures straddling its limit are DISAGREE, judged, whatever its stand-ins
    read; and a stand-in's DISAGREE beside it is still its own."""
    own, _ = _reasons({"bar": 1.1, "post": 1.1}, {"bar": 0.9, "post": 0.9}, {"bar"})
    assert len(own.apart) == 1 and own.apart[0].startswith("the part bar ")
    assert [b["parts"] for b in own.beside] == [["post"]]


def test_a_stand_in_failing_beyond_doubt_is_a_note_not_a_failure() -> None:
    """Over its limit on both meshes, a stand-in fails beyond doubt: said beside the verdict as
    a note for its own study, never the judged part's FAIL. The part's own FAIL stays."""
    own, _ = _reasons({"bar": 0.5, "post": 1.5}, {"bar": 0.5, "post": 1.4}, {"bar"})
    assert own.fails == [] and own.apart == []
    assert [(b["parts"], b["verdict"]) for b in own.beside] == [(["post"], "FAIL")]
    own, _ = _reasons({"bar": 1.5, "post": 0.5}, {"bar": 1.4, "post": 0.5}, {"bar"})
    assert len(own.fails) == 1 and "the part bar" in own.fails[0] and own.beside == []


def test_a_joint_is_judged_where_a_judged_part_is_in_it() -> None:
    """A joint between the part and a stand-in is the part's, judged; one between stand-ins
    alone is theirs, said beside. A reason that's no part's own, as a whole's two passes
    disagreeing on a joint's force, is judged whoever is."""
    apart = ["pass 1 reads the joint bar+post's force apart"]
    fails: list[str] = []
    whose = load.Whose()
    for name, between in (("bar+post", ("bar", "post")), ("post+shelf", ("post", "shelf"))):
        first_apart, first_fail = len(apart), len(fails)
        fails.append(f"the joint {name}'s worst bolt has to hold too much")
        whose.since(between, first_apart, first_fail, apart, fails)
    assembly = _assembly(["bar", "post", "shelf"], (("bar+post", ["bar", "post"]),
                                                    ("post+shelf", ["post", "shelf"])))
    own = load.judged_reasons(assembly, {"bar"}, whose, {"parts": {}}, apart, fails, [], [])
    assert own.apart == apart
    assert own.fails == ["the joint bar+post's worst bolt has to hold too much"]
    assert [(b["parts"], b["verdict"]) for b in own.beside] == [(["post", "shelf"], "FAIL")]


def test_a_stand_in_s_doubt_and_unread_joints_are_its_own() -> None:
    """A stand-in's core past every place meshed again is its NO ANSWER, and a bolted joint
    between stand-ins alone with no figure for its insert their UNREAD: each beside. The
    part's own stay judged."""
    moved = {"cores": [{"cell": "the part", "worst_moved": [
        {"reading": "across_layers_pct", "at": [1.0, 2, 3], "mesh_mm": 2.0}]}]}
    fine = {"parts": {"bar": moved, "post": moved}}
    assembly = _assembly(["bar", "post", "shelf"], (("bar+post", ["bar", "post"]),
                                                    ("post+shelf", ["post", "shelf"])))
    own = load.judged_reasons(assembly, {"bar"}, load.Whose(), fine, [], [],
                              ["bar+post", "post+shelf"], [])
    assert len(own.moved) == 1 and own.moved[0].startswith("the part bar's core")
    assert own.unread == ["bar+post"]
    assert [(b["parts"], b["verdict"]) for b in own.beside] == [
        (["post"], "NO ANSWER"), (["post", "shelf"], "UNREAD")]


def test_judge_names_parts_of_the_assembly() -> None:
    assembly = _assembly(["bar", "post"])
    assert load.judged_parts(assembly, None) == {"bar", "post"}
    assert load.judged_parts(assembly, ["bar"]) == {"bar"}
    with pytest.raises(NoAnswer, match="--judge shelf: the parts are bar, post"):
        load.judged_parts(assembly, ["shelf"])
    args = cli.parser().parse_args(["load", "a.json", "--weight", "1", "--at", "0,0,0",
                                    "--judge", "bar", "--judge", "twin"])
    assert args.judge == ["bar", "twin"]
    assert cli.parser().parse_args(["load", "a.json"]).judge is None


def test_load_says_each_stand_in_s_reason_beside_its_verdict() -> None:
    """Each a note naming the stand-in, as the study reads it apart (`reading.BESIDE`), and kept
    in `numbers.beside` with the judged parts."""
    own, report = _reasons({"bar": 0.5, "post": 1.1}, {"bar": 0.52, "post": 0.9}, {"bar"})
    load.beside_said(report, own.beside, {"bar"})
    assert report.numbers["judged"] == ["bar"]
    assert report.numbers["beside"] == own.beside
    (note,) = report.notes
    assert note.startswith(BESIDE)
    assert "post is a stand-in here, as only bar is judged" in note
    assert "DISAGREE, its own: the part post is pulled across its layers" in note
    # Its body round its joints is its own study's, said so plainly.
    assert note.endswith(f". {load.STAND_IN_BODY}")
    assert load.STAND_IN_BODY == STAND_IN_BODY


def _need(command: str) -> dict[str, Any]:
    return {"id": "holds", "what": "the table holds its load", "source": "request",
            "quote": "holds 20 kg", "check": {"by": "bench", "command": command,
                                             "verdicts": ["OK"]}}


@pytest.mark.parametrize("judge", ["--judge tile-br", "--judge=tile-br"])
def test_a_run_s_need_never_carries_judge(judge: str) -> None:
    """A need judged on some parts only could pass with another failing: --judge is a settings
    study's alone, refused in any need, as the model might send it."""
    command = f"load assembly.json --lift tile-br {judge}"
    for toolset in (None, toolsets.FURNITURE):
        _, wrong = needs.read([_need(command)], "It holds 20 kg.", "", toolset)
        assert any("`--judge` is a settings study's alone" in w for w in wrong), wrong
    _, wrong = needs.read([_need("load assembly.json --lift tile-br")], "It holds 20 kg.", "")
    assert not any("--judge" in w for w in wrong)


# --------------------------------------------------------------------------
# The study: judged on its own figures, the stand-ins' beside
# --------------------------------------------------------------------------


def _record(verdict: str = "OK", stand_in: str = "DISAGREE") -> dict[str, Any]:
    """`load --judge bar`'s reply: the part agreeing and within its limit, the stand-in `post`
    straddling its limit (or over it on both meshes), said beside the verdict."""
    own, report = _reasons({"bar": 0.5, "post": 1.1},
                           {"bar": 0.52, "post": 0.9 if stand_in == "DISAGREE" else 1.4},
                           {"bar"})
    load.beside_said(report, own.beside, {"bar"})
    return {"verdict": verdict, "why": "under 20 kg every part judged, bar, is within its limits",
            "numbers": report.numbers, "notes": report.notes}


def _reading(record: dict[str, Any]) -> Reading:
    reading = Reading(Candidate("c1", Settings(walls=3)),
                      Sliced(5400, 34.5, Settings(walls=3), {"walls": 3}),
                      [figures(record, "bar", CASE)])
    return reading


def test_a_candidate_is_judged_on_its_own_figures_beside_a_stand_in_that_disagrees() -> None:
    """The issue's test: its own figures agree and pass, so it passes; the stand-in's figures
    and its DISAGREE are said beside it, named as the stand-in's, never in its worst or
    margin."""
    reading = _reading(_record())
    (case,) = reading.cases
    assert reading.passes and case.passes and reading.why_not() == ""
    assert {f.name for f in case.figures} == {"bar"}
    assert case.worst is not None and case.worst.share == pytest.approx(0.5)
    assert reading.margin == pytest.approx(0.5)
    assert {f.name for f in case.stand_ins} == {"post"}
    assert max(f.share for f in case.stand_ins) == pytest.approx(1.1)
    (note,) = case.beside
    assert note.startswith("post, a stand-in here, DISAGREE, its own: the part post is")
    assert note.endswith(f". {STAND_IN_BODY}")
    # Said once, as the stand-in's: not among its own notes too.
    assert not any(n.startswith(BESIDE) for n in case.notes)
    assert _cell_case(reading, "standing") == "50% (a margin of 50%)"
    said = "\n".join(reading_said(reading, None))
    assert "standing: OK" in said
    assert ("beside it, a stand-in's, never judged: post (read solid) pulled across its layers "
            "1.1% of 1%, 110% of its limit") in said
    assert "beside it: post, a stand-in here, DISAGREE, its own" in said
    plain = reading.plain()["cases"][0]
    assert [f["name"] for f in plain["stand_ins"]] == ["post", "post"]
    assert plain["beside"] == case.beside


def test_a_stand_in_failing_beyond_doubt_is_a_note_for_its_own_study() -> None:
    reading = _reading(_record(stand_in="FAIL"))
    (case,) = reading.cases
    assert reading.passes
    (note,) = case.beside
    assert note.startswith("post, a stand-in here, fails beyond doubt: the part post is")
    assert note.endswith("A note for its own study; it doesn't rule this candidate out. "
                         f"{STAND_IN_BODY}")


def test_the_part_s_own_disagree_still_fails_it() -> None:
    """`load`'s verdict is the judged part's: its own DISAGREE fails the candidate, as ever."""
    reading = _reading(_record(verdict="DISAGREE"))
    assert not reading.passes
    assert reading.why_not().startswith("standing: DISAGREE")


def test_the_readme_says_which_figures_are_the_part_s_own(tmp_path: Path) -> None:
    """Its own worst figure is the verdict's; a stand-in's worst and its note are said beside
    it, and the README says whose each is."""
    reading = _reading(_record())
    plain = {"part": "made-up bracket", "recommended": "c1", "ended": "recommended",
             "reason": "the lightest that passes", "readings": [reading.plain()]}
    text = readme(plain, "study-1", tmp_path, {"project": "part.3mf", "gcode": "part.gcode"})
    assert OWN_AND_STAND_INS in text
    assert ("- **standing**: OK, its worst figure the part (read solid) pulled across its "
            "layers 0.5% of 1%, 50% of its limit") in text
    assert ("  - beside it, a stand-in's worst figure, never judged: post (read solid) pulled "
            "across its layers 1.1% of 1%, 110% of its limit") in text
    assert "  - beside it: post, a stand-in here, DISAGREE, its own" in text
    # One with no stand-ins says nothing of them.
    alone = _reading({"verdict": "OK", "numbers": {"parts": {"bar": _part(0.5)}}})
    plain["readings"] = [alone.plain()]
    assert OWN_AND_STAND_INS not in readme(plain, "study-1", tmp_path,
                                           {"project": "part.3mf", "gcode": "part.gcode"})
