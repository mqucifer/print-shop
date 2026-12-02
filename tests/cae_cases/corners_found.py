"""Each planted part's inside corners as the corner rule reads them from its B-rep
(`bench/corners.py`, mqucifer/print-shop#407 and mqucifer/print-shop#449), as JSON on the last
line: for each, its sharp concave edges, and its fillets under `CORNER_RADIUS_MM` with each
radius. Run in the bench's second image, from the folder `make_fixtures.py` made."""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, "/opt/bench")
sys.path.append("/opt/conda/lib")

import FreeCAD  # noqa: E402, F401 - before Part
import Part  # noqa: E402

corners: Any = importlib.import_module("bench.corners")

NAMES = ("beam", "slotted", "slotted-round", "stepped", "stepped-round-1", "stepped-round-2.9",
         "stepped-round-3")

found = {}
for name in NAMES:
    solid = Part.read(str(Path("load") / f"{name}.step")).Solids[0]
    sharp = corners.sharp_concave(solid)
    rounded = corners.small_fillets(solid)
    found[name] = {
        "sharp": [c.plain() for c in sharp],
        "radii": sorted({round(c.radius_mm, 3) for c in rounded}),
        "rounded_turns": sorted({round(c.turn_deg) for c in rounded}),
        "rounded_lines": len(rounded),
    }
print(json.dumps(found))
