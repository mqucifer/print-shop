"""The settings study's tools: one name for one idea, and a refusal that says where a stray
argument belongs (mqucifer/print-shop#504).

In a Qwen4 trial about one study call in four was refused: `read` given `reason`, `recommend`'s
name for the model's reason, where it took `why`; given `candidate`, `recommend`'s; and given
`pattern` at its top level, where its settings were nested and a region's weren't.
"""

from __future__ import annotations

import json
import re
from typing import Any

from print_shop.study import candidate as candidate_module
from print_shop.study.loop import (
    _LOOK,
    _MEASURE,
    _SYSTEM,
    REASON,
    REFUSAL_CHARS,
    TOOLS,
    StudyLoop,
    StudyPart,
    _strays,
    _tools,
    run,
)
from tests.test_settings_study import (  # noqa: F401 - `part` is a fixture
    THREE_WALLS,
    WAIT,
    Model,
    part,
)

RECOMMEND = ("recommend", {"recommended": "c1", "reason": "it passes for the least"})


def _by_name() -> dict[str, dict[str, Any]]:
    return {t["function"]["name"]: t["function"]["parameters"] for t in TOOLS}


def _places() -> list[tuple[str, str, dict[str, Any]]]:
    """Every argument of every study tool, where it's given: the tool, the argument's path in
    it (`read`, `read.regions[]`) and its schema."""
    found = []
    for tool, params in _by_name().items():
        for name, spec in params["properties"].items():
            found.append((tool, name, spec))
            for inner, held in spec.get("items", {}).get("properties", {}).items():
                found.append((f"{tool}.{name}[]", inner, held))
    return found


def _region() -> dict[str, Any]:
    return dict(_by_name()["read"]["properties"]["regions"]["items"])


# The schemas


def test_every_study_tool_gives_the_models_reason_as_reason() -> None:
    by = _by_name()
    assert REASON == "reason"
    assert by["read"]["required"] == ["reason"]
    assert "reason" in _region()["properties"]
    assert by["recommend"]["required"] == ["recommended", "reason"]
    assert [(tool, name) for tool, name, _ in _places() if name == "why"] == []


def test_no_argument_name_is_two_ideas_nor_an_idea_two_names() -> None:
    """`margin` was a joint region's depth and, in every tool's words, a figure's room under its
    limit; `candidate` was `recommend`'s choice and what `read` queues; `settings` nested `read`'s
    own where a region's were at its top level. None is an argument now, and a name given in
    several places is given the same way in each."""
    places = _places()
    names = {name for _, name, _ in places}
    assert not names & {"why", "margin", "settings", "candidate"}
    shapes: dict[str, set[str]] = {}
    for _, name, spec in places:
        shapes.setdefault(name, set()).add(repr({k: spec[k] for k in ("type", "enum")
                                                  if k in spec}))
    assert {n: s for n, s in shapes.items() if len(s) > 1} == {}, "one name, one shape"
    region = _region()["properties"]
    assert "depth" in region and region["depth"]["type"] == "number"


def test_reads_settings_are_at_its_top_level_as_a_regions_are() -> None:
    read = _by_name()["read"]["properties"]
    region = _region()["properties"]
    for setting in candidate_module.OWN:
        assert read[setting] == region[setting], setting
    assert read["pattern"] == _by_name()["published"]["properties"]["pattern"]


def test_the_schemas_are_what_the_code_reads() -> None:
    by = _by_name()
    assert set(by["read"]["properties"]) == set(candidate_module.READ)
    assert set(_region()["properties"]) == candidate_module._REGION | candidate_module._JOINT
    assert set(by["recommend"]["properties"]) == {"recommended", "reason", "lessons"}
    # Every object refuses what it doesn't name, as the code does.
    assert all(p["additionalProperties"] is False for p in by.values())
    assert _region()["additionalProperties"] is False


# The refusal


def test_an_argument_another_tool_takes_is_refused_naming_that_tool() -> None:
    said = _strays("read", {"reason": "r", "recommended": "c1"}, TOOLS)
    assert said == (
        "refused: `read` wasn't run: it doesn't take `recommended`. It takes `reason`, `rank`, "
        "`walls`, `top`, `bottom`, `infill`, `pattern`, `infill_angle`, `wall_sequence`, `turn`, "
        "`regions`. `recommended` is `recommend`'s.")


