"""No bench container left running after its test, however the test ended (mqucifer/print-shop#363).

A test that pytest-timeout ends, or that fails while a read runs on in a thread, stops waiting
on `docker run`, but Docker runs its container on: a printed suite on a loaded Mac left two
reads of an hour and more running beside the next tests. So each container `host.run` starts
on this host's own Docker, in a test marked `bench` or `cae`, is named here and removed in the
test's teardown. Loaded by `conftest` (`pytest_plugins`).
"""

from __future__ import annotations

import subprocess
import uuid
from collections.abc import Iterator
from typing import Any

import pytest

from print_shop.bench import host

#: How long removing one container may take, in s.
REMOVE_S = 60


@pytest.fixture(autouse=True)
def _no_container_left(request: pytest.FixtureRequest,
                       monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Each bench container this test starts on this host's Docker, removed as it ends."""
    if not {"bench", "cae"} & {mark.name for mark in request.node.iter_markers()}:
        yield
        return
    started: list[str] = []
    real = host.run

    def run(*args: Any, **kwargs: Any) -> Any:
        kwargs["name"] = kwargs.get("name") or f"print-bench-{uuid.uuid4().hex[:12]}"
        if tuple(kwargs.get("docker") or ("docker",)) == ("docker",):
            started.append(kwargs["name"])
        return real(*args, **kwargs)

    monkeypatch.setattr(host, "run", run)
    yield
    for name in started:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False,
                       timeout=REMOVE_S)
