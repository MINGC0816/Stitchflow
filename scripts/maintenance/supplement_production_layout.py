"""Supplement existing production knowledge using local evidence and vectors."""
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app.production.production_visual_layout import rebuild


class ReadStore:
    def __init__(self, path): self.path = path
    @contextmanager
    def connect(self):
        db = sqlite3.connect('file:' + self.path.resolve().as_posix() + '?mode=ro', uri=True)
        db.row_factory = sqlite3.Row
        try: yield db
        finally: db.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--data', type=Path, default=Path('data'))
    args = parser.parse_args(); started = time.monotonic()
    result = rebuild(args.data/'production/visual', ReadStore(args.data/'production/production.db'), args.data/'video_match_v2_vectors.db')
    result.update(elapsed_ms=round((time.monotonic()-started)*1000), model_calls=0)
    print(json.dumps(result, ensure_ascii=False), flush=True)
