"""Each printed file's downward faces, read at a stop by the print loop's own overhang reading
(mqucifer/print-shop#147).

A request said its channel prints open side up with no supports. The run was given a lesson that a
catch's underside must slope, and used it; it still built the catch with a flat 0.6 mm underside,
argued it was bridgeable, and nothing in the needs or the stops read it. A design run's lid had a
flat 1.5 mm ledge at the top of its print, which the Sponsor caught by eye. The print side already
reads this: `print_shop.setup.features.overhang_to_support` is the area of a seated mesh that
would need support, as the orientation step weighs each pose. So the stops read every file to be
printed with that function, not a new bench check (the Sponsor, 2026-11-15: "We need to use tools
at our disposal").

**How it's read.** The bench lays each file on the side its bed need or `done`'s `on_bed` names,
`-z` where neither does, and meshes it, by the refinement pass's own helper (`bench/refine.py`'s
`mesh`), in a container. The harness then reads that mesh with `features.overhang_to_support`
and `features.overhang_places`: the area that would need support, and each stretch of height
it's in, turned back into the file's own coordinates. A round or chamfer rising from the plate
is left out, as the print loop leaves it out, and said.

**Its answer is read whole** (mqucifer/print-shop#181): the bench writes it to a file beside the
meshes, as a traced frame and 12 panes made it one line of 1,459,288 bytes, and the harness keeps
the last 256,000 of a container's output. A file that can't be read says why: the answer went
missing, the bench couldn't lay that file on the bed, or it exited with an error. "can't tell" is
neither a pass nor a fail, and a run's records then tell a harness fault from a bench one.

**A paused frame's panes are in place** (mqucifer/print-shop#153). A stained-glass frame's top
lips print over its panes, after the pause. Read alone, each lip is a ceiling over its pocket:
on the first traced scene, 4,761 mm² at the pocket's ceiling. So a frame that `glass` declares
is read with its panes under it, turned as it's turned, as `pause` already has them: a face
with a pane right under it is carried. None of a pane's own faces is read there, and the pane
files are read alone as any printed file is.

**A flush pane prints from its laid file** (mqucifer/print-shop#293). Where it sits in its
frame, its raised face points down from its body, and read alone it would need support, though it
prints the other way up. So a flush frame's pane is read as it prints: its laid file, the one
`glass` names in `laid`, on its own side. The pane where it sits keeps a reading, its laid
file's, said as such, so no file goes unread; and the frame is read with its panes in place as
any frame is.

**Files printed as one object are read together** (mqucifer/print-shop#531). A part of two
materials printed in one job is sent as two files, placed where they sit, and the slicer takes
them as one object: a PETG core with a TPU cap over its end, standing on that end, has its end
face resting on the cap a few layers up. Read alone, that face looks down at nothing. So where
`done` declares files of a group `together`, each with its material, those that lie on one side
and touch, within a layer, are laid as one, the plate under the lowest of them: a face of one
counts as carried where another lies right under it, within a layer, and every other face reads
as it would alone. Each is still said by file, with what it reads alone. A declared file that
touches none of the others, or lies on another side, is read alone, and says why. Nothing is
read together that isn't declared: the print loop arranges a group's files apart, and doesn't
yet print such a group as one object.

**What it holds.** It's a reading, shown beside `thin` at each stop, for every file. Where the
request, or a need on the file, says it prints with no supports, any area to support is a check
that doesn't pass: at `done` the round isn't met, and at an `ask` it's listed with the checks that
don't pass. Nothing is refused: `ask` stays open, and a person may still take the part.
"""

from __future__ import annotations

import json
import re
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import trimesh

from print_shop.bench.refine import MARK, ON_BED
from print_shop.rounds import judge
from print_shop.rounds.box import Box, Unanswered, answered
from print_shop.rounds.needs import BED, Need
from print_shop.setup import features

