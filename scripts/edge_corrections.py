#!/usr/bin/env python3
"""Negative corner wedges at a printed part's sharp edges, as a prototype (mqucifer/print-shop#363).

`load` lays a printed part's skin as wedges on its faces, straight in across a sharp edge, and
takes the overlap at a convex edge off by each wedge's own share of its volume: exact in volume,
but the share scales a wedge's whole stiffness, so across the stress the skin reads soft by
about half a skin depth's compliance at each such edge. This solves, apart from `load`, a box
beam along its extrusion, one piece and two halves meeting at a joint face across the bending,
three ways: its square edges mitred (exact in place where the mitre stands); straight in with
the shares (as `load` reads it); and straight in with corrections, two negative C3D15 wedges on
each sharp convex edge segment's doubled corner and two positive ones on each three-face convex
corner's tripled one, their own nodes tied to the edge's existing ones as exact linear sums.
For each it says the tip's movement, the held stiffness's least eigenvalue (positive: the
negative wedges never outweigh their positive ones), and the energy against the work.

    uv run --with scipy python scripts/edge_corrections.py [--mesh MM]

The solid is the core, isotropic; the wedges the skin less it, 1 mm all round.
"""

from __future__ import annotations

import argparse
import math
import sys
from collections.abc import Callable
from typing import Any

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spl
import shapely

from print_shop.bench import classify, load, wedges

#: The skin's and the core's moduli, in MPa, their Poisson's ratio, and the skin's depth, mm.
SKIN, CORE, NU, DEPTH = 1500.0, 60.0, 0.35, 1.0
#: The beam: its section, its length, the joint's place, and the load at its tip, in N.
WIDE, TALL, LONG, JOINT, PUSH = 20.0, 10.0, 120.0, 60.0, 10.0

#: A node of a correction wedge: an existing one, or a sum of existing ones, weighted.
Node = int | list[tuple[int, float]]


def isotropic(modulus: float) -> np.ndarray:
    """An isotropic material's C_ijkl."""
    lame = modulus * NU / ((1 + NU) * (1 - 2 * NU))
    shear = modulus / (2 * (1 + NU))
    eye = np.eye(3)
    return np.asarray(lame * np.einsum("ij,kl->ijkl", eye, eye)
                      + shear * (np.einsum("ik,jl->ijkl", eye, eye)
                                 + np.einsum("il,jk->ijkl", eye, eye)))  # fmt: skip


def beam(spans: list[tuple[float, float]], step: float) -> tuple[np.ndarray, list[np.ndarray]]:
    """The box beam along z, each of `spans` a part, in second-order tets about `step` across:
    its points, and each part's rows."""
    xs = np.linspace(0, WIDE, round(WIDE / step) + 1)
    ys = np.linspace(0, TALL, round(TALL / step) + 1)
    ring = ([(x, 0.0) for x in xs] + [(WIDE, y) for y in ys[1:]]
            + [(x, TALL) for x in xs[::-1][1:]] + [(0.0, y) for y in ys[::-1][1:-1]])  # fmt: skip
    flat = ring + [(x, y) for x in xs[1:-1] for y in ys[1:-1]]
    outline = shapely.Polygon(ring)
    triangles = []
    for piece in shapely.get_parts(shapely.delaunay_triangles(shapely.MultiPoint(flat))):
        if outline.contains(piece.centroid):
            corners = np.asarray(piece.exterior.coords)[:-1]
            spots = np.array(flat)
            triangles.append(sorted(
                int(np.argmin(np.linalg.norm(spots - c, axis=1))) for c in corners))
    points: list[np.ndarray] = []
    index: dict[tuple[float, ...], int] = {}

    def node(at: np.ndarray) -> int:
        key = tuple(np.round(at, 9).tolist())
        if key not in index:
            index[key] = len(points)
            points.append(np.asarray(at, dtype=float))
        return index[key]

    parts = []
    for low, high in spans:
        rows = []
        levels = np.linspace(low, high, round((high - low) / step) + 1)
        for under, over in zip(levels[:-1], levels[1:], strict=True):
            for triangle in triangles:
                bottom = [node(np.array([*flat[c], under])) for c in triangle]
                top = [node(np.array([*flat[c], over])) for c in triangle]
                for four in ((bottom[0], bottom[1], bottom[2], top[2]),
                             (bottom[0], bottom[1], top[1], top[2]),
                             (bottom[0], top[0], top[1], top[2])):
                    rows.append(list(four) + [node((points[four[i]] + points[four[j]]) / 2)
                                              for i, j in load.MIDS])  # fmt: skip
        parts.append(np.array(rows))
    return np.array(points), parts


