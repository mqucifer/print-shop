"""Where a `load` read can't go on, said early and said where (mqucifer/print-shop#515,
mqucifer/print-shop#518), in the bench's second image. Nothing here changes how the bench reads
anything else, and nothing here comes from anyone's design.

`python where_forced.py make` writes `rounded/`: a bar 40 x 12 x 10 along x, its bottom on z 0,
every edge rounded 2 mm at once (`rounded.step`), and the same bar with its edges sharp
(`sharp.step`), each with an assembly file of its own, held fixed at x 0.

`python where_forced.py MODE load ASSEMBLY ...` runs `load` as the bench does, with:

- `plain`: nothing forced;
- `unspread`: every mesh made as two passes' first pass makes it, gmsh not spreading a face's
  size from its edges into the solid (`load._Model.spread`), the rest as the one pass;
- `wrong-at:X,Y,Z`: the elements whose middles lie within 1.5 mm of the place taken as having
  no six mid-side nodes of their own (`load.misordered`), and CalculiX refusing to run, so a
  read that solves anything fails on that and not on them;
- `room-short`: the container's room, as `load` asks it (`bench.cae.room`), a MB, so the first
  mesh made is past it, wherever it's asked.
"""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, "/opt/bench")
sys.path.append("/opt/conda/lib")

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

#: The bar, as the tests read it, in mm, and its rounds.
LONG, WIDE, TALL, ROUND = 40.0, 12.0, 10.0, 2.0


def make() -> None:
    out = Path("rounded")
    out.mkdir(exist_ok=True)
    bar = Part.makeBox(LONG, WIDE, TALL, App.Vector(0, 0, 0))
    rounded = bar.makeFillet(ROUND, bar.Edges)
    for name, shape in (("sharp", bar), ("rounded", rounded)):
        assert shape.isValid() and len(shape.Solids) == 1, name
        shape.exportStep(str(out / f"{name}.step"))
        (out / f"{name}.json").write_text(json.dumps({
            "parts": [{"name": "bar", "file": f"{name}.step", "layers": "z"}],
            "joints": [],
            "held": [{"plane": "x=0", "how": "fixed"}],
        }))  # fmt: skip


mode, given = sys.argv[1], sys.argv[2:]
if mode == "make":
    make()
    sys.exit(0)
load: Any = importlib.import_module("bench.load")
cae: Any = importlib.import_module("bench.cae")
main = importlib.import_module("bench.cli").main
if mode == "plain":
    pass
elif mode == "unspread":
    made = load._Model.__init__

    def unspread(self: Any, *args: Any, **kwargs: Any) -> None:
        made(self, *args, **kwargs)
        self.spread = False

    load._Model.__init__ = unspread
elif mode.startswith("wrong-at:"):
    import numpy as np

    place = np.array([float(v) for v in mode.split(":", 1)[1].split(",")])
    checked = load.misordered

    def wrong_near(wired: Any, points: Any) -> Any:
        found = checked(wired, points)
        middles = points[wired[:, :4]].mean(axis=1)
        return found | (np.linalg.norm(middles - place, axis=1) < 1.5)

    def no_solve(*given: Any, **more: Any) -> None:
        raise RuntimeError("CalculiX was asked to solve, forced by the test")

    load.misordered = wrong_near
    load._ccx = no_solve
    load.ccx_one_thread = no_solve
elif mode == "room-short":
    cae.room = lambda cgroup=None, files=True: 2**20
else:
    raise SystemExit(f"no such mode: {mode}")
sys.exit(main(given))
