#!/usr/bin/env python3
"""Collect public video metadata and optionally download media.

Install: python -m pip install -U playwright yt-dlp imageio-ffmpeg
Browser: uses installed Microsoft Edge by default, or run
         python -m playwright install chromium and pass --browser chromium.
"""

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen


SEARCH_URL = {
    'douyin': 'https://www.douyin.com/search/{}?type=user',
    'xiaohongshu': 'https://www.xiaohongshu.com/search_result?keyword={}&type=51',
}
INSPECT_PAGE = '''() => {
    const meta = {};
    for (const element of document.querySelectorAll('meta[property], meta[name]')) {
        const key = element.getAttribute('property') || element.name;
        if (key && element.content) meta[key] = element.content;
    }
    const visible = element => element.getClientRects().length > 0;
    return {
        title: document.title,
        meta,
        heading: [...document.querySelectorAll('h1')].find(visible)?.innerText,
        text: document.body?.innerText.slice(0, 16000) || '',
        links: [...document.querySelectorAll('a[href]')].filter(visible).map(a => ({
            url: a.href, label: (a.innerText || a.getAttribute('aria-label') || '').trim()
        })),
        videos: [...document.querySelectorAll('video')].filter(visible).map(v => ({
            duration: Number.isFinite(v.duration) ? v.duration : null,
            url: v.currentSrc || v.src || v.querySelector('source')?.src || '',
            poster: v.poster,
        })),
    };
}'''


def http_url(value):
    if not value:
        return False
    parsed = urlsplit(value)
    return parsed.scheme in ('https', 'http') and bool(parsed.hostname)


def platform_of(url):
    host = urlsplit(url).hostname or ''
    for suffix, platform in (
        ('douyin.com', 'douyin'), ('xiaohongshu.com', 'xiaohongshu'),
        ('xhslink.com', 'xiaohongshu'), ('weixin.qq.com', 'wechat'),
    ):
        if host == suffix or host.endswith('.' + suffix):
            return platform
    return 'other'


def xhs_mp4(url):
    parsed = urlsplit(url or '')
    return (parsed.scheme == 'https' and (parsed.hostname or '').endswith('.xhscdn.com')
            and parsed.path.lower().endswith('.mp4'))


def profile_key(url):
    path = urlsplit(url).path.rstrip('/')
    platform = platform_of(url)
    if (platform == 'douyin' and re.fullmatch(r'/user/[^/]+', path)
            or platform == 'xiaohongshu' and re.fullmatch(r'/user/profile/[^/]+', path)):
        return platform, path
    return None


def video_key(url):
    parsed = urlsplit(url)
    platform = platform_of(url)
    if platform == 'douyin':
        match = re.fullmatch(r'/(?:video|note|share/video)/(\d+)/?', parsed.path)
        ids = parse_qs(parsed.query).get('modal_id', [])
        if match:
            return platform, match[1]
        if ids and ids[0].isdigit():
            return platform, ids[0]
    if platform == 'xiaohongshu':
        match = re.fullmatch(r'/(?:explore|discovery/item|user/profile/[^/]+)/([\da-f]{24})/?', parsed.path)
        if match:
            return platform, match[1]
    return None