#: The check's name, as the ledger's `standing` rows and a stop's record keep it.
DOWNWARD = "downward"
HEADING = (
    "Each file to be printed, as it lies on the bed: its downward faces, by the print loop's own "
    "overhang reading"
)
#: An area to support under this, in mm², is none: the print loop says an overhang to the mm².
LEAST_MM2 = 0.5
#: The sides a frame lies flat on, its panes level in their pockets: on any other it isn't
#: printed with a pause, and is read alone.
FLAT = ("-z", "+z")
#: The file the bench's answer is written to, in the scratch folder.
ANSWER = "laid/answer.json"
#: The most stretches of height said one by one.
SHOWN = 4
#: Words that say a part prints with no supports, read in the request and in a need's own words.
NO_SUPPORTS = re.compile(
    r"\b(?:no|without(?: any)?|zero|free of|not? (?:need|use|require|want)\w*(?: any)?)\s+"
    r"(?:\w+\s+)?supports?\b(?!\s+(?:for|from|of)\b)"
    r"|\bsupport[- ]?(?:free|less)\b|\bsupports? (?:off|disabled)\b",
    re.IGNORECASE,
)


def said_no_supports(text: str) -> str:
    """The line of a text that says the part prints with no supports, or nothing."""
    for line in re.split(r"(?<=[.!?])\s+|\n", text):
        if NO_SUPPORTS.search(line):
            return line.strip(" -*\t")
    return ""


def unsupported(request: str, needs: list[Need], files: list[str]) -> dict[str, str]:
    """Each file that's to print with no supports, with the words that say so: every file where
    the request says it, and the files a need names where the need does, or every file where it
    names none."""
    found: dict[str, str] = {}
    by_request = said_no_supports(request)
    if by_request:
        found = {name: f'the request says "{by_request}"' for name in files}
    for need in needs:
        words = said_no_supports(" \n".join([need.what, need.quote, need.look_for]))
        if not words:
            continue
        named = [f for f in [*need.files(), need.file] if f in files] or files
        for name in named:
            found.setdefault(name, f'the need `{need.id}` says "{words}"')
    return found


def sides(needs: list[Need], on_bed: dict[str, str] | None = None) -> dict[str, str]:
    """The side each file lies on: `done`'s `on_bed` where it's given, a bed need's otherwise."""
    found = {n.file: n.side for n in needs if n.by == BED and n.file and n.side}
    return {**found, **(on_bed or {})}


#: Said of a file nothing names a side for.
NOTHING_NAMES = "as nothing names a side for it, so its -z side as stored"


def laid_on(
    files: list[str],
    needs: list[Need],
    on_bed: dict[str, str] | None = None,
    layers: dict[str, tuple[str, str]] | None = None,
    fitted: dict[str, tuple[str, int]] | None = None,
) -> dict[str, tuple[str, str]]:
    """The side each file lies on, and what says so (mqucifer/print-shop#192): `done`'s `on_bed`;
    a bed need; for an assembly's part, its `layers` (the axis and the assembly's file, by the
    part's file) with the side `fit-bed` last laid it on (the side and its call); and -z only
    where nothing says. A leg piece printed on its side was read lying on -z, flagged for faces
    that are walls on its side, and its tail's real overhang was missed."""
    beds = {n.file: n for n in needs if n.by == BED and n.file and n.side}
    found: dict[str, tuple[str, str]] = {}
    for name in files:
        axis, assembly = (layers or {}).get(name, ("", ""))
        if on_bed and name in on_bed:
            side, said = on_bed[name], "as `done`'s `on_bed` names it"
        elif name in beds:
            side, said = beds[name].side, f"as the bed need `{beds[name].id}` names it"
        elif axis:
            side, said = _by_layers(axis, assembly, (fitted or {}).get(name))
        else:
            side, said = "-z", NOTHING_NAMES
        if axis and side[1] != axis and not said.startswith("as its layers"):
            said += f", though `{assembly}` stacks its layers along {axis}"
        found[name] = (side, said)
    return found


