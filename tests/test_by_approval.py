"""An assembly names a part by its approval, and re-reads only what a re-approval touched
(mqucifer/print-shop#452).

No Docker: a scripted model drives each run, and a box answers each bench command and runs
nothing. Everything is made up. The tweak tests' block run, `r`, is approved with its block and
lid (`test_tweaks.approved`). An assembly run beside it names the block by its approval,
`approved: r`, and two parts by their file and hash, a rail and a post, and places the three:
the rail first, the post onto it, the block onto both. Then the block's nut slot is widened by a
tweak of `r`, which is approved, and the assembly run is sent back to take it.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import pytest

from print_shop.bench import host
from print_shop.rounds import assembled, by_approval, needs, transcript
from print_shop.rounds.box import Ran
from print_shop.rounds.needs import Need
from print_shop.rounds.run import APPROVED, Refused, Run
from tests import test_assembly_part, test_tweaks
from tests.rounds_fakes import Scripted, tool

RAIL = b"ISO-10303-21;\nDATA;\n#1=BLOCK('rail',80.,20.,10.);\nENDSEC;\n"
POST = b"ISO-10303-21;\nDATA;\n#1=BLOCK('post',20.,20.,60.);\nENDSEC;\n"
RAIL_SHA = hashlib.sha256(RAIL).hexdigest()
POST_SHA = hashlib.sha256(POST).hexdigest()
#: The block as `r` approved it, and as its tweak widened its slot (`test_tweaks`).
BLOCK = b"the block, its slot for a bare nut"
WIDENED = b"the block, its slot widened"
BLOCK_SHA = hashlib.sha256(BLOCK).hexdigest()
WIDENED_SHA = hashlib.sha256(WIDENED).hexdigest()

REQUEST = f"""\
Put the rail, the post and the approved block together.

- `block.step`, approved: r
- `references/rail.step` {RAIL_SHA}, approved in rail-1
- `references/post.step` {POST_SHA}

## Requirements
- They sit together.

## Stops
- no plan
"""
#: The rail and the post, which no re-approval touches: kept.
PAIR = Need(
    "pair",
    "the rail and the post sit together",
    "request",
    "bench",
    quote="They sit together.",
    command="clearance references/rail.step references/post.step --placed table.json",
    verdicts=["CLEAR", "TOUCHING"],
)
#: Every joint of the assembly: it places the block, so it's read again.
SEAT = Need(
    "seat",
    "each joint's hardware seats",
    "request",
    "bench",
    quote="They sit together.",
    command="fit-bed table.json",
    verdicts=["OK"],
)
#: A load case: read again whenever a part changes.
HOLDS = Need(
    "holds",
    "it holds its load",
    "request",
    "bench",
    quote="They sit together.",
    command="load table.json --case top",
    verdicts=["OK"],
)
ASSEMBLY: dict[str, Any] = {
    "parts": [
        {"name": "rail", "file": "references/rail.step", "layers": "z", "at": [0, 0, 0]},
        {"name": "post", "file": "references/post.step", "layers": "z", "at": [0, 0, 10]},
        {"name": "block", "file": "references/block.step", "layers": "z", "at": [20, 0, 10]},
    ],
    "steps": [
        "rail",
        {"parts": ["post"], "way": "-z"},
        {"parts": ["block"], "way": "-z"},
    ],
}
DONE = tool("done", **test_assembly_part.DONE)


class Bench(test_assembly_part.Box):
    """`test_assembly_part.Box`, `clearance` answering each pair it reads, the block and the
    rail touching and the rest clear, only those with a `--pairs-with` file where it's given."""

    def bench(self, args: list[str], where: Path | None = None, timeout: int | None = None) -> Ran:
        if "clearance" not in args:
            return super().bench(args, where, timeout)
        self.asked.append(args)
        files = list(dict.fromkeys(a for a in args if a.endswith(".step")))
        with_ = args[args.index("--pairs-with") + 1 :] if "--pairs-with" in args else []
        names = {f: Path(f).name for f in files}
        pairs = []
        for i, a in enumerate(files):
            for b in files[i + 1 :]:
                if with_ and a not in with_ and b not in with_:
                    continue
                touch = {names[a], names[b]} == {"block.step", "rail.step"}
                pairs.append(
                    {"a": names[a], "b": names[b], "verdict": "TOUCHING" if touch else "CLEAR"}
                )
        here = where or self.work
        (here / "bench-out").mkdir(exist_ok=True)
        n = len(self.asked)
        record = {"verdict": "TOUCHING", "why": "touching", "numbers": {"pairs": pairs}}
        (here / "bench-out" / f"{n}.json").write_text(json.dumps(record))
        return Ran(0, f"verdict: TOUCHING\nsaved: bench-out/{n}.txt and .json\n", 0.1)


