"""A run's and a replay's own reasoning effort (mqucifer/print-shop#509), against the scripted
model: no model call, no proxy and no Docker. With no `--effort`, nothing a run sends or records
changes.

Every run here is made up in the test.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from print_shop.rounds import replays, transcript
from print_shop.rounds.run import Refused, Run, summarise
from print_shop.rounds.send import EFFORT_GIVEN, EFFORTS
from tests.rounds_fakes import Scripted, tool
from tests.test_lessons import rows
from tests.test_replays import a_run

ROUNDS = Path(__file__).resolve().parents[1] / "scripts" / "rounds.py"
BLOCKED = [tool("blocked", reason="x")]


class Told(Scripted):
    """The scripted model, whose LiteLLM says the alias sends `low`, and which counts the reads."""

    def __init__(self, *turns: Any) -> None:
        super().__init__(*turns)
        self.read = 0

    def effort(self, alias: str) -> tuple[str, str]:
        self.read += 1
        return "low", f"LiteLLM's /model/info for `{alias}`, litellm_params.reasoning_effort"


def events(run: Run, kind: str) -> list[dict[str, Any]]:
    return [e for e in transcript.events_of(run.session.events) if e["kind"] == kind]


def started(tmp_path: Path, effort: str | None, *turns: Any) -> tuple[Run, Told]:
    model = Told(*(turns or (BLOCKED,)))
    run = Run.start(
        tmp_path, "e-1", "A block.", [], model, sleep=lambda _: None, effort=effort
    )
    assert run.drive().name == "blocked"
    return run, model


def resumed(run: Run, *turns: Any, effort: str | None = None) -> tuple[Run, Told]:
    model = Told(*(turns or (BLOCKED,)))
    again = Run.load(run.folder, model, sleep=lambda _: None)
    if effort is not None:
        again.set_effort(effort, "sponsor")
    again.resume()
    assert again.drive().name == "blocked"
    return again, model


def effort_row(run: Run) -> dict[str, Any]:
    sql = "SELECT reasoning_effort, reasoning_effort_from FROM runs WHERE run=?"
    return rows(run.ledger, sql, run.state.name)[0]


def test_with_no_effort_nothing_is_sent_and_the_alias_is_read_as_before(tmp_path: Path) -> None:
    run, model = started(tmp_path, None)
    assert model.bodies and all("reasoning_effort" not in body for body in model.bodies)
    assert model.read == 1
    assert run.state.effort is None
    assert all("effort" not in call for call in events(run, "call"))
    assert effort_row(run) == {
        "reasoning_effort": "low",
        "reasoning_effort_from": (
            "LiteLLM's /model/info for `crew-code-think`, litellm_params.reasoning_effort"
        ),
    }
    found = summarise(run.folder)
    assert found["reasoning_effort"]["effort"] == "low"
    assert "calls_by_effort" not in found
    assert "reasoning_effort" not in transcript.rebuild(run.session.events, 1)
    # A resume with none goes on as it was.
    again, model = resumed(run)
    assert all("reasoning_effort" not in body for body in model.bodies)
    assert len(events(again, "effort")) == 1


@pytest.mark.parametrize("effort", EFFORTS)
def test_a_runs_effort_is_sent_in_each_calls_body_and_recorded(
    tmp_path: Path, effort: str
) -> None:
    run, model = started(tmp_path, effort, [tool("read", path="nothing.py")], BLOCKED)
    assert len(model.bodies) == 2
    assert all(body["reasoning_effort"] == effort for body in model.bodies)
    # The alias's isn't read, as it isn't sent.
    assert model.read == 0
    assert run.state.effort == effort
    (said,) = events(run, "effort")
    assert (said["effort"], said["said"]) == (effort, EFFORT_GIVEN)
    assert [call["effort"] for call in events(run, "call")] == [effort, effort]
    assert effort_row(run) == {"reasoning_effort": effort, "reasoning_effort_from": EFFORT_GIVEN}
    found = summarise(run.folder)
    assert found["reasoning_effort"] == {"effort": effort, "from": EFFORT_GIVEN}
    assert found["calls_by_effort"] == {effort: 2}
    # Its requests hold it, so the record rebuilds each call as sent.
    assert transcript.rebuild(run.session.events, 2)["reasoning_effort"] == effort
    assert json.loads((run.folder / "state.json").read_text())["effort"] == effort


def test_an_effort_not_listed_is_refused_before_anything_is_made(tmp_path: Path) -> None:
    with pytest.raises(Refused, match="one of off, low, high, xhigh: not 'medium'"):
        Run.start(tmp_path, "e-1", "A block.", [], Told(BLOCKED), effort="medium")
    assert not (tmp_path / "e-1").exists()


def test_a_runs_effort_holds_through_each_process_and_a_resume_changes_it(
    tmp_path: Path,
) -> None:
    run, _ = started(tmp_path, "high")
    # A later process sends the run's own with no word about it.
    again, model = resumed(run)
    assert [body["reasoning_effort"] for body in model.bodies] == ["high"]
    # A resume's effort holds from its next call, and says who and when.
    again, model = resumed(again, effort="xhigh")
    assert [body["reasoning_effort"] for body in model.bodies] == ["xhigh"]
    changed = events(again, "effort")[-1]
    assert changed["effort"] == "xhigh" and changed["by"] == "sponsor"
    assert changed["at_call"] == 2 and changed["said"] == EFFORT_GIVEN
    assert effort_row(again) == {"reasoning_effort": "xhigh", "reasoning_effort_from": EFFORT_GIVEN}
    found = summarise(again.folder)
    assert found["reasoning_effort"]["effort"] == "xhigh"
    assert found["calls_by_effort"] == {"high": 2, "xhigh": 1}
    # The same again changes nothing.
    before = len(events(again, "effort"))
    again.set_effort("xhigh", "sponsor")
    assert len(events(again, "effort")) == before
    with pytest.raises(Refused, match="not 'max'"):
        again.set_effort("max", "sponsor")


def test_a_resume_gives_a_run_with_none_an_effort_and_its_earlier_calls_went_with_the_alias(
    tmp_path: Path,
) -> None:
    run, _ = started(tmp_path, None)
    again, model = resumed(run, effort="high")
    assert [body["reasoning_effort"] for body in model.bodies] == ["high"]
    assert summarise(again.folder)["calls_by_effort"] == {"high": 1, "alias": 1}
    assert effort_row(again)["reasoning_effort"] == "high"


# A replay at an effort


def test_a_replay_sends_the_call_at_each_effort_under_its_own_label(tmp_path: Path) -> None:
    folder = a_run(tmp_path)
    recorded = transcript.rebuild(folder / "events.jsonl", 3)
    assert "reasoning_effort" not in recorded
    out = tmp_path / "replays"
    for effort in ("low", "high", "xhigh"):
        model = Scripted(*([tool("write", path="a.py", content="x")],) * 2)
        done = replays.replay(folder, 3, replays.Change(), model, times=2, root=out, effort=effort)
        assert Path(done.folder) == out / "peg-1" / "call-003" / f"effort-{effort}"
        assert all(body["reasoning_effort"] == effort for body in model.bodies)
        assert all(body["messages"] == recorded["messages"] for body in model.bodies)
        assert done.change["effort"] == effort and done.change["effort_recorded"] is None
        assert done.change["request_sha_sent"] != done.change["request_sha_recorded"]
        sent = json.loads((Path(done.folder) / "request.json").read_text())
        assert sent["reasoning_effort"] == effort
        assert f", at effort {effort}" in (Path(done.folder) / "README.md").read_text()
    # With a change, and after a label of its own.
    model = Scripted([tool("write", path="a.py", content="x")])
    change = replays.Change("lesson", "", "Read the lip.")
    done = replays.replay(folder, 3, change, model, times=1, root=out, effort="high")
    assert Path(done.folder).name == "lesson-effort-high"
    done = replays.replay(
        folder, 3, replays.Change(), Scripted([tool("write", path="a.py", content="x")]),
        times=1, root=out, label="peg", effort="high",
    )
    assert Path(done.folder).name == "peg-effort-high"
    with pytest.raises(replays.Refused, match="not 'medium'"):
        replays.replay(folder, 3, replays.Change(), Scripted(), root=out, effort="medium")


def test_a_replay_with_no_effort_goes_at_the_recorded_calls(tmp_path: Path) -> None:
    run, _ = started(tmp_path / "runs", "xhigh", [tool("read", path="nothing.py")], BLOCKED)
    model = Scripted([tool("write", path="a.py", content="x")])
    done = replays.replay(
        run.folder, 1, replays.Change(), model, times=1, root=tmp_path / "replays"
    )
    assert Path(done.folder).name == "none"
    assert model.bodies[0]["reasoning_effort"] == "xhigh"
    assert done.change["effort"] is None and done.change["effort_recorded"] == "xhigh"
    assert "at effort" not in (Path(done.folder) / "README.md").read_text()


# The command line


def cli() -> Any:
    spec = importlib.util.spec_from_file_location("rounds_cli_effort", ROUNDS)
    assert spec is not None and spec.loader is not None
    rounds = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rounds)
    return rounds


def test_rounds_takes_effort_at_start_and_resume_and_refuses_it_with_a_decision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rounds = cli()
    models: list[Told] = []

    def sender() -> Told:
        models.append(Told(BLOCKED))
        return models[-1]

    monkeypatch.setattr(rounds, "Sender", sender)
    monkeypatch.setattr(rounds, "_ready", lambda _send: None)
    # The bench's offers read the Mac's settings: nothing here offers a load.
    monkeypatch.setattr(rounds, "_offering", lambda _run, _opted=False: None)
    request = tmp_path / "request.md"
    request.write_text("A block.", encoding="utf-8")
    root = tmp_path / "runs"

    def main(*words: str) -> int:
        monkeypatch.setattr(sys, "argv", ["rounds.py", "--root", str(root), *words])
        return int(rounds.main())

    assert main("start", "e-1", "--request", str(request), "--effort", "high") == 20
    assert models[-1].bodies[0]["reasoning_effort"] == "high"
    assert main("resume", "e-1") == 20
    assert models[-1].bodies[0]["reasoning_effort"] == "high"
    assert main("resume", "e-1", "--effort", "xhigh") == 20
    assert models[-1].bodies[0]["reasoning_effort"] == "xhigh"
    calls = len(models)
    assert main("resume", "e-1", "--approve", "--by", "sponsor", "--effort", "low") == 3
    assert len(models) == calls
    with pytest.raises(SystemExit):
        main("start", "e-2", "--request", str(request), "--effort", "medium")
    with pytest.raises(SystemExit):
        main("replay", "e-1", "1", "--effort", "medium")
    assert main("start", "e-3", "--request", str(request)) == 20
    assert "reasoning_effort" not in models[-1].bodies[0]
