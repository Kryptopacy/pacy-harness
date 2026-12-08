"""Cross-platform PTY Shell Session for `/ws/terminal`.

Uses:
- Windows ConPTY via `winpty.PtyProcess` when available (falls back to pipe shell)
- Unix `pty.openpty()` + `termios`/`fcntl` resize + `start_new_session=True`
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path
from typing import Optional


class PTYShellSession:
    """Unified async PTY (or pipe fallback) shell wrapper supporting read, write, resize, and tree teardown."""

    def __init__(self, cwd: Path, cols: int = 120, rows: int = 32):
        self.cwd = Path(cwd)
        self.cols = max(20, cols)
        self.rows = max(5, rows)
        self.mode = "pipe"
        self._win_pty: object | None = None
        self._unix_master: Optional[int] = None
        self._unix_proc: Optional[subprocess.Popen] = None
        self._pipe_proc: Optional[asyncio.subprocess.Process] = None
        self._closed = False

    async def start(self) -> None:
        if sys.platform == "win32":
            try:
                import winpty
                # ConPTY on Windows with clean cmd.exe prompt
                self._win_pty = winpty.PtyProcess.spawn(
                    ["cmd.exe", "/Q", "/K", "prompt $G"],
                    cwd=str(self.cwd),
                    dimensions=(self.rows, self.cols),
                )
                self.mode = "winpty"
                return
            except Exception:
                pass
        else:
            try:
                import fcntl
                import pty
                import struct
                import termios

                master_fd, slave_fd = pty.openpty()
                fcntl.ioctl(
                    slave_fd,
                    termios.TIOCSWINSZ,
                    struct.pack("HHHH", self.rows, self.cols, 0, 0),
                )
                proc = subprocess.Popen(
                    ["/bin/sh", "-i"],
                    cwd=str(self.cwd),
                    stdin=slave_fd,
                    stdout=slave_fd,
                    stderr=slave_fd,
                    start_new_session=True,
                    close_fds=True,
                )
                os.close(slave_fd)
                self._unix_master = master_fd
                self._unix_proc = proc
                self.mode = "unix_pty"
                return
            except Exception:
                pass

        # Fallback: hardened pipe-backed shell
        is_win = sys.platform == "win32"
        shell_argv = ["cmd.exe", "/Q", "/K", "prompt $G"] if is_win else ["/bin/sh", "-i"]
        kwargs: dict = {
            "cwd": str(self.cwd),
            "stdin": asyncio.subprocess.PIPE,
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.STDOUT,
        }
        if is_win:
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        self._pipe_proc = await asyncio.create_subprocess_exec(*shell_argv, **kwargs)
        self.mode = "pipe"

    async def read(self, size: int = 4096) -> str:
        if self._closed:
            return ""
        if self.mode == "winpty" and self._win_pty is not None:
            def _read_win() -> str:
                try:
                    return self._win_pty.read(size) or ""
                except EOFError:
                    return ""
                except Exception:
                    return ""

            return await asyncio.to_thread(_read_win)

        if self.mode == "unix_pty" and self._unix_master is not None:
            fd = self._unix_master

            def _read_unix() -> str:
                try:
                    data = os.read(fd, size)
                    return data.decode("utf-8", errors="replace") if data else ""
                except OSError:
                    return ""

            return await asyncio.to_thread(_read_unix)

        if self._pipe_proc and self._pipe_proc.stdout is not None:
            chunk = await self._pipe_proc.stdout.read(size)
            return chunk.decode("utf-8", errors="replace") if chunk else ""

        return ""

    async def write(self, data: str) -> None:
        if self._closed or not data:
            return
        if self.mode == "winpty" and self._win_pty is not None:
            await asyncio.to_thread(self._win_pty.write, data)
        elif self.mode == "unix_pty" and self._unix_master is not None:
            await asyncio.to_thread(os.write, self._unix_master, data.encode("utf-8"))
        elif self._pipe_proc and self._pipe_proc.stdin is not None:
            self._pipe_proc.stdin.write(data.encode("utf-8"))
            await self._pipe_proc.stdin.drain()

    async def send_eof(self) -> None:
        if self.mode == "winpty" and self._win_pty is not None:
            try:
                await asyncio.to_thread(self._win_pty.sendeof)
            except Exception:
                pass
        elif self.mode == "unix_pty" and self._unix_master is not None:
            try:
                await asyncio.to_thread(os.write, self._unix_master, b"\x04")
            except Exception:
                pass
        elif self._pipe_proc and self._pipe_proc.stdin is not None:
            self._pipe_proc.stdin.close()

    async def resize(self, cols: int, rows: int) -> None:
        cols = max(20, min(int(cols), 400))
        rows = max(5, min(int(rows), 200))
        self.cols, self.rows = cols, rows
        if self.mode == "winpty" and self._win_pty is not None:
            try:
                self._win_pty.setwinsize(rows, cols)
            except Exception:
                pass
        elif self.mode == "unix_pty" and self._unix_master is not None:
            try:
                import fcntl
                import struct
                import termios

                fcntl.ioctl(
                    self._unix_master,
                    termios.TIOCSWINSZ,
                    struct.pack("HHHH", rows, cols, 0, 0),
                )
            except Exception:
                pass

    async def returncode(self) -> Optional[int]:
        if self.mode == "winpty" and self._win_pty is not None:
            return self._win_pty.exitstatus
        if self.mode == "unix_pty" and self._unix_proc is not None:
            return self._unix_proc.poll()
        if self._pipe_proc is not None:
            if self._pipe_proc.returncode is None:
                return await self._pipe_proc.wait()
            return self._pipe_proc.returncode
        return 0

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.mode == "winpty" and self._win_pty is not None:
            try:
                self._win_pty.terminate(force=True)
            except Exception:
                pass
        elif self.mode == "unix_pty":
            if self._unix_master is not None:
                try:
                    os.close(self._unix_master)
                except OSError:
                    pass
                self._unix_master = None
            if self._unix_proc is not None:
                try:
                    import signal
                    os.killpg(os.getpgid(self._unix_proc.pid), signal.SIGKILL)
                except Exception:
                    pass
                try:
                    self._unix_proc.wait(timeout=2)
                except Exception:
                    pass
        elif self._pipe_proc is not None:
            from towiu.process import HardenedProcessRunner
            await HardenedProcessRunner._terminate_tree(self._pipe_proc)