def boxed(run: Run) -> Bench:
    box = Bench(run.work)
    run.box = box  # type: ignore[assignment]
    run.tools.box = box  # type: ignore[assignment]
    return box


def given(root: Path) -> list[Path]:
    folder = root / "given"
    folder.mkdir(exist_ok=True)
    (folder / "rail.step").write_bytes(RAIL)
    (folder / "post.step").write_bytes(POST)
    return [folder / "rail.step", folder / "post.step"]


def assembly_run(
    root: Path,
    *turns: Any,
    request: str = REQUEST,
    references: list[Path] | None = None,
    name: str = "table",
) -> Run:
    """The assembly run, started beside `r`, its needs settled and its assembly file written."""
    model = Scripted(*[[t] for t in turns], [tool("blocked", reason="Out of turns.")])
    run = Run.start(
        root,
        name,
        request,
        given(root) if references is None else references,
        model,
        sleep=lambda _: None,
        assembly_run=True,
    )
    boxed(run)
    (run.work / "make.py").write_text("print('placed')\n")
    (run.work / "table.json").write_text(json.dumps(ASSEMBLY))
    (run.folder / "breakdowns").mkdir(exist_ok=True)
    parts = [{"name": n, "what": f"the given {n}"} for n in ("rail", "post", "block")]
    (run.folder / "breakdowns" / "1.json").write_text(json.dumps({"parts": parts, "joins": []}))
    run.state.breakdowns = 1
    found = [PAIR, SEAT, HOLDS]
    run.state.needs = needs.dump(found)
    run.state.needs_open = False
    run.state.needs_version = 1
    (run.folder / "needs").mkdir(exist_ok=True)
    (run.folder / "needs" / "1.json").write_text(json.dumps([n.plain() for n in found]))
    run.state.stage = "rounds"
    run._start_round()
    run.save()
    return run


def reapproved(root: Path) -> Run:
    """`r`'s block, its slot widened by a tweak, and the tweak approved: approval 2."""
    block, _, _ = test_tweaks.tweaked(
        Run.load(root / "r", lambda _: {}), test_tweaks.CHANGE_BLOCK, test_tweaks.TWEAKED
    )
    assert block.drive().name == "met", test_tweaks.last_done(block)["reply"]
    assert block.approve("sponsor").name == APPROVED
    return block


def again(run: Run, *turns: Any) -> tuple[Run, Bench]:
    model = Scripted(*[[t] for t in turns], [tool("blocked", reason="Out of turns.")])
    loaded = Run.load(run.folder, model, sleep=lambda _: None)
    return loaded, boxed(loaded)


def events(run: Run, kind: str) -> list[dict[str, Any]]:
    return [e for e in transcript.events_of(run.session.events) if e["kind"] == kind]


def done_reply(run: Run) -> dict[str, Any]:
    return [e for e in events(run, "tool") if e["name"] == "done"][-1]


def ignores_case(folder: Path) -> bool:
    (folder / "case-probe").write_text("")
    return (folder / "CASE-PROBE").exists()


def fit_ons(asked: list[list[str]]) -> list[list[str]]:
    return [a for a in asked if "fit-on" in a]


# Named by its approval, at the start


