"""A settings study's strategy: how it picks what to read, stated, inside which its model still
proposes (mqucifer/print-shop#384).

The Sponsor, 2026-11-28: "There should be some level of intelligence in picking the settings to
test with". A strength read is a `load` of the part as printed under every case, minutes to half
an hour on a real part; a slice is seconds. So each strength read is chosen because the last
pointed there:

1. **Slice first.** Every candidate is sliced through Orca before its strength read, for its
   grams and time. One heavier and slower than a pass already read, or that would save less
   than `LEAST_SAVING` of the best pass's grams and of its time, is dropped without a read
   (`worth`), and the study says so; but under a thin margin (7), one stronger than the thin
   pass at what gives first in it is weighed only against the passes with the margin
   (`under_thin`, mqucifer/print-shop#440). Where the budget can't read every candidate
   sliced, the reads go by the model's rank, then the lightest first (`read_order`).
2. **A solid pass finds where** (`study.solid`, mqucifer/print-shop#403): before any strength
   read, the part read solid under each case, outside the budget, names the places it gives
   first, each near its surface (its skin: walls or shells) or deep (its core: infill). Where
   an as-printed read's worst lies far from every one of them, that's said, and its place is
   targeted too. Where the solid pass names none, what gives first is read from the defaults'
   read, the first strength read, and from each read that fails after it, as before
   (`gives_first`): the part's skin, its core, a joint, or the case's own figure; across the
   layers or along them; under which case; and at one place or spread.
3. **Candidates target what gives first** (`check`): a candidate may make lighter anything it
   likes, but what it makes stronger is what gives first: the skin by its walls or shells, the
   core by its density or pattern; at one place, by a region at that place only, never one
   elsewhere (at a place of the solid pass's, a region of any settings), and a joint by a
   region round it alone; across the layers at a joint or a hole,
   by a turn of the part, where the bed and the request allow one. Each candidate's record says
   what it targets and why (`Candidate.aim`).
4. **It narrows rather than grids.** On a setting with an order (walls, shells, infill), more
   is never weaker as `load` reads it, so a candidate no stronger on every such setting than a
   known fail fails too, and one no lighter than a known pass passes too: neither is read
   (`settled`). Between a known pass and a known fail on one setting, the next step halves the
   gap (`steps`), and a step that would save less than `LEAST_SAVING` ends that line.
5. **It reuses what's known**: a case read before on the same file and settings is taken as it
   was read (`study.known`), and identical parts share one study (`study.orders`).
6. **A budget**: at most `MOST_READS` strength reads per part, the defaults' among them. The
   study ends with its best pass, and says what it didn't try (`untried`).
7. **A thin margin is explored, and the solid pass's places get modifiers**
   (mqucifer/print-shop#433). Where the lightest pass's worst figure is over `1 - THIN_MARGIN`
   of its limit, a candidate stronger than it at what gives first in it (`stronger_at`) is read
   though it's heavier: neither `LEAST_SAVING` nor "no lighter than a pass" refuses it, though
   what it makes stronger is still what gives first. Each place the solid pass found at
   `MODIFIER_AT` of its limit or more gets a candidate with a modifier region there, read the
   same way. The loop holds the study to them while its budget lasts. And the recommendation
   is the lightest pass with at least `THIN_MARGIN`'s margin, else the pass with the most
   (`choose`). Under a thin margin, every candidate stronger than the thin pass at what gives
   first in it is read though it's heavier than a pass without the margin, not only the first
   to take it (mqucifer/print-shop#440).
8. **Passing defaults are given regions first** (mqucifer/print-shop#469). Where the defaults
   pass without the margin, each place that keeps them from it (`limiting`: their worst under
   each case) is targeted by a region there alone, read on the defaults, with the solid pass's
   places; the lightest set of regions that gives each place the margin (`fixes`) may combine
   into one candidate; and the whole part's settings are tried only where no region gives it.

Nothing here runs Orca or `load`: it reads readings, as the loop gives them.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from print_shop.bench.printed import Region, Settings
from print_shop.slicer.regions import degrees_said
from print_shop.study.candidate import Candidate
from print_shop.study.reading import PROVISIONAL, Figure, Reading

__all__ = [
    "JOINT_REACH_MM",
    "LEAST_SAVING",
    "MODIFIER_AT",
    "MOST_READS",
    "NEAR",
    "ORDERED",
    "PLACE_MM",
    "PROVISIONAL",
    "THIN_MARGIN",
    "UNCHECKED",
    "Choice",
    "GivesFirst",
    "Step",
    "Strategy",
    "choose",
    "fixes",
    "gives_first",
    "has_margin",
    "joint_of",
    "limiting",
    "on_defaults",
    "provisional_margin",
    "reaches",
    "read_order",
    "rests_said",
    "same_place",
    "stronger_at",
    "thin",
    "unchecked_margin",
]

#: The most strength reads a study makes of one part, the defaults' among them.
MOST_READS = 6
#: A pass whose worst figure leaves less than this share of its limit is thin
#: (mqucifer/print-shop#433): a stronger candidate that targets what gives first in it is read,
#: and the recommendation is the lightest pass with at least this margin, else the most.
THIN_MARGIN = 0.20
#: A place the solid pass found at this share of its limit or more gets a candidate with a
#: modifier region there before the study ends, the most loaded first.
MODIFIER_AT = 0.40
#: Arithmetic's noise in a share: a figure at 80% of its limit has a margin of 20%, not 19.99...
NOISE = 1e-9
#: A candidate is read only where it would save at least this share of the best pass's grams,
#: or of its time: less, and the step isn't worth a strength read.
LEAST_SAVING = 0.03
#: A figure within this share of the worst one gives first with it: where they lie says whether
#: what gives first is at one place or spread.
NEAR = 0.9
#: Figures giving first together within this of their middle, in mm, are at one place.
PLACE_MM = 10.0
#: A figure's worst point within this of a joint's region, in mm, is at that joint.
JOINT_REACH_MM = 3.0
#: The settings with an order: more of each is never weaker, as `load` reads them.
ORDERED = ("walls", "top", "bottom", "infill")
#: What strengthens the skin, and what the core.
SKIN = ("walls", "top", "bottom")
CORE = ("infill", "pattern", "infill_angle")
#: The settings with no order: another is a change of the core, not more of it.
UNORDERED = ("pattern", "infill_angle")
#: What a candidate skipped for saving too little says (`Strategy.worth`), so a line it lies on
#: is narrowed (`Strategy.steps`).
SAVES_LITTLE = "under the"
#: The least step of each ordered setting: walls and shells by one, infill by 1%.
LEAST_STEP = {"walls": 1.0, "top": 1.0, "bottom": 1.0, "infill": 1.0}

Point = tuple[float, float, float]
#: Whether a region holds a point of the part, in its own axes.
Holds = Callable[[Region, Point], bool]


def _point(values: Sequence[float]) -> str:
    return ", ".join(f"{v:g}" for v in values)


def _value(v: float) -> str:
    return f"{v:g}"


@dataclass(frozen=True)
class GivesFirst:
    """What gives first in one reading, and where: what the next candidates target."""

    #: The candidate it was read of.
    of: str
    #: `skin`, `core`, `joint`, `need` (the case's own figure) or `solid` (read solid).
    what: str
    #: `across` the layers, `along` them, or "" where its figure doesn't say.
    way: str
    case: str
    share: float
    #: `one` place, `spread`, or `unsure`: one figure's worst point alone, which doesn't say.
    place: str
    #: Its worst point, in the part's own axes, where its figure gives one.
    at: Point | None = None
    #: The joint it's at, by its name or its region's (`slicer.joints`), where it's at one.
    joint: str = ""
    #: The core's cell, where a core gives first.
    cell: str = ""
    #: The part it's of, where identical parts share the study.
    part: str = ""
    #: Whether the solid pass found it (`study.solid`): a place it gives first read solid,
    #: never a verdict on printed strength. And there, how deep its point lies under the part's
    #: nearest face, which face (`side`, `top` or `bottom` as it prints), and the defaults'
    #: skin there, in mm: within it is near the surface, its skin's; past it, deep, its core's.
    solid: bool = False
    depth_mm: float | None = None
    face: str = ""
    skin_mm: float | None = None
    #: The as-printed read whose kind it takes, where that read's worst lay at this place of
    #: the solid pass's but of the other kind, skin for core or core for skin (`solid.
    #: disagreement`): the as-printed kind chooses what targets it there.
    printed_as: str = ""
    #: A place that keeps passing defaults from the margin, their worst under one case
    #: (`limiting`, mqucifer/print-shop#469): a region there targets it, and nothing else does,
    #: so it never lets the whole part's settings or a turn through.
    regional: bool = False

    @property
    def settings(self) -> tuple[str, ...]:
        """The part's own settings that strengthen it."""
        if self.what == "skin":
            return SKIN
        if self.what == "core":
            return CORE
        if self.what in ("need", "solid"):
            return (*SKIN, *CORE)
        return ()

    @property
    def region_settings(self) -> tuple[str, ...]:
        """The settings a region at its place may make stronger: at a place of the solid
        pass's, any of the part's own, as a modifier there is placed by where, not by what; else
        what strengthens it."""
        if self.solid and self.what != "joint":
            return (*SKIN, *CORE)
        return self.settings

    @property
    def whole(self) -> bool:
        """Whether the whole part's settings target it: its skin's or its core's, not a joint's.
        A place read from figures' worst points alone (each figure gives one) is targeted by the
        whole part's settings as well as a region there, as they don't say how far it reaches;
        mqucifer/print-shop#379's places near the limit will. A local place's isn't."""
        return bool(self.settings) and not self.regional

    @property
    def region(self) -> bool:
        """Whether a region at its place targets it: at one place, or where that's unsure."""
        return self.place in ("one", "unsure") and (self.at is not None or bool(self.joint))

    @property
    def turned(self) -> bool:
        """Whether a turn of the part targets it: across the layers at a joint or hole. A local
        place's region is all that targets it."""
        return self.way == "across" and bool(self.joint) and not self.regional

    def at_place(self, region: Region, holds: Holds) -> bool:
        """Whether `region` is at its place: round its joint, by the joint's name, or holding its
        worst point."""
        if self.joint and (region.name == self.joint or region.name.startswith(self.joint + "-")):
            return True
        if self.at is None:
            return False
        try:
            return holds(region, self.at)
        except ValueError:
            return False

    def what_said(self) -> str:
        whose = f"{self.part}'s" if self.part else "its"
        if self.what == "skin":
            return f"{whose} skin (walls or shells)"
        if self.what == "core":
            cell = f" in {self.cell}" if self.cell and self.cell != "the part" else ""
            return f"{whose} core{cell} (its infill)"
        if self.what == "joint":
            return f"the joint {self.joint}"
        if self.what == "solid":
            return "the part, read solid"
        return "the case's own figure"

    def depth_said(self) -> str:
        """How deep its point lies, and so whose it is: near the surface or deep."""
        if self.depth_mm is None:
            return ""
        face = f"its {self.face} face" if self.face else "its nearest face"
        skin = f"the defaults' skin there, {self.skin_mm:.2f} mm" if self.skin_mm is not None \
            else "the defaults' skin"
        shallow = self.skin_mm is not None and self.depth_mm <= self.skin_mm
        said = (f"{self.depth_mm:.2f} mm under {face}, {'within' if shallow else 'past'} "
                f"{skin}: " + ("near its surface" if shallow else "deep"))
        if self.printed_as:
            said += (f", but as printed in {self.printed_as} {self.what_said()} gives first "
                     "there, so its settings target it")
        return said

    def place_said(self) -> str:
        if self.regional:
            where = (f"({_point(self.at)}) in its own axes" if self.at is not None
                     else f"the joint {self.joint}")
            if self.joint and self.at is not None:
                where += f", at the joint {self.joint}"
            return f"its worst under {self.case} at {where}, a place that keeps it from the margin"
        if self.solid:
            where = f"the joint {self.joint}" if self.joint and self.at is None else (
                f"({_point(self.at)}) in its own axes" if self.at is not None else "no point")
            if self.joint and self.at is not None:
                where += f", at the joint {self.joint}"
            depth = self.depth_said()
            return f"at {where}" + (f", {depth}" if depth else "")
        if self.place == "one" and self.joint:
            return f"at one place, the joint {self.joint}"
        if self.place == "one" and self.at is not None:
            return f"at one place, round ({_point(self.at)}) in its own axes"
        if self.place == "spread":
            return "spread: its figures near their limit lie apart"
        if self.at is not None:
            return (f"its worst at ({_point(self.at)}) in its own axes, which alone doesn't say "
                    "whether it's at one place or spread")
        return "at no place its figure gives"

    def targets_said(self, may_turn: bool) -> str:
        """What targets it, in words."""
        said = []
        if self.whole:
            said.append({"skin": "more walls or shells", "core": "a denser infill or another "
                         "pattern"}.get(self.what, "walls, shells or infill"))
        if self.region:
            where = self.joint or (f"({_point(self.at)})" if self.at else "")
            said.append(f"a region at {where} only")
        if self.turned and may_turn:
            said.append("a turn of the part")
        return " or ".join(said) or "nothing the settings change"

    def found_said(self) -> str:
        """Where it gives first and who found it, as a candidate's reason names it, after what
        gives first."""
        if self.solid:
            where = (f"({_point(self.at)})" if self.at is not None else f"the joint {self.joint}")
            return f" at {where}, where the solid pass found it gives first under {self.case}"
        if self.regional:
            where = (f"({_point(self.at)})" if self.at is not None else f"the joint {self.joint}")
            return f" at {where}, where it gives first in {self.of} under {self.case}"
        return f", which gives first in {self.of}"

    def said(self) -> str:
        way = {"across": ", across the layers", "along": ", along the layers"}.get(self.way, "")
        share = f"{100 * self.share:.0f}% of its limit" if math.isfinite(self.share) \
            else "past its limit"
        if self.solid:
            share += " read solid"
        return (f"{self.what_said()} gives first in {self.of}{way}, under {self.case}, at "
                f"{share}; {self.place_said()}")

    def plain(self) -> dict[str, Any]:
        return {"of": self.of, "what": self.what, "way": self.way, "case": self.case,
                "share": self.share if math.isfinite(self.share) else None,
                "place": self.place, "at": list(self.at) if self.at else None,
                "joint": self.joint, "cell": self.cell, "part": self.part,
                "solid": self.solid, "depth_mm": self.depth_mm, "face": self.face,
                "skin_mm": self.skin_mm, "printed_as": self.printed_as, "regional": self.regional,
                "said": self.said()}


