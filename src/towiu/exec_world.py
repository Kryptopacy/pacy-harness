"""Pluggable execution worlds — where shell commands actually run.

A world is the seam between the tool layer and the execution environment:
`local` (host processes via HardenedProcessRunner), `docker` (ephemeral
container with the workspace mounted), or `remote` (SSH host / cloud GPU
node). All worlds share one interface so sandboxing strategy is a config
choice, not a code change.
"""

from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path
from typing import List, Optional, Protocol, Tuple

from towiu.config import HarnessConfig
from towiu.process import HardenedProcessRunner


class ExecutionWorld(Protocol):
    name: str

    async def run(self, command: str, cwd: Path, timeout_seconds: int) -> Tuple[int, str, str]:
        """Run a shell command; return (exit_code, stdout, stderr)."""


class LocalWorld:
    """Direct host execution with process-tree kill on timeout."""

    name = "local"

    async def run(self, command: str, cwd: Path, timeout_seconds: int) -> Tuple[int, str, str]:
        return await HardenedProcessRunner.run(command, cwd, timeout_seconds=timeout_seconds)


class DockerWorld:
    """Runs each command inside an ephemeral container with the workspace bind-mounted.

    The container is created per invocation (--rm) with no network by default,
    dropped Linux capabilities, no-new-privileges, and a PID limit. Invoked via
    argv (no host shell) so Windows and POSIX paths work identically.
    """

    name = "docker"

    def __init__(self, image: str = "python:3.12-slim", network: bool = False):
        self.image = image
        self.network = network

    async def run(self, command: str, cwd: Path, timeout_seconds: int) -> Tuple[int, str, str]:
        argv: List[str] = [
            "docker", "run", "--rm",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--pids-limit=256",
            "-v", f"{Path(cwd).resolve()}:/workspace",
            "-w", "/workspace",
        ]
        if not self.network:
            argv.extend(["--network", "none"])
        if sys.platform != "win32" and hasattr(os, "getuid") and hasattr(os, "getgid"):
            argv.extend(["--user", f"{os.getuid()}:{os.getgid()}"])
        argv.extend([self.image, "bash", "-lc", command])

        ret, out, err = await HardenedProcessRunner.run_argv(argv, cwd, timeout_seconds=timeout_seconds)
        if ret == 127 or "command not found" in err.lower():
            return ret, out, "[DockerWorld] docker CLI unavailable: " + err
        return ret, out, err


class PersistentDockerWorld:
    """Reuses a single hardened Docker container across commands in a session via `docker exec`."""

    name = "docker_persistent"

    def __init__(self, image: str = "python:3.12-slim", network: bool = False, container_name: Optional[str] = None):
        import uuid
        self.image = image
        self.network = network
        self.container_name = container_name or f"towiu_sandbox_{uuid.uuid4().hex[:10]}"
        self._started_cwd: Optional[Path] = None

    async def _ensure_container(self, cwd: Path) -> Tuple[int, str]:
        resolved = Path(cwd).resolve()
        if self._started_cwd == resolved:
            return 0, ""
        if self._started_cwd is not None:
            await self.close()
        argv: List[str] = [
            "docker", "run", "-d", "--rm",
            "--name", self.container_name,
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--pids-limit=256",
            "-v", f"{resolved}:/workspace",
            "-w", "/workspace",
        ]
        if not self.network:
            argv.extend(["--network", "none"])
        if sys.platform != "win32" and hasattr(os, "getuid") and hasattr(os, "getgid"):
            argv.extend(["--user", f"{os.getuid()}:{os.getgid()}"])
        argv.extend([self.image, "sleep", "infinity"])
        ret, _, err = await HardenedProcessRunner.run_argv(argv, resolved, timeout_seconds=30)
        if ret == 0:
            self._started_cwd = resolved
        return ret, err

    async def run(self, command: str, cwd: Path, timeout_seconds: int) -> Tuple[int, str, str]:
        ret, err = await self._ensure_container(cwd)
        if ret != 0:
            return ret, "", f"[PersistentDockerWorld] failed to start container: {err}"
        argv = ["docker", "exec", "-w", "/workspace", self.container_name, "bash", "-lc", command]
        return await HardenedProcessRunner.run_argv(argv, cwd, timeout_seconds=timeout_seconds)

    async def close(self) -> None:
        if self._started_cwd is not None:
            await HardenedProcessRunner.run_argv(
                ["docker", "rm", "-f", self.container_name],
                self._started_cwd,
                timeout_seconds=10,
            )
            self._started_cwd = None


class RemoteWorld:
    """Runs commands on a remote host over SSH (e.g. provisioned cloud GPU node)."""

    name = "remote"

    def __init__(self, host: str, remote_cwd: str = "/workspace"):
        self.host = host
        self.remote_cwd = remote_cwd

    async def run(self, command: str, cwd: Path, timeout_seconds: int) -> Tuple[int, str, str]:
        remote_script = f"cd {shlex.quote(self.remote_cwd)} && {command}"
        argv = [
            "ssh",
            "-o", "BatchMode=yes",
            "-o", "StrictHostKeyChecking=accept-new",
            self.host,
            "bash", "-lc", remote_script,
        ]
        return await HardenedProcessRunner.run_argv(argv, cwd, timeout_seconds=timeout_seconds)


def build_world(config: HarnessConfig) -> ExecutionWorld:
    """Select the execution world from config.sandbox_mode.

    - "local": host execution (default)
    - "docker": ephemeral container (config.docker_image)
    - "remote": SSH host (config.remote_host; falls back to local if unset)
    """
    mode = (config.sandbox_mode or "local").lower()
    if mode == "docker":
        if getattr(config, "docker_persistent", False):
            return PersistentDockerWorld(image=config.docker_image)
        return DockerWorld(image=config.docker_image)
    if mode == "remote":
        if config.remote_host:
            return RemoteWorld(host=config.remote_host)
        return LocalWorld()
    return LocalWorld()
