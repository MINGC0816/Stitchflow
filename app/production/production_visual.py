"""Persistent, source-bound visual clips from production assets."""
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.production.production_store import uid, now, dumps
from app.production.production_media import fingerprint
from app.reference_av.reference_av_media import scan, make_shots, extract
from app.shared.visual_model import call, text, strings
from app.shared.visual_knowledge import KNOWLEDGE_STYLE

from app.reference_av.reference_experiences import available_experiences
from app.production.production_content_index import VERSION, PROMPT, BOUNDARY, parse_clips, merge_clips
import hashlib


def knowledge_hash(experiences):
    return hashlib.sha256(dumps(experiences).encode('utf-8')).hexdigest()


class ProductionVisual:
    def __init__(self, production, llm, reference=None, *, default_version='v2.0.raw', retrieval=None):
        self.production, self.store, self.llm = production, production.store, llm
        self.reference = reference
        self.active_version = default_version
        self.root = production.root / 'visual'
        self.root.mkdir(exist_ok=True)
        self.lock = threading.RLock()
        # Production assets are independent; the API can wait on a submitted
        # group while four workers analyze different assets concurrently.
        self.executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix='raw-visual')
        self.futures = {}
        with self.store.connect(True) as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS production_visual_runs(
                  id TEXT PRIMARY KEY,asset_id TEXT NOT NULL,fingerprint TEXT NOT NULL,
                  version TEXT NOT NULL,model_json TEXT NOT NULL,status TEXT NOT NULL,
                  stage TEXT NOT NULL,body TEXT NOT NULL,error TEXT,created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS raw_visual_asset ON production_visual_runs(asset_id,created_at DESC);
                CREATE TABLE IF NOT EXISTS production_visual_clips(
                  analysis_id TEXT NOT NULL REFERENCES production_visual_runs(id),clip_id TEXT NOT NULL,
                  asset_id TEXT NOT NULL,start_ms INTEGER NOT NULL,end_ms INTEGER NOT NULL,body TEXT NOT NULL,
                  PRIMARY KEY(analysis_id,clip_id));
            ''')
            db.execute("UPDATE production_visual_runs SET status='interrupted',stage='等待重试' WHERE status IN ('queued','running','index_pending')")
        from app.production.production_raw_v2 import RawAnalysisV2
        self.v2 = RawAnalysisV2(self, retrieval or getattr(reference,'retrieval',None))

    def get(self, rid):
        with self.store.connect() as db:
            row = db.execute('SELECT * FROM production_visual_runs WHERE id=?', (rid,)).fetchone()
        if row is None:
            raise LookupError('生产素材分析不存在')
        result = dict(row)
        result['model'] = json.loads(result.pop('model_json'))
        result['result'] = json.loads(result.pop('body'))
        result['completed_windows'] = len(result['result'].get('windows', {}))
        result['total_windows'] = len(result['result'].get('plan', []))
        return result

    def history(self, limit=100):
        with self.store.connect() as db:
            rows=db.execute('''SELECT r.id,r.asset_id,a.name AS asset_name,r.version,r.status,r.stage,r.error,
                                      r.created_at,r.updated_at,
                                      (SELECT COUNT(*) FROM production_visual_clips c WHERE c.analysis_id=r.id) AS clip_count
                               FROM production_visual_runs r LEFT JOIN video_assets a ON a.id=r.asset_id
                               ORDER BY r.created_at DESC,r.id DESC LIMIT ?''',(limit,)).fetchall()
        return [dict(row,kind='visual',label='理解生产素材',object_id=row['asset_id'],object_name=row['asset_name'] or row['asset_id'],detail=f"{row['clip_count']} 个片段") for row in rows]

    def update(self, rid, status, stage, body=None, error=None):
        with self.store.connect(True) as db:
            if body is None:
                db.execute('UPDATE production_visual_runs SET status=?,stage=?,error=?,updated_at=? WHERE id=?', (status, stage, error, now(), rid))
            else:
                db.execute('UPDATE production_visual_runs SET status=?,stage=?,body=?,error=?,updated_at=? WHERE id=?', (status, stage, dumps(body), error, now(), rid))

    def enqueue(self, asset_id, force=False, use_references=True, enabled_indexes=('raw_usage','raw_visual')):
        if self.active_version=='v2.0.raw':
            return self.v2.enqueue(asset_id,force,use_references,enabled_indexes)
        with self.lock:
            asset = self.production.asset(asset_id)
            if asset['status'] != 'ready':
                raise ValueError('生产素材文件缺失')
            experiences = available_experiences(self.reference)
            if not experiences:
                raise ValueError("请先在音画学习中使用已有转写学习新版配画经验")
            model = self.llm.get()
            if not model.get('has_api_key'):
                raise ValueError('请先配置模型服务')
            digest = fingerprint(self.production.path(asset['path']))
            with self.store.connect() as db:
                rows = db.execute('SELECT id FROM production_visual_runs WHERE asset_id=? AND fingerprint=? AND version=? ORDER BY created_at DESC', (asset_id, digest, VERSION)).fetchall()
            for row in rows:
                job = self.get(row['id'])
                if any(job['model'].get(k) != model.get(k) for k in ('model', 'base_url', 'temperature', 'max_tokens')):
                    continue
                if job['status'] in ('queued', 'running') or (job['status'] == 'done' and not force and job['result'].get('knowledge_hash') == knowledge_hash(experiences)):
                    return dict(analysis_id=job['id'], asset_id=asset_id, reused=True)
                if job['status'] in ('failed', 'interrupted') and not force and job['result'].get('knowledge_hash') == knowledge_hash(experiences):
                    self.update(job['id'], 'queued', '等待重试')
                    self.executor.submit(self.execute, job['id'])
                    return dict(analysis_id=job['id'], asset_id=asset_id, reused=True)
            rid, stamp = uid(), now()
            with self.store.connect(True) as db:
                db.execute('INSERT INTO production_visual_runs VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                           (rid, asset_id, digest, VERSION, dumps(model), 'queued', '等待分析', dumps(dict(experiences=experiences,knowledge_hash=knowledge_hash(experiences))), None, stamp, stamp))
            self.executor.submit(self.execute, rid)
            return dict(analysis_id=rid, asset_id=asset_id, reused=False)

    def execute(self, rid):
        if self.get(rid)['version']=='v2.0.raw':
            self.v2.execute(rid)
            return
        self.update(rid, 'running', '读取真实视频帧')
        try:
            job = self.get(rid)
            asset = self.production.asset(job['asset_id'])
            path = self.production.path(asset['path'])
            if fingerprint(path) != job['fingerprint']:
                raise ValueError('素材内容已变化')
            body = job['result']
            directory = self.root / rid
            if not body.get('plan'):
                frames = scan(path)
                directory.mkdir(parents=True,exist_ok=True)
                (directory/'frame_index.json').write_text(dumps(frames),encoding='utf-8')
                duration = asset['metadata']['duration_ms']
                cuts = sorted(set(f['timestamp_ms'] for f in frames[1:] if f['score'] >= .3 and 0 < f['timestamp_ms'] < duration))
                # A physical cut always wins; short intervals without two frames are skipped.
                shots, samples = make_shots(frames, duration, cuts, {'mode': 'fixed', 'rate': 1})
                sampled={f['frame_index']:f for f in samples}
                for shot in shots:
                    actual=[f for f in frames if shot['start_ms']<=f['timestamp_ms']<shot['end_ms']]
                    for f in (actual[0],actual[-1]):
                        sampled[f['index']]=dict(frame_index=f['index'],timestamp_ms=f['timestamp_ms'],shot_id=shot['shot_id'])
                samples=[dict(f,frame_id=f'F{i+1:06d}') for i,f in enumerate(sorted(sampled.values(),key=lambda f:f['frame_index']))]
                extract(path, samples, directory)
                groups = {}
                for f in samples:
                    groups.setdefault(f['shot_id'], []).append(f)
                plan = []
                # Add overlap inside physical shots; never cross an actual cut.
                bounds = [0]+cuts+[duration]
                for a,b in zip(bounds,bounds[1:]):
                    for start in range(a,b,10000):
                        end=min(start+12000,b)
                        group=[f for f in samples if start<=f['timestamp_ms']<end]
                        if len(group)>1:
                            plan.append(dict(id=f'W{len(plan)+1}',start_ms=start,end_ms=end,frames=group))
                body.update(plan=plan, windows={}, calls=[])
                self.update(rid, 'running', '准备素材用途推断', body)
            for window in body['plan']:
                if window['id'] in body['windows']:
                    continue
                self.update(rid, 'running', f"推断表达用途 {len(body['windows'])+1}/{len(body['plan'])}")
                inferred=[]
                experiences=body['experiences']
                for offset in range(0,len(experiences),24):
                    batch=experiences[offset:offset+24]
                    response, stats = call(self.llm, 'production_contents', PROMPT,
                        dict(frames=window['frames'],experiences=batch), job['model'],
                        [(f, directory/(f['frame_id']+'.jpg')) for f in window['frames']])
                    inferred.extend(parse_clips(response,window['frames'],window['id'],batch))
                    body['calls'].append(stats)
                clips=merge_clips(inferred)
                for clip in clips:
                    self.refine(clip,window,path,directory,job['model'],body)
                if fingerprint(path) != job['fingerprint']:
                    raise ValueError('分析期间素材内容变化')
                body['windows'][window['id']] = clips
                self.update(rid, 'running', '保存片段用途', body)
            body['clips']=merge_clips([c for rows in body['windows'].values() for c in rows])
            with self.store.connect(True) as db:
                for clip in body['clips']:
                    db.execute('INSERT OR REPLACE INTO production_visual_clips VALUES(?,?,?,?,?,?)',
                                   (rid, clip['clip_id'], job['asset_id'], clip['start_ms'], clip['end_ms'], dumps(clip)))
            self.update(rid, 'done', '可检索', body)
        except Exception as exc:
            self.update(rid, 'failed', '分析失败', error=str(exc).splitlines()[0][:400])

    def refine(self, clip, window, path, directory, model, body):
        actual=json.loads((directory/'frame_index.json').read_text(encoding='utf-8'))
        a,b=clip['start_ms'],clip['end_ms']
        targets=[a-500,a-250,a,a+250,(a+b)//2,b-250,b,b+250,b+500]
        pool=[f for f in actual if window['start_ms']<=f['timestamp_ms']<window['end_ms']]
        selected=[]
        for target in targets:
            frame=min(pool,key=lambda f:abs(f['timestamp_ms']-target))
            if frame not in selected:selected.append(frame)
        selected.sort(key=lambda f:f['timestamp_ms'])
        samples=[dict(frame_id=f'F{i+1:06d}',frame_index=f['index'],timestamp_ms=f['timestamp_ms'],shot_id='boundary') for i,f in enumerate(selected)]
        folder=directory/'bounds'/window['id']/clip['clip_id']
        if folder.is_dir():
            for old in folder.glob('F*.jpg'):old.unlink()
        extract(path,samples,folder)
        response,metric=call(self.llm,'production_content_boundary',BOUNDARY,
            dict(suitable_contents=clip['suitable_contents'],frames=samples),model,
            [(f,folder/(f['frame_id']+'.jpg')) for f in samples])
        known={f['frame_id']:f['timestamp_ms'] for f in samples}
        start,end=known.get(response.get('start_frame_id')),known.get(response.get('end_frame_id'))
        if start is None or end is None or end-start<500:
            raise ValueError('用途片段边界须引用真实局部帧')
        clip.update(start_ms=start,end_ms=end,boundary_state='sampled_review',
                    boundary_frames=[f for f in samples if f['frame_id'] in (response['start_frame_id'],response['end_frame_id'])],
                    boundary_directory=str(folder.relative_to(self.root)).replace('\\','/'))
        body['calls'].append(metric)

    def clips(self, asset_ids):
        if self.active_version=='v2.0.raw':return self.v2.clips(asset_ids)
        result = []
        for aid in asset_ids:
            asset = self.production.asset(aid)
            if asset['status'] != 'ready':
                continue
            digest = fingerprint(self.production.path(asset['path']))
            with self.store.connect() as db:
                row = db.execute("SELECT id FROM production_visual_runs WHERE asset_id=? AND fingerprint=? AND version=? AND status='done' ORDER BY created_at DESC,rowid DESC LIMIT 1", (aid, digest, VERSION)).fetchone()
                if not row:
                    continue
                clips = db.execute('SELECT body FROM production_visual_clips WHERE analysis_id=? ORDER BY start_ms,clip_id', (row['id'],)).fetchall()
            experiences=self.get(row['id'])['result'].get('experiences',[])
            for clip in clips:
                c = json.loads(clip['body'])
                c.update(id=row['id']+':'+c['clip_id'], analysis_id=row['id'], asset_id=aid, fingerprint=digest, asset_name=asset['name'])
                c['experiences']=[e for e in experiences if e['id'] in {rid for u in c['suitable_contents'] for rid in u['experience_ids']}]
                result.append(c)
        return result

    def close(self):
        self.executor.shutdown(wait=True)

    def asset_result(self, asset_id, analysis_id=None):
        if analysis_id is not None:
            job=self.get(analysis_id)
            if job['asset_id']!=asset_id:raise LookupError('历史分析与素材不匹配')
            with self.store.connect() as db:rows=db.execute('SELECT body FROM production_visual_clips WHERE analysis_id=? ORDER BY start_ms,clip_id',(analysis_id,)).fetchall()
            asset=self.production.asset(asset_id)
            stale=asset['status']!='ready' or fingerprint(self.production.path(asset['path']))!=job['fingerprint']
            items=[dict(json.loads(r[0]),id=analysis_id+':'+json.loads(r[0])['clip_id'],analysis_id=analysis_id,asset_id=asset_id,asset_name=asset['name'],fingerprint=job['fingerprint']) for r in rows]
            summary={k:job[k] for k in ('id','asset_id','version','status','stage','error','created_at','updated_at','completed_windows','total_windows')}
            summary['knowledge_version']=job['result'].get('knowledge_version')
            body=job['result']
            experiences=[dict(e,id=e['global_id']) for e in body.get('reference_result',{}).get('experiences',[])] if job['version']=='v2.0.raw' else body.get('experiences',[])
            return dict(asset_id=asset_id,items=items,analysis=summary,latest_analysis=summary,stale=stale,
                needs_update=False,historical=True,version=job['version'],
                knowledge_version=body.get('knowledge_version'),quality_observations=body.get('quality_observations',[]),experiences=experiences)
        if self.active_version=='v2.0.raw':
            asset=self.production.asset(asset_id);selected=self.v2.selected([asset_id]);effective=selected.get(asset_id)
            with self.store.connect() as db:
                rows=db.execute('SELECT id FROM production_visual_runs WHERE asset_id=? ORDER BY created_at DESC,rowid DESC',(asset_id,)).fetchall()
            jobs=[self.get(r['id']) for r in rows];latest=next((j for j in jobs if j['version']=='v2.0.raw'),None)
            def summary(job):
                if not job:return None
                return dict({k:job[k] for k in ('id','asset_id','version','status','stage','error','created_at','updated_at','completed_windows','total_windows')},
                            knowledge_version=job['result'].get('knowledge_version'))
            stale=bool(latest and asset['status']=='ready' and fingerprint(self.production.path(asset['path']))!=latest['fingerprint'])
            body=effective['result'] if effective else {}
            return dict(asset_id=asset_id,items=self.v2.clips([asset_id]),analysis=summary(effective),latest_analysis=summary(latest),
                        stale=stale,needs_update=latest is None,version='v2.0.raw',
                        knowledge_version=body.get('knowledge_version'),index_status=body.get('index_status','missing'),
                        actual_mode=body.get('actual_mode'),quality_observations=body.get('quality_observations',[]),
                        experiences=[dict(e,id=e['global_id']) for e in body.get('reference_result',{}).get('experiences',[])],
                        history=[summary(j) for j in jobs])
        asset = self.production.asset(asset_id)
        clips = self.clips([asset_id])
        with self.store.connect() as db:
            row = db.execute('SELECT id FROM production_visual_runs WHERE asset_id=? ORDER BY created_at DESC LIMIT 1', (asset_id,)).fetchone()
        latest = self.get(row['id']) if row else None
        effective = self.get(clips[0]['analysis_id']) if clips else latest
        needs_update=bool(latest and latest['version']!=VERSION)

        def summary(job):
            if job is None:
                return None
            return {key: job[key] for key in ('id','asset_id','status','stage','error','version',
                                             'created_at','updated_at','completed_windows','total_windows')}

        stale = bool(latest and asset['status']=='ready' and
                     fingerprint(self.production.path(asset['path'])) != latest['fingerprint'])
        return dict(asset_id=asset_id,items=clips,analysis=summary(effective),latest_analysis=summary(latest),stale=stale,needs_update=needs_update,
                    experiences=effective['result'].get('experiences',[]) if effective and effective['version']==VERSION else [])
