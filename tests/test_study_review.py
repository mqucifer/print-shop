"""A finished study is put out for review, and a reviewed candidate goes to the queue
(mqucifer/print-shop#419).

The study is planted, finished: its `study.json`, `study.md` and each candidate's Orca project
and G-code as Orca and `load` would have left them, made up (`tests/sliced_fixtures.py`'s
G-code and project). The shop is `test_queue.py`'s, made up, its jobs folder and ledger in a
temporary folder. Nothing here reaches Orca, `load`, a model, a printer, a broker or the real
`~/print-shop`, and nothing is armed or started.
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from print_shop.env import RealFileRefused
from print_shop.ledger import Answer, Result, Symptom
from print_shop.orchestrator.kept import WaitingJobs, Waits
from print_shop.orchestrator.sending import Adding
from print_shop.study import review
from tests.sliced_fixtures import project_file, write_gcode
from tests.test_ledger import record
from tests.test_queue import GREY, Shop

STUDY = "study-20261201T000000Z-abc123"
PART = "made-up bracket"

#: A figure as `load` reads it, made up: a share of its limit.
FIGURE = {"what": "skin across its layers", "value": 6.0, "limit": 20.0, "unit": " MPa",
          "share": 0.3, "where": [1.0, 2.0, 3.0], "way": "across", "infill": True,
          "unchecked": False, "held": None, "words": "", "kind": "skin", "across": True,
          "cell": "", "name": ""}


def _candidate(study: Path, name: str, regions: bool) -> dict[str, str]:
    """A candidate's Orca project and G-code, where Orca leaves them."""
    folder = study / "candidates" / name
    project = project_file(folder, "regions.3mf" if regions else "part.3mf")
    gcode = write_gcode(folder / ("with" if regions else "without"), "plate_1.gcode")
    return {"project": str(project), "gcode": str(gcode)}


def _reading(name: str, said: str, files: dict[str, str], grams: float, verdict: str,
             share: float) -> dict[str, Any]:
    figure = {**FIGURE, "share": share, "value": 20.0 * share}
    passes = verdict == "OK" and share <= 1.0
    return {"candidate": {"name": name, "said": said, "why": ""},
            "sliced": {"grams": grams, "time_s": 5400, **files},
            "cases": [{"case": "standing", "verdict": verdict, "why": "", "figures": [figure]}],
            "error": "", "ruled_out": "", "skipped": "", "passes": passes}


def planted(tmp_path: Path, recommended: str | None = "c2") -> Path:
    """A finished study of a made-up part, as `settings_study.py run` leaves it."""
    study = tmp_path / "design-runs" / "made-up-run" / "studies" / "1-bracket"
    study.mkdir(parents=True)
    readings = [
        _reading("defaults", "the profile's own", _candidate(study, "defaults", False), 40.0,
                 "OK", 0.4),
        _reading("c2", "walls 3; region box round the hole: walls 4", _candidate(
            study, "c2", True), 34.5, "OK", 0.8),
        _reading("c3", "infill 10%", _candidate(study, "c3", False), 30.0, "FAIL", 1.4),
    ]
    plain = {"id": STUDY, "part": PART, "ended": "recommended" if recommended else "stopped",
             "recommended": recommended, "reason": "the lightest that passes standing",
             "readings": readings, "untried": ["a gap between c2 and c3's walls stayed open"],
             "disagree": []}
    (study / "study.json").write_text(json.dumps(plain))
    (study / "study.md").write_text(
        "| candidate | project |\n|---|---|\n"
        "| c2 | [regions.3mf](<candidates/c2/regions.3mf>) |\n"
        "| c3 | [part.3mf](<candidates/c3/part.3mf>) |\n")
    return study


