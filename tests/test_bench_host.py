"""The bench's limits and its report, with no Docker: the rules that protect the disk and say
what an answer is."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from print_shop.bench import host, optimise
from print_shop.bench.report import EXIT, Report


def test_the_container_has_no_network_and_is_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(host, "image_id", lambda image=host.IMAGE: "sha256:abc")
    monkeypatch.setattr(host, "code_version", lambda: "abc")
    argv = host.container(Path("/tmp/x"), ["python", "-V"], "n")
    pairs = dict(zip(argv, argv[1:], strict=False))
    assert pairs["--network"] == "none"
    assert pairs["--cpus"] == "2"
    assert pairs["--memory"] == "3g"
    assert pairs["--memory-swap"] == "3g", "no swap past the cap"
    assert "--read-only" in argv
    assert pairs["--cap-drop"] == "ALL"
    # Under `timeout`, with no limit, so it's never PID 1 (mqucifer/print-shop#488's review).
    assert argv[argv.index(host.IMAGE) + 1 :] == ["timeout", "-s", "KILL", "0", "python", "-V"]
    assert f"{host.HERE}:{host.MOUNT}:ro" in argv, "the bench's own code is read-only to it"
    assert pairs["--log-driver"] == "none", "output mustn't fill Docker's disk through its log"
    assert pairs["--ulimit"] == f"fsize={host.MAX_FILE}", "/work has no quota of its own"


def test_a_bench_command_cant_be_shadowed_from_the_working_directory() -> None:
    assert host.bench_command(["info", "a.step"])[:2] == ["python", "-I"]


def test_the_build_refuses_when_the_disk_would_fall_under_its_floor(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ran: list[object] = []
    monkeypatch.setattr(host, "free_gb", lambda: host.FLOOR_GB + host.IMAGE_LIMIT_GB - 0.5)
    monkeypatch.setattr(host, "image_id", lambda image=host.IMAGE: None)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: ran.append(a))
    assert host.build() == 1
    assert not ran, "nothing may be built"
    assert "refused" in capsys.readouterr().out


def test_check_says_when_the_image_or_the_disk_is_over(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(host, "image_id", lambda image=host.IMAGE: "sha256:abc")
    monkeypatch.setattr(host, "image_gb", lambda image=host.IMAGE: 2.1)
    monkeypatch.setattr(host, "free_gb", lambda: host.FLOOR_GB - 0.1)
    assert host.check() == 1
    assert "over the limit" in capsys.readouterr().out
    monkeypatch.setattr(host, "free_gb", lambda: host.FLOOR_GB + 1)
    assert host.check() == 0


def test_a_killed_process_is_said_not_silent(monkeypatch: pytest.MonkeyPatch) -> None:
    def killed(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, host.KILLED, "", "")

    monkeypatch.setattr(host, "image_id", lambda image=host.IMAGE: "sha256:abc")
    monkeypatch.setattr(host, "code_version", lambda: "abc")
    monkeypatch.setattr(subprocess, "run", killed)
    done = host.run(["info", "a.step"], Path("/tmp/x"))
    assert done.returncode == 2
    assert "NO ANSWER" in done.stdout and "memory limit" in done.stdout


def test_an_answer_with_no_second_check_is_no_answer(tmp_path: Path) -> None:
    report = Report("info", ["info", "a.step"])
    report.verdict("OK", "looks fine")
    report.save(tmp_path)
    assert report.word == "NO ANSWER"
    assert report.exit_code == 2
    assert "second check: none ran" in report.text
    assert "looks fine" in report.text, "what it had said stays visible"


def test_every_report_is_saved_and_names_its_file(tmp_path: Path) -> None:
    report = Report("info", ["info", "a.step"])
    report.second("by another method: 1.0 mm³")
    report.fact("volume_mm3", 1.0, how="mesh")
    report.verdict("OK", "fine")
    saved = report.save(tmp_path)
    assert saved.is_file() and saved.with_suffix(".txt").is_file()
    assert report.text.startswith("verdict: OK: fine\n")
    assert saved.with_suffix(".txt").name in report.text


def test_a_report_cant_use_an_unknown_verdict() -> None:
    with pytest.raises(ValueError):
        Report("info", []).verdict("PROBABLY", "fine")


@pytest.mark.parametrize(
    ("word", "code"),
    [("OK", 0), ("CLEAR", 0), ("TOUCHING", 0), ("FAIL", 1), ("INTERFERE", 1), ("TOO CLOSE", 1)]
    + [("NO CHANGE", 1), ("DISAGREE", 2), ("NO ANSWER", 2), ("UNREAD", 2)],
)
def test_exit_codes_tell_the_three_kinds_of_answer_apart(word: str, code: int) -> None:
    assert EXIT[word] == code


# The second image (mqucifer/print-shop#142)


def test_fit_on_and_bend_run_in_the_second_image_and_everything_else_in_the_first() -> None:
    assert host.image_for(["fit-on", "lid.step", "--onto", "box.step"]) == host.CAE_IMAGE
    assert host.image_for(["--out", "elsewhere", "bend", "clip.step"]) == host.CAE_IMAGE
    assert host.image_for(["--out=elsewhere", "bend", "clip.step"]) == host.CAE_IMAGE
    assert host.image_for(["clearance", "a.step", "bend.step"]) == host.IMAGE
    assert host.image_for(["--out", "bend", "info", "a.step"]) == host.IMAGE, "a folder's name"
    assert host.image_for([]) == host.IMAGE
    import argparse

    from print_shop.bench.cli import parser

    commands = next(a for a in parser()._actions if isinstance(a, argparse._SubParsersAction))
    assert set(host.CAE_COMMANDS) < set(commands.choices), "each is a command of the bench's"


def test_the_second_image_s_container_has_the_same_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(host, "image_id", lambda image=host.IMAGE: f"sha256:{image}")
    monkeypatch.setattr(host, "code_version", lambda: "abc")
    command = host.bench_command(["fit-on", "lid.step", "--onto", "box.step"])
    assert command[:2] == [host.CAE_PYTHON, "-I"], "nothing in /work can shadow an import"
    first = host.container(Path("/tmp/x"), ["python", "-V"], "n")
    second = host.container(Path("/tmp/x"), command, "n", image=host.CAE_IMAGE)
    cut = second.index(host.CAE_IMAGE)
    assert second[cut + 1 :] == ["timeout", "-s", "KILL", "0", *command]
    limits = [w for w in first[: first.index(host.IMAGE)] if not w.startswith("BENCH_IMAGE")]
    assert [w for w in second[:cut] if not w.startswith("BENCH_IMAGE")] == limits
    assert f"BENCH_IMAGE={host.CAE_IMAGE}" in second
    assert f"BENCH_IMAGE_ID=sha256:{host.CAE_IMAGE}" in second, "the report names its own image"


@pytest.mark.parametrize(
    ("here", "free", "built"),
    [
        # Both to build: the second waits for room for both.
        ((), host.FLOOR_GB + host.CAE_LIMIT_GB + host.IMAGE_LIMIT_GB - 0.5, False),
        ((), host.FLOOR_GB + host.CAE_LIMIT_GB + host.IMAGE_LIMIT_GB + 0.5, True),
        # The first is here: the second needs its own limit over the floor.
        ((host.IMAGE,), host.FLOOR_GB + host.CAE_LIMIT_GB - 0.5, False),
        ((host.IMAGE,), host.FLOOR_GB + host.CAE_LIMIT_GB + 0.5, True),
        # It's here already: a build of it is its layers again, and isn't refused.
        ((host.IMAGE, host.CAE_IMAGE), host.FLOOR_GB + 0.5, True),
    ],
)
def test_the_second_image_s_build_counts_both_images_against_the_floor(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    here: tuple[str, ...],
    free: float,
    built: bool,
) -> None:
    ran: list[list[str]] = []

    def build(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        ran.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(host, "free_gb", lambda: free)
    monkeypatch.setattr(
        host, "image_id", lambda image=host.IMAGE: "sha256:a" if image in here else None
    )
    monkeypatch.setattr(host, "check", lambda: 0)
    monkeypatch.setattr(subprocess, "run", build)
    assert host.build("cae") == (0 if built else 1)
    said = capsys.readouterr().out
    if built:
        (argv,) = ran
        assert argv[:2] == ["docker", "build"] and host.CAE_IMAGE in argv
        assert argv[-1].endswith("cae-image")
    else:
        assert not ran, "nothing may be built"
        assert "refused" in said and host.CAE_IMAGE in said


def test_a_rebuild_removes_the_image_it_replaced_and_no_other(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ran: list[list[str]] = []
    ids = iter(["sha256:old", "sha256:old", "sha256:old", "sha256:new"])

    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        ran.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(host, "free_gb", lambda: host.FLOOR_GB + 0.5)
    monkeypatch.setattr(host, "image_id", lambda image=host.IMAGE: next(ids))
    monkeypatch.setattr(host, "check", lambda: 0)
    monkeypatch.setattr(subprocess, "run", run)
    assert host.build("cae") == 0
    assert [argv[:3] for argv in ran] == [
        ["docker", "build", "--memory"],
        ["docker", "image", "rm"],
    ]
    assert ran[1][3:] == ["sha256:old"], "by its id: nothing else is pruned"
    assert "removed the" in capsys.readouterr().out


def test_the_first_image_s_build_leaves_room_for_the_second_too(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ran: list[object] = []
    monkeypatch.setattr(host, "free_gb", lambda: host.FLOOR_GB + host.IMAGE_LIMIT_GB + 0.5)
    monkeypatch.setattr(host, "image_id", lambda image=host.IMAGE: None)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: ran.append(a))
    assert host.build() == 1 and not ran
    said = capsys.readouterr().out
    assert host.IMAGE in said and host.CAE_IMAGE in said


def test_a_build_of_an_image_theres_none_of_is_a_usage_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert host.build("fea") == 3
    assert "bench, cae" in capsys.readouterr().out


def test_check_holds_each_image_to_its_limit_and_names_tags_left_behind(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sizes = {host.IMAGE: 2.1, host.CAE_IMAGE: 3.2}
    monkeypatch.setattr(host, "image_id", lambda image=host.IMAGE: "sha256:abc")
    monkeypatch.setattr(host, "image_gb", lambda image=host.IMAGE: sizes[image])
    monkeypatch.setattr(host, "free_gb", lambda: host.FLOOR_GB + 1)
    monkeypatch.setattr(host, "others", lambda image: ["print-shop/cae:0.0"])
    assert host.check() == 0
    said = capsys.readouterr().out
    assert (
        f"{host.IMAGE} sha256:abc: 2.10 GB" in said
        and f"{host.CAE_IMAGE} sha256:abc: 3.20 GB" in said
    )
    assert "print-shop/cae:0.0" in said and "docker image rm" in said
    sizes[host.CAE_IMAGE] = host.CAE_LIMIT_GB + 0.1
    assert host.check() == 1
    assert "over the limit" in capsys.readouterr().out


def test_check_passes_with_the_second_image_still_to_build(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        host, "image_id", lambda image=host.IMAGE: "sha256:abc" if image == host.IMAGE else None
    )
    monkeypatch.setattr(host, "image_gb", lambda image=host.IMAGE: 2.1)
    monkeypatch.setattr(host, "free_gb", lambda: host.FLOOR_GB + 1)
    assert host.check() == 0
    assert "scripts/bench.py build cae" in capsys.readouterr().out


#: The commit of fandaL/beso the second image holds (mqucifer/print-shop#286): its last, of
#: 2025-04-03, when it was pinned.
BESO_COMMIT = "5056d301c2675df9ac1af771af4f1cbea642e4ad"


def test_the_second_image_s_packages_are_each_by_version_build_and_md5() -> None:
    """Both platforms' lists: nothing is solved at a build, and the three the issue names are at
    the versions it names."""
    folder = host.HERE / host.IMAGES["cae"][2]
    for arch, platform in (("arm64", "linux-aarch64"), ("amd64", "linux-64")):
        lines = (folder / f"lock-{arch}.txt").read_text().splitlines()
        rows = [line.split() for line in lines if line and not line.startswith("#")]
        packages = [row for row in rows if row[0] != "github"]
        assert len(packages) > 250
        # BESO (mqucifer/print-shop#286): its files at one commit, each by its SHA-256.
        beso = [row for row in rows if row[0] == "github"]
        assert sorted(row[3] for row in beso) == sorted([*optimise.BESO_FILES, "LICENSE"])
        for _, repo, commit, _file, kind, digest in beso:
            assert repo == "fandaL/beso" and commit == f"v{BESO_COMMIT}"
            assert kind == "sha256" and len(digest) == 64 and int(digest, 16) >= 0
        for subdir, _name, version, _build, kind, md5 in packages:
            assert subdir in (platform, "noarch") and kind in ("conda", "tar.bz2")
            assert version.startswith("v") and len(md5) == 32 and int(md5, 16) >= 0
        pins = {name: version for _, name, version, *_ in packages}
        assert (pins["freecad"], pins["calculix"], pins["gmsh"]) == ("v1.1.3", "v2.23", "v4.15.2")
        assert pins["occt"] == "v7.9.3"
    dockerfile = (folder / "Dockerfile").read_text()
    assert "@sha256:" in dockerfile.split("FROM ")[1].splitlines()[0], "the base by its digest"
    assert "lock-${TARGETARCH}.txt" in dockerfile and "@EXPLICIT" in dockerfile
    assert "micromamba install -y -n base -f /tmp/packages.txt" in dockerfile, "no solve"
    assert "sha256sum -c" in dockerfile and "/opt/beso" in dockerfile, "BESO checked by its sum"
    assert str(optimise.BESO) == "/opt/beso"


def test_the_second_image_s_micromamba_is_past_libcurl_s_double_close() -> None:
    """micromamba 2.0.5 and 2.0.6 carry libcurl 8.11.1, which closes an eventfd twice and so
    can abort an install on glibc's netlink socket (mqucifer/print-shop#307): the base is 2.0.7,
    the first with libcurl 8.12, or later."""
    dockerfile = (host.HERE / host.IMAGES["cae"][2] / "Dockerfile").read_text()
    base = dockerfile.split("\nFROM ")[1].split()[0]
    name, _, rest = base.partition(":")
    version = tuple(int(part) for part in rest.split("@")[0].split("."))
    assert name == "mambaorg/micromamba" and version >= (2, 0, 7), base


def test_a_rounds_run_without_the_second_image_is_told_and_goes_on(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from print_shop.rounds.box import Box

    monkeypatch.setattr(host, "image_id", lambda image=host.IMAGE: None)
    done = Box(tmp_path).bench(["fit-on", "lid.step", "--onto", "box.step"])
    assert done.code == 3 and "scripts/bench.py build cae" in done.output


def test_a_load_reading_a_part_as_printed_is_told_and_keeps_load_s_own_limits(
    tmp_path: Path,
) -> None:
    """mqucifer/print-shop#363: a `load` of an assembly that gives a part a `print` is told from
    one that gives none, or any other command; its skin laid as wedges on its faces at `load`'s
    own mesh, it runs in `load`'s own memory, and, its folder given, the hour."""
    (tmp_path / "printed.json").write_text(json.dumps(
        {"parts": [{"name": "a", "print": {"walls": 2}}, {"name": "b"}]}))
    (tmp_path / "solid.json").write_text(json.dumps({"parts": [{"name": "a"}]}))
    printed = ["load", "printed.json", "--weight", "1", "--at", "0,0,0"]
    solid = ["load", "solid.json", "--weight", "1", "--at", "0,0,0"]
    assert host.reads_printed(printed, tmp_path)
    assert not host.reads_printed(solid, tmp_path)
    assert not host.reads_printed(printed, None)
    assert not host.reads_printed(["load", "missing.json"], tmp_path)
    assert not host.reads_printed(["clearance", "printed.json"], tmp_path)
    assert host.memory_for(printed) == host.memory_for(solid) == host.MEMORY
    assert host.timeout_for(printed) == host.timeout_for(solid)
    # Given its folder, a printed read is given the hour (the Sponsor's decision on
    # mqucifer/print-shop#363); a solid one keeps `TIMEOUT`.
    assert host.timeout_for(printed, tmp_path) == host.TWO_PASSES
    assert host.timeout_for(solid, tmp_path) == host.TIMEOUT


