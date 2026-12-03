"""`load` reading a part as printed, in the bench's second image (mqucifer/print-shop#337): a
solid skin of walls and shells round an infill core, and regions of their own. Needs
`scripts/bench.py build cae`.

The beam of `test_cae.py`, 120 x 20 x 10, held at its root and loaded with 1 kg at its tip,
printed at 2 and 4 walls and at 20, 40 and 60% grid (`cae_cases/make_fixtures.py`, `printed`):
it reads stiffer and stronger as both rise, and moves as a sandwich beam's formula says, with
the skin and core's own section. Each element is read as its layers have it, all skin, all
core, or a blend of the two (`classify`, mqucifer/print-shop#363), its mesh fine at the part's
faces: a few minutes a read, so each is asked once a module (`cae`), and the whole grid of
walls and infill is a `proof`, by hand. Marked `printed`: CI runs them in a job of their own.
"""

from __future__ import annotations

import json
import math
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from print_shop.bench import as_printed, classify, factor, host, infill, load
from print_shop.bench.assembly import MATERIALS
from print_shop.bench.printed import Settings

pytestmark = [pytest.mark.cae, pytest.mark.printed]
CASES = Path(__file__).parent / "cae_cases"
TIP = ("--weight", "1", "--at", "115,10,10")
#: The beam, as the formula reads it: its length to the load, its width and depth, and the
#: material's stiffness, in mm and MPa.
LENGTH, WIDTH, DEPTH, MODULUS, G = 115.0, 20.0, 10.0, 1500.0, 9.80665
#: How far the solve may be from the formula: the solid beam reads 6% under FL³/(3EI), as its
#: load is spread over a patch whose middle is nearer the root (`test_cae.py`), and the printed
#: ones the same, so they're held to it within 8%.
AGREE = 0.08
#: How far the beam's second, coarser mesh may read it from its first (mqucifer/print-shop#363):
#: its movement, and its skin and core, each at its own scale, where resolved. Measured on the
#: 2-20 beam: its skin 3.6% across its layers and 10.3% its stretch, its core 2.7% across; held
#: at 15%, the most of those and half again. Its core's stretch, read in elements more than
#: `load.REFINE_OVER` times its aim, is its mesh's figure, not its cell's: its two meshes 21%
#: apart, said and not held (mqucifer/print-shop#363's review).
SECOND_MOVES = 0.03
SECOND_AGREE = 0.15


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


@pytest.fixture(scope="module")
def cae(tmp_path_factory: pytest.TempPathFactory) -> Any:
    if host.image_id(host.CAE_IMAGE) is None:
        pytest.fail(f"{host.missing(host.CAE_IMAGE)} first")
    work = tmp_path_factory.mktemp("printed")
    shutil.copy(CASES / "make_fixtures.py", work / "make_fixtures.py")
    made = host.run(["make_fixtures.py"], work, python=True, image=host.CAE_IMAGE)
    assert made.returncode == 0, made.stdout + made.stderr

    asked: dict[tuple[str, ...], Answer] = {}

    def ask(*args: str) -> Answer:
        """`load`'s answer to `args`, read once a module: a read as printed takes minutes."""
        words = tuple(str(a) for a in args)
        if words not in asked:
            done = host.run(list(words), work)
            found = re.search(r"saved: (\S+)\.txt and \.json", done.stdout)
            assert found, f"nothing saved: {done.stdout}{done.stderr}"
            record = json.loads((work / f"{found.group(1)}.json").read_text())
            asked[words] = Answer(done.returncode, done.stdout, record)
        return asked[words]

    ask.work = work  # type: ignore[attr-defined]
    return ask


def section(walls: int, density: float, pattern: str = "grid", angle: float = 0.0,
            tall: float = DEPTH) -> tuple[float, float, float]:
    """The beam's section as a sandwich: its EI, the skin's and the core's about their own
    neutral axis, the skin solid and the core its infill's stiffness along the beam
    (`infill.Core`), in N·mm²; that axis's height, and the core's top's, in mm. Its walls are
    Orca's beads' spacing at 0.45 mm lines and 0.2 mm layers (`as_printed.wall_thickness`), and
    its 5 top and 3 bottom layers 0.2 mm, as `make_fixtures.PRINT` has them; `tall` deep."""
    found = infill.core(Settings(pattern=pattern, infill=density, infill_angle=angle),
                        MATERIALS["petg"])
    up, first, second = np.eye(3)[2], np.eye(3)[0], np.eye(3)[1]
    core = infill.pulled(found.stiffness(up, first, second), first)
    side, low, high = as_printed.wall_thickness(walls, 0.45, 0.2), 3 * 0.2, tall - 5 * 0.2
    area, inner = WIDTH * tall, (WIDTH - 2 * side) * (high - low)
    soft = MODULUS - core
    axial = MODULUS * area - soft * inner
    middle = (MODULUS * area * tall / 2 - soft * inner * (low + high) / 2) / axial
    bending = MODULUS * (WIDTH * tall**3 / 12 + area * (tall / 2 - middle) ** 2) - soft * (
        (WIDTH - 2 * side) * (high - low) ** 3 / 12 + inner * ((low + high) / 2 - middle) ** 2
    )
    return float(bending), float(middle), float(high)


def sandwich(walls: int, density: float, pattern: str = "grid", angle: float = 0.0) -> float:
    """How far the beam's tip moves as a sandwich beam, 1 kg at its tip: FL³/(3·EI)."""
    return G * LENGTH**3 / (3 * section(walls, density, pattern, angle)[0])


def stepped(spans: list[tuple[float, float]], kg: float, walls: int = 2,
            density: float = 20) -> float:
    """How far a beam of sections `spans`, each (to x, its depth) from its root out, moves at
    its tip, `kg` there, as a sandwich beam span by span: P∫(L−x)²/EI dx, each span's EI its
    own section's (`section`)."""
    moved, start = 0.0, 0.0
    for end, tall in spans:
        bending = section(walls, density, tall=tall)[0]
        moved += ((LENGTH - start) ** 3 - (LENGTH - end) ** 3) / (3 * bending)
        start = end
    return kg * G * moved


def core_at_root(walls: int, density: float, kg: float = 1.0) -> float:
    """The core's stretch along the beam at its root's top, in %, by the sandwich's own
    section: M·c/EI, the root's moment `kg` at the tip, c the core's top over its neutral
    axis. The plane-sections arithmetic the cell's average must not read under."""
    bending, middle, high = section(walls, density)
    return 100 * kg * G * LENGTH * (high - middle) / bending


def worst(answer: Answer) -> float:
    """What bends the bar nearest its limit, as a share of the limit: the skin's pull across
    its layers and its stretch, and each core's stretch. A core's own pull across its layers
    is judged too, but not here: next to the clamped root, where its bottom shells are pushed
    along it, a stiffer core takes more of the clamp's hold (at 2 walls, 0.166%, 0.187% and
    0.192% at 20, 40 and 60%, all under its 0.48%), while what bends the bar falls."""
    beam = answer.numbers["parts"]["beam"]
    shares = [beam["across_layers_pct"] / beam["across_limit_pct"],
              beam["stretch_pct"] / beam["stretch_limit_pct"]]
    for core in beam["cores"]:
        shares.append(core["stretch_pct"] / core["stretch_limit_pct"])
        assert core["across_layers_pct"] < core["across_limit_pct"]
    return float(max(shares))


def read_or_cornered(answer: Answer) -> None:
    """Read, OK; or, where a held face's edge or a sharp inside corner has no one figure in any
    mesh, its two meshes either side of a limit, DISAGREE, the reply saying to round it: the
    honest answer there (mqucifer/print-shop#363's review, the operator's ruling)."""
    assert answer.verdict in ("OK", "DISAGREE"), answer.text
    if answer.verdict == "DISAGREE":
        assert "round it" in answer.text, answer.text


def held_to_its_layers(cell: dict[str, Any]) -> None:
    """A printed cell's mesh holds its core as Orca's layers do, band by band of its layers,
    its wedges' volume less (`classify.checked`): short of it by no more than
    `as_printed.SHORT`, the unsafe side, and over it by no more than `as_printed.AGREE`; every
    layer read; and every element told skin, core or one blend of them."""
    assert cell["layers_unread"] == 0, cell
    assert cell["band_short_pct"] <= 100 * as_printed.SHORT, cell
    assert cell["band_over_pct"] <= 100 * as_printed.AGREE, cell
    kinds = ("skin", "core", "laminate", "column", "series")
    assert sum(cell[f"{k}_elements"] for k in kinds) == cell["elements"], cell
    # Its skin as wedges on its faces: every triangle but those held, thin, leaving the part
    # or turned inside out (`wedges.layer`).
    assert cell["wedges"] > 0, cell
    left = ("held", "thin", "outside", "inverted")
    assert cell["part_wedges"] + sum(cell[f"faces_{k}"] for k in left) == cell["faces"], cell


def bar(answer: Answer, walls: int, density: int) -> None:
    """The printed beam at `walls` and `density`: read OK, as the sandwich formula says, its
    walls, shells and core as its layers have them."""
    assert answer.verdict == "OK" and answer.code == 0, answer.text
    beam = answer.numbers["parts"]["beam"]
    assert beam["printed"] and len(beam["cores"]) == 1
    assert beam["cores"][0]["pattern"] == "grid"
    assert beam["cores"][0]["density_pct"] == density
    assert answer.numbers["moves_mm"] == pytest.approx(sandwich(walls, density), rel=AGREE)
    # Its core averaged over its own cell, never under the section's own arithmetic at its root.
    core = beam["cores"][0]
    assert core["stretch_pct"] >= core_at_root(walls, density), core
    assert core["cell_mm"] == pytest.approx(infill.cell_mm(
        "grid", density, as_printed.wall_thickness(1, 0.45, 0.2)), abs=1e-3)
    printed = answer.numbers["printed"]["beam"][0]
    side = as_printed.wall_thickness(walls, 0.45, 0.2)
    assert printed["walls_mm"] == pytest.approx(side, abs=1e-3)
    assert printed["top_mm"] == pytest.approx(1.0)
    assert printed["bottom_mm"] == pytest.approx(0.6)
    assert printed["core_mm3"] == pytest.approx(
        (120 - 2 * side) * (20 - 2 * side) * (10 - 1.6), rel=0.01)
    held_to_its_layers(printed)


