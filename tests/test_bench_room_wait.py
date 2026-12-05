"""Specification for a read waiting for a host's room: said, and bounded (mqucifer/print-shop#429).

A candidate's cases may be read only on a host that states a load's memory (`Pool.take`'s
`group_stated`, mqucifer/print-shop#425). Where that host's MemAvailable stays under its floor
plus the job, the read waits: it says so once, with the host, its MemAvailable, its floor and the
job's memory, and again only on a material change or hourly; past a stated bound it ends as NO ROOM,
said with the figures, and is never read on a host that can't hold it in its place.

The remote is made up: `tests/fake_docker.py` stands in for `docker -H ssh://HOST`, its
`/proc/meminfo` `ROOT/meminfo`. Docker and SSH are never asked, and every part is made up.

A wait's time is the pool's clock, and a test that times one steps that clock itself (`_Stepped`):
each read takes its slot on its own thread, and what the test reads or changes between steps
falls between two of its looks, never in one, however slow the host (mqucifer/print-shop#437).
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
from print_shop.bench.pool import ROOM_WAIT, Clock, NoRoomInTime, Pool, room_wait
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

#: spark states 8g for a load over its floor of 10g: a read there needs MemAvailable of 18 GiB.
LOAD_MB = 8 * 1024
#: The bound, in s, as a test runs it: the settings' is hours.
BOUND = 2.0
#: How often, in s, a waiting read looks again here (`_quick`): the pool's is 10 s.
LOOK_AGAIN = 0.1
NEEDS = r"needs MemAvailable 18\.0 GiB, has 15\.0 \(its floor 10\.0 GiB plus the job's 8\.0\)"


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    """A pool looks again every 0.1 s here, not every 10 s, so a bound of seconds is read."""
    monkeypatch.setattr(pool_mod, "LOOK_AGAIN", LOOK_AGAIN)


def _pool(tmp_path: Path, available_gib: float, bound: float = BOUND,
          here: Callable[[BenchJob], JobResult] | None = None,
          clock: Clock | None = None) -> tuple[Pool, Path, list[str]]:
    """Here and spark, spark's MemAvailable `available_gib`, and each line the pool says of a
    wait. Its clock `clock`, else the host's."""
    root = tmp_path / "spark"
    there = _remote(root)
    _meminfo(root, available_gib)
    found = Pool(Slots(Budget(8 * 1024, 4)), [there], here_runner=here or _never,
                 room_wait=bound, clock=clock)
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


#: How long, in real s, a test waits for a thread it expects at once before it fails: never how a
#: wait is timed, only a test that would otherwise hang.
GIVE_UP = 60.0


class _Read:
    """A read taking its slot on its own thread, as a study's case does: where it was placed, or
    its NO ROOM, and how long it took by the pool's clock. It holds its slot until `hold` is set,
    where one is given, and says it holds one by `holding`."""

    def __init__(self, found: Pool, group: str = "c1", kind: str = "load standing",
                 hold: threading.Event | None = None) -> None:
        self.found, self.group, self.kind, self.hold = found, group, kind, hold
        self.placed: str | None = None
        self.no_room: NoRoomInTime | None = None
        self.raised: BaseException | None = None
        self.took = 0.0
        self.holding = threading.Event()
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self) -> None:
        began = self.found.clock.now()
        try:
            with _take(self.found, self.group, self.kind):
                self.placed = self.found.where()
                self.holding.set()
                if self.hold is not None:
                    self.hold.wait(timeout=GIVE_UP)
        except NoRoomInTime as exc:
            self.no_room = exc
        except BaseException as exc:  # noqa: BLE001 - raised again on the test's own thread
            self.raised = exc
        finally:
            self.took = self.found.clock.now() - began

    def ended(self) -> _Read:
        """It, once its thread ends; anything but NO ROOM it raised, raised here."""
        self.thread.join(timeout=GIVE_UP)
        assert not self.thread.is_alive(), f"{self.group}'s read never ended"
        if self.raised is not None:
            raise self.raised
        return self

    def outcome(self) -> str | None:
        """Where it was placed, once it ends; its NO ROOM raised here."""
        no_room = self.ended().no_room
        if no_room is not None:
            raise no_room
        return self.placed


