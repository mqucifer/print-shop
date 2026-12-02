"""A part run of an orchestrated object reads each joint its parts make against the hardware the
skeleton gives it, with `fit-bed`, at `done` (mqucifer/print-shop#450).

Everything is made up: a panel's two halves, `left` and `right`, joined at x 20 by one M5 bolt in
a drop-in channel, the nut's end in a slot in `right`. The skeleton gives the joint a washer under
the head and the nut. The slot is 8.3 mm across, which fits the bare M5 nut, 8 mm across its
flats, and not the washer, 10 mm across: the part is refused at `done`. Widened to 10.6 mm, it
passes. And against it: the halves with no seat where the skeleton puts the bolt, the parts named
otherwise than the skeleton's, a part the request gives the run left out, and `right` made alone,
`left` another run's, read on its own side up to where the two meet.

No Docker for most: a scripted model drives each run, and a box answers each bench command by its
name with what the bench image gives on the planted halves (`bench_cases/planted_joint.py`), which
the tests marked `bench` read for real.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from print_shop.bench import host
from print_shop.bench import overlap as overlap_module
from print_shop.rounds import joints, needs, transcript
from print_shop.rounds.box import Box, Ran
from print_shop.rounds.needs import Need
from print_shop.rounds.run import Run
from tests.rounds_fakes import Scripted, flat, tool
from tests.test_holding import Answers

REQUEST = """\
The left and right halves of a panel, bolted together at their centre join.

## Requirements
- The halves meet face to face at the centre join.

## Stops
- no plan
"""
MEET = Need(
    "meet",
    "the halves meet at the centre join",
    "request",
    "bench",
    quote="The halves meet face to face at the centre join.",
    command="clearance left.step right.step",
    verdicts=["TOUCHING", "HELD"],
)
CHANNEL = {"axis": "x", "open": "+z", "head_wall": "x=12", "nut_wall": "x=28"}
#: The skeleton's centre join: a washer under the head and under the nut, in a drop-in channel.
CENTRE = {
    "id": "centre",
    "between": ["left", "right"],
    "kind": "through",
    "bolt": "m5-8.8",
    "nut": "m5-nut",
    "washer": "m5-washer",
    "at": [[20, 15, 10]],
    "channel": CHANNEL,
}
SKELETON = "references/skeleton-v1.json"
#: The harness's reading of the first joint, beside the run's assembly file.
SEATED = f"fit-bed {joints.WRITTEN}-0.json"
#: The run's assembly file: its parts where they sit, and the model's own word on the joint, a
#: bare nut in a pocket, which isn't what the skeleton gives.
PARTS = [
    {"name": "left", "file": "left.step", "layers": "z"},
    {"name": "right", "file": "right.step", "layers": "z"},
]
BARE = {k: v for k, v in CENTRE.items() if k not in ("id", "channel")} | {"pocket": 0.15}
DONE = tool(
    "done",
    script="make.py",
    part=["left.step", "right.step"],
    on_bed=flat("left.step", "right.step"),
    fix_shape="first",
    closing="The panel's two halves.",
)
#: `fit-bed`'s answer where nothing round has its axis through the skeleton's point.
NO_SEAT = (
    "the through joint left+right's bolt at (20, 15, 10): in left, no round face has its axis "
    "through that point. The joint declares its bolt in a drop-in channel along x, open toward "
    "+z, in each part"
)


def end(part: str, wall: str, plane: str, bears: float) -> dict[str, Any]:
    """One end of the bolt's channel as `fit-bed` gives it on the planted halves."""
    return {
        "part": part,
        "wall": wall,
        "plane": plane,
        "round_mm": 5.5,
        "play_mm": 0.25,
        "length_mm": 8.0,
        "ring_mm2": 54.7815,
        "seat_mm2": 40.618,
        "bears_mm2": bears,
        "seated": bears >= 0.999 * 40.618,
        "over_mm3": 0.0,
        "drops_in": True,
        "side": "-z",
        "faces_up": True,
    }


