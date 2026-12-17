#!/usr/bin/env bash
# Stitchflow launcher (Linux + conda). Behaviour mirrors Start.cmd on Windows.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"

# Load optional deployment settings (FASHION_ALLOWED_HOSTS, FASHION_PORT, ...).
if [[ -f .env.local ]]; then set -a; . ./.env.local; set +a; fi

export CONDA_ROOT="${CONDA_ROOT:-$HOME/miniconda3}"
export FASHION_DATA_DIR="$PWD/data"
export FASHION_HOST="${FASHION_HOST:-0.0.0.0}"
export FASHION_PORT="${FASHION_PORT:-8788}"
export PYTHONUTF8=1
export PYTHONPATH="$PWD"
# Wall-clock zone for logs and any naive formatting; storage stays UTC-aware.
export TZ="${TZ:-Asia/Shanghai}"

# Outbound proxy for model providers abroad. The Windows host's Clash listens on
# 127.0.0.1 only, so a netsh portproxy exposes it to this container. Domestic
# endpoints (TikHub, 小红书) stay direct via no_proxy.
if [[ -n "${PROXY_URL:-}" ]]; then
  export http_proxy="$PROXY_URL"
  export https_proxy="$PROXY_URL"
  export HTTP_PROXY="$PROXY_URL"
  export HTTPS_PROXY="$PROXY_URL"
  export no_proxy="${NO_PROXY_LIST:-localhost,127.0.0.1}"
  export NO_PROXY="$no_proxy"
fi

if [[ -x "$CONDA_ROOT/envs/stitch-embed/bin/python" && -f models/qwen3-embedding-0.6b/model.safetensors ]]; then
  "$CONDA_ROOT/envs/stitch-main/bin/python" -m scripts.maintenance.ensure_qwen_embedding \
      --device "${EMBED_DEVICE:-cuda}" >/dev/null 2>&1 || true
fi

exec "$CONDA_ROOT/envs/stitch-main/bin/python" server.py "$@"