def test_a_part_named_by_its_approval_is_taken_as_approved_and_recorded(tmp_path: Path) -> None:
    test_tweaks.approved(tmp_path)
    run = assembly_run(tmp_path, DONE)
    # The approval's file as the clean run left it, under `references/` by its own name.
    assert (run.work / "references" / "block.step").read_bytes() == BLOCK
    held = run.state.by_approval["references/block.step"]
    assert (held["named"], held["run"], held["approval"], held["round"], held["sha"]) == (
        "r", "r", 1, 1, BLOCK_SHA
    )  # fmt: skip
    assert held["approved_file"] == "block.step" and held["pinned"] is False
    assert run.state.given == {
        "references/block.step": BLOCK_SHA,
        "references/post.step": POST_SHA,
        "references/rail.step": RAIL_SHA,
    }
    (row,) = run.ledger.rows("SELECT * FROM approved_parts WHERE run='table'")
    assert (row["named"], row["approved_run"], row["approval"], row["sha"]) == (
        "r", "r", 1, BLOCK_SHA
    )  # fmt: skip
    assert row["was_sha"] is None and row["source"] == "request"
    # It finishes as any assembly run, each part said with the run that approved it.
    assert run.drive().name == "met"
    reply = done_reply(run)["reply"]
    assert (
        f"- `references/block.step`, sha256 {BLOCK_SHA}, as given (start), approved in `r`, "
        "approval 1, named `approved: r`"
    ) in reply
    # A part named by its file and hash reads as before.
    assert (
        f"- `references/rail.step`, sha256 {RAIL_SHA}, as given (request), approved in `rail-1`"
    ) in reply
    assert (
        f"- `references/post.step`, sha256 {POST_SHA}, as given (request), "
        f"{assembled.NOT_NAMED}"
    ) in reply


def test_a_named_approval_that_doesnt_stand_is_refused_at_the_start(tmp_path: Path) -> None:
    test_tweaks.approved(tmp_path)
    for named, why in (
        ("approved: nowhere", "`nowhere` has no approval in the ledger"),
        ("approved: r#2", "approval 2 of `r` doesn't stand: there's no such stop for approval"),
    ):
        with pytest.raises(Refused, match=why):
            assembly_run(tmp_path, request=REQUEST.replace("approved: r", named), name="t2")
        assert not (tmp_path / "t2").exists()
    # Withdrawn by a send-back after approval: it no longer stands.
    block = Run.load(tmp_path / "r", lambda _: {})
    block.send_back("sponsor", "The slot is wrong.")
    with pytest.raises(Refused, match="approval 1 of `r` doesn't stand: it was withdrawn"):
        assembly_run(tmp_path, request=REQUEST.replace("approved: r", "approved: r#1"), name="t3")
    with pytest.raises(Refused, match="`r` has no approval that stands"):
        assembly_run(tmp_path, name="t4")


def test_prose_saying_approved_names_no_approval() -> None:
    assert by_approval.in_request("They're approved: don't change them.") == []
    assert [(n.run, n.n, n.file) for n in by_approval.in_request("- the lid, `approved: r#2`.")] \
        == [("r", 2, None)]  # fmt: skip
    with pytest.raises(by_approval.Unresolved, match="names two approvals"):
        by_approval.in_request("- `a.step`, approved: r, or approved: s")
    with pytest.raises(by_approval.Unresolved, match="names 2 files beside one approval"):
        by_approval.in_request("- `a.step` and `b.step`, approved: r")
    # A hash-like run name beside a file isn't taken as a stated hash.
    assert assembled.stated_in("- `block.step`, approved: abcdef0123456789", "request") == []


def test_a_given_assembly_file_naming_approvals_is_given_its_files(tmp_path: Path) -> None:
    test_tweaks.approved(tmp_path)
    folder = tmp_path / "given"
    placing = {
        "parts": [
            {"name": "block", "approved": "r", "file": "block.step", "layers": "z"},
            {"name": "lid", "approved": "r#1", "file": "lid.step", "layers": "z"},
            {"name": "rail", "file": "rail.step", "layers": "z"},
        ]
    }
    references = given(tmp_path)
    (folder / "placing.json").write_text(json.dumps(placing))
    run = assembly_run(
        tmp_path,
        request=REQUEST.replace("- `block.step`, approved: r\n", ""),
        references=[*references, folder / "placing.json"],
    )
    written = json.loads((run.work / "references" / "placing.json").read_text())
    assert [p["file"] for p in written["parts"]] == ["block.step", "lid.step", "rail.step"]
    assert (run.work / "references" / "lid.step").read_bytes() == b"the lid"
    assert run.state.by_approval["references/lid.step"]["pinned"] is True
    assert run.state.by_approval["references/block.step"]["named"] == "r"
    # Its hash at the start is the file as written, which the run holds it to.
    assert run.state.given is not None and "references/placing.json" in run.state.given


