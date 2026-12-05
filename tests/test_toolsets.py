"""Toolsets, and a need's check measuring what it names (mqucifer/print-shop#37). No Docker.

In all three stained-glass runs the hanging requirement was settled on a stand-in: the frame's
bounds by `info`, or the whole part's `thin`. Each case here is made up in the test.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from print_shop.rounds import needs, skills, toolsets, transcript
from print_shop.rounds.run import Refused, Run
from tests.rounds_fakes import Scripted, tool
from tests.test_intake import BROKEN_DOWN

CORE = toolsets.CORE
GLASS = toolsets.STAINED_GLASS
REQUEST = (
    "A frame of three panes. At least 2 mm of wall round the hanging hole. At least 50% of each "
    "pane open to the light. Panes no thicker than 1.5 mm."
)


def need(command: str, measures: str | None = None, **more: Any) -> dict[str, Any]:
    # The quote is the need's own, beside `check`: inside it, it's refused with its place
    # (mqucifer/print-shop#145).
    quote = more.pop("quote", "At least 2 mm of wall round the hanging hole")
    check: dict[str, Any] = {"by": "bench", "command": command, **more}
    if measures is not None:
        check["measures"] = measures
    return {
        "id": "it",
        "what": "what it must do",
        "source": "request",
        "quote": quote,
        "check": check,
    }


def read(entry: dict[str, Any], toolset: toolsets.Toolset = GLASS) -> list[str]:
    return needs.read([entry], REQUEST, "", toolset)[1]


def test_a_hanging_wall_settled_on_a_stand_in_is_refused_naming_the_command_that_measures_it() -> (
    None
):
    """Lesson 22, `suncatcher-2`: the frame's bounds by `info`, where `wall` reads the hole."""
    for stand_in in ("info frame.step", "thin frame.step"):
        said = read(need(stand_in, "wall"))
        assert len(said) == 1
        assert "is about `wall`, the wall round one hole" in said[0]
        assert "`wall` does, as `wall FILE --hole X,Y,Z --min-wall W`" in said[0], said[0]
    assert read(need("wall frame.step --hole 20,43.5,2 --min-wall 2", "wall")) == []


def test_a_section_need_is_taken_on_slice_and_a_size_need_on_it_still_goes_to_info() -> None:
    """mqucifer/print-shop#101: on `eval-edges-5` a 2 mm wall need on `slice` was refused as
    `size`. A `section` need on `slice` is taken; a part's outer size is still `info`'s, and the
    refusal now says what `slice` does measure."""
    wall = need("slice box.step --at z=10", "section", number="cuts.0.pieces.0.least_width_mm",
                at_least=2)  # fmt: skip
    assert read(wall, toolsets.CORE) == []
    tabs = need("slice box.step --at z=10 --box east=20,-5,5,22.8,5,15", "section",
                number="cuts.0.places.east.whole_pieces", at_least=1)  # fmt: skip
    assert read(tabs, toolsets.CORE) == []
    (said,) = read(need("slice box.step --at z=10", "size"), toolsets.CORE)
    assert "`info` does, as `info FILE`. `slice` measures `section`" in said, said
    found, _ = needs.read([wall], REQUEST, "", toolsets.CORE)
    unnamed = {**wall, "check": {**wall["check"], "number": "cuts.0.places.west.pieces"}}
    (wrong,) = needs.numbers_wrong(needs.read([unnamed], REQUEST, "", toolsets.CORE)[0])
    assert "a place is read only for the command's own `--box NAME=" in wrong, wrong
    assert not needs.numbers_wrong(found)


def test_a_bench_need_says_what_it_measures_from_its_toolsets_list() -> None:
    said = read(need("wall frame.step --hole 1,2,3", None))
    assert "`check.measures` says what this need is about, one of: `size`" in said[0]
    assert "`light`, the share of each pane open" in said[0], "the kind's own are listed"
    assert "`light`" not in read(need("wall frame.step --hole 1,2,3", None), CORE)[0]
    wrong = read(need("info frame.step", "outline"))
    assert "`outline` isn't a measure of this run's toolset" in wrong[0]