class Along:
    """Layers along z, for the wedges' own shares (`classify.exact`)."""

    layers, low, height = 2, 0.0, 0.25
    regions: list[object] = []
    unread: set[int] = set()
    cells: list[object] = [None]

    def __init__(self, high: float) -> None:
        self.high, self.count = high, round(high / self.height)

    def cell_of(self, points: np.ndarray) -> np.ndarray:
        return np.zeros(len(points), dtype=int)

    def _readable(self, layer: int, cell: object) -> list[np.ndarray]:
        return []


def _place(node: Node, every: np.ndarray) -> np.ndarray:
    if isinstance(node, int):
        return np.asarray(every[node])
    return np.asarray(sum(w * every[k] for k, w in node))


def _mid(*nodes: Node) -> Node:
    """The middle of nodes, each existing or tied, as a sum of existing ones."""
    terms: list[tuple[int, float]] = []
    for one in nodes:
        terms += [(one, 1.0 / len(nodes))] if isinstance(one, int) else [
            (k, w / len(nodes)) for k, w in one]
    return terms


def _standing(pairs: list[list[Node]], every: np.ndarray) -> bool:
    return all(wedges.lowest_jacobian(np.array([_place(n, every) for n in w])[None])[0] > 0
               for w in pairs)  # fmt: skip


def edge_corrections(skin: wedges.Layer, every: np.ndarray) -> list[list[Node]]:
    """Each sharp convex edge segment's doubled corner, as two wedges on its section's
    parallelogram: the edge E, A's inner node, the far corner C and B's inner node, C at
    A's depth below A and B's below B, tied as a sum of the other three."""
    by_edge: dict[frozenset[int], list[int]] = {}
    for k, wn in enumerate(skin.wedges):
        outer = wn[:3].tolist()
        for i in range(3):
            by_edge.setdefault(frozenset((outer[i], outer[(i + 1) % 3])), []).append(k)
    near = math.cos(math.radians(wedges.GROUP_DEGREES))
    found: list[list[Node]] = []
    for edge, users in by_edge.items():
        if len(users) != 2:
            continue
        ka, kb = users
        na, nb = skin.normals[ka], skin.normals[kb]
        if na @ nb > near or na @ (skin.middles[kb] - skin.middles[ka]) >= 0:
            continue
        wa, wb = skin.wedges[ka], skin.wedges[kb]

        def inner(wn: np.ndarray, n: int) -> tuple[int, int]:
            pos = wn[:3].tolist().index(n)
            return int(wn[3 + pos]), int(wn[12 + pos])

        def side(wn: np.ndarray, a: int, b: int) -> tuple[int, int]:
            outer = wn[:3].tolist()
            for s, (x, y) in enumerate(((0, 1), (1, 2), (2, 0))):
                if {outer[x], outer[y]} == {a, b}:
                    return int(wn[6 + s]), int(wn[9 + s])
            raise KeyError((a, b))

        p, q = sorted(edge)
        a_p = inner(wa, p)[0]
        b_p = inner(wb, p)[0]
        span = np.array([[-na @ (every[a_p] - every[p]), -na @ (every[b_p] - every[p])],
                         [-nb @ (every[a_p] - every[p]), -nb @ (every[b_p] - every[p])]])
        alpha, beta = np.linalg.solve(span, [skin.depth[ka], skin.depth[kb]])

        def corner(e: int, a: int, b: int, alpha: float = alpha, beta: float = beta) -> Node:
            return [(e, 1 - alpha - beta), (a, alpha), (b, beta)]

        def pair(p: int, q: int, wa: np.ndarray = wa, wb: np.ndarray = wb) -> list[list[Node]]:
            (a_p, ha_p), (b_p, hb_p) = inner(wa, p), inner(wb, p)
            (a_q, ha_q), (b_q, hb_q) = inner(wa, q), inner(wb, q)
            m, a_m = side(wa, p, q)
            _, b_m = side(wb, p, q)
            c_p, c_q, c_m = corner(p, a_p, b_p), corner(q, a_q, b_q), corner(m, a_m, b_m)
            first: list[Node] = [p, a_p, c_p, q, a_q, c_q, ha_p, _mid(a_p, c_p), _mid(p, c_p),
                                 ha_q, _mid(a_q, c_q), _mid(q, c_q), m, a_m, c_m]
            second: list[Node] = [p, c_p, b_p, q, c_q, b_q, _mid(p, c_p), _mid(b_p, c_p), hb_p,
                                  _mid(q, c_q), _mid(b_q, c_q), hb_q, m, c_m, b_m]
            return [first, second]

        for ends in ((p, q), (q, p)):
            two = pair(*ends)
            if _standing(two, every):
                found += two
                break
        else:
            raise RuntimeError("an edge's correction wedge turned over either way")
    return found


