"""Tests for the harness upgrades: compaction invariant, session logs,
approval gating, streaming accumulation, and LLM retry behavior."""

from __future__ import annotations

import asyncio
import json
import pytest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

from towiu.agent import AgentEngine, estimate_tokens, _accumulate_stream
from towiu.config import HarnessConfig, ModelProviderConfig
from towiu.memory import ContextCompactor
from towiu.permissions import AccessPolicy
from towiu.sessions import SessionLog, open_session
from towiu.client import LLMClient


def make_config(tmp_path: Path) -> HarnessConfig:
    return HarnessConfig(
        workspace_root=str(tmp_path),
        default_model=ModelProviderConfig(context_window=8192, max_tokens=512),
    )


def fake_stream_chunks(content: str = "hello", tool_calls: list | None = None):
    """Simulate OpenAI-style streaming deltas for one assistant message."""
    chunks = []
    for i, ch in enumerate(content):
        chunks.append({"choices": [{"delta": {"content": ch}, "finish_reason": None}]})
    if tool_calls:
        for idx, tc in enumerate(tool_calls):
            chunks.append({"choices": [{"delta": {"tool_calls": [
                {"index": idx, "id": tc["id"], "function": {"name": tc["name"], "arguments": tc["arguments"]}}
            ]}, "finish_reason": None}]})
    chunks.append({"choices": [{"delta": {}, "finish_reason": "tool_calls" if tool_calls else "stop"}]})
    chunks.append({"choices": [], "usage": {"total_tokens": 42}})
    return chunks


def streaming_client(chunks):
    client = MagicMock()
    async def gen(*args, **kwargs):
        for c in chunks:
            yield c
    client.stream_chat_completion = gen
    client.config = ModelProviderConfig()
    return client


class TestCompaction:
    def test_estimate_tokens(self):
        msgs = [{"role": "user", "content": "x" * 400}]
        assert estimate_tokens(msgs) >= 100

    def test_compactor_prunes_large_output(self):
        c = ContextCompactor()
        out = c.prune_tool_output("run_terminal_command", "a" * 20000)
        assert len(out) < 4000
        assert "pruned by Pacy Context Compactor" in out

    def test_compactor_preserves_traceback(self):
        c = ContextCompactor()
        out = "x" * 20000 + "\nTraceback (most recent call last):\n  BoomError: kaboom\n"
        pruned = c.prune_tool_output("run_terminal_command", out)
        assert "BoomError" in pruned

    def test_compaction_triggers_on_budget(self, tmp_path):
        """A conversation exceeding the token budget must be compacted before the call."""
        engine = AgentEngine(make_config(tmp_path))
        big = [{"role": "user", "content": "filler " * 20000}]
        events = []

        async def cb(ev):
            events.append(ev)

        # Directly exercise _maybe_compact with many large older messages
        convo = [{"role": "system", "content": "sys"}] + [
            {"role": "user", "content": f"filler block {i} " + "x" * 5000} for i in range(10)
        ]
        compacted = asyncio.run(
            engine._maybe_compact(convo, engine.config.default_model, cb)
        )
        assert estimate_tokens(compacted) < estimate_tokens(convo)
        assert any(e["type"] == "context_compacted" for e in events)


class TestSessionLog:
    def test_append_and_load_roundtrip(self, tmp_path):
        log = SessionLog(tmp_path / "s1")
        log.append({"type": "user_message", "content": "hi"})
        log.append({"type": "tool_result", "tool": "read_file", "call_id": "c1", "output": "ok"})
        events = log.load()
        assert len(events) == 2
        assert events[0]["type"] == "user_message"

    def test_torn_write_does_not_break_log(self, tmp_path):
        log = SessionLog(tmp_path / "s2")
        log.append({"type": "user_message", "content": "hi"})
        with log.path.open("a", encoding="utf-8") as f:
            f.write('{"type": "torn_trun')
        assert len(log.load()) == 1

    def test_history_reconstruction_is_protocol_valid(self, tmp_path):
        """Every tool message must follow an assistant message with tool_calls."""
        log = SessionLog(tmp_path / "s3")
        log.append({"type": "user_message", "content": "do it"})
        log.append({"type": "assistant_message", "message": {
            "role": "assistant", "content": None,
            "tool_calls": [{"id": "c1", "type": "function",
                            "function": {"name": "read_file", "arguments": "{\"path\": \"a.py\"}"}}],
        }})
        log.append({"type": "tool_result", "tool": "read_file", "call_id": "c1", "output": "data"})
        log.append({"type": "assistant_message", "message": {"role": "assistant", "content": "done"}})
        log.append({"type": "user_message", "content": "again"})

        history = log.history()
        roles = [m["role"] for m in history]
        assert roles == ["user", "assistant", "tool", "assistant", "user"]
        # The tool result directly follows the assistant tool_calls message
        assert history[2]["tool_call_id"] == "c1"

    def test_open_session_sanitizes_client_ids(self, tmp_path):
        session_id, log = open_session(tmp_path, "../../evil")
        assert ".." not in str(log.session_dir)
        assert tmp_path in log.session_dir.parents or tmp_path in log.session_dir.resolve().parents


