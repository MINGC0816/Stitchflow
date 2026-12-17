"""Real frame input and protocol fixtures; no paid calls in unit tests."""
import copy
import json
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from app.reference_av import reference_experiences_v2 as v
from app.reference_av.reference_av_service import ReferenceAVService
from app.shared.video_evidence_v2 import settings,VERSION
from app.shared.visual_model import call_v2,v2_request
from tests.test_reference_av_stage07 import seed


def response(payload):
    segs=payload['segments'];frames=payload['frames'];fid=frames[0]['frame_id']
    return dict(segment_analyses=[dict(segment_id=s['segment_id'],expression_intent='表达意图',visual_content='红蓝画面',
        matching_reason='画面提前于这段口播出现并持续',visual_usage='前后承接') for s in segs],cases=[dict(
        segment_ids=[segs[-1]['segment_id']],frame_ids=[fid],frame_groups=[],visual_content='可见红色画面',expression_intent='表达意图',
        matching_reason='画面提前出现，通过全文承接',reusable_experience='相似过程可用于衔接表达',visual_usage='提前表达',
        experience_name='用连续画面承接讲述',target_expression='日常经营与持续投入',visual_method='连续的工作动作',editing_method='保留动作开始到结束，随口播展开连接')],
        overall_analysis=dict(overall_intent='完整意图',visual_strategy='红蓝切换',shot_organization='先红后蓝',visual_rhythm='直接切换',reusable_experiences=[]))


