"""Which files take the same space, on a flush frame (mqucifer/print-shop#421), with no image. A
flush pane where it sits isn't printed, as it prints as its laid file, so it isn't read for the
same space; and a laid file lies at its pane's place in the frame, by design, so a flush frame's
group is read as its plates: each frame alone, and the laid files as their own plate. Files on one
plate are still read together. The parts are made up: a frame with two panes, each where it sits
and laid, each a plain file the box answers for, and the overlap helper's answers given by pair.
The helper itself is read with a stand-in for the CAD that loads each file."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from print_shop.bench import overlap as overlap_module
from print_shop.bench import progress
from print_shop.bench.pane_steps import MARK as STEPS_MARK
from print_shop.rounds import run as run_module
from print_shop.rounds import standing
from print_shop.rounds.box import Ran
from print_shop.rounds.needs import Need
from print_shop.rounds.run import Run, plates
from tests.rounds_fakes import Scripted, tool
from tests.test_flush_done import DONE, FIT, FLAT, Flush
from tests.test_flush_glass import ENTRY, _steps
from tests.test_holding import REQUEST, replies, settled

BLUE, BLUE_LAID = "pane_blue.step", "pane_blue-laid.step"
RED, RED_LAID = "pane_red.step", "pane_red-laid.step"
PART = ["frame.step", BLUE, RED, BLUE_LAID, RED_LAID]
GLASS = {**ENTRY, "panes": [BLUE, RED], "laid": {BLUE: BLUE_LAID, RED: RED_LAID}}
ON_BED = {"frame.step": "-z", BLUE_LAID: "-z", RED_LAID: "-z"}
RED_FIT = Need(
    "red_fit",
    "the red pane sits in its pocket",
    "chosen",
    "bench",
    command=f"clearance frame.step {RED}",
    verdicts=["CLEAR", "TOUCHING"],
    measures="fit",
)
RED_FLAT = Need(
    "red_flat", "the laid red pane prints flat", "chosen", "bench", command=f"info {RED_LAID}"
)
#: A second frame, built in its own flat coordinates, the same as the first's: a quarter of a
#: panel, each printed per quarter or per colour, never all at once where they're drawn.
GREEN, GREEN_LAID = "pane_green.step", "pane_green-laid.step"
QUARTERS = [*PART, "frame_b.step", GREEN, GREEN_LAID]
GLASS_B = {**ENTRY, "frame": "frame_b.step", "panes": [GREEN], "laid": {GREEN: GREEN_LAID}}
GREEN_FIT = Need(
    "green_fit",
    "the green pane sits in its pocket",
    "chosen",
    "bench",
    command=f"clearance frame_b.step {GREEN}",
    verdicts=["CLEAR", "TOUCHING"],
    measures="fit",
)
GREEN_FLAT = Need(
    "green_flat", "the laid green pane prints flat", "chosen", "bench", command=f"info {GREEN_LAID}"
)
#: Another printed part, a clip printed with the frame, `with` it in `glass`.
CLIP = "clip.step"
CLIP_FLAT = Need("clip_flat", "the clip prints flat", "chosen", "bench", command=f"info {CLIP}")
#: What the files share as built: each laid file lies at its pane's place in the frame, so it
#: shares its pane where it sits, and the frame's lip it rests on.
AS_BUILT = {
    ("frame.step", BLUE_LAID): 120.0,
    ("frame.step", RED_LAID): 120.0,
    (BLUE, BLUE_LAID): 380.0,
    (RED, RED_LAID): 380.0,
    ("frame.step", BLUE): 2.0,
}


class Shared(Flush):
    """`Flush`, with two panes, whose overlap helper answers each pair it's asked to read from
    `shares`, as the real one would, and keeps what it was given."""

    def __init__(self, work: Path, shares: dict[tuple[str, str], float], part: list[str]) -> None:
        super().__init__(work)
        self.shares, self.part = shares, part
        self.overlap_asked: list[tuple[list[str], list[list[str]] | None, int]] = []

    def helper(
        self, module: str, args: list[str], timeout: int = 120, where: Path | None = None
    ) -> Ran:
        if module == "pane_steps":
            self.helped.append(module)
            one = _steps((0, 0.8, 1.8), (0, 1.0, 1.8))
            each = {n: one[BLUE_LAID if standing.is_laid(n) else BLUE] for n in args}
            return Ran(0, STEPS_MARK + json.dumps(each), 0.1)
        if module != "overlap":
            return super().helper(module, args, timeout, where)
        self.helped.append(module)
        names = [a for a in args if not a.startswith(overlap_module.PLATES)]
        given = [
            a[len(overlap_module.PLATES) :] for a in args if a.startswith(overlap_module.PLATES)
        ]
        on = json.loads(given[0]) if given else None
        self.overlap_asked.append((names, on, timeout))
        pairs = [
            {"files": [a, b], "mesh_mm3": self.shares[(a, b)], "occt_mm3": self.shares[(a, b)]}
            for a, b in overlap_module.pairs_of(names, on)
            if (a, b) in self.shares
        ]
        said = {"files": {n: {} for n in names}, "pairs": pairs, "unread": {}, "unreached": []}
        return Ran(0, overlap_module.MARK + json.dumps(said), 0.1)

    def python(self, script: str, where: Path | None = None, timeout: int | None = None) -> Ran:
        for name in self.part:
            ((where or self.work) / name).write_text("x")
        return Ran(0, "ran\n", 0.1)


def two_pane_run(
    root: Path,
    shares: dict[tuple[str, str], float],
    quarters: bool = False,
    clip: bool = False,
    **done: Any,
) -> tuple[Run, Shared]:
    """The frame with two panes, with `quarters` a second frame in the same coordinates, and with
    `clip` a clip printed with the frame, its `with`."""
    part = [*(QUARTERS if quarters else PART), *([CLIP] if clip else [])]
    glass = [{**GLASS, "with": [CLIP]} if clip else GLASS, *([GLASS_B] if quarters else [])]
    on_bed = {**ON_BED, "frame_b.step": "-z", GREEN_LAID: "-z"} if quarters else ON_BED
    on_bed = {**on_bed, CLIP: "-z"} if clip else on_bed
    model = Scripted(
        [tool("done", part=part, glass=glass, on_bed=on_bed, **DONE, **done)],
        [tool("blocked", reason="Out of turns.")],
    )
    run = Run.start(root, "r", REQUEST, [], model, sleep=lambda _: None)
    for name in [*part, "make.py"]:
        (run.work / name).write_text("x")
    box = Shared(run.work, shares, part)
    run.box = box  # type: ignore[assignment]
    run.tools.box = box  # type: ignore[assignment]
    more: tuple[Need, ...] = (GREEN_FIT, GREEN_FLAT) if quarters else ()
    more += (CLIP_FLAT,) if clip else ()
    settled(run, FIT, FLAT, RED_FIT, RED_FLAT, *more)
    run.state.stage = "rounds"
    run._start_round()
    run.save()
    return run, box


def _done(run: Run) -> dict[str, Any]:
    (done,) = [r for r in replies(run) if r["name"] == "done"]
    return done


def test_a_flush_frame_with_no_groups_passes_the_same_space_check(tmp_path: Path) -> None:
    """The frame alone, the laid files on their own plate, the panes where they sit left out:
    what they share as built, by design, isn't read, and the run is met."""
    run, box = two_pane_run(tmp_path, AS_BUILT)
    assert run.drive().name == "met", _done(run)["reply"]
    ((names, on, timeout),) = box.overlap_asked
    assert names == ["frame.step", BLUE_LAID, RED_LAID], "no pane where it sits is read"
    assert on == [["frame.step"], [BLUE_LAID, RED_LAID]]
    assert timeout == 600 + 3 * run_module.OVERLAP_FILE_S + run_module.OVERLAP_PAIR_S
    kept = json.loads((run.folder / "rounds" / "001" / "standing.json").read_text())
    assert kept["clashes"] == []


