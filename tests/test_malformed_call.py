"""A malformed tool call's 500 is the model's bad reply, made again, not the server down
(mqucifer/print-shop#501).

Every response here is made up: fake transports and streams, and no call reaches the proxy or the
model. The bodies are shaped as LiteLLM's log of a real refusal shows one, with SGLang's words.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from print_shop.expert.client import LLMConfig, chat_with_tools
from print_shop.expert.malformed import (
    KINDS,
    MALFORMED_RETRIES,
    NOTES,
    Malformed,
    in_body,
    in_error,
    note,
    with_note,
)
from print_shop.rounds import after_action, send, transcript
from print_shop.rounds.ledger import DesignLedger
from print_shop.rounds.records import Recorder
from print_shop.rounds.run import summarise
from print_shop.rounds.session import Limits, Session
from print_shop.setup.loop import PrintLoop
from print_shop.setup.loop import run as loop_run
from print_shop.setup.model import propose_by_model
from print_shop.setup.proposal import Ending, Proposal
from print_shop.setup.review import render
from print_shop.setup.suggest import didnt_come, suggested, waited
from tests.rounds_fakes import stream_of
from tests.test_print_loop import Model, _part
from tests.test_review import _request

#: What the server said, after LiteLLM's own prefix: words that must never reach a record.
REASON = "text outside a parameter SECRET-WORDS"


def litellm(words: str, kind: str | None = None) -> dict[str, Any]:
    """A 500's body as LiteLLM passes the server's on: its own prefix, and the type where kept."""
    return {"error": {
        "message": f"litellm.InternalServerError: InternalServerError: OpenAIException - {words}"
                   ". Received Model Group=crew-code-think",
        "type": kind, "param": None, "code": "500"}}


MALFORMED = litellm(f"Malformed Qwen4 tool call: {REASON}")
INCOMPLETE = litellm("Incomplete Qwen4 tool call: the output ended inside a parameter SECRET-WORDS")
PLAIN = litellm("Connection to the model server was reset SECRET-WORDS")


# What's read as one, and what isn't


@pytest.mark.parametrize(("status", "body", "kind"), [
    (500, MALFORMED, "malformed_tool_call"),
    (500, INCOMPLETE, "incomplete_tool_call"),
    (500, litellm("the server's own words", "incomplete_tool_call"), "incomplete_tool_call"),
    (500, {"object": "error", "message": f"Malformed Qwen4 tool call: {REASON}", "code": 500},
     "malformed_tool_call"),
    (500, f"Internal Server Error: Malformed Qwen4 tool call: {REASON}", "malformed_tool_call"),
    (500, PLAIN, None),
    (500, "Internal Server Error", None),
    (502, MALFORMED, None),
    (503, INCOMPLETE, None),
    (500, [MALFORMED], None),
])
def test_a_500_naming_a_broken_tool_call_is_read_by_its_kind(
    status: int, body: Any, kind: str | None,
) -> None:
    text = body if isinstance(body, str) else json.dumps(body)
    assert in_body(status, text.encode()) == kind
    assert in_body(status, text) == kind


@pytest.mark.parametrize(("error", "kind"), [
    ({"message": f"Malformed Qwen4 tool call: {REASON}", "code": 500}, "malformed_tool_call"),
    ({"type": "malformed_tool_call", "message": "anything"}, "malformed_tool_call"),
    (f"Incomplete Qwen4 tool call: {REASON}", "incomplete_tool_call"),
    ({"message": "the model is loading", "code": 503}, None),
    ({"message": "a tool call was malformed qwen4"}, None),
    (None, None),
    (500, None),
])
def test_an_error_object_is_read_by_its_type_or_the_servers_words(error: Any, kind: Any) -> None:
    assert in_error(error) == kind


def test_a_malformed_reply_says_only_its_kind() -> None:
    said = str(Malformed("incomplete_tool_call"))
    assert "incomplete_tool_call" in said
    assert isinstance(Malformed("x"), RuntimeError), "a caller that catches any failure still does"


# The rounds' sender


def sender(*answers: httpx.Response) -> send.Sender:
    left = list(answers)
    return send.Sender("k", transport=httpx.MockTransport(lambda _: left.pop(0)))


def tool_stream(name: str = "stop") -> bytes:
    call = {"index": 0, "id": "c", "function": {"name": name, "arguments": "{}"}}
    return stream_of(
        {"id": "r", "choices": [{"delta": {"tool_calls": [call]}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        {"usage": {"prompt_tokens": 5, "completion_tokens": 3}, "choices": []},
    )


@pytest.mark.parametrize(("body", "kind"), [
    (MALFORMED, "malformed_tool_call"), (INCOMPLETE, "incomplete_tool_call"),
])
def test_the_sender_reads_a_500_naming_a_broken_tool_call(body: Any, kind: str) -> None:
    with pytest.raises(Malformed) as caught:
        sender(httpx.Response(500, json=body))({"messages": []})
    assert caught.value.kind == kind
    assert "SECRET" not in str(caught.value)


def test_the_sender_leaves_a_plain_500_and_any_other_5xx_as_they_were() -> None:
    for status, body in ((500, PLAIN), (502, MALFORMED), (503, INCOMPLETE)):
        with pytest.raises(httpx.HTTPStatusError) as caught:
            sender(httpx.Response(status, json=body))({"messages": []})
        assert not isinstance(caught.value, Malformed)
        assert caught.value.response.status_code == status
        assert "SECRET" not in str(caught.value)


@pytest.mark.parametrize(("error", "kind"), [
    ({"message": f"Malformed Qwen4 tool call: {REASON}", "code": 500}, "malformed_tool_call"),
    ({"message": "Incomplete Qwen4 tool call: the output ended inside a parameter", "code": 500,
      "type": "incomplete_tool_call"}, "incomplete_tool_call"),
])
def test_the_sender_reads_an_error_event_inside_the_stream(
    tmp_path: Path, error: dict[str, Any], kind: str,
) -> None:
    started = {"index": 0, "id": "c", "function": {"name": "write", "arguments": '{"pa'}}
    body = stream_of(
        {"id": "r", "choices": [{"delta": {"tool_calls": [started]}}]},
        {"error": error},
        {"choices": [{"delta": {"content": "never read"}}]},
    )
    send_ = sender(httpx.Response(200, content=body))
    send_.keep_stream(tmp_path / "streams" / "1.jsonl")
    with pytest.raises(Malformed) as caught:
        send_({"messages": []})
    assert caught.value.kind == kind
    assert "SECRET" not in str(caught.value)
    kept = (tmp_path / "streams" / "1.jsonl").read_text()
    assert '"{\\"pa"' in kept, "what had come is on the disk, the file closed"


def test_any_other_error_event_in_the_stream_reads_as_before() -> None:
    body = stream_of({"error": {"message": "the model is loading", "code": 503}},
                     {"choices": [{"delta": {"content": "hi"}, "finish_reason": "stop"}]})
    got = sender(httpx.Response(200, content=body))({"messages": []})
    assert got["choices"][0]["message"]["content"] == "hi"


# A design run's session


def no_wait(_: float) -> None:
    pytest.fail("a broken tool call isn't waited on")


def session(tmp_path: Path, send_: Any, sleep: Any = no_wait, **limits: Any) -> Session:
    from tests.test_rounds import Echo  # noqa: PLC0415 - the rounds' own fake tools

    s = Session(tools=Echo(), send=send_, alias="crew-code-think",
                events=tmp_path / "events.jsonl", limits=Limits(**limits), sleep=sleep)
    s.begin({"role": "system", "content": "sys"}, {"role": "user", "content": "go"})
    return s


def events(s: Session, kind: str) -> list[dict[str, Any]]:
    return [e for e in transcript.events_of(s.events) if e["kind"] == kind]


def test_a_broken_tool_call_is_made_again_and_each_is_recorded_by_kind(tmp_path: Path) -> None:
    incomplete = stream_of({"error": {"message": "Incomplete Qwen4 tool call: x", "code": 500}})
    s = session(tmp_path, sender(httpx.Response(500, json=MALFORMED),
                                 httpx.Response(200, content=incomplete),
                                 httpx.Response(200, content=tool_stream())))
    assert s.go().name == "blocked", "the third try's answer is the call's"
    found = events(s, "malformed_call")
    assert [(e["n"], e["type"], e["malformed"], e["again"]) for e in found] == [
        (1, "malformed_tool_call", 1, True), (1, "incomplete_tool_call", 2, True)]
    assert events(s, "call_retry") == [], "the server wasn't down"
    assert [e["n"] for e in events(s, "call")] == [1]
    assert "SECRET" not in s.events.read_text()


def test_past_its_limit_a_broken_tool_call_is_the_models_ending(tmp_path: Path) -> None:
    s = session(tmp_path, sender(*[httpx.Response(500, json=MALFORMED)] * 3), malformed_retries=2)
    ending = s.go()
    assert ending.name == "malformed_call", "the model's, never call_failed"
    assert ending.said == {"error": "Malformed", "type": "malformed_tool_call", "malformed": 3}
    assert [e["again"] for e in events(s, "malformed_call")] == [True, True, False]
    assert "SECRET" not in s.events.read_text()
    state: dict[str, Any] = {
        "ending": "malformed_call", "stop": None, "harness": [], "asks": 0, "picks": {},
        "questions": 0, "restarts": 0, "round": 0, "tweak": None}
    (tmp_path / "state.json").write_text(json.dumps(state))
    assert summarise(tmp_path)["malformed_calls"] == {"malformed_tool_call": 3}


def test_the_default_limit_is_the_shared_one(tmp_path: Path) -> None:
    assert Limits().malformed_retries == MALFORMED_RETRIES
    s = session(tmp_path, sender(*[httpx.Response(500, json=INCOMPLETE)] * (MALFORMED_RETRIES + 1)))
    assert s.go().name == "malformed_call"
    assert len(events(s, "malformed_call")) == MALFORMED_RETRIES + 1


def test_a_plain_500_is_still_the_servers(tmp_path: Path) -> None:
    plain = [httpx.Response(500, json=PLAIN)] * 2
    s = session(tmp_path, sender(*plain), sleep=lambda _: None, call_retries=1)
    ending = s.go()
    assert (ending.name, ending.said["status"]) == ("call_failed", 500)
    assert len(events(s, "call_retry")) == 1 and events(s, "malformed_call") == []


def test_the_ledger_counts_each_by_kind(tmp_path: Path) -> None:
    ledger = DesignLedger(tmp_path / "ledger.sqlite")
    ledger.run_started("r", request_sha="s", events="e", harness_commit="c", skills_sha="k",
                       image="i", image_id="d", alias="a", limits={"calls": 1})
    Recorder(ledger, "r", []).feed_all([
        {"kind": "request", "n": 1, "from": 0, "append": []},
        {"kind": "malformed_call", "n": 1, "type": "malformed_tool_call", "malformed": 1,
         "again": True, "t": "2026-12-04T00:00:00+00:00"},
        {"kind": "malformed_call", "n": 1, "type": "incomplete_tool_call", "malformed": 2,
         "again": False},
        {"kind": "ended", "name": "malformed_call", "said": {"type": "incomplete_tool_call"}},
    ])
    rows = ledger.rows("SELECT kind, name, at_call, said FROM timeline WHERE run='r' "
                       "AND kind='malformed_call' ORDER BY seq")
    assert [(r["name"], r["at_call"], json.loads(r["said"])) for r in rows] == [
        ("malformed_tool_call", 1, {"malformed": 1, "again": True}),
        ("incomplete_tool_call", 1, {"malformed": 2, "again": False}),
    ]
    said = after_action.index(ledger, "r")
    assert ("(before call 2: call 1 came back as a broken tool call, malformed_tool_call, which "
            "the server refused, made again)") in said
    assert ("(before call 2: call 1 came back as a broken tool call, incomplete_tool_call, which "
            "the server refused, past its tries again: malformed_call)") in said


def test_the_count_is_the_calls_and_a_retry_between_doesnt_reset_it(tmp_path: Path) -> None:
    s = session(tmp_path, sender(httpx.Response(500, json=MALFORMED),
                                 httpx.Response(503, json=PLAIN),
                                 httpx.Response(500, json=INCOMPLETE)),
                sleep=lambda _: None, malformed_retries=1)
    ending = s.go()
    assert ending.said == {"error": "Malformed", "type": "incomplete_tool_call", "malformed": 2}
    assert len(events(s, "call_retry")) == 1


def seen_sender(seen: list[dict[str, Any]], *answers: httpx.Response) -> send.Sender:
    """`sender`, keeping each request's body as it went on the wire."""
    left = list(answers)

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return left.pop(0)

    return send.Sender("k", transport=httpx.MockTransport(answer))


