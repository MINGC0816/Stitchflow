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

MODEL_COVER_VERSION = 'mo-v2-rich-nodate'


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


def _brand_store(raw: str) -> str:
    s = str(raw or '').strip()
    if not s:
        return ''
    return s if s.lower().startswith('rare') else f'RaRe {s}'


def _default_badge(project: dict) -> str:
    store = _brand_store(project.get('store') or '')
    if store:
        return f'{store} · 门店穿搭实拍'
    return '实体店穿搭实拍'


def _curated_copy_presets(project: dict) -> list[dict]:
    store = str(project.get('store') or '').strip()
    brand_store = _brand_store(store)
    script = str(project.get('script_text') or '').strip()
    title = str(project.get('title') or '').strip()
    badge = _default_badge(project)
    badge_alt = f'{brand_store} · 买手店实拍' if brand_store else '买手店质感实拍'
    badge_look = f'{brand_store} · 实拍穿搭志' if brand_store else '实拍穿搭志'
    sub_store = f'{store}实拍上身 · 多套搭配灵感' if store else '实体门店实拍 · 多套质感穿搭合集'

    is_prof = any(k in script for k in ('教授', '学者', '博士'))
    is_teacher = any(k in script for k in ('老师', '教师', '讲台', '学校', '公开课', '教学'))
    is_lawyer = any(k in script for k in ('律师', '律所', '开庭', '法务'))
    is_trip = any(k in script for k in ('旅游', '旅行', '度假', '拍照', '假期', '出行', '出游'))
    is_mom = any(k in script for k in ('宝妈', '带娃', '妈妈', '全职'))
    is_work = any(k in script for k in ('上班', '通勤', '职场', '白领', '开会', '国企', '金融', '银行'))
    is_repeat = any(k in script for k in ('回购', '老客', '复购', '又来', '上次'))
    is_founder = any(k in script for k in ('自媒体', '博主', '创业', '老板', '开店', '连锁'))

    if is_trip:
        rep_sub = '老客回购实拍 · 挺括耐穿回城照样天天穿' if is_repeat else '一衣多穿不花哨 · 旅途回城都能反复穿'
        presets = [
            {
                'id': 'editorial',
                'label': '松弛杂志风（推荐）',
                'badge': badge,
                'title': '旅行穿搭的高级松弛感',
                'title2': '上镜出片，走一天也舒服',
                'subtitle': rep_sub,
            },
            {
                'id': 'lookbook',
                'label': '高质感种草',
                'badge': badge_alt,
                'title': '出去玩不用带满箱衣服',
                'title2': '精搭几套照样自带氛围',
                'subtitle': '舒服不起皱有版型 · 随手一拍都很高级',
            },
            {
                'id': 'minimal',
                'label': '极简轻奢风',
                'badge': badge_look,
                'title': '轻装出行的高颜值衣橱',
                'title2': '有设计感却从不浮夸',
                'subtitle': f'{sub_store} · 买回家真能天天穿',
            },
        ]
    elif is_prof or is_teacher:
        t1 = '知性姐姐的质感私服' if is_prof else '气质女老师的日常穿搭'
        presets = [
            {
                'id': 'editorial',
                'label': '松弛杂志风（推荐）',
                'badge': badge,
                'title': t1,
                'title2': '剪裁大方，自在又显高级',
                'subtitle': '面料垂顺耐看 · 出门聚会日常都体面',
            },
            {
                'id': 'lookbook',
                'label': '高质感种草',
                'badge': badge_alt,
                'title': '告别沉闷老气的穿搭',
                'title2': '简单耐看，经得起细看',
                'subtitle': '门店上身实拍 · 同等质感比专柜更实在',
            },
            {
                'id': 'minimal',
                'label': '极简轻奢风',
                'badge': badge_look,
                'title': '穿得自在才叫好品味',
                'title2': '克制利落，越穿越顺眼',
                'subtitle': f'{sub_store} · 不抢眼却很有气质',
            },
        ]
    elif is_lawyer:
        presets = [
            {
                'id': 'editorial',
                'label': '松弛杂志风（推荐）',
                'badge': badge,
                'title': '律政女孩的松弛通勤',
                'title2': '利落得体，绝不显老',
                'subtitle': '少买精搭有质感 · 见客日常都很从容',
            },
            {
                'id': 'lookbook',
                'label': '高质感种草',
                'badge': badge_alt,
                'title': '告别沉闷老气职业装',
                'title2': '这样穿体面又有气场',
                'subtitle': '剪裁挺括修饰身形 · 实拍精选通勤搭配',
            },
            {
                'id': 'minimal',
                'label': '极简轻奢风',
                'badge': badge_look,
                'title': '不费力的高级通勤感',
                'title2': '简约耐看，越穿越值',
                'subtitle': sub_store,
            },
        ]
    elif is_mom:
        presets = [
            {
                'id': 'editorial',
                'label': '松弛杂志风（推荐）',
                'badge': badge,
                'title': '宝妈的松弛质感穿搭',
                'title2': '舒服显瘦，出门不费心',
                'subtitle': '简约版型藏肉 · 带娃聚会都自带气质',
            },
            {
                'id': 'lookbook',
                'label': '高质感种草',
                'badge': badge_alt,
                'title': '拒绝邋遢与紧绷感',
                'title2': '穿出松弛高级的日常风',
                'subtitle': '实穿耐看修饰身形 · 随便一套都体面',
            },
            {
                'id': 'minimal',
                'label': '极简轻奢风',
                'badge': badge_look,
                'title': '轻熟女生的质感私服',
                'title2': '利落显瘦，越穿越顺眼',
                'subtitle': sub_store,
            },
        ]
    elif is_work:
        presets = [
            {
                'id': 'editorial',
                'label': '松弛杂志风（推荐）',
                'badge': badge,
                'title': '职场女生的质感通勤',
                'title2': '利落显瘦，告别翻衣柜',
                'subtitle': '版型合身不紧绷 · 上班日常一套体面出门',
            },
            {
                'id': 'lookbook',
                'label': '高质感种草',
                'badge': badge_alt,
                'title': '不显老的高级通勤穿法',
                'title2': '简雅得体又有松弛感',
                'subtitle': '告别死板职业装 · 见客聚会都能穿',
            },
            {
                'id': 'minimal',
                'label': '极简轻奢风',
                'badge': badge_look,
                'title': '极简衣橱的长期主义',
                'title2': '质感耐看，怎么搭都对',
                'subtitle': f'{sub_store} · 省心体面不过时',
            },
        ]
    elif is_repeat or is_founder:
        presets = [
            {
                'id': 'editorial',
                'label': '松弛杂志风（推荐）',
                'badge': badge,
                'title': '老客反复回购的质感穿搭',
                'title2': '上身显贵，经得起细看',
                'subtitle': '版型挺括耐穿 · 懂品味的人一眼就中',
            },
            {
                'id': 'lookbook',
                'label': '高质感种草',
                'badge': badge_alt,
                'title': '衣服不必多，穿对才高级',
                'title2': '松弛利落，越穿越有味道',
                'subtitle': '门店多套上身实拍 · 好面料好剪裁不将就',
            },
            {
                'id': 'minimal',
                'label': '极简轻奢风',
                'badge': badge_look,
                'title': '极简轻奢的实穿衣橱',
                'title2': '低调耐看，怎么搭都顺眼',
                'subtitle': sub_store,
            },
        ]
    else:
        presets = [
            {
                'id': 'editorial',
                'label': '松弛杂志风（推荐）',
                'badge': badge,
                'title': '实体店高质感穿搭实拍',
                'title2': '简雅利落，自带松弛感',
                'subtitle': '精选剪裁与垂顺面料 · 日常通勤都好穿',
            },
            {
                'id': 'lookbook',
                'label': '高质感种草',
                'badge': badge_alt,
                'title': '高级感穿搭不用太用力',
                'title2': '选对版型，怎么穿都好看',
                'subtitle': '一衣多搭更实穿 · 告别衣柜买完压箱底',
            },
            {
                'id': 'minimal',
                'label': '极简轻奢风',
                'badge': badge_look,
                'title': '轻熟女生的极简衣橱',
                'title2': '克制有质感，越穿越值',
                'subtitle': f'{sub_store} · 轻松穿出好品味',
            },
        ]

    if title and 4 <= len(title) <= 14 and '·' not in title and not re.search(r'\d{1,2}[./-]\d{1,2}', title):
        presets.insert(0, {
            'id': 'custom_title',
            'label': '沿用任务标题',
            'badge': badge,
            'title': title[:12],
            'title2': presets[0]['title2'],
            'subtitle': presets[0]['subtitle'],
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
        'title2': first['title2'],
        'subtitle': first['subtitle'],
        'badge': first['badge'],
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
        for k in ('enabled', 'template', 'ratio', 'title', 'title2', 'subtitle', 'badge',
                  'shot_index', 'shot_index_2', 'frame_ratio', 'frame_ratio_2'):
            if k in patch:
                cfg[k] = patch[k]
        cfg['enabled'] = bool(cfg.get('enabled', True))
        if cfg['template'] not in TEMPLATE_IDS:
            cfg['template'] = 'magazine'
        if cfg['ratio'] not in RATIOS:
            cfg['ratio'] = '9:16'
        cfg['title'] = str(cfg.get('title') or '').strip()[:28]
        cfg['title2'] = str(cfg.get('title2') or '').strip()[:28]
        cfg['subtitle'] = str(cfg.get('subtitle') or '').strip()[:42]
        cfg['badge'] = str(cfg.get('badge') or '').strip()[:26]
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
            'v': f'{RENDER_VERSION}:{MODEL_COVER_VERSION}',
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