@pytest.mark.printed_slow
def test_a_printed_bar_reads_stiffer_and_stronger_as_its_walls_and_infill_rise(cae: Any) -> None:
    """At 2 walls and 20%, and 4 walls and 60%, the beam bends as the sandwich formula says
    within `AGREE`, less than all core and more than solid; the stiffer stronger. Its two
    meshes read its core alike: within 5% where it's resolved; within `SECOND_AGREE` where
    `load.HELD_FINEST` stops the aim short of half its cell, as at 60%, its 1.36 mm cell's
    0.68 mm, about one element to a cell, or where its worst lies within a cell of a held
    face's edge, and the record and the reply say so (the operator's rulings on
    mqucifer/print-shop#363)."""
    solid = cae("load", "load/one.json", *TIP)
    low = cae("load", "load/printed-2-20.json", *TIP)
    high = cae("load", "load/printed-4-60.json", *TIP)
    bar(low, 2, 20)
    bar(high, 4, 60)
    assert solid.numbers["moves_mm"] < high.numbers["moves_mm"] < low.numbers["moves_mm"]
    assert worst(high) < worst(low)
    # Each core read at its own cell's scale at the clamped root, the same on both meshes: the
    # 60% core's cell, 1.36 mm, finer than the mesh, its held face meshed at twice it.
    for answer, stopped in ((low, False), (high, True)):
        core = answer.numbers["parts"]["beam"]["cores"][0]
        assert bool(core.get("floor_stopped")) == stopped, core
        if stopped:
            assert core["floor_stopped"]["floor_mm"] == load.HELD_FINEST, core
            assert "unresolved: its cell" in answer.text, answer.text
        # Within a cell of a held face's edge, where the rigid hold is singular, a reading is
        # unresolved too, said, its meshes to `SECOND_AGREE` (the operator's ruling, (B)): the
        # 2-20's worst lay 2.2 mm from its clamp's bottom edge, its meshes 0.8% apart on one
        # platform's mesh and 8.2% on another's.
        edged = any(one["reading"] == "stretch" for one in core.get("held_edge") or ())
        if edged:
            assert "from a held face's edge" in answer.text, answer.text
        agree = SECOND_AGREE if stopped or edged else 0.05
        said = {k: core.get(k) for k in ("cell_mm", "stretch_pct", "coarse_stretch_pct",
                                         "stretch_at", "stretch_cell_mesh_mm",
                                         "across_layers_pct", "coarse_across_layers_pct",
                                         "across_at", "across_cell_mesh_mm", "floor_stopped")}
        said["refined"] = len(answer.numbers.get("refined") or [])
        assert core["coarse_stretch_pct"] == pytest.approx(core["stretch_pct"], rel=agree), said
    cell = high.numbers["printed"]["beam"][0]
    assert cell["held_mesh_mm"] == pytest.approx(2 * cell["cell_mm"], rel=1e-3)
    assert low.numbers["printed"]["beam"][0]["held_mesh_mm"] is None
    # The solid beam is read as before: one material, no cores.
    assert "printed" not in solid.numbers
    assert solid.numbers["moves_mm"] == pytest.approx(1.870, abs=0.002)


@pytest.mark.proof
def test_the_whole_grid_of_walls_and_infill_reads_in_order(cae: Any) -> None:
    """Each of 2 and 4 walls at 20, 40 and 60%: each as the formula says, and each step up in
    walls or infill stiffer and stronger. Six reads as printed, past CI's job: by hand."""
    read = {(w, d): cae("load", f"load/printed-{w}-{d}.json", *TIP)
            for w in (2, 4) for d in (20, 40, 60)}
    for (walls, density), answer in read.items():
        bar(answer, walls, density)
    for walls in (2, 4):
        moves = [read[(walls, d)].numbers["moves_mm"] for d in (20, 40, 60)]
        shares = [worst(read[(walls, d)]) for d in (20, 40, 60)]
        assert moves == sorted(moves, reverse=True) and len(set(moves)) == 3
        assert shares == sorted(shares, reverse=True) and len(set(shares)) == 3
    for density in (20, 40, 60):
        assert read[(4, density)].numbers["moves_mm"] < read[(2, density)].numbers["moves_mm"]
        assert worst(read[(4, density)]) < worst(read[(2, density)])


def forced(cae: Any, mode: str, *args: str) -> Answer:
    """`load` with one step forced (`cae_cases/load_forced.py`), read once a module, with the
    hour a read as printed has, as a script's limit is otherwise `host.TIMEOUT`'s."""
    work: Path = cae.work
    asked: dict[tuple[str, tuple[str, ...]], Answer] = cae.__dict__.setdefault("forced", {})
    if (mode, args) not in asked:
        shutil.copy(CASES / "load_forced.py", work / "load_forced.py")
        done = host.run(["load_forced.py", mode, *args], work, python=True, image=host.CAE_IMAGE,
                        timeout=host.TWO_PASSES)  # fmt: skip
        found = re.search(r"saved: (\S+)\.txt and \.json", done.stdout)
        assert found, done.stdout + done.stderr
        asked[(mode, args)] = Answer(done.returncode, done.stdout,
                                     json.loads((work / f"{found.group(1)}.json").read_text()))
    return asked[(mode, args)]


def test_a_refined_read_too_slow_for_the_direct_solver_is_solved_iteratively(cae: Any) -> None:
    """mqucifer/print-shop#363, the operator's ruling: where a refined printed read's direct
    solve is projected past half the time left, it's solved by the iterative solver and
    corrected, held to the same balance, so it ends; it reads as the direct solver does, and
    the reply says which solver read it and why. Planted with a second left (`slow`)."""
    slow = forced(cae, "slow", "load", "load/printed-2-20.json", *TIP)
    direct = cae("load", "load/printed-2-20.json", *TIP)
    assert slow.numbers.get("refined"), slow.text
    assert "projected to take" in slow.text and "iterative solver" in slow.text, slow.text
    assert slow.verdict == direct.verdict, slow.text
    assert slow.numbers["moves_mm"] == pytest.approx(direct.numbers["moves_mm"], rel=1e-3)


def test_a_read_whose_layer_rings_are_wrong_is_refused(cae: Any) -> None:
    """mqucifer/print-shop#363's review: the band check's "Orca's" side is the same rings the
    elements are clipped by, so a wrong reading of them it can't see. Each part's rings are
    held to OCCT's on its B-rep at layers spread over its height (`classify.Layered.
    against_brep`): rings 0.1 mm too small all round are refused, saying so; the right ones
    read, within `classify.RINGS_FARTHEST_MM`."""
    wrong = forced(cae, "wrong-rings", "load", "load/printed-2-20.json", *TIP)
    assert wrong.verdict == "NO ANSWER", wrong.text
    assert "OCCT's on its B-rep" in wrong.text, wrong.text
    right = forced(cae, "plain", "load", "load/printed-2-20.json", *TIP)
    cell = right.numbers["printed"]["beam"][0]
    assert cell["rings_layers"] >= classify.RINGS_SAMPLES - 1 and cell["rings_unchecked"] is None
    assert cell["rings_farthest_mm"] <= classify.RINGS_FARTHEST_MM, cell


def bowed_up_at(cae: Any) -> str:
    """Where the lofted bar is loaded, over the middle of its section at x 110."""
    work: Path = cae.work
    at = json.loads((work / "load/bowed-at.json").read_text())["bowed-up"]
    return ",".join(f"{v:g}" for v in at)


@pytest.mark.parametrize(("kind", "walls", "density"), [("walls", 4, 20), ("infill", 2, 50)])
def test_a_bar_with_a_box_round_its_latch_reads_as_printed_the_box_s_rings_where_read(
    cae: Any, kind: str, walls: int, density: int,
) -> None:
    """mqucifer/print-shop#441: the lofted bar, its sides B-spline, with a box round its
    middle as round a latch, of 4 walls or 50%, reads as printed, OK, with the box's own
    figures. With 4 walls it was refused, its rings 0.43 mm from OCCT's: OCCT's 2D cut of its
    core inside 4 walls, bounded by offset curves, kept strips of its shells, where the same
    faces cut as polygons were GEOS's; and the box's walls were held over the whole layer, where
    no element is read by them. Each cell's rings are held where they're read: the part's own
    over the whole layer, the box's 4 walls within the box and as far round it as an element
    read by them reaches, and the box's 50%, rings the part's own, with the part's."""
    answer = forced(cae, "unrefined", "load", f"load/printed-bowed-up-{kind}.json",
                    "--weight", "1", "--at", bowed_up_at(cae))  # fmt: skip
    assert answer.verdict == "OK" and answer.code == 0, answer.text
    cells = {c["cell"]: c for c in answer.numbers["printed"]["bar"]}
    assert set(cells) == {"latch", "the part"}
    latch, own = cells["latch"], cells["the part"]
    assert latch["walls_mm"] == pytest.approx(as_printed.wall_thickness(walls, 0.45, 0.2),
                                              abs=1e-3)  # fmt: skip
    assert own["walls_mm"] == pytest.approx(as_printed.wall_thickness(2, 0.45, 0.2), abs=1e-3)
    cores = {c["cell"]: c for c in answer.numbers["parts"]["bar"]["cores"]}
    assert cores["latch"]["density_pct"] == density and cores["the part"]["density_pct"] == 20
    # The box holds 20 mm of the bar's 120 along it, and its core is its own.
    assert 0 < latch["core_mm3"] < own["core_mm3"], (latch, own)
    for cell in (latch, own):
        held_to_its_layers(cell)
        assert cell["rings_unchecked"] is None, cell
        assert cell["rings_farthest_mm"] <= classify.RINGS_FARTHEST_MM, cell
        assert cell["rings_area_of_bound"] <= 1, cell
    assert own["rings_layers"] >= classify.RINGS_SAMPLES - 1 and own["rings_reach_mm"] is None
    if walls == 2:
        assert latch["rings_reach_mm"] is None, latch
    else:
        assert latch["rings_layers"] >= 1 and latch["rings_reach_mm"] > 0, latch
        assert "within its region and" in answer.text, answer.text


def test_a_bar_with_a_box_whose_mesh_is_shifted_is_refused(cae: Any) -> None:
    """mqucifer/print-shop#441: the check holds each cell's rings where they're read, never
    looser. The lofted bar with its box of 4 walls, the mesh its layers' rings are read from
    moved `load_forced.SHIFT_MM` across its layers, as a mesh that doesn't hold to its B-rep:
    its core the same in area, so the band check can't see it, and the rings check refuses
    it."""
    shifted = forced(cae, "shifted-mesh", "load", "load/printed-bowed-up-walls.json",
                     "--weight", "1", "--at", bowed_up_at(cae))  # fmt: skip
    assert shifted.verdict == "NO ANSWER", shifted.text
    assert "core rings" in shifted.text and "OCCT's on its B-rep" in shifted.text, shifted.text


def test_a_box_s_rings_alone_wrong_are_refused_naming_the_box(cae: Any) -> None:
    """The cold review of mqucifer/print-shop#441: an error only the box's settings show is
    refused, by the box's rings, held where they're read. The lofted bar with its box of 4
    walls, the box's cell's rings alone moved `load_forced.SHIFT_MM` across its layers, the
    part's own right: refused, naming the box's settings."""
    shifted = forced(cae, "shifted-region-rings", "load", "load/printed-bowed-up-walls.json",
                     "--weight", "1", "--at", bowed_up_at(cae))  # fmt: skip
    assert shifted.verdict == "NO ANSWER", shifted.text
    assert "core rings for latch's settings, within it and" in shifted.text, shifted.text


def test_a_turned_part_s_box_past_its_ends_has_its_rings_held_where_it_holds_the_part(
    cae: Any,
) -> None:
    """mqucifer/print-shop#443's real part, a leg printed turned over whose latch box
    overhung it, read NO ANSWER, its box's rings infinitely far from OCCT's. The bar on its
    side, its layers along y, printed own -y up, with a box of 4 walls round its last 40 mm,
    past both its ends along its layers and past its tip: it reads, the box's rings held at
    layers it shares with the bar, each within the bound, none infinitely apart."""
    answer = forced(cae, "unrefined", "load", "load/printed-side-latch.json", "--weight", "1",
                    "--at", "100,10,10")  # fmt: skip
    read_or_cornered(answer)
    cells = {c["cell"]: c for c in answer.numbers["printed"]["bar"]}
    assert set(cells) == {"latch", "the part"}
    for cell in cells.values():
        held_to_its_layers(cell)
        assert cell["rings_farthest_mm"] <= classify.RINGS_FARTHEST_MM, cell
        assert cell["rings_area_of_bound"] <= 1, cell
    latch = cells["latch"]
    assert latch["rings_layers"] >= classify.RINGS_SAMPLES - 1, latch
    assert latch["rings_reach_mm"] is not None, latch


