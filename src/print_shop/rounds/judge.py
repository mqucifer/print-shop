"""The harness's own check at `done`: the model's word and a tool's success don't count.

As `cad_eval`'s judging (its "race review of #41"): the script runs again from a clean start in a
fresh container over a plain copy of the working directory, with no links and nothing a run left
behind, and every piece of geometry outside `references/` taken away first. Then each need's bench
command runs in another fresh container, where no model code has run. `params` is the one exception
that runs the script by its nature, so it gets a scratch copy, and its reading is only as good as
its own second check.

What's kept for a round: the run's output, what the script wrote, and each reading's text and
numbers.

An eye need's pick holds only for what it saw. The sheet's files are held by what they contain, and
the clean run has to leave the same, with some of it in the `part`. Otherwise the need is asked
again, since a pick on an older design says nothing of this one.

**Or by geometry, where the bytes alone differ** (mqucifer/print-shop#180). On eval-organic-3 a
clean run's `pieces build` wrote two pane files with another 17th digit in a line's point, so a
stand-in's pick of the finished suncatcher didn't hold, and the model spent about 17 calls
testing its own pipeline. `pieces build` now writes the same bytes every time; this is the
second guard, for any other way the same part comes out written differently. Where a picked
file's hash isn't among what the clean run left, and the clean run left a file of the same name,
the bench reads both (`bench/solids.py`): each solid's volume, area, centre of mass and box, and
each face's kind, area and centre. Where every figure agrees to arithmetic's noise
(`limits.ARITHMETIC`: a millionth of a mm, or of a volume or area), the pick holds, and the
reading says it was held by geometry. Any change to the geometry moves one of them, and breaks
the hold as before.
"""

from __future__ import annotations

import json
import platform
import re
import shlex
import shutil
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from print_shop.bench import host
from print_shop.bench.limits import ARITHMETIC
from print_shop.bench.solids import MARK as SOLIDS_MARK
from print_shop.rounds.box import Box, Ran, Unanswered, answered
from print_shop.rounds.needs import (
    BED,
    GEOMETRY,
    UNSURE,
    Need,
    Reading,
    bed_reading,
    judge,
    read_argv,
)
from print_shop.rounds.paths import (
    content_hash,
    copy_plain,
    geometry_hashes,
    inside,
    read_bytes_inside,
    walk_plain,
)
from print_shop.rounds.tools import SAVED, recorded

REFERENCES = "references"
#: Who made a pick: `pick.json`'s `by`, the Sponsor or a named stand-in.
SPONSOR = "sponsor"
STAND_IN = "stand-in:"
TEXT_KEPT = 200_000
NOT_IN_A_NAME = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass
class Judgement:
    script: str
    code: int
    seconds: float
    tail: str
    readings: list[Reading] = field(default_factory=list)
    timed_out: bool = False
    part_missing: list[str] = field(default_factory=list)
    # What the clean run left, each piece of geometry by what it holds.
    left: dict[str, str] = field(default_factory=dict)
    # A tweak's part held to the approved one outside its regions (`tweaks.py`,
    # mqucifer/print-shop#451): whether it held, and the reading. None outside a tweak, or where
    # the clean run left nothing to hold.
    outside: dict[str, Any] | None = None
    outside_held: bool = True

    @property
    def met(self) -> bool:
        return (
            self.code == 0
            and not self.part_missing
            and self.outside_held
            and all(r.passed for r in self.readings)
        )

    def plain(self) -> dict[str, Any]:
        return {
            "script": self.script,
            "code": self.code,
            "seconds": self.seconds,
            "timed_out": self.timed_out,
            "met": self.met,
            "part_missing": self.part_missing,
            "left": self.left,
            **({"outside": self.outside} if self.outside is not None else {}),
            "tail": self.tail,
            "readings": [
                {k: v for k, v in r.__dict__.items() if k not in ("text", "record")}
                for r in self.readings
            ],
        }


