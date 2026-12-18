"""Blogger Explainer Asset Library (`讲解素材库`) & AI Smart Rough-Cut Module (`博主讲解`).

Provides:
1. 讲解素材库 (`/blogger-library`): store/date directory-backed catalog (ignoring `示例*`
   template folders), upload/folder import, GPU Qwen3-ASR + ForcedAligner character-level
   transcription, FFmpeg silence detection, talking-head vs B-roll classification,
   HDR-to-SDR preview proxy generation, and batch/single project launch.
2. 博主讲解 (`/blogger-explainer`): single-video & multi-video batch merge rough-cut
   workbench that orders multi-clip batches by narrative sequence (开场+第一套 -> 第二套 -> 第三套),
   removes semantic/prefix retakes, off-camera chatter, verbal fillers, and dead pauses,
   and renders polished deliverables with:
   - Upper-center (eyeline-anchored) 1.00x <-> 1.06x micro-zoom jump cuts
   - Smooth cross-clip transitions & HDR-to-SDR tone mapping
   - Studio vocal EQ + -16 LUFS loudness + 22ms cosine anti-pop fades
   - Auto-ducked AEVUM AURORA signature store BGM
   - Video Creation-style Cover Studio (magazine/douyin/collage, 0.45s hold + 0.35s curtain reveal)
   - Video Creation-style single-line editorial subtitles + boutique LOOK 01/02/03 chapter pills
   - One-click 导出到剪映 (Jianying Pro) portable draft ZIP.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from app.media.qwen_asr_client import QwenASRError, client_for
from app.media.transcription_engine import convert_audio
from app.paths import PROJECT_ROOT, frontend_file
from app.production import production_media as media
from app.production.production_api import serve_file
from app.production.production_store import dumps, now, uid
from app.production.production_stores import STORES, ensure_store
from app.shared.network_access import same_origin_request
from app.shared.subtitle_fonts import subtitle_filter
from app.video import video_captions as captions
from app.video import video_narration as voice
from app.video import video_subtitle_style as sub_style_mod
from app.video.blogger_cover import BloggerCovers
from app.video.video_export import _cn_stamp, _safe_label, hdr_to_sdr, source_transfer

ROOT = PROJECT_ROOT / 'data/blogger_library'
ORIGINALS = ROOT / 'originals'
CACHE = ROOT / 'cache'
EXPORTS = ROOT / 'exports'
BGM_DIR = PROJECT_ROOT / 'data/production/blogger_bgm'
DATABASE = ROOT / 'index.sqlite'
EXT = {'.mov', '.mp4', '.m4v', '.webm', '.mkv'}
PREFIX = '/api/blogger/'

BGM_LABELS = {
    '00_轻奢法式钢琴萨克斯.wav': '轻奢法式钢琴萨克斯（默认推荐）',
    '01_AEVUM_AURORA_温暖木吉他.wav': 'AEVUM AURORA · 温暖法式木吉他提琴（推荐）',
    '02_AEVUM_AURORA_轻快店铺风.wav': 'AEVUM AURORA · 轻快买手店节奏',
}

scan_lock = threading.Lock()
media_lock = threading.RLock()
asr_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='blogger-asr')
export_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='blogger-export')
asr_queued: set[str] = set()
asr_queue_lock = threading.Lock()

PURE_FILLER_RE = re.compile(
    r'^[\s，。！？、,.!?…~～]*'
    r'(?:嗯+|啊+|呃+|额+|哦+|唉+|哼+|哈+|喂+|那个+|这个+|就是说|就是|然后呢|然后|对吧|对的|对呀|好吧|好嘞|行吧|'
    r'等一下|等会|稍等|重来|重新来|再来一遍|再说一遍|刚才卡了|卡住了|忘词了|拍到了吗|开始了没|准备好了吗|可以了吗|看下毛|看一下毛)'
    r'(?:[\s，。！？、,.!?…~～]*(?:嗯+|啊+|呃+|额+|哦+|那个+|就是|然后|对吧|重来|再来一遍))*'
    r'[\s，。！？、,.!?…~～]*$'
)
DIRECTOR_CHATTER_RE = re.compile(
    r'重来一遍|重新来一遍|再来一遍|重新录|重拍|刚才卡了|说错了重来|忘词了|拍到了吗|录上了吗|开始了吗|准备好了吗|剪掉|这段不要|看下毛'
)
OFF_CAMERA_CUSTOMER_RE = re.compile(
    r'妈妈你看|给家长选|你试试这件|多少钱这件|结一下账|扫码付'
)
LEADING_FILLER_RE = re.compile(r'^(?:(?:嗯+|啊+|呃+|额+|哦+|那个|就是说|然后呢)[，,、\s]+)+')
PUNCT_RE = re.compile(r'[\s，。！？、,.!?；;：:…“”"\'（）()\-~～]+')
CLAUSE_END_RE = re.compile(r'[，。！？；：、,.!?;:…]$')
FASHION_KEYWORDS_RE = re.compile(
    r'第一套|第二套|第三套|第四套|这套|这一套|整套|上衣|外套|大衣|毛衣|羽绒|马甲|开衫|裤|裙|内搭|面料|羊毛|羊绒|版型|显瘦|梨形|老钱|通勤|休闲|姐妹|上身|保暖|修饰|颜色|配色|尺码|一手长'
)

DETAIL_RULES = [
    (re.compile(r'双排扣.{0,8}小立领|小立领.{0,8}双排扣'), 'collar', '双排扣小立领'),
    (re.compile(r'拼接.{0,8}水貂|拼.{0,8}水貂|水貂毛'), 'collar', '水貂毛拼接细节'),
    (re.compile(r'狐狸毛毛领|山羊绒.{0,5}毛领|毛领.{0,5}山羊绒|大毛领|毛领'), 'collar', '丰盈质感毛领'),
    (re.compile(r'鸡心领|V领|v领'), 'collar', '精致领口线条'),
    (re.compile(r'镂空.{0,4}蕾丝|蕾丝.{0,4}镂空|肩部.{0,6}蕾丝|蕾丝'), 'collar', '镂空蕾丝肌理'),
    (re.compile(r'露肩|斜肩|一字肩|肩部.{0,4}设计|垫肩'), 'collar', '精致肩颈剪裁'),
    (re.compile(r'小熊猫|巧克力色.{0,8}图案|可爱.{0,4}图案|提花|提花纹'), 'chest', '立体提花图案'),
    (re.compile(r'桑蚕丝|真丝|刺绣|重工'), 'chest', '桑蚕丝重工刺绣'),
    (re.compile(r'扎花印染|扎花|扎染|印染|印花'), 'chest', '重工扎花印染'),
    (re.compile(r'麦穗.{0,3}形状|麦穗|绞花|麻花'), 'chest', '立体编织肌理'),
    (re.compile(r'盘扣|中式扣|小对襟|对襟'), 'chest', '新中式盘扣对襟'),
    (re.compile(r'小开襟|开襟|门襟'), 'chest', '精致门襟设计'),
    (re.compile(r'双排扣|单排扣|牛角扣|金属扣|扣子|纽扣|拉链'), 'chest', '精致五金扣饰'),
    (re.compile(r'小立领|立领.{0,4}设计|立起来穿'), 'collar', '利落小立领设计'),
    (re.compile(r'连帽.{0,4}设计|大帽子|连帽'), 'collar', '减龄连帽设计'),
    (re.compile(r'小高领|半高领|堆堆领|翻领|娃娃领|领口'), 'collar', '精致领口细节'),
    (re.compile(r'全抽[刀到]|抽刀'), 'fabric', '全抽刀显瘦工艺'),
    (re.compile(r'轻薄皮板|皮板.{0,4}薄|毛量.{0,4}光泽|毛感.{0,5}(?:足|好|顺|密)|狐狸毛'), 'fabric', '丰盈光泽毛感'),
    (re.compile(r'横排.{0,4}效果|竖坑条|束空调|坑条|罗纹'), 'fabric', '显瘦肌理织纹'),
    (re.compile(r'蝙蝠袖|泡泡袖|灯笼袖|喇叭袖|插肩袖|袖口'), 'sleeve', '精致袖型袖口'),
    (re.compile(r'花纱.{0,4}面料|花纱|粗花呢|人字纹|斜纹'), 'fabric', '质感花纱肌理'),
    (re.compile(r'小拉毛|拉毛.{0,5}设计|拉毛拉的|拉毛'), 'fabric', '软糯拉毛质感'),
    (re.compile(r'小磨毛|一点点磨毛|磨毛.{0,5}设计|磨毛|加绒|内里.{0,4}(?:绒|毛)|德绒'), 'fabric', '内里亲肤磨毛'),
    (re.compile(r'填充.{0,5}(?:鸭绒|鹅绒)|九零绒|鹅绒|白鸭绒'), 'fabric', '轻盈饱满充绒'),
    (re.compile(r'羊毛混纺|纯羊毛|山羊绒|羊绒|双面呢|澳毛|美利奴|马海毛|羊驼毛|安哥拉'), 'fabric', '奢软羊毛绒面料'),
    (re.compile(r'侧缝线|中缝线|压褶|小收褶|收褶.{0,4}设计|百褶'), 'waist', '立体收褶剪裁'),
    (re.compile(r'小开叉|开叉|两穿|下摆|脚口|裤脚'), 'hem', '精致开叉下摆'),
    (re.compile(r'半腰头|松紧腰|高腰.{0,4}设计|腰头|抽绳|腰带'), 'waist', '高包容腰头设计'),
    (re.compile(r'口袋|暗袋|贴袋|插袋'), 'waist', '实用细节口袋'),
    (re.compile(r'拼接|拼色|撞色|包边|走线|手工'), 'fabric', '精致拼接工艺'),
    (re.compile(r'看一下.{0,6}细节|看下.{0,6}细节|看.{0,4}细节|背面|后面做|里面做'), 'chest', '单品细节特写'),
]
DEICTIC_DETAIL_RE = re.compile(r'你看(?:这|它)|这边做|这里做|里面(?:是|做)|后面(?:是|做)|背面|翻过来|摸起来|摸着|近看|细节')

DEFAULT_OPTIONS = {
    'max_pause_ms': 220,
    'remove_duplicates': True,
    'remove_fillers': True,
    'trim_pauses': True,
    'micro_zoom': True,
    'detail_zoom_enabled': True,
    'detail_zoom_scale': 1.36,
    'chapter_badges': True,
    'subtitles_enabled': True,
    'subtitle_style': dict(sub_style_mod.DEFAULT),
    'denoise_enabled': True,
    'bgm_enabled': True,
    'bgm_track': '00_轻奢法式钢琴萨克斯.wav',
    'cover_enabled': True,
    'auto_order_clips': True,
    'playback_speed': 1.0,
}


def _ensure_columns(db: sqlite3.Connection, table: str, additions: list[tuple[str, str]]):
    existing = {r[1] for r in db.execute(f'PRAGMA table_info({table})').fetchall()}
    for col, ddl in additions:
        if col not in existing:
            db.execute(f'ALTER TABLE {table} ADD COLUMN {col} {ddl}')


def connect():
    ROOT.mkdir(parents=True, exist_ok=True)
    ORIGINALS.mkdir(parents=True, exist_ok=True)
    CACHE.mkdir(parents=True, exist_ok=True)
    EXPORTS.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DATABASE, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute(
        """CREATE TABLE IF NOT EXISTS assets (
            id TEXT PRIMARY KEY,
            rel TEXT UNIQUE NOT NULL,
            store TEXT NOT NULL,
            shoot_date TEXT NOT NULL,
            name TEXT NOT NULL,
            hash TEXT NOT NULL DEFAULT '',
            duration_ms INTEGER NOT NULL DEFAULT 0,
            width INTEGER NOT NULL DEFAULT 0,
            height INTEGER NOT NULL DEFAULT 0,
            orientation TEXT NOT NULL DEFAULT 'portrait',
            media_json TEXT NOT NULL DEFAULT '{}',
            transcript_status TEXT NOT NULL DEFAULT 'pending',
            transcript_error TEXT NOT NULL DEFAULT '',
            transcript_json TEXT NOT NULL DEFAULT '[]',
            silences_json TEXT NOT NULL DEFAULT '[]',
            units_json TEXT NOT NULL DEFAULT '[]',
            clip_kind TEXT NOT NULL DEFAULT 'talking',
            summary_json TEXT NOT NULL DEFAULT '{}',
            mirror_fix INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )"""
    )
    _ensure_columns(
        db,
        'assets',
        [
            ('units_json', "TEXT NOT NULL DEFAULT '[]'"),
            ('clip_kind', "TEXT NOT NULL DEFAULT 'talking'"),
            ('summary_json', "TEXT NOT NULL DEFAULT '{}'"),
            ('mirror_fix', 'INTEGER NOT NULL DEFAULT 1'),
        ],
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS projects (
            id TEXT PRIMARY KEY,
            asset_id TEXT NOT NULL,
            asset_ids_json TEXT NOT NULL DEFAULT '[]',
            name TEXT NOT NULL,
            store TEXT NOT NULL DEFAULT '',
            shoot_date TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'ready',
            options_json TEXT NOT NULL DEFAULT '{}',
            segments_json TEXT NOT NULL DEFAULT '[]',
            stats_json TEXT NOT NULL DEFAULT '{}',
            export_status TEXT NOT NULL DEFAULT 'idle',
            export_progress INTEGER NOT NULL DEFAULT 0,
            export_stage TEXT NOT NULL DEFAULT '',
            export_error TEXT NOT NULL DEFAULT '',
            export_file TEXT NOT NULL DEFAULT '',
            export_size INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )"""
    )
    _ensure_columns(
        db,
        'projects',
        [
            ('asset_ids_json', "TEXT NOT NULL DEFAULT '[]'"),
        ],
    )
    return db


def list_bgm_tracks() -> list[dict]:
    items = []
    if BGM_DIR.is_dir():
        for p in sorted(BGM_DIR.iterdir()):
            if p.is_file() and p.suffix.lower() in ('.wav', '.mp3', '.m4a', '.flac', '.aac'):
                items.append(
                    dict(
                        id=p.name,
                        name=BGM_LABELS.get(p.name) or p.stem.replace('_', ' '),
                    )
                )
    return items


def _resolve_bgm_path(track_name: str | None) -> Path | None:
    if BGM_DIR.is_dir():
        if track_name:
            cand = BGM_DIR / Path(track_name).name
            if cand.is_file():
                return cand
        for p in sorted(BGM_DIR.iterdir()):
            if p.is_file() and p.suffix.lower() in ('.wav', '.mp3', '.m4a', '.flac', '.aac'):
                return p
    return voice.background_track(PROJECT_ROOT / 'data/bgm')


def _is_template_part(part: str) -> bool:
    p = part.strip().lower()
    return p.startswith('示例') or p.startswith('example') or p.startswith('.')


def _parse_rel(rel: str):
    parts = [p.strip() for p in rel.replace('\\', '/').split('/') if p.strip()]
    if any(_is_template_part(p) for p in parts):
        raise ValueError('示例模板目录无需导入')
    if len(parts) < 2:
        raise ValueError('目录格式应为：门店/拍摄日期/视频文件（或 门店/视频文件）')
    if len(parts) == 2:
        store, filename = parts
        shoot_date = '未分组'
    else:
        store = parts[0]
        shoot_date = parts[1]
        filename = parts[-1]
    if Path(filename).suffix.lower() not in EXT:
        raise ValueError('仅支持 .mov / .mp4 / .m4v / .mkv / .webm 视频文件')
    return store, shoot_date, filename


def _asset_dict(row, include_transcript=False):
    m = json.loads(row['media_json'] or '{}')
    segs = json.loads(row['transcript_json'] or '[]')
    silences = json.loads(row['silences_json'] or '[]')
    summary = json.loads((row['summary_json'] if 'summary_json' in row.keys() else '') or '{}')
    clip_kind = (row['clip_kind'] if 'clip_kind' in row.keys() else 'talking') or 'talking'
    d = dict(
        id=row['id'],
        relative=row['rel'],
        store=row['store'],
        shoot_date=row['shoot_date'],
        name=row['name'],
        hash=row['hash'],
        duration_ms=int(row['duration_ms'] or 0),
        duration=round(int(row['duration_ms'] or 0) / 1000.0, 2),
        width=int(row['width'] or 0),
        height=int(row['height'] or 0),
        orientation=row['orientation'] or 'portrait',
        mirror_fix=bool(row['mirror_fix']) if 'mirror_fix' in row.keys() else True,
        has_audio=bool(m.get('has_audio', True)),
        clip_kind=clip_kind,
        clip_label=summary.get('clip_label') or ('细节特写' if clip_kind == 'broll' else '博主出镜讲解'),
        outfit_markers=summary.get('outfit_markers') or [],
        transcript_status=row['transcript_status'],
        transcript_error=row['transcript_error'] or '',
        segment_count=len(segs),
        silence_count=len(silences),
        preview_text=' '.join(s.get('text', '') for s in segs[:6])[:160],
        cover_url=f'{PREFIX}cover/{row["id"]}',
        preview_url=f'{PREFIX}preview/{row["id"]}',
        created_at=row['created_at'],
        updated_at=row['updated_at'],
    )
    if include_transcript:
        d['segments'] = segs
        d['silences'] = silences
        d['media'] = m
        d['summary'] = summary
    return d


def _project_asset_ids(prow) -> list[str]:
    raw = prow['asset_ids_json'] if 'asset_ids_json' in prow.keys() else '[]'
    try:
        ids = [str(x) for x in json.loads(raw or '[]') if x]
    except Exception:
        ids = []
    if not ids and prow['asset_id']:
        ids = [prow['asset_id']]
    return ids


def _clamp_playback_speed(val) -> float:
    try:
        sp = float(val)
    except (TypeError, ValueError):
        return 1.0
    if not (sp == sp):  # NaN guard
        return 1.0
    sp = max(0.5, min(2.5, sp))
    return round(sp, 2)


def _atempo_chain(speed: float) -> str:
    """Build valid FFmpeg pitch-preserving atempo filter chain for speeds in [0.5, 2.5]."""
    sp = _clamp_playback_speed(speed)
    if sp <= 2.0:
        return f'atempo={sp:.4f}'
    return f'atempo=2.0,atempo={sp / 2.0:.4f}'


def _normalize_options(raw_opts: dict | None) -> dict:
    opts = {**DEFAULT_OPTIONS, **(raw_opts or {})}
    opts['playback_speed'] = _clamp_playback_speed(opts.get('playback_speed', 1.0))
    try:
        opts['subtitle_style'] = sub_style_mod.validate(opts.get('subtitle_style') or sub_style_mod.DEFAULT)
    except Exception:
        opts['subtitle_style'] = dict(sub_style_mod.DEFAULT)
    return opts


def _project_dict(row, asset_map: dict | None = None):
    opts = _normalize_options(json.loads(row['options_json'] or '{}'))
    segs = json.loads(row['segments_json'] or '[]')
    stats = json.loads(row['stats_json'] or '{}')
    aids = _project_asset_ids(row)
    assets_list = []
    if asset_map is not None:
        for aid in aids:
            ar = asset_map.get(aid)
            if ar is not None:
                assets_list.append(_asset_dict(ar, include_transcript=False))
    d = dict(
        id=row['id'],
        asset_id=aids[0] if aids else row['asset_id'],
        asset_ids=aids,
        is_multi_clip=len(aids) > 1,
        clip_source_count=len(aids),
        name=row['name'],
        store=row['store'],
        shoot_date=row['shoot_date'],
        status=row['status'],
        options=opts,
        segments=segs,
        stats=stats,
        export_status=row['export_status'],
        export_progress=int(row['export_progress'] or 0),
        export_stage=row['export_stage'] or '',
        export_error=row['export_error'] or '',
        export_size=int(row['export_size'] or 0),
        download_url=f'{PREFIX}projects/{row["id"]}/download' if row['export_status'] == 'done' and row['export_file'] else '',
        jianying_url=f'{PREFIX}projects/{row["id"]}/jianying',
        cover_thumb_url=f'{PREFIX}projects/{row["id"]}/cover?canvas=1&thumb=1',
        created_at=row['created_at'],
        updated_at=row['updated_at'],
    )
    if assets_list:
        d['assets'] = assets_list
        d['asset'] = assets_list[0]
        d['mirror_fix'] = all(bool(a.get('mirror_fix', True)) for a in assets_list)
    else:
        d['mirror_fix'] = True
    return d


def get_project_dict(pid: str) -> dict:
    with closing(connect()) as db:
        prow = db.execute('SELECT * FROM projects WHERE id=?', (pid,)).fetchone()
        if not prow:
            raise LookupError('精剪工程不存在')
        aids = _project_asset_ids(prow)
        amap = {}
        if aids:
            qmarks = ','.join('?' for _ in aids)
            for r in db.execute(f'SELECT * FROM assets WHERE id IN ({qmarks})', tuple(aids)).fetchall():
                amap[r['id']] = r
        return _project_dict(prow, amap)


