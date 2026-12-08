"""TOWIU CLI Entrypoint & Subcommand Router."""

from __future__ import annotations

import argparse
import asyncio
import sys
from towiu.server import start


def cmd_tunnel(args):
    """Starts or inspects remote tunneling."""
    from towiu.tunnel import launch_cloudflare_tunnel, get_tunnel_instructions
    import shutil

    if not shutil.which("cloudflared") and not shutil.which("tailscale"):
        print(get_tunnel_instructions())
        return

    print(f"[*] Starting Cloudflare Tunnel for TOWIU daemon on port {args.port}...")
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    proc, url = loop.run_until_complete(launch_cloudflare_tunnel(port=args.port))
    if url:
        print("\n" + "=" * 60)
        print("  TOWIU REMOTE TUNNEL ACTIVE")
        print("=" * 60)
        print(f"  Public URL: {url}")
        print(f"  Web Console: Configure NEXT_PUBLIC_DAEMON_HTTP_URL={url}")
        print("=" * 60 + "\n")
        try:
            loop.run_until_complete(proc.wait())
        except KeyboardInterrupt:
            proc.terminate()
    else:
        print("[-] Could not retrieve Cloudflare Tunnel URL.")
        print(get_tunnel_instructions())


def cmd_service(args):
    """Inspects or installs TOWIU as a background service."""
    action = args.action
    if action == "status":
        import httpx
        try:
            resp = httpx.get("http://localhost:8765/health", timeout=2.0)
            if resp.status_code == 200:
                print("[+] TOWIU daemon is running and healthy on port 8765.")
                return
        except Exception:
            pass
        print("[-] TOWIU daemon is not reachable on port 8765.")
    elif action == "install":
        print("[*] Installing TOWIU daemon service...")
        if sys.platform == "win32":
            print("Windows: Registering scheduled background task 'TOWIUDaemon'...")
            import subprocess
            cmd = f'schtasks /create /tn "TOWIUDaemon" /tr "uv run towiu serve" /sc onlogon /f'
            subprocess.run(cmd, shell=True)
            print("[+] Service registered. Run 'schtasks /run /tn TOWIUDaemon' to start.")
        else:
            print("Linux/macOS: Create a systemd unit at ~/.config/systemd/user/towiu.service:")
            print("[Unit]\nDescription=TOWIU Daemon\n[Service]\nExecStart=uv run towiu serve\nRestart=always\n[Install]\nWantedBy=default.target")


def main():
    parser = argparse.ArgumentParser(description="TOWIU Engineering Agent Harness")
    subparsers = parser.add_subparsers(dest="subcommand")

    # serve command
    serve_parser = subparsers.add_parser("serve", help="Start the TOWIU daemon (default)")
    serve_parser.add_argument("--port", type=int, default=8765, help="Port to listen on")

    # tunnel command
    tunnel_parser = subparsers.add_parser("tunnel", help="Launch a Cloudflare tunnel for remote access")
    tunnel_parser.add_argument("--port", type=int, default=8765, help="Local daemon port to expose")

    # service command
    service_parser = subparsers.add_parser("service", help="Manage background daemon service")
    service_parser.add_argument("action", choices=["install", "status", "start"], help="Service action")

    args = parser.parse_args()

    if args.subcommand == "tunnel":
        cmd_tunnel(args)
    elif args.subcommand == "service":
        cmd_service(args)
    else:
        start()


if __name__ == "__main__":
    main()
