#!/usr/bin/env python3
"""A run of the local model in rounds on the bench. `docs/rounds.md` says what it does.

scripts/rounds.py start NAME --request FILE [--reference FILE]... [--right FILE]
                  [--trim-reasoning | --trim-reasoning-at N]      intake, then rounds; a right
                  [--start-lessons-chars N] [--assembly-run]      answer is the scenario's ranges;
                  [--glass-lips [FRAME=]FULL,LEAST,MINVIS]...     the trim is off unless given;
                  [--effort off|low|high|xhigh]                   the start's lessons fit N
                                                                  characters, 6000 unless given;
                                                                  an assembly run puts the given
                                                                  parts together, making none;
                                                                  glass lips are the request's
                                                                  rims by share, for `capture`,
                                                                  bare for every frame, or one
                                                                  frame's as FRAME=...; an
                                                                  effort is sent in each call's
                                                                  body, in place of the alias's
scripts/rounds.py resume NAME [--note FILE] [--from WHO] [--reopen-needs] [--assembly-run]
                  [--glass-lips [FRAME=]FULL,LEAST,MINVIS]...     go on after a stop; an effort
                  [--effort off|low|high|xhigh]                   holds from here on, and so
                  [--trim-reasoning-at N]                         does a trim, 0 off
scripts/rounds.py resume NAME --approve --by WHO [--note FILE] [--study-limits FILE]
                                                                  a person's yes, a settings
                                                                  study queued of each part
                                                                  where it has a load need, then
                                                                  the model's after-action review
scripts/rounds.py resume NAME --send-back --by WHO --note FILE [--reopen-needs] [--fresh]
                                                                  a person's no, as a new round
scripts/rounds.py resume NAME --close --by WHO --note FILE         ended without approval, then
                                                                  the model's after-action review;
                                                                  in a tweak, the tweak dropped
scripts/rounds.py tweak NAME --change FILE --region [FILE:][NAME=]X0,Y0,Z0,X1,Y1,Z1... --by WHO
                                                                  an approved part changed inside
                                                                  the regions only, from its
                                                                  approved files and script
scripts/rounds.py status NAME                                       where it stands
scripts/rounds.py stop NAME                                         stop before its next call
scripts/rounds.py summary NAME                                      its figures, in summary.json
scripts/rounds.py read-back NAME [--ledger FILE]                    its records, through the ledger
scripts/rounds.py after-action NAME                                 the review again, if it failed
scripts/rounds.py refine NAME --nozzle MM --filament [COLOUR=]NAME...   after approval: the
                                  approved folder sliced by Orca, its findings and proposals
scripts/rounds.py refined NAME                                      the latest pass's findings
scripts/rounds.py proposal NAME ID --approve|--reject --by WHO [--note FILE]
scripts/rounds.py scores NAME [--right FILE] [--ledger FILE] [--keep]   each round against the
                                  scenario's right answer: its distance, improvement and kind
scripts/rounds.py replay NAME N [--times K] [--label L] [--out DIR] [--effort E] [CHANGE]
                                  call N sent again with one change: --skill NAME=FILE,
                                  --reply CALL.K=FILE, --skills-card FILE, --lesson FILE,
                                  --replace OLD NEW or --tool NAME=FILE; none is the control. An
                                  effort sends it at that effort, its label saying so. Into
                                  ~/print-shop/replays/, never the run's folder

scripts/rounds.py lessons [RUN] [--ledger FILE]                     what a run wrote, its evidence;
                                  with none, every lesson, those with no kind of part, and each
                                  kind's to fold into its skill
scripts/rounds.py lessons accept ID --by WHO [--routes R,R] [--becomes B] [--part-kind K|general]
scripts/rounds.py lessons edit ID --by WHO [--text FILE] [--kind K] [--shape S] [--routes R,R]
                                  [--becomes B] [--keys CMD:VERDICT,...] [--part-kind K|general]
                                  [--why W]
scripts/rounds.py lessons reject ID --by WHO --why W
scripts/rounds.py lessons score RUN ID --score used|not_used|in_the_way --by WHO [--calls 1,2]
                                  [--route model|harness|request|operator]
scripts/rounds.py lessons retire ID --by WHO --why W
scripts/rounds.py lessons promote ID --as B --where WHERE --by WHO    delivered on its route
scripts/rounds.py lessons load FILE --by WHO                        a reviewer's steps, in order
scripts/rounds.py lessons copy LEDGER ID --by WHO [--ledger FILE]   lesson ID of another ledger,
                                  its evidence checked there, written here as a candidate

Exit: 0 it's approved, 10 it's waiting for a person, approval included, 20 another named ending,
closed included, 3 refused. An approval is 0, and a close 20, whether its after-action review
finished or not: it's said. A close is refused while a session runs under the root, as a resume is.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
from pathlib import Path
from types import FrameType

import httpx

from print_shop.rounds import after_action, lessons, records, replays, scores, standing, tweaks
from print_shop.rounds.ledger import DesignLedger
from print_shop.rounds.run import (
    APPROVED,
    DEFAULT_ROOT,
    NOTE_FROM,
    WAITING,
    Refused,
    Run,
    only_session,
    repository_version,
    summarise,
    what_next,
)
from print_shop.rounds.send import ALIAS, EFFORTS, Sender
from print_shop.rounds.session import TRIM_AT, TRIM_KEEP, Limits
from print_shop.slicer.store import NoChoice

#: Said of `--assembly-run`, at `start` and at `resume` (mqucifer/print-shop#310).
OFFER_MEMORY = (
    "for an eval's run (one kept with a right answer, or named eval-...): offer a load that "
    "meets its container's memory to a remote host with more, as a design run does. Off unless "
    "given, so an eval's answers stay comparable between batches"
)
ASSEMBLY_RUN = (
    "an assembly run, given the approved parts to put together and making none: its `done` "
    "takes its assembly file in `part`, placing two or more given parts, each unchanged. "
    "Whoever starts the run or resumes it says so, never the model"
)
GLASS_LIPS = (
    "the request's lip rule for stained glass, as its rims are sized to the share left visible: "
    "the full rim and the least, in mm before play, and the share of each pane, in percent, "
    "such as 1.2,0.55,60. Given bare, it's every frame's; as FRAME=1.2,0.55,70, as `glass` names "
    "the frame, that frame's, over the bare one. Give it once for each frame built at a share "
    "of its own. The harness's own `capture` reads each frame at its rule, and at capture's own "
    "least lip where it has none. Whoever starts the run or resumes it gives them, never the "
    "model; a resume's replace the ones before"
)
#: Said of `--effort`, at `start` and at `resume` (mqucifer/print-shop#509).
EFFORT = (
    "the reasoning effort sent in each call's body, in place of the alias's, which LiteLLM lets "
    "it beat. The run's record says it. At a resume it holds from here on; with none, the run "
    "goes on at whatever it had"
)

#: Said of `--trim-reasoning-at`, at `start` and at `resume` (mqucifer/print-shop#527).
TRIM_REASONING_AT = (
    f"past reasoning over N tokens keeps only the last {TRIM_KEEP} turns', in one step, so the "
    "prefix cache misses once. Off unless given; at a resume it holds from here on, and 0 turns "
    "it off. The 527 study suggests 80000 for a design run's trial"
)


def _glass_lip(given: str) -> str:
    """One `--glass-lips`, read as it's given, so a mistake is said at once."""
    try:
        standing.lips_from([given])
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc
    return given


