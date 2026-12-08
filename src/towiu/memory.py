"""Hierarchical Context Compactor, Sliding Window, and Observation Pruning Engine."""

from __future__ import annotations

import re
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class EvidenceStatus:
    ACTIVE = "active"
    STALE = "stale"
    REFUTED = "refuted"
    VERIFIED = "verified"


class EvidenceNode:
    """Represents a grounded fact, signature, or symbol observation."""

    def __init__(
        self,
        node_id: str,
        target_file: str,
        fact: str,
        symbol_or_scope: Optional[str] = None,
        snippet: str = "",
        status: str = EvidenceStatus.ACTIVE,
        turn_added: int = 0,
        last_verified_turn: Optional[int] = None,
        refutation_reason: Optional[str] = None,
    ):
        self.id = node_id
        self.target_file = target_file
        self.fact = fact
        self.symbol_or_scope = symbol_or_scope
        self.snippet = snippet
        self.status = status
        self.turn_added = turn_added
        self.last_verified_turn = last_verified_turn
        self.refutation_reason = refutation_reason

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "target_file": self.target_file,
            "fact": self.fact,
            "symbol_or_scope": self.symbol_or_scope,
            "snippet": self.snippet,
            "status": self.status,
            "turn_added": self.turn_added,
            "last_verified_turn": self.last_verified_turn,
            "refutation_reason": self.refutation_reason,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> EvidenceNode:
        return cls(
            node_id=data["id"],
            target_file=data["target_file"],
            fact=data["fact"],
            symbol_or_scope=data.get("symbol_or_scope"),
            snippet=data.get("snippet", ""),
            status=data.get("status", EvidenceStatus.ACTIVE),
            turn_added=data.get("turn_added", 0),
            last_verified_turn=data.get("last_verified_turn"),
            refutation_reason=data.get("refutation_reason"),
        )


class EvidenceGraph:
    """Stateful Evidence-Conclusion tracker to eliminate evidence-state drift (LongHarness)."""

    def __init__(self):
        self.nodes: Dict[str, EvidenceNode] = {}
        self._counter = 0

    def add_evidence(
        self,
        target_file: str,
        fact: str,
        symbol_or_scope: Optional[str] = None,
        snippet: str = "",
        turn: int = 0,
        status: str = EvidenceStatus.ACTIVE,
    ) -> EvidenceNode:
        # Check if an existing node matches file and symbol/fact
        key = f"{target_file}::{symbol_or_scope or fact[:40]}"
        existing = self.nodes.get(key)
        if existing:
            existing.fact = fact
            existing.snippet = snippet or existing.snippet
            existing.status = status
            existing.turn_added = turn
            return existing

        self._counter += 1
        node_id = f"ev_{self._counter}"
        node = EvidenceNode(
            node_id=node_id,
            target_file=target_file,
            fact=fact,
            symbol_or_scope=symbol_or_scope,
            snippet=snippet,
            status=status,
            turn_added=turn,
        )
        self.nodes[key] = node
        return node

    @staticmethod
    def _paths_match(a: str, b: str) -> bool:
        """Segment-aware normalized path match (prevents 'init.py' matching 'my_init.py')."""
        na = a.replace("\\", "/").strip("/")
        nb = b.replace("\\", "/").strip("/")
        if not na or not nb:
            return False
        if na == nb:
            return True
        return na.endswith("/" + nb) or nb.endswith("/" + na)

    def invalidate_for_file(self, target_file: str) -> int:
        """Mark all active/verified evidence for a modified file as STALE."""
        count = 0
        for node in self.nodes.values():
            if self._paths_match(node.target_file, target_file):
                if node.status in (EvidenceStatus.ACTIVE, EvidenceStatus.VERIFIED):
                    node.status = EvidenceStatus.STALE
                    count += 1
        return count

    def mark_verified(
        self,
        target_file: Optional[str] = None,
        symbol_or_scope: Optional[str] = None,
        turn: int = 0,
    ) -> int:
        """Mark matching evidence nodes as VERIFIED after passing tests or checks."""
        count = 0
        for node in self.nodes.values():
            match = True
            if target_file and not self._paths_match(node.target_file, target_file):
                match = False
            if symbol_or_scope and node.symbol_or_scope != symbol_or_scope:
                match = False
            if match and node.status != EvidenceStatus.REFUTED:
                node.status = EvidenceStatus.VERIFIED
                node.last_verified_turn = turn
                count += 1
        return count

    def mark_refuted(
        self,
        target_file: str,
        reason: str,
        symbol_or_scope: Optional[str] = None,
    ) -> int:
        """Mark evidence as REFUTED when a test fails or an assumption is disproven."""
        count = 0
        for node in self.nodes.values():
            if self._paths_match(node.target_file, target_file):
                if symbol_or_scope is None or node.symbol_or_scope == symbol_or_scope:
                    node.status = EvidenceStatus.REFUTED
                    node.refutation_reason = reason
                    count += 1
        return count

    def refresh_stale(self, target_file: str) -> int:
        """Re-read of a file re-opens its STALE evidence for verification.

        LongHarness evidence lifecycle: stale facts are not deleted — they
        revert to ACTIVE so the next passing gate can promote them again
        (or a failing gate refute them). Returns the number reopened.
        """
        count = 0
        for node in self.nodes.values():
            if node.status == EvidenceStatus.STALE and self._paths_match(node.target_file, target_file):
                node.status = EvidenceStatus.ACTIVE
                count += 1
        return count

    def format_evidence_table(self, max_entries: int = 15) -> str:
        """Renders an evidence co-evolution table for prompt/compactor injection."""
        if not self.nodes:
            return ""

        lines = ["[STATEFUL EVIDENCE CO-EVOLUTION TABLE (LongHarness)]"]
        # Prioritize VERIFIED, then ACTIVE, then STALE, then REFUTED
        status_priority = {
            EvidenceStatus.VERIFIED: 0,
            EvidenceStatus.ACTIVE: 1,
            EvidenceStatus.STALE: 2,
            EvidenceStatus.REFUTED: 3,
        }
        sorted_nodes = sorted(
            self.nodes.values(),
            key=lambda n: (status_priority.get(n.status, 9), -n.turn_added),
        )[:max_entries]

        for n in sorted_nodes:
            tag = n.status.upper()
            scope = f"::{n.symbol_or_scope}" if n.symbol_or_scope else ""
            desc = n.fact
            if n.status == EvidenceStatus.STALE:
                desc += " (file was patched; requires verification)"
            elif n.status == EvidenceStatus.REFUTED and n.refutation_reason:
                desc += f" (contradicted by: {n.refutation_reason})"
            snippet_hint = f" | snippet: `{n.snippet[:60]}...`" if n.snippet else ""
            lines.append(f"- [{tag}] {n.target_file}{scope}: {desc}{snippet_hint}")

        return "\n".join(lines)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "counter": self._counter,
            "nodes": {k: v.to_dict() for k, v in self.nodes.items()},
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> EvidenceGraph:
        graph = cls()
        graph._counter = data.get("counter", 0)
        for k, v in data.get("nodes", {}).items():
            graph.nodes[k] = EvidenceNode.from_dict(v)
        return graph


