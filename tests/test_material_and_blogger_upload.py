import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.production import production_media as media
from app.production import production_stores as ps
from app.production.production_api import ProductionAPI
from app.production.production_service import ProductionService
from app.video import blogger_explainer as bl
from app.video.video_material_pairing import Pairing


class _FakeBinaryHandler:
    def __init__(self, path, raw_bytes=b'fake-video-bytes', origin='http://127.0.0.1:8788'):
        self.path = path
        self.server = type('_Srv', (), {'server_port': 8788})()
        self.client_address = ('127.0.0.1', 54321)
        self.headers = {
            'Host': '127.0.0.1:8788',
            'Origin': origin,
            'Content-Length': str(len(raw_bytes)),
        }
        self.rfile = io.BytesIO(raw_bytes)
        self.sent = []

    def send_data(self, payload, status=200, mime='application/json'):
        self.sent.append((status, payload))


class MaterialAndBloggerUploadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.saved_stores = [dict(s) for s in ps.STORES]
        self.custom_stores_file = self.root / 'custom_stores.json'
        self.patches = [
            mock.patch.object(ps, 'CUSTOM_STORES_FILE', self.custom_stores_file),
            mock.patch.object(
                media,
                'probe',
                lambda p: {
                    'duration_ms': 6200,
                    'width': 1080,
                    'height': 1920,
                    'display_width': 1080,
                    'display_height': 1920,
                    'orientation': 'portrait',
                    'codec': 'h264',
                    'has_audio': True,
                },
            ),
            mock.patch.object(media, 'cover', lambda src, dst: Path(dst).write_bytes(b'jpg')),
            mock.patch.object(media, 'preview', lambda src, dst: Path(dst).write_bytes(b'mp4')),
            mock.patch.object(bl, 'ROOT', self.root / 'blogger'),
            mock.patch.object(bl, 'ORIGINALS', self.root / 'blogger/originals'),
            mock.patch.object(bl, 'CACHE', self.root / 'blogger/cache'),
            mock.patch.object(bl, 'EXPORTS', self.root / 'blogger/exports'),
            mock.patch.object(bl, 'DATABASE', self.root / 'blogger/index.sqlite'),
            mock.patch.object(bl, 'scan', lambda: None),
        ]
        for p in self.patches:
            p.start()
        ps.STORES[:] = [dict(s) for s in ps.BUILTIN_STORES]

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        ps.STORES[:] = self.saved_stores
        self.tmp.cleanup()

    def test_material_library_strict_and_folder_upload_and_same_outfit_pairing(self):
        svc = ProductionService(self.root, auto_process_uploads=False)
        svc.pairing = Pairing(svc.store, svc.library, owner=svc)
        api = ProductionAPI(svc, self.root)

        # 1. Upload 第一套 配货 + 桌面整理 + 打包发货 to 万象城店
        h_pick = _FakeBinaryHandler(
            '/api/production/materials/upload?strict=1&path=万象城店/2026-12-16/第一套/01_配货/2026-12-16_100100.mov',
            b'video-pick-1',
        )
        self.assertTrue(api.handle(h_pick, 'POST'))
        self.assertEqual(h_pick.sent[0][0], 201, h_pick.sent)
        pick_id = h_pick.sent[0][1]['asset_id']

        h_fold = _FakeBinaryHandler(
            '/api/production/materials/upload?strict=1&path=万象城店/2026-12-16/第一套/02_桌面整理/2026-12-16_100500.mov',
            b'video-fold-1',
        )
        api.handle(h_fold, 'POST')
        self.assertEqual(h_fold.sent[0][0], 201, h_fold.sent)
        fold_id = h_fold.sent[0][1]['asset_id']

        h_pack = _FakeBinaryHandler(
            '/api/production/materials/upload?strict=1&path=万象城店/2026-12-16/03_打包发货/2026-12-16_101000.mov',
            b'video-pack-shared',
        )
        api.handle(h_pack, 'POST')
        self.assertEqual(h_pack.sent[0][0], 201, h_pack.sent)

        # Verify search returns all 3 POV items with outfit metadata and same-outfit auto-pairing
        res = svc.library.search({'store_id': 'wanxiangcheng', 'date': '2026-12-16'})
        self.assertEqual(res['total'], 3)
        by_id = {it['id']: it for it in res['items']}
        self.assertEqual(by_id[pick_id]['outfit'], '第一套')
        self.assertEqual(by_id[pick_id]['category'], '第一视角')
        self.assertEqual(by_id[pick_id]['perspective'], 'first_person')

        pairs = svc.pairing.list('wanxiangcheng')
        self.assertEqual(len(pairs['items']), 1)
        self.assertEqual(pairs['items'][0]['pick_asset_id'], pick_id)
        self.assertEqual(pairs['items'][0]['fold_asset_id'], fold_id)
        self.assertEqual(pairs['items'][0]['status'], 'paired')

        # 2. Upload to brand-new store auto-registers store in facets
        h_new_store = _FakeBinaryHandler(
            '/api/production/materials/upload?strict=1&path=和谐广场店/2026-12-16/第二套/01_配货/new_store_pick.mov',
            b'video-new-store',
        )
        api.handle(h_new_store, 'POST')
        self.assertEqual(h_new_store.sent[0][0], 201, h_new_store.sent)
        facets = svc.library.facets()
        self.assertIn('和谐广场店', [s['name'] for s in facets['stores']])

        # 3. Strict validation rejects invalid outfit, invalid stage, invalid date
        for bad_path in (
            '高新店/2026-12-16/套一/01_配货/a.mov',
            '高新店/2026-12-16/第一套/04_顾客付款/b.mov',
            '高新店/12.16/第一套/01_配货/c.mov',
        ):
            hb = _FakeBinaryHandler(f'/api/production/materials/upload?strict=1&path={bad_path}', b'bad')
            api.handle(hb, 'POST')
            self.assertEqual(hb.sent[0][0], 400, (bad_path, hb.sent))

        # 4. Non-strict folder import skips 示例* and normalizes short M.D folder date
        h_tmpl = _FakeBinaryHandler(
            '/api/production/materials/upload?path=经四路店/示例_2026-12-16/第一套/01_配货/demo.mov',
            b'demo',
        )
        api.handle(h_tmpl, 'POST')
        self.assertEqual(h_tmpl.sent[0][0], 200)
        self.assertTrue(h_tmpl.sent[0][1]['skipped'])

        h_folder = _FakeBinaryHandler(
            '/api/production/materials/upload?store_id=jingsilu&path=12.16/第二套/02_桌面整理/folder_fold.mov',
            b'video-folder-fold',
        )
        api.handle(h_folder, 'POST')
        self.assertEqual(h_folder.sent[0][0], 201, h_folder.sent)
        self.assertTrue(h_folder.sent[0][1]['shoot_date'].endswith('-12-16'))
        self.assertEqual(h_folder.sent[0][1]['outfit'], '第二套')
        self.assertEqual(h_folder.sent[0][1]['stage'], 'fold')

    def test_blogger_library_always_exposes_three_stores_and_supports_all_store_uploads(self):
        cat = bl._build_catalog_payload()
        self.assertGreaterEqual(len(cat['stores']), 3)
        for name in ('高新店', '经四路店', '万象城店'):
            self.assertIn(name, cat['stores'])

        for store_name in ('经四路店', '万象城店', '领秀城店'):
            hu = _FakeBinaryHandler(
                f'/api/blogger/upload?path={store_name}/12.16/talk_{store_name}.mov',
                b'blogger-video-' + store_name.encode('utf-8'),
            )
            self.assertTrue(bl.handle(hu, 'POST', llm=None))
            self.assertEqual(hu.sent[0][0], 200, hu.sent)
            self.assertTrue((bl.ORIGINALS / store_name / '12.16' / f'talk_{store_name}.mov').exists())

        cat2 = bl._build_catalog_payload()
        self.assertIn('领秀城店', cat2['stores'])


if __name__ == '__main__':
    unittest.main()
