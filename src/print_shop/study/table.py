"""A study's table and recommendation, for the Sponsor at the gate (mqucifer/print-shop#339).

Each candidate's time and grams against the profile's own, and its worst figure under each load
case against its limit, with the margin; the candidates that fail and why; the one recommended
and why, and how far past the defaults it saves or costs; what each figure rests on; and the
walls as built against what `load` reads. Nothing in it was printed or armed.
"""

from __future__ import annotations

import contextlib
import math
import os
from pathlib import Path
from typing import Any

from print_shop.study.loop import StudyResult, front, reading_said
from print_shop.study.reading import PROVISIONAL, Reading, margin_said, provisional, unchecked
from print_shop.study.solid import FAR_MM

__all__ = ["as_plain", "table"]


def _cell_time(r: Reading, base: Reading | None) -> str:
    s = r.sliced
    if s is None or s.time_s is None:
        return "-"
    said = f"{s.time_s / 60:.1f} min"
    b = base.sliced if base is not None else None
    if b is not None and b.time_s is not None and r is not base:
        said += f" ({(s.time_s - b.time_s) / 60:+.1f})"
    return said


def _cell_grams(r: Reading, base: Reading | None) -> str:
    s = r.sliced
    if s is None or s.grams is None:
        return "-"
    said = f"{s.grams:.1f} g"
    b = base.sliced if base is not None else None
    if b is not None and b.grams is not None and r is not base:
        said += f" ({s.grams - b.grams:+.1f})"
    return said


def _reading(r: Reading) -> bool:
    """Whether it's queued or reading still: nothing landed, and nothing said against it."""
    return r.sliced is None and not r.error and not r.cases


def _cell_case(r: Reading, name: str) -> str:
    if _reading(r):
        return "reading"
    if r.ruled_out and not r.cases:
        return "ruled out"
    if r.skipped:
        return "skipped"
    if r.error:
        if r.error.startswith("not read"):
            return "not read"
        return "not as sliced" if r.error.startswith("not as sliced") else "not sliced"
    case = next((c for c in r.cases if c.case == name), None)
    if case is None:
        return "-"
    if case.verdict not in ("OK", "FAIL"):
        return case.verdict
    worst = case.worst
    if worst is None:
        return case.verdict
    mark = "" if case.passes else " FAILS"
    # A verdict resting on `load`'s corner rule, a sharp inside corner's figure judged against
    # its limit times the rule's factor (mqucifer/print-shop#407), is marked so a person sees it.
    if case.cornered or worst.corner:
        mark = ", by the corner rule" + mark
    # Only where no published test reaches its density (mqucifer/print-shop#342's `unchecked`):
    # every figure of a printed part rests on the infill model. A provisional row below them
    # (mqucifer/print-shop#473) is marked apart: its margin counts.
    rests = "*" if worst.unchecked else "†" if worst.provisional else ""
    if not math.isfinite(worst.share):
        return f"past its limit{rests}{mark}"
    return f"{100 * worst.share:.0f}%{rests} ({margin_said(worst.margin)}){mark}"


def _cell_where(r: Reading) -> str:
    """Where each of its cases was read, in what memory and how long it took
    (mqucifer/print-shop#423): `standing: spark, 2.1 of 8.0 GiB, 12 min`."""
    return "; ".join(f"{c.case}: {c.where_said()}" for c in r.cases) or "-"


def _escape(text: str) -> str:
    return text.replace("|", "/").replace("\n", " ")


def _project(r: Reading, where: Path | None) -> str:
    """A link to the candidate's Orca project, `candidates/NAME/regions.3mf` (or `part.3mf`
    where it has no regions), from the folder `study.md` is in: the Sponsor opens it in Orca to
    see its modifiers and settings by eye (mqucifer/print-shop#357)."""
    project = r.sliced.project if r.sliced is not None else None
    if project is None:
        return "-"
    path = Path(project)
    if where is not None:
        # Another drive's path stays whole.
        with contextlib.suppress(ValueError):
            path = Path(os.path.relpath(path, where))
    return f"[{path.name}](<{path.as_posix()}>)"


