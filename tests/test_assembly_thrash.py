"""An assembly run's assembly file counts as progress for `thrashing`, every compaction's note
says to keep what's measured in a file, and an assembly run with no needs is told once to set
them (mqucifer/print-shop#444). No Docker and no model: a scripted model drives each run, and a
box runs nothing. The parts and figures are made up.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from print_shop.rounds import assembled, transcript
from print_shop.rounds import run as run_module
from print_shop.rounds.run import Run
from print_shop.rounds.session import Limits
from tests.rounds_fakes import Scripted, tool
from tests.test_assembly_part import ASSEMBLY, BROKEN_DOWN, MEET, _run, replies
from tests.test_drafted_stop import compacting

READ = tool("read", path="table.json")
#: The note's opening of the nudge, at the call it's said.
NUDGE = "calls in, this assembly run has no needs settled"


def placed(at: float) -> str:
    """The assembly with the right block moved to `at` along x: new contents each time."""
    moved = json.loads(json.dumps(ASSEMBLY))
    moved["parts"][1]["at"] = [at, 0, 0]
    return json.dumps(moved)


def writing(content: str, path: str = "table.json") -> dict[str, Any]:
    return tool("write", path=path, content=content)


def limited(run: Run, **limits: Any) -> Run:
    run.limits = run.session.limits = Limits(**limits)
    return run


# 1. The assembly file written with new contents is progress


def test_an_assembly_run_rewriting_its_assembly_between_compactions_goes_on(
    tmp_path: Path,
) -> None:
    run = _run(tmp_path, *[writing(placed(20 + n)) for n in range(6)])
    run._progress_seed()  # the assembly planted after the start, as a run's own start sees it
    compacting(run, {2, 3, 4, 5, 6})
    assert run.drive().name == "blocked"
    assert run.session.compacted_before == [2, 3, 4, 5, 6]
    assert run.state.progress_at == 6
    assert run.state.progress_assemblies == assembled.in_work(run.work)
    assert list(run.state.progress_assemblies) == ["table.json"]


def test_an_assembly_run_that_only_re_reads_is_still_ended_thrashing(tmp_path: Path) -> None:
    run = _run(tmp_path, READ, READ, READ, READ)
    run._progress_seed()
    compacting(run, {2, 3, 4})
    ending = run.drive()
    assert ending.name == run_module.THRASHING
    assert ending.said["before_calls"] == [2, 3, 4] and ending.said["progress_at"] == 1
    assert "no part file or assembly file written" in ending.said["why"]


def test_an_assembly_written_again_the_same_or_a_file_of_readings_isnt_progress(
    tmp_path: Path,
) -> None:
    readings = {"holes": [{"at": [20, 10, 5], "d": 4.4}]}
    run = _run(
        tmp_path,
        writing(json.dumps(ASSEMBLY)),
        writing(json.dumps(readings), "readings.json"),
        writing(json.dumps({**readings, "seat": 4.0}), "readings.json"),
        writing(json.dumps(ASSEMBLY, indent=2)),
    )
    run._progress_seed()
    compacting(run, {2, 3, 4})
    ending = run.drive()
    assert ending.name == run_module.THRASHING
    assert ending.said["before_calls"] == [2, 3, 4] and ending.said["progress_at"] == 1


def test_an_assembly_in_scratch_isnt_progress(tmp_path: Path) -> None:
    run = _run(tmp_path, *[writing(placed(20 + n), "scratch/exploded.json") for n in range(4)])
    run._progress_seed()
    compacting(run, {2, 3, 4})
    assert run.drive().name == run_module.THRASHING


def _nowhere(n: int) -> dict[str, Any]:
    """A note placing a file that isn't there, beside a given one."""
    return {
        "parts": [
            {"name": "x", "file": "nowhere.step", "layers": "z", "at": [n, 0, 0]},
            {"name": "left", "file": "references/left.step", "layers": "z"},
        ]
    }


def _measured(n: int) -> dict[str, Any]:
    """A file of readings keyed by the given files, one figure's last digit changed."""
    return {
        "parts": [
            {"file": "references/left.step", "hole": [20.0, 10.0, 5.0 + n / 100]},
            {"file": "references/right.step", "hole": [0.0, 10.0, 5.0]},
        ]
    }


def _reordered(n: int) -> dict[str, Any]:
    """The assembly with its parts in one order, then the other."""
    parts = ASSEMBLY["parts"]
    return {**ASSEMBLY, "parts": parts if n % 2 else list(reversed(parts))}


@pytest.mark.parametrize(
    ("path", "content"),
    [("notes/x.json", _nowhere), ("measured.json", _measured), ("table.json", _reordered)],
    ids=["placing-a-missing-file", "readings-keyed-by-file", "parts-reordered"],
)
def test_a_json_that_isnt_the_assembly_changing_isnt_progress(
    tmp_path: Path, path: str, content: Any
) -> None:
    run = limited(
        _run(tmp_path, *[writing(json.dumps(content(n)), path) for n in range(6)]),
        thrash_compactions=5,
    )
    run._progress_seed()
    compacting(run, {2, 3, 4, 5, 6})
    ending = run.drive()
    assert ending.name == run_module.THRASHING
    assert ending.said["before_calls"] == [2, 3, 4, 5, 6] and ending.said["progress_at"] == 1


def test_once_done_names_the_assembly_only_it_counts(tmp_path: Path) -> None:
    run = _run(tmp_path, *[writing(placed(20 + n), "other.json") for n in range(4)])
    run.state.assembly = "table.json"
    run._progress_seed()
    assert list(run.state.progress_assemblies or {}) == ["table.json"]
    compacting(run, {2, 3, 4})
    assert run.drive().name == run_module.THRASHING