class _Stepped(Clock):
    """The pool's clock as a test steps it (mqucifer/print-shop#437): its time moves only by
    `step`, never by the host's. A read waiting for a look again waits until its look is due and
    the step gives it its turn, one read at a time in the order they began to wait, each to its
    next wait or its end before the next; or until a job of the pool's ends, as with `Clock`."""

    def __init__(self) -> None:
        self.at = 0.0
        self._cv = threading.Condition()
        #: Each waiting read's thread, with when its next look is due, in the order they waited.
        self._due: dict[int, float] = {}
        #: The turns given, so a read woken by another's turn waits on.
        self._turns = 0
        self._lock: threading.Condition | None = None

    def now(self) -> float:
        return self.at

    def wait(self, lock: threading.Condition, timeout: float) -> None:
        me = threading.get_ident()
        with self._cv:
            self._lock = lock
            self._due[me] = self.at + timeout
            turns = self._turns
            self._cv.notify_all()
        while True:
            lock.wait()
            with self._cv:
                if me not in self._due:
                    return  # its turn: `step` took it off
                if self._turns == turns:
                    del self._due[me]  # no turn given: a job of the pool's ended
                    return
                turns = self._turns

    def settle(self, *reads: _Read) -> None:
        """Until each of `reads` waits for its next look, or has ended."""
        give_up = time.monotonic() + GIVE_UP
        with self._cv:
            while not all(not r.thread.is_alive() or r.thread.ident in self._due for r in reads):
                assert time.monotonic() < give_up, "a read never came to its wait"
                self._cv.wait(timeout=0.01)

    def step(self, seconds: float, *reads: _Read) -> None:
        """The clock moved on `seconds`: each look due in that time given its turn, by when it's
        due. `reads` are every read that may wait meanwhile."""
        end = self.at + seconds
        while True:
            self.settle(*reads)
            with self._cv:
                due = min(self._due.values(), default=end + 1)
                if due > end:
                    self.at = end
                    return
                self.at = due
                given = [ident for ident, at in self._due.items() if at <= due]
            for ident in given:
                with self._cv:
                    del self._due[ident]
                    self._turns += 1
                assert self._lock is not None
                with self._lock:
                    self._lock.notify_all()
                self.settle(*reads)

    def until_ended(self, read: _Read, *reads: _Read) -> None:
        """Stepped a look at a time until `read` ends; `reads` the others that may wait."""
        while True:
            self.settle(read, *reads)
            if not read.thread.is_alive():
                return
            assert self.at < 1000 * BOUND, f"{read.group}'s read never ended"
            self.step(LOOK_AGAIN, read, *reads)


# --------------------------------------------------------------------------
# Said
# --------------------------------------------------------------------------


def test_a_wait_for_a_hosts_room_is_said_once_with_its_figures(tmp_path: Path) -> None:
    """MemAvailable jitters under a GiB as it waits: one line, the host, its MemAvailable as
    read, the floor and the job's memory, and when it will end."""
    clock = _Stepped()
    found, root, said = _pool(tmp_path, 15.0, clock=clock)
    read = _Read(found)
    clock.step(0.5, read)
    _meminfo(root, 15.4)
    clock.until_ended(read)
    with pytest.raises(NoRoomInTime):
        read.outcome()
    waits = _waits(said)
    assert len(waits) == 1, said
    assert re.fullmatch(rf"c1's `load standing` waits for room on spark: it {NEEDS}\. It's read "
                        r"there once there's room, or ends as NO ROOM at \d\d:\d\d UTC",
                        waits[0]), waits[0]


def test_a_wait_is_said_again_on_a_material_change(tmp_path: Path) -> None:
    clock = _Stepped()
    found, root, said = _pool(tmp_path, 15.0, clock=clock)
    read = _Read(found)
    clock.step(0.5, read)
    _meminfo(root, 13.0)
    clock.until_ended(read)
    with pytest.raises(NoRoomInTime):
        read.outcome()
    waits = _waits(said)
    assert len(waits) == 2, said
    assert "has 15.0" in waits[0] and "has 13.0" in waits[1]


