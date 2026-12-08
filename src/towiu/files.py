"""Sandboxed workspace file service for the IDE view.

All paths are confined to the workspace root using the same hard boundary
check as the agent's tool layer — the IDE gets no more filesystem reach
than the agent does.
"""

from __future__ import annotations

import mimetypes
import os
import re
import shutil
from pathlib import Path
from typing import Dict, List, Optional, Tuple

IGNORED_NAMES = {
    ".git", "node_modules", ".next", "__pycache__", ".venv",
    ".sessions", ".pacy_repro", ".pytest_cache", ".towiu_meta", "dist", "build",
}
MAX_READ_BYTES = 2_000_000  # 2 MB per text edit
MAX_RAW_BYTES = 15_000_000  # 15 MB per binary/image/PDF preview
TEXT_SUFFIXES = {
    ".py", ".ts", ".tsx", ".js", ".jsx", ".json", ".md", ".txt", ".yml", ".yaml",
    ".toml", ".html", ".css", ".scss", ".sh", ".ps1", ".rs", ".go", ".java",
    ".c", ".h", ".cpp", ".hpp", ".sql", ".env", ".gitignore", ".cfg", ".ini",
}
_SAFE_MIME_MAP = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".pdf": "application/pdf",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".json": "application/json",
    ".csv": "text/csv",
    ".html": "text/html",
    ".css": "text/css",
    ".js": "text/javascript",
    ".txt": "text/plain",
}
# Avoid reading Windows HKEY_CLASSES_ROOT registry under resource pressure (WinError 1450)
_SAFE_MIME_DB = mimetypes.MimeTypes(filenames=())


def resolve_in_workspace(workspace_root: str | Path, rel_path: str) -> Path:
    root = Path(workspace_root).resolve()
    p = Path(rel_path)
    resolved = p.resolve() if p.is_absolute() else (root / p).resolve()
    try:
        resolved.relative_to(root)
    except ValueError:
        raise PermissionError(f"Path '{rel_path}' escapes the workspace sandbox")
    return resolved


class WorkspaceFiles:
    def __init__(self, workspace_root: str | Path):
        self.root = Path(workspace_root).resolve()

    def list_tree(self, rel_path: str = ".") -> List[Dict[str, any]]:
        base = resolve_in_workspace(self.root, rel_path)
        if not base.exists():
            raise FileNotFoundError(f"{rel_path} does not exist")
        entries: List[Dict[str, any]] = []
        for item in sorted(base.iterdir(), key=lambda x: (x.is_file(), x.name.lower())):
            if item.name in IGNORED_NAMES or item.name.startswith(".pacy_eval_"):
                continue
            entry: Dict[str, any] = {
                "name": item.name,
                "path": str(item.relative_to(self.root)).replace("\\", "/"),
                "type": "dir" if item.is_dir() else "file",
            }
            if item.is_file():
                entry["size"] = item.stat().st_size
            entries.append(entry)
        return entries

    def read(self, rel_path: str) -> Dict[str, any]:
        target = resolve_in_workspace(self.root, rel_path)
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(f"{rel_path} does not exist")
        size = target.stat().st_size
        if size > MAX_READ_BYTES:
            raise ValueError(f"{rel_path} is too large to open in the editor ({size} bytes)")
        raw = target.read_bytes()
        if b"\x00" in raw[:8192]:
            raise ValueError(f"{rel_path} is binary and cannot be opened in the text editor")
        return {
            "path": rel_path.replace("\\", "/"),
            "content": raw.decode("utf-8", errors="replace"),
            "size": size,
        }

    def write(self, rel_path: str, content: str) -> Dict[str, any]:
        target = resolve_in_workspace(self.root, rel_path)
        if target.exists() and target.is_dir():
            raise ValueError(f"{rel_path} is a directory")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="")
        return {"path": rel_path.replace("\\", "/"), "size": os.path.getsize(target)}

    def is_probably_text(self, rel_path: str) -> bool:
        return Path(rel_path).suffix.lower() in TEXT_SUFFIXES or "." not in Path(rel_path).name

    def read_raw(self, rel_path: str) -> Tuple[bytes, str, int]:
        target = resolve_in_workspace(self.root, rel_path)
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(f"{rel_path} does not exist")
        size = target.stat().st_size
        if size > MAX_RAW_BYTES:
            raise ValueError(f"{rel_path} is too large to preview ({size} bytes)")
        mime = _SAFE_MIME_MAP.get(target.suffix.lower())
        if not mime:
            mime, _ = _SAFE_MIME_DB.guess_type(str(target))
        return target.read_bytes(), mime or "application/octet-stream", size

    def create_entry(self, rel_path: str, kind: str = "file", content: str = "") -> Dict[str, any]:
        target = resolve_in_workspace(self.root, rel_path)
        if target.exists():
            raise ValueError(f"{rel_path} already exists")
        if kind == "dir":
            target.mkdir(parents=True, exist_ok=True)
            return {"path": rel_path.replace("\\", "/"), "type": "dir"}
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="")
        return {"path": rel_path.replace("\\", "/"), "type": "file", "size": os.path.getsize(target)}

    def rename_entry(self, old_rel: str, new_rel: str) -> Dict[str, any]:
        src = resolve_in_workspace(self.root, old_rel)
        dst = resolve_in_workspace(self.root, new_rel)
        if not src.exists():
            raise FileNotFoundError(f"{old_rel} does not exist")
        if src == self.root:
            raise PermissionError("Cannot rename workspace root")
        if dst.exists():
            raise ValueError(f"{new_rel} already exists")
        dst.parent.mkdir(parents=True, exist_ok=True)
        src.rename(dst)
        return {"old_path": old_rel.replace("\\", "/"), "new_path": new_rel.replace("\\", "/")}

    def delete_entry(self, rel_path: str) -> Dict[str, any]:
        target = resolve_in_workspace(self.root, rel_path)
        if target == self.root:
            raise PermissionError("Cannot delete workspace root")
        if not target.exists():
            raise FileNotFoundError(f"{rel_path} does not exist")
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
        return {"deleted": rel_path.replace("\\", "/")}

    def search_files(self, query: str = "", limit: int = 60) -> List[Dict[str, any]]:
        q = (query or "").strip().lower()
        results: List[Dict[str, any]] = []
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_NAMES and not d.startswith(".pacy_eval_"))
            for fn in sorted(filenames):
                if fn in IGNORED_NAMES or fn.startswith(".pacy_eval_"):
                    continue
                fp = Path(dirpath) / fn
                rel = str(fp.relative_to(self.root)).replace("\\", "/")
                if not q or q in rel.lower():
                    results.append({"name": fn, "path": rel, "type": "file"})
                    if len(results) >= limit:
                        return results
        return results

    def grep_workspace(self, query: str, limit: int = 40) -> List[Dict[str, any]]:
        q = (query or "").strip()
        if not q:
            return []
        pat = re.compile(re.escape(q), re.IGNORECASE)
        hits: List[Dict[str, any]] = []
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_NAMES)
            for fn in sorted(filenames):
                fp = Path(dirpath) / fn
                rel = str(fp.relative_to(self.root)).replace("\\", "/")
                if not self.is_probably_text(rel):
                    continue
                try:
                    if fp.stat().st_size > MAX_READ_BYTES:
                        continue
                    lines = fp.read_text(encoding="utf-8", errors="replace").splitlines()
                except Exception:
                    continue
                for i, line in enumerate(lines, start=1):
                    if pat.search(line):
                        hits.append({"path": rel, "line": i, "text": line.strip()[:160]})
                        if len(hits) >= limit:
                            return hits
        return hits
