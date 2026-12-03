"""What a settings study's model sees of the part, and measures on it (mqucifer/print-shop#478).

The study's model chose candidates from text alone: the part's name, its settings, its cases, its
joints by name, and each weak place as a coordinate and a figure. It never saw the part or
measured it, so its proposals were generic: it couldn't tell a sharp inside corner from the
middle of a thick section, or size a region to the section it sits in. The Sponsor, 2026-12-02,
agreed a model looking at the object is "a reasonable step". So:

- **A cut through each limiting place** (`Place`, `cut_for`): each case's worst figure of a
  reading, and for the defaults each place the strategy targets, `MOST_PICTURES` at the most, the
  most loaded first. Each drawn by the bench's own `render` (`BenchRender`), in the first image,
  as a plane through the place `REACH_MM` each way: the plane holds the load's way, so its arrow
  lies in it, and square to the shorter of the part's other two own axes, so it shows the part's
  profile there. The place is ringed, the load's way drawn from it (`render --mark`), the part in
  grey and each of the candidate's regions outlined in a colour of its own over it
  (`render --outline`), so it hides nothing of the part. The model is sent each as an
  image where it takes images (`StudyLoop.sees`); where it doesn't, the text says so, and the
  study runs as before.
- **`measure`** (`BenchMeasure`): at points of the part's own axes, the bench's `measure`, in the
  second image, with FreeCAD: the section's shortest chord through each, as `corners.sections`
  measures it; the nearest edges and rounded corners, concave or convex, with their radius and
  distance; and how deep each lies under its nearest face, said here against the defaults' skin
  there (`solid.skin_mm`), so in the skin or in the core (`measured_said`). A short read, in its
  own small container (`host.MEASURE_MEMORY`), outside the host's budget for the reads, so the
  model's question isn't queued behind an hour's `load`.

Neither changes what code holds the model to: no limit is raised, and the strategy's rules are as
they were. They change what it sees before it proposes.
"""

from __future__ import annotations

import base64
import json
import math
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from print_shop.bench.job import BenchJob, JobResult, Runner, run_here
from print_shop.bench.printed import Cylinder, Layers, Mesh, Settings
from print_shop.study.candidate import Candidate
from print_shop.study.solid import skin_mm
from print_shop.study.strategy import PLACE_MM

__all__ = [
    "MOST_MEASURED",
    "MOST_PICTURES",
    "MOST_POINTS",
    "REACH_MM",
    "BenchMeasure",
    "BenchRender",
    "Measuring",
    "Picture",
    "Picturing",
    "Place",
    "cut_for",
    "measured_said",
    "merged",
    "message",
    "toward",
]

Point = tuple[float, float, float]

#: The most places one reading's pictures show, the most loaded first.
MOST_PICTURES = 4
#: A picture's side, in pixels.
PICTURE_PX = 512
#: How far a cut reaches from its place each way, in mm: two places' reach.
REACH_MM = 2 * PLACE_MM
#: How far off its place a cut's plane lies, along its normal, in mm: so a plane through a place
#: on a face square to it doesn't lie on that face, which `render` can't cut. Its mark is drawn
#: within 0.5 mm.
OFF_FACE_MM = 0.05
#: The most points one `measure` takes, and one study (the cold review of
#: mqucifer/print-shop#479): past them it's refused, as the tool's description says.
MOST_POINTS = 4
MOST_MEASURED = 30
#: The way a case's weight pulls where it doesn't say, as `load` takes it: down.
DOWN = "-z"
#: The part's colour on a cut, and each region's in turn: none the mark's red.
PART_LOOK = "grey"
REGION_LOOKS = ("orange", "blue", "green", "purple", "cyan", "gold", "navy", "olive")
#: What a picture sent before says in its place, once a newer one is sent: as the design rounds
#: do (`rounds.session`), so only the latest pictures are held.
SHOWN_BEFORE = "(pictures sent before, replaced by those since)"

#: How a candidate's limiting places are drawn, in a folder: each place's picture.
Picturing = Callable[[Candidate, list["Place"], Path], list["Picture"]]
#: How the part is measured at points of its own axes, in a folder: `measure`'s saved record.
Measuring = Callable[[list[Point], Path], dict[str, Any]]


@dataclass(frozen=True)
class Place:
    """A limiting place to draw: its point in the part's own axes, the way its case's load pulls
    there in them, what gives there in words, and its share of its limit."""

    at: Point
    way: Point | None
    said: str
    share: float


