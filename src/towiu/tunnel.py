"""Zero-config remote tunneling for TOWIU (Cloudflare Tunnel & Tailscale).

Allows operators to connect from mobile, Vercel, or remote laptops to a local
or GPU-hosted daemon without port forwarding or exposing raw firewall ports.
"""

from __future__ import annotations

import asyncio
import re
import shutil
import sys
from typing import Optional, Tuple


CLOUDFLARE_URL_PATTERN = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")


async def launch_cloudflare_tunnel(port: int = 8765) -> Tuple[Optional[asyncio.subprocess.Process], Optional[str]]:
    """Launches a Cloudflare quick tunnel against the local daemon."""
    cf_path = shutil.which("cloudflared")
    if not cf_path:
        return None, None

    proc = await asyncio.create_subprocess_exec(
        cf_path,
        "tunnel",
        "--url",
        f"http://127.0.0.1:{port}",
        "--no-autoupdate",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    tunnel_url = None
    assert proc.stderr is not None
    # Cloudflared outputs tunnel information to stderr
    for _ in range(50):
        line = await proc.stderr.readline()
        if not line:
            break
        text = line.decode("utf-8", errors="replace")
        match = CLOUDFLARE_URL_PATTERN.search(text)
        if match:
            tunnel_url = match.group(0)
            break

    return proc, tunnel_url


def get_tunnel_instructions() -> str:
    """Returns install instructions when no tunnel CLI is present."""
    if sys.platform == "win32":
        install_cmd = "winget install Cloudflare.cloudflared\n# or\nnpm install -g cloudflared"
    elif sys.platform == "darwin":
        install_cmd = "brew install cloudflared"
    else:
        install_cmd = "curl -L --output cloudflared.deb https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb && sudo dpkg -i cloudflared.deb"

    return (
        "No tunneling provider found on PATH.\n\n"
        "To enable remote access from mobile or Vercel, install Cloudflare Tunnel:\n"
        f"{install_cmd}\n\n"
        "Alternatively, run Tailscale on this machine:\n"
        "tailscale funnel 8765\n"
    )
