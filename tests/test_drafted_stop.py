"""A drafted stop survives compaction and goes, or the run ends `ask_unsent`; and the held checks
a model can't clear don't keep it from sending (mqucifer/print-shop#410). No Docker and no model:
a scripted model drives each planted run, and a box answers each bench command with the next
answer and runs nothing. The parts and figures are made up.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from print_shop.rounds import holding, transcript
from print_shop.rounds import run as run_module
from print_shop.rounds.holding import Ruling, Tried
from print_shop.rounds.needs import Need
from print_shop.rounds.nudge import Wanted
from print_shop.rounds.run import Refused, Run
from print_shop.rounds.session import Ending, Limits
from tests.rounds_fakes import Scripted, tool
from tests.test_holding import HELD, Answers, replies, settled

FRAME = "references/frame.step"
#: The kind's own check, as a need runs it, and the model's try of it at another figure.
LIPS = f"capture {FRAME} pane.step --min-visible 80"
OFF = f"capture {FRAME} pane.step --min-visible 50"
ASK = tool(
    "ask",
    question="Does the pane read right in the frame?",
    stop="S1",
    variants=[{"name": "A", "files": ["pane.step"]}],
)
SEND = tool("send_ask", says="One pane in its frame, drawn from above and the side.")
REQUEST = """\
A pane for the frame given.

## Requirements
- The pane sits in the frame.

## Kind
stained-glass

