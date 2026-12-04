"""A swap of a failing check is asked its reason before anything takes its place is read, a pick's
fix-first that names the change is that reason, and a check read on unchanged files isn't read
again (mqucifer/print-shop#482), across a resume too (mqucifer/print-shop#492). No Docker: a
scripted model drives the made-up bracket's run, and a box answers each bench command and runs
nothing, counting what it was asked.
"""

from __future__ import annotations

import json
import platform
from pathlib import Path
from typing import Any

import pytest

from print_shop.bench import host
from print_shop.rounds import faults, judge, paths
from print_shop.rounds import run as run_module
from print_shop.rounds.box import Ran
from print_shop.rounds.needs import Need
from print_shop.rounds.run import Run
from tests.rounds_fakes import tool
from tests.test_intake import (
    BRACKET,
    BROKEN_DOWN,
    PLAN_ASK,
    SENT,
    again,
    begin,
    covered,
    measured,
    to_the_plan,
    told,
)

OLD = "wall bracket.step --hole-x 10"
#: `holes` moved to another check, as a model might to have it pass.
MOVED = covered(
    holes={"check": measured({"by": "bench", "command": "wall bracket.step --hole-x 12"})}
)


def settled(tmp_path: Path) -> Run:
    """The bracket's needs settled, and its file there for a check to read."""
    run = begin(tmp_path, BRACKET, [BROKEN_DOWN], [tool("needs", needs=covered())])
    run.drive()
    (run.work / "bracket.step").write_text("the bracket")
    return run


def asked(run: Run) -> list[str]:
    """Each bench command the box was asked, without its `--out`."""
    box: Any = run.box
    return [" ".join(args[2:]) for args in box.asked]


def needs_said(run: Run) -> list[dict[str, Any]]:
    return [e for e in told(run) if e["name"] == "needs"]


def test_a_failing_swap_with_no_reason_is_refused_before_the_new_check_is_read(
    tmp_path: Path,
) -> None:
    run = again(settled(tmp_path), [tool("needs", needs=MOVED)], codes=(1,))
    run.resume(reopen_needs=True)
    run.drive()
    (refused,) = needs_said(run)[-1:]
    assert refused["why"] == "swapped_failing"
    assert "`holes`'s check, `wall bracket.step --hole-x 10` (exit 0), fails" in refused["reply"]
    assert (
        "This set changes its check to `wall bracket.step --hole-x 12` (exit 0)\n"
        in (refused["reply"])
    )
    assert "which passes" not in refused["reply"], "the new check wasn't read"
    assert asked(run) == [OLD], "the old check alone is read: nothing of what takes its place"
    assert not run.state.swaps


def test_a_second_needs_on_the_same_files_reads_nothing_again(tmp_path: Path) -> None:
    run = again(
        settled(tmp_path),
        [tool("needs", needs=MOVED)],
        [tool("needs", needs=MOVED)],
        codes=(1,),
    )
    run.resume(reopen_needs=True)
    run.drive()
    first, second = needs_said(run)[-2:]
    assert first["why"] == second["why"] == "swapped_failing"
    assert asked(run) == [OLD], "the second `needs` made no bench call"
    assert "(as read at call" not in first["reply"]
    # The first `needs` is the call before the second, and the model's last call blocks.
    at = run.session.requests - 2
    said = f"(as read at call {at}: nothing it can read has changed since)"
    assert said in second["reply"]


def test_one_changed_file_reads_the_check_again(tmp_path: Path) -> None:
    run = again(
        settled(tmp_path),
        [tool("needs", needs=MOVED)],
        [tool("write", path="make.py", content="print('the bracket, again')\n")],
        [tool("needs", needs=MOVED)],
        codes=(1, 1),
    )
    run.resume(reopen_needs=True)
    run.drive()
    first, second = needs_said(run)[-2:]
    assert first["why"] == second["why"] == "swapped_failing"
    assert asked(run) == [OLD, OLD], "a file changed, so the check was read again"
    assert "(as read at call" not in second["reply"]


