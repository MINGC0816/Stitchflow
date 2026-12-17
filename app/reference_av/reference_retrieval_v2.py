"""Transferable visual methods, published snapshots and candidate filtering."""
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from pathlib import Path
from uuid import uuid4

from app.paths import PROMPTS_DIR
from app.reference_av.reference_experiences_v2 import effective_cases
from app.shared.embedding_v2 import EmbeddingClient,EmbeddingSettings,canonical
from app.shared.vector_index_v2 import VectorIndex,IndexPendingError,documents_hash
from app.shared.embedding_v2 import model_identity
from app.shared.visual_model import call_v2,v2_model_snapshot

VERSION='v2.0.retrieval'


def documents(cases):
    return [dict(document_id=c['global_id'],source_run_id=c['learning_id'],asset_or_video_id=c['video_id'],
                 clip_or_case_id=c['case_id'],text=c['visual_method'],metadata=c) for c in cases]


def validate_queries(queries):
    if not isinstance(queries,list) or len(queries)>200:raise ValueError('视觉Query须为最多200条的数组')
    seen=set()
    for q in queries:
        if not isinstance(q,dict) or set(q)!=set(('query_id','start_frame_id','end_frame_id','visual_query')):raise ValueError('视觉Query字段无效')
        if not isinstance(q['query_id'],str) or not 1<=len(q['query_id'])<=200 or q['query_id'] in seen:raise ValueError('Query ID无效或重复')
        for k in ('start_frame_id','end_frame_id'):
            if not isinstance(q[k],str) or not re.fullmatch(r'F\d{6}',q[k]):raise ValueError('Query帧ID无效')
        if q['start_frame_id']>q['end_frame_id']:raise ValueError('Query起止帧顺序无效')
        if not isinstance(q['visual_query'],str) or not q['visual_query'].strip() or len(q['visual_query'])>6000:raise ValueError('视觉Query描述无效')
        seen.add(q['query_id'])


def parse_matches(body,allowed):
    if not isinstance(body,dict) or set(body)!= {'matches'} or not isinstance(body['matches'],list) or len(body['matches'])!=len(allowed):
        raise ValueError('筛选结果须覆盖每个Query恰好一次')
    result={}
    for row in body['matches']:
        if not isinstance(row,dict) or set(row)!= {'query_id','experience_ids'}:raise ValueError('筛选字段无效')
        qid=row['query_id'];ids=row['experience_ids']
        if not isinstance(qid,str) or qid not in allowed or qid in result:raise ValueError('筛选Query ID未知或重复')
        if (not isinstance(ids,list) or len(ids)>5 or any(not isinstance(i,str) for i in ids)
                or len(set(ids))!=len(ids) or any(i not in allowed[qid] for i in ids)):
            raise ValueError('筛选引用候选外经验或超过5条')
        result[qid]=ids
    return result


def fair_limit(queries,selected,limit):
    chosen=[];known=set();matches={q['query_id']:[] for q in queries}
    for rank in range(5):
        for q in queries:
            ids=selected[q['query_id']]
            if rank>=len(ids):continue
            cid=ids[rank]
            if cid in known or len(known)<limit:
                matches[q['query_id']].append(cid)
                if cid not in known:known.add(cid);chosen.append(cid)
    return matches,chosen


