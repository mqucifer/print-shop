"""Each joint a part run's parts make, read at `done` against the hardware the skeleton gives it,
by `fit-bed` (mqucifer/print-shop#450).

An orchestrated object's parts are designed one run each, against a skeleton that names each
joint's hardware: its bolt, nut and washers, and where they sit. A design run's apron was approved
with its centre join's head seat and nut slot sized for a bare hex head and nut, and only at
assembly did `fit-bed` find that the joint's washers, which the skeleton named, fit at neither
end. The Sponsor: "Tweaks like this are going to come up constantly".

So when a run is given a skeleton, the harness reads each joint of it that the run's own parts
make, at `done`, as it reads the way on (`end_checks.py`): nothing here is a need the model may
leave out, and nothing here measures. It writes a small assembly file of the joint's parts, placed
as the run's own assembly file places them, and the joint as the skeleton gives it, beside the
run's assembly file, and runs `fit-bed` on it: the same reading an assembly run does on its
assembly file, so the two can't disagree.

**The skeleton** is a given JSON file, under `references/`, whose `joints` are each in the
assembly file's form (`docs/bench.md`): the two parts it's `between`, by the skeleton's part ids,
its `kind`, and for a through-bolt its `bolt`, `nut` and `washer` from the bench's tables, `at`, a
point on each bolt's axis in the object's frame, `pocket` or `channel` for how its nut sits, and
`meet`, the plane its two parts meet at. An `id` names it. Its part ids are its `parts`, by name or
by instance, and every part a joint names. Nothing else of it is read: its words aren't hardware.

**The run's parts are the skeleton's.** Each part entry of the run's assembly file is the skeleton
part its `skeleton` names, or else its `name`. Where a skeleton is given, `done` isn't met while a
file of the run's to print isn't placed by its assembly file, a part of the run's is placed as no
part of the skeleton's, or a skeleton part the request or the breakdown gives this run is placed
by none: a part named otherwise would make its joints another run's, and read nothing.

**Which joints are the run's:** those naming a skeleton part the run places from a file of its
own. Where its other part is placed too, a given file or another of the run's, `fit-bed` reads
both sides together; where it isn't, another run's not yet made, it reads this run's side alone,
its seat up to the plane the skeleton says the two meet at. Where a skeleton part is several
pieces of the run's, the joint is read on each, and the piece it seats in holds it. One naming no
part of the run's is another run's, and is listed.

**What each comes to:**
- *seats:* `fit-bed` read every bolt of it, and each fits: the nut in its pocket, or the bolt in
  its channel, with each washer on its wall; and every other through joint's washers, under the
  head and under a nut that isn't in a pocket, each whole on its seat (mqucifer/print-shop#457).
- *doesn't seat:* a bolt that doesn't fit, or no seat where the skeleton puts it: `fit-bed`'s
  `NO ANSWER` on the joint, such as no hole or channel through the skeleton's point. `done` isn't
  met, naming the joint, the hardware and the room it lacks, with `fit-bed`'s own words.
- *can't tell:* the bench itself failed, a crash or no verdict, or `fit-bed`'s two methods
  disagreed on the joint, or the skeleton's joint isn't one the bench can read. Neither a pass
  nor a fail, as `thin`'s no-answer is, and shown at the stop.
- *not read:* the skeleton gives it no hardware, or hardware `fit-bed` reads nothing of: a bolt
  into an insert.
"""

from __future__ import annotations

import itertools
import json
import re
import shlex
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Any

from print_shop.bench import assembly as bench_assembly
from print_shop.bench.report import NoAnswer
from print_shop.rounds import assembled, holds, judge, paths, print_sides
from print_shop.rounds.box import Box
from print_shop.rounds.needs import GEOMETRY, Need