def fit_bed(bears: float, head: bool = True, name: str = "left+right") -> tuple[str, Any]:
    """`fit-bed`'s answer on the joint, its nut's washer on `bears` mm² of its wall: 34.18 on
    the 8.3 mm slot, the whole 40.62 on the 10.6 mm one. Without `head`, `right`'s side alone."""
    ends = [end("right", "nut", "x=28", bears)]
    if head:
        ends.insert(0, end("left", "head", "x=12", 40.618))
    bolt: dict[str, Any] = {
        "at": [20.0, 15.0, 10.0],
        "bolt": "m5-8.8",
        "shank_mm": 5.0,
        "washer": "m5-washer",
        "ends": ends,
        "drops_in": True,
    }
    bolt["fits"] = all(e["seated"] for e in ends)
    numbers = {"parts": {"left": {"fits": True}, "right": {"fits": True}}}
    return ("OK" if bolt["fits"] else "FAIL", {**numbers, "channels": {name: [bolt]}})


SLOT = fit_bed(34.18)
WIDENED = fit_bed(40.618)


class Bench(Answers):
    """Each bench command answered by its name: `fit-bed` with the next answer given, and its
    `why` where one is, keeping the assembly it was given; `clearance` as `TOUCHING`; anything
    else `OK`."""

    def __init__(self, work: Path, *answers: Any) -> None:
        super().__init__(work)
        self.fit_bed = list(answers) or [WIDENED]
        self.given: list[dict[str, Any]] = []

    def bench(self, args: list[str], where: Path | None = None, timeout: int | None = None) -> Ran:
        out = args.index("--out") if "--out" in args else -2
        words = [a for i, a in enumerate(args) if i not in (out, out + 1)]
        why = ""
        if words[0] == "fit-bed":
            self.given.append(json.loads(((where or self.work) / words[1]).read_text()))
            answer: Any = self.fit_bed.pop(0) if len(self.fit_bed) > 1 else self.fit_bed[0]
            if isinstance(answer, tuple) and len(answer) == 3:
                answer, why = answer[:2], str(answer[2])
            self.answers = [answer]
        elif words[0] == "clearance":
            self.answers = ["TOUCHING"]
        else:
            self.answers = []
        ran = super().bench(args, where, timeout)
        if why:
            saved = (where or self.work) / "bench-out" / f"{len(self.asked)}.json"
            saved.write_text(json.dumps({**json.loads(saved.read_text()), "why": why}))
        return ran

    def python(self, script: str, where: Path | None = None, timeout: int | None = None) -> Ran:
        """The model's script, leaving the halves and the assembly file as they are in work."""
        here = where or self.work
        for name in ("left.step", "right.step", "assembly.json"):
            if (self.work / name).exists() and not (here / name).exists():
                shutil.copy(self.work / name, here / name)
        return Ran(0, "ran\n", 0.1)

    def helper(
        self, module: str, args: list[str], timeout: int = 120, where: Path | None = None
    ) -> Ran:
        if module == "overlap":
            said = {"files": {name: {} for name in args}, "pairs": [], "unread": {}}
            return Ran(0, overlap_module.MARK + json.dumps(said), 0.1)
        return super().helper(module, args, timeout, where)


def started(
    root: Path,
    skeleton: dict[str, Any] | None,
    *answers: Any,
    assembly: dict[str, Any] | None = None,
    request: str = REQUEST,
    skeleton_at: str = SKELETON,
) -> Run:
    """A run in its first round, its need settled, that says it's done: its files, its assembly
    file and, where one is given, the skeleton under `references/`."""
    model = Scripted([DONE], [tool("blocked", reason="Out of turns.")])
    run = Run.start(root, "r", request, [], model, sleep=lambda _: None)
    box = Bench(run.work, *answers)
    run.box = box  # type: ignore[assignment]
    run.tools.box = box  # type: ignore[assignment]
    for name in ("left.step", "right.step", "make.py"):
        (run.work / name).write_text("x")
    given = assembly if assembly is not None else {"parts": PARTS, "joints": [BARE]}
    (run.work / "assembly.json").write_text(json.dumps(given))
    if skeleton is not None:
        (run.work / skeleton_at).parent.mkdir(parents=True, exist_ok=True)
        (run.work / skeleton_at).write_text(json.dumps(skeleton))
    (run.folder / "breakdowns").mkdir(exist_ok=True)
    broken = {"parts": [{"name": n, "what": f"the {n} half"} for n in ("left", "right")]}
    (run.folder / "breakdowns" / "1.json").write_text(json.dumps({**broken, "joins": []}))
    run.state.breakdowns = 1
    run.state.needs = needs.dump([MEET])
    run.state.needs_open = False
    run.state.needs_version = 1
    (run.folder / "needs").mkdir(exist_ok=True)
    (run.folder / "needs" / "1.json").write_text(json.dumps([MEET.plain()]))
    run.state.stage = "rounds"
    run._start_round()
    run.save()
    return run


