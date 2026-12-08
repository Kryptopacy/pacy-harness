"""SWE-bench and Code Benchmark Evaluation Adapters for Pacy Harness."""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional
from pydantic import BaseModel
from towiu.agent import AgentEngine
from towiu.config import HarnessConfig


class BenchmarkTask(BaseModel):
    instance_id: str
    problem_statement: str
    repo: str
    base_commit: str
    hints_text: Optional[str] = None
    test_patch: Optional[str] = None


class BenchmarkResult(BaseModel):
    instance_id: str
    patch_generated: str
    iterations_used: int
    success: bool
    evaluation_logs: str


class BenchmarkRunner:
    """Orchestrates benchmark runs (SWE-bench / HumanEval) against the agent."""

    def __init__(self, config: HarnessConfig):
        self.config = config
        self.agent = AgentEngine(config)

    async def solve_swebench_instance(self, task: BenchmarkTask) -> BenchmarkResult:
        """Runs the agent on a SWE-bench issue and extracts the git diff patch."""
        workspace = Path(self.config.workspace_root)
        
        # Formulate task prompt for the agent
        prompt = f"""You are solving SWE-bench issue `{task.instance_id}` on repository `{task.repo}`.

Problem Statement:
{task.problem_statement}

Instructions:
1. Explore the codebase using tools (`read_file`, `list_directory`).
2. Implement the exact fix needed to resolve this issue.
3. Test your changes if possible using `run_terminal_command`.
4. When finished, do not commit. The harness will automatically generate a git diff patch of your changes.
"""
        messages = [{"role": "user", "content": prompt}]
        convo = await self.agent.run_turn(messages, max_iterations=20)

        # Extract git diff
        diff_proc = await asyncio.create_subprocess_shell(
            "git diff",
            cwd=str(workspace),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await diff_proc.communicate()
        patch = stdout.decode("utf-8", errors="replace")

        return BenchmarkResult(
            instance_id=task.instance_id,
            patch_generated=patch,
            iterations_used=len([m for m in convo if m.get("role") == "assistant"]),
            success=bool(patch.strip()),
            evaluation_logs=f"Patch length: {len(patch)} chars",
        )