def test_a_setting_given_where_none_is_taken_names_every_place_it_is() -> None:
    said = _strays("wait", {"pattern": "gyroid"}, TOOLS)
    assert said == ("refused: `wait` wasn't run: it doesn't take `pattern`. It takes nothing. "
                    "`pattern` is `published`'s and `read`'s, and goes in each of `read`'s "
                    "`regions`.")


def test_a_regions_own_given_to_read_says_it_goes_in_each_region() -> None:
    said = _strays("read", {"reason": "r", "box": [[0, 0, 0], [1, 1, 1]]}, TOOLS)
    assert said.endswith("`box` goes in each of `read`'s `regions`.")


def test_reads_own_given_in_a_region_says_its_reads_own() -> None:
    said = _strays("read", {"reason": "r", "regions": [
        {"joints": "all", "walls": 3}, {"box": [[0, 0, 0], [1, 1, 1]], "walls": 3, "rank": 1}]},
        TOOLS)
    assert said == (
        "refused: `read` wasn't run: its region 2 doesn't take `rank`. Each of its `regions` takes "
        "`name`, `reason`, `joints`, `depth`, `faces`, `box`, `cylinder`, `layers`, `walls`, "
        "`top`, `bottom`, `infill`, `pattern`, `infill_angle`. `rank` is `read`'s own, beside "
        "`regions`.")


def test_an_argument_no_tool_takes_is_still_refused() -> None:
    """Never loosened: what no tool takes is refused as any stray, naming none."""
    said = _strays("read", {"colour": "red", "walls": 3, "reason": "r"}, TOOLS)
    assert said.startswith("refused: `read` wasn't run: it doesn't take `colour`. It takes "
                           "`reason`,")
    assert said.endswith("`regions`."), "no tool takes it, so none is named"
    assert _strays("recommend", {"recommended": "c1", "reason": "r",
                                 "lessons": [{"text": "t", "shown_by": [], "why": "w"}]}, TOOLS
                   ).startswith("refused: `recommend` wasn't run: its lesson 1 doesn't take `why`")


def test_an_argument_it_needs_left_out_is_refused_saying_so() -> None:
    said = _strays("recommend", {"recommended": "c1"}, TOOLS)
    assert said == ("refused: `recommend` wasn't run: it needs `reason`. It takes `recommended`, "
                    "`reason`, `lessons`.")
    assert _strays("read", {"walls": 3}, TOOLS).startswith(
        "refused: `read` wasn't run: it needs `reason`.")


def test_a_call_of_the_tools_shape_is_not_refused() -> None:
    assert _strays("read", {"reason": "r", "walls": 3, "pattern": "gyroid", "regions": [
        {"joints": "all", "depth": 2, "faces": True, "reason": "r", "walls": 2},
        {"box": [[0, 0, 0], [1, 1, 1]], "name": "b", "reason": "r", "infill": 40}]}, TOOLS) == ""
    assert _strays("recommend", {"recommended": "c1", "reason": "r",
                                 "lessons": ["words alone", {"text": "t", "shown_by": ["c1"]}]},
                   TOOLS) == ""


def test_a_tool_not_on_offer_isnt_named_as_taking_it(part: StudyPart) -> None:  # noqa: F811
    """Where the study can't measure, `measure` isn't offered, so `points` is no tool's."""
    offered = _tools(part)
    assert "measure" not in [t["function"]["name"] for t in offered]
    assert _strays("read", {"reason": "r", "points": [[0, 0, 0]]}, offered).endswith(
        "`regions`.")


