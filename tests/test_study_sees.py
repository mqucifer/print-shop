"""What a settings study's model sees of the part and measures on it (mqucifer/print-shop#478): a
cut through each limiting place, sent as an image where the model takes images, and a `measure`
tool for the section, the nearest corner and the skin's depth.

Every part here is made up: the bar of `test_slice_regions.py`, 80 x 20 x 10 mm, placed in its
assembly at (100, 0, 0) turned 90 degrees about z. Every model is scripted (`Model`), every slice
and `load` reply a fake, every picture a few bytes written by a fake renderer, and every
`measure` reply a planted record of the bench's shape: nothing reaches LiteLLM, Orca, the bench,
a printer or a ledger. The bench's own `measure` and `render --mark` are read in
`test_measure_cae.py` and `test_cut_plane.py`.
"""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from print_shop.bench.job import BenchJob, JobResult
from print_shop.bench.printed import Cylinder, Region, Settings
from print_shop.ingest.orientation import AXIS_ALIGNED, read_part
from print_shop.study import sees
from print_shop.study.candidate import DEFAULTS, Candidate, Shaper
from print_shop.study.loop import _MEASURE, StudyLoop, StudyPart, run
from print_shop.study.reading import Case, Sliced
from print_shop.study.sees import (
    SHOWN_BEFORE,
    BenchMeasure,
    BenchRender,
    Picture,
    Place,
    cut_for,
    measured_said,
    merged,
    toward,
)
from print_shop.study.solid import skin_mm
from tests.test_settings_study import OWN, PETG, WAIT, Model, fake_slicing
from tests.test_slice_regions import _assembly, bar

Point = tuple[float, float, float]

CASES = (Case("standing", ("--weight", "20", "--at", "75,10,10")),
         Case("lifted", ("--lift", "post", "--toward", "+x")))
#: Each case's worst place, in the bar's own axes: its underside near its end, and its top over
#: the hole, 40 mm apart.
STANDING_AT: Point = (70.0, 10.0, 0.0)
LIFTED_AT: Point = (25.0, 10.0, 10.0)
#: A PNG's first bytes: what the fake renderer writes, and what the model is sent.
PNG = b"\x89PNG\r\n\x1a\n" + b"made up"


def _placed(part: StudyPart, point: Point) -> list[float]:
    """A point of the bar's own axes, in the assembly's, as `load` replies."""
    assembly = part.shaper.assembly
    assert assembly is not None
    placed = assembly.part("bar")
    return [round(float(v), 3) for v in placed.matrix() @ np.asarray(point)
            + np.asarray(placed.at, dtype=float)]


def _loading(part: StudyPart) -> Any:
    """`load`, made up: under `standing` the skin pulled across its layers at the underside's
    end, under `lifted` stretched at the top over the hole, each less with more walls."""

    def loading(candidate: Candidate, sliced: Sliced, case: Case, out: Path) -> dict[str, Any]:
        walls = sliced.settings.walls or 1
        bar: dict[str, Any] = {"printed": True}
        if case.name == "standing":
            bar.update(across_layers_pct=1.6 / walls, across_limit_pct=1.0,
                       across_at=_placed(part, STANDING_AT))
        else:
            bar.update(stretch_pct=2.4 / walls, stretch_limit_pct=2.0, stretch_is="pull",
                       stretch_at=_placed(part, LIFTED_AT), stretch_from_layers_deg=5.0)
        return {"verdict": "OK", "why": "made up", "numbers": {"parts": {"bar": bar}}}

    return loading


class Drawing:
    """The renderer, made up: each place's picture a few bytes, and what it was asked."""

    def __init__(self, fails: bool = False) -> None:
        self.asked: list[tuple[str, list[Place], Path]] = []
        self.fails = fails

    def __call__(self, candidate: Candidate, places: list[Place], out: Path) -> list[Picture]:
        self.asked.append((candidate.name, list(places), out))
        if self.fails:
            raise RuntimeError("made up: no image to render with")
        out.mkdir(parents=True, exist_ok=True)
        found = []
        for k, place in enumerate(places):
            path = out / f"cut-{k + 1}.png"
            path.write_bytes(PNG)
            found.append(Picture(place, f"at={place.at}", f"a cut through {place.at}", path))
        return found


