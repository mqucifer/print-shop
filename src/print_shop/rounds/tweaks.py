"""A tweak round: an approved part changed in named regions only (mqucifer/print-shop#451).

An approved part often needs a small, local change after approval: a slot widened for a washer, a
hole moved a millimetre. The Sponsor, 2026-12-02: "Tweaks will always be needed". A whole design
round for one feature is slow, and risks the model reworking what was already approved. So
`scripts/rounds.py tweak RUN --change FILE --region BOX... --by WHO` starts a short round from the
run's approved files and its build script, never from scratch:

- **A region is the Sponsor's to make large.** Each region's share of the part's volume is read
  at the start; one over `Limits.tweak_region_share` is refused unless the Sponsor asked for it
  (`--by sponsor`), as a box round the whole part would hold nothing. Each share is said at the
  stop.
- **Only the regions may change.** At `done` each part file the clean run left is held to its
  approved copy outside every region, by the bench (`bench/regions.py`): OCCT's `common` and `cut`
  of the two, by volume, every face matched with one of the other's, and points on every face and
  along every edge read against its match. Any difference there isn't met, saying where, and
  nothing else is read that round.
- **Only the needs whose checks touch a region are read again.** A check reads its files whole,
  so it touches a region where it reads a file that changed: the change is inside the regions.
  A bench need whose every file is as approved keeps its reading at approval, said as kept. Any
  need the harness can't tell so of, `params`, one naming no file, one reading a file that isn't
  geometry, one placed by an assembly, or one whose command moved since, is read again.
- **A look pick holds where its stop didn't show the change.** A picked file changed only inside
  the regions, where the pick's stop drew none of the regions it changed in, is kept, said kept.
  A real tweak found every eye pick going stale though only a bolt seat changed. A stop shows a
  region by a close-up or a cut that reaches it, or by a whole view from which any of its surface
  faces the camera unhidden by the part; there it's asked again. It's kept only where the region
  is hidden from its views or off its close-ups' frames.
- **The stop for approval shows the change:** each region before and after, close up, and the
  volumes there. Approving it supersedes the approval it started from, which stands as history
  and isn't withdrawn.
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from print_shop.bench.limits import ARITHMETIC
from print_shop.bench.regions import MARK as REGIONS_MARK
from print_shop.bench.regions import VOLUME_MM3
from print_shop.rounds import paths, transcript
from print_shop.rounds.box import Box, Unanswered, answered
from print_shop.rounds.judge import BY_TWEAK, ByGeometry
from print_shop.rounds.needs import GEOMETRY, Need, Reading, read_argv

#: A region as `--region` takes it: a box in the files' own frame, named, and for one file only
#: where it names one. The bench's `--box` is `NAME=X0,Y0,Z0,X1,Y1,Z1` too.
FORM = "[FILE:][NAME=]X0,Y0,Z0,X1,Y1,Z1"
NUMBER = r"-?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
REGION = re.compile(
    rf"(?:(?P<file>[^:=]+):)?(?:(?P<name>[A-Za-z][A-Za-z0-9_.-]*)=)?"
    rf"(?P<box>{NUMBER}(?:,{NUMBER}){{5}})"
)
#: The helper's limit, in s: each changed file is two loads and a handful of booleans.
COMPARE_S = 600
#: The heading `done`'s reply and the stop give the tweak under.
HEADING = "The tweak"
OUTSIDE_CHANGED = (
    "The part changed outside the tweak's regions, so nothing else was read: only the regions "
    "may change, and everything outside them is held to the approved part."
)
#: Said where a pick's stop showed a region its file changed in.
ASKED_AGAIN = "asked again"
#: How an eye need's reading says its pick was kept for the tweak (`judge.eye_reading`).
KEPT_PICK = "Kept for the tweak: "


@dataclass(frozen=True)
class Region:
    """A box the tweak may change inside, in the part files' own frame, as the script stores
    them: for every file, or for `file` alone where it names one."""

    name: str
    low: tuple[float, float, float]
    high: tuple[float, float, float]
    file: str = ""

    def said(self) -> str:
        spans = ", ".join(
            f"{a} {lo:g} to {hi:g}" for a, lo, hi in zip("xyz", self.low, self.high, strict=True)
        )
        where = f" of `{self.file}`" if self.file else ""
        return f"`{self.name}`{where}: {spans}"

    def plain(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "low": list(self.low),
            "high": list(self.high),
            "file": self.file,
        }

    @classmethod
    def load(cls, plain: dict[str, Any]) -> Region:
        low = tuple(float(v) for v in plain["low"])
        high = tuple(float(v) for v in plain["high"])
        return cls(str(plain["name"]), low, high, str(plain.get("file") or ""))  # type: ignore[arg-type]

    def box(self) -> list[list[float]]:
        return [list(self.low), list(self.high)]

    def applies(self, file: str) -> bool:
        return not self.file or self.file == file

    def meets(self, low: Any, high: Any) -> bool:
        """Whether a box meets this one, touching included."""
        return all(
            lo <= mine_hi and mine_lo <= hi
            for lo, hi, mine_lo, mine_hi in zip(low, high, self.low, self.high, strict=True)
        )

    def centre(self) -> tuple[float, float, float]:
        x, y, z = ((lo + hi) / 2 for lo, hi in zip(self.low, self.high, strict=True))
        return x, y, z

    def reach(self) -> float:
        """Half its largest size, and a little round it: a close-up's R that holds it whole."""
        return max(1.0, 0.6 * max(hi - lo for lo, hi in zip(self.low, self.high, strict=True)))


