"""Append-only, JSONL session logs — model-visible means logged.

Every event the model or operator can observe is appended to a per-session
JSONL file. History for resume, transcripts, and UI replay all derive from
this single log; the model's context is *computed from* it, never stored
separately.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


MODEL_VISIBLE_ROLES = {"system", "user", "assistant", "tool"}


class SessionLog:
    """Append-only event log for one agent session."""

    def __init__(self, session_dir: Path):
        self.session_dir = Path(session_dir)
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.session_dir / "session.v1.jsonl"
        self.meta_path = self.session_dir / "meta.json"

    def save_meta(self, meta: Dict[str, Any]) -> None:
        current = self.load_meta()
        current.update(meta)
        self.meta_path.write_text(json.dumps(current, indent=2, ensure_ascii=False), encoding="utf-8")

    def load_meta(self) -> Dict[str, Any]:
        if not self.meta_path.exists():
            return {}
        try:
            return json.loads(self.meta_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def append(self, event: Dict[str, Any]) -> None:
        record = {"ts": time.time(), **event}
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")

    def load(self) -> List[Dict[str, Any]]:
        if not self.path.exists():
            return []
        events: List[Dict[str, Any]] = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                # A torn final write on crash must not invalidate the log.
                continue
        return events

    def history(self) -> List[Dict[str, Any]]:
        """Reconstruct a protocol-valid model-visible conversation from the log.

        Replays full assistant/tool_call/tool_result sequences so every 'tool'
        message is preceded by its assistant 'tool_calls' message, as required
        by OpenAI-compatible providers. Non-tool-calling assistant replies are
        kept too — they carry the agent's own conclusions across a resume.
        """
        messages: List[Dict[str, Any]] = []
        pending_tool_results: List[Dict[str, Any]] = []

        def flush_tool_results():
            nonlocal pending_tool_results
            for tr in pending_tool_results:
                messages.append({
                    "role": "tool",
                    "tool_call_id": tr.get("call_id", ""),
                    "name": tr.get("tool", ""),
                    "content": tr.get("output", ""),
                })
            pending_tool_results = []

        for event in self.load():
            etype = event.get("type")
            if etype == "user_message":
                flush_tool_results()
                messages.append({"role": "user", "content": event.get("content", "")})
            elif etype == "assistant_message":
                msg = event.get("message") or {}
                if msg.get("tool_calls"):
                    flush_tool_results()
                    messages.append({
                        "role": "assistant",
                        "content": msg.get("content"),
                        "tool_calls": msg["tool_calls"],
                    })
                elif msg.get("content"):
                    flush_tool_results()
                    messages.append({"role": "assistant", "content": msg["content"]})
            elif etype == "tool_result":
                pending_tool_results.append(event)
        flush_tool_results()
        return messages

    def exists(self) -> bool:
        return self.path.exists()


def sessions_root(workspace_root: str | Path) -> Path:
    return Path(workspace_root) / ".sessions"


def open_session(workspace_root: str | Path, session_id: Optional[str] = None) -> tuple[str, SessionLog]:
    """Open (or create) a session under the workspace's .sessions directory."""
    import uuid

    if not session_id:
        session_id = uuid.uuid4().hex[:12]
    # Session ids become directory names — never let a client path-traverse.
    safe_id = "".join(c for c in session_id if c.isalnum() or c in "-_")[:64]
    if not safe_id:
        safe_id = uuid.uuid4().hex[:12]
    log = SessionLog(sessions_root(workspace_root) / safe_id)
    return safe_id, log


def list_sessions(workspace_root: str | Path) -> List[Dict[str, Any]]:
    """List historical and active sessions with status, turn count, and title."""
    root = sessions_root(workspace_root)
    if not root.exists():
        return []

    results: List[Dict[str, Any]] = []
    for s_dir in root.iterdir():
        if not s_dir.is_dir():
            continue
        log = SessionLog(s_dir)
        events = log.load()
        meta = log.load_meta()
        created_at = events[0].get("ts") if events and "ts" in events[0] else s_dir.stat().st_ctime
        title = meta.get("title") or ""
        if not title:
            for ev in events:
                if ev.get("type") in ("user_message", "user_prompt") and ev.get("content"):
                    title = str(ev["content"])[:60]
                    break

        is_complete = any(e.get("type") == "complete" for e in events)
        results.append({
            "session_id": s_dir.name,
            "created_at": created_at,
            "title": title or f"Session {s_dir.name}",
            "event_count": len(events),
            "status": "completed" if is_complete else "active",
            "branch": meta.get("branch"),
            "worktree_path": meta.get("worktree_path"),
            "parent_session_id": meta.get("parent_session_id"),
        })

    results.sort(key=lambda s: s.get("created_at", 0), reverse=True)
    return results


def fork_session(
    workspace_root: str | Path,
    parent_session_id: str,
    event_index: Optional[int] = None,
    new_prompt: Optional[str] = None,
) -> tuple[str, SessionLog]:
    """Fork an existing session at event_index into a new child session."""
    import uuid
    parent_safe = "".join(c for c in parent_session_id if c.isalnum() or c in "-_")[:40]
    parent_log = SessionLog(sessions_root(workspace_root) / parent_safe)
    events = parent_log.load()
    parent_meta = parent_log.load_meta()

    if event_index is not None and 0 <= event_index < len(events):
        forked_events = events[: event_index + 1]
    else:
        forked_events = events

    child_id = f"{parent_safe}_fork_{uuid.uuid4().hex[:6]}"
    child_safe, child_log = open_session(workspace_root, child_id)

    # Replay events into child session log
    for ev in forked_events:
        clean_ev = {k: v for k, v in ev.items() if k != "ts"}
        child_log.append(clean_ev)

    child_log.save_meta({
        "session_id": child_safe,
        "parent_session_id": parent_safe,
        "event_index": event_index,
        "branch": parent_meta.get("branch"),
        "worktree_path": parent_meta.get("worktree_path"),
    })

    if new_prompt:
        child_log.append({"type": "user_prompt", "content": new_prompt})

    return child_safe, child_log