def done_reply(run: Run) -> dict[str, Any]:
    found = [e for e in transcript.events_of(run.session.events) if e["kind"] == "tool"]
    assert found[0]["name"] == "done", found
    return found[0]


def rows(run: Run, sql: str) -> list[dict[str, Any]]:
    return [dict(r) for r in run.ledger.rows(sql)]


def stop_of(run: Run) -> str:
    stop = (run.folder / "approvals" / "1" / "stop.md").read_text()
    return stop.split(f"## {joints.HEADING}")[1]


# Wanted: refused where the washer doesn't seat, and to the stop where it does


def test_a_slot_that_fits_a_bare_nut_but_not_the_skeleton_s_washer_is_refused_at_done(
    tmp_path: Path,
) -> None:
    run = started(tmp_path, {"joints": [CENTRE]}, SLOT)
    assert run.drive().name == "blocked"
    done = done_reply(run)
    assert done["detail"]["met"] is False
    assert done["detail"]["joints"] == {
        "skeleton": SKELETON,
        "failing": ["centre"],
        "unnamed": [],
    }
    reply = done["reply"]
    assert reply.startswith(f"Round 1: not met yet. Every need passed, {joints.DIDNT}"), reply
    # Naming the joint, the piece of hardware and the room it lacks.
    assert "- `centre`, between `left` and `right`, DOESN'T SEAT: `fit-bed " in reply
    assert (
        "The bolt at (20, 15, 10): the washer m5-washer, 10 mm across, under the nut in `right` "
        "bears on 34.18 mm² of x=28, where it needs 40.62: 6.44 mm² short"
    ) in reply
    assert "kept as the round's `joints/skeleton-joint-0.json`" in reply
    assert not (run.folder / "approvals").exists(), "the stop for approval isn't asked"
    assert run.state.round == 2
    stood = rows(
        run, "SELECT check_name, file, passed, unsure FROM standing WHERE check_name='joints'"
    )
    assert stood == [{"check_name": "joints", "file": SKELETON, "passed": 0, "unsure": 0}]
    assert rows(run, "SELECT met FROM rounds WHERE round=1") == [{"met": 0}]
    # `fit-bed` was given the joint as the skeleton gives it, the washer at both ends in its
    # channel, not the run's bare nut in a pocket, and the parts where the run places them.
    given = run.box.given  # type: ignore[attr-defined]
    assert given == [{"parts": PARTS, "joints": [{k: v for k, v in CENTRE.items() if k != "id"}]}]
    folder = run.folder / "rounds" / "001"
    assert json.loads((folder / "joints" / "skeleton-joint-0.json").read_text()) == given[0]
    assert json.loads((folder / "joints" / "joint-0.json").read_text())["verdict"] == "FAIL"
    assert not list((folder / "judged").glob(f"{joints.WRITTEN}*")), "taken away once read"
    kept = json.loads((folder / "joints.json").read_text())
    assert kept["joints"][0]["status"] == joints.DOESNT


def test_the_same_slot_widened_seats_and_goes_to_the_stop(tmp_path: Path) -> None:
    run = started(tmp_path, {"joints": [CENTRE]}, WIDENED)
    assert run.drive().name == "met"
    assert done_reply(run)["detail"]["met"] is True
    lines = stop_of(run)
    assert f"- `centre`, between `left` and `right`, seats: `{SEATED}` " in lines
    assert "the washer m5-washer sits under the head in `left` on 40.62 mm² of its 40.62" in lines
    stood = rows(run, "SELECT passed FROM standing WHERE check_name='joints'")
    assert stood == [{"passed": 1}]


# A seat missing, or not where the skeleton puts it, doesn't pass


