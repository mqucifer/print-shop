"""A tweak round for an approved part, changing only a named region (mqucifer/print-shop#451).

Everything is made up: a block, `block.step`, with a slot for a nut, and its lid, `lid.step`,
approved with a need on each and an eye need picked on both. A tweak widens the slot for the
nut's washer, inside the region `slot`. Against it: a tweak that also moves a hole outside the
region, a pick whose stop showed the region, a `done` naming other files, and a tweak dropped.

No Docker for most: a scripted model drives each run, and a box answers each bench command,
with the bench's `regions` helper answering as it reads the planted block
(`bench_cases/planted_tweak.py`), which the tests marked `bench` read for real.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from print_shop.bench import host
from print_shop.bench import overlap as overlap_module
from print_shop.bench.regions import MARK as REGIONS_MARK
from print_shop.rounds import judge, needs, paths, records, transcript, tweaks
from print_shop.rounds.box import Box, Ran
from print_shop.rounds.needs import Need
from print_shop.rounds.run import APPROVED, Refused, Run, summarise
from tests.rounds_fakes import Scripted, flat, tool
from tests.test_holding import Answers

REQUEST = """\
A block with a slot for an M5 nut, and its lid.

## Requirements
- The block and the lid each read whole.
- It looks plain.

## Stops
- no plan
"""
BLOCK = Need(
    "block-ok",
    "the block reads whole",
    "request",
    "bench",
    quote="The block and the lid each read whole.",
    command="info block.step",
    verdicts=["OK"],
)
LID = Need(
    "lid-ok",
    "the lid reads whole",
    "request",
    "bench",
    quote="The block and the lid each read whole.",
    command="info lid.step",
    verdicts=["OK"],
)
LOOK = Need("look", "it looks plain", "request", "eye", quote="It looks plain.", look_for="plain")
SEAT = Need("seat", "the slot looks clean", "request", "eye", quote="It looks plain.",
            look_for="the slot's edges")  # fmt: skip
DONE = tool(
    "done",
    script="make.py",
    part=["block.step", "lid.step"],
    on_bed=flat("block.step", "lid.step"),
    fix_shape="first",
    closing="The block and its lid.",
)
TWEAKED = tool(
    "done",
    script="make.py",
    part=["block.step", "lid.step"],
    on_bed=flat("block.step", "lid.step"),
    fix_shape="tweak",
    closing="The slot widened for the washer.",
)
WIDEN = "Widen the nut's slot from 8.3 mm to 10.6 mm, for the M5 washer."
SLOT = "slot=27,9,2,37,21,21"
CHANGE_BLOCK = tool("write", path="block.step", content="the block, its slot widened")
#: The planted block as the bench reads it (`bench_cases/planted_tweak.py`): the slot widened
#: inside its region, and nothing else.
WIDENED: dict[str, Any] = {
    "volume_mm3": 22729.8283,
    "volume_after_mm3": 22417.0283,
    "box": [[0.0, 0.0, 0.0], [40.0, 30.0, 20.0]],
    "outside": {
        "before_mm3": 21698.6283,
        "after_mm3": 21698.6283,
        "common_mm3": 21698.6283,
        "removed_mm3": 0.0,
        "removed_at": None,
        "added_mm3": 0.0,
        "added_at": None,
    },
    "faces": {
        "before": 12,
        "after": 12,
        "matched": 12,
        "unmatched_before": 0,
        "unmatched_after": 0,
        "approved_unmatched": [],
        "tweak_unmatched": [],
    },
    "edges": {
        "before": 28,
        "after": 28,
        "matched": 28,
        "unmatched_before": 0,
        "unmatched_after": 0,
        "approved_unmatched": [],
        "tweak_unmatched": [],
    },
    "points": {
        "read_before": 533,
        "read_after": 533,
        "off_after": 0,
        "off_before": 0,
        "approved_off_tweak": [],
        "tweak_off_approved": [],
        "within_mm": 0.001,
    },
    "regions": [
        # Open at the top: seen from above and along iso.
        {"name": "slot", "before_mm3": 1031.2, "after_mm3": 718.4, "removed_mm3": 312.8,
         "added_mm3": 0.0, "visible": {"top": True, "bottom": False, "front": False,
                                       "side": False, "iso": True}},  # fmt: skip
    ],
}
#: The same read, its slot opening downward, as a seat on a part's underside: seen from below
#: alone, so no view of the stop's (iso, top and front) sees it.
LONG = {
    **WIDENED,
    "regions": [
        {**WIDENED["regions"][0], "visible": {"top": False, "bottom": True, "front": False,
                                              "side": False, "iso": False}},  # fmt: skip
    ],
}
#: The same, with the hole at x 8 moved 1 mm along y, outside the region.
MOVED = {
    **LONG,
    "outside": {
        **WIDENED["outside"],
        "common_mm3": 21639.7587,
        "removed_mm3": 58.869593,
        "removed_at": [[6.5, 8.5, 0.0], [9.5, 10.5, 20.0]],
        "added_mm3": 58.869593,
        "added_at": [[6.5, 6.5, 0.0], [9.5, 8.5, 20.0]],
    },
    "points": {
        **WIDENED["points"],
        "off_after": 60,
        "off_before": 60,
        "approved_off_tweak": [{"at": [7.9396, 9.4988, 6.6667], "mm": 0.9976}],
        "tweak_off_approved": [{"at": [7.9396, 7.5012, 13.3333], "mm": 0.9976}],
    },
}


class Bench(Answers):
    """Each bench command `OK`, the model's script leaving the part files as they are in work,
    and the bench's `regions` helper answering each changed file with `read`, keeping each
    request it was given."""

    def __init__(self, work: Path, read: dict[str, Any] | None = None,
                 inside: float = 100.0) -> None:  # fmt: skip
        super().__init__(work)
        self.read = read or LONG
        self.regions: list[dict[str, Any]] = []
        #: Each region's volume inside each file, of each file's 10,000 mm³, at a tweak's start.
        self.inside = inside

    def python(self, script: str, where: Path | None = None, timeout: int | None = None) -> Ran:
        here = where or self.work
        for name in ("block.step", "lid.step"):
            if (self.work / name).exists() and not (here / name).exists():
                shutil.copy(self.work / name, here / name)
        return Ran(0, "ran\n", 0.1)

    def helper(
        self, module: str, args: list[str], timeout: int = 120, where: Path | None = None
    ) -> Ran:
        if module == "overlap":
            said = {"files": {name: {} for name in args}, "pairs": [], "unread": {}}
            return Ran(0, overlap_module.MARK + json.dumps(said), 0.1)
        if module == "regions":
            request = json.loads(args[0])
            assert where is not None
            if "measure" in request:
                measured = {
                    one["name"]: {
                        "volume_mm3": 10000.0,
                        "box": [[0.0, 0.0, 0.0], [40.0, 30.0, 20.0]],
                        "regions": [{"name": r["name"], "inside_mm3": self.inside}
                                    for r in one["regions"]],
                    }
                    for one in request["measure"]
                    if (where / one["file"]).is_file()
                }  # fmt: skip
                return Ran(0, REGIONS_MARK + json.dumps({"measure": measured}), 0.1)
            for one in request["files"]:
                assert (where / one["before"]).is_file() and (where / one["after"]).is_file()
            self.regions.append(request)
            files = {one["name"]: self.read for one in request["files"]}
            return Ran(0, REGIONS_MARK + json.dumps({"files": files, "seconds": 1.5}), 0.1)
        return super().helper(module, args, timeout, where)


def boxed(run: Run, box: Bench) -> Run:
    run.box = box  # type: ignore[assignment]
    run.tools.box = box  # type: ignore[assignment]
    return run


def asked(run: Run, n: int, files: dict[str, str], shown: dict[str, Any] | None) -> None:
    """An ask the run sent, its sheet drawing `files` as variant A, and what it drew."""
    folder = run.folder / "asks" / str(n)
    (folder / "variants" / "A").mkdir(parents=True)
    kept = {
        "question": "Does it look right?",
        "variants": [{"name": "A", "files": list(files)}],
        "seen": {"variants": {"A": files}},
    }
    if shown is not None:
        kept["shown"] = shown
    (folder / "asked.json").write_text(json.dumps(kept))


def approved(root: Path, *eyes: Need, close: str = "") -> Run:
    """A run approved at its first stop: the block and its lid, a need on each, and each eye
    need picked at its own ask, whose sheet drew both files whole, from the ask's default views,
    and `close` as a close-up where it's given."""
    model = Scripted([DONE], [tool("blocked", reason="Out of turns.")])
    run = Run.start(root, "r", REQUEST, [], model, sleep=lambda _: None)
    boxed(run, Bench(run.work))
    (run.work / "block.step").write_text("the block, its slot for a bare nut")
    (run.work / "lid.step").write_text("the lid")
    (run.work / "make.py").write_text("print('made')")
    (run.folder / "breakdowns").mkdir(exist_ok=True)
    broken = {"parts": [{"name": n, "what": f"the {n}"} for n in ("block", "lid")]}
    (run.folder / "breakdowns" / "1.json").write_text(json.dumps({**broken, "joins": []}))
    run.state.breakdowns = 1
    found = [BLOCK, LID, *eyes]
    run.state.needs = needs.dump(found)
    run.state.needs_open = False
    run.state.needs_version = 1
    (run.folder / "needs").mkdir(exist_ok=True)
    (run.folder / "needs" / "1.json").write_text(json.dumps([n.plain() for n in found]))
    held = {
        name: paths.content_hash(name, (run.work / name).read_bytes())
        for name in ("block.step", "lid.step")
    }
    for k, eye in enumerate(eyes, start=1):
        shown = {"views": ["iso", "top", "front"], "close": [close] if close and k > 1 else [],
                 "cuts": []}  # fmt: skip
        asked(run, k, held, shown)
        run.state.picks[eye.id] = {
            "pick": "A", "reason": "plain and even", "ask": k, "by": "sponsor", "files": held,
        }  # fmt: skip
    run.state.asks = len(eyes)
    run.state.stage = "rounds"
    run._start_round()
    run.save()
    assert run.drive().name == "met", replies(run)[-1]["reply"]
    assert run.approve("sponsor").name == APPROVED
    return run


