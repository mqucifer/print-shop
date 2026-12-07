"""The session's tools, and how each call is judged: well formed, then done as asked.

Ported from mqucifer/model-performance `cad_eval/tools.py` at 22ea8b7, whose base arm proved them.
`write`, `edit` (crew's `replace_text`, behaviour and all), `read`, `run` with its AttributeError
hint, `lookup`, `docs` and `skill` are as they were there, and the outcomes are BFCL's: `malformed`
and `ill_typed` for the call's form, `failed` for one that couldn't be done, `ok` otherwise. A
script that runs and raises is `ok`: the tool did what it was asked.

New: `bench`, which is any bench command, with its plain text going back and `render`'s pictures
reaching the model; `read` on a picture shows it, since a designer looks at their references; and
`needs`, `questions`, `ask` and `done`, which belong to the run (`run.py` holds them, `Desk` here).

What's not ported, and why:
- `measure`, `inspect` and `view`: `bench` answers those, each with a second check.
- `plan`: the needs say what's wanted and where it came from. A gate before code would be a fence
  on evidence from one-round parts.
- the reaper and the fixed binaries: each command is its own container (`box.py`).
"""

from __future__ import annotations

import ast
import base64
import contextlib
import difflib
import json
import re
import shlex
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from print_shop.bench import hint as hint_module
from print_shop.bench import picture as picture_module
from print_shop.bench import search as search_module
from print_shop.rounds import needs as needs_module
from print_shop.rounds import paths, skills, toolsets
from print_shop.rounds.box import Box, Ran
from print_shop.rounds.needs import COMMANDS, QUOTED, SIDES, SOURCES
from print_shop.rounds.paths import Outside, a_path, inside, read_bytes_inside, read_inside
from print_shop.rounds.session import Judged, WorkFull
from print_shop.rounds.toolsets import Toolset

MAX_CONTENT = 2_000_000
RUN_TAIL = 8000
BENCH_CHARS = 20_000
READ_LINES = 400
# What `edit` shows around a closest block, and how close it must be: crew's.
NEAR_CONTEXT = 5
NEAR_RATIO = 0.6
EDIT_CONTEXT = 4
EDIT_LINES = 80
#: How many differing lines a refused `edit` names, and how many lines may come between the lines
#: it quoted for them to count as left out (mqucifer/print-shop#39: on `cup-1` and `suncatcher-2`,
#: 8 of 18 refusals differed only in indentation, and 3 left lines out of the middle).
SAID_LINES = 3
APART_SLACK = 20
BOOLEAN_TEXT = {"true": True, "false": False}
PICTURES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".heic")
GEOMETRY = (".step", ".stp", ".stl", ".brep", ".3mf", ".obj", ".f3d")
TYPES: dict[str, Any] = {
    "string": str,
    "number": (int, float),
    "integer": int,
    "boolean": bool,
    "object": dict,
    "array": list,
}
# An AttributeError's owner and name, as Python 3.12 says them.
NO_ATTRIBUTE = re.compile(
    r"AttributeError: (?:'(\w+)' object|type object '(\w+)'|module '([\w.]+)') "
    r"has no attribute '(\w+)'"
)
SAVED = re.compile(r"saved: (\S+)\.txt and \.json")


def _spec(
    name: str, description: str, optional: dict[str, Any] | None = None, /, **properties: Any
) -> dict[str, Any]:
    """A tool's spec: its arguments, all required, a bare string meaning a string one, and any
    `optional` ones."""
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {
                    **{
                        k: {"type": "string", "description": v} if isinstance(v, str) else v
                        for k, v in properties.items()
                    },
                    **(optional or {}),
                },
                "required": list(properties),
            },
        },
    }


#: The way taken for each fault a pick's fix-first named (mqucifer/print-shop#175).
WAYS = {
    "ways": {
        "type": "object",
        "description": "Where a pick named faults to fix first: the way you took for each, by "
        'its id, in your words: {"F2.1": "merged it into its neighbour"}. Any fix that meets '
        "every rule will do, whatever was suggested. The person at the next stop reads it "
        "beside the fault, and `done` waits for it. Optional otherwise.",
    }
}
RUN_AFTER = {
    "run": {
        "type": "boolean",
        "description": "true to run this file after, as `run` does. Optional.",
    },
    "run_script": {
        "type": "string",
        "description": "Another script to run after, such as `make.py` when this file is one it "
        "imports. Optional.",
    },
}
PAGE = {
    "page": {
        "type": "integer",
        "description": "Which page of the matches, from 1. Optional: the first.",
    }
}
LOOKS = {
    "looks": {
        "type": "object",
        "description": 'Each drawn file\'s colour and a label under 32 characters: '
        '{"pane_1.step": {"colour": "blue", "label": "cup"}}. A colour is a name such as blue, '
        "amber or clear, perhaps with light or dark, or #rrggbb; a file with none takes one no "
        "other has. Only files the sheet draws, a given one too: none for pictures alone. "
        "Optional.",
    }
}
#: What only words can say of a need, beside its fields in the schema (mqucifer/print-shop#93).
NEED_SHAPE = (
    "Each need's fields are in the schema. A need from the request, an answer, a note or a "
    'pick gives `quote`: {"id": "lid-gap", "what": "the lid lifts off", "source": "request", '
    '"quote": "a 0.2 mm gap round the lid", "check": {"by": "bench", "measures": "fit", '
    '"command": "clearance lid.step cup.step --min-gap 0.2"}}. An eye need is for what no bench '
    "command measures: never a hold, a bought part's or one of your parts' on another, which "
    "`clearance <holder> <held part> --slide <its way out>` reads, with `HELD`. A line saying "
    "only which way a part prints is a bed need, never an eye need: `done` checks its side "
    "against `on_bed`."
)


def _goes_in(tool: str, unknown: list[str]) -> str:
    """Where an argument a tool doesn't take belongs, where it's a field of one of the tool's
    items: a need's field sent beside `needs`, or a part's or a join's beside `parts`
    (mqucifer/print-shop#145)."""
    said = []
    if tool == "needs":
        need = [a for a in unknown if a in needs_module.NEED_KEYS]
        check = [a for a in unknown if a in needs_module.CHECK_KEYS]
        if need:
            named = ", ".join(f"`{a}`" for a in need)
            said.append(f"{named} is a need's: each need is an object in the `needs` list")
        if check:
            named = ", ".join(f"`{a}`" for a in check)
            said.append(f"{named} goes inside a need's `check`, in the `needs` list")
    if tool == "breakdown":
        part = [a for a in unknown if a in ("name", "what")]
        if part:
            named = ", ".join(f"`{a}`" for a in part)
            said.append(f'{named} goes in each part, in `parts`: {{"name": "...", "what": "..."}}')
        if "how" in unknown:
            said.append('`how` goes in each join, in `joins`: {"parts": ["a", "b"], "how": "..."}')
    return f" {'; '.join(said)}." if said else ""


def _measures(toolset: Toolset) -> dict[str, Any]:
    """A bench need's `measures`, with the toolset's short list where it has one."""
    said = "A bench need's: what it's about. Its command has to measure that."
    if toolset.legacy:
        return {"type": "string", "description": said}
    named = "; ".join(f"`{m.name}`, {m.about} (`{m.usage}`)" for m in toolset.measures)
    return {
        "type": "string",
        "enum": [m.name for m in toolset.measures],
        "description": f"{said} {named}.",
    }


