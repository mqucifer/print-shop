"""What the part must do, each need saying how it's checked, and the check against a reading.

Intake's result. A need is checked by a named bench command and its limit, or by the Sponsor's
eye. The harness runs these itself at `done`, so the model's word and a tool's success don't
count. Like `cad_eval`'s `plan.py`, a need says where it came from, and a quote from the Sponsor is
held to their words, with the miss quoting the model's own entry. Unlike it, nothing gates work on
this: writing and running are open throughout intake.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import json
import math
import re
import shlex
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from typing import Any

from print_shop.bench import cli, limits
from print_shop.rounds import reports, toolsets
from print_shop.rounds.toolsets import Toolset

#: `note` is a person's note relayed to the model, so a Sponsor's words aren't marked `derived`.
SOURCES = ("request", "answer", "note", "pick", "reference", "derived", "chosen")
#: Sources quoted in a person's own words: a pick's reason is one (mqucifer/print-shop#54), as on
#: `eval-unnamed-1` a need quoting the stand-in's pick was refused and cost a round of questions.
QUOTED = ("request", "answer", "note", "pick")
COMMANDS = (
    "info",
    "clearance",
    "readback",
    "rays",
    "panes",
    "capture",
    "thin",
    "pause",
    "wall",
    "params",
    "render",
    "light",
    "thickness",
    "layout",
    "edges",
    "faces",
    "slice",
    "fit-on",
    "bend",
    "pieces",
    "load",
    "optimise",
    "fit-bed",
    "measure",
)
#: A bench command that's a reference for a design round, never a part: `optimise`, where a part's
#: load goes (mqucifer/print-shop#286). No need is checked by it: the part a run makes is read by
#: `load` and the other checks, and what `optimise` keeps passes nothing.
REFERENCE = ("optimise",)
#: Verdicts that are no answer: they never pass a need, whatever it says.
UNSURE = ("DISAGREE", "NO ANSWER", "UNREAD")
#: The bench saying that what it checks is wrong. On `cup-1` a need passed on `capture`'s FAIL:
#: a need can't ask for the check to fail. Nor for a hold by a body joined to nothing else in its
#: file (mqucifer/print-shop#122): a part meant to be apart is its own file, read as one.
WRONG = ("FAIL", "HELD BY A SEPARATE BODY")
GOOD = ("OK", "CLEAR", "TOUCHING")
GEOMETRY = (".step", ".stp", ".stl", ".brep")
#: The kind of need whose check is the side a file lies on, as `done`'s `on_bed` gives it.
BED = "bed"
#: A need's keys that tie it to the request's lines (`request.py`).
MARKS = ("covers", "fixed", "figure")
#: The sides a file can lie on, as `done`'s `on_bed` names them (mqucifer/print-shop#66), and a
#: bed need's `side` (mqucifer/print-shop#73).
SIDES = ("-z", "+z", "-x", "+x", "-y", "+y")
#: Words in an eye need's `look_for` that ask the eye which side of a part lies on the bed. On
#: `eval-edges-2` a stop was raised only to confirm the box prints on its floor, which `on_bed`
#: already held: the side is a bed need's (mqucifer/print-shop#73). Read in `look_for` alone, what
#: the eye is asked to judge, so an eye need on a feature's look, whose `what` says how it
#: prints, isn't refused for it. A hold is `holds.py`'s: never an eye need.
PRINT_SIDE = re.compile(
    r"\b(?:print(?:ing)? orientation|orientation (?:on|for|to) (?:the )?(?:bed|print(?:ing)?)"
    r"|print(?:ing)? side|bed (?:side|face)|(?:on|to|against|toward|towards|facing) the "
    r"(?:print )?bed|which (?:way|side) (?:it|they|the \w+) prints?"
    r"|print(?:s|ed|ing)? (?:on|with) (?:its|their|the|a|an) [\w -]{0,30}?(?:side|face|floor"
    r"|base|bottom|top|back|edge|end|outside|inside|lip|rim)s?\b(?: (?:down|up))?"
    r"|print(?:s|ed|ing)? (?:upright|flat|standing|lying|on (?:its|their) (?:end|side)s?)"
    r"|upside[ -]down|(?:face|side|floor|base|bottom|top|lip|rim|outside|inside|opening|open "
    r"top)[ -]down)\b"
)


def normal(text: str) -> str:
    """As `cad_eval`'s `plan.loose`: a quote isn't judged on markup, layout or how a unit reads."""
    text = re.sub(r"[*`_]", "", text).replace("−", "-").replace("×", "x")
    text = re.sub(r"\s+", " ", text).strip().casefold()
    text = re.sub(r"(\d)\s*mm\b", r"\1 mm", text)
    text = re.sub(r"(\d)\s*(?:°|degrees?\b|deg\b)", r"\1 deg", text)
    return re.sub(r"(\d(?:\s*mm)?)\s*(?:x|by)\s*(?=-?\.?\d)", r"\1 x ", text)


@dataclass
class Need:
    id: str
    what: str
    source: str
    by: str  # bench or eye
    quote: str = ""
    # A bench need's.
    command: str = ""
    verdicts: list[str] = field(default_factory=list)
    number: str = ""
    at_least: float | None = None
    at_most: float | None = None
    # An eye need's, and why no bench command measures a line of the request it covers.
    look_for: str = ""
    no_bench: str = ""
    # The request's lines it covers (`request.py`), whether it's a non-negotiable's, and how a
    # non-negotiable's figure is read, such as a lip before or after play.
    covers: list[str] = field(default_factory=list)
    fixed: bool = False
    figure: str = ""
    # What a bench need is about, from its toolset's short list (`toolsets.py`).
    measures: str = ""
    # A bed need's: which file, and which side of it as the script stores it, lies on the bed.
    # `done` checks it against its `on_bed` (mqucifer/print-shop#73).
    file: str = ""
    side: str = ""

    def argv(self) -> list[str]:
        return shlex.split(self.command)

    def files(self) -> list[str]:
        """The geometry a bench need's command names, which a clean run has to make or be given."""
        return [w for w in self.argv() if not w.startswith("-") and w.lower().endswith(GEOMETRY)]

    def plain(self) -> dict[str, Any]:
        """What it says, without what it leaves out: a need that isn't fixed doesn't say so."""
        found = {k: v for k, v in asdict(self).items() if v not in ("", [], None)}
        if not self.fixed:
            found.pop("fixed", None)
        return found

    def limit(self) -> str:
        """The limit as a reading's line says it."""
        if self.by == BED:
            return f"`on_bed` gives `{self.file}` its {self.side} side"
        wanted = f"verdict {' or '.join(self.verdicts)}" if self.verdicts else "exit 0"
        if self.number:
            low = f" at least {self.at_least}" if self.at_least is not None else ""
            high = f" at most {self.at_most}" if self.at_most is not None else ""
            return f"{wanted}, `{self.number}`{low}{high}"
        return wanted


