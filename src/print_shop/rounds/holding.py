"""A bench check that failed on a part's files stays named until it passes, or until the model says
why it doesn't apply (mqucifer/print-shop#45).

On `eval-tip-1` `capture` failed on the frame at call 32 and again at call 87. No need ran
`capture`, so nothing kept the failure in front of the model, and both times it went to its plan
stop without naming it. `unprintable.py` holds a failing `thin`, and `nudge.py` a check that keeps
failing; this holds any check, once.

**What's held.** A check is its command and the files it names (`nudge.check_of`), and a slide is
a check of its own, by its way: `clearance A B --slide -z` is apart from `clearance A B` at any gap
settings, and from `--slide +y` on the same files (mqucifer/print-shop#94). On `eval-sleeve-3` a
slide's `NOT HELD`, the answer meant, was held under a gap need on the same files, and couldn't be
set aside. A slide no need runs is held as any check no need runs is. Each try that
failed (exit 1, or a need's own command that didn't pass its need) stays named in every later
`bench` and `run` reply, `done`'s, what `ask` sends, and the message after a compaction:
- **Where a settled need runs the check,** only a pass as that need checks it clears it: its
  command, read against its limit. A pass at other settings doesn't, as with `NOT THE
  REQUIREMENT`. The harness's own readings of the need, at `done` and at an ask, count too.
- **Where no need runs it,** each setting it failed at stays until a pass at those same settings:
  on `eval-tip-1` the model lowered `--min-lip` from 0.4 to 0.1, and a pass at 0.1 would have said
  nothing of 0.4. A pass at the settings the check was first tried at clears every setting, as the
  others were probes on the way: `eval-tip-1` went back to 0.4 and passed there.
- **No answer to rely on** (`DISAGREE`, `NO ANSWER`, a container's exit) leaves it as it was, and a
  wrong command (exit 3) isn't a try.
- `thin` at the harness's settings is `unprintable.py`'s, and isn't said twice.
- `thin` on given files alone, at any settings, isn't held: a given file isn't printed
  (mqucifer/print-shop#365).

**Whose it is: a need's only by its whole command** (mqucifer/print-shop#410). A try is a
settled need's when it's that need's own command, every figure included; a try of the same check
at other figures is held as a check no need runs is, at its own settings, and its line says which
need runs the check, and at what. On a design run a `capture` at one figure was held as the
needs' that read it at another, `set_aside` refused it as `done`'s, and the model went round it
for hours. A pass as a need checks it still clears every setting, as the requirement is what counts.

**What lets it go.** Its files are all gone, or every file it names outside `references/` is: a
check on a build that's no longer there can't be run again, so it could never pass, and the next
stop says it was dropped (`gone`). On the same design run a `light` held on an exploratory
build's folder, deleted since, could be neither cleared nor set aside. Or a `done` after it named
the part, and none of its files is in it. A check is the model's own files or the given
references, so both are held. Otherwise, `set_aside` with the model's reason, which a person
reads at the next stop: a check a settled need runs can't be set aside, as `done` decides it. A
failure after the set-aside is held again.

**A person's ruling** (mqucifer/print-shop#410). A pick's `rulings` names a held check the
question showed and says what the person makes of it. It isn't let go: it stays in every list and
at every stop, marked `ruled by <who>: <words>`, and the model is told it's been ruled on and
needs nothing from it. A held check never holds a stop back: an `ask` goes with each one beside
the question, as it stands.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from print_shop.rounds import nudge, unprintable

#: How much of what the bench said each line keeps.
WHY_CHARS = 160
HEADING = "Checks whose latest try failed, held until they pass:"
AFTER_COMPACTION = "Compacted. Still failing, from `record/CHECKS.md`:"
#: After a compaction the list is said short: the replies before it said the rest. The issue's
#: budget, from the records, is 376 tokens (`~/print-shop/proofs/compaction/README.md`).
AFTER_HOW = "Each stays until it passes, or until `set_aside` says why it doesn't apply."
#: How much of what the bench said a line keeps after a compaction.
AFTER_WHY_CHARS = 100
#: Said under a check a person has ruled on (mqucifer/print-shop#410).
RULED = (
    "It stays shown, marked so, at every stop: it needs nothing more from you, and it doesn't "
    "hold back an `ask`."
)
#: The stop's heading for checks dropped because their files are gone.
GONE_HEADING = "Checks dropped as their files are gone"
GONE_ABOUT = (
    "Each failed and hadn't passed, and every file it reads outside `references/` is gone, so it "
    "can't be run again. It's no longer held."
)
HOW = (
    "Each stays named until it passes: as its need runs it, or, where no need runs it, at the "
    "settings it failed at or those you first ran it at. A pass at other settings doesn't clear "
    "it. If one doesn't apply, say why with `set_aside`: the person at the next stop reads your "
    "reason."
)


#: Commands that read or write a step on the way to the part, not the part: `pieces` reads a
#: piece map, and each fix writes a new one, so a `FAIL` on an earlier map can never pass and
#: would be named at every stop (mqucifer/print-shop#152). The frame and panes it builds are held
#: by the checks that read them: `capture`, `light`, `pause` and `thin`.
ON_THE_WAY = ("pieces",)
#: Options that name what the bench writes, besides any `--...-out`.
WRITES = frozenset({"--out", "--keep", "--to"})


@dataclass(frozen=True)
class Tried:
    """One reading of a check: the model's `bench` call, or the harness's of a need at a stop.
    `passed` is None where there's no answer to rely on."""

    at_call: int
    argv: list[str]
    passed: bool | None
    verdict: str = ""
    why: str = ""
    by: str = "bench"