def tweaked(run: Run, *turns: Any, read: dict[str, Any] | None = None,
            regions: tuple[str, ...] = (SLOT,)) -> tuple[Run, Bench, list[str]]:  # fmt: skip
    """The approved run, loaded again as a resume would, and tweaked: the model's `turns`, then
    blocked."""
    model = Scripted(*[list(t) if isinstance(t, tuple) else [t] for t in turns],
                     [tool("blocked", reason="Out of turns.")])  # fmt: skip
    again = Run.load(run.folder, model, sleep=lambda _: None)
    box = Bench(again.work, read)
    boxed(again, box)
    told = again.tweak("sponsor", WIDEN, list(regions))
    return again, box, told


def replies(run: Run) -> list[dict[str, Any]]:
    return [e for e in transcript.events_of(run.session.events) if e["kind"] == "tool"]


def last_done(run: Run) -> dict[str, Any]:
    return [e for e in replies(run) if e["name"] == "done"][-1]


def rows(run: Run, sql: str) -> list[dict[str, Any]]:
    return [dict(r) for r in run.ledger.rows(sql)]


# Wanted: the slot widened, and nothing else


def test_a_tweak_that_widens_one_slot_passes_with_only_the_slot_changed(tmp_path: Path) -> None:
    run, box, told = tweaked(approved(tmp_path, LOOK), CHANGE_BLOCK, TWEAKED)
    assert told[-1].startswith("Tweak 1 of approval 1: only `slot`: x 27 to 37, y 9 to 21")
    first = [e for e in transcript.events_of(run.session.events) if e["kind"] == "relayed"][-1]
    assert first["relay"] == "tweak" and first["text"] == WIDEN
    assert "Only these regions may change" in first["message"]
    assert run.drive().name == "met"
    done = last_done(run)
    assert done["detail"]["met"] is True
    assert done["detail"]["outside"] == {"held": True, "refused": []}
    reply = done["reply"]
    assert reply.startswith("Round 2: every need is met."), reply
    assert f"Asked by the Sponsor, of approval 1: {WIDEN}" in reply
    assert (
        "- `block.step`: the same outside the regions: nothing removed or added there by volume "
        "(their common 21698.628 mm³ of 21698.628), each of its 12 faces and 28 edges matched, "
        "and 533 and 533 points of each one's faces and edges on its match, within 0.001 mm"
    ) in reply
    assert "- `slot`: x 27 to 37, y 9 to 21, z 2 to 21, 1.0% of the part's volume" in reply
    assert "- `lid.step`: unchanged, by what it holds" in reply
    assert (
        "- `slot` in `block.step`: 1031.200 mm³ before, 718.400 after: 312.800 removed, 0.000 "
        "added"
    ) in reply
    kept = json.loads((run.folder / "rounds" / "002" / "tweak" / "outside.json").read_text())
    assert kept["seconds"] == 1.5, "the bench's own time"
    # Only the changed file goes to the bench, held outside the one region.
    [request] = box.regions
    assert [one["name"] for one in request["files"]] == ["block.step"]
    assert request["files"][0]["regions"] == [{"name": "slot", "box": [[27, 9, 2], [37, 21, 21]]}]
    # The block's need is read again, and the lid's kept, said kept.
    read = run.folder / "rounds" / "002" / "readings"
    assert (read / "block-ok.txt").is_file() and not (read / "lid-ok.txt").exists()
    assert "- kept as read at approval, none of their files changed: `lid-ok`" in reply
    assert "- read again: `block-ok` (it reads `block.step`, which changed)" in reply
    assert "- lid-ok, met: kept as read at round 1, approval 1: none of its files changed" in reply
    # The pick saw the approved block, and its stop drew the whole part from views that don't
    # see the slot: kept, said kept.
    assert (
        "- `look`: its pick is kept: `block.step` changed only inside the tweak's `slot`, which "
        "its stop at ask 1 didn't show"
    ) in reply
    stop = (run.folder / "approvals" / "2" / "stop.md").read_text()
    assert stop.index("## The tweak") < stop.index("## What the model said")
    assert "Each region before and after, the approved part above and the tweak below:" in stop
    assert f"- `slot`: {run.folder / 'approvals' / '2' / 'tweak' / 'slot.png'}" in stop
    drawn = [a for a in box.asked if a[:1] == ["render"] and "before=before/block.step" in a]
    assert drawn and "--close=32,15,11.5,11.4,iso" in drawn[0], drawn


