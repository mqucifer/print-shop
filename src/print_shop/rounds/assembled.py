"""An assembly run finishes with its assembly file as its part (mqucifer/print-shop#310).

A piece of furniture is designed one part per run, each approved by the Sponsor. An **assembly
run** is then given the approved parts, under `references/`, and puts them together: its result
is an assembly file placing them, each unchanged, with its readings. It makes no new part. `done`
took only files the run made, and refused a given file as "given to you, which isn't printed"
(mqucifer/print-shop#191), so an assembly run could only invent a part, name the references, or
never finish.

**`part` may name the run's assembly file:** one JSON file, as `bench/assembly.py` reads it and
`--placed` takes it. `done` takes it when it places at least one file, and every file it places,
each part's `file` and its `with`, is a given reference that's the same file, by its hash, as it
was given. A placed file the run made, a file the run wrote under `references/`, or a given file
that changed is refused, naming it. So nothing the run made passes as a reference.

**Each given file's hash.** The run keeps each reference's sha256 at its start. A person may state
one too, on a line of the request or of a note that names the file in backticks, `part.step` or
`references/part.step`, beside its hash: 64 hex digits, or at least the first 12, which is a
prefix of it. A reference may be replaced while the run goes on, after the Sponsor approved a
changed part: the note that says so states the new file's hash, and from then on that's the hash
the file is held to. The latest stated hash holds, and with none stated, the start's. A file that
differs from its start, with no hash stated for it since, is refused as changed. A run from
before the start's hashes, with no hash stated, holds none, and is refused.

**Which run is one** (mqucifer/print-shop#365): marked by whoever started it or a person at a
resume, or a request whose `## Kind` names an assembly as a qualifier, `furniture-assembly`, or a
run whose latest breakdown names only given parts (`Run._assembly_run_by`). A given file is never
read for printing: the reply names the placed parts' approving runs, and each other given file, a
stand-in say, as not read either.

**The run that approved each.** The line that states a file's hash may say `approved in <run>`,
and a fact named for the file may too. Where neither names a run, it's said: "approved run not
named". It's a record, and it decides nothing.
"""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from print_shop.rounds import paths
from print_shop.rounds.needs import GEOMETRY

REFERENCES = "references/"
#: The fewest hex digits a stated hash has: 48 bits, plenty against an accident.
SHORTEST = 12
#: The fewest given parts an assembly places: one alone is no assembly.
FEWEST = 2
#: A file named in backticks, as a request or a note names a given part.
NAMED = re.compile(r"`(?P<name>[^`\s]+)`")
#: A stated hash: 12 to 64 hex digits standing alone.
HEX = re.compile(r"(?<![0-9A-Za-z])(?P<hex>[0-9a-fA-F]{12,64})(?![0-9A-Za-z])")
#: The run that approved it, as a line names it.
APPROVED_IN = re.compile(r"approved in (?:the run )?`?(?P<run>[A-Za-z0-9][A-Za-z0-9._-]*)`?")
NOT_NAMED = "approved run not named"
#: A part named by its approval (`by_approval.NAMED`): its words aren't a stated hash.
BY_APPROVAL = re.compile(r"approved:\s*\S+")
#: Where a re-approval's hash is from, as a change says it (mqucifer/print-shop#452).
REAPPROVAL = "re-approval"
REQUEST = "request"
START = "start"


def sha(data: bytes) -> str:
    """A given file by its bytes: one byte changed is another file."""
    return hashlib.sha256(data).hexdigest()


def given_name(name: str) -> str:
    """A given file as the run names it, `references/<name>`."""
    plain = os.path.normpath(name.strip().removeprefix("/work/"))
    return plain if plain.startswith(REFERENCES) else f"{REFERENCES}{plain}"


def at_start(work: Path) -> dict[str, str]:
    """Each reference as it was given, by its hash: kept at the run's start."""
    folder = work / "references"
    return {
        f"{REFERENCES}{p.name}": sha(p.read_bytes())
        for p in sorted(folder.iterdir())
        if p.is_file() and not p.is_symlink()
    }


@dataclass(frozen=True)
class Stated:
    """A hash a person stated for a given file: where, and the line it was on."""

    file: str
    sha: str
    source: str
    line: str
    approved_in: str | None = None
    note: str | None = None


