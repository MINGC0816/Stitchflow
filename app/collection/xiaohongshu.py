"""TikHub Xiaohongshu App V2 adapter: creator search, posted notes, note media.

The App V2 series is the only supported Xiaohongshu series on TikHub (App V1 and
Web V2/V3 were retired on 2026-06-17). Every paid call is made through the shared
:class:`TikHubClient`, so the API key never leaves the server and no request is
retried blindly.

A note that upstream reports as text/image carries no MP4; the video workbench
only stores notes whose ``type`` is ``video``, which mirrors the Douyin adapter
that rejects image posts.
"""
from __future__ import annotations

from datetime import datetime, timedelta
import re
from urllib.parse import urlsplit

from app.collection.douyin_search import TZ_CN, heat_score, number, published_at, select_candidates
from app.collection.tikhub_client import TikHubClient, TikHubError, nested_data

XIAOHONGSHU = 'xiaohongshu'
OBJECT_ID = re.compile(r'[0-9a-f]{24}')
PROFILE_PATH = re.compile(r'/user/profile/([0-9a-f]{24})/?')
NOTE_PATH = re.compile(r'/(?:explore|discovery/item)/([0-9a-f]{24})/?')
SEARCH_USERS = '/api/v1/xiaohongshu/app_v2/search_users'
USER_NOTES = '/api/v1/xiaohongshu/app_v2/get_user_posted_notes'
VIDEO_NOTE = '/api/v1/xiaohongshu/app_v2/get_video_note_detail'
IMAGE_NOTE = '/api/v1/xiaohongshu/app_v2/get_image_note_detail'
# Media hosts observed on the App V2 payloads: sns-video-al.xhscdn.com,
# sns-v11-ae.rednotecdn.com, sns-i14-ae.rednotecdn.com, ci.xiaohongshu.com.
CDN_SUFFIXES = ('xhscdn.com', 'rednotecdn.com', 'xiaohongshu.com')
REFERER = 'https://www.xiaohongshu.com/'


def xhs_profile_link(source):
    """Accept a profile URL or a bare 24-hex user id; return (user_id, canonical URL)."""
    if not isinstance(source, str):
        raise ValueError('请输入完整的小红书博主主页链接（https://www.xiaohongshu.com/user/profile/...）。')
    value = source.strip()
    if OBJECT_ID.fullmatch(value):
        return value, f'{REFERER}user/profile/{value}'
    parsed = urlsplit(value)
    host = (parsed.hostname or '').lower()
    if parsed.scheme not in ('https', 'http') or host not in ('xiaohongshu.com', 'www.xiaohongshu.com'):
        raise ValueError('仅支持小红书博主主页链接（https://www.xiaohongshu.com/user/profile/...）。')
    match = PROFILE_PATH.fullmatch(parsed.path)
    if not match:
        raise ValueError('这条链接不是小红书博主主页，请在小红书打开博主主页后复制链接。')
    return match.group(1), f'{REFERER}user/profile/{match.group(1)}'


def xhs_note_id(source):
    """Return the 24-hex note id of a note link (explore / discovery item), else None."""
    if not isinstance(source, str):
        return None
    value = source.strip()
    if OBJECT_ID.fullmatch(value):
        return value
    parsed = urlsplit(value)
    host = (parsed.hostname or '').lower()
    if parsed.scheme not in ('https', 'http') or not (
            host in ('xiaohongshu.com', 'www.xiaohongshu.com') or host.endswith('.xiaohongshu.com')):
        return None
    match = NOTE_PATH.fullmatch(parsed.path)
    return match.group(1) if match else None


def clean_cover(url):
    """Xiaohongshu serves HEIF by default; browsers need JPEG."""
    if not isinstance(url, str) or not url.startswith(('https://', 'http://')):
        return None
    url = url.replace('http://', 'https://', 1)
    return url.replace('format/heif', 'format/jpg') if 'format/heif' in url else url


def clean_text(value, limit=500):
    if not isinstance(value, str):
        return ''
    return re.sub(r'\s+', ' ', value).strip()[:limit]


def _video_block(raw):
    block = raw.get('video_info_v2')
    return block if isinstance(block, dict) else {}