def clean_copy(work: Path, target: Path) -> None:
    """What a clean start has: the working directory's plain files, less what runs make, and less
    all geometry outside `references/`, which the script has to make again."""
    copy_plain(work, target, skip_made=True)
    for name in walk_plain(target):
        if name.suffix.lower() in GEOMETRY and name.parts[0] != REFERENCES:
            (target / name).unlink()


def run_clean(box: Box, work: Path, script: str, into: Path) -> Judgement:
    clean_copy(work, into)
    ran = box.python(script, where=into)
    return Judgement(script, ran.code, ran.seconds, ran.output[-8000:], timed_out=ran.timed_out)


def stopped(ran: Ran) -> str:
    """Where a container was stopped rather than answering, as words: past its time limit,
    killed, at its memory. Read from how it ran, never from what it printed."""
    if ran.timed_out:
        return "it was stopped past its time limit"
    if ran.code == host.KILLED:
        return "it was killed" + (", at its memory" if ran.met is not None else "")
    if ran.met is not None:
        return "it met its memory"
    return ""


@dataclass
class Answer:
    """A bench command's answer, as a reading is judged from it, with the files it ran on (their
    `folder_hash`) and the call it was read at. `earlier` is one an earlier process of the run
    read, before the resume (mqucifer/print-shop#492)."""

    files: str
    at_call: int
    code: int
    output: str
    record: dict[str, Any] | None
    earlier: bool = False


@dataclass
class Again:
    """What a read of the files as they stand may answer from (mqucifer/print-shop#482): `last`
    is the run's own, each command's last answer by its words as the box runs them, and `files`
    the hash of every file the copy holds, which is every file a command there can read, an
    assembly file's parts and all. A command whose last answer ran on files of the same hashes
    isn't run again. On an assembly run a refused `needs` read whole-assembly `load`s for hours,
    and the next `needs` read them all again on the same files.

    `kept` is where the run keeps `last` in its folder, written again at each new answer, so a
    resumed run reads none of them again (`ANSWERS`, mqucifer/print-shop#492)."""

    last: dict[tuple[str, ...], Answer]
    files: str
    at_call: int
    kept: Path | None = None


#: The run's answers, in its folder, each by its key (`_key`): what a resumed run starts its
#: `Again.last` from (mqucifer/print-shop#492). A pick on an assembly run restated the load needs
#: and the run was resumed to settle them: `needs` read each old whole-assembly `load` again, for
#: up to an hour each, on the files it had read them on hours before.
ANSWERS = "answers.json"


def _lasting(key: tuple[str, ...]) -> bool:
    """Whether an answer by this key holds past its process: its image is known by its id, and
    the bench code by a commit with nothing changed since. A changed checkout says `+changes`
    whatever the change, so one such process's answer says nothing of the next's code."""
    image_id, code = key[1], key[2]
    return image_id != str(None) and code != "unknown" and not code.endswith("+changes")


