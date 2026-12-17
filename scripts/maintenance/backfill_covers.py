"""Backfill local cover posters for videos whose CDN cover link expired.

Run from the project root:  python -m scripts.maintenance.backfill_covers [--limit N]
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))
from app.media.cover_cache import cover_path, ensure_cover


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--data', default=os.environ.get('FASHION_DATA_DIR', 'data'))
    parser.add_argument('--limit', type=int, default=0)
    args = parser.parse_args()
    root = os.path.abspath(args.data)
    with sqlite3.connect(os.path.join(root, 'collections.db')) as db:
        rows = db.execute('''SELECT v.video_id, m.file_path FROM videos v
            JOIN media_assets m ON m.video_id = v.video_id
            ORDER BY v.last_seen_at DESC''').fetchall()
    if args.limit:
        rows = rows[:args.limit]
    made = kept = failed = 0
    for video_id, file_path in rows:
        if cover_path(root, video_id).is_file():
            kept += 1
            continue
        if ensure_cover(root, video_id, file_path):
            made += 1
        else:
            failed += 1
        if (made + failed) % 20 == 0:
            print(f'progress: made={made} kept={kept} failed={failed}', flush=True)
    print(f'done: made={made} kept={kept} failed={failed} total={len(rows)}')


if __name__ == '__main__':
    main()
