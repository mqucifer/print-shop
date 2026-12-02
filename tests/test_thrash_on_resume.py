"""A resumed or sent-back run counts only the compactions after it for `thrashing`, and a run from
before the rule is read at its current call on load (mqucifer/print-shop#453). No Docker and no
model: a scripted model drives each run, and a box runs nothing. The parts and figures are made up.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from print_shop.rounds import run as run_module
from print_shop.rounds.run import APPROVED, Run
from print_shop.rounds.session import Limits
from tests.rounds_fakes import Scripted, tool
from tests.test_drafted_stop import compacting

READ = tool("read", path="references/note.txt")
OUT = tool("blocked", reason="Out.")
#: The old run's compactions, before calls 2 to 32, and its last call.
OLD = set(range(2, 33))
LAST = 33


def old(root: Path, last: dict[str, Any]) -> Run:
    """A run made before `thrashing`: 31 compactions in a row while it only read, then `last`
    at call 33. Its state keeps `progress_at` as such a run's does: none, or the default 0."""
    model = Scripted(*[[READ]] * (LAST - 1), [last])
    run = Run.start(
        root, "r", "A block.", [], model, Limits(thrash_compactions=0), sleep=lambda _: None
    )
    (run.work / "references" / "note.txt").write_text("a note\n")
    compacting(run, set(OLD))
    run.drive()
    assert run.session.requests == LAST and run.session.compacted_before == sorted(OLD)
    return run


def predating(run: Run, kept: str) -> None:
    """The run's state as one from before `progress_at`, or saved since with its default."""
    path = run.folder / "state.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    if kept == "missing":
        del state["progress_at"]
    else:
        state["progress_at"] = 0
    path.write_text(json.dumps(state), encoding="utf-8")


def approved(root: Path, kept: str) -> Run:
    """The old run at its stop for approval, approved, as the Sponsor's side-table part was."""
    run = old(root, tool("questions", questions="Anything else?"))
    run.state.stop = {"kind": "met", "n": 1}
    run.state.approvals = 1
    run.ledger.approval_asked(
        "r",
        1,
        round=1,
        at_call=LAST,
        sheet=None,
        sheet_sha=None,
        part_rows=[],
        part_hashes={},
        closing="Here it is.",
    )
    run.save()
    assert run.approve("sponsor", "Print it.").name == APPROVED
    predating(run, kept)
    return run


def loaded(run: Run, *turns: Any) -> Run:
    return Run.load(run.folder, Scripted(*turns), sleep=lambda _: None)


KEPT = pytest.mark.parametrize("kept", ["missing", "zero"])


# 1. A run from before the rule is read at its current call on load


@KEPT
def test_a_run_from_before_the_rule_is_read_at_its_current_call(tmp_path: Path, kept: str) -> None:
    run = approved(tmp_path, kept)
    again = loaded(run)
    assert again.session.compacted_before == sorted(OLD)
    assert again.state.progress_at == LAST, "never 0"
    assert again.thrash_due() is None


# 2. A send-back after approval, and a resume, start the count afresh


@KEPT
def test_a_sent_back_old_run_goes_on_until_three_new_compactions(
    tmp_path: Path, kept: str
) -> None:
    run = loaded(approved(tmp_path, kept), [READ], [READ], [READ], [READ], [OUT])
    run.send_back("sponsor", "Make the lip 1 mm deeper.", reopen_needs=True)
    assert run.state.progress_at == LAST
    compacting(run, {LAST + 2, LAST + 3})
    assert run.drive().name == "blocked", "two new compactions, the old ones not counted"
    assert run.session.compacted_before == [*sorted(OLD), LAST + 2, LAST + 3]


@KEPT
def test_a_sent_back_old_run_is_ended_after_three_new_compactions(
    tmp_path: Path, kept: str
) -> None:
    run = loaded(approved(tmp_path, kept), [READ], [READ], [READ], [READ], [OUT])
    run.send_back("sponsor", "Make the lip 1 mm deeper.", reopen_needs=True)
    compacting(run, {LAST + 2, LAST + 3, LAST + 4})
    ending = run.drive()
    assert ending.name == run_module.THRASHING
    assert ending.said["before_calls"] == [LAST + 2, LAST + 3, LAST + 4]
    assert ending.said["progress_at"] >= LAST, "counted from the send-back, never before it"


def test_a_send_back_with_progress_at_kept_starts_the_count_too(tmp_path: Path) -> None:
    """A state that kept `progress_at` early in a long history: the send-back moves it."""
    run = approved(tmp_path, "zero")
    run.state.progress_at = 1
    run.save()
    run = loaded(run, [READ], [READ], [OUT])
    assert run.state.progress_at == 1, "kept as it was"
    run.send_back("sponsor", "Make the lip 1 mm deeper.")
    assert run.state.progress_at == LAST
    assert run.drive().name == "blocked"


@KEPT
def test_a_resumed_old_run_goes_on_until_three_new_compactions(
    tmp_path: Path, kept: str
) -> None:
    run = old(tmp_path, OUT)
    predating(run, kept)
    run = loaded(run, [READ], [READ], [READ], [READ], [OUT])
    run.resume(note="Go on.")
    assert run.state.progress_at == LAST
    compacting(run, {LAST + 2, LAST + 3})
    assert run.drive().name == "blocked"
    run = loaded(run, [READ], [READ], [READ], [READ], [OUT])
    run.resume(note="Go on.")
    first = run.session.requests + 2
    compacting(run, {first, first + 1, first + 2})
    ending = run.drive()
    assert ending.name == run_module.THRASHING
    assert ending.said["before_calls"] == [first, first + 1, first + 2]


# 3. A fresh run's rule is unchanged


def test_a_fresh_run_is_ended_after_three_compactions_and_kept_so_on_load(
    tmp_path: Path,
) -> None:
    model = Scripted([READ], [READ], [READ], [READ], [OUT])
    run = Run.start(tmp_path, "r", "A block.", [], model, sleep=lambda _: None)
    (run.work / "references" / "note.txt").write_text("a note\n")
    compacting(run, {2, 3, 4})
    ending = run.drive()
    assert ending.name == run_module.THRASHING
    assert ending.said["before_calls"] == [2, 3, 4] and ending.said["progress_at"] == 1
    again = loaded(run)
    assert again.state.progress_at == 1, "a run that keeps it is read as it kept it"
    assert again.thrash_due() is not None
