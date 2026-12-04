"""A candidate read: sliced through Orca for its time and grams, and read by `load` under each of
the part's load cases, each figure against its limit (mqucifer/print-shop#339).

**Sliced** (`OrcaSlicing`), each step Orca's own (`slicer.regions`): the part posed, its settings
written into a whole copy of the process profile with its wall order, and its regions as Orca's
own modifiers. A candidate with regions is sliced again without them, so what they cost is said.
The walls' band is read from the layers of the part without its regions (`regions.wall_band`),
and from each region's own where it gives walls: a second reading of `load`'s wall thickness,
n of Orca's bead spacings (`as_printed.wall_thickness`). It lies a bead's width past its spacing
less a little, 0.07 to 0.09 mm on a bar; a gap of more than `BAND_GAP` of a line width says the
settings alone don't give the skin `load` reads there.

**Read** (`BenchLoad`), in the bench's second image: a copy of the part's assembly file with the
part's `print` as it was sliced, every setting resolved from the profile (`for_load`), and its
layers along the axis its pose stands up, beside copies of the files it names and each region's
mesh. Each load case is one `load` of it. Of the reply, this part's figures are read
(`figures`): its skin's, or the whole part's where it's read solid, pulled across its layers and
stretched any way, and each core's, against their own limits; each joint it's in, by its nearest
figure to its limit; and the case's own figure, where the need it came from gives one, judged
exactly as the design run's need is (`rounds.needs`). Each is a share of its limit, and its margin
is what's left. **A region Orca didn't build as asked** (the reader's `not as asked`, or `as the
part round it`) would be read by `load` as asked, stronger than printed: its candidate fails as
not as sliced, and isn't read. **What rests on the infill model says so:** a
core's figures are its published tests' (`bench/infill.py`), none checked by a print from this
printer yet (mqucifer/print-shop#340); below the density they reach, provisional where the
model has a row there (`infill.BELOW`, mqucifer/print-shop#473), and checked by none where it
hasn't. What `load` solves again round a joint is read solid, stronger than printed, and the
reply says so.

**Its verdict is the part's own** (mqucifer/print-shop#497): `load` judges the part and each
identical part that shares its study (`--judge`, mqucifer/print-shop#384), and every other part
of the assembly is a stand-in, there to hold and load it as the assembly does, with a study of
its own. A stand-in's figures are read and said beside the part's (`CaseRead.stand_ins`), never
judged; a stand-in's DISAGREE, or its failing beyond doubt, is said as its own
(`CaseRead.beside`), a note for its own study, and never rules the candidate out. The part's own
DISAGREE is judged as ever.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import shlex
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from print_shop.bench import host, infill
from print_shop.bench.as_printed import wall_thickness
from print_shop.bench.budget import megabytes
from print_shop.bench.job import BenchJob, Runner, run_here, stop_here
from print_shop.bench.printed import Printed, Settings, as_json
from print_shop.rounds.needs import Need, _judge_number
from print_shop.rounds.needs import Reading as NeedReading
from print_shop.slicer import gcode
from print_shop.slicer.orca import SlicerProfiles
from print_shop.slicer.regions import (
    Pose,
    settings_of,
    slice_project,
    slice_regions,
    stop_slicing,
    wall_band,
    write_project,
)
from print_shop.study.candidate import Candidate

__all__ = [
    "BAND_GAP",
    "BenchLoad",
    "Case",
    "CaseRead",
    "Figure",
    "NO_HOST",
    "NO_ROOM",
    "OrcaSlicing",
    "Reading",
    "Sliced",
    "cases_from_needs",
    "check_names",
    "figures",
    "margin_said",
    "provisional",
    "unchecked",
]

#: The walls' band and `load`'s wall thickness differ by more than this share of a line's width,
#: past the 0.07 to 0.09 mm a bead's width lies past its spacing: the settings alone don't give
#: the skin `load` reads.
BAND_GAP = 0.5
#: What the band lies past `load`'s wall thickness, in mm, as read on the bar
#: (`regions.band`): its middle.
BAND_PAST = 0.08
#: How a candidate's error starts where a case's read found no host to take it
#: (`loop._hosted`): the study's budget or its hosts', never the part's answer. Its README says
#: so where most of its reads fail (`review`, mqucifer/print-shop#467).
NO_HOST = "not read: no host could take its"
NO_ROOM = "not read: NO ROOM for its"
#: What a figure resting on a provisional row of the infill model says (mqucifer/print-shop#473).
PROVISIONAL = infill.PROVISIONAL


@dataclass(frozen=True)
class Case:
    """One load case: `load`'s words after the assembly file, and the need's own figure, where
    the need it came from gives one (a path into the reply's numbers, as `moves_mm`)."""

    name: str
    args: tuple[str, ...]
    number: str = ""
    at_most: float | None = None
    at_least: float | None = None

    def said(self) -> str:
        own = ""
        if self.number:
            bound = (f" at most {self.at_most:g}" if self.at_most is not None else "") + (
                f" at least {self.at_least:g}" if self.at_least is not None else "")
            own = f", and {self.number}{bound}"
        return f"{self.name}: load {' '.join(self.args)}{own}"


def cases_from_needs(path: Path, only: list[str]) -> list[Case]:
    """Each `load` need of a design run's needs, as a case: its words after the assembly file,
    with its own figure and limit. `--out` is the bench's, and is left out."""
    found: list[Case] = []
    for need in json.loads(path.read_text()):
        argv = shlex.split(str(need.get("command", "")))
        if "load" not in argv or (only and need.get("id") not in only):
            continue
        rest = argv[argv.index("load") + 1:]
        if rest and not rest[0].startswith("-"):
            rest = rest[1:]  # the run's assembly file: the study's is read in its place
        if "--out" in rest:
            k = rest.index("--out")
            rest = rest[:k] + rest[k + 2:]
        found.append(Case(str(need.get("id") or f"need-{len(found) + 1}"), tuple(rest),
                          str(need.get("number") or ""), need.get("at_most"),
                          need.get("at_least")))
    return found


def check_names(cases: list[Case]) -> None:
    """Each case's name is its own, and a folder's name: the table's columns and each case's
    `load` replies (`candidates/NAME/CASE/`) are keyed by it.

    Raises:
        ValueError: Naming each name given twice, or that can't be a folder's.
    """
    names = [c.name for c in cases]
    if twice := sorted({n for n in names if names.count(n) > 1}):
        raise ValueError(f"each load case has a name of its own: {', '.join(twice)} is given "
                         "twice, between --case and the needs' ids. Name them apart")
    if bad := [n for n in names if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", n)]:
        raise ValueError(f"a case's name is letters, digits, '.', '_' and '-': not "
                         f"{', '.join(repr(n) for n in bad)}")


@dataclass(frozen=True)
class Figure:
    """One figure of a case against its limit."""

    what: str
    value: float
    limit: float
    unit: str
    share: float
    where: tuple[float, ...] | None = None
    way: str = ""
    #: It rests on the infill model's published tests, which no print has checked.
    infill: bool = False
    #: Below the density any published test of its pattern reaches, with no row below them.
    unchecked: bool = False
    #: Below them, in a provisional row (`infill.BELOW`, mqucifer/print-shop#473): its margin is
    #: counted, and it's said provisional wherever it's shown.
    provisional: bool = False
    #: A joint's nearest figure to its limit, said as its share alone.
    joint: bool = False
    #: Whether it holds, where that's judged as a design run's need is (`rounds.needs`), and
    #: not by its share alone: a limit of 0, a figure of 0 or less, or no figure at all.
    held: bool | None = None
    #: The need's own words for it, where it's judged so.
    words: str = ""
    #: What it's of, as the strategy reads what gives first (`study.strategy`): `skin`, `core`,
    #: `solid` (a part read solid), `joint` or `need` (the case's own figure); whether it's a
    #: pull across the layers (True), a stretch along them (False), or neither said (None); the
    #: core's cell, and the joint's or the part's name.
    kind: str = ""
    across: bool | None = None
    cell: str = ""
    name: str = ""
    #: Read at a sharp inside corner, against its limit times `factor` (`load`'s corner rule,
    #: mqucifer/print-shop#407): `limit` is that, the material's or the core's times it.
    corner: bool = False
    factor: float | None = None

    @property
    def breaks(self) -> bool:
        """Whether it's past its limit."""
        return self.held is False or (self.held is None and self.share > 1.0)

    @property
    def margin(self) -> float:
        return 1.0 - self.share

    def said(self) -> str:
        if self.words:
            return f"{self.what}: {self.words}" + ("" if self.held else ", so it fails")
        at = f" at ({', '.join(f'{v:g}' for v in self.where)})" if self.where else ""
        way = f", {self.way}" if self.way else ""
        rests = (" [infill model, unchecked: below its tests' densities]" if self.unchecked
                 else f" [infill model, {PROVISIONAL}]" if self.provisional
                 else " [infill model]" if self.infill else "")
        if self.joint:
            return f"{self.what}, at {100 * self.share:.0f}% of its limit"
        rule = (f" [by the corner rule: its limit {self.factor:g} times its own]"
                if self.corner and self.factor else "")
        return (f"{self.what} {self.value:.3g}{self.unit} of {self.limit:.3g}{self.unit}, "
                f"{100 * self.share:.0f}% of its limit{at}{way}{rests}{rule}")

    def plain(self) -> dict[str, Any]:
        return {"what": self.what, "value": self.value, "limit": self.limit, "unit": self.unit,
                "share": round(self.share, 4), "where": list(self.where or ()),
                "way": self.way, "infill": self.infill, "unchecked": self.unchecked,
                "provisional": self.provisional, "held": self.held, "words": self.words,
                "kind": self.kind, "across": self.across, "cell": self.cell, "name": self.name,
                "joint": self.joint, "corner": self.corner, "factor": self.factor}


@dataclass
class CaseRead:
    """One case's reply: its verdict and this part's figures."""

    case: str
    verdict: str
    why: str
    figures: list[Figure] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    seconds: float | None = None
    #: The host its `load` ran on, as its record names it (mqucifer/print-shop#373): "here", or
    #: a remote's name; None where it doesn't say.
    host: str | None = None
    #: Where it was read before, where its reply is that read's, not read again
    #: (mqucifer/print-shop#384, `Known`): "" where it was read for this candidate.
    reused: str = ""
    #: Its container's memory and the most it held, in MiB, as its record says, None where
    #: unsaid; whether it was read there as offered a host with more, having met its memory
    #: where it ran first (mqucifer/print-shop#380); and its mesh's elements, where it says
    #: (mqucifer/print-shop#423).
    memory_mb: int | None = None
    peak_mb: int | None = None
    offered: bool = False
    elements: int | None = None
    #: The parts whose verdict rests on `load`'s corner rule (mqucifer/print-shop#407): a figure
    #: at a sharp inside corner over its own limit and within that times the factor.
    cornered: list[str] = field(default_factory=list)
    #: Where its `load` dumped core, as its record keeps it: its exit, signal, step, innermost
    #: frame and stack (`host.Crash`, mqucifer/print-shop#488); None where it didn't.
    crash: dict[str, Any] | None = None
    #: The stand-ins' figures, each other part's in the assembly and each joint between them
    #: alone, said beside its own and never judged: no share of them is its verdict, its worst
    #: or its margin. And each stand-in's own reason against OK, as `load` said it beside the
    #: verdict, named as the stand-in's (mqucifer/print-shop#497).
    stand_ins: list[Figure] = field(default_factory=list)
    beside: list[str] = field(default_factory=list)

    def where_said(self) -> str:
        """Where it was read, the most its container held of its memory, and how long it took:
        `spark, 2.1 of 8.0 GiB, 12 min`, or `read before` (mqucifer/print-shop#423)."""
        if self.reused:
            return "read before"
        said = [self.host or "unsaid"]
        if self.memory_mb is not None:
            held = f"{self.peak_mb / 1024:.1f} of " if self.peak_mb is not None else ""
            said.append(f"{held}{self.memory_mb / 1024:.1f} GiB")
        if isinstance(self.seconds, int | float):
            said.append(f"{self.seconds / 60:.0f} min" if self.seconds >= 90
                        else f"{self.seconds:.0f} s")
        if self.offered:
            said.append("offered there as it met its memory first")
        return ", ".join(said)

    @property
    def worst(self) -> Figure | None:
        return max(self.figures, key=lambda f: f.share, default=None)

    @property
    def passes(self) -> bool:
        return self.verdict == "OK" and not any(f.breaks for f in self.figures)

    def plain(self) -> dict[str, Any]:
        return {"case": self.case, "verdict": self.verdict, "why": self.why,
                "figures": [f.plain() for f in self.figures], "notes": self.notes,
                "seconds": self.seconds, "host": self.host, "reused": self.reused,
                "memory_mb": self.memory_mb, "peak_mb": self.peak_mb, "offered": self.offered,
                "elements": self.elements, "cornered": self.cornered,
                "stand_ins": [f.plain() for f in self.stand_ins], "beside": self.beside,
                **({"crash": self.crash} if self.crash is not None else {})}


@dataclass
class Sliced:
    """A candidate as Orca sliced it."""

    time_s: int | None
    grams: float | None
    #: Every setting it was sliced with, resolved from the profile, with the way it stood.
    settings: Settings
    #: The part's `print`, whole, as `load` takes it.
    printed: dict[str, Any]
    #: Without its regions, where it has some.
    base_time_s: int | None = None
    base_grams: float | None = None
    #: How wide its walls lie as built, and what `load` takes them as, in mm.
    band_mm: float | None = None
    walls_mm: float | None = None
    #: Each region's reading from the layers (`RegionRead.lines`), and its walls' band where it
    #: gives walls of its own, against `load`'s.
    regions: list[str] = field(default_factory=list)
    region_bands: dict[str, tuple[float | None, float]] = field(default_factory=dict)
    project: Path | None = None
    gcode: Path | None = None
    #: What of its regions Orca didn't build as asked, each the reader's line
    #: (`regions.Said`): `load` would read the region as asked, stronger than printed. And
    #: what couldn't be read from the layers, which `load` takes as asked.
    unbuilt: list[str] = field(default_factory=list)
    unread: list[str] = field(default_factory=list)

    def band_said(self) -> list[str]:
        """The walls' band against `load`'s thickness, where it was read."""
        width = float(self.settings.line_width or 0.45)
        out = []
        pairs = [("the part", self.band_mm, self.walls_mm)] + [
            (f"region {name}", band, walls) for name, (band, walls) in self.region_bands.items()]
        for who, band, walls in pairs:
            if band is None or walls is None:
                continue
            gap = band - walls - BAND_PAST
            agrees = abs(gap) <= BAND_GAP * width
            out.append(
                f"{who}'s walls lie {band:.2f} mm wide in its layers, where load takes "
                f"{walls:.2f} mm: " + ("as load reads them" if agrees else
                                       f"{gap:+.2f} mm past a bead's width over load's, so the "
                                       "settings alone don't give the skin load reads there"))
        return out

    def plain(self) -> dict[str, Any]:
        return {"time_s": self.time_s, "grams": self.grams, "base_time_s": self.base_time_s,
                "base_grams": self.base_grams, "band_mm": self.band_mm,
                "walls_mm": self.walls_mm, "print": self.printed, "regions": self.regions,
                "bands": self.band_said(), "unbuilt": self.unbuilt, "unread": self.unread,
                "project": str(self.project) if self.project else None,
                "gcode": str(self.gcode) if self.gcode else None}


@dataclass
class Reading:
    """A candidate, as sliced and read under every case."""

    candidate: Candidate
    sliced: Sliced | None = None
    cases: list[CaseRead] = field(default_factory=list)
    #: Why it couldn't be sliced, where it couldn't.
    error: str = ""
    #: What of the Sponsor's limits it's past as sliced, where it is (`study.limits`): it
    #: can't be recommended, and isn't read further.
    ruled_out: str = ""
    #: Why the strategy gave it no strength read once it was sliced, where it didn't
    #: (`study.strategy`, mqucifer/print-shop#384): heavier and slower than a pass, settled by
    #: earlier reads, saving too little, or past the budget. It's neither passing nor failing.
    skipped: str = ""

    @property
    def passes(self) -> bool:
        """Sliced, within the Sponsor's limits, and passing every case it's read under: with
        none, as a study of time, grams and finish is, on its slice alone. One the strategy
        skipped wasn't read, so it doesn't."""
        return (not self.error and not self.ruled_out and not self.skipped
                and self.sliced is not None and all(c.passes for c in self.cases))

    @property
    def fails(self) -> bool:
        """Read under every case with an answer, OK or FAIL, and failing one: what the strategy
        narrows from. Never one that couldn't be read, nor one the limits ruled out."""
        return (self.answered and not self.ruled_out and not self.skipped
                and not all(c.passes for c in self.cases))

    @property
    def answered(self) -> bool:
        """Whether every case had an answer: OK or FAIL, never NO ANSWER, UNREAD or DISAGREE."""
        return not self.error and bool(self.cases) and all(
            c.verdict in ("OK", "FAIL") for c in self.cases)

    @property
    def worst(self) -> Figure | None:
        return max((c.worst for c in self.cases if c.worst is not None),
                   key=lambda f: f.share, default=None)

    @property
    def margin(self) -> float | None:
        worst = self.worst
        return None if worst is None else worst.margin

    def why_not(self) -> str:
        """Why it fails, in words; "" where it passes."""
        if self.error:
            return self.error
        if self.skipped:
            return f"not read: {self.skipped}"
        if self.ruled_out:
            return f"ruled out by the Sponsor's limits: {self.ruled_out}"
        said = []
        for case in self.cases:
            if case.verdict not in ("OK", "FAIL"):
                said.append(f"{case.case}: {case.verdict}, {case.why}"[:300])
                continue
            over = [f for f in case.figures if f.breaks]
            said += [f"{case.case}: {f.said()}" for f in over]
            if case.verdict == "FAIL" and not over:
                said.append(f"{case.case}: FAIL, {case.why}"[:300])
        return "; ".join(said)

    def plain(self) -> dict[str, Any]:
        worst = self.worst
        return {"candidate": self.candidate.plain(),
                "sliced": self.sliced.plain() if self.sliced else None,
                "cases": [c.plain() for c in self.cases], "error": self.error,
                "ruled_out": self.ruled_out, "skipped": self.skipped,
                "passes": self.passes, "worst": worst.plain() if worst else None}


def margin_said(margin: float) -> str:
    """A worst figure's margin in words: what's left under its limit, or how far past it."""
    if not math.isfinite(margin):
        return "past its limit"
    if margin >= 0:
        return f"a margin of {100 * margin:.0f}%"
    return f"{100 * -margin:.0f}% past its limit"


# --------------------------------------------------------------------------
# A reply's figures
# --------------------------------------------------------------------------


def _at(raw: Any) -> tuple[float, ...] | None:
    if isinstance(raw, list | tuple) and raw and all(isinstance(v, int | float) for v in raw):
        return tuple(round(float(v), 1) for v in raw)
    return None


#: A stretch more than this far out of the layers' plane, in degrees, is read as across them
#: (`Figure.across`): nearer the layers' way than their plane.
ACROSS_DEG = 45.0


def _strains(one: dict[str, Any], who: str, infill_model: bool,
             unchecked: bool = False, kind: str = "", cell: str = "",
             name: str = "", provisional: bool = False) -> list[Figure]:
    """A skin's, a solid part's or a core's two figures against their limits; and, where it has
    a `corner` (`load`'s corner rule, mqucifer/print-shop#407), its figures at a sharp inside
    corner against their limits times the rule's factor, as `load` judged them, marked so."""
    found = _two(one, who, infill_model, unchecked, kind, cell, name)
    corner = one.get("corner")
    if isinstance(corner, dict):
        factor = corner.get("factor")
        found += [replace(f, corner=True, factor=float(factor) if factor else None)
                  for f in _two(corner, f"{who} at an inside corner", infill_model,
                                unchecked, kind, cell, name)]
    # Unchecked is the stronger word: a figure resting on both is unchecked.
    return [replace(f, provisional=True) for f in found] if provisional and not unchecked \
        else found


def _two(one: dict[str, Any], who: str, infill_model: bool, unchecked: bool, kind: str,
         cell: str, name: str) -> list[Figure]:
    found = []
    across, across_limit = one.get("across_layers_pct"), one.get("across_limit_pct")
    if isinstance(across, int | float) and across_limit:
        found.append(Figure(f"{who} pulled across its layers", float(across),
                            float(across_limit), "%", float(across) / float(across_limit),
                            _at(one.get("across_at")), "across the layers", infill_model,
                            unchecked, kind=kind, across=True, cell=cell, name=name))
    stretch, stretch_limit = one.get("stretch_pct"), one.get("stretch_limit_pct")
    if isinstance(stretch, int | float) and stretch_limit:
        way = f"{one.get('stretch_is', 'stretch')}"
        out_of = one.get("stretch_from_layers_deg")
        if isinstance(out_of, int | float):
            way += f", {out_of:.0f}° out of the layers' plane"
        if isinstance(one.get("stretch_from_lines_deg"), int | float):
            way += f", {one['stretch_from_lines_deg']:.0f}° off its lines"
        found.append(Figure(f"{who} stretched", float(stretch), float(stretch_limit), "%",
                            float(stretch) / float(stretch_limit), _at(one.get("stretch_at")),
                            way, infill_model, unchecked, kind=kind,
                            across=(float(out_of) > ACROSS_DEG
                                    if isinstance(out_of, int | float) else None),
                            cell=cell, name=name))
    return found


def _joint_share(joint: dict[str, Any]) -> float | None:
    """A joint's nearest figure to its limit, as a share of it, where it has one, as
    `bench.load_parts.joint_share` reads it."""
    if isinstance(joint.get("nearest_share"), int | float):
        return float(joint["nearest_share"])
    if joint.get("holds_n") and isinstance(joint.get("bolt_pull_n"), int | float):
        return float(joint["bolt_pull_n"]) / float(joint["holds_n"])
    return None


def _need(record: dict[str, Any], case: Case) -> Figure:
    """The case's own need's figure, judged exactly as the design run's need is
    (`rounds.needs`, `number_at` and `_judge_number`): a list's index followed, a figure at its
    limit to arithmetic's noise passing, and no figure at all failing. Its share is said where
    it means something, a figure of 0 or more against a limit over 0."""
    need = Need(id=case.name, what=case.name, source="derived", by="bench", command="load",
                number=case.number, at_least=case.at_least, at_most=case.at_most)
    judged = _judge_number(need, NeedReading(need=case.name, by="bench", passed=False, why="",
                                             verdict=str(record.get("verdict", ""))), record)
    value = judged.value
    share: float | None = None
    if value is not None:
        if case.at_most is not None and case.at_most > 0 and value >= 0:
            share = value / case.at_most
        elif case.at_most is None and case.at_least is not None and case.at_least > 0 \
                and value > 0:
            share = case.at_least / value
    if share is None:
        share = 0.0 if judged.passed else math.inf
    elif judged.passed:
        share = min(share, 1.0)
    else:
        share = max(share, math.nextafter(1.0, 2.0))
    limit = case.at_most if case.at_most is not None else case.at_least
    return Figure(f"{case.number} (the need's own)", math.nan if value is None else value,
                  math.nan if limit is None else float(limit), "", share, held=judged.passed,
                  words=judged.why, kind="need")


def _cells(printed: dict[str, Any], stands: str) -> list[str]:
    """Each cell of a part's `print` whose core stands so (`infill.standing`), in words: the
    part's own, and each region's that gives its infill or pattern."""
    part = {k: v for k, v in printed.items() if k != "regions"}
    cells = [("the part", part)] + [
        (f"region {r.get('name')}", {**part, **{k: r[k] for k in ("infill", "pattern")
                                                if k in r}})
        for r in printed.get("regions") or () if "infill" in r or "pattern" in r]
    found = []
    for name, cell in cells:
        pattern, density = cell.get("pattern"), cell.get("infill")
        if pattern in infill.LINES and isinstance(density, int | float) \
                and infill.standing(str(pattern), float(density)) == stands:
            found.append(f"{name}: {pattern} at {density:g}%, which the published tests of "
                         f"{pattern} reach only from {infill.checked_from(str(pattern)):g}%")
    return found


def unchecked(printed: dict[str, Any]) -> list[str]:
    """Each cell of a part's `print` whose core is below the density any published test of its
    pattern reaches (`infill.checked_from`, mqucifer/print-shop#342), with no row of the infill
    model's below them (`infill.BELOW`), in words: the part's own, and each region's that gives
    its infill or pattern."""
    return _cells(printed, "unchecked")


def provisional(printed: dict[str, Any]) -> list[str]:
    """Each cell of a part's `print` whose core is in a provisional row below its tests
    (`infill.BELOW`, mqucifer/print-shop#473), in words, as `unchecked` says them."""
    return _cells(printed, "provisional")


def _mib(count: Any) -> int | None:
    """A count of bytes, as a record says it, in MiB; None where it isn't one."""
    return int(count) // 2**20 if str(count).isdigit() else None


def figures(record: dict[str, Any], part: str, case: Case,
            also: tuple[str, ...] = ()) -> CaseRead:
    """This part's figures in one `load` reply (its saved record), each against its limit: and
    each of `also`'s, the parts identical to it that share its study (mqucifer/print-shop#384),
    named, with each joint any of them is in once."""
    numbers = record.get("numbers") or {}
    given = record.get("ran")
    ran: dict[str, Any] = given if isinstance(given, dict) else {}
    on = ran.get("host")
    elements = numbers.get("elements")
    read = CaseRead(case.name, str(record.get("verdict", "NO ANSWER")),
                    str(record.get("why", "")), seconds=record.get("seconds"),
                    host=str(on) if on else None, memory_mb=_mib(ran.get("memory_max")),
                    peak_mb=_mib(ran.get("memory_peak")), offered=bool(ran.get("offered")),
                    elements=elements if isinstance(elements, int) else None,
                    crash=record["crash"] if isinstance(record.get("crash"), dict) else None)
    names = (part, *also)
    read.cornered = [str(n) for n in numbers.get("corner_rule") or () if n in names]
    parts = numbers.get("parts") or {}
    for each in names:
        read.figures += _part_figures(parts.get(each), each, part)
    # Every other part is a stand-in, holding and loading it as the assembly does: its figures
    # are said beside it, never judged (mqucifer/print-shop#497).
    for each in parts:
        if each not in names:
            read.stand_ins += _part_figures(parts.get(each), str(each), part)
    for name, joint in (numbers.get("joints") or {}).items():
        if not isinstance(joint, dict):
            continue
        share = _joint_share(joint)
        if share is not None:
            gives = joint.get("gives_first") or joint.get("holds_from") or "its nearest figure"
            found = Figure(f"joint {name}, {gives}", round(100 * share, 2), 100.0, "%", share,
                           joint=True, kind="joint", name=str(name))
            # A joint it's in is its own; one between stand-ins alone is theirs.
            (read.figures if set(names) & set(str(name).split("+"))
             else read.stand_ins).append(found)
    if case.number:
        read.figures.append(_need(record, case))
    read.beside = [_beside_said(one) for one in numbers.get("beside") or ()
                   if isinstance(one, dict)]
    read.notes = [str(n) for n in record.get("notes") or ()
                  if (any(each in str(n) for each in names) or "infill" in str(n))
                  and not str(n).startswith(BESIDE)]
    return read


#: How `load` starts a stand-in's note (`load.beside_said`): said as the stand-in's, apart.
BESIDE = "said beside the verdict, never judged"
#: What a stand-in's note says of its body, as `load.STAND_IN_BODY` does: its figures near a
#: bolt hole or a socket are only its whole part's, as its own study reads it.
STAND_IN_BODY = ("The stand-in's own body, round its joints included, isn't judged here: its "
                 "own study reads it")


def _beside_said(one: dict[str, Any]) -> str:
    """A stand-in's own reason, as `load` keeps it in `numbers.beside`, in words naming it: a
    failure beyond doubt a note for its own study (mqucifer/print-shop#497)."""
    names = [str(n) for n in one.get("parts") or ()]
    who = " and ".join(names) or "a stand-in"
    verdict = str(one.get("verdict", ""))
    why = str(one.get("why", ""))
    if verdict == "FAIL":
        said = (f"{who}, a stand-in here, fails beyond doubt: {why}. A note for "
                f"{'its' if len(names) == 1 else 'their'} own study; it doesn't rule this "
                "candidate out")
    else:
        said = (f"{who}, a stand-in here, {verdict}, {'its' if len(names) == 1 else 'their'} "
                f"own: {why}")
    return f"{said}. {STAND_IN_BODY}"


def _part_figures(one: Any, each: str, part: str) -> list[Figure]:
    """One part's figures in a reply, its skin's, or the part's read solid, and each core's,
    each against its limit, named as `part`'s own or as `each`'s."""
    if not isinstance(one, dict):
        return []
    whose = "its" if each == part else f"{each}'s"
    printed = bool(one.get("printed"))
    # The skin's figures rest on the core's stiffness too: what it carries is what the core
    # doesn't. So a core no test checks leaves the skin's unchecked too, and a provisional
    # core leaves them provisional (mqucifer/print-shop#473).
    cores = one.get("cores") or ()
    loose = any(bool(c.get("unchecked")) for c in cores)
    found = _strains(
        one, f"{whose} skin" if printed else
        ("the part (read solid)" if each == part else f"{each} (read solid)"),
        printed, loose, kind="skin" if printed else "solid", name=each,
        provisional=any(bool(c.get("provisional")) for c in cores))
    for core in cores:
        cell = str(core.get("cell", "the part"))
        found += _strains(core, f"{whose} core in {cell}", True,
                          bool(core.get("unchecked")), kind="core", cell=cell,
                          name=each, provisional=bool(core.get("provisional")))
    return found


# --------------------------------------------------------------------------
# The real slicer and the real `load`
# --------------------------------------------------------------------------


#: How a candidate is sliced: it, and the folder its slice is written in.
Slicing = Callable[[Candidate, Path], Sliced]
#: How it's read under one case: it, its slice, the case and a folder; `load`'s saved record.
Loading = Callable[[Candidate, Sliced, Case, Path], dict[str, Any]]


def _sequenced(profiles: SlicerProfiles, sequence: str | None, out: Path) -> SlicerProfiles:
    """`profiles` with the wall order written into a whole copy of the process."""
    if sequence is None:
        return profiles
    data = json.loads(Path(profiles.process).read_text())
    data["wall_sequence"] = sequence
    out.mkdir(parents=True, exist_ok=True)
    path = out / "process_walls.json"
    path.write_text(json.dumps(data, indent=2))
    return profiles.model_copy(update={"process": path})


@dataclass
class OrcaSlicing:
    """Slices each candidate through Orca with the job's profiles (`slicer.regions`)."""

    stl: Path
    profiles: SlicerProfiles
    #: Where each region's mesh is named from.
    meshes: Path
    binary: Path | None = None
    timeout_s: float = 900.0

    def stop(self) -> None:
        """Stop every slice running: a study that's interrupted leaves none."""
        stop_slicing()

    def __call__(self, candidate: Candidate, out: Path) -> Sliced:
        profiles = _sequenced(self.profiles, candidate.wall_sequence, out)
        printed = candidate.printed()
        if candidate.regions:
            result = slice_regions(self.stl, printed, profiles, out, candidate.turn,
                                   self.meshes, self.binary, self.timeout_s)
            settings = replace(result.settings, up=result.up)
            bands = {r.region.name: (r.band_mm, wall_thickness(
                int(r.asked.walls or 0), float(r.asked.line_width or 0.45),
                float(r.asked.layer_height or 0.2)))
                for r in result.regions if r.region.settings.walls is not None}
            regions = [line for r in result.regions for line in r.lines()]
            unbuilt = [f"{r.region.name}'s {s.line()}" for r in result.regions for s in r.said
                       if s.verdict in ("not as asked", "as the part round it")]
            unread = [f"{r.region.name}'s {s.line()}" for r in result.regions for s in r.said
                      if s.verdict == "not read"]
            return Sliced(result.time_s, result.grams, settings, result.for_load(),
                          result.base_time_s, result.base_grams, result.band_mm,
                          _walls_mm(settings), regions, bands, result.project, result.gcode,
                          unbuilt, unread)
        _, without = write_project(self.stl, Printed(candidate.settings), profiles, out,
                                   candidate.turn, self.meshes, self.binary, self.timeout_s)
        path = slice_project(without, out / "without", self.binary, self.timeout_s)
        sliced = gcode.read(path, keep_lines=True)
        found = sliced.per_filament("total filament used [g]")
        settings = replace(without.settings, up=without.pose.up())
        return Sliced(sliced.time_s, round(sum(found), 2) if found else None, settings,
                      as_json(Printed(settings)), band_mm=wall_band(sliced, without),
                      walls_mm=_walls_mm(settings), project=without.path, gcode=path)


def _walls_mm(settings: Settings) -> float:
    return wall_thickness(int(settings.walls or 0), float(settings.line_width or 0.45),
                          float(settings.layer_height or 0.2))


def defaults(profiles: SlicerProfiles, stl: Path, turn: tuple[float, float, float]) -> Settings:
    """The profile's own settings, as the part would print with them in its pose: the infill's
    angle in the part's own axes (`regions.settings_of`, `Pose.own_angle`)."""
    import trimesh

    found = settings_of(Path(profiles.process), Path(profiles.machine))
    mesh = trimesh.load(stl, force="mesh")
    if not isinstance(mesh, trimesh.Trimesh):
        raise ValueError(f"{stl.name} isn't one mesh")
    pose = Pose.of(mesh, turn)
    if found.infill_angle is not None:
        own = pose.own_angle(found.infill_angle)
        if own is not None:
            found = replace(found, infill_angle=own)
    return replace(found, up=pose.up())


#: Where the bench says it saved a reply.
_SAVED = re.compile(r"saved: (\S+)\.txt and \.json")


def _files(raw: dict[str, Any]) -> list[str]:
    """The files an assembly file names beside it: each part's, its `with`s and its band."""
    named = []
    for part in raw.get("parts") or ():
        if not isinstance(part, dict):
            continue
        named.append(part.get("file"))
        named += list(part.get("with") or ())
        named.append(part.get("band"))
    return [n for n in named if isinstance(n, str) and n]


@dataclass
class BenchLoad:
    """Reads each candidate with `load`, in the bench's second image, under one case: each read
    a bench job (`bench.job`), its files in its own folder, run here or by `runner` on any host
    with the same image. `also` are the parts identical to `part` that share its study
    (mqucifer/print-shop#384): each is printed as the candidate is."""

    assembly: Path
    part: str
    runner: Runner = run_here
    also: tuple[str, ...] = ()

    def _inputs(self, candidate: Candidate, sliced: Sliced) -> tuple[str, dict[str, Path]]:
        """The assembly as `load` reads it, the part (and each of `also`) as sliced and its
        layers along the axis its pose stands up; and each file beside it, by its name, from
        where it is."""
        raw = json.loads(self.assembly.read_text())
        files = {name: self.assembly.parent / name for name in _files(raw)}
        files.update({path.name: path for path in candidate.meshes.values()})
        layers = (sliced.settings.up or "").lstrip("+-") or None
        for part in raw.get("parts") or ():
            if isinstance(part, dict) and part.get("name") in (self.part, *self.also):
                part["print"] = sliced.printed
                if layers:
                    part["layers"] = layers
        return json.dumps(raw, indent=1), files

    def command(self, case: Case) -> list[str]:
        """`load`'s words under one case: the study's assembly, the case's own, and the part and
        each of `also` as the parts it judges (`--judge`, mqucifer/print-shop#497). Every other
        part is a stand-in, its figures said beside the verdict and never judged."""
        judge = [word for name in (self.part, *self.also) for word in ("--judge", name)]
        return ["load", "study-assembly.json", *case.args, *judge]

    def job(self, candidate: Candidate, sliced: Sliced, case: Case, out: Path) -> BenchJob:
        """The `load` of one candidate under one case, as a job over its files in `out/load`."""
        work = out / "load"
        work.mkdir(parents=True, exist_ok=True)
        text, files = self._inputs(candidate, sliced)
        for name, source in files.items():
            target = work / name
            if not target.exists() or name in {p.name for p in candidate.meshes.values()}:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
        name = "study-assembly.json"
        (work / name).write_text(text)
        return BenchJob.of(self.command(case), work, [name, *files])

    def made_by(self) -> str | None:
        """The bench's image by its ID and its code's commit, as a reply is read by, read again
        for each key, as either may change mid-study: None where the image isn't there or the
        code has changes since its commit, so no two reads can be held to be by the same
        code."""
        image = host.image_id(host.CAE_IMAGE)
        code = host.code_version()
        ok = image is not None and code not in ("unknown", "") and "+" not in code
        return f"{image} {code}" if ok else None

    def key(self, candidate: Candidate, sliced: Sliced, case: Case) -> str | None:
        """What a case's read reads, as one hash (`study.known`): its command, the assembly as
        written for it, every file it names by its bytes, and the bench's image and code. Two
        reads of one key read the same. None where the image or the code can't be said, or a
        file isn't there."""
        made_by = self.made_by()
        if made_by is None:
            return None
        text, files = self._inputs(candidate, sliced)
        digest = hashlib.sha256()
        for part in (made_by, shlex.join(self.command(case)), text):
            digest.update(part.encode() + b"\0")
        for name in sorted(files):
            try:
                body = files[name].read_bytes()
            except OSError:
                return None
            digest.update(name.encode() + b"\0" + hashlib.sha256(body).digest())
        return digest.hexdigest()

    def solid_job(self, case: Case, up: str, out: Path) -> BenchJob:
        """The solid pass's `load` under one case (`study.solid`, mqucifer/print-shop#403), as
        a job over its files in `out/load`: the assembly as it is, but the part (and each of
        `also`) with no `print`, so it's read solid, and its layers along the axis its pose
        stands up, `up`, as the as-printed reads take them."""
        work = out / "load"
        work.mkdir(parents=True, exist_ok=True)
        raw = json.loads(self.assembly.read_text())
        files = {name: self.assembly.parent / name for name in _files(raw)}
        layers = up.lstrip("+-") or None
        for part in raw.get("parts") or ():
            if isinstance(part, dict) and part.get("name") in (self.part, *self.also):
                part.pop("print", None)
                if layers:
                    part["layers"] = layers
        for name, source in files.items():
            target = work / name
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
        name = "study-assembly.json"
        (work / name).write_text(json.dumps(raw, indent=1))
        return BenchJob.of(self.command(case), work, [name, *files])

    def solid(self, case: Case, up: str, out: Path) -> dict[str, Any]:
        """The part read solid under one case: `load`'s saved record (`solid_job`)."""
        return self._reply(self.solid_job(case, up, out))

    def stop(self) -> None:
        """Stop every read this host is running for it: a study that's interrupted leaves none.
        A runner for another host stops its own."""
        if self.runner is run_here:
            stop_here()

    def __call__(self, candidate: Candidate, sliced: Sliced, case: Case,
                 out: Path) -> dict[str, Any]:
        return self._reply(self.job(candidate, sliced, case, out))

    def _reply(self, job: BenchJob) -> dict[str, Any]:
        began = time.monotonic()
        done = self.runner(job)
        found = _SAVED.search(done.stdout)
        if not found:
            tail = (done.stdout + done.stderr).strip().splitlines()[-3:]
            # Where it ran, in what memory and how long, as the host knows them: it saved no
            # record to say so (mqucifer/print-shop#423).
            memory = done.memory or job.memory or host.memory_for(list(job.args))
            # Its exit and host said, as a command's own crash there, a core dump's 139, is its
            # own NO ANSWER, never the host's (mqucifer/print-shop#467).
            how = f"exit {done.returncode} on {done.host}"
            # One that dumped core says its step and innermost frame, and keeps its stack
            # (mqucifer/print-shop#488).
            said = done.crash.said() if done.crash is not None else " / ".join(tail)
            return {"verdict": "NO ANSWER",
                    "why": f"the bench saved no reply ({how}): {said}",
                    "numbers": {}, "seconds": round(time.monotonic() - began, 1),
                    "ran": {"host": done.host,
                            "memory_max": str(megabytes(memory) * 2**20),
                            "memory_peak": (str(done.met.peak) if done.met is not None
                                            and done.met.peak is not None else None)},
                    **({"crash": done.crash.plain()} if done.crash is not None else {})}
        record: dict[str, Any] = json.loads(
            (job.folder / f"{found.group(1)}.json").read_text())
        return record
