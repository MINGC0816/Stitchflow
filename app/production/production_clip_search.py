"""Durable copy-to-clip semantic retrieval over inferred suitable contents."""
import json
import threading
from concurrent.futures import ThreadPoolExecutor

from app.production.production_store import uid, now, dumps
from app.production.production_content_index import VERSION
from app.shared.visual_model import call, text
from app.shared.visual_knowledge import KNOWLEDGE_STYLE
from app.video.video_project_store import split_text

UNITS = '''结合整篇文案和用户要求，按完整意思组织连续表达单元，允许合并相邻原文段。
返回JSON {"units":[{"first_segment_id":"已有段落ID","last_segment_id":"已有段落ID","intent":"这部分想传递的完整意思"}]}。
按原顺序完整覆盖所有输入段落，每段恰好归入一个单元。原文由程序关联，不输出或改写原文。intent用一句话概括文案观点、态度或感受，不写画面、动作、景别和剪辑安排。''' + KNOWLEDGE_STYLE
MATCH = '''将文案表达单元与视频片段已建立的suitable_contents进行语义匹配。
结合完整文案和用户画面要求判断，文字不同而意思相近也可匹配。只使用给定片段的用途索引，不重新推导素材用途。
返回JSON {"matches":[{"unit_id":"已有单元ID","candidates":[{"clip_id":"已有片段ID","content_ids":["该片段已有用途ID"],"reason":"这项用途怎样承接当前文案"}]}]}。
每单元最多5个候选，可为空。reason只说明已命中用途怎样支撑当前意思，不补充未召回的画面或剪辑安排。不要输出分数。''' + KNOWLEDGE_STYLE
RANK = '''对各批已经召回的片段进行统一语义比较，结合整篇文案和用户要求为每个单元保留最多5个候选，按表达贴合程度排列。
返回JSON {"units":[{"unit_id":"已有单元ID","clip_ids":["该单元给定候选ID"]}]}。
每单元恰好返回一次，可为空；不要生成新候选、用途或分数。''' + KNOWLEDGE_STYLE


def search_contents(llm, script, brief, clips, model):
    segments = [dict(id=f'S{i+1}', text=p) for i,p in enumerate(split_text(script))]
    response, metric = call(llm, 'content_search_units', UNITS,
                            dict(script=script, brief=brief, segments=segments), model)
    rows=response.get('units')
    if not isinstance(rows,list) or not 1<=len(rows)<=len(segments):
        raise ValueError('文案表达单元无效')
    positions={s['id']:i for i,s in enumerate(segments)}
    units=[]; cursor=0; calls=[metric]
    for row in rows:
        a,b=positions.get(row.get('first_segment_id')),positions.get(row.get('last_segment_id'))
        if a is None or b is None or a!=cursor or b<a:
            raise ValueError('表达单元必须按顺序完整覆盖原文')
        units.append(dict(id=f'U{len(units)+1}',original_text=''.join(s['text'] for s in segments[a:b+1]),
                          start_char=sum(len(s['text']) for s in segments[:a]),end_char=sum(len(s['text']) for s in segments[:b+1]),
                          intent=text(row.get('intent'),'表达意图',600),candidates=[]))
        cursor=b+1
    if cursor!=len(segments):
        raise ValueError('文案表达单元未完整覆盖原文')
    by_id={c['id']:c for c in clips}
    for offset in range(0,len(clips),40):
        batch=clips[offset:offset+40]
        response,metric=call(llm,'content_search_match',MATCH,dict(script=script,brief=brief,
            units=[{k:v for k,v in u.items() if k!='candidates'} for u in units],
            clips=[dict(id=c['id'],suitable_contents=c['suitable_contents']) for c in batch]),model)
        calls.append(metric)
        matches=response.get('matches')
        if not isinstance(matches,list) or len(matches)>len(units):
            raise ValueError('文案片段召回结果无效')
        allowed={c['id'] for c in batch}; seen_units=set()
        for row in matches:
            unit=next((u for u in units if u['id']==row.get('unit_id')),None)
            if unit is None or unit['id'] in seen_units:
                raise ValueError('召回引用无效或重复单元')
            seen_units.add(unit['id']); candidates=row.get('candidates')
            if not isinstance(candidates,list) or len(candidates)>5:
                raise ValueError('单元候选列表无效')
            for candidate in candidates:
                cid=candidate.get('clip_id')
                if cid not in allowed:
                    raise ValueError('召回引用了不存在的片段')
                clip=by_id[cid]; ids=candidate.get('content_ids')
                contents={u['id']:u for u in clip['suitable_contents']}
                if not isinstance(ids,list) or not ids or any(i not in contents for i in ids):
                    raise ValueError('召回引用了不存在的片段用途')
                if any(c['clip_id']==cid for c in unit['candidates']):
                    continue
                unit['candidates'].append(dict(clip_id=cid,asset_id=clip['asset_id'],asset_name=clip['asset_name'],
                    analysis_id=clip['analysis_id'],fingerprint=clip['fingerprint'],start_ms=clip['start_ms'],end_ms=clip['end_ms'],
                    suitable_contents=[contents[i] for i in dict.fromkeys(ids)],
                    experiences=clip.get('experiences',[]),reason=text(candidate.get('reason'),'匹配理由',700)))
    if clips:
        response,metric=call(llm,'content_search_rank',RANK,dict(script=script,brief=brief,units=[dict(id=u['id'],original_text=u['original_text'],intent=u['intent'],candidates=[dict(clip_id=c['clip_id'],suitable_contents=c['suitable_contents'],reason=c['reason']) for c in u['candidates']]) for u in units]),model)
        calls.append(metric); rows=response.get('units')
        if not isinstance(rows,list) or len(rows)!=len(units) or {r.get('unit_id') for r in rows}!={u['id'] for u in units}:
            raise ValueError('跨批召回排序未覆盖全部单元')
        for row in rows:
            unit=next(u for u in units if u['id']==row['unit_id']); candidates={c['clip_id']:c for c in unit['candidates']}
            ids=row.get('clip_ids')
            if not isinstance(ids,list) or len(ids)>5 or len(set(ids))!=len(ids) or any(i not in candidates for i in ids):
                raise ValueError('跨批排序引用无效候选')
            unit['candidates']=[candidates[i] for i in ids]
    return dict(units=units,calls=calls,clip_count=len(clips),matched_count=sum(bool(u['candidates']) for u in units))