def test_a_short_box_between_the_part_s_sampled_layers_has_its_rings_held(cae: Any) -> None:
    """The cold review of mqucifer/print-shop#441: a box of 4 walls 0.5 mm tall across the
    beam, its layers 10 to 12, between the 12 of its 50 the part's own rings are held at, the
    8th and 13th: its rings are held at its own layers, not passed at none, and it reads."""
    answer = forced(cae, "unrefined", "load", "load/printed-short-box.json", *TIP)
    read_or_cornered(answer)
    whole = {int(k) for k in np.linspace(0, 49, classify.RINGS_SAMPLES)}
    assert not whole & {10, 11, 12}
    cells = {c["cell"]: c for c in answer.numbers["printed"]["beam"]}
    latch = cells["latch"]
    assert latch["rings_layers"] >= 1 and latch["rings_reach_mm"] is not None, latch
    assert latch["rings_farthest_mm"] <= classify.RINGS_FARTHEST_MM, latch
    assert latch["walls_mm"] == pytest.approx(as_printed.wall_thickness(4, 0.45, 0.2), abs=1e-3)


#: The footed bar's load (mqucifer/print-shop#481, `make_fixtures.footed`): at its middle, spread
#: over 10 mm, so it's bent there rather than pressed. At 27.3 kg the 60% cylinder there, read on
#: the bar's own mesh as before, has its limit between its two meshes' figures. The bar round it
#: fails elsewhere, its skin across its layers by its feet, whichever way it's read.
FOOTED = ("--weight", "27.3", "--at", "60,10,15", "--over", "10")


def _middle(answer: Answer) -> dict[str, Any]:
    return dict({c["cell"]: c for c in answer.numbers["parts"]["bar"]["cores"]}["middle"])


def _middle_agrees(answer: Answer) -> dict[str, Any]:
    """The footed bar's cylinder read at its own scale: meshed 3 elements across its 6 mm on the
    coarser mesh and 4.5 on the finer, said so; its two meshes on one side of its limit and
    within `SECOND_AGREE`, never named either side of it."""
    said = answer.text.splitlines()[0]
    assert answer.verdict != "DISAGREE" or "core in middle" not in said, said
    (meshed,) = answer.numbers["regions_meshed"]
    assert meshed == {"part": "bar", "region": "middle", "width_mm": 6.0, "mesh_mm": 1.333,
                      "coarse_mesh_mm": 2.0, "meshed_finer": True}
    assert "bar's middle, 6 mm across, at 1.33 mm and 2 on the coarser mesh" in answer.text
    region = _middle(answer)
    for key, limit in (("stretch_pct", "stretch_limit_pct"),
                       ("across_layers_pct", "across_limit_pct")):
        assert max(region[key], region[f"coarse_{key}"]) <= region[limit], region
    # Bent along the bar, its stretch is its figure near its limit: its two meshes alike. Across
    # its layers it's next to nothing, a sixth of its limit or less on CI's mesh, either side.
    assert region["stretch_pct"] == pytest.approx(region["coarse_stretch_pct"],
                                                  rel=SECOND_AGREE), region
    return region


def test_a_small_denser_region_at_a_bent_bar_s_peak_disagrees_unless_meshed_to_its_width(
    cae: Any,
) -> None:
    """mqucifer/print-shop#481: a bar standing on two feet, bent at its middle, with a cylinder
    of 60% there, 6 mm across, under its mesh's 7.5 mm, as a settings study's local fix is. Where
    nothing meshes it again finer, as on a real part's study the core refinement didn't, read as
    before it's one or two elements across, its figure the mesh's, and its two meshes read it
    either side of its limit: DISAGREE, its core named. Meshed to its width, by that alone, it
    agrees."""
    today = forced(cae, "unrefined", "load", "load/footed-region.json", *FOOTED)
    assert today.verdict == "DISAGREE", today.text
    assert "the part bar's core in middle is stretched by" in today.text, today.text
    assert "regions_meshed" not in today.numbers
    _middle_agrees(forced(cae, "regions-only", "load", "load/footed-region.json", *FOOTED))


def test_a_small_denser_region_reads_no_higher_than_the_bar_there(cae: Any) -> None:
    """mqucifer/print-shop#481: the footed bar's 60% cylinder, read with everything a read does,
    agrees on its two meshes, and its stretch is no higher than the bar's own at that place,
    the same cylinder at the bar's 20%, read the same way: a denser region can't read weaker
    than the part round it. At 10 kg, as at 27.3 kg the bar's own read meets the balance
    check's refusal on CI's mesh (filed as housekeeping); the read is linear in its load. Apart
    from the test above, as each read as printed takes minutes and one shard held them all."""
    light = ("--weight", "10", *FOOTED[2:])
    region = _middle_agrees(cae("load", "load/footed-region.json", *light))
    without = _middle(cae("load", "load/footed-probe.json", *light))
    assert region["density_pct"] == 60 and without["density_pct"] == 20
    assert max(region["stretch_pct"], region["coarse_stretch_pct"]) <= min(
        without["stretch_pct"], without["coarse_stretch_pct"]), (region, without)


def test_a_core_s_worst_left_past_the_places_meshed_again_is_meshed_again_once(
    cae: Any,
) -> None:
    """mqucifer/print-shop#481, the operator's (b): the footed bar alone at 15 kg has 16 places
    its core reads near its limit; with the cap forced to 1 (`load_forced.py cap:1`), as a real
    part has more places than `REFINE_MOST`, the one meshed again is by one foot, and its core's
    worst across its layers lay by the other, in coarse elements on both meshes, past it. It's
    meshed again round that too, once, the first place kept: read in elements fine enough for
    its cell, resolved, its two meshes within `SECOND_AGREE`, and the reply says so."""
    answer = forced(cae, "cap:1", "load", "load/footed.json", "--weight", "15", "--at",
                    "60,10,15", "--over", "10")  # fmt: skip
    read_or_cornered(answer)
    first, worst = answer.numbers["refined"]
    assert not first.get("worst") and worst["worst"] and worst["reading"] == "across"
    assert worst["first_cell_mesh_mm"] > load.REFINE_OVER * load.REFINE_SIZE_CELLS * 4.07
    assert [s["refined_places"] for s in answer.numbers["steps"]] == [0, 0, 1, 1, 2, 2]
    assert "and once more, round 1 place(s) where a core's worst lay past those" in answer.text
    (core,) = answer.numbers["parts"]["bar"]["cores"]
    assert not core.get("worst_moved") and not core.get("unresolved"), core
    assert core["across_layers_pct"] == pytest.approx(core["coarse_across_layers_pct"],
                                                      rel=SECOND_AGREE)  # fmt: skip


def test_a_core_s_worst_that_moves_again_past_the_places_meshed_again_is_never_ok(
    cae: Any,
) -> None:
    """The operator's review of mqucifer/print-shop#481: the footed bar alone at 15 kg, the cap
    forced to 1 and each place reaching only `HELD_ZONE` (`load_forced.py cap:1,cells:0.1`), so
    its core's worst, meshed again round once more, lies again past every place, in coarse
    elements, in doubt. Read once more and no further, its verdict is NO ANSWER naming each
    such place, never OK, though its figures are under their limits."""
    answer = forced(cae, "cap:1,cells:0.1", "load", "load/footed.json", "--weight", "15",
                    "--at", "60,10,15", "--over", "10")  # fmt: skip
    assert answer.verdict == "NO ANSWER", answer.text
    assert "past every place meshed again: read in elements coarser than its aim, in doubt" \
        in answer.text, answer.text
    steps = [s["refined_places"] for s in answer.numbers["steps"]]
    assert len(steps) == 6 and steps[:4] == [0, 0, 1, 1] and steps[4] == steps[5] > 1, steps
    (core,) = answer.numbers["parts"]["bar"]["cores"]
    assert core["worst_moved"], core
    for one in core["worst_moved"]:
        assert f"at {load._xyz(one['at'])} in {one['mesh_mm']:g} mm elements" in answer.text
    for key, limit in (("across_layers_pct", "across_limit_pct"),
                       ("stretch_pct", "stretch_limit_pct")):
        assert max(core[key], core[f"coarse_{key}"]) < core[limit], core


def test_a_region_with_no_element_on_the_coarser_mesh_is_no_answer_naming_it(cae: Any) -> None:
    """mqucifer/print-shop#481: the footed bar's cylinder 3 mm across, nothing meshed finer
    (`unrefined`, as where a read already fails beyond doubt): no element of the coarser mesh
    is in it, and the read stopped on "zip() argument 2 is shorter than argument 1". Read on
    one mesh only, its core has no second check: NO ANSWER naming it, never a figure. At 10 kg,
    under the weight from which the balance check refuses this bar (filed as housekeeping)."""
    answer = forced(cae, "unrefined", "load", "load/footed-small.json", "--weight", "10",
                    *FOOTED[2:])  # fmt: skip
    assert answer.verdict == "NO ANSWER", answer.text
    assert "the part bar's core in middle has no element on the coarser mesh" in answer.text
    assert "zip()" not in answer.text


def test_a_region_too_thin_to_mesh_three_across_within_memory_is_no_answer_naming_it(
    cae: Any,
) -> None:
    """mqucifer/print-shop#481: the beam's box of 4 walls 0.5 mm tall across it: 3 elements
    across its 0.5 mm, on the coarser mesh, past the container's memory. It's said plainly,
    before anything is meshed, and the read is NO ANSWER for it, never a figure."""
    answer = cae("load", "load/printed-short-box.json", *TIP)
    assert answer.verdict == "NO ANSWER", answer.text
    assert "no figure for beam's region latch, 0.5 mm across at its narrowest" in answer.text
    assert "Make it wider, across the section it's in" in answer.text, answer.text


#: How near the iterative solver, balanced to `load.RESIDUAL`, reads a planted part to the
#: direct one: a part in a hundred thousand, as at 1e-6 the 2-20 beam and the joined halves
#: read every figure the same as direct to all six it prints (the Sponsor's choice on
#: mqucifer/print-shop#363, `docs/bench.md`).
ITERATED_AGREE = 1e-5
#: A joint's force and moment are saved to 4 places (`load._list`): one of their last.
SAVED_PLACE = 1e-4


@pytest.mark.printed_slow
@pytest.mark.parametrize("name", ["2-20", "two"])
def test_the_iterative_solver_reads_a_printed_part_as_the_direct_one_does(
    cae: Any, name: str,
) -> None:
    """The beam at 2 walls and 20%, and its two halves bolted, each skin a layer of wedges on
    its faces, by CalculiX's direct solver and by its iterative one from the start, balanced by
    `load`'s corrections to `load.RESIDUAL`, 1e-6 (`cae_cases/load_forced.py`, `iterative`):
    the same movement, verdict, each part's skin and core and the joint's force, moment and
    bolt's pull, to `ITERATED_AGREE`, so as each figure reads."""
    direct = cae("load", f"load/printed-{name}.json", *TIP)
    iterated = forced(cae, "iterative", "load", f"load/printed-{name}.json", *TIP)
    assert direct.verdict == iterated.verdict != "NO ANSWER", direct.text + iterated.text
    assert "iterative" not in direct.text and "iterative" in iterated.text
    assert f"more than the {load.RESIDUAL:g}" not in iterated.text
    assert iterated.numbers["moves_mm"] == pytest.approx(direct.numbers["moves_mm"],
                                                          rel=ITERATED_AGREE)  # fmt: skip
    for part, theirs in direct.numbers["parts"].items():
        mine = iterated.numbers["parts"][part]
        for key in ("across_layers_pct", "stretch_pct"):
            assert mine[key] == pytest.approx(theirs[key], rel=ITERATED_AGREE), (part, key)
            for one, other in zip(mine.get("cores", []), theirs.get("cores", []), strict=True):
                assert one[key] == pytest.approx(other[key], rel=ITERATED_AGREE), (part, key)
    for joint, theirs in (direct.numbers.get("joints") or {}).items():
        mine = iterated.numbers["joints"][joint]
        # Each component as the record keeps it, to 4 places (`load._list`), so within one of
        # its last: the halves' joint carries 9.80665 N, 1 kg's weight, on a rounding's edge.
        for key in ("force_n", "moment_nmm"):
            assert mine[key] == pytest.approx(theirs[key], rel=ITERATED_AGREE,
                                              abs=SAVED_PLACE), (joint, key)  # fmt: skip
        assert mine["bolt_pull_n"] == pytest.approx(theirs["bolt_pull_n"], rel=ITERATED_AGREE)


