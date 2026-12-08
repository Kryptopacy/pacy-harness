"""Unit tests for 2026-grade AST patching, Reproduction, and SWE-bench harness."""

import pytest
from pathlib import Path
from towiu.ast_editor import ASTCodeEditor
from towiu.repro import ReproductionEngine
from towiu.tools import ToolRegistry

@pytest.mark.asyncio
async def test_fuzzy_ast_replacement(tmp_path: Path):
    sample_file = tmp_path / "sample.py"
    sample_file.write_text("""def compute(x):\n    # initial logic\n    val = x * 2\n    return val\n""")
    
    # Target with slightly shifted indentation or comments
    old_block = "val = x * 2\n    return val"
    new_block = "val = x * 4\n    return val + 1"
    
    res = ASTCodeEditor.replace_block_fuzzy(sample_file, old_block, new_block)
    assert res.success is True
    assert "val = x * 4" in sample_file.read_text()

@pytest.mark.asyncio
async def test_reproduction_engine(tmp_path: Path):
    engine = ReproductionEngine(tmp_path)
    script_path = await engine.register_repro_script(
        "test_fail.py",
        "import sys\n# Fails as expected to reproduce bug\nsys.exit(1)\n"
    )
    assert script_path.exists()
    status = await engine.execute_repro_script("test_fail.py")
    assert status.baseline_failed is True
    assert status.current_passed is False

@pytest.mark.asyncio
async def test_tool_registry_ast_tools(tmp_path: Path):
    reg = ToolRegistry(tmp_path)
    tools = reg.get_openai_tools()
    names = [t["function"]["name"] for t in tools]
    assert "apply_unified_diff" in names
    assert "patch_file_content" in names
