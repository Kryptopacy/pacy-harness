"""Harness² Recursive Agent Harnessing for TOWIU.

An honest, minimal implementation of Google Research's Harness²
(Propose–Probe–Compose) adapted to TOWIU's architecture:

1. PROPOSE  — a meta-agent drafts k candidate harness specializations for the
   task (one generalist, k-1 domain-flavored), informed by evidence-backed
   lessons from the experiential memory.
2. PROBE    — each candidate harness actually executes the task in its own
   isolated workspace snapshot, with the reproduction-verification gate
   active. Structured signals are captured from the session stream:
   tool usage, errors, iterations, verification outcomes.
3. COMPOSE  — candidates are contrasted on those signals (never on the word
   "error" in the final prose). The winner becomes the adopted harness; an
   experience lesson with evidence references is recorded to persistent
   memory — only if verification actually passed.

Success is never inferred from prose. The reproduction gate is the arbiter.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from pydantic import BaseModel, Field

from towiu.agent import AgentEngine, SYSTEM_PROMPT
from towiu.config import HarnessConfig
from towiu.memory import ExperientialMemory, ExperienceLesson, lesson_similarity
from towiu.repro import ReproductionEngine

EventCallback = Callable[[Dict[str, Any]], Any]

# Directories never copied into a probe snapshot (and never merged back).
SNAPSHOT_IGNORE_PATTERNS = [
    ".git", "node_modules", ".venv", "__pycache__", ".next",
    ".sessions", ".towiu_meta", ".pytest_cache",
]
SNAPSHOT_IGNORE = shutil.ignore_patterns(*SNAPSHOT_IGNORE_PATTERNS)
# Above this many files, snapshots are skipped and probes share the live
# workspace sequentially (contrast is then weaker and is labeled as such).
SNAPSHOT_MAX_FILES = 2000

DOMAIN_LENSES = [
    "reliability engineering: emphasize reproduction scripts, error-path reading, and regression checks",
    "minimal-diff engineering: emphasize locating the smallest correct change and verifying with existing tests",
    "test-first engineering: emphasize writing a failing test before any fix",
]


class HarnessProposal(BaseModel):
    """A candidate harness specialization for one task."""
    name: str = "generalist"
    specialized_system_prompt: str
    recommended_tools: List[str] = Field(default_factory=lambda: [
        "read_file", "patch_file_content", "run_terminal_command",
    ])
    policy: str = "safe_coding"   # safe_coding | full_access
    rationale: str = ""


# ExperienceLesson / ExperientialMemory live in towiu.memory so the normal
# agent path (AgentEngine) shares the exact same lesson schema; they are
# re-exported here for backwards compatibility.


class ProbeSignals(BaseModel):
    """Structured contrast signals captured from one probe execution."""
    tool_calls: Dict[str, int] = Field(default_factory=dict)
    tool_errors: int = 0
    iterations: int = 0
    verification_passed: Optional[bool] = None   # None = no repro scripts registered
    verification_output_digest: str = ""
    context_compactions: int = 0
    final_message: str = ""


class ProbeResult(BaseModel):
    index: int
    proposal: HarnessProposal
    signals: ProbeSignals
    score: float = 0.0
    contrasts: List[str] = Field(default_factory=list)
    # Isolation bookkeeping: lets solve() merge the winner's file changes
    # back into the live workspace and tear down every probe workspace
    # (snapshot dir or git worktree + branch) after adoption.
    workspace_path: Optional[str] = None
    isolation_mode: str = "none"
    branch_name: str = ""


def _default_generalist(task: str, lessons: List[Dict[str, Any]]) -> HarnessProposal:
    lesson_hints = "\n".join(
        f"- {l.get('lesson', '')} (evidence: {l.get('task_signature', '')})"
        for l in lessons[:3]  # top-utility first (callers pre-sort descending)
    ) or "No prior lessons recorded."
    return HarnessProposal(
        name="generalist",
        specialized_system_prompt=(
            f"{SYSTEM_PROMPT}\n\nTask-specific focus:\n{task[:600]}\n\n"
            f"Lessons from prior tasks that must shape your approach:\n{lesson_hints}"
        ),
        rationale="Generalist harness seeded with prior lessons",
    )


def _domain_candidate(task: str, lens: str) -> HarnessProposal:
    return HarnessProposal(
        name=lens.split(":")[0].strip(),
        specialized_system_prompt=(
            f"{SYSTEM_PROMPT}\n\nTask-specific focus:\n{task[:600]}\n\n"
            f"Adopt this engineering lens for the whole task: {lens}."
        ),
        rationale=f"Domain lens: {lens}",
    )


class RecursiveMetaHarness:
    """Orchestrates Propose–Probe–Compose recursion over TOWIU's engine."""

    def __init__(
        self,
        config: HarnessConfig,
        k: int = 3,
        max_concurrency: int = 3,
        adoption_margin: float = 1.0,
        merge_winner_back: bool = True,
    ):
        self.config = config
        self.k = max(1, k)
        self.max_concurrency = max(1, max_concurrency)
        # Winner's-curse guard: the top-ranked probe must beat the runner-up
        # by this margin on the contrast score, otherwise the generalist is
        # retained. 0.0 disables the gate (always adopt the argmax).
        self.adoption_margin = adoption_margin
        # Transplant the winner's file changes from its isolated workspace
        # into the live workspace after compose (with held-out re-verification
        # against the live reproduction scripts).
        self.merge_winner_back = merge_winner_back
        self.meta_dir = Path(config.workspace_root) / ".towiu_meta"
        self.meta_dir.mkdir(parents=True, exist_ok=True)
        self.memory_file = self.meta_dir / "experiential_memory.json"
        self.memory = self._load_memory()
        # Lessons actually injected into the current task's proposals — the
        # exact set backward revision is allowed to score (ReHarness protocol:
        # revise the reflections retrieved FOR that instance, nothing else).
        self._last_retrieved_lessons: List[Dict[str, Any]] = []

    # ------------------------------------------------------------ memory --
    def _load_memory(self) -> ExperientialMemory:
        if self.memory_file.exists():
            try:
                return ExperientialMemory(**json.loads(self.memory_file.read_text(encoding="utf-8")))
            except Exception:
                pass  # a corrupt memory file must never block solving
        return ExperientialMemory()

    def _save_memory(self):
        self.memory_file.write_text(self.memory.model_dump_json(indent=2), encoding="utf-8")

    def _lessons(self, task_text: str = "") -> List[Dict[str, Any]]:
        # Filter out penalized/poisonous lessons; rank by utility + task
        # similarity (ReHarness-style retrieval: lessons should surface for
        # RELATED tasks, not merely recent/high-utility ones).
        surviving = [p for p in self.memory.successful_patterns if p.get("utility_score", 1.0) > -1.5]
        if task_text:
            return sorted(
                surviving,
                key=lambda p: p.get("utility_score", 1.0)
                + 2.0 * lesson_similarity(p, task_text),
                reverse=True,
            )
        return sorted(surviving, key=lambda p: p.get("utility_score", 1.0), reverse=True)

    def _apply_backward_revision(
        self,
        winner: ProbeResult,
        ranked: List[ProbeResult],
        retrieved_lessons: List[Dict[str, Any]],
    ) -> int:
        """Applies streaming backward revision to retrieved lessons (MIT/Meta/Yale ReHarness).
        Penalizes lessons associated with failed verification or heavy tool errors; rewards successes.
        Purges lessons whose utility score drops below threshold (-2.0).
        """
        if not retrieved_lessons:
            return 0

        retrieved_signatures = {
            l.get("task_signature") for l in retrieved_lessons if l.get("task_signature")
        }
        if not retrieved_signatures:
            return 0

        # Determine revision delta
        if winner.signals.verification_passed is True:
            delta = 1.0
        elif winner.signals.verification_passed is False:
            delta = -1.5
        elif winner.signals.tool_errors >= 3:
            delta = -1.0
        else:
            delta = 0.0

        if delta == 0.0:
            return 0

        updated_count = 0
        surviving_patterns: List[Dict[str, Any]] = []
        for pattern in self.memory.successful_patterns:
            sig = pattern.get("task_signature")
            if sig in retrieved_signatures:
                score = pattern.get("utility_score", 1.0) + delta
                pattern["utility_score"] = score
                pattern["retrieval_count"] = pattern.get("retrieval_count", 0) + 1
                updated_count += 1
                if score > -2.0:
                    surviving_patterns.append(pattern)
            else:
                surviving_patterns.append(pattern)

        self.memory.successful_patterns = surviving_patterns
        self._save_memory()
        return updated_count

    # ----------------------------------------------------------- propose --
    async def propose_harness_adaptation(
        self, task_description: str, custom_client: Optional[Any] = None,
    ) -> List[HarnessProposal]:
        """Draft k candidate harnesses: one generalist, k-1 domain lenses."""
        # _lessons() ranks by utility + similarity for THIS task — take the
        # TOP three ([:3]); the old [-3:] silently retrieved the *worst*
        # lessons of a large bank. Stashed so backward revision later scores
        # only lessons that actually entered this task's context.
        self._last_retrieved_lessons = self._lessons(task_description)[:3]
        proposals: List[HarnessProposal] = [
            _default_generalist(task_description, self._last_retrieved_lessons)
        ]

        engine = AgentEngine(self.config)
        lens = DOMAIN_LENSES[0]
        prompt = f"""You are a harness editor. Given the task below, specialize an agent harness.

TASK: {task_description}

Available tools: read_file, write_file, patch_file_content, apply_unified_diff, list_directory, run_terminal_command, generate_image, generate_video, read_image.
Domain lens to honor: {lens}

Respond with ONLY a JSON object: {{"specialized_system_prompt": "...", "recommended_tools": ["..."], "rationale": "..."}}"""
        try:
            convo = await engine.run_turn(
                messages=[{"role": "user", "content": prompt}],
                max_iterations=1,
                custom_client=custom_client,
            )
            raw = convo[-1].get("content") or ""
            match = re.search(r"\{.*\}", raw, re.DOTALL)
            if match:
                data = json.loads(match.group(0))
                proposals.append(HarnessProposal(
                    name="editor",
                    specialized_system_prompt=str(data.get("specialized_system_prompt") or SYSTEM_PROMPT),
                    recommended_tools=list(data.get("recommended_tools") or []) or proposals[0].recommended_tools,
                    rationale=str(data.get("rationale") or "Editor-proposed specialization"),
                ))
        except Exception:
            pass  # propose is best-effort; the generalist always exists

        while len(proposals) < self.k:
            proposals.append(_domain_candidate(task_description, DOMAIN_LENSES[len(proposals) % len(DOMAIN_LENSES)]))
        return proposals[: self.k]

    def _count_snapshot_files(self, root: Path) -> int:
        from towiu.checkpoints import workspace_ignored
        count = 0
        for _, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not workspace_ignored(d)]
            for fn in filenames:
                if not workspace_ignored(fn):
                    count += 1
                    if count > SNAPSHOT_MAX_FILES:
                        return count
        return count

    # ------------------------------------------------------------- probe --
    def _snapshot_workspace(self, dest: Path) -> bool:
        """Copy the live workspace for probe isolation; False when too large."""
        root = Path(self.config.workspace_root)
        try:
            if self._count_snapshot_files(root) > SNAPSHOT_MAX_FILES:
                return False
            shutil.copytree(root, dest, ignore=SNAPSHOT_IGNORE, dirs_exist_ok=True)
            return True
        except Exception:
            return False

    def _isolate_workspace(self, dest: Path, branch_name: str) -> Tuple[bool, str]:
        """Isolates workspace via Git Worktree (GitSwarm) or falls back to snapshot copy."""
        root = Path(self.config.workspace_root)
        if (root / ".git").exists():
            try:
                cmd = ["git", "worktree", "add", "-b", branch_name, str(dest), "HEAD"]
                res = subprocess.run(cmd, cwd=str(root), capture_output=True, text=True, timeout=10)
                if res.returncode == 0:
                    # Carry over untracked reproduction gates so probes verify against them.
                    repro_src = root / ".pacy_repro"
                    if repro_src.is_dir():
                        shutil.copytree(repro_src, dest / ".pacy_repro", dirs_exist_ok=True)
                    return True, "git_worktree"
            except Exception:
                pass
        if self._snapshot_workspace(dest):
            return True, "snapshot"
        return False, "none"

    def _cleanup_workspace(self, dest: Path, branch_name: str, mode: str):
        """Tear down an isolated probe workspace: remove the snapshot/worktree
        AND delete the probe's git branch so branches never accumulate."""
        root = Path(self.config.workspace_root)
        if mode == "git_worktree":
            try:
                subprocess.run(
                    ["git", "worktree", "remove", "--force", str(dest)],
                    cwd=str(root),
                    capture_output=True,
                    timeout=10,
                )
            except Exception:
                pass
            shutil.rmtree(dest, ignore_errors=True)
            if branch_name:
                try:
                    subprocess.run(
                        ["git", "branch", "-D", branch_name],
                        cwd=str(root),
                        capture_output=True,
                        timeout=10,
                    )
                except Exception:
                    pass
        else:
            shutil.rmtree(dest, ignore_errors=True)

    async def _run_probe(
        self,
        index: int,
        proposal: HarnessProposal,
        task_description: str,
        run_dir: Path,
        isolated: bool,
        custom_client: Optional[Any] = None,
        event_callback: Optional[EventCallback] = None,
        require_isolation: bool = False,
    ) -> ProbeResult:
        from towiu.permissions import AccessPolicy

        probe_workspace = run_dir / f"probe_{index}"
        isolation_mode = "none"
        branch_name = f"towiu-probe-{index}-{uuid.uuid4().hex[:6]}"
        if isolated:
            probe_workspace.mkdir(parents=True, exist_ok=True)
            snapshot_ok, isolation_mode = self._isolate_workspace(probe_workspace, branch_name)
            if not snapshot_ok and require_isolation:
                # Never let a probe silently share the live workspace while
                # sibling probes run concurrently against snapshots.
                raise RuntimeError(
                    f"probe_{index}: workspace isolation failed; refusing to run "
                    "in shared mode during a parallel probe round"
                )
            isolated = snapshot_ok  # single-probe mode may fall back to shared

        probe_config = self.config.model_copy(deep=True)
        if isolated:
            probe_config.workspace_root = str(probe_workspace)
        repro = ReproductionEngine(Path(probe_config.workspace_root))
        policy = AccessPolicy.safe_coding() if proposal.policy == "safe_coding" else AccessPolicy.full_access()

        engine = AgentEngine(probe_config, policy=policy, repro_engine=repro)

        events: List[Dict[str, Any]] = []

        async def collect(event: Dict[str, Any]):
            events.append(event)
            if event_callback:
                await event_callback({"type": "probe_event", "probe": index, **event})

        convo = await engine.run_turn(
            messages=[
                {"role": "system", "content": proposal.specialized_system_prompt},
                {"role": "user", "content": task_description},
            ],
            max_iterations=20,
            event_callback=collect,
            custom_client=custom_client,
        )

        # --- distill structured signals from the event stream --------------
        tool_calls: Dict[str, int] = {}
        tool_errors = 0
        compactions = 0
        verification: Optional[bool] = None
        verification_digest = ""
        for ev in events:
            etype = ev.get("type")
            if etype == "tool_call_start":
                name = ev.get("tool", "?")
                tool_calls[name] = tool_calls.get(name, 0) + 1
            elif etype == "tool_call_end" and not ev.get("success", True):
                tool_errors += 1
            elif etype == "context_compacted":
                compactions += 1
            elif etype == "verification_gate" and "passed" in ev:
                # Last gate result wins; a failed gate is a hard signal.
                verification = bool(ev["passed"])
                verification_digest = str(ev.get("output", ""))[:400]

        # No gate events fired — query the repro engine directly.
        if verification is None:
            scripts = [p for p in repro.repro_dir.glob("*") if p.is_file() and not p.name.startswith(".")]
            if scripts:
                verification = all(
                    (await repro.execute_repro_script(s.name)).current_passed for s in scripts
                )

        return ProbeResult(
            index=index,
            proposal=proposal,
            signals=ProbeSignals(
                tool_calls=tool_calls,
                tool_errors=tool_errors,
                iterations=len([e for e in events if e.get("type") == "iteration_start"]),
                verification_passed=verification,
                verification_output_digest=verification_digest,
                context_compactions=compactions,
                final_message=str(convo[-1].get("content") or "")[:800],
            ),
            workspace_path=str(probe_workspace) if isolated else None,
            isolation_mode=isolation_mode if isolated else "none",
            branch_name=branch_name if isolated else "",
        )

    # ----------------------------------------------------------- compose --
    @staticmethod
    def _score_probe(probe: ProbeResult) -> float:
        """Deterministic contrast score. Verification dominates; fewer errors
        and tighter trajectories break ties."""
        score = 0.0
        if probe.signals.verification_passed is True:
            score += 100.0
        elif probe.signals.verification_passed is False:
            score -= 100.0
        score -= probe.signals.tool_errors * 2.0
        score -= max(0, probe.signals.iterations - 10) * 0.5
        score -= probe.signals.context_compactions * 0.1
        return score

    @staticmethod
    def _contrast_pairs(candidates: List[ProbeResult]) -> List[str]:
        """Human/model-readable behavioral contrasts between probes."""
        contrasts: List[str] = []
        best = max(candidates, key=lambda c: c.score, default=None)
        if best is None:
            return contrasts
        for other in candidates:
            if other.index == best.index:
                continue
            b, o = best.signals, other.signals
            if b.verification_passed is True:
                if o.verification_passed is not True:
                    contrasts.append(
                        f"probe_{best.index} passed reproduction verification; probe_{other.index} did not"
                        f" ({o.verification_output_digest[:160] or 'no gate ran'})"
                    )
                else:
                    contrasts.append(
                        f"probe_{best.index} and probe_{other.index} both passed reproduction verification"
                    )
            elif b.verification_passed is False and o.verification_passed is False:
                contrasts.append(
                    f"both probe_{best.index} and probe_{other.index} failed reproduction verification"
                )
            if b.tool_errors < o.tool_errors:
                contrasts.append(
                    f"probe_{best.index} hit {b.tool_errors} tool errors vs {o.tool_errors} for probe_{other.index}"
                )
            b_tools = set(b.tool_calls)
            o_tools = set(o.tool_calls)
            if b_tools - o_tools:
                contrasts.append(
                    f"probe_{best.index} used {sorted(b_tools - o_tools)} which probe_{other.index} never invoked"
                )
            if b.iterations < o.iterations:
                contrasts.append(
                    f"probe_{best.index} converged in {b.iterations} iterations vs {o.iterations}"
                )
        if not contrasts:
            contrasts.append("candidates behaved near-identically; generalist retained by convention")
        return contrasts

    # ------------------------------------------------------------- adopt --
    def _cleanup_probe(self, probe: ProbeResult) -> None:
        """Release one probe's isolated workspace (snapshot or worktree+branch)."""
        if not probe.workspace_path or probe.isolation_mode == "none":
            return
        try:
            self._cleanup_workspace(
                Path(probe.workspace_path), probe.branch_name, probe.isolation_mode
            )
        except Exception:
            pass  # teardown must never fail a completed solve

    async def _adopt_winner_workspace(
        self, winner: ProbeResult, run_dir: Path
    ) -> Dict[str, Any]:
        """Transplant the winner's file changes into the live workspace.

        Probe runs are isolated (snapshot or git worktree), so without this
        step the winning fix stays in the probe directory and is discarded —
        only the prompt used to be adopted. Safety properties:

        - Only the winner's workspace is merged, and only when it passed
          reproduction verification (a failed winner's files never propagate).
        - `.pacy_repro` is never merged: the live scripts are the arbiter for
          the held-out check and must not be replaced by a probe's copy.
        - Changed live files are backed up first; if the held-out gate fails,
          the merge is fully rolled back and reported as such.
        """
        result: Dict[str, Any] = {
            "merged": False, "files_changed": 0, "heldout": None,
            "rolled_back": False, "reason": "",
        }
        if not self.merge_winner_back:
            result["reason"] = "merge_disabled"
            return result
        if winner.isolation_mode == "none" or not winner.workspace_path:
            result["reason"] = "shared_workspace"
            return result
        src = Path(winner.workspace_path)
        if not src.is_dir():
            result["reason"] = "workspace_missing"
            return result

        live = Path(self.config.workspace_root)
        merge_ignore = (*SNAPSHOT_IGNORE_PATTERNS, ".pacy_repro")

        def _ignored(name: str) -> bool:
            import fnmatch
            return any(fnmatch.fnmatch(name, pat) for pat in merge_ignore)

        changes: List[Tuple[Path, Path, str]] = []
        src_rels: set[str] = set()
        for dirpath, dirnames, filenames in os.walk(src):
            dirnames[:] = [d for d in dirnames if not _ignored(d)]
            rel_dir = os.path.relpath(dirpath, src)
            for fn in filenames:
                if _ignored(fn):
                    continue
                rel = fn if rel_dir == "." else str(Path(rel_dir) / fn)
                norm_rel = rel.replace("\\", "/")
                src_rels.add(norm_rel)
                s_path = Path(dirpath) / fn
                t_path = live / rel
                try:
                    if not t_path.exists() or t_path.read_bytes() != s_path.read_bytes():
                        changes.append((s_path, t_path, rel))
                except OSError:
                    continue

        deletions: List[Tuple[Path, str]] = []
        for dirpath, dirnames, filenames in os.walk(live):
            dirnames[:] = [d for d in dirnames if not _ignored(d)]
            rel_dir = os.path.relpath(dirpath, live)
            for fn in filenames:
                if _ignored(fn):
                    continue
                rel = fn if rel_dir == "." else str(Path(rel_dir) / fn)
                norm_rel = rel.replace("\\", "/")
                if norm_rel not in src_rels:
                    deletions.append((Path(dirpath) / fn, rel))

        result["files_changed"] = len(changes) + len(deletions)
        if not changes and not deletions:
            result["merged"] = True
            result["reason"] = "no_differences"
            return result

        # Backup live versions (modified + deleted) so a failed held-out check can roll back.
        backup_dir = run_dir / "backup"
        backed_up: List[Tuple[Path, Path]] = []
        created: List[Path] = []
        for _, t_path, rel in changes:
            if t_path.exists():
                dest = backup_dir / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(t_path, dest)
                backed_up.append((t_path, dest))
            else:
                created.append(t_path)
        for t_path, rel in deletions:
            if t_path.exists():
                dest = backup_dir / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(t_path, dest)
                backed_up.append((t_path, dest))

        for s_path, t_path, _rel in changes:
            t_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(s_path, t_path)
        for t_path, _rel in deletions:
            try:
                t_path.unlink(missing_ok=True)
            except OSError:
                pass
        result["merged"] = True

        heldout = await self._run_heldout_gate()
        result["heldout"] = heldout
        if heldout is False:
            for live_path, backup_path in backed_up:
                try:
                    shutil.copy2(backup_path, live_path)
                except OSError:
                    pass
            for live_path in created:
                try:
                    live_path.unlink(missing_ok=True)
                except OSError:
                    pass
            result.update({
                "merged": False, "rolled_back": True,
                "reason": "heldout_failed",
            })
        return result

    async def _run_heldout_gate(self) -> Optional[bool]:
        """Run the LIVE workspace's reproduction scripts after a merge.

        These scripts never participated in probe scoring (probes ran against
        their own workspace copies), making this a held-out re-check of the
        winner. None when no live scripts are registered (nothing to arbitrate).
        """
        live_repro = ReproductionEngine(Path(self.config.workspace_root))
        scripts = sorted(
            p for p in live_repro.repro_dir.glob("*")
            if p.is_file() and not p.name.startswith(".")
        )
        if not scripts:
            return None
        verdicts = []
        for script in scripts:
            status = await live_repro.execute_repro_script(script.name)
            verdicts.append(status.current_passed)
        return all(verdicts)

    # -------------------------------------------------------------- solve --
    async def solve(
        self,
        task_description: str,
        event_callback: Optional[EventCallback] = None,
        custom_client: Optional[Any] = None,
        sequential_refine: bool = False,
        refine_rounds: int = 2,
    ) -> Dict[str, Any]:
        """Full Propose–Probe–Compose cycle. Returns the adopted harness,
        candidate contrasts, and whether memory was updated.

        sequential_refine: carry the winning harness and accumulated contrasts
        into the next Propose–Probe–Compose round (Harness² "sequential" mode,
        refining deeper) instead of running a single round.
        """
        run_id = uuid.uuid4().hex[:12]
        run_dir = self.meta_dir / "runs" / run_id
        run_dir.mkdir(parents=True, exist_ok=True)

        async def emit(event: Dict[str, Any]):
            if event_callback:
                await event_callback(event)

        rounds = max(1, refine_rounds) if sequential_refine else 1
        isolated = self._workspace_is_snapshotable()
        accumulated_contrasts: List[str] = []
        seed_from_prior: str = ""
        winner: Optional[ProbeResult] = None
        probes: List[ProbeResult] = []
        contrasts: List[str] = []
        all_probes: List[ProbeResult] = []
        adoption_blocked = False
        score_gap: Optional[float] = None
        best_overall_winner: Optional[ProbeResult] = None
        best_overall_probes: List[ProbeResult] = []
        best_overall_contrasts: List[str] = []
        best_overall_blocked = False
        best_overall_gap: Optional[float] = None

        try:
            for round_idx in range(rounds):
                if rounds > 1:
                    await emit({
                        "type": "meta_harness", "stage": "refine", "run_id": run_id,
                        "round": round_idx + 1, "of": rounds,
                    })

                # PROPOSE
                await emit({
                    "type": "meta_harness", "stage": "propose", "run_id": run_id,
                    "k": self.k, "round": round_idx + 1,
                })
                proposals = await self.propose_harness_adaptation(
                    task_description, custom_client=custom_client
                )
                if seed_from_prior and proposals:
                    seeded = proposals[0].model_copy(update={
                        "specialized_system_prompt": (
                            proposals[0].specialized_system_prompt
                            + "\n\n[REFINEMENT FROM PRIOR ROUND — adopt what worked]\n"
                            + seed_from_prior
                        ),
                        "rationale": "Refined from prior round's adopted harness",
                    })
                    proposals[0] = seeded

                # PROBE
                await emit({
                    "type": "meta_harness", "stage": "probe", "run_id": run_id,
                    "candidates": [p.name for p in proposals], "round": round_idx + 1,
                    "parallel": isolated, "concurrency": self.max_concurrency if isolated else 1,
                })

                async def probe_one(i: int, proposal: HarnessProposal, sem: asyncio.Semaphore) -> ProbeResult:
                    async with sem:
                        try:
                            result = await self._run_probe(
                                i,
                                proposal,
                                task_description,
                                run_dir / f"round_{round_idx}",
                                isolated,
                                custom_client=custom_client,
                                event_callback=event_callback,
                                require_isolation=isolated,
                            )
                            result.score = self._score_probe(result)
                        except Exception as exc:
                            result = ProbeResult(
                                index=i,
                                proposal=proposal,
                                signals=ProbeSignals(
                                    final_message=f"probe crashed: {exc}"[:800]
                                ),
                                score=-1000.0,
                            )
                        return result

                if isolated and len(proposals) > 1:
                    sem = asyncio.Semaphore(self.max_concurrency)
                    probes = list(await asyncio.gather(
                        *(probe_one(i, p, sem) for i, p in enumerate(proposals))
                    ))
                else:
                    probes = []
                    sem = asyncio.Semaphore(1)
                    for i, proposal in enumerate(proposals):
                        probes.append(await probe_one(i, proposal, sem))
                all_probes.extend(probes)

                ranked = sorted(probes, key=lambda p: p.score, reverse=True)
                winner = ranked[0]
                contrasts = self._contrast_pairs(ranked)
                adoption_blocked = False
                score_gap = None
                if len(ranked) > 1 and self.adoption_margin > 0:
                    score_gap = round(ranked[0].score - ranked[1].score, 3)
                    if score_gap < self.adoption_margin:
                        adoption_blocked = True
                        generalist = next(
                            (p for p in probes if p.proposal.name == "generalist"), None
                        )
                        if generalist is not None:
                            winner = generalist
                        contrasts = contrasts + [
                            f"adoption blocked: score gap {score_gap} below margin "
                            f"{self.adoption_margin}; generalist retained "
                            "(winner's-curse guard)"
                        ]
                accumulated_contrasts.extend(
                    c for c in contrasts if c not in accumulated_contrasts
                )
                await emit({
                    "type": "meta_harness", "stage": "compose", "run_id": run_id,
                    "winner": winner.index, "contrasts": contrasts, "round": round_idx + 1,
                    "adoption_blocked": adoption_blocked, "score_gap": score_gap,
                })

                # Never regress in sequential_refine: retain best_overall across rounds.
                if best_overall_winner is None or winner.score > best_overall_winner.score:
                    best_overall_winner = winner
                    best_overall_probes = probes
                    best_overall_contrasts = list(accumulated_contrasts)
                    best_overall_blocked = adoption_blocked
                    best_overall_gap = score_gap

                seed_from_prior = (
                    "Prior round winner: "
                    + winner.proposal.name
                    + "\nBehavioral evidence:\n"
                    + "\n".join(f"- {c}" for c in accumulated_contrasts[-6:])
                    + "\nAdopted prompt excerpt:\n"
                    + winner.proposal.specialized_system_prompt[:1200]
                )

            assert best_overall_winner is not None
            winner = best_overall_winner
            probes = best_overall_probes
            adoption_blocked = best_overall_blocked
            score_gap = best_overall_gap
            contrasts = best_overall_contrasts or accumulated_contrasts or contrasts
            ranked = sorted(probes, key=lambda p: p.score, reverse=True)

            merge_info: Dict[str, Any] = {
                "merged": False, "files_changed": 0, "heldout": None,
                "rolled_back": False, "reason": "winner_not_verified",
            }
            if winner.signals.verification_passed is True:
                merge_info = await self._adopt_winner_workspace(winner, run_dir)
                await emit({
                    "type": "meta_harness", "stage": "adopt", "run_id": run_id,
                    **merge_info,
                })

            memory_updated = False
            if winner.signals.verification_passed is True and not merge_info.get("rolled_back"):
                lesson = ExperienceLesson(
                    task_signature=task_description[:120],
                    lesson=(
                        f"Harness '{winner.proposal.name}' resolved a comparable task: "
                        + "; ".join(contrasts[:2])
                    ),
                    evidence=[
                        {
                            "run_id": run_id,
                            "probe": winner.index,
                            "verification_passed": True,
                            "tool_calls": winner.signals.tool_calls,
                            "iterations": winner.signals.iterations,
                            "rounds": rounds,
                        }
                    ],
                    adopted_prompt_digest=winner.proposal.specialized_system_prompt[:400],
                    tools_used=winner.proposal.recommended_tools,
                )
                self.memory.successful_patterns.append(lesson.model_dump())
                self._save_memory()
                memory_updated = True

            revision_winner = winner
            if merge_info.get("rolled_back"):
                revision_winner = winner.model_copy(deep=True)
                revision_winner.signals.verification_passed = False
            revised_count = self._apply_backward_revision(
                revision_winner, ranked, self._last_retrieved_lessons
            )
            if revised_count > 0:
                await emit({
                    "type": "meta_harness",
                    "stage": "backward_revision",
                    "revised_lessons": revised_count,
                    "run_id": run_id,
                })

            return {
                "run_id": run_id,
                "winner": winner.index,
                "winner_name": winner.proposal.name,
                "candidates": [p.model_dump() for p in probes],
                "contrasts": contrasts,
                "adopted_system_prompt": winner.proposal.specialized_system_prompt,
                "trajectory": None,
                "isolated_probes": isolated,
                "memory_updated": memory_updated,
                "backward_revisions": revised_count,
                "rounds": rounds,
                "adoption": {
                    "margin": self.adoption_margin,
                    "blocked": adoption_blocked,
                    "score_gap": score_gap,
                },
                "merge": merge_info,
            }
        finally:
            # Always release every probe workspace (snapshots and git worktrees + branches).
            for probe in all_probes:
                self._cleanup_probe(probe)

    def _workspace_is_snapshotable(self) -> bool:
        root = Path(self.config.workspace_root)
        if (root / ".git").exists():
            return True
        try:
            return self._count_snapshot_files(root) <= SNAPSHOT_MAX_FILES
        except Exception:
            return False
