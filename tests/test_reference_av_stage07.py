"""Isolated legacy-schema integration; generated MP4, seeded transcript, no paid API."""
from app.paths import PROJECT_ROOT
import json
from contextlib import closing
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from app.collection.collection_store import CollectionStore
from app.media.transcription_store import TranscriptStore
from app.reference_av.reference_av_service import ReferenceAVService, sha256
from app.reference_av.reference_av_api import ReferenceAVAPI
from app.reference_av.reference_av_media import settings
from tests.test_reference_av_media import make_video


def seed(root, video_id='av-test'):
    c=CollectionStore(root/'collections.db');t=TranscriptStore(root/'collections.db')
    p=root/(video_id+'.mp4');make_video(p)
    with c.connection() as db:
        db.execute('INSERT INTO videos(video_id,source_url,title,author,first_seen_at,last_seen_at) VALUES(?,?,?,?,?,?)',(video_id,'https://example.invalid/test','真实编码测试视频','测试账号','2026-01-01','2026-01-01'))
    c.save_media('test-task',video_id,p,root)
    stat=p.stat();t.save(dict(video_id=video_id,media_path=p.name,media_size=stat.st_size,media_mtime_ns=stat.st_mtime_ns,model='fixture-not-ASR',language='zh',duration=4,status='done',raw_text='测试一。测试二。',segments=[dict(start=0.5,end=2.5,text='测试一。'),dict(start=2.5,end=4,text='测试二。')]))
    return p


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg required')
class Stage07Tests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name)
        self.video=seed(self.root);self.digest=sha256(self.video);self.service=ReferenceAVService(self.root);self.addCleanup(self.service.close)
        with closing(sqlite3.connect(self.root/'collections.db')) as db, db:self.before=list(db.iterdump())
    def wait(self,rid):
        for _ in range(400):
            r=self.service.detail(rid)
            if r['status'] not in ('queued','running'):return r
            time.sleep(.05)
        self.fail('processing timeout')
    def start(self):
        r=self.service.enqueue('av-test',settings({'detector':'ffmpeg'}));return self.wait(r['run_id'])
    def test_workspace_status_filter_and_batch_scope(self):
        self.assertEqual(self.service.videos(status='pending')['total'],1)
        self.assertEqual(self.service.available_video_ids(status='pending'),['av-test'])
        self.assertEqual(self.service.videos(status='done')['total'],0)
        rid,_=self.service.store.create('av-test',settings({}))
        self.assertEqual(self.service.videos(status='active')['total'],1)
        self.service.store.recover()
        self.assertEqual(self.service.videos(status='failed')['total'],1)
        self.assertEqual(self.service.available_video_ids(status='pending'),[])
        self.assertEqual(self.service.available_video_ids(status='failed'),['av-test'])
        self.video.unlink()
        self.assertEqual(self.service.videos(status='unavailable')['total'],1)
        self.assertEqual(self.service.available_video_ids(status='unavailable'),[])
        with self.assertRaises(ValueError): self.service.videos(status='invalid')
    def test_end_to_end_revision_snapshot_and_legacy_protection(self):
        r=self.start();self.assertEqual(r['status'],'done',r);self.assertEqual(r['shots'][1]['start_ms'],2000)
        again=self.service.enqueue('av-test',settings({'detector':'ffmpeg'}))
        self.assertEqual(again['run_id'],r['run_id']);self.assertTrue(again['reused'])
        self.assertEqual([a['duration_ms'] for a in r['alignments']],[1500,500,1500]);self.assertFalse(r['stale'])
        new=self.service.revise(r['run_id'],[1000,3000]);r2=self.wait(new['run_id']);self.assertEqual(r2['status'],'done',r2);self.assertEqual(r2['parent_id'],r['run_id']);self.assertEqual([s['start_ms'] for s in r2['shots']],[0,1000,3000]);self.assertEqual(self.service.detail(r['run_id'])['shots'],r['shots'])
        self.assertEqual(sha256(self.video),self.digest)
        with closing(sqlite3.connect(self.root/'collections.db')) as db, db:self.assertEqual(self.before,list(db.iterdump()))
        with closing(sqlite3.connect(self.root/'collections.db')) as db, db:db.execute("UPDATE transcript_segments SET corrected_text='已修正' WHERE seq=0")
        self.assertTrue(self.service.detail(r['run_id'])['stale_transcript'])
        with self.assertRaises(ValueError):self.service.revise(r['run_id'],[])
    def test_missing_no_speech_and_failure_retry(self):
        with closing(sqlite3.connect(self.root/'collections.db')) as db, db:db.execute('DELETE FROM transcript_segments');db.execute('DELETE FROM transcripts')
        r=self.start();self.assertEqual(r['status'],'done',r);self.assertEqual(r['result']['transcript_status'],'missing');self.assertEqual(r['alignments'],[])
        good=self.video.read_bytes();self.video.write_bytes(b'not a video')
        bad=self.start();self.assertEqual(bad['status'],'failed');self.assertTrue(self.service.detail(r['run_id'])['stale_media'])
        self.video.write_bytes(good);retry=self.service.retry(bad['run_id']);self.assertEqual(self.wait(retry['run_id'])['status'],'done')
    def test_recovery_and_active_idempotency(self):
        a,reused=self.service.store.create('av-test',settings({}));self.assertFalse(reused)
        b,reused=self.service.store.create('av-test',settings({}));self.assertEqual(a,b);self.assertTrue(reused)
        self.service.store.recover();self.assertEqual(self.service.store.get(a)['status'],'interrupted')
    def test_http_routes_and_media_ranges(self):
        api=ReferenceAVAPI(self.service,PROJECT_ROOT)
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*a):pass
            def send_data(self,data,status=200,mime='application/json; charset=utf-8'):
                payload=data if isinstance(data,bytes) else json.dumps(data,ensure_ascii=False).encode();self.send_response(status);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(payload)));self.end_headers();self.wfile.write(payload)
            def do_GET(self):
                if not api.handle(self,'GET'):self.send_error(404)
            def do_POST(self):
                if not api.handle(self,'POST'):self.send_error(404)
        http=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start();self.addCleanup(http.server_close);self.addCleanup(http.shutdown)
        base=f'http://127.0.0.1:{http.server_port}';prefix=base+'/api/reference-av/'
        with urlopen(base+'/reference-av') as resp:self.assertIn('音画学习',resp.read().decode())
        with urlopen(prefix+'videos') as resp:self.assertEqual(json.load(resp)['items'][0]['video_id'],'av-test')
        with urlopen(Request(prefix+'runs',data=json.dumps({'video_ids':['av-test','missing'],'detector':'ffmpeg'}).encode(),headers={'Content-Type':'application/json'})) as resp:items=json.load(resp)['items']
        self.assertIn('error',items[1]);r=self.wait(items[0]['run_id']);self.assertEqual(r['status'],'done',r)
        endpoint=prefix+'runs/'+r['run_id']
        with urlopen(Request(endpoint+'/video',headers={'Range':'bytes=0-15'})) as resp:self.assertEqual(resp.status,206);self.assertEqual(len(resp.read()),16)
        with urlopen(endpoint+'/frames/'+r['frames'][0]['frame_id']) as resp:self.assertEqual(resp.read(2),b'\xff\xd8')
        with self.assertRaises(HTTPError) as e:urlopen(endpoint+'/frames/F999999')
        self.assertEqual(e.exception.code,404)
        with self.assertRaises(HTTPError) as e:urlopen(Request(prefix+'runs',data=b'{}',headers={'Content-Type':'application/json','Origin':'https://evil.invalid'}))
        self.assertEqual(e.exception.code,403)

if __name__=='__main__': unittest.main()
