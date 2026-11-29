"""The queue's own log, and a crash written down where a person can find it
(mqucifer/print-shop#386).

`print_job.py --queue` runs on the made-up shop of `tests/test_queue.py`: its jobs folder, ledger
and settings are this test's, and its main loop (`serve`) is a stand-in that does what a test
needs, then quits or raises.
"""

from __future__ import annotations

import builtins
import faulthandler
import logging
import platform
import subprocess
import sys
import threading
import uuid
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from print_shop.joblog import LOG_NAME, REDACTED, JobLog
from print_shop.ledger import Ledger
from print_shop.orchestrator.print_queue import PrintQueue
from print_shop.phone.server import PageServer, handler_for
from print_shop.runlog import LOGS, UNKNOWN, commit, crashes_kept, ended, queue_log, written_down
from tests.test_queue import Shop
from tests.test_waits_for_you import _script

#: A made-up secret, named as a key is: the logs never hold it.
SECRET = "made-up-token-" + "7f3a9c"

#: The stand-in for one of the queue's own threads, as `queue-offer` is.
STANDIN = "offer-standin"


@pytest.fixture
def shop(tmp_path: Path) -> Iterator[Shop]:
    found = Shop(tmp_path)
    yield found
    found.ledger.close()


@pytest.fixture
def screen(capsys: pytest.CaptureFixture[str]) -> Iterator[None]:
    """The terminal's own handler, as `logging.basicConfig` makes it outside pytest: it writes to
    stderr as it is now, before any log captures it."""
    root = logging.getLogger()
    handler = logging.StreamHandler(sys.stderr)
    level = root.level
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    try:
        yield
    finally:
        root.removeHandler(handler)
        root.setLevel(level)


def queue_run(shop: Shop, monkeypatch: pytest.MonkeyPatch,
              capsys: pytest.CaptureFixture[str],
              loop: Callable[..., int]) -> SimpleNamespace:
    """`print_job.py --queue` on fakes, its main loop `loop`, run as its `__main__` runs it
    (`ended`): its exit code, or what it raised, what the terminal said, and its log."""
    script = _script()
    made_up = shop.tmp / "made-up.env"
    made_up.write_text(f"PRINT_SHOP_LEDGER={shop.ledger_path}\nPRINT_SHOP_API_TOKEN={SECRET}\n")
    monkeypatch.delenv("PRINT_AGENT_ALLOW_HARDWARE", raising=False)
    monkeypatch.setattr(script, "WORK_DIR", shop.work)

    def build_run(**kwargs: Any) -> SimpleNamespace:
        return SimpleNamespace(daemon=shop.daemon(), ledger=Ledger(shop.ledger_path))

    def build_queue(run: Any, **kwargs: Any) -> PrintQueue:
        return shop.queue(run.daemon)

    monkeypatch.setattr(script, "build_run", build_run)
    monkeypatch.setattr(script, "build_queue", build_queue)
    monkeypatch.setattr(script, "serve", loop)
    monkeypatch.setattr(builtins, "input", lambda prompt="": "quit")
    raised: Exception | None = None
    try:
        code = ended(lambda: script.main(["--queue", "--settings", str(made_up)]))
    except Exception as exc:  # noqa: BLE001 - the test says which it wants
        code, raised = None, exc
    said = capsys.readouterr()
    logs = sorted((shop.work / LOGS).glob("queue-*.log"))
    assert len(logs) == 1, "one log for the run"
    return SimpleNamespace(code=code, raised=raised, out=said.out, err=said.err, path=logs[0],
                           log=logs[0].read_text(encoding="utf-8"), script=script)


def in_thread(name: str, do: Callable[[], None]) -> None:
    thread = threading.Thread(target=do, name=name)
    thread.start()
    thread.join(timeout=10)
    assert not thread.is_alive()


