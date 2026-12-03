"""Running the bench from the machine: the container's limits, and the disk they protect.

Docker's disk here is shared with LiteLLM's database, crew's workspaces and any running tick,
and it filled on 2026-11-01. So each image is of a stated size, and a build that would take
the disk under its floor refuses. Geometry code never has a network, a writable image or more
than two CPUs and 3 GiB. Standard library only: this runs outside the image.

There are two images (mqucifer/print-shop#142). `print-shop/bench` holds CadQuery and the
second-check libraries, and runs every command but two. `print-shop/cae` holds FreeCAD, gmsh and
CalculiX, and runs `fit-on`, `bend`, `load` (mqucifer/print-shop#156) and `optimise`, with BESO
(mqucifer/print-shop#286), under the same limits. The disk guard counts both: a build leaves room
for whichever of them isn't built yet.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import threading
import time
import uuid
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from pathlib import Path

# By its own name: `scripts/check_addresses.py` reads a dotted `.local` as an mDNS host.
from threading import local as per_thread
from typing import Any

IMAGE = "print-shop/bench:0.15"
BASE = (
    "python:3.12-slim-bookworm@sha256:"
    "6a0e06f5ba0b373d051aabd3fffb9b873f27f9a2a3a14bcbe37dee6f0e3bbc70"
)
CPUS = "2"
MEMORY = "3g"
PIDS = "512"
TMP_SIZE = "1g"
#: The disk limit, in GB: the image at its largest, and the free space never to go under.
IMAGE_LIMIT_GB = 4.0
FLOOR_GB = 5.0
#: The second image: FreeCAD 1.1.3, gmsh, CalculiX and Shapely (GEOS) from conda-forge, each
#: package by its name, version, build and MD5 in `cae-image/lock-*.txt`. To make the lists
#: again, in any micromamba container with a network: `micromamba create -p /tmp/x --platform
#: linux-aarch64 -c conda-forge --override-channels freecad=1.1.3 calculix=2.23 gmsh=4.15.2
#: --dry-run --json`, and from each `actions.LINK` entry in order, its `subdir`, `name`, `v` and
#: its `version`, `build`, the file type its `fn` ends in, and `md5`; `linux-64` for CI. Shapely
#: 2.2.0 and GEOS 3.14.1 were added to both by hand (mqucifer/print-shop#363); SciPy and
#: scikit-sparse, with SuiteSparse, by that solve with every line pinned (mqucifer/print-shop#409).
CAE_IMAGE = "print-shop/cae:0.4"
CAE_LIMIT_GB = 4.0
#: The commands that run in it. Every other runs in `IMAGE`.
CAE_COMMANDS = ("fit-on", "bend", "load", "optimise", "measure")
#: Each image by the name `build` takes: its tag, its limit and its Dockerfile's folder.
IMAGES = {
    "bench": (IMAGE, IMAGE_LIMIT_GB, "image"),
    "cae": (CAE_IMAGE, CAE_LIMIT_GB, "cae-image"),
}
#: The exit code of a process the kernel killed, as out-of-memory does.
KILLED = 137
#: The most one file may be, in bytes. /work is a folder on the Mac, with no quota of its own.
MAX_FILE = str(2 * 1024**3)
#: A command that runs longer than this has no answer, in seconds.
TIMEOUT = 600
#: Longer for a command that solves the part tens of times over: `optimise`, whose BESO
#: iterations each solve the whole part (mqucifer/print-shop#286).
TIMEOUTS = {"optimise": 3600}
#: And for `load` where it reads in two passes (mqucifer/print-shop#325): the whole, then each
#: part on its own and every bolt round its hole. A made-up table of 24 parts and 56 bolts takes
#: about 1,750 s, 1,047 s of it the bolts' own readings, as in one pass. With `--parts` it's
#: asked for, so given from the start. Otherwise `load` tries one pass first, under `TIMEOUT`,
#: and is offered this (`OFFER`); it takes it up as it starts two passes, where the whole met
#: the container's memory, or, for an assembly of more than one part, where the one pass
#: wouldn't end inside `TIMEOUT` (mqucifer/print-shop#331), by one line on its stderr (`TAKEN`),
#: and only then does the host wait for it. Any other `load` stops at `TIMEOUT`, as before. A
#: one pass that could go on to two passes says so first (`ABLE`), so that where the host stops
#: it at `TIMEOUT`, past what its clock foresaw, the reply names `--parts` (`past`).
TWO_PASSES = 3600
#: And its memory, for `load` that asks for two passes with `--parts` (mqucifer/print-shop#336):
#: a design run's whole table, 37 parts with 36 through joints and 4 latched dovetails, its
#: leading thousands of small round faces, was killed at `MEMORY` meshing pass 1's whole. Read
#: under 6g it held 3.32 GiB at the most meshing that whole with its sides curved, `load`'s own
#: process at 1.0 GiB of it, and 3.66 GiB meshing it again straight-sided, before the curved
#: try's mesh was let go first. Docker here has about 12.5 GB, and at most two design runs read
#: at once: two of these are 8 of it. Every other command, and a `load` without `--parts`,
#: keeps `MEMORY`, so what each proves of the 3 GiB stands.
TWO_PASSES_MEMORY = "4g"
#: And for `measure` (mqucifer/print-shop#478): one part's STEP read in FreeCAD, and a few points
#: measured on it, in seconds. A settings study asks it between its reads, outside the host's
#: budget for them, so a question isn't queued an hour behind a `load`: the least memory keeps
#: it from crowding them.
MEASURE_MEMORY = "1g"
OFFER = "BENCH_TIMEOUT_TWO_PASSES"
#: The commands offered the longer limit: `load` for two passes, `clearance` for a whole
#: assembly whose exact reads project past `TIMEOUT` (`bench/pace.py`, mqucifer/print-shop#354),
#: and `fit-on` for a long way whose readings do (mqucifer/print-shop#430).
OFFERED = ("load", "clearance", "fit-on")
TAKEN = "bench: two passes take the longer limit"
ABLE = "bench: two passes could read it"
#: What a command says on stderr as it goes (`progress.py`, mqucifer/print-shop#336): each step
#: as it begins, and the container's memory every few seconds. The host keeps the last of each,
#: and where the command is killed, says where it was and the most the container had held.
STEP_LINE = "bench: step"
MEMORY_LINE = "bench: memory"
#: And as it ends, where its read met the container's memory on the way to an answer that isn't
#: the whole read (`progress.say_met`, mqucifer/print-shop#380): kept with the others, for a
#: host with more memory to be offered it (`job.Met`). A command the kernel killed is said so
#: by the host, `MET_KILLED` in place of its seconds; one whose container held its limit as it was
#: stopped at its time limit, `MET_CAPPED` (mqucifer/print-shop#423).
MET_LINE = "bench: met"
MET_KILLED = "killed"
MET_CAPPED = "capped"
HERE = Path(__file__).resolve().parent
REPOSITORY = HERE.parent.parent.parent
#: The container's own mount of this package: read-only, so nothing in it can change the bench.
MOUNT = "/opt/bench/bench"
ENTRY = "import sys; sys.path.insert(0, '/opt/bench'); from bench.cli import main; sys.exit(main())"
#: The same in the second image, where FreeCAD's modules are beside its libraries.
CAE_PYTHON = "/opt/conda/bin/python"
#: FreeCAD, as it's first imported, puts a handler of its own on SIGSEGV over faulthandler's,
#: which ends the process with exit 1 and says nothing (mqucifer/print-shop#488's review). So
#: the second image's entries import it first, then turn faulthandler off, which puts back the
#: handlers it found, the defaults, and on again: a fault then says its stack and dumps core.
#: Its other modules, a document and the readings' libraries leave faulthandler's in place. Not
#: only at import: FreeCAD puts a handler of its own round each 2D offset, `makeOffset2D`, too,
#: and puts faulthandler's back after, but a fault it catches there leaves SIGSEGV blocked, so
#: the next would end the process with no stack. `as_printed._offset_2d`, the bench's only such
#: call, unblocks it after one and doesn't ask OCCT's 2D offset again (mqucifer/print-shop#490).
CAE_PATH = "sys.path.append('/opt/conda/lib'); "
CAE_FAULTS = ("import FreeCAD, faulthandler; faulthandler.disable(); "
              "faulthandler.enable(all_threads=True); ")
CAE_ENTRY = "import sys; " + CAE_PATH + CAE_FAULTS + ENTRY
GB = 1_000_000_000
#: Python's faulthandler, on for every bench command on every host (mqucifer/print-shop#488): a
#: process that dumps core says each thread's Python stack on its stderr first. `-I` ignores
#: every `PYTHON*` setting, so the bench's own commands and helpers ask for it by `-X`; anything
#: else run with Python in its container, as a script, has it by `FAULTS_ENV`.
FAULTS = ("-X", "faulthandler")
FAULTS_ENV = "PYTHONFAULTHANDLER"
#: The signals faulthandler says a stack for, by the exit a process they end gives, 128 and the
#: signal's number, as Docker and `timeout` give it.
CRASHES = {132: "SIGILL", 134: "SIGABRT", 135: "SIGBUS", 136: "SIGFPE", 139: "SIGSEGV"}
#: The most of a crash's stack its reply and record keep, in bytes.
STACK_MOST = 4096


def _text(argv: list[str], timeout: int = 120) -> str:
    done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    if done.returncode:
        raise RuntimeError(f"{argv[0]} {argv[1]} failed: {done.stderr.strip()[:400]}")
    return done.stdout


def image_id(image: str = IMAGE) -> str | None:
    try:
        return _text(["docker", "image", "inspect", "--format", "{{.Id}}", image]).strip()
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        return None


def image_gb(image: str = IMAGE) -> float:
    return int(_text(["docker", "image", "inspect", "--format", "{{.Size}}", image])) / GB


def free_gb() -> float:
    """Free space on Docker's disk, as a container sees it."""
    out = _text(["docker", "run", "--rm", "--network", "none", BASE, "df", "-B1", "/"])
    return int(out.splitlines()[-1].split()[3]) / GB