def region(text: str, n: int) -> Region:
    """One `--region`, the `n`th, named `R<n>` where it names none."""
    found = REGION.fullmatch(text.strip())
    if found is None:
        raise ValueError(f"a region is {FORM}, a box in the files' own frame: not {text!r}")
    values = [float(v) for v in found["box"].split(",")]
    low = tuple(min(a, b) for a, b in zip(values[:3], values[3:], strict=True))
    high = tuple(max(a, b) for a, b in zip(values[:3], values[3:], strict=True))
    if any(hi - lo <= 0 for lo, hi in zip(low, high, strict=True)):
        raise ValueError(f"the region {text!r} is flat: each of x, y and z spans something")
    name = found["name"] or f"R{n}"
    return Region(name, low, high, (found["file"] or "").strip())  # type: ignore[arg-type]


def regions_read(given: list[str], part: list[str]) -> list[Region]:
    """Each `--region`, named once each, any file it names one of the approved part's."""
    if not given:
        raise ValueError(f"a tweak names at least one region it may change: --region {FORM}")
    found = [region(text, k + 1) for k, text in enumerate(given)]
    names = [one.name for one in found]
    twice = sorted({n for n in names if names.count(n) > 1})
    if twice:
        raise ValueError(f"each region has a name of its own: {', '.join(twice)} twice")
    for one in found:
        if one.file and one.file not in part:
            named = ", ".join(f"`{f}`" for f in part)
            raise ValueError(
                f"the region `{one.name}` names `{one.file}`, which isn't a file of the approved "
                f"part ({named})"
            )
    return found


# What a stop showed


@dataclass
class Shown:
    """What an ask's sheet drew of the part: its whole views, close-ups and cuts, as `ask` gave
    them. `known` is false where neither the ask nor its call kept them."""

    views: list[str] = field(default_factory=list)
    close: list[str] = field(default_factory=list)
    cuts: list[str] = field(default_factory=list)
    known: bool = True


def _words(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(v) for v in value]
    return str(value or "").split()


def shown_by(args: dict[str, Any], views: tuple[str, ...]) -> Shown:
    """What an `ask`'s arguments drew, its views `views` where it gives none."""
    return Shown(
        views=_words(args.get("views")) or list(views),
        close=_words(args.get("close")),
        cuts=_words(args.get("cuts")),
    )


