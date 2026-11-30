"""A printed part's skin as a layer of fifteen-node wedges on its faces (mqucifer/print-shop#363).

A part read as printed is a skin, its walls and its top and bottom shells, round an infill core.
Meshed fine enough at its faces for its elements to tell a wall from the core behind it, a real
part came to a million elements and past the container's memory. So the part is meshed as any
part is, at `load`'s own size, every element of it the core's, and its skin is laid over its
faces: on each of its boundary triangles, one CalculiX C3D15 wedge as deep as its skin is
there. Its outer face is the solid's own triangle, its six nodes shared, and its inner face
and middle nodes are its own, so nothing but those shared nodes ties it to the solid: no
constraint, as CalculiX's own shells are tied, each node's fibre a rigid knot, so that a wall's
shell and a top's meeting at an edge read the planted beam 15% stiffer than it is.

Where the layer lies over the solid, the solid is core and the wedge is skin: the core is
counted twice there, so each wedge is the skin's stiffness less the core's (`load`), and the
two together are the skin's. Left in, the planted beam reads 3.4% stiffer.

Each wedge's depth is its skin's, normal to its face: its walls by how far its face stands
upright to its layers, its top or bottom shells by how far it lies in their plane, whichever
is more (`depths`). Each node of the part's faces has one inner node for each face group at
it, the point its group's depths put it at: on a flat or curved face its depth in, mitred
gently, and across a sharp edge each side's straight in by its own (`inner_nodes`), where
they overlap each taking its own share (`classify.exact`). A triangle has
no wedge where the part doesn't go on behind it for its skin and the skin across from it,
with Orca's opening of the core between (`Layer.thin`): a web or a fin thinner than two walls
is all skin, read so in the solid by its layers (`classify.shares`), never counted twice;
nor where its wedge's inner nodes would leave the part (`Layer.outside`), as by a hole near a
face, or where the wedge is turned over or too sharp to read (`Layer.inverted`). The reply
counts each.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

#: The wedge's nodes in its own coordinates (ξ, η, ζ): its outer triangle's corners at ζ -1,
#: its inner's at +1, their sides' middles, and the middles between them, as CalculiX's C3D15
#: numbers them (Abaqus's order).
NODES = (
    (0.0, 0.0, -1.0), (1.0, 0.0, -1.0), (0.0, 1.0, -1.0),
    (0.0, 0.0, 1.0), (1.0, 0.0, 1.0), (0.0, 1.0, 1.0),
    (0.5, 0.0, -1.0), (0.5, 0.5, -1.0), (0.0, 0.5, -1.0),
    (0.5, 0.0, 1.0), (0.5, 0.5, 1.0), (0.0, 0.5, 1.0),
    (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0),
)
#: CalculiX's nine integration points of a C3D15 (`gauss3d8` in its `gauss.f`): its triangle's
#: three at a sixth and two thirds, by Gauss's three through its depth, and their weights.
_ROOT = math.sqrt(0.6)
POINTS = tuple((a, b, c) for c in (-_ROOT, 0.0, _ROOT)
               for a, b in ((1 / 6, 1 / 6), (2 / 3, 1 / 6), (1 / 6, 2 / 3)))
WEIGHTS = tuple(w / 6 for w in (5 / 9, 8 / 9, 5 / 9) for _ in range(3))
#: Its edges, by its node numbers: each side's middle node between its two corners.
_SIDES = ((0, 1, 6), (1, 2, 7), (2, 0, 8), (3, 4, 9), (4, 5, 10), (5, 3, 11))


def shape(point: tuple[float, ...]) -> tuple[np.ndarray, np.ndarray]:
    """The wedge's 15 shape functions at `point`, and their slopes along ξ, η and ζ."""
    xi, eta, zeta = point
    share = (1 - xi - eta, xi, eta)
    # Each share's slope along ξ and η.
    turns = ((-1.0, -1.0), (1.0, 0.0), (0.0, 1.0))
    values, by_share, by_zeta = np.zeros(15), np.zeros((15, 3)), np.zeros(15)
    for i in range(3):
        for node, level in ((i, -1.0), (i + 3, 1.0)):
            a = share[i]
            values[node] = 0.5 * a * (2 * a - 1) * (1 + zeta * level) - 0.5 * a * (1 - zeta**2)
            by_share[node, i] = 0.5 * (4 * a - 1) * (1 + zeta * level) - 0.5 * (1 - zeta**2)
            by_zeta[node] = 0.5 * a * (2 * a - 1) * level + a * zeta
        values[12 + i] = share[i] * (1 - zeta**2)
        by_share[12 + i, i] = 1 - zeta**2
        by_zeta[12 + i] = -2 * share[i] * zeta
    for first, second, node in _SIDES:
        i, j = first % 3, second % 3
        level = -1.0 if node < 9 else 1.0
        values[node] = 2 * share[i] * share[j] * (1 + zeta * level)
        by_share[node, i] = 2 * share[j] * (1 + zeta * level)
        by_share[node, j] = 2 * share[i] * (1 + zeta * level)
        by_zeta[node] = 2 * share[i] * share[j] * level
    slopes = np.zeros((15, 3))
    for i in range(3):
        slopes[:, 0] += by_share[:, i] * turns[i][0]
        slopes[:, 1] += by_share[:, i] * turns[i][1]
    slopes[:, 2] = by_zeta
    return values, slopes