def code_version() -> str:
    """The commit the bench code is at, and whether it's been changed since."""
    try:
        commit = _text(["git", "-C", str(HERE), "rev-parse", "--short", "HEAD"]).strip()
        changed = _text(["git", "-C", str(HERE), "status", "--porcelain", "--", "."]).strip()
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        return "unknown"
    return f"{commit}+changes" if changed else commit


def command_word(args: list[str]) -> str | None:
    """The command a bench call names, past `--out DIR`."""
    words = iter(args)
    for word in words:
        if word == "--out":
            next(words, None)
        elif not word.startswith("--out="):
            return word
    return None


def image_for(args: list[str]) -> str:
    """The image a bench command runs in: the second for `CAE_COMMANDS`, by the command's
    own word, which follows the bench's `--out DIR` where that's given."""
    return CAE_IMAGE if command_word(args) in CAE_COMMANDS else IMAGE


def container(
    work: Path,
    command: list[str],
    name: str,
    workdir: str = "/work",
    image: str = IMAGE,
    env: dict[str, str] | None = None,
    memory: str | None = None,
    docker: tuple[str, ...] = ("docker",),
    mounts: tuple[str, str] | None = None,
    cpuset: str | None = None,
    labels: dict[str, str] | None = None,
    by_id: bool = False,
    deadline: int | None = None,
    pull: bool = True,
) -> list[str]:
    """The `docker run` for a command over a working directory, in either image under the same
    limits, but for the memory a command may be given (`memory_for`). It holds no secret. `env`
    is more of its environment, none of it a secret either.

    On another host (`remote`, mqucifer/print-shop#373) it's the same run, by that host's
    `docker` (`docker -H ssh://HOST`): `mounts` are what /work and the bench's code are there,
    in place of `work` and this checkout's package, and `cpuset` the cores it's pinned to. It
    runs the image `by_id`, the ID checked here, never a tag that may since have moved; it's
    `labels`ed with its memory, so any process can count it without inspecting it; and a
    `deadline` kills it inside its container (`timeout`), whatever became of this host. Every
    command runs under `timeout`, with no limit where no `deadline` is given, so it's never PID 1
    (mqucifer/print-shop#488's review). Where
    not `pull`, Docker never fetches an image it hasn't (`--pull never`)."""
    memory = MEMORY if memory is None else memory
    found_id = image_id(image)
    if by_id and found_id is None:
        raise RuntimeError(missing(image))
    run_as = found_id if by_id and found_id is not None else image
    # Always under `timeout`, a `deadline` or none (0, which never stops it): so the command is
    # never PID 1, which the kernel spares every signal it has no handler of its own for. As
    # PID 1, an abort faulthandler had re-raised came to nothing, and the process went on to end
    # as SIGTRAP's 133, where the same abort under `timeout` is SIGABRT's 134 with its stack
    # (mqucifer/print-shop#488's review). The same wrapper on every host, in both images.
    command = ["timeout", "-s", "KILL", str(0 if deadline is None else deadline), *command]
    marked = [word for key, value in (labels or {}).items()
              for word in ("--label", f"{key}={value}")]
    user = f"{os.getuid()}:{os.getgid()}"
    more = [word for key, value in (env or {}).items() for word in ("-e", f"{key}={value}")]
    work_from, code_from = mounts or (str(work.resolve()), str(HERE))
    pinned = ["--cpuset-cpus", cpuset] if cpuset else []
    return [
        *docker,
        "run",
        *([] if pull else ["--pull", "never"]),
        "--rm",
        "--name",
        name,
        *marked,
        "--network",
        "none",
        "--cpus",
        CPUS,
        *pinned,
        "--memory",
        memory,
        "--memory-swap",
        memory,
        "--pids-limit",
        PIDS,
        "--read-only",
        "--tmpfs",
        f"/tmp:rw,size={TMP_SIZE},mode=1777",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        # A script that prints without end mustn't fill Docker's disk through its log: what's
        # attached still reads the output.
        "--log-driver",
        "none",
        "--ulimit",
        f"fsize={MAX_FILE}",
        "--user",
        user,
        "-e",
        "HOME=/tmp",
        # What a script printed before it was stopped is what says where it had got to.
        "-e",
        "PYTHONUNBUFFERED=1",
        # And where it dumped core, its Python stack (`FAULTS`, mqucifer/print-shop#488).
        "-e",
        f"{FAULTS_ENV}=1",
        "-e",
        f"BENCH_IMAGE={image}",
        "-e",
        f"BENCH_IMAGE_ID={found_id or 'unknown'}",
        "-e",
        f"BENCH_CODE={code_version()}",
        *more,
        "-v",
        f"{work_from}:/work",
        "-v",
        f"{code_from}:{MOUNT}:ro",
        "-w",
        workdir,
        run_as,
        *command,
    ]