#: What a reply says that's no reading, masked to compare two reads' every figure: each time,
#: the residual each read's corrections left, and which solved them.
UNREAD = (r"\d+(\.\d+)? s\b", r"to \d\.\d\de-\d\d of the load", r"^ran: .*$", r"^saved: .*$",
          r", each solved on load's own factor of the stiffness, factorised once")


def unread(text: str) -> str:
    for said in UNREAD:
        text = re.sub(said, "", text, flags=re.M)
    return text


def test_the_corrections_on_load_s_own_factor_read_as_calculix_s_own_do(cae: Any) -> None:
    """mqucifer/print-shop#409: the halves bolted, each pass's direct solve corrected on `load`'s
    own factor of its stiffness, factorised once, and CalculiX writing each correction from the
    movement it solved, where CalculiX solved each again (`load_forced.py`, `ccx-corrections`):
    the reply says every reading the same, each figure as it prints, the joint's force too; and
    each pass says it was corrected so, under `load.RESIDUAL`."""
    own = cae("load", "load/printed-two.json", *TIP)
    again = forced(cae, "ccx-corrections", "load", "load/printed-two.json", *TIP)
    assert own.verdict == again.verdict == "OK", own.text + again.text
    assert unread(own.text) == unread(again.text)
    assert "own factor" not in again.text
    steps = own.numbers["steps"]
    assert all(s["own_factor"] and len(s["own_factor"]["corrections_s"]) == len(s["residuals"]) - 1
               and s["residuals"][-1] <= load.RESIDUAL for s in steps), steps  # fmt: skip
    assert all(s["own_factor"] is None for s in again.numbers["steps"])
    # K held to CalculiX's reaction at the held faces at every correction, and not nearly
    # singular (mqucifer/print-shop#409's review).
    assert all(0 < a <= factor.REACTION for s in steps for a in s["own_factor"]["reaction_apart"])
    assert all(len(s["own_factor"]["reaction_apart"]) == len(s["own_factor"]["corrections_s"])
               and s["own_factor"]["rcond"] >= factor.RCOND
               and not s["own_factor"]["nearly_singular"] for s in steps), steps  # fmt: skip
    assert "nearly singular" not in own.text
    for part, theirs in again.numbers["parts"].items():
        for key in ("across_layers_pct", "stretch_pct"):
            assert own.numbers["parts"][part][key] == pytest.approx(theirs[key], rel=1e-9)
    joint, theirs = own.numbers["joints"]["root+tip"], again.numbers["joints"]["root+tip"]
    for key in ("force_n", "moment_nmm"):
        assert joint[key] == pytest.approx(theirs[key], abs=SAVED_PLACE), key
    assert joint["bolt_pull_n"] == pytest.approx(theirs["bolt_pull_n"], rel=1e-6)


#: Why CHOLMOD can't factorise a K that isn't positive definite, as the reply says it.
NOT_DEFINITE = ("its stiffness isn't positive definite, as a held body's is: CHOLMOD found it "
                "singular or indefinite, so it has no factor")  # fmt: skip


@pytest.mark.parametrize("mode", ["indefinite-k", "singular-k", "wrong-k"])
def test_a_stiffness_that_isn_t_calculix_s_leaves_the_corrections_to_calculix(
    cae: Any, mode: str
) -> None:
    """mqucifer/print-shop#409's review: the halves bolted, with `load`'s own K made indefinite,
    singular, or wrong by a part in a hundred in every element, the held faces' rows too, as a
    K wrong the same way as the balance would be (`load_forced.py`). CHOLMOD refuses the first
    two, and the third is factorised and balances, but CalculiX's reaction at the held faces to
    the first correction's movement isn't K's. Each pass's corrections are then CalculiX's own,
    and the reply reads as with CalculiX's own corrections asked for, every figure, but for
    saying why."""
    wrong = forced(cae, mode, "load", "load/printed-two.json", *TIP)
    again = forced(cae, "ccx-corrections", "load", "load/printed-two.json", *TIP)
    assert wrong.verdict == again.verdict == "OK", wrong.text + again.text
    steps = wrong.numbers["steps"]
    assert steps and all(len(s["residuals"]) > 1 for s in steps), steps
    for one in steps:
        made = one["own_factor"]
        if mode == "wrong-k":
            assert made["corrections_s"] == [], one
            assert made["reaction_apart"] == [pytest.approx(0.01, rel=0.01)], one
            assert re.fullmatch(
                r"CalculiX's reaction at the held faces to the correction's movement is "
                r"\S+ of the largest from load's stiffness's, more than the \S+ it's held to, "
                r"so that stiffness isn't CalculiX's", one["unfactored"]), one  # fmt: skip
        else:
            assert made is None and one["unfactored"] == NOT_DEFINITE, one
    text = wrong.text
    for why in {s["unfactored"] for s in steps}:
        said = f", each solved by CalculiX again, as {why}"
        assert said in text, text
        text = text.replace(said, "")
    assert "own factor" not in text
    assert unread(text) == unread(again.text)
    for part, theirs in again.numbers["parts"].items():
        for key in ("across_layers_pct", "stretch_pct"):
            assert wrong.numbers["parts"][part][key] == pytest.approx(theirs[key], rel=1e-9)
    joint, theirs = wrong.numbers["joints"]["root+tip"], again.numbers["joints"]["root+tip"]
    for key in ("force_n", "moment_nmm"):
        assert joint[key] == pytest.approx(theirs[key], abs=SAVED_PLACE), key
    assert joint["bolt_pull_n"] == pytest.approx(theirs["bolt_pull_n"], rel=1e-6)


def test_load_s_own_stiffness_is_calculix_s(cae: Any) -> None:
    """mqucifer/print-shop#409: the K the corrections are solved on, assembled from each
    element's own stiffness, CalculiX's integration points, is CalculiX's own, stored by
    CalculiX from the same input (`factor.matrix_input`): at every pass of the halves, the same
    equations and entries; assembled from the input as it's written, FreeCAD's nodes to
    thirteen figures and `load`'s wedges' nodes and constants to nine, each entry within a part
    in a million million of the largest, 4e-14 measured; and from `load`'s own, unrounded,
    within a part in a million, 2e-7 measured, as a skin's wedges are thin, so nine figures of a
    node 100 mm out move a wedge's depth by a part in a few million. That's the K `load`'s
    balance is measured with."""
    said = cae.work / "stiffness.txt"
    said.unlink(missing_ok=True)
    forced(cae, "stiffness", "load", "load/printed-two.json", *TIP)
    passes = said.read_text().splitlines()
    assert len(passes) == 4, passes
    for one in passes:
        found = re.fullmatch(r"stiffness: (\d+) equations, (\d+) entries and CalculiX's (\d+), "
                             r"apart by (\S+) of the largest, (\S+) as written, unmapped (\d+)",
                             one)  # fmt: skip
        assert found, one
        assert found.group(2) == found.group(3) and found.group(6) == "0", one
        assert float(found.group(4)) < 1e-6, one
        assert float(found.group(5)) < 1e-12, one


def test_the_second_check_reads_the_wedges_meshed_again_with_the_solid(cae: Any) -> None:
    """mqucifer/print-shop#363: the beam's skin is laid as wedges on each mesh's own faces, so
    its coarser mesh is a second reading of it: it moves within `SECOND_MOVES` of the first,
    and its skin and core, each read at its own scale, within `SECOND_AGREE`; and its core's
    peak at its elements is left unjudged beside its cell's."""
    fine = cae("load", "load/printed-2-20.json", *TIP)
    place = fine.numbers["loads"][0]
    first = place.get("mesh_moves_mm", place["moves_mm"])
    assert place["coarse_moves_mm"] == pytest.approx(first, rel=SECOND_MOVES)
    beam = fine.numbers["parts"]["beam"]
    core = beam["cores"][0]
    aim = load.REFINE_OVER * max(load.REFINE_SIZE_CELLS * core["cell_mm"], load.HELD_FINEST)
    for one in (beam, core):
        for key, cell in (("across_layers_pct", "across"), ("stretch_pct", "stretch")):
            if one is core and core[f"{cell}_cell_mesh_mm"] > aim:
                continue  # unresolved, its mesh's figure: said, not held
            assert one[f"coarse_{key}"] == pytest.approx(one[key], rel=SECOND_AGREE), (key, one)
    # Read at its elements' own points, each averaged in the layers' plane (the Sponsor's
    # middle path): its root's stretch over the whole cell, said beside it and never judged,
    # is lower, the point read the safer.
    core = beam["cores"][0]
    assert core["at_elements_stretch_pct"] == core["stretch_pct"]
    assert core["cell_stretch_pct"] < core["stretch_pct"], core
    assert "averaged over its own cell, 4.07 mm each way" in fine.text
    assert "averaged over the core within its cell in the layers' plane, 4.07 mm" in fine.text
    assert "its skin laid on its faces as" in fine.text
    assert "its skin's strain read at its wedges' and its elements' own points" in fine.text


def test_a_core_truly_overloaded_at_its_root_fails_there(cae: Any) -> None:
    """5% past the weight at which the section's arithmetic stretches the beam's core at its
    root to its limit: read at its elements' own points, the core is over its limit, at its
    root, and no less stretched than that arithmetic says; judged from its held face's corner
    on, an element or 2 mm, so its root is read at its true moment (the Sponsor's decision on
    mqucifer/print-shop#363), an overload only 5% over caught."""
    limit = infill.core(Settings(pattern="grid", infill=20, infill_angle=0),
                        MATERIALS["petg"]).along_pct  # fmt: skip
    kg = round(1.05 * limit / core_at_root(2, 20), 3)
    heavy = cae("load", "load/printed-2-20.json", "--weight", f"{kg:g}", "--at", "115,10,10")
    assert heavy.verdict == "FAIL", heavy.text
    core = heavy.numbers["parts"]["beam"]["cores"][0]
    assert core["stretch_pct"] > core["stretch_limit_pct"], core
    assert core["stretch_pct"] >= core_at_root(2, 20, kg), core
    assert core["stretch_at"][0] < 10, core
    assert core["stretch_at"][0] >= core["held_zone"]["depth_mm"] - 1e-6, core
    assert "judged from its held faces' zone's edge on" in heavy.text
    assert "the part beam's core in the part is stretched" in heavy.text