def test_two_laid_files_overlapping_on_their_plate_are_refused(tmp_path: Path) -> None:
    """The laid files print together, so two that take the same space aren't met."""
    run, _ = two_pane_run(tmp_path, {**AS_BUILT, (BLUE_LAID, RED_LAID): 40.0})
    assert run.drive().name != "met"
    reply = _done(run)["reply"]
    assert (
        f"`{BLUE_LAID}` and `{RED_LAID}` share 40 mm³, 40 by OCCT, and the group `part` prints "
        "them together on one plate, `frame.step`'s laid panes: files printed together can't take "
        "the same space"
    ) in reply, reply
    assert "`frame.step` and" not in reply, "the frame is on a plate of its own"


def test_named_groups_are_read_as_named_each_by_its_plates(tmp_path: Path) -> None:
    """A group the run names is read as it names it, by its plates as a flush frame's group
    prints: a laid file named with its frame is on the laid plate, beside a laid file in no
    group, which prints with every group."""
    groups = [{"name": "blue", "files": ["frame.step", BLUE, BLUE_LAID]}]
    run, box = two_pane_run(tmp_path, AS_BUILT, groups=groups)
    assert run.drive().name == "met", _done(run)["reply"]
    ((_, on, _),) = box.overlap_asked
    assert on == [["frame.step"], [BLUE_LAID, RED_LAID]]