def test_the_trials_slips_are_refused_unrun_and_the_next_try_reads(
    part: StudyPart,  # noqa: F811
) -> None:
    """The trial's refused `read`s, through the loop: each is refused before anything's queued,
    saying what `read` takes, and the model's next try is read."""
    slips: list[tuple[str, dict[str, Any]]] = [
             ("read", {"reason": "r", "recommended": "c1", "walls": 3}),
             ("read", {"why": "w", "walls": 3}),
             ("read", {"reason": "r", "settings": {"walls": 3}})]
    model = Model(slips, [THREE_WALLS, WAIT],
                  [("read", {"reason": "between", "walls": 4, "pattern": "grid"}), WAIT],
                  [RECOMMEND])
    result = run(StudyLoop(strategy=None, chat=model), part)
    reads = [c.result for c in result.calls if c.tool == "read"]
    assert reads[0].endswith("`recommended` is `recommend`'s.")
    assert "it doesn't take `why`. It takes `reason`," in reads[1]
    assert "it doesn't take `settings`." in reads[2]
    assert all(r.startswith("refused: `read` wasn't run") for r in reads[:3])
    assert [r.candidate.name for r in result.readings] == ["defaults", "c1", "c2"]
    assert result.readings[2].candidate.settings.pattern == "grid", "at read's top level"
    assert result.recommended == "c1"


def test_an_old_name_is_refused_saying_its_new_one() -> None:
    """Still refused, never read as its new name: the refusal says what it is now, and where
    that's taken where it isn't here."""
    assert _strays("read", {"why": "w"}, TOOLS).endswith(
        "It takes `reason`, `rank`, `walls`, `top`, `bottom`, `infill`, `pattern`, "
        "`infill_angle`, `wall_sequence`, `turn`, `regions`. `why` is now `reason`.")
    assert _strays("recommend", {"candidate": "c1", "reason": "r"}, TOOLS).endswith(
        "It takes `recommended`, `reason`, `lessons`. `candidate` is now `recommended`.")
    assert _strays("read", {"reason": "r", "candidate": "c1"}, TOOLS).endswith(
        "`candidate` is now `recommended`, which is `recommend`'s.")
    assert _strays("read", {"reason": "r", "regions": [{"joints": "all", "margin": 2,
                                                         "walls": 3}]}, TOOLS).endswith(
        "`margin` is now `depth`.")
    assert _strays("read", {"reason": "r", "margin": 2}, TOOLS).endswith(
        "`margin` is now `depth`, which goes in a region round joints, in `read`'s `regions`.")
    assert _strays("read", {"reason": "r", "settings": {"walls": 3}}, TOOLS).endswith(
        "`settings` is no more: give each setting at the top level, as a region's are.")


def test_what_only_a_region_round_joints_takes_is_pointed_there() -> None:
    assert _strays("read", {"reason": "r", "depth": 2}, TOOLS).endswith(
        "`depth` goes in a region round joints, in `read`'s `regions`.")
    assert _strays("read", {"reason": "r", "layers": [0, 2]}, TOOLS).endswith(
        "`layers` goes in each of `read`'s `regions`.")


def test_a_refusal_is_cut_to_the_loops_length() -> None:
    strays = {f"stray_{k}_{'x' * 40}": k for k in range(20)}
    said = _strays("read", {"reason": "r", **strays}, TOOLS)
    assert len(said) == REFUSAL_CHARS == 600
    assert said.startswith("refused: `read` wasn't run: it doesn't take `stray_0_")


#: A retired argument, as the model would be told to write it: quoted or in backticks.
_OLD = re.compile(r"[`\"](why|margin|settings|candidate)[`\"]")


def test_no_instruction_or_description_names_a_retired_argument(
    part: StudyPart,  # noqa: F811
) -> None:
    """The first message told the model to write `"margin": MM` round a joint, which `read` now
    refuses: the words the model's given, its instructions, its first message and each tool's
    description, name only what the tools take. A joint region's own words say how deep it is,
    so margin keeps one meaning, a figure's room under its limit."""
    words = [_SYSTEM, _LOOK, _MEASURE]
    words += [t["function"]["description"] for t in TOOLS]
    words += [json.dumps(t["function"]["parameters"]) for t in TOOLS]
    model = Model([THREE_WALLS, WAIT], [("read", {"reason": "b", "walls": 4}), WAIT],
                  [RECOMMEND])
    run(StudyLoop(strategy=None, chat=model), part)
    first = model.shown[0]
    assert [m["role"] for m in first[:2]] == ["system", "user"]
    words += [first[0]["content"], first[1]["content"]]
    assert [_OLD.findall(w) for w in words if _OLD.search(w)] == []
    user = first[1]["content"]
    assert '{"joints": [NAME], "depth": MM, "faces": true, "reason": "...", ...settings}' in user
    assert "bar+post-bolt-1: round the" in user and "mm deep" in user
    assert "mm margin" not in user
