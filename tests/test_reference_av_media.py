import shutil
import tempfile
import unittest
from pathlib import Path
from app.production.production_media import binary, run, probe
import app.reference_av.reference_av_media as m


def make_video(path, portrait=False, variable=False):
    size='180x320' if portrait else '320x180'
    rate2=15 if variable else 30
    run([binary('ffmpeg'),'-v','error','-y','-f','lavfi','-i',f'color=red:s={size}:r=30:d=2',
         '-f','lavfi','-i',f'color=blue:s={size}:r={rate2}:d=2',
         '-f','lavfi','-i','sine=frequency=440:duration=4','-filter_complex','[0:v][1:v]concat=n=2:v=1:a=0[v]',
         '-map','[v]','-map','2:a','-fps_mode','vfr','-c:v','libx264','-threads','1','-c:a','aac','-pix_fmt','yuv420p',str(path)],60)


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg required')
class MediaTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name)
    def test_actual_cut_frames_and_sheet(self):
        p=self.root/'source.mp4';make_video(p)
        frames=m.scan(p);duration=probe(p)['duration_ms'];config=m.settings({'detector':'ffmpeg'})
        cuts,used,_=m.detect(p,frames,duration,config)
        self.assertEqual(cuts,[2000]);self.assertEqual(used,'ffmpeg');self.assertEqual(len(frames),120)
        for mode in ('fixed','shot','adaptive'):
            cfg=m.settings({'mode':mode,'rate':2,'detector':'ffmpeg'})
            shots,samples=m.make_shots(frames,duration,cuts,cfg)
            self.assertEqual(len(shots),2);self.assertGreaterEqual(len(samples),4)
            self.assertTrue(all(s['start_ms']<=f['timestamp_ms']<s['end_ms'] for f in samples for s in shots if s['shot_id']==f['shot_id']))
            out=self.root/mode;out.mkdir();m.extract(p,samples,out/'frames');sheets=m.contact_sheet(samples,out/'frames',out)
            self.assertTrue((out/sheets[0]['name']).is_file())
            for f in (samples[0],samples[-1]):
                pixel=run([binary('ffmpeg'),'-v','error','-i',str(out/'frames'/(f['frame_id']+'.jpg')),'-vf','scale=2:2','-frames:v','1','-f','rawvideo','-pix_fmt','rgb24','-'])[:3]
                self.assertGreater(pixel[0 if f['timestamp_ms']<2000 else 2],200)
    def test_vfr_portrait_real_pts(self):
        p=self.root/'竖屏.mp4';make_video(p,portrait=True,variable=True)
        frames=m.scan(p);duration=probe(p)['duration_ms'];self.assertEqual(len(frames),90)
        gaps={b['timestamp_ms']-a['timestamp_ms'] for a,b in zip(frames,frames[1:])};self.assertTrue(33 in gaps and 67 in gaps)
        cfg=m.settings({'detector':'ffmpeg'});cuts,_,_=m.detect(p,frames,duration,cfg);self.assertEqual(cuts,[2000])
        shots,samples=m.make_shots(frames,duration,cuts,cfg);m.extract(p,samples,self.root/'frames')
        import json
        stream=json.loads(run([binary('ffprobe'),'-v','error','-show_streams','-of','json',str(self.root/'frames'/(samples[0]['frame_id']+'.jpg'))]))['streams'][0]
        self.assertEqual((stream['width'],stream['height']),(432,768))
        self.assertEqual(m.snap_cuts([1012],frames,duration),[1000])
        with self.assertRaises(ValueError):m.snap_cuts([1001,1002],frames,duration)
    def test_settings_validation(self):
        for cfg in ({'mode':'bad'},{'threshold':float('nan')},{'rate':True},{'detector':'bad'}):
            with self.assertRaises(ValueError):m.settings(cfg)

    def test_dense_sampling_across_extraction_batches(self):
        p=self.root/'dense.mp4'
        run([binary('ffmpeg'),'-v','error','-y','-f','lavfi','-i',
             'testsrc2=s=160x90:r=30:d=6','-c:v','libx264','-threads','1',str(p)],60)
        # The first batch contains 150 terms; an ungrouped sum fails to parse.
        samples=[dict(frame_id=f'F{i+1:06d}',frame_index=i) for i in range(180)]
        out=self.root/'frames'
        m.extract(p,samples,out)
        self.assertEqual({p.name for p in out.glob('*.jpg')},
                         {f['frame_id']+'.jpg' for f in samples})
        import json
        stream=json.loads(run([binary('ffprobe'),'-v','error','-show_streams','-of','json',
                               str(out/'F000180.jpg')]))['streams'][0]
        self.assertEqual((stream['width'],stream['height']),(768,432))

if __name__=='__main__': unittest.main()