# Approved again: taken without a new request


def test_a_re_approved_part_is_taken_and_only_its_joints_are_read_again(tmp_path: Path) -> None:
    test_tweaks.approved(tmp_path)
    run = assembly_run(tmp_path, DONE)
    assert run.drive().name == "met"
    first: list[list[str]] = run.box.asked  # type: ignore[attr-defined]
    # Read whole: every pair, both steps that read anything, and every need.
    assert not any("--pairs-with" in a for a in first)
    assert len(fit_ons(first)) == 2
    assert run.approve("sponsor").name == APPROVED
    reapproved(tmp_path)

    run, box = again(run, DONE)
    told = run.send_back("sponsor", "The block's slot was widened: take it.")
    # Taken without a new request: the new file, and whoever resumed is told.
    assert (run.work / "references" / "block.step").read_bytes() == WIDENED
    assert any(
        line.startswith("Approved again, and taken without a new request: "
                        "`references/block.step` is approval 2 of `r` now, where it was "
                        "approval 1")  # fmt: skip
        for line in told
    ), told
    # The model is told which part, both approvals and hashes, and what changed.
    (relayed,) = [e for e in events(run, "relayed") if e["relay"] == "reapproved"]
    message = relayed["message"]
    assert (
        f"- `references/block.step`, named `approved: r`: approval 2 of `r`, where it was "
        f"approval 1 of `r`. sha256 {BLOCK_SHA} before, {WIDENED_SHA} now."
    ) in message
    assert f"tweak 1 of approval 1, changing only inside `slot`: x 27 to 37, y 9 to 21, " \
        f"z 2 to 21: {test_tweaks.WIDEN}" in message  # fmt: skip
    assert "keep their reading from round 1" in message

    assert run.drive().name == "met"
    done = done_reply(run)
    assert done["detail"]["met"] is True, done["reply"]
    reply = done["reply"]
    asked = box.asked
    # Only the pairs with the block are read, the rail and post's kept.
    (placed,) = [a for a in asked if "clearance" in a and "--pairs-with" in a]
    assert placed[placed.index("--pairs-with") + 1 :] == ["references/block.step"]
    assert "- the placed pairs: 2 with a changed part read again, 1 kept as read at round 1" \
        in reply  # fmt: skip
    assert "`block.step` and `rail.step` touch" in reply
    # Only the block's step is read again; the post onto the rail is kept.
    (step,) = fit_ons(asked)
    assert step[step.index("--as") + 1] == "block"
    assert "(kept as read at round 1: neither it nor what's in place was approved again since)" \
        in reply  # fmt: skip
    # The needs: the rail and post's kept, the whole assembly's joints and the load read again.
    assert not [a for a in asked if a[2:4] == ["clearance", "references/rail.step"]]
    assert [a for a in asked if "fit-bed" in a] and [a for a in asked if "load" in a]
    assert "- needs kept as read at round 1: `pair`" in reply
    assert (
        "`seat` (it reads `table.json`, which places `references/block.step`, approved again "
        "since)"
    ) in reply
    assert "`holds` (a load case reads the whole, and is read again whenever a part changes)" \
        in reply  # fmt: skip
    assert "- pair, met: kept as read at round 1: it reads no part approved again since" in reply
    # The record names both hashes: the reply, the stop, the ledger and ROUNDS.md.
    both = (
        f"  - its hash, {WIDENED_SHA}, taken from {assembled.REAPPROVAL} at call "
    )
    assert both in reply and f"where it was {BLOCK_SHA}" in reply
    stop = (run.folder / "approvals" / "2" / "stop.md").read_text()
    assert f"## {by_approval.HEADING}, round 1" in stop
    assert both in stop and f"sha256 {BLOCK_SHA} before, {WIDENED_SHA} now" in stop
    assert both in (run.work / "record" / "ROUNDS.md").read_text()
    row = run.ledger.rows("SELECT * FROM approved_parts WHERE run='table' ORDER BY seq")
    assert [(r["approval"], r["sha"], r["was_approval"], r["was_sha"]) for r in row] == [
        (1, BLOCK_SHA, None, None),
        (2, WIDENED_SHA, 1, BLOCK_SHA),
    ]
    assert test_tweaks.WIDEN in str(row[1]["changed"])
    (latest,) = run.ledger.rows("SELECT given FROM assemblies WHERE run='table' AND round=2")
    kept = {one["file"]: one for one in json.loads(latest["given"])}
    assert kept["references/block.step"]["sha"] == WIDENED_SHA
    assert kept["references/block.step"]["approval"] == 2
    # A part named by its hash is as it was.
    assert kept["references/rail.step"]["sha"] == RAIL_SHA
    assert kept["references/rail.step"]["changes"][0]["source"] == "request"
    assert kept["references/rail.step"]["approval"] is None
    assert run.state.reread is None


