"""Tests for parallel probe execution and the ComfyUI media backend."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import httpx
import pytest

from towiu.config import HarnessConfig, MediaProviderConfig, ModelProviderConfig
from towiu.meta_harness import RecursiveMetaHarness
from towiu.media import MediaClient
from towiu.media_worker import ComfyUIWorkerClient


def make_config(tmp_path: Path, **kwargs) -> HarnessConfig:
    return HarnessConfig(
        workspace_root=str(tmp_path),
        default_model=ModelProviderConfig(context_window=8192, max_tokens=512),
        **kwargs,
    )


class ConcurrencyTrackingClient:
    """Fake LLM client that records how many probes run simultaneously."""

    config = ModelProviderConfig()

    def __init__(self, tracker: dict, delay: float = 0.15):
        self.tracker = tracker
        self.delay = delay

    async def stream_chat_completion(self, messages, tools=None):
        self.tracker["active"] += 1
        self.tracker["max_active"] = max(self.tracker["max_active"], self.tracker["active"])
        await asyncio.sleep(self.delay)
        self.tracker["active"] -= 1
        yield {"choices": [{"delta": {"content": "done"}, "finish_reason": "stop"}]}


class SequentialTrackingClient(ConcurrencyTrackingClient):
    pass


class TestParallelProbes:
    def test_probes_run_concurrently_when_isolated(self, tmp_path):
        meta = RecursiveMetaHarness(make_config(tmp_path), k=3, max_concurrency=3)
        tracker = {"active": 0, "max_active": 0}

        # One shared client instance is fine: the probe engines are distinct.
        client = ConcurrencyTrackingClient(tracker)
        orig = meta._run_probe

        async def run(index, proposal, task, *args, **kwargs):
            kwargs["custom_client"] = client
            return await orig(index, proposal, task, *args, **kwargs)

        meta._run_probe = run
        result = asyncio.run(meta.solve("do the thing"))

        assert result["isolated_probes"] is True
        assert tracker["max_active"] >= 2, f"probes did not overlap (max {tracker['max_active']})"
        assert len(result["candidates"]) == 3

    def test_concurrency_cap_is_respected(self, tmp_path):
        meta = RecursiveMetaHarness(make_config(tmp_path), k=4, max_concurrency=2)
        tracker = {"active": 0, "max_active": 0}
        client = ConcurrencyTrackingClient(tracker, delay=0.2)

        orig = meta._run_probe

        async def run(index, proposal, task, *args, **kwargs):
            kwargs["custom_client"] = client
            return await orig(index, proposal, task, *args, **kwargs)

        meta._run_probe = run
        asyncio.run(meta.solve("cap the fan-out"))

        assert tracker["max_active"] <= 2, f"cap violated (max {tracker['max_active']})"
        assert tracker["max_active"] == 2

    def test_shared_workspace_mode_stays_sequential(self, tmp_path):
        # Force the non-snapshot path by exceeding the snapshot file limit.
        import towiu.meta_harness as mh
        meta = RecursiveMetaHarness(make_config(tmp_path), k=3)
        tracker = {"active": 0, "max_active": 0}
        client = ConcurrencyTrackingClient(tracker)

        orig = meta._run_probe
        seen_parallel_flags = []

        async def run(index, proposal, task, *args, **kwargs):
            kwargs["custom_client"] = client
            return await orig(index, proposal, task, *args, **kwargs)

        def fake_snapshotable():
            return False

        meta._workspace_is_snapshotable = fake_snapshotable
        meta._run_probe = run

        events = []

        async def cb(ev):
            events.append(ev)

        result = asyncio.run(meta.solve("no snapshots here", event_callback=cb))

        assert result["isolated_probes"] is False
        assert tracker["max_active"] == 1, "shared workspace must not run probes concurrently"
        probe_events = [e for e in events if e.get("stage") == "probe"]
        assert probe_events and probe_events[-1]["parallel"] is False

    def test_parallel_results_keep_candidate_order(self, tmp_path):
        meta = RecursiveMetaHarness(make_config(tmp_path), k=3)
        tracker = {"active": 0, "max_active": 0}
        client = ConcurrencyTrackingClient(tracker, delay=0.05)

        orig = meta._run_probe

        async def run(index, proposal, task, *args, **kwargs):
            kwargs["custom_client"] = client
            return await orig(index, proposal, task, *args, **kwargs)

        meta._run_probe = run
        result = asyncio.run(meta.solve("order matters"))

        indices = [c["index"] for c in result["candidates"]]
        assert indices == [0, 1, 2]


class FakeComfyServer:
    """Minimal ComfyUI API: /prompt, /history/{id}, /view."""

    def __init__(self, image_bytes: bytes = b"\x89PNG\r\n\x1a\nfake"):
        self.image_bytes = image_bytes
        self.submitted = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/prompt":
            payload = json.loads(request.content)
            self.submitted.append(payload)
            return httpx.Response(200, json={"prompt_id": "pid1"})
        if request.url.path == "/history/pid1":
            return httpx.Response(200, json={"pid1": {
                "status": {"status_str": "success"},
                "outputs": {"9": {"images": [{"filename": "out.png", "subfolder": "", "type": "output"}]}},
            }})
        if request.url.path == "/view":
            return httpx.Response(200, content=self.image_bytes)
        return httpx.Response(404)


class TestComfyUIBackend:
    def test_full_lifecycle_downloads_artifact(self, tmp_path, monkeypatch):
        server = FakeComfyServer()
        transport = httpx.MockTransport(server.handler)

        real_client = httpx.AsyncClient
        def patched_client(*args, **kwargs):
            kwargs["transport"] = transport
            return real_client(*args, **kwargs)

        monkeypatch.setattr("towiu.media_worker.httpx.AsyncClient", patched_client)

        worker = ComfyUIWorkerClient(
            endpoint_url="http://fake-comfy", output_dir=tmp_path,
            poll_interval=0.01, timeout_seconds=5,
        )
        job = asyncio.run(worker.generate_flux_image("a red cube", 512, 512, "cube.png"))

        assert job.success is True, job.details
        assert (tmp_path / "cube.png").read_bytes() == server.image_bytes
        # Prompt substitution reached the submitted graph
        assert "a red cube" in json.dumps(server.submitted[0])
        assert server.submitted[0]["prompt"]["5"]["inputs"]["width"] == 512

    def test_unreachable_endpoint_fails_honestly(self, tmp_path):
        worker = ComfyUIWorkerClient(
            endpoint_url="http://127.0.0.1:1", output_dir=tmp_path,
            poll_interval=0.01, timeout_seconds=2,
        )
        job = asyncio.run(worker.generate_flux_image("x"))
        assert job.success is False
        assert "unreachable" in job.details
        assert not list(tmp_path.glob("*.png"))

    def test_media_client_routes_to_comfyui(self, tmp_path, monkeypatch):
        config = MediaProviderConfig(image_api="comfyui", image_endpoint="http://fake-comfy")
        client = MediaClient(config)

        async def fake_generate(self, prompt, width=1024, height=1024, output_filename=None):
            from towiu.media_worker import MediaJobResult
            return MediaJobResult(
                success=True, job_id="j1", output_path=str(tmp_path / "ok.png"),
                media_type="image", details="ok",
            )

        monkeypatch.setattr(ComfyUIWorkerClient, "generate_flux_image", fake_generate)
        result = asyncio.run(client.generate_image(tmp_path, "prompt", output_filename="ok.png"))
        assert result.success and result.message == "ok"

    def test_bad_workflow_path_is_a_structured_error(self, tmp_path):
        config = MediaProviderConfig(
            image_api="comfyui", comfy_workflow_path=str(tmp_path / "missing.json")
        )
        client = MediaClient(config)
        result = asyncio.run(client.generate_image(tmp_path, "prompt"))
        assert not result.success
        assert "could not load ComfyUI workflow" in result.message
