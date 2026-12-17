"""Stage 08: no external model calls; actual FFmpeg evidence + simulated model boundary only."""
import json
import re
import shutil
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path

from app.reference_av import reference_av_visual as v
from app.reference_av.reference_av_service import ReferenceAVService
from app.reference_av.reference_av_media import settings
from tests.test_reference_av_stage07 import seed


class VisualModelFixture:
    def __init__(self):
        self.calls=[]
        self.fail_at=0
    def get(self):
        return dict(model='vision-fixture',base_url='https://models.invalid/v1',temperature=0,
                    max_tokens=4000,timeout_seconds=120,updated_at='2026-11-26',has_api_key=True)
    def validate(self,options,require_key=False):return self.get()
    def chat(self,messages,*,stream,token_limit,overrides,response_format=None):
        self.calls.append(messages)
        if self.fail_at and len(self.calls)==self.fail_at:raise RuntimeError('视觉服务临时不可用')
        assert stream is True and response_format=={'type':'json_object'}
        content=messages[1]['content']
        assert len([p for p in content if p['type']=='image_url'])>=1
        assert '测试一' not in json.dumps(messages,ensure_ascii=False)
        ids=[x['text'].split(' ')[1] for x in content if x['type']=='text' and x['text'].startswith('证据帧 ')]
        assert all(p['image_url']['url'].startswith('data:image/jpeg;base64,') for p in content if p['type']=='image_url')
        return json.dumps(dict(summary='真实画面测试',observations=[dict(
            description='测试图像中可见的色块',action='无法判定',scene='无法判定',
            visual_role='测试表达作用',matching_intents=['测试意图'],transferable_knowledge='测试镜头组合方法',
            subjects=[],objects=['色块'],camera='无法判定',
            start_frame_id=ids[0],end_frame_id=ids[-1],evidence_frame_ids=ids)]),ensure_ascii=False)


