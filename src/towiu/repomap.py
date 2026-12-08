"""Aider-style Repository Map Generator using AST and structural symbol indexing.

Extracts classes, methods, and functions across the workspace to create a
compact, highly legible architectural map (under 1,500 tokens). This gives
the model instant structural grounding without reading every file.
"""

from __future__ import annotations

import ast
import os
import re
from pathlib import Path
from typing import List, Tuple


NOISY_DIRS = {
    ".git", "node_modules", ".venv", "__pycache__", ".next",
    ".sessions", ".towiu_meta", ".pytest_cache", ".pacy_repro", "dist", "build",
}

SUPPORTED_EXTS = {".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".rs"}
MAX_FILE_BYTES = 512_000

_TS_JS_PATTERNS = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?"
    r"(?:(async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(([^)]*)\)"
    r"|class\s+([A-Za-z_$][\w$]*)"
    r"|(?:interface|type)\s+([A-Za-z_$][\w$]*)"
    r"|const\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>)"
)
_GO_PATTERN = re.compile(
    r"^\s*(?:func\s+(?:\([^)]+\)\s+)?([A-Za-z_]\w*)\s*\(([^)]*)\)|type\s+([A-Za-z_]\w*)\s+(?:struct|interface))"
)
_RUST_PATTERN = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:(async\s+)?fn\s+([A-Za-z_]\w*)\s*(?:<[^>]*>)?\s*\(([^)]*)\)|(?:struct|enum|trait)\s+([A-Za-z_]\w*))"
)


class RepoMapGenerator:
    """Extracts declarations across Python, TS/JS, Go, and Rust to build a compact architectural map."""

    def __init__(self, workspace_root: Path, max_tokens: int = 1500):
        self.workspace_root = Path(workspace_root).resolve()
        self.max_tokens = max_tokens

    def _extract_python_symbols(self, file_path: Path) -> List[str]:
        """Extracts top-level and class-level definitions from a Python file."""
        symbols = []
        try:
            if file_path.stat().st_size > MAX_FILE_BYTES:
                return []
            content = file_path.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(content)
        except Exception:
            return []

        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                symbols.append(f"  class {node.name}:")
                for sub in node.body:
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        args = [a.arg for a in sub.args.args if a.arg != "self"][:4]
                        arg_str = ", ".join(args)
                        async_prefix = "async " if isinstance(sub, ast.AsyncFunctionDef) else ""
                        symbols.append(f"    {async_prefix}def {sub.name}({arg_str})")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                args = [a.arg for a in node.args.args][:4]
                arg_str = ", ".join(args)
                async_prefix = "async " if isinstance(node, ast.AsyncFunctionDef) else ""
                symbols.append(f"  {async_prefix}def {node.name}({arg_str})")

        return symbols

    def _extract_polyglot_symbols(self, file_path: Path) -> List[str]:
        """Extracts top-level declarations from TypeScript, JavaScript, Go, and Rust files."""
        try:
            if file_path.stat().st_size > MAX_FILE_BYTES:
                return []
            lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception:
            return []

        ext = file_path.suffix.lower()
        symbols: List[str] = []
        for line in lines:
            if ext in {".ts", ".tsx", ".js", ".jsx"}:
                m = _TS_JS_PATTERNS.match(line)
                if m:
                    if m.group(2):
                        symbols.append(f"  {'async ' if m.group(1) else ''}function {m.group(2)}({m.group(3)[:40]})")
                    elif m.group(4):
                        symbols.append(f"  class {m.group(4)}")
                    elif m.group(5):
                        symbols.append(f"  type {m.group(5)}")
                    elif m.group(6):
                        symbols.append(f"  const {m.group(6)} = () =>")
            elif ext == ".go":
                m = _GO_PATTERN.match(line)
                if m:
                    if m.group(1):
                        symbols.append(f"  func {m.group(1)}({m.group(2)[:40]})")
                    elif m.group(3):
                        symbols.append(f"  type {m.group(3)}")
            elif ext == ".rs":
                m = _RUST_PATTERN.match(line)
                if m:
                    if m.group(2):
                        symbols.append(f"  {'async ' if m.group(1) else ''}fn {m.group(2)}({m.group(3)[:40]})")
                    elif m.group(4):
                        symbols.append(f"  struct/trait {m.group(4)}")
            if len(symbols) >= 24:
                break
        return symbols

    def generate_map(self) -> str:
        """Generates a formatted, deterministically ordered repository map within token budget."""
        file_entries: List[Tuple[str, List[str]]] = []

        for dirpath, dirnames, filenames in os.walk(self.workspace_root):
            dirnames[:] = sorted(d for d in dirnames if d not in NOISY_DIRS and not d.startswith("."))
            for fn in sorted(filenames):
                p = Path(dirpath) / fn
                ext = p.suffix.lower()
                if ext not in SUPPORTED_EXTS:
                    continue
                rel_path = str(p.relative_to(self.workspace_root)).replace("\\", "/")
                symbols = (
                    self._extract_python_symbols(p)
                    if ext == ".py"
                    else self._extract_polyglot_symbols(p)
                )
                if symbols:
                    file_entries.append((rel_path, symbols))

        if not file_entries:
            return ""

        output_lines: List[str] = ["[WORKSPACE ARCHITECTURAL MAP]:"]
        token_estimate = 10

        for rel_path, symbols in file_entries:
            file_header = f"{rel_path}:"
            block_chars = len(file_header) + sum(len(s) + 1 for s in symbols)
            est_tokens = max(1, block_chars // 4)
            if token_estimate + est_tokens > self.max_tokens:
                output_lines.append(f"{rel_path}: (symbols truncated)")
                break

            output_lines.append(file_header)
            output_lines.extend(symbols)
            token_estimate += est_tokens

        return "\n".join(output_lines)