def _in_space(places: np.ndarray, point: tuple[float, ...]
              ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Each wedge's shape functions' slopes in space at `point`, `[wedge, node, axis]`, its
    Jacobian's determinant there, and where the point is."""
    values, slopes = shape(point)
    mapped = np.einsum("ak,nai->nik", slopes, places)
    det = np.linalg.det(mapped)
    safe = np.where(np.abs(det)[:, None, None] > 0, mapped, np.eye(3))
    in_space = np.einsum("nki,ak->nai", np.linalg.inv(safe), slopes)
    return in_space, det, np.einsum("a,nai->ni", values, places)


def strains(places: np.ndarray, moved: np.ndarray,
            points: tuple[tuple[float, ...], ...] = POINTS + NODES
            ) -> tuple[np.ndarray, np.ndarray]:
    """Each wedge's own strain at `points`, its integration points and its nodes unless given,
    from its 15 nodes' movement: `[wedge, point, 3, 3]`, and where each point is."""
    strain = np.zeros((len(places), len(points), 3, 3))
    at = np.zeros((len(places), len(points), 3))
    for k, point in enumerate(points):
        in_space, _, at[:, k] = _in_space(places, point)
        grown = np.einsum("nai,naj->nij", moved, in_space)
        strain[:, k] = (grown + grown.transpose(0, 2, 1)) / 2
    return strain, at


def stiffness(places: np.ndarray, tensor: np.ndarray) -> np.ndarray:
    """Each wedge's stiffness matrix, `[wedge, node, axis, node, axis]`, in N/mm, by CalculiX's
    own nine points: for nodes a, b along i, k, the sum of g_aj C_ijkl g_bl over them, each
    weighted by its share of the wedge's volume. `tensor` is each wedge's C_ijkl."""
    found = np.zeros((len(places), 15, 3, 15, 3))
    for point, weight in zip(POINTS, WEIGHTS, strict=True):
        in_space, det, _ = _in_space(places, point)
        # Two operands at a time: einsum's own loop over all seven indices at once was most
        # of a tile's wedges' time.
        held = np.einsum("nijkl,nbl->nijkb", tensor, in_space)
        found += (weight * det)[:, None, None, None, None] * np.einsum(
            "naj,nijkb->naibk", in_space, held)
    return found


def forces(places: np.ndarray, moved: np.ndarray, tensor: np.ndarray) -> np.ndarray:
    """The force each wedge puts on each of its nodes, `[wedge, node, axis]`, in N: its stress
    at each of CalculiX's nine points against its shape's slopes, weighted as its stiffness."""
    found = np.zeros((len(places), 15, 3))
    for point, weight in zip(POINTS, WEIGHTS, strict=True):
        in_space, det, _ = _in_space(places, point)
        grown = np.einsum("nai,naj->nij", moved, in_space)
        strain = (grown + grown.transpose(0, 2, 1)) / 2
        stress = np.einsum("nijkl,nkl->nij", tensor, strain)
        found += np.einsum("n,nij,naj->nai", weight * det, stress, in_space)
    return found


def lowest_jacobian(places: np.ndarray) -> np.ndarray:
    """Each wedge's least Jacobian determinant over its integration points and its corners: at
    or under none, it's turned inside out."""
    least = np.full(len(places), np.inf)
    for point in POINTS + NODES[:6]:
        _, det, _ = _in_space(places, point)
        least = np.minimum(least, det)
    return least


# The layer


#: How far behind a triangle the part must go on for it to have a wedge, as a share of its
#: skin's depth, with Orca's opening of the core besides: its own skin and the skin of the face
#: across from it (`load._Model._skin_layer`).
BEHIND = 2.0
#: The most a mitred inner node may lie from its own, as a share of its faces' deepest skin:
#: past it, two faces meet too sharply for one wedge's depth to stand for the skin there.
SHARPEST = 3.0
#: How many times wedges are dropped and their inner nodes found again, before what's left is
#: taken as it is.
ROUNDS = 4
#: How much further out than its own face's node, as the mesh put it, an inner node may be,
#: in mm (`layer`): `classify.HOLDS_MM`'s, the mesh Orca slices off the B-rep by its chord.
REACH_MM = 0.005


@dataclass
class Layer:
    """A printed part's skin as wedges (`layer`): each wedge's 15 nodes, as rows of the mesh's
    points or, past them, of `new`, the inner and middle nodes it adds; each one's cell and
    depth; each kept triangle's middle, unit normal out of the part, depth and reach, for
    which of the solid's points it covers (`covered`); and how many of the part's boundary
    triangles have no wedge, and why."""

    wedges: np.ndarray
    new: np.ndarray
    places: np.ndarray
    cells: np.ndarray
    depth: np.ndarray
    middles: np.ndarray
    normals: np.ndarray
    reach: np.ndarray
    triangles: int = 0
    held: int = 0
    thinned: int = 0
    thin: int = 0
    outside: int = 0
    inverted: int = 0
    said: list[str] = field(default_factory=list)
    #: Each wedge's own share of its volume, where another overlaps it (`classify.exact`).
    share: np.ndarray | None = None


def _kept(wired: np.ndarray) -> list[tuple[int, int]]:
    """Each boundary face of `wired`'s elements, as its element and the corner it leaves out,
    in the order `faces_of` gives them."""
    seen: dict[tuple[int, ...], tuple[int, int]] = {}
    for e, nodes in enumerate(wired[:, :4].tolist()):
        for skip in range(4):
            face = tuple(sorted(nodes[:skip] + nodes[skip + 1 :]))
            seen[face] = (-1, -1) if face in seen else (e, skip)
    return [(e, skip) for e, skip in seen.values() if e >= 0]


def face_elements(wired: np.ndarray) -> np.ndarray:
    """Each boundary triangle's element, in `faces_of`'s order: the one it's a face of, whose
    cell its wedge takes off, as the solid under it has (mqucifer/print-shop#363's review)."""
    return np.array([e for e, _ in _kept(wired)], dtype=int)


def faces_of(wired: np.ndarray, points: np.ndarray, mids: tuple[tuple[int, int], ...]
             ) -> tuple[np.ndarray, np.ndarray]:
    """A part's boundary triangles from its ten-node elements, `wired` as rows of `points` with
    their mid-side nodes in `mids`' order: each face no other of its elements shares, as six
    rows, corners first then each side's middle, turned so its normal points out of the part,
    and that normal."""
    side = {frozenset(pair): 4 + k for k, pair in enumerate(mids)}
    kept = _kept(wired)
    rows = np.zeros((len(kept), 6), dtype=int)
    for k, (e, skip) in enumerate(kept):
        a, b, c = (i for i in range(4) if i != skip)
        corners = wired[e, [a, b, c]]
        middles = [wired[e, side[frozenset(p)]] for p in ((a, b), (b, c), (c, a))]
        normal = np.cross(points[corners[1]] - points[corners[0]],
                          points[corners[2]] - points[corners[0]])  # fmt: skip
        if normal @ (points[corners].mean(axis=0) - points[wired[e, skip]]) < 0:
            corners = corners[[0, 2, 1]]
            middles = [middles[2], middles[1], middles[0]]
        rows[k] = [*corners, *middles]
    first, second, third = (points[rows[:, i]] for i in range(3))
    normal = np.cross(second - first, third - first)
    return rows, normal / np.linalg.norm(normal, axis=1)[:, None]


def depths(normals_own: np.ndarray, layers: int, up: float, walls: np.ndarray,
           top: np.ndarray, bottom: np.ndarray) -> np.ndarray:
    """Each face's skin's depth normal to it: its walls, a bead's spacing each, by how far it
    stands upright to its layers, and its top shells where it looks `up` or its bottom shells
    where it looks the other way, by how far it lies in their plane, whichever is deeper."""
    along = normals_own[:, layers] * up
    upright = np.sqrt(np.clip(1 - along**2, 0, 1))
    shells = np.where(along > 0, top, bottom)
    return np.asarray(np.maximum(walls * upright, shells * np.abs(along)))


#: How far apart two triangles' normals at a node may be, in degrees, for their wedges to share
#: its inner node, mitred, as one face (`inner_nodes`): `classify.EDGE_DEGREES`, faces meeting
#: within it as one, as the blends take them.
GROUP_DEGREES = 30.0

#: An inner node's key: its face node's row and the face group at it, the least of its
#: triangles' indices.
Key = tuple[int, int]


#: How near opposite two groups' normals at a node may be, as 1 + their dot, and still be an
#: edge (`inner_nodes`): nearer, they're two parts' faces back to back, as at a joint.
BACK_TO_BACK = 1e-6
#: How far behind this face's plane, as a share of its skin's depth, the other face's middle
#: must lie for their edge to be convex (`inner_nodes`).
BEHIND_SHARE = 1e-3


def _unit(vector: np.ndarray) -> np.ndarray:
    """`vector` of length one."""
    return np.asarray(vector / max(float(np.linalg.norm(vector)), 1e-12))


def _root(group: dict[int, int], t: int) -> int:
    """`t`'s group's root, its path halved on the way."""
    while group[t] != t:
        group[t] = group[group[t]]
        t = group[t]
    return t


def inner_nodes(points: np.ndarray, rows: np.ndarray, normals: np.ndarray, depth: np.ndarray,
                planes: np.ndarray | None = None,
                ) -> tuple[dict[Key, np.ndarray], set[Key], list[list[Key]]]:
    """Each face node's inner nodes, one for each face group at it: its triangles there whose
    normals are within `GROUP_DEGREES` of a neighbour's in the fan round it, a flat face or a
    curved one, joined. Each the point whose depth below each of its group's triangles' planes
    is that triangle's skin's, by least squares: on a face of one plane its depth straight in,
    on a curved face mitred gently. Not mitred across a sharp convex edge (mqucifer/print-shop#363,
    the operator's (a1)): each side's wedges go straight in by their own depth, as a mitre
    shifted an inner node across each face toward its triangle by about its skin's depth,
    turning over every wedge on a triangle not twice that across, and a fine mesh read the
    planted beam 11% soft; where they overlap each takes its own share (`classify.exact`).
    Mitred across a concave one, where the mitre shifts each inner node away from its own
    triangle and turns none over, so the skin runs on round the inside corner. `planes`,
    triangles with no wedge, a held face's at no depth, join every group at their nodes, so a
    wall leaning onto a held face keeps its inner nodes on that face's plane. Its keys too
    sharp to read so
    (`SHARPEST`); and each triangle's six nodes' keys."""
    fixed = np.zeros(len(rows), dtype=bool) if planes is None else np.asarray(planes, bool)
    at: dict[int, list[int]] = {}
    for t, row in enumerate(rows.tolist()):
        for n in row:
            at.setdefault(n, []).append(t)
    near = math.cos(math.radians(GROUP_DEGREES))
    inner: dict[Key, np.ndarray] = {}
    sharp: set[Key] = set()
    keys: list[list[Key]] = [[(-1, -1)] * rows.shape[1] for _ in range(len(rows))]
    sets = [set(r) for r in rows.tolist()]
    for n, ts in at.items():
        own = [t for t in ts if not fixed[t]]
        held = [t for t in ts if fixed[t]]
        # The fan's triangles joined where they share a side through `n` and lie within
        # `GROUP_DEGREES` of each other.
        group = {t: t for t in own}
        for i, a in enumerate(own):
            for b in own[i + 1 :]:
                if len(sets[a] & sets[b]) >= 2 and normals[a] @ normals[b] >= near:
                    group[_root(group, a)] = _root(group, b)
        members: dict[int, list[int]] = {}
        for t in own:
            members.setdefault(_root(group, t), []).append(t)
        groups = list(members.values())
        middle = [points[rows[of, :3]].mean(axis=(0, 1)) for of in groups]
        way = [normals[of].mean(axis=0) for of in groups]
        # Mitred across a concave edge: there a mitre shifts each inner node away from its own
        # triangle, so no wedge turns over, and the skin runs on round the inside corner as
        # Orca prints it. Straight in, the two faces' wedges met at the edge's line alone,
        # their corner a gap the solid's blends read in series across the edge, and a step or
        # a notch across a bent bar read 14% to 19% soft (mqucifer/print-shop#363).
        if len(groups) > 1:
            joined = {g: g for g in range(len(groups))}
            for g in range(len(groups)):
                for h in range(g + 1, len(groups)):
                    facing = _unit(way[g]) @ _unit(way[h])
                    if facing > -1 + BACK_TO_BACK and (
                            _unit(way[g]) @ (middle[h] - middle[g]) > BEHIND_SHARE
                            * float(depth[groups[g]].max())):
                        joined[_root(joined, g)] = _root(joined, h)
            merged: dict[int, list[int]] = {}
            for g in range(len(groups)):
                merged.setdefault(_root(joined, g), []).extend(groups[g])
            if len(merged) < len(groups):
                groups = list(merged.values())
                middle = [points[rows[of, :3]].mean(axis=(0, 1)) for of in groups]
                way = [normals[of].mean(axis=0) for of in groups]
        for g, of in enumerate(groups):
            key = (n, min(of))
            # At a convex acute edge, straight in would leave the part through the other
            # face: its planes join this group's at no depth, so its inner node stops on them.
            # Not two parts' faces back to back, as a joint's: their normals opposite, each
            # half's skin its own, on its own side; and only an edge the other face clearly
            # lies behind this one's plane at, not one its middle's on by rounding.
            reach = float(depth[of].max())
            acute = [t for h, other in enumerate(groups) if h != g
                     and -1 + BACK_TO_BACK < _unit(way[g]) @ _unit(way[h]) < -1e-9
                     and _unit(way[g]) @ (middle[h] - middle[g]) < -BEHIND_SHARE * reach
                     for t in other]
            planes_of = of + held + acute
            offset, *_ = np.linalg.lstsq(
                normals[planes_of],
                -np.concatenate([depth[of], np.zeros(len(held) + len(acute))]), rcond=1e-3)
            if np.linalg.norm(offset) > SHARPEST * float(depth[of].max()):
                sharp.add(key)
            inner[key] = points[n] + offset
            for t in of:
                keys[t][rows[t].tolist().index(n)] = key
    return inner, sharp, keys


def layer(points: np.ndarray, rows: np.ndarray, normals: np.ndarray, depth: np.ndarray,
          cells: np.ndarray, over_core: np.ndarray,
          inside: Callable[[np.ndarray], np.ndarray],
          planes: np.ndarray | None = None,
          apart: Callable[[np.ndarray], np.ndarray] | None = None) -> Layer:
    """The part's skin as wedges on its boundary triangles `rows` (`faces_of`), each as deep
    as `depth`, none where its skin isn't `over_core`. Where a wedge would be turned over, as a
    face narrower than its neighbour's skin is by the mitre, or an inner node would leave the
    part (`inside`, of points in the assembly's axes, where its own face's node is in it) or
    lie too far off (`SHARPEST`), its
    nodes' inner offsets are halved, `ROUNDS` times at most (`Layer.thinned`), the rest of its
    skin left to the solid's layers; and where that doesn't stand it, it's dropped and the rest
    found again. `planes`, triangles with no wedge, a held face's, still mitre their neighbours'
    inner nodes at no depth, so a wall leaning onto a held face keeps its nodes on that face's
    plane, not past it, out of the part. `apart`, how far points are out of the part, lets a
    node the mesh itself puts out, a side's middle on a straight-sided mesh's chord off a
    concave face, have its inner node out by as much as it is, and `REACH_MM` more, never
    further; without it, every inner node is held to be in."""
    keep = over_core.copy()
    fixed = np.zeros(len(rows), dtype=bool) if planes is None else planes & ~over_core
    outside = inverted = 0
    built: Layer | None = None
    for _ in range(ROUNDS):
        mine = np.flatnonzero(keep)
        held_rows = np.flatnonzero(fixed)
        both = np.concatenate([mine, held_rows])
        is_held = np.concatenate([np.zeros(len(mine), dtype=bool),
                                  np.ones(len(held_rows), dtype=bool)])
        offset_of, sharp, keyed = inner_nodes(
            points, rows[both], normals[both],
            np.concatenate([depth[mine], np.zeros(len(held_rows))]), planes=is_held)
        keys_of = keyed[: len(mine)]
        used = {key for row in keys_of for key in row}
        offset_of = {key: v for key, v in offset_of.items() if key in used}
        sharp &= used
        order = sorted(offset_of)
        where = {key: k for k, key in enumerate(order)}
        offsets = np.array([offset_of[key] - points[key[0]] for key in order]).reshape(-1, 3)
        scale = np.ones(len(order))
        for key in sharp:
            scale[where[key]] = 0.5
        corners = sorted({key for row in keys_of for key in row[:3]})
        middle_of = {key: k for k, key in enumerate(corners)}
        base = len(points)
        wedges = np.zeros((len(mine), 15), dtype=int)
        for k, t in enumerate(mine):
            row, kr = rows[t], keys_of[k]
            # Its outer face turned so its normal points in, to its inner face.
            o = [row[0], row[2], row[1], row[5], row[4], row[3]]
            ko = [kr[0], kr[2], kr[1], kr[5], kr[4], kr[3]]
            wedges[k] = (o[:3] + [base + where[key] for key in ko[:3]] + o[3:]
                         + [base + where[key] for key in ko[3:]]
                         + [base + len(order) + middle_of[key] for key in ko[:3]])
        nodes_of = [[where[key] for key in kr] for kr in keys_of]
        surface = np.array([points[key[0]] for key in order]).reshape(-1, 3)
        halves = np.array([points[key[0]] for key in corners]).reshape(-1, 3)
        half_of = np.array([where[key] for key in corners], dtype=int)
        # Each inner side's middle, and the corners it's between.
        sides = {}
        for kr in keys_of:
            for m, (a, b) in zip(kr[3:], ((kr[0], kr[1]), (kr[1], kr[2]), (kr[2], kr[0])),
                                 strict=True):
                sides[where[m]] = (where[a], where[b])
        side_at = np.array(sorted(sides), dtype=int)
        side_ends = np.array([sides[m] for m in side_at], dtype=int).reshape(-1, 2)
        # A node the mesh itself puts out of the part, a side's middle on a straight-sided
        # mesh, on its chord, off a concave face, isn't held to be in: its inner node, halved
        # toward it, would leave the part as the solid's own node does, by the chord's sag.
        judged = (inside(surface) if len(surface) else np.zeros(0, dtype=bool))
        if apart is None:
            judged[:] = True
        allowed = np.zeros(len(surface))
        if (~judged).any() and apart is not None:
            allowed[~judged] = apart(surface[~judged]) + REACH_MM
        for _ in range(ROUNDS + 1):
            inner_at = surface + scale[:, None] * offsets
            if len(side_at):
                # A side's middle by its own offset, at its corners' mean scale: a curved face's
                # skin as deep at its middle as at its corners, and a shallower wedge's even.
                mean = (scale[side_ends[:, 0]] + scale[side_ends[:, 1]]) / 2
                inner_at[side_at] = surface[side_at] + mean[:, None] * offsets[side_at]
            new = np.concatenate([inner_at, (halves + inner_at[half_of]) / 2])
            every = np.concatenate([points, new])
            least = lowest_jacobian(every[wedges]) if len(wedges) else np.zeros(0)
            out = ~inside(inner_at) if len(inner_at) else np.zeros(0, dtype=bool)
            if (~judged).any() and apart is not None:
                # A node the mesh puts out: its inner node out by no more than it is.
                loose = np.flatnonzero(~judged & out)
                out[loose] = apart(inner_at[loose]) > allowed[loose]
            leaves = np.array([out[ns].any() for ns in nodes_of], dtype=bool)
            turned = least <= 0
            bad = leaves | turned
            if not bad.any():
                break
            for turned_at in np.flatnonzero(bad):
                scale[nodes_of[turned_at]] *= 0.5
        built = Layer(wedges, new, every[wedges] if len(wedges) else np.zeros((0, 15, 3)),
                      cells[mine], depth[mine], every[rows[mine, :3]].mean(axis=1),
                      normals[mine], np.zeros(len(mine)))
        built.thinned = int(np.array([(scale[ns] < 1).any() for ns in nodes_of],
                                     dtype=bool).sum()) if len(mine) else 0  # fmt: skip
        if not bad.any():
            break
        outside += int((leaves & ~turned).sum())
        inverted += int(turned.sum())
        keep[mine[bad]] = False
    assert built is not None
    if bad.any():
        # Its last round's that still don't stand: left out, and counted.
        good = ~bad
        outside += int((leaves & ~turned).sum())
        inverted += int(turned.sum())
        built.wedges, built.places = built.wedges[good], built.places[good]
        built.cells, built.depth = built.cells[good], built.depth[good]
        built.middles, built.normals = built.middles[good], built.normals[good]
        built.reach = built.reach[good]
    built.triangles = len(rows)
    built.thin = int((~over_core).sum())
    built.outside, built.inverted = outside, inverted
    return built


#: Each wedge's straight-sided prism as three tetrahedra, by its corner nodes: what it covers.
_PRISM = ((0, 1, 2, 3), (1, 2, 3, 4), (2, 3, 4, 5))


def volumes(places: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Each wedge's volume, by CalculiX's nine points, and its middle."""
    if not len(places):
        return np.zeros(0), np.zeros((0, 3))
    volume = np.zeros(len(places))
    for point, weight in zip(POINTS, WEIGHTS, strict=True):
        volume += weight * _in_space(places, point)[1]
    return volume, places.mean(axis=1)


def within(queries: np.ndarray, tets: np.ndarray) -> np.ndarray:
    """Which of `queries`, `[n, 3]`, lie in any of `tets`, `[shape, tetrahedron, 4, 3]`: each
    shape's straight-sided tetrahedra, each query tried against the shapes whose boxes reach
    the voxel it's in, the voxels about two shapes across."""
    hit = np.zeros(len(queries), dtype=bool)
    if not len(tets) or not len(queries):
        return hit
    edges = (tets[:, :, 1:] - tets[:, :, :1]).transpose(0, 1, 3, 2)
    singular = np.abs(np.linalg.det(edges)) < 1e-12
    inverse = np.linalg.inv(np.where(singular[..., None, None], np.eye(3), edges))
    flat = tets.reshape(len(tets), -1, 3)
    low, high = flat.min(axis=1), flat.max(axis=1)
    size = max(2 * float(np.median((high - low).max(axis=1))), 1e-6)
    origin = low.min(axis=0)
    shape = np.floor((high.max(axis=0) - origin) / size).astype(int) + 1
    first = np.floor((low - origin) / size).astype(int)
    last = np.floor((high - origin) / size).astype(int)
    pairs = []
    for w in range(len(tets)):
        span = [np.arange(first[w, a], last[w, a] + 1) for a in range(3)]
        cells = np.stack(np.meshgrid(*span, indexing="ij"), axis=-1).reshape(-1, 3)
        pairs.append(np.column_stack([np.ravel_multi_index(cells.T, shape),
                                      np.full(len(cells), w)]))  # fmt: skip
    pair = np.concatenate(pairs)
    pair = pair[np.argsort(pair[:, 0], kind="stable")]
    voxels, starts, counts = np.unique(pair[:, 0], return_index=True, return_counts=True)
    shapes = pair[:, 1]
    # Each query against the shapes of its own voxel alone, pair by pair: a table as wide as the
    # fullest voxel tried every query against as many, most of them padding
    # (mqucifer/print-shop#409). Each pair's share is the same arithmetic as it was.
    step = max(1, 2_000_000 // max(1, int(counts.mean() + 1) * tets.shape[1] * 9))
    for start in range(0, len(queries), step):
        some = queries[start : start + step]
        at = np.floor((some - origin) / size).astype(int)
        in_box = np.all((at >= 0) & (at < shape), axis=1)
        key = np.ravel_multi_index(np.clip(at, 0, shape - 1).T, shape)
        where = np.minimum(np.searchsorted(voxels, key), len(voxels) - 1)
        known = in_box & (voxels[where] == key)
        if not known.any():
            continue
        rows = np.flatnonzero(known)
        many = counts[where[rows]]
        query = np.repeat(rows, many)
        nth = np.arange(len(query)) - np.repeat(np.cumsum(many) - many, many)
        near = shapes[np.repeat(starts[where[rows]], many) + nth]
        towards = some[query][:, None, :] - tets[near][:, :, 0]
        share = np.einsum("mtij,mtj->mti", inverse[near], towards)
        inside = ((share >= -1e-9).all(axis=2) & (share.sum(axis=2) <= 1 + 1e-9)
                  & ~singular[near])  # fmt: skip
        found = np.zeros(len(some), dtype=bool)
        np.logical_or.at(found, query, inside.any(axis=1))
        hit[start + rows] = found[rows]
    return hit


def covered(points: np.ndarray, skin: Layer) -> np.ndarray:
    """Which of elements' `points`, `[element, point, 3]`, lie in a wedge of `skin`: in one of
    its straight-sided prism's three tetrahedra (`within`), its outer face moved out past any
    bulge of a curved face."""
    if not len(skin.middles) or not len(points):
        return np.zeros(points.shape[:2], dtype=bool)
    corners = skin.places[:, :6].copy()
    # Its outer corners moved out by its depth: a curved face bulges past its chord, and the
    # skin between is the wedge's too. Nothing of the part lies out past its own face.
    corners[:, :3] += (skin.depth[:, None] * skin.normals)[:, None, :]
    tets = np.stack([corners[:, list(t)] for t in _PRISM], axis=1)
    return within(points.reshape(-1, 3), tets).reshape(points.shape[:2])
