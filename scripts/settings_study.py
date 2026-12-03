"""Study a part's settings for strength, filament and time, and recommend one set for the gate.

mqucifer/print-shop#339. On the Mac, with Orca installed and the bench's second image built
(`scripts/bench.py build cae`):

    uv run python scripts/settings_study.py run PART.stl --assembly A.json --part NAME \\
        --nozzle 0.4 --filament NAME [--turn RX,RY,RZ|RX,RY,fit] [--context PATH] \\
        (--case 'NAME=LOAD ARGS' ... | --needs RUN/record/needs.json [--need ID ...] |
         --no-cases) [--limits FILE] [--out DIR] [--ledger PATH] [--max-candidates N] \\
        [--max-hours H] [--most-reads N] [--also NAME]... [--keep-pose] \\
        [--reserve-memory SIZE] [--reserve-cpus N] [--serial] [--here-only]
    uv run python scripts/settings_study.py queue RUN --by WHO [--file NAME]... \\
        [--case 'NAME=ARGS']... [--assembly FILE] [--limits FILE]
    uv run python scripts/settings_study.py retry ORDER --root ROOT --by WHO
    uv run python scripts/settings_study.py queued --root ROOT
    uv run python scripts/settings_study.py work --root ROOT [--once] [--ledger PATH] \\
        [--here-only]
    uv run python scripts/settings_study.py lessons [STUDY]
    uv run python scripts/settings_study.py accept ID --by "reviewer: WHO"
    uv run python scripts/settings_study.py edit ID --by "reviewer: WHO" [--text T] \\
        [--keys K,K] --why W
    uv run python scripts/settings_study.py reject ID --by "reviewer: WHO" --why W
    uv run python scripts/settings_study.py send STUDY [--candidate NAME] [--spool S] \\
        [--by WHO] [--note N]

`PART.stl` is the part in its own file's axes, the same solid as its STEP file in the assembly
file, which `load` reads (`docs/bench.md`, "The assembly file"); `--part` names it there. The
assembly is what `load` reads the part's load cases on: the part alone with what holds and loads
it, read in one pass. `--turn` is the pose it prints in, which must stand the assembly's
`layers` axis up: its turn about z, the part's up axis, may be any angle, or `fit` for `fit-bed`'s
own turn, the least that fits the bed (mqucifer/print-shop#351). A pose that doesn't fit the bed
is refused before Orca runs, saying the turn that fits, or the least footprint where none does.
Each `--case` is a name and `load`'s words after the assembly file, as
`'standing=--weight 30 --at 10,10,700'` or `'lifted=--lift top'`; or `--needs` takes each
`load` need of a design run's `record/needs.json` (only `--need`'s, where given), with its own
figure and limit, the run's assembly word replaced by `--assembly`.

The print loop's model (`setup.model.setup_llm`, LiteLLM :4000) studies it with tools: it reads
the profile's defaults first, then candidates of its own, each sliced through Orca and read by
`load` under every case, and recommends one (`docs/settings-study.md`), inside a stated strategy
(mqucifer/print-shop#384, `study.strategy`): each candidate sliced before its strength read, what
gives first targeted, a gap halved, nothing read twice, and at most `--most-reads` strength
reads (6). `--also` names a part of the assembly identical to it, which shares its study; and
`--keep-pose` holds it in its pose, as a request that fixes the side it lies on. Nothing is printed,
armed or sent to the queue. It writes, in `--out` (a new folder under the system's temporary
one by default): `study.md`, the table and recommendation for the gate; `study.json`; and a
folder for each candidate with its Orca project, G-code and `load` replies. The ledger (the
Mac's, unless `--ledger`) keeps the study and its lessons as candidates for a reviewer.

As it ends, its recommended candidate's Orca project and G-code, and `study.md`, are put out for
review in `~/print-shop/review/PART/STUDY/` (`--review`), with a short README, and the person is
told once, in one line naming the folder: on this command's output, and in `--notices FILE` too,
as a queued study's worker gives its root's `notices` (mqucifer/print-shop#419, `study.review`).
`send STUDY` queues a reviewed candidate, the recommended one unless `--candidate` names
another, as it was analysed: its G-code and its Orca project through `send.py`'s hand-sliced
path, never sliced again, with the study's id, which the print's row keeps. It only queues: the
look, the Start and the print are the person's at the queue.
"""

from __future__ import annotations

import argparse
import dataclasses
import fcntl
import hashlib
import json
import math
import os
import shlex
import signal
import sqlite3
import sys
import tempfile
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import FrameType

import trimesh

