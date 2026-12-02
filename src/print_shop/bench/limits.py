"""A figure against its limit: one rule for every bench check and need (mqucifer/print-shop#72).

On `eval-fit-3` `pause` said "0.400 mm above the pane at the pause, over 0.4 mm" and failed: the
room was 0.4 by the file's numbers, and 0.40000000000000036 by the floats that added the layers up.
`clearance` held its limits to a millionth of a millimetre, `pause` to none, and `needs` compared a
reply's figure rounded to four places. So a figure equal to its limit passed in one check and failed
in another.

**The rule.** A figure equal to its limit passes, to arithmetic's noise: `ARITHMETIC`, a millionth
of a millimetre (or of whatever unit the limit is in), a constant said here once. It's not a band:
no limit is loosened past it, and a figure off by more is over or under. Every limit comparison in
the bench, and a need's `at_least` and `at_most`, is `under` or `over` here.

**A figure said beside its limit** (`said`) has as many places as it takes to tell it from the
limit, so a reply never says a figure over its limit with the limit's own digits ("0.400 ... over
0.4"). This module is plain Python: `rounds/needs.py` imports it outside the image too.
"""

from __future__ import annotations

#: How far past its limit a figure may be and still be at it: arithmetic's noise, not a band.
ARITHMETIC = 1e-6

#: The most places `said` gives: past these a figure is within `ARITHMETIC` of any limit it meets.
PLACES = 6

#: The corner rule's factor (the Sponsor's decision on mqucifer/print-shop#407, `corners`): a
#: printed part's figure at a sharp inside corner is judged against its limit times this, and
#: every other figure against its limit, unchanged. 3 is the lower bound the beam test bed gave:
#: its stepped and notched beams held more than 3 times the load the as-printed read had them
#: fail at, and broke where it put their worst figure, their break loads unmeasured. Set it
#: again from the break loads of the re-test, with a rig that loads to the break; this is the one
#: place it's set.
CORNER_FACTOR = 3.0
#: An inside corner rounded by less than this, in mm, is judged by the corner rule as a sharp one
#: is, at `CORNER_FACTOR`; from it on, against its own limit (the Sponsor on
#: mqucifer/print-shop#449: "Small fillets get the factor too"), so rounding a corner small is
#: never judged against a harsher limit than leaving it sharp. Its radius is the B-rep's own.
CORNER_RADIUS_MM = 3.0


def under(value: float, least: float) -> bool:
    """Whether `value` is under its least, by more than arithmetic's noise."""
    return value < least - ARITHMETIC


def over(value: float, most: float) -> bool:
    """Whether `value` is over its most, by more than arithmetic's noise."""
    return value > most + ARITHMETIC


def apart(first: float, second: float, resolution: float, limit: float, least: bool) -> str:
    """How two readings of the same thing stand to each other and to a limit
    (mqucifer/print-shop#161): `same`, closer than `resolution`, what the coarser of the two
    can tell apart; `split`, further apart than that and on opposite sides of the limit, so
    one says a rule is broken and the other that it isn't; `off`, further apart on the same
    side, where they agree on the rule and the gap is worth saying. Only `split` is no answer
    to rely on. `least` says which way the limit runs: a least, which a figure under it
    breaks, or a most, which a figure over it breaks. A figure at its limit passes, as `under`
    and `over` have it."""
    if abs(first - second) <= resolution + ARITHMETIC:
        return "same"
    breaks = under if least else over
    return "split" if breaks(first, limit) != breaks(second, limit) else "off"


def said(value: float, limit: float, places: int | None = 3) -> str:
    """`value` to `places`, or with `places` None as `:g` says it, and with as many more places as
    it takes to read apart from `limit` when it's over or under it: 0.4000004 against 0.4 is
    "0.400" (it's at the limit), and 0.4001 "0.4001", never "0.400"."""
    text = f"{value:g}" if places is None else f"{value:.{places}f}"
    shown = f"{limit:g}" if places is None else f"{limit:.{places}f}"
    if not (over(value, limit) or under(value, limit)) or float(text) != float(shown):
        return text
    for more in range(1, PLACES + 1):
        text = f"{value:.{more}f}"
        if float(text) != float(f"{limit:.{more}f}"):
            return text
    return f"{value:.{PLACES}f}"
