"""SQLite persistence for strategy cards, sources, candidates and operations."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path

from app.analysis.analysis_fields import MANAGED_RESULT_VERSION


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def digest(value):
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


JSON_FIELDS = ('applicable_categories', 'applicable_audiences', 'applicable_needs',
               'structure', 'hook_patterns', 'writing_guidelines')
CARD_FIELDS = ('strategy_name', 'primary_strategy', *JSON_FIELDS, 'creative_logic')
STATUSES = ('active', 'disabled', 'review', 'archived')
VIDEO_STRATEGY_ORIGIN = 'video_strategy_v1'


class StrategyStore:
    def __init__(self, filename: Path):
        self.filename = Path(filename)
        self._init()

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.filename, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA busy_timeout=30000')
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('PRAGMA foreign_keys=ON')
        try:
            with db:
                yield db
        finally:
            db.close()

    def _init(self):
        with self.connect() as db:
            columns = {row[1] for row in db.execute('PRAGMA table_info(analysis_documents)')}
            if 'deleted_at' not in columns:
                db.execute('ALTER TABLE analysis_documents ADD COLUMN deleted_at TEXT')
            db.executescript('''
            CREATE TABLE IF NOT EXISTS strategy_prompts (
                prompt_key TEXT NOT NULL, prompt_hash TEXT NOT NULL, version TEXT NOT NULL,
                prompt_text TEXT NOT NULL, is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL, PRIMARY KEY(prompt_key,prompt_hash)
            );
            CREATE TABLE IF NOT EXISTS strategy_cards (
                strategy_id TEXT PRIMARY KEY, strategy_name TEXT NOT NULL,
                primary_strategy TEXT NOT NULL, applicable_categories_json TEXT NOT NULL,
                applicable_audiences_json TEXT NOT NULL, applicable_needs_json TEXT NOT NULL,
                creative_logic TEXT NOT NULL, structure_json TEXT NOT NULL,
                hook_patterns_json TEXT NOT NULL, writing_guidelines_json TEXT NOT NULL,
                status TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1,
                support_count INTEGER NOT NULL DEFAULT 0, content_hash TEXT NOT NULL,
                origin TEXT NOT NULL DEFAULT 'llm', created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_strategy_cards_list
                ON strategy_cards(status,primary_strategy,updated_at DESC);
            CREATE TABLE IF NOT EXISTS strategy_card_versions (
                version_id TEXT PRIMARY KEY, strategy_id TEXT NOT NULL, version INTEGER NOT NULL,
                card_json TEXT NOT NULL, change_reason TEXT NOT NULL, created_at TEXT NOT NULL,
                UNIQUE(strategy_id,version),
                FOREIGN KEY(strategy_id) REFERENCES strategy_cards(strategy_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS strategy_templates (
                template_id TEXT PRIMARY KEY, strategy_id TEXT NOT NULL,
                template_name TEXT NOT NULL, structure_json TEXT NOT NULL,
                hook_patterns_json TEXT NOT NULL, writing_guidelines_json TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                FOREIGN KEY(strategy_id) REFERENCES strategy_cards(strategy_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS strategy_template_sources (
                template_id TEXT NOT NULL, document_id TEXT NOT NULL,
                PRIMARY KEY(template_id,document_id),
                FOREIGN KEY(template_id) REFERENCES strategy_templates(template_id) ON DELETE CASCADE,
                FOREIGN KEY(document_id) REFERENCES analysis_documents(document_id)
            );
            CREATE TABLE IF NOT EXISTS strategy_sources (
                strategy_id TEXT NOT NULL, document_id TEXT NOT NULL, analysis_id TEXT NOT NULL,
                linked_by TEXT NOT NULL, confidence REAL, reason TEXT, created_at TEXT NOT NULL,
                PRIMARY KEY(strategy_id,document_id),
                FOREIGN KEY(strategy_id) REFERENCES strategy_cards(strategy_id) ON DELETE CASCADE,
                FOREIGN KEY(document_id) REFERENCES analysis_documents(document_id),
                FOREIGN KEY(analysis_id) REFERENCES document_analyses(analysis_id)
            );
            CREATE INDEX IF NOT EXISTS idx_strategy_sources_document
                ON strategy_sources(document_id,strategy_id);
            CREATE TABLE IF NOT EXISTS strategy_candidates (
                candidate_id TEXT PRIMARY KEY, document_id TEXT NOT NULL UNIQUE,
                analysis_id TEXT NOT NULL, primary_strategy TEXT NOT NULL,
                signature TEXT NOT NULL, status TEXT NOT NULL, reason TEXT,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                FOREIGN KEY(document_id) REFERENCES analysis_documents(document_id),
                FOREIGN KEY(analysis_id) REFERENCES document_analyses(analysis_id)
            );
            CREATE INDEX IF NOT EXISTS idx_strategy_candidates_pool
                ON strategy_candidates(status,primary_strategy,created_at);
            CREATE TABLE IF NOT EXISTS strategy_tasks (
                task_id TEXT PRIMARY KEY, task_type TEXT NOT NULL, status TEXT NOT NULL,
                stage TEXT NOT NULL, batch_hash TEXT, strategy_id TEXT, analysis_id TEXT,
                prompt_hash TEXT, config_hash TEXT, input_json TEXT NOT NULL DEFAULT '{}',
                raw_response TEXT, result_json TEXT, error TEXT,
                created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_strategy_tasks_list
                ON strategy_tasks(status,created_at DESC);
            CREATE TABLE IF NOT EXISTS strategy_operation_logs (
                log_id TEXT PRIMARY KEY, action TEXT NOT NULL, strategy_id TEXT,
                document_id TEXT, detail_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL
            );
            ''')
            card_columns = {row[1] for row in db.execute('PRAGMA table_info(strategy_cards)')}
            if 'manual_locked' not in card_columns:
                db.execute('ALTER TABLE strategy_cards ADD COLUMN manual_locked INTEGER NOT NULL DEFAULT 0')
            for table in ('strategy_cards', 'strategy_tasks'):
                columns = {row[1] for row in db.execute('PRAGMA table_info(' + table + ')')}
                if 'template_id' not in columns:
                    db.execute("ALTER TABLE " + table + " ADD COLUMN template_id TEXT NOT NULL DEFAULT 'default'")
                    db.execute("ALTER TABLE " + table + " ADD COLUMN template_version INTEGER NOT NULL DEFAULT 1")

    def register_prompts(self, prompts: dict[str, dict]):
        with self.connect() as db:
            for key, prompt in prompts.items():
                db.execute('UPDATE strategy_prompts SET is_active=0 WHERE prompt_key=?', (key,))
                db.execute('''INSERT INTO strategy_prompts
                    (prompt_key,prompt_hash,version,prompt_text,is_active,created_at)
                    VALUES (?,?,?,?,1,?) ON CONFLICT(prompt_key,prompt_hash) DO UPDATE SET
                    version=excluded.version,prompt_text=excluded.prompt_text,is_active=1''',
                    (key, prompt['hash'], prompt['version'], prompt['text'], utc_now()))

    @staticmethod
    def _decode(row):
        if not row: return None
        item = dict(row)
        for field in JSON_FIELDS:
            key = field + '_json'
            if key in item: item[field] = json.loads(item.pop(key) or '[]')
        return item

    @staticmethod
    def _card_content(card):
        return {field: card.get(field, [] if field in JSON_FIELDS else '') for field in CARD_FIELDS}

    def _next_id(self, db):
        values = [int(row[0][2:]) for row in db.execute(
            "SELECT strategy_id FROM strategy_cards WHERE strategy_id GLOB 'ST[0-9]*'")
                  if row[0][2:].isdigit()]
        return f'ST{(max(values, default=0)+1):03d}'

    def analysis_rows(self, document_ids=None, *, connection=None, current_only=False, focus_only=False):
        current = ' AND a2.content_hash=d.content_hash' if current_only else ''
        focus = (" AND a2.prompt_version=? AND json_type(a2.result_json, '$.focus_tags')='array'"
                 if focus_only else '')
        clauses = ['d.deleted_at IS NULL', f'''a.analysis_id=(SELECT a2.analysis_id
            FROM document_analyses a2 WHERE a2.document_id=d.document_id
            {current}{focus} ORDER BY a2.created_at DESC,a2.rowid DESC LIMIT 1)''']
        args = [MANAGED_RESULT_VERSION] if focus_only else []
        if document_ids is not None:
            if not document_ids: return []
            clauses.append('d.document_id IN (' + ','.join('?' for _ in document_ids) + ')')
            args.extend(document_ids)
        with (self.connect() if connection is None else nullcontext(connection)) as db:
            rows = [dict(row) for row in db.execute(f'''SELECT d.document_id,d.title,d.source_type,
                d.source_ref,d.content_hash,a.analysis_id,a.result_json,a.created_at
                FROM analysis_documents d JOIN document_analyses a ON a.document_id=d.document_id
                WHERE {' AND '.join(clauses)} ORDER BY d.document_id''', args)]
        for row in rows: row['result'] = json.loads(row.pop('result_json'))
        return rows

    def card(self, strategy_id, *, include_sources=True, include_versions=True):
        with self.connect() as db:
            row = db.execute('SELECT * FROM strategy_cards WHERE strategy_id=? AND origin<>?',
                             (strategy_id, VIDEO_STRATEGY_ORIGIN)).fetchone()
            if not row: return None
            item = self._decode(row)
            item['templates'] = []
            for template in db.execute('SELECT * FROM strategy_templates WHERE strategy_id=? ORDER BY created_at,template_id',(strategy_id,)):
                value = dict(template)
                for field in ('structure','hook_patterns','writing_guidelines'):
                    value[field] = json.loads(value.pop(field+'_json'))
                value['source_document_ids'] = [x[0] for x in db.execute('SELECT document_id FROM strategy_template_sources WHERE template_id=?',(value['template_id'],))]
                item['templates'].append(value)
            if include_sources:
                item['sources'] = [dict(x) for x in db.execute('''SELECT s.document_id,s.analysis_id,
                    s.linked_by,s.confidence,s.reason,s.created_at,d.title,d.source_type,d.source_ref,d.content
                    FROM strategy_sources s JOIN analysis_documents d ON d.document_id=s.document_id
                    WHERE s.strategy_id=? AND d.deleted_at IS NULL ORDER BY s.created_at DESC''', (strategy_id,))]
            if include_versions:
                item['versions'] = [dict(x) for x in db.execute('''SELECT version,change_reason,created_at,card_json
                    FROM strategy_card_versions WHERE strategy_id=? ORDER BY version DESC''', (strategy_id,))]
                for version in item['versions']:
                    version['card'] = json.loads(version.pop('card_json'))
        return item

    def video_strategy(self, strategy_id):
        with self.connect() as db:
            row = db.execute("""SELECT v.card_json FROM strategy_cards c
                JOIN strategy_card_versions v ON v.strategy_id=c.strategy_id AND v.version=c.version
                WHERE c.strategy_id=? AND c.origin=? AND c.status='active'
                  AND json_type(v.card_json, '$.applicability.focus_tags')='array'""",
                (strategy_id, VIDEO_STRATEGY_ORIGIN)).fetchone()
        return json.loads(row['card_json']) if row else None

    def video_strategies(self, *, connection=None):
        with (self.connect() if connection is None else nullcontext(connection)) as db:
            rows = db.execute("""SELECT c.strategy_id,v.card_json FROM strategy_cards c
                JOIN strategy_card_versions v ON v.strategy_id=c.strategy_id AND v.version=c.version
                WHERE c.origin=? AND c.status='active'
                  AND json_type(v.card_json, '$.applicability.focus_tags')='array'
                ORDER BY c.strategy_id""",
                (VIDEO_STRATEGY_ORIGIN,)).fetchall()
        return [{'strategy_id': row['strategy_id'], 'card': json.loads(row['card_json'])} for row in rows]

    def retrieval_snapshot(self):
        with self.connect() as db:
            db.execute('BEGIN')
            return self.video_strategies(connection=db), self.analysis_rows(
                connection=db, current_only=True, focus_only=True)

    def claim_video_strategy_task(self, task_id):
        with self.connect() as db:
            cursor = db.execute("""UPDATE strategy_tasks
                SET status='running',stage='正在归纳视频策略',started_at=?
                WHERE task_id=? AND task_type=? AND status IN ('queued','interrupted')""",
                (utc_now(), task_id, VIDEO_STRATEGY_ORIGIN))
            return cursor.rowcount == 1

    def finish_video_strategy_task(self, db, task_id, report, analysis_ids):
        cards = report['strategies']
        template = db.execute('SELECT template_id,template_version FROM strategy_tasks WHERE task_id=?',
                              (task_id,)).fetchone()
        source_ids = sorted({card_id for card in cards
                             for card_id in card['evidence']['source_card_ids']})
        now = utc_now()
        if not db.execute("""SELECT 1 FROM strategy_tasks
            WHERE task_id=? AND task_type=? AND status='running'""",
            (task_id, VIDEO_STRATEGY_ORIGIN)).fetchone():
            raise ValueError('视频策略任务当前无法提交。')
        current = {row['document_id']: row['analysis_id']
                   for row in self.analysis_rows(source_ids, connection=db, current_only=True, focus_only=True)}
        if current != {card_id: analysis_ids[card_id] for card_id in source_ids}:
            raise ValueError('生成期间来源知识卡已更新或删除，请重新生成。')
        strategy_ids = []
        for card in cards:
            ids = card['evidence']['source_card_ids']
            content_hash = digest([card, {card_id: current[card_id] for card_id in ids}])
            existing = db.execute("""SELECT strategy_id FROM strategy_cards
                WHERE origin=? AND status='active' AND content_hash=?""",
                (VIDEO_STRATEGY_ORIGIN, content_hash)).fetchone()
            if existing:
                strategy_ids.append(existing['strategy_id'])
                continue
            strategy_id = self._next_id(db)
            db.execute("""INSERT INTO strategy_cards (strategy_id,strategy_name,primary_strategy,
                applicable_categories_json,applicable_audiences_json,applicable_needs_json,
                creative_logic,structure_json,hook_patterns_json,writing_guidelines_json,
                status,support_count,content_hash,origin,created_at,updated_at)
                VALUES (?,?,'',?,'[]','[]',?,'[]','[]','[]','active',?,?,?,?,?)""",
                (strategy_id, card['name'], json.dumps(card['categories']['level2'], ensure_ascii=False),
                 card['core_logic'], len(ids), content_hash, VIDEO_STRATEGY_ORIGIN, now, now))
            db.execute("""INSERT INTO strategy_card_versions
                (version_id,strategy_id,version,card_json,change_reason,created_at)
                VALUES (?,?,1,?,'视频策略 V1 归纳',?)""",
                (uuid.uuid4().hex, strategy_id, json.dumps(card, ensure_ascii=False), now))
            db.execute('UPDATE strategy_cards SET template_id=?,template_version=? WHERE strategy_id=?',
                       (template['template_id'], template['template_version'], strategy_id))
            db.executemany("""INSERT INTO strategy_sources
                (strategy_id,document_id,analysis_id,linked_by,created_at) VALUES (?,?,?,?,?)""",
                [(strategy_id, card_id, current[card_id], VIDEO_STRATEGY_ORIGIN, now)
                 for card_id in ids])
            strategy_ids.append(strategy_id)
        result = {'strategy_ids': strategy_ids, 'strategy_count': len(strategy_ids),
                  'skipped': report['skipped'], 'errors': report['errors']}
        failed = bool(report['errors'])
        db.execute("""UPDATE strategy_tasks SET status=?,stage=?,error=?,result_json=?,finished_at=?
            WHERE task_id=?""", ('failed' if failed else 'done',
            '存在生成失败的批次或分组' if failed else '视频策略生成完成',
            report['errors'][0]['error'] if failed else None,
            json.dumps(result, ensure_ascii=False), now, task_id))
        self._log(db, 'video_strategy_generation', None, None,
                  {'task_id': task_id, **result})
        return result

    def list_cards(self, page=1, page_size=10, keyword='', primary_strategy='', status='', category='', audience='', need=''):
        page, page_size = int(page), int(page_size)
        if page < 1 or page_size not in (10,20,50): raise ValueError('分页参数不正确。')
        if status and status not in STATUSES: raise ValueError('策略状态不正确。')
        clauses, args = ['origin<>?'], [VIDEO_STRATEGY_ORIGIN]
        if keyword:
            clauses.append('(strategy_name LIKE ? OR creative_logic LIKE ?)')
            args += ['%'+keyword.strip()+'%']*2
        if primary_strategy: clauses.append('primary_strategy=?'); args.append(primary_strategy)
        if status: clauses.append('status=?'); args.append(status)
        for field,value in (('applicable_categories',category),('applicable_audiences',audience),('applicable_needs',need)):
            if value:
                clauses.append(f'EXISTS (SELECT 1 FROM json_each(strategy_cards.{field}_json) WHERE value=?)')
                args.append(value)
        where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
        with self.connect() as db:
            total = db.execute('SELECT COUNT(*) FROM strategy_cards'+where,args).fetchone()[0]
            rows = [self._decode(x) for x in db.execute('''SELECT * FROM strategy_cards'''+where+
                ''' ORDER BY primary_strategy,CASE status WHEN 'active' THEN 0 WHEN 'review' THEN 1
                WHEN 'disabled' THEN 2 ELSE 3 END,updated_at DESC LIMIT ? OFFSET ?''',
                (*args,page_size,(page-1)*page_size))]
            strategies = [x[0] for x in db.execute(
                'SELECT DISTINCT primary_strategy FROM strategy_cards WHERE origin<>? ORDER BY 1',
                (VIDEO_STRATEGY_ORIGIN,))]
        return {'items':rows,'total':total,'page':page,'page_size':page_size,
                'total_pages':max(1,(total+page_size-1)//page_size),'primary_strategies':strategies}

    def save_card(self, card, source_ids, *, strategy_id=None, reason='LLM 归纳', origin='llm',
                  linked_by='induction', confidence=None, link_reason=None, replace_sources=False,
                  manual=False):
        source_ids = list(dict.fromkeys(source_ids))
        template = self.template_snapshot() if hasattr(self, 'template_snapshot') else {
            'template_id': 'default', 'template_version': 1}
        now = utc_now()
        with self.connect() as db:
            if source_ids:
                marks=','.join('?' for _ in source_ids)
                rows={r['document_id']:r for r in db.execute(f'''SELECT d.document_id,a.analysis_id
                    FROM analysis_documents d JOIN document_analyses a ON a.document_id=d.document_id
                    WHERE d.deleted_at IS NULL AND d.document_id IN ({marks}) AND
                    a.analysis_id=(SELECT a2.analysis_id FROM document_analyses a2
                    WHERE a2.document_id=d.document_id ORDER BY a2.created_at DESC,a2.rowid DESC LIMIT 1)''',source_ids)}
                missing=set(source_ids)-set(rows)
                if missing: raise ValueError('策略来源不存在或已删除：'+'、'.join(sorted(missing)))
            else: rows={}
            existing = db.execute('SELECT * FROM strategy_cards WHERE strategy_id=?',(strategy_id,)).fetchone() if strategy_id else None
            if existing and existing['origin'] == VIDEO_STRATEGY_ORIGIN:
                raise LookupError('策略卡不属于原策略库。')
            if existing and not manual and (existing['manual_locked'] or existing['status'] in ('disabled','archived')):
                raise ValueError('策略已由人工维护、禁用或归档，自动流程不能覆盖。')
            strategy_id = strategy_id or self._next_id(db)
            content=self._card_content(card); content_hash=digest(content)
            if existing:
                version=existing['version'] if existing['content_hash']==content_hash else existing['version']+1
                db.execute('''UPDATE strategy_cards SET strategy_name=?,primary_strategy=?,
                    applicable_categories_json=?,applicable_audiences_json=?,applicable_needs_json=?,
                    creative_logic=?,structure_json=?,hook_patterns_json=?,writing_guidelines_json=?,
                    version=?,content_hash=?,updated_at=? WHERE strategy_id=?''',
                    (content['strategy_name'],content['primary_strategy'],
                     *[json.dumps(content[f],ensure_ascii=False,separators=(',',':')) for f in JSON_FIELDS[:3]],
                     content['creative_logic'],
                     *[json.dumps(content[f],ensure_ascii=False,separators=(',',':')) for f in JSON_FIELDS[3:]],
                     version,content_hash,now,strategy_id))
            else:
                version=1
                db.execute('''INSERT INTO strategy_cards (strategy_id,strategy_name,primary_strategy,
                    applicable_categories_json,applicable_audiences_json,applicable_needs_json,
                    creative_logic,structure_json,hook_patterns_json,writing_guidelines_json,status,
                    version,support_count,content_hash,origin,created_at,updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,'active',?,0,?,?,?,?)''',
                    (strategy_id,content['strategy_name'],content['primary_strategy'],
                     *[json.dumps(content[f],ensure_ascii=False,separators=(',',':')) for f in JSON_FIELDS[:3]],
                     content['creative_logic'],
                     *[json.dumps(content[f],ensure_ascii=False,separators=(',',':')) for f in JSON_FIELDS[3:]],
                     version,content_hash,origin,now,now))
            version_exists=db.execute('SELECT 1 FROM strategy_card_versions WHERE strategy_id=? AND version=?',(strategy_id,version)).fetchone()
            if not version_exists:
                snapshot={**content,'strategy_id':strategy_id,'status':existing['status'] if existing else 'active',
                          'version':version,'analysis_template':template}
                db.execute('''INSERT INTO strategy_card_versions
                    (version_id,strategy_id,version,card_json,change_reason,created_at) VALUES (?,?,?,?,?,?)''',
                    (uuid.uuid4().hex,strategy_id,version,json.dumps(snapshot,ensure_ascii=False,separators=(',',':')),reason,now))
            if replace_sources:
                db.execute('DELETE FROM strategy_sources WHERE strategy_id=?', (strategy_id,))
            for document_id,row in rows.items():
                db.execute('''INSERT INTO strategy_sources
                    (strategy_id,document_id,analysis_id,linked_by,confidence,reason,created_at)
                    VALUES (?,?,?,?,?,?,?) ON CONFLICT(strategy_id,document_id) DO UPDATE SET
                    analysis_id=excluded.analysis_id,linked_by=excluded.linked_by,
                    confidence=excluded.confidence,reason=excluded.reason''',
                    (strategy_id,document_id,row['analysis_id'],linked_by,confidence,link_reason,now))
            count=db.execute('SELECT COUNT(*) FROM strategy_sources WHERE strategy_id=?',(strategy_id,)).fetchone()[0]
            db.execute('UPDATE strategy_cards SET support_count=?,updated_at=? WHERE strategy_id=?',(count,now,strategy_id))
            db.execute('UPDATE strategy_cards SET template_id=?,template_version=? WHERE strategy_id=?',
                       (template['template_id'],template['template_version'],strategy_id))
            self._log(db,'card_saved',strategy_id,None,{'reason':reason,'version':version,'sources':source_ids})
        return self.card(strategy_id)

    def update_card(self, strategy_id, card, reason='人工编辑'):
        existing=self.card(strategy_id,include_sources=True,include_versions=False)
        if not existing: raise LookupError('策略卡不存在。')
        result=self.save_card(card,[x['document_id'] for x in existing['sources']],strategy_id=strategy_id,
                              reason=reason,origin=existing['origin'],linked_by='manual',manual=True)
        with self.connect() as db:
            db.execute('UPDATE strategy_cards SET manual_locked=1 WHERE strategy_id=?',(strategy_id,))
        result['manual_locked']=1
        return result

    def add_template(self, strategy_id, template, source_ids):
        source_ids=list(dict.fromkeys(source_ids)); now=utc_now()
        name=str(template.get('template_name') or '').strip()
        if not name: raise ValueError('模板名称不能为空。')
        fields=('structure','hook_patterns','writing_guidelines')
        for field in fields:
            if not isinstance(template.get(field),list) or any(not isinstance(x,str) or not x.strip() for x in template[field]):
                raise ValueError('模板内容必须是字符串数组。')
        if not template['structure']: raise ValueError('模板必须包含创作步骤。')
        with self.connect() as db:
            card=db.execute('SELECT status,manual_locked FROM strategy_cards WHERE strategy_id=?',(strategy_id,)).fetchone()
            if not card: raise LookupError('策略卡不存在。')
            if card['manual_locked'] or card['status'] in ('disabled','archived'):
                raise ValueError('策略已由人工维护、禁用或归档，自动流程不能覆盖。')
            for doc in source_ids:
                if not db.execute('SELECT 1 FROM strategy_sources WHERE strategy_id=? AND document_id=?',(strategy_id,doc)).fetchone():
                    raise ValueError('模板来源必须属于该策略。')
            values=[json.dumps(template[f],ensure_ascii=False,separators=(',',':')) for f in fields]
            existing=db.execute('''SELECT template_id FROM strategy_templates WHERE strategy_id=?
                AND template_name=? AND structure_json=? AND hook_patterns_json=? AND writing_guidelines_json=?''',
                (strategy_id,name,*values)).fetchone()
            template_id=existing['template_id'] if existing else uuid.uuid4().hex
            if not existing:
                db.execute('''INSERT INTO strategy_templates VALUES (?,?,?,?,?,?,?,?)''',
                    (template_id,strategy_id,name,*values,now,now))
            for doc in source_ids:
                db.execute('INSERT OR IGNORE INTO strategy_template_sources VALUES (?,?)',(template_id,doc))
        return template_id

    def replace_templates(self, strategy_id, templates):
        """Replace generated L3 templates while preserving the parent L2 id."""
        with self.connect() as db:
            card=db.execute('SELECT status,manual_locked FROM strategy_cards WHERE strategy_id=?',(strategy_id,)).fetchone()
            if not card: raise LookupError('策略卡不存在。')
            if card['manual_locked'] or card['status'] in ('disabled','archived'):
                raise ValueError('策略已由人工维护、禁用或归档，自动流程不能覆盖。')
            db.execute('DELETE FROM strategy_templates WHERE strategy_id=?',(strategy_id,))
            for template in templates:
                name=str(template.get('template_name') or '').strip()
                fields=('structure','hook_patterns','writing_guidelines')
                if not name or not isinstance(template.get('structure'),list) or not template['structure']:
                    raise ValueError('模板名称和创作步骤不能为空。')
                if any(not isinstance(template.get(field),list) or any(not isinstance(x,str) or not x.strip() for x in template[field]) for field in fields):
                    raise ValueError('模板内容必须是字符串数组。')
                values=[json.dumps(template[field],ensure_ascii=False,separators=(',',':')) for field in fields]
                template_id=uuid.uuid4().hex
                db.execute('INSERT INTO strategy_templates VALUES (?,?,?,?,?,?,?,?)',
                    (template_id,strategy_id,name,*values,utc_now(),utc_now()))
                for document_id in dict.fromkeys(template.get('source_sample_ids',[])):
                    if not db.execute('SELECT 1 FROM strategy_sources WHERE strategy_id=? AND document_id=?',(strategy_id,document_id)).fetchone():
                        raise ValueError('模板来源必须属于该策略。')
                    db.execute('INSERT OR IGNORE INTO strategy_template_sources VALUES (?,?)',(template_id,document_id))
        return self.card(strategy_id)

    def set_status(self, strategy_id, status):
        if status not in STATUSES: raise ValueError('策略状态不正确。')
        with self.connect() as db:
            if not db.execute('SELECT 1 FROM strategy_cards WHERE strategy_id=? AND origin<>?',
                              (strategy_id, VIDEO_STRATEGY_ORIGIN)).fetchone():
                raise LookupError('策略卡不存在。')
            db.execute('UPDATE strategy_cards SET status=?,updated_at=? WHERE strategy_id=?',(status,utc_now(),strategy_id))
            self._log(db,'status_changed',strategy_id,None,{'status':status})
        return self.card(strategy_id)

    def shortlist(self, analysis, limit=12):
        result=analysis['result']; copy=result.get('copywriting',{}); fashion=result.get('fashion_domain',{})
        primary=copy.get('primary_strategy','')
        tags=set(fashion.get('target_audiences',[])+fashion.get('pain_points',[]))
        tags.update(fashion.get('consumer_needs',{}).get('functional',[])); tags.update(fashion.get('consumer_needs',{}).get('emotional',[]))
        categories=set(fashion.get('categories', [p['primary_category'] for p in fashion.get('products',[])
                                                 if p.get('primary_category')]))
        if categories & {'半身裙', '连衣裙'}:
            categories.add('裙装')
        from app.legacy.strategy_taxonomy import L1_STRATEGIES
        if primary not in L1_STRATEGIES: primary='其他'
        with self.connect() as db:
            cards=[self._decode(x) for x in db.execute("""SELECT * FROM strategy_cards
                WHERE status='active' AND primary_strategy=? AND origin<>?""",(primary, VIDEO_STRATEGY_ORIGIN))]
        def score(card):
            return (5 if card['primary_strategy']==primary else 0)+2*len(categories&set(card['applicable_categories']))+len(tags&set(card['applicable_audiences']+card['applicable_needs']))
        return sorted(cards,key=lambda x:(score(x),x['support_count']),reverse=True)[:limit]

    def link(self,strategy_id,document_id,analysis_id,*,confidence=None,reason=None,linked_by='match'):
        with self.connect() as db:
            if not db.execute("""SELECT 1 FROM strategy_cards
                WHERE strategy_id=? AND status!='archived' AND origin<>?""",
                (strategy_id, VIDEO_STRATEGY_ORIGIN)).fetchone():
                raise LookupError('可关联的策略卡不存在。')
            db.execute('''INSERT INTO strategy_sources
                (strategy_id,document_id,analysis_id,linked_by,confidence,reason,created_at)
                VALUES (?,?,?,?,?,?,?) ON CONFLICT(strategy_id,document_id) DO UPDATE SET
                analysis_id=excluded.analysis_id,linked_by=excluded.linked_by,
                confidence=excluded.confidence,reason=excluded.reason''',
                (strategy_id,document_id,analysis_id,linked_by,confidence,reason,utc_now()))
            count=db.execute('SELECT COUNT(*) FROM strategy_sources WHERE strategy_id=?',(strategy_id,)).fetchone()[0]
            db.execute('UPDATE strategy_cards SET support_count=?,updated_at=? WHERE strategy_id=?',(count,utc_now(),strategy_id))
            self._log(db,'source_linked',strategy_id,document_id,{'confidence':confidence,'reason':reason})

    def add_candidate(self, analysis, reason='没有匹配到已有策略'):
        result=analysis['result']; primary=result.get('copywriting',{}).get('primary_strategy') or '未分类'
        signature=digest({'primary':primary,'technique':result.get('copywriting',{}).get('reusable_technique','')})
        now=utc_now(); candidate_id=uuid.uuid4().hex
        with self.connect() as db:
            db.execute('''INSERT INTO strategy_candidates
                (candidate_id,document_id,analysis_id,primary_strategy,signature,status,reason,created_at,updated_at)
                VALUES (?,?,?,?,?,'pending',?,?,?) ON CONFLICT(document_id) DO UPDATE SET
                analysis_id=excluded.analysis_id,primary_strategy=excluded.primary_strategy,
                signature=excluded.signature,status='pending',reason=excluded.reason,updated_at=excluded.updated_at''',
                (candidate_id,analysis['document_id'],analysis['analysis_id'],primary,signature,reason,now,now))
            row=db.execute('SELECT * FROM strategy_candidates WHERE document_id=?',(analysis['document_id'],)).fetchone()
            self._log(db,'candidate_added',None,analysis['document_id'],{'primary_strategy':primary})
        return dict(row)

    def candidate_pool(self, primary_strategy, minimum=2):
        with self.connect() as db:
            rows=[dict(x) for x in db.execute('''SELECT * FROM strategy_candidates
                WHERE status='pending' AND primary_strategy=? ORDER BY created_at''',(primary_strategy,))]
        return rows if len(rows)>=minimum else []

    def promote_candidates(self, document_ids):
        if not document_ids:return
        with self.connect() as db:
            db.execute('''UPDATE strategy_candidates SET status='promoted',updated_at=? WHERE document_id IN ('''+','.join('?' for _ in document_ids)+')',(utc_now(),*document_ids))

    def unlink_document(self, document_id, *, keep_document=False):
        now=utc_now()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if keep_document and db.execute(
                "SELECT 1 FROM analysis_tasks WHERE document_id=? AND status IN ('queued','running')", (document_id,)
            ).fetchone():
                raise ValueError('这篇文案正在分析，分析结束后即可删除知识卡。')
            affected = db.execute('''SELECT c.strategy_id,c.origin FROM strategy_sources s
                JOIN strategy_cards c ON c.strategy_id=s.strategy_id WHERE s.document_id=?''',
                (document_id,)).fetchall()
            db.execute('DELETE FROM strategy_template_sources WHERE document_id=?',(document_id,))
            db.execute('DELETE FROM strategy_sources WHERE document_id=?',(document_id,))
            if keep_document:
                db.execute('DELETE FROM strategy_candidates WHERE document_id=?', (document_id,))
                db.execute("""UPDATE analysis_tasks SET analysis_id=NULL,stage='知识卡已删除'
                    WHERE document_id=? AND analysis_id IS NOT NULL""", (document_id,))
                db.execute('DELETE FROM document_analyses WHERE document_id=?', (document_id,))
            else:
                db.execute("UPDATE strategy_candidates SET status='removed',updated_at=? WHERE document_id=?",(now,document_id))
                db.execute('UPDATE analysis_documents SET deleted_at=? WHERE document_id=?',(now,document_id))
            states={}
            for strategy_id, origin in affected:
                count=db.execute('SELECT COUNT(*) FROM strategy_sources WHERE strategy_id=?',(strategy_id,)).fetchone()[0]
                if origin == VIDEO_STRATEGY_ORIGIN:
                    db.execute("""UPDATE strategy_cards SET support_count=?,status='archived',updated_at=?
                        WHERE strategy_id=?""", (count, now, strategy_id))
                    continue
                status='archived' if count==0 else 'review' if count<2 else None
                if status:
                    db.execute('UPDATE strategy_cards SET support_count=?,status=?,updated_at=? WHERE strategy_id=?',(count,status,now,strategy_id))
                else:
                    db.execute('UPDATE strategy_cards SET support_count=?,updated_at=? WHERE strategy_id=?',(count,now,strategy_id))
                states[strategy_id]={'support_count':count,'status':status}
            self._log(db,'analysis_removed' if keep_document else 'document_removed',None,document_id,{'affected':states})
        return states

    def create_task(self,task_type,*,batch_hash=None,strategy_id=None,analysis_id=None,input_data=None,force=False):
        template = self.template_snapshot() if hasattr(self, 'template_snapshot') else {
            'template_id': 'default', 'template_version': 1}
        if batch_hash and hasattr(self, 'template_snapshot'):
            batch_hash = digest([batch_hash, template])
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if batch_hash:
                row=db.execute('''SELECT * FROM strategy_tasks WHERE task_type=? AND batch_hash=?
                    AND status IN ('queued','running') ORDER BY created_at DESC LIMIT 1''',(task_type,batch_hash)).fetchone()
                if row:return {'queued':False,'reason':'existing','task':dict(row)}
            if not force and batch_hash:
                row=db.execute('''SELECT * FROM strategy_tasks WHERE task_type=? AND batch_hash=?
                    AND status='done' ORDER BY created_at DESC LIMIT 1''',(task_type,batch_hash)).fetchone()
                if row:return {'queued':False,'reason':'existing','task':dict(row)}
            task_id=uuid.uuid4().hex
            db.execute('''INSERT INTO strategy_tasks
                (task_id,task_type,status,stage,batch_hash,strategy_id,analysis_id,input_json,created_at)
                VALUES (?,?,'queued','等待处理',?,?,?,?,?)''',
                (task_id,task_type,batch_hash,strategy_id,analysis_id,
                 json.dumps(input_data or {},ensure_ascii=False,separators=(',',':')),utc_now()))
            db.execute('UPDATE strategy_tasks SET template_id=?,template_version=? WHERE task_id=?',
                       (template['template_id'],template['template_version'],task_id))
        return {'queued':True,'task_id':task_id}

    def task(self,task_id):
        with self.connect() as db: row=db.execute('SELECT * FROM strategy_tasks WHERE task_id=?',(task_id,)).fetchone()
        return dict(row) if row else None

    def set_task(self,task_id,status,stage,*,error=None,result=None,raw_response=None,prompt_hash=None,config_hash=None):
        if status not in ('queued','running','done','failed','interrupted'):raise ValueError('任务状态不正确。')
        now=utc_now()
        with self.connect() as db:
            db.execute('''UPDATE strategy_tasks SET status=?,stage=?,error=?,result_json=?,raw_response=?,
                prompt_hash=COALESCE(?,prompt_hash),config_hash=COALESCE(?,config_hash),
                started_at=CASE WHEN ?='running' THEN COALESCE(started_at,?) ELSE started_at END,
                finished_at=CASE WHEN ? IN ('done','failed','interrupted') THEN ? ELSE finished_at END
                WHERE task_id=?''',(status,stage,str(error)[:800] if error else None,
                json.dumps(result,ensure_ascii=False,separators=(',',':')) if result is not None else None,
                raw_response,prompt_hash,config_hash,status,now,status,now,task_id))

    def list_tasks(self,page=1,page_size=10,status=''):
        page,page_size=int(page),int(page_size)
        if page<1 or page_size not in (10,20,50):raise ValueError('分页参数不正确。')
        if status and status not in ('queued','running','done','failed','interrupted','cancelled'):
            raise ValueError('任务状态不正确。')
        where = ' WHERE task_type<>?' + (' AND status=?' if status else '')
        args = [VIDEO_STRATEGY_ORIGIN, status] if status else [VIDEO_STRATEGY_ORIGIN]
        with self.connect() as db:
            total=db.execute('SELECT COUNT(*) FROM strategy_tasks'+where,args).fetchone()[0]
            rows=[dict(x) for x in db.execute('''SELECT task_id,task_type,status,stage,strategy_id,
                analysis_id,error,created_at,started_at,finished_at FROM strategy_tasks'''+where+
                ' ORDER BY created_at DESC LIMIT ? OFFSET ?',(*args,page_size,(page-1)*page_size))]
        return {'items':rows,'total':total,'page':page,'page_size':page_size,'total_pages':max(1,(total+page_size-1)//page_size)}

    def recover_interrupted(self):
        with self.connect() as db:
            db.execute("UPDATE strategy_tasks SET status='interrupted',stage='服务中断，未自动重试',finished_at=? WHERE status IN ('queued','running')",(utc_now(),))

    def clear_library(self):
        """Clear only derived strategy data; preserve analysis documents and their results."""
        with self.connect() as db:
            for table in ('strategy_template_sources','strategy_templates','strategy_sources',
                          'strategy_card_versions','strategy_candidates','strategy_cards',
                          'strategy_tasks','strategy_operation_logs'):
                db.execute(f'DELETE FROM {table}')
            self._log(db,'library_cleared',None,None,{'reason':'user requested full strategy regeneration'})

    def log_operation(self,action,*,strategy_id=None,document_id=None,detail=None):
        with self.connect() as db:
            self._log(db,action,strategy_id,document_id,detail or {})

    @staticmethod
    def _log(db,action,strategy_id,document_id,detail):
        db.execute('''INSERT INTO strategy_operation_logs
            (log_id,action,strategy_id,document_id,detail_json,created_at) VALUES (?,?,?,?,?,?)''',
            (uuid.uuid4().hex,action,strategy_id,document_id,
             json.dumps(detail,ensure_ascii=False,separators=(',',':')),utc_now()))
