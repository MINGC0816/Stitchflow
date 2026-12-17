"""Mixed-orientation media, portrait-first candidates and real 9:16 export."""
import json
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from app.creation.creative_store import CreativeStore
from app.production.production_media import binary, run, probe, fingerprint, display_metadata
from app.production.production_service import ProductionService
from app.video.video_project_store import VideoProjectStore
from app.video.video_export import VideoExports, verify_output, frame_at
from app.video.video_filmstrip import filmstrip


class PortraitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try: binary('ffmpeg'); binary('ffprobe')
        except ValueError as e: raise unittest.SkipTest(str(e))
        tmp=tempfile.TemporaryDirectory();cls.addClassCleanup(tmp.cleanup);cls.base=Path(tmp.name)
        # Distinct colors and proportions make padding and orientation observable.
        cls.sources={}
        for name, color, size, rate, ext in [('portrait','red','180x320',25,'mov'),('landscape','blue','320x180',24,'mp4'),('square','green','240x240',30,'mp4')]:
            p=cls.base/f'{name}.{ext}';cls.sources[name]=p
            run([binary('ffmpeg'),'-v','error','-y','-f','lavfi','-i',f'color={color}:s={size}:r={rate}:d=3','-c:v','libx264','-threads','1','-pix_fmt','yuv420p',str(p)])
        p=cls.base/'rotated.mp4';cls.sources['rotated']=p
        if b'-display_rotation' in run([binary('ffmpeg'),'-hide_banner','-h','full']):
            run([binary('ffmpeg'),'-v','error','-y','-display_rotation','90','-i',str(cls.sources['landscape']),'-map','0:v:0','-c','copy',str(p)])
        else:
            run([binary('ffmpeg'),'-v','error','-y','-i',str(cls.sources['landscape']),'-map','0:v:0','-c','copy','-metadata:s:v:0','rotate=90',str(p)])
        p=cls.base/'anamorphic.mp4';cls.sources['anamorphic']=p
        run([binary('ffmpeg'),'-v','error','-y','-f','lavfi','-i','color=yellow:s=320x240:r=24:d=3','-vf','setsar=4/3','-c:v','libx264','-threads','1','-pix_fmt','yuv420p',str(p)])
    def setUp(self):
        # Offline stand-in for the online TTS service: a tone ~4 characters/second.
        from unittest.mock import patch
        def fake_tts(text,voice,rate,target):
            seconds=max(.3,len(text)/4/(1+rate/100))
            run([binary('ffmpeg'),'-v','error','-y','-f','lavfi','-i',f'sine=frequency=300:duration={seconds:.3f}',*(['-c:a','libmp3lame','-f','mp3'] if str(target).endswith('.mp3') else ['-f','wav']),str(target)])
        patcher=patch('app.video.video_narration.synthesize',side_effect=fake_tts);patcher.start();self.addCleanup(patcher.stop)
        def fake_local(items,settings=None):
            for text,path in items:fake_tts(text,None,0,path)
        local=patch('app.video.video_narration.local_batch',side_effect=fake_local);local.start();self.addCleanup(local.stop)
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        self.prod=ProductionService(self.root)
        self.projects=VideoProjectStore(self.prod.store,CreativeStore(self.root/'creative.db'))
    def load(self,name):
        f=self.sources[name];temp=self.root/f.name;shutil.copyfile(f,temp)
        return self.prod.import_asset(temp,f.name)['asset']
    def test_portrait_and_rotation_proxy_cover(self):
        for name in ('portrait','rotated','anamorphic'):
            with self.subTest(name=name):
                a=self.load(name);m=a['metadata'];expected='landscape' if name=='anamorphic' else 'portrait'
                self.assertEqual(m['orientation'],expected)
                self.assertNotEqual(a['path'],m['preview'])
                preview=probe(self.prod.path(m['preview']))
                self.assertEqual(preview['orientation'],expected)
                self.assertAlmostEqual(preview['display_width']/preview['display_height'],16/9 if name=='anamorphic' else 9/16,delta=.015)
                cover=json.loads(run([binary('ffprobe'),'-v','error','-show_streams','-of','json',str(self.prod.path(m['cover']))]))['streams'][0]
                self.assertAlmostEqual(cover['width']/cover['height'],16/9 if name=='anamorphic' else 9/16,delta=.015)
                self.assertEqual(fingerprint(self.prod.path(a['path'])),fingerprint(self.sources[name]))
    def test_orientation_filters_and_legacy(self):
        portrait=self.load('portrait');landscape=self.load('landscape');square=self.load('square')
        with self.prod.store.connect(True) as db:
            m=landscape['metadata'].copy()
            for key in ('display_width','display_height','orientation','rotation','sample_aspect_ratio'):m.pop(key,None)
            db.execute('UPDATE video_assets SET metadata=? WHERE id=?',(json.dumps(m),landscape['id']))
        self.assertEqual(display_metadata({'width':1920,'height':1080})['orientation'],'landscape')
        self.assertEqual(self.prod.asset(landscape['id'])['metadata']['orientation'],'landscape')
        self.assertEqual([a['id'] for a in self.prod.assets({'orientation':'portrait'})['items']],[portrait['id']])
        p=self.projects.create({'script':'认真选货。自在挑选。'});t=p['segments'][0]['slots'][0]
        result=self.projects.candidates(p['id'],t['id'],{})
        self.assertEqual(result['items'][0]['id'],portrait['id'])
        result=self.projects.candidates(p['id'],t['id'],{'orientation':'landscape'})
        self.assertEqual([a['id'] for a in result['items']],[landscape['id']])
        self.assertEqual(self.prod.assets({'orientation':'square'})['items'][0]['id'],square['id'])
    def test_mixed_render_and_history(self):
        assets=[self.load(n) for n in ('portrait','landscape','rotated')]
        p=self.projects.create({'script':'认真选货。自在挑选。店主日常。'})
        for s,a in zip(p['segments'],assets):
            t=s['slots'][0];p=self.projects.mutate(p['id'],dict(op='select_asset',revision=p['revision'],segment_id=s['id'],slot_id=t['id'],asset_id=a['id'],source_start_ms=400,source_end_ms=400+t['duration_ms']))
        exports=VideoExports(self.projects)
        self.addCleanup(lambda: exports.worker and exports.worker.join(60))
        job=exports.start(p['id'],{'revision':p['revision']})
        for _ in range(600):
            j=exports.get(p['id'],job['id'])
            if j['status'] not in ('queued','running'):break
            time.sleep(.1)
        self.assertEqual(j['status'],'done',j);self.assertEqual((j['width'],j['height'],j['aspect_ratio']),(1080,1920,'9:16'))
        out=exports.download(p['id'],j['id']);verify_output(out,frame_at(p['duration_ms']),audio=True)
        def pixel(pos,x,y):
            return list(run([binary('ffmpeg'),'-v','error','-ss',str(pos),'-i',str(out),'-frames:v','1','-vf',f'crop=2:2:{x}:{y}','-pix_fmt','rgb24','-f','rawvideo','-'])[:3])
        starts=[s['start_ms']/1000+.15 for s in p['segments']]
        self.assertGreater(pixel(starts[0],500,50)[0],180) # portrait fills top
        self.assertGreater(pixel(starts[1],500,950)[2],180) # blue landscape at center
        self.assertLess(max(pixel(starts[1],500,50)),15) # black top padding
        self.assertLess(max(pixel(starts[1],500,1800)),15) # black bottom padding
        self.assertGreater(pixel(starts[2],500,50)[2],180) # rotated video fills top
        for name,a in zip(('portrait','landscape','rotated'),assets):self.assertEqual(fingerprint(self.prod.path(a['path'])),fingerprint(self.sources[name]))
        # History from the previous release remains labeled as horizontal.
        with self.prod.store.connect(True) as db:
            old=json.loads(db.execute('SELECT snapshot FROM video_export_jobs WHERE id=?',(j['id'],)).fetchone()[0]);old.pop('width');old.pop('height');old.pop('aspect_ratio');db.execute('UPDATE video_export_jobs SET snapshot=? WHERE id=?',(json.dumps(old),j['id']))
        self.assertEqual(exports.get(p['id'],j['id'])['aspect_ratio'],'16:9')
    def test_portrait_filmstrip(self):
        a=self.load('portrait');p=filmstrip(self.projects,a['id'])
        stream=json.loads(run([binary('ffprobe'),'-v','error','-show_streams','-of','json',str(p)]))['streams'][0]
        self.assertEqual((stream['width'],stream['height']),(640,142))
        self.assertEqual(p,filmstrip(self.projects,a['id']))

if __name__=='__main__':unittest.main()