def joint_of(name: str) -> str:
    """A joint's region's name, as the joint's own: `bar+post-bolt-1` is `bar+post`'s
    (`slicer.joints.round_joints`)."""
    for mark in ("-bolt-", "-latch"):
        if mark in name:
            return name[:name.index(mark)]
    return name


def gives_first(reading: Reading, own: Callable[[Point], Point] | None = None,
                joints: Sequence[Region] = (), main: str = "",
                places: Mapping[str, tuple[Callable[[Point], Point], Sequence[Region]]]
                | None = None) -> GivesFirst | None:
    """What gives first in a reading: its figure nearest its limit, or furthest past it, of every
    case; and where, from the reply's fields as they are: each figure's worst point
    (`across_at`, `stretch_at`), in the assembly's axes and taken to the part's own by `own`;
    and the joints' regions, at `JOINT_REACH_MM`, a point in one being at that joint. Figures
    within `NEAR` of the worst whose points lie within `PLACE_MM` of their middle are at one
    place; apart, spread; one alone doesn't say. A part identical to it sharing the study, by
    its name in `places`, has its points taken by its own placement and its own joints. None
    where nothing was read."""
    found: list[tuple[str, Figure]] = [
        (c.case, f) for c in reading.cases for f in c.figures
        if not math.isnan(f.share)]
    if not found:
        return None
    case, worst = max(found, key=lambda cf: cf[1].share)
    to_own, joints = (places or {}).get(worst.name, (own or (lambda p: p), joints))
    what = worst.kind or "need"
    way = "" if worst.across is None else ("across" if worst.across else "along")
    at = to_own(worst.where) if worst.where is not None and len(worst.where) == 3 else None
    point = (float(at[0]), float(at[1]), float(at[2])) if at is not None else None
    part = worst.name if worst.name and worst.name != main and what != "joint" else ""
    if what == "joint":
        return GivesFirst(reading.candidate.name, what, way, case, worst.share, "one",
                          joint=worst.name)
    joint = ""
    if point is not None:
        joint = next((r.name for r in joints if reaches(r, point)), "")
    near = [to_own(f.where) for _, f in found
            if f.where is not None and len(f.where) == 3 and f.kind in ("skin", "core")
            and f.share >= NEAR * worst.share and (f.name or "") == (worst.name or "")]
    if joint:
        place = "one"
    elif len(near) >= 2:
        middle = [sum(p[k] for p in near) / len(near) for k in range(3)]
        apart = max(math.dist(p, middle) for p in near)
        place = "one" if apart <= PLACE_MM else "spread"
    else:
        place = "unsure" if point is not None else "spread"
    return GivesFirst(reading.candidate.name, what, way, case, worst.share, place, point,
                      joint, worst.cell if what == "core" else "", part)