def stated_in(text: str, source: str, note: str | None = None) -> list[Stated]:
    """Each line of `text` that names one geometry file in backticks beside one hash. A line
    that names several files or several hashes states none: it can't be told which is whose."""
    found: list[Stated] = []
    for raw in text.splitlines():
        names = [
            m.group("name")
            for m in NAMED.finditer(raw)
            if m.group("name").lower().endswith(GEOMETRY)
        ]
        # A run named by its approval, `approved: <run>`, isn't a hash (mqucifer/print-shop#452).
        plain = BY_APPROVAL.sub(" ", NAMED.sub(" ", raw))
        hexes = [m.group("hex") for m in HEX.finditer(plain)]
        if len(set(names)) != 1 or len(hexes) != 1:
            continue
        approved = APPROVED_IN.search(raw)
        found.append(
            Stated(
                given_name(names[0]),
                hexes[0].lower(),
                source,
                raw.strip(),
                approved.group("run").rstrip(".") if approved else None,
                note,
            )
        )
    return found


def stated(
    request: str, notes: list[str], taken: list[tuple[int, Stated]] | None = None
) -> dict[str, list[Stated]]:
    """Each given file's stated hashes, oldest first: the request's, then each note's, and each
    re-approval taken (mqucifer/print-shop#452) after the notes kept before it, by their count."""
    found: dict[str, list[Stated]] = {}
    keyed = [(0.0, one) for one in stated_in(request, REQUEST)]
    for k, note in enumerate(notes, 1):
        keyed += [(float(k), one) for one in stated_in(note, f"note {k}", note)]
    keyed += [(after + 0.5, one) for after, one in taken or []]
    every = [one for _, one in sorted(keyed, key=lambda pair: pair[0])]
    for one in every:
        found.setdefault(one.file, []).append(one)
    return found