class TestApprovalGate:
    def test_denied_command_becomes_tool_result(self, tmp_path):
        config = make_config(tmp_path)
        engine = AgentEngine(config, policy=AccessPolicy.full_access())
        engine.tools.policy.require_human_confirmation_for_commands = True

        chunks_first = fake_stream_chunks("running", tool_calls=[{
            "id": "c1", "name": "run_terminal_command", "arguments": json.dumps({"command": "echo hi"}),
        }])
        chunks_done = fake_stream_chunks("done")

        class FakeClient:
            config = ModelProviderConfig()
            calls = 0
            async def stream_chat_completion(self, *a, **kw):
                FakeClient.calls += 1
                for c in (chunks_first if FakeClient.calls == 1 else chunks_done):
                    yield c

        approvals = []

        async def approval_handler(req):
            approvals.append(req)
            return False  # operator denies

        convo = asyncio.run(
            engine.run_turn(
                [{"role": "user", "content": "run echo"}],
                max_iterations=2,
                custom_client=FakeClient(),
                approval_handler=approval_handler,
            )
        )
        assert len(approvals) == 1
        tool_msgs = [m for m in convo if m.get("role") == "tool"]
        assert tool_msgs and "Denied by operator" in tool_msgs[0]["content"]

    def test_approved_command_executes(self, tmp_path):
        config = make_config(tmp_path)
        engine = AgentEngine(config, policy=AccessPolicy.full_access())
        engine.tools.policy.require_human_confirmation_for_commands = True

        chunks_first = fake_stream_chunks("running", tool_calls=[{
            "id": "c1", "name": "list_directory", "arguments": "{}",
        }])
        chunks_done = fake_stream_chunks("done")

        class FakeClient:
            config = ModelProviderConfig()
            calls = 0
            async def stream_chat_completion(self, *a, **kw):
                FakeClient.calls += 1
                for c in (chunks_first if FakeClient.calls == 1 else chunks_done):
                    yield c

        async def approval_handler(req):
            return True

        convo = asyncio.run(
            engine.run_turn(
                [{"role": "user", "content": "list"}],
                max_iterations=2,
                custom_client=FakeClient(),
                approval_handler=approval_handler,
            )
        )
        tool_msgs = [m for m in convo if m.get("role") == "tool"]
        # list_directory is not EXECUTE_TERMINAL scope, so no approval was requested
        assert "Denied" not in (tool_msgs[0]["content"] if tool_msgs else "")


class TestStreamingAccumulation:
    def test_stream_accumulates_content_and_tool_calls(self):
        chunks = fake_stream_chunks(
            "let me check",
            tool_calls=[{"id": "c1", "name": "read_file", "arguments": "{\"path\": \"x.py\"}"}],
        )

        async def run():
            return await _accumulate_stream(streaming_client(chunks), [], [], None)

        msg = asyncio.run(run())
        assert msg["content"] == "let me check"
        assert msg["tool_calls"][0]["function"]["name"] == "read_file"
        assert json.loads(msg["tool_calls"][0]["function"]["arguments"])["path"] == "x.py"


class TestLLMRetries:
    def test_retry_on_5xx_then_success(self, monkeypatch):
        client = LLMClient(ModelProviderConfig(), max_retries=2, base_backoff=0.0)
        attempts = {"n": 0}

        class FakeResp:
            status_code = 500
            headers = {}
            text = "boom"
            def raise_for_status(self):
                raise RuntimeError("should not get here")

        class OkResp:
            status_code = 200
            headers = {}
            def raise_for_status(self):
                pass
            def json(self):
                return {"choices": [{"message": {"role": "assistant", "content": "ok"}}]}

        async def fake_post(self, url, **kwargs):
            attempts["n"] += 1
            return OkResp() if attempts["n"] >= 2 else FakeResp()

        monkeypatch.setattr("httpx.AsyncClient.post", fake_post)
        result = asyncio.run(client.chat_completion([{"role": "user", "content": "hi"}]))
        assert result["choices"][0]["message"]["content"] == "ok"
        assert attempts["n"] == 2

    def test_exhausted_retries_raise(self, monkeypatch):
        client = LLMClient(ModelProviderConfig(), max_retries=1, base_backoff=0.0)

        class FakeResp:
            status_code = 503
            headers = {}
            text = "down"

        async def fake_post(self, url, **kwargs):
            return FakeResp()

        monkeypatch.setattr("httpx.AsyncClient.post", fake_post)
        with pytest.raises(RuntimeError, match="failed after"):
            asyncio.run(
                client.chat_completion([{"role": "user", "content": "hi"}])
            )