def test_no_seat_where_the_skeleton_puts_the_bolt_is_refused(tmp_path: Path) -> None:
    """Plain blocks, or the halves placed elsewhere: `fit-bed` finds nothing round through the
    skeleton's point, and says `NO ANSWER`. That's the part's, and the round isn't met."""
    run = started(tmp_path, {"joints": [CENTRE]}, ("NO ANSWER", {}, NO_SEAT))
    assert run.drive().name == "blocked"
    done = done_reply(run)
    assert done["detail"]["met"] is False and done["detail"]["joints"]["failing"] == ["centre"]
    assert (
        "- `centre`, between `left` and `right`, DOESN'T SEAT: `fit-bed .skeleton-joint-0.json` "
        "reads NO ANSWER"
    ) in done["reply"]
    assert (
        "`fit-bed` found no seat for its hardware where the skeleton puts it, at (20, 15, 10). "
        f"`fit-bed` says: {NO_SEAT}"
    ) in done["reply"]


def test_only_the_bench_s_own_failure_is_cant_tell(tmp_path: Path) -> None:
    crashed: tuple[str, dict[str, Any], str] = (
        "NO ANSWER",
        {},
        "RuntimeError: the container went away",
    )
    run = started(tmp_path, {"joints": [CENTRE]}, crashed)
    assert run.drive().name == "met"
    assert "- `centre`, between `left` and `right`, can't tell: `fit-bed " in stop_of(run)
    stood = rows(run, "SELECT passed, unsure FROM standing WHERE check_name='joints'")
    assert stood == [{"passed": 0, "unsure": 1}]


# The run's parts are the skeleton's, by name


def test_parts_named_otherwise_than_the_skeleton_s_are_refused(tmp_path: Path) -> None:
    """Halves named `L` and `R` would make the centre join another run's, and read nothing."""
    renamed = [{**PARTS[0], "name": "L"}, {**PARTS[1], "name": "R"}]
    run = started(tmp_path, {"joints": [CENTRE]}, WIDENED, assembly={"parts": renamed})
    assert run.drive().name == "blocked"
    done = done_reply(run)
    assert done["detail"]["met"] is False
    assert done["reply"].startswith(f"Round 1: not met yet. Every need passed, {joints.UNNAMED}")
    unnamed = done["detail"]["joints"]["unnamed"]
    assert (
        "`assembly.json` places `left.step` as `L`, which is no part of the skeleton's: name it "
        "as the skeleton's part it is, or give it `skeleton` naming it, among `left`, `right`"
    ) in unnamed
    assert (
        "`left` is the skeleton's part this run makes, as its request or breakdown names it, and "
        "no assembly file of the run's places a file of its own as it"
    ) in unnamed
    assert "- PARTS NOT NAMED AS THE SKELETON'S: `assembly.json` places `right.step`" in (
        done["reply"]
    )
    assert run.box.given == []  # type: ignore[attr-defined]
    assert "- other runs' joints, naming no part this run's assembly file places" in done["reply"]


def test_a_part_to_print_no_assembly_file_places_is_refused(tmp_path: Path) -> None:
    run = started(tmp_path, {"joints": [CENTRE]}, WIDENED, assembly={"parts": PARTS[:1]})
    assert run.drive().name == "blocked"
    unnamed = done_reply(run)["detail"]["joints"]["unnamed"]
    assert unnamed[0].startswith(
        "`right.step` is to be printed, and no assembly file of the run's places it as a part "
        "of the skeleton's"
    )
    assert unnamed[1].startswith("`right` is the skeleton's part this run makes")


def test_a_skeleton_part_the_request_gives_the_run_and_it_doesn_t_place_is_refused(
    tmp_path: Path,
) -> None:
    """The request names `rail` in backticks, a part of the skeleton's: the run makes it."""
    skeleton = {"parts": ["left", "right", "rail", "leg"], "joints": [CENTRE]}
    request = REQUEST.replace("centre join.\n", "centre join, and `rail` under them; the leg\n", 1)
    run = started(tmp_path, skeleton, WIDENED, request=request)
    assert run.drive().name == "blocked"
    unnamed = done_reply(run)["detail"]["joints"]["unnamed"]
    assert unnamed == [
        "`rail` is the skeleton's part this run makes, as its request or breakdown names it, and "
        "no assembly file of the run's places a file of its own as it"
    ], "a plain word, the leg, gives the run nothing"


