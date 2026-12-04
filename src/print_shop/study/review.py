"""A finished study put out for review, and a reviewed candidate to send (mqucifer/print-shop#419).

The Sponsor, 2026-11-30: "The first output can be orca projects for me to review". So a study
that ends (`put_out`) puts its recommended candidate's Orca project (`regions.3mf`, or
`part.3mf` where it has no regions), its G-code and `study.md` in a review folder of their own,
`~/print-shop/review/PART/STUDY/`, with a short `README.md` in plain words: the part, the
recommended settings and why, the predicted reading under each load case against its limit,
what was tried, and what the study couldn't say. `study.md`'s links to every other candidate's
project are taken to the study's own folder, so each still opens. `review.json` keeps what was
put out, each file's sha256, and whether the person was told.

**The person is told once**, by one line naming the folder (`notice`), through the hook it's
given: a run by hand says it on its own output, and a queued study's worker on its log and in its
root's `notices` file too, which the operator relays. There's no notification channel here: the
Sponsor owns that choice (project-print's ADR 0007). A study put out again isn't told again.

**A reviewed candidate goes to the queue as it was analysed** (`to_send`): its G-code and its
Orca project, never sliced again. The recommended one is the review folder's own copy, held to the
sha256 it was put out with; another is the study's own `candidates/NAME/`. `settings_study.py send`
queues it through `send.py`'s hand-sliced path, with the study's id, which the print's row keeps.
Nothing here queues, arms or starts anything.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass, fields
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from print_shop.bench.job import HERE
from print_shop.env import refused
from print_shop.study.candidate import DEFAULTS
from print_shop.study.reading import NO_HOST, NO_ROOM, Figure

__all__ = ["README", "REVIEW_DIR", "REVIEW_FILE", "Files", "failed_reads", "find", "notice",
           "put_out", "readme", "standing", "to_send"]

#: Where a finished study is put out for the person to review: under `~/print-shop`, never in a
#: repository, as it holds the Sponsor's part files.
REVIEW_DIR = Path("~/print-shop/review").expanduser()
#: What was put out, beside it, as JSON.
REVIEW_FILE = "review.json"
README = "README.md"

Notify = Callable[[str], None]


@dataclass(frozen=True)
class Files:
    """A candidate's files as the study sliced and analysed them."""

    candidate: str
    project: Path
    gcode: Path


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _safe(name: str) -> str:
    """A part's name as one folder's or file's name."""
    return re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip(".-") or "part"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _reading(plain: dict[str, Any], name: str) -> dict[str, Any]:
    found = next((r for r in plain.get("readings", ()) if r["candidate"]["name"] == name), None)
    if found is None:
        names = ", ".join(r["candidate"]["name"] for r in plain.get("readings", ()))
        raise ValueError(f"the study has no candidate {name}: it has {names or 'none'}")
    return dict(found)


def _own(study: Path, name: str, written: str | None, depth: int) -> Path | None:
    """A file a candidate's slice wrote: where the study said, or, where the study's folder
    moved, at the same place under its own `candidates/NAME/` (`depth` folders down)."""
    if not written:
        return None
    path = Path(written)
    if path.is_file():
        return path
    tail = path.parts[-depth:]
    return study / "candidates" / name / Path(*tail)


def candidate_files(study: Path, plain: dict[str, Any], name: str) -> Files:
    """The Orca project and G-code of candidate `name`, as the study in `study` sliced them.
    Raises ValueError, saying why, where it wasn't sliced or its files are gone."""
    reading = _reading(plain, name)
    sliced = reading.get("sliced")
    if not sliced:
        raise ValueError(f"{name} wasn't sliced" + (f": {reading['error']}"
                                                     if reading.get("error") else ""))
    project = _own(study, name, sliced.get("project"), 1)
    gcode = _own(study, name, sliced.get("gcode"), 2)
    if project is not None and gcode is None:
        # A study from before its G-code's path was kept: Orca's own layout
        # (`slicer.regions.slice_regions`, `study.reading.OrcaSlicing`).
        way = "with" if project.name == "regions.3mf" else "without"
        gcode = project.parent / way / "plate_1.gcode"
    for what, path in (("Orca project", project), ("G-code", gcode)):
        if path is None or not path.is_file():
            raise ValueError(f"{name}'s {what} isn't there" + (f" ({path})" if path else ""))
    assert project is not None and gcode is not None
    return Files(name, project, gcode)


