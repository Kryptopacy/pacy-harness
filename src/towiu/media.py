"""Media generation client: real image & video synthesis via configurable endpoints.

Image backends (config.media.image_api):
  - "openai_compat": POST {image_endpoint}/images/generations (b64_json) —
    works with OpenAI-compatible gateways and many self-hosted proxies.
  - "sd_webui": POST {image_endpoint}/sdapi/v1/txt2img — AUTOMATIC1111 /
    Forge / SD.Next style API.

Video backend (config.media.video_api):
  - "zhipu_style": POST {video_endpoint}/videos/generations → poll task until
    the CogVideoX-style async job returns a downloadable URL.

Generated artifacts are written into the session workspace so the agent can
verify and reference them like any other file. All failures are structured:
the caller gets an error string, never an exception that kills a turn.
"""

from __future__ import annotations

import asyncio
import base64
import json
import time
from pathlib import Path
from typing import Optional, Tuple

import httpx

from towiu.config import MediaProviderConfig


class MediaResult:
    def __init__(self, success: bool, message: str, file_path: Optional[Path] = None):
        self.success = success
        self.message = message
        self.file_path = file_path


class MediaClient:
    """Async client for image and video generation endpoints."""

    def __init__(self, config: MediaProviderConfig):
        self.config = config
        self.image_endpoint = config.image_endpoint.rstrip("/")
        self.video_endpoint = config.video_endpoint.rstrip("/")

    # ----------------------------- images ---------------------------------

    async def generate_image(
        self,
        workspace_root: Path,
        prompt: str,
        width: int = 1024,
        height: int = 1024,
        output_filename: str = "generated.png",
    ) -> MediaResult:
        if not self.config.enabled:
            return MediaResult(False, "Media generation is disabled in configuration.")
        try:
            if self.config.image_api == "comfyui":
                return await self._image_comfyui(workspace_root, prompt, width, height, output_filename)
            if self.config.image_api == "sd_webui":
                return await self._image_sd_webui(workspace_root, prompt, width, height, output_filename)
            return await self._image_openai_compat(workspace_root, prompt, width, height, output_filename)
        except httpx.TimeoutException:
            return MediaResult(False, f"Error: image endpoint {self.image_endpoint} timed out.")
        except httpx.HTTPError as e:
            return MediaResult(
                False,
                f"Error: could not reach image endpoint {self.image_endpoint} ({type(e).__name__}: {e}). "
                "Is the media backend running?",
            )

    async def _image_comfyui(
        self, workspace_root: Path, prompt: str, width: int, height: int, output_filename: str
    ) -> MediaResult:
        """Delegate to the ComfyUI worker: submit → poll → download."""
        from towiu.media_worker import ComfyUIWorkerClient

        workflow = None
        if self.config.comfy_workflow_path:
            try:
                workflow = json.loads(Path(self.config.comfy_workflow_path).read_text(encoding="utf-8"))
            except Exception as e:
                return MediaResult(
                    False,
                    f"Error: could not load ComfyUI workflow '{self.config.comfy_workflow_path}': {e}",
                )

        worker = ComfyUIWorkerClient(
            endpoint_url=self.image_endpoint,
            output_dir=Path(workspace_root),
            workflow_template=workflow,
            timeout_seconds=self.config.video_timeout_seconds,
        )
        job = await worker.generate_flux_image(
            prompt, width=width, height=height, output_filename=output_filename
        )
        return MediaResult(job.success, job.details, Path(job.output_path) if job.output_path else None)

    async def _image_openai_compat(
        self, workspace_root: Path, prompt: str, width: int, height: int, output_filename: str
    ) -> MediaResult:
        url = f"{self.image_endpoint}/images/generations"
        payload = {
            "model": self.config.image_model,
            "prompt": prompt,
            "size": f"{width}x{height}",
            "response_format": "b64_json",
            "n": 1,
        }
        async with httpx.AsyncClient(timeout=300.0) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()
        b64 = data["data"][0].get("b64_json")
        if not b64:
            return MediaResult(False, "Error: image endpoint returned no b64_json payload.")
        return self._save_image(workspace_root, output_filename, base64.b64decode(b64))

    async def _image_sd_webui(
        self, workspace_root: Path, prompt: str, width: int, height: int, output_filename: str
    ) -> MediaResult:
        url = f"{self.image_endpoint}/sdapi/v1/txt2img"
        payload = {
            "prompt": prompt,
            "width": width,
            "height": height,
            "steps": self.config.image_steps,
            "sampler_index": "Euler a",
        }
        async with httpx.AsyncClient(timeout=300.0) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()
        b64 = data.get("images", [None])[0]
        if not b64:
            return MediaResult(False, "Error: SD WebUI returned no image payload.")
        # SD WebUI may prefix with a data URI — strip it.
        if b64.startswith("data:"):
            b64 = b64.split(",", 1)[1]
        return self._save_image(workspace_root, output_filename, base64.b64decode(b64))

    def _save_image(self, workspace_root: Path, output_filename: str, raw: bytes) -> MediaResult:
        target = (Path(workspace_root) / output_filename).resolve()
        if not str(target).startswith(str(Path(workspace_root).resolve())):
            return MediaResult(False, "Error: output_filename escapes the workspace sandbox.")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        return MediaResult(True, f"Image generated and saved to {target.name} ({len(raw)} bytes).", target)

    # ----------------------------- video ----------------------------------

    async def generate_video(
        self,
        workspace_root: Path,
        prompt: str,
        duration_seconds: int = 4,
        output_filename: str = "generated.mp4",
    ) -> MediaResult:
        if not self.config.enabled:
            return MediaResult(False, "Media generation is disabled in configuration.")
        try:
            async with httpx.AsyncClient(timeout=120.0) as client:
                submit = await client.post(
                    f"{self.video_endpoint}/videos/generations",
                    json={"model": self.config.video_model, "prompt": prompt,
                          "duration": duration_seconds, "quality": "quality"},
                )
                submit.raise_for_status()
                task = submit.json()
            task_id = task.get("id") or task.get("task_id")
            if not task_id:
                return MediaResult(False, f"Error: video endpoint returned no task id: {str(task)[:200]}")
        except httpx.HTTPError as e:
            return MediaResult(
                False,
                f"Error: could not reach video endpoint {self.video_endpoint} ({type(e).__name__}: {e}). "
                "Is the media backend running?",
            )

        # Poll the async task (CogVideoX/Zhipu-style lifecycle).
        deadline = time.monotonic() + self.config.video_timeout_seconds
        async with httpx.AsyncClient(timeout=60.0) as client:
            while time.monotonic() < deadline:
                await asyncio.sleep(self.config.video_poll_interval_seconds)
                try:
                    status_resp = await client.get(f"{self.video_endpoint}/async-video-results/{task_id}")
                    status_resp.raise_for_status()
                    status_data = status_resp.json()
                except httpx.HTTPError as e:
                    return MediaResult(False, f"Error polling video task {task_id}: {e}")
                task_status = status_data.get("task_status", "")
                if task_status == "SUCCESS":
                    url = self._extract_video_url(status_data)
                    if not url:
                        return MediaResult(False, f"Error: video task succeeded but no URL found: {str(status_data)[:200]}")
                    return await self._download_video(workspace_root, url, output_filename)
                if task_status in ("FAIL", "FAILED"):
                    return MediaResult(False, f"Error: video generation failed: {str(status_data)[:200]}")
        return MediaResult(False, f"Error: video task {task_id} did not complete within {self.config.video_timeout_seconds}s.")

    @staticmethod
    def _extract_video_url(status_data: dict) -> Optional[str]:
        for result in status_data.get("video_result") or []:
            url = result.get("url")
            if url:
                return url
        if status_data.get("url"):
            return status_data["url"]
        for item in status_data.get("data") or []:
            url = item.get("url") if isinstance(item, dict) else None
            if url:
                return url
        return None

    async def _download_video(self, workspace_root: Path, url: str, output_filename: str) -> MediaResult:
        try:
            async with httpx.AsyncClient(timeout=600.0) as client:
                resp = await client.get(url)
                resp.raise_for_status()
        except httpx.HTTPError as e:
            return MediaResult(False, f"Error downloading generated video: {e}")
        target = (Path(workspace_root) / output_filename).resolve()
        if not str(target).startswith(str(Path(workspace_root).resolve())):
            return MediaResult(False, "Error: output_filename escapes the workspace sandbox.")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(resp.content)
        return MediaResult(True, f"Video generated and saved to {target.name} ({len(resp.content)} bytes).", target)