def table(result: StudyResult, part: str, cases: list[str], where: Path | None = None) -> str:
    """The study as Markdown, for the gate, its links to each candidate's Orca project from
    `where`, the folder it's written in."""
    base = result.defaults
    rows = result.readings
    own = rows[1:]
    reading = sum(1 for r in own if _reading(r))
    cut = sum(1 for r in own if not _reading(r) and r.error.startswith("not read"))
    skipped = sum(1 for r in own if r.skipped)
    more = ", ".join(said for said in (f"{reading} still reading" if reading else "",
                                       f"{cut} not read as it ended" if cut else "",
                                       f"{skipped} sliced and skipped by the strategy"
                                       if skipped else "") if said)
    out = [f"# Settings study: {part}", "",
           f"{len(own) - reading - cut - skipped} candidates of the model's own read"
           + (f" ({more})" if more else "") + " beside the profile's defaults, "
           + (f"under {len(cases)} load case{'s' if len(cases) != 1 else ''}, " if cases
              else "with no load cases, for time, grams and finish only, ")
           + f"by {result.model}, "
           f"in {result.seconds / 60:.0f} min: {result.ended}. Nothing was printed or armed.",
           # A wait for a host's room, said while it lasts (mqucifer/print-shop#429).
           *[line for text in result.waiting for line in ("", f"**Waiting:** {text}.")],
           # Pictures the model wasn't sent, and why (mqucifer/print-shop#478).
           *(["", f"**Pictures:** {result.pictures}."] if result.pictures else []),
           *(["", f"The Sponsor's limits, binding on it: {result.limits}."]
             if result.limits else []),
           "", f"Read within the host's budget, {result.budget or 'one job at a time'}: at most "
           f"{result.most_at_once or 1} slices and reads at once, each single-threaded, so each "
           "figure is what it is read alone.",
           *(["", "Each case's cell is its worst figure as a share of its limit, and the "
              "margin left: the part's own, and its identical parts', as its verdict is "
              "theirs. The assembly's other parts are stand-ins, holding and loading it as the "
              "assembly does: their figures are said beside it in each candidate's figures, "
              "never judged, and a stand-in failing is a note for its own study "
              "(mqucifer/print-shop#497). Every figure of a printed part rests on the infill "
              "model's published tests, which no print has checked yet (mqucifer/print-shop#340); "
              "* is "
              "a figure whose core, or the core its skin rests on, is below the density any "
              "published test of its pattern reaches, so no test checks it; † is one whose "
              "core, or the core its skin rests on, is below them in a provisional row of the "
              "infill model, extrapolated from the tests and to be tuned by the home test bed "
              "(mqucifer/print-shop#473): its margin is counted. A cell marked "
              "\"by the corner rule\" rests on a sharp inside corner's figure judged against "
              "its limit times `load`'s corner factor (mqucifer/print-shop#407): round that "
              "corner and read it again."] if cases else []),
           "",
           "Each candidate's Orca project, its regions as Orca's own modifiers, is linked in its "
           "row: open it in Orca to see them and its settings by eye."
           + (" Its last cell says where each case was read, the most its container held of "
              "its memory, and how long it took." if cases else ""), "",
           "| " + " | ".join(["Candidate", "Settings", "Time", "Grams", *cases, "Passes",
                              "Orca project", *(["Read on"] if cases else [])]) + " |",
           "|" + "---|" * (len(cases) + 6 + (1 if cases else 0))]
    for r in rows:
        passes = ("reading" if _reading(r) else "not read" if r.error.startswith("not read")
                  else "ruled out" if r.ruled_out else "skipped" if r.skipped
                  else "yes" if r.passes else "no")
        cells = [r.candidate.name, _escape(r.candidate.said()), _cell_time(r, base),
                 _cell_grams(r, base), *(_cell_case(r, c) for c in cases), passes,
                 _project(r, where), *([_escape(_cell_where(r))] if cases else [])]
        out.append("| " + " | ".join(cells) + " |")
    out.append("")
    chosen = result.recommendation
    if chosen is not None:
        out.append(f"**Recommended: {chosen.candidate.name}**, {chosen.candidate.said()}.")
        out.append("")
        out.append(f"Its Orca project: {_project(chosen, where)}.")
        out.append("")
        out.append(f"Why: {result.reason}")
        out.append("")
        out.append(_past_defaults(chosen, base))
        out.append("")
        out.append(_rests_on(chosen))
    else:
        why = result.reason or result.ended
        out.append(f"**No recommendation**: {why}.")
    out += _choice(result, where)
    best = front(rows)
    if best:
        out += ["", "The trade-off: no other passing candidate beats "
                + ", ".join(r.candidate.name for r in best)
                + " on time, grams and margin at once."]
    # Those that fail: never one still reading, nor one the study's end cut off, nor one the
    # Sponsor's limits ruled out, which are said apart.
    failing = [r for r in rows if not r.passes and not _reading(r) and not r.ruled_out
               and not r.skipped and not r.error.startswith("not read")]
    ruled = [f"{r.candidate.name}: {r.ruled_out}" for r in rows if r.ruled_out]
    ruled += [f"asked, never sliced: {said}" for said in result.ruled_out]
    unread = [r.candidate.name for r in rows if not _reading(r) and r.error.startswith("not read")]
    if failing:
        out += ["", "## Those that fail, and why", ""]
        out += [f"- {r.candidate.name}: {_escape(r.why_not())}" for r in failing]
    if unread:
        out += ["", f"Not read, as the study ended first: {', '.join(unread)}."]
    if ruled:
        out += ["", "## Ruled out by the Sponsor's limits", ""]
        out += [f"- {_escape(line)}" for line in ruled]
    out += _strategy(result)
    out += ["", "## Each candidate's figures", ""]
    for r in rows:
        why = f" ({r.candidate.why})" if r.candidate.why else ""
        lines = reading_said(r, base)
        out.append(f"- {lines[0]}{why}")
        out += [f"  {line.strip()}" for line in lines[1:]]
    out += ["", "## What the figures rest on", "",
            "- **The infill model:** each core's figures are published tests of PLA, ABS and "
            "PETG, taken as shares of their own plastic's (`bench/infill.py`, "
            "`docs/bench.md`), none yet checked by a print from this printer: that's the "
            "coupons, mqucifer/print-shop#340. A figure marked * rests on them, and the skin's "
            "rest on them too, as what the skin carries is what the core doesn't."]
    loose = [f"{r.candidate.name} ({'; '.join(found)})" for r in rows if r.sliced is not None
             and (found := unchecked(r.sliced.printed))]
    if loose:
        out.append(f"- **Below the densities the tests reach:** {', '.join(loose)}: their "
                   "core's figures are its lines' at the tests' share, which no test checks, "
                   "and so are its skin's, which rest on them.")
    rough = [f"{r.candidate.name} ({'; '.join(found)})" for r in rows if r.sliced is not None
             and (found := provisional(r.sliced.printed))]
    if rough:
        out.append(f"- **Provisional, below the densities the tests reach:** "
                   f"{', '.join(rough)}: their core's figures are a row of the infill model "
                   f"below its tests (`infill.BELOW`), {PROVISIONAL}, and so are its skin's. "
                   "A figure marked † rests on them, and its margin is counted.")
    notes = sorted({n for r in rows for c in r.cases for n in c.notes
                    if "read solid" in n or "solved again" in n})
    if notes:
        out.append("- **Round the joints, read solid:** " + "; ".join(notes[:3]) + ".")
    out.append("- **One pass only:** a printed part `load` would read in two passes has no "
               "answer, and says so.")
    bands = [f"- {r.candidate.name}: {line}" for r in rows if r.sliced is not None
             for line in r.sliced.band_said()]
    if bands:
        out += ["", "## The walls as built, a second reading", "",
                "The walls' band read from the layers, against load's thickness, n of Orca's "
                "bead spacings (`slicer.regions.band`):", "", *bands]
    if result.lessons:
        out += ["", "## What it found, as lessons for a reviewer", ""]
        out += [f"- {lesson['text']} (shown by {', '.join(lesson['shown_by']) or 'the study'})"
                for lesson in result.lessons]
    return "\n".join(out) + "\n"