def need_item(toolset: Toolset) -> dict[str, Any]:
    """One need, as the `needs` tool's schema shows it (mqucifer/print-shop#93). `needs` refused
    for a mistake was the largest refusal class, and of its lines 158 were a `quote` left out and
    39 a field the need doesn't have, mostly `measures` beside `check`: the fields were only in
    words, `quote` in brackets. The rules stay in `needs.read`; this is what the model sees first.
    `check` keeps to one level of fields, as some models stumble on a schema nested deeper."""
    text: dict[str, Any] = {"type": "string"}
    return {
        "type": "object",
        "properties": {
            "id": {**text, "description": "A short name: letters, digits, `.`, `_` or `-`."},
            "what": {**text, "description": "What the part must do."},
            "source": {
                **text,
                "enum": list(SOURCES),
                "description": "Where it came from: `request`, `answer`, `note` or `pick`, a "
                "pick's reason, each with its `quote`; or `reference`, `derived` or `chosen`.",
            },
            "quote": {
                **text,
                "description": f"Required where `source` is {_either(QUOTED)}: their words, "
                "word for word as you were sent them, holding the need's figure where it has a "
                "limit.",
            },
            "check": {
                "type": "object",
                "description": "How it's checked. `bench`: `measures` and `command`, with "
                "`verdicts` or `number` and its limit if you like. `eye`: `look_for`, and "
                "`no_bench` where it covers a line. `bed`: `file` and `side`.",
                "properties": {
                    "by": {**text, "enum": ["bench", "eye", "bed"]},
                    "measures": _measures(toolset),
                    "command": {**text, "description": "A bench command and its arguments."},
                    "verdicts": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "The verdicts that pass. Optional: exit 0 by default.",
                    },
                    "number": {
                        **text,
                        "description": "A number in the answer, by its path, such as "
                        "`pairs.0.gap_mm`. Optional, with its limit.",
                    },
                    "at_least": {"type": "number"},
                    "at_most": {"type": "number"},
                    "look_for": {**text, "description": "What the Sponsor's eye judges."},
                    "no_bench": {**text, "description": "Why no bench command measures it."},
                    "file": {
                        **text,
                        "description": "The file that lies on the bed, as `part` names it.",
                    },
                    "side": {
                        **text,
                        "enum": list(SIDES),
                        "description": "Its side down, as your script stores it.",
                    },
                },
                "required": ["by"],
            },
            "covers": {
                "type": "array",
                "items": {"type": "string"},
                "description": 'Where the request has lines: the ids it covers, ["R1"].',
            },
            "fixed": {
                "type": "boolean",
                "description": "true for a non-negotiable's need: `covers` has its N-id, "
                "`quote` its line word for word.",
            },
            "figure": {
                **text,
                "description": "A fixed need's, where its line holds a figure: how it's read, "
                "and where something changes it (such as before or after play), which.",
            },
        },
        "required": ["id", "what", "source", "check"],
        "additionalProperties": False,
    }


def _either(names: tuple[str, ...]) -> str:
    shown = [f"`{n}`" for n in names]
    return f"{', '.join(shown[:-1])} or {shown[-1]}"


def _glass(toolset: Toolset, tool: str) -> dict[str, Any]:
    """`done`'s and `ask`'s `glass`, for a kind whose standing checks need it (`standing.py`).
    `ask`'s says both forms whole, the flush one too (mqucifer/print-shop#395), and `done`'s
    points to it: the tool list is held to its size, and `done`'s refusals carry the form."""
    if not toolset.standing:
        return {}
    if tool == "done":
        said = "Required: as `ask`'s, with every file of `part`."
        return {"glass": {"type": "array", "description": said, "items": {"type": "object"}}}
    # Here, not at the top: `standing` reads `judge`, which reads this module.
    from print_shop.rounds.standing import FLUSH_SHAPE

    return {
        "glass": {
            "type": "array",
            "description": "Each frame and its panes, for the harness's "
            f"{', '.join(f'`{c}`' for c in toolset.standing)} on every pane: "
            '[{"frame": "frame.step", "panes": ["pane_1.step"], "with": [], "pocket_z": 2.0, '
            '"clearance": 0.25, "pane_thickness": 1.6}], in mm, `pocket_z` a height in the '
            "pockets, `with` other parts. Optional: else the latest. " + FLUSH_SHAPE,
            "items": {"type": "object"},
        }
    }


