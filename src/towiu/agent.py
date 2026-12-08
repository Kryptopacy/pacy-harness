"""Autonomous Agent Loop, Planner, and Step Execution Engine.

The loop enforces three invariants:
- Every model-visible message is appended to the session log (if provided).
- Tool outputs are pruned before entering context; the conversation is
  compacted whenever it exceeds the model's token budget.
- Terminal tool calls can be gated by a human-approval handler; denial and
  timeout both become structured, model-recoverable tool results.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any, AsyncGenerator, Awaitable, Callable, Dict, List, Optional
from towiu.checkpoints import TurnCheckpointStore, WorkspaceCheckpoint
from towiu.client import LLMClient
from towiu.config import HarnessConfig, ModelProviderConfig
from towiu.exec_world import build_world
from towiu.impact import assess_tool_call
from towiu.memory import ContextCompactor, EvidenceGraph, EvidenceStatus, ExperientialMemoryStore
from towiu.permissions import AccessPolicy, AccessScope
from towiu.tools import READ_ONLY_TOOL_NAMES, ToolRegistry, ToolResult


SYSTEM_PROMPT = """You are TOWIU, an elite autonomous software engineering and multi-modal intelligence agent.
You operate on behalf of Pacy Labs. You have full capability to:
1. Plan complex multi-step coding, refactoring, and engineering tasks.
2. Inspect, read, write, and patch codebase files accurately.
3. Run terminal and build commands to verify your work.
4. Trigger image and video generation tools when requested, and read images back for vision analysis.
5. Solve problems methodically by analyzing the context, formulating a hypothesis, acting, and verifying.

Rules of Engagement:
- Be concise, decisive, and highly analytical.
- When editing files, prefer reading the existing code first to ensure high-fidelity changes.
- Always verify your changes by running tests or build commands when applicable.
- For long multi-step work, use update_scratchpad to persist plans, checklists, and hypotheses
  to disk instead of holding them in the conversation window. Read it back after compaction.
