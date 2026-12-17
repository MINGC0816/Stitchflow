import json
import shutil
import subprocess
import unittest
from pathlib import Path

from app.video import video_captions as captions

ROOT = Path(__file__).resolve().parents[1]
SEGMENTS = [
    dict(id='s1', text='今天店里来了好几位顾客，一边试穿一边聊搭配，挑到喜欢的就先放一边。', start_ms=0, end_ms=10940),
    dict(id='s2', text='讲公开课穿什么？今天这位小姐姐的要求就挺实在：大方、显精神，但别太夸张。', start_ms=10940, end_ms=19330),
    dict(id='s3', text='她今年32岁，在济南当老师，朋友介绍她来我们店选衣服。', start_ms=19330, end_ms=25000),
    dict(id='s4', text='之前都是网购，十件退九件，来回退换，费时间也费钱。', start_ms=25000, end_ms=26200),
    dict(id='s5', text='This season we picked 3 outfits for work and weekend wear together.', start_ms=26200, end_ms=33000),
    dict(id='s6', text='“认真对待每一件衣服”，也是在认真对待每一位顾客。', start_ms=33000, end_ms=40000),
]


@unittest.skipUnless(shutil.which('node'), 'node not available')
class ParityTests(unittest.TestCase):
    def test_python_cues_match_the_editor_preview(self):
        script = ("const c=require(process.argv[1]);process.stdout.write(JSON.stringify(c.buildCaptions(JSON.parse(process.argv[2]))))")
        out = subprocess.run(['node', '-e', script, str(ROOT / 'frontend/js/video_composition.js'), json.dumps(SEGMENTS, ensure_ascii=False)],
                             capture_output=True, check=True, encoding='utf8').stdout
        self.assertEqual(captions.build(SEGMENTS), json.loads(out))


class AssTests(unittest.TestCase):
    def test_ass_uses_style_and_strips_punctuation(self):
        cues = captions.build(SEGMENTS[:1])
        text = captions.ass(cues, dict(font='yahei', size=56, color='#FFCC00'), 1080, 1920)
        self.assertIn('Style: Caption,Microsoft YaHei,56,&H0000CCFF', text)
        self.assertIn('MarginV', text)
        self.assertIn(',518,', text)  # bottom edge at 27% of 1920
        self.assertIn(',-1,0,0,0,100,100,', text)  # bold text without opaque box
        self.assertIn(',1,2.02,1.01,2,', text)  # BorderStyle=1 crisp outline + soft shadow
        dialogue = [line for line in text.splitlines() if line.startswith('Dialogue')]
        self.assertEqual(len(dialogue), len(cues))
        self.assertNotIn('，', ''.join(dialogue))
        self.assertTrue(dialogue[0].startswith('Dialogue: 0,0:00:00.00,'))


class HdrDecodeTests(unittest.TestCase):
    def test_only_hdr_sources_are_converted(self):
        from app.video.video_export import hdr_to_sdr
        self.assertIn('tin=arib-std-b67', hdr_to_sdr('arib-std-b67'))
        self.assertIn('npl=203', hdr_to_sdr('arib-std-b67'))
        self.assertIn('tin=smpte2084', hdr_to_sdr('smpte2084'))
        for sdr in ('bt709', None, 'unknown', 'smpte170m'):
            self.assertEqual(hdr_to_sdr(sdr), '')

    def test_no_brightness_or_grade_filters_in_export(self):
        source = (ROOT / 'app/video/video_export.py').read_text(encoding='utf8')
        for word in ("'eq=", ',eq=', 'gamma=', 'brightness=', 'target_luma', 'curves=', 'colorbalance', 'colorlevels'):
            self.assertNotIn(word, source)

if __name__ == '__main__':
    unittest.main()