def _interrupted(_signal: int, _frame: FrameType | None) -> None:
    raise KeyboardInterrupt


def _no_model(_: dict[str, object]) -> dict[str, object]:
    raise AssertionError("a person's approval makes no model call")


def _ready(send: Sender) -> None:
    """Refuse before any model call: code that isn't committed, or a proxy without the alias."""
    commit, dirty = repository_version()
    if dirty:
        raise Refused(
            f"this checkout at {commit[:12]} has uncommitted changes: a run names its code"
        )
    if not send.lists(ALIAS):
        raise Refused(f"LiteLLM doesn't list {ALIAS} for this key")


def _after_action(folder: Path) -> str:
    """The model's after-action review on an approved or closed run, and what came of it. The run
    stays as the person left it whatever this says: a review that can't begin or doesn't finish
    is a row of `after_actions`, and the reviewer can enter lessons by hand."""
    name = folder.name
    again = f"scripts/rounds.py after-action {name}"
    state = json.loads((folder / "state.json").read_text(encoding="utf-8"))
    stays = f"The run stays {(state.get('ending') or {}).get('name')}."
    try:
        send = Sender()
        _ready(send)
    except (Refused, LookupError, httpx.HTTPError) as why:
        # An HTTP error's own words can hold the proxy's address, which no record holds.
        said = str(why)
        if isinstance(why, httpx.HTTPStatusError):
            said = f"LiteLLM answered {why.response.status_code}"
        elif isinstance(why, httpx.HTTPError):
            said = f"LiteLLM couldn't be reached ({type(why).__name__})"
        Run.load(folder, _no_model).after_action_not_begun(said)
        return (
            f"the after-action review didn't begin: {said}. {stays} Then: {again}, or lessons by "
            f"hand with scripts/rounds.py lessons load FILE --by WHO"
        )
    run = Run.load(folder, send)
    (folder / "stop").unlink(missing_ok=True)
    ending = run.after_action_review()
    if ending.name == after_action.REVIEWED:
        return (
            f"the after-action review is in: {ending.said}. For the reviewer: "
            f"scripts/rounds.py lessons {name}"
        )
    return (
        f"the after-action review ended {ending.name} {json.dumps(ending.said)}. {stays} Then: "
        f"{again}, or lessons by hand with scripts/rounds.py lessons load FILE --by WHO"
    )