def page_metadata(snapshot, url):
    meta = snapshot['meta']
    player = next(iter(snapshot['videos']), {})
    data = {
        'url': url, 'platform': platform_of(url),
        'title': snapshot.get('heading') or meta.get('og:title') or snapshot['title'],
        'description': meta.get('og:description') or meta.get('description'),
        'author': meta.get('author'),
        'cover_url': player.get('poster') or meta.get('og:image'),
        'duration_seconds': player.get('duration'),
        'web_player_present': bool(player),
    }
    media = player.get('url')
    if http_url(media):
        data['browser_media_url'] = media
    if data['platform'] == 'douyin':
        published = re.search(r' - (.+?)于(\d{8})发布在抖音', data['description'] or '')
        if published:
            data.update(author=published[1], upload_date=published[2])
    if player.get('duration') and all(len(snapshot.get('tracks', {}).get(kind, {})) == 1
                                      for kind in ('video', 'audio')):
        data['_browser_tracks'] = snapshot['tracks']
    if player.get('duration') and len(snapshot.get('xhs_media', {})) == 1:
        data['_xhs_media'] = snapshot['xhs_media']
    if data['platform'] == 'wechat':
        lines = [line.strip() for line in snapshot['text'].splitlines() if line.strip()]
        data['wechat_app_hint'] = any('扫码前往微信' in line for line in lines)
        data['preview_text'] = snapshot['text']
        for index, line in enumerate(lines):
            if 0 < index < len(lines) - 1 and re.fullmatch(r'\d{4}年\d{1,2}月\d{1,2}日', line):
                data.update(title=lines[index - 1], author=lines[index + 1], date=line)
                if index >= 3 and '·' in lines[index - 2]:
                    data['location'] = lines[index - 2]
                break
    return {key: value for key, value in data.items() if value is not None and value != ''}


def visit(page, url):
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    tracks = {'video': {}, 'audio': {}}
    xhs_media = {}
    feeds = []

    def record_media(response):
        parsed = urlsplit(response.url)
        host = parsed.hostname or ''
        if not 200 <= response.status < 300:
            return
        if ((host == 'www.douyin.com' and parsed.path == '/aweme/v1/web/aweme/post/')
                or (host == 'edith.xiaohongshu.com' and parsed.path == '/api/sns/web/v1/user_posted')):
            feeds.append(response)
        match = re.search(r'/media-(video|audio)-', parsed.path) if host.endswith('.douyinvod.com') else None
        if match or xhs_mp4(response.url):
            request_headers = response.request.headers
            headers = {key: request_headers[key] for key in ('referer', 'user-agent') if key in request_headers}
            if match:
                tracks[match[1]][response.url] = headers
            else:
                xhs_media[response.url] = headers

    page.on('response', record_media)
    try:
        page.goto(url, wait_until='domcontentloaded', timeout=35000)
        try:
            page.wait_for_load_state('networkidle', timeout=4000)
        except PlaywrightTimeout:
            pass
        snapshot = page.evaluate(INSPECT_PAGE)
        if profile_key(page.url):
            snapshot['profile_posts'] = profile_posts(page.url, feeds)
        if video_key(page.url) and platform_of(page.url) == 'douyin' and snapshot['videos']:
            snapshot['tracks'] = tracks
        if video_key(page.url) and platform_of(page.url) == 'xiaohongshu' and snapshot['videos']:
            snapshot['xhs_media'] = xhs_media
        return snapshot
    finally:
        page.remove_listener('response', record_media)