# --------------------------------------------------------------------------
# The README
# --------------------------------------------------------------------------


def _figure(raw: dict[str, Any]) -> Figure:
    known = {f.name for f in fields(Figure)}
    values = {k: v for k, v in raw.items() if k in known}
    values["where"] = tuple(raw.get("where") or ()) or None
    # A study written before `joint` was kept says a joint's figure by its kind alone.
    values["joint"] = bool(raw.get("joint")) or raw.get("kind") == "joint"
    return Figure(**values)


def _time(seconds: Any) -> str:
    if not isinstance(seconds, int | float):
        return "time not known"
    minutes = round(seconds / 60)
    return f"{minutes // 60} h {minutes % 60:02d} min" if minutes >= 60 else f"{minutes} min"


def _grams(grams: Any) -> str:
    return f"{grams:g} g" if isinstance(grams, int | float) else "grams not known"


def _sliced_said(reading: dict[str, Any]) -> str:
    sliced = reading.get("sliced") or {}
    return f"{_grams(sliced.get('grams'))}, {_time(sliced.get('time_s'))}"


def standing(plain: dict[str, Any], name: str) -> str:
    """What the study found of candidate `name`, in a few words."""
    reading = _reading(plain, name)
    if reading.get("error"):
        return f"not sliced: {reading['error']}"
    if reading.get("ruled_out"):
        return f"ruled out by the Sponsor's limits: {reading['ruled_out']}"
    if reading.get("skipped"):
        return f"given no strength read: {reading['skipped']}"
    if reading.get("passes"):
        cases = reading.get("cases") or []
        return "passes every load case" if cases else "passes (no load cases: its slice alone)"
    failing = [f"{c['case']} {c['verdict']}" + (f" ({c['why']})" if c.get("why") else "")
               for c in reading.get("cases") or ()
               if c["verdict"] != "OK" or any(_figure(f).breaks for f in c.get("figures", ()))]
    return "doesn't pass: " + ("; ".join(failing) or "not read under every case")


def _who(reading: dict[str, Any]) -> str:
    name = reading["candidate"]["name"]
    said = reading["candidate"].get("said", "")
    return f"{name} (the profile's own settings)" if name == DEFAULTS else f"{name} ({said})"


def _choice(plain: dict[str, Any], study: Path, folder: Path | None) -> list[str]:
    """The lightest pass and the pass with the most margin, and each between, side by side, each
    with its Orca project; and which the rule recommends, and why (mqucifer/print-shop#433)."""
    choice = plain.get("choice") or {}
    options = choice.get("options") or []
    if not options:
        return []
    out = ["## The choice", "", *_regions_first(plain, study, folder),
           "The lightest pass and the pass with the most margin, and any pass between them, side "
           f"by side. The recommendation is {choice.get('rule')}: "
           f"{choice.get('chosen') or 'none'}, as {choice.get('why')}.", "",
           "| | Candidate | Grams | Time | Worst figure | Margin | Modifiers | Orca project |",
           "|---|---|---|---|---|---|---|---|"]
    for option in options:
        role = option["role"] + (" (recommended)" if option["name"] == plain.get("recommended")
                                 else "")
        cells = [role, f"{option['name']} ({option.get('said', '')})",
                 _grams(option.get("grams")), _time(option.get("time_s")),
                 str(option.get("worst", "")), _margin(option, choice),
                 "; ".join(option.get("modifiers") or ()) or "none",
                 _link(study, option, folder)]
        out.append("| " + " | ".join(c.replace("|", "/").replace("\n", " ") for c in cells)
                   + " |")
    return [*out, ""]


def _margin(option: dict[str, Any], choice: dict[str, Any]) -> str:
    """A pass's margin in words, and whether the rule counts it."""
    margin = option.get("margin")
    said = (f"{100 * margin:.0f}%" if isinstance(margin, int | float)
            else "not known: no figure against a limit")
    if option.get("thin"):
        said += f", under the {100 * float(choice.get('thin_margin') or 0):g}% asked"
    if option.get("unchecked"):
        said += ", unchecked by any test, so not counted"
    elif option.get("provisional"):
        said += ", provisional: extrapolated below the published tests, counted"
    return said


def _link(study: Path, option: dict[str, Any], folder: Path | None) -> str:
    """A pass's Orca project, linked from `folder`."""
    project = _own(study, option["name"], option.get("project"), 1)
    if project is None:
        return "-"
    shown = Path(os.path.relpath(project, folder)) if folder is not None else project
    return f"[{project.name}](<{shown.as_posix()}>)"