def _script(monkeypatch: pytest.MonkeyPatch, shop: Shop | None = None) -> Any:
    path = Path(__file__).resolve().parents[1] / "scripts" / "settings_study.py"
    spec = importlib.util.spec_from_file_location("settings_study_review", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if shop is not None:
        # The made-up shop's queue and store, never the Mac's.
        monkeypatch.setattr(module, "WORK_DIR", shop.work)
        monkeypatch.setattr(module, "STORE_DIR", shop.store)
    return module


@pytest.fixture
def shop(tmp_path: Path) -> Iterator[Shop]:
    found = Shop(tmp_path)
    yield found
    found.ledger.close()


def _settings(shop: Shop) -> Path:
    path = shop.tmp / "settings.env"
    path.write_text(f"PRINT_SHOP_LEDGER={shop.ledger_path}\n")
    return path


# --------------------------------------------------------------------------
# Done when: a finished study is put out for review, and the person is told once
# --------------------------------------------------------------------------


def test_a_finished_study_is_put_out_for_review_and_the_person_told_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    study = planted(tmp_path)
    root, notices = tmp_path / "review", tmp_path / "design-runs" / "notices"
    script = _script(monkeypatch)
    script.hand_over(study, STUDY, root, notices)
    folder = root / "made-up-bracket" / STUDY
    assert sorted(p.name for p in folder.iterdir()) == [
        "README.md", "made-up-bracket-c2.gcode", "regions.3mf", "review.json", "study.md"]
    # What's put out is the candidate's own, byte for byte: what the study analysed.
    c2 = study / "candidates" / "c2"
    assert (folder / "regions.3mf").read_bytes() == (c2 / "regions.3mf").read_bytes()
    assert (folder / "made-up-bracket-c2.gcode").read_bytes() == \
        (c2 / "with" / "plate_1.gcode").read_bytes()
    # study.md's links still open each candidate's project, from the review folder.
    md = (folder / "study.md").read_text()
    assert "[part.3mf](<../../../design-runs/made-up-run/studies/1-bracket/candidates/c3/" \
        "part.3mf>)" in md, md
    for link in ("c2/regions.3mf", "c3/part.3mf"):
        assert (folder / "../../../design-runs/made-up-run/studies/1-bracket/candidates" /
                link).resolve().is_file()

    readme = (folder / "README.md").read_text()
    assert readme.startswith(f"# {PART}: settings study {STUDY}\n")
    assert "## Recommended: c2 (walls 3; region box round the hole: walls 4)" in readme
    assert "Why: the lightest that passes standing" in readme
    assert ("Sliced, it takes 34.5 g, 1 h 30 min; the profile's own settings take 40 g, "
            "1 h 30 min.") in readme
    assert f"`uv run python scripts/settings_study.py send {STUDY}`" in readme
    assert ("- **standing**: OK, its worst figure skin across its layers 16 MPa of 20 MPa, "
            "80% of its limit at (1, 2, 3), across [infill model]") in readme
    assert "- c3 (infill 10%): 30 g, 1 h 30 min; doesn't pass: standing FAIL" in readme
    assert "- c2 (walls 3; region box round the hole: walls 4) **(recommended)**" in readme
    assert "none yet checked against a print from this printer" in readme
    assert "- a gap between c2 and c3's walls stayed open" in readme

    line = (f"the settings study {STUDY} of {PART} is out for review in {folder}: c2 "
            f"recommended; `settings_study.py send {STUDY}` queues it")
    assert capsys.readouterr().out == line + "\n"
    told = notices.read_text().splitlines()
    assert len(told) == 1 and told[0].endswith(" " + line)
    assert json.loads((folder / "review.json").read_text())["notified_at"]

    # Put out again, as a restart would: it isn't told again.
    script.hand_over(study, STUDY, root, notices)
    assert capsys.readouterr().out == ""
    assert len(notices.read_text().splitlines()) == 1


def test_a_study_with_no_recommendation_says_so_and_puts_nothing_out_to_print(
    tmp_path: Path,
) -> None:
    study = planted(tmp_path, recommended=None)
    told: list[str] = []
    folder = review.put_out(study, STUDY, told.append, tmp_path / "review")
    assert sorted(p.name for p in folder.iterdir()) == ["README.md", "review.json", "study.md"]
    readme = (folder / "README.md").read_text()
    assert "## No recommendation" in readme and "It ended stopped, not by recommending." in readme
    assert told == [f"the settings study {STUDY} of {PART} is out for review in {folder}: it "
                    "recommended none"]
    with pytest.raises(ValueError, match="recommended none: name the candidate to send"):
        review.to_send(folder)


def _rewritten(study: Path, **changes: Any) -> None:
    plain = json.loads((study / "study.json").read_text())
    (study / "study.json").write_text(json.dumps({**plain, **changes}))


def test_a_recommendation_resting_on_a_joints_figure_says_it_was_read_solid(
    tmp_path: Path,
) -> None:
    """mqucifer/print-shop#420's review: study.json kept no `joint`, so the README never said a
    joint was read solid."""
    from print_shop.study.reading import Figure  # noqa: PLC0415

    study = planted(tmp_path)
    plain = json.loads((study / "study.json").read_text())
    joint = Figure("bar+post", 0.0, 0.0, "%", 0.6, joint=True, kind="joint", name="bar+post")
    plain["readings"][1]["cases"][0]["figures"] = [joint.plain()]
    (study / "study.json").write_text(json.dumps(plain))
    folder = review.put_out(study, STUDY, lambda _line: None, tmp_path / "review")
    readme = (folder / "README.md").read_text()
    assert "- **standing**: OK, its worst figure bar+post, at 60% of its limit" in readme
    assert "- Its joints were read solid, stronger than printed" in readme

    # A study written before `joint` was kept says it by the figure's kind.
    older = {k: v for k, v in joint.plain().items() if k != "joint"}
    plain["readings"][1]["cases"][0]["figures"] = [older]
    (study / "study.json").write_text(json.dumps(plain))
    folder = review.put_out(study, "study-older", lambda _line: None, tmp_path / "review")
    assert "- Its joints were read solid" in (folder / "README.md").read_text()


def test_a_case_resting_on_the_corner_rule_is_marked_whatever_its_worst_figure(
    tmp_path: Path,
) -> None:
    """mqucifer/print-shop#449's cold review: the README named only the worst figure, so a case
    whose verdict rests on `load`'s corner rule, its worst figure elsewhere, wasn't marked; it
    is, as the table's cell is."""
    study = planted(tmp_path)
    plain = json.loads((study / "study.json").read_text())
    plain["readings"][1]["cases"][0]["cornered"] = ["bracket"]
    (study / "study.json").write_text(json.dumps(plain))
    folder = review.put_out(study, STUDY, lambda _line: None, tmp_path / "review")
    readme = (folder / "README.md").read_text()
    assert "- **standing**: OK, by the corner rule, its worst figure skin across" in readme
    # And where none rests on it, nothing's said of it.
    plain["readings"][1]["cases"][0].pop("cornered")
    (study / "study.json").write_text(json.dumps(plain))
    folder = review.put_out(study, "study-plain", lambda _line: None, tmp_path / "review")
    assert "corner rule" not in (folder / "README.md").read_text()


def test_the_model_recommending_none_is_said_plainly(tmp_path: Path) -> None:
    """mqucifer/print-shop#420's review: `recommend none` ends it "recommended", with no
    candidate, and the README read "The study ended recommended"."""
    study = planted(tmp_path, recommended=None)
    _rewritten(study, ended="recommended", reason="none passes standing within the limits")
    told: list[str] = []
    folder = review.put_out(study, STUDY, told.append, tmp_path / "review")
    readme = (folder / "README.md").read_text()
    assert ("The study recommended none: none passes standing within the limits. Nothing is put "
            "out to print") in readme
    assert "ended recommended" not in readme
    assert sorted(p.name for p in folder.iterdir()) == ["README.md", "review.json", "study.md"]
    assert told == [f"the settings study {STUDY} of {PART} is out for review in {folder}: it "
                    "recommended none"]


def test_a_study_whose_reads_mostly_failed_says_so_plainly(tmp_path: Path) -> None:
    """mqucifer/print-shop#467: a study whose first read as printed dumped core on a remote
    host, whose other candidates' reads found no host, said only "recommended none". Its README
    says most of its reads failed: how many ran and where, which host and exit each that gave
    no answer had, and why the rest weren't run; and the person is told so in the one line."""
    study = planted(tmp_path, recommended=None)
    plain = json.loads((study / "study.json").read_text())
    crashed = {"case": "standing", "verdict": "NO ANSWER", "host": "spark", "figures": [],
               "why": "the bench saved no reply (exit 139 on spark): timeout: the monitored "
                      "command dumped core"}
    plain["readings"][0]["cases"] = [crashed]
    for reading in plain["readings"][1:]:
        reading["cases"] = []
        reading["error"] = ("not read: no host could take its standing: no host that states "
                            "a load's memory of 12288 MiB takes it: each is down")
    plain["solid"] = {"cases": [{"case": "standing", "verdict": "OK", "host": "here",
                                 "why": "", "figures": []}]}
    plain["budget"] = "here, one job at a time. spark took no more jobs: it failed one"
    plain.update(ended="recommended", reason="no candidate was read")
    (study / "study.json").write_text(json.dumps(plain))
    told: list[str] = []
    folder = review.put_out(study, STUDY, told.append, tmp_path / "review")
    readme = (folder / "README.md").read_text()
    assert ("## Most of its reads failed\n\nOf its reads under its load cases, 2 ran (1 here, 1 on "
            "spark): 1 answered, and 1 gave NO ANSWER. 2 more weren't run, as no host took "
            "them. What the study ended with rests on reads that failed, not on candidates that "
            "did.") in readme, readme
    assert ("- NO ANSWER on spark: the bench saved no reply (exit 139 on spark): timeout: the "
            "monitored command dumped core\n") in readme
    assert ("- 2 × not run: not read: no host could take its standing: no host that states a "
            "load's memory of 12288 MiB takes it: each is down\n") in readme
    assert "Where its reads went: here, one job at a time. spark took no more jobs" in readme
    assert readme.index("## Most of its reads failed") < readme.index("## Predicted")
    assert told == [f"the settings study {STUDY} of {PART} is out for review in {folder}: it "
                    "recommended none, but most of its reads failed: its README says how"]


@pytest.mark.parametrize("candidates", [3, 4])
@pytest.mark.parametrize("cases_kept", [True, False])
def test_a_candidates_reads_no_host_took_count_once_a_case(
    candidates: int, cases_kept: bool,
) -> None:
    """mqucifer/print-shop#474's review: a candidate whose reads no host took keeps only its
    first case's why, none of its cases, so it was counted as one read. Three cases answered and
    three candidates' three cases each untaken said nothing; it's most of them, nine. By the
    study's cases where it keeps them, else by the most any read has."""
    names = ["standing", "pushed", "lifted"]
    answered = [{"case": n, "verdict": "OK", "host": "here", "why": "", "figures": []}
                for n in names]
    untaken = ("not read: no host could take its standing: no host that states a load's memory "
               "of 12288 MiB takes it: each is down")
    readings = [{"candidate": {"name": "defaults"}, "cases": answered, "error": ""}] + [
        {"candidate": {"name": f"c{k}"}, "cases": [], "error": untaken}
        for k in range(candidates)]
    plain: dict[str, Any] = {"readings": readings, **({"cases": names} if cases_kept else {})}
    said = "\n".join(review.failed_reads(plain))
    assert (f"3 ran (3 here): 3 answered, and 0 gave NO ANSWER. {3 * candidates} more weren't "
            "run, as no host took them.") in said, said
    assert f"- {candidates} × a candidate's 3 reads not run: {untaken}" in said


def test_a_study_whose_reads_mostly_answered_says_nothing_of_failing(tmp_path: Path) -> None:
    """One read of three with no answer isn't most: nothing's said beyond its own case."""
    study = planted(tmp_path)
    plain = json.loads((study / "study.json").read_text())
    plain["readings"][2]["cases"][0].update(verdict="NO ANSWER", why="it met its memory")
    (study / "study.json").write_text(json.dumps(plain))
    assert not review.failed_reads(plain)
    told: list[str] = []
    folder = review.put_out(study, STUDY, told.append, tmp_path / "review")
    assert "Most of its reads failed" not in (folder / "README.md").read_text()
    assert "failed" not in told[0]


def test_a_notices_file_that_cant_be_written_is_said_once_and_the_person_told_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """mqucifer/print-shop#420's review: a failed append told the person again that the study
    couldn't be put out, and raised out of the study after the ledger kept it."""
    study = planted(tmp_path)
    notices = tmp_path / "not-a-file"
    notices.mkdir()
    root = tmp_path / "review"
    _script(monkeypatch).hand_over(study, STUDY, root, notices)
    folder = root / "made-up-bracket" / STUDY
    said = capsys.readouterr()
    assert said.out == (f"the settings study {STUDY} of {PART} is out for review in {folder}: "
                        f"c2 recommended; `settings_study.py send {STUDY}` queues it\n")
    assert said.err.startswith(f"the line above couldn't be added to {notices}: ")
    assert said.err.count("\n") == 1 and "couldn't be put out" not in said.err
    assert json.loads((folder / "review.json").read_text())["notified_at"]


def test_a_study_that_cant_be_put_out_still_tells_the_person_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    study = planted(tmp_path)
    (study / "candidates" / "c2" / "with" / "plate_1.gcode").unlink()
    _script(monkeypatch).hand_over(study, STUDY, tmp_path / "review", None)
    out = capsys.readouterr().out
    assert out.startswith(f"the settings study {STUDY} ended, in {study}, and couldn't be put "
                          "out for review: c2's G-code isn't there")
    assert out.count("\n") == 1


def test_the_real_review_folder_is_refused_under_tests(tmp_path: Path) -> None:
    with pytest.raises(RealFileRefused):
        review.put_out(planted(tmp_path), STUDY, print)


def test_the_worker_tells_its_roots_notices(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A queued study's worker gives the study its root's notices file, which the operator
    relays, beside its own log."""
    from print_shop.rounds.ledger import DesignLedger  # noqa: PLC0415
    from print_shop.study import orders  # noqa: PLC0415
    from tests.test_study_orders import _furniture_run, _worker  # noqa: PLC0415

    folder, ledger = _furniture_run(tmp_path)
    orders.on_approval(folder, ledger, "on approval by sponsor")
    script = _worker(monkeypatch)
    ran: list[list[str]] = []

    def study(words: list[str]) -> int:
        ran.append(words)
        return 0

    script.work(tmp_path, DesignLedger(tmp_path / "ledger.sqlite"), once=True, run_study=study)
    words = ran[0]
    assert words[words.index("--notices") + 1] == str(tmp_path / "notices")


# --------------------------------------------------------------------------
# Done when: a reviewed candidate is queued as it was analysed, with the study's id, and the
# print's row keeps it
# --------------------------------------------------------------------------


def test_send_queues_the_recommended_candidates_own_files_with_the_studys_id(
    shop: Shop, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    study = planted(shop.tmp)
    root = shop.tmp / "review"
    script = _script(monkeypatch, shop)
    review.put_out(study, STUDY, lambda _line: None, root)
    monkeypatch.setenv("PRINT_AGENT_ALLOW_HARDWARE", "1")
    assert script.main(["send", STUDY, "--review", str(root), "--spool", str(GREY),
                        "--settings", str(_settings(shop))]) == 0
    said = capsys.readouterr().out
    assert "sending ignores it: nothing is armed, approved or started" in said
    assert (f"with the note 'from the settings study {STUDY} of {PART}: candidate c2, the one it "
            "recommended; passes every load case'") in said
    assert "its objects' overrides: from the project regions.3mf, as given" in said
    assert f"from the settings study {STUDY}: the print's row keeps its id" in said
    assert "Nothing was prepared, approved, armed or started by sending." in said

    jobs = WaitingJobs(shop.work / "jobs.sqlite").all()
    assert [(j.part, j.waits, j.spool_id) for j in jobs] == [
        ("made-up-bracket-c2.gcode", Waits.SENT, GREY)]
    job = jobs[0]
    sliced = job.state()["sliced"]
    assert sliced.study == STUDY
    assert sliced.file.overrides_from.startswith("the project regions.3mf")
    # The queue's copy is the G-code that was put out, never sliced again.
    folder = root / "made-up-bracket" / STUDY
    sent = shop.work / job.job_id / "sent"
    assert (sent / "made-up-bracket-c2.gcode").read_bytes() == \
        (folder / "made-up-bracket-c2.gcode").read_bytes()
    assert (sent / "regions.3mf").read_bytes() == (folder / "regions.3mf").read_bytes()

    # The outcome is recorded on the print's row, which keeps the study's id beside it.
    printed = record(job.job_id).model_copy(update={"sliced": sliced.record()})
    shop.ledger.record_start_requested(printed)
    shop.ledger.record_started(job.job_id)
    shop.ledger.record_ended(job.job_id, 9)
    shop.ledger.record_answer(job.job_id, Answer(result=Result.SUCCESS, symptom=Symptom.NONE))
    row = shop.ledger.get(job.job_id)
    assert row is not None and row.result is Result.SUCCESS
    assert row.sliced is not None and row.sliced.study == STUDY
    assert row.sliced.lines()[0] == f"from the settings study {STUDY}"
    with sqlite3.connect(shop.ledger_path) as db:
        assert db.execute("SELECT study_id FROM sliced_prints WHERE job_id = ?",
                          (job.job_id,)).fetchone() == (STUDY,)


def test_send_takes_another_candidate_from_the_study_saying_what_it_found(
    shop: Shop, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    study = planted(shop.tmp)
    root = shop.tmp / "review"
    folder = review.put_out(study, STUDY, lambda _line: None, root)
    script = _script(monkeypatch, shop)
    # By its review folder, as well as by its id.
    assert script.main(["send", str(folder), "--candidate", "c3", "--spool", str(GREY),
                        "--settings", str(_settings(shop))]) == 0
    said = capsys.readouterr().out
    assert ("candidate c3, not the one it recommended (c2); doesn't pass: standing FAIL") in said
    job = WaitingJobs(shop.work / "jobs.sqlite").all()[0]
    assert job.part == "plate_1.gcode" and job.state()["sliced"].study == STUDY
    assert (shop.work / job.job_id / "sent" / "plate_1.gcode").read_bytes() == \
        (study / "candidates" / "c3" / "without" / "plate_1.gcode").read_bytes()
    assert (shop.work / job.job_id / "sent" / "part.3mf").is_file()


def test_send_refuses_a_put_out_file_that_changed_and_a_candidate_that_isnt(
    shop: Shop, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    study = planted(shop.tmp)
    root = shop.tmp / "review"
    folder = review.put_out(study, STUDY, lambda _line: None, root)
    script = _script(monkeypatch, shop)
    settings = str(_settings(shop))
    assert script.main(["send", STUDY, "--review", str(root), "--candidate", "c9",
                        "--settings", settings]) == 2
    assert "the study has no candidate c9: it has defaults, c2, c3" in capsys.readouterr().err
    assert script.main(["send", "study-none", "--review", str(root),
                        "--settings", settings]) == 2
    assert f"no settings study study-none is out for review in {root}" in capsys.readouterr().err
    gcode = folder / "made-up-bracket-c2.gcode"
    gcode.write_text(gcode.read_text() + "; edited by hand\n")
    assert script.main(["send", STUDY, "--review", str(root), "--settings", settings]) == 2
    assert ("made-up-bracket-c2.gcode changed since it was put out for review, so it isn't what "
            "the study analysed") in capsys.readouterr().err
    assert WaitingJobs(shop.work / "jobs.sqlite").all() == []


def test_a_part_cant_be_sent_as_a_studys(shop: Shop) -> None:
    from print_shop.orchestrator.sending import send  # noqa: PLC0415

    done = send([Adding(shop.part("lid"), study=STUDY)], by="a test", note="",
                workdir=shop.work, ledger_path=shop.ledger_path,
                profiles_for=lambda *_: pytest.fail("nothing is sliced"), sliced_for=None)
    assert done.refused == ["lid.stl: a settings study's candidate is sent as its G-code, as it "
                            "was analysed: a part is sliced here"]
