"""OCCT's 2D offset crashing in `load`'s read as printed (mqucifer/print-shop#490), in the
bench's second image: FreeCAD's guard leaves SIGSEGV blocked, so a second crash in the same
process ended it silently. Everything is made from numbers by `cae_cases/offset_crash.py`.
Needs `scripts/bench.py build cae`.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest

from print_shop.bench import as_printed, host

pytestmark = pytest.mark.cae
CASES = Path(__file__).parent / "cae_cases"


@pytest.fixture(scope="module")
def work(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if host.image_id(host.CAE_IMAGE) is None:
        pytest.fail(f"{host.missing(host.CAE_IMAGE)} first")
    folder = tmp_path_factory.mktemp("offset-crash")
    shutil.copy(CASES / "offset_crash.py", folder / "offset_crash.py")
    return folder


def _case(work: Path, *args: str) -> tuple[Any, Any]:
    done = host.run(["offset_crash.py", *args], work, python=True, image=host.CAE_IMAGE)
    lines = [line for line in done.stdout.splitlines() if line.startswith("{")]
    return done, json.loads(lines[-1]) if lines else None


def test_freecad_s_guard_leaves_sigsegv_blocked_and_it_s_unblocked(work: Path) -> None:
    """The planted section's offset in by 2 walls faults inside OCCT; FreeCAD's guard gives it
    back as an exception, and leaves SIGSEGV blocked, so the next fault would end the process
    with no stack. `as_printed.unblock_faults` unblocks it, and says so."""
    done, found = _case(work, "guard")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "crashed" in str(found["said"]), found
    assert not found["blocked_before"] and found["blocked_after"], found
    assert found["unblocked"] == ["SIGSEGV"] and not found["blocked_then"], found


def test_two_crashing_layers_in_one_read_go_on_as_geos_polygons(work: Path) -> None:
    """Two layers of the planted section as a prism, each crashing OCCT's 2D offset, in one
    process, which before ended it on the second, silently: the first is caught, SIGSEGV is
    unblocked, and OCCT's 2D offset isn't asked again, both layers read as GEOS's polygons, the
    crash noted. Their cores are the section less its walls and opening, about."""
    done, found = _case(work, "twice")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "crashed" in str(found["crashed"]) and "SIGSEGV unblocked" in found["crashed"], found
    assert found["by_polygon"] >= 2 and not found["blocked"], found
    first, second = found["core_mm2"]
    assert first == pytest.approx(second, rel=1e-6), found
    assert 0.5 * found["section_mm2"] < first < found["section_mm2"], found


def test_a_fault_after_a_caught_crash_says_its_stack(work: Path) -> None:
    """After the caught crash, a real fault in the same process is no longer silent:
    faulthandler says its stack, and the process ends as SIGSEGV does."""
    done, found = _case(work, "twice", "--fault")
    assert done.returncode == 139, done.stdout + done.stderr
    assert found is not None and found["crashed"], done.stdout
    assert "Fatal Python error: Segmentation fault" in done.stderr, done.stderr
    assert "offset_crash.py" in done.stderr, done.stderr


def test_geos_polygon_walls_err_to_the_larger_core(work: Path) -> None:
    """The fallback's walls against OCCT's on a planted section both offset (the same outline
    without its hole), at 2 and 4 walls. GEOS's polygon as it is reads them thicker than OCCT's
    on the mean, by about 0.0005 mm, the unsafe side, and leaves some of OCCT's core out: its
    outline's chords lie inside the curves. Erring to the larger core by
    `as_printed.polygon_error`, as the fallback does, it leaves none of OCCT's core out, its
    walls thinner on the mean, and its outline within that error of OCCT's and its own, and
    OCCT's own read as a polygon, `as_printed.POLYGON`."""
    done, found = _case(work, "walls")
    assert done.returncode == 0, done.stdout + done.stderr
    for count in (2, 4):
        read = found[f"walls_{count}"]
        assert read["crashed"] is None, read
        # As it is: thicker on the mean, OCCT's core left out in places, the unsafe side.
        assert 0 < read["raw_thicker_mm"] < read["error_mm"], read
        assert read["raw_leaves_mm2"] > 1e-3, read
        # Erring to the larger core: none of OCCT's left out, thinner, and near it all round.
        assert read["safe_leaves_mm2"] < 1e-6, read
        assert -2 * read["error_mm"] < read["safe_thicker_mm"] < 0, read
        assert read["safe_farthest_mm"] < 2 * read["error_mm"] + as_printed.POLYGON, read


@pytest.mark.printed
def test_a_read_as_printed_of_a_part_whose_layers_crash_occt_goes_on_and_says_so(
    work: Path,
) -> None:
    """The planted section as a prism 10 mm tall, printed at 2 walls and 20% grid, its layers
    along z (`cae_cases/offset_crash.py`, `part`): every layer's section, read back from its
    STEP file, crashes OCCT's 2D offset, and before, the second of the 12 layers held to its
    B-rep ended the read, exit 139 and nothing said. Now the read goes on to its verdict, its
    rings held to the B-rep as GEOS's polygons, and the reply says how many layers were and
    why."""
    done, found = _case(work, "part")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "crashed" in str(found["said"]), found
    ran = host.run(["load", "crash/printed.json", "--weight", "1", "--at", "-12,0,10"], work)
    saved = re.search(r"saved: (\S+)\.txt and \.json", ran.stdout)
    assert saved, f"nothing saved: {ran.returncode} {ran.stdout}{ran.stderr}"
    record = json.loads((work / f"{saved.group(1)}.json").read_text())
    assert record["verdict"] == "OK", ran.stdout
    cell = record["numbers"]["printed"]["planted"][0]
    assert cell["rings_layers"] == cell["rings_by_polygon"] == cell["rings_all_layers"] >= 2
    assert "SIGSEGV unblocked" in cell["rings_offset_crash"], cell
    assert f"{cell['rings_by_polygon']} of its {cell['rings_all_layers']} layers" in ran.stdout
    assert "offset as polygons in GEOS, not by OCCT's 2D offset" in ran.stdout