@pytest.mark.printed_slow
def test_the_printed_beam_reads_its_formula_at_any_mesh_refined_or_not(cae: Any) -> None:
    """mqucifer/print-shop#363, the operator's (a1): the 2-20 beam at 1 kg moves as the
    sandwich formula says, within `AGREE`, at `load`'s own mesh and at half it, refined where
    in doubt and not, and none of its wedges turned or thinned at either. Mitred, a wedge on a
    triangle not twice its skin's depth across turned over, its skin went to the blends, spread
    toward the beam's middle, and at 2.5 mm it read 11% soft."""
    reads = {
        ("5", "refined"): cae("load", "load/printed-2-20.json", *TIP),
        ("5", "unrefined"): forced(cae, "unrefined", "load", "load/printed-2-20.json", *TIP),
        ("2.5", "refined"): cae("load", "load/printed-2-20.json", *TIP, "--mesh", "2.5"),
        ("2.5", "unrefined"): forced(cae, "unrefined", "load", "load/printed-2-20.json", *TIP,
                                     "--mesh", "2.5"),
    }
    for (mesh, how), answer in reads.items():
        assert answer.verdict == "OK", (mesh, how, answer.text)
        assert answer.numbers["moves_mm"] == pytest.approx(sandwich(2, 20), rel=AGREE), (
            mesh, how, answer.numbers["moves_mm"])
        assert bool(answer.numbers.get("refined")) == (how == "refined"), (mesh, how)
        cell = answer.numbers["printed"]["beam"][0]
        assert cell["faces_inverted"] == 0 and cell["wedges_thinned"] == 0, (mesh, how, cell)


def test_the_reply_says_what_it_assumed_and_that_no_print_has_checked_it(cae: Any) -> None:
    answer = cae("load", "load/printed-2-20.json", *TIP)
    assert "the part beam as printed, the part: 2 walls" in answer.text
    assert "walls 0.81 mm thick, as many of Orca's beads' spacing" in answer.text
    assert "1.00 mm of shells under each top face" in answer.text
    assert "Ben hadj Hassine et al. 2024, Polymers 16:1562" in answer.text
    assert "mqucifer/print-shop#340" in answer.text
    assert "Alabdli et al. 2026" in answer.text and "grid from 20%" in answer.text
    core = answer.numbers["parts"]["beam"]["cores"][0]
    assert not core["unchecked"] and core["checked_from_pct"] == 20
    assert core["tested_as"] == "grid"
    assert core["scale_set_by"]["source"] == "ben-hadj-hassine-2024"
    assert core["stretch_limit_pct"] == pytest.approx(round(infill.core(
        Settings(pattern="grid", infill=20, infill_angle=0), MATERIALS["petg"]).along_pct, 4))
    assert "on the coarser mesh" in answer.text and "core in the part" in answer.text


@pytest.mark.printed_slow
def test_a_box_round_the_root_stiffens_it_and_its_own_walls_more(cae: Any) -> None:
    """60% in the first 30 mm, where the beam is bent most, reads stiffer than 20% throughout;
    with 4 walls of its own besides, an island walled at its face where it cuts the beam,
    stiffer still."""
    plain = cae("load", "load/printed-2-20.json", *TIP).numbers
    dense = cae("load", "load/printed-dense.json", *TIP)
    walled = cae("load", "load/printed-walled.json", *TIP)
    for answer, name in ((dense, "root"), (walled, "walled")):
        assert answer.verdict == "OK", answer.text
        cells = {c["cell"]: c for c in answer.numbers["parts"]["beam"]["cores"]}
        assert set(cells) == {name, "the part"}
        assert cells[name]["density_pct"] == 60 and cells["the part"]["density_pct"] == 20
        for cell in answer.numbers["printed"]["beam"]:
            held_to_its_layers(cell)
    assert walled.numbers["moves_mm"] < dense.numbers["moves_mm"] < plain["moves_mm"]
    # The island's ring each side of its face at x 30 takes from both cores.
    island = {c["cell"]: c for c in walled.numbers["printed"]["beam"]}
    box = {c["cell"]: c for c in dense.numbers["printed"]["beam"]}
    assert island["walled"]["core_mm3"] < box["root"]["core_mm3"]
    assert island["the part"]["core_mm3"] < box["the part"]["core_mm3"]
    side = as_printed.wall_thickness(2, 0.45, 0.2)
    whole = (120 - 2 * side) * (20 - 2 * side) * 8.4
    assert box["root"]["core_mm3"] + box["the part"]["core_mm3"] == pytest.approx(whole, rel=0.01)


def test_a_band_of_layers_is_read_in_the_part_s_own_axes_and_a_box_wins_over_it(
    cae: Any,
) -> None:
    """Its lower 5 mm at 40%, as a band of layers from 0 to 5 in its own z, and the box at its
    root at 60%, given before the band: the box wins where they meet, as Orca's modifier does
    over a height range, so the cells are the band's, the box's, and the part's own above."""
    # Its cells, not its regions' resolving (mqucifer/print-shop#481), which meshes the band's
    # whole 5 mm slab at 1.1 mm and took CI past this job's time.
    answer = forced(cae, "regions-unresolved", "load", "load/printed-band.json", *TIP)
    assert answer.verdict == "OK", answer.text
    cells = {c["cell"]: c for c in answer.numbers["printed"]["beam"]}
    assert set(cells) == {"band", "band and root", "root", "the part"}
    assert cells["band and root"]["settings"]["infill"] == 60
    assert cells["band"]["settings"]["infill"] == 40
    assert cells["the part"]["settings"]["infill"] == 20
    # The band holds the beam's lower 5 mm beyond the box, its bottom shells and walls left out.
    side = as_printed.wall_thickness(2, 0.45, 0.2)
    assert cells["band"]["core_mm3"] == pytest.approx(
        (120 - side - 30) * (20 - 2 * side) * (5 - 0.6), rel=0.01)


@pytest.mark.printed_slow
def test_a_printed_part_s_joint_carries_what_statics_says(cae: Any) -> None:
    """The beam as two halves bolted at its middle, each printed: the joint's force and moment,
    read from the nodes' own balance with each element's own stiffness, skin, core or blend,
    are the weight and its moment about the joint by statics, as for the solid halves, within
    0.3% of the weight: read from CalculiX's seven figures of each movement, as the skin's thin
    flat elements made the .frd's six 3.9% out. And the halves, each walled where they meet,
    move as the one-piece printed beam within `edged`'s bound, at `load`'s mesh and at half
    it: the joint face's edges run across the bending, where the wedges' shares read the skin
    soft, never stiff (the Sponsor's safe-side choice on mqucifer/print-shop#363)."""
    two = cae("load", "load/printed-two.json", *TIP)
    assert two.verdict == "OK", two.text
    joint = two.numbers["joints"]["root+tip"]
    assert joint["statics_force_n"] == pytest.approx([0, 0, -G], abs=1e-4)
    assert joint["force_n"] == pytest.approx(joint["statics_force_n"], abs=0.003 * G)
    assert joint["moment_nmm"] == pytest.approx(joint["statics_moment_nmm"], abs=1.0)
    assert joint["bolt_pull_n"] == pytest.approx(joint["bolt_pull_statics_n"], rel=2e-3)
    for name in ("root", "tip"):
        assert two.numbers["parts"][name]["printed"], name
    for mesh in ((), ("--mesh", "2.5")):
        halves = cae("load", "load/printed-two.json", *TIP, *mesh)
        one = cae("load", "load/printed-2-20.json", *TIP, *mesh)
        edged(halves.numbers["moves_mm"], one.numbers["moves_mm"], mesh)


#: How much stiffer than its physical reference a part with a sharp edge across its bending
#: may read, as a share: the 0.27% stiffer the mitre reads the joined halves than the one-piece
#: beam at `load`'s mesh, where it stands; and how much softer: a straight wedge's share takes
#: its overlap off its whole, so about half a skin depth's compliance at each such edge, 2.9% on
#: the joined halves refined (the Sponsor's safe-side choice on mqucifer/print-shop#363).
EDGE_STIFF, EDGE_SOFT = 0.0027, 0.035


def edged(moves: float, reference: float, why: object) -> None:
    """A part with sharp edges across its bending moves no less than its reference does, but
    for `EDGE_STIFF`, and no more than `EDGE_SOFT` more: its skin read soft there, never
    stiff."""
    assert moves >= reference * (1 - EDGE_STIFF), (why, moves, reference)
    assert moves <= reference * (1 + EDGE_SOFT), (why, moves, reference)


#: The stepped and notched bars' sections from the root, as (to x, depth), mm: stepped to 6 mm
#: from x 60; notched 3 mm deep across its top from x 60 to 64 (`make_fixtures.edged`).
EDGED = {"stepped": [(60.0, DEPTH), (LENGTH, 6.0)],
         "notched": [(60.0, DEPTH), (64.0, DEPTH - 3.0), (LENGTH, DEPTH)]}


@pytest.mark.parametrize(("name", "at"), [("stepped", "115,10,6"), ("notched", "115,10,10")])
def test_a_step_or_notch_across_a_bent_bar_reads_no_stiffer_than_its_sections(
    cae: Any, name: str, at: str,
) -> None:
    """mqucifer/print-shop#363, the operator's ruling: the 2-20 beam stepped down at its middle,
    or notched across its top there, each with sharp edges across its bending, at 0.3 kg, moves
    no less than a sandwich beam span by span says (`stepped`), but for the beam test's
    `AGREE`, at `load`'s mesh and at half it, none of its wedges turned or thinned. One-sided:
    unrefined at 5 mm it reads 10.7% and 15.7% softer than that, where the solid bars read
    4.7% and 4.3% stiffer than theirs and a uniform printed bar 6 mm deep 1.8% stiffer; why is
    unproven, shear lag suspected, the skin ending at the step or notch and its pull reaching
    the rest through the soft core. Its direction is safe. The bound can't see the wedges'
    shares' smear there either, 2 to 3%: the joined halves carry the direction test, the one
    case with an exact reference in `load` (`edged`). A measured printed beam, and a near-exact
    computed reference (`scripts/edge_corrections.py`), are mqucifer/print-shop#398's."""
    words = ("load", f"load/printed-{name}.json", "--weight", "0.3", "--at", at)
    for mesh in ((), ("--mesh", "2.5")):
        read = cae(*words, *mesh)
        assert read.verdict == "OK", (mesh, read.text)
        cell = read.numbers["printed"]["bar"][0]
        assert cell["faces_inverted"] == 0 and cell["wedges_thinned"] == 0, (mesh, cell)
        formula = stepped(EDGED[name], 0.3)
        assert read.numbers["moves_mm"] >= formula * (1 - AGREE), (
            mesh, read.numbers["moves_mm"], formula)


@pytest.mark.printed_slow
def test_lines_along_the_bar_hold_it_stiffer_than_lines_across_it(cae: Any) -> None:
    """Rectilinear lays its lines at its angle and square to it, turned each layer: at 0° half
    run along the beam, and at 45° none do."""
    along = cae("load", "load/printed-lines-0.json", *TIP)
    across = cae("load", "load/printed-lines-45.json", *TIP)
    read_or_cornered(along)
    read_or_cornered(across)
    assert along.numbers["moves_mm"] < across.numbers["moves_mm"]
    for answer, angle in ((along, 0), (across, 45)):
        assert answer.numbers["moves_mm"] == pytest.approx(
            sandwich(2, 20, "rectilinear", angle), rel=AGREE
        )