def _regions_first(plain: dict[str, Any], study: Path, folder: Path | None) -> list[str]:
    """Where the defaults pass without the margin (mqucifer/print-shop#469): the defaults plus
    regions first, each region's place and settings, its grams and time beside the defaults';
    then the whole part changed, where one was read, as the alternative; and what was tried and
    why. [] where the defaults weren't given regions first."""
    choice = plain.get("choice") or {}
    if "tried" not in choice:
        return []
    local, whole = choice.get("local"), choice.get("whole")
    base = choice.get("defaults") or {}
    beside = (f", against the defaults' {_grams(base.get('grams'))} and "
              f"{_time(base.get('time_s'))}")
    out = ["### Defaults + regions", ""]
    if local:
        mark = " (recommended)" if local["name"] == plain.get("recommended") else ""
        out += [f"**{local['name']}** ({local.get('said', '')}){mark}: "
                f"{_grams(local.get('grams'))}, "
                f"{_time(local.get('time_s'))}{beside}. Its worst figure: "
                f"{local.get('worst', '')}; its margin {_margin(local, choice)}. Its Orca project: "
                f"{_link(study, local, folder)}.", "",
                "Each region, where it is and what it asks:", "",
                *(f"- {m}" for m in local.get("modifiers") or ()), ""]
    else:
        out += ["None of the defaults plus regions read passes.", ""]
    out += ["### The alternative: the whole part changed", ""]
    if whole:
        mark = " (recommended)" if whole["name"] == plain.get("recommended") else ""
        out += [f"**{whole['name']}** ({whole.get('said', '')}){mark}: "
                f"{_grams(whole.get('grams'))}, {_time(whole.get('time_s'))}{beside}. Its worst "
                f"figure: {whole.get('worst', '')}; its margin {_margin(whole, choice)}. Its Orca "
                f"project: {_link(study, whole, folder)}.", ""]
    else:
        out += ["None was read that passes.", ""]
    return [*out, f"What was tried, and why: {choice['tried']}", ""]


def readme(plain: dict[str, Any], study_id: str, study: Path, kept: dict[str, Any],
           folder: Path | None = None) -> str:
    """The review folder's README, in plain words: its links to each candidate's Orca project
    from `folder`, where it's written."""
    part = plain.get("part", "the part")
    recommended = plain.get("recommended")
    out = [f"# {part}: settings study {study_id}", "",
           f"Put out for review on {datetime.now(UTC):%d %b %Y}. `study.md` beside this is the "
           f"study's own table; the whole study, every candidate's Orca project with it, is in "
           f"`{study}`.", ""]
    chosen = _reading(plain, recommended) if recommended else None
    if chosen is not None:
        base = next((r for r in plain.get("readings", ())
                     if r["candidate"]["name"] == DEFAULTS), None)
        rule = plain.get("choice") or {}
        out += [f"## Recommended: {_who(chosen)}", "",
                f"Why: {plain.get('reason') or 'the study gave no reason'}", "",
                *([f"By the rule, {rule['rule']}: {rule['why']}.", ""]
                  if rule.get("why") and rule.get("chosen") == recommended else []),
                f"Sliced, it takes {_sliced_said(chosen)}"
                + (f"; the profile's own settings take {_sliced_said(base)}."
                   if base is not None and base is not chosen else "."), "",
                f"Open it in Orca: `open -a OrcaSlicer {kept['project']}` in this folder. "
                f"Its G-code is `{kept['gcode']}`, as the study analysed it.", "",
                "Nothing is queued. To queue this G-code with its project, as it is, never sliced "
                f"again: `uv run python scripts/settings_study.py send {study_id}`. Another "
                f"candidate: `--candidate NAME`.", ""]
    else:
        reason = f": {plain['reason']}" if plain.get("reason") else ""
        # The model's own `recommend none` ends it "recommended", with no candidate.
        how = (f"The study recommended none{reason}." if plain.get("ended") == "recommended"
               else f"The study ended {plain.get('ended') or 'without saying how'}{reason}.")
        out += ["## No recommendation", "",
                f"{how} Nothing is put out to print; another candidate can still be sent with "
                f"`uv run python scripts/settings_study.py send {study_id} --candidate NAME`.", ""]

    out += failed_reads(plain)
    out += _choice(plain, study, folder)
    out += ["## Predicted, under each load case", ""]
    cases = (chosen or {}).get("cases") or []
    if chosen is None:
        out.append("No candidate was recommended, so none is predicted here: `study.md` has "
                   "each candidate's reading.")
    elif not cases:
        out.append("No load cases: it was studied for time, grams and finish only.")
    if any(c.get("stand_ins") or c.get("beside") for c in cases):
        out += [OWN_AND_STAND_INS, ""]
    for case in cases:
        figures = [_figure(f) for f in case.get("figures", ())]
        worst = max(figures, key=lambda f: f.share, default=None)
        # A verdict resting on `load`'s corner rule is marked, whatever its worst figure, as
        # the table's cell is (mqucifer/print-shop#407).
        rule = bool(case.get("cornered")) or (worst is not None and worst.corner)
        out.append(f"- **{case['case']}**: {case['verdict']}"
                   + (", by the corner rule" if rule else "")
                   + (f", its worst figure {worst.said()}" if worst is not None else "")
                   + (f" ({case['why']})" if case.get("why") and case["verdict"] != "OK"
                      else ""))
        # The stand-ins' beside it, never judged (mqucifer/print-shop#497).
        theirs = max((_figure(f) for f in case.get("stand_ins") or ()),
                     key=lambda f: f.share, default=None)
        if theirs is not None:
            out.append(f"  - beside it, a stand-in's worst figure, never judged: "
                       f"{theirs.said()}")
        out += [f"  - beside it: {said}" for said in case.get("beside") or ()]
    out += ["", "## What was tried", ""]
    for reading in plain.get("readings", ()):
        name = reading["candidate"]["name"]
        mark = " **(recommended)**" if name == recommended else ""
        out.append(f"- {_who(reading)}{mark}: {_sliced_said(reading)}; "
                   f"{standing(plain, name)}")
    out += ["", "## What the study couldn't say", ""]
    out += [f"- {line}" for line in _unsaid(plain, chosen)] or ["- Nothing beyond study.md."]
    return "\n".join(out) + "\n"


