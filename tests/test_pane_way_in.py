"""A stained-glass pane's way in is read at the pause, not against the finished frame
(mqucifer/print-shop#424).

The frame's lip is printed over a pane after it's dropped in at the pause, so the finished frame
traps it, as the run's hold reads: read against that frame, its way on is always blocked. No
Docker: the `pause` readings are made up, in the shape `bench/fabrication.py` gives them, and
`tests/test_pane_way_in_cae.py` reads planted frames for real.
"""

from __future__ import annotations

from print_shop.rounds import end_checks, holds, judge
from print_shop.rounds import standing as glass_checks
from print_shop.rounds.needs import Need

FLAT = glass_checks.Glass("frame.step", ("pane.step",), 1.6, 0.25, 1.0)
FLUSH = glass_checks.Glass(
    "frame.step",
    ("pane.step",),
    1.6,
    0.25,
    1.0,
    laid=(("pane.step", "pane-laid.step"),),
    face_thickness=1.0,
    face_clearance=0.25,
)
PAUSE = "pause frame.step --pocket-z 1.6 --pane-thickness 1"
PANE = holds.Held("pane", "", holds.PRINTED, "frame")


def paused(
    *openings: dict[str, object], passed: bool = True, command: str = PAUSE
) -> judge.Standing:
    """The run's own `pause` on the frame, as `standing.check` keeps it."""
    return judge.Standing(
        glass_checks.INSERT,
        "frame.step",
        command,
        passed,
        False,
        "OK" if passed else "NO ANSWER",
        "OK: pause after layer 11",
        {"openings": list(openings)},
    )


CLOSES = {
    "opening": "1",
    "pocket_floor_z": 1.0,
    "pocket_ceiling_z": 2.2,
    "pause_after_layer": 11,
    "pause_top_z": 2.2,
    "pane_top_z": 2.0,
}


def way(moving: str = "pane.step", onto: tuple[str, ...] = ("frame.step",)) -> end_checks.Way:
    return end_checks.Way("pane", moving, onto, "+z", "the need `held`'s slide")


def test_a_pane_s_way_in_is_read_onto_its_frame_as_printed_up_to_the_pause() -> None:
    slide = "clearance frame.step pane.step --slide +z"
    need = Need("held", "it's held", "chosen", "bench", command=slide)
    found, unread = end_checks.ways([PANE], [need], [], ["frame.step", "pane.step"], [])
    assert unread == [] and found[0].command.endswith("--along +z --from clear")
    read, unread = end_checks.at_pause(found, [FLAT], [paused(CLOSES)])
    assert unread == []
    (one,) = read
    assert one.paused is not None and one.paused[:2] == ("frame.step", 2.2)
    assert one.command == (
        "fit-on pane.step --onto frame.step --along +z --from clear --printed-to frame.step=2.2"
    )
    checked = end_checks.Checked(one, "CLEAR", "nothing is in pane.step's way", False)
    said = "\n".join(end_checks.said([checked]))
    assert "read at the pause, as the pane is dropped in: `frame.step` as it's printed" in said
    assert "up to z=2.2 in its file" in said
    assert f"at the pause `{PAUSE}` reads, after layer 11" in said
    assert checked.plain()["at_pause"] == one.at_pause


def test_a_flush_pane_goes_in_as_the_file_where_it_sits_not_its_laid_file() -> None:
    read, unread = end_checks.at_pause([way("pane-laid.step")], [FLUSH], [paused(CLOSES)])
    assert unread == []
    assert [w.moving for w in read] == ["pane.step"]
    assert "fit-on pane.step --onto frame.step" in read[0].command
    # Its slide named either file: it's one way in, read once.
    read, _ = end_checks.at_pause([way("pane-laid.step"), way()], [FLUSH], [paused(CLOSES)])
    assert len(read) == 1


def test_a_held_part_that_isn_t_a_frame_s_pane_is_read_as_before() -> None:
    lid = end_checks.Way("lid", "lid.step", ("box.step",), "+z", "the need `stays`'s slide")
    other_frame = way(onto=("box.step",))
    read, unread = end_checks.at_pause([lid, other_frame], [FLAT], [paused(CLOSES)])
    assert (read, unread) == ([lid, other_frame], [])
    assert "--printed-to" not in lid.command and lid.at_pause == ""


def test_a_frame_nothing_closes_over_is_read_finished_as_its_panes_go_in_after() -> None:
    open_one = {"opening": "1", "pocket_floor_z": 1.0, "pause_after_layer": None}
    read, unread = end_checks.at_pause([way()], [FLAT], [paused(open_one)])
    assert unread == [] and read == [way()]


def test_a_pause_that_gave_no_height_leaves_the_way_in_unread_not_read_finished() -> None:
    for given in ([], [paused(passed=False)]):
        read, unread = end_checks.at_pause([way()], [FLAT], given)
        assert read == []
        assert len(unread) == 1 and "its way in at the pause wasn't read" in unread[0]


def test_a_ceiling_under_the_pause_s_top_is_where_the_frame_is_printed_up_to() -> None:
    """The last layer before the pause is 2.0 to 2.2, its outline from z 2.1: a ceiling at 2.15
    has none of the lip in it, though the true frame has 0.05 mm of lip under 2.2."""
    low = dict(CLOSES, pocket_ceiling_z=2.15)
    (one,), _ = end_checks.at_pause([way()], [FLAT], [paused(low)])
    assert one.paused is not None and one.paused[1] == 2.15
    assert one.command.endswith("--printed-to frame.step=2.15")
    assert "its pockets' ceiling, under the pause" in one.at_pause and "z=2.2" in one.at_pause


def test_a_need_s_pause_at_figures_of_its_own_never_sets_the_cut() -> None:
    """A need's `pause` counts as the standing one at `done` wherever it names the frame. Put
    low, at figures of its own, it would let a pane too big for its pocket through: the cut is
    only ever the harness's own, at `glass`'s figures, read again where `done` has none."""
    assert end_checks.own_pause(FLAT) == PAUSE
    absurd = (
        "pause frame.step --pocket-z 1.6 --pane-thickness 5 --layer 4.4 --first-layer 0.2 "
        "--max-gap 100"
    )
    low = dict(CLOSES, pause_top_z=0.2, pocket_ceiling_z=0.2, pause_after_layer=1)
    theirs = paused(low, command=absurd)
    own, to_read = end_checks.own_pauses([way()], [FLAT], [theirs])
    assert (own, to_read) == ([], [FLAT])
    read, unread = end_checks.at_pause([way()], [FLAT], [theirs])
    assert read == [] and "the harness's own `" + PAUSE + "` wasn't read" in unread[0]
    mine = paused(CLOSES)
    own, to_read = end_checks.own_pauses([way()], [FLAT], [theirs, mine])
    assert (own, to_read) == ([mine], [])
    (one,), _ = end_checks.at_pause([way()], [FLAT], [theirs, mine])
    assert one.command.endswith("--printed-to frame.step=2.2")
    # Nothing is read for a frame no way in goes onto.
    lid = end_checks.Way("lid", "lid.step", ("box.step",), "+z", "the need `stays`'s slide")
    assert end_checks.own_pauses([lid], [FLAT], []) == ([], [])