def test_a_wait_is_said_again_hourly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Its figures the same throughout: said again each `SAY_AGAIN`, an hour, here 0.6 s."""
    monkeypatch.setattr(pool_mod, "SAY_AGAIN", 0.6)
    clock = _Stepped()
    found, _, said = _pool(tmp_path, 15.0, clock=clock)
    read = _Read(found)
    clock.until_ended(read)
    with pytest.raises(NoRoomInTime):
        read.outcome()
    waits = _waits(said)
    assert 2 <= len(waits) <= 4, said
    assert len({w.split(". It's")[0] for w in waits}) == 1


def test_the_wait_is_in_the_pools_lines_while_it_lasts_and_gone_after(tmp_path: Path) -> None:
    clock = _Stepped()
    found, _, _ = _pool(tmp_path, 15.0, clock=clock)
    seen: list[list[str]] = []
    read = _Read(found)
    clock.step(0.5, read)
    seen.append(found.waiting())
    clock.until_ended(read)
    with pytest.raises(NoRoomInTime):
        read.outcome()
    assert len(seen) == 1 and len(seen[0]) == 1 and "waits for room on spark" in seen[0][0]
    assert found.waiting() == []


# --------------------------------------------------------------------------
# Bounded
# --------------------------------------------------------------------------


def test_a_read_ends_as_no_room_at_its_bound_said_with_the_figures(tmp_path: Path) -> None:
    clock = _Stepped()
    found, root, said = _pool(tmp_path, 15.0, clock=clock)
    read = _Read(found)
    clock.until_ended(read)
    with pytest.raises(NoRoomInTime) as raised:
        read.outcome()
    took = read.took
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
    its MemAvailable holds one, it takes it, and is waited for again."""
    clock = _Stepped()
    found, root, said = _pool(tmp_path, 15.0, clock=clock)
    first = _Read(found)
    clock.until_ended(first)
    with pytest.raises(NoRoomInTime):
        first.outcome()
    began = clock.now()
    lifted = _Read(found, kind="load lifted")
    clock.until_ended(lifted)
    with pytest.raises(NoRoomInTime, match="as it had none for 0 min already"):
        lifted.outcome()
    c2 = _Read(found, group="c2")
    clock.until_ended(c2)
    with pytest.raises(NoRoomInTime):
        c2.outcome()
    assert clock.now() - began < BOUND
    _meminfo(root, 30.0)
    c3 = _Read(found, group="c3")
    clock.until_ended(c3)
    assert c3.outcome() == "spark"
    _meminfo(root, 15.0)
    began = clock.now()
    c4 = _Read(found, group="c4")
    clock.until_ended(c4)
    with pytest.raises(NoRoomInTime):
        c4.outcome()
    assert clock.now() - began >= BOUND


def test_each_waiting_read_keeps_its_own_bound_and_its_own_line(tmp_path: Path) -> None:
    """c2 comes to spark 1 s after c1, both refused: c1 ending at its bound doesn't end c2,
    which waits its own whole bound, says its own line, and ends having waited; while both
    wait, each is named, and once c1 ends only c2 is (mqucifer/print-shop#431's review)."""
    clock = _Stepped()
    found, _, said = _pool(tmp_path, 15.0, clock=clock)
    ended: dict[str, tuple[float, str]] = {}
    lines: list[list[str]] = []
    first = _Read(found, group="c1")
    clock.step(1.0, first)
    second = _Read(found, group="c2")
    clock.step(0.5, first, second)
    lines.append(found.waiting())
    clock.until_ended(first, second)
    clock.step(0.3, second)
    lines.append(found.waiting())
    clock.until_ended(second)
    for read in (first, second):
        if (no_room := read.ended().no_room) is not None:
            ended[read.group] = (read.took, str(no_room))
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
    """spark ended a wait as NO ROOM; then its MemAvailable rose to hold one read. c2 reserves
    there, which takes until the test lets it go on, and holds spark's budget as it does; c3
    comes in that gap and finds no slot. It isn't ended on spark's old refusal: it waits for c2,
    and then reads there itself, by the MemAvailable it read (mqucifer/print-shop#431's review)."""
    clock = _Stepped()
    found, root, said = _pool(tmp_path, 15.0, bound=30.0, clock=clock)
    spark = found.places[1]
    assert spark.remote is not None
    found.room_wait = BOUND
    first = _Read(found)
    clock.until_ended(first)
    with pytest.raises(NoRoomInTime):
        first.outcome()
    found.room_wait = 30.0
    _meminfo(root, 20.0)
    reserve = spark.remote.reserve
    reserving, go_on, let_go = threading.Event(), threading.Event(), threading.Event()

    def slowly(memory_mb: int) -> str:
        reserving.set()
        assert go_on.wait(timeout=GIVE_UP)
        return reserve(memory_mb)

    monkeypatch.setattr(spark.remote, "reserve", slowly)
    # Past the look its last refusal set: spark is asked again.
    clock.step(LOOK_AGAIN)
    c2 = _Read(found, group="c2", hold=let_go)
    assert reserving.wait(timeout=GIVE_UP)
    c3 = _Read(found, group="c3")
    # c3's looks while c2 reserves, then while c2 holds spark: each finds no slot.
    clock.step(1.0, c3)
    go_on.set()
    assert c2.holding.wait(timeout=GIVE_UP)
    clock.step(1.0, c3)
    let_go.set()
    placed: dict[str, str | None] = {}
    for read in (c2, c3):
        no_room = read.ended().no_room
        placed[read.group] = read.placed if no_room is None else f"NO ROOM: {no_room}"
    assert placed == {"c2": "spark", "c3": "spark"}, placed
    assert not any("c3's" in line and "NO ROOM:" in line for line in said), said