#: Two frames in one group, each in the same flat coordinates: the frames, and each one's laid
#: files with the other's, lie on one another as drawn.
STACKED = {
    **AS_BUILT,
    ("frame.step", "frame_b.step"): 2000.0,
    ("frame_b.step", GREEN_LAID): 120.0,
    ("frame.step", GREEN_LAID): 120.0,
    (BLUE_LAID, "frame_b.step"): 120.0,
    (BLUE_LAID, GREEN_LAID): 380.0,
    (RED_LAID, GREEN_LAID): 380.0,
    (GREEN, GREEN_LAID): 380.0,
}


def test_two_flush_frames_in_one_coordinates_are_read_each_with_its_own_laid_files(
    tmp_path: Path,
) -> None:
    """Quarters of a panel, each in its own flat coordinates, in one group: each frame alone and
    each one's laid files on a plate of their own, so what they'd share drawn at once isn't
    read (the operator, on mqucifer/print-shop#421)."""
    run, box = two_pane_run(tmp_path, STACKED, quarters=True)
    assert run.drive().name == "met", _done(run)["reply"]
    ((_, on, _),) = box.overlap_asked
    assert on == [["frame.step"], ["frame_b.step"], [BLUE_LAID, RED_LAID], [GREEN_LAID]]


def test_an_overlap_within_one_frames_laid_files_is_still_refused_beside_another_frame(
    tmp_path: Path,
) -> None:
    run, _ = two_pane_run(tmp_path, {**STACKED, (BLUE_LAID, RED_LAID): 40.0}, quarters=True)
    assert run.drive().name != "met"
    reply = _done(run)["reply"]
    assert f"`{BLUE_LAID}` and `{RED_LAID}` share 40 mm³" in reply, reply
    assert "on one plate, `frame.step`'s laid panes" in reply
    clashes = [line for line in reply.splitlines() if "can't take the same space" in line]
    assert len(clashes) == 1, clashes
    assert GREEN_LAID not in clashes[0] and "frame_b.step" not in clashes[0]


def test_another_printed_part_overlapping_the_flush_frame_is_refused(tmp_path: Path) -> None:
    """Only panes where they sit are left out, and laid files go on their own plates: any other
    printed file is read with the frame, as before (the operator, on mqucifer/print-shop#421)."""
    run, box = two_pane_run(tmp_path, {**AS_BUILT, ("frame.step", CLIP): 60.0}, clip=True)
    assert run.drive().name != "met"
    reply = _done(run)["reply"]
    assert (
        f"`frame.step` and `{CLIP}` share 60 mm³, 60 by OCCT, and the group `part` prints them "
        "together on one plate, the frame `frame.step`"
    ) in reply, reply
    ((_, on, _),) = box.overlap_asked
    assert on == [["frame.step", CLIP], [BLUE_LAID, RED_LAID]]


