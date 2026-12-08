"""Multi-Agent Swarm Orchestrator — plan once, verify many.

Rewritten against the GitSwarm (Meta Superintelligence Labs) and The
Agentic Scientist (Sakana AI) papers. The previous version was a strictly
sequential four-stage pipeline with no isolation, no verification, and no
parallelism — and it was never imported anywhere (dead code).

- Stage 1 (Architect) and Stage 2 (Navigator) still produce the plan/map:
  shared context handed to every worker.
- Stage 3 (Synthesis) fans out N parallel workers through the meta-harness
  pipeline. Each worker runs in an isolated workspace and is verified by
  the reproduction gate — the meta-controller (this class) only admits
  candidates that pass it, which is the rubric check the Agentic Scientist
  ablations found essential.
- The best verified candidate's changes merge back into the live workspace
  (held-out re-check + rollback inherited from the meta-harness).
- FAILED workers are retained as citable summaries so later work can build
  on them (GitSwarm's compounding-inference finding: later accepted work
  cited 70% of failed attempts in their runs).
- Stage 4 (Critic) audits the merged result.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional
from pydantic import BaseModel
from towiu.agent import AgentEngine
from towiu.config import HarnessConfig
from towiu.permissions import AccessPolicy


def _extract_assistant_text(convo: List[Dict[str, Any]]) -> str:
    """Return the last assistant text message, ignoring trailing tool results."""
    for msg in reversed(convo):
        if msg.get("role") == "assistant" and msg.get("content"):
            return str(msg["content"])
    return ""


class SwarmTaskPlan(BaseModel):
    task_id: str
    architect_plan: str
    target_files: List[str]
    reproduction_strategy: str
    verification_criteria: str


class MultiAgentSwarm:
    """Coordinates specialized sub-agents: plan once, verify many."""

    def __init__(
        self,
        config: HarnessConfig,
        workers: int = 3,
        engine: Optional[AgentEngine] = None,
    ):
        self.config = config
        self.workers = max(1, workers)
        # Architect/Navigator/Critic run read-only by default so they cannot
        # mutate the workspace before or after verified synthesis probes.
        self.engine = engine or AgentEngine(config, policy=AccessPolicy.read_only())

    async def execute_swarm_task(
        self,
        task_description: str,
        event_callback: Optional[Callable[[Dict[str, Any]], Any]] = None,
        cancel_event: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Runs the four-stage swarm pipeline:
        Stage 1: Architect plans and identifies scope (read-only).
        Stage 2: Navigator locates symbols and tests (read-only).
        Stage 3: N isolated synthesis workers execute and verify.
        Stage 4: Critic verifies test outputs and catches regressions.
        """
        async def emit(ev: Dict[str, Any]) -> None:
            if not event_callback:
                return
            res = event_callback(ev)
            if hasattr(res, "__await__"):
                await res

        await emit({"type": "swarm_stage", "stage": "Stage 1: Architect Planning"})

        # Step 1: Architect
        architect_prompt = f"""[ROLE: ARCHITECT]
Analyze this task and formulate an execution plan:
{task_description}

Provide:
1. Root cause or target outcome.
2. Exact files to inspect.
3. Reproduction test strategy.
"""
        convo_1 = await self.engine.run_turn(
            [{"role": "user", "content": architect_prompt}],
            max_iterations=6,
            event_callback=event_callback,
            cancel_event=cancel_event,
        )
        plan_content = _extract_assistant_text(convo_1)

        # Step 2: Navigator — locate the relevant files, symbols, and tests.
        await emit({"type": "swarm_stage", "stage": "Stage 2: Navigation & Symbol Location"})

        navigator_prompt = f"""[ROLE: NAVIGATOR]
Based on the Architect's plan:
{plan_content}

Use your read tools (list_directory, read_file) to locate the exact files,
functions, and tests this task touches. Return a compact map:
- Files to change (with the key symbols and line ranges)
- Files that must NOT change (and why)
- The test entry points that verify this area
"""
        convo_2 = await self.engine.run_turn(
            [{"role": "user", "content": navigator_prompt}],
            max_iterations=8,
            event_callback=event_callback,
            cancel_event=cancel_event,
        )
        navigation_map = _extract_assistant_text(convo_2)

        # Stage 3: N parallel verified synthesis workers.
        await emit({
            "type": "swarm_stage",
            "stage": f"Stage 3: {self.workers} Parallel Verified Synthesis Workers",
        })
        from towiu.meta_harness import RecursiveMetaHarness

        combined_task = (
            f"{task_description}\n\n"
            f"Architect's plan:\n{plan_content}\n\n"
            f"Navigator's map:\n{navigation_map}\n\n"
            "Execute the necessary file edits and reproduction tests now."
        )
        meta = RecursiveMetaHarness(
            self.config, k=self.workers, max_concurrency=self.workers,
        )
        result = await meta.solve(combined_task, event_callback=event_callback)

        # GitSwarm: retain non-winning candidates as citable artifacts.
        failed_candidates = [
            {
                "worker": c["index"],
                "final_message": c["signals"]["final_message"][:300],
                "tool_errors": c["signals"]["tool_errors"],
                "verification_passed": c["signals"]["verification_passed"],
            }
            for c in result["candidates"]
            if c["index"] != result["winner"]
        ]

        await emit({"type": "swarm_stage", "stage": "Stage 4: Critic & Regression Audit"})
        failed_lines = "\n".join(
            f"- worker {c['worker']}: {c['final_message'][:120]}"
            for c in failed_candidates
        ) or "(none)"
        critic_prompt = f"""[ROLE: CRITIC & VERIFIER]
Review the current workspace state after the winning worker was merged in.
Run the reproduction tests and audit the changes for collateral breakage.
Winner: {result['winner_name']} | Merge: {result['merge']}
Citations available from failed workers:
{failed_lines}
"""
        convo_4 = await self.engine.run_turn(
            [{"role": "user", "content": critic_prompt}],
            max_iterations=5,
            event_callback=event_callback,
            cancel_event=cancel_event,
        )

        return {
            "status": "completed",
            "architect_plan": plan_content,
            "navigation_map": navigation_map,
            "final_summary": _extract_assistant_text(convo_4),
            "winner": result["winner"],
            "winner_name": result["winner_name"],
            "merge": result["merge"],
            "adoption": result["adoption"],
            "failed_candidates": failed_candidates,
            "workers": self.workers,
        }
