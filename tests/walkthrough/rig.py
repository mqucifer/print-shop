"""The walkthrough's rig (mqucifer/print-shop#387): the real phone pages over a made-up shop, in a
real phone's browser, every step kept.

- **The shop** is `tests/test_queue.py`'s made-up one, its real `PrintQueue` over a real `Daemon`,
  with a fake printer and broker, a recorded slice and a scripted model. The model's questions
  call is held until a path lets it go, or fails, as a path says (`HeldModel`).
- **The page** is the real request handler (`handler_for`), with the daemon as its Start, as
  `print_job.py --queue` serves it.
- **The browser** is Playwright's WebKit as an iPhone. Each request it makes is handed to the
  handler in this process, through a fake socket at a home-network phone's address, as
  `tests/test_phone_start.py`'s `Browser` does. No port is opened, and nothing leaves the process.
- **Each step** is kept in the path's folder: a full-page screenshot, the page's HTML, what was
  pressed to get there, and what the queue said at the terminal meanwhile. `write_index` lays
  every path out in one `index.html`.

It runs under `tests/conftest.py`'s guards: nothing reaches a printer, the broker, Home
Assistant, the model or the Mac's ledger.
"""

from __future__ import annotations

import html
import json
import re
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

from print_shop.orchestrator.daemon import Daemon
from print_shop.orchestrator.kept import Waits
from print_shop.orchestrator.print_queue import Asked, Need, Preparing, PrintQueue
from print_shop.phone.confirm import Confirms
from print_shop.phone.phones import Phones
from print_shop.phone.server import COOKIE, handler_for
from print_shop.phone.shop import Shop as PhoneShop
from print_shop.runtime import job_profiles
from print_shop.setup import Proposer
from print_shop.slicer.orca import BedType
from print_shop.slicer.store import Store
from tests.test_phone_start import PHONE, _Conn, _parse, home
from tests.test_queue import Shop as QueueShop
from tests.test_review import _model
from tests.test_waits_for_you import _top_question

#: As long as anything in the made-up shop should take.
WAIT_S = 30.0
#: An iPhone's screen, as the approved phone screens were proven at (mqucifer/print-shop#221).
DEVICE = "iPhone 12"


def wait_until(ok: Callable[[], bool], within_s: float = WAIT_S, what: str = "") -> None:
    end = time.monotonic() + within_s
    while not ok():
        if time.monotonic() > end:
            raise TimeoutError(f"it never happened: {what}" if what else "it never happened")
        time.sleep(0.05)