def reaches(region: Region, point: Point) -> bool:
    """Whether a joint's region, grown by `JOINT_REACH_MM`, holds a point."""
    try:
        if region.contains(point):
            return True
    except ValueError:
        return False
    shape = region.shape
    if isinstance(shape, tuple):
        low, high = shape
        return all(low[a] - JOINT_REACH_MM <= point[a] <= high[a] + JOINT_REACH_MM
                   for a in range(3))
    return False


# --------------------------------------------------------------------------
# The places that keep passing defaults from the margin (mqucifer/print-shop#469)
# --------------------------------------------------------------------------


def _identity(point: Point) -> Point:
    return point


def _without_margin(figure: Figure, thin_margin: float) -> bool:
    """Whether a figure keeps its pass from the margin the rule counts: over `1 - thin_margin`
    of its limit, or below its tests' densities, which no test checks (`has_margin`)."""
    return not math.isnan(figure.share) and (
        figure.share > 1.0 - thin_margin + NOISE or figure.unchecked)


def _local_place(of: str, case: str, figure: Figure, own: Callable[[Point], Point],
                 joints: Sequence[Region], main: str,
                 places: Mapping[str, tuple[Callable[[Point], Point], Sequence[Region]]]
                 ) -> GivesFirst | None:
    """A figure's place, as a local place (`limiting`): its point in its part's own axes, or its
    joint; None where it has neither, as a case's own figure, which no region targets."""
    to_own, joints = places.get(figure.name, (own, joints))
    what = figure.kind or "need"
    way = "" if figure.across is None else ("across" if figure.across else "along")
    if what == "joint":
        return GivesFirst(of, what, way, case, figure.share, "one", joint=figure.name,
                          regional=True)
    if figure.where is None or len(figure.where) != 3:
        return None
    at = to_own((float(figure.where[0]), float(figure.where[1]), float(figure.where[2])))
    point = (float(at[0]), float(at[1]), float(at[2]))
    joint = next((r.name for r in joints if reaches(r, point)), "")
    part = figure.name if figure.name and figure.name != main else ""
    return GivesFirst(of, what, way, case, figure.share, "one" if joint else "unsure", point,
                      joint, figure.cell if what == "core" else "", part, regional=True)


