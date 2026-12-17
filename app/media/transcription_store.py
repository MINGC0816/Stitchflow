"""独立的本地口播转写数据。与原 collections.db 共用 SQLite，不修改旧表。"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


class TranscriptStore:
    def __init__(self, filename):
        self.filename = Path(filename)
        self.filename.parent.mkdir(parents=True, exist_ok=True)
        self._init()

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.filename, timeout=20)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA busy_timeout=20000')
            db.execute('PRAGMA journal_mode=WAL')
            with db:
                yield db
        finally:
            db.close()

    def _init(self):
        with self.connect() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS transcription_tasks (
                task_id TEXT PRIMARY KEY,
                video_id TEXT NOT NULL,
                media_path TEXT NOT NULL,
                model TEXT NOT NULL,
                status TEXT NOT NULL,
                stage TEXT NOT NULL,
                error TEXT,
                created_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_trans_tasks_video ON transcription_tasks(video_id, created_at);
            CREATE TABLE IF NOT EXISTS transcripts (
                video_id TEXT PRIMARY KEY,
                media_path TEXT NOT NULL,
                media_size INTEGER NOT NULL,
                media_mtime_ns INTEGER NOT NULL,
                model TEXT NOT NULL,
                language TEXT NOT NULL,
                duration REAL NOT NULL,
                status TEXT NOT NULL,
                raw_text TEXT NOT NULL,
                corrected_text TEXT,
                correction_version INTEGER NOT NULL DEFAULT 0,
                segment_count INTEGER NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS transcript_segments (
                video_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                start REAL NOT NULL,
                end REAL NOT NULL,
                raw_text TEXT NOT NULL,
                corrected_text TEXT,
                PRIMARY KEY(video_id, seq),
                FOREIGN KEY(video_id) REFERENCES transcripts(video_id)
            );
            CREATE INDEX IF NOT EXISTS idx_transcript_segments_video ON transcript_segments(video_id, start);
            ''')

    def recover_interrupted(self):
        """Only run once when starting HTTP server, not when CLI opens the DB."""
        with self.connect() as db:
            db.execute("UPDATE transcription_tasks SET status='interrupted',stage='程序中断，可重新提交',finished_at=? WHERE status IN ('queued','running')", (utc_now(),))

    def create_tasks(self, items):
        """Batch insert atomically; do not leave half a batch queued on conflicts."""
        ids = [row[1] for row in items]
        if len(ids) != len(set(ids)):
            raise ValueError('同一批次不能重复选择相同的视频 ID。')
        with self.connect() as db:
            for video_id in ids:
                ongoing = db.execute("SELECT task_id FROM transcription_tasks WHERE video_id=? AND status IN ('queued','running') LIMIT 1", (video_id,)).fetchone()
                if ongoing:
                    raise ValueError(f'视频 {video_id} 已有转写任务正在排队或运行。')
            db.executemany('''INSERT INTO transcription_tasks
                (task_id,video_id,media_path,model,status,stage,created_at)
                VALUES (?,?,?,?,'queued','等待本地转写',?)''',
                ((task_id,video_id,path,model,utc_now()) for task_id,video_id,path,model in items))

    def create_task(self, task_id, video_id, media_path, model):
        with self.connect() as db:
            ongoing = db.execute("SELECT task_id FROM transcription_tasks WHERE video_id=? AND status IN ('queued','running') LIMIT 1", (video_id,)).fetchone()
            if ongoing:
                raise ValueError(f'视频 {video_id} 已有转写任务正在排队或运行。')
            db.execute('''INSERT INTO transcription_tasks
              (task_id,video_id,media_path,model,status,stage,created_at)
              VALUES (?,?,?,?,'queued','等待本地转写',?)''',
              (task_id,video_id,media_path,model,utc_now()))

    def task(self, task_id):
        with self.connect() as db:
            row = db.execute('SELECT * FROM transcription_tasks WHERE task_id=?', (task_id,)).fetchone()
            return dict(row) if row else None

    def tasks(self, limit=50):
        with self.connect() as db:
            return [dict(r) for r in db.execute('SELECT * FROM transcription_tasks ORDER BY created_at DESC,rowid DESC LIMIT ?', (limit,))]

    def set_stage(self, task_id, stage, status='running', error=None):
        if status not in ('queued', 'running', 'done', 'failed', 'interrupted'):
            raise ValueError('非法任务状态。')
        with self.connect() as db:
            db.execute('''UPDATE transcription_tasks SET status=?, stage=?, error=?,
              started_at=CASE WHEN ?='running' THEN COALESCE(started_at,?) ELSE started_at END,
              finished_at=CASE WHEN ? IN ('done','failed','interrupted') THEN ? ELSE finished_at END
              WHERE task_id=?''', (status,stage,(error or '')[:400] if error else None,
                                 status,utc_now(),status,utc_now(),task_id))

    def get(self, video_id):
        with self.connect() as db:
            row = db.execute('SELECT * FROM transcripts WHERE video_id=?', (video_id,)).fetchone()
            if row is None:
                return None
            entry = dict(row)
            entry['segments'] = [dict(r) for r in db.execute(
                'SELECT seq,start,end,raw_text,corrected_text FROM transcript_segments WHERE video_id=? ORDER BY seq', (video_id,))]
            return entry

    def recent(self, limit=100):
        with self.connect() as db:
            return [dict(row) for row in db.execute('''SELECT video_id,media_path,model,status,duration,
                segment_count,updated_at,raw_text FROM transcripts ORDER BY updated_at DESC,rowid DESC LIMIT ?''', (limit,))]

    def save(self, record):
        """仅完成的转写覆盖旧版本；入库和分句写入同一个事务。"""
        segments = record['segments']
        with self.connect() as db:
            db.execute('''INSERT INTO transcripts (video_id,media_path,media_size,media_mtime_ns,
                model,language,duration,status,raw_text,corrected_text,correction_version,segment_count,updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,NULL,0,?,?)
                ON CONFLICT(video_id) DO UPDATE SET
                media_path=excluded.media_path,media_size=excluded.media_size,
                media_mtime_ns=excluded.media_mtime_ns,model=excluded.model,
                language=excluded.language,duration=excluded.duration,status=excluded.status,
                raw_text=excluded.raw_text, corrected_text=NULL,correction_version=0,
                segment_count=excluded.segment_count,updated_at=excluded.updated_at''',
                (record['video_id'],record['media_path'],record['media_size'],record['media_mtime_ns'],
                 record['model'],record['language'],record['duration'],record['status'],
                 record['raw_text'],len(segments),utc_now()))
            db.execute('DELETE FROM transcript_segments WHERE video_id=?', (record['video_id'],))
            db.executemany('''INSERT INTO transcript_segments
                (video_id,seq,start,end,raw_text,corrected_text) VALUES (?,?,?,?,?,NULL)''',
                ((record['video_id'],i,seg['start'],seg['end'],seg['text']) for i,seg in enumerate(segments)))