def test_a_part_of_several_pieces_is_read_on_each_and_holds_where_it_seats(
    tmp_path: Path,
) -> None:
    """`right` made as two pieces, each placed with `skeleton: right`: the joint is read on each,
    and the piece with the seat holds it."""
    pieces = [
        PARTS[0],
        {"name": "right-a", "skeleton": "right", "file": "right.step", "layers": "z"},
        {"name": "right-b", "skeleton": "right", "file": "left.step", "layers": "z"},
    ]
    run = started(
        tmp_path,
        {"joints": [CENTRE]},
        ("NO ANSWER", {}, NO_SEAT),
        WIDENED,
        assembly={"parts": pieces},
    )
    assert run.drive().name == "met"
    given = run.box.given  # type: ignore[attr-defined]
    assert [[p["file"] for p in g["parts"]] for g in given] == [
        ["left.step", "right.step"],
        ["left.step", "left.step"],
    ]
    assert all([p["name"] for p in g["parts"]] == ["left", "right"] for g in given)
    lines = stop_of(run)
    assert "- `centre`, between `left` and `right`, seats: `fit-bed .skeleton-joint-1.json`" in (
        lines
    )
    assert "Its part is several pieces of the run's, each read: `fit-bed " in lines


# A joint with another run's part: this run's side alone


def test_a_joint_with_another_run_s_part_is_read_on_this_run_s_side_alone(tmp_path: Path) -> None:
    rail = {**CENTRE, "id": "rail", "between": ["rail", "right"], "meet": "x=20"}
    skeleton = {"parts": ["left", "right", "rail"], "joints": [CENTRE, rail]}
    alone = fit_bed(34.18, head=False, name="rail+right")
    run = started(tmp_path, skeleton, WIDENED, alone)
    assert run.drive().name == "blocked"
    given = run.box.given  # type: ignore[attr-defined]
    assert given[1] == {
        "parts": [PARTS[1]],
        "joints": [{k: v for k, v in rail.items() if k != "id"}],
    }
    reply = done_reply(run)["reply"]
    assert "- `rail`, between `rail` and `right`, DOESN'T SEAT:" in reply
    assert "under the nut in `right` bears on 34.18 mm² of x=28, where it needs 40.62" in reply
    assert (
        "This run's side alone, up to the plane the two parts meet at, x=20: the other is "
        "another run's"
    ) in reply


def test_another_run_s_joint_with_no_meet_or_only_a_pocket_s_head_is_said_as_not_read(
    tmp_path: Path,
) -> None:
    no_meet = {**CENTRE, "id": "rail", "between": ["rail", "right"]}
    head = {
        **{k: v for k, v in CENTRE.items() if k != "channel"},
        "id": "post",
        "between": ["right", "post"],
        "pocket": 0.15,
        "meet": "x=40",
    }
    skeleton = {"parts": ["left", "right", "rail", "post"], "joints": [CENTRE, no_meet, head]}
    run = started(tmp_path, skeleton, WIDENED)
    assert run.drive().name == "met"
    assert len(run.box.given) == 1  # type: ignore[attr-defined]
    lines = stop_of(run)
    assert (
        "- `rail`, between `rail` and `right`, not read: `rail` is another run's, not placed by "
        "the run's assembly file `assembly.json`, and the skeleton gives the joint no `meet`"
    ) in lines
    assert (
        "- `post`, between `right` and `post`, not read: this run's side is the head's, and "
        "`post`, the nut's, is another run's: `fit-bed` reads a pocket joint's nut, and the "
        "washer under its head isn't read until mqucifer/print-shop#457."
    ) in lines


# Said as not read, and other runs'


