#!/usr/bin/env bash
# Run after `docker compose up -d --no-deps ssh` recreates the container.
# Confirms the volume-backed data survived and Stitchflow is healthy again.
cd "$(dirname "$0")/../.." || exit 1
PY="$HOME/miniconda3/envs/stitch-main/bin/python"
fail=0
chk() { if [ "$2" = "$3" ]; then printf '  PASS  %-26s %s\n' "$1" "$2"; else printf '  FAIL  %-26s got=%s want=%s\n' "$1" "$2" "$3"; fail=1; fi; }

echo "== container =="
printf '  hostname %s   ip %s\n' "$(hostname)" "$(hostname -I | awk '{print $1}')"

echo "== volume data (row counts) =="
count() { $PY -c "import sqlite3,sys;print(sqlite3.connect(sys.argv[1]).execute(sys.argv[2]).fetchone()[0])" "$1" "$2" 2>/dev/null || echo ERR; }
chk "creative_v2_sessions" "$(count data/content_workbench.db 'SELECT COUNT(*) FROM creative_v2_sessions')" 52
chk "video_projects"       "$(count data/production/production.db 'SELECT COUNT(*) FROM video_projects')" 13
chk "video_assets"         "$(count data/production/production.db 'SELECT COUNT(*) FROM video_assets')" 162

echo "== shared volume (other users' data) =="
# /home/dunyu is drwxr-x--- dunyu:dunyu, unreadable to chenming, so `du` would
# report a meaningless 4.0K. Use volume-level figures instead, plus the home
# directory listing which needs no read access inside it.
printf '  /home usage  %s\n' "$(df -h /home | awk 'NR==2{print $3" / "$2" ("$5")"}')"
printf '  /home inodes %s\n' "$(df -i /home | awk 'NR==2{print $3" / "$2}')"
printf '  dunyu dir    %s\n' "$(ls -ld ~dunyu 2>/dev/null | awk '{print $1, $3, $4}')"
printf '  who: %s\n' "$(who | tr '\n' ' ')"

echo "== app =="
printf '  keeper pid   %s\n' "$(cat data/logs/keeper.pid 2>/dev/null || echo none)"
printf '  server pid   %s\n' "$(pgrep -f 'stitch-main/bin/python server.py' | head -1 || echo none)"
printf '  listening    %s\n' "$(ss -ltn 2>/dev/null | awk '$4 ~ /:8788$/ || $4 ~ /:8791$/ {print $4}' | tr '\n' ' ')"

echo "== http =="
for p in / /api/cases; do
  code=$(curl -sS -o /dev/null -m 10 -w '%{http_code}' "http://127.0.0.1:8788$p" 2>/dev/null)
  printf '  %-12s %s\n' "$p" "$code"
done
printf '  embedding    %s\n' "$(curl -sS -m 5 http://127.0.0.1:8791/health 2>/dev/null | head -c 60)"

echo "== fonts (subtitle rendering) =="
printf '  CJK families %s\n' "$(fc-list :lang=zh 2>/dev/null | wc -l)"
for f in "Microsoft YaHei" "SimHei"; do
  printf '  %-14s -> %s\n' "$f" "$(fc-match "$f" 2>/dev/null)"
done
printf '  ffmpeg       %s\n' "$(ffmpeg -version 2>/dev/null | head -1 | cut -d' ' -f1-3)"

echo
[ $fail -eq 0 ] && echo "RESULT: OK" || echo "RESULT: FAILED (see above)"
exit $fail
