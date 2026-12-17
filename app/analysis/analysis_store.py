"""Persistent inputs, tasks and versioned results for copywriting analysis."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from app.analysis.analysis_content import ContentFunctionStore, render_content_functions
from app.analysis.analysis_fields import MANAGED_RESULT_VERSION, PER_PRODUCT_VERSIONS, AnalysisFieldsConflict, default_fields, render_field_instructions, validate_fields
from app.creation.creative_contract import load_catalog
from app.analysis.focus_tags import render_focus_options
from app.analysis.analysis_relations import AnalysisRelationStore, effective_relation_types, render_relation_instructions


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def stable_hash(value) -> str:
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


class AnalysisStore:
    def __init__(self, filename: Path):
        self.filename = Path(filename)
        self.focus_catalog = load_catalog()
        self.filename.parent.mkdir(parents=True, exist_ok=True)
        self._init()
        self.relations = AnalysisRelationStore(self)
        self.content_functions = ContentFunctionStore(self)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.filename, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA busy_timeout=30000')
            db.execute('PRAGMA journal_mode=WAL')
            with db:
                yield db
        finally:
            db.close()

    def _init(self):
        with self.connect() as db:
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

            CREATE TABLE IF NOT EXISTS analysis_prompt_versions (
                prompt_hash TEXT PRIMARY KEY,
                version TEXT NOT NULL,
                prompt_text TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                fields_json TEXT,
                relation_types_json TEXT,
                content_functions_json TEXT
            );

            CREATE TABLE IF NOT EXISTS analysis_tasks (
                task_id TEXT PRIMARY KEY,
                document_id TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                prompt_hash TEXT NOT NULL,
                config_hash TEXT NOT NULL,
                config_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL,
                stage TEXT NOT NULL,
                error TEXT,
                analysis_id TEXT,
                created_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT,
                raw_response TEXT,
                validation_json TEXT,
                FOREIGN KEY(document_id) REFERENCES analysis_documents(document_id)
            );
            CREATE INDEX IF NOT EXISTS idx_analysis_tasks_document
                ON analysis_tasks(document_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_analysis_tasks_status
                ON analysis_tasks(status, created_at);

            CREATE TABLE IF NOT EXISTS document_analyses (
                analysis_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL UNIQUE,
                document_id TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                prompt_hash TEXT NOT NULL,
                prompt_version TEXT NOT NULL,
                config_hash TEXT NOT NULL,
                model TEXT NOT NULL,
                parameters_json TEXT NOT NULL,
                raw_response TEXT NOT NULL,
                result_json TEXT NOT NULL,
                validation_json TEXT NOT NULL,
                latency_ms INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(document_id) REFERENCES analysis_documents(document_id)
            );
            CREATE INDEX IF NOT EXISTS idx_document_analyses_document
                ON document_analyses(document_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_document_analyses_current
                ON document_analyses(document_id, content_hash, prompt_hash, config_hash);
            ''')
            db.execute('BEGIN IMMEDIATE')
            task_columns = {row[1] for row in db.execute('PRAGMA table_info(analysis_tasks)')}
            for name, declaration in (
                ('config_json', "TEXT NOT NULL DEFAULT '{}'"),
                ('raw_response', 'TEXT'),
                ('validation_json', 'TEXT'),
            ):
                if name not in task_columns:
                    db.execute(f'ALTER TABLE analysis_tasks ADD COLUMN {name} {declaration}')
            document_columns = {row[1] for row in db.execute('PRAGMA table_info(analysis_documents)')}
            if 'deleted_at' not in document_columns:
                db.execute('ALTER TABLE analysis_documents ADD COLUMN deleted_at TEXT')
            prompt_columns = {row[1] for row in db.execute('PRAGMA table_info(analysis_prompt_versions)')}
            for column in ('fields_json', 'relation_types_json', 'content_functions_json'):
                if column not in prompt_columns:
                    db.execute(f'ALTER TABLE analysis_prompt_versions ADD COLUMN {column} TEXT')
            for table in ('analysis_tasks', 'document_analyses'):
                columns = {row[1] for row in db.execute('PRAGMA table_info(' + table + ')')}
                if 'template_id' not in columns:
                    db.execute("ALTER TABLE " + table + " ADD COLUMN template_id TEXT NOT NULL DEFAULT 'default'")
                    db.execute("ALTER TABLE " + table + " ADD COLUMN template_version INTEGER NOT NULL DEFAULT 1")
            self._remove_retired_result_fields(db)

    @staticmethod
    def _remove_retired_result_fields(db):
        rows = db.execute('SELECT analysis_id,result_json FROM document_analyses').fetchall()
        for analysis_id, raw in rows:
            try:
                result = json.loads(raw)
            except (TypeError, json.JSONDecodeError):
                continue
            changed = False
            sample = result.get('sample')
            if isinstance(sample, dict) and 'original_text' in sample:
                sample.pop('original_text', None); changed = True
            meta = result.get('extraction_meta')
            if isinstance(meta, dict) and 'warnings' in meta:
                meta.pop('warnings', None); changed = True
            if changed:
                db.execute('UPDATE document_analyses SET result_json=? WHERE analysis_id=?',
                           (json.dumps(result, ensure_ascii=False, separators=(',', ':')), analysis_id))

    def register_prompt(self, prompt_file: Path, version='1.0') -> dict:
        text = Path(prompt_file).read_text(encoding='utf-8-sig').strip()
        if not text:
            raise ValueError('分析提示词不能为空。')
        digest = stable_hash(text)
        with self.connect() as db:
            db.execute('UPDATE analysis_prompt_versions SET is_active=0 WHERE is_active=1')
            db.execute('''INSERT INTO analysis_prompt_versions
                (prompt_hash,version,prompt_text,is_active,created_at)
                VALUES (?,?,?,1,?)
                ON CONFLICT(prompt_hash) DO UPDATE SET version=excluded.version,
                    prompt_text=excluded.prompt_text,is_active=1''',
                (digest, version, text, utc_now()))
        return {'prompt_hash': digest, 'version': version, 'prompt_text': text}

    @staticmethod
    def _decode_prompt(row):
        prompt = dict(row)
        for key in ('fields', 'relation_types', 'content_functions'):
            data = prompt.pop(f'{key}_json')
            if data is not None:
                prompt[key] = json.loads(data)
        return prompt

    def _active_prompt(self, db):
        row = db.execute('''SELECT prompt_hash,version,prompt_text,fields_json,relation_types_json,content_functions_json
            FROM analysis_prompt_versions WHERE is_active=1
            ORDER BY created_at DESC,rowid DESC LIMIT 1''').fetchone()
        return self._decode_prompt(row) if row else None

    def active_prompt(self, db=None):
        if db is None:
            with self.connect() as connection:
                return self.active_prompt(connection)
        prompt = self._active_prompt(db)
        if not prompt:
            raise RuntimeError('尚未配置分析提示词。')
        return prompt

    def configure_fields(self, prompt_file: Path, payload=None, *, initialize=False):
        template = Path(prompt_file).read_text(encoding='utf-8-sig').strip()
        if not template:
            raise ValueError('分析提示词不能为空。')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            active = self._active_prompt(db)
            if initialize:
                if getattr(self,'analysis_mode','product') == 'audience':
                    from app.analysis.audience_fields import seed_groups
                    groups = active['fields'] if active and 'fields' in active else seed_groups()
                    # Upgrade the existing v1 vocabulary with identity metadata once.
                    if active and 'fields' in active and not any('enum_ids' in d for g in groups for d in g['dimensions']):
                        seeded={d['id']:d for g in seed_groups() for d in g['dimensions']}
                        groups=[{**g,'dimensions':[{**seeded.get(d['id'],{}),**d} for d in g['dimensions']]} for g in groups]
                elif active and 'fields' in active:
                    groups = active['fields']
                elif getattr(self,'analysis_mode','product') in ('store_narrative','structured'):
                    from app.legacy.store_narrative import default_fields as narrative_fields
                    groups = getattr(self,'initial_fields',None) or narrative_fields()
                else:
                    groups = default_fields()
            else:
                if not isinstance(payload, dict) or not isinstance(payload.get('revision'), str):
                    raise ValueError('请提交完整的字段管理配置和版本。')
                if not active or 'fields' not in active or payload['revision'] != active['prompt_hash']:
                    raise AnalysisFieldsConflict('字段配置已在其他页面更新，请重新打开字段管理后再保存。')
                if getattr(self,'analysis_mode','product') == 'audience':
                    from app.analysis.audience_fields import normalize_groups
                    history=[json.loads(r[0]) for r in db.execute('''SELECT fields_json FROM analysis_prompt_versions
                        WHERE fields_json IS NOT NULL ORDER BY rowid DESC''')]
                    groups=normalize_groups(payload.get('groups'),active['fields'],history)
                else:
                    groups = validate_fields(payload.get('groups'), active['fields'])
            text = template + '\n\n' + render_field_instructions(groups)
            digest = stable_hash({'version': MANAGED_RESULT_VERSION, 'prompt_text': text, 'fields': groups})
            if not active or active['prompt_hash'] != digest:
                db.execute('UPDATE analysis_prompt_versions SET is_active=0 WHERE is_active=1')
                db.execute('''INSERT INTO analysis_prompt_versions
                    (prompt_hash,version,prompt_text,is_active,created_at,fields_json)
                    VALUES (?,?,?,1,?,?)
                    ON CONFLICT(prompt_hash) DO UPDATE SET is_active=1''',
                    (digest, MANAGED_RESULT_VERSION, text, utc_now(), json.dumps(groups, ensure_ascii=False)))
        result = {'groups': groups, 'revision': digest}
        if getattr(self,'analysis_mode','product') != 'product':
            result['analysis_mode'] = self.analysis_mode
        return result

    def managed_fields(self, db=None):
        prompt = self.active_prompt(db)
        result = {'groups': prompt['fields'], 'revision': prompt['prompt_hash']}
        if getattr(self,'analysis_mode','product') != 'product':
            result['analysis_mode'] = self.analysis_mode
        if getattr(self,'analysis_mode','product')=='audience':result['configurable']=True
        return result

    def managed_field_history(self):
        with self.connect() as db:
            rows = db.execute('''SELECT fields_json FROM analysis_prompt_versions
                WHERE fields_json IS NOT NULL AND relation_types_json IS NULL AND content_functions_json IS NULL
                GROUP BY fields_json ORDER BY MAX(rowid) DESC''')
            return [json.loads(row['fields_json']) for row in rows]

    def prompt(self, prompt_hash: str) -> dict:
        with self.connect() as db:
            row = db.execute('''SELECT prompt_hash,version,prompt_text,fields_json,relation_types_json,content_functions_json
                FROM analysis_prompt_versions WHERE prompt_hash=?''', (prompt_hash,)).fetchone()
        if not row:
            raise RuntimeError('分析任务对应的提示词版本不存在。')
        return {**self._decode_prompt(row), 'analysis_mode':getattr(self,'analysis_mode','product')}

    def _task_prompt(self, db):
        base = self.active_prompt(db)
        if getattr(self,'analysis_mode','product') == 'audience':
            return {**base,'analysis_mode':'audience','relation_types':[],
                    'configured_relation_types':[],'content_functions':[]}
        if base['version'] != MANAGED_RESULT_VERSION:
            return base
        configured_types = self.relations.items(db)
        types = effective_relation_types(configured_types, base['fields'])
        functions = self.content_functions.items(db)
        catalog = self.focus_catalog.with_fields(base['fields'])
        parts = [base['prompt_text'], render_relation_instructions(types),render_content_functions(functions)]
        if getattr(self,'analysis_mode','product') == 'product':
            parts.append(render_focus_options(catalog, base['fields']))
        text = '\n\n'.join(parts)
        digest = stable_hash({'base': base['prompt_hash'], 'text': text,
                              'relation_types': types, 'content_functions': functions})
        return {**base, 'prompt_hash': digest, 'prompt_text': text,
                'relation_types': types, 'content_functions': functions,
                'analysis_mode':getattr(self,'analysis_mode','product'),
                'configured_relation_types': configured_types}

    def current_task_prompt(self, *, connection=None):
        if connection is not None:
            return self._task_prompt(connection)
        with self.connect() as db:
            db.execute('BEGIN')
            return self._task_prompt(db)

    def document(self, document_id: str) -> dict | None:
        with self.connect() as db:
            row = db.execute('SELECT * FROM analysis_documents WHERE document_id=?',
                             (document_id,)).fetchone()
        return dict(row) if row else None

    def documents_by_refs(self, refs: list[str], source_type='test_json') -> list[dict]:
        if not refs:
            return []
        placeholders = ','.join('?' for _ in refs)
        with self.connect() as db:
            rows = [dict(row) for row in db.execute(f'''SELECT * FROM analysis_documents
                WHERE source_type=? AND source_ref IN ({placeholders})''', (source_type, *refs))]
        found = {row['source_ref']: row for row in rows}
        missing = [ref for ref in refs if ref not in found]
        if missing:
            raise ValueError('找不到分析文档：' + '、'.join(missing))
        return [found[ref] for ref in refs]

    def sync_transcript(self, video_id: str) -> dict | None:
        source_file = getattr(self, 'source_filename', self.filename)
        source_db = sqlite3.connect(source_file, timeout=30)
        source_db.row_factory = sqlite3.Row
        try:
            row = source_db.execute('''SELECT tr.video_id,
                COALESCE(NULLIF(tr.corrected_text,''),tr.raw_text) AS content,
                COALESCE(n.manual_title,v.title,tr.video_id) AS title,
                tr.model,tr.language,tr.status,tr.updated_at
                FROM transcripts tr
                LEFT JOIN videos v ON v.video_id=tr.video_id
                LEFT JOIN video_annotations n ON n.video_id=tr.video_id
                WHERE tr.video_id=?''', (video_id,)).fetchone()
        finally:
            source_db.close()
        if not row or row['status'] != 'done' or not (row['content'] or '').strip():
            return None
        with self.connect() as db:
            content = row['content']
            source_ref = row['video_id']
            doc_id = 'transcript_' + stable_hash(source_ref)[:32]
            digest = stable_hash(row['title'] + '\0' + content)
            metadata = json.dumps({'transcript_model': row['model'], 'language': row['language']},
                                  ensure_ascii=False, separators=(',', ':'))
            now = utc_now()
            db.execute('''INSERT INTO analysis_documents
                (document_id,source_type,source_ref,video_id,title,content,content_hash,
                 metadata_json,created_at,updated_at)
                VALUES (?, 'transcript', ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_type,source_ref) DO UPDATE SET
                    video_id=excluded.video_id,title=excluded.title,content=excluded.content,
                    content_hash=excluded.content_hash,metadata_json=excluded.metadata_json,
                    updated_at=excluded.updated_at''',
                (doc_id, source_ref, video_id, row['title'], content, digest, metadata, now, now))
            result = db.execute('''SELECT * FROM analysis_documents
                WHERE source_type='transcript' AND source_ref=?''', (source_ref,)).fetchone()
            return dict(result)

    def sync_existing_transcripts(self) -> list[dict]:
        with self.connect() as db:
            ids = [row[0] for row in db.execute(
                "SELECT video_id FROM transcripts WHERE status='done' AND length(trim(raw_text))>0")]
        return [doc for video_id in ids if (doc := self.sync_transcript(video_id))]

    @staticmethod
    def config_snapshot(config: dict) -> tuple[dict, str]:
        snapshot = {key: config[key] for key in
                    ('base_url', 'model', 'temperature', 'max_tokens', 'timeout_seconds')}
        return snapshot, stable_hash(snapshot)

    def queue(self, document_id: str, config: dict, *, force=False) -> dict:
        snapshot, config_hash = self.config_snapshot(config)
        prompt = self.current_task_prompt()
        template = self.template_snapshot(prompt) if hasattr(self, 'template_snapshot') else {
            'template_id': 'default', 'template_version': 1}
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            document = db.execute('SELECT * FROM analysis_documents WHERE document_id=?',
                                  (document_id,)).fetchone()
            if not document:
                raise ValueError('分析文档不存在。')
            if not force:
                existing = db.execute('''SELECT analysis_id FROM document_analyses
                    WHERE document_id=? AND content_hash=? AND prompt_hash=? AND config_hash=?
                    ORDER BY created_at DESC,rowid DESC LIMIT 1''',
                    (document_id, document['content_hash'], prompt['prompt_hash'], config_hash)).fetchone()
                if existing:
                    return {'queued': False, 'reason': 'current', 'analysis_id': existing['analysis_id']}
                ongoing = db.execute('''SELECT task_id FROM analysis_tasks
                    WHERE document_id=? AND content_hash=? AND prompt_hash=? AND config_hash=?
                      AND status IN ('queued','running') ORDER BY created_at DESC LIMIT 1''',
                    (document_id, document['content_hash'], prompt['prompt_hash'], config_hash)).fetchone()
                if ongoing:
                    return {'queued': False, 'reason': 'ongoing', 'task_id': ongoing['task_id']}
            if 'content_functions' in prompt:
                db.execute('''INSERT OR IGNORE INTO analysis_prompt_versions
                    (prompt_hash,version,prompt_text,is_active,created_at,fields_json,relation_types_json,
                     content_functions_json)
                    VALUES (?,?,?,0,?,?,?,?)''',
                    (prompt['prompt_hash'], prompt['version'], prompt['prompt_text'], utc_now(),
                     json.dumps(prompt['fields'], ensure_ascii=False),
                     json.dumps(prompt['relation_types'], ensure_ascii=False),
                     json.dumps(prompt['content_functions'], ensure_ascii=False)))
            task_id = uuid.uuid4().hex
            db.execute('''INSERT INTO analysis_tasks
                (task_id,document_id,content_hash,prompt_hash,config_hash,config_json,
                 status,stage,created_at)
                VALUES (?,?,?,?,?,?,'queued','等待 AI 分析',?)''',
                (task_id, document_id, document['content_hash'], prompt['prompt_hash'],
                 config_hash, json.dumps(snapshot, ensure_ascii=False, separators=(',', ':')),
                 utc_now()))
            db.execute('UPDATE analysis_tasks SET template_id=?,template_version=? WHERE task_id=?',
                       (template['template_id'], template['template_version'], task_id))
        return {'queued': True, 'task_id': task_id, 'config': snapshot,
                'prompt_hash': prompt['prompt_hash']}

    def task(self, task_id: str) -> dict | None:
        with self.connect() as db:
            row = db.execute('SELECT * FROM analysis_tasks WHERE task_id=?', (task_id,)).fetchone()
        return dict(row) if row else None

    def set_task(self, task_id: str, status: str, stage: str, error=None, analysis_id=None):
        if status not in ('queued', 'running', 'done', 'failed', 'interrupted'):
            raise ValueError('分析任务状态不正确。')
        now = utc_now()
        with self.connect() as db:
            db.execute('''UPDATE analysis_tasks SET status=?,stage=?,error=?,
                analysis_id=COALESCE(?,analysis_id),
                started_at=CASE WHEN ?='running' THEN COALESCE(started_at,?) ELSE started_at END,
                finished_at=CASE WHEN ? IN ('done','failed','interrupted') THEN ? ELSE finished_at END
                WHERE task_id=?''',
                (status, stage, str(error)[:600] if error else None, analysis_id,
                 status, now, status, now, task_id))

    def complete(self, task_id: str, result: dict) -> str:
        task = self.task(task_id)
        if not task:
            raise ValueError('分析任务不存在。')
        prompt = self.prompt(task['prompt_hash'])
        analysis_id = uuid.uuid4().hex
        with self.connect() as db:
            db.execute('''INSERT INTO document_analyses
                (analysis_id,task_id,document_id,content_hash,prompt_hash,prompt_version,
                 config_hash,model,parameters_json,raw_response,result_json,validation_json,
                 latency_ms,created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (analysis_id, task_id, task['document_id'], task['content_hash'],
                 task['prompt_hash'], prompt['version'], task['config_hash'], result['model'],
                 json.dumps(result['parameters'], ensure_ascii=False, separators=(',', ':')),
                 result['raw_response'], json.dumps(result['parsed'], ensure_ascii=False,
                 separators=(',', ':')), json.dumps(result['validation'], ensure_ascii=False,
                 separators=(',', ':')), result['latency_ms'], utc_now()))
            db.execute('''UPDATE analysis_tasks SET status='done',stage='AI 分析完成',
                analysis_id=?,error=NULL,finished_at=? WHERE task_id=?''',
                (analysis_id, utc_now(), task_id))
            db.execute('UPDATE document_analyses SET template_id=?,template_version=? WHERE analysis_id=?',
                       (task['template_id'], task['template_version'], analysis_id))
        return analysis_id

    def fail(self, task_id: str, error, raw_response=None, validation_errors=None):
        with self.connect() as db:
            db.execute('''UPDATE analysis_tasks SET status='failed',stage='AI 分析失败',
                error=?,raw_response=?,validation_json=?,finished_at=? WHERE task_id=?''',
                (str(error)[:600], raw_response,
                 json.dumps(validation_errors or [], ensure_ascii=False, separators=(',', ':')),
                 utc_now(), task_id))

    def recover_interrupted(self):
        with self.connect() as db:
            db.execute('''UPDATE analysis_tasks SET status='interrupted',
                stage='服务中断，未自动重复付费请求',finished_at=?
                WHERE status IN ('queued','running')''', (utc_now(),))

    def latest(self, document_id: str) -> dict | None:
        with self.connect() as db:
            row = db.execute('''SELECT a.*,d.title,d.source_type,d.source_ref,d.video_id,
                CASE WHEN a.content_hash=d.content_hash THEN 0 ELSE 1 END AS stale
                FROM document_analyses a JOIN analysis_documents d ON d.document_id=a.document_id
                WHERE a.document_id=? AND d.deleted_at IS NULL AND a.prompt_version=?
                ORDER BY a.created_at DESC,a.rowid DESC LIMIT 1''',
                (document_id, MANAGED_RESULT_VERSION)).fetchone()
        if not row:
            return None
        result = dict(row)
        result['result'] = json.loads(result.pop('result_json'))
        result['validation'] = json.loads(result.pop('validation_json'))
        result.pop('raw_response', None)
        result['import_metadata']=json.loads(result.pop('parameters_json','{}')).get('workbook_import')
        if hasattr(self, 'template_name'):
            result['template_name'] = self.template_name()
        if getattr(self,'analysis_mode','product') != 'product':
            result['field_groups'] = self.prompt(result['prompt_hash'])['fields']
            result['analysis_mode']=self.analysis_mode
        return result

    def latest_for_video(self, video_id: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT document_id FROM analysis_documents WHERE source_type='transcript' AND video_id=? AND deleted_at IS NULL",
                             (video_id,)).fetchone()
        return self.latest(row['document_id']) if row else None

    def analysis(self, analysis_id: str, *, include_history=False) -> dict | None:
        with self.connect() as db:
            row = db.execute('''SELECT a.*,d.title,d.source_type,d.source_ref,d.video_id,
                CASE WHEN a.content_hash=d.content_hash THEN 0 ELSE 1 END AS stale
                FROM document_analyses a JOIN analysis_documents d ON d.document_id=a.document_id
                WHERE a.analysis_id=? AND d.deleted_at IS NULL AND (a.prompt_version=? OR ?)''',
                (analysis_id, MANAGED_RESULT_VERSION, include_history)).fetchone()
        if not row:
            return None
        result = dict(row)
        result['needs_rebuild'] = result['prompt_version'] != MANAGED_RESULT_VERSION
        result['result'] = json.loads(result.pop('result_json'))
        result['validation'] = json.loads(result.pop('validation_json'))
        result.pop('raw_response', None)
        result['import_metadata']=json.loads(result.pop('parameters_json','{}')).get('workbook_import')
        if hasattr(self, 'template_name'):
            result['template_name'] = self.template_name()
        if getattr(self,'analysis_mode','product') != 'product':
            result['field_groups'] = self.prompt(result['prompt_hash'])['fields']
            result['analysis_mode']=self.analysis_mode
        return result

    def list_analyses(self, page=1, page_size=10, source_type='', title='', *, include_history=False) -> dict:
        try:
            page, page_size = int(page), int(page_size)
        except (TypeError, ValueError):
            raise ValueError('分页参数不正确。') from None
        if page < 1 or page_size not in (10, 20, 50):
            raise ValueError('分页参数不正确。')
        if source_type and source_type not in ('test_json', 'transcript'):
            raise ValueError('分析来源不支持。')
        clauses, args = ['d.deleted_at IS NULL'], []
        if not include_history:
            clauses.append('a.prompt_version=?')
            args.append(MANAGED_RESULT_VERSION)
        if source_type:
            clauses.append('d.source_type=?'); args.append(source_type)
        if title:
            clauses.append('d.title LIKE ?'); args.append('%' + title.strip() + '%')
        clauses.append('''a.analysis_id=(SELECT a2.analysis_id FROM document_analyses a2
            WHERE a2.document_id=a.document_id
            ORDER BY (a2.prompt_version=?) DESC,a2.created_at DESC,a2.rowid DESC LIMIT 1)''')
        args.append(MANAGED_RESULT_VERSION)
        where = ' WHERE ' + ' AND '.join(clauses)
        source = 'document_analyses a JOIN analysis_documents d ON d.document_id=a.document_id'
        with self.connect() as db:
            total = db.execute(f'SELECT COUNT(*) FROM {source}{where}', args).fetchone()[0]
            pages = max(1, (total + page_size - 1) // page_size)
            page = min(page, pages)
            rows = [dict(row) for row in db.execute(f'''SELECT a.analysis_id,a.document_id,
                a.model,a.prompt_version,a.latency_ms,a.created_at,a.template_id,a.template_version,d.title,d.source_type,
                d.source_ref,d.video_id,d.content_hash,a.content_hash AS analyzed_content_hash,
                a.result_json,a.prompt_hash FROM {source}{where}
                ORDER BY a.created_at DESC,a.rowid DESC LIMIT ? OFFSET ?''',
                (*args, page_size, (page-1)*page_size))]
        for row in rows:
            result = json.loads(row.pop('result_json'))
            fashion = result.get('fashion_domain', {})
            products = fashion.get('products', [])
            if result.get('sample', {}).get('schema_version') in PER_PRODUCT_VERSIONS:
                products = products[:1]
            row['products'] = [item.get('product_name') or item.get('subcategory') or
                               item.get('primary_category') for item in products]
            row['categories'] = fashion.get('categories', list(dict.fromkeys(
                item['primary_category'] for item in products if item.get('primary_category'))))
            row['primary_strategy'] = result.get('copywriting', {}).get('primary_strategy')
            row['needs_rebuild'] = row['prompt_version'] != MANAGED_RESULT_VERSION
            row['focus_tags'] = result.get('focus_tags', []) if not row['needs_rebuild'] else []
            row['relation_count'] = len(result['knowledge_relations']) if 'knowledge_relations' in result else None
            row['segment_count'] = len(result['content_sequence']) if 'content_sequence' in result else None
            row['stale'] = row.pop('content_hash') != row.pop('analyzed_content_hash')
            if getattr(self,'analysis_mode','product') != 'product':
                row['analysis_mode'] = self.analysis_mode
                row['story_fields'] = result['managed_fields']
                groups=self.prompt(row['prompt_hash']).get('fields',[])
                summary_keys={'content_type','audience_identity','narrative_structure'}
                row['summary_labels']=[value for group in groups for dim in group['dimensions']
                    if dim.get('semantic_key',dim['id']) in summary_keys
                    for value in (result['managed_fields'].get(group['key'],{}).get(dim['name']) if isinstance(result['managed_fields'].get(group['key'],{}).get(dim['name']),list)
                                  else [result['managed_fields'].get(group['key'],{}).get(dim['name'])]) if value]
        return {'items': rows, 'total': total, 'page': page,
                'page_size': page_size, 'total_pages': pages}

    def status_map(self, video_ids: list[str]) -> dict[str, dict]:
        if not video_ids:
            return {}
        placeholders = ','.join('?' for _ in video_ids)
        with self.connect() as db:
            docs = [dict(row) for row in db.execute(f'''SELECT document_id,video_id,content_hash
                FROM analysis_documents WHERE source_type='transcript' AND deleted_at IS NULL
                AND video_id IN ({placeholders})''', video_ids)]
            result = {}
            for doc in docs:
                task = db.execute('''SELECT t.status,t.error FROM analysis_tasks t
                    JOIN analysis_prompt_versions p ON p.prompt_hash=t.prompt_hash
                    WHERE t.document_id=? AND p.version=?
                    ORDER BY t.created_at DESC,t.rowid DESC LIMIT 1''',
                    (doc['document_id'], MANAGED_RESULT_VERSION)).fetchone()
                analysis = db.execute('''SELECT analysis_id,content_hash FROM document_analyses
                    WHERE document_id=? AND prompt_version=? ORDER BY created_at DESC,rowid DESC LIMIT 1''',
                    (doc['document_id'], MANAGED_RESULT_VERSION)).fetchone()
                if task and task['status'] in ('queued','running'):
                    status = task['status']
                elif analysis and analysis['content_hash'] == doc['content_hash']:
                    status = 'done'
                elif task and task['status'] in ('failed','interrupted'):
                    status = task['status']
                elif analysis:
                    status = 'stale'
                else:
                    status = 'pending'
                result[doc['video_id']] = {'analysis_status': status,
                    'analysis_id': analysis['analysis_id'] if analysis else None,
                    'analysis_error': task['error'] if task else None,
                    'document_id': doc['document_id']}
        return result

    def list_tasks(self, page=1, page_size=10, status='') -> dict:
        try:
            page, page_size = int(page), int(page_size)
        except (TypeError, ValueError):
            raise ValueError('分页参数不正确。') from None
        if page < 1 or page_size not in (10, 20, 50):
            raise ValueError('分页参数不正确。')
        if status and status not in ('queued','running','done','failed','interrupted'):
            raise ValueError('任务状态不支持。')
        where = ' WHERE t.status=?' if status else ''
        args = [status] if status else []
        with self.connect() as db:
            total = db.execute(f'SELECT COUNT(*) FROM analysis_tasks t{where}', args).fetchone()[0]
            pages = max(1, (total + page_size - 1) // page_size)
            page = min(page, pages)
            active = db.execute("SELECT COUNT(*) FROM analysis_tasks WHERE status IN ('queued','running')").fetchone()[0]
            rows = [dict(row) for row in db.execute(f'''SELECT t.task_id,t.document_id,t.status,
                t.stage,t.error,t.validation_json,t.created_at,t.started_at,t.finished_at AS completed_at,a.analysis_id,
                d.video_id,d.title AS object_name,d.source_type
                FROM analysis_tasks t JOIN analysis_documents d ON d.document_id=t.document_id
                LEFT JOIN document_analyses a ON a.analysis_id=t.analysis_id AND d.deleted_at IS NULL
                {where} ORDER BY t.created_at DESC,t.rowid DESC LIMIT ? OFFSET ?''',
                (*args, page_size, (page-1)*page_size))]
        for row in rows:
            row['task_type'] = 'AI 文案分析'
            encoded = row.pop('validation_json')
            if encoded:
                try:
                    details = json.loads(encoded)
                except (TypeError, ValueError):
                    details = []
                if isinstance(details, list):
                    row['error_details'] = [detail for detail in details if isinstance(detail, str)]
        return {'items': rows, 'total': total, 'page': page,
                'page_size': page_size, 'total_pages': pages, 'active_count': active}
