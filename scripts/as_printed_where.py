#!/usr/bin/env python3
"""Where a printed part's core reads worst, on an assembly of one's own (mqucifer/print-shop#363),
in counts and shares only.

Run from the folder the assembly is in, with the words `load` would be given:

    uv run python <print-shop>/scripts/as_printed_where.py ASSEMBLY.json --weight KG --at X,Y,Z
        [any other of load's words] [--refine-anyway]

It copies the assembly and the files it names into a folder of its own and runs `load` there in
the bench's second image, under an hour's limit, watching each printed core's reading
(`_Model._core_read`). For each mesh and each printed core's worst place, across its layers and
its stretch, it says: the reading and its limit; where it is along the part's height, as a share
of it; the kind of the part's face nearest it, how many cells off, and how far that face leans
toward the layers (sine); how many cells it is from a held face and from a joint's faces; and the
size of the elements it's read in against the size it would be refined to. With
`--refine-anyway`, a read that fails beyond doubt is refined all the same, as a check of what a
finer mesh reads there. Nothing of any part's name, shape or place is printed.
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
from as_printed_bands import kind_of  # noqa: E402
from as_printed_profile import files_of  # noqa: E402

RUNNER = r'''
import json, os, sys
sys.path.insert(0, "/opt/bench")
sys.path.append("/opt/conda/lib")
import FreeCAD as App  # noqa: F401 - before Part
import Part
import numpy as np
from bench import load
from bench.cli import main

FOUND = []
original = load._Model._core_read
if os.environ.get("REFINE_ANYWAY"):
    load._fails_beyond_doubt = lambda fine, coarse: False


def core_read(self, part, cell, figures, numbers, way, first, second):
    read = original(self, part, cell, figures, numbers, way, first, second)
    k = [p.name for p in self.assembly.parts].index(part.name)
    layered = self.cores[part.name]
    turn, at0 = part.matrix(), np.array(part.at, dtype=float)
    size = float(read.get("cell_mm") or 0) or 1.0
    aim = max(load.REFINE_SIZE_CELLS * size, load.HELD_FINEST)
    faces = list(self.solids[k].Faces)
    held = [*self.fixed, *sum(self.standing.values(), [])]
    joints = [f for fs in getattr(self, "joint_faces", {}).values() for f in fs]
    for key, value, limit in (("across", "across_layers_pct", "across_limit_pct"),
                              ("stretch", "stretch_pct", "stretch_limit_pct")):
        at = np.asarray(read[f"{key}_at"], dtype=float)
        own = (at - at0) @ turn
        span = layered.high - layered.low
        vertex = Part.Vertex(App.Vector(*at))
        nearest = min(faces, key=lambda f: f.distToShape(vertex)[0])
        off, pairs, _ = nearest.distToShape(vertex)
        u, v = nearest.Surface.parameter(pairs[0][0])
        n = nearest.normalAt(u, v)
        lean = abs(float(np.array([n.x, n.y, n.z]) @ part.layers_way()))
        FOUND.append({
            "mesh_mm": self.size, "reading": key, "pct": float(read[value]),
            "limit_pct": float(read[limit]),
            "height": (float(own[layered.layers]) - layered.low) / span if span else 0.0,
            "nearest": type(nearest.Surface).__name__, "to_face_cells": float(off / size),
            "lean": lean,
            "from_held_cells": (min(f.distToShape(vertex)[0] for f in held) / size
                                if held else None),
            "from_joint_cells": (min(f.distToShape(vertex)[0] for f in joints) / size
                                 if joints else None),
            "elements_mm": read.get(f"{key}_cell_mesh_mm"), "aim_mm": aim,
            "refined": len(self.refine_at),
        })
    return read


load._Model._core_read = core_read
try:
    code = main(["load", *sys.argv[1:]])
finally:
    json.dump(FOUND, open("where.json", "w"))
sys.exit(code)
'''


def main(argv: list[str]) -> int:
    if not argv or not argv[0].endswith(".json"):
        print("give the assembly and load's words: as_printed_where.py ASSEMBLY.json ...")
        return 2
    anyway = "--refine-anyway" in argv
    argv = [a for a in argv if a != "--refine-anyway"]
    source = Path.cwd()
    work = Path(tempfile.mkdtemp(prefix="as-printed-where-"))
    try:
        folder = Path(argv[0]).parent
        for path in [Path(argv[0]), *(folder / f for f in files_of(source / argv[0]))]:
            (work / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(source / path, work / path)
        runner = RUNNER if not anyway else "import os\nos.environ['REFINE_ANYWAY'] = '1'\n" + RUNNER
        (work / "where_load.py").write_text(runner)
        done = host.run(["where_load.py", *argv], work, timeout=3600, python=True,
                        image=host.CAE_IMAGE)  # fmt: skip
        verdict = re.search(r"^verdict: (OK|FAIL|DISAGREE|NO ANSWER|UNREAD)", done.stdout, re.M)
        print(f"verdict: {verdict.group(1) if verdict else 'none said'}"
              + (" (refined anyway)" if anyway else ""))
        print(f"why: {kind_of(done.stdout)}")
        found_file = work / "where.json"
        if not found_file.exists():
            print("nothing watched")
            return 1
        for one in json.loads(found_file.read_text()):
            held = one["from_held_cells"]
            joint = one["from_joint_cells"]
            print(f"mesh at most {one['mesh_mm']:g} mm, {one['refined']} place(s) refined: the "
                  f"core's worst {one['reading']}, {one['pct']:.3f}% of {one['limit_pct']:.3g}%; "
                  f"at {one['height']:.2f} of the part's height; its nearest face a "
                  f"{one['nearest']}, {one['to_face_cells']:.2f} cells off, leaning "
                  f"{one['lean']:.2f} toward the layers; "
                  + (f"{held:.1f} cells from a held face; " if held is not None else "")
                  + (f"{joint:.1f} cells from a joint's faces; " if joint is not None else "")
                  + f"in elements of {one['elements_mm']} mm against an aim of "
                  f"{one['aim_mm']:.3g} mm")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