COVERS = BloggerCovers(connect, get_project_dict, ORIGINALS, ROOT)


def _make_sdr_cover(source: Path, target: Path):
    tone = hdr_to_sdr(source_transfer(source))
    vf = f"{tone}{media.fit_filter(540, 720)}" if tone else media.fit_filter(540, 720)
    tmp = target.with_suffix('.part.jpg')
    try:
        media.run(
            [
                media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
                '-ss', '0.5', '-i', str(source),
                '-frames:v', '1', '-vf', vf, '-q:v', '3', str(tmp),
            ],
            60,
        )
        if tmp.is_file() and tmp.stat().st_size > 0:
            tmp.replace(target)
        else:
            media.cover(source, target)
    except Exception:
        media.cover(source, target)
    finally:
        tmp.unlink(missing_ok=True)


def set_asset_mirror(aid: str, mirror_fix: bool) -> dict:
    val = 1 if mirror_fix else 0
    with closing(connect()) as db:
        row = db.execute('SELECT * FROM assets WHERE id=?', (aid,)).fetchone()
        if not row:
            raise LookupError('素材不存在')
        db.execute('UPDATE assets SET mirror_fix=?, updated_at=? WHERE id=?', (val, now(), aid))
        db.commit()
        updated = db.execute('SELECT * FROM assets WHERE id=?', (aid,)).fetchone()
    return _asset_dict(updated, include_transcript=True)


def set_project_mirror(pid: str, mirror_fix: bool) -> dict:
    val = 1 if mirror_fix else 0
    with closing(connect()) as db:
        prow = db.execute('SELECT * FROM projects WHERE id=?', (pid,)).fetchone()
        if not prow:
            raise LookupError('精剪任务不存在')
        aids = _project_asset_ids(prow)
        ts = now()
        for aid in aids:
            db.execute('UPDATE assets SET mirror_fix=?, updated_at=? WHERE id=?', (val, ts, aid))
        db.execute('UPDATE projects SET updated_at=? WHERE id=?', (ts, pid))
        db.commit()
    return get_project_dict(pid)


def ensure_preview(asset_row) -> Path:
    source = ORIGINALS / asset_row['rel']
    if not source.exists():
        raise FileNotFoundError('原片文件不存在')
    m = json.loads(asset_row['media_json'] or '{}')
    tone = hdr_to_sdr(source_transfer(source))
    if source.suffix.lower() == '.mp4' and m.get('codec') == 'h264' and not tone:
        return source
    digest = asset_row['hash'] or asset_row['id']
    target = CACHE / f'{digest}-sdr.mp4'
    with media_lock:
        if not target.exists():
            tmp = target.with_suffix('.partial.mp4')
            vf = f"{tone}{media.fit_filter(960, 960)}" if tone else media.fit_filter(960, 960)
            media.run(
                [
                    media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-y', '-i', str(source),
                    '-map', '0:v:0', '-map', '0:a:0?',
                    '-vf', vf,
                    '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '22', '-pix_fmt', 'yuv420p',
                    '-c:a', 'aac', '-b:a', '128k', '-ac', '2', '-ar', '48000',
                    '-threads', '2', '-movflags', '+faststart', str(tmp),
                ],
                7200,
            )
            tmp.replace(target)
    return target


def detect_silences(wav_path: Path, noise_db: str = '-32dB', min_dur: float = 0.32):
    """Run FFmpeg silencedetect on mono 16kHz WAV and return list of [start_ms, end_ms]."""
    cmd = [
        media.binary('ffmpeg'), '-nostdin', '-hide_banner', '-i', str(wav_path),
        '-af', f'silencedetect=noise={noise_db}:d={min_dur:.2f}',
        '-f', 'null', '-',
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=600)
    silences = []
    cur_start = None
    for line in (proc.stderr or '').splitlines():
        m_start = re.search(r'silence_start:\s*([0-9.]+)', line)
        if m_start:
            cur_start = float(m_start.group(1))
            continue
        m_end = re.search(r'silence_end:\s*([0-9.]+)', line)
        if m_end and cur_start is not None:
            end_s = float(m_end.group(1))
            if end_s > cur_start:
                silences.append([round(cur_start * 1000), round(end_s * 1000)])
            cur_start = None
    return silences


def _join_unit_tokens(tokens: list[dict]) -> str:
    text = ''
    for u in tokens:
        tok = str(u.get('text') or '').strip()
        if not tok:
            continue
        if text and text[-1].isascii() and text[-1].isalnum() and tok[0].isascii() and tok[0].isalnum():
            text += ' '
        text += tok
    return text.strip()


STUTTER_SINGLE_CHARS = set('这那我你他她它就是有在给把被从向往到说看搭穿选带')


def _upcoming_clean_chars(units: list[dict], start_idx: int, limit: int = 10) -> str:
    chars = []
    for k in range(start_idx, min(len(units), start_idx + limit + 4)):
        t = _norm_text(units[k].get('text') or '')
        if t:
            chars.append(t)
            if sum(len(x) for x in chars) >= limit:
                break
    return ''.join(chars)[:limit]


def _segments_from_aligned_units(units: list[dict], duration_ms: int) -> list[dict]:
    """Build exact character-aligned atomic clauses from Qwen3-ForcedAligner units.

    Splits on punctuation boundaries, acoustic hesitations >= 280ms, AND zero-pause
    immediate stutter phrase repeats (e.g. "下面搭了一条下面搭了一条...", "上身上身...",
    "这这一套...") while preserving legitimate Mandarin reduplication ("小姐姐", "小毛毛").
    """
    if not units:
        return []
    clauses = []
    buf: list[dict] = []
    for i, u in enumerate(units):
        tok = str(u.get('text') or '').strip()
        if not tok:
            continue
        buf.append(u)
        cur_txt = _join_unit_tokens(buf)
        cur_clean = _norm_text(cur_txt)
        clean_len = len(cur_clean)
        nxt = units[i + 1] if i + 1 < len(units) else None
        gap_s = max(0.0, float(nxt['start']) - float(u['end'])) if nxt is not None else 9.9

        has_punct = CLAUSE_END_RE.search(tok) is not None
        upcoming = _upcoming_clean_chars(units, i + 1, limit=10) if nxt is not None else ''

        # Detect zero-pause immediate stutter repeat or mid-clause phrase restart:
        # 1) 2..12 char phrase immediately repeated (e.g. "上身"+"上身...", "羊毛"+"羊毛...", "下面搭了一条"+"下面搭了一条...")
        # 2) 1 char demonstrative/pronoun/verb stutter ("这"+"这一套...") without splitting reduplicated nouns ("姐姐", "毛毛")
        # 3) Any trailing phrase of >=3 chars whose first 3 chars immediately repeat (e.g. "...拼了一个" + "拼了一点点...", "面料的话也是做的一个羊毛混混纺" + "面料的话...")
        is_immediate_phrase_repeat = False
        for plen in range(2, min(13, clean_len + 1)):
            suf = cur_clean[-plen:]
            if len(upcoming) >= plen and upcoming.startswith(suf):
                is_immediate_phrase_repeat = True
                break
        is_single_char_stutter = (
            clean_len == 1
            and cur_clean in STUTTER_SINGLE_CHARS
            and len(upcoming) >= 2
            and upcoming[0] == cur_clean
        )
        is_restart_anchor = False
        if not is_immediate_phrase_repeat and clean_len >= 4 and len(upcoming) >= 3:
            up3 = upcoming[:3]
            # If upcoming 3-char anchor occurred earlier in cur_clean (at least 4 chars back, e.g. restarted clause)
            pos = cur_clean.rfind(up3)
            if 0 <= pos <= clean_len - 4:
                is_restart_anchor = True

        should_split = (
            nxt is None
            or is_immediate_phrase_repeat
            or is_single_char_stutter
            or is_restart_anchor
            or (has_punct and (clean_len >= 2 or gap_s >= 0.16))
            or (clean_len >= 2 and gap_s >= 0.28)
            or (clean_len == 1 and gap_s >= 0.45)
            or clean_len >= 26
        )
        if should_split and clean_len > 0:
            s_ms = max(0, round(float(buf[0]['start']) * 1000))
            e_ms = min(duration_ms, round(max(float(x['end']) for x in buf) * 1000))
            if e_ms > s_ms + 30:
                clauses.append(dict(start_ms=s_ms, end_ms=e_ms, text=cur_txt))
            buf = []

    if buf:
        cur_txt = _join_unit_tokens(buf)
        if _norm_text(cur_txt):
            s_ms = max(0, round(float(buf[0]['start']) * 1000))
            e_ms = min(duration_ms, round(max(float(x['end']) for x in buf) * 1000))
            if e_ms > s_ms + 30:
                clauses.append(dict(start_ms=s_ms, end_ms=e_ms, text=cur_txt))
    return clauses


def _split_long_segment_by_silences(seg, silences, duration_ms):
    """Fallback splitter when character-level ForcedAligner units are unavailable."""
    s_ms = max(0, round(float(seg['start']) * 1000))
    e_ms = min(duration_ms, round(float(seg['end']) * 1000))
    text = str(seg.get('text') or '').strip()
    if not text or e_ms <= s_ms + 80:
        return []
    for sil_s, sil_e in silences:
        if sil_s <= s_ms and sil_e > s_ms and sil_e < e_ms - 180:
            s_ms = sil_e
        if sil_e >= e_ms and sil_s < e_ms and sil_s > s_ms + 180:
            e_ms = sil_s
    inner = [
        (max(s_ms + 200, sil_s), min(e_ms - 200, sil_e))
        for sil_s, sil_e in silences
        if sil_s > s_ms + 250 and sil_e < e_ms - 250 and (sil_e - sil_s) >= 360
    ]
    if not inner:
        return [dict(start_ms=s_ms, end_ms=e_ms, text=text)]
    spans, cur = [], s_ms
    for sil_s, sil_e in inner:
        if sil_s - cur >= 180:
            spans.append((cur, sil_s))
        cur = sil_e
    if e_ms - cur >= 180:
        spans.append((cur, e_ms))
    if len(spans) <= 1:
        return [dict(start_ms=s_ms, end_ms=e_ms, text=text)]
    raw_clauses = [c.strip() for c in re.split(r'(?<=[，。！？、,.!?；;])', text) if c.strip()]
    if len(raw_clauses) == len(spans):
        return [dict(start_ms=a, end_ms=b, text=t) for (a, b), t in zip(spans, raw_clauses)]
    total_span_ms = max(1, sum(b - a for a, b in spans))
    out, chars_all, pos = [], list(text), 0
    for si, (a, b) in enumerate(spans):
        if si == len(spans) - 1:
            piece = ''.join(chars_all[pos:]).strip()
        else:
            take = max(1, round(len(chars_all) * (b - a) / total_span_ms))
            piece = ''.join(chars_all[pos:pos + take]).strip()
            pos += take
        if piece:
            out.append(dict(start_ms=a, end_ms=b, text=piece))
    return out or [dict(start_ms=s_ms, end_ms=e_ms, text=text)]


def _classify_asset_speech(final_segs: list[dict], duration_ms: int) -> tuple[str, dict]:
    full_text = ' '.join(s.get('text') or '' for s in final_segs)
    head_text = ' '.join(s.get('text') or '' for s in final_segs[:6])
    clean_chars = len(_norm_text(full_text))
    speech_ms = sum(int(s.get('duration_ms') or 0) for s in final_segs)
    speech_ratio = round(speech_ms / max(1, duration_ms), 3)
    fashion_hits = len(FASHION_KEYWORDS_RE.findall(full_text))
    customer_hits = len(OFF_CAMERA_CUSTOMER_RE.findall(full_text))

    markers = []
    if re.search(r'今天.{0,14}(?:是|一共|带走|选了|搭配|分享)|大家好|姐妹们', head_text) and not re.search(r'^[第]?[二三四五]套', head_text.strip()):
        markers.append('开场')
    for label in ('第一套', '第二套', '第三套', '第四套'):
        if label in full_text:
            markers.append(label)
    if '最后一套' in full_text and '第三套' not in markers and '第一套' in markers and '第二套' in markers:
        markers.append('第三套')

    # Detect non-talking B-roll (e.g. 12s fabric hand close-up with off-camera customer chatter)
    has_host_voice = bool(markers or re.search(r'我们家|姐妹|今天|给大家|来看一下', full_text))
    is_broll = (
        not final_segs
        or (duration_ms <= 16000 and not has_host_voice)
        or (duration_ms <= 20000 and fashion_hits == 0)
        or (clean_chars < 18 and fashion_hits == 0)
        or (customer_hits > 0 and fashion_hits == 0 and duration_ms <= 25000)
    )
    clip_kind = 'broll' if is_broll else 'talking'
    if clip_kind == 'broll':
        clip_label = '细节特写 / 非主讲'
    elif markers:
        clip_label = '博主讲解 · ' + '+'.join(markers[:3])
    else:
        clip_label = '博主出镜讲解'

    summary = dict(
        clip_label=clip_label,
        outfit_markers=markers,
        has_intro=('开场' in markers),
        fashion_hits=fashion_hits,
        speech_ratio=speech_ratio,
        char_count=clean_chars,
    )
    return clip_kind, summary


def transcribe_asset(asset_id: str, force: bool = False):
    with closing(connect()) as db:
        row = db.execute('SELECT * FROM assets WHERE id=?', (asset_id,)).fetchone()
        if not row:
            return
        if not force and row['transcript_status'] == 'done':
            return
        db.execute(
            "UPDATE assets SET transcript_status='running', transcript_error='', updated_at=? WHERE id=?",
            (now(), asset_id),
        )
        db.commit()
        rel = row['rel']
        duration_ms = int(row['duration_ms'] or 0)

    source = ORIGINALS / rel
    wav = CACHE / f'{asset_id}.wav'
    try:
        if not source.exists():
            raise FileNotFoundError('原片文件不存在')
        try:
            with closing(connect()) as db:
                arow = db.execute('SELECT * FROM assets WHERE id=?', (asset_id,)).fetchone()
            if arow:
                ensure_preview(arow)
        except Exception:
            pass

        has_audio = convert_audio(source, wav, media.binary('ffmpeg'))
        silences = []
        raw_segs = []
        units = []
        if has_audio and wav.exists():
            silences = detect_silences(wav, noise_db='-32dB', min_dur=0.32)
            asr_res = client_for(PROJECT_ROOT).transcribe(wav)
            raw_segs = asr_res.get('segments') or []
            units = asr_res.get('units') or []

        max_dur = duration_ms or 3600000
        if units:
            refined_segs = _segments_from_aligned_units(units, max_dur)
        else:
            refined_segs = []
            for s in raw_segs:
                refined_segs.extend(_split_long_segment_by_silences(s, silences, max_dur))

        final_segs = []
        prev_end = 0
        for idx, s in enumerate(refined_segs):
            gap_before = max(0, s['start_ms'] - prev_end)
            final_segs.append(
                dict(
                    id=f'S{idx + 1}',
                    index=idx,
                    start_ms=int(s['start_ms']),
                    end_ms=int(s['end_ms']),
                    duration_ms=max(80, int(s['end_ms']) - int(s['start_ms'])),
                    gap_before_ms=gap_before,
                    text=s['text'],
                )
            )
            prev_end = int(s['end_ms'])

        clip_kind, summary = _classify_asset_speech(final_segs, duration_ms)
        status = 'done' if final_segs else 'no_speech'
        with closing(connect()) as db:
            db.execute(
                """UPDATE assets SET transcript_status=?, transcript_error='', transcript_json=?,
                   silences_json=?, units_json=?, clip_kind=?, summary_json=?, updated_at=?
                   WHERE id=?""",
                (
                    status,
                    dumps(final_segs),
                    dumps(silences),
                    dumps(units),
                    clip_kind,
                    dumps(summary),
                    now(),
                    asset_id,
                ),
            )
            db.commit()
    except (QwenASRError, Exception) as exc:
        with closing(connect()) as db:
            db.execute(
                "UPDATE assets SET transcript_status='failed', transcript_error=?, updated_at=? WHERE id=?",
                (str(exc)[:300], now(), asset_id),
            )
            db.commit()
    finally:
        wav.unlink(missing_ok=True)
        with asr_queue_lock:
            asr_queued.discard(asset_id)


def enqueue_transcribe(asset_id: str, force: bool = False):
    with asr_queue_lock:
        if not force and asset_id in asr_queued:
            return
        asr_queued.add(asset_id)
    asr_executor.submit(transcribe_asset, asset_id, force)


def scan():
    """Scan data/blogger_library/originals (skipping 示例* folders) and enqueue transcriptions."""
    with scan_lock:
        with closing(connect()) as db:
            seen = set()
            pending_ids = []
            if ORIGINALS.exists():
                for file in sorted(ORIGINALS.rglob('*')):
                    if not file.is_file() or file.is_symlink() or file.suffix.lower() not in EXT:
                        continue
                    rel = file.relative_to(ORIGINALS).as_posix()
                    try:
                        store, shoot_date, filename = _parse_rel(rel)
                    except ValueError:
                        continue
                    aid = hashlib.sha256(rel.encode('utf-8')).hexdigest()[:24]
                    seen.add(aid)
                    cover_path = CACHE / f'{aid}.jpg'
                    existing = db.execute(
                        'SELECT id, transcript_status, hash FROM assets WHERE id=?', (aid,)
                    ).fetchone()
                    if existing and existing['hash']:
                        if not cover_path.exists():
                            _make_sdr_cover(file, cover_path)
                        if existing['transcript_status'] in ('pending', 'failed'):
                            pending_ids.append(aid)
                        continue
                    try:
                        info = media.probe(file)
                        digest = media.fingerprint(file)
                        if not cover_path.exists():
                            _make_sdr_cover(file, cover_path)
                        ts = now()
                        db.execute(
                            """INSERT INTO assets(
                                id, rel, store, shoot_date, name, hash, duration_ms, width, height, orientation,
                                media_json, transcript_status, created_at, updated_at
                            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                            ON CONFLICT(id) DO UPDATE SET
                                store=excluded.store, shoot_date=excluded.shoot_date, name=excluded.name,
                                hash=excluded.hash, duration_ms=excluded.duration_ms,
                                width=excluded.width, height=excluded.height, orientation=excluded.orientation,
                                media_json=excluded.media_json, updated_at=excluded.updated_at""",
                            (
                                aid, rel, store, shoot_date, filename, digest,
                                int(info['duration_ms']), int(info['display_width']), int(info['display_height']),
                                info.get('orientation') or 'portrait', dumps(info), 'pending', ts, ts,
                            ),
                        )
                        db.commit()
                        pending_ids.append(aid)
                    except Exception:
                        continue
            for row in db.execute('SELECT id FROM assets').fetchall():
                if row['id'] not in seen:
                    db.execute('DELETE FROM assets WHERE id=?', (row['id'],))
            db.commit()
        for aid in pending_ids:
            enqueue_transcribe(aid, force=False)


def _norm_text(t: str) -> str:
    return PUNCT_RE.sub('', str(t or '')).lower()


def _narrative_rank_for_asset(arow) -> tuple[int, str]:
    """Infer narrative order key (1=开场/第一套, 2=第二套, 3=第三套, 4=第四套, 50=未标明) from transcript."""
    segs = json.loads(arow['transcript_json'] or '[]')
    head_text = ' '.join(s.get('text') or '' for s in segs[:12])
    full_text = ' '.join(s.get('text') or '' for s in segs)

    # Check explicit outfit ordinal mentioned near the beginning of the clip
    first_pos = {}
    for rank, token in ((1, '第一套'), (2, '第二套'), (3, '第三套'), (4, '第四套'), (5, '第五套')):
        idx = full_text.find(token)
        if idx >= 0:
            first_pos[rank] = idx

    has_opening = bool(re.search(r'今天.{0,14}(?:带走|一共|选了|分享)|先来看(?:一下)?第一套', head_text))
    if has_opening or (1 in first_pos and first_pos[1] == min(first_pos.values())):
        return (1, arow['name'])
    if first_pos:
        earliest_rank = min(first_pos, key=lambda r: first_pos[r])
        return (earliest_rank, arow['name'])
    if re.search(r'最后一套|以上就是', head_text):
        return (90, arow['name'])
    return (50, arow['name'])


