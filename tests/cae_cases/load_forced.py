"""`load` with one of its steps forced, in the bench's second image (mqucifer/print-shop#319).
Nothing here changes how the bench reads anything else.

`python load_forced.py MODE load ASSEMBLY ...` runs `load` as the bench does, with:

- `straight`: every mesh made with its elements' sides straight, as where gmsh can't curve
  them onto the parts' faces without turning one inside out, which a turn can bring about;
- `unfound`: the mesh's triangles on the faces where parts meet not found, as FreeCAD's own
  lookup didn't find them on a curved face of a straight-sided mesh;
- `raises`: reading the last part stopped by the error the lamp's rib met;
- `guess`: the one pass's wiring before mqucifer/print-shop#320, each element's mid-side nodes
  taken by where they lie, each side the one nearest its straight midpoint, and read as it was
  then, with no balance to hold it to; `guess-checked` the same, held to the balance;
- `misordered`: the most stressed element of the last part with no node on a joint's faces,
  with two of its mid-side nodes given the other way round, as FreeCAD's order would be were
  it wrong (mqucifer/print-shop#320); `unshared` the same, with the checks of its sides' shared
  nodes and of where they lie turned off, as for a swap they can't tell;
- `turned-away`: the curved mesh, finer where faces are close, turned away after its solve as
  if an element were inside out, so the straight one starts from the pairs it found;
- `inverted`: CalculiX's words for the first element of its input turned inside out, so the
  curved and the straight try both fail on it;
- `unplaceable`: `inverted`, with placing the element failing;
- `alone-inverted`: the same element turned inside out in a part on its own's curved try in
  the second pass, and nowhere else;
- `inverted-at:X,Y,Z[;X,Y,Z...]`: CalculiX's words for each element whose middle is nearest
  one of the places turned inside out, in every try of the whole's read, curved and straight,
  and never in a glass band's own read, with each band left out (mqucifer/print-shop#382);
- `search-fails`: the search for faces closer than the mesh's sag failing;
- `unsized`: the faces found close where gmsh's triangles cross given no local size, so gmsh
  refuses them as it did (mqucifer/print-shop#346);
- `plain`: nothing forced, `load` as the bench runs it;
- `iterative`: a part read as printed solved by the iterative solver from the start
  (mqucifer/print-shop#363);
- `wrong-rings`: each layer's core rings, as GEOS reads them from the mesh Orca slices, made
  0.1 mm smaller all round, as a wrong reading of them would be, which the band check, held
  to those same rings, can't see (mqucifer/print-shop#363's review);
- `shifted-mesh`: the part's mesh each layer's core rings are read from, as Orca slices it,
  moved `SHIFT_MM` across its layers, its regions' left where they are: its core the same in
  area, so the band check can't see it (mqucifer/print-shop#441);
- `shifted-region-rings`: only a region's cells' core rings moved `SHIFT_MM` across the
  layers, the part's own left right, so only holding a region's rings sees it (the cold
  review of mqucifer/print-shop#441);
- `mitred`: every square edge's wedges mitred, unrefined, the reference at an edge across the
  stress where the mitre stands, as at `load`'s own mesh;
- `unrefined`: no place meshed again finer, however its verdict reads (mqucifer/print-shop#363,
  the operator's (a1): a read held to its formula at every mesh, refined or not), and no region
  meshed to its width (mqucifer/print-shop#481);
- `cap:N`, or `cap:N,cells:X`: a read meshes again round N places at the most, as a part with
  more places near its limit than `REFINE_MOST` does, each reaching X cells each way where
  given (mqucifer/print-shop#481);
- `regions-only`: no place meshed again finer for a core in doubt, each region meshed to its
  width (mqucifer/print-shop#481);
- `regions-unresolved`: each region meshed as the part round it, its other refinements as they
  are, as before mqucifer/print-shop#481;
- `ccx-corrections`: a direct solve's corrections each solved by CalculiX from scratch, as
  before mqucifer/print-shop#409, not on `load`'s own factor of its stiffness;
- `stiffness`: `load`'s own K, assembled for its corrections' factor, compared with CalculiX's,
  stored by CalculiX from the same input, at each pass (mqucifer/print-shop#409);
- `indefinite-k`, `singular-k`: `load`'s own K for its corrections' factor made indefinite,
  its first equation's diagonal turned negative, or singular, its first equation's column and
  row nought, so CHOLMOD can't factorise it (mqucifer/print-shop#409's review);
- `wrong-k`: every element's stiffness in `load`'s own K, its held faces' rows too, a part in a
  hundred too stiff, as a K wrong the same way as the balance it's solved to would be: CHOLMOD
  factorises it and each correction balances, and only CalculiX's own reaction at the held
  faces tells it isn't CalculiX's (mqucifer/print-shop#409's review);
- `slow`: a second left of the read's limit, so a refined read's direct solve is projected past
  it and solved by the iterative solver instead, corrected (mqucifer/print-shop#363).

And either of these may follow MODE, for two runs read on the same meshes
(mqucifer/print-shop#348): gmsh's high-order optimisation numbers each patch of elements it
straightens by where they lie in memory, so a process laid out otherwise, as any can be, moves
a few hundred of the curved mesh's nodes by up to 2e-3 mm, and every figure after it:

- `--keep-meshes DIR`: each mesh gmsh makes, in turn, kept in DIR (in /work), with the input
  FreeCAD gave it;
- `--meshes DIR`: each mesh, in turn, the one kept in DIR in place of what gmsh makes now, and
  refused unless FreeCAD gave gmsh the same input for it.
"""

