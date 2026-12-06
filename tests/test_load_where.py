"""Where a `load` read can't go on, said early and said where (mqucifer/print-shop#515,
mqucifer/print-shop#518), outside the images: a place off the surface refused before anything is
joined or meshed, the words for elements without six mid-side nodes of their own and the faces
they're nearest, gmsh's own count where it's stopped, and what drives a mesh past the memory. The
geometry itself, FreeCAD's, is read in `test_load_where_cae.py`.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from print_shop.bench import load, load_parts, load_where
from print_shop.bench.report import NoAnswer

from .test_load import wired_mesh, written

#: gmsh's words as it meshes the solid, at FreeCAD's verbosity, cut short where it's stopped.
FILLING = "\n".join([
    "Info    : Meshing 3D...",
    "Info    : 3D Meshing 1 volume with 1 connected component",
    "Info    : Tetrahedrizing 6000 nodes...",
    "Info    : Done tetrahedrizing 6008 nodes (Wall 0.0369051s, CPU 0.036417s)",
    "Info    : It. 0 - 0 nodes created - worst tet radius 9.85463 (nodes removed 0 0)",
    "Info    : It. 500 - 500 nodes created - worst tet radius 2.619 (nodes removed 0 0)",
    "Info    : It. 1000 - 1000 nodes created - worst tet radius 2.18061 (nodes removed 0 0)",
])  # fmt: skip
MADE = FILLING + "\n" + "\n".join([
    "Info    : 3D refinement terminated (18589 nodes total):",
    "Info    :  - 98582 tetrahedra created in 0.301005 sec. (327509 tets/s)",
    "Info    : Done meshing 3D (Wall 0.491058s, CPU 0.485273s)",
    "Info    : 140006 nodes 109611 elements",
])  # fmt: skip


def _args(path: str, **given: Any) -> Any:
    return types.SimpleNamespace(**{
        "assembly": path, "weight": 1.0, "at": [(1.0, 2.0, 3.0)], "over": 5.0, "lift": None,
        "toward": "-z", "mesh": None, "judge": None, **given,
    })  # fmt: skip


def _fake_freecad(monkeypatch: pytest.MonkeyPatch) -> None:
    """FreeCAD as far as a read's documents ask, outside the image."""
    params = types.SimpleNamespace(SetInt=lambda name, value: None)
    monkeypatch.setitem(sys.modules, "FreeCAD", types.SimpleNamespace(
        ParamGet=lambda path: params, newDocument=lambda name: types.SimpleNamespace(Name=name),
        closeDocument=lambda name: None,
    ))  # fmt: skip


def test_a_place_off_the_surface_is_refused_after_the_join_and_before_any_mesh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """mqucifer/print-shop#515: `--at` was held to the surface only once gmsh had meshed the
    parts, on every path, so a place a little off came back minutes later. It's held to the
    joined parts' outside as soon as they're joined and held, before any mesh; so every refusal
    that came before it, the join's and a held plane's among them, still does
    (mqucifer/print-shop#515's review)."""
    _fake_freecad(monkeypatch)
    done: list[str] = []

    def did(name: str, refuse: bool = False) -> Any:
        def one(*given: Any) -> None:
            done.append(name)
            if refuse:
                raise NoAnswer(f"{name}, forced by the test")
        return one

    model: Any = types.SimpleNamespace(
        straight=False, join=did("join"), hold=did("hold"), on_surface=did("on_surface", True),
        solve=did("solve"),
    )  # fmt: skip
    assembly: Any = types.SimpleNamespace(joints=())
    doc = types.SimpleNamespace(Name="d")
    with pytest.raises(NoAnswer, match="on_surface, forced by the test"):
        load._read_solved(assembly, model, doc, 3.0)
    assert done == ["join", "hold", "on_surface"]
    model.hold = did("hold", True)
    done.clear()
    with pytest.raises(NoAnswer, match="hold, forced by the test"):
        load._read_solved(assembly, model, doc, 3.0)
    assert done == ["join", "hold"], "a held plane's refusal still comes first"


def test_a_lifted_read_holds_no_place_to_the_surface() -> None:
    """Lifted, nothing sits on a place: nothing's asked of the joined parts."""
    model: Any = types.SimpleNamespace(args=types.SimpleNamespace(lift="a"))
    load._Model.on_surface(model)


