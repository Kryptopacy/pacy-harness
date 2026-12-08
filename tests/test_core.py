"""Tests for Pacy Harness core modules."""

import pytest
from pathlib import Path
from towiu.config import HarnessConfig
from towiu.tools import ToolRegistry

@pytest.mark.asyncio
async def test_tool_registry():
    registry = ToolRegistry(Path("."))
    tools = registry.get_openai_tools()
    assert len(tools) >= 6
    names = [t["function"]["name"] for t in tools]
    assert "run_terminal_command" in names
    assert "read_file" in names
    assert "write_file" in names
    assert "patch_file_content" in names

@pytest.mark.asyncio
async def test_config_defaults():
    cfg = HarnessConfig()
    assert cfg.port == 8765
    assert cfg.default_model.context_window == 65536
