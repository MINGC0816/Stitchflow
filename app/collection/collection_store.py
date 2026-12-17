"""Persistent candidate index. Never stores API tokens or expiring CDN URLs."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


class CollectionStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    @contextmanager
    def connection(self):
        con = sqlite3.connect(self.path, timeout=15)
        try:
            con.execute('PRAGMA busy_timeout=15000')
            con.execute('PRAGMA journal_mode=WAL')
            with con:
                yield con
        finally:
            con.close()

    def initialize(self):
        with self.connection() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS videos (
                video_id TEXT PRIMARY KEY,
                source_url TEXT NOT NULL,
                platform TEXT NOT NULL DEFAULT 'douyin',
                title TEXT,
                author TEXT,
                author_sec_uid TEXT,
                published_at TEXT,
                cover_url TEXT,
                duration_ms INTEGER,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS collection_tasks (
                task_id TEXT PRIMARY KEY,
                source_input TEXT NOT NULL,
                source_type TEXT NOT NULL,
                filters_json TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                completed_at TEXT,
                error TEXT
            );
            CREATE TABLE IF NOT EXISTS collection_candidates (
                task_id TEXT NOT NULL,
                video_id TEXT NOT NULL,
                is_eligible INTEGER NOT NULL DEFAULT 0,
                rank INTEGER,
                PRIMARY KEY (task_id, video_id),
                FOREIGN KEY(video_id) REFERENCES videos(video_id)
            );
            CREATE TABLE IF NOT EXISTS video_metrics (
                task_id TEXT NOT NULL,
                video_id TEXT NOT NULL,
                captured_at TEXT NOT NULL,
                likes INTEGER,
                comments INTEGER,
                favorites INTEGER,
                shares INTEGER,
                heat INTEGER,
                PRIMARY KEY (task_id, video_id)
            );
            CREATE TABLE IF NOT EXISTS media_assets (
                video_id TEXT PRIMARY KEY,
                file_path TEXT NOT NULL,
                byte_size INTEGER NOT NULL,
                downloaded_at TEXT NOT NULL,
                source_task_id TEXT NOT NULL,
                usage_confirmed INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_videos_published ON videos(published_at);
            CREATE INDEX IF NOT EXISTS idx_candidates_video ON collection_candidates(video_id);
            CREATE INDEX IF NOT EXISTS idx_metrics_likes ON video_metrics(likes);
            ''')
            if 'platform' not in {row[1] for row in db.execute('PRAGMA table_info(videos)')}:
                db.execute("ALTER TABLE videos ADD COLUMN platform TEXT NOT NULL DEFAULT 'douyin'")

            # Task rows predate the page-scoped task dialogs.  Add durable
            # routing and progress fields without rebuilding or replacing the
            # user's existing database.
            task_columns = {row[1] for row in db.execute('PRAGMA table_info(collection_tasks)')}
            for name, declaration in (
                ('stage', 'TEXT'),
                ('account_id', 'TEXT'),
                ('video_id', 'TEXT'),
            ):
                if name not in task_columns:
                    db.execute(f'ALTER TABLE collection_tasks ADD COLUMN {name} {declaration}')
            db.execute('CREATE INDEX IF NOT EXISTS idx_collection_tasks_scope ON collection_tasks(source_type,status,created_at)')
            db.execute('CREATE INDEX IF NOT EXISTS idx_collection_tasks_account ON collection_tasks(account_id,created_at)')
            db.execute('CREATE INDEX IF NOT EXISTS idx_collection_tasks_video ON collection_tasks(video_id,created_at)')
            # Populate routing columns for tasks created by older versions.
            legacy = db.execute('''SELECT task_id,filters_json FROM collection_tasks
                WHERE account_id IS NULL OR video_id IS NULL''').fetchall()
            for task_id, raw_filters in legacy:
                try:
                    filters = json.loads(raw_filters or '{}')
                except (TypeError, json.JSONDecodeError):
                    filters = {}
                db.execute('''UPDATE collection_tasks SET
                    account_id=COALESCE(account_id,?),video_id=COALESCE(video_id,?)
                    WHERE task_id=?''',
                    (filters.get('account_id'), filters.get('video_id'), task_id))

    def start_task(self, task_id, source, source_type, filters, stage='等待后台处理'):
        account_id = filters.get('account_id')
        video_id = filters.get('video_id')
        with self.connection() as db:
            db.execute('''INSERT OR REPLACE INTO collection_tasks
                (task_id,source_input,source_type,filters_json,status,created_at,stage,account_id,video_id)
                VALUES (?,?,?,?,?,?,?,?,?)''',
                (task_id, source, source_type, json.dumps(filters, ensure_ascii=False),
                 'running', now_iso(), stage, account_id, video_id))

    def set_task_stage(self, task_id, stage):
        with self.connection() as db:
            db.execute('UPDATE collection_tasks SET stage=? WHERE task_id=?',
                       ((stage or '')[:350], task_id))

    def recover_interrupted(self):
        """Workers do not survive a server restart; reflect that durably."""
        with self.connection() as db:
            db.execute('''UPDATE collection_tasks SET status='interrupted',
                stage='服务已重启，任务中断，可重新提交',completed_at=?
                WHERE status IN ('queued','running')''', (now_iso(),))

    def save_candidates(self, task_id, rows, ranked):
        ranking = {row['id']: idx + 1 for idx, row in enumerate(ranked)}
        time = now_iso()
        with self.connection() as db:
            for row in rows:
                # Only durable metadata: never save play_urls or API key.
                db.execute('''INSERT INTO videos
                    (video_id,source_url,platform,title,author,author_sec_uid,published_at,cover_url,
                     duration_ms,first_seen_at,last_seen_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(video_id) DO UPDATE SET
                    source_url=excluded.source_url,platform=excluded.platform,title=excluded.title,
                    author=excluded.author,author_sec_uid=excluded.author_sec_uid,
                    published_at=excluded.published_at,cover_url=excluded.cover_url,
                    duration_ms=excluded.duration_ms,last_seen_at=excluded.last_seen_at''',
                    (row['id'],row['url'],row.get('platform', 'douyin'),row.get('title'),row.get('author'),
                     row.get('author_sec_uid'),row.get('published_at'),row.get('cover_url'),
                     row.get('duration_ms'),time,time))
                db.execute('''INSERT OR REPLACE INTO collection_candidates
                    (task_id,video_id,is_eligible,rank) VALUES(?,?,?,?)''',
                    (task_id,row['id'],int(row['id'] in ranking),ranking.get(row['id'])))
                metric = row.get('metrics') or {}
                db.execute('''INSERT OR REPLACE INTO video_metrics
                    (task_id,video_id,captured_at,likes,comments,favorites,shares,heat)
                    VALUES(?,?,?,?,?,?,?,?)''',
                    (task_id,row['id'],time,metric.get('likes'),metric.get('comments'),
                     metric.get('favorites'),metric.get('shares'),row.get('heat')))

    def save_media(self, task_id, video_id, path: Path, data_dir: Path):
        safe_path = path.resolve().relative_to(data_dir.resolve()).as_posix()
        with self.connection() as db:
            db.execute('''INSERT OR REPLACE INTO media_assets
                (video_id,file_path,byte_size,downloaded_at,source_task_id,usage_confirmed)
                VALUES(?,?,?,?,?,1)''',
                (video_id,safe_path,path.stat().st_size,now_iso(),task_id))

    def finish_task(self, task_id, status, error=None, stage=None):
        with self.connection() as db:
            db.execute('''UPDATE collection_tasks SET status=?, completed_at=?, error=?,
                          stage=COALESCE(?,stage) WHERE task_id=?''',
                       (status,now_iso(),(error or '')[:500],(stage or '')[:350] or None,task_id))

    def recent(self, limit=100):
        with self.connection() as db:
            db.row_factory = sqlite3.Row
            rows = db.execute('''SELECT v.*, m.likes, m.comments, m.favorites, m.shares,
                               m.heat, m.captured_at, a.file_path
                FROM videos AS v JOIN video_metrics AS m ON m.rowid=(
                    SELECT m2.rowid FROM video_metrics AS m2
                    WHERE m2.video_id=v.video_id
                    ORDER BY m2.captured_at DESC, m2.rowid DESC LIMIT 1)
                LEFT JOIN media_assets AS a ON a.video_id=v.video_id
                ORDER BY v.last_seen_at DESC LIMIT ?''', (limit,)).fetchall()
            return [dict(row) for row in rows]