def profile_posts(url, feeds):
    from playwright.sync_api import Error as PlaywrightError

    platform, path = profile_key(url)
    profile_id = path.rsplit('/', 1)[-1]
    query_key = 'sec_user_id' if platform == 'douyin' else 'user_id'
    posts = {}
    for response in feeds:
        parsed = urlsplit(response.url)
        if parse_qs(parsed.query).get(query_key) != [profile_id]:
            continue
        try:
            payload = response.json()
        except (ValueError, PlaywrightError):
            continue
        if not isinstance(payload, dict):
            continue
        if platform == 'douyin':
            entries = payload.get('aweme_list') or []
            for entry in entries:
                author = entry.get('author') or {}
                post_id = entry.get('aweme_id')
                if not isinstance(post_id, str) or not post_id.isdigit() or author.get('sec_uid') != profile_id:
                    continue
                kind = 'note' if entry.get('images') else 'video'
                statistics = entry.get('statistics') or {}
                posts[post_id] = dict(id=post_id, title=entry.get('desc') or post_id,
                                      url=f'https://www.douyin.com/{kind}/{post_id}',
                                      author=author.get('nickname'), timestamp=entry.get('create_time'),
                                      pinned=bool(entry.get('is_top')), kind=kind,
                                      metrics={
                                          'likes': statistics.get('digg_count'),
                                          'comments': statistics.get('comment_count'),
                                          'favorites': statistics.get('collect_count'),
                                          'shares': statistics.get('share_count'),
                                      })
        else:
            for entry in (payload.get('data') or {}).get('notes', []):
                post_id, token = entry.get('note_id'), entry.get('xsec_token')
                if not isinstance(post_id, str) or not re.fullmatch(r'[0-9a-f]{24}', post_id) or not token:
                    continue
                author = entry.get('user') or {}
                if author.get('user_id') and author['user_id'] != profile_id:
                    continue
                query = urlencode({'xsec_token': token, 'xsec_source': 'pc_user'})
                posts[post_id] = dict(id=post_id, title=entry.get('display_title') or post_id,
                                      url=f'https://www.xiaohongshu.com/explore/{post_id}?{query}',
                                      author=author.get('nick_name') or author.get('nickname'),
                                      timestamp=entry.get('time') or entry.get('create_time'),
                                      pinned=bool(entry.get('sticky')), kind=entry.get('type'))
    return list(posts.values())


def rank_profile_posts(posts):
    for post in posts:
        raw = post.pop('timestamp', None)
        if not isinstance(raw, (int, float)) or not 0 < raw < 10**14:
            continue
        seconds = raw / 1000 if raw >= 10**12 else raw
        if 0 < seconds < 4102444800:
            published = datetime.fromtimestamp(seconds, timezone(timedelta(hours=8)))
            post['published_at'] = published.isoformat(timespec='seconds')
    if posts and all('published_at' in post for post in posts):
        return sorted(posts, key=lambda post: post['published_at'], reverse=True), 'published_at'
    return sorted(posts, key=lambda post: post['pinned']), 'profile_order_without_pin_priority'


def distinct_links(snapshot, key_of, platform):
    links = {}
    for item in snapshot['links']:
        key = key_of(item['url'])
        if key and key[0] == platform:
            existing = links.get(key)
            if existing is None or (not existing['label'] and item['label']):
                links[key] = item
    return list(links.values())


def normalized_name(name):
    return ''.join(name.casefold().split())


def collect_pages(page, args, report):
    url = args.input
    if args.author:
        url = SEARCH_URL[args.platform].format(quote(args.input, safe=''))
        report['search_url'] = url
        snapshot = visit(page, url)
        profiles = distinct_links(snapshot, profile_key, args.platform)
        matches = [item for item in profiles if any(
            normalized_name(line) == normalized_name(args.input)
            for line in item['label'].splitlines())]
        if len(matches) != 1:
            report['author_candidates'] = (matches or profiles)[:args.limit]
            report['notes'].append('未找到唯一的同名主页，请用作者主页或作品链接重试。')
            return []
        url = matches[0]['url']

    key = video_key(url)
    if profile_key(url) and platform_of(url) == 'douyin':
        url = urlunsplit(urlsplit(url)._replace(query='', fragment=''))
    elif key and key[0] == 'douyin' and not urlsplit(url).path.startswith('/note/'):
        url = f'https://www.douyin.com/video/{key[1]}'
    snapshot = visit(page, url)
    resolved_url = page.url
    if not profile_key(resolved_url):
        if platform_of(resolved_url) == 'xiaohongshu' and '/website-login/error' in urlsplit(resolved_url).path:
            if profile_key(url):
                report.update(profile_url=url, profile_status='access_restricted')
                report['notes'].append('小红书返回安全限制页，未取得作者作品列表。')
                return []
            return [{'url': url, 'platform': 'xiaohongshu', 'page_error': snapshot['title'],
                     'access_restricted': True}]
        return [page_metadata(snapshot, resolved_url)]

    report['profile_url'] = resolved_url
    posts, order = rank_profile_posts(snapshot.get('profile_posts', []))
    if not posts:
        report['profile_status'] = 'no_posts_available'
        report['notes'].append('主页未返回可读取的作品列表。如网页要求登录，可用 --session-dir 建立自己的会话后重试。')
        return []
    report.update(profile_status='ok', profile_order=order, profile_posts_seen=len(posts))
    if args.video_only:
        posts = [post for post in posts if post['kind'] == 'video']
        if not posts:
            report['profile_status'] = 'no_videos_available'
            report['notes'].append('本次加载的主页作品中没有标记为视频的条目。')
            return []
    items = posts[:args.limit]
    for item in items:
        item['platform'] = platform_of(resolved_url)
        if not args.download:
            item['download_status'] = 'not_requested'
            continue
        try:
            snapshot = visit(page, item['url'])
            if video_key(page.url) == video_key(item['url']):
                details = page_metadata(snapshot, page.url)
                details.pop('url', None)
                item.update(details)
        except Exception as exc:
            item['page_error'] = str(exc).splitlines()[0]
    return items