def same_place(a: GivesFirst, b: GivesFirst) -> bool:
    """Whether two places are one: of one part and kind, at one joint or within `PLACE_MM`."""
    if a.part != b.part or a.what != b.what:
        return False
    if a.joint and b.joint and joint_of(a.joint) == joint_of(b.joint):
        return True
    return a.at is not None and b.at is not None and math.dist(a.at, b.at) <= PLACE_MM


def limiting(reading: Reading, own: Callable[[Point], Point] | None = None,
             joints: Sequence[Region] = (), main: str = "",
             places: Mapping[str, tuple[Callable[[Point], Point], Sequence[Region]]]
             | None = None, thin_margin: float = THIN_MARGIN) -> list[GivesFirst]:
    """Each place that keeps a pass from the margin the rule counts (mqucifer/print-shop#469):
    under each case, its worst figure where that's over `1 - thin_margin` of its limit or below
    its tests' densities, at its worst point taken to its part's own axes (or its joint), as
    `gives_first` places it. A place under two cases is one place, the more loaded; a case's
    worst with no point, as its own figure, has none. The most loaded first. Each is `regional`:
    a region there targets it, and nothing else does."""
    found = []
    for case in reading.cases:
        worst = case.worst
        if worst is None or not _without_margin(worst, thin_margin):
            continue
        place = _local_place(reading.candidate.name, case.case, worst, own or _identity, joints,
                             main, places or {})
        if place is not None:
            found.append(place)
    kept: list[GivesFirst] = []
    for place in sorted(found, key=lambda p: -p.share):
        if not any(same_place(place, k) for k in kept):
            kept.append(place)
    return kept


def fixes(reading: Reading, place: GivesFirst, own: Callable[[Point], Point] | None = None,
          main: str = "",
          places: Mapping[str, tuple[Callable[[Point], Point], Sequence[Region]]] | None = None,
          thin_margin: float = THIN_MARGIN) -> bool:
    """Whether a pass gives a place the margin (mqucifer/print-shop#469): no figure of it under
    any case, at that place (its joint, or a worst point within `PLACE_MM`), is over
    `1 - thin_margin` of its limit or below its tests' densities. Its figures elsewhere are
    other places'."""
    if not reading.passes or not reading.answered:
        return False
    for case in reading.cases:
        for figure in case.figures:
            if not _without_margin(figure, thin_margin):
                continue
            if figure.kind == "joint":
                if place.joint and joint_of(figure.name) == joint_of(place.joint):
                    return False
                continue
            part = figure.name if figure.name and figure.name != main else ""
            if place.at is None or part != place.part or figure.where is None \
                    or len(figure.where) != 3:
                continue
            to_own = (places or {}).get(figure.name, (own or _identity, ()))[0]
            at = to_own((float(figure.where[0]), float(figure.where[1]), float(figure.where[2])))
            if math.dist(at, place.at) <= PLACE_MM:
                return False
    return True


def on_defaults(candidate: Candidate, defaults: Settings, turn: tuple[float, float, float]
                ) -> bool:
    """Whether a candidate is the defaults plus regions (mqucifer/print-shop#469): it has
    regions, and the part's own settings, its pose and its wall order are the defaults'."""
    return bool(candidate.regions) and candidate.wall_sequence is None and all(
        m.region is not None for m in moves(candidate, defaults, turn))


# --------------------------------------------------------------------------
# A candidate against what's read
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Move:
    """One way a candidate differs from the defaults."""

    #: The setting, `turn`, or `region NAME`.
    key: str
    #: Whether it makes the part stronger there: more of an ordered setting, another pattern or
    #: angle, a turn, or a region asking more than the part round it.
    stronger: bool
    said: str
    #: A region's settings that make it stronger than the part round it.
    keys: tuple[str, ...] = ()
    region: Region | None = None