def test_a_place_off_the_surface_says_how_far_and_the_nearest_point_on_it() -> None:
    """mqucifer/print-shop#515: the reply says how far off the place is, as before, and names
    the surface's nearest point, so a run moves the place there."""
    said = load_where.off_said((115, 10, 15), 5.0, (115, 10, 10), (0, 0, 0), (120, 20, 10))
    assert said == (
        "--at (115, 10, 15) is 5.000 mm from the assembly's surface, whose nearest point is "
        "(115, 10, 10), and which runs from (0, 0, 0) to (120, 20, 10): a weight sits on a "
        "surface"
    )


def test_gmsh_s_count_says_how_far_it_got_where_it_was_stopped() -> None:
    """mqucifer/print-shop#518: where gmsh meets the memory, the reply said only that it met
    it. Its own words say how far it got: the solid's elements where it had made them, its nodes
    as it filled it before that, nothing before it began the solid."""
    assert load_where.gmsh_reached(MADE) == "gmsh had made 98,582 elements of the solid"
    assert load_where.gmsh_reached(FILLING) == (
        "gmsh had put 7,000 nodes in the solid, and was still adding them"
    )
    assert load_where.gmsh_reached("Info    : Meshing 2D...") == ""
    assert load_where.gmsh_reached(None) == ""


def test_a_mesh_gmsh_was_stopped_in_says_how_far_it_got(monkeypatch: pytest.MonkeyPatch) -> None:
    """mqucifer/print-shop#518: gmsh stopped for memory, the whole is unread for it as before,
    with how far gmsh got by its own count."""
    monkeypatch.setattr(load, "memory_met", lambda before: 4 * 2**30)
    model: Any = types.SimpleNamespace(size=3.0, straight=False)
    mesh = types.SimpleNamespace(FemMesh=types.SimpleNamespace(VolumeCount=0))
    tools = types.SimpleNamespace(said=MADE)
    with pytest.raises(load._Unread) as met:
        load._Model._mesh_met(model, mesh, 7, tools)
    assert met.value.memory
    assert met.value.evidence.endswith(
        "as the container's own count of what it stopped for memory says; gmsh had made 98,582 "
        "elements of the solid by then"
    ), met.value.evidence


def test_a_model_past_the_memory_says_what_drove_its_mesh() -> None:
    """mqucifer/print-shop#518: every way a model's read meets the memory carries what sized
    its mesh, where it can say it (`_Model._driven_said`), in its evidence: the words that two
    passes and a glass band's bound say too."""
    model = types.SimpleNamespace(
        assembly=types.SimpleNamespace(parts=[]), _driven_said=lambda: "; what sizes it"
    )
    with pytest.raises(load._Unread) as met:
        load._model_unread(model, "it met it")
    assert met.value.evidence == "it met it; what sizes it"
    big: Any = types.SimpleNamespace(
        fem=types.SimpleNamespace(VolumeCount=500_000, NodeCount=900_000),
        shape=types.SimpleNamespace(Volume=1e5), size=3.0, _driven_said=lambda: "; what sizes it",
    )  # fmt: skip
    assert "; what sizes it" in load._Model._too_big(big, 3 * 2**30).evidence


def _found(**changed: Any) -> dict[str, Any]:
    return {"face": 12, "kind": "B-spline", "radius_mm": None, "parts": ["holder"],
            "at": [1.0, 2.0, 3.0], "elements": 7, **changed}  # fmt: skip