def _bound(entry: dict[str, Any], key: str, wrong: list[str], shown: str) -> float | None:
    value = entry.get(key)
    if value is None:
        return None
    if isinstance(value, str):
        with contextlib.suppress(ValueError):
            value = float(value)
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        wrong.append(f"{shown}: `{key}` is one number")
        return None
    return float(value)


def _unquoted(source: str, quote: str, theirs: str, relayed: str, picked: str) -> str:
    """Why a quote isn't from its source, naming the source it is from, or nothing if it is."""
    where = {
        "note": (relayed, "which isn't in a note you were sent"),
        "pick": (picked, "which isn't in a pick's reason you were sent"),
    }
    text, said = where.get(source, (theirs, "which isn't in the request or the answers"))
    if quote in text:
        return ""
    others = (
        ("note", relayed, "a note", "`note`"),
        ("pick", picked, "a pick's reason", "`pick`"),
        ("answer", theirs, "the request or an answer", "`request` or `answer`"),
    )
    for other, found, kind, named in others:
        if other != source and not (other == "answer" and source == "request") and quote in found:
            return f"{said}, but is in {kind}: its `source` is {named}"
    return said


#: A need's own keys, and its check's: a key sent in the other's place is refused with where it
#: goes (mqucifer/print-shop#145).
NEED_KEYS = ("id", "what", "source", "quote", "check", *MARKS)
CHECK_KEYS = (
    "by",
    "measures",
    "command",
    "verdicts",
    "number",
    "at_least",
    "at_most",
    "look_for",
    "no_bench",
    "file",
    "side",
)
#: The `needs` tool's own arguments, which go beside the list and in no need.
TOOL_KEYS = ("needs", "try", "why_changed", "against_note")
#: A check with a number's limit, as a refusal shows where one goes.
LIMIT_SHAPE = (
    '"check": {"by": "bench", "measures": "...", "command": "...", "number": "pairs.0.gap_mm", '
    '"at_least": 0.2, "at_most": 0.4}'
)


def _named(keys: list[str]) -> str:
    """Keys as a refusal names them: "`at_least`, `at_most` and `number`"."""
    shown = [f"`{k}`" for k in keys]
    return shown[0] if len(shown) == 1 else f"{', '.join(shown[:-1])} and {shown[-1]}"