def test_a_part_printed_turned_over_has_its_top_shells_on_its_other_face(cae: Any) -> None:
    """Own -z up, its 5 top layers are on its z 0 face and its 3 bottom on its z 10, the face
    the tip's weight pulls: its core runs from 1.0 to 9.4, 0.6 mm from that face, not 1.0, so
    its worst is a pull at its core's top, past where the core printed own +z up ends (0.6 to
    9.0), whose worst is a push at its bottom. Read at its elements' own points (the middle
    path), each core's far edge is 4.4 mm from its neutral axis either way, so the two read
    alike in size, within 0.1%; it's where the core reaches that tells them apart."""
    over = cae("load", "load/printed-over.json", *TIP)
    up = cae("load", "load/printed-2-20.json", *TIP)
    read_or_cornered(over)
    assert "printed own -z up" in over.text
    # Its core across its layers, from its first layer with core to its last's top, as main
    # held its cut core's box: 1.0 to 9.4, where printed own +z up it runs 0.6 to 9.0.
    low, high = over.numbers["printed"]["beam"][0]["core_box_mm"]
    assert (low, high) == (pytest.approx(1.0, abs=1e-3), pytest.approx(9.4, abs=1e-3))
    low, high = up.numbers["printed"]["beam"][0]["core_box_mm"]
    assert (low, high) == (pytest.approx(0.6, abs=1e-3), pytest.approx(9.0, abs=1e-3))
    held_to_its_layers(over.numbers["printed"]["beam"][0])
    turned, upright = (a.numbers["parts"]["beam"]["cores"][0] for a in (over, up))
    assert turned["stretch_is"] == "pull" and turned["stretch_at"][2] > 9.0, turned
    assert upright["stretch_is"] == "push" and upright["stretch_at"][2] < 1.0, upright


def test_a_core_pulled_across_its_layers_is_read_at_its_own_elements(cae: Any) -> None:
    """A block 40 x 40 x 10 held on its bed face and pulled up by 50 kg over its top: its core,
    read over its own cell, is no less than a column of shells and core beside its walls says
    on average: the walls and the column stretch alike, the column's shells and core in
    series; and no less than CalculiX's own mean at a node of its core."""
    pulled = cae("load", "load/printed-pulled.json", "--weight", "50", "--at", "20,20,10",
                 "--over", "40", "--toward", "+z")
    assert pulled.verdict == "OK", pulled.text
    core = pulled.numbers["parts"]["block"]["cores"][0]
    side = as_printed.wall_thickness(2, 0.45, 0.2)
    found = infill.core(Settings(pattern="grid", infill=20, infill_angle=0), MATERIALS["petg"])
    up, first, second = np.eye(3)[2], np.eye(3)[0], np.eye(3)[1]
    across = infill.pulled(found.stiffness(up, first, second), up)
    inner = (40 - 2 * side) ** 2
    column = 1.6 / MODULUS + 8.4 / across
    stretch = 50 * G / (inner / column + MODULUS * (40**2 - inner) / 10)
    assert core["across_layers_pct"] > 100 * stretch / column / across
    # The core's own nodal mean is said beside it and held nowhere (the operator's ruling):
    # main held a core no lower than CalculiX's mean at a node, but that mixes skin and wedges
    # at a singular corner, so it isn't the core's figure. Its own elements' nodes, no skin's
    # or wedge's, read over its cell, planted, across the layers (an open finding, for the beam
    # test bed): the 4-60 beam 0.154% over its 1.36 mm cell and 0.162% at its nodes; the 2-20
    # beam 0.156% and 0.230%, its highest nodes on its bottom face's edges, in elements stepped
    # to all core whose corners lie in its shells; this block 0.343% and 0.452%, 0.355% at its
    # all-core elements', the rest its mixed elements' core recovered beside its shells; the
    # lines-0 beam 0.360% and 0.847%. The guard held in full is the section's arithmetic.
    assert core["core_nodal_across_pct"] > 0, core


@pytest.mark.parametrize(
    ("changed", "says"),
    [
        ({"up": None}, "doesn't say which way it stands"),
        ({"walls": 0}, "given walls 0"),
        ({"top": 0}, "given top 0"),
        ({"up": "+x"}, "its layers are along its own z"),
        ({"pattern": None}, "without pattern"),
        ({"infill": 90}, "read solid"),
        ({"pattern": "honeycomb"}, "isn't read as printed yet"),
    ],
)
def test_a_print_load_can_t_read_says_why_and_nothing_is_solved(
    cae: Any, changed: dict[str, Any], says: str
) -> None:
    work: Path = cae.work
    data = json.loads((work / "load/printed-2-20.json").read_text())
    for key, value in changed.items():
        if value is None:
            data["parts"][0]["print"].pop(key)
        else:
            data["parts"][0]["print"][key] = value
    name = f"load/printed-wrong-{abs(hash(json.dumps(changed))) % 10**6}.json"
    (work / name).write_text(json.dumps(data))
    answer = cae("load", name, *TIP)
    assert answer.verdict == "NO ANSWER" and answer.code == 2, answer.text
    assert says in answer.text
    assert math.isfinite(answer.record["seconds"])


#: The bowed bars of `make_fixtures.bowed` (mqucifer/print-shop#356).
BOWED = ("bowed", "bowed-up", "bowed-notched")


@pytest.mark.parametrize("name", BOWED)
def test_a_bowed_bar_reads_as_printed_between_solid_and_its_core_alone(
    cae: Any, name: str
) -> None:
    """Each bowed bar, held at its root and loaded at x 110, meshes and solves as printed at
    the defaults with nothing turned inside out, its core held to its layers, and moves more
    than it does solid and less than it would all core, the core's stiffness along it; and its
    solid read is as it was. Bowed along its layers, its sections are the straight bar's moved
    up and down, so its core is the straight bar's: main's common of 16 copies read it solid."""
    work: Path = cae.work
    at = ",".join(f"{v:g}" for v in json.loads((work / "load/bowed-at.json").read_text())[name])
    solid = cae("load", f"load/{name}.json", "--weight", "1", "--at", at)
    printed = cae("load", f"load/printed-{name}.json", "--weight", "1", "--at", at)
    assert solid.verdict != "NO ANSWER" and "printed" not in solid.numbers, solid.text
    assert printed.verdict != "NO ANSWER", printed.text
    assert "inside out" not in printed.text
    cell = printed.numbers["printed"]["bar"][0]
    assert cell["core_mm3"] > 0, cell
    held_to_its_layers(cell)
    found = infill.core(Settings(pattern="grid", infill=20, infill_angle=0), MATERIALS["petg"])
    up, first, second = np.eye(3)[2], np.eye(3)[0], np.eye(3)[1]
    along = infill.pulled(found.stiffness(up, first, second), first)
    moves, alone = printed.numbers["moves_mm"], solid.numbers["moves_mm"]
    assert alone < moves < alone * MODULUS / along


def test_a_layer_s_core_is_read_as_orca_slices_it_along_each_axis(cae: Any) -> None:
    """The layers' own 2D reading each element is classified by and checked against
    (`cae_cases/as_printed_checks.py`): a block's layer beside a fin thinner than its walls is
    the block's core alone, though OCCT's 2D offset of the two together fails; and the tile,
    chamfered, its layers along each of its own axes, reads the same middle layer each way,
    offset in, not out: OCCT's 2D offset goes by a face's own way round, and a section across
    its own y once offset out (mqucifer/print-shop#363's real tile)."""
    work: Path = cae.work
    shutil.copy(CASES / "as_printed_checks.py", work / "as_printed_checks.py")
    done = host.run(["as_printed_checks.py"], work, python=True, image=host.CAE_IMAGE)
    assert done.returncode == 0, done.stdout + done.stderr
    found = json.loads(done.stdout.strip().splitlines()[-1])
    assert found["fin"]["layer_mm2"] == pytest.approx(found["fin"]["true_mm2"], rel=1e-6)
    for up in "+-":
        read = [found["axes"][f"{axis}{up}"] for axis in "xyz"]
        for layer in read:
            assert 0.8 * layer["section_mm2"] < layer["core_mm2"] < layer["section_mm2"], read
            assert layer["core_mm2"] == pytest.approx(read[2]["core_mm2"], rel=1e-4), read


def test_a_web_too_thin_for_infill_reads_solid_and_its_bosses_skin_and_core(cae: Any) -> None:
    """mqucifer/print-shop#363: two bosses joined by a web 1.75 mm thick, at 2 walls, 0.81 mm
    each, leave 0.12 mm inside them, under what Orca's opening of the area inside its walls
    lays infill in. The web reads solid skin and the core is the bosses' alone, as Orca prints
    it. At 2.0 mm, 0.37 mm inside, Orca lays infill, and the core runs through the web."""
    side = as_printed.wall_thickness(2, 0.45, 0.2)
    boss = math.pi * (6.0 - side) ** 2 * (20.0 - 1.0 - 0.6)
    read = {}
    for name in ("web", "web-wide"):
        solid = cae("load", f"load/{name}.json", "--weight", "1", "--at", "20,0,20",
                    "--toward", "-y")  # fmt: skip
        printed = cae("load", f"load/printed-{name}.json", "--weight", "1", "--at", "20,0,20",
                      "--toward", "-y")  # fmt: skip
        assert solid.verdict != "NO ANSWER" and "printed" not in solid.numbers, solid.text
        assert printed.verdict != "NO ANSWER", printed.text
        assert "inside out" not in printed.text
        cell = printed.numbers["printed"]["webbed"][0]
        held_to_its_layers(cell)
        read[name] = cell
    assert read["web"]["core_mm3"] == pytest.approx(2 * boss, rel=0.02)
    # The wide web's 0.37 mm of core between the bosses' own, through its height less shells.
    strip = (2.0 - 2 * side) * (40.0 - 2 * (6.0 - side)) * (20.0 - 1.6)
    assert read["web-wide"]["core_mm3"] > 2 * boss + 0.9 * strip


@pytest.mark.printed_slow
def test_a_tile_of_planes_and_cylinders_reads_as_printed(cae: Any) -> None:
    """mqucifer/print-shop#363: a tile of counterbored holes and a boss in a pocket, every face
    upright to its layers or flat in their plane, where the cut's ways each failed: read
    element by element, it holds to its layers, meshes with nothing turned inside out and
    reads softer than solid; its solid read is as it was."""
    solid = cae("load", "load/tile.json", "--weight", "1", "--at", "55,55,8")
    printed = cae("load", "load/printed-tile.json", "--weight", "1", "--at", "55,55,8")
    assert solid.verdict != "NO ANSWER" and "printed" not in solid.numbers, solid.text
    assert printed.verdict != "NO ANSWER", printed.text
    assert "inside out" not in printed.text
    held_to_its_layers(printed.numbers["printed"]["tile"][0])
    assert printed.numbers["moves_mm"] > solid.numbers["moves_mm"]


@pytest.mark.printed_slow
def test_a_chamfered_tile_s_sloped_faces_read_as_printed(cae: Any) -> None:
    """The tile with its top's outer edges chamfered 1 mm at 45°, its skin's depth there its
    walls' or its shells' along their own way, whichever is deeper (`wedges.depths`): none of
    its wedges turned inside out, its core held to its layers, and it moves more than the plain
    tile, less stiff by its chamfer."""
    plain = cae("load", "load/printed-tile.json", "--weight", "1", "--at", "55,55,8")
    sloped = cae("load", "load/printed-tile-chamfered.json", "--weight", "1", "--at", "55,55,8")
    assert sloped.verdict != "NO ANSWER", sloped.text
    assert "inside out" not in sloped.text and "nonpositive jacobian" not in sloped.text
    cell = sloped.numbers["printed"]["tile"][0]
    held_to_its_layers(cell)
    # Where a wedge would turn over at the chamfer's narrow strip, there's none, and it's said.
    assert f"{cell['faces_inverted']} whose wedge would be too sharp or turned over" in sloped.text
    assert sloped.numbers["moves_mm"] > plain.numbers["moves_mm"]


