import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from app.creation.creative_store import CreativeStore
from app.production.production_service import ProductionService
from app.production.production_media import binary, run, fingerprint
from app.video.video_project_store import VideoProjectStore, ProjectConflict
from app.video.video_export import VideoExports, build_plan, frame_at, verify_output

class ExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try: binary('ffmpeg'); binary('ffprobe')
        except ValueError as e: raise unittest.SkipTest(str(e))
        tmp=tempfile.TemporaryDirectory();cls.addClassCleanup(tmp.cleanup);cls.base=Path(tmp.name)
        a=cls.base/'a.mp4';b=cls.base/'b.mp4'
        run([binary('ffmpeg'),'-v','error','-y','-f','lavfi','-i','color=red:size=320x180:rate=25:d=1','-f','lavfi','-i','color=green:size=320x180:rate=25:d=3','-f','lavfi','-i','sine=frequency=440:duration=4','-filter_complex','[0:v][1:v]concat=n=2:v=1:a=0[v]','-map','[v]','-map','2:a','-c:v','libx264','-threads','1','-c:a','aac','-pix_fmt','yuv420p',str(a)])
        run([binary('ffmpeg'),'-v','error','-y','-f','lavfi','-i','color=blue:size=640x360:rate=24:d=4','-c:v','libx264','-threads','1','-pix_fmt','yuv420p',str(b)])
        cls.files=[a,b]
    def setUp(self):
        # Offline stand-in for the online TTS service: a tone ~4 characters/second.
        def fake_tts(text,voice,rate,target):
            seconds=max(.3,len(text)/4/(1+rate/100))
            run([binary('ffmpeg'),'-v','error','-y','-f','lavfi','-i',f'sine=frequency=300:duration={seconds:.3f}',*(['-c:a','libmp3lame','-f','mp3'] if str(target).endswith('.mp3') else ['-f','wav']),str(target)])
        patcher=patch('app.video.video_narration.synthesize',side_effect=fake_tts);patcher.start();self.addCleanup(patcher.stop)
        def fake_local(items,settings=None):
            for text,path in items:fake_tts(text,None,0,path)
        local=patch('app.video.video_narration.local_batch',side_effect=fake_local);local.start();self.addCleanup(local.stop)
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        self.prod=ProductionService(self.root);self.store=VideoProjectStore(self.prod.store,CreativeStore(self.root/'creative.db'))
        self.exports=VideoExports(self.store);self.addCleanup(self.join)
        self.assets=[]
        for f in self.files:
            p=self.root/f.name;shutil.copyfile(f,p);self.assets.append(self.prod.import_asset(p,f.name)['asset'])
        self.p=self.store.create({'script':'认真选货。自在挑选。'})
    def join(self):
        worker=self.exports.worker
        if worker:worker.join(60)
    def fill(self):
        p=self.p
        for i,s in enumerate(p['segments']):
            t=s['slots'][0];start=1600 if i==0 else 400
            p=self.store.mutate(p['id'],dict(op='select_asset',revision=p['revision'],segment_id=s['id'],slot_id=t['id'],asset_id=self.assets[i]['id'],source_start_ms=start,source_end_ms=start+t['duration_ms']))
        self.p=p;return p
    def wait(self,j):
        for _ in range(600):
            current=self.exports.get(j['project_id'],j['id'])
            if current['status'] not in ('queued','running'):return current
            time.sleep(.1)
        self.fail('导出超时')
    def test_validation_missing_and_revision(self):
        check=self.exports.check(self.p['id']);self.assertFalse(check['ready']);self.assertEqual(len(check['issues']),2)
        with self.assertRaises(ValueError):self.exports.start(self.p['id'],{'revision':self.p['revision']})
        self.fill();self.assertTrue(self.exports.check(self.p['id'])['ready'])
        with self.assertRaises(ProjectConflict):self.exports.start(self.p['id'],{'revision':self.p['revision']-1})
        self.prod.path(self.assets[0]['path']).unlink();self.assertFalse(self.exports.check(self.p['id'])['ready'])
    def test_render_real_video_snapshot_and_history(self):
        p=self.fill();originals=[fingerprint(self.prod.path(a['path'])) for a in self.assets]
        job=self.exports.start(p['id'],{'revision':p['revision']})
        newer=self.store.mutate(p['id'],dict(op='rename',revision=p['revision'],name='新项目名'))
        completed=self.wait(job);self.assertEqual(completed['status'],'done',completed)
        self.assertEqual(completed['progress'],100);self.assertEqual(completed['revision'],p['revision'])
        self.assertEqual(completed['project_name'],p['name']);self.assertEqual(self.store.get(p['id']),newer)
        out=self.exports.download(p['id'],job['id']);verify_output(out,frame_at(p['duration_ms']),audio=True)
        def pixel(pos):
            return list(run([binary('ffmpeg'),'-v','error','-ss',str(pos),'-i',str(out),'-frames:v','1','-vf','crop=2:2:(iw-2)/2:(ih-2)/2','-f','rawvideo','-pix_fmt','rgb24','-'])[:3])
        first=pixel(.2);second=pixel(p['segments'][0]['duration_ms']/1000+.2)
        self.assertGreater(first[1],first[0]+50);self.assertGreater(second[2],second[0]+100)
        self.assertEqual(originals,[fingerprint(self.prod.path(a['path'])) for a in self.assets])
        self.assertEqual(self.exports.list(p['id'],{})['total'],1)
        old=fingerprint(out);nextjob=self.wait(self.exports.start(p['id'],{'revision':newer['revision']}));self.assertEqual(nextjob['status'],'done',nextjob)
        self.assertNotEqual(job['id'],nextjob['id']);self.assertEqual(fingerprint(out),old)
        self.assertEqual(self.exports.list(p['id'],{})['total'],2)
        with self.assertRaises(LookupError):self.exports.download('wrong',job['id'])
        out.unlink();self.assertEqual(self.exports.get(p['id'],job['id'])['status'],'missing')
    def test_failed_changed_source(self):
        p=self.fill();self.prod.path(self.assets[0]['path']).write_bytes(b'not video')
        j=self.wait(self.exports.start(p['id'],{'revision':p['revision']}))
        self.assertEqual(j['status'],'failed');self.assertIn('内容已变化',j['error']);self.assertEqual(self.store.get(p['id']),p)
        with self.assertRaises(ValueError):self.exports.download(p['id'],j['id'])
    def test_interrupted_queue(self):
        p=self.fill()
        with patch.object(self.exports,'_wake'):
            j=self.exports.start(p['id'],{'revision':p['revision']});same=self.exports.start(p['id'],{'revision':p['revision']})
            self.assertEqual(j['id'],same['id']);self.assertEqual(j['status'],'queued')
        restored=VideoExports(self.store);self.assertEqual(restored.get(p['id'],j['id'])['status'],'interrupted')
    def test_frame_quantization(self):
        self.assertEqual(sum(frame_at(i+111)-frame_at(i) for i in range(0,111*100,111)),frame_at(111*100))
        self.assertEqual(frame_at(1),0)
        p=self.fill();p['segments'][0]['slots'][0]['end_ms']=1;self.assertTrue(build_plan(p)['issues'])

    def test_real_accelerated_export_reaches_source_result_at_screen_time(self):
        p=self.store.create(dict(script='展示一套。叠好一套。',duration_ms=2000,aspect_ratio='16:9'))
        p=self.store.mutate(p['id'],dict(op='shot_select',revision=p['revision'],shot_id=p['shots'][0]['id'],asset_id=self.assets[0]['id'],source_start_ms=0,source_end_ms=4000,playback_rate=2))
        job=self.exports.start(p['id'],dict(revision=p['revision']))
        self.exports.worker.join(60)
        done=self.exports.get(p['id'],job['id']);self.assertEqual(done['status'],'done',done)
        out=self.exports.download(p['id'],job['id']);verify_output(out,60,1920,1080,audio=True)
        pixel=list(run([binary('ffmpeg'),'-v','error','-ss','0.75','-i',str(out),'-frames:v','1','-vf','crop=2:2:(iw-2)/2:(ih-2)/2','-f','rawvideo','-pix_fmt','rgb24','-'])[:3])
        self.assertGreater(pixel[1],pixel[0]+50)

if __name__=='__main__': unittest.main()