def note_of(kind: str) -> dict[str, str]:
    return {"role": "user", "content": NOTES[kind]}


def test_the_notes_words_sit_in_one_place_one_for_each_kind() -> None:
    assert tuple(NOTES) == KINDS
    assert "outside its <parameter=...> tags" in NOTES["malformed_tool_call"]
    assert "ended inside a tool call" in NOTES["incomplete_tool_call"]
    assert note("a_kind_sglang_names_later") == NOTES["malformed_tool_call"]
    history = [{"role": "user", "content": "go"}]
    assert with_note(history, None) is history
    assert with_note(history, "incomplete_tool_call") == [*history, note_of("incomplete_tool_call")]
    assert history == [{"role": "user", "content": "go"}], "the history itself never holds it"


def test_each_try_again_carries_the_note_for_its_kind_and_only_that_try(tmp_path: Path) -> None:
    """mqucifer/print-shop#505: the note is after the history on the tries after a broken call,
    never in the conversation, nor in the request the record keeps; each is an event by kind."""
    seen: list[dict[str, Any]] = []
    s = session(tmp_path, seen_sender(seen, httpx.Response(500, json=MALFORMED),
                                      httpx.Response(500, json=INCOMPLETE),
                                      httpx.Response(200, content=tool_stream("read")),
                                      httpx.Response(200, content=tool_stream())))
    assert s.go().name == "blocked"
    first, second, third, after = (body["messages"] for body in seen)
    assert second == [*first, note_of("malformed_tool_call")]
    assert third == [*first, note_of("incomplete_tool_call")]
    notes = list(NOTES.values())  # a picture's content is a list, so not looked up by hash
    assert after[: len(first)] == first and len(after) > len(first)
    assert all(m.get("content") not in notes for m in after), "the next call carries none"
    assert all(m.get("content") not in notes for m in s.messages)
    assert [(e["n"], e["type"], e["malformed"]) for e in events(s, "malformed_note")] == [
        (1, "malformed_tool_call", 1), (1, "incomplete_tool_call", 2)]
    assert not any(note in json.dumps(e) for e in events(s, "request") for note in notes)
    assert transcript.rebuild(s.events, 1)["messages"] == first, "a replay's call 1 has no note"
    assert all(m.get("content") not in notes for m in transcript.conversation(s.events))