#: `measure`'s record, planted: a section 4 mm through, a sharp inside corner 1.41 mm off,
#: 1.5 mm under the bottom face.
PLANTED: dict[str, Any] = {"verdict": "OK", "why": "1 point(s) measured", "numbers": {
    "points": [{
        "asked": [70.0, 10.0, 0.4], "at": [70.0, 10.0, 0.4], "moved_mm": 0.0,
        "section_mm": 4.0, "section_capped": False, "section_normal": [0.0, 1.0, 0.0],
        "depth_mm": 1.5, "face": "bottom",
        "nearest": [{"what": "a sharp inside corner, its faces turning 90°", "kind": "edge",
                     "concave": True, "turn_deg": 90.0, "radius_mm": 0.0,
                     "distance_mm": 1.414, "nearest_at": [71.0, 10.0, 1.4],
                     "corner_rule": True},
                    {"what": "an outside edge rounded at 3 mm radius, turning 90°",
                     "kind": "rounded", "concave": False, "turn_deg": 90.0, "radius_mm": 3.0,
                     "distance_mm": 6.2, "nearest_at": [76.0, 10.0, 1.0],
                     "corner_rule": False}]}]}}


class Measuring:
    """`measure`, made up: the planted record, and what it was asked."""

    def __init__(self) -> None:
        self.asked: list[tuple[list[Point], Path]] = []

    def __call__(self, points: list[Point], out: Path) -> dict[str, Any]:
        self.asked.append((list(points), out))
        return PLANTED


@pytest.fixture
def part(tmp_path: Path) -> StudyPart:
    stl = bar(tmp_path)
    shaper = Shaper(read_part(stl), tmp_path / "meshes", None, _assembly(tmp_path), "bar")
    found = StudyPart(
        name="bar", stl=stl, turn=AXIS_ALIGNED[0], cases=CASES, shaper=shaper,
        slicing=fake_slicing([]), loading=lambda *a: {}, defaults=OWN, material=PETG,
        workdir=tmp_path / "study", filament="PETG")
    found.loading = _loading(found)
    return found


THREE_WALLS = ("read", {"reason": "more walls", "walls": 3})
FOUR_WALLS = ("read", {"reason": "more again", "walls": 4})


def _images(message: dict[str, Any]) -> list[str]:
    content = message.get("content")
    if not isinstance(content, list):
        return []
    return [p["image_url"]["url"] for p in content if p.get("type") == "image_url"]


def _texts(message: dict[str, Any]) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    return "\n".join(p["text"] for p in content or () if p.get("type") == "text")


# --------------------------------------------------------------------------
# A picture of each limiting place
# --------------------------------------------------------------------------


def test_a_picture_is_attached_per_limiting_place_before_the_first_turn(part: StudyPart) -> None:
    """The defaults' worst under each case, each a place of its own 45 mm apart, drawn in the
    part's own axes with its case's load's way turned back as the assembly places the bar, and
    sent as an image, one per place, before the model's first turn."""
    drawing = Drawing()
    part.picturing = drawing
    model = Model([THREE_WALLS, WAIT], [FOUR_WALLS, WAIT],
                  [("recommend", {"recommended": "c1", "reason": "the lightest pass"})])
    result = run(StudyLoop(strategy=None, chat=model), part)
    assert result.ended == "recommended"
    name, places, out = drawing.asked[0]
    assert name == DEFAULTS and out == part.workdir / DEFAULTS / "pictures"
    assert [p.at for p in places] == [pytest.approx(STANDING_AT), pytest.approx(LIFTED_AT)]
    # Down in the assembly is down in the bar's own axes too; the lifted case's +x is the
    # bar's -y, as it's turned 90 degrees about z.
    assert places[0].way == pytest.approx((0.0, 0.0, -1.0))
    assert places[1].way == pytest.approx((0.0, -1.0, 0.0))
    assert "under standing" in places[0].said and "pulled across its layers" in places[0].said
    first = model.shown[0]
    (sent,) = [m for m in first if _images(m)]
    assert sent["role"] == "user" and first.index(sent) == 2, "after the defaults, in order"
    images = _images(sent)
    assert len(images) == 2, "one per limiting place"
    assert images[0] == "data:image/png;base64," + base64.b64encode(PNG).decode()
    assert "a cut through" in _texts(sent) and "before you propose a region" in _texts(sent)
    assert "look at it before you propose a region there" in first[0]["content"]
    shown = [c for c in result.calls if c.tool == "(pictures)"]
    assert shown[0].arguments["of"] == [DEFAULTS] and shown[0].result.startswith("2 of 2")