from print_shop.arming import ALLOW_HARDWARE_ENV
from print_shop.bench import remote
from print_shop.bench.assembly import MATERIALS, Assembly, PartAt
from print_shop.bench.assembly import read as read_assembly
from print_shop.bench.budget import Budget, Slots, megabytes, others_mb, reserved
from print_shop.bench.host import memory_for
from print_shop.bench.job import run_here, running_here
from print_shop.bench.pool import Pool, room_wait
from print_shop.bench.report import NoAnswer
from print_shop.env import SETTINGS_PATH, load_env
from print_shop.expert.client import LLMConfig
from print_shop.ingest.orientation import AXIS_ALIGNED, scored
from print_shop.ledger import Ledger, ledger_path
from print_shop.orchestrator.sending import Adding
from print_shop.rounds.ledger import DesignLedger
from print_shop.rounds.lessons import Refused
from print_shop.rounds.send import Sender
from print_shop.runtime import WORK_DIR, bed_type, job_profiles, send_files
from print_shop.setup.context import read_context
from print_shop.setup.model import setup_llm
from print_shop.slicer.regions import Bed, Pose, degrees_said, turned_to_fit
from print_shop.slicer.store import STORE_DIR, NoChoice
from print_shop.study import lessons, review
from print_shop.study import orders as study_orders
from print_shop.study.candidate import Shaper, study_poses, unfit
from print_shop.study.known import LedgerKnown
from print_shop.study.limits import Limits
from print_shop.study.loop import StudyLoop, StudyPart, StudyResult, llm_chat, run
from print_shop.study.reading import (
    BenchLoad,
    Case,
    OrcaSlicing,
    cases_from_needs,
    check_names,
    defaults,
)
from print_shop.study.sees import BenchMeasure, BenchRender
from print_shop.study.strategy import MOST_READS, Strategy
from print_shop.study.table import as_plain, table

#: A root's notices, one line each, beside its worker's log: the operator relays them.
NOTICES = "notices"


def _interrupted(_signal: int, _frame: FrameType | None) -> None:
    raise KeyboardInterrupt


def hand_over(out: Path, study_id: str, root: Path = review.REVIEW_DIR,
              notices: Path | None = None) -> None:
    """The study in `out` put out for review under `root`, and the person told once, in one line
    (`study.review`): on this output, and appended to `notices` where it's given. A study that
    couldn't be put out says so in that line instead: the study stands as it was recorded, so
    nothing here raises. A notices file that can't be written to is said, once, on stderr."""
    told: list[str] = []

    def notify(line: str) -> None:
        told.append(line)
        print(line, flush=True)
        if notices is None:
            return
        try:
            with notices.open("a", encoding="utf-8") as kept:
                kept.write(f"{datetime.now(UTC).isoformat(timespec='seconds')} {line}\n")
        except OSError as exc:
            print(f"the line above couldn't be added to {notices}: {exc}", file=sys.stderr,
                  flush=True)

    try:
        review.put_out(out, study_id, notify, root)
    except (ValueError, OSError, KeyError) as exc:
        if told:
            # Told already: what went wrong after is said, not told again.
            print(f"the settings study {study_id} was put out for review, and then: {exc}",
                  file=sys.stderr, flush=True)
        else:
            notify(f"the settings study {study_id} ended, in {out}, and couldn't be put out "
                   f"for review: {exc}")


def _said_waiting(line: str, pool: Pool, out: Path, latest: list[StudyResult],
                  writing: threading.Lock, render: Callable[[StudyResult], str]) -> None:
    """A line of a wait for a host's room, said (mqucifer/print-shop#429): on the study's own
    output, which for a queued study is its worker's log; in study.md, written again with it;
    and, while a read waits, in the study's `WAITING` file, which `queued` shows its order by."""
    if line:
        print(line, flush=True)
    waiting = pool.waiting()
    with writing:
        kept = out / study_orders.WAITING
        if waiting:
            kept.write_text("\n".join(waiting) + "\n")
        else:
            kept.unlink(missing_ok=True)
        if latest:
            now = dataclasses.replace(latest[0], budget=pool.said(), waiting=waiting)
            (out / "study.md").write_text(render(now))


def _say_left(slots: Slots | Pool) -> None:
    """Say each remote host's volumes this study couldn't remove, however it ended."""
    if isinstance(slots, Pool):
        for left in slots.left():
            host_name, _, volume = left.partition(": ")
            print(f"left on {host_name}: {volume}: remove it there with `docker volume rm`",
                  file=sys.stderr, flush=True)