## Stops
- no plan
- the pane in its frame
"""


def lips() -> Need:
    return Need("lips", "the pane is held", "chosen", "bench", command=LIPS, measures="pane-hold")


def planted(root: Path, *turns: Any, answers: tuple[Any, ...] = (), limits: Any = None) -> Run:
    """A run with the stop `S1` and `lips` settled, its frame, pane and script written."""
    model = Scripted(
        *[t if isinstance(t, list) else [t] for t in turns],
        [tool("blocked", reason="Out of turns.")],
    )
    run = Run.start(root, "r", REQUEST, [], model, limits, sleep=lambda _: None)
    (run.work / "references").mkdir(exist_ok=True)
    for name in (FRAME, "pane.step", "make.py"):
        (run.work / name).write_text("x")
    box: Any = Answers(run.work, *answers)
    run.box = run.tools.box = box
    settled(run, lips())
    return run


def loaded(run: Run, *turns: Any, answers: tuple[Any, ...] = ()) -> Run:
    model = Scripted(
        *[t if isinstance(t, list) else [t] for t in turns], [tool("blocked", reason="Out.")]
    )
    again = Run.load(run.folder, model, sleep=lambda _: None)
    box: Any = Answers(again.work, *answers)
    again.box = again.tools.box = box
    return again


def compacting(run: Run, before: set[int]) -> None:
    """Compaction before each call in `before`, as if the conversation were over its line."""
    real = run.session.compact

    def estimate() -> int:
        return 10**9 if run.session.requests + 1 in before else 0

    def compact() -> None:
        before.discard(run.session.requests + 1)
        real()

    run.session.estimate = estimate  # type: ignore[method-assign]
    run.session.compact = compact  # type: ignore[method-assign]


class Reading(Scripted):
    """A scripted model that, once a compaction's note says a stop is drafted and unsent, sends
    it: what a model told plainly would do."""

    def __call__(self, body: dict[str, Any]) -> dict[str, Any]:
        last = (body.get("messages") or [{}])[-1]
        if last.get("role") == "user" and "DRAFTED, NOT SENT" in str(last.get("content")):
            self.turns[:0] = [[SEND]]
        return super().__call__(body)


# 1. A drafted stop survives compaction, and goes


def test_a_drafted_ask_survives_a_compaction_and_is_sent(tmp_path: Path) -> None:
    run = planted(tmp_path, ASK)
    run.session.send = Reading([ASK], [tool("bench", command="info pane.step")])
    compacting(run, {2})
    assert run.drive().name == "ask"
    body = transcript.rebuild(run.session.events, 2)
    note = body["messages"][-1]
    assert note["role"] == "user"
    assert note["content"].startswith("DRAFTED, NOT SENT: the stop `S1` is drawn")
    assert 'Its question: "Does the pane read right in the frame?"' in note["content"]
    assert "It shows: variant `A` (`pane.step`)." in note["content"]
    assert "Next: `send_ask`" in note["content"]
    assert "`S1` is drafted and not sent: `send_ask` sends it." in note["content"]
    assert (run.folder / "asks" / "1" / "question.md").is_file()
    assert run.state.draft is None and run.state.unsent is None


def test_a_conversation_started_again_from_the_record_says_the_stop_is_drafted(
    tmp_path: Path,
) -> None:
    run = planted(tmp_path, ASK, tool("bench", command="info pane.step"))
    run.session.go()
    run._from_the_record()
    opening = run.session.messages[1]["content"]
    assert "DRAFTED, NOT SENT: the stop `S1`" in opening


# 2. An unsent ask past the limit ends the run `ask_unsent`


def test_an_unsent_ask_past_its_calls_ends_ask_unsent_and_a_new_draft_doesnt_reset_it(
    tmp_path: Path,
) -> None:
    run = planted(
        tmp_path,
        ASK,
        tool("bench", command="info pane.step"),
        ASK,
        tool("bench", command="info pane.step"),
        tool("bench", command="info pane.step"),
        tool("bench", command="info pane.step"),
        limits=Limits(ask_unsent_calls=4, ask_unsent_compactions=99),
    )
    ending = run.drive()
    assert ending.name == run_module.ASK_UNSENT
    assert ending.said["drafted_at"] == 1 and ending.said["drawn_at"] == 3
    assert ending.said["calls"] == 4 and ending.said["stop"] == "S1"
    assert "the stop `S1` was drafted at call 1 and not sent" in ending.said["why"]
    assert run.state.ending is not None and run.state.ending["name"] == run_module.ASK_UNSENT
    said = run_module.what_next(run, ending)
    assert said.startswith("ended: ask_unsent: the stop `S1` was drafted at call 1")
    assert "nothing went out" in said
    assert not (run.folder / "asks").exists()


def test_an_unsent_ask_past_its_compactions_ends_ask_unsent(tmp_path: Path) -> None:
    run = planted(
        tmp_path,
        ASK,
        tool("bench", command="info pane.step"),
        tool("bench", command="info pane.step"),
        tool("bench", command="info pane.step"),
        limits=Limits(ask_unsent_calls=99, ask_unsent_compactions=2),
    )
    compacting(run, {2, 3})
    ending = run.drive()
    assert ending.name == run_module.ASK_UNSENT
    assert ending.said["compactions"] == 2


def test_a_resume_after_ask_unsent_counts_again_and_the_ask_can_go(tmp_path: Path) -> None:
    run = planted(
        tmp_path,
        ASK,
        tool("bench", command="info pane.step"),
        limits=Limits(ask_unsent_calls=1),
    )
    assert run.drive().name == run_module.ASK_UNSENT
    run = loaded(run, SEND)
    run.resume()
    assert run.state.unsent is None
    assert run.drive().name == "ask"


def test_a_stop_that_goes_out_instead_takes_the_draft_with_it(tmp_path: Path) -> None:
    run = planted(tmp_path, ASK)
    run.session.go()
    assert run.state.unsent is not None
    run._close(Ending(run_module.MET, {"approval": 1}))
    kept = run.state
    assert kept.draft is None and kept.unsent is None


# 3. A check is a need's only by its whole command, figures included


def test_a_check_at_other_figures_isnt_matched_to_the_need() -> None:
    wanted = [Wanted("lips", LIPS, LIPS.split())]
    present = {FRAME, "pane.step"}
    off = Tried(1, OFF.split(), False, "FAIL", "a lip shows too little of its pane")
    (held,) = holding.failing([off], wanted, present, None, None)
    assert held.needs == [] and [w.need for w in held.others] == ["lips"]
    said = holding.said([held])
    assert "which `done` checks" not in said
    assert "these tries are at other figures, so they aren't the need's" in said
    own = Tried(2, LIPS.split(), False, "FAIL", "a lip shows too little of its pane")
    kept = holding.failing([off, own], wanted, present, None, None)
    assert [(h.needs != [], [t.at_call for t in h.tries]) for h in kept] == [
        (False, [1]),
        (True, [2]),
    ]
    # The need's own pass clears both: the requirement is what counts.
    passed = Tried(3, LIPS.split(), True, "OK")
    assert not holding.failing([off, own, passed], wanted, present, None, None)


def test_set_aside_of_the_kinds_own_check_at_other_figures_says_the_way_forward(
    tmp_path: Path,
) -> None:
    run = planted(
        tmp_path,
        tool("bench", command=OFF),
        tool("set_aside", check=OFF, why="The operator said to set it aside."),
        answers=("FAIL",),
    )
    assert run.drive().name == "blocked"
    told = replies(run)
    assert told[1]["why"] == "standing", "not `lips`'s: it runs at 80"
    assert "`lips`" not in told[1]["reply"]
    assert "whoever asked you to" in told[1]["reply"]
    assert run_module.AT_THE_STOP in told[1]["reply"]


# 4. A held check on files that are gone is dropped, and the next stop says so


class Deleting(Answers):
    """A box whose script takes the exploratory build away, as a model's clean-up would."""

    def python(self, script: str, where: Path | None = None, timeout: int | None = None) -> Any:
        shutil.rmtree(self.work / "build-old", ignore_errors=True)
        return super().python(script, where, timeout)