@dataclass(frozen=True)
class Aside:
    """A check the model said doesn't apply, and why."""

    at_call: int
    check: nudge.Check
    why: str


@dataclass(frozen=True)
class Ruling:
    """What a person said of a held check at a stop: the check as they named it, who, their
    words and the ask. A ruling that names figures is of the tries at those figures; one that
    names none is of the check at any."""

    argv: list[str]
    by: str
    words: str
    ask: int

    @property
    def check(self) -> nudge.Check:
        return nudge.check_of(self.argv)

    def of(self, held: Held) -> bool:
        """Whether it's of this held check. Never of a need's own: `done` reads the need
        whatever anyone rules, so a check marked as needing nothing more would say the opposite
        of `done`'s next refusal."""
        if held.check != self.check or held.needs:
            return False
        return not nudge.options(self.argv) or any(
            _settings(one.argv) == _settings(self.argv) for one in held.tries
        )


@dataclass
class Held:
    """A check still failing: its latest failed try at each setting that hasn't passed since, and
    the needs whose own command those tries are. `others` are the needs that run the check at
    other figures, whose tries these aren't, and `ruled` what a person said of it."""

    check: nudge.Check
    tries: list[Tried] = field(default_factory=list)
    needs: list[nudge.Wanted] = field(default_factory=list)
    others: list[nudge.Wanted] = field(default_factory=list)
    ruled: list[Ruling] = field(default_factory=list)

    @property
    def at_call(self) -> int:
        return max(one.at_call for one in self.tries)


def _settings(argv: list[str]) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """A try's settings, so two tries that differ only in how a number is written are one."""
    found = []
    for name, values in sorted(nudge.settled(argv).items()):
        shown = []
        for value in values:
            try:
                shown.append(repr(float(value)))
            except ValueError:
                shown.append(value)
        found.append((name, tuple(shown)))
    return tuple(found)


def own_need(argv: list[str], wanted: list[nudge.Wanted]) -> bool:
    """Whether this try is a settled need's own command, every figure included."""
    return any(not nudge.differences(argv, w.argv) for w in wanted)


def _open(
    check: nudge.Check, mine: list[Tried], needs: list[nudge.Wanted], asides: list[Aside]
) -> dict[object, Tried]:
    """A check's failing tries that haven't passed since: `"need"` for a need's own command, and
    the rest by their settings."""
    open_: dict[object, Tried] = {}
    first = _settings(mine[0].argv)
    for one in mine:
        own = own_need(one.argv, needs)
        key: object = "need" if own else _settings(one.argv)
        if one.passed is None:
            continue
        if one.passed is False:
            open_[key] = one
        elif own:
            # The requirement passed: tries at other figures were probes on the way to it.
            open_.clear()
        elif key == first:
            # Back at the settings it was first tried at, and passing: a try at others was a
            # probe on the way (`eval-tip-1` went from 0.4 to 0.1 and back). A need's own
            # failure clears only as the need checks it.
            open_ = {k: v for k, v in open_.items() if k == "need"}
        else:
            open_.pop(key, None)
    for aside in asides:
        if aside.check == check:
            # A set-aside is of the tries no need runs: a need's own is `done`'s.
            open_ = {k: v for k, v in open_.items() if k == "need" or v.at_call > aside.at_call}
    return open_


def _written(argv: list[str]) -> set[str]:
    """What a try names for the bench to write, not read: `--out`, `--renders-out` and the like,
    `--keep` and `--to`. A file it hasn't written yet isn't one that's gone."""
    found: set[str] = set()
    for name, values in nudge.options(argv).items():
        if name.endswith("-out") or name in WRITES:
            found.update(values)
    return found


def _gone(held: Held, present: set[str]) -> bool:
    """Whether a check's files are gone: all of them, or every one it reads outside
    `references/`. What a try names for the bench to write doesn't count."""
    files = held.check[1]
    if not files:
        return False
    written = set().union(*(_written(one.argv) for one in held.tries))
    made = [n for n in files if not n.startswith("references/") and n not in written]
    return not any(name in present for name in (made or files))


