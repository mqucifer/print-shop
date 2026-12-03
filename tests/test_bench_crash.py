"""A command that dumps core in the bench's image says where (mqucifer/print-shop#488): a planted
fault in a step the bench said, with a second thread running, and the reply holds the step, the
innermost frame and each thread's stack.

Planted three ways: `ctypes.string_at(0)` in the main thread; a native thread, one with no
Python of its own as gmsh's or OCCT's workers, started at an address that faults; and
`os.abort()`. In the second image the fault comes after FreeCAD, OCCT, its FEM workbench with
the gmsh and CalculiX tools, SciPy and CHOLMOD are loaded, as any of them could put its own
handler over faulthandler's."""

from __future__ import annotations

from pathlib import Path

import pytest

from print_shop.bench import host

STEP = "reading CalculiX's results back, as planted"
#: A step said and a thread running, as `load`'s are, then `FAULT`, after `BEFORE`.
PLANTED = """\
import ctypes, os, sys, time
sys.path.insert(0, "/opt/bench")
from bench import progress
{before}
progress.watch(0.05)
time.sleep(0.3)
with progress.step({step!r}):
    {fault}
"""
IN_MAIN = "ctypes.string_at(0)"
#: A thread of the C library's own, started at an address that faults: no Python in it.
IN_NATIVE = ("ctypes.CDLL('libc.so.6').pthread_create(ctypes.byref(ctypes.c_ulong()), None, "
             "ctypes.c_void_p(8), None); time.sleep(30)")
ABORT = "os.abort()"
#: What `load` loads in its own process: FreeCAD first, then OCCT by `Part`, then its FEM
#: workbench, the gmsh tools that run gmsh and CalculiX's tools, a document of its own, and the
#: factor's SciPy and CHOLMOD. gmsh itself runs as a process of its own (`femmesh.gmshtools`).
CAE_LIBRARIES = """\
import FreeCAD, Part, Fem, ObjectsFem
from femmesh.gmshtools import GmshTools
from femtools import ccxtools
import scipy.sparse
from sksparse.cholmod import CholeskyFactor
FreeCAD.newDocument("planted")
"""


def _crashes(work: Path, args: list[str], image: str, fault: str = IN_MAIN,
             before: str = "") -> host.Crash:
    if host.image_id(image) is None:
        pytest.fail(f"{host.missing(image)} first")
    (work / "planted.py").write_text(PLANTED.format(before=before, step=STEP, fault=fault))
    said: list[str] = []
    done = host.run([*args, "planted.py"], work, python=True, image=image, trace=said)
    crash = host.crashed(done.returncode, done.stderr, said)
    assert crash is not None, done.stdout + done.stderr
    assert crash.step == STEP
    assert "planted.py" in crash.stack and "in beat" in crash.stack, "each thread's stack"
    assert len(crash.stack.encode()) <= host.STACK_MOST
    # The reply holds it all, beside its own exit.
    assert done.stdout.startswith(f"verdict: NO ANSWER: it dumped core ({crash.signal}) in "
                                  f"{STEP}, ")
    assert f"(exit {done.returncode})" in done.stdout and crash.stack in done.stdout
    return crash


def _in_main(crash: host.Crash) -> None:
    assert crash.exit == 139 and crash.signal == "SIGSEGV" and not crash.native
    assert crash.frame.endswith("in string_at"), crash.stack
    assert crash.stack.index("string_at") < crash.stack.index("in beat"), "the faulting one first"


@pytest.mark.bench
def test_a_bench_command_that_dumps_core_says_its_step_and_stack(tmp_path: Path) -> None:
    """With the bench's own commands' interpreter flags (`bench_command`): `-I`, which ignores
    `PYTHONFAULTHANDLER`, and `-X faulthandler`."""
    command = host.bench_command(["info", "a.step"])
    _in_main(_crashes(tmp_path, command[1 : command.index("-c")], host.IMAGE))


@pytest.mark.bench
def test_a_script_that_dumps_core_says_its_step_and_stack(tmp_path: Path) -> None:
    """A script, run with no `-I`: faulthandler on by the setting its container has."""
    _in_main(_crashes(tmp_path, [], host.IMAGE))


@pytest.mark.bench
def test_a_fault_in_a_native_thread_says_the_main_threads_frame(tmp_path: Path) -> None:
    """faulthandler names no thread as the one that faulted: the main thread's innermost frame
    is said, and that the fault was in a native thread (mqucifer/print-shop#488's review)."""
    crash = _crashes(tmp_path, [], host.IMAGE, fault=IN_NATIVE)
    assert crash.exit == 139 and crash.native
    assert crash.frame.endswith("in <module>") and "planted.py" in crash.frame, crash.stack
    assert crash.stack.index("in <module>") < crash.stack.index("in beat"), "the main one first"
    assert ", in a native thread, its main thread at File " in crash.said()


@pytest.mark.bench
def test_an_abort_run_here_is_sigabrts_with_its_stack(tmp_path: Path) -> None:
    """Run here, with no deadline, the command is still under `timeout`, never PID 1: as PID 1
    an abort ended as SIGTRAP's 133 (mqucifer/print-shop#488's review)."""
    crash = _crashes(tmp_path, [], host.IMAGE, fault=ABORT)
    assert crash.exit == 134 and crash.signal == "SIGABRT" and not crash.native
    assert crash.frame.endswith("in <module>") and "planted.py" in crash.frame, crash.stack


@pytest.mark.cae
def test_a_script_in_the_second_image_that_dumps_core_says_its_step_and_stack(
    tmp_path: Path,
) -> None:
    """The same in the second image, where `load` runs, with what it loads in its own process
    loaded first (`CAE_LIBRARIES`): none of them takes the fault from faulthandler."""
    _in_main(_crashes(tmp_path, [], host.CAE_IMAGE, before=CAE_LIBRARIES))
