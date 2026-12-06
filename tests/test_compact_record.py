"""A compaction rebuilds the conversation from the record, as a restart does, and keeps the newest
turns whole (mqucifer/print-shop#527); and the reasoning trim is settable at a start and a resume.
No Docker and no model: a scripted model drives each run, and a box answers each bench command.

Every request, reply and figure here is made up in the test.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from print_shop.rounds import by_approval, prompt, transcript
from print_shop.rounds.run import BREAKDOWN_KEPT, CONTEXT_FULL, MAIN_COPY_CHARS, Run
from print_shop.rounds.session import EARLIER_NOTE, KEEP_TURNS, LOCK_STILL, OLD_NOTE, Session
from tests.rounds_fakes import Scripted, Spoken, tool
from tests.test_asking import session as asking_session
from tests.test_drafted_stop import ASK, OFF, compacting, planted
from tests.test_effort import BLOCKED, Told, cli
from tests.test_rounds import Echo, session


def events(s: Session, kind: str) -> list[dict[str, Any]]:
    return [e for e in transcript.events_of(s.events) if e["kind"] == kind]


def assistants(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [m for m in messages if m["role"] == "assistant"]


def rebuilds(s: Session, model: Scripted) -> None:
    """Every request is the one the records rebuild."""
    for n, body in enumerate(model.bodies, 1):
        assert transcript.rebuild(s.events, n)["messages"] == body["messages"], n


def turns(n: int) -> list[list[dict[str, Any]]]:
    return [[tool("bench", command=f"info part-{i}.step")] for i in range(1, n + 1)]


def over_at(s: Session, before: set[int]) -> None:
    """Compaction before each call in `before`, as if the conversation were over its line."""
    real = s.compact

    def compact() -> None:
        before.discard(s.requests + 1)
        real()

    s.estimate = lambda: 10**9 if s.requests + 1 in before else 0  # type: ignore[method-assign]
    s.compact = compact  # type: ignore[method-assign]


# 1. The session: the record, then the newest turns whole


def test_a_compaction_keeps_the_opening_and_the_newest_turns_whole(tmp_path: Path) -> None:
    model = Scripted(*turns(8), [tool("stop")])
    s = session(tmp_path, model)
    assert s.go().name == "blocked"
    s.compact()
    assert s.messages[:2] == [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "go"},
    ], "with no record given, the record is the conversation's own opening"
    kept = assistants(s.messages)
    assert len(kept) == KEEP_TURNS
    assert [m["reasoning_content"] for m in kept] == ["", "", "thinking 9"], (
        "only the newest keeps its reasoning"
    )
    called = [json.loads(m["tool_calls"][0]["function"]["arguments"]) for m in kept]
    assert called[:2] == [{"command": "info part-7.step"}, {"command": "info part-8.step"}]
    assert "part-6" not in json.dumps(s.messages), "a turn before them goes whole"
    replies = [m for m in s.messages if m["role"] == "tool"]
    assert [m["content"] for m in replies] == ["bench did it", "bench did it", "stopped"]
    assert transcript.conversation(s.events) == s.messages, "a snapshot from the first message"
    (compacted,) = [e for e in events(s, "snapshot") if e.get("why") == "compacted"]
    assert compacted["from"] == 0


def test_the_size_after_a_compaction_doesnt_grow_with_the_turns_before_it(tmp_path: Path) -> None:
    sizes = []
    for n in (5, 40):
        (tmp_path / str(n)).mkdir()
        model = Scripted(*turns(n), [tool("stop")])
        s = session(tmp_path / str(n), model)
        s.go()
        s.compact()
        sizes.append((len(s.messages), len(json.dumps(s.messages))))
    (few, few_chars), (many, many_chars) = sizes
    assert few == many
    # Only the numbers in the kept turns differ: `part-5` and `part-40`, `call-6` and `call-41`.
    assert abs(many_chars - few_chars) < 20, "in place, every turn left its call and a gist"


def test_every_request_rebuilds_across_compactions_and_a_resume_has_the_kept_replies(
    tmp_path: Path,
) -> None:
    model = Scripted(*turns(8), [tool("stop")])
    s = session(tmp_path, model)
    over_at(s, {4, 7})
    s.after_compaction = lambda: "Compacted. A note."
    assert s.go().name == "blocked"
    assert s.compactions == 2
    rebuilds(s, model)
    (first, second) = events(s, "compacted")
    assert (first["turns_dropped"], first["turns_kept"]) == (0, 3)
    assert (second["turns_dropped"], second["turns_kept"]) == (3, 3)
    back = Session(
        tools=Echo(), send=model, alias="crew-code-think", events=s.events, sleep=lambda _: None
    )
    back.restore()
    assert back.messages == s.messages
    assert back.replies == s.replies, "the kept replies, at their new places"
    assert back.compactions == 2
    assert back.notes_at == s.notes_at


class Runs(Echo):
    """Each `run` answered with a traceback, which the run's next reading needs."""

    def call(self, name: Any, raw: Any) -> Any:
        judged = super().call(name, raw)
        if name == "run":
            judged.reply = "exit 1 after 0.4s\nTraceback:\nValueError: lip 0.35 under 0.4"
        return judged


