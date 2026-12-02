"""An assembly run's steps: the order its parts go together in (mqucifer/print-shop#434).

No Docker: a scripted model drives each run, and a box answers each `fit-on` by a rule of which
part is in whose way, as the planted parts in `cae_cases/assembly_steps.py` read for real
(`test_assembly_steps_cae.py`). Made up here: a two-piece post, its lower and upper pieces joined
by a tenon slid down through a plate bolted between them; a spool, one piece, flanged at both
ends, with a ring round its shaft between them; a tail latched into a socket; and a row of twenty
blocks, one pair proposed the wrong way round.
"""

from __future__ import annotations

import hashlib
import json
import shlex
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest

from print_shop.bench import arm as arm_module
from print_shop.rounds import end_checks, paths, steps, transcript
from print_shop.rounds.box import Ran
from print_shop.rounds.run import Run
from tests import test_assembly_part as parts_test
from tests.rounds_fakes import Scripted, tool

ROW = [f"p{k}" for k in range(20)]
NAMES = ("lower", "plate", "upper", "spool", "ring", "tail", "socket", *ROW)
FILES = {name: f"ISO-10303-21;\n#1=BLOCK('{name}');\n".encode() for name in NAMES}


def parts(*names: str) -> list[dict[str, Any]]:
    return [{"name": n, "file": f"references/{n}.step", "layers": "z"} for n in names]


POST: dict[str, Any] = {
    "parts": parts("lower", "plate", "upper"),
    "joints": [
        {"between": ["upper", "lower"], "kind": "dovetail", "slides": "-z"},
        {
            "between": ["plate", "lower"],
            "kind": "bolted",
            "bolt": "m4-8.8",
            "insert": "m4-heat-set",
            "at": [[20, 0, 100]],
        },
    ],
}
#: Lower, plate, upper: what goes on.
IN_ORDER = [{"parts": ["lower"]}, {"parts": ["plate"], "way": "-z"}, "upper"]
#: The leg joined first, then the plate dropped over it: what the design run's check read.
JOINED_FIRST = [{"parts": ["lower", "upper"], "way": "-z"}, {"parts": ["plate"], "way": "-z"}]
SPOOL: dict[str, Any] = {
    "parts": parts("spool", "ring"),
    "steps": [{"parts": ["spool"], "way": "+z"}, {"parts": ["ring"], "way": "-z"}],
}
LATCH: dict[str, Any] = {
    "parts": parts("socket", "tail"),
    "joints": [{"between": ["tail", "socket"], "kind": "dovetail", "slides": "-z"}],
}
#: Twenty blocks in a row, each on the one before; p7 has to go before p6, and is proposed after.
ROWED: dict[str, Any] = {"parts": parts(*ROW), "steps": [{"parts": [n], "way": "-z"} for n in ROW]}


def place(part: str) -> dict[str, Any]:
    """Where a part in the way is met, as `fit-on` would give it."""
    return {
        "file": f"references/{part}.step",
        "read_as": f"references/{part}.step",
        "box": [[-10.0, -10.0, 110.0], [10.0, 10.0, 120.0]],
        "depth_mm": 4.5,
        "across": [1.0, 0.0, 0.0],
        "out_mm": 6.0,
        "seated": False,
    }


Rule = Callable[[list[str], list[str], str], "str | None"]


def in_the_way(moving: list[str], onto: list[str], along: str) -> str | None:
    """The planted parts' rule, the part in the way or None: the plate can't pass the upper
    piece, the lower can't come down through the plate, nothing gets the ring past a flange,
    the latch's hook passes the socket, and p7 can't go on over p6."""
    if "plate" in moving and "upper" in onto:
        return "upper"
    if "lower" in moving and "plate" in onto and along == "+z":
        return "plate"
    if "ring" in moving and "spool" in onto:
        return "spool"
    if "spool" in moving and "ring" in onto:
        return "ring"
    if "tail" in moving and "socket" in onto:
        return "socket"
    if "socket" in moving and "tail" in onto:
        return "tail"
    if "p7" in moving and "p6" in onto:
        return "p6"
    return None


