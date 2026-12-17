"""抖音站内视频搜索适配器（基于可选的 MIT 开源依赖 dy-cli）。

仅搜索作品元数据，不负责下载、破解登录、验证码或权限控制。
依赖 dy-cli GitHub 改进版的内部 DouyinAPIClient.search；升级版本前请跑 tests。
"""
from __future__ import annotations

import argparse
import json
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any

TZ_CN = timezone(timedelta(hours=8))
MAX_CANDIDATES = 100
ALLOWED_DAYS = {0, 1, 7, 180, 182}
ALLOWED_SORT = {'likes': 1, 'newest': 2, 'relevance': 0}
HEAT_WEIGHTS = {'likes': 1, 'comments': 2, 'favorites': 2, 'shares': 3}


class SearchError(RuntimeError):
    pass


def number(value: Any) -> int | None:
    """缺失和无效数据保留为 None，绝不假设为真实 0。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value) if math.isfinite(value) and value >= 0 else None
    if isinstance(value, str):
        match = re.fullmatch(r'\s*([\d,.]+)\s*([万亿]?)\+?\s*', value)
        if match:
            try:
                return round(float(match.group(1).replace(',', '')) * {'': 1, '万': 10_000, '亿': 100_000_000}[match.group(2)])
            except ValueError:
                pass
    return None


def published_at(value: Any) -> str | None:
    """发布时间统一输出东八区 ISO 时间；支持秒或毫秒时间戳。"""
    if isinstance(value, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}T.*', value):
        try:
            dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
            return (dt if dt.tzinfo else dt.replace(tzinfo=TZ_CN)).astimezone(TZ_CN).isoformat(timespec='seconds')
        except ValueError:
            return None
    ts = number(value)
    if ts is None:
        return None
    ts = ts / 1000 if ts > 10**12 else ts
    try:
        dt = datetime.fromtimestamp(ts, tz=TZ_CN)
    except (ValueError, OverflowError, OSError):
        return None
    if not (2016 <= dt.year <= 2100):
        return None
    return dt.isoformat(timespec='seconds')


def heat_score(metrics: dict[str, int | None]) -> int | None:
    # 至少要有一项有效互动；缺失项不计分，但 UI 中仍标注未知。
    if not any(value is not None for value in metrics.values()):
        return None
    return sum((metrics.get(key) or 0) * weight for key, weight in HEAT_WEIGHTS.items())


def normalize_aweme(raw: dict, *, source: str = 'douyin_site') -> dict | None:
    """将 dy-cli 原始 aweme_info 转换为工作台统一结构。只保留视频。"""
    if not isinstance(raw, dict):
        return None
    info = raw.get('aweme_info') or raw.get('aweme_detail') or raw
    if not isinstance(info, dict):
        return None
    vid = str(info.get('aweme_id') or info.get('id') or '')
    if not re.fullmatch(r'\d{15,22}', vid):
        return None
    if info.get('images') or info.get('image_post_info') or info.get('aweme_type') in (2, 68):
        return None
    # 有些搜索条目没有 video 字段，只要未被标为图文，仍保留为候选供下载器二次核验。
    stats = info.get('statistics') or {}
    if not isinstance(stats, dict):
        stats = {}
    author = info.get('author') or {}
    if not isinstance(author, dict):
        author = {}
    metrics = {
        'likes': number(stats.get('digg_count', info.get('like_count'))),
        'comments': number(stats.get('comment_count', info.get('comment_count'))),
        'favorites': number(stats.get('collect_count', info.get('collect_count'))),
        'shares': number(stats.get('share_count', info.get('share_count'))),
    }
    when = published_at(info.get('create_time') or info.get('publish_time') or info.get('published_at'))
    return {
        'id': vid,
        'url': f'https://www.douyin.com/video/{vid}',
        'title': str(info.get('desc') or info.get('title') or vid)[:500],
        'author': author.get('nickname') or info.get('author_name'),
        'published_at': when,
        'metrics': metrics,
        'heat': heat_score(metrics),
        'source': source,
    }


def extract_awemes(payload: dict) -> list[dict]:
    """dy-cli 0.2.2 搜索响应：data[].aweme_info。兼容少量字段变体。"""
    if not isinstance(payload, dict):
        raise SearchError('抖音搜索接口没有返回 JSON 对象。')
    rows = payload.get('data') or []
    if isinstance(rows, dict):
        rows = rows.get('data') or rows.get('aweme_list') or rows.get('items') or []
    if not isinstance(rows, list):
        raise SearchError('抖音搜索返回的数据结构已变化，请检查 dy-cli 版本和原始响应。')
    return [row for row in rows if isinstance(row, dict)]


def select_candidates(rows: list[dict], *, days: int, sort: str, min_likes: int,
                      exclude_ids: set[str] | None = None, now: datetime | None = None) -> tuple[list[dict], dict]:
    """本地二次检查：时间、点赞门槛、去重。排序采用实际可见数值。"""
    if days not in ALLOWED_DAYS or sort not in ALLOWED_SORT:
        raise ValueError('无效的发布时间或排序参数。')
    now = now or datetime.now(TZ_CN)
    if now.tzinfo is None:
        now = now.replace(tzinfo=TZ_CN)
    since = now.astimezone(TZ_CN) - timedelta(days=days) if days else None
    exclude = exclude_ids or set()
    eligible, unique = [], set()
    report = {'raw': len(rows), 'duplicate': 0, 'in_library': 0, 'unknown_date': 0,
              'outside_period': 0, 'unknown_likes': 0, 'under_likes': 0}
    for row in rows:
        vid = row['id']
        if vid in unique:
            report['duplicate'] += 1
            continue
        unique.add(vid)
        if vid in exclude:
            report['in_library'] += 1
            continue
        when = row.get('published_at')
        if since:
            if not when:
                report['unknown_date'] += 1
                continue
            try:
                date = datetime.fromisoformat(when)
                if date < since or date > now + timedelta(hours=2):
                    report['outside_period'] += 1
                    continue
            except (TypeError, ValueError):
                report['unknown_date'] += 1
                continue
        likes = row['metrics'].get('likes')
        if likes is None:
            report['unknown_likes'] += 1
            continue
        if likes < min_likes:
            report['under_likes'] += 1
            continue
        eligible.append(row)
    if sort == 'likes':
        eligible.sort(key=lambda x: (x['metrics']['likes'], x.get('published_at') or ''), reverse=True)
    elif sort == 'newest':
        eligible.sort(key=lambda x: (x.get('published_at') or '', x['metrics']['likes']), reverse=True)
    # relevance: 保持站内搜索原排序
    report['eligible'] = len(eligible)
    return eligible, report


def douyin_search(keyword: str, *, candidates: int = 50, days: int = 7,
                  sort: str = 'likes', min_likes: int = 100,
                  exclude_ids: set[str] | None = None, client=None,
                  progress=None) -> tuple[list[dict], dict]:
    """直接查询抖音 Web 视频搜索，无任何外部搜索引擎。

    client 可注入假的 search() 对象以离线单测。
    每页最多 20 条，offset 分页；发现重复页则停止。
    """
    keyword = keyword.strip()
    if not keyword or len(keyword) > 100:
        raise ValueError('关键词须为 1～100 个字。')
    if not 1 <= candidates <= MAX_CANDIDATES:
        raise ValueError(f'候选数必须在 1～{MAX_CANDIDATES} 之间。')
    if days not in ALLOWED_DAYS or sort not in ALLOWED_SORT or not 0 <= min_likes <= 100_000_000:
        raise ValueError('筛选参数不合法。')
    owned_client = client is None
    if owned_client:
        try:
            from dy_cli.engines import api_client as dy_api
        except (ImportError, ModuleNotFoundError) as exc:
            raise SearchError('缺少 dy-cli 依赖。请运行 InstallSearch.cmd，之后运行 LoginSearch.cmd。') from exc
        # PyPI 0.2.2 (2026-03) 仍通过通用搜索端点发 video 请求，
        # 与 GitHub 已修复的专用视频搜索接口行为不同；拒绝静默降级。
        if not getattr(dy_api, 'VIDEO_SEARCH_URL', None):
            raise SearchError('检测到旧版 dy-cli（仅通用搜索接口）。请从 GitHub 当前源码安装：运行 InstallSearch.cmd。')
        client = dy_api.DouyinAPIClient.from_config()
    seen, collected = set(), []
    pages = 0
    try:
        for offset in range(0, candidates, 20):
            batch_size = min(20, candidates - offset)
            if progress:
                progress(f'抖音站内搜索：第 {pages + 1} 页，已收集 {len(collected)} 条候选')
            try:
                response = client.search(keyword=keyword, sort_type=ALLOWED_SORT[sort],
                                         publish_time=days, search_type='video', offset=offset,
                                         count=batch_size)
            except Exception as exc:
                raise SearchError(f'抖音站内搜索失败（第 {pages + 1} 页）：{str(exc).splitlines()[0][:180]}。请检查网络、登录态和 dy-cli。') from exc
            pages += 1
            raw_entries = extract_awemes(response)
            if not raw_entries:
                break
            new_in_page = 0
            for item in raw_entries:
                record = normalize_aweme(item)
                if record and record['id'] not in seen:
                    collected.append(record)
                    seen.add(record['id'])
                    new_in_page += 1
            if not new_in_page or response.get('has_more') is False:
                break
            if len(raw_entries) < batch_size and response.get('has_more') is not True:
                break
    finally:
        if owned_client:
            client.close()
    ranked, stats = select_candidates(collected, days=days, sort=sort,
                                      min_likes=min_likes, exclude_ids=exclude_ids)
    stats.update(pages=pages, received=len(collected), requested=candidates,
                 backend='douyin_site_dycli', days=days, sort=sort)
    return ranked, stats


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='单独验证抖音站内搜索（不下载媒体、不需要模型）')
    parser.add_argument('keyword')
    parser.add_argument('--candidates', type=int, default=50)
    parser.add_argument('--days', type=int, choices=sorted(ALLOWED_DAYS), default=7)
    parser.add_argument('--sort', choices=sorted(ALLOWED_SORT), default='likes')
    parser.add_argument('--min-likes', type=int, default=100)
    args = parser.parse_args()
    try:
        items, report = douyin_search(args.keyword, candidates=args.candidates,
                                      days=args.days, sort=args.sort, min_likes=args.min_likes)
        print(json.dumps({'report': report, 'items': items}, ensure_ascii=False, indent=2))
    except (SearchError, ValueError) as exc:
        parser.exit(1, f'ERROR: {exc}\n')
