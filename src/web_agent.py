"""Thread-safe Playwright Web Agent using installed Chrome/Edge.

Runs Playwright sync API inside a dedicated worker thread so voice commands can
safely open pages, click buttons/links, type into inputs, scroll, and summarize
pages without thread-affinity or asyncio loop conflicts.
"""
from __future__ import annotations

import atexit
import logging
import os
import queue
import re
import threading
from typing import Any, Callable, Optional
from urllib.parse import quote_plus

logger = logging.getLogger(__name__)

_COMMON_SITES = {
    "google": "https://www.google.com",
    "youtube": "https://www.youtube.com",
    "wikipedia": "https://www.wikipedia.org",
    "github": "https://github.com",
    "reddit": "https://www.reddit.com",
    "rgpv": "https://www.rgpv.ac.in",
    "amazon": "https://www.amazon.in",
    "flipkart": "https://www.flipkart.com",
    "chatgpt": "https://chatgpt.com",
    "stackoverflow": "https://stackoverflow.com",
}

_ORDINAL_MAP = {
    "first": 0, "1st": 0, "pehla": 0, "pahla": 0, "1": 0,
    "second": 1, "2nd": 1, "doosra": 1, "dusra": 1, "2": 1,
    "third": 2, "3rd": 2, "teesra": 2, "tisra": 2, "3": 2,
    "fourth": 3, "4th": 3, "chautha": 3, "4": 3,
    "fifth": 4, "5th": 4, "paanchva": 4, "5": 4,
}


def _normalize_url(target: str) -> str:
    t = (target or "").strip().strip('"').strip("'")
    if not t:
        return "https://www.google.com"
    low = t.lower()
    if low in _COMMON_SITES:
        return _COMMON_SITES[low]
    if low.startswith(("http://", "https://", "data:", "file://")):
        return t
    if " " not in t and "." in t:
        return "https://" + t
    return f"https://www.google.com/search?q={quote_plus(t)}"


