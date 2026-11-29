"""A job's terminal output, kept in its folder as `job.log` (mqucifer/print-shop#139).

The Sponsor, 2026-11-15: "log this where you can see etc. Hard to read via the command line all
the time." `scripts/print_job.py` shows a job as it goes (the questions, the proposal, the slice
reading, the review), and until now that was gone once it scrolled past. So what the terminal
shows for a job is also written to `jobs/<id>/job.log`, beside its G-code, where the print desk
(`print_shop.desk`) and the operator read it:
- what's printed, to stdout and stderr, and the log records the terminal shows;
- each answer typed at a prompt, after the prompt, as it looked on the screen.

**No secret is written.** The log holds only what the terminal shows, and before a line is
written every value of a setting or environment variable whose name says it's a key, token,
password or secret is replaced with `[redacted]`. A line is redacted whole, so a value split
across two writes is still found.

The job's id is known only once it's submitted, so what's shown before (the inventory, the
profiles chosen) is held and written first, when the folder is known.
"""

from __future__ import annotations

import io
import logging
import os
import re
import sys
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Lock, local
from typing import TextIO

from print_shop.env import load_env

__all__ = ["FORMAT", "LOG_NAME", "REDACTED", "SAID", "JobLog", "JobLogs", "Terminal", "secrets"]

#: The log's name in the job's folder.
LOG_NAME = "job.log"

REDACTED = "[redacted]"

#: How a log record is written in a job's log.
FORMAT = "%(asctime)s %(levelname)s %(message)s"

#: A log record's words as the terminal says them, in `extra`: a wait said among the screens as
#: `orientation`'s is, with no time or level (mqucifer/print-shop#223). The job's log keeps the
#: record as it's logged.
SAID = "said"

#: A setting's name that says its value is a secret.
_SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|PASSWD|PASS$|CREDENTIAL|AUTH", re.I)

#: Shorter values are left alone: redacting every "true" would garble the log, and no key, token
#: or password the settings hold is that short.
_SHORTEST = 6


def secrets(settings: Path) -> list[str]:
    """Every value the log must never hold: the settings file's and the environment's, by
    name. Longest first, so a secret holding another is redacted whole."""
    named = {**os.environ, **load_env(settings)}
    found = {v for k, v in named.items() if _SECRET_NAME.search(k) and len(v) >= _SHORTEST}
    return sorted(found, key=len, reverse=True)


class JobLog:
    """One job's terminal output, redacted, held until its folder is known."""

    def __init__(self, secrets: Iterable[str]) -> None:
        self._secrets = sorted({s for s in secrets if len(s) >= _SHORTEST}, key=len,
                               reverse=True)
        self._lock = Lock()
        self._held: list[str] = []
        self._partial = ""
        self._file: TextIO | None = None
        self._closed = False
        self._quiet = local()
        self._watching: list[tuple[Callable[[TextIO], None], Callable[[], None]]] = []
        self.path: Path | None = None

    def redact(self, text: str) -> str:
        for secret in self._secrets:
            text = text.replace(secret, REDACTED)
        return text

    def write(self, text: str) -> None:
        """Text as the terminal shows it. Written a whole line at a time."""
        if getattr(self._quiet, "on", False):
            return
        with self._lock:
            if self._closed:
                return
            lines = (self._partial + text).split("\n")
            self._partial = lines.pop()
            for line in lines:
                self._line(line)

    def _line(self, line: str) -> None:
        line = self.redact(line) + "\n"
        if self._file is None:
            self._held.append(line)
        else:
            self._file.write(line)
            self._file.flush()

    def open(self, path: Path) -> None:
        """Start writing to `path`, what was held first."""
        with self._lock:
            if self._closed or self._file is not None:
                return
            path.parent.mkdir(parents=True, exist_ok=True)
            self._file = path.open("a", encoding="utf-8")
            self.path = path
            self._file.writelines(self._held)
            self._file.flush()
            self._held.clear()
            for opened, _ in self._watching:
                opened(self._file)

    def watch(self, opened: Callable[[TextIO], None], closing: Callable[[], None]) -> None:
        """`opened(file)` once the log's file is open (now, if it is), and `closing()` before it's
        closed: for what writes to the file itself, as `faulthandler` does
        (mqucifer/print-shop#386)."""
        with self._lock:
            if self._closed:
                return
            self._watching.append((opened, closing))
            if self._file is not None:
                opened(self._file)

    def unwatch(self, closing: Callable[[], None]) -> None:
        """`closing()` now, if the file's open, and the pair `watch` was given it with dropped."""
        with self._lock:
            kept = [pair for pair in self._watching if pair[1] != closing]
            if len(kept) != len(self._watching) and self._file is not None:
                closing()
            self._watching = kept

    def close(self) -> None:
        """Write what's left of the last line, and stop. Held text with no folder is dropped:
        no job was submitted, so there's no job to keep it for."""
        with self._lock:
            if self._closed:
                return
            if self._partial:
                self._line(self._partial)
                self._partial = ""
            self._closed = True
            if self._file is not None:
                for _, closing in self._watching:
                    closing()
                self._file.close()
            self._watching.clear()

    def reader(self, read: Callable[[str], str]) -> Callable[[str], str]:
        """`read` (`input`), with the prompt and the answer typed kept as the screen shows
        them. The prompt isn't kept twice where `input` writes it through stdout."""

        def logged(prompt: str) -> str:
            self._quiet.on = True
            try:
                answer = read(prompt)
            finally:
                self._quiet.on = False
            self.write(f"{prompt}{answer}\n")
            return answer

        return logged

    @contextmanager
    def capturing(self, fmt: str = FORMAT) -> Iterator[None]:
        """stdout, stderr and log records also go here, while it's open, each record as `fmt`
        says it."""
        out, err = sys.stdout, sys.stderr
        handler = _Handler(self)
        handler.setFormatter(logging.Formatter(fmt))
        root = logging.getLogger()
        sys.stdout, sys.stderr = _Tee(out, self), _Tee(err, self)
        root.addHandler(handler)
        try:
            yield
        finally:
            root.removeHandler(handler)
            sys.stdout, sys.stderr = out, err