def test_a_kinds_command_or_measure_in_a_run_without_that_kind_says_where_it_is() -> None:
    said = read(need("capture frame.step --pocket-z 2 --clearance 0.25 --pane-thickness 1",
                     "pane-hold"), CORE)  # fmt: skip
    assert "`capture` is in the stained glass toolset, and this run's is the core" in said[0]
    said = read(need("info frame.step", "light"), CORE)
    assert "`light` isn't a measure of this run's toolset: it's in the stained glass" in said[0]


def test_one_piece_is_read_with_its_flag() -> None:
    assert "with `--one-body`" in read(need("thin frame.step", "one-piece"))[0]
    assert read(need("thin frame.step --one-body", "one-piece")) == []
    assert read(need("thin frame.step", "printable")) == []


def test_a_load_need_given_lift_is_refused_naming_the_lift_measure() -> None:
    """mqucifer/print-shop#462: a `load` need on `load --lift` was told to find its limit and ask
    for it, where the lift is the `lift` measure's, which takes none (mqucifer/print-shop#170)."""
    furniture = toolsets.FURNITURE
    (said,) = read(need("load assembly.json --lift tile-br", "load"), furniture)
    assert "its `load` is given `--lift`: that reads `lift`, the joined parts lifted" in said, said
    assert "which takes no limit. Declare it `\"measures\": \"lift\"`, as " in said, said
    assert "`load assembly.json --lift PART`" in said, said
    assert "questions" not in said, "there's no limit to ask for"
    assert read(need("load assembly.json --lift tile-br", "lift"), furniture) == []
    # With a weight beside it too, which the bench refuses with `--lift`, it's still a lift.
    (both,) = read(need("load assembly.json --lift tile-br --weight 2 --at 1,2,3", "load",
                        quote="At least 2 mm of wall"), furniture)  # fmt: skip
    assert "Declare it `\"measures\": \"lift\"`" in both, both
    # A `load` need with no `--lift` is still told its limit is the request's.
    (weight,) = read(need("load assembly.json --at 1,2,3", "load"), furniture)
    assert "gives its limit, `--weight`, or a `number`" in weight and "`lift`" not in weight
    # The other way: a `lift` need given only a weight is told it reads `load` as it is.
    (lifted,) = read(need("load assembly.json --weight 2 --at 1,2,3", "lift"), furniture)
    assert "`lift` is read by `load` with `--lift`. As it is, `load` reads `load`" in lifted


@pytest.mark.parametrize(
    ("entry", "says"),
    [
        (need("light frame.step pane_a.step", "light", quote="each pane open to the light"),
         "gives its limit, `--min-open`, or a `number`"),
        (need("light frame.step pane_a.step --min-open 40", "light",
              quote="At least 50% of each pane open to the light"),
         "its limit 40 isn't in its quote"),
        (need("thickness pane_a.step", "pane-thickness", number="thickest_mm", at_most=1.2,
              quote="Panes no thicker than 1.5 mm"),
         "its limit 1.2 isn't in its quote"),
    ],
)  # fmt: skip
def test_a_limit_is_the_requests_never_a_default(entry: dict[str, Any], says: str) -> None:
    said = read(entry)
    assert len(said) == 1 and says in said[0], said


def test_a_limit_from_the_request_is_taken_as_an_option_or_a_number() -> None:
    light = need("light frame.step pane_a.step --min-open 50", "light",
                 quote="At least 50% of each pane open to the light")  # fmt: skip
    assert read(light) == []
    thick = need("thickness pane_a.step", "pane-thickness", number="thickest_mm", at_most=1.5,
                 quote="Panes no thicker than 1.5 mm")  # fmt: skip
    assert read(thick) == []
    chosen = {**light, "source": "chosen"}
    chosen.pop("quote")
    assert "its `source` is `request`, `answer`, `note` or `pick`" in read(chosen)[0]