@dataclass(frozen=True)
class Picture:
    """A place's cut: the plane as `render --cut` takes it, how to read the picture, and its file,
    or why it couldn't be drawn."""

    place: Place
    cut: str
    said: str
    path: Path | None = None
    error: str = ""


def toward(args: tuple[str, ...] | list[str]) -> np.ndarray:
    """The way a case's load pulls, in the assembly's axes, as `load` reads its words: its
    `--toward`, down where it's not given."""
    words = list(args)
    way = DOWN
    for k, word in enumerate(words):
        if word == "--toward" and k + 1 < len(words):
            way = words[k + 1]
        elif word.startswith("--toward="):
            way = word.split("=", 1)[1]
    way = way if way[:1] in "+-" else f"+{way}"
    found = np.zeros(3)
    found["xyz".index(way[1])] = -1.0 if way[0] == "-" else 1.0
    return found


def merged(places: list[Place], most: int = MOST_PICTURES) -> list[Place]:
    """The places, the most loaded first, one within `PLACE_MM` of another being the same, as
    many as `most`."""
    kept: list[Place] = []
    for place in sorted(places, key=lambda p: -p.share):
        if all(math.dist(place.at, other.at) > PLACE_MM for other in kept):
            kept.append(place)
    return kept[:most]


def _said(values: Any) -> str:
    return ",".join(f"{round(float(v), 4) + 0.0:g}" for v in values)


@dataclass(frozen=True)
class Cut:
    """A place's plane: as `render --cut` takes it, and its normal, right and up."""

    text: str
    normal: np.ndarray
    right: np.ndarray
    up: np.ndarray


def cut_for(place: Place, extents: np.ndarray, reach: float = REACH_MM) -> Cut:
    """The plane through a place that holds the load's way, its up against it so the load
    points down the picture, and square to the shorter of the part's other two own axes, so it
    shows its profile there; with no way, square to the part's shortest axis. Seen from the side
    that runs its right along an own axis. `reach` each way from the place, `OFF_FACE_MM` off it
    along its normal."""
    axes = np.eye(3)
    if place.way is None:
        normal = axes[int(np.argmin(extents))]
        k = int(np.argmax(extents))
        up = axes[k] if k != int(np.argmin(extents)) else axes[(k + 1) % 3]
    else:
        way = np.asarray(place.way, dtype=float)
        held = int(np.argmax(np.abs(way)))
        rest = [k for k in range(3) if k != held]
        normal = axes[min(rest, key=lambda k: (float(extents[k]), k))]
        up = -np.sign(way[held]) * axes[held]
    right = np.cross(up, normal)
    if right[int(np.argmax(np.abs(right)))] < 0:
        # Seen from the other side, so its right runs along an own axis, not against it.
        normal, right = -normal, -right
    at = np.asarray(place.at, dtype=float) + OFF_FACE_MM * normal
    text = (f"at={_said(at)},normal={_said(normal)},up={_said(up)},"
            f"u={-reach:g}:{reach:g},v={-reach:g}:{reach:g}")
    return Cut(text, normal, right, up)


def _cylinder(shape: Cylinder) -> Any:
    import trimesh

    mesh = trimesh.creation.cylinder(radius=shape.radius, height=shape.length, sections=48)
    axis = np.asarray(shape.axis, dtype=float)
    axis /= np.linalg.norm(axis)
    turn = trimesh.geometry.align_vectors([0.0, 0.0, 1.0], axis)  # type: ignore[no-untyped-call]
    mesh.apply_transform(turn)
    mesh.apply_translation(np.asarray(shape.at, dtype=float) + axis * shape.length / 2)
    return mesh


def _box(low: Any, high: Any) -> Any:
    import trimesh

    low, high = np.asarray(low, dtype=float), np.asarray(high, dtype=float)
    mesh = trimesh.creation.box(extents=high - low)
    mesh.apply_translation((low + high) / 2)
    return mesh


def _saved(job: BenchJob, done: JobResult) -> dict[str, Any]:
    """A bench job's saved record, or one of NO ANSWER saying why there's none."""
    found = re.search(r"saved: (\S+)\.txt and \.json", done.stdout)
    if not found:
        tail = (done.stdout + done.stderr).strip().splitlines()[-3:]
        # One that dumped core says where (mqucifer/print-shop#488).
        said = done.crash.said() if done.crash is not None else " / ".join(tail)
        return {"verdict": "NO ANSWER", "numbers": {}, "files": [],
                "why": f"the bench saved no reply (exit {done.returncode}): {said}",
                **({"crash": done.crash.plain()} if done.crash is not None else {})}
    record: dict[str, Any] = json.loads((job.folder / f"{found.group(1)}.json").read_text())
    return record


