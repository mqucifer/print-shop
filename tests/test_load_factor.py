"""`load`'s own factor of the stiffness, for a direct solve's corrections
(`bench/factor.py`, mqucifer/print-shop#409): the inputs it gives CalculiX and the checks it
holds them to, without CalculiX. The factor itself, and a read as printed through it, are
`test_load_printed_cae.py`'s."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from print_shop.bench import factor

#: A CalculiX input as `load` writes one for a part read as printed: FreeCAD's material, a
#: core's own, a wedge set's, the held face, the loads and the outputs.
INPUT = """*Node, NSET=Nall
1, 0, 0, 0
2, 1, 0, 0
*MATERIAL, NAME=Material
*ELASTIC
1500, 0.36
*EXPANSION, ZERO=0
1e-05
*ELSET,ELSET=CORE0
1
*MATERIAL, NAME=CORE0
*ELASTIC, TYPE=ANISO
1, 2, 3, 4, 5, 6, 7, 8
9, 10, 11, 12, 13, 14, 15, 16
17, 18, 19, 20, 21
*MATERIAL, NAME=WEDGE0_0
** a comment inside it
*ELASTIC, TYPE=ANISO
1, 2, 3, 4, 5, 6, 7, 8
*DENSITY
2e-09
*SOLID SECTION, ELSET=SKINS, MATERIAL=Material
*STEP, INC=2000
*STATIC

** Fixed
*BOUNDARY
Fixed,1
Fixed,2

Fixed,3
*CLOAD
2,3,-9.80665
*BOUNDARY
2,1,1
*NODE PRINT, NSET=HELDALL, TOTALS=YES
RF
*NODE PRINT, NSET=Nall
U
*NODE FILE
U
*EL FILE
S, E
*END STEP
"""

#: CalculiX's words of the first solve's stiffness, as it said them.
SAID = """ Determining the structure of the matrix:
 Using up to 1 cpu(s) for setting up the structure of the matrix.
 number of equations
 110259
 number of nonzero lower triangular matrix elements
 5084271
"""


def test_the_stiffness_is_stored_from_the_same_mesh_materials_and_held_faces() -> None:
    """The step that stores the stiffness keeps every *BOUNDARY of the first solve's step,
    FreeCAD's held faces and a pin alike, and nothing else of it: no load, no output. Every
    material is given a density where it has none, as `*FREQUENCY` needs; one that has its own
    keeps it, and nothing else of the model changes."""
    stored = factor.matrix_input(INPUT)
    head, _, step = stored.partition("*STEP\n")
    assert step == (
        "*FREQUENCY, SOLVER=MATRIXSTORAGE\n*BOUNDARY\nFixed,1\nFixed,2\n\nFixed,3\n"
        "*BOUNDARY\n2,1,1\n*END STEP\n"
    )
    assert head.count("*DENSITY") == 3
    assert "*MATERIAL, NAME=Material\n*DENSITY\n1e-09\n*ELASTIC\n" in head
    assert "*MATERIAL, NAME=CORE0\n*DENSITY\n1e-09\n*ELASTIC, TYPE=ANISO\n" in head
    assert "*MATERIAL, NAME=WEDGE0_0\n** a comment" in head and "2e-09" in head
    assert head.replace("*DENSITY\n1e-09\n", "") == INPUT[: INPUT.index("*STEP")]


def test_a_step_with_nothing_held_or_no_step_is_left_to_calculix() -> None:
    with pytest.raises(factor.Unused, match="holds nothing"):
        factor.matrix_input(INPUT.replace("*BOUNDARY", "*CLOAD"))
    with pytest.raises(factor.Unused, match="no step"):
        factor.matrix_input(INPUT.replace("*END STEP", "*END"))


def test_a_replay_gives_each_movement_in_place_of_the_loads() -> None:
    """A correction's input with its loads taken out and each stored row's movement given, to
    thirteen figures, each in CalculiX's twenty characters; the held faces, pins and outputs as
    they were."""
    replay = factor.replay_input(INPUT, np.array([2, 2, 1234567]), np.array([2, 3, 1]),
                                 np.array([-7.101467217116162e-05, 0.0, 2.233770827916468]))
    assert "*CLOAD" not in replay and "-9.80665" not in replay
    given = ("*BOUNDARY\n2,2,2,-7.101467217116e-05\n2,3,3,0.000000000000e+00\n"
             "1234567,1,1,2.233770827916e+00\n")
    assert given in replay
    assert replay.replace(given, "") == INPUT.replace("*CLOAD\n2,3,-9.80665\n", "")
    for line in given.splitlines()[1:]:
        assert len(line.split(",")[3]) <= 20
    with pytest.raises(factor.Unused, match="no \\*CLOAD"):
        factor.replay_input(INPUT.replace("*CLOAD", "*DLOAD"), np.array([1]), np.array([1]),
                            np.array([0.0]))  # fmt: skip


def test_the_stiffness_is_sized_from_what_calculix_said() -> None:
    """Its equations, and its entries, the lower triangle CalculiX counted and the diagonal."""
    assert factor.stored_size(SAID) == (110259, 110259 + 5084271)
    with pytest.raises(factor.Unused, match="didn't say"):
        factor.stored_size("Job finished")


def test_k_is_each_element_s_stiffness_summed_over_the_movements_not_held() -> None:
    """Two kinds of element sharing nodes, some movements held: K's lower triangle, as CSC, is
    each element's stiffness summed at its nodes' movements, the held ones left out, every pair
    of movements in an element together an entry, a zero one too."""
    rng = np.random.default_rng(3)
    nodes = 7
    index = np.arange(nodes * 3).reshape(nodes, 3)
    index[0] = -1
    index[3, 1] = -1
    index[index >= 0] = np.arange(int((index >= 0).sum()))
    first = np.array([[0, 1, 2, 3], [2, 3, 4, 5]])
    second = np.array([[4, 5, 6]])
    blocks = []
    for wiring in (first, second):
        many = wiring.shape[1]
        some = rng.normal(size=(len(wiring), 3 * many, 3 * many))
        some = some + some.transpose(0, 2, 1)
        some[0, 0, :] = some[0, :, 0] = 0.0
        blocks.append((wiring, some.reshape(len(wiring), many, 3, many, 3)))
    # K's own rows kept at nodes 0, held, and 3, held on one axis, as at a held face's.
    checked = np.full((nodes, 3), -1)
    checked[[0, 3]] = np.arange(6).reshape(2, 3)
    stiffness = factor.Stiffness(index, [first, second], checked)
    whole = np.zeros((nodes * 3, nodes * 3))
    pattern = np.zeros_like(whole, dtype=bool)
    for wiring, some in blocks:
        stiffness.add(wiring, some)
        for k, rows in enumerate(wiring):
            at = (rows[:, None] * 3 + np.arange(3)).ravel()
            whole[np.ix_(at, at)] += some[k].reshape(len(at), len(at))
            pattern[np.ix_(at, at)] = True
    free = (index >= 0).ravel()
    reduced, shape = whole[np.ix_(free, free)], pattern[np.ix_(free, free)]
    values, rows, starts = stiffness.arrays()
    n = int(free.sum())
    lower = np.zeros((n, n))
    for column in range(n):
        lower[rows[starts[column] : starts[column + 1]], column] = values[
            starts[column] : starts[column + 1]]
    assert np.allclose(lower, np.tril(reduced), rtol=0, atol=1e-12)
    assert len(values) == int(np.tril(shape).sum())
    assert all((np.diff(rows[starts[c] : starts[c + 1]]) > 0).all() for c in range(n))
    # K·x at the checked nodes, every axis, held or not, over the movements not held.
    moved = rng.normal(size=n)
    at = np.concatenate([np.arange(3), 9 + np.arange(3)])
    assert np.allclose(stiffness.reaction().times(moved), (whole[np.ix_(at, free)] @ moved)
                       .reshape(2, 3), rtol=0, atol=1e-12)  # fmt: skip
    with pytest.raises(factor.Unused, match="touches the held faces"):
        factor.Stiffness(index, [second], np.where(np.arange(nodes)[:, None] == 0, 0, -1)
                         * np.ones((1, 3), dtype=int)).reaction()  # fmt: skip


def test_calculix_s_reaction_is_held_to_k_s_by_its_largest() -> None:
    """The furthest node's difference by length, as a share of the largest node's reaction by
    length: a held node carrying little is held to the largest's scale, not its own."""
    printed = np.array([[3.0, 4.0, 0.0], [0.0, 0.0, 1e-3]])
    assert factor.reaction_apart(printed, printed) == 0.0
    assert factor.reaction_apart(printed, printed + [[0, 0, 0], [0, 0, 5e-5]]) == (
        pytest.approx(1e-5))
    assert factor.reaction_apart(printed, printed * 1.01) == pytest.approx(0.01)
    assert factor.reaction_apart(np.zeros((2, 3)), np.zeros((2, 3))) == 0.0
    assert factor.reaction_apart(np.zeros((2, 3)), printed) == float("inf")


