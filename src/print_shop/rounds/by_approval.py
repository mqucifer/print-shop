"""An assembly names a part by its approval, and re-reads only what a re-approval touched
(mqucifer/print-shop#452).

An assembly run was given each approved part by its file and its sha256 (mqucifer/print-shop#311).
When one part was tweaked and approved again, the request had to be written again with the new
hash, and a new assembly run started, though nothing else had changed. Tweaks are routine (the
Sponsor, 2026-12-02: "Tweaks will always be needed"), so that was a fresh assembly run a tweak.

**A part named by its approval.** A line of the request that says `approved: <run>`, for that
run's latest approval, or `approved: <run>#<n>`, for its approval `n`, gives the run that
approval's part files: the one the line names in backticks, `` `apron.step` ``, or with none
named, every one. So does a part of an assembly file given at the start whose `approved` says
the same, its `file` the approval's file it means where the approval has several. At the start
the harness reads the approval in the ledger, takes each file as the clean run left it at the
approved round (`rounds/nnn/judged/`), held to what the approval row holds, copies it under
`references/` by its own name, and keeps the approval, the file and its sha256. A given assembly
file's entry is given its `file`, so the bench reads it as it is. An approval that isn't there,
was withdrawn, or whose file isn't as approved is refused at the start, naming it.

**The latest approval** is the highest-numbered one approved, neither withdrawn by a send-back
nor superseded by a tweak's. `#n` names one approval, which may be superseded, as it stands; a
withdrawn one is refused.

**A part approved again** (a tweak's approval, or one after a send-back) is taken when the
assembly run goes on, by a resume or a send-back: each part named by its latest approval is read
again, and where that's a newer approval its file under `references/` is replaced, its new hash
held from then on as a note's stated hash is, and the model and whoever resumed are told which
part, which approvals, both hashes and what changed: the tweak's change and regions, or the
decision's note. A part named `#n` stays as it was.

**Only what touches the changed part is read again** at the run's next `done`, where its assembly
file places the parts as it did at the round read before the re-approval (by its sha256). The
rest keep that round's reading, each said as kept:
- a bench need is read again where it names a given file whose bytes changed since, an assembly
  file other than its `--placed` one that places one, a file of the run's own that changed, or a
  file that isn't geometry; where its command isn't the one read then, or it didn't pass then;
  and always where it's a `load`: a load case reads the whole. A `fit-bed` of the whole assembly
  reads every joint, so it's read again where any part changed; one of a joint's own file of
  parts that didn't isn't.
- the harness's placed `clearance` reads only the pairs with a changed part (`--pairs-with`),
  and keeps the others' readings;
- a step's `fit-on` is read again where the part going on, or a part in place, changed.

A part named by its file and hash, the form before this, is read as before.
"""

from __future__ import annotations

import hashlib
import json
import posixpath
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from print_shop.rounds import paths
from print_shop.rounds.needs import GEOMETRY, Need, Reading
from print_shop.rounds.tweaks import Region

REFERENCES = "references/"
#: A part named by its approval: `approved: <run>` or `approved: <run>#<n>`.
NAMED = re.compile(
    r"(?P<tick>`?)approved:\s*`?(?P<run>[A-Za-z0-9][A-Za-z0-9._-]*?)\.?(?:#(?P<n>[0-9]+))?`?"
    r"(?=$|[\s,;.:)|\]])"
)
#: A file named in backticks, as a request names a given part.
TICKED = re.compile(r"`(?P<name>[^`\s]+)`")
REQUEST = "request"
#: The heading `done`'s reply says it under.
HEADING = "Re-approved since the round read before"
LOAD = "load"


class Unresolved(ValueError):
    """A part named by its approval that can't be taken: why, naming it."""


@dataclass(frozen=True)
class Named:
    """A part named by its approval: the run, the approval or None for its latest, the file of
    it meant or None for every one, and where it was named."""

    run: str
    n: int | None
    file: str | None
    source: str
    line: str

    @property
    def label(self) -> str:
        return f"{self.run}#{self.n}" if self.n is not None else self.run