class Box(parts_test.Box):
    """`test_assembly_part.Box`, with `fit-on` answered by `in_the_way`, an arm found only on
    the files in `arms`, and `bend` reading `bends` there."""

    def __init__(self, work: Path, *answers: Any) -> None:
        super().__init__(work, *answers)
        self.ways: list[list[str]] = []
        #: Each file an arm is found on, and `bend`'s verdict there: one, or one a layers axis.
        self.arms: dict[str, Any] = {}

    def said(
        self, args: list[str], verdict: str, numbers: dict[str, Any], where: Path | None
    ) -> Ran:
        self.asked.append(args)
        here = where or self.work
        (here / "bench-out").mkdir(exist_ok=True)
        n = len(self.asked)
        record = {"verdict": verdict, "why": verdict.lower(), "numbers": numbers}
        (here / "bench-out" / f"{n}.json").write_text(json.dumps(record))
        code = 0 if verdict in ("CLEAR", "OK") else 2
        return Ran(code, f"verdict: {verdict}\nsaved: bench-out/{n}.txt and .json\n", 0.1)

    def bench(self, args: list[str], where: Path | None = None, timeout: int | None = None) -> Ran:
        if "bend" in args:
            file = args[args.index("bend") + 1]
            verdict = self.arms[file]
            if isinstance(verdict, dict):
                verdict = verdict[args[args.index("--layers") + 1]]
            return self.said(args, verdict, {"across_layers_pct": 0.3}, where)
        if "fit-on" not in args:
            return super().bench(args, where, timeout)
        self.ways.append(args)
        moving, along, onto = way(args)
        blocker = in_the_way(moving, onto, along)
        numbers = {
            "places": [place(blocker)] if blocker else [],
            "moving": f"references/{moving[0]}.step",
            "placed": {},
        }
        return self.said(args, "BLOCKED" if blocker else "CLEAR", numbers, where)

    def helper(
        self, module: str, args: list[str], timeout: int = 120, where: Path | None = None
    ) -> Ran:
        if module == "arm":
            if args[0] in self.arms:
                said = {
                    "found": True,
                    "arm": [[-2.6, -0.7, 9.9], [2.6, 1.7, 30.0]],
                    "root": ["z", 30.0],
                    "toward": "+y",
                }
            else:
                said = {"found": False, "why": "nothing there stands free from a root to a tip"}
            return Ran(0, arm_module.MARK + json.dumps(said), 0.1)
        return super().helper(module, args, timeout, where)


def way(args: list[str]) -> tuple[list[str], str, list[str]]:
    """What a `fit-on` moved, its way out, and onto which parts."""
    words = args[args.index("fit-on") :]
    moving = [words[words.index("--as") + 1]]
    if "--with" in words:
        moving += words[words.index("--with") + 1 : words.index("--onto")]
    onto = words[words.index("--part") + 1 : words.index("--placed")]
    return moving, words[words.index("--along") + 1], onto


def ways(box: Any) -> list[tuple[list[str], str, list[str]]]:
    return [way(args) for args in box.ways]


REQUEST = """\
Put the given parts together as one assembly. They're approved: don't change them.

## Kind
furniture-assembly

## Requirements
- Nothing passes into anything.

## Stops
- no plan
"""
DONE = {
    "script": "make.py",
    "part": ["table.json"],
    "fix_shape": "first",
    "closing": "Put together.",
}


def broken_down(names: list[str]) -> Any:
    return tool(
        "breakdown",
        parts=[{"name": n, "what": f"the given {n}, unchanged"} for n in names],
        joins=[{"parts": [a, b], "how": "put together"} for a, b in pairwise(names)],
        look=["the given parts together"],
        **{"from": "the request"},
    )


def need(files: list[str]) -> dict[str, Any]:
    return {
        "id": "apart",
        "what": "nothing passes into anything",
        "source": "request",
        "quote": "Nothing passes into anything.",
        "covers": ["R1"],
        "check": {
            "by": "bench",
            "measures": "fit",
            "command": "clearance " + " ".join(files) + " --placed table.json",
            "verdicts": ["CLEAR", "TOUCHING"],
        },
    }