def test_wrong_elements_are_said_by_the_faces_nearest_them_the_most_first() -> None:
    """mqucifer/print-shop#518: a refusal for elements without six mid-side nodes of their own
    named only the part, so a run couldn't tell a fault in a round from one in the load's path.
    It names the faces nearest them, the most first: each one's part, kind, radius where it has
    one, its number and a point on it. A B-spline face says what's often meant by one; and said
    before anything is solved, the reply says so."""
    found = [_found(face=40, kind="toroidal", radius_mm=1.0, at=[5, 6, 7], elements=2), _found()]
    said = load_where.wrong_said(found, 9, 9, before=True)
    assert said.startswith(
        "; the faces nearest them: 7 nearest holder's B-spline face 12, at (1, 2, 3); 2 nearest "
        "holder's toroidal face 40 of radius 1 mm, at (5, 6, 7). A B-spline face where a round "
        "was meant is often where a solid's edges, rounded all at once, meet: "
    ), said
    assert said.endswith(". Found as soon as the mesh was made, before anything was solved")
    plain = load_where.wrong_said([_found(kind="cylindrical", radius_mm=2.75)], 900, 32, False)
    assert plain == (
        "; the faces nearest them, of 32 of the 900 spread over them: 7 nearest holder's "
        "cylindrical face 12 of radius 2.75 mm, at (1, 2, 3)"
    )
    many = [_found(face=k, kind="flat", elements=1) for k in range(1, 7)]
    assert load_where.wrong_said(many, 6, 6, False).endswith("; and 2 face(s) more")
    assert load_where.wrong_said([], 9, 9, True) == ""


def test_the_wrong_elements_placed_are_spread_over_them_the_first_among_them() -> None:
    assert load_where.spread_over(list(range(5))) == [0, 1, 2, 3, 4]
    spread = load_where.spread_over(list(range(1000)), 4)
    assert spread[0] == 0 and spread[-1] == 999 and len(spread) == 4


class _Fem:
    """FreeCAD's mesh as far as the wiring's check asks: each element's nodes by number, the
    numbers each row's plus 100, as FreeCAD's aren't rows."""

    def __init__(self, wired: np.ndarray) -> None:
        self.wired = wired
        self.Volumes = list(range(1, len(wired) + 1))

    def getElementNodes(self, element: int) -> tuple[int, ...]:  # noqa: N802 - FreeCAD's name
        return tuple(int(n) + 100 for n in self.wired[element - 1])


def _wiring_model(wired: np.ndarray, where: str = "; where, forced") -> Any:
    told: list[Any] = []

    def wrong_where(corners: Any, wrong: Any, points: Any, before: bool) -> str:
        told.append((list(wrong), before))
        return where

    model = types.SimpleNamespace(
        fem=_Fem(wired), size=3.0, straight=False, told=told,
        _parts_of=lambda corners, elements, row=None, points=None: "the part tip",
        _wrong_where=wrong_where,
    )  # fmt: skip
    return model


def test_a_mesh_s_wiring_is_checked_as_soon_as_it_s_made_and_says_where(
) -> None:  # fmt: skip
    """mqucifer/print-shop#518: the wiring's check is the mesh's alone, so it's made as soon as
    the mesh is, from FreeCAD's node numbers, its rows and points the mesh's own; the refusal is
    the one made after the solve, with where the elements are. A mesh it passes gives each
    element's rows."""
    sliver = np.array([[0.0, 0, 0], [1, 1, 0], [1, 0, 0.1], [0, 1, 0.1], [1, 1, 1]])
    points, wired = wired_mesh(sliver, [[0, 1, 2, 3], [1, 2, 3, 4]], {})
    row = {int(n) + 100: int(n) for n in range(len(points))}
    good = _wiring_model(wired)
    assert (load._Model._wiring_checked(good, row, points, before=True) == wired).all()
    assert good.told == []
    swapped = wired.copy()
    swapped[1, [5, 6]] = swapped[1, [6, 5]]
    bad = _wiring_model(swapped)
    with pytest.raises(NoAnswer) as refused:
        load._Model._wiring_checked(bad, row, points, before=True)
    assert str(refused.value).startswith(
        "the mesh's elements can't be read in FreeCAD's order: "
    ), refused.value
    assert "of the part tip haven't six mid-side nodes of their own, each on its own side, at a " \
        "mesh of at most 3 mm, so no force on a joint is read from them, and nothing is read; " \
        "where, forced" in str(refused.value)
    assert bad.told and bad.told[0][1] is True
    # Once solved, `_wired` asks the same, by the solve's own rows, and says nothing's before.
    after = _wiring_model(swapped)
    after.row, after.points, after._wiring = row, points, None
    after._wiring_checked = lambda r, p: load._Model._wiring_checked(after, r, p)
    with pytest.raises(NoAnswer):
        load._Model._wired(after)
    assert after.told[0][1] is False


class BSplineSurface:
    """A face's surface, named as FreeCAD names a B-spline's."""


class Toroid:
    MinorRadius = 1.0