from __future__ import annotations

import importlib
import os
import shutil
import sys
from typing import Any

sys.path.insert(0, "/opt/bench")
sys.path.append("/opt/conda/lib")

import FreeCAD  # noqa: E402

# The bench as the container mounts it, `bench`, not as this repository installs it.
load: Any = importlib.import_module("bench.load")
main = importlib.import_module("bench.cli").main
FORCED = "forced by the test, which reads the curved mesh beside this"
#: How far `shifted-mesh` moves the mesh Orca slices, in mm: past `classify.RINGS_FARTHEST_MM`.
SHIFT_MM = 0.1

mode, given = sys.argv[1], sys.argv[2:]
if given[:1] in (["--keep-meshes"], ["--meshes"]):
    from femmesh.gmshtools import GmshTools

    keeping, folder, given = given[0] == "--keep-meshes", os.path.join("/work", given[1]), given[2:]
    if keeping:
        os.makedirs(folder, exist_ok=False)
    read = GmshTools.update_properties
    meshed = [0]

    def gmsh_input(path: str) -> str:
        """FreeCAD's input to gmsh but for its comments, which name the run's own folder."""
        with open(path) as given_to_gmsh:
            return "".join(line for line in given_to_gmsh if not line.startswith("//"))

    def same_meshes(self: Any) -> None:
        meshed[0] += 1
        kept = os.path.join(folder, f"{meshed[0]:02d}")
        if keeping:
            shutil.copy(self.temp_file_mesh, kept + ".unv")
            shutil.copy(self.temp_file_geo, kept + ".geo")
        else:
            if gmsh_input(self.temp_file_geo) != gmsh_input(kept + ".geo"):
                raise SystemExit(f"mesh {meshed[0]}'s gmsh input isn't the one kept in {folder}")
            shutil.copy(kept + ".unv", self.temp_file_mesh)
        read(self)

    GmshTools.update_properties = same_meshes
if mode == "plain":
    pass
elif mode == "iterative":
    # A part read as printed solved by CalculiX's iterative solver from the start, corrected to
    # the nodes' balance (mqucifer/print-shop#363).
    load.ITERATE_PRINTED = True
elif mode == "ccx-corrections":
    # A direct solve's corrections each solved by CalculiX again, as before
    # mqucifer/print-shop#409, where they're solved on `load`'s own factor of its stiffness.
    load.OWN_FACTOR = False
