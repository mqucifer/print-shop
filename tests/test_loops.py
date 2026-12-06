"""A run stops going round in circles (mqucifer/print-shop#525): a turn cut off with no tool call
is followed by an action, a check failing the same way is asked about before it runs again, and
needs a reopening left behind are named at each part-file write. The scripted model stands in for
the served one, and a box answers each bench command: no model call and no Docker anywhere. The
parts and figures are made up.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from print_shop.rounds import nudge, stuck, transcript
from print_shop.rounds.needs import Need
from print_shop.rounds.run import Run
from print_shop.rounds.session import ACT_NEXT, Limits, Session
from tests import test_tweaks
from tests.rounds_fakes import Scripted, tool
from tests.test_asking import CIRCLING, DRAFTING, THINKING, Desk, Killed, cut, events, rebuilds
from tests.test_asking import session as a_session
from tests.test_holding import replies, settled, started
from tests.test_intake import PLAN_ASK, SENT, again, boxed, pick, to_the_plan
from tests.test_needs_swap_cost import HOLES_TOO_CLOSE, MARKS, MOVED, picked_with

# 1. A cut-off turn is followed by an action


def said_to(model: Scripted, n: int) -> str:
    """What the model was told after its call `n`, as the next request sent it."""
    return str(model.bodies[n]["messages"][-1]["content"])


def test_a_cut_reply_says_the_next_turn_has_to_act(tmp_path: Path) -> None:
    model = Scripted(cut(DRAFTING), [tool("blocked", reason="x")])
    s = a_session(tmp_path, model)
    assert s.go().name == "blocked"
    assert ACT_NEXT in said_to(model, 1)
    assert "Refused" not in said_to(model, 1), "the cut call itself isn't refused"
    (quiet,) = events(s, "quiet_reply")
    assert "after_cut" not in quiet


def test_a_quiet_turn_after_a_cut_and_a_read_is_refused_and_pointed_at_the_kept_script(
    tmp_path: Path,
) -> None:
    """On a design run a cut call's note was read, and the next call reasoned to the limit again
    with no tool: a `read` alone isn't acting."""
    model = Scripted(
        cut(DRAFTING),
        [tool("read", path="record/cut-reasoning-1.md")],
        THINKING,
        [tool("write", path="lid.py", content="x = 1\n")],
        THINKING,
        [tool("blocked", reason="x")],
    )
    s = a_session(tmp_path, model)
    assert s.go().name == "blocked"
    refused = said_to(model, 3)
    assert refused.startswith(
        "Refused: this turn ended without calling a tool, and call 1 was cut off at the answer's "
        "limit with none either"
    )
    assert "`write` the script kept in `record/cut-reasoning-1.md` as it stands" in refused
    # What the turn would have been told still follows.
    assert "You reasoned for 21,340 tokens" in refused
    # The write acted, so the quiet turn after it is only asked, as before.
    assert not said_to(model, 5).startswith("Refused")
    first, second, third = events(s, "quiet_reply")
    assert "after_cut" not in first and second["after_cut"] == 1 and "after_cut" not in third
    assert second["reply"] == refused
    rebuilds(s, model)


def test_a_second_cut_off_is_refused_and_pointed_at_its_own_kept_script(tmp_path: Path) -> None:
    model = Scripted(
        cut(DRAFTING),
        [tool("read", path="record/cut-reasoning-1.md")],
        cut(DRAFTING),
        "I'll write it now.",
        [tool("blocked", reason="x")],
    )
    s = a_session(tmp_path, model)
    assert s.go().name == "blocked"
    second = said_to(model, 3)
    assert second.startswith("Refused: this turn ended without calling a tool, and call 1 ")
    assert "`write` the script kept in `record/cut-reasoning-3.md`" in second, "the newest"
    assert ACT_NEXT in second
    # The cut-off it answers to is now the newest.
    third = said_to(model, 4)
    assert third.startswith("Refused: this turn ended without calling a tool, and call 3 ")
    assert [e.get("after_cut") for e in events(s, "quiet_reply")] == [None, 1, 3]