def specs(toolset: Toolset = toolsets.EVERY) -> list[dict[str, Any]]:
    commands = ", ".join(f"`{c}`" for c in toolset.commands)
    return [
        _spec(
            "write",
            "Write a text file in your directory, replacing it if it exists. With `run`, a script "
            "is run after, as `run` does.",
            RUN_AFTER,
            path="The file's path, relative to your directory, such as `make.py`.",
            content="The whole file.",
        ),
        _spec(
            "edit",
            "Replace one or more whole lines that occur exactly once in a file, quoted as the "
            "file has them, with enough lines to be unique. Applied at once, unless it would stop "
            "a Python file parsing; the reply shows the edited lines, numbered. With `run`, a "
            "script is run after, as `run` does.",
            RUN_AFTER,
            path="The file's path, relative to your directory.",
            old="The whole lines to replace, exactly as the file has them.",
            new="The lines to put in their place (empty to delete them).",
        ),
        _spec(
            "read",
            f"Read a text file in your directory, its lines numbered, at most {READ_LINES} at a "
            "time, or see a picture (PNG, JPEG and the like), such as a reference or an earlier "
            "render. For a STEP or STL file, ask the bench.",
            {
                "start": {
                    "type": "integer",
                    "description": "The first line to show, from 1. Optional.",
                },
                "end": {"type": "integer", "description": "The last line to show. Optional."},
            },
            path="The file's path, relative to your directory.",
        ),
        _spec(
            "run",
            "Run a Python script from your directory, in a fresh container with no network. Each "
            "run is its own container: only what it writes in your directory stays. Returns its "
            "exit code and the end of its output.",
            path="The script's path, relative to your directory.",
        ),
        _spec(
            "bench",
            "Ask the bench about your files: any bench command, in a fresh container, with a "
            "second check by a different method behind each answer. The first line of the reply "
            f"is the verdict. {commands} (`render`'s, `layout`'s and `pieces`' pictures come to "
            "you). "
            "`<command> --help` "
            "gives its arguments, and the skills say what each answers.",
            command="The command and its arguments, such as `clearance lid.step cup.step "
            "--slide +z`, a way signed, or `rays cup.step --centre 0,0,5 --axis z`, an axis not.",
        ),
        _spec(
            "lookup",
            "Look up names in the installed CadQuery 2.8.0 and OCP 7.9: every name that holds the "
            "query, each with its signature, its docstring's start, and every class it's on "
            "(inherited members included). Nearest names when nothing matches; an OCP class named "
            "exactly lists its members.",
            PAGE,
            query="A name or a fragment of one, such as `Solid.fuse`, `polarArray` or "
            "`OCP.BRepExtrema`.",
        ),
        _spec(
            "docs",
            "Search CadQuery's own 2.8.0 documentation and examples by words, such as `fillet "
            "edges` or `workplane on a face`: the best sections, with their code.",
            PAGE,
            query="What to find, in words.",
        ),
        _spec(
            "skill",
            "Read a skill the start names: how to do one kind of thing, or a table of values. "
            "The ones this work needs throughout are already in the start, whole.",
            name="The skill's name.",
        ),
        _spec(
            "questions",
            "At intake: put what you need to know to the Sponsor. The run stops here until their "
            "answers come back, in your next message. Ask as a designer would in conversation, "
            "only what you can't find in what you've been given. Pictures you made go with them; "
            "with none, the harness draws a sheet of the given STEP and STL files to go with them.",
            {
                "pictures": {
                    "type": "array",
                    "description": "Pictures you made that show what you're asking about, such "
                    "as a 2D layout drawn with matplotlib: PNG files in your directory. They're "
                    "shown to you first, and go as they are. Optional.",
                    "items": {"type": "string"},
                }
            },
            questions="Your questions, as you'd say them.",
        ),
        _spec(
            "breakdown",
            "Before `needs`: write down how the reference and the request are built, not only "
            "what they show: the parts, what holds or connects each part to the rest, and what "
            "the look rests on. It's kept, `record/breakdown.md` holds it, and the first stop "
            "shows it. Send it again whenever you find it was wrong.",
            {
                "from": {
                    "type": "string",
                    "description": "What you read it from: the request, and which references. "
                    "Optional.",
                }
            },
            parts={
                "type": "array",
                "description": 'Each part: {"name": "arm", "what": "what it is and does"}, '
                "its name without ( ) / or :.",
                "items": {"type": "object"},
            },
            joins={
                "type": "array",
                "description": 'What holds or connects what: {"parts": ["plate", "arm"], "how": '
                '"..."}. With more than one part, every part is in a join.',
                "items": {"type": "object"},
            },
            look={
                "type": "array",
                "description": "What the look rests on, a line each: what a person sees first, "
                "and what would make it read wrong.",
                "items": {"type": "string"},
            },
        ),
        _spec(
            "needs",
            "Settle what the part must do, when you know enough and after `breakdown`: this ends "
            "intake, and the first round starts. Where the request has lines, every requirement "
            "is covered and every non-negotiable has a fixed need, or the needs are refused "
            "naming the lines left over. The harness runs each check itself at `done`. A check "
            "can't pass on FAIL. Settled again after they're reopened, a need whose check fails "
            "on your files as they stand can't be dropped, or changed to one that passes, without "
            "a reason, and a fixed need changes only by the Sponsor. " + NEED_SHAPE,
            {
                "try": {
                    "type": "boolean",
                    "description": "true to read each bench check against your files as they "
                    "stand, and settle nothing: whether its command, number and limit work. "
                    "Where a need has a mistake, it says so, and still reads each check that can "
                    "run. Optional.",
                },
                "why_changed": {
                    "type": "object",
                    "description": "When needs are settled again: for each need whose check "
                    "fails on your files and that this list drops or changes, why, by its id, "
                    'passing or not: {"panes-held": "..."}. A person reads it at the next stop, '
                    "beside both checks. Optional.",
                },
                "against_note": {
                    "type": "object",
                    "description": "When a note reopened the needs: each settled need it "
                    'reopened, by its id, marked kept or changed against the note: {"lid-fit": '
                    '{"is": "kept", "why": "the note doesn\'t touch the fit"}}. A need dropped is '
                    "changed. Until each is marked, `needs` is refused.",
                },
            },
            needs={
                "type": "array",
                "description": "The needs.",
                "items": need_item(toolset),
            },
        ),
        _spec(
            "ask",
            "Where form is at stake, at each of the request's stops, or to show what you have and "
            "ask what you need when you're stuck. It works at any point. Name the variants, and "
            "`render` draws a sheet of them, which comes to you first: one variant of the files as "
            "they stand will do. Or show pictures you made, such as a 2D layout, with no part "
            "file. Nothing goes to the Sponsor until `send_ask`, where you say what it shows. The "
            "harness also runs the needs' checks and `thin` on the variants' files, and puts any "
            "that fail beside the question. Everything else is yours to settle by the bench.",
            {
                "variants": {
                    "type": "array",
                    "description": 'Each variant, named by a letter: {"name": "A", "files": '
                    '["a.step"], "about": "what sets it apart"}. `files` are what they\'ll take '
                    "for the part. Optional where there are `pictures` or a `plan`.",
                    "items": {"type": "object"},
                },
                "options": {
                    "type": "array",
                    "description": 'Choices drawn in your `pictures`, each a pick: {"name": "A", '
                    '"about": "what sets it apart"}. A question that offers A or B names them '
                    "here, or shows each as `variants` of its files; with neither, the only "
                    'picks are "yes" and "none". Optional.',
                    "items": {"type": "object"},
                },
                "stop": {
                    "type": "string",
                    "description": "The request's stop this shows, by its id: `plan`, `S1`. "
                    "Optional.",
                },
                "plan": {
                    "type": "string",
                    "description": "Required at the `plan` stop: how you'll go about it, not in "
                    "`question`. It goes with your breakdown and the needs. Where a part of yours "
                    "holds a bought part or another of yours, the plan waits for a rough first "
                    "try built and its `clearance --slide` reading, which goes with it whatever "
                    "it says.",
                },
                "pictures": {
                    "type": "array",
                    "description": "Pictures you made, such as a 2D layout drawn with "
                    "matplotlib: PNG files in your directory. They're shown to you first, and go "
                    "as they are. Optional.",
                    "items": {"type": "string"},
                },
                **LOOKS,
                **_glass(toolset, "ask"),
                "cuts": {
                    "type": "string",
                    "description": "Cut-throughs added to each variant's row, by spaces: `z=3` "
                    "level at 3 mm, `x=50` upright through x=50, or `x=50,y=20:40` for that "
                    "stretch of it, as a pane sits in its pocket. Each file is cut in its colour. "
                    "Optional.",
                },
                "need": {
                    "type": "array",
                    "description": "The eye needs this sheet answers, by id, every one it does: "
                    "one pick answers them all, so one stop. Each open eye need goes here or in "
                    "`later`. They go with `variants`, the part's own files, which is all a pick "
                    "can pass them on. Optional.",
                    "items": {"type": "string"},
                },
                "later": {
                    "type": "object",
                    "description": "With `need`: each open eye need this sheet can't answer, by "
                    'its id, with why: {"hang-hole": "a close-up of the hole, once it\'s cut"}. '
                    "The person reads it. Optional.",
                },
                "views": {
                    "type": "string",
                    "description": "The views each variant is drawn in, by spaces: `iso top front` "
                    "unless you say.",
                },
                "close": {
                    "type": "string",
                    "description": "Close-ups added to each variant's row, by spaces, each "
                    "`X,Y,Z,R` or `X,Y,Z,R,VIEW`: R mm all round that point, for what's too fine "
                    "to judge whole.",
                },
                "test_pieces": {
                    "type": "array",
                    "description": "Files to show with each variant that aren't the part. They're "
                    "drawn see-through in grey, and marked. Optional.",
                    "items": {"type": "string"},
                },
                "overlap": {
                    "type": "object",
                    "description": "An overlap with a given part you mean, for a person to "
                    'accept: {"need": "clips", "command": "clearance references/fan.step '
                    'lid.step"}, the need that expects INTERFERE and its check. The harness reads '
                    "it and puts it beside the question, and only a pick other than none lets "
                    "that need stand. Optional.",
                },
                **WAYS,
                "end_checks": {
                    "type": "boolean",
                    "description": "true to ask a person about the harness's end checks that "
                    "sent the part back, where a place is meant as it is: the harness reads "
                    "them on your files as they stand and puts them beside the question, and "
                    "a pick other than none lets those pairs of files by. Optional.",
                },
            },
            question="What you're asking them to judge.",
        ),
        _spec(
            "send_ask",
            "Send the sheet `ask` drew to the Sponsor, saying what it shows. The run waits for "
            "their pick and reason. Refused if a file on it changed since it was drawn.",
            says="What the sheet shows, picture by picture, as drawn: which files you can see, "
            "in which colours, and anything that isn't what you meant. It reaches the Sponsor "
            "with the question.",
        ),
        _spec(
            "done",
            "When you believe the needs are met. The script is run again from a clean start in a "
            "fresh container, with every STEP and STL outside `references/` taken away first, and "
            "the harness runs each need's check itself. Needs that fail come back to you, and the "
            "next round starts. Every file in `part` is also read by `thin`, at the nozzle's "
            "width, and files printed together mustn't take the same space. Each file of `part` "
            "is read by a need's check, or set aside with `set_aside`, and a need isn't checked "
            "on a given file the part has its own copy of. When all of that passes, the run "
            "stops for approval, and the harness writes a folder to print from for each of "
            "`groups`.",
            {
                **LOOKS,
                **_glass(toolset, "done"),
                **WAYS,
                "again": {"type": "boolean"},
                "on_bed": {
                    "type": "object",
                    "description": "Which side of each file, as your script stores it, lies on "
                    'the bed: {"lid.step": "+z"}, one of -z, +z, -x, +x, -y or +y. `-z` is as '
                    "stored; `+z` turns it over, so a lid stored lip down prints outside down. "
                    "Name every printed file, `-z` too: its downward faces are read lying on that "
                    "side, and the refinement pass after approval lays it so or says why it "
                    "can't. A file not named is refused, unless the request leaves its side to "
                    "that pass. A bed need's file is named at its need's side.",
                },
                "groups": {
                    "type": "array",
                    "description": "The ways the part prints, each named without spaces, with "
                    'files of `part`: [{"name": "two-parts", "files": ["frame_base.step", '
                    '"cap.step"], "about": "how it prints"}, {"name": "one-frame", "files": '
                    '["frame.step"], "about": "with the pause"}]. Files of `part` in no group '
                    "print with every group, as panes do. Optional: one group of all of `part`.",
                    "items": {"type": "object"},
                },
            },
            script="The script that writes the part.",
            part={
                "type": "array",
                "description": "A flat list of the files you made to print, not the given "
                'references: `["stand.step"]`. The sheet of the result draws a row of each, so '
                "a test piece isn't taken for the part. Files seen together are one entry, "
                '{"name": "wide", "files": ["base.step", "lid.step"]}.',
                "items": {},
            },
            fix_shape="What kind of change this round was, in your own words. It's kept, marked as "
            "yours, and decides nothing.",
            closing="Your closing words to the person who'll look at the part, if every need "
            "passes: what it is, anything you couldn't do or check, and what they should look at. "
            "They reach that person with the sheet.",
        ),
        _spec(
            "set_aside",
            "Say why a failing bench check doesn't apply, so it's no longer named in your "
            "replies. Each check whose latest try failed is named until it passes; the person at "
            "the next stop reads your reason. A check a need runs can't be set aside: `done` "
            "decides it. If the check fails again, it's named again. Or, with `file`, say why no "
            "need has to read a file of the part, which `done` otherwise asks for; or, with "
            "`curves`, why a file's small flat faces aren't curves stored as strips.",
            {
                "check": {
                    "type": "string",
                    "description": "The check as your replies name it: its command and files, "
                    "such as `capture references/frame.step pane.step`.",
                },
                "file": {
                    "type": "string",
                    "description": "Instead of `check`: a file of the part that no need's check "
                    "reads, such as `pane.step`.",
                },
                "curves": {
                    "type": "string",
                    "description": "Instead of either: a file of the part the harness read as "
                    "curves stored as flat strips, by its runs of narrow flat faces each turning "
                    "a few degrees to the next, that has no curves, such as `grid.step`. Say in "
                    "`why` what those faces are.",
                },
            },
            why="Why it doesn't apply, for the person at the next stop.",
        ),
        _spec(
            "restate",
            "Send a description of the part again, or say why it still holds. Your breakdown, "
            "each need's `what` and the plan's figures are kept with the part's files as they "
            "stood; once a part file changes, each is named as written before the change, and "
            "`done` waits until each is sent again or said to still hold. The person at the next "
            "stop reads each.",
            descriptions={
                "type": "array",
                "description": 'Each {"of": "breakdown", "holds": "why it still holds"}, {"of": '
                '"N1", "now": "the need\'s `what` in new words"} or {"of": "plan", "now": "the '
                'plan, again"}. `of` may name several, ["N1", "N2"], with one reason in `holds`. '
                "Words only: the breakdown is sent again with `breakdown`, a check with `needs`.",
                "items": {"type": "object"},
            },
        ),
        _spec(
            "fact",
            "Keep a fact you've established, by name: a figure or finding you measured, read or "
            "were told, such as a part's size from `bench info`, or the answer to a person's "
            "question. `record/FACTS.md` holds them; each goes whole into every compaction's "
            "note and new conversation. Setting a name again replaces it. A bought part's is "
            "named for its file, such as `references/fan.step`, one for each, with `box`, "
            "`way_in` and `held_by`, or `fixed` or `loose`.",
            {
                "box": {
                    "type": "string",
                    "description": "A bought part's: its bounds from `bench info`, such as `x "
                    "0-30, y 0-30, z 0-10`.",
                },
                "way_in": {
                    "type": "string",
                    "description": "A bought part's: the way it goes in, signed: +x, -x, +y, "
                    "-y, +z or -z.",
                },
                "held_by": {
                    "type": "string",
                    "description": "A bought part's: what holds it, as `bench clearance <part> "
                    "<bought part> --slide <the way out>` answers, or what will until something "
                    "does.",
                },
                "fixed": {
                    "type": "boolean",
                    "description": "A given part's that's fixed in place and never fitted: true, "
                    "in place of `way_in` and `held_by`.",
                },
                "loose": {
                    "type": "boolean",
                    "description": "A bought part's that's fitted loose and that nothing is meant "
                    "to hold: true, in place of `held_by`.",
                },
            },
            name="A short name for it, such as `fan-airflow`, or a bought part's file.",
            text="The fact, with its figures, in a line or two. Empty to remove it.",
            **{
                "from": "Where it came from: the call and what it was, such as `call 40, bench "
                "info references/fan.step` or `the stand-in's note`."
            },
        ),
        _spec(
            "mark_facts",
            "Mark the facts listed beside a person's word kept or changed.",
            marks={
                "type": "object",
                "description": 'By name: {"is": "kept" or "changed", "why": "..."}, and '
                "`text` if changed.",
            },
        ),
        _spec(
            "lessons",
            "Find a lesson kept from earlier runs: your start holds only the first of them, and "
            "says how many it left out. With `words` or `kind`, each one that matches in a line: "
            "its number, its area, its kind of part and its fix's shape. With `id`, that one "
            "whole. With nothing, those for your part's kind and the general ones. It only "
            "reads. One you read whole, you'll be asked about at the end.",
            {
                "words": {
                    "type": "string",
                    "description": "Words to find, such as `lip clearance` or `capture FAIL`: "
                    "the lessons that hold every one, or failing that any.",
                },
                "kind": {
                    "type": "string",
                    "description": "A kind of part, as a request's `## Kind` names one, such as "
                    "`stained-glass`, or `general` for those for every kind.",
                },
                "id": {
                    "type": "integer",
                    "description": "A lesson's number, to read it whole.",
                },
            },
        ),
        _spec(
            "blocked",
            "End the run without the part, saying what's missing. A person reads it.",
            reason="What's missing.",
        ),
    ]