def test_render_measures_nothing_and_old_needs_read_as_they_were() -> None:
    assert "doesn't measure that" in read(need("render frame.step", "size"))[0]
    # A run from before toolsets: no `measures`, any command, as it was.
    found, wrong = needs.read([need("info frame.step")], REQUEST, "", toolsets.EVERY)
    assert wrong == [] and found[0].measures == ""
    assert needs.load([{"id": "x", "what": "w", "source": "chosen", "by": "bench",
                        "command": "capture f.step"}])[0].measures == ""  # fmt: skip


def test_a_kind_is_named_as_a_request_writes_it() -> None:
    assert toolsets.named("Stained glass") is GLASS
    assert toolsets.named("stained_glass") is GLASS
    assert toolsets.named(None) is CORE and toolsets.named("  ") is CORE
    assert toolsets.named("ceramics") is CORE
    assert "kind, 'ceramics', has no toolset of its own" in CORE.said("ceramics")
    assert toolsets.of_run("stained-glass", toolsets=False) is toolsets.EVERY


#: A request in the set form whose `## Kind` loads the stained-glass toolset.
GLASS_REQUEST = f"""{REQUEST}

## Requirements

- At least 2 mm of wall round the hanging hole.

## Kind

stained-glass
"""


def started(root: Path, *turns: Any, request: str = REQUEST) -> tuple[Run, Scripted]:
    model = Scripted(*turns, [tool("blocked", reason="Out of turns.")])
    run = Run.start(root, "r", request, [], model, sleep=lambda _: None)
    return run, model


def replies(run: Run) -> list[dict[str, Any]]:
    return [e for e in transcript.events_of(run.session.events) if e["kind"] == "tool"]


def test_a_run_with_no_kind_has_the_core_only_and_says_so(tmp_path: Path) -> None:
    run, model = started(
        tmp_path,
        [tool("bench", command="capture frame.step --pocket-z 2")],
        [tool("skill", name="designing-stained-glass")],
        [tool("skill", name="using-the-bench")],
    )
    assert run.drive().name == "blocked"
    start = model.bodies[0]["messages"][1]["content"]
    assert "This run's toolset is the core: the bench commands `info`" in start
    assert "designing-stained-glass" not in start
    told = replies(run)
    assert told[0]["outcome"] == "failed" and told[0]["why"] == "not_in_toolset"
    assert "`capture` is in the stained glass toolset" in told[0]["reply"]
    assert told[1]["why"] == "unknown"
    # `using-the-bench` is the core's, given whole in the start (mqucifer/print-shop#61).
    assert told[2]["outcome"] == "ok" and "is in your first message, whole" in told[2]["reply"]
    kept = run.ledger.rows(
        "SELECT seq, at_call, name, file, found, how FROM skill_reads ORDER BY seq"
    )
    assert [dict(r) for r in kept] == [
        {"seq": 1, "at_call": 1, "name": "cadquery", "file": "cadquery/SKILL.md", "found": 1,
         "how": "given"},
        {"seq": 2, "at_call": 1, "name": "using-the-bench", "file": "bench/SKILL.md", "found": 1,
         "how": "given"},
        {"seq": 3, "at_call": 2, "name": "designing-stained-glass", "file": None, "found": 0,
         "how": "read"},
        {"seq": 4, "at_call": 3, "name": "using-the-bench", "file": "bench/SKILL.md", "found": 1,
         "how": "read"},
    ]  # fmt: skip
    toolset = json.loads(run.ledger.rows("SELECT toolset FROM runs")[0]["toolset"])
    assert toolset["kind"] is None and "capture" not in toolset["commands"]


