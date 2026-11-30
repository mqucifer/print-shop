"""A flush frame through `done` (mqucifer/print-shop#395), with no image: its seated pane files
are of the part and checked as they are, but print from their laid files, so `on_bed` gives a side
for each laid file and none for a seated one. Each refusal on the way shows the whole flush form,
a malformed `glass` is refused for every fault in it at once, and before the bench runs. The parts
are made up: a frame, a pane where it sits in it and the same pane laid for the bed, each a plain
file the box answers for."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from print_shop.bench import overlap as overlap_module
from print_shop.bench.pane_steps import MARK as STEPS_MARK
from print_shop.rounds import standing, toolsets
from print_shop.rounds.box import Ran
from print_shop.rounds.needs import Need
from print_shop.rounds.run import Run
from print_shop.rounds.tools import specs
from tests.rounds_fakes import Scripted, laid, tool
from tests.test_flush_glass import ENTRY, PART, _steps
from tests.test_holding import REQUEST, Answers, replies, settled

DONE = {"script": "make.py", "fix_shape": "first", "closing": "Here."}
SEATED, LAID_FILE = "pane_blue.step", "pane_blue-laid.step"
#: A side for the frame and the laid file, none for the pane where it sits.
ON_BED = {"frame.step": "-z", LAID_FILE: "-z"}
#: A need that reads the seated pane: its play in the frame, where it sits.
FIT = Need(
    "fit",
    "the pane sits in its pocket",
    "chosen",
    "bench",
    command=f"clearance frame.step {SEATED}",
    verdicts=["CLEAR", "TOUCHING"],
    measures="fit",
)
#: And one on the laid file, so every file of the part is read by a need.
FLAT = Need("flat", "the laid pane prints flat", "chosen", "bench", command=f"info {LAID_FILE}")
#: What every refusal on the way shows of the flush form, whole and in one place.
WHOLE = (
    '"part": ["frame.step", "pane.step", "pane-laid.step"], "glass": [{"frame": "frame.step", '
    '"panes": ["pane.step"], "laid": {"pane.step": "pane-laid.step"}, "pocket_z": 1.3, '
    '"clearance": 0.25, "pane_thickness": 1.0, "face_thickness": 0.8, "face_clearance": 0.25}], '
    '"on_bed": {"frame.step": "-z", "pane-laid.step": "-z"}'
)


class Flush(Answers):
    """A box that answers the bench, `clearance` as CLEAR, reads the flush panes' steps as
    `pieces build --flush` writes them, and lays each file on the bed. It keeps every call."""

    def __init__(self, work: Path) -> None:
        super().__init__(work)
        self.helped: list[str] = []

    def bench(self, args: list[str], where: Path | None = None, timeout: int | None = None) -> Ran:
        if "clearance" not in args:
            return super().bench(args, where, timeout)
        self.answers.insert(0, "CLEAR")
        done = super().bench(args, where, timeout)
        return Ran(0, done.output, done.seconds)

    def helper(
        self, module: str, args: list[str], timeout: int = 120, where: Path | None = None
    ) -> Ran:
        self.helped.append(module)
        if module == "pane_steps":
            return Ran(0, STEPS_MARK + json.dumps(_steps((0, 0.8, 1.8), (0, 1.0, 1.8))), 0.1)
        if module == "overlap":
            said = {"files": {name: {} for name in args}, "pairs": [], "unread": {}}
            return Ran(0, overlap_module.MARK + json.dumps(said), 0.1)
        if module == "refine":
            return laid(args, where)
        return super().helper(module, args, timeout, where)

    def python(self, script: str, where: Path | None = None, timeout: int | None = None) -> Ran:
        for name in PART:
            ((where or self.work) / name).write_text("x")
        return Ran(0, "ran\n", 0.1)


def flush_run(root: Path, *turns: Any, rounds: bool = True) -> tuple[Run, Flush]:
    model = Scripted(
        *[t if isinstance(t, list) else [t] for t in turns],
        [tool("blocked", reason="Out of turns.")],
    )
    run = Run.start(root, "r", REQUEST, [], model, sleep=lambda _: None)
    for name in [*PART, "make.py"]:
        (run.work / name).write_text("x")
    box = Flush(run.work)
    run.box = box  # type: ignore[assignment]
    run.tools.box = box  # type: ignore[assignment]
    settled(run, FIT, FLAT)
    if rounds:
        run.state.stage = "rounds"
        run._start_round()
        run.save()
    return run, box


def test_a_flush_frame_goes_through_done_with_sides_for_its_laid_files_only(
    tmp_path: Path,
) -> None:
    """The planted frame, its seated pane read by a need and named in no side, is met: the
    seated pane is checked where it sits, and its print reading is its laid file's."""
    run, box = flush_run(tmp_path, tool("done", part=PART, glass=[ENTRY], on_bed=ON_BED, **DONE))
    assert run.drive().name == "met"
    (done,) = [r for r in replies(run) if r["name"] == "done"]
    assert done["outcome"] == "ok", done["reply"]
    reply = done["reply"]
    assert "- fit, met: CLEAR" in reply, "the need on the seated pane stands, and is read"
    assert f"- {SEATED}, ok: OK: ok on" in reply and "thin pane_blue.step" in reply
    assert f"--raised-faces {SEATED}" in reply, "the frame's `capture` reads it where it sits"
    assert f"- {SEATED}, ok: a flush pane, read as it prints, from its laid file `{LAID_FILE}`" in (
        reply
    )
    assert f"{LAID_FILE}, ok: lying on its -z side, as `done`'s `on_bed` names it" in reply
    assert run.state.part == PART
    assert box.helped.count("pane_steps") == 1, "its thicknesses held to its files once"


