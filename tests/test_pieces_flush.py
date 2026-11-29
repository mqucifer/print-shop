"""`pieces build --flush`: each pane with a raised face level with the lead, on a panel drawn in
code, in the bench's image with no network (mqucifer/print-shop#287). Needs `scripts/bench.py
build`.

`bench_cases/planted_pieces.py` draws `flush.json`: three pieces of a 60 x 40 mm panel, one with
square corners and a curved side, one a triangle with a corner of 29.7 degrees, and one between.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import subprocess
import tarfile
from pathlib import Path
from typing import Any

import pytest

from print_shop.bench import host
from print_shop.rounds import standing
from tests.test_bench import Answer

pytestmark = pytest.mark.bench
CASES = Path(__file__).parent / "bench_cases"
ROOT = Path(__file__).resolve().parents[1]
BUILD = ["--thickness", 3, "--pane", 1, "--lip", 1.2, "--play", 0.25]
COLOURS = ("blue", "gold", "green")
#: The STEP data `pieces build` wrote without `--flush` on main, dcf3391, before it was added,
#: in `print-shop/bench:0.15` built on the Mac (arm64): the hash of each file's data, past its
#: header, which names the second it was written, as `paths.content_hash` reads it. Held where
#: the bench image is arm64, beside the reference made in the test itself, below, which holds on
#: every machine. An amd64 reference can't be kept: on a GitHub runner 7 of these 9 files come
#: out other than in the same image run on the Mac under Rosetta, which has no AVX, as the
#: libraries pick their code by the CPU. Saved, with how they were made:
#: `~/print-shop/proofs/ux-287/`.
#: The script that runs a bench command with another commit's bench package, copied into the
#: work folder: it stands where the container's own mount of this one does.
REFERENCE_RUN = """import sys
sys.path.insert(0, "/work/reference")
from bench.cli import main
sys.exit(main(sys.argv[1:]))
"""
BEFORE = {
    "arm64": {
        "flat/frame.step": "d3cfe5c89b449d879b8823272fd1f09f0b55633ddf0e849312c42ef3aaa53feb",
        "flat/pane_blue.step": "a3f293759d56115dba42a8c794a67339cd5804eafead48127217a3fc975a16d7",
        "flat/pane_gold.step": "188eb47809383514eba220bb41cfe9ac05482188a9ec9dda617dc8777dfe3fa5",
        "flat/pane_green.step": "33f6c3a554e0b393fe0c685c2243ce80bfe84cacafd6c3c9c29a35219dd1993a",
        "hills/frame.step": "a0f58681ed0bdeb39dd0b5e0a9cd289fae26524df1eb39607c8f95265a005c0d",
        "hills/pane_blue.step": "e4b4ac04fde9b88d9de9d6d28352d714e78bb190c831bbb1965ebdf74be59e53",
        "hills/pane_green.step": "f5daa7d0f0d4224a137d7f14a53721154d64558714be369de836ab9381f55da2",
        "hills/pane_white.step": "5e2519f58da5bd78721c8748b35b02884742bf49bcd429fa1b0ae5123a8217bb",
        "hills/pane_yellow.step": (
            "0cc027861a2d14550549c98d995647d7b24b458f9cbaf6f04e43d89735487d54"
        ),
    },
}


@pytest.fixture(scope="module")
def bench(tmp_path_factory: pytest.TempPathFactory) -> Any:
    if host.image_id() is None:
        pytest.fail(f"no image {host.IMAGE}: run `scripts/bench.py build` first")
    work = tmp_path_factory.mktemp("flush")
    shutil.copy(CASES / "planted_pieces.py", work / "planted_pieces.py")
    made = host.run(["planted_pieces.py"], work, python=True)
    assert made.returncode == 0, made.stdout + made.stderr

    def ask(*args: Any) -> Answer:
        done = host.run([str(a) for a in args], work)
        found = re.search(r"saved: (\S+)\.txt and \.json", done.stdout)
        assert found, f"nothing saved: {done.stdout}{done.stderr}"
        record = json.loads((work / f"{found.group(1)}.json").read_text())
        return Answer(done.returncode, done.stdout, record)

    ask.work = work  # type: ignore[attr-defined]
    return ask


@pytest.fixture(scope="module")
def flush(bench: Any) -> Answer:
    answer = bench("pieces", "build", "flush.json", *BUILD, "--flush", "--build-out", "fl")
    assert answer.verdict == "OK", answer.text
    return answer  # type: ignore[no-any-return]


def test_a_flush_panel_is_level_with_its_lead_and_each_face_clear_by_the_play(
    bench: Any, flush: Answer
) -> None:
    """Each pane's raised face ends on the bed, as the lead does, and stands the play from its
    opening all round, read from the solids: the build's own reading of its files' meshes, and
    `clearance` and `info` on the files, each its own command."""
    numbers = flush.numbers
    assert numbers["flush"] is True and numbers["panes_count"] == 3
    # A 1 mm body on 0.8 mm of lip, under 1 mm: the face is the lip's height.
    assert (numbers["face_mm"], numbers["body_mm"], numbers["face_play_mm"]) == (0.8, 1.0, 0.25)
    assert (numbers["pocket_floor_z"], numbers["pane_top_z"], numbers["pause_z"]) == (0.8, 1.8, 2.0)
    assert numbers["pause_after_layer"] == 10
    read = numbers["flush_read"]
    assert read["level_mm"] == pytest.approx(0.0, abs=1e-3)
    assert read["faces"] == read["bodies"] == 3
    assert read["face_in_lead_mm2"] == pytest.approx(0.0, abs=1e-4)
    # The play all round, at points round each face, to the mesh's chords: nowhere less.
    assert 0.25 - 0.004 <= read["face_play_least_mm"] <= 0.25 + 0.007
    # Under the lip by the lip less the play, 0.95, or up to --fit more where it was refitted.
    assert 0.95 - 0.016 <= read["lip_over_body_least_mm"] <= 1.05
    assert read["laid_in_air_mm2"] == pytest.approx(0.0, abs=0.01)
    # As far as a face reaches past its opening, pushed with its body: at the play, no further.
    assert numbers["face_reach_mm"] <= 0.012
    # The triangle's 29.7 degree corner: its face stops short where a nozzle can't print it.
    tips = numbers["face_tips"]
    assert [t["piece"] for t in tips] == [2] and tips[0]["mm"] > 0.3, tips
    frame = numbers["glass"]["frame"]
    files = {c: f"fl/pane_{c}.step" for c in COLOURS}
    assert numbers["glass"]["panes"] == list(files.values())
    assert numbers["glass"]["pane_thickness"] == 1.0
    # Each face's play by OCCT's exact distance, in a box from the bed to the lip's top.
    boxes = {"blue": "1,1,0.05,18,39,0.75", "gold": "27,0,0.05,60,20,0.75",
             "green": "21,2,0.05,59,39,0.75"}  # fmt: skip
    for colour, box in boxes.items():
        gap = bench("clearance", files[colour], frame, "--min-gap", 0.25, "--box", f"face={box}")
        place = gap.numbers["pairs"][0]["places"]["face"]
        assert place["verdict"] == "CLEAR", gap.text
        # Never nearer than the play; a face fitted again is up to 0.006 mm further off.
        assert 0.25 - 1e-6 <= place["gap_mm"] <= 0.25 + 0.007, colour
    # The pane's face and the frame's on the bed, each from its own file.
    frame_info = bench("info", frame)
    assert frame_info.numbers["bounds_mm"][0][2] == pytest.approx(0.0, abs=1e-6)
    for colour in COLOURS:
        pane = bench("info", files[colour])
        assert pane.numbers["bounds_mm"][0][2] == pytest.approx(0.0, abs=1e-6), colour
        assert pane.numbers["bounds_mm"][1][2] == pytest.approx(1.8, abs=1e-6), colour
        laid = bench("info", f"fl/pane_{colour}-laid.step")
        # Turned over: on its body, its raised face up, everything facing down on the bed.
        heights = laid.numbers["flat_heights"]
        assert [h["z"] for h in heights if h["down"] > 0] == [0.0], (colour, heights)
        assert laid.numbers["bounds_mm"][1][2] == pytest.approx(1.8, abs=1e-6)
    assert standing.pane_bodies(bench.work, list(files.values())) == 3
    assert (bench.work / "fl" / "section.png").is_file()


def test_the_existing_checks_read_a_flush_build(bench: Any, flush: Answer) -> None:
    """`pause` pauses at the body's top, as the reply says; `capture` holds each pane by its
    body; `thin` passes every file; and `light` names each pane stepped and reads it as the same
    pane built flat, its opening the glass that shows, by both its methods
    (mqucifer/print-shop#396): its body lies under the ring of play round its raised face."""
    frame, panes = flush.numbers["glass"]["frame"], flush.numbers["glass"]["panes"]
    pause = bench("pause", frame, "--pocket-z", 1.3, "--pane-thickness", 1)
    said = "pause after layer 10, at z=2, before layer 11, at z=2.2:"
    assert pause.verdict == "OK" and pause.record["why"].startswith(said), pause.text
    held = bench(
        "capture", frame, "--pocket-z", 1.3, "--clearance", 0.25, "--pane-thickness", 1,
        "--panes", 3,
    )  # fmt: skip
    assert held.verdict == "OK", held.text
    for name in [frame, *panes, *(f"fl/pane_{c}-laid.step" for c in COLOURS)]:
        assert bench("thin", name).verdict == "OK", name
    light = bench("light", frame, *panes)
    assert light.verdict == "OK", light.text
    assert light.numbers["stepped"] == panes
    for row in light.numbers["panes"]:
        assert row["open_pct"] == pytest.approx(row["open_pct_rays"], abs=row["band_pct"])
    blue = next(r for r in light.numbers["panes"] if r["file"].endswith("blue.step"))
    flat = bench("pieces", "build", "flush.json", *BUILD, "--build-out", "flat-light")
    assert flat.verdict == "OK", flat.text
    plain = bench("light", "flat-light/frame.step", "flat-light/pane_blue.step")
    assert "stepped" not in plain.numbers
    opening = plain.numbers["panes"][0]
    assert blue["footprint_mm2"] == pytest.approx(opening["footprint_mm2"], abs=0.01)
    # The ring round the face, 0.25 mm wide round an opening about 100 mm round, is counted:
    # the body shows through it, as the flat pane does through the same opening.
    assert blue["open_mm2"] == pytest.approx(opening["open_mm2"], abs=0.01)


#: Each frame's section just inside its top face and its bottom face, read in the bench's image:
#: its openings there, and the area the two frames' openings differ by at each face.
FACES = """
import json, sys
sys.path.insert(0, "/opt/bench")
import numpy as np
import shapely
from bench.shapes import load, slice_at
read = []
for name in sys.argv[1:3]:
    part = load(name)
    low, high = (float(v) for v in np.asarray(part.fine().bounds)[:, 2])
    faces = {}
    for face, z in (("top", high - 0.01), ("bottom", low + 0.01)):
        cut = slice_at(part.manifold(), z)
        holes = [shapely.Polygon(r) for g in getattr(cut, "geoms", [cut]) for r in g.interiors]
        faces[face] = (len(holes), shapely.union_all(holes), float(high - low))
    read.append(faces)
flat, flush = read
print("FACES " + json.dumps({
    face: {"openings": [flat[face][0], flush[face][0]], "mm2": float(flat[face][1].area),
           "differ_mm2": float(flat[face][1].symmetric_difference(flush[face][1]).area),
           "thickness": [flat[face][2], flush[face][2]]}
    for face in ("top", "bottom")
}))
"""


def test_a_flush_build_has_the_flat_builds_leads_and_light(bench: Any) -> None:
    """A flush pane is the flat pane with a raised face filling its opening to the bed, so with
    the same map, `--lip`, `--play` and `--min-visible`, a build with `--flush` and one without
    have the same leads and let the same light through (mqucifer/print-shop#396). At 85% the
    triangle's lip is narrowed under the full 1.2 mm, so the visible share sizes it. Each lip
    is the same, each frame's openings sliced at its top face and its bottom face are the same,
    `light` reads every pane and the narrowest band the same, and `capture --min-visible` asks
    the same rim of every pane. The raised faces are still read, each its play from the lead."""
    given = ["--thickness", 3, "--pane", 1, "--play", 0.25, "--lip", "1.2,0.6", "--min-visible", 85]
    flat = bench("pieces", "build", "flush.json", *given, "--build-out", "share-flat")
    flush = bench(
        "pieces", "build", "flush.json", *given, "--flush", "--build-out", "share-flush"
    )
    assert flat.verdict == "OK", flat.text
    assert flush.verdict == "OK", flush.text
    lips = flat.numbers["lips"]
    assert flush.numbers["lips"] == lips
    assert any(one["lip_mm"] < 1.2 for one in lips), lips
    (bench.work / "faces.py").write_text(FACES)
    sliced = host.run(["faces.py", "share-flat/frame.step", "share-flush/frame.step"], bench.work,
                      python=True)  # fmt: skip
    assert sliced.returncode == 0, sliced.stdout + sliced.stderr
    faces = json.loads(sliced.stdout.split("FACES ", 1)[1])
    for face, read in faces.items():
        assert read["thickness"] == [3.0, 3.0], (face, read)
        assert read["openings"] == [3, 3], (face, read)
        assert read["mm2"] > 1800.0 and read["differ_mm2"] < 1e-6, (face, read)
    flat_light = bench("light", "share-flat/frame.step", *flat.numbers["glass"]["panes"])
    flush_light = bench("light", "share-flush/frame.step", *flush.numbers["glass"]["panes"])
    assert flat_light.verdict == flush_light.verdict == "OK", flush_light.text
    assert flush_light.numbers["stepped"] == flush.numbers["glass"]["panes"]

    def by_colour(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        return {Path(r["file"]).name: r for r in rows}

    # Every figure the same: those it rounds exactly, and the share itself to a millionth of
    # a point, as the two frames' sections differ in their floats' last digits. Read on the
    # raised face, a flush pane was points under the flat one.
    flat_rows, flush_rows = (by_colour(a.numbers["panes"]) for a in (flat_light, flush_light))
    assert sorted(flush_rows) == sorted(flat_rows) and len(flat_rows) == 3
    for name, mine in flush_rows.items():
        theirs = flat_rows[name]
        for key in ("centre", "footprint_mm2", "open_mm2", "open_pct_rays", "rays", "band_pct"):
            assert mine[key] == theirs[key], (name, key, mine, theirs)
        assert mine["open_pct"] == pytest.approx(theirs["open_pct"], abs=1e-6), name
    assert flush_light.numbers["least_open_pct"] == pytest.approx(
        flat_light.numbers["least_open_pct"], abs=1e-6
    )
    assert flush_light.numbers["narrowest_band_mm"] == flat_light.numbers["narrowest_band_mm"]
    held = ["--clearance", 0.25, "--pane-thickness", 1, "--panes", 3, "--full-rim", 1.2,
            "--least-rim", 0.6, "--min-visible", 85]  # fmt: skip
    flat_held = bench(
        "capture", "share-flat/frame.step", "--pocket-z", flat.numbers["pocket_z"], *held
    )
    flush_held = bench(
        "capture", "share-flush/frame.step", "--pocket-z", flush.numbers["pocket_z"], *held,
        "--raised-faces", *flush.numbers["glass"]["panes"], "--face-play", 0.25,
    )  # fmt: skip
    assert flat_held.verdict == flush_held.verdict == "OK", flush_held.text

    def rims(answer: Answer) -> list[Any]:
        return [
            (p["pane"], p["pane_mm2"], p["rim"]["visible_pct"], p["rim"]["set_mm"])
            for p in answer.numbers["panes"]
        ]

    assert rims(flush_held) == rims(flat_held)
    assert flush_held.numbers["faces"] == 3
    assert flush_held.numbers["face_play_least_mm"] >= 0.25 - 0.004


def test_a_face_that_would_touch_the_lead_at_a_corner_is_refused_naming_the_place(
    bench: Any,
) -> None:
    """A raised face with less play than its body: pushed into a square corner of its pocket,
    the body moves the play over the sine of 45 degrees, and the face, with less room, meets
    the lead first, at the corner. Refused, nothing built, naming the corner and the play that
    keeps it off; and `pieces check --flush` flags the same, in the same words."""
    answer = bench(
        "pieces", "build", "flush.json", *BUILD, "--flush", "--face-play", 0.1,
        "--build-out", "touch",
    )  # fmt: skip
    assert answer.verdict == "FAIL" and answer.code == 1, answer.text
    said = answer.numbers["unbuildable"]
    square = next(line for line in said if line.startswith("piece 1,"))
    # The panel's bottom-left corner, the opening's corner 1.2 mm of lip in from the piece's.
    assert (
        "the pane pushed to one side in its pocket would put its raised face on the lead, "
        "here at (1.3, 1.5). --face-play 0.25 keeps it off."
    ) in square, square
    assert "Its body moves 0.354 mm that way in its pocket" in square
    assert "the face has 0.141 mm to its opening's wall there" in square
    assert not (bench.work / "touch" / "frame.step").exists()
    checked = bench("pieces", "check", "flush.json", "--lip", 1.2, "--flush", "--face-play", 0.1)
    flagged = {f["piece"]: f for f in checked.numbers["flagged"] if f["flag"] == "no-face"}
    assert sorted(flagged) == [1, 2, 3], checked.text
    assert square in checked.text, "in the build's own words"
    clean = bench("pieces", "check", "flush.json", "--lip", 1.2, "--flush")
    assert clean.verdict == "OK", clean.text
    again = bench(
        "pieces", "build", "flush.json", *BUILD, "--flush", "--face-play", 0.25,
        "--build-out", "kept-off",
    )  # fmt: skip
    assert again.verdict == "OK", again.text


@pytest.mark.parametrize(
    ("given", "says"),
    [
        (["--lip-thick", 0.2], "the lip under the panes, 0.2 mm, is under two layers, 0.4 mm"),
        (["--body", 0.2], "--body 0.2 is under two layers, 0.4 mm"),
        (["--lip-thick", 0.5], "--lip-thick 0.5 isn't on a layer line of 0.2 mm"),
        (["--body", 0.4, "--lip-thick", 2.2], "the lip over it would be 0.2 mm"),
    ],
)
def test_a_body_or_lip_under_two_layers_is_refused(bench: Any, given: list[Any], says: str) -> None:
    answer = bench(
        "pieces", "build", "flush.json", *BUILD, "--flush", *given, "--build-out", "under",
    )  # fmt: skip
    assert answer.verdict == "NO ANSWER" and says in answer.record["why"], answer.text
    assert not (bench.work / "under" / "frame.step").exists()


def test_a_thinner_lip_and_body_move_the_pause_to_the_bodys_top(bench: Any) -> None:
    answer = bench(
        "pieces", "build", "flush.json", "--thickness", 2, "--pane", 1, "--lip", 1.2,
        "--play", 0.25, "--flush", "--lip-thick", 0.4, "--body", 0.6, "--build-out", "thin",
    )  # fmt: skip
    assert answer.verdict == "OK", answer.text
    numbers = answer.numbers
    assert (numbers["face_mm"], numbers["body_mm"], numbers["pause_z"]) == (0.4, 0.6, 1.2)
    assert numbers["pause_after_layer"] == 6 and numbers["upper_lip_mm"] == 0.8
    assert "layer 6" in answer.record["why"]
    pause = bench("pause", "thin/frame.step", "--pocket-z", 0.7, "--pane-thickness", 0.6)
    assert pause.record["why"].startswith("pause after layer 6, at z=1.2"), pause.text
    refused = bench("pieces", "build", "flush.json", *BUILD, "--body", 0.6, "--build-out", "x")
    assert refused.verdict == "NO ANSWER" and "there's no --flush" in refused.record["why"]


def _git(*args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(ROOT), *args], capture_output=True, check=False, timeout=300
    )


def reference_commit() -> str:
    """The commit this one is held to: its merge base with origin's main, fetched as needed (CI
    checks out one commit deep). Fails, saying why, where it can't be had: a test that can't
    read main's build never passes for want of it."""
    shallow = _git("rev-parse", "--is-shallow-repository")
    if shallow.stdout.strip() == b"true":
        deeper = _git("fetch", "--no-tags", "--unshallow", "origin")
        if deeper.returncode != 0:
            pytest.fail(f"this commit's history can't be fetched: {deeper.stderr.decode()}")
    main = _git("fetch", "--no-tags", "origin", "+refs/heads/main:refs/remotes/origin/main")
    if main.returncode != 0:
        pytest.fail(f"origin's main can't be fetched, to build it: {main.stderr.decode()}")
    base = _git("merge-base", "HEAD", "refs/remotes/origin/main")
    if base.returncode != 0:
        pytest.fail(f"no merge base with origin's main: {base.stderr.decode()}")
    return base.stdout.decode().strip()


def test_a_panel_built_without_flush_is_unchanged_byte_for_byte(bench: Any) -> None:
    """The test panel, and the traced test scene as `test_pieces.py` builds it, without
    `--flush`: each file's STEP data is byte for byte what main writes, past the header, which
    names the second it was written. Main's is built here and now, in the same image on the
    same machine, by the bench package of this commit's merge base with origin's main: the
    libraries pick their code by the CPU, so a reference kept from one machine needn't hold on
    another. Where the image is arm64, each is also held to main's as it was before `--flush`."""
    commit = reference_commit()
    package = _git("archive", "--format=tar", commit, "src/print_shop/bench")
    assert package.returncode == 0, f"{commit}'s bench package: {package.stderr.decode()}"
    reference = bench.work / "reference"
    shutil.rmtree(reference, ignore_errors=True)
    with tarfile.open(fileobj=io.BytesIO(package.stdout)) as tar:
        tar.extractall(reference / "unpacked", filter="data")
    (reference / "unpacked" / "src" / "print_shop" / "bench").rename(reference / "bench")
    (bench.work / "reference_run.py").write_text(REFERENCE_RUN)
    traced = bench("pieces", "trace", "hills.png", "--width", 100, "--to", "hills.json")
    assert traced.verdict == "OK", traced.text
    builds = {
        "hills": ["hills.json", "--thickness", 3, "--pane", 1, "--lip", "1.2,0.6", "--play", 0.25],
        "flat": ["flush.json", *BUILD],
    }
    for out, given in builds.items():
        built = bench("pieces", "build", *given, "--build-out", out)
        assert built.verdict == "OK", built.text
        made = host.run(
            ["reference_run.py", "pieces", "build", *map(str, given), "--build-out", f"main-{out}"],
            bench.work,
            python=True,
        )  # fmt: skip
        assert made.returncode == 0, f"{commit}'s build: {made.stdout[-2000:]}{made.stderr}"
    assert not list((bench.work / "flat").glob("*-laid.step"))
    differ, read = [], 0
    for out in builds:
        mine = sorted(p.name for p in (bench.work / out).iterdir())
        theirs = sorted(p.name for p in (bench.work / f"main-{out}").iterdir())
        assert mine == theirs, f"{out}: this commit wrote {mine}, {commit} wrote {theirs}"
        for name in mine:
            a = (bench.work / out / name).read_bytes()
            b = (bench.work / f"main-{out}" / name).read_bytes()
            read += 1
            if a[a.find(b"\nDATA;") :] != b[b.find(b"\nDATA;") :]:
                differ.append(f"{out}/{name}")
    assert read == 9 and not differ, f"other STEP data than {commit}'s, main's: {differ}"
    found = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{.Architecture}}", host.IMAGE],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    if found.stdout.strip() == "arm64":
        kept = []
        for name, wanted in BEFORE["arm64"].items():
            made_now = (bench.work / name).read_bytes()
            if hashlib.sha256(made_now[made_now.find(b"\nDATA;") :]).hexdigest() != wanted:
                kept.append(name)
        assert not kept, f"other STEP data than main dcf3391's on arm64: {kept}"