def test_a_check_on_deleted_files_is_dropped_and_the_next_stop_says_so(tmp_path: Path) -> None:
    light = f"light build-old/frame.step build-old/pane-1.step --with {FRAME}"
    run = planted(
        tmp_path,
        tool("bench", command=light),
        tool("run", path="make.py"),
        ASK,
        SEND,
    )
    (run.work / "build-old").mkdir()
    for name in ("frame.step", "pane-1.step"):
        (run.work / "build-old" / name).write_text("x")
    box: Any = Deleting(run.work, "FAIL")
    run.box = run.tools.box = box
    assert run.drive().name == "ask"
    told = replies(run)
    assert HELD in told[0]["reply"] and "build-old/frame.step" in told[0]["reply"]
    assert "build-old" not in told[1]["reply"], "its files are gone, so it's dropped"
    assert f"{holding.GONE_HEADING}, which the question says too" in told[2]["reply"]
    question = (run.folder / "asks" / "1" / "question.md").read_text()
    assert f"## {holding.GONE_HEADING}" in question
    assert f"- `{light}`, call 1: FAIL" in question
    files = sorted(["build-old/frame.step", "build-old/pane-1.step", FRAME])
    assert run.state.gone_shown == [["light", files, 1]]
    assert run._gone_held() == [], "a stop says it once"


def test_a_check_on_given_references_alone_is_kept_while_they_are() -> None:
    present = {FRAME}
    tried = [Tried(1, ["info", FRAME], False, "FAIL")]
    assert holding.failing(tried, [], present, None, None)
    assert not holding.gone(tried, [], present)


def test_a_file_a_try_names_for_the_bench_to_write_isnt_one_thats_gone() -> None:
    """An output's name with a suffix reads as a file, and isn't there until the bench writes
    it: the check reads the pane, which is."""
    argv = ["light", "pane.step", "--renders-out", "views.v2", "--keep", "kept.d"]
    tried = [Tried(1, argv, False, "FAIL")]
    assert holding.failing(tried, [], {"pane.step"}, None, None)
    assert not holding.gone(tried, [], {"pane.step"})
    assert holding.gone(tried, [], set())
    # On a given file alone, with an output named: held while the reference is there.
    given = [Tried(1, ["light", FRAME, "--renders-out", "views.v2"], False, "FAIL")]
    assert holding.failing(given, [], {FRAME}, None, None)


# 5. A person's ruling on a held check is recorded and shown, and doesn't block the stop


def test_a_ruling_in_a_pick_is_kept_shown_at_the_next_stop_and_set_aside_says_so(
    tmp_path: Path,
) -> None:
    # The model's try at 50, and the harness's reading of `lips` at the ask, both failing.
    run = planted(tmp_path, tool("bench", command=OFF), ASK, SEND, answers=("FAIL", "FAIL"))
    assert run.drive().name == "ask"
    asked = json.loads((run.folder / "asks" / "1" / "asked.json").read_text())
    assert [h["command"] for h in asked["held_checks"]] == ["capture"]
    question = (run.folder / "asks" / "1" / "question.md").read_text()
    assert '`"rulings"` in pick.json' in question
    ruling = {"check": OFF, "ruling": "50 was my mistake: the frame's rule is 80."}
    found = {"pick": "A", "reason": "Reads right.", "by": "sponsor", "rulings": [ruling]}
    (run.folder / "asks" / "1" / "pick.json").write_text(json.dumps(found))
    run = loaded(
        run,
        tool("bench", command="info pane.step"),
        tool("set_aside", check=OFF, why="The ruling says so."),
        tool("ask", question="And now?", variants=[{"name": "A", "files": ["pane.step"]}]),
        SEND,
        answers=("FAIL",),
    )
    run.resume()
    assert run.state.rulings[0]["by"] == "the Sponsor" and run.state.rulings[0]["ask"] == 1
    relayed = [e for e in transcript.events_of(run.session.events) if e.get("relay") == "rulings"]
    assert "The Sponsor ruled on held checks the question showed:" in relayed[-1]["message"]
    assert "needs nothing more from you" in relayed[-1]["message"]
    assert run.drive().name == "ask"
    told = replies(run)[-4:]
    marked = "**ruled by the Sponsor at ask 1: 50 was my mistake: the frame's rule is 80.**"
    assert marked in told[0]["reply"] and holding.RULED in told[0]["reply"]
    assert told[1]["why"] == "standing" and "A person has ruled on it" in told[1]["reply"]
    question = (run.folder / "asks" / "2" / "question.md").read_text()
    assert f"- `{OFF}`, call 1: FAIL" in question and marked in question
    interventions = run.ledger.rows("SELECT kind, text FROM interventions WHERE kind='rulings'")
    assert interventions and OFF in interventions[0]["text"]