def _cover(raw):
    v2 = _video_block(raw)
    image = v2.get('image') if isinstance(v2.get('image'), dict) else {}
    for candidate in (image.get('thumbnail_dim'), image.get('thumbnail')):
        cover = clean_cover(candidate)
        if cover:
            return cover
    images = raw.get('images_list')
    if isinstance(images, list):
        for entry in images:
            if isinstance(entry, dict):
                cover = clean_cover(entry.get('url_size_large') or entry.get('url'))
                if cover:
                    return cover
    return None


def _duration_ms(raw):
    v2 = _video_block(raw)
    capa = v2.get('capa') if isinstance(v2.get('capa'), dict) else {}
    seconds = number(capa.get('duration'))
    if seconds is None:
        video = raw.get('video') if isinstance(raw.get('video'), dict) else {}
        seconds = number(video.get('duration'))
    return seconds * 1000 if seconds else None


def note_title(raw):
    for field in ('display_title', 'title'):
        text = clean_text(raw.get(field))
        if text:
            return text
    desc = clean_text(raw.get('desc'), 500)
    return desc.split('\n')[0][:500] if desc else ''


def normalize_note(raw, *, source='tikhub_xhs'):
    """Map one App V2 note onto the workbench candidate shape. Video notes only."""
    if not isinstance(raw, dict):
        return None
    note_id = str(raw.get('id') or raw.get('note_id') or '')
    if not OBJECT_ID.fullmatch(note_id):
        return None
    if str(raw.get('type') or '').strip().lower() != 'video':
        return None
    user = raw.get('user') if isinstance(raw.get('user'), dict) else {}
    metrics = {
        'likes': number(raw.get('likes') if raw.get('likes') is not None else raw.get('liked_count')),
        'comments': number(raw.get('comments_count') if raw.get('comments_count') is not None
                           else raw.get('comment_count')),
        'favorites': number(raw.get('collected_count')),
        'shares': number(raw.get('share_count') if raw.get('share_count') is not None
                         else raw.get('shared_count')),
    }
    return {
        'id': 'xhs-' + note_id,
        'platform': XIAOHONGSHU,
        'url': f'{REFERER}explore/{note_id}',
        'title': note_title(raw) or '小红书笔记 ' + note_id,
        'author': clean_text(user.get('nickname') or user.get('name'), 80) or None,
        'author_sec_uid': user.get('userid') or user.get('user_id') or user.get('id') or None,
        'published_at': published_at(raw.get('create_time') or raw.get('time')),
        'cover_url': _cover(raw),
        'duration_ms': _duration_ms(raw),
        'metrics': metrics,
        'heat': heat_score(metrics),
        'source': source,
    }


def normalize_creator(raw):
    if not isinstance(raw, dict):
        return None
    user_id = str(raw.get('id') or raw.get('userid') or raw.get('user_id') or '')
    if not OBJECT_ID.fullmatch(user_id):
        return None
    nickname = clean_text(raw.get('name') or raw.get('nickname'), 80)
    if not nickname:
        return None
    return {
        'user_id': user_id, 'nickname': nickname,
        'description': clean_text(raw.get('desc'), 220),
        'avatar_url': clean_cover(raw.get('image')),
        'red_id': clean_text(raw.get('red_id'), 40) or None,
        'fans': clean_text(raw.get('sub_title'), 40) or None,
    }


def play_urls(raw):
    """Collect the note's MP4 URLs in quality order; never persist them."""
    video = raw.get('video') if isinstance(raw.get('video'), dict) else {}
    urls = []
    media = _video_block(raw).get('media')
    stream = media.get('stream') if isinstance(media, dict) else None
    for codec in ('h264', 'h265', 'av1'):
        entries = stream.get(codec) if isinstance(stream, dict) else None
        for entry in entries or []:
            if isinstance(entry, dict) and entry.get('format', 'mp4').lower() == 'mp4':
                urls.append(entry.get('master_url'))
    for entry in video.get('url_info_list') or []:
        if isinstance(entry, dict):
            urls.append(entry.get('url'))
    urls.append(video.get('url'))
    found = []
    for url in urls:
        if not isinstance(url, str) or not url:
            continue
        url = url.replace('http://', 'https://', 1)
        if url.startswith('https://') and url not in found:
            found.append(url)
    return found