#: What the README says of whose figures it shows, where any case has a stand-in's
#: (mqucifer/print-shop#497).
OWN_AND_STAND_INS = (
    "Each verdict and its worst figure are the part's own, and its identical parts' that share "
    "its study: its settings are what the study chose. The other parts of its assembly are "
    "stand-ins, there to hold and load it as the assembly does, each with a study of its own: "
    "their figures are said beside it, never judged, and a stand-in that disagrees or fails is "
    "named as itself, a note for its own study, never a reason against these settings.")
#: The verdict of a read that ran and gave no answer, `load`'s own; and the solid pass's for a
#: case no host took, never run.
NO_ANSWER, NOT_READ = "NO ANSWER", "NOT READ"
#: Where a read's record names no host.
UNNAMED = "a host it doesn't name"
#: The most of each kind of failure said, the rest counted.
FAILURES_SAID = 3


def _counted(items: list[str]) -> list[str]:
    """Each distinct line once, in the order first met, with how many there were where more
    than one: at most `FAILURES_SAID`, then how many more."""
    counts: dict[str, int] = {}
    for item in items:
        counts[item] = counts.get(item, 0) + 1
    said = [f"{n} × {item}" if n > 1 else item for item, n in counts.items()]
    more = len(said) - FAILURES_SAID
    return said[:FAILURES_SAID] + ([f"and {more} more of other kinds"] if more > 0 else [])


