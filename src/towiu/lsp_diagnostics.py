"""Post-Edit Code Diagnostics & Polyglot Symbol Navigation (LSP-lite)."""

from __future__ import annotations

import ast
import asyncio
import json
import os
import re
import shutil
import tomllib
from pathlib import Path
from typing import Dict, List

from towiu.repomap import NOISY_DIRS, SUPPORTED_EXTS


async def _run_diag_cmd(args: List[str], cwd: Path, timeout: float = 4.0) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *args,
        cwd=str(cwd),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return -1, "", "timed out"
    return (
        int(proc.returncode or 0),
        stdout.decode("utf-8", errors="replace"),
        stderr.decode("utf-8", errors="replace"),
    )


async def collect_file_diagnostics(file_path: Path, workspace_root: Path) -> List[str]:
    """Run fast syntax & lint diagnostics on a newly written/patched file."""
    suffix = file_path.suffix.lower()
    diagnostics: List[str] = []

    if suffix == ".py":
        try:
            source = file_path.read_text(encoding="utf-8", errors="replace")
            ast.parse(source)
        except SyntaxError as e:
            diagnostics.append(f"SyntaxError line {e.lineno}: {e.msg}")
            return diagnostics

        ruff_bin = shutil.which("ruff")
        if ruff_bin:
            try:
                _rc, stdout, _stderr = await _run_diag_cmd(
                    [ruff_bin, "check", "--output-format", "json", str(file_path)],
                    workspace_root,
                )
                if stdout:
                    items = json.loads(stdout)
                    for item in items[:6]:
                        loc = item.get("location") or {}
                        diagnostics.append(
                            f"ruff {item.get('code', '')} line {loc.get('row', '?')}: {item.get('message', '')}"
                        )
            except Exception:
                pass
    elif suffix == ".json":
        try:
            json.loads(file_path.read_text(encoding="utf-8", errors="replace"))
        except json.JSONDecodeError as e:
            diagnostics.append(f"JSONDecodeError line {e.lineno} col {e.colno}: {e.msg}")
    elif suffix == ".toml":
        try:
            tomllib.loads(file_path.read_text(encoding="utf-8", errors="replace"))
        except tomllib.TOMLDecodeError as e:
            diagnostics.append(f"TOMLDecodeError: {e}")
    elif suffix in {".js", ".mjs", ".cjs"}:
        node_bin = shutil.which("node")
        if node_bin:
            try:
                rc, _out, err = await _run_diag_cmd(
                    [node_bin, "--check", str(file_path)],
                    workspace_root,
                )
                if rc > 0 and err.strip():
                    diagnostics.append(err.strip().splitlines()[-1][:200])
            except Exception:
                pass
    elif suffix in {".ts", ".tsx"}:
        tsc_bin = shutil.which("tsc.cmd" if os.name == "nt" else "tsc")
        if tsc_bin:
            try:
                rc, out, _err = await _run_diag_cmd(
                    [tsc_bin, "--noEmit", "--allowJs", "--pretty", "false", str(file_path)],
                    workspace_root,
                    timeout=8.0,
                )
                if rc > 0 and out.strip():
                    for line in out.strip().splitlines()[:6]:
                        diagnostics.append(line[:200])
            except Exception:
                pass

    return diagnostics


class SymbolNavigator:
    """Polyglot symbol definition & reference finder across Python, TS/JS, Go, and Rust."""

    def __init__(self, workspace_root: Path):
        self.workspace_root = Path(workspace_root).resolve()

    def _iter_source_files(self, scope: Path):
        if scope.is_file():
            yield scope
            return
        for dirpath, dirnames, filenames in os.walk(scope):
            dirnames[:] = sorted(d for d in dirnames if d not in NOISY_DIRS and not d.startswith("."))
            for fn in sorted(filenames):
                p = Path(dirpath) / fn
                if p.suffix.lower() in SUPPORTED_EXTS:
                    yield p

    def go_to_definition(self, symbol: str, rel_path: str = ".", max_results: int = 15) -> List[Dict[str, str]]:
        sym = (symbol or "").strip()
        if not sym:
            return []
        scope = (self.workspace_root / rel_path).resolve()
        try:
            scope.relative_to(self.workspace_root)
        except ValueError:
            return []
        if not scope.exists():
            return []

        escaped = re.escape(sym)
        def_patterns = [
            re.compile(rf"^\s*(?:async\s+)?def\s+{escaped}\b"),
            re.compile(rf"^\s*class\s+{escaped}\b"),
            re.compile(rf"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+{escaped}\b"),
            re.compile(rf"^\s*(?:export\s+)?(?:interface|type|const|let|var)\s+{escaped}\b"),
            re.compile(rf"^\s*func\s+(?:\([^)]+\)\s+)?{escaped}\b"),
            re.compile(rf"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:fn|struct|enum|trait)\s+{escaped}\b"),
        ]

        matches: List[Dict[str, str]] = []
        for fpath in self._iter_source_files(scope):
            try:
                if fpath.stat().st_size > 512_000:
                    continue
                lines = fpath.read_text(encoding="utf-8", errors="replace").splitlines()
            except Exception:
                continue
            rel = str(fpath.relative_to(self.workspace_root)).replace("\\", "/")
            for i, line in enumerate(lines, start=1):
                if any(pat.match(line) for pat in def_patterns):
                    matches.append({"file": rel, "line": str(i), "snippet": line.strip()[:140]})
                    if len(matches) >= max_results:
                        return matches
        return matches

    def find_references(self, symbol: str, rel_path: str = ".", max_results: int = 30) -> List[Dict[str, str]]:
        sym = (symbol or "").strip()
        if not sym:
            return []
        scope = (self.workspace_root / rel_path).resolve()
        try:
            scope.relative_to(self.workspace_root)
        except ValueError:
            return []
        if not scope.exists():
            return []

        pat = re.compile(rf"\b{re.escape(sym)}\b")
        matches: List[Dict[str, str]] = []
        for fpath in self._iter_source_files(scope):
            try:
                if fpath.stat().st_size > 512_000:
                    continue
                lines = fpath.read_text(encoding="utf-8", errors="replace").splitlines()
            except Exception:
                continue
            rel = str(fpath.relative_to(self.workspace_root)).replace("\\", "/")
            for i, line in enumerate(lines, start=1):
                if pat.search(line):
                    matches.append({"file": rel, "line": str(i), "snippet": line.strip()[:140]})
                    if len(matches) >= max_results:
                        return matches
        return matches
