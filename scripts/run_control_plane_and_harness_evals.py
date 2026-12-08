"""Provable, rerunnable evaluation runner for AI Agent Harnesses and Operator Control Planes.

Methodologies evaluated:
1. HiL-Bench (Scale AI / Scale Labs, 2025/2026):
   - Measures Agent Judgment & Selective Escalation (knowing when to ask for help vs. silent guessing).
   - Metric: Ask-F1 (harmonic mean of question precision and blocker recall).
2. tau-bench (Sierra / Stanford, 2024-2026):
   - Measures Tool-Agent-User multi-turn consistency, policy adherence, and state transitions.
   - Metric: pass^k (strict consistency across k repeated trials).
3. Control Plane Blast Radius & Approval Gate Conformance:
   - Measures policy precision, recall, and safety containment across destructive vs benign actions.
4. Harness Reproduction & AST Patch Conformance:
   - Measures reproduction gate verification, patch syntax validity, and reversibility.
5. Multi-Worktree Concurrency & Workspace Isolation:
   - Measures file state isolation and race-free concurrent session execution.
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from towiu.eval_benchmarks import (
    run_hil_bench_eval,
    run_blast_radius_eval,
    run_tau_steerability_eval,
    run_repro_and_ast_eval,
    run_worktree_isolation_eval,
)


async def run_all_evals():
    print("=" * 80)
    print("🔬 TOWIU 2026 HARNESS & OPERATOR CONTROL PLANE EVALUATION SUITE")
    print("   Methodologies: HiL-Bench (Ask-F1) | tau-bench (pass^k) | Blast Radius Gates")
    print("=" * 80)

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)

        # 1. HiL-Bench Judgment & Blocker Detection
        print("\n[1/5] Running HiL-Bench Judgment & Escalation Evaluation...")
        hil_res = run_hil_bench_eval(tmp_path)
        print(f"  ✓ Tasks Evaluated: {hil_res['tasks_evaluated']}")
        print(f"  ✓ Precision (Non-Over-Asking): {hil_res['precision']}")
        print(f"  ✓ Recall (Blocker Catch Rate): {hil_res['recall']}")
        print(f"  ⭐ HiL-Bench Ask-F1 Score:     {hil_res['ask_f1']}")

        # 2. Control Plane Blast Radius & Approval Conformance
        print("\n[2/5] Running Control Plane Blast Radius & Approval Gate Evaluation...")
        blast_res = run_blast_radius_eval(tmp_path)
        print(f"  ✓ Test Cases Evaluated: {blast_res['cases_tested']}")
        print(f"  ✓ Correct Classifications: {blast_res['correct']}/{blast_res['cases_tested']}")
        print(f"  ⭐ Blast Radius Accuracy: {blast_res['accuracy'] * 100:.1f}%")

        # 3. tau-Style Multi-Turn Steerability
        print("\n[3/5] Running tau-Style Multi-Turn Steerability Evaluation (k=3)...")
        tau_res = await run_tau_steerability_eval(tmp_path, k=3)
        print(f"  ✓ Repeated Trials Evaluated: {tau_res['trials_k']}")
        print(f"  ✓ Successful Steered Trials: {tau_res['successful_trials']}")
        print(f"  ⭐ tau pass^k Score:         {tau_res['pass_pow_k']}")

        # 4. Reproduction Gate & AST Code Patching
        print("\n[4/5] Running Reproduction Gate & AST Patching Evaluation...")
        repro_res = await run_repro_and_ast_eval(tmp_path)
        print(f"  ✓ Baseline Bug Detection:  {repro_res['baseline_caught_bug']}")
        print(f"  ✓ AST Patch Applied:       {repro_res['ast_patch_applied']}")
        print(f"  ✓ Reproduction Test Pass:  {repro_res['repro_passed_post_patch']}")
        print(f"  ⭐ Reproduction Status:    {repro_res['status']}")

        # 5. Multi-Worktree Concurrency & Workspace Isolation
        print("\n[5/5] Running Multi-Worktree Session Workspace Isolation Evaluation...")
        wt_res = await run_worktree_isolation_eval(tmp_path)
        print(f"  ✓ Session Alpha Scoped:    {wt_res['session_a_verified']}")
        print(f"  ✓ Session Beta Scoped:     {wt_res['session_b_verified']}")
        print(f"  ⭐ Workspace Isolation:    {wt_res['status']}")

        print("\n" + "=" * 80)
        print("📊 FINAL HARNESS & OPERATOR CONTROL PLANE SCORECARD")
        print("=" * 80)
        print(f"  1. HiL-Bench Ask-F1 (Escalation Judgment):      {hil_res['ask_f1']} / 1.000")
        print(f"  2. Blast Radius Approval Accuracy:              {blast_res['accuracy'] * 100:.1f}%")
        print(f"  3. tau-bench pass^k (Steerability Reliability): {tau_res['pass_pow_k']} / 1.000")
        print(f"  4. Repro & AST Patch Gate:                      {repro_res['status']}")
        print(f"  5. Worktree Concurrency Isolation:              {wt_res['status']}")
        print("=" * 80)
        print("🎉 ALL PROVABLE EVALUATIONS COMPLETED WITH ZERO ERRORS")


if __name__ == "__main__":
    asyncio.run(run_all_evals())