def _strategy(result: StudyResult) -> list[str]:
    """The strategy the model proposed inside, as stated, and what came of it
    (`study.strategy`): what gave first and where, why each candidate was chosen, each it gave
    no strength read and why, its best pass, and what it didn't try."""
    if not result.strategy:
        return []
    out = ["", "## The strategy", "",
           f"The model proposed inside a stated strategy: {result.strategy}. It made "
           f"{result.strength_reads} strength reads. Each candidate was sliced first; one heavier "
           "and slower than a pass, saving too little, or settled by the reads before it, had no "
           "strength read; and each made stronger only what gave first."]
    out += _solid(result)
    # The solid pass's places are said with it: here, what else gave first, as printed.
    firsts = [g for g in result.gives_first if not g.get("solid") or g.get("printed_as")]
    if firsts:
        out += ["", "What gave first as printed, and where, which the candidates targeted "
                "too:" if result.solid.get("places") else "What gave first, and where:", ""]
        out += [f"- {_escape(str(g['said']))}" for g in firsts]
    chosen = [r for r in result.readings[1:] if r.candidate.aim]
    if chosen:
        out += ["", "Why each candidate was chosen:", ""]
        out += [f"- {r.candidate.name}: {_escape(r.candidate.aim)}"
                + (f"; the model's reason: {_escape(r.candidate.why)}" if r.candidate.why else "")
                for r in chosen]
    skipped = [r for r in result.readings if r.skipped]
    if skipped:
        out += ["", "Sliced, and given no strength read:", ""]
        out += [f"- {r.candidate.name}: {_escape(r.skipped)}" for r in skipped]
    reused = [f"{r.candidate.name} under {c.case}: {c.reused}" for r in result.readings
              for c in r.cases if c.reused]
    if reused:
        out += ["", "Read before, on the same file and settings, so not read again:", ""]
        out += [f"- {_escape(line)}" for line in reused]
    best = result.best
    out += ["", f"Its best pass, the lightest that passes: {best.candidate.name}, "
            f"{_cell_grams(best, result.defaults)} and {_cell_time(best, result.defaults)}."
            if best is not None else "Nothing it read passes."]
    if result.untried:
        out += ["", "What it didn't try:", ""]
        out += [f"- {_escape(line)}" for line in result.untried]
    return out


