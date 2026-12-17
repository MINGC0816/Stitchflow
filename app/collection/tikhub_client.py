"""TikHub adapter for Douyin keyword/profile/video discovery.

Only the server uses the API token. Responses are normalized for callers;
optional local diagnostics can archive the exact unredacted HTTP response body.
The endpoint details were checked against docs.tikhub.io on 2026-11-14.
"""
from __future__ import annotations
import threading
from app.paths import PROJECT_ROOT

import json
import os
import re
import shutil
import ssl
import subprocess
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from app.shared.raw_response_capture import save_raw_response

from app.collection.douyin_search import ALLOWED_SORT, MAX_CANDIDATES, TZ_CN, heat_score, normalize_aweme, number, published_at, select_candidates

BASE_URL = 'https://api.tikhub.io'
SEARCH_ENDPOINT = '/api/v1/douyin/search/fetch_video_search_v2'
PROFILE_ENDPOINT = '/api/v1/douyin/app/v3/fetch_user_post_videos'
DETAIL_ENDPOINT = '/api/v1/douyin/app/v3/fetch_one_video_v2'
HIGH_QUALITY_ENDPOINT = '/api/v1/douyin/app/v3/fetch_video_high_quality_play_url'
# Older V0.3 UI uses 182 for "半年"; the TikHub API expects 180.
ALLOWED_DAYS = {0, 1, 7, 180, 182}
PUBLISH_FILTERS = {0: '0', 1: '1', 7: '7', 180: '180', 182: '180'}
ID_PATTERN = re.compile(r'\d{15,22}')


class TikHubError(RuntimeError):
    """Safe, user-facing error (never includes request headers / API key)."""


def read_config(name: str, root: Path | None = None) -> str:
    """Get one setting from process env or a local .env without global changes."""
    key = os.environ.get(name, '').strip()
    if key:
        return key
    name_requested = name
    envfile = (root or PROJECT_ROOT) / '.env'
    if envfile.is_file():
        for line in envfile.read_text(encoding='utf-8-sig').splitlines():
            if not line or line.lstrip().startswith('#') or '=' not in line:
                continue
            name, value = line.split('=', 1)
            if name.strip() == name_requested:
                return value.strip().strip('"\'')
    return ''


def read_key(root: Path | None = None) -> str:
    value = read_config('TIKHUB_API_KEY', root)
    return '' if value in ('replace_with_your_api_key', 'your_api_key', '<token>') else value


def response_layers(payload: dict) -> list[tuple[str, dict]]:
    """Return only the response's nested data wrappers, without traversing videos.

    A TikHub proxy may put pagination metadata in an outer data wrapper and
    business_data in an inner data wrapper.  Keep the layers for safe lookup.
    """
    result = [('', payload)]
    node = payload
    for depth in range(4):
        child = node.get('data')
        if not isinstance(child, dict):
            break
        result.append(('.'.join(['data'] * (depth + 1)), child))
        node = child
    return result


def nested_data(payload: dict) -> dict:
    """Choose the deepest wrapper holding the actual content, not pagination."""
    layers = response_layers(payload)
    content_keys = ('business_data', 'aweme_list', 'aweme_detail', 'aweme_info',
                    'item_list', 'items')
    for _, value in reversed(layers):
        if any(key in value for key in content_keys):
            return value
    value = layers[-1][1].get('data')
    if isinstance(value, list):
        return {'items': value}
    return layers[-1][1]


