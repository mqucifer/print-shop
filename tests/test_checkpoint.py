"""Checkpointed state must survive a process restart, under strict msgpack.

LangGraph logs `Deserializing unregistered type ... This will be blocked in a
future version.` for any type it has not been told about. A print runs for
hours; a job that cannot be deserialised after an upgrade is a job lost
mid-print.

The fitness function is the **warning count from a real graph run**, measured
in a subprocess with a fresh connection so the read comes off disk. Two things
this had to learn the hard way:

- `LANGGRAPH_STRICT_MSGPACK=true` does *not* block these types, so it cannot be
  used as the assertion. Verified by mutation: removing the allowlist entirely
  still round-trips cleanly under strict mode.
- Asserting on `serde.dumps_typed`/`loads_typed` directly proves nothing. The
  first version of this test did that, passed, and missed that the allowlist
  was a silent no-op while the real graph warned on every checkpoint.

Both mistakes are the same mistake: a test that does not exercise the
production path. Mutation-checked — break `make_serializer()` and this fails.
"""

from __future__ import annotations

import dataclasses
import enum
import logging
import sqlite3
import subprocess
import sys
import threading
import typing
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from print_shop.core.checkpoint import PERSISTED_TYPES, make_serializer, open_checkpointer
from print_shop.core.contracts import Gate, GateDecision
from print_shop.core.state import EntryPath, MeshReport, PrintStatus, SliceResult

REPO = Path(__file__).resolve().parent.parent


def test_every_persisted_type_is_registered() -> None:
    """Guards against a type being added to state and forgotten here."""
    from print_shop.core import state

    exported = {
        getattr(state, name)
        for name in state.__all__
        if isinstance(getattr(state, name), type)
    }
    # PrintJobState is a TypedDict; it is the container, not a persisted value.
    exported.discard(state.PrintJobState)
    missing = exported - set(PERSISTED_TYPES)
    assert not missing, f"unregistered in PERSISTED_TYPES: {sorted(t.__name__ for t in missing)}"


def test_round_trips_the_domain_payloads() -> None:
    serde = make_serializer()
    values = [
        MeshReport(
            is_manifold=True,
            volume_mm3=5000.0,
            surface_area_mm2=2000.0,
            bbox_mm=(20.0, 20.0, 20.0),
            overhang_area_mm2=300.0,
            bed_contact_area_mm2=100.0,
        ),
        SliceResult(
            gcode_path=Path("/tmp/plate_1.gcode"),
            layer_count=100,
            max_z_mm=20.0,
            filament_mm=992.93,
            filament_cm3=2.39,
            filament_g=None,
            print_time_s=850,
        ),
        GateDecision(gate=Gate.BEFORE_PRINT, approved=False, at="2026-09-13T00:00:00Z"),
        EntryPath.STL_UPLOAD,
        PrintStatus.PENDING,
    ]
    for v in values:
        assert serde.loads_typed(serde.dumps_typed(v)) == v


def test_an_open_mesh_round_trips_with_volume_none() -> None:
    """None must survive as None, not become 0.0 on the way back."""
    serde = make_serializer()
    r = MeshReport(
        is_manifold=False,
        volume_mm3=None,
        surface_area_mm2=2000.0,
        bbox_mm=(20.0, 20.0, 20.0),
        overhang_area_mm2=0.0,
    )
    assert serde.loads_typed(serde.dumps_typed(r)).volume_mm3 is None


def test_checkpointer_keeps_its_connection_open(tmp_path: Path) -> None:
    """CODE_REVIEW.md P0-3: the graph must not hold a closed handle."""
    saver, conn = open_checkpointer(tmp_path / "db" / "jobs.sqlite")
    try:
        conn.execute("select 1")  # raises ProgrammingError if closed
        assert saver.serde is not None
    finally:
        conn.close()


