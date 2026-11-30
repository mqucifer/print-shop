"""`load`'s corrections solved on its own factor of the stiffness (mqucifer/print-shop#409).

A part read as printed is solved by CalculiX's direct solver and then corrected (`load._iterated`):
what CalculiX's seven figures of each movement leave unbalanced is solved for again and added.
Each correction ran CalculiX from scratch, which factorised the same stiffness again: on a real
part's refined pass, three solves of the same matrix, each of minutes. CalculiX can't keep its
factor between them (probed in the image, CalculiX 2.23: it factorises again at every *STATIC
step of one input, even two the same, and each correction's load is worked out between its
runs), so the stiffness is factorised once here:

- `Stiffness`: K, the stiffness of every node's movement not held, assembled from each
  element's own stiffness as `load` reads its balance (`load.element_stiffness`,
  `wedges.stiffness`), CalculiX's integration points and constants, so it's the K CalculiX
  solves: its rows and entries are held to CalculiX's own count of them (`stored_size`), and its
  values to CalculiX's own K, stored by `matrix_input`'s step (`*FREQUENCY,
  SOLVER=MATRIXSTORAGE`), in `tests/test_load_printed_cae.py`. CalculiX's stored K isn't read
  here: on a real part's refined pass it'd be a file past the container's limit on one, and
  CalculiX takes about as long to write it as to solve.
- A process of its own (`Factor`, this file as its script) factorises K by CHOLMOD (SuiteSparse,
  through scikit-sparse) and solves each correction's load on that factor, each refined once
  against K itself, to a residual under `SOLVED` of the load. It's the first the kernel stops
  where the container's memory runs out (`cae.first_to_go`), and refuses where its factor won't
  fit (`MARGIN`), so `load` goes on as it was, CalculiX's own solve for each correction.
- `replay_input`: each correction's input with its loads taken out and every movement not held
  given as the factor solved it, to thirteen figures. CalculiX solves nothing then (it says the
  model has no degrees of freedom) and writes what its own solve would have: each node's
  movement to seven figures, the strain and stress at each node, and the held faces' reaction,
  where what it prints at a node is the elements' force there, as a solve's is. So every
  reading is read from CalculiX's own files, as before; only the movement it's given is solved
  here. Its seven figures are checked against the solve (`printed_agrees`).

Every step that can't be done (K not CalculiX's in size, the factor not fitting, a solve not
balancing, a replay not printing what it was given) leaves the correction to CalculiX as before,
and the reply says which solved it.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import IO, Any

import numpy as np

#: A correction solved here is refined once against K itself and held to this share of its load
#: left unbalanced, by the vectors' length: CalculiX's own direct solve leaves about 1e-12 on
#: a planted beam's 40,000 equations, and the factor alone about 5e-10, once refined under 1e-12.
SOLVED = 1e-9
#: What the factor's own process is held to, besides the factor: its share of what the container
#: has left that it keeps back, for CalculiX's run beside it, which solves nothing but holds the
#: mesh and its results.
MARGIN = 0.25
#: Each factor entry's bytes, CHOLMOD's float64 and its supernodes' integers, held at 9.
FACTOR_ENTRY = 9
#: Each of K's entries' bytes as it's assembled in `load`'s own process: its key, its place and
#: its value, and a sort's copy of the keys, held at 40.
ASSEMBLY_ENTRY = 40
#: The thread CHOLMOD's BLAS runs on: one, as CalculiX does (`cae.ccx_one_thread`), so it gives
#: the same figures on any host of an architecture.
THREADS = "1"
#: What CalculiX prints of the stiffness it solves, in the first solve's own words.
SIZE = re.compile(
    r"number of equations\s*\n\s*(\d+)\s*\n\s*number of nonzero lower triangular matrix "
    r"elements\s*\n\s*(\d+)"
)
#: The cards a CalculiX material is given in, besides its comments and data.
MATERIAL_CARDS = ("*ELASTIC", "*EXPANSION", "*DENSITY", "*CONDUCTIVITY", "*SPECIFIC HEAT")


class Unused(Exception):
    """Why a correction isn't solved here, in words for the reply: CalculiX solves it, as
    before."""


def stored_size(said: str) -> tuple[int, int]:
    """The first solve's equations and its stiffness's entries, its lower triangle with its
    diagonal, from what CalculiX said as it solved."""
    found = SIZE.search(said)
    if not found:
        raise Unused("CalculiX didn't say the size of the stiffness it solved")
    equations, below = int(found.group(1)), int(found.group(2))
    return equations, equations + below


class Stiffness:
    """K's lower triangle over the movements not held, as CHOLMOD takes it (CSC), assembled from
    each element's stiffness. `index[row, axis]` is each node's movement's equation, or -1 where
    it's held; `wirings` each kind of element's nodes as rows, its pattern made from them before
    any stiffness is worked out, so each is added in place (`add`)."""

    def __init__(self, index: np.ndarray, wirings: list[np.ndarray]) -> None:
        self.index = index
        self.n = int(index.max()) + 1 if index.size else 0
        # Each pair of nodes in an element together, once, as one key; then each pair's
        # movements not held, the lower triangle's, by column, then row.
        nodes = len(index)
        pairs = np.unique(np.concatenate([
            (w[:, :, None].astype(np.int64) * nodes + w[:, None, :]).ravel() for w in wirings
        ]))  # fmt: skip
        first, second = np.divmod(pairs, nodes)
        row = index[first][:, :, None].repeat(3, axis=2).reshape(-1)
        column = index[second][:, None, :].repeat(3, axis=1).reshape(-1)
        kept = (row >= column) & (column >= 0)
        self.keys = np.sort(column[kept].astype(np.int64) * self.n + row[kept])
        self.values = np.zeros(len(self.keys))

    def add(self, rows: np.ndarray, stiffness: np.ndarray) -> None:
        """Elements' stiffness added in: `rows` their nodes, `stiffness` theirs as
        `[element, node, axis, node, axis]` (`load.element_stiffness`)."""
        count, many = rows.shape
        equation = self.index[rows].reshape(count, 3 * many)
        row = equation[:, :, None]
        column = equation[:, None, :]
        kept = (row >= column) & (column >= 0)
        keys = (column.astype(np.int64) * self.n + row)[kept]
        at = np.searchsorted(self.keys, keys)
        np.add.at(self.values, at, stiffness.reshape(count, 3 * many, 3 * many)[kept])

    def arrays(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """K as CSC: its values, each one's row and each column's start."""
        column, row = np.divmod(self.keys, self.n)
        starts = np.searchsorted(column, np.arange(self.n + 1))
        return self.values, row.astype(np.int32), starts.astype(np.int64)


def _with_densities(head: str) -> str:
    """Every material given a density where it has none, which `*FREQUENCY` needs for the mass
    matrix it stores; the stiffness is the same whatever it is."""
    lines = head.splitlines(keepends=True)
    out: list[str] = []
    k = 0
    while k < len(lines):
        line = lines[k]
        out.append(line)
        k += 1
        if not line.upper().startswith("*MATERIAL"):
            continue
        block: list[str] = []
        while k < len(lines):
            card = lines[k]
            word = card.upper()
            if word.startswith("*") and not word.startswith(("**", *MATERIAL_CARDS)):
                break
            block.append(card)
            k += 1
        if not any(c.upper().startswith("*DENSITY") for c in block):
            out.append("*DENSITY\n1e-09\n")
        out.extend(block)
    return "".join(out)


def matrix_input(text: str) -> str:
    """A solve's input as a step that has CalculiX store its stiffness and stop, in
    `jobname.sti`, each entry of its upper triangle, `row col value`, to fourteen figures, with
    `jobname.dof` naming each row's node and axis: its mesh, materials and held faces (each
    `*BOUNDARY` of its step), its loads and outputs left out. CalculiX stores no stiffness from
    a static step, so it's `*FREQUENCY, SOLVER=MATRIXSTORAGE`, the same K."""
    step = re.search(r"^\*STEP\b.*$", text, re.M | re.I)
    end = re.search(r"^\*END STEP\b.*$", text, re.M | re.I)
    if step is None or end is None or end.start() < step.start():
        raise Unused("the CalculiX input has no step to store its stiffness from")
    body = text[step.end() : end.start()]
    held = re.findall(r"^\*BOUNDARY\b[^\n]*\n(?:(?!\*)[^\n]*\n)*", body, re.M | re.I)
    if not held:
        raise Unused("the CalculiX input holds nothing, so its stiffness can't be factorised")
    return (
        _with_densities(text[: step.start()])
        + "*STEP\n*FREQUENCY, SOLVER=MATRIXSTORAGE\n"
        + "".join(held)
        + "*END STEP\n"
    )


