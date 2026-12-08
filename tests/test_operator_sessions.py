"""Unit tests for TOWIU operator controls:
- Session listing and time-travel forking
- BYOS CLI agent discovery
- Tunnel instructions and check
- Outbound Webhook notification dispatch
"""

from __future__ import annotations

import json
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

import towiu.server as server_module
from towiu.sessions import SessionLog, list_sessions, fork_session
from towiu.byos import BYOSAdapter
from towiu.notifications import dispatch_webhook
from towiu.tunnel import get_tunnel_instructions


def test_session_listing_and_forking(tmp_path):
    s_root = tmp_path / ".sessions"
    s_root.mkdir(parents=True)

    # Create dummy session
    s_dir = s_root / "session_alpha"
    log = SessionLog(s_dir)
    log.append({"type": "user_prompt", "content": "Initial task prompt"})
    log.append({"type": "assistant_message", "content": "I am working on it"})
    log.append({"type": "complete"})

    sessions = list_sessions(tmp_path)
    assert len(sessions) == 1
    assert sessions[0]["session_id"] == "session_alpha"
    assert sessions[0]["status"] == "completed"
    assert "Initial task" in sessions[0]["title"]

    # Test time-travel fork
    child_id, child_log = fork_session(tmp_path, "session_alpha", event_index=1, new_prompt="Forked prompt")
    assert "session_alpha_fork_" in child_id
    child_events = child_log.load()
    assert len(child_events) >= 2
    assert any(e.get("content") == "Forked prompt" for e in child_events)


def test_server_sessions_and_fork_endpoints(tmp_path, monkeypatch):
    cfg = server_module.config.model_copy(deep=True, update={
        "workspace_root": str(tmp_path),
        "secret_token": "",
    })
    monkeypatch.setattr(server_module, "config", cfg)
    client = TestClient(server_module.app)

    # List sessions initially
    resp = client.get("/sessions")
    assert resp.status_code == 200
    assert "sessions" in resp.json()

    # Create session
    resp = client.post("/sessions", json={"title": "Test Run", "worktree": False})
    assert resp.status_code == 200
    sid = resp.json()["session_id"]
    assert sid

    # Fork session
    resp = client.post("/session/fork", json={"session_id": sid, "new_prompt": "Branch off"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "forked"
    assert data["parent_session_id"] == sid


def test_byos_agents_discovery():
    agents = BYOSAdapter.discover_installed_agents()
    assert isinstance(agents, list)


def test_tunnel_instructions():
    instr = get_tunnel_instructions()
    assert "Cloudflare" in instr or "tailscale" in instr


@pytest.mark.asyncio
async def test_webhook_dispatch_skipped_when_empty():
    cfg = server_module.config.model_copy(deep=True, update={"webhook_url": ""})
    success = await dispatch_webhook(cfg, {"type": "complete", "session_id": "test"})
    assert success is False


def test_session_worktree_workspace_swapping(tmp_path, monkeypatch):
    global_ws = tmp_path / "global_ws"
    global_ws.mkdir()
    (global_ws / "global_file.txt").write_text("global content", encoding="utf-8")

    isolated_wt = tmp_path / "isolated_wt"
    isolated_wt.mkdir()
    (isolated_wt / "isolated_file.txt").write_text("isolated content", encoding="utf-8")

    cfg = server_module.config.model_copy(deep=True, update={
        "workspace_root": str(global_ws),
        "secret_token": "",
    })
    monkeypatch.setattr(server_module, "config", cfg)
    client = TestClient(server_module.app)

    # Create session with metadata pointing to isolated worktree
    sid = "wt_session_01"
    s_dir = global_ws / ".sessions" / sid
    log = SessionLog(s_dir)
    log.save_meta({
        "session_id": sid,
        "worktree_path": str(isolated_wt),
        "branch": "session/wt-01",
    })

    # Verify get_session_workspace resolves to isolated worktree
    resolved = server_module.get_session_workspace(sid)
    assert resolved == isolated_wt

    # Test /files with session_id
    resp = client.get(f"/files?session_id={sid}")
    assert resp.status_code == 200
    entries = resp.json()["entries"]
    file_names = [e["name"] for e in entries]
    assert "isolated_file.txt" in file_names
    assert "global_file.txt" not in file_names

    # Test /file read with session_id
    resp = client.get(f"/file?path=isolated_file.txt&session_id={sid}")
    assert resp.status_code == 200
    assert resp.json()["content"] == "isolated content"

    # Default without session_id still roots at global_ws
    default_ws = server_module.get_session_workspace(None)
    assert default_ws == global_ws
    resp_global = client.get("/files")
    assert resp_global.status_code == 200
    global_names = [e["name"] for e in resp_global.json()["entries"]]
    assert "global_file.txt" in global_names