LESSON_ACTIONS = ("accept", "edit", "reject", "score", "retire", "promote", "load", "copy")


def _listed(words: str | None) -> list[str] | None:
    return [w.strip() for w in words.split(",") if w.strip()] if words is not None else None


def _keys(words: str | None) -> list[dict[str, str]] | None:
    """`capture:FAIL,thin` as keys: a command, and a verdict or none for any."""
    if words is None:
        return None
    found = []
    for word in _listed(words) or []:
        command, _, verdict = word.partition(":")
        found.append({"command": command, "verdict": verdict})
    return found


def _lessons(args: argparse.Namespace, ledger: DesignLedger) -> str:
    """The reviewer's step, or the listing."""
    words = list(args.words)
    if not words or words[0] not in LESSON_ACTIONS:
        if len(words) > 1:
            raise Refused(f"`lessons` lists one run, or every lesson: not {' '.join(words)}")
        return lessons.listing(ledger, words[0] if words else None)
    action, rest = words[0], words[1:]
    wanted = {"score": 2, "load": 1, "copy": 2}.get(action, 1)
    if len(rest) != wanted:
        takes = {"score": "RUN ID", "copy": "LEDGER ID"}.get(action, "one")
        raise Refused(f"`lessons {action}` takes {takes}")
    if action == "load":
        ids = lessons.load(ledger, Path(rest[0]), args.by)
        return f"loaded: {json.dumps(ids)}"
    try:
        lesson = int(rest[-1])
    except ValueError as exc:
        raise Refused(f"a lesson is its number: not {rest[-1]!r}") from exc
    if action == "accept":
        lessons.accept(
            ledger, lesson, args.by, args.becomes, _listed(args.routes), args.part_kind
        )
    elif action == "edit":
        text = args.text.read_text(encoding="utf-8") if args.text else None
        lessons.edit(
            ledger,
            lesson,
            args.by,
            text=text,
            kind=args.kind,
            fix_shape=args.shape,
            becomes=args.becomes,
            routes=_listed(args.routes),
            keys=_keys(args.keys),
            part_kind=args.part_kind,
            why=args.why,
        )
    elif action == "reject":
        lessons.reject(ledger, lesson, args.by, args.why)
    elif action == "retire":
        lessons.retire(ledger, lesson, args.by, args.why)
    elif action == "promote":
        lessons.promote(ledger, lesson, args.by, args.became or "", args.where)
    elif action == "copy":
        made = lessons.copy(ledger, Path(rest[0]), lesson, args.by)
        found = lessons.one(ledger, made)
        return (
            f"lesson {lesson} of {Path(rest[0]).expanduser().resolve()}: copied here as lesson "
            f"{made}, {found['status']}, by {found['status_by']}"
        )
    elif action == "score":
        by = lessons.signed(args.by)
        calls = [int(c) for c in args.calls.split(",") if c.strip()] if args.calls else []
        held, wrong = lessons.evidence(ledger, rest[0], calls, at_least_one=False)
        if wrong:
            raise Refused("; ".join(wrong))
        lessons.score(
            ledger, rest[0], lesson, args.score or "", held, by, args.why, route=args.route
        )
    found = lessons.one(ledger, lesson)
    return f"lesson {lesson}: {found['status']}, by {found['status_by']}"


def is_eval(folder: Path) -> bool:
    """Whether a run is an eval's: kept with a scenario's right answer, or named `eval-...`."""
    return (folder / scores.RIGHT_FILE).exists() or folder.name.startswith("eval")