def test_a_stained_glass_run_reads_its_skill_and_its_needs_measure_what_they_name(
    tmp_path: Path,
) -> None:
    """The request's `## Kind` loads the toolset: no stand-in sets it."""
    hang = {**need("info frame.step", "wall"), "id": "hang", "covers": ["R1"]}
    run, model = started(
        tmp_path,
        [tool("skill", name="designing-stained-glass")],
        [BROKEN_DOWN],
        [tool("needs", needs=[hang])],
        request=GLASS_REQUEST,
    )
    assert run.drive().name == "blocked"
    assert run.toolset is toolsets.STAINED_GLASS and run.state.kind == "stained-glass"
    start = model.bodies[0]["messages"][1]["content"]
    assert "This run's toolset is stained glass" in start and "`designing-stained-glass`" in start
    assert '<skill name="designing-stained-glass">\n# Designing stained glass' in start
    told = [e for e in replies(run) if e["name"] in ("skill", "needs")]
    assert told[0]["outcome"] == "ok" and "is in your first message, whole" in told[0]["reply"]
    assert told[1]["why"] == "misses", told[1]["reply"]
    assert "`wall` does, as `wall FILE --hole X,Y,Z --min-wall W`" in told[1]["reply"]
    kept = run.ledger.rows("SELECT file, how FROM skill_reads ORDER BY seq")
    assert [(r["file"], r["how"]) for r in kept] == [
        ("designing-stained-glass/SKILL.md", "given"),
        ("cadquery/SKILL.md", "given"),
        ("bench/SKILL.md", "given"),
        ("designing-stained-glass/SKILL.md", "read"),
    ]


def test_a_run_from_before_toolsets_keeps_every_command(tmp_path: Path) -> None:
    run, _ = started(tmp_path, [tool("questions", questions="Anything?")])
    assert run.drive().name == "questions"
    state = json.loads((run.folder / "state.json").read_text())
    del state["kind"], state["toolsets"]
    (run.folder / "state.json").write_text(json.dumps(state))
    again = Run.load(run.folder, Scripted(), sleep=lambda _: None)
    assert again.toolset is toolsets.EVERY
    assert again.tools._not_in_toolset("capture") is None
    bench = next(s for s in again.tools.specs if s["function"]["name"] == "bench")
    assert "`capture`" in bench["function"]["description"]


# The enclosure (mqucifer/print-shop#60)

ENCLOSURE = toolsets.ENCLOSURE
CASE_REQUEST = """A case for a board, its lid not loose, with its edges softened to 2 mm.

## Requirements

- Edges, corners and lid softened to at least 2 mm.

## Kind

enclosure
"""


def test_an_edge_need_takes_its_radius_from_the_request() -> None:
    def read_case(entry: dict[str, Any]) -> list[str]:
        return needs.read([entry], CASE_REQUEST, "", ENCLOSURE)[1]

    quote = "Edges, corners and lid softened to at least 2 mm"
    assert read_case(need("edges base.step lid.step --min-radius 2", "edges", quote=quote)) == []
    assert "its limit 1 isn't in its quote" in read_case(
        need("edges base.step lid.step --min-radius 1", "edges", quote=quote)
    )[0]
    assert "gives its limit, `--min-radius`" in read_case(
        need("edges base.step lid.step", "edges", quote=quote)
    )[0]
    assert "`edges` doesn't measure that: `clearance` does" in read_case(
        need("edges base.step --min-radius 2", "fit", quote=quote)
    )[0]
    # In a run without the kind, the command and the measure say where they are.
    said = needs.read([need("edges base.step --min-radius 2", "edges", quote=quote)],
                      CASE_REQUEST, "", CORE)[1]  # fmt: skip
    assert "`edges` is in the enclosure toolset, and this run's is the core" in said[0]