@pytest.mark.printed_slow
def test_parts_beside_a_printed_one_keep_elements_of_their_own(cae: Any) -> None:
    """The printed tile with a solid pin bonded in each hole: each pin keeps elements of its own
    and is read, as a real tile's neighbours weren't when its faces were meshed at its
    walls (mqucifer/print-shop#363); its skin's wedges lie on the faces it meets them by too."""
    pinned = cae("load", "load/printed-tile-pinned.json", "--weight", "1", "--at", "55,55,8")
    assert pinned.verdict != "NO ANSWER", pinned.text
    for k in range(1, 5):
        assert pinned.numbers["parts"][f"pin{k}"]["nodes"] > 0, pinned.numbers["parts"]
        assert not pinned.numbers["parts"][f"pin{k}"].get("printed")
    held_to_its_layers(pinned.numbers["printed"]["tile"][0])


#: How far each layer's core read from the part's mesh may be from OCCT's on its B-rep: the
#: largest distance between their outlines, in mm, as `BRepMesh` holds its 0.003 mm deflection
#: at the points it samples, not everywhere on a B-spline face: on the bowed bar its mesh is
#: 0.018 mm off the surface at its farthest, by `distToShape`, at Orca's own parameters, so Orca
#: prints it too, and their outlines 0.033 mm apart; their mean, in mm; and their areas, in %
#: (mqucifer/print-shop#363's review).
SLICED_FARTHEST_MM = 0.04
SLICED_APART_MM = 0.005
SLICED_AREA_PCT = 0.1


def test_each_layer_read_from_the_mesh_orca_slices_is_the_b_rep_s_within_its_chord(
    cae: Any,
) -> None:
    """The Sponsor's decision (mqucifer/print-shop#363): each layer is read from the triangle
    mesh Orca slices, at its own 0.003 mm chord and 0.5 rad, by GEOS, not OCCT on the B-rep
    (`slices`). On the beam, its halves, the tile, chamfered or not, and the bowed bars, at 12
    of its layers each and at each of its flat faces' levels, its core is OCCT's on the B-rep
    within `SLICED_FARTHEST_MM` at its farthest, `SLICED_APART_MM` on the mean, and
    `SLICED_AREA_PCT` of area (`cae_cases/layers_bound.py`). And the bar bowed along its
    layers' core, as its elements hold it read exactly, is OCCT's on its B-rep, every layer, to
    1%: a truth read apart from the mesh Orca slices and the read's own `Layered`, less than
    the straight bar's, 18,267 mm³, as its sloped faces' shells are grown into it."""
    work: Path = cae.work
    shutil.copy(CASES / "layers_bound.py", work / "layers_bound.py")
    done = host.run(["layers_bound.py"], work, python=True, image=host.CAE_IMAGE)
    assert done.returncode == 0, done.stdout + done.stderr
    found = json.loads(done.stdout.strip().splitlines()[-1])
    assert set(found) >= {"beam", "tile", "tile-chamfered", "bowed", "bowed-up", "bowed-notched"}
    for name, read in found.items():
        assert read["layers"] >= 12, (name, read)
        assert read["apart_mm"] <= SLICED_FARTHEST_MM, (name, read)
        assert read["mean_mm"] <= SLICED_APART_MM, (name, read)
        assert read["area_pct"] <= SLICED_AREA_PCT, (name, read)
    at = ",".join(f"{v:g}" for v in json.loads((work / "load/bowed-at.json").read_text())[
        "bowed-up"])  # fmt: skip
    printed = cae("load", "load/printed-bowed-up.json", "--weight", "1", "--at", at)
    cell = printed.numbers["printed"]["bar"][0]
    truth = found["bowed-up"]["brep_core_mm3"]
    assert truth < 18267 and cell["core_mm3"] == pytest.approx(truth, rel=0.01), (cell, truth)


@pytest.mark.printed_slow
def test_a_core_read_near_its_limit_in_coarse_elements_is_meshed_again_round_it(cae: Any) -> None:
    """mqucifer/print-shop#363: the slotted bar's core is worst at the slot's inside corners,
    far from its held face, in elements of a 10 mm mesh many times its 1.36 mm cell, so its
    cells were read at the mesh's scale. Near its limit, it's meshed again round every such
    place at half its cell, no finer than 1 mm, its coarser mesh at 1.5 times that, and the
    reply says so and what each read first; then each of its worst cells is in elements at
    that, or, where the worst once refined lies in coarser ones, it's unresolved and the reply
    says so (the cold review's rule: on CI's mesh the slotted bar's worst stretch, read
    refined, lay in elements of 1.566 mm, past 1.5). Its slot's sharp inside corners are read
    by the corner rule (the Sponsor's decision on mqucifer/print-shop#407): its skin there,
    refined round it, reads about twice its limit across its layers, under 3 times it; past
    each corner's 1 mm reach its floor is over its own limit, so its verdict is the floor's."""
    answer = cae("load", "load/printed-slotted.json", "--weight", "4", "--at", "115,10,20",
                 "--mesh", "10")  # fmt: skip
    assert "meshed again, both meshes" in answer.text, answer.text
    places = answer.numbers["refined"]
    core = answer.numbers["parts"]["bar"]["cores"][0]
    near = max(load.REFINE_SIZE_CELLS * core["cell_mm"], load.HELD_FINEST)
    # As many as `REFINE_MOST`, and a core's worst left past them once more
    # (mqucifer/print-shop#481).
    assert places and len([p for p in places if not p.get("worst")]) <= load.REFINE_MOST
    for place in places:
        assert place["mesh_mm"] == pytest.approx(near)
        assert place["first_cell_mesh_mm"] > load.REFINE_OVER * near
    said = {one["reading"]: one for one in core.get("unresolved") or []}
    for key in ("across", "stretch"):
        mesh = core[f"{key}_cell_mesh_mm"]
        if mesh <= load.REFINE_OVER * near:
            assert key not in said, core
            continue
        assert said[key]["mesh_mm"] == mesh and said[key]["aim_mm"] == pytest.approx(
            load.REFINE_OVER * near), core
        assert f"unresolved: its worst {key} read in elements of {mesh:g} mm" in answer.text
    # Its slot's corners are read by the corner rule (mqucifer/print-shop#407), never
    # DISAGREE there; at 4 kg its floor, past 1 mm from them, is over its own limit.
    assert answer.verdict in ("OK", "FAIL"), answer.text
    assert answer.numbers["parts"]["bar"]["corner"]["factor"] == 3.0
    assert "read by the corner rule" in answer.text


def by_the_corner_rule(answer: Answer) -> None:
    """The slotted bar read OK by the corner rule (mqucifer/print-shop#407): its two sharp
    inside corners found, its skin there over its own limit across its layers on the finer
    mesh and within 3 times it on both, said, named in the record and the verdict, and the
    reply advising a radius."""
    assert answer.verdict == "OK", answer.text
    assert answer.numbers["corner_rule"] == ["bar"], answer.numbers.get("corner_rule")
    assert "bar by the corner rule" in answer.record["why"], answer.record["why"]
    skin = answer.numbers["parts"]["bar"]
    found = skin["inside_corners"]
    assert len(found) == 2 and {c["turn_deg"] for c in found} == {90.0}, found
    assert {c["radius_mm"] for c in found} == {0.0}, "both sharp"
    assert {round(c["from"][0]) for c in found} == {58, 62}, found
    assert all(round(c["from"][2]) == 8 for c in found), found
    corner = skin["corner"]
    assert corner["factor"] == 3.0 and corner["across_limit_pct"] == pytest.approx(3.0), corner
    assert corner["own_across_limit_pct"] < corner["across_layers_pct"] < 3.0, corner
    assert "read by the corner rule" in answer.text and "round it, a radius of 1 mm" in answer.text
    # Away from its corners, every figure is under its own limit.
    assert skin["across_layers_pct"] < skin["across_limit_pct"], skin
    for core in skin["cores"]:
        assert core["stretch_pct"] < core["stretch_limit_pct"], core


#: The slotted bar's words: at its end, on a 10 mm mesh refined where in doubt.
SLOTTED = ("--at", "115,10,20", "--mesh", "10")


def test_a_sharp_inside_corner_under_three_times_its_limit_reads_ok_by_the_corner_rule(
    cae: Any,
) -> None:
    """mqucifer/print-shop#407: the planted slot at 2.4 kg, its sharp inside corners reading
    its skin over its limit across its layers on the finer mesh (1.20% here), within 3 times it
    on both: OK by the corner rule, said in the reply and the verdict, the corners found in its
    B-rep. Each reaches 1 mm, a quarter of the slot's 4 mm floor, and past that every figure is
    under its own limit (0.873% across its layers here); from about 2.75 kg it isn't, and the
    slot fails there by its floor's own limit, as it should."""
    answer = cae("load", "load/printed-slotted.json", "--weight", "2.4", *SLOTTED)
    by_the_corner_rule(answer)
    skin = answer.numbers["parts"]["bar"]
    assert skin["coarse_corner"]["across_layers_pct"] < 3.0, skin


def test_a_sharp_inside_corner_over_three_times_its_limit_fails(cae: Any) -> None:
    """mqucifer/print-shop#407: the same slot at 7 kg reads its skin at its sharp inside corner
    past 3 times its limit across its layers: FAIL, saying where and the rule's limit, and to
    round it."""
    answer = cae("load", "load/printed-slotted.json", "--weight", "7", *SLOTTED)
    assert answer.verdict == "FAIL", answer.text
    why = answer.record["why"]
    assert "at a sharp inside corner" in why and "over 3 times its 1% limit there, 3%" in why
    assert "round it, a radius of 1 mm at least" in why
    # A part that fails isn't one whose verdict rests on the rule.
    assert "corner_rule" not in answer.numbers and "by the corner rule," not in why


#: Severity, least first: a verdict that reads worse is further along.
SEVERITY = ("OK", "UNREAD", "DISAGREE", "FAIL")


@pytest.mark.printed_slow
def test_the_slot_rounded_1_mm_never_reads_worse_than_sharp_under_the_same_load(
    cae: Any,
) -> None:
    """The Sponsor on mqucifer/print-shop#449, "Small fillets get the factor too": the slot's
    inside corners rounded 1 mm, under the rule's 3 mm, are judged as the sharp ones are, at the
    corner factor. At 2.4 kg, as the sharp slot is read, it reads no worse: OK, by the corner
    rule, said at its rounded corners with their radius, each mesh against the sharp corner's
    limits there. Its figure at the corner is higher than the sharp one's on these meshes, a
    converged fillet's against a singular corner's read at 1 mm (1.58% against 1.20% across its
    layers, both under 3%); away from it, lower (0.57% against 0.87%)."""
    sharp = cae("load", "load/printed-slotted.json", "--weight", "2.4", *SLOTTED)
    rounded = cae("load", "load/printed-slotted-round.json", "--weight", "2.4", *SLOTTED)
    assert SEVERITY.index(rounded.verdict) <= SEVERITY.index(sharp.verdict), (
        rounded.text, sharp.text)
    assert rounded.verdict == "OK" and rounded.numbers["corner_rule"] == ["bar"], rounded.text
    assert "bar by the corner rule" in rounded.record["why"]
    assert "at an inside corner rounded 1 mm, under 3 mm" in rounded.text
    skin = rounded.numbers["parts"]["bar"]
    assert {c["radius_mm"] for c in skin["inside_corners"]} == {1.0}, skin["inside_corners"]
    corner, coarse = skin["corner"], skin["coarse_corner"]
    assert corner["radius_mm"] == 1.0 and corner["factor"] == 3.0
    for key in ("across_limit_pct", "stretch_limit_pct"):
        assert corner[key] == pytest.approx(sharp.numbers["parts"]["bar"]["corner"][key])
        assert coarse[key] == pytest.approx(corner[key])