def test_the_latest_run_reply_stays_whole_when_its_turn_is_older(tmp_path: Path) -> None:
    # In place of what `test_rounds.py` and `test_memory.py` held of the latest `run` reply
    # staying whole: its turn may now go, and its reply comes after the record.
    model = Scripted(
        [tool("run", path="make.py")],
        *turns(4),
        [tool("x")],
        [tool("x")],
        [tool("stop")],
    )
    s = session(tmp_path, model, Runs())
    s.go()
    s.compact()
    said = [m["content"] for m in s.messages if m["role"] == "user"]
    assert said[1] == (
        "Your latest run's reply, whole, from your `run` of `make.py`:\n\n"
        "exit 1 after 0.4s\nTraceback:\nValueError: lip 0.35 under 0.4"
    )
    s.compact()
    assert "ValueError: lip 0.35" in json.dumps(s.messages), "and again at the next"
    back = Session(
        tools=Runs(), send=model, alias="crew-code-think", events=s.events, sleep=lambda _: None
    )
    back.restore()
    assert back.latest_run == s.latest_run, "a resume has it"


def test_a_run_reply_among_the_kept_turns_isnt_said_twice(tmp_path: Path) -> None:
    model = Scripted(*turns(4), [tool("run", path="make.py")], [tool("stop")])
    s = session(tmp_path, model, Runs())
    s.go()
    s.compact()
    assert json.dumps(s.messages).count("ValueError") == 1


def test_a_persons_words_the_record_gives_again_are_said_once(tmp_path: Path) -> None:
    note = "A note from the Sponsor:\n\nKeep the pane clear of the clip."
    model = Scripted(*turns(3), [tool("stop")])
    s = session(tmp_path, model)
    s.go()
    s.say(note)
    s.from_the_record = lambda: [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": f"The record.\n\n{note}\n\nThe needs."},
    ]
    s.compact()
    assert json.dumps(s.messages).count("Keep the pane clear") == 1
    assert s.messages[-1]["role"] == "tool", "the note in the kept turns went"
    assert transcript.conversation(s.events) == s.messages


def test_an_earlier_note_among_the_kept_turns_becomes_a_note(tmp_path: Path) -> None:
    model = Scripted(*turns(4), [tool("stop")])
    s = session(tmp_path, model)
    over_at(s, {3, 4})
    said = iter(["Compacted. First.", "Compacted. Second."])
    s.after_compaction = lambda: next(said)
    s.go()
    users = [m["content"] for m in model.bodies[3]["messages"] if m["role"] == "user"]
    assert users[-2:] == [EARLIER_NOTE, "Compacted. Second."]


def test_a_note_from_before_notes_were_kept_by_place_is_known_by_its_opening(
    tmp_path: Path,
) -> None:
    # Kept from `test_keep.py`, where it said this note before the first turn: that's now the
    # conversation's opening, so it's said after one, among the turns compaction keeps.
    model = Scripted([tool("x")], [tool("x")], [tool("stop")])
    s = session(tmp_path, model)
    s.go()
    s.messages.insert(3, {"role": "user", "content": f"{OLD_NOTE}\n- `thin a.step`: FAIL"})
    s.compact()
    assert EARLIER_NOTE in [m.get("content") for m in s.messages]


def test_a_cut_off_newest_turn_stays_without_its_reasoning(tmp_path: Path) -> None:
    model = Scripted(
        [tool("x")],
        Spoken([tool("x")], reasoning="a plan " * 50, finish="length"),
        [tool("stop")],
    )
    s = session(tmp_path, model, calls=2)
    assert s.go().name == "call_cap"
    s.compact()
    assert [m["reasoning_content"] for m in assistants(s.messages)] == ["", ""], (
        "mqucifer/print-shop#47: a cut-off call's reasoning isn't sent back, compacted or not"
    )


def test_a_compaction_under_the_lock_says_it_still_holds(tmp_path: Path) -> None:
    model = Scripted("thinking aloud", "thinking aloud", [tool("blocked", reason="x")])
    s = asking_session(tmp_path, model)
    over_at(s, {3})
    s.after_compaction = lambda: "Compacted. A note."
    s.go()
    assert s.only == (), "the stop unlocked it"
    note = model.bodies[2]["messages"][-1]["content"]
    assert note.startswith("Compacted. A note.\n\n" + LOCK_STILL.format(at=2))
    assert "Only `ask`, `send_ask` and `blocked` work until you've asked or ended." in note


