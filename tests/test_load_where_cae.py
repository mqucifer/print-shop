"""Where a `load` read can't go on, said early and said where, in the bench's second image
(mqucifer/print-shop#515, mqucifer/print-shop#518): on a made-up bar, every edge rounded 2 mm
at once, and the same bar sharp (`cae_cases/where_forced.py`). Nothing here comes from anyone's
design.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest

from print_shop.bench import host

pytestmark = pytest.mark.cae

CASES = Path(__file__).parent / "cae_cases"
#: A weight on the bar's top, half way along, and its tip held by its other end's face.
TOP = ("--weight", "1", "--at", "30,6,10", "--mesh", "4")


@pytest.fixture(scope="module")
def work(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if host.image_id(host.CAE_IMAGE) is None:
        pytest.fail(f"{host.missing(host.CAE_IMAGE)} first")
    folder = tmp_path_factory.mktemp("where")
    shutil.copy(CASES / "where_forced.py", folder / "where_forced.py")
    made = host.run(["where_forced.py", "make"], folder, python=True, image=host.CAE_IMAGE)
    assert made.returncode == 0, made.stdout + made.stderr
    return folder


def forced(work: Path, mode: str, *args: str) -> tuple[int, dict[str, Any], list[str]]:
    """`load`, `args`, with one step forced, its record and the steps it said as it went."""
    said: list[str] = []
    done = host.run(["where_forced.py", mode, "load", *args], work, python=True,
                    image=host.CAE_IMAGE, trace=said)  # fmt: skip
    found = re.search(r"saved: (\S+)\.txt and \.json", done.stdout)
    assert found, done.stdout + done.stderr
    record = json.loads((work / f"{found.group(1)}.json").read_text())
    record["text"] = done.stdout
    return done.returncode, record, [line for line in said if line.startswith(host.STEP_LINE)]


def test_a_place_off_the_surface_is_refused_before_any_mesh(work: Path) -> None:
    """mqucifer/print-shop#515: a place 1.5 mm above the bar's top is refused once the parts are
    joined and held, before gmsh is asked for anything, saying how far off it is and the nearest
    point on the surface. One 0.4 mm above it, inside the 0.5 mm a place may be off, reads, as
    does one on it."""
    code, record, steps = forced(
        work, "plain", "rounded/sharp.json", "--weight", "1", "--at", "30,6,11.5"
    )
    assert record["verdict"] == "NO ANSWER" and code == 2, record["why"]
    assert record["why"].startswith(
        "--at (30, 6, 11.5) is 1.500 mm from the assembly's surface, whose nearest point is "
        "(30, 6, 10)"
    ), record["why"]
    assert any("finding each --at on the joined parts' outside" in line for line in steps), steps
    assert not any("gmsh" in line for line in steps), steps
    for at in ("30,6,10.4", "30,6,10"):
        code, record, _ = forced(work, "plain", "rounded/sharp.json", "--weight", "1", "--at", at,
                                 "--mesh", "4")  # fmt: skip
        assert record["verdict"] == "OK" and code == 0, (at, record["why"])


def test_spreading_a_round_s_size_is_what_meshes_a_rounded_part_so_much_finer(
    work: Path,
) -> None:
    """mqucifer/print-shop#518: a part rounded all over met the memory straight-sided in one
    pass, at an order of magnitude more elements than two passes' first made of it curved, at
    the same --mesh. The difference is gmsh spreading each round's size, from its curvature,
    into the solid, which the one pass asks for and two passes' first doesn't: the bar rounded
    2 mm, spread, is several times the elements of the same bar not spread, and the sharp bar
    is about the same either way. Each read's steps say whether it spread."""
    elements: dict[tuple[str, str], int] = {}
    for bar in ("rounded", "sharp"):
        for mode in ("plain", "unspread"):
            code, record, _ = forced(work, mode, f"rounded/{bar}.json", *TOP)
            assert record["verdict"] == "OK" and code == 0, (bar, mode, record["why"])
            first = record["numbers"]["steps"][0]
            assert first["spread"] is (mode == "plain"), first
            elements[bar, mode] = int(first["elements"])
    assert elements["rounded", "plain"] > 3 * elements["rounded", "unspread"], elements
    assert elements["sharp", "plain"] < 1.5 * elements["sharp", "unspread"], elements