def test_a_queue_whose_main_loop_raises_leaves_its_traceback_and_the_terminal_names_it(
    shop: Shop, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
    screen: None,
) -> None:
    def loop(queue: PrintQueue, daemon: Any, **kwargs: Any) -> int:
        raise RuntimeError("the main loop broke")

    run = queue_run(shop, monkeypatch, capsys, loop)
    assert run.raised is None and run.code == 1, "the queue ends, once it's written down"
    assert "Traceback (most recent call last)" in run.log
    assert "RuntimeError: the main loop broke" in run.log
    assert "in loop" in run.log, "the whole traceback, to the frame that raised"
    assert run.err.strip() == (f"The queue stopped on an error: its traceback is in {run.path}."), \
        "one line at the terminal, naming the log"
    assert f"The queue stopped on an error: its traceback is in {run.path}." in run.log
    assert run.out.count("The queue's log:") == 1
    assert f"The queue's log: {run.path}" in run.out
    assert sys.excepthook is sys.__excepthook__, "put back once the queue has ended"


def test_a_thread_of_the_queues_that_raises_is_in_its_log_with_its_name_and_the_queue_goes_on(
    shop: Shop, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
    screen: None,
) -> None:
    def broken() -> None:
        raise ValueError("the offer loop broke")

    def loop(queue: PrintQueue, daemon: Any, **kwargs: Any) -> int:
        in_thread(STANDIN, broken)
        return 0

    run = queue_run(shop, monkeypatch, capsys, loop)
    assert run.code == 0, "a thread that dies takes only itself"
    assert f"the thread {STANDIN} stopped on an error" in run.log
    assert "ValueError: the offer loop broke" in run.log
    assert "in broken" in run.log
    assert "Traceback" not in run.err
    assert (f"The queue's thread {STANDIN} stopped on an error: its traceback is in "
            f"{run.path}.") in run.err


def test_a_job_threads_crash_is_in_its_own_log_too(
    shop: Shop, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
    screen: None,
) -> None:
    job_id = str(uuid.uuid4())
    (shop.work / job_id).mkdir()

    def broken() -> None:
        raise ValueError("preparing broke")

    def loop(queue: PrintQueue, daemon: Any, **kwargs: Any) -> int:
        in_thread(f"prepare-{job_id}", broken)
        return 0

    run = queue_run(shop, monkeypatch, capsys, loop)
    job_log = (shop.work / job_id / LOG_NAME).read_text(encoding="utf-8")
    for text in (run.log, job_log):
        assert f"the thread prepare-{job_id} stopped on an error" in text
        assert "ValueError: preparing broke" in text
    assert f"{run.path} and {shop.work / job_id / LOG_NAME}" in run.err


def test_info_from_any_thread_is_in_the_queues_log_with_its_name_and_not_on_the_terminal(
    shop: Shop, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
    screen: None,
) -> None:
    def loop(queue: PrintQueue, daemon: Any, *, read: Callable[[str], str],
             **kwargs: Any) -> int:
        in_thread(STANDIN, lambda: logging.getLogger("standin").info("an offer was made"))
        in_thread(STANDIN, lambda: logging.getLogger("standin").warning("a warning shows"))
        print("QUEUE  (nothing printing)")
        read("queue> ")
        return 0

    run = queue_run(shop, monkeypatch, capsys, loop)
    assert run.code == 0
    assert f"INFO [{STANDIN}] an offer was made" in run.log
    assert "an offer was made" not in run.out + run.err, "INFO keeps off the terminal"
    assert "a warning shows" in run.err, "WARNING and up show there, as before"
    assert f"WARNING [{STANDIN}] a warning shows" in run.log
    assert "QUEUE  (nothing printing)" in run.log, "what the terminal shows"
    assert "queue> quit" in run.log, "the prompt and the answer typed"


