#!/usr/bin/env python3
"""Where a printed part's mesh's core is short of or over Orca's, band by band of its layers,
on an assembly of one's own (mqucifer/print-shop#363), in shares only.

Run from the folder the assembly is in, with the words `load` would be given:

    uv run python <print-shop>/scripts/as_printed_bands.py ASSEMBLY.json --weight KG --at X,Y,Z
        [any other of load's words]

It runs `load` in a folder of its own in the bench's second image, under an hour's limit,
watching each read's band check (`classify.exact_checked`). For each read it says how many
bands, the most short, over and strided, and layers unread; and its three bands most short:
where along the part's height, as a share of it; how short, as a share of the band; its wedges'
volume and Orca's core there, as shares of the band; and how many elements it holds. Nothing of
any part's name, shape or place is printed.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

from print_shop.bench import host

sys.path.insert(0, str(Path(__file__).parent))
from as_printed_profile import files_of  # noqa: E402

RUNNER = r'''
import json, sys
sys.path.insert(0, "/opt/bench")
sys.path.append("/opt/conda/lib")
import FreeCAD as App  # noqa: F401 - before Part
import numpy as np
import shapely
from bench import areas, classify
from bench.cli import main

FOUND = []
original = classify.exact_checked
original_exact = classify.exact
PRISMS = {}


def exact(layered, corners, prisms):
    found = original_exact(layered, corners, prisms)
    PRISMS[id(found)] = prisms
    return found


def overlap(layered, prisms, layers):
    # What the wedges' sections overlap by, in mm3, at the middle of each of `layers`.
    if not len(prisms):
        return 0.0
    axis = layered.layers
    low, high = prisms[..., axis].min(axis=1), prisms[..., axis].max(axis=1)
    over = 0.0
    for k in layers:
        at = layered.low + (k + 0.5) * layered.height
        live = np.flatnonzero((low < at) & (high > at))
        if not len(live):
            continue
        poly, count = areas.sections(prisms[live], areas.PRISM_EDGES, axis, np.full(len(live), at))
        shapes = [shapely.Polygon(p[:c]).buffer(0) for p, c in zip(poly, count) if c >= 3]
        shapes = [g for g in shapes if g.area > 0]
        if shapes:
            over += (sum(g.area for g in shapes) - shapely.union_all(shapes).area) * layered.height
    return over


def checked(layered, found, share, band=classify.BAND):
    bands = original(layered, found, share, band)
    count = max(1, round((layered.high - layered.low) / band))
    each = max(1, int(np.ceil(layered.count / count)))
    rows = found.spans
    element, layer, volume = rows[:, 0].astype(int), rows[:, 1].astype(int), rows[:, 2]
    which = np.minimum(layer // each, count - 1)
    whole = np.bincount(which, weights=volume, minlength=count)
    mesh = np.bincount(which, weights=volume * share[element], minlength=count)
    where = np.minimum(np.arange(layered.count) // each, count - 1)
    wedges = np.bincount(where, weights=found.layer_wedges, minlength=count)
    orca = np.bincount(where, weights=found.layer_core, minlength=count)
    elements = np.array([len(np.unique(element[which == b])) for b in range(count)])
    own = np.maximum(found.whole, 1e-12)
    raw = (found.core + found.in_wedges - found.wedges_core) / own
    lost = np.maximum(raw - 1, 0) * own
    clipped = np.bincount(which, weights=lost[element] * volume / own[element], minlength=count)
    held_w = np.bincount(which, weights=found.in_wedges[element] * volume / own[element],
                         minlength=count)
    prisms = PRISMS.get(id(found), np.zeros((0, 6, 3)))
    full = whole > 0
    short = np.where(full, (orca - (mesh - wedges)) / np.where(full, whole, 1), 0.0)
    picked = [*np.argsort(-short)[:3], int(np.argmax(-short))]

    def said(b):
        mine = np.flatnonzero(where == b)
        picks = np.linspace(0, len(mine) - 1, min(len(mine), 5)).astype(int)
        sample = mine[picks] if len(mine) else []
        lap = overlap(layered, prisms, sample) * len(mine) / max(len(sample), 1)
        return {"height": float((b + 0.5) / count), "short_pct": float(100 * short[b]),
                "wedges_pct": float(100 * wedges[b] / whole[b]),
                "core_pct": float(100 * orca[b] / whole[b]),
                "overlap_pct": float(100 * lap / whole[b]),
                "clipped_pct": float(100 * clipped[b] / whole[b]),
                "outside_pct": float(100 * (wedges[b] - held_w[b]) / whole[b]),
                "elements": int(elements[b])}

    FOUND.append({"bands": int(full.sum()), "short_pct": bands.short * 100,
                  "over_pct": bands.over * 100, "strided_pct": bands.strided * 100,
                  "unread": bands.unread,
                  "worst": [said(int(b)) for b in dict.fromkeys(picked) if full[b]]})
    return bands


classify.exact = exact
classify.exact_checked = checked
try:
    code = main(["load", *sys.argv[1:]])
finally:
    json.dump(FOUND, open("bands.json", "w"))
sys.exit(code)
'''


def kind_of(reply: str) -> str:
    """A NO ANSWER's kind, its words without its figures or names: what refused it."""
    found = re.search(r"^verdict: NO ANSWER: (.*)$", reply, re.M)
    if not found:
        return "none"
    words = re.sub(r"\([^)]*\)", "", found.group(1))
    words = re.sub(r"-?\d[\d.,]*", "#", words)
    return re.sub(r"the part \S+", "the part", words)[:160]


def main(argv: list[str]) -> int:
    if not argv or not argv[0].endswith(".json"):
        print("give the assembly and load's words: as_printed_bands.py ASSEMBLY.json ...")
        return 2
    source = Path.cwd()
    work = Path(tempfile.mkdtemp(prefix="as-printed-bands-"))
    try:
        folder = Path(argv[0]).parent
        for path in [Path(argv[0]), *(folder / f for f in files_of(source / argv[0]))]:
            (work / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(source / path, work / path)
        (work / "bands_load.py").write_text(RUNNER)
        done = host.run(["bands_load.py", *argv], work, timeout=3600, python=True,
                        image=host.CAE_IMAGE)  # fmt: skip
        verdict = re.search(r"^verdict: (OK|FAIL|DISAGREE|NO ANSWER|UNREAD)", done.stdout, re.M)
        print(f"verdict: {verdict.group(1) if verdict else 'none said'}")
        print(f"why: {kind_of(done.stdout)}")
        found_file = work / "bands.json"
        if not found_file.exists():
            print("nothing watched")
            return 1
        for k, one in enumerate(json.loads(found_file.read_text()), 1):
            print(f"read {k}: {one['bands']} bands; short {one['short_pct']:.2f}%, over "
                  f"{one['over_pct']:.2f}%, strided {one['strided_pct']:.2f}%, layers unread "
                  f"{one['unread']}")
            for band in one["worst"]:
                print(f"  at {band['height']:.2f} of its height: short {band['short_pct']:.2f}% "
                      f"of the band; its wedges {band['wedges_pct']:.1f}% of it, Orca's core "
                      f"{band['core_pct']:.1f}%; the wedges overlapping by "
                      f"{band['overlap_pct']:.2f}% "
                      f"of it, the shares' clip at all core losing {band['clipped_pct']:.2f}%, "
                      f"the wedges outside every element {band['outside_pct']:.2f}%; "
                      f"{band['elements']} elements")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