def _with_remotes(here: Slots | Pool, env: dict[str, str],
                  remote_of: Callable[[remote.RemoteHost], remote.Remote] | None = None,
                  ) -> Slots | Pool:
    """This host's slots, and each remote host's the settings name (`BENCH_HOSTS`,
    `bench.remote`) that has this host's images: a pool, where there's one. A host that's
    refused is said, and the study goes on without it. `remote_of` makes each host's Docker:
    over SSH, unless a test gives another. A read waits for a host's room only so long, as the
    settings state it, then ends as NO ROOM (`pool.room_wait`, mqucifer/print-shop#429).

    Raises:
        ValueError: If a host's settings, or how long a read waits for room, aren't whole.
    """
    wait = room_wait(env)
    remotes = []
    for stated in remote.stated(env):
        found = (remote_of or remote.Remote)(stated)
        why = found.refused()
        if why:
            print(f"not reading on {stated.name}: {why}", file=sys.stderr, flush=True)
            continue
        # What an earlier process left there past its deadline, its own label's, said.
        removed, kept = found.clear_stale()
        for volume in removed:
            print(f"removed {volume} on {stated.name}: left by an earlier study",
                  file=sys.stderr, flush=True)
        for volume in kept:
            print(f"couldn't remove {volume} on {stated.name}, left by an earlier study: "
                  "remove it there with `docker volume rm`", file=sys.stderr, flush=True)
        remotes.append(found)
    return (Pool(here, remotes, room_wait=wait) if remotes and isinstance(here, Slots)
            else here)


def _slots(args: argparse.Namespace, env: dict[str, str], cases: list[Case],
           remote_of: Callable[[remote.RemoteHost], remote.Remote] | None = None,
           ) -> Slots | Pool:
    """Where a study's reads run: this host's budget, Docker's memory and CPUs less what's kept
    for other work, as the settings or the options state it (`bench.budget`); and, unless
    `--serial` or `--here-only`, each remote host the settings name (`BENCH_HOSTS`), as a pool.
    A study run by hand and one a queued order's worker runs read alike: the worker runs this
    command with the order's words, which never ask for this host only unless the worker was
    (`work --here-only`, mqucifer/print-shop#423).

    Raises:
        ValueError: If the budget holds no load, or a host's settings aren't whole.
    """
    kept_mb, kept_cpus = reserved(env, args.reserve_memory, args.reserve_cpus)
    budget = Budget.serial() if args.serial else Budget.docker(kept_mb, kept_cpus)
    heaviest = max((_load_mb(c) for c in cases), default=0)
    if budget.at_once(heaviest) < 1:
        raise ValueError(f"the host's budget, {budget.said()}, holds no load of "
                         f"{heaviest} MiB: keep less for other work")
    # Other processes' bench and rounds containers are counted as each read takes its slot.
    slots: Slots | Pool = Slots(budget, None if args.serial else
                                (lambda: others_mb(running_here())))
    if not (args.serial or args.here_only):
        slots = _with_remotes(slots, env, remote_of)
    return slots


def _load_mb(case: Case) -> int:
    return megabytes(memory_for(["load", "-", *case.args]))


def _case(text: str) -> Case:
    name, sep, words = text.partition("=")
    if not sep or not name.strip() or not words.strip():
        raise argparse.ArgumentTypeError(f"a case is NAME=LOAD ARGS, as 'standing=--weight 30 "
                                         f"--at 10,10,700': not {text!r}")
    return Case(name.strip(), tuple(shlex.split(words)))


def _turn(text: str) -> tuple[float, float, float | None]:
    """Three angles in degrees, or two and `fit` for fit-bed's own turn about z (None)."""
    words = [w.strip() for w in text.split(",")]
    try:
        if len(words) == 3 and words[2] == "fit":
            return float(words[0]), float(words[1]), None
        values = tuple(float(v) for v in words)
    except ValueError:
        values = ()
    if len(values) != 3 or not all(math.isfinite(v) for v in values):
        raise argparse.ArgumentTypeError("--turn is three angles, RX,RY,RZ, in degrees, or "
                                         "RX,RY,fit for fit-bed's own turn about z")
    return values[0], values[1], values[2]


def _twins_unlike(assembly: Assembly, path: Path, part: str, also: tuple[str, ...]) -> str:
    """Why a part named to share the study isn't identical to the part, in words; "" where each
    is: the same file's bytes, material and layers' axis in the assembly."""
    own = assembly.part(part)
    body = (path.parent / own.file).read_bytes()
    for name in also:
        if name == part:
            return f"{name} is the part studied"
        try:
            other = assembly.part(name)
        except (KeyError, StopIteration):
            return f"no part {name} in {path.name}"
        if (path.parent / other.file).read_bytes() != body:
            return f"{name}'s file {other.file} isn't {own.file}'s bytes"
        if other.material != own.material or other.layers != own.layers:
            return f"{name} isn't printed as {part} is: its material or its layers differ"
    return ""


def _vision(config: LLMConfig) -> tuple[bool | None, str]:
    """Whether the study's model takes images, by LiteLLM's model info (`Sender.vision`), and
    where that was read; None, and why, where it can't be told."""
    try:
        sender = Sender(config.api_key.get_secret_value(), config.base_url)
    except LookupError as exc:
        return None, str(exc)
    try:
        return sender.vision(config.model)
    finally:
        sender.close()


