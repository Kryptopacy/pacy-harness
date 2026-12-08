"""Playwright end-to-end smoke suite for the Next.js 16 Operator Console."""

from __future__ import annotations

import asyncio
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Iterator

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
UI_DIR = REPO_ROOT / "ui"


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _port_is_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex((host, port)) == 0


def _terminate_proc_tree(proc: subprocess.Popen[bytes] | subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


@pytest.fixture(scope="module")
def next_ui_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    if not (UI_DIR / ".next").exists():
        pytest.skip("ui/.next build not present; run `npm run build` in ui/ first")
    npx_bin = shutil.which("npx.cmd" if sys.platform == "win32" else "npx")
    if not npx_bin:
        pytest.skip("npx not found on PATH")

    # Optionally spin up the local FastAPI daemon on 8765 when available
    daemon_server = None
    daemon_thread = None
    orig_config = None
    if not _port_is_open("127.0.0.1", 8765):
        import uvicorn
        import towiu.server as server_module

        ws = tmp_path_factory.mktemp("e2e_ws")
        (ws / "sample.py").write_text("def greet():\n    return 'hello towiu'\n", encoding="utf-8")
        orig_config = server_module.config
        server_module.config = orig_config.model_copy(
            deep=True,
            update={"workspace_root": str(ws), "secret_token": ""},
        )
        uv_cfg = uvicorn.Config(
            server_module.app,
            host="127.0.0.1",
            port=8765,
            log_level="warning",
        )
        daemon_server = uvicorn.Server(uv_cfg)
        daemon_thread = threading.Thread(target=daemon_server.run, daemon=True)
        daemon_thread.start()
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline and not _port_is_open("127.0.0.1", 8765):
            time.sleep(0.1)

    ui_port = _find_free_port()
    env = os.environ.copy()
    env["PORT"] = str(ui_port)
    proc = subprocess.Popen(
        [npx_bin, "next", "start", "-H", "127.0.0.1", "-p", str(ui_port)],
        cwd=str(UI_DIR),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )

    try:
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            if _port_is_open("127.0.0.1", ui_port):
                break
            if proc.poll() is not None:
                out = proc.stdout.read().decode("utf-8", errors="replace") if proc.stdout else ""
                pytest.fail(f"Next.js server exited early ({proc.returncode}): {out}")
            time.sleep(0.2)
        else:
            pytest.fail(f"Timed out waiting for Next.js UI server on port {ui_port}")

        yield f"http://127.0.0.1:{ui_port}"
    finally:
        _terminate_proc_tree(proc)
        if daemon_server is not None:
            daemon_server.should_exit = True
        if daemon_thread is not None:
            daemon_thread.join(timeout=5)
        if orig_config is not None:
            import towiu.server as server_module
            server_module.config = orig_config


async def _launch_browser(pw):
    for kwargs in (
        {"headless": True},
        {"headless": True, "channel": "msedge"},
        {"headless": True, "channel": "chrome"},
    ):
        try:
            return await pw.chromium.launch(**kwargs)
        except Exception:
            continue
    return None


def test_ui_routes_render_and_command_palette(next_ui_url: str) -> None:
    playwright_async = pytest.importorskip("playwright.async_api")

    async def _run() -> None:
        async with playwright_async.async_playwright() as pw:
            browser = await _launch_browser(pw)
            if browser is None:
                pytest.skip("No Playwright Chromium/Edge/Chrome binary available")

            context = await browser.new_context(viewport={"width": 1280, "height": 800})
            page = await context.new_page()
            page_errors: list[str] = []
            page.on("pageerror", lambda err: page_errors.append(str(err)))

            routes = [
                "/",
                "/ide",
                "/terminal",
                "/meta",
                "/evals",
                "/settings",
                "/login",
                "/build-with-us",
            ]
            for route in routes:
                resp = await page.goto(f"{next_ui_url}{route}", wait_until="domcontentloaded")
                assert resp is not None and resp.status == 200, f"{route} returned {resp and resp.status}"
                await page.wait_for_timeout(150)
                body_len = await page.evaluate("() => (document.body.innerText || '').trim().length")
                assert body_len > 20, f"{route} rendered empty body"

            # Verify global Ctrl+K Command Palette & tab switching on Console (/)
            await page.goto(f"{next_ui_url}/", wait_until="networkidle")
            await page.keyboard.press("Control+k")
            palette = page.get_by_role("dialog", name="Command palette")
            await palette.wait_for(state="visible", timeout=5000)
            await page.keyboard.press("Escape")
            await palette.wait_for(state="hidden", timeout=5000)

            await page.get_by_role("tab", name="Browser").click()
            await page.get_by_placeholder("CSS / text selector (e.g. button:has-text('Sign in'))").wait_for(
                state="visible", timeout=5000
            )
            await page.get_by_role("tab", name="Review / Diff").click()
            await page.get_by_role("tab", name="Agent Stream").click()

            # Verify /ide loads file explorer cleanly (and sample.py when daemon started by fixture)
            await page.goto(f"{next_ui_url}/ide", wait_until="networkidle")
            sample_item = page.get_by_text("sample.py").first
            if await sample_item.count() > 0:
                await sample_item.click()
                await page.wait_for_timeout(200)

            assert page_errors == [], f"Uncaught page errors during E2E navigation: {page_errors}"
            await context.close()
            await browser.close()

    asyncio.run(_run())
