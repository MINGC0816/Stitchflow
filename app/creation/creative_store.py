"""Persistence for creative sessions, generation batches and immutable draft versions."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def text_value(value, label, limit):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit:
        raise ValueError(f'{label}须为 1～{limit} 字的文本。')
    return value.strip()


class CreativeConflict(RuntimeError):
    pass


SCHEMA = """
CREATE TABLE IF NOT EXISTS creative_v2_sessions (
    session_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    title_edited INTEGER NOT NULL DEFAULT 0 CHECK(title_edited IN (0,1)),
    pinned INTEGER NOT NULL DEFAULT 0 CHECK(pinned IN (0,1)),
    archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0,1)),
    stage TEXT NOT NULL DEFAULT 'brief' CHECK(stage IN ('brief','selection','refine')),
    selected_draft_id TEXT,
    selected_batch_id TEXT,
    final_version_id TEXT,
    finalized_at TEXT,
    deleted_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (session_id, selected_draft_id) REFERENCES creative_v2_drafts(session_id,draft_id),
    FOREIGN KEY (session_id, selected_batch_id) REFERENCES creative_v2_batches(session_id,batch_id),
    FOREIGN KEY (session_id, final_version_id) REFERENCES creative_v2_versions(session_id,version_id)
);
CREATE INDEX IF NOT EXISTS creative_v2_session_list
    ON creative_v2_sessions(deleted_at, archived, pinned DESC, updated_at DESC, session_id);
CREATE TABLE IF NOT EXISTS creative_v2_configs (
    session_id TEXT PRIMARY KEY REFERENCES creative_v2_sessions(session_id),
    revision INTEGER NOT NULL DEFAULT 1 CHECK(revision > 0),
    config_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS creative_v2_tasks (
    task_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES creative_v2_sessions(session_id),
    request_key TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('generate','continue','revise')),
    status TEXT NOT NULL CHECK(status IN ('queued','running','done','failed','interrupted')),
    body_json TEXT NOT NULL,
    snapshot_json TEXT NOT NULL,
    result_json TEXT,
    error TEXT,
    created_at TEXT NOT NULL,
    finished_at TEXT,
    UNIQUE(session_id, task_id),
    UNIQUE(session_id, request_key)
);
CREATE UNIQUE INDEX IF NOT EXISTS creative_v2_one_active_task
    ON creative_v2_tasks(session_id) WHERE status IN ('queued','running');
