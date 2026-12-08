"""Formal 2026 Agent Harness Conformance & Resilience Evaluation Suite.

Evaluates the HARNESS ENGINE itself:
1. Workspace Path-Traversal Jailbreak Resistance
2. Subprocess Timeout, Zombie-Killing & Non-Blocking Async Execution
3. Stdio Buffer Flood & Context Compaction Under Load
4. Malformed Tool Argument Error Recovery
5. AST Unified Diff Application & Reversibility
6. Clean SWE-bench Patch Conformance (git apply --check)
"""

import asyncio
import os
import sys
import tempfile
from pathlib import Path
import pytest
from towiu.config import HarnessConfig
from towiu.tools import ToolRegistry
from towiu.ast_editor import ASTCodeEditor
from towiu.memory import ContextCompactor


@pytest.mark.asyncio
async def test_harness_path_traversal_jailbreak(tmp_path: Path):
    """HARNESS SECURITY: Verify tools cannot escape workspace boundaries."""
    registry = ToolRegistry(tmp_path)
    
    # Attempt to read outside workspace
    escape_path = "../../Windows/System32/drivers/etc/hosts" if sys.platform == "win32" else "../../../../etc/passwd"
    res = await registry.execute("read_file", {"path": escape_path})
    
    # Must explicitly reject with Security Violation
    assert "Security Violation" in res.output or res.success is False
    
    # Direct _resolve_path call must raise PermissionError
    with pytest.raises(PermissionError):
        registry._resolve_path(escape_path)


@pytest.mark.asyncio
async def test_harness_zombie_process_termination(tmp_path: Path):
    """HARNESS RELIABILITY: Verify sub-processes that hang are killed without blocking async loop."""
    registry = ToolRegistry(tmp_path)
    
    # Run an intentional infinite loop with a tight 2-second timeout
    hang_script = "import time; time.sleep(100)"
    script_path = tmp_path / "hang.py"
    script_path.write_text(hang_script)
    
    cmd = f'"{sys.executable}" "{script_path}"'
    start = asyncio.get_event_loop().time()
    res = await registry.execute("run_terminal_command", {"command": cmd, "timeout_seconds": 2})
    elapsed = asyncio.get_event_loop().time() - start
    
    # Must exit within ~2 to ~3 seconds, not 100 seconds
    assert elapsed < 5.0, f"Harness failed to kill hanging sub-process! Elapsed: {elapsed}s"
    assert "timed out" in res.output or res.success is False


@pytest.mark.asyncio
async def test_harness_stdio_buffer_flood(tmp_path: Path):
    """HARNESS RESILIENCE: Massive stdout spam must be handled without memory blowup."""
    registry = ToolRegistry(tmp_path)
    compactor = ContextCompactor(max_tool_output_chars=3000)
    
    # Script that outputs 10,000 lines of spam
    flood_script = "for i in range(10000): print(f'SPAM_LINE_{i}_DATA_BURST')"
    script_path = tmp_path / "flood.py"
    script_path.write_text(flood_script)
    
    cmd = f'"{sys.executable}" "{script_path}"'
    res = await registry.execute("run_terminal_command", {"command": cmd})
    assert res.success is True
    assert len(res.output) > 50000, "Script should have generated large output"
    
    # Test that the compactor prunes it gracefully
    pruned = compactor.prune_tool_output("run_terminal_command", res.output)
    assert len(pruned) < 4500, f"Pruned output exceeded threshold: {len(pruned)}"
    assert "pruned by Pacy Context Compactor" in pruned


@pytest.mark.asyncio
async def test_harness_malformed_arguments_recovery(tmp_path: Path):
    """HARNESS PROTOCOL: Missing or wrongly-typed arguments must not raise unhandled exceptions."""
    registry = ToolRegistry(tmp_path)
    
    # Call write_file without required content
    res = await registry.execute("write_file", {"path": "test.txt"})
    assert res.success is False
    assert res.error is not None
    assert "missing" in res.error.lower() or "required" in res.error.lower() or "argument" in res.error.lower()


@pytest.mark.asyncio
async def test_harness_fuzzy_ast_indentation_drift(tmp_path: Path):
    """HARNESS ACCURACY: AST editor must handle Windows vs Linux newlines and minor indentation drift."""
    test_file = tmp_path / "module.py"
    # Mixed CRLF and tabs/spaces
    test_file.write_bytes(b"class Service:\r\n    def process(self, x):\r\n        return x * 10\r\n")
    
    target_block = "def process(self, x):\n        return x * 10"
    replacement_block = "def process(self, x):\n        # validated\n        return x * 20"
    
    res = ASTCodeEditor.replace_block_fuzzy(test_file, target_block, replacement_block)
    assert res.success is True
    updated_content = test_file.read_text(encoding="utf-8")
    assert "return x * 20" in updated_content


@pytest.mark.asyncio
async def test_harness_clean_git_patch_conformance(tmp_path: Path):
    """HARNESS SWE-BENCH PROTOCOL: Generated diffs must be valid for `git apply --check`."""
    import subprocess
    
    # Initialize a git repo in tmp_path
    subprocess.run(["git", "init"], cwd=str(tmp_path), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "eval@pacylabs.xyz"], cwd=str(tmp_path), check=True)
    subprocess.run(["git", "config", "user.name", "Pacy Eval"], cwd=str(tmp_path), check=True)
    
    file_to_track = tmp_path / "core.py"
    file_to_track.write_text("def base_feature():\n    return False\n")
    
    subprocess.run(["git", "add", "core.py"], cwd=str(tmp_path), check=True)
    subprocess.run(["git", "commit", "-m", "Initial commit"], cwd=str(tmp_path), check=True)
    
    # Harness performs edit
    ASTCodeEditor.replace_block_fuzzy(file_to_track, "return False", "return True")
    
    # Extract diff
    diff_proc = subprocess.run(["git", "diff"], cwd=str(tmp_path), capture_output=True, text=True, check=True)
    patch = diff_proc.stdout
    assert len(patch.strip()) > 0, "No patch generated by harness"
    
    # Verify git apply can apply this patch cleanly
    patch_file = tmp_path / "test.patch"
    patch_file.write_text(patch)
    
    # Revert repo and test git apply
    subprocess.run(["git", "checkout", "."], cwd=str(tmp_path), check=True)
    apply_check = subprocess.run(["git", "apply", "--check", str(patch_file)], cwd=str(tmp_path), capture_output=True, text=True)
    assert apply_check.returncode == 0, f"Git apply failed: {apply_check.stderr}"
