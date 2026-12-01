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
    work: Path, kept: Path, one: glass_checks.Glass, moving: str
) -> list[end_checks.Checked]:
    """The pane's way, as its slide gives it, read at the run's own pause: checked and read."""
    paused = glass_checks.check(Box(work), [one], work, kept / "pause", only=(glass_checks.INSERT,))
    assert [p.verdict for p in paused] == ["OK"], paused[0].why
    way = end_checks.Way("pane", moving, (FRAME,), SLIDE, "the need `held`'s slide")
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
