"""Real FFmpeg media and HTTP tests, isolated from production data."""
import http.client
import json
import shutil
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote
from types import SimpleNamespace
from unittest.mock import patch

from app.production.production_api import ProductionAPI
from app.production.production_service import ProductionService
from app.production.production_store import ProductionStore
import app.production.production_media as media


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'Requires FFmpeg and FFprobe')
class ProductionAssetsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.base = Path(cls.folder.name)
        cls.videos = []
        for i, (resolution, fps, extension) in enumerate([('640x360', 24, 'mp4'), ('1280x720', 30, 'mov')]):
            path = cls.base / f'fixture-{i}.{extension}'
            media.run([media.binary('ffmpeg'), '-v', 'error', '-y', '-f', 'lavfi', '-i',
                       f'color=c={"blue" if i else "red"}:s={resolution}:r={fps}', '-t', '1.2',
                       '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(path)])
            cls.videos.append(path)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.service = ProductionService(self.temp.name)
        adapter = ProductionAPI(self.service, Path(__file__).resolve().parents[1])

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send_data(self, data, status=200, mime='application/json'):
                payload = data if isinstance(data, bytes) else json.dumps(data).encode()
                self.send_response(status)
                self.send_header('Content-Type', mime)
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_GET(self):
                adapter.handle(self, 'GET')

            def do_POST(self):
                adapter.handle(self, 'POST')

            def do_PUT(self):
                adapter.handle(self, 'PUT')

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temp.cleanup()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=60)
        conn.request(method, path, body, headers or {})
        response = conn.getresponse()
        result = response.status, dict(response.getheaders()), response.read()
        conn.close()
        return result

    def upload(self, path, suffix=''):
        status, _, payload = self.request('POST', '/api/production/assets/import'+suffix, path.read_bytes(),
                                          {'X-Filename': quote(path.name), 'Content-Type': 'application/octet-stream'})
        self.assertEqual(status, 201, payload)
        return json.loads(payload)

    def test_import_deduplicate_metadata_cover_and_persistence(self):
        originals = [media.fingerprint(p) for p in self.videos]
        assets = [self.upload(p)['asset'] for p in self.videos]
        self.assertTrue(self.upload(self.videos[0])['duplicate'])
        self.assertEqual(self.service.assets()['total'], 2)
        self.assertEqual([a['metadata']['fps'] for a in assets], [24, 30])
        self.assertEqual([media.fingerprint(p) for p in self.videos], originals)
        for a in assets:
            self.assertTrue(self.service.path(a['metadata']['cover']).stat().st_size > 0)
            self.assertEqual(media.fingerprint(self.service.path(a['path'])), a['fingerprint'])
            self.assertGreater(media.probe(self.service.path(a['metadata']['preview']))['duration_ms'], 1000)
        again = ProductionService(self.temp.name)
        self.assertEqual(again.assets()['total'], 2)
        ProductionStore(again.store.filename)  # repeatable migration
        with again.store.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM production_migrations').fetchone()[0], 1)

    def test_edit_filter_sort_paging_and_reopen(self):
        a = self.upload(self.videos[0])['asset']
        self.upload(self.videos[1])
        body = {'name': '生产测试', 'category': '店内', 'tags': ['衣架'], 'description': '整理衣架'}
        status, _, _ = self.request('PUT', '/api/production/assets/'+a['id'], json.dumps(body), {'Content-Type':'application/json'})
        self.assertEqual(status, 200)
        data = ProductionService(self.temp.name).assets({'q':'整理', 'tag':'衣架', 'category':'店内'})
        self.assertEqual(data['total'], 1)
        self.assertEqual(data['items'][0]['name'], body['name'])
        page = self.service.assets({'page_size':1, 'page':2, 'sort':'name'})
        self.assertEqual(len(page['items']), 1)
        self.assertEqual(page['total_pages'], 2)

    def test_range_seek_and_path_validation(self):
        a = self.upload(self.videos[0])['asset']
        path = '/production-media/'+a['path']
        raw = self.videos[0].read_bytes()
        for request_range, expected in [('bytes=20-39',raw[20:40]), ('bytes=-20',raw[-20:]), ('bytes=20-',raw[20:])]:
            status, headers, payload = self.request('GET', path, headers={'Range':request_range})
            self.assertEqual(status, 206)
            self.assertEqual(payload, expected)
            self.assertEqual(headers['Accept-Ranges'], 'bytes')
        for value in ['bytes=99999999-', 'bytes=40-20', 'bytes=-0']:
            self.assertEqual(self.request('GET', path, headers={'Range':value})[0], 416)
        self.assertEqual(self.request('GET', '/production-media/assets/../../production.db')[0], 404)
        with self.assertRaises(LookupError):
            self.service.path('../outside.mp4')

    def test_reject_invalid_files_and_cross_origin(self):
        status, _, _ = self.request('POST', '/api/production/assets/import', b'not a video', {'X-Filename':'bad.mp4'})
        self.assertEqual(status, 400)
        vertical = self.base/'vertical.mp4'
        media.run([media.binary('ffmpeg'), '-v', 'error', '-y', '-f','lavfi','-i','color=s=180x320', '-t','0.2',str(vertical)])
        status, _, _ = self.request('POST', '/api/production/assets/import', vertical.read_bytes(), {'X-Filename':'vertical.mp4'})
        # Portrait sources are supported by the current 9:16 production workflow.
        self.assertEqual(status, 201)
        status, _, _ = self.request('POST', '/api/production/assets/import', b'x', {'Origin':'https://example.org'})
        self.assertEqual(status, 403)
        self.assertEqual(self.service.assets()['total'], 1)
        self.assertEqual(list((self.service.root/'uploads').iterdir()), [])

    def test_missing_file_and_safe_relink(self):
        a = self.upload(self.videos[0])['asset']
        self.service.path(a['path']).unlink()
        self.assertEqual(self.service.asset(a['id'])['status'], 'missing')
        status, _, _ = self.request('POST', '/api/production/assets/import?relink='+a['id'], self.videos[1].read_bytes(), {'X-Filename':'other.mov'})
        self.assertEqual(status, 400)
        restored = self.upload(self.videos[0], '?relink='+a['id'])['asset']
        self.assertEqual(restored['status'], 'ready')
        self.assertEqual(restored['id'], a['id'])


    def auto_visual(self):
        from app.production.production_visual import ProductionVisual
        model=SimpleNamespace(get=lambda:dict(has_api_key=True,model='fixture',base_url='https://example.invalid/v1',temperature=0.2,max_tokens=4000,timeout_seconds=30))
        visual=ProductionVisual(self.service,model)
        self.service.visual=visual;self.service.auto_process_uploads=True
        self.addCleanup(visual.close)
        return visual

    def test_upload_automatically_queues_once_after_committed_import(self):
        visual=self.auto_visual()
        with patch.object(visual.v2,'submit') as submit:
            first=self.upload(self.videos[0]);second=self.upload(self.videos[0])
        self.assertEqual(submit.call_count,1)
        self.assertEqual(first['processing']['status'],'queued')
        self.assertNotIn('processing',second)
        self.assertTrue(second['duplicate'])
        self.assertEqual(self.service.assets()['total'],1)

    def test_failed_auto_queue_preserves_upload_and_records_retry_reason(self):
        visual=self.auto_visual()
        with patch.object(visual,'enqueue',side_effect=ValueError('请先配置chat模型')):
            result=self.upload(self.videos[0])
        self.assertEqual(result['processing']['status'],'failed')
        again=ProductionService(self.temp.name).asset(result['asset']['id'])
        self.assertEqual(again['status'],'ready')
        self.assertEqual(again['metadata']['auto_processing_error'],'请先配置chat模型')
        self.assertEqual(media.fingerprint(self.service.path(again['path'])),again['fingerprint'])
        with patch.object(visual,'enqueue',side_effect=AssertionError('Duplicate import must skip analysis')):
            recovered=self.upload(self.videos[0])
        self.assertTrue(recovered['duplicate']);self.assertNotIn('processing',recovered)
        self.assertEqual(recovered['asset']['metadata']['auto_processing_error'],'请先配置chat模型')

    def test_duplicate_import_skips_enqueue_after_prompt_or_reference_changes(self):
        visual=self.auto_visual()
        with patch.object(visual.v2,'submit'):
            first=self.upload(self.videos[0])
        with patch.object(visual,'enqueue',side_effect=AssertionError('New input key would queue another analysis')):
            duplicate=self.upload(self.videos[0])
        self.assertTrue(duplicate['duplicate']);self.assertNotIn('processing',duplicate)
        self.assertEqual(duplicate['asset']['visual_analysis_id'],first['processing']['analysis_id'])

    def test_upload_relative_directory_assigns_store_before_auto_analysis(self):
        visual=self.auto_visual();upload=Path(self.temp.name)/'incoming';shutil.copyfile(self.videos[0],upload)
        def enqueue(identifier,**kwargs):
            asset=self.service.asset(identifier)
            self.assertEqual(asset['store_id'],'gaoxin');self.assertEqual(asset['category'],'穿搭展示')
            return dict(analysis_id='fixture',asset_id=identifier)
        with patch.object(visual,'enqueue',side_effect=enqueue):
            imported=self.service.import_asset(upload,'new.mp4',store_id='jingsilu',source_path='实体店素材/高新店/穿搭展示/new.mp4')
        self.assertEqual(imported['asset']['store_id'],'gaoxin')

    def test_phone_mov_with_unsupported_audio_imports_video_and_keeps_original(self):
        source=Path(self.temp.name)/'phone.mov'
        media.run([media.binary('ffmpeg'),'-v','error','-y','-f','lavfi','-i','color=green:s=320x180:r=24','-f','lavfi','-i','anullsrc=r=48000:cl=stereo','-t','0.5','-c:v','libx264','-threads','1','-c:a','aac',str(source)])
        content=source.read_bytes();self.assertIn(b'mp4a',content)
        # Mark the audio sample entry as Apple's unsupported apac codec.
        source.write_bytes(content.replace(b'mp4a',b'apac',1));original=media.fingerprint(source)
        self.assertTrue(media.probe(source)['has_audio'])
        result=self.service.import_asset(source,'phone.mov',consume=False,store_id='gaoxin')
        self.assertFalse(result['duplicate']);self.assertEqual(result['asset']['store_id'],'gaoxin')
        asset=result['asset'];self.assertTrue(asset['metadata']['has_audio']);self.assertEqual(asset['status'],'ready')
        self.assertEqual(media.fingerprint(source),original)
        self.assertEqual(media.fingerprint(self.service.path(asset['path'])),original)
        self.assertGreater(media.probe(self.service.path(asset['metadata']['preview']))['duration_ms'],0)

    def test_folder_import_uses_the_same_automatic_processing_hook(self):
        visual=self.auto_visual()
        with patch.object(visual.v2,'submit') as submit:
            self.service.folder_import.start(str(self.base),recursive=False)
            self.service.folder_import.thread.join(30)
            self.assertFalse(self.service.folder_import.thread.is_alive())
        job=self.service.folder_import.status()
        self.assertEqual(job['failed'],0)
        self.assertEqual(submit.call_count,2)
        self.assertTrue(all(a['visual_status']=='queued' for a in self.service.assets()['items']))

    def test_restored_duplicate_id_resolves_to_original_asset_without_duplicate_card(self):
        asset=self.upload(self.videos[0])['asset'];alias='a'*32
        with self.service.store.connect(True) as db:
            db.execute('INSERT INTO production_asset_aliases(alias_id,asset_id) VALUES(?,?)',(alias,asset['id']))
        status,_,payload=self.request('GET','/api/production/assets/'+alias)
        self.assertEqual(status,200)
        self.assertEqual(json.loads(payload)['id'],asset['id'])
        self.assertEqual(self.service.assets()['total'],1)


if __name__ == '__main__':
    unittest.main()


class MaterialCatalogReviewTests(unittest.TestCase):
    def test_source_context_separates_batch_and_perspective(self):
        from app.production.material_catalog import source_context

        self.assertEqual(source_context('经四路店/2026-12-09_上午_A01/第一视角/整理叠衣/video.mov'),
                         {'shoot_batch': '2026-12-09_上午_A01', 'perspective': 'first_person'})
        self.assertEqual(source_context('经四路店/12.2/第一套/video.mov'), {})

    def test_review_is_bound_to_source_analysis_and_can_be_cleared(self):
        import sqlite3
        from contextlib import contextmanager
        from types import SimpleNamespace
        from app.production.material_catalog import MaterialCatalog, overlay

        with tempfile.TemporaryDirectory() as directory:
            @contextmanager
            def connect(write=False):
                db = sqlite3.connect(Path(directory) / 'review.db')
                db.row_factory = sqlite3.Row
                try:
                    with db:
                        yield db
                finally:
                    db.close()

            with connect(True) as db:
                db.executescript('''
                    CREATE TABLE production_visual_runs(id,asset_id,fingerprint,status,created_at);
                    CREATE TABLE production_visual_clips(analysis_id,clip_id,start_ms,end_ms,body);
                    INSERT INTO production_visual_runs VALUES('run','asset','fp','done','2026-12-09');
                    INSERT INTO production_visual_clips VALUES('run','C1',100,2500,'{}');
                ''')
            service = SimpleNamespace(store=SimpleNamespace(connect=connect),
                                      asset=lambda _: {'id': 'asset', 'fingerprint': 'fp'})
            catalog = MaterialCatalog(service)
            body = dict(analysis_id='run', clip_id='C1', status='approved', start_ms=250,
                        end_ms=1500, action='手将同款衣服叠平', stage='fold', outfit_id='A01')
            review = catalog.review('asset', body)['clips'][0]['review']
            self.assertEqual(overlay({}, review),
                             dict(start_ms=250, end_ms=1500, visual_content=body['action'],
                                  stage='fold', outfit_id='A01'))
            with self.assertRaisesRegex(ValueError, '重新打开'):
                catalog.review('asset', dict(body, analysis_id='old'))
            excluded = catalog.review('asset', dict(body, status='excluded'))['clips'][0]['review']
            self.assertIsNone(overlay({}, excluded))
            self.assertIsNone(catalog.review('asset', dict(body, status='pending'))['clips'][0]['review'])
