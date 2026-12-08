"""In-Harness Headless Browser Engine (Playwright + Chromium/Edge fallback).

Provides an isolated, stateful browser viewport per session so the agent can:
- Navigate to localhost dev servers or external docs
- Inspect DOM interactive elements, console errors, and failed network requests
- Click, type, scroll, evaluate read-only/debug JS, and capture viewport screenshots
- Stream live browser state snapshots back to the Next.js Console Browser tab
"""

from __future__ import annotations

import base64
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse


ALLOWED_BROWSER_SCHEMES = {"http", "https"}


def validate_browser_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        raise ValueError("URL cannot be empty")
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ALLOWED_BROWSER_SCHEMES:
        raise PermissionError(
            f"Blocked browser navigation to unsupported scheme '{parsed.scheme}'. Only http:// and https:// are permitted."
        )
    if not parsed.netloc:
        raise ValueError(f"Invalid URL '{url}': missing host")
    return url


class BrowserSessionManager:
    """Manages a lazy-initialized Playwright browser page for one agent/operator session."""

    def __init__(self, headless: bool = True):
        self.headless = headless
        self._playwright: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None
        self.console_logs: List[Dict[str, str]] = []
        self.network_errors: List[Dict[str, Any]] = []
        self.last_state: Dict[str, Any] = {
            "active": False,
            "url": "",
            "title": "",
            "screenshot_b64": "",
            "console_logs": [],
            "network_errors": [],
            "interactive_elements": [],
        }

    async def _ensure_page(self) -> Any:
        if self._page is not None and not self._page.is_closed():
            return self._page

        try:
            from playwright.async_api import async_playwright
        except ImportError as e:
            raise RuntimeError(
                "Playwright is not installed. Run `uv add playwright && uv run playwright install chromium`."
            ) from e

        self._playwright = await async_playwright().start()
        launch_errors: List[str] = []
        # Try bundled Playwright Chromium first, then fall back to system Edge/Chrome on host.
        for kwargs in (
            {"headless": self.headless},
            {"headless": self.headless, "channel": "msedge"},
            {"headless": self.headless, "channel": "chrome"},
        ):
            try:
                self._browser = await self._playwright.chromium.launch(**kwargs)
                break
            except Exception as exc:
                launch_errors.append(str(exc))

        if self._browser is None:
            await self.close()
            raise RuntimeError(
                "Could not launch Chromium/Edge/Chrome for in-harness browser. "
                "Run `uv run playwright install chromium`. Details: "
                + "; ".join(launch_errors[-1:])
            )

        self._context = await self._browser.new_context(viewport={"width": 1280, "height": 800})
        self._page = await self._context.new_page()

        def on_console(msg: Any) -> None:
            self.console_logs.append({"level": str(msg.type), "text": str(msg.text)[:400]})
            if len(self.console_logs) > 50:
                self.console_logs = self.console_logs[-50:]

        def on_pageerror(err: Any) -> None:
            self.console_logs.append({"level": "pageerror", "text": str(err)[:400]})
            if len(self.console_logs) > 50:
                self.console_logs = self.console_logs[-50:]

        def on_response(resp: Any) -> None:
            try:
                if resp.status >= 400:
                    self.network_errors.append({
                        "url": str(resp.url)[:200],
                        "status": int(resp.status),
                        "method": str(resp.request.method),
                    })
                    if len(self.network_errors) > 30:
                        self.network_errors = self.network_errors[-30:]
            except Exception:
                pass

        self._page.on("console", on_console)
        self._page.on("pageerror", on_pageerror)
        self._page.on("response", on_response)
        return self._page

    async def _capture_state(self, full_page: bool = False) -> Dict[str, Any]:
        page = self._page
        if page is None or page.is_closed():
            return dict(self.last_state)

        title = ""
        try:
            title = await page.title()
        except Exception:
            pass

        screenshot_b64 = ""
        try:
            raw = await page.screenshot(type="png", full_page=full_page)
            screenshot_b64 = "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
        except Exception:
            pass

        interactive: List[Dict[str, str]] = []
        try:
            interactive = await page.evaluate(
                """() => {
                    const els = Array.from(document.querySelectorAll('a, button, input, select, textarea, [role="button"]'));
                    return els.slice(0, 35).map((el, idx) => {
                        const tag = el.tagName.toLowerCase();
                        const id = el.id ? '#' + el.id : '';
                        const name = el.getAttribute('name') ? `[name="${el.getAttribute('name')}"]` : '';
                        const aria = el.getAttribute('aria-label') ? `[aria-label="${el.getAttribute('aria-label')}"]` : '';
                        const text = (el.innerText || el.value || el.getAttribute('placeholder') || '').trim().slice(0, 60);
                        return {
                            index: String(idx),
                            tag,
                            selector: id || name || aria || `${tag}:nth-of-type(${idx + 1})`,
                            text,
                        };
                    });
                }"""
            )
        except Exception:
            interactive = []

        self.last_state = {
            "active": True,
            "url": page.url or "",
            "title": title,
            "screenshot_b64": screenshot_b64,
            "console_logs": list(self.console_logs[-20:]),
            "network_errors": list(self.network_errors[-15:]),
            "interactive_elements": interactive,
        }
        return dict(self.last_state)

    async def navigate(self, url: str, wait_until: str = "domcontentloaded") -> Dict[str, Any]:
        safe_url = validate_browser_url(url)
        page = await self._ensure_page()
        self.console_logs.clear()
        self.network_errors.clear()
        await page.goto(safe_url, wait_until=wait_until, timeout=30000)
        try:
            await page.wait_for_load_state("networkidle", timeout=3000)
        except Exception:
            pass
        return await self._capture_state()

    async def click(self, selector: str) -> Dict[str, Any]:
        page = await self._ensure_page()
        await page.locator(selector).first.click(timeout=10000)
        try:
            await page.wait_for_load_state("networkidle", timeout=2000)
        except Exception:
            pass
        return await self._capture_state()

    async def type_text(self, selector: str, text: str, submit: bool = False) -> Dict[str, Any]:
        page = await self._ensure_page()
        loc = page.locator(selector).first
        await loc.fill(text, timeout=10000)
        if submit:
            await loc.press("Enter")
            try:
                await page.wait_for_load_state("networkidle", timeout=2500)
            except Exception:
                pass
        return await self._capture_state()

    async def scroll(self, direction: str = "down", pixels: int = 600) -> Dict[str, Any]:
        page = await self._ensure_page()
        delta = abs(pixels) if direction.lower() != "up" else -abs(pixels)
        await page.mouse.wheel(0, delta)
        await page.wait_for_timeout(300)
        return await self._capture_state()

    async def screenshot(self, full_page: bool = False) -> Dict[str, Any]:
        await self._ensure_page()
        return await self._capture_state(full_page=full_page)

    async def eval_js(self, expression: str) -> Dict[str, Any]:
        page = await self._ensure_page()
        result = await page.evaluate(expression)
        state = await self._capture_state()
        state["eval_result"] = result
        return state

    async def close(self) -> None:
        for obj, method in (
            (self._page, "close"),
            (self._context, "close"),
            (self._browser, "close"),
            (self._playwright, "stop"),
        ):
            if obj is not None:
                try:
                    await getattr(obj, method)()
                except Exception:
                    pass
        self._page = None
        self._context = None
        self._browser = None
        self._playwright = None
        self.last_state["active"] = False