def misplaced(entry: dict[str, Any], shown: str) -> list[str]:
    """Each key of a need that isn't where it goes, with its place (mqucifer/print-shop#145). A
    refusal that only lists a need's keys says a key is wrong and not where it belongs: in an
    eval a number's limit sent beside `check` was refused twice, the second time with `number`
    moved and its limits left, before the model found they go inside it. So a check's key at
    the need's top level is told to go inside `check`, a need's key inside `check` to go
    beside it, and the tool's own beside the list; only a key that's nobody's gets the list."""
    wrong: list[str] = []
    unknown = sorted(set(entry) - set(NEED_KEYS), key=str)
    inside = [k for k in unknown if k in CHECK_KEYS]
    beside = [k for k in unknown if k in TOOL_KEYS]
    if inside:
        goes = "goes" if len(inside) == 1 else "go"
        limit = f", as {LIMIT_SHAPE}" if {"number", "at_least", "at_most"} & set(inside) else ""
        wrong.append(
            f"{shown}: {_named(inside)} {goes} inside `check`, beside `by`, not beside "
            f"`check`{limit}"
        )
    if beside:
        goes = "is the `needs` tool's own argument: it goes" if len(beside) == 1 else (
            "are the `needs` tool's own arguments: they go"
        )
        wrong.append(f"{shown}: {_named(beside)} {goes} beside the `needs` list, in no need")
    rest = [k for k in unknown if k not in inside and k not in beside]
    if rest:
        wrong.append(
            f"{shown}: it has only id, what, source, quote, check, covers, fixed and figure: "
            f"not {_named([str(k) for k in rest])}"
        )
    check = entry.get("check")
    if isinstance(check, dict):
        outside = sorted(k for k in check if k in NEED_KEYS and k != "check")
        if outside:
            goes = "goes" if len(outside) == 1 else "go"
            wrong.append(
                f"{shown}: {_named(outside)} {goes} beside `check`, at the need's top level, "
                "not inside it"
            )
    return wrong