def _named(match: re.Match[str]) -> tuple[str, int | None]:
    run = match.group("run").rstrip(".")
    n = match.group("n")
    return run, int(n) if n is not None else None


def in_request(text: str) -> list[Named]:
    """Each line of the request that names a part by its approval: beside a file in backticks,
    or itself in backticks, `` `approved: apron-2` ``, so a line of prose ("they're approved:
    don't change them") names none. A line naming two approvals, or two files beside one, can't
    be told which is whose, and is refused."""
    found: list[Named] = []
    for raw in text.splitlines():
        approvals = list(NAMED.finditer(raw))
        if not approvals:
            continue
        ticked = any(m.group("tick") for m in approvals)
        if not ticked and not any(
            m.group("name").lower().endswith(GEOMETRY) for m in TICKED.finditer(raw)
        ):
            continue
        if len(approvals) > 1:
            raise Unresolved(f"a line of the request names two approvals: {raw.strip()!r}")
        rest = NAMED.sub(" ", raw)
        files = list(
            dict.fromkeys(
                m.group("name")
                for m in TICKED.finditer(rest)
                if m.group("name").lower().endswith(GEOMETRY)
            )
        )
        if len(files) > 1:
            raise Unresolved(
                f"a line of the request names {len(files)} files beside one approval: "
                f"{raw.strip()!r}. Name one file a line"
            )
        run, n = _named(approvals[0])
        found.append(Named(run, n, files[0] if files else None, REQUEST, raw.strip()))
    return found


def in_assembly(data: Any, source: str) -> list[tuple[int, Named]]:
    """Each part of a given assembly file that names its approval, by its place in `parts`."""
    entries = data.get("parts") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return []
    found: list[tuple[int, Named]] = []
    for k, entry in enumerate(entries):
        if not isinstance(entry, dict) or "approved" not in entry:
            continue
        said = entry["approved"]
        match = NAMED.fullmatch(f"approved: {said}") if isinstance(said, str) else None
        if match is None:
            raise Unresolved(
                f"`{source}`'s part {entry.get('name') or k + 1} names its approval as "
                f"{said!r}: give it as \"<run>\" or \"<run>#<n>\""
            )
        run, n = _named(match)
        file = entry.get("file")
        found.append(
            (k, Named(run, n, str(file) if isinstance(file, str) and file else None, source,
                      json.dumps(entry, sort_keys=True)))  # fmt: skip
        )
    return found


@dataclass
class Approval:
    """One approval of a run, as the ledger holds it."""

    run: str
    n: int
    round: int
    decision: int
    files: dict[str, str]
    by: str = ""
    note: str = ""
    tweak: dict[str, Any] | None = None
    superseded: bool = False


def approvals(ledger: Any, run: str) -> tuple[list[Approval], dict[int, str]]:
    """Each approval of `run` that stands, oldest first, and why each other stop for approval
    doesn't: withdrawn, or never approved."""
    standing: list[Approval] = []
    not_standing: dict[int, str] = {}
    rows = ledger.rows(
        "SELECT a.n, a.round, a.part_hashes, a.tweak, d.id, d.decision, d.by, d.note, "
        "d.withdrawn_at, d.superseded_at FROM approvals AS a LEFT JOIN decisions AS d "
        "ON d.run = a.run AND d.approval = a.n AND d.decision = 'approved' "
        "WHERE a.run = ? ORDER BY a.n",
        run,
    )
    for row in rows:
        n = int(row["n"])
        if row["id"] is None:
            not_standing[n] = "it was never approved"
            continue
        if row["withdrawn_at"]:
            not_standing[n] = f"it was withdrawn at {row['withdrawn_at']}"
            continue
        standing.append(
            Approval(
                run,
                n,
                int(row["round"]),
                int(row["id"]),
                json.loads(row["part_hashes"] or "{}"),
                str(row["by"] or ""),
                str(row["note"] or ""),
                json.loads(row["tweak"]) if row["tweak"] else None,
                bool(row["superseded_at"]),
            )
        )
    return standing, not_standing


