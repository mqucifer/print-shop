"""A run stops going round in circles (mqucifer/print-shop#525): a turn cut off with no tool call
is followed by an action, a check failing the same way is asked about before it runs again, and
needs a reopening left behind are named at each part-file write. The scripted model stands in for
the served one, and a box answers each bench command: no model call and no Docker anywhere. The
parts and figures are made up.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from print_shop.rounds.session import ACT_NEXT, Session
from tests.rounds_fakes import Scripted, tool
from tests.test_asking import CIRCLING, DRAFTING, THINKING, Desk, Killed, cut, events, rebuilds
from tests.test_asking import session as a_session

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
    assert "`write` and `run` what you have, one `bench` check of it, or `ask`" in refused
    # The lock is as it was: a second quiet call with no script narrows the tools.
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