def _dedupe_same_recording_assets(asset_rows: list) -> tuple[list, list[dict]]:
    """Detect duplicate video files of the exact same recording in a date folder
    (e.g. a 720p WeChat compressed copy alongside a 1080p HD original copy) and
    keep only the highest-resolution / most complete file.
    """
    if len(asset_rows) <= 1:
        return list(asset_rows), []

    texts = {}
    for r in asset_rows:
        segs = json.loads(r['transcript_json'] or '[]')
        texts[r['id']] = _norm_text(''.join(s.get('text') or '' for s in segs))

    def _quality_key(r):
        pixels = int(r['width'] or 0) * int(r['height'] or 0)
        tlen = len(texts.get(r['id']) or '')
        dur = int(r['duration_ms'] or 0)
        return (pixels, tlen, dur, r['name'])

    dropped_ids: set[str] = set()
    dropped_meta: list[dict] = []
    n = len(asset_rows)
    for i in range(n):
        ri = asset_rows[i]
        if ri['id'] in dropped_ids:
            continue
        ti = texts.get(ri['id']) or ''
        if len(ti) < 20:
            continue
        for j in range(i + 1, n):
            rj = asset_rows[j]
            if rj['id'] in dropped_ids:
                continue
            tj = texts.get(rj['id']) or ''
            if len(tj) < 20:
                continue
            sim = SequenceMatcher(None, ti[:500], tj[:500]).ratio()
            if sim >= 0.78:
                # Same recording! Keep higher resolution / higher quality
                if _quality_key(rj) >= _quality_key(ri):
                    winner, loser = rj, ri
                else:
                    winner, loser = ri, rj
                dropped_ids.add(loser['id'])
                dropped_meta.append(
                    dict(
                        dropped_id=loser['id'],
                        dropped_name=loser['name'],
                        dropped_res=f"{loser['width']}×{loser['height']}",
                        kept_id=winner['id'],
                        kept_name=winner['name'],
                        kept_res=f"{winner['width']}×{winner['height']}",
                        similarity=round(sim, 3),
                    )
                )
                if loser['id'] == ri['id']:
                    break

    kept_rows = [r for r in asset_rows if r['id'] not in dropped_ids]
    return kept_rows, dropped_meta


def _order_assets_by_narrative(asset_rows: list, llm=None) -> list:
    """Order multiple clips of the same batch into natural narrative order (e.g. 第一套 -> 第二套 -> 第三套)."""
    if len(asset_rows) <= 1:
        return list(asset_rows)

    ranked = sorted(asset_rows, key=_narrative_rank_for_asset)
    ranks_only = [_narrative_rank_for_asset(r)[0] for r in ranked]
    # If every clip has a distinct explicit rank (e.g. [1, 2, 3] for 12.3!), deterministic rank is 100% exact
    if len(set(ranks_only)) == len(ranked) and all(r < 50 for r in ranks_only):
        return ranked

    # Otherwise consult LLM if available to resolve ties or unmarked clips
    if llm is not None:
        try:
            cfg = llm.get()
            if cfg.get('has_api_key'):
                summaries = []
                for r in ranked:
                    segs = json.loads(r['transcript_json'] or '[]')
                    sample = ' '.join(s.get('text') or '' for s in segs)[:260]
                    summaries.append(f"- ID={r['id']} | 文件名={r['name']} | 口播摘要={sample}")
                prompt = (
                    '下面是一条女装博主穿搭讲解视频拆分成的多段实拍素材。请按成片最合理的叙事先后顺序（开场+第一套 -> 第二套 -> 第三套 -> 收尾）排列它们的 ID。\n'
                    '严格只输出 JSON：{"ordered_ids":["..."]}\n\n' + '\n'.join(summaries)
                )
                raw = llm.chat([{'role': 'user', 'content': prompt}], token_limit=300, stream=False)
                m = re.search(r'\{[\s\S]*\}', str(raw or ''))
                if m:
                    ids = json.loads(m.group(0)).get('ordered_ids') or []
                    by_id = {r['id']: r for r in ranked}
                    ordered = [by_id[i] for i in ids if i in by_id]
                    for r in ranked:
                        if r not in ordered:
                            ordered.append(r)
                    if len(ordered) == len(asset_rows):
                        return ordered
        except Exception:
            pass
    return ranked


def _flatten_multi_asset_segments(asset_rows: list) -> list[dict]:
    """Combine per-asset transcripts into a unified project segment list preserving asset_id."""
    combined = []
    g_idx = 0
    for a_order, arow in enumerate(asset_rows):
        segs = json.loads(arow['transcript_json'] or '[]')
        aid = arow['id']
        aname = arow['name']
        for local_idx, seg in enumerate(segs):
            combined.append(
                dict(
                    id=f'S{g_idx + 1}',
                    index=g_idx,
                    asset_id=aid,
                    asset_order=a_order,
                    asset_name=aname,
                    clip_local_index=local_idx,
                    start_ms=int(seg['start_ms']),
                    end_ms=int(seg['end_ms']),
                    duration_ms=max(80, int(seg['end_ms']) - int(seg['start_ms'])),
                    gap_before_ms=int(seg.get('gap_before_ms') or 0),
                    text=str(seg.get('text') or '').strip(),
                )
            )
            g_idx += 1
    return combined


def _core_compare_text(t: str) -> str:
    """Strip leading discourse fillers ('嗯','然后','那个') and trailing particles ('呢','啊') for retake matching."""
    s = _norm_text(t)
    s = re.sub(r'^(?:嗯+|啊+|呃+|额+|哦+|那个|然后呢|然后|就是说|就是)+', '', s)
    s = re.sub(r'(?:呢|啊|呀|吧|嘛)+$', '', s)
    return s


def _rule_based_optimize(raw_segs: list[dict], options: dict) -> list[dict]:
    """Deterministic first-pass detection for verbal fillers, director/customer chatter, and adjacent retakes."""
    items = []
    for seg in raw_segs:
        text = str(seg.get('text') or '').strip()
        clean = _norm_text(text)
        keep = True
        category = 'keep'
        reason = '核心讲解'
        display_text = LEADING_FILLER_RE.sub('', text).strip() or text

        if options.get('remove_fillers', True):
            if not clean or PURE_FILLER_RE.match(text):
                keep = False
                category = 'filler'
                reason = '口癖/无效语气词'
            elif DIRECTOR_CHATTER_RE.search(text):
                keep = False
                category = 'filler'
                reason = '拍摄指令/画外提示'
            elif OFF_CAMERA_CUSTOMER_RE.search(text) and not FASHION_KEYWORDS_RE.search(text):
                keep = False
                category = 'filler'
                reason = '店内环境顾客杂音'
            elif len(clean) <= 2 and seg['duration_ms'] < 800 and clean in (
                '嗯', '啊', '呃', '额', '哦', '对', '好', '那', '这', '就', '然后', '那个', '这一', '毛'
            ):
                keep = False
                category = 'filler'
                reason = '零散卡壳/画外单字'

        items.append(
            dict(
                id=seg['id'],
                index=seg['index'],
                asset_id=seg.get('asset_id') or '',
                asset_order=int(seg.get('asset_order') or 0),
                asset_name=seg.get('asset_name') or '',
                clip_local_index=int(seg.get('clip_local_index') or 0),
                start_ms=int(seg['start_ms']),
                end_ms=int(seg['end_ms']),
                duration_ms=int(seg['duration_ms']),
                gap_before_ms=int(seg.get('gap_before_ms') or 0),
                text=text,
                display_text=display_text,
                chapter_badge=str(seg.get('chapter_badge') or ''),
                detail_zoom=bool(seg.get('detail_zoom', False)),
                detail_label=str(seg.get('detail_label') or ''),
                detail_target=str(seg.get('detail_target') or ''),
                keep=keep,
                category=category,
                reason=reason,
            )
        )

    # Adjacent duplicate / broken-prefix / 2-fragment retake detection within the same clip
    if options.get('remove_duplicates', True):
        # First check 2-fragment broken sentences immediately re-spoken smoothly (e.g. "而且它是这种工装" + "面料的" -> "而且它是这种工装面料的")
        for i in range(len(items) - 2):
            a, b, c = items[i], items[i + 1], items[i + 2]
            if not (a['keep'] and b['keep'] and c['keep']):
                continue
            if not (a['asset_id'] == b['asset_id'] == c['asset_id']):
                continue
            ab_norm = _norm_text(a['text']) + _norm_text(b['text'])
            c_norm = _norm_text(c['text'])
            if len(ab_norm) >= 5 and SequenceMatcher(None, ab_norm, c_norm).ratio() >= 0.82:
                a['keep'] = False
                a['category'] = 'duplicate'
                a['reason'] = f'断句卡壳重录（保留 {c["id"]}）'
                b['keep'] = False
                b['category'] = 'duplicate'
                b['reason'] = f'断句卡壳重录（保留 {c["id"]}）'

        for i in range(len(items) - 1):
            if not items[i]['keep']:
                continue
            ci = _norm_text(items[i]['text'])
            ci_core = _core_compare_text(items[i]['text'])
            if len(ci) < 1:
                continue
            for j in range(i + 1, min(len(items), i + 5)):
                if items[j]['asset_id'] != items[i]['asset_id']:
                    break
                if not items[j]['keep']:
                    continue
                cj = _norm_text(items[j]['text'])
                cj_core = _core_compare_text(items[j]['text'])
                if len(cj) < 2:
                    continue
                # Guard against Mandarin correlative pairs ("不会...也不会...", "搭一双...或者搭一双...")
                if ('不会' in ci and '也不会' in cj) or ('或者' in cj and '或者' not in ci):
                    continue
                ratio = max(
                    SequenceMatcher(None, ci, cj).ratio(),
                    SequenceMatcher(None, ci_core, cj_core).ratio() if (ci_core and cj_core) else 0.0,
                )
                is_exact_stutter = (len(ci) == 1 and ci in STUTTER_SINGLE_CHARS and cj.startswith(ci))
                is_prefix_retake = (
                    len(ci_core) >= 2
                    and len(cj_core) > len(ci_core)
                    and (
                        cj_core.startswith(ci_core)
                        or cj_core.startswith(ci_core[:max(3, len(ci_core) - 2)])
                        or (len(ci_core) >= 5 and ci_core[:5] == cj_core[:5])
                    )
                )
                if is_exact_stutter or ratio >= 0.68 or is_prefix_retake:
                    items[i]['keep'] = False
                    items[i]['category'] = 'duplicate'
                    items[i]['reason'] = f'卡壳/重复重说（保留 {items[j]["id"]}）'
                    break
    return items


def _match_best_detail_rule(kept: list[dict], idx: int) -> tuple[int, str, str] | None:
    """Return (priority_rank, target, label) for kept[idx], checking short compound spillover into kept[idx+1]."""
    it = kept[idx]
    txt = str(it.get('display_text') or it.get('text') or '')
    combo_txt = txt
    if idx + 1 < len(kept) and kept[idx + 1].get('asset_id') == it.get('asset_id'):
        nxt = kept[idx + 1]
        if int(nxt['start_ms']) - int(it['end_ms']) <= 450 and int(nxt.get('duration_ms') or 0) <= 1800:
            combo_txt = txt + str(nxt.get('display_text') or nxt.get('text') or '')[:10]
    # Check compound双排扣小立领 on combo_txt first, then normal single-sentence rules on txt
    if DETAIL_RULES[0][0].search(combo_txt):
        return (0, DETAIL_RULES[0][1], DETAIL_RULES[0][2])
    for r_idx, (rx, target, label) in enumerate(DETAIL_RULES):
        if rx.search(txt):
            return (r_idx, target, label)
    return None