def test_an_assembly_changed_since_reads_everything_again(tmp_path: Path) -> None:
    test_tweaks.approved(tmp_path)
    run = assembly_run(tmp_path, DONE)
    assert run.drive().name == "met"
    assert run.approve("sponsor").name == APPROVED
    reapproved(tmp_path)
    run, box = again(run, DONE)
    run.send_back("sponsor", "Take the block, and move the post.")
    moved = json.loads(json.dumps(ASSEMBLY))
    moved["parts"][1]["at"] = [0, 0, 12]
    (run.work / "table.json").write_text(json.dumps(moved))
    assert run.drive().name == "met"
    reply = done_reply(run)["reply"]
    assert "Everything was read again: `table.json` changed since round 1" in reply
    assert not any("--pairs-with" in a for a in box.asked)
    assert len(fit_ons(box.asked)) == 2
    assert "kept as read at round" not in reply


def test_a_part_named_by_one_approval_stays_as_it_was(tmp_path: Path) -> None:
    test_tweaks.approved(tmp_path)
    run = assembly_run(tmp_path, DONE, request=REQUEST.replace("approved: r", "approved: r#1"))
    assert run.drive().name == "met"
    assert run.approve("sponsor").name == APPROVED
    reapproved(tmp_path)
    run, _ = again(run)
    told = run.send_back("sponsor", "Look again.")
    assert not any("Approved again" in line for line in told)
    assert (run.work / "references" / "block.step").read_bytes() == BLOCK
    assert run.state.reapprovals == [] and run.state.reread is None


def test_a_resume_takes_a_re_approval_too(tmp_path: Path) -> None:
    test_tweaks.approved(tmp_path)
    run = assembly_run(tmp_path)
    assert run.drive().name == "blocked"
    reapproved(tmp_path)
    run, _ = again(run)
    told = run.resume()
    assert any("Approved again, and taken without a new request" in line for line in told)
    assert (run.work / "references" / "block.step").read_bytes() == WIDENED
    # No round was read before it, so nothing is kept: every reading is read.
    assert run.state.reread is None
    (relayed,) = [e for e in events(run, "relayed") if e["relay"] == "reapproved"]
    assert "keep their reading" not in relayed["message"]
    # The new hash holds: the widened block passes as given.
    checked = run._assembly_checked(run.work, "table.json")
    assert not checked.wrong, checked.refused()



# A withdrawn approval, a path spelled otherwise, and a reading kept twice


def test_a_part_whose_approval_was_withdrawn_isnt_met_pinned_or_not(tmp_path: Path) -> None:
    for named in ("approved: r#1", "approved: r"):
        root = tmp_path / named.replace(":", "").replace(" ", "-").replace("#", "-")
        test_tweaks.approved(root)
        run = assembly_run(root, DONE, request=REQUEST.replace("approved: r", named))
        assert run.drive().name == "met"
        Run.load(root / "r", lambda _: {}).send_back("sponsor", "The slot is wrong.")
        # It isn't approved while it places a part that isn't.
        with pytest.raises(Refused, match="approval 1 of `r`, named `approved: r(#1)?`, and it "
                                          "was withdrawn at"):  # fmt: skip
            run.approve("sponsor")
        run, _ = again(run, DONE)
        told = run.send_back("sponsor", "Read it again.")
        assert any(line.startswith(by_approval.WITHDRAWN_HEADING) for line in told), told
        (relayed,) = [e for e in events(run, "relayed") if e["relay"] == "approval_withdrawn"]
        assert "`references/block.step` was taken as approval 1 of `r`" in relayed["message"]
        assert run.drive().name == "blocked"
        done = done_reply(run)
        assert done["detail"]["met"] is False, done["reply"]
        assert done["detail"]["withdrawn"] == ["references/block.step"]
        assert by_approval.WITHDRAWN_DIDNT in done["reply"]
        assert f"## {by_approval.WITHDRAWN_HEADING}" in done["reply"]
        assert not (run.folder / "approvals" / "2").exists()


