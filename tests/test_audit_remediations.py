"""Regression tests for all critical/high bugs identified and fixed in the Dec-2026 full-stack audit."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from towiu.ast_editor import ASTCodeEditor
from towiu.checkpoints import WorkspaceCheckpoint
from towiu.config import HarnessConfig
from towiu.exec_world import DockerWorld, RemoteWorld
from towiu.memory import ContextCompactor, EvidenceGraph, EvidenceStatus
from towiu.repomap import RepoMapGenerator
from towiu.repro import ReproductionEngine
from towiu.tools import ToolRegistry


@pytest.mark.asyncio
async def test_remote_world_quotes_command_for_remote_shell(tmp_path: Path):
    """RemoteWorld must pass cd + command inside bash -lc argv, never unquoted local &&."""
    world = RemoteWorld(host="user@gpu-box", remote_cwd="/opt/repo")
    with patch("towiu.exec_world.HardenedProcessRunner.run_argv", new_callable=AsyncMock) as mock_run:
        mock_run.return_value = (0, "ok", "")
        ret, out, _ = await world.run("pytest -q && echo done", tmp_path, timeout_seconds=30)
        assert ret == 0 and out == "ok"
        argv = mock_run.call_args[0][0]
        assert argv[0] == "ssh"
        assert argv[-3:] == ["bash", "-lc", "cd /opt/repo && pytest -q && echo done"]


@pytest.mark.asyncio
async def test_docker_world_uses_argv_and_hardening_flags(tmp_path: Path):
    """DockerWorld must invoke docker via argv with security hardening flags (Windows-safe)."""
    world = DockerWorld(image="python:3.12-slim", network=False)
    with patch("towiu.exec_world.HardenedProcessRunner.run_argv", new_callable=AsyncMock) as mock_run:
        mock_run.return_value = (0, "hello", "")
        ret, out, _ = await world.run("echo hello", tmp_path, timeout_seconds=30)
        assert ret == 0 and out == "hello"
        argv = mock_run.call_args[0][0]
        assert argv[:3] == ["docker", "run", "--rm"]
        assert "--cap-drop=ALL" in argv
        assert "--security-opt=no-new-privileges" in argv
        assert "--pids-limit=256" in argv
        assert "--network" in argv and "none" in argv
        assert "$(id -u)" not in " ".join(argv)


@pytest.mark.asyncio
async def test_repro_engine_blocks_path_traversal(tmp_path: Path):
    """ReproductionEngine must reject paths escaping .pacy_repro."""
    repro = ReproductionEngine(tmp_path)
    with pytest.raises(PermissionError):
        await repro.register_repro_script("../escaped.py", "print('pwn')")

    status = await repro.execute_repro_script("../escaped.py")
    assert status.has_repro_script is False
    assert "Invalid reproduction script path" in status.output


def test_ast_editor_guards_syntax_empty_target_and_trailing_newline(tmp_path: Path):
    f = tmp_path / "sample.py"
    f.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

    # 1. Empty target must fail cleanly without prepending
    res_empty = ASTCodeEditor.replace_block_fuzzy(f, "   ", "BROKEN")
    assert not res_empty.success
    assert f.read_text(encoding="utf-8").startswith("def add")

    # 2. Syntax-breaking replacement must be rolled back
    res_bad = ASTCodeEditor.replace_block_fuzzy(f, "return a + b", "return a + (")
    assert not res_bad.success
    assert "SyntaxError" in (res_bad.error or "")
    assert "return a + b" in f.read_text(encoding="utf-8")

    # 3. Valid fuzzy replacement preserves trailing newline
    res_ok = ASTCodeEditor.replace_block_fuzzy(f, "return a + b", "    return a + b + 1")
    assert res_ok.success
    assert f.read_text(encoding="utf-8").endswith("\n")


def test_compactor_never_orphans_tool_messages():
    """compact_conversation must never leave a role='tool' message without its preceding assistant(tool_calls)."""
    compactor = ContextCompactor(keep_recent_turns=2)
    messages = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "task 1"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}],
        },
        {"role": "tool", "tool_call_id": "c1", "name": "read_file", "content": "file body"},
        {"role": "assistant", "content": "done 1"},
        {"role": "user", "content": "task 2"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [{"id": "c2", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}],
        },
        {"role": "tool", "tool_call_id": "c2", "name": "read_file", "content": "file body 2"},
        {"role": "assistant", "content": "done 2"},
    ]
    compacted = compactor.compact_conversation(messages)
    for idx, msg in enumerate(compacted):
        if msg.get("role") == "tool":
            assert idx > 0
            prev = compacted[idx - 1]
            assert prev.get("role") in ("assistant", "tool")
            if prev.get("role") == "assistant":
                assert prev.get("tool_calls")


def test_evidence_graph_segment_boundaries_and_windows_paths():
    graph = EvidenceGraph()
    graph.add_evidence("pkg/init.py", "defines init", status=EvidenceStatus.ACTIVE)
    graph.add_evidence("pkg/my_init.py", "defines my_init", status=EvidenceStatus.ACTIVE)

    # Invalidating init.py must NOT stale my_init.py
    count = graph.invalidate_for_file("init.py")
    assert count == 1
    statuses = {n.target_file: n.status for n in graph.nodes.values()}
    assert statuses["pkg/init.py"] == EvidenceStatus.STALE
    assert statuses["pkg/my_init.py"] == EvidenceStatus.ACTIVE

    # Windows backslash paths should verify cleanly
    verified = graph.mark_verified(target_file=r"pkg\my_init.py", turn=2)
    assert verified == 1


@pytest.mark.asyncio
async def test_tools_terminal_failure_and_binary_file_guard(tmp_path: Path):
    tools = ToolRegistry(tmp_path)

    # Non-zero exit code must produce success=False
    res_fail = await tools.execute("run_terminal_command", {"command": "python -c \"import sys; sys.exit(3)\""})
    assert res_fail.success is False
    assert "[Exit code: 3]" in res_fail.output

    # Binary file must be rejected cleanly
    bin_file = tmp_path / "data.bin"
    bin_file.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
    res_bin = await tools.execute("read_file", {"path": "data.bin"})
    assert res_bin.success is False
    assert "binary" in (res_bin.error or "").lower()

    # Directory must be rejected cleanly
    sub = tmp_path / "subdir"
    sub.mkdir()
    res_dir = await tools.execute("read_file", {"path": "subdir"})
    assert res_dir.success is False
    assert "directory" in (res_dir.error or "").lower()


def test_repomap_extracts_polyglot_symbols(tmp_path: Path):
    (tmp_path / "app.ts").write_text("export async function fetchUsers(id: string) {}\nexport interface User {}\n", encoding="utf-8")
    (tmp_path / "main.go").write_text("package main\nfunc HandleRequest(w int) {}\ntype Server struct{}\n", encoding="utf-8")
    (tmp_path / "lib.rs").write_text("pub async fn run_engine(x: i32) {}\npub struct Harness {}\n", encoding="utf-8")

    repomap = RepoMapGenerator(tmp_path).generate_map()
    assert "app.ts:" in repomap and "fetchUsers" in repomap
    assert "main.go:" in repomap and "HandleRequest" in repomap
    assert "lib.rs:" in repomap and "run_engine" in repomap


def test_checkpoint_snapshotable_ignores_git_and_venv(tmp_path: Path):
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    venv_dir = tmp_path / ".venv" / "lib"
    venv_dir.mkdir(parents=True)
    # Create a few ignored files to ensure ignored dirs don't interfere
    for i in range(5):
        (venv_dir / f"f{i}.py").write_text("pass\n", encoding="utf-8")
    cp = WorkspaceCheckpoint(tmp_path)
    assert cp._snapshotable() is True
    assert cp.maybe_capture(1.0) is True
    assert cp.best_path is not None and not (cp.best_path / ".venv").exists()


def test_server_rest_auth_secret_redaction_and_evals_endpoint(tmp_path: Path, monkeypatch):
    import towiu.server as srv

    monkeypatch.setattr(srv.config, "secret_token", "top-secret-token")
    monkeypatch.setattr(srv.config, "workspace_root", str(tmp_path))
    monkeypatch.setattr(srv.config.default_model, "api_key", "sk-real-key")

    client = TestClient(srv.app)

    # Unauthenticated access to /config and /evals/run must be rejected with 401
    assert client.get("/config").status_code == 401
    assert client.post("/evals/run", json={"suite": "control-plane"}).status_code == 401
    assert client.get("/auth/verify").status_code == 401

    headers = {"Authorization": "Bearer top-secret-token"}

    # Authenticated /auth/verify succeeds
    v = client.get("/auth/verify", headers=headers)
    assert v.status_code == 200
    assert v.json()["authenticated"] is True

    # Authenticated /config redacts secrets
    cfg = client.get("/config", headers=headers)
    assert cfg.status_code == 200
    body = cfg.json()
    assert body["secret_token"] == "***"
    assert body["default_model"]["api_key"] == "***"

    # Authenticated /evals/run runs real control-plane suite
    ev = client.post("/evals/run", json={"suite": "control-plane"}, headers=headers)
    assert ev.status_code == 200
    ev_data = ev.json()
    assert ev_data["total"] >= 1
    assert ev_data["pass_rate"] == 100.0

    # /git/discard-file blocks path traversal
    disc = client.post("/git/discard-file", json={"path": "../outside.txt"}, headers=headers)
    assert disc.status_code == 400

    # /user/settings works cleanly in local mode when authenticated
    us_get = client.get("/user/settings", headers=headers)
    assert us_get.status_code == 200
    assert us_get.json()["source"] == "local"
    us_put = client.put("/user/settings", json={"default_policy": "safe_coding"}, headers=headers)
    assert us_put.status_code == 200


@pytest.mark.asyncio
async def test_agent_multi_script_verification_preserves_failure_and_midflight_cancel(tmp_path: Path):
    from towiu.agent import AgentEngine

    repro = ReproductionEngine(tmp_path)
    await repro.register_repro_script("01_fail.py", "raise AssertionError('boom_first')")
    await repro.register_repro_script("02_pass.py", "print('second ok')")

    cfg = HarnessConfig(workspace_root=str(tmp_path))
    eng = AgentEngine(cfg, repro_engine=repro)
    verdict = await eng._verify_repro_scripts(None)
    assert verdict is False
    assert "boom_first" in eng._last_verification_output

    # Mid-flight cancel_event interrupts slow LLM stream immediately
    class SlowClient:
        config = cfg.default_model

        async def stream_chat_completion(self, messages, tools=None):
            await asyncio.sleep(5.0)
            yield {"choices": [{"delta": {"content": "never"}, "finish_reason": "stop"}]}

    cancel_ev = asyncio.Event()
    events = []

    async def cb(ev):
        events.append(ev)

    async def trigger_cancel():
        await asyncio.sleep(0.05)
        cancel_ev.set()

    asyncio.create_task(trigger_cancel())
    await eng.run_turn(
        [{"role": "user", "content": "hi"}],
        custom_client=SlowClient(),
        cancel_event=cancel_ev,
        event_callback=cb,
    )
    assert any(e.get("type") == "cancelled" for e in events)


@pytest.mark.asyncio
async def test_tools_media_path_traversal_blocked(tmp_path: Path):
    from towiu.config import MediaProviderConfig

    tools = ToolRegistry(tmp_path, media_config=MediaProviderConfig())
    res_img = await tools.execute("generate_image", {"prompt": "cat", "output_filename": "../evil.png"})
    assert res_img.success is False
    assert "security violation" in (res_img.error or "").lower()

    res_vid = await tools.execute("generate_video", {"prompt": "cat", "output_filename": "../evil.mp4"})
    assert res_vid.success is False
    assert "security violation" in (res_vid.error or "").lower()


def test_swarm_defaults_to_read_only_planner(tmp_path: Path):
    from towiu.permissions import AccessPolicy
    from towiu.swarm import MultiAgentSwarm

    swarm = MultiAgentSwarm(HarnessConfig(workspace_root=str(tmp_path)))
    assert swarm.engine.tools.policy.name == AccessPolicy.read_only().name


@pytest.mark.asyncio
async def test_meta_harness_adopt_propagates_deletions_and_rolls_back(tmp_path: Path):
    from towiu.meta_harness import HarnessProposal, ProbeResult, ProbeSignals, RecursiveMetaHarness

    live_dir = tmp_path / "live"
    live_dir.mkdir()
    (live_dir / "keep.py").write_text("x = 1\n", encoding="utf-8")
    (live_dir / "obsolete.py").write_text("old = True\n", encoding="utf-8")

    probe_dir = tmp_path / "probe"
    probe_dir.mkdir()
    (probe_dir / "keep.py").write_text("x = 2\n", encoding="utf-8")

    meta = RecursiveMetaHarness(HarnessConfig(workspace_root=str(live_dir)))
    winner = ProbeResult(
        index=0,
        proposal=HarnessProposal(name="p0", rationale="test", specialized_system_prompt="sys"),
        signals=ProbeSignals(verification_passed=True),
        workspace_path=str(probe_dir),
        isolation_mode="snapshot",
    )

    # First verify deletion propagates when held-out passes
    merge_ok = await meta._adopt_winner_workspace(winner, tmp_path / "run_ok")
    assert merge_ok["merged"] is True
    assert not (live_dir / "obsolete.py").exists()
    assert (live_dir / "keep.py").read_text(encoding="utf-8") == "x = 2\n"

    # Now add obsolete2.py and verify failing held-out restores both modified & deleted files
    (live_dir / "obsolete2.py").write_text("keep_me = True\n", encoding="utf-8")
    repro = ReproductionEngine(live_dir)
    await repro.register_repro_script("fail.py", "raise RuntimeError('heldout fail')")
    merge_rb = await meta._adopt_winner_workspace(winner, tmp_path / "run_rb")
    assert merge_rb["rolled_back"] is True
    assert (live_dir / "obsolete2.py").exists()


@pytest.mark.asyncio
async def test_swebench_docker_does_not_pollute_host_and_flags_infra_error(tmp_path: Path):
    from towiu.swebench_docker import SWEBenchDockerHarness, SWEBenchInstance

    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    harness = SWEBenchDockerHarness(HarnessConfig(workspace_root=str(tmp_path)))
    inst = SWEBenchInstance(
        instance_id="demo__1",
        repo="demo/repo",
        base_commit="HEAD",
        problem_statement="fix",
        fail_to_pass=["tests/test_x.py::test_a[1-2]"],
    )
    with patch("towiu.swebench_docker.HardenedProcessRunner.run_argv", new_callable=AsyncMock) as mock_run:
        mock_run.return_value = (127, "", "docker: command not found")
        summary = await harness._verify_in_container(inst, "diff --git a/app.py b/app.py\n")
        assert summary.infrastructure_error is True
        assert summary.resolved is False
        # Host workspace must not contain leaked .pacy_eval_* patch files
        assert not list(tmp_path.glob(".pacy_eval_*"))
