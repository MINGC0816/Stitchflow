"""Production reverse-intent generation, cached observations and publication."""
import json
import threading
from pathlib import Path

from app.paths import PROMPTS_DIR
from app.production.production_store import uid,now,dumps
from app.production.production_media import fingerprint
from app.production import production_content_v2 as schema
from app.reference_av.reference_experiences_v2 import digest,image_hashes
from app.shared import video_evidence_v2 as media
from app.shared.embedding_v2 import EmbeddingSettings,EmbeddingClient,model_identity
from app.shared.vector_index_v2 import VectorIndex,documents_hash,IndexPendingError
from app.shared.visual_model import v2_model_snapshot
from app.shared.whole_video_v2 import call_complete,invalidate
from app.production.production_intents import VERSION as INTENT_VERSION, experience_input

KINDS=('raw_usage','raw_visual')


class RawAnalysisV2:
    def __init__(self,owner,retrieval=None):
        self.owner=owner;self.production=owner.production;self.store=owner.store;self.root=owner.root;self.retrieval=retrieval
        data=self.production.root.parent
        self.client=retrieval.client if retrieval else EmbeddingClient(EmbeddingSettings(data/'video_match_v2_settings.db'),data/'video_match_v2/raw_embedding_calls')
        self.index=retrieval.index if retrieval else VectorIndex(data/'video_match_v2_vectors.db')
        self.index_lock=threading.RLock()
        self._job_cache_lock=threading.Lock()
        self._job_cache={}

    def submit(self,rid):
        future=self.owner.executor.submit(self.owner.execute,rid);self.owner.futures[rid]=future

    def prompt_hashes(self):
        return {name:digest((PROMPTS_DIR/'video_match_v2'/name).read_text(encoding='utf8')) for name in ('raw_visual_query.md','raw_usage.md','raw_usage_direct.md')}

    def enqueue(self,asset_id,force=False,use_references=True,enabled_indexes=KINDS):
        if type(force) is not bool or type(use_references) is not bool:raise ValueError('force/use_references须为布尔')
        if not isinstance(enabled_indexes,(list,tuple)) or not enabled_indexes or len(set(enabled_indexes))!=len(enabled_indexes) or set(enabled_indexes)-set(KINDS):raise ValueError('至少显式启用一种Raw索引方向')
        with self.owner.lock:
            asset=self.production.asset(asset_id)
            if asset['status']!='ready':raise ValueError('Raw源文件不可用')
            model=self.owner.llm.get()
            if not model.get('has_api_key'):raise ValueError('请先配置chat模型')
            source=fingerprint(self.production.path(asset['path']))
            snapshot=self.retrieval.production_snapshot() if use_references and self.retrieval else None
            refs=snapshot['documents'] if snapshot else []
            inputs=dict(version=schema.VERSION,knowledge_version=INTENT_VERSION,source_sha256=source,model=v2_model_snapshot(model),
                        prompts=self.prompt_hashes(),preprocess=media.settings({}),use_references=use_references,
                        reference_snapshot_hash=documents_hash(refs) if use_references else None,
                        reference_generation_id=snapshot['generation_id'] if snapshot else None,
                        reference_embedding_identity=model_identity(snapshot['embedding_model']) if refs else None,
                        reference_count=len(refs),enabled_indexes=sorted(enabled_indexes))
            key=digest(inputs)
            with self.store.connect() as db:
                rows=db.execute('SELECT id FROM production_visual_runs WHERE asset_id=? AND fingerprint=? AND version=? ORDER BY created_at DESC,rowid DESC',(asset_id,source,schema.VERSION)).fetchall()
            for row in rows:
                old=self.owner.get(row['id'])
                if old['result'].get('input_key')!=key:continue
                if not force and old['status']=='done' and model_identity(old['result'].get('index_model',self.client.snapshot()))!=model_identity(self.client.snapshot()):
                    return self.retry_index(old['id'])
                if old['status'] in ('queued','running','index_pending') or (not force and old['status']=='done'):
                    return dict(analysis_id=old['id'],asset_id=asset_id,reused=True)
                if not force and old['status'] in ('failed','interrupted','index_pending','index_failed'):
                    self.owner.update(old['id'],'queued','等待恢复V2分析')
                    self.submit(old['id'])
                    return dict(analysis_id=old['id'],asset_id=asset_id,reused=True)
            rid=uid();stamp=now();body=dict(version=schema.VERSION,knowledge_version=INTENT_VERSION,
                input=inputs,input_key=key,reference_snapshot=snapshot,clips=[],calls=[],index_status='not_started')
            with self.store.connect(True) as db:
                db.execute('''INSERT INTO production_visual_runs(id,asset_id,fingerprint,version,model_json,status,stage,body,error,created_at,updated_at)
                    VALUES(?,?,?,?,?,'queued','等待V2完整Raw分析',?,NULL,?,?)''',(rid,asset_id,source,schema.VERSION,dumps(model),dumps(body),stamp,stamp))
            self.submit(rid)
            return dict(analysis_id=rid,asset_id=asset_id,reused=False)

    def check_source(self,job,body,check_dependencies=True):
        asset=self.production.asset(job['asset_id']);path=self.production.path(asset['path'])
        if asset['status']!='ready' or fingerprint(path)!=job['fingerprint']:raise ValueError('Raw源文件已变化')
        if check_dependencies:
            if v2_model_snapshot(self.owner.llm.get())!=body['input']['model'] or self.prompt_hashes()!=body['input']['prompts']:raise ValueError('模型/提示词变化，请新建分析')
            if body['input']['reference_count']:
                snapshot=body['reference_snapshot']
                if (documents_hash(snapshot['documents'])!=body['input']['reference_snapshot_hash'] or
                        snapshot['generation_id']!=body['input']['reference_generation_id']):
                    raise ValueError('本次参考经验快照已变化')
            expected_embedding=body['input'].get('reference_embedding_identity')
            if expected_embedding and model_identity(self.retrieval.client.snapshot())!=expected_embedding:raise ValueError('参考Embedding配置变化，请新建分析')
        return asset,path

    def evidence(self,body):
        saved=body['preprocess'];folder=(self.root/saved['directory']).resolve()
        if not folder.is_relative_to(self.root.resolve()):raise ValueError('Raw证据路径无效')
        manifest=json.loads((folder/'manifest.json').read_text(encoding='utf8'))
        if (manifest.get('source_sha256')!=body['input']['source_sha256'] or manifest.get('run_id')!=saved['run_id']
                or digest(manifest)!=saved['manifest_hash'] or image_hashes(manifest,folder)!=saved['image_hashes']):raise ValueError('Raw帧清单、来源或图片变化')
        return manifest,folder

    def prepare(self,job,body,path):
        if body.get('preprocess'):return self.evidence(body)
        evidence_key=digest(dict(source=job['fingerprint'],preprocess=body['input']['preprocess']))
        query_key=digest(dict(source=job['fingerprint'],model=body['input']['model'],prompt=body['input']['prompts']['raw_visual_query.md'],preprocess=body['input']['preprocess']))
        body.update(evidence_key=evidence_key,query_key=query_key)
        with self.store.connect() as db:
            rows=db.execute('SELECT id FROM production_visual_runs WHERE asset_id=? AND fingerprint=? AND version=? AND id<>? ORDER BY created_at DESC,rowid DESC',(job['asset_id'],job['fingerprint'],schema.VERSION,job['id'])).fetchall()
        reused=None
        for row in rows:
            prior=self.owner.get(row['id'])['result']
            prior_key=prior.get('evidence_key')
            if prior_key==evidence_key and prior.get('preprocess'):
                try:manifest,folder=self.evidence(prior)
                except (OSError,ValueError,KeyError):continue
                if reused is None:reused=(prior,row['id'],manifest,folder)
                if prior.get('query_key')==query_key and prior.get('query_step'):
                    body.update(preprocess=prior['preprocess'],preprocess_reused_from=row['id'],
                                query_step=prior['query_step'],query_reused_from=row['id'])
                    return manifest,folder
        if reused is not None:
            prior,rid,manifest,folder=reused
            body.update(preprocess=prior['preprocess'],preprocess_reused_from=rid)
            return manifest,folder
        folder=self.root/job['id']/('evidence-'+uid()[:8])/media.VERSION
        manifest=media.preprocess(path,job['asset_id'],job['id'],folder)
        if manifest['source_sha256']!=job['fingerprint']:raise ValueError('预处理源指纹变化')
        body.update(preprocess=dict(directory=folder.relative_to(self.root).as_posix(),run_id=manifest['run_id'],
                                   manifest_hash=digest(manifest),image_hashes=image_hashes(manifest,folder)),query_key=query_key)
        return manifest,folder

    def execute(self,rid):
        job=self.owner.get(rid);body=job['result']
        self.owner.update(rid,'running','V2读取完整Raw证据')
        try:
            # Stored formal output can be indexed again without any model call.
            if body.get('formal_result') is not None:
                self.check_source(job,body,False);self.evidence(body);self.save_formal(job,body);self.publish_indexes(job,body);return
            asset,path=self.check_source(job,body)
            manifest,folder=self.prepare(job,body,path);self.owner.update(rid,'running','V2准备完整图片',body)
            records=self.root/rid/'calls';mode='references' if body['input']['use_references'] and body['input']['reference_count'] else 'direct'
            body['actual_mode']=mode
            if mode=='references':
                if not body.get('query_step'):
                    raw,metrics,sampling,frames=call_complete(self.owner.llm,'v2.raw.query',(PROMPTS_DIR/'video_match_v2/raw_visual_query.md').read_text(encoding='utf8'),manifest,folder,job['model'],{},records)
                    try:parsed=schema.parse_queries(raw,manifest,frames)
                    except Exception:invalidate(records,metrics[-1]);raise
                    body['query_step']=dict(result=parsed,sampling=sampling,calls=metrics);body['calls'].extend(metrics)
                    self.owner.update(rid,'running','V2视觉Query完成',body)
                if 'reference_result' not in body:
                    self.owner.update(rid,'running','召回可迁移配画经验',body)
                    queries=[{k:q[k] for k in ('query_id','start_frame_id','end_frame_id','visual_query')} for q in body['query_step']['result']['queries']]
                    body['reference_result']=self.retrieval.recall_for_production(queries,body['reference_snapshot'])
                    self.owner.update(rid,'running','V2参考检索完成',body)
            retrieval=body.get('reference_result',dict(matches=[],experiences=[]))
            if mode=='references' and not retrieval['experiences']:body['actual_mode']='references_no_matches'
            initial=body.get('query_step',{}).get('result',{}) if mode=='references' else {}
            body['initial_quality_observations']=initial.get('quality_observations',[])
            data=dict(queries=initial.get('queries',[]),
                      quality_observations=initial.get('quality_observations',[]),
                      reference_matches=retrieval['matches'],experiences=[experience_input(e) for e in retrieval['experiences']])
            prompt='raw_usage.md' if mode=='references' else 'raw_usage_direct.md'
            self.owner.update(rid,'running','反写可承接的文案意图与配画方法',body)
            raw,metrics,sampling,frames=call_complete(self.owner.llm,'v2.raw.usage' if mode=='references' else 'v2.raw.direct',
                (PROMPTS_DIR/'video_match_v2'/prompt).read_text(encoding='utf8'),manifest,folder,job['model'],data,records)
            try:parsed=schema.parse_usage(raw,manifest,frames,rid,job['asset_id'],retrieval,data['queries'])
            except Exception:invalidate(records,metrics[-1]);raise
            self.check_source(job,body);self.evidence(body)
            body.update(formal_result=parsed,clips=parsed['clips'],quality_observations=parsed['quality_observations'],
                        cleanup=parsed['cleanup'],sampling=sampling)
            body['calls'].extend(metrics);body['index_status']='pending'
            self.save_formal(job,body)
            self.publish_indexes(job,body)
        except Exception as error:
            state='index_failed' if body.get('formal_result') is not None else 'failed'
            if state=='index_failed':body['index_status']='failed'
            self.owner.update(rid,state,'V2索引失败（可只重试索引）' if state=='index_failed' else 'V2分析失败',body,error=str(error).splitlines()[0][:400])

    def save_formal(self,job,body):
        with self.store.connect(True) as db:
            for clip in body['clips']:
                db.execute('INSERT OR REPLACE INTO production_visual_clips(analysis_id,clip_id,asset_id,start_ms,end_ms,body) VALUES(?,?,?,?,?,?)',
                    (job['id'],clip['clip_id'],job['asset_id'],clip['start_ms'],clip['end_ms'],dumps(clip)))
            db.execute("UPDATE production_visual_runs SET status='index_pending',stage='V2分析已保存，等待双索引',body=?,error=NULL,updated_at=? WHERE id=?",(dumps(body),now(),job['id']))

    def _done_signature(self):
        with self.store.connect() as db:
            rows=db.execute("SELECT id,asset_id,updated_at FROM production_visual_runs WHERE version=? AND status='done' ORDER BY created_at DESC,rowid DESC",(schema.VERSION,)).fetchall()
        return tuple((r['id'],r['asset_id'],r['updated_at']) for r in rows)

    def _cached_job(self,rid,updated_at):
        key=(rid,updated_at)
        with self._job_cache_lock:
            hit=self._job_cache.get(key)
        if hit is not None:
            return hit
        job=self.owner.get(rid)
        # Keep a compact copy without multi-MB reference_snapshot/calls blobs so caching ~300 runs uses tiny RAM.
        res=job.get('result') or {}
        compact_res={k:res[k] for k in ('input','clips','quality_observations','preprocess','reference_result') if k in res}
        compact=dict(job,result=compact_res)
        with self._job_cache_lock:
            if len(self._job_cache)>1024:
                self._job_cache.clear()
            self._job_cache[key]=compact
        return compact

    def selected(self,asset_ids=None,include=None):
        with self.store.connect() as db:
            rows=db.execute("SELECT id,asset_id,updated_at FROM production_visual_runs WHERE version=? AND status='done' ORDER BY created_at DESC,rowid DESC",(schema.VERSION,)).fetchall()
        chosen={}
        if include:chosen[include['asset_id']]=include
        allowed=set(asset_ids) if asset_ids is not None else None
        for row in rows:
            if row['asset_id'] in chosen or allowed is not None and row['asset_id'] not in allowed:continue
            job=self._cached_job(row['id'],row['updated_at'])
            try:self.check_source(job,job['result'],False)
            except (ValueError,LookupError,OSError):continue
            chosen[row['asset_id']]=job
        if allowed is not None:chosen={aid:j for aid,j in chosen.items() if aid in allowed}
        return chosen

    def documents(self,kind,include=None,*,selected=None):
        output=[]
        chosen=self.selected(include=include) if selected is None else selected
        for aid,job in sorted(chosen.items()):
            if kind not in job['result']['input']['enabled_indexes']:continue
            for clip in self.projected_clips(job):
                cid=job['id']+':'+clip['clip_id']
                meta=dict(clip,id=cid,fingerprint=job['fingerprint'],version=schema.VERSION,
                          quality_observations=job['result'].get('quality_observations',[]))
                if kind=='raw_visual':entries=[(cid,clip['visual_content'],meta)]
                else:entries=[(cid+':'+u['use_id'],u['content'],dict(meta,matching_use=u)) for u in clip['suitable_contents']]
                for docid,text,metadata in entries:
                    output.append(dict(document_id=docid,source_run_id=job['id'],asset_or_video_id=aid,clip_or_case_id=clip['clip_id'],text=text,metadata=metadata))
        return output

    def projected_clips(self,job):
        clips=job['result']['clips']
        if not clips:return []
        duration=next((c['source_duration_ms'] for c in clips if 'source_duration_ms' in c),None)
        if duration is None:duration=self.evidence(job['result'])[0]['duration_ms']
        return [dict(c,source_duration_ms=duration) for c in clips]

    def publish_indexes(self,job,body):
        with self.index_lock:
            self.check_source(job,body,False);self.evidence(body)
            provisional=dict(job,result=body);config=self.client.snapshot();bundle={};states={}
            self.owner.update(job['id'],'index_pending','V2构建Raw双索引',body)
            # Even an explicitly disabled direction publishes its remaining corpus, removing old entries for this asset.
            kinds=set(KINDS)
            done_sig=self._done_signature()
            selected_jobs=self.selected(include=provisional)
            docs_by_kind={kind:self.documents(kind,provisional,selected=selected_jobs) for kind in sorted(kinds)}
            hashes_by_kind={kind:documents_hash(docs_by_kind[kind]) for kind in sorted(kinds)}

            def _check_kind_hash(k):
                if self._done_signature()==done_sig:
                    self.check_source(job,body,False)
                    return hashes_by_kind[k]
                return documents_hash(self.documents(k,provisional))

            for kind in sorted(kinds):
                docs=docs_by_kind[kind]
                states[kind]=self.index.build(kind,docs,self.client,activate=False,
                    source_check=lambda k=kind:_check_kind_hash(k))
                bundle[kind]=states[kind]['generation_id']
            if self.client.snapshot()!=config:raise ValueError('索引构建期间Embedding配置变化')
            self.check_source(job,body,False);self.evidence(body)
            for kind in kinds:
                if states[kind]['source_snapshot_hash']!=_check_kind_hash(kind):raise ValueError('双索引发布前源快照变化')
            from app.production.production_visual_layout import rebuild
            body['visual_layout']=rebuild(self.root,self.store,self.index.path,include=provisional,generation_id=bundle['raw_visual'])
            self.index.activate_bundle(bundle)
            body.update(index_status='ready',index_generations=bundle,index_model=config,index_builds=states)
            self.owner.update(job['id'],'done','V2可检索',body)

    def retry_index(self,rid):
        with self.owner.lock:
            job=self.owner.get(rid)
            if job['version']!=schema.VERSION or job['result'].get('formal_result') is None:raise ValueError('该任务尚无可独立索引的V2分析')
            if job['status'] in ('queued','running','index_pending'):return dict(analysis_id=rid,reused=True)
            self.check_source(job,job['result'],False);self.evidence(job['result'])
            self.owner.update(rid,'queued','等待仅重建索引')
            self.submit(rid)
            return dict(analysis_id=rid,reused=True)

    def clips(self,asset_ids):
        from app.production.production_visual_layout import load,projection
        output=[];layout=load(self.root)
        for aid,job in self.selected(asset_ids).items():
            asset=self.production.asset(aid)
            experiences=job['result'].get('reference_result',{}).get('experiences',[])
            for c in self.projected_clips(job):
                local_id=c['clip_id'];c=projection(dict(c,clip_id=job['id']+':'+local_id),layout);c['clip_id']=local_id
                output.append(dict(c,id=job['id']+':'+c['clip_id'],fingerprint=job['fingerprint'],asset_name=asset['name'],
                    quality_observations=job['result'].get('quality_observations',[]),index_status='ready',
                    experiences=[dict(e,id=e['global_id']) for e in experiences if e['global_id'] in {r for u in c['suitable_contents'] for r in u['experience_ids']}]))
        return output

    def search(self,queries,kind='raw_usage',asset_ids=None,limit=30):
        if kind not in KINDS or not isinstance(queries,list) or not 1<=len(queries)<=100 or any(not isinstance(q,str) or not q.strip() for q in queries):raise ValueError('Raw检索Query或kind无效')
        if asset_ids is not None and (not isinstance(asset_ids,list) or len(set(asset_ids))!=len(asset_ids) or any(not isinstance(i,str) for i in asset_ids)):raise ValueError('Raw素材范围无效')
        docs=self.documents(kind);config=self.client.snapshot()
        if not docs:
            if self.index.active(kind):self.index.checked_generation(kind,docs,config)
            return [[] for _ in queries]
        self.index.checked_generation(kind,docs,config)
        from app.production.material_catalog import clip_reviews, overlay
        with self.store.connect() as db:
            reviews = clip_reviews(db)
        by_id = {d['document_id']: reviews.get((d['source_run_id'], d['clip_or_case_id']))
                 for d in docs if asset_ids is None or d['asset_or_video_id'] in asset_ids}
        allowed = [key for key, review in by_id.items() if not review or review['status'] != 'excluded']
        if not allowed:return [[] for _ in queries]
        vectors=self.client.embed(queries,query=True,snapshot=config)
        rows=self.index.search(kind,vectors,docs,config,limit,allowed_document_ids=allowed)
        if documents_hash(self.documents(kind))!=documents_hash(docs):raise IndexPendingError('检索期间Raw源变化，待更新')
        for result in rows:
            for item in result:
                item['metadata'] = overlay(item['metadata'], by_id[item['document_id']])
        return rows