def test_a_fresh_file_written_meanwhile_is_waited_on_never_locked(tmp_path: Path) -> None:
    """The queue's own table shares the file (`WaitingJobs`), and writes it while a job's
    first prepare opens the checkpointer. Switching a fresh file to WAL upgrades SQLite's own
    read to a write, which never waits on the busy timeout: it failed at once, "database is
    locked", and the job ended (mqucifer/print-shop#486). It waits for the write, and the
    file is WAL from the start."""
    path = tmp_path / "jobs.sqlite"
    other = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    other.execute("CREATE TABLE waiting_jobs (job_id TEXT)")
    other.execute("BEGIN IMMEDIATE")
    other.execute("INSERT INTO waiting_jobs VALUES ('held')")
    failed: list[BaseException] = []

    def first_prepare() -> None:
        try:
            saver, conn = open_checkpointer(path)
            with closing(conn):
                saver.get_tuple({"configurable": {"thread_id": "a-job", "checkpoint_ns": ""}})
                assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        except BaseException as exc:  # noqa: BLE001 - said by the test's own thread
            failed.append(exc)

    opening = threading.Thread(target=first_prepare)
    opening.start()
    opening.join(0.5)  # it waits on the write meanwhile
    other.execute("COMMIT")
    other.close()
    opening.join(30)
    assert not opening.is_alive() and failed == []


@pytest.mark.slicer
def test_a_real_graph_run_registers_every_type_it_checkpoints(tmp_path: Path) -> None:
    """Zero `unregistered type` warnings from an end-to-end run.

    Mutation-checked: with the allowlist removed this reports 3.
    """
    script = f"""
import sys, os, tempfile
sys.path.insert(0, {str(REPO)!r})
from pathlib import Path
from print_shop.core.checkpoint import open_checkpointer
from print_shop.orchestrator.graph import build_graph, new_job
from print_shop.slicer.orca import SlicerProfiles
from print_shop.core.state import EntryPath
from tests.fixtures import write_stl

from tests.fakes import STORE_PROFILES as prof
work = Path({str(tmp_path)!r})
saver, conn = open_checkpointer(work / "jobs.sqlite")
app = build_graph(prof, outdir_root=work / "jobs", checkpointer=saver)
job = new_job(write_stl("tee", work), entry=EntryPath.STL_UPLOAD)
cfg = {{"configurable": {{"thread_id": job["job_id"]}}}}
app.invoke(job, config=cfg)
conn.close()

# Fresh connection: forces the read to come off disk, not an in-process cache.
saver2, conn2 = open_checkpointer(work / "jobs.sqlite")
app2 = build_graph(prof, outdir_root=work / "jobs", checkpointer=saver2)
snap = app2.get_state(cfg)
assert snap.values["mesh"].overhang_area_mm2 == 300.0
assert snap.values["slice"].print_time_s > 0
assert snap.values["entry"] is EntryPath.STL_UPLOAD
conn2.close()
print("ROUNDTRIP_OK")
"""
    proc = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=300
    )
    combined = proc.stdout + proc.stderr
    assert "ROUNDTRIP_OK" in proc.stdout, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    unregistered = combined.lower().count("unregistered type")
    assert unregistered == 0, f"{unregistered} unregistered type(s):\n{proc.stderr}"


# Everything the job's state can hold since M19 (the Sponsor's job, 2026-11-14)
# --------------------------------------------------------------------------


def _reachable(tp: Any, found: set[type]) -> None:
    """Every model, enum and dataclass `tp` names, and those their fields name in turn."""
    if typing.get_origin(tp) is not None:
        for arg in typing.get_args(tp):
            _reachable(arg, found)
        return
    if not isinstance(tp, type) or tp in found:
        return
    if issubclass(tp, BaseModel):
        found.add(tp)
        for f in tp.model_fields.values():
            _reachable(f.annotation, found)
    elif issubclass(tp, enum.Enum):
        found.add(tp)
    elif dataclasses.is_dataclass(tp):
        found.add(tp)
        for hint in typing.get_type_hints(tp).values():
            _reachable(hint, found)


def test_every_type_the_jobs_state_can_hold_is_registered() -> None:
    """Not only `state.py`'s own: the intake, the proposal, the features, the slice's reading and
    the profiles used, and every model and enum inside them. On the Sponsor's job each read back
    "Blocked deserialization ... not in allowed_msgpack_modules" at the approval gate."""
    from print_shop.core import state

    found: set[type] = set()
    for hint in typing.get_type_hints(state.PrintJobState).values():
        _reachable(hint, found)
    missing = sorted(f"{t.__module__}.{t.__name__}" for t in found - set(PERSISTED_TYPES))
    assert not missing, f"unregistered in PERSISTED_TYPES: {missing}"