#: The standing check's name, in the ledger's `standing`.
CHECK = "joints"
HEADING = "Each joint the skeleton gives hardware for, as this run's parts make it, by `fit-bed`"
#: How a `done` reply says the round isn't met for a joint, and for the parts' names.
DIDNT = "and a joint's hardware doesn't seat as the skeleton gives it."
UNNAMED = "and the run's parts aren't placed as the skeleton's parts."
UNSKELETON = "and the skeleton the run was given can't be told."
#: A skeleton the orchestrator gives a part run, by its name: said where it gives no joints.
SKELETON = re.compile(r"^references/(?:.*/)?skeleton-[^/]+\.json$")
#: The request's line that gives a run its skeleton parts: `Skeleton parts: `a`, `b``.
PARTS_LINE = re.compile(r"^\s*(?:[-*]\s*)?skeleton parts?\s*:(.*)$", re.IGNORECASE | re.MULTILINE)
#: What each joint comes to.
SEATS, DOESNT, UNSURE, UNREAD = "seats", "doesn't seat", "can't tell", "not read"
#: The fields of a joint, as the assembly file takes them; anything else of the skeleton's is
#: its own, such as `id`.
FIELDS = (
    "between",
    "kind",
    "bolt",
    "nut",
    "washer",
    "insert",
    "at",
    "pocket",
    "channel",
    "meet",
    "pull_n",
    "source",
    "slides",
    "latch",
)
#: What of a part's entry the joint's reading takes: where it sits and which way it's printed.
PART_FIELDS = ("file", "at", "turn", "layers", "material")
WHY_CHARS = 900
#: The file a joint's reading is written to beside the run's assembly file, numbered.
WRITTEN = ".skeleton-joint"