class ClipSearch:
    def __init__(self, raw, llm, *, default_version='v2.0.retrieval'):
        self.raw,self.llm,self.store=raw,llm,raw.store
        self.lock=threading.RLock()
        self.active_version=default_version
        self.futures={}
        from app.production.production_retrieval_v2 import ProductionRetrievalV2
        self.v2=ProductionRetrievalV2(raw,llm)
        self.executor=ThreadPoolExecutor(max_workers=2,thread_name_prefix='clip-search')
        with self.store.connect(True) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS production_clip_search_runs(
                id TEXT PRIMARY KEY,request_id TEXT NOT NULL UNIQUE,input_json TEXT NOT NULL,
                model_json TEXT NOT NULL,status TEXT NOT NULL,body TEXT NOT NULL,error TEXT,
                created_at TEXT NOT NULL,updated_at TEXT NOT NULL)''')
            db.execute("UPDATE production_clip_search_runs SET status='interrupted' WHERE status IN ('queued','running')")

    def start(self, body):
        from app.video.video_visual_planning import request_key
        key=request_key(body.get('request_id'))
        text(body.get('script'),'完整文案',12000)
        script=body['script']
        brief=text(body.get('brief',''),'画面要求',2000,empty=True)
        ids=body.get('asset_ids')
        if ids is not None and (not isinstance(ids,list) or not ids or any(not isinstance(i,str) for i in ids) or len(ids)>10000 or len(set(ids))!=len(ids)):
            raise ValueError('素材范围无效')
        inp=dict(script=script,brief=brief,asset_ids=ids,version=self.active_version)
        if self.active_version=='v2.0.retrieval':
            from app.production.production_retrieval_v2 import MODES,anchors,constraints_input
            mode=body.get('retrieval_mode','dual')
            if mode not in MODES:raise ValueError('检索模式无效')
            project=body.get('project_snapshot');anchors(script,project)
            inp.update(retrieval_mode=mode,project_snapshot=project,explicit_constraints=constraints_input(body.get('explicit_constraints',[])))
        with self.lock:
            with self.store.connect() as db:
                old=db.execute('SELECT id,input_json FROM production_clip_search_runs WHERE request_id=?',(key,)).fetchone()
            if old:
                if json.loads(old['input_json'])!=inp:raise ValueError('同一请求ID不能用于不同文案或范围')
                return dict(search_id=old['id'],reused=True)
            model=self.llm.get()
            if not model.get('has_api_key'):raise ValueError('请先配置模型服务')
            rid,stamp=uid(),now()
            with self.store.connect(True) as db:
                db.execute('INSERT INTO production_clip_search_runs(id,request_id,input_json,model_json,status,body,error,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)',
                    (rid,key,dumps(inp),dumps(model),'queued','{}',None,stamp,stamp))
            self.futures[rid]=self.executor.submit(self.execute,rid)
        return dict(search_id=rid,reused=False)

    def get(self,rid):
        with self.store.connect() as db:
            row=db.execute('SELECT * FROM production_clip_search_runs WHERE id=?',(rid,)).fetchone()
        if row is None:raise LookupError('文案召回任务不存在')
        job=dict(row);job['input']=json.loads(job.pop('input_json'));job['model']=json.loads(job.pop('model_json'))
        job['result']=json.loads(job.pop('body'))
        if job['input'].get('version')=='v2.0.retrieval' and job['status']=='done':
            from app.production.production_media import fingerprint
            states={}
            for candidate in job['result'].get('candidates',[]):
                aid=candidate['asset_id']
                if aid not in states:
                    try:
                        asset=self.raw.production.asset(aid)
                        states[aid]=fingerprint(self.raw.production.path(asset['path'])) if asset['status']=='ready' else None
                    except (LookupError,OSError):states[aid]=None
                candidate['source_state']='missing' if states[aid] is None else 'current' if states[aid]==candidate['fingerprint'] else 'changed'
            lookup={(c['unit_id'],c['clip_id']):c for c in job['result'].get('candidates',[])}
            for unit in job['result'].get('units',[]):
                unit['candidates']=[lookup[(unit['unit_id'],c['clip_id'])] for c in unit.get('candidates',[])]
            job['result']['source_stale_count']=sum(c['source_state']!='current' for c in lookup.values())
            job['result']['index_current']=all((self.v2.raw.index.active(k) or {}).get('generation_id')==g for k,g in job['result'].get('index_generations',{}).items())
        return job

    def list(self, request_id=None):
        """Return durable search history summaries for the frontend.

        The result body remains available through ``get``; this lightweight
        listing lets the library expose a completed, named search without
        loading every candidate into the page.
        """
        with self.store.connect() as db:
            if request_id:
                rows = db.execute('SELECT * FROM production_clip_search_runs WHERE request_id=? ORDER BY created_at DESC', (request_id,)).fetchall()
            else:
                rows = db.execute('SELECT * FROM production_clip_search_runs ORDER BY created_at DESC').fetchall()
        items = []
        for row in rows:
            inp = json.loads(row['input_json'])
            body = json.loads(row['body'])
            items.append(dict(id=row['id'], request_id=row['request_id'], status=row['status'],
                              input=inp, error=row['error'], created_at=row['created_at'],
                              updated_at=row['updated_at'], clip_count=body.get('clip_count', 0),
                              matched_count=body.get('matched_count', 0),
                              unit_count=len(body.get('units', []))))
        return {'items': items}

    def execute(self,rid):
        try:
            self.update(rid,'running')
            job=self.get(rid);inp=job['input']
            if inp.get('version')=='v2.0.retrieval':
                result=self.v2.retrieve_candidates(inp['script'],inp['brief'],inp['asset_ids'],inp['retrieval_mode'],inp.get('project_snapshot'),
                    explicit_constraints=inp.get('explicit_constraints',[]),model=job['model'],directory=self.v2.root/rid,
                    checkpoint=lambda data:self.update(rid,'running',data))
                self.update(rid,'done',result)
                return
            ids=inp['asset_ids']
            if ids is None:
                with self.store.connect() as db:
                    ids=[r[0] for r in db.execute("SELECT DISTINCT asset_id FROM production_visual_runs WHERE status='done' AND version=?",(VERSION,))]
            clips=self.raw.clips(ids)
            if not clips:raise ValueError('本次范围没有新版片段用途，请先在生产素材库分析表达用途')
            result=search_contents(self.llm,inp['script'],inp['brief'],clips,job['model'])
            result['asset_ids']=ids
            self.update(rid,'done',result)
        except Exception as exc:
            self.update(rid,'failed',error=str(exc).splitlines()[0][:500])

    def update(self,rid,status,result=None,error=None):
        with self.store.connect(True) as db:
            if result is None:
                db.execute('UPDATE production_clip_search_runs SET status=?,error=?,updated_at=? WHERE id=?',(status,error,now(),rid))
            else:
                db.execute('UPDATE production_clip_search_runs SET status=?,body=?,error=?,updated_at=? WHERE id=?',(status,dumps(result),error,now(),rid))

    def retry(self,rid):
        with self.lock:
            job=self.get(rid)
            if job['status'] in ('failed','interrupted'):
                # Failed calls resume exact successful V2 steps; changed chat models require a new request.
                if job['input'].get('version')=='v2.0.retrieval':
                    from app.shared.visual_model import v2_model_snapshot
                    if v2_model_snapshot(self.llm.get())!=v2_model_snapshot(job['model']):raise ValueError('模型配置已变化，请新建召回任务')
                self.update(rid,'queued');self.futures[rid]=self.executor.submit(self.execute,rid)
        return dict(search_id=rid,reused=True)

    def close(self):
        self.executor.shutdown(wait=True)
