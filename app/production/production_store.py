"""Additive production asset persistence; no existing business tables are changed."""
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from app.shared.visual_knowledge_migration import migrate


def uid():
    return uuid.uuid4().hex


def now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def dumps(value):
    return json.dumps(value, ensure_ascii=False)


class ProductionStore:
    def __init__(self, filename):
        self.filename = Path(filename)
        self.filename.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS production_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS video_assets(
              id TEXT PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
              path TEXT NOT NULL, metadata TEXT NOT NULL, category TEXT NOT NULL DEFAULT '',
              tags TEXT NOT NULL DEFAULT '[]', description TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS production_asset_aliases(
              alias_id TEXT PRIMARY KEY,asset_id TEXT NOT NULL REFERENCES video_assets(id) ON DELETE CASCADE);
            """)
            db.execute('INSERT OR IGNORE INTO production_migrations VALUES(1,?)', (now(),))
        migrate(self.filename)

    @contextmanager
    def connect(self, write=False):
        db = sqlite3.connect(self.filename, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA journal_mode=WAL')
        try:
            with db:
                if write:
                    db.execute('BEGIN IMMEDIATE')
                yield db
        finally:
            db.close()