def run_ytdlp(url, *options):
    command = [sys.executable, '-m', 'yt_dlp', '--ignore-config', '--no-playlist',
               '--socket-timeout', '12', '--retries', '1', *options, '--', url]
    return subprocess.run(command, capture_output=True, text=True, encoding='utf-8',
                          errors='replace', env={**os.environ, 'PYTHONUTF8': '1'},
                          timeout=900 if '--no-simulate' in options else 70, check=False)


def save_track(track, path):
    url, headers = next(iter(track.items()))
    offset = 0
    total = None
    with path.open('wb') as output:
        while total is None or offset < total:
            request = Request(url, headers={**headers, 'Range': f'bytes={offset}-'})
            with urlopen(request, timeout=35) as response:
                content_range = response.headers.get('Content-Range', '')
                if response.status == 206:
                    match = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)', content_range)
                    if not match:
                        raise ValueError('媒体服务器返回了无效的字节范围。')
                    start, end, size = map(int, match.groups())
                    if start != offset or not start <= end < size or total not in (None, size):
                        raise ValueError('媒体服务器返回了不连续的字节范围。')
                    total = size
                    expected = end + 1
                elif response.status == 200 and offset == 0:
                    expected = int(response.headers.get('Content-Length', '0')) or None
                else:
                    raise ValueError('媒体服务器未返回所需的字节范围。')
                shutil.copyfileobj(response, output, length=1024 * 1024)
            offset = output.tell()
            if not offset or (expected is not None and offset != expected):
                raise ValueError('媒体数据不完整。')
            if response.status == 200:
                return


def download_browser_tracks(item, args, tracks):
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        from imageio_ffmpeg import get_ffmpeg_exe

        ffmpeg = get_ffmpeg_exe()
    key = video_key(item['url'])
    destination = args.output / f'{key[0]}-{key[1]}.mp4'
    with tempfile.TemporaryDirectory(prefix='tracks-', dir=args.output) as folder:
        video, audio, merged = (Path(folder) / name for name in ('video.mp4', 'audio.m4a', 'merged.mp4'))
        save_track(tracks['video'], video)
        save_track(tracks['audio'], audio)
        command = [ffmpeg, '-nostdin', '-v', 'error', '-xerror', '-i', str(video), '-i', str(audio),
                   '-map', '0:v:0', '-map', '1:a:0', '-c', 'copy', '-movflags', '+faststart', str(merged)]
        result = subprocess.run(command, capture_output=True, text=True, errors='replace', timeout=180)
        if result.returncode or not merged.is_file():
            raise ValueError(result.stderr.strip() or '音视频合并失败。')
        merged.replace(destination)
    item.update(download_status='downloaded', download_method='browser_tracks', files=[str(destination)])


