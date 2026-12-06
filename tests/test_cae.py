"""The bench's second image on planted parts: `fit-on` and `bend`, with FreeCAD, sealed
(mqucifer/print-shop#142). Needs `scripts/bench.py build cae`, and the first image for the slide.

A design run approved a snap-on lid that could never be fitted: nothing read its way on, or what
that did to its clips. Everything here is made from scratch by `cae_cases/make_fixtures.py`, a
box with one snap clip and a lid whose skirt passes over its hook, and right answers come from
arithmetic.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from print_shop.bench import host
from print_shop.rounds import end_checks, needs, reports
from print_shop.rounds.box import Box
from print_shop.rounds.needs import Need

pytestmark = pytest.mark.cae
CASES = Path(__file__).parent / "cae_cases"

#: The clip, as `make_fixtures.py` draws it: 1.2 mm thick, free for 16 mm from its root at z 10
#: to its top, its hook 2 mm tall and 0.8 mm out, the skirt 0.2 mm clear of its face.
THICK, ROOT, TOP, HOOK_FOOT = 1.2, 10.0, 26.0, 24.0
DEPTH = 0.8 - 0.2
#: A box round the arm, hook and all: its low side on the root, and clear of the wall at y -18.
ARM = "-4.1,-17.1,10,4.1,-14.9,26.1"
CLIP = ("--arm", ARM, "--root", "z=10", "--toward", "-y")


def strip(push: float, length: float) -> float:
    """A plain strip's strain at its root, in percent: ε = 1.5·t·y/L²."""
    return 100 * 1.5 * THICK * push / length**2


@dataclass
class Answer:
    code: int
    text: str
    record: dict[str, Any]

    @property
    def verdict(self) -> str:
        return str(self.record["verdict"])

    @property
    def numbers(self) -> dict[str, Any]:
        return dict(self.record["numbers"])


@pytest.fixture(scope="session")
def cae(tmp_path_factory: pytest.TempPathFactory) -> Any:
    if host.image_id(host.CAE_IMAGE) is None:
        pytest.fail(f"{host.missing(host.CAE_IMAGE)} first")
    work = tmp_path_factory.mktemp("cae")
    shutil.copy(CASES / "make_fixtures.py", work / "make_fixtures.py")
    made = host.run(["make_fixtures.py"], work, python=True, image=host.CAE_IMAGE)
    assert made.returncode == 0, made.stdout + made.stderr

    def ask(*args: str, timeout: int | None = None) -> Answer:
        done = host.run([str(a) for a in args], work, timeout=timeout)
        found = re.search(r"saved: (\S+)\.txt and \.json", done.stdout)
        assert found, f"nothing saved: {done.stdout}{done.stderr}"
        record = json.loads((work / f"{found.group(1)}.json").read_text())
        return Answer(done.returncode, done.stdout, record)

    ask.work = work  # type: ignore[attr-defined]
    return ask


LID_ON = ("--along", "+z", "--from", "6")


# How they run


def test_both_run_with_no_network_inside_the_bench_s_limits_in_the_second_image(cae: Any) -> None:
    """The container's own reading of its routes, its CPUs and its memory, as the first image's
    commands give it, and the image is the second."""
    for answer in (
        cae("fit-on", "snap/lid.step", "--onto", "snap/box-back.step", *LID_ON),
        cae("bend", "snap/clip.step", *CLIP, "--push", "0.6", "--at", "far"),
    ):
        ran = answer.record["ran"]
        assert ran["network_up"] == ["lo"]
        assert ran["network_routes"] == 0
        assert ran["cpu_max"].split()[0] == "200000", "2 CPUs"
        assert int(ran["memory_max"]) == 3 * 1024**3
        assert ran["user"] != 0
        assert ran["image"] == host.CAE_IMAGE and ran["image_id"].startswith("sha256:")
        assert ran["image_id"] == host.image_id(host.CAE_IMAGE)


def test_a_script_in_the_second_image_reaches_nothing_and_cant_write_the_bench(cae: Any) -> None:
    script = cae.work / "reach.py"
    script.write_text(
        "import socket\n"
        "import FreeCAD, Part\n"
        "s = socket.socket()\ns.settimeout(3)\n"
        "try:\n    s.connect(('example.com', 80))\n    print('REACHED')\n"
        "except OSError as e:\n    print('refused', e)\n"
        "try:\n    open('/opt/bench/bench/cli.py', 'a')\n    print('WROTE')\n"
        "except OSError as e:\n    print('read-only', e)\n"
        "try:\n    open('/opt/conda/x', 'w')\n    print('WROTE')\n"
        "except OSError as e:\n    print('read-only', e)\n"
        "print('volume', Part.makeBox(1, 2, 3).Volume)\n"
    )
    done = host.run(["reach.py"], cae.work, python=True, image=host.CAE_IMAGE)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "REACHED" not in done.stdout and "WROTE" not in done.stdout
    assert done.stdout.count("read-only") == 2 and "volume 6.0" in done.stdout


def test_the_first_image_says_these_two_arent_its_own(cae: Any) -> None:
    """A script in the first image that calls `fit-on` is told where it runs, not left with an
    import's traceback."""
    script = cae.work / "call.py"
    script.write_text(
        "import sys\nsys.path.insert(0, '/opt/bench')\nfrom bench.cli import main\n"
        "sys.exit(main(['fit-on', 'snap/lid.step', '--onto', 'snap/box.step', '--along', '+z', "
        "'--from', '6']))\n"
    )
    done = host.run(["call.py"], cae.work, python=True)
    assert done.returncode == 2
    assert "verdict: NO ANSWER: `fit-on` runs in the bench's second image" in done.stdout


# The way on


def test_a_lid_s_band_passing_over_a_hook_is_blocked_by_the_hook_s_depth(cae: Any) -> None:
    """The skirt's band under its window is 0.2 mm clear of the arm's face, and the hook stands
    0.8 mm out: 0.6 mm deep, 8 mm along the wall, while the band (z 22 to 23.6 seated) is level
    with the hook (z 24 to 26), which is from 4 mm out down to 0.4, both ends bare. Read every
    0.25 mm, that's 3.75 down to 0.5."""
    answer = cae("fit-on", "snap/lid.step", "--onto", "snap/box.step", *LID_ON)
    assert answer.verdict == "BLOCKED" and answer.code == 1, answer.text
    numbers = answer.numbers
    (place,) = numbers["places"]
    assert numbers["depth_mm"] == place["depth_mm"] == pytest.approx(DEPTH, abs=1e-6)
    assert place["depth_rays_mm"] == pytest.approx(DEPTH, abs=2 * place["rays_mm"] + 0.01)
    assert place["along_mm"] == pytest.approx(8.0, abs=1e-6)
    assert [abs(c) for c in place["across"]] == [0, 1, 0], "across the front wall"
    assert place["file"] == "snap/box.step" and not place["seated"]
    assert (place["first_mm"], place["last_mm"], place["readings"]) == (3.75, 0.5, 14)
    low, high = place["box"]
    assert low[:2] == pytest.approx([-4, -15.6]) and high[:2] == pytest.approx([4, -15.0])
    assert low[2] >= HOOK_FOOT - 1e-6 and high[2] <= TOP + 1e-6, "on the hook"
    assert numbers["readings"] == 25 and len(numbers["steps"]) == 25
    blocked = [s["out_mm"] for s in numbers["steps"] if s["pieces"]]
    assert blocked == [3.75 - 0.25 * k for k in range(14)]
    assert answer.text.startswith(
        "verdict: BLOCKED: snap/lid.step passes through snap/box.step on its way on, from 6 mm "
        "out along +z to where it sits, read every 0.25 mm, at 1 place(s): the deepest is 0.600 "
        "mm deep across y, as places.0.depth_mm, and 8.000 mm along, at (-4, -15.6, 24) to "
    ), answer.text
    assert "--push 0.6 --toward DIR" in answer.text, "it says what `bend` takes"
    assert len(answer.record["second_check"]) == 2
    assert "0.600 mm by OCCT's common and 0.600 by rays" in answer.record["second_check"][0]
    assert numbers["rays"]["strays"] == [] and numbers["rays"]["count"] > 100_000
    assert not reports.unlike("fit-on", numbers), reports.unlike("fit-on", numbers)


def test_with_the_clip_moved_back_the_way_on_is_clear(cae: Any) -> None:
    """The same clip 0.8 mm further back: its hook stops 0.2 mm short of the skirt."""
    answer = cae("fit-on", "snap/lid.step", "--onto", "snap/box-back.step", *LID_ON)
    assert answer.verdict == "CLEAR" and answer.code == 0, answer.text
    assert answer.numbers["places"] == [] and answer.numbers["depth_mm"] == 0
    assert all(s["pieces"] == 0 for s in answer.numbers["steps"])
    assert "rays 0.1 mm apart over the whole outline, at each of the 25 readings" in answer.text
    assert answer.record["second_check"][-1].endswith("didn't find: none")
    assert not reports.unlike("fit-on", answer.numbers)


def test_the_way_is_given_as_the_way_out_and_a_bare_axis_is_its_plus(cae: Any) -> None:
    """`--along z` is `+z`. Along `-z` the lid would come up through the box's floor: that's
    another way, and it reads what's in it."""
    bare = cae("fit-on", "snap/lid.step", "--onto", "snap/box.step", "--along", "z", "--from", "6")
    assert bare.numbers["along"] == "+z" and bare.numbers["depth_mm"] == pytest.approx(DEPTH)
    under = cae(
        "fit-on", "snap/lid.step", "--onto", "snap/box.step", "--along", "-z", "--from", "6"
    )
    assert under.verdict == "BLOCKED" and under.numbers["along"] == "-z"
    assert under.numbers["depth_mm"] > 30, "the lid's plate through the box's walls"


def test_a_place_s_deepest_step_is_found_between_the_steps(cae: Any) -> None:
    """The hook as a wedge is 0.6 mm deep only while the band is level with its foot, from 2 mm
    out down to 0.4. Read at 5, 2.5 and 0 mm out, only 2.5 meets it, 0.4 mm deep on the slope:
    the deepest is found between the steps."""
    answer = cae(
        "fit-on", "snap/lid.step", "--onto", "snap/box-ramp.step", "--along", "+z",
        "--from", "5", "--step", "2.5",
    )  # fmt: skip
    assert answer.verdict == "BLOCKED", answer.text
    (place,) = answer.numbers["places"]
    (step,) = [s for s in answer.numbers["steps"] if s["pieces"]]
    assert step["out_mm"] == 2.5 and step["depth_mm"] == pytest.approx(0.4, abs=1e-6)
    assert place["depth_mm"] == pytest.approx(DEPTH, abs=1e-6)
    assert 0.4 <= place["out_mm"] <= 2.0 and place["out_mm"] not in (5, 2.5, 0)
    assert place["depth_rays_mm"] == pytest.approx(DEPTH, abs=2 * place["rays_mm"] + 0.01)


def test_an_overlap_where_the_part_sits_is_said_as_one_no_bend_clears(cae: Any) -> None:
    """The box's walls 0.5 mm taller than the lid's seat: the lid's plate is in the rim where it
    sits, and from 0.25 mm out. Nothing else is in its way, and the reply names no push."""
    answer = cae(
        "fit-on", "snap/lid.step", "--onto", "snap/box-tall.step", "--along", "+z", "--from", "3"
    )
    assert answer.verdict == "BLOCKED", answer.text
    (place,) = answer.numbers["places"]
    assert place["seated"] and (place["first_mm"], place["last_mm"]) == (0.25, 0)
    # The rim, 60 x 40 outside and 56 x 36 inside, 0.5 mm of it.
    assert place["volume_mm3"] == pytest.approx((60 * 40 - 56 * 36) * 0.5, abs=1e-3)
    assert "overlaps snap/box-tall.step where it sits" in answer.record["why"]
    assert "no bend clears an overlap where a part sits" in answer.record["why"]
    assert "--push" not in answer.text


@pytest.mark.parametrize(
    ("args", "says"),
    [
        (
            ("snap/lid.step", "--onto", "snap/box.step", "--along", "+z", "--from", "0"),
            "more than 0",
        ),
        (("snap/lid.step", "--onto", "nope.stl", "--along", "+z", "--from", "6"), "STEP files"),
        (
            ("snap/lid.step", "--onto", "snap/box.step", "--along", "+z", "--from", "600",
             "--step", "0.01"),
            "over 2000 readings",
        ),
    ],
)  # fmt: skip
def test_a_way_on_that_cant_be_read_says_why(cae: Any, args: tuple[str, ...], says: str) -> None:
    answer = cae("fit-on", *args)
    assert answer.verdict == "NO ANSWER" and says in answer.record["why"], answer.text


#: Lifted out of the tall case from clear (mqucifer/print-shop#430): the box is past the walls'
#: top 600 mm out, and a step more is 600.25, 2402 readings at 0.25 mm.
TALL = ("--along", "+z", "--from", "clear")
#: How far each mesh's heights are padded each way, for its chords: two meet that much early.
PAD = 2 * (0.005 + 1e-6)