def test_a_printed_read_of_an_assembly_with_a_through_joint_is_given_the_hour(
    tmp_path: Path,
) -> None:
    """mqucifer/print-shop#363: a `load` that reads a part as printed in an assembly with a
    `through` joint is given `TWO_PASSES`' limit from the start, judging its bolts as a solid
    read does, with the direct solve a part read as printed needs; its memory `load`'s own. A
    printed one with no through joint is given it too (the Sponsor's decision on
    mqucifer/print-shop#363); a solid one keeps `TIMEOUT`."""
    joint = {"between": ["a", "b"], "kind": "through"}
    (tmp_path / "printed.json").write_text(json.dumps(
        {"parts": [{"name": "a", "print": {"walls": 2}}, {"name": "b"}], "joints": [joint]}))
    (tmp_path / "solid.json").write_text(json.dumps(
        {"parts": [{"name": "a"}, {"name": "b"}], "joints": [joint]}))
    (tmp_path / "glued.json").write_text(json.dumps(
        {"parts": [{"name": "a", "print": {"walls": 2}}, {"name": "b"}],
         "joints": [{**joint, "kind": "bonded"}]}))
    words = ["--weight", "1", "--at", "0,0,0"]
    assert host.reads_printed_through(["load", "printed.json", *words], tmp_path)
    assert host.timeout_for(["load", "printed.json", *words], tmp_path) == host.TWO_PASSES
    assert host.offered(["load", "printed.json", *words], tmp_path) is None
    assert host.timeout_for(["load", "solid.json", *words], tmp_path) == host.TIMEOUT
    assert host.timeout_for(["load", "glued.json", *words], tmp_path) == host.TWO_PASSES
    assert host.timeout_for(["load", "printed.json", *words]) == host.TIMEOUT
    assert host.memory_for(["load", "printed.json", *words]) == host.MEMORY


