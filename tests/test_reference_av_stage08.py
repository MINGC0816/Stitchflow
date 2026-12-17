"""Stage 08 integration with actual FFmpeg evidence and a deterministic fake provider.

No fake image analysis is persisted as real knowledge: these are isolated
synthetic test fixtures only, and the fake provider is never used in production.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from app.reference_av.reference_av_api import ReferenceAVAPI
from app.paths import PROJECT_ROOT
import shutil
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path

from app.reference_av.reference_av_service import ReferenceAVService
from app.reference_av.reference_av_media import settings
from app.reference_av.reference_av_learning import (parse_response,choose_frames,request_messages)
from app.reference_av.reference_av_store import ReferenceAVStore
from tests.test_reference_av_stage07 import seed


class FakeMultimodalLLM:
    def __init__(self, mode='valid'):
        self.calls=[]
        self.mode=mode
    def get(self):
        return {'model':'test-multimodal-fixture','has_api_key':True}
    def chat(self,messages,**kwargs):
        self.calls.append((messages,kwargs))
        payload=json.loads(messages[1]['content'][0]['text'])
        speech=payload['transcript_segments'][0]
        frames=[f for f in payload['frames'] if speech['start_ms']<=f['timestamp_ms']<speech['end_ms']]
        result={'experiences':[{'transcript_segment_ids':[speech['segment_id']],
            'frame_ids':[frames[0]['frame_id']], 'expression_intent':'测试表达意图',
            'visual_method':'测试迁移经验'}]}
        if self.mode=='fabricated':result['experiences'][0]['frame_ids']=['F999999']
        if self.mode=='forged_case':result['experiences'][0]['transcript_segment_ids']=['T999']
        return json.dumps(result,ensure_ascii=False)



class EvidenceTimestampTests(unittest.TestCase):
    """The model may select real frame IDs, but it never authors time."""
    def setUp(self):
        self.row={
            'shots':[{'shot_id':'S0001','start_ms':0,'end_ms':10_000},
                     {'shot_id':'S0002','start_ms':10_000,'end_ms':20_000}],
            'result':{'transcript_status':'missing','segments':[]}}
        self.frames=[{'frame_id':'F000001','shot_id':'S0001','timestamp_ms':5000},
                     {'frame_id':'F000002','shot_id':'S0001','timestamp_ms':5500},
                     {'frame_id':'F000003','shot_id':'S0002','timestamp_ms':12000}]

    def model(self, ids=None, **legacy_time):
        visual={'id':'V1','shot_id':'S0001',
                'frame_ids':ids if ids is not None else ['F000001'],
                'visual_facts':'确实可见的动作','actions':[],
                'scene':'真实场景'}
        visual.update(legacy_time)
        return json.dumps({'visual_segments':[visual],'av_cases':[]},ensure_ascii=False)

    def test_single_frame_uses_real_pts_only(self):
        visuals,cases=parse_response(self.model(),self.row,self.frames)
        self.assertEqual((visuals[0]['start_ms'],visuals[0]['end_ms']),(5000,5001))
        self.assertEqual(visuals[0]['time_basis'],'observed_frames')
        self.assertNotIn('limitations',visuals[0])
        self.assertNotIn('applicability_limits',visuals[0])
        self.assertEqual(visuals[0]['frame_ids'],['F000001'])
        self.assertFalse(cases)

    def test_multiple_frames_are_sorted_by_actual_pts(self):
        visuals,_=parse_response(self.model(['F000002','F000001']),self.row,self.frames)
        self.assertEqual((visuals[0]['start_ms'],visuals[0]['end_ms']),(5000,5501))
        self.assertEqual(visuals[0]['frame_ids'],['F000001','F000002'])

    def test_old_model_timestamps_ignored_even_if_outside_shot(self):
        a,_=parse_response(self.model(start_ms=-50000,end_ms=80000),self.row,self.frames)
        b,_=parse_response(self.model(start_ms=4000,end_ms=6000),self.row,self.frames)
        self.assertEqual((a[0]['start_ms'],a[0]['end_ms']),(5000,5001))
        self.assertEqual((b[0]['start_ms'],b[0]['end_ms']),(5000,5001))

    def test_other_shot_evidence_is_never_accepted(self):
        with self.assertRaisesRegex(ValueError,'其他镜头'):
            parse_response(self.model(['F000003']),self.row,self.frames)

    def test_fabricated_frame_still_rejected(self):
        with self.assertRaisesRegex(ValueError,'不存在的视觉证据帧'):
            parse_response(self.model(['F999999']),self.row,self.frames)

    def test_invalid_real_frame_timestamp_rejected(self):
        frames=[dict(f) for f in self.frames]
        frames[0]['timestamp_ms']=10000
        with self.assertRaisesRegex(ValueError,'不在所属镜头内'):
            parse_response(self.model(),self.row,frames)

    def test_case_uses_real_shot_asr_alignment_not_model_times(self):
        row=dict(self.row,alignments=[{'shot_id':'S0001','segment_id':'T0'}],
                 result={'transcript_status':'done','segments':[
                     {'segment_id':'T0','start_ms':6000,'end_ms':7000,'text':'测试口播'}]})
        case={'id':'C1','transcript_segment_ids':['T0'],'visual_segment_ids':['V1'],
              'expression_intent':'测试意图','relation_type':'atmosphere',
              'reason':'测试关联','transferable_experience':'测试经验'}
        body=json.loads(self.model(start_ms=-9999,end_ms=99000))
        body['av_cases']=[case]
        visuals,cases=parse_response(json.dumps(body,ensure_ascii=False),row,self.frames)
        self.assertEqual((visuals[0]['start_ms'],visuals[0]['end_ms']),(5000,5001))
        self.assertEqual(len(cases),1)
        row['alignments']=[]
        with self.assertRaisesRegex(ValueError,'真实镜头与口播对齐'):
            parse_response(json.dumps(body,ensure_ascii=False),row,self.frames)

    def test_prompt_requires_only_real_frame_ids(self):
        from app.reference_av.reference_av_learning import SYSTEM
        self.assertIn('时间由程序使用帧PTS确定',SYSTEM)
        self.assertNotIn('"start_ms":0,"end_ms":1000',SYSTEM)


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'需要本地FFmpeg')
class Stage08Tests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name)
        seed(self.root);self.fake=FakeMultimodalLLM()
        self.service=ReferenceAVService(self.root,llm=self.fake);self.addCleanup(self.service.close)
    def wait(self,task_id,kind='preprocess'):
        for _ in range(400):
            row=self.service.detail(task_id) if kind=='preprocess' else self.service.store.learning_get(task_id)
            if row['status'] not in ('queued','running'):return row
            time.sleep(.05)
        self.fail('任务未结束')
    def preprocess(self):
        r=self.service.enqueue('av-test',settings({'detector':'ffmpeg'}));row=self.wait(r['run_id'])
        self.assertEqual(row['status'],'done',row)
        return row
    def learn(self,pre):
        job=self.service.start_learning(pre['run_id']);return self.wait(job['learning_id'],'learn')
    def test_end_to_end_one_call_and_human_review(self):
        row=self.preprocess()
        with closing(sqlite3.connect(self.root/'collections.db')) as db: before=list(db.iterdump())
        result=self.learn(row)
        self.assertEqual(result['status'],'done',result)
        self.assertEqual(len(self.fake.calls),1)
        self.assertTrue(self.fake.calls[0][1]['stream'])
        self.assertTrue(any(part['type']=='image_url' for part in self.fake.calls[0][0][1]['content']))
        self.assertEqual(len(result['visual_segments']),1)
        self.assertEqual(result['visual_segments'][0]['time_basis'],'observed_frames')
        self.assertEqual(len(result['av_cases']),1)
        lid=result['learning_id']
        edited=self.service.edit_learning(row['run_id'],lid,'case','C1',{'visual_method':'人工核验后修正的配画方法','review_status':'verified'})
        self.assertEqual(edited['review_status'],'verified')
        self.assertEqual(self.service.store.learning_get(lid)['av_cases'][0]['visual_method'],'人工核验后修正的配画方法')
        with self.service.store.db() as db:
            original=json.loads(db.execute('SELECT original_body FROM av_expression_cases WHERE learning_id=?',(lid,)).fetchone()[0])
        self.assertEqual(original['visual_method'],'测试迁移经验')
        # A second run never silently overwrites earlier confirmed edits.
        result2=self.learn(row);self.assertNotEqual(result2['learning_id'],lid)
        self.assertEqual(self.service.store.learning_get(lid)['av_cases'][0]['review_status'],'verified')
        with closing(sqlite3.connect(self.root/'collections.db')) as db:self.assertEqual(before,list(db.iterdump()))
        with self.assertRaises(ValueError):self.service.edit_learning(row['run_id'],lid,'visual','V1',{'frame_ids':['F999999']})
    def test_no_transcript_learns_visual_only(self):
        with closing(sqlite3.connect(self.root/'collections.db')) as db,db:
            db.execute('DELETE FROM transcript_segments');db.execute('DELETE FROM transcripts')
        row=self.preprocess()
        with self.assertRaisesRegex(ValueError,'已有的有效转写'):
            self.service.start_learning(row['run_id'])
        self.assertFalse(self.fake.calls)
    def test_reject_fabricated_evidence_without_partial_commit(self):
        row=self.preprocess();self.fake.mode='fabricated';result=self.learn(row)
        self.assertEqual(result['status'],'failed',result)
        with self.service.store.db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM av_visual_segments').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM av_expression_cases').fetchone()[0],0)
    def test_reject_fake_asr_id(self):
        row=self.preprocess();self.fake.mode='forged_case';result=self.learn(row)
        self.assertEqual(result['status'],'failed',result)
    def test_stale_snapshot_blocks_learning_and_edits(self):
        row=self.preprocess();result=self.learn(row)
        with closing(sqlite3.connect(self.root/'collections.db')) as db,db:
            db.execute("UPDATE transcript_segments SET corrected_text='变化了' WHERE seq=0")
        self.assertTrue(self.service.detail(row['run_id'])['stale'])
        with self.assertRaises(ValueError):self.service.start_learning(row['run_id'])
        with self.assertRaises(ValueError):self.service.edit_learning(row['run_id'],result['learning_id'],'case','C1',{'review_status':'verified'})
    def test_recover_and_deduplicate(self):
        row=self.preprocess()
        a,reused=self.service.store.learning_create(row['run_id'],'av-test','fixture','v1')
        self.assertFalse(reused)
        b,reused=self.service.store.learning_create(row['run_id'],'av-test','fixture','v1')
        self.assertEqual(a,b);self.assertTrue(reused)
        self.service.store.recover();self.assertEqual(self.service.store.learning_get(a)['status'],'interrupted')
    def test_learning_http_api_and_source_binding(self):
        row=self.preprocess()
        api=ReferenceAVAPI(self.service,PROJECT_ROOT)
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def send_data(self,data,status=200,mime='application/json; charset=utf-8'):
                payload=json.dumps(data,ensure_ascii=False).encode()
                self.send_response(status);self.send_header('Content-Type',mime)
                self.send_header('Content-Length',str(len(payload)));self.end_headers();self.wfile.write(payload)
            def do_GET(self):api.handle(self,'GET')
            def do_POST(self):api.handle(self,'POST')
        http=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
        self.addCleanup(http.server_close);self.addCleanup(http.shutdown)
        root=f'http://127.0.0.1:{http.server_port}/api/reference-av/runs/{row["run_id"]}/learning'
        with urlopen(root) as response:self.assertEqual(json.load(response)['items'],[])
        req=Request(root,data=b'{}',headers={'Content-Type':'application/json'})
        with urlopen(req) as response:self.assertEqual(response.status,202);lid=json.load(response)['learning_id']
        finished=self.wait(lid,'learn');self.assertEqual(finished['status'],'done',finished)
        with urlopen(root) as response:
            result=json.load(response);self.assertEqual(result['latest']['learning_id'],lid)
        with urlopen(root+'/'+lid) as response:self.assertEqual(json.load(response)['av_cases'][0]['case_id'],'C1')
        edit=Request(root+'/'+lid+'/case/C1',data=json.dumps({'review_status':'verified'}).encode(),headers={'Content-Type':'application/json'})
        with urlopen(edit) as response:self.assertEqual(json.load(response)['review_status'],'verified')
        with self.assertRaises(HTTPError) as error:
            urlopen(Request(root,data=b'{}',headers={'Content-Type':'application/json','Origin':'https://evil.invalid'}))
        self.assertEqual(error.exception.code,403)
        with self.assertRaises(HTTPError) as error:
            urlopen(root.replace(row['run_id'],'0'*32)+'/'+lid)
        self.assertEqual(error.exception.code,404)

    def test_database_migration_is_additive(self):
        path=self.root/'reference_av.db'
        before=set()
        with closing(sqlite3.connect(path)) as db: before={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        ReferenceAVStore(path)
        with closing(sqlite3.connect(path)) as db: after={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertEqual(before,after)
        self.assertIn('av_learning_runs',after)


if __name__=='__main__':unittest.main()
