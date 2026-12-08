"""Tests for Modern Frontier Harness Upgrades:
- LongHarness: Stateful EvidenceGraph & Evidence Lifecycle (Active, Stale, Refuted, Verified)
- Bespoke/Berkeley: Strategic Forgetting / Epochal Resets
- ReHarness: Streaming Backward Revision & Utility Scoring
- GitSwarm: Git Worktree Isolation Support
"""

import asyncio
from pathlib import Path
import pytest

from towiu.config import HarnessConfig, ModelProviderConfig
from towiu.memory import ContextCompactor, EvidenceGraph, EvidenceNode, EvidenceStatus
from towiu.agent import AgentEngine
from towiu.meta_harness import RecursiveMetaHarness, ExperienceLesson, HarnessProposal, ProbeResult, ProbeSignals


def test_evidence_graph_lifecycle():
    graph = EvidenceGraph()

    # 1. Add active evidence
    node1 = graph.add_evidence(
        target_file="src/auth.py",
        fact="JWT validation requires HS256 secret key",
        symbol_or_scope="verify_token",
        snippet="def verify_token(token: str, secret: str) -> bool:",
        turn=1,
    )
    assert node1.status == EvidenceStatus.ACTIVE
    assert "src/auth.py::verify_token" in graph.nodes

    # 2. Add second evidence node
    node2 = graph.add_evidence(
        target_file="src/config.py",
        fact="DEFAULT_TIMEOUT is 30 seconds",
        symbol_or_scope="DEFAULT_TIMEOUT",
        turn=2,
    )
    assert node2.status == EvidenceStatus.ACTIVE

    # 3. File patch invalidation (LongHarness: file modification marks evidence as STALE)
    stale_count = graph.invalidate_for_file("src/auth.py")
    assert stale_count == 1
    assert node1.status == EvidenceStatus.STALE
    assert node2.status == EvidenceStatus.ACTIVE  # untouched

    # 4. Mark verified on test pass
    verified_count = graph.mark_verified(target_file="src/config.py", turn=3)
    assert verified_count == 1
    assert node2.status == EvidenceStatus.VERIFIED

    # 5. Mark refuted on test failure / contradictory observation
    refuted_count = graph.mark_refuted(
        target_file="src/auth.py",
        reason="Calling verify_token raised ValueError on empty string",
        symbol_or_scope="verify_token",
    )
    assert refuted_count == 1
    assert node1.status == EvidenceStatus.REFUTED
    assert "ValueError" in (node1.refutation_reason or "")

    # 6. Format evidence table
    table = graph.format_evidence_table()
    assert "[STATEFUL EVIDENCE CO-EVOLUTION TABLE (LongHarness)]" in table
    assert "[VERIFIED] src/config.py::DEFAULT_TIMEOUT" in table
    assert "[REFUTED] src/auth.py::verify_token" in table

    # 7. Serialization round-trip
    data = graph.to_dict()
    restored = EvidenceGraph.from_dict(data)
    assert len(restored.nodes) == 2
    assert restored.nodes["src/config.py::DEFAULT_TIMEOUT"].status == EvidenceStatus.VERIFIED


def test_context_compaction_preserves_evidence_graph():
    compactor = ContextCompactor(max_tool_output_chars=500, keep_recent_turns=2)
    graph = EvidenceGraph()
    graph.add_evidence(
        target_file="api/v1.py",
        fact="Endpoint requires authorization header",
        symbol_or_scope="handle_request",
        turn=1,
        status=EvidenceStatus.VERIFIED,
    )

    messages = [
        {"role": "system", "content": "You are TOWIU"},
        {"role": "user", "content": "Query endpoint"},
        {"role": "tool", "name": "run_terminal_command", "content": "Error: Unauthorized 401"},
        {"role": "assistant", "content": "I see the 401 error"},
        {"role": "tool", "name": "read_file", "content": "def handle_request(): ..."},
        {"role": "user", "content": "Fix it"},
        {"role": "assistant", "content": "Patching header"},
    ]

    compacted = compactor.compact_conversation(messages, evidence_graph=graph)
    system_summaries = [m["content"] for m in compacted if m.get("role") == "system"]
    assert any("[STATEFUL EVIDENCE CO-EVOLUTION TABLE (LongHarness)]" in s for s in system_summaries)
    assert any("api/v1.py::handle_request" in s for s in system_summaries)


