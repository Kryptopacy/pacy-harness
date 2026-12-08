"""Tests for the Harness² Propose–Probe–Compose meta-harness."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from towiu.config import HarnessConfig, ModelProviderConfig
from towiu.meta_harness import RecursiveMetaHarness, _default_generalist


def make_config(tmp_path: Path) -> HarnessConfig:
    return HarnessConfig(
        workspace_root=str(tmp_path),
        default_model=ModelProviderConfig(context_window=8192, max_tokens=512),
    )


class FakeClient:
    """Scripted streaming client: yields canned turns per invocation."""

    config = ModelProviderConfig()

    def __init__(self, script: list):
        # script: list of turns; each turn is a list of stream chunks
        self.script = list(script)
        self.calls = 0

    async def stream_chat_completion(self, messages, tools=None):
        if not self.script:
            yield {"choices": [{"delta": {"content": "done"}, "finish_reason": "stop"}]}
            return
        chunks = self.script.pop(0)
        self.calls += 1
        for c in chunks:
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


class TestPropose:
    def test_generalist_always_present(self, tmp_path):
        meta = RecursiveMetaHarness(make_config(tmp_path), k=3)
        proposals = asyncio.run(meta.propose_harness_adaptation("fix the login bug"))
        assert len(proposals) == 3
        assert proposals[0].name == "generalist"
        assert all("read_file" in p.recommended_tools for p in proposals)
        # Prior lessons must shape the generalist prompt
        meta.memory.successful_patterns.append({"lesson": "write repro first", "task_signature": "bug X"})
        proposals2 = asyncio.run(meta.propose_harness_adaptation("fix the login bug"))
        assert "write repro first" in proposals2[0].specialized_system_prompt


class TestProbeCompose:
    def _solve_with_scripts(self, tmp_path):
        """Register a repro script in the workspace so probes face a real gate."""
        meta = RecursiveMetaHarness(make_config(tmp_path), k=2)
        repro_dir = tmp_path / ".pacy_repro"
        repro_dir.mkdir(parents=True, exist_ok=True)
        return meta

    def test_verified_candidate_wins_and_records_lesson(self, tmp_path):
        meta = RecursiveMetaHarness(make_config(tmp_path), k=2)
        # A passing repro script in the workspace: any candidate that leaves
        # the workspace intact passes the gate.
        repro_dir = tmp_path / ".pacy_repro"
        repro_dir.mkdir(parents=True, exist_ok=True)
        (repro_dir / "test_ok.py").write_text("assert 1 == 1\n")

        # Candidate 0: flails with tool errors; candidate 1: clean pass.
        # (Both get the same scripted client behavior per probe index via
        # separate FakeClients — the harness creates engines per probe, so we
        # inject the client per-probe through a factory on the meta object.)
        clients = {
            0: FakeClient([tool_call_chunks("read_file", "{\"path\": \"nope.txt\"}"), text_chunks("tried")]),
            1: FakeClient([text_chunks("done cleanly")]),
        }

        orig_run_probe = meta._run_probe

        async def run_probe_with_client(index, *args, **kwargs):
            kwargs["custom_client"] = clients[index]
            return await orig_run_probe(index, *args, **kwargs)

        meta._run_probe = run_probe_with_client

        result = asyncio.run(meta.solve("fix the bug"))
        assert result["winner"] == 1
        assert result["winner_name"] == "generalist" or result["winner_name"]
        assert result["memory_updated"] is True
        assert any("verification" in c for c in result["contrasts"])
        # Lesson persisted with evidence
        memory = json.loads(meta.memory_file.read_text(encoding="utf-8"))
        assert memory["successful_patterns"][-1]["evidence"][0]["verification_passed"] is True

    def test_failed_verification_records_no_lesson(self, tmp_path):
        meta = RecursiveMetaHarness(make_config(tmp_path), k=2)
        repro_dir = tmp_path / ".pacy_repro"
        repro_dir.mkdir(parents=True, exist_ok=True)
        (repro_dir / "test_fail.py").write_text("raise AssertionError('still broken')\n")

        clients = {
            0: FakeClient([text_chunks("claiming done")]),
            1: FakeClient([text_chunks("also done")]),
        }
        orig_run_probe = meta._run_probe

        async def run_probe_with_client(index, *args, **kwargs):
            kwargs["custom_client"] = clients[index]
            return await orig_run_probe(index, *args, **kwargs)

        meta._run_probe = run_probe_with_client

        result = asyncio.run(meta.solve("fix the unfixable"))
        assert result["memory_updated"] is False
        assert not meta.memory_file.exists()  # nothing recorded

    def test_probe_isolation_snapshots_workspace(self, tmp_path):
        meta = RecursiveMetaHarness(make_config(tmp_path), k=2)
        (tmp_path / "real_file.txt").write_text("precious")
        clients = {
            0: FakeClient([text_chunks("a")]),
            1: FakeClient([text_chunks("b")]),
        }
        orig_run_probe = meta._run_probe
        seen_probe_workspaces = []

        async def run_probe_with_client(index, *args, **kwargs):
            kwargs["custom_client"] = clients[index]
            out = await orig_run_probe(index, *args, **kwargs)
            # Record isolation mid-run (it is torn down after solve()).
            if out.workspace_path:
                ws = Path(out.workspace_path)
                seen_probe_workspaces.append((ws / "real_file.txt").exists())
            return out

        meta._run_probe = run_probe_with_client

        result = asyncio.run(meta.solve("inspect the repo"))
        assert result["isolated_probes"] is True
        # Probes ran in isolated snapshots containing the workspace files...
        assert len(seen_probe_workspaces) == 2
        assert all(seen_probe_workspaces)
        run_dir = tmp_path / ".towiu_meta" / "runs" / result["run_id"]
        # ...but solve() tears every probe workspace down after adoption —
        # no orphaned snapshot dirs are left behind.
        assert sorted(run_dir.glob("round_*/probe_*")) == []
        # ...and the live workspace is untouched by probe scratch work
        assert (tmp_path / "real_file.txt").read_text() == "precious"

    def test_tool_error_contrast(self, tmp_path):
        meta = RecursiveMetaHarness(make_config(tmp_path), k=2)
        clients = {
            0: FakeClient([
                tool_call_chunks("read_file", "{\"path\": \"missing.txt\"}"),
                tool_call_chunks("read_file", "{\"path\": \"also-missing.txt\"}", "c2"),
                text_chunks("struggled"),
            ]),
            1: FakeClient([text_chunks("smooth")]),
        }
        orig_run_probe = meta._run_probe

        async def run_probe_with_client(index, *args, **kwargs):
            kwargs["custom_client"] = clients[index]
            return await orig_run_probe(index, *args, **kwargs)

        meta._run_probe = run_probe_with_client

        result = asyncio.run(meta.solve("explore"))
        # No repro scripts → verification n/a; fewer tool errors wins
        winner = result["candidates"][result["winner"]]
        assert winner["signals"]["tool_errors"] == 0
        assert any("tool errors" in c for c in result["contrasts"])


class TestSequentialRefine:
    def test_refine_rounds_emit_stage_and_carry_seed(self, tmp_path):
        meta = RecursiveMetaHarness(make_config(tmp_path), k=2)
        clients = {
            0: FakeClient([text_chunks("round0 probe0")]),
            1: FakeClient([text_chunks("round0 probe1")]),
        }
        orig_run_probe = meta._run_probe
        captured_prompts = []

        async def run_probe_with_client(index, proposal, task, *args, **kwargs):
            captured_prompts.append(proposal.specialized_system_prompt)
            kwargs["custom_client"] = clients[index]
            return await orig_run_probe(index, proposal, task, *args, **kwargs)

        meta._run_probe = run_probe_with_client

        events = []

        async def cb(ev):
            events.append(ev)

        result = asyncio.run(meta.solve("fix the thing", event_callback=cb,
                                        sequential_refine=True, refine_rounds=2))

        assert result["rounds"] == 2
        assert any(e.get("stage") == "refine" for e in events)
        compose_rounds = [e for e in events if e.get("stage") == "compose"]
        assert len(compose_rounds) == 2
        # Round 2's generalist prompt was seeded with prior-round evidence
        round2_prompts = captured_prompts[len(captured_prompts) // 2:]
        assert any("[REFINEMENT FROM PRIOR ROUND" in p for p in round2_prompts)

    def test_single_round_by_default(self, tmp_path):
        meta = RecursiveMetaHarness(make_config(tmp_path), k=1)
        clients = {0: FakeClient([text_chunks("x")])}
        orig = meta._run_probe

        async def rp(index, proposal, task, *args, **kwargs):
            kwargs["custom_client"] = clients[index]
            return await orig(index, proposal, task, *args, **kwargs)

        meta._run_probe = rp
        result = asyncio.run(meta.solve("do it"))
        assert result["rounds"] == 1


class TestCompactionThreshold:
    def test_threshold_config_drives_budget(self, tmp_path):
        # Large window so the threshold, not completion headroom, binds.
        from towiu.agent import AgentEngine
        cfg = make_config(tmp_path)
        cfg.default_model.context_window = 128000
        cfg.default_model.max_tokens = 4096
        cfg.compaction_threshold = 0.5
        budget_half = AgentEngine(cfg)._token_budget(cfg.default_model)

        cfg2 = make_config(tmp_path)
        cfg2.default_model.context_window = 128000
        cfg2.default_model.max_tokens = 4096
        cfg2.compaction_threshold = 0.9
        budget_ninety = AgentEngine(cfg2)._token_budget(cfg2.default_model)

        assert budget_half < budget_ninety

    def test_threshold_never_exceeds_completion_headroom(self, tmp_path):
        from towiu.agent import AgentEngine
        cfg = make_config(tmp_path)
        cfg.default_model.context_window = 128000
        cfg.default_model.max_tokens = 4096
        cfg.compaction_threshold = 0.99
        engine = AgentEngine(cfg)
        budget = engine._token_budget(cfg.default_model)
        assert budget <= cfg.default_model.context_window - cfg.default_model.max_tokens - 4096

    def test_tiny_window_floors_budget(self, tmp_path):
        # A degenerate config must still yield a usable, non-negative budget.
        from towiu.agent import AgentEngine
        cfg = make_config(tmp_path)
        cfg.default_model.context_window = 8192
        cfg.default_model.max_tokens = 7000
        cfg.compaction_threshold = 0.99
        budget = AgentEngine(cfg)._token_budget(cfg.default_model)
        assert budget == 2048
