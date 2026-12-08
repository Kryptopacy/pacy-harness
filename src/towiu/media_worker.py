"""ComfyUI generation worker — submit, poll, and download real artifacts.

Wired into MediaClient as the "comfyui" image backend. A ComfyUI server is
asynchronous: POST /prompt queues a graph, GET /history/{prompt_id} reports
completion and output nodes, and GET /view fetches the produced file. The
previous version stopped after dispatch and reported success for images that
never existed; this one only reports success once bytes are on disk.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

import httpx
from pydantic import BaseModel

# Minimal default graph. Real deployments usually pass a workflow template
# exported from ComfyUI, because model/checkpoint nodes are environment
# specific. Placeholders substituted: {{PROMPT}}, {{WIDTH}}, {{HEIGHT}}.
DEFAULT_WORKFLOW: Dict[str, Any] = {
    "3": {"class_type": "CLIPTextEncode", "inputs": {"text": "{{PROMPT}}"}},
    "5": {"class_type": "EmptyLatentImage",
          "inputs": {"width": "{{WIDTH}}", "height": "{{HEIGHT}}", "batch_size": 1}},
}


class MediaJobResult(BaseModel):
    success: bool
    job_id: str
    output_path: Optional[str] = None
    media_type: str  # "image" or "video"
    details: str


def _substitute(node: Any, prompt: str, width: int, height: int) -> Any:
    """Recursively replace template placeholders in a workflow graph."""
    if isinstance(node, dict):
        return {k: _substitute(v, prompt, width, height) for k, v in node.items()}
    if isinstance(node, list):
        return [_substitute(v, prompt, width, height) for v in node]
    if isinstance(node, str):
        if node == "{{PROMPT}}":
            return prompt
        if node == "{{WIDTH}}":
            return width
        if node == "{{HEIGHT}}":
            return height
    return node


class ComfyUIWorkerClient:
    """Dispatches and completes image generation against a ComfyUI endpoint."""

    def __init__(
        self,
        endpoint_url: str = "http://localhost:8188",
        output_dir: Optional[Path] = None,
        workflow_template: Optional[Dict[str, Any]] = None,
        poll_interval: float = 1.0,
        timeout_seconds: int = 300,
    ):
        self.endpoint_url = endpoint_url.rstrip("/")
        self.output_dir = output_dir or Path("./workspace/media")
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.workflow_template = workflow_template or DEFAULT_WORKFLOW
        self.poll_interval = poll_interval
        self.timeout_seconds = timeout_seconds

    async def generate_flux_image(
        self, prompt: str, width: int = 1024, height: int = 1024,
        output_filename: Optional[str] = None,
    ) -> MediaJobResult:
        job_id = uuid.uuid4().hex[:8]
        target_file = self.output_dir / (output_filename or f"image_{job_id}.png")
        graph = _substitute(self.workflow_template, prompt, width, height)
        payload = {"client_id": job_id, "prompt": graph}

        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                submit = await client.post(f"{self.endpoint_url}/prompt", json=payload)
                if submit.status_code != 200:
                    return MediaJobResult(
                        success=False, job_id=job_id, media_type="image",
                        details=f"ComfyUI rejected the workflow (HTTP {submit.status_code}): {submit.text[:300]}",
                    )
                prompt_id = submit.json().get("prompt_id", job_id)

                # Poll history until the job reports outputs.
                deadline_loop = asyncio.get_event_loop().time() + self.timeout_seconds
                image_ref: Optional[Dict[str, Any]] = None
                while asyncio.get_event_loop().time() < deadline_loop:
                    await asyncio.sleep(self.poll_interval)
                    history = await client.get(f"{self.endpoint_url}/history/{prompt_id}")
                    if history.status_code != 200:
                        continue
                    entry = history.json().get(prompt_id) or {}
                    outputs = entry.get("outputs") or {}
                    for node_out in outputs.values():
                        images = node_out.get("images") or []
                        if images:
                            image_ref = images[0]
                            break
                    if image_ref:
                        break
                    status = entry.get("status") or {}
                    if status.get("status_str") == "error":
                        return MediaJobResult(
                            success=False, job_id=prompt_id, media_type="image",
                            details=f"ComfyUI reported an execution error: {json.dumps(status)[:300]}",
                        )

                if not image_ref:
                    return MediaJobResult(
                        success=False, job_id=prompt_id, media_type="image",
                        details=f"ComfyUI job {prompt_id} produced no image within {self.timeout_seconds}s",
                    )

                # Download the actual artifact.
                view = await client.get(
                    f"{self.endpoint_url}/view",
                    params={
                        "filename": image_ref.get("filename", ""),
                        "subfolder": image_ref.get("subfolder", ""),
                        "type": image_ref.get("type", "output"),
                    },
                )
                view.raise_for_status()
                target_file.write_bytes(view.content)

        except httpx.HTTPError as e:
            # Never report a fake success: if the endpoint is unreachable, no
            # image exists, and the caller must be able to tell.
            return MediaJobResult(
                success=False, job_id=job_id, media_type="image",
                details=(
                    f"ComfyUI endpoint {self.endpoint_url} unreachable "
                    f"({type(e).__name__}: {e}); no image was generated."
                ),
            )

        return MediaJobResult(
            success=True, job_id=prompt_id, output_path=str(target_file), media_type="image",
            details=f"ComfyUI image generated ({len(view.content)} bytes) -> {target_file.name}",
        )