def test_a_retry_between_keeps_the_note_as_the_model_wasnt_told(tmp_path: Path) -> None:
    seen: list[dict[str, Any]] = []
    s = session(tmp_path, seen_sender(seen, httpx.Response(500, json=MALFORMED),
                                      httpx.Response(503, json=PLAIN),
                                      httpx.Response(200, content=tool_stream())),
                sleep=lambda _: None)
    assert s.go().name == "blocked"
    first, *again = (body["messages"] for body in seen)
    assert again == [[*first, note_of("malformed_tool_call")]] * 2
    assert len(events(s, "malformed_note")) == 2 and len(events(s, "call_retry")) == 1


def test_past_its_limit_no_note_is_sent(tmp_path: Path) -> None:
    seen: list[dict[str, Any]] = []
    s = session(tmp_path, seen_sender(seen, *[httpx.Response(500, json=INCOMPLETE)] * 2),
                malformed_retries=1)
    assert s.go().name == "malformed_call"
    assert len(seen) == 2 and seen[1]["messages"][-1] == note_of("incomplete_tool_call")
    assert len(events(s, "malformed_note")) == 1


def test_each_try_starts_its_stream_file_fresh(tmp_path: Path) -> None:
    """A refused try's pieces are neither mixed with the next try's nor left behind."""
    started = {"index": 0, "id": "a", "function": {"name": "write", "arguments": '{"REFUSED'}}
    refused = stream_of({"id": "r", "choices": [{"delta": {"tool_calls": [started]}}]},
                        {"error": {"message": "Malformed Qwen4 tool call: x", "code": 500}})
    cut = {"index": 0, "id": "b", "function": {"name": "write", "arguments": '{"SECOND'}}
    second = stream_of({"id": "r", "choices": [{"delta": {"tool_calls": [cut]},
                                                "finish_reason": "length"}]})
    plain = stream_of({"choices": [{"delta": {"content": "hi"}, "finish_reason": "stop"}]})
    target = tmp_path / "streams" / "1.jsonl"
    send_ = sender(httpx.Response(200, content=refused), httpx.Response(200, content=second),
                   httpx.Response(200, content=refused), httpx.Response(200, content=plain))
    send_.keep_stream(target)
    with pytest.raises(Malformed):
        send_({"messages": []})
    got = send_({"messages": []})
    kept = target.read_text()
    assert "SECOND" in kept and "REFUSED" not in kept
    assert got["stream"]["kept"] == "streams/1.jsonl"
    with pytest.raises(Malformed):
        send_({"messages": []})
    send_({"messages": []})
    assert not target.exists(), "a try with no tool call leaves no refused try's file"


