"""An assembly run's steps read on planted parts in the bench's real images
(mqucifer/print-shop#434). Needs both images, `scripts/bench.py build` and `build cae`, and no
model.

Everything is made from scratch by `cae_cases/assembly_steps.py`: a two-piece post, its upper
piece's tenon down through a plate between the pieces, and a one-piece spool with a ring between
its flanges. Right answers come from the boxes: the plate can't pass the upper piece, nor the
pieces round the plate as one, and the ring can't pass a flange.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from print_shop.bench import host
from print_shop.rounds import steps
from print_shop.rounds.box import Box
from tests.test_cae import cae  # noqa: F401 - the session's planted parts, made once

#: `cae` alone: CI's bench shards have only the first image, and its `cae` job has both.
pytestmark = pytest.mark.cae

CASES = Path(__file__).parent / "cae_cases"


@pytest.fixture(scope="module")
def planted(tmp_path_factory: pytest.TempPathFactory) -> Path:
    for image in (host.IMAGE, host.CAE_IMAGE):
        if host.image_id(image) is None:
            pytest.fail(f"{host.missing(image)} first")
    work = tmp_path_factory.mktemp("steps")
    shutil.copy(CASES / "assembly_steps.py", work / "assembly_steps.py")
    made = host.run(["assembly_steps.py"], work, python=True, image=host.CAE_IMAGE)
    assert made.returncode == 0, made.stdout + made.stderr
    return work


def proposed(work: Path, folder: str, name: str, given: list[Any]) -> str:
    """The planted assembly with `steps` of its own, beside it."""
    data = json.loads((work / folder / "table.json").read_text())
    (work / folder / name).write_text(json.dumps({**data, "steps": given}))
    return f"{folder}/{name}"


def verdicts(order: steps.Order) -> list[tuple[list[str], str, list[str], str]]:
    return [
        (read.parts, read.way, read.onto, read.verdict)
        for done in order.steps
        for read in done.reads
    ]


def test_lower_plate_upper_goes_on_at_every_step(planted: Path, tmp_path: Path) -> None:
    given = [{"parts": ["lower"]}, {"parts": ["plate"], "way": "-z"}, "upper"]
    assembly = proposed(planted, "post", "in_order.json", given)
    order = steps.find(Box(planted), planted, tmp_path, assembly)
    assert order.works and order.same_as_proposed, steps.said(order)
    assert verdicts(order) == [
        (["lower"], "", [], steps.FIRST),
        (["plate"], "-z", ["lower"], "CLEAR"),
        (["upper"], "-z", ["lower", "plate"], "CLEAR"),
    ]
    assert order.readings == 2
    # A picture a step, drawn placed in the first image.
    order.pictures = steps.draw(Box(planted), planted, order, tmp_path / "pictures")
    assert sorted(order.pictures) == [1, 2, 3]
    assert all(Path(p).stat().st_size > 1000 for p in order.pictures.values())


def test_the_leg_joined_first_reads_blocked_and_lower_plate_upper_is_found(
    planted: Path, tmp_path: Path
) -> None:
    given = [{"parts": ["lower", "upper"], "way": "-z"}, {"parts": ["plate"], "way": "-z"}]
    assembly = proposed(planted, "post", "joined.json", given)
    order = steps.find(Box(planted), planted, tmp_path, assembly)
    assert order.works and not order.same_as_proposed
    # The plate dropped over the joined leg passes through the upper piece: refused.
    blocked = order.blocked
    assert blocked is not None
    assert (blocked.parts, blocked.onto, blocked.verdict) == (
        ["plate"],
        ["lower", "upper"],
        "BLOCKED",
    )
    assert blocked.places[0]["read_as"] == "post/upper.step"
    assert verdicts(order) == [
        (["lower"], "", [], steps.FIRST),
        (["plate"], "-z", ["lower"], "CLEAR"),
        (["upper"], "-z", ["lower", "plate"], "CLEAR"),
    ]
    # Mended: the plate moved before the leg that blocks it; the leg moved on as one body,
    # `fit-on --with`, onto the plate, refused too, as its lower piece passes through the plate,
    # so split where it stands; and its lower piece moved before the plate.
    assert [(r.parts, r.onto, r.verdict) for r in order.reads] == [
        (["upper"], ["lower"], "CLEAR"),
        (["plate"], ["lower", "upper"], "BLOCKED"),
        (["lower", "upper"], ["plate"], "BLOCKED"),
        (["lower"], ["plate"], "BLOCKED"),
        (["plate"], ["lower"], "CLEAR"),
        (["upper"], ["lower", "plate"], "CLEAR"),
    ]
    again = order.reads[2]
    assert "--as lower --with upper --onto post/plate.step" in again.command
    assert again.verdict == "BLOCKED", again.why
    assert again.numbers["moving_with"] == ["upper"] and again.numbers["moving_solids"] == 2
    assert again.places[0]["read_as"] == "post/plate.step"


def test_a_ring_trapped_between_a_spool_s_flanges_has_no_order(
    planted: Path, tmp_path: Path
) -> None:
    given = [{"parts": ["spool"], "way": "+z"}, {"parts": ["ring"], "way": "-z"}]
    assembly = proposed(planted, "spool", "steps.json", given)
    order = steps.find(Box(planted), planted, tmp_path, assembly)
    assert not order.works and not order.spent
    assert order.readings == 2
    said = "\n".join(steps.said(order))
    assert order.status == steps.SENT_BACK
    assert "DOESN'T PASS: no order works." in said
    assert "The first step of the proposal that doesn't go on: `ring`, onto `spool`." in said
    assert "in the way: `spool/spool.step`" in said
    # Where it's blocked the arm is looked for and said: nothing bends past a flange.
    assert order.blocked is not None and order.blocked.bends, said
    assert not order.blocked.snaps
    assert "what would have to give way, at `spool/spool.step`" in said


def test_a_dovetail_s_latch_reads_blocked_bends_past_and_goes_on_as_a_snap(
    cae: Any,  # noqa: F811
    tmp_path: Path,
) -> None:
    """The planted latch the end checks pass (`test_end_checks_cae.py`): a tab on the tail whose
    hook passes the socket 0.6 mm deep on the way in, and `bend` reads it OK. As a step it
    reads BLOCKED, every place bends past, and it goes on."""
    work = tmp_path / "leg"
    work.mkdir()
    for name in ("socket", "tail"):
        shutil.copy(cae.work / "dovetail" / f"{name}-latch.step", work / f"{name}.step")
    joint = {"between": ["tail", "socket"], "kind": "dovetail", "slides": "-z"}
    parts = [{"name": n, "file": f"{n}.step", "layers": "z"} for n in ("socket", "tail")]
    (work / "leg.json").write_text(json.dumps({"parts": parts, "joints": [joint]}))
    # Each printed on its -z side, as its sidecar says: its layers along z.
    for name in ("socket", "tail"):
        (work / f"{name}.part.json").write_text(json.dumps({"down": "-z"}))
    poses = steps.print_poses([("socket.step", None), ("tail.step", None)], work, None)
    assert poses["tail.step"] == ("z", "its sidecar `tail.part.json`, `down` -z")
    order = steps.find(Box(work), work, tmp_path / "kept", "leg.json", poses)
    assert order.works and order.same_as_proposed, steps.said(order)
    (read,) = order.steps[1].reads
    assert (read.parts, read.way, read.verdict, read.snaps) == (["tail"], "-z", "BLOCKED", True)
    assert read.places[0]["depth_mm"] == pytest.approx(0.6, abs=0.005)
    (bent,) = read.bends
    assert bent["command"] == (
        "bend tail.step --arm -2.6,-0.7,9.9,2.6,1.7,30 --root z=30 --push 0.6 --toward +y "
        "--layers z"
    )
    assert bent["verdict"] == "OK"
    assert "It's a snap" in "\n".join(steps.said(order))


def test_a_long_leg_slid_through_a_shelf_reads_its_whole_way_on(
    planted: Path, tmp_path: Path
) -> None:
    """About 350 mm of way on, read at `fit-on`'s own steps (mqucifer/print-shop#432): finely
    only where the leg can meet the shelf, within its cap of readings."""
    order = steps.find(Box(planted), planted, tmp_path, "long/table.json")
    assert order.works, steps.said(order)
    (read,) = order.steps[1].reads
    assert (read.verdict, "--step" in read.command) == ("CLEAR", False)
    assert read.numbers["from_mm"] > 350


def test_a_thin_bead_just_before_the_seat_still_reads_blocked_on_a_long_leg(
    planted: Path, tmp_path: Path
) -> None:
    """The bead and the lip are each 0.4 mm along the way, and meet for 0.8 mm of about 350:
    read finely there, it's BLOCKED 0.2 mm deep, and with no arm that bends past it, the leg
    doesn't go on."""
    order = steps.find(Box(planted), planted, tmp_path, "long/bead.json")
    assert not order.works and order.status == steps.SENT_BACK, steps.said(order)
    read = order.blocked
    assert read is not None and read.verdict == "BLOCKED" and not read.snaps
    place = read.places[0]
    assert place["depth_mm"] == pytest.approx(0.2, abs=0.01)
    assert not place["seated"] and 1.0 <= place["out_mm"] <= 1.8
