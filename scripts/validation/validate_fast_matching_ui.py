"""Isolated fast-path fixtures/model server, or a read-only live-corpus benchmark."""
import argparse
import json
import sqlite3
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.request import urlopen

from app.creation.creative_store import CreativeStore
from app.production.production_store import uid,now,dumps
from app.production.production_service import ProductionService
from app.production.production_media import binary,run
from app.shared.llm_settings import LLMSettings
from app.video.video_project_store import VideoProjectStore

DATA=Path('data/fast-matching-uiqa-20261202').resolve()


def prepare():
    DATA.mkdir(parents=True,exist_ok=True);prod=ProductionService(DATA);store=VideoProjectStore(prod.store,CreativeStore(DATA/'content_workbench.db'))
    assets=[]
    for n,color in enumerate(('steelblue','tan','darkseagreen')):
        source=DATA/f'source-{n}.mp4'
        if not source.exists():run([binary('ffmpeg'),'-v','error','-y','-f','lavfi','-i',f'color={color}:s=180x320:r=15','-t','32','-c:v','libx264','-threads','1','-pix_fmt','yuv420p',str(source)])
        a=prod.import_asset(source,source.name)['asset'];assets.append(a);rid=uid();clips=[]
        for i in range(4):clips.append(dict(clip_id='C'+str(i+1),analysis_id=rid,asset_id=a['id'],start_ms=i*8000,end_ms=(i+1)*8000,source_duration_ms=32000,visual_content='协议测试用服装、细节与门店氛围描述',suitable_contents=[dict(use_id='U1',content='服装展示与服务氛围',experience_ids=[],evidence_frame_ids=[])]))
        with prod.store.connect(True) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS production_visual_runs(id TEXT PRIMARY KEY,asset_id TEXT,fingerprint TEXT,version TEXT,model_json TEXT,status TEXT,stage TEXT,body TEXT,error TEXT,created_at TEXT,updated_at TEXT)''')
            db.execute('INSERT INTO production_visual_runs VALUES(?,?,?,?,?,?,?,?,?,?,?)',(rid,a['id'],a['fingerprint'],'v2.0.raw','{}','done','fixture offline',dumps(dict(input=dict(source_sha256=a['fingerprint'],enabled_indexes=['raw_usage','raw_visual']),clips=clips,quality_observations=[])),None,now(),now()))
    script='\n'.join(['今天来了一位章丘的二胎宝妈，','平时忙着带两个孩子，没什么时间逛街，','今天终于有空，过来给自己挑挑衣服。','姐姐说，平时带娃穿着得舒服，','但也想穿得有点质感，不能光图方便。','我们就按她平时的需要帮她搭配，','带孩子出门能穿，偶尔跟朋友吃个饭也合适，','选的单品还能换着搭，不用每天费心想。','试下来姐姐特别满意，最后带走了十件。','她说，这一趟把自己的衣服也安排好了，真省心。','得到姐姐这份认可和信任，我也挺有成就感的。','难得出来一趟，能帮她选到合适的，就觉得特别值得。','爱孩子的同时，咱们也别忘了好好爱自己。'])
    p=store.create(dict(name='快速 Top-K 验收',script=script,duration_ms=52750))
    q=store.create(dict(name='快速组合导出验收',script='舒适与质感。门店服务。',duration_ms=2000))
    LLMSettings(DATA/'collections.db').save(dict(base_url='http://127.0.0.1:8800/v1',model='fast-ui-fixture',api_key='fixture-only',max_tokens=8092,timeout_seconds=30))
    result=dict(data=str(DATA),project_id=p['id'],export_project_id=q['id'],asset_ids=[a['id'] for a in assets]);(DATA/'fixture.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps(result,ensure_ascii=False))


def serve_model():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):self.send_response(200);self.end_headers();self.wfile.write(b'OK')
        def do_POST(self):
            try:
                body=json.loads(self.rfile.read(int(self.headers['Content-Length'])));content=body['messages'][1]['content'];p=json.loads(content[0]['text']);images=sum(x.get('type')=='image_url' for x in content)
                with (DATA/'model-calls.jsonl').open('a',encoding='utf8') as f:f.write(json.dumps(dict(task=p['task'],images=images))+'\n')
                if images:raise ValueError('Fast path sent images')
                if p['task']=='v2.retrieval.units':
                    seg=p['segments'];groups=[seg[i:i+2] for i in range(0,len(seg),2)]
                    result=dict(units=[dict(first_segment_id=g[0]['id'],last_segment_id=g[-1]['id'],expression_intent='服装服务与日常体验',visual_requirement='服装、细节、氛围',usage_queries=['服装展示'],visual_queries=['门店氛围']) for g in groups])
                elif p['task']=='v2.fast.rank':result=dict(rankings=[dict(unit_id=u['unit_id'],candidates=[dict(clip_id=cid,reason='依据已有用途与画面描述承接该段表达',relation='support') for cid in u['candidate_ids'][:p['top_k']]]) for u in p['units']])
                else:raise ValueError('Unexpected model task '+p['task'])
                payload=dumps(dict(choices=[dict(finish_reason='stop',message=dict(content=dumps(result)))])).encode('utf8');self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(payload)));self.end_headers();self.wfile.write(payload)
            except Exception as exc:self.send_error(400,str(exc))
        def log_message(self,*args):pass
    ThreadingHTTPServer(('127.0.0.1',8800),Handler).serve_forever()


def live_benchmark(title=None):
    from app.production.production_fast_retrieval import FastRetrieval
    from app.shared.embedding_v2 import EmbeddingSettings,EmbeddingClient
    from app.shared.vector_index_v2 import VectorIndex
    from app.video.video_fast_matching import assemble
    data=Path('data').resolve();prod=ProductionService(data);llm=LLMSettings(data/'collections.db');model=llm.get()
    if not model.get('has_api_key'):raise ValueError('No configured model for live benchmark')
    source={}
    if title:
        from app.video.video_project_store import split_text,chars
        with sqlite3.connect((data/'content_workbench.db').as_uri()+'?mode=ro',uri=True) as db:
            row=db.execute('SELECT s.session_id,v.version_id,v.content FROM creative_v2_sessions s JOIN creative_v2_versions v ON v.version_id=s.final_version_id WHERE s.title=? AND s.deleted_at IS NULL ORDER BY s.finalized_at DESC LIMIT 1',(title,)).fetchone()
        if not row:raise ValueError('找不到真实定稿：'+title)
        script=row[2];parts=split_text(script);total=chars(script)*250;cursor=0;count=0;segments=[]
        for n,text in enumerate(parts):
            count+=chars(text);end=count*total//chars(script);segments.append(dict(id='S'+str(n+1),text=text,duration_ms=end-cursor,start_ms=cursor,end_ms=end));cursor=end
        pid='validation:'+row[0];p=dict(id=pid,name=title,script=script,segments=segments,duration_ms=total,shots=[])
        source=dict(title=title,source_session_id=row[0],source_version_id=row[1],script_characters=len(script))
    else:
        listing=json.load(urlopen('http://127.0.0.1:8788/api/video-projects?page=1',timeout=10));pid=listing['items'][0]['id']
        p=json.load(urlopen('http://127.0.0.1:8788/api/video-projects/'+pid,timeout=10));source=dict(title=p['name'])
    folder=data/('fast-matching-live-'+datetime.now().strftime('%Y%m%d-%H%M%S'));folder.mkdir()
    client=EmbeddingClient(EmbeddingSettings(data/'video_match_v2_settings.db'),folder/'embedding-calls')
    raw=SimpleNamespace(store=prod.store,production=prod,root=prod.root/'visual',v2=SimpleNamespace(client=client,index=VectorIndex(data/'video_match_v2_vectors.db')))
    owner=SimpleNamespace(raw=raw,llm=llm);retrieval=FastRetrieval(owner)
    with prod.store.connect() as db:ids=[r[0] for r in db.execute('SELECT id FROM video_assets ORDER BY id')]
    started=time.monotonic()
    def progress(stage):print(dumps(dict(stage=stage,elapsed_seconds=round(time.monotonic()-started,2))),flush=True)
    context=retrieval.run(p,ids,'dual',5,'',model,folder,progress)
    result=assemble(p,context['units'],context['pools'],context['catalog'],top_k=5)
    summary=dict(source=source,project_id=pid,assets=len(ids),offline_clips=len(context['catalog']),units=len(context['units']),top_k=5,candidates_per_unit=[len(r['candidates']) for r in result['recommendations']],complete=result['plan_complete'],shortage_ms=result['shortage_ms'],shots=len(result['shots']),duration_ms=p['duration_ms'],source_intervals_unique=True,online_image_calls=0,model_calls=[dict(task=c['task'],elapsed_ms=c['elapsed_ms'],images=c['images']) for c in context['calls']],warnings=context['warnings'],elapsed_seconds=round(time.monotonic()-started,2),output=str(folder))
    (folder/'summary.json').write_text(dumps(summary),encoding='utf8');(folder/'result.json').write_text(dumps(result),encoding='utf8');(folder/'context.json').write_text(dumps(context),encoding='utf8');print(dumps(summary),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--model-server',action='store_true');parser.add_argument('--live-benchmark',action='store_true');parser.add_argument('--title');args=parser.parse_args()
    if args.model_server:serve_model()
    elif args.live_benchmark:live_benchmark(args.title)
    else:prepare()