def test_the_faces_nearest_wrong_elements_are_counted_and_kept_for_the_steps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """mqucifer/print-shop#518: each wrong element placed is counted against the face nearest
    it, with that face's kind, parts and the point on it nearest the first; kept for the read's
    steps. Placing them is only words: where it fails, nothing more is said."""
    faces = [types.SimpleNamespace(Surface=BSplineSurface()),
             types.SimpleNamespace(Surface=Toroid())]  # fmt: skip
    nearest = [(0, 0.1, np.array([1.0, 2, 3])), (1, 0.2, np.array([4.0, 5, 6])),
               (0, 0.3, np.array([7.0, 8, 9]))]  # fmt: skip
    monkeypatch.setattr(load_where, "faces_near", lambda middles, faces, reach: nearest)
    model: Any = types.SimpleNamespace(
        whole=types.SimpleNamespace(Faces=faces), size=3.0, _owners=lambda face: ["holder"]
    )
    corners = np.array([[0, 1, 2, 3]] * 3)
    points = np.zeros((4, 3))
    said = load._Model._wrong_where(model, corners, [0, 1, 2], points, False)
    assert said.startswith(
        "; the faces nearest them: 2 nearest holder's B-spline face 1, at (1, 2, 3); 1 nearest "
        "holder's toroidal face 2, at (4, 5, 6). A B-spline face"
    ), said
    assert model.wrong_where[0] == {"face": 1, "kind": "B-spline", "radius_mm": None,
                                    "parts": ["holder"], "at": [1.0, 2.0, 3.0], "elements": 2}

    def fails(*given: Any) -> Any:
        raise RuntimeError("forced")

    monkeypatch.setattr(load_where, "faces_near", fails)
    assert load._Model._wrong_where(model, corners, [0], points, True) == ""


def _driven(**changed: Any) -> dict[str, Any]:
    return {
        "mesh_mm": 2.664, "per_turn": 12, "faces": 41, "short_edges": 0,
        "finer": [
            {"kind": "toroidal", "radius_mm": 1.0, "mesh_mm": 0.524, "faces": 10,
             "area_mm2": 120.0, "parts": ["holder"], "at": [0.0, 1.0, 2.0]},
            {"kind": "B-spline", "radius_mm": 1.2, "mesh_mm": 0.628, "faces": 3,
             "area_mm2": 40.5, "parts": ["holder"], "at": [3.0, 4.0, 5.0]},
        ],
        **changed,
    }  # fmt: skip


def test_a_mesh_past_the_memory_says_what_sizes_it_and_the_ways_out() -> None:
    """mqucifer/print-shop#518: where a read meets the memory, the reply says what sizes its
    mesh finer than --mesh: its finest curved faces by kind, radius, the size gmsh takes there,
    area, parts and place, and its shortest edges; that this pass spreads their sizes into the
    solid, which is why the one pass meshes a part rounded all over so much finer than two
    passes' first; and the ways out: a coarser --mesh leaves them, a copy without them, said to
    be a copy, doesn't."""
    said = load_where.driven_said(_driven(), spread=True)
    assert said.startswith(
        "; what sizes the mesh finer than --mesh: 13 of the parts' 41 faces, 160 mm² in all, "
        "curved so that gmsh meshes them finer by their curvature, 12 elements a turn, whatever "
        "--mesh is, the finest first: 10 toroidal face(s) of radius 1 mm, meshed at about 0.524 "
        "mm, 120 mm², of holder, one round (0, 1, 2); 3 B-spline face(s) of radius 1.2 mm at the "
        "tightest, meshed at about 0.628 mm, 40 mm², of holder, one round (3, 4, 5). gmsh "
        "spreads each such size from the faces' edges across the faces beside them and into the "
        "solid, as this pass asks it to"
    ), said
    assert said.endswith(
        ". The ways out: --mesh sets only the largest element, so a coarser one leaves these as "
        "they are; read a copy of the part(s) without the features that carry no load, such as "
        "these rounds and small holes away from the load's path, and say it's a copy wherever "
        "its reading is used"
    )
    edged = load_where.driven_said(
        _driven(short_edges=3, shortest_edge_mm=0.05, shortest_edge_at=[9.0, 9.0, 9.0]), False
    )
    assert ", and 3 edge(s) shorter than that, the shortest 0.05 mm, at (9, 9, 9), each at " \
        "least one element long. This pass doesn't spread their sizes past their own faces" \
        in edged
    plain = load_where.driven_said(_driven(finer=[]), True)
    assert "so the mesh is its own size's: give a coarser --mesh" in plain


