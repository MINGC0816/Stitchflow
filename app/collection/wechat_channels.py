"""TikHub WeChat Search V2 and Channels V2 adapters."""
from html import unescape
import re
from urllib.parse import urlsplit

from app.collection.douyin_search import heat_score, number, published_at, select_candidates
from app.collection.tikhub_client import TikHubClient, TikHubError, _has_more, nested_data, response_layers

WECHAT_CHANNELS = 'wechat_channels'
FINDER_USERNAME = re.compile(r'v2_[A-Za-z0-9_-]{1,200}@finder')
OBJECT_ID = re.compile(r'[0-9]{1,20}')
SEARCH = '/api/v1/wechat_search/v2/fetch_search'
CHANNELS = '/api/v1/wechat_channels/v2/'
CDN_HOSTS = ('wxapp.tc.qq.com', 'finder.video.qq.com', 'findermp.video.qq.com',
             'finder.video.wx.qq.com', 'findervod.video.qq.com')


def clean_text(value):
    return unescape(re.sub(r'<[^>]*>', '', value)).strip() if isinstance(value, str) else ''


def require_username(value):
    if not isinstance(value, str) or not FINDER_USERNAME.fullmatch(value.strip()):
        raise ValueError('请先搜索昵称并选择一个微信视频号账号。')
    return value.strip()


def _creator(item):
    if not isinstance(item, dict):
        return None
    jump = item.get('jumpInfo') or {}
    notice = item.get('noticeParam') or {}
    if not isinstance(jump, dict) or not isinstance(notice, dict):
        return None
    username = next((v for v in (jump.get('userName'), notice.get('finderUsername'))
                     if isinstance(v, str) and FINDER_USERNAME.fullmatch(v)), None)
    nickname = clean_text(jump.get('nickName') or item.get('title'))
    if not username or not nickname:
        return None
    avatar = item.get('thumbUrl')
    return {
        'username': username, 'nickname': nickname[:80],
        'description': clean_text(item.get('desc') or jump.get('signature'))[:220],
        'avatar_url': avatar if isinstance(avatar, str) and avatar.startswith('https://') else None,
    }


def _video(item, username, nickname):
    if not isinstance(item, dict):
        return None
    object_id = str(item.get('id') or '')
    media = item.get('media')
    author_id = item.get('username')
    if (not OBJECT_ID.fullmatch(object_id) or not isinstance(media, dict)
            or not (media.get('full_url') or media.get('url')) or (author_id and author_id != username)):
        return None
    metrics = {key: number(item.get(field)) for key, field in (
        ('likes', 'like_count'), ('comments', 'comment_count'),
        ('favorites', 'fav_count'), ('shares', 'forward_count'),
    )}
    duration = number(media.get('duration'))
    cover = media.get('cover_url') or item.get('cover_img_url')
    share = item.get('share_url')
    return {
        'id': 'wechat-' + object_id, 'platform': WECHAT_CHANNELS,
        'url': share if isinstance(share, str) and share.startswith('https://weixin.qq.com/sph/') else '',
        'title': clean_text(item.get('title') or item.get('description') or item.get('short_title'))[:500] or '视频号作品 ' + object_id,
        'author': clean_text(item.get('nickname') or nickname) or None,
        'author_sec_uid': username, 'published_at': published_at(item.get('create_time')),
        'cover_url': cover if isinstance(cover, str) and cover.startswith('https://') else None,
        'duration_ms': duration * 1000 if duration is not None else None,
        'metrics': metrics, 'heat': heat_score(metrics),
    }