@pytest.mark.parametrize("why", [
    "the model wrote a broken tool call (malformed_tool_call), which the server refused, "
    "4 times running",
])
def test_a_malformed_proposal_is_an_ending_of_its_own_beside_a_review(why: str) -> None:
    found = suggested(Proposal(model=f"malformed: {why}", call={"malformed": ["x"]}),
                      (0.0, 0.0, 0.0))
    assert found.ending is Ending.MALFORMED and found.proposed == ()
    assert didnt_come(found) == (
        f"The model's settings didn't come: its reply was malformed, after "
        f"{waited(found.seconds)} ({why}). These are the settings without it.")


# The expert client, which the study and the setup loops call through


@pytest.fixture
def fake_proxy(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Response]:
    """The client's connections answered from a list, in turn: nothing leaves the process."""
    answers: list[httpx.Response] = []
    real = httpx.Client

    def made(**kwargs: Any) -> httpx.Client:
        return real(transport=httpx.MockTransport(lambda _: answers.pop(0)), **kwargs)

    monkeypatch.setattr(httpx, "Client", made)
    return answers


CONFIG = LLMConfig(api_key=SecretStr("k"))


@pytest.mark.parametrize("answer", [
    httpx.Response(500, json=MALFORMED),
    httpx.Response(200, content=stream_of(
        {"error": {"message": f"Malformed Qwen4 tool call: {REASON}", "code": 500}})),
])
def test_the_expert_client_reads_it_as_the_status_and_in_the_stream(
    fake_proxy: list[httpx.Response], answer: httpx.Response,
) -> None:
    fake_proxy.append(answer)
    with pytest.raises(Malformed) as caught:
        chat_with_tools(CONFIG, [], [], answer_chars=1000)
    assert caught.value.kind == "malformed_tool_call" and "SECRET" not in str(caught.value)