def _run(
    root: Path,
    assembly: dict[str, Any],
    *after: Any,
    request: str = REQUEST,
    extra: dict[str, bytes] | None = None,
) -> Run:
    names = [p["name"] for p in assembly["parts"]]
    files = [p["file"] for p in assembly["parts"]]
    folder = root / "given"
    folder.mkdir(exist_ok=True)
    for name in names:
        (folder / f"{name}.step").write_bytes(FILES[name])
    for name, data in (extra or {}).items():
        (folder / name).write_bytes(data)
    model = Scripted(
        [broken_down(names)],
        [tool("needs", needs=[need(files)])],
        [tool("done", **DONE)],
        *[[one] for one in after],
        [tool("blocked", reason="Out of turns.")],
    )
    given = [folder / f"{n}.step" for n in names] + [folder / n for n in extra or {}]
    run = Run.start(root / "runs", "r", request, given, model, sleep=lambda _: None)
    (run.work / "make.py").write_text("print('placed')\n")
    (run.work / "table.json").write_text(json.dumps(assembly))
    pairs = [{"a": names[0], "b": names[1], "verdict": "TOUCHING"}]
    box: Any = Box(run.work, "CLEAR", ("TOUCHING", {"pairs": pairs}))
    run.box = box
    run.tools.box = box
    return run


def done_reply(run: Run) -> dict[str, Any]:
    events = transcript.events_of(run.session.events)
    return [e for e in events if e["kind"] == "tool" and e["name"] == "done"][0]


# The order


def test_lower_plate_upper_goes_on_at_every_step_and_the_stop_numbers_them(
    tmp_path: Path,
) -> None:
    run = _run(tmp_path, {**POST, "steps": IN_ORDER})
    assert run.drive().name == "met"
    reply = done_reply(run)["reply"]
    assert f"{steps.HEADING}:" in reply
    assert "from the assembly's `steps`, each go on against what's in place" in reply, reply
    # Each step read against only what's in place: the plate onto the lower piece, then the
    # upper piece down its tenon, its way out +z from the dovetail's slide -z.
    assert ways(run.box) == [(["plate"], "+z", ["lower"]), (["upper"], "+z", ["lower", "plate"])]
    command = run.box.ways[0]  # type: ignore[attr-defined]
    assert shlex.join(command[command.index("fit-on") :]) == (
        "fit-on references/plate.step --as plate --onto references/lower.step --part lower "
        "--placed table.json --along +z --from clear"
    )
    stop = run.folder / "approvals" / "1"
    text = (stop / "stop.md").read_text()
    assert f"## {steps.HEADING}" in text
    assert "1. Stand `lower` (`references/lower.step`) where it goes." in text
    assert (
        "2. Bring `plate` (`references/plate.step`) on along -z, onto `lower`, and fix it: "
        "bolted to `lower`." in text
    )
    assert (
        "3. Bring `upper` (`references/upper.step`) on along -z, onto `lower` and `plate`, and "
        "fix it: slid into its dovetail with `lower`." in text
    )
    # A picture a step, the part going on in orange, kept at the stop.
    for n in (1, 2, 3):
        assert (stop / "steps" / f"step-{n}.png").is_file()
        assert f"- step {n}: {stop / 'steps' / f'step-{n}.png'}" in text
    (render,) = [a for a in run.box.asked if "steps-render/3" in a]  # type: ignore[attr-defined]
    assert "--look=references/upper.step=orange:step 3 upper" in render
    assert render[render.index("--part") + 1 : render.index("--placed")] == [
        "lower",
        "plate",
        "upper",
    ]
    # The steps beside the assembly file, in the ledger, and its standing row.
    kept = json.loads((stop / "steps.json").read_text())
    assert (kept["works"], kept["status"]) == (True, steps.WORKS)
    assert [s["parts"] for s in kept["steps"]] == [["lower"], ["plate"], ["upper"]]
    assert (stop / "table.json").read_text() == (run.work / "table.json").read_text()
    (row,) = run.ledger.rows("SELECT steps FROM assemblies")
    assert json.loads(row["steps"])["works"] is True
    (stood,) = run.ledger.rows("SELECT * FROM standing WHERE check_name=?", steps.CHECK)
    assert stood["passed"] == 1


