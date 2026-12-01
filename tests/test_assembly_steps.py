"""An assembly run's steps: the order its parts go together in (mqucifer/print-shop#434).

No Docker: a scripted model drives each run, and a box answers each `fit-on` by a rule of which
parts are in whose way, as the planted parts in `cae_cases/assembly_steps.py` read for real
(`test_assembly_steps_cae.py`). Made up here: a two-piece post, its lower and upper pieces joined
by a tenon slid down through a plate bolted between them; and a spool, one piece, flanged at both
ends, with a ring round its shaft between them.
"""

from __future__ import annotations

import hashlib
import json
import shlex
from pathlib import Path
from typing import Any

import pytest

from print_shop.bench import arm as arm_module
from print_shop.rounds import end_checks, steps, transcript
from print_shop.rounds.box import Ran
from print_shop.rounds.run import Run
from tests import test_assembly_part as parts_test
from tests.rounds_fakes import Scripted, tool

FILES = {
    name: f"ISO-10303-21;\n#1=BLOCK('{name}');\n".encode()
    for name in ("lower", "plate", "upper", "spool", "ring")
}
POST: dict[str, Any] = {
    "parts": [
        {"name": "lower", "file": "references/lower.step", "layers": "z"},
        {"name": "plate", "file": "references/plate.step", "layers": "z"},
        {"name": "upper", "file": "references/upper.step", "layers": "z"},
    ],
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
#: Lower, plate, upper: what reads clear.
IN_ORDER = [{"parts": ["lower"]}, {"parts": ["plate"], "way": "-z"}, "upper"]
#: The leg joined first, then the plate dropped over it: what the design run's check read.
JOINED_FIRST = [{"parts": ["lower", "upper"], "way": "-z"}, {"parts": ["plate"], "way": "-z"}]
SPOOL: dict[str, Any] = {
    "parts": [
        {"name": "spool", "file": "references/spool.step", "layers": "z"},
        {"name": "ring", "file": "references/ring.step", "layers": "z"},
    ],
    "steps": [{"parts": ["spool"], "way": "+z"}, {"parts": ["ring"], "way": "-z"}],
}
#: Where the plate meets the upper piece dropped over it, as `fit-on` would give it.
PLACE = {
    "file": "references/upper.step",
    "read_as": "references/upper.step",
    "box": [[-10.0, -10.0, 110.0], [10.0, 10.0, 120.0]],
    "depth_mm": 4.5,
    "across": [1.0, 0.0, 0.0],
    "out_mm": 6.0,
    "seated": False,
}


def blocked(moving: list[str], onto: list[str]) -> bool:
    """The planted parts' rule: the plate can't pass the upper piece, the post's two pieces
    can't go round the plate as one, and nothing gets the ring past a flange."""
    if "plate" in moving and "upper" in onto:
        return True
    if {"lower", "upper"} <= set(moving) and "plate" in onto:
        return True
    return {"spool", "ring"} <= set(moving) | set(onto)


class Box(parts_test.Box):
    """`test_assembly_part.Box`, with `fit-on` answered by `blocked` and `arm` finding none."""

    def __init__(self, work: Path, *answers: Any) -> None:
        super().__init__(work, *answers)
        self.ways: list[list[str]] = []

    def bench(self, args: list[str], where: Path | None = None, timeout: int | None = None) -> Ran:
        if "fit-on" not in args:
            return super().bench(args, where, timeout)
        self.asked.append(args)
        self.ways.append(args)
        words = args[args.index("fit-on") :]
        moving = [words[words.index("--as") + 1]]
        if "--with" in words:
            at = words.index("--with") + 1
            moving += words[at : words.index("--onto")]
        at = words.index("--part") + 1
        onto = words[at : words.index("--placed")]
        stuck = blocked(moving, onto)
        place = dict(PLACE)
        if "ring" in moving or "spool" in moving:
            place.update(file="references/spool.step", read_as="references/spool.step")
        numbers = {"places": [place] if stuck else [], "moving": moving[0], "placed": {}}
        verdict = "BLOCKED" if stuck else "CLEAR"
        record = {
            "verdict": verdict,
            "why": f"{verdict.lower()}: {' '.join(moving)}",
            "numbers": numbers,
        }
        here = where or self.work
        (here / "bench-out").mkdir(exist_ok=True)
        n = len(self.asked)
        (here / "bench-out" / f"{n}.json").write_text(json.dumps(record))
        return Ran(
            2 if stuck else 0, f"verdict: {verdict}\nsaved: bench-out/{n}.txt and .json\n", 0.1
        )

    def helper(
        self, module: str, args: list[str], timeout: int = 120, where: Path | None = None
    ) -> Ran:
        if module == "arm":
            said = {"found": False, "why": "nothing there stands free from a root to a tip"}
            return Ran(0, arm_module.MARK + json.dumps(said), 0.1)
        return super().helper(module, args, timeout, where)


REQUEST = """\
Put the given parts together as one assembly. They're approved: don't change them.

## Kind
assembly

## Requirements
- Nothing passes into anything.

## Stops
- no plan
"""
BROKEN_DOWN = {
    "post": tool(
        "breakdown",
        parts=[
            {"name": n, "what": f"the given {n}, unchanged"} for n in ("lower", "plate", "upper")
        ],
        joins=[
            {"parts": ["lower", "plate"], "how": "bolted"},
            {"parts": ["lower", "upper"], "how": "a tenon"},
        ],
        look=["a post through a plate"],
        **{"from": "the request"},
    ),
    "spool": tool(
        "breakdown",
        parts=[{"name": n, "what": f"the given {n}, unchanged"} for n in ("spool", "ring")],
        joins=[{"parts": ["spool", "ring"], "how": "round its shaft"}],
        look=["a ring on a spool"],
        **{"from": "the request"},
    ),
}
DONE = {
    "script": "make.py",
    "part": ["table.json"],
    "fix_shape": "first",
    "closing": "Put together.",
}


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


def _run(root: Path, assembly: dict[str, Any], which: str = "post") -> Run:
    names = [p["name"] for p in assembly["parts"]]
    files = [p["file"] for p in assembly["parts"]]
    folder = root / "given"
    folder.mkdir(exist_ok=True)
    for name in names:
        (folder / f"{name}.step").write_bytes(FILES[name])
    model = Scripted(
        [BROKEN_DOWN[which]],
        [tool("needs", needs=[need(files)])],
        [tool("done", **DONE)],
        [tool("blocked", reason="Out of turns.")],
    )
    run = Run.start(
        root / "runs",
        "r",
        REQUEST,
        [folder / f"{n}.step" for n in names],
        model,
        sleep=lambda _: None,
    )
    (run.work / "make.py").write_text("print('placed')\n")
    (run.work / "table.json").write_text(json.dumps(assembly))
    pairs = [{"a": names[0], "b": names[1], "verdict": "TOUCHING"}]
    box: Any = Box(run.work, "CLEAR", ("TOUCHING", {"pairs": pairs}))
    run.box = box
    run.tools.box = box
    return run


def done_reply(run: Run) -> dict[str, Any]:
    events = transcript.events_of(run.session.events)
    return [e for e in events if e["kind"] == "tool" and e["name"] == "done"][-1]


def ways(box: Any) -> list[tuple[list[str], str, list[str]]]:
    """Each `fit-on` the box was asked: what moved, its way out, and onto which parts."""
    found = []
    for args in box.ways:
        words = args[args.index("fit-on") :]
        moving = [words[words.index("--as") + 1]]
        if "--with" in words:
            moving += words[words.index("--with") + 1 : words.index("--onto")]
        onto = words[words.index("--part") + 1 : words.index("--placed")]
        found.append((moving, words[words.index("--along") + 1], onto))
    return found


# The order


def test_lower_plate_upper_reads_clear_at_every_step_and_the_stop_numbers_them(
    tmp_path: Path,
) -> None:
    run = _run(tmp_path, {**POST, "steps": IN_ORDER})
    assert run.drive().name == "met"
    reply = done_reply(run)["reply"]
    assert f"{steps.HEADING}:" in reply
    assert "from the assembly's `steps`, read CLEAR at every step" in reply, reply
    # Each step read against only what's in place: the plate onto the lower piece, then the
    # upper piece down its tenon, its way out +z from the dovetail's slide -z.
    assert ways(run.box) == [(["plate"], "+z", ["lower"]), (["upper"], "+z", ["lower", "plate"])]
    command = run.box.ways[0]  # type: ignore[attr-defined]
    words = command[command.index("fit-on") :]
    assert shlex.join(words) == (
        "fit-on references/plate.step --as plate --onto references/lower.step --part lower "
        "--placed table.json --along +z --from clear --step 1"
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
    renders = [a for a in run.box.asked if "steps-render/3" in a]  # type: ignore[attr-defined]
    (render,) = renders
    assert "--look=references/upper.step=orange:step 3 upper" in render
    assert render[render.index("--part") + 1 : render.index("--placed")] == [
        "lower",
        "plate",
        "upper",
    ]
    # The steps beside the assembly file, and in the ledger.
    kept = json.loads((stop / "steps.json").read_text())
    assert kept["works"] is True and [s["parts"] for s in kept["steps"]] == [
        ["lower"],
        ["plate"],
        ["upper"],
    ]
    assert (stop / "table.json").read_text() == (run.work / "table.json").read_text()
    (row,) = run.ledger.rows("SELECT steps FROM assemblies")
    assert json.loads(row["steps"])["works"] is True


def test_the_leg_joined_first_reads_blocked_is_refused_and_another_order_is_found(
    tmp_path: Path,
) -> None:
    run = _run(tmp_path, {**POST, "steps": JOINED_FIRST})
    assert run.drive().name == "met"
    reply = done_reply(run)["reply"]
    # The proposal's plate, dropped over the joined leg, reads BLOCKED and is never a step.
    assert (["plate"], "+z", ["lower", "upper"]) in ways(run.box)
    assert "don't all read CLEAR" in reply, reply
    assert "The first step of the proposal that doesn't: `plate`, onto `lower` and `upper`" in reply
    assert (
        "in the way: `references/upper.step` at (-10, -10, 110) to (10, 10, 120), 4.500 mm deep"
        in reply
    )
    kept = json.loads((run.folder / "rounds" / "001" / "steps.json").read_text())
    assert [s["parts"] for s in kept["steps"]] == [["lower"], ["plate"], ["upper"]]
    assert all(r["verdict"] in ("CLEAR", steps.FIRST) for s in kept["steps"] for r in s["reads"])
    assert kept["blocked"]["verdict"] == "BLOCKED"
    # The joined leg is read going together first, the upper piece onto the lower; then split
    # where it stands, nearest the proposal, before anything else goes first.
    assert ways(run.box) == [
        (["upper"], "+z", ["lower"]),
        (["plate"], "+z", ["lower", "upper"]),
        (["plate"], "+z", ["lower"]),
        (["upper"], "+z", ["lower", "plate"]),
    ]


def test_an_object_no_order_works_for_is_said_at_the_stop_naming_the_parts_and_place(
    tmp_path: Path,
) -> None:
    run = _run(tmp_path, SPOOL, "spool")
    assert run.drive().name == "met"
    text = (run.folder / "approvals" / "1" / "stop.md").read_text()
    assert "DOESN'T PASS: no order works." in text
    assert "The first step of the proposal that doesn't: `ring`, onto `spool`." in text
    assert "in the way: `references/spool.step` at (-10, -10, 110) to (10, 10, 120)" in text
    # Both orders were read, and neither taken.
    assert sorted(ways(run.box)) == [(["ring"], "+z", ["spool"]), (["spool"], "-z", ["ring"])]
    # At its deepest place the arm is looked for on each file, and none is found: said.
    assert "no arm that could give way was read on `references/spool.step`" in text
    kept = json.loads((run.folder / "approvals" / "1" / "steps.json").read_text())
    assert kept["works"] is False and kept["steps"] == []
    assert (run.folder / "approvals" / "1" / "steps" / "step-0.png").is_file()


# The search, alone


class Reads:
    """A box that answers `fit-on` by `blocked`, counting."""

    def __init__(self, work: Path) -> None:
        self.box = Box(work)
        (work / "references").mkdir(exist_ok=True)
        for name, data in FILES.items():
            (work / "references" / f"{name}.step").write_bytes(data)

    def order(self, assembly: dict[str, Any]) -> steps.Order:
        (self.box.work / "table.json").write_text(json.dumps(assembly))
        return steps.find(self.box, self.box.work, self.box.work / "kept", "table.json")  # type: ignore[arg-type]


def test_a_reading_answers_one_against_more_or_fewer_parts_without_reading_again(
    tmp_path: Path,
) -> None:
    reads = Reads(tmp_path)
    order = reads.order({**POST, "steps": JOINED_FIRST})
    assert order.works
    # The plate onto the joined leg is BLOCKED, and the search never reads it again against
    # more; nor the upper piece against fewer once it read clear against more.
    plate = [w for w in ways(reads.box) if w[0] == ["plate"]]
    assert plate == [(["plate"], "+z", ["lower", "upper"]), (["plate"], "+z", ["lower"])]
    assert order.readings == len(reads.box.ways)


def test_a_step_with_no_way_given_isn_t_read_and_says_how_to_give_it(tmp_path: Path) -> None:
    reads = Reads(tmp_path)
    order = reads.order({**POST, "steps": ["lower", "plate", "upper"]})
    # The plate's bolted to the lower piece, and nothing gives its way: never taken as clear.
    assert not order.works and not order.spent
    assert order.blocked is not None and order.blocked.command == ""
    said = "\n".join(steps.said(order))
    assert "plate's way on isn't given" in said
    assert '`{"parts": ["plate"], "way": "-z"}`' in said


def test_past_the_most_readings_no_order_is_found_and_it_s_said(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(steps, "MOST_READS", 1)
    order = Reads(tmp_path).order({**POST, "steps": JOINED_FIRST})
    assert (order.works, order.spent, order.readings) == (False, True, 1)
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
def test_steps_that_can_t_be_read_are_said(tmp_path: Path, given: Any, why: str) -> None:
    order = Reads(tmp_path).order({**POST, "steps": given})
    assert why in order.unread
    assert steps.said(order)[0].startswith("- can't tell: the order wasn't read.")


def test_with_no_steps_each_part_is_a_step_in_the_assembly_s_order(tmp_path: Path) -> None:
    (tmp_path / "table.json").write_text(json.dumps(POST))
    found = steps.shape(tmp_path, "table.json")
    assert [s.parts for s in found.proposed] == [("lower",), ("plate",), ("upper",)]
    assert found.proposed_from == "the assembly's parts, in its order"


# A design run's end check (point 4)


class OneBody:
    """A box whose `fit-on` slides a given two-piece leg as one body past a printed shelf."""

    def __init__(self, work: Path, solids: int) -> None:
        self.work, self.solids = work, solids

    def bench(self, args: list[str], where: Path | None = None, timeout: int | None = None) -> Ran:
        place = {**PLACE, "file": "shelf.step", "read_as": "shelf.step"}
        numbers = {"places": [place], "moving_solids": self.solids, "moving": "references/leg.step"}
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
def test_a_given_leg_of_two_pieces_slid_as_one_body_is_said_as_the_assembly_run_s(
    tmp_path: Path, solids: int
) -> None:
    for name in ("shelf.step", "references/leg.step"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("x")
    way = end_checks.Way("leg", "references/leg.step", ("shelf.step",), "+z", "call 4's slide")
    box: Any = OneBody(tmp_path, solids)
    (checked,) = end_checks.read(box, [way], {}, tmp_path, tmp_path / "kept")
    assert checked.verdict == "BLOCKED" and not checked.fails()
    said = "\n".join(end_checks.said([checked]))
    if solids == 2:
        assert checked.pieces == 2 and checked.plain()["pieces"] == 2
        assert "for the assembly run to read" in said
        assert "`references/leg.step` is 2 pieces, and `fit-on` slid them as one body" in said
    else:
        assert checked.pieces == 0 and "for a person to judge" in said
        assert "slid them as one body" not in said


def test_a_two_piece_reference_over_a_printed_arm_s_limit_still_doesn_t_pass(
    tmp_path: Path,
) -> None:
    """Never weakened: a printed arm of the run's own that `bend` reads over its limit fails,
    whatever slides past it."""
    way = end_checks.Way("leg", "references/leg.step", ("shelf.step",), "+z", "call 4's slide")
    checked = end_checks.Checked(way, "BLOCKED", "blocked", False, pieces=2)
    box = [[-10.0, -10.0, 110.0], [10.0, 10.0, 120.0]]
    place = end_checks.Place(0, "shelf.step", box, 4.5, "x", 6.0, False, end_checks.OVER)
    place.arm_file, place.verdict, place.command = "shelf.step", "FAIL", "bend shelf.step ..."
    place.arm = {"arm": [[0, 0, 0], [1, 1, 1]], "root": ["z", 0.0], "toward": "-x"}
    checked.places.append(place)
    assert checked.fails()
    assert "DOESN'T PASS" in end_checks.said([checked])[0]


def test_the_steps_sha_of_the_assembly_kept_beside_it_is_the_one_read(tmp_path: Path) -> None:
    (tmp_path / "table.json").write_text(json.dumps(POST))
    order = steps.Order("table.json", unread="")
    kept = steps.keep(order, tmp_path, tmp_path / "stop")
    assert kept.name == "steps.json"
    copied = (tmp_path / "stop" / "table.json").read_bytes()
    assert (
        hashlib.sha256(copied).hexdigest()
        == hashlib.sha256((tmp_path / "table.json").read_bytes()).hexdigest()
    )
