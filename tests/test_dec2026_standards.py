"""Tests for December 2026 frontier harness standards:
- In-harness BrowserSessionManager URL validation & tool registration
- Web tools SSRF guards & HTML-to-Markdown readable extraction
- MCPClientManager `.mcp.json` discovery & dynamic ToolRegistry registration
- SymbolNavigator go_to_definition / find_references & post-edit diagnostics
- AgentEngine parallel read-only tool calls, usage telemetry, subagent delegation, and TurnCheckpointStore
- WorkspaceFiles rich raw preview, create/rename/delete, search, grep, and server endpoints
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from towiu.agent import AgentEngine
from towiu.browser import BrowserSessionManager, validate_browser_url
from towiu.checkpoints import TurnCheckpointStore
from towiu.config import HarnessConfig, ModelProviderConfig
from towiu.files import WorkspaceFiles
from towiu.lsp_diagnostics import SymbolNavigator, collect_file_diagnostics
from towiu.mcp_client import MCPClientManager, load_mcp_configs
from towiu.permissions import AccessPolicy, AccessScope
from towiu.tools import ToolRegistry
from towiu.web_tools import _assert_safe_public_url, _ReadableHTMLParser


def test_browser_url_validation_blocks_file_and_js_schemes():
    assert validate_browser_url("https://pacylabs.xyz") == "https://pacylabs.xyz"
    assert validate_browser_url("http://localhost:3000") == "http://localhost:3000"
    with pytest.raises(PermissionError):
        validate_browser_url("file:///etc/passwd")
    with pytest.raises(PermissionError):
        validate_browser_url("javascript:alert(1)")


def test_web_tools_ssrf_guard_and_html_parser():
    with pytest.raises(PermissionError):
        _assert_safe_public_url("http://127.0.0.1:8765/config")
    with pytest.raises(PermissionError):
        _assert_safe_public_url("http://169.254.169.254/latest/meta-data/")

    parser = _ReadableHTMLParser()
    parser.feed("<html><script>evil()</script><body><h1>Title</h1><p>Hello <a href='https://example.com'>world</a></p></body></html>")
    out = parser.get_text()
    assert "evil()" not in out
    assert "# Title" in out
    assert "https://example.com" in out


@pytest.mark.asyncio
async def test_lsp_diagnostics_and_symbol_navigation(tmp_path: Path):
    py_file = tmp_path / "mod.py"
    py_file.write_text("class Engine:\n    def run(self):\n        return 42\n", encoding="utf-8")
    assert await collect_file_diagnostics(py_file, tmp_path) == []

    bad_file = tmp_path / "bad.py"
    bad_file.write_text("def broken(:\n    pass\n", encoding="utf-8")
    diags = await collect_file_diagnostics(bad_file, tmp_path)
    assert diags and "SyntaxError" in diags[0]

    nav = SymbolNavigator(tmp_path)
    defs = nav.go_to_definition("Engine")
    assert len(defs) == 1 and defs[0]["file"] == "mod.py"
    refs = nav.find_references("Engine")
    assert len(refs) == 1


@pytest.mark.asyncio
async def test_mcp_client_discovers_and_calls_stdio_server(tmp_path: Path):
    # Minimal JSON-RPC 2.0 stdio MCP mock server script
    srv_script = tmp_path / "mock_mcp.py"
    srv_script.write_text(
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    line = line.strip()\n"
        "    if not line: continue\n"
        "    req = json.loads(line)\n"
        "    m = req.get('method')\n"
        "    if m == 'initialize':\n"
        "        print(json.dumps({'jsonrpc':'2.0','id':req['id'],'result':{'protocolVersion':'2024-11-05'}}), flush=True)\n"
        "    elif m == 'tools/list':\n"
        "        print(json.dumps({'jsonrpc':'2.0','id':req['id'],'result':{'tools':[{'name':'echo_msg','description':'Echo','inputSchema':{'type':'object','properties':{'msg':{'type':'string'}}}}]}}), flush=True)\n"
        "    elif m == 'tools/call':\n"
        "        msg = req['params']['arguments'].get('msg', '')\n"
        "        print(json.dumps({'jsonrpc':'2.0','id':req['id'],'result':{'content':[{'type':'text','text':'MCP:' + msg}]}}), flush=True)\n",
        encoding="utf-8",
    )
    (tmp_path / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"demo": {"command": sys.executable, "args": [str(srv_script)]}}}),
        encoding="utf-8",
    )

    configs = load_mcp_configs(tmp_path)
    assert len(configs) == 1 and configs[0].name == "demo"

    mgr = MCPClientManager(tmp_path)
    specs = await mgr.discover_all()
    assert len(specs) == 1
    assert specs[0].qualified_name == "mcp__demo__echo_msg"

    reg = ToolRegistry(tmp_path)
    added = reg.register_mcp_tools(mgr)
    assert added == 1
    res = await reg.execute("mcp__demo__echo_msg", {"msg": "hello"})
    assert res.success is True
    assert "MCP:hello" in res.output


@pytest.mark.asyncio
async def test_agent_parallel_readonly_tools_usage_and_subagent(tmp_path: Path):
    (tmp_path / "a.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("def beta():\n    return 2\n", encoding="utf-8")

    cfg = HarnessConfig(workspace_root=str(tmp_path), enable_mcp=False)
    eng = AgentEngine(cfg)

    class ParallelFakeClient:
        config = ModelProviderConfig(context_window=10000)

        def __init__(self):
            self.step = 0

        async def stream_chat_completion(self, messages, tools=None):
            self.step += 1
            if self.step == 1:
                # Two read-only calls in parallel + usage chunk
                yield {
                    "choices": [{
                        "delta": {
                            "tool_calls": [
                                {"index": 0, "id": "c1", "function": {"name": "read_file", "arguments": '{"path":"a.py"}'}},
                                {"index": 1, "id": "c2", "function": {"name": "read_file", "arguments": '{"path":"b.py"}'}},
                            ]
                        },
                        "finish_reason": "tool_calls",
                    }],
                    "usage": {"prompt_tokens": 500, "completion_tokens": 40, "prompt_tokens_details": {"cached_tokens": 200}},
                }
            elif self.step == 2:
                # Call spawn_subagent
                yield {
                    "choices": [{
                        "delta": {
                            "tool_calls": [
                                {"index": 0, "id": "c3", "function": {"name": "spawn_subagent", "arguments": '{"task":"check a.py","role":"reviewer"}'}},
                            ]
                        },
                        "finish_reason": "tool_calls",
                    }]
                }
            else:
                yield {"choices": [{"delta": {"content": "all verified"}, "finish_reason": "stop"}]}

    events = []

    async def cb(ev):
        events.append(ev)

    convo = await eng.run_turn(
        [{"role": "user", "content": "inspect"}],
        custom_client=ParallelFakeClient(),
        event_callback=cb,
    )
    assert any(e.get("type") == "usage_update" and e.get("prompt_tokens") == 500 and e.get("cached_tokens") == 200 for e in events)
    assert any(e.get("type") == "subagent_start" and e.get("role") == "reviewer" for e in events)
    assert any(e.get("type") == "subagent_end" for e in events)
    assert convo[-1]["content"] == "all verified"


@pytest.mark.asyncio
async def test_browser_tool_emits_browser_state_and_multimodal_screenshot(tmp_path: Path):
    cfg = HarnessConfig(workspace_root=str(tmp_path), enable_mcp=False)
    fake_state = {
        "active": True,
        "url": "http://localhost:3000",
        "title": "TOWIU App",
        "screenshot_b64": "data:image/png;base64,iVBORw0KGgo=",
        "console_logs": [{"level": "log", "text": "mounted"}],
        "network_errors": [],
        "interactive_elements": [{"index": "0", "tag": "button", "selector": "#go", "text": "Go"}],
    }

    class FakeBrowserMgr:
        last_state = fake_state

        async def navigate(self, url: str):
            return fake_state

    eng = AgentEngine(cfg, browser_manager=FakeBrowserMgr())

    class BrowserClient:
        config = ModelProviderConfig()

        def __init__(self):
            self.turn = 0

        async def stream_chat_completion(self, messages, tools=None):
            self.turn += 1
            if self.turn == 1:
                yield {
                    "choices": [{
                        "delta": {"tool_calls": [{"index": 0, "id": "b1", "function": {"name": "browser_navigate", "arguments": '{"url":"http://localhost:3000"}'}}]},
                        "finish_reason": "tool_calls",
                    }]
                }
            else:
                yield {"choices": [{"delta": {"content": "Page rendered cleanly"}, "finish_reason": "stop"}]}

    events = []

    async def cb(ev):
        events.append(ev)

    convo = await eng.run_turn([{"role": "user", "content": "open app"}], custom_client=BrowserClient(), event_callback=cb)
    assert any(e.get("type") == "browser_state" and e["state"]["title"] == "TOWIU App" for e in events)
    assert any(
        m.get("role") == "user" and isinstance(m.get("content"), list)
        and any(p.get("type") == "image_url" for p in m["content"])
        for m in convo
    )


def test_workspace_files_management_and_server_endpoints(tmp_path: Path, monkeypatch):
    import towiu.server as srv

    monkeypatch.setattr(srv.config, "secret_token", "sec-123")
    monkeypatch.setattr(srv.config, "workspace_root", str(tmp_path))
    headers = {"Authorization": "Bearer sec-123"}

    client = TestClient(srv.app)

    # Create file & folder, read raw PNG, rename, search, grep, delete
    assert client.post("/file/create", json={"path": "assets/logo.png", "kind": "file", "content": "x"}, headers=headers).status_code == 200
    (tmp_path / "assets" / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    raw_resp = client.get("/file/raw?path=assets/logo.png", headers=headers)
    assert raw_resp.status_code == 200
    assert raw_resp.headers["content-type"].startswith("image/png")

    assert client.post("/file/create", json={"path": "src/hello.py", "kind": "file", "content": "GREETING = 'pacy'\n"}, headers=headers).status_code == 200
    search_resp = client.get("/files/search?q=hello", headers=headers)
    assert search_resp.status_code == 200 and any(e["path"] == "src/hello.py" for e in search_resp.json()["entries"])

    grep_resp = client.get("/files/grep?q=pacy", headers=headers)
    assert grep_resp.status_code == 200 and any(h["path"] == "src/hello.py" for h in grep_resp.json()["matches"])

    assert client.post("/file/rename", json={"old_path": "src/hello.py", "new_path": "src/world.py"}, headers=headers).status_code == 200
    assert (tmp_path / "src" / "world.py").exists()

    # TurnCheckpointStore + /session/revert
    store = TurnCheckpointStore(tmp_path)
    assert store.capture_turn(3) is True
    (tmp_path / "src" / "world.py").write_text("BROKEN", encoding="utf-8")
    rev = client.post("/session/revert", json={"turn_index": 3}, headers=headers)
    assert rev.status_code == 200
    assert (tmp_path / "src" / "world.py").read_text(encoding="utf-8") == "GREETING = 'pacy'\n"

    assert client.delete("/file?path=src/world.py", headers=headers).status_code == 200
    assert not (tmp_path / "src" / "world.py").exists()

    # MCP servers endpoint
    mcp_resp = client.get("/mcp/servers", headers=headers)
    assert mcp_resp.status_code == 200
    assert "servers" in mcp_resp.json()


@pytest.mark.asyncio
async def test_stream_chat_completion_retries_429_and_parses_reasoning(tmp_path: Path):
    import httpx
    from towiu.agent import _accumulate_stream
    from towiu.client import LLMClient

    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] == 1:
            return httpx.Response(429, headers={"retry-after": "0.01"}, text="rate limited")
        sse = (
            'data: {"choices":[{"delta":{"reasoning_content":"step 1"}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"hello "}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"world"},"finish_reason":"stop"}],"usage":{"prompt_tokens":10,"completion_tokens":2}}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})

    transport = httpx.MockTransport(handler)
    orig_async_client = httpx.AsyncClient

    def client_factory(*args, **kwargs):
        kwargs["transport"] = transport
        return orig_async_client(*args, **kwargs)

    cfg = ModelProviderConfig(base_url="https://mock.local/v1", api_key="k", model_name="m")
    client = LLMClient(cfg, max_retries=2, base_backoff=0.01)

    events = []

    async def cb(ev):
        events.append(ev)

    with patch("towiu.client.httpx.AsyncClient", side_effect=client_factory):
        msg = await _accumulate_stream(client, [{"role": "user", "content": "hi"}], [], cb)

    assert attempts["count"] == 2
    assert msg["content"] == "hello world"
    assert msg["_reasoning"] == "step 1"
    assert any(e.get("type") == "reasoning_delta" and e.get("content") == "step 1" for e in events)
    assert any(e.get("type") == "assistant_delta" for e in events)


@pytest.mark.asyncio
async def test_toml_and_js_diagnostics_and_multitenant_isolation(tmp_path: Path, monkeypatch):
    import towiu.server as srv

    bad_toml = tmp_path / "broken.toml"
    bad_toml.write_text("[section\nkey = 1\n", encoding="utf-8")
    toml_diags = await collect_file_diagnostics(bad_toml, tmp_path)
    assert toml_diags and "TOMLDecodeError" in toml_diags[0]

    ok_toml = tmp_path / "ok.toml"
    ok_toml.write_text('[section]\nkey = 1\n', encoding="utf-8")
    assert await collect_file_diagnostics(ok_toml, tmp_path) == []

    monkeypatch.setattr(srv.config, "multi_tenant_workspaces", True)
    monkeypatch.setattr(srv.config, "workspace_root", str(tmp_path))

    class FakeAuth:
        def __init__(self, uid: str):
            self.mode = "supabase"
            self.user_id = uid

    ws_a = srv._user_base_workspace(FakeAuth("user-alpha"))
    ws_b = srv._user_base_workspace(FakeAuth("user-beta"))
    assert ws_a != ws_b
    assert ws_a.exists() and ws_b.exists()
    assert str(ws_a).startswith(str(tmp_path.resolve()))


def test_ws_annotate_persists_to_session_log(tmp_path: Path, monkeypatch):
    import towiu.server as srv

    monkeypatch.setattr(srv.config, "secret_token", "sec-ann")
    monkeypatch.setattr(srv.config, "workspace_root", str(tmp_path))
    monkeypatch.setattr(srv.config, "multi_tenant_workspaces", False)

    client = TestClient(srv.app)
    sid_resp = client.post("/sessions", json={"title": "Ann Test"}, headers={"Authorization": "Bearer sec-ann"})
    assert sid_resp.status_code == 200
    sid = sid_resp.json()["session_id"]

    with client.websocket_connect("/ws?token=sec-ann") as ws:
        ws.send_json({"action": "switch_session", "session_id": sid})
        switched = ws.receive_json()
        assert switched["type"] == "session_switched"

        ws.send_json({
            "action": "annotate",
            "id": "ann_test_1",
            "target_index": 0,
            "target_kind": "assistant_message",
            "excerpt": "def foo():",
            "note": "Keep signature untouched",
        })
        ev = ws.receive_json()
        assert ev["type"] == "annotation_added"
        assert ev["id"] == "ann_test_1"
        assert ev["note"] == "Keep signature untouched"

        # Switching back replays persisted annotation event from session JSONL log
        ws.send_json({"action": "switch_session", "session_id": sid})
        replayed = ws.receive_json()
        assert any(e.get("type") == "annotation_added" and e.get("id") == "ann_test_1" for e in replayed["events"])

