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


def test_lower_plate_upper_reads_clear_at_every_step(planted: Path, tmp_path: Path) -> None:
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
    assert order.readings == 4, [(r.parts, r.way, r.onto, r.verdict) for r in order.reads]
    # The leg moved on as one body, `fit-on --with`, onto the plate in place: refused too, as
    # its lower piece passes through the plate.
    assert order.found is not None
    search = steps.Steps(Box(planted), planted, tmp_path / "again", order.found)
    again = search.one(("lower", "upper"), frozenset({"plate"}), "-z")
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
    assert "DOESN'T PASS: no order works." in said
    assert "The first step of the proposal that doesn't: `ring`, onto `spool`." in said
    assert "in the way: `spool/spool.step`" in said
    # The bend at its deepest place is looked for, and said: it never lets the step by.
    assert order.bent, said