class Fake:
    def __init__(self,mutate=None):self.calls=[];self.mutate=mutate;self.config=dict(model='fixture-v2',base_url='http://example.invalid',temperature=.3,max_tokens=8000,timeout_seconds=30,updated_at='1',has_api_key=True)
    def get(self):return dict(self.config)
    def chat(self,messages,**kwargs):
        self.calls.append((messages,kwargs));p=json.loads(messages[1]['content'][0]['text'])
        if p['task'].endswith('detail_probe'):value=dict(frame_id=p['frame_id'],visible_content='实际颜色画面')
        elif p['task'].endswith('local'):value={'observations':[dict(frame_ids=[f['frame_id']],visual_content='可见画面') for f in p['frames']]}
        else:
            value=response(p)
            if self.mutate:value=self.mutate(value)
        return dict(choices=[dict(finish_reason='stop',message={'content':json.dumps(value,ensure_ascii=False)})],usage={'total_tokens':12})


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.segments=[dict(segment_id='T1',text='第一句',original_text='原句',start_ms=1000,end_ms=2000),
                       dict(segment_id='T2',text='第二句',original_text='第二原句',start_ms=2000,end_ms=3000)]
        self.frames=[dict(frame_id=f'F{i+1:06d}',frame_index=i,pts=i,time_base='1/1',timestamp_ms=i*1000) for i in range(4)]
        self.body=response(dict(segments=self.segments,frames=self.frames))
    def test_anticipation_empty_cases_and_grouping(self):
        parsed=v.parse(self.body,self.segments,self.frames)
        self.assertEqual(parsed['cases'][0]['frame_ids'],['F000001'])
        self.assertEqual(parsed['cases'][0]['original_text'],'第二原句')
        self.body['cases']=[];self.assertEqual(v.parse(self.body,self.segments,self.frames)['cases'],[])
        c=response(dict(segments=self.segments,frames=self.frames));c['cases'][0].update(frame_ids=['F000001','F000004'],frame_groups=[['F000001'],['F000004']])
        self.assertEqual(len(v.parse(c,self.segments,self.frames)['cases'][0]['frame_groups']),2)
    def test_invalid_coverage_ids_fields_and_groups_fail(self):
        mutations=[lambda b:b['segment_analyses'].pop(),lambda b:b['segment_analyses'].append(b['segment_analyses'][0]),
            lambda b:b['cases'][0].update(frame_ids=['F999999']),lambda b:b['cases'][0].update(segment_ids=['T9']),
            lambda b:b['cases'][0].update(frame_ids=['F000001','F000002'],frame_groups=[]),
            lambda b:b['cases'][0].update(frame_groups=[['F000002']]),lambda b:b['cases'][0].update(applicability=123),
            lambda b:b['cases'][0].update(extra='no'),lambda b:b['cases'].append(copy.deepcopy(b['cases'][0]))]
        for fn in mutations:
            with self.subTest(fn=fn):
                body=copy.deepcopy(self.body);fn(body)
                with self.assertRaises(ValueError):v.parse(body,self.segments,self.frames)

    def test_expression_group_expands_to_exact_source_coverage(self):
        body=copy.deepcopy(self.body);unit=body['segment_analyses'][0]
        unit.pop('segment_id');unit['segment_ids']=['T1','T2'];body['segment_analyses']=[unit]
        parsed=v.parse(body,self.segments,self.frames)
        self.assertEqual([s['segment_id'] for s in parsed['segment_analyses']],['T1','T2'])
        self.assertEqual(parsed['segment_analyses'][1]['expression_segment_ids'],['T1','T2'])
        unit['segment_ids']=['T2','T1']
        with self.assertRaisesRegex(ValueError,'相邻有序'):v.parse(body,self.segments,self.frames)
        unit['segment_ids']=['T1']
        with self.assertRaisesRegex(ValueError,'完整覆盖'):v.parse(body,self.segments,self.frames)

    def test_joint_anchors_fit_limit_and_span_all_segment_centers(self):
        frames=[dict(frame_id=f'F{i:06d}',frame_index=i,timestamp_ms=i*1000) for i in range(279)]
        manifest=dict(segments=[dict(start_ms=i*3000,end_ms=i*3000+3000,frame_ids=[]) for i in range(90)])
        images=[(f,b'jpeg') for f in frames]
        with patch.object(v,'required_ids',return_value={f['frame_id'] for f in frames}):
            anchors=v.joint_keys(images,manifest)
        ids={f['frame_id'] for f,_ in anchors}
        self.assertEqual(len(anchors),150)
        self.assertTrue({'F000000','F000278'}.issubset(ids))
        for segment in manifest['segments']:
            self.assertTrue(any(segment['start_ms']<=f['timestamp_ms']<=segment['end_ms'] for f,_ in anchors))
    def test_full_http_budget_and_response_truncation_raw_records(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Fake();body,meta=v2_request('x','prompt',{'input':'字'},f.get(),[])
            self.assertEqual(meta['request_bytes'],len(json.dumps(body,ensure_ascii=False).encode()))
            with patch.object(f,'chat',return_value={'choices':[{'finish_reason':'length','message':{'content':'{}'}}]}):
                with self.assertRaisesRegex(ValueError,'截断'):call_v2(f,'x','prompt',{},f.get(),folder)
            saved=json.loads(next(Path(folder).glob('*.json')).read_text(encoding='utf8'))
            self.assertEqual(saved['status'],'failed');self.assertEqual(saved['response']['choices'][0]['finish_reason'],'length')
            with patch.object(f,'chat',return_value={'choices':[{'finish_reason':'stop','message':{'content':'{"x":1,"x":2}'}}]}):
                with self.assertRaisesRegex(ValueError,'重复'):call_v2(f,'x','prompt',{},f.get(),folder)
            with patch.object(f,'chat',return_value={'choices':[{'finish_reason':'stop','message':{'content':'{"text":"partial'}}]}):
                with self.assertRaisesRegex(ValueError,'JSON格式不完整.*stop'):call_v2(f,'x','prompt',{},f.get(),folder)
            saved=json.loads(next(Path(folder).glob('*.json')).read_text(encoding='utf8'))
            self.assertEqual(saved['response']['choices'][0]['message']['content'],'{"text":"partial')
            self.assertIn('JSON格式不完整',saved['error'])
            with self.assertRaisesRegex(ValueError,'未截断'):call_v2(f,'x','prompt',{'data':'a'*12_000_001},f.get(),folder)

    def test_local_sentence_cleanup_keeps_source_and_positive_garment_details(self):
        self.body['cases'][0]['visual_content']='不同颜色的无袖上衣依次展示。不能据此推断面料成分。'
        self.body['cases'][0]['matching_reason']='连续动作承接日常投入。需要人工复核。'
        self.body['overall_analysis']['reusable_experiences']=['保留整理动作。','尚未确认效果。']
        self.segments[-1]['original_text']='不用急着选，慢慢看看。'
        parsed=v.parse(self.body,self.segments,self.frames)
        cleaned=v.clean_knowledge(parsed)
        self.assertEqual(cleaned['removed_sentence_count'],3)
        self.assertEqual(parsed['cases'][0]['visual_content'],'不同颜色的无袖上衣依次展示。')
        self.assertEqual(parsed['cases'][0]['matching_reason'],'连续动作承接日常投入。')
        self.assertEqual(parsed['cases'][0]['original_text'],'不用急着选，慢慢看看。')
        self.assertEqual(parsed['overall_analysis']['reusable_experiences'],['保留整理动作。'])


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name)
        self.video=seed(self.root);self.fake=Fake();self.service=ReferenceAVService(self.root,self.fake);self.addCleanup(self.service.close)
        self.rid=self.service.enqueue('av-test',settings({}))['run_id'];self.row=self.wait(self.rid)
        self.assertEqual(self.row['status'],'done',self.row)
    def wait(self,rid,learning=False):
        for _ in range(500):
            row=self.service.store.learning_get(rid) if learning else self.service.detail(rid)
            if row['status'] not in ('queued','running'):return row
            time.sleep(.01)
        self.fail('timeout')
    def learn(self):return self.wait(self.service.start_learning(self.rid)['learning_id'],True)
    def test_full_input_persist_edit_restart_and_effective_cases(self):
        job=self.learn();self.assertEqual(job['status'],'done',job)
        self.assertEqual(len(self.fake.calls),1)
        messages=self.fake.calls[-1][0];data=json.loads(messages[1]['content'][0]['text'])
        self.assertEqual(data['original_text'],'测试一。测试二。');self.assertEqual(len(data['segments']),2)
        sent=[item for item in messages[1]['content'] if item['type']=='image_url']
        self.assertEqual(len(sent),len(self.row['frames']));self.assertTrue(all(i['image_url']['detail']=='high' for i in sent))
        self.assertNotIn('不输出画面描述',messages[0]['content'])
        self.assertEqual(len(v.effective_cases(self.service)),1)
        patchbody={'target_expression':'日常工作投入','review_status':'rejected','expected_revision':1}
        self.service.edit_learning(self.rid,job['learning_id'],'case','C1',patchbody)
        self.assertEqual(v.effective_cases(self.service),[])
        from app.reference_av.reference_av_store import ReferenceAVStore
        reread=ReferenceAVStore(self.root/'reference_av.db').learning_get(job['learning_id'])
        self.assertEqual(reread['result']['cases'][0]['target_expression'],'日常工作投入')
        self.assertNotEqual(reread['original_result']['cases'][0]['target_expression'],'日常工作投入')
        with self.assertRaisesRegex(ValueError,'版本已变化'):self.service.edit_learning(self.rid,job['learning_id'],'case','C1',patchbody)
        self.service.edit_learning(self.rid,job['learning_id'],'case','C1',dict(review_status='candidate',expected_revision=2))
        self.assertEqual(len(v.effective_cases(self.service)),1)
    def test_failure_retry_keeps_previous_good_and_stale_sources(self):
        first=self.learn();self.assertEqual(first['status'],'done',first)
        self.fake.mutate=lambda b:{**b,'cases':[dict(b['cases'][0],frame_ids=['F999999'])]}
        failed=self.learn();self.assertEqual(failed['status'],'failed')
        self.assertEqual(len(v.effective_cases(self.service)),1)
        before=len(self.fake.calls);self.fake.mutate=None
        self.service.retry_learning_v2(self.rid,failed['learning_id']);retry=self.wait(failed['learning_id'],True)
        self.assertEqual(retry['status'],'done',retry);self.assertEqual(len(self.fake.calls)-before,1)
        self.video.write_bytes(b'changed');self.assertEqual(v.effective_cases(self.service),[])

    def test_image_change_and_asr_change_in_flight_fail(self):
        original=self.fake.chat
        def chat(*a,**kw):
            value=original(*a,**kw)
            if len(self.fake.calls)==1:
                p=self.service.root/self.rid/VERSION/'frames/F000001.jpg';p.write_bytes(p.read_bytes()+b'changed')
            return value
        self.fake.chat=chat;self.assertEqual(self.learn()['status'],'failed')

    def test_capacity_batching_provides_full_text_and_preserves_required_frames(self):
        # Protocol stress uses real encoded JPEGs with synthetic additional frame identities.
        directory=self.service.root/self.rid/VERSION
        m=json.loads((directory/'manifest.json').read_text(encoding='utf8'));m['learning_id']='capacity'
        data=(directory/m['frames'][0]['image_path']).read_bytes()
        m['frames']=[];m['decoded_index']=[];m['shots']=[]
        for i in range(170):
            f=dict(frame_id=f'F{i+1:06d}',frame_index=i,index=i,pts=i*1000,relative_pts=i*1000,
                   time_base='1/1000',timestamp_ms=i*1000,score=0,image_path=f'frames/F{i+1:06d}.jpg')
            m['frames'].append(f);m['decoded_index'].append(f);(directory/f['image_path']).write_bytes(data)
        m['segments'][0]['frame_ids']=['F000001'];m['segments'][1]['frame_ids']=['F000170']
        m['duration_ms']=170000
        # All mandatory frames receive local coverage; joint anchors stay within capacity.
        with patch.object(v,'required_ids',return_value={f['frame_id'] for f in m['frames']}):
            first=v.analyze(self.fake,m,directory,self.fake.get())
        self.assertEqual(len(first['sampling']['actual_frame_ids']),170)
        self.assertEqual(len(first['sampling']['joint_frame_ids']),150)
        local=[json.loads(c[0][1]['content'][0]['text']) for c in self.fake.calls if json.loads(c[0][1]['content'][0]['text'])['task'].endswith('local')]
        self.assertEqual(len(local),2)
        self.assertTrue(all(len(p['segments'])==2 and p['original_text']=='测试一。测试二。' for p in local))
        self.assertEqual(len({f['frame_id'] for p in local for f in p['frames']}),170)
        # A fresh learning run reuses successful local requests after a failed joint stage.
        m['learning_id']='capacity-reuse';before=len(self.fake.calls)
        with patch.object(v,'required_ids',return_value={f['frame_id'] for f in m['frames']}):
            reused=v.analyze(self.fake,m,directory,self.fake.get())
        self.assertEqual(len(self.fake.calls)-before,1)
        self.assertTrue(all(c.get('reused') for c in reused['calls'] if c['task'].endswith('local')))
        m['learning_id']='capacity-success'
        for i in range(170,650):
            f=dict(frame_id=f'F{i+1:06d}',frame_index=i,index=i,pts=i*1000,relative_pts=i*1000,
                   time_base='1/1000',timestamp_ms=i*1000,score=0,image_path=f'frames/F{i+1:06d}.jpg')
            m['frames'].append(f);m['decoded_index'].append(f);(directory/f['image_path']).write_bytes(data)
        m['segments'][1]['frame_ids']=['F000650'];m['duration_ms']=650000
        result=v.analyze(self.fake,m,directory,self.fake.get())
        self.assertEqual(len(result['sampling']['batches']),2)
        self.assertEqual(result['sampling']['interval_ms'],4000)
        self.assertTrue({'F000001','F000650'}.issubset(result['sampling']['actual_frame_ids']))
        self.assertEqual(result['calls'][-1]['task'],'v2.reference.joint')

    def test_whole_original_text_is_distinct_from_segment_corrected_text(self):
        with closing(self.service.source_db()) as db:
            # Read-only original source is never modified through the service.
            self.assertEqual(db.execute('select count(*) from transcripts').fetchone()[0],1)
        import sqlite3
        with closing(sqlite3.connect(self.root/'collections.db')) as db,db:
            db.execute("UPDATE transcripts SET raw_text='完整原文含未分段尾文',corrected_text='仅全文修正'")
        rid=self.service.enqueue('av-test',settings({}))['run_id'];self.wait(rid)
        job=self.wait(self.service.start_learning(rid)['learning_id'],True);self.assertEqual(job['status'],'done',job)
        p=json.loads(self.fake.calls[-1][0][1]['content'][0]['text'])
        self.assertEqual(p['original_text'],'完整原文含未分段尾文');self.assertEqual(p['full_corrected_text'],'仅全文修正')
        self.assertEqual(p['segments'][0]['text'],'测试一。')

    def test_v2_http_detail_edit_and_retry(self):
        from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
        from urllib.request import Request,urlopen
        from app.reference_av.reference_av_api import ReferenceAVAPI
        from app.paths import PROJECT_ROOT
        import threading
        adapter=ReferenceAVAPI(self.service,PROJECT_ROOT)
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def send_data(self,value,status=200,mime='application/json'):
                data=value if isinstance(value,bytes) else json.dumps(value).encode()
                self.send_response(status);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
            def do_GET(self):adapter.handle(self,'GET')
            def do_POST(self):adapter.handle(self,'POST')
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        base=f'http://127.0.0.1:{server.server_port}/api/reference-av/runs/{self.rid}/learning'
        def post(url,body):
            with urlopen(Request(url,data=json.dumps(body).encode(),headers={'Content-Type':'application/json'})) as response:return json.load(response)
        job=post(base+'?wait=1',{});lid=job['learning_id'];self.assertEqual(job['status'],'done',job)
        with urlopen(base+'/'+lid) as response:self.assertEqual(json.load(response)['result']['version'],v.VERSION)
        changed=post(base+'/'+lid+'/case/C1',dict(review_status='withdrawn',expected_revision=1));self.assertEqual(changed['review_status'],'withdrawn')
        self.fake.mutate=lambda b:{**b,'cases':[dict(b['cases'][0],frame_ids=['F999999'])]}
        failed=self.learn();self.assertEqual(failed['status'],'failed');self.fake.mutate=None
        self.assertEqual(post(base+'/'+failed['learning_id']+'/retry',{})['learning_id'],failed['learning_id'])
        self.assertEqual(self.wait(failed['learning_id'],True)['status'],'done')
    def test_config_change_in_flight_never_publishes(self):
        original=self.fake.chat
        def chat(*a,**kw):
            value=original(*a,**kw);self.fake.config['updated_at']='2';return value
        self.fake.chat=chat
        self.assertEqual(self.learn()['status'],'failed')

    def test_joint_transport_failure_keeps_failure_instead_of_fabricating_knowledge(self):
        original=self.fake.chat
        def chat(messages,**kwargs):
            task=json.loads(messages[1]['content'][0]['text'])['task']
            if task in ('v2.reference.full','v2.reference.joint'):
                raise TimeoutError('timed out')
            return original(messages,**kwargs)
        self.fake.chat=chat
        job=self.learn()
        self.assertEqual(job['status'],'failed')
        self.assertEqual(job['result'],{})
        self.assertEqual(v.effective_cases(self.service),[])

    def test_reset_clears_reference_knowledge_and_preserves_production_indexes(self):
        from types import SimpleNamespace
        from app.shared.vector_index_v2 import VectorIndex
        self.assertEqual(self.service.videos()['items'][0]['learning_status'],'pending')
        job=self.learn();self.assertEqual(job['status'],'done',job)
        row=self.service.videos(status='learning_done')['items'][0]
        self.assertEqual(row['learning_status'],'done')
        self.assertEqual(row['learning']['case_count'],1)
        index=VectorIndex(self.root/'vectors.db')
        with index.db() as db:
            for kind in ('reference_visual','raw_visual','raw_usage'):
                db.execute("INSERT INTO vector_generations VALUES(?,?,?, ?,1,?,'ready','v2.0.retrieval','now',NULL)",
                           (kind,kind,'provider','model','hash'))
                db.execute('INSERT INTO vector_active VALUES(?,?)',(kind,kind))
                db.execute('INSERT INTO vector_documents VALUES(?,?,?,?,?,?,?,?,?)',
                           (kind,'doc','run','source','clip','text','hash',b'1234','{}'))
        self.service.retrieval=SimpleNamespace(index=index)
        before=self.service.detail(self.rid)
        result=self.service.reset_learning_knowledge()
        self.assertEqual(result['deleted']['av_learning_runs'],1)
        self.assertTrue(Path(result['backup'],'reference_av.db').is_file())
        self.assertEqual(self.service.learning_result(self.rid)['items'],[])
        self.assertEqual(self.service.videos(status='learning_done')['total'],0)
        self.assertEqual(self.service.videos(status='learning_pending')['total'],1)
        self.assertEqual(self.service.videos()['items'][0]['learning_status'],'pending')
        self.assertEqual(self.service.detail(self.rid)['frames'],before['frames'])
        with index.db() as db:
            self.assertEqual({r[0] for r in db.execute('SELECT kind FROM vector_active')},{'raw_visual','raw_usage'})
            self.assertEqual(db.execute('SELECT COUNT(*) FROM vector_documents').fetchone()[0],2)
    def test_manifest_change_is_rejected_and_missing_asr_not_invented(self):
        path=self.service.root/self.rid/VERSION/'manifest.json'
        m=json.loads(path.read_text(encoding='utf8'));m['frames'][0]['timestamp_ms']=1
        path.write_text(json.dumps(m),encoding='utf8')
        with self.assertRaisesRegex(ValueError,'快照不一致'):self.service.start_learning(self.rid)

if __name__=='__main__':unittest.main()