def _has_more(value: Any) -> bool | None:
    """Platform sometimes returns 0/1, '0'/'1', or booleans."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ('0', 'false'):
            return False
        if lowered in ('1', 'true'):
            return True
    return None


def pagination_metadata(payload: dict) -> tuple[dict, dict]:
    """Locate V2 pagination in all API response wrappers, including business_config.

    TikHub V2 may return ``data.business_config.has_more`` alongside
    ``data.business_config.next_page.{cursor,search_id}``, while backtrace is
    directly on ``business_config``.  The older shape puts fields on ``data``
    itself or in ``pagination`` / ``page_info`` blocks.

    Return the values for internal request chaining and only *field paths* for
    diagnostics. Never copy opaque search_id/backtrace into normal reports.
    """
    aliases = {
        'cursor': ('cursor', 'next_cursor'),
        'has_more': ('has_more',),
        'search_id': ('search_id',),
        'backtrace': ('backtrace',),
    }
    values, paths = {}, {}

    for field, names in aliases.items():
        # Deeper `data` wrappers win over outer wrappers. Within a wrapper,
        # the explicit V2 business_config is the authoritative pagination
        # envelope. In particular, has_more=0 must NOT be overridden by the
        # mere existence of a next_page.cursor.
        for path, layer in reversed(response_layers(payload)):
            prefix = path or 'root'
            config = layer.get('business_config')
            config = config if isinstance(config, dict) else None
            config_next = config.get('next_page') if config else None
            config_next = config_next if isinstance(config_next, dict) else None

            sources = []
            if field in ('cursor', 'search_id') and config_next is not None:
                sources.append((prefix + '.business_config.next_page', config_next))
            if config is not None:
                sources.append((prefix + '.business_config', config))
            if field in ('has_more', 'backtrace') and config_next is not None:
                sources.append((prefix + '.business_config.next_page', config_next))
            for key in ('pagination', 'page_info', 'next_page'):
                block = layer.get(key)
                if isinstance(block, dict):
                    sources.append((prefix + '.' + key, block))
            sources.append((prefix, layer))

            for source_path, source in sources:
                matched = False
                for name in names:
                    if name in source and source[name] is not None:
                        values[field] = source[name]
                        paths[field] = source_path + '.' + name
                        matched = True
                        break
                if matched:
                    break
            if field in values:
                break

    values['has_more'] = _has_more(values.get('has_more'))
    return values, paths

def response_structure(payload: dict) -> list[dict]:
    """Safe diagnostic: names and types of wrapper keys, never their values.

    Inspect only the response/data envelopes and optional pagination blocks;
    do not descend into individual videos, signed media links or account data.
    """
    def shape(obj: dict) -> dict[str, str]:
        # Only ordinary API field identifiers; never persist arbitrary text as keys.
        return {
            key: ('null' if value is None else type(value).__name__)
            for key, value in sorted(obj.items())
            if isinstance(key, str) and re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]{0,63}', key)
        }

    result = []
    for path, layer in response_layers(payload):
        name = path or 'root'
        result.append({'path': name, 'fields': shape(layer)})
        for field in ('business_config', 'pagination', 'page_info', 'next_page'):
            block = layer.get(field)
            if isinstance(block, dict):
                result.append({'path': name + '.' + field, 'fields': shape(block)})
                # The known nested metadata object is safe to describe by
                # field names/types only (never include actual session values).
                if field == 'business_config' and isinstance(block.get('next_page'), dict):
                    result.append({'path': name + '.business_config.next_page',
                                   'fields': shape(block['next_page'])})
    return result


def unwrap_aweme(item: Any) -> dict | None:
    if not isinstance(item, dict):
        return None
    result = item
    for _ in range(4):
        if not isinstance(result, dict):
            return None
        if result.get('aweme_id'):
            return result
        next_obj = next((result[key] for key in ('aweme_info', 'aweme_detail', 'data', 'item')
                         if isinstance(result.get(key), dict)), None)
        if next_obj is None:
            break
        result = next_obj
    return result if isinstance(result, dict) and result.get('aweme_id') else None


def parse_results(data: dict, *, mode: str) -> list[dict]:
    if mode == 'keyword':
        values = data.get('business_data', data.get('data', data.get('items', [])))
    else:
        values = data.get('aweme_list', data.get('item_list', data.get('items', [])))
    if not isinstance(values, list):
        raise TikHubError('TikHub 返回的视频列表不是数组，接口格式可能已变化。')
    results = []
    for entry in values:
        aweme = unwrap_aweme(entry)
        if not aweme:
            continue
        row = normalize_aweme(aweme, source='tikhub_' + mode)
        if row is None:
            continue
        author = aweme.get('author') or {}
        video = aweme.get('video') or {}
        row['author_sec_uid'] = author.get('sec_uid') or author.get('sec_user_id')
        row['duration_ms'] = number(video.get('duration'))
        row['cover_url'] = first_url(video.get('cover')) or first_url(video.get('origin_cover'))
        # Signed CDN links may expire: use in this job only, never persist to DB.
        row['play_urls'] = play_urls(aweme)
        results.append(row)
    return results


def first_url(block: Any) -> str | None:
    if isinstance(block, str):
        return block if block.startswith('https://') else None
    if isinstance(block, dict):
        entries = block.get('url_list') or []
        if isinstance(entries, list):
            return next((url for url in entries if isinstance(url, str) and url.startswith('https://')), None)
        url = block.get('url')
        if isinstance(url, str) and url.startswith('https://'):
            return url
    return None


def play_urls(aweme: dict) -> list[str]:
    video = aweme.get('video') or {}
    if not isinstance(video, dict):
        return []
    blocks = []
    # Prefer broad H264 compatibility, then other playback formats.
    for name in ('play_addr_h264', 'play_addr', 'play_addr_265', 'download_addr'):
        blocks.append(video.get(name))
    for rendition in video.get('bit_rate') or []:
        if isinstance(rendition, dict):
            blocks.append(rendition.get('play_addr'))
    found = []
    for block in blocks:
        if isinstance(block, dict):
            for url in block.get('url_list') or []:
                if isinstance(url, str) and url.startswith('https://') and url not in found:
                    found.append(url)
    return found


def profile_id(source: str) -> str | None:
    """Only accept a complete douyin.com/user/sec_user_id URL or sec_user_id."""
    value = source.strip()
    if value.startswith('MS4') and re.fullmatch(r'[A-Za-z0-9_\-]{15,150}', value):
        return value
    parsed = urlsplit(value)
    if parsed.scheme not in ('https', 'http') or parsed.hostname not in ('www.douyin.com', 'douyin.com'):
        return None
    match = re.fullmatch(r'/user/([A-Za-z0-9_-]{15,150})/?', parsed.path)
    return match.group(1) if match else None


def video_id(source: str) -> str | None:
    value = source.strip()
    if ID_PATTERN.fullmatch(value):
        return value
    parsed = urlsplit(value)
    if parsed.scheme not in ('https', 'http') or parsed.hostname not in ('www.douyin.com', 'douyin.com'):
        return None
    match = re.fullmatch(r'/(?:video|note|share/video)/(\d{15,22})/?', parsed.path)
    return match.group(1) if match else None


class TikHubClient:
    def __init__(self, key: str | None = None, *, transport=None,
                 capture_raw: bool | None = None, raw_dir: Path | None = None):
        self.key = key if key is not None else read_key()
        self.transport = transport or urlopen
        if not self.key:
            raise TikHubError('未配置 TIKHUB_API_KEY：请复制 .env.example 为 .env 并填入自己的密钥。')
        self.api_requests = 0
        # Server default: OFF unless TIKHUB_SAVE_RAW_RESPONSES=1 is explicitly set.
        # The diagnostic CLIs enable capture for their own runs by default.
        if capture_raw is None:
            capture_raw = read_config('TIKHUB_SAVE_RAW_RESPONSES') == '1'
        self.capture_raw = bool(capture_raw)
        project_root = PROJECT_ROOT
        folder_setting = read_config('TIKHUB_RAW_RESPONSE_DIR')
        folder = Path(raw_dir) if raw_dir is not None else (
            Path(folder_setting) if folder_setting else project_root / 'data' / 'raw_api'
        )
        # .env paths are resolved against the project directory, not the shell cwd.
        self.raw_dir = folder if folder.is_absolute() else project_root / folder
        self.raw_response_files: list[str] = []
        self.raw_capture_warnings: list[str] = []

    def _archive_response(self, *, method: str, endpoint: str, raw: bytes,
                          status: int | None, complete: bool,
                          content_type: str | None = None) -> None:
        if not self.capture_raw:
            return
        try:
            response_path, _ = save_raw_response(
                self.raw_dir, request_no=self.api_requests, method=method,
                endpoint=endpoint, status=status, raw=raw, complete=complete,
                content_type=content_type)
            self.raw_response_files.append(str(response_path))
        except OSError as exc:
            # A paid response is still processed even if the local disk fails.
            # Do not include paths, response contents, credentials or HTTP URLs.
            self.raw_capture_warnings.append(
                f'第 {self.api_requests} 次请求原始响应保存失败：{type(exc).__name__}')

    @staticmethod
    def _request_with_windows_curl(request):
        """Use Windows Schannel only when OpenSSL reports an unexpected TLS EOF."""
        executable = shutil.which('curl.exe') or shutil.which('curl')
        if not executable:
            raise TikHubError('系统没有可用的兼容网络客户端，无法重试 TikHub TLS 连接。')
        try:
            with tempfile.TemporaryDirectory() as folder:
                header_file = Path(folder) / 'headers.txt'
                header_file.write_text('\n'.join(
                    f'{name}: {value}' for name, value in request.header_items()), encoding='utf-8')
                args = [executable, '--silent', '--show-error', '--ipv4', '--http1.1',
                    '--request', request.get_method(), '--header', '@' + str(header_file),
                    '--connect-timeout', '10', '--max-time', '45',
                    '--write-out', '\n%{http_code}']
                if request.data is not None:
                    body_file = Path(folder) / 'body.json'
                    body_file.write_bytes(request.data)
                    args.extend(['--data-binary', '@' + str(body_file)])
                args.append(request.full_url)
                completed = subprocess.run(args, capture_output=True, timeout=50, check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise TikHubError(f'TikHub 兼容网络请求失败：{type(error).__name__}。') from None
        try:
            raw, status_text = completed.stdout.rsplit(b'\n', 1)
            status = int(status_text)
        except (ValueError, TypeError):
            raise TikHubError('TikHub 兼容网络请求没有返回 HTTP 状态。') from None
        if status == 0:
            detail = completed.stderr.decode('utf-8', 'replace').splitlines()
            reason = detail[0][:160] if detail else '未收到响应'
            raise TikHubError(f'TikHub 兼容网络请求失败：{reason}')
        return raw, status

    # Upstream occasionally answers 400 "Request failed. Please retry." (not
    # billed) or 5xx/timeouts for a perfectly valid call, especially on 小红书
    # app_v2 during upstream instability. Bounded retry with capped backoff
    # materially improves success rate without retrying auth/quota/param errors.
    TRANSIENT_400 = 'HTTP 400'
    TRANSIENT_ERRORS = ('HTTP 502', 'HTTP 503', 'HTTP 504', 'timed out', 'TimeoutError')
    CALL_RETRIES = 5
    RETRY_DELAY = 1.5
    MAX_RETRY_DELAY = 5.0

    def _is_transient_error(self, error: Exception) -> bool:
        message = str(error)
        return self.TRANSIENT_400 in message or any(tok in message for tok in self.TRANSIENT_ERRORS)

    def _call(self, method: str, endpoint: str, *, params=None, body=None) -> dict:
        """Retry only the provider's flaky 400s / 5xx / timeouts; hard errors surface at once."""
        attempt = 0
        while True:
            try:
                return self._call_once(method, endpoint, params=params, body=body)
            except TikHubError as error:
                if attempt >= self.CALL_RETRIES or not self._is_transient_error(error):
                    raise
                attempt += 1
                time.sleep(min(self.RETRY_DELAY * attempt, self.MAX_RETRY_DELAY))

    def _call_once(self, method: str, endpoint: str, *, params=None, body=None) -> dict:
        # V0.4.7: block LIVE keyword discovery at the API boundary as well.
        # Injected mock transports remain available for old OFFLINE fixture tests.
        if endpoint == SEARCH_ENDPOINT and self.transport is urlopen:
            raise TikHubError('关键词采集已停用；请使用抖音博主主页链接。')
        from urllib.parse import urlencode
        url = BASE_URL + endpoint
        if params:
            url += '?' + urlencode(params)
        data = json.dumps(body, ensure_ascii=False).encode('utf-8') if body is not None else None
        request = Request(url, data=data, method=method, headers={
            'Authorization': 'Bearer ' + self.key,
            'Accept': 'application/json',
            'Content-Type': 'application/json',
            'User-Agent': 'FashionWorkbench/0.4',
        })
        self.api_requests += 1  # attempted calls can be billable; no blind retries
        limit = 12 * 1024 * 1024
        try:
            with self.transport(request, timeout=30) as response:
                raw = response.read(limit + 1)
                status = getattr(response, 'status', 200)
                headers = getattr(response, 'headers', None)
                content_type = headers.get('Content-Type') if headers else None
                self._archive_response(
                    method=method, endpoint=endpoint, raw=raw, status=status,
                    complete=len(raw) <= limit, content_type=content_type)
        except HTTPError as exc:
            # Archive error responses too; never archive the HTTP request.
            try:
                error_raw = exc.read(limit + 1)
                headers = getattr(exc, 'headers', None)
                self._archive_response(
                    method=method, endpoint=endpoint, raw=error_raw,
                    status=exc.code, complete=len(error_raw) <= limit,
                    content_type=headers.get('Content-Type') if headers else None)
            except (OSError, ValueError):
                pass
            messages = {401: 'API Key 无效或未激活', 402: 'TikHub 余额不足',
                        403: '接口无权限或账号未通过验证', 429: '请求频率限制',
                        422: '参数未通过接口校验'}
            hint = messages.get(exc.code)
            if hint:
                raise TikHubError(f'TikHub HTTP {exc.code}：{hint}。') from None
            # 400 here is the provider's generic "request failed" for a call it
            # could not complete; credentials and scopes were already accepted.
            raise TikHubError(f'TikHub HTTP {exc.code}：接口暂时无法完成该请求（上游返回“请求失败”，与账号权限无关），已重试仍失败，请稍后再试。') from None
        except (URLError, TimeoutError, OSError, ssl.SSLError) as exc:
            reason = getattr(exc, 'reason', None)
            cause = reason if reason is not None else exc
            if 'UNEXPECTED_EOF_WHILE_READING' in str(cause):
                raw, status = self._request_with_windows_curl(request)
                self._archive_response(method=method, endpoint=endpoint, raw=raw,
                    status=status, complete=len(raw) <= limit)
                if status >= 400:
                    messages = {401: 'API Key 无效或未激活', 402: 'TikHub 余额不足',
                                403: '接口无权限或账号未通过验证', 429: '请求频率限制',
                                422: '参数未通过接口校验'}
                    hint = messages.get(status)
                    if hint:
                        raise TikHubError(f'TikHub HTTP {status}：{hint}。') from None
                    raise TikHubError(f'TikHub HTTP {status}：接口暂时无法完成该请求（上游返回“请求失败”，与账号权限无关），请稍后再试。')
                if len(raw) > limit:
                    raise TikHubError('TikHub 响应大于 12 MiB，已保存截取部分（complete=false）并拒绝解析。')
                try:
                    payload = json.loads(raw)
                except (ValueError, UnicodeError):
                    raise TikHubError('TikHub 没有返回有效的 JSON。') from None
                if not isinstance(payload, dict):
                    raise TikHubError('TikHub 返回的数据结构不正确。')
                if str(payload.get('code', '')) not in ('200', '0'):
                    code = str(payload.get('code', 'unknown'))
                    msg = str(payload.get('message_zh') or payload.get('message') or '接口返回失败')[:120]
                    raise TikHubError(f'TikHub 业务错误 {code}：{msg}')
                return payload
            detail = str(cause).splitlines()[0][:160]
            raise TikHubError(f'TikHub 网络请求失败：{type(cause).__name__}：{detail}；请检查网络、代理或 DNS。') from None
        if len(raw) > limit:
            raise TikHubError('TikHub 响应大于 12 MiB，已保存截取部分（complete=false）并拒绝解析。')
        try:
            payload = json.loads(raw)
        except (ValueError, UnicodeError):
            raise TikHubError('TikHub 没有返回有效的 JSON。') from None
        if not isinstance(payload, dict):
            raise TikHubError('TikHub 返回结构无效。')
        if str(payload.get('code', '')) not in ('200', '0'):
            code = str(payload.get('code', 'unknown'))
            # Service message is untrusted: no secrets, max length.
            msg = str(payload.get('message_zh') or payload.get('message') or '接口返回失败')[:120]
            raise TikHubError(f'TikHub 业务错误 {code}：{msg}')
        return payload

    def search(self, keyword: str, *, candidates=50, days=7, sort='likes',
               min_likes=100, exclude_ids=None, progress=None, max_pages=30) -> tuple[list[dict], list[dict], dict]:
        """Get keyword search pages; report explicitly when sampling stops early."""
        if not keyword.strip() or len(keyword) > 100:
            raise ValueError('关键词长度必须为 1～100。')
        if not 1 <= candidates <= MAX_CANDIDATES or days not in ALLOWED_DAYS or sort not in ALLOWED_SORT:
            raise ValueError('候选数/日期/排序参数不合法。')
        if not 1 <= max_pages <= 30:
            raise ValueError('max_pages 必须为 1～30。')
        all_items, seen = [], set()
        cursor, search_id, backtrace = 0, '', ''
        pages = 0
        raw_items_total = 0
        normalized_items_total = 0
        previous_state = set()
        last_has_more = None
        stop_reason = 'page_limit'
        # `candidates` is the requested *eligible* count (recent, unique, with
        # known likes and above threshold), not the number of raw API hits.
        eligible_count = 0
        pagination_paths = {}
        page_diagnostics = []
        while eligible_count < candidates and pages < max_pages:
            if progress:
                progress(f'TikHub 抖音站内搜索：第 {pages + 1} 页 / 已有 {eligible_count} 条有效视频')
            payload = self._call('POST', SEARCH_ENDPOINT, body={
                'keyword': keyword.strip(), 'cursor': cursor,
                'sort_type': str(ALLOWED_SORT[sort]), 'publish_time': PUBLISH_FILTERS[days],
                'filter_duration': '0', 'content_type': '1',
                'search_id': search_id, 'backtrace': backtrace,
            })
            data = nested_data(payload)
            rows = parse_results(data, mode='keyword')
            raw_entries = data.get('business_data', data.get('data', data.get('items', [])))
            raw_items_total += len(raw_entries) if isinstance(raw_entries, list) else len(rows)
            normalized_items_total += len(rows)
            pages += 1
            page_meta, pagination_paths = pagination_metadata(payload)
            last_has_more = page_meta.get('has_more')
            new_count = 0
            for row in rows:
                if row['id'] not in seen:
                    all_items.append(row)
                    seen.add(row['id'])
                    new_count += 1
            # Count only in-period unique videos that pass local filters.
            current_eligible, _ = select_candidates(
                all_items, days=180 if days == 182 else days, sort=sort,
                min_likes=min_likes, exclude_ids=exclude_ids)
            eligible_count = len(current_eligible)
            page_diagnostics.append({
                'page': pages, 'raw_items': len(raw_entries) if isinstance(raw_entries, list) else None,
                'normalized_items': len(rows), 'new_unique': new_count,
                'eligible_so_far': eligible_count, 'has_more': last_has_more,
                'pagination_field_paths': pagination_paths,
            })
            # Exhaustion is authoritative even if the last page also happens
            # to satisfy the requested candidate count. A next_page.cursor
            # may be present while has_more=0; never request it in that case.
            if last_has_more is False:
                stop_reason = 'pagination_exhausted'
                break
            if eligible_count >= candidates:
                stop_reason = 'candidate_limit'
                break
            if not rows:
                stop_reason = 'empty_page'
                break
            if not new_count:
                stop_reason = 'duplicate_page'
                break
            next_cursor = page_meta.get('cursor')
            if next_cursor is None:
                # Never guess a cursor and never repeat a paid request without
                # confirmed pagination. Record only schema names/types.
                page_diagnostics[-1]['response_structure'] = response_structure(payload)
                stop_reason = 'missing_cursor'
                break
            next_search = str(page_meta.get('search_id') or search_id)
            next_backtrace = str(page_meta.get('backtrace') or backtrace)
            state = (str(next_cursor), next_search, next_backtrace)
            if state in previous_state or state == (str(cursor), search_id, backtrace):
                stop_reason = 'repeated_cursor'
                break
            previous_state.add(state)
            cursor, search_id, backtrace = next_cursor, next_search, next_backtrace
        ranked, stats = select_candidates(all_items, days=180 if days == 182 else days,
                                           sort=sort, min_likes=min_likes, exclude_ids=exclude_ids)
        eligible_total = len(ranked)
        # Rank and return exactly the requested number of eligible candidates;
        # preserve all discovered (including out-of-period) rows separately.
        ranked = ranked[:candidates]
        stats.update(backend='tikhub_video_search_v2', received=len(all_items),
                     requested=candidates, pages=pages, api_requests=self.api_requests,
                     days=days, sort=sort, stop_reason=stop_reason,
                     raw_items_total=raw_items_total, normalized_items_total=normalized_items_total,
                     duplicates_removed=normalized_items_total-len(all_items),
                     eligible_total=eligible_total, eligible_returned=len(ranked),
                     pagination_field_paths=pagination_paths,
                     page_diagnostics=page_diagnostics,
                     last_has_more=last_has_more,
                     collection_complete=(stop_reason == 'pagination_exhausted'))
        return ranked, all_items, stats

    def profile(self, sec_uid: str, *, candidates=50, days=7, sort='likes',
                min_likes=100, exclude_ids=None, progress=None, max_pages=20) -> tuple[list[dict], list[dict], dict]:
        if not re.fullmatch(r'[A-Za-z0-9_\-]{15,150}', sec_uid):
            raise ValueError('博主 sec_user_id 无效。')
        if not 1 <= candidates <= MAX_CANDIDATES or days not in ALLOWED_DAYS or sort not in ALLOWED_SORT:
            raise ValueError('候选数/日期/排序参数不合法。')
        if not 1 <= max_pages <= 20:
            raise ValueError('max_pages 必须为 1～20。')
        cursor, pages = 0, 0
        seen, all_items = set(), []
        raw_items_total = 0
        normalized_items_total = 0
        last_has_more = None
        stop_reason = 'page_limit'
        while len(all_items) < candidates and pages < max_pages:
            if progress:
                progress(f'TikHub 博主作品：第 {pages + 1} 页 / 已获得 {len(all_items)} 条')
            payload = self._call('GET', PROFILE_ENDPOINT, params={
                'sec_user_id': sec_uid, 'max_cursor': cursor,
                'count': min(20, candidates - len(all_items)),
                'sort_type': 1 if sort == 'likes' else 0, 'channel': 'normal',
            })
            data = nested_data(payload)
            entries = parse_results(data, mode='profile')
            raw_entries = data.get('aweme_list', data.get('item_list', data.get('items', [])))
            raw_items_total += len(raw_entries) if isinstance(raw_entries, list) else len(entries)
            normalized_items_total += len(entries)
            pages += 1
            last_has_more = data.get('has_more')
            new = 0
            for row in entries:
                if row['id'] not in seen:
                    all_items.append(row)
                    seen.add(row['id'])
                    new += 1
                if len(all_items) >= candidates:
                    break
            if len(all_items) >= candidates:
                stop_reason = 'candidate_limit'
                break
            if not entries:
                stop_reason = 'empty_page'
                break
            if not new:
                stop_reason = 'duplicate_page'
                break
            if last_has_more in (False, 0):
                stop_reason = 'pagination_exhausted'
                break
            next_cursor = data.get('max_cursor')
            if next_cursor is None:
                stop_reason = 'missing_cursor'
                break
            if str(next_cursor) == str(cursor):
                stop_reason = 'repeated_cursor'
                break
            cursor = next_cursor
        ranked, stats = select_candidates(all_items, days=180 if days == 182 else days,
                                           sort=sort, min_likes=min_likes, exclude_ids=exclude_ids)
        stats.update(backend='tikhub_app_profile', received=len(all_items), requested=candidates,
                     pages=pages, api_requests=self.api_requests, days=days, sort=sort,
                     stop_reason=stop_reason, last_has_more=last_has_more,
                     raw_items_total=raw_items_total, normalized_items_total=normalized_items_total,
                     duplicates_removed=normalized_items_total-len(all_items),
                     collection_complete=(stop_reason in ('pagination_exhausted', 'empty_page')))
        return ranked, all_items, stats

    def detail(self, aweme_id: str) -> dict:
        payload = self._call('GET', DETAIL_ENDPOINT, params={'aweme_id': aweme_id})
        data = nested_data(payload)
        # An unavailable item can return HTTP 200 with filter_detail/filter_list.
        raw = unwrap_aweme(data)
        if raw is None:
            raise TikHubError(f'视频 {aweme_id} 无法访问、已下架，或视频详情结构变化。')
        rows = parse_results({'aweme_list': [raw]}, mode='detail')
        if not rows:
            raise TikHubError(f'视频 {aweme_id} 不是可处理的视频。')
        return rows[0]

    def original_url(self, aweme_id: str) -> str:
        payload = self._call('GET', HIGH_QUALITY_ENDPOINT, params={'aweme_id': aweme_id})
        data = nested_data(payload)
        url = data.get('original_video_url')
        if isinstance(url, str) and url.startswith('https://'):
            return url
        raise TikHubError(f'视频 {aweme_id} 未返回原画播放链接（部分蓝 V / 投流视频不支持）。')