def test_the_leg_joined_first_is_refused_and_the_proposal_mended_to_lower_plate_upper(
    tmp_path: Path,
) -> None:
    run = _run(tmp_path, {**POST, "steps": JOINED_FIRST})
    assert run.drive().name == "met"
    reply = done_reply(run)["reply"]
    assert "don't all go on" in reply, reply
    assert (
        "The first step of the proposal that doesn't go on: `plate`, onto `lower` and `upper`"
        in reply
    )
    assert "in the way: `references/upper.step` at (-10, -10, 110) to (10, 10, 120)" in reply
    # No arm gives way where it's blocked: said, and the step isn't taken.
    assert "what would have to give way, at `references/upper.step`" in reply
    kept = json.loads((run.folder / "rounds" / "001" / "steps.json").read_text())
    assert [s["parts"] for s in kept["steps"]] == [["lower"], ["plate"], ["upper"]]
    assert all(r["verdict"] in ("CLEAR", steps.FIRST) for s in kept["steps"] for r in s["reads"])
    assert kept["blocked"]["verdict"] == "BLOCKED"
    # The plate moved before what blocked it, the leg; the leg, blocked on the plate as one
    # body, split where it stands; its lower piece, blocked by the plate, moved before it.
    assert ways(run.box) == [
        (["upper"], "+z", ["lower"]),
        (["plate"], "+z", ["lower", "upper"]),
        (["lower", "upper"], "+z", ["plate"]),
        (["lower"], "+z", ["plate"]),
        (["plate"], "+z", ["lower"]),
        (["upper"], "+z", ["lower", "plate"]),
    ]


def test_an_object_no_order_works_for_is_sent_back_and_an_ask_shows_it_at_the_top(
    tmp_path: Path,
) -> None:
    ask = tool(
        "ask",
        question="The ring can't go on the spool in any order. Is the spool meant as one piece?",
        variants=[{"name": "A", "files": ["references/spool.step", "references/ring.step"]}],
    )
    sent = tool("send_ask", says="The spool and the ring on it.")
    run = _run(tmp_path, SPOOL, ask, sent)
    assert run.drive().name == "ask"
    done = done_reply(run)
    assert done["detail"]["met"] is False, done["reply"]
    reply = done["reply"]
    assert reply.startswith("Round 1: not met yet. Every need passed, " + steps.DIDNT)
    assert "- DOESN'T PASS: no order works." in reply
    assert "The first step of the proposal that doesn't go on: `ring`, onto `spool`." in reply
    assert "in the way: `references/spool.step` at (-10, -10, 110) to (10, 10, 120)" in reply
    assert steps.SENT_BACK_SAID in reply
    assert not (run.folder / "approvals").exists()
    # Both orders were read, and neither taken.
    assert sorted(ways(run.box)) == [(["ring"], "+z", ["spool"]), (["spool"], "-z", ["ring"])]
    (stood,) = run.ledger.rows("SELECT * FROM standing WHERE check_name=?", steps.CHECK)
    assert (stood["passed"], stood["verdict"]) == (0, steps.SENT_BACK)
    # A person asked sees it first, under the question.
    question = (run.folder / "asks" / "1" / "question.md").read_text()
    heading = f"## {steps.HEADING}: as the last `done` read it, it doesn't pass"
    assert heading in question
    assert question.index(heading) < question.index("What the model says")
    assert "- DOESN'T PASS: no order works." in question


def test_a_step_with_no_way_on_is_sent_back_to_the_model_to_give_it(tmp_path: Path) -> None:
    run = _run(tmp_path, {**POST, "steps": ["lower", "plate", "upper"]})
    assert run.drive().name == "blocked"
    done = done_reply(run)
    assert done["detail"]["met"] is False
    reply = done["reply"]
    assert (
        "- DOESN'T PASS: can't tell the order, as a step has no way on. no way on for `plate`"
        in reply
    )
    assert '`{"parts": ["plate"], "way": "-z"}`' in reply
    assert "in 0" not in reply
    assert ways(run.box) == []


