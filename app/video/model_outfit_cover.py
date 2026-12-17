"""Editorial video covers for Stitchflow 模特穿搭 (Model Outfits · T12Label style).

Reuses the proven typography & layout engine from app.video.video_cover
(magazine / douyin / collage, 9:16 & 3:4, HDR-to-SDR frame extraction)
tailored to minimalist boutique model lookbook reels.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import threading
from pathlib import Path

from PIL import Image, ImageOps

from app.production.production_media import binary, run
from app.video.video_cover import (
    RATIOS,
    RENDER_VERSION,
    TEMPLATE_IDS,
    TEMPLATES,
    _crop_cover,
    _placeholder_bg,
    _render_collage,
    _render_douyin,
    _render_magazine,
)
from app.video.video_export import hdr_to_sdr, source_transfer


def _pick_cover_shots(project: dict) -> list[tuple[int, dict]]:
    """Prefer crisp model_tryon shots from distinct source assets for cover background."""
    shots = list(enumerate(project.get('shots') or []))
    if not shots:
        return []
    # Prefer model_tryon shots with higher resolution
    ranked = sorted(
        shots,
        key=lambda pair: (
            0 if pair[1].get('category') == 'model_tryon' else 1,
            -int(pair[1].get('width') or 0),
            -int(pair[1].get('duration_ms') or 0),
            pair[0],
        ),
    )
    picked: list[tuple[int, dict]] = []
    seen_assets: set[str] = set()
    for idx, s in ranked:
        aid = str(s.get('asset_id') or '')
        if aid and aid in seen_assets:
            continue
        if aid:
            seen_assets.add(aid)
        picked.append((idx, s))
        if len(picked) >= 2:
            break
    if not picked:
        picked.append(shots[0])
    if len(picked) == 1 and len(shots) > 1:
        for idx, s in shots:
            if idx != picked[0][0]:
                picked.append((idx, s))
                break
    return picked


def _default_badge(project: dict) -> str:
    store = str(project.get('store') or '').strip()
    dt = str(project.get('shoot_date') or '').strip()
    if store and dt:
        return f'{store} · {dt} 上新穿搭'
    if store:
        return f'{store} · 今日上身'
    return '今日上身 · LOOKBOOK'


def _curated_copy_presets(project: dict) -> list[dict]:
    store = str(project.get('store') or '').strip()
    dt = str(project.get('shoot_date') or '').strip()
    script = str(project.get('script_text') or '').strip()
    title = str(project.get('title') or '').strip()
    badge = _default_badge(project)

    # Extract subtle editorial keywords from script if present
    is_work = any(k in script for k in ('上班', '通勤', '职场', '开会', '老师', '国企', '公开课'))
    is_trip = any(k in script for k in ('旅游', '旅行', '出差', '拍照', '假期', '出行'))
    is_repeat = any(k in script for k in ('回购', '老客', '复购', '又来', '上次'))

    if is_trip and is_work:
        p1 = ('质感松弛穿搭', '通勤出游都能穿的高级感')
    elif is_trip:
        p1 = ('上镜耐看穿搭', '轻松穿出松弛质感')
    elif is_work:
        p1 = ('利落质感穿搭', '把日常穿出克制高级感')
    elif is_repeat:
        p1 = ('老客偏爱的质感', '精简而准确的穿衣状态')
    else:
        p1 = ('今日质感上身', '精简而准确的松弛穿搭')

    sub_store = f'{store}实拍上身 · 多套搭配灵感' if store else '实体门店实拍 · 质感穿搭合集'
    presets = [
        {
            'id': 'editorial',
            'label': '极简买手风（默认）',
            'badge': badge,
            'title': p1[0],
            'subtitle': p1[1],
            'accent': 'LOOKBOOK',
        },
        {
            'id': 'lookbook',
            'label': '门店上新实拍',
            'badge': f'{store} · 实体买手店' if store else '实体买手店实拍',
            'title': f'{dt} 模特实拍穿搭' if dt else '实体店实拍穿搭',
            'subtitle': sub_store,
            'accent': 'NEW IN',
        },
        {
            'id': 'minimal',
            'label': '克制故事感',
            'badge': badge,
            'title': '质感不靠堆砌',
            'subtitle': '每一套都经得起细看与实穿',
            'accent': 'STYLING',
        },
    ]
    if title and 4 <= len(title) <= 14 and '·' not in title:
        presets.insert(0, {
            'id': 'custom_title',
            'label': '沿用任务标题',
            'badge': badge,
            'title': title[:12],
            'subtitle': p1[1],
            'accent': 'LOOKBOOK',
        })
    return presets


def default_config(project: dict) -> dict:
    picked = _pick_cover_shots(project)
    s1 = picked[0][0] if picked else 0
    s2 = picked[1][0] if len(picked) > 1 else s1
    presets = _curated_copy_presets(project)
    first = presets[0]
    return {
        'enabled': True,
        'template': 'magazine',
        'ratio': '9:16',
        'title': first['title'],
        'subtitle': first['subtitle'],
        'badge': first['badge'],
        'accent': first['accent'],
        'shot_index': s1,
        'shot_index_2': s2,
        'frame_ratio': 0.45,
        'frame_ratio_2': 0.50,
    }


class ModelOutfitCovers:
    """Cover config & PNG/JPEG renderer for Model Outfits projects."""

    def __init__(self, originals_dir: Path, cache_dir: Path, get_project_fn, save_cover_fn):
        self.originals_dir = Path(originals_dir)
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._get_project = get_project_fn
        self._save_cover = save_cover_fn
        self._lock = threading.Lock()

    def get_config(self, pid: str) -> dict:
        project = self._get_project(pid)
        base = default_config(project)
        saved = project.get('cover_config') or {}
        if isinstance(saved, dict):
            for k in base:
                if k in saved and saved[k] is not None:
                    base[k] = saved[k]
        if base['template'] not in TEMPLATE_IDS:
            base['template'] = 'magazine'
        if base['ratio'] not in RATIOS:
            base['ratio'] = '9:16'
        shots = project.get('shots') or []
        max_idx = max(0, len(shots) - 1)
        base['shot_index'] = max(0, min(max_idx, int(base.get('shot_index') or 0)))
        base['shot_index_2'] = max(0, min(max_idx, int(base.get('shot_index_2') or 0)))
        base['enabled'] = bool(base.get('enabled', True))
        return base

    def update_config(self, pid: str, patch: dict) -> dict:
        cfg = self.get_config(pid)
        if not isinstance(patch, dict):
            return cfg
        for k in ('enabled', 'template', 'ratio', 'title', 'subtitle', 'badge', 'accent',
                  'shot_index', 'shot_index_2', 'frame_ratio', 'frame_ratio_2'):
            if k in patch:
                cfg[k] = patch[k]
        cfg['enabled'] = bool(cfg.get('enabled', True))
        if cfg['template'] not in TEMPLATE_IDS:
            cfg['template'] = 'magazine'
        if cfg['ratio'] not in RATIOS:
            cfg['ratio'] = '9:16'
        cfg['title'] = str(cfg.get('title') or '').strip()[:28]
        cfg['subtitle'] = str(cfg.get('subtitle') or '').strip()[:42]
        cfg['badge'] = str(cfg.get('badge') or '').strip()[:26]
        cfg['accent'] = str(cfg.get('accent') or '').strip()[:16]
        cfg['frame_ratio'] = max(0.05, min(0.95, float(cfg.get('frame_ratio') or 0.45)))
        cfg['frame_ratio_2'] = max(0.05, min(0.95, float(cfg.get('frame_ratio_2') or 0.50)))
        self._save_cover(pid, cfg)
        return self.get_config(pid)

    def _extract_shot_frame(self, shot: dict, ratio: float) -> Image.Image | None:
        rel = str(shot.get('rel') or '')
        if not rel:
            return None
        src = self.originals_dir / rel
        if not src.is_file():
            return None
        start_ms = int(shot.get('start_ms') or 0)
        end_ms = int(shot.get('end_ms') or max(start_ms + 1500, int(shot.get('source_duration_ms') or 1500)))
        span = max(200, end_ms - start_ms)
        ts_sec = max(0.0, (start_ms + span * max(0.05, min(0.95, ratio))) / 1000.0)
        key = hashlib.sha256(f'{src}:{src.stat().st_mtime_ns}:{ts_sec:.2f}'.encode()).hexdigest()[:20]
        cached = self.cache_dir / f'frame-{key}.jpg'
        if not cached.is_file():
            vf = []
            try:
                tr = source_transfer(src)
                if tr in ('arib-std-b67', 'smpte2084'):
                    vf.append(hdr_to_sdr(tr))
            except Exception:
                pass
            vf.append('scale=1080:-2:flags=lanczos')
            cmd = [
                binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
                '-ss', f'{ts_sec:.3f}', '-i', str(src),
                '-frames:v', '1', '-vf', ','.join(vf),
                '-q:v', '3', str(cached),
            ]
            try:
                run(cmd)
            except Exception:
                return None
        if not cached.is_file():
            return None
        try:
            with Image.open(cached) as im:
                return ImageOps.exif_transpose(im).convert('RGB')
        except Exception:
            return None

    def render(self, pid: str, *, width: int | None = None, height: int | None = None) -> Path:
        project = self._get_project(pid)
        cfg = self.get_config(pid)
        w, h = (width, height) if (width and height) else RATIOS.get(cfg['ratio'], (1080, 1920))
        shots = project.get('shots') or []
        s1 = shots[cfg['shot_index']] if 0 <= cfg['shot_index'] < len(shots) else None
        s2 = shots[cfg['shot_index_2']] if 0 <= cfg['shot_index_2'] < len(shots) else s1
        sig_payload = {
            'v': RENDER_VERSION,
            'w': w, 'h': h,
            'cfg': cfg,
            's1': (s1 or {}).get('asset_id'),
            's1_t': (s1 or {}).get('start_ms'),
            's2': (s2 or {}).get('asset_id'),
            's2_t': (s2 or {}).get('start_ms'),
        }
        sig = hashlib.sha256(json.dumps(sig_payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:20]
        out = self.cache_dir / f'cover-{pid}-{sig}.jpg'
        if out.is_file():
            return out
        with self._lock:
            if out.is_file():
                return out
            im1 = self._extract_shot_frame(s1, float(cfg.get('frame_ratio') or 0.45)) if s1 else None
            if im1 is None:
                im1 = _placeholder_bg(w, h)
            if cfg['template'] == 'collage':
                im2 = self._extract_shot_frame(s2, float(cfg.get('frame_ratio_2') or 0.50)) if s2 else None
                rendered = _render_collage(im1, im2, cfg, w, h)
            elif cfg['template'] == 'douyin':
                rendered = _render_douyin(_crop_cover(im1, w, h), cfg)
            else:
                rendered = _render_magazine(_crop_cover(im1, w, h), cfg)
            tmp = out.with_suffix('.tmp.jpg')
            rendered.convert('RGB').save(tmp, format='JPEG', quality=93, optimize=True)
            os.replace(tmp, out)
        return out

    def render_for_canvas(self, pid: str, width: int, height: int) -> Path | None:
        cfg = self.get_config(pid)
        if not cfg.get('enabled', True):
            return None
        return self.render(pid, width=width, height=height)

    def meta_payload(self, pid: str) -> dict:
        project = self._get_project(pid)
        return {
            'config': self.get_config(pid),
            'templates': TEMPLATES,
            'ratios': list(RATIOS.keys()),
            'presets': _curated_copy_presets(project),
        }