def test_a_tweak_that_also_moves_a_hole_outside_the_region_is_refused(tmp_path: Path) -> None:
    run, box, _ = tweaked(approved(tmp_path, LOOK), CHANGE_BLOCK, TWEAKED, read=MOVED)
    assert run.drive().name == "blocked"
    done = last_done(run)
    assert done["detail"]["met"] is False
    assert done["detail"]["outside"]["held"] is False
    reply = done["reply"]
    assert reply.startswith(f"Round 2: not met yet. {tweaks.OUTSIDE_CHANGED}"), reply
    # Naming where.
    assert (
        "- `block.step`: 58.870 mm³ the approved part had, and the tweak hasn't, outside the "
        "regions, within x 6.5 to 9.5, y 8.5 to 10.5, z 0 to 20"
    ) in reply
    assert (
        "- `block.step`: 58.870 mm³ the tweak has, and the approved part hadn't, outside the "
        "regions, within x 6.5 to 9.5, y 6.5 to 8.5, z 0 to 20"
    ) in reply
    assert (
        "- `block.step`: 60 point(s) of the approved surface lie off the tweak's, outside the "
        "regions, the farthest 0.9976 mm off at (7.9396, 9.4988, 6.6667)"
    ) in reply
    # Nothing else is read, and nothing goes to the stop.
    assert not (run.folder / "rounds" / "002" / "readings").exists()
    assert f"- block-ok, NOT MET: {judge.NOT_READ_OUTSIDE}." in reply
    assert not (run.folder / "approvals" / "2").exists()
    assert run.state.round == 3


