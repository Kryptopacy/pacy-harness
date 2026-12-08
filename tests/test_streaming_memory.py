"""Tests for the second backlog of paper-driven upgrades:

- Forgetting: epoch resets restore the BEST checkpointed workspace state
  (not the current degraded one).
- ReHarness: normal-path runs retrieve lessons by task similarity and
  revise only those lessons from the run outcome.
- LongHarness: re-reading a file re-opens STALE evidence; pytest FAILED
  lines become evidence nodes.
- GitSwarm/Agentic Scientist: the swarm fans out parallel verified workers,
  merges the winner, and retains failed attempts as citable summaries.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from towiu.agent import AgentEngine
from towiu.config import HarnessConfig, ModelProviderConfig
from towiu.memory import (
    EvidenceStatus,
    ExperientialMemoryStore,
    lesson_similarity,
)
from towiu.permissions import AccessPolicy
from towiu.repro import ReproductionEngine
from towiu.swarm import MultiAgentSwarm
from towiu.meta_harness import RecursiveMetaHarness


def make_config(tmp_path: Path) -> HarnessConfig:
    return HarnessConfig(
        workspace_root=str(tmp_path),
        default_model=ModelProviderConfig(context_window=8192, max_tokens=512),
    )


class FakeClient:
    """Scripted streaming client: yields one canned turn per invocation."""

    config = ModelProviderConfig()

    def __init__(self, script=None):
        self.script = list(script or [])

    async def stream_chat_completion(self, messages, tools=None):
        if not self.script:
            yield {"choices": [{"delta": {"content": "done"}, "finish_reason": "stop"}]}
            return
        for c in self.script.pop(0):
            yield c


def tool_call_chunks(name: str, arguments: str, cid: str = "c1"):
    return [
        {"choices": [{"delta": {"tool_calls": [
            {"index": 0, "id": cid, "function": {"name": name, "arguments": arguments}}
        ]}, "finish_reason": None}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
    ]


def text_chunks(text: str):
    return [{"choices": [{"delta": {"content": text}, "finish_reason": "stop"}]}]


# ------------------------------------------------------ Forgetting paper


def test_epoch_reset_restores_best_checkpoint(tmp_path: Path):
    cfg = make_config(tmp_path)
    engine = AgentEngine(cfg)

    # Timeline (epoch_budget=2, max_iterations=5):
    #   iter0: write v1 | iter1: harmless tool call
    #   iter2: BOUNDARY (capture v1, restore no-op) | harmless tool call
    #   iter3: overwrite with v2 (degraded state)
    #   iter4: BOUNDARY (v2 does not beat v1 -> restore v1) | final text
    script = [
        tool_call_chunks("write_file", json.dumps(
            {"path": "state.txt", "content": "v1"})),
        tool_call_chunks("list_directory", "{}"),
        tool_call_chunks("list_directory", "{}"),
        tool_call_chunks("write_file", json.dumps(
            {"path": "state.txt", "content": "v2"}), cid="c2"),
        text_chunks("finished"),
    ]
    events = []

    async def cb(ev):
        events.append(ev)

    asyncio.run(engine.run_turn(
        [{"role": "user", "content": "keep iterating"}],
        max_iterations=5,
        epoch_budget=2,
        custom_client=FakeClient(script),
        event_callback=cb,
    ))

    resets = [e for e in events if e.get("type") == "strategic_forgetting_reset"]
    assert len(resets) == 2
    assert all(r["restored_best_checkpoint"] for r in resets)
    # The degraded v2 state lost to the earlier v1 checkpoint (score tie
    # keeps the established best), so the workspace ends at v1.
    assert (tmp_path / "state.txt").read_text() == "v1"


def test_checkpoint_capture_ignores_verification_arbiter(tmp_path: Path):
    """Checkpoints must never capture .pacy_repro — the live scripts stay
    the arbiter and cannot be rewound by the agent under test."""
    from towiu.checkpoints import WorkspaceCheckpoint

    (tmp_path / ".pacy_repro").mkdir()
    (tmp_path / ".pacy_repro" / "test_live.py").write_text("raise AssertionError()\n")
    (tmp_path / "code.py").write_text("x = 1\n")

    cp = WorkspaceCheckpoint(tmp_path)
    assert cp.maybe_capture(score=1.0) is True
    assert not (cp.best_path / ".pacy_repro").exists()
    assert (cp.best_path / "code.py").exists()

    # Rewind the workspace, then restore: code comes back, repro untouched.
    (tmp_path / "code.py").write_text("x = 2\n")
    (tmp_path / ".pacy_repro" / "test_live.py").write_text("assert 1 == 1\n")
    assert cp.restore_best() is True
    assert (tmp_path / "code.py").read_text() == "x = 1\n"
    assert (tmp_path / ".pacy_repro" / "test_live.py").read_text() == "assert 1 == 1\n"

# ------------------------------------------------------ ReHarness paper


def test_lessons_injected_and_revised_on_normal_path(tmp_path: Path):
    cfg = make_config(tmp_path)
    store = ExperientialMemoryStore.for_workspace(tmp_path)
    store.memory.successful_patterns = [
        {"task_signature": "pytest_fixture",
         "lesson": "use pytest asyncio fixture for async tests",
         "utility_score": 2.0},
        {"task_signature": "generic_a", "lesson": "GENERAL ALPHA approach",
         "utility_score": 3.0},
        {"task_signature": "generic_b", "lesson": "GENERAL BETA approach",
         "utility_score": 2.5},
        {"task_signature": "decoy", "lesson": "redis cache invalidation ttl",
         "utility_score": 1.0},
    ]
    store._save()

    repro = ReproductionEngine(tmp_path)
    asyncio.run(repro.register_repro_script(
        "test_fail.py", "raise AssertionError('still broken')\n"))
    # Fresh store instance proves the bank round-trips through disk.
    engine = AgentEngine(
        cfg, repro_engine=repro,
        memory_store=ExperientialMemoryStore.for_workspace(tmp_path),
    )
    events = []

    async def cb(ev):
        events.append(ev)

    convo = asyncio.run(engine.run_turn(
        [{"role": "user", "content": "fix the pytest asyncio fixture issue"}],
        max_iterations=2,
        custom_client=FakeClient([text_chunks("attempt and fail")]),
        event_callback=cb,
    ))

    # Injection: the retrieved lessons appear in the conversation.
    lesson_msgs = [
        m for m in convo
        if m.get("role") == "system"
        and isinstance(m.get("content"), str)
        and "[LESSONS FROM PRIOR TASKS" in m["content"]
    ]
    assert lesson_msgs
    assert "use pytest asyncio fixture" in lesson_msgs[0]["content"]

    # Revision: the failing gate penalized ONLY the retrieved set.
    revised_events = [e for e in events if e.get("type") == "backward_revision"]
    assert revised_events and revised_events[0]["delta"] == -1.5
    assert revised_events[0]["revised_lessons"] == 3

    fresh = ExperientialMemoryStore.for_workspace(tmp_path)
    by_sig = {p["task_signature"]: p for p in fresh.memory.successful_patterns}
    assert by_sig["pytest_fixture"]["utility_score"] == 0.5   # 2.0 - 1.5
    assert by_sig["generic_a"]["utility_score"] == 1.5
    assert by_sig["decoy"]["utility_score"] == 1.0            # untouched
    assert by_sig["decoy"].get("retrieval_count", 0) == 0


def test_store_retrieval_blends_similarity(tmp_path: Path):
    store = ExperientialMemoryStore(tmp_path / "mem.json")
    store.memory.successful_patterns = [
        {"task_signature": "docker_build_fail",
         "lesson": "docker build fails on missing lockfile", "utility_score": 1.0},
        {"task_signature": "sql_migration",
         "lesson": "alembic sql migration ordering", "utility_score": 1.2},
    ]
    got = store.retrieve("docker build fails in ci with lockfile", top_k=1)
    # Utility alone would rank sql_migration first (1.2 > 1.0); the strong
    # task overlap flips it — retrieval must surface RELATED lessons.
    assert got[0]["task_signature"] == "docker_build_fail"

    assert lesson_similarity(
        {"lesson": "docker build fails on missing lockfile"},
        "docker build fails in ci",
    ) > 0.3
    assert lesson_similarity({"lesson": "abc"}, "") == 0.0


# ------------------------------------------------------ LongHarness paper


def test_stale_evidence_reopened_on_reread(tmp_path: Path):
    cfg = make_config(tmp_path)
    (tmp_path / "src_mod.py").write_text("def handler():\n    pass\n")
    engine = AgentEngine(cfg)
    node = engine.evidence_graph.add_evidence(
        target_file="src_mod.py", fact="handler exists",
        symbol_or_scope="handler", turn=1,
    )
    engine.evidence_graph.invalidate_for_file("src_mod.py")
    assert node.status == EvidenceStatus.STALE

    events = []

    async def cb(ev):
        events.append(ev)

    asyncio.run(engine.run_turn(
        [{"role": "user", "content": "re-read the module"}],
        max_iterations=2,
        custom_client=FakeClient([
            tool_call_chunks("read_file", json.dumps({"path": "src_mod.py"})),
            text_chunks("ok"),
        ]),
        event_callback=cb,
    ))

    assert node.status == EvidenceStatus.ACTIVE
    assert any(e.get("type") == "evidence_refreshed" for e in events)


def test_pytest_failures_become_evidence_nodes(tmp_path: Path):
    cfg = make_config(tmp_path)
    engine = AgentEngine(cfg, policy=AccessPolicy.full_access())

    asyncio.run(engine.run_turn(
        [{"role": "user", "content": "run the tests"}],
        max_iterations=2,
        custom_client=FakeClient([
            tool_call_chunks("run_terminal_command", json.dumps(
                {"command": "echo FAILED tests/test_math.py::test_add_broken"})),
            text_chunks("saw the failure"),
        ]),
    ))

    facts = [n.fact for n in engine.evidence_graph.nodes.values()]
    assert any("test_add_broken" in f for f in facts)


# ------------------------------------ GitSwarm / Agentic Scientist paper


def test_swarm_parallel_verified_merge(tmp_path: Path, monkeypatch):
    cfg = make_config(tmp_path)
    (tmp_path / ".pacy_repro").mkdir()
    (tmp_path / ".pacy_repro" / "test_ok.py").write_text("assert 1 == 1\n")

    class ScriptedEngine:
        """Duck-typed engine for the Architect/Navigator/Critic stages."""

        def __init__(self):
            self.calls = 0

        async def run_turn(self, messages, **kwargs):
            self.calls += 1
            return [{"role": "assistant", "content": f"stage-{self.calls} output"}]

    workers_clients = {
        0: FakeClient([
            tool_call_chunks("write_file", json.dumps(
                {"path": "fix.txt", "content": "patched"})),
            text_chunks("worker0 done"),
        ]),
        1: FakeClient([text_chunks("worker1 found nothing")]),
        2: FakeClient([text_chunks("worker2 found nothing")]),
    }
    orig = RecursiveMetaHarness._run_probe

    async def run_probe(self_, index, proposal, task, *args, **kwargs):
        kwargs["custom_client"] = workers_clients[index]
        return await orig(self_, index, proposal, task, *args, **kwargs)

    monkeypatch.setattr(RecursiveMetaHarness, "_run_probe", run_probe)

    swarm = MultiAgentSwarm(cfg, workers=3, engine=ScriptedEngine())
    result = asyncio.run(swarm.execute_swarm_task("apply the fix"))

    assert result["status"] == "completed"
    assert result["workers"] == 3
    # The verified winner's changes merged into the live workspace.
    assert result["merge"]["merged"] is True
    assert (tmp_path / "fix.txt").read_text() == "patched"
    # Failed workers are retained as citable summaries (GitSwarm).
    assert len(result["failed_candidates"]) == 2
    assert all("worker" in c and "final_message" in c for c in result["failed_candidates"])
    assert result["final_summary"].startswith("stage-")