def corner_corrections(skin: wedges.Layer, every: np.ndarray) -> list[list[Node]]:
    """Each three-face convex corner's tripled region, taken off once too often by its three
    edges' corrections: two wedges on the parallelepiped its three inner nodes span."""
    at: dict[int, list[tuple[int, int]]] = {}
    for k, wn in enumerate(skin.wedges):
        for pos in range(3):
            at.setdefault(int(wn[pos]), []).append((k, int(wn[3 + pos])))
    near = math.cos(math.radians(wedges.GROUP_DEGREES))
    found: list[list[Node]] = []
    for e, users in at.items():
        groups: dict[int, list[int]] = {}
        for k, inner in users:
            groups.setdefault(inner, []).append(k)
        if len(groups) != 3:
            continue
        inners = list(groups)
        way = [skin.normals[groups[g]].mean(axis=0) for g in inners]
        mid = [skin.middles[groups[g]].mean(axis=0) for g in inners]
        if not all(way[i] @ way[j] < near and way[i] @ (mid[j] - mid[i]) < 0
                   for i in range(3) for j in range(3) if i != j):
            continue
        for order in ((0, 1, 2), (1, 0, 2)):
            ia, ib, ic = (inners[o] for o in order)

            def node(i: float, j: float, k: float, ia: int = ia, ib: int = ib, ic: int = ic,
                     e: int = e) -> Node:
                terms = [(n, w) for n, w in ((e, 1 - i - j - k), (ia, i), (ib, j), (ic, k))
                         if abs(w) > 1e-12]
                return terms[0][0] if len(terms) == 1 and abs(terms[0][1] - 1) < 1e-12 else terms

            def prism(tri: tuple[tuple[float, float], ...],
                      node: Callable[..., Node] = node) -> list[Node]:
                mids = [((tri[a][0] + tri[b][0]) / 2, (tri[a][1] + tri[b][1]) / 2)
                        for a, b in ((0, 1), (1, 2), (2, 0))]
                return ([node(x, y, 0.0) for x, y in tri] + [node(x, y, 1.0) for x, y in tri]
                        + [node(x, y, 0.0) for x, y in mids] + [node(x, y, 1.0) for x, y in mids]
                        + [node(x, y, 0.5) for x, y in tri])  # fmt: skip

            two = [prism(((0, 0), (1, 0), (1, 1))), prism(((0, 0), (1, 1), (0, 1)))]
            if _standing(two, every):
                found += two
                break
    return found


