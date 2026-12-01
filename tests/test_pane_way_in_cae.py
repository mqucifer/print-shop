"""A stained-glass pane's way in, read at the pause on planted frames in the bench's real images
(mqucifer/print-shop#424). Needs both images, `scripts/bench.py build` and `build cae`, and no
model.

Everything is made from scratch by `cae_cases/paused_frames.py`: a frame whose lip is over a
pocket from z 1 to 2.2, a flat pane that fits it, one too big for it, and a flush pane where it
sits and laid. The pause is the run's own `pause` reading, read here for real.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest

from print_shop.bench import host
from print_shop.rounds import end_checks, judge
from print_shop.rounds import standing as glass_checks
from print_shop.rounds.box import Box
from print_shop.rounds.needs import Need

#: `cae` alone: CI's bench shards have only the first image, and its `cae` job has both.
pytestmark = pytest.mark.cae

CASES = Path(__file__).parent / "cae_cases"
FRAME = "glass/frame.step"
SLIDE = "+z"


@pytest.fixture(scope="module")
def planted(tmp_path_factory: pytest.TempPathFactory) -> Path:
    for image in (host.IMAGE, host.CAE_IMAGE):
        if host.image_id(image) is None:
            pytest.fail(f"{host.missing(image)} first")
    work = tmp_path_factory.mktemp("paused")
    shutil.copy(CASES / "paused_frames.py", work / "paused_frames.py")
    made = host.run(["paused_frames.py"], work, python=True, image=host.CAE_IMAGE)
    assert made.returncode == 0, made.stdout + made.stderr
    return work


def glass(pane: str, flush: bool = False) -> glass_checks.Glass:
    if not flush:
        return glass_checks.Glass(FRAME, (pane,), 1.6, 0.25, 1.0)
    return glass_checks.Glass(
        FRAME,
        (pane,),
        1.6,
        0.25,
        1.0,
        laid=((pane, "glass/flush-laid.step"),),
        face_thickness=1.0,
        face_clearance=0.25,
    )


def at_pause(
    work: Path,
    kept: Path,
    one: glass_checks.Glass,
    moving: str,
    done: list[judge.Standing] | None = None,
) -> list[end_checks.Checked]:
    """The pane's way, as its slide gives it, read at the harness's own pause, as
    `Run._end_checks` reads it: `done`'s readings where they're its own, else read here."""
    way = end_checks.Way("pane", moving, (FRAME,), SLIDE, "the need `held`'s slide")
    own, to_read = end_checks.own_pauses([way], [one], done or [])
    paused = own + glass_checks.check(
        Box(work), to_read, work, kept / "pause", only=(glass_checks.INSERT,)
    )
    assert [p.verdict for p in paused] == ["OK"], paused[0].why
    found, unread = end_checks.at_pause([way], [one], paused)
    assert unread == []
    return end_checks.read(Box(work), found, {}, work, kept)


def held(work: Path, kept: Path, pane: str) -> Any:
    """The run's own hold check on the finished frame."""
    command = f"clearance {FRAME} {pane} --slide {SLIDE}"
    need = Need("held", "it's held", "chosen", "bench", command=command, verdicts=["HELD"])
    return judge.read_need(Box(work), need, work, kept)


def test_a_flat_pane_drops_into_its_frame_at_the_pause_and_the_finished_frame_holds_it(
    planted: Path, tmp_path: Path
) -> None:
    one = glass("glass/pane.step")
    (checked,) = at_pause(planted, tmp_path / "paused", one, "glass/pane.step")
    assert checked.way.command.endswith(f"--printed-to {FRAME}=2.2")
    assert (checked.verdict, checked.places, checked.fails()) == ("CLEAR", [], False), checked.why
    said = "\n".join(end_checks.said([checked]))
    assert "read at the pause" in said and "up to z=2.2 in its file" in said
    assert "after layer 11" in said
    # The old reading, against the finished frame: the lip is in its way.
    finished = end_checks.Way("pane", "glass/pane.step", (FRAME,), SLIDE, "the slide")
    (old,) = end_checks.read(Box(planted), [finished], {}, planted, tmp_path / "finished")
    assert old.verdict == "BLOCKED" and old.fails()
    # And the hold is as strict as ever: the finished frame traps it.
    assert held(planted, tmp_path / "held", "glass/pane.step").verdict == "HELD"


def test_a_pane_too_big_for_its_pocket_is_refused_even_at_the_pause(
    planted: Path, tmp_path: Path
) -> None:
    one = glass("glass/pane-big.step")
    (checked,) = at_pause(planted, tmp_path / "paused", one, "glass/pane-big.step")
    assert checked.verdict == "BLOCKED" and checked.fails()
    assert any(p.status == end_checks.SEATED for p in checked.places)


def test_a_flush_pane_goes_in_as_it_sits_at_the_pause_not_as_its_laid_file(
    planted: Path, tmp_path: Path
) -> None:
    one = glass("glass/flush.step", flush=True)
    (checked,) = at_pause(planted, tmp_path / "paused", one, "glass/flush-laid.step")
    assert checked.way.moving == "glass/flush.step"
    assert (checked.verdict, checked.fails()) == ("CLEAR", False), checked.why
    finished = end_checks.Way("pane", "glass/flush.step", (FRAME,), SLIDE, "the slide")
    (old,) = end_checks.read(Box(planted), [finished], {}, planted, tmp_path / "finished")
    assert old.verdict == "BLOCKED" and old.fails()
    assert held(planted, tmp_path / "held", "glass/flush.step").verdict == "HELD"


def test_a_need_s_pause_put_low_doesn_t_let_a_too_big_pane_through(
    planted: Path, tmp_path: Path
) -> None:
    """A need's `pause` at figures of its own puts the pause at z 0.2. Taken for the cut, as a
    reading that passed (a negative pane once read `OK` there), the frame would be cut under
    its pocket and the pane too big for it would pass."""
    absurd = (
        f"pause {FRAME} --pocket-z 1.6 --pane-thickness 0.1 --layer 4.4 --first-layer 0.2 "
        "--max-gap 100"
    )
    need = Need("pause", "it pauses", "chosen", "bench", command=absurd, verdicts=["OK"])
    reading = judge.read_need(Box(planted), need, planted, tmp_path / "need")
    numbers = dict((reading.record or {}).get("numbers") or {})
    assert [r.get("pause_top_z") for r in numbers["openings"]] == [0.2], reading.why
    theirs = judge.Standing(
        glass_checks.INSERT, FRAME, absurd, True, False, "OK", reading.why, numbers
    )
    one = glass("glass/pane-big.step")
    (checked,) = at_pause(planted, tmp_path / "paused", one, "glass/pane-big.step", [theirs])
    assert checked.way.command.endswith(f"--printed-to {FRAME}=2.2")
    assert checked.verdict == "BLOCKED" and checked.fails()


def test_pause_refuses_a_pane_with_no_thickness(planted: Path, tmp_path: Path) -> None:
    for thickness in ("0", "-5"):
        command = f"pause {FRAME} --pocket-z 1.6 --pane-thickness {thickness}"
        need = Need("pause", "it pauses", "chosen", "bench", command=command, verdicts=["OK"])
        reading = judge.read_need(Box(planted), need, planted, tmp_path / f"t{thickness}")
        why = str((reading.record or {}).get("why") or "")
        assert reading.verdict == "NO ANSWER" and "more than 0" in why, why
