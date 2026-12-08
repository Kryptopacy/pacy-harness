#!/usr/bin/env bash
# Pacy Harness Cloud Compute Provisioning Script (RunPod / Vast.ai / AWS / GCP)
set -euo pipefail

echo "=== [Pacy Labs] Initializing Pacy Harness Cloud Environment ==="

APP_DIR="${PACY_APP_DIR:-/opt/pacy_harness}"
REPO_URL="${PACY_REPO_URL:-}"
MODEL_NAME="${DEFAULT_MODEL_NAME:-Qwen/Qwen2.5-Coder-32B-Instruct}"

# 1. Install core build & container tools
if command -v apt-get &> /dev/null; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update && apt-get install -y git curl build-essential docker.io docker-compose-v2
fi

# 2. Install uv package manager
if ! command -v uv &> /dev/null; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
export PATH="$HOME/.local/bin:$PATH"

# 3. Clone or update harness repository
mkdir -p "$(dirname "$APP_DIR")"
if [ -n "$REPO_URL" ] && [ ! -d "$APP_DIR/.git" ]; then
  git clone "$REPO_URL" "$APP_DIR"
elif [ -d "$APP_DIR/.git" ]; then
  git -C "$APP_DIR" pull --ff-only || true
else
  mkdir -p "$APP_DIR"
fi

cd "$APP_DIR"

# 4. Verify environment configuration
if [ ! -f ".env" ] && [ -f ".env.example" ]; then
  echo "[!] No .env found. Creating .env from .env.example — populate PACY_SECRET_TOKEN / SUPABASE_* before exposing publicly."
  cp .env.example .env
fi

# 5. Start vLLM open-weights server if GPU is attached & vllm is installed
if command -v nvidia-smi &> /dev/null && command -v vllm &> /dev/null; then
  echo "NVIDIA GPU + vLLM detected! Starting inference server on :8000..."
  nohup vllm serve "$MODEL_NAME" --port 8000 --max-model-len 32768 --trust-remote-code \
    > /var/log/towiu-vllm.log 2>&1 &
fi

# 6. Sync Python environment and launch daemon (or docker compose if configured)
if [ -f "pyproject.toml" ]; then
  uv sync
  echo "Starting Pacy Harness daemon on port 8765..."
  exec uv run towiu
fi