def solve(points: np.ndarray, parts: list[np.ndarray], how: str) -> dict[str, Any]:
    """The beam held at z 0 and pushed along -y at its tip, its wedges `how`: mitred, by
    shares, or corrected."""
    wedges.GROUP_DEGREES = 100.0 if how == "mitred" else 30.0
    blocks: list[tuple[np.ndarray, np.ndarray]] = []
    news: list[np.ndarray] = []
    base, corrections, thinned = len(points), 0, 0
    for rows in parts:
        tets = load.element_stiffness(points[rows], CORE, NU)
        for e, nodes in enumerate(rows):
            blocks.append((np.array([[3 * n + i for i in range(3)] for n in nodes]).ravel(),
                           tets[e].reshape(30, 30)))  # fmt: skip
        faces, normals = wedges.faces_of(rows, points, load.MIDS)
        count = len(faces)
        skin = wedges.layer(points, faces, normals, np.full(count, DEPTH),
                            np.zeros(count, dtype=int), np.ones(count, dtype=bool),
                            lambda p: np.ones(len(p), dtype=bool))  # fmt: skip
        thinned += skin.thinned
        every = np.concatenate([points, skin.new])

        def number(n: int, base: int = base) -> int:
            return n if n < len(points) else n - len(points) + base

        share = np.ones(len(skin.wedges))
        if how == "shares":
            found = classify.exact(Along(float(points[:, 2].max())), points[rows[:, :4]],  # type: ignore[arg-type]
                                   skin.places[:, :6])
            share = found.wedge_share
        stiff = wedges.stiffness(skin.places,
                                 np.repeat(isotropic(SKIN - CORE)[None], len(skin.places), 0))
        for e, wn in enumerate(skin.wedges):
            blocks.append((np.array([[3 * number(int(n)) + i for i in range(3)]
                                     for n in wn]).ravel(), share[e] * stiff[e].reshape(45, 45)))
        if how == "corrected":
            signed = ([(w, -1.0) for w in edge_corrections(skin, every)]
                      + [(w, 1.0) for w in corner_corrections(skin, every)])  # fmt: skip
            for wn, sign in signed:
                where = np.array([_place(n, every) for n in wn])
                k = wedges.stiffness(where[None], sign * isotropic(SKIN - CORE)[None])[0]
                terms = [[(number(n), 1.0)] if isinstance(n, int) else
                         [(number(m), w) for m, w in n] for n in wn]
                masters = sorted({g for t in terms for g, _ in t})
                at = {g: i for i, g in enumerate(masters)}
                tie = np.zeros((45, 3 * len(masters)))
                for a, t in enumerate(terms):
                    for g, w in t:
                        for i in range(3):
                            tie[3 * a + i, 3 * at[g] + i] += w
                blocks.append((np.array([[3 * g + i for i in range(3)] for g in masters]).ravel(),
                               tie.T @ k.reshape(45, 45) @ tie))  # fmt: skip
                corrections += 1
        base += len(skin.new)
        news.append(skin.new)
    every = np.concatenate([points, *news])
    size = 3 * len(every)
    rows_of = [np.repeat(d, len(d)) for d, _ in blocks]
    cols_of = [np.tile(d, len(d)) for d, _ in blocks]
    stiffness = sp.csr_matrix((np.concatenate([k.ravel() for _, k in blocks]),
                               (np.concatenate(rows_of), np.concatenate(cols_of))),
                              shape=(size, size))  # fmt: skip
    fixed = np.zeros(size, dtype=bool)
    for h in np.flatnonzero(np.abs(every[:, 2]) < 1e-9):
        fixed[3 * h : 3 * h + 3] = True
    used = np.zeros(size, dtype=bool)
    used[np.unique(np.concatenate(rows_of))] = True
    free = np.flatnonzero(~fixed & used)
    tip = np.flatnonzero(np.abs(every[:, 2] - LONG) < 1e-9)
    force = np.zeros(size)
    force[3 * tip + 1] = -PUSH / len(tip)
    held = stiffness[free][:, free]
    moved = np.zeros(size)
    moved[free] = spl.spsolve(held.tocsc(), force[free])
    least = float(spl.eigsh(held, k=1, sigma=0, which="LM", return_eigenvectors=False)[0])
    return {"tip_mm": float(-moved[3 * tip + 1].mean()), "least": least,
            "energy": float(0.5 * moved @ (stiffness @ moved)),
            "work": float(0.5 * force @ moved), "corrections": corrections,
            "wedges_thinned": thinned}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--mesh", type=float, default=5.0)
    args = parser.parse_args(argv)
    for name, spans in (("one piece", [(0.0, LONG)]), ("halves", [(0.0, JOINT), (JOINT, LONG)])):
        points, parts = beam(spans, args.mesh)
        for how in ("mitred", "shares", "corrected"):
            got = solve(points, parts, how)
            print(f"{name:9s} {how:9s} tip {got['tip_mm']:.4f} mm, least eigenvalue "
                  f"{got['least']:.3g}, energy {got['energy']:.5g} against work "
                  f"{got['work']:.5g}, {got['corrections']} correction wedges, "
                  f"{got['wedges_thinned']} wedges thinned", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
