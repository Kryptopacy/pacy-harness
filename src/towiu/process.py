"""Production-Hardened Process Tree Execution Engine."""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import Dict, Optional, Sequence, Tuple


class HardenedProcessRunner:
    """Executes commands with full process-tree termination to prevent zombie/orphan processes."""

    @staticmethod
    async def _terminate_tree(proc: asyncio.subprocess.Process) -> None:
        """Kill the entire process tree (never the harness itself) and reap the child."""
        if proc.returncode is not None:
            return
        is_win = sys.platform == "win32"
        try:
            if is_win:
                killer = await asyncio.create_subprocess_exec(
                    "taskkill", "/F", "/T", "/PID", str(proc.pid),
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await asyncio.wait_for(killer.wait(), timeout=5)
            else:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except Exception:
            pass

        try:
            if proc.returncode is None:
                proc.kill()
        except Exception:
            pass

        try:
            await asyncio.wait_for(proc.wait(), timeout=5)
        except Exception:
            pass

    @staticmethod
    async def _communicate_with_cleanup(
        proc: asyncio.subprocess.Process,
        timeout_seconds: int,
    ) -> Tuple[int, str, str]:
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_seconds)
            return (
                proc.returncode if proc.returncode is not None else 0,
                stdout.decode("utf-8", errors="replace"),
                stderr.decode("utf-8", errors="replace"),
            )
        except asyncio.TimeoutError:
            await HardenedProcessRunner._terminate_tree(proc)
            return (-1, "", f"[Error: Process tree (PID {proc.pid}) timed out after {timeout_seconds}s and was terminated]")
        except asyncio.CancelledError:
            await HardenedProcessRunner._terminate_tree(proc)
            raise

    @staticmethod
    async def run(
        command: str,
        cwd: Path,
        timeout_seconds: int = 120,
        env: Optional[Dict[str, str]] = None,
    ) -> Tuple[int, str, str]:
        """Runs a shell command and kills the entire process tree on timeout or cancellation."""
        is_win = sys.platform == "win32"
        kwargs: Dict[str, object] = {
            "cwd": str(cwd),
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.PIPE,
        }
        if env is not None:
            kwargs["env"] = env
        if is_win:
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            # Isolate child into its own session/process group so killpg never hits the harness.
            kwargs["start_new_session"] = True

        proc = await asyncio.create_subprocess_shell(command, **kwargs)
        return await HardenedProcessRunner._communicate_with_cleanup(proc, timeout_seconds)

    @staticmethod
    async def run_argv(
        argv: Sequence[str],
        cwd: Path,
        timeout_seconds: int = 120,
        env: Optional[Dict[str, str]] = None,
    ) -> Tuple[int, str, str]:
        """Runs an argv list without a shell (immune to shell injection & Windows quote bugs)."""
        if not argv:
            return (-1, "", "[Error: Empty command argv]")
        is_win = sys.platform == "win32"
        kwargs: Dict[str, object] = {
            "cwd": str(cwd),
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.PIPE,
        }
        if env is not None:
            kwargs["env"] = env
        if is_win:
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True

        try:
            proc = await asyncio.create_subprocess_exec(*argv, **kwargs)
        except FileNotFoundError as e:
            return (127, "", f"{argv[0]}: command not found ({e})")
        return await HardenedProcessRunner._communicate_with_cleanup(proc, timeout_seconds)
