"""Actual encoded media with deterministic model/protocol fixtures; no paid requests."""
import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.production.production_service import ProductionService
from app.production.production_visual import ProductionVisual
from app.production.production_api import ProductionAPI
from app.production import production_content_v2 as schema
from app.shared.vector_index_v2 import VectorIndex,IndexPendingError,documents_hash
from app.shared.video_evidence_v2 import preprocess
from tests.test_reference_av_media import make_video
from tests.test_vector_index_v2 import NumericClient


class Model:
    def __init__(self):self.calls=[];self.mode='normal';self.config=dict(base_url='http://fixture.invalid',model='raw-fixture',temperature=.3,max_tokens=8000,timeout_seconds=30,has_api_key=True)
    def get(self):return dict(self.config)
    def chat(self,messages,**kwargs):
        assert kwargs['stream'] is True
        payload=json.loads(messages[1]['content'][0]['text']);self.calls.append(payload)
        frames=payload['frames'];a=frames[0]['frame_id'];b=frames[-1]['frame_id']
        quality=[dict(start_frame_id=a,end_frame_id=a,description='测试准备动作')]
        if payload['task']=='v2.raw.query':body=dict(queries=[dict(query_id='Q1',start_frame_id=a,end_frame_id=b,visual_query='测试真实画面')],quality_observations=quality)
        else:
            refs=[e['global_id'] for e in payload.get('experiences',[])][:1]
            use=dict(content='展示服装过程',visual_basis='连续展示服装的动作',matching_reason='通过商品动作承接服装展示',editing_method='保留展示动作并按过程连接',experience_ids=refs,evidence_frame_ids=[a,b])
            body=dict(quality_observations=quality,clips=[dict(start_frame_id=a,end_frame_id=b,visual_content='实际编码测试红蓝画面',suitable_contents=[use])])
            if self.mode=='visual_only':body['clips'][0]['suitable_contents']=[]
            if self.mode=='empty':body['clips']=[]
            if self.mode=='bad':body['clips'][0]['suitable_contents'][0]['evidence_frame_ids']=['F999999']
        if self.mode=='change_model':self.config['model']='changed'
        return dict(choices=[dict(finish_reason='stop',message=dict(content=json.dumps(body,ensure_ascii=False)))])


class Retrieval:
    def __init__(self,root):self.client=NumericClient();self.index=VectorIndex(root/'vectors.db');self.docs=[];self.calls=[];self.fail=False;self.no_matches=False
    def current_documents(self):return copy.deepcopy(self.docs)
    def production_snapshot(self):
        docs=self.current_documents()
        return dict(documents=docs,source_snapshot_hash=documents_hash(docs),generation_id='fixture' if docs else None,embedding_model=self.client.snapshot())
    def recall_for_production(self,queries,snapshot):
        self.calls.append(queries)
        if self.fail:raise RuntimeError('Embedding服务失败')
        cases=[] if self.no_matches else [d['metadata'] for d in snapshot['documents']]
        return dict(matches=[dict(query_id=q['query_id'],experience_ids=[e['global_id'] for e in cases]) for q in queries],experiences=cases,retrieval_trace={})


class RawTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        self.prod=ProductionService(self.root);self.model=Model();self.retrieval=Retrieval(self.root)
        self.raw=ProductionVisual(self.prod,self.model,retrieval=self.retrieval);self.prod.visual=self.raw;self.addCleanup(self.raw.close)
        source=self.root/'fixture.mp4';make_video(source);self.asset=self.prod.import_asset(source,'fixture.mp4')['asset']
    def finish(self,item):
        rid=item['analysis_id'];self.raw.futures[rid].result(timeout=30);return self.raw.get(rid)
    def analyze(self,**kwargs):return self.finish(self.raw.enqueue(self.asset['id'],**kwargs))
    def references(self):
        c=dict(global_id='L:C1',learning_id='L',case_id='C1',video_id='ref',visual_content='测试画面',
            visual_method='逐件展开并调整对象细节',matching_reason='通过处理细节承接日常投入',
            target_expression='认真处理日常细节',editing_method='按展开与调整顺序连接',original_text='把日常小事做好')
        self.retrieval.docs=[dict(document_id='L:C1',metadata=c)]
    def test_no_reference_and_empty_library_are_one_call_and_real_ranges(self):
        job=self.analyze(use_references=True);self.assertEqual(job['status'],'done',job)
        self.assertEqual([p['task'] for p in self.model.calls],['v2.raw.direct'])
        self.assertEqual(job['result']['actual_mode'],'direct');clips=self.raw.clips([self.asset['id']]);self.assertEqual(len(clips),1)
        m,_=self.raw.v2.evidence(job['result']);self.assertEqual(clips[0]['end_ms'],m['duration_ms'])
        self.assertEqual(clips[0]['suitable_contents'][0]['experience_ids'],[])
        hits=self.raw.v2.search(['展示画面'],'raw_usage',[self.asset['id']]);self.assertEqual(len(hits[0]),1)
        self.assertEqual(self.raw.v2.search(['展示画面'],'raw_visual',[]),[[]])
        self.assertEqual(self.raw.enqueue(self.asset['id'])['analysis_id'],job['id'])
    def test_reference_query_association_and_first_pass_reuse(self):
        self.references();first=self.analyze();self.assertEqual(first['status'],'done',first)
        self.assertEqual([p['task'] for p in self.model.calls],['v2.raw.query','v2.raw.usage'])
        clip=first['result']['clips'][0];self.assertEqual(clip['suitable_contents'][0]['experience_ids'],['L:C1'])
        sent=self.model.calls[-1]['experiences'][0]
        for field in ('visual_method','matching_reason','target_expression','editing_method','original_text'):
            self.assertEqual(sent[field],self.retrieval.docs[0]['metadata'][field])
        self.assertEqual(self.retrieval.calls[0][0]['query_id'],'Q1')
        second=self.analyze(force=True);self.assertEqual(second['status'],'done',second)
        self.assertEqual(len([p for p in self.model.calls if p['task']=='v2.raw.query']),1)
        self.assertEqual(second['result']['query_reused_from'],first['id'])
        third=self.analyze(force=True,use_references=False);self.assertEqual(third['status'],'done',third)
        self.assertEqual(self.model.calls[-1]['queries'],[])
    def test_reference_failure_is_explicit_then_direct_retry(self):
        self.references();self.retrieval.fail=True
        bad=self.analyze();self.assertEqual(bad['status'],'failed');self.assertIn('Embedding',bad['error'])
        good=self.analyze(use_references=False);self.assertEqual(good['status'],'done',good)

    def test_reference_filter_empty_is_recorded_without_fabricated_experiences(self):
        self.references();self.retrieval.no_matches=True;job=self.analyze()
        self.assertEqual(job['status'],'done',job);self.assertEqual(job['result']['actual_mode'],'references_no_matches')
        self.assertEqual(job['result']['clips'][0]['suitable_contents'][0]['experience_ids'],[])
        self.assertEqual(len(self.model.calls),2)

    def test_reference_growth_during_analysis_uses_the_original_snapshot(self):
        self.references();original=self.model.chat
        def chat(*args,**kwargs):
            value=original(*args,**kwargs)
            self.retrieval.docs.append(dict(document_id='new',metadata=dict(global_id='new',visual_content='新增画面')))
            return value
        self.model.chat=chat;job=self.analyze()
        self.assertEqual(job['status'],'done',job)
        self.assertEqual(job['result']['input']['reference_count'],1)
        self.assertEqual(job['result']['clips'][0]['suitable_contents'][0]['experience_ids'],['L:C1'])

    def test_updated_query_prompt_reuses_frames_and_generates_action_query(self):
        first=self.analyze(use_references=False);self.references()
        hashes=self.raw.v2.prompt_hashes();hashes['raw_visual_query.md']='new observation prompt'
        with patch.object(self.raw.v2,'prompt_hashes',return_value=hashes),patch('app.production.production_raw_v2.media.preprocess',side_effect=AssertionError('Unexpected frame extraction')):
            second=self.analyze(force=True)
        self.assertEqual(second['status'],'done',second)
        self.assertEqual(second['result']['preprocess_reused_from'],first['id'])
        self.assertNotIn('query_reused_from',second['result'])
        self.assertEqual([p['task'] for p in self.model.calls],['v2.raw.direct','v2.raw.query','v2.raw.usage'])
        self.assertEqual(second['result']['clips'][0]['suitable_contents'][0]['visual_basis'],'连续展示服装的动作')

    def test_source_change_during_model_call_never_publishes(self):
        original=self.model.chat
        def chat(*args,**kwargs):
            output=original(*args,**kwargs);self.prod.path(self.asset['path']).write_bytes(b'changed');return output
        self.model.chat=chat;job=self.analyze(use_references=False);self.assertEqual(job['status'],'failed')
        self.assertEqual(self.raw.clips([self.asset['id']]),[])
    def test_index_failure_both_active_stay_old_and_retry_no_visual_call(self):
        original=self.analyze(use_references=False);old={k:self.retrieval.index.active(k)['generation_id'] for k in ('raw_usage','raw_visual')}
        real=self.retrieval.index.build
        def build(kind,*args,**kwargs):
            if kind=='raw_visual':raise RuntimeError('fixture index failure')
            return real(kind,*args,**kwargs)
        with patch.object(self.retrieval.index,'build',side_effect=build):failed=self.analyze(force=True,use_references=False)
        self.assertEqual(failed['status'],'index_failed',failed)
        self.assertEqual({k:self.retrieval.index.active(k)['generation_id'] for k in old},old)
        self.assertEqual(self.raw.clips([self.asset['id']])[0]['analysis_id'],original['id'])
        calls=len(self.model.calls);retried=self.finish(self.raw.v2.retry_index(failed['id']));self.assertEqual(retried['status'],'done',retried)
        self.assertEqual(len(self.model.calls),calls)

    def test_duplicate_request_during_index_build_reuses_active_run(self):
        import threading
        entered=threading.Event();release=threading.Event();real=self.retrieval.index.build
        def build(*args,**kwargs):
            entered.set();release.wait(20);return real(*args,**kwargs)
        with patch.object(self.retrieval.index,'build',side_effect=build):
            request=self.raw.enqueue(self.asset['id'],use_references=False)
            try:
                self.assertTrue(entered.wait(20))
                duplicate=self.raw.enqueue(self.asset['id'],use_references=False)
                self.assertEqual(duplicate['analysis_id'],request['analysis_id']);self.assertTrue(duplicate['reused'])
                self.assertEqual(len(self.raw.futures),1)
            finally:release.set()
            self.assertEqual(self.finish(request)['status'],'done')
    def test_empty_and_visual_only_replace_old_effective_clips(self):
        self.analyze(use_references=False);self.model.mode='visual_only'
        visual=self.analyze(force=True,use_references=False);self.assertEqual(visual['status'],'done',visual)
        self.assertEqual(self.raw.clips([self.asset['id']])[0]['suitable_contents'],[])
        self.assertEqual(self.raw.v2.search(['画面'],'raw_usage'),[[]]);self.assertTrue(self.raw.v2.search(['画面'],'raw_visual')[0])
        self.model.mode='empty';empty=self.analyze(force=True,use_references=False);self.assertEqual(empty['status'],'done',empty)
        result=self.raw.asset_result(self.asset['id']);self.assertEqual(result['items'],[]);self.assertEqual(result['analysis']['id'],empty['id'])
        self.assertTrue(self.raw.asset_result(self.asset['id'],visual['id'])['items'])
    def test_illegal_evidence_model_change_source_change_and_history(self):
        good=self.analyze(use_references=False);self.model.mode='bad'
        bad=self.analyze(force=True,use_references=False);self.assertEqual(bad['status'],'failed')
        self.assertEqual(self.raw.clips([self.asset['id']])[0]['analysis_id'],good['id'])
        self.model.mode='change_model';changed=self.analyze(force=True,use_references=False);self.assertEqual(changed['status'],'failed')
        self.prod.path(self.asset['path']).write_bytes(b'changed');self.assertEqual(self.raw.clips([self.asset['id']]),[])
        history=self.raw.asset_result(self.asset['id'],good['id']);self.assertTrue(history['stale']);self.assertTrue(history['items'])
    def test_api_modes_and_only_index_retry(self):
        api=ProductionAPI(self.prod,self.root)
        with self.assertRaises(ValueError):api.dispatch('POST',['visual-runs'],{},dict(asset_ids=[self.asset['id']],use_references='yes'))
        result,status=api.dispatch('POST',['visual-runs'],{},dict(asset_ids=[self.asset['id']],use_references=False));job=self.finish(result['items'][0]);self.assertEqual(job['status'],'done',job)
        result,status=api.dispatch('POST',['raw-search'],{},dict(queries=['画面'],kind='raw_visual',asset_ids=[]));self.assertEqual(result['results'],[[]])

    def test_restart_and_migration_preserve_v2_fields(self):
        import sqlite3
        from contextlib import closing
        from app.shared.visual_knowledge_migration import migrate
        job=self.analyze(use_references=False);self.raw.close()
        other=ProductionVisual(self.prod,self.model,retrieval=self.retrieval);self.addCleanup(other.close);self.prod.visual=other
        self.assertEqual(other.get(job['id'])['result']['quality_observations'],job['result']['quality_observations'])
        path=self.root/'migration-fixture.db'
        v2=dict(version='v2.0.raw',quality_issues=['保留'],usage_conditions=['保留'])
        with closing(sqlite3.connect(path)) as db,db:
            db.execute('CREATE TABLE production_visual_runs(body TEXT)');db.execute('INSERT INTO production_visual_runs(body) VALUES(?)',(json.dumps(v2),))
            db.execute('INSERT INTO production_visual_runs(body) VALUES(?)',(json.dumps(dict(quality_issues=['旧版清理'])),))
        migrate(path)
        with closing(sqlite3.connect(path)) as db:
            rows=[json.loads(r[0]) for r in db.execute('SELECT body FROM production_visual_runs ORDER BY rowid')]
        self.assertEqual(rows[0],v2);self.assertNotIn('quality_issues',rows[1])

    def test_actual_http_frame_range_and_foreign_frame(self):
        from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
        from urllib.request import Request,urlopen
        from urllib.error import HTTPError
        from app.paths import PROJECT_ROOT
        import threading
        job=self.analyze(use_references=False);adapter=ProductionAPI(self.prod,PROJECT_ROOT)
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def send_data(self,value,status=200,mime='application/json'):
                data=value if isinstance(value,bytes) else json.dumps(value).encode()
                self.send_response(status);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
            def do_GET(self):adapter.handle(self,'GET')
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        base=f'http://127.0.0.1:{server.server_port}/api/production/visual-runs/{job["id"]}/frames/'
        with urlopen(Request(base+'F000001',headers={'Range':'bytes=0-1'})) as response:self.assertEqual(response.status,206);self.assertEqual(response.read(),b'\xff\xd8')
        with self.assertRaises(HTTPError) as caught:urlopen(base+'F999999')
        self.assertEqual(caught.exception.code,404)


class ParseTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);root=Path(temp.name)
        path=root/'fixture.mp4';make_video(path);self.m=preprocess(path,'asset','run',root/'evidence');self.frames=self.m['frames']
    def test_evidence_dedup_no_interval_union_and_quality(self):
        a=self.frames[0]['frame_id'];b=self.frames[2]['frame_id'];c=self.frames[3]['frame_id'];d=self.frames[-1]['frame_id']
        use=dict(content='相同用途',visual_basis='可见动作',matching_reason='动作承接意思',editing_method='按过程连接',experience_ids=[],evidence_frame_ids=[a])
        body=dict(quality_observations=[dict(start_frame_id=b,end_frame_id=c,description='中断')],clips=[
            dict(start_frame_id=a,end_frame_id=b,visual_content='前过程',suitable_contents=[use,dict(use,evidence_frame_ids=[b])]),
            dict(start_frame_id=c,end_frame_id=d,visual_content='后过程',suitable_contents=[dict(use,evidence_frame_ids=[c])])])
        result=schema.parse_usage(body,self.m,self.frames,'analysis','asset');self.assertEqual(len(result['clips']),2)
        self.assertEqual(len(result['clips'][0]['suitable_contents']),1);self.assertEqual(result['clips'][0]['suitable_contents'][0]['evidence_frame_ids'],[a,b])
        body['clips'][0]['suitable_contents'][0]['experience_ids']=['not-provided']
        with self.assertRaises(ValueError):schema.parse_usage(body,self.m,self.frames,'analysis','asset')

if __name__=='__main__':unittest.main()