def test_wrong_elements_are_refused_before_the_solve_naming_the_faces_nearest_them(
    work: Path,
) -> None:
    """mqucifer/print-shop#518: elements without six mid-side nodes of their own were refused
    only after CalculiX had solved, naming only the part. Planted along one of the bar's
    rounded edges in every mesh, with CalculiX refusing to run, and read in two passes, where no
    band's bound follows: the curved mesh goes to the straight try, and the straight one is `NO
    ANSWER` as soon as it's made, each naming the round nearest them, a cylindrical face of
    radius 2 mm, and a point on it."""
    code, record, steps = forced(work, "wrong-at:20,0.7,9.3", "rounded/rounded.json", *TOP,
                                 "--parts")  # fmt: skip
    assert record["verdict"] == "NO ANSWER" and code == 2, record["why"]
    why = record["why"]
    assert why.startswith("the mesh's elements can't be read in FreeCAD's order: "), why
    assert "haven't six mid-side nodes of their own" in why, why
    nearest = (r"; the faces nearest them[^:]*: \d+ nearest bar's cylindrical face \d+ of "
               r"radius 2 mm, at \(")
    assert len(re.findall(nearest, why)) == 2, why
    assert "Found as soon as the mesh was made, before anything was solved" in why, why
    assert "; before it, the curved mesh: gmsh's curved mesh, at most 4 mm, has " in why, why
    assert "CalculiX was asked to solve" not in why
    assert any("meshing again straight-sided, as the curved mesh didn't stand: some of its "
               "elements had no six mid-side nodes of their own" in line
               for line in steps), steps  # fmt: skip
    kept = [s for s in record["numbers"]["steps"] if "wrong_midsides" in s]
    assert kept and kept[0]["wrong_midsides"][0]["kind"] == "cylindrical", kept
    assert kept[0]["wrong_midsides"][0]["radius_mm"] == pytest.approx(2.0)


def test_a_curved_mesh_wired_wrong_reads_straight_sided_where_it_s_checked_early(
    work: Path,
) -> None:
    """mqucifer/print-shop#518's review: a curved mesh wired wrong, as gmsh's high-order
    optimisation can fold it, went to the straight try once CalculiX found its folded element
    turned inside out. Where it's checked as soon as it's made, in two passes with no band named,
    it goes there still: the read is `OK`, straight-sided, and says why, naming the round. In the
    one pass, where two passes follow a solve that meets the memory, it's left to its solve, and
    the check after it refuses it, as before."""
    code, record, _ = forced(work, "wrong-curved-at:20,0.7,9.3", "rounded/rounded.json", *TOP,
                             "--parts")  # fmt: skip
    assert record["verdict"] == "OK" and code == 0, record["why"]
    assert "its elements second-order with straight sides" in record["text"], record["text"]
    # Two passes' reply says why a mesh went straight on its coarser mesh's line; each mesh's
    # step says whether it did.
    assert re.search(r"gmsh's curved mesh, at most [\d.]+ mm, has \d+ element\(s\) without "
                     r"six mid-side nodes of their own, each on its own side; the faces nearest "
                     r"them[^:]*: \d+ nearest bar's cylindrical face \d+ of radius 2 mm",
                     record["text"]), record["text"]  # fmt: skip
    assert any(s["straight"] for s in record["numbers"]["steps"]), record["numbers"]["steps"]
    code, record, steps = forced(work, "wrong-curved-at:20,0.7,9.3", "rounded/rounded.json", *TOP)
    assert record["verdict"] == "NO ANSWER" and code == 2, record["why"]
    why = record["why"]
    assert "haven't six mid-side nodes of their own" in why, why
    assert "nearest bar's cylindrical face" in why, why
    assert "before anything was solved" not in why, why
    assert any("CalculiX's solve" in line for line in steps), steps
    assert not any("checking each element's mid-side nodes, before anything is solved" in line
                   for line in steps), steps  # fmt: skip


def test_a_mesh_past_the_memory_says_what_sizes_it_and_the_ways_out(work: Path) -> None:
    """mqucifer/print-shop#518: where a read meets the memory, the reply says what sizes its
    mesh: the bar's rounds, by kind and radius, the size gmsh takes there and where; and the ways
    out the bench has. With the container's room forced to a MB, the first mesh made is past it;
    the one pass's whole and two passes' are both unread for memory, and the reply is the last
    of them, which says it doesn't spread their sizes."""
    _, record, _ = forced(work, "room-short", "rounded/rounded.json", *TOP)
    assert record["verdict"] == "NO ANSWER", record["why"]
    why = record["why"]
    assert "; what sizes the mesh finer than --mesh: " in why, why
    rounds = r"\d+ cylindrical face\(s\) of radius 2 mm, meshed at about 1\.047 mm"
    assert re.search(rounds, why), why
    assert "The ways out: --mesh sets only the largest element" in why, why
    assert "and say it's a copy wherever its reading is used" in why, why