def read_dofs(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Each stored row's node and axis, from CalculiX's `node.axis` per row."""
    words = path.read_text().split()
    if not words:
        raise Unused("CalculiX stored no row of its stiffness")
    node, _, axis = np.char.partition(np.array(words), ".").T
    return node.astype(np.int64), axis.astype(np.int64)


def replay_input(text: str, nodes: np.ndarray, axes: np.ndarray, moved: np.ndarray) -> str:
    """A correction's input with its loads taken out and each of `nodes`' `axes` (1 to 3) moved
    as given, to thirteen figures: CalculiX's twenty characters to a number hold that, signed,
    with its exponent."""
    start = text.find("*CLOAD\n")
    end = text.find("\n*", start + 1)
    if start < 0 or end < 0:
        raise Unused("the correction's CalculiX input has no *CLOAD to put its movement in")
    given = "".join(
        f"{n},{a},{a},{v:.12e}\n" for n, a, v in zip(nodes.tolist(), axes.tolist(),
                                                     moved.tolist(), strict=True)
    )  # fmt: skip
    return text[:start] + "*BOUNDARY\n" + given + text[end + 1 :]


def printed_agrees(printed: np.ndarray, given: np.ndarray) -> bool:
    """Whether CalculiX's seven figures of each movement it was given are those figures of it:
    each within six tenths of its seventh figure, and nought where it was given nought."""
    given = np.array([float(f"{v:.12e}") for v in given.tolist()])
    scale = np.where(given == 0, 0.0, 10.0 ** (np.floor(np.log10(np.abs(given) + (given == 0)))
                                               - 6))  # fmt: skip
    return bool(np.all(np.abs(printed - given) <= 0.6 * scale))


def _rss() -> int:
    """This process's resident memory, in bytes (Linux); 0 where it can't be read."""
    try:
        pages = int(Path("/proc/self/statm").read_text().split()[1])
    except (OSError, IndexError, ValueError):
        return 0
    return pages * os.sysconf("SC_PAGE_SIZE")


class Factor:
    """CHOLMOD's factor of K, in a process of its own, and each correction's load solved on it.
    `stiffness` is K as `Stiffness.arrays` gives it, written to `folder` for the process;
    `room` what the container has left, in bytes (`cae.room`), or None off it."""

    def __init__(self, folder: Path, stiffness: tuple[np.ndarray, np.ndarray, np.ndarray],
                 room: int | None, first_to_go: Any = None) -> None:  # fmt: skip
        self.folder = folder
        for name, values in zip(("values", "rows", "starts"), stiffness, strict=True):
            np.save(folder / f"stiffness-{name}.npy", values)
        self.said = folder / "factor.said"
        with open(self.said, "w") as said:
            self.process = subprocess.Popen(
                [sys.executable, "-I", __file__, str(folder),
                 "none" if room is None else str(room)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=said,
                text=True,
                env={**os.environ, "OMP_NUM_THREADS": THREADS, "OPENBLAS_NUM_THREADS": THREADS},
                preexec_fn=first_to_go,
            )  # fmt: skip
        ready = self._answer()
        for name in ("values", "rows", "starts"):
            (folder / f"stiffness-{name}.npy").unlink(missing_ok=True)
        if "refused" in ready:
            self.close()
            raise Unused(str(ready["refused"]))
        self.n, self.nnz = int(ready["n"]), int(ready["nnz"])
        self.factor_s = float(ready["factor_s"])

    def _answer(self) -> dict[str, Any]:
        stdout: IO[str] | None = self.process.stdout
        line = stdout.readline() if stdout is not None else ""
        if not line:
            code = self.process.wait()
            said = self.said.read_text()[-300:] if self.said.exists() else ""
            raise Unused(
                "the factor's own process ended"
                + (" as the kernel stopped it for memory" if code == -9 else f" ({code})")
                + (f": {said.strip()}" if said.strip() else "")
            )
        return dict(json.loads(line))

    def solve(self, load: np.ndarray) -> np.ndarray:
        """The movement of each equation under `load`, each equation's force."""
        given, found = self.folder / "factor-load.npy", self.folder / "factor-moved.npy"
        np.save(given, load)
        assert self.process.stdin is not None
        try:
            self.process.stdin.write(json.dumps({"load": str(given), "moved": str(found)}) + "\n")
            self.process.stdin.flush()
        except OSError as exc:
            raise Unused(f"the factor's own process stopped: {exc}") from exc
        answer = self._answer()
        if "refused" in answer:
            raise Unused(str(answer["refused"]))
        moved: np.ndarray = np.load(found)
        given.unlink(missing_ok=True)
        found.unlink(missing_ok=True)
        return moved

    def close(self) -> None:
        """The factor's process ended, and its memory with it."""
        if self.process.poll() is None:
            if self.process.stdin is not None:
                self.process.stdin.close()
            try:
                self.process.wait(timeout=60)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        if self.process.stdout is not None:
            self.process.stdout.close()


def _say(**what: Any) -> None:
    print(json.dumps(what), flush=True)


def _main(folder: str, room: int | None) -> None:
    """The factor's own process: K read and factorised, then each load asked for on stdin
    solved, until stdin closes."""
    import scipy.sparse as sp
    from sksparse.cholmod import CholeskyFactor

    start = _rss()
    values, rows, starts = (np.load(Path(folder) / f"stiffness-{name}.npy")
                            for name in ("values", "rows", "starts"))  # fmt: skip
    n = len(starts) - 1
    lower = sp.csc_array((values, rows, starts), shape=(n, n))
    diagonal = lower.diagonal()
    began = time.time()
    # K's lower triangle, as `lower=True` reads it: scikit-sparse 0.5.1, given its upper one
    # and `lower=False`, factorises its diagonal alone (tried in the image).
    factor = CholeskyFactor(lower, lower=True, supernodal_mode="supernodal")
    need = FACTOR_ENTRY * int(factor.nnz)
    if room is not None:
        left = (1 - MARGIN) * room - (_rss() - start)
        if need > left:
            _say(refused=(
                f"its factor, {int(factor.nnz):,} entries, takes about {need / 2**30:.2f} GiB, "
                f"and the container's memory has {max(left, 0) / 2**30:.2f} GiB for it, by its "
                "own count, less a quarter kept for CalculiX beside it"))
            return
    factor.factorize(lower)
    _say(n=n, nnz=int(factor.nnz), factor_s=round(time.time() - began, 2))

    def times(x: np.ndarray) -> np.ndarray:
        # K x, from its lower triangle alone.
        return np.asarray(lower @ x + lower.T @ x - diagonal * x)

    for line in sys.stdin:
        asked = json.loads(line)
        load = np.load(asked["load"])
        moved = factor.solve(load)
        moved = moved + factor.solve(load - times(moved))
        size = float(np.linalg.norm(load))
        left = float(np.linalg.norm(load - times(moved))) / size if size else 0.0
        if not np.isfinite(left) or left > SOLVED:
            _say(refused=f"its solve on the factor left {left:.2e} of its load unbalanced, "
                         f"more than the {SOLVED:g} it's held to")  # fmt: skip
            continue
        np.save(asked["moved"], moved)
        _say(solved=left)


if __name__ == "__main__":
    _main(sys.argv[1], None if sys.argv[2] == "none" else int(sys.argv[2]))
