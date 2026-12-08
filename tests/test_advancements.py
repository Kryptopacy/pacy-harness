"""Unit tests for newly adapted harness advancements:
- Aider-style Tree-Sitter RepoMap generation
- SWE-agent style windowed ACI file viewing (open_file) and code search (search_code)
- Plandex-style selective change rejection (/git/discard-file)
"""

from __future__ import annotations

import subprocess
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

import towiu.server as server_module
from towiu.repomap import RepoMapGenerator
from towiu.tools import ToolRegistry


def test_repomap_generation(tmp_path):
    pkg_dir = tmp_path / "src"
    pkg_dir.mkdir(parents=True)
    sample_file = pkg_dir / "models.py"
    sample_file.write_text(
        "class UserModel:\n"
        "    def __init__(self, name: str):\n"
        "        self.name = name\n"
        "    def get_display_name(self):\n"
        "        return self.name\n\n"
        "def create_default_user():\n"
        "    return UserModel('Admin')\n"
    )

    generator = RepoMapGenerator(tmp_path, max_tokens=500)
    repomap = generator.generate_map()
    assert "src/models.py" in repomap
    assert "class UserModel" in repomap
    assert "def get_display_name" in repomap
    assert "def create_default_user" in repomap


@pytest.mark.asyncio
async def test_aci_windowed_open_file(tmp_path):
    target = tmp_path / "large_file.py"
    lines = [f"line {i+1} = value_{i+1}" for i in range(250)]
    target.write_text("\n".join(lines))

    tools = ToolRegistry(tmp_path)
    tool_func = tools._tools["open_file"]

    # Open line 100 with window 20
    output = await tool_func("large_file.py", line_number=100, window_size=20)
    assert "lines 90-109 of 250" in output
    assert "100 | line 100" in output
    assert "To scroll:" in output


@pytest.mark.asyncio
async def test_search_code_tool(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "auth.py").write_text("def verify_jwt_signature(token):\n    pass\n")

    tools = ToolRegistry(tmp_path)
    tool_func = tools._tools["search_code"]

    result = await tool_func("verify_jwt", path="src")
    assert "src/auth.py" in result
    assert "verify_jwt_signature" in result


def test_discard_file_endpoint(tmp_path, monkeypatch):
    subprocess.run(["git", "init"], cwd=str(tmp_path), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=str(tmp_path), check=True)
    subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=str(tmp_path), check=True)
    f = tmp_path / "file_to_discard.py"
    f.write_text("initial content\n")
    subprocess.run(["git", "add", "."], cwd=str(tmp_path), check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(tmp_path), check=True)

    # Modify file
    f.write_text("modified content\n")
    assert "modified" in f.read_text()

    cfg = server_module.config.model_copy(deep=True, update={
        "workspace_root": str(tmp_path),
        "secret_token": "",
    })
    monkeypatch.setattr(server_module, "config", cfg)
    client = TestClient(server_module.app)

    resp = client.post("/git/discard-file", json={"path": "file_to_discard.py"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "discarded"
    assert "initial content" in f.read_text()
