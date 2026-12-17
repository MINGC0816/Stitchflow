"""Independent, durable corpus learning. Creation never schedules or waits for it.
Only catalog originals are used. One worker, short DB transactions, atomic publication.
"""
from app.paths import PROMPTS_DIR,RESOURCES_DIR
import json
import logging
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.creation.corpus_learning import digest, originals, batches, validate_notes
from app.creation.creative_engine import call_json

LOG = logging.getLogger(__name__)
PREFIX = '/api/manage/creation-knowledge'
ACTIVE = ('queued', 'running')
SUMMARY_CHARS = 6000


def now():
    return datetime.now(timezone.utc).isoformat()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def hashes(rows):
    return {r['source_id']: digest(r['content']) for r in rows}


def supported(notes, old_hashes, current_hashes):
    """Invalidate the entire conclusion if even one supporting original changed."""
    return [n for n in notes if isinstance(n,dict) and isinstance(n.get('evidence'),list) and n['evidence'] and all(
        isinstance(e,dict) and isinstance(e.get('source_id'),str) and e['source_id'] in current_hashes
        and current_hashes[e['source_id']] == old_hashes.get(e['source_id']) for e in n['evidence'])]


def filter_snapshot(snapshot, knowledge):
    if not snapshot or not snapshot.get('insights'):
        return {'status':'no_knowledge','insights':[]}
    current=hashes(originals(knowledge)); old=snapshot.get('source_hashes')
    if old is not None:
        notes=supported(snapshot['insights'],old,current)
    else:
        # Legacy draft snapshots did not store hashes. Require exact current quotes.
        by_id={r['source_id']:r['content'] for r in originals(knowledge)}
        notes=[n for n in snapshot['insights'] if n.get('evidence') and all(e.get('quote') and e['quote'] in by_id.get(e['source_id'],'') for e in n['evidence'])]
    return {**snapshot,'status':'active' if notes else 'no_knowledge','insights':notes}


def read_active(store, knowledge):
    """Read-only and fail open. No LLM, task scheduling, migration or worker lock."""
    try:
        with store.connect() as db:
            row = db.execute('''SELECT v.version_id,v.hashes_json,v.summary_json FROM creation_knowledge_settings s
                JOIN creation_knowledge_versions v ON v.version_id=s.active_version WHERE s.id=1''').fetchone()
        if not row:
            return {'status': 'no_knowledge', 'insights': []}
        current = hashes(originals(knowledge))
        old = json.loads(row['hashes_json'])
        notes = supported(json.loads(row['summary_json']), old, current)
        return {'status': 'active' if notes else 'no_knowledge', 'version': row['version_id'],
                'source_count': len(old), 'source_hashes':{e['source_id']:old[e['source_id']] for n in notes for e in n['evidence']}, 'insights': notes}
    except Exception:
        LOG.exception('创作知识读取失败；继续使用参考原文')
        return {'status': 'unavailable', 'insights': []}


