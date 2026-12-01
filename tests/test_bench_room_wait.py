"""Specification for a read waiting for a host's room: said, and bounded (mqucifer/print-shop#429).

A candidate's cases may be read only on a host that states a load's memory (`Pool.take`'s
`group_stated`, mqucifer/print-shop#425). Where that host's MemFree stays under its floor plus
the job, the read waits: it says so once, with the host, its MemFree, its floor and the job's
memory, and again only on a material change or hourly; past a stated bound it ends as NO ROOM,
said with the figures, and is never read on a host that can't hold it in its place.

The remote is made up: `tests/fake_docker.py` stands in for `docker -H ssh://HOST`, its MemFree
`ROOT/meminfo`. Docker and SSH are never asked, and every part is made up.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

import pytest

from print_shop.bench import pool as pool_mod
from print_shop.bench.budget import Budget, Slots
from print_shop.bench.job import BenchJob, JobResult
from print_shop.bench.pool import ROOM_WAIT, NoRoomInTime, Pool, room_wait
from print_shop.bench.printed import Settings
from print_shop.rounds.ledger import DesignLedger
from print_shop.study import orders
from print_shop.study.candidate import DEFAULTS, Candidate
from print_shop.study.known import MemoryKnown
from print_shop.study.loop import StudyLoop, StudyPart, StudyResult, read_candidate, run
from print_shop.study.reading import BenchLoad
from print_shop.study.strategy import Strategy
from print_shop.study.table import table
from tests.test_bench_offer import _here as offered_here
from tests.test_bench_offer import _remote
from tests.test_bench_remote import (
    _meminfo,
    _these_images,  # noqa: F401 - an autouse fixture, here too
)
from tests.test_settings_study import CASES, part  # noqa: F401 - `part` is a fixture
from tests.test_study_orders import ENV, _furniture_run, _script

#: spark states 8g for a load over its floor of 10g: a read there needs MemFree of 18 GiB.
LOAD_MB = 8 * 1024
#: The bound, in s, as a test runs it: the settings' is hours.
BOUND = 2.0
NEEDS = r"needs MemFree 18\.0 GiB, has 15\.0 \(its floor 10\.0 GiB plus the job's 8\.0\)"


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    """A pool looks again every 0.1 s here, not every 10 s, so a bound of seconds is read."""
    monkeypatch.setattr(pool_mod, "LOOK_AGAIN", 0.1)


def _pool(tmp_path: Path, free_gib: float, bound: float = BOUND,
          here: Callable[[BenchJob], JobResult] | None = None) -> tuple[Pool, Path, list[str]]:
    """Here and spark, spark's MemFree `free_gib`, and each line the pool says of a wait."""
    root = tmp_path / "spark"
    there = _remote(root)
    _meminfo(root, free_gib)
    found = Pool(Slots(Budget(8 * 1024, 4)), [there], here_runner=here or _never,
                 room_wait=bound)
    said: list[str] = []
    found.on_said = lambda line: said.append(line) if line else None
    return found, root, said


def _never(job: BenchJob) -> JobResult:
    raise AssertionError("a read projected past its own memory is never read here")


def _take(found: Pool, group: str = "c1",
          kind: str = "load standing") -> AbstractContextManager[tuple[int, ...]]:
    return found.take(LOAD_MB, 2, kind=kind, group=group, group_mb=LOAD_MB, stated=True,
                      group_stated=True)


def _waits(said: list[str]) -> list[str]:
    return [line for line in said if " waits for room on " in line]


def _later(seconds: float, act: Callable[[], object]) -> threading.Timer:
    timer = threading.Timer(seconds, act)
    timer.start()
    return timer


# --------------------------------------------------------------------------
# Said
# --------------------------------------------------------------------------


def test_a_wait_for_a_hosts_room_is_said_once_with_its_figures(tmp_path: Path) -> None:
    """MemFree jitters under a GiB as it waits: one line, the host, its MemFree as read, the
    floor and the job's memory, and when it will end."""
    found, root, said = _pool(tmp_path, 15.0)
    _later(0.5, lambda: _meminfo(root, 15.4))
    with pytest.raises(NoRoomInTime), _take(found):
        pass
    waits = _waits(said)
    assert len(waits) == 1, said
    assert re.fullmatch(rf"c1's `load standing` waits for room on spark: it {NEEDS}\. It's read "
                        r"there once there's room, or ends as NO ROOM at \d\d:\d\d UTC",
                        waits[0]), waits[0]


