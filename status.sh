#!/usr/bin/env bash
set -uo pipefail
cd "$(dirname "$(readlink -f "$0")")"
PORT="${FASHION_PORT:-8788}"
echo "== keeper =="
if [[ -f data/logs/keeper.pid ]] && kill -0 "$(cat data/logs/keeper.pid)" 2>/dev/null; then
  echo "  running (pid $(cat data/logs/keeper.pid))"
else
  echo "  not running"
fi
echo "== listeners =="
ss -tln 2>/dev/null | grep -E ":$PORT |:8791 " | sed 's/^/  /' || echo "  none"
echo "== http =="
curl -sS -o /dev/null -m 5 -w "  /          %{http_code}\n" "http://127.0.0.1:$PORT/" 2>/dev/null || echo "  /          down"
curl -sS -o /dev/null -m 5 -w "  /api/cases %{http_code}\n" "http://127.0.0.1:$PORT/api/cases" 2>/dev/null || true
echo "== embedding =="
curl -sS -m 5 "http://127.0.0.1:8791/health" 2>/dev/null | sed 's/^/  /' || echo "  not running"
echo "== gpu =="
nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu --format=csv,noheader 2>/dev/null | sed 's/^/  /'
echo "== disk =="
df -h "$PWD" | tail -1 | sed 's/^/  /'