class XiaohongshuClient(TikHubClient):
    @staticmethod
    def _content(payload):
        """App V2 nests the payload as data.data and repeats its own status code."""
        wrapper = payload.get('data') if isinstance(payload, dict) else None
        if isinstance(wrapper, dict):
            code = wrapper.get('code')
            if code is not None and str(code) not in ('0', '200'):
                message = clean_text(wrapper.get('msg') or wrapper.get('message') or '笔记或用户不可访问', 160)
                raise TikHubError(f'小红书接口返回 {code}：{message}')
            inner = wrapper.get('data')
            if inner is not None:
                return inner, wrapper
        return nested_data(payload), {}

    def _get(self, endpoint, **params):
        payload = self._call('GET', endpoint, params={k: v for k, v in params.items() if v not in (None, '')})
        return self._content(payload)

    def search_creators(self, nickname, page=1, search_id=None):
        if not isinstance(nickname, str) or not 1 <= len(nickname.strip()) <= 100:
            raise ValueError('博主昵称长度须为 1～100 字。')
        body, wrapper = self._get(SEARCH_USERS, keyword=nickname.strip(),
                                  page=max(1, int(page or 1)), search_id=search_id)
        rows = body.get('users') if isinstance(body, dict) else None
        if not isinstance(rows, list):
            raise TikHubError('TikHub 未返回小红书用户搜索结果。')
        creators = {}
        for row in rows:
            creator = normalize_creator(row)
            if creator:
                creators.setdefault(creator['user_id'], creator)
        return {
            'items': sorted(creators.values(),
                            key=lambda row: row['nickname'].casefold() != nickname.strip().casefold()),
            'search_id': wrapper.get('search_id'),
        }

    def profile(self, user_id, *, candidates=50, days=7, sort='newest', min_likes=0, progress=None):
        """Page the creator's posted notes, then apply the shared local filters."""
        match = OBJECT_ID.fullmatch(str(user_id or ''))
        if not match:
            raise ValueError('小红书用户 ID 无效。')
        user_id = match.group(0)
        cutoff = (datetime.now(TZ_CN) - timedelta(days=days) - timedelta(hours=12)) if days and days > 0 else None
        cursor, pages, notes, seen_cursors = None, 0, {}, set()
        stop, page_error, has_more = 'page_limit', None, None
        while pages < 20 and len(notes) < candidates:
            if progress:
                progress(f'TikHub 小红书笔记：第 {pages + 1} 页 / 已获得 {len(notes)} 条')
            try:
                body, wrapper = self._get(USER_NOTES, user_id=user_id, cursor=cursor)
            except TikHubError as error:
                if pages:
                    # First page failing means we have nothing to show; a later
                    # page failing should keep what was already collected.
                    stop, page_error = 'page_request_failed', str(error)
                    break
                raise
            rows = body.get('notes') if isinstance(body, dict) else None
            if not isinstance(rows, list):
                raise TikHubError('TikHub 未返回小红书笔记列表。')
            pages += 1
            if not rows:
                stop = 'empty_page'
                break
            non_sticky_dates = []
            for item in rows:
                if isinstance(item, dict) and not item.get('sticky'):
                    when = published_at(item.get('create_time') or item.get('time'))
                    if when:
                        try:
                            non_sticky_dates.append(datetime.fromisoformat(when))
                        except ValueError:
                            pass
                note = normalize_note(item)
                if note:
                    notes.setdefault(note['id'], note)
                    if len(notes) >= candidates:
                        break
            if len(notes) >= candidates:
                stop = 'candidate_limit'
                break
            if cutoff is not None and non_sticky_dates and min(non_sticky_dates) < cutoff:
                stop = 'date_cutoff'
                break
            has_more = body.get('has_more')
            if has_more is False:
                stop = 'pagination_exhausted'
                break
            last = rows[-1] if isinstance(rows[-1], dict) else {}
            next_cursor = last.get('cursor') or last.get('id') or wrapper.get('cursor')
            if not isinstance(next_cursor, str) or not next_cursor or next_cursor in seen_cursors:
                stop = 'invalid_cursor'
                break
            seen_cursors.add(next_cursor)
            cursor = next_cursor
        all_rows = list(notes.values())
        ranked, report = select_candidates(all_rows, days=days, sort=sort, min_likes=min_likes)
        return ranked, all_rows, dict(report, pages=pages, stop_reason=stop,
            received=len(all_rows), requested=candidates,
            last_has_more=has_more if pages else None,
            pagination_error=page_error,
            collection_complete=stop in ('pagination_exhausted', 'empty_page', 'date_cutoff'))

    def note(self, note_id):
        """Fetch one note detail; the video endpoint only answers video notes."""
        match = OBJECT_ID.fullmatch(str(note_id or ''))
        if not match:
            raise ValueError('小红书笔记 ID 无效。')
        body, _ = self._get(VIDEO_NOTE, note_id=match.group(0))
        rows = body if isinstance(body, list) else [body]
        for entry in rows:
            if isinstance(entry, dict):
                for item in entry.get('note_list') or []:
                    if isinstance(item, dict) and str(item.get('id') or '') == match.group(0):
                        return item
        raise TikHubError(f'笔记 {match.group(0)} 无法访问、已删除，或不是视频笔记。')

    def _video_media_from_posted_notes(self, note_id, user_id, max_pages=5):
        """Fallback when get_video_note_detail is degraded: read video_info_v2 from posted notes."""
        if not OBJECT_ID.fullmatch(str(user_id or '')):
            return []
        cursor, seen = None, set()
        for _ in range(max_pages):
            body, wrapper = self._get(USER_NOTES, user_id=str(user_id), cursor=cursor)
            rows = body.get('notes') if isinstance(body, dict) else None
            if not isinstance(rows, list) or not rows:
                return []
            for item in rows:
                if isinstance(item, dict) and str(item.get('id') or item.get('note_id') or '') == note_id:
                    return play_urls(item)
            if body.get('has_more') is False:
                return []
            last = rows[-1] if isinstance(rows[-1], dict) else {}
            next_cursor = last.get('cursor') or last.get('id') or wrapper.get('cursor')
            if not isinstance(next_cursor, str) or not next_cursor or next_cursor in seen:
                return []
            seen.add(next_cursor)
            cursor = next_cursor
        return []

    def video_media(self, video_id, *, user_id=None):
        """Fresh MP4 candidates for one stored note id (``xhs-`` prefix optional)."""
        note_id = str(video_id or '').removeprefix('xhs-')
        match = OBJECT_ID.fullmatch(note_id)
        if not match:
            raise ValueError('小红书笔记 ID 无效。')
        note_id = match.group(0)
        primary_error = None
        try:
            urls = play_urls(self.note(note_id))
            if urls:
                return urls
        except TikHubError as error:
            primary_error = error
        if user_id and OBJECT_ID.fullmatch(str(user_id)):
            try:
                urls = self._video_media_from_posted_notes(note_id, str(user_id))
                if urls:
                    return urls
            except TikHubError:
                pass
        if primary_error is not None:
            raise primary_error
        raise TikHubError(f'小红书笔记 {note_id} 未返回视频播放地址。')

    def resolve_note_author(self, share_text):
        """Turn a shared note link into its creator, so a note link can be added."""
        note_id = xhs_note_id(share_text)
        if not note_id:
            raise ValueError('请粘贴小红书笔记链接或博主主页链接。')
        body, _ = self._get(IMAGE_NOTE, note_id=note_id)
        rows = body if isinstance(body, list) else [body]
        for entry in rows:
            if not isinstance(entry, dict):
                continue
            for item in entry.get('note_list') or []:
                if not isinstance(item, dict):
                    continue
                user = item.get('user') if isinstance(item.get('user'), dict) else {}
                user_id = str(user.get('userid') or user.get('user_id') or user.get('id') or '')
                if OBJECT_ID.fullmatch(user_id):
                    return {'user_id': user_id,
                            'nickname': clean_text(user.get('nickname') or user.get('name'), 80) or None,
                            'profile_url': f'{REFERER}user/profile/{user_id}'}
        raise TikHubError('未能从这条笔记找到作者，请改用博主主页链接。')
