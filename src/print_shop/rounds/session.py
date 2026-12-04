"""One run's conversation: a call at a time, until an ending or a stop.

Ported from mqucifer/model-performance `cad_eval/session.py` at 22ea8b7, its base arm's shape:
reasoning goes back as it came, every request rebuilds from the records (`transcript.py`), and
each change to an earlier message is a recorded rewrite. Compaction's line is drawn from the
model's window (`compact_line`), no longer crew's 125k (mqucifer/print-shop#178).

What's different here is that the conversation outlives its stops. A `done` the checks refuse
doesn't end it, so every tool call in a turn gets its reply even after one that stops the turn.
It can stop for the Sponsor and go on days later in another process: `restore` reads back from
the events all that compaction and the counts need.

Every ending is named (`Ending`), and `docs/rounds.md` lists them. Limits start high, are recorded
on the run, and are lowered from evidence. The model isn't told them, so a run says what a lower
one would have done. There's no budget on thinking anywhere (the Sponsor).
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import re
import time
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import httpx

from print_shop.expert.malformed import MALFORMED_RETRIES, Malformed, with_note
from print_shop.rounds import cut_reasoning
from print_shop.rounds.box import Gone
from print_shop.rounds.send import OverWindow
from print_shop.rounds.transcript import conversation, events_of

#: The tokens the model is served with, prompt and answer together: SGLang's context length, as
#: LiteLLM's `/model/info` gives it for `crew-code-think` (`model_info.max_input_tokens`, read by
#: the operator on 2026-11-19). A run reads it again at its start (`send.Sender.window`): this is
#: the window where LiteLLM doesn't say.
WINDOW = 262_144
#: The answer's room each call asks for (`max_tokens`), kept out of the window. It's the harness's
#: own: LiteLLM sets no cap on the answer.
MAX_TOKENS = 65_536
#: Tokens kept below the window less the answer, for the estimate reading low. On the 89 recorded
#: evals to 2026-11-19, of 6,036 calls between compactions, the most the estimate before a call
#: read under its measured prompt was 7,667 tokens (p99 2,924; at 100k or more, 7,667 and 3,099):
#: rounded up (`~/print-shop/proofs/m20-compact-at/estimate_error.json`, mqucifer/print-shop#178).
ESTIMATE_MARGIN = 8_000
# Characters a token, for what's come since the last measured prompt, counted as `_chars` counts
# them. Fitted on the 1,122 recorded prompts of 12 runs (mqucifer/print-shop#47): the median of the
# prompt's growth against the characters' growth between calls, so the estimate reads as often low
# as high. 2.7, from `cad_eval.probe`'s one prompt, read the growth about 21% high
# (`~/print-shop/proofs/m18-ask/fit_chars.json`).
CHARS_PER_TOKEN = 3.18


def compact_line(window: int, answer: int, margin: int) -> int:
    """Where a conversation is compacted: the window, less the answer's room, less the margin for
    the estimate. Under it, a prompt the estimate reads low by as much as the margin still leaves
    the answer all its room."""
    return window - answer - margin


#: 188,608 by default. It was crew's 125,000 (`crew_org/session/conversation.py`) to
#: mqucifer/print-shop#178: on `eval-table-1` that compacted 13 times in 183 calls.
COMPACT_AT = compact_line(WINDOW, MAX_TOKENS, ESTIMATE_MARGIN)
COMPACTED = "(compacted: {what})"
#: A line that is a compaction's note, which a file's text never is (mqucifer/print-shop#47).
NOTE_LINE = re.compile(r"^\s*\(compacted: .*\)\s*$", re.MULTILINE)
#: Where a reply carries a file's one current copy, after compaction made the rest notes.
COPY = "\n\n(compacted: `{path}` whole, as your last edit left it. Its earlier text is notes:)\n"
COPY_AT = re.compile(r"\n\n\(compacted: `(.+?)` whole, as your last edit left it\. [^\n]*\)\n")
NUMBERED = re.compile(r"^ *(\d+)\| ?(.*)$")
#: The most a shrunk reply keeps of each line it keeps.
GIST_CHARS = 300
#: A reply that says only how its command exited (mqucifer/print-shop#39).
EXIT_ONLY = re.compile(r"^exit -?\d+(?: after [\d.]+ ?s)?$")
#: A line that names an error, as Python prints its last: `TypeError: ...`, `cq.Error: ...`.
ERROR_LINE = re.compile(r"^[A-Za-z_][\w.]*(?:Error|Exception|Exit|Interrupt|Warning)\b")
#: Where a `write` or `edit` reply says what the run after it did.
RAN = "\n\nRan "
# A picture's tokens in the next prompt, before a response reports them: `cad_eval`'s was 576.
PICTURE_TOKENS = 600
#: The reply to a call with no tool call where there's no `ask` to call: the after-action review.
QUIET = "Call a tool to go on. If you can't, `blocked` says why."
#: The tools a call that ends without acting is pointed to. `send_ask` is `ask`'s second half: an
#: `ask` only draws the sheet, and nothing reaches the Sponsor until it's sent.
ASKING = ("ask", "send_ask", "blocked")
#: The reply to a call that ends without a tool call, where `ask` and `blocked` work.
ASK_WHAT = (
    "You reasoned for {reasoning} and ended without calling a tool.{cut} That usually means "
    "something is missing: a figure, a reading, what a check's reply means, or a choice that's "
    "the Sponsor's. Say what it is with `ask`, showing what you have, then `send_ask`. If it "
    "can't be done without it, end with `blocked`, saying what's missing."
)
CUT_OFF = " It reached the answer's limit, so that reasoning isn't sent back."
#: Said after `CUT_OFF` of a cut call whose reasoning held no script (mqucifer/print-shop#99).
DESIGN_KEPT = " The design it last stated is kept in `{path}`: `read` it."
#: The reply to a call cut at the answer's limit while it wrote a script in its reasoning: it
#: isn't stuck, so it isn't asked what's missing (mqucifer/print-shop#99). `eval-pocket-4` and
#: `eval-fan-5` each settled a design, then wrote the script in the reasoning and were cut off in
#: it; asked what was missing, each started again cold and closed with no part.
SCRIPT_KEPT = (
    "You reasoned for {reasoning} and ended without calling a tool: it reached the answer's "
    "limit while you were writing a script in your reasoning, so that reasoning isn't sent back. "
    "Its last script{unfinished} and the design you stated before it are kept in `{path}`. "
    "`read` it, write the script with `write`, run it, and read the part on the bench. The "
    "script goes in a `write` call, not in your reasoning."
)
ONLY_ASKING = (
    " It's happened again, {calls} after the last time, so until you've asked or ended, only "
    "`ask`, `send_ask` and `blocked` work, besides this: you may build one change and read one "
    "check, then ask or end. That's one `write` or `edit` (`run: true` runs it, or one `run`), "
    "and one `bench` command."
)
STILL_ONLY = " Only `ask`, `send_ask` and `blocked` work until you've asked or ended."
NOT_NOW = (
    "Not carried out: only `ask`, `send_ask` and `blocked` work until you've asked what's "
    "missing or ended."
)
#: What the ask-only lock leaves room for, once each, while it holds: on `eval-fan-3` the lock
#: stopped a model that had twice decided to build a lip and read the slide, and four calls with
#: no tool followed, 73 minutes (mqucifer/print-shop#86).
ALLOWANCE = {"write": "build", "edit": "build", "run": "run", "bench": "check"}
#: Said of what the lock still allows, after `STILL_ONLY`, while any is left.
STILL_ALLOWED = " Besides them, you may still {left}, once, then ask or end."
LEFT = {
    "build": "build one change with `write` or `edit`",
    "run": "`run` it",
    "check": "read one check with `bench`",
}
#: What the lock keeps open besides the asking tools and its allowance (mqucifer/print-shop#192):
#: the stage's own way to a stop, and the run's cut-reasoning notes. A leg-joint eval was locked
#: in intake, told to `read` its note and refused; its `ask` was refused for no breakdown and for
#: nothing shown, `breakdown` was refused as ask-only, and it ended `blocked` with a design it said
#: was complete. A lock is there to stop a loop, never to end a run that has a design to show.
STAGE_OPEN = " {stage}, {tools} {stay} open too, as the way to a stop there."
NOTES_OPEN = " `read` still opens your cut-reasoning {notes}: {paths}."
#: After a call refused under the lock, what's open for what it lacks.
LOCK_REFUSED = (
    "\n\n(Under the lock: {open}. If the `ask` can't go through, end with `blocked`, saying what "
    "it lacks.)"
)
#: A call the lock's allowance has already had.
SPENT = (
    "Not carried out: under the lock you've had your one {what}. Now `ask` what's missing, "
    "showing what you have, then `send_ask`; or end with `blocked`, saying what's missing."
)
SPENT_WHAT = {"build": "build", "run": "run", "check": "bench check"}
#: After an allowed call that was carried out, what's left.
AFTER_ALLOWED = (
    "\n\n(Under the lock: {left}. Then `ask` what's missing, and `send_ask`; or end with "
    "`blocked`.)"
)
NOTE_AS_TEXT = (
    "Not {done}: `{key}` holds a compaction note, `{note}`, not a file's text. Earlier calls "
    "show notes like it where their text was taken out of the conversation to save room. "
    "`{path}` is as it was, and `read` gives it whole."
)
SHOWN_BEFORE = (
    "(A picture was here. Only the latest turn's pictures stay in the conversation: `read` shows "
    "any of them again.)"
)
#: A line the session writes where it took text out: a compaction's note in each of its forms
#: (`COMPACTED`, `EARLIER_NOTE`, `COPY`), or where a picture was. A file's text never has one, and
#: words the model means are never only these (mqucifer/print-shop#329).
NOTES = re.compile(rf"{NOTE_LINE.pattern}|^\s*{re.escape(SHOWN_BEFORE)}\s*$", re.MULTILINE)
NOTE_AS_WORDS = (
    "Not taken: `{key}` holds only a compaction note, `{note}`, not your words. Earlier calls "
    "show notes like it where their text was taken out of the conversation to save room. "
    "`{name}` did nothing and nothing went to anyone: call it again with what you mean, in full."
)
NOT_CARRIED_OUT = "Not carried out: an earlier call in this turn stopped the turn."
#: The calls whose latest arguments are what stands: each earlier one is replaced by it, and
#: compaction makes it a note (mqucifer/print-shop#78).
REPLACED_BY_LATEST = ("needs", "ask", "breakdown")
#: Where each of those keeps what stands.
LATEST_KEPT = {
    "needs": "`record/needs.json` holds the needs as settled",
    "ask": "the latest `ask` stays whole",
    "breakdown": "`record/breakdown.md` holds the latest",
}
#: An argument this short stays as it is in a replaced call, such as an ask's `stop`.
SHORT_ARGUMENT = 80
#: A one-off script's share of the main one's changes, under which it isn't a main script: the
#: context study's rule for the main script (`findings.md`, "Limits").
MAIN_SHARE = 0.35
#: What an earlier compaction's note becomes: only the latest stays.
EARLIER_NOTE = "(compacted: an earlier compaction's note. The latest one, further on, says it now.)"
#: The old note's opening, for a run from before notes were kept by their place.
OLD_NOTE = "Compacted. Still failing, from `record/CHECKS.md`:"
#: Said in the note when the newest turn's reasoning didn't fit and isn't sent back.
WITHHELD = (
    "Your last turn's reasoning, about {tokens:,} tokens, didn't fit in the conversation even "
    "compacted, so it isn't sent back: its tool calls and their replies are. If it worked out a "
    "figure or a plan you still need, keep it with `fact` or say it again in your next reasoning."
)
#: The reasoning-trim switch's settings, for an arm of the operator's evals: off unless a run
#: sets them (mqucifer/print-shop#78, the context study's option (e)).
TRIM_AT = 40_000
TRIM_KEEP = 3
#: The characters of lessons a run's start holds (`Limits.start_lessons_chars`), unless it's set.
START_LESSONS_CHARS = 6000
RETRY_STATUS = (408, 409, 425, 429, 500, 502, 503, 504)


@dataclass(frozen=True)
class Limits:
    """All high to start with (the Sponsor), recorded on the run, and lowered from evidence."""

    calls: int = 2000
    rounds: int = 200
    model_seconds: float = 14 * 24 * 3600
    # Rounds in a row refused with nothing in the working directory changed.
    stuck_rounds: int = 10
    # Replies in a row with no tool call.
    quiet: int = 10
    # A call with no tool call this many calls or fewer after the last one gets a request whose
    # only tools are `ask`, `send_ask` and `blocked`. On the 12 recorded runs, the repeats inside
    # the two loops (`suncatcher-2` 248-261, `eval-tip-1` 70-114) came 1 to 14 calls apart, and
    # the one gap outside them was 141 (`~/print-shop/proofs/m18-ask/quiet_calls.json`).
    ask_within: int = 15
    # An ask drafted and not sent, since its first draft, past this many calls or compactions,
    # ends the run `ask_unsent` (mqucifer/print-shop#410). On a design run a stop was drafted
    # and never sent for hours, through many compactions. The issue's suggested limits: a
    # drafted ask is meant to go in the next call or two.
    ask_unsent_calls: int = 30
    ask_unsent_compactions: int = 3
    # The same `done` refusal this many times running ends the run `done_stuck`
    # (mqucifer/print-shop#417). On a design run `done` was refused the same way several times
    # running, each refusal's next steps lost to the compaction after it.
    done_stuck: int = 3
    # This many compactions in a row with no progress between them end the run `thrashing`: the
    # context, not the steps, is what runs out. A rate alone would end good runs: on the
    # operator's count, many past runs, approved ones among them, compacted often while they
    # built.
    thrash_compactions: int = 3
    # An assembly run with no needs settled by this call is told once, in a reply, to set them
    # from the request before it measures further (mqucifer/print-shop#444): its needs are known
    # from the request, and a design run measured for over a hundred calls before setting any.
    # 0 is never.
    assembly_needs_by: int = 40
    # The most of the part's volume a tweak's region may hold unless the Sponsor asks for it
    # (mqucifer/print-shop#451): a box round the whole part would hold nothing outside it.
    tweak_region_share: float = 0.15
    # New conversations from the record, each after one that wouldn't fit.
    restarts: int = 50
    # A failed call is tried this many times more before the run ends on it.
    call_retries: int = 8
    retry_wait_s: float = 15.0
    # A call the model answered with a broken tool call, which the server refused, is made again
    # this many times more, at once, before the run ends `malformed_call`: the model's bad reply,
    # counted for each call and apart from `call_retries` (mqucifer/print-shop#501).
    malformed_retries: int = MALFORMED_RETRIES
    # A run's or a bench command's seconds: the container's own limit.
    command_seconds: int = 600
    work_gb: float = 40.0
    max_tokens: int = MAX_TOKENS
    # The model's window in tokens, read from LiteLLM at a run's start where it says it, and the
    # margin for the estimate. `compact_at` is the line they give (`compact_line`), unless it's set.
    window: int = WINDOW
    estimate_margin: int = ESTIMATE_MARGIN
    compact_at: int | None = None
    # A call whose reasoning repeats earlier text past this share gets a row for review. It decides
    # nothing, and nothing cuts a call for it.
    review_repeat_share: float = 0.5
    # Past reasoning, in tokens, over which every turn but the last `trim_keep` loses its
    # reasoning, in one step: 0 is off, as it is unless an eval's arm turns it on.
    trim_reasoning_at: int = 0
    trim_keep: int = TRIM_KEEP
    # The after-action review's calls, after the approval: it ends on `after_action`, and this is
    # only so a review that never calls it ends by name.
    after_action_calls: int = 30
    # The characters of lessons a run's start holds, by each lesson's line as given: those for
    # its kind first, best-scored first, and the rest left to the `lessons` tool
    # (mqucifer/print-shop#155). 6000 is about a dozen: on 2026-11-17 the design runs' 34 came to
    # about 16,500 characters, some 485 each, and every run started with all of them.
    start_lessons_chars: int = START_LESSONS_CHARS

    def line(self) -> int:
        """Where a conversation is compacted: `compact_at` where it's set, or from the window."""
        if self.compact_at is not None:
            return self.compact_at
        return compact_line(self.window, self.max_tokens, self.estimate_margin)

    def recorded(self) -> dict[str, Any]:
        return {**asdict(self), "compact_at": self.line()}


