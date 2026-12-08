"""Tests for DeepSeek-style Granular Access Policy & Tool Permission Gating."""

import pytest
from pathlib import Path
from towiu.permissions import AccessPolicy, AccessScope
from towiu.tools import ToolRegistry

@pytest.mark.asyncio
async def test_read_only_policy_blocks_terminal_and_writes(tmp_path: Path):
    policy = AccessPolicy.read_only()
    registry = ToolRegistry(tmp_path, policy=policy)
    
    # 1. Schemas exposed to the LLM must only include read tools
    tools = registry.get_openai_tools()
    tool_names = [t["function"]["name"] for t in tools]
    assert "read_file" in tool_names
    assert "run_terminal_command" not in tool_names
    assert "write_file" not in tool_names

    # 2. Execution must be hard-blocked even if the model hallucinates the tool call
    res = await registry.execute("run_terminal_command", {"command": "echo test"})
    assert res.success is False
    assert "Permission Denied" in res.error

@pytest.mark.asyncio
async def test_safe_coding_policy_permits_file_edits_without_shell(tmp_path: Path):
    policy = AccessPolicy.safe_coding()
    registry = ToolRegistry(tmp_path, policy=policy)
    
    tools = registry.get_openai_tools()
    tool_names = [t["function"]["name"] for t in tools]
    assert "read_file" in tool_names
    assert "write_file" in tool_names
    assert "run_terminal_command" not in tool_names