def test_a_read_with_no_stated_memory_that_only_a_remote_holds_waits_bounded_too(
    tmp_path: Path,
) -> None:
    """Not only a read projected past its own memory: a candidate whose largest case here's
    budget can't hold may go only to spark, and used to wait for ever where spark's MemAvailable
    held none. It's said and bounded the same way."""
    root = tmp_path / "spark"
    there = _remote(root)
    _meminfo(root, 15.0)
    found = Pool(Slots(Budget(4 * 1024, 4)), [there], here_runner=_never, room_wait=BOUND)
    said: list[str] = []
    found.on_said = lambda line: said.append(line) if line else None
    with pytest.raises(NoRoomInTime, match=r"spark needs MemAvailable 16\.0 GiB, has 15\.0"), \
            found.take(6 * 1024, 2, kind="load standing", group="c1", group_mb=6 * 1024):
        pass
    assert len(_waits(said)) == 1


def test_a_memavailable_that_rises_in_time_lets_it_run_there(tmp_path: Path) -> None:
    clock = _Stepped()
    found, root, said = _pool(tmp_path, 15.0, bound=30.0, clock=clock)
    read = _Read(found)
    clock.step(0.6, read)
    _meminfo(root, 20.0)
    clock.until_ended(read)
    assert read.outcome() == "spark"
    assert len(_waits(said)) == 1
    assert said[-1] == "c1's `load standing` waited 0 min for room, and was placed on spark"
    assert found.waiting() == []


def test_a_wait_for_this_processs_own_job_there_is_neither_said_nor_bounded(
    tmp_path: Path,
) -> None:
    """MemAvailable holds one read of 8g and not two: the second waits for the first, which ends
    past the bound, and then reads there. Room comes as a job of this process ends."""
    clock = _Stepped()
    found, _, said = _pool(tmp_path, 20.0, bound=0.3, clock=clock)
    let_go = threading.Event()
    first = _Read(found, group="c1", hold=let_go)
    assert first.holding.wait(timeout=GIVE_UP)
    second = _Read(found, group="c2")
    # Its looks past its bound, each finding spark's budget held by c1; then c1 ends.
    clock.step(1.0, second)
    let_go.set()
    assert second.outcome() == "spark"
    first.ended()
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


def _study(
    part: StudyPart, tmp_path: Path, available_gib: float,  # noqa: F811
) -> tuple[Pool, list[str]]:
    found, _, said = _pool(tmp_path, available_gib)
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
    Its MemAvailable stays under: each case ends as NO ROOM, and none is read here or in its own
    memory in its place, as a host that's down would be (mqucifer/print-shop#425)."""
    found, said = _study(part, tmp_path, 15.0)
    reading = read_candidate(part, Candidate(DEFAULTS, Settings(), turn=part.turn))
    assert reading.error.startswith("not read: NO ROOM for its ")
    assert "spark needs MemAvailable 18.0 GiB, has 15.0" in reading.error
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
    assert "ended as NO ROOM" in text and "needs MemAvailable 18.0 GiB, has 15.0" in text


def test_the_studys_log_studymd_and_waiting_file_say_the_wait(
    part: StudyPart, tmp_path: Path, capsys: pytest.CaptureFixture[str],  # noqa: F811
) -> None:
    """The study's hook (`settings_study._said_waiting`): the line on its output, the worker's
    log; study.md written again with it; and the waiting file `queued` reads, gone as it ends."""
    script = _script("settings_study.py")
    clock = _Stepped()
    found, root, _ = _pool(tmp_path, 15.0, bound=30.0, clock=clock)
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
    read = _Read(found)
    clock.step(0.6, read)
    _meminfo(root, 20.0)
    clock.until_ended(read)
    read.outcome()
    printed = capsys.readouterr().out
    assert printed.count(" waits for room on spark: it needs MemAvailable 18.0 GiB, has 15.0") == 1
    assert "waited 0 min for room, and was placed on spark" in printed
    assert len(files) == 1
    waiting, study_md = files[0]
    assert waiting.startswith("c1's `load standing` waits for room on spark: it needs MemAvailable")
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
    clock = _Stepped()
    found, _, _ = _pool(tmp_path, 15.0, clock=clock)
    found.on_said = lambda line: script._said_waiting(line, found, out, [], threading.Lock(),
                                                      lambda r: "")
    listed: list[str] = []
    read = _Read(found)
    clock.step(0.5, read)
    listed.append(orders.listing(design))
    clock.until_ended(read)
    with pytest.raises(NoRoomInTime):
        read.outcome()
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