class JobLogs:
    """Each queued job's own `job.log` (mqucifer/print-shop#210), as a lone job keeps one: what its
    preparing logs, what the queue says of it, and its screens and answers at the terminal. Many
    jobs prepare at once, so a record goes to the job whose thread logged it: one named
    `<what>-<job id>` (`print_queue.py` names them so)."""

    def __init__(self, secrets: Iterable[str], jobs: Path) -> None:
        self._secrets = list(secrets)
        self._jobs = jobs
        self._lock = Lock()
        self._logs: dict[str, JobLog] = {}
        self._handler = _Routed(self)
        self._handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))

    def log(self, job_id: str) -> JobLog:
        """The job's log, opened in its folder, appended to."""
        with self._lock:
            found = self._logs.get(job_id)
            if found is None:
                found = self._logs[job_id] = JobLog(self._secrets)
                found.open(self._jobs / job_id / LOG_NAME)
            return found

    def of_thread(self, name: str) -> JobLog | None:
        """The log of the job a thread named `<what>-<job id>` works for, or None."""
        _, _, job_id = name.partition("-")
        if len(job_id) != 36 or not (self._jobs / job_id).is_dir():
            return None
        return self.log(job_id)

    @contextmanager
    def routing(self) -> Iterator[None]:
        """Records from a job's threads also go to its log, while it's open."""
        root = logging.getLogger()
        root.addHandler(self._handler)
        try:
            yield
        finally:
            root.removeHandler(self._handler)
            with self._lock:
                logs, self._logs = list(self._logs.values()), {}
            for log in logs:
                log.close()


class _Routed(logging.Handler):
    """Log records into the log of the job whose thread logged them."""

    def __init__(self, logs: JobLogs) -> None:
        super().__init__(logging.INFO)
        self._logs = logs

    def emit(self, record: logging.LogRecord) -> None:
        try:
            log = self._logs.of_thread(record.threadName or "")
            if log is not None:
                log.write(self.format(record) + "\n")
        except Exception:  # noqa: BLE001 - a log line never stops a job
            self.handleError(record)


class Terminal(logging.Formatter):
    """The terminal's log lines: a record that says how it's said (`SAID`) shows as those words,
    and any other with its time and level."""

    def format(self, record: logging.LogRecord) -> str:
        said = getattr(record, SAID, None)
        return said if isinstance(said, str) else super().format(record)


class _Tee(io.TextIOBase):
    """A stream that writes to the terminal and the log. It is the terminal's for everything
    else, its file descriptor included, so `input()` still edits lines as it did."""

    def __init__(self, stream: TextIO, log: JobLog) -> None:
        self._stream = stream
        self._log = log

    def write(self, text: str) -> int:
        written = self._stream.write(text)
        self._log.write(text)
        return written

    def flush(self) -> None:
        self._stream.flush()

    def fileno(self) -> int:
        return self._stream.fileno()

    def isatty(self) -> bool:
        return self._stream.isatty()

    @property
    def encoding(self) -> str:  # type: ignore[override]
        return self._stream.encoding


class _Handler(logging.Handler):
    """Log records into the log. The terminal's own handler still shows them there."""

    def __init__(self, log: JobLog) -> None:
        super().__init__(logging.INFO)
        self._log = log

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._log.write(self.format(record) + "\n")
        except Exception:  # noqa: BLE001 - a log line never stops a job
            self.handleError(record)