class KnowledgeLearning:
    def __init__(self, store, catalog, llm, *, debounce=300, scan_interval=15):
        self.store, self.catalog, self.llm = store, catalog, llm
        self.debounce, self.scan_interval = debounce, scan_interval
        self.changed = threading.Condition()
        self.sequence = 0
        self.wake = threading.Event()
        self.stopping = threading.Event()
        self.thread = None
        self.start_lock = threading.Lock()
        self.last_scan_error = ''
        folder = PROMPTS_DIR
        self.learn_prompt = (folder/'audience_learning_v1.md').read_text(encoding='utf-8')
        self.summary_prompt = (folder/'audience_learning_merge_v1.md').read_text(encoding='utf-8')
        self.prompt_version = digest([self.learn_prompt, self.summary_prompt])
        # Reviewed wording-only updates keep the original learning provenance
        # and continue incrementally with the current prompt on new sources.
        self.prompt_equivalences=json.loads((RESOURCES_DIR/'learning_prompt_equivalence.json').read_text(encoding='utf8'))
        self._init_db()
        self._migrate()

    def _init_db(self):
        with self.store.connect(write=True) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS creation_knowledge_settings (
                id INTEGER PRIMARY KEY CHECK(id=1), auto_update INTEGER NOT NULL DEFAULT 1,
                active_version TEXT, observed_hash TEXT, observed_at REAL,
                failed_hash TEXT, migrated INTEGER NOT NULL DEFAULT 0)''')
            db.execute('INSERT OR IGNORE INTO creation_knowledge_settings(id) VALUES(1)')
            db.execute('''CREATE TABLE IF NOT EXISTS creation_knowledge_versions (
                version_id TEXT PRIMARY KEY, task_id TEXT, created_at TEXT NOT NULL,
                mode TEXT NOT NULL, model TEXT, prompt_version TEXT NOT NULL,
                hashes_json TEXT NOT NULL, notes_json TEXT NOT NULL, summary_json TEXT NOT NULL,
                parent_version TEXT)''')
            db.execute('''CREATE TABLE IF NOT EXISTS creation_knowledge_tasks (
                task_id TEXT PRIMARY KEY, mode TEXT NOT NULL, trigger TEXT NOT NULL,
                status TEXT NOT NULL, stage TEXT NOT NULL, created_at TEXT NOT NULL,
                started_at TEXT, finished_at TEXT, error TEXT, version_id TEXT,
                target_hash TEXT, source_count INTEGER, changed_count INTEGER,
                model TEXT, model_hash TEXT, prompt_version TEXT, parent_version TEXT,
                originals_json TEXT, progress INTEGER NOT NULL DEFAULT 0,
                total_batches INTEGER NOT NULL DEFAULT 0)''')
            db.execute('''CREATE TABLE IF NOT EXISTS creation_knowledge_parts (
                task_id TEXT NOT NULL, part_key TEXT NOT NULL, result_json TEXT NOT NULL,
                PRIMARY KEY(task_id,part_key))''')
            db.execute("""UPDATE creation_knowledge_tasks SET status='queued',stage='服务重启，等待恢复学习'
                       WHERE status='running'""")

    def _migrate(self):
        # Legacy cache's active pointers contain original hashes; do not adopt an
        # arbitrary intermediate batch or restore unsupported observations.
        with self.store.connect() as db:
            settings = db.execute('SELECT * FROM creation_knowledge_settings WHERE id=1').fetchone()
            exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='corpus_learning_cache'").fetchone()
            if settings['migrated'] or settings['active_version']:
                return
            values={}
            if exists:
                for r in db.execute('SELECT cache_key,result_json FROM corpus_learning_cache'):
                    try:values[r[0]]=json.loads(r[1])
                    except (ValueError,TypeError):continue
        candidates = []
        for value in values.values():
            if not isinstance(value, dict) or not isinstance(value.get('hashes'), dict):
                continue
            if not isinstance(value.get('version'),str):continue
            result = values.get(value['version'])
            if isinstance(result, dict) and result.get('insights'):
                candidates.append((result, value['hashes']))
        if candidates:
            result, old = max(candidates, key=lambda pair: pair[0].get('learned_at',''))
            rows = originals(self.catalog.knowledge())
            current = hashes(rows)
            try:
                notes = validate_notes({'insights':supported(result['insights'], old, current)},rows)
            except (ValueError,TypeError,KeyError):
                notes=[]
            if notes:
                vid = uuid.uuid4().hex
                with self.store.connect(write=True) as db:
                    db.execute('''INSERT INTO creation_knowledge_versions VALUES(?,?,?,?,?,?,?,?,?,?)''',
                        (vid,None,result.get('learned_at') or now(),'migration',result.get('model'),self.prompt_version,
                         encode(old),encode(notes),encode(notes),None))
                    db.execute('UPDATE creation_knowledge_settings SET active_version=? WHERE id=1',(vid,))
        with self.store.connect(write=True) as db:
            db.execute('UPDATE creation_knowledge_settings SET migrated=1 WHERE id=1')

    def start(self):
        with self.start_lock:
            if self.thread and self.thread.is_alive():
                return
            self.stopping.clear()
            self.thread = threading.Thread(target=self._loop, name='creation-knowledge', daemon=True)
            self.thread.start()

    def close(self):
        self.stopping.set()
        self.wake.set()
        self._notify()
        # In-flight model requests may complete or be interrupted by process exit.
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(timeout=2)

    def signal(self):
        self.wake.set()

    def _notify(self):
        with self.changed:
            self.sequence += 1
            self.changed.notify_all()

    def _settings(self, db):
        return dict(db.execute('SELECT * FROM creation_knowledge_settings WHERE id=1').fetchone())

    def _version(self, db, vid):
        row = db.execute('SELECT * FROM creation_knowledge_versions WHERE version_id=?',(vid,)).fetchone() if vid else None
        return dict(row) if row else None

    def _task(self, db, tid):
        row = db.execute('SELECT * FROM creation_knowledge_tasks WHERE task_id=?',(tid,)).fetchone()
        if not row:
            raise LookupError('学习任务不存在。')
        return dict(row)

    @staticmethod
    def _public_task(task):
        return {k:v for k,v in task.items() if k not in ('originals_json','model_hash','target_hash','prompt_version')}

    def _active_task(self, db):
        row = db.execute("SELECT * FROM creation_knowledge_tasks WHERE status IN ('queued','running') ORDER BY created_at LIMIT 1").fetchone()
        return dict(row) if row else None

    def _enqueue(self, mode, trigger, target):
        with self.store.connect(write=True) as db:
            ongoing = self._active_task(db)
            if ongoing:
                return self._public_task(ongoing)
            if trigger=='auto' and not self._settings(db)['auto_update']:return None
            tid = uuid.uuid4().hex
            db.execute('''INSERT INTO creation_knowledge_tasks(task_id,mode,trigger,status,stage,created_at,target_hash)
                       VALUES(?,?,?,'queued','等待独立学习执行器',?,?)''',(tid,mode,trigger,now(),target))
            task = self._task(db,tid)
        self.signal(); self._notify()
        return self._public_task(task)

    def _target(self, rows):
        return digest([hashes(rows),self.prompt_version])

    def _same_prompt(self, version):
        return version==self.prompt_version or version in self.prompt_equivalences.get(self.prompt_version,[])

    def _pending(self, active, rows):
        current = hashes(rows)
        old = json.loads(active['hashes_json']) if active else {}
        return {'added':sum(s not in old for s in current),
                'modified':sum(s in old and old[s]!=h for s,h in current.items()),
                'removed':sum(s not in current for s in old),
                'unchanged':sum(old.get(s)==h for s,h in current.items()),
                'prompt_changed':bool(active and not self._same_prompt(active['prompt_version']))}

    def submit(self, mode):
        if mode not in ('incremental','full'):
            raise ValueError('学习方式必须为增量或全量。')
        rows = originals(self.catalog.knowledge())
        with self.store.connect() as db:
            settings = self._settings(db)
            active = self._version(db,settings['active_version'])
            ongoing = self._active_task(db)
        if ongoing:
            return {'task':self._public_task(ongoing),'already_running':True}
        if not rows and not active:
            raise ValueError('没有有效的真实原文可学习。')
        pending = self._pending(active,rows)
        if mode=='incremental' and active and not any(pending[k] for k in ('added','modified','removed','prompt_changed')):
            return {'task':None,'message':'当前素材没有变化，无需增量更新。'}
        if rows and not self.llm.get().get('has_api_key'):
            raise ValueError('请先配置大模型 API Key。')
        if not active or pending['prompt_changed']:
            mode='full'
        return {'task':self._enqueue(mode,'manual',self._target(rows))}

    def retry(self, tid):
        current=self._target(originals(self.catalog.knowledge()))
        with self.store.connect(write=True) as db:
            ongoing=self._active_task(db)
            if ongoing:return {'task':self._public_task(ongoing),'already_running':True}
            task=self._task(db,tid);settings=self._settings(db)
            if task['status']!='failed':raise ValueError('只能重试失败的学习任务。')
            if task['target_hash']!=current or task['parent_version']!=settings['active_version'] or task['model_hash']!=self._model_hash() or task['prompt_version']!=self.prompt_version:
                raise ValueError('素材、学习配置或生效版本已变化，请提交新的增量或全量学习。')
            if not self.llm.get().get('has_api_key'):raise ValueError('请先配置大模型 API Key。')
            db.execute("UPDATE creation_knowledge_tasks SET status='queued',stage='手动重试，复用成功批次',trigger='manual',error=NULL,finished_at=NULL WHERE task_id=?",(tid,))
            task=self._task(db,tid)
        self.signal();self._notify()
        return {'task':self._public_task(task)}

    def set_auto(self, enabled):
        if type(enabled) is not bool:
            raise ValueError('自动更新开关必须是布尔值。')
        with self.store.connect(write=True) as db:
            db.execute('UPDATE creation_knowledge_settings SET auto_update=? WHERE id=1',(int(enabled),))
            if not enabled:
                db.execute("""UPDATE creation_knowledge_tasks SET status='interrupted',stage='已关闭自动更新',finished_at=?
                           WHERE status='queued' AND trigger='auto'""",(now(),))
        self.signal(); self._notify()
        return {'auto_update':enabled}

    def restore(self, vid):
        rows = originals(self.catalog.knowledge()); current=hashes(rows)
        with self.store.connect(write=True) as db:
            if self._active_task(db):
                raise ValueError('学习任务正在执行，请完成后再恢复版本。')
            version=self._version(db,vid)
            if not version:
                raise LookupError('知识版本不存在。')
            if not supported(json.loads(version['summary_json']),json.loads(version['hashes_json']),current):
                raise ValueError('该版本已无可用的原文依据，不能恢复。')
            # Explicit rollback stays in force until the user re-enables auto update.
            db.execute('UPDATE creation_knowledge_settings SET active_version=?,auto_update=0 WHERE id=1',(vid,))
        self.signal(); self._notify()
        return {'active_version':vid,'auto_update':False}

    def _version_view(self, version, current, *, detail=False):
        old=json.loads(version['hashes_json']); notes=json.loads(version['notes_json']); summary=json.loads(version['summary_json'])
        valid=supported(notes,old,current); valid_summary=supported(summary,old,current)
        out={k:version[k] for k in ('version_id','task_id','created_at','mode','model','parent_version')}
        out.update(source_count=len(old),note_count=len(notes),valid_note_count=len(valid),summary_count=len(valid_summary))
        if detail:
            out.update(insights=notes,summary=summary,usable_summary=valid_summary,
                       invalid_note_count=len(notes)-len(valid),insight_validity=[n in valid for n in notes],summary_validity=[n in valid_summary for n in summary])
        return out

    def status(self):
        rows=originals(self.catalog.knowledge()); current=hashes(rows)
        with self.store.connect() as db:
            settings=self._settings(db); active=self._version(db,settings['active_version'])
            tasks=[self._public_task(dict(r)) for r in db.execute('SELECT * FROM creation_knowledge_tasks ORDER BY created_at DESC,task_id DESC')]
            versions=[self._version_view(dict(r),current) for r in db.execute('SELECT * FROM creation_knowledge_versions ORDER BY created_at DESC')]
        pending=self._pending(active,rows)
        return {'auto_update':bool(settings['auto_update']),'active_version':settings['active_version'],
                'current':self._version_view(active,current,detail=True) if active else None,
                'source_count':len(rows),'pending':pending,'tasks':tasks,'versions':versions,
                'model_configured':bool(self.llm.get().get('has_api_key')),'scan_error':self.last_scan_error,
                'auto_failed':settings['failed_hash']==self._target(rows),'debounce_seconds':self.debounce}

    def version(self, vid):
        with self.store.connect() as db:
            version=self._version(db,vid)
            if not version:raise LookupError('知识版本不存在。')
            parent=self._version(db,version['parent_version'])
        view=self._version_view(version,hashes(originals(self.catalog.knowledge())),detail=True)
        if parent:
            old=json.loads(parent['hashes_json']); new=json.loads(version['hashes_json'])
            prev_notes={digest(n) for n in json.loads(parent['notes_json'])}; new_notes={digest(n) for n in view['insights']}
            view['changes']={'added_sources':sum(s not in old for s in new),
                'modified_sources':sum(s in old and h!=old[s] for s,h in new.items()),
                'removed_sources':sum(s not in new for s in old),
                'added_notes':len(new_notes-prev_notes),'removed_notes':len(prev_notes-new_notes)}
        return view

    def source(self, sid, version_id=''):
        if version_id:
            with self.store.connect() as db:
                version=self._version(db,version_id)
                if not version:raise LookupError('知识版本不存在。')
                snapshot=db.execute('SELECT originals_json FROM creation_knowledge_tasks WHERE task_id=?',(version['task_id'],)).fetchone() if version['task_id'] else None
            if snapshot and snapshot[0]:
                row=next((r for r in json.loads(snapshot[0]) if r['source_id']==sid),None)
                if row:return {**row,'historical_snapshot':True}
        row=next((r for r in self.catalog.knowledge() if r['source_id']==sid),None)
        if not row or (version_id and digest(row['content'].strip())!=json.loads(version['hashes_json']).get(sid)):
            raise LookupError('当前原文已变化、失效或删除，旧版仅保留历史引用。')
        return {k:row.get(k) for k in ('source_id','title','content','analysis_id')}

    def _analysis_busy(self):
        registry=getattr(self.catalog,'registry',None)
        if not registry:
            return False
        store=registry.context(registry.single_template_id).analysis_store
        with store.connect() as db:
            return bool(db.execute("SELECT 1 FROM analysis_tasks WHERE status IN ('queued','running') LIMIT 1").fetchone())

    def _creative_busy(self):
        with self.store.connect() as db:
            return bool(db.execute("SELECT 1 FROM creative_v2_tasks WHERE status IN ('queued','running') LIMIT 1").fetchone())

    def _auto_scan(self):
        rows=originals(self.catalog.knowledge()); target=self._target(rows)
        with self.store.connect(write=True) as db:
            settings=self._settings(db); active=self._version(db,settings['active_version'])
            changed=settings['observed_hash']!=target
            if changed:
                db.execute('UPDATE creation_knowledge_settings SET observed_hash=?,observed_at=?,failed_hash=NULL WHERE id=1',(target,time.time()))
                settings.update(observed_hash=target,observed_at=time.time(),failed_hash=None)
            ongoing=self._active_task(db)
        if changed: self._notify()
        if not settings['auto_update'] or ongoing or settings['failed_hash']==target or (not rows and not active):return
        pending=self._pending(active,rows)
        if active and not any(pending[k] for k in ('added','modified','removed','prompt_changed')):return
        if rows and not self.llm.get().get('has_api_key'):return
        if self._analysis_busy() or self._creative_busy():return
        if active and time.time()-(settings['observed_at'] or 0)<self.debounce:return
        self._enqueue('full' if not active or pending['prompt_changed'] else 'incremental','auto',target)

    def _set_task(self, tid, **values):
        with self.store.connect(write=True) as db:
            db.execute('UPDATE creation_knowledge_tasks SET '+','.join(k+'=?' for k in values)+' WHERE task_id=?',(*values.values(),tid))
        self._notify()

    def _wait_priority(self):
        # Never acquire a lock shared with creation or block an incoming creative request.
        # A model call already in flight is not preemptible.
        while self._creative_busy():
            if self.stopping.wait(0.5):raise InterruptedError('服务停止')
        if self.stopping.is_set():raise InterruptedError('服务停止')

    def _part(self, tid, key, prompt, payload, rows, config):
        with self.store.connect() as db:
            row=db.execute('SELECT result_json FROM creation_knowledge_parts WHERE task_id=? AND part_key=?',(tid,key)).fetchone()
        if row:return json.loads(row[0])
        self._wait_priority()
        if digest({k:config.get(k) for k in ('base_url','model','max_tokens','temperature')})!=self._model_hash():
            raise ValueError('学习期间模型配置发生变化，请重新提交学习。')
        # Pin non-secret settings and actual credential only in memory for this call.
        class Pinned:
            def chat(_,messages,**kwargs):return self.llm.chat(messages,overrides=config,**kwargs)
        notes=validate_notes(call_json(Pinned(),prompt,payload,8000),rows)
        if 'insights' in payload:
            allowed={}
            for n in payload['insights']:
                for e in n['evidence']:allowed.setdefault(e['source_id'],[]).append(e['quote'])
            notes=[n for n in notes if all(any(e['quote'] in q for q in allowed.get(e['source_id'],[])) for e in n['evidence'])]
            if not notes:raise ValueError('摘要没有保留可核实的输入依据。')
        with self.store.connect(write=True) as db:
            db.execute('INSERT OR REPLACE INTO creation_knowledge_parts VALUES(?,?,?)',(tid,key,encode(notes)))
        return notes

    def _model_hash(self):
        config=self.llm.get()
        return digest({k:config.get(k) for k in ('base_url','model','max_tokens','temperature')})

    def _run(self, task):
        tid=task['task_id']; config=self.llm.get(include_key=True); model_hash=self._model_hash()
        try:
            with self.store.connect(write=True) as db:
                claimed=db.execute("UPDATE creation_knowledge_tasks SET status='running',stage='准备学习快照',started_at=COALESCE(started_at,?) WHERE task_id=? AND status='queued'",(now(),tid)).rowcount
                if not claimed:return
                task=self._task(db,tid); settings=self._settings(db)
                parent=self._version(db,task['parent_version'] if task['originals_json'] is not None else settings['active_version'])
            self._notify()
            if task['originals_json'] is not None:
                if task['model_hash']!=model_hash or task['prompt_version']!=self.prompt_version:
                    raise ValueError('中断后学习模型或提示词已变更，请重新提交。')
                rows=json.loads(task['originals_json'])
            else:
                rows=originals(self.catalog.knowledge())
            current=hashes(rows); old=json.loads(parent['hashes_json']) if parent else {}
            full=task['mode']=='full' or not parent or not self._same_prompt(parent['prompt_version'])
            retained=[] if full else supported(json.loads(parent['notes_json']),old,current)
            new_rows=rows if full or not retained else [r for r in rows if old.get(r['source_id'])!=current[r['source_id']]]
            # Conservative batch input cap scaled by configured output budget; the
            # provider exposes no input context size. Smaller batches avoid loss.
            budget=min(32000,max(8000,int(config.get('max_tokens',4096))*5))
            summary_chars=min(SUMMARY_CHARS,max(1000,int(config.get('max_tokens',4096))))
            groups=list(batches(new_rows,budget))
            target=self._target(rows)
            self._set_task(tid,mode='full' if full else 'incremental',target_hash=target,
                source_count=len(rows),changed_count=len(new_rows),model=config.get('model'),model_hash=model_hash,
                prompt_version=self.prompt_version,parent_version=parent['version_id'] if parent else None,
                originals_json=encode(rows),total_batches=len(groups),progress=0)
            notes=list(retained)
            for i,group in enumerate(groups,1):
                self._set_task(tid,stage=f'学习真实原文 {i}/{len(groups)}',progress=i-1)
                notes.extend(self._part(tid,'learn:'+digest(group),self.learn_prompt,{'originals':group},group,config))
                self._set_task(tid,progress=i)
            # Keep all supported detailed notes (only exact duplicates removed).
            notes=list({digest(n):n for n in notes}.values())
            if rows and not notes:raise ValueError('没有可核实的学习成果。')
            if notes:
                self._set_task(tid,stage='综合创作知识摘要')
                # Hierarchical summary keeps large future corpora inside request budgets.
                summary=notes
                while len(encode(summary))>budget:
                    chunks=[]; group=[]; size=0
                    for n in summary:
                        length=len(encode(n))
                        if group and size+length>budget:
                            chunks.append(group);group=[];size=0
                        group.append(n);size+=length
                    if group:chunks.append(group)
                    reduced=[]
                    for chunk in chunks:
                        reduced.extend(self._part(tid,'summary:'+digest(chunk),self.summary_prompt,{'insights':chunk,'target_chars':min(2000,summary_chars)},rows,config))
                    if len(encode(reduced))>=len(encode(summary)):
                        raise ValueError('摘要综合未有效压缩，请调整学习模型或重试。')
                    summary=reduced
                summary=self._part(tid,'summary-final:'+digest(summary),self.summary_prompt,{'insights':summary,'target_chars':summary_chars},rows,config)
                if sum(len(n['insight']) for n in summary)>summary_chars*2 or len(encode(summary))>24000:
                    raise ValueError('创作知识摘要过长，请重新学习。')
            else:summary=[]
            if self.stopping.is_set():raise InterruptedError('服务停止')
            latest=hashes(originals(self.catalog.knowledge()))
            # Never publish a version with no usable support after a concurrent deletion.
            if notes and not supported(summary,current,latest):
                raise ValueError('学习期间依据全部失效，请重新学习。')
            vid=uuid.uuid4().hex
            with self.store.connect(write=True) as db:
                db.execute('INSERT INTO creation_knowledge_versions VALUES(?,?,?,?,?,?,?,?,?,?)',
                    (vid,tid,now(),'full' if full else 'incremental',config.get('model'),self.prompt_version,encode(current),encode(notes),encode(summary),parent['version_id'] if parent else None))
                db.execute('UPDATE creation_knowledge_settings SET active_version=?,failed_hash=NULL WHERE id=1',(vid,))
                db.execute("UPDATE creation_knowledge_tasks SET status='done',stage='学习完成，知识已生效',finished_at=?,version_id=? WHERE task_id=?",(now(),vid,tid))
            self._notify();self.signal()
        except InterruptedError:
            self._set_task(tid,status='queued',stage='服务停止，等待恢复')
        except Exception as error:
            LOG.warning('知识学习失败: %s',type(error).__name__)
            message=(str(error).splitlines() or ['学习失败'])[0][:500]
            # Do not expose credentials in UI or persistent records.
            if config.get('api_key'):message=message.replace(config['api_key'],'[已隐藏]')
            with self.store.connect(write=True) as db:
                actual=self._task(db,tid)
                db.execute("UPDATE creation_knowledge_tasks SET status='failed',stage='学习失败，原知识继续生效',error=?,finished_at=? WHERE task_id=?",(message,now(),tid))
                db.execute('UPDATE creation_knowledge_settings SET failed_hash=? WHERE id=1',(actual['target_hash'],))
            self._notify()

    def _loop(self):
        while not self.stopping.is_set():
            try:
                self._auto_scan()
                if self.last_scan_error:
                    self.last_scan_error='';self._notify()
                with self.store.connect() as db:task=self._active_task(db)
                if task and task['status']=='queued' and not self._creative_busy():
                    self._run(task);continue
            except Exception as error:
                message='素材扫描失败：'+type(error).__name__
                if self.last_scan_error!=message:
                    self.last_scan_error=message;self._notify()
                LOG.exception('知识学习服务循环失败')
            self.wake.wait(self.scan_interval);self.wake.clear()