def _offering(run: Run, opted_in: bool = False) -> None:
    """Where the settings name a remote host that states a larger memory for a `load`, a design
    round's `load` whose read meets its container's memory is offered it (`bench.pool.Offers`,
    mqucifer/print-shop#380). Where none does, its answer stands, as before. An eval's run is
    offered nothing unless `opted_in`: its answers are compared between batches. Settings that
    state a host wrongly are said, and the run reads here alone."""
    from print_shop.bench.pool import Offers  # noqa: PLC0415
    from print_shop.env import SETTINGS_PATH, load_env  # noqa: PLC0415

    if is_eval(run.folder) and not opted_in:
        return

    try:
        offers = Offers(load_env(SETTINGS_PATH))
    except ValueError as exc:
        print(f"no load is offered a remote host: {exc}", file=sys.stderr, flush=True)
        return
    if offers:
        run.box.offers = offers
        print(
            "a load that meets its container's memory is offered "
            + "; ".join(h.said() for h in offers.hosts),
            flush=True,
        )


def _studies(folder: Path, root: Path, args: argparse.Namespace) -> str:
    """The settings studies an approval queues by itself, where the run has a load need
    (mqucifer/print-shop#359), and the worker that runs them. It follows the approval and can't
    undo it: what goes wrong is said, and the run is approved as it was."""
    try:
        from print_shop.env import SETTINGS_PATH, load_env  # noqa: PLC0415
        from print_shop.study import orders  # noqa: PLC0415 - Orca's and the study's
        from print_shop.study.limits import Limits  # noqa: PLC0415

        limits = Limits.read(args.study_limits) if args.study_limits else None
        made, said = orders.on_approval(
            folder.resolve(), DesignLedger(root / "ledger.sqlite"), f"on approval by {args.by}",
            limits,
        )
    except Exception as exc:  # noqa: BLE001 - nothing about a study holds up an approval
        return f"no settings study queued: {type(exc).__name__}: {exc}"
    if not made:
        return said
    if limits is None or not limits.given():
        said += "; with no limits of the Sponsor's (--study-limits FILE gives them)"
    try:
        # Run by themselves: a worker for the root, started where none runs.
        return f"{said}; {orders.start_worker(root.resolve(), load_env(SETTINGS_PATH))}"
    except Exception as exc:  # noqa: BLE001 - nor does starting their worker
        return (
            f"{said}; no worker could start ({type(exc).__name__}: {exc}): "
            "`scripts/settings_study.py work --root ROOT` runs them"
        )


def _refine(args: argparse.Namespace, folder: Path, ledger: DesignLedger) -> int:
    """The refinement pass, its findings, and a decision on a proposal it made."""
    from print_shop.refine import approved, proposals
    from print_shop.refine.context import Context
    from print_shop.refine.refinement import Pass
    from print_shop.slicer.orca import version

    if args.command == "proposal":
        note = args.note.read_text(encoding="utf-8") if args.note else ""
        decision = "approved" if args.approve else "rejected"
        n = proposals.decide(ledger, args.id, decision, args.by, note)
        print(
            f"proposal {args.id} {decision} by {args.by} (decision {n}). Nothing in the approved "
            "folder changes: an approved change goes to the design, as a new run or a send-back."
        )
        return 0
    if args.command == "refined":
        rows = ledger.rows(
            "SELECT * FROM refinements WHERE run=? ORDER BY n DESC LIMIT 1", folder.name
        )
        if not rows:
            raise Refused(f"{folder.name} hasn't been refined")
        found = ledger.rows(
            "SELECT seq, kind, source, file, layer_from, z_from, read, means, needs_change "
            "FROM refine_findings WHERE refinement=? ORDER BY seq", rows[0]["id"]
        )
        made = ledger.rows(
            "SELECT p.*, d.decision, d.by FROM refine_proposals AS p LEFT JOIN "
            "proposal_decisions AS d ON d.proposal = p.id WHERE p.refinement=?", rows[0]["id"]
        )
        print(json.dumps({"refinement": dict(rows[0]), "findings": [dict(r) for r in found],
                          "proposals": [dict(r) for r in made]}, indent=1))
        return 0
    commit, dirty = repository_version()
    if dirty:
        raise Refused(
            f"this checkout at {commit[:12]} has uncommitted changes: a pass names its code"
        )
    run = approved.read(folder, ledger)
    context = Context.parse(args.nozzle, args.filament, machine=args.machine, process=args.process)
    done = Pass(run, ledger, context, orca=version(), commit=commit).run()
    changes = [f for f in done.findings if f.needs_change]
    print(f"refinement {done.n} of {run.run}: {len(done.findings)} findings, "
          f"{len(changes)} needing the part to change, {len(done.proposals)} proposals.")
    print(f"{done.folder / 'README.md'}")
    for folder_name, steps in done.steps.items():
        print(f"{folder_name}: " + ("print steps written" if steps else "no print steps"))
    return 0


