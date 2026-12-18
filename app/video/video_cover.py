"""Auto & customizable video covers for Stitchflow Video Projects (9:16 Douyin / 3:4 Xiaohongshu)."""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import threading
import uuid
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageOps

from app.production.production_media import binary, run
from app.production.production_store import dumps, now
from app.video.video_export import _cn_stamp, _safe_label, hdr_to_sdr, source_transfer

RENDER_VERSION = 'v7-editorial-unified'

RATIOS = {
    '9:16': (1080, 1920),
    '3:4': (1080, 1440),
}

TEMPLATES = [
    dict(id='magazine', name='小红书杂志风', desc='极简衬线大字 · 柔和暗角'),
    dict(id='douyin', name='抖音大字吸睛', desc='高亮粗体主标 · 避开安全区'),
    dict(id='collage', name='双套穿搭拼图', desc='两套实拍拼合 · 杂志腰封'),
]
TEMPLATE_IDS = {t['id'] for t in TEMPLATES}

FONT_PATHS = {
    'serif_bold': ('/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc', 2),
    'serif_reg': ('/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc', 2),
    'sans_bold': ('/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc', 2),
    'sans_reg': ('/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc', 2),
}


def _load_font(role: str, size: int) -> ImageFont.FreeTypeFont:
    path, idx = FONT_PATHS.get(role, FONT_PATHS['sans_bold'])
    if Path(path).is_file():
        return ImageFont.truetype(path, size, index=idx)
    for fallback in (
        '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc',
        'C:/Windows/Fonts/msyhbd.ttc',
        'C:/Windows/Fonts/simhei.ttf',
    ):
        if Path(fallback).is_file():
            return ImageFont.truetype(fallback, size)
    return ImageFont.load_default()


def _fit_font(draw: ImageDraw.ImageDraw, text: str, role: str, max_width: int, start_size: int, min_size: int = 34):
    size = start_size
    while size >= min_size:
        font = _load_font(role, size)
        box = draw.textbbox((0, 0), text, font=font)
        if (box[2] - box[0]) <= max_width:
            return font
        size -= 4
    return _load_font(role, min_size)


def _is_display_shot(shot: dict) -> bool:
    sel = shot.get('selection') or {}
    if sel.get('status') != 'ready' or not sel.get('asset'):
        return False
    phase = str(shot.get('phase') or '')
    stage = shot.get('stage')
    label = str(shot.get('label') or '')
    return phase == 'display' or stage == 1 or '拖拉展示' in label or ('展示' in label and '叠衣' not in label and '熨烫' not in label)


def _ready_shots(project: dict) -> list[tuple[int, dict]]:
    out = []
    for i, s in enumerate(project.get('shots') or []):
        sel = s.get('selection') or {}
        if sel.get('status') == 'ready' and sel.get('asset'):
            out.append((i, s))
    return out


def _pick_display_shots(project: dict) -> list[tuple[int, dict]]:
    ready = _ready_shots(project)
    if not ready:
        return []
    displays = [(i, s) for i, s in ready if _is_display_shot(s)]
    picked = []
    seen_outfits = set()
    for i, s in displays:
        outfit = str(s.get('outfit') or '')
        if outfit and outfit in seen_outfits:
            continue
        if outfit:
            seen_outfits.add(outfit)
        picked.append((i, s))
        if len(picked) >= 2:
            break
    if not picked:
        picked.append(ready[0])
    if len(picked) == 1:
        first_aid = (picked[0][1].get('selection') or {}).get('asset_id')
        for i, s in displays + ready:
            aid = (s.get('selection') or {}).get('asset_id')
            if aid and aid != first_aid:
                picked.append((i, s))
                break
    return picked


def _brand_store(raw: str) -> str:
    s = str(raw or '').strip()
    if not s:
        return ''
    return s if s.lower().startswith('rare') else f'RaRe {s}'


def _default_badge(project: dict) -> str:
    store = _brand_store(project.get('store_name') or '')
    displays = [s for _, s in _pick_display_shots(project)]
    outfits = {str(s.get('outfit') or '') for _, s in _ready_shots(project) if s.get('outfit')}
    outfit_n = len(outfits) or (len(displays) if len(displays) > 1 else 0)
    if store and outfit_n >= 2:
        return f'{store} · {outfit_n}套穿搭实拍'
    if store:
        return f'{store} · 门店穿搭实拍'
    if outfit_n >= 2:
        return f'{outfit_n}套实体店实拍'
    return '实体店穿搭实拍'


