"""Unit tests for creative_library (生产素材库2) clip and moment deletion."""
import hashlib
import io
import json
import os
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from app.video import creative_library as cl


class _FakeHandler:
    def __init__(self, path, body=None, origin='http://127.0.0.1:8788'):
        self.path = path
        raw = json.dumps(body).encode('utf-8') if body is not None else b''
        self.rfile = io.BytesIO(raw)
        self.headers = {
            'Content-Length': str(len(raw)),
            'Host': '127.0.0.1:8788',
            'Origin': origin,
        }
        self.sent = []

    def send_data(self, data, status=200, mime='application/json'):
        self.sent.append((status, data, mime))


class CreativeLibraryDeleteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.originals = self.root / 'originals'
        self.cache = self.root / 'cache'
        self.db_path = self.root / 'index.sqlite'
        self.originals.mkdir(parents=True)
        self.cache.mkdir(parents=True)
        self.patches = [
            patch.object(cl, 'ROOT', self.root),
            patch.object(cl, 'ORIGINALS', self.originals),
            patch.object(cl, 'CACHE', self.cache),
            patch.object(cl, 'DATABASE', self.db_path),
            patch.object(cl, 'same_origin_request', return_value=True),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def _seed(self, rel, digest='abc123def456', moments=None, edit=None):
        file_path = self.originals.joinpath(*rel.split('/'))
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_bytes(b'0000ftyp-test-' + rel.encode('utf-8'))
        eid = hashlib.sha256(rel.encode()).hexdigest()[:32]
        (self.cache / f'{eid}.jpg').write_bytes(b'jpg')
        (self.cache / f'{digest}.mp4').write_bytes(b'mp4')
        info = {
            'id': eid,
            'name': file_path.name,
            'relative': rel,
            'store': rel.split('/')[0],
            'category': '店内环境',
            'style': '',
            'career': '',
            'batch': '',
            'outfit': '',
            'stage': 0,
            'hash': digest,
            'duration': 12.0,
            'width': 1080,
            'height': 1920,
            'moments': moments if moments is not None else [
                {'start': 1.0, 'end': 4.0, 'tags': ['门头']},
                {'start': 5.0, 'end': 8.5, 'tags': ['陈列']},
            ],
        }
        with closing(cl.connect()) as db:
            db.execute(
                'INSERT INTO entries VALUES(?,?,?,?,?)',
                (eid, rel, '1:1', json.dumps(info, ensure_ascii=False), json.dumps(edit or {}, ensure_ascii=False)),
            )
            db.commit()
        return eid, file_path

    def test_delete_single_clip_removes_original_db_cover_proxy_and_keeps_hardlink(self):
        eid, orig = self._seed('经四路店/01_泛素材/店内环境/clip1.mp4', digest='hash_single')
        project_copy = self.root / 'project_asset.mp4'
        os.link(orig, project_copy)

        res = cl.delete_entries(eid)
        self.assertTrue(res['ok'])
        self.assertEqual(res['deleted'], 1)
        self.assertEqual(res['ids'], [eid])
        self.assertFalse(orig.exists())
        self.assertFalse((self.cache / f'{eid}.jpg').exists())
        self.assertFalse((self.cache / 'hash_single.mp4').exists())
        # Hard-linked copy used by an existing project stays intact.
        self.assertTrue(project_copy.exists())
        self.assertTrue(project_copy.read_bytes().startswith(b'0000ftyp-test-'))
        self.assertEqual(cl.catalog(details=False)['items'], [])

    def test_delete_preserves_shared_proxy_when_another_entry_uses_same_hash(self):
        eid1, orig1 = self._seed('经四路店/01_泛素材/店内环境/a.mp4', digest='shared_hash')
        eid2, orig2 = self._seed('经四路店/01_泛素材/店内环境/b.mp4', digest='shared_hash')

        cl.delete_entries([eid1])
        self.assertFalse(orig1.exists())
        self.assertTrue(orig2.exists())
        self.assertTrue((self.cache / 'shared_hash.mp4').exists())

        cl.delete_entries([eid2])
        self.assertFalse(orig2.exists())
        self.assertFalse((self.cache / 'shared_hash.mp4').exists())

    def test_delete_validation_and_http_handler(self):
        with self.assertRaises(ValueError):
            cl.delete_entries('bad-id')
        with self.assertRaises(ValueError):
            cl.delete_entries([])
        with self.assertRaises(LookupError):
            cl.delete_entries('0' * 32)

        eid, orig = self._seed('经四路店/01_泛素材/店内环境/via_api.mp4', digest='api_hash')
        h = _FakeHandler('/api/creative-library/delete', {'id': eid})
        handled = cl.handle(h, 'POST', store=None)
        self.assertTrue(handled)
        self.assertEqual(h.sent[0][0], 200)
        self.assertEqual(h.sent[0][1]['deleted'], 1)
        self.assertFalse(orig.exists())

    def test_edit_deletes_single_moment_all_moments_and_resets_to_auto(self):
        eid, _ = self._seed('经四路店/01_泛素材/店内环境/moments.mp4', digest='m_hash')
        # Delete one moment (keep second)
        h1 = _FakeHandler('/api/creative-library/edit', {
            'id': eid,
            'manual': False,
            'labels': ['陈列'],
            'start': None,
            'disabled': False,
            'moments': [{'start': 5.0, 'end': 8.5, 'tags': ['陈列']}],
        })
        cl.handle(h1, 'POST', store=None)
        self.assertEqual(h1.sent[0][0], 200)
        item = cl.catalog(details=False)['items'][0]
        self.assertTrue(item['custom_moments'])
        self.assertEqual(len(item['moments']), 1)
        self.assertEqual(item['moments'][0]['start'], 5.0)

        # Delete ALL moments explicitly -> stays empty, does not silently revert
        h2 = _FakeHandler('/api/creative-library/edit', {
            'id': eid,
            'manual': False,
            'labels': ['陈列'],
            'start': None,
            'disabled': False,
            'moments': [],
        })
        cl.handle(h2, 'POST', store=None)
        self.assertEqual(h2.sent[0][0], 200)
        item2 = cl.catalog(details=False)['items'][0]
        self.assertTrue(item2['custom_moments'])
        self.assertEqual(item2['moments'], [])
        self.assertFalse(item2['ready'])

        # Reset to auto (moments: None) -> restores original 2 auto moments
        h3 = _FakeHandler('/api/creative-library/edit', {
            'id': eid,
            'manual': False,
            'labels': ['陈列'],
            'start': None,
            'disabled': False,
            'moments': None,
        })
        cl.handle(h3, 'POST', store=None)
        self.assertEqual(h3.sent[0][0], 200)
        item3 = cl.catalog(details=False)['items'][0]
        self.assertFalse(item3.get('custom_moments'))
        self.assertEqual(len(item3['moments']), 2)
        self.assertTrue(item3['ready'])


if __name__ == '__main__':
    unittest.main()