def test_the_flush_form_refusals_lead_to_one_form_and_go_round_no_more(tmp_path: Path) -> None:
    """The three refusals a design run went round between, each now showing the whole form,
    and the form they show is met."""
    flat = {k: v for k, v in ENTRY.items() if k not in standing.FLUSH_KEYS}
    run, _ = flush_run(
        tmp_path,
        # No `glass`: refused for it before any side is asked for.
        tool("done", part=PART, on_bed=ON_BED, **DONE),
        # The seated pane taken out of `part`, as a side was asked for it.
        tool("done", part=["frame.step", LAID_FILE], glass=[ENTRY], on_bed=ON_BED, **DONE),
        # The laid file declared as the pane, and the seated one gone from `glass` too.
        tool(
            "done",
            part=["frame.step", LAID_FILE],
            glass=[{**flat, "panes": [LAID_FILE]}],
            on_bed=ON_BED,
            **DONE,
        ),
        # Back as it should be, with no side for the laid file.
        tool("done", part=PART, glass=[ENTRY], on_bed={"frame.step": "-z"}, **DONE),
        tool("done", part=PART, glass=[ENTRY], on_bed=ON_BED, **DONE),
    )
    assert run.drive().name == "met"
    told = [r for r in replies(run) if r["name"] == "done"]
    assert [t["why"] for t in told[:4]] == ["no_glass", "not_glass", "need_off_part", "no_bed_side"]
    assert told[4]["outcome"] == "ok", told[4]["reply"]
    for one in told[:4]:
        assert WHOLE in one["reply"], (one["why"], one["reply"])
        assert "needs on it too, but prints as its laid file, which `on_bed` names" in one["reply"]
    assert (
        f"`{SEATED}` isn't in `part`: a flush pane's file where it sits stays in `part`, read as "
        f"it sits, and prints as its laid file `{LAID_FILE}`"
    ) in told[1]["reply"]
    assert (
        f"- `fit` reads `{SEATED}`, in `clearance frame.step {SEATED}`, which isn't in `part` or "
        f"`references/`: it's a flush pane where it sits, which stays in `part` and is read as "
        f"it sits, and prints as its laid file `{LAID_FILE}`, so the need stands."
    ) in told[2]["reply"]
    side = told[3]["reply"]
    assert f"`on_bed` names no side for `{LAID_FILE}`" in side
    assert f"- `{SEATED}`: prints as `{LAID_FILE}`, so it needs no side of its own." in side
    assert f"no side for `{SEATED}`" not in side and f"`{SEATED}`, " not in side