def failed_reads(plain: dict[str, Any]) -> list[str]:
    """Where most of the study's reads under its load cases failed, a section saying so
    plainly (mqucifer/print-shop#467): how many ran, here and on which host, how each that gave
    no answer ended, its exit where it saved no reply, and the candidates whose reads found no
    host; and where its reads went, as the budget line says, any host that took no more with
    it. A study that recommended none for this has its reads to blame, not its candidates.
    Nothing where most of them answered."""
    readings = plain.get("readings") or ()
    solid = list((plain.get("solid") or {}).get("cases") or ())
    cases = solid + [c for r in readings for c in r.get("cases") or () if not c.get("reused")]
    ran = [c for c in cases if c.get("verdict") != NOT_READ]
    unanswered = [c for c in ran if c.get("verdict") == NO_ANSWER]
    # Not run: a solid pass's case no host took, and each case of a candidate whose reads none
    # took, as its reading keeps only the first case's why and none of its cases
    # (`loop.read_candidate`): counted by the study's cases, else the most any read has.
    each = len(plain.get("cases") or ()) or max(
        [len(solid), *(len(r.get("cases") or ()) for r in readings), 1])
    # Each said once: a solid pass's case, and a candidate's reads with its first case's why.
    unrun = [f"not run: {c.get('why') or 'no host took it'}" for c in cases
             if c.get("verdict") == NOT_READ]
    untaken = [str(r["error"]) for r in readings
               if str(r.get("error") or "").startswith((NO_HOST, NO_ROOM))]
    unrun += [f"a candidate's {each} reads not run: {why}" if each > 1 else f"not run: {why}"
              for why in untaken]
    unrun_count = len(unrun) - len(untaken) + each * len(untaken)
    answered = len(ran) - len(unanswered)
    if len(unanswered) + unrun_count <= answered:
        return []
    hosts: dict[str, int] = {}
    for case in ran:
        where = str(case.get("host") or UNNAMED)
        hosts[where] = hosts.get(where, 0) + 1
    on = ", ".join(f"{n} here" if h == HERE else f"{n} on {h}" for h, n in hosts.items())
    out = ["## Most of its reads failed", "",
           f"Of its reads under its load cases, {len(ran)} ran" + (f" ({on})" if on else "")
           + f": {answered} answered, and {len(unanswered)} gave {NO_ANSWER}."
           + (f" {unrun_count} more weren't run, as no host took them." if unrun else "")
           + " What the study ended with rests on reads that failed, not on candidates that "
           "did.", ""]
    out += [f"- {line}" for line in _counted(
        [f"{NO_ANSWER} on {c.get('host') or UNNAMED}: {c.get('why') or 'no why given'}"[:400]
         for c in unanswered])]
    out += [f"- {line}" for line in _counted([line[:400] for line in unrun])]
    if plain.get("budget"):
        out += ["", f"Where its reads went: {plain['budget']}"]
    return [*out, ""]


def _unsaid(plain: dict[str, Any], chosen: dict[str, Any] | None) -> list[str]:
    said: list[str] = []
    if plain.get("ended") and plain["ended"] != "recommended":
        said.append(f"It ended {plain['ended']}, not by recommending.")
    for case in (chosen or {}).get("cases") or ():
        if case["verdict"] not in ("OK", "FAIL"):
            said.append(f"{case['case']}: {case['verdict']}"
                        + (f", {case['why']}" if case.get("why") else ""))
    figures = [_figure(f) for c in (chosen or {}).get("cases") or () for f in c.get("figures", ())]
    unchecked = sorted({f.cell or f.what for f in figures if f.unchecked})
    if unchecked:
        said.append("Below the density any published test of its pattern reaches, no test checks "
                    f"the core at all: {', '.join(unchecked)}.")
    rough = sorted({f.cell or f.what for f in figures if f.provisional})
    if rough:
        said.append("Below the density any published test of its pattern reaches, the core's "
                    "figures are provisional: extrapolated from the tests by the infill model's "
                    "own scaling, to be tuned by the home test bed (mqucifer/print-shop#473), "
                    f"and its margin counted: {', '.join(rough)}.")
    if any(f.infill for f in figures):
        said.append("Every printed figure rests on published tests of the infill, none yet checked "
                    "against a print from this printer.")
    if any(f.joint for f in figures):
        said.append("Its joints were read solid, stronger than printed: read their figures with "
                    "a margin.")
    said += [str(u) for u in plain.get("untried") or ()]
    disagree = plain.get("disagree") or []
    if disagree:
        said.append(f"{len(disagree)} as-printed read(s) gave first somewhere the solid pass "
                    "didn't name: study.md's **Where the reads disagree**.")
    return said


# --------------------------------------------------------------------------
# Putting it out, and the notice
# --------------------------------------------------------------------------


def notice(part: str, study_id: str, folder: Path, recommended: str | None,
           failed: bool = False) -> str:
    """The one line the person is told: and, where most of its reads failed (`failed_reads`),
    that too, as what it recommended rests on them (mqucifer/print-shop#467)."""
    what = (f"{recommended} recommended; `settings_study.py send {study_id}` queues it"
            if recommended else "it recommended none")
    if failed:
        what += ", but most of its reads failed: its README says how"
    return f"the settings study {study_id} of {part} is out for review in {folder}: {what}"