def test_a_job_read_back_at_the_gate_comes_back_whole_and_nothing_is_blocked(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A job run to the approval gate with its intake, proposal, correction, features and slice
    reading, then read back on a fresh connection, as a resume reads it: no warning, and each
    value the type it was, not a dict."""
    from print_shop.orchestrator.graph import build_graph, new_job
    from print_shop.setup import Proposer
    from print_shop.setup.features import Feature
    from print_shop.setup.intake import Intake, replay_asker
    from print_shop.setup.proposal import Change, Proposal, Source
    from print_shop.setup.reading import Flag, SliceReading
    from print_shop.slicer.store import ProfilesUsed
    from tests.fakes import STORE_PROFILES, RecordedSlicer
    from tests.fixtures import write_stl
    from tests.test_review import ANSWERS, Sponsor, _model, _questions

    def graph(saver: Any) -> Any:
        return build_graph(
            STORE_PROFILES, outdir_root=tmp_path / "jobs", checkpointer=saver,
            slicer=RecordedSlicer(), proposer=Proposer(ask=_model, ask_questions=_questions),
            asker=replay_asker(ANSWERS),
            reviewer=Sponsor("wall_loops=4 because I handle it", "ok"),
        )

    saver, conn = open_checkpointer(tmp_path / "jobs.sqlite")
    job = new_job(write_stl("cube", tmp_path), entry=EntryPath.STL_UPLOAD)
    cfg = {"configurable": {"thread_id": job["job_id"]}}
    graph(saver).invoke(job, config=cfg)
    conn.close()

    with caplog.at_level(logging.WARNING):
        saver2, conn2 = open_checkpointer(tmp_path / "jobs.sqlite")
        values = graph(saver2).get_state(cfg).values
        conn2.close()
    blocked = [r.getMessage() for r in caplog.records
               if "deserializ" in r.getMessage().lower()]
    assert blocked == []
    assert isinstance(values["intake"], Intake)
    assert isinstance(values["proposal"], Proposal)
    assert isinstance(values["profiles_used"], ProfilesUsed)
    assert isinstance(values["slice_reading"], SliceReading)
    assert all(isinstance(f, Feature) for f in values["features"]) and values["features"]
    assert all(isinstance(f, Flag) for f in values["slice_flags"])
    [fix] = values["corrections"]
    assert isinstance(fix, Change) and fix.source is Source.SPONSOR
    assert values["proposal"].changes[0].source in Source


def test_an_intake_with_the_models_closer_choices_loads_back_as_itself(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """mqucifer/print-shop#208: what was offered, and why the model's questions aren't there,
    are in the checkpoint as the types they were."""
    from print_shop.orchestrator.graph import build_graph, new_job
    from print_shop.setup import Proposer
    from print_shop.setup.intake import Question, replay_asker
    from print_shop.setup.waiting import cli_waiting
    from tests.fakes import STORE_PROFILES, RecordedSlicer
    from tests.fixtures import write_stl
    from tests.test_review import ANSWERS, Sponsor, _model, _questions

    def graph(saver: Any) -> Any:
        return build_graph(
            STORE_PROFILES, outdir_root=tmp_path / "jobs", checkpointer=saver,
            slicer=RecordedSlicer(), proposer=Proposer(ask=_model, ask_questions=_questions),
            asker=replay_asker(ANSWERS), reviewer=Sponsor("ok"),
            waiting=cli_waiting(write=lambda _: None, replayed=True, screen=lambda: None),
        )

    saver, conn = open_checkpointer(tmp_path / "jobs.sqlite")
    job = new_job(write_stl("cube", tmp_path), entry=EntryPath.STL_UPLOAD)
    cfg = {"configurable": {"thread_id": job["job_id"]}}
    graph(saver).invoke(job, config=cfg)
    conn.close()

    with caplog.at_level(logging.WARNING):
        saver2, conn2 = open_checkpointer(tmp_path / "jobs.sqlite")
        intake = graph(saver2).get_state(cfg).values["intake"]
        conn2.close()
    assert [r for r in caplog.records if "deserializ" in r.getMessage().lower()] == []
    [offered] = intake.offered
    assert isinstance(offered, Question) and offered.text == "What is the cube for?"
