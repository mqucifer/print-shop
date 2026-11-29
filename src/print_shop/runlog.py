"""The queue's own log, and a crash written down where a person can find it
(mqucifer/print-shop#386).

A queue run died with five jobs just sent to it, and nothing anywhere said why: its terminal shows
WARNING and up, to keep the prompt clear, an uncaught exception went to stderr only, and the
window was closed. So each run of `print_job.py --queue` keeps a log of its own, in the jobs
folder as `logs/queue-<start time>.log`:
- what the terminal shows, prompts and answers too, as a job's `job.log` keeps them
  (`print_shop.joblog`), and every log record at INFO and up, from every thread, with the
  thread's name. Secrets are scrubbed as `JobLog` scrubs them;
- first, when the queue started, the commit its checkout is at and the Python version: a queue
  left open across a `git pull` can load new modules beside old ones;
- a crash's whole traceback (`crashes_kept`), in the main loop or any thread, and a hard crash's
  stack from `faulthandler`.

The terminal stays as quiet as it was: a crash is said there in one line, naming the log. The
last `KEPT` queue logs are kept, and older ones removed; a job's own log is never removed.
"""

from __future__ import annotations

import contextlib
import faulthandler
import os
import platform
import re
import subprocess
import sys
import threading
import traceback
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import TextIO

from print_shop.joblog import JobLog, JobLogs

__all__ = ["KEPT", "LOGS", "THREADED", "commit", "crashes_kept", "ended", "header", "queue_log",
           "written_down"]

#: The queue's logs' folder, in the jobs folder.
LOGS = "logs"

#: How many queue logs are kept: the newest, this one among them.
KEPT = 30

#: A record in the queue's log: the thread that logged it is named, as many log at once.
THREADED = "%(asctime)s %(levelname)s [%(threadName)s] %(message)s"

#: When said "unknown": outside a checkout, or without git.
UNKNOWN = "unknown"

#: Set on an exception `crashes_kept` wrote down.
_WRITTEN = "_print_shop_written_down"

_NAMED = re.compile(r"queue-(\d{4}-\d\d-\d\d-\d{6})(?:-(\d+))?\.log")
_SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


def commit(checkout: Path) -> str:
    """`git rev-parse HEAD` of the checkout at `checkout`, or "unknown". Only that folder is
    asked: a folder inside another repository isn't taken for its checkout."""
    try:
        done = subprocess.run(
            ["git", "-C", str(checkout), "rev-parse", "HEAD"], capture_output=True, text=True,
            timeout=10, check=False,
            env={**os.environ, "GIT_CEILING_DIRECTORIES": str(checkout.resolve().parent)})
    except (OSError, subprocess.SubprocessError):
        return UNKNOWN
    sha = done.stdout.strip()
    return sha if done.returncode == 0 and _SHA.fullmatch(sha) else UNKNOWN


def header(started: datetime, sha: str) -> str:
    """The log's first lines: when the queue started, its commit and the Python it runs on."""
    return (f"print_job.py --queue, started {started.isoformat(timespec='seconds')}\n"
            f"commit: {sha}\n"
            f"python: {platform.python_version()} ({platform.python_implementation()})\n")


def queue_log(jobs: Path, secrets: Iterable[str], *, checkout: Path,
              now: datetime | None = None, kept: int = KEPT) -> JobLog:
    """A new log for this run of the queue, open in `jobs/logs/`, its first lines written, and
    the queue logs past the newest `kept` removed."""
    started = now or datetime.now().astimezone()
    folder = jobs / LOGS
    folder.mkdir(parents=True, exist_ok=True)
    stamp = f"queue-{started:%Y-%m-%d-%H%M%S}"
    path, n = folder / f"{stamp}.log", 1
    while path.exists():  # two runs in one second: only a test's
        n += 1
        path = folder / f"{stamp}-{n}.log"
    log = JobLog(secrets)
    log.write(header(started, commit(checkout)))
    log.open(path)
    _rotated(folder, kept)
    return log


def _rotated(folder: Path, kept: int) -> None:
    """The queue logs in `folder` past the newest `kept` removed. Nothing else there is."""
    named = []
    for path in folder.iterdir():
        found = _NAMED.fullmatch(path.name)
        if found is not None and path.is_file():
            named.append(((found.group(1), int(found.group(2) or 1)), path))
    named.sort()
    for _, path in named[:max(len(named) - kept, 0)]:
        path.unlink(missing_ok=True)


