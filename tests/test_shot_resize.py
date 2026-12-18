import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.production.production_store import ProductionStore, uid, now, dumps
from app.video.video_project_store import VideoProjectStore


class FakeCreativeStore:
    def get_source(self, *args, **kwargs):
        return None


class TestShotResize(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.prod = ProductionStore(root / 'prod.db')
        self.store = VideoProjectStore(self.prod, FakeCreativeStore())
        self.assets_dir = root / 'assets'
        self.assets_dir.mkdir(parents=True, exist_ok=True)
        self.a1 = self._add_asset('clip1.mp4', 15000, b'clip1-video-bytes')
        self.a2 = self._add_asset('clip2.mp4', 12000, b'clip2-video-bytes')
        self.proj = self.store.create(dict(
            name='Resize Test',
            script='第一句测试文案内容。\n第二句测试文案内容。',
            duration_ms=8000,
        ))
        # Seed 2 clean 4000ms shots (each from 2000..6000ms of its source)
        with self.prod.connect(True) as db:
            p = self.store._view(db, self.proj['id'])
            shots = [
                dict(
                    id=uid(), start_ms=0, end_ms=4000, locked=False,
                    fingerprint=self.a1['fingerprint'], source_duration_ms=15000,
                    selection=dict(asset_id=self.a1['id'], source_start_ms=2000, source_end_ms=6000, playback_rate=1.0, selection_source='manual', candidate_source='library', selected_at=now()),
                ),
                dict(
                    id=uid(), start_ms=4000, end_ms=8000, locked=False,
                    fingerprint=self.a2['fingerprint'], source_duration_ms=12000,
                    selection=dict(asset_id=self.a2['id'], source_start_ms=2000, source_end_ms=6000, playback_rate=1.0, selection_source='manual', candidate_source='library', selected_at=now()),
                ),
            ]
            from app.video import video_editor_shots as editor
            editor.project_slots(db, p, shots)
            editor.save(db, p, shots)
        self.proj = self.store.get(self.proj['id'])

    def tearDown(self):
        self.tmp.cleanup()

    def _add_asset(self, name, duration_ms, content):
        p = self.assets_dir / name
        p.write_bytes(content)
        import hashlib
        fp = hashlib.sha256(content).hexdigest()
        aid = uid()
        meta = dict(duration_ms=duration_ms, size=len(content), codec='h264', has_audio=True, width=1080, height=1920, orientation='portrait', preview=f'assets/{name}')
        with self.prod.connect(True) as db:
            db.execute(
                'INSERT INTO video_assets(id,fingerprint,name,path,metadata,category,tags,created_at) VALUES(?,?,?,?,?,?,?,?)',
                (aid, fp, name, f'assets/{name}', dumps(meta), 'test', '[]', now()),
            )
        return dict(id=aid, fingerprint=fp, duration_ms=duration_ms)

    def test_slip_content_and_undo(self):
        s0, s1 = self.proj['shots']
        # 1. Slip Shot 0 forward from 2000..6000ms -> 5500..9500ms (timeline duration stays 4000ms & total 8000ms)
        p1 = self.store.mutate(self.proj['id'], dict(op='shot_slip', revision=self.proj['revision'], shot_id=s0['id'], source_start_ms=5500))
        self.assertEqual(p1['duration_ms'], 8000)
        self.assertEqual(p1['shots'][0]['duration_ms'], 4000)
        self.assertEqual(p1['shots'][0]['selection']['source_start_ms'], 5500)
        self.assertEqual(p1['shots'][0]['selection']['source_end_ms'], 9500)
        # Neighbor untouched
        self.assertEqual(p1['shots'][1]['selection']['source_start_ms'], 2000)
        self.assertEqual(p1['shots'][1]['selection']['source_end_ms'], 6000)

        # 2. Slip Shot 0 backward to start of original video (0..4000ms)
        p2 = self.store.mutate(p1['id'], dict(op='shot_slip', revision=p1['revision'], shot_id=s0['id'], source_start_ms=0))
        self.assertEqual(p2['shots'][0]['selection']['source_start_ms'], 0)
        self.assertEqual(p2['shots'][0]['selection']['source_end_ms'], 4000)

        # 3. Slipping beyond source duration (15000 - 4000 = 11000) must raise ValueError
        with self.assertRaises(ValueError):
            self.store.mutate(p2['id'], dict(op='shot_slip', revision=p2['revision'], shot_id=s0['id'], source_start_ms=11500))

        # 4. Undo restores previous source window
        p3 = self.store.mutate(p2['id'], dict(op='shot_history', revision=p2['revision'], direction='undo'))
        self.assertEqual(p3['shots'][0]['selection']['source_start_ms'], 5500)
        self.assertEqual(p3['shots'][0]['selection']['source_end_ms'], 9500)

    def test_resize_roll_first_keeps_total_duration_and_ripples_on_overflow(self):
        s0, s1 = self.proj['shots']
        # 1. Lengthen Shot 0 right edge from 4000ms -> 5500ms: rolls into Shot 1 (4000 -> 2500ms), total stays 8000ms!
        p1 = self.store.mutate(self.proj['id'], dict(op='shot_resize', revision=self.proj['revision'], shot_id=s0['id'], edge='right', duration_ms=5500))
        self.assertEqual(p1['duration_ms'], 8000)
        self.assertEqual(p1['shots'][0]['start_ms'], 0)
        self.assertEqual(p1['shots'][0]['end_ms'], 5500)
        self.assertEqual(p1['shots'][0]['selection']['source_start_ms'], 2000)
        self.assertEqual(p1['shots'][0]['selection']['source_end_ms'], 7500)
        self.assertEqual(p1['shots'][1]['start_ms'], 5500)
        self.assertEqual(p1['shots'][1]['end_ms'], 8000)
        self.assertEqual(p1['shots'][1]['duration_ms'], 2500)
        self.assertEqual(p1['shots'][1]['selection']['source_start_ms'], 3500)
        self.assertEqual(p1['shots'][1]['selection']['source_end_ms'], 6000)

        # 2. Lengthen Shot 1 left edge from 2500ms -> 3500ms: rolls back into Shot 0 (5500 -> 4500ms), total stays 8000ms!
        p2 = self.store.mutate(p1['id'], dict(op='shot_resize', revision=p1['revision'], shot_id=s1['id'], edge='left', duration_ms=3500))
        self.assertEqual(p2['duration_ms'], 8000)
        self.assertEqual(p2['shots'][0]['duration_ms'], 4500)
        self.assertEqual(p2['shots'][0]['selection']['source_start_ms'], 2000)
        self.assertEqual(p2['shots'][0]['selection']['source_end_ms'], 6500)
        self.assertEqual(p2['shots'][1]['start_ms'], 4500)
        self.assertEqual(p2['shots'][1]['duration_ms'], 3500)
        self.assertEqual(p2['shots'][1]['selection']['source_start_ms'], 2500)
        self.assertEqual(p2['shots'][1]['selection']['source_end_ms'], 6000)

        # 3. Overflow past adjacent min_dur (500ms): Shot 0 grows from 4500 -> 8500ms (+4000ms);
        #    Shot 1 yields 3000ms down to 500ms, remaining +1000ms ripples total to 9000ms!
        p3 = self.store.mutate(p2['id'], dict(op='shot_resize', revision=p2['revision'], shot_id=s0['id'], edge='right', duration_ms=8500))
        self.assertEqual(p3['duration_ms'], 9000)
        self.assertEqual(p3['shots'][0]['duration_ms'], 8500)
        self.assertEqual(p3['shots'][1]['duration_ms'], 500)
        self.assertEqual(p3['shots'][1]['start_ms'], 8500)
        self.assertEqual(p3['shots'][1]['end_ms'], 9000)

        # 4. Last shot right edge (no right neighbor) cleanly ripples total duration
        p4 = self.store.mutate(p3['id'], dict(op='shot_resize', revision=p3['revision'], shot_id=s1['id'], edge='right', duration_ms=2500))
        self.assertEqual(p4['duration_ms'], 11000)
        self.assertEqual(p4['shots'][1]['duration_ms'], 2500)

        # 5. Exceeding original asset duration (15000ms) must raise clear error
        with self.assertRaisesRegex(ValueError, '原始素材最长可拉到'):
            self.store.mutate(p4['id'], dict(op='shot_resize', revision=p4['revision'], shot_id=s0['id'], edge='right', duration_ms=16000))

        # 6. Undo restores previous rolled state cleanly
        p5 = self.store.mutate(p4['id'], dict(op='shot_history', revision=p4['revision'], direction='undo'))
        self.assertEqual(p5['duration_ms'], 9000)
        p6 = self.store.mutate(p5['id'], dict(op='shot_history', revision=p5['revision'], direction='undo'))
        self.assertEqual(p6['duration_ms'], 8000)
        self.assertEqual(p6['shots'][0]['duration_ms'], 4500)
        self.assertEqual(p6['shots'][1]['duration_ms'], 3500)

    def test_resize_explicit_ripple_mode(self):
        s0, _ = self.proj['shots']
        p1 = self.store.mutate(self.proj['id'], dict(op='shot_resize', revision=self.proj['revision'], shot_id=s0['id'], edge='right', duration_ms=6500, mode='ripple'))
        self.assertEqual(p1['duration_ms'], 10500)
        self.assertEqual(p1['shots'][0]['duration_ms'], 6500)
        self.assertEqual(p1['shots'][1]['start_ms'], 6500)
        self.assertEqual(p1['shots'][1]['end_ms'], 10500)

    def test_cloned_voice_measure_segments_and_create(self):
        from app.video import video_narration as voice
        root = Path(self.tmp.name)
        fake_py = root / 'fake_py'
        fake_py.write_text('x')
        fake_model = root / 'fake_model'
        fake_model.mkdir()
        fake_wav1 = root / 'narration_cache' / 's1.wav'
        fake_wav2 = root / 'narration_cache' / 's2.wav'
        fake_wav1.parent.mkdir(parents=True, exist_ok=True)
        fake_wav1.write_bytes(b'wav1')
        fake_wav2.write_bytes(b'wav2')

        fake_settings = dict(python=fake_py, model_dir=fake_model, reference=fake_py, reference_fingerprint='fp123', reference_text='hi', speaker='test', language='Chinese', instruct='')
        durs_by_path = {str(fake_wav1): 4800, str(fake_wav2): 4500}

        def fake_local_clips(cache, texts, settings):
            return {texts[0]: fake_wav1, texts[1]: fake_wav2}

        with mock.patch.object(voice, 'local_settings', return_value=fake_settings), \
             mock.patch.object(voice, 'local_clips', side_effect=fake_local_clips), \
             mock.patch.object(voice, '_trimmed_duration_ms', side_effect=lambda p, c: durs_by_path[str(p)]):
            voice._MEASURE_CACHE.clear()
            parts = ['今天来的上班族小姐姐，想找几套耐看又显瘦的通勤穿搭。', '试完三套直接果断打包带走，价格不到专柜三分之一。']
            res = voice.measure_segments(parts, root)
            self.assertIsNotNone(res)
            seg_durs, total_ms = res
            self.assertEqual(len(seg_durs), 2)
            self.assertEqual(sum(seg_durs), total_ms)
            # INTRO_LEAD_MS (800) + 4800 + SENTENCE_PAUSE_MS (300) + 4500 + OUTRO_TAIL_MS (350)
            expected_total = voice.INTRO_LEAD_MS + 4800 + voice.SENTENCE_PAUSE_MS + 4500 + voice.OUTRO_TAIL_MS
            self.assertEqual(total_ms, expected_total)

            # Verify VideoProjectStore.create() uses measured cloned voice duration when forced
            p = self.store.create(dict(
                name='Cloned Voice Timing Test',
                script='\n'.join(parts),
                _force_cloned_voice_timing=True,
            ))
            self.assertEqual(p['duration_ms'], expected_total)
            self.assertEqual(p['time_basis'], 'cloned_voice')
            self.assertEqual([s['duration_ms'] for s in p['segments']], seg_durs)


if __name__ == '__main__':
    unittest.main()
