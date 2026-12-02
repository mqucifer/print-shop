"""Each joint a part run's parts make, read at `done` against the hardware the skeleton gives it,
by `fit-bed` (mqucifer/print-shop#450).

An orchestrated object's parts are designed one run each, against a skeleton that names each
joint's hardware: its bolt, nut and washers, and where they sit. A design run's apron was approved
with its centre join's head seat and nut slot sized for a bare hex head and nut, and only at
assembly did `fit-bed` find that the joint's washers, which the skeleton named, fit at neither
end. The Sponsor: "Tweaks like this are going to come up constantly".

So when a run is given a skeleton, `references/skeleton-*.json`, the harness reads each joint of
it that the run's own parts make, at `done`, as it reads the way on (`end_checks.py`): nothing
here is a need the model may leave out, and nothing here measures. It writes a small assembly file
of the joint's two parts, placed as the run's own assembly file places them, and the joint as the
skeleton gives it, beside the run's assembly file, and runs `fit-bed` on it: the same reading an
assembly run does on its assembly file, so the two can't disagree.

**The skeleton's joints** are its `joints`, each in the assembly file's form (`docs/bench.md`): the
two parts it's `between`, by the names the run's assembly file gives its parts, its `kind`, and
for a through-bolt its `bolt`, `nut` and `washer` from the bench's tables, `at`, a point on each
bolt's axis in the object's frame, and `pocket` or `channel` for how its nut sits. An `id` names
it; without one it's named by its parts. Nothing else of the skeleton is read: its words aren't
hardware.

**Which joints are the run's:** those between two parts the run's assembly file places, by name,
one of them at least from a file of the run's own, not under `references/`. A joint naming one
part the run places and one it doesn't is said as not read, naming the part, as `fit-bed` reads a
joint's two sides together. One naming no part of the run's is another run's, and is listed.

**What each comes to:**
- *seats:* `fit-bed` read every bolt of it, and each fits: the nut in its pocket, or the bolt in
  its channel, with each washer on its wall.
- *doesn't seat:* a bolt that doesn't fit. `done` isn't met, naming the joint, the hardware and
  the room it lacks, with `fit-bed`'s own words.
- *can't tell:* `fit-bed` had no answer for it, or its two methods disagreed there, or the
  skeleton's joint isn't one the bench can read. Neither a pass nor a fail, as `thin`'s no-answer
  is, and shown at the stop.
- *not read:* the skeleton gives it no hardware, or hardware `fit-bed` reads nothing of: a bolt
  into an insert, or a through-bolt with neither `pocket` nor `channel`. Said at the stop.
"""

from __future__ import annotations

import json
import re
import shlex
import uuid
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from print_shop.bench import assembly as bench_assembly
from print_shop.bench.report import NoAnswer
from print_shop.rounds import holds, judge, paths, print_sides
from print_shop.rounds.box import Box
from print_shop.rounds.needs import Need

