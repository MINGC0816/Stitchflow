"""Reference-library integration; reads legacy source DB without writing to it."""
import hashlib
import json
import shutil
import sqlite3
import time
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import app.reference_av.reference_av_media as media
from app.reference_av.reference_av_alignment import align, transcript_intervals
from app.reference_av.reference_av_store import ReferenceAVStore
from app.reference_av import reference_experiences as learning
from app.reference_av import reference_av_visual as visual
from app.production.production_media import probe
from app.shared import video_evidence_v2 as evidence_v2
from app.reference_av import reference_experiences_v2 as learning_v2
from app.shared.visual_model import v2_model_snapshot


def file_signature(path):
    st=path.stat()
    return {'size':st.st_size,'mtime_ns':st.st_mtime_ns}


def sha256(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''): h.update(chunk)
    return h.hexdigest()


class ReferenceAVService:
    def __init__(self,data,llm=None):
        self.llm=llm
        self.data=Path(data).resolve()
        self.root=self.data/'reference_av'; self.root.mkdir(parents=True,exist_ok=True)
        self.store=ReferenceAVStore(self.data/'reference_av.db')
        self.store.recover()
        # Independent reference videos do not share mutable analysis state;
        # the user-facing batch endpoint can therefore process them in
        # parallel.  Each result is still committed transactionally.
        self.executor=ThreadPoolExecutor(max_workers=4,thread_name_prefix='reference-av')
        # Two concurrent multimodal learning requests preserve parallelism
        # without saturating the configured provider connection pool.
        self.learning_executor=ThreadPoolExecutor(max_workers=2,thread_name_prefix='reference-av-learning')
        self.visual_executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='reference-av-visual')
        # A batch coordinator waits on child futures, so it must not occupy
        # the same single-worker queues used by actual media/model work.
        self.batch_executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='reference-av-batch')
        self.futures={}; self.learning_futures={}; self.visual_futures={}; self.batch_futures={}

    def source_db(self):
        db=sqlite3.connect((self.data/'collections.db').as_uri()+'?mode=ro',uri=True,timeout=15)
        db.row_factory=sqlite3.Row
        return db

    def source(self,video_id):
        with closing(self.source_db()) as db:
            db.execute('BEGIN')
            row=db.execute('''SELECT v.video_id,v.title,v.author,a.file_path FROM videos v
                     JOIN media_assets a ON a.video_id=v.video_id WHERE v.video_id=?''',(video_id,)).fetchone()
            if row is None: raise LookupError('参考视频不存在或尚未下载')
            source=dict(row)
            t=db.execute('SELECT * FROM transcripts WHERE video_id=?',(video_id,)).fetchone()
            transcript=dict(t) if t else None
            if transcript:
                transcript['segments']=[dict(r) for r in db.execute('SELECT seq,start,end,raw_text,corrected_text FROM transcript_segments WHERE video_id=? ORDER BY seq',(video_id,))]
        path=self.safe_path(source['file_path'])
        sig=file_signature(path)
        return source,transcript,path,sig

    def safe_path(self,relative):
        path=(self.data/relative).resolve()
        if not path.is_relative_to(self.data) or not path.is_file() or path.suffix.lower() not in ('.mp4','.mov','.m4v','.webm','.mkv'):
            raise LookupError('本地参考视频文件不存在或路径不合法')
        if path.is_relative_to(self.root): raise LookupError('无效参考视频路径')
        return path

    def _reference_rows(self, q='', status='', page=None, limit=30):
        if status not in ('', 'pending', 'active', 'done', 'failed', 'unavailable',
                          'learning_pending','learning_active','learning_done','learning_failed'):
            raise ValueError('预处理状态筛选无效')
        with closing(self.source_db()) as db:
            term='%'+q+'%'
            condition='WHERE (v.title LIKE ? OR v.video_id LIKE ? OR v.author LIKE ?)'
            base=' FROM videos v JOIN media_assets a ON a.video_id=v.video_id LEFT JOIN transcripts t ON t.video_id=v.video_id '
            params=(term,term,term)
            total=db.execute('SELECT COUNT(*)'+base+condition,params).fetchone()[0]
            sql='SELECT v.video_id,v.title,v.author,a.file_path,t.status AS transcript_status'+base+condition+' ORDER BY v.last_seen_at DESC,v.video_id'
            if page is not None and not status:
                sql+=' LIMIT ? OFFSET ?'; params+= (limit,(page-1)*limit)
            rows=[dict(r) for r in db.execute(sql,params)]
        latest={}
        for i in range(0,len(rows),500):
            latest.update(self.store.latest([r['video_id'] for r in rows[i:i+500]]))
        learning={};preprocess_ids=[job['run_id'] for job in latest.values()]
        for i in range(0,len(preprocess_ids),500):
            learning.update(self.store.latest_learning(preprocess_ids[i:i+500]))
        result=[]
        for r in rows:
            try: self.safe_path(r.pop('file_path')); r['available']=True
            except LookupError: r['available']=False
            r['latest']=latest.get(r['video_id'])
            job=r['latest']
            if job and job['status']=='done':
                try: job['stale']=bool(self.detail(job['run_id']).get('stale'))
                except (LookupError,OSError): job['stale']=True
            kind=('unavailable' if not r['available'] else 'active' if job and job['status'] in ('queued','running') else 'done' if job and job['status']=='done' and not job.get('stale') else 'failed' if job and job['status'] in ('failed','interrupted') else 'pending')
            r['learning']=learning.get(job['run_id']) if job else None
            learned=r['learning']
            r['learning_status']=('pending' if not learned or job.get('stale') else
                'active' if learned['status'] in ('queued','running') else
                'done' if learned['status']=='done' else 'failed')
            if not status or status==kind or status=='learning_'+r['learning_status']:result.append(r)
        if status:
            total=len(result)
            if page is not None: result=result[(page-1)*limit:page*limit]
        return result,total

    def videos(self,q='',page=1,status='',page_size=30):
        page=max(1,int(page));page_size=int(page_size)
        if page_size not in (10,20,30,50):raise ValueError('每页支持 10/20/30/50 条')
        all_rows,library_total=self._reference_rows()
        statistics=dict(total=library_total,done=0,active=0,pending=0,failed=0)
        for row in all_rows:statistics[row['learning_status']]+=1
        if q or status:rows,total=self._reference_rows(q,status,page,page_size)
        else:rows,total=all_rows[(page-1)*page_size:page*page_size],library_total
        return {'items':rows,'total':total,'page':page,'page_size':page_size,
                'total_pages':max(1,(total+page_size-1)//page_size),'statistics':statistics}

    def available_video_ids(self,q='',status=''):
        if status:
            rows,_=self._reference_rows(q,status)
            return [r['video_id'] for r in rows if r['available']]
        with closing(self.source_db()) as db:
            term='%'+q+'%'
            rows=db.execute('''SELECT v.video_id,a.file_path FROM videos v
                JOIN media_assets a ON a.video_id=v.video_id
                WHERE (v.title LIKE ? OR v.video_id LIKE ? OR v.author LIKE ?)
                ORDER BY v.last_seen_at DESC,v.video_id''',(term,term,term))
            result=[]
            for row in rows:
                try:self.safe_path(row['file_path']); result.append(row['video_id'])
                except LookupError:continue
            return result

    def enqueue(self,video_id,config,parent=None,cuts=None):
        self.source(video_id)
        # A normal preprocess click is idempotent. Only an explicit revision
        # (parent/cuts), stale source, or changed configuration creates a run.
        if parent is None and cuts is None:
            latest=self.store.latest([video_id]).get(video_id)
            if latest and latest['status']=='done':
                current=self.detail(latest['run_id'])
                if not current.get('stale') and current.get('config')==config:
                    return {'run_id':latest['run_id'],'video_id':video_id,'reused':True}
        rid,reused=self.store.create(video_id,config,parent,cuts)
        if not reused:
            self.futures[rid]=self.executor.submit(self.execute,rid)
        return {'run_id':rid,'video_id':video_id,'reused':reused}

    def retry(self,rid):
        old=self.store.get(rid)
        if old['status'] in ('queued','running'): return {'run_id':rid,'video_id':old['video_id'],'reused':True}
        # Retrying an edited run preserves its explicit boundaries and checks its parent.
        return self.enqueue(old['video_id'],old['config'],old['parent_id'] if old['cuts'] is not None else rid,old['cuts'])

    def revise(self,rid,cuts):
        old=self.detail(rid)
        if old['status']!='done' or old.get('stale'): raise ValueError('仅可修正未过期的已完成分析')
        directory=self.root/rid
        if old['config'].get('version') == evidence_v2.VERSION: directory=directory/evidence_v2.VERSION
        index=json.loads((directory/'frame_index.json').read_text(encoding='utf-8'))
        cuts=media.snap_cuts(cuts,index,old['result']['metadata']['duration_ms'])
        return self.enqueue(old['video_id'],old['config'],rid,cuts)

    def detail(self,rid):
        row=self.store.get(rid)
        if row['status']=='done':
            try:
                source,transcript,path,sig=self.source(row['video_id'])
                snap=row['snapshot']
                same_path=source['file_path']==snap['source']['file_path']
                same_sig=sig==snap['signature']
                same_size=sig.get('size')==(snap.get('signature') or {}).get('size')
                if not same_path or (not same_sig and not same_size):
                    row['stale_media']=True
                elif row['config'].get('version') == evidence_v2.VERSION or not same_sig:
                    key=(str(path),sig.get('size'),sig.get('mtime_ns'))
                    cache=getattr(self,'_sha_cache',None)
                    if cache is None: cache=self._sha_cache={}
                    digest=cache.get(key)
                    if digest is None:
                        digest=sha256(path)
                        cache[key]=digest
                    row['stale_media']=digest!=snap.get('sha256')
                else:
                    row['stale_media']=False
                row['stale_transcript']=transcript!=snap['transcript']
                row['stale']=row['stale_media'] or row['stale_transcript']
            except (LookupError,OSError):
                row['stale']=row['stale_media']=True
            # Do not expose arbitrary filesystem paths; only library identifiers.
            row['snapshot']={k:v for k,v in row['snapshot'].items() if k!='transcript'}
            row['snapshot']['source'].pop('file_path',None)
        return row

    def execute(self,rid):
        self.store.update(rid,'running','读取参考视频与转写快照')
        out=self.root/rid
        try:
            job=self.store.get(rid)
            source,t,path,sig=self.source(job['video_id'])
            digest=sha256(path)
            if job['config'].get('version') == evidence_v2.VERSION:
                self.execute_v2(rid,job,source,t,path,sig,digest)
                return
            if job['cuts'] is not None:
                parent=self.store.get(job['parent_id'])
                if parent['snapshot']['sha256']!=digest or parent['snapshot']['transcript']!=t:
                    raise ValueError('参考视频或转写已经变化，请先重新预处理再修正镜头')
            out.mkdir(exist_ok=False)
            metadata=probe(path)
            self.store.update(rid,'running','解码真实帧时间戳与画面变化')
            frames=media.scan(path)
            duration=max(metadata['duration_ms'],frames[-1]['timestamp_ms']+1)
            metadata['duration_ms']=duration
            (out/'frame_index.json').write_text(json.dumps(frames,ensure_ascii=False),encoding='utf-8')
            if job['cuts'] is not None:
                cuts=media.snap_cuts(job['cuts'],frames,duration); detector='manual'; warnings=[]
            else:
                cuts,detector,warnings=media.detect(path,frames,duration,job['config'])
            self.store.update(rid,'running','生成镜头和真实证据图片')
            shots,samples=media.make_shots(frames,duration,cuts,job['config'])
            media.extract(path,samples,out/'frames')
            sheets=media.contact_sheet(samples,out/'frames',out)
            self.store.update(rid,'running','计算音画区间重叠并保存')
            valid=bool(t and t['media_path']==source['file_path'] and t['media_size']==sig['size'] and t['media_mtime_ns']==sig['mtime_ns'])
            segments,transcript_status,notes=transcript_intervals(t,duration,valid)
            matches=align(shots,segments)
            source2,t2,path2,sig2=self.source(job['video_id'])
            if path2!=path or sig2!=sig or sha256(path)!=digest or t2!=t:
                raise ValueError('处理期间视频或转写发生变化，请重新执行')
            snapshot=dict(source=source,transcript=t,signature=sig,sha256=digest)
            result=dict(metadata=metadata,detector=detector,warnings=warnings+notes,transcript_status=transcript_status,
                        segments=segments,contact_sheets=sheets,decoded_frames=len(frames),shot_count=len(shots),frame_count=len(samples),algorithm_version='stage07.1')
            (out/'manifest.json').write_text(json.dumps(dict(result=result,shots=shots,frames=samples,alignments=matches,source_sha256=digest),ensure_ascii=False,indent=2),encoding='utf-8')
            self.store.finish(rid,snapshot,result,shots,samples,matches)
        except Exception as e:
            self.store.update(rid,'failed','预处理失败',str(e)[:1800])

    def execute_v2(self,rid,job,source,t,path,sig,digest):
        if job['cuts'] is not None:
            parent=self.store.get(job['parent_id'])
            if parent['snapshot']['sha256']!=digest or parent['snapshot']['transcript']!=t:
                raise ValueError('参考视频或转写已经变化，请重新预处理')
        valid=bool(t and t['media_path']==source['file_path'] and t['media_size']==sig['size'] and t['media_mtime_ns']==sig['mtime_ns'])
        duration=probe(path)['duration_ms']
        segments,status,notes=transcript_intervals(t,duration,valid,strict=True)
        folder=self.root/rid/evidence_v2.VERSION
        self.store.update(rid,'running','V2解码、保留首尾/突变/转写边界帧')
        manifest=evidence_v2.preprocess(path,job['video_id'],rid,folder,segments=segments,
                                       config=job['config'],manual_cuts=job['cuts'])
        source2,t2,path2,sig2=self.source(job['video_id'])
        if path2!=path or sig2!=sig or sha256(path)!=digest or t2!=t or manifest['source_sha256']!=digest:
            raise ValueError('处理期间视频或转写变化，请重新执行')
        segments=manifest['segments']
        notes += [m['segment_id']+'：'+m['reason'] for m in manifest['missing_asr_frames']]
        if manifest['missing_asr_frames'] and status=='done': status='partial'
        result=dict(metadata=manifest['metadata'],detector='ffmpeg',warnings=notes,
                    transcript_status=status,segments=segments,contact_sheets=[],
                    decoded_frames=len(manifest['decoded_index']),shot_count=len(manifest['shots']),
                    frame_count=len(manifest['frames']),algorithm_version=evidence_v2.VERSION,
                    evidence_directory=evidence_v2.VERSION,
                    missing_asr_frames=manifest['missing_asr_frames'])
        snapshot=dict(source=source,transcript=t,signature=sig,sha256=digest)
        self.store.finish(rid,snapshot,result,manifest['shots'],manifest['frames'],
                          align(manifest['shots'],segments),evidence={k:v for k,v in manifest.items() if k!='decoded_index'})

    def start_learning(self,preprocess_id):
        if self.store.get(preprocess_id)['config'].get('version') == evidence_v2.VERSION:
            return self.start_learning_v2(preprocess_id)
        row=self.detail(preprocess_id)
        if row['status']!='done':raise ValueError('请先完成第07阶段真实视频预处理')
        if row.get('stale'):raise ValueError('参考视频或口播已变化，请先重新预处理')
        learning.learning_units(row)
        if self.llm is None:raise ValueError('未设置统一GPT服务')
        config=self.llm.get()
        if not config.get('has_api_key'):raise ValueError('请先在统一GPT设置中配置API Key')
        lid,reused=self.store.learning_create(preprocess_id,row['video_id'],config['model'],learning.PROMPT_VERSION)
        if not reused:self.learning_futures[lid]=self.learning_executor.submit(self.execute_learning,lid)
        return {'learning_id':lid,'preprocess_id':preprocess_id,'reused':reused}

    def execute_learning(self,lid):
        self.store.learning_update(lid,'running','核验来源和准备真实证据帧')
        try:
            job=self.store.learning_get(lid)
            if job['prompt_version']==learning_v2.VERSION:
                self.execute_learning_v2(job)
                return
            row=self.detail(job['preprocess_id'])
            if row['status']!='done' or row.get('stale'):
                raise ValueError('参考视频或转写已变化，请重新预处理')
            if self.llm is None or self.llm.get()['model']!=job['model_name']:
                raise ValueError('统一GPT模型配置已变化，请重新发起学习')
            source,transcript,path,sig=self.source(row['video_id'])
            if sha256(path)!=self.store.get(job['preprocess_id'])['snapshot']['sha256']:
                raise ValueError('视频内容与预处理快照不符')
            self.store.learning_update(lid,'running','进行一次多模态视觉与音画联合分析')
            visuals,cases,nimages=learning.analyze(self.llm,source,row,self.root/job['preprocess_id']/'frames',
                lambda i,n:self.store.learning_update(lid,'running',f'学习已有口播对应的配画经验 {i}/{n}'))
            after=self.detail(job['preprocess_id'])
            if after.get('stale') or sha256(path)!=self.store.get(job['preprocess_id'])['snapshot']['sha256']:
                raise ValueError('分析期间原视频或转写发生变化，未保存学习结果')
            self.store.learning_finish(lid,visuals,cases,nimages)
        except Exception as e:
            # Do not print model prompts, keys, base64 payloads or remote response.
            self.store.learning_update(lid,'failed','联合学习失败',str(e).splitlines()[0][:500])

    def start_learning_v2(self,preprocess_id):
        row=self.detail(preprocess_id)
        directory=self.root/preprocess_id/evidence_v2.VERSION
        manifest=learning_v2.load_manifest(row,directory)
        if self.llm is None:raise ValueError('未设置模型服务')
        model=self.llm.get()
        if not model.get('has_api_key'):raise ValueError('请先配置模型服务')
        inputs=dict(manifest_sha256=learning_v2.digest(manifest),source_sha256=manifest['source_sha256'],
                    asr_sha256=learning_v2.digest(manifest['segments']),
                    image_hashes=learning_v2.image_hashes(manifest,directory),
                    prompt_sha256=learning_v2.prompt_hash())
        lid,reused=self.store.learning_create_v2(preprocess_id,row['video_id'],model,inputs)
        if not reused:self.learning_futures[lid]=self.learning_executor.submit(self.execute_learning,lid)
        return dict(learning_id=lid,preprocess_id=preprocess_id,reused=reused)

    def execute_learning_v2(self,job):
        lid=job['learning_id'];pid=job['preprocess_id']
        row=self.detail(pid);directory=self.root/pid/evidence_v2.VERSION
        manifest=learning_v2.load_manifest(row,directory)
        if learning_v2.digest(manifest)!=job['input']['manifest_sha256'] or learning_v2.prompt_hash()!=job['input']['prompt_sha256']:
            raise ValueError('V2输入清单或提示词已经变化')
        if self.llm is None or v2_model_snapshot(self.llm.get())!=job['model']:
            raise ValueError('模型配置已变化，请重新发起V2学习')
        if learning_v2.image_hashes(manifest,directory)!=job['input']['image_hashes']:
            raise ValueError('V2输入图片已经变化')
        transcript=self.store.get(pid)['snapshot']['transcript']
        manifest['full_asr_text']=transcript.get('raw_text') or ''.join(s['original_text'] for s in manifest['segments'])
        manifest['full_corrected_text']=transcript.get('corrected_text')
        manifest['learning_id']=lid
        result=learning_v2.analyze(self.llm,manifest,directory,self.llm.get(),
            lambda stage:self.store.learning_update(lid,'running',stage))
        after=self.detail(pid)
        latest=learning_v2.load_manifest(after,directory)
        if (after.get('stale') or learning_v2.digest(latest)!=job['input']['manifest_sha256']
                or v2_model_snapshot(self.llm.get())!=job['model']
                or learning_v2.image_hashes(latest,directory)!=job['input']['image_hashes']
                or learning_v2.prompt_hash()!=job['input']['prompt_sha256']):
            raise ValueError('学习期间视频/ASR/模型/提示词变化，结果未发布')
        self.store.learning_finish_v2(lid,result)
        if hasattr(self,'retrieval'):self.retrieval.submit('build',{})

    def retry_learning_v2(self,preprocess_id,lid):
        job=self.store.learning_get(lid)
        if job['preprocess_id']!=preprocess_id or job['prompt_version']!=learning_v2.VERSION:
            raise LookupError('V2学习任务与预处理版本不匹配')
        if job['status'] in ('queued','running'):return dict(learning_id=lid,preprocess_id=preprocess_id,reused=True)
        if job['status'] not in ('failed','interrupted'):raise ValueError('只能重试失败或中断的V2学习')
        manifest=learning_v2.load_manifest(self.detail(preprocess_id),self.root/preprocess_id/evidence_v2.VERSION)
        if (learning_v2.digest(manifest)!=job['input']['manifest_sha256'] or v2_model_snapshot(self.llm.get())!=job['model']
                or learning_v2.prompt_hash()!=job['input']['prompt_sha256']
                or learning_v2.image_hashes(manifest,self.root/preprocess_id/evidence_v2.VERSION)!=job['input']['image_hashes']):
            raise ValueError('输入或配置已变化，请新建学习任务')
        with self.store.db() as db:
            changed=db.execute("UPDATE av_learning_runs SET status='queued',stage='等待恢复完整学习',error=NULL WHERE learning_id=? AND status IN ('failed','interrupted')",(lid,)).rowcount
        if changed:self.learning_futures[lid]=self.learning_executor.submit(self.execute_learning,lid)
        return dict(learning_id=lid,preprocess_id=preprocess_id,reused=True)

    def learning_result(self,preprocess_id):
        self.store.get(preprocess_id)
        items=self.store.learning_history(preprocess_id)
        return {'items':items,'latest':self.store.learning_get(items[0]['learning_id']) if items else None}

    def edit_learning(self,preprocess_id,lid,kind,record_id,changes):
        row=self.detail(preprocess_id)
        if row['status']!='done' or row.get('stale'):
            raise ValueError('当前参考视频预处理版本已过期，不可修正学习结果')
        job=self.store.learning_get(lid)
        if job['preprocess_id']!=preprocess_id:raise LookupError('学习任务与预处理版本不匹配')
        if job['prompt_version']==learning_v2.VERSION:
            if kind!='case':raise ValueError('V2仅支持案例修订')
            result=self.store.learning_edit_v2(lid,record_id,changes)
            if hasattr(self,'retrieval'):result['index_job_id']=self.retrieval.submit('build',{})['job_id']
            return result
        return self.store.learning_edit(lid,kind,record_id,changes)

    # Independent visual understanding ---------------------------------
    def visual_enqueue(self,preprocess_id):
        if self.store.get(preprocess_id)['config'].get('version') == evidence_v2.VERSION:
            raise ValueError('V2视觉学习将在阶段2接入')
        row=self.detail(preprocess_id)
        if row['status']!='done':raise ValueError('请先完成第07阶段真实视频预处理')
        # Visual understanding deliberately ignores transcript freshness. It
        # describes the actual frames, while AV learning additionally uses ASR.
        if row.get('stale_media'):raise ValueError('参考视频已变化，请先重新预处理')
        if self.llm is None:raise ValueError('未设置统一GPT服务')
        config=self.llm.get()
        if not config.get('has_api_key'):raise ValueError('请先在统一GPT设置中配置 API Key')
        plan=visual.windows(row['shots'],row['frames'])
        if not plan:raise ValueError('当前预处理版本没有可用视觉证据窗口')
        rid,reused=self.store.visual_create(preprocess_id,config,plan,visual.ALGORITHM)
        if not reused:self.visual_futures[rid]=self.visual_executor.submit(self.execute_visual,rid)
        return {'visual_run_id':rid,'source_run_id':preprocess_id,'reused':reused}

    def execute_visual(self,visual_run_id):
        self.store.visual_update(visual_run_id,'running','准备真实视觉证据帧')
        try:
            job=self.store.visual_get(visual_run_id)
            source_run=self.detail(job['source_run_id'])
            if source_run['status']!='done' or source_run.get('stale_media'):
                raise ValueError('参考视频已变化，请先重新预处理')
            if self.llm is None or self.llm.get().get('model')!=job['model']['model']:
                raise ValueError('统一GPT模型配置已变化，请重新发起视觉理解')
            frame_dir=self.root/job['source_run_id']/'frames'
            for shot in job['shots']:
                pending=[w for w in shot['windows'] if w.get('status')!='done']
                for window in pending:
                    self.store.visual_update(visual_run_id,'running',f"分析 {shot['shot_id']} · {window['window_id']}")
                    result=visual.analyze_window(self.llm,frame_dir,window,job['model'])
                    # The source must remain byte-identical while evidence is
                    # being sent. Transcript changes are intentionally ignored.
                    if self.detail(job['source_run_id']).get('stale_media'):
                        raise ValueError('分析期间原视频发生变化，未保存视觉结果')
                    self.store.visual_window_done(visual_run_id,shot['shot_id'],window['window_id'],result)
            finished=self.store.visual_get(visual_run_id)
            if finished['completed_windows']!=finished['total_windows']:
                raise ValueError('视觉理解未完成全部证据窗口')
            self.store.visual_update(visual_run_id,'done','视觉理解完成')
        except Exception as e:
            self.store.visual_update(visual_run_id,'failed','视觉理解失败',str(e).splitlines()[0][:500])

    def visual_detail(self,visual_run_id):
        row=self.store.visual_get(visual_run_id)
        source=self.detail(row['source_run_id'])
        row['stale_media']=bool(source.get('stale_media'))
        row['stale_transcript']=bool(source.get('stale_transcript'))
        return row

    def visual_history(self,preprocess_id):
        self.store.get(preprocess_id)
        return {'items':self.store.visual_history(preprocess_id)}

    def visual_retry(self,visual_run_id):
        row=self.visual_detail(visual_run_id)
        if row['status'] in ('queued','running'):
            return {'visual_run_id':visual_run_id,'source_run_id':row['source_run_id'],'reused':True}
        if row['status']=='done':raise ValueError('已完成的视觉理解不能重复执行')
        if row.get('stale_media'):raise ValueError('参考视频已变化，请先重新预处理')
        if self.llm is None:raise ValueError('未设置统一GPT服务')
        config=self.llm.get()
        if not config.get('has_api_key'):raise ValueError('请先在统一GPT设置中配置 API Key')
        if config.get('model')!=row['model']['model']:
            raise ValueError('统一GPT模型配置已变化，请重新发起视觉理解')
        self.store.visual_update(visual_run_id,'queued','等待视觉理解重试')
        self.visual_futures[visual_run_id]=self.visual_executor.submit(self.execute_visual,visual_run_id)
        return {'visual_run_id':visual_run_id,'source_run_id':row['source_run_id'],'reused':False}

    def visual_review(self,visual_run_id,shot_id,review_status,correction_text=''):
        row=self.visual_detail(visual_run_id)
        if row.get('stale_media'):raise ValueError('参考视频已变化，不能审核历史视觉结果')
        return self.store.visual_review(visual_run_id,shot_id,review_status,correction_text)

    # User-facing batch orchestration ----------------------------------
    def batch_enqueue(self, video_ids, config, learn=True):
        ids=list(dict.fromkeys(video_ids or []))
        if not ids:raise ValueError('当前范围没有可处理的参考视频')
        if len(ids)>2000:raise ValueError('单次最多批量处理2000条参考视频')
        for video_id in ids:
            if not isinstance(video_id,str) or not video_id or len(video_id)>200:
                raise ValueError('参考视频ID无效')
        batch_id,reused=self.store.batch_create('reference_prepare',ids,config,learn)
        if not reused:self.batch_futures[batch_id]=self.batch_executor.submit(self.execute_batch,batch_id)
        return self.store.batch_get(batch_id) | {'reused':reused}

    def _wait_future(self, mapping, key):
        future=mapping.get(key)
        if future is not None:
            # Child functions persist their terminal status and deliberately
            # swallow model/media exceptions, so this wait never exposes model
            # responses to the HTTP caller.
            future.result()

    def execute_batch(self, batch_id):
        job=self.store.batch_get(batch_id)
        self.store.batch_update(batch_id,status='running',stage='批量准备参考视频')
        def process_one(video_id):
            try:
                result=self.enqueue(video_id,job['config'])
                self._wait_future(self.futures,result['run_id'])
                run=self.detail(result['run_id'])
                if run['status']!='done' or run.get('stale'):
                    raise ValueError(run.get('error') or '预处理未完成')
                was_reused=bool(result.get('reused'))
                if job['learn']:
                    learning_result=self.start_learning(result['run_id'])
                    self._wait_future(self.learning_futures,learning_result['learning_id'])
                    learning_job=self.store.learning_get(learning_result['learning_id'])
                    if learning_job['status']!='done':
                        # Generic capacity/transport degradation: retry the
                        # same source with a smaller V2 evidence budget before
                        # reporting a batch failure.  This applies uniformly
                        # to any video whose provider request cannot complete.
                        if job['config'].get('version')==evidence_v2.VERSION:
                            degraded=dict(job['config'],long_edge=512,interval_ms=max(2000,int(job['config'].get('interval_ms',1000))))
                            fallback=self.enqueue(video_id,degraded)
                            self._wait_future(self.futures,fallback['run_id'])
                            fallback_run=self.detail(fallback['run_id'])
                            if fallback_run['status']!='done' or fallback_run.get('stale'):
                                raise ValueError(learning_job.get('error') or fallback_run.get('error') or '学习未完成')
                            fallback_learning=self.start_learning(fallback['run_id'])
                            self._wait_future(self.learning_futures,fallback_learning['learning_id'])
                            fallback_job=self.store.learning_get(fallback_learning['learning_id'])
                            if fallback_job['status']!='done':
                                raise ValueError(fallback_job.get('error') or learning_job.get('error') or '学习未完成')
                            was_reused=False
                        else:
                            raise ValueError(learning_job.get('error') or '学习未完成')
                    was_reused=was_reused and bool(learning_result.get('reused'))
                return dict(video_id=video_id,ok=True,reused=was_reused)
            except Exception as exc:
                return dict(video_id=video_id,ok=False,error=str(exc).splitlines()[0][:500])

        # The HTTP batch request is a coordinator, while each video gets its
        # own worker.  The coordinator waits on all futures once, so the API
        # can offer a blocking `wait=1` mode without status polling.
        completed=skipped=0
        failures=[]
        with ThreadPoolExecutor(max_workers=min(4,len(job['video_ids'])),thread_name_prefix='reference-av-batch-worker') as workers:
            futures=[workers.submit(process_one,video_id) for video_id in job['video_ids']]
            for future in as_completed(futures):
                row=future.result()
                if not row['ok']:failures.append(dict(video_id=row['video_id'],error=row['error']))
                elif row['reused']:skipped+=1
                else:completed+=1
                count=completed+skipped+len(failures)
                self.store.batch_update(batch_id,stage=f'已处理 {count}/{job["total"]} 个视频',completed=completed,skipped=skipped,failed=failures)
        self.store.batch_update(batch_id,stage='批量处理完成',completed=completed,skipped=skipped,failed=failures)
        if (completed or skipped) and job['learn'] and hasattr(self,'retrieval'):
            try:self.retrieval.submit('build',{})
            except Exception:pass
        status='failed' if failures and not (completed or skipped) else 'partial' if failures else 'done'
        stage='批量完成' if status=='done' else ('批量完成，存在需处理异常' if status=='partial' else '批量失败，请重试异常项')
        self.store.batch_update(batch_id,status=status,stage=stage,completed=completed,skipped=skipped,failed=failures)

    def batch_get(self,batch_id):
        return self.store.batch_get(batch_id)

    def batch_retry(self,batch_id):
        job=self.store.batch_get(batch_id)
        if job['status'] in ('queued','running'):return self.store.batch_get(batch_id)|{'reused':True}
        failed=job['video_ids'] if job['status']=='interrupted' else [item['video_id'] for item in job['failed']]
        if not failed:raise ValueError('当前批量任务没有失败项')
        return self.batch_enqueue(failed,job['config'],job['learn'])

    def task_history(self, page=1, page_size=10, status='', q=''):
        from app.shared.workbench_store import pagination, paged
        page,page_size=pagination(page,page_size)
        if status not in ('','queued','running','done','failed','interrupted','partial'):
            raise ValueError('任务状态不支持')
        items=self.store.task_history(limit=None)
        if getattr(self,'retrieval',None) is not None:
            items.extend(self.retrieval.task_history(limit=None))
        # Resolve names from the source catalog, not the current UI page or
        # the presence of a downloaded video. Keep historical names when the
        # source row is missing or has since lost its title.
        video_ids=list(dict.fromkeys(str(item.get('object_id') or item.get('video_id') or '').strip()
                                    for item in items))
        video_ids=[vid for vid in video_ids if vid]
        names={}
        if video_ids:
            try:
                with closing(self.source_db()) as db:
                    for offset in range(0,len(video_ids),500):
                        chunk=video_ids[offset:offset+500]
                        marks=','.join('?' for _ in chunk)
                        for row in db.execute(f'SELECT video_id,title FROM videos WHERE video_id IN ({marks})',chunk):
                            if (row['title'] or '').strip():names[str(row['video_id'])]=row['title'].strip()
            except sqlite3.Error:
                pass  # Historical tasks remain readable when source metadata is unavailable.
            names.update(self.store.task_snapshot_titles([vid for vid in video_ids if vid not in names]))
        type_names={'preprocess':'参考视频预处理','learning':'音画学习','visual':'画面知识',
                    'batch':'批量准备参考库','index':'参考视觉索引'}
        object_names={'batch':'批量参考视频','index':'参考视觉索引'}
        for item in items:
            vid=str(item.get('object_id') or item.get('video_id') or '').strip()
            kind=item.get('kind','')
            item['video_id']=vid
            item['object_name']=(names.get(vid) or vid) if vid else object_names.get(kind,'参考视频（源记录缺失）')
            item['task_type']=item.get('label') or type_names.get(kind,'参考库任务')
            item['completed_at']=item.get('updated_at') if item['status'] not in ('queued','running') else None
        term=q.strip().casefold()
        items=[item for item in items if (not status or item['status']==status) and (not term or term in ' '.join(str(item.get(key) or '') for key in ('object_name','video_id','task_type','stage','detail','error','batch_id','run_id','learning_id','visual_run_id','id')).casefold())]
        items.sort(key=lambda item:item.get('created_at') or '',reverse=True)
        result=paged(items[(page-1)*page_size:page*page_size],len(items),page,page_size)
        result['active_count']=sum(item['status'] in ('queued','running') for item in items)
        return result

    def reset_learning_knowledge(self):
        """Delete derived AV knowledge through the user-facing service.

        Source videos, transcripts, and verified preprocess evidence remain.
        A SQLite backup and derived-file archive are created before mutation so
        the operation is recoverable and auditable.
        """
        with self.store.db() as db:
            active=db.execute("SELECT COUNT(*) FROM av_learning_runs WHERE status IN ('queued','running')").fetchone()[0]
            if active: raise ValueError('音画学习仍在运行，请完成后再清空')
        stamp=time.strftime('%Y%m%d-%H%M%S')
        backup=self.data/'backups'/f'reset-processed-knowledge-api-{stamp}'
        backup.mkdir(parents=True,exist_ok=False)
        source_db=self.store.path
        target_db=backup/'reference_av.db';target_db.parent.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(source_db)) as src, closing(sqlite3.connect(target_db)) as dst:src.backup(dst)
        moved=[]
        def archive(source,destination):
            source=source.resolve();destination=destination.resolve()
            if not source.is_relative_to(self.root.resolve()) or not destination.is_relative_to(backup.resolve()):
                raise ValueError('知识归档路径超出范围')
            destination.parent.mkdir(parents=True,exist_ok=True)
            shutil.move(str(source),str(destination))
        retrieval_root=self.data/'reference_av'/'retrieval'
        if retrieval_root.exists():
            archive(retrieval_root,backup/'reference-retrieval');moved.append('reference-retrieval')
        retrieval_root.mkdir(parents=True,exist_ok=True)
        for calls in sorted(self.root.glob('*/v2.0.preprocess/calls')):
            relative=calls.relative_to(self.root);destination=backup/'learning-calls'/relative;destination.parent.mkdir(parents=True,exist_ok=True)
            archive(calls,destination);moved.append(str(relative))
        counts={}
        with self.store.db() as db:
            for table in ('av_learning_runs','av_learning_v2_results','av_visual_segments','av_expression_cases','av_visual_runs','av_visual_shots','av_batch_runs'):
                counts[table]=db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
            db.execute('DELETE FROM av_visual_shots');db.execute('DELETE FROM av_visual_runs')
            db.execute('DELETE FROM av_learning_v2_results');db.execute('DELETE FROM av_visual_segments');db.execute('DELETE FROM av_expression_cases')
            db.execute('DELETE FROM av_learning_runs');db.execute('DELETE FROM av_batch_runs')
        # Reset reference knowledge only; production indexes are independent.
        vector_path=getattr(getattr(self,'retrieval',None),'index',None)
        vector_path=getattr(vector_path,'path',None)
        if vector_path:
            vector_path=Path(vector_path)
            if vector_path.exists():
                with closing(sqlite3.connect(vector_path)) as src, closing(sqlite3.connect(backup/'video_match_v2_vectors.db')) as dst:src.backup(dst)
            with self.retrieval.index.db() as db:
                db.execute("DELETE FROM vector_documents WHERE generation_id IN (SELECT generation_id FROM vector_generations WHERE kind='reference_visual')")
                db.execute("DELETE FROM vector_active WHERE kind='reference_visual'")
                db.execute("DELETE FROM vector_generations WHERE kind='reference_visual'")
                db.execute("DELETE FROM vector_events WHERE kind='reference_visual'")
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='retrieval_jobs'").fetchone():db.execute('DELETE FROM retrieval_jobs')
        return dict(status='done',backup=str(backup),deleted=counts,moved=moved,preserved='原始视频、转写、V2预处理帧')

    def close(self):
        self.batch_executor.shutdown(wait=True)
        self.executor.shutdown(wait=True)
        self.learning_executor.shutdown(wait=True)
        self.visual_executor.shutdown(wait=True)