class HeldModel:
    """The model's questions call, as a path wants it: answered at once, held until `release`,
    or failed (`fail`). A held call that's let go of after the person went on comes to
    nothing, as the real one does."""

    def __init__(self, *, held: bool = False, fails: str = "") -> None:
        self._go = threading.Event()
        if not held:
            self._go.set()
        self.fails = fails
        self.calls = 0

    def release(self) -> None:
        self._go.set()

    def __call__(self, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        self.calls += 1
        self._go.wait(WAIT_S * 4)
        if self.fails:
            raise RuntimeError(self.fails)
        return _top_question(system, user, schema)


@dataclass
class Step:
    n: int
    title: str
    pressed: str
    url: str
    said: list[str]
    shot: str
    page: str


@dataclass
class Path_:
    """One path through the queue, as it was walked."""

    name: str
    title: str
    about: str
    steps: list[Step] = field(default_factory=list)
    ended: str = ""


class Walk:
    """One path walked: the shop, the queue, the page and the browser, and its steps kept."""

    def __init__(self, browser: Any, device: dict[str, Any], out: Path, tmp: Path, path: Path_,
                 model: HeldModel) -> None:
        self.out = out / path.name
        self.out.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.model = model
        tmp.mkdir(parents=True, exist_ok=True)
        self.made = QueueShop(tmp)
        self.phones = Phones(tmp / "phones.sqlite")
        self._stack = ExitStack()
        self._stack.callback(self.made.ledger.close)
        try:
            self.daemon: Daemon = self._stack.enter_context(self.made.daemon())
            self.queue: PrintQueue = self._stack.enter_context(PrintQueue(
                daemon=self.daemon, workdir=self.made.work, ledger=self.made.ledger,
                profiles_for=lambda material, into: job_profiles(
                    material, into, bed=BedType.TEXTURED_PEI, store_root=self.made.store),
                preparing=Preparing(
                    slicer=self.made.slicer,
                    proposer=Proposer(ask=_model, ask_questions=model),
                    store=Store(self.made.store)),
                at_once=2,
            ))
            # A held model call is let go of before the queue is put by.
            self._stack.callback(model.release)
            self.shop = PhoneShop(self.made.ledger_path, queue=self.queue, daemon=self.daemon)
            self.handler: type = handler_for(home=home(), phones=self.phones,
                                             starts=self.daemon, confirms=Confirms(),
                                             shop=self.shop)
            self.origin = home().origin
            self._cookie = ""
            self._said_at = 0
            self.landed = "/"
            self.context = browser.new_context(**device)
            self._stack.callback(self.context.close)
            self.page = self.context.new_page()
            self.page.route("**/*", self._serve)
            self.page.set_default_timeout(WAIT_S * 1000)
        except BaseException:
            self._stack.close()
            raise

    # -- the browser's requests, served in this process -------------------------

    def _serve(self, route: Any) -> None:
        request = route.request
        url = urlsplit(request.url)
        if f"{url.scheme}://{url.netloc}" != self.origin:
            route.abort()
            return
        path = url.path + (f"?{url.query}" if url.query else "")
        headers = {name.title(): request.headers[name]
                   for name in ("origin", "content-type", "referer", "user-agent")
                   if name in request.headers}
        reply = self._send(request.method, path, request.post_data_buffer or b"", headers)
        # WebKit's route can't be fulfilled with a redirect: it's followed here, as the phone's
        # browser would, and where it landed is kept for the step.
        for _ in range(5):
            if reply.status not in (301, 302, 303, 307) or not reply.header("Location"):
                break
            went = urlsplit(reply.header("Location"))
            path = (went.path or "/") + (f"?{went.query}" if went.query else "")
            reply = self._send("GET", path, b"", {"User-Agent": headers.get("User-Agent", "")})
        if request.is_navigation_request():
            self.landed = path
        route.fulfill(status=reply.status, body=reply.raw.encode(), headers={
            k: v for k, v in reply.headers if k.lower() not in ("set-cookie", "content-length")})

    def _send(self, method: str, path: str, body: bytes, extra: dict[str, str]) -> Any:
        sent = {"Host": urlsplit(self.origin).netloc, **extra}
        if self._cookie:
            sent["Cookie"] = f"{COOKIE}={self._cookie}"
        if body:
            sent["Content-Length"] = str(len(body))
        raw = f"{method} {path} HTTP/1.1\r\n" + "".join(
            f"{k}: {v}\r\n" for k, v in sent.items() if v) + "\r\n"
        conn = _Conn(raw.encode("latin-1") + body)
        self.handler(conn, (PHONE, 50123), SimpleNamespace())
        reply = _parse(bytes(conn.out))
        for key, value in reply.headers:
            if key.lower() == "set-cookie" and value.startswith(f"{COOKIE}="):
                self._cookie = value.split(";")[0].split("=", 1)[1]
        return reply

    # -- moving through the pages ----------------------------------------------

    def sign_in(self) -> None:
        code = self.phones.mint("Made-up phone")
        self.page.goto(f"{self.origin}/pair")
        self.page.fill("input[name=code]", code)
        self.page.locator("form button[type=submit]").first.click()
        self.page.wait_for_load_state()

    def goto(self, where: str) -> None:
        self.page.goto(f"{self.origin}{where}")

    def press(self, words: str) -> str:
        """The one button, or else the one link, whose words are exactly these, pressed as a
        person would. Returns its words, as the step records them. Fails where none or more
        than one has them, so a step never records a button other than the one pressed."""
        for role in ("button", "link"):
            found = self.page.get_by_role(role, name=words, exact=True)
            count = found.count()
            if count > 1:
                raise LookupError(f"{count} {role}s say {words!r}: say which")
            if count == 1:
                found.click()
                self.page.wait_for_load_state()
                return words
        shown = self.page.get_by_role("button").all_inner_texts()
        raise LookupError(f"no button or link says {words!r}; the buttons say {shown}")

    def press_one_of(self, *choices: str) -> str:
        """The one of these the page shows, pressed: for a button whose words differ by path.
        Returns the words of the one pressed."""
        there = [w for w in choices
                 if self.page.get_by_role("button", name=w, exact=True).count()]
        if len(there) != 1:
            raise LookupError(f"expected one of {choices}, the page shows {there}")
        return self.press(there[0])

    def step(self, title: str, pressed: str = "") -> None:
        """This page, kept as the path's next step."""
        n = len(self.path.steps) + 1
        stem = f"{n:02d}-{_slug(title)}"
        self.page.screenshot(path=str(self.out / f"{stem}.png"), full_page=True)
        (self.out / f"{stem}.html").write_text(self.page.content())
        said = self.queue.said(self._said_at)
        self._said_at += len(said)
        self.path.steps.append(Step(
            n=n, title=title, pressed=pressed, url=self.landed,
            said=list(said), shot=f"{self.path.name}/{stem}.png",
            page=f"{self.path.name}/{stem}.html"))

    # -- the queue, as a path waits on it ---------------------------------------

    def need(self, job_id: str, need: Need) -> Asked:
        def found() -> bool:
            asked = self.queue.asked(job_id)
            return asked is not None and asked.need is need

        wait_until(found, what=f"{job_id[:8]} to need {need}")
        asked = self.queue.asked(job_id)
        assert asked is not None
        return asked

    def waits(self, job_id: str, waits: Waits) -> None:
        wait_until(lambda: self.made.waits(job_id) is waits,
                   what=f"{job_id[:8]} to wait at {waits}")

    def reading(self, job_id: str) -> None:
        wait_until(lambda: self.queue.reading(job_id) is not None,
                   what=f"the model to be reading {job_id[:8]}")

    def close(self) -> None:
        self._stack.close()


def _slug(words: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", words.lower()).strip("-")[:50] or "step"


@contextmanager
def walking(browser: Any, device: dict[str, Any], out: Path, tmp: Path, path: Path_,
            model: HeldModel) -> Iterator[Walk]:
    walk = Walk(browser, device, out, tmp, path, model)
    try:
        walk.sign_in()
        yield walk
    except Exception as exc:
        path.ended = f"It stopped here: {type(exc).__name__}: {exc}"
        with suppress(Exception):  # the page that stopped it may itself be gone
            walk.step("Where it stopped")
        raise
    finally:
        walk.close()


# --------------------------------------------------------------------------
# The index: every path, step by step
# --------------------------------------------------------------------------

_STYLE = """
:root { --bg: #fafaf7; --fg: #1d1d1b; --muted: #66645e; --line: #dcdad3; --card: #ffffff;
        --said: #f1efe8; --stop: #9b2c1f; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #161615; --fg: #ecebe6; --muted: #a5a39b; --line: #34332f; --card: #1f1f1d;
          --said: #262623; --stop: #f08a7a; }
}
* { box-sizing: border-box; }
body { margin: 0; padding: 16px; background: var(--bg); color: var(--fg);
       font: 15px/1.45 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }
main { max-width: 1100px; margin: 0 auto; }
h1 { font-size: 22px; margin: 0 0 4px; }
h2 { font-size: 18px; margin: 32px 0 4px; }
p { margin: 4px 0; }
.muted { color: var(--muted); }
nav a { margin-right: 12px; }
.steps { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
         gap: 16px; margin-top: 12px; }
.step { background: var(--card); border: 1px solid var(--line); border-radius: 10px;
        padding: 12px; }
.step h3 { font-size: 15px; margin: 0 0 4px; }
.step img { width: 100%; border: 1px solid var(--line); border-radius: 6px; margin-top: 8px; }
.said { background: var(--said); border-radius: 6px; padding: 6px 8px; margin-top: 6px;
        font: 12px/1.4 ui-monospace, Menlo, monospace; white-space: pre-wrap;
        overflow-wrap: anywhere; }
.stop { color: var(--stop); font-weight: 600; }
code { font: 13px ui-monospace, Menlo, monospace; }
"""


def write_index(out: Path, paths: list[Path_]) -> Path:
    """Every path walked, each step with what was pressed, the page and the terminal's lines."""
    (out / "walk.json").write_text(json.dumps(
        [{"name": p.name, "title": p.title, "about": p.about, "ended": p.ended,
          "steps": [s.__dict__ for s in p.steps]} for p in paths], indent=1))
    e = html.escape
    body = ["<main><h1>The queue, path by path</h1>",
            "<p class=\"muted\">Made-up shop, real phone pages, WebKit as an iPhone. "
            f"Walked {e(time.strftime('%Y-%m-%d %H:%M'))}. Tap a screen for its full size.</p>",
            "<nav>" + "".join(f"<a href=\"#{e(p.name)}\">{e(p.title)}</a>" for p in paths)
            + "</nav>"]
    for p in paths:
        body.append(f"<h2 id=\"{e(p.name)}\">{e(p.title)}</h2><p>{e(p.about)}</p>")
        if p.ended:
            body.append(f"<p class=\"stop\">{e(p.ended)}</p>")
        body.append("<div class=\"steps\">")
        for s in p.steps:
            said = (f"<div class=\"said\">Terminal: {e(chr(10).join(s.said))}</div>"
                    if s.said else "")
            pressed = f"<p class=\"muted\">Pressed: {e(s.pressed)}</p>" if s.pressed else ""
            body.append(
                f"<div class=\"step\"><h3>{s.n}. {e(s.title)}</h3>{pressed}"
                f"<p class=\"muted\"><code>{e(s.url)}</code></p>{said}"
                f"<a href=\"{e(s.shot)}\"><img src=\"{e(s.shot)}\" loading=\"lazy\" "
                f"alt=\"{e(s.title)}\"></a></div>")
        body.append("</div>")
    body.append("</main>")
    index = out / "index.html"
    index.write_text(
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        f"<title>Queue walkthrough</title><style>{_STYLE}</style></head>"
        f"<body>{''.join(body)}</body></html>")
    return index