def test_an_enclosure_run_loads_its_toolset_and_skill(tmp_path: Path) -> None:
    """The request's `## Kind` loads `edges` and `designing-enclosures`; a core run refuses
    `edges`, naming the toolset it's in."""
    run, model = started(
        tmp_path,
        [tool("skill", name="designing-enclosures")],
        [tool("skill", name="softening-edges")],
        request=CASE_REQUEST,
    )
    assert run.drive().name == "blocked"
    assert run.toolset is ENCLOSURE and run.state.kind == "enclosure"
    start = model.bodies[0]["messages"][1]["content"]
    assert "This run's toolset is enclosure" in start and "`designing-enclosures`" in start
    # The kind's skill is required, so it's whole in the start, and a read of it points there
    # (mqucifer/print-shop#61).
    assert '<skill name="designing-enclosures">\n# Designing enclosures' in start
    told = [e for e in replies(run) if e["name"] == "skill"]
    assert told[0]["outcome"] == "ok"
    assert '`<skill name="designing-enclosures">`' in told[0]["reply"]
    assert told[1]["outcome"] == "ok" and "# Softening edges" in told[1]["reply"]
    bench = next(s for s in run.tools.specs if s["function"]["name"] == "bench")
    assert "`edges`" in bench["function"]["description"]
    core, _ = started(tmp_path / "core", [tool("bench", command="edges base.step")])
    assert core.drive().name == "blocked"
    refused = replies(core)[0]
    assert refused["why"] == "not_in_toolset"
    assert "`edges` is in the enclosure toolset" in refused["reply"]


# An enclosure that carries a load (mqucifer/print-shop#512)

FURNITURE = toolsets.FURNITURE
CLIP_REQUEST = """A clip-on holder that snaps onto a bar, with a fin a cushion pushes sideways.

## Requirements

- The fin holds a 2 kg push from the side.
- Its edges rounded to at least 1 mm where skin touches.

## Kind

enclosure
"""
PUSH = "The fin holds a 2 kg push from the side"


def test_an_enclosure_has_load_and_fit_bed_as_furniture_has_them() -> None:
    """A clip has edges skin touches and a fin a cushion pushes on: the enclosure kind reads both,
    `load` and `fit-bed` with furniture's own measures, limits and checks."""
    assert ENCLOSURE.added == ("edges", "load", "fit-bed")
    assert set(ENCLOSURE.added) <= set(needs.COMMANDS)
    for name in ("load", "lift", "bed-fit"):
        assert ENCLOSURE.measure(name) == FURNITURE.measure(name), name
    load = ENCLOSURE.measure("load")
    assert load is not None and load.limited and load.limits == ("--weight",)
    assert ENCLOSURE.said("enclosure").startswith(
        "This run's toolset is enclosure: the core's bench commands and `edges`, `load`, "
        "`fit-bed`, and the `designing-enclosures` skill"
    )
    assert ENCLOSURE.line("enclosure").endswith("`fit-on`, `bend`, `edges`, `load`, `fit-bed`.")
    assert toolsets.homes("load") == (ENCLOSURE, FURNITURE) == toolsets.homes("fit-bed")
    assert toolsets.homes("edges") == (ENCLOSURE,) and toolsets.homes("info") == ()
    # Its skill points to furniture's for how to use them, so a run can read that one.
    assert "designing-furniture" in skills.registry(ENCLOSURE.skills)
    body = skills.registry(ENCLOSURE.skills)["designing-enclosures"][1]
    assert "**A part that carries a load.**" in body
    assert "`load clip.json --weight W --at X,Y,Z --toward DIR`" in body
    assert "The skill `designing-furniture` says what the assembly file holds" in body


def test_a_load_need_under_the_enclosure_kind_takes_its_figure_from_the_request() -> None:
    def read_clip(entry: dict[str, Any], toolset: toolsets.Toolset = ENCLOSURE) -> list[str]:
        return needs.read([entry], CLIP_REQUEST, "", toolset)[1]

    pushed = "load clip.json --weight 2 --at 10,0,30 --toward -x"
    assert read_clip(need(pushed, "load", quote=PUSH)) == []
    assert "its limit 3 isn't in its quote" in read_clip(
        need("load clip.json --weight 3 --at 10,0,30 --toward -x", "load", quote=PUSH)
    )[0]
    assert "a `load` need gives its limit, `--weight`" in read_clip(
        need("load clip.json --at 10,0,30", "load", quote=PUSH)
    )[0]
    assert read_clip(need("fit-bed clip.json", "bed-fit", quote=PUSH)) == []
    assert read_clip(need("load clip.json --lift clip", "lift", quote=PUSH)) == []
    edges = "Its edges rounded to at least 1 mm where skin touches"
    assert read_clip(need("edges clip.step --min-radius 1", "edges", quote=edges)) == []
    # A run without either kind is told both have it.
    (said,) = read_clip(need(pushed, "load", quote=PUSH), CORE)
    assert "`load` is in the enclosure and furniture toolsets, and this run's is the core" in said
    (said,) = read(need("info frame.step", "load"))
    assert "`load` isn't a measure of this run's toolset: it's in the enclosure and " in said


