"""Which files of a print group take the same space, inside the container, for the harness.

On both real runs the delivered folder held `frame` beside `frame_base` and `cap`, its two halves,
so loading them together drew one frame on top of another. Files printed together can't overlap.
`clearance` reads every pair with a gap too, which over 15 files ran past 600 s, so this asks only
what grouping needs: how much each pair shares, by Manifold's intersection of their meshes, and
again by OCCT's `common` where the mesh says they share more than a sliver. Each file's box comes
too, for the size a delivered folder states.

Each argument is a file. `--plates=<JSON>`, a list of lists of files, reads only the pairs that
print together on one of them (mqucifer/print-shop#421): a flush stained-glass run's tens of files
read as one group ran past 600 s on every pair, where a frame and its laid panes never share a
plate. Without it every pair is read. It stops itself before its limit (`BENCH_TIMEOUT`, by `pace`'s
margin) and says which files and pairs it didn't reach, rather than being stopped saying nothing.

It prints one line, `MARK` then JSON.
"""

from __future__ import annotations

import json
import sys
import time
from typing import Any

MARK = "ROUNDS_OVERLAP "
#: Shared volume under this, in mm³, is faces touching, as a pane on its pocket's floor.
SLIVER_MM3 = 0.5
PLATES = "--plates="


def pairs_of(names: list[str], plates: list[list[str]] | None) -> list[tuple[str, str]]:
    """Each pair to read once, in the files' order: every pair, or those on one plate."""
    if plates is None:
        return [(a, b) for i, a in enumerate(names) for b in names[i + 1 :]]
    at = {name: k for k, name in enumerate(names)}
    found: dict[tuple[str, str], None] = {}
    for plate in plates:
        on = sorted({f for f in plate if f in at}, key=at.__getitem__)
        for i, a in enumerate(on):
            for b in on[i + 1 :]:
                found[(a, b)] = None
    return list(found)


def main(argv: list[str] | None = None) -> None:
    from . import pace, progress
    from .shapes import NoAnswer, load

    began = time.monotonic()
    given = sys.argv[1:] if argv is None else argv
    plates: list[list[str]] | None = None
    names: list[str] = []
    for arg in given:
        if arg.startswith(PLATES):
            plates = [[str(f) for f in plate] for plate in json.loads(arg[len(PLATES) :])]
        else:
            names.append(arg)
    paced = pace.Pace.from_env()

    def late() -> bool:
        limit = paced.limit
        return limit is not None and progress.since() > limit - paced.margin(limit)

    found: dict[str, Any] = {"files": {}, "pairs": [], "unread": {}, "unreached": []}
    loaded = {}
    for name in names:
        if late():
            found["unread"][name] = "not reached before the helper's limit"
            continue
        try:
            part = load(name)
            box = part.bounds()
            loaded[name] = (part, part.manifold(fine=False), box)
            found["files"][name] = {"bounds_mm": [[round(float(v), 3) for v in c] for c in box]}
        except (NoAnswer, OSError, ValueError) as exc:
            found["unread"][name] = str(exc)[:300]
    to_read = [(a, b) for a, b in pairs_of(names, plates) if a in loaded and b in loaded]
    for k, (a, b) in enumerate(to_read):
        if late():
            found["unreached"] = [list(p) for p in to_read[k:]]
            break
        (pa, ma, ba), (pb, mb, bb) = loaded[a], loaded[b]
        if (ba[1] < bb[0]).any() or (bb[1] < ba[0]).any():
            continue
        mesh = float((ma ^ mb).volume())
        if mesh <= SLIVER_MM3:
            continue
        pair: dict[str, Any] = {"files": [a, b], "mesh_mm3": round(mesh, 3)}
        if pa.is_brep and pb.is_brep:
            common = pa.shape.intersect(pb.shape)
            pair["occt_mm3"] = round(float(common.Volume()), 3)
        found["pairs"].append(pair)
    if paced.limit is not None:
        found["limit_s"] = paced.limit
    found["read_pairs"] = len(to_read) - len(found["unreached"])
    found["seconds"] = round(time.monotonic() - began, 2)
    print(MARK + json.dumps(found))