def test_a_line_from_the_factor_s_process_that_isn_t_an_answer_leaves_it_to_calculix(
    tmp_path: Path,
) -> None:
    """mqucifer/print-shop#409's review: CHOLMOD's C library prints its warnings on stdout. A
    line that isn't a JSON object is no answer, and why says what it was and what the process
    said on stderr, so CalculiX solves the corrections as before."""
    said = tmp_path / "factor.said"
    said.write_text("Traceback: CholmodNotPositiveDefiniteError\n")
    for line in ("CHOLMOD warning: matrix not positive definite", "[1, 2]", "nan"):
        own = factor.Factor.__new__(factor.Factor)
        own.said = said
        own.process = subprocess.Popen([sys.executable, "-c", f"print({line!r})"],
                                       stdout=subprocess.PIPE, text=True)  # fmt: skip
        with pytest.raises(factor.Unused, match="isn't an answer: Traceback") as found:
            own._answer()
        assert repr(line) in str(found.value)
        own.close()


def test_each_row_s_node_and_axis_are_read(tmp_path: Path) -> None:
    dof = tmp_path / "Mesh_k.dof"
    dof.write_text("5.1\n5.2\n5.3\n12345.3\n")
    nodes, axes = factor.read_dofs(dof)
    assert nodes.tolist() == [5, 5, 5, 12345] and axes.tolist() == [1, 2, 3, 3]
    dof.write_text("")
    with pytest.raises(factor.Unused, match="no row"):
        factor.read_dofs(dof)


def test_a_replay_s_seven_figures_are_held_to_the_movement_it_was_given() -> None:
    """CalculiX prints each movement to seven figures: the replay agrees where each is that, and
    not where one is a figure out, or a held nought moved."""
    given = np.array([-7.101467217116162e-05, 2.233770827916468, 0.0, 1.5e-30])
    printed = np.array([-7.101467e-05, 2.233771, 0.0, 1.5e-30])
    assert factor.printed_agrees(printed, given)
    assert not factor.printed_agrees(printed + np.array([0, 1e-6, 0, 0]), given)
    assert not factor.printed_agrees(printed + np.array([0, 0, 1e-12, 0]), given)
    assert not factor.printed_agrees(printed * np.array([1, 1, 1, -1]), given)