def moves(candidate: Candidate, defaults: Settings,
          turn: tuple[float, float, float]) -> list[Move]:
    """How a candidate differs from the defaults, each way stronger or lighter."""
    own = candidate.settings.over(defaults)
    found = []
    for key in ORDERED:
        was, now = getattr(defaults, key), getattr(own, key)
        if was is not None and now is not None and now != was:
            found.append(Move(key, now > was, f"{key} {_value(was)} to {_value(now)}"))
    for key in UNORDERED:
        was, now = getattr(defaults, key), getattr(own, key)
        if now is not None and now != was:
            found.append(Move(key, True, f"{key} {was} to {now}"))
    if tuple(candidate.turn) != tuple(turn):
        found.append(Move("turn", True, "turned " + degrees_said(candidate.turn)))
    for region in candidate.regions:
        stronger = tuple(
            [k for k in ORDERED if getattr(region.settings, k) is not None
             and getattr(own, k) is not None and getattr(region.settings, k) > getattr(own, k)]
            + [k for k in UNORDERED if getattr(region.settings, k) is not None
               and getattr(region.settings, k) != getattr(own, k)])
        found.append(Move(f"region {region.name}", bool(stronger),
                          f"region {region.name}: {region.settings.said()}", stronger, region))
    return found


def _profile(candidate: Candidate, defaults: Settings
             ) -> tuple[dict[str, float], tuple[Any, ...]]:
    """A candidate's ordered settings, the part's and each region's, and all else it asks: two
    are compared setting by setting only where all else is the same."""
    own = candidate.settings.over(defaults)
    ordered = {k: float(getattr(own, k)) for k in ORDERED if getattr(own, k) is not None}
    rest: list[Any] = [own.pattern, own.infill_angle, tuple(candidate.turn)]
    for region in candidate.regions:
        given = tuple(k for k in ORDERED if getattr(region.settings, k) is not None)
        ordered.update({f"{region.name}.{k}": float(getattr(region.settings, k)) for k in given})
        rest.append((region.name, repr(region.shape), region.settings.pattern,
                     region.settings.infill_angle, given))
    return ordered, tuple(rest)


def _no_stronger(a: Candidate, b: Candidate, defaults: Settings) -> bool | None:
    """Whether `a` is no stronger than `b` on every ordered setting, all else the same: None
    where they can't be compared so, as another pattern or region."""
    (mine, rest), (theirs, others) = _profile(a, defaults), _profile(b, defaults)
    if rest != others or set(mine) != set(theirs):
        return None
    return all(mine[k] <= theirs[k] for k in mine)


@dataclass(frozen=True)
class Step:
    """A gap between a known fail and a known pass on one setting, and the step that halves it,
    or None where it's closed: no step between, or the last saved too little."""

    key: str
    fails: str
    passes: str
    low: float
    high: float
    next: float | None
    closed: str = ""

    def said(self) -> str:
        head = (f"{self.key} between {_value(self.low)} ({self.fails}, fails) and "
                f"{_value(self.high)} ({self.passes}, passes)")
        if self.next is None:
            return f"{head}: narrowed, {self.closed or 'no step between them'}"
        return f"{head}: {_value(self.next)} halves it, as {self.passes} with {self.key} " \
               f"{_value(self.next)}"