def test_each_candidate_s_places_come_as_it_lands_and_replace_those_before(
    part: StudyPart,
) -> None:
    """c1 lands at `wait`: its places are drawn after the turn's replies, as a message of their
    own, since a tool's reply can't carry an image; the defaults' are replaced by a note, so
    only the latest pictures are held."""
    drawing = Drawing()
    part.picturing = drawing
    model = Model([THREE_WALLS, WAIT], [FOUR_WALLS, WAIT],
                  [("recommend", {"recommended": "c1", "reason": "the lightest pass"})])
    run(StudyLoop(strategy=None, chat=model), part)
    assert [a[0] for a in drawing.asked] == [DEFAULTS, "c1", "c2"]
    second = model.shown[1]
    assert second[-1]["role"] == "user" and len(_images(second[-1])) == 2
    assert "of c1" in _texts(second[-1])
    assert second[-2]["role"] == "tool", "the replies first, then the pictures"
    assert second[2]["content"] == SHOWN_BEFORE, "the defaults' pictures replaced by a note"
    assert sum(len(_images(m)) for m in second) == 2


def test_where_the_model_takes_no_images_none_is_sent_and_the_text_says_so(
    part: StudyPart,
) -> None:
    drawing = Drawing()
    part.picturing = drawing
    model = Model([THREE_WALLS, WAIT], [FOUR_WALLS, WAIT],
                  [("recommend", {"recommended": "c1", "reason": "the lightest pass"})])
    result = run(StudyLoop(strategy=None, chat=model, sees=False), part)
    assert result.ended == "recommended" and drawing.asked == []
    assert not any(_images(m) for shown in model.shown for m in shown)
    assert "No picture of the part is sent: the model here takes no images." in \
        model.shown[0][1]["content"]
    assert "look at it" not in model.shown[0][0]["content"]


def test_with_nothing_to_draw_with_the_study_runs_as_before(part: StudyPart) -> None:
    model = Model([THREE_WALLS, WAIT], [FOUR_WALLS, WAIT],
                  [("recommend", {"recommended": "c1", "reason": "the lightest pass"})])
    result = run(StudyLoop(strategy=None, chat=model), part)
    assert result.ended == "recommended"
    assert not any(_images(m) for shown in model.shown for m in shown)
    assert "picture" not in model.shown[0][1]["content"]
    assert not any(c.tool == "(pictures)" for c in result.calls)


def test_a_picture_that_cant_be_drawn_is_said_never_ending_the_study(part: StudyPart) -> None:
    part.picturing = Drawing(fails=True)
    model = Model([THREE_WALLS, WAIT], [FOUR_WALLS, WAIT],
                  [("recommend", {"recommended": "c1", "reason": "the lightest pass"})])
    result = run(StudyLoop(strategy=None, chat=model), part)
    assert result.ended == "recommended"
    said = next(m for m in model.shown[0] if isinstance(m.get("content"), list))
    assert "Not drawn" in _texts(said) and "no image to render with" in _texts(said)
    assert not _images(said)


# --------------------------------------------------------------------------
# `measure`
# --------------------------------------------------------------------------


