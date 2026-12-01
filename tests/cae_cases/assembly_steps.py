"""Planted parts for an assembly run's steps (mqucifer/print-shop#434), made from scratch in
FreeCAD. Nothing here comes from anyone's design.

A two-piece post with a plate between its pieces, and a spool with a ring on it:

- `post/lower.step`: the post's lower piece, 20 x 20, from z 0 to 100.
- `post/plate.step`: a plate 80 x 80, from z 100 to 110, on the lower piece, a hole 11 x 11
  through its middle.
- `post/upper.step`: the upper piece, 20 x 20 from z 110 to 200, on the plate, and a tenon
  10 x 10 under it, down through the plate's hole to the lower piece's top: 0.5 mm clear of the
  hole all round.
- `post/table.json`: the three placed where they're built, the tenon a dovetail sliding -z.
- `spool/spool.step`: one piece, a shaft 10 x 10 from z 0 to 100 with a flange 30 x 30 and 5 thick
  at each end.
- `spool/ring.step`: a ring 24 x 24 from z 40 to 50 round the shaft, its hole 12 x 12: too small
  to pass either flange.
- `spool/table.json`: the two where they're built.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.append("/opt/conda/lib")

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402


def box(low: tuple[float, float, float], high: tuple[float, float, float]) -> Part.Shape:
    size = [b - a for a, b in zip(low, high, strict=True)]
    return Part.makeBox(*size, App.Vector(*low))


def square(half: float, z0: float, z1: float) -> Part.Shape:
    return box((-half, -half, z0), (half, half, z1))


def save(shape: Part.Shape, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    solid = shape.removeSplitter()
    solid.exportStep(str(path))


def part(name: str, file: str) -> dict[str, object]:
    return {"name": name, "file": file, "layers": "z"}


here = Path.cwd()
save(square(10, 0, 100), here / "post" / "lower.step")
save(square(40, 100, 110).cut(square(5.5, 100, 110)), here / "post" / "plate.step")
save(square(10, 110, 200).fuse(square(5, 100, 110)), here / "post" / "upper.step")
(here / "post" / "table.json").write_text(
    json.dumps(
        {
            "parts": [
                part("lower", "lower.step"),
                part("plate", "plate.step"),
                part("upper", "upper.step"),
            ],
            "joints": [
                {"between": ["upper", "lower"], "kind": "dovetail", "slides": "-z"},
                {
                    "between": ["plate", "lower"],
                    "kind": "bolted",
                    "bolt": "m4-8.8",
                    "insert": "m4-heat-set",
                    "at": [[30, 0, 105]],
                },
            ],
        }
    )
)
spool = square(5, 0, 100).fuse(square(15, 0, 5)).fuse(square(15, 95, 100))
save(spool, here / "spool" / "spool.step")
save(square(12, 40, 50).cut(square(6, 40, 50)), here / "spool" / "ring.step")
(here / "spool" / "table.json").write_text(
    json.dumps({"parts": [part("spool", "spool.step"), part("ring", "ring.step")]})
)
print("made")