class _WebAgentWorker:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._tasks: queue.Queue = queue.Queue()
        self._pw = None
        self._browser = None
        self._context = None
        self._page = None
        self._active = False

    def is_open(self) -> bool:
        return self._active

    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._loop,
                    name="JarvisWebAgent",
                    daemon=True,
                )
                self._thread.start()

    def _loop(self) -> None:
        while True:
            fn, args, kwargs, reply_q = self._tasks.get()
            try:
                res = fn(*args, **kwargs)
                reply_q.put((True, res))
            except Exception as exc:
                logger.exception("WebAgent worker error")
                reply_q.put((False, exc))

    def run(self, fn: Callable[..., Any], *args: Any, timeout: float = 30.0, **kwargs: Any) -> Any:
        self._ensure_thread()
        reply_q: queue.Queue = queue.Queue(maxsize=1)
        self._tasks.put((fn, args, kwargs, reply_q))
        try:
            ok, payload = reply_q.get(timeout=timeout)
        except queue.Empty:
            return "Web agent command timed out."
        if ok:
            return payload
        return f"Web agent error: {payload}"

    def _ensure_page(self):
        from playwright.sync_api import sync_playwright

        if self._page is not None:
            try:
                if not self._page.is_closed():
                    return self._page
            except Exception:
                self._page = None

        if self._pw is None:
            self._pw = sync_playwright().start()

        headless = os.environ.get("JARVIS_WEB_HEADLESS", "0").strip().lower() in {"1", "true", "yes"}
        if self._browser is None or not self._browser.is_connected():
            last_err = None
            for channel in ("chrome", "msedge", None):
                try:
                    launch_kwargs = {"headless": headless}
                    if channel:
                        launch_kwargs["channel"] = channel
                    self._browser = self._pw.chromium.launch(**launch_kwargs)
                    break
                except Exception as exc:
                    last_err = exc
            if self._browser is None:
                raise RuntimeError(f"Browser launch failed: {last_err}")

        if self._context is None:
            self._context = self._browser.new_context(viewport={"width": 1280, "height": 800})
        self._page = self._context.new_page()
        self._page.set_default_timeout(8000)
        self._active = True
        return self._page

    def _open_impl(self, target: str) -> str:
        page = self._ensure_page()
        url = _normalize_url(target)
        page.goto(url, wait_until="domcontentloaded", timeout=20000)
        try:
            page.wait_for_load_state("networkidle", timeout=3000)
        except Exception:
            pass
        title = (page.title() or "").strip() or url
        return f"Web agent ne khol diya: {title}"

    def _click_impl(self, target: str) -> str:
        if not self._active or self._page is None or self._page.is_closed():
            return "Web agent browser abhi khula nahi hai. Pehle 'web open <site>' boliye."
        page = self._page
        raw = (target or "").strip().strip('"').strip("'")
        if not raw:
            return "Kis button ya link par click karna hai, naam boliye."

        # Support ordinal clicks like "first link", "2nd result", "pehla button"
        ord_m = re.fullmatch(
            r"(?:the\s+)?(first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th|pehla|pahla|doosra|dusra|teesra|tisra|\d+)\s+(link|result|button|item)",
            raw,
            re.IGNORECASE,
        )
        if ord_m:
            idx = _ORDINAL_MAP.get(ord_m.group(1).lower(), 0)
            kind = ord_m.group(2).lower()
            selector = "button, [role='button']" if kind == "button" else "a[href]"
            loc = page.locator(selector)
            count = min(loc.count(), 40)
            visible_hits = []
            for i in range(count):
                el = loc.nth(i)
                try:
                    if el.is_visible():
                        txt = (el.inner_text() or "").strip()
                        if txt:
                            visible_hits.append((el, txt))
                            if len(visible_hits) > idx:
                                break
                except Exception:
                    continue
            if idx < len(visible_hits):
                el, label = visible_hits[idx]
                el.scroll_into_view_if_needed(timeout=3000)
                el.click(timeout=6000)
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=3000)
                except Exception:
                    pass
                return f"Click kar diya: '{label[:60]}'."
            return f"Page par utne visible {kind}s nahi mile."

        # Accessible & visible locator priority
        rx = re.compile(re.escape(raw), re.IGNORECASE)
        candidates = [
            page.get_by_role("button", name=rx),
            page.get_by_role("link", name=rx),
            page.get_by_text(rx),
            page.locator(f"[aria-label*='{raw.replace(chr(39), '')}' i], [title*='{raw.replace(chr(39), '')}' i]"),
        ]
        for loc in candidates:
            try:
                cnt = min(loc.count(), 12)
                for i in range(cnt):
                    el = loc.nth(i)
                    if el.is_visible():
                        el.scroll_into_view_if_needed(timeout=3000)
                        el.click(timeout=6000)
                        try:
                            page.wait_for_load_state("domcontentloaded", timeout=3000)
                        except Exception:
                            pass
                        title = (page.title() or "").strip()
                        return f"'{raw}' par click kar diya." + (f" Current page: {title}." if title else "")
            except Exception:
                continue
        return f"Is page par '{raw}' naam ka koi visible button ya link nahi mila."

    def _type_impl(self, text: str, field: Optional[str] = None, press_enter: bool = True) -> str:
        if not self._active or self._page is None or self._page.is_closed():
            if press_enter and not field:
                return self._open_impl(text)
            return "Web agent browser abhi khula nahi hai. Pehle 'web open <site>' boliye."
        page = self._page
        locators = []
        if field:
            rx = re.compile(re.escape(field.strip()), re.IGNORECASE)
            locators.extend([
                page.get_by_placeholder(rx),
                page.get_by_label(rx),
                page.get_by_role("textbox", name=rx),
                page.get_by_role("searchbox", name=rx),
            ])
        locators.extend([
            page.get_by_role("searchbox"),
            page.locator("input[type='search'], input[name='q'], textarea[name='q'], input[name='search_query']"),
            page.locator("input[type='text']:visible, textarea:visible"),
            page.get_by_role("textbox"),
        ])
        for loc in locators:
            try:
                cnt = min(loc.count(), 8)
                for i in range(cnt):
                    el = loc.nth(i)
                    if el.is_visible() and el.is_enabled():
                        el.scroll_into_view_if_needed(timeout=3000)
                        el.click(timeout=4000)
                        el.fill(text, timeout=5000)
                        if press_enter:
                            el.press("Enter")
                            try:
                                page.wait_for_load_state("domcontentloaded", timeout=4000)
                            except Exception:
                                pass
                        return f"'{text}' type kar diya" + (" aur submit kar diya." if press_enter else ".")
            except Exception:
                continue
        return "Is page par koi active text ya search box nahi mila."

    def _extract_page_impl(self) -> tuple[str, str, str]:
        if not self._active or self._page is None or self._page.is_closed():
            return "", "", ""
        page = self._page
        title = (page.title() or "").strip()
        url = page.url or ""
        try:
            body = page.locator("body").inner_text(timeout=5000)
        except Exception:
            body = ""
        cleaned = re.sub(r"\s+", " ", body or "").strip()[:4000]
        return title, url, cleaned

    def _links_impl(self, limit: int = 6) -> str:
        if not self._active or self._page is None or self._page.is_closed():
            return "Web agent browser abhi khula nahi hai."
        page = self._page
        seen = []
        loc = page.locator("a[href], button, [role='button']")
        count = min(loc.count(), 60)
        for i in range(count):
            el = loc.nth(i)
            try:
                if not el.is_visible():
                    continue
                txt = re.sub(r"\s+", " ", el.inner_text() or "").strip()
                if 2 <= len(txt) <= 50 and txt.lower() not in {s.lower() for s in seen}:
                    seen.append(txt)
                    if len(seen) >= limit:
                        break
            except Exception:
                continue
        if not seen:
            return "Is page par clear clickable links nahi dikh rahe."
        return "Page par yeh main options hain: " + ", ".join(seen) + "."

    def _scroll_impl(self, direction: str = "down") -> str:
        if not self._active or self._page is None or self._page.is_closed():
            return "Web agent browser abhi khula nahi hai."
        delta = 650 if direction.lower() == "down" else -650
        self._page.mouse.wheel(0, delta)
        return "Page neeche scroll kar diya." if delta > 0 else "Page upar scroll kar diya."

    def _nav_impl(self, action: str) -> str:
        if not self._active or self._page is None or self._page.is_closed():
            return "Web agent browser abhi khula nahi hai."
        if action == "back":
            self._page.go_back(wait_until="domcontentloaded", timeout=8000)
            return f"Pichle page par wapas aa gaye: {self._page.title() or self._page.url}"
        self._page.go_forward(wait_until="domcontentloaded", timeout=8000)
        return f"Agle page par chale gaye: {self._page.title() or self._page.url}"

    def _close_impl(self) -> str:
        was_open = self._active
        self._active = False
        for obj, method in ((self._page, "close"), (self._context, "close"), (self._browser, "close"), (self._pw, "stop")):
            if obj is not None:
                try:
                    getattr(obj, method)()
                except Exception:
                    pass
        self._page = None
        self._context = None
        self._browser = None
        self._pw = None
        return "Web agent browser band kar diya hai." if was_open else "Web agent browser pehle se band hai."