def _relinked(text: str, study: Path, folder: Path) -> str:
    """study.md's links to its candidates' projects, taken from its own folder to `folder`."""
    def moved(match: re.Match[str]) -> str:
        target = Path(match.group(1))
        if target.is_absolute():
            return match.group(0)
        return f"](<{Path(os.path.relpath(study / target, folder)).as_posix()}>)"

    return re.sub(r"\]\(<([^>]+)>\)", moved, text)


def put_out(study: Path, study_id: str, notify: Notify, root: Path = REVIEW_DIR) -> Path:
    """The study written in `study` put out for review in `root/PART/STUDY/`, and the person told
    once, by `notify`. A study put out and told before is left as it is. Raises ValueError where
    the recommended candidate's files aren't there, and OSError."""
    plain = json.loads((study / "study.json").read_text())
    part = str(plain.get("part") or "part")
    folder = root / _safe(part) / study_id
    refused(folder, "a review folder")  # under tests, never the Mac's (mqucifer/print-shop#263)
    record = folder / REVIEW_FILE
    if record.is_file() and json.loads(record.read_text()).get("notified_at"):
        return folder
    recommended = plain.get("recommended") or None
    files = candidate_files(study, plain, recommended) if recommended else None
    folder.mkdir(parents=True, exist_ok=True)
    kept: dict[str, Any] = {}
    if files is not None:
        project = folder / files.project.name
        gcode = folder / f"{_safe(part)}-{recommended}.gcode"
        shutil.copy2(files.project, project)
        shutil.copy2(files.gcode, gcode)
        kept = {"project": project.name, "gcode": gcode.name,
                "project_sha256": _sha(project), "gcode_sha256": _sha(gcode),
                "from": {"project": str(files.project), "gcode": str(files.gcode)}}
    (folder / "study.md").write_text(_relinked((study / "study.md").read_text(), study, folder))
    (folder / README).write_text(readme(plain, study_id, study, kept, folder))
    said = {"study": study_id, "part": part, "folder": str(study), "recommended": recommended,
            "files": kept, "put_out_at": _now(), "notified_at": None}
    record.write_text(json.dumps(said, indent=1))
    notify(notice(part, study_id, folder, recommended, bool(failed_reads(plain))))
    said["notified_at"] = _now()
    record.write_text(json.dumps(said, indent=1))
    return folder


# --------------------------------------------------------------------------
# A reviewed candidate, to send
# --------------------------------------------------------------------------


def find(study: str, root: Path = REVIEW_DIR) -> Path:
    """The review folder of `study`: a folder holding `review.json`, or a study's id put out
    under `root`. Raises ValueError, saying where it looked."""
    given = Path(study).expanduser()
    refused(given, "a review folder")
    if (given / REVIEW_FILE).is_file():
        return given
    refused(root, "the review folders")
    found = sorted(p.parent for p in root.glob(f"*/{study}/{REVIEW_FILE}")) if root.is_dir() else []
    if len(found) == 1:
        return found[0]
    if not found:
        raise ValueError(f"no settings study {study} is out for review in {root}")
    raise ValueError(f"{len(found)} studies {study} are out for review in {root}: give the folder")


def to_send(folder: Path, candidate: str | None = None) -> tuple[Files, dict[str, Any], str]:
    """The files of a study's candidate put out for review in `folder` (its recommended one
    unless named), what was put out, and what the study found of it. The recommended one is the
    folder's own copy, refused where it changed since it was put out, as it would no longer be
    what was analysed. Raises ValueError, saying why."""
    review = json.loads((folder / REVIEW_FILE).read_text())
    recommended = review.get("recommended")
    name = candidate or recommended
    if not name:
        raise ValueError(f"the study {review['study']} recommended none: name the candidate to "
                         "send, --candidate NAME")
    study = Path(review["folder"])
    plain = json.loads((study / "study.json").read_text())
    if name == recommended:
        kept = review["files"]
        files = Files(name, folder / kept["project"], folder / kept["gcode"])
        for path, sha in ((files.project, kept["project_sha256"]),
                          (files.gcode, kept["gcode_sha256"])):
            if not path.is_file():
                raise ValueError(f"{path.name} isn't in {folder} any more")
            if _sha(path) != sha:
                raise ValueError(f"{path.name} changed since it was put out for review, so it "
                                 "isn't what the study analysed: put the study out again, or "
                                 "send it by hand with send.py")
    else:
        files = candidate_files(study, plain, name)
    return files, review, standing(plain, name)