def test_joints_with_no_hardware_are_said_as_not_read(tmp_path: Path) -> None:
    """Where the skeleton gives a joint no hardware, or hardware `fit-bed` reads nothing of,
    it's said as not read at the stop; one naming no part of the run's is another run's."""
    skeleton = {
        "joints": [
            CENTRE,
            {"id": "edge", "between": ["left", "right"], "kind": "touching"},
            {**CENTRE, "id": "plain", "channel": None},
            {"id": "insert", "between": ["left", "right"], "kind": "bolted", "bolt": "m5-8.8",
             "insert": "m5-heat-set", "at": [[20, 15, 10]]},  # fmt: skip
            {**CENTRE, "id": "tile-leg", "between": ["tile", "leg"]},
        ]
    }
    run = started(tmp_path, skeleton, WIDENED)
    assert run.drive().name == "met", "not read is said, not refused"
    assert len(run.box.given) == 1  # type: ignore[attr-defined]
    lines = stop_of(run)
    assert "- `centre`, between `left` and `right`, seats:" in lines
    assert (
        "- `edge`, between `left` and `right`, not read: the skeleton gives it no hardware: it's "
        "`touching`, so there's nothing for `fit-bed` to seat."
    ) in lines
    assert "- `plain`, between `left` and `right`, not read: the skeleton gives this " in lines
    assert "- `insert`, between `left` and `right`, not read: it's a bolt into an insert" in lines
    assert lines.index("seats:") < lines.index("not read:"), "what was read comes first"
    assert "`tile-leg`" in lines.split("other runs' joints")[1]


def test_a_pocket_joint_s_head_washer_is_said_as_not_read(tmp_path: Path) -> None:
    pocket = {**{k: v for k, v in CENTRE.items() if k != "channel"}, "pocket": 0.15}
    row = {"at": [20, 15, 10], "nut": "m5-nut", "part": "right", "fits": True,
           "across_flats_mm": 8.3, "play_mm": 0.15, "stated_play_mm": 0.15}  # fmt: skip
    run = started(tmp_path, {"joints": [pocket]}, ("OK", {"pockets": {"left+right": [row]}}))
    assert run.drive().name == "met"
    lines = stop_of(run)
    assert "- `centre`, between `left` and `right`, seats:" in lines
    assert (
        "- not read, on `centre`, each with its nut in a pocket: the washer under the head, as "
        "`fit-bed` reads a washer's seat only on a channel's walls, until mqucifer/print-shop#457."
    ) in lines


# Where the skeleton is, and where there's none


def test_a_skeleton_is_any_given_json_in_its_shape(tmp_path: Path) -> None:
    """As an orchestrator keeps it, `skeleton/v4.json`, given under `references/`."""
    run = started(tmp_path, {"joints": [CENTRE]}, SLOT, skeleton_at="references/skeleton/v4.json")
    assert run.drive().name == "blocked"
    assert done_reply(run)["detail"]["joints"]["skeleton"] == "references/skeleton/v4.json"


def test_a_run_given_no_skeleton_reads_no_joint(tmp_path: Path) -> None:
    run = started(tmp_path, None, SLOT)
    assert run.drive().name == "met"
    assert run.box.given == []  # type: ignore[attr-defined]
    assert joints.HEADING not in (run.folder / "approvals" / "1" / "stop.md").read_text()
    assert not (run.folder / "rounds" / "001" / "joints.json").exists()


def test_a_furniture_run_given_no_skeleton_says_so_at_the_stop(tmp_path: Path) -> None:
    request = REQUEST.replace("## Stops", "## Kind\nfurniture\n\n## Stops")
    run = started(tmp_path, None, SLOT, request=request)
    assert run.drive().name == "met"
    assert (
        "- none read: no skeleton was found among the files given to the run: no JSON file "
        "under `references/` gives `joints`"
    ) in stop_of(run)


# The skeleton's own faults, read with no run


def write(where: Path, skeleton: Any, name: str = SKELETON) -> None:
    (where / "references").mkdir(exist_ok=True)
    (where / name).write_text(skeleton if isinstance(skeleton, str) else json.dumps(skeleton))
    (where / "assembly.json").write_text(json.dumps({"parts": PARTS}))