def test_an_enclosure_run_names_load_and_fit_bed_in_its_start_and_its_bench_tool(
    tmp_path: Path,
) -> None:
    run, model = started(
        tmp_path, [tool("skill", name="designing-furniture")], request=CLIP_REQUEST
    )
    assert run.toolset is ENCLOSURE
    for command in ("edges", "load", "fit-bed"):
        assert run.tools._not_in_toolset(command) is None, command
    assert run.state.toolset_line is not None
    assert run.state.toolset_line.endswith("`edges`, `load`, `fit-bed`.")
    assert run.drive().name == "blocked"
    start = model.bodies[0]["messages"][1]["content"]
    assert "the core's bench commands and `edges`, `load`, `fit-bed`, and the" in start
    assert "**A part that carries a load.**" in start, "its skill is whole in the start"
    bench = next(s for s in run.tools.specs if s["function"]["name"] == "bench")
    for command in ("`edges`", "`load`", "`fit-bed`"):
        assert command in bench["function"]["description"], command
    (read_it,) = [e for e in replies(run) if e["name"] == "skill"]
    assert read_it["outcome"] == "ok" and "# Designing furniture" in read_it["reply"]
    core, _ = started(tmp_path / "core", [tool("bench", command="load clip.json --weight 2")])
    assert core.drive().name == "blocked"
    refused = replies(core)[0]
    assert refused["why"] == "not_in_toolset"
    assert "`load` is in the enclosure and furniture toolsets" in refused["reply"]


# A kind's toolset, said at the start (mqucifer/print-shop#445)

#: A request whose kind is a base kind with a qualifier, as docs/rounds.md offers one to mark an
#: assembly run.
ASSEMBLY_REQUEST = """Two given blocks, bolted face to face, under 5 kg on the top one.

## Requirements

- It holds 5 kg on the top block.

## Kind

furniture-assembly
"""


def test_a_base_kind_with_a_qualifier_takes_the_base_kinds_toolset() -> None:
    for kind in ("furniture-assembly", "Furniture assembly", "outdoor-furniture"):
        assert toolsets.named(kind) is FURNITURE, kind
        assert toolsets.refusal(kind) is None, kind
    assert toolsets.named("stained-glass-lamp") is GLASS
    assert "load" in FURNITURE.commands and "fit-bed" in FURNITURE.commands
    said = FURNITURE.said("furniture-assembly")
    assert said.startswith("The request's kind, 'furniture-assembly', is furniture with a")
    assert "`load`, `fit-bed`" in said
    assert FURNITURE.said("furniture").startswith("This run's toolset is furniture")
    # Part of a kind's words isn't the kind: `glass` alone isn't stained glass.
    assert toolsets.named("glass-lamp") is CORE and toolsets.refusal("glass-lamp")


@pytest.mark.parametrize(
    ("kind", "why"),
    [
        ("ceramics", "has no toolset"),
        ("assembly", "has no toolset"),
        ("stained-glass-enclosure", "names more than one kind's toolset, `stained-glass`, "
                                    "`enclosure`"),
    ],
)  # fmt: skip
def test_a_kind_that_names_no_toolset_is_refused_at_start_naming_those_that_do(
    tmp_path: Path, kind: str, why: str
) -> None:
    request = ASSEMBLY_REQUEST.replace("furniture-assembly", kind)
    with pytest.raises(Refused) as refused:
        started(tmp_path, request=request)
    said = str(refused.value)
    assert said.startswith(f"the request's `## Kind`, `{kind}`, {why}"), said
    assert "so it would get the core toolset, without any kind's own bench commands" in said
    assert "`load`, `fit-bed`" in said
    assert "The kinds with a toolset are `stained-glass`, `enclosure`, `furniture`" in said
    assert "such as `furniture-assembly`" in said and "leave `## Kind` out for the core" in said
    assert not (tmp_path / "r").exists(), "refused before anything is made"
    # No kind is the core, as the request means it.
    assert toolsets.refusal(None) is None and toolsets.refusal(" ") is None