def test_a_swap_with_its_reason_reads_neither_check_and_keeps_the_old_reading(
    tmp_path: Path,
) -> None:
    """The old check was read at the refused `needs`: its reading stands beside the reason, and
    the new check is read at `done`, not here (mqucifer/print-shop#494)."""
    run = again(
        settled(tmp_path),
        [tool("needs", needs=MOVED)],
        [tool("needs", needs=MOVED, why_changed={"holes": "The holes moved with the plate."})],
        codes=(1,),
    )
    run.resume(reopen_needs=True)
    run.drive()
    assert [e["outcome"] for e in needs_said(run)[-2:]] == ["failed", "ok"]
    assert asked(run) == [OLD], "the old check from before, and the new one not at all"
    (swap,) = run.state.swaps
    assert swap["reason"] == "The holes moved with the plate." and "fault" not in swap
    assert "nothing it can read has changed since" in swap["old_reading"]
    assert swap["new_reading"] is None and "unread" not in swap
    said = "\n".join(run._swaps_said())
    assert "the model's reason: The holes moved with the plate." in said
    assert "was `wall bracket.step --hole-x 10`, which read: " in said


#: Both bench needs that can change, changed, each with its reason: `holds` asks more of the same
#: command, and `holes` moves to another.
HOLES_MOVED = {"check": measured({"by": "bench", "command": "wall bracket.step --hole-x 12"})}
BOTH = covered(
    holds={
        "check": measured(
            {
                "by": "bench",
                "command": "info bracket.step",
                "number": "volume_mesh_mm3",
                "at_least": 2,
            }
        )
    },
    holes=HOLES_MOVED,
)
REASONS = {
    "holds": "The Sponsor's stand-in asked for a heavier bracket.",
    "holes": "The Sponsor's stand-in moved the holes.",
}


def test_needs_with_every_reason_given_makes_no_bench_call(tmp_path: Path) -> None:
    """On an assembly run a note dropped the whole-assembly `load` needs, each with its reason,
    and `needs` read each old one for up to an hour, only to learn whether to ask for the reason
    it had (mqucifer/print-shop#494)."""
    run = again(settled(tmp_path), [tool("needs", needs=BOTH, why_changed=REASONS)])
    run.resume(reopen_needs=True)
    run.drive()
    (taken,) = needs_said(run)[-1:]
    assert taken["outcome"] == "ok", taken["reply"]
    assert asked(run) == [], "no bench call, for the old checks or the new"
    assert "`holds`, `holes` changed with your reason" in taken["reply"]
    assert "`done` reads the new checks" in taken["reply"]
    swaps = {swap["need"]: swap for swap in run.state.swaps}
    assert sorted(swaps) == ["holds", "holes"]
    for nid, swap in swaps.items():
        assert swap["reason"] == REASONS[nid]
        assert swap["old_reading"] == run_module.NOT_READ and swap["unread"] is True
        assert swap["new_reading"] is None
    rows = run.ledger.rows("SELECT need, old_reading, reason FROM need_swaps WHERE run=?", "r")
    assert {(r["need"], r["old_reading"], r["reason"]) for r in rows} == {
        (nid, "not read: a reason was given", why) for nid, why in REASONS.items()
    }
    # As the next stop shows it, beside both checks.
    said = "\n".join(run._swaps_said())
    assert "was `wall bracket.step --hole-x 10`, not read: a reason was given" in said
    assert "is now `wall bracket.step --hole-x 12`" in said
    assert "the model's reason: The Sponsor's stand-in moved the holes." in said
    assert "the model's reason: The Sponsor's stand-in asked for a heavier bracket." in said


