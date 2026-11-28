"""What `load` has read before, so a case another study read on the same file and settings
isn't read again (mqucifer/print-shop#384).

A case's `load` is a bench job (`bench.job`): its command over a folder of the files it reads.
Two jobs of the same command over the same files' bytes, in the same image at the same code,
read the same, so its reply is keyed by a hash of all of them (`reading.BenchLoad.key`), and
kept as it lands: in memory for one study (`MemoryKnown`), or in the shop's ledger for every
study after it (`LedgerKnown`, the `study_reads` table). Only an answer is kept, OK or FAIL:
never NO ANSWER, UNREAD or DISAGREE, which a read again may answer. A case taken from here says
where it was read (`CaseRead.reused`), and costs no strength read of the study's budget.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

__all__ = ["KEPT", "Known", "LedgerKnown", "MemoryKnown"]

#: The verdicts kept: an answer of the part's own.
KEPT = ("OK", "FAIL")


class Known(Protocol):
    """Replies read before, by their job's key."""

    def get(self, key: str) -> tuple[dict[str, Any], str] | None:
        """The reply of a job read before, and where it was read; None where none was."""

    def put(self, key: str, record: dict[str, Any], said: str) -> None:
        """Keep a job's reply, where it's an answer (`KEPT`)."""


@dataclass
class MemoryKnown:
    """Replies read in this process."""

    reads: dict[str, tuple[dict[str, Any], str]] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def get(self, key: str) -> tuple[dict[str, Any], str] | None:
        with self._lock:
            found = self.reads.get(key)
        return (json.loads(json.dumps(found[0])), found[1]) if found else None

    def put(self, key: str, record: dict[str, Any], said: str) -> None:
        if record.get("verdict") not in KEPT:
            return
        with self._lock:
            self.reads.setdefault(key, (json.loads(json.dumps(record)), said))


@dataclass
class LedgerKnown:
    """Replies kept in the shop's ledger, `study_reads`: opened for each get and put alone, as
    a study runs for hours beside the shop's own jobs."""

    path: Path

    def get(self, key: str) -> tuple[dict[str, Any], str] | None:
        from print_shop.ledger import Ledger

        with Ledger(self.path) as ledger:
            rows = ledger.query("SELECT record, said FROM study_reads WHERE key=?", key)
        if not rows:
            return None
        return json.loads(rows[0]["record"]), str(rows[0]["said"])

    def put(self, key: str, record: dict[str, Any], said: str) -> None:
        if record.get("verdict") not in KEPT:
            return
        from print_shop.ledger import Ledger

        with Ledger(self.path) as ledger, ledger.writing() as db:
            db.execute("INSERT OR IGNORE INTO study_reads (key, record, said, at) "
                       "VALUES (?, ?, ?, ?)",
                       (key, json.dumps(record), said,
                        datetime.now(UTC).isoformat(timespec="seconds")))