def test_a_furniture_assembly_run_has_load_and_fit_bed_and_keeps_its_toolset_line(
    tmp_path: Path,
) -> None:
    run, model = started(tmp_path, request=ASSEMBLY_REQUEST)
    assert run.state.kind == "furniture-assembly" and run.toolset is FURNITURE
    assert run._assembly_run_by() == "kind"
    for command in ("load", "fit-bed"):
        assert run.tools._not_in_toolset(command) is None, command
    bench = next(s for s in run.tools.specs if s["function"]["name"] == "bench")
    assert "`load`" in bench["function"]["description"]
    line = (
        "Kind `furniture-assembly`: the furniture toolset, bench commands `info`, `clearance`, "
        "`readback`, `rays`, `thin`, `wall`, `pause`, `params`, `render`, `layout`, `faces`, "
        "`slice`, `fit-on`, `bend`, `load`, `fit-bed`."
    )
    assert run.state.toolset_line == line
    assert json.loads((run.folder / "state.json").read_text())["toolset_line"] == line
    kept = json.loads(run.ledger.rows("SELECT toolset FROM runs")[0]["toolset"])
    assert kept["kind"] == "furniture" and kept["line"] == line
    assert run.drive().name == "blocked"
    start = model.bodies[0]["messages"][1]["content"]
    assert "The request's kind, 'furniture-assembly', is furniture with a qualifier" in start
    assert '<skill name="designing-furniture">' in start
    # It's kept on a resume, as the start said it.
    again = Run.load(run.folder, Scripted(), sleep=lambda _: None)
    assert again.toolset is FURNITURE and again.state.toolset_line == line
    # A run with no kind has the core, and its line says so.
    core, _ = started(tmp_path / "core")
    assert core.state.toolset_line is not None
    assert core.state.toolset_line.startswith("Kind none: the core toolset, bench commands `info`")


ROUNDS = Path(__file__).parents[1] / "scripts" / "rounds.py"


def _rounds_cli(monkeypatch: pytest.MonkeyPatch, *words: str) -> int:
    """`scripts/rounds.py` with no model, LiteLLM or settings: a run's start, ended before its
    first call."""
    spec = importlib.util.spec_from_file_location("rounds_cli_toolsets", ROUNDS)
    assert spec is not None and spec.loader is not None
    rounds = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rounds)
    monkeypatch.setattr(rounds, "Sender", lambda: object())
    monkeypatch.setattr(rounds, "_ready", lambda send: None)
    monkeypatch.setattr(rounds, "_offering", lambda run, opted_in=False: None)
    monkeypatch.setattr(rounds, "what_next", lambda run, ending: "")
    monkeypatch.setattr(rounds.signal, "signal", lambda *_: None)
    monkeypatch.setattr(Run, "drive", lambda self: SimpleNamespace(name="blocked"))
    monkeypatch.setattr(sys, "argv", ["rounds.py", *words])
    return int(rounds.main())


def test_start_prints_the_toolset_line_and_refuses_a_kind_with_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    asked = tmp_path / "request.md"
    asked.write_text(ASSEMBLY_REQUEST)
    root = tmp_path / "runs"
    _rounds_cli(monkeypatch, "--root", str(root), "start", "r", "--request", str(asked))
    printed = capsys.readouterr().out
    assert printed.startswith("Kind `furniture-assembly`: the furniture toolset, bench commands")
    assert "`load`, `fit-bed`." in printed.splitlines()[0]
    asked.write_text(ASSEMBLY_REQUEST.replace("furniture-assembly", "assembly"))
    code = _rounds_cli(monkeypatch, "--root", str(root), "start", "s", "--request", str(asked))
    out = capsys.readouterr()
    assert code == 3 and out.out == ""
    assert out.err.startswith("refused: the request's `## Kind`, `assembly`, has no toolset")
    assert not (root / "s").exists()