@dataclass
class Joint:
    """One joint of the skeleton's, and what it came to."""

    id: str
    between: tuple[str, ...]
    status: str
    why: str
    #: The run's assembly file its parts are placed by, and the command that read it.
    assembly: str = ""
    command: str = ""
    verdict: str = ""
    #: Each bolt as `fit-bed` read it: its pocket's or its channel's numbers.
    bolts: list[dict[str, Any]] = field(default_factory=list)
    #: What each piece of hardware that doesn't seat lacks, in words.
    lacks: list[str] = field(default_factory=list)
    #: The joint as `fit-bed` was given it, and where the file it read is kept, from the round's
    #: folder: it's written beside the run's assembly file and taken away once read.
    given: dict[str, Any] = field(default_factory=dict)
    kept: str = ""
    #: The run's side alone, where its other part is another run's: the skeleton's `meet`.
    alone: str = ""

    def plain(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class Read:
    """The skeleton read at a `done`: its joints the run's parts make, those that are other
    runs', what's wrong with how the run names its parts, and why none was read where none was."""

    skeleton: str = ""
    joints: list[Joint] = field(default_factory=list)
    others: list[str] = field(default_factory=list)
    unread: str = ""
    #: Each way the run's parts aren't placed as the skeleton's: the round isn't met.
    unnamed: list[str] = field(default_factory=list)
    #: Why the skeleton given can't be told: two given, or one changed since. Not met.
    refused: str = ""

    @property
    def failed(self) -> bool:
        return (
            bool(self.refused)
            or bool(self.unnamed)
            or any(one.status == DOESNT for one in self.joints)
        )

    @property
    def didnt(self) -> str:
        if any(one.status == DOESNT for one in self.joints):
            return DIDNT
        return UNNAMED if self.unnamed else UNSKELETON

    def plain(self) -> dict[str, Any]:
        return {
            "skeleton": self.skeleton,
            "joints": [one.plain() for one in self.joints],
            "others": self.others,
            "unread": self.unread,
            "unnamed": self.unnamed,
            "refused": self.refused,
        }


@dataclass(frozen=True)
class Placed:
    """A part entry of the run's assembly file: the skeleton part it is, its entry, the files it
    places as the run names them, and whether it's the run's own or given."""

    id: str
    assembly: str
    entry: dict[str, Any]
    files: tuple[str, ...]
    own: bool


def _loaded(where: Path, name: str) -> Any:
    try:
        return json.loads((where / name).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None


def is_skeleton(data: Any) -> bool:
    """A skeleton's shape: `joints`, each naming the parts it's `between`; and not an assembly
    file, whose `parts` are each a file placed."""
    if not isinstance(data, dict) or not isinstance(data.get("joints"), list):
        return False
    parts = data.get("parts")
    if isinstance(parts, list) and any(isinstance(p, dict) and "file" in p for p in parts):
        return False
    return bool(data["joints"]) and all(
        isinstance(j, dict) and isinstance(j.get("between"), list) for j in data["joints"]
    )


def skeletons(where: Path, given: dict[str, str]) -> tuple[list[str], list[str], list[str]]:
    """Of the files given to the run at its start, by their hashes then (`assembled.at_start`):
    the JSON files in a skeleton's shape, those named as one that aren't, and each that's
    changed or gone since, as words. A file the run wrote is never its skeleton."""
    shaped, named, changed = [], [], []
    for name, sha in sorted(given.items()):
        if not name.lower().endswith(".json"):
            continue
        path = paths.inside(where, name)
        there = path is not None and path.is_file()
        shape = there and is_skeleton(_loaded(where, name))
        if not there or assembled.sha(path.read_bytes()) != sha:  # type: ignore[union-attr]
            # A skeleton by its name or its shape, changed or gone since: never read as given.
            if SKELETON.match(name) or shape:
                changed.append(
                    f"`{name}`, given to the run, "
                    + ("has changed since" if there else "isn't there after a clean run")
                )
            continue
        if shape:
            shaped.append(name)
        elif SKELETON.match(name):
            named.append(name)
    return shaped, named, changed


def part_ids(data: dict[str, Any]) -> set[str]:
    """A skeleton's part ids: its `parts`, by name or by instance, and each part a joint names."""
    found: set[str] = set()
    parts = data.get("parts")
    if isinstance(parts, dict):
        for name, one in parts.items():
            found.add(str(name))
            instances = one.get("instances") if isinstance(one, dict) else None
            if isinstance(instances, dict):
                found |= {str(n) for n in instances}
    elif isinstance(parts, list):
        for one in parts:
            if isinstance(one, str):
                found.add(one)
            elif isinstance(one, dict) and isinstance(one.get("id") or one.get("name"), str):
                found.add(str(one.get("id") or one.get("name")))
    for joint in data.get("joints") or []:
        if isinstance(joint, dict) and isinstance(joint.get("between"), list):
            found |= {str(n) for n in joint["between"]}
    return found


def _id(entry: dict[str, Any], k: int) -> str:
    named = entry.get("id") or entry.get("name")
    if isinstance(named, str) and named.strip():
        return named.strip()
    between = entry.get("between")
    if isinstance(between, list) and all(isinstance(n, str) for n in between):
        return "+".join(between)
    return f"joint {k}"


def placed(where: Path, assemblies: list[str]) -> list[Placed]:
    """Each part entry of the run's assembly files, latest first, as the skeleton part it is."""
    found = []
    for assembly in assemblies:
        data = _loaded(where, assembly)
        parts = data.get("parts") if isinstance(data, dict) else None
        folder = PurePosixPath(assembly).parent
        for entry in parts if isinstance(parts, list) else []:
            if not isinstance(entry, dict) or not isinstance(entry.get("file"), str):
                continue
            sid = entry.get("skeleton") or entry.get("name")
            if not isinstance(sid, str) or not sid:
                continue
            given = entry.get("with")
            others: list[Any] = given if isinstance(given, list) else []
            files = tuple(
                print_sides._plain(folder / str(f)) for f in [entry["file"], *others]
            )
            found.append(
                Placed(sid, assembly, entry, files, not files[0].startswith(holds.REFERENCES))
            )
    return found


def _ids_said(ids: set[str]) -> str:
    return ", ".join(f"`{n}`" for n in sorted(ids))


def unnamed(
    entries: list[Placed], ids: set[str], part: list[str], assigned: set[str]
) -> list[str]:
    """Each way the run's parts aren't placed as the skeleton's: a file to print no assembly
    file places, a part placed as no skeleton part, and a skeleton part given this run placed by
    none."""
    found = []
    every = {f for one in entries for f in one.files}
    for name in part:
        plain = print_sides._plain(name)
        if plain.startswith(holds.REFERENCES) or Path(plain).suffix.lower() not in GEOMETRY:
            continue
        if plain not in every:
            found.append(
                f"`{plain}` is to be printed, and no assembly file of the run's places it as a "
                f"part of the skeleton's: give it a part entry named as the skeleton's part it "
                f"is, or with `skeleton` naming it, among {_ids_said(ids)}"
            )
    for one in entries:
        if one.own and one.id not in ids:
            found.append(
                f"`{one.assembly}` places `{one.files[0]}` as `{one.id}`, which is no part of the "
                f"skeleton's: name it as the skeleton's part it is, or give it `skeleton` naming "
                f"it, among {_ids_said(ids)}"
            )
    mine = {one.id for one in entries if one.own}
    for sid in sorted(assigned - mine):
        found.append(
            f"`{sid}` is the skeleton's part this run makes, as its request or breakdown names "
            "it, and no assembly file of the run's places a file of its own as it"
        )
    return found


def given_this_run(request: str, breakdown: dict[str, Any] | None) -> set[str]:
    """The names that may give a run its skeleton parts: those in backticks on its request's
    `Skeleton parts:` line, and each part its latest breakdown names. Nothing else of the
    request is: "`rail`, another run's part" gives the run no rail."""
    found = {
        name for line in PARTS_LINE.findall(request) for name in re.findall(r"`([^`]+)`", line)
    }
    parts = (breakdown or {}).get("parts")
    for one in parts if isinstance(parts, list) else []:
        if isinstance(one, dict) and isinstance(one.get("name"), str):
            found.add(one["name"])
    return found


def _hardware(entry: dict[str, Any]) -> str:
    """Why `fit-bed` reads nothing of a joint's hardware, or nothing where it reads some."""
    kind = entry.get("kind")
    if kind not in ("through", "bolted") or not entry.get("bolt"):
        return (
            "the skeleton gives it no hardware"
            + (f": it's `{kind}`" if isinstance(kind, str) and kind else "")
            + ", so there's nothing for `fit-bed` to seat"
        )
    if kind == "bolted":
        return (
            "it's a bolt into an insert, and `fit-bed` reads nothing of an insert's seat: only a "
            "through-bolt's washers on their seats, its nut in its pocket, or its drop-in channel"
        )
    return ""


def read(
    box: Box,
    where: Path,
    kept: Path,
    named: list[str],
    part: list[str] | None = None,
    assigned: set[str] | None = None,
    expected: bool = False,
    given: dict[str, str] | None = None,
) -> Read | None:
    """The skeleton's joints the run's parts make, each read by `fit-bed` on the files in
    `where`, its answers kept under `kept`. `named` are the assembly files the run's bench calls
    read, oldest first (`placing`); `part` the files `done` delivers to print; `assigned` the
    names that may give the run a skeleton part: the request's words in backticks and its
    breakdown's part names (`given_this_run`); `given` the run's files as given at its start,
    by their hashes, where a skeleton is looked for. None where the run was given no skeleton,
    unless one is `expected`, a furniture run's: then it's said that none was found."""
    shaped, misnamed, changed = skeletons(where, given or {})
    if changed:
        return Read(refused="; ".join(changed))
    if not shaped and not misnamed:
        if not expected:
            return None
        return Read(
            unread=(
                "no skeleton was found among the files given to the run: no JSON file under "
                "`references/` gives `joints`, each naming the parts it's `between`"
            )
        )
    if len(shaped) > 1:
        return Read(
            refused=(
                f"the run was given {len(shaped)} skeletons, "
                + ", ".join(f"`{one}`" for one in shaped)
                + ": which its parts are built to isn't said. Give it one"
            )
        )
    if not shaped:
        found = Read(skeleton=misnamed[0])
        data = _loaded(where, misnamed[0])
        found.unread = (
            f"`{misnamed[0]}` couldn't be read as JSON, so no joint was read"
            if data is None
            else f"`{misnamed[0]}` gives no `joints`, each in the assembly file's form with its "
            "hardware, so no joint was read against it"
        )
        return found
    found = Read(skeleton=shaped[0])
    data = _loaded(where, shaped[0])
    ids = part_ids(data)
    assemblies = print_sides.assemblies(where, named)
    entries = placed(where, assemblies)
    found.unnamed = unnamed(entries, ids, part or [], ids & (assigned or set()))
    k = 0
    for n, entry in enumerate(data["joints"]):
        joint, reads = _planned(entry, n, entries)
        if joint is None:
            found.others.append(_id(entry, n))
            continue
        found.joints.append(joint)
        if reads:
            k = _read_each(box, where, kept, joint, reads, k)
    return found


def _planned(
    entry: dict[str, Any], n: int, entries: list[Placed]
) -> tuple[Joint | None, list[dict[str, Placed]]]:
    """A skeleton joint as the run's, and each set of its parts to read it on; None where it's
    another run's."""
    name = _id(entry, n)
    between = entry.get("between")
    if (
        not isinstance(between, list)
        or len(between) != 2
        or not all(isinstance(p, str) and p for p in between)
    ):
        return Joint(
            name,
            (),
            UNSURE,
            "the skeleton's joint doesn't name the two parts it's `between`, so it can't be read",
        ), []
    pair = (str(between[0]), str(between[1]))
    mine = [one for one in entries if one.own and one.id in pair]
    if not mine:
        return None, []
    assembly = mine[0].assembly
    sides = {sid: [one for one in entries if one.assembly == assembly and one.id == sid]
             for sid in pair}  # fmt: skip
    joint = Joint(name, pair, UNREAD, _hardware(entry), assembly=assembly)
    if joint.why:
        return joint, []
    stated = {key: entry[key] for key in FIELDS if key in entry}
    absent = [sid for sid in pair if not sides[sid]]
    if absent:
        other = absent[0]
        if entry.get("meet") is None:
            joint.why = (
                f"`{other}` is another run's, not placed by the run's assembly file "
                f"`{assembly}`, and the skeleton gives the joint no `meet`, the plane its two "
                "parts meet at, so this run's side can't be read alone"
            )
            return joint, []
        joint.alone = str(entry["meet"])
    try:
        bench_assembly._joint(stated, [sid for sid in pair if sides[sid]], one_sided=True)
    except NoAnswer as exc:
        joint.status = UNSURE
        joint.why = f"the skeleton's joint isn't one the bench can read: {exc}"
        return joint, []
    joint.given = stated
    present = [sid for sid in pair if sides[sid]]
    reads = [
        dict(zip(present, chosen, strict=True))
        for chosen in itertools.product(*(sides[sid] for sid in present))
    ]
    return joint, reads


def _read_each(
    box: Box, where: Path, kept: Path, joint: Joint, reads: list[dict[str, Placed]], k: int
) -> int:
    """The joint read on each set of its parts' pieces: the first that seats it holds it, else
    the first that doesn't, else it can't be told. The next file's number."""
    done: list[Joint] = []
    for parts in reads:
        one = replace(joint, bolts=[], lacks=[])
        _fit_bed(box, where, kept, one, parts, k)
        k += 1
        done.append(one)
    best = next(
        (one for status in (SEATS, DOESNT, UNSURE) for one in done if one.status == status),
        done[0],
    )
    for key, value in best.__dict__.items():
        setattr(joint, key, value)
    if len(done) > 1:
        pieces = "; ".join(
            f"`{one.command}` {one.status}" for one in done if one is not best
        )
        joint.why += f". Its part is several pieces of the run's, each read: {pieces}"
    return k


def _fit_bed(
    box: Box, where: Path, kept: Path, joint: Joint, parts: dict[str, Placed], k: int
) -> None:
    """`fit-bed` on the joint's parts, placed as the run places them, and the joint as the
    skeleton gives it: written beside the run's assembly file, read, kept, and taken away so no
    later reading takes it for the run's."""
    folder = PurePosixPath(joint.assembly).parent
    name = folder / f"{WRITTEN}-{k}.json"
    if (where / name.as_posix()).exists():
        name = folder / f"{WRITTEN}-{k}-{uuid.uuid4().hex[:8]}.json"
    written = {
        "parts": [
            {"name": sid, **{f: one.entry[f] for f in PART_FIELDS if f in one.entry}}
            for sid, one in parts.items()
        ],
        "joints": [joint.given],
    }
    target = where / name.as_posix()
    target.write_text(json.dumps(written, indent=1), encoding="utf-8")
    kept.mkdir(parents=True, exist_ok=True)
    # Beside the reading's own record, `joint-K.json`, under the name it was read by.
    (kept / f"{WRITTEN[1:]}-{k}.json").write_text(json.dumps(written, indent=1), encoding="utf-8")
    joint.kept = f"{kept.name}/{WRITTEN[1:]}-{k}.json"
    # One side alone only where the joint's other part is another run's: every other reading is
    # the assembly run's own, both sides together.
    joint.command = shlex.join(["fit-bed", *(["--alone"] if joint.alone else []), name.as_posix()])
    need = Need(
        f"joint-{k}",
        f"the skeleton's joint {joint.id} seats its hardware",
        "derived",
        "bench",
        command=joint.command,
        verdicts=["OK"],
    )
    try:
        reading = judge.read_need(box, need, where, kept)
    finally:
        target.unlink(missing_ok=True)
    record = reading.record or {}
    joint.verdict = str(record.get("verdict") or reading.verdict or "")
    why = str(record.get("why") or reading.why)
    numbers = record.get("numbers") if isinstance(record.get("numbers"), dict) else {}
    _judged(joint, why, numbers or {}, reading.stopped, bool(record), tuple(parts))


def readings(joint: Joint, present: tuple[str, ...]) -> list[str]:
    """Under which of `fit-bed`'s numbers each bolt of a joint is read, with `present` its parts
    that are there: a channel's under `channels`, its washers with it; otherwise each washer on
    its seat under `washers` (mqucifer/print-shop#457), and where the nut's part is there and
    the nut sits in a pocket, the pocket under `pockets`."""
    if joint.given.get("channel") is not None:
        return ["channels"]
    head, nut = joint.between
    pocketed = joint.given.get("pocket") is not None
    found = ["pockets"] if pocketed and nut in present else []
    # A washer under the head, and under the nut where it isn't in a pocket.
    return found + ["washers"] * (head in present or (nut in present and not pocketed))


def _judged(
    joint: Joint,
    why: str,
    numbers: dict[str, Any],
    stopped: str = "",
    recorded: bool = True,
    present: tuple[str, ...] | None = None,
) -> None:
    """What a joint comes to from `fit-bed`'s answer on it: its pocket's, its washers' or its
    channel's rows, one a bolt for each, each with whether it fits. The bed's own reading of the
    parts isn't the joint's. `stopped` says where the container itself was stopped, and
    `recorded` whether the bench saved an answer at all: the bench's own failure is told by those
    and by the exception its record names, never by its words. `present` are the joint's parts
    read, both unless said."""
    said = why[:WHY_CHARS]
    name = "+".join(joint.between)
    found = {
        where: (numbers.get(where) or {}).get(name)
        for where in readings(joint, joint.between if present is None else present)
    }
    bolts = len(joint.given.get("at") or [])
    failed = stopped or (
        f"it failed with {numbers['exception']}" if isinstance(numbers.get("exception"), str)
        else "" if recorded and joint.verdict else "it gave no answer"
    )
    if failed:
        joint.status, joint.why = UNSURE, f"the bench itself failed, so it wasn't read: {failed}"
        joint.why += f": {said}" if said else ""
        return
    if joint.verdict == "NO ANSWER":
        # The bench read the parts, and has no answer for the joint on them: where it names the
        # joint, no seat where the skeleton puts it, no hole or channel through its point, or
        # not the one it says; else the parts themselves can't be read. The part's, either way,
        # not the bench's (mqucifer/print-shop#450).
        spots = ", ".join(_spot({"at": p}) for p in joint.given.get("at") or [])
        joint.status = DOESNT
        joint.lacks = [
            f"`fit-bed` found no seat for its hardware where the skeleton puts it, at {spots}"
            + (f", meeting at {joint.alone}" if joint.alone else "")
            if f"through joint {'+'.join(joint.between)}" in why
            else f"`fit-bed` couldn't read the run's parts to seat the joint at {spots}"
        ]
        joint.why = f"{joint.lacks[0]}. `fit-bed` says: {said}"
        return
    if joint.verdict not in ("OK", "FAIL", "DISAGREE"):
        joint.status, joint.why = UNSURE, f"the bench had no reading of it: {said}"
        return
    # Its two methods may disagree on a part against the bed alone, which isn't the joint's.
    if joint.verdict == "DISAGREE" and "+".join(joint.between) in why:
        joint.status = UNSURE
        joint.why = f"`fit-bed`'s two methods disagree on it: {said}"
        return
    for where, rows in found.items():
        if not isinstance(rows, list) or len(rows) != bolts:
            joint.status = UNSURE
            joint.why = f"`fit-bed` gave no reading of its {bolts} bolt(s) under `{where}`: {said}"
            return
    # Each row kept with the reading it's from, as it's said by that.
    joint.bolts = [
        {**row, "reading": where}
        for where, rows in found.items()
        for row in rows or []
        if isinstance(row, dict)
    ]
    for row in joint.bolts:
        if row.get("fits") is True:
            continue
        joint.lacks += _lacks(joint, row, row["reading"])
    alone = (
        f" This run's side alone, up to the plane the two parts meet at, {joint.alone}: the "
        "other is another run's"
        if joint.alone
        else ""
    )
    if any(row.get("fits") is not True for row in joint.bolts):
        joint.status = DOESNT
        joint.why = "; ".join(joint.lacks) + f".{alone} `fit-bed` says: {said}"
    else:
        joint.status = SEATS
        joint.why = "; ".join(_seated(row, row["reading"]) for row in joint.bolts) + (
            f".{alone}" if alone else ""
        )


def _spot(row: dict[str, Any]) -> str:
    return "(" + ", ".join(f"{float(v):g}" for v in row.get("at") or []) + ")"


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) else None


def _lacks(joint: Joint, row: dict[str, Any], where: str) -> list[str]:
    """What each piece of a bolt's hardware that doesn't seat lacks, in words."""
    at = f"the bolt at {_spot(row)}"
    if where == "pockets":
        nut, part = row.get("nut"), row.get("part")
        across, flats = _number(row.get("across_flats_mm")), _number(row.get("nut_flats_mm"))
        corners = _number(row.get("nut_corners_mm"))
        play, stated = _number(row.get("play_mm")), _number(row.get("stated_play_mm"))
        found: list[str] = []
        if across is None or flats is None:
            return [f"{at}: the nut {nut}'s pocket in `{part}` wasn't found where it should be"]
        if across < flats:
            found.append(
                f"{at}: the nut {nut} is {flats:g} mm across its flats, and its pocket in `{part}` "
                f"is {across:.3f}, {flats - across:.3f} mm too narrow"
            )
        elif corners is not None and across >= corners:
            found.append(
                f"{at}: the nut {nut}'s pocket in `{part}` is {across:.3f} mm across, as wide as "
                f"its corners' {corners:g}: it turns in it"
            )
        if row.get("goes_in") is False:
            found.append(
                f"{at}: the nut {nut}, {corners:g} mm across its corners at least, doesn't go "
                f"into its pocket in `{part}` in any turn"
            )
        if play is not None and stated is not None and abs(play - stated) > 0.005:
            found.append(
                f"{at}: the nut {nut}'s pocket in `{part}` has {play:.3f} mm of play a side, and "
                f"the skeleton gives {stated:g}"
            )
        return found or [f"{at}: the nut {nut}'s pocket in `{part}` doesn't hold it"]
    if where == "washers":
        return _washers_lack(at, row) or [f"{at}: `fit-bed` reads its washers as not seated"]
    found = []
    washer = row.get("washer") or joint.given.get("washer")
    for end in row.get("ends") or []:
        part, wall = end.get("part"), end.get("wall")
        play = _number(end.get("play_mm"))
        if play is not None and play < 0:
            found.append(
                f"{at}: in `{part}`, the channel's round is {_number(end.get('round_mm')):.3f} mm "
                f"across, {-2 * play:.3f} mm narrower than the bolt {row.get('bolt')}'s shank"
            )
        seat, bears = _number(end.get("seat_mm2")), _number(end.get("bears_mm2"))
        if end.get("seated") is False:
            known = bench_assembly.WASHERS.get(str(washer))
            size = f", {known.outer_mm:g} mm across," if known else ""
            found.append(
                f"{at}: the washer {washer}{size} under the {wall} in `{part}` "
                + (
                    f"bears on {bears:.2f} mm² of {end.get('plane')}, where it needs "
                    f"{seat:.2f}: {seat - bears:.2f} mm² short. The {wall}'s seat is narrower "
                    "than the washer, or not flat and square to the bolt"
                    if seat is not None and bears is not None
                    else f"has nothing to bear on at {end.get('plane')}"
                )
            )
        if end.get("drops_in") is False:
            found.append(
                f"{at}: in `{part}`, {_number(end.get('over_mm3')) or 0:.3f} mm³ of the part is in "
                "the bolt's way in through the channel's open side"
            )
        side = end.get("side")
        if side and end.get("faces_up") is False and len(str(side)) != 2:
            # A tilted side, named by its normal: read only by `fit-bed`'s fit
            # (mqucifer/print-shop#521).
            found.append(
                f"{at}: in `{part}`, laid on a tilted face, {side}, which way the channel opens "
                "isn't read: a tilted side is read only by `fit-bed`'s fit"
            )
        elif side and end.get("faces_up") is False:
            found.append(
                f"{at}: in `{part}`, laid on its {side} face, the channel doesn't open "
                "up, so it needs support"
            )
    return found or [f"{at}: `fit-bed` reads its channel as not fitting"]


def _washers_lack(at: str, row: dict[str, Any]) -> list[str]:
    """Each washer of a bolt that isn't whole on its seat, with the area it lacks, in words
    (mqucifer/print-shop#457)."""
    found = []
    washer = row.get("washer")
    for end in row.get("ends") or []:
        if end.get("seated") is not False:
            continue
        part, under, plane = end.get("part"), end.get("end"), end.get("plane")
        size = _number(end.get("washer_mm"))
        across = f", {size:g} mm across," if size is not None else ""
        recess = f", {end['recess']}" if isinstance(end.get("recess"), str) else ""
        seat, bears = _number(end.get("seat_mm2")), _number(end.get("bears_mm2"))
        if seat is None or bears is None:
            said = f"has nothing to bear on at {plane}: the hole is as wide as the washer"
        elif bears <= 1e-6:
            said = (
                f"has no flat face square to the bolt to sit on, at the hole's end at {plane} or "
                f"out from it, where it needs {seat:.2f} mm²: its seat isn't flat"
            )
        else:
            said = (
                f"bears on {bears:.2f} mm² of its seat at {plane}{recess}, where it needs "
                f"{seat:.2f}: {seat - bears:.2f} mm² short. The {under}'s seat is narrower than "
                "the washer, or not flat and square to the bolt"
            )
        found.append(f"{at}: the washer {washer}{across} under the {under} in `{part}` {said}")
    return found


def _seated(row: dict[str, Any], where: str) -> str:
    """A bolt whose hardware seats, in words."""
    at = f"the bolt at {_spot(row)}"
    if where == "pockets":
        across, play = _number(row.get("across_flats_mm")), _number(row.get("play_mm"))
        return (
            f"{at}: the nut {row.get('nut')} goes into its pocket in `{row.get('part')}`, "
            f"{across or 0:.3f} mm across its flats, {play or 0:.3f} mm of play a side as the "
            "skeleton gives"
        )
    if where == "washers":
        seats = ", and ".join(
            f"under the {e.get('end')} in `{e.get('part')}` on "
            f"{_number(e.get('bears_mm2')) or 0:.2f} mm² of its "
            f"{_number(e.get('seat_mm2')) or 0:.2f}"
            for e in row.get("ends") or []
        )
        return f"{at}: the washer {row.get('washer')} sits {seats}"
    seats = ", ".join(
        f"under the {e.get('wall')} in `{e.get('part')}` on {_number(e.get('bears_mm2')) or 0:.2f} "
        f"mm² of its {_number(e.get('seat_mm2')) or 0:.2f}"
        for e in row.get("ends") or []
    )
    return (
        f"{at}: the bolt {row.get('bolt')} lies in its channel and drops in, and the washer "
        f"{row.get('washer')} sits {seats}"
    )


def standing(found: Read | None) -> list[judge.Standing]:
    """Each joint read, as a row of the ledger's `standing`."""
    if found is None:
        return []
    return [
        judge.Standing(
            CHECK,
            found.skeleton,
            one.command,
            one.status == SEATS,
            one.status == UNSURE,
            one.verdict,
            f"{one.id}: {one.why}"[:WHY_CHARS],
            {"joint": one.id, "between": list(one.between), "status": one.status},
        )
        for one in found.joints
        if one.command
    ]


def _line(one: Joint) -> str:
    between = " and ".join(f"`{n}`" for n in one.between)
    mark = "DOESN'T SEAT" if one.status == DOESNT else one.status
    named = f"- `{one.id}`" + (f", between {between}" if between else "")
    why = one.why.rstrip(". ")
    if not one.command:
        return f"{named}, {mark}: {why}."
    kept = f", the file it read kept as the round's `{one.kept}`" if one.kept else ""
    why = why[:1].upper() + why[1:]
    return f"{named}, {mark}: `{one.command}` reads {one.verdict or 'no verdict'}{kept}. {why}."


def said(found: Read | None) -> list[str]:
    """How the run's parts are named against the skeleton's, then each joint, worst first: what
    doesn't seat, what can't be told, what seats, and what wasn't read, with the joints that are
    other runs'."""
    if found is None:
        return []
    order = (DOESNT, UNSURE, SEATS, UNREAD)
    joints = sorted(found.joints, key=lambda one: order.index(one.status))
    lines = [f"From `{found.skeleton}`:" if found.skeleton else "No skeleton was read:"]
    if found.refused:
        lines.append(f"- SKELETON CAN'T BE TOLD: {found.refused}.")
    lines += [f"- PARTS NOT NAMED AS THE SKELETON'S: {one}." for one in found.unnamed]
    if found.unread:
        lines.append(f"- none read: {found.unread}.")
    lines += [_line(one) for one in joints]
    if found.skeleton and not found.unread and not found.refused and not found.joints:
        lines.append(
            "- none read: no joint of the skeleton's names a part the run's assembly file "
            "places from a file of its own"
        )
    if found.others:
        lines.append(
            "- other runs' joints, naming no part this run's assembly file places as its own: "
            + ", ".join(f"`{n}`" for n in found.others)
        )
    return lines


def at_stop(found: Read | None) -> list[str]:
    """The joints under their heading, for a person at a stop."""
    if found is None:
        return []
    return [
        f"## {HEADING}",
        "",
        "The harness wrote each joint's parts, placed as the run's assembly file places them, "
        "with the joint's hardware as the skeleton gives it, and read them with `fit-bed`: each "
        "washer whole on its seat and the nut in its pocket, or the bolt in its channel with "
        "each washer on its wall, as an assembly run reads them; this run's side alone, up to "
        "where the parts meet, where the other part is another run's. It doesn't read the parts "
        "under load.",
        "",
        *said(found),
        "",
    ]