def test_a_part_outside_glass_is_read_against_every_frame_and_said_once(tmp_path: Path) -> None:
    """A printed file that's no frame's, pane or laid file goes on each frame's plate, so it's
    read against each frame and the other such files; a pair of them is said once."""
    for name in QUARTERS:
        (tmp_path / name).write_text("x")
    glass = standing.read([GLASS, GLASS_B], QUARTERS, tmp_path)
    assert isinstance(glass, list), glass
    part = [*QUARTERS, "jig.step", "peg.step"]
    plated = plates([{"name": "part", "about": "", "files": part}], part, glass)
    assert [p["files"] for p in plated] == [
        ["frame.step", "jig.step", "peg.step"],
        ["frame_b.step", "jig.step", "peg.step"],
        [BLUE_LAID, RED_LAID],
        [GREEN_LAID],
    ]
    said = {
        "files": {},
        "pairs": [
            {"files": ["frame_b.step", "jig.step"], "mesh_mm3": 9.0},
            {"files": ["jig.step", "peg.step"], "mesh_mm3": 4.0},
            {"files": ["frame.step", "frame_b.step"], "mesh_mm3": 2000.0},
        ],
    }
    clashes = run_module._clashes(plated, said)
    assert len(clashes) == 2, clashes
    assert clashes[0].startswith("`jig.step` and `peg.step` share 4 mm³")
    assert clashes[1].startswith("`frame_b.step` and `jig.step` share 9 mm³")


def _glass(tmp_path: Path) -> list[standing.Glass]:
    for name in PART:
        (tmp_path / name).write_text("x")
    found = standing.read([GLASS], PART, tmp_path)
    assert isinstance(found, list), found
    return found


def test_plates_follow_how_a_flush_frame_prints_and_a_flat_one_as_before(tmp_path: Path) -> None:
    glass = _glass(tmp_path)
    whole = [{"name": "part", "about": "", "files": list(PART)}]
    assert plates(whole, PART, glass) == [
        {"group": "part", "plate": "the frame `frame.step`", "files": ["frame.step"]},
        {"group": "part", "plate": "`frame.step`'s laid panes", "files": [BLUE_LAID, RED_LAID]},
    ]
    flat = [standing.Glass("frame.step", (BLUE, RED), 1.3, 0.25, 1.0)]
    part = ["frame.step", BLUE, RED]
    one = [{"name": "part", "about": "", "files": part}]
    assert plates(one, part, flat) == [{"group": "part", "plate": None, "files": part}]
    assert plates(whole, PART, []) == [{"group": "part", "plate": None, "files": PART}]


def test_the_helpers_limit_scales_with_its_pairs_to_the_hour() -> None:
    few = [{"group": "g", "plate": None, "files": ["a", "b"]}]
    assert run_module.overlap_seconds(600, few) == 600 + 2 * 5 + 2
    many = [{"group": "g", "plate": None, "files": [f"f{k}" for k in range(60)]}]
    assert run_module.overlap_seconds(600, many) == 3600


def test_pairs_are_read_only_on_one_plate_each_once() -> None:
    names = ["a", "b", "c", "d"]
    assert overlap_module.pairs_of(names, None) == [
        ("a", "b"), ("a", "c"), ("a", "d"), ("b", "c"), ("b", "d"), ("c", "d"),
    ]  # fmt: skip
    assert overlap_module.pairs_of(names, [["c", "a"], ["a", "c", "d"], ["b"]]) == [
        ("a", "c"), ("a", "d"), ("c", "d"),
    ]  # fmt: skip


def test_pairs_the_helper_didnt_reach_are_said_and_not_taken_as_clear() -> None:
    plated = [{"group": "part", "plate": "the laid panes", "files": [BLUE_LAID, RED_LAID]}]
    said = {"files": {}, "pairs": [], "unreached": [[RED_LAID, BLUE_LAID]], "limit_s": 612}
    (clash,) = run_module._clashes(plated, said)
    assert clash == (
        f"`{BLUE_LAID}` and `{RED_LAID}`, which the group `part` prints together on one plate, "
        "the laid panes, weren't read for the same space before the overlap helper's 612 s "
        "limit, so they aren't taken as clear"
    )


class _Part:
    """A file as `shapes.load` gives it, for the helper: a box, its mesh, no B-rep."""

    is_brep = False

    def __init__(self, low: list[float], high: list[float]) -> None:
        self.box = np.array([low, high], dtype=float)

    def bounds(self) -> Any:
        return self.box

    def manifold(self, fine: bool = False) -> _Part:
        return self

    def __xor__(self, other: _Part) -> Any:
        low, high = np.maximum(self.box[0], other.box[0]), np.minimum(self.box[1], other.box[1])
        volume = float(np.prod(np.clip(high - low, 0, None)))
        return types.SimpleNamespace(volume=lambda: volume)