def _visual_garment_presence(asset_id: str, at_ms: int) -> float:
    """Fast cached visual check returning foreground garment coverage ratio (0..1) outside blogger's face."""
    if not asset_id:
        return 0.25
    vdir = CACHE / 'detail_vis'
    vdir.mkdir(parents=True, exist_ok=True)
    bucket_ms = max(0, (int(at_ms) // 600) * 600)
    with closing(connect()) as db:
        row = db.execute('SELECT rel, hash FROM assets WHERE id=?', (asset_id,)).fetchone()
    if not row:
        return 0.25
    src = ORIGINALS / row['rel']
    if not src.is_file():
        return 0.25
    fp = row['hash'] or asset_id
    key = hashlib.sha256(f'v1:{fp}:{bucket_ms}'.encode()).hexdigest()[:22]
    cfile = vdir / f'{key}.json'
    if cfile.is_file():
        try:
            return float(json.loads(cfile.read_text(encoding='utf-8')).get('cov', 0.25))
        except Exception:
            pass
    cov = 0.25
    tmp = vdir / f'{key}.{os.getpid()}.{threading.get_ident()}.jpg'
    try:
        media.run([
            media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
            '-ss', f'{max(0, int(at_ms)) / 1000.0:.3f}', '-i', str(src),
            '-frames:v', '1', '-vf', 'scale=240:-2', '-q:v', '5', str(tmp),
        ], 20)
        if tmp.is_file() and tmp.stat().st_size > 0:
            import cv2, numpy as np
            from app.video import video_privacy as vp
            img = cv2.imread(str(tmp))
            if img is not None and img.size > 0:
                ih, iw = img.shape[:2]
                wall = img[int(ih * 0.10):max(int(ih * 0.12) + 2, int(ih * 0.22)), int(iw * 0.15):int(iw * 0.85)]
                wall_med = np.median(wall.reshape(-1, 3), axis=0) if wall.size > 0 else np.array([170.0, 170.0, 170.0])
                y0, y1 = int(ih * 0.36), int(ih * 0.88)
                x0, x1 = int(iw * 0.05), int(iw * 0.95)
                roi = img[y0:y1, x0:x1].astype(np.float32)
                cdiff = np.linalg.norm(roi - wall_med.reshape(1, 1, 3), axis=2)
                gray = cv2.cvtColor(img[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
                grad = cv2.magnitude(cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3), cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3))
                fg = (cdiff > 34.0) | ((cdiff > 20.0) & (grad > 28.0))
                try:
                    det = cv2.FaceDetectorYN.create(str(vp.detector_model()), '', (iw, ih), 0.5, 0.3, 5000)
                    _, faces = det.detect(img)
                    if faces is not None and len(faces) > 0:
                        best = max(faces, key=lambda r: float(r[2] * r[3]) * float(r[-1]))
                        fx0, fy0, fw, fh = best[0], best[1], best[2], best[3]
                        mx0 = max(0, int(fx0 - 0.35 * fw) - x0)
                        mx1 = min(fg.shape[1], int(fx0 + 1.35 * fw) - x0)
                        my1 = min(fg.shape[0], max(0, int(fy0 + 2.0 * fh) - y0))
                        if mx1 > mx0 and my1 > 0:
                            fg[:my1, mx0:mx1] = False
                except Exception:
                    pass
                cov = round(float(fg.mean()), 4)
        cfile.write_text(json.dumps({'cov': cov}), encoding='utf-8')
    except Exception:
        pass
    finally:
        tmp.unlink(missing_ok=True)
    return cov


def _auto_detect_detail_segments(items: list[dict], *, force: bool = False) -> None:
    """Multimodal detail showcase detector (comprehensive fashion semantics + visual garment presence)."""
    kept = [it for it in items if it.get('keep')]
    if not kept:
        return
    if force:
        for it in items:
            it['detail_zoom'] = False
            it['detail_label'] = ''
            it['detail_target'] = ''

    cum_ms = 0
    tl_pos: dict[str, int] = {}
    for it in kept:
        tl_pos[it['id']] = cum_ms
        cum_ms += int(it.get('duration_ms') or 0)
    total_kept_ms = cum_ms

    existing_tls: list[int] = [tl_pos[it['id']] for it in kept if it.get('detail_zoom')]

    candidates: list[tuple[int, int, str, str, bool]] = []
    for idx, it in enumerate(kept):
        if it.get('detail_zoom'):
            continue
        t_cur = tl_pos[it['id']]
        if t_cur < 2800 or t_cur > total_kept_ms - 2500:
            continue
        m = _match_best_detail_rule(kept, idx)
        if m is not None:
            candidates.append((idx, m[0], m[1], m[2], False))
        else:
            txt = str(it.get('display_text') or it.get('text') or '')
            if DEICTIC_DETAIL_RE.search(txt):
                candidates.append((idx, 99, 'chest', '单品细节特写', True))

    MIN_SPACING_MS = 5400
    triggered_tls = list(existing_tls)
    c_ptr = 0
    while c_ptr < len(candidates):
        idx, prio, target, label, is_deictic = candidates[c_ptr]
        t_cur = tl_pos[kept[idx]['id']]
        if any(abs(t_cur - et) < MIN_SPACING_MS for et in triggered_tls):
            c_ptr += 1
            continue

        best_j = c_ptr
        best_idx, best_prio, best_target, best_label, best_deictic = idx, prio, target, label, is_deictic
        j = c_ptr + 1
        while j < len(candidates):
            j_idx, j_prio, j_target, j_label, j_deictic = candidates[j]
            j_t = tl_pos[kept[j_idx]['id']]
            if kept[j_idx].get('asset_id') != kept[idx].get('asset_id') or (j_t - t_cur) > 3400:
                break
            if j_prio < best_prio:
                best_j = j
                best_idx, best_prio, best_target, best_label, best_deictic = j_idx, j_prio, j_target, j_label, j_deictic
            j += 1

        chosen = kept[best_idx]
        mid_ms = (int(chosen['start_ms']) + int(chosen['end_ms'])) // 2
        cov = _visual_garment_presence(chosen.get('asset_id') or '', mid_ms)
        min_cov = 0.22 if best_deictic else 0.08
        if cov < min_cov:
            c_ptr = best_j + 1
            continue

        chosen['detail_zoom'] = True
        chosen['detail_target'] = best_target
        chosen['detail_label'] = best_label
        triggered_tls.append(tl_pos[chosen['id']])
        c_ptr = best_j + 1


def _locate_garment_detail_focus(asset_id: str, at_ms: int, detail_target: str = 'chest',
                                 peak_zoom: float = 1.36) -> tuple[float, float]:
    """Compute smart normalized (fx, fy) focus for garment detail push-in.

    Uses YuNet neural face detection + foreground garment texture saliency + an
    anti-face-slicing geometric constraint so 1.36x push-in focuses on the held
    garment while never slicing the blogger's face vertically down the edge.
    """
    target_kind = (detail_target or 'chest').strip().lower()
    default_fy = {'collar': 0.53, 'waist': 0.63, 'sleeve': 0.60, 'hem': 0.61}.get(target_kind, 0.58)
    if not asset_id:
        return (0.50, default_fy)

    focus_dir = CACHE / 'detail_focus'
    focus_dir.mkdir(parents=True, exist_ok=True)
    bucket_ms = max(0, (int(at_ms) // 400) * 400)

    with closing(connect()) as db:
        row = db.execute('SELECT rel, hash FROM assets WHERE id=?', (asset_id,)).fetchone()
    if not row:
        return (0.50, default_fy)
    source = ORIGINALS / row['rel']
    if not source.is_file():
        return (0.50, default_fy)
    fp = row['hash'] or asset_id
    cache_key = hashlib.sha256(f'v2-xy:{fp}:{bucket_ms}:{target_kind}:{peak_zoom:.2f}'.encode()).hexdigest()[:24]
    cache_file = focus_dir / f'{cache_key}.json'
    if cache_file.is_file():
        try:
            d = json.loads(cache_file.read_text(encoding='utf-8'))
            return (float(d['fx']), float(d['fy']))
        except Exception:
            pass

    fx, fy = 0.50, default_fy
    tmp_jpg = focus_dir / f'{cache_key}.{os.getpid()}.{threading.get_ident()}.jpg'
    try:
        tone = hdr_to_sdr(source_transfer(source))
        vf = (tone + 'scale=360:-2:flags=bicubic') if tone else 'scale=360:-2:flags=bicubic'
        media.run(
            [
                media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
                '-ss', f'{max(0, int(at_ms)) / 1000.0:.3f}', '-i', str(source),
                '-frames:v', '1', '-vf', vf, '-q:v', '4', str(tmp_jpg),
            ],
            30,
        )
        if tmp_jpg.is_file() and tmp_jpg.stat().st_size > 0:
            import cv2
            import numpy as np
            from app.video import video_privacy as vp

            img = cv2.imread(str(tmp_jpg))
            if img is not None and img.size > 0:
                ih, iw = img.shape[:2]
                face_box = None
                try:
                    det = cv2.FaceDetectorYN.create(str(vp.detector_model()), '', (iw, ih), 0.5, 0.3, 5000)
                    _, faces = det.detect(img)
                    if faces is not None and len(faces) > 0:
                        best = max(faces, key=lambda r: float(r[2] * r[3]) * float(r[-1]))
                        face_box = (
                            max(0.0, float(best[0]) / iw),
                            max(0.0, float(best[1]) / ih),
                            min(1.0, float(best[2]) / iw),
                            min(1.0, float(best[3]) / ih),
                        )
                except Exception:
                    face_box = None

                # Estimate garment foreground horizontal centroid from wall color difference + Sobel texture
                wall_strip = img[int(ih * 0.11):max(int(ih * 0.12) + 2, int(ih * 0.23)), int(iw * 0.15):int(iw * 0.85)]
                wall_med = np.median(wall_strip.reshape(-1, 3), axis=0) if wall_strip.size > 0 else np.array([170.0, 170.0, 170.0])
                y0_g, y1_g = int(ih * 0.38), int(ih * 0.84)
                x0_g, x1_g = int(iw * 0.06), int(iw * 0.94)
                roi = img[y0_g:y1_g, x0_g:x1_g].astype(np.float32)
                if roi.size > 0:
                    cdiff = np.linalg.norm(roi - wall_med.reshape(1, 1, 3), axis=2)
                    gray = cv2.cvtColor(img[y0_g:y1_g, x0_g:x1_g], cv2.COLOR_BGR2GRAY)
                    gx_sobel = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
                    gy_sobel = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
                    grad = cv2.magnitude(gx_sobel, gy_sobel)
                    energy = cdiff * 0.65 + grad * 0.45

                    # Mask out face/hair/shoulder self-region so saliency locks onto the held garment
                    if face_box is not None:
                        fx0, fy0, fw, fh = face_box
                        mx0 = max(0, int((fx0 - 0.15 * fw) * iw) - x0_g)
                        mx1 = min(roi.shape[1], int((fx0 + 1.15 * fw) * iw) - x0_g)
                        my1 = min(roi.shape[0], max(0, int((fy0 + 2.25 * fh) * ih) - y0_g))
                        if mx1 > mx0 and my1 > 0:
                            energy[:my1, mx0:mx1] *= 0.15

                    thresh = float(np.percentile(energy, 68))
                    mask_w = np.where(energy >= thresh, energy, 0.0)
                    w_sum = float(mask_w.sum())
                    if w_sum > 1e-3:
                        xs = np.linspace((x0_g + 0.5) / iw, (x1_g - 0.5) / iw, roi.shape[1], dtype=np.float32)
                        ys = np.linspace((y0_g + 0.5) / ih, (y1_g - 0.5) / ih, roi.shape[0], dtype=np.float32)
                        garment_cx = float((mask_w.sum(axis=0) * xs).sum() / w_sum)
                        garment_cy = float((mask_w.sum(axis=1) * ys).sum() / w_sum)
                        fx = 0.50 + 0.78 * (garment_cx - 0.50)
                        fy = default_fy * 0.45 + garment_cy * 0.55
                        if target_kind == 'collar':
                            fy = min(fy, garment_cy - 0.05)
                        elif target_kind in ('waist', 'hem'):
                            fy = max(fy, garment_cy + 0.04)

                if face_box is not None and target_kind == 'collar':
                    _, fy0, _, fh = face_box
                    fy = min(0.57, max(0.48, fy0 + fh + 0.08))

                # Anti-face-slicing constraint: never slice the blogger's face vertically down the border!
                win = 1.0 / max(1.05, float(peak_zoom))
                half = win * 0.5
                fx = min(1.0 - half, max(half, fx))
                fy = min(1.0 - half, max(half, fy))
                if face_box is not None:
                    fx0, fy0, fw, fh = face_box
                    f_left = max(0.02, fx0 - 0.028)
                    f_right = min(0.98, fx0 + fw + 0.028)
                    f_top = max(0.03, fy0 - 0.045)
                    c_left, c_right = fx - half, fx + half
                    if f_left < c_left < f_right:
                        fx = max(half, f_left + half)
                    elif f_left < c_right < f_right:
                        fx = min(1.0 - half, f_right - half)
                    if f_top < (fy - half) < (fy0 + fh):
                        fy = max(half, min(fy, f_top + half))

        fx, fy = round(float(fx), 4), round(float(fy), 4)
        cache_file.write_text(json.dumps({'fx': fx, 'fy': fy}), encoding='utf-8')
    except Exception:
        pass
    finally:
        tmp_jpg.unlink(missing_ok=True)
    return (fx, fy)


def _fallback_chapters(items: list[dict]) -> None:
    """Assign clean LOOK 01/02/03 badges deterministically if LLM didn't tag chapters."""
    if any(it.get('keep') and it.get('chapter_badge') for it in items):
        return
    mapping = [
        ('第一套', 'LOOK 01 · 第一套穿搭拆解'),
        ('第二套', 'LOOK 02 · 第二套穿搭拆解'),
        ('第三套', 'LOOK 03 · 第三套穿搭拆解'),
        ('第四套', 'LOOK 04 · 第四套穿搭拆解'),
    ]
    used = set()
    for it in items:
        if not it.get('keep'):
            continue
        txt = it.get('display_text') or it.get('text') or ''
        for key, label in mapping:
            if key not in used and key in txt:
                it['chapter_badge'] = label
                used.add(key)
                break


def _llm_refine_chunk(chunk_items: list[dict], options: dict, llm, look_start_num: int = 1) -> tuple[dict, set, dict, dict, dict]:
    payload_lines = []
    for it in chunk_items:
        pre_tag = '' if it['keep'] else f" [规则已删:{it['reason']}]"
        payload_lines.append(
            f"{it['id']} [{it['start_ms']/1000:.2f}s-{it['end_ms']/1000:.2f}s]{pre_tag} {it['text']}"
        )

    system_prompt = (
        '你是顶级抖音/小红书女装买手店主理人口播精剪导演。你会收到一段博主穿搭讲解原片的带时间戳逐句文稿。\n'
        '你的任务是精准挑出所有应该【删除】的口误重说句、卡壳废半句、口癖与画外杂音，让成片丝滑自然，同时 100% 保留博主的完整观点和并列句式。\n'
        '必须删除的类型：\n'
        '1. duplicate（重复句/口误更正重录）：\n'
        '   - 口误说错后立刻更正重说：例如先说“带走了九套”后改口“带走了三套九件衣服” -> 删除说错的“带走了九套”；先说“搭了一个粉色的”又改口“搭了一个紫毛衣” -> 删除“搭了一个粉色的”。\n'
        '   - 卡壳/半截重起头：例如“第二套选的是一个”后重说“第二套上衣是选了一个…”；“长度也比较的…”后改口“对身材也很友好” -> 只删除前面没说完的残缺半句，保留最后完整流畅的那一句！\n'
        '   - 【重要禁删提醒】：正常的并列/递进对仗句（如“不会说过于的短，也不会过于的长”、“不管是小个子穿还是高个子穿”、“可以搭袜子靴，或者搭小腿袜”）是完整表达，绝不能当成重复句删除！\n'
        '2. filler（口癖/画外杂音/无效废话）：\n'
        '   - 纯语气词（嗯、啊、那个、然后）、画外小声提示（如“看下毛”）、片尾或背景里无关的顾客闲聊。\n'
        '3. chapters（套装章节浮标）：\n'
        f'   - 在本段中每一套衣服正式开始讲解的第一句【保留句】上，生成简短高级的章节角标（从 LOOK {look_start_num:02d} 开始编号），格式如 "LOOK {look_start_num:02d} · 老钱风小猫毛衣 + 阔腿西裤"（不超过 18 字，紧扣实际单品）。\n'
        '4. clean_text（字幕去口癖与服装同音错字修正）：\n'
        '   - 去掉【保留句】开头的“嗯，”“啊，”“那个，”，并修正明显的女装面料同音识别错字（例如“三三四混纺”应为“桑蚕丝混纺”，“小狐羊”若指皮毛一体可修正为“小湖羊”，“给小姐搭”应为“给小姐姐搭”），严禁增删其他台词避免音画不同步。\n'
        '5. details（服装细节推镜特写标记）：\n'
        '   - 当博主明确展示或讲解衣服局部细节（如领口设计、刺绣/图案、拉毛/花纱/抽刀面料肌理、收褶/侧缝线/开叉工艺）时，挑出本段最具代表性的 1~3 处【保留句】（间隔至少 12 秒，不要过度密集），标注 target（collar|chest|fabric|waist）与 4~7 字细节短标签 label（如“双排扣小立领”“立体拉毛图案”“水貂毛拼接领口”）。\n'
        '严格只输出紧凑 JSON：\n'
        '{"delete":[{"id":"S1","category":"duplicate|filler","reason":"简短原因"}],'
        '"restore":[],'
        '"clean_text":{"S4":"干净字幕"},'
        '"chapters":[{"id":"S5","badge":"LOOK 01 · 核心单品概括"}],'
        '"details":[{"id":"S12","target":"collar|chest|fabric|waist","label":"细节亮点标签"}]}'
    )
    user_prompt = (
        f"配置：去重复句={bool(options.get('remove_duplicates', True))}，"
        f"去口癖/无效内容={bool(options.get('remove_fillers', True))}。\n"
        f"逐句文稿：\n" + '\n'.join(payload_lines)
    )
    raw = llm.chat(
        [
            {'role': 'system', 'content': system_prompt},
            {'role': 'user', 'content': user_prompt},
        ],
        token_limit=2400,
        overrides={'temperature': 0.1},
        stream=False,
    )
    m = re.search(r'\{[\s\S]*\}', str(raw or ''))
    if not m:
        return {}, set(), {}, {}, {}
    parsed = json.loads(m.group(0))
    del_map = {}
    for d in (parsed.get('delete') or []):
        if not isinstance(d, dict) or not d.get('id'):
            continue
        sid = str(d['id']).strip()
        reason = str(d.get('reason') or '')
        # Self-reference guard: if LLM writes "保留S40" while accidentally putting id="S40", ignore!
        if re.search(rf'保留[^\d]*{re.escape(sid)}\b', reason):
            continue
        del_map[sid] = d
    restore_set = {str(x).strip() for x in (parsed.get('restore') or []) if x}
    clean_map = {
        str(k).strip(): str(v).strip()
        for k, v in (parsed.get('clean_text') or {}).items()
        if k and str(v or '').strip()
    }
    chap_map = {
        str(c.get('id')).strip(): str(c.get('badge') or '').strip()[:26]
        for c in (parsed.get('chapters') or [])
        if isinstance(c, dict) and c.get('id') and str(c.get('badge') or '').strip()
    }
    detail_map = {}
    for dt in (parsed.get('details') or []):
        if isinstance(dt, dict) and dt.get('id'):
            t_kind = str(dt.get('target') or 'chest').strip().lower()
            if t_kind not in ('collar', 'chest', 'fabric', 'waist', 'sleeve', 'hem'):
                t_kind = 'chest'
            lbl = str(dt.get('label') or '单品工艺细节').strip()[:14]
            detail_map[str(dt['id']).strip()] = dict(target=t_kind, label=lbl)
    return del_map, restore_set, clean_map, chap_map, detail_map


def _llm_refine_optimize(items: list[dict], options: dict, llm) -> list[dict]:
    """Use configured LLM (chunked per source clip / <=55 segments so multi-clip projects never time out)."""
    if llm is None or not items:
        _fallback_chapters(items)
        _auto_detect_detail_segments(items)
        return items
    if not options.get('remove_duplicates', True) and not options.get('remove_fillers', True):
        _fallback_chapters(items)
        _auto_detect_detail_segments(items)
        return items
    try:
        cfg = llm.get()
        if not cfg.get('has_api_key'):
            _fallback_chapters(items)
            _auto_detect_detail_segments(items)
            return items
    except Exception:
        _fallback_chapters(items)
        _auto_detect_detail_segments(items)
        return items

    # Group by asset_id (or slice into <=55-item chunks) so every LLM call finishes quickly and reliably
    chunks: list[list[dict]] = []
    cur_chunk: list[dict] = []
    cur_aid = None
    for it in items:
        aid = it.get('asset_id') or ''
        if cur_chunk and (aid != cur_aid or len(cur_chunk) >= 55):
            chunks.append(cur_chunk)
            cur_chunk = []
        cur_chunk.append(it)
        cur_aid = aid
    if cur_chunk:
        chunks.append(cur_chunk)

    all_del: dict[str, dict] = {}
    all_restore: set[str] = set()
    all_clean: dict[str, str] = {}
    all_chap: dict[str, str] = {}
    all_detail: dict[str, dict] = {}
    next_look = 1

    for ch_items in chunks:
        try:
            d_map, r_set, cl_map, cp_map, dt_map = _llm_refine_chunk(ch_items, options, llm, look_start_num=next_look)
            all_del.update(d_map)
            all_restore.update(r_set)
            all_clean.update(cl_map)
            all_chap.update(cp_map)
            all_detail.update(dt_map)
            next_look += max(1 if len(chunks) > 1 else 0, len(cp_map))
        except Exception:
            if len(chunks) > 1:
                next_look += 1
            continue

    updated = []
    for it in items:
        row = dict(it)
        sid = row['id']
        if sid in all_restore:
            row['keep'] = True
            row['category'] = 'keep'
            row['reason'] = '核心讲解'
        if sid in all_del:
            dec = all_del[sid]
            cat = str(dec.get('category') or 'filler')
            if cat not in ('duplicate', 'filler'):
                cat = 'filler'
            if cat == 'duplicate' and not options.get('remove_duplicates', True):
                pass
            elif cat == 'filler' and not options.get('remove_fillers', True):
                pass
            else:
                row['keep'] = False
                row['category'] = cat
                row['reason'] = str(dec.get('reason') or ('语义重复/口误重说' if cat == 'duplicate' else '口癖/无效内容'))[:60]
        if sid in all_clean:
            row['display_text'] = all_clean[sid]
        row['chapter_badge'] = all_chap.get(sid, '') if row['keep'] else ''
        if row['keep'] and sid in all_detail:
            row['detail_zoom'] = True
            row['detail_target'] = all_detail[sid]['target']
            row['detail_label'] = all_detail[sid]['label']
        elif not row['keep']:
            row['detail_zoom'] = False
            row['detail_label'] = ''
        updated.append(row)

    if not any(x['keep'] for x in updated) and updated:
        updated[0]['keep'] = True
        updated[0]['category'] = 'keep'
        updated[0]['reason'] = '保底保留'

    _fallback_chapters(updated)
    _auto_detect_detail_segments(updated)
    return updated


def compute_timeline_and_stats(segments: list[dict], options: dict, asset_durations: dict[str, int], fallback_dur_ms: int = 0):
    """Compute kept clip timeline across 1 or multiple source videos, micro-zoom, chapters & compression stats."""
    max_pause_ms = max(80, min(1500, int(options.get('max_pause_ms') or 220)))
    trim_pauses = bool(options.get('trim_pauses', True))
    micro_zoom = bool(options.get('micro_zoom', True))
    fps = 30
    outro_source_tail_ms = 580   # Real settling video + full vocal breath tail after final word
    outro_hold_frames = 24       # +0.80s smooth composed hold & gentle BGM fade -> ~1.38s total natural outro buffer!

    total_orig_ms = sum(int(v) for v in asset_durations.values()) if asset_durations else int(fallback_dur_ms)
    kept = [s for s in segments if s.get('keep')]

    # Map every segment to the immediate next raw segment (including deleted ones!) in the same source asset
    # so generous sentence-end tails never bleed into an adjacent deleted retake.
    next_raw_start_by_id: dict[str, int] = {}
    by_asset_raw: dict[str, list[dict]] = {}
    for s in segments:
        by_asset_raw.setdefault(s.get('asset_id') or '', []).append(s)
    for aid_key, raw_list in by_asset_raw.items():
        raw_sorted = sorted(raw_list, key=lambda x: (int(x['start_ms']), int(x['index'])))
        for ri in range(len(raw_sorted) - 1):
            cur_id = raw_sorted[ri]['id']
            nxt_st = int(raw_sorted[ri + 1]['start_ms'])
            if nxt_st > int(raw_sorted[ri]['end_ms']):
                next_raw_start_by_id[cur_id] = nxt_st

    clips = []
    chapters = []
    zoom_idx = 0

    for idx, seg in enumerate(kept):
        is_last_kept = (idx == len(kept) - 1)
        aid = seg.get('asset_id') or ''
        aname = seg.get('asset_name') or ''
        a_dur = int(asset_durations.get(aid) or fallback_dur_ms or 3600000)
        s0 = int(seg['start_ms'])
        e0 = int(seg['end_ms'])
        prev_seg = kept[idx - 1] if idx > 0 else None
        next_seg = kept[idx + 1] if idx + 1 < len(kept) else None
        same_prev_asset = prev_seg is not None and (prev_seg.get('asset_id') or '') == aid
        same_next_asset = next_seg is not None and (next_seg.get('asset_id') or '') == aid
        chap_badge = str(seg.get('chapter_badge') or '').strip()

        pad_lead = 65
        is_major_break = (
            is_last_kept
            or (not same_next_asset)
            or bool(re.search(r'[。！？!?]$', str(seg.get('text') or '').strip()))
            or (same_next_asset and int(next_seg['start_ms']) - e0 >= 900)
        )
        if is_last_kept:
            desired_tail = outro_source_tail_ms
        elif is_major_break:
            desired_tail = 240
        else:
            desired_tail = 145

        max_safe_end = a_dur
        nxt_raw_st = next_raw_start_by_id.get(seg['id'])
        if nxt_raw_st is not None:
            max_safe_end = min(max_safe_end, max(e0 + 40, nxt_raw_st - 35))
        if same_next_asset:
            max_safe_end = min(max_safe_end, max(e0 + 40, (e0 + int(next_seg['start_ms'])) // 2 if int(next_seg['start_ms']) < e0 + desired_tail else int(next_seg['start_ms']) - 30))

        target_src_end = min(max_safe_end, e0 + desired_tail)
        target_src_end = max(min(a_dur, e0 + 45), target_src_end)

        if same_prev_asset:
            raw_gap = s0 - int(prev_seg['end_ms'])
            contiguous_index = (int(seg['index']) == int(prev_seg['index']) + 1)
            if contiguous_index and raw_gap >= 0 and (not trim_pauses or raw_gap <= max(max_pause_ms + 680, 900)):
                prev_clip = clips[-1]
                new_src_end = max(prev_clip['source_end_ms'], target_src_end)
                prev_clip['source_end_ms'] = new_src_end
                prev_clip['segment_ids'].append(seg['id'])
                prev_clip['_raw_cues'].append(
                    dict(
                        id=seg['id'],
                        src_start_ms=s0,
                        src_end_ms=e0,
                        is_final=is_last_kept,
                        text=seg.get('display_text') or seg['text'],
                        chapter_badge=chap_badge,
                        detail_zoom=bool(seg.get('detail_zoom')),
                        detail_label=str(seg.get('detail_label') or ''),
                        detail_target=str(seg.get('detail_target') or ''),
                    )
                )
                if chap_badge and not prev_clip.get('chapter_badge'):
                    prev_clip['chapter_badge'] = chap_badge
                continue
            else:
                zoom_idx += 1
        elif prev_seg is not None:
            zoom_idx = 0

        src_s = max(0, s0 - pad_lead)
        if same_prev_asset and src_s < int(prev_seg['end_ms']):
            src_s = max(0, (int(prev_seg['end_ms']) + s0) // 2)
        src_e = target_src_end
        if src_e <= src_s + 100:
            src_e = min(a_dur, src_s + 180)
        zoom = (1.11 if (zoom_idx % 2 == 1) else 1.00) if micro_zoom else 1.00
        is_source_switch = bool(prev_seg is not None and not same_prev_asset)
        clip = dict(
            index=len(clips),
            asset_id=aid,
            asset_name=aname,
            source_start_ms=src_s,
            source_end_ms=src_e,
            zoom=zoom,
            transition='dissolve' if is_source_switch else 'cut',
            chapter_badge=chap_badge,
            segment_ids=[seg['id']],
            _raw_cues=[
                dict(
                    id=seg['id'],
                    src_start_ms=s0,
                    src_end_ms=e0,
                    is_final=is_last_kept,
                    text=seg.get('display_text') or seg['text'],
                    chapter_badge=chap_badge,
                    detail_zoom=bool(seg.get('detail_zoom')),
                    detail_label=str(seg.get('detail_label') or ''),
                    detail_target=str(seg.get('detail_target') or ''),
                )
            ],
        )
        clips.append(clip)

    # Second pass: optional silent 0.80s cover intro (0.45s hold + 0.35s curtain reveal) + exact 30fps frame quantization
    enable_detail_zoom = bool(options.get('detail_zoom_enabled', True))
    peak_detail_zoom = max(1.18, min(1.65, float(options.get('detail_zoom_scale') or 1.36)))
    cover_intro_frames = 3 if (bool(options.get('cover_enabled', True)) and clips) else 0
    cover_intro_ms = round(cover_intro_frames * 1000.0 / fps)
    detail_zooms = []
    frame_cursor = cover_intro_frames
    for c_idx, clip in enumerate(clips):
        is_final_clip = (c_idx == len(clips) - 1)
        src_span_ms = max(120, int(clip['source_end_ms']) - int(clip['source_start_ms']))
        src_frames = max(4, round(src_span_ms * fps / 1000.0))
        hold_frames = outro_hold_frames if is_final_clip else 0
        tot_frames = src_frames + hold_frames

        tl_start_ms = round(frame_cursor * 1000.0 / fps)
        frame_cursor += tot_frames
        tl_end_ms = round(frame_cursor * 1000.0 / fps)
        dur_ms = tl_end_ms - tl_start_ms

        clip['source_frames'] = src_frames
        clip['outro_hold_frames'] = hold_frames
        clip['outro_hold_ms'] = round(hold_frames * 1000.0 / fps)
        clip['frames'] = tot_frames
        clip['duration_ms'] = dur_ms
        clip['timeline_start_ms'] = tl_start_ms
        clip['timeline_end_ms'] = tl_end_ms

        cues_out = []
        raw_d_wins = []
        raw_cues_list = clip.pop('_raw_cues', [])
        for rc in raw_cues_list:
            cs = tl_start_ms + max(0, int(rc['src_start_ms']) - int(clip['source_start_ms']))
            extra_read = 300 if rc.get('is_final') else 60
            max_cue_end = (tl_end_ms - max(450, clip['outro_hold_ms'])) if rc.get('is_final') else tl_end_ms
            ce = min(max_cue_end, tl_start_ms + max(120, int(rc['src_end_ms']) - int(clip['source_start_ms']) + extra_read))
            ce = max(cs + 120, ce)
            cues_out.append(dict(id=rc['id'], start_ms=cs, end_ms=ce, text=rc['text']))
            if rc.get('chapter_badge'):
                chapters.append(
                    dict(
                        segment_id=rc['id'],
                        badge=rc['chapter_badge'],
                        start_ms=cs,
                        end_ms=cs + 3400,
                    )
                )
            if enable_detail_zoom and rc.get('detail_zoom') and src_frames >= 66:
                lead_margin = 8 if src_frames >= 96 else 3
                safe_end_f = max(60, src_frames - lead_margin)
                f_st = max(lead_margin, round((int(rc['src_start_ms']) - int(clip['source_start_ms']) - 320) * fps / 1000.0))
                raw_fe = round((int(rc['src_end_ms']) - int(clip['source_start_ms']) + 420) * fps / 1000.0)
                f_ed = min(safe_end_f, max(f_st + 110, min(f_st + 165, raw_fe)))
                if f_ed - f_st < 66 and safe_end_f - lead_margin >= 66:
                    f_st = max(lead_margin, f_ed - 96)
                if f_ed - f_st >= 62:
                    mid_src_ms = (int(rc['src_start_ms']) + int(rc['src_end_ms'])) // 2
                    fx, fy = _locate_garment_detail_focus(
                        clip['asset_id'],
                        mid_src_ms,
                        rc.get('detail_target') or 'chest',
                        peak_detail_zoom,
                    )
                    lbl = str(rc.get('detail_label') or '单品工艺细节').strip()[:14]
                    raw_d_wins.append(
                        dict(
                            segment_id=rc['id'],
                            clip_start_frame=f_st,
                            clip_end_frame=f_ed,
                            fx=fx,
                            fy=fy,
                            zoom=round(peak_detail_zoom, 3),
                            label=lbl,
                            target=rc.get('detail_target') or 'chest',
                        )
                    )

        # Merge adjacent detail windows inside the same clip so consecutive detail clauses glide smoothly as one
        merged_wins = []
        for dw in raw_d_wins:
            if merged_wins and dw['clip_start_frame'] <= merged_wins[-1]['clip_end_frame'] + 8:
                prev_dw = merged_wins[-1]
                prev_dw['clip_end_frame'] = min(src_frames, max(prev_dw['clip_end_frame'], dw['clip_end_frame']))
            else:
                merged_wins.append(dict(dw))

        for dw in merged_wins:
            span_f = dw['clip_end_frame'] - dw['clip_start_frame']
            # Slow silky cinema dolly: ~0.95s-1.40s push-in & pull-out (never sudden snap!)
            ramp_f = max(26, min(42, int(span_f * 0.36)))
            dw['ramp_frames'] = ramp_f
            dw['ramp_ms'] = round(ramp_f * 1000.0 / fps)
            dw['start_ms'] = tl_start_ms + round(dw['clip_start_frame'] * 1000.0 / fps)
            dw['end_ms'] = tl_start_ms + round(dw['clip_end_frame'] * 1000.0 / fps)
            detail_zooms.append(dict(dw, clip_index=c_idx))

        clip['detail_windows'] = merged_wins
        clip['cues'] = cues_out

    cursor_ms = round(frame_cursor * 1000.0 / fps)

    # Clamp chapter pill end times to total timeline duration and prevent overlap
    min_chap_st = (cover_intro_ms + 120) if cover_intro_ms > 0 else 0
    for i, ch in enumerate(chapters):
        st = max(min_chap_st if ch['start_ms'] < min_chap_st else ch['start_ms'], 0)
        ed = min(cursor_ms, st + 3400)
        if i + 1 < len(chapters):
            ed = min(ed, max(st + 1200, chapters[i + 1]['start_ms'] - 150))
        ch['start_ms'] = st
        ch['end_ms'] = max(st + 800, ed) if cursor_ms > st + 800 else cursor_ms

    dup_cnt = sum(1 for s in segments if not s.get('keep') and s.get('category') == 'duplicate')
    fil_cnt = sum(1 for s in segments if not s.get('keep') and s.get('category') == 'filler')
    man_cnt = sum(1 for s in segments if not s.get('keep') and s.get('category') not in ('duplicate', 'filler'))
    saved_ms = max(0, total_orig_ms - cursor_ms)
    return dict(
        original_duration_ms=total_orig_ms,
        output_duration_ms=cursor_ms,
        cover_intro_frames=cover_intro_frames,
        cover_intro_ms=cover_intro_ms,
        total_frames=frame_cursor,
        saved_ms=saved_ms,
        saved_pct=round(saved_ms * 100.0 / total_orig_ms, 1) if total_orig_ms > 0 else 0.0,
        total_segments=len(segments),
        kept_segments=len(kept),
        removed_duplicates=dup_cnt,
        removed_fillers=fil_cnt,
        removed_manual=man_cnt,
        clip_count=len(clips),
        source_video_count=max(1, len(asset_durations)),
        detail_zoom_count=len(detail_zooms),
        detail_zooms=detail_zooms,
        chapters=chapters,
        clips=clips,
    )


def _balanced_single_line_split(text: str, max_chars: int = 12) -> list[str]:
    """Split text into balanced single-line chunks (<=12 chars, zero 1-char orphans, zero 2-line wrap)."""
    clean = captions.display(text)
    n = len(clean)
    if n == 0:
        return []
    if n <= max_chars:
        return [clean]
    # Split into k equal-length chunks (e.g. 13 -> 7+6, 16 -> 8+8, 18 -> 9+9)
    k = (n + max_chars - 1) // max_chars
    base, rem = divmod(n, k)
    out = []
    pos = 0
    for i in range(k):
        ln = base + (1 if i < rem else 0)
        out.append(clean[pos:pos + ln])
        pos += ln
    return [x for x in out if x]


def _build_editorial_cues(clips: list[dict]) -> list[dict]:
    """Split clip cues into guaranteed single-line, strictly non-overlapping clauses so libass NEVER stacks subtitles."""
    raw_cues = []
    for clip in clips:
        for c in clip.get('cues') or []:
            raw_parts = captions.clauses(c.get('text') or '', max_length=12)
            parts = []
            for rp in raw_parts:
                parts.extend(_balanced_single_line_split(rp, 12))
            if not parts:
                continue
            c0, c1 = int(c['start_ms']), int(c['end_ms'])
            if c1 <= c0:
                continue
            weights = [captions.weight(p) for p in parts]
            wsum = max(1, sum(weights))
            prev_t = c0
            acc = 0
            for pi, (ptxt, wv) in enumerate(zip(parts, weights)):
                acc += wv
                nxt_t = c1 if pi == len(parts) - 1 else c0 + round((c1 - c0) * acc / wsum)
                if nxt_t > prev_t:
                    raw_cues.append(dict(start_ms=prev_t, end_ms=nxt_t, text=ptxt, display=captions.display(ptxt)))
                    prev_t = nxt_t

    # Strictly enforce >=20ms gap between consecutive cues so libass collision-avoidance NEVER pushes a line upward!
    raw_cues.sort(key=lambda x: (int(x['start_ms']), int(x['end_ms'])))
    clean_cues = []
    for cue in raw_cues:
        st, ed = int(cue['start_ms']), int(cue['end_ms'])
        if clean_cues:
            prev = clean_cues[-1]
            if prev['end_ms'] > st - 20:
                prev['end_ms'] = max(prev['start_ms'] + 60, st - 20)
            if st < prev['end_ms'] + 15:
                st = prev['end_ms'] + 15
        if ed > st + 40:
            cue['start_ms'] = st
            cue['end_ms'] = ed
            clean_cues.append(cue)
    return clean_cues


def _split_look_badge(badge: str) -> tuple[str, str]:
    """Split 'LOOK 01 · 新中式马甲+毛呢气球裤' into ('LOOK 01', '新中式马甲 + 毛呢气球裤')."""
    text = str(badge or '').strip().replace('{', '(').replace('}', ')')
    if not text:
        return '', ''
    parts = re.split(r'\s*[·•|｜：:]\s*', text, maxsplit=1)
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        eyebrow = parts[0].strip().upper()
        title = re.sub(r'\s*\+\s*', ' + ', parts[1].strip())
        return eyebrow, title
    m = re.match(r'^(LOOK\s*\d+)\s+(.+)$', text, flags=re.IGNORECASE)
    if m:
        return m.group(1).strip().upper(), re.sub(r'\s*\+\s*', ' + ', m.group(2).strip())
    return '', re.sub(r'\s*\+\s*', ' + ', text)


def _build_ass_with_chapters(cues: list[dict], chapters: list[dict], style: dict, width: int, height: int,
                             enable_subs: bool, enable_chapters: bool,
                             detail_zooms: list[dict] | None = None,
                             enable_details: bool = True) -> str:
    base_ass = captions.ass(cues if enable_subs else [], style, width, height)
    dz_list = (detail_zooms or []) if enable_details else []
    ch_list = (chapters or []) if enable_chapters else []
    if not ch_list and not dz_list:
        return base_ass

    scale = min(width, height) / 1080.0
    # Luxury editorial lookbook typography (transparent background, champagne gold accent bar + large Noto Serif CJK title)
    sans_font = 'Noto Sans CJK SC'
    serif_font = 'Noto Serif CJK SC'
    eyebrow_size = max(24, round(34 * scale))
    title_size = max(42, round(60 * scale))
    det_eye_size = max(22, round(32 * scale))
    det_title_size = max(38, round(56 * scale))
    margin_l = max(36, round(width * 0.050))
    margin_v = max(84, round(height * (0.068 if height >= width else 0.075)))
    bar_w = max(4, round(5 * scale))
    bar_h_two = max(72, round(104 * scale))
    bar_h_det = max(68, round(98 * scale))
    bar_h_one = max(44, round(60 * scale))
    text_x = margin_l + max(18, round(24 * scale))
    eyebrow_y = margin_v
    title_y_two = margin_v + max(32, round(43 * scale))
    det_title_dy = max(30, round(40 * scale))
    bar_y = margin_v + max(4, round(6 * scale))
    stack_offset_v = margin_v + bar_h_two + max(30, round(40 * scale))

    # Unified luxury editorial palette: champagne gold (#F0DCC0 -> &H00C0DCF0) + crisp ivory serif (#FFFFFF)
    # Clean semi-opaque dark hairline outline + soft drop shadow guarantees crisp legibility on bright walls & hangers!
    styles_extra = [
        f'Style: LookBar,{sans_font},20,&H00C0DCF0,&H00C0DCF0,&H55000000,&H68000000,0,0,0,0,100,100,0,0,1,0.8,2.2,7,{margin_l},{margin_l},{bar_y},1',
        f'Style: LookEyebrow,{sans_font},{eyebrow_size},&H00C0DCF0,&H00C0DCF0,&H48141210,&H60000000,-1,0,0,0,100,100,6.2,0,1,1.6,2.4,7,{text_x},{margin_l},{eyebrow_y},1',
        f'Style: LookTitle,{serif_font},{title_size},&H00FFFFFF,&H00FFFFFF,&H3E141210,&H62000000,-1,0,0,0,100,100,2.0,0,1,1.8,3.0,7,{text_x},{margin_l},{title_y_two},1',
        f'Style: DetailEyebrow,{sans_font},{det_eye_size},&H00C0DCF0,&H00C0DCF0,&H44141210,&H5E000000,-1,0,0,0,100,100,6.0,0,1,1.6,2.4,7,{text_x},{margin_l},{eyebrow_y},1',
        f'Style: DetailTitle,{serif_font},{det_title_size},&H00FFFFFF,&H00FFFFFF,&H3A141210,&H60000000,-1,0,0,0,100,100,2.2,0,1,1.9,3.2,7,{text_x},{margin_l},{title_y_two},1',
    ]
    base_ass = base_ass.replace(
        '\n\n[Events]\n',
        '\n' + '\n'.join(styles_extra) + '\n\n[Events]\n',
        1,
    )
    extra_events = []
    for ch in ch_list:
        eyebrow, title = _split_look_badge(str(ch.get('badge') or ''))
        st, ed = int(ch.get('start_ms') or 0), int(ch.get('end_ms') or 0)
        if (eyebrow or title) and ed > st + 300:
            t0, t1 = captions.ass_time(st), captions.ass_time(ed)
            if eyebrow and title:
                # Two-tier editorial layout: slim gold bar + tracked LOOK eyebrow + large serif title
                extra_events.append(
                    f'Dialogue: 2,{t0},{t1},LookBar,,0,0,0,,'
                    f'{{\\fad(260,320)\\pos({margin_l},{bar_y})\\p1}}m 0 0 l {bar_w} 0 l {bar_w} {bar_h_two} l 0 {bar_h_two}{{\\p0}}'
                )
                extra_events.append(
                    f'Dialogue: 2,{t0},{t1},LookEyebrow,,0,0,0,,'
                    f'{{\\fad(260,320)\\pos({text_x},{eyebrow_y})\\blur0.5}}{eyebrow}'
                )
                extra_events.append(
                    f'Dialogue: 2,{t0},{t1},LookTitle,,0,0,0,,'
                    f'{{\\fad(260,320)\\pos({text_x},{title_y_two})\\blur0.5}}{title}'
                )
            else:
                single = title or eyebrow
                extra_events.append(
                    f'Dialogue: 2,{t0},{t1},LookBar,,0,0,0,,'
                    f'{{\\fad(260,320)\\pos({margin_l},{bar_y})\\p1}}m 0 0 l {bar_w} 0 l {bar_w} {bar_h_one} l 0 {bar_h_one}{{\\p0}}'
                )
                extra_events.append(
                    f'Dialogue: 2,{t0},{t1},LookTitle,,0,0,0,,'
                    f'{{\\fad(260,320)\\pos({text_x},{eyebrow_y})\\blur0.5}}{single}'
                )
    for dz in dz_list:
        lbl = str(dz.get('label') or '').strip().replace('{', '(').replace('}', ')')
        st = max(920, int(dz.get('start_ms') or 0))
        ed = int(dz.get('end_ms') or 0)
        if lbl and ed > st + 400:
            overlaps_chap = any(not (ed <= int(c['start_ms']) or st >= int(c['end_ms'])) for c in ch_list)
            base_y = stack_offset_v if overlaps_chap else margin_v
            d_bar_y = base_y + max(4, round(6 * scale))
            d_ttl_y = base_y + det_title_dy
            t0, t1 = captions.ass_time(st), captions.ass_time(ed)
            extra_events.append(
                f'Dialogue: 2,{t0},{t1},LookBar,,0,0,0,,'
                f'{{\\fad(360,420)\\pos({margin_l},{d_bar_y})\\p1}}m 0 0 l {bar_w} 0 l {bar_w} {bar_h_det} l 0 {bar_h_det}{{\\p0}}'
            )
            extra_events.append(
                f'Dialogue: 2,{t0},{t1},DetailEyebrow,,0,0,0,,'
                f'{{\\fad(360,420)\\pos({text_x},{base_y})\\blur0.4}}DETAIL'
            )
            extra_events.append(
                f'Dialogue: 2,{t0},{t1},DetailTitle,,0,0,0,,'
                f'{{\\fad(360,420)\\pos({text_x},{d_ttl_y})\\blur0.4}}{lbl}'
            )
    if extra_events:
        base_ass = base_ass.rstrip('\n') + '\n' + '\n'.join(extra_events) + '\n'
    return base_ass


def create_project(asset_ids: list[str], options: dict | None, llm, custom_name: str = ''):
    clean_ids = []
    for x in asset_ids:
        s = str(x or '').strip()
        if s and s not in clean_ids:
            clean_ids.append(s)
    if not clean_ids:
        raise ValueError('请选择至少 1 条已转写的讲解素材')

    opts = _normalize_options(options)
    with closing(connect()) as db:
        qmarks = ','.join('?' for _ in clean_ids)
        rows = db.execute(f'SELECT * FROM assets WHERE id IN ({qmarks})', tuple(clean_ids)).fetchall()
        by_id = {r['id']: r for r in rows}
        ordered_rows = [by_id[i] for i in clean_ids if i in by_id]
        if not ordered_rows:
            raise LookupError('所选讲解素材不存在')
        not_ready = [r['name'] for r in ordered_rows if r['transcript_status'] != 'done']
        if not_ready:
            raise ValueError(f"素材尚未完成语音转写：{', '.join(not_ready)}")

    dropped_dups: list[dict] = []
    if len(ordered_rows) > 1 and opts.get('auto_order_clips', True):
        ordered_rows, dropped_dups = _dedupe_same_recording_assets(ordered_rows)
        ordered_rows = _order_assets_by_narrative(ordered_rows, llm=llm)

    final_ids = [r['id'] for r in ordered_rows]
    dur_map = {r['id']: int(r['duration_ms'] or 0) for r in ordered_rows}
    raw_segs = _flatten_multi_asset_segments(ordered_rows)

    items = _rule_based_optimize(raw_segs, opts)
    items = _llm_refine_optimize(items, opts, llm)
    stats = compute_timeline_and_stats(items, opts, dur_map)
    stats['editorial_cues'] = _build_editorial_cues(stats['clips'])
    if dropped_dups:
        stats['skipped_duplicate_assets'] = dropped_dups

    first = ordered_rows[0]
    store, shoot_date = first['store'], first['shoot_date']
    if custom_name.strip():
        proj_name = custom_name.strip()[:60]
    else:
        proj_name = f"{store} · {shoot_date}"

    pid = uid()[:16]
    ts = now()
    with closing(connect()) as db:
        db.execute(
            """INSERT INTO projects(
                id, asset_id, asset_ids_json, name, store, shoot_date, status,
                options_json, segments_json, stats_json, created_at, updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                pid, final_ids[0], dumps(final_ids), proj_name, store, shoot_date, 'ready',
                dumps(opts), dumps(items), dumps(stats), ts, ts,
            ),
        )
        db.commit()

    # Auto-seed tailored LLM cover copy so Cover Studio immediately reflects the real spoken outfits
    try:
        COVERS.auto_seed_copy(pid, llm=llm)
    except Exception:
        pass
    return get_project_dict(pid)


def reanalyze_project(pid: str, options: dict | None, llm, new_asset_ids: list[str] | None = None):
    with closing(connect()) as db:
        prow = db.execute('SELECT * FROM projects WHERE id=?', (pid,)).fetchone()
        if not prow:
            raise LookupError('精剪工程不存在')
        aids = [str(x).strip() for x in (new_asset_ids or _project_asset_ids(prow)) if str(x).strip()]
        qmarks = ','.join('?' for _ in aids)
        rows = db.execute(f'SELECT * FROM assets WHERE id IN ({qmarks})', tuple(aids)).fetchall()
        by_id = {r['id']: r for r in rows}
        ordered_rows = [by_id[i] for i in aids if i in by_id]
        if not ordered_rows:
            raise LookupError('关联原片不存在')
        opts = _normalize_options({**json.loads(prow['options_json'] or '{}'), **(options or {})})

    dropped_dups: list[dict] = []
    if len(ordered_rows) > 1 and new_asset_ids is None and opts.get('auto_order_clips', True):
        ordered_rows, dropped_dups = _dedupe_same_recording_assets(ordered_rows)
        ordered_rows = _order_assets_by_narrative(ordered_rows, llm=llm)

    final_ids = [r['id'] for r in ordered_rows]
    dur_map = {r['id']: int(r['duration_ms'] or 0) for r in ordered_rows}
    raw_segs = _flatten_multi_asset_segments(ordered_rows)
    items = _rule_based_optimize(raw_segs, opts)
    items = _llm_refine_optimize(items, opts, llm)
    stats = compute_timeline_and_stats(items, opts, dur_map)
    stats['editorial_cues'] = _build_editorial_cues(stats['clips'])
    if dropped_dups:
        stats['skipped_duplicate_assets'] = dropped_dups

    with closing(connect()) as db:
        db.execute(
            """UPDATE projects SET asset_id=?, asset_ids_json=?, options_json=?, segments_json=?,
               stats_json=?, updated_at=? WHERE id=?""",
            (final_ids[0], dumps(final_ids), dumps(opts), dumps(items), dumps(stats), now(), pid),
        )
        db.commit()
    return get_project_dict(pid)


def reorder_project_assets(pid: str, new_asset_ids: list[str]):
    """Reorder source videos in a multi-clip project while preserving per-sentence keep/edit decisions."""
    with closing(connect()) as db:
        prow = db.execute('SELECT * FROM projects WHERE id=?', (pid,)).fetchone()
        if not prow:
            raise LookupError('精剪工程不存在')
        cur_ids = _project_asset_ids(prow)
        clean_new = [str(x) for x in (new_asset_ids or []) if str(x) in cur_ids]
        for cid in cur_ids:
            if cid not in clean_new:
                clean_new.append(cid)
        qmarks = ','.join('?' for _ in clean_new)
        rows = db.execute(f'SELECT * FROM assets WHERE id IN ({qmarks})', tuple(clean_new)).fetchall()
        by_id = {r['id']: r for r in rows}
        dur_map = {aid: int(by_id[aid]['duration_ms'] or 0) for aid in clean_new if aid in by_id}
        opts = _normalize_options(json.loads(prow['options_json'] or '{}'))
        segs = json.loads(prow['segments_json'] or '[]')

        grouped = {aid: [] for aid in clean_new}
        for s in segs:
            aid = s.get('asset_id') or cur_ids[0]
            if aid in grouped:
                grouped[aid].append(s)

        reordered = []
        for a_order, aid in enumerate(clean_new):
            for s in grouped.get(aid, []):
                ns = dict(s)
                ns['index'] = len(reordered)
                ns['id'] = f'S{len(reordered) + 1}'
                ns['asset_order'] = a_order
                reordered.append(ns)

        stats = compute_timeline_and_stats(reordered, opts, dur_map)
        stats['editorial_cues'] = _build_editorial_cues(stats['clips'])
        db.execute(
            """UPDATE projects SET asset_id=?, asset_ids_json=?, segments_json=?, stats_json=?, updated_at=?
               WHERE id=?""",
            (clean_new[0], dumps(clean_new), dumps(reordered), dumps(stats), now(), pid),
        )
        db.commit()
    return get_project_dict(pid)


def update_project_segments(pid: str, body: dict):
    with closing(connect()) as db:
        prow = db.execute('SELECT * FROM projects WHERE id=?', (pid,)).fetchone()
        if not prow:
            raise LookupError('精剪工程不存在')
        aids = _project_asset_ids(prow)
        qmarks = ','.join('?' for _ in aids)
        rows = db.execute(f'SELECT * FROM assets WHERE id IN ({qmarks})', tuple(aids)).fetchall()
        if not rows:
            raise LookupError('关联原片不存在')
        dur_map = {r['id']: int(r['duration_ms'] or 0) for r in rows}

        merged_raw_opts = {**json.loads(prow['options_json'] or '{}'), **(body.get('options') or {})}
        if isinstance(body.get('subtitle_style'), dict):
            merged_raw_opts['subtitle_style'] = body['subtitle_style']
        opts = _normalize_options(merged_raw_opts)

        segs = json.loads(prow['segments_json'] or '[]')
        for s in segs:
            if not s.get('asset_id'):
                s['asset_id'] = aids[0]
        if isinstance(body.get('segments'), list):
            patch_by_id = {s.get('id'): s for s in body['segments'] if isinstance(s, dict)}
            for s in segs:
                p = patch_by_id.get(s['id'])
                if not p:
                    continue
                if 'keep' in p:
                    new_keep = bool(p['keep'])
                    if new_keep != s['keep']:
                        s['keep'] = new_keep
                        if new_keep:
                            s['category'] = 'keep'
                            s['reason'] = '手动保留'
                        else:
                            s['category'] = 'manual'
                            s['reason'] = '手动剔除'
                if 'display_text' in p and isinstance(p['display_text'], str):
                    s['display_text'] = p['display_text'].strip()
                if 'chapter_badge' in p and isinstance(p['chapter_badge'], str):
                    s['chapter_badge'] = p['chapter_badge'].strip()[:26]
                if 'detail_zoom' in p:
                    dz_on = bool(p['detail_zoom']) and bool(s.get('keep', True))
                    s['detail_zoom'] = dz_on
                    if dz_on and not s.get('detail_label'):
                        txt_s = str(s.get('display_text') or s.get('text') or '')
                        matched_lbl, matched_tgt = '单品工艺细节', 'chest'
                        for rx, tgt, lbl in DETAIL_RULES:
                            if rx.search(txt_s):
                                matched_tgt, matched_lbl = tgt, lbl
                                break
                        s['detail_target'] = matched_tgt
                        s['detail_label'] = matched_lbl
                if 'detail_label' in p and isinstance(p['detail_label'], str):
                    val_lbl = p['detail_label'].strip()[:14]
                    s['detail_label'] = val_lbl
                    if not val_lbl:
                        s['detail_zoom'] = False
                if 'detail_target' in p and isinstance(p['detail_target'], str):
                    t_val = p['detail_target'].strip().lower()
                    if t_val in ('collar', 'chest', 'fabric', 'waist', 'sleeve', 'hem'):
                        s['detail_target'] = t_val

        stats = compute_timeline_and_stats(segs, opts, dur_map)
        stats['editorial_cues'] = _build_editorial_cues(stats['clips'])
        db.execute(
            "UPDATE projects SET options_json=?, segments_json=?, stats_json=?, updated_at=? WHERE id=?",
            (dumps(opts), dumps(segs), dumps(stats), now(), pid),
        )
        db.commit()
    return get_project_dict(pid)


def export_jianying_package(pid: str, work_dir: Path, name: str | None = None, use_preview: bool = False) -> tuple[Path, dict]:
    """Package an editable Jianying Pro draft ZIP with deduplicated source media, BGM & subtitles."""
    from app.video import video_jianying

    proj = get_project_dict(pid)
    stats = proj.get('stats') or {}
    clips = stats.get('clips') or []
    if not clips:
        raise ValueError('至少保留 1 个讲解片段才能导出剪映草稿')

    opts = proj.get('options') or {}
    aids = proj.get('asset_ids') or [proj['asset_id']]
    with closing(connect()) as db:
        qmarks = ','.join('?' for _ in aids)
        arows = {
            r['id']: r
            for r in db.execute(f'SELECT * FROM assets WHERE id IN ({qmarks})', tuple(aids)).fetchall()
        }

    first_arow = arows.get(aids[0])
    orient = (first_arow['orientation'] if first_arow else 'portrait') or 'portrait'
    width, height = (1080, 1920) if orient == 'portrait' else (1920, 1080)

    paths, sizes, durations = {}, {}, {}
    for aid, r in arows.items():
        src = ORIGINALS / r['rel']
        if use_preview:
            try:
                src = ensure_preview(r)
            except Exception:
                pass
        if not src.is_file():
            raise FileNotFoundError(f"原片不存在：{r['name']}")
        paths[aid] = src
        info = media.probe(src)
        sizes[aid] = (int(info['width']), int(info['height']))
        durations[aid] = int(info['duration_ms'])

    speed = _clamp_playback_speed(opts.get('playback_speed', 1.0))
    shots = []
    for c in clips:
        aid = c.get('asset_id') or aids[0]
        src_dur_ms = int(c['duration_ms'])
        eff_dur_ms = max(100, int(round(src_dur_ms / speed)))
        frames = max(1, round(eff_dur_ms * 30 / 1000.0))
        d_wins = c.get('detail_windows') or []
        eff_zoom = float(d_wins[0]['zoom']) if (d_wins and opts.get('detail_zoom_enabled', True)) else float(c.get('zoom') or 1.0)
        shots.append(
            dict(
                asset_id=aid,
                source_start_ms=int(c['source_start_ms']),
                source_end_ms=int(c['source_end_ms']),
                source_duration_ms=durations.get(aid, 0),
                duration_ms=eff_dur_ms,
                frames=frames,
                playback_rate=speed,
                zoom=eff_zoom,
            )
        )

    cues = _build_editorial_cues(clips)
    intro_shift = int(stats.get('cover_intro_ms') or 0)
    jy_cues = [
        dict(
            start_ms=max(0, int(round((c['start_ms'] - intro_shift) / speed))),
            end_ms=max(100, int(round((c['end_ms'] - intro_shift) / speed))),
            text=c['display'],
        )
        for c in cues
        if c.get('display')
    ]
    plan = dict(
        id=pid,
        width=width,
        height=height,
        duration_ms=max(0, int(round((int(stats.get('output_duration_ms') or 0) - intro_shift) / speed))),
        shots=shots,
        captions=jy_cues if opts.get('subtitles_enabled', True) else [],
        subtitle_style=opts.get('subtitle_style') or dict(sub_style_mod.DEFAULT),
    )

    music_src = _resolve_bgm_path(opts.get('bgm_track')) if opts.get('bgm_enabled', True) else None

    def _build(folder: Path, title: str):
        media_dir = folder / 'media'
        media_dir.mkdir(parents=True, exist_ok=True)
        music_local = None
        if music_src and music_src.is_file():
            music_local = media_dir / f'bgm{music_src.suffix}'
            shutil.copy2(music_src, music_local)
        built = video_jianying.write_draft(plan, paths, sizes, folder, title, narration=None, music=music_local)
        # Deduplicate per-shot video copies in media/ so 30 jump cuts from 1 MOV only store 1 MOV in the ZIP!
        try:
            dc_path = folder / 'draft_content.json'
            payload = json.loads(dc_path.read_text(encoding='utf-8'))
            canonical_by_name: dict[str, Path] = {}
            for vmat in payload.get('materials', {}).get('videos', []):
                vpath = Path(vmat.get('path') or '')
                orig_name = re.sub(r'^\d{3}-', '', vpath.name)
                canon = canonical_by_name.get(orig_name)
                if canon is None:
                    canon = media_dir / orig_name
                    if vpath.is_file() and vpath != canon:
                        vpath.replace(canon)
                    canonical_by_name[orig_name] = canon
                else:
                    if vpath.is_file() and vpath != canon:
                        vpath.unlink(missing_ok=True)
                vmat['path'] = str(canon).replace('\\', '/')
                vmat['material_name'] = canon.name
            # Apply upper-center micro-zoom scale to Jianying video segments too
            v_tracks = [t for t in payload.get('tracks', []) if t.get('type') == 'video']
            if v_tracks:
                for seg_item, shot_meta in zip(v_tracks[0].get('segments', []), shots):
                    z = float(shot_meta.get('zoom') or 1.0)
                    if z > 1.001 and isinstance(seg_item.get('clip'), dict):
                        seg_item['clip']['scale'] = {'x': round(z, 3), 'y': round(z, 3)}
                        seg_item['clip']['transform'] = {'x': 0.0, 'y': round(-(z - 1.0) * 0.44, 4)}
            # Write our Cover Studio cover as draft_cover.jpg if available
            try:
                cov_path, _ = COVERS.render(pid, thumb=False)
                if cov_path.is_file():
                    shutil.copy2(cov_path, folder / 'draft_cover.jpg')
            except Exception:
                pass
            dc_path.write_text(json.dumps(payload, ensure_ascii=False, indent=4), encoding='utf-8')
        except Exception:
            pass
        return built

    draft_title = name or f"博主讲解-{proj.get('store') or '门店'}-{proj.get('shoot_date') or ''}-{pid[:6]}"
    return video_jianying.package_draft(work_dir, draft_title, _build, use_preview=use_preview)


def export_jianying_zip(pid: str, work_dir: Path) -> Path:
    archive, _ = export_jianying_package(pid, work_dir)
    return archive


def _blogger_jianying_jobs():
    from app.video.video_jianying import AsyncJianyingJobs
    return AsyncJianyingJobs(
        CACHE / 'jianying_packages',
        export_jianying_package,
        lambda pid, jid: f'{PREFIX}projects/{pid}/jianying-drafts/{jid}/download',
        thread_name='blogger-jianying',
    )


JIANYING_JOBS = _blogger_jianying_jobs()


def _build_detail_zoompan_vf(width: int, height: int, fps: int, base_zoom: float, detail_windows: list[dict]) -> list[str]:
    """Build 2.5x supersampled sub-pixel cubic smoothstep keyframe push-in FFmpeg filter chain."""
    ss_w = int(round(width * 2.5))
    ss_h = int(round(height * 2.5))
    if ss_w % 2:
        ss_w += 1
    if ss_h % 2:
        ss_h += 1

    cx0 = 0.50
    cy0 = (1.0 - 1.0 / base_zoom) * 0.28 + 0.5 / base_zoom

    z_terms = [f'{base_zoom:.4f}']
    cx_terms = [f'{cx0:.5f}']
    cy_terms = [f'{cy0:.5f}']

    for dw in detail_windows:
        f0 = int(dw['clip_start_frame'])
        f1 = int(dw['clip_end_frame'])
        ramp = max(18, int(dw.get('ramp_frames') or 32))
        pz = float(dw.get('zoom') or 1.36)
        fx = float(dw.get('fx') or 0.50)
        fy = float(dw.get('fy') or 0.58)
        u_expr = f'min(clip((on-{f0})/{ramp},0,1),clip(({f1}-on)/{ramp},0,1))'
        # Quintic smootherstep u^3*(u*(6u-15)+10) -> zero-jerk silky start & stop!
        a_expr = f'(st(0,{u_expr})*0+ld(0)*ld(0)*ld(0)*(ld(0)*(ld(0)*6-15)+10))'
        z_terms.append(f'({pz - base_zoom:.4f})*{a_expr}')
        cx_terms.append(f'({fx - cx0:.5f})*{a_expr}')
        cy_terms.append(f'({fy - cy0:.5f})*{a_expr}')

    z_str = '+'.join(z_terms)
    cx_str = '+'.join(cx_terms)
    cy_str = '+'.join(cy_terms)
    x_str = f'clip(iw*({cx_str})-iw/(2*zoom),0,iw-iw/zoom)'
    y_str = f'clip(ih*({cy_str})-ih/(2*zoom),0,ih-ih/zoom)'

    return [
        f'fps={fps},setpts=PTS-STARTPTS',
        f'scale={ss_w}:{ss_h}:force_original_aspect_ratio=increase:flags=lanczos',
        f'crop={ss_w}:{ss_h}:(iw-{ss_w})/2:(ih-{ss_h})/2',
        f"zoompan=z='{z_str}':x='{x_str}':y='{y_str}':d=1:s={width}x{height}:fps={fps}",
        'unsharp=5:5:0.35:5:5:0.0',
        'setsar=1,setpts=PTS-STARTPTS,format=yuv420p',
    ]


def _update_export(pid: str, status: str, progress: int, stage: str, error: str = '', export_file: str = '', size: int = 0):
    with closing(connect()) as db:
        db.execute(
            """UPDATE projects SET export_status=?, export_progress=?, export_stage=?, export_error=?,
               export_file=COALESCE(NULLIF(?, ''), export_file), export_size=CASE WHEN ?>0 THEN ? ELSE export_size END,
               updated_at=? WHERE id=?""",
            (status, progress, stage, error, export_file, size, size, now(), pid),
        )
        db.commit()


_vocal_lock = threading.Lock()


def _ensure_clean_vocals(source: Path, file_hash: str) -> Path | None:
    """Two-stage GPU vocal isolation (HDemucs + MossFormer2_SE_48K) + warm de-harished broadcast mastering."""
    if not file_hash:
        return None
    CACHE.mkdir(parents=True, exist_ok=True)
    cached = CACHE / f'{file_hash}-vocals-v4.wav'
    if cached.is_file() and cached.stat().st_size > 4096:
        return cached
    with _vocal_lock:
        if cached.is_file() and cached.stat().st_size > 4096:
            return cached
        tmp_out = CACHE / f'{file_hash}-vocals-v4.tmp.{os.getpid()}.wav'
        worker = PROJECT_ROOT / 'app' / 'video' / 'blogger_vocal_enhance.py'
        tts_py = Path('/home/chenming/miniconda3/envs/stitch-tts/bin/python')
        py_bin = str(tts_py) if tts_py.is_file() else sys.executable
        try:
            res = subprocess.run(
                [py_bin, str(worker), str(source), str(tmp_out), media.binary('ffmpeg')],
                capture_output=True, text=True, timeout=600,
            )
            if res.returncode == 0 and tmp_out.is_file() and tmp_out.stat().st_size > 4096:
                tmp_out.replace(cached)
                return cached
        except Exception:
            pass
        tmp_out.unlink(missing_ok=True)
        # Graceful fallback: gentle de-harished spectral cleanup if GPU worker fails
        try:
            fallback_af = (
                'highpass=f=75,afftdn=nr=10:nf=-32,'
                'equalizer=f=220:t=q:w=1.0:g=1.4,'
                'equalizer=f=2800:t=q:w=1.5:g=-2.2,'
                'equalizer=f=5200:t=q:w=1.8:g=-1.8,'
                'highshelf=f=9000:g=-1.5,'
                'acompressor=threshold=-21dB:ratio=2.4:attack=15:release=220:knee=6:makeup=2,'
                'aresample=48000,aformat=channel_layouts=stereo'
            )
            media.run(
                [media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-y', '-i', str(source), '-vn',
                 '-af', fallback_af, '-c:a', 'pcm_s16le', '-ar', '48000', '-ac', '2', str(tmp_out)],
                600,
            )
            if tmp_out.is_file() and tmp_out.stat().st_size > 4096:
                tmp_out.replace(cached)
                return cached
        except Exception:
            tmp_out.unlink(missing_ok=True)
    return None

def _run_export(pid: str):
    try:
        _update_export(pid, 'running', 5, '读取精剪片段与多源原片信息')
        with closing(connect()) as db:
            prow = db.execute('SELECT * FROM projects WHERE id=?', (pid,)).fetchone()
            if not prow:
                return
            aids = _project_asset_ids(prow)
            qmarks = ','.join('?' for _ in aids)
            arows = {
                r['id']: r
                for r in db.execute(f'SELECT * FROM assets WHERE id IN ({qmarks})', tuple(aids)).fetchall()
            }
            if not arows:
                raise FileNotFoundError('原片不存在')
            opts = _normalize_options(json.loads(prow['options_json'] or '{}'))
            segs = json.loads(prow['segments_json'] or '[]')

        for s in segs:
            if not s.get('asset_id'):
                s['asset_id'] = aids[0]

        sources: dict[str, Path] = {}
        clean_vocals: dict[str, Path] = {}
        tones: dict[str, str] = {}
        has_audios: dict[str, bool] = {}
        mirror_map: dict[str, bool] = {}
        dur_map: dict[str, int] = {}
        denoise_on = bool(opts.get('denoise_enabled', True))
        for a_idx, aid in enumerate(aids):
            r = arows.get(aid)
            if not r:
                continue
            src = ORIGINALS / r['rel']
            if not src.is_file():
                raise FileNotFoundError(f"原片文件缺失：{r['name']}")
            sources[aid] = src
            if denoise_on and bool(json.loads(r['media_json'] or '{}').get('has_audio', True)):
                _update_export(pid, 'running', 6 + a_idx, f'AI 人声分离过滤店内杂音 ({a_idx + 1}/{len(aids)})')
                fhash = (r['file_hash'] if 'file_hash' in r.keys() else (r['hash'] if 'hash' in r.keys() else '')) or aid
                cv = _ensure_clean_vocals(src, fhash)
                if cv and cv.is_file():
                    clean_vocals[aid] = cv
            tones[aid] = hdr_to_sdr(source_transfer(src))
            m = json.loads(r['media_json'] or '{}')
            has_audios[aid] = bool(m.get('has_audio', True))
            mirror_map[aid] = bool(r['mirror_fix']) if 'mirror_fix' in r.keys() else True
            dur_map[aid] = int(r['duration_ms'] or 0)

        first_row = arows[aids[0]]
        orient = first_row['orientation'] or 'portrait'
        stats = compute_timeline_and_stats(segs, opts, dur_map)
        clips = stats['clips']
        if not clips:
            raise ValueError('至少需要保留 1 个讲解片段才能导出')

        width, height = (1080, 1920) if orient == 'portrait' else (1920, 1080)
        fps = 30
        out_name = f'{pid}.mp4'
        final_out = EXPORTS / out_name

        with tempfile.TemporaryDirectory(prefix='blogger-exp-') as tmpdir:
            work = Path(tmpdir)
            enable_cover = bool(opts.get('cover_enabled', True))
            cover_img = None
            if enable_cover:
                try:
                    cover_src = COVERS.render_for_canvas(pid, width, height)
                    if cover_src and cover_src.is_file():
                        cover_img = work / 'cover.jpg'
                        shutil.copy2(cover_src, cover_img)
                except Exception:
                    cover_img = None
            if enable_cover and cover_img is None:
                stats = compute_timeline_and_stats(segs, {**opts, 'cover_enabled': False}, dur_map)
                clips = stats['clips']

            part_files = []
            cover_intro_frames = int(stats.get('cover_intro_frames') or 0) if cover_img is not None else 0
            total_project_frames = 0

            # Prepend completely silent 0.80s cover intro (0.45s hold + 0.35s curtain reveal) before Clip 0 speaks!
            if cover_intro_frames > 0:
                _update_export(pid, 'running', 7, '渲染无声首帧封面开场（防抢话缓冲）')
                clip0 = clips[0]
                aid0 = clip0.get('asset_id') or aids[0]
                src0 = sources[aid0]
                tone0 = tones.get(aid0) or ''
                zoom0 = float(clip0.get('zoom') or 1.0)
                sw0 = int(round(width * zoom0))
                sh0 = int(round(height * zoom0))
                if sw0 % 2:
                    sw0 += 1
                if sh0 % 2:
                    sh0 += 1
                vf0_parts = []
                if tone0:
                    vf0_parts.append(tone0.rstrip(','))
                vf0_parts.extend([
                    f'scale={sw0}:{sh0}:force_original_aspect_ratio=increase:flags=lanczos',
                    f'crop={width}:{height}:(iw-{width})/2:(ih-{height})*0.28',
                    'setsar=1,format=yuv420p',
                    'trim=start_frame=0:end_frame=1',
                    f'loop=loop={cover_intro_frames - 1}:size=1:start=0',
                    f'setpts=N/{fps}/TB',
                ])
                intro_s = cover_intro_frames / float(fps)
                part_cover = work / 'part_cover.mov'
                media.run(
                    [
                        media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
                        '-ss', f"{clip0['source_start_ms'] / 1000.0:.4f}", '-i', str(src0),
                        '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo',
                        '-map', '0:v:0', '-map', '1:a:0',
                        '-vf', ','.join(vf0_parts),
                        '-af', f'atrim=0:{intro_s:.6f},asetpts=N/SR/TB',
                        '-r', str(fps), '-frames:v', str(cover_intro_frames),
                        '-c:v', 'libx264', '-preset', 'medium', '-crf', '19', '-pix_fmt', 'yuv420p',
                        '-c:a', 'pcm_s16le', '-ar', '48000', '-ac', '2',
                        '-video_track_timescale', '30000', str(part_cover),
                    ],
                    300,
                )
                part_files.append(part_cover)
                total_project_frames += cover_intro_frames

            for idx, clip in enumerate(clips):
                is_final_clip = (idx == len(clips) - 1)
                aid = clip.get('asset_id') or aids[0]
                source = sources[aid]
                tone = tones.get(aid) or ''
                has_aud = has_audios.get(aid, True)
                pct = 8 + round(62 * idx / max(1, len(clips)))
                _update_export(pid, 'running', pct, f'渲染精剪镜头 {idx + 1}/{len(clips)}（{clip["zoom"]:.2f}x）')

                ss = clip['source_start_ms'] / 1000.0
                src_frames = int(clip.get('source_frames') or max(4, round((clip['source_end_ms'] - clip['source_start_ms']) * fps / 1000.0)))
                hold_frames = int(clip.get('outro_hold_frames') or (24 if is_final_clip else 0))
                tot_frames = src_frames + hold_frames
                total_project_frames += tot_frames

                src_dur_s = src_frames / float(fps)
                tot_dur_s = tot_frames / float(fps)

                zoom = float(clip.get('zoom') or 1.0)
                d_wins = (clip.get('detail_windows') or []) if opts.get('detail_zoom_enabled', True) else []

                is_mirrored = bool(mirror_map.get(aid, True))
                vf_parts = []
                if tone:
                    vf_parts.append(tone.rstrip(','))
                if is_mirrored:
                    # 仅对原始画面做水平翻正（位于推镜、字幕与 LOOK/DETAIL 叠加之前，保证所有文字正向）
                    vf_parts.append('hflip')

                if d_wins:
                    eff_wins = [
                        dict(dw, fx=round(1.0 - float(dw.get('fx') or 0.50), 4))
                        for dw in d_wins
                    ] if is_mirrored else d_wins
                    _update_export(
                        pid, 'running', pct,
                        f'渲染细节丝滑推镜 {idx + 1}/{len(clips)}（{d_wins[0]["label"]} · {d_wins[0]["zoom"]:.2f}x）',
                    )
                    vf_parts.extend(_build_detail_zoompan_vf(width, height, fps, zoom, eff_wins))
                else:
                    sw = int(round(width * zoom))
                    sh = int(round(height * zoom))
                    if sw % 2:
                        sw += 1
                    if sh % 2:
                        sh += 1
                    vf_parts.append(f'scale={sw}:{sh}:force_original_aspect_ratio=increase:flags=lanczos')
                    vf_parts.append(f'crop={width}:{height}:(iw-{width})/2:(ih-{height})*0.28')
                    vf_parts.append(f'fps={fps},setpts=PTS-STARTPTS,setsar=1,format=yuv420p')

                vf_parts.append('tpad=stop_mode=clone:stop_duration=1.50')

                next_clip = clips[idx + 1] if idx + 1 < len(clips) else None
                if clip.get('transition') == 'dissolve' and tot_dur_s >= 0.6:
                    vf_parts.append('fade=t=in:st=0:d=0.16')
                if next_clip and next_clip.get('transition') == 'dissolve' and tot_dur_s >= 0.6:
                    vf_parts.append(f'fade=t=out:st={max(0.0, tot_dur_s - 0.14):.4f}:d=0.14')
                if is_final_clip and tot_dur_s >= 1.0:
                    # Gentle cinematic outro fade during the last 0.46s of the outro buffer
                    vf_parts.append(f'fade=t=out:st={max(0.0, tot_dur_s - 0.46):.4f}:d=0.46')
                vf = ','.join(vf_parts)

                vocal_src = clean_vocals.get(aid)
                eq_prefix = '' if vocal_src else 'highpass=f=75,equalizer=f=3200:t=q:w=1.2:g=1.4,'
                fade_in_d = min(0.022, src_dur_s / 6.0)
                if is_final_clip:
                    # Full vocal tail through e0 + 400ms, smooth 180ms cosine fade-out before hold, then exact PCM pad
                    vocal_fade_d = min(0.18, max(0.04, src_dur_s * 0.25))
                    vocal_fade_st = max(0.0, src_dur_s - vocal_fade_d)
                    af = (
                        f'{eq_prefix}'
                        f'aresample=48000,aformat=channel_layouts=stereo,'
                        f'atrim=0:{src_dur_s:.6f},asetpts=N/SR/TB,'
                        f'afade=t=in:st=0:d={fade_in_d:.4f}:curve=esin,'
                        f'afade=t=out:st={vocal_fade_st:.4f}:d={vocal_fade_d:.4f}:curve=esin,'
                        f'apad=whole_dur={tot_dur_s:.6f},atrim=0:{tot_dur_s:.6f},asetpts=N/SR/TB'
                    )
                    read_dur_s = src_dur_s
                else:
                    fade_out_d = min(0.024, tot_dur_s / 6.0)
                    fade_out_st = max(0.0, tot_dur_s - fade_out_d)
                    af = (
                        f'{eq_prefix}'
                        f'aresample=48000,aformat=channel_layouts=stereo,'
                        f'apad=whole_dur={tot_dur_s:.6f},atrim=0:{tot_dur_s:.6f},asetpts=N/SR/TB,'
                        f'afade=t=in:st=0:d={fade_in_d:.4f}:curve=esin,'
                        f'afade=t=out:st={fade_out_st:.4f}:d={fade_out_d:.4f}:curve=esin'
                    )
                    read_dur_s = src_dur_s + 0.08

                # Use .mov with uncompressed pcm_s16le (1600 exact samples/frame @ 30fps) -> ZERO AAC packet drift!
                part = work / f'part_{idx:03d}.mov'
                if has_aud:
                    if vocal_src is not None:
                        ff_cmd = [
                            media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
                            '-ss', f'{ss:.4f}', '-t', f'{read_dur_s:.4f}', '-i', str(source),
                            '-ss', f'{ss:.4f}', '-t', f'{read_dur_s:.4f}', '-i', str(vocal_src),
                            '-map', '0:v:0', '-map', '1:a:0',
                            '-vf', vf, '-af', af,
                            '-frames:v', str(tot_frames),
                            '-c:v', 'libx264', '-preset', 'medium', '-crf', '19', '-pix_fmt', 'yuv420p',
                            '-c:a', 'pcm_s16le', '-ar', '48000', '-ac', '2',
                            '-video_track_timescale', '30000', str(part),
                        ]
                    else:
                        ff_cmd = [
                            media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
                            '-ss', f'{ss:.4f}', '-t', f'{read_dur_s:.4f}', '-i', str(source),
                            '-map', '0:v:0', '-map', '0:a:0',
                            '-vf', vf, '-af', af,
                            '-frames:v', str(tot_frames),
                            '-c:v', 'libx264', '-preset', 'medium', '-crf', '19', '-pix_fmt', 'yuv420p',
                            '-c:a', 'pcm_s16le', '-ar', '48000', '-ac', '2',
                            '-video_track_timescale', '30000', str(part),
                        ]
                    media.run(ff_cmd, 3600)
                else:
                    media.run(
                        [
                            media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
                            '-ss', f'{ss:.4f}', '-t', f'{read_dur_s:.4f}', '-i', str(source),
                            '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo',
                            '-map', '0:v:0', '-map', '1:a:0',
                            '-vf', vf,
                            '-af', f'atrim=0:{tot_dur_s:.6f},asetpts=N/SR/TB',
                            '-frames:v', str(tot_frames),
                            '-c:v', 'libx264', '-preset', 'medium', '-crf', '19', '-pix_fmt', 'yuv420p',
                            '-c:a', 'pcm_s16le', '-ar', '48000', '-ac', '2',
                            '-video_track_timescale', '30000', str(part),
                        ],
                        3600,
                    )
                part_files.append(part)

            _update_export(pid, 'running', 74, '帧级零漂移合成精剪主时间线')
            manifest = work / 'concat.txt'
            manifest.write_text(''.join(f"file '{p.name}'\n" for p in part_files), encoding='utf-8')
            merged = work / 'merged.mov'
            media.run(
                [
                    media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
                    '-f', 'concat', '-safe', '0', '-i', str(manifest),
                    '-c', 'copy', str(merged),
                ],
                3600,
            )
            current = merged

            # Vocal loudness normalization + optional BGM calibrated to 视频创作 loudness, delayed cleanly past silent cover intro
            bgm_mixed = False
            exact_s = max(0.2, total_project_frames / float(fps))
            exact_ms = round(exact_s * 1000)
            intro_ms = round(cover_intro_frames * 1000.0 / fps)
            intro_s = cover_intro_frames / float(fps)
            music = _resolve_bgm_path(opts.get('bgm_track')) if opts.get('bgm_enabled', True) else None
            if music and music.is_file():
                _update_export(pid, 'running', 82, '混入定制背景音乐（对标视频创作响度 + 封面静音后淡入）')
                mixed = work / 'bgm.mp4'
                music_inputs = ['-stream_loop', '-1', '-i', str(music)]
                fade_out_st = max(intro_s + 0.5, exact_s - 1.30)
                bgm_delay = f'adelay={intro_ms}:all=1,asetpts=N/SR/TB,' if intro_ms > 0 else ''
                bgm_fade_in_d = 0.45 if intro_ms > 0 else 0.55
                bed = (
                    f'[1:a]atrim=0:{exact_s + 0.5:.4f},asetpts=N/SR/TB,'
                    f'loudnorm=I=-17.5:TP=-2.0:LRA=9,'
                    f'aresample={voice.SAMPLE_RATE},aformat=channel_layouts=stereo,asetpts=N/SR/TB,'
                    f'afade=t=in:st=0:d={bgm_fade_in_d:.4f}:curve=esin,'
                    f'{bgm_delay}'
                    f'afade=t=out:st={fade_out_st:.4f}:d=1.30:curve=esin,'
                    f'apad=whole_dur={exact_s:.6f},atrim=0:{exact_s:.6f},asetpts=N/SR/TB[mlow]'
                )
                voice_chain = (
                    f'[0:a]loudnorm=I=-16:TP=-1.5:LRA=9,'
                    f'aresample={voice.SAMPLE_RATE},aformat=channel_layouts=stereo,asetpts=N/SR/TB,'
                    f'apad=whole_dur={exact_s:.6f},atrim=0:{exact_s:.6f},asetpts=N/SR/TB'
                )
                duck = 'sidechaincompress=threshold=0.11:ratio=1.28:attack=50:release=420:knee=6'
                graph = (
                    f'{bed};{voice_chain},asplit=2[v][key];'
                    f'[mlow][key]{duck}[duck];'
                    f'[v][duck]amix=inputs=2:normalize=0,alimiter=limit=0.95,'
                    f'apad=whole_dur={exact_s:.6f},atrim=0:{exact_s:.6f}[a]'
                )
                media.run(
                    [
                        media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
                        '-i', str(current), *music_inputs,
                        '-filter_complex', graph, '-map', '0:v:0', '-map', '[a]',
                        '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k',
                        '-ar', str(voice.SAMPLE_RATE), '-ac', '2',
                        '-movflags', '+faststart', str(mixed),
                    ],
                    3600,
                )
                current = mixed
                bgm_mixed = True
            else:
                _update_export(pid, 'running', 82, '标准化人声响度（-16 LUFS）')
                normed = work / 'normed.mp4'
                media.run(
                    [
                        media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
                        '-i', str(current),
                        '-map', '0:v:0', '-map', '0:a:0?',
                        '-c:v', 'copy',
                        '-af', f'loudnorm=I=-16:TP=-1.5:LRA=9,aresample=48000,aformat=channel_layouts=stereo,asetpts=N/SR/TB,alimiter=limit=0.92,apad=whole_dur={exact_s:.6f},atrim=0:{exact_s:.6f},asetpts=N/SR/TB',
                        '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-ac', '2',
                        '-movflags', '+faststart', str(normed),
                    ],
                    3600,
                )
                current = normed

            # Single-pass burn of Video Creation-style subtitles + LOOK chapter pills + Cover Studio curtain reveal
            enable_subs = bool(opts.get('subtitles_enabled', True))
            enable_chaps = bool(opts.get('chapter_badges', True))
            enable_details = bool(opts.get('detail_zoom_enabled', True))

            raw_cues = _build_editorial_cues(clips) if enable_subs else []
            chapters = stats.get('chapters') or [] if enable_chaps else []
            detail_zooms = stats.get('detail_zooms') or [] if enable_details else []
            has_ass = bool(raw_cues or chapters or detail_zooms)

            if has_ass or cover_img is not None:
                _update_export(pid, 'running', 91, '烧录精剪字幕、细节浮标与首帧拉幕封面')
                if has_ass:
                    ass_text = _build_ass_with_chapters(
                        raw_cues,
                        chapters,
                        opts.get('subtitle_style') or dict(sub_style_mod.DEFAULT),
                        width,
                        height,
                        enable_subs=enable_subs,
                        enable_chapters=enable_chaps,
                        detail_zooms=detail_zooms,
                        enable_details=enable_details,
                    )
                    (work / 'captions.ass').write_text(ass_text, encoding='utf-8')

                total_frames = max(1, round(exact_s * fps))

                def _cover_overlay_graph(base_label: str) -> str:
                    # Crisp 3-frame (0.10s) instant cover frame for platform thumbnails, cutting straight into live content!
                    n_cov = max(2, cover_intro_frames or 3)
                    return (
                        f'[1:v]scale={width}:{height}:force_original_aspect_ratio=increase,'
                        f'crop={width}:{height},setsar=1,format=yuv420p[cov];'
                        f'[{base_label}][cov]overlay=0:0:enable=\'lt(n,{n_cov})\',format=yuv420p[vout]'
                    )
                styled = work / 'styled.mp4'
                if has_ass and cover_img is not None:
                    fgraph = f"[0:v]{subtitle_filter('captions.ass')}[sub];" + _cover_overlay_graph('sub')
                    media.run(
                        [
                            media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
                            '-i', current.name, '-i', cover_img.name,
                            '-filter_complex', fgraph,
                            '-map', '[vout]', '-map', '0:a:0?',
                            '-c:v', 'libx264', '-preset', 'medium', '-crf', '19', '-pix_fmt', 'yuv420p',
                            '-c:a', 'copy', '-video_track_timescale', '30000',
                            '-movflags', '+faststart', styled.name,
                        ],
                        7200,
                        cwd=str(work),
                    )
                elif has_ass:
                    media.run(
                        [
                            media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
                            '-i', current.name,
                            '-map', '0:v:0', '-map', '0:a:0?',
                            '-vf', subtitle_filter('captions.ass'),
                            '-c:v', 'libx264', '-preset', 'medium', '-crf', '19', '-pix_fmt', 'yuv420p',
                            '-c:a', 'copy', '-video_track_timescale', '30000',
                            '-movflags', '+faststart', styled.name,
                        ],
                        7200,
                        cwd=str(work),
                    )
                else:
                    fgraph = _cover_overlay_graph('0:v')
                    media.run(
                        [
                            media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
                            '-i', current.name, '-i', cover_img.name,
                            '-filter_complex', fgraph,
                            '-map', '[vout]', '-map', '0:a:0?',
                            '-c:v', 'libx264', '-preset', 'medium', '-crf', '19', '-pix_fmt', 'yuv420p',
                            '-c:a', 'copy', '-video_track_timescale', '30000',
                            '-movflags', '+faststart', styled.name,
                        ],
                        7200,
                        cwd=str(work),
                    )
                current = styled

            speed = _clamp_playback_speed(opts.get('playback_speed', 1.0))
            if abs(speed - 1.0) >= 0.005:
                _update_export(pid, 'running', 96, f'按 {speed:g}× 倍速生成最新版成片（保音调音画同步）…')
                speeded = work / 'speeded.mp4'
                atempo_af = f'{_atempo_chain(speed)},aresample=48000,aformat=channel_layouts=stereo'
                if cover_img is not None:
                    n_cov = max(2, cover_intro_frames or 3)
                    sp_graph = (
                        f'[0:v]setpts=PTS/{speed:.4f},fps={fps},format=yuv420p[sv];'
                        f'[1:v]scale={width}:{height}:force_original_aspect_ratio=increase,'
                        f'crop={width}:{height},setsar=1,format=yuv420p[cov];'
                        f"[sv][cov]overlay=0:0:enable='lt(n,{n_cov})',format=yuv420p[vout]"
                    )
                    media.run(
                        [
                            media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
                            '-i', current.name, '-i', cover_img.name,
                            '-filter_complex', sp_graph,
                            '-map', '[vout]', '-map', '0:a:0?',
                            '-af', atempo_af,
                            '-c:v', 'libx264', '-preset', 'medium', '-crf', '18', '-pix_fmt', 'yuv420p',
                            '-r', str(fps), '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-ac', '2',
                            '-video_track_timescale', '30000', '-movflags', '+faststart', speeded.name,
                        ],
                        7200,
                        cwd=str(work),
                    )
                else:
                    media.run(
                        [
                            media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
                            '-i', current.name,
                            '-map', '0:v:0', '-map', '0:a:0?',
                            '-vf', f'setpts=PTS/{speed:.4f},fps={fps},format=yuv420p',
                            '-af', atempo_af,
                            '-c:v', 'libx264', '-preset', 'medium', '-crf', '18', '-pix_fmt', 'yuv420p',
                            '-r', str(fps), '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-ac', '2',
                            '-video_track_timescale', '30000', '-movflags', '+faststart', speeded.name,
                        ],
                        7200,
                        cwd=str(work),
                    )
                current = speeded

            shutil.copy2(current, final_out)
            size = final_out.stat().st_size
            tags_done = []
            if abs(speed - 1.0) >= 0.005:
                tags_done.append(f'{speed:g}×倍速')
            if len(aids) > 1:
                tags_done.append(f'{len(aids)}段拼接')
            if opts.get('micro_zoom', True):
                tags_done.append('微缩放跳切')
            if enable_details and detail_zooms:
                tags_done.append(f'{len(detail_zooms)}处细节丝滑推镜')
            if enable_subs:
                tags_done.append('精剪字幕')
            if enable_chaps and chapters:
                tags_done.append('套装浮标')
            if clean_vocals:
                tags_done.append('AI人声降噪')
            if bgm_mixed:
                tags_done.append('轻奢BGM')
            if cover_img is not None:
                tags_done.append('首帧封面')
            final_dur_s = (stats['output_duration_ms'] / 1000.0) / speed
            note = f"导出完成（{' + '.join(tags_done) or '原声精剪'} · {final_dur_s:.1f}s）"
            _update_export(pid, 'done', 100, note, export_file=out_name, size=size)
    except Exception as exc:
        _update_export(pid, 'failed', 0, '导出失败', error=str(exc)[-260:])


def _date_sort_key(d: str) -> tuple[int, int, int, str]:
    nums = [int(x) for x in re.findall(r'\d+', str(d or ''))]
    if len(nums) >= 3:
        return (nums[0], nums[1], nums[2], str(d))
    if len(nums) == 2:
        return (2026, nums[0], nums[1], str(d))
    if len(nums) == 1:
        return (2026, 0, nums[0], str(d))
    return (0, 0, 0, str(d))


def _build_catalog_payload() -> dict:
    with closing(connect()) as db:
        rows = list(db.execute('SELECT * FROM assets ORDER BY store, name').fetchall())
        prows = list(db.execute('SELECT * FROM projects ORDER BY updated_at DESC').fetchall())

    rows.sort(key=lambda r: (r['store'], tuple(-x if isinstance(x, int) else x for x in _date_sort_key(r['shoot_date']))[:3], r['name']))

    # Group rows by (store, shoot_date) to detect duplicate recordings (e.g. 720p vs 1080p of same clip)
    grouped_rows: dict[tuple[str, str], list] = {}
    for r in rows:
        grouped_rows.setdefault((r['store'], r['shoot_date']), []).append(r)

    dup_lookup: dict[str, dict] = {}
    batch_effective_ids: dict[tuple[str, str], list[str]] = {}
    for key, b_rows in grouped_rows.items():
        done_talking = [r for r in b_rows if r['transcript_status'] == 'done' and (r['clip_kind'] or 'talking') == 'talking']
        if len(done_talking) > 1:
            kept_r, dropped_meta = _dedupe_same_recording_assets(done_talking)
            ordered_r = _order_assets_by_narrative(kept_r, llm=None)
            for dm in dropped_meta:
                dup_lookup[dm['dropped_id']] = dm
            batch_effective_ids[key] = [r['id'] for r in ordered_r]
        elif done_talking:
            batch_effective_ids[key] = [done_talking[0]['id']]
        else:
            done_any = [r['id'] for r in b_rows if r['transcript_status'] == 'done']
            batch_effective_ids[key] = done_any

    items = []
    for r in rows:
        d = _asset_dict(r, include_transcript=False)
        dm = dup_lookup.get(r['id'])
        if dm:
            d['is_duplicate_copy'] = True
            d['duplicate_of_id'] = dm['kept_id']
            d['duplicate_of_name'] = dm['kept_name']
            d['duplicate_note'] = f"重复低清副本（合片已自动优选 {dm['kept_res']} {dm['kept_name']}）"
        else:
            d['is_duplicate_copy'] = False
            d['duplicate_note'] = ''
        items.append(d)

    # Map latest project per (store, shoot_date)
    proj_by_batch: dict[tuple[str, str], sqlite3.Row] = {}
    for p in prows:
        bkey = (p['store'], p['shoot_date'])
        if bkey not in proj_by_batch:
            proj_by_batch[bkey] = p

    batches = []
    batch_keys = sorted(
        grouped_rows.keys(),
        key=lambda k: (k[0], tuple(-x if isinstance(x, int) else x for x in _date_sort_key(k[1]))[:3]),
    )
    for st, dt in batch_keys:
        b_rows = grouped_rows[(st, dt)]
        eff_ids = batch_effective_ids.get((st, dt)) or []
        dup_cnt = sum(1 for r in b_rows if r['id'] in dup_lookup)
        all_done = all(r['transcript_status'] in ('done', 'no_speech') for r in b_rows) and any(
            r['transcript_status'] == 'done' for r in b_rows
        )
        eff_dur_s = round(
            sum(int(r['duration_ms'] or 0) for r in b_rows if r['id'] in eff_ids) / 1000.0, 2
        )
        total_dur_s = round(sum(int(r['duration_ms'] or 0) for r in b_rows) / 1000.0, 2)
        p = proj_by_batch.get((st, dt))
        p_stats = json.loads(p['stats_json'] or '{}') if p else {}
        batches.append(
            dict(
                store=st,
                shoot_date=dt,
                total_clips=len(b_rows),
                effective_clips=len(eff_ids),
                duplicate_clips=dup_cnt,
                total_duration=total_dur_s,
                effective_duration=eff_dur_s,
                all_transcribed=all_done,
                asset_ids=eff_ids,
                project_id=p['id'] if p else '',
                project_name=p['name'] if p else f'{st} · {dt}',
                export_status=p['export_status'] if p else 'none',
                export_progress=int(p['export_progress'] or 0) if p else 0,
                output_duration=round(int(p_stats.get('output_duration_ms') or 0) / 1000.0, 1) if p else 0.0,
                download_url=(f"{PREFIX}projects/{p['id']}/download" if (p and p['export_status'] == 'done' and p['export_file']) else ''),
            )
        )

    stores = []
    for s in STORES:
        if s['name'] not in stores:
            stores.append(s['name'])
    if ORIGINALS.exists():
        for p in sorted(ORIGINALS.iterdir()):
            if p.is_dir() and not _is_template_part(p.name) and p.name not in stores:
                stores.append(p.name)
    for st in sorted({i['store'] for i in items}):
        if st and st not in stores:
            stores.append(st)
    dates = sorted({i['shoot_date'] for i in items}, key=_date_sort_key, reverse=True)
    return {
        'items': items,
        'batches': batches,
        'stores': stores,
        'dates': dates,
        'bgm_tracks': list_bgm_tracks(),
        'subtitle_fonts': sub_style_mod.FONTS,
    }
def redetect_project_details(pid: str) -> dict:
    """Re-run multimodal (semantic + visual) detail showcase detection on an existing project."""
    with closing(connect()) as db:
        prow = db.execute('SELECT * FROM projects WHERE id=?', (pid,)).fetchone()
        if not prow:
            raise LookupError('项目不存在')
        segs = json.loads(prow['segments_json'] or '[]')
        opts = _normalize_options(json.loads(prow['options_json'] or '{}'))
        amap = {r['id']: r for r in db.execute('SELECT * FROM assets').fetchall()}
        proj_aids = json.loads(prow['asset_ids_json'] or '[]')
        if not proj_aids and prow['asset_id']:
            proj_aids = [prow['asset_id']]
        if not proj_aids:
            proj_aids = list(dict.fromkeys(str(s.get('asset_id') or '') for s in segs if s.get('asset_id')))
    _auto_detect_detail_segments(segs, force=True)
    a_durs = {aid: int(amap[aid]['duration_ms']) for aid in proj_aids if aid in amap}
    stats = compute_timeline_and_stats(segs, opts, a_durs)
    with closing(connect()) as db:
        db.execute(
            'UPDATE projects SET segments_json=?, stats_json=?, updated_at=? WHERE id=?',
            (dumps(segs), dumps(stats), now(), pid),
        )
        db.commit()
    return get_project_dict(pid)


def start_export(pid: str):
    with closing(connect()) as db:
        prow = db.execute('SELECT id, export_status FROM projects WHERE id=?', (pid,)).fetchone()
        if not prow:
            raise LookupError('精剪工程不存在')
        if prow['export_status'] in ('queued', 'running'):
            return dict(ok=True, status=prow['export_status'])
    _update_export(pid, 'queued', 0, '排队等待导出')
    export_executor.submit(_run_export, pid)
    return dict(ok=True, status='queued')


def handle(handler, method: str, llm):
    url = urlsplit(handler.path)
    if url.path == '/blogger-library' and method == 'GET':
        handler.send_data(frontend_file('blogger_library.html').read_bytes(), mime='text/html; charset=utf-8')
        return True
    if url.path == '/blogger-explainer' and method == 'GET':
        handler.send_data(frontend_file('blogger_explainer.html').read_bytes(), mime='text/html; charset=utf-8')
        return True
    if not url.path.startswith(PREFIX):
        return False

    action = url.path[len(PREFIX):].strip('/')
    query = {k: v[0] for k, v in parse_qs(url.query).items()}
    try:
        if method == 'POST' and not same_origin_request(handler):
            handler.send_data({'error': '请从当前工作台提交'}, 403)
            return True

        if method == 'GET':
            if action == 'catalog':
                handler.send_data(_build_catalog_payload())
                return True

            if action == 'bgm-tracks':
                handler.send_data({'items': list_bgm_tracks()})
                return True

            if action.startswith('asset/'):
                aid = action.split('/', 1)[1]
                with closing(connect()) as db:
                    row = db.execute('SELECT * FROM assets WHERE id=?', (aid,)).fetchone()
                    if not row:
                        raise LookupError('素材不存在')
                    handler.send_data(_asset_dict(row, include_transcript=True))
                return True

            if action.startswith('cover/'):
                aid = action.split('/', 1)[1]
                p = CACHE / f'{aid}.jpg'
                if not p.exists():
                    raise LookupError('封面不存在')
                serve_file(handler, p)
                return True

            if action.startswith('preview/'):
                aid = action.split('/', 1)[1]
                with closing(connect()) as db:
                    row = db.execute('SELECT * FROM assets WHERE id=?', (aid,)).fetchone()
                if not row:
                    raise LookupError('素材不存在')
                serve_file(handler, ensure_preview(row))
                return True

            if action.startswith('source/'):
                aid = action.split('/', 1)[1]
                with closing(connect()) as db:
                    row = db.execute('SELECT * FROM assets WHERE id=?', (aid,)).fetchone()
                if not row:
                    raise LookupError('素材不存在')
                serve_file(handler, ORIGINALS / row['rel'])
                return True

            if action == 'projects':
                with closing(connect()) as db:
                    prows = db.execute('SELECT * FROM projects ORDER BY updated_at DESC').fetchall()
                    amap = {r['id']: r for r in db.execute('SELECT * FROM assets').fetchall()}
                    items = [_project_dict(p, amap) for p in prows]
                handler.send_data({'items': items})
                return True

            if action.startswith('projects/'):
                parts = action.split('/')
                pid = parts[1]
                if len(parts) == 2:
                    handler.send_data(get_project_dict(pid))
                    return True
                sub = parts[2]
                if len(parts) == 3 and sub in ('download', 'export-video'):
                    with closing(connect()) as db:
                        prow = db.execute('SELECT * FROM projects WHERE id=?', (pid,)).fetchone()
                    if not prow or not prow['export_file']:
                        raise LookupError('尚未生成可下载成片')
                    f = EXPORTS / prow['export_file']
                    if not f.exists():
                        raise LookupError('导出文件不存在')
                    st_label = _safe_label(prow['store'] or '门店', 12)
                    dt_label = _safe_label(prow['shoot_date'] or '', 12)
                    p_opts = _normalize_options(json.loads(prow['options_json'] or '{}'))
                    sp = float(p_opts.get('playback_speed') or 1.0)
                    sp_label = f'{sp:g}x' if abs(sp - 1.0) >= 0.005 else ''
                    stamp = _cn_stamp(prow['updated_at'] or prow['created_at'])
                    clean_name = '_'.join(x for x in ('博主讲解', st_label, dt_label, sp_label, stamp) if x) + '.mp4'
                    serve_file(handler, f, download=(sub == 'download'), filename=clean_name)
                    return True
                if len(parts) == 3 and sub == 'cover':
                    if query.get('canvas') == '1':
                        p = get_project_dict(pid)
                        orient = ((p.get('asset') or {}).get('orientation')) or 'portrait'
                        cw, ch = (1080, 1920) if orient == 'portrait' else (1920, 1080)
                        cover_file = COVERS.render_for_canvas(pid, cw, ch, thumb=query.get('thumb') == '1')
                        dl_name = f'{pid}-cover.jpg'
                    else:
                        cover_file, dl_name = COVERS.render(pid, thumb=query.get('thumb') == '1')
                    serve_file(handler, cover_file, download=query.get('download') == '1', filename=dl_name)
                    return True
                if len(parts) == 3 and sub == 'cover-config':
                    handler.send_data(COVERS.get_config(pid))
                    return True
                if len(parts) == 3 and sub == 'jianying':
                    ROOT.mkdir(parents=True, exist_ok=True)
                    with tempfile.TemporaryDirectory(prefix='blogger-jy-', dir=ROOT) as work:
                        archive = export_jianying_zip(pid, Path(work))
                        serve_file(handler, archive, download=True, filename=archive.name)
                    return True
                if len(parts) == 3 and sub == 'jianying-drafts':
                    handler.send_data(JIANYING_JOBS.list(pid))
                    return True
                if len(parts) == 4 and sub == 'jianying-drafts':
                    handler.send_data(JIANYING_JOBS.get(pid, parts[3]))
                    return True
                if len(parts) == 5 and sub == 'jianying-drafts' and parts[4] == 'download':
                    archive = JIANYING_JOBS.download(pid, parts[3])
                    serve_file(handler, archive, download=True, filename=archive.name)
                    return True

            handler.send_data({'error': '未找到接口'}, 404)
            return True

        if method == 'POST':
            # Binary body endpoints MUST be handled before JSON body parsing!
            if action == 'upload':
                rel = query.get('path', '').strip().replace('\\', '/').lstrip('/')
                if any(_is_template_part(p) for p in rel.split('/') if p.strip()):
                    # Consume body cleanly and skip template directories
                    rem = int(handler.headers.get('Content-Length', 0))
                    while rem > 0:
                        chunk = handler.rfile.read(min(rem, 1024 ** 2))
                        if not chunk:
                            break
                        rem -= len(chunk)
                    handler.send_data({'ok': True, 'skipped': True, 'reason': '已自动跳过示例模板目录'})
                    return True
                store, shoot_date, filename = _parse_rel(rel)
                if any(p in ('.', '..') for p in rel.split('/')):
                    raise ValueError('目录路径无效')
                ensure_store(store)
                target = ORIGINALS / store / shoot_date / filename
                if not target.resolve().is_relative_to(ORIGINALS.resolve()):
                    raise ValueError('目录路径无效')
                length = int(handler.headers.get('Content-Length', 0))
                if not 0 < length <= 4 * 1024 ** 3:
                    raise ValueError('文件大小无效')
                target.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
                    tmp_path = Path(tmp.name)
                    rem = length
                    while rem:
                        chunk = handler.rfile.read(min(rem, 1024 ** 2))
                        if not chunk:
                            tmp_path.unlink(missing_ok=True)
                            raise ValueError('上传中断')
                        tmp.write(chunk)
                        rem -= len(chunk)
                try:
                    tmp_path.replace(target)
                except Exception:
                    tmp_path.unlink(missing_ok=True)
                    raise
                scan()
                handler.send_data({'ok': True, 'relative': f'{store}/{shoot_date}/{filename}'})
                return True

            if action.startswith('projects/') and action.endswith('/cover-upload'):
                parts = action.split('/')
                if len(parts) == 3:
                    pid = parts[1]
                    length = int(handler.headers.get('Content-Length', 0))
                    if not 0 < length <= 15 * 1024 ** 2:
                        raise ValueError('请上传不超过 15 MB 的图片')
                    raw = handler.rfile.read(length)
                    handler.send_data(COVERS.save_upload(pid, raw))
                    return True

            length = int(handler.headers.get('Content-Length', 0))
            body = json.loads(handler.rfile.read(length)) if length > 0 else {}

            if action == 'scan':
                scan()
                handler.send_data({'ok': True})
                return True

            if action == 'transcribe':
                aid = str(body.get('id') or '').strip()
                if not aid:
                    raise ValueError('缺少素材 ID')
                enqueue_transcribe(aid, force=bool(body.get('force', True)))
                handler.send_data({'ok': True})
                return True

            if action == 'delete':
                ids = body.get('ids') or []
                if not isinstance(ids, list) or not ids:
                    raise ValueError('请选择要删除的素材')
                deleted = 0
                with closing(connect()) as db:
                    for aid in ids:
                        row = db.execute('SELECT id, rel, hash FROM assets WHERE id=?', (aid,)).fetchone()
                        if not row:
                            continue
                        orig = ORIGINALS / row['rel']
                        if orig.exists():
                            orig.unlink(missing_ok=True)
                        (CACHE / f"{row['id']}.jpg").unlink(missing_ok=True)
                        db.execute('DELETE FROM assets WHERE id=?', (aid,))
                        deleted += 1
                    db.commit()
                handler.send_data({'ok': True, 'deleted': deleted})
                return True

            if action == 'projects':
                req_store = str(body.get('store') or '').strip()
                req_date = str(body.get('shoot_date') or '').strip()
                asset_ids = body.get('asset_ids')
                if not isinstance(asset_ids, list) or not asset_ids:
                    single = str(body.get('asset_id') or '').strip()
                    if single:
                        asset_ids = [single]
                    elif req_store and req_date:
                        with closing(connect()) as db:
                            if not body.get('force_new'):
                                ex = db.execute(
                                    'SELECT id FROM projects WHERE store=? AND shoot_date=? ORDER BY updated_at DESC LIMIT 1',
                                    (req_store, req_date),
                                ).fetchone()
                                if ex and body.get('reuse_if_exists'):
                                    handler.send_data(get_project_dict(ex['id']))
                                    return True
                            rows = db.execute(
                                """SELECT * FROM assets
                                   WHERE store=? AND shoot_date=? AND transcript_status='done'
                                   ORDER BY name""",
                                (req_store, req_date),
                            ).fetchall()
                        talking = [r['id'] for r in rows if (r['clip_kind'] or 'talking') == 'talking']
                        asset_ids = talking or [r['id'] for r in rows]
                        if not body.get('force_new') and req_store and req_date and asset_ids:
                            with closing(connect()) as db:
                                ex = db.execute(
                                    'SELECT id FROM projects WHERE store=? AND shoot_date=? ORDER BY updated_at DESC LIMIT 1',
                                    (req_store, req_date),
                                ).fetchone()
                            if ex:
                                with closing(connect()) as db:
                                    qmarks = ','.join('?' for _ in asset_ids)
                                    b_rows = db.execute(f'SELECT * FROM assets WHERE id IN ({qmarks})', tuple(asset_ids)).fetchall()
                                kept_r, dropped_dups = _dedupe_same_recording_assets(b_rows)
                                ord_r = _order_assets_by_narrative(kept_r, llm=llm)
                                proj = reanalyze_project(ex['id'], body.get('options'), llm, new_asset_ids=[r['id'] for r in ord_r])
                                if dropped_dups:
                                    with closing(connect()) as db:
                                        st_cur = json.loads(db.execute('SELECT stats_json FROM projects WHERE id=?', (ex['id'],)).fetchone()['stats_json'] or '{}')
                                        st_cur['skipped_duplicate_assets'] = dropped_dups
                                        db.execute('UPDATE projects SET name=?, stats_json=? WHERE id=?', (f'{req_store} · {req_date}', dumps(st_cur), ex['id']))
                                        db.commit()
                                    proj = get_project_dict(ex['id'])
                                handler.send_data(proj)
                                return True
                if not asset_ids:
                    raise ValueError('请选择要精剪的讲解原片')
                proj = create_project(
                    asset_ids,
                    body.get('options'),
                    llm,
                    custom_name=str(body.get('name') or ''),
                )
                handler.send_data(proj)
                return True

            if action.startswith('assets/'):
                aparts = action.split('/')
                if len(aparts) == 3 and aparts[2] == 'mirror':
                    handler.send_data(set_asset_mirror(aparts[1], bool(body.get('mirror_fix', True))))
                    return True

            if action.startswith('projects/'):
                parts = action.split('/')
                pid = parts[1]
                sub = parts[2] if len(parts) >= 3 else ''
                if sub == 'reanalyze':
                    handler.send_data(
                        reanalyze_project(pid, body.get('options'), llm, new_asset_ids=body.get('asset_ids'))
                    )
                    return True
                if sub == 'reorder-assets':
                    handler.send_data(reorder_project_assets(pid, body.get('asset_ids') or []))
                    return True
                if sub == 'segments':
                    handler.send_data(update_project_segments(pid, body))
                    return True
                if sub == 'subtitle-style':
                    handler.send_data(update_project_segments(pid, {'subtitle_style': body}))
                    return True
                if sub == 'cover-config':
                    handler.send_data(COVERS.save_config(pid, body))
                    return True
                if sub == 'cover-suggest':
                    handler.send_data(COVERS.suggest_copy(pid, llm=llm))
                    return True
                if sub == 'redetect-details':
                    handler.send_data(redetect_project_details(pid))
                    return True
                if sub == 'mirror':
                    handler.send_data(set_project_mirror(pid, bool(body.get('mirror_fix', True))))
                    return True
                if sub == 'export':
                    handler.send_data(start_export(pid))
                    return True
                if sub == 'jianying-drafts':
                    handler.send_data(JIANYING_JOBS.start(pid, body), 202)
                    return True
                if sub == 'delete':
                    with closing(connect()) as db:
                        prow = db.execute('SELECT export_file FROM projects WHERE id=?', (pid,)).fetchone()
                        if prow and prow['export_file']:
                            (EXPORTS / prow['export_file']).unlink(missing_ok=True)
                        db.execute('DELETE FROM projects WHERE id=?', (pid,))
                        db.commit()
                    COVERS.delete_for_project(pid)
                    handler.send_data({'ok': True})
                    return True

        handler.send_data({'error': '未找到接口'}, 404)
        return True
    except LookupError as exc:
        handler.send_data({'error': str(exc)}, 404)
        return True
    except ValueError as exc:
        handler.send_data({'error': str(exc)}, 400)
        return True
    except Exception as exc:
        handler.send_data({'error': str(exc)}, 500)
        return True