def approval_of(ledger: Any, run: str, n: int | None) -> Approval:
    """The approval `n` of `run`, or its latest that stands: refused naming why there's none."""
    standing, not_standing = approvals(ledger, run)
    if n is not None:
        for one in standing:
            if one.n == n:
                return one
        why = not_standing.get(n, "there's no such stop for approval")
        raise Unresolved(f"approval {n} of `{run}` doesn't stand: {why}")
    latest = [one for one in standing if not one.superseded]
    if not latest:
        if not standing and not not_standing:
            raise Unresolved(f"`{run}` has no approval in the ledger")
        raise Unresolved(f"`{run}` has no approval that stands")
    return latest[-1]


@dataclass
class Taken:
    """One file of an approval, taken as a given file."""

    file: str
    approved_file: str
    source_path: Path
    sha: str


def files_of(root: Path, approval: Approval, file: str | None) -> list[Taken]:
    """The approval's part files the name means, as the clean run left them at its round, each
    held to what the approval holds: refused where one isn't kept, or isn't as approved."""
    names = list(approval.files)
    if file is not None:
        wanted = file.removeprefix(REFERENCES)
        names = [
            name
            for name in names
            if name == wanted or PurePosixPath(name).name == PurePosixPath(wanted).name
        ]
        if len(names) != 1:
            held = ", ".join(f"`{name}`" for name in approval.files) or "nothing"
            raise Unresolved(
                f"approval {approval.n} of `{approval.run}` holds {held}: `{file}` names "
                f"{'none' if not names else 'several'} of them"
            )
    judged = root / approval.run / "rounds" / f"{approval.round:03}" / "judged"
    taken: list[Taken] = []
    for name in names:
        kept = paths.inside(judged, name) if judged.is_dir() else None
        if kept is None or kept.is_symlink() or not kept.is_file():
            raise Unresolved(
                f"`{name}` as approval {approval.n} of `{approval.run}` approved it isn't kept "
                f"in {judged}"
            )
        data = kept.read_bytes()
        if paths.content_hash(name, data) != approval.files[name]:
            raise Unresolved(
                f"`{name}` in {judged} isn't what approval {approval.n} of `{approval.run}` holds"
            )
        given = f"{REFERENCES}{PurePosixPath(name).name}"
        taken.append(Taken(given, name, kept, hashlib.sha256(data).hexdigest()))
    return taken


def held(named: Named, approval: Approval, one: Taken, at_call: int) -> dict[str, Any]:
    """What the run keeps of a part named by its approval: in its state and the ledger."""
    return {
        "named": named.label,
        "run": named.run,
        "pinned": named.n is not None,
        "approval": approval.n,
        "decision": approval.decision,
        "round": approval.round,
        "approved_file": one.approved_file,
        "sha": one.sha,
        "source": named.source,
        "line": named.line,
        "at_call": at_call,
    }


def said_approval(record: dict[str, Any]) -> str:
    return f"approval {record['approval']} of `{record['run']}`"


# A part approved again


@dataclass
class Change:
    """A part named by its latest approval, approved again since it was taken."""

    file: str
    was: dict[str, Any]
    now: dict[str, Any]
    what: str
    source_path: Path

    @property
    def same_bytes(self) -> bool:
        return bool(self.was["sha"] == self.now["sha"])

    def plain(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if k != "source_path"}


def _regions(regions: list[dict[str, Any]]) -> str:
    """A tweak's regions as its own start said them."""
    return "; ".join(Region.load(one).said() for one in regions)


