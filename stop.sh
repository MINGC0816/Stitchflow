#!/usr/bin/env bash
# Stop keeper, web server and embedding service.
#
# Matching rules learned the hard way: the server is launched as "python server.py"
# from the project directory, so the command line alone does not contain the
# project path. Every candidate is therefore selected by its working directory
# OR by an absolute path in its command line, which also keeps the caller's own
# shell (which merely mentions these names) from being matched.
set -uo pipefail
cd "$(dirname "$(readlink -f "$0")")"
ROOT="$(pwd -P)"

stop_pid() {  # $1=pid $2=label
  kill "$1" 2>/dev/null || return 0
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    kill -0 "$1" 2>/dev/null || { echo "stopped $2 ($1)"; return 0; }
    sleep 0.3
  done
  kill -9 "$1" 2>/dev/null && echo "force-killed $2 ($1)"
}

KEEP=data/logs/keeper.pid
if [[ -f "$KEEP" ]]; then
  kpid=$(cat "$KEEP")
  stop_pid "$kpid" keeper
  rm -f "$KEEP"
fi

for p in $(pgrep -x python 2>/dev/null; pgrep -x python3.12 2>/dev/null); do
  [[ "$p" == "$$" ]] && continue
  cwd=$(readlink "/proc/$p/cwd" 2>/dev/null || true)
  cmd=$(tr '\0' ' ' < "/proc/$p/cmdline" 2>/dev/null || true)
  if [[ "$cwd" == "$ROOT" && "$cmd" == *"server.py"* ]] \
     || [[ "$cmd" == *"$ROOT/server.py"* ]] \
     || [[ "$cmd" == *"qwen_embedding_server"* ]]; then
    stop_pid "$p" "python"
  fi
done