def test_a_skeleton_that_gives_no_joints_or_isn_t_one_reads_none_and_says_why(
    tmp_path: Path,
) -> None:
    box: Any = Bench(tmp_path)
    write(tmp_path, {"interfaces": {"hardware": "M5 bolts with washers"}})
    found = joints.read(box, tmp_path, tmp_path / "kept", [])
    assert found is not None and found.joints == [] and box.given == []
    assert "gives no `joints`, each in the assembly file's form" in joints.said(found)[1]
    write(tmp_path, "{not json")
    found = joints.read(box, tmp_path, tmp_path / "kept", [])
    assert found is not None and "couldn't be read as JSON" in found.unread
    write(tmp_path, {"joints": [CENTRE]})
    write(tmp_path, {"joints": [CENTRE]}, "references/skeleton-v2.json")
    found = joints.read(box, tmp_path, tmp_path / "kept", [])
    assert found is not None and box.given == []
    assert found.unread.startswith("the run was given 2 skeletons, `references/skeleton-v1.json`")
    shutil.rmtree(tmp_path / "references")
    assert joints.read(box, tmp_path, tmp_path / "kept", []) is None


def test_a_skeleton_joint_the_bench_can_t_read_is_cant_tell(tmp_path: Path) -> None:
    box: Any = Bench(tmp_path)
    write(tmp_path, {"joints": [{**CENTRE, "nut": "m6-nut"}]})
    found = joints.read(box, tmp_path, tmp_path / "kept", [])
    assert found is not None and box.given == []
    assert found.joints[0].status == joints.UNSURE
    assert "the nut m6-nut doesn't go on the bolt m5-8.8" in found.joints[0].why


def test_a_disagreement_on_the_bed_alone_leaves_the_joint_s_reading(tmp_path: Path) -> None:
    """`fit-bed`'s two methods may disagree on a part against the bed: that isn't the joint's,
    and its washer that doesn't seat still doesn't. Where they disagree on the joint, it's
    can't tell."""
    write(tmp_path, {"joints": [CENTRE]})
    _, numbers = SLOT
    bed: Any = Bench(tmp_path, ("DISAGREE", numbers, "right on its -z face fits by the mesh"))
    found = joints.read(bed, tmp_path, tmp_path / "k", [])
    assert found is not None and found.joints[0].status == joints.DOESNT
    why = "the channel of the through joint left+right's bolt at (20, 15, 10), in right: ..."
    on_joint: Any = Bench(tmp_path, ("DISAGREE", numbers, why))
    found = joints.read(on_joint, tmp_path, tmp_path / "k", [])
    assert found is not None and found.joints[0].status == joints.UNSURE
    assert found.joints[0].why.startswith("`fit-bed`'s two methods disagree on it")


# The bench, in its image: the planted halves, read for real


#: The model's script, standing in for one that builds: it copies the halves it was given
#: under its own names, and writes its assembly file with a bare nut in a pocket.
MAKE = (
    "import json, shutil\n"
    "shutil.copy('references/left.step', 'left.step')\n"
    "shutil.copy('references/RIGHT.step', 'right.step')\n"
    f"json.dump({json.dumps({'parts': PARTS})}, open('assembly.json', 'w'))\n"
)