@dataclass(frozen=True)
class Strategy:
    """The study's strategy, and its stated figures."""

    most_reads: int = MOST_READS
    least_saving: float = LEAST_SAVING
    thin_margin: float = THIN_MARGIN
    modifier_at: float = MODIFIER_AT

    def said(self) -> str:
        return (f"at most {self.most_reads} strength reads of the part, the defaults' among "
                f"them; a candidate is read only where it saves at least "
                f"{100 * self.least_saving:g}% of the best pass's grams or of its time, but "
                f"where the lightest pass's margin is under {100 * self.thin_margin:g}%, a "
                "stronger candidate that targets what gives first in it is read though it's "
                "heavier, and so is a modifier at each place the solid pass found at "
                f"{100 * self.modifier_at:g}% of its limit or more; where the defaults pass "
                "without that margin, the defaults plus a region at each place that keeps them "
                "from it are read first, and the whole part's settings only where no region "
                f"gives it; and the recommendation is {self.rule()}")

    def rule(self) -> str:
        """The recommendation's rule, in words."""
        return (f"the lightest pass with a margin of at least {100 * self.thin_margin:g}%, or "
                "with none, the pass with the most margin")

    # -- what a candidate may be ---------------------------------------------------------

    def check(self, candidate: Candidate, defaults: Settings, turn: tuple[float, float, float],
              aims: Sequence[GivesFirst], holds: Holds, may_turn: bool) -> str:
        """What a candidate targets and why, in words, for its record.

        Raises:
            ValueError: Where it makes stronger what doesn't give first: what does, and what
                would target it.
        """
        found = moves(candidate, defaults, turn)
        lighter = [m.said for m in found if not m.stronger]
        stronger = [m for m in found if m.stronger]
        if not aims:
            said = "what gives first isn't known: nothing was answered"
            return "; ".join([said, *(m.said for m in found)]) if found else said
        why: list[str] = []
        refused: list[str] = []
        for move in stronger:
            target = self._target(move, aims, holds, may_turn)
            if target is None:
                refused.append(move.said)
            else:
                why.append(f"{move.said} strengthens {target.what_said()}"
                           f"{target.found_said()}")
        if refused:
            raise ValueError(
                f"{', '.join(refused)} would strengthen what doesn't give first. "
                + " ".join(f"{a.said()}: {a.targets_said(may_turn)} targets it." for a in aims)
                + " Anything may be made lighter")
        if lighter:
            why.append("lighter: " + ", ".join(lighter))
        return "; ".join(why) or "the defaults restated, in another wall order"

    @staticmethod
    def _target(move: Move, aims: Sequence[GivesFirst], holds: Holds,
                may_turn: bool) -> GivesFirst | None:
        for aim in aims:
            if move.key == "turn":
                if aim.turned and may_turn:
                    return aim
            elif move.region is not None:
                region = move.region
                if aim.region and aim.at_place(region, holds) and (
                        aim.what == "joint" or set(move.keys) <= set(aim.region_settings)):
                    return aim
            elif aim.whole and move.key in aim.settings:
                return aim
        return None

    def settled(self, candidate: Candidate, readings: Sequence[Reading],
                defaults: Settings, exploring: bool = False, under_thin: bool = False) -> str:
        """Why the reads so far settle a candidate, so it isn't read; "" where they don't. One no
        stronger on every ordered setting than a known fail fails too, and one no lighter than a
        known pass passes too, all else the same. One `exploring` an open target (a thin margin,
        or a solid place's modifier) is read though it's no lighter than a pass: what's asked of
        it is its margin, not whether it passes. One `under_thin`, stronger than the lightest
        pass where it gives first while that pass's margin is thin (mqucifer/print-shop#440), is
        read though it's no lighter than a pass without the margin; a pass with it still settles
        it, as the rule would recommend that pass first."""
        for reading in readings:
            other = reading.candidate
            if other.key() == candidate.key() or other.name == candidate.name:
                continue
            same = _profile(candidate, defaults)[0] == _profile(other, defaults)[0]
            if reading.fails and _no_stronger(candidate, other, defaults) and not same:
                return (f"settled by {other.name}: it's no stronger than {other.name} on any "
                        f"setting, and {other.name} fails ({reading.why_not()[:200]})")
            if exploring or (under_thin and not has_margin(reading, self.thin_margin)):
                continue
            if reading.passes and _no_stronger(other, candidate, defaults) and not same:
                return (f"settled by {other.name}: it's no lighter than {other.name} on any "
                        f"setting, and {other.name} passes")
        return ""

    def worth(self, time_s: int | None, grams: float | None,
              readings: Sequence[Reading], under_thin: bool = False) -> str:
        """Why a candidate sliced to `time_s` and `grams` isn't worth a strength read against
        the passes read so far; "" where it is. `under_thin`, stronger than the lightest pass
        where it gives first while that pass's margin is thin (mqucifer/print-shop#440), it's
        weighed only against the passes with the margin: what's asked of it is margin, so a
        thin pass it's heavier than doesn't drop it, while one with the margin, which the rule
        would recommend first, does."""
        passing = [r for r in readings if r.passes and r.sliced is not None
                   and r.sliced.time_s is not None and r.sliced.grams is not None
                   and (not under_thin or has_margin(r, self.thin_margin))]
        if not passing or time_s is None or grams is None:
            return ""
        for p in passing:
            assert p.sliced is not None and p.sliced.time_s is not None
            assert p.sliced.grams is not None
            if p.sliced.grams <= grams and p.sliced.time_s <= time_s:
                return (f"heavier and slower than {p.candidate.name}, which passes "
                        f"({grams:g} g and {time_s} s, against {p.sliced.grams:g} g and "
                        f"{p.sliced.time_s} s): dropped without a strength read")
        lightest = min(passing, key=lambda r: float(r.sliced.grams or 0))  # type: ignore[union-attr]
        fastest = min(passing, key=lambda r: int(r.sliced.time_s or 0))  # type: ignore[union-attr]
        assert lightest.sliced is not None and fastest.sliced is not None
        grams_saved = (float(lightest.sliced.grams or 0) - grams) / float(
            lightest.sliced.grams or 1)
        time_saved = (int(fastest.sliced.time_s or 0) - time_s) / float(
            fastest.sliced.time_s or 1)
        if grams_saved < self.least_saving and time_saved < self.least_saving:
            return (f"it would save {100 * max(grams_saved, 0):.1f}% of {lightest.candidate.name}"
                    f"'s grams and {100 * max(time_saved, 0):.1f}% of "
                    f"{fastest.candidate.name}'s time, {SAVES_LITTLE} "
                    f"{100 * self.least_saving:g}% a strength read is worth")
        return ""

    # -- narrowing ---------------------------------------------------------------------------

    def steps(self, readings: Sequence[Reading], defaults: Settings) -> list[Step]:
        """Each gap between a known fail and a known pass that differ on one ordered setting
        alone, and its halving step: the tightest gap of each line."""
        lines: dict[tuple[Any, ...], dict[str, Any]] = {}
        read = [r for r in readings if r.fails or r.passes]
        for fail in (r for r in read if r.fails):
            failed, rest = _profile(fail.candidate, defaults)
            for ok in (r for r in read if r.passes):
                passed, others = _profile(ok.candidate, defaults)
                if rest != others or set(failed) != set(passed):
                    continue
                differ = [k for k in failed if failed[k] != passed[k]]
                if len(differ) != 1 or failed[differ[0]] > passed[differ[0]]:
                    continue
                key = differ[0]
                line = (key, rest,
                        tuple(sorted((k, v) for k, v in failed.items() if k != key)))
                gap = lines.setdefault(line, {"low": -math.inf, "high": math.inf})
                if failed[key] > gap["low"]:
                    gap.update(low=failed[key], fails=fail.candidate.name)
                if passed[key] < gap["high"]:
                    gap.update(high=passed[key], passes=ok.candidate.name)
        found = []
        skipped = [r for r in readings if r.skipped and SAVES_LITTLE in r.skipped]
        for (key, rest, others), gap in lines.items():
            low, high = float(gap["low"]), float(gap["high"])
            if low >= high:
                # A pass under a fail on one setting: `load` read it otherwise than the order
                # holds, so this line isn't narrowed, and the reads say why.
                continue
            setting = key.rsplit(".", 1)[-1]
            least = LEAST_STEP.get(setting, 1.0)
            middle = (low + high) / 2
            step = float(math.floor(middle)) if setting != "infill" else float(round(middle))
            if not low < step < high or high - low <= least:
                found.append(Step(key, gap["fails"], gap["passes"], low, high, None))
                continue
            # A step on this line sliced and saving too little ends it.
            saved = next((r.candidate.name for r in skipped
                          if _on_line(r.candidate, defaults, key, rest, others, low, high)), "")
            if saved:
                found.append(Step(key, gap["fails"], gap["passes"], low, high, None,
                                  f"{saved}, a step between, would save under "
                                  f"{100 * self.least_saving:g}%"))
                continue
            found.append(Step(key, gap["fails"], gap["passes"], low, high, step))
        return found

    def untried(self, readings: Sequence[Reading], defaults: Settings,
                turn: tuple[float, float, float], aims: Sequence[GivesFirst],
                reads: int, holds_of: Callable[[Candidate], Holds],
                may_turn: bool) -> list[str]:
        """What the study didn't try, in words: each gap still open, each target of what gives
        first no candidate took, and the budget where it was spent."""
        said = [f"the step halving it: {s.said()}" for s in self.steps(readings, defaults)
                if s.next is not None]
        tried = [(m, holds_of(r.candidate)) for r in readings[1:]
                 for m in moves(r.candidate, defaults, turn) if m.stronger and not r.error]
        for aim in aims:
            if any(self._target(m, [aim], holds, may_turn) is aim for m, holds in tried):
                continue
            said.append(f"{aim.targets_said(may_turn)}, for {aim.what_said()} giving first in "
                        f"{aim.of}")
        if reads >= self.most_reads:
            said.append(f"anything past its budget of {self.most_reads} strength reads, all "
                        "spent")
        return said