@dataclass
class Given:
    """One file the assembly places, as `done` read it."""

    file: str
    sha: str | None
    expected: str | None
    source: str
    approved_in: str | None
    changes: list[dict[str, Any]] = field(default_factory=list)
    #: The approval it was taken by, where it's named by one (mqucifer/print-shop#452).
    approval: int | None = None
    named: str | None = None

    @property
    def same(self) -> bool:
        return bool(self.sha and self.expected and self.sha.startswith(self.expected))

    def approved_said(self) -> str:
        return _approved_said(self.plain())

    def plain(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Checked:
    """An assembly file as `done` read it: what it places, and what's wrong, each named."""

    assembly: str
    assembly_sha: str | None = None
    given: list[Given] = field(default_factory=list)
    empty: bool = False
    unread: str = ""
    not_given: list[str] = field(default_factory=list)
    crooked: list[str] = field(default_factory=list)
    changed: list[Given] = field(default_factory=list)

    @property
    def wrong(self) -> bool:
        return bool(
            self.empty or self.unread or self.not_given or self.crooked or self.changed
        )

    def files(self) -> list[str]:
        return [one.file for one in self.given]

    def plain(self) -> dict[str, Any]:
        return {
            "assembly": self.assembly,
            "assembly_sha": self.assembly_sha,
            "given": [one.plain() for one in self.given],
        }

    def too_few(self) -> str:
        """Why one placed part isn't an assembly."""
        named = ", ".join(f"`{f}`" for f in self.files()) or "nothing"
        return (
            f"`{self.assembly}` places {named}: an assembly puts {FEWEST} or more given parts "
            "together."
        )

    def refused(self) -> str:
        """Why `done` won't take it, each file named."""
        if self.unread:
            return f"`{self.assembly}` isn't an assembly file `done` can read: {self.unread}."
        if self.empty:
            return (
                f"`{self.assembly}` places nothing: an assembly file's `parts` each place a given "
                'file, {"name": "top", "file": "references/top.step", "layers": "z", "turn": '
                '[], "at": [0, 0, 0]}.'
            )
        lines = [f"`{self.assembly}` places files that aren't the given parts as they were given:"]
        for name in self.crooked:
            lines.append(
                f"- `{name}` isn't a plain path to a given file: it goes through `..` or a link, "
                "or isn't as written once cleaned. Name each given file as it is, "
                "`references/<name>`."
            )
        for name in self.not_given:
            lines.append(
                f"- `{name}` isn't given to you: an assembly in `part` places only the given "
                "references, unchanged. A file you made is printed, and is named in `part` "
                "itself."
            )
        for one in self.changed:
            if one.sha is None:
                lines.append(f"- `{one.file}` isn't there.")
            elif one.expected is None:
                lines.append(
                    f"- `{one.file}` has no hash held for it: neither the run's start nor a "
                    "person stated one, so it can't be told from a file you wrote."
                )
            else:
                lines.append(
                    f"- `{one.file}` has changed: it's {one.sha[:SHORTEST]}, and as given "
                    f"({one.source}) it's {one.expected[:SHORTEST]}. A given file is placed as it "
                    "was given."
                )
        return "\n".join(lines)


def _expected(
    file: str, start: dict[str, str] | None, said: list[Stated]
) -> tuple[str | None, str, list[dict[str, Any]]]:
    """The hash a given file is held to and where it's from: the latest stated, or the start's.
    And each hash stated for it, with its line and its note, oldest first."""
    expected = (start or {}).get(file)
    source = START if expected else ""
    changes: list[dict[str, Any]] = []
    for one in said:
        changes.append(
            {"sha": one.sha, "source": one.source, "line": one.line, "note": one.note,
             "was": expected}  # fmt: skip
        )
        expected, source = one.sha, one.source
    return expected, source, changes


def _approved_in(file: str, said: list[Stated], facts: dict[str, dict[str, Any]]) -> str | None:
    for one in reversed(said):
        if one.approved_in:
            return one.approved_in
    fact = facts.get(file) or facts.get(PurePosixPath(file).name) or {}
    found = APPROVED_IN.search(str(fact.get("text") or ""))
    return found.group("run").rstrip(".") if found else None


def check(
    where: Path,
    assembly: str,
    start: dict[str, str] | None,
    said: dict[str, list[Stated]],
    facts: dict[str, dict[str, Any]],
    approved: dict[str, dict[str, Any]] | None = None,
) -> Checked:
    """The assembly file in `where`, read for what it places: every file a given reference, each
    the same, by its hash, as it was given. A file taken by its approval says which
    (`approved`, mqucifer/print-shop#452)."""
    checked = Checked(assembly)
    try:
        raw = paths.read_bytes_inside(where, assembly)
        data = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError) as exc:
        checked.unread = str(exc)[:200] or type(exc).__name__
        return checked
    checked.assembly_sha = sha(raw)
    entries = data.get("parts") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        checked.unread = 'it has no `parts` list: {"parts": [{"name": ..., "file": ...}, ...]}'
        return checked
    placed = _named(entries, assembly)
    if not placed:
        checked.empty = True
        return checked
    for name in placed:
        if _crooked(where, name):
            # The bench opens the name as written, following links: what's hashed has to be
            # what it reads, so only a plain path is taken.
            checked.crooked.append(name)
            continue
        held = name in (start or {}) or name in said
        if not name.startswith(REFERENCES) or (start is not None and not held):
            # A file the run made, or wrote under `references/`: never given to it.
            checked.not_given.append(name)
            continue
        expected, source, changes = _expected(name, start, said.get(name, []))
        given = Given(
            name,
            _sha_of(where, name),
            expected,
            source,
            _approved_in(name, said.get(name, []), facts),
            changes,
        )
        taken = (approved or {}).get(name)
        if taken is not None:
            given.approved_in = str(taken["run"])
            given.approval = int(taken["approval"])
            given.named = str(taken["named"])
        checked.given.append(given)
        if not given.same:
            checked.changed.append(given)
    return checked


def _named(entries: list[Any], assembly: str) -> list[str]:
    """Each file the assembly places, each part's `file` and its `with`, as the bench opens it:
    beside the assembly file, by its words as written, nothing cleaned."""
    folder = posixpath.dirname(assembly)
    found: list[str] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        others = entry.get("with")
        for file in [entry.get("file"), *(others if isinstance(others, list) else [])]:
            if isinstance(file, str) and file:
                found.append(f"{folder}/{file}" if folder else file)
    return sorted(set(found))


