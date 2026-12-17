"""Preview or remove only the six retired AI creative tables."""
from app.paths import PROJECT_ROOT

import argparse
import sqlite3
from contextlib import closing
from pathlib import Path


DB_PATH = PROJECT_ROOT / 'data' / 'collections.db'
LEGACY_TABLES = (
    ('creative_run_events', '任务事件'),
    ('creative_runs', '异步任务'),
    ('creative_requests', '幂等请求及响应'),
    ('creative_messages', '会话消息'),
    ('creative_drafts', '生成文案、方案和版本'),
    ('creative_sessions', '会话和创作配置'),
)


def clean(database, *, apply=False):
    with closing(sqlite3.connect(Path(database).resolve().as_uri() + '?mode=rw', uri=True)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        with db:
            db.execute('BEGIN IMMEDIATE' if apply else 'BEGIN')
            catalog = dict(db.execute("SELECT name,type FROM sqlite_master WHERE type IN ('table','view')"))
            allowed = {name for name, _ in LEGACY_TABLES}
            for name, kind in catalog.items():
                if kind != 'table' or name in allowed:
                    continue
                references = db.execute('SELECT "table" FROM pragma_foreign_key_list(?)', (name,))
                if any(row[0] in allowed for row in references):
                    raise RuntimeError(f'停止清理，外部表 {name} 引用了旧版创作表。')
            found = []
            for name, description in LEGACY_TABLES:
                if name not in catalog:
                    continue
                if catalog[name] != 'table':
                    raise RuntimeError(f'目标 {name} 已不是旧版数据表。')
                count = db.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
                found.append((name, description, count))
                if apply:
                    db.execute(f'DROP TABLE "{name}"')
            return found


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='执行已确认的旧创作清理')
    args = parser.parse_args()
    rows = clean(DB_PATH, apply=args.apply)
    print(f'数据库 {DB_PATH}')
    for name, description, count in rows:
        print(f'{name}\t{description}\t{count} 条')
    print(('已删除' if args.apply else '预计删除') + f' {len(rows)} 张旧创作表。')


if __name__ == '__main__':
    main()