- Before declaring a task complete when reproduction scripts exist, they must pass.
"""

# Rough chars-per-token estimate; avoids shipping a tokenizer. Actual usage
# from provider responses takes precedence when available.
CHARS_PER_TOKEN = 4

ApprovalHandler = Callable[[Dict[str, Any]], Awaitable[Optional[bool]]]
EventCallback = Callable[[Dict[str, Any]], Awaitable[None]]


def estimate_tokens(messages: List[Dict[str, Any]]) -> int:
    total_chars = 0
    for m in messages:
        content = m.get("content")
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "image_url":
                    total_chars += 400  # ~100 tokens proxy instead of raw base64 length
                else:
                    total_chars += len(json.dumps(part, default=str))
        else:
            total_chars += len(json.dumps(m, default=str))
    return total_chars // CHARS_PER_TOKEN


async def _accumulate_stream(
    llm: LLMClient,
    convo: List[Dict[str, Any]],
    tools: List[Dict[str, Any]],
    event_callback: Optional[EventCallback],
) -> Dict[str, Any]:
    """Stream one response, emitting assistant & reasoning deltas, and return the assembled message."""
    content_parts: List[str] = []
    reasoning_parts: List[str] = []
    # tool_calls arrive as deltas indexed by position: {index: {"id","name","arguments"}}
    partial_calls: Dict[int, Dict[str, str]] = {}
    finish_reason: Optional[str] = None
    usage_data: Optional[Dict[str, Any]] = None

    async for chunk in llm.stream_chat_completion(convo, tools=tools):
        if isinstance(chunk.get("usage"), dict):
            usage_data = chunk["usage"]
        for choice in chunk.get("choices", []):
            delta = choice.get("delta", {}) or {}
            reasoning = delta.get("reasoning_content") or delta.get("reasoning")
            if reasoning:
                reasoning_parts.append(reasoning)
                if event_callback:
                    await event_callback({"type": "reasoning_delta", "content": reasoning})
            content = delta.get("content")
            if content:
                content_parts.append(content)
                if event_callback:
                    await event_callback({"type": "assistant_delta", "content": content})
            for tc in delta.get("tool_calls") or []:
                raw_idx = tc.get("index")
                idx = raw_idx if isinstance(raw_idx, int) else 0
                slot = partial_calls.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                if tc.get("id"):
                    slot["id"] = tc["id"]
                fn = tc.get("function") or {}
                if fn.get("name"):
                    slot["name"] += fn["name"]
                if fn.get("arguments"):
                    slot["arguments"] += fn["arguments"]
            if choice.get("finish_reason"):
                finish_reason = choice["finish_reason"]

    message: Dict[str, Any] = {
        "role": "assistant",
        "content": "".join(content_parts) or None,
    }
    if reasoning_parts:
        message["_reasoning"] = "".join(reasoning_parts)
    if partial_calls:
        message["tool_calls"] = [
            {
                "id": partial_calls[i]["id"] or f"call_{i}",
                "type": "function",
                "function": {
                    "name": partial_calls[i]["name"],
                    "arguments": partial_calls[i]["arguments"] or "{}",
                },
            }
            for i in sorted(partial_calls)
        ]
    if finish_reason:
        message["finish_reason"] = finish_reason
    if usage_data is not None:
        message["_usage"] = usage_data
    return message


async def _await_cancellable(coro: Awaitable[Any], cancel_event: Optional[Any]) -> Any:
    """Await a coroutine while racing against cancel_event; cancels the task if aborted."""
    if cancel_event is None:
        return await coro
    if cancel_event.is_set():
        task = asyncio.ensure_future(coro)
        task.cancel()
        try:
            await task
        except BaseException:
            pass
        raise asyncio.CancelledError()
    main_task = asyncio.ensure_future(coro)
    wait_task = asyncio.ensure_future(cancel_event.wait())
    done, pending = await asyncio.wait({main_task, wait_task}, return_when=asyncio.FIRST_COMPLETED)
    for p in pending:
        p.cancel()
        try:
            await p
        except BaseException:
            pass
    if main_task in done:
        return main_task.result()
    raise asyncio.CancelledError()


class AgentEngine:
    """Core autonomous agent execution loop."""

    def __init__(
        self,
        config: HarnessConfig,
        policy: Optional[Any] = None,
        repro_engine: Optional[Any] = None,
        memory_store: Optional[ExperientialMemoryStore] = None,
        workspace_root: Optional[str | Path] = None,
        browser_manager: Optional[Any] = None,
    ):
        self.config = config
        self.workspace_root = Path(workspace_root or config.workspace_root)
        self.client = LLMClient(config.default_model)
        self.compactor = ContextCompactor()
        self._active_event_callback: Optional[EventCallback] = None
        self._active_custom_client: Optional[LLMClient] = None
        self._active_cancel_event: Optional[Any] = None
        self.tools = ToolRegistry(
            self.workspace_root,
            policy=policy,
            world=build_world(config),
            media_config=config.media,
            browser_manager=browser_manager,
            subagent_runner=self._run_child_subagent,
            enable_diagnostics=config.enable_lsp_diagnostics,
        )
        self.repro_engine = repro_engine
        self.evidence_graph = EvidenceGraph()
        self.memory_store = memory_store
        self.checkpoint = WorkspaceCheckpoint(self.workspace_root)
        self.turn_checkpoints = TurnCheckpointStore(self.workspace_root)
        self._run_tool_errors = 0

    async def _run_child_subagent(self, task: str, role: str = "research", max_iterations: int = 8) -> str:
        """Spawn an isolated read-only subagent with its own context window."""
        if self._active_event_callback:
            await self._active_event_callback({
                "type": "subagent_start",
                "role": role,
                "task": task[:200],
            })
        child = AgentEngine(
            self.config,
            policy=AccessPolicy.read_only(),
            workspace_root=self.workspace_root,
        )
        child_prompt = (
            f"You are a focused read-only subagent (Role: {role}). "
            "Investigate the assigned task using read/search/navigation tools and return a concise, factual report.\n\n"
            f"TASK:\n{task}"
        )
        convo = await child.run_turn(
            [{"role": "user", "content": child_prompt}],
            max_iterations=max_iterations,
            epoch_budget=0,
            custom_client=self._active_custom_client,
            cancel_event=self._active_cancel_event,
        )
        summary = ""
        for msg in reversed(convo):
            if msg.get("role") == "assistant" and msg.get("content"):
                summary = str(msg["content"])
                break
        if self._active_event_callback:
            await self._active_event_callback({
                "type": "subagent_end",
                "role": role,
                "summary": summary[:300],
            })
        return summary or "(Subagent produced no text output)"

    def _build_system_prompt(self) -> str:
        """Compose the system prompt: base prompt + project rules + scratchpad + evidence table.

        Tier 4 (project rules) is loaded from TOWIU.md, falling back to
        .towiu/rules.md. Tier 2 (task scratchpad) is .towiu/scratchpad.md.
        Both are advisory context: a corrupt or unreadable file must never
        prevent a turn from running.
        """
        base_prompt = SYSTEM_PROMPT
        workspace = self.workspace_root

        rules_file = workspace / "TOWIU.md"
        if not rules_file.exists():
            rules_file = workspace / ".towiu" / "rules.md"
        if rules_file.exists():
            try:
                rules_text = rules_file.read_text(encoding="utf-8", errors="replace").strip()
                if rules_text:
                    base_prompt += (
                        f"\n\n[PROJECT SPECIFIC RULES & CONVENTIONS ({rules_file.name})]:\n"
                        f"{rules_text}\n"
                    )
            except Exception:
                pass

        scratchpad_file = workspace / ".towiu" / "scratchpad.md"
        if scratchpad_file.exists():
            try:
                sp_text = scratchpad_file.read_text(encoding="utf-8", errors="replace").strip()
                if sp_text:
                    base_prompt += f"\n\n[ACTIVE TASK SCRATCHPAD (.towiu/scratchpad.md)]:\n{sp_text}\n"
            except Exception:
                pass

        if self.evidence_graph and self.evidence_graph.nodes:
            evidence_table = self.evidence_graph.format_evidence_table()
            if evidence_table:
                base_prompt += f"\n\n{evidence_table}\n"

        # Aider-style Repository Map: structural skeleton of classes and functions
        try:
            from towiu.repomap import RepoMapGenerator
            repo_map = RepoMapGenerator(workspace, max_tokens=1000).generate_map()
            if repo_map:
                base_prompt += f"\n\n{repo_map}\n"
        except Exception:
            pass

        return base_prompt

    def _token_budget(self, model_config: ModelProviderConfig) -> int:
        """Trigger compaction at `compaction_threshold` of the window, but never
        so late that the next completion cannot fit."""
        threshold = int(model_config.context_window * self.config.compaction_threshold)
        headroom = model_config.context_window - model_config.max_tokens - 4096
        return max(2048, min(threshold, headroom))

    async def _maybe_compact(
        self,
        convo: List[Dict[str, Any]],
        model_config: ModelProviderConfig,
        event_callback: Optional[EventCallback],
    ) -> List[Dict[str, Any]]:
        budget = self._token_budget(model_config)
        if estimate_tokens(convo) <= budget:
            return convo
        compacted = self.compactor.compact_conversation(convo, evidence_graph=self.evidence_graph)
        if event_callback:
            await event_callback({
                "type": "context_compacted",
                "tokens_before": estimate_tokens(convo),
                "tokens_after": estimate_tokens(compacted),
            })
        return compacted

    async def run_turn(
        self,
        messages: List[Dict[str, Any]],
        max_iterations: int = 25,
        epoch_budget: int = 8,
        event_callback: Optional[EventCallback] = None,
        custom_client: Optional[LLMClient] = None,
        approval_handler: Optional[ApprovalHandler] = None,
        session_log: Optional[Any] = None,
        cancel_event: Optional[Any] = None,
        steer_queue: Optional[asyncio.Queue[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Run an autonomous multi-turn loop until completion or tool budget exhausted.

        cancel_event: an asyncio.Event; when set, the turn unwinds cleanly
        with a 'cancelled' event (no partial tool executions left dangling).
        epoch_budget: interval for Strategic Forgetting resets (UC Berkeley / Stanford / Bespoke Labs).
        steer_queue: an asyncio.Queue[str]; operator mid-run steering directives.
        """
        llm = custom_client or self.client
        model_config = custom_client.config if custom_client else self.config.default_model
        self._active_event_callback = event_callback
        self._active_custom_client = custom_client
        self._active_cancel_event = cancel_event

        # Discover & register any workspace MCP server tools (.mcp.json) once per turn
        if self.config.enable_mcp:
            try:
                from towiu.mcp_client import MCPClientManager
                mcp = MCPClientManager(self.workspace_root)
                if mcp.configs:
                    await mcp.discover_all()
                    self.tools.register_mcp_tools(mcp)
            except Exception:
                pass

        # Load Tier 4 (Project Rules: TOWIU.md or .towiu/rules.md) & Tier 2 (Scratchpad)
        base_prompt = self._build_system_prompt()
        rules_file = self.workspace_root / "TOWIU.md"
        if not rules_file.exists():
            rules_file = self.workspace_root / ".towiu" / "rules.md"

        # Ensure system prompt is present and remember any caller override + lesson block
        caller_system_override: Optional[str] = None
        convo: List[Dict[str, Any]] = []
        if not messages or messages[0].get("role") != "system":
            convo.append({"role": "system", "content": base_prompt})
        else:
            # A caller-supplied system prompt replaces the base prompt, but
            # project rules and the scratchpad must still be injected.
            first = dict(messages[0])
            injected = base_prompt.replace(SYSTEM_PROMPT, "", 1).strip()
            caller_system_override = str(first.get("content") or "")
            first["content"] = caller_system_override
            if injected:
                first["content"] = f"{first['content']}\n\n{injected}"
            convo.append(first)
            messages = messages[1:]
        convo.extend(messages)

        # ReHarness streaming memory: retrieve lessons relevant to THIS task
        # and revise them when the run finishes (normal agent path — the
        # meta-harness did this before; ordinary turns never touched memory).
        self._run_tool_errors = 0
        self._last_verification_output = ""
        retrieved_lessons: List[Dict[str, Any]] = []
        lessons_system_msg: Optional[Dict[str, Any]] = None
        if self.memory_store is not None:
            task_text = " ".join(
                str(m.get("content", "")) for m in messages
                if isinstance(m.get("content"), str)
            )[:600]
            retrieved_lessons = self.memory_store.retrieve(task_text, top_k=3)
            if retrieved_lessons:
                lessons_block = "\n".join(
                    f"- {l.get('lesson', '')} (prior task: {l.get('task_signature', '')})"
                    for l in retrieved_lessons
                )
                lessons_system_msg = {
                    "role": "system",
                    "content": (
                        "[LESSONS FROM PRIOR TASKS — apply where relevant, "
                        "verify before trusting]:\n" + lessons_block
                    ),
                }
                convo.append(lessons_system_msg)

        # Baseline checkpoint before iteration 0 so an initial failing epoch
        # never snapshots its broken workspace as the "best" state.
        if epoch_budget > 0:
            self.checkpoint.maybe_capture(0.5)

        if session_log:
            turn_idx = len(session_log.load())
            self.turn_checkpoints.capture_turn(turn_idx)
            session_log.append({"type": "turn_start", "messages": messages, "checkpoint_turn": turn_idx})
        for m in messages:
            if m.get("role") == "user":
                if session_log:
                    session_log.append({"type": "user_message", "content": m.get("content", "")})
                break

        tool_schemas = self.tools.get_openai_tools()
        verification_cycles = 0  # repro-verification retry budget
        gate_verdict: Optional[bool] = None  # last repro-gate outcome this run

        for iteration in range(max_iterations):
            if cancel_event is not None and cancel_event.is_set():
                if event_callback:
                    await event_callback({"type": "cancelled", "reason": "operator"})
                if session_log:
                    session_log.append({"type": "turn_done", "reason": "cancelled"})
                return convo

            # Mid-Run Steering:
            # If the operator injected a directive mid-flight, incorporate it into context immediately.
            if steer_queue is not None:
                while not steer_queue.empty():
                    try:
                        steer_directive = steer_queue.get_nowait()
                        if steer_directive:
                            convo.append({
                                "role": "user",
                                "content": (
                                    f"[OPERATOR MID-FLIGHT STEER]: {steer_directive}\n"
                                    "This is an immediate live steering instruction from the operator. "
                                    "Adjust your current plan, target files, and actions according to this directive."
                                ),
                            })
                            if event_callback:
                                await event_callback({
                                    "type": "steer_injected",
                                    "content": steer_directive,
                                    "iteration": iteration + 1,
                                })
                            if session_log:
                                session_log.append({
                                    "type": "operator_steer",
                                    "content": steer_directive,
                                    "iteration": iteration + 1,
                                })
                    except asyncio.QueueEmpty:
                        break

            # Strategic Forgetting (Scaling Discovery Requires Forgetting - UC Berkeley / Stanford / Bespoke Labs)
            # When an epoch boundary is reached without completion, wipe dialogue history to break anchoring.
            if epoch_budget > 0 and iteration > 0 and iteration % epoch_budget == 0:
                epoch_verdict: Optional[bool] = None
                if self.repro_engine is not None:
                    epoch_verdict = await self._verify_repro_scripts(None)
                    # LongHarness lifecycle: the epoch-boundary gate is evidence —
                    # feed its outcome back into the EvidenceGraph.
                    self._apply_verification_to_evidence(
                        epoch_verdict,
                        getattr(self, "_last_verification_output", ""),
                        iteration,
                    )
                is_passing = epoch_verdict is True
                gate_verdict = epoch_verdict
                # Forgetting paper: checkpoint the workspace BEFORE wiping so
                # the reset restarts from the best state found so far.
                # Scoring: passing > no-gate > failing; ties keep the earlier
                # (established) state so a plateau cannot churn the best away.
                state_score = (
                    2.0 if epoch_verdict is True
                    else 1.0 if epoch_verdict is None
                    else 0.0
                )
                self.checkpoint.maybe_capture(state_score)
                if not is_passing:
                    restored = self.checkpoint.restore_best()
                    orig_goal = ""
                    for m in convo:
                        if m.get("role") == "user" and isinstance(m.get("content"), str):
                            orig_goal = m["content"]
                            break
                    last_err = getattr(self, "_last_verification_output", "") or "Previous attempt did not achieve passing verification."
                    if event_callback:
                        await event_callback({
                            "type": "strategic_forgetting_reset",
                            "epoch": iteration // epoch_budget,
                            "iteration": iteration,
                            "preserved_evidence_nodes": len(self.evidence_graph.nodes),
                            "restored_best_checkpoint": restored,
                            "checkpoint_score": self.checkpoint.best_score if restored else None,
                        })
                    if session_log:
                        session_log.append({
                            "type": "strategic_forgetting_reset",
                            "epoch": iteration // epoch_budget,
                            "iteration": iteration,
                        })
                    rebuilt_sys = self._build_system_prompt()
                    if caller_system_override is not None:
                        injected = rebuilt_sys.replace(SYSTEM_PROMPT, "", 1).strip()
                        rebuilt_sys = f"{caller_system_override}\n\n{injected}" if injected else caller_system_override
                    convo = [{"role": "system", "content": rebuilt_sys}]
                    if lessons_system_msg is not None:
                        convo.append(lessons_system_msg)
                    convo.append({
                        "role": "user",
                        "content": (
                            f"[STRATEGIC FORGETTING RESET - EPOCH {iteration // epoch_budget + 1}]\n"
                            "Dialogue history has been reset to eliminate cognitive anchoring and sunk-cost bias.\n"
                            "The stateful Evidence Graph has been preserved above.\n"
                            f"Goal:\n{orig_goal[:500]}\n\n"
                            f"Prior Status / Error:\n{last_err[:600]}\n\n"
                            "Formulate an orthogonal strategy from first principles. Do NOT repeat prior dead-ends."
                        ),
                    })

            if event_callback:
                await event_callback({"type": "iteration_start", "iteration": iteration + 1})

            convo = await self._maybe_compact(convo, model_config, event_callback)

            try:
                message = await _await_cancellable(
                    _accumulate_stream(llm, convo, tool_schemas, event_callback),
                    cancel_event,
                )
            except asyncio.CancelledError:
                if event_callback:
                    await event_callback({"type": "cancelled", "reason": "operator"})
                if session_log:
                    session_log.append({"type": "turn_done", "reason": "cancelled"})
                return convo

            provider_usage = message.pop("_usage", None)
            reasoning_trace = message.pop("_reasoning", None)
            est_toks = estimate_tokens(convo + [message])
            prompt_toks = (
                int(provider_usage.get("prompt_tokens", 0))
                if isinstance(provider_usage, dict) and provider_usage.get("prompt_tokens")
                else est_toks
            )
            completion_toks = (
                int(provider_usage.get("completion_tokens", 0))
                if isinstance(provider_usage, dict) and provider_usage.get("completion_tokens")
                else 0
            )
            cached_toks = 0
            if isinstance(provider_usage, dict):
                details = provider_usage.get("prompt_tokens_details") or {}
                if isinstance(details, dict):
                    cached_toks = int(details.get("cached_tokens", 0) or 0)
            ctx_window = max(1, int(model_config.context_window or 65536))
            if event_callback:
                await event_callback({
                    "type": "usage_update",
                    "prompt_tokens": prompt_toks,
                    "completion_tokens": completion_toks,
                    "cached_tokens": cached_toks,
                    "context_window": ctx_window,
                    "utilization_pct": round(min(100.0, (prompt_toks / ctx_window) * 100.0), 1),
                })

            convo.append(message)
            if session_log:
                session_log.append({"type": "assistant_message", "message": message})

            content = message.get("content")
            tool_calls = message.get("tool_calls")

            if (content or reasoning_trace) and event_callback:
                ev_msg: Dict[str, Any] = {"type": "assistant_message", "content": content or ""}
                if reasoning_trace:
                    ev_msg["reasoning"] = reasoning_trace
                await event_callback(ev_msg)

            if not tool_calls:
                # Agent decided it finished its task — but if reproduction
                # scripts are registered, they must pass before "done" counts.
                if self.repro_engine is not None and verification_cycles < 2:
                    verdict = await self._verify_repro_scripts(event_callback)
                    gate_verdict = verdict
                    # LongHarness lifecycle: gate outcomes update evidence state
                    # (VERIFIED on pass, REFUTED for implicated files on fail).
                    self._apply_verification_to_evidence(
                        verdict, getattr(self, "_last_verification_output", ""), iteration
                    )
                    if verdict is False:
                        verification_cycles += 1
                        convo.append({
                            "role": "user",
                            "content": (
                                "[VERIFICATION GATE] Your turn was stopped, but registered reproduction "
                                "scripts are still failing. Fix the code and re-verify before declaring "
                                "completion. Do not stop until the reproduction scripts pass.\n\n"
                                f"Failing verification output:\n{getattr(self, '_last_verification_output', '')}"
                            ),
                        })
                        if session_log:
                            session_log.append({"type": "verification_gate", "result": "failed", "cycle": verification_cycles})
                        continue

                if event_callback:
                    await event_callback({"type": "done", "reason": "stop"})
                if session_log:
                    session_log.append({"type": "turn_done", "reason": "stop"})
                break

            # Execute tool calls (batching consecutive read-only calls concurrently!)
            deferred_multimodal_msgs: List[Dict[str, Any]] = []
            prepared_calls: List[Dict[str, Any]] = []
            for tool_call in tool_calls:
                fn = tool_call["function"]
                fn_name = fn["name"]
                raw_args = fn["arguments"]
                call_id = tool_call.get("id", f"call_{fn_name}")

                parse_error: Optional[str] = None
                try:
                    parsed = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                    if not isinstance(parsed, dict):
                        parse_error = f"Tool arguments must be a JSON object, got {type(parsed).__name__}"
                        args = {}
                    else:
                        args = parsed
                except Exception as e:
                    parse_error = f"Invalid JSON arguments for '{fn_name}': {e}"
                    args = {}

                if event_callback:
                    await event_callback({
                        "type": "tool_call_start",
                        "tool": fn_name,
                        "arguments": args,
                        "call_id": call_id,
                    })

                if parse_error is not None:
                    prepared_calls.append({
                        "fn_name": fn_name,
                        "args": args,
                        "call_id": call_id,
                        "parse_error": parse_error,
                        "parallel_ok": False,
                    })
                    continue

                impact = assess_tool_call(fn_name, args, self.workspace_root)
                if event_callback:
                    await event_callback({
                        "type": "impact_notice",
                        "tool": fn_name,
                        "call_id": call_id,
                        "impact": impact.model_dump(),
                    })

                impact_gated = (
                    self.config.require_impact_confirmation
                    and impact.at_least(self.config.impact_approval_level)
                )
                needs_approval = approval_handler is not None and (
                    self._requires_approval(fn_name) or impact_gated
                )
                prepared_calls.append({
                    "fn_name": fn_name,
                    "args": args,
                    "call_id": call_id,
                    "parse_error": None,
                    "impact": impact,
                    "impact_gated": impact_gated,
                    "needs_approval": needs_approval,
                    "parallel_ok": (fn_name in READ_ONLY_TOOL_NAMES and not needs_approval),
                })

            # Run all non-gated read-only calls concurrently if >= 2 are read-only
            parallel_results: Dict[int, ToolResult] = {}
            parallel_indices = [idx for idx, item in enumerate(prepared_calls) if item["parallel_ok"]]
            if len(parallel_indices) >= 2:
                try:
                    gathered = await _await_cancellable(
                        asyncio.gather(
                            *(
                                self.tools.execute(prepared_calls[idx]["fn_name"], prepared_calls[idx]["args"])
                                for idx in parallel_indices
                            )
                        ),
                        cancel_event,
                    )
                    for idx, res in zip(parallel_indices, gathered):
                        parallel_results[idx] = res
                except asyncio.CancelledError:
                    if event_callback:
                        await event_callback({"type": "cancelled", "reason": "operator"})
                    if session_log:
                        session_log.append({"type": "turn_done", "reason": "cancelled"})
                    return convo

            for idx, item in enumerate(prepared_calls):
                fn_name = item["fn_name"]
                args = item["args"]
                call_id = item["call_id"]

                if item["parse_error"] is not None:
                    result = ToolResult(
                        tool_name=fn_name,
                        success=False,
                        output="",
                        error=item["parse_error"],
                    )
                    tool_output = f"Error: {item['parse_error']}"
                    self._run_tool_errors += 1
                elif idx in parallel_results:
                    result = parallel_results[idx]
                    tool_output = result.output if result.success else f"Error: {result.error}"
                    if not result.success:
                        self._run_tool_errors += 1
                else:
                    approved = True
                    if item["needs_approval"]:
                        decision = await approval_handler({
                            "tool": fn_name,
                            "arguments": args,
                            "call_id": call_id,
                            "impact": item["impact"].model_dump(),
                            "reason": (
                                "high-impact action requires confirmation"
                                if item["impact_gated"] and not self._requires_approval(fn_name)
                                else "policy requires confirmation for this tool"
                            ),
                        })
                        approved = bool(decision)

                    if approved:
                        try:
                            result = await _await_cancellable(
                                self.tools.execute(fn_name, args),
                                cancel_event,
                            )
                        except asyncio.CancelledError:
                            if event_callback:
                                await event_callback({"type": "cancelled", "reason": "operator"})
                            if session_log:
                                session_log.append({"type": "turn_done", "reason": "cancelled"})
                            return convo
                        tool_output = result.output if result.success else f"Error: {result.error}"
                        if not result.success:
                            self._run_tool_errors += 1
                    else:
                        result = ToolResult(
                            tool_name=fn_name,
                            success=False,
                            output="",
                            error="Denied by operator: human approval was not granted for this command.",
                        )
                        tool_output = f"Error: {result.error}"

                # Emit live browser viewport & telemetry to the UI Browser tab
                browser_screenshot_url: Optional[str] = None
                if result.metadata and isinstance(result.metadata.get("browser_state"), dict):
                    bstate = result.metadata["browser_state"]
                    if bstate.get("screenshot_b64"):
                        browser_screenshot_url = str(bstate["screenshot_b64"])
                    if event_callback:
                        await event_callback({"type": "browser_state", "state": bstate})

                # Prune oversized outputs before they enter context or the log,
                # but never prune image data URLs — they are multimodal payload.
                if not tool_output.startswith("data:image/"):
                    tool_output = self.compactor.prune_tool_output(fn_name, tool_output)

                if event_callback:
                    await event_callback({
                        "type": "tool_call_end",
                        "tool": fn_name,
                        "output": tool_output if not tool_output.startswith("data:image/") else "[image data URL]",
                        "success": result.success,
                        "call_id": call_id,
                    })
                if session_log:
                    session_log.append({
                        "type": "tool_result",
                        "tool": fn_name,
                        "call_id": call_id,
                        "output": tool_output if not tool_output.startswith("data:image/") else "[image data URL]",
                        "success": result.success,
                    })

                # Append tool result to conversation
                convo.append({
                    "role": "tool",
                    "tool_call_id": call_id,
                    "name": fn_name,
                    "content": tool_output,
                })

                # LongHarness Evidence Lifecycle:
                # 1. Invalidate evidence for modified files
                if fn_name in ("patch_file_content", "write_file", "apply_unified_diff") and result.success:
                    target_file = str(args.get("file_path") or args.get("path") or args.get("target_file") or "")
                    if target_file:
                        invalidated = self.evidence_graph.invalidate_for_file(target_file)
                        if invalidated and event_callback:
                            await event_callback({"type": "evidence_invalidated", "file": target_file, "nodes_stale": invalidated})
                # 2. Extract grounded symbol/file observations from read_file
                elif fn_name == "read_file" and result.success:
                    target_file = str(args.get("file_path") or args.get("path") or "")
                    if target_file and result.output:
                        # LongHarness lifecycle refresh: re-reading a file
                        # re-opens its STALE evidence for verification.
                        refreshed = self.evidence_graph.refresh_stale(target_file)
                        if refreshed and event_callback:
                            await event_callback({
                                "type": "evidence_refreshed",
                                "file": target_file,
                                "nodes_reopened": refreshed,
                            })
                        lines = result.output.splitlines()
                        stripped_lines = [re.sub(r"^\s*\d+\s*\|\s*", "", l).strip() for l in lines]
                        defs = [
                            l for l in stripped_lines
                            if l.startswith(("def ", "class ", "async def ", "export function ", "export async function ", "func ", "fn "))
                        ][:3]
                        if defs:
                            for d in defs:
                                sym = (
                                    d.split("(")[0]
                                    .replace("export async function ", "")
                                    .replace("export function ", "")
                                    .replace("async def ", "")
                                    .replace("def ", "")
                                    .replace("class ", "")
                                    .replace("func ", "")
                                    .replace("fn ", "")
                                    .strip()
                                )
                                self.evidence_graph.add_evidence(
                                    target_file=target_file,
                                    fact=f"Defines `{sym}`",
                                    symbol_or_scope=sym,
                                    snippet=d[:60],
                                    turn=iteration,
                                    status=EvidenceStatus.ACTIVE,
                                )

                # 3. Richer fact extraction: pytest failures are grounded
                # evidence about which tests currently break.
                if fn_name == "run_terminal_command" and tool_output:
                    for m in re.findall(r"FAILED (\S+?::\S+)", tool_output)[:2]:
                        test_file, _, test_name = m.partition("::")
                        self.evidence_graph.add_evidence(
                            target_file=test_file,
                            fact=f"Failing test `{test_name}`",
                            symbol_or_scope=test_name,
                            snippet=m[:80],
                            turn=iteration,
                            status=EvidenceStatus.ACTIVE,
                        )

                # Multimodal round-trip: buffer image_url user messages so every
                # role="tool" message stays contiguous immediately after assistant.tool_calls.
                if tool_output.startswith("data:image/"):
                    deferred_multimodal_msgs.append({
                        "role": "user",
                        "content": [
                            {"type": "text", "text": f"[Image loaded from workspace via {fn_name}]"},
                            {"type": "image_url", "image_url": {"url": tool_output}},
                        ],
                    })
                elif browser_screenshot_url and browser_screenshot_url.startswith("data:image/"):
                    deferred_multimodal_msgs.append({
                        "role": "user",
                        "content": [
                            {"type": "text", "text": f"[Browser viewport after {fn_name}]"},
                            {"type": "image_url", "image_url": {"url": browser_screenshot_url}},
                        ],
                    })

            if deferred_multimodal_msgs:
                convo.extend(deferred_multimodal_msgs)
        else:
            if event_callback:
                await event_callback({"type": "done", "reason": "max_iterations"})
            if session_log:
                session_log.append({"type": "turn_done", "reason": "max_iterations"})

        # ReHarness streaming backward revision: score the lessons that were
        # actually retrieved for THIS instance by the run's outcome. A
        # cancelled run returns early and never revises (no signal).
        if self.memory_store is not None and retrieved_lessons:
            if gate_verdict is True:
                delta = 1.0
            elif gate_verdict is False:
                delta = -1.5
            elif self._run_tool_errors >= 3:
                delta = -1.0
            else:
                delta = 0.0
            if delta:
                revised = self.memory_store.revise(
                    [l.get("task_signature", "") for l in retrieved_lessons],
                    delta,
                )
                if event_callback:
                    await event_callback({
                        "type": "backward_revision",
                        "delta": delta,
                        "revised_lessons": revised,
                    })

        return convo

    def _requires_approval(self, tool_name: str) -> bool:
        policy = self.tools.policy
        if not policy.require_human_confirmation_for_commands:
            return False
        return self.tools._tool_scopes.get(tool_name) == AccessScope.EXECUTE_TERMINAL

    async def _verify_repro_scripts(self, event_callback: Optional[EventCallback]) -> Optional[bool]:
        """Run all registered reproduction scripts.

        Returns None when no scripts are registered (no gate), False when any
        fail (the agent must keep working), True when all pass. The failing
        output is surfaced to the agent as a normal tool result.
        """
        repro = self.repro_engine
        scripts = sorted(repro.repro_dir.glob("*")) if hasattr(repro, "repro_dir") else []
        scripts = [s for s in scripts if s.is_file() and not s.name.startswith(".")]
        if not scripts:
            return None

        all_passed = True
        failing_outputs: List[str] = []
        last_output = ""
        for script in scripts:
            status = await repro.execute_repro_script(script.name)
            passed = status.current_passed
            all_passed = all_passed and passed
            if event_callback:
                await event_callback({
                    "type": "verification_gate",
                    "tool": "repro_verify",
                    "script": script.name,
                    "passed": passed,
                    "output": status.output[:2000],
                })
            last_output = status.output[:2000]
            if not passed:
                failing_outputs.append(f"[{script.name}]\n{status.output[:1000]}")
        self._last_verification_output = (
            "\n\n".join(failing_outputs)[:2000] if failing_outputs else last_output
        )
        return all_passed

    def _apply_verification_to_evidence(
        self, verdict: Optional[bool], output: str, turn: int
    ) -> None:
        """Feed a reproduction-gate outcome back into the EvidenceGraph.

        LongHarness evidence lifecycle: an all-pass promotes every non-refuted
        node to VERIFIED (the gate is workspace-level confirmation); a failure
        refutes nodes for files implicated in the failing output, so the
        correction propagates back to the evidence that led the task astray.
        `verdict is None` (no scripts registered) never mutates the graph.
        """
        if verdict is None:
            return
        if verdict:
            self.evidence_graph.mark_verified(turn=turn)
            return
        output = output or ""
        implicated = set(re.findall(r"[\w./\\-]+\.py", output))
        for name in sorted(implicated):
            rel = name.replace("\\", "/").lstrip("./")
            # Guard against ultra-short/noisy tokens from free-form prose.
            if len(rel) < 5:
                continue
            self.evidence_graph.mark_refuted(target_file=rel, reason=output[:200])