def _crooked(where: Path, name: str) -> bool:
    """A placed path that isn't plain: not as it reads cleaned, through `..`, absolute, or
    through a link anywhere along it."""
    return name != posixpath.normpath(name) or paths.inside(where, name) is None


def _sha_of(where: Path, name: str) -> str | None:
    found = paths.inside(where, name)
    if found is None or found.is_symlink() or not found.is_file():
        return None
    return sha(paths.read_bytes_inside(where, name))


def is_assembly(name: str) -> bool:
    return name.strip().lower().endswith(".json")


#: Each file's reading by `in_work`, by its name: its size, its time, when it was read and what
#: it held, None if it isn't an assembly file. A file at the same size and time isn't read again,
#: unless it was changed within `RACY_NS` of that reading: a file system's times are coarse, and
#: a second write as long as the first, that soon after, can keep its time (git's racy entries).
Seen = dict[str, tuple[int, int, int, str | None]]
RACY_NS = 2_000_000_000


def in_work(work: Path, only: str | None = None, cache: Seen | None = None) -> dict[str, str]:
    """Each assembly file in the run's working directory, by what it places
    (mqucifer/print-shop#444): a JSON file outside what runs make, `scratch/` and `references/`,
    whose `parts` each give a `name`, a `file` and `layers`, as the bench reads a part, and place
    `FEWEST` or more given files, each a plain path to a file there under `references/`, and
    nothing else. `only`, the file `done` last named, is the one looked at where it's known.
    What it places is its parts and joints each as a set, with its keys sorted, so a file written
    again the same, spaced otherwise or its parts reordered, is the same; its `steps` keep their
    order, which is a deliverable. A file of readings, a note or a scratch placing isn't one."""
    found: dict[str, str] = {}
    names = [only] if only else [p.as_posix() for p in paths.walk_plain(work, skip_made=True)]
    for name in names:
        if not is_assembly(name) or name.startswith(REFERENCES) or paths.in_scratch(name):
            continue
        where = paths.inside(work, name)
        if where is None or where.is_symlink() or not where.is_file():
            continue
        stat = os.lstat(where)
        was = (cache or {}).get(name)
        if (
            was is not None
            and was[:2] == (stat.st_size, stat.st_mtime_ns)
            and stat.st_mtime_ns + RACY_NS < was[2]
        ):
            held = was[3]
        else:
            read_at = time.time_ns()
            held = _places(work, name)
            if cache is not None:
                cache[name] = (stat.st_size, stat.st_mtime_ns, read_at, held)
        if held is not None:
            found[name] = held
    return found


def _places(work: Path, name: str) -> str | None:
    """What the assembly file `name` places, as `in_work` compares it, or None if it isn't one."""
    try:
        data = json.loads(paths.read_bytes_inside(work, name).decode("utf-8"))
    except (OSError, ValueError):
        return None
    entries = data.get("parts") if isinstance(data, dict) else None
    if not isinstance(entries, list) or not entries:
        return None
    for entry in entries:
        if not isinstance(entry, dict) or not all(entry.get(k) for k in ("name", "file", "layers")):
            return None
    placed = _named(entries, name)
    if len(placed) < FEWEST:
        return None
    for file in placed:
        found = paths.inside(work, file)
        if (
            not file.startswith(REFERENCES)
            or _crooked(work, file)
            or found is None
            or found.is_symlink()
            or not found.is_file()
        ):
            return None
    joints = data.get("joints")
    kept = {
        **data,
        "parts": sorted(json.dumps(e, sort_keys=True) for e in entries),
        "joints": sorted(json.dumps(j, sort_keys=True) for j in joints)
        if isinstance(joints, list)
        else joints,
    }
    return sha(json.dumps(kept, sort_keys=True).encode("utf-8"))


# What's said


def not_read_on_given(checked: Checked, others: list[str] | None = None) -> str:
    """What the reply says of the printed-file readings, which aren't run on a given file: on
    the placed parts, and on each other given file, a stand-in say (mqucifer/print-shop#365)."""
    named = "; ".join(f"`{one.file}`, {one.approved_said()}" for one in checked.given)
    said = (
        "The printed-file readings, `thin`, the side on the bed, the downward faces and the "
        "glass checks, aren't run on the given parts: each was read in its own approved run "
        f"({named})."
    )
    rest = [name for name in others or [] if name not in checked.files()]
    if rest:
        listed = ", ".join(f"`{name}`" for name in rest)
        said += (
            f" Nor on the other given files, {listed}: each is given and not placed, such as a "
            "stand-in for a load, and isn't printed."
        )
    return said