class ContextCompactor:
    """Intelligently compacts agent conversations to maximize prompt-cache hits and prevent context limits."""

    def __init__(self, max_tool_output_chars: int = 4000, keep_recent_turns: int = 6):
        self.max_tool_output_chars = max_tool_output_chars
        self.keep_recent_turns = keep_recent_turns

    def prune_tool_output(self, tool_name: str, output: str) -> str:
        """Prunes massive shell or file outputs while preserving crucial errors and tracebacks."""
        if not isinstance(output, str):
            output = str(output or "")
        if len(output) <= self.max_tool_output_chars:
            return output

        # Check if traceback is present
        traceback_match = re.search(r"(Traceback \(most recent call last\):.*)", output, re.DOTALL)

        keep_each = max(200, min(1500, self.max_tool_output_chars // 3))
        head = output[:keep_each]
        tail = output[-keep_each:]
        pruned_count = max(0, len(output) - 2 * keep_each)

        notice = f"\n\n[... {pruned_count} characters pruned by Pacy Context Compactor ...]\n\n"
        pruned = head + notice + tail

        if traceback_match and "Traceback" not in pruned:
            tb = traceback_match.group(1)[:keep_each]
            pruned += f"\n\n[Extracted Traceback Summary]:\n{tb}"

        return pruned

    def compact_conversation(
        self,
        messages: List[Dict[str, Any]],
        evidence_graph: Optional[EvidenceGraph] = None,
    ) -> List[Dict[str, Any]]:
        """Compact conversation history while preserving system instructions, recent turns, and evidence graph."""
        if len(messages) <= self.keep_recent_turns + 2:
            return messages

        compacted: List[Dict[str, Any]] = []

        # Keep system prompt intact
        start_idx = 0
        if messages and messages[0].get("role") == "system":
            compacted.append(messages[0])
            start_idx = 1

        # Determine split point for recent turns; never split between assistant(tool_calls) and its tool results.
        recent_start = max(start_idx, len(messages) - self.keep_recent_turns)
        while recent_start > start_idx and messages[recent_start].get("role") == "tool":
            recent_start -= 1
        older_messages = messages[start_idx:recent_start]
        recent_messages = messages[recent_start:]

        # Prune large tool observations in older messages
        summary_points = []
        for msg in older_messages:
            role = msg.get("role")
            raw_content = msg.get("content")
            if isinstance(raw_content, list):
                text_parts = [
                    p.get("text", "[image]") if isinstance(p, dict) else str(p)
                    for p in raw_content
                ]
                content = " ".join(text_parts)
            else:
                content = str(raw_content or "")

            if role == "tool":
                if "Error" in content or "Traceback" in content:
                    summary_points.append(f"Tool error encountered: {content[:200]}...")
                elif "Successfully" in content:
                    summary_points.append("Action completed successfully.")
            elif role == "user":
                summary_points.append(f"User requested: {content[:150]}...")

        # If evidence graph is available, inject the verified evidence table into the compacted summary
        evidence_summary = ""
        if evidence_graph:
            evidence_summary = evidence_graph.format_evidence_table()

        if summary_points or evidence_summary:
            summary_content = ""
            if evidence_summary:
                summary_content += f"{evidence_summary}\n\n"
            if summary_points:
                summary_content += f"[Compact History Summary]:\n" + "\n".join(f"- {p}" for p in summary_points[-8:])
            compacted.append({
                "role": "system",
                "content": summary_content.strip(),
            })

        # Append recent active turns with pruned tool outputs
        for msg in recent_messages:
            if msg.get("role") == "tool":
                pruned_content = self.prune_tool_output(msg.get("name", ""), msg.get("content", ""))
                msg_copy = dict(msg)
                msg_copy["content"] = pruned_content
                compacted.append(msg_copy)
            else:
                compacted.append(msg)

        return compacted


# ------------------------------------------------- streaming lesson memory


class ExperienceLesson(BaseModel):
    """An evidence-backed lesson — never a bare 'it worked'."""

    lesson_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:8])
    task_signature: str
    lesson: str
    evidence: List[Dict[str, Any]] = Field(default_factory=list)
    adopted_prompt_digest: str = ""
    tools_used: List[str] = Field(default_factory=list)
    utility_score: float = 1.0  # streaming backward revision score
    retrieval_count: int = 0
    ts: float = Field(default_factory=time.time)


