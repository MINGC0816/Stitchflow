#!/usr/bin/env bash
# Minimal supervisor: restarts the web server when it exits unexpectedly.
# A fast repeated exit is treated as a crash loop and backed off.
set -uo pipefail
cd "$(dirname "$(readlink -f "$0")")"
mkdir -p data/logs
echo $$ > data/logs/keeper.pid

backoff=5
while true; do
  started=$(date +%s)
  ./run.sh >> data/logs/server.out 2>&1
  code=$?
  ran=$(( $(date +%s) - started ))
  if (( ran < 10 )); then
    backoff=$(( backoff * 2 )); (( backoff > 60 )) && backoff=60
  else
    backoff=5
  fi
  echo "$(date -Is) server exited code=$code after ${ran}s, restarting in ${backoff}s" >> data/logs/keeper.log
  sleep "$backoff"
done
