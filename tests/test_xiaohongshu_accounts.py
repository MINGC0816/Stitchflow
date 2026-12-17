"""Xiaohongshu benchmark accounts: link parsing, note filtering, registry, media.

All API payloads are captured shapes from the App V2 series (checked 2026-12-08)
and injected through the client's transport hook, so no test spends credits.
"""
import json
import tempfile
import unittest
from pathlib import Path

from app.collection.collection_store import CollectionStore
from app.collection.xiaohongshu import (
    XIAOHONGSHU, XiaohongshuClient, normalize_note, play_urls, xhs_note_id, xhs_profile_link)
from app.media.transcription_engine import VIDEO_ID, VIDEO_NAME, media_in_data
from app.shared.workbench_store import WorkbenchStore
import app.media.media_download as media_download

USER_ID = '632bca76000000002303a041'
NOTE_ID = '6aef3041000000001802f3fb'
PROFILE = f'https://www.xiaohongshu.com/user/profile/{USER_ID}'
NOTE = f'https://www.xiaohongshu.com/discovery/item/{NOTE_ID}?xsec_token=CB1i&xsec_source=pc_share'


def note_payload(note_id=NOTE_ID, note_type='video', likes=2006):
    """One note as the posted-notes list returns it."""
    return {
        'id': note_id, 'type': note_type, 'display_title': '辽宁沈阳韩国女装店，上班上班～',
        'desc': '#韩国女装[话题]#', 'likes': likes, 'collected_count': 790, 'comments_count': 169,
        'share_count': 360, 'create_time': 1794060353, 'cursor': note_id, 'sticky': False,
        'user': {'nickname': 'Laisen韩国女装', 'userid': USER_ID,
                 'images': 'https://sns-avatar-qc.xhscdn.com/avatar/a?imageView2/2/w/80/format/jpg'},
        'images_list': [{'url': 'https://sns-i14-ae.rednotecdn.com/abc?imageView2/2/w/576/format/heif/q/58'}],
        'video_info_v2': {
            'capa': {'duration': 160},
            'image': {'thumbnail_dim': 'https://sns-i14-ae.rednotecdn.com/frame/1.webp?imageView2/2/w/720/format/heif'},
            'media': {'stream': {'h264': [{'format': 'mp4', 'duration': 160000, 'width': 720, 'height': 1280,
                                           'master_url': 'https://sns-v11-ae.rednotecdn.com/stream/1/a.mp4?sign=x'}]}},
        },
    }