def _choice(result: StudyResult, where: Path | None) -> list[str]:
    """The lightest pass and the pass with the most margin, and each between, side by side:
    grams, time, worst figure and margin, which places a modifier changed, and its Orca project;
    and which the rule recommends, and why (mqucifer/print-shop#433)."""
    choice = result.choice
    options = choice.get("options") or []
    if not options:
        return []
    by_name = {r.candidate.name: r for r in result.readings}
    base = result.defaults
    out = ["", "## The choice", "",
           "The lightest pass and the pass with the most margin, and each pass between them, "
           f"side by side. The recommendation is {choice['rule']}: "
           f"{choice.get('chosen') or 'none'}, as {_escape(str(choice.get('why') or ''))}.", "",
           # Where passing defaults were given regions first (mqucifer/print-shop#469).
           *([f"What was tried, and why: {_escape(str(choice['tried']))}", ""]
             if choice.get("tried") else []),
           "| | Candidate | Grams | Time | Worst figure | Margin | Modifiers | Orca project |",
           "|---|---|---|---|---|---|---|---|"]
    for option in options:
        reading = by_name[option["name"]]
        margin = option.get("margin")
        said = (margin_said(margin) if margin is not None
                else "not known: no figure against a limit")
        if option.get("thin"):
            said += f", under {100 * float(choice['thin_margin']):g}%"
        if option.get("unchecked"):
            said += ", unchecked by any test, so not counted"
        elif option.get("provisional"):
            said += ", provisional: extrapolated below the published tests, counted"
        role = option["role"] + (" (recommended)" if option["name"] == result.recommended
                                 else " (the rule's)" if option["name"] == choice.get("chosen")
                                 else "")
        cells = [role, f"{option['name']}: {_escape(option['said'])}",
                 _cell_grams(reading, base), _cell_time(reading, base),
                 _escape(option["worst"]), said,
                 _escape("; ".join(option["modifiers"]) or "none"), _project(reading, where)]
        out.append("| " + " | ".join(cells) + " |")
    return out


