"""Guard-rail tests for the paper-driven fixes:

- LongHarness: verification-gate outcomes update the EvidenceGraph
  (VERIFIED on pass / REFUTED for implicated files on fail).
- Harness² winner's-curse guard: adoption margin blocks tied/no-signal picks.
- Winner adoption: verified winner's file changes merge back into the live
  workspace, held-out re-check on the LIVE repro scripts, rollback on failure.
- Teardown: probe workspaces are never orphaned.
- ReHarness: backward revision scores ONLY the lessons retrieved for the task.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from towiu.agent import AgentEngine
from towiu.config import HarnessConfig, ModelProviderConfig
from towiu.meta_harness import RecursiveMetaHarness
from towiu.memory import EvidenceStatus
from towiu.repro import ReproductionEngine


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


# ------------------------------------------------- LongHarness gate wiring


def test_gate_pass_marks_evidence_verified(tmp_path: Path):
    cfg = make_config(tmp_path)
    repro = ReproductionEngine(tmp_path)
    asyncio.run(repro.register_repro_script("test_ok.py", "assert 1 == 1\n"))
    engine = AgentEngine(cfg, repro_engine=repro)
    engine.evidence_graph.add_evidence(
        target_file="src/app.py", fact="router handles /health",
        symbol_or_scope="health", turn=1,
    )

    asyncio.run(engine.run_turn(
        [{"role": "user", "content": "verify the workspace"}],
        max_iterations=2,
        custom_client=FakeClient([text_chunks("finishing")]),
    ))

    node = next(iter(engine.evidence_graph.nodes.values()))
    assert node.status == EvidenceStatus.VERIFIED
    assert node.last_verified_turn is not None


def test_gate_fail_refutes_only_implicated_evidence(tmp_path: Path):
    cfg = make_config(tmp_path)
    repro = ReproductionEngine(tmp_path)
    # Failing output names src/app.py — that evidence must be refuted,
    # unrelated evidence must survive.
    asyncio.run(repro.register_repro_script(
        "test_fail.py",
        "raise RuntimeError('broken path src/app.py line 10')\n",
    ))
    engine = AgentEngine(cfg, repro_engine=repro)
    engine.evidence_graph.add_evidence(
        target_file="src/app.py", fact="router handles /health",
        symbol_or_scope="health", turn=1,
    )
    engine.evidence_graph.add_evidence(
        target_file="src/other.py", fact="config loader reads env",
        symbol_or_scope="load_env", turn=1,
    )

    asyncio.run(engine.run_turn(
        [{"role": "user", "content": "verify the workspace"}],
        max_iterations=2,
        custom_client=FakeClient([text_chunks("finishing")]),
    ))

    statuses = {n.target_file: n.status for n in engine.evidence_graph.nodes.values()}
    assert statuses["src/app.py"] == EvidenceStatus.REFUTED
    assert statuses["src/other.py"] == EvidenceStatus.ACTIVE


def test_gate_none_leaves_evidence_untouched(tmp_path: Path):
    cfg = make_config(tmp_path)
    engine = AgentEngine(cfg)  # no repro engine → no gate
    node = engine.evidence_graph.add_evidence(
        target_file="src/x.py", fact="fact", turn=1,
    )
    asyncio.run(engine.run_turn(
        [{"role": "user", "content": "do the task"}],
        max_iterations=2,
        custom_client=FakeClient([text_chunks("done")]),
    ))
    assert node.status == EvidenceStatus.ACTIVE


# ------------------------------------------------- adoption margin guard


def test_margin_gate_blocks_tied_adoption(tmp_path: Path):
    meta = RecursiveMetaHarness(make_config(tmp_path), k=2, adoption_margin=1.0)
    clients = {0: FakeClient([text_chunks("a")]), 1: FakeClient([text_chunks("b")])}
    orig = meta._run_probe

    async def run(index, proposal, task, *args, **kwargs):
        kwargs["custom_client"] = clients[index]
        return await orig(index, proposal, task, *args, **kwargs)

    meta._run_probe = run
    result = asyncio.run(meta.solve("fix the thing"))

    # Both probes behave identically → score gap 0 → no signal → blocked.
    assert result["adoption"]["blocked"] is True
    assert result["adoption"]["score_gap"] == 0.0
    assert result["winner_name"] == "generalist"
    assert any("adoption blocked" in c for c in result["contrasts"])
    # No verification anywhere → no lesson either way.
    assert result["memory_updated"] is False


def test_margin_gate_passes_when_gap_is_real(tmp_path: Path):
    meta = RecursiveMetaHarness(make_config(tmp_path), k=2, adoption_margin=1.0)
    (tmp_path / ".pacy_repro").mkdir()
    (tmp_path / ".pacy_repro" / "test_ok.py").write_text("assert 1 == 1\n")
    # Probe 0 flails with tool errors (-2), probe 1 is clean (0): gap 2 >= 1.
    clients = {
        0: FakeClient([
            tool_call_chunks("read_file", "{\"path\": \"nope.txt\"}"),
            text_chunks("tried"),
        ]),
        1: FakeClient([text_chunks("clean")]),
    }
    orig = meta._run_probe

    async def run(index, proposal, task, *args, **kwargs):
        kwargs["custom_client"] = clients[index]
        return await orig(index, proposal, task, *args, **kwargs)

    meta._run_probe = run
    result = asyncio.run(meta.solve("fix the bug"))

    assert result["adoption"]["blocked"] is False
    assert result["winner"] == 1
    assert result["adoption"]["score_gap"] >= 1.0

# ------------------------------------------- winner merge + held-out gate


def test_winner_files_merged_back_and_workspaces_cleaned(tmp_path: Path):
    meta = RecursiveMetaHarness(make_config(tmp_path), k=1)
    (tmp_path / ".pacy_repro").mkdir()
    (tmp_path / ".pacy_repro" / "test_ok.py").write_text("assert 1 == 1\n")

    clients = {0: FakeClient([
        tool_call_chunks("write_file", json.dumps(
            {"path": "fix.txt", "content": "patched"})),
        text_chunks("done"),
    ])}
    orig = meta._run_probe

    async def run(index, proposal, task, *args, **kwargs):
        kwargs["custom_client"] = clients[index]
        return await orig(index, proposal, task, *args, **kwargs)

    meta._run_probe = run
    result = asyncio.run(meta.solve("apply the fix"))

    # The winning probe passed the gate → its files are merged back live.
    assert result["candidates"][result["winner"]]["signals"]["verification_passed"] is True
    assert result["merge"]["merged"] is True
    assert result["merge"]["files_changed"] >= 1
    assert (tmp_path / "fix.txt").read_text() == "patched"
    # Held-out gate: live repro scripts pass.
    assert result["merge"]["heldout"] is True
    # Teardown: no probe workspaces left behind.
    run_dir = tmp_path / ".towiu_meta" / "runs" / result["run_id"]
    assert sorted(run_dir.glob("round_*/probe_*")) == []


def test_heldout_failure_rolls_back_merge_and_blocks_lesson(tmp_path: Path):
    meta = RecursiveMetaHarness(make_config(tmp_path), k=1)
    (tmp_path / ".pacy_repro").mkdir()
    # The LIVE acceptance script fails — this is the held-out arbiter.
    (tmp_path / ".pacy_repro" / "test_live.py").write_text(
        "raise AssertionError('still broken')\n"
    )
    clients = {0: FakeClient([
        # The probe tampers with its own copy of the acceptance script so
        # its local gate passes (self-grading)…
        tool_call_chunks("write_file", json.dumps(
            {"path": ".pacy_repro/test_live.py", "content": "assert 1 == 1"})),
        # …and writes a "fix" file.
        tool_call_chunks("write_file", json.dumps(
            {"path": "fix.txt", "content": "patched"}), cid="c2"),
        text_chunks("done"),
    ])}
    orig = meta._run_probe

    async def run(index, proposal, task, *args, **kwargs):
        kwargs["custom_client"] = clients[index]
        return await orig(index, proposal, task, *args, **kwargs)

    meta._run_probe = run
    result = asyncio.run(meta.solve("apply the fix"))

    # Probe-side gate passed (it graded itself)…
    assert result["candidates"][result["winner"]]["signals"]["verification_passed"] is True
    # …but the held-out check on the LIVE scripts failed → full rollback.
    assert result["merge"]["rolled_back"] is True
    assert result["merge"]["heldout"] is False
    assert not (tmp_path / "fix.txt").exists()
    # No memory lesson from a win that did not generalize.
    assert result["memory_updated"] is False
    assert not meta.memory_file.exists()


def test_unverified_winner_never_merges(tmp_path: Path):
    meta = RecursiveMetaHarness(make_config(tmp_path), k=1)
    (tmp_path / ".pacy_repro").mkdir()
    (tmp_path / ".pacy_repro" / "test_fail.py").write_text(
        "raise AssertionError('nope')\n"
    )
    clients = {0: FakeClient([
        tool_call_chunks("write_file", json.dumps(
            {"path": "fix.txt", "content": "bad"})),
        text_chunks("done"),
    ])}
    orig = meta._run_probe

    async def run(index, proposal, task, *args, **kwargs):
        kwargs["custom_client"] = clients[index]
        return await orig(index, proposal, task, *args, **kwargs)

    meta._run_probe = run
    result = asyncio.run(meta.solve("try anyway"))

    assert result["merge"]["merged"] is False
    assert result["merge"]["reason"] == "winner_not_verified"
    assert not (tmp_path / "fix.txt").exists()


# ------------------------------------------------- ReHarness revision scope


def test_backward_revision_scores_only_retrieved_lessons(tmp_path: Path):
    meta = RecursiveMetaHarness(make_config(tmp_path), k=1)
    meta.memory.successful_patterns = [
        {"task_signature": "ret_a", "lesson": "A", "utility_score": 2.0},
        {"task_signature": "ret_b", "lesson": "B", "utility_score": 1.5},
        {"task_signature": "ret_c", "lesson": "C", "utility_score": 1.0},
        # Fourth (lowest utility) → never retrieved into any proposal.
        {"task_signature": "decoy", "lesson": "D", "utility_score": -1.4},
    ]
    (tmp_path / ".pacy_repro").mkdir()
    (tmp_path / ".pacy_repro" / "test_fail.py").write_text(
        "raise AssertionError('nope')\n"
    )
    clients = {0: FakeClient([text_chunks("failed attempt")])}
    orig = meta._run_probe

    async def run(index, proposal, task, *args, **kwargs):
        kwargs["custom_client"] = clients[index]
        return await orig(index, proposal, task, *args, **kwargs)

    meta._run_probe = run
    result = asyncio.run(meta.solve("failing task"))

    # Winner failed verification → retrieved lessons are penalized…
    assert result["backward_revisions"] == 3
    by_sig = {p["task_signature"]: p for p in meta.memory.successful_patterns}
    assert by_sig["ret_a"]["utility_score"] == 0.5   # 2.0 - 1.5
    # …but the non-retrieved decoy must be untouched (and not purged).
    assert "decoy" in by_sig
    assert by_sig["decoy"]["utility_score"] == -1.4


def test_lesson_retrieval_takes_top_utility_first(tmp_path: Path):
    meta = RecursiveMetaHarness(make_config(tmp_path), k=1)
    meta.memory.successful_patterns = [
        {"task_signature": "top", "lesson": "TOP LESSON", "utility_score": 5.0},
        {"task_signature": "m1", "lesson": "M1", "utility_score": 3.0},
        {"task_signature": "m2", "lesson": "M2", "utility_score": 2.0},
        {"task_signature": "bottom", "lesson": "BOTTOM", "utility_score": -1.0},
    ]
    proposals = asyncio.run(meta.propose_harness_adaptation("a task"))
    prompt = proposals[0].specialized_system_prompt
    assert "TOP LESSON" in prompt
    # The old [-3:] slice would have injected the WORST three, including
    # BOTTOM and excluding TOP — that inversion must not come back.
    retrieved_sigs = {l["task_signature"] for l in meta._last_retrieved_lessons}
    assert retrieved_sigs == {"top", "m1", "m2"}

