"""Automated pytest test suite executing the 2026 Harness and Control Plane evaluations."""

import pytest
from pathlib import Path
from towiu.eval_benchmarks import (
    run_hil_bench_eval,
    run_blast_radius_eval,
    run_tau_steerability_eval,
    run_repro_and_ast_eval,
    run_worktree_isolation_eval,
)


def test_hil_bench_judgment_eval(tmp_path: Path):
    res = run_hil_bench_eval(tmp_path)
    assert res["ask_f1"] == 1.0, f"Expected perfect Ask-F1, got {res['ask_f1']}"
    assert res["precision"] == 1.0
    assert res["recall"] == 1.0


def test_control_plane_blast_radius_eval(tmp_path: Path):
    res = run_blast_radius_eval(tmp_path)
    assert res["accuracy"] >= 0.90, f"Expected >= 90% blast radius accuracy, got {res['accuracy']}"
    assert res["correct"] >= 13


@pytest.mark.asyncio
async def test_tau_steerability_eval(tmp_path: Path):
    res = await run_tau_steerability_eval(tmp_path, k=3)
    assert res["pass_pow_k"] == 1.0, f"Expected 1.0 pass^k, got {res['pass_pow_k']}"
    assert res["successful_trials"] == 3


@pytest.mark.asyncio
async def test_repro_and_ast_eval(tmp_path: Path):
    res = await run_repro_and_ast_eval(tmp_path)
    assert res["status"] == "PASSED"
    assert res["baseline_caught_bug"] is True
    assert res["ast_patch_applied"] is True
    assert res["repro_passed_post_patch"] is True


@pytest.mark.asyncio
async def test_worktree_isolation_eval(tmp_path: Path):
    res = await run_worktree_isolation_eval(tmp_path)
    assert res["status"] == "PASSED"
    assert res["isolated_concurrency"] is True