def _tall_clear(answer: Answer, start: float, far: float, near: list[float]) -> None:
    """A long way read `CLEAR` under the cap: every `far` from where it sits, the start, and the
    readings `near` where something can meet it."""
    assert answer.verdict == "CLEAR" and answer.code == 0, answer.text
    numbers = answer.numbers
    assert numbers["from_mm"] == start and numbers["from_clear"] and not numbers["step_given"]
    assert numbers["far_step_mm"] == far and numbers["places"] == []
    outs = sorted({start, *near, *(far * k for k in range(int(start // far) + 1))}, reverse=True)
    assert [s["out_mm"] for s in numbers["steps"]] == outs
    assert numbers["readings"] == len(outs) < 2000
    assert not reports.unlike("fit-on", numbers), reports.unlike("fit-on", numbers)


def test_a_600_mm_way_on_with_nothing_in_it_reads_clear_under_the_cap(cae: Any) -> None:
    """Nothing of the case is over the shelf, seen along its way, but the floor it sits on,
    which it only touches: within the chords, so 0 and 0.25 mm out are read, and every 6.25 mm,
    600 / 6.25 + 1 of them, and the start."""
    answer = cae("fit-on", "tall/shelf.step", "--onto", "tall/case.step", *TALL)
    ((lo, hi),) = answer.numbers["near_mm"]
    assert lo == 0 and hi == pytest.approx(PAD)
    _tall_clear(answer, 600.25, 6.25, [0.25])
    assert answer.numbers["readings"] == 99
    assert "--step not given: every 0.25 mm from 0 to 0.01 mm out, where something" in answer.text


def test_a_tall_part_past_a_short_one_in_its_box_but_not_its_material_reads_clear(
    cae: Any,
) -> None:
    """The angle-section leg going out down past the shelf's corner in its notch, 598 mm: the
    corner is inside the leg's box seen from above and never under its material, so nothing
    can meet it anywhere, and it's read every 6 mm. A box over each part would have had the
    corner in the leg's way the whole way, over the cap."""
    answer = cae("fit-on", "tall/leg.step", "--onto", "tall/corner.step", "--along", "-z",
                 "--from", "clear")  # fmt: skip
    assert answer.numbers["near_mm"] == []
    _tall_clear(answer, 598.25, 6.0, [])
    assert "nothing of what it goes onto can meet tall/leg.step anywhere along -z" in answer.text


def test_a_disc_in_a_600_mm_tube_reads_clear_under_the_cap(cae: Any) -> None:
    """The tube's wall is 0.5 mm clear of the disc's edge all round, in the corners of the
    disc's box seen along its way: only the floor it sits on can meet it."""
    answer = cae("fit-on", "tall/disc.step", "--onto", "tall/tube.step", *TALL)
    ((lo, hi),) = answer.numbers["near_mm"]
    assert lo == 0 and hi == pytest.approx(PAD)
    _tall_clear(answer, 600.25, 6.25, [0.25])


@pytest.mark.parametrize(
    ("moving", "onto", "along_mm"),
    [
        ("tall/shelf.step", "tall/case-lip.step", 50.0),
        ("tall/disc.step", "tall/tube-tab.step", 6.0),
    ],
)
def test_a_thin_catch_near_the_seat_of_a_long_way_is_read_every_quarter_mm(
    cae: Any, moving: str, onto: str, along_mm: float
) -> None:
    """The lip, or the tube's tab, 0.5 mm thick, and the shelf or the disc, 1.5, meet from
    6.5 mm out to 8.5: thinner together than the far step, so that's read every 0.25 mm from a
    step before to a step past, and it's blocked from 8.25 mm out down to 6.75, 0.3 mm deep
    across x. Read 6 mm apart, as given, the readings at 6 and 12 pass either side of the lip,
    which is why the stretch is read fine."""
    answer = cae("fit-on", moving, "--onto", onto, *TALL)
    assert answer.verdict == "BLOCKED" and answer.code == 1, answer.text
    numbers = answer.numbers
    floor, catch = numbers["near_mm"]
    assert floor[0] == 0 and floor[1] == pytest.approx(PAD)
    assert catch == pytest.approx([6.5 - PAD, 8.5 + PAD])
    assert numbers["step_mm"] == 0.25 and numbers["far_step_mm"] == 6.0
    near = [0.25, *(6.25 + 0.25 * k for k in range(11))]
    outs = [s["out_mm"] for s in numbers["steps"]]
    assert outs == sorted({600.25, *near, *(6.0 * k for k in range(101))}, reverse=True)
    assert numbers["readings"] == len(outs) == 114 < 2000
    (place,) = numbers["places"]
    assert (place["first_mm"], place["last_mm"], place["readings"]) == (8.25, 6.75, 7)
    assert place["depth_mm"] == pytest.approx(0.3, abs=1e-6) and not place["seated"]
    assert place["along_mm"] == pytest.approx(along_mm, abs=1e-6)
    assert [abs(c) for c in place["across"]] == [1, 0, 0]
    assert "read every 0.25 mm wherever anything of what it goes onto can meet it" in (
        answer.record["why"]
    )
    assert not reports.unlike("fit-on", numbers), reports.unlike("fit-on", numbers)


def test_a_step_given_is_read_as_asked_the_whole_way(cae: Any) -> None:
    """6 mm given: from 606 mm out, 102 readings, and the lip stepped over, `CLEAR`. 0.25 mm
    given on 600 mm is over the cap, as asked."""
    given = cae("fit-on", "tall/shelf.step", "--onto", "tall/case-lip.step", *TALL, "--step", "6")
    assert given.verdict == "CLEAR" and given.numbers["step_given"], given.text
    assert given.numbers["from_mm"] == 606 and given.numbers["readings"] == 102
    assert given.numbers["near_mm"] == [[0, 606]] and given.numbers["far_step_mm"] == 6
    fine = cae("fit-on", "tall/shelf.step", "--onto", "tall/case.step", *TALL, "--step", "0.25")
    assert fine.verdict == "NO ANSWER", fine.text
    assert "--from 600.25 in steps of 0.25 is over 2000 readings" in fine.record["why"]


def test_a_long_way_with_something_that_can_meet_it_all_along_says_where(cae: Any) -> None:
    """The post fits the shelf's hole, touching it the whole way: something thin could be
    anywhere on it, so it can meet it from where it sits until the shelf's top passes the
    post's, 2402 readings at 0.25 mm. Over the cap, it says where and asks for a larger step,
    and never steps coarser over it."""
    post = cae("fit-on", "tall/shelf-holed.step", "--onto", "tall/case-post.step", *TALL)
    assert post.verdict == "NO ANSWER", post.text
    assert post.record["why"].startswith(
        "--from 600.25: something of what it goes onto can meet it from 0 to 600.01 mm out, "
        "2402 readings in steps of 0.25, and the start and where it sits, over 2000: give a "
        "larger --step"
    ), post.record["why"]


def _fit_on_under(
    cae: Any, limit: int, offer: int | None, *args: str
) -> tuple[str, dict[str, Any], int]:
    """`fit-on` with the container told its limit is `limit` s, and offered `offer`, as the
    host tells it, while the host waits 600 s, or the offer once it's taken: so a way of a few
    seconds meets its limit as a long one does."""
    import uuid

    env = {"BENCH_TIMEOUT": str(limit), **({host.OFFER: str(offer)} if offer else {})}
    command = host.bench_command(["fit-on", *args])
    name = f"print-bench-{uuid.uuid4().hex[:12]}"
    argv = host.container(cae.work, command, name, image=host.CAE_IMAGE, env=env)
    done, waited, _ = host._waited(argv, 600, offer)
    assert done is not None, "stopped by the host"
    saved = re.search(r"saved: (\S+)\.txt and \.json", done.stdout)
    assert saved, f"nothing saved: {done.stdout}{done.stderr}"
    return done.stdout, json.loads((cae.work / f"{saved.group(1)}.json").read_text()), waited


def test_a_way_whose_readings_project_past_its_limit_takes_up_the_offer(cae: Any) -> None:
    """The disc past the tube's tab, its 114 readings, told its limit is 1 s and offered the
    hour: its readings begin past that, as meshing both comes first, so it takes it up, states
    its own, and reads the tab as before. Offered nothing, it stops itself, saying how far it
    got (mqucifer/print-shop#430)."""
    args = ("tall/disc.step", "--onto", "tall/tube-tab.step", *TALL)
    text, record, waited = _fit_on_under(cae, 1, 3600, *args)
    assert waited == 3600, "the host waits for the longer limit once it's taken"
    assert record["verdict"] == "BLOCKED", text
    limit = record["numbers"]["limit"]
    assert limit["limit_s"] == 1 and limit["offered_s"] == 3600
    assert 1 <= limit["taken_after"] < 114 and 1 < limit["stated_s"] < 3600
    assert "so it took up the longer limit offered, 3600 s, and stated" in text, text
    assert record["ran"]["limit_s"] == int(limit["stated_s"]), "the `ran:` line's limit"
    assert record["numbers"]["readings"] == 114
    assert not reports.unlike("fit-on", record["numbers"])
    text, record, waited = _fit_on_under(cae, 1, None, *args)
    assert waited == 600 and record["verdict"] == "NO ANSWER", text
    read = re.search(r"it stopped itself before its 1 s limit, having read (\d+) of its 114 ", text)
    assert read and 1 <= int(read.group(1)) < 114, text
    assert host.offered(["fit-on", *args]) == host.TWO_PASSES


@pytest.mark.proof
@pytest.mark.parametrize(("apron", "readings"), [("apron-wide", 1151), ("apron-narrow", 1955)])
def test_a_lofted_leg_s_long_way_through_an_apron_reads_inside_its_limit(
    cae: Any, apron: str, readings: int
) -> None:
    """A leg of one B-spline side 600 mm long going out down through an apron's hole, a true
    overlap for hundreds of millimetres, every reading of it OCCT's common on the B-spline:
    near 1,000 readings and near 2,000. Each is read to the end under the host's limit, or the
    longer one it takes up, and says its time (mqucifer/print-shop#430). By hand: `-m proof`."""
    answer = cae(
        "fit-on", "tall/taper.step", "--onto", f"tall/{apron}.step", "--along", "-z",
        "--from", "clear",
    )  # fmt: skip
    assert answer.verdict == "BLOCKED", answer.text
    numbers = answer.numbers
    assert numbers["readings"] == readings and not numbers["step_given"]
    seconds = answer.record["seconds"]
    print(f"{apron}: {numbers['readings']} readings in {seconds} s")
    assert seconds < (numbers.get("limit") or {}).get("stated_s", host.TIMEOUT)


def test_a_way_thats_no_axis_is_a_usage_error(cae: Any) -> None:
    done = host.run(
        ["fit-on", "snap/lid.step", "--onto", "snap/box.step", "--along", "up", "--from", "6"],
        cae.work,
    )
    assert done.returncode == 3 and "one of +x -x +y -y +z -z" in done.stderr


# The bend


def test_a_clip_pushed_at_its_hook_s_top_edge_reads_the_strip_formula_within_15_percent(
    cae: Any,
) -> None:
    """The arm is 1.2 mm thick and 16 mm from its root to the hook's top edge, pushed 0.6 mm:
    ε = 1.5·t·y/L² = 0.42%. The solve reads it within 15%, at the default mesh, half the arm's
    thickness, in under 30 s, and it's within PETG's 1% across its layers."""
    answer = cae("bend", "snap/clip.step", *CLIP, "--push", "0.6", "--at", "far")
    assert answer.verdict == "OK" and answer.code == 0, answer.text
    numbers = answer.numbers
    far = numbers["pushes"]["far"]
    formula = strip(0.6, TOP - ROOT)
    assert formula == pytest.approx(0.4219, abs=1e-4)
    assert far["peak_pct"] == pytest.approx(formula, rel=0.15), answer.text
    assert far["strip_pct"] == pytest.approx(formula, rel=1e-6), "t and L read off the arm"
    assert far["length_mm"] == pytest.approx(16.0) and numbers["thickness_mm"] == pytest.approx(1.2)
    assert numbers["mesh_mm"] == pytest.approx(0.6), "coarse: half the arm's thickness"
    assert answer.record["seconds"] < 30
    assert ROOT <= far["peak_at"][2] <= ROOT + THICK, "the peak is at the root"
    assert numbers["across_layers_pct"] == far["peak_pct"] and numbers["worst"] == "far"
    assert (numbers["limit_pct"], numbers["limit_from"], numbers["layers"]) == (1.0, "petg", "z")
    assert far["back_moves_mm"] == pytest.approx(0.6, abs=0.01), "the tip goes with the push"
    assert numbers["room_behind_mm"] == pytest.approx(1.0, abs=1e-6)
    assert "within the 1% limit (PETG across its layers)" in answer.record["why"]
    # The second method: the arm as a beam, its own sections, half way along where neither has
    # the root's corner in it.
    assert far["beam_root_pct"] == pytest.approx(formula, rel=0.01)
    assert far["differ_share"] < 0.2
    assert "the arm as a beam, 40 slabs from the root" in answer.record["second_check"][0]
    assert not reports.unlike("bend", numbers), reports.unlike("bend", numbers)


def test_both_edges_are_pushed_and_the_nearer_the_shorter_arm_is_judged(cae: Any) -> None:
    """With no `--at`, the hook's top edge and its foot are each pushed. The foot is 14 mm from
    the root, so the same push strains the root (16/14)² as much, and that's the one judged."""
    answer = cae("bend", "snap/clip.step", *CLIP, "--push", "0.6")
    assert answer.verdict == "OK", answer.text
    far, near = answer.numbers["pushes"]["far"], answer.numbers["pushes"]["near"]
    assert near["length_mm"] == pytest.approx(HOOK_FOOT - ROOT)
    assert near["peak_pct"] == pytest.approx(strip(0.6, 14.0), rel=0.15)
    assert near["peak_pct"] / far["peak_pct"] == pytest.approx((16 / 14) ** 2, rel=0.05)
    assert answer.numbers["worst"] == "near"
    assert answer.numbers["across_layers_pct"] == near["peak_pct"]
    assert "at its near edge" in answer.record["why"]
    assert len(answer.record["second_check"]) == 2


def test_a_push_past_what_the_layers_take_is_over_the_limit(cae: Any) -> None:
    """The strain is in proportion to the push: at 1.6 mm the strip formula gives 1.125% at the
    top edge, past PETG's 1%, and the solve reads 8/3 of what it read at 0.6."""
    at_06 = cae("bend", "snap/clip.step", *CLIP, "--push", "0.6", "--at", "far")
    answer = cae("bend", "snap/clip.step", *CLIP, "--push", "1.6", "--at", "far")
    assert answer.verdict == "FAIL" and answer.code == 1, answer.text
    far = answer.numbers["pushes"]["far"]
    assert far["peak_pct"] == pytest.approx(strip(1.6, 16.0), rel=0.15)
    assert far["peak_pct"] == pytest.approx(
        at_06.numbers["pushes"]["far"]["peak_pct"] * 1.6 / 0.6, rel=1e-4
    ), "the same mesh each time, and a linear solve"
    assert far["peak_pct"] > 1.0
    assert "over the 1% limit (PETG across its layers)" in answer.record["why"]


def test_a_shorter_arm_takes_more_and_the_limit_can_be_the_request_s(cae: Any) -> None:
    """Half the free length is four times the strain: 1.69% by the formula at 0.6 mm, `FAIL`.
    The long clip is `FAIL` too against a limit of 0.3%, and says whose limit it is."""
    short = cae(
        "bend", "snap/clip-short.step", "--arm", "-4.1,-17.1,18,4.1,-14.9,26.1", "--root",
        "z=18", "--toward", "-y", "--push", "0.6", "--at", "far",
    )  # fmt: skip
    assert short.verdict == "FAIL", short.text
    assert short.numbers["pushes"]["far"]["peak_pct"] == pytest.approx(strip(0.6, 8.0), rel=0.15)
    asked = cae("bend", "snap/clip.step", *CLIP, "--push", "0.6", "--at", "far", "--limit", "0.3")
    assert asked.verdict == "FAIL" and "over the 0.3% limit (--limit)" in asked.record["why"]
    assert asked.numbers["limit_from"] == "--limit"


def test_a_hook_with_one_crest_is_pushed_there(cae: Any) -> None:
    """A wedge has no flat face: its crest, at the hook's foot, is the one edge a push meets."""
    answer = cae("bend", "snap/clip-ramp.step", *CLIP, "--push", "0.6")
    assert answer.verdict == "OK", answer.text
    assert list(answer.numbers["pushes"]) == ["far"]
    assert answer.numbers["pushes"]["far"]["length_mm"] == pytest.approx(HOOK_FOOT - ROOT)
    assert answer.numbers["pushes"]["far"]["peak_pct"] == pytest.approx(strip(0.6, 14.0), rel=0.15)


def test_an_arm_with_less_room_behind_it_than_it_moves_fails_on_the_room(cae: Any) -> None:
    """In the box the clip has 1 mm behind it, and pushed 0.6 mm its back moves 0.6: `OK`. With
    the wall 0.55 mm thicker there's 0.45 mm, and it meets the wall first: `FAIL`, though the
    strain is the same and within the limit."""
    roomy = cae("bend", "snap/box.step", *CLIP, "--push", "0.6", "--at", "far")
    assert roomy.verdict == "OK", roomy.text
    assert roomy.numbers["room_behind_mm"] == pytest.approx(1.0, abs=1e-6)
    tight = cae("bend", "snap/box-tight.step", *CLIP, "--push", "0.6", "--at", "far")
    assert tight.verdict == "FAIL" and tight.code == 1, tight.text
    assert tight.numbers["room_behind_mm"] == pytest.approx(0.45, abs=1e-6)
    assert tight.numbers["back_moves_mm"] == pytest.approx(0.6, abs=0.01)
    assert tight.numbers["across_layers_pct"] == pytest.approx(
        roomy.numbers["across_layers_pct"], rel=0.02
    )
    assert tight.numbers["across_layers_pct"] < 1.0
    assert "there's 0.450 mm behind it, so it meets what's behind it" in tight.record["why"]
    assert "over the" not in tight.record["why"]


def test_the_strain_judged_is_the_one_across_the_layers(cae: Any) -> None:
    """The arm stands along z. Printed on its side, its layers along x, a bend about x stretches
    nothing across them to speak of."""
    answer = cae("bend", "snap/clip.step", *CLIP, "--push", "0.6", "--at", "far", "--layers", "x")
    assert answer.verdict == "OK"
    assert answer.numbers["across_layers_pct"] < 0.5 * strip(0.6, 16.0)
    assert answer.numbers["layers"] == "x"


@pytest.mark.parametrize(
    ("args", "says"),
    [
        (("--arm", ARM, "--root", "z=12", "--toward", "-y", "--push", "0.6"), "no end on --root"),
        (("--arm", ARM, "--root", "z=10", "--toward", "+z", "--push", "0.6"), "along the arm"),
        (("--arm", ARM, "--root", "z=10", "--toward", "-y", "--push", "0"), "more than 0"),
        (("--arm", "40,40,40,50,50,50", "--root", "z=40", "--toward", "-y", "--push", "1"),
         "nothing of snap/clip.step is inside --arm"),
        (("--arm", "-4.1,-16.9,10,4.1,-14.9,26.1", "--root", "z=10", "--toward", "-y", "--push",
          "0.6"), "--arm cuts through snap/clip.step along the arm's back, at y=-16.9"),
    ],
)  # fmt: skip
def test_an_arm_that_cant_be_read_says_what_to_give(
    cae: Any, args: tuple[str, ...], says: str
) -> None:
    answer = cae("bend", "snap/clip.step", *args)
    assert answer.verdict == "NO ANSWER" and says in answer.record["why"], answer.text


def test_an_arm_too_stubby_to_bend_as_a_beam_is_a_disagreement(cae: Any) -> None:
    """Pushed sideways the clip is 8 mm thick and 16 long. The solve and the beam are a quarter
    and more apart half way along it, so there's no answer to rely on, and the reply has both."""
    answer = cae("bend", "snap/clip.step", "--arm", ARM, "--root", "z=10", "--toward", "+x",
                 "--push", "0.6")  # fmt: skip
    assert answer.verdict == "DISAGREE" and answer.code == 2, answer.text
    assert answer.numbers["thickness_mm"] == pytest.approx(8.0)
    assert all(p["differ_share"] > 0.2 for p in answer.numbers["pushes"].values())
    assert "too short for its thickness to bend as a beam" in answer.record["why"]


# From the hold to the way on to the bend


def test_the_slide_names_fit_on_and_its_depth_is_the_push_bend_takes(cae: Any) -> None:
    """`clearance --slide` reads the lid held by the hook, and its path is what the lid passes on
    its way in. Its reply gives the `fit-on` command for that way, with the files as given; run
    as given, it reads the hook 0.6 mm deep, and `bend` takes that as its push."""
    if host.image_id() is None:
        pytest.fail(f"{host.missing(host.IMAGE)} first")
    slide = cae("clearance", "snap/box.step", "snap/lid.step", "--slide", "+z")
    assert slide.verdict == "HELD", slide.text
    found = re.search(r"`(fit-on [^`]+)`", slide.text)
    assert found, slide.text
    command = found.group(1).split()
    assert command[:6] == ["fit-on", "snap/lid.step", "--onto", "snap/box.step", "--along", "+z"]
    on = cae(*command)
    assert on.verdict == "BLOCKED" and on.numbers["depth_mm"] == pytest.approx(DEPTH, abs=1e-6)
    push = re.search(r"--push (\S+) --toward DIR", on.text)
    assert push and float(push.group(1)) == pytest.approx(DEPTH)
    bent = cae("bend", "snap/box.step", *CLIP, "--push", push.group(1))
    assert bent.verdict == "OK", bent.text
    assert bent.numbers["across_layers_pct"] == pytest.approx(strip(DEPTH, 14.0), rel=0.15)


def test_a_slide_that_meets_nothing_names_no_fit_on(cae: Any) -> None:
    if host.image_id() is None:
        pytest.fail(f"{host.missing(host.IMAGE)} first")
    slide = cae("clearance", "snap/box-back.step", "snap/lid.step", "--slide", "+z")
    assert "fit-on" not in slide.text, slide.text


# A need on them


def test_a_need_on_a_snap_s_depth_and_on_its_bend_is_judged_by_the_answers(cae: Any) -> None:
    """A snap fit is meant to be `BLOCKED`: its need names the verdict and holds the depth. One
    that asks for more bend than the request allows fails on the number, and a need on `bend`
    passes on `OK`."""
    on = cae("fit-on", "snap/lid.step", "--onto", "snap/box.step", *LID_ON)

    def need(command: str, **more: Any) -> Need:
        return Need("snap", "the lid snaps on", "request", "it snaps on", "bench", command, **more)

    way = "fit-on snap/lid.step --onto snap/box.step --along +z --from 6"
    held = need(way, verdicts=["BLOCKED"], number="depth_mm", at_most=0.6)
    assert needs.judge(held, on.code, on.text, on.record).passed
    tighter = need(way, verdicts=["BLOCKED"], number="depth_mm", at_most=0.5)
    read = needs.judge(tighter, on.code, on.text, on.record)
    assert not read.passed and read.value == pytest.approx(DEPTH)
    assert not needs.judge(need(way), on.code, on.text, on.record).passed, "BLOCKED isn't exit 0"
    bent = cae("bend", "snap/clip.step", *CLIP, "--push", "0.6")
    arm = need(f"bend snap/clip.step --arm {ARM} --root z=10 --toward -y --push 0.6")
    assert needs.judge(arm, bent.code, bent.text, bent.record).passed


# Joined parts under a weight (mqucifer/print-shop#156)

#: The beam, as `make_fixtures.py` draws it: 120 x 20 x 10 along x, held at x 0, of PETG at
#: 1500 MPa, loaded 115 mm out, on its top.
BEAM_L, BEAM_W, BEAM_T, MODULUS, G = 115.0, 20.0, 10.0, 1500.0, 9.80665
TIP = ("--at", "115,10,10")
#: How far a two-part beam's figures may be from the one-piece beam's: the same shape and the
#: same joined mesh but for the triangles on the joint's face.
SAME = 0.02


def beam_strain(kg: float, at: float = 0.0) -> float:
    """A cantilever's strain on its top and bottom faces, `at` mm from its root, in percent:
    ε = 6·F·(L - at)/(E·b·h²)."""
    return 100 * 6 * kg * G * (BEAM_L - at) / (MODULUS * BEAM_W * BEAM_T**2)


def test_load_runs_sealed_in_the_second_image(cae: Any) -> None:
    ran = cae("load", "load/one.json", "--weight", "1", *TIP).record["ran"]
    assert ran["network_up"] == ["lo"] and ran["network_routes"] == 0
    # A single part is read in one pass, under the bench's 600 s (mqucifer/print-shop#325).
    assert ran["limit_s"] == host.TIMEOUT
    assert ran["image"] == host.CAE_IMAGE and ran["user"] != 0


def test_a_one_piece_beam_reads_as_the_beam_formula_says(cae: Any) -> None:
    """Held at one end with 1 kg 115 mm out: 0.226% at the root by ε = 6FL/(Ebh²), and the
    loaded place moves FL³/(3EI) = 1.99 mm, less a little as the weight is spread over a patch
    whose middle is nearer the root. The held face's reaction is the weight."""
    answer = cae("load", "load/one.json", "--weight", "1", *TIP, "--over", "5")
    assert answer.verdict == "OK" and answer.code == 0, answer.text
    beam = answer.numbers["parts"]["beam"]
    assert beam["stretch_pct"] == pytest.approx(beam_strain(1), rel=0.1)
    assert beam["stretch_at"][0] < 10, "at the root"
    assert beam["stretch_from_layers_deg"] < 10, "along its length, in its layers' plane"
    inertia = BEAM_W * BEAM_T**3 / 12
    assert answer.numbers["moves_mm"] == pytest.approx(
        G * BEAM_L**3 / (3 * MODULUS * inertia), rel=0.06
    )
    assert answer.numbers["reaction_n"] == pytest.approx([0, 0, G], abs=1e-3)
    assert answer.numbers["force_n"] == pytest.approx(G)
    assert "second check: the same solve on a mesh of at most 7.5 mm" in answer.text
    assert "Prusament PETG's datasheet" in answer.text, "the limits' source"
    assert answer.record["seconds"] < 30


def test_a_beam_cut_on_a_tilted_plane_is_held_by_a_point_on_that_face(cae: Any) -> None:
    """mqucifer/print-shop#521: a part that follows a large arc has its ends cut on radial
    planes a few degrees off an axis, and no axis plane holds the whole face. The beam with its
    root end turned 2° about z, held by a point on that face, reads as the one-piece beam held
    at x 0 does, within the beam formula's 10%: its one face, flat, facing 2° off -x. Held by
    the plane x 0, which only its edge touches, there's no face to hold."""
    answer = cae("load", "held/radial.json", "--weight", "1", *TIP)
    assert answer.verdict == "OK", answer.text
    beam = answer.numbers["parts"]["beam"]
    assert beam["stretch_pct"] == pytest.approx(beam_strain(1), rel=0.1)
    assert beam["stretch_at"][0] < 10, "at the root"
    assert "fixed to the face at (0.349208, 10, 5), 1 face(s), 200.1 mm², flat, facing " in (
        answer.text)
    assert "facing (-1, 0.03, 0)" in answer.text
    plane = cae("load", "held/radial-plane.json", "--weight", "1", *TIP)
    assert plane.verdict == "NO ANSWER", plane.text
    assert "no flat face of the assembly lies in the held plane x=0" in plane.record["why"]


def test_a_beam_whose_end_is_a_b_spline_is_held_by_its_plane(cae: Any) -> None:
    """mqucifer/print-shop#521: some CAD exports write a flat face as a B-spline trimmed from a
    larger surface, and its box, from the whole surface's poles, never lay in the held plane, so
    the part had no face to be held by. The beam's root end so, flat where it's trimmed and
    bent 5 mm out beyond, is held at x 0 as the beam is, and reads as it does."""
    one = cae("load", "load/one.json", "--weight", "1", *TIP)
    nurbs = cae("load", "held/spline.json", "--weight", "1", *TIP)
    assert nurbs.verdict == "OK", nurbs.text
    assert "fixed to x=0, 1 face(s), 200.0 mm²" in nurbs.text
    whole, spline = one.numbers["parts"]["beam"], nurbs.numbers["parts"]["beam"]
    assert spline["stretch_pct"] == pytest.approx(whole["stretch_pct"], rel=SAME)
    assert nurbs.numbers["moves_mm"] == pytest.approx(one.numbers["moves_mm"], rel=SAME)


def test_a_beam_is_held_by_a_point_on_a_hole_s_wall_as_a_clip_by_its_ring(cae: Any) -> None:
    """mqucifer/print-shop#521: a clip held on a bar by its ring can't be held by a flat face
    somewhere else without moving where its strain goes. The beam with a 6 mm hole down through
    it 10 mm from its root, held by a point on the hole's wall: that cylinder alone is fixed,
    every way, and the beam reads `OK`, the reply naming it and saying a bar holds a ring less.
    Held so, the beam is a cantilever from the hole's axis: the loaded place moves F·a³/(3EI),
    a measured from the axis, within the one-piece beam's 6%. A point 1 mm into the hole's air
    is off every face, and one on its rim is on the edge between two faces: each refused."""
    answer = cae("load", "held/ring.json", "--weight", "1", *TIP)
    assert answer.verdict == "OK", answer.text
    assert "fixed to the face at (7, 10, 5), 1 face(s)" in answer.text
    assert "a cylinder 6 mm across, turning 360° round its axis (0, 0, 1), held fixed every " in (
        answer.text)
    reach = answer.numbers["loads"][0]["middle"][0] - 10
    inertia = BEAM_W * BEAM_T**3 / 12
    assert answer.numbers["moves_mm"] == pytest.approx(
        G * reach**3 / (3 * MODULUS * inertia), rel=0.06)
    off = cae("load", "held/ring-off.json", "--weight", "1", *TIP)
    assert off.verdict == "NO ANSWER", off.text
    assert "`held` at (8, 10, 5) is 1.000 mm from the nearest face" in off.record["why"]
    rim = cae("load", "held/ring-edge.json", "--weight", "1", *TIP)
    assert rim.verdict == "NO ANSWER", rim.text
    assert "`held` at (7, 10, 10) is on the edge between beam's face" in rim.record["why"]
    assert "give a point inside the one face to hold" in rim.record["why"]


def test_a_c_ring_is_held_by_a_point_on_its_torus(cae: Any) -> None:
    """mqucifer/print-shop#521: a clip's C-ring, its inside a torus that hugs a curved bar,
    held by a point half way round that torus and pushed at its far end: the torus alone is
    held, fixed every way, and the reply names it, 24 mm across and 6 thick, and says a bar
    holds a ring less. The held face's reaction is the push."""
    answer = cae("load", "held/c-ring.json", "--weight", "0.2", "--at",
                 "2.083778,-11.817693,0", "--toward", "+y", "--over", "2")  # fmt: skip
    assert answer.verdict == "OK", answer.text
    assert ("1 face(s), 497.9 mm², a torus, its ring 24 mm across and 6 thick, turning 300° "
            "round its axis") in answer.text
    assert "held fixed every way, as no bar holds a ring" in answer.text
    assert answer.numbers["reaction_n"] == pytest.approx([0, -0.2 * G, 0], abs=1e-3)


def test_a_beam_bolted_at_its_middle_matches_the_one_piece_beam(cae: Any) -> None:
    """The same beam as two halves, bolted where they meet at x 60: its worst strain and how far
    it moves are the one-piece beam's within 2%, and so is it bonded. The joint carries the
    weight as shear and, by statics, the weight times its distance to the load as a moment,
    which the solve's own balance gives within 0.2%. Its one bolt at the face's middle holds
    that moment about the face's bottom edge, 5 mm away: about 522 / 5 = 104 N."""
    one = cae("load", "load/one.json", "--weight", "1", *TIP)
    two = cae("load", "load/two.json", "--weight", "1", *TIP)
    assert two.verdict == "OK", two.text
    whole, root = one.numbers["parts"]["beam"], two.numbers["parts"]["root"]
    assert root["stretch_pct"] == pytest.approx(whole["stretch_pct"], rel=SAME)
    assert root["across_layers_pct"] == pytest.approx(whole["across_layers_pct"], rel=SAME)
    assert two.numbers["moves_mm"] == pytest.approx(one.numbers["moves_mm"], rel=SAME)
    assert two.numbers["most_moves_mm"] == pytest.approx(one.numbers["most_moves_mm"], rel=SAME)
    # The half past the joint is strained as the whole beam is there, 60 mm from the root.
    assert two.numbers["parts"]["tip"]["stretch_pct"] == pytest.approx(beam_strain(1, 60), rel=0.1)
    joint = two.numbers["joints"]["root+tip"]
    # The weight acts at the middle of its patch, which the beam's end cuts off: a little
    # nearer the root than the place named.
    middle = two.numbers["loads"][0]["middle"][0]
    assert BEAM_L - 4 < middle < BEAM_L
    moment = G * (middle - 60)
    assert joint["statics_force_n"] == pytest.approx([0, 0, -G], abs=1e-4)
    # The patch's middle is within a tenth of a millimetre of the beam's centre line.
    assert joint["statics_moment_nmm"] == pytest.approx([0, moment, 0], abs=1.0)
    assert joint["statics_moment_nmm"][1] == pytest.approx(moment, abs=0.01)
    # The solve's own balance at the joint's nodes is statics, to what its figures are saved at.
    assert joint["force_n"] == pytest.approx(joint["statics_force_n"], abs=0.01)
    assert joint["moment_nmm"] == pytest.approx(joint["statics_moment_nmm"], abs=1.0)
    assert joint["shear_n"] == pytest.approx(G, rel=1e-3)
    assert joint["bending_nmm"] == pytest.approx(moment, rel=2e-3)
    assert joint["bolt_pull_statics_n"] == pytest.approx(moment / (BEAM_T / 2), rel=1e-4)
    assert joint["bolt_pull_n"] == pytest.approx(moment / (BEAM_T / 2), rel=2e-3)
    assert reports.unlike("load", two.numbers) == []
    assert joint["holds_n"] == 500 and joint["holds_from"].startswith("the joint's own figure")
    bonded = cae("load", "load/two-bonded.json", "--weight", "1", *TIP)
    assert bonded.numbers["moves_mm"] == pytest.approx(two.numbers["moves_mm"], rel=1e-6)
    assert "bolts" not in bonded.numbers["joints"]["root+tip"]
    # Glue is a second hold only (mqucifer/print-shop#170): what a glued joint carries has
    # no figure to be read against, so it's unread, never `OK`, and no need passes on it.
    assert bonded.verdict == "UNREAD" and bonded.code == 2, bonded.text
    assert bonded.numbers["joints"]["root+tip"]["glue_unread"] is True
    assert "the bonded joint(s) root+tip carry load" in bonded.record["why"]
    assert "glue is a second hold only" in bonded.record["why"]
    holds = Need("holds", "it holds 1 kg", "request", "holds 1 kg", "bench",
                 "load load/two-bonded.json --weight 1 --at 115,10,10")  # fmt: skip
    assert not needs.judge(holds, bonded.code, bonded.text, bonded.record).passed


#: The sandwich bar, as `make_fixtures.py` draws it (mqucifer/print-shop#524): a PETG core
#: 120 x 20 x 6 along x, held at x 0, and a TPU skin on its top and bottom from x 15, tapering
#: from nothing to 2 mm at x 35; loaded on its end face, at its middle. And TPU's modulus,
#: Prusament TPU 95A's at 100% elongation.
CORE_T, SKIN_T, SKIN_FROM, SKIN_RAMP, BAR_L, TPU_MODULUS = 6.0, 2.0, 15.0, 20.0, 120.0, 8.9
END = ("--at", "120,10,5", "--over", "5")


def skin_at(x: float) -> float:
    """How thick each skin is at `x`, in mm."""
    return float(np.clip((x - SKIN_FROM) / SKIN_RAMP, 0, 1)) * SKIN_T


def sandwich_stiffness(x: float) -> float:
    """The bar's bending stiffness at `x`, E·I in N·mm², by its transformed section: each
    layer's own modulus times its own second moment about the bar's middle, the core's and
    each skin's as thick as it is there."""
    skin = skin_at(x)
    core = MODULUS * BEAM_W * CORE_T**3 / 12
    return core + 2 * TPU_MODULUS * BEAM_W * (skin**3 / 12 + skin * (CORE_T / 2 + skin / 2) ** 2)


def sandwich_moves(force: float, at: float) -> float:
    """How far a force at `at` moves its place, by the unit load: ∫ F·(a − x)² / E·I(x) dx from
    the root, in 12,000 steps."""
    steps = np.linspace(0, at, 12_001)
    middles = (steps[1:] + steps[:-1]) / 2
    stiffness = np.array([sandwich_stiffness(x) for x in middles])
    return float(np.sum(force * (at - middles) ** 2 / stiffness) * at / 12_000)


def test_a_core_and_its_skins_printed_together_bend_as_the_transformed_section_says(
    cae: Any,
) -> None:
    """A stiff PETG core between two soft TPU skins, each pair `"bonded": true`, held at one
    end with 1 kg on the other: one body, each part its own material. The verdict is the PETG
    core's alone, against PETG's limits: TPU is never judged, and its strain is said as
    information (the Sponsor, 2026-12-06), as is its stretch where it's printed onto the core;
    the bond isn't judged.

    Bonded, the skins change the core's reading: the end moves less than the core alone does,
    by the share the transformed section gives, 1.0% (`sandwich_moves` against the core's own),
    within 0.4%; loose, they'd take nothing off it. The loaded place moves as the transformed
    section bends, within the one-piece beam's 6%. Each skin's largest stretch is on its outer
    face, on its taper, and is M·y/(E·I) there, y its outer face's distance from the bar's
    middle, within 5%: both meshes read it alike, and on its own it would carry none. The core
    peaks at its root, where the skins aren't, at the formula's within the one-piece beam's
    10%, as it does alone: that corner of the hold reads higher on each finer mesh, so the two
    peaks aren't compared. `test_where_two_materials_meet_each_part_is_read_by_its_own_
    elements` reads each side's own strain where they meet."""
    answer = cae("load", "load/sandwich.json", "--weight", "1", *END)
    bare = cae("load", "load/sandwich-bare.json", "--weight", "1", *END)
    assert answer.verdict == "OK" and answer.code == 0, answer.text
    assert bare.verdict == "OK", bare.text
    at = answer.numbers["loads"][0]["middle"][0]
    assert at == pytest.approx(BAR_L, abs=0.01)
    assert answer.numbers["moves_mm"] == pytest.approx(sandwich_moves(G, at), rel=0.06)
    # Read as all PETG it would move under a quarter as far, and as all TPU, 37 times as far.
    alone = G * at**3 / (3 * MODULUS * BEAM_W * CORE_T**3 / 12)
    # The band rests on the two reads' mesh errors cancelling: each is about 2% under its formula,
    # the plate's stiffness across the bar's width, and the meshes differ, the bar's sized by
    # its skins. Where it flakes, look at the two meshes' sizes first (proofs: 0.9916 at their
    # own sizes, 0.9899 both at --mesh 1.5, against the section's 0.9900).
    share = answer.numbers["moves_mm"] / bare.numbers["moves_mm"]
    assert share == pytest.approx(sandwich_moves(G, at) / alone, abs=0.004)
    assert share < 0.995, "loose, the skins would take nothing off"
    over, under, core = (answer.numbers["parts"][n] for n in ("over", "under", "core"))
    for skin, face in ((over, CORE_T + 2 * SKIN_T), (under, 0.0)):
        assert skin["material"] == "tpu"
        x, _, z = skin["stretch_at"]
        out = CORE_T / 2 + skin_at(x)
        assert SKIN_FROM < x < SKIN_FROM + SKIN_RAMP + 10, "on its taper, or just past it"
        assert abs(z - (SKIN_T + CORE_T / 2)) == pytest.approx(out, abs=0.5), "its outer face"
        assert abs(face - z) < SKIN_T
        beam = 100 * G * (at - x) * out / sandwich_stiffness(x)
        assert skin["stretch_pct"] == pytest.approx(beam, rel=0.05)
        assert skin["stretch_from_layers_deg"] < 10, "along its length"
        assert (skin["across_limit_pct"], skin["stretch_limit_pct"]) == (None, None)
    assert over["stretch_is"] == "pull" and under["stretch_is"] == "push"
    assert core["material"] == "petg"
    for read, stiffness in ((core, sandwich_stiffness(0)),
                            (bare.numbers["parts"]["core"], MODULUS * BEAM_W * CORE_T**3 / 12)):
        assert read["stretch_pct"] == pytest.approx(
            100 * G * at * (CORE_T / 2) / stiffness, rel=0.1)
        assert read["stretch_at"][0] < 5, "at the root"
    assert (core["across_limit_pct"], core["stretch_limit_pct"]) == (1.0, 5.1)
    for pair, skin in (("core+under", "under"), ("core+over", "over")):
        joint = answer.numbers["joints"][pair]
        assert joint["kind"] == "printed" and joint["printed"] is True
        assert "glue_unread" not in joint
        at_faces = joint["soft_at_faces"][skin]
        assert 0 < at_faces["stretch_pct"] < answer.numbers["parts"][skin]["stretch_pct"]
    assert "it's printed together, `bonded`: one body" in answer.text
    assert "The bond itself isn't judged, as no datasheet says what it holds" in answer.text
    assert "the part under (tpu, its layers stacked along (0, 0, 1)), never judged" in (
        answer.text)
    why = answer.record["why"]
    assert why.startswith("under 1 kg every part judged, core, is within its material's limits")
    assert "in core" in why and "under" not in why.removeprefix("under 1 kg")
    assert "Prusament TPU 95A's datasheet" in answer.text and "Prusament PETG's" in answer.text
    assert "core petg at 1500 MPa, under tpu at 8.9 MPa" in answer.text
    assert reports.unlike("load", answer.numbers) == []


def test_a_core_and_skins_not_printed_together_read_as_separate_parts(cae: Any) -> None:
    """The same bar with its skins only touching the core: each is a part of its own, held to
    the core by nothing, so bending the bar fails at a touching joint. With nothing said
    between them, it isn't read at all, and the reply asks."""
    touching = cae("load", "load/sandwich-touching.json", "--weight", "1", *END)
    assert touching.verdict == "FAIL", touching.text
    for pair in ("core+under", "core+over"):
        assert touching.numbers["joints"][pair]["kind"] == "touching"
    assert "the touching joint core+" in touching.record["why"]
    assert "printed together" not in touching.text
    unnamed = cae("load", "load/sandwich-unnamed.json", "--weight", "1", *END)
    assert unnamed.verdict == "NO ANSWER", unnamed.text
    assert "names no joint between them" in unnamed.record["why"]


def test_a_part_laid_across_its_layers_fails_where_the_same_part_laid_along_them_passes(
    cae: Any,
) -> None:
    """The same beam under 5 kg bends to 1.13% at its root, along its length. Printed flat, its
    layers run along that pull, and 1.13% is within the 5.1% PETG takes in their plane. Printed
    standing on its end, the pull is across its layers, over the 1% they take."""
    along = cae("load", "load/one.json", "--weight", "5", *TIP)
    across = cae("load", "load/across.json", "--weight", "5", *TIP)
    assert along.verdict == "OK" and along.code == 0, along.text
    assert across.verdict == "FAIL" and across.code == 1, across.text
    flat, standing = along.numbers["parts"]["beam"], across.numbers["parts"]["beam"]
    assert flat["stretch_pct"] == pytest.approx(standing["stretch_pct"]), "the same solve"
    assert standing["across_layers_pct"] == pytest.approx(beam_strain(5), rel=0.1)
    assert standing["across_layers_pct"] > standing["across_limit_pct"] == 1.0
    assert flat["across_layers_pct"] < 1.0 < flat["stretch_pct"] < flat["stretch_limit_pct"] == 5.1
    assert standing["stretch_from_layers_deg"] > 80 > 10 > flat["stretch_from_layers_deg"]
    assert "pulled across its layers by" in across.record["why"]
    assert "lay it on the bed so its layers run along this pull" in across.record["why"]
    # Under 1 kg it's 0.23% either way, and both pass.
    assert cae("load", "load/across.json", "--weight", "1", *TIP).verdict == "OK"


def test_a_bolted_joint_with_no_figure_for_its_insert_is_unread_never_ok(cae: Any) -> None:
    """In printed PETG the insert pulls out long before the bolt gives, and no insert has a
    sourced figure. So the same two halves with no `pull_n` on their joint aren't `OK` on the
    bolt's 5092 N: the answer is `UNREAD`, naming the joint and the insert, and a need that
    asks for `OK` fails until the joint gives a figure. Every reading is still there."""
    answer = cae("load", "load/two-unread.json", "--weight", "1", *TIP)
    assert answer.verdict == "UNREAD" and answer.code == 2, answer.text
    why = answer.record["why"]
    assert "the bolted joint(s) root+tip have a pull to hold, 104.4 N a bolt" in why
    assert "the insert m4-heat-set has no pull-out figure" in why and "`pull_n`" in why
    joint = answer.numbers["joints"]["root+tip"]
    assert joint["insert_unread"] is True
    assert joint["holds_n"] == pytest.approx(580 * 8.78) and "ISO 898-1" in joint["holds_from"]
    read = cae("load", "load/two.json", "--weight", "1", *TIP)
    assert read.verdict == "OK" and read.numbers["joints"]["root+tip"]["insert_unread"] is False
    assert joint["bolt_pull_n"] == pytest.approx(read.numbers["joints"]["root+tip"]["bolt_pull_n"])
    command = "load load/two-unread.json --weight 1 --at 115,10,10"
    need = Need("holds", "it holds 1 kg", "request", "holds 1 kg", "bench", command)
    assert not needs.judge(need, answer.code, answer.text, answer.record).passed
    named = Need(
        "holds", "it holds 1 kg", "request", "holds 1 kg", "bench", command, verdicts=["UNREAD"]
    )
    assert not needs.judge(named, answer.code, answer.text, answer.record).passed, "never a pass"


def test_a_bolt_asked_to_hold_more_than_its_joint_s_figure_fails(cae: Any) -> None:
    """The joint's own figure, 60 N a bolt, is under the 108 N its bolt has to hold."""
    answer = cae("load", "load/two-weak.json", "--weight", "1", *TIP)
    assert answer.verdict == "FAIL", answer.text
    assert "worst bolt has to hold" in answer.record["why"]
    assert "over its 60 N" in answer.record["why"]
    assert answer.numbers["joints"]["root+tip"]["holds_from"].startswith("the joint's own figure")


def test_parts_that_dont_meet_face_to_face_are_said_and_nothing_is_solved(cae: Any) -> None:
    for name, said in (
        ("unnamed", "root and tip meet over 200.0 mm²"),
        ("gap", "they're 0.500 mm apart"),
        ("through", "pass through each other where the assembly puts them, by 200.000 mm³"),
    ):
        answer = cae("load", f"load/{name}.json", "--weight", "1", *TIP)
        assert answer.verdict == "NO ANSWER" and said in answer.record["why"], answer.text
    off = cae("load", "load/one.json", "--weight", "1", "--at", "115,10,15")
    assert off.verdict == "NO ANSWER"
    assert "5.000 mm from the assembly's surface" in off.record["why"]
    slides = cae("load", "load/rest.json", "--weight", "1", "--at", "40,30,25", "--toward", "+x")
    assert slides.verdict == "NO ANSWER" and "it would slide" in slides.record["why"]


def test_a_touching_joint_pushes_and_fails_where_its_pulled_or_tipped(cae: Any) -> None:
    """A block standing on a slab, held by nothing. A weight on its top pushes it down through
    the middle of the faces that meet: it holds, needing no friction to speak of. Pulled up, or
    pushed sideways with nothing pressing it down, it comes away."""
    rests = cae("load", "load/rest.json", "--weight", "2", "--at", "30,30,30")
    assert rests.verdict == "OK", rests.text
    joint = rests.numbers["joints"]["slab+block"]
    assert joint["pull_n"] == pytest.approx(-2 * G, rel=1e-3), "a push of the weight"
    assert joint["statics_force_n"] == pytest.approx([0, 0, -2 * G], abs=1e-4)
    assert joint["push_off_faces_mm"] == pytest.approx(0, abs=0.01)
    assert joint["friction_needed"] < 0.01
    assert "which has no limit unless --friction gives one" in rests.text
    up = ("--at", "30,30,30", "--toward", "+z")
    lifted = cae("load", "load/rest-fixed.json", "--weight", "2", *up)
    assert lifted.verdict == "FAIL" and "is pulled apart by" in lifted.record["why"], lifted.text
    side = ("--at", "40,30,25", "--toward", "+x")
    pushed = cae("load", "load/rest-fixed.json", "--weight", "2", *side)
    assert pushed.verdict == "FAIL", pushed.text
    assert "tips open" in pushed.record["why"] or "slides or tips" in pushed.record["why"]


def test_a_table_standing_on_four_legs_shares_its_weight_between_them(cae: Any) -> None:
    """A top on four legs, each bolted, standing free on the floor, with 3 kg at its middle:
    each joint pushes down with about a quarter of the weight, the four together with all of
    it, and statics alone can't say which leg takes what. A leg printed lying down has its
    layers turned with it."""
    answer = cae("load", "load/table.json", "--weight", "3", "--at", "50,50,66")
    assert answer.verdict == "OK", answer.text
    joints = answer.numbers["joints"]
    assert len(joints) == 4 and all("statics_force_n" not in j for j in joints.values())
    pushes = [-j["pull_n"] for j in joints.values()]
    assert sum(pushes) == pytest.approx(3 * G, rel=1e-3), "the four carry all of it"
    assert max(pushes) - min(pushes) < 0.02 * 3 * G / 4, "a quarter each, by symmetry"
    assert answer.numbers["held"] == ["standing on z=0, 4 face(s), 400.0 mm²"]
    assert answer.numbers["reaction_n"] == pytest.approx([0, 0, 3 * G], abs=1e-3)
    assert answer.record["seconds"] < 120
    lying = cae("load", "load/table-lying.json", "--weight", "3", "--at", "50,50,66")
    assert lying.numbers["parts"]["leg1"]["layers"] == pytest.approx([1, 0, 0])
    assert lying.numbers["parts"]["leg2"]["layers"] == pytest.approx([0, 0, 1])


def test_a_need_on_a_load_is_judged_by_its_verdict_and_how_far_it_moves(cae: Any) -> None:
    answer = cae("load", "load/two.json", "--weight", "1", *TIP)

    def need(**more: Any) -> Need:
        command = "load load/two.json --weight 1 --at 115,10,10"
        return Need("holds", "it holds 1 kg", "request", "holds 1 kg", "bench", command, **more)

    assert needs.judge(need(), answer.code, answer.text, answer.record).passed
    stiff = need(number="moves_mm", at_most=1.0)
    read = needs.judge(stiff, answer.code, answer.text, answer.record)
    assert not read.passed and read.value == pytest.approx(answer.numbers["moves_mm"])


# A through-bolt, its washers, its nut and the plastic round it (mqucifer/print-shop#168)

#: The plates, as `make_fixtures.py` draws them: 8 mm thick, a 5.5 mm hole, and an M5 washer
#: 10 mm across (ISO 7089) or an M5 nut bearing on a face 6.9 mm across (ISO 4032).
HOLE, WASHER, NUT_FACE = 5.5, 10.0, 6.9
RING = math.pi / 4 * (WASHER**2 - HOLE**2)
NUT_RING = math.pi / 4 * (NUT_FACE**2 - HOLE**2)
#: Pulled straight up, either side of the bolt, so the weight acts on its axis.
UP = ("--at", "40,20,16", "--at", "60,20,16", "--toward", "+z")
UP_POCKET = ("--at", "40,20,20", "--at", "60,20,20", "--toward", "+z")
ALONG = ("--at", "100,20,12", "--toward", "+x")


def test_a_through_bolt_s_washers_bear_as_the_hand_figure_says(cae: Any) -> None:
    """Two plates joined by one M5 through-bolt, the upper pulled straight up off the lower
    with 20 kg: the bolt holds the weight, and each washer presses it on the ring between the
    5.5 mm hole and its own 10 mm, π/4·(10² − 5.5²) = 54.78 mm²: 3.58 MPa by hand. The joint
    is read from the bolt, the washers and the plastic round each hole, and says which is
    nearest its limit: never from the bolt alone."""
    answer = cae("load", "through/pull.json", "--weight", "20", *UP)
    assert answer.verdict == "OK" and answer.code == 0, answer.text
    joint = answer.numbers["joints"]["lower+upper"]
    assert joint["kind"] == "through"
    assert joint["statics_force_n"] == pytest.approx([0, 0, 20 * G], abs=1e-3)
    # The weight, and a little from the bending the joint's own stiffness leaves in it.
    assert joint["bolt_pull_n"] == pytest.approx(20 * G, rel=0.02)
    assert joint["holds_n"] == pytest.approx(580 * 14.2) and "ISO 898-1" in joint["holds_from"]
    head, nut = joint["bolts"][0]["ends"]
    assert (head["part"], nut["part"]) == ("lower", "upper")
    assert head["under"] == nut["under"] == "washer"
    for end in (head, nut):
        assert end["bears_mm2"] == pytest.approx(RING, rel=1e-4)
        assert end["pressure_mpa"] == pytest.approx(joint["bolt_pull_n"] / RING, rel=1e-4)
        assert end["pressure_mpa"] == pytest.approx(20 * G / RING, rel=0.02), "the hand figure"
        assert (end["pressure_limit_mpa"], end["pressed"]) == (45.0, "across its layers")
        assert (end["hole_mm"], end["hole_length_mm"]) == pytest.approx((HOLE, 8.0))
        assert "wall_pressure_mpa" not in end, "nothing leans on the hole: it's a straight pull"
        # The plastic round the hole, read as any part is, on two meshes.
        around = end["round"]
        assert 0 < around["across_layers_pct"] < 1.0 and 0 < around["stretch_pct"] < 5.1
        assert around["coarse"]["stretch_pct"] == pytest.approx(around["stretch_pct"], rel=0.1)
        assert around["held_mm"] == 2 * WASHER and around["coarse"]["mesh_mm"] > around["mesh_mm"]
    # The washers' pressure and the plastic round a hole are each about 8% of their limits here,
    # and which is the nearer depends on the mesh: the share is the larger of them, and named.
    pressed = head["pressure_mpa"] / 45
    assert pressed <= joint["nearest_share"] < 0.12
    assert joint["gives_first"].startswith(("the plastic round the hole", "the pressure under"))
    assert "the nearest its limit is" in answer.text
    assert "no compressive figure" in answer.text, "what stands in for it is said"
    assert "worst bolt by statics" in answer.text and "the plastic round" in answer.text
    assert reports.unlike("load", answer.numbers) == []
    assert answer.record["seconds"] < 90


def test_a_nut_in_a_pocket_bears_on_its_own_face_and_fails_where_the_bolt_alone_would_pass(
    cae: Any,
) -> None:
    """The same pull with the nut in a hex pocket and no washer under it: it bears on the ring
    between the hole and its 6.9 mm bearing face, 13.63 mm², a quarter of a washer's. Under
    20 kg that's 14.4 MPa, within the 45 PETG takes pressed across its layers, and it's what's
    named as nearest its limit. Under 70 kg it's 50 MPa: the joint fails on the plastic under
    the nut, where the bolt has a twelfth of its 8236 N to hold."""
    answer = cae("load", "through/pull-pocket.json", "--weight", "20", *UP_POCKET)
    assert answer.verdict == "OK", answer.text
    joint = answer.numbers["joints"]["lower+upper"]
    head, nut = joint["bolts"][0]["ends"]
    assert (head["under"], nut["under"]) == ("washer", "nut")
    assert nut["bears_mm2"] == pytest.approx(NUT_RING, rel=1e-3)
    assert nut["pressure_mpa"] == pytest.approx(20 * G / NUT_RING, rel=0.02)
    assert head["pressure_mpa"] == pytest.approx(20 * G / RING, rel=0.02)
    assert "the pressure under the nut m5-nut in its pocket on upper" in joint["gives_first"]
    assert joint["nearest_share"] == pytest.approx(nut["pressure_mpa"] / 45, rel=1e-6)
    heavy = cae("load", "through/pull-pocket.json", "--weight", "70", *UP_POCKET)
    assert heavy.verdict == "FAIL" and heavy.code == 1, heavy.text
    assert "the plastic under the nut m5-nut in its pocket is pressed by" in heavy.record["why"]
    assert "over its 45 MPa" in heavy.record["why"]
    crushed = heavy.numbers["joints"]["lower+upper"]
    assert crushed["bolt_pull_n"] < crushed["holds_n"] / 10, "the bolt alone would pass"
    assert crushed["nearest_share"] > 1
    need = Need(
        "holds", "it holds 70 kg", "request", "holds 70 kg", "bench",
        "load through/pull-pocket.json --weight 70 --at 40,20,20 --at 60,20,20 --toward +z",
    )  # fmt: skip
    assert not needs.judge(need, heavy.code, heavy.text, heavy.record).passed


def test_a_bolt_near_an_edge_tears_out_where_the_same_bolt_further_in_holds(cae: Any) -> None:
    """A lap pulled along with 50 kg, the upper plate printed on its edge: the bolt's shank
    leans on each hole with the whole weight, 12.3 MPa over its 5 mm by the 8 mm of hole.
    With the upper plate's hole 20 mm from its end, the plastic round it holds. With the same
    bolt 5.5 mm from the end, where its washer still sits wholly on the plate, the 2.75 mm of
    plastic between the hole and the edge is pulled across its layers past the 1% it takes:
    it tears out, and the reply says so. Everything else about the two is the same."""
    inner = cae("load", "through/lap-in.json", "--weight", "50", *ALONG)
    edge = cae("load", "through/lap-edge.json", "--weight", "50", *ALONG)
    assert inner.verdict == "OK" and inner.code == 0, inner.text
    assert edge.verdict == "FAIL" and edge.code == 1, edge.text
    why = edge.record["why"]
    assert "in upper: the plastic round the hole is pulled across its layers by" in why
    assert "it tears out there" in why and "further from the edge" in why
    assert "; and " not in why, "nothing else fails"
    held, torn = (a.numbers["joints"]["lower+upper"] for a in (inner, edge))
    for joint in (held, torn):
        assert joint["shear_n"] == pytest.approx(50 * G, rel=1e-3)
        for end in joint["bolts"][0]["ends"]:
            assert end["wall_pressure_mpa"] == pytest.approx(50 * G / (5 * 8), rel=1e-3)
            assert (end["wall_limit_mpa"], end["wall_pressed"]) == (14.0, "along its layers")
            assert end["pressure_mpa"] < 2, "its washers carry next to nothing"
    far, near = held["bolts"][0]["ends"][1]["round"], torn["bolts"][0]["ends"][1]["round"]
    assert near["across_layers_pct"] > 1.0 > far["across_layers_pct"]
    assert near["coarse"]["across_layers_pct"] > 1.0, "on both meshes"
    assert near["across_at"][0] == pytest.approx(40, abs=1.5), "at the plate's end"
    assert near["across_layers_pct"] > 2 * far["across_layers_pct"]
    # The lower plate's hole is far from any edge in both, and reads the same.
    below = [j["bolts"][0]["ends"][0]["round"]["across_layers_pct"] for j in (held, torn)]
    assert below[0] == pytest.approx(below[1], rel=0.05) and max(below) < 1.0
    assert "the plastic round the hole in upper" in torn["gives_first"]
    assert torn["nearest_share"] > 1 > held["nearest_share"]


def test_a_through_bolt_with_no_hole_to_pass_through_is_said_and_nothing_is_solved(
    cae: Any,
) -> None:
    answer = cae("load", "through/pull-no-hole.json", "--weight", "20", "--at", "40,20,16")
    assert answer.verdict == "NO ANSWER" and answer.code == 2, answer.text
    assert "in upper, no round hole has its axis through that point" in answer.record["why"]
    assert "passes right through both parts" in answer.record["why"]
    assert answer.record["seconds"] < 10


# A bore that lies level on the bed (mqucifer/print-shop#237)

#: Its half gap, 47°, and the peak's point that puts.
RISES = math.radians(47)
POINT = HOLE / 2 / math.cos(RISES)
LEVEL = ("--at", "10,15,20", "--mesh", "6")


def peak_takes(outer: float) -> float:
    """What the peak takes from the ring out to `outer` across, by summing it in thin rings."""
    edges = np.linspace(HOLE / 2, min(outer / 2, POINT), 20_001)
    r = (edges[:-1] + edges[1:]) / 2
    open_either_side = RISES - np.arccos(HOLE / 2 / r)
    return float((2 * r * open_either_side * np.diff(edges)).sum())


def test_a_peaked_bore_s_washers_and_shank_bear_on_what_s_there(cae: Any) -> None:
    """`load` answered `NO ANSWER`, a slot's end. Each washer's seat is its ring less the peak's
    cut, and the shank that leans at the peak's point has 1 - sin 47° of the round's bearing."""
    answer = cae("load", "peak/peaked.json", "--weight", "5", *LEVEL)
    assert answer.verdict == "OK", answer.text
    joint = answer.numbers["joints"]["one+two"]
    seat = RING - peak_takes(WASHER)
    assert seat < RING - 1
    head, nut = joint["bolts"][0]["ends"]
    for end in (head, nut):
        assert end["bears_mm2"] == pytest.approx(seat, rel=1e-4)
        assert (end["ring_mm2"], end["seat_mm2"]) == pytest.approx((RING, seat), rel=1e-5)
        assert end["pressure_mpa"] == pytest.approx(joint["bolt_pull_n"] / seat, rel=1e-4)
        assert end["pressure_limit_mpa"] == 14.0, "the limit it always had"
        assert end["peak"]["toward"] == pytest.approx([0, 0, 1], abs=1e-6)
    toward, away = 5 * 20 * (1 - math.sin(RISES)), 5 * 20
    assert head["wall_bears_mm2"] == pytest.approx(toward, rel=1e-3)
    assert nut["wall_bears_mm2"] == pytest.approx(away, rel=1e-3)
    assert head["wall_pressure_mpa"] == pytest.approx(5 * G / toward, rel=2e-3)
    assert head["round"]["wall_share"] == pytest.approx(1 - math.sin(RISES), rel=0.08)
    # The shear is on the stretch's half less the peak (mqucifer/print-shop#245).
    assert head["sheared_mm2"] == pytest.approx(HOLE / 2 * 20 * (math.pi - 2 * RISES), rel=0.08)
    assert nut["sheared_mm2"] == pytest.approx(math.pi * HOLE / 2 * 20, rel=0.06)
    assert "the half leant on, less the peak, of the 20.00 mm" in answer.text
    assert answer.text.count("less the peak, of the") == 1, "the lean away from it loses nothing"
    assert "peaked, 5.500 mm across" in answer.text
    assert "for a lean 0° from its point" in answer.text
    assert reports.unlike("load", answer.numbers) == []


def test_a_nut_s_seat_cut_by_the_peak_is_pressed_over_what_s_left(cae: Any) -> None:
    """It read round, then failed: the nut on 12.1 of its ring's 13.6 mm². That area is its
    seat, and its pressure is held to the same 14 MPa: 4.0 under 5 kg, and over under 20."""
    seat = NUT_RING - peak_takes(NUT_FACE)
    answer = cae("load", "peak/slot.json", "--weight", "5", *LEVEL)
    assert answer.verdict == "OK", answer.text
    head, nut = answer.numbers["joints"]["one+two"]["bolts"][0]["ends"]
    assert "peak" not in head and head["bears_mm2"] == pytest.approx(RING, rel=1e-3)
    assert nut["bears_mm2"] == pytest.approx(seat, rel=1e-3)
    assert seat == pytest.approx(12.1, abs=0.1)
    assert nut["hole_length_mm"] == pytest.approx(10), "the stretch as far as the slot"
    assert nut["round"]["wall_share"] == pytest.approx(1, rel=0.05), "the same stretch"
    assert nut["sheared_mm2"] == pytest.approx(half_wall(10), rel=0.06), "none past the slot"
    heavy = cae("load", "peak/slot.json", "--weight", "20", *LEVEL)
    assert heavy.verdict == "FAIL", heavy.text
    assert "the plastic under the nut m5-nut in its pocket is pressed by" in heavy.record["why"]
    assert "over its 14 MPa" in heavy.record["why"] and "overhangs" not in heavy.record["why"]


@pytest.mark.parametrize("name", ["end", "groove", "d", "flat", "short", "split"])
def test_what_is_no_peaked_bore_is_still_refused_by_load(cae: Any, name: str) -> None:
    """A slot's end, a half-round groove, a D, a peak at 44°, one short of its point, and a D
    cut in two whose arcs add up past 360°."""
    answer = cae("load", f"peak/{name}.json", "--weight", "5", *LEVEL)
    assert answer.verdict == "NO ANSWER" and answer.code == 2, answer.text
    assert "in two, the round face there doesn't go all the way round" in answer.record["why"]
    if name == "flat":
        assert "flatter than 45°" in answer.record["why"]


@pytest.mark.parametrize("name", ["edge", "notched"])
def test_a_peaked_bore_s_seat_cut_by_anything_else_still_fails(cae: Any, name: str) -> None:
    answer = cae("load", f"peak/{name}.json", "--weight", "5", *LEVEL)
    assert answer.verdict == "FAIL", answer.text
    assert "in two: the washer m5-washer under the nut sits on" in answer.record["why"]
    assert "less the peak's cut: it overhangs an edge or a step" in answer.record["why"]


# A through-bolt in a drop-in channel (mqucifer/print-shop#302)

#: Pulled apart along the bolt, pushed across it sideways, and pushed down, at the second
#: half's far end, on the bolt's axis or under it.
CHANNEL_APART = ("--weight", "5", "--at", "40,15,10", "--toward", "+x", "--mesh", "6")
CHANNEL_ASIDE = ("--weight", "2", "--at", "40,15,10", "--toward", "+y", "--mesh", "6")
CHANNEL_DOWN = ("--weight", "2", "--at", "40,15,10", "--toward", "-z", "--mesh", "6")


def channel_seat() -> float:
    """A washer's ring on a channel's wall less the channel's cut, by summing thin rings: at r
    from the axis, its walls half the hole's width either side of the open way take
    2 asin(R/r) of the ring."""
    edges = np.linspace(HOLE / 2, WASHER / 2, 200_001)
    r = (edges[:-1] + edges[1:]) / 2
    return float(((2 * math.pi - 2 * np.arcsin(HOLE / 2 / r)) * r * np.diff(edges)).sum())


def test_load_clamps_two_halves_through_a_bolt_in_a_drop_in_channel(cae: Any) -> None:
    """`load` read a drop-in channel as a slot's end. Declared, its bolt clamps the two walls:
    pulled apart with 5 kg, each washer presses 40.62 mm² of its wall, the ring less the
    channel's cut, and nothing pushes the shank toward the open side, which the reply says
    carries nothing. Pushed sideways, the shank leans on half its round, 5 x 8 / 2 mm²."""
    seat = channel_seat()
    apart = cae("load", "channel/joined.json", *CHANNEL_APART)
    assert apart.verdict == "OK" and apart.code == 0, apart.text
    joint = apart.numbers["joints"]["left+right"]
    assert joint["bolt_pull_n"] == pytest.approx(5 * G, rel=0.1)
    head, nut = joint["bolts"][0]["ends"]
    assert (head["part"], nut["part"]) == ("left", "right")
    for end in (head, nut):
        assert end["under"] == "washer" and end["ring_mm2"] == pytest.approx(RING, rel=1e-9)
        assert end["seat_mm2"] == pytest.approx(seat, rel=1e-6)
        assert end["bears_mm2"] == pytest.approx(seat, rel=1e-4)
        assert end["pressure_mpa"] == pytest.approx(joint["bolt_pull_n"] / seat, rel=1e-4)
        assert end["channel"] == {"toward": [0, 0, 1], "round_deg": pytest.approx(180),
                                  "open_mm": pytest.approx(HOLE)}  # fmt: skip
        assert end["toward_open_n"] == pytest.approx(0, abs=0.05)
        assert "wall_pressure_mpa" not in end, "a straight pull"
    assert apart.text.count("carries nothing: the shank is not pushed toward it") == 2
    assert "bears on the head's wall at x=12" in apart.text
    assert "bears on the nut's wall at x=28" in apart.text
    assert reports.unlike("load", apart.numbers) == []
    aside = cae("load", "channel/joined.json", *CHANNEL_ASIDE)
    assert aside.verdict == "OK", aside.text
    for end in aside.numbers["joints"]["left+right"]["bolts"][0]["ends"]:
        assert end["wall_bears_mm2"] == pytest.approx(5 * 8 / 2, rel=1e-4)
        assert end["wall_pressure_mpa"] == pytest.approx(2 * G / 20, rel=2e-3)
        assert end["round"]["wall_share"] == pytest.approx(0.5, rel=0.05)
        assert end["sheared_mm2"] == pytest.approx(math.pi / 2 * HOLE / 2 * 8, rel=0.05)
        assert end["toward_open_n"] == pytest.approx(0, abs=0.05)
    assert "the channel leaves 50.0% for a lean 90° from its open side" in aside.text


def test_a_channel_s_open_side_carries_nothing(cae: Any) -> None:
    """Pushed down at the second half's end, its channel moves down off the bolt: the shank
    is pushed toward that channel's open side with the whole 2 kg, which nothing holds. The
    first half's shank presses its round's bottom, all of it."""
    answer = cae("load", "channel/joined.json", *CHANNEL_DOWN)
    assert answer.verdict == "FAIL" and answer.code == 1, answer.text
    why = answer.record["why"]
    assert "in right: the shank is pushed toward the channel's open side by 19.6 N" in why
    assert "nothing there holds it" in why and "; and " not in why
    joint = answer.numbers["joints"]["left+right"]
    assert joint["gives_first"] == "the shank pushed toward the channel's open side in right"
    head, nut = joint["bolts"][0]["ends"]
    assert nut["toward_open_n"] == pytest.approx(2 * G, rel=1e-3)
    assert head["toward_open_n"] == 0 and head["wall_bears_mm2"] == pytest.approx(5 * 8)
    assert "wall_pressure_mpa" not in nut, "nothing's left to lean on its round"
    assert reports.unlike("load", answer.numbers) == []


def test_a_channel_s_wall_too_narrow_for_its_washer_fails_naming_the_wall(cae: Any) -> None:
    """The second half 9 mm wide, its end the nut's wall, under a washer 10 mm across."""
    answer = cae("load", "channel/narrow.json", *CHANNEL_APART[:2], "--at", "28,15,4",
                 *CHANNEL_APART[4:])  # fmt: skip
    assert answer.verdict == "FAIL", answer.text
    why = answer.record["why"]
    assert "in right: the washer m5-washer under the nut sits on 37.7 mm² of the part" in why
    assert "less the channel's cut, on the nut's wall at x=28: it overhangs an edge" in why


def test_a_channel_with_no_declaration_is_still_refused_by_load(cae: Any) -> None:
    answer = cae("load", "channel/undeclared.json", *CHANNEL_APART)
    assert answer.verdict == "NO ANSWER" and answer.code == 2, answer.text
    assert (
        "in left, the round face there doesn't go all the way round: a slot's end, not a hole"
    ) in answer.record["why"]
    assert answer.record["seconds"] < 10


# The shank's shear, on its own stretch of the bore (mqucifer/print-shop#245)

#: Beside where the blocks meet, so the bolt has the shear and little pull.
NEAR_MEET = ("--weight", "20", "--at", "18,15,20", "--over", "1.5", "--mesh", "6")


def half_wall(length: float) -> float:
    """The half of a hole's round wall a shank leans on."""
    return math.pi * HOLE / 2 * length


def test_a_bolt_s_shear_is_only_on_its_own_stretch_of_the_bore(cae: Any) -> None:
    """The second block's bore runs x 20 to 30 to the nut's slot and on from 34.9 for the bolt's
    tip. The shear was on both, and the plastic round it read 0.228% across its layers at the
    seat. On the stretch alone it's 0.284%, in the stretch, and lengthening what's past the
    slot doesn't move the wall that takes it."""
    answer = cae("load", "shear/round-slot.json", *NEAR_MEET)
    assert answer.verdict == "OK", answer.text
    one, two = answer.numbers["joints"]["one+two"]["bolts"][0]["ends"]
    assert two["round"]["across_layers_pct"] == pytest.approx(0.284, rel=0.1)
    assert two["round"]["across_layers_pct"] > 0.26, "0.228 with the far stretch loaded"
    assert 20 < two["round"]["across_at"][0] < 30
    assert two["hole_length_mm"] == pytest.approx(10)
    assert two["sheared_mm2"] == pytest.approx(half_wall(10), rel=0.06)
    assert one["sheared_mm2"] == pytest.approx(half_wall(20), rel=0.06)
    assert two["wall_pressure_mpa"] == pytest.approx(20 * G / (5 * 10), rel=1e-3), "as it was"
    assert "and none past them, as joints.one+two.bolts.0.ends.1.sheared_mm2" in answer.text
    assert reports.unlike("load", answer.numbers) == []
    longer = cae("load", "shear/longer.json", *NEAR_MEET)
    further = longer.numbers["joints"]["one+two"]["bolts"][0]["ends"][1]
    assert further["sheared_mm2"] == pytest.approx(two["sheared_mm2"], rel=0.02)


def test_where_shear_rules_a_bore_past_the_slot_doesn_t_hide_the_tear(cae: Any) -> None:
    """4 mm of bore to a washer's slot, 11 mm past it, 5.2 mm above the bottom. With 20 kg the
    plastic round it was 0.31% across its layers and `OK`, the nearest limit all the same. With
    the shear on the 4 mm it's 1.19% of 1%: it tears out."""
    at = ("--at", "19,15,20", "--over", "1.5", "--mesh", "6")
    answer = cae("load", "shear/tears.json", "--weight", "20", *at)
    assert answer.verdict == "FAIL", answer.text
    why = answer.record["why"]
    assert "in two: the plastic round the hole is pulled across its layers by" in why
    assert "; and " not in why, "nothing else fails"
    joint = answer.numbers["joints"]["one+two"]
    assert "the plastic round the hole in two" in joint["gives_first"]
    near = joint["bolts"][0]["ends"][1]["round"]
    assert near["across_layers_pct"] == pytest.approx(1.19, rel=0.1)
    assert near["coarse"]["across_layers_pct"] > 1.0, "on both meshes"
    assert 20 < near["across_at"][0] < 24


def test_a_counterbore_at_the_head_still_isn_t_wall(cae: Any) -> None:
    """With no far stretch, and the head sunk 4 mm: 16 mm of bore, and no more."""
    answer = cae("load", "shear/sunk.json", *NEAR_MEET)
    assert answer.verdict == "OK", answer.text
    one, two = answer.numbers["joints"]["one+two"]["bolts"][0]["ends"]
    assert one["hole_length_mm"] == pytest.approx(16)
    assert one["sheared_mm2"] == pytest.approx(half_wall(16), rel=0.06)
    assert two["sheared_mm2"] == pytest.approx(half_wall(20), rel=0.06)


# A tapered dovetail, its latch and the lift (mqucifer/print-shop#170)

#: The bars, as `make_fixtures.py` draws them: the lower 30 x 20 x 70 with the socket in it, the
#: upper 30 x 12 from z 30 to 110 with the tail on it, lapped on the plane y 0 from z 30 to 70.
#: The tail is 6 mm proud, 6 mm wide at its neck at its tip and 10 at its top, and 2 mm wider a
#: side at its far face. A flank leans 2 mm in 40 down the slide and 2 in 6 into the socket, so
#: its share along the slide is 12 / |(240, 80, 12)|.
TAPER = 12 / math.hypot(240, 80, 12)
JOINT = "upper+lower"
ON_TOP = ("--at", "0,6,110")
UPWARD = (*ON_TOP, "--toward", "+z")
ON_ARM = ("--at", "0,62,110")
#: The latch's tab: 5 mm wide and 1.2 thick, its hook 0.6 into the window, its face 0.4 off
#: the lower bar. What it holds acts on the catch's middle, 1.3 mm off the tab's own.
TAB_W, TAB_T, HOOK_IN, TAB_OFF = 5.0, 1.2, 0.6, 0.4 + 1.2 / 2 + 0.6 / 2
#: The lower bar with its socket and its latch's window, in mm³: the socket is 6 deep and
#: its width at the neck and at the far face average 10 between them over its 40 mm.
LOWER_MM3 = 30 * 20 * 70 - 6 * 10 * 40 - 7 * 1.2 * 2.7
DENSITY = 1.27


def driven_out(why: str) -> tuple[float, str]:
    """The force a reply says drives a tail out of its seat, in N, and which way."""
    found = re.search(r"drives the tail out of its seat by (\S+) N, ([+-][xyz]),", why)
    assert found, why
    return float(found.group(1)), found.group(2)


def flanks(joint: dict[str, Any]) -> list[dict[str, Any]]:
    """A dovetail's two leaning flanks, of its faces."""
    return [f for f in joint["faces"] if abs(f["normal"][0]) > 0.9]


def test_a_weight_that_seats_a_tapered_dovetail_holds_with_every_flank_pushing(cae: Any) -> None:
    """5 kg on the upper bar drives its tail down the taper into its seat, by the weight. Its
    faces only push, and together they're what the joint carries: the seat under the tail's
    tip takes most of the weight, being square to the slide, and both flanks, the socket's
    floor and the lap faces push too, holding the bars' offset. The tail's neck and the
    socket's walls are then read under those pushes, each part by itself."""
    answer = cae("load", "dovetail/seat.json", "--weight", "5", *ON_TOP)
    assert answer.verdict == "OK" and answer.code == 0, answer.text
    joint = answer.numbers["joints"][JOINT]
    assert (joint["kind"], joint["slides"]) == ("dovetail", "-z")
    assert joint["statics_force_n"] == pytest.approx([0, 0, 5 * G], abs=1e-3)
    assert joint["drive_n"] == pytest.approx(5 * G, rel=1e-3), "into its seat, by the weight"
    assert (joint["opens"], joint["latched"]) == (False, False)
    faces = joint["faces"]
    assert sorted(f["kind"] for f in faces) == ["flank"] * 5 + ["seat"]
    assert all(f["push_n"] > 0 and f["pressure_mpa"] > 0 for f in faces), "every one pushes"
    assert len(flanks(joint)) == 2 and all(f["kind"] == "flank" for f in flanks(joint))
    # The pushes, each square to its face and into the tail, are what the joint carries.
    carried = -np.sum([np.array(f["normal"]) * f["push_n"] for f in faces], axis=0)
    assert carried == pytest.approx(joint["force_n"], abs=0.05)
    (seat,) = (f for f in faces if f["kind"] == "seat")
    assert seat["normal"] == pytest.approx([0, 0, -1], abs=1e-6)
    assert seat["area_mm2"] == pytest.approx(48.0, rel=1e-3), "(6 + 10) / 2 x 6 at its tip"
    assert 0.85 * 5 * G < seat["push_n"] < 5 * G
    for piece, part in ((joint["neck"], "upper"), (joint["walls"], "lower")):
        assert piece["part"] == part
        assert 0 < piece["across_layers_pct"] < 1.0 and 0 < piece["stretch_pct"] < 5.1
        assert piece["coarse"]["mesh_mm"] > piece["mesh_mm"]
    assert 0 < joint["nearest_share"] < 0.2
    assert "the nearest its limit is" in answer.text
    assert "no glue and no friction" in answer.text, "what it leaves out is said"
    assert "faces on the coarser mesh: they balance" in answer.text
    assert "faces by statics: they balance" in answer.text
    assert reports.unlike("load", answer.numbers) == []
    assert answer.record["seconds"] < 120


def test_the_reverse_load_on_a_dovetail_with_no_latch_fails_naming_the_unseating_force(
    cae: Any,
) -> None:
    """The same joint with the upper bar pulled up: that's the way its tail came in, and no
    face of it pushes back that way. With no latch it fails, naming the 49 N, and says only
    friction or glue would hold it: neither is counted. Nothing is read under a load the
    joint doesn't hold."""
    answer = cae("load", "dovetail/seat.json", "--weight", "5", *UPWARD)
    assert answer.verdict == "FAIL" and answer.code == 1, answer.text
    why = answer.record["why"]
    newtons, way = driven_out(why)
    assert newtons == pytest.approx(5 * G, abs=0.02) and way == "+z"
    assert "it has no latch: only friction or glue would hold it" in why
    assert "neither is counted" in why
    joint = answer.numbers["joints"][JOINT]
    assert joint["drive_n"] == pytest.approx(-5 * G, rel=1e-3)
    assert joint["opens"] is True and joint["latched"] is False
    assert np.linalg.norm(joint["left_n"]) == pytest.approx(5 * G, rel=0.05)
    assert "neck" not in joint and "walls" not in joint and "latch" not in joint
    assert reports.unlike("load", answer.numbers) == []


def test_a_latch_is_read_against_the_unseating_force_and_holds(cae: Any) -> None:
    """The same pull, 0.5 kg, with a tab on the upper bar whose hook sits 0.2 mm under a
    ledge in the lower: the catch is found from the two parts' own faces, 5 x 0.6 mm. The
    latch holds what draws the tail out, and a little more that the flanks add as the bars'
    offset pushes them. Its tab is then solved with that pull on its hook: pulled along, and
    bent by the hook's 1.3 mm offset, ε = F/(E·w·t) + F·e·(t/2)/(E·w·t³/12)."""
    answer = cae("load", "dovetail/latch.json", "--weight", "0.5", *UPWARD)
    assert answer.verdict == "OK" and answer.code == 0, answer.text
    joint = answer.numbers["joints"][JOINT]
    drawn = 0.5 * G
    assert joint["drive_n"] == pytest.approx(-drawn, rel=1e-3)
    assert (joint["opens"], joint["latched"]) == (False, True)
    latch = joint["latch"]
    assert latch["on"] == "upper"
    assert latch["catch_mm2"] == pytest.approx(TAB_W * HOOK_IN, rel=1e-6)
    assert latch["catch_at"] == pytest.approx([0, -HOOK_IN / 2, 12], abs=1e-6)
    assert latch["play_mm"] == pytest.approx(0.2, abs=1e-6)
    assert drawn <= latch["holds_n"] < 1.1 * drawn
    assert latch["pressure_mpa"] == pytest.approx(latch["holds_n"] / (TAB_W * HOOK_IN))
    tab = latch["tab"]
    section, inertia = TAB_W * TAB_T, TAB_W * TAB_T**3 / 12
    by_hand = 100 * latch["holds_n"] / MODULUS * (1 / section + TAB_OFF * TAB_T / 2 / inertia)
    assert tab["stretch_pct"] == pytest.approx(by_hand, rel=0.3) and tab["stretch_is"] == "pull"
    assert tab["coarse"]["stretch_pct"] == pytest.approx(by_hand, rel=0.3)
    assert tab["across_layers_pct"] < 1.0 and tab["thickness_mm"] == pytest.approx(TAB_T)
    assert "its latch, a tab on upper, catches lower over 3.00 mm²" in answer.text
    assert "its latch holding" in answer.text, "on the coarser mesh and by statics too"
    assert reports.unlike("load", answer.numbers) == []
    assert answer.record["seconds"] < 120


def test_a_latch_s_tab_is_read_across_its_layers(cae: Any) -> None:
    """Under 1.5 kg the tab is stretched 1.5% along its length. With its bar printed lap
    face down, that's along its layers, and it holds. With the bar printed standing, the
    tab's length is across its layers, over the 1% they take: it fails, on both meshes."""
    lying = cae("load", "dovetail/latch.json", "--weight", "1.5", *UPWARD)
    standing = cae("load", "dovetail/latch-standing.json", "--weight", "1.5", *UPWARD)
    assert lying.verdict == "OK", lying.text
    assert standing.verdict == "FAIL" and standing.code == 1, standing.text
    assert "'s tab is pulled across its layers by" in standing.record["why"]
    assert "the tab's length runs along its layers" in standing.record["why"]
    flat, upright = (a.numbers["joints"][JOINT]["latch"]["tab"] for a in (lying, standing))
    assert flat["stretch_pct"] == pytest.approx(upright["stretch_pct"]), "the same solve"
    assert upright["across_layers_pct"] > 1.0 and upright["coarse"]["across_layers_pct"] > 1.0
    assert flat["across_layers_pct"] < 1.0 < flat["stretch_pct"] < 5.1
    assert "the latch's tab" in standing.numbers["joints"][JOINT]["gives_first"]


def test_a_taper_pointing_the_wrong_way_for_its_load_fails(cae: Any) -> None:
    """The same bars with the tail widest at its foot: it goes in upward, so the weight on
    its bar drives it back out, and nothing holds it. And a file that says a tail goes in a
    way its own faces lean against is refused before anything is solved."""
    answer = cae("load", "dovetail/wrong.json", "--weight", "5", *ON_TOP)
    assert answer.verdict == "FAIL" and answer.code == 1, answer.text
    newtons, way = driven_out(answer.record["why"])
    assert newtons == pytest.approx(5 * G, abs=0.02) and way == "-z"
    assert "point the taper so that this load seats it" in answer.record["why"]
    joint = answer.numbers["joints"][JOINT]
    assert joint["slides"] == "+z" and joint["drive_n"] == pytest.approx(-5 * G, rel=1e-3)
    lied = cae("load", "dovetail/lied.json", "--weight", "5", *ON_TOP)
    assert lied.verdict == "NO ANSWER" and lied.code == 2, lied.text
    assert "against the way the file says the tail slides in, +z" in lied.record["why"]
    assert "the tail could never have gone in that way" in lied.record["why"]
    assert lied.record["seconds"] < 10


def test_a_tail_seated_on_its_flanks_alone_pushes_them_as_a_wedge_does(cae: Any) -> None:
    """With the socket 1 mm deeper than the tail is long, nothing is under the tail's tip:
    it's seated on its two flanks, and they alone have a share along the slide. So their
    pushes add up to the weight over the taper's slope, about 21 times it, whatever else
    the joint carries: 2 kg puts 207 N on each."""
    answer = cae("load", "dovetail/wedge.json", "--weight", "2", *ON_TOP)
    assert answer.verdict == "OK", answer.text
    joint = answer.numbers["joints"][JOINT]
    # The tip is 1 mm clear of the socket's floor: a seat with that much play
    # (mqucifer/print-shop#188). The tail slides a quarter of a mm down its taper as the
    # flanks are pressed, short of closing it, so nothing under it bears.
    seats = [f for f in joint["faces"] if f["kind"] == "seat"]
    assert all(f["play_mm"] == pytest.approx(1.0, abs=1e-6) for f in seats)
    assert all(f["push_n"] == 0 and f["closed_mm"] < 0.5 for f in seats), "no seat bears"
    assert all(f["play_mm"] == 0 for f in joint["faces"] if f["kind"] == "flank")
    left, right = flanks(joint)
    assert left["push_n"] + right["push_n"] == pytest.approx(joint["drive_n"] / TAPER, rel=1e-3)
    assert left["push_n"] == pytest.approx(2 * G / (2 * TAPER), rel=0.01)
    assert left["push_n"] == pytest.approx(right["push_n"], rel=0.01)
    assert abs(left["normal"][2]) == pytest.approx(TAPER, rel=1e-3)
    # The wedge spreads the socket: its walls are what's nearest their limit.
    assert joint["walls"]["across_layers_pct"] > joint["neck"]["across_layers_pct"]


def test_a_tail_s_neck_printed_the_wrong_way_fails_across_its_layers(cae: Any) -> None:
    """30 kg at the end of an arm on the upper bar seats the tail and levers its top off the
    lap face, so the tail hangs by its neck there, pulled off its bar. Printed lap face down,
    the tail is built up from that face layer on layer, and the pull is across them: over
    1%, on both meshes, and nothing else fails. Printed on its side, the same pull runs
    along its layers, and the same joint holds."""
    across = cae("load", "dovetail/neck-across.json", "--weight", "30", *ON_ARM)
    along = cae("load", "dovetail/neck-along.json", "--weight", "30", *ON_ARM)
    assert across.verdict == "FAIL" and across.code == 1, across.text
    assert along.verdict == "OK" and along.code == 0, along.text
    why = across.record["why"]
    assert "the tail's neck, in upper is pulled across its layers by" in why
    assert "lay the part so its layers run along this pull" in why
    assert "; and " not in why, "nothing else fails"
    wrong, right = (a.numbers["joints"][JOINT] for a in (across, along))
    assert wrong["neck"]["across_layers_pct"] > 1.0
    assert wrong["neck"]["coarse"]["across_layers_pct"] > 1.0, "on both meshes"
    assert wrong["neck"]["across_at"][2] > 60, "at the tail's top, where it's levered off"
    assert right["neck"]["across_layers_pct"] < 1.0
    assert right["neck"]["stretch_pct"] == pytest.approx(wrong["neck"]["stretch_pct"])
    assert 1.0 < right["neck"]["stretch_pct"] < 5.1, "the same pull, along its layers"
    assert "the tail's neck, in upper, pulled across its layers" in wrong["gives_first"]
    assert wrong["nearest_share"] > 1 > right["nearest_share"]
    # The weight seats it harder than the levered flanks squeeze it out, so its faces hold.
    assert wrong["drive_n"] == pytest.approx(30 * G, rel=1e-3) and wrong["opens"] is False
    assert all(f["pressure_mpa"] < f["pressure_limit_mpa"] for f in right["faces"])


def test_lifted_by_its_upper_part_the_lower_hangs_by_its_own_weight_on_the_latch(
    cae: Any,
) -> None:
    """Lifted by the upper bar, the lower one hangs from its dovetail, pulled the way the
    tail slides out, by its own weight: its solid volume, 39,577 mm³ by hand, at Prusament
    PETG's 1.27 g/cm³, so 50.3 g and 0.493 N. The latch holds that, and the same joint
    with no latch drops it."""
    answer = cae("load", "dovetail/latch.json", "--lift", "upper")
    assert answer.verdict == "OK" and answer.code == 0, answer.text
    grams = LOWER_MM3 * DENSITY / 1000
    weight = grams / 1000 * G
    assert answer.numbers["lift"] == "upper"
    (hangs,) = answer.numbers["loads"]
    assert hangs["part"] == "lower"
    assert hangs["volume_mm3"] == pytest.approx(LOWER_MM3, rel=1e-5)
    assert hangs["grams"] == pytest.approx(grams, rel=1e-5)
    assert answer.numbers["force_n"] == pytest.approx(weight, rel=1e-5)
    assert answer.numbers["weight_kg"] == pytest.approx(grams / 1000, rel=1e-5)
    assert answer.numbers["reaction_n"] == pytest.approx([0, 0, weight], abs=1e-4)
    assert answer.numbers["held"][0].startswith("fixed to z=110"), "the upper bar's top"
    joint = answer.numbers["joints"][JOINT]
    assert joint["statics_force_n"] == pytest.approx([0, 0, -weight], abs=1e-4)
    assert joint["drive_n"] == pytest.approx(-weight, rel=1e-3), "the way the tail slides out"
    assert joint["latched"] is True
    assert weight <= joint["latch"]["holds_n"] < 1.1 * weight
    assert "lifted by upper" in answer.text and "the assembly's own `held` set aside" in answer.text
    assert '"Density [g/cm3] 1.27", by ISO 1183' in answer.text, "the density's source"
    assert "hangs by its own weight" in answer.text
    assert reports.unlike("load", answer.numbers) == []
    dropped = cae("load", "dovetail/seat.json", "--lift", "upper")
    assert dropped.verdict == "FAIL" and "it has no latch" in dropped.record["why"]
    assert dropped.numbers["joints"][JOINT]["drive_n"] < 0


# A dovetail with play (mqucifer/print-shop#188)

#: The blocks, as `make_fixtures.py` draws them: a square tail 20 x 20 and 20 long under a
#: block 40 x 40 x 20, in a socket in a block 40 x 40 x 80 whose walls are `SLIP` clear of it,
#: or `LOOSE`; a slender tab, its hook `LATCH_PLAY` under its ledge, near the +x edge or at the
#: middle. A push at the upper block's -x side near its top.
SLIP, LOOSE, LATCH_PLAY = 0.15, 1.5, 0.2
AT_SIDE = ("--at", "-20,0,98", "--toward", "+x")


def played(joint: dict[str, Any]) -> list[dict[str, Any]]:
    """A dovetail's faces with play, of its faces."""
    return [f for f in joint["faces"] if f["play_mm"] > 0]


def test_lifted_by_a_latch_off_its_middle_the_lower_tilts_till_its_flanks_close(cae: Any) -> None:
    """mqucifer/print-shop#188's lift. The lower block hangs from a slender latch 14 mm and
    15 mm off the joint's middle, the tail's flanks 0.15 mm clear of its socket. Read with only
    the faces drawn touching, the seat beside the latch levered against it and the latch held
    9.5 N of a 1.5 N block: its tab failed across its layers. Read as a print takes it, the
    lower drops by the latch's own 0.2 mm of play, its seats come away, and it tilts on the
    latch until its flanks close: the latch holds the block's weight, and its flanks the turn,
    each of their 0.15 mm closed."""
    answer = cae("load", "play/edge.json", "--lift", "upper")
    assert answer.verdict == "OK" and answer.code == 0, answer.text
    weight = answer.numbers["force_n"]
    joint = answer.numbers["joints"][JOINT]
    assert (joint["latched"], joint["opens"]) == (True, False)
    assert joint["latch"]["holds_n"] == pytest.approx(weight, rel=0.02)
    assert joint["latch"]["tab"]["across_layers_pct"] < 0.5
    clear = played(joint)
    assert len(clear) == 4 and all(f["kind"] == "flank" for f in clear)
    assert all(f["play_mm"] == pytest.approx(SLIP, abs=1e-6) for f in clear)
    closed = [f for f in clear if f["push_n"] > 0]
    assert closed and all(f["closed_mm"] == pytest.approx(SLIP, abs=1e-6) for f in closed)
    assert all(f["push_n"] == 0 for f in joint["faces"] if f["kind"] == "seat"), "they come away"
    assert joint["shift_mm"][2] > LATCH_PLAY, "the lower drops by the latch's play, and more"
    assert 0 < np.linalg.norm(joint["turn_deg"]) < 2
    assert "it's read the way a print takes this load" in answer.text
    assert "of play closed" in answer.text
    assert "times the" not in answer.text, "no lever"
    assert "its latch holding" in answer.text, "on the coarser mesh and by statics too"
    assert reports.unlike("load", answer.numbers) == []


def test_pushed_sideways_the_flanks_close_and_the_latch_s_faces_carry_nothing(cae: Any) -> None:
    """mqucifer/print-shop#188's sideways push: 2 kg at the upper block's side near its top,
    toward +x, the latch at the middle with the window's sides drawn touching its hook's. Read
    with only the faces drawn touching, those two small faces, 1.2 mm² each, took the push at
    over 2000 MPa and the joint opened. The latch's tab is the latch's, and none of its faces
    bears for the tail: the tail shifts and turns until its flanks close, and they carry it."""
    answer = cae("load", "play/middle.json", "--weight", "2", *AT_SIDE)
    assert answer.verdict == "OK" and answer.code == 0, answer.text
    joint = answer.numbers["joints"][JOINT]
    assert (joint["latched"], joint["opens"]) == (False, False)
    assert joint["latch"]["holds_n"] == 0
    assert all(f["area_mm2"] > 10 for f in joint["faces"]), "no face of the hook's"
    closed = [f for f in played(joint) if f["push_n"] > 0]
    assert closed and all(f["closed_mm"] == pytest.approx(SLIP, abs=1e-6) for f in closed)
    pushing = [f for f in joint["faces"] if f["push_n"] > 0]
    carried = -np.sum([np.array(f["normal"]) * f["push_n"] for f in pushing], axis=0)
    assert carried == pytest.approx(joint["force_n"], abs=0.1)
    # The -x flank of the tail is pushed +x, and the socket's wall it closes on pushes back.
    assert max(closed, key=lambda f: f["push_n"])["normal"][0] == pytest.approx(1, abs=1e-6)
    assert joint["shift_mm"][0] > 0, "the tail moves the way it's pushed"
    assert all(f["pressure_mpa"] < f["pressure_limit_mpa"] for f in joint["faces"])
    assert joint["walls"]["across_layers_pct"] < 1.0
    assert reports.unlike("load", answer.numbers) == []


def test_with_more_play_than_the_tilt_closes_the_latch_is_levered_and_fails(cae: Any) -> None:
    """The same lift with the socket 1.5 mm clear of the tail: the tilt on the latch closes
    the seat beside it before any flank, and the latch and that seat pull against each other,
    as a lever's ends do. The latch holds several times the block's weight, and its slender
    tab is pulled past what its layers take: it fails, and says it's levered."""
    answer = cae("load", "play/loose.json", "--lift", "upper")
    assert answer.verdict == "FAIL" and answer.code == 1, answer.text
    weight = answer.numbers["force_n"]
    joint = answer.numbers["joints"][JOINT]
    assert joint["latch"]["holds_n"] > 3 * weight
    assert "'s tab is pulled across its layers by" in answer.record["why"]
    assert "times the" in answer.text and "as a lever's ends do" in answer.text
    clear = played(joint)
    assert clear and all(f["play_mm"] == pytest.approx(LOOSE, abs=1e-6) for f in clear)
    assert all(f["push_n"] == 0 and f["closed_mm"] < LOOSE for f in clear), "none closes"
    assert any(f["kind"] == "seat" and f["push_n"] > weight for f in joint["faces"])
    assert "the nearest to closing came" in answer.text
    assert "more than the 2 mm of play read" in answer.text, "it turns far, and says so"


def test_with_more_play_than_is_read_a_sideways_push_opens_the_joint(cae: Any) -> None:
    """The middle latch's push with the socket 2.5 mm clear, more than the 2 mm `load` reads
    as able to close: no flank is counted, the seats only push down the slide, and the latch's
    faces are the latch's, so nothing holds the push. It fails, saying it opens and how much
    play was read: wider play is never read as holding."""
    answer = cae("load", "play/wide.json", "--weight", "2", *AT_SIDE)
    assert answer.verdict == "FAIL" and answer.code == 1, answer.text
    joint = answer.numbers["joints"][JOINT]
    assert joint["opens"] is True and played(joint) == []
    why = answer.record["why"]
    assert "opens" in why and "Faces up to 2 mm apart are counted" in why
    assert np.linalg.norm(joint["left_n"]) > 10


def test_straight_down_a_slip_fit_taper_keeps_its_weight_on_its_seat(cae: Any) -> None:
    """The tapered tail seated on its tip, its socket 0.15 mm clear of its every other face,
    5 kg on the upper bar, 9 mm off the joint's middle. Read with only the faces drawn
    touching, nothing held the weight's turn and the joint opened. The seat under the tail's
    tip stops it sliding down within hundredths of a mm, far short of the flanks' play, so
    the weight stays on the seat; the weight's turn closes the flanks, whose undercut holds it,
    and their slope takes a few percent of the weight with it."""
    answer = cae("load", "dovetail/slip.json", "--weight", "5", *ON_TOP)
    assert answer.verdict == "OK" and answer.code == 0, answer.text
    joint = answer.numbers["joints"][JOINT]
    assert joint["opens"] is False
    (seat,) = (f for f in joint["faces"] if f["kind"] == "seat")
    assert seat["play_mm"] == 0 and 0.95 * 5 * G < seat["push_n"] < 5 * G, "on the seat"
    # How far the seat itself moves: the tail's shift at the joint's middle and its turn.
    there = np.array(seat["at"]) - np.array(joint["at"])
    moved = np.array(joint["shift_mm"]) + np.cross(np.radians(joint["turn_deg"]), there)
    assert -0.2 * SLIP < moved[2] < 0, "it slides down a hundredth or two, far short of the play"
    leaning = flanks(joint)
    assert len(leaning) == 2
    assert all(f["play_mm"] == pytest.approx(SLIP, abs=1e-6) for f in leaning)
    assert all(f["closed_mm"] == pytest.approx(SLIP, abs=1e-6) for f in leaning), "turned shut"
    assert abs(joint["turn_deg"][0]) > 0.1, "about x, the weight's turn"
    assert reports.unlike("load", answer.numbers) == []


# Whether a dovetail can be put together (mqucifer/print-shop#184 and mqucifer/print-shop#185)


def test_a_latch_is_bent_as_far_as_it_has_to_go_before_it_s_counted_as_holding(cae: Any) -> None:
    """Before anything is solved, the latched tail is slid out of its socket the way it came
    in, +z: it passes nothing but its latch, and the latch's hook passes the lower bar 0.6 mm
    deep, across y, by the sweep and by rays. `bend` reads the tab pushed that far, away from
    the bar, +y, at its own layers: within PETG's 1%. Lifted, the latch then holds the lower
    bar's weight as before."""
    answer = cae("load", "dovetail/latch.json", "--lift", "upper")
    assert answer.verdict == "OK" and answer.code == 0, answer.text
    found = answer.numbers["ways_in"][JOINT]
    assert (found["slides"], found["out"], found["blocked"]) == ("-z", "+z", False)
    latch = found["latch"]
    assert latch["passes"] is True
    assert latch["depth_mm"] == pytest.approx(HOOK_IN, abs=1e-6)
    assert latch["depth_rays_mm"] == pytest.approx(HOOK_IN, abs=2 * latch["rays_mm"] + 0.01)
    assert np.abs(latch["across"]) == pytest.approx([0, 1, 0], abs=1e-6)
    read = latch["bend"]
    assert read["verdict"] == "OK" and read["toward"] == "+y", read
    assert read["push_mm"] == pytest.approx(HOOK_IN, abs=1e-6)
    assert "--root z=30" in read["command"] and "--layers y" in read["command"]
    assert 0 < read["across_layers_pct"] < read["limit_pct"] == 1.0
    assert found["rays"]["blocked"] == []
    weight = LOWER_MM3 * DENSITY / 1e6 * G
    assert weight <= answer.numbers["joints"][JOINT]["latch"]["holds_n"] < 1.1 * weight
    assert "it passes nothing but its latch" in answer.text
    assert "the arm as a beam" in answer.text, "bend's own second method"
    assert reports.unlike("load", answer.numbers) == []


def test_a_solid_stub_named_as_a_latch_can_t_be_fitted_and_holds_nothing(cae: Any) -> None:
    """eval-table-1's latch was a solid stub, rooted where it joined its part and named as
    the latch's arm, and `load --lift` read it as holding though it couldn't get past the
    socket's wall. Here the hook is the whole arm, on a stiff post, rooted on the post's face:
    it catches the window's ledge as the tab does, and on the way in it has to move 0.6 mm
    across y, along itself. `bend` can't push an arm along itself, so the joint can't be put
    together, the latch is credited with nothing, lifted or pulled, and nothing is solved."""
    for case in (("--lift", "upper"), ("--weight", "0.5", *UPWARD)):
        answer = cae("load", "dovetail/stub.json", *case)
        assert answer.verdict == "FAIL" and answer.code == 1, answer.text
        why = answer.record["why"]
        assert "upper+lower's latch, a tab on upper, has to move 0.600 mm +y" in why
        assert "the tab as the file names it can't bend that way" in why
        assert "--toward +y is along the arm, square to its root at y=0.4" in why
        assert "The latch is credited with nothing" in why and "Nothing is solved" in why
        assert "joints" not in answer.numbers and "loads" not in answer.numbers
        found = answer.numbers["ways_in"][JOINT]
        assert found["blocked"] is False and found["latch"]["bend"]["verdict"] == "NO ANSWER"
        assert answer.record["seconds"] < 30


def test_a_dovetail_the_parts_can_t_take_the_way_the_file_says_fails_naming_the_way_in(
    cae: Any,
) -> None:
    """eval-table-1's leg split read `OK` slid in along z, but its socket's mouth was narrower
    than its tail's tip, and the only way in was sideways. Here a straight key 8 mm wide sits
    in a pocket whose mouth at the top of the bar is 6 mm wide: slid out +z, the way the file
    says it went in backwards, it passes through the mouth's two lips, 1 x 6 x 5 mm each. Of
    the six ways it comes out only +y, off the lap face, so it goes in -y; named so, the same
    parts go together."""
    answer = cae("load", "dovetail/mouth.json", "--weight", "5", *ON_TOP)
    assert answer.verdict == "FAIL" and answer.code == 1, answer.text
    why = answer.record["why"]
    assert "can't be put together the way the file says its tail slides in, -z" in why
    assert "slid out of its socket +z, the tail's part, upper, passes through lower" in why
    assert "30.0 mm³ from (-4, -6, 65) to (-3, 0, 70), and 1 more piece(s)" in why
    assert "come apart past nothing only +y, so the tail goes in -y" in why
    found = answer.numbers["ways_in"][JOINT]
    assert found["blocked"] is True and found["comes_out"] == ["+y"]
    assert found["goes_in"] == ["-y"]
    assert len(found["rays"]["blocked"]) > 0, "the rays find it too"
    assert "joints" not in answer.numbers, "nothing is solved"
    assert reports.unlike("load", answer.numbers) == []
    sideways = cae("load", "dovetail/mouth-sideways.json", "--weight", "5", *ON_TOP)
    assert sideways.numbers["ways_in"][JOINT]["blocked"] is False, sideways.text
    assert "joints" in sideways.numbers, "it's solved"


@pytest.mark.parametrize(
    ("args", "says"),
    [
        (("--lift", "upper", "--weight", "5", "--at", "0,6,110"), "takes no --weight"),
        (("--lift", "top"), "the parts are upper, lower"),
        ((), "or --lift PART"),
        (("--weight", "5"), "or --lift PART"),
    ],
)
def test_a_lift_is_a_load_case_of_its_own(cae: Any, args: tuple[str, ...], says: str) -> None:
    answer = cae("load", "dovetail/latch.json", *args)
    assert answer.verdict == "NO ANSWER" and says in answer.record["why"], answer.text


def test_the_slide_reads_a_tapered_tail_going_in_free_until_it_seats(cae: Any) -> None:
    """The tail drawn 4 mm short of its seat: its neck narrows 2 mm a side over its 40 mm,
    so each flank has 4 x 2 / 40 = 0.2 mm of play there. Slid the way it goes in, it meets
    nothing for those 4 mm, and then its tip's seat and both flanks at once, by both
    methods: the flanks closing after exactly 4 mm is the 0.2 mm of play, read."""
    if host.image_id() is None:
        pytest.fail(f"{host.missing(host.IMAGE)} first")
    pair = ("clearance", "dovetail/socket.step", "dovetail/tail-out.step")
    answer = cae(*pair, "--slide", "-z", "--hold", "4.5")
    assert answer.verdict == "HELD", answer.text
    slide = answer.numbers["slide"]
    assert slide["first_mm"] == pytest.approx(4.0, abs=2 * 0.002 + 1e-4)
    assert slide["first_rays_mm"] == pytest.approx(4.0, abs=1e-3)
    assert slide["meets"] == ["socket.step"] and slide["overlaps"] == []
    # What it meets is the socket, from its end under the tail's tip up its flanks.
    low, high = slide["contacts"][0]["box"]
    assert low[2] == pytest.approx(30, abs=0.03) and high[2] > 60
    # Once home it slides back out the way it came, held by nothing: that's the latch's job.
    out = cae("clearance", "dovetail/socket.step", "dovetail/tail.step", "--slide", "+z")
    assert out.verdict == "NOT HELD" and out.numbers["slide"]["first_mm"] is None


def test_the_snap_on_check_and_bend_read_a_latch_on_a_dovetail(cae: Any) -> None:
    """The latched tail is held on its way out by the hook, 0.2 mm under its ledge. The
    slide's reply gives the `fit-on` command; run as given, the hook passes the lower bar
    0.6 mm deep, across y, on the way in. The harness's arm finder reads the tab from that
    place, the same box the assembly file gives the latch, and `bend` reads the tab pushed
    aside by that depth: the strip formula for its nearer edge, 18 mm from its root."""
    if host.image_id() is None:
        pytest.fail(f"{host.missing(host.IMAGE)} first")
    files = ("dovetail/socket-latch.step", "dovetail/tail-latch.step")
    slide = cae("clearance", *files, "--slide", "+z")
    assert slide.verdict == "HELD", slide.text
    assert slide.numbers["slide"]["first_mm"] == pytest.approx(0.2, abs=2 * 0.002 + 1e-4)
    found = re.search(r"`(fit-on [^`]+)`", slide.text)
    assert found, slide.text
    command = found.group(1).split()
    assert command[:6] == ["fit-on", files[1], "--onto", files[0], "--along", "+z"]
    on = cae(*command)
    assert on.verdict == "BLOCKED" and on.numbers["depth_mm"] == pytest.approx(HOOK_IN, abs=1e-6)
    place = on.numbers["places"][0]
    assert np.abs(place["across"]) == pytest.approx([0, 1, 0], abs=1e-6)
    # The hook where the tail's part sits: the place, back along its way out.
    hook = [[-2.5, -HOOK_IN, 10.0], [2.5, 0.0, 12.0]]
    arm = end_checks._find_arm(Box(cae.work), files[1], hook, "y", cae.work)
    assert arm["found"] is True
    assert arm["arm"] == [[-2.6, -0.7, 9.9], [2.6, 1.7, 30.0]], "the assembly file's `arm`"
    assert (arm["root"], arm["toward"], arm["length_mm"]) == (["z", 30.0], "+y", 20.0)
    latch = json.loads((cae.work / "dovetail" / "latch.json").read_text())["joints"][0]["latch"]
    assert np.array(latch["arm"]) == pytest.approx(np.array(arm["arm"])) and latch["root"] == "z=30"
    bent = cae(*end_checks.bend_command(files[1], arm, HOOK_IN, "z").split())
    assert bent.verdict == "OK", bent.text
    by_strip = 100 * 1.5 * TAB_T * HOOK_IN / 18.0**2
    assert bent.numbers["across_layers_pct"] == pytest.approx(by_strip, rel=0.15)
    assert bent.numbers["worst"] == "near"


# Parts placed by their turns (mqucifer/print-shop#319): `make_fixtures.turns`.

#: The shelf bracket's arm, pushed down near its end, on a mesh four elements across its 5 mm;
#: and the rib's cap, pushed along x at its far end, 60 mm out at 50°, half way up its 10.
SHELF_AT = ("--weight", "1", "--at", "28,5,25", "--mesh", "1")
RIB_AT = ("--weight", "0.5", "--at", "38.5673,45.9627,35", "--toward", "+x")
#: The peg in its hole, as `make_fixtures.turns` draws it.
PEG_R, PEG_DEEP = 3.0, 10.0
#: main's own run-to-run spread in `load`'s figures, relative (mqucifer/print-shop#302).
RUN_TO_RUN = 2e-4


def forced(cae: Any, mode: str, *args: str) -> Answer:
    """`load` with one step forced, by `cae_cases/load_forced.py`."""
    shutil.copy(CASES / "load_forced.py", cae.work / "load_forced.py")
    done = host.run(["load_forced.py", mode, *args], cae.work, python=True, image=host.CAE_IMAGE)
    found = re.search(r"saved: (\S+)\.txt and \.json", done.stdout)
    assert found, done.stdout + done.stderr
    record = json.loads((cae.work / f"{found.group(1)}.json").read_text())
    return Answer(done.returncode, done.stdout, record)


def reads_as(turned: Answer, placed: Answer) -> None:
    """Every figure judged reads turned as it does in place, within the bench's second check:
    each reading is worth what its own coarser mesh moves it, so the two are the same where
    they're no further apart than that, both added, and main's own run-to-run spread. A turn
    meshes the parts afresh, as another mesh would, and one coarser mesh is a sample of what
    that moves a figure, not a bound: so within `SAME` too, the tolerance here for one
    geometry meshed two ways. And the layers are the same."""
    assert turned.verdict == placed.verdict, turned.text

    def near(pair: tuple[Any, Any], coarse: tuple[Any, Any], what: str) -> None:
        (found, against), (found_c, against_c) = (
            (np.asarray(a, dtype=float), np.asarray(b, dtype=float)) for a, b in (pair, coarse)
        )
        spread = float(np.linalg.norm(against - against_c) + np.linalg.norm(found - found_c))
        spread = max(spread, SAME * float(np.linalg.norm(against)))
        spread += RUN_TO_RUN * float(np.linalg.norm(against))
        assert np.linalg.norm(found - against) <= spread, (what, pair, coarse)

    for name, part in placed.numbers["parts"].items():
        other = turned.numbers["parts"][name]
        assert other["layers"] == pytest.approx(part["layers"], abs=1e-9), name
        for key in ("across_layers_pct", "stretch_pct"):
            near((other[key], part[key]), (other[f"coarse_{key}"], part[f"coarse_{key}"]),
                 f"{name}.{key}")  # fmt: skip
    for one, other in zip(placed.numbers["loads"], turned.numbers["loads"], strict=True):
        near((other["moves_mm"], one["moves_mm"]),
             (other["coarse_moves_mm"], one["coarse_moves_mm"]), "moves_mm")  # fmt: skip
    for name, joint in placed.numbers["joints"].items():
        other = turned.numbers["joints"][name]
        for key in ("force_n", "moment_nmm"):
            coarse = f"coarse_{key}"
            near((other[key], joint[key]), (other[coarse], joint[coarse]), f"{name}.{key}")


def test_a_bracket_drawn_on_its_side_and_placed_by_its_turns_reads_as_drawn_in_place(
    cae: Any,
) -> None:
    """mqucifer/print-shop#319: a design run draws each part in its print pose and places it by
    `turn`. A shelf bracket printed on its side, drawn so and placed by a turn about x, about y,
    about z, and by two turns, x then z, reads every figure as the same bracket drawn in place:
    its layers along its width, and each figure within the second check."""
    placed = cae("load", "turns/shelf.json", *SHELF_AT)
    assert placed.verdict == "OK", placed.text
    assert placed.numbers["parts"]["bracket"]["layers"] == pytest.approx([0, 1, 0])
    for name in ("x", "y", "z", "xz"):
        turned = cae("load", f"turns/shelf-{name}.json", *SHELF_AT)
        reads_as(turned, placed)
        assert turned.numbers["joints"]["wall+bracket"]["bolt_pull_n"] == pytest.approx(
            placed.numbers["joints"]["wall+bracket"]["bolt_pull_n"], rel=0.02
        )


def test_a_rib_touching_curved_slices_reads_turned_on_a_curved_or_a_straight_mesh(
    cae: Any,
) -> None:
    """mqucifer/print-shop#319: a lamp's rib, drawn in its print pose and placed by a turn about
    x, read `NO ANSWER: ValueError: attempt to get argmax of an empty sequence`. Where gmsh
    can't curve the mesh, which a turn can bring about, it's made with its elements' sides
    straight, and a curved face where two parts meet then had no triangle FreeCAD found: the
    rib and the slices it touches were taken for one part, and the part left with no element
    stopped the reading. A rib touching two curved slices, its cap round their outsides and its
    fin in the seam, reads turned about x, and about x then z, as it does in place, on the
    mesh as it comes and on one forced straight, as main's code didn't."""
    for placed_file, turned_file in (("ribbed", "ribbed-x"), ("ribbed-z30", "ribbed-xz30")):
        placed = cae("load", f"turns/{placed_file}.json", *RIB_AT)
        assert placed.verdict == "OK", placed.text
        assert "straight sides" not in placed.text
        reads_as(cae("load", f"turns/{turned_file}.json", *RIB_AT), placed)
        straight = forced(cae, "straight", "load", f"turns/{placed_file}.json", *RIB_AT)
        assert straight.verdict == "OK", straight.text
        assert "its elements second-order with straight sides" in straight.text
        assert set(straight.numbers["parts"]) == {"slice1", "slice2", "rib"}
        assert all(p["nodes"] > 0 for p in straight.numbers["parts"].values())
        reads_as(forced(cae, "straight", "load", f"turns/{turned_file}.json", *RIB_AT), straight)


def test_a_peg_in_a_hole_on_a_straight_mesh_reads_each_face_it_meets_once(cae: Any) -> None:
    """mqucifer/print-shop#319: on a straight-sided mesh a triangle is on a face where its
    corners are and it lies on it, so a triangle of the hole's floor with its corners all on
    the round edge it shares with the wall is never the wall's too. A peg 6 across standing in a
    blind hole 10 deep, touching its wall and floor, pressed down, on a coarse mesh: the faces
    they meet by are read over no more than their own area, the chords' less, as on the curved
    mesh, and the joint carries the weight."""
    true = math.pi * PEG_R**2 + 2 * math.pi * PEG_R * PEG_DEEP
    args = ("load", "turns/peg.json", "--weight", "1", "--at", "10,10,30", "--mesh", "6")
    curved = cae(*args)
    straight = forced(cae, "straight", *args)
    for answer in (curved, straight):
        assert answer.verdict == "OK", answer.text
        joint = answer.numbers["joints"]["peg+socket"]
        assert 0.95 * true < joint["area_mm2"] <= true, joint["area_mm2"]
        assert joint["force_n"] == pytest.approx([0, 0, G], abs=0.01)
    assert "its elements second-order with straight sides" in straight.text
    assert straight.numbers["joints"]["peg+socket"]["area_mm2"] == pytest.approx(
        curved.numbers["joints"]["peg+socket"]["area_mm2"], rel=0.01
    )


#: The cap in its counterbore (`make_fixtures.capped`), pushed down at the middle of its top.
CAPPED = ("--weight", "1", "--at", "20,20,6", "--mesh", "3")


def test_a_cap_in_its_counterbore_with_play_round_it_meshes_curved_and_straight(cae: Any) -> None:
    """mqucifer/print-shop#346: a design run's table top read `gmsh made no mesh of the joined
    parts, with its elements' sides curved onto the parts' faces or straight: PLC Error: A
    segment and a facet intersect at point`, near where a tile's cap sits in its counterbore. A
    cap standing in a counterbore with 0.15 mm of play round it, turned so its seam isn't the
    counterbore's, did the same: the two cylinders meet nowhere, and at 3 mm gmsh's chords of
    each sag inside the other. Meshed finer on those faces alone, it reads, curved and
    straight: the cap's weight is on the counterbore's floor, and the coarser mesh agrees."""
    curved = cae("load", "capped/capped.json", *CAPPED)
    straight = forced(cae, "straight", "load", "capped/capped.json", *CAPPED)
    for answer in (curved, straight):
        assert answer.verdict == "OK", answer.text
        assert answer.numbers["joints"]["top+cap"]["force_n"] == pytest.approx([0, 0, -G], abs=0.01)
        assert re.search(
            r"a mesh of at most 3 mm \([^)]*\), finer, to at most [\d.]+ mm, on 2 face\(s\) where "
            r"\d+ pair\(s\) of faces that meet nowhere lie closer than its triangles' sag, the "
            r"closest 0\.15 mm apart",
            answer.text,
        ), answer.text
        assert "a mesh of at most 4.5 mm (" in answer.text and answer.text.count(", finer,") >= 2
        assert "DISAGREE" not in answer.text
        # The coarser mesh is coarser on the faces meshed finer too, on the same pairs, so its
        # second check reads them (the cold review): a step or three of a quarter doubling.
        fine, coarse = (float(x) for x in re.findall(r"finer, to at most ([\d.]+) mm, on 2 face",
                                                       answer.text)[:2])  # fmt: skip
        assert 1.3 < coarse / fine < 1.8, (fine, coarse)
        pairs = re.findall(r"where (\d+) pair\(s\) of faces that meet nowhere", answer.text)
        assert len(set(pairs[:2])) == 1, pairs


def test_meshed_again_no_element_is_finer_than_a_quarter_of_a_nozzle_s_line(cae: Any) -> None:
    """mqucifer/print-shop#346: on a design run's table, meshed again finer where faces were
    close, a traced glass frame's micro-arcs, under a tenth of a nozzle round, were meshed by
    their own curvature in elements a fiftieth of a mm across: gmsh couldn't curve them, and
    straight, CalculiX found hundreds turned inside out. Meshed again, no element is finer than
    `close_faces.LEAST`, and the reply counts the faces curved tighter: the cap's top with a
    corner rounded 0.03 mm reads, curved, and says so."""
    answer = cae("load", "capped/capped-micro.json", *CAPPED)
    assert answer.verdict == "OK", answer.text
    # The round alone: the counterbore's and the cap's cylinders are meshed by their curvature.
    tight = (", and nowhere finer than 0.1 mm: 1 face(s) curve tighter than a print's round, "
             "and are meshed at that")  # fmt: skip
    assert tight in answer.text, answer.text
    assert "its elements second-order with straight sides" not in answer.text
    assert "DISAGREE" not in answer.text


def test_a_cap_a_hair_from_its_counterbore_names_both_faces_and_how_far_apart(cae: Any) -> None:
    """mqucifer/print-shop#346: where gmsh's triangles cross where two faces that meet nowhere
    are so close no mesh parts them, the parts are at fault: the reply names both parts and
    faces, how far apart they are and how far apart they'd mesh, and nothing more is meshed. A
    bare gmsh error is not enough."""
    answer = cae("load", "capped/capped-hair.json", *CAPPED)
    assert answer.verdict == "NO ANSWER" and answer.code == 2, answer.text
    why = answer.record["why"]
    assert "pair(s) of the parts' faces are too close together to mesh" in why, why
    assert re.search(
        r"cap and top: the (cap|top)'s cylindrical face of radius [\d.]+ mm round \(20, 20, 5\) "
        r"and the (cap|top)'s cylindrical face of radius [\d.]+ mm round \(20, 20, 5\) are "
        r"0\.0002 mm apart, and meet nowhere; they'd mesh [\d.]+ mm or more apart",
        why,
    ), why
    assert why.startswith("load stopped") or why.index("too close together to mesh") < why.index(
        "PLC Error"
    ), why
    assert "Draw each pair meeting face to face" in why


def test_a_straight_try_after_a_curved_one_is_meshed_finer_from_the_start(cae: Any) -> None:
    """mqucifer/print-shop#346: on a design run's table the curved try was refused, meshed
    finer and turned away, and the straight try met the same refusal, searched again and was
    killed for memory as it meshed finer. Now the straight try starts from the pairs the curved
    one found: one mesh, finer from the start, and the step says why the curved try didn't
    stand."""
    shutil.copy(CASES / "load_forced.py", cae.work / "load_forced.py")
    said: list[str] = []
    done = host.run(["load_forced.py", "turned-away", "load", "capped/capped.json", *CAPPED],
                    cae.work, python=True, image=host.CAE_IMAGE, trace=said)  # fmt: skip
    assert done.stdout.startswith("verdict: OK"), done.stdout
    assert "its elements second-order with straight sides" in done.stdout, done.stdout
    assert done.stdout.count(", finer, to at most") >= 2, done.stdout
    steps = [line for line in said if line.startswith(host.STEP_LINE)]
    assert any("meshing again straight-sided, as the curved mesh didn't stand: CalculiX found "
               "an element turned inside out" in line for line in steps), steps  # fmt: skip
    # The curved try's search on the mesh, and no other: the coarser mesh starts from its
    # pairs, and each straight try from its curved one's.
    searches = [line for line in steps if "closer than the mesh's sag" in line]
    assert len(searches) == 1, steps


def test_an_element_turned_inside_out_is_placed_and_the_curved_try_s_words_kept(cae: Any) -> None:
    """mqucifer/print-shop#346: on a design run's table, CalculiX refused the straight mesh for
    an element turned inside out, and the reply said only that, and nothing of why the curved
    try before it didn't stand. Now it says how many, the first one's part and where it is, the
    faces nearest it and whether they were meshed finer; and the curved try's words with it."""
    answer = forced(cae, "inverted", "load", "capped/capped.json", *CAPPED)
    assert answer.verdict == "NO ANSWER" and answer.code == 2, answer.text
    why = answer.record["why"]
    assert why.startswith("CalculiX solved nothing: an element of the mesh"), why
    assert re.search(r"turned inside out: 1 element\(s\), the first in (cap|top), round "
                     r"\([-\d.]+, [-\d.]+, [-\d.]+\), its longest side [\d.]+ mm; the faces "
                     r"nearest it: (cap|top)'s ", why), why  # fmt: skip
    curved = why.split("; before it, the curved mesh: ", 1)
    assert len(curved) == 2, why
    assert curved[1].startswith("CalculiX found an element of the curved mesh"), why
    assert ": 1 element(s), the first in" in curved[1], why


def _forced_traced(cae: Any, mode: str, *args: str) -> tuple[int, dict[str, Any], list[str]]:
    """`load` with one step forced, as `forced`, and the steps it said as it went."""
    shutil.copy(CASES / "load_forced.py", cae.work / "load_forced.py")
    said: list[str] = []
    done = host.run(["load_forced.py", mode, *args], cae.work, python=True,
                    image=host.CAE_IMAGE, trace=said)  # fmt: skip
    found = re.search(r"saved: (\S+)\.txt and \.json", done.stdout)
    assert found, done.stdout + done.stderr
    record = json.loads((cae.work / f"{found.group(1)}.json").read_text())
    return done.returncode, record, [line for line in said if line.startswith(host.STEP_LINE)]


def test_a_part_on_its_own_turned_inside_out_curved_is_read_straight_in_two_passes(
    cae: Any,
) -> None:
    """mqucifer/print-shop#346, the cold review: a part on its own in the second pass whose
    curved mesh CalculiX finds an element of turned inside out was read straight on main; the
    words placing it read the joined shape's faces, which a part on its own hadn't, and the
    whole --parts was NO ANSWER. It's read straight again, and says why."""
    code, record, steps = _forced_traced(
        cae, "alone-inverted", "load", "capped/capped.json", *CAPPED, "--parts"
    )
    assert code == 0 and record["verdict"] == "OK", record["why"]
    assert any("meshing again straight-sided, as the curved mesh didn't stand: CalculiX found "
               "an element turned inside out" in line for line in steps), steps  # fmt: skip


def test_placing_an_element_turned_inside_out_never_stops_the_straight_try(cae: Any) -> None:
    """mqucifer/print-shop#346, the cold review: placing an element turned inside out is only
    words, so where it fails the curved try is still turned away, the straight one still runs,
    and both say how many there were."""
    answer = forced(cae, "unplaceable", "load", "capped/capped.json", *CAPPED)
    assert answer.verdict == "NO ANSWER" and answer.code == 2, answer.text
    why = answer.record["why"]
    assert why.startswith("CalculiX solved nothing: an element of the mesh, at most 3 mm, is "
                          "turned inside out: 1 element(s). "), why  # fmt: skip
    assert why.endswith("; before it, the curved mesh: CalculiX found an element of the curved "
                        "mesh, at most 3 mm, turned inside out: 1 element(s)"), why  # fmt: skip


def test_where_the_search_itself_fails_gmsh_s_words_are_said_with_it(cae: Any) -> None:
    """mqucifer/print-shop#346, the cold review: where the search for faces closer than the
    mesh's sag stops on an error of its own, the reply says it and what gmsh had said."""
    answer = forced(cae, "search-fails", "load", "capped/capped.json", *CAPPED)
    assert answer.verdict == "NO ANSWER" and answer.code == 2, answer.text
    why = answer.record["why"]
    assert why.startswith("load stopped finding faces closer than the mesh's sag, where gmsh "
                          "refused them: ValueError: forced by the test"), why  # fmt: skip
    assert "; gmsh had refused the mesh: PLC Error" in why, why


def test_where_gmsh_still_refuses_the_faces_nearest_its_crossing_are_named(cae: Any) -> None:
    """mqucifer/print-shop#346: where gmsh's triangles still cross, the reply says gmsh's own
    words and then the faces nearest where it says they cross, with their parts, so a design
    run can find them: the cap's and the top's, not a bare gmsh error."""
    answer = forced(cae, "unsized", "load", "capped/capped.json", *CAPPED)
    assert answer.verdict == "NO ANSWER" and answer.code == 2, answer.text
    why = answer.record["why"]
    assert "segment-facet intersection" in why, why
    near = why.split("; the faces nearest where gmsh's triangles cross: ", 1)
    assert len(near) == 2, why
    assert "cap's cylindrical face of radius 4.85 mm" in near[1], why
    assert re.search(r"top's (cylindrical|flat) face", near[1]), why


#: The strip in its seam (`make_fixtures.seam`), pushed down at the middle of its top, 10 mm
#: proud of the blocks.
SEAM_ARGS = ("--weight", "1", "--at", "12.6154,8.1495,50")


def test_a_strip_a_hair_off_its_neighbours_is_parted_from_them_however_it_s_turned(
    cae: Any,
) -> None:
    """mqucifer/print-shop#334: a design run's rib, drawn flat and placed by a turn about x and
    then about z in a seam off the axes, read `NO ANSWER: the mesh gives rib1 no element of its
    own`. Its `at` as written puts it a hair, a few tenths of a µm, off its neighbours: over
    OCC's 1e-7 mm, so the fuse shares the faces it meets them by but holds their edges looser,
    and gmsh's nodes along those edges lie off the face by more than the face's own tolerance,
    which is all FreeCAD's lookup takes. The mesh's triangles there weren't found, and the strip
    was taken for one with the blocks. Taking each face within the tolerance the joined parts
    hold it to, a strip in a seam turned 30°, placed by two turns with its `at` to six
    decimals, has elements of its own and reads as the same strip drawn standing and placed
    exactly by one turn, within the second check; so too by one turn with its `at` to six
    decimals, which main read as wrongly: the hair, not the second turn, was the cause. And a
    part that still isn't parted is named with its turns."""
    one = cae("load", "seam/one-turn.json", *SEAM_ARGS)
    assert one.verdict == "UNREAD", one.text
    assert "glue is a second hold only" in one.record["why"]
    for name in ("two-turns", "one-turn-written"):
        hair = cae("load", f"seam/{name}.json", *SEAM_ARGS)
        assert hair.verdict == one.verdict, (name, hair.text)
        assert set(hair.numbers["parts"]) == {"block1", "block2", "strip"}, hair.text
        assert all(p["nodes"] > 0 for p in hair.numbers["parts"].values()), name
        reads_as(hair, one)
    unparted = forced(cae, "unfound", "load", "seam/two-turns.json", *SEAM_ARGS)
    assert unparted.verdict == "NO ANSWER" and unparted.code == 2, unparted.text
    why = unparted.record["why"]
    assert re.search(r"the mesh gives [a-z0-9, ]*strip[a-z0-9, ]* no element of its own", why), why
    assert why.endswith("; strip is placed by -90° about x, then 30° about z"), why


def test_what_load_cant_read_is_no_answer_naming_the_part_and_the_step(cae: Any) -> None:
    """mqucifer/print-shop#319: nothing `load` can't read reaches the reply as an error's last
    line alone. With the mesh's triangles where the parts meet not found, the part left with no
    element of its own is named, and why; and the error the rib met is said with the part and
    the step it stopped at."""
    unfound = forced(cae, "unfound", "load", "turns/ribbed-x.json", *RIB_AT)
    assert unfound.verdict == "NO ANSWER" and unfound.code == 2, unfound.text
    assert re.search(
        r"the mesh gives (rib|slice1|slice2)(, (rib|slice1|slice2))* no element of its own, at a "
        r"mesh of at most [\d.]+ mm: the mesh's triangles on the faces where it meets .+ weren't "
        "found, so it isn't parted from them, and nothing of it is read",
        unfound.record["why"],
    ), unfound.record["why"]
    assert "Error" not in unfound.record["why"]
    raised = forced(cae, "raises", "load", "turns/ribbed-x.json", *RIB_AT)
    assert raised.verdict == "NO ANSWER" and raised.code == 2, raised.text
    why = raised.record["why"]
    assert why.startswith("load stopped reading the part rib, at a mesh of at most"), why
    assert why.endswith("ValueError: attempt to get argmax of an empty sequence"), why
    for answer in (unfound, raised):
        assert "Traceback" not in answer.text


#: The sleeved core pushed down, on a mesh that leaves its sleeve one element thick
#: (mqucifer/print-shop#320).
SLEEVED = ("load", "order/sleeved.json", "--weight", "1", "--at", "0,0,8", "--mesh", "5")


def test_a_joint_on_curved_slivers_reads_as_statics_says_in_freecad_s_order_not_by_the_guess(
    cae: Any,
) -> None:
    """mqucifer/print-shop#320: a core in a sleeve 0.5 mm thick in a ring, bonded, the ring
    held at its foot and the core pushed down by 1 kg. Meshed curved at 5 mm, the sleeve is
    one element thick: each a sliver between its two curved faces, every node on a joint's
    faces, and many of them with one side's mid-side node nearer another side's straight
    midpoint than its own, so the guess by position took it for that side's. All that's beyond
    each joint is the core and its weight, so statics gives each joint's force exactly. In
    FreeCAD's order, as `load` takes it now, both joints read it, on both meshes, and their
    moment too. By the guess, as the one pass read before, the sleeve's joint with the ring
    read 6.6 N of the 9.8 N, and the joint inside it, read from the core's own elements,
    was right."""
    weight = [0, 0, G]
    now, old = cae(*SLEEVED), forced(cae, "guess", *SLEEVED)
    for answer in (now, old):
        assert answer.verdict == "UNREAD", answer.text
        assert "straight sides" not in answer.text, "its sleeve meshes curved"
    for name in ("core+sleeve", "sleeve+ring"):
        joint = now.numbers["joints"][name]
        assert joint["statics_force_n"] == pytest.approx(weight, abs=1e-3), name
        for key in ("force_n", "coarse_force_n"):
            assert joint[key] == pytest.approx(joint["statics_force_n"], abs=1e-3), (name, key)
        assert joint["moment_nmm"] == pytest.approx(joint["statics_moment_nmm"], abs=1e-3)
    inside, outside = old.numbers["joints"]["core+sleeve"], old.numbers["joints"]["sleeve+ring"]
    assert inside["force_n"] == pytest.approx(inside["statics_force_n"], abs=1e-3)
    apart = np.linalg.norm(np.subtract(outside["force_n"], outside["statics_force_n"]))
    assert apart > 0.2 * G, outside["force_n"]
    # Held to the balance, as the one pass is now, the guess is read as nothing: its elements
    # don't carry what CalculiX solved, and the sleeve they're in is named.
    held = forced(cae, "guess-checked", *SLEEVED)
    assert held.verdict == "NO ANSWER" and held.code == 2, held.text
    why = held.record["why"]
    assert re.search(
        r"^the mesh's elements don't balance as CalculiX solved them: at \d+ node\(s\) of the "
        r"parts? [a-z, ]*sleeve[a-z, ]*, what they carry is further from the load than the "
        r"seven figures CalculiX prints each movement to can make it",
        why,
    ), why
    assert "joints" not in held.numbers


def test_an_element_whose_nodes_aren_t_in_freecad_s_order_is_no_answer_naming_its_part(
    cae: Any,
) -> None:
    """mqucifer/print-shop#320: the one pass takes each element's nodes in FreeCAD's own order,
    checked. With two of one element's mid-side nodes given the other way round, as they'd be
    were that order wrong, nothing is read from it: the reply is `NO ANSWER`, naming the part
    the element is in and why, and no figure of a joint is given. The element has no node on a
    joint's faces, so every element beside it that shares those sides, whose nodes now differ
    from its, is of that part too.

    And with the checks of the sides' shared nodes and of where they lie turned off, as for a
    swap on an element no other shares a side with, which they can't tell: the elements don't
    balance as CalculiX solved them, and that's `NO ANSWER` too, naming the part."""
    args = ("load", "load/two.json", "--weight", "1", *TIP)
    assert cae(*args).verdict == "OK"
    wrong = forced(cae, "misordered", *args)
    assert wrong.verdict == "NO ANSWER" and wrong.code == 2, wrong.text
    why = wrong.record["why"]
    assert re.search(
        r"the mesh's elements can't be read in FreeCAD's order: \d+ element\(s\) of the part tip "
        r"haven't six mid-side nodes of their own, each on its own side, at a mesh of at most "
        r"[\d.]+ mm, so no force on a joint is read from them, and nothing is read",
        why,
    ), why
    assert "joints" not in wrong.numbers
    assert "Traceback" not in wrong.text
    alone = forced(cae, "unshared", *args)
    assert alone.verdict == "NO ANSWER" and alone.code == 2, alone.text
    assert re.search(
        r"^the mesh's elements don't balance as CalculiX solved them: at \d+ node\(s\) of the "
        r"part tip, what they carry is further from the load than the seven figures CalculiX "
        r"prints each movement to can make it, up to [\d.e+]+ times as far, at a mesh of at most "
        r"[\d.]+ mm: an element's nodes there aren't in the order CalculiX solved them, so no "
        r"force on a joint is read from them, and nothing is read$",
        alone.record["why"],
    ), alone.record["why"]
    assert "joints" not in alone.numbers


# A whole furniture assembly (mqucifer/print-shop#295): a turned latch, a large assembly and a
# glass frame. Marked `assembly`, so CI runs them in a job of their own beside the rest of `cae`:
# together they take about 23 minutes of solves, and the cae job has 30.


#: The posts' ring in `make_fixtures.turned`, and a pull up on each post's top, 0.6 kg in all.
POSTS_AT = 100.0


def posts_up(first: float) -> tuple[str, ...]:
    places: list[str] = []
    for k in range(4):
        angle = math.radians(first + 90 * k)
        places += ["--at", f"{POSTS_AT * math.cos(angle):.4f},{POSTS_AT * math.sin(angle):.4f},100"]
    return ("--weight", "0.6", *places, "--toward", "+z")


@pytest.mark.assembly
def test_a_latch_named_in_its_part_s_own_axes_reads_as_the_assembly_s_names_it(cae: Any) -> None:
    """The latched post of `play/edge.json`, unturned and in place, its latch named in the
    upper's own file's axes, `"frame": "part"`: lifted, it reads every figure as the same latch
    named in the assembly's does. Only `bend`'s command names the part's own file."""
    assembly_s = cae("load", "play/edge.json", "--lift", "upper")
    own = cae("load", "turned/own.json", "--lift", "upper")
    assert own.verdict == assembly_s.verdict == "OK", own.text
    for answer in (own, assembly_s):
        assert "straight sides" not in answer.text, "a mesh that curves stays curved"
    assert own.numbers["joints"] == assembly_s.numbers["joints"]
    assert own.numbers["parts"] == assembly_s.numbers["parts"]
    mine, theirs = (a.numbers["ways_in"]["upper+lower"] for a in (own, assembly_s))
    assert mine["latch"]["bend"]["command"].startswith("bend upper-edge.step --arm")
    assert theirs["latch"]["bend"]["command"].startswith("bend upper.step --arm")
    for found in (mine, theirs):
        found["latch"]["bend"].pop("command")
    assert mine == theirs


@pytest.mark.assembly
@pytest.mark.parametrize("first", [0.0, 45.0])
def test_four_posts_turned_round_a_table_s_middle_each_have_their_latch_named(
    cae: Any, first: float
) -> None:
    """mqucifer/print-shop#295: a part made in its own frame and placed turned, as a table's
    legs are at its corners, couldn't have its latch named in the assembly's axes, and read
    `DISAGREE` and "Null shape" without it. The same latched post four times, each turned a
    quarter turn on, from 0° and from 45°, each latch named once in the post's own axes, and
    each post pulled up by 0.15 kg at its top: every latch holds what draws its tail out,
    1.47 N, its hook passes 0.6 mm deep on the way in by both methods, and `bend` reads its
    tab pushed that far, in the post's own axes, `OK`. At 45° each part round its dovetail is
    cut in its own axes: a box of the assembly's takes in all of it."""
    answer = cae("load", f"turned/{'quarter' if first == 0 else 'eighth'}.json", *posts_up(first))
    assert answer.verdict == "OK", answer.text
    assert "straight sides" not in answer.text, "a mesh that curves stays curved"
    for k in range(4):
        name = f"upper{k}+lower{k}"
        joint = answer.numbers["joints"][name]
        assert joint["latch"]["holds_n"] == pytest.approx(0.6 * G / 4, rel=0.01), name
        assert joint["latch"]["tab"]["across_layers_pct"] < 1.0
        way = answer.numbers["ways_in"][name]
        assert way["latch"]["depth_mm"] == pytest.approx(0.6, abs=1e-3)
        assert way["latch"]["depth_rays_mm"] == pytest.approx(0.6, abs=0.05)
        bent = way["latch"]["bend"]
        assert bent["verdict"] == "OK" and bent["toward"] == "+y", bent
        assert bent["command"].startswith("bend upper-edge.step --arm 11.4,-15.7,59.9")
        if first == 45.0:
            assert all("own axes" in c for c in joint["neck"]["cut_on"]), joint["neck"]
    assert "in upper0's own file's axes" not in answer.record["why"]


#: The made-up table's load case: 20 kg on four places of its top.
TABLE = (
    "load", "large/table.json", "--weight", "20",
    "--at", "100,100,310", "--at", "300,100,310", "--at", "100,300,310", "--at", "300,300,310",
)  # fmt: skip


@pytest.mark.assembly
def test_a_table_of_24_parts_and_56_bolts_is_read_in_two_passes_until_the_container_s_time(
    cae: Any,
) -> None:
    """mqucifer/print-shop#295's table, 24 parts held by 56 M5 through-bolts, round figures only,
    under 20 kg. Whole, gmsh sizes each bore by its curvature, 12 elements a turn, past what
    CalculiX solves in the container's 3 GiB. So it's read in two passes (mqucifer/print-shop#301),
    inside the 3 GiB: the whole with each bore squared, then each part on its own. Given a
    limit it can't be read in, here the bench's 600 s, so nothing longer is offered, the two
    passes stop themselves before it and say which pass they were in and what was read, never
    killed and never silent. Under the hour two passes are given (mqucifer/print-shop#325) it's
    read to the end: `test_the_table_is_read_to_the_end_under_the_hour`, a proof too long for
    CI's job."""
    answer = cae(*TABLE, timeout=host.TIMEOUT)
    assert answer.verdict == "NO ANSWER", answer.text
    why = answer.record["why"]
    assert why.startswith(f"two passes met the container's time, {host.TIMEOUT} s, after "), why
    assert "the first pass read the whole in" in why, why
    assert "Nothing is judged on part of an assembly" in why
    assert answer.record["seconds"] < host.TIMEOUT
    ran = answer.record["ran"]
    assert ran["limit_s"] == host.TIMEOUT
    assert int(ran["memory_peak"]) <= int(ran["memory_max"]) == 3 * 1024**3


@pytest.mark.assembly
@pytest.mark.proof
def test_the_table_is_read_to_the_end_under_the_hour(cae: Any) -> None:
    """mqucifer/print-shop#325, the Sponsor's "Yes an hour": the same table, as `load` reads it
    from the bench. Its one pass meets the 3 GiB under the bench's 600 s; two passes take up
    the hour the host offered, and read it to the end, inside the hour and the 3 GiB, with an
    answer: no NO ANSWER, and nothing stopped for time. About 1,750 s on the Mac, so a proof
    run by hand (`-m proof`), not on every PR."""
    answer = cae(*TABLE)
    assert answer.verdict in ("OK", "FAIL"), answer.text
    assert "two_passes" in answer.numbers
    assert "whole_met" in answer.numbers["two_passes"], "the one pass met the memory first"
    assert "met the container's time" not in answer.text
    ran = answer.record["ran"]
    assert ran["limit_s"] == host.TWO_PASSES
    assert answer.record["seconds"] < host.TWO_PASSES
    assert int(ran["memory_peak"]) <= int(ran["memory_max"]) == 3 * 1024**3
    warnings.warn(
        f"the table read to the end in {answer.record['seconds']} s of {ran['limit_s']} s, "
        f"{answer.verdict}, its peak {int(ran['memory_peak']) / 2**30:.2f} GiB of "
        f"{int(ran['memory_max']) / 2**30:.2f}",
        stacklevel=1,
    )


def test_two_passes_stand_in_only_a_bolt_s_bore_by_a_square_no_narrower_than_it(cae: Any) -> None:
    """mqucifer/print-shop#301, the operator's cold review: the first of two passes stands in
    each bolt's bore by a square one that holds it, so no stiffer than it; and only the bore. A
    boss round the bolt is the part itself, and cutting it away would make its joint softer and
    its bolt's readings lower: it's left round. Two blocks bolted through one M5 bore, the upper
    with a boss of 6 mm radius round the bolt, made up in `cae_cases/square_boss.py`."""
    shutil.copy(CASES / "square_boss.py", cae.work / "square_boss.py")
    done = host.run(["square_boss.py"], cae.work, python=True, image=host.CAE_IMAGE)
    assert done.returncode == 0, done.stdout + done.stderr
    found = json.loads(done.stdout.strip().splitlines()[-1])
    # The bore in each block squared, the boss left round, and no round face of the bore left.
    assert found["squared"] == 2 and found["kept"] == 1, found
    assert found["radii"] == {"upper": [6.0], "lower": []}, found
    # The square holds the round bore: nothing of either block is nearer the bolt's axis than
    # the bore's radius, and the square's flat sides are 0.1 mm further. An inscribed square
    # would leave the round bore, and this would be 2.75 with its faces still there.
    for name, apart in found["from_axis"].items():
        assert apart == pytest.approx(2.75 + 0.1, abs=1e-6), (name, apart)
    for name, long in (("upper", 13.0), ("lower", 10.0)):
        # The square's corners, less the bore that was there, over the bore's length: the
        # upper's runs through its boss too.
        whole, squared = found["volumes"][name]
        corners = ((2 * 2.85) ** 2 - math.pi * 2.75**2) * long
        assert whole - squared == pytest.approx(corners, rel=1e-3), name


@pytest.mark.assembly
@pytest.mark.glass
def test_two_passes_that_can_t_end_in_time_leave_a_glass_band_its_lower_bound(
    cae: Any, glass: Path
) -> None:
    """mqucifer/print-shop#301, the operator's ruling: where a part names its glass band, two
    passes keep back time for the band's lower bound, and fall back to it, saying why, where
    they'd run past what's left. Forced (`cae_cases/reserve_forced.py`), so on any machine: the
    one pass is said to have met the container's memory, and two passes are left two seconds.
    The band's read is in time, its `why` says the two passes ran out, and it reads as the
    lower bound always has."""
    shutil.copy(CASES / "reserve_forced.py", cae.work / "reserve_forced.py")
    # Offered the hour, as the host offers a plain `load` (mqucifer/print-shop#325): two passes
    # take it up, and what's kept for the band comes out of it.
    done = host.run(
        ["reserve_forced.py", "--offered", str(host.TWO_PASSES), "load",
         f"{glass.name}/joined.json", "--weight", "1", "--at", "-6,50,6"],
        cae.work, python=True, image=host.CAE_IMAGE,
    )  # fmt: skip
    found = re.search(r"saved: (\S+)\.txt and \.json", done.stdout)
    assert found, done.stdout + done.stderr
    record = json.loads((cae.work / f"{found.group(1)}.json").read_text())
    assert record["verdict"] == "OK", done.stdout
    lower = record["numbers"]["lower_bound"]
    assert lower["parts"] == ["frame"]
    assert "; and in two passes, two passes met the container's time, 3600 s, less the " in (
        lower["why"]
    ), lower["why"]
    assert "kept for a glass band's lower bound" in lower["why"]
    assert record["ran"]["limit_s"] == host.TWO_PASSES
    assert host.TAKEN in done.stderr, "said to the host, which watches for it from a command"
    assert record["seconds"] < host.TIMEOUT


@pytest.mark.assembly
@pytest.mark.xdist_group("stool")
def test_an_assembly_s_one_pass_that_can_t_end_in_its_time_goes_on_to_two_passes(
    cae: Any, stool: dict[str, Answer]
) -> None:
    """mqucifer/print-shop#331: the stool, offered the hour as the host offers a plain `load`,
    given a limit its one pass can't end inside on any machine (`cae_cases/slow_forced.py`,
    which replaces nothing of `load`): the margin and a second. CalculiX's solve of the whole is
    stopped at what's left (`load._ccx`), the hour is taken up at once, and two passes read it
    without being asked: the same verdict and figures as asked for with `--parts`, and the
    reply says why."""
    from print_shop.bench import load

    shutil.copy(CASES / "slow_forced.py", cae.work / "slow_forced.py")
    limit = f"{load.ONE_PASS_MARGIN + 1:g}"
    done = host.run(
        ["slow_forced.py", limit, str(host.TWO_PASSES), "load", "large/stool.json", *PUSH],
        cae.work, python=True, image=host.CAE_IMAGE,
    )  # fmt: skip
    found = re.search(r"saved: (\S+)\.txt and \.json", done.stdout)
    assert found, done.stdout + done.stderr
    record = json.loads((cae.work / f"{found.group(1)}.json").read_text())
    asked = stool["one/2"]
    assert record["verdict"] == asked.verdict == "OK", done.stdout
    late = record["numbers"]["two_passes"]["one_pass_late"]
    assert late.startswith(f"the one pass wouldn't end inside the container's {limit} s: ")
    assert late.endswith(" s, in CalculiX's solve of the whole at 5.662 mm"), late
    assert f"read in two passes ({late}): " in done.stdout
    assert record["numbers"]["moves_mm"] == pytest.approx(asked.numbers["moves_mm"], rel=1e-3)
    assert record["ran"]["limit_s"] == host.TWO_PASSES, "the hour, taken up"
    # Said to the host once each: two passes don't say again that they could.
    lines = done.stderr.splitlines()
    assert lines.count(host.ABLE) == 1 and lines.count(host.TAKEN) == 1, done.stderr
    assert lines.index(host.ABLE) < lines.index(host.TAKEN)


#: The stool pushed sideways at its top (mqucifer/print-shop#295).
PUSH = ("--weight", "5", "--at", "0,100,154", "--toward", "+x")


@pytest.fixture(scope="module")
def stool(cae: Any) -> dict[str, Answer]:
    """The stool, and the stool with leg2's bolt left out, each read in one pass and in two
    (mqucifer/print-shop#301): read once, for the tests below."""
    return {
        "one": cae("load", "large/stool.json", *PUSH),
        "out": cae("load", "large/stool-one-out.json", *PUSH),
        "one/2": cae("load", "large/stool.json", *PUSH, "--parts"),
        "out/2": cae("load", "large/stool-one-out.json", *PUSH, "--parts"),
    }


@pytest.mark.assembly
@pytest.mark.xdist_group("stool")
def test_a_bolt_left_out_gives_first_and_two_passes_read_no_lower_than_one(
    stool: dict[str, Answer],
) -> None:
    """The control (mqucifer/print-shop#295, the operator's comment there): a stool, a top on
    four legs each held by one M5 through-bolt, its feet fixed, pushed sideways at the top by
    5 kg. Each leg's joint carries a moment, which its bolt holds: `OK`. With leg2's bolt left
    out, its joint is `touching`, and that joint is what gives: it tips open, `FAIL`, named.
    The solve ties every joint's faces as a bolted joint is while its bolts hold, so a bolt
    left out doesn't change how far anything moves: the loaded place moves the same. And the
    same in two passes (mqucifer/print-shop#301), but that there a bore with no bolt in it isn't
    squared, so the first pass's mesh differs round it, and the place moves within 1e-3.

    And the small bolted assembly that fits both ways (mqucifer/print-shop#301): two passes read
    each part's worst strain, across its layers and any way, no lower than one pass within
    their band, and the loaded place moves no less. One pass reads as it always has, with no
    word of two. One test, so the four reads are made once a worker."""
    for whole, left_out, alike in (("one", "out", 1e-6), ("one/2", "out/2", 1e-3)):
        bolted, one_out = stool[whole], stool[left_out]
        assert bolted.verdict == "OK", bolted.text
        assert "straight sides" not in bolted.text, "its bores mesh curved, and stay so"
        assert one_out.verdict == "FAIL", one_out.text
        why = one_out.record["why"]
        assert why.startswith("the touching joint top+leg2"), why
        assert "tips open" in why
        moved = pytest.approx(bolted.numbers["moves_mm"], rel=alike)
        assert one_out.numbers["moves_mm"] == moved
    assert "two_passes" in stool["out/2"].numbers
    # Read in one pass, under the bench's 600 s; asked for two, under the hour
    # (mqucifer/print-shop#325).
    for name, limit in (("one", host.TIMEOUT), ("one/2", host.TWO_PASSES)):
        assert stool[name].record["ran"]["limit_s"] == limit, name

    # The same stool both ways: two passes read each part no lower, and it moves no less.
    one, two = stool["one"], stool["one/2"]
    assert two.verdict == one.verdict == "OK", two.text
    assert "read in two passes (asked for with --parts)" in two.text
    assert "two passes" not in one.text and "two_passes" not in one.numbers
    band = 1 - 0.05
    for name, read in one.numbers["parts"].items():
        again = two.numbers["parts"][name]
        for key in ("across_layers_pct", "stretch_pct"):
            assert again[key] >= band * read[key], (name, key, read[key], again[key])
    assert two.numbers["moves_mm"] >= one.numbers["moves_mm"]
    assert two.numbers["most_moves_mm"] >= one.numbers["most_moves_mm"]
    # Each figure says its pass, and the passes their own second checks.
    assert re.search(r"^pass 1, the whole: a mesh of at most 5\.662 mm", two.text, re.M)
    assert re.search(r"^pass 2, on its own: the part leg2 ", two.text, re.M)
    assert re.search(r"^pass 1, the whole: the joint top\+leg2, through", two.text, re.M)
    assert "pass 1, each joint's force on both meshes" in two.text
    assert "second check: pass 2, top on its own: its three pins carry 0.0000 N" in two.text
    first = two.numbers["two_passes"]["first"]
    assert first["squared_bores"] == 8 and first["memory_peak"] > 0


#: The figures of a joint `load`'s one pass reads from its nodes' balance, and so from how each
#: element's nodes are wired (mqucifer/print-shop#320).
BALANCED = ("force_n", "moment_nmm", "pull_n", "shear_n", "bending_nmm", "twist_nmm",
            "coarse_force_n", "coarse_moment_nmm", "bolt_pull_n", "bolt_pull_mesh_n")  # fmt: skip


@pytest.mark.assembly
def test_the_stool_reads_the_same_in_freecad_s_order_as_by_the_old_guess(cae: Any) -> None:
    """mqucifer/print-shop#320: the one pass took each element's mid-side nodes by where they
    lie, and on the stool that wired 5 of its elements otherwise than FreeCAD, small ones on
    the legs' bores, none with a node on a joint's faces. In FreeCAD's order, as now, it reads
    bit-identical to the old guess: each part's strains, each joint's force and moment, on
    both meshes, and its bolts' pulls, and how far it moves.

    On the same meshes: the first read keeps each mesh gmsh makes, and the second is given them
    (mqucifer/print-shop#348). gmsh's high-order optimisation, which straightens the stool's
    elements turned inside out, numbers the elements of each patch it moves by where they lie
    in memory. So a process laid out otherwise, as any run can be, moves a few hundred of the
    curved mesh's nodes by up to 2e-3 mm, and every figure after it: a joint's moment in its
    4th decimal, in 1 of 12 loads on CI's runner and about 1 mesh in 40 on the Mac, one thread
    or two. No gmsh option orders those patches, and the bench's container can't turn off the
    address randomisation that varies the layout: its seccomp profile refuses it. On one mesh,
    every solve and every figure is bit-identical from run to run, so the two wirings are
    compared bit for bit there."""
    meshes = "stool-meshes"
    shutil.rmtree(cae.work / meshes, ignore_errors=True)
    asked = ("load", "large/stool.json", *PUSH)
    now = forced(cae, "plain", "--keep-meshes", meshes, *asked)
    old = forced(cae, "guess", "--meshes", meshes, *asked)
    shutil.rmtree(cae.work / meshes)
    assert now.verdict == old.verdict == "OK", old.text
    assert now.numbers["parts"] == old.numbers["parts"]
    assert now.numbers["loads"] == old.numbers["loads"]
    for key in ("moves_mm", "most_moves_mm", "reaction_n"):
        assert now.numbers[key] == old.numbers[key], key
    for name, joint in now.numbers["joints"].items():
        before = old.numbers["joints"][name]
        for key in BALANCED:
            assert joint[key] == before[key], (name, key)
        assert [b["pull_n"] for b in joint["bolts"]] == [b["pull_n"] for b in before["bolts"]]


#: How the made-up glass panel (`cae_cases/glass_panel.py`) is built: a frame `GLASS_THICK` mm
#: thick, unless it's given another, round panes 3 mm thick, two lips sized by --min-visible, a
#: 12 mm border.
GLASS_THICK = 6
GLASS_BUILD = ("--pane", "3", "--lip", "1.2,0.6", "--min-visible", "50", "--play", "0.25",
               "--border", "12")  # fmt: skip


def glass_built(cae: Any, width: int, thick: int = GLASS_THICK) -> Path:
    """The made-up panel `width` mm wide drawn, traced and built by `pieces build` in the first
    image, its frame `thick` mm thick, its map fixed as the build's own refusals say, as a run
    does: each piece it says to split split along the line it gives, and each it says to merge
    merged into the first neighbour that takes it. Then the frame bored and laid on a block in
    the second image, all in the folder `glass-WIDTH`, or `glass-WIDTH-THICK` where it isn't
    `GLASS_THICK` mm thick."""
    if host.image_id() is None:
        pytest.fail(f"{host.missing(host.IMAGE)} first")
    work = cae.work
    for script in ("glass_panel.py", "glass_joined.py"):
        shutil.copy(CASES / script, work / script)
    drawn = host.run(["glass_panel.py", str(width)], work, python=True)
    assert drawn.returncode == 0, drawn.stdout + drawn.stderr
    named = f"{width}" if thick == GLASS_THICK else f"{width}-{thick}"
    stem = f"panel{named}"
    traced = cae("pieces", "trace", "panel.png", "--width", str(width), "--to", f"{stem}-0.json")
    assert traced.verdict == "OK", traced.text
    current = f"{stem}-0.json"
    for step in range(1, 12):
        built = cae("pieces", "build", current, "--thickness", str(thick), *GLASS_BUILD,
                    "--build-out", f"{stem}-frame")  # fmt: skip
        if built.verdict == "OK":
            break
        refused = built.numbers["unbuildable"][0]
        piece = int(re.match(r"piece (\d+)", refused).group(1))  # type: ignore[union-attr]
        split = re.search(r"`pieces split MAP \d+ --line (\S+)`", refused)
        following = f"{stem}-{step}.json"
        if split:
            done = cae("pieces", "split", current, str(piece), "--line", split.group(1),
                       "--to", following)  # fmt: skip
        else:
            for other in range(1, 100):
                if other == piece:
                    continue
                done = cae("pieces", "merge", current, str(piece), str(other), "--to", following)
                if done.verdict == "OK":
                    break
        assert done.verdict == "OK", done.text
        current = following
    assert built.verdict == "OK", built.text
    folder = f"glass-{named}"
    made = host.run(
        ["glass_joined.py", f"{stem}-frame/frame.step", folder], work, python=True,
        image=host.CAE_IMAGE,
    )  # fmt: skip
    assert made.returncode == 0, made.stdout + made.stderr
    return Path(work) / folder


#: The panel's width, in mm, and the mesh its frame is read alone at: at the default, 3 mm,
#: it's read whole within 60 MB of the container's 3 GiB on the Mac, too near to rely on.
GLASS_W, ALONE_MESH = 160, "4"


@pytest.fixture(scope="module")
def glass(cae: Any) -> Path:
    return glass_built(cae, GLASS_W)


@pytest.mark.assembly
@pytest.mark.glass
def test_a_traced_glass_frame_reads_alone_with_its_elements_straight(
    cae: Any, glass: Path
) -> None:
    """mqucifer/print-shop#295: a stained-glass frame `pieces build` made from a traced picture,
    with sharp V corners and lips sized piece by piece, read "gmsh made no mesh of the joined
    parts: None". gmsh couldn't curve every element onto its many small curves without leaving
    some inside out and ended with an error, and FreeCAD kept no mesh and said nothing. Now the
    mesh is made again with its elements' sides straight, the reply says why in gmsh's own
    words, and the frame alone, held by its -x edge with 1 kg on its +x border, reads whole:
    no lower bound, and the coarser mesh agrees."""
    answer = cae(
        "load", f"{glass.name}/alone.json", "--weight", "1", "--at", f"{GLASS_W + 6},50,6",
        "--mesh", ALONE_MESH,
    )  # fmt: skip
    assert answer.verdict == "OK", answer.text
    assert "lower_bound" not in answer.numbers
    assert "its elements second-order with straight sides" in answer.text
    assert answer.numbers["nodes"] > 1.5 * answer.numbers["elements"], "ten nodes each, shared"
    assert "gmsh made no curved mesh of the joined parts: " in answer.text
    frame = answer.numbers["parts"]["frame"]
    assert 0 < frame["across_layers_pct"] < 1.0
    assert answer.record["seconds"] < host.TIMEOUT
    # The control for the lower bound (the operator's review): the same frame read without its
    # band, as where the whole meets the memory limit, though here it doesn't. Less in it, it
    # gives more under the same weight, never less: the loaded place moves further. Its strain
    # isn't a bound, and isn't held to one here.
    shutil.copy(CASES / "band_forced.py", cae.work / "band_forced.py")
    args = ["load", f"{glass.name}/alone.json", "--weight", "1", "--at", f"{GLASS_W + 6},50,6",
            "--mesh", ALONE_MESH]  # fmt: skip
    done = host.run(["band_forced.py", *args], cae.work, python=True, image=host.CAE_IMAGE)
    found = re.search(r"saved: (\S+)\.txt and \.json", done.stdout)
    assert found, done.stdout + done.stderr
    without = json.loads((cae.work / f"{found.group(1)}.json").read_text())
    assert without["numbers"]["lower_bound"]["parts"] == ["frame"], without["why"]
    assert without["numbers"]["moves_mm"] > answer.numbers["moves_mm"]


#: The made-up panel bolted to a block for its band's lower bound, its width and its frame's
#: thickness, in mm, the mesh it's read at, and a weight's place on its -x border, half way up
#: (mqucifer/print-shop#427). Thicker than the others, and read finer than its own mesh, its whole
#: is past the container's 3 GiB at fewer elements than the 160 mm frame's at its own, so the
#: one pass's try, mostly FreeCAD writing CalculiX's input, takes less: about three-quarters as
#: long. Given 8 GiB, its whole held 3.85 GiB, so it's well past the 3 GiB: at 3 mm it held 3.31,
#: too near to rely on, and 14 mm thick at 3.5 mm it read whole.
JOINED_W, JOINED_THICK, JOINED_MESH = 120, 10, "2.75"
JOINED_AT = f"-6,{0.625 * JOINED_W / 2:g},{JOINED_THICK}"


@pytest.fixture(scope="module")
def joined_glass(cae: Any) -> Path:
    return glass_built(cae, JOINED_W, JOINED_THICK)


@pytest.mark.assembly
@pytest.mark.glass
def test_a_glass_frame_bolted_to_a_block_reads_as_a_lower_bound_with_its_band_left_out(
    cae: Any, joined_glass: Path
) -> None:
    """A traced frame, as above, bored and bolted down through its border onto a block by three
    M5 through-bolts. Whole, its mesh is past what the container's 3 GiB solves, and the reply
    says so. The frame names its glass band, the panel inside its border, so it's read again
    with the band left out, a lower bound: the reply leads with that, names the frame and says
    why, and every bolt and the plastic round it is read as any through joint's is. The joint's
    force is the load beyond it, by statics.

    Two passes are tried first (mqucifer/print-shop#301), and here they're stopped by their
    clock before the first pass, as if the time kept for the band took the rest
    (`cae_cases/late_forced.py`): the one pass's try and the band's read are `load`'s own.
    Given the hour, two passes read the 160 mm frame bolted down whole, so unforced, whether they
    stopped short of it was left to the runner's speed, and a slow one's try took so long that
    the band's clock refused its read (mqucifer/print-shop#427). So no test reads two passes' own
    timing against a band's: a test of it would pass or fail with the runner's speed, not with
    `load`. Two passes stopped by their clock are forced, as here, by
    `test_two_passes_that_can_t_end_in_time_leave_a_glass_band_its_lower_bound`."""
    # Under the bench's 600 s: given it, nothing longer is offered (mqucifer/print-shop#325).
    shutil.copy(CASES / "late_forced.py", cae.work / "late_forced.py")
    done = host.run(
        ["late_forced.py", "load", f"{joined_glass.name}/joined.json", "--weight", "1",
         "--at", JOINED_AT, "--mesh", JOINED_MESH],
        cae.work, python=True, image=host.CAE_IMAGE, timeout=host.TIMEOUT,
    )  # fmt: skip
    found = re.search(r"saved: (\S+)\.txt and \.json", done.stdout)
    assert found, done.stdout + done.stderr
    record = json.loads((cae.work / f"{found.group(1)}.json").read_text())
    answer = Answer(done.returncode, done.stdout, record)
    assert answer.verdict == "OK", answer.text
    assert answer.record["why"].startswith("read as a lower bound, frame with its glass band left")
    lower = answer.numbers["lower_bound"]
    assert lower["parts"] == ["frame"]
    assert "it met the container's memory, 3 GiB, and the kernel stopped it" in lower["why"]
    # Two passes were tried first, and stopped by their clock, forced, before the first pass, for
    # the time kept for the band; and the band's read fits in what's kept for it. (Unforced, on
    # the Mac the straight-sided mesh once gave the block no element of its own and they were
    # refused, the first way this allows: forced, they stop before any mesh.)
    assert ("; and in two passes, the mesh gives block no element of its own" in lower["why"]
            or "kept for a glass band's lower bound" in lower["why"]), lower["why"]  # fmt: skip
    assert lower["band_s"] <= 1.25 * lower["tried_s"], lower
    warnings.warn(
        f"amd64 or not, the joined frame's one-pass try took {lower['tried_s']} s and its band's "
        f"read {lower['band_s']} s", stacklevel=1,
    )  # fmt: skip
    assert "how far the loaded places move along the load, taken together, is a bound" in (
        answer.text
    )
    assert "read as a lower bound: frame read with its glass band left out" in answer.text
    joint = answer.numbers["joints"]["frame+block"]
    assert joint["force_n"] == pytest.approx([0, 0, G], abs=0.01), "the block holds the weight up"
    assert len(joint["bolts"]) == 3 and joint["bolt_pull_n"] > 0
    assert answer.record["seconds"] < host.TIMEOUT


# `load --parts` and a lift on a glass frame's band (mqucifer/print-shop#375). Marked `bands` as
# well as `assembly`, so CI runs them in a job of their own: the assembly job is near its 30
# minutes as it is.

#: The smaller made-up panel's width, in mm: its frame bolted to a block reads whole, in one pass
#: and in two, so each bound has the whole beside it (at 80 mm, `pieces build` leaves a piece no
#: pane, and the fixes it says don't mend it). And a weight's place on its -x border, half way
#: up, as the larger one's.
BANDS_W = 120
BANDS_AT = f"-6,{0.625 * BANDS_W / 2:g},6"


@pytest.fixture(scope="module")
def small_glass(cae: Any) -> Path:
    return glass_built(cae, BANDS_W)


def _forced(cae: Any, script: str, args: list[str], timeout: int = host.TIMEOUT) -> dict[str, Any]:
    """`args`, a bench command, run by one of `cae_cases`' forced scripts as the bench runs it,
    given `timeout` as its container's limit; and what it saved."""
    shutil.copy(CASES / script, cae.work / script)
    done = host.run([script, *args], cae.work, python=True, image=host.CAE_IMAGE, timeout=timeout)
    found = re.search(r"saved: (\S+)\.txt and \.json", done.stdout)
    assert found, done.stdout + done.stderr
    record: dict[str, Any] = json.loads((cae.work / f"{found.group(1)}.json").read_text())
    record["text"] = done.stdout
    return record


#: The plain frame's panel width, in mm (`cae_cases/band_plate.py`), and a weight's place on its
#: -x border's top, half way up.
PLATE_W = 60
PLATE_AT = f"-6,{0.625 * PLATE_W / 2:g},6"


@pytest.fixture(scope="module")
def plain_frame(cae: Any) -> Path:
    """A plain frame round a panel, its panel named as its band, bored and bolted to a block as
    the traced one is (`glass_joined.py`), in the folder `plate-WIDTH`."""
    for script in ("band_plate.py", "glass_joined.py"):
        shutil.copy(CASES / script, cae.work / script)
    for argv in (["band_plate.py", str(PLATE_W), "plate.step"],
                 ["glass_joined.py", "plate.step", f"plate-{PLATE_W}"]):  # fmt: skip
        made = host.run(argv, cae.work, python=True, image=host.CAE_IMAGE)
        assert made.returncode == 0, made.stdout + made.stderr
    return Path(cae.work) / f"plate-{PLATE_W}"


def _case(case: str, at: str) -> list[str]:
    return ["--weight", "1", "--at", at] if case == "weight" else ["--lift", "block"]


@pytest.mark.assembly
@pytest.mark.bands
def test_parts_reads_a_banded_frame_whole_where_two_passes_can(
    cae: Any, plain_frame: Path
) -> None:
    """mqucifer/print-shop#375: a read that can be had whole is still read whole. A plain frame
    whose panel is named as its band, bolted to a block, under `--parts` and a weight: two
    passes read it whole, the band in, and nothing is a bound. Two passes refuse the traced
    frame by their own checks, as what's evened out of its first pass's push, more than they
    hold to: neither time nor memory, so it's said as it is. Lifted, two passes refuse this
    frame too, on main as here, as the lifted block on its own doesn't balance in pass 2: so a
    lift read whole is the one pass's, beside its bound, below."""
    whole = cae("load", f"{plain_frame.name}/joined.json", *_case("weight", PLATE_AT), "--parts")
    assert whole.verdict == "OK", whole.text
    assert "lower_bound" not in whole.numbers, "a whole that reads is read whole"
    assert whole.numbers["two_passes"]["why"] == "asked for with --parts"
    assert "read as a" not in whole.record["why"]


@pytest.mark.assembly
@pytest.mark.bands
@pytest.mark.parametrize("case", ["weight", "lift"])
def test_parts_where_two_passes_meet_the_memory_meshing_reads_a_glass_band_s_bound(
    cae: Any, small_glass: Path, case: str
) -> None:
    """mqucifer/print-shop#375: `load --parts` on the traced glass frame bolted to a block, the
    first pass's mesher taking memory until the kernel stops it
    (`cae_cases/mesh_memory_forced.py`). The container is left standing, as gmsh is the first
    to go, the whole is unread for its memory, and the frame is read with its band left out, as
    the one pass's two passes are followed. Under the weight it's a lower bound; lifted, the
    band's weight is kept, and the movement taken together is an upper bound."""
    args = ["load", f"{small_glass.name}/joined.json", *_case(case, BANDS_AT), "--parts"]
    forced = _forced(cae, "mesh_memory_forced.py", args, timeout=host.TWO_PASSES)
    assert forced["verdict"] == "OK", forced["text"]
    assert "killed" not in forced["text"]
    lower = forced["numbers"]["lower_bound"]
    assert lower["parts"] == ["frame"]
    assert lower["why"].startswith(
        "read in two passes, as --parts asks: gmsh made no mesh of the joined parts at a mesh of "
    ), lower["why"]
    assert "it met the container's memory, 3 GiB, meshing them, and the kernel stopped it" in (
        lower["why"]
    )
    assert "two_passes" not in forced["numbers"], "the band's read is one pass"
    if case == "weight":
        assert forced["why"].startswith(
            "read as a lower bound, frame with its glass band left out, the band unread: "
        ), forced["why"]
        assert "weight_kept_g" not in lower
        return
    assert forced["why"].startswith(
        "read as a bound, frame with its glass band's stiffness left out and its weight kept, "
        "the band unread: "
    ), forced["why"]
    assert "is an upper bound under the full weight" in forced["text"]
    assert lower["weight_kept_g"]["frame"] > 0


@pytest.mark.assembly
@pytest.mark.bands
def test_parts_reads_a_glass_band_s_lower_bound_where_two_passes_meet_the_time(
    cae: Any, small_glass: Path
) -> None:
    """mqucifer/print-shop#375: `load --parts` on the frame bolted to a block, two passes left
    two seconds of the hour, as if what's kept for the band took the rest
    (`cae_cases/reserve_forced.py`, whose one pass isn't run with `--parts`). They stop before
    their first pass, and the frame is read with its band left out, a lower bound, saying the
    two passes met the container's time less what's kept for it, and that the band's unread."""
    args = ["load", f"{small_glass.name}/joined.json", "--weight", "1", "--at", BANDS_AT,
            "--parts"]  # fmt: skip
    forced = _forced(cae, "reserve_forced.py", args, timeout=host.TWO_PASSES)
    assert forced["verdict"] == "OK", forced["text"]
    lower = forced["numbers"]["lower_bound"]
    assert lower["parts"] == ["frame"]
    # The forced clock keeps all but two seconds for the band, in place of the one pass's limit
    # `--parts` keeps (`load_parts.ONE_PASS`, which `test_load_parts.py` reads).
    assert lower["why"].startswith(
        "read in two passes, as --parts asks: two passes met the container's time, 3600 s, less "
    ), lower["why"]
    assert " s kept for a glass band's lower bound" in lower["why"]
    assert forced["why"].startswith(
        "read as a lower bound, frame with its glass band left out, the band unread: "
    ), forced["why"]
    assert forced["ran"]["limit_s"] == host.TWO_PASSES


#: Where an element is turned inside out on the plain frame (`load_forced.py`'s `inverted-at`,
#: mqucifer/print-shop#382): on its panel's top face, half way across, the panel its band; and in
#: the block, 7 mm in from its held end and 8 mm up from its foot, away from every bolt.
IN_LEADING = f"{PLATE_W / 2:g},{0.625 * PLATE_W / 2:g},4.5"
IN_BLOCK = f"{PLATE_W + 28:g},8,-12"


@pytest.mark.assembly
@pytest.mark.bands
def test_an_element_turned_inside_out_in_a_glass_band_s_leading_reads_the_band_s_bound(
    cae: Any, plain_frame: Path
) -> None:
    """mqucifer/print-shop#382: on a design run's table, read whole on a host with room enough,
    gmsh's curved mesh was refused, and CalculiX found an element of the straight one turned
    inside out among a glass frame's leading's tiny arcs. That was `NO ANSWER`, with no band's
    bound tried. Now an element turned inside out in a band's leading, its nearest faces the
    frame's and within its band, leaves the whole unread, as memory and time do: the frame is
    read with its band left out, a lower bound, saying why. The band's own read, each band
    left out, solves as it is."""
    args = ["load", f"{plain_frame.name}/joined.json", *_case("weight", PLATE_AT)]
    forced = _forced(cae, "load_forced.py", [f"inverted-at:{IN_LEADING}", *args])
    assert forced["verdict"] == "OK", forced["text"]
    lower = forced["numbers"]["lower_bound"]
    assert lower["parts"] == ["frame"]
    assert lower["why"].startswith(
        "CalculiX solved nothing: an element of the mesh, at most "
    ), lower["why"]
    assert (
        " mm, is turned inside out, and each one it found is in a glass band's leading, frame's, "
        "the faces nearest it within the band: 1 element(s), the first in frame, round "
    ) in lower["why"], lower["why"]
    assert forced["why"].startswith(
        "read as a lower bound, frame with its glass band left out, the band unread: "
    ), forced["why"]
    assert "read as a lower bound: frame read with its glass band left out" in forced["text"]
    assert "two_passes" not in forced["numbers"], "an element inside out isn't memory or time"


@pytest.mark.assembly
@pytest.mark.bands
def test_an_element_turned_inside_out_away_from_any_band_is_still_no_answer(
    cae: Any, plain_frame: Path
) -> None:
    """mqucifer/print-shop#382: the same banded frame, its element turned inside out in the
    block, which names no band, as at a bolt's bore or a tight round elsewhere. It stays `NO
    ANSWER`, with its advice to give a finer --mesh, and no band's bound is read for it."""
    args = ["load", f"{plain_frame.name}/joined.json", *_case("weight", PLATE_AT)]
    forced = _forced(cae, "load_forced.py", [f"inverted-at:{IN_BLOCK}", *args])
    assert forced["verdict"] == "NO ANSWER", forced["text"]
    why = forced["why"]
    assert why.startswith("CalculiX solved nothing: an element of the mesh, at most "), why
    assert ": 1 element(s), the first in block, round " in why, why
    assert (
        "; 1 of the 1 in no glass band's leading, so no band is left out for them. One with a "
        "curved side on a small hole or a tight round can be: give a finer --mesh"
    ) in why, why
    assert "lower_bound" not in forced.get("numbers", {})
    assert "read as a lower bound" not in forced["text"]


@pytest.mark.assembly
@pytest.mark.bands
def test_elements_turned_inside_out_in_and_out_of_a_band_s_leading_stay_no_answer(
    cae: Any, plain_frame: Path
) -> None:
    """The operator's review of mqucifer/print-shop#382: the same banded frame, two elements
    turned inside out, one on the panel, in its band's leading, and one in the block. The one
    in the block isn't the band's, so it stays `NO ANSWER` with its advice, saying how many of
    the two are in no band's leading, and no band's bound is read for either."""
    args = ["load", f"{plain_frame.name}/joined.json", *_case("weight", PLATE_AT)]
    forced = _forced(cae, "load_forced.py", [f"inverted-at:{IN_LEADING};{IN_BLOCK}", *args])
    assert forced["verdict"] == "NO ANSWER", forced["text"]
    why = forced["why"]
    assert ": 2 element(s), the first in " in why, why
    assert (
        "; 1 of the 2 in no glass band's leading, so no band is left out for them. One with a "
        "curved side on a small hole or a tight round can be: give a finer --mesh"
    ) in why, why
    assert "lower_bound" not in forced.get("numbers", {})


@pytest.mark.assembly
@pytest.mark.bands
def test_a_band_s_leading_is_its_volume_its_own_part_s_and_its_faces_within_the_mesh(
    cae: Any,
) -> None:
    """The operator's review of mqucifer/print-shop#382, on made-up parts
    (`cae_cases/leading_cases.py`): a frame whose band is an L, so its box covers faces its
    volume doesn't, with a block glued under the band. A face inside the band's box but outside
    its volume isn't in the band, and an element under it is elsewhere. The face the frame and
    block share lies within the band, and an element of the frame over it is in the leading,
    but one of the block under it isn't: the block names no band. An element no face is within
    the mesh's size of is elsewhere, though a face's box holds it. Of several elements, one
    elsewhere leaves the whole no answer."""
    shutil.copy(CASES / "leading_cases.py", cae.work / "leading_cases.py")
    done = host.run(["leading_cases.py", "leading"], cae.work, python=True,
                    image=host.CAE_IMAGE)  # fmt: skip
    found = re.search(r"^found: (.*)$", done.stdout, re.M)
    assert found, done.stdout + done.stderr
    read = json.loads(found.group(1))
    assert read["in_band"] == {
        "the band's bump's top": True,
        "the top of the bump outside the band, inside its box": False,
        "the face the frame and block share": True,
    }, read
    assert read["leading"] == {
        "under the band's bump": [["frame"], 0],
        "under the bump outside the band": [[], 1],
        "in the frame over the face it shares": [["frame"], 0],
        "in the block under the face it shares": [[], 1],
        "inside the pillar, no face near": [[], 1],
        "both bumps": [["frame"], 1],
    }, read
    kind, said = read["both bumps read"]
    assert kind == "NoAnswer", said
    assert said.endswith(
        ": 2 element(s); 1 of the 2 in no glass band's leading, so no band is left out for "
        "them. One with a curved side on a small hole or a tight round can be: give a finer "
        "--mesh"
    ), said
    kind, said = read["both in the band read"]
    assert kind == "_Unread", said
    assert "each one it found is in a glass band's leading, frame's" in said, said


@pytest.mark.assembly
@pytest.mark.bands
def test_a_lift_on_a_glass_frame_without_its_band_keeps_its_weight_and_strains_no_less(
    cae: Any, small_glass: Path
) -> None:
    """mqucifer/print-shop#375: lifted by the block, the frame hangs from its bolted border, and
    its panel, the band, stiffens it. Read whole in one pass, and read with the band's stiffness
    left out and its weight kept (`cae_cases/band_forced.py`, as where the whole can't be read):
    the same weight hangs, so the joint carries the same, each bolt no less, and with less to
    carry it the frame moves further. Its band's stiffness matters here: the rest of the frame,
    outside the band, strains more without it than with it, the whole's read there by
    `cae_cases/band_outside.py`. The frame's worst strain read whole is in the band itself,
    which the bound leaves unread: so no part's strain is called a bound, and the reply says the
    band is unread (the operator's ruling on the planted figures)."""
    args = ["load", f"{small_glass.name}/joined.json", "--lift", "block"]
    whole = _forced(cae, "band_outside.py", args)
    assert whole["verdict"] == "OK", whole["text"]
    read = whole["numbers"]
    assert "lower_bound" not in read and "two_passes" not in read
    found = re.search(r"^outside: (.*)$", whole["text"], re.M)
    assert found, whole["text"]
    rest = json.loads(found.group(1))["frame"][0]
    without = _forced(cae, "band_forced.py", args)
    assert without["verdict"] == "OK", without["text"]
    assert without["why"].startswith(
        "read as a bound, frame with its glass band's stiffness left out and its weight kept, "
        "the band unread: "
    ), without["why"]
    kept = without["numbers"]
    lower = kept["lower_bound"]
    assert lower["parts"] == ["frame"] and lower["weight_kept_g"]["frame"] > 0
    assert "Each part's strain isn't one" in without["text"]
    # Every gram hangs, the band's from where it met the frame.
    assert kept["force_n"] == pytest.approx(read["force_n"], rel=1e-6)
    frame = next(one for one in kept["loads"] if one["part"] == "frame")
    frame_whole = next(one for one in read["loads"] if one["part"] == "frame")
    assert frame["grams"] == pytest.approx(frame_whole["grams"], rel=1e-6)
    assert frame["band_mm2"] > 0 and 0 < frame["band_grams"] < frame["grams"]
    # Statics fixes the one joint, everything beyond it hanging from it alone: it carries the
    # full weight's load, as whole, and each of its bolts the same share of it.
    assert lower["statics_fixed"] == ["frame+block"] and lower["shares_not_bound"] == []
    joint, joint_whole = kept["joints"]["frame+block"], read["joints"]["frame+block"]
    assert np.allclose(joint["force_n"], joint_whole["force_n"], atol=1e-3 * read["force_n"])
    bolts = [b["pull_n"] for b in joint["bolts"]]
    bolts_whole = [b["pull_n"] for b in joint_whole["bolts"]]
    assert len(bolts) == len(bolts_whole) == 3
    for one, other in zip(bolts, bolts_whole, strict=True):
        assert one == pytest.approx(other, rel=0.01), (bolts, bolts_whole)
    # Further along the way it hangs, at its middle and at the most.
    assert frame["moves_mm"] > frame_whole["moves_mm"]
    assert kept["most_moves_mm"] > read["most_moves_mm"]
    # The rest of the frame strains more without its band.
    for key in ("across_layers_pct", "stretch_pct"):
        assert kept["parts"]["frame"][key] > rest[key], key
    # Read whole, the frame's worst is in its band, unread here.
    assert read["parts"]["frame"]["across_layers_pct"] > rest["across_layers_pct"]


@pytest.mark.assembly
@pytest.mark.bands
def test_a_lift_on_a_banded_frame_hung_two_ways_says_no_share_in_the_loop_is_a_bound(
    cae: Any,
) -> None:
    """The operator's review of mqucifer/print-shop#376: a banded frame hung from a lifted
    block two ways at once, directly and through a post and an arm (`cae_cases/band_loop.py`).
    Statics fixes none of its joints. Read whole, and with the band's stiffness left out and its
    weight kept (`band_forced.py`): the same weight hangs, but taking the band's stiffness out
    moves load between the two ways, and a joint carries less than whole. So the reply names
    every joint in the loop as one whose share can be more or less, and calls none a bound."""
    shutil.copy(CASES / "band_loop.py", cae.work / "band_loop.py")
    made = host.run(["band_loop.py", "loop"], cae.work, python=True, image=host.CAE_IMAGE)
    assert made.returncode == 0, made.stdout + made.stderr
    args = ["load", "loop/loop.json", "--lift", "block"]
    whole = cae(*args)
    assert whole.verdict == "UNREAD", whole.text  # bonded: what's read is each joint's force
    assert "lower_bound" not in whole.numbers
    without = _forced(cae, "band_forced.py", args)
    assert without["verdict"] == "UNREAD", without["text"]
    kept, read = without["numbers"], whole.numbers
    lower = kept["lower_bound"]
    names = ["arm+block", "frame+block", "post+arm", "post+frame"]
    assert lower["statics_fixed"] == [] and lower["shares_not_bound"] == names
    assert all("statics_force_n" not in read["joints"][n] for n in names)
    assert "can carry more or less than with the band in" in without["text"]
    assert kept["force_n"] == pytest.approx(read["force_n"], rel=1e-6), "every gram hangs"
    change = {
        n: float(np.linalg.norm(kept["joints"][n]["force_n"]))
        - float(np.linalg.norm(read["joints"][n]["force_n"]))
        for n in names
    }
    # A joint in the loop carries less without the band: so a share there isn't a bound.
    assert min(change.values()) < -0.01 * read["force_n"], change


@pytest.mark.assembly
@pytest.mark.bands
def test_parts_where_the_first_pass_s_mesh_won_t_fit_read_back_reads_a_glass_band_s_bound(
    cae: Any, small_glass: Path
) -> None:
    """A design run's assembly on mqucifer/print-shop#376 was killed in `load`'s own process,
    holding its mesh read back: FreeCAD's reader aborts where it meets the memory, so nothing
    could catch it. Now the mesh's need, by its file's size, is held against the container's
    room before it's read. Here a process of its own takes all of the room but a few MB as the
    first pass's mesh is about to be read back (`cae_cases/room_forced.py`): it isn't read, the
    whole is unread for memory, and the traced frame reads its band's lower bound, the container
    standing."""
    args = ["load", f"{small_glass.name}/joined.json", "--weight", "1", "--at", BANDS_AT,
            "--parts"]  # fmt: skip
    forced = _forced(cae, "room_forced.py", args, timeout=host.TWO_PASSES)
    assert forced["verdict"] == "OK", forced["text"]
    assert "killed" not in forced["text"]
    lower = forced["numbers"]["lower_bound"]
    assert lower["parts"] == ["frame"]
    assert lower["why"].startswith(
        "read in two passes, as --parts asks: gmsh meshed the joined parts at a mesh of at most "
    ), lower["why"]
    assert "GiB read back, where the container's memory has " in lower["why"]
    assert forced["why"].startswith(
        "read as a lower bound, frame with its glass band left out, the band unread: "
    ), forced["why"]


@pytest.mark.assembly
@pytest.mark.bands
def test_a_band_s_read_whose_direct_solve_meets_the_memory_is_solved_iteratively(
    cae: Any, plain_frame: Path
) -> None:
    """The operator, on a design run's assembly on mqucifer/print-shop#376: its band's own read
    met the memory in CalculiX's direct solve, and as nothing follows it, it's solved again by
    the iterative solver and corrected, as two passes are. Planted on the plain banded frame
    (`cae_cases/band_iterative_forced.py`): the band's first direct solve meets the memory,
    really, and the band's read is solved iteratively, says so, and reads as the same band's
    read by the direct solver does (`band_forced.py`), within the corrections' residual."""
    args = ["load", f"{plain_frame.name}/joined.json", "--weight", "1", "--at", PLATE_AT]
    direct = _forced(cae, "band_forced.py", args)
    assert direct["verdict"] == "OK", direct["text"]
    assert direct["numbers"]["lower_bound"]["solvers"] == {"mesh": "direct", "coarser": "direct"}
    iterated = _forced(cae, "band_iterative_forced.py", args)
    assert iterated["verdict"] == "OK", iterated["text"]
    assert "killed" not in iterated["text"]
    lower = iterated["numbers"]["lower_bound"]
    assert lower["solvers"] == {"mesh": "iterative, corrected", "coarser": "direct"}, lower
    assert "CalculiX's direct solver met the container's memory" in iterated["text"]
    one, other = iterated["numbers"], direct["numbers"]
    assert one["moves_mm"] == pytest.approx(other["moves_mm"], rel=1e-4)
    for name in ("frame", "block"):
        for key in ("across_layers_pct", "stretch_pct"):
            assert one["parts"][name][key] == pytest.approx(
                other["parts"][name][key], rel=1e-3
            ), (name, key)
    assert np.allclose(
        one["joints"]["frame+block"]["force_n"], other["joints"]["frame+block"]["force_n"],
        atol=1e-4 * one["force_n"],
    )  # fmt: skip