elif mode == "stiffness":
    # `load`'s own K, assembled for its corrections' factor, beside CalculiX's own, stored by
    # CalculiX from the first solve's input (`factor.matrix_input`, mqucifer/print-shop#409):
    # each pass says how far apart they are, as a share of K's largest entry.
    import numpy as np
    import scipy.sparse as sp

    factor = importlib.import_module("bench.factor")
    assembled: list[Any] = []
    arrays = factor.Stiffness.arrays

    def kept_arrays(self: Any) -> Any:
        assembled.append(arrays(self))
        return assembled[-1]

    factor.Stiffness.arrays = kept_arrays
    own_factor = load._Model._own_factor

    def compared(self: Any, fea: Any, path: Any) -> Any:
        own = own_factor(self, fea, path)
        if own is None or not assembled:
            with open("/work/stiffness.txt", "a") as said:
                said.write(f"stiffness: none assembled: {self.unfactored}\n")
            return own
        values, rows, starts = assembled.pop()
        n = len(starts) - 1
        mine = sp.csc_array((values, rows, starts), shape=(n, n))
        # And from the input as it's written: FreeCAD's nodes to thirteen figures, `load`'s
        # wedges' nodes and every material's constants to nine (`_wedges_written`, `_aniso`).
        index = np.full((len(self.points), 3), -1, dtype=np.int64)
        index[self.factored_at] = np.arange(n)
        kept = self.points, self.element_tensor, self.wedge_tensor
        last = max(self.fem.Nodes)
        figures = np.array([9 if node > last else 13 for node in self.row])
        written = np.vectorize(lambda v, f: float(f"{v:.{f}g}"))
        self.points = written(self.points, figures[:, None])
        if self.element_tensor is not None:
            self.element_tensor = written(self.element_tensor, 9)
        if len(self.wedge_tensor):
            self.wedge_tensor = written(self.wedge_tensor, 9)
        as_written = sp.csc_array(arrays(self._stiffness(index, mine.nnz)), shape=(n, n))
        self.points, self.element_tensor, self.wedge_tensor = kept
        job = path.with_name(f"{path.stem}_k.inp")
        job.write_text(factor.matrix_input(path.read_text()))
        said = fea.ccx_stdout
        fea.inp_file_name = str(job)
        load.ccx_one_thread(fea)
        fea.ccx_stdout = said
        nodes, axes = factor.read_dofs(job.with_suffix(".dof"))
        ours = index[[self.row[int(k)] for k in nodes], axes - 1]
        raw = np.loadtxt(job.with_suffix(".sti"), ndmin=2)
        a, b = ours[raw[:, 0].astype(int) - 1], ours[raw[:, 1].astype(int) - 1]
        theirs = sp.csc_array((raw[:, 2], (np.maximum(a, b), np.minimum(a, b))), shape=(n, n))
        apart = abs(mine - theirs).max() / abs(theirs).max()
        apart_written = abs(as_written - theirs).max() / abs(theirs).max()
        # To a file: `load` quiets what's printed as it reads.
        with open("/work/stiffness.txt", "a") as said:
            said.write(f"stiffness: {n} equations, {mine.nnz} entries and CalculiX's "
                       f"{theirs.nnz}, apart by {apart:.3e} of the largest, {apart_written:.3e} "
                       f"as written, unmapped {int((ours < 0).sum())}\n")
        for name in (".sti", ".mas", ".dof"):
            job.with_suffix(name).unlink(missing_ok=True)
        return own

    load._Model._own_factor = compared
elif mode in ("indefinite-k", "singular-k", "wrong-k"):
    # `load`'s own K made wrong as it's assembled, where its stiffness is CalculiX's own.
    assemble = load._Model._stiffness

    def made_wrong(self: Any, *given: Any) -> Any:
        stiffness = assemble(self, *given)
        if mode == "wrong-k":
            stiffness.values *= 1.01
            stiffness._checked = [(r, c, v * 1.01) for r, c, v in stiffness._checked]
        elif mode == "indefinite-k":
            # Its keys are by column, then row: the first is the first equation's diagonal.
            stiffness.values[0] = -stiffness.values[0]
        else:
            stiffness.values[stiffness.keys < stiffness.n] = 0.0
        return stiffness

    load._Model._stiffness = made_wrong
elif mode == "unrefined":
    load.refined = lambda fine, coarse, size, rest=False: []
    load.resolved = lambda assembly, cores: []
elif mode.startswith("cap:"):
    # A read meshes again round this many places at the most, where it's `REFINE_MOST`: a
    # planted part with more places near its limit than that (mqucifer/print-shop#481).
    # With `,cells:X`, each place reaches X of its cells each way, where it's `REFINE_CELLS`,
    # `HELD_ZONE` at the least: small, so a worst meshed again round can move out again.
    cap, _, cells = mode.removeprefix("cap:").partition(",cells:")
    load.REFINE_MOST = int(cap)
    if cells:
        load.REFINE_CELLS = float(cells)
elif mode == "regions-only":
    # No place meshed again finer for a core in doubt, each region meshed to its width
    # (mqucifer/print-shop#481): the regions' own resolving alone.
    load.refined = lambda fine, coarse, size, rest=False: []
elif mode == "regions-unresolved":
    # Each region meshed as the part round it, as before mqucifer/print-shop#481.
    load.resolved = lambda assembly, cores: []
elif mode == "mitred":
    # The physical reference at an edge across the stress: every square edge mitred, as the
    # wedges stand it at `load`'s own mesh, read unrefined (mqucifer/print-shop#363).
    load.refined = lambda fine, coarse, size, rest=False: []
    setattr(importlib.import_module("bench.wedges"), "GROUP_DEGREES", 100.0)  # noqa: B010
