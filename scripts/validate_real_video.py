"""Live real-media runner kept for backwards-compatible stage commands.

The default root is the same ``data/`` directory used by the frontend.  An
alternate root is allowed only when explicitly supplied via
``ANALYSIS_DATA_ROOT`` for archival replay.
"""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
from concurrent.futures import Future, ThreadPoolExecutor, as_completed

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = Path(os.environ.get('ANALYSIS_DATA_ROOT', ROOT / 'data')).resolve()


def save(name, value):
    (OUT / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


class Inline:
    def submit(self, fn, *args):
        f = Future()
        try:
            f.set_result(fn(*args))
        except BaseException as e:
            f.set_exception(e)
            raise
        return f

    def shutdown(self, **kwargs):
        pass


def setup():
    OUT.mkdir(exist_ok=True)
    if OUT == (ROOT / 'data').resolve():
        # There is no second environment to prepare in the normal workflow.
        # Keep the marker for callers that display preparation state, but do
        # not back up a database onto itself or create hardlinks in-place.
        if not (OUT / 'prepared.json').exists():
            save('prepared.json', {'source': str(OUT), 'model_wait': 'blocking HTTP; no job-status polling'})
        return
    if not (OUT / 'prepared.json').exists():
        for name in ['collections.db', 'content_workbench.db', 'reference_av.db', 'production/production.db']:
            target = OUT / name
            target.parent.mkdir(exist_ok=True)
            with sqlite3.connect(ROOT / 'data' / name) as src, sqlite3.connect(target) as dst:
                src.backup(dst)
        # Media are immutable input hardlinks. New analyses/exports have their own paths.
        for name in ['production/assets', 'production/visual', 'reference_av', 'library_media']:
            folder = ROOT / 'data' / name
            for src in folder.rglob('*'):
                if src.is_file():
                    dst = OUT / name / src.relative_to(folder)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    if not dst.exists():
                        os.link(src, dst)
        save('prepared.json', {'source': str(ROOT / 'data'), 'model_wait': 'blocking HTTP; no job-status polling'})


def services():
    from app.shared.llm_settings import LLMSettings
    from app.reference_av.reference_av_service import ReferenceAVService
    from app.production.production_service import ProductionService
    from app.production.production_visual import ProductionVisual
    llm = LLMSettings(OUT / 'collections.db')
    ref = ReferenceAVService(OUT, llm)
    ref.learning_executor.shutdown(wait=True)
    ref.learning_executor = Inline()
    production = ProductionService(OUT)
    raw = ProductionVisual(production, llm, ref)
    raw.executor.shutdown(wait=True)
    raw.executor = Inline()
    production.visual = raw
    return llm, ref, production, raw


def learn():
    setup()
    llm, ref, prod, raw = services()
    runs = ['9dac11d38b2f42f09e772f6365f87660', 'e75d5839ebb04644a9e633d99d5cd4fd']
    report = []
    for rid in runs:
        started = time.monotonic()
        with ref.store.db() as db:
            old = db.execute("SELECT learning_id FROM av_learning_runs WHERE preprocess_id=? AND prompt_version='reference.experience.2' AND status='done'", (rid,)).fetchone()
        lid = old[0] if old else ref.start_learning(rid)['learning_id']
        job = ref.store.learning_get(lid)
        report.append({'run_id': rid, 'learning_id': lid, 'status': job['status'], 'error': job.get('error'), 'experiences': len(job.get('av_cases', [])), 'seconds': round(time.monotonic()-started, 1)})
        save('learning.json', report)
    from app.reference_av.reference_experiences import available_experiences
    save('experiences.json', available_experiences(ref))
    print(json.dumps(report, ensure_ascii=False), flush=True)
    ref.close()
    raw.close()


def index(offset=0, limit=None):
    llm, ref, prod, raw = services()
    # The acceptance run covers the complete production library, not a hand-picked sample.
    with prod.store.connect() as db:
        all_ids = [row[0] for row in db.execute('SELECT id FROM video_assets ORDER BY created_at DESC,id')]
    ids = all_ids[offset:] if limit is None else all_ids[offset:offset + limit]
    class CompletionExecutor(ThreadPoolExecutor):
        def submit(self, fn, *args):
            future=super().submit(fn,*args)
            self.completions[args[0]]=future
            return future
    # Four independent assets can be analyzed concurrently; each asset still
    # waits on its own blocking model calls and completion events.
    raw.executor=CompletionExecutor(max_workers=4)
    raw.executor.completions={}
    existing = []
    if (OUT / 'index.json').exists():
        try:
            existing = json.loads((OUT / 'index.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            existing = []
    report_by_asset = {row['asset_id']: row for row in existing}
    jobs=[]
    for aid in ids:
        start=time.monotonic();result=raw.enqueue(aid)
        future=raw.executor.completions.get(result['analysis_id'])
        if future is None:
            future=Future();future.set_result(None)
        jobs.append((future,aid,result['analysis_id'],start))
    # as_completed sleeps on future completion events, never polls job state.
    for f in as_completed([j[0] for j in jobs]):
        f.result()
        _,aid,rid,start=next(j for j in jobs if j[0] is f);job=raw.get(rid)
        report_by_asset[aid] = dict(asset_id=aid,name=prod.asset(aid)['name'],analysis_id=rid,status=job['status'],error=job.get('error'),clips=len(job['result'].get('clips',[])),calls=job['result'].get('calls',[]),seconds=round(time.monotonic()-start,1))
        report = [report_by_asset[asset_id] for asset_id in all_ids if asset_id in report_by_asset]
        save('index.json',report)
    report = [report_by_asset[asset_id] for asset_id in all_ids if asset_id in report_by_asset]
    save('clips.json',raw.clips(all_ids))
    print(json.dumps([{'name':r.get('name'), 'status':r['status'], 'error':r.get('error')} for r in report if r['asset_id'] in ids],ensure_ascii=False),flush=True)
    ref.close();raw.close()


def match():
    from app.production.production_clip_search import search_contents
    llm, ref, prod, raw=services()
    clips=json.loads((OUT/'clips.json').read_text(encoding='utf-8'))
    with sqlite3.connect(OUT/'content_workbench.db') as db:
        final=db.execute("SELECT v.content FROM creative_v2_versions v JOIN creative_v2_sessions s ON v.version_id=s.final_version_id WHERE s.title=?",('9感悟',)).fetchone()[0]
    product=ref.detail('e75d5839ebb04644a9e633d99d5cd4fd')['result']['segments'][:12]
    service=ref.detail('46f1f06977b043ce984c4f7253794c7a')['result']['segments']
    cases=[dict(id='01',name='顾客经历',script=final,source='现有定稿 9感悟'),dict(id='02',name='搭配推荐',script=''.join(s['text'] for s in product),source='参考视频既有转写，连续前12段'),dict(id='03',name='门店服务',script=''.join(s['text'] for s in service),source='参考视频既有转写全文')]
    for case in cases:
        path=OUT/(case['id']+'-match.json')
        if path.exists():continue
        start=time.monotonic()
        result=search_contents(llm,case['script'],'',clips,llm.get())
        save(path.name,dict(**case,result=result,seconds=round(time.monotonic()-start,1)))
    save('cases.json',cases)
    print(json.dumps([dict(id=c['id'],name=c['name'],**{k:json.loads((OUT/(c['id']+'-match.json')).read_text(encoding='utf-8'))['result'][k] for k in ['clip_count','matched_count']}) for c in cases],ensure_ascii=False),flush=True)
    ref.close();raw.close()


def render():
    from app.creation.creative_store import CreativeStore
    from app.video.video_project_store import VideoProjectStore
    from app.video.video_export import VideoExports
    from app.production.production_media import run
    llm, ref, prod, raw=services()
    projects=VideoProjectStore(prod.store,CreativeStore(OUT/'content_workbench.db'))
    exports=VideoExports(projects)
    exports._wake=exports._work
    # Rendering blocks on process completion; no progress-file or process polling.
    exports._encode=lambda args,*unused:run(args,7200)
    report=[]
    for case in json.loads((OUT/'cases.json').read_text(encoding='utf-8')):
        matched=json.loads((OUT/(case['id']+'-match.json')).read_text(encoding='utf-8'))
        p=projects.create(dict(name='真实验收 '+case['name'],script=case['script']))
        cursor=0;allocations=[];used={};gaps=[]
        for seg in p['segments']:
            a,b=cursor,cursor+len(seg['text']);cursor=b
            unit=max(matched['result']['units'],key=lambda u:max(0,min(b,u['end_char'])-max(a,u['start_char'])))
            for slot in seg['slots']:
                selected=None
                for rank,c in enumerate(unit['candidates'],1):
                    start=max(c['start_ms'],used.get(c['clip_id'],c['start_ms']))
                    if c['end_ms']-start>=slot['duration_ms']:
                        selected=(rank,c,start,False);break
                if selected is None:
                    for rank,c in enumerate(unit['candidates'],1):
                        if c['end_ms']-c['start_ms']>=slot['duration_ms']:
                            selected=(rank,c,c['start_ms'],True);break
                if selected is None:
                    gaps.append(dict(text=seg['text'],slot_id=slot['id'],duration_ms=slot['duration_ms']));continue
                rank,c,start,repeated=selected;end=start+slot['duration_ms'];used[c['clip_id']]=end
                p=projects.mutate(p['id'],dict(revision=p['revision'],op='select_asset',segment_id=seg['id'],slot_id=slot['id'],asset_id=c['asset_id'],source_start_ms=start,source_end_ms=end,candidate_source='semantic'))
                allocations.append(dict(text=seg['text'],unit_id=unit['id'],rank=rank,repeated=repeated,timeline_start_ms=slot['start_ms'],timeline_end_ms=slot['end_ms'],source_start_ms=start,source_end_ms=end,**c))
        item=dict(id=case['id'],name=case['name'],project_id=p['id'],duration_ms=p['duration_ms'],gaps=gaps,shots=allocations)
        if not gaps:
            job=exports.start(p['id'],dict(revision=p['revision']))
            item['export']=job
            if job['status']=='done':
                import shutil
                target=OUT/(case['id']+'-automatic.mp4');shutil.copy2(exports.download(p['id'],job['id']),target);item['video']=str(target)
        report.append(item);save('render.json',report)
    print(json.dumps([dict(id=r['id'],shots=len(r['shots']),gaps=len(r['gaps']),video=r.get('video'),status=r.get('export',{}).get('status')) for r in report]),flush=True)
    ref.close();raw.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('stage',choices=['learn','index','match','render'])
    parser.add_argument('--offset',type=int,default=0);parser.add_argument('--limit',type=int,default=None)
    args=parser.parse_args()
    if args.stage == 'index': index(args.offset,args.limit)
    else: globals()[args.stage]()