@dataclass
class BenchRender:
    """Draws a candidate's limiting places with the bench's `render`, in the first image: the
    part's STL in its own axes, each of the candidate's regions as a mesh beside it, a cut
    through each place, and each place marked with its load's way. Run here, or by `runner`."""

    stl: Path
    runner: Runner = run_here
    size: int = PICTURE_PX

    def _extents(self) -> np.ndarray:
        found = self.__dict__.get("_extents_mm")
        if found is None:
            import trimesh

            mesh = trimesh.load(self.stl, force="mesh")
            found = np.asarray(mesh.extents, dtype=float)
            self.__dict__["_extents_mm"] = found
        return np.asarray(found)

    def _regions(self, candidate: Candidate, out: Path) -> tuple[list[str], list[str], list[str]]:
        """Each region's mesh written beside the part, its look, and what isn't drawn."""
        files: list[str] = []
        looks: list[str] = []
        undrawn: list[str] = []
        for k, region in enumerate(candidate.regions):
            name = f"region-{k + 1}.stl"
            shape = region.shape
            if isinstance(shape, Cylinder):
                _cylinder(shape).export(out / name)
            elif isinstance(shape, Mesh):
                source = candidate.meshes.get(region.name)
                if source is None or not Path(source).is_file():
                    undrawn.append(f"region {region.name}: its mesh isn't here")
                    continue
                shutil.copy2(source, out / name)
            elif isinstance(shape, Layers):
                undrawn.append(f"region {region.name}: whole layers, from {shape.low:g} to "
                               f"{shape.high:g} mm along the part's layers axis, not drawn")
                continue
            else:
                _box(*shape).export(out / name)
            colour = REGION_LOOKS[len(files) % len(REGION_LOOKS)]
            files.append(name)
            looks.append(f"{name}={colour}:region {region.name}")
        return files, looks, undrawn

    def _said(self, place: Place, cut: Cut, regions: list[str], undrawn: list[str]) -> str:
        at = ", ".join(f"{v:g}" for v in place.at)
        way = ("the red arrow its case's load's way as it lies in the cut, a cross where it runs "
               "into the cut, a dot where out of it" if place.way is not None
               else "no load's way drawn")
        colours = "; ".join(f"{label} outlined in {colour}" for colour, _, label
                            in (r.split("=", 1)[1].partition(":") for r in regions))
        return (f"a cut through ({at}), {place.said}: the plane square to ({_said(cut.normal)}), "
                f"its right u along ({_said(cut.right)}) and its up v along ({_said(cut.up)}), "
                f"{2 * REACH_MM:g} mm across, its axes in mm from the place on its sides; the "
                f"place ringed in red, {way}; the part's section grey"
                + (f"; {colours}, each where the cut passes through it" if colours else "")
                + (f"; {'; '.join(undrawn)}" if undrawn else ""))

    def _render(self, cuts: list[Cut], places: list[Place], files: list[str], looks: list[str],
                out: Path) -> tuple[list[Path] | None, str]:
        args = ["render", "part.stl", *files, "--views"]
        for cut, place in zip(cuts, places, strict=True):
            args += ["--cut", cut.text]
            way = f",{_said(place.way)}" if place.way is not None else ""
            args += ["--mark", f"{_said(place.at)}{way}"]
        for look in [f"part.stl={PART_LOOK}:the part", *looks]:
            args += ["--look", look]
        for name in files:
            # A region's outline alone, so it hides nothing of the part under it.
            args += ["--outline", name]
        args += ["--size", str(self.size), "--renders-out", "pictures"]
        job = BenchJob.of(args, out, ["part.stl", *files])
        record = _saved(job, self.runner(job))
        if record.get("verdict") != "OK":
            return None, f"render said {record.get('verdict')}: {record.get('why', '')}"[:400]
        drawn = [out / f for f in record.get("files") or () if "-cut-" in Path(f).name]
        if len(drawn) != len(cuts):
            return None, f"render drew {len(drawn)} cut(s) of {len(cuts)}"
        return drawn, ""

    def __call__(self, candidate: Candidate, places: list[Place], out: Path) -> list[Picture]:
        out.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.stl, out / "part.stl")
        files, looks, undrawn = self._regions(candidate, out)
        cuts = [cut_for(p, self._extents()) for p in places]
        said = [self._said(p, c, looks, undrawn) for p, c in zip(places, cuts, strict=True)]
        drawn, why = self._render(cuts, places, files, looks, out)
        if drawn is not None:
            return [Picture(p, c.text, s, path) for p, c, s, path
                    in zip(places, cuts, said, drawn, strict=True)]
        if len(places) == 1:
            return [Picture(places[0], cuts[0].text, said[0], error=why)]
        # One cut that can't be drawn keeps none of the others from it: each alone.
        found = []
        for place, cut, words in zip(places, cuts, said, strict=True):
            alone, why = self._render([cut], [place], files, looks, out)
            found.append(Picture(place, cut.text, words, alone[0] if alone else None, why))
        return found


