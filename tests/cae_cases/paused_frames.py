"""Planted stained-glass frames and panes for a pane's way in at the pause
(mqucifer/print-shop#424), made from scratch in FreeCAD. Nothing here comes from anyone's design.

A frame 30 x 30 x 3, a window 16 x 16 straight through it, and a pocket 20 x 20 from its floor
at z 1 to its ceiling at z 2.2: a ledge under the pane and a lip over it, each 2 mm wide. At
0.2 mm layers the layer from z 2.2 is the first over the pocket, so the pause is after layer 11,
at z 2.2, and the pane's top at z 2 is 0.2 mm under it.

- `frame.step`: that frame.
- `pane.step`: a flat pane 19.5 x 19.5 x 1 on the ledge, 0.25 mm clear of the pocket all round,
  2 mm under the lip: trapped by the finished frame, and dropped in cleanly at the pause.
- `pane-big.step`: the same 20.5 across, 0.25 mm into the pocket's walls all round: it can't go
  in even at the pause.
- `flush.step`: a flush pane where it sits, its body as `pane.step`'s and a raised face
  15.5 x 15.5 down through the window under it to the frame's underside, 0.25 mm clear of it.
- `flush-laid.step`: the same laid for the bed, body down, beside the frame: how it prints.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.append("/opt/conda/lib")

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402


def box(low: tuple[float, float, float], high: tuple[float, float, float]) -> Part.Shape:
    size = [b - a for a, b in zip(low, high, strict=True)]
    return Part.makeBox(*size, App.Vector(*low))


def square(half: float, z0: float, z1: float, x: float = 0.0) -> Part.Shape:
    return box((x - half, -half, z0), (x + half, half, z1))


def save(shape: Part.Shape, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    assert shape.isValid() and len(shape.Solids) == 1, path
    shape.exportStep(str(path))


def main() -> None:
    out = Path("glass")
    frame = square(15, 0, 3).cut(square(8, -1, 4)).cut(square(10, 1, 2.2)).removeSplitter()
    save(frame, out / "frame.step")
    save(square(9.75, 1, 2), out / "pane.step")
    save(square(10.25, 1, 2), out / "pane-big.step")
    save(square(9.75, 1, 2).fuse(square(7.75, 0, 1)).removeSplitter(), out / "flush.step")
    laid = square(9.75, 0, 1, x=40).fuse(square(7.75, 1, 2, x=40)).removeSplitter()
    save(laid, out / "flush-laid.step")
    print("made", sorted(str(p) for p in out.glob("*.step")))


if __name__ == "__main__":
    main()