# The approval keeps its history


def test_the_tweak_s_approval_supersedes_the_old_one_which_isn_t_withdrawn(tmp_path: Path) -> None:
    run, _, _ = tweaked(approved(tmp_path, LOOK), CHANGE_BLOCK, TWEAKED)
    assert run.drive().name == "met"
    ending = run.approve("stand-in: a Claude builder", "the washer fits")
    assert ending.name == APPROVED
    assert ending.said["tweak"] == 1 and ending.said["supersedes"] == 1
    first, second = rows(
        run,
        "SELECT id, approval, decision, withdrawn_at, superseded_at, superseded_by, "
        "superseded_tweak FROM decisions ORDER BY id",
    )
    assert (first["approval"], first["decision"], first["withdrawn_at"]) == (1, APPROVED, None)
    assert first["superseded_at"] is not None
    assert (first["superseded_by"], first["superseded_tweak"]) == (second["id"], 1)
    assert (second["approval"], second["decision"], second["superseded_at"]) == (2, APPROVED, None)
    # The tweak's approval row says what changed, the region and the new hash.
    [row] = rows(run, "SELECT tweak, part_hashes FROM approvals WHERE n=2")
    kept = json.loads(row["tweak"])
    assert kept["change"] == WIDEN and kept["of_approval"] == 1 and kept["tweak"] == 1
    assert kept["regions"] == [{"name": "slot", "low": [27.0, 9.0, 2.0],
                                "high": [37.0, 21.0, 21.0], "file": ""}]  # fmt: skip
    block = paths.content_hash("block.step", b"the block, its slot widened")
    assert kept["part_hashes"]["block.step"] == block
    assert json.loads(row["part_hashes"])["block.step"] == block
    [tweak] = rows(run, "SELECT ended, ended_by, new_approval, new_decision, change FROM tweaks")
    assert tweak == {"ended": APPROVED, "ended_by": "stand-in: a Claude builder",
                     "new_approval": 2, "new_decision": second["id"], "change": WIDEN}  # fmt: skip
    assert run.state.tweak is None
    summary = summarise(run.folder)
    assert summary["approvals_superseded"][0]["decision"] == first["id"]
    assert summary["approvals_withdrawn"] == []
    # `read-back` writes it to a ledger whose row doesn't say so yet.
    run.ledger.change("UPDATE decisions SET superseded_at=NULL, superseded_by=NULL")
    records.read_back(run.folder, run.ledger)
    [again] = rows(run, f"SELECT superseded_by FROM decisions WHERE id={first['id']}")
    assert again["superseded_by"] == second["id"]
    # A send-back after it withdraws the tweak's approval, and the old one stays superseded.
    run.send_back("sponsor", "The lid's edge is rough.")
    found = rows(run, "SELECT id, withdrawn_at, superseded_at FROM decisions ORDER BY id")
    assert found[0]["withdrawn_at"] is None and found[0]["superseded_at"] is not None
    assert found[1]["withdrawn_at"] is not None


# Look picks