# 2. The run: the record as a restart gives it, the main script whole, then the note


def stretched(tmp_path: Path, at: int, *more: Any) -> tuple[Run, dict[str, Any]]:
    """A run with a fact, a person's note, a failing check and a drafted stop, compacted before
    call `at`, with what a restart from the record would have said there."""
    run = planted(
        tmp_path,
        tool("fact", name="lip", text="The lip is 1.2 mm.", **{"from": "call 1"}),
        tool("write", path="make.py", content="a = 1\n"),
        tool("edit", path="make.py", old="a = 1", new="a = 2"),
        tool("bench", command=OFF),
        ASK,
        *turns(4),
        *more,
        answers=("FAIL",),
    )
    run.state.notes.append("Keep the pane clear of the clip.")
    run.state.notes_from.append("sponsor")
    seen: dict[str, Any] = {}
    compacting(run, {at})
    real = run.session.compact

    def compact() -> None:
        seen["restart"] = run._record_text(CONTEXT_FULL)
        real()

    run.session.compact = compact  # type: ignore[method-assign]
    return run, seen


def test_a_compaction_keeps_all_a_restart_from_the_record_keeps(tmp_path: Path) -> None:
    run, seen = stretched(tmp_path, 9)
    assert run.drive().name == "blocked"
    body = transcript.rebuild(run.session.events, 9)
    said = "\n\n".join(str(m.get("content")) for m in body["messages"])
    restart = seen["restart"].split("\n\n")
    closing = restart.pop()
    assert closing.startswith("An earlier conversation about this ran out of room")
    lost = [block for block in restart if block not in said]
    assert lost == [], "the request, the answers and notes, the needs, the facts, the stage, "
    "the drafted stop and each check's latest tries"
    note = body["messages"][-1]["content"]
    assert note.startswith("DRAFTED, NOT SENT: the stop `S1` is drawn"), "it leads the note"
    assert f"- `{OFF}`, call 4: FAIL" in note, "the failing checks, singled out"
    assert "The lip is 1.2 mm." in note
    assert said.count("The lip is 1.2 mm.") == 1, "the facts are said once, in the note"
    assert said.count("DRAFTED, NOT SENT") == 1
    opening = body["messages"][1]["content"]
    assert opening.endswith(prompt.AGAIN_WHY["compacted"] + prompt.AGAIN_TRIES)
    assert "record/ROUNDS.md" not in opening.split("\n\n")[-1], "not read again at each one"
    assert len(assistants(body["messages"])) == KEEP_TURNS
    assert run.state.restarts == 0 and run.state.restart_kinds == [], "it isn't a restart"


def test_a_compaction_gives_the_main_script_whole_as_it_stands(tmp_path: Path) -> None:
    run, _ = stretched(tmp_path, 9)
    run.drive()
    body = transcript.rebuild(run.session.events, 9)
    copies = [
        str(m["content"]) for m in body["messages"] if "Your main script" in str(m["content"])
    ]
    assert copies == [
        "Your main script, as it stands now, so there's no need to `read` it again:\n\n"
        "`make.py`, lines 1-1 of 1:\n    1| a = 2"
    ]
    assert body["messages"].index(
        next(m for m in body["messages"] if m["content"] == copies[0])
    ) < body["messages"].index(assistants(body["messages"])[0]), "before the kept turns"
    assert run.tools.known["make.py"][1] == 8, "the model has it whole, as after a read"


def test_the_main_script_is_dones_or_else_the_one_changed_most(tmp_path: Path) -> None:
    run, _ = stretched(tmp_path, 99)
    run.drive()
    (run.work / "probe.py").write_text("p = 1\n")
    run.session.changes["probe.py"] += 1
    run.session.changed_at["probe.py"] = 9
    assert run._main_script() == "make.py", "changed twice, against once"
    run.state.done_args = {"script": "probe.py"}
    assert run._main_script() == "probe.py", "the one `done` names"
    run.state.done_args = {"script": "./make2.py"}
    assert run._main_script() == "make.py", (
        "a `done` refused for a file that isn't there keeps its name, but it isn't the script"
    )
    run.session._changed("edit", {"path": "./probe.py", "ok": True}, "ok")
    run.session._changed("edit", {"path": "probe.py", "ok": True}, "ok")
    run.session._changed("edit", {"path": "work/probe.py", "ok": True}, "ok")
    assert run.session.changes["work/probe.py"] == 1, "a folder named `work` is its own path"
    run.state.done_args = None
    assert run.session.changes["probe.py"] == 3, "`./probe.py` and `probe.py` are one file"
    assert run._main_script() == "probe.py"
    (run.work / "probe.py").write_text("p = 1\n" * MAIN_COPY_CHARS)
    assert run._main_copy() == "", "one too large is left to `read`"


