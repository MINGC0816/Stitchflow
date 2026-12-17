"""Streaming download of permitted platform media URLs.

Avoid sending the TikHub API key to a video CDN. URLs are ephemeral and must
be sourced from TikHub, not directly from untrusted user input.
"""
import ipaddress
import os
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from app.collection.tikhub_client import read_config
from app.collection.wechat_channels import CDN_HOSTS, WECHAT_CHANNELS
from app.collection.xiaohongshu import CDN_SUFFIXES as XHS_CDN_SUFFIXES, REFERER as XHS_REFERER, XIAOHONGSHU
from app.collection.wechat_video import decrypt_mp4

ALLOWED_SUFFIXES = (
    'douyinvod.com', 'douyincdn.com', 'douyin.com', 'snssdk.com',
    'bytecdn.cn', 'byteimg.com', 'ibytedtos.com', 'zjcdn.com',
    'bytedance.com', 'tiktokcdn.com', 'tiktokv.com',
)
# Platform-fixed CDN allowlists. Xiaohongshu media never leaves these hosts.
PLATFORM_SUFFIXES = {
    WECHAT_CHANNELS: CDN_HOSTS,
    XIAOHONGSHU: XHS_CDN_SUFFIXES,
}
PLATFORM_REFERERS = {
    WECHAT_CHANNELS: 'https://channels.weixin.qq.com/',
    XIAOHONGSHU: XHS_REFERER,
}
MAX_BYTES = 300 * 1024 * 1024


class DownloadError(RuntimeError):
    pass


def safe_url(url, platform='douyin'):
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or '').lower().rstrip('.')
        if parsed.scheme != 'https' or not host or parsed.username or parsed.password:
            return False
        try:
            ipaddress.ip_address(host)
            return False
        except ValueError:
            pass
        suffixes = PLATFORM_SUFFIXES.get(platform, ALLOWED_SUFFIXES) + tuple(
            part.strip().lower() for part in read_config('FASHION_CDN_HOSTS').split(',')
            if part.strip() and '.' in part.strip() and not part.strip().startswith('.'))
        return any(host == suffix or host.endswith('.' + suffix) for suffix in suffixes)
    except (TypeError, ValueError):
        return False


class SafeRedirect(HTTPRedirectHandler):
    def __init__(self, platform='douyin'):
        self.platform = platform

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not safe_url(newurl, self.platform):
            raise DownloadError('媒体链接跳转到了未允许的 CDN 域名，已拒绝访问。')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(urls, target: Path, *, max_bytes=MAX_BYTES, opener=None, platform='douyin', decode_key=None):
    """Try authorized CDN URLs; atomically persist only validated MP4 files."""
    if not urls:
        raise DownloadError('接口未返回可使用的媒体播放地址。')
    target.parent.mkdir(parents=True, exist_ok=True)
    opener = opener or build_opener(SafeRedirect(platform)).open
    referer = PLATFORM_REFERERS.get(platform, 'https://www.douyin.com/')
    errors = []
    for url in urls:
        if not safe_url(url, platform):
            errors.append('播放地址的域名不在允许名单内')
            continue
        tmp = target.with_suffix('.part')
        try:
            request = Request(url, headers={
                'User-Agent': 'Mozilla/5.0 FashionWorkbench/0.4',
                'Referer': referer, 'Accept': 'video/*,*/*',
            })
            with opener(request, timeout=75) as response, tmp.open('wb') as file:
                content_type = response.headers.get('Content-Type', '').lower()
                if 'text/html' in content_type or 'application/json' in content_type:
                    raise DownloadError('CDN 返回网页或错误 JSON，不是视频文件。')
                total = 0
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise DownloadError(f'视频超过文件大小上限（{max_bytes // 1024 // 1024}MB）。')
                    file.write(chunk)
            if total < 256:
                raise DownloadError('下载内容不是可识别的 MP4 文件。')
            if platform == WECHAT_CHANNELS:
                try:
                    decrypt_mp4(tmp, decode_key)
                except ValueError as exc:
                    raise DownloadError(str(exc)) from None
            with tmp.open('rb') as file:
                if file.read(8)[4:8] != b'ftyp':
                    raise DownloadError('下载内容不是可识别的 MP4 文件。')
            tmp.replace(target)
            return target
        except (HTTPError, URLError, DownloadError, OSError, TimeoutError) as exc:
            # HTTP status and our own safe diagnostic are useful in a real test;
            # never include the signed URL, query string, or request headers.
            if isinstance(exc, HTTPError):
                errors.append(f'CDN HTTP {exc.code}')
            elif isinstance(exc, DownloadError):
                errors.append(str(exc)[:100])
            else:
                errors.append(type(exc).__name__)
            tmp.unlink(missing_ok=True)
    raise DownloadError('所有候选播放地址均下载失败：' + ', '.join(errors[:5]))