def test_inside_corners_are_read_from_the_b_rep_sharp_or_rounded_under_3_mm(cae: Any) -> None:
    """mqucifer/print-shop#407 and mqucifer/print-shop#449: each planted part's inside corners
    as the rule reads them, from its B-rep's own faces, never the mesh
    (`cae_cases/corners_found.py`): the slot's two sharp ones, and rounded 1 mm, its two
    fillets of radius 1; the stepped bar's one sharp one, and rounded 1 and 2.9 mm, a fillet of
    that radius, each a quarter turn; rounded 3 mm, none, read by the plain limit; and the
    plain beam none. The cold review of mqucifer/print-shop#449: a hole whose face is three of
    120°, and an obround slot whose ends are two quarters each, are no fillets; each corner
    reaches a quarter of its narrower face, so the slot's floor's middle, 2 mm from each of its
    corners, and a counterbore's 2 mm bearing ring are out of reach and keep their limits."""
    work: Path = cae.work
    shutil.copy(CASES / "corners_found.py", work / "corners_found.py")
    done = host.run(["corners_found.py"], work, python=True, image=host.CAE_IMAGE)
    assert done.returncode == 0, done.stdout + done.stderr
    found = json.loads(done.stdout.strip().splitlines()[-1])
    none = {"sharp": [], "radii": [], "rounded_turns": [], "rounded_lines": 0, "reaches": []}
    assert {k: v for k, v in found["beam"].items() if k != "cylinder_turns"} == none
    assert len(found["slotted"]["sharp"]) == 2 and found["slotted"]["radii"] == []
    assert found["slotted"]["reaches"] == [1.0], "a quarter of the 4 mm floor"
    assert found["slotted-round"]["sharp"] == [] and found["slotted-round"]["radii"] == [1.0]
    assert len(found["stepped"]["sharp"]) == 1 and found["stepped"]["sharp"][0]["turn_deg"] == 90
    for radius in (1.0, 2.9):
        one = found[f"stepped-round-{radius:g}"]
        assert one["sharp"] == [] and one["radii"] == [radius] and one["rounded_turns"] == [90]
    assert found["stepped-round-3"]["radii"] == [] and found["stepped-round-3"]["sharp"] == []
    # A hole or a slot's end in pieces is never a fillet, however it's split.
    assert found["split-hole"]["cylinder_turns"] == [120, 120, 120], found["split-hole"]
    assert found["obround"]["cylinder_turns"] == [90, 90, 90, 90], found["obround"]
    for name in ("split-hole", "obround"):
        assert found[name]["radii"] == [] and found[name]["sharp"] == [], found[name]
    # A counterbore's floor meets its wall at a sharp inside corner, reaching 0.5 mm of its
    # 2 mm ring; and the slot's floor's middle is out of reach, beside its corner in it.
    assert len(found["counterbore"]["sharp"]) == 1 and found["counterbore"]["reaches"] == [0.5]
    assert not found["counterbore_ring_within"]
    assert not found["slot_floor_middle_within"] and found["slot_floor_by_corner_within"]


def test_an_inside_corner_rounded_3_mm_reads_by_its_own_limits(cae: Any) -> None:
    """mqucifer/print-shop#449: the stepped bar's inside corner rounded 3 mm, the rule's
    radius, isn't the corner rule's: no figure is read by it, and every one is judged against
    its own limit, as any part's away from a corner is."""
    answer = cae("load", "load/printed-stepped-round-3.json", "--weight", "0.3", "--at",
                 "115,10,6")
    assert answer.verdict in ("OK", "FAIL"), answer.text
    skin = answer.numbers["parts"]["bar"]
    assert skin["inside_corners"] == [] and "corner" not in skin, skin
    assert all("corner" not in core for core in skin["cores"]), skin["cores"]
    assert "corner rule" not in answer.text and "corner_rule" not in answer.numbers


def test_the_stepped_bar_s_core_under_its_skin_at_its_corner_is_read_by_the_corner_rule(
    cae: Any,
) -> None:
    """mqucifer/print-shop#468: the planted stepped bar's core lies under its skin, past the
    1 mm its corner reaches a skin's figure, a quarter of its 4 mm riser. The read takes its
    skin's inner corner line from its own wedges, mitred under the edge, and its core's
    figures within 1 mm of it are read by the corner rule, marked with how deep the skin lies
    there, past the 1 mm from the edge. The core's own figures lie past that 1 mm, against its
    own limit, and every place it reads near its limit 5 mm or more from the corner is judged
    with them, no higher than its own figure."""
    answer = cae("load", "load/printed-stepped.json", "--weight", "0.3", "--at", "115,10,6")
    skin = answer.numbers["parts"]["bar"]
    (found,) = skin["inside_corners"]
    assert found["reach_mm"] == pytest.approx(1.0), found
    walls, top = as_printed.wall_thickness(2, 0.45, 0.2), 5 * 0.2
    # The mitred inner corner, the riser's walls in along x and the tread's shells down along z.
    for end in ("inner_from", "inner_to"):
        assert found[end][0] == pytest.approx(60.0 - walls, abs=0.02), found
        assert found[end][2] == pytest.approx(6.0 - top, abs=0.02), found
    assert found["skin_mm"] == pytest.approx(math.hypot(walls, top), abs=0.02), found
    (core,) = skin["cores"]
    corner = core["corner"]
    assert corner["skin_mm"] == found["skin_mm"] and corner["factor"] == 3.0, corner
    assert core["stretch_limit_pct"] == corner["own_stretch_limit_pct"], (core, corner)
    inner = (found["inner_from"][0], found["inner_from"][2])

    def edge_off(at: list[float]) -> float:
        return math.hypot(at[0] - 60.0, at[2] - 6.0)

    def inner_off(at: list[float]) -> float:
        return math.hypot(at[0] - inner[0], at[2] - inner[1])

    reach = found["reach_mm"]
    for key in ("across_at", "stretch_at"):
        assert min(inner_off(corner[key]), edge_off(corner[key])) <= reach + 0.02, (key, corner)
        assert min(inner_off(core[key]), edge_off(core[key])) > reach - 0.02, (key, core)
    # Its places near its limit 5 mm or more from the corner are judged with the core's own
    # figures: past every reach, and none across its layers above its own figure.
    away = [one for one in core["near_limit"] if edge_off(one["at"]) >= 5.0]
    assert away, core["near_limit"]
    for one in away:
        assert inner_off(one["at"]) > reach, one
        if one["reading"] == "across":
            assert one["pct"] <= core["across_layers_pct"] + 1e-3, (one, core)
    assert "as a core lies under its skin" in answer.text


def test_occt_s_inward_offset_is_the_planted_outlines_skin(cae: Any) -> None:
    """mqucifer/print-shop#363, the operator's (a1): the skin `tests/test_wedges.py` holds the
    straight wedges to, each outline less its depth mitred, is OCCT's own inward offset of the
    extruded outline, its faces' planes intersected (`cae_cases/skin_offset.py`), to a part in
    a million."""
    import shapely

    from tests.test_wedges import OUTLINES

    work: Path = cae.work
    shutil.copy(CASES / "skin_offset.py", work / "skin_offset.py")
    done = host.run(["skin_offset.py"], work, python=True, image=host.CAE_IMAGE)
    assert done.returncode == 0, done.stdout + done.stderr
    found = json.loads(done.stdout.strip().splitlines()[-1])
    for name, outline in OUTLINES.items():
        flat = shapely.Polygon(outline)
        inner = flat.buffer(-1.0, join_style="mitre", mitre_limit=50)
        skin = flat.area * 10.0 - inner.area * 8.0
        assert found[name]["skin_mm3"] == pytest.approx(skin, rel=1e-6), (name, found[name])


@pytest.mark.parametrize("name", ["side", "side-hole"])
def test_a_bar_printed_on_its_side_reads_as_it_does_turned(cae: Any, name: str) -> None:
    """The beam test bed, on mqucifer/print-shop#363: a bar whose layers stack along its own y,
    as printed on its side, with and without a hole along y, reads as its twin turned so its
    layers stack along z: its rings held to OCCT's (OCCT read in planes across z, the part
    turned, as its booleans of holed faces across y gave nothing and the read was refused), its
    verdict and its movement the same, to a part in a thousand. Its core's worst lies within a
    cell of its clamp's edge, in elements coarser than its aim, so it's unresolved and said so
    (`held_edge`, `unresolved`), and the two meshes, which gmsh makes differently for each, are
    held to `SECOND_AGREE`: on CI's mesh the plain bar's two read 10% apart, here 0.02%."""
    side = forced(cae, "unrefined", "load", f"load/printed-{name}.json", "--weight", "1",
                  "--at", "100,10,10")  # fmt: skip
    turned = forced(cae, "unrefined", "load", f"load/printed-{name}-turned.json", "--weight", "1",
                    "--at", "100,0,10", "--toward", "+y")  # fmt: skip
    for answer in (side, turned):
        assert answer.verdict == "OK", answer.text
        cell = answer.numbers["printed"]["bar"][0]
        assert cell["rings_farthest_mm"] <= classify.RINGS_FARTHEST_MM, cell
    assert side.numbers["moves_mm"] == pytest.approx(turned.numbers["moves_mm"], rel=1e-3)
    one, two = (a.numbers["parts"]["bar"]["cores"][0] for a in (side, turned))
    for core in (one, two):
        assert any(u["reading"] == "stretch" for u in core.get("unresolved") or []), core
        assert any(h["reading"] == "stretch" for h in core.get("held_edge") or []), core
    assert one["stretch_pct"] == pytest.approx(two["stretch_pct"], rel=SECOND_AGREE), (one, two)


def test_a_coarse_core_s_worst_by_its_clamp_is_said_at_its_edge_though_a_region_is_finer(
    cae: Any,
) -> None:
    """The delta review of mqucifer/print-shop#363, on the operator's ruling (B): the 2-20 beam
    with a 60% box at its tip, far from its clamp, so the finest cell is the box's 1.36 mm. Its
    20% core's worst lies by its clamp, within its own 4.07 mm cell of the clamp's edge, so it's
    said unresolved there with that cell (`held_edge`), and never beyond doubt."""
    answer = forced(cae, "unrefined", "load", "load/printed-tip-dense.json", *TIP)
    cores = {c["cell"]: c for c in answer.numbers["parts"]["beam"]["cores"]}
    assert set(cores) == {"tip", "the part"}
    base, tip = cores["the part"], cores["tip"]
    assert tip["cell_mm"] < base["cell_mm"]
    said = {one["reading"]: one for one in base.get("held_edge") or []}
    assert said, base
    for one in said.values():
        assert one["cell_mm"] == pytest.approx(base["cell_mm"], abs=1e-3), base
        assert one["off_mm"] <= one["cell_mm"]
    # Past the finest cell, so the finest's reach, the rule before, wouldn't have said it: 2.13
    # mm off here, within 4.07 and past 1.36.
    assert any(one["off_mm"] > tip["cell_mm"] for one in said.values()), said
    assert "held face's edge, within its" in answer.text, answer.text
    # Each solve's own times and counts, in order (the operator, mqucifer/print-shop#363): here
    # its mesh and its coarser one, unrefined.
    steps = answer.numbers["steps"]
    assert [one["mesh_mm"] for one in steps] == [5.0, 7.5], steps
    for one in steps:
        assert one["elements"] > 0 and one["nodes"] > 0 and one["refined_places"] == 0, one
        for key in ("mesh_s", "classify_s", "solve_s", "read_s", "total_s"):
            assert one[key] is not None and one[key] >= 0, one
        assert one["solves"] and one["solves"][0]["solver"] == "direct", one