def test_a_cut_with_no_script_points_at_any_action(tmp_path: Path) -> None:
    model = Scripted(cut(CIRCLING), THINKING, [tool("blocked", reason="x")])
    s = a_session(tmp_path, model)
    assert s.go().name == "blocked"
    refused = said_to(model, 2)
    assert refused.startswith("Refused: ")
    # The lock is as it was: a second quiet call with no script narrows the tools, and the
    # refusal says only what it leaves open.
    assert "`ask` what's missing and `send_ask`, or end with `blocked`" in refused
    assert "or first, you may still build one change with `write` or `edit`" in refused
    assert events(s, "quiet_reply")[1]["only"] == ["ask", "send_ask", "blocked"]


@pytest.mark.parametrize("act", ["run", "bench", "ask", "needs"])
def test_any_call_but_reading_frees_the_next_turn(tmp_path: Path, act: str) -> None:
    model = Scripted(cut(CIRCLING), [tool(act)], THINKING, [tool("blocked", reason="x")])
    s = a_session(tmp_path, model)
    assert s.go().name == "blocked"
    assert not said_to(model, 3).startswith("Refused")


def test_a_stop_frees_the_next_turn(tmp_path: Path) -> None:
    model = Scripted(cut(CIRCLING), [tool("send_ask", says="x")])
    s = a_session(tmp_path, model)
    assert s.go().name == "ask"
    later = Scripted(THINKING, [tool("blocked", reason="x")])
    back = Session(
        tools=Desk(), send=later, alias="crew-code-think", events=s.events, sleep=lambda _: None
    )
    back.restore()
    assert back.cut_at == 0
    back.say("The pick.")
    assert back.go().name == "blocked"
    assert not said_to(later, 1).startswith("Refused")


def test_a_session_back_from_its_events_still_refuses_after_a_cut(tmp_path: Path) -> None:
    model = Killed(cut(DRAFTING), [tool("read", path="record/cut-reasoning-1.md")], THINKING)
    model.stop_at = 2
    s = a_session(tmp_path, model)
    with pytest.raises(KeyboardInterrupt):
        s.go()
    again = Scripted(THINKING, [tool("blocked", reason="x")])
    back = Session(
        tools=Desk(), send=again, alias="crew-code-think", events=s.events, sleep=lambda _: None
    )
    back.restore()
    assert (back.cut_at, back.cut_kept) == (1, ("record/cut-reasoning-1.md", True))
    assert back.go().name == "blocked"
    assert said_to(again, 1).startswith("Refused: ")
    assert "`record/cut-reasoning-1.md`" in said_to(again, 1)


def test_the_index_row_names_the_cut_it_was_refused_after(tmp_path: Path) -> None:
    from print_shop.rounds.run import Run

    model = Scripted(cut(CIRCLING), THINKING, [tool("blocked", reason="x")])
    run = Run.start(tmp_path, "r", "A block.", [], model, sleep=lambda _: None)
    assert run.drive().name == "blocked"
    rows = run.ledger.rows("SELECT at_call, said FROM timeline WHERE kind='asked'")
    assert [json.loads(r["said"]).get("after_cut") for r in rows] == [None, 1]



# 2. The same check failing the same way is asked about before it runs again

WALL = "wall pane.step references/frame.step --hole 1,2,3"


def walls(n: int, *figures: str) -> list[Any]:
    """`n` tries of the wall check, each at the next figure, or with none past them."""
    return [
        tool("bench", command=f"{WALL} --min-wall {figures[i]}" if i < len(figures) else WALL)
        for i in range(n)
    ]


def ran_walls(run: Any) -> int:
    return sum(1 for argv in run.box.asked if argv[0] == "wall")