class ExperientialMemory(BaseModel):
    """Persistent cross-task memory of effective harness adaptations."""

    successful_patterns: List[Dict[str, Any]] = Field(default_factory=list)


_TOKEN_RE = re.compile(r"[a-z0-9_]{3,}")


def _tokenize(text: str) -> set:
    return set(_TOKEN_RE.findall((text or "").lower()))


def lesson_similarity(lesson: Dict[str, Any], task_text: str) -> float:
    """Lexical overlap (Jaccard) between a lesson and the current task.

    ReHarness-style retrieval improvement: lessons should surface for
    RELATED tasks, not merely high-utility or recent ones. Deliberately
    cheap — no embeddings — but strictly better than utility-only ordering.
    """
    a = _tokenize(
        f"{lesson.get('lesson', '')} {lesson.get('task_signature', '')}"
    )
    b = _tokenize(task_text)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


class ExperientialMemoryStore:
    """Shared cross-task lesson bank with ReHarness utility revision.

    Both the normal agent path (AgentEngine.run_turn) and the meta-harness
    read/write the same JSON file, so lessons learned in either path inform
    the other. Retrieval blends utility with task similarity; revision
    penalizes/rewards only the lesson signatures actually retrieved for an
    instance, and purges lessons whose utility collapses (toxic lessons).

    Not a concurrent-safe database — concurrent writers can lose an update.
    Acceptable for a single-agent harness; documented honestly.
    """

    def __init__(self, path):
        self.path = Path(path) if not isinstance(path, Path) else path
        self.memory = ExperientialMemory()
        self._load()

    @classmethod
    def for_workspace(cls, workspace_root) -> "ExperientialMemoryStore":
        root = Path(workspace_root)
        meta_dir = root / ".towiu_meta"
        meta_dir.mkdir(parents=True, exist_ok=True)
        return cls(meta_dir / "experiential_memory.json")

    def _load(self) -> None:
        try:
            if self.path.exists():
                self.memory = ExperientialMemory.model_validate_json(
                    self.path.read_text(encoding="utf-8")
                )
        except Exception:
            self.memory = ExperientialMemory()

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                self.memory.model_dump_json(indent=2), encoding="utf-8"
            )
        except OSError:
            pass

    def survivors(self) -> List[Dict[str, Any]]:
        return [
            p for p in self.memory.successful_patterns
            if p.get("utility_score", 1.0) > -1.5
        ]

    def retrieve(self, task_text: str, top_k: int = 3) -> List[Dict[str, Any]]:
        """Top-k lessons for this task: utility plus 2x task similarity."""
        scored = sorted(
            self.survivors(),
            key=lambda p: p.get("utility_score", 1.0)
            + 2.0 * lesson_similarity(p, task_text),
            reverse=True,
        )
        return scored[: max(1, top_k)]

    def revise(self, signatures: List[str], delta: float) -> int:
        """ReHarness backward revision: score ONLY the retrieved lessons."""
        sigs = set(signatures)
        revised = 0
        for pattern in self.memory.successful_patterns:
            if pattern.get("task_signature") in sigs:
                pattern["utility_score"] = (
                    pattern.get("utility_score", 1.0) + delta
                )
                revised += 1
        before = len(self.memory.successful_patterns)
        self.memory.successful_patterns = [
            p for p in self.memory.successful_patterns
            if p.get("utility_score", 1.0) > -2.0
        ]
        if revised or len(self.memory.successful_patterns) != before:
            self._save()
        return revised