_BALANCE_CACHE_LOCK = threading.Lock()
_BALANCE_CACHE = {'key': None, 'ts': 0.0, 'data': None}


def fetch_balance(*, force_refresh: bool = False, ttl_seconds: float = 30.0) -> dict:
    """Fetch live TikHub account balance with a short in-memory cache."""
    key = read_key()
    if not key:
        return {'configured': False, 'ok': False, 'error': '未配置 TIKHUB_API_KEY'}
    now = time.time()
    with _BALANCE_CACHE_LOCK:
        if (not force_refresh and _BALANCE_CACHE['data'] is not None
                and _BALANCE_CACHE['key'] == key
                and (now - _BALANCE_CACHE['ts']) < ttl_seconds):
            return dict(_BALANCE_CACHE['data'])
    req = Request(
        BASE_URL + '/api/v1/tikhub/user/get_user_info',
        headers={
            'Authorization': f'Bearer {key}',
            'Accept': 'application/json',
            'User-Agent': 'Stitchflow/1.0',
        },
        method='GET',
    )
    try:
        with urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode('utf-8'))
        user = payload.get('user_data') or {}
        key_data = payload.get('api_key_data') or {}
        balance = float(user.get('balance') or 0.0)
        free_credit = float(user.get('free_credit') or 0.0)
        result = {
            'configured': True,
            'ok': True,
            'email': user.get('email') or '',
            'balance': round(balance, 6),
            'free_credit': round(free_credit, 6),
            'total': round(balance + free_credit, 6),
            'is_active': bool(user.get('is_active', True)),
            'account_disabled': bool(user.get('account_disabled', False)),
            'api_key_name': key_data.get('api_key_name') or '',
            'updated_at': datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds'),
        }
        with _BALANCE_CACHE_LOCK:
            _BALANCE_CACHE.update(key=key, ts=time.time(), data=result)
        return dict(result)
    except Exception as exc:
        return {'configured': True, 'ok': False, 'error': f'查询失败：{str(exc)[:120]}'}