#: The tools that run something, after which a file the model had may be otherwise.
CHANGERS = ("run", "bench", "write", "edit")
#: An `edit` refused as its lines aren't in the file as they are.
MISSED = ("edit.closest", "edit.closest.indent", "edit.closest.apart", "edit.not_found")

#: The tools that belong to the run, which `Desk` answers.
DESK = (
    "breakdown",
    "questions",
    "needs",
    "ask",
    "send_ask",
    "done",
    "set_aside",
    "restate",
    "fact",
    "mark_facts",
    "lessons",
    "blocked",
    "after_action",
)


class Desk(Protocol):
    """The tools that belong to the run, not to the working directory."""

    def breakdown(self, args: dict[str, Any]) -> Judged: ...
    def questions(self, args: dict[str, Any]) -> Judged: ...
    def needs(self, args: dict[str, Any]) -> Judged: ...
    def ask(self, args: dict[str, Any]) -> Judged: ...
    def send_ask(self, args: dict[str, Any]) -> Judged: ...
    def done(self, args: dict[str, Any]) -> Judged: ...
    def done_kept(self) -> dict[str, Any] | None: ...
    def set_aside(self, args: dict[str, Any]) -> Judged: ...
    def restate(self, args: dict[str, Any]) -> Judged: ...
    def fact(self, args: dict[str, Any]) -> Judged: ...
    def mark_facts(self, args: dict[str, Any]) -> Judged: ...
    def lessons(self, args: dict[str, Any]) -> Judged: ...
    def blocked(self, args: dict[str, Any]) -> Judged: ...
    def after_action(self, args: dict[str, Any]) -> Judged: ...
    def bench_said(
        self, argv: list[str], ran: Ran, record: dict[str, Any] | None
    ) -> dict[str, Any] | None: ...
    def bench_refused(self, argv: list[str]) -> Judged | None: ...
    def script_benched(self, calls: list[dict[str, Any]]) -> None: ...
    def standing_said(self) -> str: ...
    def failing_said(self) -> str: ...


def _trim(text: str) -> str:
    """One leading and one trailing newline off, so quoting whole lines is forgiving."""
    text = text[1:] if text.startswith("\n") else text
    return text[:-1] if text.endswith("\n") else text


def _parse_error(source: str) -> tuple[str, int | None] | None:
    try:
        ast.parse(source)
    except SyntaxError as exc:
        return exc.msg, exc.lineno
    return None


def numbered(lines: list[str], lo: int, hi: int) -> list[str]:
    """Lines lo..hi (0-based, end excluded) with their 1-based numbers: crew's."""
    return [f"{n + 1:5}| {lines[n]}" for n in range(max(0, lo), min(len(lines), hi))]