CREATE INDEX IF NOT EXISTS creative_v2_task_history ON creative_v2_tasks(session_id,created_at DESC);
CREATE TABLE IF NOT EXISTS creative_v2_task_events (
    id INTEGER PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES creative_v2_tasks(task_id),
    stage TEXT NOT NULL,
    status TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS creative_v2_task_event_stream ON creative_v2_task_events(task_id,id);
CREATE TABLE IF NOT EXISTS creative_v2_batches (
    batch_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES creative_v2_sessions(session_id),
    task_id TEXT NOT NULL UNIQUE,
    number INTEGER NOT NULL CHECK(number > 0),
    reference_version_id TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(session_id, batch_id),
    UNIQUE(session_id, number),
    FOREIGN KEY (session_id,task_id) REFERENCES creative_v2_tasks(session_id,task_id),
    FOREIGN KEY (session_id,reference_version_id) REFERENCES creative_v2_versions(session_id,version_id)
);
CREATE TABLE IF NOT EXISTS creative_v2_drafts (
    draft_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES creative_v2_sessions(session_id),
    batch_id TEXT NOT NULL,
    number INTEGER NOT NULL CHECK(number > 0),
    name TEXT NOT NULL,
    creative_angle TEXT NOT NULL,
    strategy_id TEXT,
    strategy_name TEXT,
    plan_json TEXT NOT NULL,
    UNIQUE(session_id, draft_id),
    UNIQUE(batch_id, number),
    FOREIGN KEY (session_id,batch_id) REFERENCES creative_v2_batches(session_id,batch_id)
);
CREATE TABLE IF NOT EXISTS creative_v2_versions (
    version_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES creative_v2_sessions(session_id),
    draft_id TEXT NOT NULL,
    number INTEGER NOT NULL CHECK(number > 0),
    content TEXT NOT NULL,
    method TEXT NOT NULL CHECK(method IN ('generated','manual','ai','restored')),
    summary TEXT NOT NULL,
    quality_json TEXT,
    estimated_seconds REAL NOT NULL CHECK(estimated_seconds >= 0),
    task_id TEXT,
    source_version_id TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(session_id, version_id),
    UNIQUE(draft_id, version_id),
    UNIQUE(draft_id, number),
    FOREIGN KEY (session_id,draft_id) REFERENCES creative_v2_drafts(session_id,draft_id),
    FOREIGN KEY (session_id,task_id) REFERENCES creative_v2_tasks(session_id,task_id),
    FOREIGN KEY (draft_id,source_version_id) REFERENCES creative_v2_versions(draft_id,version_id)
);
CREATE TABLE IF NOT EXISTS creative_v2_messages (
    message_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES creative_v2_sessions(session_id),
    draft_id TEXT,
    version_id TEXT,
    task_id TEXT,
    role TEXT NOT NULL CHECK(role IN ('user','assistant','system')),
    kind TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (session_id,draft_id) REFERENCES creative_v2_drafts(session_id,draft_id),
    FOREIGN KEY (draft_id,version_id) REFERENCES creative_v2_versions(draft_id,version_id),
    FOREIGN KEY (session_id,task_id) REFERENCES creative_v2_tasks(session_id,task_id)
);
CREATE INDEX IF NOT EXISTS creative_v2_message_thread
    ON creative_v2_messages(session_id,draft_id,created_at DESC);
"""


class CreativeStore:
    def __init__(self, filename: Path):
        self.filename = Path(filename)
        with self.connect(wal=True) as db:
            db.executescript(SCHEMA)
            columns = {row[1] for row in db.execute('PRAGMA table_info(creative_v2_sessions)')}
            if 'template_id' not in columns:
                db.execute("ALTER TABLE creative_v2_sessions ADD COLUMN template_id TEXT NOT NULL DEFAULT 'default'")
                db.execute("ALTER TABLE creative_v2_sessions ADD COLUMN template_version INTEGER NOT NULL DEFAULT 1")

    @contextmanager
    def connect(self, *, write=False, wal=False):
        db = sqlite3.connect(self.filename, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        try:
            with db:
                if wal:
                    db.execute('PRAGMA journal_mode=WAL')
                db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
                yield db
        finally:
            db.close()

    @staticmethod
    def _session(db, session_id, *, deleted=False, writable=False):
        row = db.execute('SELECT * FROM creative_v2_sessions WHERE session_id=?', (session_id,)).fetchone()
        if row is None or (row['deleted_at'] and not deleted):
            raise LookupError('创作会话不存在。')
        if writable and row['archived']:
            raise CreativeConflict('恢复已归档的会话后再编辑。')
        return row

    @staticmethod
    def _config(db, session_id):
        row = db.execute('SELECT * FROM creative_v2_configs WHERE session_id=?', (session_id,)).fetchone()
        return {'revision': row['revision'], 'values': json.loads(row['config_json']),
                'updated_at': row['updated_at']}

    @staticmethod
    def _version(row):
        if not row:
            return None
        value = dict(row)
        quality = value.pop('quality_json')
        value['quality'] = json.loads(quality) if quality else None
        return value

    @staticmethod
    def _task_view(row):
        if not row:
            return None
        item = dict(row)
        item.pop('snapshot_json', None)
        item.pop('body_json', None)
        result = item.pop('result_json')
        item['result'] = json.loads(result) if result else None
        return item

    @staticmethod
    def _draft(db, session_id, draft_id):
        row = db.execute('SELECT * FROM creative_v2_drafts WHERE session_id=? AND draft_id=?',
                         (session_id, draft_id)).fetchone()
        if not row:
            raise LookupError('文案方案不存在。')
        value = dict(row)
        value['plan'] = json.loads(value.pop('plan_json'))
        return value

    def _current(self, db, draft_id):
        return self._version(db.execute('''SELECT * FROM creative_v2_versions
            WHERE draft_id=? ORDER BY number DESC LIMIT 1''', (draft_id,)).fetchone())

    def create_session(self, values, *, template=None):
        session_id, now = uuid.uuid4().hex, utc_now()
        with self.connect(write=True) as db:
            db.execute('''INSERT INTO creative_v2_sessions(session_id,title,created_at,updated_at)
                VALUES (?, '新建创作', ?, ?)''', (session_id, now, now))
            db.execute('''INSERT INTO creative_v2_configs(session_id,config_json,updated_at)
                VALUES (?,?,?)''', (session_id, encode(values), now))
            if template:
                db.execute('UPDATE creative_v2_sessions SET template_id=?,template_version=? WHERE session_id=?',
                           (template['template_id'], template['template_version'], session_id))
        return self.session(session_id)

    def list_sessions(self, *, scope='all', query='', page=1, page_size=20):
        filters = {'all': 's.deleted_at IS NULL',
                   'active': 's.deleted_at IS NULL AND s.archived=0 AND s.final_version_id IS NULL',
                   'archived': 's.deleted_at IS NULL AND s.archived=1', 'deleted': 's.deleted_at IS NOT NULL'}
        if scope not in filters:
            raise ValueError('会话筛选状态不正确。')
        page, page_size = self.pagination(page, page_size)
        where = filters[scope]
        args = []
        if query.strip():
            where += ''' AND (instr(lower(s.title),lower(?))>0 OR
                instr(lower(json_extract(c.config_json,'$.product_description')),lower(?))>0 OR
                instr(lower(json_extract(c.config_json,'$.product_facts_text')),lower(?))>0)'''
            args.extend([query.strip()[:200]] * 3)
        source = 'creative_v2_sessions s JOIN creative_v2_configs c USING(session_id)'
        with self.connect() as db:
            total = db.execute(f'SELECT COUNT(*) FROM {source} WHERE {where}', args).fetchone()[0]
            rows = [dict(row) for row in db.execute(f'''SELECT s.*,json_extract(c.config_json,
                '$.product_description') product_description FROM {source} WHERE {where}
                ORDER BY s.pinned DESC,s.updated_at DESC,s.session_id LIMIT ? OFFSET ?''',
                (*args, page_size, (page - 1) * page_size))]
            for item in rows:
                item['latest_task'] = self._task_view(db.execute('''SELECT * FROM creative_v2_tasks
                    WHERE session_id=? ORDER BY created_at DESC,rowid DESC LIMIT 1''',
                    (item['session_id'],)).fetchone())
        return self.page(rows, total, page, page_size)

    def session(self, session_id):
        with self.connect() as db:
            item = dict(self._session(db, session_id))
            item['config'] = self._config(db, session_id)
            item['draft_count'] = db.execute('SELECT COUNT(*) FROM creative_v2_drafts WHERE session_id=?',
                                             (session_id,)).fetchone()[0]
            item['final_version'] = self._version(db.execute('''SELECT * FROM creative_v2_versions
                WHERE session_id=? AND version_id=?''', (session_id, item['final_version_id'])).fetchone())
            item['latest_task'] = self._task_view(db.execute('''SELECT * FROM creative_v2_tasks
                WHERE session_id=? ORDER BY created_at DESC LIMIT 1''', (session_id,)).fetchone())
        return item

    def save_config(self, session_id, values, revision):
        if type(revision) is not int or revision < 1:
            raise ValueError('缺少创作配置版本。')
        with self.connect(write=True) as db:
            self._session(db, session_id, writable=True)
            existing = self._config(db, session_id)
            if existing['revision'] != revision:
                raise CreativeConflict('配置已在其他页面更新。请重新打开会话后再保存。')
            if values == existing['values']:
                saved = existing
            else:
                now = utc_now()
                db.execute('''UPDATE creative_v2_configs SET config_json=?,revision=revision+1,updated_at=?
                    WHERE session_id=?''', (encode(values), now, session_id))
                suggested = ' '.join(values['product_description'].split())[:32] or '新建创作'
                if values.get('primary_audience'):
                    suggested=values['primary_audience']['value']+' · '+('、'.join(values.get('directions',{}).get('focus',[])) or '门店口播')
                db.execute('''UPDATE creative_v2_sessions SET
                    title=CASE WHEN title_edited=0 THEN ? ELSE title END,updated_at=? WHERE session_id=?''',
                    (suggested, now, session_id))
                saved = self._config(db, session_id)
            title = self._session(db, session_id)['title']
        return {'config': saved, 'title': title}

    def update_session(self, session_id, changes):
        if not isinstance(changes, dict) or not changes or set(changes) - {'title', 'pinned', 'archived'}:
            raise ValueError('会话操作不正确。')
        values = dict(changes)
        if 'title' in values:
            values['title'] = text_value(values['title'], '会话名称', 80)
            values['title_edited'] = 1
        for key in ('pinned', 'archived'):
            if key in values and type(values[key]) is not bool:
                raise ValueError('会话状态必须为布尔值。')
        with self.connect(write=True) as db:
            self._session(db, session_id)
            if values.get('archived'):
                self._require_idle(db, session_id)
            self._update_session(db, session_id, values)
        return self.session(session_id)

    @staticmethod
    def _update_session(db, session_id, values):
        values = {**values, 'updated_at': utc_now()}
        setters = ','.join(f'{key}=?' for key in values)
        db.execute(f'UPDATE creative_v2_sessions SET {setters} WHERE session_id=?',
                   (*values.values(), session_id))

    @staticmethod
    def _require_idle(db, session_id):
        if db.execute("""SELECT 1 FROM creative_v2_tasks
            WHERE session_id=? AND status IN ('queued','running')""", (session_id,)).fetchone():
            raise CreativeConflict('当前会话有创作任务正在执行。')

    def delete_session(self, session_id):
        with self.connect(write=True) as db:
            item = self._session(db, session_id, deleted=True)
            if not item['deleted_at']:
                self._require_idle(db, session_id)
                self._update_session(db, session_id, {'deleted_at': utc_now()})
        return {'session_id': session_id, 'deleted': True}

    def restore_session(self, session_id):
        with self.connect(write=True) as db:
            item = self._session(db, session_id, deleted=True)
            if item['deleted_at']:
                self._update_session(db, session_id, {'deleted_at': None})
        return self.session(session_id)

    def set_view(self, session_id, stage, *, draft_id=None, batch_id=None):
        if stage not in ('brief', 'selection', 'refine'):
            raise ValueError('创作阶段不正确。')
        with self.connect(write=True) as db:
            session = self._session(db, session_id)
            values = {'stage': stage}
            if draft_id is not None:
                draft = self._draft(db, session_id, draft_id)
                values.update(selected_draft_id=draft_id, selected_batch_id=draft['batch_id'])
            elif batch_id is not None:
                self._batch(db, session_id, batch_id)
                values['selected_batch_id'] = batch_id
            if stage == 'refine' and not values.get('selected_draft_id', session['selected_draft_id']):
                raise ValueError('请先在方案筛选中选择一篇文案。')
            if stage == 'selection' and not values.get('selected_batch_id', session['selected_batch_id']):
                raise ValueError('当前会话暂无文案方案。')
            if any(session[key] != value for key, value in values.items()):
                self._update_session(db, session_id, values)
        return self.session(session_id)

    @staticmethod
    def pagination(page, page_size):
        page, page_size = int(page), int(page_size)
        if not 1 <= page <= 100000 or not 1 <= page_size <= 50:
            raise ValueError('分页参数不正确。')
        return page, page_size

    @staticmethod
    def page(rows, total, page, page_size):
        return {'items': rows, 'total': total, 'page': page, 'page_size': page_size,
                'total_pages': max(1, (total + page_size - 1) // page_size)}

    def batches(self, session_id, page=1, page_size=20):
        page, page_size = self.pagination(page, page_size)
        with self.connect() as db:
            self._session(db, session_id)
            total = db.execute('SELECT COUNT(*) FROM creative_v2_batches WHERE session_id=?',
                               (session_id,)).fetchone()[0]
            rows = [dict(row) for row in db.execute('''SELECT b.*, (SELECT COUNT(*) FROM creative_v2_drafts d
                WHERE d.batch_id=b.batch_id) draft_count FROM creative_v2_batches b
                WHERE b.session_id=? ORDER BY b.number DESC LIMIT ? OFFSET ?''',
                (session_id, page_size, (page - 1) * page_size))]
        return self.page(rows, total, page, page_size)

    @staticmethod
    def _batch(db, session_id, batch_id):
        row = db.execute('SELECT * FROM creative_v2_batches WHERE session_id=? AND batch_id=?',
                         (session_id, batch_id)).fetchone()
        if not row:
            raise LookupError('生成批次不存在。')
        return dict(row)

    def batch(self, session_id, batch_id):
        with self.connect() as db:
            self._session(db, session_id)
            item = self._batch(db, session_id, batch_id)
            item['drafts'] = []
            for row in db.execute('SELECT draft_id FROM creative_v2_drafts WHERE batch_id=? ORDER BY number',
                                  (batch_id,)):
                draft = self._draft(db, session_id, row['draft_id'])
                draft['current_version'] = self._current(db, row['draft_id'])
                item['drafts'].append(draft)
            if item['drafts']:
                item['generation_summary']=item['drafts'][0]['plan'].get('generation_summary')
        return item

    def draft(self, session_id, draft_id):
        with self.connect() as db:
            self._session(db, session_id)
            item = self._draft(db, session_id, draft_id)
            item['current_version'] = self._current(db, draft_id)
            from app.creation.revision_control import revision_context
            item['editing_context']=revision_context(db,session_id,item,item['current_version'])
        return item

    def history(self, session_id, draft_id, page=1, page_size=20):
        page, page_size = self.pagination(page, page_size)
        with self.connect() as db:
            self._session(db, session_id)
            self._draft(db, session_id, draft_id)
            total = db.execute('SELECT COUNT(*) FROM creative_v2_versions WHERE draft_id=?',
                               (draft_id,)).fetchone()[0]
            rows = [self._version(row) for row in db.execute('''SELECT * FROM creative_v2_versions
                WHERE draft_id=? ORDER BY number DESC LIMIT ? OFFSET ?''',
                (draft_id, page_size, (page - 1) * page_size))]
        return self.page(rows, total, page, page_size)

    def messages(self, session_id, draft_id, page=1, page_size=30):
        page, page_size = self.pagination(page, page_size)
        with self.connect() as db:
            self._session(db, session_id)
            self._draft(db, session_id, draft_id)
            where = 'WHERE session_id=? AND draft_id=?'
            total = db.execute(f'SELECT COUNT(*) FROM creative_v2_messages {where}',
                               (session_id, draft_id)).fetchone()[0]
            rows = [dict(row) for row in db.execute(f'''SELECT * FROM creative_v2_messages {where}
                ORDER BY created_at DESC,rowid DESC LIMIT ? OFFSET ?''',
                (session_id, draft_id, page_size, (page - 1) * page_size))]
        return self.page(rows, total, page, page_size)

    def _expect_current(self, db, draft_id, version_id):
        current = self._current(db, draft_id)
        if not current or current['version_id'] != version_id:
            raise CreativeConflict('文案版本已更新。请加载最新版本后重试。')
        return current

    @staticmethod
    def _add_version(db, session_id, draft_id, number, content, method, summary,
                     estimated_seconds, *, quality=None, task_id=None, source_id=None):
        version_id = uuid.uuid4().hex
        db.execute('''INSERT INTO creative_v2_versions(version_id,session_id,draft_id,number,content,
            method,summary,quality_json,estimated_seconds,task_id,source_version_id,created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)''',
            (version_id, session_id, draft_id, number, content, method, summary,
             encode(quality) if quality is not None else None, estimated_seconds, task_id, source_id, utc_now()))
        return version_id

    @staticmethod
    def add_message(db, session_id, draft_id, version_id, role, kind, content, task_id=None):
        db.execute('''INSERT INTO creative_v2_messages(message_id,session_id,draft_id,version_id,
            role,kind,content,task_id,created_at) VALUES (?,?,?,?,?,?,?,?,?)''',
            (uuid.uuid4().hex, session_id, draft_id, version_id, role, kind, content, task_id, utc_now()))

    def edit(self, session_id, draft_id, expected_id, *, content=None, restore_id=None, estimate):
        with self.connect(write=True) as db:
            self._session(db, session_id, writable=True)
            self._draft(db, session_id, draft_id)
            parent = self._expect_current(db, draft_id, expected_id)
            if restore_id is not None:
                previous = self._version(db.execute('''SELECT * FROM creative_v2_versions
                    WHERE draft_id=? AND version_id=?''', (draft_id, restore_id)).fetchone())
                if not previous:
                    raise LookupError('要恢复的历史版本不存在。')
                version_id = self._add_version(db, session_id, draft_id, parent['number'] + 1,
                    previous['content'], 'restored', f'恢复 V{previous["number"]}',
                    previous['estimated_seconds'], quality=previous['quality'], source_id=restore_id)
            else:
                content = text_value(content, '文案', 5000)
                if content == parent['content']:
                    return parent
                version_id = self._add_version(db, session_id, draft_id, parent['number'] + 1,
                    content, 'manual', '手动编辑', estimate(content), source_id=expected_id)
            current = self._current(db, draft_id)
            self.add_message(db, session_id, draft_id, version_id, 'system', current['method'],
                             f'已保存 V{current["number"]} · {current["summary"]}')
            self._update_session(db, session_id, {})
        return current

    def finalize(self, session_id, draft_id, version_id):
        with self.connect(write=True) as db:
            session = self._session(db, session_id, writable=True)
            self._require_idle(db, session_id)
            self._draft(db, session_id, draft_id)
            current = self._expect_current(db, draft_id, version_id)
            if session['final_version_id'] != version_id:
                self._update_session(db, session_id, {'final_version_id': version_id, 'finalized_at': utc_now()})
                self.add_message(db, session_id, draft_id, version_id, 'system', 'finalized',
                                 f'已确认 V{current["number"]} 为定稿。')
        return self.session(session_id)

    def save_batch(self, db, task, values, reference_id):
        session_id, task_id = task['session_id'], task['task_id']
        self._session(db, session_id, writable=True)
        number = db.execute('SELECT COALESCE(MAX(number),0)+1 FROM creative_v2_batches WHERE session_id=?',
                            (session_id,)).fetchone()[0]
        batch_id = uuid.uuid4().hex
        db.execute('''INSERT INTO creative_v2_batches(batch_id,session_id,task_id,number,reference_version_id,
            created_at) VALUES (?,?,?,?,?,?)''', (batch_id, session_id, task_id, number, reference_id, utc_now()))
        for index, value in enumerate(values, 1):
            draft_id = uuid.uuid4().hex
            db.execute('''INSERT INTO creative_v2_drafts(draft_id,session_id,batch_id,number,name,
                creative_angle,strategy_id,strategy_name,plan_json) VALUES (?,?,?,?,?,?,?,?,?)''',
                (draft_id, session_id, batch_id, value['plan'].get('generation_position',index), value['name'], value['creative_angle'],
                 value['strategy_id'], value['strategy_name'], encode(value['plan'])))
            self._add_version(db, session_id, draft_id, 1, value['content'], 'generated', 'AI 生成并质检',
                value['estimated_seconds'], quality=value['quality'], task_id=task_id)
        self._update_session(db, session_id, {'selected_batch_id': batch_id, 'stage': 'selection'})
        result={'batch_id': batch_id, 'draft_count': len(values)}
        if values and values[0]['plan'].get('generation_summary'):
            result.update(values[0]['plan']['generation_summary'])
        return result

    def save_ai_revision(self, db, task, target, instruction, content, estimate):
        quality=None
        summary=instruction
        if isinstance(content,dict):
            quality=content['quality'];summary=content.get('summary',instruction);content=content['content']
        session_id, task_id = task['session_id'], task['task_id']
        self._session(db, session_id, writable=True)
        parent = self._expect_current(db, target['draft_id'], target['version_id'])
        draft_id, number = parent['draft_id'], parent['number'] + 1
        version_id = self._add_version(db, session_id, draft_id, number, content, 'ai',
            summary, estimate(content), quality=quality, task_id=task_id, source_id=parent['version_id'])
        self.add_message(db, session_id, draft_id, version_id, 'assistant', 'revision',
                         f'已保存 V{number} · {summary}。原文 V{parent["number"]} 可在版本历史中查看。', task_id)
        self._update_session(db, session_id, {})
        return {'draft_id': draft_id, 'version_id': version_id, 'number': number}

