"""Real encoded media verifies V2 frame identity; no model calls."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.shared import video_evidence_v2 as v
from app.reference_av.reference_av_service import ReferenceAVService
from app.reference_av.reference_av_store import ReferenceAVStore
from app.production.production_media import binary, run, fingerprint
from tests.test_reference_av_media import make_video
from tests.test_reference_av_stage07 import seed


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)

    def test_real_vfr_portrait_pts_asr_edges_and_pixels(self):
        path=self.root/'vfr.mp4';make_video(path,portrait=True,variable=True)
        original=fingerprint(path)
        m=v.preprocess(path,'raw-1','run1',self.root/'evidence',segments=[
            dict(segment_id='T1',start_ms=1990,end_ms=2030,text='原文'),
            dict(segment_id='T2',start_ms=2000,end_ms=2100,text='原文二')])
        self.assertEqual(m['version'],v.VERSION);self.assertEqual(len(m['decoded_index']),90)
        self.assertEqual(m['frames'][0]['frame_index'],0);self.assertEqual(m['frames'][-1]['frame_index'],89)
        indices={f['frame_index'] for f in m['frames']};self.assertTrue({59,60,61}.issubset(indices))
        common=set(m['segments'][0]['frame_ids']) & set(m['segments'][1]['frame_ids']);self.assertTrue(common)
        self.assertEqual(len(indices),len(m['frames']));self.assertEqual(original,fingerprint(path))
        for f in m['frames']:
            p=v.image_file(self.root/'evidence',f['image_path'])
            pixel=run([binary('ffmpeg'),'-v','error','-i',str(p),'-vf','scale=2:2',
                       '-frames:v','1','-f','rawvideo','-pix_fmt','rgb24','-'])[:3]
            self.assertGreater(pixel[0 if f['timestamp_ms']<2000 else 2],200)
        interval=v.frame_interval(m,m['frames'][-1]['frame_id'],m['frames'][-1]['frame_id'])
        self.assertEqual(interval['end_ms'],m['duration_ms']);self.assertGreater(interval['end_ms'],interval['start_ms'])
        with self.assertRaises(ValueError):v.frame_interval(m,'F999999',m['frames'][-1]['frame_id'])

    def test_no_suppression_same_millisecond_and_asr_missing(self):
        frames=[dict(index=i,frame_index=i,pts=i,relative_pts=i,time_base='1/4000',
                     timestamp_ms=round(i/4),score=1 if i in (1,2,3) else 0) for i in range(9)]
        seg=[dict(segment_id='T1',start_ms=4,end_ms=8,text='越界')]
        shots,samples,missing=v.sample_frames(frames,3,seg,v.settings({}))
        self.assertEqual([s['start_frame_index'] for s in shots],[0,1,2,3])
        self.assertTrue({0,1,2,3,8}.issubset({f['frame_index'] for f in samples}))
        self.assertGreater(len(samples),len({f['timestamp_ms'] for f in samples}))
        self.assertEqual(seg[0]['frame_ids'],[]);self.assertEqual(len(missing),1)

    def test_nearest_tie_and_exclusive_next_decoded_frame(self):
        frames=[dict(index=i,frame_index=i,pts=t,relative_pts=t,time_base='1/1000',
                     timestamp_ms=t,score=0) for i,t in enumerate([0,800,1200,1999,2200])]
        _,samples,_=v.sample_frames(frames,2300,[],v.settings({}))
        self.assertIn(1,{f['frame_index'] for f in samples});self.assertNotIn(2,{f['frame_index'] for f in samples})
        result=v.frame_interval(dict(frames=samples,decoded_index=frames,timeline={'end_ms_exact':'2300'}),'F000002','F000002')
        self.assertEqual((result['start_ms'],result['end_ms']),(800,1200))

    def test_real_short_adjacent_cuts_and_single_long_scene(self):
        p=self.root/'short.mkv'
        run([binary('ffmpeg'),'-v','error','-y','-f','lavfi','-i',
             "color=red:s=64x32:r=50:d=0.04[a];color=blue:s=64x32:r=50:d=0.04[b];color=white:s=64x32:r=50:d=0.04[c];[a][b][c]concat=n=3:v=1:a=0",
             '-c:v','ffv1',str(p)])
        m=v.preprocess(p,'short','short',self.root/'short-out')
        self.assertEqual([s['start_frame_index'] for s in m['shots']],[0,2,4])
        self.assertEqual(len(m['frames']),6)
        long=self.root/'long.mp4'
        run([binary('ffmpeg'),'-v','error','-y','-f','lavfi','-i','color=red:s=64x32:r=10:d=3.2','-c:v','libx264',str(long)])
        m=v.preprocess(long,'long','long',self.root/'long-out')
        self.assertEqual([f['timestamp_ms'] for f in m['frames']],[0,1000,2000,3000,3100])

    def test_anamorphic_rotation_and_thumbnail(self):
        p=self.root/'sar.mp4';r=self.root/'rotated.mp4'
        run([binary('ffmpeg'),'-v','error','-y','-f','lavfi','-i','color=red:s=160x90:r=5:d=1',
             '-vf','setsar=2/1','-c:v','libx264',str(p)])
        run([binary('ffmpeg'),'-v','error','-y','-display_rotation','90','-i',str(p),'-c','copy',str(r)])
        m=v.preprocess(r,'rotated','rotated',self.root/'rotated-out',config={'long_edge':512})
        img=v.image_file(self.root/'rotated-out',m['frames'][0]['image_path'])
        from PIL import Image
        with Image.open(img) as im:
            self.assertEqual(im.height,512);self.assertAlmostEqual(im.width/im.height,90/320,delta=.01)

    def test_failure_changed_source_paths_and_resource_limit(self):
        p=self.root/'source.mp4';make_video(p)
        with patch.object(v,'fingerprint',side_effect=['before','after']):
            with self.assertRaisesRegex(ValueError,'源视频变化'):v.preprocess(p,'raw','run',self.root/'out')
        with self.assertRaises(ValueError):v.preprocess(p,'raw','run',self.root/'out')
        with self.assertRaises(ValueError):v.image_file(self.root,'../secret.jpg')
        with self.assertRaises(ValueError):v.preprocess(p,'raw','../run',self.root/'new')
        config=v.settings({});config['max_frames']=1
        frames=[dict(index=i,frame_index=i,relative_pts=i,time_base='1/1',timestamp_ms=i*1000,score=0) for i in range(2)]
        with self.assertRaisesRegex(ValueError,'关键帧不会被删除'):v.sample_frames(frames,2000,[],config)
        for body in ({'threshold':float('nan')},{'interval_ms':True},{'detector':'pyscenedetect'},{'long_edge':12}):
            with self.assertRaises(ValueError):v.settings(body)

    def test_service_restart_revise_stale_and_legacy_protection(self):
        import time
        p=seed(self.root);before=fingerprint(self.root/'collections.db')
        s=ReferenceAVService(self.root);self.addCleanup(s.close)
        rid=s.enqueue('av-test',v.settings({}))['run_id']
        def wait(rid):
            for _ in range(500):
                row=s.detail(rid)
                if row['status'] not in ('queued','running'):return row
                time.sleep(.02)
            self.fail('timeout')
        row=wait(rid);self.assertEqual(row['status'],'done',row)
        self.assertEqual(row['frames'],ReferenceAVStore(self.root/'reference_av.db').get(rid)['frames'])
        revised=wait(s.revise(rid,[1000,3000])['run_id']);self.assertEqual(revised['status'],'done',revised)
        self.assertEqual(row['frames'],s.detail(rid)['frames'])
        self.assertEqual(before,fingerprint(self.root/'collections.db'))
        with self.assertRaisesRegex(ValueError,'模型服务'):s.start_learning(rid)
        p.write_bytes(b'changed');self.assertTrue(s.detail(rid)['stale_media'])

    def test_v2_strict_asr_and_empty_stale(self):
        from app.reference_av.reference_av_alignment import transcript_intervals
        t=dict(status='done',segments=[dict(seq=0,start=0,end=1.1,raw_text='越界')])
        self.assertEqual(transcript_intervals(t,1000,strict=True)[0],[])
        self.assertEqual(transcript_intervals(t,1000,False,strict=True)[1],'stale')
        self.assertEqual(transcript_intervals(None,1000,strict=True)[1],'missing')
        p=self.root/'empty.mp4';make_video(p)
        m=v.preprocess(p,'raw','raw',self.root/'raw')
        self.assertEqual(m['segments'],[])
        with self.assertRaises(ValueError):v.image_file(self.root/'raw','frames/F999999.jpg')

    def test_v2_persistence_keeps_quality_fields_and_recovery(self):
        store=ReferenceAVStore(self.root/'reference.db')
        rid,_=store.create('v',v.settings({}))
        store.finish(rid,{},dict(algorithm_version=v.VERSION),[],[],[],
                     evidence=dict(frames=[],quality_issues=['保留'],usage_conditions=['保留']))
        restarted=ReferenceAVStore(self.root/'reference.db')
        self.assertEqual(restarted.get(rid)['evidence']['quality_issues'],['保留'])
        pending,_=restarted.create('v2',v.settings({}));restarted.recover()
        self.assertEqual(restarted.get(pending)['status'],'interrupted')

if __name__=='__main__':unittest.main()
