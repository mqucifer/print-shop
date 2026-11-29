"""The person's lip rule for stained glass's own `capture` (mqucifer/print-shop#400), with no
image: set with `--glass-lips`, the harness reads every frame at it, beside `--raised-faces` on a
flush frame; unset, it reads as before; a `glass` giving one is refused, as the model's figure
would loosen the check. `test_bench.py` and `test_flush_glass_bench.py` read planted frames."""

from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path
from typing import Any

import pytest

from print_shop.rounds import judge, standing
from print_shop.rounds.needs import Need, Reading
from tests.test_flush_glass import ENTRY as FLUSH
from tests.test_flush_glass import PART as FLUSH_PART

FLAT = {"frame": "frame.step", "panes": ["pane.step"], "pocket_z": 2, "clearance": 0.25,
        "pane_thickness": 1}  # fmt: skip
LIPS = {"full_rim": 1.2, "least_rim": 0.55, "min_visible": 60.0}
TODAY = "capture frame.step --pocket-z 2 --clearance 0.25 --pane-thickness 1 --panes 1"
AT_LIPS = f"{TODAY} --full-rim 1.2 --least-rim 0.55 --min-visible 60"
ROUNDS = Path(__file__).parents[1] / "scripts" / "rounds.py"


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


def _hold(command: str) -> judge.Standing:
    return judge.Standing(standing.HOLD, "frame.step", command, True, False, "OK", "held")


def test_with_no_rule_set_capture_reads_as_today_and_says_its_own_rule(tmp_path: Path) -> None:
    one = _one(tmp_path, FLAT)
    assert one.commands()[standing.HOLD] == one.commands(None)[standing.HOLD] == TODAY
    assert standing.said([_hold(TODAY)]) == [
        f"- `{TODAY}`, ok: held",
        "- The harness's own `capture` reads at its own lip rule, 0.4 mm after play: no lip rule "
        "was set for this run (`--glass-lips`).",
    ]
    light = judge.Standing(standing.LIGHT, "frame.step", "light frame.step", True, False, "", "")
    assert len(standing.said([light])) == 1, "said only where `capture` read a frame"


def test_a_rule_set_is_passed_to_capture_and_said_with_who_set_it(tmp_path: Path) -> None:
    one = _one(tmp_path, FLAT)
    lips = {**LIPS, "by": "sponsor"}
    assert one.commands(lips)[standing.HOLD] == AT_LIPS
    assert one.commands(lips)[standing.INSERT] == one.commands()[standing.INSERT], "pause: none"
    assert standing.said([_hold(AT_LIPS)], lips)[-1] == (
        "- The harness's own `capture` reads at the request's lip rule, set by sponsor: a full "
        "rim of 1.2 mm and never under 0.55 mm, both before play, with 60% of each pane visible."
    )


def test_a_flush_frame_reads_its_raised_faces_at_the_rule_too(tmp_path: Path) -> None:
    one = _one(tmp_path, FLUSH, FLUSH_PART)
    assert one.commands(LIPS)[standing.HOLD].endswith(
        "--panes 1 --full-rim 1.2 --least-rim 0.55 --min-visible 60 --raised-faces "
        "pane_blue.step --face-play 0.25"
    )


@pytest.mark.parametrize("key", standing.LIPS)
def test_a_glass_giving_any_lip_figure_is_refused_as_the_persons(
    tmp_path: Path, key: str
) -> None:
    found = _read(tmp_path, {**FLAT, key: LIPS[key]}, ["frame.step", "pane.step"])
    assert isinstance(found, str) and found.startswith("`glass` gives no lip rule"), found
    assert "(`--glass-lips FULL,LEAST,MINVIS`)" in found


def test_a_need_stands_for_capture_only_where_it_reads_at_the_rule(tmp_path: Path) -> None:
    """Where the person set the rule, a settled `capture` need at other figures isn't the
    standing check, and the harness runs its own at the rule."""
    one = _one(tmp_path, FLAT)

    def need(command: str) -> tuple[Need, Reading]:
        reading = Reading("hold", "bench", True, "ok", 0, "OK")
        return Need("hold", "held", "chosen", "bench", command=command), reading

    looser = [need(f"{TODAY} --full-rim 0.3 --least-rim 0.3 --min-visible 99")]
    assert standing._as_a_need(standing.HOLD, one, looser, LIPS) is None
    assert standing._as_a_need(standing.HOLD, one, [need(TODAY)], LIPS) is None
    assert standing._as_a_need(standing.HOLD, one, [need(AT_LIPS)], LIPS) is not None
    assert standing._as_a_need(standing.HOLD, one, looser) is not None, "unset: as before"


@pytest.mark.parametrize(
    ("given", "says"),
    [
        ("1.2,0.55", "three numbers"),
        ("1.2,wide,60", "three numbers"),
        ("1.2,1.3,60", "no more than the full rim"),
        ("1.2,0,60", "the least rim is over 0"),
        ("1.2,0.55,100", "between 0 and 100"),
    ],
)
def test_glass_lips_takes_three_figures_in_order(given: str, says: str) -> None:
    with pytest.raises(ValueError, match=says):
        standing.lips_from(given)


def test_rounds_takes_glass_lips_at_start_and_resume() -> None:
    assert standing.lips_from(" 1.2, 0.55 ,60") == LIPS
    spec = importlib.util.spec_from_file_location("rounds_cli", ROUNDS)
    assert spec is not None and spec.loader is not None
    rounds = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rounds)
    assert rounds._glass_lips("1.2,0.55,60") == LIPS
    with pytest.raises(argparse.ArgumentTypeError, match="FULL,LEAST,MINVIS"):
        rounds._glass_lips("1.2")
    text = ROUNDS.read_text()
    assert text.count('add_argument("--glass-lips", type=_glass_lips, help=GLASS_LIPS)') == 2