def test_a_need_with_no_reason_is_still_read_and_refused_beside_one_with_its_reason(
    tmp_path: Path,
) -> None:
    """`holes` has its reason and isn't read; `holds` hasn't, so its old check is read, fails,
    and the set is refused before its new check is read (mqucifer/print-shop#483)."""
    thinner = covered(
        holds={"check": measured({"by": "bench", "command": "thin bracket.step --min 1"})},
        holes=HOLES_MOVED,
    )
    run = again(
        settled(tmp_path),
        [tool("needs", needs=thinner, why_changed={"holes": REASONS["holes"]})],
        codes=(1,),
    )
    run.resume(reopen_needs=True)
    run.drive()
    (refused,) = needs_said(run)[-1:]
    assert refused["why"] == "swapped_failing"
    assert "`holds`'s check, `info bracket.step` (" in refused["reply"]
    assert "`holes`'s check" not in refused["reply"]
    assert asked(run) == ["info bracket.step"], "the old check with no reason, and nothing else"
    assert not run.state.swaps


def test_a_reasoned_need_whose_old_check_read_passing_is_no_swap(tmp_path: Path) -> None:
    """A `try` read the old checks on these files, passing: the reason is kept nowhere, as
    nothing that failed was changed."""
    run = again(
        settled(tmp_path),
        [tool("needs", needs=covered(), **{"try": True})],
        [tool("needs", needs=MOVED, why_changed={"holes": REASONS["holes"]})],
    )
    run.resume(reopen_needs=True)
    run.drive()
    tried = len(asked(run))
    assert tried and OLD in asked(run)
    assert needs_said(run)[-1]["outcome"] == "ok"
    assert len(asked(run)) == tried, "`needs` made no bench call"
    assert not run.state.swaps


def picked_with(tmp_path: Path, fix_first: Any) -> Run:
    """The bracket at its plan, picked by a stand-in with this fix-first, and its file there."""
    run = to_the_plan(tmp_path, [PLAN_ASK], SENT)
    assert run.drive().name == "ask"
    found = {"pick": "yes", "reason": "The plan holds.", "by": "stand-in: the operator"}
    (run.folder / "asks" / "1" / "pick.json").write_text(
        json.dumps({**found, "fix_first": fix_first})
    )
    (run.work / "bracket.step").write_text("the bracket")
    return run


#: Each settled need marked against the fix-first that reopened them (mqucifer/print-shop#79).
MARKS = {n["id"]: {"is": "kept", "why": "The fix-first doesn't touch it."} for n in covered()}
MARKS["holes"] = {"is": "changed", "why": "The fix-first is about the holes."}
HOLES_TOO_CLOSE = {
    "fault": "The screw holes sit too close to the plate's edge.",
    "at": "the wall plate",
    "rule": "the need `holes`",
}


def test_a_fix_first_whose_rule_names_the_need_is_its_reason(tmp_path: Path) -> None:
    run = again(
        picked_with(tmp_path, [HOLES_TOO_CLOSE]),
        [tool("needs", needs=MOVED, against_note=MARKS)],
        codes=(1, 0),
    )
    run.resume(reopen_needs=True)
    run.drive()
    (settled_now,) = needs_said(run)[-1:]
    assert settled_now["outcome"] == "ok", settled_now["reply"]
    assert "`holes` (`F1.1`) changed as the pick's fix-first names" in settled_now["reply"]
    assert asked(run) == [], "a fix-first is its reason, so neither check is read"
    (swap,) = run.state.swaps
    assert swap["fault"] == "F1.1" and swap["by"] == "stand-in: the operator"
    assert swap["old_reading"] == run_module.NOT_READ
    assert swap["reason"] == (
        "the fix-first at ask 1, by stand-in: the operator: `F1.1`, at the wall plate: The screw "
        "holes sit too close to the plate's edge. Rule: the need `holes`"
    )
    row = run.ledger.rows("SELECT reason FROM need_swaps WHERE run=?", "r")[0]
    assert row["reason"] == swap["reason"], "recorded as the fix-first's"
    said = "\n".join(run._swaps_said())
    assert "was `wall bracket.step --hole-x 10`, not read: a reason was given" in said
    assert "is now `wall bracket.step --hole-x 12`" in said
    assert "the reason, from the fix-first at ask 1, by stand-in: the operator" in said