def test_an_unchanged_file_isnt_read_again(tmp_path: Path, monkeypatch: Any) -> None:
    run = _run(tmp_path)
    read: list[str] = []
    real = assembled._places

    def counting(work: Path, name: str) -> str | None:
        read.append(name)
        return real(work, name)

    monkeypatch.setattr(assembled, "_places", counting)
    table = run.work / "table.json"
    os.utime(table, (1_000_000_000, 1_000_000_000))  # written long before it's read
    seen: assembled.Seen = {}
    first = assembled.in_work(run.work, cache=seen)
    assert assembled.in_work(run.work, cache=seen) == first and list(first) == ["table.json"]
    assert read == ["table.json"], "read once"
    # Written again as long as before, at the same time: changed since its reading, so read.
    table.write_text(placed(21))
    os.utime(table, (1_000_000_000, 1_000_000_000))
    assert assembled.in_work(run.work, cache=seen) == first, "the same time and size: not read"
    # Had it been read just after that time, its reading wouldn't be trusted.
    seen["table.json"] = (*seen["table.json"][:2], 10**18 + 1, seen["table.json"][3])
    assert assembled.in_work(run.work, cache=seen) != first, "read within RACY_NS: read again"
    assert read == ["table.json", "table.json"]
    # Just written, its reading isn't trusted until it's older than RACY_NS.
    table.write_text(placed(22))
    now = assembled.in_work(run.work, cache=seen)
    assert assembled.in_work(run.work, cache=seen) == now
    assert read == ["table.json"] * 4


def test_a_part_runs_json_isnt_progress(tmp_path: Path) -> None:
    run = _run(tmp_path, *[writing(placed(20 + n)) for n in range(4)], assembly_run=False)
    assert run._assembly_run_by() is None
    run._progress_seed()
    compacting(run, {2, 3, 4})
    ending = run.drive()
    assert ending.name == run_module.THRASHING
    assert "no part file written" in ending.said["why"]


def test_a_run_from_before_this_has_its_assemblies_kept_at_its_load(tmp_path: Path) -> None:
    run = _run(tmp_path)
    state = json.loads((run.folder / "state.json").read_text(encoding="utf-8"))
    del state["progress_assemblies"]
    (run.folder / "state.json").write_text(json.dumps(state), encoding="utf-8")
    loaded = Run.load(run.folder, Scripted([tool("blocked", reason="Out.")]))
    assert loaded.state.progress_assemblies == assembled.in_work(run.work)
    assert list(loaded.state.progress_assemblies) == ["table.json"]


# 2. Every compaction's note says to keep what's measured in a file


def test_the_note_after_a_compaction_says_to_keep_measurements_in_a_file(tmp_path: Path) -> None:
    run = _run(tmp_path, READ, READ)
    compacting(run, {2})
    run.drive()
    note = transcript.rebuild(run.session.events, 2)["messages"][-1]
    assert note["role"] == "user"
    assert run_module.KEEP_MEASURED in note["content"]
    assert "in a file in your work folder" in run_module.KEEP_MEASURED
    assert "before measuring anything again" in run_module.KEEP_MEASURED


def test_the_furniture_skill_says_to_keep_measurements_in_a_file() -> None:
    skill = Path(run_module.__file__).parent / "skills" / "designing-furniture" / "SKILL.md"
    text = skill.read_text(encoding="utf-8")
    assert "set the needs first, then measure, and keep what you measure." in text
    assert "into a file in your work folder as you read it" in text


# 3. An assembly run with no needs is told once to set them


def test_an_assembly_run_with_no_needs_is_told_once(tmp_path: Path) -> None:
    run = limited(_run(tmp_path, *[READ] * 6), assembly_needs_by=3)
    assert run.drive().name == "blocked"
    told = [r for r in replies(run) if NUDGE in r["reply"]]
    assert len(told) == 1, "said once"
    assert told[0]["reply"].startswith(f"3 {NUDGE}")
    assert "with `breakdown` and then `needs`" in told[0]["reply"]
    assert told[0]["detail"]["assembly_needs"] == {"at_call": 3, "by": 3}
    assert run.state.needs_nudged == 3
    # Restored from its state, a later process doesn't say it again.
    again = Run.load(run.folder, Scripted([READ], [tool("blocked", reason="Out.")]))
    again.box = again.tools.box = run.box
    again.resume()
    again.drive()
    assert sum(NUDGE in r["reply"] for r in replies(again)) == 1


def test_the_nudge_waits_past_the_next_step_and_names_needs_after_a_breakdown(
    tmp_path: Path,
) -> None:
    run = limited(_run(tmp_path, BROKEN_DOWN, READ, READ), assembly_needs_by=1)
    run.drive()
    told = [r for r in replies(run) if NUDGE in r["reply"]]
    assert [r["name"] for r in told] == ["read"], "not on `breakdown`, the next step"
    assert told[0]["reply"].startswith(f"2 {NUDGE}")
    assert "set them now, with `needs`," in told[0]["reply"]


def test_an_assembly_run_with_its_needs_set_or_a_part_run_isnt_told(tmp_path: Path) -> None:
    (tmp_path / "set").mkdir()
    (tmp_path / "part").mkdir()
    run = limited(
        _run(tmp_path / "set", BROKEN_DOWN, tool("needs", needs=[MEET]), READ, READ),
        assembly_needs_by=1,
    )
    run.drive()
    assert run.state.needs, "settled"
    assert not any(NUDGE in r["reply"] for r in replies(run))
    part = limited(_run(tmp_path / "part", READ, READ, assembly_run=False), assembly_needs_by=1)
    part.drive()
    assert not any(NUDGE in r["reply"] for r in replies(part))
    assert part.state.needs_nudged == 0