# What follows an early refusal of a mesh's wiring (mqucifer/print-shop#518's review)

SLIVER = np.array([[0.0, 0, 0], [1, 1, 0], [1, 0, 0.1], [0, 1, 0.1], [1, 1, 1]])


def _rigged(model: Any, wrong: bool, banded: bool = False, two_pass: bool = False,
            straight: bool = False) -> Any:
    """A model as far as `_early_wiring` asks: its mesh, one of its two elements' mid-side
    nodes swapped where `wrong`, its parts, banded or not, and where it's placed and said."""
    points, wired = wired_mesh(SLIVER, [[0, 1, 2, 3], [1, 2, 3, 4]], {})
    if wrong:
        wired = wired.copy()
        wired[1, [5, 6]] = wired[1, [6, 5]]
    model.straight, model.two_pass, model.size = straight, two_pass, 3.0
    model.closes, model.tight = [], 0
    model.assembly = types.SimpleNamespace(parts=[
        types.SimpleNamespace(name="tip", band="band.step" if banded else None)])
    model.nodes = {k + 100: point for k, point in enumerate(points)}
    model.fem = _Fem(wired)
    model._parts_of = lambda corners, elements, row=None, points=None: "the part tip"

    def where(corners: Any, wrong: Any, points: Any, before: bool) -> str:
        said = "; nearest a round, forced"
        model.wrong_count, model.wrong_where_said = len(wrong), said
        return said

    model._wrong_where = where
    return model


def _model(kind: Any = load._Model) -> Any:
    return object.__new__(kind)