def test_a_latch_reads_blocked_and_bends_past_so_it_goes_on_as_a_snap(tmp_path: Path) -> None:
    run = _run(tmp_path, LATCH)
    run.box.arms = {"references/tail.step": "OK"}  # type: ignore[attr-defined]
    assert run.drive().name == "met"
    kept = json.loads((run.folder / "approvals" / "1" / "steps.json").read_text())
    assert kept["works"] is True
    (read,) = kept["steps"][1]["reads"]
    assert (read["verdict"], read["snaps"]) == ("BLOCKED", True)
    assert read["bends"][0]["verdict"] == "OK"
    assert read["bends"][0]["command"].startswith("bend references/tail.step --arm ")
    text = (run.folder / "approvals" / "1" / "stop.md").read_text()
    assert "It's a snap: at every place it passes, an arm gives way and `bend` reads it OK" in text


def test_a_latch_whose_bend_fails_doesn_t_go_on(tmp_path: Path) -> None:
    run = _run(tmp_path, LATCH)
    run.box.arms = {"references/tail.step": "FAIL"}  # type: ignore[attr-defined]
    assert run.drive().name == "blocked"
    done = done_reply(run)
    assert done["detail"]["met"] is False
    assert "- DOESN'T PASS: no order works." in done["reply"]
    assert "reads FAIL" in done["reply"]


#: The tab's arm bends past along its layers in z, and is over its limit along x.
BY_LAYERS = {"x": "FAIL", "y": "FAIL", "z": "OK"}
TAIL_SHA = hashlib.sha256(FILES["tail"]).hexdigest()


def approved_on(run: Run, side: str) -> None:
    """A made-up approving run in the run's own ledger: its stop for approval printed the tail,
    by what it holds, on `side`."""
    run.ledger.run_started(
        "tail-run",
        request_sha="",
        events="",
        harness_commit="",
        skills_sha="",
        image="",
        image_id="",
        alias="",
        limits={},
    )
    holds = paths.content_hash("tail.step", FILES["tail"])
    run.ledger.approval_asked(
        "tail-run",
        1,
        round=1,
        at_call=1,
        sheet=None,
        sheet_sha=None,
        part_rows=[],
        part_hashes={"tail.step": holds},
        closing="",
        review={"folder": "review", "on_bed": {"tail.step": side}},
    )


APPROVED = REQUEST.replace(
    "## Kind", f"`tail.step` {TAIL_SHA[:12]} approved in tail-run\n\n## Kind"
)


@pytest.mark.parametrize(
    ("side", "goes"), [("-x", False), ("-z", True)], ids=["printed-on-x", "printed-on-z"]
)
def test_a_bend_reads_the_layers_the_approving_run_printed_the_part_with(
    tmp_path: Path, side: str, goes: bool
) -> None:
    """The assembly file says the tail's layers run along z, where its tab bends past. The run
    that approved it printed it on its -x side: that's what's read, and it's over its limit."""
    run = _run(tmp_path, LATCH, request=APPROVED)
    approved_on(run, side)
    run.box.arms = {"references/tail.step": BY_LAYERS}  # type: ignore[attr-defined]
    run.drive()
    kept = json.loads((run.folder / "rounds" / "001" / "steps.json").read_text())
    assert kept["works"] is goes
    asked = run.box.asked  # type: ignore[attr-defined]
    layers = [a[a.index("--layers") + 1] for a in asked if "bend" in a]
    assert layers and set(layers) == {side[1]}, layers
    said = "\n".join(kept["said"])
    assert (
        f"its layers along {side[1]} from `tail-run`'s `on_bed` at its stop for approval 1" in said
    )


def test_a_bend_reads_a_sidecar_s_down_where_no_run_records_it(tmp_path: Path) -> None:
    sidecar = {"tail.part.json": json.dumps({"down": "-x"}).encode()}
    run = _run(tmp_path, LATCH, extra=sidecar)
    run.box.arms = {"references/tail.step": BY_LAYERS}  # type: ignore[attr-defined]
    run.drive()
    kept = json.loads((run.folder / "rounds" / "001" / "steps.json").read_text())
    assert kept["works"] is False
    assert "from its sidecar `references/tail.part.json`, `down` -x" in "\n".join(kept["said"])


