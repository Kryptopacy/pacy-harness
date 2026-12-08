"""BYOS (Bring Your Own Subscription) CLI Agent Adapters.

Wraps terminal-based coding agents (Claude Code, Codex, GitHub Copilot CLI)
within TOWIU, streaming their executions into the TOWIU UI, tracking their
modified files in the EvidenceGraph, and subjecting them to reproduction gates.
"""

from __future__ import annotations

import asyncio
import os
import shutil
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Dict, List, Optional


class BYOSAdapter:
    """Discovers and runs external CLI coding agents inside TOWIU."""

    SUPPORTED_AGENTS = {
        "claude": {"binary": "claude", "name": "Claude Code (Anthropic)"},
        "codex": {"binary": "codex", "name": "OpenAI Codex CLI"},
        "opencode": {"binary": "opencode", "name": "OpenCode Interpreter"},
    }

    @classmethod
    def discover_installed_agents(cls) -> List[Dict[str, Any]]:
        """Returns list of CLI agents currently found on PATH."""
        installed = []
        for agent_id, meta in cls.SUPPORTED_AGENTS.items():
            path = shutil.which(meta["binary"])
            if path:
                installed.append({
                    "id": agent_id,
                    "name": meta["name"],
                    "binary": path,
                    "available": True,
                })
        return installed

    @classmethod
    async def run_cli_agent(
        cls,
        agent_id: str,
        prompt: str,
        workspace_root: Path,
        event_callback: Optional[Callable[[Dict[str, Any]], Any]] = None,
    ) -> Dict[str, Any]:
        """Runs the external CLI agent in the workspace, streaming outputs."""
        meta = cls.SUPPORTED_AGENTS.get(agent_id)
        if not meta:
            raise ValueError(f"Unsupported BYOS agent: {agent_id}")

        bin_path = shutil.which(meta["binary"])
        if not bin_path:
            raise FileNotFoundError(f"{meta['name']} CLI binary '{meta['binary']}' not found on PATH.")

        # Launch process in workspace
        proc = await asyncio.create_subprocess_exec(
            bin_path,
            "--print" if agent_id == "claude" else "-p",
            prompt,
            cwd=str(workspace_root),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )

        full_output: List[str] = []
        assert proc.stdout is not None
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="replace")
            full_output.append(text)
            if event_callback:
                res = event_callback({
                    "type": "assistant_delta",
                    "content": text,
                    "source": agent_id,
                })
                if asyncio.iscoroutine(res):
                    await res

        exit_code = await proc.wait()
        return {
            "agent_id": agent_id,
            "exit_code": exit_code,
            "output": "".join(full_output),
            "success": exit_code == 0,
        }