def test_measure_returns_the_planted_section_and_corner(part: StudyPart) -> None:
    """The model measures the underside's end before proposing a region there: the planted
    section, 4 mm; the sharp inside corner 1.41 mm off, which the corner rule reads; and 1.5 mm
    under the bottom face, past the defaults' 3 bottom shells, so in the core. Asked again, it's
    given as measured, not measured again."""
    measuring = Measuring()
    part.measuring = measuring
    point = [70.0, 10.0, 0.4]
    model = Model([("measure", {"points": [point]})], [("measure", {"points": [point]})],
                  [THREE_WALLS, WAIT], [FOUR_WALLS, WAIT],
                  [("recommend", {"recommended": "c1", "reason": "the lightest pass"})])
    result = run(StudyLoop(strategy=None, chat=model), part)
    assert result.ended == "recommended"
    ((asked, out),) = measuring.asked
    assert asked == [tuple(point)] and out == part.workdir / "measure" / "1"
    first, again = [c for c in result.calls if c.tool == "measure"]
    assert "the part's section through it 4.00 mm, its shortest chord" in first.result
    assert "a sharp inside corner, its faces turning 90°, 1.41 mm off" in first.result
    assert "which the corner rule reads" in first.result
    assert "an outside edge rounded at 3 mm radius" in first.result
    bottom = skin_mm(OWN, "bottom")
    assert f"1.50 mm under its nearest face, a bottom: in the core, {1.5 - bottom:.2f} mm" \
        in first.result
    assert again.result == "measured before:\n" + first.result
    assert _MEASURE.strip() in model.shown[0][0]["content"]