def bench_command(args: list[str]) -> list[str]:
    """A bench command as its container runs it (`image_for` says which image that is). `-I` so
    nothing in /work can shadow an import; faulthandler on (`FAULTS`)."""
    if image_for(args) == CAE_IMAGE:
        return [CAE_PYTHON, "-I", *FAULTS, "-c", CAE_ENTRY, *args]
    return ["python", "-I", *FAULTS, "-c", ENTRY, *args]


def missing(image: str) -> str:
    """What to say when an image isn't built."""
    name = next(n for n, (tag, _, _) in IMAGES.items() if tag == image)
    return f"no image {image}: run `scripts/bench.py build{'' if name == 'bench' else ' ' + name}`"


#: The helpers that run in the second image: `arm` reads a part's shape with FreeCAD
#: (mqucifer/print-shop#150).
CAE_HELPERS = ("arm",)


def helper_image(module: str) -> str:
    """The image one of the bench's helpers runs in."""
    return CAE_IMAGE if module in CAE_HELPERS else IMAGE


def helper(module: str, args: list[str]) -> list[str]:
    """One of the bench package's own modules as the container runs it, `-I` too, so nothing a
    run left in /work can stand in for it."""
    entry = f"import sys; sys.path.insert(0, '/opt/bench'); from bench.{module} import main; main()"
    if module in CAE_HELPERS:
        # FreeCAD's modules are beside its libraries there, as for `CAE_ENTRY`.
        entry = entry.replace("import sys; ", "import sys; " + CAE_PATH + CAE_FAULTS, 1)
        return [CAE_PYTHON, "-I", *FAULTS, "-c", entry, *args]
    return ["python", "-I", *FAULTS, "-c", entry, *args]


def timeout_for(args: list[str], folder: Path | None = None) -> int:
    """How long a bench command may run: `TIMEOUT`, or its own in `TIMEOUTS`, or `TWO_PASSES`
    for a `load` that asks for two passes with `--parts`, or that reads a part as printed, its
    assembly in `folder` (`reads_printed`): refined where in doubt, including any read in coarse
    elements, at up to 24 places, it's given the hour (the Sponsor's decision on
    mqucifer/print-shop#363), its memory `load`'s own."""
    if asks_two_passes(args) or reads_printed(args, folder):
        return TWO_PASSES
    return TIMEOUTS.get(command_word(args) or "", TIMEOUT)