def test_a_fix_first_naming_the_new_checks_file_is_its_reason(tmp_path: Path) -> None:
    moved = covered(
        holes={
            "check": measured({"by": "bench", "command": "wall plates/bracket.step --hole-x 10"})
        }
    )
    words = {"fault": "Each need on plates/bracket.step.", "at": "the whole part", "rule": "R2"}
    run = again(
        picked_with(tmp_path, [words]),
        [tool("needs", needs=moved, against_note=MARKS)],
        codes=(1, 0),
    )
    (run.work / "plates").mkdir()
    (run.work / "plates" / "bracket.step").write_text("the bracket, moved")
    run.resume(reopen_needs=True)
    run.drive()
    assert needs_said(run)[-1]["outcome"] == "ok"
    (swap,) = run.state.swaps
    assert swap["fault"] == "F1.1"


def test_a_fix_first_that_names_neither_is_no_reason(tmp_path: Path) -> None:
    other = {"fault": "The arm reads thin.", "at": "the arm", "rule": "the need `arm`"}
    run = again(
        picked_with(tmp_path, [other]), [tool("needs", needs=MOVED, against_note=MARKS)], codes=(1,)
    )
    run.resume(reopen_needs=True)
    run.drive()
    assert needs_said(run)[-1]["why"] == "swapped_failing"
    assert asked(run) == [OLD], "refused before the new check was read"


def test_a_name_is_named_only_as_a_whole_word() -> None:
    assert faults.names("the need `holes`", "holes")
    assert faults.names("Each need on assembly.json.", "assembly.json")
    assert faults.names("Each need on assembly.json.", "parts/assembly.json"), "by its name"
    assert not faults.names("the need `holes-x`", "holes")
    assert not faults.names("on old-assembly.json", "assembly.json")
    assert not faults.names("on assembly.jsonl", "assembly.json")
    assert not faults.names("anything", "")


class Placed:
    """A box that counts its bench calls, placing each as `placed_by` says, and stopping each
    past its time limit while `stop` is set."""

    def __init__(self) -> None:
        self.asked: list[list[str]] = []
        self.placed_by = ""
        self.stop = False

    def placing(self, argv: list[str], where: Path) -> list[str]:
        return [*argv, "--placed", self.placed_by] if self.placed_by else argv

    def bench(self, args: list[str], where: Path | None = None, timeout: int | None = None) -> Ran:
        self.asked.append(args)
        return Ran(1, "verdict: FAIL: too close\n", 0.1, timed_out=self.stop)


def test_a_reading_is_reused_only_for_the_same_command_as_placed_on_the_same_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    built = {"image": "sha256:one", "code": "abc123"}
    monkeypatch.setattr(host, "image_id", lambda image=host.IMAGE: built["image"])
    monkeypatch.setattr(host, "code_version", lambda: built["code"])
    (tmp_path / "bracket.step").write_text("the bracket")
    need = Need("holes", "x", "derived", "bench", command=OLD)
    box: Any = Placed()
    last: dict[tuple[str, ...], judge.Answer] = {}

    def read(call: int) -> str:
        again = judge.Again(last, paths.folder_hash(tmp_path), call)
        return judge.read_need(box, need, tmp_path, tmp_path.parent / "kept", again).why

    assert "as read at" not in read(1)
    assert read(2).endswith("(as read at call 1: nothing it can read has changed since)")
    assert len(box.asked) == 1
    box.placed_by = "assembly.json"
    assert "as read at" not in read(3), "placed otherwise, it's another command"
    (tmp_path / "bracket.step").write_text("the bracket, thicker")
    assert "as read at" not in read(4), "a file changed"
    assert len(box.asked) == 3
    assert "as read at call 4" in read(5)
    built["image"] = "sha256:two"
    assert "as read at" not in read(6), "the image was built again"
    built["code"] = "def456"
    assert "as read at" not in read(7), "the bench code changed"
    assert "as read at call 7" in read(8)
    assert len(box.asked) == 5
    box.stop = True
    (tmp_path / "bracket.step").write_text("the bracket, again")
    read(9)
    read(10)
    assert len(box.asked) == 7, "an answer stopped past its time limit isn't kept"