def answers_kept(path: Path) -> dict[tuple[str, ...], Answer]:
    """The answers a run kept in its folder (`ANSWERS`), each as read before the resume. Where
    the file can't be read, or isn't of this shape, or an answer in it isn't, that's read again:
    never a run that can't resume."""
    try:
        kept = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    answers = kept.get("answers") if isinstance(kept, dict) else None
    if not isinstance(answers, list):
        return {}
    found: dict[tuple[str, ...], Answer] = {}
    for one in answers:
        try:
            key = tuple(str(word) for word in one["key"])
            record = one.get("record")
            answer = Answer(
                str(one["files"]),
                int(one["at_call"]),
                int(one["code"]),
                str(one["output"]),
                record if isinstance(record, dict) else None,
                earlier=True,
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        if len(key) > 2 and _lasting(key):
            found[key] = answer
    return found


def keep_answers(path: Path, last: dict[tuple[str, ...], Answer]) -> None:
    """Each answer that holds past its process (`_lasting`), written whole into the run's folder,
    by way of a file beside it so a process killed mid-write leaves the last one."""
    kept = [
        {
            "key": list(key),
            "files": one.files,
            "at_call": one.at_call,
            "code": one.code,
            "output": one.output,
            "record": one.record,
        }
        for key, one in last.items()
        if _lasting(key)
    ]
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    temporary.write_text(json.dumps({"answers": kept}), encoding="utf-8")
    temporary.replace(path)


def _keep(kept: Path, need: Need, output: str, record: dict[str, Any] | None) -> None:
    """A reading's answer, kept by its need: the text, and the record where there's one."""
    kept.mkdir(parents=True, exist_ok=True)
    (kept / f"{need.id}.txt").write_text(output[-TEXT_KEPT:], encoding="utf-8")
    if record is not None:
        (kept / f"{need.id}.json").write_text(json.dumps(record, indent=1), encoding="utf-8")


def _key(box: Box, need: Need, judged: Path) -> tuple[str, ...]:
    """What `Again` keeps an answer by: the image it runs in and the bench code's version, as
    the container gets both, the machine it's read from, and the need's command as the box runs
    it, placed by the run's assembly file or its own bench calls as well as by its files
    (`placing.py`). A rebuilt image, changed bench code or another machine reads it again."""
    words = read_argv(need)
    placing = getattr(box, "placing", None)
    placed = placing(list(words), judged) if placing is not None else words
    image = host.image_for(placed)
    return (image, str(host.image_id(image)), host.code_version(), platform.node(), *placed)


def read_free(
    box: Box, need: Need, judged: Path, kept: Path, again: Again | None = None
) -> Reading | None:
    """A bench need's reading where it costs no bench call, or None: a file its command names
    isn't there, or, with `again`, its command was read before on the same files, judged from
    that answer and saying so (mqucifer/print-shop#482)."""
    missing = [f for f in need.files() if not (judged / f).is_file() or inside(judged, f) is None]
    if missing:
        named = ", ".join(missing)
        return Reading(need.id, "bench", False, f"there's no {named}: a clean run has to leave it")
    if again is None:
        return None
    was = again.last.get(_key(box, need, judged))
    if was is None or was.files != again.files:
        return None
    reading = judge(need, was.code, was.output, was.record)
    before = ", before the resume" if was.earlier else ""
    reading.why += (
        f" (as read at call {was.at_call}{before}: nothing it can read has changed since)"
    )
    _keep(kept, need, was.output, was.record)
    reading.text = SAVED.sub(f"saved: readings/{need.id}.txt and .json", was.output)
    return reading


def read_need(
    box: Box, need: Need, judged: Path, kept: Path, again: Again | None = None
) -> Reading:
    """One bench need's check, in a fresh container, its answer kept. With `again`, a command
    read before on the same files is judged from that answer, and says so."""
    free = read_free(box, need, judged, kept, again)
    if free is not None:
        return free
    words = read_argv(need)
    key = _key(box, need, judged) if again is not None else ()
    out = f".judge-{uuid.uuid4().hex[:12]}"
    argv = ["--out", out, *words]
    where = judged
    scratch: Path | None = None
    if need.argv()[0] == "params":
        scratch = judged.parent / out
        copy_plain(judged, scratch)
        where = scratch
    try:
        ran = box.bench(argv, where=where)
        record = recorded(ran.output, where)
        reading = judge(need, ran.code, ran.output, record)
        reading.seconds = ran.seconds
        reading.stopped = stopped(ran)
        _keep(kept, need, ran.output, record)
        reading.text = SAVED.sub(f"saved: readings/{need.id}.txt and .json", ran.output)
        # Only an answer the bench gave to its end: one stopped by its container, or a command
        # that couldn't run, is cheap to ask again or may answer next time.
        if again is not None and not reading.stopped and ran.code != 3:
            again.last[key] = Answer(again.files, again.at_call, ran.code, ran.output, record)
            if again.kept is not None:
                keep_answers(again.kept, again.last)
    finally:
        if scratch is not None:
            shutil.rmtree(scratch, ignore_errors=True)
        shutil.rmtree(where / out, ignore_errors=True)
    return reading


@dataclass
class Standing:
    """A check the harness runs on a file whatever the needs say. `unsure` is the bench having no
    answer to rely on, said, and taken as neither a pass nor a fail."""

    check: str
    file: str
    command: str
    passed: bool
    unsure: bool
    verdict: str
    why: str
    numbers: dict[str, Any] = field(default_factory=dict)

    @property
    def failed(self) -> bool:
        return not self.passed and not self.unsure

    def plain(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if k != "numbers"}


#: Every file to be printed is read by `thin`, at the nozzle's width: on `cup-1` two panes the
#: Sponsor found too thin in Orca passed every need, as no need ran `thin` on a pane.
PRINTABLE = "printable"


def printable(box: Box, files: list[str], where: Path, kept: Path) -> list[Standing]:
    """`thin` on each file, each in a fresh container."""
    found = []
    for name in files:
        command = f"thin {shlex.quote(name)}"
        need = Need(
            f"thin-{NOT_IN_A_NAME.sub('_', name)}"[:80],
            "nothing narrower than the nozzle",
            "derived",
            "bench",
            command=command,
            verdicts=["OK"],
        )
        reading = read_need(box, need, where, kept)
        unsure = reading.verdict in UNSURE or reading.exit in (2, 3) or not reading.verdict
        # The bench's own words, which say where and how thin, over the need's "must be OK".
        said = str((reading.record or {}).get("why") or "")
        why = f"{reading.verdict}: {said}" if reading.verdict and said else reading.why
        found.append(
            Standing(
                PRINTABLE,
                name,
                command,
                reading.passed,
                unsure and not reading.passed,
                reading.verdict,
                why,
                dict((reading.record or {}).get("numbers") or {}),
            )
        )
    return found


#: The files the bench reads by their solids: what `shapes.load` reads.
BY_SOLIDS = (".step", ".stp", ".stl")
#: Where the bench writes what it read of each file's solids, in its scratch folder.
SOLIDS_ANSWER = "solids.json"
#: A pick's files are compared by their solids' figures rounded to this many places, to put
#: their solids and faces in the same order; each figure is then held to arithmetic's noise.
ORDER_PLACES = 4


@dataclass
class ByGeometry:
    """A picked file whose bytes a clean run didn't leave, read against the file of its name that
    it did: `same` where every figure agrees, and what's said of it either way."""

    same: bool
    why: str
    #: How it holds: by its geometry, or as a tweak's file changed only where its stop didn't
    #: show (`tweaks.py`, mqucifer/print-shop#451).
    how: str = "geometry"


#: A file a tweak changed only inside its regions, which the pick's stop didn't show.
BY_TWEAK = "tweak"


class Held(Protocol):
    """What a tweak's comparison outside its regions came to: whether it held, and the reading."""

    @property
    def held(self) -> bool: ...

    def plain(self) -> dict[str, Any]: ...


class Tweaking(Protocol):
    """A tweak round's own part of `done` (`tweaks.Check`, mqucifer/print-shop#451): the part
    held to the approved one outside the regions, a bench need whose files didn't change kept as
    it read at approval, and a picked file changed only inside the regions held where the pick's
    stop didn't show them."""

    def compare(self, box: Box, judged: Path, left: dict[str, str]) -> Held: ...

    def kept(self, need: Need, judged: Path, left: dict[str, str]) -> Reading | None: ...

    def held(self, pick: dict[str, Any], left: dict[str, str]) -> dict[str, ByGeometry]: ...


class Keeping(Protocol):
    """An assembly run's first `done`s after a given part was approved again
    (`by_approval.Reread`, mqucifer/print-shop#452): a bench need that touches no part changed
    since keeps its reading from the round read before."""

    def kept(self, need: Need, judged: Path, left: dict[str, str]) -> Reading | None: ...


#: Each need's reading where the part changed outside a tweak's regions: nothing else is read.
NOT_READ_OUTSIDE = (
    "not read: the part changed outside the tweak's regions, so nothing else was read this round"
)


def _agree(was: float, now: float, by_size: bool) -> bool:
    """Two figures of one thing, the same to arithmetic's noise: a millionth of a mm for a length,
    and a millionth of itself for a volume or an area."""
    noise = ARITHMETIC * max(abs(was), abs(now), 1.0) if by_size else ARITHMETIC
    return abs(was - now) <= noise


def _point(p: list[float]) -> str:
    return "(" + ", ".join(f"{v:.4f}" for v in p) + ")"


def same_geometry(was: dict[str, Any], now: dict[str, Any]) -> str | None:
    """None where two readings of a file's solids (`bench/solids.py`) are the same geometry, or
    the first thing that differs."""
    for one, what in ((was, "the picked file"), (now, "the clean run's")):
        if "solids" not in one:
            return f"{what} couldn't be read for its solids: {one.get('unread') or 'no answer'}"
    a, b = was["solids"], now["solids"]
    if len(a) != len(b):
        return f"it was picked as {len(a)} solid(s), and is {len(b)}"

    def order(solid: dict[str, Any]) -> tuple[float, ...]:
        return tuple(round(v, ORDER_PLACES) for v in [*solid["centre"], solid["volume"]])

    def face_order(face: list[Any]) -> tuple[Any, ...]:
        return (face[0], *[round(v, ORDER_PLACES) for v in [*face[2], face[1]]])

    for k, (x, y) in enumerate(zip(sorted(a, key=order), sorted(b, key=order), strict=True)):
        named = f"solid {k + 1}" if len(a) > 1 else "its solid"
        figures = [
            ("volume", True, x["volume"], y["volume"], "mm³"),
            ("area", True, x["area"], y["area"], "mm²"),
        ]
        figures += [
            (f"centre's {c}", False, u, v, "mm")
            for c, u, v in zip("xyz", x["centre"], y["centre"], strict=True)
        ]
        for end, low_high_x, low_high_y in zip(("least", "most"), x["box"], y["box"], strict=True):
            figures += [
                (f"box's {end} {c}", False, u, v, "mm")
                for c, u, v in zip("xyz", low_high_x, low_high_y, strict=True)
            ]
        for what, by_size, u, v, unit in figures:
            if not _agree(u, v, by_size):
                return f"{named}'s {what} is {v:.6g} {unit}, where it was {u:.6g}"
        if len(x["faces"]) != len(y["faces"]):
            return f"{named} has {len(y['faces'])} faces, where it had {len(x['faces'])}"
        ordered = sorted(x["faces"], key=face_order), sorted(y["faces"], key=face_order)
        for fx, fy in zip(*ordered, strict=True):
            if (
                fx[0] != fy[0]
                or not _agree(fx[1], fy[1], True)
                or not all(_agree(u, v, False) for u, v in zip(fx[2], fy[2], strict=True))
            ):
                return (
                    f"{named}'s faces differ: a {str(fx[0]).lower()} face of {fx[1]:.4f} mm² at "
                    f"{_point(fx[2])} is a {str(fy[0]).lower()} of {fy[1]:.4f} mm² at "
                    f"{_point(fy[2])}"
                )
    return None


def by_geometry(
    box: Box,
    pick: dict[str, Any],
    left: dict[str, str],
    judged: Path,
    asks: Path | None,
) -> dict[str, ByGeometry]:
    """Each file of a pick whose bytes the clean run didn't leave, where it left a file of that
    name, and the ask kept the picked copy: the two read by the bench for their solids, in a
    container, and compared here. A file that couldn't be compared isn't here, and so doesn't
    hold."""
    seen = pick.get("files") or {}
    now = set(left.values())
    changed = sorted(
        name
        for name, sha in seen.items()
        if sha not in now and name in left and Path(name).suffix.lower() in BY_SOLIDS
    )
    if not changed or asks is None or pick.get("ask") is None:
        return {}
    kept = asks / str(pick["ask"]) / "variants" / str(pick.get("pick"))
    scratch = judged.parent / f"held-{uuid.uuid4().hex[:8]}"
    pairs: dict[str, tuple[str, str]] = {}
    try:
        for i, name in enumerate(changed):
            copy = kept / Path(name).name
            if not copy.is_file() or content_hash(name, copy.read_bytes()) != seen[name]:
                continue
            suffix = Path(name).suffix.lower()
            scratch.mkdir(parents=True, exist_ok=True)
            pairs[name] = (f"picked-{i}{suffix}", f"now-{i}{suffix}")
            shutil.copyfile(copy, scratch / pairs[name][0])
            (scratch / pairs[name][1]).write_bytes(read_bytes_inside(judged, name))
        if not pairs:
            return {}
        request = {"files": [f for pair in pairs.values() for f in pair], "answer": SOLIDS_ANSWER}
        ran = box.helper("solids", [json.dumps(request)], timeout=600, where=scratch)
        try:
            read = answered(ran, SOLIDS_MARK, scratch).get("files") or {}
        except Unanswered as exc:
            return {
                name: ByGeometry(False, f"its geometry couldn't be read to compare: {exc}")
                for name in pairs
            }
        found: dict[str, ByGeometry] = {}
        for name, (was, is_now) in pairs.items():
            differs = same_geometry(read.get(was) or {}, read.get(is_now) or {})
            if differs is None:
                count = len(read[was]["solids"])
                found[name] = ByGeometry(
                    True,
                    f"{name}'s bytes aren't what was picked, and its geometry is: its {count} "
                    "solid(s), each by its volume, area, centre and box, and each face by its "
                    "kind, area and centre, to arithmetic's noise",
                )
            else:
                why = f"{name}'s geometry isn't what was picked: {differs}"
                found[name] = ByGeometry(False, why)
        return found
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def not_what_it_saw(
    pick: dict[str, Any],
    left: dict[str, str],
    part: list[str] | None,
    geometry: dict[str, ByGeometry] | None = None,
) -> str | None:
    """Why a pick doesn't hold for what a clean run left, or None if it does. A file in
    `geometry` that's the same holds by it (`by_geometry`)."""
    seen = pick.get("files")
    if not seen:
        return "it holds no record of the files on its sheet"
    now = set(left.values())
    held = {name for name, one in (geometry or {}).items() if one.same}
    changed = sorted(name for name, sha in seen.items() if sha not in now and name not in held)
    if changed:
        why = f"{', '.join(changed)} changed since, or a clean run didn't leave it"
        differs = [
            (geometry or {})[name].why for name in changed if name in (geometry or {})
        ]
        return why + (f" ({'; '.join(differs)})" if differs else "")
    if part and not (
        set(seen.values()) & {left.get(name) for name in part} or held & set(part)
    ):
        return f"none of `part` ({', '.join(part)}) was on its sheet"
    return None


def eye_reading(
    need: Need,
    picks: dict[str, dict[str, Any]],
    left: dict[str, str],
    part: list[str] | None = None,
    geometry: dict[str, ByGeometry] | None = None,
) -> Reading:
    """An eye need passes on a pick that saw these files, and on nothing else. A stand-in's passes
    it too, so a run can be proved with no Sponsor there, and its reading says who it was."""
    pick = picks.get(need.id)
    if pick is None:
        why = (
            f"this is for the Sponsor's eye ({need.look_for}): `ask`, naming it in `need` with "
            "every other eye need its sheet answers"
        )
        return Reading(need.id, "eye", False, why)
    reason = pick.get("reason")
    if pick.get("by") == SPONSOR:
        who = "the Sponsor"
    else:
        who = f"a stand-in for the Sponsor ({str(pick.get('by'))[len(STAND_IN) :].strip()})"
    stale = not_what_it_saw(pick, left, part, geometry)
    if stale is not None:
        why = (
            f"{who} picked {pick['pick']} at ask {pick.get('ask')}, and that pick doesn't hold: "
            f"{stale}. It's asked again: `ask`, naming it in `need` with every other eye need its "
            "sheet answers"
        )
        return Reading(need.id, "eye", False, why)
    held = [one.why for one in (geometry or {}).values() if one.same and one.how != BY_TWEAK]
    kept = [one.why for one in (geometry or {}).values() if one.same and one.how == BY_TWEAK]
    said = f"{who} picked {pick['pick']}: {reason}"
    if held:
        said += ". It holds by geometry: " + "; ".join(held)
    if kept:
        said += ". Kept for the tweak: " + "; ".join(kept)
    return Reading(need.id, "eye", True, said)


def check(
    box: Box,
    work: Path,
    script: str,
    needs: list[Need],
    picks: dict[str, dict[str, Any]],
    round_dir: Path,
    part: list[str] | None = None,
    on_bed: dict[str, str] | None = None,
    asks: Path | None = None,
    tweak: Tweaking | None = None,
    keep: Keeping | None = None,
) -> Judgement:
    """`done`, as the harness runs it. A script that fails leaves every bench need unread, and a
    part a clean run didn't leave isn't met, whatever the needs read. A bed need is read against
    `done`'s `on_bed` (mqucifer/print-shop#73). In a tweak round the part is first held to the
    approved one outside the tweak's regions, and where it changed there nothing else is read;
    a bench need whose files didn't change keeps its reading (mqucifer/print-shop#451). After a
    given part's re-approval, a need that doesn't touch it keeps its reading too
    (mqucifer/print-shop#452)."""
    judged = round_dir / "judged"
    judgement = run_clean(box, work, script, judged)
    judgement.part_missing = [
        f for f in part or [] if not (judged / f).is_file() or inside(judged, f) is None
    ]
    (round_dir / "run.txt").write_text(judgement.tail, encoding="utf-8")
    # Before any check runs, as `panes` writes geometry of its own.
    judgement.left = geometry_hashes(judged)
    if tweak is not None and judgement.code == 0 and not judgement.part_missing:
        outside = tweak.compare(box, judged, judgement.left)
        judgement.outside, judgement.outside_held = outside.plain(), outside.held
    # A picked file the clean run wrote differently, read for its geometry once a pick.
    compared: dict[tuple[Any, Any], dict[str, ByGeometry]] = {}
    for need in needs:
        if not judgement.outside_held:
            judgement.readings.append(Reading(need.id, need.by, False, NOT_READ_OUTSIDE))
        elif need.by == "eye":
            pick = picks.get(need.id)
            geometry: dict[str, ByGeometry] = {}
            if pick is not None:
                key = (pick.get("ask"), pick.get("pick"))
                if key not in compared:
                    by_bytes = by_geometry(box, pick, judgement.left, judged, asks)
                    # A file the same by its geometry holds so first; one that isn't may hold
                    # as a tweak's, changed where the pick's stop didn't show.
                    held = tweak.held(pick, judgement.left) if tweak is not None else {}
                    same = {k: v for k, v in by_bytes.items() if v.same}
                    compared[key] = {**by_bytes, **held, **same}
                geometry = compared[key]
            judgement.readings.append(eye_reading(need, picks, judgement.left, part, geometry))
        elif need.by == BED:
            judgement.readings.append(bed_reading(need, on_bed or {}, part))
        elif judgement.code != 0:
            why = f"the script didn't finish from a clean start: exit {judgement.code}"
            judgement.readings.append(Reading(need.id, "bench", False, why))
        else:
            kept = (
                tweak.kept(need, judged, judgement.left)
                if tweak is not None
                else keep.kept(need, judged, judgement.left)
                if keep is not None
                else None
            )
            judgement.readings.append(
                kept if kept is not None else read_need(box, need, judged, round_dir / "readings")
            )
    (round_dir / "judgement.json").write_text(
        json.dumps(judgement.plain(), indent=1), encoding="utf-8"
    )
    return judgement