def test_a_curved_mesh_wired_wrong_goes_to_the_straight_try_and_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The review's first point: a curved mesh whose folded element CalculiX found turned
    inside out went to the straight try, which read the part (mqucifer/print-shop#168). Found
    as soon as it's made, where it's checked then (two passes with no band named, here), it goes
    there still (`_Curved`), saying what it found and where; the straight mesh is read."""
    _fake_freecad(monkeypatch)
    monkeypatch.setitem(load._by_load, "now", True)
    tried: list[bool] = []

    def read_solved(assembly: Any, model: Any, doc: Any, size: float) -> dict[str, Any]:
        tried.append(model.straight)
        if not model.straight:
            _rigged(model, wrong=True, two_pass=True)
            model._early_wiring("a mesh")
        return {"read": "straight" if model.straight else "curved"}

    monkeypatch.setattr(load, "_read_solved", read_solved)
    args = _args("x.json")
    assembly: Any = types.SimpleNamespace(parts=[])
    found = load._solved(assembly, [], args, 3.0)
    assert tried == [False, True] and found["read"] == "straight"
    assert found["straight"] == (
        "gmsh's curved mesh, at most 3 mm, has 2 element(s) without six mid-side nodes of their "
        "own, each on its own side; nearest a round, forced"
    )
    assert load.curved_said(found["straight"]) == (
        "some of its elements had no six mid-side nodes of their own"
    )


def test_a_part_on_its_own_in_the_second_pass_is_never_checked_early() -> None:
    """The review's second point: a part on its own in two passes' second pass takes no force
    from its elements' wiring, so its read never checked it but where it was solved iteratively,
    and read a mesh wired wrong. It isn't checked as soon as it's made either, curved or
    straight."""
    for straight in (False, True):
        alone = _rigged(_model(load_parts._Alone), wrong=True, two_pass=True, straight=straight)
        alone._early_wiring("a mesh")


@pytest.mark.parametrize("straight", [True, False])
@pytest.mark.parametrize(
    ("by_load", "bands", "banded", "two_pass", "checked"),
    [
        # The one pass: two passes follow where its solve meets the memory or the time.
        (True, False, False, False, False),
        (True, False, True, False, False),
        # Two passes, a part banded: the band's bound follows.
        (True, False, True, True, False),
        # Two passes with no band, the band's own read, and `optimise`: nothing follows.
        (True, False, False, True, True),
        (True, True, True, False, True),
        (False, False, False, False, True),
    ],
)  # fmt: skip
def test_a_mesh_wired_wrong_is_checked_early_only_where_nothing_follows(
    monkeypatch: pytest.MonkeyPatch, by_load: bool, bands: bool, banded: bool, two_pass: bool,
    checked: bool, straight: bool,
) -> None:
    """The review's third point, and its delta review's: in the one pass, a mesh wired wrong
    whose solve met the memory or the time went on to two passes, another mesh, which may read,
    on the time it took; and in two passes, where a part names its band, to the band's bound.
    So it's checked as soon as it's made only where nothing follows its read whatever its solve
    meets, curved or straight; elsewhere it's left to the solve, and to `_wired` after it.
    Where it's checked, a straight mesh is refused, and a curved one goes to the straight try. A
    mesh wired right is never refused."""
    monkeypatch.setitem(load._by_load, "now", by_load)
    if bands:
        monkeypatch.setitem(load._bands, "tip", object())
    model = _rigged(_model(), wrong=True, banded=banded, two_pass=two_pass, straight=straight)
    if checked:
        with pytest.raises(NoAnswer) as said:
            model._early_wiring("a mesh")
        assert isinstance(said.value, load._Curved) is not straight
        assert "mid-side nodes of their own" in str(said.value)
    else:
        model._early_wiring("a mesh")
    right = _rigged(_model(), wrong=False, banded=banded, two_pass=two_pass, straight=straight)
    right._early_wiring("a mesh")


def test_a_curved_one_pass_mesh_wired_wrong_isn_t_checked_early(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The delta review: a curved mesh in the one pass, wired wrong and none of it inside out,
    went to its solve, and, where that met the memory, on to two passes. Checked early, it would
    be meshed and solved again straight first, which takes about as much, and its time is what
    two passes and a band's bound are given theirs by. So it isn't: it's left to its solve."""
    monkeypatch.setitem(load._by_load, "now", True)
    model = _rigged(_model(), wrong=True, straight=False)
    model._wrong_where = lambda *given: pytest.fail("the one pass's curved mesh was checked")
    model._early_wiring("a mesh")


def test_a_curved_mesh_whose_elements_haven_t_ten_nodes_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The delta review's nit: a curved try turned away for elements without ten nodes says
    that, not that they've no six mid-side nodes of their own."""
    model = _rigged(_model(), wrong=False, two_pass=True, straight=False)
    model.fem = types.SimpleNamespace(
        Volumes=[1, 2],
        getElementNodes=lambda e: (100, 101, 102, 103) if e == 2 else tuple(range(100, 110)),
    )
    monkeypatch.setitem(load._by_load, "now", True)
    with pytest.raises(load._Curved) as said:
        model._early_wiring("a mesh")
    assert str(said.value) == (
        "gmsh's curved mesh, at most 3 mm, has 1 element(s) without ten nodes; nearest a round, "
        "forced"
    )
    assert load.curved_said(str(said.value)) == "some of its elements hadn't ten nodes"


@pytest.mark.parametrize("straight", [True, False])
def test_the_one_pass_s_mesh_wired_wrong_still_goes_on_to_two_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, straight: bool,
) -> None:
    """The review's third point, the read whole: the one pass's mesh, curved or straight, wired
    wrong, is left to its solve, which meets the memory here, and the read goes on to two
    passes, which read it, as before."""
    monkeypatch.setitem(load._by_load, "now", True)
    passes: list[str | None] = []

    def run(args: Any, report: Any, without_bands: bool = False, two_pass: str | None = None,
            reserve: float = 0.0, tried: float = 0.0) -> None:  # fmt: skip
        passes.append(two_pass)
        if two_pass is None:
            _rigged(_model(), wrong=True, straight=straight)._early_wiring("a mesh")
            raise load._Unread("the solve met the memory, forced", memory=True)
        report.numbers["two_passes"] = {}

    monkeypatch.setattr(load, "_run", run)
    report: Any = types.SimpleNamespace(numbers={}, again=lambda: None)
    load._read(_args(written(tmp_path)), report)
    assert passes == [None, "the whole, read at once, met the container's memory"]
    assert report.numbers["two_passes"] == {"whole_met": "the solve met the memory, forced"}