@pytest.fixture
def built(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """A bench image known by its id, and bench code at a commit with nothing changed: what an
    answer needs to hold past its process (mqucifer/print-shop#492)."""
    found = {"image": "sha256:one", "code": "abc123"}
    monkeypatch.setattr(host, "image_id", lambda image=host.IMAGE: found["image"])
    monkeypatch.setattr(host, "code_version", lambda: found["code"])
    return found


def refused_again(run: Run, **codes: Any) -> Run:
    """The same moved set, refused again in a resumed process of the run."""
    resumed = again(run, [tool("needs", needs=MOVED)], **codes)
    resumed.resume(reopen_needs=True)
    resumed.drive()
    assert needs_said(resumed)[-1]["why"] == "swapped_failing"
    return resumed


def test_a_resumed_runs_needs_reads_no_check_read_before_the_resume(
    tmp_path: Path, built: dict[str, str]
) -> None:
    first = refused_again(settled(tmp_path), codes=(1,))
    assert asked(first) == [OLD]
    # The refused `needs`, and the model's last call blocks.
    at = first.session.requests - 1
    said = f"(as read at call {at}, before the resume: nothing it can read has changed since)"
    second = refused_again(first)
    assert asked(second) == [], "read before the resume, on the same files and code"
    assert said in needs_said(second)[-1]["reply"]
    third = refused_again(second)
    assert asked(third) == [], "and again after another resume"
    assert said in needs_said(third)[-1]["reply"]


@pytest.mark.parametrize("change", ["file", "image", "code"])
def test_a_check_read_before_the_resume_is_read_again_on_any_change(
    tmp_path: Path, built: dict[str, str], change: str
) -> None:
    first = refused_again(settled(tmp_path), codes=(1,))
    assert asked(first) == [OLD]
    if change == "file":
        (first.work / "bracket.step").write_text("the bracket, thicker")
    else:
        built[change] += "-rebuilt" if change == "image" else "0"
    second = refused_again(first, codes=(1,))
    assert asked(second) == [OLD]
    assert "before the resume" not in needs_said(second)[-1]["reply"]


def test_only_an_answer_that_holds_past_its_process_is_kept_in_the_runs_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, built: dict[str, str]
) -> None:
    """Another machine reads it again; so does a changed checkout, whose `+changes` says nothing
    of what changed, though it's reused within its process; and an answer stopped past its time
    limit is kept nowhere."""
    work = tmp_path / "work"
    work.mkdir()
    (work / "bracket.step").write_text("the bracket")
    kept = tmp_path / judge.ANSWERS
    need = Need("holes", "x", "derived", "bench", command=OLD)
    box: Any = Placed()

    def read(call: int, last: dict[tuple[str, ...], judge.Answer]) -> str:
        again = judge.Again(last, paths.folder_hash(work), call, kept)
        return judge.read_need(box, need, work, tmp_path / "readings", again).why

    assert judge.answers_kept(kept) == {}, "a new run has none"
    read(1, {})
    assert "(as read at call 1, before the resume: " in read(2, judge.answers_kept(kept))
    assert len(box.asked) == 1
    monkeypatch.setattr(platform, "node", lambda: "another machine")
    assert "as read at" not in read(3, judge.answers_kept(kept)), "read from another machine"
    assert len(box.asked) == 2
    built["code"] = "abc123+changes"
    last = judge.answers_kept(kept)
    read(4, last)
    assert "(as read at call 4: " in read(5, last), "within its process, as before"
    assert "as read at" not in read(6, judge.answers_kept(kept)), "not past it"
    assert len(box.asked) == 4
    built["code"] = "abc124"
    box.stop = True
    read(7, {})
    assert "as read at" not in read(8, judge.answers_kept(kept)), "a stopped answer isn't kept"
    assert len(box.asked) == 6
    kept.write_text("{not json")
    assert judge.answers_kept(kept) == {}, "an unreadable file is read again, not refused"