def _by_layers(axis: str, assembly: str, fitted: tuple[str, int] | None) -> tuple[str, str]:
    """An assembly part's side: one square to its layers, the one `fit-bed` laid it on where
    that's one of them, or -axis."""
    stacked = f"as its layers run along {axis} in `{assembly}`"
    if fitted is None:
        return f"-{axis}", f"{stacked}, and no `fit-bed` has said which {axis} side, so -{axis}"
    side, call = fitted
    if side not in ON_BED:
        # Named by its normal, off an axis: read only by `fit-bed` (mqucifer/print-shop#521).
        return f"-{axis}", (
            f"{stacked}, so -{axis}, square; `fit-bed` laid it on a tilted face, {side}, at call "
            f"{call}, and a tilted side is read only by `fit-bed`"
        )
    if side[1] == axis:
        return side, f"{stacked}, and `fit-bed` laid it on {side} at call {call}"
    return f"-{axis}", (
        f"{stacked}, so -{axis}; `fit-bed` laid it on {side} at call {call}, across its layers"
    )


def _in_the_file(low: Any, high: Any, side: str) -> list[list[float]]:
    """A box of the laid mesh, turned back to the file as it's stored."""
    axis, degrees = ON_BED[side]
    back = trimesh.transformations.rotation_matrix(  # type: ignore[no-untyped-call]
        np.radians(-degrees), axis
    )[:3, :3]
    corners = np.array(
        [[x, y, z] for x in (low[0], high[0]) for y in (low[1], high[1]) for z in (low[2], high[2])]
    )
    turned = corners @ back.T
    return [
        [round(float(v), 2) + 0.0 for v in turned.min(axis=0)],
        [round(float(v), 2) + 0.0 for v in turned.max(axis=0)],
    ]


def _point(p: list[float]) -> str:
    return "(" + ", ".join(f"{v:g}" for v in p) + ")"


@dataclass(frozen=True)
class Company:
    """The files a file is printed with as one object, where they sit and laid as it's laid, as
    one mesh (`together`, with their names in `files`); or, with no mesh, why a file declared so
    is read alone (`apart`)."""

    files: tuple[str, ...] = ()
    together: trimesh.Trimesh | None = None
    apart: str = ""


def reading(
    name: str,
    side: str,
    mesh: trimesh.Trimesh,
    no_supports: str,
    panes: trimesh.Trimesh | None = None,
    pane_count: int = 0,
    whence: str = "",
    company: Company | None = None,
) -> judge.Standing:
    """One file's downward faces, from its mesh as it lies on the bed. `panes` are a frame's
    panes where they sit in it, turned as the frame is: they're in place from the pause up, so
    a lip that prints over one isn't a ceiling over air (mqucifer/print-shop#153). `company` is
    the files it's printed with as one object, where they sit (mqucifer/print-shop#531)."""
    together = company.together if company is not None else None
    area, flare = features.overhang_to_support(mesh, panes, together)
    alone = panes is not None or together is not None
    bare = features.overhang_to_support(mesh)[0] if alone else area
    places: list[dict[str, Any]] = [
        {
            "area_mm2": round(p.area_mm2, 2),
            "box": _in_the_file(p.low, p.high, side),
            "flat_mm2": round(p.flat_mm2, 2),
            "steepest_deg": round(p.steepest_deg, 1),
        }
        for p in features.overhang_places(mesh, panes, together)
    ]
    numbers: dict[str, Any] = {
        "side": side,
        **({"side_from": whence} if whence else {}),
        "to_support_mm2": round(area, 2),
        "rising_from_the_plate_mm2": round(flare, 2),
        "places": places,
        "no_supports": no_supports,
    }
    lying = f"lying on its {side} side" + (f", {whence}" if whence else "")
    if panes is not None:
        numbers["panes_in_place"] = pane_count
        numbers["without_panes_mm2"] = round(bare, 2)
        lying += (
            f", with its {pane_count} pane(s) in place from the pause up, as `pause` has them"
        )
        if bare - area >= LEAST_MM2:
            lying += f" ({bare - area:.1f} mm² of lip prints over them, and isn't over air)"
    if company is not None and together is not None:
        named = ", ".join(f"`{f}`" for f in company.files)
        numbers["printed_with"] = list(company.files)
        numbers["alone_mm2"] = round(bare, 2)
        lying += (
            f", printed as one object with {named} where they sit, as `done`'s `together` "
            "declares, the plate under the lowest of them: a face with one of them right under "
            f"it, within a layer, is carried. Alone it reads {bare:.1f} mm² to support"
        )
    elif company is not None and company.apart:
        numbers["read_alone"] = company.apart
        lying += f", read alone: {company.apart}"
    rising = (
        f" A round or chamfer rising from the plate, {flare:.1f} mm², is carried by the layers "
        "under it and isn't counted."
        if flare >= LEAST_MM2
        else ""
    )
    if area < LEAST_MM2:
        why = (
            f"{lying}, no face looks down past {features._OVERHANG_DEG:g}° off the plate: "
            f"nothing would need support.{rising}"
        )
        command = _command(name, side)
        return judge.Standing(DOWNWARD, name, command, True, False, "NONE", why, numbers)
    where = "; ".join(
        f"{p['area_mm2']:g} mm² from {_point(p['box'][0])} to {_point(p['box'][1])}"
        + (f", {p['flat_mm2']:g} mm² of it flat, a ceiling or a bridge" if p["flat_mm2"] else "")
        + f", {p['steepest_deg']:g}° past vertical at its worst"
        for p in places[:SHOWN]
    )
    more = f"; and {len(places) - SHOWN} more, in the record" if len(places) > SHOWN else ""
    why = (
        f"{lying}, {area:.1f} mm² looks down past {features._OVERHANG_DEG:g}° with nothing "
        f"under it, and would need support: {where}{more}, in the file's own coordinates.{rising}"
    )
    if no_supports:
        why += (
            f" And {no_supports}: slope each of these faces to {features._OVERHANG_DEG:g}° or "
            "steeper, as a chamfer under a ledge, or lay the file on another side"
        )
    return judge.Standing(
        DOWNWARD, name, _command(name, side), not no_supports, False, "NEEDS SUPPORT", why, numbers
    )


