"""One-time deletion of retired commentary from stored visual knowledge.

This is a data migration, never a projection of API or model inputs.
"""
import json
from contextlib import closing
import sqlite3
from pathlib import Path


VERSION = 'delete_visual_commentary_v1'
RETIRED_FIELDS = frozenset({
    'applicability_limits', 'limitations', 'uncertainty',
    'usage_conditions', 'quality_issues', 'conditions',
})
TARGETS = {
    'av_visual_segments': ('body', 'original_body'),
    'av_expression_cases': ('body', 'original_body'),
    'av_visual_shots': ('windows_json',),
    'production_visual_runs': ('body',),
    'production_visual_clips': ('body',),
    'video_visual_plan_runs': ('body',),
    'video_visual_plan_events': ('body',),
}


def _delete_commentary(value):
    if isinstance(value, dict):
        return {key: _delete_commentary(item) for key, item in value.items()
                if key not in RETIRED_FIELDS}
    if isinstance(value, list):
        return [_delete_commentary(item) for item in value]
    return '' if value == '暂不建议迁移' else value


def _updates(db, tables):
    for table, columns in TARGETS.items():
        if table not in tables:
            continue
        for column in columns:
            for rowid, raw in db.execute(f'SELECT rowid,"{column}" FROM "{table}"').fetchall():
                original = json.loads(raw)
                if isinstance(original,dict) and any(str(original.get(k,'')).startswith('v2.0.') for k in ('version','schema_version')):
                    continue
                cleaned = _delete_commentary(original)
                if cleaned != original:
                    yield table, column, rowid, json.dumps(cleaned, ensure_ascii=False, allow_nan=False)


def migrate(path):
    """Back up once, delete stored fields transactionally, and mark completion."""
    path = Path(path)
    db = sqlite3.connect(path, timeout=30)
    try:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'visual_knowledge_migrations' in tables and db.execute(
                'SELECT 1 FROM visual_knowledge_migrations WHERE version=?', (VERSION,)).fetchone():
            return 0
        pending = list(_updates(db, tables))
        if pending:
            backup_path = path.parent / 'migrations' / VERSION / path.name
            backup_path.parent.mkdir(parents=True, exist_ok=True)
            if not backup_path.exists():
                with closing(sqlite3.connect(backup_path)) as backup:
                    db.backup(backup)
        with db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS visual_knowledge_migrations('
                       'version TEXT PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)')
            if db.execute('SELECT 1 FROM visual_knowledge_migrations WHERE version=?', (VERSION,)).fetchone():
                return 0
            pending = list(_updates(db, tables))
            for table, column, rowid, cleaned in pending:
                db.execute(f'UPDATE "{table}" SET "{column}"=? WHERE rowid=?', (cleaned, rowid))
            db.execute('INSERT INTO visual_knowledge_migrations(version) VALUES(?)', (VERSION,))
        return len(pending)
    finally:
        db.close()