def test_a_run_from_before_resumed_onto_its_base_kinds_toolset_is_told_and_reads_its_skill(
    tmp_path: Path,
) -> None:
    """mqucifer/print-shop#445: a `furniture-assembly` run started before this had the core, and
    its conversation's first message was built with it. Resumed, it has furniture's toolset, so
    it's told once of `load`, `fit-bed` and `designing-furniture`, and `skill` gives that skill
    whole rather than saying it's in the first message. A restart from the record builds a start
    with it."""
    run, model = started(tmp_path)
    assert run.drive().name == "blocked"
    assert "This run's toolset is the core" in model.bodies[0]["messages"][1]["content"]
    # As a run started before this kept it: its kind, and no start toolset or line.
    state = json.loads((run.folder / "state.json").read_text())
    state["kind"] = "furniture-assembly"
    state["form"]["kind"] = "furniture-assembly"
    for kept in ("start_toolset", "toolset_told", "toolset_line"):
        del state[kept]
    (run.folder / "state.json").write_text(json.dumps(state))
    model = Scripted(
        [tool("skill", name="designing-furniture")],
        [tool("skill", name="cadquery")],
        [tool("blocked", reason="Out of turns.")],
    )
    again = Run.load(run.folder, model, sleep=lambda _: None)
    assert again.toolset is FURNITURE and again._start_toolset() is CORE
    told = again.resume()
    assert told[0].startswith(
        "The run's toolset changed since its conversation began, from the core: Kind "
        "`furniture-assembly`: the furniture toolset, bench commands `info`"
    ), told
    assert told[0].endswith("The model is told, and `skill` gives `designing-furniture` whole.")
    assert again.drive().name == "blocked"
    said = model.bodies[0]["messages"][-1]["content"]
    assert said.startswith("Your toolset has changed since this conversation began: this run's "
                           "is furniture now, where your first message said the core.")  # fmt: skip
    assert "It adds the bench commands `load`, `fit-bed`, in the `bench` tool's" in said
    assert "`designing-furniture`, which say how to use them" in said
    bench = next(t for t in model.bodies[0]["tools"] if t["function"]["name"] == "bench")
    assert "`load`" in bench["function"]["description"]
    skill, core = [e for e in replies(again) if e["name"] == "skill"][-2:]
    assert skill["outcome"] == "ok" and "# Designing furniture" in skill["reply"], skill
    assert "in your first message" not in skill["reply"]
    assert "is in your first message, whole" in core["reply"], "the core's are there"
    kept = json.loads((run.folder / "state.json").read_text())
    assert (kept["start_toolset"], kept["toolset_told"]) == (None, "furniture")
    assert kept["toolset_line"].startswith("Kind `furniture-assembly`: the furniture toolset")
    # Said once: a second resume says nothing of it.
    later = Run.load(run.folder, Scripted(), sleep=lambda _: None)
    assert not any("toolset" in line for line in later.resume())
    # A start built again from the record holds the skill whole, and `skill` points there.
    later._from_the_record()
    assert later.state.start_toolset == "furniture" and later._start_toolset() is FURNITURE
    assert "is in your first message, whole" in later.tools._skill(
        {"name": "designing-furniture"}
    ).reply


def test_a_run_started_now_isnt_told_its_toolset_changed(tmp_path: Path) -> None:
    run, _ = started(tmp_path, request=ASSEMBLY_REQUEST)
    assert run.drive().name == "blocked" and run.state.start_toolset == "furniture"
    again = Run.load(run.folder, Scripted(), sleep=lambda _: None)
    assert not any("toolset" in line for line in again.resume())
    assert again.tools.in_start == frozenset(FURNITURE.required)