def _solid(result: StudyResult) -> list[str]:
    """The solid pass that opened the study (`study.solid`, mqucifer/print-shop#403): the places
    it named, and each as-printed read whose worst lay far from all of them."""
    if not result.solid:
        return []
    said = [str(line) for line in result.solid.get("said") or ()]
    out = ["", "### The solid pass", "", _escape(said[0]) if said else "",
           "Candidates were placed at its places: modifier regions at them, and the whole "
           "part's walls or shells for a place near its surface, its infill for one deep. The "
           "as-printed reads compared the defaults and the candidates.", ""]
    out += [f"{_escape(line)}" for line in said[1:]]
    out += ["", "### Where the reads disagree", ""]
    if result.disagree:
        out += [f"- {_escape(str(d['said']))}" for d in result.disagree]
        out += ["", "Each is evidence of which way of finding places is right: the solid "
                "pass's, or the as-printed read's."]
    elif result.solid.get("places"):
        out.append(f"Every as-printed read's worst lay within {FAR_MM:g} mm of a place of its "
                   "kind the solid pass named, or had no place to compare.")
    else:
        out.append("The solid pass named no place, so what gave first was read from the "
                   "defaults' as-printed read, as before it.")
    return out


def _rests_on(chosen: Reading) -> str:
    """What the recommended candidate's figures rest on, in its own paragraph."""
    said = ["Its figures rest on the infill model's published tests, which no print from this "
            "printer has checked yet (mqucifer/print-shop#340)"]
    loose = unchecked(chosen.sliced.printed) if chosen.sliced is not None else []
    rough = provisional(chosen.sliced.printed) if chosen.sliced is not None else []
    if loose:
        said.append("and some are checked by no test at all, below the densities they reach: "
                    + "; ".join(loose))
    if rough:
        said.append("and some are provisional, below the densities they reach, extrapolated "
                    "from them and to be tuned by the home test bed (mqucifer/print-shop#473): "
                    + "; ".join(rough))
    if not loose and not rough:
        said.append("and every core's density is within what the tests of its pattern reach")
    text = ", ".join(said) + "."
    if chosen.sliced is not None and chosen.sliced.unread:
        text += (" Not read from the layers, so load takes it as asked: "
                 + "; ".join(chosen.sliced.unread) + ".")
    return text


def _past_defaults(chosen: Reading, base: Reading | None) -> str:
    if base is None or chosen is base:
        return "It's the profile's own settings."
    said = []
    s, b = chosen.sliced, base.sliced
    if s is not None and b is not None:
        if s.time_s is not None and b.time_s is not None:
            said.append(f"{(s.time_s - b.time_s) / 60:+.1f} min")
        if s.grams is not None and b.grams is not None:
            said.append(f"{s.grams - b.grams:+.1f} g")
    if chosen.margin is not None:
        if base.margin is not None and base.answered:
            said.append(f"its worst figure at {margin_said(chosen.margin)}, where the "
                        f"defaults' is at {margin_said(base.margin)}"
                        + ("" if base.passes else ", so they fail"))
        else:
            said.append(f"its worst figure at {margin_said(chosen.margin)}, where the defaults "
                        "have no answer")
    return "Against the profile's defaults: " + ", ".join(said) + "."


def as_plain(result: StudyResult, part: str) -> dict[str, Any]:
    """The study as JSON."""
    return {
        "part": part, "ended": result.ended, "model": result.model,
        "model_calls": result.model_calls, "seconds": result.seconds,
        "recommended": result.recommended, "reason": result.reason,
        "budget": result.budget, "most_at_once": result.most_at_once,
        "pictures": result.pictures,
        "limits": result.limits, "ruled_out": result.ruled_out,
        "strategy": result.strategy, "gives_first": result.gives_first,
        "strength_reads": result.strength_reads, "untried": result.untried,
        "solid": result.solid, "disagree": result.disagree, "choice": result.choice,
        "best": result.best.candidate.name if result.best is not None else None,
        "lessons": result.lessons,
        "cases": result.cases,
        "readings": [r.plain() for r in result.readings],
        "front": [r.candidate.name for r in front(result.readings)],
        "calls": [c.model_dump() for c in result.calls],
    }
