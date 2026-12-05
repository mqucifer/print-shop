"""Toolsets: the core every run has, and the checks, bench commands and skills of one kind of
object (mqucifer/print-shop#37).

The Sponsor, 2026-11-03: "not everything is going to be a stained glass print". So a check for
one kind of object comes in that kind's toolset, and the core stays general. The request's
`## Kind` names the kind, and a run with none has the core only. A kind may be a base kind with
a qualifier, `furniture-assembly`, and takes the base kind's toolset; `start` refuses a kind that
names no toolset, saying which do, so a run never finds mid-run it hasn't its kind's commands
(mqucifer/print-shop#445). A run from before toolsets has every command, as it had then, and its
needs are read as they were.

**What a need measures.** Each bench need says what it's about, in `check.measures`, from its
toolset's short list, and the harness checks that against its command. In all three stained-glass
runs the hanging requirement was settled on a stand-in, the frame's bounds by `info` or the
whole part's `thin`, where `wall` measures the wall round the hole. A need's words are a weak
signal of what it's about: "wall" is in "the panes sit between the frame's walls" as well as in
"2 mm of wall round the hanging hole", and a check a word list refuses wrongly stops a run. A
short list the need declares is exact: a refusal names the command that measures it, and the
person at each stop reads what each need said it measures beside its quote.

**A limit is the request's.** A measure marked `limited` has no default anywhere: its need gives a
limit, and the figure is in the need's quote, from the request, an answer or a note.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from print_shop.rounds import nudge

if TYPE_CHECKING:
    from print_shop.rounds.needs import Need


@dataclass(frozen=True)
class Measure:
    """One thing a need can be about, and the commands that measure it."""

    name: str
    about: str
    commands: tuple[str, ...]
    #: The command as a need gives it.
    usage: str
    #: An option the command must be given to measure this, such as `--one-body`.
    flag: str = ""
    #: Options that give its limit. A `limited` measure takes one of these, or a need's `number`
    #: with its limit, and the figure is in the need's quote.
    limits: tuple[str, ...] = ()
    limited: bool = False


@dataclass(frozen=True)
class Toolset:
    """What a run has: its bench commands, what its needs may measure, and its skills."""

    kind: str | None
    title: str
    commands: tuple[str, ...]
    measures: tuple[Measure, ...] = ()
    skills: tuple[str, ...] = ()
    #: The skills, by name, a run of this kind must have throughout: given whole in the start, where
    #: no compaction reaches, and never left to a read (mqucifer/print-shop#61). The rest of its
    #: sets' skills are named there and read with `skill`.
    required: tuple[str, ...] = ()
    #: From before toolsets: every command, and needs read as they were.
    legacy: bool = False
    added: tuple[str, ...] = field(default=())
    #: Bench commands the harness runs on every piece at `done` and each stop, beside `thin`,
    #: which `set_aside` refuses on the model's files (`standing.py`, mqucifer/print-shop#52).
    standing: tuple[str, ...] = field(default=())

    def measure(self, name: str) -> Measure | None:
        return next((m for m in self.measures if m.name == name), None)

    def line(self, asked: str | None = None) -> str:
        """The toolset line `start` prints and the state keeps (mqucifer/print-shop#445): the
        kind the request names, the toolset it takes, and its bench commands, so a person sees
        before any call what the run can read."""
        kind = f"`{asked.strip()}`" if asked and asked.strip() else "none"
        title = self.title if self.title.startswith("the ") else f"the {self.title}"
        return f"Kind {kind}: {title} toolset, bench commands {_listed(self.commands)}."

    def said(self, asked: str | None = None) -> str:
        """The line the start gives: which toolset, and what it adds to the core. `asked` is the
        kind the request names, which may have no toolset of its own, or be a base kind's with
        a qualifier (`furniture-assembly`)."""
        if self.kind is None:
            own = (
                f"The request's kind, {asked!r}, has no toolset of its own, so this run's "
                if asked
                else "This run's "
            )
            return (
                f"{own}toolset is the core: the bench commands {_listed(self.commands)}. A "
                "request's `## Kind` adds a kind's own, where it has one: "
                f"{', '.join(f'`{k}`' for k in KINDS)}."
            )
        based = (
            f"The request's kind, {asked!r}, is {self.title} with a qualifier, so "
            if asked and key(asked) != self.kind
            else ""
        )
        this = "this" if based else "This"
        return (
            f"{based}{this} run's toolset is {self.title}: the core's bench commands and "
            f"{_listed(self.added)}, and the `{self.skills[-1]}` skill, which says how to use "
            "them for this kind."
        )


def _listed(names: tuple[str, ...]) -> str:
    return ", ".join(f"`{n}`" for n in names)


CORE_COMMANDS = (
    "info",
    "clearance",
    "readback",
    "rays",
    "thin",
    "wall",
    "pause",
    "params",
    "render",
    "layout",
    "faces",
    "slice",
    # The second image's, with FreeCAD (mqucifer/print-shop#142): physics as a project needs it.
    "fit-on",
    "bend",
)
CORE_SKILLS = ("bench", "cadquery", "references")
#: What every run builds with and checks with. On `suncatcher-3` neither was read in 325 calls,
#: named among 15 skills in one line (mqucifer/print-shop#61).
CORE_REQUIRED = ("cadquery", "using-the-bench")
CORE_MEASURES = (
    Measure(
        "size",
        "the part's outer size, volume, bodies or flat heights, as a whole",
        ("info",),
        "info FILE",
    ),
    Measure(
        "fit",
        "the gap or overlap between parts, or between a file's solids",
        ("clearance",),
        "clearance A.step B.step --min-gap G",
    ),
    Measure(
        "cut",
        "a cut or a join changed the body by what it should",
        ("readback",),
        "readback BEFORE.step AFTER.step --expect-delta V",
    ),
    Measure(
        "hole",
        "a cut feature's size, depth or floor, read from its axis",
        ("rays",),
        "rays FILE --centre X,Y,Z --d D",
    ),
    Measure(
        "wall",
        "the wall round one hole, such as the hole a piece hangs from",
        ("wall",),
        "wall FILE --hole X,Y,Z --min-wall W",
    ),
    Measure(
        "printable",
        "nothing narrower than the nozzle, no floor under a layer, no tiny piece",
        ("thin",),
        "thin FILE",
    ),
    Measure(
        "one-piece",
        "the part is one connected solid",
        ("thin",),
        "thin FILE --one-body",
        flag="--one-body",
    ),
    Measure(
        "insert",
        "the layer to pause after to drop an insert in, and the room over it",
        ("pause",),
        "pause FILE --pocket-z Z --pane-thickness T --min-room R",
    ),
    Measure(
        "parameter",
        "a top-level number moves every piece it should",
        ("params",),
        "params SCRIPT --set NAME=VALUE",
    ),
    # A section's readings (mqucifer/print-shop#101): on `eval-edges-5` a 2 mm wall need on
    # `slice` was refused as `size`, `info`'s, and the wall was held by nothing but the script.
    Measure(
        "section",
        "the part cut at a level: how many pieces and holes there are, or a piece's least width "
        "or size across, such as a straight wall's thickness or a tab standing free of its wall",
        ("slice",),
        "slice FILE --at z=H [--box NAME=X0,Y0,Z0,X1,Y1,Z1]",
    ),
    # A design run approved a snap-on lid that could never be fitted: the hold was read, and the
    # way on and the bend weren't (mqucifer/print-shop#142).
    Measure(
        "way-on",
        "a part's way on: what it passes through at each step from out to where it sits, and "
        "how deep, which is how far something has to bend to let it pass",
        ("fit-on",),
        "fit-on LID.step --onto BASE.step --along +z --from MM",
    ),
    Measure(
        "bend",
        "the strain an arm takes across its layers when it's pushed aside, such as a snap clip "
        "as its part goes on, against what its material takes",
        ("bend",),
        "bend FILE --arm X0,Y0,Z0,X1,Y1,Z1 --root AXIS=AT --push MM --toward DIR",
    ),
)
CORE = Toolset(
    None, "the core", CORE_COMMANDS, CORE_MEASURES, CORE_SKILLS, required=CORE_REQUIRED
)

#: `capture` and `panes` read a pane in its pocket, held by lips: only stained glass has those.
#: `light` and `thickness` read what a person sees through a pane. `pause` stays in the core: an
#: insert dropped in mid-print, a nut or a magnet, is any kind's.
#: `pieces` reads a picture's pieces into a piece map, checks it against glass-cutting rules,
#: fixes it piece by piece and builds its frame and panes (mqucifer/print-shop#152,
#: mqucifer/print-shop#153), and makes a dome shade's map from rules and cuts it into flat slices
#: (mqucifer/print-shop#154). It reads a map and makes the part, as `layout` reads a layout: no
#: need names it, and the part it builds is checked by the others.
STAINED_GLASS_COMMANDS = ("capture", "panes", "light", "thickness", "pieces")
STAINED_GLASS = Toolset(
    "stained-glass",
    "stained glass",
    CORE_COMMANDS + STAINED_GLASS_COMMANDS,
    CORE_MEASURES
    + (
        Measure(
            "pane-hold",
            "each pane held by its lips on both faces, wherever its play lets it sit",
            ("capture",),
            "capture FRAME --pocket-z Z --clearance C --pane-thickness T --min-lip M --panes N",
        ),
        Measure(
            "pane-fit",
            "a pane from each opening, and how it fits its pocket",
            ("panes",),
            "panes FRAME --pocket-z Z --clearance C",
        ),
        Measure(
            "light",
            "the share of each pane open straight through the frame, as light passes",
            ("light",),
            "light FRAME PANE... --min-open P",
            limits=("--min-open",),
            limited=True,
        ),
        Measure(
            "pane-thickness",
            "how thick each pane is, straight through",
            ("thickness",),
            "thickness PANE... --max T",
            limits=("--max", "--min"),
            limited=True,
        ),
    ),
    CORE_SKILLS + ("designing-stained-glass",),
    required=("designing-stained-glass", *CORE_REQUIRED),
    added=STAINED_GLASS_COMMANDS,
    standing=("light", "capture", "pause"),
)
#: `load` and `fit-bed`, with their measures: the parts under the request's weight, and each
#: against the bed (mqucifer/print-shop#156). Furniture has them, and an enclosure too, as a clip
#: or a mount carries a load as well as having edges a finger meets (mqucifer/print-shop#512).
#: The weight is the request's, with no default, so a `load` need quotes it; a `lift` need, the
#: assembly lifted by one part with the rest hanging by their own weight
#: (mqucifer/print-shop#170), has no figure to quote. **No standing checks:** which file is the
#: assembly, and what weight goes where, are a need's to say.
LOAD_COMMANDS = ("load", "fit-bed")
LOAD_MEASURES = (
    Measure(
        "load",
        "the joined parts under the request's weight: each part's strain against its "
        "layers, each joint's force, and how far the loaded place moves",
        ("load",),
        "load assembly.json --weight KG --at X,Y,Z",
        limits=("--weight",),
        limited=True,
    ),
    # Lifted by one part (mqucifer/print-shop#170): its limit is the parts' own weight, which
    # the bench works out, so the request gives none.
    Measure(
        "lift",
        "the joined parts lifted by one of them, every other hanging by its own weight: "
        "each joint's force, and a dovetail's latch against what it has to hold",
        ("load",),
        "load assembly.json --lift PART",
        flag="--lift",
    ),
    Measure(
        "bed-fit",
        "each part fits the bed, laid on the side it's printed on",
        ("fit-bed",),
        "fit-bed assembly.json",
    ),
)
#: A case round bought parts: a box and its lid, fitted to boards, a fan or a plug, with softened
#: edges (mqucifer/print-shop#60). The core holds most of what it needs: references drawn by
#: whoever writes the request, `clearance` round them, its `--max-gap` for a lid that mustn't be
#: loose (a `fit` need), and `rays`, `thin`, `wall`, `info` and `render --cut`. It adds `edges`,
#: each outside edge sharp or rounded, and its skill. A clip, a mount or a bracket is soft-edged
#: and carries a load, so it adds `load` and `fit-bed` as furniture has them, and
#: `designing-furniture` to read for how (mqucifer/print-shop#512).
#:
#: **No standing checks.** A standing check runs with no need behind it, so it needs a limit of
#: the bench's own and the files it reads. An edge's radius is the request's, with no default,
#: and which files close the case is the model's to say, so `edges` is a need's check, settled
#: with the request's radius, and `thin` reads every file as for any kind.
ENCLOSURE_COMMANDS = ("edges", *LOAD_COMMANDS)
ENCLOSURE = Toolset(
    "enclosure",
    "enclosure",
    CORE_COMMANDS + ENCLOSURE_COMMANDS,
    CORE_MEASURES
    + (
        Measure(
            "edges",
            "each outside edge a finger meets rounded, to at least the request's radius: a sharp "
            "edge is radius 0",
            ("edges",),
            "edges FILE... --min-radius R",
            limits=("--min-radius",),
            limited=True,
        ),
    )
    + LOAD_MEASURES,
    # Its own skill last: `said` names it as the one that says how to use the kind's commands.
    CORE_SKILLS + ("designing-furniture", "designing-enclosures"),
    # Its own, the core's two, and the clearances and walls a printed case is sized by
    # (mqucifer/print-shop#60, mqucifer/print-shop#61).
    required=("designing-enclosures", *CORE_REQUIRED, "ref-fdm"),
    added=ENCLOSURE_COMMANDS,
)
#: Furniture: a part bigger than the bed, printed as several and joined, that carries a weight
#: (mqucifer/print-shop#156, M20's side table). `load` reads the joined parts under the request's
#: weight, with FreeCAD's FEM in the second image, and `fit-bed` each part against the bed.
FURNITURE_COMMANDS = LOAD_COMMANDS
FURNITURE = Toolset(
    "furniture",
    "furniture",
    CORE_COMMANDS + FURNITURE_COMMANDS,
    CORE_MEASURES + LOAD_MEASURES,
    CORE_SKILLS + ("designing-furniture",),
    required=("designing-furniture", *CORE_REQUIRED),
    added=FURNITURE_COMMANDS,
)
KINDS = {
    STAINED_GLASS.kind: STAINED_GLASS,
    ENCLOSURE.kind: ENCLOSURE,
    FURNITURE.kind: FURNITURE,
}
#: A run from before toolsets: every command it had then, its skills, and needs read as they were.
EVERY = Toolset(
    None,
    "every command, from before toolsets",
    CORE_COMMANDS + ("capture", "panes"),
    skills=CORE_SKILLS,
    legacy=True,
)


def key(kind: str) -> str:
    """A kind as a request may write it, `Stained glass`, as its toolset's key."""
    return re.sub(r"[\s_]+", "-", kind.strip().casefold())


def _based(kind: str) -> list[Toolset]:
    """The toolsets a kind names: its own, or else each base kind's whose words it holds in
    order, with a qualifier before or after, `furniture-assembly` furniture's
    (mqucifer/print-shop#445). A kind that holds two kinds' words names both."""
    said = key(kind)
    own = KINDS.get(said)
    if own is not None:
        return [own]
    words = said.split("-")
    found = []
    for base, toolset in KINDS.items():
        wanted = str(base).split("-")
        if any(words[at : at + len(wanted)] == wanted for at in range(len(words))):
            found.append(toolset)
    return found


def base_of(kind: str | None) -> str | None:
    """The base kind a kind qualifies, `furniture` for `furniture-assembly`, or None: for no
    kind, a toolset's own kind, and a kind that names no one toolset. A run takes the base kind's
    lessons as it takes its toolset (mqucifer/print-shop#445)."""
    if kind is None or not kind.strip():
        return None
    found = _based(kind)
    if len(found) == 1 and found[0].kind != key(kind):
        return found[0].kind
    return None


def named(kind: str | None) -> Toolset:
    """The toolset for a kind: its own, a base kind's it qualifies, or the core for none. A kind
    that names no one toolset gets the core here, for a run started before `start` refused it
    (`refusal`), which carries on as it began."""
    if kind is None or not kind.strip():
        return CORE
    found = _based(kind)
    return found[0] if len(found) == 1 else CORE


def refusal(kind: str | None) -> str | None:
    """Why `start` refuses a request's kind, or None: a kind that names no toolset, or two, would
    run with the core and no kind's own commands, found only mid-run (mqucifer/print-shop#445,
    a `furniture-assembly` run that couldn't call `load` or `fit-bed`). No kind is the core, as
    the request means it."""
    if kind is None or not kind.strip() or len(_based(kind)) == 1:
        return None
    found = _based(kind)
    have = ", ".join(f"`{k}`" for k in KINDS)
    if found:
        why = f"names more than one kind's toolset, {_listed(tuple(str(t.kind) for t in found))}"
    else:
        why = "has no toolset"
    # Once each: `load` and `fit-bed` come in two kinds' (mqucifer/print-shop#512).
    own = tuple(dict.fromkeys(c for t in KINDS.values() for c in t.added))
    return (
        f"the request's `## Kind`, `{kind.strip()}`, {why}, so it would get the core toolset, "
        f"without any kind's own bench commands ({_listed(own)}). The kinds with a toolset are "
        f"{have}, each also with a qualifier, such as `furniture-assembly`. Name one, or leave "
        "`## Kind` out for the core"
    )


def of_run(kind: str | None, toolsets: bool) -> Toolset:
    """A run's toolset: `toolsets` is false for a run from before them."""
    return named(kind) if toolsets else EVERY


def homes(command: str) -> tuple[Toolset, ...]:
    """The kinds' toolsets a command comes in, none for the core's: `load` comes in both
    furniture's and an enclosure's (mqucifer/print-shop#512)."""
    return tuple(t for t in KINDS.values() if command in t.added)


def said_in(found: tuple[Toolset, ...]) -> str:
    """Where a command or a measure is, as a refusal says it: `the furniture toolset`, or `the
    enclosure and furniture toolsets`."""
    titles = [t.title for t in found]
    if len(titles) == 1:
        return f"the {titles[0]} toolset"
    return f"the {', '.join(titles[:-1])} and {titles[-1]} toolsets"


def _listing(toolset: Toolset) -> str:
    return "; ".join(f"`{m.name}`, {m.about}" for m in toolset.measures)


def _figure_in(value: float, quote: str) -> bool:
    shown = f"{value:g}"
    return re.search(rf"(?<![\d.]){re.escape(shown)}(?![\d])", quote) is not None


def wrong_with(need: Need, toolset: Toolset, said: str = "") -> list[str]:
    """What's wrong with a bench need's check in this toolset: its command, what it says it
    measures, and its limit. Nothing, for a run from before toolsets. `said` is what a person
    said, where a limit's figure may be found to quote."""
    if toolset.legacy or need.by != "bench":
        return []
    shown = f"the need {need.id!r}"
    words = need.argv()
    command = words[0] if words else ""
    if command and command not in toolset.commands:
        home = homes(command)
        if home:
            return [
                f"{shown}: `{command}` is in {said_in(home)}, and this run's is "
                f"{toolset.title}: a request's `## Kind` loads it"
            ]
        return [f"{shown}: `{command}` isn't a bench command of this run's"]
    if not need.measures:
        return [
            f"{shown}: `check.measures` says what this need is about, one of: {_listing(toolset)}"
        ]
    measure = toolset.measure(need.measures)
    if measure is None:
        other = tuple(t for t in KINDS.values() if t.measure(need.measures))
        there = f": it's in {said_in(other)}" if other else ""
        return [
            f"{shown}: `{need.measures}` isn't a measure of this run's toolset{there}. Its "
            f"measures are: {_listing(toolset)}"
        ]
    if command not in measure.commands:
        own = [m.name for m in toolset.measures if command in m.commands]
        theirs = (
            f". `{command}` measures {', '.join(f'`{m}`' for m in own)}, if that's what it's about"
            if own
            else ""
        )
        return [
            f"{shown} is about `{measure.name}`, {measure.about}, and `{command}` doesn't measure "
            f"that: `{measure.commands[0]}` does, as `{measure.usage}`{theirs}"
        ]
    given = nudge.options(words)
    if measure.flag and measure.flag not in given:
        fits = _fitting(toolset, measure, command, given, need)
        instead = (
            f". As it is, `{command}` reads `{fits.name}`, {fits.about}: declare it "
            f'`"measures": "{fits.name}"` if that\'s what it\'s about'
            if fits is not None
            else ""
        )
        return [f"{shown}: `{measure.name}` is read by `{command}` with `{measure.flag}`{instead}"]
    if measure.limited:
        fits = _fitting(toolset, measure, command, given, need)
        if fits is not None and fits.flag:
            # The command carries another measure's own option, so the need is about that
            # measure: a `load` need given `--lift` is a `lift` (mqucifer/print-shop#462), and
            # asking for a limit sends the run looking for one where there's none to find.
            return [_measured_by(shown, measure, command, fits)]
        return _limit_wrong(need, measure, given, shown, said)
    return []


def _fitting(
    toolset: Toolset, measure: Measure, command: str, given: nudge.Options, need: Need
) -> Measure | None:
    """Another of the toolset's measures its command reads as given: one whose own option it
    carries before one with none, and a limited one only with its limit given."""
    fits = [
        m
        for m in toolset.measures
        if m is not measure
        and command in m.commands
        and (not m.flag or m.flag in given)
        and (not m.limited or need.number or any(o in given for o in m.limits))
    ]
    return max(fits, key=lambda m: bool(m.flag), default=None)


def _measured_by(shown: str, measure: Measure, command: str, other: Measure) -> str:
    """The refusal of a need whose command carries another measure's own option."""
    if other.limited:
        takes = f"with its limit, {' or '.join(f'`{o}`' for o in other.limits)}"
    else:
        takes = "which takes no limit"
    return (
        f"{shown} is about `{measure.name}`, and its `{command}` is given `{other.flag}`: that "
        f"reads `{other.name}`, {other.about}, {takes}. Declare it "
        f'`"measures": "{other.name}"`, as `{other.usage}`'
    )


#: A sentence, or a line of a list, as a quote is taken from what a person said.
SENTENCE = re.compile(r"[^.!?\n]+(?:\.(?=\d)[^.!?\n]*)*[.!?]?")


def _said_with(figure: float, said: str) -> str:
    """The first sentence of what a person said that holds the figure, to quote, or nothing."""
    for found in SENTENCE.findall(said):
        one = str(found).strip().lstrip("-*#0123456789. )").strip()
        if one and _figure_in(figure, one):
            return one
    return ""


def _limit_wrong(
    need: Need, measure: Measure, given: nudge.Options, shown: str, said: str = ""
) -> list[str]:
    """A limit from the request, never a default: given, and its figure in the need's quote."""
    figures: list[float] = []
    for option in measure.limits:
        for value in given.get(option, ()):
            try:
                figures.append(float(value))
            except ValueError:
                continue
    if need.number:
        figures += [v for v in (need.at_least, need.at_most) if v is not None]
    ways = " or ".join(f"`{o}`" for o in measure.limits)
    if not figures:
        return [
            f"{shown}: a `{measure.name}` need gives its limit, {ways}, or a `number` with its "
            "limit. There's no default: the limit is the request's, so ask for it with "
            "`questions` if you weren't given one"
        ]
    if need.source not in ("request", "answer", "note", "pick"):  # `needs.QUOTED`
        return [
            f"{shown}: a `{measure.name}` limit is the request's, so its `source` is `request`, "
            f"`answer`, `note` or `pick`, with the words that give it in `quote`, not "
            f"`{need.source}`"
        ]
    missing = [f for f in figures if not _figure_in(f, need.quote)]
    if missing:
        named = ", ".join(f"{f:g}" for f in missing)
        found = _said_with(missing[0], said)
        # Each figure a check holds is in its quote: one to copy, where a person said it
        # (mqucifer/print-shop#191).
        copy = f', such as `"quote": "{found}"`' if found else ""
        return [
            f"{shown}: its limit {named} isn't in its quote. A `{measure.name}` limit is the "
            f"request's: quote the words that give it{copy}, or ask for it with `questions`"
        ]
    return []
