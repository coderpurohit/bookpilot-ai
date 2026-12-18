"""Agent 7 — KDP Publishing (real browser automation with Playwright).

Design rules (enforced in code):
* A visible Chromium window is used; the user signs in themselves. BookPilot
  never sees or stores the Amazon password, and never touches CAPTCHA/OTP.
* Every value typed into KDP is read back. Anything that cannot be located or
  verified becomes a *manual action* with exact instructions; it is never
  reported as done.
* The final Publish click happens only after the user's explicit approval
  (recorded by the API) and the publish-time compliance check passing.
* "Submitted" is recorded only when KDP shows a confirmation or the Bookshelf
  shows the title in review/live. Otherwise the state stays unconfirmed.

All Playwright calls happen on one dedicated thread (Playwright's sync API is
not thread-safe); the API enqueues commands.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import queue
import re
import sys
import threading
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .. import activity, services
from ..config import get_settings
from ..database import session_scope
from ..models import Project, utcnow
from ..storage import sub as project_sub
from . import service
from .compliance import evaluate

log = logging.getLogger("bookpilot.kdp")

SELECTORS_PATH = Path(os.environ.get("BOOKPILOT_KDP_SELECTORS") or Path(__file__).with_name("kdp_selectors.json"))
LANG_LABELS = {"en": "English", "es": "Spanish", "fr": "French", "de": "German", "it": "Italian",
               "pt": "Portuguese", "nl": "Dutch", "ja": "Japanese"}

# Checks that concern the publish step only; they are not required before uploading starts.
PUBLISH_ONLY = {"kdp_details", "kdp_content", "kdp_pricing", "kdp_preview"}


def load_selectors() -> dict:
    return json.loads(SELECTORS_PATH.read_text(encoding="utf-8"))


class ManualStep(Exception):
    """Raised inside a flow when the user must act in the browser."""

    def __init__(self, action: dict):
        super().__init__(action.get("title"))
        self.action = action


@dataclass
class Cmd:
    name: str
    project_id: str | None
    kwargs: dict = field(default_factory=dict)


class KdpAgent:
    def __init__(self) -> None:
        self._q: queue.Queue[Cmd | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._pw = None
        self._ctx = None
        self._page = None
        self._closed_flag = False
        self.project_id: str | None = None
        self._busy: str | None = None
        self._url: str | None = None
        self._last_auth_check = 0.0
        self.sel = load_selectors()

    # ------------------------------------------------------------------ public API (any thread)
    def enqueue(self, name: str, project_id: str | None, **kwargs: Any) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._loop, name="bookpilot-kdp", daemon=True)
            self._thread.start()
        self._q.put(Cmd(name, project_id, kwargs))

    def status(self) -> dict:
        return {
            "browser_open": self._ctx is not None and not self._closed_flag,
            "active_project": self.project_id,
            "busy": self._busy,
            "current_url": self._url,
            "queued": self._q.qsize(),
        }

    def shutdown(self) -> None:
        if self._thread and self._thread.is_alive():
            self._q.put(None)

    # ------------------------------------------------------------------ worker loop
    def _loop(self) -> None:
        if sys.platform == "win32":  # Playwright needs a Proactor loop for its driver subprocess
            asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
        handlers: dict[str, Callable] = {
            "connect": self._connect, "continue": self._continue, "manual_done": self._manual_done,
            "publish": self._publish, "check_status": self._check_status, "close": self._close,
            "retry_step": self._retry_step, "survey": self._survey,
        }
        while True:
            try:
                cmd = self._q.get(timeout=2)
            except queue.Empty:
                self._tick()
                continue
            if cmd is None:
                self._close(None)
                return
            self._busy = cmd.name
            try:
                if cmd.project_id:
                    self.project_id = cmd.project_id
                handlers[cmd.name](cmd.project_id, **cmd.kwargs)
            except ManualStep as m:
                service.set_manual(cmd.project_id, m.action)
                self._snapshot(cmd.project_id, f"manual_{m.action.get('type')}")
            except Exception as e:  # noqa: BLE001
                self._handle_error(cmd, e)
            finally:
                self._busy = None
                self._refresh_url()

    def _handle_error(self, cmd: Cmd, e: Exception) -> None:
        log.error("KDP command %s failed: %s\n%s", cmd.name, e, traceback.format_exc())
        pid = cmd.project_id
        if not pid:
            return
        step = cmd.kwargs.get("step") or cmd.name
        msg = f"{type(e).__name__}: {str(e).splitlines()[0][:400] if str(e) else ''}"
        if "Executable doesn't exist" in str(e) or "browserType.launch" in str(e).lower():
            msg = ("The browser for KDP automation could not start: " + str(e).splitlines()[0][:300] +
                   " — run 'python -m playwright install chromium', or set BOOKPILOT_KDP_BROWSER_CHANNEL=chrome "
                   "to use your installed Google Chrome.")
        elif self._ctx is not None and self._browser_gone():
            msg = "The KDP browser window was closed. Reconnect to continue from the last completed step."
        service.fail(pid, step, msg)
        shot = self._snapshot(pid, f"error_{step}")
        service.set_manual(pid, {
            "type": "automation_error", "step": step,
            "title": "Automation could not complete this step",
            "instructions": [
                f"What happened: {msg}",
                "KDP's page may have changed, been slow, or shown a prompt BookPilot does not recognise.",
                "Option A: click 'Retry step'.",
                "Option B: complete this step yourself in the KDP browser window, then click 'I've completed it'.",
            ],
            "screenshot": shot, "can_retry": True,
        })

    def _tick(self) -> None:
        if self._ctx is None:
            return
        if self._browser_gone():
            self._cleanup_closed()
            return
        self._refresh_url()
        pid = self.project_id
        if not pid or time.monotonic() - self._last_auth_check < 2:
            return
        self._last_auth_check = time.monotonic()
        s = service.get(pid)
        if s.state == "awaiting_auth":
            try:
                if self._is_authenticated():
                    self._on_authenticated(pid)
            except Exception as e:  # noqa: BLE001
                log.debug("auth poll: %s", e)

    # ------------------------------------------------------------------ browser lifecycle
    def _launch(self) -> None:
        if self._ctx is not None and not self._browser_gone():
            return
        from playwright.sync_api import sync_playwright

        s = get_settings()
        s.kdp_profile_dir.mkdir(parents=True, exist_ok=True)
        if self._pw is None:
            self._pw = sync_playwright().start()
        kwargs: dict[str, Any] = {
            "user_data_dir": str(s.kdp_profile_dir),
            "headless": s.kdp_headless,
            "viewport": None,
            "accept_downloads": True,
            "args": ["--start-maximized"],
        }
        if s.kdp_browser_channel:
            kwargs["channel"] = s.kdp_browser_channel
        if s.kdp_browser_executable:
            kwargs["executable_path"] = s.kdp_browser_executable
        try:
            self._ctx = self._pw.chromium.launch_persistent_context(**kwargs)
        except Exception as first:  # noqa: BLE001
            if s.kdp_browser_channel or s.kdp_browser_executable:
                raise  # the user chose this browser: report its error as it is
            # Playwright's own Chromium is missing or broken: use the installed Chrome, then Edge.
            self._ctx = None
            for channel in ("chrome", "msedge"):
                try:
                    self._ctx = self._pw.chromium.launch_persistent_context(**kwargs, channel=channel)
                    log.warning("Playwright Chromium failed (%s); using installed %s for KDP", first, channel)
                    activity.record(self.project_id, f"Playwright's Chromium is not available; using your installed "
                                    f"{'Google Chrome' if channel == 'chrome' else 'Microsoft Edge'} for KDP",
                                    stage="kdp_auth", level="warning")
                    break
                except Exception as e:  # noqa: BLE001
                    log.warning("KDP browser channel %s failed: %s", channel, e)
            if self._ctx is None:
                raise first
        self._closed_flag = False
        self._ctx.on("close", lambda *_: setattr(self, "_closed_flag", True))
        self._ctx.set_default_timeout(15000)
        self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        activity.record(self.project_id, "Opened the KDP browser window", stage="kdp_auth")

    def _browser_gone(self) -> bool:
        if self._ctx is None:
            return True
        if self._closed_flag:
            return True
        try:
            return len(self._ctx.pages) == 0
        except Exception:  # noqa: BLE001
            return True

    def _cleanup_closed(self) -> None:
        pid = self.project_id
        try:
            if self._ctx:
                self._ctx.close()
        except Exception:  # noqa: BLE001
            pass
        self._ctx = self._page = None
        self._url = None
        if pid:
            s = service.get(pid)
            if s.state in service.BROWSER_DEPENDENT:
                service.update(pid, state="not_connected",
                               last_error="The KDP browser window was closed. Progress is saved; reconnect to resume.")

    def _close(self, project_id: str | None, **_: Any) -> None:
        pid = project_id or self.project_id
        try:
            if self._ctx:
                self._ctx.close()
        except Exception:  # noqa: BLE001
            pass
        self._ctx = self._page = None
        if self._pw:
            try:
                self._pw.stop()
            except Exception:  # noqa: BLE001
                pass
            self._pw = None
        if pid:
            s = service.get(pid)
            if s.state in service.BROWSER_DEPENDENT:
                service.update(pid, state="not_connected")

    @property
    def page(self):
        if self._page is None or self._page.is_closed():
            pages = self._ctx.pages if self._ctx else []
            if not pages:
                raise RuntimeError("The KDP browser has no open window.")
            self._page = pages[0]
        return self._page

    def _refresh_url(self) -> None:
        try:
            self._url = self._current_url() if self._ctx else None
        except Exception:  # noqa: BLE001
            self._url = None

    # ------------------------------------------------------------------ helpers
    def _url_for(self, key: str, doc_id: str | None = None) -> str:
        base = get_settings().kdp_base_url.rstrip("/")
        return self.sel["urls"][key].format(base=base, doc_id=doc_id or "")

    def _goto(self, url: str) -> None:
        self.page.goto(url, wait_until="domcontentloaded", timeout=60000)
        try:
            self.page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:  # noqa: BLE001
            pass
        if re.search(self.sel["auth"]["signin_url_regex"], self.page.url):
            raise ManualStep(self._auth_action("KDP asked you to sign in again."))

    def _current_url(self) -> str:
        """Live URL. ``page.url`` is only refreshed while Playwright processes events,
        so an idle poll must ask the page itself."""
        try:
            return self.page.evaluate("() => location.href")
        except Exception:  # noqa: BLE001  (mid-navigation: execution context destroyed)
            try:
                self.page.wait_for_timeout(300)
            except Exception:  # noqa: BLE001
                pass
            return self.page.url

    def _is_authenticated(self) -> bool:
        url = self._current_url()
        if re.search(self.sel["auth"]["signin_url_regex"], url):
            return False
        base = get_settings().kdp_base_url.rstrip("/")
        host_root = re.match(r"https?://[^/]+", base).group(0) if re.match(r"https?://[^/]+", base) else base
        if url.startswith(host_root) and re.search(r"/(bookshelf|title-setup|reports)", url):
            return True
        return bool(re.search(self.sel["auth"]["signed_in_url_regex"], url))

    def _auth_action(self, reason: str = "") -> dict:
        return {
            "type": "auth", "title": "Sign in to Amazon KDP in the browser window",
            "instructions": [x for x in [
                reason,
                "Use the Chromium window BookPilot opened (it may be behind this one).",
                "Sign in with your own Amazon KDP account. Complete any one-time passcode, CAPTCHA or identity "
                "check yourself — BookPilot never sees your password.",
                "When your KDP Bookshelf is showing, BookPilot detects it automatically.",
            ] if x],
        }

    def _require_auth(self, pid: str) -> None:
        if not self._is_authenticated():
            try:
                self._goto(self._url_for("bookshelf"))
            except ManualStep:
                pass
            if not self._is_authenticated():
                service.update(pid, state="awaiting_auth")
                raise ManualStep(self._auth_action("Your KDP session is not signed in."))

    def _locate(self, spec: dict, fmt: dict | None = None, root=None):
        root = root or self.page
        for sel in spec.get("selectors", []):
            sel = sel.format(**(fmt or {})) if fmt else sel
            try:
                loc = root.locator(sel)
                if loc.count() > 0:
                    return loc.first
            except Exception:  # noqa: BLE001
                continue
        label = spec.get("label")
        if label:
            try:
                loc = root.get_by_label(re.compile(label, re.I))
                if loc.count() > 0:
                    return loc.first
            except Exception:  # noqa: BLE001
                pass
        return None

    def _fill_text(self, name: str, spec: dict, value: str, fmt: dict | None = None) -> dict:
        value = (value or "").strip()
        loc = self._locate(spec, fmt)
        if loc is None:
            return {"field": name, "status": "not_found", "value": value}
        loc.fill(value)
        actual = (loc.input_value() or "").strip()
        return {"field": name, "status": "verified" if actual == value else "mismatch", "value": value,
                "actual": actual if actual != value else None}

    def _radio_by_question(self, spec: dict):
        """Find a radio by the question's wording and the answer's label, e.g. the "No" under
        "...sexually explicit...". Used when KDP's element IDs/names have changed."""
        q, answer = spec.get("question_text"), spec.get("answer")
        if not q or not answer:
            return None
        try:
            sections = (self.page.locator("fieldset, section, div, li")
                        .filter(has_text=re.compile(q, re.I))
                        .filter(has=self.page.locator("input[type='radio']")))
            n = sections.count()
            if not n:
                return None
            # The innermost matching container is the question itself.
            sec = sections.nth(n - 1)
            radio = sec.get_by_role("radio", name=re.compile(rf"^\s*{re.escape(answer)}\b", re.I))
            if radio.count():
                return radio.first
            lab = sec.locator("label").filter(has_text=re.compile(rf"^\s*{re.escape(answer)}\b", re.I))
            if lab.count():
                inner = lab.first.locator("input[type='radio']")
                return inner.first if inner.count() else lab.first
        except Exception as e:  # noqa: BLE001
            log.info("radio lookup by question failed: %s", e)
        return None

    def _checkbox_by_question(self, spec: dict):
        q = spec.get("question_text")
        loc = self._locate(spec)
        if loc is not None or not q:
            return loc
        try:
            # Live KDP draws it as <div role="checkbox" aria-label="By clicking this, I confirm …">.
            role = self.page.get_by_role("checkbox", name=re.compile(q, re.I))
            if role.count():
                return role.first
            boxes = (self.page.locator("label, div, li, span")
                     .filter(has_text=re.compile(q, re.I))
                     .filter(has=self.page.locator("input[type='checkbox']")))
            n = boxes.count()
            if n:
                inner = boxes.nth(n - 1).locator("input[type='checkbox']")
                return inner.first if inner.count() else None
        except Exception as e:  # noqa: BLE001
            log.info("checkbox lookup by wording failed: %s", e)
        return None

    def _unticked_attestation(self) -> str | None:
        """KDP's own "I confirm that my answers are accurate" box, shown after a new upload.

        BookPilot never ticks a legal attestation for you: it stops and asks you to tick it.
        Returns the box's wording when it is present and unticked."""
        spec = self.sel["content"].get("answers_confirmation")
        if not spec:
            return None
        loc = self._checkbox_by_question(spec)
        try:
            if loc is not None and loc.is_visible() and not loc.is_checked():
                label = loc.evaluate("el => { const l = el.labels && el.labels[0]; "
                                     "const by = el.getAttribute('aria-labelledby'); "
                                     "return (l && l.innerText) || el.getAttribute('aria-label') || "
                                     "(by && (document.getElementById(by.split(' ')[0]) || {}).innerText) || "
                                     "el.closest('label, div').innerText || ''; }")
                return re.sub(r"\s+", " ", label).strip()[:300] or "Confirm your answers are accurate."
        except Exception:  # noqa: BLE001
            pass
        return None

    def _set_radio(self, name: str, spec: dict) -> dict:
        loc = self._locate(spec)
        # KDP mirrors answers in <input type="hidden"> fields with the same name: never "click" those.
        if loc is None or loc.evaluate("el => el.tagName === 'INPUT' && el.type === 'hidden'"):
            loc = self._radio_by_question(spec)
        if loc is None:
            return {"field": name, "status": "not_found"}
        try:
            loc.check(timeout=5000)
        except Exception:  # noqa: BLE001  (styled radios often hide the input)
            try:
                loc.check(force=True, timeout=5000)
            except Exception:  # noqa: BLE001
                loc.click(force=True)
        try:
            ok = loc.is_checked()
        except Exception:  # noqa: BLE001
            try:  # a <label>: check the radio it controls
                ok = bool(loc.evaluate("l => { const r = l.control || l.querySelector('input'); "
                                       "return !!(r && r.checked); }"))
            except Exception:  # noqa: BLE001
                ok = False
        return {"field": name, "status": "verified" if ok else "mismatch"}

    def _set_checkbox(self, name: str, spec: dict, checked: bool) -> dict:
        loc = self._locate(spec)
        if loc is None:
            return {"field": name, "status": "not_found"}
        try:
            loc.set_checked(checked, timeout=5000)
        except Exception:  # noqa: BLE001
            loc.set_checked(checked, force=True, timeout=5000)
        return {"field": name, "status": "verified" if loc.is_checked() == checked else "mismatch"}

    def _select(self, name: str, spec: dict, label: str) -> dict:
        loc = self._locate(spec)
        if loc is None:
            return {"field": name, "status": "not_found", "value": label}
        try:
            loc.select_option(label=label, timeout=5000)
        except Exception:  # noqa: BLE001
            try:
                loc.select_option(label=label, force=True, timeout=5000)
            except Exception:  # noqa: BLE001
                return {"field": name, "status": "mismatch", "value": label}
        actual = loc.evaluate("el => el.options[el.selectedIndex] ? el.options[el.selectedIndex].text : ''")
        return {"field": name, "status": "verified" if label.lower() in (actual or "").lower() else "mismatch",
                "value": label, "actual": actual}

    _COUNTERS_JS = """() => {
        const out = [];
        for (const el of document.querySelectorAll('body *')) {
            if (el.children.length > 3) continue;
            const t = (el.innerText || '').replace(/\\s+/g, ' ');
            const m = t.match(/^\\s*([\\d,]+)\\s*remaining characters\\s*$/i);
            if (m) out.push(parseInt(m[1].replace(/,/g, ''), 10));
        }
        return out;
    }"""

    def _counters(self) -> list[int]:
        try:
            return self.page.evaluate(self._COUNTERS_JS) or []
        except Exception:  # noqa: BLE001
            return []

    def _set_richtext(self, name: str, spec: dict, html: str) -> dict:
        """Fill a rich-text editor (KDP uses CKEditor) so that *KDP* registers the text.

        On the live site, text set through the editor's API shows up in the box but KDP's own
        listeners never see it: the "remaining characters" counter stays at 4000 and saving fails
        with "Enter a description". KDP only counts real key presses. So BookPilot types the text
        with real keyboard events and verifies with KDP's counter, not with what the box shows.
        """
        target_text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()
        short = target_text[:80] + ("…" if len(target_text) > 80 else "")
        norm = lambda t: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", t or "")).strip()  # noqa: E731
        paragraphs = [norm(p) for p in re.split(r"</p>|<br\s*/?>|\n\s*\n", html) if norm(p)]
        before = self._counters()

        def registered() -> tuple[bool, str]:
            after = self._counters()
            if after:
                # KDP counts characters it registered: the counter must have dropped by about the text length.
                best = min(after)
                want = max(1, int(len(target_text) * 0.8))
                return (min(before or [best + want]) - best >= want or best <= 4000 - want,
                        f"KDP counter shows {best} remaining")
            try:  # no counter on the page: fall back to the editor's own data
                got = self.page.evaluate("() => { const C = window.CKEDITOR; if (!C) return null;"
                                         " const n = Object.keys(C.instances); return n.length ?"
                                         " C.instances[n[0]].getData() : null; }")
                if got is not None:
                    return norm(got) == norm(" ".join(paragraphs)) or norm(got) == target_text, "editor data"
            except Exception:  # noqa: BLE001
                pass
            return False, "no counter found"

        # 1. Real keyboard input into the editor frame (fires the editor's and KDP's own events).
        for fsel in spec.get("frames", []):
            try:
                if self.page.locator(fsel).count() == 0:
                    continue
                body = self.page.frame_locator(fsel).locator("body")
                body.click()
                self.page.keyboard.press("Control+A")
                self.page.keyboard.press("Delete")
                for i, para in enumerate(paragraphs):
                    if i:
                        self.page.keyboard.press("Enter")
                    self.page.keyboard.type(para)
                self.page.wait_for_timeout(800)
                ok, how = registered()
                shown = norm(body.inner_text())
                if ok:
                    return {"field": name, "status": "verified", "value": short, "method": f"typed ({how})"}
                log.info("typed description not registered by KDP (%s); shown=%r", how, shown[:60])
                break
            except Exception as e:  # noqa: BLE001
                log.info("typing into %s failed: %s", fsel, e)
                continue

        # 2. CKEditor API, then a real key press so KDP's listeners fire.
        try:
            has_api = self.page.evaluate(
                """(h) => { const C = window.CKEDITOR; if (!C || !C.instances) return false;
                           const n = Object.keys(C.instances); if (!n.length) return false;
                           const ed = C.instances[n[0]]; ed.setData(h); ed.updateElement(); ed.fire('change');
                           return true; }""", html)
            if has_api:
                for fsel in spec.get("frames", []):
                    if self.page.locator(fsel).count():
                        self.page.frame_locator(fsel).locator("body").click()
                        self.page.keyboard.press("Control+End")
                        self.page.keyboard.type(" ")
                        self.page.keyboard.press("Backspace")
                        break
                self.page.wait_for_timeout(800)
                ok, how = registered()
                if ok:
                    return {"field": name, "status": "verified", "value": short, "method": f"editor API ({how})"}
        except Exception as e:  # noqa: BLE001
            log.info("CKEditor API not usable for %s: %s", name, e)

        # 3. A plain, visible textarea.
        for tsel in spec.get("textareas", []):
            loc = self.page.locator(tsel)
            if loc.count() and loc.first.is_visible():
                loc.first.fill(html)
                ok = loc.first.input_value().strip() == html.strip()
                return {"field": name, "status": "verified" if ok else "mismatch", "value": short}
        return {"field": name, "status": "mismatch", "value": short,
                "note": "The text may show in the box, but KDP did not register it (its character counter did not "
                        "change). Click into the description box and type a space, or paste the description again."}

    def _click(self, spec: dict) -> bool:
        loc = self._locate(spec)
        if loc is None:
            return False
        loc.click()
        return True

    def _page_errors(self, section: str) -> list[str]:
        out = []
        for sel in self.sel.get(section, {}).get("error_selectors", []) or self.sel["content"]["error_selectors"]:
            try:
                loc = self.page.locator(sel)
                for i in range(min(loc.count(), 5)):
                    t = re.sub(r"\s+", " ", loc.nth(i).inner_text()).strip()
                    if t and t not in out:
                        out.append(t[:300])
            except Exception:  # noqa: BLE001
                continue
        # A summary box repeats the individual messages: keep the shortest distinct ones.
        out.sort(key=len)
        kept: list[str] = []
        for t in out:
            if not any(k in t for k in kept):
                kept.append(t)
        return kept

    def _wait_for_text(self, patterns: list[str], timeout_s: float, error_section: str = "content",
                       label: str = "") -> tuple[str, str]:
        """Poll the page until a success pattern appears or a visible error shows up."""
        rx = re.compile("|".join(f"(?:{p})" for p in patterns), re.I)
        deadline = time.monotonic() + timeout_s
        last_progress = 0.0
        while time.monotonic() < deadline:
            try:
                text = self.page.inner_text("body", timeout=5000)
            except Exception:  # noqa: BLE001
                text = ""
            m = rx.search(text)
            if m:
                return "success", text[max(0, m.start() - 80): m.end() + 120]
            errors = self._page_errors(error_section)
            if errors:
                return "error", " | ".join(errors)
            if self.project_id and time.monotonic() - last_progress > 15:
                last_progress = time.monotonic()
                waited = int(timeout_s - (deadline - time.monotonic()))
                activity.record(self.project_id, f"Waiting for KDP: {label} ({waited}s)", stage="kdp_content",
                                level="debug")
            time.sleep(2)
        return "timeout", ""

    def _snapshot(self, pid: str | None, name: str) -> str | None:
        if not pid or self._ctx is None or self._browser_gone():
            return None
        try:
            ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
            path = project_sub(pid, "kdp") / f"{ts}_{re.sub(r'[^a-z0-9_]+', '_', name.lower())}.png"
            self.page.screenshot(path=str(path), full_page=True, timeout=20000)
            service.add_evidence(pid, name, url=self.page.url, screenshot=path.name)
            self._save_page_map(path.with_suffix(".formmap.json"))
            return path.name
        except Exception as e:  # noqa: BLE001
            log.warning("screenshot failed: %s", e)
            return None

    _PAGE_MAP_JS = """() => {
        const txt = (el) => (el ? (el.innerText || el.textContent || '') : '').replace(/\\s+/g, ' ').trim().slice(0, 120);
        const labelOf = (el) => {
            if (el.labels && el.labels.length) return txt(el.labels[0]);
            const a = el.getAttribute('aria-label'); if (a) return a.slice(0, 120);
            const by = el.getAttribute('aria-labelledby');
            if (by) return txt(document.getElementById(by.split(' ')[0]));
            return txt(el.closest('label'));
        };
        const questionOf = (el) => {
            let n = el.parentElement;
            for (let i = 0; n && i < 6; i++, n = n.parentElement) {
                const t = txt(n); if (t.length > 25) return t;
            }
            return '';
        };
        const out = [];
        document.querySelectorAll('input, select, textarea, button, [role=radio], [role=checkbox], [role=combobox], iframe, a[role=button]').forEach((el) => {
            if (el.type === 'hidden' && !el.name) return;
            out.push({
                tag: el.tagName.toLowerCase(), type: el.getAttribute('type') || '', id: el.id || '',
                name: el.getAttribute('name') || '', role: el.getAttribute('role') || '',
                value_attr: (el.type === 'radio' || el.type === 'checkbox') ? (el.getAttribute('value') || '') : '',
                label: labelOf(el), text: (el.tagName === 'BUTTON' || el.tagName === 'A') ? txt(el) : '',
                question: (el.type === 'radio' || el.type === 'checkbox') ? questionOf(el) : '',
                classes: (el.className && typeof el.className === 'string') ? el.className.slice(0, 120) : '',
                visible: !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length),
                src: el.tagName === 'IFRAME' ? (el.getAttribute('src') || '').split('?')[0].slice(0, 120) : '',
            });
        });
        const heads = [...document.querySelectorAll('h1,h2,h3,h4,legend')].map(txt).filter(Boolean).slice(0, 80);
        return {url: location.origin + location.pathname, headings: heads, elements: out,
                editors: {ckeditor4: !!(window.CKEDITOR && window.CKEDITOR.instances),
                          ckeditor4_instances: window.CKEDITOR && window.CKEDITOR.instances ? Object.keys(window.CKEDITOR.instances) : []}};
    }"""

    def _save_page_map(self, path: Path) -> None:
        """Save the page's form structure (element ids, names, labels, buttons; never values
        typed into fields) so selector changes on Amazon's side can be fixed from facts."""
        try:
            data = self.page.evaluate(self._PAGE_MAP_JS)
            path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        except Exception as e:  # noqa: BLE001
            log.info("page map not saved: %s", e)

    def _doc_id_from_url(self) -> str | None:
        m = re.search(self.sel["doc_id_regex"], self.page.url)
        return m.group(1) if m and m.group(1).lower() != "new" else None

    def _data(self, pid: str) -> dict:
        with session_scope() as db:
            m = services.metadata_dict(services.metadata(db, pid))
            b = services.latest_build(db, pid)
            c = services.selected_cover(db, pid)
            s = services.submission(db, pid, create=True)
            from .. import writing
            return {"meta": m, "build_path": b.path if b else None, "build_id": b.id if b else None,
                    "cover_path": c.path if c else None, "cover_id": c.id if c else None,
                    "opts": writing.ensure_ai_disclosure(db, pid, s), "confs": dict(s.confirmations or {}),
                    "doc_id": s.kdp_document_id}

    def _compliance_gate(self, pid: str, for_action: str) -> None:
        with session_scope() as db:
            project = db.get(Project, pid)
            result = evaluate(db, project, for_action=for_action)
        fails = [c for c in result["checks"] if c["blocking"] and c["status"] == "fail"
                 and (for_action == "publish" or c["id"] not in PUBLISH_ONLY)]
        if fails:
            raise ManualStep({
                "type": "compliance", "title": "Resolve these requirements before continuing",
                "instructions": [f"{c['label']}: {c['message']}" for c in fails],
                "blocking": True,
            })

    # ------------------------------------------------------------------ flows
    def _connect(self, pid: str, **_: Any) -> None:
        fresh = self._ctx is None or self._browser_gone()
        if fresh and not get_settings().kdp_remember_login:
            # Start signed out: Amazon asks for the email and password of whichever account you use.
            import shutil
            try:
                if self._ctx is not None:
                    self._ctx.close()
            except Exception:  # noqa: BLE001
                pass
            self._ctx = self._page = None
            shutil.rmtree(get_settings().kdp_profile_dir, ignore_errors=True)
            activity.record(pid, "Starting KDP signed out — sign in with the account you want to use",
                            stage="kdp_auth")
        self._launch()
        service.set_manual(pid, None)
        service.update(pid, last_error=None)
        self._goto_safe(self._url_for("bookshelf"))
        if self._is_authenticated():
            self._on_authenticated(pid)
        else:
            service.update(pid, state="awaiting_auth")
            service.set_manual(pid, self._auth_action())

    def _goto_safe(self, url: str) -> None:
        try:
            self._goto(url)
        except ManualStep:
            pass

    def _on_authenticated(self, pid: str) -> None:
        s = service.get(pid)
        service.set_manual(pid, None)
        if (s.steps or {}).get("auth", {}).get("status") != "done":
            service.set_step(pid, "auth", "done", {"url": self.page.url})
        self._snapshot(pid, "authenticated_bookshelf")
        s = service.get(pid)
        service.update(pid, state=service.state_for_progress(s), last_error=None)
        activity.record(pid, "Signed in to KDP — automation can continue", stage="kdp_auth")

    def _continue(self, pid: str, **_: Any) -> None:
        self._launch()
        self._require_auth(pid)
        s = service.get(pid)
        if s.state in service.TERMINAL or s.submitted_at:
            return self._check_status(pid)
        nxt = service.next_step(s)
        service.set_manual(pid, None)
        if nxt == "details":
            self._details(pid)
        elif nxt == "content":
            self._content(pid)
        elif nxt == "preview":
            service.update(pid, state="awaiting_preview")
            raise ManualStep(self._preview_action())
        elif nxt == "pricing":
            self._pricing(pid)
        elif nxt == "publish":
            service.update(pid, state="awaiting_final_approval")

    def _retry_step(self, pid: str, step: str | None = None, **_: Any) -> None:
        self._continue(pid)

    # -------- details
    def _details(self, pid: str, mode: str = "auto") -> None:
        self._compliance_gate(pid, "upload")
        d = self._data(pid)
        meta, opts = d["meta"], d["opts"]
        service.set_step(pid, "details", "in_progress")
        if d["doc_id"]:
            self._goto(self._url_for("details", d["doc_id"]))
        elif mode == "adopt":
            doc = self._doc_id_from_url()
            if not doc:
                raise ManualStep({"type": "duplicate_found", "title": "Open the existing draft first",
                                  "instructions": ["In the KDP window, open the existing draft's 'Kindle eBook "
                                                   "Details' page, then choose 'Use the draft that is open'."],
                                  "options": ["adopt", "create_new"]})
            service.update(pid, kdp_document_id=doc, kdp_draft_url=self.page.url)
        else:
            if mode != "create_new":
                dup = self._find_on_bookshelf(meta["title"])
                if dup:
                    raise ManualStep({
                        "type": "duplicate_found",
                        "title": f"A title named “{meta['title']}” already exists on your Bookshelf",
                        "instructions": [
                            "To avoid creating a duplicate book, decide how to proceed:",
                            "• Use existing draft: open that draft's details page in the KDP window, then choose "
                            "'Use the draft that is open'.",
                            "• Create a new title anyway: only if the existing one is a different book.",
                        ],
                        "evidence": dup[:300], "options": ["adopt", "create_new"],
                    })
            self._goto(self._url_for("new_ebook"))
            if "title-setup" not in self.page.url:
                raise ManualStep({"type": "open_new_ebook", "title": "Open a new Kindle eBook form",
                                  "instructions": ["In the KDP window: Bookshelf → '+ Create' → 'Kindle eBook' → "
                                                   "'Create eBook'.",
                                                   "When the 'Kindle eBook Details' form is showing, click Continue "
                                                   "here."]})
        sd = self.sel["details"]
        results = []
        lang = LANG_LABELS.get(meta.get("language") or "en", "English")
        results.append(self._select("language", sd["language"], lang))
        for f in ("title", "subtitle", "edition", "author_prefix", "author_first", "author_middle", "author_last"):
            val = str(meta.get(f) or "")
            if not val and not sd[f].get("required"):
                continue
            results.append(self._fill_text(f, sd[f], val))
        if meta.get("contributors"):
            results.append({"field": "contributors", "status": "manual",
                            "value": ", ".join(f"{c.get('role')}: {c.get('first', '')} {c.get('last', '')}".strip()
                                               for c in meta["contributors"])})
        if meta.get("series_name"):
            results.append({"field": "series", "status": "manual",
                            "value": f"{meta['series_name']} #{meta.get('series_number') or ''}"})
        results.append(self._set_richtext("description", sd["description"], meta.get("description") or ""))
        results.append(self._set_radio("rights", sd["rights_public_domain" if opts.get("rights") == "public_domain"
                                                    else "rights_own"]))
        results.append(self._set_radio("adult_content", sd["adult_yes" if meta.get("adult_content") else "adult_no"]))
        for i, kw in enumerate((meta.get("keywords") or [])[:7]):
            r = self._fill_text(f"keyword_{i + 1}", sd["keyword"], kw, {"i": i})
            results.append(r)
        cats = self._book_categories(meta)
        results.append(self._choose_categories(pid, cats, self._category_hints(meta)))
        problems = [r for r in results if r["status"] in ("not_found", "mismatch")]
        needs_you = [r for r in results if r["status"] == "manual"]
        service.set_step(pid, "details", "in_progress", {"fields": results})
        self._snapshot(pid, "details_filled")
        if not problems and not needs_you:
            # Everything was filled and verified on KDP's own page: save and move on, no stop.
            activity.record(pid, f"KDP details filled and verified ({len(results)} fields, categories: "
                                 f"{results[-1]['value']}) — saving", stage="kdp_upload")
            return self._details_save(pid)
        service.update(pid, state="ready_for_upload")
        instructions = ["Review the 'Kindle eBook Details' page in the KDP window."]
        cat = results[-1]
        if cat["status"] != "verified":
            instructions.append("Categories: click 'Choose categories' in KDP, pick up to 3 and save them. "
                                "Suggestions: " + ("; ".join(cats) or "none"))
        if any(r["field"] == "contributors" for r in results):
            instructions.append("Contributors: add them with 'Add contributors' (values listed below).")
        if any(r["field"] == "series" for r in results):
            instructions.append("Series: link the series using 'Add series details'.")
        if problems:
            instructions.append(f"{len(problems)} field(s) could not be filled or verified automatically — enter "
                                "them yourself (values below).")
        instructions.append("Do not click Publish. When the page looks right, click 'Continue' here and BookPilot "
                            "will click 'Save and Continue'.")
        raise ManualStep({"type": "review_details", "title": "Finish the details page",
                          "instructions": instructions, "fields": results, "can_retry": True})

    # -------- categories (KDP's category picker)
    @staticmethod
    def _cat_norm(t: str) -> str:
        t = (t or "").lower().replace("&", " and ")
        return re.sub(r"[^a-z0-9]+", " ", t).strip()

    def _cat_score(self, cand: str, part: str) -> int:
        c, p = self._cat_norm(cand), self._cat_norm(part)
        if not c or not p:
            return 0
        if c == p:
            return 3
        if c.startswith(p) or p.startswith(c):
            return 2 if min(len(c), len(p)) >= 4 else 0
        return 1 if len(p) >= 5 and (p in c or c in p) else 0

    # KDP's own category names for wording the AI (or a person) often uses instead. Tried in order,
    # and only against what KDP's picker really offers at that moment.
    _TOP_ALIASES = {
        "personal development": ["Self-Help"], "personal growth": ["Self-Help"], "self improvement": ["Self-Help"],
        "motivation": ["Self-Help"], "inspiration": ["Self-Help"], "nonfiction self help": ["Self-Help"],
        "psychology": ["Health, Fitness & Dieting", "Self-Help", "Medical Books"],
        "mental health": ["Health, Fitness & Dieting", "Self-Help"], "wellness": ["Health, Fitness & Dieting"],
        "health": ["Health, Fitness & Dieting"], "fitness": ["Health, Fitness & Dieting"],
        "spirituality": ["Religion & Spirituality"], "religion": ["Religion & Spirituality"],
        "mindfulness": ["Self-Help", "Religion & Spirituality"],
        "science fiction": ["Science Fiction & Fantasy"], "fantasy": ["Science Fiction & Fantasy"],
        "thriller": ["Mystery, Thriller & Suspense"], "mystery": ["Mystery, Thriller & Suspense"],
        "fiction": ["Literature & Fiction"], "novel": ["Literature & Fiction"], "poetry": ["Literature & Fiction"],
        "business": ["Business & Money"], "finance": ["Business & Money"], "money": ["Business & Money"],
        "technology": ["Computers & Technology"], "computer": ["Computers & Technology"],
        "memoir": ["Biographies & Memoirs"], "biography": ["Biographies & Memoirs"],
        "parenting": ["Parenting & Relationships"], "relationships": ["Parenting & Relationships"],
        "cooking": ["Cookbooks, Food & Wine"], "food": ["Cookbooks, Food & Wine"],
        "education": ["Education & Teaching"], "science": ["Science & Math"],
        "children": ["Children's eBooks"], "teen": ["Teen & Young Adult"],
        "philosophy": ["Politics & Social Sciences", "Nonfiction"],
    }
    _PLACE_ALIASES = {
        "personal growth": ["Personal Transformation", "Motivational"],
        "personal development": ["Personal Transformation", "Motivational"],
        "self improvement": ["Personal Transformation", "Motivational"],
        "self discovery": ["Personal Transformation"], "change": ["Personal Transformation"],
        "motivation": ["Motivational", "Success"], "inspiration": ["Motivational"],
        "coping": ["Stress Management", "Emotions", "Mental Health"],
        "resilience": ["Stress Management", "Emotions", "Motivational"],
        "healing": ["Emotions", "Personal Transformation"], "grief": ["Death & Grief", "Emotions"],
        "anxiety": ["Anxieties & Phobias", "Anxiety Disorders", "Stress Management"],
        "stress": ["Stress Management"], "mental health": ["Mental Health", "Emotions", "Stress Management"],
        "psychology": ["Psychology & Counseling", "Mental Health", "Emotions"],
        "mindfulness": ["Meditation", "Stress Management", "Spiritual"],
        "productivity": ["Time Management", "Self-Management"], "habits": ["Self-Management", "Personal Transformation"],
        "confidence": ["Self-Esteem"], "self esteem": ["Self-Esteem"],
        "communication": ["Communication & Social Skills"],
    }
    _CAT_STOP = {"and", "the", "of", "for", "in", "a", "to", "general", "books", "book", "kindle", "other"}

    def _cat_tokens(self, t: str) -> set[str]:
        out = set()
        for w in self._cat_norm(t).split():
            if w in self._CAT_STOP or len(w) < 3:
                continue
            out.add(re.sub(r"(?:ies|es|s|ing|al)$", "", w) if len(w) > 5 else w)
        return out

    def _match_category(self, offered: list[str], wanted: str) -> tuple[int, int]:
        """(index, strength) of the offered name that fits `wanted`: 3 = the same name, 2 = one starts
        with the other, 1 = the closest name by known synonyms or shared words. (-1, 0) = none."""
        scored = [(self._cat_score(o, wanted), -len(o), i) for i, o in enumerate(offered)]
        best = max(scored, default=(0, 0, -1))
        return (best[2], best[0]) if best[0] >= 2 else (-1, 0)

    def _close_category(self, offered: list[str], wanted: str, aliases: dict[str, list[str]]) -> int:
        w = f" {self._cat_norm(wanted)} "
        for key in sorted(aliases, key=len, reverse=True):
            if f" {key} " in w:
                for name in aliases[key]:
                    for i, o in enumerate(offered):
                        if self._cat_norm(o) == self._cat_norm(name):
                            return i
        tw = self._cat_tokens(wanted)
        best, at = 0.0, -1
        for i, o in enumerate(offered):
            to = self._cat_tokens(o)
            if to and tw:
                share = len(to & tw) / max(len(to), len(tw))
                if share > best:
                    best, at = share, i
        return at if best >= 0.5 else -1

    def _category_dialog(self):
        for sel in ("[role=dialog]:visible", ".a-popover-modal:visible", ".a-popover:visible",
                    ".a-modal-scroller:visible"):
            loc = self.page.locator(sel).filter(has_text=re.compile(r"save categories|category|categories", re.I))
            if loc.count():
                return loc.last
        return None

    def _wait_category_dialog(self, is_open: bool, ms: int = 10000):
        waited = 0
        while True:
            dlg = self._category_dialog()
            if (dlg is not None) == is_open or waited >= ms:
                return dlg
            self.page.wait_for_timeout(250)
            waited += 250

    # The part of the picker being worked on: the last "Category" dropdown (each "Add another category"
    # adds one), the sub-category dropdowns under it and the placement checkboxes next to it.
    _PICKER_JS = """(dlg) => {
        const clean = (t) => (t || '').replace(/\\s+/g, ' ').trim();
        const sels = [...dlg.querySelectorAll('select')].map((el, i) => ({el, i,
            options: [...el.options].map((o) => clean(o.textContent)),
            value: clean((el.options[el.selectedIndex] || {}).textContent)}));
        const key = (s) => s.options.join('|');
        const tops = sels.length ? sels.filter((s) => key(s) === key(sels[0])) : [];
        const open = tops.find((s) => /^(select|choose|$)/i.test(s.value));
        const top = open || tops[tops.length - 1] || null;
        const next = top ? tops[tops.indexOf(top) + 1] : null;
        const follows = (a, b) => !!(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
        const mine = (el) => !top || (follows(top.el, el) && !(next && follows(next.el, el)));
        const textOf = (el) => {
            const by = el.getAttribute('aria-labelledby');
            const l = (el.labels && el.labels[0]) || el.closest('label') || (by && document.getElementById(by.split(' ')[0]));
            return clean((l && (l.innerText || l.textContent)) || el.getAttribute('aria-label') ||
                         (el.parentElement ? el.parentElement.innerText : '') || el.value);
        };
        const boxes = [...dlg.querySelectorAll('input[type=checkbox]')].map((el, i) => ({el, i}))
            .filter((b) => mine(b.el))
            .map((b) => ({i: b.i, text: textOf(b.el), checked: b.el.checked, key: b.el.id + '/' + b.el.className}))
            .filter((b) => b.text);
        const slim = (s) => s && ({i: s.i, options: s.options, value: s.value});
        const n = clean(dlg.innerText).match(/(\\d+)\\s+out of\\s+(\\d+)/i);
        return {top: slim(top), tops: tops.length, subs: sels.filter((s) => !tops.includes(s) && mine(s.el)).map(slim),
                boxes, count: n ? parseInt(n[1], 10) : null,
                busy: !!dlg.querySelector('[aria-busy=true]') || /\\bloading\\b/i.test(dlg.innerText)};
    }"""

    def _picker(self, dlg) -> dict:
        return dlg.evaluate(self._PICKER_JS)

    def _wait_picker(self, dlg, before: dict, ms: int = 10000) -> dict | None:
        """KDP loads sub-categories and placements after each choice. Returns the new state once it
        differs from `before` and has settled; None if nothing changed (then nothing is ticked)."""
        def sig(st: dict) -> tuple:
            return (st["tops"], [s["options"] for s in st["subs"]], [(b["text"], b["key"]) for b in st["boxes"]])
        waited, last = 0, None
        while waited < ms:
            self.page.wait_for_timeout(350)
            waited += 350
            st = self._picker(dlg)
            if sig(st) != sig(before) and not st["busy"]:
                if last is not None and sig(st) == last:
                    return st
                last = sig(st)
            else:
                last = None
        return None

    def _select_in(self, sel, label: str) -> bool:
        """Choose an option in a <select>. Amazon's pages hide the real <select> behind a styled
        button (a-native-dropdown), so a hidden one is set directly and its change event fired,
        which is what Amazon's dropdown script listens to."""
        try:
            if sel.is_visible():
                sel.select_option(label=label, timeout=5000)
            else:
                sel.evaluate("""(s, label) => {
                    const o = [...s.options].find((x) => x.textContent.trim() === label);
                    if (!o) return;
                    s.value = o.value; o.selected = true;
                    s.dispatchEvent(new Event('input', {bubbles: true}));
                    s.dispatchEvent(new Event('change', {bubbles: true}));
                }""", label)
            return sel.evaluate("(s) => s.selectedIndex >= 0 ? s.options[s.selectedIndex].textContent.trim() : ''") == label
        except Exception as e:  # noqa: BLE001
            log.info("select %r failed: %s", label, e)
            return False

    def _tick_box(self, box) -> bool:
        try:
            if box.is_checked():
                return True
            if box.is_visible():
                box.check(timeout=5000)
            else:  # styled checkbox: click its label like a person would
                lab = box.evaluate_handle("(el) => (el.labels && el.labels[0]) || el.closest('label') || el.parentElement")
                lab.as_element().click()
            self.page.wait_for_timeout(300)
            return box.is_checked()
        except Exception as e:  # noqa: BLE001
            log.info("tick failed: %s", e)
            return False

    def _pick_category_path(self, dlg, parts: list[str], hints: str = "", taken: set[str] | None = None) -> str | None:
        """Choose one category path in KDP's picker and return the path KDP offers for it (which can be
        the closest one: KDP has no "Self-Help > Personal Growth", it has "Personal Transformation").
        None if nothing suitable is offered. Ticks exactly one placement."""
        taken = taken if taken is not None else set()
        st = self._picker(dlg)
        trail: list[str] = []
        rest = list(parts[1:])
        if st["top"]:
            offered = st["top"]["options"]
            at, _ = self._match_category(offered, parts[0])
            if at < 0:
                at = self._close_category(offered, parts[0], self._TOP_ALIASES)
                rest.insert(0, parts[0])  # its wording can still name a sub-category
            if at < 0:
                return None
            name = offered[at]
            # A block that already holds a ticked placement is only re-used when the next placement is
            # listed right there; otherwise a new one is opened, so an earlier choice is never lost.
            if any(b["checked"] for b in st["boxes"]):
                names = [b["text"] for b in st["boxes"]]
                last_part = rest[-1] if rest else "General"
                at_sub = any(not re.match(r"(?i)(select|choose|$)", x["value"]) for x in st["subs"])
                here = st["top"]["value"] == name and not at_sub and (
                    self._match_category(names, last_part)[0] >= 0
                    or self._close_category(names, last_part, self._PLACE_ALIASES) >= 0)
                if not here:
                    more = dlg.get_by_role("button", name=re.compile(r"add another category", re.I))
                    if not more.count():
                        return None
                    more.first.click()
                    st = self._wait_picker(dlg, st) or self._picker(dlg)
                    if not re.match(r"(?i)(select|choose|$)", st["top"]["value"]):
                        return None  # no empty block appeared
            if st["top"]["value"] != name:
                if not self._select_in(dlg.locator("select").nth(st["top"]["i"]), name):
                    return None
                st = self._wait_picker(dlg, st)
                if st is None:
                    return None
            trail.append(name)

        def free(state: dict) -> list[dict]:
            return [b for b in state["boxes"] if not b["checked"] and " > ".join([*trail, b["text"]]) not in taken]

        def tick(b: dict) -> str | None:
            n = self._picker(dlg)["count"]
            if not self._tick_box(dlg.locator("input[type=checkbox]").nth(b["i"])):
                return None
            after = self._picker(dlg)["count"]
            if n is not None and after is not None and after <= n:
                log.info("KDP did not count the placement %s", b["text"])
                return None
            return " > ".join([*trail, b["text"]])

        def open_sub(label: str, state: dict) -> dict | None:
            for sub in state["subs"]:
                if label in sub["options"]:
                    if not self._select_in(dlg.locator("select").nth(sub["i"]), label):
                        return None
                    new = self._wait_picker(dlg, state)
                    if new is not None:
                        trail.append(label)
                    return new
            return None

        # 1. The names as suggested, level by level.
        wanted = list(rest)
        for part in rest:
            boxes, subs = free(st), [o for s in st["subs"] for o in s["options"]]
            b_at, b_score = self._match_category([b["text"] for b in boxes], part)
            s_at, s_score = self._match_category(subs, part)
            is_last = part == rest[-1]
            if b_at >= 0 and (b_score > s_score or (is_last and b_score == s_score)):
                return tick(boxes[b_at])
            if s_at >= 0:
                new = open_sub(subs[s_at], st)
                if new is None:
                    return None
                st = new
                wanted.remove(part)
        # 2. The closest names KDP offers, deepest level first; a sub-category is opened if it fits.
        for part in reversed(wanted):
            boxes = free(st)
            at = self._close_category([b["text"] for b in boxes], part, self._PLACE_ALIASES)
            if at >= 0:
                return tick(boxes[at])
            subs = [o for s in st["subs"] for o in s["options"]]
            at = self._close_category(subs, part, self._PLACE_ALIASES)
            if at >= 0:
                new = open_sub(subs[at], st)
                if new is None:
                    return None
                st = new
                boxes = free(st)
                for other in reversed(wanted):  # what it was about, among the placements in there
                    at = self._close_category([b["text"] for b in boxes], other, self._PLACE_ALIASES)
                    if at >= 0:
                        return tick(boxes[at])
                break
        # 3. A placement fully named by the book's title/keywords, then KDP's "General".
        boxes, words = free(st), self._cat_tokens(hints)
        for b in boxes:
            t = self._cat_tokens(b["text"])
            if t and t <= words:
                return tick(b)
        for name in ("General", trail[-1] if trail else ""):
            for b in boxes:
                if trail and name and self._cat_norm(b["text"]) == self._cat_norm(name):
                    return tick(b)
        return None

    _SHOWN_CATS_JS = """() => {
        const clean = (t) => (t || '').replace(/\\s+/g, ' ').trim();
        const rx = /^Kindle (e?Books|Store)\\s*[›>]/i;
        // An element holding exactly one path; the path's parts may be separate spans and links inside it.
        const one = (el) => { const t = clean(el && el.textContent);
            return rx.test(t) && (t.match(/Kindle (e?Books|Store)/gi) || []).length === 1; };
        const out = [];
        for (const el of document.querySelectorAll('body *')) {
            if (!one(el) || one(el.parentElement) || el.closest('[role=dialog], .a-popover, script, style')) continue;
            if (!el.getClientRects().length) continue;
            const t = clean(el.textContent).replace(/(edit|choose) categories.*$/i, '').replace(/^Kindle (e?Books|Store)\\s*[›>]\\s*/i, '').replace(/[^\\w)]+$/, '');
            const path = t.split(/\\s*[›>]\\s*/).filter(Boolean).join(' > ');
            if (path && !out.includes(path)) out.push(path);
        }
        return out;
    }"""

    def _shown_categories(self) -> list[str]:
        """The categories KDP's details page lists as saved ("Your title's current categories")."""
        try:
            return self.page.evaluate(self._SHOWN_CATS_JS) or []
        except Exception as e:  # noqa: BLE001
            log.info("saved categories not readable: %s", e)
            return []

    def _categories_saved(self) -> bool:
        """KDP renames its button from "Choose categories" to "Edit categories" once some are saved."""
        return bool(self._shown_categories()) or \
            self.page.locator("#categories-modal-button, button").filter(
                has_text=re.compile(r"edit categories", re.I)).count() > 0

    def _close_category_dialog(self) -> None:
        """Leave the picker without saving, so it never blocks the rest of the page."""
        dlg = self._category_dialog()
        if dlg is None:
            return
        try:
            cancel = dlg.get_by_role("button", name=re.compile(r"^\s*cancel", re.I))
            if cancel.count():
                cancel.first.click(timeout=3000)
            else:
                self.page.keyboard.press("Escape")
            if self._wait_category_dialog(False, 3000) is not None:
                self.page.keyboard.press("Escape")
        except Exception as e:  # noqa: BLE001
            log.info("category picker not closed: %s", e)

    @staticmethod
    def _category_hints(meta: dict) -> str:
        return " ".join([meta.get("title") or "", meta.get("subtitle") or "", " ".join(meta.get("keywords") or [])])

    @staticmethod
    def _book_categories(meta: dict) -> list[str]:
        """The approved categories; if there are none, suggestions from the book's own metadata."""
        cats = [(c.get("category") if isinstance(c, dict) else str(c)) or "" for c in meta.get("categories") or []]
        cats = [c for c in cats if c.strip()]
        if not cats:
            from ..agents.metadata import fallback_categories
            text = " ".join([meta.get("title") or "", meta.get("subtitle") or "", " ".join(meta.get("keywords") or []),
                             re.sub(r"<[^>]+>", " ", meta.get("description") or "")])
            cats = [c["category"] for c in fallback_categories(text)]
        return cats[:3]

    def _choose_categories(self, pid: str, cats: list[str], hints: str = "") -> dict:
        value = "; ".join(cats)
        current = self._shown_categories()
        if current:  # already saved on this draft (by you or an earlier run): keep them
            return {"field": "categories", "status": "verified", "value": "; ".join(current),
                    "note": "Already saved in KDP; kept as they are."}
        chosen: list[str] = []
        try:
            if not self._click(self.sel["details"]["categories_button"]):
                return {"field": "categories", "status": "not_found", "value": value}
            dlg = self._wait_category_dialog(True)
            if dlg is None:
                return {"field": "categories", "status": "not_found", "value": value}
            self.page.wait_for_timeout(1000)  # the lists load after the window opens
            self._snapshot(pid, "categories_picker")
            notes = []
            for path in cats[:3]:
                parts = [x.strip() for x in re.split(r"\s*[>›]\s*", path) if x.strip()]
                if len(parts) > 1 and re.match(r"(?i)kindle (e?books|store)$", parts[0]):
                    parts = parts[1:]
                if not parts:
                    continue
                try:
                    got = self._pick_category_path(dlg, parts, hints, set(chosen))
                except Exception as e:  # noqa: BLE001
                    log.info("category %s not picked: %s", path, e)
                    continue
                if got:
                    chosen.append(got)
                    if self._cat_norm(got) != self._cat_norm(" ".join(parts)):
                        notes.append(f"'{path}' is not a KDP category; chose the closest, '{got}'")
                else:
                    notes.append(f"nothing in KDP's list fits '{path}'")
            if not chosen:
                self._close_category_dialog()
                return {"field": "categories", "status": "not_found", "value": value, "note": "; ".join(notes)}
            self._snapshot(pid, "categories_chosen")
            save = dlg.get_by_role("button", name=re.compile(r"^\s*save", re.I))
            if save.count():
                save.first.click()
            still_open = self._wait_category_dialog(False) is not None
            if still_open:
                self._close_category_dialog()
            self.page.wait_for_timeout(500)
            shown = {self._cat_norm(c) for c in self._shown_categories()}
            missing = [c for c in chosen if self._cat_norm(c) not in shown] if shown else []
            r = {"field": "categories", "value": "; ".join(chosen)}
            if notes:
                r["note"] = "; ".join(notes)
            if still_open or missing or not self._categories_saved():
                return {**r, "status": "mismatch",
                        "note": "Selected in KDP's picker, but the page does not show them as saved."}
            if notes:
                activity.record(pid, "KDP categories: " + "; ".join(notes), stage="kdp_upload")
            return {**r, "status": "verified"}
        except Exception as e:  # noqa: BLE001
            log.info("category picker failed: %s", e)
            self._close_category_dialog()
            return {"field": "categories", "status": "not_found", "value": value}

    def _find_on_bookshelf(self, title: str) -> str | None:
        if not title:
            return None
        self._goto(self._url_for("bookshelf"))
        search = self._locate({"selectors": self.sel["bookshelf"]["search_input"]})
        if search is not None:
            try:
                search.fill(title)
                search.press("Enter")
                self.page.wait_for_timeout(2500)
            except Exception:  # noqa: BLE001
                pass
        body = self.page.inner_text("body")
        idx = body.lower().find(title.lower())
        return body[max(0, idx - 50): idx + 200] if idx >= 0 else None

    # -------- details page: why KDP did not accept it
    def _wait_for_content_page(self, timeout_ms: int = 60000) -> bool:
        try:
            self.page.wait_for_url(re.compile(r"/content"), timeout=timeout_ms)
            return True
        except Exception:  # noqa: BLE001
            return False

    # What a message is about, by its wording: (field key, label shown to the user).
    _DETAIL_FIELDS = [
        (r"title creation limit", "title_limit", "Amazon's weekly limit"),
        (r"categor", "categories", "Categories"),
        (r"keyword", "keywords", "Keywords"),
        (r"description", "description", "Description"),
        (r"subtitle", "subtitle", "Subtitle"),
        (r"\btitle\b", "title", "Book title"),
        (r"author|last name|first name|contributor", "author", "Author"),
        (r"public domain|copyright|publishing rights|rights", "rights", "Publishing rights"),
        (r"sexually explicit|primary audience|adult", "adult_content", "Primary audience (sexually explicit content)"),
        (r"reading age|age range", "reading_age", "Reading age"),
        (r"\bai\b|artificial intelligence|generative", "ai", "AI-generated content"),
        (r"language", "language", "Language"),
        (r"series", "series", "Series"),
        (r"edition", "edition", "Edition"),
    ]

    _DIAGNOSE_JS = """() => {
        const vis = (el) => !!el && el.offsetParent !== null && getComputedStyle(el).visibility !== 'hidden';
        const txt = (el) => (el ? (el.innerText || el.textContent || '') : '').replace(/\\s+/g, ' ').trim();
        const out = [];
        const add = (context, message) => {
            message = (message || '').slice(0, 300); context = (context || '').slice(0, 200);
            if (message && !out.some(o => o.message === message && o.context === context)) out.push({context, message});
        };
        const contextOf = (el) => {
            const box = el.closest('fieldset, section, .a-section, .a-row, .a-box, li');
            if (!box) return '';
            const head = box.querySelector('legend, h1, h2, h3, h4, h5, label, .a-text-bold');
            return txt(head) || txt(box).slice(0, 160);
        };
        // 1. Visible error messages (alert boxes, inline errors, red text, live regions).
        const errSel = '.a-alert-error, .a-alert-inline-error, .a-form-error, .a-color-error, .error, ' +
                       '[role=alert], .a-alert-warning .a-alert-content';
        for (const el of document.querySelectorAll(errSel)) {
            if (!vis(el)) continue;
            const t = txt(el);
            if (t && t.length < 600) add(contextOf(el), t);
        }
        // A pop-up that stops the save, e.g. "Title creation limit reached".
        for (const el of document.querySelectorAll('[role=dialog], .a-popover-modal, .a-modal-scroller')) {
            const t = txt(el);
            if (el.getClientRects().length && t.length < 600 && /limit|unable|cannot|can't|error|problem/i.test(t)) add('KDP pop-up', t);
        }
        // 2. Fields the page itself marks invalid.
        for (const el of document.querySelectorAll('[aria-invalid=true]')) {
            if (!vis(el)) continue;
            const lab = (el.labels && el.labels[0]) ? txt(el.labels[0]) : (el.getAttribute('aria-label') || el.name || el.id);
            add(lab || contextOf(el), 'marked as invalid on the page');
        }
        // 3. Required questions left unanswered: radio groups with nothing chosen.
        const groups = {};
        for (const r of document.querySelectorAll('input[type=radio]')) if (r.name) (groups[r.name] = groups[r.name] || []).push(r);
        for (const [name, radios] of Object.entries(groups)) {
            if (radios.some(r => r.checked)) continue;
            const box = radios[0].closest('fieldset, section, .a-section, .a-box, li, div');
            if (!box || !(vis(box) || radios.some(vis))) continue;
            add(contextOf(radios[0]) || name, 'not answered');
        }
        return out;
    }"""

    def _diagnose_details(self) -> list[dict]:
        """Why KDP stayed on the details page: its visible error messages, fields marked invalid,
        unanswered questions and required fields left empty, each mapped to a field."""
        try:
            raw = self.page.evaluate(self._DIAGNOSE_JS) or []
        except Exception as e:  # noqa: BLE001
            log.info("details diagnosis failed: %s", e)
            raw = [{"context": "", "message": m} for m in self._page_errors("details")]
        sd = self.sel["details"]
        try:  # required fields that are visibly empty, even when KDP shows no message for them
            for key, label, spec in (("title", "Book title", sd["title"]), ("author", "Author", sd["author_last"])):
                loc = self._locate(spec)
                if loc is not None and loc.is_visible() and not (loc.input_value() or "").strip():
                    raw.append({"context": label, "message": "empty"})
            if self.page.locator("#categories-modal-button, button:has-text('Choose categories')").count() and \
                    not self._categories_saved():
                raw.append({"context": "Categories", "message": "no category chosen"})
        except Exception:  # noqa: BLE001
            pass
        out: list[dict] = []
        for r in raw:
            msg = r.get("message") or ""
            # The message's own wording decides first ("Missing: title, description" names two fields);
            # the surrounding question/label only when the message names none.
            hits = [(k, lab) for rx, k, lab in self._DETAIL_FIELDS if re.search(rx, msg, re.I)]
            if any(k == "title_limit" for k, _ in hits):
                hits = hits[:1]
            if not hits:
                hits = [next(((k, lab) for rx, k, lab in self._DETAIL_FIELDS
                              if re.search(rx, r.get("context") or "", re.I)),
                             ("other", (r.get("context") or "KDP")[:80]))]
            for key, label in hits:
                if not any(o["field"] == key and o["message"] == msg for o in out):
                    out.append({"field": key, "label": label, "message": msg})
        # A field named by a real KDP message wins over our own "empty"/"not answered" guesses for it.
        named = {o["field"] for o in out if o["message"] not in ("empty", "not answered", "no category chosen",
                                                                 "marked as invalid on the page")}
        out = [o for o in out if o["field"] not in named or o["message"] not in
               ("empty", "not answered", "no category chosen", "marked as invalid on the page")]
        return out

    def _refill_flagged(self, pid: str, problems: list[dict]) -> list[str]:
        """Re-fill, once, the flagged fields BookPilot has data for. Returns what it re-filled."""
        d = self._data(pid)
        meta, opts, sd = d["meta"], d["opts"], self.sel["details"]
        flagged = {p["field"] for p in problems}
        done: list[str] = []

        def ok(r: dict) -> bool:
            return r.get("status") == "verified"
        try:
            if "title" in flagged and meta.get("title") and ok(self._fill_text("title", sd["title"], meta["title"])):
                done.append("title")
            if "subtitle" in flagged and meta.get("subtitle") and ok(self._fill_text("subtitle", sd["subtitle"], meta["subtitle"])):
                done.append("subtitle")
            if "author" in flagged and (meta.get("author_last") or meta.get("author_first")):
                r1 = self._fill_text("author_first", sd["author_first"], str(meta.get("author_first") or ""))
                r2 = self._fill_text("author_last", sd["author_last"], str(meta.get("author_last") or ""))
                if ok(r2) or ok(r1):
                    done.append("author")
            if "description" in flagged and meta.get("description") and \
                    ok(self._set_richtext("description", sd["description"], meta["description"])):
                done.append("description")
            if "keywords" in flagged and meta.get("keywords"):
                rs = [self._fill_text(f"keyword_{i + 1}", sd["keyword"], kw, {"i": i})
                      for i, kw in enumerate(meta["keywords"][:7])]
                if rs and all(ok(r) for r in rs):
                    done.append("keywords")
            if "rights" in flagged and ok(self._set_radio("rights", sd["rights_public_domain" if opts.get("rights") ==
                                                                        "public_domain" else "rights_own"])):
                done.append("publishing rights")
            if "adult_content" in flagged and ok(self._set_radio(
                    "adult_content", sd["adult_yes" if meta.get("adult_content") else "adult_no"])):
                done.append("primary audience answer")
            if "categories" in flagged and ok(self._choose_categories(
                    pid, self._book_categories(meta), self._category_hints(meta))):
                done.append("categories")
        except Exception as e:  # noqa: BLE001
            log.info("re-filling flagged details failed: %s", e)
        return done

    @staticmethod
    def _details_errors_action(problems: list[dict], refilled: list[str], screenshot: str | None) -> dict:
        lines: list[str] = []
        if problems:
            lines.append("KDP says:")
            for p in problems:
                msg = p["message"]
                if msg == "not answered":
                    msg = "this question has no answer yet. Choose one."
                elif msg == "empty":
                    msg = "this field is empty."
                elif msg == "no category chosen":
                    msg = "no category chosen yet."
                lines.append(f"• {p['label']}: {msg}")
        else:
            lines.append("KDP stayed on the details page but showed no error BookPilot could read. Scroll through "
                         "the page in the KDP window and look for text in red.")
        if refilled:
            lines.append("BookPilot already re-filled " + ", ".join(refilled) + " and tried again; KDP still did "
                         "not accept the page.")
        fields = {p["field"] for p in problems}
        if "title_limit" in fields:
            lines.append("Amazon only lets an account create a limited number of new books per week. Nothing in your "
                         "book is wrong: wait until the reset day in the message, then click Continue, or open an "
                         "existing unfinished draft on your Bookshelf and use that one.")
        if "categories" in fields:
            lines.append("Categories: click 'Choose categories' (or 'Edit categories') in the KDP window, pick 1 to 3 "
                         "and click Save. KDP's category picker often needs you to do this yourself.")
        if "ai" in fields:
            lines.append("AI content: answer KDP's question about AI-generated content. For books written in "
                         "BookPilot's Writer, choose 'Yes' and describe it as AI-generated text.")
        lines.append("Fix these in the KDP window (BookPilot does not publish anything), then click Continue here.")
        action = {"type": "details_errors", "title": "KDP did not accept the details page", "instructions": lines,
                  "problems": problems, "can_retry": True}
        if screenshot:
            action["screenshot"] = screenshot
        return action

    def _details_save(self, pid: str) -> None:
        self._require_auth(pid)
        if "/content" not in self.page.url:
            if "/details" not in self.page.url:
                d = self._data(pid)
                if not d["doc_id"]:
                    # The filled form was never saved (e.g. the browser was restarted): fill a fresh one.
                    activity.record(pid, "The unsaved KDP details form was lost (browser restarted) — filling it "
                                         "again", stage="kdp_upload")
                    return self._details(pid)
                self._goto(self._url_for("details", d["doc_id"]))
            if not self._click(self.sel["details"]["save_continue"]):
                raise ManualStep({"type": "review_details", "title": "Click 'Save and Continue' yourself",
                                  "instructions": ["BookPilot could not find the 'Save and Continue' button. Click "
                                                   "it in the KDP window, then click Continue here."]})
            if not self._wait_for_content_page():
                problems = self._diagnose_details()
                fixed = self._refill_flagged(pid, problems) if problems else []
                if fixed and self._click(self.sel["details"]["save_continue"]) and self._wait_for_content_page():
                    activity.record(pid, "KDP rejected the details page; BookPilot re-filled "
                                         + ", ".join(fixed) + " and KDP accepted it", stage="kdp_upload")
                else:
                    if fixed:
                        problems = self._diagnose_details() or problems
                    shot = self._snapshot(pid, "details_not_accepted")
                    raise ManualStep(self._details_errors_action(problems, fixed, shot))
        doc = self._doc_id_from_url()
        if not doc:
            raise ManualStep({"type": "details_errors", "title": "Could not read the KDP draft ID",
                              "instructions": ["BookPilot could not read the draft ID from the page address. Make "
                                               "sure the 'Kindle eBook Content' page is open, then click Continue."]})
        service.update(pid, kdp_document_id=doc, kdp_draft_url=self._url_for("details", doc))
        service.set_step(pid, "details", "done", {"kdp_document_id": doc})
        self._snapshot(pid, "details_saved")
        self._content(pid)

    # -------- content
    def _content(self, pid: str) -> None:
        d = self._data(pid)
        if not d["doc_id"]:
            raise ManualStep({"type": "review_details", "title": "Save the details page first",
                              "instructions": ["The draft has not been saved in KDP yet."]})
        if not d["build_path"] or not Path(d["build_path"]).exists():
            raise ManualStep({"type": "compliance", "title": "EPUB file missing",
                              "instructions": ["Generate the EPUB in the Production screen first."]})
        if not d["cover_path"] or not Path(d["cover_path"]).exists():
            raise ManualStep({"type": "compliance", "title": "Cover file missing",
                              "instructions": ["Select a cover in the Cover & Metadata studio first."]})
        if "/content" not in self.page.url:
            self._goto(self._url_for("content", d["doc_id"]))
        sc = self.sel["content"]
        service.update(pid, state="uploading", build_id=d["build_id"], cover_id=d["cover_id"])
        service.set_step(pid, "content", "in_progress")
        results = [{**self._set_radio("drm", sc["drm_yes" if d["opts"].get("drm") else "drm_no"]),
                    "value": "Yes, apply DRM" if d["opts"].get("drm") else "No DRM"}]

        # Manuscript
        mloc = self._locate(sc["manuscript_input"])
        if mloc is None:
            results.append({"field": "manuscript", "status": "not_found", "value": Path(d["build_path"]).name})
        else:
            mloc.set_input_files(d["build_path"])
            activity.record(pid, "Manuscript uploading to KDP; waiting for KDP to process it", stage="kdp_content")
            outcome, text = self._wait_for_text(sc["manuscript_success_text"],
                                                get_settings().kdp_processing_timeout_s, label="manuscript processing")
            results.append({"field": "manuscript", "status": "verified" if outcome == "success" else outcome,
                            "value": Path(d["build_path"]).name, "kdp_message": text[:300]})
            if outcome == "error":
                self._snapshot(pid, "manuscript_error")
                raise ManualStep({"type": "content_fix", "title": "KDP reported a problem with the manuscript",
                                  "instructions": [f"KDP says: {text}",
                                                   "Fix the issue in BookPilot (Studio/QA), rebuild the EPUB and "
                                                   "click 'Retry step', or upload a corrected file yourself and click "
                                                   "'I've completed it'."], "can_retry": True})
        # Cover
        opt = self._locate(sc["cover_upload_option"])
        if opt is not None:
            try:
                opt.click()
            except Exception:  # noqa: BLE001
                pass
        cloc = self._locate(sc["cover_input"])
        if cloc is None:
            results.append({"field": "cover", "status": "not_found", "value": Path(d["cover_path"]).name})
        else:
            cloc.set_input_files(d["cover_path"])
            outcome, text = self._wait_for_text(sc["cover_success_text"], 600, label="cover processing")
            results.append({"field": "cover", "status": "verified" if outcome == "success" else outcome,
                            "value": Path(d["cover_path"]).name, "kdp_message": text[:300]})
        # AI disclosure (the publishing options' answer) and KDP's follow-up questions
        ai_results = self._answer_ai(pid, d["opts"])
        results += ai_results
        # Nothing above may have changed the DRM answer, which cannot be undone after publishing.
        results[0].update(self._set_radio("drm", sc["drm_yes" if d["opts"].get("drm") else "drm_no"]))
        save_draft = self._locate(self.sel["details"]["save_draft"])
        problems = [x for x in results if x["status"] not in ("verified",)]
        uploads_ok = all(x["status"] == "verified" for x in results if x["field"] in ("manuscript", "cover"))
        if save_draft is not None and uploads_ok:
            try:
                save_draft.click()
                self.page.wait_for_timeout(3000)
            except Exception:  # noqa: BLE001
                pass
        self._snapshot(pid, "content_uploaded")
        if not uploads_ok:
            service.set_step(pid, "content", "in_progress", {"fields": results})
            raise ManualStep({"type": "content_fix", "title": "Finish the uploads in the KDP window",
                              "instructions": ["Some uploads could not be completed or confirmed automatically:"] +
                              [f"• {x['field']}: {x['status']} ({x.get('value', '')})" for x in problems] +
                              ["Files are in BookPilot's Production screen (download them if you upload manually).",
                               "Then click 'I've completed it'."], "fields": results, "can_retry": True})
        service.set_step(pid, "content", "done", {"fields": results})
        service.update(pid, state="awaiting_preview")
        action = self._preview_action()
        manual_fields = [x for x in problems if x["field"] not in ("manuscript", "cover")]
        if manual_fields:
            action["instructions"] = [f"Also set: {x.get('label') or x['field']} → "
                                      f"{x.get('value') or 'see Publishing Centre'}"
                                      for x in manual_fields] + action["instructions"]
            action["fields"] = results
        raise ManualStep(action)

    # KDP's "Did you use AI tools in creating texts, images, and/or translations in your book?".
    # Its Yes/No are rows of an Amazon accordion (<div role="radio" class="a-accordion-row-a11y">), not
    # <input type="radio">. The rows are found inside the smallest part of the page that holds the question,
    # so another "Yes" on the page (DRM!) can never be picked instead.
    _AI_ROWS_JS = """() => {
        const clean = (t) => (t || '').replace(/\\s+/g, ' ').trim();
        const rx = /did you use (any )?(ai|artificial intelligence)\\b/i;
        const isRadio = '[role=radio], input[type=radio]';
        let box = null;
        for (const el of document.querySelectorAll('body *')) {  // document order: the last match is the innermost
            if (/^(SCRIPT|STYLE)$/.test(el.tagName) || !rx.test(clean(el.textContent)) || !el.querySelector(isRadio)) continue;
            if (!box || box.contains(el)) box = el;
        }
        document.querySelectorAll('[data-bp-ai-row]').forEach((e) => e.removeAttribute('data-bp-ai-row'));
        if (!box) return {};
        box.setAttribute('data-bp-ai-box', '1');
        const on = (el) => el.tagName === 'INPUT' ? el.checked :
            (el.getAttribute('aria-checked') === 'true' || !!el.querySelector('.a-icon-radio-active'));
        const textOf = (el) => {
            const by = el.getAttribute('aria-labelledby');
            const cands = [el.getAttribute('aria-label'), by && (document.getElementById(by.split(' ')[0]) || {}).textContent,
                el.labels && el.labels[0] && el.labels[0].textContent, el.textContent,
                (el.closest('label, .a-accordion-row-container, .a-box') || {}).textContent];
            return clean(cands.map(clean).find(Boolean));
        };
        const out = {};
        for (const el of box.querySelectorAll(isRadio)) {
            const m = textOf(el).match(/^(yes|no)(?![a-z])/i);
            if (!m || out[m[1].toLowerCase()]) continue;
            const k = m[1].toLowerCase();
            el.setAttribute('data-bp-ai-row', k);
            out[k] = {checked: on(el)};
        }
        return out;
    }"""

    def _answer_ai_question(self, yes: bool) -> dict:
        r = {"field": "ai_disclosure", "label": "Did you use AI tools?", "value": "Yes" if yes else "No"}
        want, other = ("yes", "no") if yes else ("no", "yes")

        def chosen(ms: int = 2000) -> bool:
            waited = 0
            while True:
                rows = self.page.evaluate(self._AI_ROWS_JS) or {}
                if (rows.get(want) or {}).get("checked") and not (rows.get(other) or {}).get("checked"):
                    return True
                if waited >= ms:
                    return False
                self.page.wait_for_timeout(250)
                waited += 250
        try:
            rows = self.page.evaluate(self._AI_ROWS_JS) or {}
            if want not in rows:
                # A layout without that question text: the older field names, if KDP ever brings them back.
                loc = self._locate({"selectors": self.sel["content"]["ai_question_" + want]["selectors"]})
                if loc is None:
                    return {**r, "status": "not_found"}
                loc.check(force=True, timeout=5000)
                return {**r, "status": "verified" if loc.is_checked() else "mismatch"}
            if chosen(0):
                return {**r, "status": "verified"}
            row = self.page.locator(f"[data-bp-ai-row='{want}']")
            tries = [
                lambda: row.click(timeout=4000),
                lambda: row.locator("a, label, i, span, h5").first.click(timeout=4000),
                lambda: (row.focus(timeout=2000), self.page.keyboard.press("Space")),
                lambda: row.click(force=True, timeout=4000),
            ]
            for attempt in tries:
                try:
                    attempt()
                except Exception as e:  # noqa: BLE001
                    log.info("AI question click: %s", str(e).splitlines()[0] if str(e) else type(e).__name__)
                    continue
                if chosen():
                    return {**r, "status": "verified"}
            return {**r, "status": "mismatch"}
        except Exception as e:  # noqa: BLE001
            log.info("AI question not answered: %s", e)
            return {**r, "status": "mismatch"}

    _AI_LEVEL_KEYS = (("texts", "text", "ai_text_level"), ("images", "images", "ai_images_level"),
                      ("translations", "translations", "ai_translation_level"))

    @staticmethod
    def _ai_level_option(options: list[str], want: str) -> str | None:
        """KDP's wording for one of our five answers (same words, whatever the punctuation)."""
        def norm(t: str) -> str:
            return re.sub(r"[^a-z]+", " ", t.lower()).strip()

        def kind(t: str) -> tuple | None:
            t = norm(t)
            if t == "none" or t.startswith("none "):
                return ("none",)
            amount = "entire" if "entire" in t else "some" if "some" in t else None
            edit = "extensive" if "extensive" in t else "minimal" if "minimal" in t or "no editing" in t else None
            return (amount, edit) if amount and edit else None
        exact = [o for o in options if norm(o) == norm(want)]
        if exact:
            return exact[0]
        same = [o for o in options if kind(o) and kind(o) == kind(want)]
        return same[0] if len(same) == 1 else None

    def _answer_ai(self, pid: str, opts: dict) -> list[dict]:
        """Answer KDP's AI question and its follow-ups from the publishing options; one result per
        answer, each read back from the page. An unanswered option is left to the user."""
        used = bool(opts.get("ai_used"))
        out = [self._answer_ai_question(used)]
        if not used or out[0]["status"] != "verified":
            return out
        sels = {key: self.page.locator(f"select#generative-ai-questionnaire-{suffix}")
                for key, suffix, _ in self._AI_LEVEL_KEYS}
        if not all(x.count() for x in sels.values()):
            ok, done = self._answer_ai_followups(opts)
            out.append({"field": "ai_followups", "label": "AI follow-up questions",
                        "status": "verified" if ok else "manual",
                        "value": "; ".join(done) if ok else "choose how much of the texts, images and translations "
                                                            "is AI-generated"})
        else:
            for key, _, opt in self._AI_LEVEL_KEYS:
                r = {"field": f"ai_{key}", "label": f"AI-generated {key}", "value": opts.get(opt) or ""}
                if not opts.get(opt):
                    out.append({**r, "status": "manual"})
                    continue
                sel, label, waited = sels[key].first, None, 0
                while label is None and waited <= 6000:  # the options can load after "Yes" opens the row
                    label = self._ai_level_option(
                        sel.evaluate("(s) => [...s.options].map((o) => o.textContent.trim())"), opts[opt])
                    if label is None:
                        self.page.wait_for_timeout(300)
                        waited += 300
                ok = label is not None and self._select_in(sel, label)
                out.append({**r, "status": "verified" if ok else "mismatch"})
            self.page.wait_for_timeout(500)
            out += self._fill_ai_tools(opts)
            # Re-read every answer: a later one must not have reset an earlier one.
            for r, (key, _, opt) in zip(out[1:4], self._AI_LEVEL_KEYS):
                if r["status"] == "verified":
                    now = sels[key].first.evaluate("(s) => (s.options[s.selectedIndex] || {}).textContent || ''")
                    if self._ai_level_option([now.strip()], opts[opt]) is None:
                        r["status"] = "mismatch"
        good = [f"{r['label']}: {r['value']}" for r in out if r["status"] == "verified"]
        if all(r["status"] == "verified" for r in out) and pid not in getattr(self, "_ai_reported", set()):
            self._ai_reported = getattr(self, "_ai_reported", set()) | {pid}
            activity.record(pid, "Answered KDP's AI questions from your publishing options — " + "; ".join(good),
                            stage="kdp_content")
        return out

    # Text boxes KDP shows next to a follow-up answer ("which tools did you use?"), each matched to the
    # question whose dropdown it follows.
    _AI_TOOLS_JS = """(ids) => {
        const sels = ids.map(([key, id]) => [key, document.getElementById(id)]).filter((x) => x[1]);
        const box = sels[0] && (document.querySelector('[data-bp-ai-box]') || sels[0][1].closest('.a-box, fieldset, section'));
        if (!box) return [];
        const out = [];
        for (const el of box.querySelectorAll('input[type=text], input:not([type]), textarea')) {
            if (!el.getClientRects().length || el.disabled || el.readOnly) continue;
            const before = sels.filter(([, s]) => s.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING);
            if (!before.length) continue;
            el.setAttribute('data-bp-ai-tool', out.length);
            out.push(before[before.length - 1][0]);
        }
        return out;
    }"""

    def _fill_ai_tools(self, opts: dict) -> list[dict]:
        tool = (opts.get("ai_tool") or "").strip()
        levels = {key: opts.get(opt) for key, _, opt in self._AI_LEVEL_KEYS}
        out = []
        for i, key in enumerate(self.page.evaluate(
                self._AI_TOOLS_JS, [[k, f"generative-ai-questionnaire-{x}"] for k, x, _ in self._AI_LEVEL_KEYS])):
            if levels.get(key) in (None, "None"):
                continue
            r = {"field": f"ai_{key}_tool", "label": f"AI tool used for {key}", "value": tool}
            loc = self.page.locator(f"[data-bp-ai-tool='{i}']")
            try:
                if not (loc.input_value() or "").strip():
                    if not tool:
                        out.append({**r, "status": "manual"})
                        continue
                    loc.fill(tool)
                    loc.blur()
                out.append({**r, "status": "verified" if loc.input_value().strip() else "mismatch"})
            except Exception as e:  # noqa: BLE001
                log.info("AI tool box for %s not filled: %s", key, e)
                out.append({**r, "status": "mismatch"})
        return out

    _AI_MARK_JS = """(answers) => {
        const norm = (t) => (t || '').toLowerCase().replace(/\\s+/g, ' ').trim();
        const kws = answers.map((a) => a[0]);
        const ctxOf = (el) => {
            let n = el.parentElement;
            for (let i = 0; i < 8 && n; i++, n = n.parentElement) {
                const t = norm(n.innerText);
                const hits = kws.filter((k) => t.includes(k));
                if (hits.length === 1) return hits[0];
                if (hits.length > 1) return null;   // ambiguous: never guess across questions
            }
            return null;
        };
        const labelOf = (el) => norm((el.closest('label') || {}).innerText ||
            (el.id && (document.querySelector('label[for="' + el.id + '"]') || {}).innerText) || el.placeholder || '');
        const out = []; let i = 0;
        for (const el of document.querySelectorAll('select, input[type=radio], input[type=text]')) {
            const k = ctxOf(el); if (!k) continue;
            const want = answers.find((a) => a[0] === k)[1];
            if (el.tagName === 'SELECT') {
                const opt = [...el.options].find((o) => norm(o.textContent) === norm(want));
                if (opt) { el.setAttribute('data-bp-ai', ++i); out.push({id: i, kind: 'select', key: k, want: opt.textContent.trim()}); }
            } else if (el.type === 'radio') {
                if (labelOf(el) === norm(want)) { el.setAttribute('data-bp-ai', ++i); out.push({id: i, kind: 'radio', key: k, want}); }
            } else if (labelOf(el).includes('tool') && norm(want) !== 'none') {
                el.setAttribute('data-bp-ai', ++i); out.push({id: i, kind: 'tool', key: k});
            }
        }
        return out;
    }"""

    def _answer_ai_followups(self, opts: dict) -> tuple[bool, list[str]]:
        """KDP's follow-up questions after 'Yes, I used AI tools': how much of the texts, images and
        translations is AI-generated, and which tool. Answers come from the publishing options (Writer
        mode fills them; you can change them). Each answer is matched to its own question by wording;
        anything ambiguous is left for you. Returns (all answered, what was set)."""
        answers = [("texts", opts.get("ai_text_level")), ("images", opts.get("ai_images_level")),
                   ("translations", opts.get("ai_translation_level"))]
        answers = [(k, v) for k, v in answers if v]
        if len(answers) < 3:
            return False, []
        try:
            marks = self.page.evaluate(self._AI_MARK_JS, answers)
        except Exception as e:  # noqa: BLE001
            log.info("AI follow-ups not found: %s", e)
            return False, []
        answered, done = set(), []
        for m in marks:
            loc = self.page.locator(f"[data-bp-ai='{m['id']}']")
            try:
                if m["kind"] == "select":
                    loc.select_option(label=m["want"], force=True)
                    if loc.evaluate("(s) => s.options[s.selectedIndex].textContent.trim()") == m["want"]:
                        answered.add(m["key"]); done.append(f"{m['key']}: {m['want']}")
                elif m["kind"] == "radio":
                    loc.check(force=True)
                    if loc.is_checked():
                        answered.add(m["key"]); done.append(f"{m['key']}: {m['want']}")
                elif m["kind"] == "tool" and opts.get("ai_tool") and not loc.input_value():
                    loc.fill(opts["ai_tool"])
            except Exception as e:  # noqa: BLE001
                log.info("AI follow-up %s not set: %s", m, e)
        return answered == {k for k, _ in answers}, done

    @staticmethod
    def _ai_followup_instructions(opts: dict) -> list[str]:
        details = (opts.get("ai_details") or "").strip()
        return [
            "KDP's AI follow-up questions: for Texts, Images and Translations choose how much was AI-generated "
            "(e.g. 'Entire work, with extensive editing' or 'None') and name the tool where asked.",
            *([f"Your own notes from BookPilot: {details}"] if details else []),
        ]

    def _preview_action(self) -> dict:
        return {
            "type": "preview", "title": "Inspect your book in KDP's Kindle previewer",
            "instructions": [
                "In the KDP window, on 'Kindle eBook Content', click 'Launch Previewer'.",
                "Page through the book on the different device views: check chapters, images, tables and the cover.",
                "If you find a problem: fix it in BookPilot, rebuild, and click 'Retry step' to re-upload.",
                "When you are satisfied, close the previewer and click 'Preview looks good' here.",
            ],
        }

    def _content_save(self, pid: str) -> None:
        d = self._data(pid)
        if "/pricing" in self.page.url:
            return
        if "/content" not in self.page.url:
            self._goto(self._url_for("content", d["doc_id"]))
        # Re-apply radio answers in case the page reloaded.
        sc = self.sel["content"]
        opts = d["opts"]
        drm = self._set_radio("drm", sc["drm_yes" if opts.get("drm") else "drm_no"])
        ai = self._answer_ai(pid, opts)
        todo = []
        if drm["status"] != "verified":
            todo.append("Digital Rights Management: choose " + ("'Yes'" if opts.get("drm") else "'No'") + ".")
        if ai[0]["status"] != "verified":
            todo.append("'Did you use AI tools…': choose " + ("'Yes'" if opts.get("ai_used") else "'No'") + ".")
        if any(r["status"] != "verified" for r in ai[1:]):
            todo += self._ai_followup_instructions(opts)
        attestation = self._unticked_attestation()
        if attestation and d["confs"].get("authorize_kdp_attestation"):
            # You authorised this in the Publishing Centre (optional confirmation).
            box = self._checkbox_by_question(sc["answers_confirmation"])
            try:
                box.set_checked(True, timeout=5000)
            except Exception:  # noqa: BLE001
                try:
                    box.set_checked(True, force=True, timeout=5000)
                except Exception:  # noqa: BLE001
                    pass
            if self._unticked_attestation() is None:
                activity.record(pid, f"Ticked KDP's confirmation on your behalf (authorised by you): {attestation}",
                                stage="kdp_content")
                attestation = None
        if attestation and not todo:
            # Everything else is answered: one click in BookPilot authorises ticking this legal box.
            self._snapshot(pid, "content_answers_needed")
            raise ManualStep({"type": "content_save", "title": "Approve KDP's confirmation",
                              "instructions": [
                                  "BookPilot filled every answer on KDP's content page (DRM, AI questions, files).",
                                  f"KDP asks you to confirm: \"{attestation}\"",
                                  "Click Approve and BookPilot ticks it for you and continues to rights & pricing. "
                                  "Or tick it yourself in the KDP window and click 'I've done this'."],
                              "approve": {"confirmation": "authorize_kdp_attestation",
                                          "label": "Approve — my answers are accurate"}})
        if attestation:
            todo.append(f"Tick KDP's confirmation box: \"{attestation}\" (or click Approve and BookPilot ticks it).")
        # Ask once; when you click Continue, BookPilot saves (KDP itself re-checks every answer).
        asked = getattr(self, "_content_answers_asked", set())
        if todo and pid not in asked:
            self._content_answers_asked = asked | {pid}
            self._snapshot(pid, "content_answers_needed")
            step = {"type": "content_save", "title": "Answer KDP's questions on the content page",
                    "instructions": todo + ["Then click Continue here; BookPilot clicks 'Save and Continue'."]}
            if attestation:
                step["approve"] = {"confirmation": "authorize_kdp_attestation",
                                   "label": "Approve — my answers are accurate"}
            raise ManualStep(step)
        if not self._click(sc["save_continue"]):
            raise ManualStep({"type": "content_save", "title": "Click 'Save and Continue' on the content page",
                              "instructions": ["Then click Continue here."]})
        try:
            self.page.wait_for_url(re.compile(r"/pricing"), timeout=60000)
            getattr(self, "_content_answers_asked", set()).discard(pid)
        except Exception:  # noqa: BLE001
            getattr(self, "_content_answers_asked", set()).discard(pid)
            errors = self._page_errors("content")
            raise ManualStep({"type": "content_save", "title": "KDP did not accept the content page",
                              "instructions": (["KDP reported:"] + errors if errors else []) +
                              ["Resolve it in the KDP window, then click Continue."]})

    # -------- pricing
    def _pricing(self, pid: str) -> None:
        d = self._data(pid)
        self._content_save(pid)
        if "/pricing" not in self.page.url:
            self._goto(self._url_for("pricing", d["doc_id"]))
        opts = d["opts"]
        sp = self.sel["pricing"]
        service.set_step(pid, "pricing", "in_progress")
        results = [self._set_checkbox("kdp_select", sp["kdp_select"], bool(opts.get("kdp_select")))]
        results.append(self._set_radio("territories", sp["territory_individual" if opts.get("territories") ==
                                                         "individual" else "territory_worldwide"]))
        results.append(self._set_radio("royalty", sp["royalty_70" if str(opts.get("royalty_plan")) == "70"
                                                     else "royalty_35"]))
        price = f"{float(opts.get('price_usd') or 0):.2f}"
        r = self._fill_text("price_usd", sp["price_us"], price)
        if r["status"] == "mismatch" and r.get("actual"):
            try:
                if abs(float(r["actual"].replace(",", ".")) - float(price)) < 0.001:
                    r["status"] = "verified"
            except ValueError:
                pass
        results.append(r)
        try:
            self.page.keyboard.press("Tab")  # let KDP recalculate other marketplaces
            self.page.wait_for_timeout(1500)
        except Exception:  # noqa: BLE001
            pass
        save = self._locate(sp["save_draft"])
        problems = [x for x in results if x["status"] != "verified"]
        if save is not None and not problems:
            save.click()
            self.page.wait_for_timeout(3000)
        self._snapshot(pid, "pricing_filled")
        if opts.get("territories") == "individual":
            problems.append({"field": "territories", "status": "manual",
                             "value": "Select the territories where you hold rights"})
        if problems:
            service.set_step(pid, "pricing", "in_progress", {"fields": results})
            raise ManualStep({"type": "pricing_fix", "title": "Finish the pricing page in the KDP window",
                              "instructions": [f"• {x['field']}: {x['status']} → {x.get('value', '')}"
                                               for x in problems] +
                              ["Review other marketplaces' prices that KDP calculated.",
                               "Do NOT click Publish yet. Click 'Save as Draft', then 'I've completed it' here."],
                              "fields": results})
        service.set_step(pid, "pricing", "done", {"fields": results})
        service.update(pid, state="awaiting_final_approval")
        service.set_manual(pid, None)
        self._stop_if_account_incomplete(pid)

    _ACCOUNT_INCOMPLETE_RX = re.compile(r"Account Information Incomplete|must complete your account information", re.I)

    def _stop_if_account_incomplete(self, pid: str) -> None:
        """KDP refuses to publish until tax, payment and identity details are complete. Say so
        plainly (the draft is saved) instead of letting a Publish attempt fail."""
        try:
            body = self.page.inner_text("body", timeout=5000)
        except Exception:  # noqa: BLE001
            return
        if not self._ACCOUNT_INCOMPLETE_RX.search(body):
            return
        self._snapshot(pid, "account_incomplete")
        activity.record(pid, "KDP: account information incomplete — publishing is blocked by Amazon until it is "
                             "completed; the draft is saved.", stage="kdp_submit", level="warning")
        raise ManualStep({
            "type": "account_incomplete", "title": "Amazon needs your KDP account details before publishing",
            "instructions": [
                "KDP says: 'Account Information Incomplete — you must complete your account information to publish.'",
                "Your book is saved as a draft on your KDP Bookshelf; nothing was published.",
                "In the KDP window click 'Go to my account' (or 'Your Account' at the top) and complete: "
                "author/publisher information, payment (bank account for royalties), the tax interview, and "
                "Two-Step Verification.",
                "Amazon may take a while to verify some of these. When KDP no longer shows the message, click "
                "Continue here and BookPilot checks again.",
            ]})

    # -------- page survey (diagnostics)
    def _survey(self, pid: str, **_: Any) -> None:
        """Record the structure of the saved draft's KDP pages (details with the category picker
        open, content, pricing) so the automation can be extended from facts.

        Read-only: nothing is typed, chosen or saved, no title is created and Publish is never
        touched. Pop-ups are closed without saving."""
        d = self._data(pid)
        if not d["doc_id"]:
            raise ManualStep({"type": "survey_needs_draft", "title": "No KDP draft to look at yet",
                              "instructions": ["Run the KDP automation until the details page has been saved "
                                               "once; then record the page layout."]})
        self._require_auth(pid)
        accept = lambda dlg: dlg.accept()  # noqa: E731  ("Leave page?" prompts: we saved nothing)
        self.page.on("dialog", accept)
        recorded = []
        try:
            self._goto(self._url_for("details", d["doc_id"]))
            self.page.wait_for_timeout(2000)
            if self._snapshot(pid, "survey_details"):
                recorded.append("details page")
            if self._click(self.sel["details"]["categories_button"]):
                self.page.wait_for_timeout(3000)
                if self._snapshot(pid, "survey_categories_picker"):
                    recorded.append("category picker")
                # Open the first top-level category list too, if the picker has one.
                try:
                    first_select = self.page.locator("[role=dialog] select, .a-popover select").first
                    if first_select.count():
                        self._snapshot(pid, "survey_categories_picker_select")
                except Exception:  # noqa: BLE001
                    pass
                self.page.keyboard.press("Escape")
                self.page.wait_for_timeout(800)
            self._goto(self._url_for("content", d["doc_id"]))
            self.page.wait_for_timeout(2500)
            if self._snapshot(pid, "survey_content"):
                recorded.append("content page (incl. AI questions)")
            self._goto(self._url_for("pricing", d["doc_id"]))
            self.page.wait_for_timeout(2500)
            if self._snapshot(pid, "survey_pricing"):
                recorded.append("pricing page")
        finally:
            try:
                self.page.remove_listener("dialog", accept)
            except Exception:  # noqa: BLE001
                pass
        activity.record(pid, "Recorded KDP page layout for: " + (", ".join(recorded) or "nothing"), stage="kdp")
        raise ManualStep({"type": "survey_done", "title": "KDP page layout recorded",
                          "instructions": [
                              "Recorded: " + (", ".join(recorded) or "nothing — see the log") + ". Nothing was changed "
                              "or saved in KDP.",
                              "Download 'KDP page maps' from the Evidence section and send the file to your developer. "
                              "It contains field names, labels and buttons only — not the values you typed.",
                              "Click Continue to close this message."]})

    # -------- publish
    def _publish(self, pid: str, **_: Any) -> None:
        s = service.get(pid)
        if s.submitted_at:
            return self._check_status(pid)
        if not s.final_approved_at:
            raise ManualStep({"type": "compliance", "title": "Final approval missing",
                              "instructions": ["Approve the final submission in the Publishing Centre."]})
        self._require_auth(pid)
        self._compliance_gate(pid, "publish")
        d = self._data(pid)
        if "/pricing" not in self.page.url:
            self._goto(self._url_for("pricing", d["doc_id"]))
        # Re-verify the price we are about to publish with.
        price = f"{float(d['opts'].get('price_usd') or 0):.2f}"
        ploc = self._locate(self.sel["pricing"]["price_us"])
        if ploc is not None:
            actual = (ploc.input_value() or "").strip()
            try:
                same = abs(float(actual.replace(",", ".")) - float(price)) < 0.001
            except ValueError:
                same = False
            if not same:
                raise ManualStep({"type": "pricing_fix", "title": "Price on KDP differs from your approval",
                                  "instructions": [f"KDP shows '{actual}', you approved ${price}. Fix it in KDP, "
                                                   "save as draft, then approve again."]})
        self._stop_if_account_incomplete(pid)
        self._snapshot(pid, "before_publish")
        btn = self._locate(self.sel["pricing"]["publish"])
        if btn is None:
            raise ManualStep({"type": "publish_manual", "title": "Click 'Publish Your Kindle eBook' yourself",
                              "instructions": ["BookPilot could not find the Publish button.",
                                               "Click 'Publish Your Kindle eBook' in the KDP window, then click "
                                               "'Verify submission' here — BookPilot will check your Bookshelf."]})
        activity.record(pid, "Clicking 'Publish Your Kindle eBook' (approved by you)", stage="kdp_submit")
        btn.click()
        outcome, text = self._wait_for_text(self.sel["pricing"]["confirmation_text"], 120, "pricing",
                                            label="publish confirmation")
        shot = self._snapshot(pid, "after_publish")
        if outcome == "success":
            now = utcnow()
            service.update(pid, state="submitted", submitted_at=now, kdp_status_text="Submitted", last_error=None)
            service.set_step(pid, "publish", "done", {"confirmation": text[:500], "screenshot": shot,
                                                      "url": self.page.url})
            service.add_evidence(pid, "submission_confirmation", url=self.page.url, screenshot=shot, text=text)
            with session_scope() as db:
                p = db.get(Project, pid)
                p.workflow_completed_at = p.workflow_completed_at or now  # keep a hand-stopped time
                p.status = "submitted"
            service.set_manual(pid, None)
            self.page.wait_for_timeout(3000)
            self._check_status(pid)
        else:
            reason = text if outcome == "error" else "No confirmation appeared within 2 minutes."
            service.update(pid, last_error=f"Submission not confirmed: {reason}")
            raise ManualStep({"type": "publish_unconfirmed", "title": "Submission NOT confirmed",
                              "instructions": [f"KDP did not show a confirmation. {reason}",
                                               "Look at the KDP window. If KDP shows an error, fix it there.",
                                               "Click 'Verify submission' to check your Bookshelf. BookPilot will "
                                               "only mark the book submitted if KDP shows it in review or live."]})

    def _check_status(self, pid: str, **_: Any) -> None:
        self._launch()
        self._require_auth(pid)
        d = self._data(pid)
        self._goto(self._url_for("bookshelf"))
        row_text = None
        bs = self.sel["bookshelf"]
        if d["doc_id"]:
            for sel in bs["row_for_doc"]:
                loc = self.page.locator(sel.format(doc_id=d["doc_id"]))
                if loc.count():
                    row_text = loc.first.inner_text()
                    break
        if row_text is None and d["meta"].get("title"):
            search = self._locate({"selectors": bs["search_input"]})
            if search is not None:
                try:
                    search.fill(d["meta"]["title"])
                    search.press("Enter")
                    self.page.wait_for_timeout(2500)
                except Exception:  # noqa: BLE001
                    pass
            for sel in bs["row_for_title"]:
                loc = self.page.locator(sel.format(title=d["meta"]["title"].replace('"', '\\"')))
                if loc.count():
                    row_text = loc.last.inner_text()
                    break
        shot = self._snapshot(pid, "bookshelf_status")
        now = utcnow()
        if row_text is None:
            service.update(pid, last_status_check_at=now)
            st = service.get(pid)
            if not st.kdp_document_id and not st.submitted_at:
                raise ManualStep({"type": "status_unknown", "title": "This book is not on KDP yet",
                                  "instructions": [f"“{d['meta'].get('title') or 'This book'}” is not on your KDP Bookshelf because it has not been sent to KDP yet. Nothing is wrong.",
                                                   "Click “Close”, then “Connect my KDP account” to start the upload. "
                                                   "BookPilot fills in KDP for you and stops before Publish."]})
            raise ManualStep({"type": "status_unknown", "title": "Could not find the book on your Bookshelf",
                              "instructions": ["BookPilot could not locate this title on the KDP Bookshelf.",
                                               "Check the Bookshelf in the KDP window, then click “Check again”, or click “Close”. No status was recorded."]})
        mapped, word = None, None
        for w, st in bs["status_words"].items():
            if re.search(rf"\b{re.escape(w)}\b", row_text):
                mapped, word = st, w
                break
        asin = None
        m = re.search(bs["asin_regex"], row_text)
        if m:
            asin = m.group(1)
        s = service.get(pid)
        fields: dict[str, Any] = {"last_status_check_at": now, "kdp_status_text": word or row_text[:120]}
        if asin:
            fields["asin"] = asin
        if mapped in ("under_review", "published", "rejected"):
            fields["state"] = mapped
            service.set_manual(pid, None)  # nothing left to do in the KDP forms: the book is submitted
            if not s.submitted_at:  # user published manually; the bookshelf proves submission
                fields["submitted_at"] = now
                service.set_step(pid, "publish", "manual", {"verified_by": "bookshelf status", "status": word})
                with session_scope() as db:
                    p = db.get(Project, pid)
                    p.workflow_completed_at = p.workflow_completed_at or now
        elif mapped == "draft" and s.submitted_at:
            fields["last_error"] = ("KDP still lists this title as a Draft although a confirmation was seen. "
                                    "Check the KDP window; it may need a few minutes.")
        service.update(pid, **fields)
        service.add_evidence(pid, "status_check", url=self.page.url, screenshot=shot, text=row_text[:500],
                             data={"mapped": mapped, "asin": asin})
        activity.record(pid, f"KDP Bookshelf status: {word or 'unknown'}" + (f" (ASIN {asin})" if asin else ""),
                        stage="kdp_submit")

    # -------- manual completion
    def _manual_done(self, pid: str, action_type: str | None = None, choice: str | None = None, **_: Any) -> None:
        s = service.get(pid)
        current = (s.manual_action or {}).get("type")
        action_type = action_type or current
        if self._ctx is None or self._browser_gone():
            self._launch()
            self._goto_safe(self._url_for("bookshelf"))
        service.set_manual(pid, None)
        if action_type == "auth":
            if self._is_authenticated():
                self._on_authenticated(pid)
                return self._continue(pid)
            service.update(pid, state="awaiting_auth")
            raise ManualStep(self._auth_action("Still not signed in."))
        if action_type == "duplicate_found":
            return self._details(pid, mode="adopt" if choice == "adopt" else "create_new")
        if action_type == "open_new_ebook":
            return self._details(pid, mode="create_new")
        if action_type in ("review_details", "details_errors"):
            return self._details_save(pid)
        if action_type == "content_fix":
            service.set_step(pid, "content", "manual", {"note": "uploads completed by you in KDP"})
            service.update(pid, state="awaiting_preview")
            raise ManualStep(self._preview_action())
        if action_type == "preview":
            service.update(pid, preview_approved_at=utcnow())
            service.set_step(pid, "preview", "done")
            return self._pricing(pid)
        if action_type == "content_save":
            return self._pricing(pid)
        if action_type in ("survey_done", "survey_needs_draft"):
            return None
        if action_type == "account_incomplete":
            d = self._data(pid)
            self._goto(self._url_for("pricing", d["doc_id"]))
            self._stop_if_account_incomplete(pid)
            service.update(pid, state="awaiting_final_approval")
            return None
        if action_type == "pricing_fix":
            service.set_step(pid, "pricing", "manual", {"note": "pricing completed by you in KDP"})
            service.update(pid, state="awaiting_final_approval")
            return None
        if action_type in ("publish_manual", "publish_unconfirmed", "status_unknown"):
            return self._check_status(pid)
        if action_type == "automation_error":
            step = (s.manual_action or {}).get("step")
            mapping = {"details": "details", "content": "content", "pricing": "pricing"}
            if step in mapping:
                service.set_step(pid, mapping[step], "manual", {"note": "completed by you in KDP"})
                if step == "details":
                    doc = self._doc_id_from_url()
                    if doc:
                        service.update(pid, kdp_document_id=doc)
            return self._continue(pid)
        return self._continue(pid)


agent = KdpAgent()
