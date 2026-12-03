"""A command that dumps core in the bench's image says where (mqucifer/print-shop#488): a planted
segfault, `ctypes.string_at(0)`, in a step the bench said, with a second thread running, and the
reply holds the step, the innermost frame and each thread's stack."""

from __future__ import annotations

from pathlib import Path

import pytest

from print_shop.bench import host

#: A step said and a thread running, as `load`'s are, then a fault in C.
PLANTED = """\
import ctypes, sys, time
sys.path.insert(0, "/opt/bench")
from bench import progress

progress.watch(0.05)
time.sleep(0.3)
with progress.step("reading CalculiX's results back, as planted"):
    ctypes.string_at(0)
"""


def _crashes(work: Path, args: list[str], image: str) -> None:
    if host.image_id(image) is None:
        pytest.fail(f"{host.missing(image)} first")
    (work / "planted.py").write_text(PLANTED)
    said: list[str] = []
    done = host.run([*args, "planted.py"], work, python=True, image=image, trace=said)
    assert done.returncode == 139, done.stdout + done.stderr
    crash = host.crashed(done.returncode, done.stderr, said)
    assert crash is not None and crash.signal == "SIGSEGV"
    assert crash.step == "reading CalculiX's results back, as planted"
    assert crash.frame.endswith("in string_at"), crash.stack
    assert "planted.py" in crash.stack and "in beat" in crash.stack, "each thread's stack"
    assert crash.stack.index("string_at") < crash.stack.index("in beat"), "the faulting one first"
    assert len(crash.stack.encode()) <= host.STACK_MOST
    # The reply holds it all, beside its own exit.
    assert done.stdout.startswith("verdict: NO ANSWER: it dumped core (SIGSEGV) in reading "
                                  "CalculiX's results back, as planted, at File ")
    assert "(exit 139)" in done.stdout and crash.stack in done.stdout


@pytest.mark.bench
def test_a_bench_command_that_dumps_core_says_its_step_and_stack(tmp_path: Path) -> None:
    """With the bench's own commands' interpreter flags (`bench_command`): `-I`, which ignores
    `PYTHONFAULTHANDLER`, and `-X faulthandler`."""
    command = host.bench_command(["info", "a.step"])
    _crashes(tmp_path, command[1 : command.index("-c")], host.IMAGE)


@pytest.mark.bench
def test_a_script_that_dumps_core_says_its_step_and_stack(tmp_path: Path) -> None:
    """A script, run with no `-I`: faulthandler on by the setting its container has."""
    _crashes(tmp_path, [], host.IMAGE)


@pytest.mark.cae
def test_a_script_in_the_second_image_that_dumps_core_says_its_step_and_stack(
    tmp_path: Path,
) -> None:
    """The same in the second image, where `load` runs: its own Python, FreeCAD's."""
    _crashes(tmp_path, [], host.CAE_IMAGE)