def _measuring(assembly_path: Path | None, placed: PartAt | None,
               up: str | None) -> BenchMeasure | None:
    """`measure` on the part's STEP file, as its assembly names it, its layers along `up`: None
    with no assembly, or a part file that isn't a STEP, which has no edges to measure from."""
    if assembly_path is None or placed is None or not up:
        return None
    step = assembly_path.parent / str(placed.file)
    if step.suffix.lower() not in (".step", ".stp") or not step.is_file():
        return None
    return BenchMeasure(step, up)


def study(args: argparse.Namespace) -> int:
    stl: Path = args.stl.resolve()
    part_name: str = args.part or stl.stem
    try:
        limits = Limits.read(args.limits) if args.limits else Limits()
    except ValueError as exc:
        print(f"--limits: {exc}", file=sys.stderr)
        return 2
    nozzle = args.nozzle or limits.nozzle
    filament = args.filament or limits.filament
    if nozzle is None or filament is None:
        print("give --nozzle and --filament, or the limits' nozzle and filament", file=sys.stderr)
        return 2
    assembly_path: Path | None = args.assembly.resolve() if args.assembly else None
    assembly, placed = None, None
    if assembly_path is not None:
        try:
            assembly = read_assembly(str(assembly_path))
            placed = assembly.part(part_name)
        except (NoAnswer, StopIteration, KeyError) as exc:
            print(f"--assembly: {exc or f'no part {part_name}'}", file=sys.stderr)
            return 2
    also = tuple(args.also or ())
    if args.most_reads < 1:
        print("--most-reads is 1 or more: the defaults' is the first strength read",
              file=sys.stderr)
        return 2
    if also:
        if assembly is None or assembly_path is None or placed is None:
            print("--also names parts of the assembly: give --assembly", file=sys.stderr)
            return 2
        if why := _twins_unlike(assembly, assembly_path, part_name, also):
            print(f"--also: {why}", file=sys.stderr)
            return 2
    cases = list(args.case or [])
    if args.needs:
        cases += cases_from_needs(args.needs, args.need or [])
    if not cases and not args.no_cases:
        print("no load cases: give --case, or --needs with load needs, or --no-cases for a "
              "study of time, grams and finish only", file=sys.stderr)
        return 2
    if cases and assembly_path is None:
        print("load cases are read on an assembly: give --assembly", file=sys.stderr)
        return 2
    try:
        check_names(cases)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    # The material `published` reads its figures for: the assembly's, else the filament's kind.
    material = (placed.material if placed is not None
                else next((m for k, m in MATERIALS.items() if k in filament.lower()), None))
    mesh = trimesh.load(stl, force="mesh")
    if not isinstance(mesh, trimesh.Trimesh):
        print(f"{stl.name} isn't one mesh", file=sys.stderr)
        return 2
    out: Path = (args.out or Path(tempfile.mkdtemp(prefix="settings-study-"))).resolve()
    out.mkdir(parents=True, exist_ok=True)
    env = load_env(SETTINGS_PATH)
    try:
        # The profiles a job slices with, on the printer's plate (`runtime.bed_type`): the
        # process's own Cool Plate won't take PETG.
        profiles = job_profiles(None, out, bed=bed_type(env), nozzle_mm=nozzle,
                                filament=filament)
        bed = Bed.of(Path(profiles.machine))
    except (NoChoice, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 2
    rx, ry, rz = args.turn
    # `fit`: fit-bed's own turn about the up axis, the least that fits (`bench.footprint`).
    turn = (turned_to_fit(mesh, (rx, ry), bed).turn if rz is None else (rx, ry, rz))
    layers = placed.layers if placed is not None else None
    if assembly_path is not None and Pose.of(mesh, turn).layers() != layers:
        print(f"--turn {degrees_said(turn)} stands the part's own "
              f"{Pose.of(mesh, turn).layers() or 'no axis'} up, but {assembly_path.name} gives "
              f"its layers along {layers}: give the pose it prints in", file=sys.stderr)
        return 2
    if Pose.of(mesh, turn).layers() is None:
        print(f"--turn {degrees_said(turn)} stands none of the part's own axes up",
              file=sys.stderr)
        return 2
    # Refused before Orca runs: a pose that doesn't fit the bed, saying what would.
    if why := unfit(mesh, turn, bed, layers):
        print(why, file=sys.stderr)
        return 2
    context = read_context(stl, args.context) if args.context else None
    # A request that holds its side offers its own pose alone, so no candidate is another,
    # whatever the strategy knows (`Shaper.candidate`).
    offered = (turn,) if args.keep_pose else study_poses(mesh, turn, bed)
    poses = tuple(scored(mesh, t) for t in offered)
    kept = poses[0]
    # Its features laid, not turned about its up axis: its box on the plate isn't its own.
    features = lessons.measured(stl, turn, out / "laid", kept.bed_contact_area_mm2)
    keys = lessons.keys(features, assembly, part_name, context)
    process = json.loads(Path(profiles.process).read_text())
    try:
        slots = _slots(args, env, cases)
    except (ValueError, RuntimeError) as exc:
        print(exc, file=sys.stderr)
        return 2
    config = setup_llm(LLMConfig.from_settings(), env)
    # Whether the model takes images, as LiteLLM says (mqucifer/print-shop#478): where it can't
    # be told, pictures are sent, and a model that rejects them goes on with none.
    seeing, seen_from = (False, "--model-sees-no-images") if args.model_sees_no_images \
        else _vision(config)
    if seeing is None and not args.no_pictures:
        print(f"whether {config.model} takes images isn't known ({seen_from}): pictures are "
              "sent, and dropped if it rejects them", flush=True)
    loop = StudyLoop(chat=llm_chat(config), model=config.model,
                     max_candidates=args.max_candidates, max_seconds=args.max_hours * 3600,
                     strategy=Strategy(most_reads=args.most_reads),
                     sees=seeing is not False, sees_why=seen_from if seeing is False else "")
    meshes = out / "meshes"
    own = defaults(profiles, stl, turn)
    started = datetime.now(UTC).isoformat(timespec="seconds")
    where = args.ledger or ledger_path()
    # Open only to read and to record: a study runs for hours, beside the shop's own jobs.
    with Ledger(where) as ledger:
        kept_lessons = [f"lesson {r['id']}: {r['text']}" for r in lessons.for_part(ledger, keys)]
        studied_before = lessons.earlier(ledger, keys)
    bench_load = BenchLoad(assembly_path or stl, part_name,
                           slots.run if isinstance(slots, Pool) else run_here, also)
    part = StudyPart(
        name=part_name, stl=stl, turn=turn, cases=tuple(cases),
        shaper=Shaper(mesh, meshes, context, assembly, part_name, offered,
                      line_width=float(own.line_width or 0.45),
                      layer_height=float(own.layer_height or 0.2)),
        slicing=OrcaSlicing(stl, profiles, meshes),
        loading=bench_load,
        # The solid pass that opens it, where it has load cases: where the part gives first,
        # read solid, outside the budget of strength reads (`study.solid`).
        solid=bench_load.solid if cases else None,
        defaults=own, material=material, limits=limits,
        workdir=out / "candidates", keys=keys,
        poses=poses,
        lessons=tuple(kept_lessons), earlier=tuple(studied_before),
        wall_sequence=str(process.get("wall_sequence", "")), filament=filament,
        slots=slots,
        # A case read before on the same file and settings, by this study or another, is
        # taken as it was read (`study.known`).
        known=LedgerKnown(where), also=also, may_turn=not args.keep_pose,
        # A cut through each limiting place, drawn by the bench's `render`, and `measure` on the
        # part's STEP, in its own axes (mqucifer/print-shop#478): each here, a short read.
        picturing=None if args.no_pictures else BenchRender(stl),
        measuring=None if args.no_measure else _measuring(assembly_path, placed, own.up),
    )
    shared = f", shared by {', '.join(also)}, identical to it" if also else ""
    print(f"studying {part_name}{shared} turned {degrees_said(turn)} under {len(cases)} load "
          f"cases, in {out}, within {slots.said()}", flush=True)
    names = [c.name for c in cases]
    label = part_name + (f" (and {', '.join(also)}, identical to it)" if also else "")

    latest: list[StudyResult] = []
    writing = threading.Lock()

    def landed(so_far: StudyResult) -> None:
        # The table as it fills in, each reading as it lands.
        with writing:
            latest[:] = [so_far]
            (out / "study.md").write_text(table(so_far, label, names, where=out))

    if isinstance(slots, Pool):
        slots.on_said = lambda line: _said_waiting(line, slots, out, latest, writing,
                                                   lambda r: table(r, label, names, where=out))
    try:
        result = run(loop, part, progress=landed)
    finally:
        _say_left(slots)
        (out / study_orders.WAITING).unlink(missing_ok=True)
    (out / "study.md").write_text(table(result, label, names, where=out))
    (out / "study.json").write_text(json.dumps(as_plain(result, part_name), indent=1))
    with Ledger(where) as ledger:
        study_id, made = lessons.record(
            ledger, part=part_name, stl_name=stl.name,
            stl_sha256=hashlib.sha256(stl.read_bytes()).hexdigest(), features=features,
            part_keys=keys, filament=filament,
            cases=[{"name": c.name, "args": list(c.args), "number": c.number,
                    "at_most": c.at_most, "at_least": c.at_least} for c in cases],
            result=result, started_at=started)
    # Its id beside it, so what's put out and sent from it names the ledger's study.
    (out / "study.json").write_text(json.dumps({"id": study_id, **as_plain(result, part_name)},
                                               indent=1))
    print((out / "study.md").read_text())
    print(f"the ledger keeps it as {study_id}, with {len(made)} lessons for a reviewer "
          f"(settings_study.py lessons {study_id})")
    print(f"written in {out}: study.md, study.json, candidates/")
    hand_over(out, study_id, args.review, args.notices)
    return 0


def send_study(args: argparse.Namespace) -> int:
    """A reviewed candidate of a study queued as it was analysed: its G-code and its Orca
    project, through `send.py`'s hand-sliced path, with the study's id (`study.review.to_send`).
    Nothing is sliced, armed or started."""
    try:
        folder = review.find(args.study, args.review)
        files, put, found = review.to_send(folder, args.candidate)
    except (ValueError, OSError, KeyError) as exc:
        print(exc, file=sys.stderr)
        return 2
    if os.environ.get(ALLOW_HARDWARE_ENV):
        print(f"{ALLOW_HARDWARE_ENV} is set, and sending ignores it: nothing is armed, "
              "approved or started by sending.")
    which = ("the one it recommended" if files.candidate == put["recommended"]
             else f"not the one it recommended ({put['recommended'] or 'none'})")
    note = (f"from the settings study {put['study']} of {put['part']}: candidate "
            f"{files.candidate}, {which}; {found}" + (f". {args.note}" if args.note else ""))
    done = send_files(
        [Adding(files.gcode, spool_id=args.spool, project=files.project, study=put["study"])],
        by=args.by, note=note, settings=args.settings, workdir=WORK_DIR, store_root=STORE_DIR)
    for line in done.lines():
        print(line)
    return 0 if done.queued else 2


def _orders(args: argparse.Namespace) -> int:
    """The studies queued by themselves: a flag, the list, or the worker (`study.orders`)."""
    if args.command == "queue":
        folder = args.run.resolve()
        own = folder.parent / "ledger.sqlite"
        given = args.design_ledger.resolve() if args.design_ledger else own
        design = DesignLedger(given)
        try:
            limits = Limits.read(args.limits) if args.limits else None
            made = study_orders.flag(folder, design, args.by, args.file, args.case, limits,
                                     args.assembly)
        except (Refused, ValueError, sqlite3.Error) as exc:
            print(exc, file=sys.stderr)
            return 2
        for _, said in made:
            print(said)
        if any(n is not None for n, _ in made):
            print(_start(folder.parent, given == own))
        return 0
    root = args.root.expanduser().resolve()
    design = DesignLedger(root / "ledger.sqlite")
    if args.command == "retry":
        try:
            order, said = study_orders.retry(design, args.order, args.by)
        except (ValueError, sqlite3.Error) as exc:
            print(exc, file=sys.stderr)
            return 2
        print(said)
        if order is not None:
            print(_start(root, True))
        return 0
    if args.command == "queued":
        print(study_orders.listing(design), end="")
        return 0
    return work(root, design, args.once, args.ledger, here_only=args.here_only)


def _start(root: Path, own_ledger: bool) -> str:
    """The worker for a root's studies, where none runs: said, never raised, as the orders are
    queued whatever comes of it. A worker reads its root's own ledger only."""
    if not own_ledger:
        return (f"no worker started, as these orders are in another ledger than {root}'s own: "
                "a worker reads its root's ledger")
    try:
        return study_orders.start_worker(root, load_env(SETTINGS_PATH))
    except Exception as exc:  # noqa: BLE001 - the orders stand
        return (f"no worker could start ({type(exc).__name__}: {exc}): "
                f"`scripts/settings_study.py work --root {root}` runs them")


def work(root: Path, design: DesignLedger, once: bool = False, ledger: Path | None = None,
         run_study: Callable[[list[str]], int] | None = None, here_only: bool = False) -> int:
    """Each queued study, the oldest first, one at a time, until none is queued: one worker per
    root, held by a lock, so studies never run two at once from it. A study that fails is said
    in its order, and the next goes on; nothing here touches a printer, an approval or a print.
    Each reads as `run` does, here and on the remote hosts the settings name, or only here where
    `here_only` (mqucifer/print-shop#423). `run_study` is `main`, unless given."""
    run_study = run_study or main
    env = load_env(SETTINGS_PATH)
    lock = (root / study_orders.LOCK).open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(f"another worker runs {root}'s studies", file=sys.stderr)
        return 3
    held = True
    # Said for `start_worker`: the orders' format this worker reads, so one queued newer waits.
    (root / study_orders.FORMAT_FILE).write_text(f"{study_orders.ORDERS_FORMAT}\n")
    try:
        # Holding the lock, no other worker runs: what's still running died with its worker.
        for stale in study_orders.orphaned(design):
            print(f"order {stale}: its worker ended before it did, so it's failed", flush=True)
        for line in study_orders.unstick(design):
            print(line, flush=True)
        while True:
            order = study_orders.claim(design)
            if order is None:
                if waiting := study_orders.newer(design):
                    print(f"{waiting} orders are of a format newer than this worker's "
                          f"{study_orders.ORDERS_FORMAT}: left queued for a worker that reads "
                          "them", flush=True)
                # Released, then looked at once more: an order queued as this worker was ending
                # found the lock held, and started none of its own.
                fcntl.flock(lock, fcntl.LOCK_UN)
                held = False
                if once or not study_orders.queued(design):
                    break
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    break  # another worker has them
                held = True
                continue
            folder = root / order.run
            print(f"order {order.id}: studying {order.run} {order.part}", flush=True)
            try:
                words = study_orders.prepare(order, folder, env)
                # Told once as it's put out for review: on this log, and in the root's notices.
                words += ["--notices", str(root / NOTICES)]
                if ledger is not None:
                    words += ["--ledger", str(ledger)]
                if here_only:
                    words.append("--here-only")
                out = Path(words[words.index("--out") + 1])
                # Kept as it starts, so `queued` can say what it waits for.
                study_orders.started(design, order, out)
                code = run_study(words)
                if code == 0:
                    study_orders.finish(design, order, "done",
                                        f"its table is {out / 'study.md'}", out)
                else:
                    study_orders.finish(design, order, "failed",
                                        f"the study exited {code}: see {out}", out)
            except Exception as exc:  # noqa: BLE001 - a study failing is its order's answer
                study_orders.finish(design, order, "failed", f"{type(exc).__name__}: {exc}")
            except BaseException as exc:
                # Stopped mid-study, as by an interrupt: said in its order, then raised.
                study_orders.finish(design, order, "failed",
                                    f"stopped by {type(exc).__name__} as it was studied")
                raise
            if once:
                break
    finally:
        if held:
            fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "run":
        # A stop by signal ends it as an interrupt does: what it's reading is stopped, here and
        # on each remote host, and the table so far is written (`study.loop.run`).
        signal.signal(signal.SIGTERM, _interrupted)
        return study(args)
    return _other(args)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    go = sub.add_parser("run", help="study a part's settings")
    go.add_argument("stl", type=Path, help="the part, in its own file's axes")
    go.add_argument("--assembly", type=Path,
                    help="the assembly file load reads the part's load cases on")
    go.add_argument("--part", help="the part's name in the assembly file: its file's, unless "
                                   "given")
    go.add_argument("--nozzle", type=float, help="the nozzle, in mm (0.4): else the limits'")
    go.add_argument("--filament", help="a variety, or a tuning's name: else the limits'")
    go.add_argument("--limits", type=Path,
                    help="the Sponsor's limits, binding on the study, as JSON (study.limits)")
    go.add_argument("--no-cases", action="store_true",
                    help="no load cases: a study of time, grams and finish only")
    go.add_argument("--turn", type=_turn, default=AXIS_ALIGNED[0], metavar="RX,RY,RZ",
                    help="the pose it prints in, in degrees about x, then y, then z, the "
                         "part's up axis; RX,RY,fit turns it about z by fit-bed's own turn")
    go.add_argument("--context", type=Path, help="a sidecar or design run's folder, for its fits")
    go.add_argument("--case", type=_case, action="append", metavar="NAME=ARGS",
                    help="a load case: its name and load's words after the assembly file")
    go.add_argument("--needs", type=Path, help="a design run's record/needs.json")
    go.add_argument("--need", action="append", metavar="ID", help="only these needs")
    go.add_argument("--out", type=Path, help="where the study is written")
    go.add_argument("--ledger", type=Path, help="the ledger: the Mac's unless given")
    go.add_argument("--reserve-memory", metavar="SIZE",
                    help="Docker memory kept for other work, as 4g: else BENCH_RESERVE_MEMORY "
                         "in the settings, else one bench command's 3g")
    go.add_argument("--reserve-cpus", type=int, metavar="N",
                    help="Docker CPUs kept for other work: else BENCH_RESERVE_CPUS in the "
                         "settings, else one bench command's 2")
    go.add_argument("--serial", action="store_true",
                    help="read one slice or load at a time, as before")
    go.add_argument("--here-only", action="store_true",
                    help="read only on this host, not on the remote hosts BENCH_HOSTS names in "
                         "the settings")
    go.add_argument("--max-candidates", type=int, default=10)
    go.add_argument("--max-hours", type=float, default=6.0)
    go.add_argument("--most-reads", type=int, default=MOST_READS, metavar="N",
                    help="the most strength reads of the part, the defaults' among them")
    go.add_argument("--also", action="append", metavar="NAME",
                    help="a part of the assembly identical to it, which shares its study")
    go.add_argument("--keep-pose", action="store_true",
                    help="the request fixes the side it lies on: no turn is a candidate")
    go.add_argument("--no-pictures", action="store_true",
                    help="draw no cut through each limiting place for the model, as before "
                         "mqucifer/print-shop#478")
    go.add_argument("--no-measure", action="store_true",
                    help="give the model no `measure` tool, as before mqucifer/print-shop#478")
    go.add_argument("--model-sees-no-images", action="store_true",
                    help="the model takes no images: no picture is sent, and the text says so")
    go.add_argument("--review", type=Path, default=review.REVIEW_DIR,
                    help="where it's put out for review as it ends: ~/print-shop/review")
    go.add_argument("--notices", type=Path,
                    help="a file the one line telling the person is appended to, besides this "
                         "output")
    sending = sub.add_parser("send", help="queue a reviewed candidate of a study, as analysed")
    sending.add_argument("study", help="the study's id, or its review folder")
    sending.add_argument("--candidate", metavar="NAME",
                         help="the candidate: the one it recommended, unless given")
    sending.add_argument("--spool", type=int, metavar="S",
                         help="the stock's spool it's for: the loaded one, unless given")
    sending.add_argument("--by", default="settings_study.py send",
                         help="who sends it, as the person will see it")
    sending.add_argument("--note", default="", help="a note for the person, beside it")
    sending.add_argument("--review", type=Path, default=review.REVIEW_DIR,
                         help="where studies are put out for review: ~/print-shop/review")
    sending.add_argument("--settings", type=Path, default=SETTINGS_PATH,
                         help="the settings file, for the ledger and the plate")
    listing = sub.add_parser("lessons", help="every study lesson, or one study's")
    listing.add_argument("study", nargs="?")
    listing.add_argument("--ledger", type=Path)
    for name in ("accept", "edit", "reject"):
        step = sub.add_parser(name, help=f"{name} a study lesson")
        step.add_argument("id", type=int)
        step.add_argument("--by", required=True, help='"reviewer: WHO"')
        step.add_argument("--ledger", type=Path)
        if name != "accept":
            step.add_argument("--why", required=True)
        if name == "edit":
            step.add_argument("--text")
            step.add_argument("--keys", help="traits and joints, comma-separated")
    queue = sub.add_parser("queue", help="flag an approved design run for a study")
    queue.add_argument("run", type=Path, help="the approved run's folder")
    queue.add_argument("--by", required=True, help='"Sponsor: WHO" or "operator: WHO"')
    queue.add_argument("--file", action="append", metavar="NAME",
                       help="only these approved files, by name or stem")
    queue.add_argument("--case", action="append", metavar="NAME=ARGS",
                       help="a load case, read on the assembly its load needs read")
    queue.add_argument("--limits", type=Path, help="the Sponsor's limits, as JSON")
    queue.add_argument("--assembly", type=Path,
                       help="the assembly the cases are read on, in the run's work folder: "
                            "its load needs' own, unless given")
    queue.add_argument("--design-ledger", type=Path,
                       help="the design runs' ledger: the run's root's, unless given")
    again = sub.add_parser("retry", help="queue a failed or done study again, as it was")
    again.add_argument("order", type=int, help="the order, as `queued` lists it")
    again.add_argument("--root", type=Path, required=True, help="the design runs' root")
    again.add_argument("--by", required=True, help='"Sponsor: WHO" or "operator: WHO"')
    sub.add_parser("orders-format", help="the queued orders' format this code reads")
    queued = sub.add_parser("queued", help="each queued study, and what came of it")
    queued.add_argument("--root", type=Path, required=True, help="the design runs' root")
    work = sub.add_parser("work", help="run the queued studies, one at a time")
    work.add_argument("--root", type=Path, required=True, help="the design runs' root")
    work.add_argument("--once", action="store_true", help="one study, then stop")
    work.add_argument("--ledger", type=Path, help="the shop's ledger: the Mac's unless given")
    work.add_argument("--here-only", action="store_true",
                      help="read each study only on this host, not on the remote hosts "
                           "BENCH_HOSTS names in the settings")
    return parser


def _other(args: argparse.Namespace) -> int:
    """Every command but `run`."""
    if args.command == "send":
        return send_study(args)
    if args.command == "orders-format":
        # What a worker started from this checkout can run (`orders.start_worker`).
        print(study_orders.ORDERS_FORMAT)
        return 0
    if args.command in ("queue", "retry", "queued", "work"):
        return _orders(args)
    with Ledger(args.ledger or ledger_path()) as ledger:
        try:
            if args.command == "lessons":
                print(lessons.listing(ledger, args.study), end="")
            elif args.command == "accept":
                lessons.accept(ledger, args.id, args.by)
            elif args.command == "reject":
                lessons.reject(ledger, args.id, args.by, args.why)
            else:
                lessons.edit(ledger, args.id, args.by, text=args.text,
                             keyed=args.keys.split(",") if args.keys else None, why=args.why)
        except Refused as exc:
            print(exc, file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
