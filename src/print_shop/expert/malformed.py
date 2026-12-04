"""A tool call the model wrote broken: the model's bad reply, not the server down
(mqucifer/print-shop#501).

SGLang's Qwen4 tool-call parser fails a request on purpose when the model writes a tool call it
can't read, "so clients can retry" (sgl-project/sglang#55185). It says one of two things, with
the error type beside it:

- `Malformed Qwen4 tool call: <reason>` (`malformed_tool_call`)
- `Incomplete Qwen4 tool call: the output ended inside a ...` (`incomplete_tool_call`)

Called whole, LiteLLM passes it on as a 500 whose body carries the words, after its own prefix
(`litellm.InternalServerError: ... OpenAIException - Malformed Qwen4 tool call: ...`). Streamed,
SGLang sends it as an error event inside the stream, with code 500, and how LiteLLM passes that
on isn't known: so a `data:` chunk carrying `error` is read the same way.

Every caller of the model reads it here: the rounds' sender (`rounds/send.py`) and the expert
client (`expert/client.py`), which the study and the setup loops call through. Each makes the
same request again, up to its own limit (`MALFORMED_RETRIES` unless it's set), as sampling
differs on each try. Only the type is kept: the words can echo the request, so they never reach
a record. Any other 5xx, and a connection that fails, is still the server's.

Made again as it was, the model writes the same broken call (mqucifer/print-shop#505): in a crew
replay (mqucifer/crew#1059) a turn's second of two calls left out its first argument's opening tag
three tries running, the same context and the same habit, and one short note after the history
mended it each of five times. So each try after a broken call carries `NOTES`' note for its kind,
after the history, on that try alone (`with_note`): it's never kept in the conversation.
"""

from __future__ import annotations

import json
import re
from typing import Any

__all__ = ["KINDS", "MALFORMED_RETRIES", "NOTES", "Malformed", "in_body", "in_error", "note",
           "with_note"]

#: The two kinds, as SGLang's error types name them.
KINDS = ("malformed_tool_call", "incomplete_tool_call")
#: What the try after a broken tool call is told, by its kind: the model-facing words, here alone
#: (mqucifer/print-shop#505). The first is the note mqucifer/crew#1059 tried, which mended the
#: call each of five times; the second says the reply ended inside a call, as the kind does.
NOTES = {
    "malformed_tool_call": (
        "Your last reply's tool call couldn't be read: some of an argument's text was outside "
        "its <parameter=...> tags. Write every argument inside its own <parameter=name> ... "
        "</parameter> tags, and make one tool call at a time."
    ),
    "incomplete_tool_call": (
        "Your last reply ended inside a tool call, so it couldn't be read. Finish every tool "
        "call you start, with every argument inside its own <parameter=name> ... </parameter> "
        "tags, and make one tool call at a time."
    ),
}
#: The tries again after a malformed tool call, before it's the model's failure. Small: a
#: reply the parser refuses is rare, and one the model writes broken every time won't mend.
MALFORMED_RETRIES = 3
#: SGLang's words, wherever LiteLLM's own prefix leaves them in the message.
_WORDS = re.compile(r"\b(Malformed|Incomplete) Qwen4 tool call:")
_BY_WORD = {"Malformed": "malformed_tool_call", "Incomplete": "incomplete_tool_call"}


class Malformed(RuntimeError):
    """The model wrote a tool call the server's parser refused: a bad reply, to try again.
    Its words are only the kind, never the server's."""

    def __init__(self, kind: str) -> None:
        super().__init__(f"the model wrote a broken tool call ({kind}), which the server refused")
        self.kind = kind


def note(kind: str) -> str:
    """The note for a broken tool call of this kind: a kind SGLang hasn't named yet is told as a
    malformed one, as it's still a call that couldn't be read."""
    return NOTES.get(kind, NOTES["malformed_tool_call"])


def with_note(messages: list[dict[str, Any]], kind: str | None) -> list[dict[str, Any]]:
    """The messages a try is sent: after a broken tool call of `kind`, the history and then the
    note, as a user's message, in a new list, so the history itself never holds it. With no kind,
    the history as it is."""
    if kind is None:
        return messages
    return [*messages, {"role": "user", "content": note(kind)}]


def in_error(error: Any) -> str | None:
    """The kind an error object names, from a body's `error` or a stream chunk's: by its type
    where it's kept, or else by SGLang's words in its message. None for any other error."""
    if isinstance(error, dict):
        kind = error.get("type")
        if kind in KINDS:
            return str(kind)
        error = error.get("message")
    if not isinstance(error, str):
        return None
    found = _WORDS.search(error)
    return _BY_WORD[found.group(1)] if found else None


def in_body(status: int, body: bytes | str) -> str | None:
    """The kind a refused call's body names, where it's a 500: a JSON body's `error` (LiteLLM's
    shape), or the error at its top (SGLang's), or else the text as it is. None for any other
    status or body, which stays the server's."""
    if status != 500:
        return None
    text = body.decode("utf-8", "replace") if isinstance(body, bytes) else body
    try:
        data = json.loads(text)
    except ValueError:
        return in_error(text)
    if isinstance(data, dict):
        return in_error(data["error"]) if "error" in data else in_error(data)
    return None