def reads_printed_through(args: list[str], folder: Path | None) -> bool:
    """Whether a bench command is a `load` that reads a part as printed (`reads_printed`) in an
    assembly with a `through` joint: given `TWO_PASSES`' limit from the start, its memory
    `load`'s own (mqucifer/print-shop#363). Judging each bolted joint, its bolts' ways and
    their readings, is the most of such a read's time, as it is of a solid read of it; with
    the direct solve and its correction a part read as printed needs, a real tile of a few
    bolts read in one pass ran past `TIMEOUT`."""
    if not reads_printed(args, folder) or folder is None:
        return False
    data = _assembly(args, folder)
    joints = data.get("joints", []) if isinstance(data, dict) else []
    return any(isinstance(j, dict) and j.get("kind") == "through" for j in joints)


def _assembly(args: list[str], folder: Path) -> Any:
    word = command_word(args) or ""
    file = next((a for a in args[args.index(word) + 1 :] if a.endswith(".json")), None)
    if file is None:
        return None
    try:
        return json.loads((Path(folder) / file).read_text())
    except (OSError, ValueError):
        return None


def reads_printed(args: list[str], folder: Path | None) -> bool:
    """Whether a bench command is a `load` of an assembly file in `folder` that gives a part a
    `print`, read as printed (mqucifer/print-shop#363): its skin as wedges on its faces, at
    `load`'s own mesh, memory and time."""
    word = command_word(args)
    if word != "load" or folder is None:
        return False
    file = next((a for a in args[args.index(word) + 1 :] if a.endswith(".json")), None)
    if file is None:
        return False
    try:
        data = json.loads((Path(folder) / file).read_text())
    except (OSError, ValueError):
        return False
    parts = data.get("parts", []) if isinstance(data, dict) else []
    return any(isinstance(p, dict) and p.get("print") for p in parts)


def asks_two_passes(args: list[str]) -> bool:
    """Whether a bench command is a `load` that asks for two passes with `--parts`."""
    word = command_word(args)
    return word == "load" and "--parts" in args[args.index(word) + 1 :]


def memory_for(args: list[str]) -> str:
    """The memory a bench command runs in: `TWO_PASSES_MEMORY` for a `load` that asks for two
    passes with `--parts`, `MEASURE_MEMORY` for `measure`, and `MEMORY` for every other."""
    if command_word(args) == "measure":
        return MEASURE_MEMORY
    return TWO_PASSES_MEMORY if asks_two_passes(args) else MEMORY


def offered(args: list[str], folder: Path | None = None) -> int | None:
    """The longer limit a bench command may take up as it runs, or None: `TWO_PASSES` for a
    `load` that may come to two passes, a `clearance` whose exact reads may run past `TIMEOUT`,
    or a `fit-on` whose readings may, where it isn't already given it."""
    if command_word(args) in OFFERED and timeout_for(args, folder) < TWO_PASSES:
        return TWO_PASSES
    return None