elif mode == "slow":
    load._time_left = lambda: 1.0
elif mode == "wrong-rings":
    slices: Any = importlib.import_module("bench.slices")
    import shapely

    right = slices.layer_rings

    def shrunk(*args: Any, **kwargs: Any) -> Any:
        rings = right(*args, **kwargs)
        shape = shapely.Polygon()
        for ring in rings:
            shape = shape.symmetric_difference(shapely.Polygon(ring).buffer(0))
        return slices.rings_of(shape.buffer(-0.1))

    slices.layer_rings = shrunk
elif mode == "shifted-mesh":
    slices = importlib.import_module("bench.slices")
    right = slices.layer_rings
    moved: dict[int, tuple[Any, Any]] = {}

    def shifted(mesh: Any, *args: Any, **kwargs: Any) -> Any:
        # Kept with the mesh it's moved from, so that one's id is never another's.
        if id(mesh) not in moved:
            points = mesh.points.copy()
            points[:, next(a for a in range(3) if a != mesh.axis)] += SHIFT_MM
            moved[id(mesh)] = (mesh, slices.Mesh(points, mesh.triangles, mesh.axis))
        return right(moved[id(mesh)][1], *args, **kwargs)

    slices.layer_rings = shifted
elif mode == "shifted-region-rings":
    classify: Any = importlib.import_module("bench.classify")
    import numpy as np

    sparse = classify.Layered.sparse

    def region_shifted(self: Any, layer: int, cell: Any) -> Any:
        rings = sparse(self, layer, cell)
        if rings is None or not cell.regions:
            return rings
        by = np.zeros(2)
        by[0] = SHIFT_MM
        return [ring + by for ring in rings]

    classify.Layered.sparse = region_shifted
elif mode == "straight":
    solve = load._Model.solve

    def straight_only(self: Any, doc: Any) -> None:
        if not self.straight:
            raise load._Curved(FORCED)
        solve(self, doc)

    load._Model.solve = straight_only
elif mode == "unfound":
    on_face = load._Model._on_face

    def unfound(self: Any, face: Any) -> list[Any]:
        if any(face.isSame(b) for b in self.between):
            return []
        return list(on_face(self, face))

    load._Model._on_face = unfound
elif mode == "raises":
    part_read = load._Model._part_read

    def raises(self: Any, part: Any) -> Any:
        if part.name == self.assembly.parts[-1].name:
            raise ValueError("attempt to get argmax of an empty sequence")
        return part_read(self, part)

    load._Model._part_read = raises
elif mode in ("guess", "guess-checked"):
    import numpy as np

    def guess(self: Any) -> Any:
        ids = self.fem.Volumes
        wired = np.array([[self.row[n] for n in self.fem.getElementNodes(e)] for e in ids])
        places = self.points[wired]
        between = np.stack([(places[:, i] + places[:, j]) / 2 for i, j in load.MIDS], axis=1)
        apart = np.linalg.norm(between[:, :, None, :] - places[:, None, 4:, :], axis=3)
        pick = apart.argmin(axis=2)
        return np.concatenate([wired[:, :4], np.take_along_axis(wired[:, 4:], pick, axis=1)], 1)

    load._Model._wired = guess
    if mode == "guess":
        # As the one pass read before mqucifer/print-shop#320, with no balance to hold it to.
        load._Model._balanced = lambda self, *given: None
elif mode in ("misordered", "unshared"):
    import numpy as np

    wired = load._Model._wired

    class Swapped:
        """FreeCAD's mesh, but one element's first two mid-side nodes the other way round."""

        def __init__(self, fem: Any, element: int) -> None:
            self.fem, self.element = fem, element

        def __getattr__(self, name: str) -> Any:
            return getattr(self.fem, name)

        def getElementNodes(self, element: int) -> Any:  # noqa: N802 - FreeCAD's name
            nodes = list(self.fem.getElementNodes(element))
            if element == self.element:
                nodes[4], nodes[5] = nodes[5], nodes[4]
            return tuple(nodes)

    def chosen(self: Any) -> int:
        """The element of the last part with no node on a joint's faces, so every element it
        shares a side with is of that part too, whose corners are the most stressed."""
        joined = {n for face in self.between for n in self._face_nodes(face)}
        last = self.solids[-1]

        def stressed(element: int) -> float:
            rows = [self.row[n] for n in self.fem.getElementNodes(element)[:4]]
            return float(np.abs(self.stress[rows]).max())

        return int(max(
            (
                e
                for e in self.fem.Volumes
                if not joined & set(self.fem.getElementNodes(e))
                and last.isInside(
                    FreeCAD.Vector(
                        *np.mean([self.nodes[n] for n in self.fem.getElementNodes(e)[:4]], axis=0)
                    ),
                    1e-6,
                    False,
                )
            ),
            key=stressed,
        ))

    def misordered(self: Any) -> Any:
        if self._wiring is None and not isinstance(self.fem, Swapped):
            self.fem = Swapped(self.fem, chosen(self))
        return wired(self)

    load._Model._wired = misordered
    if mode == "unshared":
        # A swap neither the sides' shared nodes nor where they lie tells: the balance must.
        load.misordered = lambda wired, points: np.zeros(len(wired), dtype=bool)