def _scores(args: argparse.Namespace, folder: Path, root: Path) -> int:
    """Each round's score against a right answer, from a ledger it only reads unless `--keep`."""
    right = args.right or folder / scores.RIGHT_FILE
    if not right.is_file():
        raise Refused(f"there's no right answer: {right} isn't there, and --right names none")
    try:
        scenario, ranges, sha = scores.load_right(right)
    except scores.NotRight as exc:
        raise Refused(str(exc)) from exc
    path = args.ledger or root / "ledger.sqlite"
    found = scores.score(scores.read_only(path), folder.name, ranges)
    if args.keep:
        scores.keep(DesignLedger(path), found, sha)
    print(json.dumps({
        "how_it_ran": f"scripts/rounds.py scores, from {path.name}"
        + (", kept in round_scores" if args.keep else ", read only"),
        "run": folder.name,
        "scenario": scenario,
        "right_sha": sha,
        "rounds": [one.plain() for one in found],
        "phases": scores.phases(found),
    }, indent=1))
    return 0


def _change(args: argparse.Namespace) -> replays.Change:
    """The one change a replay makes, from its flags: none is the control."""
    given = [
        name
        for name in ("skill", "reply", "skills_card", "lesson", "replace", "tool")
        if getattr(args, name) is not None
    ]
    if len(given) > 1:
        raise Refused(f"a replay changes one thing: not {', '.join(given)}")
    if not given:
        return replays.Change()
    kind = given[0]
    if kind in ("skill", "reply", "tool"):
        target, sep, file = getattr(args, kind).partition("=")
        if not sep or not target or not file:
            raise Refused(f"--{kind} is {'CALL.K' if kind == 'reply' else 'NAME'}=FILE")
        return replays.Change(kind, target, Path(file).read_text(encoding="utf-8"), source=file)
    if kind == "replace":
        old, new = (Path(f) for f in args.replace)
        return replays.Change(
            "replace", old.name, new.read_text(encoding="utf-8"),
            old=old.read_text(encoding="utf-8"), source=f"{old} -> {new}",
        )
    file = getattr(args, kind)
    return replays.Change(
        kind.replace("_", "-"), "", Path(file).read_text(encoding="utf-8"), source=file
    )


def _replay(args: argparse.Namespace, folder: Path) -> int:
    change = _change(args)
    send = Sender()
    _ready(send)
    commit, _ = repository_version()
    from print_shop.bench import host  # noqa: PLC0415 - only for where the repository is

    done = replays.replay(
        folder, args.n, change, send, times=args.times, root=args.out, label=args.label,
        commit=commit, public=host.REPOSITORY, effort=args.effort,
    )
    print(json.dumps({"folder": done.folder, **done.summary()}, indent=1))
    return 0