def changed_lines(before: str, after: str, *, side: str = "new") -> str:
    """The lines an edit changed, numbered, with context either side: crew's."""
    old, new = before.splitlines(), after.splitlines()
    spans: list[list[int]] = []
    matcher = difflib.SequenceMatcher(a=old, b=new, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        span = [
            max(0, i1 - EDIT_CONTEXT),
            min(len(old), max(i2, i1 + 1) + EDIT_CONTEXT),
            max(0, j1 - EDIT_CONTEXT),
            min(len(new), max(j2, j1 + 1) + EDIT_CONTEXT),
        ]
        if spans and span[2] <= spans[-1][3]:
            spans[-1][1], spans[-1][3] = max(spans[-1][1], span[1]), max(spans[-1][3], span[3])
        else:
            spans.append(span)
    lines = new if side == "new" else old
    shown: list[str] = []
    for old_lo, old_hi, new_lo, new_hi in spans:
        lo, hi = (new_lo, new_hi) if side == "new" else (old_lo, old_hi)
        if shown:
            shown.append("  ...")
        shown += numbered(lines, lo, hi)
    if len(shown) > EDIT_LINES:
        shown = [*shown[:EDIT_LINES], f"  ... ({len(shown) - EDIT_LINES} more lines: read them)"]
    return "\n".join(shown)


def refusal(path: str, text: str, old: str, new: str) -> tuple[str, str] | None:
    """Why `old` can't be replaced in `text`, as crew's `replace_text` says it, or None."""
    if not old.strip():
        return "edit.empty", "Quote the lines to replace."
    if old == new:
        return "edit.same", "`old` and `new` are the same: nothing to change."
    lines = text.splitlines()
    want = old.split("\n")
    at = [i for i in range(len(lines) - len(want) + 1) if lines[i : i + len(want)] == want]
    if len(at) > 1:
        where = ", ".join(str(i + 1) for i in at)
        return "edit.twice", (
            f"Those lines occur {len(at)} times in `{path}`, at lines {where}: quote more lines "
            "around the one you mean."
        )
    if at:
        return None
    if old in text:
        first = old.split("\n")[0]
        where_found = [n for n, line in enumerate(lines) if first in line]
        shown = "; ".join(f"line {n + 1}: `{lines[n].strip()}`" for n in where_found[:3])
        return "edit.part_of_a_line", (
            f"`old` matches only part of a line, not whole lines: {shown}. Quote whole lines."
        )
    if new and new in text:
        return "edit.already", f"`old` isn't in `{path}`, and `new` already is: it may be made."
    found = _apart(lines, want)
    if found is not None:
        between = [
            f"{a + 2}-{b}" if b - a > 2 else str(a + 2)
            for a, b in zip(found, found[1:], strict=False)
            if b > a + 1
        ]
        shown = "\n".join(numbered(lines, found[0], found[-1] + 1)[:EDIT_LINES])
        return "edit.closest.apart", (
            f"Your lines are all in `{path}`, in order, but not together: line"
            f"{'s' if len(between) > 1 or '-' in between[0] else ''} {', '.join(between)} "
            "come between them, and you left them out. Quote them too, or edit each part on its "
            f"own:\n{shown}"
        )
    size = len(want)
    best, best_at = 0.0, -1
    for i in range(max(1, len(lines) - size + 1)):
        ratio = difflib.SequenceMatcher(
            a=old, b="\n".join(lines[i : i + size]), autojunk=False
        ).ratio()
        if ratio > best:
            best, best_at = ratio, i
    if best < NEAR_RATIO:
        return (
            "edit.not_found",
            f"Those lines aren't in `{path}`, and nothing close is: read it with `read` first.",
        )
    block = lines[best_at : best_at + size]
    shown = "\n".join(numbered(lines, best_at - NEAR_CONTEXT, best_at + size + NEAR_CONTEXT))
    if [b.strip() for b in block] == [w.strip() for w in want]:
        differ = [
            f"line {best_at + k + 1} starts with {_indent(b)}, and yours with {_indent(w)}"
            for k, (b, w) in enumerate(zip(block, want, strict=True))
            if b != w
        ]
        more = f", and {len(differ) - SAID_LINES} more" if len(differ) > SAID_LINES else ""
        return "edit.closest.indent", (
            f"Those lines are in `{path}` at line {best_at + 1}, indented otherwise: "
            f"{'; '.join(differ[:SAID_LINES])}{more}. Quote them as the file has them:\n{shown}"
        )
    lo = max(0, best_at - NEAR_CONTEXT)
    window = lines[lo : best_at + size + NEAR_CONTEXT]
    held = set(lines)
    differ = []
    for w in want:
        if w.strip() and w not in held:
            near = difflib.get_close_matches(w, window, 1, 0.0)
            if near:
                number = lo + window.index(near[0]) + 1
                differ.append(f"`{w.strip()}` is line {number}'s `{near[0].strip()}`")
            else:
                differ.append(f"`{w.strip()}` isn't there")
    said = f" Of yours, {'; '.join(differ[:SAID_LINES])}." if differ else ""
    return "edit.closest", (
        f"Those lines aren't in `{path}`.{said} The closest block starts at line {best_at + 1}:"
        f"\n{shown}"
    )


def _indent(line: str) -> str:
    """A line's leading whitespace, said."""
    lead = line[: len(line) - len(line.lstrip())]
    if not lead:
        return "no indent"
    if set(lead) == {" "}:
        return f"{len(lead)} space{'s' if len(lead) > 1 else ''}"
    return f"`{lead!r}`"


def _apart(lines: list[str], want: list[str]) -> list[int] | None:
    """Where each line of `want` is, if every one is in the file in order and near the others,
    but not together: the model left lines out of the middle. None otherwise."""
    if len(want) < 2:
        return None
    span = len(want) + APART_SLACK
    for i, line in enumerate(lines):
        if line != want[0]:
            continue
        found, j = [i], i + 1
        for w in want[1:]:
            while j < len(lines) and j < i + span and lines[j] != w:
                j += 1
            if j >= len(lines) or j >= i + span:
                break
            found.append(j)
            j += 1
        if len(found) == len(want):
            return found
    return None


#: The bench commands of one script named in its reply, at most.
INSIDE_SAID = 12


def _inside_said(inside: list[dict[str, Any]], more: int) -> str:
    """What a `run` reply gains where its script ran bench commands itself
    (mqucifer/print-shop#161): that each is recorded, and what each answered."""
    lines = [
        f"{len(inside)} bench command(s) ran inside this script, each recorded as a bench call "
        "of this call's, as if you'd called it. A `FAIL` inside a script is held as any failing "
        "check is, and a pass inside a script doesn't clear a held check: a `bench` call does. "
        "For a list of fixes to a piece map, `bench pieces fix MAP STEPS` runs them in one call."
    ]
    for one in inside[:INSIDE_SAID]:
        record = one["record"] or {}
        answered = record.get("verdict") or "no answer could be read"
        lines.append(f"- `{' '.join(one['argv'])}`: {answered}")
    if len(inside) > INSIDE_SAID:
        lines.append(f"- and {len(inside) - INSIDE_SAID} more, each in its saved file")
    if more:
        lines.append(
            f"The script ran {more} bench commands, and only the first {len(inside)} are "
            "recorded."
        )
    return "\n".join(lines)


def parse(raw: Any) -> Any:
    """The call's arguments: an object from its JSON text, or what was sent if it isn't JSON."""
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw) if isinstance(raw, str) and raw.strip() else {}
    except ValueError:
        return raw


def recorded(text: str, directory: Path) -> dict[str, Any] | None:
    """The JSON a bench answer says it saved, read from the host through the walk."""
    found = SAVED.search(text)
    if found is None:
        return None
    path = f"{found.group(1)}.json"
    if inside(directory, path) is None:
        return None
    try:
        record = json.loads(read_inside(directory, path))
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