class WeChatChannels(TikHubClient):
    @staticmethod
    def _profile_page(payload):
        """Keep pagination fields when TikHub nests the video list separately."""
        layers = response_layers(payload)
        video_layer = next((layer for _, layer in reversed(layers)
                            if isinstance(layer.get('videos'), list)), None)
        if video_layer is None:
            return nested_data(payload)
        data = dict(video_layer)
        for _, layer in layers:
            for key in ('nickname', 'up_continue', 'last_buffer'):
                if key in layer:
                    data[key] = layer[key]
        return data

    def search_creators(self, nickname, cursor=None):
        if not isinstance(nickname, str) or not 1 <= len(nickname.strip()) <= 100:
            raise ValueError('博主昵称长度须为 1～100 字。')
        nickname = nickname.strip()
        body = {'keyword': nickname, 'business_type': 'account', 'raw': False}
        if cursor is not None:
            if not isinstance(cursor, (str, dict)):
                raise ValueError('视频号搜索游标无效。')
            body['cursor'] = cursor
        data = nested_data(self._call('POST', SEARCH, body=body))
        items = data.get('items')
        if not isinstance(items, list):
            raise TikHubError('TikHub 未返回视频号账号搜索结果。')
        creators = {}
        for item in items:
            creator = _creator(item)
            if creator:
                creators.setdefault(creator['username'], creator)
        next_cursor = data.get('cursor')
        return {
            'items': sorted(creators.values(), key=lambda row: row['nickname'].casefold() != nickname.casefold()),
            'cursor': next_cursor if _has_more(data.get('continue_flag')) and next_cursor and next_cursor != cursor else None,
        }

    def profile(self, username, *, candidates=50, days=7, sort='newest', min_likes=0, progress=None):
        username = require_username(username)
        cursor, pages, videos, seen_cursors, has_more = None, 0, {}, set(), None
        stop = 'page_limit'
        page_error = None
        while pages < 20 and len(videos) < candidates:
            if progress:
                progress(f'TikHub 视频号作品：第 {pages + 1} 页 / 已获得 {len(videos)} 条')
            body = {'username': username, 'raw': False}
            if cursor:
                body['last_buffer'] = cursor
            try:
                data = self._profile_page(self._call('POST', CHANNELS + 'fetch_user_videos', body=body))
            except TikHubError as error:
                if pages and str(error).startswith('TikHub 网络请求失败：'):
                    stop = 'page_request_failed'
                    page_error = str(error)
                    break
                raise
            rows = data.get('videos')
            if not isinstance(rows, list):
                raise TikHubError('TikHub 未返回视频号作品列表。')
            pages += 1
            if not rows:
                stop = 'empty_page'
                break
            for item in rows:
                video = _video(item, username, data.get('nickname'))
                if video:
                    videos.setdefault(video['id'], video)
                    if len(videos) >= candidates:
                        break
            if len(videos) >= candidates:
                stop = 'candidate_limit'
                break
            has_more = _has_more(data.get('up_continue'))
            next_cursor = data.get('last_buffer')
            cursor_valid = isinstance(next_cursor, str) and bool(next_cursor) and next_cursor not in seen_cursors
            if has_more is False and not cursor_valid:
                stop = 'pagination_exhausted'
                break
            if not cursor_valid:
                stop = 'invalid_cursor'
                break
            # TikHub sometimes returns up_continue=0 together with a fresh buffer.
            # Probe that buffer once and continue while it yields new pages.
            seen_cursors.add(next_cursor)
            cursor = next_cursor
        all_rows = list(videos.values())
        ranked, report = select_candidates(all_rows, days=days, sort=sort, min_likes=min_likes)
        return ranked, all_rows, dict(report, pages=pages, stop_reason=stop,
            received=len(all_rows), requested=candidates, last_has_more=has_more if pages else None,
            last_buffer_present=bool(data.get('last_buffer')) if pages else False,
            pagination_error=page_error,
            collection_complete=stop in ('pagination_exhausted', 'empty_page'))

    def video_media(self, video_id):
        object_id = video_id.removeprefix('wechat-')
        if not OBJECT_ID.fullmatch(object_id):
            raise ValueError('微信视频号作品 ID 无效。')
        data = nested_data(self._call('POST', CHANNELS + 'fetch_video_detail',
                                     body={'object_id': object_id, 'raw': False}))
        media = data.get('media')
        if not isinstance(media, dict) or str(data.get('id') or '') != object_id:
            raise TikHubError('TikHub 未返回对应的视频号媒体。')
        url = media.get('full_url')
        if not url and isinstance(media.get('url'), str):
            url = media['url'] + (media.get('url_token') or '')
        if not isinstance(url, str) or not url:
            raise TikHubError('TikHub 未返回视频号的下载地址。')
        parsed = urlsplit(url)
        if parsed.scheme == 'http':
            url = parsed._replace(scheme='https').geturl()
        decode_key = media.get('decode_key')
        if decode_key is None or decode_key == '':
            decode_key = media.get('decodeKey')
        if isinstance(decode_key, str):
            decode_key = decode_key.strip()
        return url, decode_key