def main() -> int:
    top = argparse.ArgumentParser(description=__doc__)
    top.add_argument(
        "--root", type=Path, default=Path(os.environ.get("PRINT_DESIGN_RUNS", DEFAULT_ROOT))
    )
    sub = top.add_subparsers(dest="command", required=True)
    start = sub.add_parser("start")
    start.add_argument("name")
    start.add_argument("--request", type=Path, required=True)
    start.add_argument("--reference", type=Path, action="append", default=[])
    start.add_argument(
        "--right", type=Path, help="the scenario's right answer, as ranges: kept from the model"
    )
    trim = start.add_mutually_exclusive_group()
    trim.add_argument(
        "--trim-reasoning",
        action="store_true",
        help=f"an eval's arm: past reasoning over {TRIM_AT:,} tokens keeps only the last "
        f"{TRIM_KEEP} turns', in one step, for the whole run. Off unless given",
    )
    trim.add_argument("--trim-reasoning-at", type=int, metavar="N", help=TRIM_REASONING_AT)
    start.add_argument(
        "--start-lessons-chars",
        type=int,
        default=lessons.START_CHARS,
        help="the characters of kept lessons its start holds, its kind's first, then those "
        "about what the request names, then best-scored: "
        f"{lessons.START_CHARS} unless given. The `lessons` tool finds the rest",
    )
    start.add_argument("--assembly-run", action="store_true", help=ASSEMBLY_RUN)
    start.add_argument("--offer-memory", action="store_true", help=OFFER_MEMORY)
    start.add_argument(
        "--glass-lips",
        type=_glass_lip,
        action="append",
        metavar=standing.LIPS_FORM,
        help=GLASS_LIPS,
    )
    start.add_argument("--effort", choices=EFFORTS, help=EFFORT)
    resume = sub.add_parser("resume")
    resume.add_argument("name")
    resume.add_argument("--assembly-run", action="store_true", help=ASSEMBLY_RUN)
    resume.add_argument("--offer-memory", action="store_true", help=OFFER_MEMORY)
    resume.add_argument(
        "--glass-lips",
        type=_glass_lip,
        action="append",
        metavar=standing.LIPS_FORM,
        help=GLASS_LIPS,
    )
    resume.add_argument("--effort", choices=EFFORTS, help=EFFORT)
    resume.add_argument("--trim-reasoning-at", type=int, metavar="N", help=TRIM_REASONING_AT)
    resume.add_argument("--note", type=Path)
    resume.add_argument(
        "--from",
        dest="note_from",
        default=NOTE_FROM,
        help="who the note is from; at `questions`, who answered: sponsor, or stand-in: <who>",
    )
    resume.add_argument("--reopen-needs", action="store_true")
    resume.add_argument(
        "--fresh",
        action="store_true",
        help="with --send-back: start the conversation again from the record, the note its "
        "first message, with none of the earlier calls' reasoning",
    )
    decision = resume.add_mutually_exclusive_group()
    decision.add_argument("--approve", action="store_true")
    decision.add_argument("--send-back", action="store_true")
    decision.add_argument("--close", action="store_true", help="end it without approving it")
    resume.add_argument("--by", default="", help="who decided: sponsor, or stand-in: <who>")
    resume.add_argument(
        "--study-limits",
        type=Path,
        help="with --approve: the Sponsor's limits for the settings studies queued by it, as "
        "JSON (study.limits)",
    )
    tweaking = sub.add_parser(
        "tweak", help="an approved part changed inside named regions only (docs/rounds.md)"
    )
    tweaking.add_argument("name")
    tweaking.add_argument(
        "--change", type=Path, required=True, help="what changes, in words and figures"
    )
    tweaking.add_argument(
        "--region",
        dest="regions",
        action="append",
        required=True,
        metavar=tweaks.FORM,
        help="a box the part may change inside, in its files' own frame as the script stores "
        "them, for one file where FILE: names it. Give it once for each region. Outside them, "
        "every part file is held to its approved copy at `done`",
    )
    tweaking.add_argument("--by", required=True, help="who asked: sponsor, or stand-in: <who>")
    tweaking.add_argument("--offer-memory", action="store_true", help=OFFER_MEMORY)
    sub.add_parser("status").add_argument("name")
    sub.add_parser("stop").add_argument("name")
    sub.add_parser("summary").add_argument("name")
    reading = sub.add_parser("read-back")
    reading.add_argument("name")
    reading.add_argument("--ledger", type=Path, help="this ledger, not the one beside the runs")
    sub.add_parser("after-action").add_argument("name")
    refining = sub.add_parser("refine", help="after approval: the folder sliced through Orca")
    refining.add_argument("name")
    refining.add_argument("--nozzle", type=float, required=True, help="the fitted nozzle, mm")
    refining.add_argument(
        "--filament", action="append", required=True,
        help="a filament for every colour, by variety or tuning, or COLOUR=NAME for one",
    )
    refining.add_argument("--machine", help="a machine profile's exact name, to pick one")
    refining.add_argument("--process", help="a process profile's exact name, to pick one")
    refining.add_argument("--ledger", type=Path, help="this ledger, not the one beside the runs")
    refined = sub.add_parser("refined", help="the latest refinement's findings and proposals")
    refined.add_argument("name")
    refined.add_argument("--ledger", type=Path, help="this ledger, not the one beside the runs")
    proposed = sub.add_parser("proposal", help="a person's yes or no to a proposed part change")
    proposed.add_argument("name")
    proposed.add_argument("id", type=int)
    verdict = proposed.add_mutually_exclusive_group(required=True)
    verdict.add_argument("--approve", action="store_true")
    verdict.add_argument("--reject", action="store_true")
    proposed.add_argument("--by", required=True, help="who decided: sponsor, or stand-in: <who>")
    proposed.add_argument("--note", type=Path)
    proposed.add_argument("--ledger", type=Path, help="this ledger, not the one beside the runs")
    scored = sub.add_parser("scores", help="each round against the scenario's right answer")
    scored.add_argument("name")
    scored.add_argument("--right", type=Path, help="this right answer, not the run's right.json")
    scored.add_argument("--ledger", type=Path, help="this ledger, not the one beside the runs")
    scored.add_argument("--keep", action="store_true", help="write them into round_scores")
    again = sub.add_parser("replay", help="one recorded call sent again, with one change")
    again.add_argument("name")
    again.add_argument("n", type=int, help="the call, from 1")
    again.add_argument("--times", type=int, default=3)
    again.add_argument("--label", default="", help="the replay's folder name; its change's kind")
    again.add_argument(
        "--out", type=Path, default=replays.DEFAULT_ROOT, help="where replays go, by run and call"
    )
    again.add_argument("--skill", help="NAME=FILE: the skill's text, in the start and its reads")
    again.add_argument("--reply", help="CALL.K=FILE: the reply to call CALL's K-th tool call")
    again.add_argument("--skills-card", help="FILE: the start's required skills, as a card")
    again.add_argument("--lesson", help="FILE: a lesson added to the start's lessons")
    again.add_argument("--replace", nargs=2, metavar=("OLD", "NEW"), help="exact text, as files")
    again.add_argument("--tool", help="NAME=FILE: the tool's spec, as JSON, in the request's")
    again.add_argument(
        "--effort",
        choices=EFFORTS,
        help="the call sent at this reasoning effort, with the change or without it, its label "
        "saying so (effort-high, or skill-effort-high)",
    )
    taught = sub.add_parser("lessons")
    taught.add_argument("words", nargs="*", help="RUN, or a step: " + ", ".join(LESSON_ACTIONS))
    taught.add_argument("--ledger", type=Path, help="this ledger, not the one beside the runs")
    taught.add_argument("--by", default="", help="who: sponsor, or stand-in: <who>")
    taught.add_argument("--why", default="")
    taught.add_argument("--text", type=Path, help="a file of the lesson's new words")
    taught.add_argument("--kind", choices=tuple(lessons.KINDS))
    taught.add_argument("--shape", help="the fix's shape, in new words")
    taught.add_argument("--becomes", choices=lessons.BECOMES)
    taught.add_argument("--routes", help="who acts on it, by commas: " + ", ".join(lessons.ROUTES))
    taught.add_argument("--route", default="model", choices=tuple(lessons.ROUTES))
    taught.add_argument("--keys", help="the checks it's about: capture:FAIL,thin (any verdict)")
    taught.add_argument(
        "--part-kind",
        help="the kind of part it's for, or `general` for every kind; empty takes its kind away",
    )
    taught.add_argument("--as", dest="became", choices=tuple(lessons.BECAME))
    taught.add_argument("--where", default="", help="where it is now: owner/repo#n, or a path")
    taught.add_argument("--score", choices=tuple(lessons.SCORES))
    taught.add_argument("--calls", help="the calls that show it, by commas")
    args = top.parse_args()
    if getattr(args, "glass_lips", None):
        try:
            args.glass_lips = standing.lips_from(args.glass_lips)
        except ValueError as exc:
            top.error(str(exc))
    root = args.root.expanduser().resolve()
    folder = root / str(getattr(args, "name", ""))
    signal.signal(signal.SIGTERM, _interrupted)
    try:
        if args.command == "status":
            state = json.loads((folder / "state.json").read_text(encoding="utf-8"))
            keys = ("stage", "round", "stop", "ending", "restarts", "stops")
            print(json.dumps({k: state.get(k) for k in keys}, indent=1))
            return 0
        if args.command == "summary":
            print(json.dumps(summarise(folder), indent=1))
            return 0
        if args.command == "stop":
            (folder / "stop").touch()
            print(f"it stops before its next call: {folder / 'stop'}")
            return 0
        if args.command == "read-back":
            ledger = DesignLedger(args.ledger or root / "ledger.sqlite")
            print(json.dumps(records.read_back(folder, ledger), indent=1))
            return 0
        if args.command == "lessons":
            print(_lessons(args, DesignLedger(args.ledger or root / "ledger.sqlite")))
            return 0
        if args.command in ("refine", "refined", "proposal"):
            return _refine(args, folder, DesignLedger(args.ledger or root / "ledger.sqlite"))
        if args.command == "scores":
            return _scores(args, folder, root)
        if args.command == "replay":
            with only_session(args.out.expanduser()):
                return _replay(args, folder)
        with only_session(root):
            if args.command == "resume" and args.effort and (args.approve or args.close):
                raise Refused(
                    "--effort goes with a resume that goes on: an approval or a close sets none, "
                    "and its after-action review goes at the run's own"
                )
            if getattr(args, "trim_reasoning_at", None) is not None and args.trim_reasoning_at < 0:
                # Before anything of the resume is kept, as `--effort` is.
                raise Refused("--trim-reasoning-at is a count of tokens: 0 turns it off")
            if (
                args.command == "resume"
                and args.trim_reasoning_at is not None
                and (args.approve or args.close)
            ):
                raise Refused(
                    "--trim-reasoning-at goes with a resume that goes on: an approval or a close "
                    "sets none"
                )
            if args.command == "resume" and args.approve:
                note = args.note.read_text(encoding="utf-8") if args.note else ""
                ending = Run.load(folder, _no_model).approve(args.by, note)
                print(f"approved, by {args.by}. The ledger holds it, in `decisions`.")
                if ending.name != APPROVED:
                    return 20
                print(_studies(folder, root, args))
                print(_after_action(folder))
                return 0
            if args.command == "resume" and args.close:
                if args.reopen_needs:
                    raise Refused("a closed run doesn't go on, so its needs aren't reopened")
                if not args.note:
                    raise Refused("a close needs --note FILE: the model's lessons start from it")
                note = args.note.read_text(encoding="utf-8")
                ending = Run.load(folder, _no_model).close(args.by, note)
                if "tweak_dropped" in ending.said:
                    print(
                        f"tweak {ending.said['tweak_dropped']} dropped, by {args.by}: the work "
                        f"folder is as approved, and approval {ending.said.get('approval')} "
                        "stands. The ledger holds it, in `tweaks`."
                    )
                    return 0
                was = ending.said["was"]["name"] or "not recorded as ended"
                print(
                    f"closed without approval, by {args.by}: it was {was}. The ledger holds it, "
                    "in `decisions`."
                )
                print(_after_action(folder))
                return 20
            if args.command == "after-action":
                print(_after_action(folder))
                return 0
            send = Sender()
            _ready(send)
            if args.command == "start":
                request = args.request.read_text(encoding="utf-8")
                if args.right:
                    try:
                        scores.load_right(args.right)
                    except scores.NotRight as exc:
                        raise Refused(str(exc)) from exc
                trim_at = TRIM_AT if args.trim_reasoning else (args.trim_reasoning_at or 0)
                limits = Limits(
                    trim_reasoning_at=trim_at, start_lessons_chars=args.start_lessons_chars
                )
                run = Run.start(
                    root,
                    args.name,
                    request,
                    args.reference,
                    send,
                    limits,
                    assembly_run=args.assembly_run,
                    glass_lips=args.glass_lips,
                    effort=args.effort,
                )
                # Seen at the start, before the model's first call (mqucifer/print-shop#445).
                print(run.state.toolset_line, flush=True)
                if args.right:
                    scores.keep_right(run.folder, args.right, run.ledger)
            elif args.command == "tweak":
                run = Run.load(folder, send)
                (folder / "stop").unlink(missing_ok=True)
                change = args.change.read_text(encoding="utf-8")
                for line in run.tweak(args.by, change, args.regions):
                    print(line, flush=True)
            else:
                run = Run.load(folder, send)
                (folder / "stop").unlink(missing_ok=True)
                note = args.note.read_text(encoding="utf-8") if args.note else ""
                if args.fresh and not args.send_back:
                    raise Refused("--fresh goes with --send-back: it starts its conversation again")
                if args.assembly_run:
                    run.mark_assembly_run(args.by or args.note_from)
                if args.glass_lips:
                    run.set_glass_lips(args.glass_lips, args.by or args.note_from)
                if args.effort:
                    run.set_effort(args.effort, args.by or args.note_from)
                if args.trim_reasoning_at is not None:
                    run.set_trim_reasoning(args.trim_reasoning_at, args.by or args.note_from)
                if args.send_back:
                    told = run.send_back(args.by, note, args.reopen_needs, args.fresh)
                else:
                    told = run.resume(note, args.reopen_needs, args.note_from)
                # Said before the model goes on, so a reopening that left the fixed needs
                # locked can be stopped and done again (mqucifer/print-shop#66).
                for line in told:
                    print(line, flush=True)
            _offering(run, args.offer_memory)
            ending = run.drive()
            print(what_next(run, ending))
    except (
        Refused, lessons.Refused, replays.Refused, NoChoice, FileNotFoundError, LookupError
    ) as refused:
        print(f"refused: {refused}", file=sys.stderr)
        return 3
    return 10 if ending.name in WAITING else 20


if __name__ == "__main__":
    sys.exit(main())
