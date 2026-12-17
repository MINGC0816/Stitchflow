"""Durable creative tasks with idempotent submission and transactional results."""

import json
import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext

from app.legacy.content_references import story_style_sample
from app.creation.creative_contract import validate_request
from app.legacy.creative_service import estimate_speech
from app.creation.creative_store import CreativeConflict, encode, text_value, utc_now
from app.shared.llm_settings import StructuredOutputUnsupported


LOG = logging.getLogger(__name__)
ACTIVE = ('queued', 'running')
TERMINAL = ('done', 'failed', 'interrupted')
STEPS = {'learning':2,'learning_merge':2,'parse': 1, 'preflight': 1, 'retrieval': 2, 'plan': 3, 'generate': 4, 'quality': 5, 'revise': 1,
         'generation_retry':4,'generation_exhausted':5,'edit_scope':1,'revision_quality':1,'revision_retry':1,'revision_exhausted':1,
         'repair':4,'draft_locked':5,'batch_quality':5,'generation_partial':5,'plan_logic':3,'plan_logic_retry':3,'plan_logic_exhausted':3,'plan_transport_retry':3}


class CreativeRuns:
    def __init__(self, store, service, llm, *, max_workers=4):
        self.store, self.service, self.llm = store, service, llm
        self.changed = threading.Condition()
        self.local = threading.local()
        self.executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="creative-session")
        with store.connect(write=True) as db:
            db.execute("""UPDATE creative_v2_tasks SET status='interrupted',
                error='服务中断，请重新提交',finished_at=? WHERE status IN ('queued','running')""",
                (utc_now(),))

    @staticmethod
    def _event(db, task_id, stage, status, payload):
        db.execute('''INSERT INTO creative_v2_task_events(task_id,stage,status,payload_json,created_at)
            VALUES (?,?,?,?,?)''', (task_id, stage, status, encode(payload), utc_now()))

    def _notify(self):
        with self.changed:
            self.changed.notify_all()

    def emit(self, task_id, stage, status, payload=None):
        with self.store.connect(write=True) as db:
            self._event(db, task_id, stage, status, payload or {})
        self._notify()

    @staticmethod
    def _task_body(body):
        if not isinstance(body, dict) or set(body) - {'kind', 'config_revision', 'draft_id',
                                                      'version_id', 'instruction', 'request_key'}:
            raise ValueError('创作任务参数不正确。')
        kind = body.get('kind')
        if kind not in ('generate', 'continue', 'revise'):
            raise ValueError('创作任务类型不正确。')
        if type(body.get('config_revision')) is not int:
            raise ValueError('缺少创作配置版本。')
        instruction = body.get('instruction', '')
        if kind == 'revise' or instruction:
            instruction = text_value(instruction, '修改要求', 2000)
        if not isinstance(instruction, str):
            raise ValueError('修改要求必须为文本。')
        clean = {'kind': kind, 'config_revision': body['config_revision'], 'instruction': instruction}
        if kind in ('continue', 'revise'):
            for key in ('draft_id', 'version_id'):
                clean[key] = text_value(body.get(key), '目标文案', 80)
        return clean

    def create(self, session_id, key, body):
        if not isinstance(key, str) or not 8 <= len(key) <= 100:
            raise ValueError('请求标识不正确。')
        body = self._task_body(body)
        template = self.service.template_snapshot() if hasattr(self.service, 'template_snapshot') else None
        catalog_snapshot=self.service.active_catalog() if hasattr(self.service,'use_catalog') else None
        kind = body['kind']
        task_id = uuid.uuid4().hex
        with self.store.connect(write=True) as db:
            self.store._session(db, session_id, writable=True)
            existing = db.execute('SELECT * FROM creative_v2_tasks WHERE session_id=? AND request_key=?',
                                  (session_id, key)).fetchone()
            if existing:
                if existing['body_json'] != encode(body):
                    raise CreativeConflict('同一请求标识已用于其他创作操作。')
                return self.store._task_view(existing)
            self.store._require_idle(db, session_id)
            config = self.store._config(db, session_id)
            if config['revision'] != body['config_revision']:
                raise CreativeConflict('创作配置已更新，请加载后重新提交。')
            brief = (self.service.validate_config(config['values'],catalog=catalog_snapshot) if catalog_snapshot else
                     self.service.validate_config(config['values']) if hasattr(self.service,'validate_config')
                     else validate_request(config['values'], self.service.active_catalog()))
            snapshot = {'brief': brief}
            if catalog_snapshot:snapshot['catalog']=catalog_snapshot
            if template:
                snapshot['template'] = template
            if kind in ('continue', 'revise'):
                draft = self.store._draft(db, session_id, body['draft_id'])
                version = self.store._expect_current(db, draft['draft_id'], body['version_id'])
                keys = ('draft_id', 'name', 'creative_angle', 'strategy_id', 'strategy_name')
                snapshot['target'] = {key: draft[key] for key in keys}
                snapshot['target'].update(version_id=version['version_id'], content=version['content'])
                if draft['plan'].get('reference_sources'):
                    snapshot['target']['reference_sources']=draft['plan']['reference_sources']
                if draft['plan'].get('style_reference'):
                    snapshot['target']['style_reference']=draft['plan']['style_reference']
                if kind == 'revise':
                    plan = draft['plan']
                    normalized = plan.get('normalized', {})
                    if 'corpus_learning' in normalized:
                        snapshot['target']['corpus_learning']=normalized['corpus_learning']
                    if resolved_type := normalized.get('resolved_content_type'):
                        snapshot['target']['resolved_content_type'] = resolved_type
                    style_reference = plan.get('style_reference')
                    if not style_reference and plan.get('writing_references'):
                        source_id = plan['writing_references'][0]['source_id']
                        case = next((row for row in plan.get('retrieval', {}).get('cases', [])
                                     if row['source_id'] == source_id), None)
                        if case:
                            style_reference = story_style_sample(case)
                    if style_reference:
                        snapshot['target']['style_reference'] = style_reference
                    if getattr(self.service,'scoped_revisions',False):
                        from app.creation.revision_control import revision_context
                        editing=revision_context(db,session_id,draft,version)
                        snapshot['target']['editing_context']=editing
                        if editing.get('base_brief'):
                            snapshot['brief']=self.service.validate_config(editing['base_brief'],catalog=catalog_snapshot)
                        snapshot['messages']=editing['recent_rounds']
                    else:
                        rows = db.execute('''SELECT role,content FROM creative_v2_messages
                            WHERE session_id=? AND draft_id=? AND role IN ('user','assistant')
                            ORDER BY created_at DESC LIMIT 8''', (session_id, draft['draft_id'])).fetchall()
                        snapshot['messages'] = [dict(row) for row in reversed(rows)]
            db.execute('''INSERT INTO creative_v2_tasks(task_id,session_id,request_key,kind,status,
                body_json,snapshot_json,created_at) VALUES (?,?,?,?,'queued',?,?,?)''',
                (task_id, session_id, key, kind, encode(body), encode(snapshot), utc_now()))
            self._event(db, task_id, 'workflow', 'queued', {})
            if kind == 'revise':
                self.store.add_message(db, session_id, body['draft_id'], body['version_id'], 'user',
                                       'instruction', body['instruction'], task_id)
            self.store._update_session(db, session_id, {})
        try:
            self.executor.submit(self._run, task_id)
        except RuntimeError:
            self._finish_failed(task_id, '创作执行器已关闭，请重试。')
        return self.get(session_id, task_id)

    def retry(self, session_id, task_id, key):
        with self.store.connect() as db:
            row = self._get(db, session_id, task_id)
            if row['status'] not in ('failed', 'interrupted'):
                raise CreativeConflict('只有失败或中断的任务可以重试。')
            data = json.loads(row['body_json'])
            data['config_revision'] = self.store._config(db, session_id)['revision']
        return self.create(session_id, key, data)

    def _run(self, task_id):
        self.local.task_id = task_id
        try:
            with self.store.connect(write=True) as db:
                row = db.execute("SELECT * FROM creative_v2_tasks WHERE task_id=? AND status='queued'",
                                 (task_id,)).fetchone()
                if not row:
                    return
                task = dict(row)
                db.execute("UPDATE creative_v2_tasks SET status='running' WHERE task_id=?", (task_id,))
                self._event(db, task_id, 'workflow', 'running', {})
            self._notify()
            snapshot = json.loads(task['snapshot_json'])
            body = json.loads(task['body_json'])
            kind = task['kind']
            brief = snapshot['brief']
            with self.service.use_catalog(snapshot.get('catalog')) if hasattr(self.service,'use_catalog') else nullcontext():
                if kind == 'revise':
                    target = snapshot['target']
                    content = self.service.revise(brief, target, body['instruction'], snapshot['messages'])
                else:
                    target = snapshot.get('target')
                    outputs = self.service.generate(brief, count=1 if target else 3,
                        reference=target, instruction=body['instruction'])
            self.emit(task_id, 'save', 'running')
            with self.store.connect(write=True) as db:
                if kind == 'revise':
                    result = self.store.save_ai_revision(db, task, target, body['instruction'], content, estimate_speech)
                else:
                    result = self.store.save_batch(db, task, outputs, target['version_id'] if target else None)
                self._event(db, task_id, 'workflow', 'done', result)
                db.execute("""UPDATE creative_v2_tasks SET status='done',result_json=?,finished_at=?
                    WHERE task_id=?""", (encode(result), utc_now(), task_id))
        except Exception as error:
            if not isinstance(error, (ValueError, LookupError, RuntimeError)):
                LOG.exception('Creative task %s could not be saved', task_id)
                message = '创作任务保存失败，请重试。'
            else:
                message = (str(error).splitlines() or ['任务失败，请重试。'])[0][:600]
            self._finish_failed(task_id, message)
        finally:
            self.local.task_id = None
            self._notify()

    def _finish_failed(self, task_id, message):
        try:
            with self.store.connect(write=True) as db:
                changed = db.execute("""UPDATE creative_v2_tasks SET status='failed',error=?,finished_at=?
                    WHERE task_id=? AND status IN ('queued','running')""",
                    (message, utc_now(), task_id)).rowcount
                if changed:
                    self._event(db, task_id, 'workflow', 'failed', {'error': message})
        except Exception:
            LOG.exception('Creative task %s failure could not be saved', task_id)
        finally:
            self._notify()

    def creative_chat(self, prompt, messages, token_limit):
        stage = next((key for key, value in self.service.prompts.items() if prompt.startswith(value)), 'model')
        task_id = getattr(self.local, 'task_id', None)
        progress = {'step': STEPS.get(stage, 0)}
        started=time.perf_counter()
        if task_id:
            self.emit(task_id, stage, 'running', progress)
        try:
            if getattr(self.service,'structured_json',False):
                try:
                    result=self.llm.chat(messages,token_limit=token_limit,stream=True,response_format={'type':'json_object'})
                except StructuredOutputUnsupported:
                    result=self.llm.chat(messages,token_limit=token_limit,stream=True)
            else:
                result = self.llm.chat(messages, token_limit=token_limit, stream=True)
        except Exception as error:
            if task_id:
                self.emit(task_id, stage, 'failed', {'error': str(error).splitlines()[0][:600],
                    'duration_ms':round((time.perf_counter()-started)*1000),'model_call':True})
            raise
        if task_id:
            self.emit(task_id, stage, 'done', {**progress,'duration_ms':round((time.perf_counter()-started)*1000),'model_call':True})
        return result

    def previous_story_plans(self):
        task_id = getattr(self.local, 'task_id', None)
        if not task_id:
            return []
        with self.store.connect() as db:
            rows = db.execute('''SELECT d.name,d.creative_angle,d.plan_json
                FROM creative_v2_drafts d JOIN creative_v2_batches b USING(batch_id)
                WHERE b.session_id=(SELECT session_id FROM creative_v2_tasks WHERE task_id=?)
                AND b.reference_version_id IS NULL
                ORDER BY b.number DESC,d.number LIMIT 6''', (task_id,)).fetchall()
        plans = []
        for row in rows:
            plan = json.loads(row['plan_json'])
            recorded_type = plan.get('normalized', {}).get('request', {}).get('content_type')
            if recorded_type == '顾客故事' or plan.get('writing_references'):
                plans.append({'name':row['name'],'creative_angle':row['creative_angle']})
        return plans

    def recent_case_usage(self):
        task_id=getattr(self.local,'task_id',None)
        if not task_id:return {}
        with self.store.connect() as db:
            rows=db.execute('''SELECT d.plan_json FROM creative_v2_drafts d
                JOIN creative_v2_batches b USING(batch_id)
                WHERE b.session_id=(SELECT session_id FROM creative_v2_tasks WHERE task_id=?)
                ORDER BY b.number DESC,d.number LIMIT 24''',(task_id,)).fetchall()
        usage={}
        for row in rows:
            plan=json.loads(row['plan_json'])
            sources=plan.get('reference_source_ids') or [plan.get('reference_source_id')]
            for source in set(filter(None,sources)):usage[source]=usage.get(source,0)+1
        return usage

    def note(self, stage, payload):
        task_id = getattr(self.local, 'task_id', None)
        if task_id:
            self.emit(task_id, stage, 'done', {**payload, 'step': STEPS.get(stage, 0)})

    @staticmethod
    def _get(db, session_id, task_id):
        row = db.execute('SELECT * FROM creative_v2_tasks WHERE session_id=? AND task_id=?',
                         (session_id, task_id)).fetchone()
        if not row:
            raise LookupError('创作任务不存在。')
        return row

    def get(self, session_id, task_id):
        with self.store.connect() as db:
            self.store._session(db, session_id)
            return self.store._task_view(self._get(db, session_id, task_id))

    def events(self, session_id, task_id, after=0):
        with self.store.connect() as db:
            self.store._session(db, session_id)
            task = self.store._task_view(self._get(db, session_id, task_id))
            rows = [dict(row) for row in db.execute('''SELECT * FROM creative_v2_task_events
                WHERE task_id=? AND id>? ORDER BY id''', (task_id, after))]
        for row in rows:
            row['payload'] = json.loads(row.pop('payload_json'))
        return task, rows

    def list(self, session_id, page=1, page_size=20):
        page, page_size = self.store.pagination(page, page_size)
        with self.store.connect() as db:
            self.store._session(db, session_id)
            total = db.execute('SELECT COUNT(*) FROM creative_v2_tasks WHERE session_id=?',
                               (session_id,)).fetchone()[0]
            rows = [self.store._task_view(row) for row in db.execute('''SELECT * FROM creative_v2_tasks
                WHERE session_id=? ORDER BY created_at DESC LIMIT ? OFFSET ?''',
                (session_id, page_size, (page - 1) * page_size))]
        return self.store.page(rows, total, page, page_size)

