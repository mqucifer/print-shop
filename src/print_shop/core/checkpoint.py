"""Checkpoint serialisation for the print pipeline.

A print runs for hours and outlives the process that started it, so parked
state has to survive on disk and come back as the same types. LangGraph's
msgpack serialiser warns on any type it has not been told about::

    Deserializing unregistered type print_shop.core.state.MeshReport from checkpoint.
    This will be blocked in a future version.

A warning today is a job that cannot be resumed after the next upgrade. Every
type that can appear in `PrintJobState` is registered here, and
`tests/test_checkpoint.py` runs the round-trip with `LANGGRAPH_STRICT_MSGPACK`
enabled so a new unregistered type fails the suite instead of printing a notice
nobody reads.

**Add a type to `PrintJobState`? Add it to `PERSISTED_TYPES`,** and every model and enum it
holds: a value nested in a model is checkpointed with its own type too. M19 added the intake,
the proposal, the features, the slice's reading and the profiles used, and none was registered:
the Sponsor's job logged "Blocked deserialization ... not in allowed_msgpack_modules" at the
approval gate on 2026-11-14, and read each back as a plain dict. `tests/test_checkpoint.py` now
walks the state's types and fails on one left out.
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite import SqliteSaver

from print_shop.core.contracts import (
    Bounds,
    EscalationReason,
    Gate,
    GateDecision,
    NoAutoFix,
    OneOf,
    Outcome,
    Proposal,
    Severity,
    Verdict,
    Violation,
)
from print_shop.core.state import (
    AppliedOrientation,
    EntryPath,
    MeshReport,
    Orientation,
    PlatePart,
    PrintStatus,
    SliceResult,
)
from print_shop.inventory import Material
from print_shop.plate import OnPlate, PlateLayout
from print_shop.setup.context import Fit, Hold, PartContext, Seen
from print_shop.setup.features import Feature
from print_shop.setup.intake import Answer, Estimate, Intake, Option, Question
from print_shop.setup.pauses import Pause, PauseFor
from print_shop.setup.proposal import Change, Ending, GivenLesson, LoopCall, Source, Used
from print_shop.setup.proposal import Proposal as SettingsProposal
from print_shop.setup.proposal import Suggested as ModelSuggested
from print_shop.setup.reading import (
    FeatureReading,
    Flag,
    LayerTime,
    PauseReading,
    SeamReading,
    SliceReading,
)
from print_shop.sliced import (
    Comparison,
    Difference,
    Made,
    ObjectOverrides,
    Reprinted,
    SlicedFile,
    SlicedJob,
)
from print_shop.slicer.store import ProfileRef, ProfilesUsed

__all__ = ["PERSISTED_TYPES", "make_serializer", "open_checkpointer"]

#: Every type that can appear in a checkpointed `PrintJobState`.
PERSISTED_TYPES: tuple[type, ...] = (
    # state.py
    EntryPath,
    AppliedOrientation,
    PrintStatus,
    MeshReport,
    SliceResult,
    Orientation,
    # contracts.py — decisions carry their full history into the checkpoint
    Proposal,
    Outcome,
    Verdict,
    Violation,
    Severity,
    EscalationReason,
    Bounds,
    OneOf,
    NoAutoFix,
    Gate,
    GateDecision,
    # M19: the intake, the settings proposal, the part's features, the slice's reading, the
    # profiles used and the material, and every model and enum inside them.
    Intake,
    Question,
    Option,
    Answer,
    Estimate,
    SettingsProposal,
    Change,
    GivenLesson,
    LoopCall,
    Source,
    Used,
    ModelSuggested,
    Ending,
    # What a pause is for, and a swap's spools (mqucifer/print-shop#218).
    Pause,
    PauseFor,
    Feature,
    SliceReading,
    LayerTime,
    FeatureReading,
    SeamReading,
    PauseReading,
    Flag,
    ProfilesUsed,
    ProfileRef,
    Material,
    # The part's context from its design run or a sidecar (mqucifer/print-shop#130).
    PartContext,
    Fit,
    Hold,
    Seen,
    # A hand-sliced file on its way to the gate (mqucifer/print-shop#164).
    SlicedJob,
    SlicedFile,
    ObjectOverrides,
    Comparison,
    Difference,
    # A finished run printed again (mqucifer/print-shop#216).
    Reprinted,
    Made,
    # A job of several parts on one plate (mqucifer/print-shop#109).
    PlatePart,
    PlateLayout,
    OnPlate,
)


def make_serializer() -> JsonPlusSerializer:
    """A serialiser that knows every type this pipeline persists.

    Built with `allowed_msgpack_modules` passed to the constructor, not via
    `with_msgpack_allowlist()`. The default serialiser's allowlist is the
    sentinel `True` ("permit everything, warn on anything unregistered"), and
    `with_msgpack_allowlist` short-circuits on that::

        if base_allowlist is True or base_allowlist is False:
            return self

    so calling it on a default instance is a silent no-op. That is worth
    knowing: the first attempt here did exactly that, and a direct round-trip
    test passed while the real graph kept warning.
    """
    return JsonPlusSerializer(allowed_msgpack_modules=_ALLOWLIST)


_ALLOWLIST: tuple[tuple[str, str], ...] = tuple(
    (t.__module__, t.__name__) for t in PERSISTED_TYPES
)


#: How long a checkpointer waits on the file while another connection writes it: as long as
#: the queue's own table waits (`WaitingJobs`).
WAIT_S = 30.0


def open_checkpointer(db_path: Path | str) -> tuple[SqliteSaver, sqlite3.Connection]:
    """Open an on-disk checkpointer, returning it with its live connection.

    The connection is returned rather than managed internally because the
    caller must keep it open for the lifetime of the compiled graph. The
    previous implementation wrote::

        with SqliteSaver.from_conn_string(...) as cp:
            app = graph.compile(checkpointer=cp)

    which closed the connection on leaving the block and left the graph
    holding a dead handle (`CODE_REVIEW.md` P0-3).

    Its tables are made, and the file turned WAL, here, before the graph runs, and while the
    file is written meanwhile, it waits as long as `WaitingJobs` waits on it.
    """
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False, timeout=WAIT_S)
    saver = SqliteSaver(conn, serde=make_serializer())
    _set_up(saver)
    return saver, conn


def _set_up(saver: SqliteSaver) -> None:
    """The saver's own setup, tried again while the file is written meanwhile.

    The queue's table shares the file (`WaitingJobs`). Left to the saver, its setup ran at
    the first job's first read, while the queue wrote the file; on a fresh file it turns it
    WAL, and that upgrades SQLite's own read to a write, which never waits on the busy
    timeout: "database is locked" at once, and the job ended (mqucifer/print-shop#486).
    Done once a file is WAL, so only a fresh file waits here."""
    end = time.monotonic() + WAIT_S
    while True:
        try:
            with saver.lock:
                saver.setup()
            return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc) or time.monotonic() >= end:
                raise
            time.sleep(0.05)