def test_a_pick_whose_stop_showed_the_region_is_asked_again(tmp_path: Path) -> None:
    """`seat` was picked at an ask whose close-up was on the slot; `look` from the whole views."""
    run, _, _ = tweaked(approved(tmp_path, LOOK, SEAT, close="32,15,10,5"), CHANGE_BLOCK, TWEAKED)
    assert run.drive().name == "blocked"
    done = last_done(run)
    assert done["detail"]["met"] is False
    reply = done["reply"]
    assert (
        "- seat, NOT MET: the Sponsor picked A at ask 2, and that pick doesn't hold: block.step "
        "changed since, or a clean run didn't leave it (`block.step` changed inside `slot`, "
        "which its stop showed (`slot`: its close-up `32,15,10,5` reaches it): asked again)"
    ) in reply
    assert "- `look`: its pick is kept: `block.step` changed only inside" in reply
    assert "- `seat`: its pick is asked again: the Sponsor picked A at ask 2" in reply


def test_a_pick_whose_whole_views_see_the_region_is_asked_again(tmp_path: Path) -> None:
    """The planted block's slot opens at the top: the stop's top and iso views see it, however
    small a share of the part it is."""
    run, _, _ = tweaked(approved(tmp_path, LOOK), CHANGE_BLOCK, TWEAKED, read=WIDENED)
    assert run.drive().name == "blocked"
    reply = last_done(run)["reply"]
    assert (
        "(`block.step` changed inside `slot`, which its stop showed (`slot`: its whole iso, top "
        "view(s) see it, unhidden by the part): asked again)"
    ) in reply


def test_outside_the_regions_volume_is_held_to_a_figure_and_every_face_to_its_match() -> None:
    """A fillet of a few hundredths of a mm³ on a large part: over the floor, whatever the part's
    size; and one under it is still a face that matches none."""
    fillet = {**LONG, "volume_mm3": 1e7, "outside": {**LONG["outside"], "removed_mm3": 0.0386}}
    assert not tweaks.Compared("plate.step", fillet).same
    assert tweaks.Compared("plate.step", {**fillet, "outside": LONG["outside"]}).same
    under = {
        **LONG,
        "outside": {**LONG["outside"], "removed_mm3": 0.0005},
        "faces": {**LONG["faces"], "unmatched_after": 1,
                  "tweak_unmatched": [{"kind": "TORUS", "size": 0.1234, "at": [1, 2, 3]}]},
    }  # fmt: skip
    compared = tweaks.Compared("plate.step", under)
    assert not compared.same
    assert compared.where() == [
        "`plate.step`: 1 of the tweak's faces outside the regions match none of the approved "
        "part's, the first a torus face of 0.1234 mm² at (1, 2, 3)"
    ]


def test_a_stop_shows_a_region_by_a_close_up_a_cut_or_a_view_that_sees_it() -> None:
    slot = tweaks.region(SLOT, 1)
    whole = tweaks.Shown(views=["iso", "top", "front"])
    hidden = {"top": False, "bottom": True, "front": False, "side": False, "iso": False}
    assert tweaks.showed(whole, slot, hidden) == ""
    assert tweaks.showed(tweaks.Shown(views=["bottom"]), slot, hidden) == (
        "its whole bottom view(s) see it, unhidden by the part"
    )
    # What a view sees not read is taken as seen.
    assert "its whole iso, top, front view(s)" in tweaks.showed(whole, slot, None)
    assert "its whole top view(s)" in tweaks.showed(tweaks.Shown(views=["top"]), slot, {})
    assert tweaks.showed(tweaks.Shown(close=["5,5,5,2"]), slot, hidden) == ""
    assert "close-up `30,10,3,4`" in tweaks.showed(tweaks.Shown(close=["30,10,3,4"]), slot, hidden)
    assert "cut `z=10`" in tweaks.showed(tweaks.Shown(cuts=["z=10"]), slot, hidden)
    assert tweaks.showed(tweaks.Shown(cuts=["z=10,x=0:20"]), slot, hidden) == ""
    assert tweaks.showed(tweaks.Shown(cuts=["x=5"]), slot, hidden) == ""
    plane = "at=30,15,10,normal=1,1,0"
    assert "passes through" in tweaks.showed(tweaks.Shown(cuts=[plane]), slot, hidden)
    assert tweaks.showed(tweaks.Shown(known=False), slot, hidden) == (
        "what its sheet drew wasn't kept"
    )


def test_a_large_region_is_the_sponsor_s_alone_to_ask_for(tmp_path: Path) -> None:
    """Of the part's 20,000 mm³, a region holding 3,500 is 17.5%, over the 15% a stand-in may
    ask for; the Sponsor may, and the stop says its share."""
    run = approved(tmp_path, LOOK)
    again = Run.load(run.folder, Scripted(), sleep=lambda _: None)
    boxed(again, Bench(again.work, inside=1750.0))
    with pytest.raises(Refused) as refused:
        again.tweak("stand-in: a Claude builder", WIDEN, [SLOT])
    assert str(refused.value) == (
        "`slot` is 17.5% of the part's volume, where a region holds at most 15% of it unless "
        "the Sponsor asks for it: --by sponsor"
    )
    assert not (again.folder / "tweaks" / "1").exists()
    assert again.state.tweak is None
    again.tweak("sponsor", WIDEN, [SLOT])
    kept = json.loads((again.folder / "tweaks" / "1" / "tweak.json").read_text())
    assert kept["shares"] == {"slot": 0.175}
    # A share that can't be read is the Sponsor's too.
    other = approved(tmp_path / "other", LOOK)
    third = Run.load(other.folder, Scripted(), sleep=lambda _: None)
    box = Bench(third.work)
    box.helper = lambda *a, **k: Ran(1, "it fell over\n", 0.1)  # type: ignore[method-assign]
    boxed(third, box)
    with pytest.raises(Refused, match="`slot`'s share of the part couldn't be read: the bench "
                                      "exited 1: it fell over"):  # fmt: skip
        third.tweak("stand-in: a Claude builder", WIDEN, [SLOT])


