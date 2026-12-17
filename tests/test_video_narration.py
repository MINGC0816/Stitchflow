import tempfile
import unittest
from pathlib import Path

from app.video import video_narration as voice


class RateTests(unittest.TestCase):
    def test_lines_that_fit_keep_the_natural_rate(self):
        self.assertEqual(voice.fit_rate(5200, 5600), 0)

    def test_long_lines_speed_up_short_lines_slow_down_within_bounds(self):
        self.assertGreater(voice.fit_rate(7000, 5600), 0)
        self.assertLess(voice.fit_rate(3000, 5600), 0)
        self.assertEqual(voice.fit_rate(30000, 5000), voice.MAX_RATE)
        self.assertEqual(voice.fit_rate(500, 10000), voice.MIN_RATE)


class MusicTests(unittest.TestCase):
    def test_music_only_when_exactly_one_track_is_provided(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.assertIsNone(voice.background_track(folder / 'missing'))
            self.assertIsNone(voice.background_track(folder))
            (folder / 'a.mp3').write_bytes(b'x')
            self.assertEqual(voice.background_track(folder), folder / 'a.mp3')
            (folder / 'b.m4a').write_bytes(b'x')
            self.assertIsNone(voice.background_track(folder))

    def test_music_is_low_and_ducked_under_the_voice(self):
        from unittest.mock import patch
        with patch('app.video.video_narration.duration_ms', return_value=60000):
            args = voice.mix_args('v.mp4', 'n.wav', 'm.mp3', 30000)
        graph = args[args.index('-filter_complex') + 1]
        self.assertIn('sidechaincompress', graph)
        plain = voice.mix_args('v.mp4', 'n.wav', None, 30000)
        self.assertNotIn('sidechaincompress', plain[plain.index('-filter_complex') + 1])
        self.assertIn('loudnorm=I=-16', plain[plain.index('-filter_complex') + 1])


class LocalEngineAndMusicTests(unittest.TestCase):
    def test_long_lines_are_stretched_within_the_limit(self):
        import subprocess
        from unittest.mock import patch
        from app.production.production_media import binary
        def fake(items, settings=None):
            for text, path in items:
                subprocess.run([binary('ffmpeg'), '-v', 'error', '-y', '-f', 'lavfi', '-i', f'sine=duration={len(text) / 2:.2f}', '-f', 'wav', str(path)], check=True)
        with tempfile.TemporaryDirectory() as tmp, patch('app.video.video_narration.local_batch', side_effect=fake):
            segs = [dict(text='一二三四', start_ms=0, end_ms=2500), dict(text='一二三四五六七八九十', start_ms=2500, end_ms=4500)]
            out, report = voice.build(segs, Path(tmp) / 'c', tmp, engine='qwen3')
            self.assertEqual(report[0]['tempo'], 1)
            self.assertAlmostEqual(report[1]['tempo'], voice.MAX_STRETCH)
            self.assertTrue(out.is_file())

    def test_clone_reference_invalidates_prior_cached_speech(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reference = root / 'voices' / 'active-clone.wav'
            reference.parent.mkdir()
            stock = voice.local_key('同一段口播', voice.local_settings(root))
            reference.write_bytes(b'reference1')
            first = voice.local_key('同一段口播', voice.local_settings(root))
            reference.write_bytes(b'reference2')
            second = voice.local_key('同一段口播', voice.local_settings(root))
            self.assertEqual(len({stock, first, second}), 3)

    def test_short_track_loops_with_crossfades(self):
        from unittest.mock import patch
        with patch('app.video.video_narration.duration_ms', return_value=45000):
            inputs, graph = voice.music_bed('m.wav', 56000, 2)
        self.assertEqual(inputs.count('-i'), 2)
        self.assertIn('acrossfade=d=3', graph)
        self.assertIn(f'loudnorm=I={voice.MUSIC_LUFS}', graph)
        with patch('app.video.video_narration.duration_ms', return_value=90000):
            inputs, graph = voice.music_bed('m.wav', 56000, 2)
        self.assertEqual(inputs.count('-i'), 1)
        self.assertNotIn('acrossfade', graph)


if __name__ == '__main__':
    unittest.main()
