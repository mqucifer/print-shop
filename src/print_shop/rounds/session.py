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
import posixpath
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
#: Where a reply carried a file's one current copy, in a run compacted before
#: mqucifer/print-shop#527: the records still count them.
COPY_AT = re.compile(r"\n\n\(compacted: `(.+?)` whole, as your last edit left it\. [^\n]*\)\n")
#: The most a compaction's note, quoted in a refusal, keeps of its line.
GIST_CHARS = 300
#: The newest turns a compaction keeps whole after the record (mqucifer/print-shop#527), only
#: the newest with its reasoning: the 527 study's replay of a long design run.
KEEP_TURNS = 3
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
#: The tools that only read: a call of one alone isn't acting, after a cut-off
#: (mqucifer/print-shop#525). On a design run a call cut off at the answer's limit was followed by
#: a `read` of its kept note, then by a second call that reasoned to the limit again with no tool.
READING = ("read", "lookup", "docs", "skill", "lessons")
#: Said in the reply to a call cut off at the answer's limit with no tool call: what the next
#: turn has to do (mqucifer/print-shop#525).
ACT_NEXT = (
    " Your next turn has to act: until a call of yours builds, runs, checks, asks or ends (a "
    "`read` alone doesn't), a turn that ends without calling a tool is refused."
)
#: What a turn that ends without a tool call is told, after a cut-off not yet followed by an
#: action (mqucifer/print-shop#525). It leads the reply that turn would have had.
REFUSED_AFTER_CUT = (
    "Refused: this turn ended without calling a tool, and call {cut} was cut off at the answer's "
    "limit with none either, with nothing built, run, checked or asked since. After a cut-off "
    "the next turn has to act. Call one tool now: {how}. Don't work it all out again in your "
    "reasoning first: what you settled is kept, and a check's reply will tell you more than "
    "reasoning can."
)
#: What a refused turn after a cut-off is pointed at, by what the cut call kept.
ACT_SCRIPT = "`write` the script kept in `{path}` as it stands, unfinished or not, and `run` it"
ACT_LOCKED = "`ask` what's missing and `send_ask`, or end with `blocked`, saying what's missing"
ACT_ANY = (
    "`write` and `run` what you have, one `bench` check of it, or `ask` what's missing and "
    "`send_ask`; or end with `blocked`, saying what's missing"
)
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
#: What an earlier compaction's note becomes: only the latest stays.
EARLIER_NOTE = "(compacted: an earlier compaction's note. The latest one, further on, says it now.)"
#: The old note's opening, for a run from before notes were kept by their place.
OLD_NOTE = "Compacted. Still failing, from `record/CHECKS.md`:"
#: Said in a compaction's note while the ask-only lock holds, before what it leaves open.
LOCK_STILL = "The ask-only lock set at call {at} still holds."
#: The latest run's reply, whole, after the record, where its turn is older than those a
#: compaction keeps (mqucifer/print-shop#527): a traceback or a figure it printed stays, as
#: compaction always kept it, so the model needn't run the script again to see it.
LATEST_RUN = "Your latest run's reply, whole, from your `{tool}` of `{path}`:\n\n{reply}"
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
    # Failed tries of one bench check with the same verdict before it runs again only after an
    # `ask` sent or its `set_aside` (mqucifer/print-shop#525): the nudge's own 4 (`nudge.AFTER`),
    # from which it has said to ask. A check that has failed the same way that often has given
    # its answer; on a design run one went on many times past it, nudged each time, never asked
    # about. 0 is never.
    same_verdict: int = 4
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
    # Asked at each compaction for the conversation a restart from the record would begin with,
    # the run's (mqucifer/print-shop#527): the newest turns follow it whole. None is this
    # conversation's own opening.
    from_the_record: Callable[[], list[dict[str, Any]]] | None = None
    # What the last compaction kept and dropped, for its `compacted` event.
    rebuilt: dict[str, Any] = field(default_factory=dict)
    # Each file's `write` and `edit` calls carried out, and the call of its latest, for the
    # run's main script, which a compaction gives whole (mqucifer/print-shop#527).
    changes: Counter[str] = field(default_factory=Counter)
    changed_at: dict[str, int] = field(default_factory=dict)
    # The latest reply that ran something: `run`'s, or a `write` or `edit` that ran: its tool,
    # its path and its text. A compaction gives it whole where its turn isn't kept.
    latest_run: dict[str, Any] | None = None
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
    # The last call cut off at the answer's limit with no tool call, until a call acts: anything
    # but `READING` (mqucifer/print-shop#525). While it's set, a turn that ends without a tool
    # call is refused. `cut_kept` is that call's kept note, and whether it held a script.
    cut_at: int = 0
    cut_kept: tuple[str, bool] | None = None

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
                self._changed(event.get("name"), event["info"], event.get("reply"))
                self.replies[int(event["index"])] = event["info"]
                if self.only and event["outcome"] == "ok" and event.get("name") in ALLOWANCE:
                    self.spent.add(ALLOWANCE[event["name"]])
                if self.only and event["outcome"] != "ok":
                    self._hit(event.get("name"), str(event.get("why") or ""), event.get("reply"))
                if event.get("name") not in READING:
                    self._acted()
            elif kind == "compacted":
                self.compactions += 1
                if "replies" in event:
                    # A conversation rebuilt from the record: the kept turns' replies, by their
                    # new places (mqucifer/print-shop#527).
                    self.replies = {int(i): info for i, info in event["replies"].items()}
                    self.notes_at = []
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
                if event.get("finish") == "length":
                    self.cut_at = self.quiet_at
                    kept = event.get("kept")
                    self.cut_kept = (str(kept), bool(event.get("script"))) if kept else None
            elif kind == "ended":
                # Each stop ends what a quiet call asked for: the model asked, or ended.
                self._unlock()
                self._acted()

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
            if any(_name_of(call) not in READING for call in tool_calls):
                self._acted()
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

    def _acted(self) -> None:
        """A call acted, or the turn ended in a stop: a cut-off no longer holds the next turn to
        a tool call (mqucifer/print-shop#525)."""
        self.cut_at = 0
        self.cut_kept = None

    def _after_cut(self, kept: tuple[str, bool] | None) -> str:
        """What leads the reply to a turn that ended without a tool call while a cut-off holds:
        why it's refused, and what to call. `kept` is the newest kept note, and whether it holds
        a script."""
        if not self.cut_at:
            return ""
        script = kept is not None and kept[1]
        if self.only:
            # Under the lock, only what it leaves open (mqucifer/print-shop#86, #192).
            left = self._left()
            if script and not {"build", "run"} & self.spent and kept is not None:
                how = f"{ACT_SCRIPT.format(path=kept[0])}, the lock's one build and run; or "
                how += ACT_LOCKED
            else:
                how = ACT_LOCKED + (f"; or first, you may still {_and(left)}" if left else "")
        elif script and kept is not None:
            how = ACT_SCRIPT.format(path=kept[0])
        else:
            how = ACT_ANY
        return REFUSED_AFTER_CUT.format(cut=self.cut_at, how=how) + "\n\n"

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
        asked what's missing (mqucifer/print-shop#99). A cut call's reply says the next turn has
        to act, and until a call does, anything but `READING`, a turn that ends without a tool
        call is refused, its reply led by why (mqucifer/print-shop#525). Nothing cuts a call or
        limits thinking."""
        asking = self._asking()
        if not {"ask", "blocked"} <= set(asking):
            return QUIET
        n = self.requests
        # A cut-off not yet followed by an action refuses this turn (mqucifer/print-shop#525).
        after_cut = self.cut_at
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
        if finish == "length":
            reply += ACT_NEXT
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
        # This call's own kept note, if it has one, is the newer to point at.
        refused = self._after_cut((kept_at, script) if kept_at else self.cut_kept)
        if finish == "length":
            self.cut_at = n
            self.cut_kept = (kept_at, script) if kept_at else None
        reply = refused + reply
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
            **({"after_cut": after_cut} if refused else {}),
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
        """A new conversation from the record, with the newest turns whole
        (mqucifer/print-shop#527): `from_the_record`'s messages, the conversation a restart from
        the record would begin with, then the last `KEEP_TURNS` turns as they stand, only the
        newest with its reasoning. With no `from_the_record`, the record is this conversation's
        own opening, everything before its first turn.

        Compaction used to prune the conversation in place: it dropped reasoning, shrank replies
        to gists, turned texts into notes and kept one current copy of each edited file
        (mqucifer/print-shop#47, mqucifer/print-shop#78). It never dropped a turn, and every
        turn left a few hundred tokens behind for good. On a long design run at xhigh effort it
        kept several times what a restart from the record needed, and the calls between
        compactions fell to a handful (`~/print-shop/proofs/compaction-527/`).

        - A turn is an assistant message and all that came after it: its tool replies, its
          pictures and anything said to the model. One cut off at the answer's limit was sent
          back without its reasoning already (mqucifer/print-shop#47), and stays so.
        - An earlier compaction's note among the kept turns becomes a note, so only the latest
          stays whole.
        - It's kept as a snapshot from the conversation's first message, `why` `compacted`, so
          `transcript.rebuild` replays it, and `compacted` gives the kept replies' facts, so a
          resume has them.
        """
        turns = [i for i, m in enumerate(self.messages) if m["role"] == "assistant"]
        if not turns:
            self.rebuilt = {}
            self.compactions += 1
            return
        kept = min(KEEP_TURNS, len(turns))
        at, newest = turns[-kept], turns[-1]
        if self.from_the_record is not None:
            opening = self.from_the_record()
        else:
            opening = copy.deepcopy(self.messages[: turns[0]])
        ran = self.latest_run
        if ran is not None and not any(
            info.get("ran") for i, info in self.replies.items() if i >= at
        ):
            opening = [*opening, {"role": "user", "content": LATEST_RUN.format(**ran)}]
        # A person's words the record gives again, as a resume's note, are said once.
        given = "\n\n".join(str(m.get("content")) for m in opening if m["role"] == "user")
        notes = set(self.notes_at)
        tail: list[dict[str, Any]] = []
        moved: dict[int, int] = {}
        for i in range(at, len(self.messages)):
            m = self.messages[i]
            content = m.get("content")
            if m["role"] == "assistant" and i != newest and m.get("reasoning_content"):
                m = {**m, "reasoning_content": ""}
            elif m["role"] == "user" and (
                i in notes or str(content or "").startswith(OLD_NOTE)
            ):
                # An earlier compaction's note, or one from a run before notes were kept by
                # their place, found by how it opens.
                m = {**m, "content": EARLIER_NOTE}
            elif (
                m["role"] == "user"
                and isinstance(content, str)
                and content.strip()
                and content.strip() in given
            ):
                continue
            moved[i] = len(opening) + len(tail)
            tail.append(m)
        dropped = turns[: len(turns) - kept]
        replies = {moved[i]: info for i, info in self.replies.items() if i in moved}
        self.rebuilt = {
            "from_the_record": self.from_the_record is not None,
            "opening": len(opening),
            "turns_kept": kept,
            "turns_dropped": len(dropped),
            "reasoning_dropped": sum(
                1 for i in turns if i != newest and self.messages[i].get("reasoning_content")
            ),
            "replies": {str(i): info for i, info in replies.items()},
        }
        self.messages = [*opening, *tail]
        self.replies = replies
        self.notes_at = []
        self.logged = 0
        self.snapshot(why="compacted")
        self.compactions += 1

    def _changed(self, name: Any, info: dict[str, Any], reply: Any) -> None:
        """A `write` or `edit` carried out, counted for its file as one path however it's named;
        and a reply that ran something, kept as the latest run's."""
        path = info.get("path")
        if name in ("write", "edit") and info.get("ok") and isinstance(path, str):
            named = plain_path(path)
            self.changes[named] += 1
            self.changed_at[named] = self.requests
        if info.get("ran"):
            self.latest_run = {"tool": name, "path": path, "reply": str(reply or "")}

    def _lock_still(self) -> str:
        """What a compaction's note says while the ask-only lock holds: a conversation rebuilt
        from the record no longer has the quiet reply that set it (mqucifer/print-shop#527)."""
        if not self.only:
            return ""
        said = LOCK_STILL.format(at=self.lock_at) + STILL_ONLY
        left = self._left()
        if left:
            said += STILL_ALLOWED.format(left=_and(left))
        return said + self._open_said()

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
                **self.rebuilt,
                **({"withheld_reasoning": withheld, "compacted_to": compacted} if withheld else {}),
                **({"over_window": over["n"]} if over is not None else {}),
            )
            self.compacted_before.append(self.requests + 1)
            restated = self.after_compaction() if self.after_compaction is not None else ""
            parts = [restated, self._lock_still()]
            if withheld:
                parts.append(WITHHELD.format(tokens=withheld))
            restated = "\n\n".join(one for one in parts if one)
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
            self._changed(name, info, judged.reply or "ok")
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

    def snapshot(self, why: str = "") -> None:
        """What's come since the last request, so a resume goes on from this very message. `why`
        is said where it isn't that: `compacted` for a conversation compaction rebuilt."""
        if self.logged < len(self.messages) or self.logged == 0:
            self._record(
                "snapshot",
                **{"from": self.logged, "append": copy.deepcopy(self.messages[self.logged :])},
                **({"why": why} if why else {}),
            )
            self.logged = len(self.messages)

    def _ended(self, ending: Ending) -> Ending:
        if self.only:
            # An ending under the lock names what it refused and what the ask lacked
            # (mqucifer/print-shop#192).
            ending.said = {**ending.said, "lock": self.lock_said()}
        self._unlock()
        self._acted()
        self.snapshot()
        self._record("ended", name=ending.name, said=ending.said)
        return ending


def plain_path(path: str) -> str:
    """A path in the work folder as one name, as the tools resolve it: `./a.py` is `a.py`. A
    `work/` prefix is a folder of that name to them, and stays."""
    return posixpath.normpath(path.strip())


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


def _name_of(call: Any) -> Any:
    """A tool call's tool, as the model named it."""
    function = (call.get("function") if isinstance(call, dict) else None) or {}
    return function.get("name")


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