def test_an_ask_from_before_it_kept_what_it_drew_is_read_from_its_call(tmp_path: Path) -> None:
    (tmp_path / "asks" / "1").mkdir(parents=True)
    (tmp_path / "asks" / "1" / "asked.json").write_text(
        json.dumps({"variants": [{"name": "A", "files": ["block.step"]}]})
    )
    events = [
        {"kind": "tool", "name": "ask", "outcome": "ok",
         "arguments": json.dumps({"close": "1,1,1,1", "views": "top"})},
        {"kind": "tool", "name": "ask", "outcome": "ok",
         "arguments": json.dumps({"close": "32,15,10,5", "cuts": "z=4"})},
        {"kind": "tool", "name": "send_ask", "outcome": "ok", "arguments": "{}"},
    ]  # fmt: skip
    (tmp_path / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    shown = tweaks.shown_at(tmp_path, 1, ("iso", "top", "front"))
    assert shown == tweaks.Shown(["iso", "top", "front"], ["32,15,10,5"], ["z=4"])
    assert tweaks.shown_at(tmp_path, 2, ("iso",)).known is False


def test_a_new_ask_keeps_what_its_sheet_drew(tmp_path: Path) -> None:
    model = Scripted(
        [tool("ask", question="Is the slot clean?", variants=[{"name": "A",
              "files": ["block.step"]}], close="32,15,10,5", cuts="z=10")],
        [tool("send_ask", says="The block, its slot close up.")],
    )  # fmt: skip
    run = Run.start(tmp_path, "r", REQUEST, [], model, sleep=lambda _: None)
    boxed(run, Bench(run.work))
    (run.work / "block.step").write_text("the block")
    assert run.drive().name == "ask"
    kept = json.loads((run.folder / "asks" / "1" / "asked.json").read_text())
    assert kept["shown"] == {
        "views": ["iso", "top", "front"], "close": ["32,15,10,5"], "cuts": ["z=10"], "known": True
    }  # fmt: skip


# What a tweak refuses


def test_a_tweak_is_only_of_an_approved_part_and_names_its_regions(tmp_path: Path) -> None:
    run = approved(tmp_path, LOOK)
    again = Run.load(run.folder, Scripted(), sleep=lambda _: None)
    boxed(again, Bench(again.work))
    with pytest.raises(Refused, match="needs its change"):
        again.tweak("sponsor", " ", [SLOT])
    with pytest.raises(Refused, match="at least one region"):
        again.tweak("sponsor", WIDEN, [])
    with pytest.raises(Refused, match="a region is"):
        again.tweak("sponsor", WIDEN, ["slot=1,2,3"])
    with pytest.raises(Refused, match="is flat"):
        again.tweak("sponsor", WIDEN, ["slot=0,0,0,1,1,0"])
    with pytest.raises(Refused, match="`base.step`, which isn't a file of the approved part"):
        again.tweak("sponsor", WIDEN, [f"base.step:{SLOT}"])
    with pytest.raises(Refused, match="has a name of its own"):
        again.tweak("sponsor", WIDEN, [SLOT, SLOT])
    with pytest.raises(Refused, match="`by` says who"):
        again.tweak("the operator", WIDEN, [SLOT])
    (again.work / "make.py").write_text("print('changed')")
    with pytest.raises(Refused, match=r"isn't as approved: `make.py` changed since"):
        again.tweak("sponsor", WIDEN, [SLOT])
    (again.work / "make.py").write_text("print('made')")
    again.tweak("sponsor", WIDEN, [f"block.step:{SLOT}"])
    with pytest.raises(Refused, match="a tweak is open already"):
        again.tweak("sponsor", WIDEN, [SLOT])
    fresh = Run.start(tmp_path, "s", REQUEST, [], Scripted(), sleep=lambda _: None)
    with pytest.raises(Refused, match="a tweak is of an approved part: this run is not ended"):
        fresh.tweak("sponsor", WIDEN, [SLOT])


def test_a_region_that_doesn_t_meet_the_part_is_refused_whoever_asks(tmp_path: Path) -> None:
    """A probe box far off the part holds nothing to change; a box of air touching the part, for
    a tab to be added, meets it."""
    run = approved(tmp_path, LOOK)
    again = Run.load(run.folder, Scripted(), sleep=lambda _: None)
    boxed(again, Bench(again.work, inside=0.0))
    with pytest.raises(Refused) as refused:
        again.tweak("sponsor", WIDEN, [SLOT, "probe=-1010,-1010,-1010,-1000,-1000,-1000"])
    assert str(refused.value) == (
        "the region `probe` doesn't meet the part: `probe`: x -1010 to -1000, y -1010 to -1000, "
        "z -1010 to -1000, where `block.step` x 0 to 40, y 0 to 30, z 0 to 20, `lid.step` x 0 "
        "to 40, y 0 to 30, z 0 to 20"
    )
    assert not (again.folder / "tweaks" / "1").exists() and again.state.tweak is None
    again.tweak("stand-in: a Claude builder", WIDEN, ["block.step:tab=40,10,0,45,20,5"])
    assert again.state.tweak is not None


def test_done_naming_other_files_than_the_approved_ones_is_refused(tmp_path: Path) -> None:
    other = tool("done", script="make.py", part=["block.step"], on_bed=flat("block.step"),
                 fix_shape="tweak", closing="The block alone.")  # fmt: skip
    run, box, _ = tweaked(approved(tmp_path, LOOK), CHANGE_BLOCK, other)
    assert run.drive().name == "blocked"
    done = last_done(run)
    assert done["why"] == "tweak_files"
    assert "a tweak keeps the approved part's files, `block.step`, `lid.step`" in done["reply"]
    assert "This `done` leaves out `lid.step`." in done["reply"]
    assert box.regions == []


def test_a_close_drops_the_tweak_and_the_approval_stands(tmp_path: Path) -> None:
    run, _, _ = tweaked(approved(tmp_path, LOOK), CHANGE_BLOCK, TWEAKED, read=MOVED)
    assert run.drive().name == "blocked"
    assert (run.work / "block.step").read_text() == "the block, its slot widened"
    ending = run.close("sponsor", "Not worth it.")
    assert ending.name == APPROVED and ending.said["tweak_dropped"] == 1
    assert (run.work / "block.step").read_text() == "the block, its slot for a bare nut"
    dropped = run.folder / "tweaks" / "1" / "work-dropped" / "block.step"
    assert dropped.read_text() == "the block, its slot widened"
    [decision] = rows(run, "SELECT decision, withdrawn_at, superseded_at FROM decisions")
    assert decision == {"decision": APPROVED, "withdrawn_at": None, "superseded_at": None}
    [tweak] = rows(run, "SELECT ended, ended_by, ended_why FROM tweaks")
    assert tweak == {"ended": "dropped", "ended_by": "sponsor", "ended_why": "Not worth it."}
    assert run.state.tweak is None and run.state.ending is not None
    assert run.state.ending["name"] == APPROVED
    # The work folder is as approved again, so a tweak can start from it.
    again = Run.load(run.folder, Scripted(), sleep=lambda _: None)
    boxed(again, Bench(again.work))
    assert again.tweak("sponsor", WIDEN, [SLOT])


def test_an_open_tweak_is_said_after_each_compaction(tmp_path: Path) -> None:
    run, _, _ = tweaked(approved(tmp_path, LOOK))
    note = run.compaction_note()
    assert "A tweak of approval 1 is open, asked by the Sponsor: Widen the nut's slot" in note
    assert "- `slot`: x 27 to 37, y 9 to 21, z 2 to 21" in note


# In the image: the bench's own reading of the planted block


@pytest.fixture(scope="module")
def planted(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if host.image_id() is None:
        pytest.fail(f"no image {host.IMAGE}: run `scripts/bench.py build` first")
    found = tmp_path_factory.mktemp("planted")
    here = Path(__file__).parent / "bench_cases" / "planted_tweak.py"
    shutil.copy(here, found / "planted_tweak.py")
    made = host.run(["planted_tweak.py"], found, python=True)
    assert made.returncode == 0, made.stdout + made.stderr
    return found


def held_in(planted: Path, where: Path, after: str, before: str = "approved",
            region: str = SLOT, *more: str) -> tweaks.Outside:  # fmt: skip
    """`tweaks.compare` with the bench in its image: the approved file `before` against `after`,
    outside `region`."""
    (where / "before").mkdir(parents=True)
    (where / "judged").mkdir()
    shutil.copy(planted / f"{before}.step", where / "before" / "block.step")
    shutil.copy(planted / f"{after}.step", where / "judged" / "block.step")
    approved = (planted / f"{before}.step").read_bytes()
    hashes = {"block.step": paths.content_hash("block.step", approved)}
    left = paths.geometry_hashes(where / "judged")
    regions = [tweaks.region(one, k + 1) for k, one in enumerate([region, *more])]
    return tweaks.compare(Box(where), where / "before", where / "judged", hashes, left, regions,
                          where / "kept")  # fmt: skip


@pytest.mark.bench
def test_in_the_image_the_widened_slot_holds_outside_its_region(
    planted: Path, tmp_path: Path
) -> None:
    # With a probe region far off it too, which reads empty, never as a fault.
    probe = "probe=-1010,-1010,-1010,-1000,-1000,-1000"
    outside = held_in(planted, tmp_path, "widened", "approved", SLOT, probe)
    assert outside.held, outside.refused()
    assert outside.seconds is not None and outside.seconds > 0
    [compared] = outside.compared.values()
    assert compared.changed_in() == ["slot"]
    slot, far = compared.read["regions"]
    assert (far["before_mm3"], far["after_mm3"], far["removed_mm3"]) == (0, 0, 0)
    assert not any(far["visible"].values())
    # The slot 2.3 mm wider, 8 long and 17 deep inside the block.
    assert slot["removed_mm3"] == pytest.approx(2.3 * 8 * 17, abs=1e-3)
    assert slot["added_mm3"] == pytest.approx(0, abs=1e-6)
    points = compared.read["points"]
    assert points["read_before"] > 100 and points["off_after"] == points["off_before"] == 0


@pytest.mark.bench
def test_in_the_image_a_hole_moved_outside_the_region_is_found_where_it_is(
    planted: Path, tmp_path: Path
) -> None:
    outside = held_in(planted, tmp_path, "moved")
    assert not outside.held
    said = "\n".join(outside.refused())
    # A hole 3 mm across moved 1 mm along y: the material it took where it went, and gave back
    # where it was, through the block's 20 mm.
    assert (
        "`block.step`: 58.870 mm³ the approved part had, and the tweak hasn't, outside the "
        "regions, within x 6.5 to 9.5, y 8.5 to 10.5, z 0 to 20"
    ) in said, said
    assert (
        "`block.step`: 58.870 mm³ the tweak has, and the approved part hadn't, outside the "
        "regions, within x 6.5 to 9.5, y 6.5 to 8.5, z 0 to 20"
    ) in said, said
    # Its faces and edges, moved, match none of the approved part's.
    assert "`block.step`: 3 of the approved part's faces outside the regions match none" in said
    assert "edges outside the regions match none of the tweak's, the first a circle edge" in said


#: The plate's region: round its first hole, at x 5, y 5.
HOLE = "hole=2,2,-1,8,8,4"


@pytest.mark.bench
def test_in_the_image_a_region_round_the_whole_part_leaves_nothing_outside_to_hold(
    planted: Path, tmp_path: Path
) -> None:
    """Every booleans' empty result reads as empty: nothing outside, nothing to match."""
    outside = held_in(planted, tmp_path, "moved", "approved", "all=-1,-1,-1,41,31,21")
    assert outside.held, outside.refused()
    [compared] = outside.compared.values()
    assert compared.read["outside"]["before_mm3"] == 0
    assert compared.read["faces"]["before"] == compared.read["edges"]["before"] == 0


@pytest.mark.bench
def test_in_the_image_a_plate_of_636_faces_with_one_hole_widened_holds(
    planted: Path, tmp_path: Path
) -> None:
    """Every face and edge outside the region is read, however many."""
    outside = held_in(planted, tmp_path, "plate-widened", "plate", HOLE)
    assert outside.held, outside.refused()
    [compared] = outside.compared.values()
    assert compared.read["faces"]["matched"] == compared.read["faces"]["before"] == 636
    assert compared.read["edges"]["unmatched_before"] == 0
    assert compared.read["points"]["read_before"] > 100_000
    # Its hole is seen from above and below, through the plate.
    [hole] = compared.read["regions"]
    assert hole["visible"] == {"top": True, "bottom": True, "front": False, "side": False,
                               "iso": True}  # fmt: skip


@pytest.mark.bench
def test_in_the_image_a_fillet_on_the_plate_s_boss_outside_the_region_is_refused(
    planted: Path, tmp_path: Path
) -> None:
    """A 0.3 mm fillet round the boss's top edge, on a part of 636 faces: its few tenths of a mm³
    and the faces it takes the place of."""
    outside = held_in(planted, tmp_path, "plate-filleted", "plate", HOLE)
    assert not outside.held
    said = "\n".join(outside.refused())
    assert "mm³ the approved part had, and the tweak hasn't, outside the regions" in said, said
    assert (
        "`block.step`: 2 of the approved part's faces outside the regions match none of the "
        "tweak's"
    ) in said, said
    assert "`block.step`: 3 of the tweak's faces outside the regions match none" in said, said


@pytest.mark.bench
def test_in_the_image_the_approved_block_built_another_way_holds(
    planted: Path, tmp_path: Path
) -> None:
    """Other bytes, the same geometry: compared, and held to arithmetic's noise."""
    assert paths.content_hash("a.step", (planted / "again.step").read_bytes()) != (
        paths.content_hash("a.step", (planted / "approved.step").read_bytes())
    )
    outside = held_in(planted, tmp_path, "again")
    assert outside.held, outside.refused()
    [compared] = outside.compared.values()
    assert compared.changed_in() == []