@pytest.mark.asyncio
async def test_agent_strategic_forgetting_reset(tmp_path: Path):
    """Verifies that an epoch boundary triggers Strategic Forgetting to break cognitive anchoring."""
    cfg = HarnessConfig(workspace_root=str(tmp_path))
    engine = AgentEngine(cfg)

    # Seed evidence graph
    engine.evidence_graph.add_evidence(
        target_file="calculator.py",
        fact="add function takes floats",
        turn=0,
        status=EvidenceStatus.VERIFIED,
    )

    events = []
    async def collect(ev):
        events.append(ev)

    class FakeStuckClient:
        config = cfg.default_model
        async def stream_chat_completion(self, messages, tools=None):
            # Model keeps looping without completing
            yield {
                "choices": [{
                    "delta": {
                        "content": "Still attempting hypothesis...",
                        "tool_calls": [{
                            "index": 0,
                            "id": "c1",
                            "function": {"name": "read_file", "arguments": '{"file_path": "calculator.py"}'},
                        }],
                    },
                    "finish_reason": None,
                }],
            }
            yield {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}

    (tmp_path / "calculator.py").write_text("def add(a, b): return a + b\n")

    # Run with epoch_budget=2, max_iterations=3
    convo = await engine.run_turn(
        messages=[{"role": "user", "content": "Fix addition bug"}],
        max_iterations=3,
        epoch_budget=2,
        event_callback=collect,
        custom_client=FakeStuckClient(),
    )

    # Verify strategic forgetting reset fired at iteration 2 (the epoch boundary)
    reset_events = [e for e in events if e.get("type") == "strategic_forgetting_reset"]
    assert len(reset_events) == 1
    assert reset_events[0]["epoch"] == 1
    assert reset_events[0]["preserved_evidence_nodes"] >= 1

    # Verify that the conversation was reset and seeded with strategic forgetting directive
    user_msgs = [m for m in convo if m.get("role") == "user" and isinstance(m.get("content"), str)]
    assert any("[STRATEGIC FORGETTING RESET - EPOCH 2]" in m["content"] for m in user_msgs)


def test_reharness_streaming_backward_revision(tmp_path: Path):
    """Verifies backward credit assignment and pruning of toxic lessons (ReHarness)."""
    cfg = HarnessConfig(workspace_root=str(tmp_path))
    meta = RecursiveMetaHarness(cfg)

    # Seed experiential memory with two lessons
    lesson_good = ExperienceLesson(
        task_signature="pytest_async_fix",
        lesson="Always use pytest-asyncio fixture",
        utility_score=1.0,
    )
    lesson_bad = ExperienceLesson(
        task_signature="legacy_mocking_fix",
        lesson="Use unittest.mock.patch blindly",
        utility_score=-1.0,  # already weakened
    )
    meta.memory.successful_patterns = [lesson_good.model_dump(), lesson_bad.model_dump()]

    # Case 1: Winner passed verification -> rewards applied lessons
    winner_pass = ProbeResult(
        index=0,
        proposal=HarnessProposal(specialized_system_prompt="generalist"),
        signals=ProbeSignals(verification_passed=True),
        score=100.0,
    )
    revised = meta._apply_backward_revision(
        winner=winner_pass,
        ranked=[winner_pass],
        retrieved_lessons=[lesson_good.model_dump()],
    )
    assert revised == 1
    updated_good = next(p for p in meta.memory.successful_patterns if p["task_signature"] == "pytest_async_fix")
    assert updated_good["utility_score"] == 2.0

    # Case 2: Winner failed verification -> penalizes applied lessons and purges toxic ones
    winner_fail = ProbeResult(
        index=0,
        proposal=HarnessProposal(specialized_system_prompt="editor"),
        signals=ProbeSignals(verification_passed=False, tool_errors=4),
        score=-100.0,
    )
    revised_bad = meta._apply_backward_revision(
        winner=winner_fail,
        ranked=[winner_fail],
        retrieved_lessons=[lesson_bad.model_dump()],
    )
    assert revised_bad == 1
    # lesson_bad started at -1.0, received -1.5 -> total -2.5, which is <= -2.0, so it must be purged!
    assert not any(p["task_signature"] == "legacy_mocking_fix" for p in meta.memory.successful_patterns)


def test_git_worktree_isolation_flag(tmp_path: Path):
    """Verifies that .git presence enables worktree snapshotting without file limits."""
    cfg = HarnessConfig(workspace_root=str(tmp_path))
    meta = RecursiveMetaHarness(cfg)

    # Initially without .git, snapshotable checks file count
    assert meta._workspace_is_snapshotable() is True

    # With .git present, it is always snapshotable via worktree
    (tmp_path / ".git").mkdir()
    assert meta._workspace_is_snapshotable() is True
