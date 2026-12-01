"""`done`'s last refusal survives compaction, the same one three times running ends the run
`done_stuck`, compactions with no progress between them end it `thrashing`, and a refused
`done`'s arguments are kept for `"again": true` (mqucifer/print-shop#417). No Docker and no model:
a scripted model drives each planted run, and a box runs nothing. The parts and figures are made
up.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from print_shop.rounds import run as run_module
from print_shop.rounds import transcript
from print_shop.rounds.run import DONE_KEPT, Run
from print_shop.rounds.session import Limits
from tests.rounds_fakes import Scripted, tool
from tests.test_descriptions import LONGER, MAKE, again, changing, done, planned, told
from tests.test_drafted_stop import compacting
from tests.test_drafted_stop import planted as planted_glass

STALE = "descriptions_stale"
HOLDS = tool("restate", descriptions=[{"of": ["breakdown", "plan", "arm"], "holds": "As built."}])
#: The note's opening, as the issue gives it.
REFUSED = f"DONE REFUSED ({STALE}) at call 7"


def stale(root: Path, *turns: Any, limits: Limits | None = None) -> Run:
    """The bracket's plan passed, then two builds, the second changing the part, and `done` at
    call 7, refused as the descriptions are stale; then `turns`."""
    run = again(planned(root), [MAKE], [MAKE], [done()], *turns)
    if limits is not None:
        run.limits = run.session.limits = limits
    changing(run, LONGER)
    run.resume()
    return run


class Reading(Scripted):
    """A scripted model that does what a compaction's note says of a refused `done`: restates,
    then sends the kept arguments again."""

    def __call__(self, body: dict[str, Any]) -> dict[str, Any]:
        last = (body.get("messages") or [{}])[-1]
        if last.get("role") == "user" and "DONE REFUSED" in str(last.get("content")):
            self.turns[:0] = [[HOLDS], [tool("done", again=True, fix_shape="second")]]
        return super().__call__(body)


# 1. The last refusal leads the note after a compaction, and its steps are taken


def test_a_stale_refusal_survives_a_compaction_and_its_steps_are_taken(tmp_path: Path) -> None:
    run = stale(tmp_path)
    run.session.send = Reading([MAKE], [MAKE], [done()], [tool("bench", command="info x.step")])
    compacting(run, {8})
    assert run.drive().name == "met"
    note = transcript.rebuild(run.session.events, 8)["messages"][-1]
    assert note["role"] == "user"
    assert note["content"].startswith(REFUSED + ". Nothing was handed over.")
    assert "Nothing was checked: these describe the part as it was" in note["content"]
    assert "say why with `restate` and `holds`" in note["content"]
    assert "Then `done` again." in note["content"]
    assert DONE_KEPT in note["content"]
    assert "ends the run `done_stuck`" in note["content"]
    restated, met = told(run)[-2:]
    assert restated["name"] == "restate" and restated["outcome"] == "ok"
    assert met["name"] == "done" and met["outcome"] == "ok"
    assert run.state.done_refused is None, "a done that ran clears it"
    kept = run.state.done_args
    assert kept is not None and kept["fix_shape"] == "second"
    assert kept["script"] == "make.py" and kept["part"] == ["bracket.step"]


def test_each_refusal_says_its_arguments_are_kept(tmp_path: Path) -> None:
    run = stale(tmp_path)
    run.drive()
    refused = next(r for r in told(run) if r["name"] == "done")
    assert refused["why"] == STALE and refused["reply"].endswith("\n\n" + DONE_KEPT)
    kept = run.state.done_refused
    assert kept is not None and (kept["why"], kept["at_call"], kept["times"]) == (STALE, 7, 1)


def test_a_conversation_started_again_from_the_record_leads_with_the_refusal(
    tmp_path: Path,
) -> None:
    run = stale(tmp_path)
    run.drive()
    run._from_the_record()
    opening = run.session.messages[1]["content"]
    assert REFUSED in opening
    assert "say why with `restate` and `holds`" in opening


def test_a_long_refusal_keeps_its_start_and_its_steps() -> None:
    reply = "Nothing was checked: " + "x" * 3000 + " Then `done` again."
    quoted = run_module._quoted(reply)
    assert quoted.startswith("Nothing was checked: ") and quoted.endswith("Then `done` again.")
    assert "characters left out" in quoted and len(quoted) < 1600


# 2. The same refusal three times running ends the run `done_stuck`


def test_the_same_refusal_three_times_running_ends_done_stuck(tmp_path: Path) -> None:
    run = stale(tmp_path, [done()], [tool("bench", command="info x.step")], [done()], [MAKE])
    ending = run.drive()
    assert ending.name == run_module.DONE_STUCK
    assert ending.said["refusal"] == STALE and ending.said["at_calls"] == [7, 8, 10]
    assert ending.said["limit"] == 3
    assert "refused `descriptions_stale` 3 times running" in ending.said["why"]
    assert "say why with `restate` and `holds`" in ending.said["reply"]
    assert run.state.ending is not None and run.state.ending["name"] == run_module.DONE_STUCK
    said = run_module.what_next(run, ending)
    assert said.startswith("ended: done_stuck: `done` was refused `descriptions_stale` 3 times")
    assert "Nothing was handed over" in said
    assert run.ledger.rows("SELECT COUNT(*) AS n FROM readings")[0]["n"] == 0, "nothing ran"


def test_another_refusal_between_starts_the_count_again(tmp_path: Path) -> None:
    run = stale(
        tmp_path,
        [done()],
        [tool("done", script="nowhere.py", part=["bracket.step"], fix_shape="x", closing="y")],
        [done()],
    )
    assert run.drive().name == "blocked"
    kept = run.state.done_refused
    assert kept is not None and kept["why"] == STALE and kept["times"] == 1


def test_a_resume_after_done_stuck_starts_the_count_again(tmp_path: Path) -> None:
    run = stale(tmp_path, [done()], [done()])
    assert run.drive().name == run_module.DONE_STUCK
    run = again(run, [done()])
    changing(run)
    run.resume(note="The breakdown still holds: say so with restate.")
    kept = run.state.done_refused
    assert kept is not None and kept["times"] == 0, "the refusal stands, its count from here"
    assert run.drive().name == "blocked"
    assert run.state.done_refused is not None and run.state.done_refused["times"] == 1


# 3. A refused `done`'s arguments, sent again by reference


def test_again_with_nothing_kept_is_refused(tmp_path: Path) -> None:
    run = again(planned(tmp_path), [tool("done", again=True)])
    run.resume()
    run.drive()
    refused = next(r for r in told(run) if r["name"] == "done")
    assert refused["why"] == "nothing_again" and "Send them whole" in refused["reply"]


def test_again_sends_the_kept_arguments_and_is_checked_as_any_done(tmp_path: Path) -> None:
    run = stale(tmp_path, [tool("done", again=True)], [HOLDS], [tool("done", again=True)])
    assert run.drive().name == "met"
    first, second, met = [r for r in told(run) if r["name"] == "done"]
    assert first["why"] == second["why"] == STALE, "the kept arguments are checked again"
    assert met["outcome"] == "ok"
    assert run.state.done_args is not None and run.state.done_args["fix_shape"] == "first"


# 4. Compactions with no progress between them end the run `thrashing`

READ = tool("read", path="make.py")


def test_compacting_while_only_reading_ends_the_run_thrashing(tmp_path: Path) -> None:
    run = planted_glass(tmp_path, READ, READ, tool("bench", command="info pane.step"), READ)
    run._progress_seed()  # the files planted after the start, as a run's own start sees them
    compacting(run, {2, 3, 4})
    ending = run.drive()
    assert ending.name == run_module.THRASHING
    assert ending.said["before_calls"] == [2, 3, 4] and ending.said["progress_at"] == 1
    assert ending.said["limit_compactions"] == 3
    assert "3 compactions in a row, before calls 2, 3, 4, came with no progress" in (
        ending.said["why"]
    )
    said = run_module.what_next(run, ending)
    assert said.startswith("ended: thrashing: 3 compactions in a row")
    # Restored from the events, as a resumed process has them, and a resume is progress.
    run = Run.load(run.folder, Scripted([READ], [tool("blocked", reason="Out.")]))
    assert run.session.compacted_before == [2, 3, 4]
    run.resume()
    assert run.state.progress_at == 4
    assert run.drive().name == "blocked", "compactions before the resume don't count again"


def test_compacting_as_often_while_writing_part_files_goes_on(tmp_path: Path) -> None:
    writes = [tool("write", path="pane.step", content=f"pane {n}\n") for n in range(6)]
    run = planted_glass(tmp_path, *writes)
    compacting(run, {2, 3, 4, 5, 6})
    assert run.drive().name == "blocked"
    assert run.session.compacted_before == [2, 3, 4, 5, 6]
    assert run.state.progress_at == 6


def test_done_with_the_same_arguments_again_isnt_progress(tmp_path: Path) -> None:
    run = stale(tmp_path)
    run.drive()
    assert run.state.progress_at == 7, "the first done's arguments are new"
    run.state.progress_at = 0
    run.done(dict(run.state.done_args or {}))
    assert run.state.progress_at == 0
    run.done({**(run.state.done_args or {}), "fix_shape": "other"})
    assert run.state.progress_at == run.session.requests