def shown_at(folder: Path, ask: int, views: tuple[str, ...]) -> Shown:
    """What the `ask`th stop drew: as `asked.json` keeps it, or for an ask from before it kept
    them, from the `ask` call whose sheet `send_ask` sent, in the run's events."""
    try:
        asked = json.loads((folder / "asks" / str(ask) / "asked.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Shown(known=False)
    kept = asked.get("shown")
    if isinstance(kept, dict):
        return Shown(
            _words(kept.get("views")), _words(kept.get("close")), _words(kept.get("cuts"))
        )
    if not asked.get("variants"):
        return Shown()
    drawn: dict[str, Any] | None = None
    sent = 0
    for event in transcript.events_of(folder / "events.jsonl"):
        if event.get("kind") != "tool" or event.get("outcome") != "ok":
            continue
        if event.get("name") == "ask":
            try:
                drawn = json.loads(str(event.get("arguments") or "{}"))
            except ValueError:
                drawn = None
        elif event.get("name") == "send_ask":
            sent += 1
            if sent == ask:
                return shown_by(drawn, views) if isinstance(drawn, dict) else Shown(known=False)
    return Shown(known=False)


def _close_meets(text: str, region: Region) -> bool:
    words = text.split(",")
    try:
        x, y, z, reach = (float(w) for w in words[:4])
    except ValueError:
        return True
    return region.meets((x - reach, y - reach, z - reach), (x + reach, y + reach, z + reach))


def _cut_meets(text: str, region: Region) -> bool:
    """Whether a cut, `z=3`, `x=50,y=20:40` or `at=X,Y,Z,normal=NX,NY,NZ,...`, passes through a
    region. A cut that can't be read is taken as passing."""
    words = [w.strip() for w in text.split(",") if w.strip()]
    if not words:
        return True
    if words[0].startswith("at="):
        given: dict[str, list[float]] = {}
        key = ""
        try:
            for word in words:
                if "=" in word:
                    key, _, value = word.partition("=")
                    given[key] = [float(value)] if ":" not in value else []
                elif key in ("at", "normal", "up"):
                    given[key].append(float(word))
        except ValueError:
            return True
        point, normal = given.get("at") or [], given.get("normal") or []
        if len(point) != 3 or len(normal) != 3:
            return True
        sides = set()
        for corner in range(8):
            at = [(region.high if corner >> k & 1 else region.low)[k] for k in range(3)]
            side = sum((a - p) * n for a, p, n in zip(at, point, normal, strict=True))
            sides.add(0 if abs(side) <= ARITHMETIC else (1 if side > 0 else -1))
        return 0 in sides or len(sides) > 1
    axes = "xyz"
    low, high = list(region.low), list(region.high)
    try:
        axis, _, value = words[0].partition("=")
        level = float(value)
        if axis not in axes:
            return True
        k = axes.index(axis)
        if not low[k] <= level <= high[k]:
            return False
        for word in words[1:]:
            other, _, span = word.partition("=")
            lo, _, hi = span.partition(":")
            j = axes.index(other)
            if float(hi) < low[j] or float(lo) > high[j]:
                return False
    except ValueError:
        return True
    return True


def showed(shown: Shown, region: Region, visible: dict[str, bool] | None) -> str:
    """How a stop showed a region of a file, in words, or empty where it didn't: a close-up that
    reaches it, a cut through it, or a whole view from which any of its surface faces the camera
    unhidden (`visible`, the bench's reading). Where what a view sees isn't known, it showed it."""
    if not shown.known:
        return "what its sheet drew wasn't kept"
    for one in shown.close:
        if _close_meets(one, region):
            return f"its close-up `{one}` reaches it"
    for one in shown.cuts:
        if _cut_meets(one, region):
            return f"its cut `{one}` passes through it"
    seeing = [v for v in shown.views if visible is None or visible.get(v, True)]
    if seeing:
        return f"its whole {', '.join(seeing)} view(s) see it, unhidden by the part"
    return ""


# The part outside the regions


@dataclass
class Compared:
    """One changed file's approved copy against the clean run's, by the bench: `read` is its
    answer, or `unread` why there's none."""

    file: str
    read: dict[str, Any] = field(default_factory=dict)
    unread: str = ""

    @property
    def same(self) -> bool:
        """Nothing removed or added outside the regions past `VOLUME_MM3`, every face and edge
        matched, and no point off its match."""
        if self.unread:
            return False
        outside, points = self.read["outside"], self.read["points"]
        return (
            float(outside["removed_mm3"]) <= VOLUME_MM3
            and float(outside["added_mm3"]) <= VOLUME_MM3
            and all(
                not self.read[kind]["unmatched_before"] and not self.read[kind]["unmatched_after"]
                for kind in ("faces", "edges")
            )
            and not points["off_after"]
            and not points["off_before"]
        )

    def changed_in(self) -> list[str]:
        """The regions it changed in, by volume."""
        return [
            one["name"]
            for one in self.read.get("regions") or []
            if float(one["removed_mm3"]) > VOLUME_MM3 or float(one["added_mm3"]) > VOLUME_MM3
        ]

    def where(self) -> list[str]:
        """Where it differs outside the regions, in words."""
        if self.unread:
            return [f"`{self.file}` couldn't be compared outside the regions: {self.unread}"]
        outside, points = self.read["outside"], self.read["points"]
        lines = []
        for key, what in (("removed", "the approved part had, and the tweak hasn't"),
                          ("added", "the tweak has, and the approved part hadn't")):  # fmt: skip
            volume = float(outside[f"{key}_mm3"])
            if volume > VOLUME_MM3:
                lines.append(
                    f"`{self.file}`: {volume:.3f} mm³ {what}, outside the regions, "
                    f"within {_span(outside.get(f'{key}_at'))}"
                )
        sides = (
            ("approved_unmatched", "unmatched_before", "approved part's", "tweak"),
            ("tweak_unmatched", "unmatched_after", "tweak's", "approved part"),
        )
        for kind, size in (("faces", "mm²"), ("edges", "mm")):
            for key, counted, whose, other in sides:
                count = self.read[kind][counted]
                if not count:
                    continue
                first = self.read[kind][key][0]
                lines.append(
                    f"`{self.file}`: {count} of the {whose} {kind} outside the regions match none "
                    f"of the {other}'s, the first a {str(first['kind']).lower()} "
                    f"{kind[:-1]} of {float(first['size']):.4f} {size} at {_point(first['at'])}"
                )
        ways = (
            ("approved_off_tweak", "off_after", "of the approved surface lie off the tweak's"),
            ("tweak_off_approved", "off_before", "of the tweak's surface lie off the approved"),
        )
        for key, counted, what in ways:
            count = points[counted]
            if not count:
                continue
            first = points[key][0]
            far = f"{first['mm']:.4f} mm" if first["mm"] is not None else "an unread distance"
            lines.append(
                f"`{self.file}`: {count} point(s) {what}, outside the regions, the farthest "
                f"{far} off at {_point(first['at'])}"
            )
        return lines or [f"`{self.file}` differs outside the regions"]

    def held_said(self) -> str:
        outside, points = self.read["outside"], self.read["points"]
        return (
            f"`{self.file}`: the same outside the regions: nothing removed or added there by "
            f"volume (their common {float(outside['common_mm3']):.3f} mm³ of "
            f"{float(outside['before_mm3']):.3f}), each of its {self.read['faces']['before']} "
            f"faces and {self.read['edges']['before']} edges matched, and "
            f"{points['read_before']} and {points['read_after']} points of each one's faces and "
            f"edges on its match, within {points['within_mm']} mm"
        )

    def visible(self, region: str) -> dict[str, bool] | None:
        """From which views the bench saw the region's surface, or None where it didn't say."""
        for one in self.read.get("regions") or []:
            if one["name"] == region and isinstance(one.get("visible"), dict):
                return dict(one["visible"])
        return None

    def plain(self) -> dict[str, Any]:
        return {"file": self.file, "same": self.same, "read": self.read, "unread": self.unread}


def _span(box: Any) -> str:
    if not box:
        return "a box not read"
    low, high = box
    return ", ".join(f"{a} {lo:g} to {hi:g}" for a, lo, hi in zip("xyz", low, high, strict=True))


def _point(at: Any) -> str:
    return "(" + ", ".join(f"{float(v):g}" for v in at) + ")"


@dataclass
class Outside:
    """The tweak's part outside its regions, against the approved one: each file that changed,
    compared, and those the same by what they hold."""

    compared: dict[str, Compared] = field(default_factory=dict)
    unchanged: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    #: How long the bench took over it, as it says, or None where it wasn't asked or didn't say.
    seconds: float | None = None

    @property
    def held(self) -> bool:
        return not self.missing and all(one.same for one in self.compared.values())

    def refused(self) -> list[str]:
        lines = [
            f"`{name}` was approved, and the clean run didn't leave it" for name in self.missing
        ]
        for one in self.compared.values():
            if not one.same:
                lines += one.where()
        return lines

    def said(self) -> list[str]:
        lines = [one.held_said() for one in self.compared.values() if one.same]
        lines += [f"`{name}`: unchanged, by what it holds" for name in self.unchanged]
        return lines

    def plain(self) -> dict[str, Any]:
        return {
            "held": self.held,
            "compared": {name: one.plain() for name, one in self.compared.items()},
            "unchanged": self.unchanged,
            "missing": self.missing,
            "seconds": self.seconds,
        }


def compare(
    box: Box,
    before: Path,
    judged: Path,
    hashes: dict[str, str],
    left: dict[str, str],
    regions: list[Region],
    scratch: Path,
) -> Outside:
    """Each approved file against what the clean run left of it, outside the regions that apply
    to it: one the same by what it holds is unchanged, and each other is read by the bench."""
    found = Outside()
    changed: list[str] = []
    for name, sha in hashes.items():
        if name not in left:
            found.missing.append(name)
        elif left[name] == sha:
            found.unchanged.append(name)
        else:
            changed.append(name)
    if not changed:
        return found
    shutil.rmtree(scratch, ignore_errors=True)
    files = []
    for k, name in enumerate(changed):
        suffix = Path(name).suffix.lower()
        was, now = f"before/{k}{suffix}", f"after/{k}{suffix}"
        for target, source in ((was, before / name), (now, judged / name)):
            (scratch / target).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, scratch / target)
        applying = [
            {"name": one.name, "box": one.box()} for one in regions if one.applies(name)
        ]
        files.append({"name": name, "before": was, "after": now, "regions": applying})
    request = {"files": files, "answer": "regions.json"}
    ran = box.helper("regions", [json.dumps(request)], timeout=COMPARE_S, where=scratch)
    read: dict[str, Any] = {}
    try:
        answer = answered(ran, REGIONS_MARK, scratch)
    except Unanswered as exc:
        why = str(exc)[:400]
        found.seconds = ran.seconds
    else:
        read, why = answer.get("files") or {}, "the bench gave no answer for it"
        found.seconds = answer.get("seconds", ran.seconds)
    for name in changed:
        one = read.get(name)
        if not isinstance(one, dict) or one.get("unread"):
            unread = str((one or {}).get("unread") or why)
            found.compared[name] = Compared(name, unread=unread)
        else:
            found.compared[name] = Compared(name, read=one)
    for folder in ("before", "after"):
        shutil.rmtree(scratch / folder, ignore_errors=True)
    (scratch / "outside.json").write_text(json.dumps(found.plain(), indent=1), encoding="utf-8")
    return found


@dataclass
class Shares:
    """Each region's share of the approved part's volume, every file it applies to, by the bench:
    None for each where a file's volume couldn't be read, and why; and each file's box."""

    shares: dict[str, float | None]
    unread: str = ""
    boxes: dict[str, Any] = field(default_factory=dict)

    def outside(self, regions: list[Region], files: list[str]) -> list[str]:
        """Each region that meets no file it applies to, by the files' boxes, in words. A file
        whose box wasn't read is taken as met."""
        found = []
        for one in regions:
            applying = [f for f in files if one.applies(f)]
            boxes = [self.boxes.get(f) for f in applying]
            if any(not b for b in boxes) or any(one.meets(b[0], b[1]) for b in boxes if b):
                continue
            named = ", ".join(f"`{f}` {_span(self.boxes[f])}" for f in applying)
            found.append(
                f"the region `{one.name}` doesn't meet the part: {one.said()}, where {named}"
            )
        return found


def shares(
    box: Box, before: Path, files: list[str], regions: list[Region], scratch: Path
) -> Shares:
    """Each region's share of the approved part's volume, and each file's box, by the bench."""
    shutil.rmtree(scratch, ignore_errors=True)
    asked = []
    for k, name in enumerate(files):
        copy = f"approved/{k}{Path(name).suffix.lower()}"
        (scratch / copy).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(before / name, scratch / copy)
        applying = [{"name": r.name, "box": r.box()} for r in regions if r.applies(name)]
        asked.append({"name": name, "file": copy, "regions": applying})
    ran = box.helper(
        "regions", [json.dumps({"measure": asked, "answer": "shares.json"})],
        timeout=COMPARE_S, where=scratch,
    )  # fmt: skip
    shutil.rmtree(scratch / "approved", ignore_errors=True)
    none = dict.fromkeys((r.name for r in regions), None)
    try:
        read = answered(ran, REGIONS_MARK, scratch).get("measure") or {}
    except Unanswered as exc:
        return Shares(none, str(exc)[:400])
    boxes = {name: (read.get(name) or {}).get("box") for name in files}
    unread = [
        f"`{name}`: {(read.get(name) or {}).get('unread') or 'no answer'}"
        for name in files
        if not isinstance(read.get(name), dict) or "volume_mm3" not in read[name]
    ]
    if unread:
        return Shares(none, "; ".join(unread), boxes)
    whole = sum(float(read[name]["volume_mm3"]) for name in files)
    found: dict[str, float | None] = {}
    for region in regions:
        inside = sum(
            float(one["inside_mm3"])
            for name in files
            for one in read[name]["regions"]
            if one["name"] == region.name
        )
        found[region.name] = inside / whole if whole > 0 else None
    return Shares(found, "" if whole > 0 else "the part has no volume", boxes)


# A tweak round's part of `done`


class Check:
    """The tweak's own part of `done`, as `judge.check` asks it (`judge.Tweaking`): the part held
    outside the regions, each bench need whose files didn't change kept, and each picked file
    held where its stop didn't show its change. What it found stays here, to be said."""

    def __init__(
        self,
        tweak: dict[str, Any],
        folder: Path,
        scratch: Path,
        views: tuple[str, ...],
        placing: Callable[[list[str], Path], list[str]] | None = None,
    ) -> None:
        self.tweak = tweak
        self.folder = folder
        self.scratch = scratch
        self.views = views
        self.placing = placing
        self.regions = [Region.load(one) for one in tweak["regions"]]
        self.before: dict[str, str] = dict(tweak["before"])
        self.outside: Outside | None = None
        #: Each bench need kept, and each read again with why.
        self.kept_needs: dict[str, list[str]] = {}
        self.read_needs: dict[str, str] = {}
        #: Each picked file's holding, by need's pick: (ask, pick) to {file: ByGeometry}.
        self.picks: dict[tuple[Any, Any], dict[str, ByGeometry]] = {}

    def compare(self, box: Box, judged: Path, left: dict[str, str]) -> Outside:
        self.outside = compare(
            box,
            self.folder / self.tweak["kept"],
            judged,
            self.before,
            left,
            self.regions,
            self.scratch,
        )
        return self.outside

    def changed(self, left: dict[str, str]) -> list[str]:
        return [name for name, sha in self.before.items() if left.get(name) != sha]

    def kept(self, need: Need, judged: Path, left: dict[str, str]) -> Reading | None:
        """A bench need's reading at approval, where every file it reads is as approved, or None
        where it's read again, with why kept in `read_needs`."""
        why = self._read_again(need, judged, left)
        if why:
            self.read_needs[need.id] = why
            return None
        approved = self.tweak["readings"][need.id]
        files = need.files()
        self.kept_needs[need.id] = files
        said = ", ".join(f"`{f}`" for f in files)
        return Reading(
            need.id,
            "bench",
            True,
            f"kept as read at round {self.tweak['round']}, approval {self.tweak['approval']}: "
            f"none of its files changed ({said}). It read: {approved['why']}",
            approved.get("exit"),
            str(approved.get("verdict") or ""),
            approved.get("value"),
            "",
            dict(approved.get("record") or {}),
        )

    def _read_again(self, need: Need, judged: Path, left: dict[str, str]) -> str:
        approved = self.tweak["readings"].get(need.id)
        if approved is None or not approved.get("passed"):
            return "it wasn't read passing at approval"
        if self.tweak["commands"].get(need.id) != need.command:
            return "its command isn't the one read at approval"
        argv = need.argv()
        if argv and argv[0] == "params":
            return "`params` runs the script"
        files = need.files()
        if not files:
            return "it names no file of the part"
        if self.placing is not None and self.placing(read_argv(need), judged) != read_argv(need):
            return "it's read placed by an assembly"
        for word in argv[1:]:
            if word.startswith("-") or word in files or word.lower().endswith(GEOMETRY):
                continue
            if paths.inside(judged, word) is not None and (judged / word).is_file():
                return f"it reads `{word}`, which isn't geometry"
        changed = [f for f in files if not f.startswith("references/") and (
            f not in self.before or left.get(f) != self.before[f]
        )]  # fmt: skip
        if changed:
            return f"it reads {', '.join(f'`{f}`' for f in changed)}, which changed"
        return ""

    def held(self, pick: dict[str, Any], left: dict[str, str]) -> dict[str, ByGeometry]:
        """Each file of a pick's that changed, as the approved file it saw, held where its stop
        didn't show a region it changed in, and not where it did."""
        seen = pick.get("files") or {}
        now = set(left.values())
        found: dict[str, ByGeometry] = {}
        outside = self.outside
        if outside is None or not outside.held:
            return found
        shown: Shown | None = None
        for name, sha in seen.items():
            if sha in now or self.before.get(name) != sha or name not in outside.compared:
                continue
            compared = outside.compared[name]
            names = compared.changed_in()
            regions = [r for r in self.regions if r.applies(name)]
            where = [r for r in regions if r.name in names] or regions
            if not where:
                # No region reaches it, and it held whole: written otherwise, the same part.
                found[name] = ByGeometry(
                    True, f"`{name}` is the same as approved, though written otherwise", BY_TWEAK
                )
                continue
            if shown is None:
                shown = shown_at(self.folder, int(pick.get("ask") or 0), self.views)
            hows = [
                (r, how)
                for r in where
                if (how := showed(shown, r, compared.visible(r.name)))
            ]
            said = ", ".join(f"`{r.name}`" for r in where)
            if hows:
                because = "; ".join(f"`{r.name}`: {how}" for r, how in hows)
                found[name] = ByGeometry(
                    False,
                    f"`{name}` changed inside {said}, which its stop showed ({because}): "
                    f"{ASKED_AGAIN}",
                    BY_TWEAK,
                )
            else:
                found[name] = ByGeometry(
                    True,
                    f"`{name}` changed only inside the tweak's {said}, which its stop at ask "
                    f"{pick.get('ask')} didn't show",
                    BY_TWEAK,
                )
        self.picks[(pick.get("ask"), pick.get("pick"))] = found
        return found


def said(check: Check, needs: list[Need], readings: list[Reading]) -> list[str]:
    """The tweak, as `done`'s reply and the stop say it: what changed and who asked, the regions,
    the part outside them, each region's volumes, and which needs and picks were kept."""
    tweak = check.tweak
    lines = [
        f"## {HEADING}",
        "",
        f"Asked by {tweak['by_words']}, of approval {tweak['approval']}: {tweak['change']}",
        "",
        "Only these regions may change, each with its share of the approved part's volume:",
        *[
            f"- {one.said()}, {_share_said(tweak.get('shares', {}).get(one.name))}"
            for one in check.regions
        ],
    ]
    outside = check.outside
    if outside is None:
        return [*lines, "", "The part wasn't compared: the clean run left nothing to hold."]
    if not outside.held:
        return [*lines, "", OUTSIDE_CHANGED, *[f"- {line}" for line in outside.refused()]]
    lines += ["", "Outside them, against the approved part:", *[f"- {s}" for s in outside.said()]]
    inside = [
        (name, one)
        for name, compared in outside.compared.items()
        for one in compared.read.get("regions") or []
    ]
    if inside:
        lines += ["", "Inside each region:"]
        for name, one in inside:
            lines.append(
                f"- `{one['name']}` in `{name}`: {float(one['before_mm3']):.3f} mm³ before, "
                f"{float(one['after_mm3']):.3f} after: {float(one['removed_mm3']):.3f} removed, "
                f"{float(one['added_mm3']):.3f} added"
            )
    kept = [f"`{n}`" for n in check.kept_needs]
    again = [f"`{n}` ({why})" for n, why in check.read_needs.items()]
    if kept or again:
        lines += ["", "Needs:"]
        if kept:
            lines.append(
                f"- kept as read at approval, none of their files changed: {', '.join(kept)}"
            )
        if again:
            lines.append(f"- read again: {', '.join(again)}")
    eyes = [(n, r) for n, r in zip(needs, readings, strict=True) if n.by == "eye"]
    picked = []
    for need, reading in eyes:
        if KEPT_PICK in reading.why:
            picked.append(f"- `{need.id}`: its pick is kept: {reading.why.split(KEPT_PICK)[1]}")
        elif ASKED_AGAIN in reading.why and not reading.passed:
            picked.append(f"- `{need.id}`: its pick is {ASKED_AGAIN}: {reading.why}")
    if picked:
        lines += ["", "Look picks:", *picked]
    return lines


def _share_said(share: float | None) -> str:
    return "its share not read" if share is None else f"{share:.1%} of the part's volume"


def pictures(
    box: Box,
    outside: Outside,
    regions: list[Region],
    before: Path,
    judged: Path,
    where: Path,
    size: str,
) -> list[tuple[Region, Path | None, str]]:
    """Each region before and after, side by side as two rows of one sheet, close up along iso
    and from the top, with the whole file along iso to place it: the files that changed in it,
    or every changed file it applies to where none changed by volume. A picture, or why none."""
    found: list[tuple[Region, Path | None, str]] = []
    for one in regions:
        files = [
            name
            for name, compared in outside.compared.items()
            if one.applies(name) and one.name in compared.changed_in()
        ] or [name for name in outside.compared if one.applies(name)]
        if not files:
            found.append((one, None, "no file changed in it"))
            continue
        folder = where / one.name
        shutil.rmtree(folder, ignore_errors=True)
        for name in files:
            for side, source in (("before", before / name), ("after", judged / name)):
                (folder / side / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, folder / side / name)
        x, y, z = one.centre()
        close = f"{x:g},{y:g},{z:g},{one.reach():g}"
        args = [
            "render",
            "--variant",
            "before=" + ",".join(f"before/{name}" for name in files),
            "--variant",
            "after=" + ",".join(f"after/{name}" for name in files),
            f"--close={close},iso",
            f"--close={close},top",
            "--views",
            "iso",
            "--size",
            size,
            "--renders-out",
            "pictures",
        ]
        done = box.bench(args, where=folder)
        record = _recorded(done.output, folder)
        sheets = [str(f) for f in record.get("files") or [] if str(f).endswith(".png")]
        best = [f for f in sheets if f.endswith("-sheet.png")] or sheets
        if done.code != 0 or not best or paths.inside(folder, best[-1]) is None:
            found.append((one, None, done.output.strip()[-400:] or "the bench drew nothing"))
        else:
            picture = where / f"{one.name}.png"
            picture.write_bytes(paths.read_bytes_inside(folder, best[-1]))
            found.append((one, picture, ""))
        for side in ("before", "after"):
            shutil.rmtree(folder / side, ignore_errors=True)
    return found


def _recorded(output: str, where: Path) -> dict[str, Any]:
    from print_shop.rounds.tools import recorded

    return recorded(output, where) or {}


def relayed(by_words: str, approval: int, change: str, regions: list[Region], script: str) -> str:
    """The tweak as the model's told it."""
    return "\n".join(
        [
            f"{by_words} asked for a tweak to the approved part, approval {approval}:",
            "",
            change,
            "",
            "Only these regions may change, in the part files' own frame, as your script stores "
            "them:",
            *[f"- {one.said()}" for one in regions],
            "",
            f"Your work folder is as approved, and `{script}` builds it. Change the script so the "
            "part changes inside the regions and nowhere else, and call `done` with the same "
            "part files. At `done` the harness holds each file to its approved copy outside the "
            "regions, by volume and by points on its faces: anything changed there isn't met, "
            "and nothing else is read until it's put back. The needs stay as settled: those "
            "whose checks read a file that changed are read again, and the rest keep their "
            "readings at approval. A look pick on a file that changed is kept where its stop "
            "didn't show the region, and asked again where it did.",
        ]
    )


def standing(tweak: dict[str, Any]) -> str:
    """What every compaction's note and a conversation started again from the record say while
    a tweak is open."""
    regions = [Region.load(one) for one in tweak["regions"]]
    return "\n".join(
        [
            f"A tweak of approval {tweak['approval']} is open, asked by {tweak['by_words']}: "
            f"{tweak['change']}",
            "Only these regions may change; outside them, every part file is held to its "
            "approved copy at `done`:",
            *[f"- {one.said()}" for one in regions],
        ]
    )