@dataclass
class BenchMeasure:
    """Measures the part with the bench's `measure`, in the second image: its STEP file in its
    own axes, its layers along `up` as it prints. Run here, or by `runner`."""

    step: Path
    up: str
    runner: Runner = run_here

    def __call__(self, points: list[Point], out: Path) -> dict[str, Any]:
        out.mkdir(parents=True, exist_ok=True)
        name = self.step.name
        if not (out / name).exists():
            shutil.copy2(self.step, out / name)
        args = ["measure", name]
        for point in points:
            args += ["--at", _said(point)]
        args += ["--up", self.up]
        job = BenchJob.of(args, out, [name])
        return _saved(job, self.runner(job))


def _skin_said(depth: float, face: str, defaults: Settings) -> str:
    """How deep a point lies against the defaults' skin at its face."""
    skin = skin_mm(defaults, face)
    kind = {"side": "walls", "top": "top shells", "bottom": "bottom shells"}.get(face, "skin")
    where = (f"in the skin, as the defaults' {kind} there are {skin:.2f} mm deep" if depth <= skin
             else f"in the core, {depth - skin:.2f} mm under the defaults' {kind}, {skin:.2f} mm "
                  "deep there")
    return f"{depth:.2f} mm under its nearest face, a {face}: {where}"


def measured_said(record: dict[str, Any], defaults: Settings) -> str:
    """`measure`'s reply in words for the model: each point's section, how deep it lies against
    the defaults' skin, and its nearest edges and corners."""
    verdict = str(record.get("verdict", ""))
    points = (record.get("numbers") or {}).get("points") or []
    if not points:
        return f"measure couldn't: {verdict}, {record.get('why', '')}"[:600]
    lines = []
    if verdict != "OK":
        lines.append(f"The bench's two ways of reading it disagree ({verdict}): "
                     f"{record.get('why', '')}"[:600])
    for one in points:
        if "not_measured" in one:
            # Each point answered on its own: one off the part is said, and not measured.
            lines.append(f"({', '.join(f'{v:g}' for v in one['asked'])}): not measured, "
                         f"{one['off_mm']:.2f} mm off the part: give a point on it.")
            continue
        at = ", ".join(f"{v:g}" for v in one["at"])
        moved = (f" (asked at ({', '.join(f'{v:g}' for v in one['asked'])}), "
                 f"{one['moved_mm']:.2f} mm off the part: measured on it)"
                 if one.get("moved_mm") else "")
        section = (f"at least {one['section_mm']:.1f}" if one.get("section_capped")
                   else f"{one['section_mm']:.2f}")
        lines.append(f"({at}){moved}: the part's section through it {section} mm, its shortest "
                     f"chord, in the plane square to ({_said(one['section_normal'])}); "
                     + _skin_said(float(one["depth_mm"]), str(one["face"]), defaults) + ".")
        for near in one.get("nearest") or ():
            reach = near.get("reach_mm")
            rule = (", which the corner rule reads (its limit times its factor within "
                    + (f"{reach:g} mm of it)" if isinstance(reach, int | float) else "reach)")
                    if near.get("corner_rule") else "")
            lines.append(f"  - {near['what']}, {near['distance_mm']:.2f} mm off, nearest at "
                         f"({', '.join(f'{v:g}' for v in near['nearest_at'])}){rule}")
    return "\n".join(lines)


def message(pictures: list[Picture], header: str) -> dict[str, Any]:
    """A user message of the pictures, each after its words: a tool's reply can't carry an
    image, so they come as a message of their own, as the design rounds send theirs
    (`rounds.session`). One that couldn't be drawn is said, with why."""
    content: list[dict[str, Any]] = [{"type": "text", "text": header}]
    for k, picture in enumerate(pictures, 1):
        if picture.path is None:
            content.append({"type": "text", "text": f"{k}. Not drawn: {picture.said}. "
                                                    f"{picture.error}"})
            continue
        content.append({"type": "text", "text": f"{k}. {picture.said}."})
        data = base64.b64encode(picture.path.read_bytes()).decode()
        content.append({"type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{data}"}})
    return {"role": "user", "content": content}
