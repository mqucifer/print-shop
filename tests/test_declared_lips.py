"""The request's lip rule in `glass` (mqucifer/print-shop#400), with no image: declared, the
harness's own `capture` reads at it, beside `--raised-faces` on a flush frame; undeclared, it
reads as before and the stop says `capture`'s own rule was used; a rule the request doesn't give
is refused. `test_bench.py` and `test_flush_glass_bench.py` read planted frames at it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from print_shop.rounds import judge, standing, tools, toolsets
from tests.test_flush_glass import ENTRY as FLUSH
from tests.test_flush_glass import PART as FLUSH_PART

FLAT = {"frame": "frame.step", "panes": ["pane.step"], "pocket_z": 2, "clearance": 0.25,
        "pane_thickness": 1}  # fmt: skip
RULE = {"full_rim": 1.2, "least_rim": 0.55, "min_visible": 60}
TODAY = "capture frame.step --pocket-z 2 --clearance 0.25 --pane-thickness 1 --panes 1"
REQUEST = "Each rim is 1.2 mm, never under 0.55 mm, so that 60% of every pane shows."


def _read(tmp_path: Path, entry: dict[str, Any], part: list[str]) -> list[standing.Glass] | str:
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    for name in part:
        (work / name).write_text("x")
    return standing.read([entry], part, work)


def _one(tmp_path: Path, entry: dict[str, Any], part: list[str] | None = None) -> standing.Glass:
    found = _read(tmp_path, entry, part or ["frame.step", "pane.step"])
    assert isinstance(found, list), found
    return found[0]


def _hold(command: str, passed: bool = True) -> judge.Standing:
    return judge.Standing(standing.HOLD, "frame.step", command, passed, False, "OK", "held")


def test_an_undeclared_rule_reads_as_today_and_the_stop_says_capture_s_own_was_used(
    tmp_path: Path,
) -> None:
    one = _one(tmp_path, FLAT)
    assert one.rims is None
    assert one.commands()[standing.HOLD] == TODAY
    assert not set(standing.RIM_KEYS) & set(one.plain()), "kept as before"
    assert standing.load([one.plain()]) == [one]
    said = standing.said([_hold(TODAY)])
    assert said == [
        f"- `{TODAY}`, ok: held",
        "- `capture` read `frame.step` at its own lip rule, 0.4 mm after play, as `glass` gives "
        "no `full_rim`, `least_rim` and `min_visible` from the request.",
    ]
    light = judge.Standing(standing.LIGHT, "frame.step", "light frame.step", True, False, "", "")
    assert len(standing.said([light])) == 1, "only `capture` is said so"
    assert len(standing.said([_hold(f"{TODAY} --min-lip 0.3")])) == 1, "a need's own lip"


def test_a_declared_rule_is_passed_to_capture_and_kept(tmp_path: Path) -> None:
    one = _one(tmp_path, {**FLAT, **RULE})
    assert one.rims == (1.2, 0.55, 60.0)
    command = one.commands()[standing.HOLD]
    assert command == f"{TODAY} --full-rim 1.2 --least-rim 0.55 --min-visible 60"
    assert standing.load([one.plain()]) == [one], "kept and read back the same"
    assert standing.said([_hold(command)]) == [f"- `{command}`, ok: held"]
    pause = one.commands()[standing.INSERT]
    assert pause == _one(tmp_path, FLAT).commands()[standing.INSERT], "pause reads no rim"


def test_a_flush_frame_carries_the_rule_beside_its_raised_faces(tmp_path: Path) -> None:
    one = _one(tmp_path, {**FLUSH, **RULE}, FLUSH_PART)
    assert one.flush and one.rims == (1.2, 0.55, 60.0)
    assert one.commands()[standing.HOLD].endswith(
        "--panes 1 --full-rim 1.2 --least-rim 0.55 --min-visible 60 --raised-faces "
        "pane_blue.step --face-play 0.25"
    )
    assert standing.load([one.plain()]) == [one]


@pytest.mark.parametrize(
    ("change", "says"),
    [
        ({"min_visible": None}, "takes all three figures, each over 0: `min_visible`"),
        ({"least_rim": "wide"}, "takes all three figures, each over 0: `least_rim`"),
        ({"least_rim": 0.25}, "`least_rim` is more than the play, 0.25 mm, and no more than"),
        ({"least_rim": 1.3}, "`least_rim` is more than the play"),
        ({"min_visible": 100}, "`min_visible` is a share in percent, under 100"),
    ],
)
def test_a_rule_short_of_a_figure_or_out_of_order_is_refused(
    tmp_path: Path, change: dict[str, Any], says: str
) -> None:
    entry = {k: v for k, v in {**FLAT, **RULE, **change}.items() if v is not None}
    found = _read(tmp_path, entry, ["frame.step", "pane.step"])
    assert isinstance(found, str) and says in found, found
    assert '"full_rim": 1.2, "least_rim": 0.55, "min_visible": 60' in found


def test_a_rule_the_request_doesnt_give_is_refused_and_one_it_gives_is_taken(
    tmp_path: Path,
) -> None:
    one = _one(tmp_path, {**FLAT, **RULE})
    assert standing.rims_unsaid([one], REQUEST) == ""
    assert standing.rims_unsaid([one], "A rim from 0.55 to 1.2 mm, and 60% visible.") == ""
    looser = _one(tmp_path, {**FLAT, **RULE, "least_rim": 0.45})
    said = standing.rims_unsaid([looser], REQUEST)
    assert "`frame.step`'s lip rule has `least_rim` 0.45 mm, which the request doesn't give" in (
        said
    )
    assert "`min_visible` 60 %" in standing.rims_unsaid([one], "Each rim is 1.2 mm, or 0.55 mm.")
    assert "`full_rim` 1.2 mm" in standing.rims_unsaid([one], "1.2 %, 0.55 mm and 60%")
    assert standing.rims_unsaid([_one(tmp_path, FLAT)], "") == "", "no rule, nothing to give"


def test_ask_s_help_names_the_rule_s_three_fields() -> None:
    by_name = {s["function"]["name"]: s["function"] for s in tools.specs(toolsets.STAINED_GLASS)}
    said = by_name["ask"]["parameters"]["properties"]["glass"]["description"]
    assert "`full_rim`, `least_rim` (mm before play) and `min_visible` (%)" in said