@pytest.mark.parametrize(
    "held",
    [
        "5",
        "[]",
        '"answers"',
        '{"answers": 5}',
        '{"answers": "abc"}',
        '{"answers": {"key": []}}',
        '{"answers": [5, "x", [], {"key": 5}, {"key": ["a"]}]}',
        '{"answers": [{"key": ["i", "sha256:one", "abc123", "m", "wall"], "files": "f",'
        ' "at_call": "not a call", "code": 1, "output": ""}]}',
    ],
)
def test_answers_of_any_other_shape_are_none_and_the_run_still_resumes(
    tmp_path: Path, built: dict[str, str], held: str
) -> None:
    run = settled(tmp_path)
    (run.folder / judge.ANSWERS).write_text(held)
    assert judge.answers_kept(run.folder / judge.ANSWERS) == {}
    resumed = refused_again(run, codes=(1,))
    assert asked(resumed) == [OLD], "read again"


def test_a_fix_first_naming_a_file_both_checks_read_is_no_reason(tmp_path: Path) -> None:
    """A file both checks read isn't the change: "fix the holes on `bracket.step`" is no reason to
    move the check on it."""
    words = {"fault": "The holes on bracket.step sit too close.", "at": "the plate", "rule": "R2"}
    run = again(
        picked_with(tmp_path, [words]),
        [tool("needs", needs=MOVED, against_note=MARKS)],
        codes=(1,),
    )
    run.resume(reopen_needs=True)
    run.drive()
    assert needs_said(run)[-1]["why"] == "swapped_failing"
    assert asked(run) == [OLD]


def test_a_file_both_checks_read_is_the_same_file_however_its_spelt(tmp_path: Path) -> None:
    """Thickening `bracket.step` is no reason to move its check to `./bracket.step`. Spelt
    `/work/...` or through `..`, the harness reads no file at all, so that check fails too."""
    for spelt in ("./bracket.step", "/work/bracket.step", "parts/../bracket.step"):
        check = Need("h", "x", "derived", "bench", command=f"wall {spelt} --hole-x 12")
        assert run_module._check_files(check) == ["bracket.step"]
    assert run_module._files_said("Thicken `./parts/../bracket.step`.") == {"bracket.step"}
    moved = covered(
        holes={"check": measured({"by": "bench", "command": "wall ./bracket.step --hole-x 12"})}
    )
    words = {"fault": "Thicken bracket.step at its holes.", "at": "the plate", "rule": "R2"}
    run = again(
        picked_with(tmp_path, [words]),
        [tool("needs", needs=moved, against_note=MARKS)],
        codes=(1,),
    )
    run.resume(reopen_needs=True)
    run.drive()
    assert needs_said(run)[-1]["why"] == "swapped_failing"
    assert asked(run) == [OLD]
    assert not run.state.swaps


def test_a_fault_for_another_need_excuses_nothing_here_by_naming_a_file(tmp_path: Path) -> None:
    """Its rule names `arm`: naming the new check's file doesn't make it `holes`' reason."""
    moved = covered(
        holes={
            "check": measured({"by": "bench", "command": "wall plates/bracket.step --hole-x 10"})
        }
    )
    words = {
        "fault": "Read the arm on plates/bracket.step.",
        "at": "the arm",
        "rule": "the need `arm`",
    }
    run = again(
        picked_with(tmp_path, [words]),
        [tool("needs", needs=moved, against_note=MARKS)],
        codes=(1,),
    )
    (run.work / "plates").mkdir()
    (run.work / "plates" / "bracket.step").write_text("the bracket, moved")
    run.resume(reopen_needs=True)
    run.drive()
    assert needs_said(run)[-1]["why"] == "swapped_failing"
    assert asked(run) == [OLD], "refused before the new check was read"