def said(checked: Checked) -> list[str]:
    """The result, said: the assembly file and each given part, with its hash and the run that
    approved it, and each hash a note stated for it, with the note's line."""
    return _placing(checked.assembly, checked.assembly_sha, [g.plain() for g in checked.given])


def recorded(assembly: str, assembly_sha: str | None, given: str) -> list[str]:
    """`record/ROUNDS.md`'s lines for a round's assembly, from its ledger row."""
    return _placing(assembly, assembly_sha, json.loads(given or "[]"))


def _placing(assembly: str, assembly_sha: str | None, files: list[dict[str, Any]]) -> list[str]:
    lines = [
        f"The result is an assembly of given parts: `{assembly}`, sha256 {assembly_sha}. "
        "It places:"
    ]
    for one in files:
        run = _approved_said(one)
        lines.append(f"- `{one['file']}`, sha256 {one['sha']}, as given ({one['source']}), {run}")
        for change in one.get("changes") or []:
            if str(change.get("source") or "").startswith(REAPPROVAL):
                lines.append(
                    f"  - its hash, {change['sha']}, taken from {change['source']}, where it "
                    f"was {change.get('was')}: \"{change['line']}\""
                )
            elif change.get("note"):
                lines.append(
                    f"  - its hash, {change['sha']}, stated in {change['source']}: "
                    f"\"{change['line']}\""
                )
    return lines


def _approved_said(one: dict[str, Any]) -> str:
    """The run that approved a given part: its approval too, where it was named by one."""
    if not one.get("approved_in"):
        return NOT_NAMED
    said = f"approved in `{one['approved_in']}`"
    if one.get("approval") is not None:
        said += f", approval {one['approval']}, named `approved: {one.get('named')}`"
    return said


#: The colours a given part is drawn in where the run gave it none: each its own.
COLOURS = ("blue", "orange", "green", "purple", "red", "teal", "gold", "pink", "brown", "navy")
NOT_IN_A_NAME = re.compile(r"[^A-Za-z0-9_-]+")


def row_name(checked: Checked, taken: list[str]) -> str:
    """The sheet's row for the placed whole: the assembly file's name."""
    name = NOT_IN_A_NAME.sub("_", PurePosixPath(checked.assembly).stem)[:24].strip("_")
    name = name or "assembly"
    return name if name not in taken else f"{name}-assembly"


def looks(checked: Checked, given: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
    """Each given part's look on the sheet: the run's colour for it, or one no other has, and a
    label with its name and its hash."""
    used = {str(look.get("colour")) for look in given.values()}
    spare = iter([c for c in COLOURS if c not in used])
    found: dict[str, dict[str, str]] = {}
    for one in checked.given:
        mine = given.get(one.file) or {}
        colour = mine.get("colour") or next(spare, "grey")
        label = (mine.get("label") or PurePosixPath(one.file).stem)[:18].strip()
        label = re.sub(r"[,=:\n]", " ", label)
        found[one.file] = {"colour": colour, "label": f"{label} {str(one.sha)[:SHORTEST]}"}
    return found


HEADING = "The result: an assembly of given parts"
PLACED_HEADING = "The given parts as placed, by the harness"
CHECK = "placed"


def placed_reading(numbers: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    """From `clearance`'s pairs: the pairs passing into each other, the pairs that can't be told,
    and the contacts."""
    into: list[str] = []
    unsure: list[str] = []
    contacts: list[str] = []
    for pair in numbers.get("pairs") or []:
        both = f"`{pair.get('a')}` and `{pair.get('b')}`"
        verdict = str(pair.get("verdict") or "")
        if verdict == "INTERFERE":
            into.append(f"{both} pass into each other")
        elif verdict in ("DISAGREE", "NO ANSWER"):
            unsure.append(f"{both}: {verdict}")
        elif verdict == "TOUCHING":
            contacts.append(f"{both} touch")
    return into, unsure, contacts