def enrich(item, args):
    tracks = item.pop('_browser_tracks', None)
    xhs_media = item.pop('_xhs_media', None)
    override = getattr(args, 'media_url', None)
    if override:
        xhs_media = {override: {'Referer': 'https://www.xiaohongshu.com/', 'User-Agent': 'Mozilla/5.0'}}
    errors = []
    if args.download and xhs_media:
        try:
            key = video_key(item['url'])
            destination = args.output / f'xiaohongshu-{key[1]}.mp4'
            with tempfile.TemporaryDirectory(prefix='xhs-', dir=args.output) as folder:
                temporary = Path(folder) / 'media.mp4'
                save_track(xhs_media, temporary)
                with temporary.open('rb') as source:
                    if source.read(8)[4:] != b'ftyp':
                        raise ValueError('媒体响应不是 MP4。')
                temporary.replace(destination)
            item.update(download_status='downloaded', download_method='xiaohongshu_cdn', files=[str(destination)])
            return
        except (OSError, ValueError) as exc:
            errors.append(f'小红书 MP4 下载失败：{exc}')
    if item.get('access_restricted'):
        item['download_status'] = 'access_restricted' if args.download else 'not_requested'
        if errors:
            item['extractor_messages'] = errors
        return
    if item.get('wechat_app_hint') and not item.get('web_player_present'):
        item['download_status'] = 'wechat_app_required' if args.download else 'not_requested'
        return
    if args.download and tracks:
        try:
            download_browser_tracks(item, args, tracks)
            return
        except (ImportError, OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            errors.append(f'网页音视频轨道下载失败：{exc}')
    if importlib.util.find_spec('yt_dlp') is None:
        item['download_status'] = 'yt_dlp_missing' if args.download else 'not_requested'
        if errors:
            item['extractor_messages'] = errors
        return
    candidates = [(item['url'], ())]
    if item.get('browser_media_url') and item['browser_media_url'] != item['url']:
        candidates.append((item['browser_media_url'], ('--referer', item['url'])))
    for url, headers in candidates:
        try:
            result = run_ytdlp(url, '--dump-single-json', *headers)
            if result.returncode:
                errors.append(result.stderr.strip())
                continue
            info = json.loads(result.stdout)
            if info.get('_type') in ('playlist', 'multi_video'):
                errors.append('下载器返回了合集，请传入单条作品链接。')
                continue
            if url == item['url']:
                for field in ('title', 'description', 'uploader', 'upload_date', 'duration',
                              'view_count', 'like_count', 'comment_count', 'thumbnail', 'id'):
                    if info.get(field) is not None:
                        target = {'uploader': 'author', 'duration': 'duration_seconds',
                                  'thumbnail': 'cover_url'}.get(field, field)
                        item[target] = info[field]
            if not args.download:
                item['download_status'] = 'not_requested'
                return
            key = video_key(item['url'])
            filename = '%(extractor)s-%(id).80s.%(ext)s'
            if url != item['url'] and key:
                filename = f'{key[0]}-{key[1]}.%(ext)s'
            result = run_ytdlp(url, '--no-simulate', '--no-overwrites', '--windows-filenames',
                               '-P', str(args.output), '-o', filename,
                               '--print', 'after_move:filepath', *headers)
            if result.returncode == 0:
                paths = [str(Path(line).resolve()) for line in result.stdout.splitlines()
                         if line.strip() and Path(line).is_file()]
                if paths:
                    item.update(download_status='downloaded', files=paths)
                    return
            errors.append(result.stderr.strip() or '下载器未返回可验证的文件路径。')
        except (subprocess.TimeoutExpired, ValueError, OSError) as exc:
            errors.append(str(exc))
    item['download_status'] = 'failed' if args.download else 'not_requested'
    item['extractor_messages'] = [error[-1200:] for error in errors if error]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('input', help='视频分享链接、作者主页链接，或与 --author 一起使用的作者昵称')
    parser.add_argument('--author', action='store_true', help='按昵称查找唯一匹配的作者主页')
    parser.add_argument('--platform', choices=SEARCH_URL, help='按昵称搜索时的平台')
    parser.add_argument('--limit', type=int, default=5, help='从主页已加载的作品中返回最新几条，默认 5')
    parser.add_argument('--video-only', action='store_true', help='处理作者主页时只选视频作品')
    parser.add_argument('--download', action='store_true', help='下载可获取的媒体')
    parser.add_argument('--media-url', help='小红书单条笔记播放器已加载的 MP4 地址，须与 --download 一起使用')
    parser.add_argument('--open', action='store_true', help='在默认浏览器打开作品页或搜索页')
    parser.add_argument('--browser', choices=('msedge', 'chrome', 'chromium'), default='msedge')
    parser.add_argument('--session-dir', type=Path, help='使用单独的可见浏览器会话目录，可手动登录后复用')
    parser.add_argument('--output', type=Path, default=Path('video_results'), help='结果目录')
    args = parser.parse_args()
    if args.limit < 1:
        parser.error('--limit 必须大于 0')
    if args.author and not args.platform:
        parser.error('--author 需要 --platform douyin 或 --platform xiaohongshu')
    if not args.author and not http_url(args.input):
        parser.error('请输入 http(s) 链接，或使用 --author 按昵称搜索')
    if args.media_url and (args.author or not args.download or not xhs_mp4(args.media_url)
                           or not video_key(args.input) or platform_of(args.input) != 'xiaohongshu'):
        parser.error('--media-url 需要小红书笔记链接、--download 和小红书 CDN 的 HTTPS MP4 地址')

    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=True)
    report = {'input': args.input, 'notes': [], 'videos': []}
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            launch_options = {} if args.browser == 'chromium' else {'channel': args.browser}
            if args.session_dir:
                with playwright.chromium.launch_persistent_context(
                    str(args.session_dir.resolve()), headless=False, locale='zh-CN', **launch_options
                ) as context:
                    page = context.pages[0] if context.pages else context.new_page()
                    report['videos'] = collect_pages(page, args, report)
                    if not report['videos'] and sys.stdin.isatty():
                        input('如浏览器提示登录，请在浏览器中完成登录，再回到这里按回车重试。')
                        report['notes'].clear()
                        report['videos'] = collect_pages(page, args, report)
            else:
                with playwright.chromium.launch(**launch_options) as browser:
                    page = browser.new_page(locale='zh-CN')
                    report['videos'] = collect_pages(page, args, report)
    except Exception as exc:
        report['notes'].append(f'浏览器读取失败：{str(exc).splitlines()[0]}')
        if not args.author and not profile_key(args.input):
            report['videos'] = [{'url': args.input, 'platform': platform_of(args.input)}]

    for item in report['videos']:
        if item.get('download_status') != 'not_requested':
            enrich(item, args)
    result_path = args.output / 'result.json'
    result_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'结果：{result_path}')
    for item in report['videos']:
        print(f"{item.get('title', item['url'])} | {item['download_status']}")
    for note in report['notes']:
        print(note, file=sys.stderr)
    if args.open:
        url = next((item['url'] for item in report['videos']), None)
        url = url or report.get('profile_url') or report.get('search_url') or args.input
        if http_url(url):
            webbrowser.open(url)
    if not any(item.get('title') or item.get('files') for item in report['videos']):
        return 1
    if args.download and any(
        item['download_status'] != 'downloaded' for item in report['videos']
    ):
        return 1
    return 0


if __name__ == '__main__':
    # v0.4.7 DISABLED: legacy Playwright/keyword collector. Server imports
    # only URL utilities from this file. Keep legacy implementation for review.
    print('旧采集脚本已停用；请从工作台输入抖音博主主页链接。', file=sys.stderr)
    raise SystemExit(2)
