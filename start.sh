#!/usr/bin/env bash
# Detached start under a restart keeper, tracked by pidfile.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
mkdir -p data/logs
PID=data/logs/keeper.pid

if [[ -f "$PID" ]] && kill -0 "$(cat "$PID")" 2>/dev/null; then
  echo "already running (keeper pid $(cat "$PID"))"; exit 0
fi
rm -f "$PID"

# Refuse to start on top of a live server: two instances would fight over the
# port and the keeper would spin in a restart loop.
PORT="${FASHION_PORT:-8788}"
if ss -tln 2>/dev/null | grep -q ":$PORT "; then
  echo "port $PORT already in use; run ./stop.sh first" >&2
  exit 1
fi

setsid nohup ./keeper.sh >/dev/null 2>&1 < /dev/null &
echo $! > "$PID"
sleep 1
echo "started keeper pid=$(cat "$PID")"