def test_with_no_print_pose_recorded_every_axis_is_bent_and_the_worst_taken(
    tmp_path: Path,
) -> None:
    """The model's `layers: z` would pass it: with nothing recording how the tail prints, it's
    bent along each axis, x and y read FAIL, and it doesn't go on."""
    assert all(p["layers"] == "z" for p in LATCH["parts"])
    run = _run(tmp_path, LATCH)
    run.box.arms = {"references/tail.step": BY_LAYERS}  # type: ignore[attr-defined]
    assert run.drive().name == "blocked"
    kept = json.loads((run.folder / "rounds" / "001" / "steps.json").read_text())
    assert kept["works"] is False and kept["status"] == steps.SENT_BACK
    said = "\n".join(kept["said"])
    assert "so it was bent with its layers along each axis, and the worst taken: x FAIL" in said


# The search, alone


class Reads:
    """A box that answers `fit-on` by `in_the_way`, counting."""

    def __init__(self, work: Path) -> None:
        self.box = Box(work)
        (work / "references").mkdir(exist_ok=True)
        for name, data in FILES.items():
            (work / "references" / f"{name}.step").write_bytes(data)

    def order(self, assembly: dict[str, Any]) -> steps.Order:
        (self.box.work / "table.json").write_text(json.dumps(assembly))
        box: Any = self.box
        return steps.find(box, self.box.work, self.box.work / "kept", "table.json")


def test_twenty_blocks_with_one_pair_the_wrong_way_round_are_mended_in_a_reading_a_part(
    tmp_path: Path,
) -> None:
    reads = Reads(tmp_path)
    order = reads.order(ROWED)
    assert order.works and not order.spent
    found = [s.step.parts[0] for s in order.steps]
    assert found == [*ROW[:6], "p7", "p6", *ROW[8:]]
    # p1 to p7 as proposed, then p7 and p6 again where they're swapped, and p8 on.
    assert order.readings == 7 + 2 + 12 == len(reads.box.ways)
    assert order.most == steps.PER_PART * 20


def test_a_reading_answers_one_against_more_or_fewer_parts_without_reading_again(
    tmp_path: Path,
) -> None:
    reads = Reads(tmp_path)
    order = reads.order({**POST, "steps": JOINED_FIRST})
    assert order.works
    plate = [w for w in ways(reads.box) if w[0] == ["plate"]]
    assert plate == [(["plate"], "+z", ["lower", "upper"]), (["plate"], "+z", ["lower"])]
    assert order.readings == len(reads.box.ways)


def test_past_the_most_readings_no_order_is_found_and_it_s_cant_tell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(steps, "MOST_READS", 1)
    monkeypatch.setattr(steps, "PER_PART", 0)
    order = Reads(tmp_path).order({**POST, "steps": JOINED_FIRST})
    assert (order.works, order.spent, order.readings, order.status) == (
        False,
        True,
        1,
        steps.UNSURE,
    )
    assert "can't tell: no order was found in 1 `fit-on` readings" in "\n".join(steps.said(order))


@pytest.mark.parametrize(
    ("given", "why"),
    [
        (["lower", "nope"], "`steps` names 'nope'"),
        (["lower", "lower"], "names lower twice"),
        ([{"parts": ["plate"], "way": "down"}], "`steps` is a list"),
        ("lower", "`steps` is a list"),
    ],
)
def test_steps_that_can_t_be_read_are_sent_back(tmp_path: Path, given: Any, why: str) -> None:
    order = Reads(tmp_path).order({**POST, "steps": given})
    assert why in order.unread and order.status == steps.SENT_BACK
    assert steps.said(order)[0].startswith("- DOESN'T PASS: the assembly's `steps` can't be read")


def test_with_no_steps_each_part_is_a_step_in_the_assembly_s_order(tmp_path: Path) -> None:
    (tmp_path / "table.json").write_text(json.dumps(POST))
    found = steps.shape(tmp_path, "table.json")
    assert [s.parts for s in found.proposed] == [("lower",), ("plate",), ("upper",)]
    assert found.proposed_from == "the assembly's parts, in its order"