def test_a_check_failing_the_same_way_4_times_isnt_run_again_until_asked(tmp_path: Path) -> None:
    run = started(
        tmp_path,
        *walls(5, "2", "1.5", "1", "0.5", "0.4"),
        tool("bench", command="info pane.step"),
        answers=("FAIL", "FAIL", "FAIL", "FAIL", "OK"),
    )
    assert run.drive().name == "blocked"
    told = replies(run)
    assert [t["outcome"] for t in told[:4]] == ["ok"] * 4
    refused = told[4]
    assert (refused["outcome"], refused["why"]) == ("failed", "same_verdict")
    assert ran_walls(run) == 4, "the fifth isn't run"
    said = refused["reply"]
    assert said.startswith(
        "Not run: `wall` on `pane.step`, `references/frame.step` has failed 4 times with the same "
        "verdict, FAIL, without passing, whatever its other arguments:"
    )
    assert "- call 1, `--hole 1,2,3 --min-wall 2`, the first try: FAIL" in said
    assert "- call 4, `--min-wall 0.5` (first try: `--min-wall 2`): FAIL" in said
    assert "`ask`, showing what you have" in said and "`set_aside` it with why" in said
    assert "`blocked`" in said
    assert refused["detail"]["same_verdict"] == {
        "command": "wall",
        "files": ["pane.step", "references/frame.step"],
        "verdict": "FAIL",
        "calls": [1, 2, 3, 4],
        "after": 4,
        "since": 0,
        "needs": [],
    }
    assert told[5]["outcome"] == "ok", "every other check runs"


def test_tries_with_other_verdicts_between_dont_count_toward_it(tmp_path: Path) -> None:
    run = started(
        tmp_path,
        *walls(7),
        answers=("FAIL", "DISAGREE", "FAIL", "DISAGREE", "FAIL", "FAIL"),
    )
    assert run.drive().name == "blocked"
    told = replies(run)
    assert [t["outcome"] for t in told[:7]] == ["ok"] * 6 + ["failed"]
    assert told[6]["detail"]["same_verdict"]["calls"] == [1, 3, 5, 6]


def test_no_answer_four_times_is_the_same_verdict_and_only_ask_lets_it_run(
    tmp_path: Path,
) -> None:
    """A disagreement isn't held, so `set_aside` can't take it: the way on is to ask."""
    run = started(tmp_path, *walls(5), answers=("DISAGREE",) * 4)
    assert run.drive().name == "blocked"
    said = replies(run)[4]["reply"]
    assert "with the same verdict, DISAGREE" in said
    assert "set_aside" not in said


def test_a_set_aside_lets_it_run_and_the_count_starts_from_it(tmp_path: Path) -> None:
    run = started(
        tmp_path,
        *walls(4),
        tool("set_aside", check=WALL, why="The hole is cut after printing."),
        *walls(5),
        answers=("FAIL",) * 8,
    )
    assert run.drive().name == "blocked"
    told = replies(run)
    assert told[4]["outcome"] == "ok"
    assert [t["outcome"] for t in told[5:9]] == ["ok"] * 4
    assert told[9]["why"] == "same_verdict"
    assert "since you set it aside at call 5" in told[9]["reply"]
    assert told[9]["detail"]["same_verdict"]["calls"] == [6, 7, 8, 9]


def test_a_pass_as_the_need_checks_it_starts_the_count_again_and_one_at_other_figures_doesnt(
    tmp_path: Path,
) -> None:
    need = Need("walls", "the walls hold", "chosen", "bench", command=f"{WALL} --min-wall 1.2")
    run = started(
        tmp_path,
        *walls(3, "1.2", "1.2", "1.2"),
        tool("bench", command=f"{WALL} --min-wall 1.2"),
        *walls(3, "0.5", "1.2", "1.2"),
        tool("bench", command=f"{WALL} --min-wall 0.3"),
        tool("bench", command=f"{WALL} --min-wall 1.2"),
        tool("bench", command=f"{WALL} --min-wall 1.2"),
        answers=("FAIL", "FAIL", "FAIL", "OK", "OK", "FAIL", "FAIL", "FAIL", "FAIL"),
    )
    settled(run, need)
    assert run.drive().name == "blocked"
    told = replies(run)
    # The pass at call 4 is the need's: the count starts again. The pass at 0.5 isn't.
    assert [t["outcome"] for t in told[:9]] == ["ok"] * 9
    refused = told[9]
    assert refused["why"] == "same_verdict"
    assert refused["detail"]["same_verdict"]["calls"] == [6, 7, 8, 9]
    assert refused["detail"]["same_verdict"]["needs"] == ["walls"]
    # A try at other figures reads the same need, so it counts.
    assert "- call 8, `--min-wall 0.3`" in refused["reply"]
    assert "`set_aside` can't take it, as `walls` runs it and `done` reads it" in refused["reply"]
    assert "without passing as a need checks it" in refused["reply"]


