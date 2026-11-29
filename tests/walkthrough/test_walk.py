"""The queue, walked path by path on the phone (mqucifer/print-shop#387).

Each test is one path through the queue, walked in Playwright's WebKit as an iPhone over the real
phone pages and a made-up shop (`rig`). Every step's screen, page, what was pressed and what the
terminal said are kept under `$PRINT_SHOP_WALKTHROUGH`, with an `index.html` of every path.

It isn't a check of the pages: a path asserts only what it needs to walk on. It's skipped unless
`PRINT_SHOP_WALKTHROUGH` names an output folder, and Playwright is its own dependency group, so CI
and the main install never run it. Run it from the checkout's root:

    env -u NODE_OPTIONS PRINT_SHOP_WALKTHROUGH=~/print-shop/proofs/walkthrough \\
        uv run --group walkthrough pytest tests/walkthrough -m walkthrough -p no:xdist -q

(`NODE_OPTIONS` is unset as a stray preload stops Playwright's driver; `playwright install
webkit` once, if WebKit isn't installed.)
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

import pytest

from print_shop.orchestrator.kept import Waits
from print_shop.orchestrator.print_queue import Adding, Need
from tests.walkthrough.rig import (
    DEVICE,
    HeldModel,
    Path_,
    Walk,
    wait_until,
    walking,
    write_index,
)

OUT = os.environ.get("PRINT_SHOP_WALKTHROUGH", "")

pytestmark = [
    pytest.mark.walkthrough,
    pytest.mark.skipif(not OUT, reason="PRINT_SHOP_WALKTHROUGH names no output folder"),
]

_WALKED: list[Path_] = []


@pytest.fixture(scope="module")
def browser() -> Iterator[tuple[Any, dict[str, Any]]]:
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as playwright:
        found = playwright.webkit.launch()
        try:
            yield found, dict(playwright.devices[DEVICE])
        finally:
            found.close()
    write_index(_out(), _WALKED)


#: The checkout: nothing the walk keeps is written inside it.
CHECKOUT = Path(__file__).resolve().parents[2]


def _out() -> Path:
    """`PRINT_SHOP_WALKTHROUGH`, as an absolute folder outside the checkout, made if need be."""
    given = Path(OUT).expanduser()
    if not given.is_absolute():
        pytest.fail(f"PRINT_SHOP_WALKTHROUGH={OUT!r}: give an absolute folder, outside the "
                    "checkout (for example ~/print-shop/proofs/walkthrough)")
    out = given.resolve()
    if out == CHECKOUT or CHECKOUT in out.parents:
        pytest.fail(f"PRINT_SHOP_WALKTHROUGH={OUT!r} is inside the checkout: give a folder "
                    "outside it")
    out.mkdir(parents=True, exist_ok=True)
    return out


@pytest.fixture
def walk_of(browser: tuple[Any, dict[str, Any]], tmp_path: Path) -> Any:
    """`with walk_of(name, title, about, model) as walk:` one path, kept as it goes, and where
    it stopped if it did."""

    def walk(name: str, title: str, about: str, model: HeldModel) -> AbstractContextManager[Walk]:
        path = Path_(name, title, about)
        _WALKED.append(path)
        return walking(browser[0], browser[1], _out(), tmp_path / name, path, model)

    return walk


def _added(walk: Walk, name: str) -> str:
    job_id: str = walk.queue.add([Adding(walk.made.part(name))])[0][0]
    return job_id


def _first_of_each(walk: Walk) -> None:
    """The first option of every question the page shows, as a person picks one each."""
    sets = walk.page.locator("fieldset")
    for n in range(sets.count()):
        sets.nth(n).locator("input[type=radio]").first.check()


def _done(walk: Walk) -> str:
    """The questions page's main button, whichever words it has on this path: its words."""
    return walk.press_one_of("Done", "Done, go on without waiting", "That's right")


def _to_ready(walk: Walk, job: str) -> None:
    """The review, as the page shows it, approved; and the queue with the job ready."""
    walk.need(job, Need.REVIEW)
    walk.goto(f"/job/{job}/review")
    walk.step("The review")
    walk.press("Looks good, make it ready")
    walk.step("After Looks good, make it ready", "Looks good, make it ready")
    if walk.page.get_by_role("button", name="Make it ready without them").count():
        walk.press("Make it ready without them")
        walk.step("After Make it ready without them", "Make it ready without them")
    walk.waits(job, Waits.READY)
    walk.goto("/")
    walk.step("The queue, the job ready")
    walk.goto(f"/job/{job}")
    walk.step("The job's page, ready")


