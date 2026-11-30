"""A bench test that ends while its container runs leaves none (`tests/containers.py`)."""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from print_shop.bench import host

pytestmark = pytest.mark.bench

ROOT = Path(__file__).resolve().parent.parent

INNER = '''
import os, subprocess, threading, time
import pytest
from print_shop.bench import host

pytestmark = pytest.mark.bench


def test_ended_while_its_read_runs(tmp_path):
    (tmp_path / "sleep.py").write_text("import time\\ntime.sleep(300)\\n")
    name = os.environ["LEFT_NAME"]
    threading.Thread(target=host.run, args=(["sleep.py"], tmp_path),
                     kwargs={"python": True, "name": name}, daemon=True).start()
    for _ in range(120):
        running = subprocess.run(["docker", "ps", "-q", "--filter", f"name=^{name}$"],
                                 capture_output=True, text=True).stdout.strip()
        if running:
            break
        time.sleep(0.5)
    assert running, "its container never started"
    pytest.fail("ended while its container runs, as pytest-timeout ends a test")
'''


def test_a_bench_test_ended_while_its_container_runs_leaves_none(tmp_path: Path) -> None:
    """mqucifer/print-shop#363: a test ended while its read runs on, as pytest-timeout ends one,
    stopped waiting on `docker run` and Docker ran its container on, an hour and more on a
    loaded Mac. Its teardown removes it."""
    if host.image_id(host.IMAGE) is None:
        pytest.fail(f"{host.missing(host.IMAGE)} first")
    (tmp_path / "test_inner.py").write_text(INNER)
    name = f"print-bench-left-{uuid.uuid4().hex[:8]}"
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "tests.containers", "-p", "no:cacheprovider",
         "--rootdir", str(tmp_path), str(tmp_path / "test_inner.py")],
        capture_output=True, text=True, cwd=tmp_path, timeout=300,
        env={**os.environ, "LEFT_NAME": name, "PYTHONPATH": str(ROOT)},
    )
    assert "1 failed" in done.stdout, done.stdout + done.stderr
    assert "Failed: ended while its container runs" in done.stdout, done.stdout
    left = subprocess.run(["docker", "ps", "-aq", "--filter", f"name=^{name}$"],
                          capture_output=True, text=True, check=False).stdout.strip()
    assert not left, f"{name} left running"