def test_a_compaction_in_the_record_counts_no_one_twice(tmp_path: Path) -> None:
    run, _ = stretched(tmp_path, 9)
    run._relay("note", "sponsor", "Keep it clear.")
    run.drive()
    rows = run.ledger.rows("SELECT kind FROM interventions WHERE run=?", "r")
    assert [r["kind"] for r in rows] == ["note"], "the kept turns' words aren't counted again"
    (row,) = run.ledger.rows("SELECT said FROM timeline WHERE run=? AND kind='compaction'", "r")
    cut = json.loads(row["said"])
    assert (cut["turns_dropped"], cut["turns_kept"]) == (5, 3)


# 3. The reasoning trim, settable at a start and a resume


def test_the_trim_is_set_at_a_resume_kept_for_every_process_and_turned_off_by_0(
    tmp_path: Path,
) -> None:
    run, _ = stretched(tmp_path, 99)
    run.drive()
    assert run.limits.trim_reasoning_at == 0
    before = run.state.trim_reasoning
    run.set_trim_reasoning(80_000, "operator")
    assert before is None and run.state.trim_reasoning == {"at": 80_000, "keep": 3}
    again = Run.load(run.folder, Scripted(), sleep=lambda _: None)
    assert again.session.limits.trim_reasoning_at == 80_000
    (said,) = events(again.session, "trim_reasoning")
    assert (said["at"], said["by"]) == (80_000, "operator")
    again.set_trim_reasoning(0, "operator")
    assert again.state.trim_reasoning is None
    assert Run.load(run.folder, Scripted()).session.limits.trim_reasoning_at == 0




# 4. One-off words a compaction would drop with their turn, said in the note


def test_the_note_points_at_the_breakdown_and_says_the_fixed_needs_stay_locked(
    tmp_path: Path, monkeypatch: Any
) -> None:
    run, _ = stretched(tmp_path, 99)
    run.drive()
    assert BREAKDOWN_KEPT not in run.compaction_note()
    (run.work / "record" / "breakdown.md").write_text("# Breakdown 1\n")
    assert BREAKDOWN_KEPT in run.compaction_note()
    run.state.needs[0]["fixed"] = True
    run._reopen("a passer-by", False)
    note = run.compaction_note()
    assert "stay as they are: a non-negotiable's need changes only by the Sponsor" in note
    run.state.needs_open = False
    assert "stay as they are" not in run.compaction_note(), "said while they're open"
    run.state.reapproved_lines = {
        "frame.step": "- `frame.step`, again",
        "clip.step": "- `clip.step`",
    }
    note = run.compaction_note()
    assert "- `frame.step`, again\n- `clip.step`" in note, "a later re-approval adds to them"
    assert note.count("A part you were given was approved again") == 1
    monkeypatch.setattr(
        by_approval, "withdrawn", lambda _ledger, _held: {"frame.step": "gone"}
    )
    monkeypatch.setattr(by_approval, "withdrawn_said", lambda _gone: ["WITHDRAWN"])
    note = run.compaction_note()
    assert "WITHDRAWN" in note
    assert "- `frame.step`, again" not in note, "withdrawn since, it's said as withdrawn only"
    assert "- `clip.step`" in note


# 5. The command line


def test_rounds_takes_a_trim_at_start_and_resume_and_refuses_a_negative_one_first(
    tmp_path: Path, monkeypatch: Any
) -> None:
    rounds = cli()
    models: list[Told] = []

    def sender() -> Told:
        models.append(Told(BLOCKED))
        return models[-1]

    monkeypatch.setattr(rounds, "Sender", sender)
    monkeypatch.setattr(rounds, "_ready", lambda _send: None)
    monkeypatch.setattr(rounds, "_offering", lambda _run, _opted=False: None)
    request = tmp_path / "request.md"
    request.write_text("A block.", encoding="utf-8")
    root = tmp_path / "runs"

    def main(*words: str) -> int:
        monkeypatch.setattr(sys, "argv", ["rounds.py", "--root", str(root), *words])
        return int(rounds.main())

    def state() -> dict[str, Any]:
        return dict(json.loads((root / "t-1" / "state.json").read_text()))

    assert main("start", "t-1", "--request", str(request), "--trim-reasoning-at", "80000") == 20
    assert state()["trim_reasoning"] == {"at": 80_000, "keep": 3}
    assert main("resume", "t-1", "--trim-reasoning-at", "-5", "--effort", "xhigh") == 3
    assert state()["effort"] is None, "refused before the effort was kept"
    assert main("resume", "t-1", "--trim-reasoning-at", "0") == 20
    assert state()["trim_reasoning"] is None
    with pytest.raises(SystemExit):
        main("start", "t-2", "--request", str(request), "--trim-reasoning", "--trim-reasoning-at=1")