def test_a_withdrawn_part_the_assembly_doesnt_place_isnt_met_either(tmp_path: Path) -> None:
    # `approve` refuses every part taken by an approval withdrawn since, placed or not, so
    # `done` is never met with one: a met stop would be one nobody could approve.
    test_tweaks.approved(tmp_path)
    run = assembly_run(tmp_path, DONE)
    unplaced = {
        "parts": [p for p in ASSEMBLY["parts"] if p["name"] != "block"],
        "steps": ["rail", {"parts": ["post"], "way": "-z"}],
    }
    (run.work / "table.json").write_text(json.dumps(unplaced))
    assert run.drive().name == "met", done_reply(run)["reply"]
    Run.load(tmp_path / "r", lambda _: {}).send_back("sponsor", "The slot is wrong.")
    run, _ = again(run, DONE)
    run.send_back("sponsor", "Read it again.")
    assert run.drive().name == "blocked"
    done = done_reply(run)
    assert done["detail"]["met"] is False, done["reply"]
    assert done["detail"]["withdrawn"] == ["references/block.step"]
    assert by_approval.WITHDRAWN_DIDNT in done["reply"]
    assert "`references/block.step` was taken as approval 1 of `r`" in done["reply"]


@pytest.mark.parametrize(
    "spelled",
    [
        "./references/block.step",
        "references//block.step",
        # Another case: a filesystem that ignores case, as macOS's do, opens the changed block.
        "references/BLOCK.step",
        "references/block.STEP",
    ],
)
def test_a_need_spelling_the_changed_part_otherwise_is_read_again(
    tmp_path: Path, spelled: str
) -> None:
    if spelled.lower() != spelled and not ignores_case(tmp_path):
        # Where case counts, as on CI's Linux, no such file is there and it's never met: the
        # changed block can't be opened under it.
        pytest.skip("this filesystem tells case apart")
    test_tweaks.approved(tmp_path)
    run = assembly_run(tmp_path, DONE)
    odd = Need(
        "odd",
        "the block sits on the rail",
        "request",
        "bench",
        quote="They sit together.",
        command=f"clearance {spelled} references/rail.step --placed table.json",
        verdicts=["CLEAR", "TOUCHING"],
    )
    found = [PAIR, odd]
    run.state.needs = needs.dump(found)
    (run.folder / "needs" / "1.json").write_text(json.dumps([n.plain() for n in found]))
    run.save()
    assert run.drive().name == "met", done_reply(run)["reply"]
    assert run.approve("sponsor").name == APPROVED
    reapproved(tmp_path)
    run, _ = again(run, DONE)
    run.send_back("sponsor", "Take the block.")
    assert run.drive().name == "met"
    reply = done_reply(run)["reply"]
    assert f"`odd` (it names `{spelled}` through `..` or a link, not as written once" in reply
    assert "not as the folder spells it, or not there" in reply
    assert "- needs kept as read at round 1: `pair`" in reply


def test_a_reading_kept_twice_keeps_its_record(tmp_path: Path) -> None:
    test_tweaks.approved(tmp_path)
    run = assembly_run(tmp_path, DONE)
    assert run.drive().name == "met"
    assert run.approve("sponsor").name == APPROVED
    for k in (2, 3):
        reapproved(tmp_path)
        run, _ = again(run, DONE)
        told = run.send_back("sponsor", "Take the block.")
        assert any(f"is approval {k} of `r` now" in line for line in told), told
        assert run.drive().name == "met"
        assert "- needs kept as read at round" in done_reply(run)["reply"]
        assert run.approve("sponsor").name == APPROVED
    first = json.loads((run.folder / "rounds" / "001" / "readings" / "pair.json").read_text())
    for n in ("002", "003"):
        kept = run.folder / "rounds" / n / "readings" / "pair.json"
        assert json.loads(kept.read_text()) == first, n
    assert first["numbers"]["pairs"], first