def _command(name: str, side: str) -> str:
    return f"downward faces of {name}, on its {side} side"


def companies(
    together: list[dict[str, str]],
    laid: dict[str, str],
    meshes: dict[str, trimesh.Trimesh],
    left_out: dict[str, str],
) -> dict[str, list[Company]]:
    """For each file a `together` declaration names, the company it's read with in each
    declaration: the others of it that lie on its side and touch it, within a layer, as one
    mesh, joined through each other. A file of a declaration that touches none of the others,
    or lies on a side none of them does, is read alone, and its company says why. `meshes` are
    the files as laid; `left_out` the files never read together, with why (a frame or a pane of
    `glass`, or a file that couldn't be read)."""
    found: dict[str, list[Company]] = {}
    for declared in together:
        names = list(declared)
        for name in names:
            if name in left_out:
                found.setdefault(name, []).append(Company(apart=left_out[name]))
        read = [n for n in names if n not in left_out and n in meshes]
        # Joined face to face, by who touches whom, on one side.
        root = {n: n for n in read}
        for k, a in enumerate(read):
            for b in read[k + 1 :]:
                same = laid.get(a, "-z") == laid.get(b, "-z")
                if (
                    same
                    and _root(root, a) != _root(root, b)
                    and features.touching(meshes[a], meshes[b])
                ):
                    root[_root(root, a)] = _root(root, b)
        for name in read:
            others = [n for n in read if n != name and _root(root, n) == _root(root, name)]
            if others:
                joined = _joined([meshes[n] for n in others])
                found.setdefault(name, []).append(Company(tuple(others), joined))
                continue
            rest = ", ".join(f"`{n}`" for n in names if n != name)
            sides = {laid.get(n, "-z") for n in read}
            why = (
                f"`done` declares it printed as one object with {rest}, but none of them lies "
                f"on its {laid.get(name, '-z')} side and touches it, within a layer"
                if len(sides) > 1
                else f"`done` declares it printed as one object with {rest}, but it touches "
                "none of them, within a layer, where they sit"
            )
            found.setdefault(name, []).append(Company(apart=why))
    return found