def test_a_verdict_its_need_declares_passing_is_a_pass(tmp_path: Path) -> None:
    """A part meant to come out reads `NOT HELD`, the bench's exit 1: its need's own command
    passing isn't a failure, however many times it's read."""
    slide = "clearance pane.step references/frame.step --slide +z"
    need = Need(
        "out", "the pane lifts out", "chosen", "bench", command=slide, verdicts=["NOT HELD"]
    )
    run = started(
        tmp_path, *[tool("bench", command=slide)] * 5, answers=("NOT HELD",) * 5
    )
    settled(run, need)
    assert run.drive().name == "blocked"
    assert [t["outcome"] for t in replies(run)[:5]] == ["ok"] * 5


HOLES = "wall bracket.step --hole-x"


def test_an_ask_sent_since_lets_it_run(tmp_path: Path) -> None:
    """The bracket's `holes` need runs `wall` on `bracket.step`: four tries at other figures fail
    the same way, the fifth isn't run, and once the plan's ask has gone and been picked, it
    runs."""
    tries = [[tool("bench", command=f"{HOLES} {x}")] for x in (11, 12, 13, 14, 15)]
    run = to_the_plan(tmp_path, *tries, [PLAN_ASK], SENT)
    boxed(run, 1, 1, 1, 1)
    assert run.drive().name == "ask"
    benched = [t for t in replies(run) if t["name"] == "bench"]
    assert [t["outcome"] for t in benched] == ["ok"] * 4 + ["failed"]
    assert benched[4]["detail"]["same_verdict"]["needs"] == ["holes"]
    pick(run, 1, "yes")
    run = again(run, [tool("bench", command=f"{HOLES} 16")], codes=(1,))
    run.resume()
    run.drive()
    assert turns_after(run)[0]["outcome"] == "ok", turns_after(run)[0]["reply"]


def four_failed(run: Run, argv: list[str], at_call: int, via: str | None = None) -> None:
    """Four failed tries of a check, kept as the bench keeps them."""
    for _ in range(4):
        record = {"verdict": "FAIL", "why": "too thin"}
        run.ledger.bench_call(run.state.name, 1, at_call, argv, 1, record, {}, 0.1, via=via)


def test_a_script_s_tries_dont_count(tmp_path: Path) -> None:
    """A script sweeping figures in one `run` would spend the count before the check was benched
    once by hand."""
    run = started(tmp_path, *walls(4), answers=("FAIL",) * 4, limits=Limits(calls=4))
    for lip in ("2", "1.5", "1", "0.5", "0.4"):
        run.script_benched([{"argv": [*WALL.split(), "--min-wall", lip], "code": 1}])
    assert run.drive().name == "call_cap"
    assert ran_walls(run) == 4, "the model's own four ran"
    assert run.bench_refused(WALL.split()) is not None, "and they're what's counted"
    fresh = started(tmp_path / "s")
    four_failed(fresh, WALL.split(), 1, via="run")
    assert fresh.bench_refused(WALL.split()) is None


def test_a_blocked_ending_starts_the_count_again(tmp_path: Path) -> None:
    run = started(tmp_path, *walls(4), answers=("FAIL",) * 4)
    assert run.drive().name == "blocked"
    assert run.state.checks_from == 5
    assert run.bench_refused(WALL.split()) is None


def test_a_silent_resume_keeps_the_count_and_one_with_a_note_starts_it_again(
    tmp_path: Path,
) -> None:
    """A resume after a crash or a limit brings nothing new: restarted often, a run would never
    have to ask."""
    run = started(tmp_path, *walls(4), answers=("FAIL",) * 4, limits=Limits(calls=4))
    assert run.drive().name == "call_cap"
    refused = run.bench_refused(WALL.split())
    assert refused is not None and "without passing" in refused.reply
    silent = Run.load(run.folder, Scripted([tool("blocked", reason="x")]), sleep=lambda _: None)
    silent.resume()
    assert silent.state.checks_from == 0
    assert silent.bench_refused(WALL.split()) is not None
    back = Run.load(run.folder, Scripted([tool("blocked", reason="x")]), sleep=lambda _: None)
    back.resume(note="Go on.", note_from="sponsor")
    assert back.bench_refused(WALL.split()) is None
    four_failed(back, WALL.split(), 5)
    again_refused = back.bench_refused(WALL.split())
    assert again_refused is not None
    assert "since a person last spoke or the run ended `blocked`, at call 4" in again_refused.reply