class WorkTools:
    """The tools over one run's working directory."""

    def __init__(
        self, work: Path, box: Box, desk: Desk, work_limit_bytes: int = 40 * 10**9
    ) -> None:
        self.work = work
        self.box = box
        self.desk = desk
        self.work_limit_bytes = work_limit_bytes
        # The call each tool call is part of: the run sets it, as the ledger numbers calls.
        self.at_call: Callable[[], int] = lambda: 0
        # Each text file as the model last had it whole (its `write`, a whole `read`, or an
        # `edit` of what it had), and at which call; as the harness last saw it; and the last
        # change the model wasn't shown, by call and what made it (mqucifer/print-shop#39).
        self.known: dict[str, tuple[str, int]] = {}
        self.observed: dict[str, str | None] = {}
        self.changed_by: dict[str, tuple[int, str]] = {}
        self.use(toolsets.EVERY)

    def use(self, toolset: Toolset, in_start: tuple[str, ...] | None = None) -> None:
        """A run's toolset: its bench commands, what its needs may measure, and its skills.
        `in_start` names the required skills the conversation's first message gives whole, where
        it was built with another toolset, a run resumed onto its base kind's
        (mqucifer/print-shop#445): its toolset's own required skills otherwise."""
        self.toolset = toolset
        self.specs = specs(toolset)
        self.accepted = {s["function"]["name"]: s["function"]["parameters"] for s in self.specs}
        self.skills = skills.located(toolset.skills)
        self.in_start = frozenset(toolset.required if in_start is None else in_start)

    def only(self, names: tuple[str, ...], *more: dict[str, Any]) -> None:
        """From here on, only these tools, and any `more` the run gives: after the approval, the
        after-action review reads and writes its review, and nothing changes the part."""
        chosen = [s for s in specs(self.toolset) if s["function"]["name"] in names]
        self.specs = chosen + list(more)
        self.accepted = {s["function"]["name"]: s["function"]["parameters"] for s in self.specs}

    def call(self, name: Any, raw: Any) -> Judged:
        args = parse(raw)
        for key in ("run", "try", "end_checks", "again"):
            # Sent as text, as `cad_eval`'s V5 model sent `run`, it's read as the boolean it names.
            if isinstance(args, dict) and isinstance(args.get(key), str):
                said = args[key].strip().lower()
                if said in BOOLEAN_TEXT:
                    args = {**args, key: BOOLEAN_TEXT[said]}
        for key in (
            "needs",
            "variants",
            "glass",
            "groups",
            "looks",
            "why_changed",
            "against_note",
            "marks",
            "ways",
            "overlap",
            "lessons",
            "scores",
            "parts",
            "joins",
            "descriptions",
            "look",
            "pictures",
        ):
            # A list sent as its JSON text is read as the list.
            if isinstance(args, dict) and isinstance(args.get(key), str):
                with contextlib.suppress(ValueError):
                    args = {**args, key: json.loads(args[key])}
        args, slip = self._json_text(name, args)
        if slip is not None:
            return slip
        if name == "done" and name in self.accepted and isinstance(args, dict) and "again" in args:
            again = self._done_again(args)
            if isinstance(again, Judged):
                return again
            args = again
        bad = self._well_formed(name, args)
        if bad is not None:
            return bad
        if name in DESK:
            found: Judged = getattr(self.desk, name)(args)
            return found
        answered: Judged = getattr(self, f"_{name}")(args)
        if name in CHANGERS:
            self._observe(name, args)
        return answered

    # What the model last had of each file, and what changed it since

    def _hash(self, path: str) -> str | None:
        try:
            return paths.content_hash(path, read_bytes_inside(self.work, path))
        except (Outside, OSError):
            return None

    def _had(self, path: str, text: str) -> None:
        """The model has this file whole, as it now is."""
        digest = paths.content_hash(path, text.encode())
        self.known[path] = (digest, self.at_call())
        self.observed[path] = digest
        self.changed_by.pop(path, None)

    def given(self, path: str, most: int) -> str | None:
        """A text file's whole text, given the model outside a `read`, as a compaction gives the
        main script (mqucifer/print-shop#527): the model has it whole from here, as after a
        whole `read`. None where it isn't a text file inside the directory, or is over `most`
        characters."""
        try:
            text = read_inside(self.work, path)
        except (Outside, OSError, UnicodeDecodeError):
            return None
        if len(text) > most:
            return None
        self._had(path, text)
        return text

    def _observe(self, name: str, args: dict[str, Any]) -> None:
        """After a call that runs something: each file the model had that's now otherwise, and
        what changed it. A `write` or `edit` of the file itself has already said."""
        what = {
            "run": f"`run` of `{args.get('path')}`",
            "bench": f"`bench {args.get('command')}`",
        }.get(name, f"the run after your `{name}` of `{args.get('path')}`")
        for path, was in self.observed.items():
            now = self._hash(path)
            if now != was:
                self.observed[path] = now
                self.changed_by[path] = (self.at_call(), what)

    def _since(self, path: str, text: str) -> str:
        """What the model's told when its lines aren't in a file: that the file has changed since
        it last had it whole, and what changed it, if so."""
        had = self.known.get(path)
        if had is None or had[0] == paths.content_hash(path, text.encode()):
            return ""
        by = self.changed_by.get(path)
        if by is None:
            return (
                f"`{path}` has changed since you last had it whole, at call {had[1]}: "
                "`read` it before you edit it again.\n\n"
            )
        return (
            f"`{path}` has changed since you last had it whole, at call {had[1]}: call {by[0]}'s "
            f"{by[1]} changed it. `read` it before you edit it again.\n\n"
        )

    def _json_text(self, name: Any, args: Any) -> tuple[Any, Judged | None]:
        """A list or an object sent as a string holding its JSON: read as that value where it
        can be, and refused by its name where it can't (mqucifer/print-shop#145).

        Read, as what's meant is plain and a refusal would cost a call for a slip of quoting:
        the string that parses as the kind its field takes is that value, for every tool's
        fields. And a string that holds its field's value and then the call's other fields, as
        an eval's `breakdown` did (`"parts": "[...], \"joins\": [...], \"look\": [...]}"`,
        refused as needing `joins` and `look`), is read as those fields, where they're this
        tool's and weren't also sent. Anything else in a field that takes a list or an object
        is refused saying it's a string holding JSON, and to send the value itself, before the
        call is said to lack a field it did send."""
        spec = self.accepted.get(name) if isinstance(name, str) else None
        if spec is None or not isinstance(args, dict):
            return args, None
        properties = spec["properties"]
        for key in [k for k in args if k in properties]:
            kind = properties[key].get("type")
            value = args[key]
            if kind not in ("array", "object") or not isinstance(value, str):
                continue
            wanted = TYPES[kind]
            read: Any = None
            with contextlib.suppress(ValueError):
                read = json.loads(value)
            if isinstance(read, wanted):
                args = {**args, key: read}
                continue
            spilled: Any = None
            with contextlib.suppress(ValueError):
                spilled = json.loads(f"{{{json.dumps(key)}: {value}")
            if (
                isinstance(spilled, dict)
                and isinstance(spilled.get(key), wanted)
                and all(k in properties for k in spilled)
                and not any(k in args for k in spilled if k != key)
            ):
                args = {**args, **spilled}
                continue
            a, shape = ("a list", "[...]") if kind == "array" else ("an object", "{...}")
            holds = "a string holding JSON" if value.strip()[:1] in "[{" else "a string"
            said = (
                f"`{name}` wasn't run: `{key}` is {holds}, and it takes {a}. Send the value "
                f'itself, `"{key}": {shape}`, not its text in quotes, `"{key}": "{shape}"`.'
            )
            return args, Judged(str(name), "ill_typed", said, "json_text")
        return args, None

    def _done_again(self, args: dict[str, Any]) -> dict[str, Any] | Judged:
        """`done` with `"again": true`: the latest well-formed `done`'s arguments, the run keeps
        them, with any given beside it in place of its own (mqucifer/print-shop#417). On a design
        run the model re-read a long arguments file after each compaction to call `done` again.
        What comes of it is checked as any `done` is."""
        rest = {k: v for k, v in args.items() if k != "again"}
        if args["again"] is not True:
            if args["again"] is False:
                return rest
            said = '`done` wasn\'t run: `again` is true, to send the kept arguments again.'
            return Judged("done", "ill_typed", said, "type")
        kept = self.desk.done_kept()
        if not kept:
            said = (
                "`done` wasn't run: no earlier `done` has its arguments kept, so `again` has "
                "nothing to send. Send them whole, once: they're kept from then on."
            )
            return Judged("done", "failed", said, "nothing_again")
        return {**kept, **rest}

    def _well_formed(self, name: Any, args: Any) -> Judged | None:
        """The AST category: crew's `check_arguments` over these tools, then BFCL's type check."""
        shown = str(name)
        spec = self.accepted.get(name) if isinstance(name, str) else None
        if spec is None:
            tools = ", ".join(self.accepted)
            return Judged(shown, "malformed", f"There's no tool `{shown}`: {tools}.", "no_tool")
        if not isinstance(args, dict):
            said = f"`{shown}` wasn't run: its arguments aren't a JSON object."
            return Judged(shown, "malformed", said, "not_an_object")
        takes = ", ".join(f"`{a}`" for a in spec["properties"])
        unknown = [a for a in args if a not in spec["properties"]]
        if unknown:
            named = ", ".join(f"`{a}`" for a in unknown)
            said = f"`{shown}` wasn't run: it doesn't take {named}. It takes {takes}."
            said += self._taken_by(shown, unknown) + _goes_in(shown, unknown)
            return Judged(shown, "malformed", said, "unknown")
        missing = [a for a in spec.get("required", []) if a not in args]
        if missing:
            named = ", ".join(f"`{a}`" for a in missing)
            said = f"`{shown}` wasn't run: it needs {named}. It takes {takes}."
            return Judged(shown, "malformed", said, "missing")
        properties = spec["properties"]
        wrong = [
            k
            for k, v in args.items()
            if not isinstance(v, TYPES.get(properties[k].get("type", ""), object))
            or (properties[k].get("type") in ("number", "integer") and isinstance(v, bool))
        ]
        if wrong:
            said = ", ".join(f"`{k}` must be a {properties[k]['type']}" for k in wrong)
            return Judged(shown, "ill_typed", f"`{shown}` wasn't run: {said}.", "type")
        return None

    def _taken_by(self, shown: str, unknown: list[str]) -> str:
        """Which other tool on offer takes each argument this one doesn't: on the runs, `says`
        went to `ask`, where it's `send_ask`'s (mqucifer/print-shop#54)."""
        said = []
        for arg in unknown:
            others = [n for n, s in self.accepted.items() if n != shown and arg in s["properties"]]
            if others:
                tools = " and ".join(f"`{n}`" for n in others)
                said.append(f"`{arg}` is {tools}'s{self._after(shown, others)}")
        return f" {'; '.join(said)}." if said else ""

    @staticmethod
    def _after(shown: str, others: list[str]) -> str:
        """A tool that comes after this one, said so: `send_ask` sends what `ask` drew."""
        if shown == "ask" and others == ["send_ask"]:
            return ", which sends the sheet once `ask` has drawn it"
        return ""

    @staticmethod
    def _failed(name: str, why: str, reply: str) -> Judged:
        return Judged(name, "failed", reply, why)

    def _not_a_path(self, name: str, key: str) -> Judged:
        said = f"`{key}` is a file's path, of at most {paths.MAX_PATH} characters on one line."
        return self._failed(name, "not_a_path", said)

    def _existing(self, name: str, args: dict[str, Any], key: str = "path") -> Judged | None:
        if not a_path(args[key]):
            return self._not_a_path(name, key)
        target = inside(self.work, args[key])
        if target is None:
            reply = "Only files inside your directory, and never through a link."
            return self._failed(name, "outside", reply)
        if not target.is_file():
            return self._failed(name, "no_file", f"There's no file {args[key]}.")
        return None

    def _run_after(self, name: str, args: dict[str, Any]) -> tuple[str | None, Judged | None]:
        """The script a `write` or `edit` runs after: the file itself for `true`, a path as given,
        none otherwise; or why it can't be done, before anything is changed."""
        script = args.get("run_script")
        if script is not None:
            if script != args["path"]:
                missing = self._existing(name, args, "run_script")
                if missing is not None:
                    return None, missing
            return str(script), None
        return (args["path"], None) if args.get("run") is True else (None, None)

    def _then_run(self, name: str, said: str, script: str | None) -> Judged:
        if script is None:
            return Judged(name, "ok", said)
        ran = self._run({"path": script})
        return Judged(name, "ok", f"{said}\n\nRan {script}: {ran.reply}")

    def _write(self, args: dict[str, Any]) -> Judged:
        if not a_path(args["path"]):
            return self._not_a_path("write", "path")
        outside = "Write only inside your directory, and never through a link."
        if inside(self.work, args["path"]) is None:
            return self._failed("write", "outside", outside)
        if len(args["content"]) > MAX_CONTENT:
            said = f"A file is at most {MAX_CONTENT} characters."
            return self._failed("write", "too_large", said)
        script, wrong = self._run_after("write", args)
        if wrong is not None:
            return wrong
        try:
            paths.write_inside(self.work, args["path"], args["content"])
        except Outside:
            return self._failed("write", "outside", outside)
        except OSError as exc:
            return self._failed("write", "not_written", f"It couldn't be written: {exc}")
        self._had(str(args["path"]), args["content"])
        said = f"Wrote {args['path']} ({len(args['content'])} characters)."
        return self._then_run("write", said, script)

    def _edit(self, args: dict[str, Any]) -> Judged:
        if not a_path(args["path"]):
            return self._not_a_path("edit", "path")
        target = inside(self.work, args["path"])
        if target is None or not target.is_file():
            reply = f"There's no file `{args['path']}`: `write` makes a new one."
            return self._failed("edit", "edit.no_file", reply)
        script, wrong = self._run_after("edit", args)
        if wrong is not None:
            return wrong
        outside = "Only files inside your directory, and never through a link."
        try:
            text = read_inside(self.work, args["path"])
        except Outside:
            return self._failed("edit", "outside", outside)
        except (OSError, UnicodeDecodeError):
            return self._failed("edit", "not_text", f"`{args['path']}` isn't a text file.")
        old, new = _trim(args["old"]), _trim(args["new"])
        refused = refusal(args["path"], text, old, new)
        if refused is not None:
            since = self._since(str(args["path"]), text) if refused[0] in MISSED else ""
            detail = {"changed_since": self.changed_by.get(str(args["path"]))} if since else {}
            return Judged("edit", "failed", since + refused[1], refused[0], detail=detail)
        lines = text.splitlines()
        want = old.split("\n")
        i = next(k for k in range(len(lines)) if lines[k : k + len(want)] == want)
        changed = lines[:i] + (new.split("\n") if new else []) + lines[i + len(want) :]
        after = "\n".join(changed) + ("\n" if text.endswith("\n") else "")
        broken = ""
        if args["path"].endswith(".py"):
            error = _parse_error(after)
            if error is not None and _parse_error(text) is None:
                reply = (
                    f"Your changes have NOT been applied: `{args['path']}` would stop parsing "
                    f"({error[0]}, line {error[1]}).\n\nThe lines as they would have been:\n"
                    f"{changed_lines(text, after)}\n\nThe lines as they are:\n"
                    f"{changed_lines(text, after, side='old')}"
                )
                return self._failed("edit", "edit.parse_guard", reply)
            if error is not None:
                broken = f" It doesn't parse: {error[0]} on line {error[1]}."
        try:
            paths.write_inside(self.work, args["path"], after)
        except Outside:
            return self._failed("edit", "outside", outside)
        except OSError as exc:
            return self._failed("edit", "not_written", f"It couldn't be written: {exc}")
        path = str(args["path"])
        if self.known.get(path, ("",))[0] == paths.content_hash(path, text.encode()):
            self._had(path, after)
        else:
            self.observed[path] = paths.content_hash(path, after.encode())
        said = f"Replaced lines in `{args['path']}`.{broken}\nIt now reads:\n"
        return self._then_run("edit", said + changed_lines(text, after), script)

    def _read(self, args: dict[str, Any]) -> Judged:
        """A file's lines, numbered, or a picture: the model's own copy of its script, whatever
        compaction has done to the conversation."""
        missing = self._existing("read", args)
        if missing is not None:
            return missing
        path = str(args["path"])
        suffix = Path(path).suffix.lower()
        if suffix in PICTURES:
            return self._picture(path)
        if suffix in GEOMETRY:
            reply = f"`{path}` is geometry: `bench info` or `bench render` will answer about it."
            return self._failed("read", "not_text", reply)
        outside = "Only files inside your directory, and never through a link."
        try:
            text = read_inside(self.work, path)
        except Outside:
            return self._failed("read", "outside", outside)
        except (OSError, UnicodeDecodeError):
            return self._failed("read", "not_text", f"`{path}` isn't a text file.")
        lines = text.splitlines()
        start = max(1, int(args.get("start") or 1))
        end = min(
            len(lines), int(args.get("end") or start + READ_LINES - 1), start + READ_LINES - 1
        )
        shown = "\n".join(numbered(lines, start - 1, end))
        head = f"`{path}`, lines {start}-{end} of {len(lines)}:"
        more = f"\n(more: `start` {end + 1})" if end < len(lines) else ""
        whole = start == 1 and end >= len(lines)
        if whole:
            self._had(path, text)
        return Judged("read", "ok", f"{head}\n{shown}{more}", detail={"whole": whole})

    def _picture(self, path: str) -> Judged:
        """A picture to show the model, made ready in the container, so the Mac never parses it."""
        out = f".pictures/{time.monotonic_ns()}.png"
        done = self.box.helper("picture", [path, out])
        for line in reversed(done.output.splitlines()):
            if line.startswith(picture_module.MARK):
                said = json.loads(line[len(picture_module.MARK) :])
                if "error" in said:
                    reply = f"`{path}` didn't open as a picture: {said['error']}"
                    return self._failed("read", "not_a_picture", reply)
                try:
                    image = base64.b64encode(read_bytes_inside(self.work, out)).decode()
                except OSError:
                    break
                size = "x".join(str(n) for n in said["size"])
                shown = "x".join(str(n) for n in said["shown"])
                reply = f"`{path}` is {size} px, shown at {shown}, in a message of its own."
                return Judged("read", "ok", reply, images=[(path, image)])
        return self._failed("read", "unfinished", f"`{path}` couldn't be shown (exit {done.code}).")

    def _run(self, args: dict[str, Any]) -> Judged:
        missing = self._existing("run", args)
        if missing is not None:
            return missing
        done = self.box.python(args["path"])
        self.check_size()
        dropped = f"\n({done.dropped} bytes of its output before this were dropped)"
        reply = (
            f"exit {done.code} after {done.seconds}s\n{done.output[-RUN_TAIL:]}"
            f"{dropped if done.dropped else ''}"
        )
        if done.code != 0:
            hinted = self._hint(done.output)
            reply += f"\n\n{hinted}" if hinted else ""
        # The bench commands the script ran itself, each recorded as a bench call before the
        # held checks are said, so a `FAIL` among them is held from this reply on.
        inside = [one for one in done.benched if one["argv"]]
        more = sum(int(one.get("more", 0)) for one in done.benched)
        if inside:
            self.desk.script_benched(inside)
            reply += f"\n\n{_inside_said(inside, more)}"
        # A part file whose last `thin` failed, and each check whose latest try failed, said
        # until it passes (`unprintable.py`, `holding.py`).
        unprinted = self.desk.standing_said()
        reply += f"\n\n{unprinted}" if unprinted else ""
        detail: dict[str, Any] = {"code": done.code, "seconds": done.seconds}
        if inside:
            detail["bench_inside"] = [
                {
                    "command": " ".join(one["argv"]),
                    "exit": one["code"],
                    "verdict": (one["record"] or {}).get("verdict"),
                }
                for one in inside
            ]
        return Judged("run", "ok", reply, detail=detail)

    def check_size(self) -> None:
        """/work is a folder on the Mac with no quota of its own."""
        size = paths.size_of(self.work)
        if size > self.work_limit_bytes:
            raise WorkFull(f"the working directory is {size} bytes: {self.work_limit_bytes} limit")

    def _hint(self, output: str) -> str:
        """For a run's last AttributeError, where the name is, from what's installed."""
        found = list(NO_ATTRIBUTE.finditer(output))
        if not found:
            return ""
        last = found[-1]
        owner = last.group(1) or last.group(2) or last.group(3)
        done = self.box.helper("hint", [owner, last.group(4)])
        for line in reversed(done.output.splitlines()):
            if line.startswith(hint_module.MARK):
                said = json.loads(line[len(hint_module.MARK) :])
                return "" if "error" in said else hint_module.said(said)
        return ""

    def _bench(self, args: dict[str, Any]) -> Judged:
        """Any bench command, its plain text going back. `render`'s and `layout`'s pictures
        reach the model."""
        try:
            argv = shlex.split(args["command"])
        except ValueError as exc:
            return self._failed("bench", "not_a_command", f"`command` can't be read: {exc}")
        argv = argv[1:] if argv[:1] == ["bench"] else argv
        if not argv:
            return self._failed("bench", "not_a_command", "`command` names a bench command.")
        refused = self._not_in_toolset(argv[0]) or self.desk.bench_refused(argv)
        if refused is not None:
            return refused
        done = self.box.bench(argv)
        self.check_size()
        record = recorded(done.output, self.work)
        nudged = self.desk.bench_said(argv, done, record)
        text = done.output
        if len(text) > BENCH_CHARS:
            text = f"{text[:BENCH_CHARS]}\n(cut here: the whole answer is in the saved file)"
        images = self._rendered(record) if done.code in (0, 1) else []
        detail: dict[str, Any] = {"code": done.code, "seconds": done.seconds}
        reply = f"exit {done.code}\n{text}"
        if nudged and nudged.get("lead"):
            # A fixed need's check at other settings: said before the bench's own answer, so its
            # verdict isn't read as the requirement's (mqucifer/print-shop#37).
            reply = f"exit {done.code}\n{nudged['lead']}\n\n{text}"
        if nudged:
            # A need's check run with other arguments, or one that keeps failing: lines in its
            # reply, never a limit (`nudge.py`).
            reply += f"\n\n{nudged['said']}" if nudged["said"] else ""
            detail.update(nudged["detail"])
        return Judged("bench", "ok", reply, images=images, detail=detail)

    def _not_in_toolset(self, command: str) -> Judged | None:
        """A command of another kind's toolset, which this run hasn't loaded."""
        if command not in COMMANDS or command in self.toolset.commands:
            return None
        home = toolsets.homes(command)
        kind = toolsets.said_in(home) if home else "no toolset of this run's"
        mine = ", ".join(f"`{c}`" for c in self.toolset.commands)
        reply = (
            f"`{command}` is in {kind}, and this run's is {self.toolset.title}: a request's "
            f"`## Kind` loads a kind's commands. This run's are {mine}."
        )
        return self._failed("bench", "not_in_toolset", reply)

    def _rendered(self, record: dict[str, Any] | None) -> list[tuple[str, str]]:
        """The picture a `render` wrote: its sheet, if it made one, or its one view. `layout`'s
        one picture, its pieces labelled, comes the same way (mqucifer/print-shop#61), and so
        does a `pieces trace`'s or `pieces check`'s, the map with each piece numbered and each
        rule break marked (mqucifer/print-shop#152)."""
        if not record or record.get("command") not in ("render", "layout", "pieces"):
            return []
        files = [str(f) for f in record.get("files") or [] if str(f).endswith(".png")]
        sheets = [f for f in files if f.endswith("-sheet.png")]
        chosen = sheets[-1] if sheets else (files[0] if files else None)
        if chosen is None or inside(self.work, chosen) is None:
            return []
        try:
            return [(chosen, base64.b64encode(read_bytes_inside(self.work, chosen)).decode())]
        except OSError:
            return []

    def _skill(self, args: dict[str, Any]) -> Judged:
        found = self.skills.get(args["name"])
        if found is None:
            named = ", ".join(f"`{n}`" for n in self.skills)
            return self._failed("skill", "unknown", f"No skill `{args['name']}`: {named}.")
        # Which file it read, for the record of how a run finds its skills (`skill_reads`).
        if args["name"] in self.toolset.required and args["name"] in self.in_start:
            # Given whole in the start, where no compaction reaches: a second copy here would be
            # compacted to a note, and costs the room (mqucifer/print-shop#61). One the start
            # wasn't built with, a run resumed onto its base kind's toolset, is read here whole
            # (mqucifer/print-shop#445).
            said = (
                f"`{args['name']}` is in your first message, whole, between "
                f'`<skill name="{args["name"]}">` and `</skill>`. It stays there for the whole '
                "run, through every compaction: read it there."
            )
            return Judged("skill", "ok", said, detail={"file": found[2], "given": True})
        return Judged("skill", "ok", found[1], detail={"file": found[2]})

    def _lookup(self, args: dict[str, Any]) -> Judged:
        return self._search("lookup", args)

    def _docs(self, args: dict[str, Any]) -> Judged:
        return self._search("docs", args)

    def _search(self, name: str, args: dict[str, Any]) -> Judged:
        if not args["query"].strip() or len(args["query"]) > paths.MAX_PATH:
            reply = f"`query` is a name or some words, of at most {paths.MAX_PATH} characters."
            return self._failed(name, "not_a_query", reply)
        page = args.get("page", 1)
        if page < 1:
            return self._failed(name, "not_a_page", "`page` is a page number, from 1.")
        request = {"tool": name, "query": args["query"], "page": page}
        done = self.box.helper("search", [json.dumps(request)])
        for line in reversed(done.output.splitlines()):
            if line.startswith(search_module.MARK):
                return Judged(name, "ok", line[len(search_module.MARK) :])
        return self._failed(name, "unfinished", f"The {name} didn't finish (exit {done.code}).")