def test_answering_the_first_two_while_the_model_reads(walk_of: Any) -> None:
    """The Sponsor's first fault (2026-11-28): the first two answered while the model reads,
    and its own question after."""
    with walk_of(
        "while-the-model-reads", "Answering while the model reads",
        "A part added at the terminal. The model's questions call is held, so print-shop's two "
        "are asked at once. They're answered with the page's main button; then the model's "
        "question comes and is answered, the review is approved, and it's ready.",
        HeldModel(held=True),
    ) as walk:
        job = _added(walk, "bracket")
        walk.reading(job)
        walk.need(job, Need.QUESTIONS)
        walk.goto("/")
        walk.step("The queue, as the job is added")
        walk.goto(f"/job/{job}/questions")
        walk.step("Its questions, the model still reading")
        _first_of_each(walk)
        pressed = walk.press("Done, go on without waiting")
        walk.step(f"After {pressed}", f"the first option of each, then {pressed}")
        walk.press("Back to the job")
        walk.step("The job's page, the model still reading", "Back to the job")
        walk.goto("/")
        walk.step("The queue, the model still reading")
        walk.model.release()
        walk.need(job, Need.QUESTIONS)
        walk.goto("/")
        walk.step("The queue, as the model's question comes")
        walk.goto(f"/job/{job}/questions")
        walk.step("The model's question")
        _first_of_each(walk)
        pressed = _done(walk)
        walk.step(f"After {pressed}", f"the first option, then {pressed}")
        _to_ready(walk, job)


def test_skipping_the_models_questions(walk_of: Any) -> None:
    with walk_of(
        "skip-the-models-questions", "Skipping the model's questions",
        "As above, but with the page's second button: Skip the model's questions, pressed "
        "before the first two are answered.",
        HeldModel(held=True),
    ) as walk:
        job = _added(walk, "bracket")
        walk.reading(job)
        walk.need(job, Need.QUESTIONS)
        walk.goto(f"/job/{job}/questions")
        walk.step("Its questions, the model still reading")
        walk.press("Skip the model's questions")
        walk.step("After Skip the model's questions", "Skip the model's questions")
        walk.goto(f"/job/{job}/questions")
        walk.step("Its questions again")
        _first_of_each(walk)
        pressed = _done(walk)
        walk.step(f"After {pressed}", f"the first option of each, then {pressed}")
        _to_ready(walk, job)


def test_the_model_fails(walk_of: Any) -> None:
    with walk_of(
        "the-model-fails", "The model's questions call fails",
        "The model's questions call fails while print-shop's two are on the page.",
        HeldModel(held=True, fails="made-up: the model's server answered 503"),
    ) as walk:
        job = _added(walk, "bracket")
        walk.reading(job)
        walk.need(job, Need.QUESTIONS)
        walk.goto(f"/job/{job}/questions")
        walk.step("Its questions, the model still reading")
        walk.model.release()
        wait_until(lambda: walk.queue.reading(job) is None, what="the call to end")
        walk.goto("/")
        walk.step("The queue, as the call fails")
        walk.goto(f"/job/{job}/questions")
        walk.step("Its questions, after the call failed")
        _first_of_each(walk)
        pressed = _done(walk)
        walk.step(f"After {pressed}", f"the first option of each, then {pressed}")
        _to_ready(walk, job)


def test_start_and_the_outcome(walk_of: Any) -> None:
    """From ready to the outcome: Start on the phone, the made-up print ended, and Finished.
    Start reaches only the fake printer, under `tests/conftest.py`'s guards."""
    with walk_of(
        "start-and-outcome", "Start, and the outcome",
        "A job made ready as above, the model answering at once. Then Start on the phone with "
        "the bed confirmed clear, the made-up print ended as the watcher records it, and "
        "Finished. The rig's daemon isn't set up for a phone's Start yet, so Start says so and "
        "nothing prints: the outcome's screens come once it is.",
        HeldModel(),
    ) as walk:
        job = _added(walk, "bracket")
        while True:
            wait_until(lambda: (a := walk.queue.asked(job)) is not None
                       and a.need in (Need.QUESTIONS, Need.REVIEW), what="its questions")
            asked = walk.queue.asked(job)
            if asked is None or asked.need is not Need.QUESTIONS:
                break
            walk.goto(f"/job/{job}/questions")
            _first_of_each(walk)
            _done(walk)
            wait_until(lambda a=asked: walk.queue.asked(job) is not a,  # type: ignore[misc]
                       what="its answers to be taken")
        _to_ready(walk, job)
        walk.goto("/start")
        walk.step("Start")
        bed = walk.page.get_by_label("I can see the bed is clear", exact=True)
        ticked = "I can see the bed is clear, then " if bed.count() == 1 else ""
        if ticked:
            bed.check()
        pressed = walk.press("Start")
        walk.step(f"After {pressed}", f"{ticked}{pressed}")
        if walk.made.ledger.get(job) is not None:
            walk.made.end_print(job)
        walk.goto("/runs")
        walk.step("Finished, as the print ends")
        found = walk.page.locator(f"a[href^='/run/{job}']")
        if found.count():
            found.first.click()
            walk.page.wait_for_load_state()
            walk.step("The finished print", "it, on Finished")