def test_the_first_lines_name_the_start_the_commit_and_the_python(
    shop: Shop, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    run = queue_run(shop, monkeypatch, capsys, lambda *a, **k: 0)
    first = run.log.splitlines()[:3]
    started = first[0].removeprefix("print_job.py --queue, started ")
    assert abs(datetime.now().astimezone() - datetime.fromisoformat(started)) < timedelta(
        minutes=5)
    sha = commit(run.script.CHECKOUT)
    expected = subprocess.run(["git", "rev-parse", "HEAD"], cwd=run.script.CHECKOUT,
                              capture_output=True, text=True, check=False).stdout.strip()
    assert sha == (expected or UNKNOWN)
    assert first[1] == f"commit: {sha}"
    assert first[2].startswith(f"python: {platform.python_version()} ")


def test_outside_a_checkout_the_commit_is_unknown(tmp_path: Path) -> None:
    inside = tmp_path / "not-a-checkout"
    inside.mkdir()
    assert commit(inside) == UNKNOWN
    assert commit(tmp_path / "missing") == UNKNOWN


def test_secrets_given_to_the_logs_never_reach_the_queues_log(
    shop: Shop, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
    screen: None,
) -> None:
    def broken() -> None:
        raise ValueError(f"a thread's error holding {SECRET}")

    def loop(queue: PrintQueue, daemon: Any, **kwargs: Any) -> int:
        print(f"printed: {SECRET}")
        in_thread(STANDIN, lambda: logging.getLogger("standin").info("logged: %s", SECRET))
        in_thread(STANDIN, broken)
        raise RuntimeError(f"the loop's error holding {SECRET}")

    run = queue_run(shop, monkeypatch, capsys, loop)
    assert SECRET not in run.log
    for said in ("printed: ", "logged: ", "a thread's error holding ",
                 "the loop's error holding "):
        assert said + REDACTED in run.log


def test_old_queue_logs_past_the_limit_are_removed_and_job_logs_never_are(
    tmp_path: Path,
) -> None:
    jobs = tmp_path / "jobs"
    folder = jobs / LOGS
    folder.mkdir(parents=True)
    old = [folder / f"queue-2026-11-{day:02d}-120000.log" for day in range(1, 6)]
    for path in old:
        path.write_text("an old run\n")
    other = folder / "notes.txt"
    other.write_text("not a queue's log\n")
    job_log = jobs / str(uuid.uuid4()) / LOG_NAME
    job_log.parent.mkdir()
    job_log.write_text("a job's log\n")
    now = datetime(2026, 11, 28, 17, 49, 3).astimezone()
    log = queue_log(jobs, [], checkout=tmp_path, now=now, kept=3)
    log.close()
    assert log.path == folder / "queue-2026-11-28-174903.log"
    assert sorted(folder.glob("queue-*.log")) == [*old[3:], log.path]
    assert other.is_file() and job_log.is_file()
    again = queue_log(jobs, [], checkout=tmp_path, now=now, kept=3)
    again.close()
    assert again.path == folder / "queue-2026-11-28-174903-2.log", "never over another"
    assert set(folder.glob("queue-*.log")) == {old[4], log.path, again.path}


def test_a_lone_jobs_crash_is_in_its_job_log_and_the_terminal_names_it(
    shop: Shop, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    script = _script()
    made_up = shop.tmp / "made-up.env"
    made_up.write_text(f"PRINT_SHOP_LEDGER={shop.ledger_path}\n")
    monkeypatch.setattr(script, "WORK_DIR", shop.work)
    job_log = shop.work / str(uuid.uuid4()) / LOG_NAME

    def main(parser: Any, args: Any, log: JobLog, live: Any) -> int:
        log.open(job_log)
        raise RuntimeError("the job broke")

    monkeypatch.setattr(script, "_main", main)
    with pytest.raises(RuntimeError) as raised:
        script.main([str(shop.part("lid")), "--settings", str(made_up)])
    assert written_down(raised.value), "main() raises as before, marked written down"
    assert ended(lambda: script.main([str(shop.part("lid")), "--settings", str(made_up)])) == 1
    err = capsys.readouterr().err
    line = f"The job stopped on an error: its traceback is in {job_log}."
    assert err.splitlines() == [line, line], "one line a crash, and no traceback"
    text = job_log.read_text(encoding="utf-8")
    assert "RuntimeError: the job broke" in text and "Traceback" in text


def test_a_lone_job_that_crashes_before_its_folder_is_known_shows_the_traceback(
    shop: Shop, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """Nothing would keep it, so the terminal shows it as before."""
    script = _script()
    made_up = shop.tmp / "made-up.env"
    made_up.write_text(f"PRINT_SHOP_LEDGER={shop.ledger_path}\n")
    monkeypatch.setattr(script, "WORK_DIR", shop.work)

    def main(parser: Any, args: Any, log: JobLog, live: Any) -> int:
        raise RuntimeError("the job broke early")

    monkeypatch.setattr(script, "_main", main)
    with pytest.raises(RuntimeError) as raised:
        ended(lambda: script.main([str(shop.part("lid")), "--settings", str(made_up)]))
    assert not written_down(raised.value), "on out, for Python to show its traceback"
    assert "stopped on an error" not in capsys.readouterr().err


def test_only_a_crash_written_down_is_an_exit_code() -> None:
    def broke() -> int:
        raise KeyError("not written down")

    assert ended(lambda: 3) == 3
    with pytest.raises(KeyError):
        ended(broke)
    with pytest.raises(KeyboardInterrupt):
        ended(lambda: (_ for _ in ()).throw(KeyboardInterrupt))


def test_a_hard_crash_leaves_each_threads_stack_in_the_log(tmp_path: Path) -> None:
    """`faulthandler` writes into the log's own file: a segfault in a native library still
    leaves a stack. In a process of its own, which it ends."""
    path = tmp_path / "queue.log"
    code = (
        "import faulthandler, sys\n"
        "from pathlib import Path\n"
        "from print_shop.joblog import JobLog\n"
        "from print_shop.runlog import crashes_kept\n"
        "log = JobLog([])\n"
        f"log.open(Path({str(path)!r}))\n"
        "log.write('before the crash\\n')\n"
        "with crashes_kept(log, what='The queue'):\n"
        "    faulthandler._sigsegv()\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          timeout=60, check=False)
    assert done.returncode != 0
    text = path.read_text(encoding="utf-8")
    assert text.startswith("before the crash\n")
    assert "Fatal Python error: Segmentation fault" in text
    assert "<string>" in text, "the stack, to the line that crashed"


def test_faulthandler_is_put_back_once_the_log_closes(tmp_path: Path) -> None:
    was = faulthandler.is_enabled()
    log = JobLog([])
    with crashes_kept(log, what="The job"):
        assert faulthandler.is_enabled() is was, "no file yet: nothing to write into"
        log.open(tmp_path / LOG_NAME)
        assert faulthandler.is_enabled()
    assert faulthandler.is_enabled() is was
    log.close()


def test_a_job_logs_crash_handler_is_kept_off_a_closed_log(tmp_path: Path) -> None:
    """A log closed while it's open: faulthandler is off it before its file is."""
    was = faulthandler.is_enabled()
    log = JobLog([])
    log.open(tmp_path / LOG_NAME)
    with crashes_kept(log, what="The job"):
        log.close()
        assert faulthandler.is_enabled() is was


def test_the_phone_pages_errors_go_through_logging(
    caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str],
) -> None:
    server = PageServer.__new__(PageServer)
    caplog.set_level(logging.INFO, logger="print_shop.phone.server")
    try:
        raise KeyError("a screen broke")
    except KeyError:
        server.handle_error(None, ("phone", 50000))
    handler_class = handler_for(home=cast(Any, None), phones=cast(Any, None), starts=None)
    handler = handler_class.__new__(handler_class)
    handler.client_address = ("phone", 50000)
    handler.log_error("code %d, message %s", 400, "Bad request syntax")
    assert capsys.readouterr().err == "", "nothing on stderr"
    failed, refused = caplog.records[-2:]
    assert failed.levelno == logging.ERROR and failed.exc_info is not None
    assert "phone page, from phone: answering raised" in failed.getMessage()
    assert refused.levelno == logging.INFO
    assert refused.getMessage() == "phone page, from phone: code 400, message Bad request syntax"

