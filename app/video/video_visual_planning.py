"""Durable quick matching drafts using existing production intent analysis."""
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor

from app.production.production_store import uid,now,dumps
from app.video.video_project_store import ProjectConflict
from app.video.video_fast_matching import VERSION
from app.video.video_matching_policy import matching_asset_ids


def request_key(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{8,80}', value):
        raise ValueError('request_id无效')
    return value



class VisualPlanning:
    def __init__(self, projects, production_visual, reference, llm):
        self.projects, self.raw, self.reference, self.llm = projects, production_visual, reference, llm
        self.store = projects.store
        self.lock = threading.RLock()
        self.futures={}
        projects.visual_feedback = self.record_edit
        self.executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix='visual-planning')
        with self.store.connect(True) as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS video_visual_plan_runs(
                  id TEXT PRIMARY KEY,project_id TEXT NOT NULL,revision INTEGER NOT NULL,
                  request_id TEXT NOT NULL,model_json TEXT NOT NULL,input_json TEXT NOT NULL,
                  status TEXT NOT NULL,stage TEXT NOT NULL,body TEXT NOT NULL,error TEXT,
                  created_at TEXT NOT NULL,updated_at TEXT NOT NULL,UNIQUE(project_id,request_id));
                CREATE TABLE IF NOT EXISTS video_visual_plan_events(
                  id TEXT PRIMARY KEY,project_id TEXT NOT NULL,plan_id TEXT NOT NULL,
                  request_id TEXT NOT NULL,kind TEXT NOT NULL,body TEXT NOT NULL,created_at TEXT NOT NULL,
                  UNIQUE(project_id,request_id));
            ''')
            db.execute("UPDATE video_visual_plan_runs SET status='interrupted',stage='服务重启，可重试' WHERE status IN ('queued','running')")
        from app.video.video_fast_planning import FastPlanning
        self.fast=FastPlanning(self)


    def get(self, pid, plan_id):
        with self.store.connect() as db:
            row = db.execute('SELECT * FROM video_visual_plan_runs WHERE id=? AND project_id=?', (plan_id,pid)).fetchone()
            adoption = db.execute("SELECT body FROM video_visual_plan_events WHERE project_id=? AND plan_id=? AND kind='apply' ORDER BY created_at DESC LIMIT 1", (pid,plan_id)).fetchone()
        if row is None:
            raise LookupError('画面方案不存在')
        value = dict(row)
        value['input'] = json.loads(value.pop('input_json'))
        value['model'] = json.loads(value.pop('model_json'))
        value['result'] = json.loads(value.pop('body'))
        value['stale'] = self.projects.get(pid)['revision'] != value['revision']
        value['adopted_revision'] = json.loads(adoption['body'])['response']['project']['revision'] if adoption else None
        value['slot_mapping'] = json.loads(adoption['body'])['response']['slot_mapping'] if adoption else []
        if value['input'].get('algorithm_version')!=VERSION:
            raise LookupError('快速匹配方案不存在')
        value['raw_progress']=[]
        return value


    def history(self, pid):
        self.projects.get(pid)
        with self.store.connect() as db:
            rows = db.execute('SELECT id,status,stage,error,revision,created_at,updated_at,input_json,body FROM video_visual_plan_runs WHERE project_id=? ORDER BY created_at DESC,id DESC', (pid,)).fetchall()
        items=[]
        for row in rows:
            item=dict(row);inp=json.loads(item.pop('input_json'))
            if inp.get('algorithm_version')!=VERSION:continue
            item.update(algorithm_version=inp.get('algorithm_version'),retrieval_mode=inp.get('retrieval_mode'))
            result=json.loads(item.pop('body') or '{}')
            item['matched_count']=result.get('matched_count')
            item['gap_count']=result.get('gap_count')
            item['plan_complete']=result.get('plan_complete');item['review_pending']=result.get('review_pending')
            items.append(item)
        return {'items':items}


    def update(self, plan_id, status, stage, result=None, error=None):
        with self.store.connect(True) as db:
            if result is None:
                db.execute('UPDATE video_visual_plan_runs SET status=?,stage=?,error=?,updated_at=? WHERE id=?', (status,stage,error,now(),plan_id))
            else:
                db.execute('UPDATE video_visual_plan_runs SET status=?,stage=?,body=?,error=?,updated_at=? WHERE id=?', (status,stage,dumps(result),error,now(),plan_id))


    def active_plan(self, pid):
        """Call under self.lock; queued and running jobs share one project gate."""
        with self.store.connect() as db:
            row=db.execute("SELECT id FROM video_visual_plan_runs WHERE project_id=? AND status IN ('queued','running') ORDER BY created_at,rowid LIMIT 1",(pid,)).fetchone()
        return dict(plan_id=row['id'],reused=True) if row else None


    def start(self,pid,body):
        if body.get('matching_profile','fast')!='fast':raise ValueError('匹配方式仅支持快速匹配')
        return self.fast.start(pid,body)


    def retry(self,pid,rid):
        with self.lock:
            job=self.get(pid,rid)
            if job['status'] in ('failed','interrupted'):
                active=self.active_plan(pid)
                if active:return active
            if job['stale']:raise ProjectConflict('项目已变化，请重新匹配')
            if job['status'] in ('failed','interrupted'):
                ids=job['input']['asset_ids']
                if matching_asset_ids(self.raw.production,job['input']['project'],ids)!=ids:
                    raise ProjectConflict('请重新匹配，以采用当前项目的素材方向和可用来源')
                self.fast.verify(job)
                self.update(rid,'queued','等待恢复快速匹配')
                self.futures[rid]=self.executor.submit(self.execute,pid,rid)
            return dict(plan_id=rid,reused=True)


    def execute(self,pid,rid):
        return self.fast.execute(pid,rid)


    def apply(self,pid,rid,body):
        self.get(pid,rid)
        return self.fast.apply(pid,rid,body)


    def close(self):
        self.executor.shutdown(wait=True)


    def record_edit(self, db, pid, kind, before, after):
        adopted = None
        for event in db.execute("SELECT plan_id,body FROM video_visual_plan_events WHERE project_id=? AND kind='apply' ORDER BY created_at DESC", (pid,)):
            revision = after.get('revision') if kind=='export' else before.get('revision')
            if json.loads(event['body'])['response']['project']['revision'] <= revision:
                adopted=event;break
        if adopted:
            event_id=uid()
            db.execute('INSERT INTO video_visual_plan_events VALUES(?,?,?,?,?,?,?)',
                       (event_id,pid,adopted['plan_id'],event_id,kind,dumps(dict(before=before,after=after)),now()))