def test_the_expert_client_leaves_any_other_failure_as_it_was(
    fake_proxy: list[httpx.Response],
) -> None:
    fake_proxy.append(httpx.Response(502, json=MALFORMED))
    with pytest.raises(RuntimeError) as caught:
        chat_with_tools(CONFIG, [], [], answer_chars=1000)
    assert not isinstance(caught.value, Malformed)
    assert "LLM endpoint returned 502" in str(caught.value)


# The setup loop and its proposal


class Broken(Model):
    """The print loop's model, broken this many times first."""

    def __init__(self, broken: int, *turns: Any, kind: str = "malformed_tool_call") -> None:
        super().__init__(*turns)
        self.broken = broken
        self.kind = kind
        #: What each broken try was shown.
        self.refused: list[list[dict[str, Any]]] = []

    def __call__(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Any:
        if self.broken:
            self.broken -= 1
            self.refused.append(list(messages))
            raise Malformed(self.kind)
        return super().__call__(messages, tools)


PROPOSE = [("propose", {"rotation": [0, 0, 0], "settings": [], "reasoning": "x"})]
LOOK: list[tuple[str, dict[str, Any]]] = [("orca_setting", {})]


def test_the_setup_loop_asks_again_after_a_broken_tool_call(tmp_path: Path) -> None:
    found = loop_run(PrintLoop(chat=Broken(2, PROPOSE), person=lambda q: "no"), _part(tmp_path))
    assert found.proposed
    assert [c.result for c in found.calls[:2]] == [
        "malformed tool call: malformed_tool_call, asked again with a note"] * 2


def test_the_setup_loops_try_again_carries_the_note_and_its_history_doesnt(tmp_path: Path) -> None:
    """mqucifer/print-shop#505: the setup loop's try after a broken call has the note for its
    kind after the history; the turn after the model answered has none."""
    chat = Broken(1, LOOK, PROPOSE, kind="incomplete_tool_call")
    found = loop_run(PrintLoop(chat=chat, person=lambda q: "no"), _part(tmp_path))
    assert found.proposed
    (history,) = chat.refused
    noted, after = chat.shown
    assert noted == [*history, note_of("incomplete_tool_call")]
    assert after[: len(history)] == history
    assert all(m.get("content") not in NOTES.values() for m in after)


def test_past_its_limit_the_setup_loop_ends_on_the_models_bad_reply(tmp_path: Path) -> None:
    loop = PrintLoop(chat=Broken(9, PROPOSE), person=lambda q: "no", malformed_retries=1)
    found = loop_run(loop, _part(tmp_path))
    assert found.ended == ("the model's tool call was malformed 2 times running "
                           "(malformed_tool_call): its own bad reply")
    assert "couldn't be reached" not in found.ended and found.model_calls == 2


def test_the_proposal_asks_again_and_keeps_each_kind(tmp_path: Path) -> None:
    """Each try again carries the last kind's note after the prompt, and the proposal keeps the
    kinds noted (mqucifer/print-shop#505)."""
    part = _part(tmp_path)
    tries: list[str] = []
    broken = ["malformed_tool_call", "incomplete_tool_call"]

    def ask(system: str, user: str, shape: dict[str, Any]) -> dict[str, Any]:
        tries.append(user)
        if broken:
            raise Malformed(broken.pop(0))
        return {"reasoning": "r", "changes": [], "design_notes": [], "_call": {"seconds": 1.0}}

    made = propose_by_model(part.facts, part.skill, ask, "m")
    assert made.model == "m" and len(tries) == 3
    assert made.call == {"seconds": 1.0,
                         "malformed": ["malformed_tool_call", "incomplete_tool_call"],
                         "noted": ["malformed_tool_call", "incomplete_tool_call"]}
    asked, *again = tries
    assert again == [f"{asked}\n\n{NOTES['malformed_tool_call']}",
                     f"{asked}\n\n{NOTES['incomplete_tool_call']}"]
    assert all(n not in asked for n in NOTES.values())


def test_past_its_limit_the_proposal_says_the_models_reply_was_malformed(tmp_path: Path) -> None:
    part = _part(tmp_path)

    def ask(system: str, user: str, shape: dict[str, Any]) -> dict[str, Any]:
        raise Malformed("malformed_tool_call")

    made = propose_by_model(part.facts, part.skill, ask, "m", retries=1)
    assert made.model.startswith("malformed: ") and "2 times running" in made.model
    assert made.call == {"malformed": ["malformed_tool_call"] * 2,
                         "noted": ["malformed_tool_call"]}
    text = render(_request(Proposal(model=made.model, call=made.call)))
    assert "the model's reply was malformed: " in " ".join(text.split())
    assert "unavailable" not in text