def _curated_copy_presets(project: dict) -> list[dict]:
    """Curated, complete, boutique-editorial Chinese cover copy presets (never truncates sentences)."""
    text = f"{project.get('name') or ''} {project.get('script') or ''}"
    badge = _default_badge(project)

    if any(k in text for k in ('律师', '律所', '开庭', '法务')):
        return [
            dict(style='松弛杂志风', title='律政女孩的松弛通勤', title2='利落得体，绝不显老', subtitle='少买精搭有质感 · 见客户日常都从容', badge=badge),
            dict(style='高质感种草', title='告别沉闷老气通勤装', title2='这样穿体面又高级', subtitle='剪裁利落自带气场 · 律师姐姐的私服灵感', badge=badge),
            dict(style='极简轻奢风', title='不费力的高级通勤感', title2='简约耐看，越穿越值', subtitle='从日常到见客一套搞定 · 实拍质感穿搭', badge=badge),
        ]
    if any(k in text for k in ('旅游', '旅行', '度假', '拍照', '出游')):
        return [
            dict(style='松弛杂志风', title='旅行穿搭的高级松弛感', title2='自带氛围，怎么拍都出片', subtitle='一衣多穿不花哨 · 回城照样天天穿', badge=badge),
            dict(style='高质感种草', title='出去玩不用天天换整套', title2='精搭两套照样很惊艳', subtitle='舒服耐看又上镜 · 告别衣柜搭不出门', badge=badge),
            dict(style='极简轻奢风', title='轻装出行的高颜值衣橱', title2='有设计感却从不浮夸', subtitle='旅途与日常无缝切换 · 买回家真能穿', badge=badge),
        ]
    if any(k in text for k in ('老师', '教师', '讲台', '学校', '教学')):
        return [
            dict(style='松弛杂志风', title='气质女老师的日常穿搭', title2='温柔利落，越看越耐看', subtitle='告别沉闷显老气 · 讲台日常都体面', badge=badge),
            dict(style='高质感种草', title='女教师的高级感私服', title2='大方得体不刻板', subtitle='舒适有版型 · 每天出门不用纠结怎么搭', badge=badge),
            dict(style='极简轻奢风', title='书卷气与松弛感兼得', title2='简单耐看的高质感通勤', subtitle='精选实穿两套搭配 · 低调却很显品味', badge=badge),
        ]
    if any(k in text for k in ('宝妈', '带娃', '妈妈')):
        return [
            dict(style='松弛杂志风', title='宝妈的松弛质感穿搭', title2='舒服显瘦，出门不费心', subtitle='简约版型有气质 · 带娃聚会都体面', badge=badge),
            dict(style='高质感种草', title='拒绝邋遢与紧绷感', title2='穿出松弛高级的妈妈风', subtitle='实穿耐看又修饰身形 · 日常随便搭都好看', badge=badge),
            dict(style='极简轻奢风', title='轻熟女生的质感私服', title2='利落显瘦，越穿越顺眼', subtitle='少买几件穿好久 · 实体店实拍精选', badge=badge),
        ]
    if any(k in text for k in ('自媒体', '博主', '创业')):
        return [
            dict(style='松弛杂志风', title='质感博主的松弛私服', title2='简约高级，自带镜头感', subtitle='有特点不花哨 · 工作日常都能反复穿', badge=badge),
            dict(style='高质感种草', title='衣服不少却总搭不好？', title2='试试这套高质感搭配', subtitle='版型利落有氛围 · 随手一拍都很出片', badge=badge),
            dict(style='极简轻奢风', title='高级感从不做加法', title2='克制耐看的精致日常装', subtitle='一衣多搭更省心 · 实体店真实上身质感', badge=badge),
        ]
    if any(k in text for k in ('上班', '通勤', '职场', '白领')):
        return [
            dict(style='松弛杂志风', title='职场女生的质感通勤', title2='简雅高级，越穿越顺眼', subtitle='选对版型不踩雷 · 日常上班自带气场', badge=badge),
            dict(style='高质感种草', title='不显老的高级通勤穿法', title2='利落得体又有松弛感', subtitle='告别死板职业装 · 见客日常都能穿', badge=badge),
            dict(style='极简轻奢风', title='极简衣橱的长期主义', title2='质感耐看，怎么搭都对', subtitle='实拍精选通勤搭配 · 省心体面不过时', badge=badge),
        ]
    return [
        dict(style='松弛杂志风', title='实体店高质感穿搭实拍', title2='简单耐看，自带松弛感', subtitle='精选版型与面料 · 日常通勤都好穿', badge=badge),
        dict(style='高质感种草', title='高级感穿搭不用太用力', title2='选对版型怎么穿都好看', subtitle='一衣多搭更实穿 · 告别衣柜买完压箱底', badge=badge),
        dict(style='极简轻奢风', title='轻熟女生的极简衣橱', title2='克制有质感，越穿越值', subtitle='实拍搭配灵感 · 轻松穿出好品味', badge=badge),
    ]


def _default_titles(project: dict) -> tuple[str, str, str, str]:
    first = _curated_copy_presets(project)[0]
    return first['title'], first['title2'], first['subtitle'], first['badge']


def default_config(project: dict) -> dict:
    title, title2, subtitle, badge = _default_titles(project)
    picked = _pick_display_shots(project)
    shot_index = picked[0][0] if picked else 0
    offset_ms = 0
    if picked:
        sel = picked[0][1].get('selection') or {}
        span = max(0, int(sel.get('source_end_ms', 0)) - int(sel.get('source_start_ms', 0)))
        offset_ms = int(span * 0.55)
    return dict(
        template='magazine',
        ratio='9:16',
        title=title,
        title2=title2,
        subtitle=subtitle,
        badge=badge,
        source_mode='auto',
        shot_index=shot_index,
        offset_ms=offset_ms,
    )


def _crop_cover(img: Image.Image, target_w: int, target_h: int) -> Image.Image:
    img = ImageOps.exif_transpose(img).convert('RGB')
    fitted = ImageOps.fit(img, (target_w, target_h), method=Image.Resampling.LANCZOS, centering=(0.5, 0.45))
    fitted = ImageEnhance.Contrast(fitted).enhance(1.04)
    fitted = ImageEnhance.Color(fitted).enhance(1.05)
    return fitted


def _vertical_gradient(w: int, h: int, top_alpha: int, bottom_alpha: int, color=(18, 14, 12)) -> Image.Image:
    grad = Image.new('RGBA', (1, h))
    px = grad.load()
    denom = max(1, h - 1)
    for y in range(h):
        t = y / denom
        a = round(top_alpha + (bottom_alpha - top_alpha) * (t * t * (3 - 2 * t)))
        px[0, y] = (*color, max(0, min(255, a)))
    return grad.resize((w, h), Image.Resampling.BILINEAR)


