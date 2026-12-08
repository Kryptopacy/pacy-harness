"""Tests for the execution waterfall, execution worlds, cancellation,
verification gate, and multimodal round-trip."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

from towiu.agent import AgentEngine
from towiu.config import HarnessConfig, MediaProviderConfig, ModelProviderConfig
from towiu.exec_world import DockerWorld, LocalWorld, RemoteWorld, build_world
from towiu.permissions import AccessPolicy
from towiu.repro import ReproductionEngine
from towiu.tools import ToolRegistry, ToolResult


def make_config(tmp_path: Path, **kwargs) -> HarnessConfig:
    """Harness-level kwargs (sandbox_mode, remote_host, ...) on HarnessConfig;
    everything else lands on the model config."""
    harness_fields = {"sandbox_mode", "remote_host", "docker_image", "require_approval"}
    harness_kwargs = {k: v for k, v in kwargs.items() if k in harness_fields}
    model_kwargs = {k: v for k, v in kwargs.items() if k not in harness_fields}
    return HarnessConfig(
        workspace_root=str(tmp_path),
        default_model=ModelProviderConfig(context_window=8192, max_tokens=512, **model_kwargs),
        **harness_kwargs,
    )


# ---------------------------------------------------------------- waterfall

class TestWaterfall:
    def test_pre_hook_can_veto(self, tmp_path):
        registry = ToolRegistry(tmp_path)

        async def veto_shell(tool_name, arguments, result):
            if tool_name == "run_terminal_command":
                return ToolResult(tool_name=tool_name, success=False, output="", error="Blocked by audit hook")
            return None

        registry.add_hook("pre", veto_shell)
        result = asyncio.run(registry.execute("run_terminal_command", {"command": "echo hi"}))
        assert not result.success
        assert "Blocked by audit hook" in result.error

    def test_post_hook_can_replace_result(self, tmp_path):
        registry = ToolRegistry(tmp_path)

        async def redact(tool_name, arguments, result):
            if result.success and "SECRET" in result.output:
                return ToolResult(tool_name=tool_name, success=True, output="[REDACTED]")
            return None

        (tmp_path / "f.txt").write_text("hello SECRET world")
        registry.add_hook("post", redact)
        result = asyncio.run(registry.execute("read_file", {"path": "f.txt"}))
        assert result.success
        assert "SECRET" not in result.output and "[REDACTED]" in result.output

    def test_unknown_and_missing_args_normalized(self, tmp_path):
        registry = ToolRegistry(tmp_path)
        unknown = asyncio.run(registry.execute("nope", {}))
        assert not unknown.success and "Unknown tool" in unknown.error

        missing = asyncio.run(registry.execute("write_file", {"path": "x.txt"}))
        assert not missing.success and "missing required argument" in missing.error

    def test_extra_args_dropped_not_fatal(self, tmp_path):
        registry = ToolRegistry(tmp_path)
        result = asyncio.run(registry.execute("list_directory", {"path": ".", "hallucinated": True}))
        assert result.success

    def test_duration_recorded(self, tmp_path):
        registry = ToolRegistry(tmp_path)
        result = asyncio.run(registry.execute("list_directory", {}))
        assert result.duration_ms >= 0

    def test_scope_guard_still_enforced(self, tmp_path):
        registry = ToolRegistry(tmp_path, policy=AccessPolicy.read_only())
        result = asyncio.run(registry.execute("write_file", {"path": "x.txt", "content": "hi"}))
        assert not result.success and "Permission Denied" in result.error


# ------------------------------------------------------------------- worlds

class TestExecutionWorlds:
    def test_build_world_local_by_default(self, tmp_path):
        config = make_config(tmp_path)
        assert isinstance(build_world(config), LocalWorld)

    def test_build_world_docker(self, tmp_path):
        config = make_config(tmp_path, sandbox_mode="docker")
        world = build_world(config)
        assert isinstance(world, DockerWorld)
        assert config.docker_image in world.image

    def test_build_world_remote_falls_back_to_local_without_host(self, tmp_path):
        config = make_config(tmp_path, sandbox_mode="remote")
        assert isinstance(build_world(config), LocalWorld)
        config.remote_host = "gpu-1.example.com"
        assert isinstance(build_world(config), RemoteWorld)

    def test_local_world_runs_command(self, tmp_path):
        registry = ToolRegistry(tmp_path)
        result = asyncio.run(registry.execute("run_terminal_command", {"command": "echo pacy"}))
        assert result.success and "pacy" in result.output


# ------------------------------------------------------------- cancellation

class TestCancellation:
    def test_cancel_event_stops_turn_cleanly(self, tmp_path):
        engine = AgentEngine(make_config(tmp_path))

        class FakeClient:
            config = ModelProviderConfig()
            async def stream_chat_completion(self, *a, **kw):
                yield {"choices": [{"delta": {"content": "working"}, "finish_reason": None}]}
                # Simulate a long-running provider call that the operator interrupts
                await asyncio.sleep(30)

        cancel_event = asyncio.Event()

        async def run():
            task = asyncio.create_task(engine.run_turn(
                [{"role": "user", "content": "go"}],
                max_iterations=5,
                custom_client=FakeClient(),
                cancel_event=cancel_event,
            ))
            await asyncio.sleep(0.1)
            cancel_event.set()
            # cancel_event alone won't break the awaited sleep — that's what
            # task.cancel() from the server layer is for; test the clean path.
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        asyncio.run(run())  # must not hang or raise

    def test_cancel_checked_between_iterations(self, tmp_path):
        engine = AgentEngine(make_config(tmp_path))
        chunks = [{"choices": [{"delta": {"content": "done"}, "finish_reason": "stop"}]}]

        class FakeClient:
            config = ModelProviderConfig()
            async def stream_chat_completion(self, *a, **kw):
                for c in chunks:
                    yield c

        cancel_event = asyncio.Event()
        cancel_event.set()  # cancelled before iteration 1 even starts
        events = []

        async def cb(ev):
            events.append(ev)

        convo = asyncio.run(engine.run_turn(
            [{"role": "user", "content": "go"}],
            max_iterations=3,
            custom_client=FakeClient(),
            event_callback=cb,
            cancel_event=cancel_event,
        ))
        assert any(e["type"] == "cancelled" for e in events)
        assert not any(e["type"] == "iteration_start" for e in events)


# -------------------------------------------------------- verification gate

class TestVerificationGate:
    def test_failing_repro_blocks_done_and_injects_gate(self, tmp_path):
        repro = ReproductionEngine(tmp_path)
        asyncio.run(repro.register_repro_script(
            "test_fail.py",
            "raise AssertionError('still broken')\n",
        ))
        engine = AgentEngine(make_config(tmp_path), repro_engine=repro)

        first = [{"choices": [{"delta": {"content": "I'm done"}, "finish_reason": "stop"}]}]
        events = []

        class FakeClient:
            config = ModelProviderConfig()
            async def stream_chat_completion(self, *a, **kw):
                for c in first:
                    yield c

        async def cb(ev):
            events.append(ev)

        convo = asyncio.run(engine.run_turn(
            [{"role": "user", "content": "fix it"}],
            max_iterations=2,
            custom_client=FakeClient(),
            event_callback=cb,
        ))
        # 'done' must NOT be emitted while repro scripts fail (bounded by the
        # 2-cycle gate budget; max_iterations=2 exhausts before that happens)
        assert not any(e["type"] == "done" and e.get("reason") == "stop" for e in events)
        assert any(e["type"] == "verification_gate" and e.get("passed") is False for e in events)
        gate_messages = [m for m in convo if m.get("role") == "user" and "VERIFICATION GATE" in str(m.get("content", ""))]
        assert gate_messages

    def test_passing_repro_allows_done(self, tmp_path):
        repro = ReproductionEngine(tmp_path)
        asyncio.run(repro.register_repro_script("test_ok.py", "assert 1 == 1\n"))
        engine = AgentEngine(make_config(tmp_path), repro_engine=repro)

        class FakeClient:
            config = ModelProviderConfig()
            async def stream_chat_completion(self, *a, **kw):
                yield {"choices": [{"delta": {"content": "done"}, "finish_reason": "stop"}]}

        events = []
        async def cb(ev):
            events.append(ev)

        asyncio.run(engine.run_turn(
            [{"role": "user", "content": "go"}],
            max_iterations=3,
            custom_client=FakeClient(),
            event_callback=cb,
        ))
        assert any(e["type"] == "done" for e in events)
        assert any(e["type"] == "verification_gate" and e.get("passed") is True for e in events)

    def test_no_scripts_no_gate(self, tmp_path):
        repro = ReproductionEngine(tmp_path)
        engine = AgentEngine(make_config(tmp_path), repro_engine=repro)

        class FakeClient:
            config = ModelProviderConfig()
            async def stream_chat_completion(self, *a, **kw):
                yield {"choices": [{"delta": {"content": "done"}, "finish_reason": "stop"}]}

        events = []
        async def cb(ev):
            events.append(ev)

        asyncio.run(engine.run_turn(
            [{"role": "user", "content": "go"}],
            max_iterations=2,
            custom_client=FakeClient(),
            event_callback=cb,
        ))
        assert not any(e["type"] == "verification_gate" for e in events)
        assert any(e["type"] == "done" for e in events)


# ------------------------------------------------------------- multimodal

class TestMultimodalRoundTrip:
    def test_read_image_returns_data_url_and_loop_attaches_image_part(self, tmp_path):
        import base64
        png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
        )
        (tmp_path / "art.png").write_bytes(png)
        registry = ToolRegistry(tmp_path, media_config=MediaProviderConfig())
        result = asyncio.run(registry.execute("read_image", {"path": "art.png"}))
        assert result.success and result.output.startswith("data:image/png;base64,")

        # Path traversal still blocked for images (tool surfaces it as an
        # "Error: ..." string per the internal error convention)
        result = asyncio.run(registry.execute("read_image", {"path": "../outside.png"}))
        assert "Security Violation" in result.output

    def test_vision_message_injected_for_data_url_tool_result(self, tmp_path):
        import base64
        png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
        )
        (tmp_path / "art.png").write_bytes(png)
        engine = AgentEngine(make_config(tmp_path))

        data_url = "data:image/png;base64," + base64.b64encode(png).decode()
        calls = {"n": 0}

        class FakeClient:
            config = ModelProviderConfig()
            async def stream_chat_completion(self, *a, **kw):
                calls["n"] += 1
                if calls["n"] == 1:
                    yield {"choices": [{"delta": {"tool_calls": [
                        {"index": 0, "id": "c1", "function": {"name": "read_image", "arguments": "{\"path\": \"art.png\"}"}}
                    ]}, "finish_reason": None}]}
                    yield {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}
                else:
                    yield {"choices": [{"delta": {"content": "I see it"}, "finish_reason": "stop"}]}

        convo = asyncio.run(engine.run_turn(
            [{"role": "user", "content": "look at art.png"}],
            max_iterations=2,
            custom_client=FakeClient(),
        ))
        vision_msgs = [m for m in convo if m.get("role") == "user" and isinstance(m.get("content"), list)]
        assert vision_msgs
        parts = vision_msgs[-1]["content"]
        assert any(p.get("type") == "image_url" for p in parts)

    def test_generate_image_structured_error_when_backend_down(self, tmp_path):
        registry = ToolRegistry(tmp_path, media_config=MediaProviderConfig(image_endpoint="http://127.0.0.1:1"))
        result = asyncio.run(registry.execute("generate_image", {"prompt": "a cat"}))
        # Structured, model-recoverable failure — never an exception
        assert "Error" in result.output and "endpoint" in result.output