class FakeTransport:
    """Serves canned App V2 envelopes and records the requested endpoints."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def __call__(self, request, timeout=None):
        url = request.full_url
        self.calls.append(url.split('?')[0])
        for suffix, payload in self.routes.items():
            if url.split('?')[0].endswith(suffix):
                body = json.dumps({'code': 200, 'data': {'code': 0, 'data': payload}}, ensure_ascii=False)
                return _Response(body.encode())
        return _Response(json.dumps({'code': 200, 'data': {'code': 0, 'data': {}}}).encode())


class _Response:
    def __init__(self, raw):
        self.raw, self.status, self.headers = raw, 200, {'Content-Type': 'application/json'}

    def read(self, *_):
        return self.raw

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def client(routes):
    return XiaohongshuClient(key='test-only', transport=FakeTransport(routes), capture_raw=False)


class LinkParsingTests(unittest.TestCase):
    def test_profile_link_accepts_url_and_bare_user_id(self):
        self.assertEqual((USER_ID, PROFILE), xhs_profile_link(PROFILE))
        self.assertEqual((USER_ID, PROFILE), xhs_profile_link(USER_ID))
        self.assertEqual((USER_ID, PROFILE), xhs_profile_link(PROFILE + '?xsec_token=x'))

    def test_profile_link_rejects_other_platforms_and_note_links(self):
        for value in ('https://www.douyin.com/user/MS4wLjABAAAAx', NOTE, 'not-a-link', ''):
            with self.assertRaises(ValueError):
                xhs_profile_link(value)

    def test_note_id_reads_both_note_paths(self):
        self.assertEqual(NOTE_ID, xhs_note_id(NOTE))
        self.assertEqual(NOTE_ID, xhs_note_id(f'https://www.xiaohongshu.com/explore/{NOTE_ID}'))
        self.assertIsNone(xhs_note_id(PROFILE))


class NoteNormalizationTests(unittest.TestCase):
    def test_video_note_maps_to_candidate_shape(self):
        row = normalize_note(note_payload())
        self.assertEqual('xhs-' + NOTE_ID, row['id'])
        self.assertEqual(XIAOHONGSHU, row['platform'])
        self.assertEqual('Laisen韩国女装', row['author'])
        self.assertEqual(USER_ID, row['author_sec_uid'])
        self.assertEqual(2006, row['metrics']['likes'])
        self.assertEqual(790, row['metrics']['favorites'])
        self.assertEqual(160000, row['duration_ms'])
        self.assertEqual('2026-11-07T22:05:53+08:00', row['published_at'])
        # Covers default to HEIF, which browsers cannot render.
        self.assertNotIn('format/heif', row['cover_url'])
        self.assertEqual('https://www.xiaohongshu.com/explore/' + NOTE_ID, row['url'])

    def test_image_note_is_rejected_like_douyin_image_posts(self):
        self.assertIsNone(normalize_note(note_payload(note_type='normal')))
        self.assertIsNone(normalize_note({'id': 'short', 'type': 'video'}))

    def test_play_urls_prefers_h264_and_never_keeps_http(self):
        raw = note_payload()
        raw['video'] = {'url': 'http://sns-video-al.xhscdn.com/pre_post/b'}
        urls = play_urls(raw)
        self.assertTrue(urls[0].startswith('https://sns-v11-ae.rednotecdn.com/'))

    def test_profile_stops_early_when_non_sticky_notes_pass_days_cutoff(self):
        import time
        recent = note_payload('6b16c0d90000000025038bc8')
        recent['create_time'] = int(time.time()) - 3600
        old = note_payload(NOTE_ID)
        old['create_time'] = int(time.time()) - 30 * 86400
        fake = FakeTransport({'/get_user_posted_notes': {'notes': [recent, old], 'has_more': True}})
        api = XiaohongshuClient(key='test-only', transport=fake, capture_raw=False)
        ranked, rows, report = api.profile(USER_ID, candidates=50, days=7, sort='newest')
        self.assertEqual('date_cutoff', report['stop_reason'])
        self.assertTrue(report['collection_complete'])
        self.assertEqual(1, report['pages'])
        self.assertEqual(1, len(ranked))

    def test_profile_ignores_sticky_old_note_for_date_cutoff(self):
        import time
        pinned_old = note_payload(NOTE_ID)
        pinned_old['sticky'] = True
        pinned_old['create_time'] = int(time.time()) - 60 * 86400
        recent = note_payload('6b16c0d90000000025038bc8')
        recent['create_time'] = int(time.time()) - 3600
        fake = FakeTransport({'/get_user_posted_notes': {'notes': [pinned_old, recent], 'has_more': True}})
        api = XiaohongshuClient(key='test-only', transport=fake, capture_raw=False)
        _, _, report = api.profile(USER_ID, candidates=50, days=7, sort='newest')
        self.assertEqual('invalid_cursor', report['stop_reason'])
        self.assertEqual(2, report['pages'])

    def test_video_media_falls_back_to_posted_notes_when_detail_fails(self):
        from app.collection.tikhub_client import TikHubError
        posted = {'notes': [note_payload()], 'has_more': False}
        fake = FakeTransport({'/get_user_posted_notes': posted})
        api = XiaohongshuClient(key='test-only', transport=fake, capture_raw=False)
        api.note = lambda _nid: (_ for _ in ()).throw(TikHubError('TikHub HTTP 400：请求失败'))
        urls = api.video_media('xhs-' + NOTE_ID, user_id=USER_ID)
        self.assertTrue(urls[0].startswith('https://sns-v11-ae.rednotecdn.com/'))
        self.assertTrue(all(url.startswith('https://') for url in urls))


class ClientTests(unittest.TestCase):
    def test_profile_applies_local_filters_and_stops_on_cursor_loop(self):
        page = [note_payload(), note_payload('6b16c0d90000000025038bc8')]
        fake = FakeTransport({'/get_user_posted_notes': {'notes': page, 'has_more': True}})
        api = XiaohongshuClient(key='test-only', transport=fake, capture_raw=False)
        ranked, rows, report = api.profile(USER_ID, candidates=50, days=0, sort='newest')
        self.assertEqual(2, len(rows))
        self.assertEqual(2, len(ranked))
        # A repeated last cursor must stop paging instead of re-billing the same page.
        self.assertEqual('invalid_cursor', report['stop_reason'])
        self.assertEqual(2, report['pages'])

    def test_profile_stops_when_api_reports_no_more(self):
        fake = FakeTransport({'/get_user_posted_notes': {'notes': [note_payload()], 'has_more': False}})
        api = XiaohongshuClient(key='test-only', transport=fake, capture_raw=False)
        _, _, report = api.profile(USER_ID, candidates=50, days=0)
        self.assertEqual('pagination_exhausted', report['stop_reason'])
        self.assertTrue(report['collection_complete'])

    def test_search_creators_deduplicates_by_user_id(self):
        users = [{'id': USER_ID, 'name': 'Laisen韩国女装', 'sub_title': '粉丝 9999', 'red_id': '5441957704'},
                 {'id': USER_ID, 'name': 'Laisen韩国女装', 'sub_title': '粉丝 9999'},
                 {'id': '6492d55a00000000100353c9', 'name': 'Apm Laisen韩国女装'}]
        fake = FakeTransport({'/search_users': {'users': users, 'filters': []}})
        api = XiaohongshuClient(key='test-only', transport=fake, capture_raw=False)
        result = api.search_creators('Laisen韩国女装')
        self.assertEqual(2, len(result['items']))
        self.assertEqual(USER_ID, result['items'][0]['user_id'])

    def test_empty_search_keyword_is_rejected_before_any_paid_call(self):
        fake = FakeTransport({})
        api = XiaohongshuClient(key='test-only', transport=fake, capture_raw=False)
        with self.assertRaises(ValueError):
            api.search_creators('  ')
        self.assertEqual([], fake.calls)

    def test_video_media_returns_streams_for_a_video_note(self):
        detail = {'note_list': [note_payload()]}
        fake = FakeTransport({'/get_video_note_detail': detail})
        api = XiaohongshuClient(key='test-only', transport=fake, capture_raw=False)
        urls = api.video_media('xhs-' + NOTE_ID)
        self.assertTrue(urls[0].startswith('https://sns-v11-ae.rednotecdn.com/'))

    def test_note_author_resolution_uses_the_note_detail(self):
        detail = {'note_list': [note_payload()]}
        fake = FakeTransport({'/get_image_note_detail': detail})
        api = XiaohongshuClient(key='test-only', transport=fake, capture_raw=False)
        author = api.resolve_note_author(NOTE)
        self.assertEqual(USER_ID, author['user_id'])
        self.assertEqual(PROFILE, author['profile_url'])


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.filename = Path(self.folder.name) / 'collections.db'
        self.accounts = WorkbenchStore(CollectionStore(self.filename))

    def tearDown(self):
        self.folder.cleanup()

    def test_account_is_created_from_a_bare_user_id_and_is_platform_bound(self):
        account = self.accounts.create_account({'platform': XIAOHONGSHU, 'source': USER_ID,
                                                'nickname': 'Laisen韩国女装'})
        self.assertEqual(USER_ID, account['sec_uid'])
        self.assertEqual(PROFILE, account['profile_url'])
        self.assertEqual('Laisen韩国女装', account['display_name'])
        self.assertEqual(1, self.accounts.list_accounts(platform=XIAOHONGSHU)['total'])
        with self.assertRaises(ValueError):
            self.accounts.update_account(account['account_id'], {'platform': 'douyin'})

    def test_douyin_link_is_refused_for_a_xiaohongshu_account(self):
        with self.assertRaises(ValueError):
            self.accounts.create_account(
                {'platform': XIAOHONGSHU, 'source': 'https://www.douyin.com/user/MS4wLjABAAAAx'})

    def test_unknown_platform_is_refused(self):
        with self.assertRaises(ValueError):
            self.accounts.create_account({'platform': 'kuaishou', 'source': USER_ID})


class MediaTests(unittest.TestCase):
    def test_only_xiaohongshu_cdn_hosts_are_downloadable(self):
        self.assertTrue(media_download.safe_url('https://sns-video-al.xhscdn.com/a.mp4', XIAOHONGSHU))
        self.assertTrue(media_download.safe_url('https://sns-v11-ae.rednotecdn.com/a.mp4', XIAOHONGSHU))
        self.assertFalse(media_download.safe_url('https://v3.douyinvod.com/a.mp4', XIAOHONGSHU))
        self.assertFalse(media_download.safe_url('http://sns-video-al.xhscdn.com/a.mp4', XIAOHONGSHU))
        self.assertTrue(media_download.safe_url('https://v3.douyinvod.com/a.mp4', 'douyin'))

    def test_stored_note_file_is_accepted_by_the_transcription_whitelist(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            (data / 'library_media').mkdir()
            target = data / 'library_media' / f'xhs-{NOTE_ID}.mp4'
            target.write_bytes(b'0000ftyp' + b'0' * 300)
            path, video_id = media_in_data(data, f'library_media/xhs-{NOTE_ID}.mp4')
            self.assertEqual('xhs-' + NOTE_ID, video_id)
            self.assertEqual(target.resolve(), path)

    def test_video_id_patterns_cover_all_three_platforms(self):
        for value in (f'xhs-{NOTE_ID}', 'wechat-15056732510488894710', '7350810998023949599'):
            self.assertTrue(VIDEO_ID.fullmatch(value), value)
        self.assertTrue(VIDEO_NAME.fullmatch(f'xhs-{NOTE_ID}.mp4'))
        self.assertFalse(VIDEO_NAME.fullmatch('xhs-short.mp4'))


if __name__ == '__main__':
    unittest.main()