def _placeholder_bg(w: int, h: int) -> Image.Image:
    img = Image.new('RGB', (w, h), (38, 34, 31))
    grad = _vertical_gradient(w, h, 0, 140, color=(15, 12, 10))
    return Image.alpha_composite(img.convert('RGBA'), grad).convert('RGB')


def _draw_pill(draw: ImageDraw.ImageDraw, cx_or_x: int, y: int, text: str, font, bg_rgba, fg_rgba,
               pad_x: int = 28, pad_y: int = 12, centered: bool = False, outline_rgba=None) -> tuple[int, int, int, int]:
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    pw, ph = tw + pad_x * 2, th + pad_y * 2
    x0 = (cx_or_x - pw // 2) if centered else cx_or_x
    y0 = y
    x1, y1 = x0 + pw, y0 + ph
    draw.rounded_rectangle((x0, y0, x1, y1), radius=ph // 2, fill=bg_rgba, outline=outline_rgba, width=2 if outline_rgba else 0)
    tx = x0 + pad_x - bbox[0]
    ty = y0 + pad_y - bbox[1]
    draw.text((tx, ty), text, font=font, fill=fg_rgba)
    return x0, y0, x1, y1


def _draw_shadow_text(draw: ImageDraw.ImageDraw, pos: tuple[int, int], text: str, font, fill,
                      shadow=(0, 0, 0, 165), offset=(0, 5), stroke_width=0, stroke_fill=None):
    x, y = pos
    if shadow:
        draw.text((x + offset[0], y + offset[1]), text, font=font, fill=shadow,
                  stroke_width=stroke_width, stroke_fill=shadow if stroke_width else None)
    draw.text((x, y), text, font=font, fill=fill, stroke_width=stroke_width, stroke_fill=stroke_fill)


def _render_magazine(bg: Image.Image, cfg: dict) -> Image.Image:
    w, h = bg.size
    canvas = bg.convert('RGBA')

    top_h = int(h * 0.24)
    bot_h = int(h * 0.56)
    canvas.alpha_composite(_vertical_gradient(w, top_h, 130, 0, (18, 14, 12)), (0, 0))
    canvas.alpha_composite(_vertical_gradient(w, bot_h, 0, 208, (18, 14, 12)), (0, h - bot_h))

    draw = ImageDraw.Draw(canvas)
    margin_x = 76
    max_tw = w - margin_x * 2 - 40

    badge = (cfg.get('badge') or '').strip()
    if badge:
        top_y = int(h * 0.072) if h >= 1800 else int(h * 0.052)
        b_font = _fit_font(draw, badge, 'serif_bold', max_tw - 36, 48, 32)
        bb = draw.textbbox((0, 0), badge, font=b_font)
        bh = max(36, bb[3] - bb[1])
        # Unified transparent luxury editorial badge: slim champagne-gold vertical bar + crisp large ivory serif text
        bar_w = 6
        bar_h = bh + 12
        draw.rounded_rectangle(
            (margin_x, top_y, margin_x + bar_w, top_y + bar_h),
            radius=3,
            fill=(240, 220, 192, 248),
        )
        _draw_shadow_text(
            draw,
            (margin_x + bar_w + 22 - bb[0], top_y + 4 - bb[1]),
            badge,
            b_font,
            fill=(252, 248, 240, 255),
            shadow=(0, 0, 0, 165),
            offset=(0, 4),
        )

    title = (cfg.get('title') or '').strip()
    title2 = (cfg.get('title2') or '').strip()
    subtitle = (cfg.get('subtitle') or '').strip()

    f_t1 = _fit_font(draw, title, 'serif_bold', max_tw, 92, 50) if title else None
    f_t2 = _fit_font(draw, title2, 'serif_bold', max_tw, 90, 50) if title2 else None
    f_sub = _fit_font(draw, subtitle, 'sans_reg', max_tw, 36, 24) if subtitle else None

    line_gap = 22
    sub_gap = 28
    total_h = 10 + 26
    h1 = (draw.textbbox((0, 0), title, font=f_t1)[3] - draw.textbbox((0, 0), title, font=f_t1)[1]) if title else 0
    h2 = (draw.textbbox((0, 0), title2, font=f_t2)[3] - draw.textbbox((0, 0), title2, font=f_t2)[1]) if title2 else 0
    hs = (draw.textbbox((0, 0), subtitle, font=f_sub)[3] - draw.textbbox((0, 0), subtitle, font=f_sub)[1]) if subtitle else 0
    if h1:
        total_h += h1
    if h2:
        total_h += (line_gap if h1 else 0) + h2
    if hs:
        total_h += sub_gap + hs

    # Place editorial cover headline cleanly at the lower golden ratio (0.618 * h)
    if h >= 1800:
        golden_y = int(h * 0.618 - total_h * 0.36)
        cur_y = max(int(h * 0.52), min(h - int(h * 0.22) - total_h, golden_y))
    else:
        golden_y = int(h * 0.618 - total_h * 0.26)
        cur_y = max(int(h * 0.48), min(h - int(h * 0.14) - total_h, golden_y))

    draw.rounded_rectangle((margin_x, cur_y, margin_x + 88, cur_y + 7), radius=4, fill=(242, 211, 152, 245))
    cur_y += 28

    if title and f_t1:
        b = draw.textbbox((0, 0), title, font=f_t1)
        _draw_shadow_text(draw, (margin_x - b[0], cur_y - b[1]), title, f_t1, fill=(255, 255, 255, 255), offset=(0, 6))
        cur_y += h1 + line_gap

    if title2 and f_t2:
        b = draw.textbbox((0, 0), title2, font=f_t2)
        _draw_shadow_text(draw, (margin_x - b[0], cur_y - b[1]), title2, f_t2, fill=(247, 223, 173, 255), offset=(0, 6))
        cur_y += h2

    if subtitle and f_sub:
        cur_y += sub_gap
        b = draw.textbbox((0, 0), subtitle, font=f_sub)
        _draw_shadow_text(draw, (margin_x - b[0], cur_y - b[1]), subtitle, f_sub, fill=(245, 242, 236, 232), offset=(0, 3))

    return canvas.convert('RGB')


def _render_douyin(bg: Image.Image, cfg: dict) -> Image.Image:
    w, h = bg.size
    canvas = bg.convert('RGBA')

    top_h = int(h * 0.42)
    bot_h = int(h * 0.16)
    canvas.alpha_composite(_vertical_gradient(w, top_h, 195, 0, (16, 14, 14)), (0, 0))
    canvas.alpha_composite(_vertical_gradient(w, bot_h, 0, 120, (16, 14, 14)), (0, h - bot_h))

    draw = ImageDraw.Draw(canvas)
    cx = w // 2
    max_tw = w - 140
    cur_y = int(h * 0.115) if h >= 1800 else int(h * 0.065)

    badge = (cfg.get('badge') or '').strip()
    if badge:
        b_font = _fit_font(draw, badge, 'sans_bold', max_tw, 32, 24)
        _, _, _, y1 = _draw_pill(
            draw, cx, cur_y, badge, b_font,
            bg_rgba=(20, 18, 16, 175),
            fg_rgba=(250, 244, 232, 255),
            pad_x=28, pad_y=11,
            centered=True,
            outline_rgba=(247, 217, 110, 210),
        )
        cur_y = y1 + 32

    title = (cfg.get('title') or '').strip()
    if title:
        f1 = _fit_font(draw, title, 'sans_bold', max_tw, 98, 52)
        b = draw.textbbox((0, 0), title, font=f1)
        tw, th = b[2] - b[0], b[3] - b[1]
        _draw_shadow_text(
            draw, (cx - tw // 2 - b[0], cur_y - b[1]), title, f1,
            fill=(255, 255, 255, 255),
            shadow=(0, 0, 0, 190),
            offset=(0, 6),
            stroke_width=4,
            stroke_fill=(24, 20, 18, 220),
        )
        cur_y += th + 28

    title2 = (cfg.get('title2') or '').strip()
    if title2:
        f2 = _fit_font(draw, title2, 'sans_bold', max_tw - 56, 86, 46)
        b = draw.textbbox((0, 0), title2, font=f2)
        tw, th = b[2] - b[0], b[3] - b[1]
        pad_x, pad_y = 36, 18
        rx0, ry0 = cx - tw // 2 - pad_x, cur_y
        rx1, ry1 = cx + tw // 2 + pad_x, cur_y + th + pad_y * 2
        draw.rounded_rectangle((rx0 + 4, ry0 + 6, rx1 + 4, ry1 + 6), radius=24, fill=(0, 0, 0, 115))
        draw.rounded_rectangle((rx0, ry0, rx1, ry1), radius=24, fill=(247, 217, 110, 250))
        draw.text((rx0 + pad_x - b[0], ry0 + pad_y - b[1]), title2, font=f2, fill=(26, 22, 18, 255))
        cur_y = ry1 + 24

    subtitle = (cfg.get('subtitle') or '').strip()
    if subtitle:
        fs = _fit_font(draw, subtitle, 'sans_bold', max_tw - 40, 34, 24)
        _draw_pill(
            draw, cx, cur_y, subtitle, fs,
            bg_rgba=(20, 18, 16, 160),
            fg_rgba=(255, 255, 255, 245),
            pad_x=26, pad_y=10,
            centered=True,
        )

    return canvas.convert('RGB')


def _render_collage(img1: Image.Image, img2: Image.Image | None, cfg: dict, target_w: int, target_h: int) -> Image.Image:
    gap = 10
    canvas = Image.new('RGBA', (target_w, target_h), (247, 243, 236, 255))
    second = img2 if img2 is not None else img1

    if target_h >= 1800:
        half_h = (target_h - gap) // 2
        p1 = _crop_cover(img1, target_w, half_h)
        p2 = _crop_cover(second, target_w, target_h - half_h - gap)
        canvas.paste(p1, (0, 0))
        canvas.paste(p2, (0, half_h + gap))
        seam_y = half_h + gap // 2
        tag1_pos = (48, int(target_h * 0.08))
        tag2_pos = (48, half_h + gap + 36)
    else:
        half_w = (target_w - gap) // 2
        p1 = _crop_cover(img1, half_w, target_h)
        p2 = _crop_cover(second, target_w - half_w - gap, target_h)
        canvas.paste(p1, (0, 0))
        canvas.paste(p2, (half_w + gap, 0))
        seam_y = int(target_h * 0.72)
        tag1_pos = (36, 42)
        tag2_pos = (half_w + gap + 36, 42)

    draw = ImageDraw.Draw(canvas)
    look_font = _load_font('sans_bold', 28)
    _draw_pill(draw, tag1_pos[0], tag1_pos[1], 'LOOK 01', look_font, (24, 20, 18, 175), (248, 243, 234, 255), pad_x=20, pad_y=8)
    _draw_pill(draw, tag2_pos[0], tag2_pos[1], 'LOOK 02', look_font, (24, 20, 18, 175), (248, 243, 234, 255), pad_x=20, pad_y=8)

    card_w = target_w - 110
    max_tw = card_w - 84
    title = (cfg.get('title') or '').strip()
    title2 = (cfg.get('title2') or '').strip()
    badge = (cfg.get('badge') or '').strip()
    subtitle = (cfg.get('subtitle') or '').strip()

    f_badge = _fit_font(draw, badge, 'sans_bold', max_tw, 30, 22) if badge else None
    f_t1 = _fit_font(draw, title, 'serif_bold', max_tw, 76, 44) if title else None
    f_t2 = _fit_font(draw, title2, 'serif_bold', max_tw, 72, 42) if title2 else None
    f_sub = _fit_font(draw, subtitle, 'sans_reg', max_tw, 30, 22) if subtitle else None

    def _th(txt, f):
        if not txt or not f:
            return 0
        b = draw.textbbox((0, 0), txt, font=f)
        return b[3] - b[1]

    blocks = []
    if badge and f_badge:
        blocks.append(('badge', badge, f_badge, _th(badge, f_badge)))
    if title and f_t1:
        blocks.append(('t1', title, f_t1, _th(title, f_t1)))
    if title2 and f_t2:
        blocks.append(('t2', title2, f_t2, _th(title2, f_t2)))
    if subtitle and f_sub:
        blocks.append(('sub', subtitle, f_sub, _th(subtitle, f_sub)))

    pad_v = 36
    gap_y = 18
    content_h = sum(b[3] for b in blocks) + gap_y * max(0, len(blocks) - 1)
    card_h = content_h + pad_v * 2
    cx = target_w // 2
    x0, x1 = cx - card_w // 2, cx + card_w // 2
    y0 = max(120, min(target_h - card_h - 120, seam_y - card_h // 2))
    y1 = y0 + card_h

    draw.rounded_rectangle((x0 + 6, y0 + 10, x1 + 6, y1 + 10), radius=28, fill=(0, 0, 0, 110))
    draw.rounded_rectangle((x0, y0, x1, y1), radius=28, fill=(24, 20, 18, 226), outline=(242, 211, 152, 210), width=3)

    cur_y = y0 + pad_v
    for kind, txt, f, th in blocks:
        b = draw.textbbox((0, 0), txt, font=f)
        tw = b[2] - b[0]
        color = {
            'badge': (242, 211, 152, 240),
            't1': (255, 255, 255, 255),
            't2': (247, 223, 173, 255),
            'sub': (235, 230, 222, 220),
        }[kind]
        draw.text((cx - tw // 2 - b[0], cur_y - b[1]), txt, font=f, fill=color)
        cur_y += th + gap_y

    return canvas.convert('RGB')


class VideoCovers:
    def __init__(self, projects):
        self.projects = projects
        self.store = projects.store
        self.root = projects.asset_root / 'covers'
        self.cache_dir = self.root / 'cache'
        self.upload_dir = self.root / 'uploads'
        self.frame_dir = self.root / 'frames'
        for d in (self.cache_dir, self.upload_dir, self.frame_dir):
            d.mkdir(parents=True, exist_ok=True)
        self._lock_guard = threading.Lock()
        self._key_locks: dict[str, threading.Lock] = {}
        with self.store.connect(True) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS video_project_covers (
                project_id TEXT PRIMARY KEY,
                config TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )''')

    def _key_lock(self, key: str) -> threading.Lock:
        with self._lock_guard:
            lk = self._key_locks.get(key)
            if lk is None:
                if len(self._key_locks) > 512:
                    self._key_locks.clear()
                lk = threading.Lock()
                self._key_locks[key] = lk
            return lk

    @staticmethod
    def _tmp_path(target: Path) -> Path:
        return target.with_name(f'{target.stem}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.part.jpg')

    @staticmethod
    def _valid_file(p: Path) -> bool:
        try:
            return p.is_file() and p.stat().st_size > 0
        except OSError:
            return False

    def _save_jpeg_atomic(self, img: Image.Image, dst: Path, *, quality: int = 92, optimize: bool = True):
        tmp = self._tmp_path(dst)
        try:
            with tmp.open('wb') as fh:
                img.save(fh, format='JPEG', quality=quality, optimize=optimize)
                fh.flush()
                os.fsync(fh.fileno())
            if not self._valid_file(tmp):
                raise ValueError('封面文件写入异常')
            tmp.replace(dst)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)

    def _upload_path(self, pid: str) -> Path:
        if not re.fullmatch(r'[0-9a-f]{32}', pid):
            raise LookupError('项目不存在')
        return self.upload_dir / f'{pid}.jpg'

    def _extract_frame(self, asset_path: Path, fingerprint: str, at_ms: int) -> Image.Image:
        at_ms = max(0, int(at_ms))
        key = hashlib.sha256(f'{fingerprint}:{at_ms}'.encode()).hexdigest()[:24]
        out = self.frame_dir / f'{key}.jpg'
        if not self._valid_file(out):
            with self._key_lock(f'frame:{key}'):
                if not self._valid_file(out):
                    tone = hdr_to_sdr(source_transfer(asset_path))
                    vf = (tone + 'scale=1080:-2:flags=bicubic') if tone else 'scale=1080:-2:flags=bicubic'
                    tmp = self._tmp_path(out)
                    try:
                        run([
                            binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
                            '-ss', f'{at_ms / 1000:.3f}', '-i', str(asset_path),
                            '-frames:v', '1', '-vf', vf, '-q:v', '2', str(tmp),
                        ], 60)
                        if not self._valid_file(tmp):
                            raise ValueError('抽帧失败，请尝试切换其他时间点')
                        with tmp.open('rb+') as fh:
                            os.fsync(fh.fileno())
                        tmp.replace(out)
                    finally:
                        if tmp.exists():
                            tmp.unlink(missing_ok=True)
        with Image.open(out) as im:
            return im.copy()

    def _saved_config(self, pid: str) -> dict | None:
        with self.store.connect() as db:
            row = db.execute('SELECT config FROM video_project_covers WHERE project_id=?', (pid,)).fetchone()
        return json.loads(row['config']) if row else None

    def get_config(self, pid: str) -> dict:
        project = self.projects.get(pid)
        defaults = default_config(project)
        saved = self._saved_config(pid) or {}
        cfg = dict(defaults)
        for k in ('template', 'ratio', 'title', 'title2', 'subtitle', 'badge', 'source_mode', 'shot_index', 'offset_ms'):
            if k in saved and saved[k] is not None:
                cfg[k] = saved[k]
        if cfg['template'] not in TEMPLATE_IDS:
            cfg['template'] = 'magazine'
        if cfg['ratio'] not in RATIOS:
            cfg['ratio'] = '9:16'
        if cfg['source_mode'] == 'upload' and not self._valid_file(self._upload_path(pid)):
            cfg['source_mode'] = 'auto'

        shots_meta = []
        for idx, s in enumerate(project.get('shots') or []):
            sel = s.get('selection') or {}
            asset = sel.get('asset') or {}
            if sel.get('status') != 'ready' or not asset:
                continue
            ss, se = int(sel.get('source_start_ms') or 0), int(sel.get('source_end_ms') or 0)
            shots_meta.append(dict(
                index=idx,
                label=s.get('label') or f'镜头 {idx + 1}',
                outfit=s.get('outfit') or '',
                phase=s.get('phase') or '',
                asset_name=asset.get('name') or '',
                source_start_ms=ss,
                source_end_ms=se,
                span_ms=max(0, se - ss),
            ))
        return dict(
            project_id=pid,
            project_name=project.get('name') or '',
            config=cfg,
            defaults=defaults,
            presets=_curated_copy_presets(project),
            has_upload=self._valid_file(self._upload_path(pid)),
            shots=shots_meta,
            templates=TEMPLATES,
            ratios=[dict(id='9:16', name='9:16 抖音竖屏'), dict(id='3:4', name='3:4 小红书')],
            cover_url=f'/api/video-projects/{pid}/cover',
            download_url=f'/api/video-projects/{pid}/cover?download=1',
        )

    def suggest_copy(self, pid: str) -> dict:
        """Generate 3 high-taste editorial cover copy options using the configured LLM (with curated fallback)."""
        project = self.projects.get(pid)
        badge = _default_badge(project)
        fallback = _curated_copy_presets(project)
        script = str(project.get('script') or '').strip()
        name = str(project.get('name') or '').strip()

        try:
            from app.shared.llm_settings import LLMSettings
            llm_db = self.projects.asset_root.parent / 'collections.db'
            llm = LLMSettings(llm_db)
            prompt = (
                '你是一位高端女装买手店的小红书/抖音视觉总监，擅长给穿搭口播视频写【高级感、松弛感、自然流畅】的封面标题。\n'
                '请根据下方视频主题与口播文案，**重新润色创作 3 组不同风格的封面文案**。\n'
                '严格要求：\n'
                '1. 严禁生硬照搬或截断原文案半句话！每一行都必须是完整、通顺、像杂志封面或头部博主一样有格调的中文。\n'
                '2. 避免土味营销词（不要用“惊呆了”“必买”“爆款”），突出松弛感、高级质感、人群代入与实穿氛围。\n'
                '3. 每组包含 5 个字段：\n'
                '   - style：风格标签（4-5字，如“松弛杂志风”“高质感种草”“极简轻奢风”）\n'
                '   - title：主标题（6-10字，完整有画面感）\n'
                '   - title2：高亮副标（6-10字，自然承接主标题，点出气质或解决方案）\n'
                '   - subtitle：底部氛围短句（10-16字，一句完整高级的话，可用“ · ”分隔两个完整短语）\n'
                f'   - badge：门店角标（默认建议“{badge}”，可微调但保持简洁不超过12字）\n'
                '4. 只输出合法 JSON 数组，不要输出任何额外解释或 markdown 代码块。\n\n'
                f'【项目名称】{name}\n'
                f'【口播文案】\n{script[:800]}'
            )
            raw = llm.chat(
                [{'role': 'user', 'content': prompt}],
                token_limit=600,
                stream=False,
            )
            m = re.search(r'\[[\s\S]*\]', raw or '')
            if m:
                parsed = json.loads(m.group(0))
                cleaned = []
                for item in parsed:
                    if not isinstance(item, dict):
                        continue
                    t1 = str(item.get('title') or '').strip()
                    t2 = str(item.get('title2') or '').strip()
                    sub = str(item.get('subtitle') or '').strip()
                    bd = str(item.get('badge') or badge).strip() or badge
                    st = str(item.get('style') or 'AI 推荐').strip()[:8]
                    if t1 and t2:
                        cleaned.append(dict(style=st, title=t1[:16], title2=t2[:16], subtitle=sub[:26], badge=bd[:18]))
                if cleaned:
                    return dict(source='llm', items=cleaned[:3])
        except Exception:
            pass

        return dict(source='preset', items=fallback)

    def save_config(self, pid: str, body: dict) -> dict:
        project = self.projects.get(pid)
        if body.get('reset'):
            with self.store.connect(True) as db:
                db.execute('DELETE FROM video_project_covers WHERE project_id=?', (pid,))
            return self.get_config(pid)

        current = self.get_config(pid)['config']
        template = str(body.get('template', current['template'])).strip()
        if template not in TEMPLATE_IDS:
            raise ValueError('封面模板无效')
        ratio = str(body.get('ratio', current['ratio'])).strip()
        if ratio not in RATIOS:
            raise ValueError('封面比例无效')
        source_mode = str(body.get('source_mode', current['source_mode'])).strip()
        if source_mode not in ('auto', 'shot', 'upload'):
            raise ValueError('底图模式无效')
        if source_mode == 'upload' and not self._valid_file(self._upload_path(pid)):
            raise ValueError('请先上传自定义封面底图')

        shots = project.get('shots') or []
        shot_index = int(body.get('shot_index', current.get('shot_index', 0)) or 0)
        if shots:
            shot_index = max(0, min(len(shots) - 1, shot_index))
        else:
            shot_index = 0
        offset_ms = max(0, int(body.get('offset_ms', current.get('offset_ms', 0)) or 0))

        cfg = dict(
            template=template,
            ratio=ratio,
            title=str(body.get('title', current['title']) or '').strip()[:24],
            title2=str(body.get('title2', current['title2']) or '').strip()[:24],
            subtitle=str(body.get('subtitle', current['subtitle']) or '').strip()[:36],
            badge=str(body.get('badge', current['badge']) or '').strip()[:26],
            source_mode=source_mode,
            shot_index=shot_index,
            offset_ms=offset_ms,
        )
        with self.store.connect(True) as db:
            db.execute(
                '''INSERT INTO video_project_covers(project_id, config, updated_at) VALUES(?,?,?)
                   ON CONFLICT(project_id) DO UPDATE SET config=excluded.config, updated_at=excluded.updated_at''',
                (pid, dumps(cfg), now()),
            )
        return self.get_config(pid)

    def save_upload(self, pid: str, raw: bytes) -> dict:
        self.projects.get(pid)
        if not raw or len(raw) > 15 * 1024 * 1024:
            raise ValueError('请上传不超过 15 MB 的图片文件')
        try:
            with Image.open(io.BytesIO(raw)) as im:
                im = ImageOps.exif_transpose(im).convert('RGB')
                im.thumbnail((2160, 2160), Image.Resampling.LANCZOS)
                out = self._upload_path(pid)
                self._save_jpeg_atomic(im, out, quality=93, optimize=True)
        except Exception:
            raise ValueError('无法识别图片格式，请上传 JPG / PNG / WebP 图片')
        return self.save_config(pid, dict(source_mode='upload'))

    def _resolve_sources(self, project: dict, cfg: dict) -> tuple[list[tuple[str, str, int]], list[Image.Image]]:
        pid = project['id']
        if cfg['source_mode'] == 'upload':
            up = self._upload_path(pid)
            if self._valid_file(up):
                st = up.stat()
                with Image.open(up) as im:
                    return [('upload', f'{st.st_size}:{st.st_mtime_ns}', 0)], [im.copy()]

        ready = _ready_shots(project)
        shots_all = project.get('shots') or []
        chosen_frames: list[tuple[dict, int]] = []

        if cfg['source_mode'] == 'shot' and 0 <= cfg['shot_index'] < len(shots_all):
            s = shots_all[cfg['shot_index']]
            sel = s.get('selection') or {}
            if sel.get('status') == 'ready' and sel.get('asset'):
                ss = int(sel.get('source_start_ms') or 0)
                se = int(sel.get('source_end_ms') or ss)
                at = min(max(ss, ss + int(cfg.get('offset_ms') or 0)), max(ss, se - 40))
                chosen_frames.append((s, at))

        if not chosen_frames:
            picked = _pick_display_shots(project)
            for _, s in picked:
                sel = s.get('selection') or {}
                ss = int(sel.get('source_start_ms') or 0)
                se = int(sel.get('source_end_ms') or ss)
                at = ss + int(max(0, se - ss) * 0.55)
                chosen_frames.append((s, at))

        if cfg['template'] == 'collage' and len(chosen_frames) == 1 and len(ready) > 1:
            first_aid = (chosen_frames[0][0].get('selection') or {}).get('asset_id')
            for _, s in _pick_display_shots(project) + ready:
                sel = s.get('selection') or {}
                if sel.get('asset_id') != first_aid:
                    ss = int(sel.get('source_start_ms') or 0)
                    se = int(sel.get('source_end_ms') or ss)
                    chosen_frames.append((s, ss + int(max(0, se - ss) * 0.55)))
                    break

        ident, imgs = [], []
        for s, at in chosen_frames[:2]:
            sel = s['selection']
            asset = sel['asset']
            fp = asset.get('fingerprint') or asset['id']
            ident.append(('frame', fp, at))
            try:
                path = self.projects.asset_path(asset['path'])
                imgs.append(self._extract_frame(path, fp, at))
            except Exception:
                pass
        return ident, imgs

    def render(self, pid: str, *, thumb: bool = False) -> tuple[Path, str]:
        project = self.projects.get(pid)
        info = self.get_config(pid)
        cfg = info['config']
        w, h = RATIOS[cfg['ratio']]

        shots_all = project.get('shots') or []
        key_sources = []
        if cfg['source_mode'] == 'upload' and self._valid_file(self._upload_path(pid)):
            st = self._upload_path(pid).stat()
            key_sources.append(('upload', st.st_size, st.st_mtime_ns))
        elif cfg['source_mode'] == 'shot' and 0 <= cfg['shot_index'] < len(shots_all):
            s = shots_all[cfg['shot_index']]
            sel = s.get('selection') or {}
            if sel.get('status') == 'ready' and sel.get('asset'):
                key_sources.append(('shot', sel['asset'].get('fingerprint') or sel['asset']['id'],
                                    sel.get('source_start_ms'), sel.get('source_end_ms'), cfg.get('offset_ms')))
        if not key_sources:
            for _, s in _pick_display_shots(project)[:2]:
                sel = s['selection']
                key_sources.append(('auto', sel['asset'].get('fingerprint') or sel['asset']['id'],
                                    sel.get('source_start_ms'), sel.get('source_end_ms')))

        cache_payload = [RENDER_VERSION, cfg, key_sources]
        digest = hashlib.sha256(json.dumps(cache_payload, ensure_ascii=False).encode('utf-8')).hexdigest()[:32]
        full_path = self.cache_dir / f'{digest}.jpg'
        thumb_path = self.cache_dir / f'{digest}-thumb.jpg'

        if not self._valid_file(full_path):
            with self._key_lock(f'cover:{digest}'):
                if not self._valid_file(full_path):
                    _, imgs = self._resolve_sources(project, cfg)
                    if cfg['template'] == 'collage':
                        img1 = imgs[0] if imgs else _placeholder_bg(w, h)
                        img2 = imgs[1] if len(imgs) > 1 else None
                        rendered = _render_collage(img1, img2, cfg, w, h)
                    else:
                        bg = _crop_cover(imgs[0], w, h) if imgs else _placeholder_bg(w, h)
                        rendered = _render_douyin(bg, cfg) if cfg['template'] == 'douyin' else _render_magazine(bg, cfg)
                    self._save_jpeg_atomic(rendered, full_path, quality=92, optimize=True)

        if thumb:
            if not self._valid_file(thumb_path):
                with self._key_lock(f'cover-thumb:{digest}'):
                    if not self._valid_file(thumb_path):
                        with Image.open(full_path) as im:
                            tw = 240
                            th = max(1, round(im.height * tw / im.width))
                            sm = im.resize((tw, th), Image.Resampling.LANCZOS)
                            self._save_jpeg_atomic(sm, thumb_path, quality=84, optimize=True)
            target = thumb_path
        else:
            target = full_path

        label = _safe_label(project.get('name') or '', 20)
        stamp = _cn_stamp(project.get('updated_at'))
        dl_name = f'封面_{label}_{cfg["ratio"].replace(":", "x")}_{stamp}.jpg'
        return target, dl_name

    def render_for_canvas(self, pid: str, width: int, height: int, thumb: bool = False) -> Path:
        """Render the project's confirmed cover natively at the exact video canvas (width x height)."""
        project = self.projects.get(pid)
        info = self.get_config(pid)
        cfg = dict(info['config'])
        w, h = int(width), int(height)

        shots_all = project.get('shots') or []
        key_sources = []
        if cfg['source_mode'] == 'upload' and self._valid_file(self._upload_path(pid)):
            st = self._upload_path(pid).stat()
            key_sources.append(('upload', st.st_size, st.st_mtime_ns))
        elif cfg['source_mode'] == 'shot' and 0 <= cfg['shot_index'] < len(shots_all):
            s = shots_all[cfg['shot_index']]
            sel = s.get('selection') or {}
            if sel.get('status') == 'ready' and sel.get('asset'):
                key_sources.append(('shot', sel['asset'].get('fingerprint') or sel['asset']['id'],
                                    sel.get('source_start_ms'), sel.get('source_end_ms'), cfg.get('offset_ms')))
        if not key_sources:
            for _, s in _pick_display_shots(project)[:2]:
                sel = s['selection']
                key_sources.append(('auto', sel['asset'].get('fingerprint') or sel['asset']['id'],
                                    sel.get('source_start_ms'), sel.get('source_end_ms')))

        cache_payload = [RENDER_VERSION, 'canvas', w, h, cfg, key_sources]
        digest = hashlib.sha256(json.dumps(cache_payload, ensure_ascii=False).encode('utf-8')).hexdigest()[:32]
        out_path = self.cache_dir / f'{digest}-{w}x{h}.jpg'
        if not self._valid_file(out_path):
            with self._key_lock(f'canvas:{digest}:{w}x{h}'):
                if not self._valid_file(out_path):
                    _, imgs = self._resolve_sources(project, cfg)
                    if cfg['template'] == 'collage':
                        img1 = imgs[0] if imgs else _placeholder_bg(w, h)
                        img2 = imgs[1] if len(imgs) > 1 else None
                        rendered = _render_collage(img1, img2, cfg, w, h)
                    else:
                        bg = _crop_cover(imgs[0], w, h) if imgs else _placeholder_bg(w, h)
                        rendered = _render_douyin(bg, cfg) if cfg['template'] == 'douyin' else _render_magazine(bg, cfg)
                    self._save_jpeg_atomic(rendered, out_path, quality=94, optimize=True)
        if not thumb:
            return out_path
        thumb_path = self.cache_dir / f'{digest}-{w}x{h}-thumb.jpg'
        if not self._valid_file(thumb_path):
            with self._key_lock(f'canvas-thumb:{digest}:{w}x{h}'):
                if not self._valid_file(thumb_path):
                    with Image.open(out_path) as im:
                        tw = 360
                        th = max(1, round(im.height * tw / max(1, im.width)))
                        t_im = im.resize((tw, th), Image.Resampling.LANCZOS)
                        self._save_jpeg_atomic(t_im, thumb_path, quality=86, optimize=True)
        return thumb_path