def what_changed(approval: Approval) -> str:
    """What the new approval changed, in words: its tweak's change and regions, or its note."""
    tweak = approval.tweak
    if tweak:
        return (
            f"tweak {tweak.get('tweak')} of approval {tweak.get('of_approval')}, changing only "
            f"inside {_regions(tweak.get('regions') or [])}: {tweak.get('change')}"
        )
    note = f": {approval.note}" if approval.note else ", with no note"
    return f"approved again by {approval.by or 'a person'}{note}"


def reapproved(
    root: Path, ledger: Any, given: dict[str, dict[str, Any]], at_call: int
) -> list[Change]:
    """Each part named by its latest approval whose latest is now another: what to take."""
    found: list[Change] = []
    for file, was in sorted(given.items()):
        if was.get("pinned"):
            continue
        try:
            latest = approval_of(ledger, str(was["run"]), None)
        except Unresolved:
            # None stands: the one it holds was withdrawn, said by `withdrawn`.
            continue
        if latest.n == int(was["approval"]):
            continue
        named = Named(str(was["run"]), None, str(was["approved_file"]), str(was["source"]),
                      str(was["line"]))  # fmt: skip
        try:
            (one,) = files_of(root, latest, str(was["approved_file"]))
        except Unresolved as exc:
            raise Unresolved(
                f"`{file}` was named `approved: {was['run']}`, and {exc}: it can't be taken"
            ) from exc
        now = held(named, latest, one, at_call)
        found.append(Change(file, was, now, what_changed(latest), one.source_path))
    return found


#: Said where a given part's approval was withdrawn since it was taken.
WITHDRAWN_HEADING = "A given part's approval no longer stands"


def withdrawn(ledger: Any, given: dict[str, dict[str, Any]]) -> dict[str, str]:
    """Each part taken by an approval that no longer stands, pinned or not, by its file, naming
    why: a send-back after it withdrew it. Superseded by a tweak's approval, it still stands."""
    found: dict[str, str] = {}
    for file, held in sorted(given.items()):
        _, not_standing = approvals(ledger, str(held["run"]))
        why = not_standing.get(int(held["approval"]))
        if why is not None:
            found[file] = (
                f"`{file}` was taken as {said_approval(held)}, named `approved: "
                f"{held['named']}`, and {why}: that part isn't approved"
            )
    return found


#: What `done`'s reply leads with where it isn't met for one, placed or not: `approve` refuses
#: every part taken by an approval withdrawn since, so `done` is never met with one.
WITHDRAWN_DIDNT = "and a part it was given by an approval had that approval withdrawn."


def withdrawn_said(found: dict[str, str]) -> list[str]:
    """What `done`, a resume and an approval say of them, and what a person does."""
    return [
        f"## {WITHDRAWN_HEADING}",
        *[f"- {one}" for one in found.values()],
        "No `done` is met while the run is given it, placed or not, until its run is approved "
        "again, or the request names an approval that stands: a person's to do. Ask, or stop.",
    ]


def told(changes: list[Change], base: int | None) -> str:
    """What the model is told of the parts approved again: which, both hashes, and what changed,
    and what its next `done` reads again."""
    lines = [
        "A part you were given was approved again since you last read it. Its file under "
        "`references/` is the new one now, held to its new hash: no new request, and nothing for "
        "you to copy."
    ]
    for one in changes:
        lines.append(
            f"- `{one.file}`, named `approved: {one.now['run']}`: {said_approval(one.now)}, where "
            f"it was {said_approval(one.was)}. sha256 {one.was['sha']} before, {one.now['sha']} "
            f"now{' (the same bytes)' if one.same_bytes else ''}. What changed: {one.what}."
        )
    if base is not None:
        lines.append(
            f"At your next `done`, where your assembly file places the parts as it did at round "
            f"{base}, only what reads a changed part is read again: each need that reads it, every "
            "`load`, the placed pairs with it and each step it goes on in or onto. The rest keep "
            f"their reading from round {base}, each said as kept."
        )
    return "\n".join(lines)