def run(
    args: list[str],
    work: Path,
    timeout: int | None = None,
    python: bool = False,
    image: str | None = None,
    trace: list[str] | None = None,
    name: str | None = None,
    docker: tuple[str, ...] = ("docker",),
    mounts: tuple[str, str] | None = None,
    cpuset: str | None = None,
    more_env: dict[str, str] | None = None,
    labels: dict[str, str] | None = None,
    by_id: bool = False,
    margin: int | None = None,
    pull: bool = True,
    memory: str | None = None,
    longer: int | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a bench command, or a script with `python=True`, in a container over `work`. A command
    runs in its own image; a script in the first, or in `image`, where `CAE_IMAGE`'s Python has
    FreeCAD's modules on its path. A `timeout` given is the limit, and nothing is offered past
    it; otherwise a command has its own (`timeout_for`), and `load` may take up a longer one
    (`offered`). What it says as it goes (`STEP_LINE`, `MEMORY_LINE`) isn't passed on, but put
    in `trace` where one's given. Its container is `name`, or a new one's: a caller that names it
    can stop it (`job.stop_here`). `docker`, `mounts` and `cpuset` run it on another host, as
    `container` says; `more_env` is more of its environment there, as the host's name, and
    `labels` and `by_id` as `container` says. A `margin` gives it a deadline of its own, in its
    container: that many seconds past the longest it may run. `memory` is its container's
    memory, where it's given more than its own (`memory_for`): a `load` offered a host with more
    (mqucifer/print-shop#380). `longer` is the longer limit it's offered where `timeout` is
    given, as a design round gives a `load` its own limit and offers it the hour. One that dumps
    core keeps its own exit, and its reply says where (`crashed`, mqucifer/print-shop#488)."""
    name = name or f"print-bench-{uuid.uuid4().hex[:12]}"
    if timeout is None:
        timeout = TIMEOUT if python else timeout_for(args, work)
        longer = None if python else offered(args, work)
    if python and image == CAE_IMAGE:
        start = "import sys, runpy; " + CAE_PATH + CAE_FAULTS + "del sys.argv[0]; "
        start += "runpy.run_path(sys.argv[0], run_name='__main__')"
        command = [CAE_PYTHON, "-c", start, *args]
    else:
        command = ["python", *args] if python else bench_command(args)
    # The command's own limit, so a command that can see it coming stops before it and says
    # where it got to (`load` in two passes, mqucifer/print-shop#301); and the longer one it may
    # take up (mqucifer/print-shop#325).
    env = {"BENCH_TIMEOUT": str(timeout), **(more_env or {})}
    if longer is not None:
        env[OFFER] = str(longer)
    memory = memory or (MEMORY if python else memory_for(args))
    argv = container(
        work,
        command,
        name,
        image=image or (IMAGE if python else image_for(args)),
        env=env,
        memory=memory,
        docker=docker,
        mounts=mounts,
        cpuset=cpuset,
        labels=labels,
        by_id=by_id,
        deadline=None if margin is None else max(timeout, longer or 0) + margin,
        pull=pull,
    )
    began = time.monotonic()
    done, limit, could = _waited(argv, timeout, longer)
    if done is None:
        # Bounded: a host that stopped answering mustn't hold the study here for ever.
        stopping(name)
        with contextlib.suppress(subprocess.TimeoutExpired):
            subprocess.run([*docker, "kill", name], capture_output=True, check=False,
                           timeout=KILL_TIMEOUT)
        stopped = list(STOPPED_SAID)
        if trace is not None:
            trace.extend(stopped)
            if not any(line.startswith(MET_LINE + " ") for line in stopped) and capped(
                    stopped, memory):
                # Its memory held at its container's limit as it ran out of time, as a solve
                # that slows at the cap: met on the way, so it's offered more
                # (mqucifer/print-shop#423).
                trace.append(capped_met(stopped, memory))
        return subprocess.CompletedProcess(argv, 2, past(limit, could, stopped), "")
    err, said = progress_lines(done.stderr)
    if trace is not None:
        trace.extend(said)
    if done.returncode == KILLED:
        # A process that's killed takes its buffered output with it, so this may be all there is.
        ours = stopped_by_us(name)
        if trace is not None and ((capped(said, memory) and not ours)
                                  or oom_killed(docker, name, time.monotonic() - began)):
            # Met only where Docker says the kernel stopped a process of its own for memory, or,
            # where this process didn't kill it, the container's own count last said it held its
            # limit (mqucifer/print-shop#423): a kill of this process's own, as a stopped
            # study's, is no memory met (mqucifer/print-shop#380).
            trace.append(killed_met(said, memory))
        return subprocess.CompletedProcess(argv, 2, done.stdout + killed(said, memory), err)
    crash = crashed(done.returncode, err, said)
    if crash is not None:
        # It dumped core: its reply says where, beside its own exit (mqucifer/print-shop#488).
        return subprocess.CompletedProcess(argv, done.returncode, done.stdout + crash.reply(), err)
    return subprocess.CompletedProcess(argv, done.returncode, done.stdout, err)


def progress_lines(stderr: str) -> tuple[str, list[str]]:
    """A command's stderr, less what it said as it went (`STEP_LINE`, `MEMORY_LINE`); and those
    lines."""
    kept, said = [], []
    for line in stderr.splitlines(keepends=True):
        if line.startswith((STEP_LINE + " ", MEMORY_LINE + " ", MET_LINE + " ")):
            said.append(line.rstrip("\n"))
        else:
            kept.append(line)
    return "".join(kept), said


#: How far before a command began, and after it ended, Docker's events are asked for its `oom`,
#: by the daemon's own clock, in s: a late event is still read, and another host's clock is
#: never compared with this one's (mqucifer/print-shop#380).
OOM_BEFORE, OOM_AFTER = 60, 5


def daemon_time(docker: tuple[str, ...]) -> float | None:
    """The time by Docker's daemon, in s since the epoch (`docker info`'s `SystemTime`), or
    None where it doesn't say."""
    import datetime

    try:
        done = subprocess.run([*docker, "info", "--format", "{{.SystemTime}}"],
                              capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    text = done.stdout.strip()
    if done.returncode or not text:
        return None
    # RFC 3339 with up to nine figures of a second: Python reads six.
    head, dot, rest = text.partition(".")
    if dot:
        figures = "".join(c for c in rest if c.isdigit())
        zone = rest[len(figures):]
        text = f"{head}.{figures[:6]}{zone}"
    try:
        return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def oom_killed(docker: tuple[str, ...], name: str, ran_s: float) -> bool:
    """Whether Docker said the kernel stopped a process in the container `name`, this process's
    own, for memory while it ran, `ran_s` s up to now: its `oom` event, asked of that container
    alone and matched by its whole name, so neither a kill of any other kind, as `docker
    kill`'s, nor a helper's of the same prefix is taken for its memory. The window is the
    daemon's own clock's, from `OOM_BEFORE` s before it began to `OOM_AFTER` s past now, so a
    late event is read and no two hosts' clocks are compared (mqucifer/print-shop#380). It
    can't be inspected instead: it's removed as it ends (`--rm`). False where Docker doesn't
    say."""
    now = daemon_time(docker)
    if now is None:
        return False
    try:
        done = subprocess.run(
            [*docker, "events", "--since", str(int(now - ran_s - OOM_BEFORE)), "--until",
             str(int(now + OOM_AFTER)), "--filter", f"container={name}", "--filter",
             "event=oom", "--format", "{{.Action}} {{.Actor.Attributes.name}}"],
            capture_output=True, text=True, timeout=60 + OOM_AFTER, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0 and f"oom {name}" in done.stdout.splitlines()


def killed_met(said: list[str], memory: str) -> str:
    """The `MET_LINE` the host says of a command the kernel killed, most likely at its memory
    (`killed`): its limit, the most it held when it last said, and the step it was in."""
    from .budget import megabytes

    counts = [line[len(MEMORY_LINE) + 1 :].split() for line in said
              if line.startswith(MEMORY_LINE + " ")]
    found = dict(f.split("=", 1) for f in (counts[-1][1:] if counts else []) if "=" in f)
    peak = found.get("peak", "-")
    steps = [line[len(STEP_LINE) + 1 :].split(" ", 1) for line in said
             if line.startswith(STEP_LINE + " ")]
    at = steps[-1][1] if steps and len(steps[-1]) == 2 else "where it last said"
    return (f"{MET_LINE} {MET_KILLED} limit={megabytes(memory) * 1024**2} "
            f"peak={peak if peak.isdigit() else '-'} need=- room=- at {at}")


#: The containers this process killed, by name (`stopping`): a kill of its own is never memory
#: met, however much the container held (mqucifer/print-shop#423).
_STOPPED: set[str] = set()
_STOPPED_LOCK = threading.Lock()


def stopping(name: str) -> None:
    """Say that this process is about to kill the container `name`, as a stopped study does."""
    with _STOPPED_LOCK:
        _STOPPED.add(name)


def stopped_by_us(name: str) -> bool:
    """Whether this process killed the container `name` (`stopping`)."""
    with _STOPPED_LOCK:
        return name in _STOPPED


#: The share of its container's limit at which the most a container held, as its command last
#: said it (`MEMORY_LINE`'s `peak`), is its limit met (mqucifer/print-shop#423): the kernel holds
#: a cgroup at its `memory.max`, reclaiming its files' pages to keep it there, so a container that
#: needs more sits just under it. A read killed with no `oom` event from Docker, or stopped at its
#: time limit while it held this, met its memory as surely as one that said so. `memory.peak` counts
#: the cgroup's files' pages and /tmp too, so a read that wrote a lot and was slow for another
#: reason may be offered more once, needlessly: one offer, its first answer standing.
CAPPED = 0.95


def _peak(said: list[str]) -> int | None:
    """The most the container held, in bytes, as its command last said, or None."""
    counts = [line[len(MEMORY_LINE) + 1 :].split() for line in said
              if line.startswith(MEMORY_LINE + " ")]
    found = dict(f.split("=", 1) for f in (counts[-1][1:] if counts else []) if "=" in f)
    peak = found.get("peak", "-")
    return int(peak) if peak.isdigit() else None


def capped(said: list[str], memory: str) -> bool:
    """Whether the most a command's container held, as it last said, reached `CAPPED` of its
    limit, `memory` (mqucifer/print-shop#423)."""
    from .budget import megabytes

    peak = _peak(said)
    return peak is not None and peak >= CAPPED * megabytes(memory) * 2**20


def capped_met(said: list[str], memory: str) -> str:
    """The `MET_LINE` the host says, as met on the way (`final=0`), of a command stopped at its
    time limit while its container held its limit (`capped`): its limit, that peak, and the step
    it was in (mqucifer/print-shop#423)."""
    from .budget import megabytes

    steps = [line[len(STEP_LINE) + 1 :].split(" ", 1) for line in said
             if line.startswith(STEP_LINE + " ")]
    at = steps[-1][1] if steps and len(steps[-1]) == 2 else "where it last said"
    return (f"{MET_LINE} {MET_CAPPED} limit={megabytes(memory) * 1024**2} "
            f"peak={_peak(said) or '-'} "
            f"need=- room=- final=0 at {at}")


def _gib(count: str) -> str:
    return f"{int(count) / 2**30:.2f} GiB" if count.isdigit() else "unknown"


def killed(said: list[str], memory: str | None = None) -> str:
    """The verdict of a command the kernel killed: where it had said it was, the step it was in
    and when, and the most the container had held when it last said (mqucifer/print-shop#336).
    A command that says nothing as it goes is said to be killed, as before. `memory` is the
    limit it ran under, `MEMORY` unless said."""
    memory = MEMORY if memory is None else memory
    message = f"verdict: NO ANSWER: it was killed, most likely at the {memory} memory limit"
    message += _where(said)
    counts = [
        line[len(MEMORY_LINE) + 1 :].split() for line in said if line.startswith(MEMORY_LINE)
    ]
    if counts:
        seconds, *fields = counts[-1]
        found = dict(f.split("=", 1) for f in fields if "=" in f)
        message += (
            f". The container's memory: at most {_gib(found.get('peak', '-'))} of its "
            f"{memory} by {seconds} s in, when it last said, {_gib(found.get('current', '-'))} "
            f"then, {_gib(found.get('shmem', '-'))} of it files in /tmp"
        )
    return message + "\n"


def _where(said: list[str]) -> str:
    """Where a command said it was last, as ". Where it was: ..., from S s in", or nothing."""
    steps = [
        line[len(STEP_LINE) + 1 :].split(" ", 1) for line in said if line.startswith(STEP_LINE)
    ]
    if not steps or len(steps[-1]) != 2:
        return ""
    seconds, what = steps[-1]
    return f". Where it was: {what}, from {seconds} s in"


@dataclass(frozen=True)
class Crash:
    """A command that dumped core (mqucifer/print-shop#488): its own `exit` and the `signal` that
    ended it, the last `step` it said it was in (`STEP_LINE`), the innermost `frame` of the
    thread that faulted, as faulthandler said it, and each thread's Python stack, that one's
    first, at most `STACK_MOST` bytes. "" where unsaid. Where it faulted in a `native` thread,
    one with no Python of its own, as gmsh's or OCCT's workers, faulthandler names no thread as
    the one that faulted: `frame` is then the main thread's innermost, and its stack first."""

    exit: int
    signal: str
    step: str
    frame: str
    stack: str
    native: bool = False

    def said(self) -> str:
        """Where it died, in words: `it dumped core (SIGSEGV) in reading CalculiX's results
        back, at File "...", line 120 in read_frd_result`; or, in a native thread, `..., in a
        native thread, its main thread at File ...`."""
        where = ("" if not self.step else f" {self.step}" if self.step.startswith("between steps")
                 else f" in {self.step}")
        if self.native:
            at = (", in a native thread, its main thread at " + self.frame if self.frame
                  else ", in a native thread, with no Python frame said")
        else:
            at = f", at {self.frame}" if self.frame else ", with no Python stack said"
        return f"it dumped core ({self.signal}){where}{at}"

    def reply(self) -> str:
        """Its verdict, as a reply's lines, and its stack after."""
        text = f"verdict: NO ANSWER: {self.said()} (exit {self.exit})\n"
        if self.stack:
            text += f"Its Python stack at the fault, each thread's:\n{self.stack}\n"
        return text

    def plain(self) -> dict[str, object]:
        return asdict(self)


#: Where faulthandler begins a thread's stack: `Current thread 0x... (most recent call first):`,
#: `Thread 0x...` for each other, or `Stack` where it says only one.
_THREAD = re.compile(r"^(Current thread|Thread|Stack)\b.*\(most recent call first\):\s*$")


def crashed(code: int, stderr: str, said: list[str]) -> Crash | None:
    """A command's crash, where its exit is a signal's that faulthandler says a stack for
    (`CRASHES`), or None: its stack read from its `stderr`, its step from what it `said` as it
    went (`STEP_LINE`)."""
    signal = CRASHES.get(code)
    if signal is None:
        return None
    steps = [line[len(STEP_LINE) + 1 :].split(" ", 1) for line in said
             if line.startswith(STEP_LINE + " ")]
    step = steps[-1][1] if steps and len(steps[-1]) == 2 else ""
    stack, frame, native = fault_stack(stderr)
    return Crash(code, signal, step, frame, stack, native)


def fault_stack(stderr: str) -> tuple[str, str, bool]:
    """faulthandler's dump in a command's stderr, the innermost frame of the thread that faulted,
    and whether that was a native thread; "" and False where there's none. The dump is its first
    line (`Fatal Python error: ...`) and each thread's stack, the faulting thread's first, cut at
    `STACK_MOST` bytes; the list of extension modules after is left out. A fault in a native
    thread, one with no Python of its own, names none `Current thread`: the main thread's, whose
    outermost frame is a `<module>`'s (or, where none is, the last listed, the oldest), is put
    first, and its innermost frame said in its place."""
    lines = stderr.splitlines()
    start = next((k for k, line in enumerate(lines) if line.startswith("Fatal Python error:")),
                 None)
    if start is None:
        return "", "", False
    head = [lines[start]]
    blocks: list[list[str]] = []
    for line in lines[start + 1 :]:
        if _THREAD.match(line):
            blocks.append([line])
        elif line.startswith(" ") and blocks:
            blocks[-1].append(line)
        elif line.startswith(("Extension modules:", "timeout:")) and blocks:
            break
        elif line.strip() and not blocks:
            head.append(line)
    faulted = [b for b in blocks if b[0].startswith(("Current thread", "Stack"))]
    native = bool(blocks) and not faulted
    if native:
        main = next((b for b in blocks if len(b) > 1 and b[-1].rstrip().endswith("in <module>")),
                    blocks[-1])
        faulted = [main]
    rest = [b for b in blocks if b not in faulted]
    frame = next((line.strip() for b in faulted for line in b[1:]
                  if line.strip().startswith("File ")), "")
    text = "\n\n".join("\n".join(part) for part in [head, *faulted, *rest])
    data = text.encode()
    if len(data) > STACK_MOST:
        cut = f"\n… cut at {STACK_MOST} bytes"
        text = data[: STACK_MOST - len(cut.encode())].decode(errors="ignore") + cut
    return text, frame, native


#: How a command stopped at its limit replies (`past`).
RAN_PAST = "verdict: NO ANSWER: it ran past the"


def past(limit: int, could: bool, said: list[str] | None = None) -> str:
    """The verdict of a command stopped at its limit; and where it was a `load`'s one pass, of
    an assembly two passes could read (`ABLE`), and they weren't started, what would read it
    (mqucifer/print-shop#331)."""
    message = f"verdict: NO ANSWER: it ran past the {limit} s limit and was stopped"
    if could:
        message += (
            ", in one pass. Two passes may read this assembly, and are given the hour, "
            f"{TWO_PASSES} s: run it again with --parts, which asks for them from the start"
        )
    # Where it was when it was stopped, where it says as it goes: `clearance` how many pairs it
    # reads exactly and how many it had read (mqucifer/print-shop#354).
    return message + _where(said or []) + "\n"


#: How long a `docker kill` of a command past its limit may take, in s.
KILL_TIMEOUT = 60
#: How often the host looks whether a command has ended, or taken up its longer limit, in s.
POLL = 0.5


def _waited(
    argv: list[str], timeout: int, longer: int | None
) -> tuple[subprocess.CompletedProcess[str] | None, int, bool]:
    """Run `argv` to its end, or None where it ran past its limit; the limit it ran under:
    `timeout`, or `longer` from when the command's stderr says it took it up (`TAKEN`); and,
    where it was stopped, whether that was in a one pass that said two passes could read it
    (`ABLE`): under `timeout`, as the host read it at the moment it stopped it, whatever the
    command says while it's being stopped. Those lines are the host's, and aren't passed on."""
    STOPPED_SAID.clear()
    if longer is None:
        try:
            done = subprocess.run(
                argv, capture_output=True, text=True, timeout=timeout, check=False
            )
        except subprocess.TimeoutExpired as stopped:
            partial = stopped.stderr or ""
            if isinstance(partial, bytes):
                partial = partial.decode("utf-8", errors="replace")
            STOPPED_SAID.extend(progress_lines(partial)[1])
            return None, timeout, False
        return done, timeout, False
    began = time.monotonic()
    process = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    out: list[str] = []
    err: list[str] = []
    taken = threading.Event()
    able = threading.Event()

    def read_out() -> None:
        assert process.stdout is not None
        out.extend(process.stdout)

    def read_err() -> None:
        assert process.stderr is not None
        for line in process.stderr:
            if line.rstrip("\n") == TAKEN:
                taken.set()
            elif line.rstrip("\n") == ABLE:
                able.set()
            else:
                err.append(line)

    readers = [threading.Thread(target=f, daemon=True) for f in (read_out, read_err)]
    for reader in readers:
        reader.start()
    code: int | None = None
    could = False
    while code is None:
        limit = longer if taken.is_set() else timeout
        left = limit - (time.monotonic() - began)
        if left <= 0:
            # Read as it's stopped: a line that lands while it's being stopped changes nothing.
            could = able.is_set() and limit == timeout
            process.kill()
            process.wait()
            break
        try:
            code = process.wait(timeout=min(left, POLL))
        except subprocess.TimeoutExpired:
            continue
    for reader in readers:
        reader.join(timeout=30)
    for pipe in (process.stdout, process.stderr):
        if pipe is not None:
            pipe.close()
    if code is None:
        STOPPED_SAID.extend(progress_lines("".join(err))[1])
        return None, limit, could
    return subprocess.CompletedProcess(argv, code, "".join(out), "".join(err)), limit, False


class _Said(per_thread):
    """A list of lines of each thread's own: a study reads several commands at once, each on a
    thread of its own, and one's start never clears what another stopped had said
    (mqucifer/print-shop#423)."""

    def __init__(self) -> None:
        self.lines: list[str] = []

    def clear(self) -> None:
        self.lines.clear()

    def extend(self, lines: list[str]) -> None:
        self.lines.extend(lines)

    def __iter__(self) -> Iterator[str]:
        return iter(list(self.lines))

    def __len__(self) -> int:
        return len(self.lines)

    def __repr__(self) -> str:
        return repr(self.lines)


#: What the last command `_waited` stopped at its limit on this thread had said as it went
#: (`STEP_LINE`, `MEMORY_LINE`), so its reply can say where it was (mqucifer/print-shop#354).
STOPPED_SAID = _Said()


def others(image: str) -> list[str]:
    """Other tags of an image's repository on this machine: each is disk a build left behind."""
    name = image.rpartition(":")[0]
    try:
        out = _text(["docker", "image", "ls", "--format", "{{.Repository}}:{{.Tag}}", name])
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        return []
    return sorted(t for t in out.split() if t != image and not t.endswith(":<none>"))


def build(which: str = "bench") -> int:
    """Build one image, unless the disk would fall under its floor with it and with whichever
    other image isn't built yet. Prints what it found."""
    if which not in IMAGES:
        print(f"no image called {which}: they're {', '.join(IMAGES)}")
        return 3
    image, limit, folder = IMAGES[which]
    free = free_gb()
    print(f"free on Docker's disk: {free:.1f} GB; floor {FLOOR_GB} GB; {image}'s limit {limit} GB")
    # Room for every image that isn't here yet: this one, and the other if it's still to build.
    absent = {tag: most for tag, most, _ in IMAGES.values() if image_id(tag) is None}
    if image in absent and free - sum(absent.values()) < FLOOR_GB:
        room = " and ".join(f"{tag} ({most} GB)" for tag, most in absent.items())
        print(
            f"refused: {room} could leave {free - sum(absent.values()):.1f} GB. "
            "Nothing was built."
        )
        return 1
    before = image_id(image)
    done = subprocess.run(
        ["docker", "build", "--memory", MEMORY, "-t", image, str(HERE / folder)], check=False
    )
    if done.returncode:
        print(f"the build failed: {done.returncode}")
        return done.returncode
    if before is not None and image_id(image) != before:
        # The image this build replaced has no tag now, and still holds its disk: a rebuild of
        # the second image left 3.2 GB behind that way. Docker refuses if another tag has it.
        subprocess.run(["docker", "image", "rm", before], capture_output=True, check=False)
        print(f"removed the {image} this replaced, {before[:19]}")
    return check()


def check() -> int:
    """Each image that's built, and the disk, against their limits."""
    built = {tag: (image_id(tag), most) for tag, most, _ in IMAGES.values()}
    if built[IMAGE][0] is None:
        print(missing(IMAGE))
        return 1
    free = free_gb()
    over = free < FLOOR_GB
    for tag, (found, most) in built.items():
        if found is None:
            print(f"{missing(tag)}, for {' and '.join(CAE_COMMANDS)}")
            continue
        size = image_gb(tag)
        print(f"image {tag} {found[:19]}: {size:.2f} GB (limit {most})")
        over = over or size > most
        left = others(tag) if tag == CAE_IMAGE else []
        if left:
            print(f"  other tags of it are here: {', '.join(left)}. `docker image rm` each")
    print(f"free {free:.1f} GB (floor {FLOOR_GB})")
    if over:
        print("over the limit: an image is over its limit, or the disk is under its floor")
        return 1
    print("within the limits")
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["build"]:
        return build(*argv[1:2])
    if argv[:1] == ["check"]:
        return check()
    if argv[:1] in (["hosts"], ["send"]):
        # The remote hosts the settings name (mqucifer/print-shop#373).
        from .remote import main as remote_main

        return remote_main(argv)
    work = Path.cwd()
    # `python script.py` in the first image, `freecad script.py` in the second.
    python = argv[:1] in (["python"], ["freecad"])
    image = CAE_IMAGE if argv[:1] == ["freecad"] else IMAGE if python else image_for(argv)
    if image_id(image) is None:
        print(missing(image))
        return 3
    done = run(argv[1:] if python else argv, work, python=python, image=image)
    print(done.stdout, end="")
    if done.stderr:
        print(done.stderr, end="")
    return done.returncode