def _root(root: dict[str, str], name: str) -> str:
    """The file a file's joined to, by union-find."""
    while root[name] != name:
        name = root[name]
    return name


def _unread(name: str, side: str, why: str) -> judge.Standing:
    return judge.Standing(
        DOWNWARD, name, _command(name, side), False, True, "", f"it couldn't be read: {why}"
    )


def read(
    box: Box,
    files: list[str],
    laid: dict[str, str],
    where: Path,
    kept: Path,
    no_supports: dict[str, str] | None = None,
    glass: list[Any] | None = None,
    whence: dict[str, str] | None = None,
    together: list[dict[str, str]] | None = None,
) -> list[judge.Standing]:
    """Each printed file's downward faces: laid on its side and meshed by the bench, in a
    container, then read here by the print loop's own function. A given file under `references/`
    isn't printed, so it isn't read.

    `together` is the files `done` declares printed as one object, each with its material
    (mqucifer/print-shop#531): those that lie on one side and touch, within a layer, are read
    together (`companies`). A file in more than one such object is said by the one that leaves
    the most to support.

    `glass` is the frames and panes as declared (`standing.Glass`). A frame that lies flat, on
    its -z or +z side, is read with its panes in place, each turned as the frame is: its top
    lips print over the panes after the pause. On the first traced scene they read as 4,761 mm²
    of ceiling over air (mqucifer/print-shop#153)."""
    mine = [name for name in files if not name.startswith("references/")]
    if not mine:
        return []
    # A flush pane where it sits prints from its laid file: that's what's laid on the bed.
    prints_from = {
        pane: laid
        for one in glass or []
        for pane, laid in getattr(one, "laid", ())
        if pane in mine and laid in mine
    }
    framed = {
        one.frame: one
        for one in glass or []
        if one.frame in mine and laid.get(one.frame, "-z") in FLAT
    }
    # A folder of its own each time: one removed and made again under a container's mount isn't
    # there for the next container.
    scratch = kept / f"{DOWNWARD}-{uuid.uuid4().hex[:8]}"
    scratch.mkdir(parents=True)
    copies: dict[str, str] = {}
    for i, name in enumerate(mine):
        source = where / name
        if source.is_file() and name not in prints_from:
            copies[name] = f"{i}__{Path(name).name}"
            shutil.copyfile(source, scratch / copies[name])
    on_bed = {copy: laid.get(name, "-z") for name, copy in copies.items()}
    # Each frame's panes, meshed turned as their frame is, under names of their own.
    pane_copies: dict[str, list[str]] = {}
    for frame, one in framed.items():
        for k, pane in enumerate(one.panes):
            source = where / pane
            if frame in copies and source.is_file():
                copy = f"pane{len(on_bed)}_{k}__{Path(pane).name}"
                shutil.copyfile(source, scratch / copy)
                pane_copies.setdefault(frame, []).append(copy)
                on_bed[copy] = laid.get(frame, "-z")
    # The answer is written to a file beside the meshes, and read whole: a frame's panes'
    # outlines ran it to 1.4 MB, past what the harness keeps of a line (mqucifer/print-shop#181).
    request = {
        "request": "mesh",
        "files": list(on_bed),
        "out": "laid",
        "on_bed": on_bed,
        "answer": ANSWER,
    }
    answer: dict[str, Any] = {}
    failed = ""
    if copies:
        ran = box.helper("refine", [json.dumps(request)], timeout=600, where=scratch)
        try:
            answer = answered(ran, MARK, scratch).get("files") or {}
        except Unanswered as exc:
            failed = str(exc)
    # Each file as laid, for reading files printed as one object together.
    meshes: dict[str, trimesh.Trimesh] = {}
    # A given file isn't printed: what's left of a declaration is still two materials or more,
    # or it's no object of several materials, and its files are read alone.
    printed = [({f: m for f, m in one.items() if f in mine}, one) for one in together or []]
    declared = [one for one, _ in printed if len(set(one.values())) > 1]
    lone = {
        f: "`done` declares it printed as one object, but without the given files under "
        "`references/`, which aren't printed, it's no object of two materials"
        for one, whole in printed
        if len(set(one.values())) < 2 and any(f.startswith("references/") for f in whole)
        for f in one
    }
    in_glass = {f for one in glass or [] for f in one.files()} if declared else set()
    left_out: dict[str, str] = {}
    for one in declared:
        for name in one:
            stl = scratch / str(answer.get(copies.get(name, ""), {}).get("stl") or "")
            if name in in_glass:
                left_out[name] = "it's a file of `glass`, read as its frame and panes are"
            elif name in copies and not failed and stl.is_file():
                meshes.setdefault(name, trimesh.load_mesh(str(stl), force="mesh"))
    kept_with = companies(declared, laid, meshes, left_out) if declared else {}
    for name, why in lone.items():
        kept_with.setdefault(name, [Company(apart=why)])
    found = []
    for name in mine:
        if name in prints_from:
            continue
        side = laid.get(name, "-z")
        row = answer.get(copies.get(name, ""), {})
        stl = scratch / str(row.get("stl") or "")
        if name not in copies:
            found.append(_unread(name, side, "the file isn't there"))
        elif failed:
            found.append(_unread(name, side, failed))
        elif row.get("unread"):
            found.append(
                _unread(name, side, f"the bench couldn't lay it on the bed: {row['unread']}")
            )
        elif not row:
            found.append(_unread(name, side, "the bench's answer has no row for it"))
        elif not stl.is_file():
            missing = f"the bench's answer names a mesh, {stl.name}, that isn't there"
            found.append(_unread(name, side, missing))
        else:
            mesh = meshes.get(name) or trimesh.load_mesh(str(stl), force="mesh")
            said = (no_supports or {}).get(name, "")
            panes = _panes(scratch, answer, pane_copies.get(name, []))
            why = (whence or {}).get(name, "")
            if name in framed and panes is not None:
                count = framed[name].count()
                found.append(reading(name, side, mesh, said, panes, count, why))
            elif name in kept_with:
                ways = [reading(name, side, mesh, said, whence=why, company=c)
                        for c in kept_with[name]]
                found.append(max(ways, key=lambda one: one.numbers["to_support_mm2"]))
            else:
                found.append(reading(name, side, mesh, said, whence=why))
    by_name = {one.file: one for one in found}
    for pane, printed in prints_from.items():
        theirs = by_name[printed]
        found.append(
            judge.Standing(
                DOWNWARD,
                pane,
                f"downward faces of {pane}, as it prints: {printed}",
                theirs.passed,
                theirs.unsure,
                theirs.verdict,
                f"a flush pane, read as it prints, from its laid file `{printed}`: {theirs.why}",
                {**theirs.numbers, "prints_from": printed},
            )
        )
    order = {name: k for k, name in enumerate(mine)}
    return sorted(found, key=lambda one: order[one.file])


