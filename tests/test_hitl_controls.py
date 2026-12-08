"""Unit tests for TOWIU Human-In-The-Loop controls:
- Mid-Run Steering
- Asynchronous Follow-Up Queue
- Git Unified Diff Endpoint
- One-Click GitHub PR Creation
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

import towiu.server as server_module


@pytest.fixture
def test_repo(tmp_path):
    subprocess.run(["git", "init"], cwd=str(tmp_path), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=str(tmp_path), check=True)
    subprocess.run(["git", "config", "user.email", "test@pacy.ai"], cwd=str(tmp_path), check=True)
    (tmp_path / "app.py").write_text("print('version 1')\n")
    subprocess.run(["git", "add", "."], cwd=str(tmp_path), check=True)
    subprocess.run(["git", "commit", "-m", "initial commit"], cwd=str(tmp_path), check=True)
    return tmp_path


def test_git_diff_endpoint(test_repo, monkeypatch):
    # Modify a file to create an uncommitted diff
    (test_repo / "app.py").write_text("print('version 2 - modified')\n")
    (test_repo / "new_file.txt").write_text("hello new file\n")

    cfg = server_module.config.model_copy(deep=True, update={
        "workspace_root": str(test_repo),
        "secret_token": "",
    })
    monkeypatch.setattr(server_module, "config", cfg)

    client = TestClient(server_module.app)
    resp = client.get("/git/diff")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert "version 2 - modified" in data["diff"]
    assert len(data["files"]) >= 1
    paths = [f["path"] for f in data["files"]]
    assert any("app.py" in p for p in paths)


def test_git_create_pr_draft(test_repo, monkeypatch):
    cfg = server_module.config.model_copy(deep=True, update={
        "workspace_root": str(test_repo),
        "secret_token": "",
    })
    monkeypatch.setattr(server_module, "config", cfg)

    client = TestClient(server_module.app)
    resp = client.post("/git/create-pr", json={
        "title": "Autonomous Fix #42",
        "body": "Fixes memory leak in reproduction loop",
        "branch": "feature/fix-memory",
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] in ("created", "draft")
    assert data["title"] == "Autonomous Fix #42"


def test_ws_steer_queued(tmp_path, monkeypatch):
    cfg = server_module.config.model_copy(deep=True, update={
        "workspace_root": str(tmp_path),
        "secret_token": "",
    })
    monkeypatch.setattr(server_module, "config", cfg)

    client = TestClient(server_module.app)
    with client.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({
            "action": "steer",
            "content": "Focus only on tests/test_core.py, skip benchmarks",
        }))
        msg = json.loads(ws.receive_text())
        assert msg["type"] == "steer_queued"
        assert msg["content"] == "Focus only on tests/test_core.py, skip benchmarks"