def test_the_assembly_kept_beside_the_steps_is_the_one_read(tmp_path: Path) -> None:
    (tmp_path / "table.json").write_text(json.dumps(POST))
    kept = steps.keep(steps.Order("table.json"), tmp_path, tmp_path / "stop")
    assert kept.name == "steps.json"
    copied = (tmp_path / "stop" / "table.json").read_bytes()
    original = (tmp_path / "table.json").read_bytes()
    assert hashlib.sha256(copied).hexdigest() == hashlib.sha256(original).hexdigest()


# A design run's end check (the issue's point 4)


class OneBody:
    """A box whose `fit-on` slides a given two-piece leg as one body past a printed shelf."""

    def __init__(self, work: Path, solids: int) -> None:
        self.work, self.solids = work, solids

    def bench(self, args: list[str], where: Path | None = None, timeout: int | None = None) -> Ran:
        shelf = {**place("x"), "file": "shelf.step", "read_as": "shelf.step"}
        numbers = {"places": [shelf], "moving_solids": self.solids, "moving": "references/leg.step"}
        record = {"verdict": "BLOCKED", "why": "blocked", "numbers": numbers}
        here = where or self.work
        (here / "bench-out").mkdir(exist_ok=True)
        (here / "bench-out" / "1.json").write_text(json.dumps(record))
        return Ran(2, "verdict: BLOCKED\nsaved: bench-out/1.txt and .json\n", 0.1)

    def helper(
        self, module: str, args: list[str], timeout: int = 120, where: Path | None = None
    ) -> Ran:
        said = {"found": False, "why": "nothing there stands free from a root to a tip"}
        return Ran(0, arm_module.MARK + json.dumps(said), 0.1)


@pytest.mark.parametrize("solids", [2, 1])
def test_a_given_leg_of_two_pieces_slid_as_one_body_is_said_so(tmp_path: Path, solids: int) -> None:
    for name in ("shelf.step", "references/leg.step"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("x")
    way_on = end_checks.Way("leg", "references/leg.step", ("shelf.step",), "+z", "call 4's slide")
    box: Any = OneBody(tmp_path, solids)
    (checked,) = end_checks.read(box, [way_on], {}, tmp_path, tmp_path / "kept")
    assert checked.verdict == "BLOCKED" and not checked.fails()
    said = "\n".join(end_checks.said([checked]))
    if solids == 2:
        assert checked.pieces == 2 and checked.plain()["pieces"] == 2
        assert "for the assembly run to read" in said
        assert "is 2 pieces in one file, and `fit-on` slid them as one body" in said
        assert "names each piece as a part of its own" in said
    else:
        assert checked.pieces == 0 and "for a person to judge" in said
        assert "slid them as one body" not in said


def test_a_two_piece_reference_over_a_printed_arm_s_limit_still_doesn_t_pass() -> None:
    """Never weakened: a printed arm of the run's own that `bend` reads over its limit fails,
    whatever slides past it."""
    way_on = end_checks.Way("leg", "references/leg.step", ("shelf.step",), "+z", "call 4's slide")
    checked = end_checks.Checked(way_on, "BLOCKED", "blocked", False, pieces=2)
    box = [[-10.0, -10.0, 110.0], [10.0, 10.0, 120.0]]
    one = end_checks.Place(0, "shelf.step", box, 4.5, "x", 6.0, False, end_checks.OVER)
    one.arm_file, one.verdict, one.command = "shelf.step", "FAIL", "bend shelf.step ..."
    one.arm = {"arm": [[0, 0, 0], [1, 1, 1]], "root": ["z", 0.0], "toward": "-x"}
    checked.places.append(one)
    assert checked.fails()
    assert "DOESN'T PASS" in end_checks.said([checked])[0]


def test_an_order_that_can_t_be_told_leads_the_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(steps, "MOST_READS", 1)
    monkeypatch.setattr(steps, "PER_PART", 0)
    run = _run(tmp_path, {**POST, "steps": JOINED_FIRST})
    assert run.drive().name == "met"
    text = (run.folder / "approvals" / "1" / "stop.md").read_text()
    lead = f"## {steps.UNTOLD}\n\n- can't tell: no order was found in 1 `fit-on` readings"
    assert lead in text
    assert text.index(lead) < text.index("## What the model said")