def test_a_send_back_starts_the_count_again(tmp_path: Path) -> None:
    run = test_tweaks.approved(tmp_path)
    argv = ["wall", "block.step", "--min-wall", "2"]
    four_failed(run, argv, run.session.requests)
    assert run.bench_refused(argv) is not None
    run.send_back("sponsor", "The walls are too thin.")
    assert run.bench_refused(argv) is None


def test_tries_at_other_figures_reading_the_needs_verdict_dont_count(tmp_path: Path) -> None:
    """A part meant to come out reads `NOT HELD`, its need's verdict: tries at other figures
    reading it aren't failures, so the need's own command isn't refused after four of them."""
    slide = "clearance pane.step references/frame.step --slide +z"
    need = Need(
        "out", "the pane lifts out", "chosen", "bench", command=slide, verdicts=["NOT HELD"]
    )
    run = started(
        tmp_path,
        *[tool("bench", command=f"{slide} --step {x}") for x in ("1", "2", "3", "4")],
        tool("bench", command=slide),
        answers=("NOT HELD",) * 5,
    )
    settled(run, need)
    assert run.drive().name == "blocked"
    assert [t["outcome"] for t in replies(run)[:5]] == ["ok"] * 5


def test_the_count_leaves_out_wrong_commands_and_passes_at_other_settings() -> None:
    def tried(n: int, lip: str, code: int, verdict: str) -> nudge.Try:
        return nudge.Try(n, ["wall", "a.step", "--min-wall", lip], code, verdict)

    need = "wall a.step --min-wall 1.2"
    wanted = [nudge.Wanted("w", need, need.split())]
    check = ("wall", ("a.step",))
    tries = [
        tried(1, "1.2", 1, "FAIL"),
        tried(2, "0.5", 0, "OK"),
        tried(3, "1.2", 3, ""),
        tried(4, "1.2", 1, "FAIL"),
        tried(5, "1", 1, "FAIL"),
    ]
    assert nudge.same_verdict(tries, check, wanted, 0, 4) == []
    more = [*tries, tried(6, "1.2", 1, "FAIL")]
    assert [t.at_call for t in nudge.same_verdict(more, check, wanted, 0, 4)] == [1, 4, 5, 6]
    assert nudge.same_verdict(more, check, wanted, 1, 4) == [], "since an ask at call 1"
    assert nudge.same_verdict(more, check, wanted, 0, 0) == [], "0 is never"
    passed = [*more[:2], tried(3, "1.2", 0, "OK"), *more[3:]]
    assert nudge.same_verdict(passed, check, wanted, 0, 4) == [], "a pass as the need checks it"


def test_the_limit_is_recorded_on_the_run() -> None:
    assert Limits().recorded()["same_verdict"] == 4


# 3. Needs a reopening left open are named at each part-file write

UNSENT = "aren't sent again yet, so at the next stop they'd describe the files as they were before"


def turns_after(run: Run) -> list[dict[str, Any]]:
    """The replies since the resume: the tool events after the last `resumed` one."""
    found: list[dict[str, Any]] = []
    for event in transcript.events_of(run.session.events):
        if event["kind"] == "resumed":
            found = []
        elif event["kind"] == "tool":
            found.append(event)
    return found


def unsent_now(run: Run) -> dict[str, Any] | None:
    """The run's reopening not yet answered, read afresh."""
    return run.state.needs_unsent