class ReferenceRetrieval:
    def __init__(self,reference,data,settings=None,client=None,index=None):
        self.reference=reference;self.root=Path(data)/'video_match_v2';self.root.mkdir(parents=True,exist_ok=True)
        self.settings=settings or EmbeddingSettings(Path(data)/'video_match_v2_settings.db')
        self.client=client or EmbeddingClient(self.settings,self.root/'embedding_calls')
        self.index=index or VectorIndex(Path(data)/'video_match_v2_vectors.db')
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='reference-v2-index')
        self.futures={}
        with self.index.db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS retrieval_jobs(
              id TEXT PRIMARY KEY,task TEXT NOT NULL,status TEXT NOT NULL,stage TEXT NOT NULL,input_json TEXT NOT NULL,
              result_json TEXT,error TEXT,created_at TEXT NOT NULL,updated_at TEXT NOT NULL)''')

    def recover(self):
        self.index.recover()
        with self.index.db() as db:db.execute("UPDATE retrieval_jobs SET status='interrupted',stage='服务重启，请重新提交' WHERE status IN ('queued','running')")

    def current_documents(self):return documents(effective_cases(self.reference))

    def production_snapshot(self):
        """Pin a published corpus; subsequent AV learning can publish independently."""
        config=self.client.snapshot();docs=self.current_documents()
        if not docs and self.index.active('reference_visual') is None:
            return dict(generation_id=None,documents=[],source_snapshot_hash=documents_hash([]),embedding_model=config)
        generation=self.index.checked_generation('reference_visual',docs,config)
        return dict(generation_id=generation['generation_id'],documents=docs,
                    source_snapshot_hash=generation['source_snapshot_hash'],embedding_model=config)

    def recall_for_production(self,queries,snapshot,*,limit_total=12,per_query=5):
        """Recall methods with vectors only; the usage generation selects transfers."""
        validate_queries(queries)
        if type(limit_total) is not int or not 1<=limit_total<=40 or type(per_query) is not int or not 1<=per_query<=5:
            raise ValueError('经验候选数量无效')
        docs=snapshot['documents'];config=snapshot['embedding_model']
        if documents_hash(docs)!=snapshot['source_snapshot_hash']:raise ValueError('参考经验快照已变化')
        trace=dict(selection='joint_usage_generation',generation_id=snapshot['generation_id'],
                   source_snapshot_hash=snapshot['source_snapshot_hash'],calls=[],recall={})
        if not docs or not queries:
            return dict(matches=[dict(query_id=q['query_id'],experience_ids=[]) for q in queries],experiences=[],retrieval_trace=trace)
        vectors=self.client.embed([q['visual_query'] for q in queries],query=True,snapshot=config)
        ranked=self.index.search('reference_visual',vectors,docs,config,20,generation_id=snapshot['generation_id'])
        cases={d['document_id']:d['metadata'] for d in docs};selected={q['query_id']:[] for q in queries}
        chosen=[];methods={}
        for rank in range(20):
            for query,rows in zip(queries,ranked):
                qid=query['query_id']
                if rank>=len(rows) or len(selected[qid])>=per_query:continue
                cid=rows[rank]['document_id'];case=cases[cid]
                method='|'.join(re.sub(r'\s+','',str(case.get(k,''))) for k in ('experience_name','visual_method','reusable_experience')).strip('|') or cid
                if method in methods and methods[method]!=cid:continue
                if cid not in chosen:
                    if len(chosen)>=limit_total:continue
                    chosen.append(cid);methods[method]=cid
                selected[qid].append(cid)
        trace['recall']={q['query_id']:[dict(experience_id=r['document_id'],score=r['score']) for r in rows] for q,rows in zip(queries,ranked)}
        trace['embedding_calls']=self.client.last_trace
        return dict(matches=[dict(query_id=q['query_id'],experience_ids=selected[q['query_id']]) for q in queries],
                    experiences=[cases[cid] for cid in chosen],retrieval_trace=trace)

    def test_embedding(self,values):
        clean=self.settings.validate(values)
        class Trial:
            def get(self,include_key=False):
                config=dict(clean,revision=0)
                if not include_key:config['has_api_key']=bool(config.pop('api_key'))
                return config
        client=EmbeddingClient(Trial(),self.root/'embedding_tests')
        single=client.embed(['店员举起外套展示服装。']);batch=client.embed(['店员举起外套展示服装。','工作人员整理衣架与货架。'])
        if single.shape[1]!=batch.shape[1]:raise ValueError('单条与批量Embedding维度不一致')
        return dict(model=clean['model'],dimension=batch.shape[1],message='单条与批量Embedding验证通过')

    def status(self):
        docs=self.current_documents();active=self.index.active('reference_visual');config=self.client.snapshot()
        from app.shared.embedding_v2 import model_identity
        ready=bool(active and active['status']=='ready' and active['version']==VERSION and active['source_snapshot_hash']==documents_hash(docs) and active['provider_model_id']==model_identity(config))
        return dict(document_count=len(docs),active=active,status='ready' if ready else 'pending',embedding=self.settings.get())

    def build_reference_index(self,progress=None):
        docs=self.current_documents()
        return self.index.build('reference_visual',docs,self.client,
            source_check=lambda:documents_hash(self.current_documents()),progress=progress)

    def search_reference_experiences(self,queries,model_snapshot,limit_total=40):
        validate_queries(queries)
        if type(limit_total) is not int or not 1<=limit_total<=40:raise ValueError('全局经验上限须为1～40')
        request_id=uuid4().hex;directory=self.root/'retrieval'/request_id;directory.mkdir(parents=True,exist_ok=False)
        trace=dict(request_id=request_id,version=VERSION,queries=queries,recall={},filtered={},calls=[])
        result=None
        try:
            docs=self.current_documents();source_hash=documents_hash(docs);config=self.client.snapshot()
            if not docs or not queries:
                if not docs and self.index.active('reference_visual'):
                    self.index.checked_generation('reference_visual',docs,config)
                result=dict(matches=[dict(query_id=q['query_id'],experience_ids=[]) for q in queries],experiences=[],retrieval_trace=trace)
                trace.update(status='done',empty=True);return result
            generation=self.index.checked_generation('reference_visual',docs,config)
            trace['generation_id']=generation['generation_id'];trace['source_snapshot_hash']=source_hash
            vectors=self.client.embed([q['visual_query'] for q in queries],query=True,snapshot=config)
            trace['embedding_calls']=self.client.last_trace
            ranked=self.index.search('reference_visual',vectors,docs,config,20)
            cases={d['document_id']:d['metadata'] for d in docs};selected={}
            prompt=(PROMPTS_DIR/'video_match_v2/reference_filter.md').read_text(encoding='utf8')
            for offset in range(0,len(queries),4):
                batch=queries[offset:offset+4];ranks=ranked[offset:offset+4];allowed={};data=[]
                for q,rows in zip(batch,ranks):
                    ids=[r['document_id'] for r in rows];allowed[q['query_id']]=set(ids)
                    trace['recall'][q['query_id']]=[dict(experience_id=r['document_id'],score=r['score']) for r in rows]
                    data.append(dict(query=q,candidates=[cases[cid] for cid in ids]))
                body,metric=call_v2(self.reference.llm,'v2.reference.filter',prompt,{'queries':data},model_snapshot,directory/'calls')
                trace['calls'].append(metric);selected.update(parse_matches(body,allowed))
            trace['filtered']=selected
            matches,ids=fair_limit(queries,selected,limit_total)
            if documents_hash(self.current_documents())!=source_hash or self.client.snapshot()!=config:
                raise IndexPendingError('检索期间案例或Embedding配置变化，请更新后重试')
            if v2_model_snapshot(self.reference.llm.get())!=v2_model_snapshot(model_snapshot):raise ValueError('筛选期间模型配置变化')
            trace['status']='done'
            result=dict(matches=[dict(query_id=q['query_id'],experience_ids=matches[q['query_id']]) for q in queries],
                        experiences=[cases[cid] for cid in ids],retrieval_trace=trace)
            return result
        except Exception as error:
            trace.update(status='failed',error_type=type(error).__name__);raise
        finally:
            (directory/'result.json').write_text(canonical(dict(trace=trace,result=result)),encoding='utf8')

    def submit(self,task,body):
        if task not in ('build','search'):raise ValueError('未知向量任务')
        if task=='search':validate_queries(body.get('queries'))
        payload=canonical(body)
        with self.index.db() as db:
            active=db.execute('''SELECT id,status FROM retrieval_jobs
                WHERE task=? AND input_json=? AND status IN ('queued','running')
                ORDER BY created_at DESC LIMIT 1''',(task,payload)).fetchone()
            if active:return dict(job_id=active['id'],status=active['status'],reused=True)
            if task=='build':
                latest=db.execute('''SELECT id,status FROM retrieval_jobs
                    WHERE task=? AND input_json=? AND status='done'
                    ORDER BY created_at DESC LIMIT 1''',(task,payload)).fetchone()
                if latest and self.status()['status']=='ready':
                    return dict(job_id=latest['id'],status='done',reused=True)
        jid=uuid4().hex;stamp=datetime.now(timezone.utc).isoformat()
        with self.index.db() as db:db.execute('INSERT INTO retrieval_jobs(id,task,status,stage,input_json,created_at,updated_at) VALUES(?,?,\'queued\',\'等待执行\',?,?,?)',(jid,task,payload,stamp,stamp))
        self.futures[jid]=self.executor.submit(self.execute,jid);return dict(job_id=jid,status='queued')

    def job(self,jid):
        with self.index.db() as db:row=db.execute('SELECT * FROM retrieval_jobs WHERE id=?',(jid,)).fetchone()
        if row is None:raise LookupError('向量任务不存在')
        obj=dict(row);obj['input']=json.loads(obj.pop('input_json'));raw=obj.pop('result_json');obj['result']=json.loads(raw) if raw else None
        return obj

    def task_history(self, limit=100):
        limit=-1 if limit is None else limit
        with self.index.db() as db:
            rows=db.execute('SELECT id,task,status,stage,error,created_at,updated_at FROM retrieval_jobs ORDER BY created_at DESC LIMIT ?', (limit,)).fetchall()
        return [dict(row,kind='index',label='更新参考索引' if row['task']=='build' else '参考内容检索',object_id='',detail='') for row in rows]

    def execute(self,jid):
        def update(status,stage,result=None,error=None):
            with self.index.db() as db:db.execute('UPDATE retrieval_jobs SET status=?,stage=?,result_json=?,error=?,updated_at=? WHERE id=?',
                (status,stage,canonical(result) if result is not None else None,error,datetime.now(timezone.utc).isoformat(),jid))
        try:
            update('running','生成或查询真实向量');job=self.job(jid)
            result=self.build_reference_index(lambda stage:update('running',stage)) if job['task']=='build' else self.search_reference_experiences(job['input']['queries'],self.reference.llm.get())
            update('done','完成',result)
        except Exception as error:update('failed','向量任务失败',error=str(error).splitlines()[0][:350])

    def close(self):self.executor.shutdown(wait=True)
