"""Tests for TOWIU Tier 2 (Scratchpad) and Tier 4 (Project Rules) memory subsystems."""

import asyncio
import pytest
from pathlib import Path
from towiu.config import HarnessConfig
from towiu.tools import ToolRegistry
from towiu.agent import AgentEngine

@pytest.mark.asyncio
async def test_update_scratchpad_tool(tmp_path: Path):
    reg = ToolRegistry(tmp_path)
    
    # 1. Initially empty
    read_res = await reg.execute("update_scratchpad", {"action": "read"})
    assert read_res.success is True
    assert "empty" in read_res.output.lower()

    # 2. Write new notes
    write_res = await reg.execute("update_scratchpad", {
        "action": "write",
        "content": "## Goal: Refactor Auth\n- [ ] Step 1\n- [ ] Step 2"
    })
    assert write_res.success is True
    
    # Verify file on disk
    sp_file = tmp_path / ".towiu" / "scratchpad.md"
    assert sp_file.exists()
    assert "Goal: Refactor Auth" in sp_file.read_text()

    # 3. Append notes
    append_res = await reg.execute("update_scratchpad", {
        "action": "append",
        "content": "- [x] Step 1 finished"
    })
    assert append_res.success is True
    assert "Step 1 finished" in sp_file.read_text()

@pytest.mark.asyncio
async def test_agent_injects_project_rules_and_scratchpad(tmp_path: Path):
    # Create TOWIU.md project rules
    rules_file = tmp_path / "TOWIU.md"
    rules_file.write_text("ALWAYS use snake_case for python variables.\nNEVER commit secrets.")
    
    # Create scratchpad
    sp_dir = tmp_path / ".towiu"
    sp_dir.mkdir(parents=True, exist_ok=True)
    sp_file = sp_dir / "scratchpad.md"
    sp_file.write_text("Current Hypothesis: Null pointer in auth header parser.")

    cfg = HarnessConfig(workspace_root=str(tmp_path))
    engine = AgentEngine(cfg)

    # The composed system prompt must actually carry both tiers.
    prompt = engine._build_system_prompt()
    assert "ALWAYS use snake_case for python variables." in prompt
    assert "NEVER commit secrets." in prompt
    assert "Null pointer in auth header parser." in prompt
    assert "[PROJECT SPECIFIC RULES" in prompt
    assert "[ACTIVE TASK SCRATCHPAD" in prompt


def test_rules_injection_survives_caller_supplied_system_prompt(tmp_path: Path):
    """A caller-provided system prompt replaces the base prompt but must not
    silently drop project rules or the scratchpad."""
    (tmp_path / "TOWIU.md").write_text("ALWAYS prefer pathlib over os.path.")
    sp_dir = tmp_path / ".towiu"
    sp_dir.mkdir(parents=True, exist_ok=True)
    (sp_dir / "scratchpad.md").write_text("Current Hypothesis: cache key collision.")

    cfg = HarnessConfig(workspace_root=str(tmp_path))
    engine = AgentEngine(cfg)

    captured = {}

    class FakeClient:
        config = cfg.default_model
        async def stream_chat_completion(self, messages, tools=None):
            captured["system"] = messages[0]["content"]
            yield {"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}

    asyncio.run(engine.run_turn(
        [{"role": "system", "content": "CUSTOM PROMPT"}, {"role": "user", "content": "go"}],
        max_iterations=1,
        custom_client=FakeClient(),
    ))

    assert captured["system"].startswith("CUSTOM PROMPT")
    assert "ALWAYS prefer pathlib over os.path." in captured["system"]
    assert "cache key collision" in captured["system"]


def test_corrupt_rules_file_does_not_block_turn(tmp_path: Path):
    (tmp_path / "TOWIU.md").write_bytes(b"\xff\xfe\x00broken")
    cfg = HarnessConfig(workspace_root=str(tmp_path))
    engine = AgentEngine(cfg)
    prompt = engine._build_system_prompt()
    assert prompt.startswith("You are TOWIU")