#: The standing check's name, in the ledger's `standing`.
CHECK = "joints"
HEADING = "Each joint the skeleton gives hardware for, as this run's parts make it, by `fit-bed`"
#: How a `done` reply says the round isn't met for a joint.
DIDNT = "and a joint's hardware doesn't seat as the skeleton gives it."
#: A skeleton the orchestrator gives a part run.
SKELETON = re.compile(r"^references/skeleton-[^/]+\.json$")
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
    "pull_n",
    "source",
    "slides",
    "latch",
)
#: What of a part's entry the joint's reading takes: where it sits and which way it's printed.
PART_FIELDS = ("name", "file", "at", "turn", "layers", "material")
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

    def plain(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class Read:
    """The skeleton read at a `done`: its joints the run's parts make, those that are other
    runs', and why none was read where none was."""

    skeleton: str = ""
    joints: list[Joint] = field(default_factory=list)
    others: list[str] = field(default_factory=list)
    unread: str = ""

    @property
    def failed(self) -> bool:
        return any(one.status == DOESNT for one in self.joints)

    def plain(self) -> dict[str, Any]:
        return {
            "skeleton": self.skeleton,
            "joints": [one.plain() for one in self.joints],
            "others": self.others,
            "unread": self.unread,
        }


def skeletons(where: Path) -> list[str]:
    """The skeletons given to the run, as it names them."""
    found = paths.walk_plain(where / "references") if (where / "references").is_dir() else []
    return sorted(
        name for p in found if SKELETON.match(name := f"{holds.REFERENCES}{p.as_posix()}")
    )


def _id(entry: dict[str, Any], k: int) -> str:
    named = entry.get("id") or entry.get("name")
    if isinstance(named, str) and named.strip():
        return named.strip()
    between = entry.get("between")
    if isinstance(between, list) and all(isinstance(n, str) for n in between):
        return "+".join(between)
    return f"joint {k}"


def _entries(where: Path, assembly: str) -> dict[str, dict[str, Any]]:
    """Each part entry of a run's assembly file, by its name."""
    try:
        given = json.loads((where / assembly).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return {}
    parts = given.get("parts") if isinstance(given, dict) else None
    found: dict[str, dict[str, Any]] = {}
    for entry in parts if isinstance(parts, list) else []:
        if isinstance(entry, dict) and isinstance(entry.get("name"), str):
            found.setdefault(entry["name"], entry)
    return found


def _file_of(assembly: str, entry: dict[str, Any]) -> str:
    """A part's file as the run names it, from beside its assembly file."""
    folder = PurePosixPath(assembly).parent
    return print_sides._plain(folder / str(entry.get("file") or ""))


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
            "through-bolt's nut in its pocket, or its washers on a drop-in channel's walls"
        )
    if entry.get("pocket") is None and entry.get("channel") is None:
        return (
            "the skeleton gives this through-bolt neither a `pocket` for its nut nor a `channel`, "
            "and `fit-bed` reads a through-bolt's hardware only in one of those: its washers and "
            "its nut on plain faces aren't read"
        )
    return ""


def read(box: Box, where: Path, kept: Path, named: list[str]) -> Read | None:
    """The skeleton's joints the run's parts make, each read by `fit-bed` on the files in
    `where`, its answers kept under `kept`; None where the run was given no skeleton. `named`
    are the assembly files the run's bench calls read, oldest first (`placing`)."""
    given = skeletons(where)
    if not given:
        return None
    if len(given) > 1:
        return Read(
            unread=(
                f"the run was given {len(given)} skeletons, "
                + ", ".join(f"`{one}`" for one in given)
                + ": which its parts are built to isn't said, so no joint was read against one"
            )
        )
    found = Read(skeleton=given[0])
    try:
        data = json.loads((where / given[0]).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        found.unread = f"`{given[0]}` couldn't be read as JSON ({exc}), so no joint was read"
        return found
    entries = data.get("joints") if isinstance(data, dict) else None
    if not isinstance(entries, list) or not entries:
        found.unread = (
            f"`{given[0]}` gives no `joints`, each in the assembly file's form with its "
            "hardware, so no joint was read against it"
        )
        return found
    assemblies = print_sides.assemblies(where, named)
    placed = {one: _entries(where, one) for one in assemblies}
    to_read: list[tuple[Joint, dict[str, Any]]] = []
    for k, entry in enumerate(entries):
        name = _id(entry, k) if isinstance(entry, dict) else f"joint {k}"
        between = entry.get("between") if isinstance(entry, dict) else None
        if (
            not isinstance(between, list)
            or len(between) != 2
            or not all(isinstance(n, str) and n for n in between)
        ):
            found.joints.append(
                Joint(
                    name,
                    (),
                    UNSURE,
                    "the skeleton's joint doesn't name the two parts it's `between`, so it can't "
                    "be read",
                )
            )
            continue
        pair = (str(between[0]), str(between[1]))
        both = next((a for a in assemblies if all(n in placed[a] for n in pair)), "")
        if both:
            files = [_file_of(both, placed[both][n]) for n in pair]
            if all(f.startswith(holds.REFERENCES) for f in files):
                found.others.append(name)
                continue
        else:
            mine = [
                (a, n)
                for a in assemblies
                for n in pair
                if n in placed[a] and not _file_of(a, placed[a][n]).startswith(holds.REFERENCES)
            ]
            if not mine:
                found.others.append(name)
                continue
            assembly, part = mine[0]
            other = next(n for n in pair if n != part)
            found.joints.append(
                Joint(
                    name,
                    pair,
                    UNREAD,
                    f"`{other}` isn't placed by the run's assembly file `{assembly}`, where "
                    f"`{part}` is, and `fit-bed` reads a joint's two sides together: give "
                    f"`{other}` a part entry, its file where it sits",
                    assembly=assembly,
                )
            )
            continue
        none = _hardware(entry)
        joint = Joint(name, pair, UNREAD, none, assembly=both)
        if none:
            found.joints.append(joint)
            continue
        stated = {k: entry[k] for k in FIELDS if k in entry}
        try:
            bench_assembly._joint(stated, list(pair))
        except NoAnswer as exc:
            joint.status = UNSURE
            joint.why = f"the skeleton's joint isn't one the bench can read: {exc}"
            found.joints.append(joint)
            continue
        joint.given = stated
        found.joints.append(joint)
        to_read.append((joint, {n: placed[both][n] for n in pair}))
    for k, (joint, parts) in enumerate(to_read):
        _fit_bed(box, where, kept, joint, parts, k)
    return found


def _fit_bed(
    box: Box, where: Path, kept: Path, joint: Joint, parts: dict[str, dict[str, Any]], k: int
) -> None:
    """`fit-bed` on the joint's two parts, placed as the run places them, and the joint as the
    skeleton gives it: written beside the run's assembly file, read, kept, and taken away so no
    later reading takes it for the run's."""
    folder = PurePosixPath(joint.assembly).parent
    name = folder / f"{WRITTEN}-{k}.json"
    if (where / name.as_posix()).exists():
        name = folder / f"{WRITTEN}-{k}-{uuid.uuid4().hex[:8]}.json"
    written = {
        "parts": [
            {f: entry[f] for f in PART_FIELDS if f in entry} for entry in parts.values()
        ],
        "joints": [joint.given],
    }
    target = where / name.as_posix()
    target.write_text(json.dumps(written, indent=1), encoding="utf-8")
    kept.mkdir(parents=True, exist_ok=True)
    # Beside the reading's own record, `joint-K.json`, under the name it was read by.
    (kept / f"{WRITTEN[1:]}-{k}.json").write_text(json.dumps(written, indent=1), encoding="utf-8")
    joint.kept = f"{kept.name}/{WRITTEN[1:]}-{k}.json"
    joint.command = shlex.join(["fit-bed", name.as_posix()])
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
    _judged(joint, why, numbers or {})


def _judged(joint: Joint, why: str, numbers: dict[str, Any]) -> None:
    """What a joint comes to from `fit-bed`'s answer on it: its pocket's or its channel's rows,
    one a bolt, each with whether it fits. The bed's own reading of the parts isn't the joint's."""
    said = why[:WHY_CHARS]
    where = "channels" if joint.given.get("channel") is not None else "pockets"
    rows = (numbers.get(where) or {}).get("+".join(joint.between))
    bolts = len(joint.given.get("at") or [])
    if joint.verdict not in ("OK", "FAIL", "DISAGREE"):
        joint.status, joint.why = UNSURE, f"`fit-bed` had no answer for it: {said}"
        return
    # Its two methods may disagree on a part against the bed alone, which isn't the joint's.
    if joint.verdict == "DISAGREE" and "+".join(joint.between) in why:
        joint.status = UNSURE
        joint.why = f"`fit-bed`'s two methods disagree on it: {said}"
        return
    if not isinstance(rows, list) or len(rows) != bolts:
        joint.status = UNSURE
        joint.why = f"`fit-bed` gave no reading of its {bolts} bolt(s) under `{where}`: {said}"
        return
    joint.bolts = [r for r in rows if isinstance(r, dict)]
    for row in joint.bolts:
        if row.get("fits") is True:
            continue
        joint.lacks += _lacks(joint, row, where)
    if any(row.get("fits") is not True for row in joint.bolts):
        joint.status = DOESNT
        joint.why = "; ".join(joint.lacks) + f". `fit-bed` says: {said}"
    else:
        joint.status = SEATS
        joint.why = "; ".join(_seated(joint, row, where) for row in joint.bolts)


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
        if end.get("side") and end.get("faces_up") is False:
            found.append(
                f"{at}: in `{part}`, laid on its {end.get('side')} face, the channel doesn't open "
                "up, so it needs support"
            )
    return found or [f"{at}: `fit-bed` reads its channel as not fitting"]


def _seated(joint: Joint, row: dict[str, Any], where: str) -> str:
    """A bolt whose hardware seats, in words."""
    at = f"the bolt at {_spot(row)}"
    if where == "pockets":
        across, play = _number(row.get("across_flats_mm")), _number(row.get("play_mm"))
        return (
            f"{at}: the nut {row.get('nut')} goes into its pocket in `{row.get('part')}`, "
            f"{across or 0:.3f} mm across its flats, {play or 0:.3f} mm of play a side as the "
            f"skeleton gives; the washer {joint.given.get('washer')} under the head isn't read, "
            "as `fit-bed` reads a washer's seat only on a channel's walls"
        )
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


def said(found: Read | None, only_failing: bool = False) -> list[str]:
    """Each joint, worst first: what doesn't seat, what can't be told, what seats, and what
    wasn't read, with the joints that are other runs'."""
    if found is None:
        return []
    order = (DOESNT, UNSURE, SEATS, UNREAD)
    joints = sorted(found.joints, key=lambda one: order.index(one.status))
    if only_failing:
        return [_line(one) for one in joints if one.status == DOESNT]
    lines = [f"From `{found.skeleton}`:" if found.skeleton else "No skeleton was read:"]
    if found.unread:
        lines.append(f"- none read: {found.unread}.")
    lines += [_line(one) for one in joints]
    if found.skeleton and not found.unread and not found.joints:
        lines.append(
            "- none read: no joint of the skeleton's is between parts the run's assembly file "
            "places by name, one of them its own. Name each part in the assembly file as the "
            "skeleton names it"
        )
    if found.others:
        lines.append(
            "- other runs' joints, between parts this run's assembly file doesn't place as its "
            "own: " + ", ".join(f"`{n}`" for n in found.others)
        )
    return lines


def at_stop(found: Read | None) -> list[str]:
    """The joints under their heading, for a person at a stop."""
    if found is None:
        return []
    return [
        f"## {HEADING}",
        "",
        "The harness wrote each joint's two parts, placed as the run's assembly file places them, "
        "with the joint's hardware as the skeleton gives it, and read them with `fit-bed`: the "
        "nut in its pocket, or the bolt in its channel with each washer on its wall, as an "
        "assembly run reads them. It doesn't read the parts under load.",
        "",
        *said(found),
        "",
    ]