def _on_line(candidate: Candidate, defaults: Settings, key: str, rest: tuple[Any, ...],
             others: tuple[tuple[str, float], ...], low: float, high: float) -> bool:
    mine, own_rest = _profile(candidate, defaults)
    if own_rest != rest or key not in mine:
        return False
    if tuple(sorted((k, v) for k, v in mine.items() if k != key)) != others:
        return False
    return low < mine[key] < high


# --------------------------------------------------------------------------
# A thin margin, and the recommendation's rule (mqucifer/print-shop#433)
# --------------------------------------------------------------------------


def _share(reading: Reading) -> float | None:
    worst = reading.worst
    return None if worst is None else worst.share


def thin(reading: Reading, thin_margin: float = THIN_MARGIN) -> bool:
    """Whether a reading's worst figure leaves less than `thin_margin` of its limit: over 80% of
    it, at 20%. One with no figure says nothing of its margin, so isn't thin."""
    share = _share(reading)
    return share is not None and share > 1.0 - thin_margin + NOISE


def has_margin(reading: Reading, thin_margin: float = THIN_MARGIN) -> bool:
    """Whether a pass has the margin the rule asks (`choose`): a worst figure against a limit,
    leaving at least `thin_margin` of it, that a published test checks, or a provisional row of
    the infill model's below them stands for (`provisional_margin`, mqucifer/print-shop#473)."""
    return reading.passes and _share(reading) is not None and not thin(reading, thin_margin) \
        and not unchecked_margin(reading)


def read_order(rank: int | None, grams: float | None, time_s: int | None,
               asked: int) -> tuple[float, ...]:
    """Where a candidate sliced comes in the reads, where the budget can't read every one
    (mqucifer/print-shop#440): by what most likely gains margin for each gram, which is the
    model's to rank, so the model's rank first, the lowest first; then those it didn't rank,
    the lightest first, then the quickest; and last the order they were asked in."""
    if rank is not None:
        return (0.0, float(rank), float(asked))
    return (1.0, grams if grams is not None else math.inf,
            float(time_s) if time_s is not None else math.inf, float(asked))


def _region_key(region: Region) -> tuple[str, str, str]:
    return region.name, repr(region.shape), repr(region.settings)


def stronger_at(candidate: Candidate, base: Candidate, defaults: Settings,
                aims: Sequence[GivesFirst], holds: Holds, may_turn: bool) -> list[str]:
    """How `candidate` is stronger than `base` where one of `aims` gives first, in words: each
    setting it asks more of than `base` that targets one (`Strategy.check`'s own targets), a
    region `base` hasn't asking more than both parts round it, or a turn. [] where it's
    stronger only where nothing gives first, or not stronger at all."""
    theirs, mine = base.settings.over(defaults), candidate.settings.over(defaults)
    found = moves(Candidate(candidate.name, mine, (), candidate.turn), theirs, base.turn)
    kept = {_region_key(r) for r in base.regions}
    for region in candidate.regions:
        if _region_key(region) in kept:
            continue
        # Stronger than `base` only where it asks more than `base`'s part does there too: a
        # ring of 3 walls isn't stronger than a part of 5.
        asks = {k: getattr(region.settings, k) for k in (*ORDERED, *UNORDERED)
                if getattr(region.settings, k) is not None}
        keys = tuple([k for k in ORDERED if k in asks and all(
            asks[k] > getattr(s, k) for s in (mine, theirs) if getattr(s, k) is not None)]
            + [k for k in UNORDERED if k in asks
               and asks[k] not in (getattr(mine, k), getattr(theirs, k))])
        found.append(Move(f"region {region.name}", bool(keys),
                          f"region {region.name}: {region.settings.said()}", keys, region))
    return [m.said for m in found
            if m.stronger and Strategy._target(m, aims, holds, may_turn) is not None]