@dataclass
class Ending:
    """How a session stopped. `name` is one of `docs/rounds.md`'s."""

    name: str
    said: dict[str, Any] = field(default_factory=dict)


class WorkFull(RuntimeError):
    """The working directory went over its limit."""


@dataclass
class Judged:
    """One tool call's outcome, and the text the model gets back."""

    name: str
    outcome: str  # ok, malformed, ill_typed or failed
    reply: str
    why: str = ""
    # Pictures to show the model, as (a name, base64 PNG).
    images: list[tuple[str, str]] = field(default_factory=list)
    # What the run's events keep beside the call.
    detail: dict[str, Any] = field(default_factory=dict)
    # A tool that stops the turn (`done` that met the needs, `ask`, `questions`, `blocked`).
    ending: Ending | None = None


class Tools(Protocol):
    specs: list[dict[str, Any]]

    def call(self, name: Any, raw: Any) -> Judged: ...


@dataclass
class Session:
    tools: Tools
    send: Callable[[dict[str, Any]], dict[str, Any]]
    alias: str
    events: Path
    limits: Limits = field(default_factory=Limits)
    # The reasoning effort each call's body sends, from the run's `--effort`
    # (mqucifer/print-shop#509). None sends none, and the alias's goes.
    effort: str | None = None
    stop_file: Path | None = None
    sleep: Callable[[float], None] = time.sleep
    messages: list[dict[str, Any]] = field(default_factory=list)
    calls: int = 0
    requests: int = 0
    views: int = 0
    compactions: int = 0
    # The call each compaction came before, in order, for the rate that ends a run `thrashing`
    # (mqucifer/print-shop#417).
    compacted_before: list[int] = field(default_factory=list)
    model_s: float = 0.0
    reasoning_chars: int = 0
    last_prompt: int = 0
    last_chars: int = 0
    logged: int = 0
    logged_tools: str = ""
    logged_params: dict[str, Any] = field(default_factory=dict)
    usage: Counter[str] = field(default_factory=Counter)
    outcomes: Counter[str] = field(default_factory=Counter)
    by_tool: Counter[str] = field(default_factory=Counter)
    runaways: list[dict[str, int]] = field(default_factory=list)
    # The last call that ended without a tool call, and while it holds, the only tools offered.
    quiet_at: int = 0
    only: tuple[str, ...] = ()
    # What the lock's allowance has had since it was set: `build`, `run`, `check`.
    spent: set[str] = field(default_factory=set)
    last_seconds: float = 0.0
    # Each tool reply's facts, by its message's index, for compaction.
    replies: dict[int, dict[str, Any]] = field(default_factory=dict)
    # Told each event as it's kept, for the ledger.
    heard: Callable[[dict[str, Any]], None] | None = None
    # Asked right after a compaction for what to say before the next call: the run's facts, open
    # needs, what a person last asked and its failing checks (mqucifer/print-shop#45, #78). Empty
    # text says nothing.
    after_compaction: Callable[[], str] | None = None
    # Where this conversation's compaction notes are, so only the latest stays whole.
    notes_at: list[int] = field(default_factory=list)
    # Asked before each call whether the run's own limits end it here: the run's, for an ask
    # drafted and never sent (mqucifer/print-shop#410), and for compactions with no progress
    # (mqucifer/print-shop#417). None goes on.
    due: Callable[[], Ending | None] | None = None
    # Given each tool reply before it's kept, for what it leads with when the model is stuck: the
    # run's (mqucifer/print-shop#79). It never refuses or cuts anything.
    lead: Callable[[Any, Judged], Judged] | None = None
    # The run's working directory, where a cut call's settled reasoning is kept for the model to
    # `read` (mqucifer/print-shop#99): `work` beside the events where it's not named.
    work: Path | None = None
    # Asked, while the lock holds, which tools the run's stage keeps open as its way to a stop,
    # and where that is, as "at intake": there `questions`, `breakdown` and `needs`
    # (mqucifer/print-shop#192).
    stage_open: Callable[[], tuple[tuple[str, ...], str]] | None = None
    # Each cut call's kept note, as the model names it: `read` opens these under the lock.
    notes: list[str] = field(default_factory=list)
    # The call that set the lock, and each call refused while it held: its tool and why, and an
    # `ask`'s reply, which says what it lacked. An ending under the lock names them.
    lock_at: int = 0
    lock_hit: list[dict[str, Any]] = field(default_factory=list)

    def begin(self, *start: dict[str, Any]) -> None:
        """A new conversation. An earlier one in the same run stays in the records."""
        self.messages = list(start)
        self.replies = {}
        self.notes_at = []
        self.logged = 0
        self.last_prompt = 0
        self.last_chars = 0

    def say(self, text: str) -> None:
        """A message to the model from outside its tools: an answer, a pick, a note."""
        self.messages.append({"role": "user", "content": text})

    def restore(self) -> None:
        """Back from the events, to go on after a stop or a crash. A crash loses at most the last
        call's answer, and that call is made again: what its tools did is on the disk."""
        self.messages = conversation(self.events)
        self.logged = len(self.messages)
        # A run from before `_sendable` may hold a call the server refuses to read back.
        for i, m in enumerate(self.messages):
            calls = m.get("tool_calls")
            if calls and _sendable(calls) != calls:
                self.messages[i] = {**m, "tool_calls": _sendable(calls)}
                self._record("rewrite", index=i, message=self.messages[i])
        for event in events_of(self.events):
            kind = event.get("kind")
            if kind == "request":
                self.requests = event["n"]
                if "tools" in event:
                    self.logged_tools = json.dumps(event["tools"], sort_keys=True)
                if "params" in event:
                    self.logged_params = event["params"]
                if event["from"] == 0:
                    self.replies = {}
                    self.notes_at = []
            elif kind == "call":
                self.calls += 1
                self.model_s += float(event.get("seconds") or 0)
                self.reasoning_chars += int(event.get("reasoning_chars") or 0)
                self.usage.update(event.get("usage") or {})
                self.last_prompt = int((event.get("usage") or {}).get("prompt_tokens") or 0)
                self.last_chars = int(event.get("sent_chars") or 0)
                if event.get("finish") in ("length", "runaway"):
                    self.runaways.append(event.get("runaway") or {})
            elif kind == "tool":
                self.outcomes[event["outcome"]] += 1
                if isinstance(event.get("name"), str):
                    self.by_tool[event["name"]] += 1
                self.replies[int(event["index"])] = event["info"]
                if self.only and event["outcome"] == "ok" and event.get("name") in ALLOWANCE:
                    self.spent.add(ALLOWANCE[event["name"]])
                if self.only and event["outcome"] != "ok":
                    self._hit(event.get("name"), str(event.get("why") or ""), event.get("reply"))
            elif kind == "compacted":
                self.compactions += 1
                if isinstance(event.get("before_call"), int):
                    self.compacted_before.append(event["before_call"])
            elif kind == "compaction_note":
                self.notes_at.append(int(event["index"]))
            elif kind == "picture":
                self.views += 1
            elif kind == "quiet_reply":
                self.quiet_at = int(event["n"])
                if event.get("kept") and event["kept"] not in self.notes:
                    self.notes.append(str(event["kept"]))
                only = tuple(event.get("only") or ())
                if only and not self.only:
                    self.spent = set()
                    self.lock_at = self.quiet_at
                    self.lock_hit = []
                self.only = only
            elif kind == "ended":
                # Each stop ends what a quiet call asked for: the model asked, or ended.
                self._unlock()

    def go(self) -> Ending:
        """Calls until something stops it."""
        quiet = 0
        while True:
            if self.stop_file is not None and self.stop_file.exists():
                return self._ended(Ending("stopped", {"by": "stop file"}))
            if self.calls >= self.limits.calls:
                return self._ended(Ending("call_cap", {"limit": self.limits.calls}))
            if self.model_s >= self.limits.model_seconds:
                return self._ended(Ending("model_time", {"limit": self.limits.model_seconds}))
            due = self.due() if self.due is not None else None
            if due is not None:
                return self._ended(due)
            answer, ending = self._call()
            if ending is not None:
                return self._ended(ending)
            message = answer["choices"][0].get("message") or {}
            tool_calls = message.get("tool_calls") or []
            kept: dict[str, Any] = {"role": "assistant", "content": message.get("content") or ""}
            if message.get("reasoning_content"):
                # Each past turn's reasoning goes back as it came: `cad_eval.probe` found the
                # served template keeps it, across a tool reply and an inserted user message.
                kept["reasoning_content"] = message["reasoning_content"]
            if tool_calls:
                kept["tool_calls"] = _sendable(tool_calls)
            self.messages.append(kept)
            finish = answer["choices"][0].get("finish_reason")
            if finish == "length" and kept.get("reasoning_content"):
                self._withhold_reasoning(len(self.messages) - 1)
            if not tool_calls:
                quiet += 1
                if quiet >= self.limits.quiet:
                    return self._ended(Ending("no_tool_call", {"limit": self.limits.quiet}))
                self.say(self._quiet_reply(answer, message, finish))
                continue
            quiet = 0
            try:
                ending = self._tools(tool_calls)
            except Gone as gone:
                return self._ended(Ending("container_failed", {"error": str(gone)[:400]}))
            except WorkFull as full:
                return self._ended(Ending("work_full", {"error": str(full)}))
            if ending is not None:
                return self._ended(ending)

    def _withhold_reasoning(self, index: int, why: str = "cut_off") -> None:
        """A call cut off at `max_tokens` goes back without its reasoning, its text and calls as
        they came. On `suncatcher-2` each such call's 65k tokens were resent whole, as the newest
        turn's, and calls 258-262 compacted once a call. The `call` event keeps all of it, and
        the change is a rewrite, kept after a snapshot so the records can replay it. A newest
        turn too big to fit once compacted goes back the same way (`oversize`)."""
        self.snapshot()
        self.messages[index] = {**self.messages[index], "reasoning_content": ""}
        self._record("rewrite", index=index, message=self.messages[index], why=why)

    def _withhold_newest(self) -> int:
        """The newest turn's reasoning, withheld when the conversation won't fit even compacted,
        and its tokens, about: 0 when it had none (mqucifer/print-shop#78). Two of the three
        `context_full` endings in the context study came from one long newest turn, which
        compaction keeps whole: pi5's call 147 reasoned for 30k tokens, and 149k came down only
        to 141k. A restart lost all its reasoning instead, and the run's plan with it."""
        last = max((i for i, m in enumerate(self.messages) if m["role"] == "assistant"), default=-1)
        if last < 0 or not self.messages[last].get("reasoning_content"):
            return 0
        tokens = int(len(str(self.messages[last]["reasoning_content"])) / CHARS_PER_TOKEN)
        self._withhold_reasoning(last, "oversize")
        return tokens

    def _trim_reasoning(self) -> None:
        """The reasoning-trim switch, off unless `trim_reasoning_at` is set: once past turns'
        reasoning passes it, every turn but the last `trim_keep` loses its reasoning, all in one
        step, so the prefix cache misses once and not on every call (the context study's option
        (e)). It's for an arm of the operator's evals, and nothing turns it on by default."""
        at = self.limits.trim_reasoning_at
        if not at:
            return
        turns = [i for i, m in enumerate(self.messages) if m["role"] == "assistant"]
        thought = sum(len(str(self.messages[i].get("reasoning_content") or "")) for i in turns)
        if thought / CHARS_PER_TOKEN <= at:
            return
        keep = max(self.limits.trim_keep, 0)
        cut = [i for i in turns[: len(turns) - keep] if self.messages[i].get("reasoning_content")]
        if not cut:
            return
        before = self.estimate()
        self.snapshot()
        for i in cut:
            self.messages[i] = {**self.messages[i], "reasoning_content": ""}
            self._record("rewrite", index=i, message=self.messages[i], why="trimmed")
        left = sum(len(str(self.messages[i].get("reasoning_content") or "")) for i in turns)
        self._record(
            "reasoning_trimmed",
            before_call=self.requests + 1,
            turns=len(cut),
            kept=keep,
            reasoning_before=int(thought / CHARS_PER_TOKEN),
            reasoning_after=int(left / CHARS_PER_TOKEN),
            estimated=before,
            estimated_after=self.estimate(),
            limit=at,
        )

    def _asking(self) -> tuple[str, ...]:
        """The asking tools this session offers: none in the after-action review."""
        offered = {s["function"]["name"] for s in self.tools.specs}
        return tuple(name for name in ASKING if name in offered)

    def _offered(self) -> list[dict[str, Any]]:
        if not self.only:
            return self.tools.specs
        return [s for s in self.tools.specs if self._open(s["function"]["name"])]

    def _open(self, name: Any, args: dict[str, Any] | None = None) -> bool:
        """Whether a tool works now: any, or under the lock the asking ones, the stage's way to a
        stop, a `read` of a cut call's kept note, and what's left of its allowance
        (mqucifer/print-shop#86, #192). Without `args`, whether it's offered at all."""
        if not self.only or name in self.only or name in self._stage()[0]:
            return True
        if name == "read" and self.notes:
            return args is None or self._a_note(args.get("path"))
        kind = ALLOWANCE.get(name) if isinstance(name, str) else None
        return kind is not None and kind not in self.spent

    def _stage(self) -> tuple[tuple[str, ...], str]:
        """The tools the run's stage keeps open under the lock, of those this session offers, and
        the stage's name: none where nothing says."""
        if self.stage_open is None:
            return (), ""
        tools, stage = self.stage_open()
        offered = {s["function"]["name"] for s in self.tools.specs}
        return tuple(t for t in tools if t in offered), stage

    def _a_note(self, path: Any) -> bool:
        """Whether a path is one of the run's kept cut-reasoning notes, as the model may name it."""
        if not isinstance(path, str):
            return False
        named = path.strip().removeprefix("./").removeprefix("work/")
        return any(named == note or named.endswith("/" + note) for note in self.notes)

    def _open_said(self) -> str:
        """What the lock keeps open besides the asking tools and its allowance, said after them."""
        tools, stage = self._stage()
        said = ""
        if tools:
            stay = "stays" if len(tools) == 1 else "stay"
            where = stage[:1].upper() + stage[1:]
            said += STAGE_OPEN.format(stage=where, tools=_named(tools), stay=stay)
        if self.notes:
            notes = "note" if len(self.notes) == 1 else "notes"
            said += NOTES_OPEN.format(notes=notes, paths=_named(self.notes))
        return said

    def _lock_open_said(self) -> str:
        """What's open under the lock for what a refused call lacked."""
        tools, stage = self._stage()
        stay = "stays" if len(tools) == 1 else "stay"
        said = [f"{_named(tools)} {stay} open {stage}"] if tools else []
        left = self._left()
        if left:
            said.append("you may still " + _and(left))
        if self.notes:
            said.append(f"`read` opens {_named(self.notes)}")
        return "; ".join(said) or "only `ask`, `send_ask` and `blocked` work"

    def _hit(self, name: Any, why: str, reply: Any) -> None:
        """A call refused while the lock holds, kept for the ending: an `ask`'s reply says what it
        lacked."""
        hit: dict[str, Any] = {"call": self.requests, "tool": name, "why": why}
        if name == "ask":
            hit["said"] = str(reply or "").split("\n\n(Under the lock:")[0]
        self.lock_hit.append(hit)

    def _unlock(self) -> None:
        self.only = ()
        self.spent = set()
        self.lock_at = 0
        self.lock_hit = []

    def lock_said(self) -> dict[str, Any]:
        """What an ending under the lock names (mqucifer/print-shop#192): the call that set it,
        what stayed open, each call it refused and why, and what the last refused `ask` lacked,
        which is what's missing."""
        asked = [h for h in self.lock_hit if h["tool"] == "ask"]
        return {
            "set_at": self.lock_at,
            "open": [*self.only, *self._stage()[0], *(["read"] if self.notes else [])],
            "refused": [{k: h[k] for k in ("call", "tool", "why")} for h in self.lock_hit],
            "missing": asked[-1]["said"] if asked else "no `ask` was tried under the lock",
        }

    def _allowed(self) -> list[str]:
        """The tools the lock's allowance still opens, of those this session offers."""
        if not self.only:
            return []
        offered = [s["function"]["name"] for s in self.tools.specs]
        return [n for n in offered if n in ALLOWANCE and ALLOWANCE[n] not in self.spent]

    def _left(self) -> list[str]:
        """What the lock's allowance has left, of the tools this session offers."""
        offered = {s["function"]["name"] for s in self.tools.specs}
        kinds = dict.fromkeys(k for n, k in ALLOWANCE.items() if n in offered)
        return [LEFT[k] for k in kinds if k not in self.spent]

    def _left_said(self) -> str:
        left = self._left()
        if not left:
            return "nothing more to build, run or read"
        return "you may still " + (
            left[0] if len(left) == 1 else ", ".join(left[:-1]) + f" and {left[-1]}"
        )

    def _quiet_reply(self, answer: dict[str, Any], message: dict[str, Any], finish: Any) -> str:
        """What a call that ended without a tool call is told: what's missing is asked for, not
        action (mqucifer/print-shop#47). On the records, 12 of the 15 such calls followed 16k
        tokens or more of reasoning, and 10 sat in the two loops. A second one soon after gets a
        request whose only tools are the asking ones, and once each a build, a run and a check
        (mqucifer/print-shop#86). A call cut at the answer's limit has what its reasoning
        settled kept in `record/`, and one cut while writing a script is told to write it, not
        asked what's missing (mqucifer/print-shop#99). Nothing cuts a call or limits thinking."""
        asking = self._asking()
        if not {"ask", "blocked"} <= set(asking):
            return QUIET
        n = self.requests
        used = usage(answer)
        tokens = used.get("reasoning_tokens")
        if tokens is None:
            tokens = int(len(str(message.get("reasoning_content") or "")) / CHARS_PER_TOKEN)
        minutes = self.last_seconds / 60
        took = f"{minutes:.0f} minutes" if minutes >= 2 else f"{self.last_seconds:.0f} seconds"
        reasoning = f"{tokens:,} tokens ({took})"
        again = bool(self.quiet_at) and n - self.quiet_at <= self.limits.ask_within
        thought = str(message.get("reasoning_content") or "")
        kept_at: str | None = None
        script = False
        cut = CUT_OFF if finish == "length" else ""
        if finish == "length" and thought.strip():
            # What the cut reasoning settled is kept, never run (mqucifer/print-shop#99).
            kept_at, kept = cut_reasoning.write(self.work_dir(), n, thought)
            script = kept.script is not None
            cut += DESIGN_KEPT.format(path=kept_at)
            if kept_at not in self.notes:
                self.notes.append(kept_at)
        if script:
            unfinished = ", unfinished where it was cut," if kept.unfinished else ""
            reply = SCRIPT_KEPT.format(reasoning=reasoning, unfinished=unfinished, path=kept_at)
        else:
            reply = ASK_WHAT.format(reasoning=reasoning, cut=cut)
        # A call cut while writing a script wasn't stuck, so it never sets the lock: that's for a
        # quiet call that holds no script. A lock an earlier one set still holds.
        if again and not self.only and not script:
            self.only = asking
            self.spent = set()
            self.lock_at = n
            self.lock_hit = []
            gap = n - self.quiet_at
            reply += ONLY_ASKING.format(calls=f"{gap} call{'' if gap == 1 else 's'}")
            reply += self._open_said()
        elif self.only:
            reply += STILL_ONLY
            left = self._left()
            if left:
                said = left[0] if len(left) == 1 else ", ".join(left[:-1]) + f" and {left[-1]}"
                reply += STILL_ALLOWED.format(left=said)
            reply += self._open_said()
        self._record(
            "quiet_reply",
            n=n,
            reasoning_tokens=tokens,
            seconds=round(self.last_seconds, 1),
            finish=finish,
            after=n - self.quiet_at if self.quiet_at else None,
            only=list(self.only) or None,
            allowed=self._allowed() or None,
            # What else the lock keeps open (mqucifer/print-shop#192): only where it does, so an
            # older run's events read back the same.
            **({"stage_open": list(self._stage()[0])} if self.only and self._stage()[0] else {}),
            **({"notes": list(self.notes)} if self.only and self.notes else {}),
            reply=reply,
            **({"script": script, "kept": kept_at} if kept_at else {}),
        )
        self.quiet_at = n
        return reply

    def work_dir(self) -> Path:
        """The run's working directory: the one the run names, or `work` beside the events."""
        return self.work if self.work is not None else self.events.parent / "work"

    def rewrite(self, index: int, content: Any) -> None:
        """Change an earlier message's content, and keep the change in the records."""
        self.messages[index] = {**self.messages[index], "content": content}
        self._record("rewrite", index=index, message=self.messages[index])

    def _request(self, body: dict[str, Any]) -> None:
        """What's new in this call's request, as `transcript.rebuild` replays it."""
        wire = getattr(self.send, "wire", None)
        sent = wire(body) if callable(wire) else body
        params = {k: v for k, v in sent.items() if k not in ("messages", "tools")}
        tools = json.dumps(sent["tools"], sort_keys=True)
        self.requests += 1
        event: dict[str, Any] = {
            "n": self.requests,
            "from": self.logged,
            "append": copy.deepcopy(self.messages[self.logged :]),
        }
        if tools != self.logged_tools:
            event["tools"] = sent["tools"]
            event["tools_sha"] = hashlib.sha256(tools.encode()).hexdigest()
            self.logged_tools = tools
        if params != self.logged_params:
            event["params"] = params
            self.logged_params = params
        self._record("request", **event)
        self.logged = len(self.messages)

    def _chars(self) -> int:
        """The messages' size as text, a picture counted as its tokens, not its base64."""
        pictures = 0
        shown = []
        for m in self.messages:
            if isinstance(m.get("content"), list):
                pictures += sum(1 for p in m["content"] if p.get("type") == "image_url")
                m = {**m, "content": [p for p in m["content"] if p.get("type") != "image_url"]}
            shown.append(m)
        return len(json.dumps(shown)) + int(pictures * PICTURE_TOKENS * CHARS_PER_TOKEN)

    def estimate(self) -> int:
        """The next prompt's tokens: the last one's, measured, plus what's come since."""
        if not self.last_prompt:
            return int((self._chars() + len(json.dumps(self.tools.specs))) / CHARS_PER_TOKEN)
        return self.last_prompt + int((self._chars() - self.last_chars) / CHARS_PER_TOKEN)

    def compact(self) -> None:
        """crew's compaction on this conversation, each change a recorded rewrite.

        - Every assistant turn before the newest loses its reasoning.
        - **Each file's latest full text stays whole** (`cad_eval`'s review of #41): its last
          `write` (the call), or its last whole `read` (the reply).
        - **Once it's been edited, it's one current copy** (mqucifer/print-shop#47): the reply to
          its last edit carries the file as the edits left it, numbered as `read` shows it, and
          its `write` and edits become notes. Kept as a text and every edit since, it was 22.0k
          tokens on `suncatcher-2` against 11.7k as one copy, and four of the seven refused edits
          after its compactions were on one file kept as a write and 25 edits. Where the copy
          can't be rebuilt from the conversation, or an edit is in the newest turn, the text and
          every edit since stay whole, call and reply, as before.
        - The latest reply of `run`, of `bench` and of `done` stays whole, and so do the newest
          turn's. A run's reply through `write` or `edit` counts as `run`'s.
        - Every other `write` or `edit` call keeps its own keys, its text a note, and every other
          tool reply shrinks to what failed and why (`gist`): a bench answer's verdict and its
          reason, or a run's last error, never only its exit code (mqucifer/print-shop#39).
        - What the Sponsor said is never touched: it's in user messages. So is the start, with
          the required skills it gives whole (mqucifer/print-shop#61): on `suncatcher-3` a skill
          read with `skill` was lost to the next of 31 compactions, and read again.

        **What a later call replaced goes** (mqucifer/print-shop#78). On pi5 at call 138, 29% of
        what compaction kept was replaced content: a `needs` list sent 7 times stayed 7 times,
        26.8k tokens with 22.1k replaced, beside 11 one-off scripts and 18 restated lists. The
        context study's estimate is that this takes that floor from 109k tokens to about 70k.
        - Only the latest `needs`, `ask` and `breakdown` call keeps its arguments whole. Each
          earlier one keeps its short arguments, and the rest becomes a note.
        - A one-off script, written once, run once and left since, becomes a note with its run's
          gist. The main scripts stay: any `done` names, and any changed at least 35% as often as
          the most changed one.
        - Only the latest compaction's note stays: each earlier one becomes a note.
        """
        last = max((i for i, m in enumerate(self.messages) if m["role"] == "assistant"), default=-1)
        kept, copies = self._files(last)
        one_offs = self._one_offs(last, kept)
        kept -= {("call", i, k) for i, k in one_offs}
        replaced = self._replaced(last)
        latest: dict[str, int] = {}
        for i, info in self.replies.items():
            for name in ("run", "bench", "done"):
                if info["name"] == name or (name == "run" and info["ran"]):
                    latest[name] = max(latest.get(name, -1), i)
        stay = set(latest.values())
        for i, m in enumerate(self.messages):
            if m["role"] == "assistant" and i != last:
                changed = dict(m)
                if m.get("reasoning_content"):
                    changed["reasoning_content"] = ""
                calls = []
                for k, called in enumerate(m.get("tool_calls") or []):
                    function = called.get("function") or {}
                    called_name = function.get("name")
                    if called_name in ("write", "edit") and ("call", i, k) not in kept:
                        args = _arguments(function.get("arguments"))
                        texts = ("content",) if called_name == "write" else ("old", "new")
                        noted = all(NOTE_LINE.fullmatch(str(args[t])) for t in texts if t in args)
                        if not noted:
                            size = len(str(function.get("arguments")))
                            note = one_offs.get((i, k)) or COMPACTED.format(
                                what=f"{size} characters"
                            )
                            short = {**args, **{t: note for t in texts if t in args}}
                            called = {
                                **called,
                                "function": {**function, "arguments": json.dumps(short)},
                            }
                    elif (i, k) in replaced:
                        called = _noted_call(called, replaced[(i, k)])
                    calls.append(called)
                if calls:
                    changed["tool_calls"] = calls
                if changed != m:
                    self.messages[i] = changed
                    self._record("rewrite", index=i, message=changed)
            elif m["role"] == "tool" and i < last and ("reply", i, -1) not in kept:
                content = str(m.get("content") or "")
                found = COPY_AT.search(content)
                body = content[: found.start()] if found else content
                if i not in stay and not body.startswith("(compacted:"):
                    tool = (self.replies.get(i) or {}).get("name", "tool")
                    body = COMPACTED.format(what=f"{tool}: {gist(body)}")
                if i in copies:
                    path, text = copies[i]
                    body += COPY.format(path=path) + _numbered(text)
                if body != content:
                    self.rewrite(i, body)
        for i in self.notes_at:
            if i < len(self.messages) and self.messages[i].get("content") != EARLIER_NOTE:
                self.rewrite(i, EARLIER_NOTE)
        for i, m in enumerate(self.messages):
            # A run from before notes were kept by their place: its notes, by how they open.
            if m["role"] == "user" and str(m.get("content") or "").startswith(OLD_NOTE):
                self.rewrite(i, EARLIER_NOTE)
        self.compactions += 1

    def _replaced(self, last: int) -> dict[tuple[int, int], str]:
        """Each `needs`, `ask` and `breakdown` call a later one of its name replaced, by (message,
        call), and what it says in place of its arguments."""
        found: dict[str, list[tuple[int, int]]] = {}
        for i, m in enumerate(self.messages[:last]):
            if m["role"] != "assistant":
                continue
            for k, called in enumerate(m.get("tool_calls") or []):
                name = (called.get("function") or {}).get("name")
                if name in REPLACED_BY_LATEST:
                    found.setdefault(name, []).append((i, k))
        for m in self.messages[last:]:
            for called in m.get("tool_calls") or []:
                name = (called.get("function") or {}).get("name")
                if name in REPLACED_BY_LATEST:
                    # The newest turn's is the latest, and every earlier one is replaced.
                    found.setdefault(name, []).append((-1, -1))
        replaced: dict[tuple[int, int], str] = {}
        for name, at in found.items():
            for i, k in at[:-1]:
                replaced[(i, k)] = f"a later `{name}` replaced this: {LATEST_KEPT[name]}"
        return replaced

    def _one_offs(self, last: int, kept: set[tuple[str, int, int]]) -> dict[tuple[int, int], str]:
        """Each one-off script's `write`, by (message, call), and the note it becomes: a `.py`
        file written once, never edited, run once and left since, that isn't a main script.
        A main script is one a `done` names, or one changed at least 35% as often as the most
        changed one, so while no script has been changed three times, none is a one-off. One
        whose run is the latest `run` reply, or whose text stays whole as a `read`, isn't
        either."""
        writes: dict[str, list[tuple[int, int]]] = {}
        changes: Counter[str] = Counter()
        runs: dict[str, list[int]] = {}
        main: set[str] = set()
        for i, m in enumerate(self.messages):
            for k, called in enumerate(m.get("tool_calls") or []):
                function = called.get("function") or {}
                name = function.get("name")
                args = _arguments(function.get("arguments"))
                path = str(args.get("path"))
                if name == "done" and isinstance(args.get("script"), str):
                    main.add(args["script"])
                if name not in ("write", "edit", "run"):
                    continue
                reply = self._reply_index(i, k)
                ran = (self.replies.get(reply) or {}).get("ran")
                if name in ("write", "edit"):
                    changes[path] += 1
                    if name == "write":
                        writes.setdefault(path, []).append((i, k))
                    script = args.get("run_script")
                    if ran and isinstance(script, str):
                        runs.setdefault(script, []).append(reply)
                        continue
                if ran:
                    runs.setdefault(path, []).append(reply)
        most = max(changes.values(), default=0)
        main |= {p for p, n in changes.items() if n >= MAIN_SHARE * most}
        latest_run = max(
            (i for i, info in self.replies.items() if info["name"] == "run" or info["ran"]),
            default=-1,
        )
        found: dict[tuple[int, int], str] = {}
        for path, at in writes.items():
            ran_at = runs.get(path, [])
            if (
                not path.endswith(".py")
                or path in main
                or len(at) != 1
                or changes[path] != 1
                or len(ran_at) != 1
                or ran_at[0] >= last
                or ran_at[0] == latest_run
                or ("call", *at[0]) not in kept
            ):
                continue
            said = gist(str(self.messages[ran_at[0]].get("content") or ""))
            what = f"`{path}`, a one-off script, run once and left since; it said: {said}"
            found[at[0]] = COMPACTED.format(what=f"{what}. `read` gives it whole")
        return found

    def _files(self, last: int) -> tuple[set[tuple[str, int, int]], dict[int, tuple[str, str]]]:
        """Each file's latest full text, what stays whole of it as (kind, message, call), and the
        files that are one current copy instead: by the reply that carries it, its path and its
        text, rebuilt from its text in the conversation and each edit since."""
        full: dict[str, set[tuple[str, int, int]]] = {}
        base: dict[str, tuple[str, int, int]] = {}
        text: dict[str, str | None] = {}
        asked: dict[int, tuple[str, dict[str, Any]]] = {}
        for i, m in enumerate(self.messages):
            for k, called in enumerate(m.get("tool_calls") or []):
                function = called.get("function") or {}
                args = _arguments(function.get("arguments"))
                path = str(args.get("path"))
                if function.get("name") == "write":
                    full[path] = {("call", i, k)}
                    base[path] = ("call", i, k)
                    content = args.get("content")
                    known = isinstance(content, str) and not NOTE_LINE.search(content)
                    text[path] = content if known else None
                    asked[self._reply_index(i, k)] = ("write", args)
                elif function.get("name") == "edit":
                    full.setdefault(path, set()).add(("call", i, k))
                    asked[self._reply_index(i, k)] = ("edit", args)
            if m["role"] != "tool":
                continue
            info = self.replies.get(i) or {}
            content = str(m.get("content") or "")
            what, args = asked.pop(i, ("", {}))
            if what == "write" and not info.get("ok"):
                text[str(args.get("path"))] = None
            if info.get("ok") and info["name"] == "read" and info["whole"]:
                path = str(info["path"])
                full[path] = {("reply", i, -1)}
                base[path] = ("reply", i, -1)
                text[path] = _from_read(content)
            elif info.get("ok") and info["name"] == "edit":
                path = str(info["path"])
                full.setdefault(path, set()).add(("reply", i, -1))
                text[path] = _edited(text.get(path), args) if what == "edit" else None
                found = COPY_AT.search(content)
                if found is not None and found.group(1) == path:
                    # An earlier compaction's copy: the file as it stood after this edit.
                    full[path] = {("reply", i, -1)}
                    base[path] = ("reply", i, -1)
                    text[path] = _from_numbered(content[found.end() :])
        kept: set[tuple[str, int, int]] = set()
        copies: dict[int, tuple[str, str]] = {}
        for path, members in full.items():
            edited = [
                i
                for kind, i, _ in members
                if kind == "reply"
                and (kind, i, -1) != base.get(path)
                and (self.replies.get(i) or {}).get("name") == "edit"
            ]
            current = text.get(path)
            if current is None or not edited or any(i >= last for _, i, _ in members):
                kept |= members
            else:
                copies[max(edited)] = (path, current)
        return kept, copies

    def _reply_index(self, i: int, k: int) -> int:
        """Where the reply to message `i`'s `k`th call is: by its id, or else by its place."""
        call_id = (self.messages[i].get("tool_calls") or [{}])[k].get("id")
        j = i + 1
        while j < len(self.messages) and self.messages[j]["role"] == "tool":
            if call_id is not None and self.messages[j].get("tool_call_id") == call_id:
                return j
            j += 1
        return i + 1 + k

    def _call(self, over: dict[str, Any] | None = None) -> tuple[dict[str, Any], Ending | None]:
        """One call, compacted first where the estimate is at the line. `over` is a call the
        server refused as over the model's window: the estimate read low, so this one is
        compacted whatever it says, and is made again (mqucifer/print-shop#178)."""
        self._trim_reasoning()
        line = self.limits.line()
        if over is not None or (self.last_prompt and self.estimate() >= line):
            before = self.estimate()
            self.compact()
            compacted = self.estimate()
            withheld = 0
            if compacted >= line:
                withheld = self._withhold_newest()
            self._record(
                "compacted",
                estimated=before,
                estimated_after=self.estimate(),
                prompt_before=self.last_prompt,
                before_call=self.requests + 1,
                **({"withheld_reasoning": withheld, "compacted_to": compacted} if withheld else {}),
                **({"over_window": over["n"]} if over is not None else {}),
            )
            self.compacted_before.append(self.requests + 1)
            restated = self.after_compaction() if self.after_compaction is not None else ""
            if withheld:
                restated = "\n\n".join(
                    one for one in (restated, WITHHELD.format(tokens=withheld)) if one
                )
            if restated:
                self.say(restated)
                self.notes_at.append(len(self.messages) - 1)
                self._record("compaction_note", index=len(self.messages) - 1)
            if self.estimate() >= line:
                full = {"estimated": self.estimate(), "limit": line}
                return {}, Ending("context_full", full)
        sent_chars = self._chars()
        estimated = self.estimate()
        body = {
            "model": self.alias,
            "messages": self.messages,
            "tools": self._offered(),
            "tool_choice": "auto",
            "max_tokens": self.limits.max_tokens,
        }
        if self.effort is not None:
            # The run's own effort, which LiteLLM lets beat the alias's (mqucifer/print-shop#509).
            # In the request's params, so `transcript.rebuild` and a replay send it too.
            body["reasoning_effort"] = self.effort
        self._request(body)
        n = self.requests
        at = datetime.now(UTC)
        began = time.monotonic()
        answer: dict[str, Any] = {}
        keep = getattr(self.send, "keep_stream", None)
        if callable(keep):
            keep(self.events.parent / "streams" / f"{n}.jsonl")
        attempt = malformed = 0
        # The kind of this call's last broken tool call, whose note each try after it carries,
        # after the history and never in it (mqucifer/print-shop#505). A `call_retry` between
        # keeps it: the model still hasn't been told, as the count isn't reset.
        noted: str | None = None
        while True:
            try:
                if noted is None:
                    answer = self.send(body)
                else:
                    self._record("malformed_note", n=n, type=noted, malformed=malformed)
                    answer = self.send({**body, "messages": with_note(self.messages, noted)})
                break
            except Malformed as exc:
                # The model's broken tool call, which the server refused: the same call is made
                # again at once, as sampling differs, and past the limit it's the model's ending,
                # never the server's (mqucifer/print-shop#501). Only the kind is kept. The count
                # is this call's: a `call_retry` between two broken replies doesn't reset it.
                malformed += 1
                again = malformed <= self.limits.malformed_retries
                # `type` is SGLang's error type: an event's `kind` is its own.
                bad = {"type": exc.kind, "malformed": malformed}
                self._record("malformed_call", n=n, again=again, **bad)
                if not again:
                    self.model_s += time.monotonic() - began
                    return {}, Ending("malformed_call", {"error": type(exc).__name__, **bad})
                noted = exc.kind
            except Exception as exc:  # noqa: BLE001 - any failed call has a named ending
                said: dict[str, Any] = {"error": type(exc).__name__, "attempts": attempt + 1}
                status = None
                if isinstance(exc, httpx.HTTPStatusError):
                    # The status only: the body can echo the request.
                    status = said["status"] = exc.response.status_code
                    if isinstance(exc, OverWindow) or (status == 400 and estimated >= line):
                        # Over the window: compacted and made again once, and a second time
                        # it's `context_full`, which a run meets with a new conversation.
                        said.update(
                            estimated=estimated,
                            limit=line,
                            window=self.limits.window,
                            said="the server" if isinstance(exc, OverWindow) else "the estimate",
                        )
                        self.model_s += time.monotonic() - began
                        self._record("over_window", n=n, again=over is None, **said)
                        if over is not None:
                            return {}, Ending("context_full", {**said, "over_window": 2})
                        return self._call(over={"n": n})
                passing = status in RETRY_STATUS or isinstance(
                    exc, httpx.TransportError | json.JSONDecodeError
                )
                if not passing or attempt >= self.limits.call_retries:
                    self.model_s += time.monotonic() - began
                    return {}, Ending("call_failed", said)
                self._record("call_retry", n=n, **said)
                self.sleep(self.limits.retry_wait_s * (attempt + 1))
                attempt += 1
        took = time.monotonic() - began
        self.last_seconds = took
        self.model_s += took
        self.calls += 1
        choices = answer.get("choices") if isinstance(answer, dict) else None
        message = (choices or [{}])[0].get("message") or {}
        thought = len(str(message.get("reasoning_content") or ""))
        self.reasoning_chars += thought
        used = usage(answer)
        self.last_prompt = int(used.get("prompt_tokens") or 0)
        self.last_chars = sent_chars
        self.usage.update(used)
        finish = (choices or [{}])[0].get("finish_reason")
        runaway = None
        if finish in ("length", "runaway"):
            reasoning = used.get("reasoning_tokens", 0)
            runaway = {
                "reasoning": reasoning,
                "content": used.get("completion_tokens", 0) - reasoning,
            }
            self.runaways.append(runaway)
        self._record(
            "call",
            n=n,
            response_id=answer.get("id") if isinstance(answer, dict) else None,
            at=at.isoformat(timespec="seconds"),
            seconds=round(took, 1),
            sent_chars=sent_chars,
            estimated=estimated,
            reasoning_chars=thought,
            served=dict(getattr(self.send, "served", None) or {}),
            finish=finish,
            message=message,
            usage=used,
            # The effort the call went with where the run gave one; a call without it went with
            # the alias's, as the run's `effort` event says (mqucifer/print-shop#509).
            **({"effort": body["reasoning_effort"]} if "reasoning_effort" in body else {}),
            **({"runaway": runaway} if runaway else {}),
            **(
                {"stream": answer["stream"]}
                if isinstance(answer, dict) and "stream" in answer
                else {}
            ),
        )
        if not choices:
            return {}, Ending("call_failed", {"error": "no choices"})
        return answer, None

    def _tools(self, tool_calls: list[Any]) -> Ending | None:
        pictures: list[tuple[str, str]] = []
        ending: Ending | None = None
        for call in tool_calls:
            function = (call.get("function") if isinstance(call, dict) else None) or {}
            name = function.get("name")
            call_id = call.get("id") if isinstance(call, dict) else None
            if ending is not None:
                # Every call needs its reply: this conversation goes on after a stop.
                self.messages.append(
                    {"role": "tool", "tool_call_id": call_id, "content": NOT_CARRIED_OUT}
                )
                continue
            args = _arguments(function.get("arguments"))
            judged = self._refused(name, args) or self.tools.call(name, function.get("arguments"))
            if self.only and judged.outcome == "ok" and name in ALLOWANCE:
                self.spent.add(ALLOWANCE[name])
                judged.reply = (judged.reply or "ok") + AFTER_ALLOWED.format(
                    left=self._left_said()
                )
            elif self.only and judged.outcome != "ok":
                if name == "ask" or name in self._stage()[0]:
                    # What it lacks can be made under the lock (mqucifer/print-shop#192).
                    judged.reply = (judged.reply or "") + LOCK_REFUSED.format(
                        open=self._lock_open_said()
                    )
                self._hit(name, judged.why, judged.reply)
            if self.lead is not None:
                judged = self.lead(name, judged)
            self.outcomes[judged.outcome] += 1
            if isinstance(name, str):
                self.by_tool[name] += 1
            info = {
                "name": name,
                "path": args.get("path"),
                "ok": judged.outcome == "ok",
                "ran": judged.outcome == "ok"
                and (name == "run" or "\n\nRan " in str(judged.reply or "")),
                # A read of the whole file, not part of it (`cad_eval`'s second review of #41).
                "whole": bool(judged.detail.get("whole")) if name == "read" else False,
            }
            index = len(self.messages)
            self.replies[index] = info
            self._record(
                "tool",
                index=index,
                info=info,
                name=name,
                outcome=judged.outcome,
                why=judged.why,
                arguments=function.get("arguments"),
                reply=judged.reply,
                **({"detail": judged.detail} if judged.detail else {}),
            )
            self.messages.append(
                {"role": "tool", "tool_call_id": call_id, "content": judged.reply or "ok"}
            )
            for picture in judged.images:
                pictures.append(picture)
                self._keep_picture(picture)
            ending = judged.ending
        if pictures:
            self._show(pictures)
        return ending

    def _refused(self, name: Any, args: dict[str, Any]) -> Judged | None:
        """What the session refuses before a tool sees it: any tool but the asking ones while only
        they're offered, beyond the lock's one build, run and check (mqucifer/print-shop#86), and a
        call that sends a compaction's note as its text (`noted`).

        - A `write` or `edit` whose text holds a note on any line. On `eval-tip-1` at call 109
          the model wrote a file whose whole text was a note, as earlier `write` calls looked
          after compaction (mqucifer/print-shop#47).
        - Any tool with a text argument, at any depth, that's only notes. On a lamp run the model
          sent `questions` as `(compacted: 1659 characters)`, and the run stopped for a person
          with an empty question (mqucifer/print-shop#329). Every tool gets it, so a new one
          does by default."""
        if not self._open(name, args):
            kind = ALLOWANCE.get(name) if isinstance(name, str) else None
            if kind is not None:
                spent = SPENT.format(what=SPENT_WHAT[kind]) + self._open_said()
                return Judged(str(name), "failed", spent, "ask_only_spent")
            return Judged(str(name), "failed", NOT_NOW + self._open_said(), "ask_only")
        if name in ("write", "edit"):
            for key in ("content", "new", "old"):
                said = args.get(key)
                note = noted(said, anywhere=True) if isinstance(said, str) else None
                if note is not None:
                    done = "written" if name == "write" else "changed"
                    path = args.get("path")
                    reply = NOTE_AS_TEXT.format(done=done, key=key, note=note, path=path)
                    return Judged(str(name), "failed", reply, "compaction_note")
        for key, said in _texts(args):
            note = noted(said, anywhere=False)
            if note is not None:
                reply = NOTE_AS_WORDS.format(key=key, note=note, name=name)
                return Judged(str(name), "failed", reply, "compaction_note")
        return None

    def _keep_picture(self, picture: tuple[str, str]) -> None:
        """A picture the model was shown, kept in the run's records beside its events."""
        views = self.events.parent / "views"
        views.mkdir(exist_ok=True)
        self.views += 1
        (views / f"{self.views}.png").write_bytes(base64.b64decode(picture[1]))
        self._record("picture", n=self.views, name=picture[0])

    def _show(self, pictures: list[tuple[str, str]]) -> None:
        """A turn's pictures, to the model as a message of their own: a tool's reply can't carry
        an image. Earlier ones are replaced by a note, through a rewrite the records keep."""
        for index, message in enumerate(self.messages):
            if message.get("role") == "user" and isinstance(message.get("content"), list):
                self.rewrite(index, SHOWN_BEFORE)
        names = ", ".join(f"`{name}`" for name, _ in pictures)
        content: list[dict[str, Any]] = [
            {"type": "text", "text": f"What you asked to see: {names}"}
        ]
        for _, image in pictures:
            content.append(
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image}"}}
            )
        self.messages.append({"role": "user", "content": content})

    def _record(self, kind: str, **detail: Any) -> None:
        event = {"kind": kind, "t": datetime.now(UTC).isoformat(timespec="seconds"), **detail}
        with self.events.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, default=str) + "\n")
        if self.heard is not None:
            self.heard(event)

    def snapshot(self) -> None:
        """What's come since the last request, so a resume goes on from this very message."""
        if self.logged < len(self.messages) or self.logged == 0:
            self._record(
                "snapshot",
                **{"from": self.logged, "append": copy.deepcopy(self.messages[self.logged :])},
            )
            self.logged = len(self.messages)

    def _ended(self, ending: Ending) -> Ending:
        if self.only:
            # An ending under the lock names what it refused and what the ask lacked
            # (mqucifer/print-shop#192).
            ending.said = {**ending.said, "lock": self.lock_said()}
        self._unlock()
        self.snapshot()
        self._record("ended", name=ending.name, said=ending.said)
        return ending


