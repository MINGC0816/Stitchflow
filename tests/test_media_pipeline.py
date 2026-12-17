import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.collection.collection_store import CollectionStore
from app.media.transcription_store import TranscriptStore
from app.media.media_pipeline import MediaPipeline


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.data=Path(self.temp.name)
        self.store=CollectionStore(self.data/'test.db');self.transcripts=TranscriptStore(self.store.path)
        self.downloads=[];self.recognitions=[];self.pipelines=[]
    def tearDown(self):
        for p in self.pipelines:p.close()
        self.temp.cleanup()
    def file(self,video):
        path=self.data/('douyin-'+video+'.mp4');path.write_bytes(b'0000ftyp'+b'0'*300);return path
    def create(self,download=None,transcribe=None,**kwargs):
        def dl(row,progress):self.downloads.append(row['video_id']);return self.file(row['video_id'])
        def asr(row,progress):self.recognitions.append(row['video_id']);return {'status':'done'}
        p=MediaPipeline(self.store,self.transcripts,self.data,download or dl,transcribe or asr,**kwargs)
        self.pipelines.append(p);return p
    def finished(self,p,jobs):
        with p.changed:
            self.assertTrue(p.changed.wait_for(lambda:all(p.get(j)['status'] in ('done','failed') for j in jobs),timeout=8))

    def test_three_downloads_can_run_while_asr_is_blocked(self):
        downloads_ready=threading.Event();asr_started=threading.Event();release_asr=threading.Event()
        guard=threading.Lock();count=0
        def dl(row,progress):
            nonlocal count
            with guard:
                count+=1
                if count==3:downloads_ready.set()
            return self.file(row['video_id'])
        def asr(row,progress):
            asr_started.set();release_asr.wait(5);self.recognitions.append(row['video_id']);return {'status':'done'}
        p=self.create(dl,asr);jobs=[p.enqueue(str(i))['job'] for i in range(5)];p.start()
        try:
            self.assertTrue(asr_started.wait(4));self.assertTrue(downloads_ready.wait(4))
            self.assertEqual([],self.recognitions)
        finally:release_asr.set()
        self.finished(p,jobs);self.assertEqual(5,len(self.recognitions))

    def test_download_limit_is_three_and_asr_limit_is_one(self):
        barrier=threading.Barrier(3);lock=threading.Lock();active=0;maximum=0
        def dl(row,progress):
            nonlocal active,maximum
            with lock:active+=1;maximum=max(maximum,active)
            barrier.wait(timeout=4)
            path=self.file(row['video_id'])
            with lock:active-=1
            return path
        p=self.create(dl);jobs=[p.enqueue(str(i))['job'] for i in range(3)];p.start();self.finished(p,jobs)
        self.assertEqual(3,maximum)
        self.assertEqual(1,sum(t.name=='media-asr' for t in p.threads))

    def test_concurrent_duplicate_requests_share_one_job(self):
        p=self.create()
        with ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(lambda _:p.enqueue('123'),range(16)))
        self.assertEqual(1,len({r['job'] for r in results}))
        p.start();self.finished(p,[results[0]['job']]);self.assertEqual(['123'],self.downloads)

    def test_download_only_and_transcribe_only_are_independent(self):
        p=self.create();job=p.enqueue('123',mode='download')['job'];p.start();self.finished(p,[job])
        self.assertEqual([],self.recognitions)
        second=p.enqueue('123',mode='transcribe',media_path='douyin-123.mp4')['job'];self.finished(p,[second])
        self.assertEqual(['123'],self.downloads);self.assertEqual(['123'],self.recognitions)

    def test_asr_failure_keeps_mp4_and_retry_does_not_download_again(self):
        def fail(row,progress):raise RuntimeError('ASR failure')
        p=self.create(transcribe=fail);job=p.enqueue('123')['job'];p.start();self.finished(p,[job])
        row=p.get(job);self.assertEqual('done',row['download_status']);self.assertEqual('failed',row['asr_status'])
        self.assertTrue((self.data/row['media_path']).is_file())
        p.transcribe=lambda row,progress:{'status':'done'}
        retry=p.enqueue('123',media_path=row['media_path'])['job'];self.finished(p,[retry])
        self.assertEqual(['123'],self.downloads)

    def test_download_failure_does_not_block_other_video_or_enqueue_asr(self):
        def dl(row,progress):
            if row['video_id']=='bad':raise RuntimeError('download failed')
            return self.file(row['video_id'])
        p=self.create(dl);a=p.enqueue('bad')['job'];b=p.enqueue('good')['job'];p.start();self.finished(p,[a,b])
        self.assertEqual('failed',p.get(a)['status']);self.assertEqual('done',p.get(b)['status'])
        self.assertEqual(['good'],self.recognitions);self.assertIsNone(p.get(a)['transcription_task_id'])

    def test_restart_recovers_asr_without_redownload(self):
        p=self.create();job=p.enqueue('123')['job'];row=p.claim('download');p.downloaded(row,self.file('123'))
        self.assertIsNotNone(p.claim('asr'))
        restored=self.create();restored.recover();restored.start();self.finished(restored,[job])
        self.assertEqual([],self.downloads);self.assertEqual(['123'],self.recognitions)

    def test_backpressure_stops_new_download_claims(self):
        p=self.create(backlog=1);a=p.enqueue('123')['job'];row=p.claim('download');p.downloaded(row,self.file('123'))
        b=p.enqueue('456')['job'];self.assertIsNone(p.claim('download'))
        self.assertEqual('queued',p.get(b)['download_status'])

    def test_handoff_asset_and_transcription_task_are_published_together(self):
        p=self.create();job=p.enqueue('123')['job'];row=p.claim('download');p.downloaded(row,self.file('123'))
        state=p.get(job)
        with self.store.connection() as db:
            self.assertEqual('123',db.execute('SELECT video_id FROM media_assets').fetchone()[0])
            self.assertEqual(state['transcription_task_id'],db.execute('SELECT task_id FROM transcription_tasks').fetchone()[0])

    def test_download_request_can_be_upgraded_without_duplicate_file_writer(self):
        p=self.create();a=p.enqueue('123',mode='download');b=p.enqueue('123',mode='process')
        self.assertEqual(a['job'],b['job']);p.start();self.finished(p,[a['job']]);self.assertEqual(['123'],self.recognitions)
