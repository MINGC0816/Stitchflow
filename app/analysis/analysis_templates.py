"""[DEPRECATED / 已废弃] 多模板管理，保留代码、版本及隔离存储供未来复用。

后续业务收敛为一个分析模板。当前账号到分析库的路由、知识汇总和历史记录
仍依赖本注册表；本次仅标注废弃，不删除模板或迁移数据库。
单一分析模板的字段提取能力仍需保留。
"""
from app.paths import PROMPTS_DIR
from contextlib import contextmanager
import json
from pathlib import Path
import re
import sqlite3
import threading
from types import SimpleNamespace
import uuid

from app.analysis.analysis_store import AnalysisStore, stable_hash, utc_now
from app.analysis.analysis_service import AnalysisService
from app.creation.creative_api import CreativeAPI
from app.creation.creative_runs import CreativeRuns
from app.legacy.creative_service import CreativeService
from app.creation.creative_store import CreativeStore
from app.legacy.strategy_service import StrategyService
from app.legacy.strategy_store import StrategyStore
from app.legacy.video_strategy_service import VideoStrategyService

DEFAULT_TEMPLATE = 'default'


class AnalysisTemplates:
    def __init__(self, filename, default, llm, analysis_executor, strategy_executor):
        self.filename = Path(filename)
        self.llm = llm
        self.analysis_executor = analysis_executor
        self.strategy_executor = strategy_executor
        self.lock = threading.RLock()
        self.contexts = {DEFAULT_TEMPLATE: default}
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS analysis_templates (
                    template_id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS analysis_template_versions (
                    template_id TEXT NOT NULL REFERENCES analysis_templates(template_id),
                    version INTEGER NOT NULL, revision TEXT NOT NULL,
                    config_json TEXT NOT NULL, created_at TEXT NOT NULL,
                    PRIMARY KEY(template_id, version), UNIQUE(template_id,revision)
                );
            """)
            db.execute("""INSERT OR IGNORE INTO analysis_templates
                (template_id,name,created_at,updated_at) VALUES ('default','商品讲解',?,?)""", (utc_now(), utc_now()))
            if 'current_version' not in {row[1] for row in db.execute('PRAGMA table_info(analysis_templates)')}:
                db.execute('ALTER TABLE analysis_templates ADD COLUMN current_version INTEGER NOT NULL DEFAULT 1')
            if 'analysis_mode' not in {row[1] for row in db.execute('PRAGMA table_info(analysis_templates)')}:
                db.execute("ALTER TABLE analysis_templates ADD COLUMN analysis_mode TEXT NOT NULL DEFAULT 'product'")
        self._bind(default, self.get(DEFAULT_TEMPLATE))
        self.snapshot(DEFAULT_TEMPLATE)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.filename, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def get(self, template_id):
        if not isinstance(template_id, str) or not re.fullmatch(r'default|[a-f0-9]{32}', template_id):
            raise ValueError('文案分析模板标识无效。')
        with self.connect() as db:
            row = db.execute('SELECT * FROM analysis_templates WHERE template_id=?', (template_id,)).fetchone()
        if not row:
            raise LookupError('文案分析模板不存在。')
        return dict(row)

    def list(self):
        with self.connect() as db:
            rows = [dict(row) for row in db.execute("""SELECT t.*,
                t.current_version version,
                (SELECT COUNT(*) FROM benchmark_accounts a
                  WHERE a.analysis_template_id=t.template_id AND a.deleted_at IS NULL) account_count
                FROM analysis_templates t ORDER BY t.created_at,t.template_id""")]
        if getattr(self,'single_template_id',None):
            rows=[row for row in rows if row['template_id']==self.single_template_id]
        return {'items': rows}

    def enable_single_template(self):
        """Keep legacy stores intact; route all current work to one fixed schema."""
        from app.analysis.audience_schema import TEMPLATE_ID
        with self.connect() as db:
            db.execute('''INSERT OR IGNORE INTO analysis_templates
                (template_id,name,created_at,updated_at,analysis_mode) VALUES (?,?,?,?,?)''',
                (TEMPLATE_ID,'人群文案分析',utc_now(),utc_now(),'audience'))
            db.execute('UPDATE benchmark_accounts SET analysis_template_id=?',(TEMPLATE_ID,))
        folder=self.filename.parent/'analysis_templates'
        folder.mkdir(parents=True,exist_ok=True)
        self.single_template_id=TEMPLATE_ID
        context=self._build(folder/(TEMPLATE_ID+'.db'),'audience')
        self.contexts[TEMPLATE_ID]=context
        self._bind(context,self.get(TEMPLATE_ID))
        self.snapshot(TEMPLATE_ID)
        return context

    def _bind(self, context, template):
        context.template_id = template['template_id']
        context.analysis_store.analysis_mode = template.get('analysis_mode','product')
        context.analysis_store.template_id = context.template_id
        context.analysis_store.source_filename = self.filename
        context.analysis_store.template_snapshot = lambda prompt=None: self.snapshot(context.template_id, prompt=prompt)
        context.analysis_store.template_name = lambda: self.get(context.template_id)['name']
        if context.strategy_store is not None:
            context.strategy_store.template_snapshot = lambda: self.snapshot(context.template_id)
        if context.creative is not None:
            context.creative.template_snapshot = lambda: self.snapshot(context.template_id)
            context.creative.options_metadata = lambda: self.metadata(context.template_id)
        if hasattr(self,'shared_workbench'):context.analysis.set_strategy_service(None)

    def context(self, template_id=DEFAULT_TEMPLATE):
        if getattr(self,'single_template_id',None):
            template_id=self.single_template_id
        template = self.get(template_id)
        with self.lock:
            if template_id in self.contexts:
                return self.contexts[template_id]
            folder = self.filename.parent / 'analysis_templates'
            folder.mkdir(parents=True, exist_ok=True)
            filename = folder / (template_id + '.db')
            if not filename.is_file():
                raise RuntimeError('模板数据尚未初始化完成。')
            context = self._build(filename,template['analysis_mode'])
            self._bind(context, template)
            self.contexts[template_id] = context
            self.snapshot(template_id)
            return context

    def _build(self, filename, analysis_mode='product',initial_fields=None):
        analysis_store = AnalysisStore(filename)
        analysis_store.analysis_mode = analysis_mode
        if initial_fields is not None:analysis_store.initial_fields=initial_fields
        from app.analysis.analysis_service import ANALYSIS_PROMPT
        from app.legacy.store_narrative import PROMPT
        prompt = (PROMPTS_DIR/'audience_analysis_v1.md' if analysis_mode=='audience' else
                  PROMPTS_DIR/'structured_analysis_v1.md' if analysis_mode=='structured' else PROMPT if analysis_mode=='store_narrative' else ANALYSIS_PROMPT)
        analysis = AnalysisService(analysis_store,self.llm,prompt,executor=self.analysis_executor)
        if analysis_mode=='audience':
            return SimpleNamespace(analysis_store=analysis_store,analysis=analysis,
                relations=analysis_store.relations,strategy_store=None,strategies=None,
                video_strategies=None,creative_store=None,creative=None,creative_runs=None,creative_api=None)
        strategy_store = StrategyStore(filename)
        strategies = StrategyService(strategy_store, self.llm, PROMPTS_DIR,
                                     executor=self.strategy_executor)
        analysis.set_strategy_service(strategies)
        creative_store = CreativeStore(filename)
        from app.legacy.store_narrative_creative import StoreNarrativeCreativeService
        creative_class = StoreNarrativeCreativeService if analysis_mode=='store_narrative' else CreativeService
        creative = creative_class(creative_store, strategy_store, self.llm, PROMPTS_DIR,
                                fields=analysis_store.managed_fields,
                                field_history=analysis_store.managed_field_history)
        runs = CreativeRuns(creative_store, creative, self.llm)
        creative.llm = runs
        return SimpleNamespace(analysis_store=analysis_store, analysis=analysis,
            relations=analysis_store.relations, strategy_store=strategy_store, strategies=strategies,
            video_strategies=VideoStrategyService(analysis_store, strategy_store, self.llm,
                                                 executor=self.strategy_executor),
            creative_store=creative_store, creative=creative, creative_runs=runs,
            creative_api=CreativeAPI(creative_store, creative, runs))

    def create(self, payload):
        if getattr(self,'single_template_id',None):raise ValueError('当前使用统一分析模板，已停用多模板管理。')
        name = payload.get('name')
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60:
            raise ValueError('模板名称须填写 1～60 字。')
        source_id = payload.get('source_template_id')
        analysis_mode = payload.get('analysis_mode','product')
        if source_id:
            analysis_mode = self.get(source_id)['analysis_mode']
        if analysis_mode not in ('product','store_narrative','structured'):
            raise ValueError('分析结构不支持。')
        with self.lock:
            with self.connect() as db:
                if db.execute('SELECT 1 FROM analysis_templates WHERE name=?', (name.strip(),)).fetchone():
                    raise ValueError('模板名称已存在。')
            identifier = uuid.uuid4().hex
            folder = self.filename.parent / 'analysis_templates'
            folder.mkdir(parents=True, exist_ok=True)
            initial_fields=payload.get('groups') if not source_id and analysis_mode=='structured' else None
            if not source_id and analysis_mode=='structured' and initial_fields is None:
                from app.legacy.store_narrative import default_fields as story_fields
                initial_fields=[{'key':'content','name':'内容与表达','dimensions':[
                    {'id':'content_type','name':'内容类型','type':'single','values':[name.strip()],'subcategories':[],'semantic_key':'content_type','business_role':'direction','uses':['analysis','recall','creation']},
                    {'id':'content_topic','name':'核心主题','type':'multi','values':[],'subcategories':[],'business_role':'direction','uses':['analysis','recall','creation']},
                    {'id':'style','name':'语言风格','type':'single','values':['真实纪实','亲切口语','高级克制'],'subcategories':[],'business_role':'format','uses':['analysis','recall','creation']} ]},story_fields()[-1]]
            if initial_fields is not None:
                from app.analysis.analysis_fields import validate_fields
                # Validate supplied IDs against their own initial definition;
                # later edits use the normal optimistic revision checks.
                if not isinstance(initial_fields,list) or not initial_fields:raise ValueError('至少配置一个字段分类')
                initial_fields=validate_fields(initial_fields,initial_fields)
            context = self._build(folder / (identifier + '.db'),analysis_mode,initial_fields)
            if source_id:
                self._copy_config(self.context(source_id), context)
            elif analysis_mode in ('store_narrative','structured'):
                from app.legacy.store_narrative import seed
                seed(context.analysis_store,self.context(DEFAULT_TEMPLATE).analysis_store)
            template = {'template_id': identifier, 'name': name.strip(), 'analysis_mode':analysis_mode}
            with self.connect() as db:
                db.execute('INSERT INTO analysis_templates (template_id,name,created_at,updated_at,analysis_mode) VALUES (?,?,?,?,?)',
                           (identifier, name.strip(), utc_now(), utc_now(),analysis_mode))
            self._bind(context, template)
            self.contexts[identifier] = context
            self.snapshot(identifier)
            return self.metadata(identifier)

    @staticmethod
    def _copy_config(source, target):
        # Copy only configuration. Knowledge cards, strategy cards and sessions
        # are owned by their original template and never copied implicitly.
        with source.analysis_store.connect() as src, target.analysis_store.connect() as dest:
            src.execute('BEGIN')
            for table in ('analysis_prompt_versions', 'analysis_relation_types', 'analysis_content_functions'):
                rows = src.execute('SELECT * FROM ' + table).fetchall()
                columns = [row[1] for row in src.execute('PRAGMA table_info(' + table + ')')]
                dest.execute('DELETE FROM ' + table)
                marks = ','.join('?' for _ in columns)
                dest.executemany('INSERT INTO ' + table + ' VALUES (' + marks + ')', [tuple(row) for row in rows])
        target.analysis.store.configure_fields(target.analysis.prompt_file, initialize=True)

    def rename(self, template_id, payload):
        self.get(template_id)
        name = payload.get('name')
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60:
            raise ValueError('模板名称须填写 1～60 字。')
        try:
            with self.connect() as db:
                db.execute('UPDATE analysis_templates SET name=?,updated_at=? WHERE template_id=?',
                           (name.strip(), utc_now(), template_id))
        except sqlite3.IntegrityError:
            raise ValueError('模板名称已存在。') from None
        return self.metadata(template_id)

    def snapshot(self, template_id, *, prompt=None):
        context = self.contexts.get(template_id) or self.context(template_id)
        current = prompt is None
        if prompt is None:
            prompt = context.analysis_store.current_task_prompt()
        config = {key: prompt.get(key) for key in (
            'version', 'prompt_text', 'fields', 'relation_types', 'content_functions')}
        config['relation_types'] = prompt.get('configured_relation_types', config['relation_types'])
        if prompt.get('analysis_mode') in ('store_narrative','structured','audience'):
            config['analysis_mode'] = prompt['analysis_mode']
        revision = stable_hash(config)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            existing = db.execute("""SELECT version FROM analysis_template_versions
                WHERE template_id=? AND revision=?""", (template_id, revision)).fetchone()
            if existing:
                version = existing['version']
            else:
                version = db.execute("""SELECT COALESCE(MAX(version),0)+1 FROM analysis_template_versions
                    WHERE template_id=?""", (template_id,)).fetchone()[0]
                db.execute('INSERT INTO analysis_template_versions VALUES (?,?,?,?,?)',
                           (template_id, version, revision, json.dumps(config, ensure_ascii=False), utc_now()))
            if current:
                db.execute('UPDATE analysis_templates SET current_version=? WHERE template_id=?', (version, template_id))
        return {'template_id': template_id, 'template_version': version, 'template_revision': revision}

    def metadata(self, template_id):
        return {**self.get(template_id), **self.snapshot(template_id)}

    def history(self, template_id):
        self.get(template_id)
        with self.connect() as db:
            return {'items': [dict(row) for row in db.execute("""SELECT version,revision,created_at
                FROM analysis_template_versions WHERE template_id=? ORDER BY version DESC""", (template_id,))]}

    def version(self, template_id, number):
        self.get(template_id)
        with self.connect() as db:
            row = db.execute('SELECT * FROM analysis_template_versions WHERE template_id=? AND version=?',
                             (template_id, number)).fetchone()
        if row is None:
            raise LookupError('模板配置版本不存在。')
        item = dict(row)
        item['config'] = json.loads(item.pop('config_json'))
        return item

    def for_video(self, video_id):
        if getattr(self,'single_template_id',None):return self.context(self.single_template_id)
        with self.connect() as db:
            row = db.execute("""SELECT a.analysis_template_id FROM videos v
                LEFT JOIN video_annotations n ON n.video_id=v.video_id
                LEFT JOIN benchmark_accounts a ON a.deleted_at IS NULL AND
                    (a.account_id=n.account_id OR (n.account_id IS NULL AND
                     a.sec_uid=v.author_sec_uid AND a.platform=v.platform))
                WHERE v.video_id=?""", (video_id,)).fetchone()
        return self.context((row[0] if row else None) or DEFAULT_TEMPLATE)

    def queue_transcript(self, video_id, *, submit=True):
        return self.for_video(video_id).analysis.queue_transcript(video_id, submit=submit)

    def video_statuses(self, video_ids):
        groups = {}
        result = {}
        for video_id in video_ids:
            context = self.for_video(video_id)
            groups.setdefault(context.template_id, []).append(video_id)
        for template_id, ids in groups.items():
            statuses = self.context(template_id).analysis_store.status_map(ids)
            for video_id in ids:
                status = statuses.get(video_id, {'analysis_status': 'pending', 'analysis_id': None,
                                                'analysis_error': None, 'document_id': None})
                result[video_id] = {**status, 'analysis_template_id': template_id}
        return result

    def recover(self):
        for row in self.list()['items']:
            context = self.context(row['template_id'])
            context.analysis_store.recover_interrupted()
            if context.strategy_store is not None:context.strategy_store.recover_interrupted()