def test_a_wait_is_said_again_on_a_material_change(tmp_path: Path) -> None:
    found, root, said = _pool(tmp_path, 15.0)
    _later(0.5, lambda: _meminfo(root, 13.0))
    with pytest.raises(NoRoomInTime), _take(found):
        pass
    waits = _waits(said)
    assert len(waits) == 2, said
    assert "has 15.0" in waits[0] and "has 13.0" in waits[1]


def test_a_wait_is_said_again_hourly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Its figures the same throughout: said again each `SAY_AGAIN`, an hour, here 0.6 s."""
    monkeypatch.setattr(pool_mod, "SAY_AGAIN", 0.6)
    found, _, said = _pool(tmp_path, 15.0)
    with pytest.raises(NoRoomInTime), _take(found):
        pass
    waits = _waits(said)
    assert 2 <= len(waits) <= 4, said
    assert len({w.split(". It's")[0] for w in waits}) == 1


def test_the_wait_is_in_the_pools_lines_while_it_lasts_and_gone_after(tmp_path: Path) -> None:
    found, _, _ = _pool(tmp_path, 15.0)
    seen: list[list[str]] = []
    _later(0.5, lambda: seen.append(found.waiting()))
    with pytest.raises(NoRoomInTime), _take(found):
        pass
    assert len(seen) == 1 and len(seen[0]) == 1 and "waits for room on spark" in seen[0][0]
    assert found.waiting() == []


# --------------------------------------------------------------------------
# Bounded
# --------------------------------------------------------------------------


def test_a_read_ends_as_no_room_at_its_bound_said_with_the_figures(tmp_path: Path) -> None:
    found, root, said = _pool(tmp_path, 15.0)
    began = time.monotonic()
    with pytest.raises(NoRoomInTime) as raised, _take(found):
        pass
    took = time.monotonic() - began
    assert BOUND <= took < BOUND + 5
    assert re.fullmatch(rf"c1's `load standing` ended as NO ROOM: it waited 0 min for room on "
                        rf"spark, the only host it may be read on: spark {NEEDS}\. It isn't read "
                        r"on a host that can't hold it", str(raised.value)), str(raised.value)
    assert said[-1] == str(raised.value)
    assert str(raised.value) in found.said(), "the budget line keeps it"
    assert not (root / "running").exists() or not list((root / "running").iterdir())


def test_a_host_that_ended_a_wait_isnt_waited_for_again_until_it_takes_a_job(
    tmp_path: Path,
) -> None:
    """The next case of the candidate, and the next candidate, look once and end at once; once
    its MemFree holds one, it takes it, and is waited for again."""
    found, root, said = _pool(tmp_path, 15.0)
    with pytest.raises(NoRoomInTime), _take(found):
        pass
    began = time.monotonic()
    with pytest.raises(NoRoomInTime, match="as it had none for 0 min already"), \
            _take(found, kind="load lifted"):
        pass
    with pytest.raises(NoRoomInTime), _take(found, group="c2"):
        pass
    assert time.monotonic() - began < BOUND
    _meminfo(root, 30.0)
    with _take(found, group="c3"):
        assert found.where() == "spark"
    _meminfo(root, 15.0)
    began = time.monotonic()
    with pytest.raises(NoRoomInTime), _take(found, group="c4"):
        pass
    assert time.monotonic() - began >= BOUND


def test_each_waiting_read_keeps_its_own_bound_and_its_own_line(tmp_path: Path) -> None:
    """c2 comes to spark 1 s after c1, both refused: c1 ending at its bound doesn't end c2,
    which waits its own whole bound, says its own line, and ends having waited; while both
    wait, each is named, and once c1 ends only c2 is (mqucifer/print-shop#431's review)."""
    found, _, said = _pool(tmp_path, 15.0)
    ended: dict[str, tuple[float, str]] = {}
    lines: list[list[str]] = []

    def wait(group: str) -> None:
        began = time.monotonic()
        try:
            with _take(found, group=group):
                pass
        except NoRoomInTime as exc:
            ended[group] = (time.monotonic() - began, str(exc))

    first = threading.Thread(target=wait, args=("c1",))
    first.start()
    time.sleep(1.0)
    second = threading.Thread(target=wait, args=("c2",))
    second.start()
    _later(0.5, lambda: lines.append(found.waiting()))
    first.join()
    time.sleep(0.3)
    lines.append(found.waiting())
    second.join()
    assert ended["c1"][0] >= BOUND and ended["c2"][0] >= BOUND, ended
    assert "it waited 0 min for room on spark" in ended["c2"][1]
    assert [w.split(" waits")[0] for w in _waits(said)] == ["c1's `load standing`",
                                                           "c2's `load standing`"]
    assert [w.split(" waits")[0] for w in lines[0]] == ["c1's `load standing`",
                                                       "c2's `load standing`"]
    assert [w.split(" waits")[0] for w in lines[1]] == ["c2's `load standing`"]
    assert found.waiting() == []


def test_a_read_is_ended_only_on_its_own_refusal_never_while_another_reserves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """spark ended a wait as NO ROOM; then its MemFree rose to hold one read. c2 reserves there,
    which takes 0.6 s, and holds spark's budget as it does; c3 comes in that gap and finds no
    slot. It isn't ended on spark's old refusal: it waits for c2, and then reads there itself,
    by the MemFree it read (mqucifer/print-shop#431's review)."""
    found, root, said = _pool(tmp_path, 15.0, bound=30.0)
    spark = found.places[1]
    assert spark.remote is not None
    found.room_wait = BOUND
    with pytest.raises(NoRoomInTime), _take(found):
        pass
    found.room_wait = 30.0
    _meminfo(root, 20.0)
    reserve = spark.remote.reserve

    def slowly(memory_mb: int) -> str:
        time.sleep(0.6)
        return reserve(memory_mb)

    monkeypatch.setattr(spark.remote, "reserve", slowly)
    placed: dict[str, str | None] = {}
    reserving, let_go = threading.Event(), threading.Event()

    def read(group: str, hold: bool) -> None:
        try:
            with _take(found, group=group):
                placed[group] = found.where()
                if hold:
                    let_go.wait(timeout=30)
        except NoRoomInTime as exc:
            placed[group] = f"NO ROOM: {exc}"

    c2 = threading.Thread(target=read, args=("c2", True))
    c2.start()
    _later(0.2, reserving.set)
    assert reserving.wait(timeout=30)
    c3 = threading.Thread(target=read, args=("c3", False))
    c3.start()
    _later(1.5, let_go.set)
    c2.join()
    c3.join()
    assert placed == {"c2": "spark", "c3": "spark"}, placed
    assert not any("c3's" in line and "NO ROOM:" in line for line in said), said


def test_a_read_with_no_stated_memory_that_only_a_remote_holds_waits_bounded_too(
    tmp_path: Path,
) -> None:
    """Not only a read projected past its own memory: a candidate whose largest case here's
    budget can't hold may go only to spark, and used to wait for ever where spark's MemFree
    held none. It's said and bounded the same way."""
    root = tmp_path / "spark"
    there = _remote(root)
    _meminfo(root, 15.0)
    found = Pool(Slots(Budget(4 * 1024, 4)), [there], here_runner=_never, room_wait=BOUND)
    said: list[str] = []
    found.on_said = lambda line: said.append(line) if line else None
    with pytest.raises(NoRoomInTime, match=r"spark needs MemFree 16\.0 GiB, has 15\.0"), \
            found.take(6 * 1024, 2, kind="load standing", group="c1", group_mb=6 * 1024):
        pass
    assert len(_waits(said)) == 1


def test_a_memfree_that_rises_in_time_lets_it_run_there(tmp_path: Path) -> None:
    found, root, said = _pool(tmp_path, 15.0, bound=30.0)
    _later(0.6, lambda: _meminfo(root, 20.0))
    with _take(found):
        assert found.where() == "spark"
    assert len(_waits(said)) == 1
    assert said[-1] == "c1's `load standing` waited 0 min for room, and was placed on spark"
    assert found.waiting() == []


def test_a_wait_for_this_processs_own_job_there_is_neither_said_nor_bounded(
    tmp_path: Path,
) -> None:
    """MemFree holds one read of 8g and not two: the second waits for the first, which ends
    past the bound, and then reads there. Room comes as a job of this process ends."""
    found, _, said = _pool(tmp_path, 20.0, bound=0.3)
    holding, let_go = threading.Event(), threading.Event()

    def first() -> None:
        with _take(found, group="c1"):
            holding.set()
            let_go.wait(timeout=30)

    thread = threading.Thread(target=first)
    thread.start()
    assert holding.wait(timeout=30)
    _later(1.0, let_go.set)
    with _take(found, group="c2"):
        assert found.where() == "spark"
    thread.join()
    assert said == []


def test_the_bound_is_a_setting_in_hours() -> None:
    assert room_wait({}) == ROOM_WAIT == 3 * 3600
    assert room_wait({"BENCH_ROOM_WAIT_HOURS": " 1.5 "}) == 5400
    for wrong in ("0", "-1", "three", "inf", "nan"):
        with pytest.raises(ValueError, match="BENCH_ROOM_WAIT_HOURS is"):
            room_wait({"BENCH_ROOM_WAIT_HOURS": wrong})


def test_a_studys_pool_takes_its_bound_from_the_settings(tmp_path: Path) -> None:
    script = _script("settings_study.py")
    env = {"BENCH_HOSTS": "spark", "BENCH_HOST_SPARK_SSH": "spark",
           "BENCH_HOST_SPARK_CORES": "0-3", "BENCH_HOST_SPARK_MEMORY": "15g",
           "BENCH_HOST_SPARK_FLOOR": "10g", "BENCH_ROOM_WAIT_HOURS": "5"}
    fake = _remote(tmp_path / "spark")
    found = script._with_remotes(Slots(Budget(8 * 1024, 4)), env, lambda stated: fake)
    assert isinstance(found, Pool) and found.room_wait == 5 * 3600
    with pytest.raises(ValueError, match="BENCH_ROOM_WAIT_HOURS is"):
        script._with_remotes(Slots(Budget(8 * 1024, 4)), {**env, "BENCH_ROOM_WAIT_HOURS": "0"},
                             lambda stated: fake)


# --------------------------------------------------------------------------
# Through the study
# --------------------------------------------------------------------------


def _study(part: StudyPart, tmp_path: Path, free_gib: float) -> tuple[Pool, list[str]]:  # noqa: F811
    found, _, said = _pool(tmp_path, free_gib)
    part.slots = found
    part.loading = BenchLoad(tmp_path / "assembly.json", "bar", found.run)
    part.workdir = tmp_path / "study"
    part.known = MemoryKnown()
    part.larger = {CASES[1].name: LOAD_MB}
    return found, said


def test_a_candidate_with_no_room_is_not_read_as_no_room_never_in_a_smaller_memory(
    part: StudyPart, tmp_path: Path,  # noqa: F811
) -> None:
    """One case projected past its own memory: the candidate's cases are read on spark alone.
    Its MemFree stays under: each case ends as NO ROOM, and none is read here or in its own
    memory in its place, as a host that's down would be (mqucifer/print-shop#425)."""
    found, said = _study(part, tmp_path, 15.0)
    reading = read_candidate(part, Candidate(DEFAULTS, Settings(), turn=part.turn))
    assert reading.error.startswith("not read: NO ROOM for its ")
    assert "spark needs MemFree 18.0 GiB, has 15.0" in reading.error
    assert not reading.cases
    assert "was read in its own" not in found.said()
    assert len(_waits(said)) == 1


def test_a_study_whose_defaults_found_no_room_says_so_and_reports(
    part: StudyPart, tmp_path: Path,  # noqa: F811
) -> None:
    """Its table from the start, every row reading, then its ending: not read, with the figures."""
    assembly = tmp_path / "assembly.json"
    raw = json.loads(assembly.read_text())
    # Its solid pass, read here, projects its reads as printed past a load's own memory.
    raw["elements"] = 30_000
    assembly.write_text(json.dumps(raw))
    found, _, said = _pool(tmp_path, 15.0, here=offered_here())
    part.slots = found
    part.loading = BenchLoad(assembly, "bar", found.run)
    part.solid = part.loading.solid
    part.workdir = tmp_path / "study"
    part.known = MemoryKnown()
    names = [c.name for c in CASES]
    landed: list[str] = []

    def away(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        raise TimeoutError("the model is out of reach")

    result = run(StudyLoop(strategy=Strategy(), chat=away), part,
                 progress=lambda so_far: landed.append(table(so_far, "bar", names)))
    assert len(_waits(said)) == 1
    first = next(t for t in landed[0].splitlines() if t.startswith(f"| {DEFAULTS} |"))
    assert "| reading |" in first, landed[0]
    assert result.ended.startswith("the profile's own settings weren't read, so nothing was "
                                   "studied: not read: NO ROOM for its ")
    text = table(result, "bar", [c.name for c in CASES])
    assert "ended as NO ROOM" in text and "needs MemFree 18.0 GiB, has 15.0" in text


def test_the_studys_log_studymd_and_waiting_file_say_the_wait(
    part: StudyPart, tmp_path: Path, capsys: pytest.CaptureFixture[str],  # noqa: F811
) -> None:
    """The study's hook (`settings_study._said_waiting`): the line on its output, the worker's
    log; study.md written again with it; and the waiting file `queued` reads, gone as it ends."""
    script = _script("settings_study.py")
    found, root, _ = _pool(tmp_path, 15.0, bound=30.0)
    out = tmp_path / "out"
    out.mkdir()
    latest = [StudyResult("reading", [], [], 0, 0.0, "made-up")]
    lock = threading.Lock()
    files: list[tuple[str, str]] = []

    def hook(line: str) -> None:
        script._said_waiting(line, found, out, latest, lock,
                             lambda r: table(r, "bar", [c.name for c in CASES]))
        if line and " waits for room " in line:
            files.append(((out / orders.WAITING).read_text(), (out / "study.md").read_text()))

    found.on_said = hook
    _later(0.6, lambda: _meminfo(root, 20.0))
    with _take(found):
        pass
    printed = capsys.readouterr().out
    assert printed.count(" waits for room on spark: it needs MemFree 18.0 GiB, has 15.0") == 1
    assert "waited 0 min for room, and was placed on spark" in printed
    assert len(files) == 1
    waiting, study_md = files[0]
    assert waiting.startswith("c1's `load standing` waits for room on spark: it needs MemFree")
    assert f"**Waiting:** {waiting.strip()}." in study_md
    assert not (out / orders.WAITING).exists(), "gone once nothing waits"
    assert "**Waiting:**" not in (out / "study.md").read_text()


# --------------------------------------------------------------------------
# queued
# --------------------------------------------------------------------------


def test_queued_shows_a_waiting_order_as_waiting_with_the_same_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    """The worker keeps a running order's folder as it starts it; while a read of its study
    waits for a host's room, `queued` shows it waiting, with the line the study said."""
    folder, ledger = _furniture_run(tmp_path)
    orders.on_approval(folder, ledger, "on approval by sponsor")
    design = DesignLedger(tmp_path / "ledger.sqlite")
    order = orders.claim(design)
    assert order is not None
    out = tmp_path / "study-out"
    out.mkdir()
    orders.started(design, order, out)
    script = _script("settings_study.py")
    found, _, _ = _pool(tmp_path, 15.0)
    found.on_said = lambda line: script._said_waiting(line, found, out, [], threading.Lock(),
                                                      lambda r: "")
    listed: list[str] = []
    _later(0.5, lambda: listed.append(orders.listing(design)))
    with pytest.raises(NoRoomInTime), _take(found):
        pass
    line = next(t for t in capsys.readouterr().out.splitlines() if " waits for room " in t)
    mine = next(t for t in listed[0].splitlines() if t.startswith(f"order {order.id}: "))
    assert mine.endswith(f", running, waiting, in {out}: {line}"), mine
    mine = next(t for t in orders.listing(design).splitlines()
                if t.startswith(f"order {order.id}: "))
    assert mine.endswith(f", running, in {out}"), "no longer waiting"


def test_the_worker_keeps_a_running_orders_folder_as_it_starts_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    folder, ledger = _furniture_run(tmp_path)
    orders.on_approval(folder, ledger, "on approval by sponsor")
    script = _script("settings_study.py")
    monkeypatch.setattr(script, "load_env", lambda _path=None: dict(ENV))
    design = DesignLedger(tmp_path / "ledger.sqlite")
    seen: list[str] = []

    def study(words: list[str]) -> int:
        out = words[words.index("--out") + 1]
        seen.extend(t for t in orders.listing(design).splitlines() if ", running" in t)
        seen.append(out)
        return 0

    script.work(tmp_path, design, once=True, ledger=tmp_path / "shop.sqlite", run_study=study)
    assert len(seen) == 2 and seen[0].endswith(f", running, in {seen[1]}"), seen