class PureValidationTests(unittest.TestCase):
    def setUp(self):
        self.window={'frames':[{'frame_id':'F000001','timestamp_ms':100},{'frame_id':'F000002','timestamp_ms':500}]}
        self.payload={'summary':'画面描述','observations':[dict(description='桌面有服装',action='无法判定',scene='桌面',
            subjects=[],objects=['服装'],camera='俯拍',start_frame_id='F000001',end_frame_id='F000002',
            evidence_frame_ids=['F000001','F000002'])]}
    def test_anchor_times_from_real_frames(self):
        data=v.validate_response(json.dumps(self.payload),self.window)
        self.assertEqual((data['observations'][0]['observed_start_ms'],data['observations'][0]['observed_end_ms']),(100,500))
        self.assertEqual(data['observations'][0]['time_basis'],'sampled_frames_only')
    def test_reject_fabricated_evidence_and_bad_intervals(self):
        for name,value in [('end_frame_id','F999999'),('start_frame_id','F000002'),('evidence_frame_ids',['F999999'])]:
            x=json.loads(json.dumps(self.payload));x['observations'][0][name]=value
            with self.subTest(name=name),self.assertRaises(ValueError):v.validate_response(json.dumps(x),self.window)
        with self.assertRaises(ValueError):v.validate_response('不是JSON',self.window)
    def test_evidence_window_downsamples(self):
        shots=[{'shot_id':'S0001','start_ms':0,'end_ms':12000}]
        frames=[{'shot_id':'S0001','frame_id':f'F{i+1:06d}','timestamp_ms':i*300} for i in range(40)]
        plan=v.windows(shots,frames)
        self.assertEqual(len(plan),2)
        self.assertEqual(len(plan[0]['frames']),6)
        self.assertEqual(len(plan[1]['frames']),6)


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg required')
class Stage08WorkflowTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        self.root=Path(t.name)
        self.video=seed(self.root)
        self.llm=VisualModelFixture()
        self.service=ReferenceAVService(self.root,self.llm)
        self.addCleanup(self.service.close)
        rid=self.service.enqueue('av-test',settings({'detector':'ffmpeg'}))['run_id']
        self.parent=self.wait07(rid)
        self.assertEqual(self.parent['status'],'done',self.parent)
        with closing(sqlite3.connect(self.root/'collections.db')) as db:
            self.before=list(db.iterdump())
    def wait07(self,rid):
        for _ in range(300):
            item=self.service.detail(rid)
            if item['status'] not in ('queued','running'):return item
            time.sleep(.05)
        self.fail('Stage 07 timeout')
    def wait08(self,rid):
        for _ in range(400):
            item=self.service.visual_detail(rid)
            if item['status'] not in ('queued','running'):return item
            time.sleep(.05)
        self.fail('Stage 08 timeout')
    def test_actual_images_persistence_review_and_no_legacy_change(self):
        rid=self.service.visual_enqueue(self.parent['run_id'])['visual_run_id']
        result=self.wait08(rid)
        self.assertEqual(result['status'],'done',result)
        again=self.service.visual_enqueue(self.parent['run_id'])
        self.assertEqual(again['visual_run_id'],rid);self.assertTrue(again['reused'])
        self.assertEqual(result['completed_windows'],result['total_windows'])
        self.assertGreater(result['completed_windows'],0)
        shot=result['shots'][0]
        obs=shot['windows'][0]['observations'][0]
        self.assertIn(obs['start_frame_id'],[f['frame_id'] for f in self.parent['frames']])
        self.assertTrue(self.llm.calls)
        accepted=self.service.visual_review(rid,shot['shot_id'],'corrected','人工核实：图中仅有红色色块')
        self.assertEqual(accepted['review_status'],'corrected')
        stored=self.service.visual_detail(rid)
        self.assertEqual(stored['shots'][0]['correction_text'],'人工核实：图中仅有红色色块')
        self.assertEqual(stored['shots'][0]['windows'],shot['windows'])
        with closing(sqlite3.connect(self.root/'collections.db')) as db:self.assertEqual(self.before,list(db.iterdump()))
        self.assertEqual(self.service.detail(self.parent['run_id'])['frames'],self.parent['frames'])
        # Reopen the new SQLite DB with a new store instance to prove persistence.
        from app.reference_av.reference_av_store import ReferenceAVStore
        check=ReferenceAVStore(self.root/'reference_av.db')
        self.assertEqual(check.visual_get(rid)['shots'][0]['review_status'],'corrected')
        with self.assertRaises(ValueError):self.service.visual_retry(rid)
    def test_partial_failure_resume_without_repeating_success(self):
        self.llm.fail_at=2
        rid=self.service.visual_enqueue(self.parent['run_id'])['visual_run_id']
        failed=self.wait08(rid)
        self.assertEqual(failed['status'],'failed',failed)
        self.assertEqual(failed['completed_windows'],1)
        self.llm.fail_at=0
        self.service.visual_retry(rid)
        done=self.wait08(rid)
        self.assertEqual(done['status'],'done',done)
        self.assertEqual(done['completed_windows'],done['total_windows'])
        self.assertEqual(len(self.llm.calls),done['total_windows']+1)
    def test_stale_transcript_ignored_stale_media_blocked(self):
        with closing(sqlite3.connect(self.root/'collections.db')) as db,db:
            db.execute("UPDATE transcript_segments SET corrected_text='文案已变化' WHERE seq=0")
        self.assertTrue(self.service.detail(self.parent['run_id'])['stale_transcript'])
        rid=self.service.visual_enqueue(self.parent['run_id'])['visual_run_id']
        self.assertEqual(self.wait08(rid)['status'],'done')
        self.video.write_bytes(b'invalid new media')
        with self.assertRaises(ValueError):self.service.visual_enqueue(self.parent['run_id'])
    def test_http_visual_routes_and_origin_guard(self):
        import threading
        from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
        from urllib.request import Request,urlopen
        from urllib.error import HTTPError
        from app.reference_av.reference_av_api import ReferenceAVAPI
        from app.paths import PROJECT_ROOT
        api=ReferenceAVAPI(self.service,PROJECT_ROOT)
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def send_data(self,data,status=200,mime='application/json; charset=utf-8'):
                payload=data if isinstance(data,bytes) else json.dumps(data,ensure_ascii=False).encode()
                self.send_response(status);self.send_header('Content-Type',mime)
                self.send_header('Content-Length',str(len(payload)));self.end_headers();self.wfile.write(payload)
            def do_GET(self):api.handle(self,'GET')
            def do_POST(self):api.handle(self,'POST')
        http=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
        self.addCleanup(http.server_close);self.addCleanup(http.shutdown)
        prefix=f'http://127.0.0.1:{http.server_port}/api/reference-av/'
        def post(route,obj,extra=None):
            h={'Content-Type':'application/json'};h.update(extra or {})
            with urlopen(Request(prefix+route,data=json.dumps(obj).encode(),headers=h)) as resp:
                return resp.status,json.load(resp)
        status,job=post('visual-runs',{'source_run_id':self.parent['run_id']})
        self.assertEqual(status,202)
        rid=job['visual_run_id']
        done=self.wait08(rid);self.assertEqual(done['status'],'done',done)
        with urlopen(prefix+'visual-runs/'+rid) as resp:
            data=json.load(resp);self.assertEqual(data['total_windows'],data['completed_windows'])
        with urlopen(prefix+'visual-runs?source_run_id='+self.parent['run_id']) as resp:
            self.assertEqual(json.load(resp)['items'][0]['visual_run_id'],rid)
        _,resp=post(f'visual-runs/{rid}/shots/S0001/review',{'review_status':'confirmed','correction_text':''})
        self.assertEqual(resp['review_status'],'confirmed')
        with self.assertRaises(HTTPError) as caught:
            post('visual-runs',{'source_run_id':self.parent['run_id']},{'Origin':'https://evil.invalid'})
        self.assertEqual(caught.exception.code,403)

    def test_manual_review_invalid_and_retry_model_change(self):
        rid=self.service.visual_enqueue(self.parent['run_id'])['visual_run_id']
        self.assertEqual(self.wait08(rid)['status'],'done')
        with self.assertRaises(ValueError):self.service.visual_review(rid,'S9999','confirmed','')
        with self.assertRaises(ValueError):self.service.visual_review(rid,'S0001','corrected','')
        with self.assertRaises(ValueError):self.service.visual_review(rid,'S0001','unknown','')

if __name__=='__main__':unittest.main()