@pytest.fixture(scope="module")
def halves(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if host.image_id() is None:
        pytest.fail(f"no image {host.IMAGE}: run `scripts/bench.py build` first")
    found = tmp_path_factory.mktemp("halves")
    here = Path(__file__).parent / "bench_cases" / "planted_joint.py"
    shutil.copy(here, found / "planted_joint.py")
    made = host.run(["planted_joint.py"], found, python=True)
    assert made.returncode == 0, made.stdout + made.stderr
    (found / "skeleton-v1.json").write_text(json.dumps({"joints": [CENTRE]}))
    return found


def driven(root: Path, halves: Path, right: str) -> Run:
    model = Scripted(
        [tool("write", path="make.py", content=MAKE.replace("RIGHT", right))],
        [tool("run", path="make.py")],
        [DONE],
        [tool("blocked", reason="Out of turns.")],
    )
    given = [halves / "references" / f for f in ("left.step", f"{right}.step")]
    run = Run.start(root, "r", REQUEST, [*given, halves / "skeleton-v1.json"], model,
                    sleep=lambda _: None)  # fmt: skip
    (run.folder / "breakdowns").mkdir(exist_ok=True)
    broken = {"parts": [{"name": n, "what": f"the {n} half"} for n in ("left", "right")]}
    (run.folder / "breakdowns" / "1.json").write_text(json.dumps({**broken, "joins": []}))
    run.state.breakdowns = 1
    run.state.needs = needs.dump([MEET])
    run.state.needs_open = False
    run.state.needs_version = 1
    (run.folder / "needs").mkdir(exist_ok=True)
    (run.folder / "needs" / "1.json").write_text(json.dumps([MEET.plain()]))
    run.state.stage = "rounds"
    run._start_round()
    run.save()
    assert isinstance(run.box, Box)
    return run


@pytest.mark.bench
def test_in_the_image_the_slot_for_a_bare_nut_is_refused_and_widened_passes(
    halves: Path, tmp_path: Path
) -> None:
    run = driven(tmp_path / "bare", halves, "right-bare")
    assert run.drive().name == "blocked"
    done = [e for e in transcript.events_of(run.session.events) if e["kind"] == "tool"][2]
    assert done["name"] == "done" and done["detail"]["met"] is False, done["reply"]
    assert done["detail"]["joints"]["failing"] == ["centre"], done["reply"]
    assert "- meet, met:" in done["reply"], "every need passed"
    assert (
        "the washer m5-washer, 10 mm across, under the nut in `right` bears on 34.18 mm² of "
        "x=28, where it needs 40.62: 6.44 mm² short"
    ) in done["reply"]
    assert not (run.folder / "approvals").exists()

    run = driven(tmp_path / "washer", halves, "right-washer")
    assert run.drive().name == "met"
    stop = (run.folder / "approvals" / "1" / "stop.md").read_text()
    assert f"- `centre`, between `left` and `right`, seats: `{SEATED}` " in stop
    assert "under the nut in `right` on 40.62 mm² of its 40.62" in stop


def read_in(halves: Path, where: Path, right: str, skeleton: dict[str, Any],
            parts: list[dict[str, Any]]) -> joints.Read:  # fmt: skip
    """`joints.read` with the bench in its image, on the planted halves in a folder of their
    own: `right` as the file `right.step`, placed as `parts` say."""
    shutil.copytree(halves / "references", where / "references")
    shutil.copy(where / "references" / "left.step", where / "left.step")
    shutil.copy(where / "references" / f"{right}.step", where / "right.step")
    (where / "references" / "skeleton-v1.json").write_text(json.dumps(skeleton))
    (where / "assembly.json").write_text(json.dumps({"parts": parts}))
    files = [str(p["file"]) for p in parts]
    found = joints.read(Box(where), where, where / "kept", [], part=files)
    assert found is not None
    return found


@pytest.mark.bench
def test_in_the_image_a_seat_missing_where_the_skeleton_puts_it_doesn_t_pass(
    halves: Path, tmp_path: Path
) -> None:
    """The halves placed 40 mm along y: nothing round has its axis through the skeleton's
    point, and fit-bed says so."""
    moved = [{**p, "at": [0, 40, 0]} for p in PARTS]
    found = read_in(halves, tmp_path, "right-washer", {"joints": [CENTRE]}, moved)
    joint = found.joints[0]
    assert (joint.status, joint.verdict) == (joints.DOESNT, "NO ANSWER"), joint.why
    assert "no round face has its axis through that point" in joint.why
    assert found.failed


@pytest.mark.bench
def test_in_the_image_right_alone_is_read_on_its_own_side(halves: Path, tmp_path: Path) -> None:
    """`left` is another run's: `right` alone, its channel from the plane they meet at, x=20, to
    its nut's wall. The bare slot's washer doesn't seat; the widened one does."""
    skeleton = {"parts": ["left", "right"], "joints": [{**CENTRE, "meet": "x=20"}]}
    found = read_in(halves, tmp_path / "bare", "right-bare", skeleton, PARTS[1:])
    joint = found.joints[0]
    assert joint.status == joints.DOESNT, joint.why
    assert [e["part"] for e in joint.bolts[0]["ends"]] == ["right"]
    assert "under the nut in `right` bears on 34.18 mm² of x=28, where it needs 40.62" in joint.why
    found = read_in(halves, tmp_path / "washer", "right-washer", skeleton, PARTS[1:])
    joint = found.joints[0]
    assert joint.status == joints.SEATS, joint.why
    assert "This run's side alone, up to the plane the two parts meet at, x=20" in joint.why