def _noted_call(called: dict[str, Any], why: str) -> dict[str, Any]:
    """A replaced call with its short arguments as they came and each long one a note."""
    function = called.get("function") or {}
    args = _arguments(function.get("arguments"))
    short: dict[str, Any] = {}
    for key, value in args.items():
        said = json.dumps(value)
        if len(said) <= SHORT_ARGUMENT or (
            isinstance(value, str) and NOTE_LINE.fullmatch(value)
        ):
            short[key] = value
        else:
            short[key] = COMPACTED.format(what=f"{len(said)} characters; {why}")
    if short == args:
        return called
    return {**called, "function": {**function, "arguments": json.dumps(short)}}


def noted(said: str, *, anywhere: bool) -> str | None:
    """The compaction's note `said` was sent as, cut short, or None. `anywhere` is for a file's
    text, which never has a note's line; otherwise it's words, which are a note only where
    nothing but notes is said. Words that quote a note among others are words."""
    found = NOTES.search(said)
    if found is None or (not anywhere and NOTES.sub("", said).strip()):
        return None
    return _cut(found.group(0).strip())


def _texts(value: Any, key: str = "") -> Iterator[tuple[str, str]]:
    """Each text in a call's arguments, at any depth, named as `variants[0].about`."""
    if isinstance(value, str):
        yield key, value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _texts(v, f"{key}.{k}" if key else str(k))
    elif isinstance(value, list):
        for n, v in enumerate(value):
            yield from _texts(v, f"{key}[{n}]")