def test_after_a_fix_first_each_part_file_write_names_the_needs_not_sent_again(
    tmp_path: Path,
) -> None:
    run = again(
        picked_with(tmp_path, [HOLES_TOO_CLOSE]),
        [tool("write", path="bracket.step", content="the bracket, its holes moved")],
        [tool("read", path="bracket.step")],
        [tool("write", path="make.py", content="print('no part written')\n")],
        [tool("bench", command="info bracket.step")],
        [tool("write", path="bracket.step", content="the bracket, its holes moved again")],
        [tool("needs", needs=MOVED, against_note=MARKS)],
        [tool("write", path="bracket.step", content="the bracket, after the needs")],
    )
    run.resume(reopen_needs=True)
    assert run.state.needs_unsent is not None
    assert run.state.needs_unsent["whence"] == "the pick's fix-first"
    run.drive()
    told_now = turns_after(run)
    names = [t["name"] for t in told_now]
    assert names[:7] == ["write", "read", "write", "bench", "write", "needs", "write"]
    first = told_now[0]["reply"]
    assert unsent_now(run) is None, "cleared once the needs are taken"
    assert first.startswith("You wrote `bracket.step`. The needs reopened at call "), first
    assert f", by the pick's fix-first, {UNSENT}:" in first
    # The needs reading the file just written come first, each saying so.
    assert "- `holds`: " in first and "it reads `bracket.step`, which this call wrote" in first
    assert "each marked kept or changed against the note in `against_note`" in first
    assert told_now[0]["detail"]["stuck"]["unsent"]["written"] == ["bracket.step"]
    assert set(told_now[0]["detail"]["stuck"]["unsent"]["needs"]) >= {"holds", "holes"}
    # Said once a write: not on a read, a script with no part, or a check of the files.
    for i in (1, 2, 3):
        assert UNSENT not in told_now[i]["reply"], i
    assert stuck.REOPENED in told_now[3]["reply"], "the bench still leads with it"
    assert UNSENT in told_now[4]["reply"], "and again at the next write"
    assert told_now[5]["outcome"] == "ok", told_now[5]["reply"]
    assert UNSENT not in told_now[6]["reply"], "the needs went: nothing more"


def test_a_stop_ends_it(tmp_path: Path) -> None:
    run = again(
        picked_with(tmp_path, [HOLES_TOO_CLOSE]),
        [tool("ask", question="Is the profile right?", stop="S1", pictures=["profile.png"])],
        SENT,
    )
    run.resume(reopen_needs=True)
    assert run.state.needs_unsent is not None
    assert run.drive().name == "ask", turns_after(run)[0]["reply"]
    assert unsent_now(run) is None


def test_a_none_at_the_plan_names_the_needs_without_marks(tmp_path: Path) -> None:
    run = to_the_plan(tmp_path, [PLAN_ASK], SENT)
    assert run.drive().name == "ask"
    pick(run, 1, "none")
    run = again(run, [tool("write", path="bracket.step", content="a new bracket")])
    run.resume()
    assert run.state.needs_unsent is not None
    run.drive()
    said = turns_after(run)[0]["reply"]
    assert said.startswith("You wrote `bracket.step`. The needs reopened at call ")
    assert ", by the `none` at the plan, " in said
    assert "against_note" not in said
    assert "changed where the files moved on and as it was where it still holds" in said


def test_a_reopening_before_the_needs_are_settled_leaves_nothing(tmp_path: Path) -> None:
    run = started(tmp_path)
    run._left_unsent("the note")
    assert run.state.needs_unsent is None


def test_blocked_ends_the_reminder(tmp_path: Path) -> None:
    run = again(picked_with(tmp_path, [HOLES_TOO_CLOSE]), [tool("blocked", reason="Stuck.")])
    run.resume(reopen_needs=True)
    assert run.state.needs_unsent is not None
    assert run.drive().name == "blocked"
    assert unsent_now(run) is None


# Rule 1 under the ask-only lock


def test_under_the_lock_with_its_build_and_run_spent_the_refusal_says_what_it_allows(
    tmp_path: Path,
) -> None:
    model = Scripted(
        THINKING,
        THINKING,  # the lock
        [tool("write", path="a.py", content="x = 1\n")],
        [tool("run", path="a.py")],
        cut(DRAFTING),
        THINKING,
        [tool("blocked", reason="x")],
    )
    s = a_session(tmp_path, model)
    assert s.go().name == "blocked"
    refused = said_to(model, 6)
    assert refused.startswith("Refused: ")
    assert "`write` the script" not in refused.split("\n\n")[0]
    assert "`ask` what's missing and `send_ask`, or end with `blocked`" in refused
    assert "you may still read one check with `bench`" in refused.split("\n\n")[0]


def test_a_live_ending_frees_the_next_turn(tmp_path: Path) -> None:
    model = Scripted(cut(CIRCLING), [tool("send_ask", says="x")])
    s = a_session(tmp_path, model)
    assert s.go().name == "ask"
    assert s.cut_at == 0, "as a resume from the events reads it"