# The bench, in its image: `clearance --pairs-with`


CUBES = """
import cadquery as cq

for k, x in enumerate((0, 10, 40, 70, 100)):
    cube = cq.Workplane("XY").box(10, 10, 10, centered=False).translate((x, 0, 0))
    cq.exporters.export(cube, f"c{k}.step")
"""


@pytest.mark.bench
def test_clearance_reads_only_the_pairs_with_a_changed_part_as_every_pair_reads_them(
    tmp_path: Path,
) -> None:
    """Five 10 mm cubes along x, the first two touching and the rest 20 mm apart: with
    `--pairs-with c0.step` only c0's four pairs are read, each as the reading of every pair reads
    it, by its bounds where that one does."""
    if host.image_id() is None:
        pytest.fail(f"no image {host.IMAGE}: run `scripts/bench.py build` first")
    (tmp_path / "parts.py").write_text(CUBES, encoding="utf-8")
    made = host.run(["parts.py"], tmp_path, python=True)
    assert made.returncode == 0, made.stdout + made.stderr
    files = [f"c{k}.step" for k in range(5)]

    def ask(*args: str) -> tuple[str, dict[str, Any]]:
        done = host.run(["clearance", *files, *args], tmp_path)
        saved = re.search(r"saved: (\S+)\.txt and \.json", done.stdout)
        assert saved, f"nothing saved: {done.stdout}{done.stderr}"
        return done.stdout, json.loads((tmp_path / f"{saved.group(1)}.json").read_text())

    _, every = ask()
    text, some = ask("--pairs-with", "c0.step")
    assert some["numbers"]["pairs_with"] == ["c0.step"]
    assert "pairs read: the 4 of 10 with a part from c0.step" in text, text

    def keyed(pairs: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
        return {(p["a"], p["b"]): {k: v for k, v in p.items() if k != "seconds"} for p in pairs}

    wanted = {k: v for k, v in keyed(every["numbers"]["pairs"]).items() if "c0.step" in k}
    assert keyed(some["numbers"]["pairs"]) == wanted
    assert len(wanted) == 4
    assert [p["read_by"] for p in some["numbers"]["pairs"] if p.get("read_by")] == ["bounds"] * 3
    assert some["verdict"] == every["verdict"] == "TOUCHING", text
    _, none = ask("--pairs-with", "elsewhere.step")
    assert none["verdict"] == "NO ANSWER"


#: Two cubes apart in one file, and a third between them: one file of two solids.
TWO = """
import cadquery as cq

two = (
    cq.Workplane("XY").box(10, 10, 10, centered=False)
    .union(cq.Workplane("XY").box(10, 10, 10, centered=False).translate((30, 0, 0)))
)
cq.exporters.export(two, "two.step")
middle = cq.Workplane("XY").box(10, 10, 10, centered=False).translate((15, 0, 0))
cq.exporters.export(middle, "middle.step")
"""


@pytest.mark.bench
def test_a_slide_with_pairs_with_reads_as_with_every_pair(tmp_path: Path) -> None:
    """A file of two solids not named by `--pairs-with`, and the last file slid: its own bodies'
    pair is read too, so the slide tells a separate body as it does with every pair."""
    if host.image_id() is None:
        pytest.fail(f"no image {host.IMAGE}: run `scripts/bench.py build` first")
    (tmp_path / "parts.py").write_text(TWO, encoding="utf-8")
    made = host.run(["parts.py"], tmp_path, python=True)
    assert made.returncode == 0, made.stdout + made.stderr

    def ask(*args: str) -> tuple[str, dict[str, Any]]:
        done = host.run(["clearance", "two.step", "middle.step", "--slide", "+z", *args], tmp_path)
        saved = re.search(r"saved: (\S+)\.txt and \.json", done.stdout)
        assert saved, f"nothing saved: {done.stdout}{done.stderr}"
        return done.stdout, json.loads((tmp_path / f"{saved.group(1)}.json").read_text())

    _, every = ask()
    text, some = ask("--pairs-with", "middle.step")
    assert some["verdict"] == every["verdict"], text
    assert some["numbers"]["slide"] == every["numbers"]["slide"]
    assert "and each file's own bodies', for the slide" in text, text