def _panes(scratch: Path, answer: dict[str, Any], copies: list[str]) -> trimesh.Trimesh | None:
    """A frame's panes as one mesh, as the bench meshed them, or None where any is missing: a
    frame is read with all its panes or with none."""
    meshes = []
    for copy in copies:
        stl = scratch / str(answer.get(copy, {}).get("stl") or "")
        if not stl.is_file():
            return None
        meshes.append(trimesh.load_mesh(str(stl), force="mesh"))
    if not meshes:
        return None
    return _joined(meshes)


def _joined(meshes: list[trimesh.Trimesh]) -> trimesh.Trimesh:
    """Several meshes as one, each where it is."""
    offsets = np.cumsum([0, *[len(m.vertices) for m in meshes[:-1]]])
    return trimesh.Trimesh(
        np.vstack([m.vertices for m in meshes]),
        np.vstack([m.faces + int(at) for m, at in zip(meshes, offsets, strict=True)]),
        process=False,
    )


def said(found: list[judge.Standing]) -> list[str]:
    """Each file's reading as a line, for a reply or a stop."""
    lines = []
    for one in found:
        mark = "can't tell" if one.unsure else "ok" if one.passed else "NEEDS SUPPORT"
        lines.append(f"- {one.file}, {mark}: {one.why}")
    return lines