def test_a_ruling_on_a_check_the_question_didnt_show_is_refused(tmp_path: Path) -> None:
    run = planted(tmp_path, tool("bench", command=OFF), ASK, SEND, answers=("FAIL",))
    assert run.drive().name == "ask"
    wrong = {"check": "wall pane.step", "ruling": "It's fine."}
    found = {"pick": "A", "reason": "Reads right.", "by": "sponsor", "rulings": [wrong]}
    (run.folder / "asks" / "1" / "pick.json").write_text(json.dumps(found))
    with pytest.raises(Refused, match="isn't a held check the question showed"):
        loaded(run).resume()


def test_a_ruling_names_its_figures_or_none() -> None:
    off = Tried(1, OFF.split(), False, "FAIL")
    (held,) = holding.failing([off], [], {FRAME, "pane.step"}, None, None)
    assert Ruling(OFF.split(), "the Sponsor", "x", 1).of(held)
    assert Ruling(f"capture {FRAME} pane.step".split(), "the Sponsor", "x", 1).of(held)
    assert not Ruling(LIPS.split(), "the Sponsor", "x", 1).of(held)


# The cold review of mqucifer/print-shop#412


def test_a_check_on_files_in_a_made_folder_is_held_while_they_are_there(tmp_path: Path) -> None:
    """`panes/` is a folder runs make, which a clean run leaves out: its files are still there."""
    light = f"light panes/a.stl {FRAME}"
    run = planted(tmp_path, tool("bench", command=light), answers=("FAIL",))
    (run.work / "panes").mkdir()
    (run.work / "panes" / "a.stl").write_text("x")
    assert run.drive().name == "blocked"
    assert [h.check[0] for h in run._holding()] == ["light"]
    assert run._gone_held() == []
    (run.work / "panes" / "a.stl").unlink()
    assert run._holding() == [] and [h.check[0] for h in run._gone_held()] == ["light"]


def test_a_ruling_without_figures_never_marks_the_needs_own_check() -> None:
    wanted = [Wanted("lips", LIPS, LIPS.split())]
    present = {FRAME, "pane.step"}
    tries = [Tried(1, OFF.split(), False, "FAIL"), Tried(2, LIPS.split(), False, "FAIL")]
    bare = Ruling(f"capture {FRAME} pane.step".split(), "the Sponsor", "Fine as it is.", 1)
    found = holding.failing(tries, wanted, present, None, None, rulings=[bare])
    assert [(bool(h.needs), bool(h.ruled)) for h in found] == [(False, True), (True, False)]
    said = holding.said(found)
    assert said.count("ruled by the Sponsor") == 1
    assert "`lips` runs it as" in said and "which `done` checks" in said


def test_a_ruling_on_a_needs_own_check_or_at_figures_no_try_was_at_is_refused(
    tmp_path: Path,
) -> None:
    run = planted(tmp_path, tool("bench", command=LIPS), ASK, SEND, answers=("FAIL", "FAIL"))
    assert run.drive().name == "ask"
    ask = run.folder / "asks" / "1" / "pick.json"
    base = {"pick": "A", "reason": "Reads right.", "by": "sponsor"}
    ask.write_text(json.dumps({**base, "rulings": [{"check": LIPS, "ruling": "It's fine."}]}))
    with pytest.raises(Refused, match="is `lips`'s own check, which `done` reads"):
        loaded(run).resume()

    other = planted(
        tmp_path / "other", tool("bench", command=OFF), ASK, SEND, answers=("FAIL", "FAIL")
    )
    assert other.drive().name == "ask"
    missed = f"capture {FRAME} pane.step --min-visible 40"
    (other.folder / "asks" / "1" / "pick.json").write_text(
        json.dumps({**base, "rulings": [{"check": missed, "ruling": "It's fine."}]})
    )
    with pytest.raises(Refused, match="names figures no held try of it was at"):
        loaded(other).resume()


def argv(command: str) -> list[str]:
    return command.split()


def test_a_needs_own_command_with_its_views_in_another_order_or_a_default_written_out() -> None:
    need = "render pane.step --views top side"
    wanted = [Wanted("look", need, need.split())]
    assert holding.own_need(argv("render pane.step --views side top"), wanted)
    assert holding.own_need(argv("render pane.step --views side top --size 768"), wanted)
    assert not holding.own_need(argv("render pane.step --views side"), wanted)
    lights = [Wanted("lit", "light pane.step", ["light", "pane.step"])]
    assert holding.own_need(argv("light pane.step --rays 4000 --layer 0.20"), lights)
    assert not holding.own_need(argv("light pane.step --rays 2000"), lights)