@pytest.fixture
def boxes(monkeypatch: pytest.MonkeyPatch) -> dict[str, _Part]:
    """The helper's CAD, stood in for: each file a box by its name."""
    made = {
        "a.step": _Part([0, 0, 0], [10, 10, 10]),
        "b.step": _Part([5, 0, 0], [15, 10, 10]),
        "c.step": _Part([5, 5, 0], [12, 10, 10]),
    }
    shapes = types.ModuleType("print_shop.bench.shapes")
    shapes.NoAnswer = RuntimeError  # type: ignore[attr-defined]
    shapes.load = made.__getitem__  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "print_shop.bench.shapes", shapes)
    monkeypatch.delenv("BENCH_TIMEOUT", raising=False)
    return made


def _helper(capsys: pytest.CaptureFixture[str], *args: str) -> dict[str, Any]:
    overlap_module.main(list(args))
    (line,) = capsys.readouterr().out.splitlines()
    found: dict[str, Any] = json.loads(line.removeprefix(overlap_module.MARK))
    return found


def test_the_helper_reads_only_the_pairs_on_one_plate(
    boxes: dict[str, _Part], capsys: pytest.CaptureFixture[str]
) -> None:
    every = _helper(capsys, "a.step", "b.step", "c.step")
    assert [p["files"] for p in every["pairs"]] == [
        ["a.step", "b.step"], ["a.step", "c.step"], ["b.step", "c.step"],
    ]  # fmt: skip
    plated = _helper(
        capsys, "a.step", "b.step", "c.step", '--plates=[["a.step"], ["b.step", "c.step"]]'
    )
    assert [p["files"] for p in plated["pairs"]] == [["b.step", "c.step"]]
    assert plated["pairs"][0]["mesh_mm3"] == 350
    assert set(plated["files"]) == {"a.step", "b.step", "c.step"}, "every file's box, for the size"


def test_the_helper_stops_before_its_limit_naming_what_it_didnt_reach(
    boxes: dict[str, _Part], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Past its limit less its margin, it says the files it didn't load and the pairs it didn't
    read, rather than being stopped saying nothing."""
    monkeypatch.setenv("BENCH_TIMEOUT", "100")
    clock = iter([0.0, 0.0, 0.0, 0.0, 95.0])
    monkeypatch.setattr(progress, "since", lambda: next(clock, 95.0))
    found = _helper(capsys, "a.step", "b.step", "c.step")
    assert found["unread"] == {}
    assert found["unreached"] == [["a.step", "c.step"], ["b.step", "c.step"]]
    assert [p["files"] for p in found["pairs"]] == [["a.step", "b.step"]]
    assert found["limit_s"] == 100 and found["read_pairs"] == 1
    monkeypatch.setattr(progress, "since", lambda: 95.0)
    late = _helper(capsys, "a.step", "b.step")
    assert late["unread"] == {
        n: "not reached before the helper's limit" for n in ("a.step", "b.step")
    }


def test_dones_refusals_show_the_flush_form_with_its_groups(tmp_path: Path) -> None:
    """Each refusal on the way shows `groups` in the flush form (mqucifer/print-shop#421)."""
    from tests.test_flush_done import ON_BED as ONE_ON_BED
    from tests.test_flush_done import flush_run

    run, _ = flush_run(
        tmp_path,
        tool("done", part=["frame.step", BLUE, BLUE_LAID], on_bed=ONE_ON_BED, **DONE),
        tool("done", part=["frame.step", BLUE_LAID], glass=[ENTRY], on_bed=ONE_ON_BED, **DONE),
    )
    run.drive()
    told = [r for r in replies(run) if r["name"] == "done"]
    assert [t["why"] for t in told] == ["no_glass", "not_glass"]
    for one in told:
        assert '"groups": [{"name": "flush", "files": ["frame.step", "pane.step", ' in one["reply"]
        assert "a pane where it sits isn't, as it isn't printed" in one["reply"]