def test_measure_is_offered_only_where_the_part_can_be_measured(part: StudyPart) -> None:
    offered: list[list[str]] = []

    def chat(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        offered.append([t["function"]["name"] for t in tools])
        raise RuntimeError("made up")

    run(StudyLoop(strategy=None, chat=chat), part)
    part.measuring = Measuring()
    run(StudyLoop(strategy=None, chat=chat), part)
    assert "measure" not in offered[0] and "measure" in offered[1]


@pytest.mark.parametrize("points, says", [
    ([], "a list of points"),
    ([[1, 2]], "a point is [x, y, z]"),
    ([[0, 0, 0]] * 5, "4 points at the most"),
])
def test_measure_refuses_points_not_of_its_shape(part: StudyPart, points: Any,
                                                 says: str) -> None:
    part.measuring = Measuring()
    model = Model([("measure", {"points": points})], [THREE_WALLS, WAIT], [FOUR_WALLS, WAIT],
                  [("recommend", {"recommended": "c1", "reason": "the lightest pass"})])
    result = run(StudyLoop(strategy=None, chat=model), part)
    refused = next(c for c in result.calls if c.tool == "measure")
    assert refused.result.startswith("refused:") and says in refused.result


def test_a_reply_with_no_points_or_whose_reads_disagree_says_so() -> None:
    none = measured_said({"verdict": "NO ANSWER", "why": "no file"}, OWN)
    assert none == "measure couldn't: NO ANSWER, no file"
    disagree = measured_said({**PLANTED, "verdict": "DISAGREE", "why": "made up"}, OWN)
    assert disagree.startswith("The bench's two ways of reading it disagree (DISAGREE)")
    moved = {"verdict": "OK", "numbers": {"points": [{
        **PLANTED["numbers"]["points"][0], "asked": [70, 10, -0.3], "moved_mm": 0.31,
        "section_capped": True, "section_mm": 50.0, "depth_mm": 0.2, "face": "side",
        "nearest": []}]}}
    said = measured_said(moved, OWN)
    assert "asked at (70, 10, -0.3), 0.31 mm off the part: measured on it" in said
    assert "at least 50.0 mm" in said and "in the skin" in said


# --------------------------------------------------------------------------
# The cut, and the bench's commands as the study asks them
# --------------------------------------------------------------------------


def test_the_cut_holds_the_load_s_way_and_shows_the_part_s_profile() -> None:
    """Down, on a part long in x: the plane holds x and z, square to y, its right +x and its up
    +z, so the load points down the picture; a hair off the place, so it never lies on a face."""
    place = Place((70.0, 10.0, 0.0), (0.0, 0.0, -1.0), "made up", 1.0)
    cut = cut_for(place, np.array([80.0, 20.0, 10.0]))
    assert list(cut.normal) == [0.0, -1.0, 0.0]
    assert list(cut.right) == [1.0, 0.0, 0.0] and list(cut.up) == [0.0, 0.0, 1.0]
    assert cut.text == "at=70,9.95,0,normal=0,-1,0,up=0,0,1,u=-20:20,v=-20:20"
    # Pulled along x: the plane holds x and the shorter of y and z's other, z.
    pulled = cut_for(Place((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), "", 1.0),
                     np.array([80.0, 20.0, 10.0]))
    assert abs(pulled.normal[2]) == 1.0 and list(pulled.up) == [-1.0, 0.0, 0.0]
    # No way: square to its shortest axis.
    flat = cut_for(Place((0.0, 0.0, 0.0), None, "", 1.0), np.array([80.0, 20.0, 10.0]))
    assert abs(flat.normal[2]) == 1.0


def test_a_case_s_load_pulls_down_unless_its_words_say_otherwise() -> None:
    assert list(toward(("--weight", "20", "--at", "1,2,3"))) == [0, 0, -1]
    assert list(toward(("--lift", "post", "--toward", "+x"))) == [1, 0, 0]
    assert list(toward(("--lift", "post", "--toward=y"))) == [0, 1, 0]


def test_places_within_a_place_s_reach_are_one_the_most_loaded_first() -> None:
    found = merged([Place((0.0, 0.0, 0.0), None, "a", 0.5), Place((4.0, 0.0, 0.0), None, "b", 0.9),
                    Place((40.0, 0.0, 0.0), None, "c", 0.7)])
    assert [p.said for p in found] == ["b", "c"]


def _saving(record: dict[str, Any], files: dict[str, bytes] | None = None) -> Any:
    """A runner, made up: the job's record saved in its folder, its files written, and the job."""
    ran: list[BenchJob] = []

    def runner(job: BenchJob) -> JobResult:
        ran.append(job)
        for name, body in (files or {}).items():
            (job.folder / name).parent.mkdir(parents=True, exist_ok=True)
            (job.folder / name).write_bytes(body)
        (job.folder / "bench-out").mkdir(exist_ok=True)
        (job.folder / "bench-out" / "x-1.json").write_text(json.dumps(record))
        return JobResult(0, "saved: bench-out/x-1.txt and .json\n", "")

    runner.ran = ran  # type: ignore[attr-defined]
    return runner


def test_bench_render_draws_each_place_with_its_way_and_the_candidate_s_regions(
    tmp_path: Path,
) -> None:
    """One `render` of the part and each region beside it, a cut and a mark for each place, each
    in its look; and its pictures, in the order of the cuts."""
    stl = bar(tmp_path / "part")
    files = ["pictures/part+region-1-cut-at-1.png", "pictures/part+region-1-cut-at-2.png"]
    runner = _saving({"verdict": "OK", "why": "made up", "files": [*files, "pictures/s.png"]},
                     {f: PNG for f in files})
    region = Region("ring", Cylinder((20.0, 10.0, 0.0), (0.0, 0.0, 1.0), 6.0, 10.0),
                    Settings(walls=4))
    candidate = Candidate("c1", Settings(walls=3), regions=(region,))
    places = [Place(STANDING_AT, (0.0, 0.0, -1.0), "c1's worst under standing", 1.1),
              Place(LIFTED_AT, None, "c1's worst under lifted", 0.9)]
    drawn = BenchRender(stl, runner)(candidate, places, tmp_path / "out")
    (job,) = runner.ran
    words = list(job.args)
    assert words[:4] == ["render", "part.stl", "region-1.stl", "--views"]
    assert words.count("--cut") == 2 and "--mark" in words
    marks = [words[k + 1] for k, w in enumerate(words) if w == "--mark"]
    assert marks == ["70,10,0,0,0,-1", "25,10,10"]
    assert "region-1.stl=orange:region ring" in words and "part.stl=grey:the part" in words
    assert job.files == ("part.stl", "region-1.stl")
    assert [p.path for p in drawn] == [tmp_path / "out" / f for f in files]
    assert "region ring outlined in orange" in drawn[0].said and "ringed in red" in drawn[0].said
    assert words[words.index("--outline") + 1] == "region-1.stl"
    assert "no load's way drawn" in drawn[1].said
    # The ring's mesh is the cylinder: 6 mm round (20, 10), 10 mm up from z 0.
    import trimesh

    ring = trimesh.load(tmp_path / "out" / "region-1.stl", force="mesh")
    assert ring.bounds[0] == pytest.approx([14, 4, 0], abs=0.1)
    assert ring.bounds[1] == pytest.approx([26, 16, 10], abs=0.1)


def test_a_render_that_fails_is_said_for_each_place(tmp_path: Path) -> None:
    stl = bar(tmp_path / "part")
    runner = _saving({"verdict": "NO ANSWER", "why": "made up: on a face"})
    places = [Place(STANDING_AT, None, "a", 1.0), Place(LIFTED_AT, None, "b", 0.9)]
    drawn = BenchRender(stl, runner)(Candidate(DEFAULTS, Settings()), places, tmp_path / "out")
    assert [p.path for p in drawn] == [None, None]
    assert all("render said NO ANSWER: made up: on a face" in p.error for p in drawn)
    assert len(runner.ran) == 3, "all at once, then each alone"


def test_bench_measure_asks_the_part_s_step_at_each_point_in_its_layers(tmp_path: Path) -> None:
    step = tmp_path / "bar.step"
    step.write_text("made up")
    runner = _saving(PLANTED)
    record = BenchMeasure(step, "+z", runner)([(70.0, 10.0, 0.4), (1.0, 2.0, 3.0)],
                                              tmp_path / "m")
    (job,) = runner.ran
    assert list(job.args) == ["measure", "bar.step", "--at", "70,10,0.4", "--at", "1,2,3",
                              "--up", "+z"]
    assert job.memory == "1g" and record == PLANTED
    assert (tmp_path / "m" / "bar.step").read_text() == "made up"


def test_a_measure_that_saved_nothing_is_no_answer_saying_why(tmp_path: Path) -> None:
    step = tmp_path / "bar.step"
    step.write_text("made up")

    def runner(job: BenchJob) -> JobResult:
        return JobResult(137, "", "killed")

    record = BenchMeasure(step, "+z", runner)([(0.0, 0.0, 0.0)], tmp_path / "m")
    assert record["verdict"] == "NO ANSWER" and re.search(r"exit 137.*killed", record["why"])
    assert measured_said(record, OWN).startswith("measure couldn't: NO ANSWER")


def test_the_measure_s_faces_are_read_as_the_solid_pass_reads_them() -> None:
    from print_shop.bench import measure
    from print_shop.study import solid

    assert measure.FACE_DEG == solid.FACE_DEG
    assert measure.face_of(np.array([0, 0, -1.0]), "+z") == "bottom"
    assert measure.face_of(np.array([0, 0.8, 0.6]), "+z") == "side"
    assert measure.face_of(np.array([0, 0.6, 0.8]), "-z") == "bottom"
    assert sees.MOST_POINTS <= measure.POINTS_MOST


def test_the_measure_s_section_is_corners_sections_least_over_its_planes() -> None:
    """A slab 4 mm thick, |z| < 2: through its middle the least chord is across it, in the
    planes square to x and to y, as `corners.sections` steps it, within two of its steps; in
    the plane square to z, every way runs along the slab, past the most measured."""
    from print_shop.bench import corners, measure

    def inside(points: np.ndarray) -> np.ndarray:
        return np.abs(np.asarray(points)[:, 2]) < 2.0

    chord, k = measure.least_chord(np.zeros(3), [np.eye(3)[a] for a in (2, 0, 1)], inside, 30.0)
    assert k in (1, 2) and 3.8 - 1e-9 <= chord <= 4.0
    assert chord == pytest.approx(float(corners.sections(np.zeros((1, 3)), np.eye(3)[[0]],
                                                         inside, 30.0)[0]))
    along_z = measure.least_chord(np.zeros(3), [np.eye(3)[2]], inside, 30.0)[0]
    assert along_z == pytest.approx(30.0)
    ways = measure.ways_of(np.array([0.0, 0.0, 1.0]))
    assert ways.shape == (8, 3) and np.allclose(ways[:, 2], 0.0)
    assert np.allclose(np.linalg.norm(ways, axis=1), 1.0)


# --------------------------------------------------------------------------
# The cold review of mqucifer/print-shop#479
# --------------------------------------------------------------------------


def _deployed(**model_info: Any) -> dict[str, Any]:
    return {"model_name": "crew-study", "litellm_params": {"model": "openai/served"},
            "model_info": {"id": "abc", **model_info}}


@pytest.mark.parametrize(("entries", "status", "takes", "said"), [
    ([_deployed(supports_vision=True)], 200, True, "model_info.supports_vision"),
    ([_deployed(supports_vision=False)], 200, False, "model_info.supports_vision"),
    ([_deployed()], 200, None, "doesn't give `supports_vision`"),
    ([_deployed(supports_vision=True), _deployed(supports_vision=False)], 200, None, "differ"),
    ([{**_deployed(supports_vision=True), "model_name": "other"}], 200, None, "has no"),
    ([], 403, None, "LiteLLM answered 403"),
])
def test_whether_the_model_takes_images_is_read_from_litellms_model_info(
    entries: list[dict[str, Any]], status: int, takes: bool | None, said: str,
) -> None:
    """LiteLLM's `/model/info`, as the harness reads a model's window and effort: no model
    call, and only where every deployment says the same."""
    import httpx

    from print_shop.rounds.send import Sender

    def answer(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/model/info"), "no model call"
        return httpx.Response(status, json={"data": entries})

    found, where = Sender("k", transport=httpx.MockTransport(answer)).vision("crew-study")
    assert found is takes and said in where


def test_a_model_that_takes_no_images_by_litellm_is_sent_none_and_study_md_says_why(
    part: StudyPart,
) -> None:
    from print_shop.study.table import as_plain, table

    part.picturing = Drawing()
    model = Model([THREE_WALLS, WAIT], [FOUR_WALLS, WAIT],
                  [("recommend", {"recommended": "c1", "reason": "the lightest pass"})])
    loop = StudyLoop(strategy=None, chat=model, sees=False,
                     sees_why="LiteLLM's /model/info for `crew-study`, model_info.supports_vision")
    result = run(loop, part)
    assert result.ended == "recommended" and not any(
        _images(m) for shown in model.shown for m in shown)
    assert result.pictures == ("none was sent, as the model takes no images (LiteLLM's "
                               "/model/info for `crew-study`, model_info.supports_vision)")
    assert f"**Pictures:** {result.pictures}." in table(result, "bar", [c.name for c in CASES])
    assert as_plain(result, "bar")["pictures"] == result.pictures


def test_a_model_that_rejects_a_turn_with_pictures_goes_on_with_text_alone(
    part: StudyPart,
) -> None:
    """Where whether it takes images couldn't be read, pictures are sent; the model refuses
    the turn that has them, so they're taken out, each message's words kept with a note, and
    the study goes on with text alone, sends no more, and says so in `study.md`."""
    from print_shop.study.table import table

    part.picturing = Drawing()
    script = Model([THREE_WALLS, WAIT], [FOUR_WALLS, WAIT],
                   [("recommend", {"recommended": "c1", "reason": "the lightest pass"})])
    refused: list[int] = []

    def chat(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        if any(_images(m) for m in messages):
            refused.append(len(messages))
            raise RuntimeError("LiteLLM answered 400")
        return script(messages, tools)

    result = run(StudyLoop(strategy=None, chat=chat), part)
    assert result.ended == "recommended" and result.recommended == "c1"
    assert refused == [3], "the first turn, once"
    first = script.shown[0]
    assert all(isinstance(m["content"], str) for m in first)
    assert "The pictures aren't sent: the model refused a turn with pictures" in \
        first[2]["content"] and "a cut through" in first[2]["content"]
    drawing = part.picturing
    assert isinstance(drawing, Drawing)
    assert [a[0] for a in drawing.asked] == [DEFAULTS], "none drawn after"
    assert result.pictures.startswith("the pictures were dropped part way")
    assert "RuntimeError: LiteLLM answered 400" in result.pictures
    assert f"**Pictures:** {result.pictures}." in table(result, "bar", [c.name for c in CASES])
    assert any(c.tool == "(model)" and c.result.startswith("pictures dropped")
               for c in result.calls)


def test_a_model_that_fails_with_no_pictures_ends_as_before(part: StudyPart) -> None:
    def chat(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        raise RuntimeError("made up")

    result = run(StudyLoop(strategy=None, chat=chat), part)
    assert result.ended.startswith("the model couldn't be reached") and result.pictures == ""


def test_a_broken_tool_call_is_asked_again_and_the_pictures_stay(part: StudyPart) -> None:
    """A turn the server refused for the model's broken tool call is the model's bad reply
    (mqucifer/print-shop#501): asked again, its pictures kept, and said by its kind. Each try
    again carries the note for the last one's kind after the history, and only that try does
    (mqucifer/print-shop#505)."""
    from print_shop.expert.malformed import NOTES, Malformed  # noqa: PLC0415

    part.picturing = Drawing()
    script = Model([THREE_WALLS, WAIT], [FOUR_WALLS, WAIT],
                   [("recommend", {"recommended": "c1", "reason": "the lightest pass"})])
    broken = [Malformed("incomplete_tool_call"), Malformed("malformed_tool_call")]
    sent: list[list[dict[str, Any]]] = []

    def chat(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        sent.append(list(messages))
        if broken:
            raise broken.pop(0)
        return script(messages, tools)

    result = run(StudyLoop(strategy=None, chat=chat), part)
    assert result.ended == "recommended" and result.recommended == "c1"
    assert not result.pictures.startswith("the pictures were dropped")
    assert any(_images(m) for m in script.shown[0]), "the first turn still has its pictures"
    assert [c.result for c in result.calls if c.tool == "(model)"] == [
        "malformed tool call: incomplete_tool_call, asked again with a note",
        "malformed tool call: malformed_tool_call, asked again with a note"]
    first, second, third, *later = sent
    assert second == [*first, {"role": "user", "content": NOTES["incomplete_tool_call"]}]
    assert third == [*first, {"role": "user", "content": NOTES["malformed_tool_call"]}]
    notes = list(NOTES.values())  # a picture's content is a list, so not looked up by hash
    assert later and all(m.get("content") not in notes for one in later for m in one), (
        "the history never keeps a note")


def test_past_its_limit_a_broken_tool_call_ends_the_study_as_the_models(part: StudyPart) -> None:
    from print_shop.expert.malformed import Malformed  # noqa: PLC0415

    def chat(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        raise Malformed("malformed_tool_call")

    result = run(StudyLoop(strategy=None, chat=chat, malformed_retries=2), part)
    assert result.ended == ("the model's tool call was malformed 3 times running "
                            "(malformed_tool_call): its own bad reply")
    assert result.model_calls == 3


def test_a_point_off_the_part_is_said_and_the_others_given() -> None:
    record = {"verdict": "OK", "numbers": {"points": [
        {"asked": [60.0, 10.0, 5.0], "off_mm": 20.0, "not_measured": "made up"},
        PLANTED["numbers"]["points"][0] | {"nearest": [
            PLANTED["numbers"]["points"][0]["nearest"][0] | {"reach_mm": 0.75}]}]}}
    said = measured_said(record, OWN)
    assert "(60, 10, 5): not measured, 20.00 mm off the part: give a point on it." in said
    assert "the part's section through it 4.00 mm" in said
    assert "its limit times its factor within 0.75 mm of it" in said


def test_measure_is_capped_a_call_and_a_study_as_its_description_says(part: StudyPart) -> None:
    from print_shop.study.loop import TOOLS

    (tool,) = [t for t in TOOLS if t["function"]["name"] == "measure"]
    assert f"{sees.MOST_POINTS} points a call at the most, and {sees.MOST_MEASURED} a study" in \
        tool["function"]["description"]
    assert tool["function"]["parameters"]["properties"]["points"]["maxItems"] == sees.MOST_POINTS
    measuring = Measuring()
    part.measuring = measuring
    calls = -(-sees.MOST_MEASURED // sees.MOST_POINTS)
    turns: list[Any] = [[("measure", {"points": [[float(k), float(n), 1.0]
                                                 for n in range(sees.MOST_POINTS)]})]
                        for k in range(calls)]
    model = Model(*turns, [THREE_WALLS, WAIT], [FOUR_WALLS, WAIT],
                  [("recommend", {"recommended": "c1", "reason": "the lightest pass"})])
    result = run(StudyLoop(strategy=None, chat=model), part)
    measured = [c for c in result.calls if c.tool == "measure"]
    assert len(measuring.asked) == calls - 1
    assert measured[-1].result.startswith(
        f"refused: a study measures {sees.MOST_MEASURED} points at the most")