def read(
    raw: Any,
    said_by_sponsor: str,
    notes: str = "",
    toolset: Toolset | None = None,
    picks: str = "",
    keep: bool = False,
) -> tuple[list[Need], list[str]]:
    """The needs, or what's wrong with them. `said_by_sponsor` is the request and the answers,
    `notes` what was relayed, and `picks` each pick's reason and fix-first: each is its own source,
    so a need says which it came from. With a `toolset`, each bench need's check is in it and
    measures what the need says it's about.

    With `keep`, each need whose `check` is an object comes back with what's wrong, so a `try`
    can read the checks that can still be run (`readable`) beside the mistakes: 38 of the 106
    `needs` refused for a mistake were tries, refused before any check was read
    (mqucifer/print-shop#93)."""
    wrong: list[str] = []
    try:
        entries = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError as exc:
        return [], [f"`needs` isn't JSON: {exc}"]
    if not isinstance(entries, list) or not entries:
        return [], ["`needs` is a list with at least one need"]
    found: list[Need] = []
    seen: set[str] = set()
    theirs = normal(said_by_sponsor)
    relayed = normal(notes)
    picked = normal(picks)
    for entry in entries:
        if not isinstance(entry, dict):
            wrong.append("each need is an object")
            continue
        shown = f"the need {str(entry.get('id'))!r}"
        wrong += misplaced(entry, shown)
        need_id = entry.get("id")
        if not isinstance(need_id, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", need_id):
            wrong.append(f"{shown}: `id` is a short name, of letters, digits, `.`, `_` or `-`")
            need_id = str(need_id)
        elif need_id in seen:
            wrong.append(f"{shown}: two needs have this id")
        seen.add(need_id)
        what = str(entry.get("what") or "").strip()
        if not what:
            wrong.append(f"{shown}: `what` says what it must do")
        source = entry.get("source")
        if source not in SOURCES:
            wrong.append(f"{shown}: `source` is one of {', '.join(SOURCES)}")
        quote = str(entry.get("quote") or "")
        if source in QUOTED:
            if not quote.strip():
                wrong.append(f"{shown} comes from the {source}: give its `quote`, their own words")
            else:
                said = _unquoted(str(source), normal(quote), theirs, relayed, picked)
                if said:
                    wrong.append(f'{shown} quotes "{quote}", {said}')
        check = entry.get("check")
        if not isinstance(check, dict):
            wrong.append(
                f'{shown}: `check` is {{"by": "bench", ...}}, {{"by": "eye", ...}} or '
                '{"by": "bed", ...}'
            )
            continue
        need = Need(need_id, what, str(source), str(check.get("by")), quote)
        _marks(need, entry, wrong, shown)
        if check.get("by") == "eye":
            need.look_for = str(check.get("look_for") or "").strip()
            need.no_bench = str(check.get("no_bench") or "").strip()
            if not need.look_for:
                wrong.append(f"{shown}: `look_for` says what the Sponsor's eye is judging")
            elif PRINT_SIDE.search(normal(need.look_for)):
                wrong.append(eye_on_side(shown, need.look_for))
        elif check.get("by") == BED:
            _bed_check(need, check, wrong, shown)
        elif check.get("by") == "bench":
            before = len(wrong)
            _bench_check(need, check, wrong, shown)
            if toolset is not None and len(wrong) == before:
                wrong += toolsets.wrong_with(
                    need, toolset, "\n".join([said_by_sponsor, notes, picks])
                )
        else:
            wrong.append(f"{shown}: `check.by` is bench, eye or bed")
        found.append(need)
    if keep:
        return found, wrong
    return ([], wrong) if wrong else (found, [])


def readable(need: Need, toolset: Toolset | None = None) -> bool:
    """Whether a bench need's command can be run at all, whatever else is wrong with the need: it
    parses, and names a bench command, of this run's toolset where there's one. A `try` reads
    each check that can, and only these (mqucifer/print-shop#93)."""
    if need.by != "bench":
        return False
    try:
        words = need.argv()
    except ValueError:
        return False
    if not words or words[0] not in COMMANDS or words[0] in REFERENCE:
        return False
    return toolset is None or toolset.legacy or words[0] in toolset.commands


def _marks(need: Need, entry: dict[str, Any], wrong: list[str], shown: str) -> None:
    """What ties a need to the request's lines. Whether they're the right lines is `request.held`'s
    to say, against the request."""
    covers = entry.get("covers") or []
    if isinstance(covers, str):
        covers = [covers]
    if not isinstance(covers, list) or not all(isinstance(c, str) for c in covers):
        wrong.append(
            f'{shown}: `covers` names the request\'s lines it covers, such as ["R1", "N2"]'
        )
        covers = []
    need.covers = list(dict.fromkeys(c.strip() for c in covers))
    fixed = entry.get("fixed", False)
    if isinstance(fixed, str) and fixed.strip().lower() in ("true", "false"):
        fixed = fixed.strip().lower() == "true"
    if not isinstance(fixed, bool):
        wrong.append(f"{shown}: `fixed` is true or false")
        fixed = False
    need.fixed = fixed
    figure = entry.get("figure") or ""
    if not isinstance(figure, str):
        wrong.append(f"{shown}: `figure` says in words how its line's figure is read")
        figure = ""
    need.figure = figure.strip()


def eye_on_side(shown: str, look_for: str) -> str:
    """The refusal of an eye need that asks which side lies on the bed, said so the model knows
    what to send next in one reading (mqucifer/print-shop#73)."""
    said = PRINT_SIDE.search(normal(look_for))
    words = f' ("{said.group(0)}")' if said else ""
    return (
        f"{shown} asks the eye which side it prints on{words}. That isn't an eye need: `done` "
        f"checks the side against its `on_bed`, so send it as a bed need, {BED_SHAPE}, with the "
        "side as your script stores the file, and the same `source`, `quote` and `covers`. If "
        "this eye need judges more than the side, such as how a feature looks as printed, keep "
        "it for that, with `look_for` naming only what the eye judges, and send the bed need "
        "beside it. Whether a part is held is the bench's, never the eye's: `clearance "
        "<holder> <held part> --slide <its way out>`, with `HELD`"
    )


#: A bed need's check, as a refusal shows it.
BED_SHAPE = '"check": {"by": "bed", "file": "lid.step", "side": "+z"}'


def _bed_check(need: Need, check: dict[str, Any], wrong: list[str], shown: str) -> None:
    """A bed need's file and side: one file the run prints, and one of `SIDES`, as `on_bed`
    takes them (mqucifer/print-shop#73)."""
    need.file = str(check.get("file") or "").strip().removeprefix("/work/").removeprefix("./")
    side = str(check.get("side") or "").strip().lower()
    if side in ("z", "x", "y"):
        side = "+" + side
    need.side = side
    shape = f"a bed need's check is {BED_SHAPE}"
    if not need.file or not need.file.lower().endswith(GEOMETRY):
        wrong.append(
            f"{shown}: `file` names the one file that lies on the bed, as `part` names it: {shape}"
        )
    elif need.file.startswith("references/"):
        wrong.append(
            f"{shown}: `{need.file}` is a given reference, which isn't printed: `file` names a "
            "file of the part, as `part` names it"
        )
    if side not in SIDES:
        wrong.append(
            f"{shown}: `side` is the side of `file` that lies on the bed, as your script stores "
            f"it, one of {', '.join(SIDES)}: `-z` is as stored, its underside down, and `+z` "
            f"turns it over. Not {side or 'nothing'}"
        )


def bed_reading(need: Need, on_bed: dict[str, str], part: list[str] | None = None) -> Reading:
    """A bed need against `done`'s `on_bed`: the side the run gives the file, not its word
    elsewhere (mqucifer/print-shop#73). A file `on_bed` doesn't name prints as stored, and the
    need's side has to be named even where it's `-z`, so what's handed over says it."""
    given = (on_bed or {}).get(need.file)
    reading = Reading(need.id, BED, False, "")
    if part is not None and need.file not in part:
        named = ", ".join(f"`{f}`" for f in part) or "nothing"
        reading.why = (
            f"the need says `{need.file}` prints with its {need.side} side on the bed, and "
            f"`part` doesn't name `{need.file}` ({named}): name it in `part`, and in `on_bed` as "
            f'{{"{need.file}": "{need.side}"}}'
        )
    elif given is None:
        reading.why = (
            f"`on_bed` names no side for `{need.file}`, and the need says it prints with its "
            f'{need.side} side on the bed: give `on_bed` {{"{need.file}": "{need.side}"}}'
        )
    elif given != need.side:
        reading.why = (
            f"`on_bed` gives `{need.file}` its {given} side, and the need says {need.side}. If "
            f"its {need.side} side is the one down, give `on_bed` "
            f'{{"{need.file}": "{need.side}"}}. If it now prints another way, the needs are '
            "settled: show it with `ask`, and a person can reopen them"
        )
    else:
        reading.passed = True
        reading.why = f"`on_bed` gives `{need.file}` its {given} side, as the need says"
    return reading


def check_said(need: Need) -> str:
    """A need's check in a few words, of any kind."""
    if need.by == BED:
        return json.dumps({"by": BED, "file": need.file, "side": need.side})
    return need.command or f"the Sponsor's eye: {need.look_for}"


def _bench_check(need: Need, check: dict[str, Any], wrong: list[str], shown: str) -> None:
    need.command = str(check.get("command") or "").strip().removeprefix("bench ").strip()
    need.measures = str(check.get("measures") or "").strip()
    try:
        words = need.argv()
    except ValueError as exc:
        wrong.append(f"{shown}: `command` can't be read: {exc}")
        return
    if not words or words[0] not in COMMANDS:
        wrong.append(f"{shown}: `command` is a bench command: {', '.join(COMMANDS)}")
    elif words[0] in REFERENCE:
        wrong.append(
            f"{shown}: `{words[0]}` is a reference for a design round, never a part, so no need "
            "is checked by it: what it keeps shows where the load goes, and the part a run makes "
            "is read by `load` and the other checks"
        )
    elif words[0] == "load" and any(w == "--judge" or w.startswith("--judge=") for w in words):
        # A need judged on some parts only could pass with another failing: --judge is a
        # settings study's, which reads its part beside stand-ins (mqucifer/print-shop#497).
        wrong.append(
            f"{shown}: `--judge` is a settings study's alone, judging the part it studies beside "
            "stand-ins that have studies of their own. A run's need judges every part: leave "
            "`--judge` out"
        )
    verdicts = check.get("verdicts") or []
    if isinstance(verdicts, str):
        verdicts = [verdicts]
    need.verdicts = [str(v) for v in verdicts]
    for verdict in need.verdicts:
        if verdict in UNSURE:
            wrong.append(f"{shown}: {verdict} is no answer, so it can't pass a need")
        elif verdict in WRONG:
            wrong.append(
                f"{shown}: {verdict} is the bench saying what `{need.command.split(' ')[0]}` "
                "checks is wrong, so it can't pass a need. If the check reads the part wrongly, "
                "give one that reads it, or say so in `blocked`"
            )
    need.number = str(check.get("number") or "")
    need.at_least = _bound(check, "at_least", wrong, shown)
    need.at_most = _bound(check, "at_most", wrong, shown)
    if need.number and need.at_least is None and need.at_most is None:
        wrong.append(f"{shown}: `number` needs its limit: `at_least`, `at_most` or both")
    if not need.number and (need.at_least is not None or need.at_most is not None):
        wrong.append(f"{shown}: a limit needs the `number` it holds")
    if names_blocked(need) and not AFTERWARDS.search(normal(f"{need.what} {need.quote}")):
        wrong.append(
            f"{shown}: `{need.number}` accepts a way in that's blocked, which is only for a piece "
            "the request says is fitted afterwards: its `what` says so, or name another number"
        )


def numbers_wrong(found: list[Need]) -> list[str]:
    """Each bench need whose `number` its command never reports (`reports.py`). On `eval-rings-1`
    `wall` was settled with `min_wall_mm`, where it reports `least_wall_mm`. And each whose path
    walks where the answer never goes (`reports.SHAPES`, mqucifer/print-shop#66): on
    `eval-sleeve-1` `bounds_mm.1.z` was settled before the file existed, and `bounds_mm.1` is a
    list of three. Neither needs a file to run on. A `try` is told the same beside its readings."""
    wrong = []
    for need in found:
        if need.by != "bench" or not need.number:
            continue
        words = need.argv()
        said = None
        if words:
            said = (
                reports.wrong_number(words[0], need.number)
                or reports.wrong_path(words[0], need.number)
                or reports.selected_unnamed(words, need.number)
            )
        if said:
            wrong.append(f"the need {need.id!r}: {said}")
    return wrong


def verdicts_wrong(found: list[Need]) -> list[str]:
    """Each bench need asking for a verdict its command never gives (`reports.py`). On
    `eval-through-1` a fit need on `clearance` asked for OK, where `clearance` says CLEAR: three
    `done`s failed on it before the model asked."""
    wrong = []
    for need in found:
        if need.by != "bench" or not need.verdicts:
            continue
        words = need.argv()
        for verdict in need.verdicts:
            if verdict in UNSURE or verdict in WRONG:
                continue  # `read` refuses these already
            said = reports.wrong_verdict(words[0], verdict) if words else None
            if said:
                wrong.append(f"the need {need.id!r}: {said}")
    return wrong


def echoes_wrong(found: list[Need]) -> list[str]:
    """Each bench need whose `number` reads back one of its command's own arguments, so it checks
    nothing (`reports.INPUTS`): on `eval-fit-1` a fixed fit need on `panes` passed at 0.25 mm
    because `panes` was told to build its pane at 0.25 mm (mqucifer/print-shop#59)."""
    wrong = []
    for need in found:
        if need.by != "bench" or not need.number or not need.command:
            continue
        words = need.argv()
        option = reports.echoed(words[0], need.number) if words else None
        if option is None:
            continue
        given = next((w.split("=", 1)[1] for w in words if w.startswith(option + "=")), None)
        if given is None and option in words and words.index(option) + 1 < len(words):
            given = words[words.index(option) + 1]
        at = f" {given}" if given else ""
        wrong.append(
            f"the need {need.id!r}: `{need.number}` is `{words[0]}`'s own `{option}{at}` read "
            f"back: `{words[0]}` builds what it measures from it, so it reads{at or ' it'} "
            "whatever the part is, and checks nothing. Check the part's own file: "
            f"{reports.READS_THE_FILE.get(words[0], 'a command that reads it')}"
        )
    return wrong


@functools.cache
def takes(command: str) -> dict[str, tuple[int, int | None]]:
    """How many values each of a bench command's options takes, by each name it goes by, as the
    command's own parser reads them (`bench/cli.py`): the least and the most, None for no most.
    `capture --raised-faces` takes a file per pane (mqucifer/print-shop#294), where every other
    option its needs carry takes one: read as one, a carried need kept the first pane's file and
    lost the rest (mqucifer/print-shop#327). Empty for a command the bench doesn't have."""
    sub = next(
        (a for a in cli.parser()._actions if isinstance(a, argparse._SubParsersAction)), None
    )
    parser = sub.choices.get(command) if sub is not None else None
    if parser is None:
        return {}
    found: dict[str, tuple[int, int | None]] = {}
    for action in parser._actions:
        nargs = action.nargs
        count: tuple[int, int | None]
        if nargs is None:
            count = (1, 1)
        elif isinstance(nargs, int):
            count = (nargs, nargs)
        elif nargs == argparse.OPTIONAL:
            count = (0, 1)
        elif nargs == argparse.ONE_OR_MORE:
            count = (1, None)
        else:
            count = (0, None)
        for name in action.option_strings:
            found[name] = count
    return found


def _split(command: str, words: list[str]) -> tuple[list[str], list[tuple[str, list[str]]]]:
    """A command's positional words and its options, each option with its values, as many as the
    command's parser has it take (`takes`): a fixed number, the next one whatever it is as main
    read every option, or, where it may take more or fewer, each word up to the next `--`
    option. An option the parser doesn't name takes one, as one given with `=` does."""
    counts = takes(command)
    positional: list[str] = []
    options: list[tuple[str, list[str]]] = []
    k = 0
    while k < len(words):
        word = words[k]
        if word.startswith("--"):
            if "=" in word:
                name, value = word.split("=", 1)
                options.append((name, [value]))
            else:
                least, most = counts.get(word, (1, 1))
                if least == most:
                    values = words[k + 1 : k + 1 + least]
                    k += len(values)
                    if least and not values:
                        values = [""]  # the last word, with none after it, as on main
                else:
                    values = []
                    while (
                        k + 1 < len(words)
                        and not words[k + 1].startswith("--")
                        and (most is None or len(values) < most)
                    ):
                        values.append(words[k + 1])
                        k += 1
                options.append((word, values))
        else:
            positional.append(word)
        k += 1
    return positional, options


def on_part(need: Need, glass: list[Any]) -> tuple[Need, str]:
    """The need as it reads the part now: its frame, its panes, the frame's other parts and how
    many panes there are, as `glass` declares them, and every figure as settled
    (mqucifer/print-shop#59). With what changed in words, or nothing. A need on a given reference
    that `glass` doesn't name, the "before" state, stays as it is.

    `glass` is the declaration `standing.Glass` holds: each with `frame`, `panes` and `others`."""
    words = need.argv() if need.by == "bench" and need.command else []
    roles = reports.ROLES.get(words[0]) if words else None
    if not roles or not glass:
        return need, ""
    command = words[0]
    positional, options = _split(command, words[1:])
    names = reports.POSITIONAL[command]
    given: dict[str, list[str]] = {name: [] for name in names}
    for k, word in enumerate(positional):
        given[names[min(k, len(names) - 1)]].append(word)
    frames = {one.frame: one for one in glass}
    one = None
    if "frame" in given and given["frame"]:
        named = given["frame"][0]
        one = frames.get(named)
        if one is None and len(glass) == 1 and not named.startswith("references/"):
            # The frame renamed: the part has one frame, and the need's isn't a given file.
            one = glass[0]
        if one is None:
            return need, ""
        given["frame"] = [one.frame]
    if "panes" in given:
        panes = list(one.panes) if one is not None else [p for g in glass for p in g.panes]
        if roles.get("panes") == reports.PANES and panes:
            given["panes"] = panes
    moved: list[tuple[str, list[str]]] = []
    for name, values in options:
        role = roles.get(name)
        if role == reports.COUNT and one is not None:
            # The bodies in the pane files, not the files: one file may hold a colour's panes
            # (mqucifer/print-shop#153).
            moved.append((name, [str(one.count())]))
        elif role == reports.WITH and one is not None:
            continue  # put back from the declaration below
        else:
            moved.append((name, values))
    if one is not None and roles.get("--with") == reports.WITH:
        moved += [("--with", [other]) for other in one.others]
    rebuilt = [command, *[w for name in names for w in given[name]]]
    for name, values in moved:
        rebuilt += [name, *values]
    text = shlex.join(rebuilt)
    if shlex.split(text) == words or text == need.command:
        return need, ""
    return replace(need, command=text), f"settled as `{need.command}`; the part now has `{text}`"


def load(entries: list[dict[str, Any]]) -> list[Need]:
    """Needs as kept, a need from before `covers` and `fixed` with neither."""
    return [Need(**entry) for entry in entries]


def dump(needs: list[Need]) -> list[dict[str, Any]]:
    return [asdict(n) for n in needs]


def number_at(numbers: Any, path: str) -> Any:
    """`pairs.0.gap_mesh_mm` in a report's numbers. Raises LookupError where there's none."""
    here = numbers
    for part in path.split("."):
        if isinstance(here, dict) and part in here:
            here = here[part]
        elif isinstance(here, list) and part.isdigit() and int(part) < len(here):
            here = here[int(part)]
        else:
            raise LookupError(path)
    return here


#: `clearance`'s flag that reads every pair by its exact distance (mqucifer/print-shop#354).
EXACT = "--exact"


def read_argv(need: Need) -> list[str]:
    """The command a need's check runs. A `clearance` need on a figure under `pairs.` reads every
    pair exactly: past 3 pairs, a pair far apart is otherwise read by its bounds, with a bound and
    no gap, and a need holds the gap itself (mqucifer/print-shop#354)."""
    words = need.argv()
    if words[:1] == ["clearance"] and need.number.startswith("pairs.") and EXACT not in words:
        return [*words, EXACT]
    return words


def _read_by_bounds(numbers: Any, path: str) -> str | None:
    """Why `clearance`'s `pairs.N...` has no figure where that pair was read by its bounds alone,
    far apart, with no exact gap (mqucifer/print-shop#354); else None."""
    parts = path.split(".")
    if len(parts) < 3 or parts[0] != "pairs" or not parts[1].isdigit():
        return None
    try:
        pair = number_at(numbers, ".".join(parts[:2]))
    except LookupError:
        return None
    if not isinstance(pair, dict) or pair.get("read_by") != "bounds":
        return None
    return (
        f"`{'.'.join(parts[:2])}` was read by its bounds, farther apart than any gap the command "
        f"judges, at least {pair.get('bound_gap_mm')} mm, so it has no `{'.'.join(parts[2:])}`: "
        "add `--exact` to the command to read every pair by its exact distance"
    )


@dataclass
class Reading:
    """One need's check, as the harness ran it."""

    need: str
    by: str
    passed: bool
    why: str
    exit: int | None = None
    verdict: str = ""
    value: float | None = None
    text: str = ""
    record: dict[str, Any] = field(default_factory=dict)
    seconds: float = 0.0
    #: Where the container itself was stopped, not the bench answering: past its time limit,
    #: killed, or at its memory, as words; empty where it ran to its end (mqucifer/print-shop#450).
    stopped: str = ""


def judge(need: Need, code: int, text: str, record: dict[str, Any] | None) -> Reading:
    """One bench answer against one need. Only the bench's verdict and numbers count."""
    match = re.match(r"\s*verdict: ([A-Z ]+?):", text)
    verdict = str((record or {}).get("verdict") or (match.group(1) if match else ""))
    reading = Reading(need.id, "bench", False, "", code, verdict, None, text, record or {})
    if code == 3:
        reading.why = f"the check's own command is wrong: {text.strip()[:300]}"
        return reading
    if not verdict:
        reading.why = f"no verdict came back (exit {code})"
        return reading
    if verdict in UNSURE:
        reading.why = f"{verdict}: there's no answer to rely on"
        return reading
    if need.verdicts:
        if verdict not in need.verdicts:
            reading.why = f"{verdict}, and it must be {' or '.join(need.verdicts)}"
            return reading
    elif code != 0 or verdict not in GOOD:
        reading.why = f"{verdict}: {str((record or {}).get('why') or '')[:300]}"
        return reading
    blocked = way_in_blocked(need, verdict, record or {})
    if blocked:
        reading.why = blocked
        return reading
    if need.number:
        return _judge_number(need, reading, record or {})
    reading.passed = True
    reading.why = verdict
    return reading


#: Words that say a piece is fitted after the held part, as a need accepting a blocked way in
#: must (mqucifer/print-shop#100).
AFTERWARDS = re.compile(r"\bafter(?:wards?)?\b|\blater\b")


def names_blocked(need: Need) -> bool:
    """Whether a need names `slide.blocked`: it accepts a way in that's blocked, for a piece the
    request says is fitted afterwards (mqucifer/print-shop#100)."""
    return need.number.split(".")[:2] == ["slide", "blocked"]


def _box_said(box: Any) -> str:
    """A box's two corners as the bench says them: "(-15, -15, -3) to (-11.25, 15, -2)"."""
    try:
        low, high = box
        return " to ".join("(" + ", ".join(f"{float(v):.4g}" for v in c) + ")" for c in (low, high))
    except (TypeError, ValueError):
        return str(box)


def way_in_blocked(need: Need, verdict: str, record: dict[str, Any]) -> str:
    """Why a `HELD` doesn't meet the need: the slide found the way in blocked, and the need doesn't
    name `slide.blocked` (mqucifer/print-shop#100). In a design run a fan read `HELD` on a bump,
    and its need passed, while a wall of the same part, added after the need was written, lay
    across its whole way in, 3.75 mm into the path against the bump's 0.5. Empty where it's met."""
    if verdict != "HELD" or names_blocked(need):
        return ""
    slide = (record.get("numbers") or {}).get("slide") or {}
    pieces = slide.get("blocked") or []
    if not pieces:
        return ""
    catch = slide.get("catch_mm")
    against = f", past the catch's {catch:.2f}" if isinstance(catch, int | float) else ""
    said = "; ".join(
        f"{p.get('part')}'s piece at {_box_said(p.get('box'))} reaches "
        f"{float(p.get('reach_mm') or 0):.2f} mm into the path{against}"
        for p in pieces[:3]
    )
    more = f"; and {len(pieces) - 3} more" if len(pieces) > 3 else ""
    return (
        f"HELD, but the way in is blocked: {said}{more}. The held part can't be fitted this way "
        "unless it bends or that piece is fitted afterwards, so the need isn't met. Move or open "
        "what blocks it; or, where the request says that piece is fitted afterwards, name "
        "`slide.blocked` in the need, such as `slide.blocked.0.reach_mm` with `at_most`, and say "
        "so in its `what`"
    )


def unjudged(need: Need, judged: Any) -> str:
    """Why a need on a part's figure can't be judged, where that part isn't one `load` judges
    (`numbers.judged`): a TPU part's strain is information only (the Sponsor's decision on
    mqucifer/print-shop#524). Empty where it can, or where nothing says."""
    path = need.number.split(".")
    if path[0] == "joints" and "soft_at_faces" in path:
        # A printed pair's soft part's stretch at the faces it's printed onto: TPU's, always.
        return (
            f"`{need.number}` is a TPU part's stretch where it's printed onto another, which "
            "`load` never judges: a TPU part's strain is information only (the Sponsor, "
            "2026-12-06), so no need holds it. Hold the PETG part's figures, or its verdict"
        )
    if len(path) < 3 or path[0] != "parts" or not isinstance(judged, list | dict):
        return ""
    if path[1] in judged:
        return ""
    return (
        f"`{need.number}` is the part {path[1]}'s, which `load` never judges: a TPU part's "
        "strain is information only (the Sponsor, 2026-12-06), so no need holds it. Hold the "
        "PETG part's figures, or its verdict"
    )


def unjudged_wrong(found: list[Need], judged_of: Callable[[str], dict[str, bool] | None]
                   ) -> list[str]:
    """Each bench need, as it's settled, on a figure of a part `load` never judges: by the
    assembly file its command names, `judged_of` giving each part's name and whether it's
    judged, or None where it can't be read yet (mqucifer/print-shop#524)."""
    wrong = []
    for need in found:
        try:
            words = need.argv()
        except ValueError:
            continue
        if need.by != "bench" or len(words) < 2 or words[0] != "load":
            continue
        parts = judged_of(words[1])
        why = unjudged(need, None if parts is None
                       else [name for name, judged in parts.items() if judged])  # fmt: skip
        if why:
            wrong.append(f"the need {need.id!r}: {why}")
    return wrong


def _judge_number(need: Need, reading: Reading, record: dict[str, Any]) -> Reading:
    numbers = record.get("numbers") or {}
    why = unjudged(need, numbers.get("judged"))
    if why:
        reading.why = why
        return reading
    try:
        raw = number_at(numbers, need.number)
    except LookupError:
        names = ", ".join(sorted(numbers)) or "none"
        reading.why = f"this answer has no number `{need.number}`: it has {names}"
        boxed = _read_by_bounds(numbers, need.number)
        if boxed is not None:
            reading.why = boxed
        return reading
    if isinstance(raw, bool) or not isinstance(raw, int | float) or not math.isfinite(raw):
        reading.why = f"`{need.number}` is {raw!r}, not a number"
        return reading
    value = float(raw)
    reading.value = value
    # The bench's rule (`bench/limits.py`): a figure at its limit, to arithmetic's noise, passes.
    if need.at_least is not None and limits.under(value, need.at_least):
        reading.why = (
            f"`{need.number}` is {limits.said(value, need.at_least, None)}, under {need.at_least:g}"
        )
    elif need.at_most is not None and limits.over(value, need.at_most):
        reading.why = (
            f"`{need.number}` is {limits.said(value, need.at_most, None)}, over {need.at_most:g}"
        )
    else:
        reading.passed = True
        reading.why = f"{reading.verdict}, `{need.number}` is {value:g}"
    return reading