# A command that dumps core says where (mqucifer/print-shop#488)


def test_every_bench_command_and_script_runs_with_faulthandler_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`-I` ignores `PYTHONFAULTHANDLER`, so the bench's own commands and helpers, in either
    image, ask for it by `-X`; anything else Python runs in a container, as a script, by the
    setting."""
    monkeypatch.setattr(host, "image_id", lambda image=host.IMAGE: "sha256:abc")
    monkeypatch.setattr(host, "code_version", lambda: "abc")
    for command in (host.bench_command(["info", "a.step"]),
                    host.bench_command(["load", "a.json"]),
                    host.helper("arm", []), host.helper("refine", [])):
        flags = command[1 : command.index("-c")]
        assert flags == ["-I", "-X", "faulthandler"], command
    argv = host.container(Path("/tmp/x"), ["python", "make.py"], "n")
    assert f"{host.FAULTS_ENV}=1" in argv


def _dump(threads: int, frames: int = 3) -> str:
    others = "".join(
        f"Thread 0x{k:016x} (most recent call first):\n"
        + "".join(f'  File "/opt/bench/bench/other_{k}.py", line {n} in waits_{n}\n'
                  for n in range(frames)) + "\n"
        for k in range(threads))
    return ("Fatal Python error: Segmentation fault\n\n" + others
            + "Current thread 0x00000000000000ff (most recent call first):\n"
            '  File "/opt/conda/lib/made_up/reader.py", line 120 in read_back\n'
            '  File "/opt/bench/bench/load.py", line 1836 in _results_back\n\n'
            "Extension modules: numpy, made_up (total: 2)\n")


def test_a_crash_keeps_the_faulting_thread_first_its_innermost_frame_and_at_most_4_kb() -> None:
    stack, frame, native = host.fault_stack("partial output\n" + _dump(2))
    assert not native
    assert frame == 'File "/opt/conda/lib/made_up/reader.py", line 120 in read_back'
    assert stack.startswith("Fatal Python error: Segmentation fault\n\nCurrent thread")
    assert "waits_2" in stack and "Extension modules" not in stack
    assert "partial output" not in stack
    long, frame, _ = host.fault_stack(_dump(60, frames=20))
    assert len(long.encode()) <= host.STACK_MOST and long.endswith("cut at 4096 bytes")
    assert long.index("read_back") < long.index("Thread 0x"), "the faulting thread first"
    assert frame.endswith("in read_back")
    assert host.fault_stack("Segmentation fault (core dumped)\n") == ("", "", False)


def test_a_fault_in_a_native_thread_says_the_main_threads_frame_and_says_it_was_native() -> None:
    """A thread with no Python of its own, as gmsh's or OCCT's workers, that faults is named by
    faulthandler as no thread: every one is `Thread 0x...`, the main thread last. Its innermost
    frame is said in its place, and that the fault was in a native thread
    (mqucifer/print-shop#488's review)."""
    dump = ("Fatal Python error: Segmentation fault\n\n"
            "Thread 0x0000000000000002 (most recent call first):\n"
            '  File "/opt/bench/bench/progress.py", line 163 in beat\n'
            '  File "/usr/lib/python3.12/threading.py", line 1032 in _bootstrap\n\n'
            "Thread 0x0000000000000001 (most recent call first):\n"
            '  File "/opt/bench/bench/cae.py", line 200 in gmsh\n'
            '  File "<string>", line 1 in <module>\n')
    stack, frame, native = host.fault_stack(dump)
    assert native and frame == 'File "/opt/bench/bench/cae.py", line 200 in gmsh'
    assert stack.index("in gmsh") < stack.index("in beat"), "the main thread first"
    crash = host.crashed(139, dump, ["bench: step 2.0 gmsh meshing the joined parts"])
    assert crash is not None and crash.native
    assert crash.said() == ("it dumped core (SIGSEGV) in gmsh meshing the joined parts, in a "
                            'native thread, its main thread at File "/opt/bench/bench/cae.py", '
                            "line 200 in gmsh")
    assert crash.plain()["native"] is True


def test_a_command_that_dumps_core_keeps_its_exit_and_its_reply_says_where(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    said = ("bench: step 3.0 meshing the part\nbench: memory 4.0 current=1 peak=2\n"
            "bench: step 9.5 reading CalculiX's results back: 900 elements, 400 nodes\n")

    def crashed(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 139, "partial\n", said + _dump(1))

    monkeypatch.setattr(host, "image_id", lambda image=host.IMAGE: "sha256:abc")
    monkeypatch.setattr(host, "code_version", lambda: "abc")
    monkeypatch.setattr(subprocess, "run", crashed)
    trace: list[str] = []
    # Its limit given, so nothing longer is offered, and it's run by `subprocess.run`.
    done = host.run(["load", "a.json"], Path("/tmp/x"), timeout=60, trace=trace)
    assert done.returncode == 139, "its own exit, beside the stack"
    assert done.stdout.startswith(
        "partial\nverdict: NO ANSWER: it dumped core (SIGSEGV) in reading CalculiX's results "
        'back: 900 elements, 400 nodes, at File "/opt/conda/lib/made_up/reader.py", line 120 in '
        "read_back (exit 139)\nIts Python stack at the fault, each thread's:\n"
        "Fatal Python error: Segmentation fault")
    crash = host.crashed(done.returncode, done.stderr, trace)
    assert crash is not None and crash.step.startswith("reading CalculiX's results back")
    assert crash.plain()["signal"] == "SIGSEGV"


def test_only_a_signal_faulthandler_says_a_stack_for_is_a_crash() -> None:
    assert host.crashed(1, _dump(0), []) is None
    assert host.crashed(host.KILLED, _dump(0), []) is None
    found = host.crashed(134, "", ["bench: step 1.0 between steps, after joining the parts"])
    assert found is not None and found.signal == "SIGABRT"
    assert found.said() == ("it dumped core (SIGABRT) between steps, after joining the parts, "
                            "with no Python stack said")


def test_every_entry_in_the_second_image_puts_faulthandler_back_over_freecads() -> None:
    """FreeCAD's own SIGSEGV handler ends the process with exit 1 and says nothing: each entry
    there imports it first, then turns faulthandler off and on again, before anything else
    (mqucifer/print-shop#488's review)."""
    entries = [host.bench_command(["load", "a.json"]), host.helper("arm", [])]
    for command in entries:
        entry = command[command.index("-c") + 1]
        assert entry.index(host.CAE_FAULTS) < entry.index("from bench"), entry
    assert "faulthandler.disable(); faulthandler.enable(all_threads=True)" in host.CAE_FAULTS
    assert host.CAE_FAULTS.startswith("import FreeCAD, ")
    first = host.bench_command(["info", "a.step"])
    assert host.CAE_FAULTS not in first[first.index("-c") + 1], "the first image has no FreeCAD"