_WORKER = _WebAgentWorker()
atexit.register(lambda: _WORKER.run(_WORKER._close_impl, timeout=5.0) if _WORKER.is_open() else None)


def is_open() -> bool:
    return _WORKER.is_open()


def web_open(target: str) -> str:
    return _WORKER.run(_WORKER._open_impl, target)


def web_click(target: str) -> str:
    return _WORKER.run(_WORKER._click_impl, target)


def web_type(text: str, field: Optional[str] = None, press_enter: bool = True) -> str:
    return _WORKER.run(_WORKER._type_impl, text, field, press_enter)


def web_links(limit: int = 6) -> str:
    return _WORKER.run(_WORKER._links_impl, limit)


def web_scroll(direction: str = "down") -> str:
    return _WORKER.run(_WORKER._scroll_impl, direction)


def web_back() -> str:
    return _WORKER.run(_WORKER._nav_impl, "back")


def web_forward() -> str:
    return _WORKER.run(_WORKER._nav_impl, "forward")


def web_close() -> str:
    return _WORKER.run(_WORKER._close_impl)


def web_summarize() -> str:
    extracted = _WORKER.run(_WORKER._extract_page_impl)
    if not isinstance(extracted, tuple):
        return str(extracted)
    title, url, body = extracted
    if not body:
        return "Web agent mein abhi koi readable webpage open nahi hai. Pehle 'web open <site>' boliye."
    try:
        from .llm_client import fast_chat
        prompt = (
            f"Summarize this webpage in 2 to 3 crisp, natural sentences (Hinglish or English). "
            f"Do not use bullet points or markdown.\nTitle: {title}\nURL: {url}\nContent:\n{body[:3200]}"
        )
        reply = fast_chat(messages=[{"role": "user", "content": prompt}])
        if isinstance(reply, dict):
            reply = reply.get("message", {}).get("content", "") or reply.get("content", "")
        reply = str(reply or "").strip()
        if reply:
            return reply
    except Exception:
        pass
    return f"{title}: {body[:260]}..."
