# TOWIU Web Console (Next.js 16)

> The official interactive operator surface and control plane for the **TOWIU** autonomous engineering harness.

---

## Features

- **Real-Time Agent Streaming**: Live token-by-token streaming, tool call execution logs, and structured outputs over WebSocket (`ws://<daemon>:8765/ws`).
- **Human-in-the-Loop Steering**:
  - `Cmd + Enter` (or `Ctrl + Enter`): Mid-flight operator steering directly injected into the active agent loop.
  - `Enter` while running: Stack follow-up tasks into a persistent server queue.
- **Review / Unified Diff Tab**:
  - Split view of modified files with status badges (`[M]`, `[A]`, `[D]`).
  - Colorized unified diff inspection with line-by-line syntax highlighting.
  - One-Click GitHub PR creation via `POST /git/create-pr`.
- **Integrated Workspace Tools**:
  - Embedded Monaco IDE (`/ide`) with directory tree and file saving.
  - Interactive Web Terminal (`/terminal`) backed by a persistent daemon shell.
  - SWE-bench and Evals dashboard (`/evals`).
  - Model and BYOK settings (`/settings`).

---

## Getting Started

```bash
# Install dependencies
npm install

# Run local development server
npm run dev
```

Open [http://localhost:3000](http://localhost:3000) in your browser.

---

## Configuration & Environment Variables

Copy `.env.example` to `.env.local` if custom daemon endpoints or Supabase auth are required:

```env
# URL to TOWIU backend daemon (default: http://localhost:8765)
NEXT_PUBLIC_DAEMON_HTTP_URL=http://localhost:8765
NEXT_PUBLIC_DAEMON_WS_URL=ws://localhost:8765/ws

# Optional Supabase credentials for multi-tenant auth
NEXT_PUBLIC_SUPABASE_URL=
NEXT_PUBLIC_SUPABASE_ANON_KEY=
```

---

## Deployment on Vercel

The web console can be deployed directly to Vercel:
1. Link this repository to your Vercel account with Root Directory set to `ui`.
2. Configure `NEXT_PUBLIC_DAEMON_HTTP_URL` and `NEXT_PUBLIC_DAEMON_WS_URL` to point to your hosted TOWIU daemon (e.g. via Cloudflare Tunnel or VM host IP).
3. Deploy!
