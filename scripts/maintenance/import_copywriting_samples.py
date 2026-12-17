"""一次性导入桌面女装文案 JSON，供大模型分析流程开发测试。

正式数据应由视频转写写入 analysis_documents，并使用 source_type=transcript。
这个脚本只负责把临时 JSON 样本转换为 source_type=test_json 的分析输入。
"""

from __future__ import annotations
from app.paths import PROJECT_ROOT

import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


ROOT = PROJECT_ROOT
DEFAULT_SOURCE = Path.home() / 'Desktop' / '女装电商纯文案JSON'
DEFAULT_DATABASE = ROOT / 'data' / 'collections.db'


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def text_hash(title: str, content: str) -> str:
    return hashlib.sha256((title + '\0' + content).encode('utf-8')).hexdigest()


def document_id(source_ref: str) -> str:
    digest = hashlib.sha256(('test_json\0' + source_ref).encode('utf-8')).hexdigest()
    return 'test_' + digest[:32]


def load_documents(source: Path) -> list[dict]:
    if not source.is_dir():
        raise ValueError(f'样本目录不存在：{source}')
    files = sorted(source.glob('*.json'), key=lambda path: path.name.lower())
    if not files:
        raise ValueError(f'样本目录中没有 JSON 文件：{source}')

    documents: list[dict] = []
    numbers: set[str] = set()
    hashes: dict[str, str] = {}
    errors: list[str] = []
    for path in files:
        try:
            value = json.loads(path.read_text(encoding='utf-8-sig'))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            errors.append(f'{path.name}：JSON 读取失败（{error}）')
            continue
        if not isinstance(value, dict):
            errors.append(f'{path.name}：根节点必须是 JSON 对象')
            continue
        number = str(value.get('编号') or '').strip()
        title = value.get('标题')
        content = value.get('文案')
        if not number or not isinstance(title, str) or not title.strip() or not isinstance(content, str) or not content.strip():
            errors.append(f'{path.name}：编号、标题、文案必须完整且为字符串')
            continue
        if number in numbers:
            errors.append(f'{path.name}：编号 {number} 重复')
            continue
        numbers.add(number)
        relative = path.relative_to(source).as_posix()
        digest = text_hash(title, content)
        if digest in hashes:
            errors.append(f'{path.name}：文案内容与 {hashes[digest]} 完全重复')
            continue
        hashes[digest] = path.name
        metadata = {'sample_number': number, 'source_file': relative, 'temporary_sample': True}
        documents.append({
            'document_id': document_id(relative),
            'source_type': 'test_json',
            'source_ref': relative,
            'video_id': None,
            'title': title,
            'content': content,
            'content_hash': digest,
            'metadata_json': json.dumps(metadata, ensure_ascii=False, separators=(',', ':')),
        })
    if errors:
        raise ValueError('样本校验失败，数据库未修改：\n' + '\n'.join(errors))
    return documents


def create_schema(db: sqlite3.Connection) -> None:
    db.executescript('''
        CREATE TABLE IF NOT EXISTS analysis_documents (
            document_id TEXT PRIMARY KEY,
            source_type TEXT NOT NULL,
            source_ref TEXT NOT NULL,
            video_id TEXT,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(source_type, source_ref)
        );
        CREATE INDEX IF NOT EXISTS idx_analysis_documents_source
            ON analysis_documents(source_type, updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_analysis_documents_video
            ON analysis_documents(video_id) WHERE video_id IS NOT NULL;
        CREATE INDEX IF NOT EXISTS idx_analysis_documents_hash
            ON analysis_documents(source_type, content_hash);
    ''')


def import_documents(database: Path, documents: list[dict]) -> dict:
    database.parent.mkdir(parents=True, exist_ok=True)
    inserted = updated = unchanged = 0
    now = utc_now()
    with closing(sqlite3.connect(database, timeout=30)) as db:
        db.row_factory = sqlite3.Row
        with db:
            create_schema(db)
            for document in documents:
                existing = db.execute(
                    'SELECT content_hash FROM analysis_documents WHERE source_type=? AND source_ref=?',
                    (document['source_type'], document['source_ref'])).fetchone()
                if existing is None:
                    db.execute('''INSERT INTO analysis_documents
                        (document_id,source_type,source_ref,video_id,title,content,content_hash,
                         metadata_json,created_at,updated_at)
                        VALUES (:document_id,:source_type,:source_ref,:video_id,:title,:content,
                                :content_hash,:metadata_json,:created_at,:updated_at)''',
                        {**document, 'created_at': now, 'updated_at': now})
                    inserted += 1
                elif existing['content_hash'] == document['content_hash']:
                    unchanged += 1
                else:
                    db.execute('''UPDATE analysis_documents SET video_id=:video_id,title=:title,
                        content=:content,content_hash=:content_hash,metadata_json=:metadata_json,
                        updated_at=:updated_at WHERE source_type=:source_type AND source_ref=:source_ref''',
                        {**document, 'updated_at': now})
                    updated += 1
    return {'total': len(documents), 'inserted': inserted, 'updated': updated,
            'unchanged': unchanged, 'database': str(database.resolve())}


def main() -> int:
    parser = argparse.ArgumentParser(description='导入临时女装纯文案 JSON 测试样本')
    parser.add_argument('--source', type=Path, default=DEFAULT_SOURCE, help='JSON 样本目录')
    parser.add_argument('--database', type=Path, default=DEFAULT_DATABASE, help='SQLite 数据库')
    parser.add_argument('--dry-run', action='store_true', help='只校验，不写数据库')
    args = parser.parse_args()
    documents = load_documents(args.source.resolve())
    if args.dry_run:
        result = {'valid': True, 'total': len(documents), 'source': str(args.source.resolve())}
    else:
        result = import_documents(args.database.resolve(), documents)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
