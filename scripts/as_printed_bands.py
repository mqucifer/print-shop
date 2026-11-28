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
from bench import classify
from bench.cli import main

FOUND = []
original = classify.exact_checked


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
    full = whole > 0
    short = np.where(full, (orca - (mesh - wedges)) / np.where(full, whole, 1), 0.0)
    order = np.argsort(-short)[:3]
    FOUND.append({"bands": int(full.sum()), "short_pct": bands.short * 100,
                  "over_pct": bands.over * 100, "strided_pct": bands.strided * 100,
                  "unread": bands.unread, "worst": [{
                      "height": float((b + 0.5) / count), "short_pct": float(100 * short[b]),
                      "wedges_pct": float(100 * wedges[b] / whole[b]) if whole[b] else 0.0,
                      "core_pct": float(100 * orca[b] / whole[b]) if whole[b] else 0.0,
                      "elements": int(elements[b])} for b in order if full[b]]})
    return bands


classify.exact_checked = checked
try:
    code = main(["load", *sys.argv[1:]])
finally:
    json.dump(FOUND, open("bands.json", "w"))
sys.exit(code)
'''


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
                      f"{band['core_pct']:.1f}%; {band['elements']} elements")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