class crashes_kept:  # noqa: N801 - used as a `with`, as `contextlib`'s are
    """While open, a crash leaves its traceback in `log`, and is said at the terminal in one line
    that names it (mqucifer/print-shop#386):
    - `sys.excepthook`: an exception out of the body (the main loop) is written down through it
      and said, then goes on out, marked so (`written_down`): `ended` makes it the command's
      exit code, with no traceback at the terminal. KeyboardInterrupt and SystemExit go on as
      they would;
    - `threading.excepthook`: a thread's, written with its name, and to its job's log too where
      it's a job's thread (`JobLogs.of_thread`). Only that thread ends, as before;
    - `faulthandler`, into the same file once it's open, so a hard crash in a native library
      still leaves each thread's stack.

    `what` names what stopped, "The queue" or "The job". Where `log` has no file yet (a lone job
    not yet submitted), a crash's traceback is shown at the terminal as before, as nothing would
    keep it: the main loop's goes on out unmarked. `say` writes to the terminal (stderr, by
    default)."""

    def __init__(self, log: JobLog, *, what: str, jobs: JobLogs | None = None,
                 say: Callable[[str], None] | None = None) -> None:
        self._log, self._what, self._jobs, self._say = log, what, jobs, say
        self._before = sys.excepthook
        self._before_thread = threading.excepthook
        self._faulted_before = False

    def __enter__(self) -> None:
        self._before, self._before_thread = sys.excepthook, threading.excepthook
        self._faulted_before = faulthandler.is_enabled()
        sys.excepthook, threading.excepthook = self._main_crash, self._thread_crash
        self._log.watch(self._opened, self._closing)

    def __exit__(self, kind: type[BaseException] | None, value: BaseException | None,
                 tb: TracebackType | None) -> None:
        try:
            if (kind is not None and value is not None and issubclass(kind, Exception)
                    and self._log.path is not None):
                self._main_crash(kind, value, tb)  # sys.excepthook's: written and said
                with contextlib.suppress(AttributeError):
                    setattr(value, _WRITTEN, True)
        finally:
            self._log.unwatch(self._closing)
            sys.excepthook, threading.excepthook = self._before, self._before_thread

    def _said(self, line: str) -> None:
        if self._say is not None:
            self._say(line)
        else:
            print(line, file=sys.stderr, flush=True)

    def _main_crash(self, kind: type[BaseException], value: BaseException,
                    tb: TracebackType | None) -> None:
        log = self._log
        if log.path is None:
            self._before(kind, value, tb)
            return
        _written(log, f"{self._what} stopped on an error", kind, value, tb)
        self._said(f"{self._what} stopped on an error: its traceback is in {log.path}.")

    def _thread_crash(self, args: threading.ExceptHookArgs) -> None:
        if args.exc_type is SystemExit:
            return
        log = self._log
        name = args.thread.name if args.thread is not None else "a thread"
        value = args.exc_value if args.exc_value is not None else args.exc_type()
        own = self._jobs.of_thread(name) if self._jobs is not None else None
        if log.path is None and own is None:
            self._before_thread(args)
            return
        title = f"the thread {name} stopped on an error"
        _written(log, title, args.exc_type, value, args.exc_traceback)
        where = [str(log.path)] if log.path is not None else []
        if own is not None:
            _written(own, title, args.exc_type, value, args.exc_traceback)
            if own.path is not None:
                where.append(str(own.path))
        self._said(f"{self._what}'s thread {name} stopped on an error: its traceback is in "
                   f"{' and '.join(where)}.")

    def _opened(self, file: TextIO) -> None:
        faulthandler.enable(file=file, all_threads=True)

    def _closing(self) -> None:
        faulthandler.disable()
        if self._faulted_before and sys.__stderr__ is not None:
            faulthandler.enable(file=sys.__stderr__, all_threads=True)


def written_down(exc: BaseException) -> bool:
    """Whether `crashes_kept` wrote `exc` down and said where."""
    return getattr(exc, _WRITTEN, False) is True


def ended(main: Callable[[], int]) -> int:
    """`main()`'s exit code; 1 for an exception `crashes_kept` wrote down and said where, whose
    traceback the terminal then doesn't show again. Any other goes on out, as it would."""
    try:
        return main()
    except Exception as exc:
        if not written_down(exc):
            raise
        return 1


def _written(log: JobLog, title: str, kind: type[BaseException], value: BaseException,
             tb: TracebackType | None) -> None:
    """A crash's whole traceback in `log`, under a line saying when and what stopped."""
    stamp = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
    log.write(f"{stamp} CRITICAL {title}:\n"
              + "".join(traceback.format_exception(kind, value, tb)))