def test_a_malformed_flush_glass_is_refused_for_every_fault_at_once_before_the_bench(
    tmp_path: Path,
) -> None:
    """Two panes, one with no laid file, a laid file left out of `part`, no `face_thickness` and a
    key `glass` doesn't take: each is named in one refusal, and nothing runs on the bench."""
    two = {
        **ENTRY,
        "panes": [SEATED, "pane_red.step"],
        "laid": {SEATED: LAID_FILE},
        "face_thickness": None,
        "colour": "blue",
    }
    entry = {k: v for k, v in two.items() if v is not None}
    part = ["frame.step", SEATED, "pane_red.step"]
    run, box = flush_run(
        tmp_path, tool("done", part=part, glass=[entry], on_bed={"frame.step": "-z"}, **DONE)
    )
    (run.work / "pane_red.step").write_text("x")
    run.drive()
    (refused,) = [r for r in replies(run) if r["name"] == "done"]
    assert refused["why"] == "not_glass"
    reply = refused["reply"]
    assert reply.startswith("`glass` isn't taken, for each of these at once:\n- "), reply
    for fault in (
        "`frame.step` gives `colour`, which `glass` doesn't take",
        "`laid` names no file to print `pane_red.step` from",
        "(`pieces build --flush` writes `pane_red-laid.step`)",
        "`frame.step` is declared flush, and `face_thickness` isn't its raised face's thickness",
        f"`{LAID_FILE}`, the laid file `{SEATED}` prints from, isn't in `part`",
    ):
        assert fault in reply, fault
    assert WHOLE in reply and standing.SHAPE in reply
    assert box.asked == [] and box.helped == [], "the script, the bench and the steps never ran"
    assert not (run.folder / "rounds" / "001" / "judged").exists()


def test_every_frames_faults_are_said_in_one_refusal(tmp_path: Path) -> None:
    for name in PART:
        (tmp_path / name).write_text("x")
    found = standing.read([{"panes": [SEATED]}, {**ENTRY, "clearance": 0}], PART, tmp_path)
    assert isinstance(found, str), found
    assert "- entry 1 names no `frame`, its frame's file\n" in found
    assert "- `entry 1`: `pocket_z`, `clearance`, `pane_thickness` is a number in mm" in found
    assert "`entry 1` in `glass`" not in found, "a frame that isn't named isn't a file"
    assert "- `frame.step`: `clearance` is a number in mm" in found
    assert f"- `{SEATED}` is named twice in `glass`" in found
    left = standing.read([{**ENTRY, "laid": {}}], PART, tmp_path)
    assert isinstance(left, str)
    assert (
        f"`glass` leaves out `{LAID_FILE}`: every file of `part` is a frame, a pane, a laid file "
        f"or `with`, so `light`, `capture` and `pause` read every pane; `{LAID_FILE}` is named as "
        "a flush pane's laid file, which goes in its frame's `laid`, by the pane where it sits"
    ) in left
    assert isinstance(standing.read([ENTRY], PART, tmp_path), list), "and the right one is taken"


def test_an_asks_glass_is_read_before_its_sheet_is_drawn(tmp_path: Path) -> None:
    """At `ask`, a malformed `glass` is refused before `render` draws the sheet or the steps are
    read, every fault at once; the laid file goes in the variant's `files` too."""
    seated_only = [{"name": "A", "files": ["frame.step", SEATED]}]
    run, box = flush_run(
        tmp_path,
        tool("ask", question="Does it read right?", variants=seated_only, glass=[ENTRY]),
        tool(
            "ask",
            question="Does it read right?",
            variants=[{"name": "A", "files": PART}],
            glass=[{**ENTRY, "face_thickness": 0, "laid": {}}],
        ),
        tool("ask", question="Does it read right?", variants=[{"name": "A", "files": PART}],
             glass=[ENTRY]),
        rounds=False,
    )  # fmt: skip
    run.drive()
    told = [r for r in replies(run) if r["name"] == "ask"]
    assert [t["why"] for t in told[:2]] == ["not_glass", "not_glass"]
    assert f"`{LAID_FILE}`, the laid file `{SEATED}` prints from, isn't in `part`" in told[0][
        "reply"
    ]
    both = told[1]["reply"]
    assert "`laid` names no file to print `pane_blue.step` from" in both
    assert "`face_thickness` isn't its raised face's thickness" in both
    assert all(WHOLE in t["reply"] for t in told[:2])
    assert told[2]["outcome"] == "ok", told[2]["reply"]
    renders = [args for args in box.asked if "render" in args]
    assert len(renders) == 1, "only the third ask drew a sheet"
    assert box.helped[0] == "pane_steps", "its steps read before anything else of the third"


def test_asks_help_shows_the_flush_form_whole_beside_the_plain_one() -> None:
    """Once in the tool list, which is held to its size (`test_tool_forms.py`): `ask`'s `glass`
    says both forms, and `done`'s points to it; `done`'s refusals carry the form."""
    said = {
        s["function"]["name"]: s["function"]["parameters"]["properties"].get("glass")
        for s in specs(toolsets.STAINED_GLASS)
    }
    ask = said["ask"]["description"]
    assert WHOLE in ask and "A variant's `files` hold both" in ask, ask
    assert '[{"frame": "frame.step", "panes": ["pane_1.step"], "with": []' in ask, "the plain"
    assert said["done"]["description"] == "Required: as `ask`'s, with every file of `part`."