elif mode == "turned-away":
    # The curved try meshed finer where faces are close and solved, then turned away as if
    # CalculiX had found an element turned inside out (mqucifer/print-shop#346).
    solve = load._Model.solve

    def turned_away(self: Any, doc: Any) -> None:
        solve(self, doc)
        if not self.straight:
            raise load._Curved("CalculiX found an element of the curved mesh turned inside out "
                               f"({FORCED})", self.closes)  # fmt: skip

    load._Model.solve = turned_away
elif mode in ("inverted", "unplaceable", "alone-inverted"):
    # CalculiX's words for an element turned inside out, the first of its input, as on a
    # design run's table (mqucifer/print-shop#346): every try, curved and straight; the same
    # with placing it failing; or a part on its own's curved try in the second pass alone.
    import re

    ccx = load._ccx

    def inverted(fea: Any, size: float) -> None:
        ccx(fea, size)
        with open(fea.inp_file_name) as given:
            first = re.search(r"^\*ELEMENT[^\n]*\n\s*(\d+),", given.read(), re.M | re.I)
        fea.ccx_stdout += (" *ERROR in e_c3d: nonpositive jacobian\n        determinant in "
                           f"element {first.group(1) if first else 1}\n")  # fmt: skip

    if mode == "alone-inverted":
        alone = importlib.import_module("bench.load_parts")._Alone
        solve = alone.solve

        def curved_inverted(self: Any, doc: Any) -> None:
            if self.straight:
                solve(self, doc)
                return
            load._ccx = inverted
            try:
                solve(self, doc)
            finally:
                load._ccx = ccx

        alone.solve = curved_inverted
    else:
        load._ccx = inverted
    if mode == "unplaceable":

        def unplaceable(self: Any, point: Any) -> str:
            raise RuntimeError("forced by the test")

        load._Model._faces_near = unplaceable
elif mode.startswith("inverted-at:"):
    # The element nearest a place turned inside out, as a traced frame's leading's arcs turned
    # one on a design run's table (mqucifer/print-shop#382), in the whole's read alone: the
    # band's read, each band left out, solves as it is.
    import numpy as np

    places = [np.array([float(v) for v in one.split(",")])
              for one in mode.split(":", 1)[1].split(";")]  # fmt: skip
    ccx, solve = load._ccx, load._Model.solve
    solving: list[Any] = []

    def tracked(self: Any, doc: Any) -> None:
        solving.append(self)
        try:
            solve(self, doc)
        finally:
            solving.pop()

    def inverted_at(fea: Any, size: float) -> None:
        ccx(fea, size)
        if load._bands:
            return
        model = solving[-1]
        numbers = list(model.fem.Volumes)
        middles = np.array([np.mean([model.nodes[n] for n in model.fem.getElementNodes(e)[:4]],
                                    axis=0) for e in numbers])  # fmt: skip
        for at in places:
            nearest = numbers[int(np.linalg.norm(middles - at, axis=1).argmin())]
            fea.ccx_stdout += (" *ERROR in e_c3d: nonpositive jacobian\n        determinant in "
                               f"element {nearest}\n")  # fmt: skip

    load._Model.solve = tracked
    load._ccx = inverted_at
elif mode == "search-fails":
    # The search for faces closer than the mesh's sag itself failing (mqucifer/print-shop#346).
    def search_fails(*given: Any, **more: Any) -> Any:
        raise ValueError("forced by the test")

    load.close_faces.found = search_fails
elif mode == "unsized":
    # Faces that meet nowhere found close where gmsh's triangles cross, but given no local size
    # (mqucifer/print-shop#346), as where the sizes don't part them.
    load.close_faces.fields = lambda closes, size, scale=1.0: ""
else:
    raise SystemExit(f"no such mode: {mode}")
sys.exit(main(given))