# The next `done`: only what touches the changed part is read again


@dataclass
class Reread:
    """The first `done`s after a re-approval: each reading of the round read before it, kept
    where it touches no part that changed since, as `judge.check` asks it (`judge.Keeping`)."""

    base: int
    folder: Path
    assembly: str
    assembly_sha: str | None
    given: dict[str, str]
    #: The assembly file this `done` names.
    named: str | None = None
    readings: dict[str, dict[str, Any]] = field(default_factory=dict)
    commands: dict[str, str] = field(default_factory=dict)
    left: dict[str, str] = field(default_factory=dict)
    #: Whether the assembly places the parts as it did then, and the given files changed since,
    #: read once from what the clean run left.
    same: bool | None = None
    changed: list[str] = field(default_factory=list)
    why_not: str = ""
    kept_needs: dict[str, list[str]] = field(default_factory=dict)
    read_needs: dict[str, str] = field(default_factory=dict)
    kept_pairs: int = 0
    read_pairs: int = 0
    kept_steps: int = 0

    @classmethod
    def of(cls, rounds: Path, base: int, row: dict[str, Any]) -> Reread:
        folder = rounds / f"{base:03}"
        given = {str(g["file"]): str(g["sha"]) for g in json.loads(row["given"] or "[]")}
        found = cls(base, folder, str(row["assembly"]), row["assembly_sha"], given)
        judged = folder / "judgement.json"
        if judged.is_file():
            judgement = json.loads(judged.read_text(encoding="utf-8"))
            found.left = dict(judgement.get("left") or {})
            for one in judgement.get("readings") or []:
                record = folder / "readings" / f"{one['need']}.json"
                found.readings[str(one["need"])] = {
                    **one,
                    "record": json.loads(record.read_text(encoding="utf-8"))
                    if record.is_file()
                    else {},
                }
        followed = folder / "followed.json"
        if followed.is_file():
            found.commands = json.loads(followed.read_text(encoding="utf-8"))
        return found

    def read(self, judged: Path) -> bool:
        """Whether this `done` keeps anything: its assembly file the same as the round read
        before, by its bytes. The given files changed since are found here."""
        if self.same is not None:
            return self.same
        self.same = False
        assembly = self.named
        if assembly != self.assembly:
            self.why_not = (
                f"`done` names `{assembly}`, and round {self.base} read `{self.assembly}`"
            )
            return False
        found = paths.inside(judged, assembly)
        if found is None or not found.is_file():
            self.why_not = f"the clean run left no `{assembly}`"
            return False
        if hashlib.sha256(found.read_bytes()).hexdigest() != self.assembly_sha:
            self.why_not = f"`{assembly}` changed since round {self.base}, so it places otherwise"
            return False
        self.changed = sorted(
            file for file, sha in self.given.items() if _sha(judged, file) != sha
        )
        self.same = True
        return True

    def kept(self, need: Need, judged: Path, left: dict[str, str]) -> Reading | None:
        """A bench need's reading at the round read before, where it touches no part that
        changed since, or None where it's read again, with why in `read_needs`."""
        if not self.read(judged):
            self.read_needs[need.id] = self.why_not
            return None
        why = self._read_again(need, judged, left)
        if why:
            self.read_needs[need.id] = why
            return None
        before = self.readings[need.id]
        files = [*need.files(), *[w for w in _jsons(need) if w not in need.files()]]
        self.kept_needs[need.id] = files
        said = ", ".join(f"`{f}`" for f in files)
        record = dict(before.get("record") or {})
        if record:
            # Kept with this round too, so a later re-approval that keeps it again has it.
            kept = judged.parent / "readings"
            kept.mkdir(parents=True, exist_ok=True)
            (kept / f"{need.id}.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
        return Reading(
            need.id,
            "bench",
            True,
            f"kept as read at round {self.base}: it reads no part approved again since "
            f"({said}). It read: {before['why']}",
            before.get("exit"),
            str(before.get("verdict") or ""),
            before.get("value"),
            "",
            record,
        )

    def _read_again(self, need: Need, judged: Path, left: dict[str, str]) -> str:
        before = self.readings.get(need.id)
        if before is None or not before.get("passed"):
            return f"it wasn't read passing at round {self.base}"
        if self.commands.get(need.id) != need.command:
            return f"its command isn't the one read at round {self.base}"
        argv = need.argv()
        if argv and argv[0] == LOAD:
            return "a load case reads the whole, and is read again whenever a part changes"
        if argv and argv[0] == "params":
            return "`params` runs the script"
        files, jsons = need.files(), _jsons(need)
        if not files and not jsons:
            return "it names no file"
        placed = _flag(argv, "--placed")
        # A file named otherwise than plainly, `./references/a.step` or through a link, could be
        # a changed part under another spelling: read again, never kept.
        # So is one in another case, `references/BLOCK.step`, which a filesystem that ignores
        # case opens as the changed `references/block.step`: each is held to the folder's own
        # spelling, by the file's identity, and one that isn't there can't be told either.
        crooked = [f for f in [*files, *jsons] if _on_disk(judged, f) != f]
        if crooked:
            return (
                f"it names {_listed(crooked)} through `..` or a link, not as written once cleaned, "
                "not as the folder spells it, or not there, so it can't be told from a changed part"
            )
        for word in argv[1:]:
            if word.startswith("-") or word in files or word in jsons:
                continue
            if paths.inside(judged, word) is not None and (judged / word).is_file():
                return f"it reads `{word}`, which isn't geometry"
        changed = [f for f in files if f in self.changed]
        if changed:
            return f"it reads {_listed(changed)}, approved again since"
        own = [
            f
            for f in files
            if not f.startswith(REFERENCES) and left.get(f) != self.left.get(f)
        ]
        if own:
            return f"it reads {_listed(own)}, which changed since round {self.base}"
        for name in jsons:
            if _sha(judged, name) != _sha(self.folder / "judged", name):
                return f"it reads `{name}`, which changed since round {self.base}"
            if name == placed:
                # A placing: only the files the need reads are read, each where it sits.
                continue
            places = [f for f in self.changed if f in _placed_by(judged, name)]
            if places:
                return f"it reads `{name}`, which places {_listed(places)}, approved again since"
        return ""

    def pairs(self, numbers: dict[str, Any], before: dict[str, Any]) -> dict[str, Any]:
        """The placed reading's pairs: those read now, with a changed part, and each of the
        round read before's without one, kept."""
        now = list(numbers.get("pairs") or [])
        kept = [
            {**pair, "kept": self.base}
            for pair in before.get("pairs") or []
            if not self._touches(pair)
        ]
        self.kept_pairs, self.read_pairs = len(kept), len(now)
        return {**numbers, "pairs": [*now, *kept]}

    def _touches(self, pair: dict[str, Any]) -> bool:
        return any(_file_of(str(pair.get(k) or "")) in self._changed_names() for k in ("a", "b"))

    def _changed_names(self) -> set[str]:
        return {f for f in self.changed} | {PurePosixPath(f).name for f in self.changed}

    def plain(self) -> dict[str, Any]:
        return {
            "base": self.base,
            "same": self.same,
            "why_not": self.why_not,
            "changed": self.changed,
            "kept_needs": self.kept_needs,
            "read_needs": self.read_needs,
            "kept_pairs": self.kept_pairs,
            "read_pairs": self.read_pairs,
            "kept_steps": self.kept_steps,
        }


def _sha(where: Path, name: str) -> str | None:
    found = paths.inside(where, name) if where.is_dir() else None
    if found is None or found.is_symlink() or not found.is_file():
        return None
    return hashlib.sha256(found.read_bytes()).hexdigest()


def _on_disk(where: Path, name: str) -> str | None:
    """`name` as the folder spells it, each part as its folder lists the file it opens, or None
    where it leads out, through a link, or to nothing. Told by the file's identity, so a name in
    another case or Unicode form that opens the same file, as macOS's folders allow, is given
    the folder's spelling, and one that opens no file is None."""
    if paths.inside(where, name) is None:
        return None
    step, spelled = where, []
    for part in PurePosixPath(name).parts:
        try:
            if not (step / part).exists():
                return None
            same = [e.name for e in step.iterdir() if e.name == part]
            same = same or [e.name for e in step.iterdir() if e.samefile(step / part)]
        except OSError:
            return None
        if not same:
            return None
        spelled.append(same[0])
        step = step / same[0]
    return posixpath.join(*spelled) if spelled else None


def _jsons(need: Need) -> list[str]:
    return [w for w in need.argv()[1:] if not w.startswith("-") and w.lower().endswith(".json")]


def _flag(argv: list[str], flag: str) -> str | None:
    return argv[argv.index(flag) + 1] if flag in argv[:-1] else None


def _listed(files: list[str]) -> str:
    return ", ".join(f"`{f}`" for f in files)


def _placed_by(where: Path, assembly: str) -> set[str]:
    """Each file an assembly file places, as the bench opens it: beside the assembly file."""
    try:
        data = json.loads(paths.read_bytes_inside(where, assembly).decode("utf-8"))
    except (OSError, ValueError):
        return set()
    folder = posixpath.dirname(assembly)
    found: set[str] = set()
    for entry in data.get("parts") or [] if isinstance(data, dict) else []:
        if not isinstance(entry, dict):
            continue
        others = entry.get("with")
        for file in [entry.get("file"), *(others if isinstance(others, list) else [])]:
            if isinstance(file, str) and file:
                found.add(posixpath.normpath(posixpath.join(folder, file)))
    return found


def _file_of(piece: str) -> str:
    """The file a `clearance` pair's part is read from: `FILE`, `FILE as PART` or `FILE#2`."""
    name = piece.rsplit(" as ", 1)[0]
    return re.sub(r"#[0-9]+$", "", name)


def pairs_argv(argv: list[str], changed: list[str]) -> list[str]:
    """The harness's placed `clearance`, reading only the pairs with a changed part."""
    return [*argv, "--pairs-with", *changed] if changed else argv


def said(reread: Reread, changes: list[dict[str, Any]]) -> list[str]:
    """What `done`'s reply and the stop say of it: each part approved again, and what was read
    again and what kept."""
    lines = [f"## {HEADING}, round {reread.base}"]
    for one in changes:
        lines.append(
            f"- `{one['file']}`: {said_approval(one['now'])}, where it was "
            f"{said_approval(one['was'])}: {one['what']}. sha256 {one['was']['sha']} before, "
            f"{one['now']['sha']} now."
        )
    if not reread.same:
        lines.append(f"Everything was read again: {reread.why_not or 'nothing was read before'}.")
        return lines
    if not reread.changed:
        lines.append("No given part's bytes changed since, so nothing reads one that did.")
    kept = [f"`{n}`" for n in reread.kept_needs]
    again = [f"`{n}` ({why})" for n, why in reread.read_needs.items()]
    if kept:
        lines.append(f"- needs kept as read at round {reread.base}: {', '.join(kept)}")
    if again:
        lines.append(f"- needs read again: {', '.join(again)}")
    if reread.kept_pairs or reread.read_pairs:
        lines.append(
            f"- the placed pairs: {reread.read_pairs} with a changed part read again, "
            f"{reread.kept_pairs} kept as read at round {reread.base}"
        )
    if reread.kept_steps:
        lines.append(
            f"- the steps: {reread.kept_steps} reading(s) of a step neither it nor what's in "
            f"place changed kept as read at round {reread.base}"
        )
    return lines

