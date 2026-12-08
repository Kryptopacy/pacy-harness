"""Tests for the IDE file service and the web terminal endpoint."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import towiu.server as server_module
from towiu.files import WorkspaceFiles, resolve_in_workspace


class TestWorkspaceFiles:
    def test_traversal_blocked(self, tmp_path):
        files = WorkspaceFiles(tmp_path)
        with pytest.raises(PermissionError):
            files.read("../outside.txt")
        with pytest.raises(PermissionError):
            files.write("../outside.txt", "nope")
        with pytest.raises(PermissionError):
            resolve_in_workspace(tmp_path, "C:/Windows/system32/config")

    def test_read_write_roundtrip(self, tmp_path):
        files = WorkspaceFiles(tmp_path)
        result = files.write("src/main.py", "print('hi')\n")
        assert result["size"] > 0
        data = files.read("src/main.py")
        assert data["content"] == "print('hi')\n"

    def test_list_ignores_noise_dirs(self, tmp_path):
        (tmp_path / "node_modules").mkdir()
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "a.py").write_text("x")
        files = WorkspaceFiles(tmp_path)
        names = [e["name"] for e in files.list_tree(".")]
        assert "src" in names and "node_modules" not in names

    def test_binary_and_oversize_rejected(self, tmp_path):
        files = WorkspaceFiles(tmp_path)
        (tmp_path / "blob.bin").write_bytes(b"\x00\x01\x02" * 10)
        with pytest.raises(ValueError):
            files.read("blob.bin")


class TestFileEndpoints:
    @pytest.fixture
    def client(self, tmp_path, monkeypatch):
        cfg = server_module.config.model_copy(deep=True, update={
            "workspace_root": str(tmp_path),
            "secret_token": "",
        })
        monkeypatch.setattr(server_module, "config", cfg)
        return TestClient(server_module.app)

    def test_list_read_write(self, client, tmp_path):
        resp = client.put("/file", json={"path": "hello.txt", "content": "world"})
        assert resp.status_code == 200
        resp = client.get("/file", params={"path": "hello.txt"})
        assert resp.status_code == 200
        assert resp.json()["content"] == "world"
        resp = client.get("/files")
        assert resp.status_code == 200
        assert any(e["name"] == "hello.txt" for e in resp.json()["entries"])

    def test_endpoint_traversal_rejected(self, client):
        resp = client.get("/file", params={"path": "../../../etc/passwd"})
        assert resp.status_code == 400


class TestTerminal:
    @pytest.fixture
    def client(self, tmp_path, monkeypatch):
        cfg = server_module.config.model_copy(deep=True, update={
            "workspace_root": str(tmp_path),
            "secret_token": "",
        })
        monkeypatch.setattr(server_module, "config", cfg)
        return TestClient(server_module.app)

    def test_echo_session(self, client, tmp_path):
        with client.websocket_connect("/ws/terminal") as ws:
            ws.send_text(json.dumps({"type": "input", "data": "echo pacy_terminal_ok\r\n"}))
            got = ""
            for _ in range(20):
                msg = json.loads(ws.receive_text())
                if msg["type"] == "output":
                    got += msg["data"]
                    if "pacy_terminal_ok" in got:
                        break
            assert "pacy_terminal_ok" in got

    def test_token_auth_rejected(self, monkeypatch, tmp_path):
        cfg = server_module.config.model_copy(deep=True, update={
            "workspace_root": str(tmp_path),
            "secret_token": "correct-token",
        })
        monkeypatch.setattr(server_module, "config", cfg)
        client = TestClient(server_module.app)
        # Wrong token must not yield a working shell
        with pytest.raises(Exception):
            with client.websocket_connect("/ws/terminal?token=wrong") as ws:
                ws.receive_text()
