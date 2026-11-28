"""Which elements turned inside out are in a glass band's leading (mqucifer/print-shop#382), read
by `load._Model._leading` and `load.in_band` on made-up parts, in the bench's second image:
nothing here is anyone's design.

`python leading_cases.py OUT` writes in the folder OUT a frame, 20 x 20 x 6 mm, its band an L, a
strip 10 mm wide up its -x side and one 5 mm wide along its -y side, 20 mm high, so the band's
box is the frame's whole top while its volume isn't. On the frame's top are two bumps 4 x 4 x 2
mm, one inside the band and one outside its volume, inside its box, and a pillar 3 mm round and
10 mm high inside the band. Under the band's strip a block is glued, the face the two share
within the band. It joins them as `load` does, and names tiny elements, each by its middle, as a
mesh's: printed as `found:` and JSON, each case's faces and elements, and what `_leading` and
`_inverted_read` make of them.
"""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

sys.path.insert(0, "/opt/bench")
sys.path.append("/opt/conda/lib")

import FreeCAD as App  # noqa: E402
import numpy as np  # noqa: E402
import Part  # noqa: E402

# The bench as the container mounts it, `bench`, not as this repository installs it.
load: Any = importlib.import_module("bench.load")
assembly = importlib.import_module("bench.assembly")

#: Each element's middle, by its name: the size it's meshed at is `SIZE`, and each is a regular
#: tetrahedron `SIDE` mm along its sides.
SIZE, SIDE = 1.0, 0.2
ELEMENTS = {
    "under the band's bump": (4, 14, 7.9),
    "under the bump outside the band": (16, 14, 7.9),
    "in the frame over the face it shares": (5, 10, 0.1),
    "in the block under the face it shares": (5, 10, -0.1),
    # On the pillar's axis, its side 3 mm off, past `SIZE`: inside the side's box, but no face
    # is within the mesh's size of it.
    "inside the pillar, no face near": (5, 5, 11),
}


def made(out: Path) -> Path:
    box = Part.makeBox
    frame = box(20, 20, 6).fuse([
        box(4, 4, 2, App.Vector(2, 12, 6)),
        box(4, 4, 2, App.Vector(14, 12, 6)),
        Part.makeCylinder(3, 10, App.Vector(5, 5, 6)),
    ]).removeSplitter()  # fmt: skip
    band = box(10, 20, 20).fuse(box(10, 5, 20, App.Vector(10, 0, 0))).removeSplitter()
    block = box(8, 18, 10, App.Vector(1, 1, -10))
    out.mkdir(exist_ok=True)
    for name, shape in (("frame", frame), ("band", band), ("block", block)):
        solids = [s for s in shape.Solids if s.Volume > 1e-6]
        assert len(solids) == 1, (name, len(solids))
        solids[0].exportStep(str(out / f"{name}.step"))
    file = out / "parts.json"
    file.write_text(json.dumps({
        "parts": [
            {"name": "frame", "file": "frame.step", "layers": "z", "band": "band.step"},
            {"name": "block", "file": "block.step", "layers": "z"},
        ],
        "joints": [{"between": ["frame", "block"], "kind": "bonded"}],
        "held": [{"plane": "z=-10", "how": "fixed", "part": "block"}],
    }))  # fmt: skip
    return file


class Mesh:
    """A mesh as far as `_leading` asks: each element's nodes."""

    def __init__(self, elements: dict[int, tuple[int, ...]]) -> None:
        self.elements = elements

    def getElementNodes(self, number: int) -> tuple[int, ...]:  # noqa: N802 - FreeCAD's name
        return self.elements[number]


def main() -> None:
    file = made(Path(sys.argv[1]))
    parts = assembly.read(str(file))
    placed = load._placed(parts)
    args = SimpleNamespace(toward="-z", weight=1.0, at=[], over=5.0, lift=None)
    model = load._Model(parts, placed, args, SIZE)
    model.join(App.newDocument("Leading"))
    # A regular tetrahedron's corners, each side `SIDE` long.
    corners = SIDE / 8**0.5
    offsets = [(1, 1, 1), (1, -1, -1), (-1, 1, -1), (-1, -1, 1)]
    nodes: dict[int, Any] = {}
    elements: dict[int, tuple[int, ...]] = {}
    numbers: dict[str, int] = {}
    for k, (name, middle) in enumerate(ELEMENTS.items(), 1):
        ids = []
        for j, offset in enumerate(offsets):
            node = 10 * k + j
            nodes[node] = np.array(middle, dtype=float) + corners * np.array(offset, dtype=float)
            ids.append(node)
        elements[k] = tuple(ids)
        numbers[name] = k
    model.nodes, model.fem = nodes, Mesh(elements)
    band = [s for s in Part.read(str(file.parent / "band.step")).Solids if s.Volume > 1e-6]

    def face_at(*point: float) -> Any:
        vertex = Part.Vertex(App.Vector(*point))
        return min(model.whole.Faces, key=lambda f: f.distToShape(vertex)[0])

    found: dict[str, Any] = {
        "in_band": {
            "the band's bump's top": load.in_band(face_at(4, 14, 8), band),
            "the top of the bump outside the band, inside its box": load.in_band(
                face_at(16, 14, 8), band
            ),
            "the face the frame and block share": load.in_band(face_at(5, 10, 0), band),
        },
        "leading": {
            name: list(model._leading([number])) for name, number in numbers.items()
        },
    }
    some = [numbers["under the band's bump"], numbers["under the bump outside the band"]]
    found["leading"]["both bumps"] = list(model._leading(some))
    said = "".join(f"        determinant in element {n}\n" for n in some)
    load._by_load["now"] = True
    stopped = model._inverted_read(said, ": 2 element(s)")
    found["both bumps read"] = [type(stopped).__name__, str(stopped)]
    both = [numbers["under the band's bump"], numbers["in the frame over the face it shares"]]
    said = "".join(f"        determinant in element {n}\n" for n in both)
    unread = model._inverted_read(said, ": 2 element(s)")
    found["both in the band read"] = [type(unread).__name__, str(unread)]
    print("found: " + json.dumps(found))


if __name__ == "__main__":
    main()