def _sorted_out(
    tries: list[Tried],
    wanted: list[nudge.Wanted],
    asides: list[Aside] | None,
    rulings: list[Ruling] | None,
) -> list[Held]:
    """Each check's open failures, before its files are looked at: a need's own apart from the
    rest."""
    by_check: dict[nudge.Check, list[Tried]] = {}
    for one in tries:
        check = nudge.check_of(one.argv)
        if check[0]:
            by_check.setdefault(check, []).append(one)
    found: list[Held] = []
    for check, mine in by_check.items():
        if nudge.command_of(check) in ON_THE_WAY:
            continue
        runs = nudge.wanted_for(check, wanted)
        open_ = _open(check, mine, runs, asides or [])
        if "need" in open_:
            own = open_.pop("need")
            found.append(Held(check, [own], [w for w in runs if own_need(own.argv, [w])]))
        if open_:
            found.append(Held(check, sorted(open_.values(), key=lambda t: t.at_call), [], runs))
    for held in found:
        held.ruled = [one for one in rulings or [] if one.of(held)]
    return found


def failing(
    tries: list[Tried],
    wanted: list[nudge.Wanted],
    present: set[str],
    part: list[str] | None,
    part_at: int | None,
    asides: list[Aside] | None = None,
    rulings: list[Ruling] | None = None,
) -> list[Held]:
    """Each check whose failure is still open, oldest first. `tries` is oldest first."""
    found: list[Held] = []
    for held in _sorted_out(tries, wanted, asides, rulings):
        files = held.check[1]
        if _gone(held, present):
            continue
        if (
            files
            and part is not None
            and part_at is not None
            and part_at > held.at_call
            and not any(name in part for name in files)
        ):
            continue
        found.append(held)
    return sorted(found, key=lambda h: h.at_call)


def gone(
    tries: list[Tried],
    wanted: list[nudge.Wanted],
    present: set[str],
    asides: list[Aside] | None = None,
) -> list[Held]:
    """Each check that would still be failing but for its files being gone: dropped, as it can't
    be run again, and said at the next stop (mqucifer/print-shop#410)."""
    found = [h for h in _sorted_out(tries, wanted, asides, None) if _gone(h, present)]
    return sorted(found, key=lambda h: h.at_call)


def key_of(held: Held) -> list[object]:
    """A held check as `state.json` keeps it: its command, its files and its latest try's call."""
    return [held.check[0], list(held.check[1]), held.at_call]


def _line(one: Tried, chars: int = WHY_CHARS) -> str:
    why = " ".join(one.why.split())
    why = why if len(why) <= chars else f"{why[:chars]}…"
    who = "" if one.by == "bench" else f", by the harness at `{one.by}`"
    verdict = one.verdict or "FAIL"
    return f"- `{' '.join(nudge._words(one.argv))}`, call {one.at_call}{who}: {verdict}" + (
        f": {why}" if why else ""
    )


def ruled_said(ruling: Ruling) -> str:
    """A ruling, as each list and stop marks its check."""
    words = " ".join(ruling.words.split())
    return f"ruled by {ruling.by} at ask {ruling.ask}: {words}"


def lines(found: list[Held], chars: int = WHY_CHARS) -> list[str]:
    """One line a failing try, a second where a need runs the check, and one a ruling."""
    said: list[str] = []
    for held in found:
        for one in held.tries:
            said.append(_line(one, chars))
        if held.needs:
            named = "; ".join(f"`{w.need}` runs it as `{w.command}`" for w in held.needs)
            said.append(f"  {named}, which `done` checks.")
        elif held.others:
            named = "; ".join(f"`{w.need}` runs it as `{w.command}`" for w in held.others)
            said.append(
                f"  {named}: these tries are at other figures, so they aren't the need's, and "
                "`done` reads the need at its own."
            )
        for ruling in held.ruled:
            said.append(f"  **{ruled_said(ruling)}**. {RULED}")
    return said


def said(found: list[Held]) -> str:
    """What a reply gains: each check still failing, and what clears it."""
    if not found:
        return ""
    return "\n".join([HEADING, *lines(found), HOW])


def after_compaction(found: list[Held], thin: list[unprintable.Thin] | None = None) -> str:
    """The message after a compaction: the same list, each line shorter, with each part file
    whose last `thin` failed (`unprintable.py`) in the same form."""
    said = lines(found, AFTER_WHY_CHARS)
    for one in thin or []:
        said.append(
            _line(
                Tried(one.at_call, ["thin", one.file], False, one.verdict, one.why, one.by),
                AFTER_WHY_CHARS,
            )
        )
    if not said:
        return ""
    return "\n".join([AFTER_COMPACTION, *said, AFTER_HOW])


def plain(found: list[Held]) -> list[dict[str, object]]:
    """As a reply's detail and a question keep it."""
    return [
        {
            "command": held.check[0],
            "files": list(held.check[1]),
            "at_call": held.at_call,
            "needs": [w.need for w in held.needs],
            "other_needs": [w.need for w in held.others],
            "ruled": [
                {"argv": list(r.argv), "by": r.by, "words": r.words, "ask": r.ask}
                for r in held.ruled
            ],
            "tries": [
                {
                    "at_call": one.at_call,
                    "argv": list(nudge._words(one.argv)),
                    "verdict": one.verdict,
                    "why": one.why,
                    "by": one.by,
                }
                for one in held.tries
            ],
        }
        for held in found
    ]
