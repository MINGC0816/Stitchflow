import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.production import production_stores as ps
from app.video import creative_library as cl


class _FakeUploadHandler:
    def __init__(self, path, raw_bytes=b'fakevideo1234', origin='http://127.0.0.1:8788'):
        self.path = path
        self.server = type('_Srv', (), {'server_port': 8788})()
        self.headers = {
            'Host': '127.0.0.1:8788',
            'Origin': origin,
            'Content-Length': str(len(raw_bytes)),
        }
        self.rfile = io.BytesIO(raw_bytes)
        self.sent = []

    def send_data(self, payload, status=200, mime='application/json'):
        self.sent.append((status, payload))


class _FakeJsonHandler:
    def __init__(self, path, body, origin='http://127.0.0.1:8788'):
        self.path = path
        self.server = type('_Srv', (), {'server_port': 8788})()
        raw = json.dumps(body).encode('utf-8')
        self.headers = {
            'Host': '127.0.0.1:8788',
            'Origin': origin,
            'Content-Length': str(len(raw)),
            'Content-Type': 'application/json',
        }
        self.rfile = io.BytesIO(raw)
        self.sent = []

    def send_data(self, payload, status=200, mime='application/json'):
        self.sent.append((status, payload))


class CreativeLibraryUploadMoveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.custom_stores_file = root / 'custom_stores.json'
        self.saved_stores = [dict(s) for s in ps.STORES]
        self.patches = [
            mock.patch.object(cl, 'ROOT', root / 'creative_library'),
            mock.patch.object(cl, 'ORIGINALS', root / 'creative_library/originals'),
            mock.patch.object(cl, 'CACHE', root / 'creative_library/cache'),
            mock.patch.object(cl, 'DATABASE', root / 'creative_library/index.sqlite'),
            mock.patch.object(cl, 'enqueue_scan', lambda: None),
            mock.patch.object(ps, 'CUSTOM_STORES_FILE', self.custom_stores_file),
        ]
        for p in self.patches:
            p.start()
        ps.STORES[:] = [dict(s) for s in ps.BUILTIN_STORES]
        cl.ORIGINALS.mkdir(parents=True, exist_ok=True)
        cl.CACHE.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        ps.STORES[:] = self.saved_stores
        self.tmp.cleanup()

    def test_parse_stage_prefers_chinese_stage_over_numeric_prefix(self):
        self.assertEqual(cl._parse_stage('01_衣服熨烫'), 2)
        self.assertEqual(cl._parse_stage('01_衣服打包'), 3)
        self.assertEqual(cl._parse_stage('02_顾客付款'), 4)
        self.assertEqual(cl._parse_stage('01_顾客离店'), 5)
        self.assertEqual(cl._parse_stage('02_衣服熨烫'), 2)
        self.assertEqual(cl._parse_stage('01_衣服展示'), 1)

    def test_strict_upload_enforces_fixed_stages_outfits_pan_and_creates_new_store(self):
        # 1. Upload to a brand-new store with valid fixed outfit & fixed stage
        good_path = '和谐广场店/02_顾客素材/大地色系质感穿搭/国企/12.16微微_1/第二套/02_衣服熨烫/clip1.mov'
        h1 = _FakeUploadHandler(f'/api/creative-library/upload?strict=1&path={good_path}')
        cl.handle(h1, 'POST', store=None)
        self.assertEqual(h1.sent[0][0], 200)
        self.assertTrue((cl.ORIGINALS / good_path).exists())
        self.assertIsNotNone(ps.directory_store('和谐广场店'))
        self.assertTrue(any(s['name'] == '和谐广场店' for s in ps.STORES))

        # 2. Batch-shared (no outfit) valid upload
        shared_path = '和谐广场店/02_顾客素材/大地色系质感穿搭/国企/12.16微微_1/04_顾客付款/pay.mov'
        h2 = _FakeUploadHandler(f'/api/creative-library/upload?strict=1&path={shared_path}')
        cl.handle(h2, 'POST', store=None)
        self.assertEqual(h2.sent[0][0], 200)

        # 3. Valid pan-material upload
        pan_path = '高新店/01_泛素材/货架陈列/env.mov'
        h3 = _FakeUploadHandler(f'/api/creative-library/upload?strict=1&path={pan_path}')
        cl.handle(h3, 'POST', store=None)
        self.assertEqual(h3.sent[0][0], 200)

        # 4. Reject custom outfit name under strict=1
        bad_outfit = '高新店/02_顾客素材/大地色系质感穿搭/国企/12.16微微_1/套1/02_衣服熨烫/a.mov'
        h4 = _FakeUploadHandler(f'/api/creative-library/upload?strict=1&path={bad_outfit}')
        cl.handle(h4, 'POST', store=None)
        self.assertEqual(h4.sent[0][0], 400)
        self.assertIn('所属套装', h4.sent[0][1]['error'])

        # 5. Reject mismatched/custom stage folder name under strict=1
        bad_stage = '高新店/02_顾客素材/大地色系质感穿搭/国企/12.16微微_1/第二套/01_衣服熨烫/b.mov'
        h5 = _FakeUploadHandler(f'/api/creative-library/upload?strict=1&path={bad_stage}')
        cl.handle(h5, 'POST', store=None)
        self.assertEqual(h5.sent[0][0], 400)
        self.assertIn('拍摄阶段', h5.sent[0][1]['error'])

        # 6. Reject custom pan category under strict=1
        bad_pan = '高新店/01_泛素材/自定义街景/c.mov'
        h6 = _FakeUploadHandler(f'/api/creative-library/upload?strict=1&path={bad_pan}')
        cl.handle(h6, 'POST', store=None)
        self.assertEqual(h6.sent[0][0], 400)
        self.assertIn('泛素材分类', h6.sent[0][1]['error'])

    def test_move_entry_reclassifies_file_migrates_cover_and_cleans_dirs(self):
        rel = '万象城店/02_顾客素材/大地色系质感穿搭/国企/12.12微微/第一套/01_衣服展示/test.mov'
        src = cl.ORIGINALS / rel
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_bytes(b'video-bytes')
        import hashlib
        old_id = hashlib.sha256(rel.encode()).hexdigest()[:32]
        (cl.CACHE / f'{old_id}.jpg').write_bytes(b'cover-jpg')
        info = dict(
            id=old_id,
            name='test.mov',
            relative=rel,
            store='万象城店',
            category='顾客素材',
            style='大地色系质感穿搭',
            career='国企',
            batch='12.12微微',
            outfit='第一套',
            stage=1,
            hash='',
            duration=8.0,
            width=1080,
            height=1920,
            moments=[{'start': 1.0, 'end': 4.0, 'tags': ['展示']}],
        )
        edit = dict(manual=False, labels=['毛绒外套', '衣服展示'], start=None, disabled=False)
        with cl.connect() as db:
            db.execute(
                'INSERT INTO entries VALUES(?,?,?,?,?)',
                (old_id, rel, '11:1', json.dumps(info, ensure_ascii=False), json.dumps(edit, ensure_ascii=False)),
            )
            db.commit()

        # Move to 第二套 · 衣服熨烫 under a newly created store
        hm = _FakeJsonHandler('/api/creative-library/move', {
            'id': old_id,
            'kind': 'customer',
            'store': '领秀城店',
            'style': '韩系混搭叠穿属性',
            'career': '空间规划师',
            'batch': '12.16小宇_1',
            'outfit': '第二套',
            'stage': 2,
        })
        cl.handle(hm, 'POST', store=None)
        self.assertEqual(hm.sent[0][0], 200)
        res = hm.sent[0][1]
        new_id = res['id']
        self.assertNotEqual(new_id, old_id)
        expected_rel = '领秀城店/02_顾客素材/韩系混搭叠穿属性/空间规划师/12.16小宇_1/第二套/02_衣服熨烫/test.mov'
        self.assertEqual(res['relative'], expected_rel)
        self.assertFalse(src.exists())
        self.assertFalse(src.parent.exists())  # empty 01_衣服展示 cleaned up
        self.assertTrue((cl.ORIGINALS / expected_rel).exists())
        self.assertTrue((cl.CACHE / f'{new_id}.jpg').exists())
        self.assertFalse((cl.CACHE / f'{old_id}.jpg').exists())

        cat = cl.catalog(details=False)
        self.assertIn('领秀城店', cat['stores'])
        self.assertEqual(cat['panCategories'], ['店内日常', '顾客逛店', '店内环境', '货架陈列', '门店门头'])
        self.assertEqual(cat['fixedOutfits'], ['第一套', '第二套', '第三套', '第四套', '第五套'])
        self.assertEqual(len(cat['stageFolders']), 5)
        moved_item = next(r for r in cat['items'] if r['id'] == new_id)
        self.assertEqual(moved_item['stage'], 2)
        self.assertEqual(moved_item['outfit'], '第二套')
        self.assertNotIn('衣服展示', moved_item['labels'])
        self.assertIn('毛绒外套', moved_item['labels'])


if __name__ == '__main__':
    unittest.main()