def _and(said: list[str]) -> str:
    """Things in a sentence: `a`, `b` and `c`."""
    return said[0] if len(said) == 1 else ", ".join(said[:-1]) + f" and {said[-1]}"


def _named(names: Any) -> str:
    """Names in a sentence, each as code."""
    return _and([f"`{n}`" for n in names])


def _cut(line: str) -> str:
    return line if len(line) <= GIST_CHARS else f"{line[:GIST_CHARS]}…"


def _ran_gist(text: str) -> str:
    """A run's reply, `exit N after S s` and its output, as its exit and its last error: the last
    line that names one, or the last line it printed."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return ""
    head, rest = lines[0], lines[1:]
    errors = [line for line in rest if ERROR_LINE.match(line)]
    last = errors[-1] if errors else (rest[-1] if rest else "it printed nothing")
    return f"{head}; {_cut(last)}"


def gist(content: str) -> str:
    """What a tool reply keeps when compaction shrinks it: what failed and why. On `suncatcher-2`
    139 of the shrunk replies said only `exit 1`, and after a summary the model couldn't compare
    its failures (mqucifer/print-shop#39).

    - A bench answer keeps its exit and its verdict line, with the reason, or its usage error.
    - A run keeps its exit and its last error, or the last line it printed.
    - A `write` or `edit` that ran a script keeps its first line and what the run did.
    - Anything else keeps its first line, as before, and an exit alone gains the last line said."""
    text = content.strip()
    if not text:
        return ""
    body, ran, after = text.partition(RAN)
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    first = lines[0]
    if EXIT_ONLY.match(first):
        said = next(
            (line for line in lines if line.startswith(("verdict:", "usage error:"))), None
        )
        if said is not None:
            kept = f"{first}, {_cut(said)}"
        elif " after " in first:
            kept = _ran_gist(body)
        else:
            kept = f"{first}; {_cut(lines[-1]) if len(lines) > 1 else 'nothing else was said'}"
    else:
        kept = _cut(first)
    if ran:
        script, _, output = after.partition(": ")
        kept += f" Ran {script}: {_ran_gist(output)}"
    return kept


def _numbered(text: str) -> str:
    """A file's lines with their numbers, as `read` shows them."""
    return "\n".join(f"{n:5}| {line}" for n, line in enumerate(text.splitlines(), 1))


def _from_numbered(block: str) -> str | None:
    """Numbered lines back to the text, or None where they aren't 1, 2, 3... in order."""
    lines = []
    for n, line in enumerate(block.split("\n") if block else [], 1):
        found = NUMBERED.match(line)
        if found is None or int(found.group(1)) != n:
            return None
        lines.append(found.group(2))
    return "\n".join(lines)


def _from_read(reply: str) -> str | None:
    """The text a whole `read` showed: its head says `lines 1-N of N`."""
    head, _, rest = reply.partition("\n")
    found = re.search(r"lines 1-(\d+) of (\d+):$", head)
    if found is None or found.group(1) != found.group(2):
        return None
    text = _from_numbered(rest)
    return text if text is not None and len(text.splitlines()) == int(found.group(2)) else None


def _edited(text: str | None, args: dict[str, Any]) -> str | None:
    """An `edit` that was carried out, applied as `tools.WorkTools._edit` applies it, or None
    where it can't be: the text isn't known, or its lines aren't there once."""
    old, new = args.get("old"), args.get("new")
    if text is None or not isinstance(old, str) or not isinstance(new, str):
        return None
    old, new = _trim(old), _trim(new)
    lines, want = text.splitlines(), old.split("\n")
    at = [i for i in range(len(lines) - len(want) + 1) if lines[i : i + len(want)] == want]
    if len(at) != 1:
        return None
    i = at[0]
    changed = lines[:i] + (new.split("\n") if new else []) + lines[i + len(want) :]
    return "\n".join(changed) + ("\n" if text.endswith("\n") else "")


def _trim(text: str) -> str:
    """As `tools._trim`: one leading and one trailing newline off."""
    text = text[1:] if text.startswith("\n") else text
    return text[:-1] if text.endswith("\n") else text


def _sendable(tool_calls: list[Any]) -> list[Any]:
    """The calls as they can go back to the server, which refuses a past turn whose arguments
    aren't JSON, and ends the run. A reply cut off at the token limit leaves them empty or partial.
    The call was told back as malformed, and its event keeps what came."""
    fixed: list[Any] = []
    for call in tool_calls:
        function = call.get("function") or {} if isinstance(call, dict) else {}
        raw = function.get("arguments")
        try:
            json.loads(raw) if isinstance(raw, str) else None
        except ValueError:
            call = {**call, "function": {**function, "arguments": "{}"}}
        fixed.append(call)
    return fixed


def _arguments(raw: Any) -> dict[str, Any]:
    try:
        found = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def usage(answer: Any) -> dict[str, int]:
    """Token counts off a response as LiteLLM reports them; a shape nobody expected is none."""
    raw = answer.get("usage") if isinstance(answer, dict) else None
    if not isinstance(raw, dict):
        return {}
    found = {
        k: raw[k] for k in ("prompt_tokens", "completion_tokens") if isinstance(raw.get(k), int)
    }
    for key, detail in (
        ("reasoning_tokens", "completion_tokens_details"),
        ("cached_tokens", "prompt_tokens_details"),
        ("image_tokens", "prompt_tokens_details"),
    ):
        value = (raw.get(detail) or {}).get(key)
        if isinstance(value, int):
            found[key] = value
    return found