@dataclass(frozen=True)
class Choice:
    """The passes a study chooses between, and the one its rule recommends: the lightest pass
    with at least `thin_margin`'s margin, else the pass with the most."""

    #: The passes, the lightest first, then by time.
    passes: tuple[Reading, ...]
    thin_margin: float
    chosen: Reading | None
    why: str

    @property
    def lightest(self) -> Reading | None:
        return self.passes[0] if self.passes else None

    @property
    def most(self) -> Reading | None:
        """The pass with the most margin, the lightest of those with as much."""
        known = [(share, k) for k, r in enumerate(self.passes)
                 if (share := _share(r)) is not None]
        return self.passes[min(known)[1]] if known else self.lightest

    def options(self) -> list[tuple[str, Reading]]:
        """The lightest pass, each between it and the pass with the most margin by grams, and
        that pass, each with its role: what the person chooses between."""
        lightest, most = self.lightest, self.most
        if lightest is None or most is None:
            return []
        if most is lightest:
            return [("the lightest, and the most margin", lightest)]
        end = self.passes.index(most)
        return ([("the lightest", lightest)]
                + [("between", r) for r in self.passes[1:end]]
                + [("the most margin", most)])


def _pct(share: float) -> str:
    return f"{100 * share:.0f}%"


def unchecked_margin(reading: Reading) -> bool:
    """Whether a reading's margin rests on a figure no published test checks: its worst is below
    the densities the tests of its pattern reach (`reading.unchecked`)."""
    worst = reading.worst
    return worst is not None and worst.unchecked


#: What a pass's worst figure resting on no test says, as a figure says it (`Figure.said`).
UNCHECKED = "unchecked: below its tests' densities"


def provisional_margin(reading: Reading) -> bool:
    """Whether a reading's margin rests on a provisional row of the infill model below its
    tests (`infill.BELOW`, mqucifer/print-shop#473): its worst figure is. It's counted, the
    Sponsor's decision of 2026-12-02 on that issue, and said so wherever it's shown."""
    worst = reading.worst
    return worst is not None and worst.provisional and not worst.unchecked


def rests_said(reading: Reading) -> str:
    """What a reading's margin rests on, where that's not a published test, as a tag:
    `, unchecked: ...`, `, provisional: ...`, or ""."""
    if unchecked_margin(reading):
        return f", {UNCHECKED}"
    if provisional_margin(reading):
        return f", {PROVISIONAL}"
    return ""


def choose(readings: Sequence[Reading], thin_margin: float = THIN_MARGIN) -> Choice:
    """The passes read and the one the rule recommends: the lightest pass whose worst figure
    leaves at least `thin_margin` of its limit, counted; where none does, the pass
    with the most margin. A pass with no figure against a limit has a margin not known, not a
    whole one, so it's counted for neither; and one whose worst figure is below its tests'
    densities, with no row of the infill model's there, isn't counted as having the margin, as
    no test checks it. One whose worst figure rests on a provisional row below its tests
    (`infill.BELOW`) is counted, and said provisional (mqucifer/print-shop#473). With no figure
    at all, as with no load cases, it's the lightest. Passes of the same grams and time go by
    their margin. Why, in words."""
    passing = sorted((r for r in readings if r.passes and r.sliced is not None
                      and r.sliced.grams is not None and r.sliced.time_s is not None),
                     key=lambda r: (float(r.sliced.grams or 0),  # type: ignore[union-attr]
                                    int(r.sliced.time_s or 0),  # type: ignore[union-attr]
                                    _share(r) if _share(r) is not None else math.inf))
    found = Choice(tuple(passing), thin_margin, None, "nothing read passes")
    lightest, most = found.lightest, found.most
    if lightest is None or most is None:
        return found
    if all(_share(r) is None for r in passing):
        return replace(found, chosen=lightest,
                       why=f"{lightest.candidate.name} is the lightest pass; with no figure "
                           "against a limit there's no margin to weigh")
    need = _pct(thin_margin)
    wide = [r for r in passing if has_margin(r, thin_margin)]
    chosen = wide[0] if wide else most
    # Each pass lighter than the one chosen, and why it isn't: thin, no figure, or unchecked.
    lighter = []
    for r in passing[:passing.index(chosen)]:
        share = _share(r)
        name = r.candidate.name
        if share is None:
            lighter.append(f"{name} has no figure against a limit, so its margin isn't known")
        elif unchecked_margin(r) and not thin(r, thin_margin):
            lighter.append(f"{name}'s worst figure, at {_pct(share)} of its limit, is "
                           f"{UNCHECKED}, so its margin isn't counted")
        elif r is lightest:
            lighter.append(f"{name} is the lightest pass, its worst figure at {_pct(share)} of "
                           f"its limit" + rests_said(r)
                           + f", a margin under the {need} the rule asks")
    share = _share(chosen) or 0.0
    tag = rests_said(chosen)
    if wide and chosen is lightest:
        why = (f"{chosen.candidate.name} is the lightest pass, its worst figure at "
               f"{_pct(share)} of its limit{tag}, a margin of {_pct(1 - share)}: at least the "
               f"{need} the rule asks")
    elif wide:
        why = ("; ".join(lighter) + f"; {chosen.candidate.name} is the lightest pass with at "
               f"least that, its worst at {_pct(share)}{tag}" + _costs(chosen, lightest))
    else:
        why = (f"no pass has a margin of {need} that the tests check: "
               + "; ".join(lighter) + ("; " if lighter else "")
               + f"{chosen.candidate.name} has the most margin, its worst at {_pct(share)}{tag}"
               + (_costs(chosen, lightest) if chosen is not lightest else ""))
    return replace(found, chosen=chosen, why=why)


def _costs(chosen: Reading, lightest: Reading) -> str:
    """What `chosen` costs over `lightest`, in grams and minutes."""
    a, b = chosen.sliced, lightest.sliced
    if a is None or b is None or a.grams is None or b.grams is None or a.time_s is None \
            or b.time_s is None:
        return ""
    return (f", for {a.grams - b.grams:+.1f} g and {(a.time_s - b.time_s) / 60:+.1f} min over "
            f"{lightest.candidate.name}")
