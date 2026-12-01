"""`load` where two passes can't end before the time a glass band's lower bound is kept, in the
bench's second image (mqucifer/print-shop#427): the one pass's try and the band's read are
`load`'s own, as the bench runs them. Nothing here changes how the bench reads anything else.

`python late_forced.py load ASSEMBLY ...` runs `load` as the bench does, with two passes given no
time but two seconds, as if what's kept for the band took the rest: so they're stopped by their
clock, whatever the machine, before the first pass. Given the hour, two passes read the planted
160 mm glass frame bolted to a block whole, so where they stopped was left to the runner's speed:
on a slow one, the try took long enough that the band's own clock refused its read.
"""

from __future__ import annotations

import importlib
import sys
import time
from typing import Any

sys.path.insert(0, "/opt/bench")
sys.path.append("/opt/conda/lib")

import FreeCAD  # noqa: E402, F401

# The bench as the container mounts it, `bench`, not as this repository installs it.
load_parts: Any = importlib.import_module("bench.load_parts")
main = importlib.import_module("bench.cli").main

CLOCK = load_parts.Clock


class Late(CLOCK):  # type: ignore[misc, valid-type]
    """Two passes' clock with all but two seconds of the container's time kept for the band."""

    def __init__(self, started: float, reserve: float = 0.0, label: str = "two passes") -> None:
        super().__init__(started, reserve, label)
        if label == "two passes" and self.limit is not None:
            self.reserve = self.limit - load_parts.MARGIN - (time.time() - started) - 2

    def time(self, kind: str, seconds: float) -> None:
        # As if the one pass's try had taken longer than the two seconds left: so the first
        # pass isn't begun.
        super().time(kind, max(seconds, 10.0) if kind == "whole" else seconds)


load_parts.Clock = Late
sys.exit(main(sys.argv[1:]))
