"""Outfit Asset Library (`穿搭素材库`) & Model Outfit Reel Studio (`模特穿搭`).

4th Stitchflow creative template modeled after `T12Label` aesthetic lookbook reels:
1. 穿搭素材库 (`/outfit-library`):
   - Store-wide general B-roll: `<store>/店内日常/` and `<store>/顾客逛店/`
   - Date-scoped model try-ons: `<store>/模特上身/<date>/`
   - Auto-ignores `示例*` placeholder folders, flags ultra-short (<1.8s) clips,
     extracts SDR thumbnails from safe interior frames, and supports upload / rescan / delete.
2. 模特穿搭 (`/model-outfits`):
   - Landing list of generated reels & projects + `＋ 新建任务` workflow
   - Direct integration with 文案工厂 (`data/content_workbench.db`) finalized scripts
   - Randomized T12Label-style shot montage (`T12 快切 1.2~2.2s` / `舒缓展示 2.2~3.5s`)
     interleaving ~72% date-specific model try-ons + ~28% store general B-roll
   - Calibrated Qwen3-TTS active voice clone narration (total video duration auto-fits
     natural spoken duration) + muted source footage + auto-ducked BGM + editorial subtitles
     + optional ghost-free slide-up Cover Studio first frame.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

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
from app.video.model_outfit_cover import ModelOutfitCovers
from app.video.video_export import _cn_stamp, _safe_label, hdr_to_sdr, source_transfer

ROOT = PROJECT_ROOT / 'data/model_outfit_library'
ORIGINALS = ROOT / 'originals'
CACHE = ROOT / 'cache'
EXPORTS = ROOT / 'exports'
TTS_CACHE = PROJECT_ROOT / 'data/production/narration_cache'
DATABASE = ROOT / 'index.sqlite'
WORKBENCH_DB = PROJECT_ROOT / 'data/content_workbench.db'
PREFIX = '/api/model-outfits/'
EXT = {'.mov', '.mp4', '.m4v', '.webm', '.mkv'}
MIN_USABLE_MS = 1800
FPS = 30
CANVAS_W = 1080
CANVAS_H = 1920

CATEGORY_DIRS = {
    '模特上身': 'model_tryon',
    '店内日常': 'store_daily',
    '顾客逛店': 'customer_browse',
}
CATEGORY_TO_DIR = {v: k for k, v in CATEGORY_DIRS.items()}
CATEGORY_LABELS = {
    'model_tryon': '模特上身',
    'store_daily': '店内日常',
    'customer_browse': '顾客逛店',
}

PACE_PRESETS = {
    't12_fast': {
        'id': 't12_fast',
        'name': 'T12 快切（1.2~2.2s）',
        'desc': '对标 T12Label 极简买手店快切节奏，画面利落高级',
        'min_ms': 1200,
        'max_ms': 2150,
        'avg_ms': 1600,
    },
    'relaxed': {
        'id': 'relaxed',
        'name': '舒缓展示（2.2~3.5s）',
        'desc': '单镜头留白更充分，适合慢节奏展示每套细节',
        'min_ms': 2200,
        'max_ms': 3450,
        'avg_ms': 2750,
    },
}

DEFAULT_SUBTITLE_STYLE = dict(font='yahei', size=74, color='#FFFFFF')
MO_MUSIC_LUFS = -23.5
MO_MUSIC_DUCK = 'sidechaincompress=threshold=0.09:ratio=1.45:attack=45:release=520:knee=6'

BGM_DIRS = [
    PROJECT_ROOT / 'data/production/model_outfit_bgm',
    PROJECT_ROOT / 'data/production/blogger_bgm',
    PROJECT_ROOT / 'data/production/bgm',
]
BGM_LABELS = {
    '00_T12轻奢律动吉他.wav': 'T12 轻奢律动吉他（默认推荐）',
    '00_轻奢法式钢琴萨克斯.wav': '轻奢法式钢琴萨克斯',
    '对标视频BGM.wav': '门店通用口播 BGM',
    '01_AEVUM_AURORA_温暖木吉他.wav': '温暖法式木吉他提琴',
    '02_AEVUM_AURORA_轻快店铺风.wav': '轻快买手店节奏',
}
DEFAULT_BGM_FILE = '00_T12轻奢律动吉他.wav'

scan_lock = threading.Lock()
media_lock = threading.RLock()
export_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='model-outfit-export')
_active_exports: set[str] = set()
_active_exports_lock = threading.Lock()
_recovered_orphans = False


def _ensure_dirs():
    for d in (ROOT, ORIGINALS, CACHE, EXPORTS, TTS_CACHE):
        d.mkdir(parents=True, exist_ok=True)


def connect() -> sqlite3.Connection:
    _ensure_dirs()
    db = sqlite3.connect(DATABASE, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA journal_mode=WAL')
    db.execute('PRAGMA busy_timeout=15000')
    db.executescript('''
        CREATE TABLE IF NOT EXISTS assets (
            id TEXT PRIMARY KEY,
            rel TEXT UNIQUE NOT NULL,
            store TEXT NOT NULL,
            category TEXT NOT NULL,
            shoot_date TEXT NOT NULL DEFAULT '',
            filename TEXT NOT NULL,
            size INTEGER NOT NULL DEFAULT 0,
            mtime INTEGER NOT NULL DEFAULT 0,
            sha256 TEXT NOT NULL DEFAULT '',
            duration_ms INTEGER NOT NULL DEFAULT 0,
            usable_start_ms INTEGER NOT NULL DEFAULT 0,
            usable_end_ms INTEGER NOT NULL DEFAULT 0,
            width INTEGER NOT NULL DEFAULT 0,
            height INTEGER NOT NULL DEFAULT 0,
            fps REAL NOT NULL DEFAULT 30.0,
            orientation TEXT NOT NULL DEFAULT 'portrait',
            too_short INTEGER NOT NULL DEFAULT 0,
            is_duplicate INTEGER NOT NULL DEFAULT 0,
            good_intervals_json TEXT NOT NULL DEFAULT '[]',
            cold_ratio REAL NOT NULL DEFAULT 0.0,
            color_abnormal INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_mo_assets_store_cat ON assets(store, category, shoot_date);

        CREATE TABLE IF NOT EXISTS projects (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            store TEXT NOT NULL,
            shoot_date TEXT NOT NULL DEFAULT '',
            pace TEXT NOT NULL DEFAULT 't12_fast',
            seed INTEGER NOT NULL DEFAULT 0,
            source_session_id TEXT NOT NULL DEFAULT '',
            source_version_id TEXT NOT NULL DEFAULT '',
            script_text TEXT NOT NULL DEFAULT '',
            bgm_file TEXT NOT NULL DEFAULT '',
            subtitle_style_json TEXT NOT NULL DEFAULT '{}',
            cover_config_json TEXT NOT NULL DEFAULT '{}',
            shots_json TEXT NOT NULL DEFAULT '[]',
            estimated_duration_ms INTEGER NOT NULL DEFAULT 0,
            actual_duration_ms INTEGER NOT NULL DEFAULT 0,
            export_status TEXT NOT NULL DEFAULT 'idle',
            export_progress INTEGER NOT NULL DEFAULT 0,
            export_stage TEXT NOT NULL DEFAULT '',
            export_error TEXT NOT NULL DEFAULT '',
            export_file TEXT NOT NULL DEFAULT '',
            export_size INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    ''')
    existing_cols = {r['name'] for r in db.execute('PRAGMA table_info(assets)').fetchall()}
    for col, ddl in (
        ('good_intervals_json', "TEXT NOT NULL DEFAULT '[]'"),
        ('cold_ratio', 'REAL NOT NULL DEFAULT 0.0'),
        ('color_abnormal', 'INTEGER NOT NULL DEFAULT 0'),
    ):
        if col not in existing_cols:
            db.execute(f'ALTER TABLE assets ADD COLUMN {col} {ddl}')
    global _recovered_orphans
    if not _recovered_orphans:
        with _active_exports_lock:
            if not _recovered_orphans:
                _recovered_orphans = True
                stale = db.execute("SELECT id FROM projects WHERE export_status='running'").fetchall()
                stale_ids = [r['id'] for r in stale if r['id'] not in _active_exports]
                if stale_ids:
                    db.executemany(
                        "UPDATE projects SET export_status='failed', export_stage=?, export_error=?, updated_at=? WHERE id=?",
                        [('上次渲染因服务重启中断，请重新点击渲染成片', '服务重启导致后台渲染中断，请重新点击渲染成片', now(), sid) for sid in stale_ids],
                    )
                    db.commit()
    return db


def _is_ignored_part(part: str) -> bool:
    p = part.strip()
    return (not p) or p.startswith('.') or p.startswith('_') or p.startswith('示例') or p == '__MACOSX'


STORE_ID_TO_NAME = {
    str(s.get('id') or '').strip(): str(s.get('name') or '').strip()
    for s in STORES
    if isinstance(s, dict) and s.get('id') and s.get('name')
}
STORE_NAMES = [
    str(s.get('name') or '').strip()
    for s in STORES
    if isinstance(s, dict) and s.get('name')
] or ['高新店', '经四路店', '万象城店']


def normalize_store(raw: str) -> str:
    text = str(raw or '').strip()
    if not text:
        return ''
    if text in STORE_ID_TO_NAME:
        return STORE_ID_TO_NAME[text]
    if text in STORE_NAMES:
        return text
    try:
        sid = ensure_store(text)
        return STORE_ID_TO_NAME.get(sid, text)
    except Exception:
        return text


def _parse_rel(rel: str) -> tuple[str, str, str] | None:
    """Parse `<store>/<category>/<file>` or `<store>/模特上身/<date>/<file>`."""
    parts = Path(rel).parts
    if len(parts) < 3:
        return None
    if any(_is_ignored_part(p) for p in parts[:-1]):
        return None
    store_raw = parts[0]
    cat_dir = parts[1]
    cat = CATEGORY_DIRS.get(cat_dir)
    if not cat:
        return None
    store = normalize_store(store_raw)
    if cat == 'model_tryon':
        if len(parts) < 4:
            return None
        shoot_date = parts[2].strip()
        if _is_ignored_part(shoot_date):
            return None
        return store, cat, shoot_date
    return store, cat, ''


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _usable_window(duration_ms: int) -> tuple[int, int]:
    dur = max(0, int(duration_ms))
    if dur >= 7000:
        return 750, max(1200, dur - 650)
    if dur >= 4000:
        return 450, max(1000, dur - 400)
    if dur >= 2200:
        return 200, max(800, dur - 200)
    return 0, dur


def _detect_normal_color_intervals(source: Path, usable_start_ms: int, usable_end_ms: int) -> tuple[list[list[int]], float]:
    """Scan video at 2fps (tiny 96x170 RGB) to locate contiguous normal-color intervals,
    strictly avoiding cold/blue-cast segments caused by store lighting / camera AWB flicker.

    Returns `(good_intervals_ms, cold_ratio)` where every interval lies within
    `[usable_start_ms, usable_end_ms]` and has a >=0.5s buffer away from any cold frame.
    """
    if usable_end_ms - usable_start_ms < 1200:
        return [], 0.0
    try:
        import numpy as np
    except Exception:
        return [[usable_start_ms, usable_end_ms]], 0.0

    w, h = 96, 170
    cmd = [
        media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-i', str(source),
        '-vf', f'fps=2,scale={w}:{h}', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-',
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=60)
        raw = proc.stdout
    except Exception:
        return [[usable_start_ms, usable_end_ms]], 0.0

    fsz = w * h * 3
    n = len(raw) // fsz
    if n < 2:
        return [[usable_start_ms, usable_end_ms]], 0.0

    bad = [False] * n
    for i in range(n):
        arr = np.frombuffer(raw[i * fsz:(i + 1) * fsz], dtype=np.uint8).reshape(h, w, 3).astype(np.float32)
        lum = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
        dk = arr[(lum >= 12) & (lum <= 105)]
        if len(dk) > 40:
            dk_br = float((dk[:, 2] - dk[:, 0]).mean())
            blue_dk = float(((dk[:, 2] - dk[:, 0]) > 14.0).mean())
        else:
            dk_br, blue_dk = -15.0, 0.0
        if blue_dk >= 0.22 or (dk_br >= -3.0 and blue_dk >= 0.15):
            bad[i] = True

    cold_ratio = round(sum(bad) / max(1, n), 3)
    # Dilate every cold sample by +-1 sample (0.5s safety margin on each side)
    dil = list(bad)
    for i in range(n):
        if bad[i]:
            if i > 0:
                dil[i - 1] = True
            if i + 1 < n:
                dil[i + 1] = True

    intervals: list[list[int]] = []
    st = None
    for i, is_bad in enumerate(dil):
        if not is_bad and st is None:
            st = i * 500
        elif is_bad and st is not None:
            a = max(usable_start_ms, st)
            b = min(usable_end_ms, i * 500)
            if b - a >= 1300:
                intervals.append([int(a), int(b)])
            st = None
    if st is not None:
        a = max(usable_start_ms, st)
        b = min(usable_end_ms, n * 500)
        if b - a >= 1300:
            intervals.append([int(a), int(b)])
    return intervals, cold_ratio


def _best_thumb_ts_ms(good_intervals: list[list[int]], u0: int, u1: int) -> int:
    if good_intervals:
        best = max(good_intervals, key=lambda iv: iv[1] - iv[0])
        return int(best[0] + (best[1] - best[0]) * 0.45)
    return int(u0 + max(0, u1 - u0) * 0.38)


def _make_sdr_thumb(source: Path, target: Path, ts_ms: int):
    target.parent.mkdir(parents=True, exist_ok=True)
    ts_sec = max(0.0, ts_ms / 1000.0)
    vf = []
    try:
        tr = source_transfer(source)
        if tr in ('arib-std-b67', 'smpte2084'):
            vf.append(hdr_to_sdr(tr))
    except Exception:
        pass
    vf.append('scale=540:-2:flags=lanczos')
    tmp = target.with_suffix('.tmp.jpg')
    cmd = [
        media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
        '-ss', f'{ts_sec:.3f}', '-i', str(source),
        '-frames:v', '1', '-vf', ','.join(vf), '-q:v', '4', str(tmp),
    ]
    try:
        media.run(cmd)
        if tmp.is_file() and tmp.stat().st_size > 0:
            os.replace(tmp, target)
            return
    except Exception:
        pass
    # Fallback at 0s
    cmd2 = [
        media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
        '-i', str(source), '-frames:v', '1', '-vf', 'scale=540:-2', '-q:v', '4', str(tmp),
    ]
    try:
        media.run(cmd2)
        if tmp.is_file() and tmp.stat().st_size > 0:
            os.replace(tmp, target)
    except Exception:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def scan() -> dict:
    """Scan `data/model_outfit_library/originals` and sync index.sqlite."""
    with scan_lock:
        _ensure_dirs()
        seen_rels: set[str] = set()
        added = 0
        updated = 0
        removed = 0
        with closing(connect()) as db:
            existing = {r['rel']: dict(r) for r in db.execute('SELECT * FROM assets').fetchall()}
            for path in sorted(ORIGINALS.rglob('*')):
                if not path.is_file() or path.suffix.lower() not in EXT:
                    continue
                if path.name.startswith('.') or path.name.startswith('._'):
                    continue
                rel = path.relative_to(ORIGINALS).as_posix()
                parsed = _parse_rel(rel)
                if not parsed:
                    continue
                store, cat, shoot_date = parsed
                seen_rels.add(rel)
                st = path.stat()
                size = int(st.st_size)
                mtime = int(st.st_mtime)
                prev = existing.get(rel)
                if prev and prev['size'] == size and prev['mtime'] == mtime and prev['duration_ms'] > 0:
                    thumb = CACHE / f"{prev['id']}.jpg"
                    if not thumb.is_file():
                        u0, u1 = prev['usable_start_ms'], prev['usable_end_ms']
                        _make_sdr_thumb(path, thumb, int(u0 + (u1 - u0) * 0.38))
                    continue

                aid = prev['id'] if prev else uid()
                try:
                    info = media.probe(path)
                except Exception:
                    continue
                dur_ms = int(round(float(info.get('duration_ms') or 0)))
                w = int(info.get('display_width') or info.get('width') or 0)
                h = int(info.get('display_height') or info.get('height') or 0)
                fps = float(info.get('fps') or 30.0)
                orient = 'landscape' if w > h else 'portrait'
                u0, u1 = _usable_window(dur_ms)
                too_short = 1 if dur_ms < MIN_USABLE_MS else 0
                good_ivs, cold_ratio, color_abnormal = [], 0.0, 0
                sha = _sha256_file(path)
                ts = now()
                if prev:
                    db.execute(
                        '''UPDATE assets SET store=?, category=?, shoot_date=?, filename=?, size=?, mtime=?,
                           sha256=?, duration_ms=?, usable_start_ms=?, usable_end_ms=?, width=?, height=?,
                           fps=?, orientation=?, too_short=?, good_intervals_json=?, cold_ratio=?,
                           color_abnormal=?, updated_at=? WHERE id=?''',
                        (store, cat, shoot_date, path.name, size, mtime, sha, dur_ms, u0, u1, w, h, fps,
                         orient, too_short, dumps(good_ivs), cold_ratio, color_abnormal, ts, aid),
                    )
                    updated += 1
                else:
                    db.execute(
                        '''INSERT INTO assets (id, rel, store, category, shoot_date, filename, size, mtime,
                           sha256, duration_ms, usable_start_ms, usable_end_ms, width, height, fps,
                           orientation, too_short, is_duplicate, good_intervals_json, cold_ratio,
                           color_abnormal, created_at, updated_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?,?,?,?,?)''',
                        (aid, rel, store, cat, shoot_date, path.name, size, mtime, sha, dur_ms, u0, u1, w, h,
                         fps, orient, too_short, dumps(good_ivs), cold_ratio, color_abnormal, ts, ts),
                    )
                    added += 1
                _make_sdr_thumb(path, CACHE / f'{aid}.jpg', _best_thumb_ts_ms(good_ivs, u0, u1))

            # Remove missing files from DB
            for rel, prev in existing.items():
                if rel not in seen_rels:
                    db.execute('DELETE FROM assets WHERE id=?', (prev['id'],))
                    for ext_f in (CACHE / f"{prev['id']}.jpg", CACHE / f"{prev['id']}-preview.mp4"):
                        ext_f.unlink(missing_ok=True)
                    removed += 1

            # Flag exact-hash duplicates within same (store, category, shoot_date)
            db.execute('UPDATE assets SET is_duplicate=0')
            rows = db.execute(
                'SELECT id, store, category, shoot_date, sha256, width, size FROM assets ORDER BY width DESC, size DESC, filename ASC'
            ).fetchall()
            seen_keys: set[tuple[str, str, str, str]] = set()
            for r in rows:
                if not r['sha256']:
                    continue
                k = (r['store'], r['category'], r['shoot_date'], r['sha256'])
                if k in seen_keys:
                    db.execute('UPDATE assets SET is_duplicate=1 WHERE id=?', (r['id'],))
                else:
                    seen_keys.add(k)
            db.commit()
            total = db.execute('SELECT COUNT(*) FROM assets').fetchone()[0]
        return {'added': added, 'updated': updated, 'removed': removed, 'total': total}


def ensure_preview(row) -> Path:
    aid = row['id']
    src = ORIGINALS / row['rel']
    if not src.is_file():
        raise LookupError('原视频文件不存在')
    dst = CACHE / f'{aid}-preview.mp4'
    if dst.is_file() and dst.stat().st_size > 0 and dst.stat().st_mtime >= src.stat().st_mtime:
        return dst
    with media_lock:
        if dst.is_file() and dst.stat().st_size > 0 and dst.stat().st_mtime >= src.stat().st_mtime:
            return dst
        vf = []
        try:
            tr = source_transfer(src)
            if tr in ('arib-std-b67', 'smpte2084'):
                vf.append(hdr_to_sdr(tr))
        except Exception:
            pass
        vf.append('scale=540:-2:flags=lanczos')
        tmp = dst.with_suffix('.tmp.mp4')
        cmd = [
            media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
            '-i', str(src), '-vf', ','.join(vf), '-an',
            '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '24',
            '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(tmp),
        ]
        media.run(cmd)
        os.replace(tmp, dst)
        return dst


def _asset_dict(row) -> dict:
    aid = row['id']
    return {
        'id': aid,
        'rel': row['rel'],
        'store': row['store'],
        'category': row['category'],
        'category_label': CATEGORY_LABELS.get(row['category'], row['category']),
        'shoot_date': row['shoot_date'],
        'filename': row['filename'],
        'size': row['size'],
        'duration_ms': row['duration_ms'],
        'usable_start_ms': row['usable_start_ms'],
        'usable_end_ms': row['usable_end_ms'],
        'width': row['width'],
        'height': row['height'],
        'fps': round(float(row['fps'] or 30.0), 2),
        'orientation': row['orientation'],
        'too_short': bool(row['too_short']),
        'is_duplicate': bool(row['is_duplicate']),
        'cold_ratio': float(row['cold_ratio'] or 0.0),
        'color_abnormal': bool(row['color_abnormal']),
        'cover_url': f'{PREFIX}cover/{aid}',
        'preview_url': f'{PREFIX}preview/{aid}',
        'source_url': f'{PREFIX}source/{aid}',
        'created_at': row['created_at'],
        'updated_at': row['updated_at'],
    }


def _date_sort_key(d: str):
    nums = [int(x) for x in re.findall(r'\d+', d)]
    return (tuple(nums), d)


def _build_catalog_payload() -> dict:
    with closing(connect()) as db:
        rows = db.execute(
            'SELECT * FROM assets ORDER BY store ASC, category ASC, shoot_date DESC, filename ASC'
        ).fetchall()
    items = [_asset_dict(r) for r in rows]
    store_summary: dict[str, dict] = {}
    all_stores: list[str] = []
    for raw_st in STORES:
        nm = str(raw_st.get('name') or raw_st.get('id') or '').strip() if isinstance(raw_st, dict) else str(raw_st).strip()
        if nm and nm not in all_stores:
            all_stores.append(nm)
    for it in items:
        if it['store'] not in all_stores:
            all_stores.append(it['store'])
    for st in all_stores:
        store_summary[st] = {
            'store': st,
            'model_tryon': 0,
            'store_daily': 0,
            'customer_browse': 0,
            'usable_model_tryon': 0,
            'usable_store_daily': 0,
            'usable_customer_browse': 0,
            'dates': [],
            'date_counts': {},
        }
    for it in items:
        s = store_summary[it['store']]
        cat = it['category']
        s[cat] = s.get(cat, 0) + 1
        usable = (not it['too_short']) and (not it['is_duplicate'])
        if usable:
            s[f'usable_{cat}'] = s.get(f'usable_{cat}', 0) + 1
        if cat == 'model_tryon' and it['shoot_date']:
            dt = it['shoot_date']
            s['date_counts'][dt] = s['date_counts'].get(dt, 0) + (1 if usable else 0)
    for st, s in store_summary.items():
        s['dates'] = sorted(s['date_counts'].keys(), key=_date_sort_key, reverse=True)
        missing = []
        if s['usable_model_tryon'] == 0:
            missing.append('模特上身')
        if s['usable_store_daily'] == 0:
            missing.append('店内日常')
        if s['usable_customer_browse'] == 0:
            missing.append('顾客逛店')
        s['missing'] = missing
        s['ready'] = len(missing) == 0

    return {
        'items': items,
        'total': len(items),
        'stores': [store_summary[st] for st in all_stores],
        'categories': [
            {'id': 'model_tryon', 'label': '模特上身', 'dated': True},
            {'id': 'store_daily', 'label': '店内日常', 'dated': False},
            {'id': 'customer_browse', 'label': '顾客逛店', 'dated': False},
        ],
        'pace_presets': list(PACE_PRESETS.values()),
    }


def list_bgm_tracks() -> list[dict]:
    items: list[dict] = []
    seen: set[str] = set()
    for folder in BGM_DIRS:
        if not folder.is_dir():
            continue
        for p in sorted(folder.iterdir()):
            if not p.is_file() or p.suffix.lower() not in ('.wav', '.mp3', '.m4a', '.flac', '.aac'):
                continue
            if p.name in seen:
                continue
            seen.add(p.name)
            items.append({
                'file': p.name,
                'label': BGM_LABELS.get(p.name, p.stem),
                'default': p.name == DEFAULT_BGM_FILE,
            })
    items.sort(key=lambda x: (0 if x['file'] == DEFAULT_BGM_FILE else 1, x['file']))
    return items


def _resolve_bgm_path(bgm_file: str) -> Path | None:
    if not bgm_file:
        return None
    name = Path(bgm_file).name
    for folder in BGM_DIRS:
        p = folder / name
        if p.is_file():
            return p
    return None


def list_writing_factory_scripts(limit: int = 80) -> list[dict]:
    """Read finalized (and recent) scripts directly from 文案工厂 (`content_workbench.db`)."""
    if not WORKBENCH_DB.is_file():
        return []
    out: list[dict] = []
    try:
        with closing(sqlite3.connect(f'file:{WORKBENCH_DB}?mode=ro', uri=True, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                '''SELECT s.session_id, s.title, s.final_version_id, s.finalized_at, s.updated_at,
                          v.version_id, v.content, v.estimated_seconds
                   FROM creative_v2_sessions s
                   JOIN creative_v2_versions v
                     ON v.version_id = COALESCE(
                         s.final_version_id,
                         (SELECT v2.version_id FROM creative_v2_versions v2
                          WHERE v2.session_id = s.session_id ORDER BY v2.created_at DESC LIMIT 1)
                     )
                   WHERE s.deleted_at IS NULL AND COALESCE(s.archived, 0) = 0
                     AND TRIM(COALESCE(v.content, '')) != ''
                   ORDER BY (CASE WHEN s.final_version_id IS NOT NULL THEN 0 ELSE 1 END),
                            COALESCE(s.finalized_at, s.updated_at) DESC
                   LIMIT ?''',
                (limit,),
            ).fetchall()
            for r in rows:
                content = str(r['content'] or '').strip()
                chars = len(re.sub(r'[\s\W_]+', '', content))
                est = int(r['estimated_seconds'] or max(8, round(chars / 4.3)))
                out.append({
                    'session_id': r['session_id'],
                    'version_id': r['version_id'],
                    'title': str(r['title'] or '未命名文案').strip(),
                    'content': content,
                    'char_count': chars,
                    'estimated_seconds': est,
                    'finalized': bool(r['final_version_id']),
                    'finalized_at': r['finalized_at'] or '',
                    'updated_at': r['updated_at'] or '',
                })
    except Exception:
        return []
    return out


def _split_script_sentences(text: str) -> list[str]:
    clean = re.sub(r'\r\n?', '\n', str(text or '').strip())
    if not clean:
        return []
    raw_parts = re.split(r'(?<=[。！？!?\n])', clean)
    sentences: list[str] = []
    for p in raw_parts:
        s = re.sub(r'\s+', ' ', p).strip()
        if not s:
            continue
        # Further split overly long single-line sentences on commas if > 32 chars
        if len(s) > 34:
            sub = re.split(r'(?<=[，,；;])', s)
            buf = ''
            for chunk in sub:
                c = chunk.strip()
                if not c:
                    continue
                if buf and len(buf) + len(c) > 26:
                    sentences.append(buf)
                    buf = c
                else:
                    buf += c
            if buf:
                sentences.append(buf)
        else:
            sentences.append(s)
    return sentences or [clean]


def _estimate_script_ms(text: str) -> int:
    sents = _split_script_sentences(text)
    if not sents:
        return 26000
    spoken_chars = sum(len(re.sub(r'[\s\W_]+', '', s)) for s in sents)
    # Calibrated against our Qwen3-TTS active clone (~4.35 chars/sec + natural sentence pauses)
    ms = int(round(spoken_chars / 4.35 * 1000)) + len(sents) * 260 + 800
    return max(8000, ms)


def _asset_good_intervals(asset: dict) -> list[tuple[int, int]]:
    raw = asset.get('good_intervals_json') or '[]'
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        parsed = []
    out: list[tuple[int, int]] = []
    if isinstance(parsed, list):
        for iv in parsed:
            if isinstance(iv, (list, tuple)) and len(iv) == 2 and int(iv[1]) - int(iv[0]) >= 900:
                out.append((int(iv[0]), int(iv[1])))
    if out:
        return out
    u0 = int(asset.get('usable_start_ms') or 0)
    u1 = int(asset.get('usable_end_ms') or asset.get('duration_ms') or 0)
    dur = int(asset.get('duration_ms') or 0)
    if u1 - u0 < 1200:
        u0, u1 = 0, dur
    return [(u0, max(u0 + 800, u1))]


def _pick_clip_slice(asset: dict, target_ms: int, used_ranges: dict[str, list[tuple[int, int]]], rng: random.Random) -> tuple[int, int, int]:
    """Pick `(start_ms, end_ms, safe_end_ms)` strictly inside normal-color `good_intervals`."""
    intervals = _asset_good_intervals(asset)
    # Prefer intervals long enough for target_ms; otherwise pick longest available
    fit = [iv for iv in intervals if (iv[1] - iv[0]) >= target_ms]
    pool_ivs = fit if fit else sorted(intervals, key=lambda iv: iv[1] - iv[0], reverse=True)[:2]

    prev = used_ranges.get(asset['id'], [])
    best_s, best_e, best_safe = pool_ivs[0][0], min(pool_ivs[0][1], pool_ivs[0][0] + target_ms), pool_ivs[0][1]
    best_overlap = 10**9
    for _ in range(16):
        iv_s, iv_e = rng.choice(pool_ivs)
        span = max(800, iv_e - iv_s)
        want = min(target_ms, span)
        cand = iv_s if span <= want + 150 else rng.randint(iv_s, max(iv_s, iv_e - want))
        cand_end = cand + want
        overlap = 0
        for ps, pe in prev:
            ov = min(cand_end, pe) - max(cand, ps)
            if ov > 0:
                overlap += ov
        if overlap == 0:
            return cand, cand_end, iv_e
        if overlap < best_overlap:
            best_overlap = overlap
            best_s, best_e, best_safe = cand, cand_end, iv_e
    return best_s, best_e, best_safe


def _make_shot(asset: dict, start_ms: int, end_ms: int, role_label: str, safe_end_ms: int | None = None) -> dict:
    return {
        'shot_id': uid()[:10],
        'asset_id': asset['id'],
        'rel': asset['rel'],
        'filename': asset['filename'],
        'store': asset['store'],
        'category': asset['category'],
        'category_label': CATEGORY_LABELS.get(asset['category'], asset['category']),
        'shoot_date': asset['shoot_date'],
        'start_ms': int(start_ms),
        'end_ms': int(end_ms),
        'safe_end_ms': int(safe_end_ms if safe_end_ms is not None else end_ms),
        'duration_ms': int(max(400, end_ms - start_ms)),
        'source_duration_ms': int(asset['duration_ms']),
        'width': int(asset['width']),
        'height': int(asset['height']),
        'role_label': role_label,
        'cover_url': f"{PREFIX}cover/{asset['id']}",
        'preview_url': f"{PREFIX}preview/{asset['id']}",
    }


def _load_pools(store: str, shoot_date: str) -> tuple[list[dict], list[dict], list[dict]]:
    with closing(connect()) as db:
        m_rows = db.execute(
            '''SELECT * FROM assets
               WHERE store=? AND category='model_tryon' AND shoot_date=?
                 AND too_short=0 AND is_duplicate=0
               ORDER BY filename ASC''',
            (store, shoot_date),
        ).fetchall()
        d_rows = db.execute(
            '''SELECT * FROM assets
               WHERE store=? AND category='store_daily'
                 AND too_short=0 AND is_duplicate=0
               ORDER BY filename ASC''',
            (store,),
        ).fetchall()
        b_rows = db.execute(
            '''SELECT * FROM assets
               WHERE store=? AND category='customer_browse'
                 AND too_short=0 AND is_duplicate=0
               ORDER BY filename ASC''',
            (store,),
        ).fetchall()
    return [dict(r) for r in m_rows], [dict(r) for r in d_rows], [dict(r) for r in b_rows]


BROLL_CATEGORIES = {'store_daily', 'customer_browse'}


def plan_shots(
    store: str,
    shoot_date: str,
    target_total_ms: int,
    pace: str = 't12_fast',
    seed: int | None = None,
    include_bookends: bool = True,
) -> tuple[list[dict], int]:
    """Generate randomized T12Label-style shot sequence combining date model try-ons + store B-roll.

    When `include_bookends=True` and store B-roll (`store_daily` / `customer_browse`) is available,
    both the opening and closing bookends are composed of `store_daily` + `customer_browse` clips,
    framing the central `model_tryon` showcase cleanly.
    """
    p = PACE_PRESETS.get(pace, PACE_PRESETS['t12_fast'])
    seed_val = int(seed) if seed is not None else random.SystemRandom().randint(100000, 999999999)
    rng = random.Random(seed_val)

    model_pool, daily_pool, browse_pool = _load_pools(store, shoot_date)
    if not model_pool and not daily_pool and not browse_pool:
        raise ValueError(f'{store}（{shoot_date or "通用"}）暂无可用素材，请先在穿搭素材库中导入素材')

    # Build shuffled round-robin decks so every outfit gets fair exposure without rapid repeats
    def _make_deck(pool: list[dict]):
        # Prefer >= 1080p clips gently in early slots while still mixing all clips
        if not pool:
            return []
        hi = [a for a in pool if int(a.get('width') or 0) >= 1080]
        lo = [a for a in pool if int(a.get('width') or 0) < 1080]
        rng.shuffle(hi)
        rng.shuffle(lo)
        # Interleave so high-res leads, lower-res sprinkled naturally
        merged: list[dict] = []
        i = j = 0
        while i < len(hi) or j < len(lo):
            for _ in range(2):
                if i < len(hi):
                    merged.append(hi[i])
                    i += 1
            if j < len(lo):
                merged.append(lo[j])
                j += 1
        return merged

    m_deck = _make_deck(model_pool)
    d_deck = _make_deck(daily_pool)
    b_deck = _make_deck(browse_pool)
    m_idx = d_idx = b_idx = 0
    used_ranges: dict[str, list[tuple[int, int]]] = {}

    def _draw(kind: str, last_aid: str, avoid_aids: set[str] | None = None) -> dict | None:
        nonlocal m_deck, d_deck, b_deck, m_idx, d_idx, b_idx
        avoid = avoid_aids or set()
        if kind == 'model_tryon' and m_deck:
            for _ in range(len(m_deck) + 1):
                if m_idx >= len(m_deck):
                    m_deck = _make_deck(model_pool)
                    m_idx = 0
                cand = m_deck[m_idx]
                m_idx += 1
                if (cand['id'] != last_aid and cand['id'] not in avoid) or len(model_pool) == 1:
                    return cand
            return m_deck[0]
        if kind == 'store_daily' and d_deck:
            for _ in range(len(d_deck) + 1):
                if d_idx >= len(d_deck):
                    d_deck = _make_deck(daily_pool)
                    d_idx = 0
                cand = d_deck[d_idx]
                d_idx += 1
                if (cand['id'] != last_aid and cand['id'] not in avoid) or len(daily_pool) == 1:
                    return cand
            return d_deck[0]
        if kind == 'customer_browse' and b_deck:
            for _ in range(len(b_deck) + 1):
                if b_idx >= len(b_deck):
                    b_deck = _make_deck(browse_pool)
                    b_idx = 0
                cand = b_deck[b_idx]
                b_idx += 1
                if (cand['id'] != last_aid and cand['id'] not in avoid) or len(browse_pool) == 1:
                    return cand
            return b_deck[0]
        return None

    has_model = bool(model_pool)
    has_daily = bool(daily_pool)
    has_browse = bool(browse_pool)
    has_broll = has_daily or has_browse

    def _bookend_kinds(is_opening: bool) -> list[str]:
        if not has_broll or not include_bookends or target_total_ms < 4500:
            return []
        avail = ([ 'store_daily' ] if has_daily else []) + ([ 'customer_browse' ] if has_browse else [])
        return [rng.choice(avail)]

    # 1. Opening bookends: store_daily + customer_browse
    opening_shots: list[dict] = []
    opening_aids: set[str] = set()
    for kind in _bookend_kinds(True):
        last_aid = opening_shots[-1]['asset_id'] if opening_shots else ''
        asset = _draw(kind, last_aid)
        if not asset:
            continue
        dur = rng.randint(min(p['max_ms'], p['min_ms'] + 150), p['max_ms'])
        s0, s1, safe_e = _pick_clip_slice(asset, dur, used_ranges, rng)
        used_ranges.setdefault(asset['id'], []).append((s0, s1))
        opening_aids.add(asset['id'])
        opening_shots.append(_make_shot(asset, s0, s1, '开场定调', safe_end_ms=safe_e))

    # 2. Reserve closing bookends: customer_browse + store_daily (distinct from opening whenever pool permits)
    closing_shots: list[dict] = []
    closing_aids: set[str] = set()
    for kind in _bookend_kinds(False):
        last_aid = closing_shots[-1]['asset_id'] if closing_shots else ''
        pool_len = len(daily_pool) if kind == 'store_daily' else len(browse_pool)
        avoid = opening_aids if pool_len > len(opening_aids) + 1 else set()
        asset = _draw(kind, last_aid, avoid_aids=avoid)
        if not asset:
            continue
        dur = rng.randint(min(p['max_ms'], p['min_ms'] + 150), p['max_ms'] + 150)
        s0, s1, safe_e = _pick_clip_slice(asset, dur, used_ranges, rng)
        used_ranges.setdefault(asset['id'], []).append((s0, s1))
        closing_aids.add(asset['id'])
        closing_shots.append(_make_shot(asset, s0, s1, '氛围收尾', safe_end_ms=safe_e))

    opening_ms = sum(int(s['duration_ms']) for s in opening_shots)
    closing_ms = sum(int(s['duration_ms']) for s in closing_shots)
    mid_target = max(0, target_total_ms - opening_ms - closing_ms)

    # 3. Middle body: model_tryon showcase with light B-roll interleaving, cleanly framing between bookends
    middle_shots: list[dict] = []
    mid_acc = 0
    model_streak = 0
    broll_toggle = rng.randint(0, 1)
    # Keep ~72% model / ~28% B-roll overall with 1 opening + 1 closing B-roll bookend
    next_broll_after = rng.randint(3, 4) if (opening_shots and closing_shots) else rng.randint(2, 3)
    first_close_aid = closing_shots[0]['asset_id'] if closing_shots else ''
    max_mid_shots = max(1, 85 - len(opening_shots) - len(closing_shots))

    while mid_acc < mid_target - 350 and len(middle_shots) < max_mid_shots:
        rem = mid_target - mid_acc
        is_mid_first = len(middle_shots) == 0
        is_mid_last = rem <= p['max_ms'] + 650
        last_aid = middle_shots[-1]['asset_id'] if middle_shots else (opening_shots[-1]['asset_id'] if opening_shots else '')

        if has_model and (is_mid_first or (is_mid_last and closing_shots)):
            kind = 'model_tryon'
            model_streak += 1
        elif has_model and has_broll:
            if model_streak >= next_broll_after and not (closing_shots and rem <= p['max_ms'] * 2):
                if has_daily and has_browse:
                    kind = 'store_daily' if (broll_toggle % 2 == 0) else 'customer_browse'
                    broll_toggle += 1
                else:
                    kind = 'store_daily' if has_daily else 'customer_browse'
                model_streak = 0
                next_broll_after = rng.randint(3, 4) if (opening_shots and closing_shots) else rng.randint(2, 4)
            else:
                kind = 'model_tryon'
                model_streak += 1
        elif has_model:
            kind = 'model_tryon'
        else:
            if has_daily and has_browse:
                kind = 'store_daily' if (broll_toggle % 2 == 0) else 'customer_browse'
                broll_toggle += 1
            else:
                kind = 'store_daily' if has_daily else 'customer_browse'

        avoid = {first_close_aid} if (is_mid_last and first_close_aid) else None
        asset = _draw(kind, last_aid, avoid_aids=avoid)
        if not asset:
            asset = _draw('model_tryon', last_aid) or _draw('store_daily', last_aid) or _draw('customer_browse', last_aid)
        if not asset:
            break

        if is_mid_last:
            dur = max(1000, min(rem, p['max_ms'] + 450))
        elif kind != 'model_tryon':
            dur = rng.randint(p['min_ms'], int((p['min_ms'] + p['max_ms']) * 0.55))
        else:
            dur = rng.randint(p['min_ms'], p['max_ms'])
            if rem - dur < 950:
                dur = rem

        s0, s1, safe_e = _pick_clip_slice(asset, dur, used_ranges, rng)
        used_ranges.setdefault(asset['id'], []).append((s0, s1))
        role = CATEGORY_LABELS.get(asset['category'], '画面')
        middle_shots.append(_make_shot(asset, s0, s1, role, safe_end_ms=safe_e))
        mid_acc += (s1 - s0)

    shots = opening_shots + middle_shots + closing_shots
    if len(shots) >= 2:
        if not opening_shots:
            shots[0]['role_label'] = '开场定调'
        if not closing_shots:
            shots[-1]['role_label'] = '氛围收尾'
    return shots, seed_val


def _align_shots_to_duration(shots: list[dict], target_ms: int, store: str, shoot_date: str, pace: str, seed: int) -> list[dict]:
    """Adjust shot list cleanly so total video duration matches exact Qwen3-TTS spoken duration,
    while preserving opening & closing B-roll (`store_daily` / `customer_browse`) bookends.
    """
    if not shots:
        new_shots, _ = plan_shots(store, shoot_date, target_ms, pace=pace, seed=seed)
        return new_shots

    p = PACE_PRESETS.get(pace, PACE_PRESETS['t12_fast'])
    cur = [dict(s) for s in shots]

    # Detect protected opening & closing B-roll bookends (1 each) so trims/extends happen in the middle
    head_len = 1 if (len(cur) >= 4 and cur[0].get('category') in BROLL_CATEGORIES) else 0
    tail_len = 1 if (len(cur) >= 4 and cur[-1].get('category') in BROLL_CATEGORIES) else 0
    if head_len + tail_len >= len(cur) - 1:
        head_len = tail_len = 0

    total = sum(int(s['duration_ms']) for s in cur)

    # Case 1: Need to shorten — pop from middle right before closing B-roll tail
    while total > target_ms + 300 and len(cur) > max(2, head_len + tail_len + 1):
        excess = total - target_ms
        pop_idx = len(cur) - tail_len - 1
        if pop_idx < head_len:
            break
        cand = cur[pop_idx]
        if int(cand['duration_ms']) <= excess + 500:
            total -= int(cand['duration_ms'])
            cur.pop(pop_idx)
        else:
            break

    # Fine-tune proportionally across shots down to min 950ms
    total = sum(int(s['duration_ms']) for s in cur)
    if total > target_ms:
        excess = total - target_ms
        for s in reversed(cur):
            if excess <= 0:
                break
            can_cut = max(0, int(s['duration_ms']) - 950)
            cut = min(can_cut, excess)
            if cut > 0:
                s['end_ms'] = int(s['end_ms']) - cut
                s['duration_ms'] = int(s['duration_ms']) - cut
                excess -= cut

    # Case 2: Need to lengthen
    total = sum(int(s['duration_ms']) for s in cur)
    if total < target_ms - 150:
        deficit = target_ms - total
        # First gently extend shots that have spare source footage (up to +450ms each)
        for s in cur:
            if deficit <= 0:
                break
            max_end = int(s.get('safe_end_ms') or s.get('source_duration_ms') or s['end_ms'])
            room = max(0, max_end - int(s['end_ms']) - 150)
            cap = max(0, (p['max_ms'] + 450) - int(s['duration_ms']))
            add = min(deficit, room, cap)
            if add > 0:
                s['end_ms'] = int(s['end_ms']) + add
                s['duration_ms'] = int(s['duration_ms']) + add
                deficit -= add

    # If still short, insert fresh middle shots right before closing B-roll tail
    total = sum(int(s['duration_ms']) for s in cur)
    if total < target_ms - 200:
        extra, _ = plan_shots(store, shoot_date, target_ms - total, pace=pace, seed=seed + 7919, include_bookends=False)
        insert_idx = len(cur) - tail_len
        prev_aid = cur[insert_idx - 1]['asset_id'] if insert_idx > 0 else ''
        if extra and prev_aid and extra[0]['asset_id'] == prev_aid and len(extra) > 1:
            extra = extra[1:] + extra[:1]
        for s in extra:
            s['role_label'] = CATEGORY_LABELS.get(s['category'], '画面')
        cur[insert_idx:insert_idx] = extra

    # Final exact trim on last shot so sum == target_ms within +-50ms
    total = sum(int(s['duration_ms']) for s in cur)
    if cur and total > target_ms:
        diff = total - target_ms
        if int(cur[-1]['duration_ms']) - diff >= 700:
            cur[-1]['end_ms'] = int(cur[-1]['end_ms']) - diff
            cur[-1]['duration_ms'] = int(cur[-1]['duration_ms']) - diff
    elif cur and total < target_ms:
        diff = target_ms - total
        max_end = int(cur[-1].get('safe_end_ms') or cur[-1].get('source_duration_ms') or cur[-1]['end_ms'])
        add = min(diff, max(0, max_end - int(cur[-1]['end_ms'])))
        if add > 0:
            cur[-1]['end_ms'] = int(cur[-1]['end_ms']) + add
            cur[-1]['duration_ms'] = int(cur[-1]['duration_ms']) + add

    if len(cur) >= 2:
        for i in range(max(1, head_len)):
            cur[i]['role_label'] = '开场定调'
        for i in range(1, max(1, tail_len) + 1):
            cur[-i]['role_label'] = '氛围收尾'
    return cur


def _project_dict(row) -> dict:
    shots = json.loads(row['shots_json'] or '[]')
    sub_style = dict(DEFAULT_SUBTITLE_STYLE, **(json.loads(row['subtitle_style_json'] or '{}') or {}))
    cover_cfg = json.loads(row['cover_config_json'] or '{}') or {}
    pid = row['id']
    has_export = bool(row['export_file']) and (EXPORTS / row['export_file']).is_file()
    cat_counts = {'model_tryon': 0, 'store_daily': 0, 'customer_browse': 0}
    for s in shots:
        c = s.get('category')
        if c in cat_counts:
            cat_counts[c] += 1
    return {
        'id': pid,
        'title': row['title'],
        'store': row['store'],
        'shoot_date': row['shoot_date'],
        'pace': row['pace'],
        'pace_label': (PACE_PRESETS.get(row['pace']) or PACE_PRESETS['t12_fast'])['name'],
        'seed': row['seed'],
        'source_session_id': row['source_session_id'],
        'source_version_id': row['source_version_id'],
        'script_text': row['script_text'],
        'bgm_file': row['bgm_file'],
        'bgm_label': BGM_LABELS.get(row['bgm_file'], Path(row['bgm_file']).stem if row['bgm_file'] else '无 BGM'),
        'subtitle_style': sub_style,
        'cover_config': cover_cfg,
        'shots': shots,
        'shot_count': len(shots),
        'category_counts': cat_counts,
        'estimated_duration_ms': row['estimated_duration_ms'],
        'actual_duration_ms': row['actual_duration_ms'],
        'total_duration_ms': sum(int(s.get('duration_ms') or 0) for s in shots),
        'export_status': row['export_status'],
        'export_progress': row['export_progress'],
        'export_stage': row['export_stage'],
        'export_error': row['export_error'],
        'export_ready': has_export,
        'export_size': row['export_size'],
        'export_video_url': f'{PREFIX}projects/{pid}/export-video' if has_export else '',
        'download_url': f'{PREFIX}projects/{pid}/download' if has_export else '',
        'cover_url': f'{PREFIX}projects/{pid}/cover',
        'created_at': row['created_at'],
        'updated_at': row['updated_at'],
    }


def get_project_dict(pid: str) -> dict:
    with closing(connect()) as db:
        row = db.execute('SELECT * FROM projects WHERE id=?', (pid,)).fetchone()
    if not row:
        raise LookupError('任务不存在')
    return _project_dict(row)


def _save_cover_config(pid: str, cfg: dict):
    with closing(connect()) as db:
        db.execute('UPDATE projects SET cover_config_json=?, updated_at=? WHERE id=?', (dumps(cfg), now(), pid))
        db.commit()


COVERS = ModelOutfitCovers(ORIGINALS, CACHE / 'covers', get_project_dict, _save_cover_config)


def export_jianying_package(pid: str, work_dir: Path, name: str | None = None, use_preview: bool = False) -> tuple[Path, dict]:
    """Package an editable multi-track Jianying Pro draft for a 模特穿搭 project:
    muted deduplicated video clips + Qwen3-TTS narration + BGM + editable subtitles + cover.
    Does not alter existing MP4 export output.
    """
    from app.video import video_jianying

    proj = get_project_dict(pid)
    shots = proj.get('shots') or []
    if not shots:
        raise ValueError('当前任务没有可用画面镜头，无法导出到剪映')

    script_text = str(proj.get('script_text') or '').strip()
    narration_wav: Path | None = None
    cues: list[dict] = []
    aligned_shots = [dict(s) for s in shots]
    voice_tmp = work_dir / '_voice_tmp'

    if script_text:
        try:
            voice_tmp.mkdir(parents=True, exist_ok=True)
            sents = _split_script_sentences(script_text)
            segs = []
            cursor = 0
            for idx, s in enumerate(sents):
                c = max(1, len(re.sub(r'[\s\W_]+', '', s)))
                dur = max(900, int(round(c / 4.35 * 1000)) + 260)
                segs.append({'id': f's{idx+1:03d}', 'text': s, 'start_ms': cursor, 'end_ms': cursor + dur})
                cursor += dur
            narration_wav, report = voice.build(
                segs,
                TTS_CACHE,
                voice_tmp,
                engine='qwen3',
                settings=voice.local_settings(PROJECT_ROOT / 'data/production'),
                fit_duration=True,
            )
            spoken_end = voice.speech_end_ms(report)
            if spoken_end < 1500:
                spoken_end = voice.duration_ms(narration_wav)
            target_total_ms = max(3000, spoken_end + 550)
            aligned_shots = _align_shots_to_duration(
                shots, target_total_ms, proj['store'], proj['shoot_date'], proj['pace'], int(proj['seed'] or 12345)
            )
            synced = [
                {'id': r.get('segment_id'), 'text': r['text'], 'start_ms': r['spoken_start_ms'], 'end_ms': r['spoken_end_ms']}
                for r in report
                if r.get('text') and r['spoken_end_ms'] > r['spoken_start_ms']
            ]
            if synced:
                cues = captions.build(synced)
        except Exception:
            narration_wav = None

    aids = list(dict.fromkeys(str(s.get('asset_id') or '') for s in aligned_shots if s.get('asset_id')))
    with closing(connect()) as db:
        qmarks = ','.join('?' for _ in aids)
        arows = (
            {r['id']: r for r in db.execute(f'SELECT * FROM assets WHERE id IN ({qmarks})', tuple(aids)).fetchall()}
            if aids else {}
        )

    paths: dict[str, Path] = {}
    sizes: dict[str, tuple[int, int]] = {}
    durations: dict[str, int] = {}
    for s in aligned_shots:
        aid = str(s.get('asset_id') or '')
        if not aid or aid in paths:
            continue
        arow = arows.get(aid)
        src = ORIGINALS / (arow['rel'] if arow else s['rel'])
        if use_preview and arow:
            try:
                src = ensure_preview(arow)
            except Exception:
                pass
        if not src.is_file():
            raise FileNotFoundError(f"素材原片不存在：{s.get('filename') or aid}")
        paths[aid] = src
        info = media.probe(src)
        sizes[aid] = (int(info['width']), int(info['height']))
        durations[aid] = int(info['duration_ms'])

    jy_shots = []
    for s in aligned_shots:
        aid = str(s.get('asset_id') or '')
        if aid not in paths:
            continue
        s0 = max(0, int(s.get('start_ms') or 0))
        s1 = max(s0 + 300, int(s.get('end_ms') or (s0 + int(s.get('duration_ms') or 1500))))
        dur_ms = max(300, s1 - s0)
        jy_shots.append(dict(
            asset_id=aid,
            source_start_ms=s0,
            source_end_ms=s1,
            source_duration_ms=durations.get(aid, int(s.get('source_duration_ms') or dur_ms)),
            duration_ms=dur_ms,
            frames=max(1, round(dur_ms * FPS / 1000.0)),
            playback_rate=1.0,
            volume=0.0,
        ))
    if not jy_shots:
        raise ValueError('没有可打包的有效画面片段')

    total_ms = sum(x['duration_ms'] for x in jy_shots)
    jy_cues = [
        dict(start_ms=int(c['start_ms']), end_ms=int(c['end_ms']), text=str(c['text']))
        for c in cues
        if c.get('text') and int(c.get('end_ms') or 0) > int(c.get('start_ms') or 0)
    ]
    plan = dict(
        id=pid,
        width=CANVAS_W,
        height=CANVAS_H,
        duration_ms=total_ms,
        shots=jy_shots,
        video_mute=True,
        captions=jy_cues,
        subtitle_style=proj.get('subtitle_style') or dict(DEFAULT_SUBTITLE_STYLE),
    )

    music_src = _resolve_bgm_path(proj.get('bgm_file') or '')

    def _build(folder: Path, title: str):
        media_dir = folder / 'media'
        media_dir.mkdir(parents=True, exist_ok=True)
        nar_local = None
        if narration_wav and narration_wav.is_file():
            nar_local = media_dir / 'narration.wav'
            shutil.copy2(narration_wav, nar_local)
        music_local = None
        if music_src and music_src.is_file():
            music_local = media_dir / f'bgm{music_src.suffix}'
            shutil.copy2(music_src, music_local)
        built = video_jianying.write_draft(plan, paths, sizes, folder, title, narration=nar_local, music=music_local)
        try:
            cov_src = COVERS.render_for_canvas(pid, CANVAS_W, CANVAS_H)
            if cov_src and cov_src.is_file():
                shutil.copy2(cov_src, folder / 'draft_cover.jpg')
        except Exception:
            pass
        return built

    draft_title = name or f"模特穿搭-{proj.get('store') or '门店'}-{proj.get('shoot_date') or ''}-{pid[:6]}"
    try:
        return video_jianying.package_draft(work_dir, draft_title, _build, use_preview=use_preview)
    finally:
        shutil.rmtree(voice_tmp, ignore_errors=True)


def _mo_jianying_jobs():
    from app.video.video_jianying import AsyncJianyingJobs
    return AsyncJianyingJobs(
        CACHE / 'jianying_packages',
        export_jianying_package,
        lambda pid, jid: f'{PREFIX}projects/{pid}/jianying-drafts/{jid}/download',
        thread_name='mo-jianying',
    )


JIANYING_JOBS = _mo_jianying_jobs()


def create_project(payload: dict) -> dict:
    store = normalize_store(payload.get('store') or '')
    if not store:
        raise ValueError('请选择门店')
    shoot_date = str(payload.get('shoot_date') or '').strip()
    pace = str(payload.get('pace') or 't12_fast').strip()
    if pace not in PACE_PRESETS:
        pace = 't12_fast'
    script_text = str(payload.get('script_text') or '').strip()
    if not script_text:
        raise ValueError('请先选择或输入口播文案')

    title = str(payload.get('title') or '').strip()
    if not title:
        title = f'{store} · {shoot_date} 模特穿搭' if shoot_date else f'{store} 模特穿搭'
    bgm_file = payload.get('bgm_file')
    if bgm_file is None:
        bgm_file = DEFAULT_BGM_FILE if _resolve_bgm_path(DEFAULT_BGM_FILE) else ''
    else:
        bgm_file = str(bgm_file).strip()

    sub_style = dict(DEFAULT_SUBTITLE_STYLE)
    if isinstance(payload.get('subtitle_style'), dict):
        sub_style = sub_style_mod.validate(dict(sub_style, **payload['subtitle_style']))

    est_ms = _estimate_script_ms(script_text)
    shots, seed_val = plan_shots(store, shoot_date, est_ms, pace=pace)

    pid = uid()
    ts = now()
    cover_enabled = bool(payload.get('cover_enabled', True))
    with closing(connect()) as db:
        db.execute(
            '''INSERT INTO projects (id, title, store, shoot_date, pace, seed, source_session_id,
               source_version_id, script_text, bgm_file, subtitle_style_json, cover_config_json,
               shots_json, estimated_duration_ms, actual_duration_ms, export_status, export_progress,
               export_stage, export_error, export_file, export_size, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,'idle',0,'','','',0,?,?)''',
            (
                pid, title[:60], store, shoot_date, pace, seed_val,
                str(payload.get('source_session_id') or '').strip(),
                str(payload.get('source_version_id') or '').strip(),
                script_text, bgm_file, dumps(sub_style), dumps({'enabled': cover_enabled}),
                dumps(shots), est_ms, ts, ts,
            ),
        )
        db.commit()
    return get_project_dict(pid)


def _update_export(pid: str, status: str, progress: int, stage: str, error: str = '', export_file: str = '', size: int = 0, actual_ms: int | None = None, shots: list[dict] | None = None):
    with closing(connect()) as db:
        fields = ['export_status=?', 'export_progress=?', 'export_stage=?', 'export_error=?', 'updated_at=?']
        vals: list = [status, int(progress), stage, error, now()]
        if export_file:
            fields.append('export_file=?')
            vals.append(export_file)
        if size:
            fields.append('export_size=?')
            vals.append(int(size))
        if actual_ms is not None:
            fields.append('actual_duration_ms=?')
            vals.append(int(actual_ms))
        if shots is not None:
            fields.append('shots_json=?')
            vals.append(dumps(shots))
        vals.append(pid)
        db.execute(f"UPDATE projects SET {', '.join(fields)} WHERE id=?", vals)
        db.commit()


def _mix_outfit_audio(video: Path, narration: Path, music: Path | None, total_ms: int) -> list[str]:
    """Mux Qwen3-TTS narration (-16 LUFS) with a warmer boutique BGM bed (-23.5 LUFS) for 模特穿搭."""
    seconds = f'{total_ms / 1000:.3f}'
    sr = voice.SAMPLE_RATE
    args = [media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-y', '-i', str(video), '-i', str(narration)]
    v_chain = f'[1:a]loudnorm=I={voice.VOICE_LUFS}:TP=-1.5:LRA=11,aresample={sr},aformat=channel_layouts=stereo'
    if music:
        sec_f = total_ms / 1000.0
        length = max(1.0, voice.duration_ms(music) / 1000.0)
        cf = voice.CROSSFADE
        step = max(1.0, length - cf)
        copies = 1 if length >= sec_f else math.ceil((sec_f - cf) / step)
        music_inputs = [x for _ in range(copies) for x in ('-i', str(music))]
        parts = [f'[{2 + i}:a]aresample={sr},aformat=channel_layouts=stereo[m{i}]' for i in range(copies)]
        chain = '[m0]'
        for i in range(1, copies):
            nxt = f'[mx{i}]'
            parts.append(f'{chain}[m{i}]acrossfade=d={cf}:c1=tri:c2=tri{nxt}')
            chain = nxt
        parts.append(
            f'{chain}atrim=0:{sec_f:.3f},aresample={sr},aformat=channel_layouts=stereo,'
            f'loudnorm=I={MO_MUSIC_LUFS}:TP=-2.5:LRA=11,aresample={sr},'
            f'afade=t=in:d=0.8,afade=t=out:st={max(0.0, sec_f - 2.2):.3f}:d=2.2[m]'
        )
        bed = ';'.join(parts)
        args += music_inputs
        graph = (
            f'{bed};{v_chain},asplit=2[v][key];[m][key]{MO_MUSIC_DUCK}[duck];'
            f'[v][duck]amix=inputs=2:normalize=0,alimiter=limit=0.95,atrim=0:{seconds}[a]'
        )
    else:
        graph = f'{v_chain},apad=whole_dur={seconds},atrim=0:{seconds}[a]'
    return args + [
        '-filter_complex', graph, '-map', '0:v:0', '-map', '[a]',
        '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k',
        '-ar', str(sr), '-ac', '2', '-t', seconds, '-movflags', '+faststart',
    ]


def backfill_color_intervals(store: str | None = None, max_workers: int = 4) -> dict:
    """Populate `good_intervals_json` & `cold_ratio` for existing assets missing color analysis."""
    with closing(connect()) as db:
        if store:
            rows = db.execute(
                "SELECT * FROM assets WHERE store=? AND too_short=0 AND (good_intervals_json='[]' OR good_intervals_json='')",
                (store,),
            ).fetchall()
        else:
            rows = db.execute(
                "SELECT * FROM assets WHERE too_short=0 AND (good_intervals_json='[]' OR good_intervals_json='')"
            ).fetchall()
    rows = [dict(r) for r in rows]
    if not rows:
        return {'checked': 0, 'with_cold': 0, 'abnormal': 0}

    def _job(r):
        src = ORIGINALS / r['rel']
        if not src.is_file():
            return r['id'], [], 0.0, 0, r['usable_start_ms'], r['usable_end_ms'], src
        ivs, cr = _detect_normal_color_intervals(src, int(r['usable_start_ms']), int(r['usable_end_ms']))
        ab = 1 if not ivs else 0
        return r['id'], ivs, cr, ab, int(r['usable_start_ms']), int(r['usable_end_ms']), src

    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        results = list(ex.map(_job, rows))

    with_cold = 0
    abnormal = 0
    with closing(connect()) as db:
        for aid, ivs, cr, ab, u0, u1, src in results:
            if cr > 0:
                with_cold += 1
            if ab:
                abnormal += 1
            db.execute(
                'UPDATE assets SET good_intervals_json=?, cold_ratio=?, color_abnormal=?, updated_at=? WHERE id=?',
                (dumps(ivs), cr, ab, now(), aid),
            )
            # Refresh thumbnail from a guaranteed normal-color frame if clip had any cold frames
            if cr > 0 and ivs and src.is_file():
                _make_sdr_thumb(src, CACHE / f'{aid}.jpg', _best_thumb_ts_ms(ivs, u0, u1))
        db.commit()
    return {'checked': len(results), 'with_cold': with_cold, 'abnormal': abnormal}


def _run_export(pid: str):
    work = Path(tempfile.mkdtemp(prefix=f'model-outfit-{pid[:8]}-'))
    try:
        proj = get_project_dict(pid)
        script_text = str(proj.get('script_text') or '').strip()
        if not script_text:
            raise ValueError('口播文案为空，无法渲染配音')
        shots = proj.get('shots') or []
        if not shots:
            raise ValueError('当前任务没有可用画面镜头')

        # 1. Synthesize calibrated Qwen3-TTS active voice clone narration
        _update_export(pid, 'running', 10, '正在用 Qwen3-TTS 克隆音色渲染自然口播配音…')
        sents = _split_script_sentences(script_text)
        # Build estimated initial segment slots (video_narration.build with fit_duration=True ignores slot cramming and uses true natural human speech duration!)
        segs = []
        cursor = 0
        for idx, s in enumerate(sents):
            c = max(1, len(re.sub(r'[\s\W_]+', '', s)))
            dur = max(900, int(round(c / 4.35 * 1000)) + 260)
            segs.append({'id': f's{idx+1:03d}', 'text': s, 'start_ms': cursor, 'end_ms': cursor + dur})
            cursor += dur

        narration_wav, report = voice.build(
            segs,
            TTS_CACHE,
            work,
            engine='qwen3',
            settings=voice.local_settings(PROJECT_ROOT / 'data/production'),
            fit_duration=True,
        )
        spoken_end = voice.speech_end_ms(report)
        if spoken_end < 1500:
            spoken_end = voice.duration_ms(narration_wav)
        target_total_ms = max(3000, spoken_end + 550)

        # 2. Align shot sequence to exact natural narration duration
        _update_export(pid, 'running', 38, f'口播时长 {target_total_ms/1000:.1f}s，对齐 T12 节奏镜头…')
        aligned_shots = _align_shots_to_duration(
            shots, target_total_ms, proj['store'], proj['shoot_date'], proj['pace'], int(proj['seed'] or 12345)
        )
        total_ms = sum(int(s['duration_ms']) for s in aligned_shots)
        if total_ms < spoken_end + 200:
            total_ms = spoken_end + 400
        _update_export(pid, 'running', 42, f'开始渲染 {len(aligned_shots)} 段高清竖屏画面…', actual_ms=total_ms, shots=aligned_shots)

        # 3. Render each shot cleanly (1080x1920, 30fps, muted, 100% pure original colors — zero filter!)
        seg_files: list[Path] = []
        n_shots = len(aligned_shots)
        for i, shot in enumerate(aligned_shots):
            src = ORIGINALS / shot['rel']
            if not src.is_file():
                continue
            s_sec = max(0.0, int(shot['start_ms']) / 1000.0)
            d_sec = max(0.35, int(shot['duration_ms']) / 1000.0)
            out_seg = work / f'shot-{i:03d}.mp4'
            vf = []
            try:
                tr = source_transfer(src)
                if tr in ('arib-std-b67', 'smpte2084'):
                    vf.append(hdr_to_sdr(tr))
            except Exception:
                pass
            vf.append(
                f'scale={CANVAS_W}:{CANVAS_H}:force_original_aspect_ratio=increase,'
                f'crop={CANVAS_W}:{CANVAS_H},setsar=1,fps={FPS},format=yuv420p'
            )
            cmd = [
                media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
                '-ss', f'{s_sec:.3f}', '-t', f'{d_sec:.3f}', '-i', str(src),
                '-vf', ','.join(vf), '-an',
                '-c:v', 'libx264', '-preset', 'fast', '-crf', '18',
                '-pix_fmt', 'yuv420p', '-r', str(FPS),
                str(out_seg),
            ]
            media.run(cmd)
            if out_seg.is_file() and out_seg.stat().st_size > 0:
                seg_files.append(out_seg)
            pct = 42 + int(34 * (i + 1) / max(1, n_shots))
            _update_export(pid, 'running', pct, f'渲染画面片段 {i+1}/{n_shots}…')

        if not seg_files:
            raise RuntimeError('未能成功渲染任何画面片段')

        # 4. Concat shots cleanly
        _update_export(pid, 'running', 78, '拼接全片画面…')
        concat_list = work / 'concat.txt'
        concat_list.write_text('\n'.join(f"file '{p.as_posix()}'" for p in seg_files), encoding='utf-8')
        stitched = work / 'stitched.mp4'
        media.run([
            media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
            '-f', 'concat', '-safe', '0', '-i', str(concat_list),
            '-c', 'copy', str(stitched),
        ])

        # 5. Burn frame-exact subtitles + optional instant-cut first-frame cover (zero slide/jump animation)
        synced = [
            {'id': r.get('segment_id'), 'text': r['text'], 'start_ms': r['spoken_start_ms'], 'end_ms': r['spoken_end_ms']}
            for r in report
            if r.get('text') and r['spoken_end_ms'] > r['spoken_start_ms']
        ]
        cues = captions.build(synced) if synced else []
        sub_style = proj.get('subtitle_style') or DEFAULT_SUBTITLE_STYLE
        cover_img: Path | None = None
        try:
            cover_src = COVERS.render_for_canvas(pid, CANVAS_W, CANVAS_H)
            if cover_src and cover_src.is_file():
                cover_img = work / 'cover.jpg'
                cover_img.write_bytes(cover_src.read_bytes())
        except Exception:
            cover_img = None

        visual_mp4 = stitched
        if cues or cover_img:
            _update_export(pid, 'running', 84, '烧录首帧封面与极简口播字幕…' if cover_img else '烧录极简口播字幕…')
            ass_path = work / 'captions.ass'
            if cues:
                ass_text = captions.ass(cues, sub_style, CANVAS_W, CANVAS_H)
                # Slightly refine MarginV for T12Label lower-fifth visual balance
                ass_path.write_text(ass_text, encoding='utf-8')

            styled = work / 'styled.mp4'
            if cover_img:
                # Crisp 3-frame (0.10s) static first-frame cover for platform thumbnail, instant hard cut into video
                cframes = max(1, int(round(0.10 * FPS)))
                cov_chain = (
                    f"[1:v]scale={CANVAS_W}:{CANVAS_H}:force_original_aspect_ratio=increase,"
                    f"crop={CANVAS_W}:{CANVAS_H},setsar=1,format=yuv420p,"
                    f"loop=loop={cframes-1}:size=1:start=0,setpts=N/{FPS}/TB[cov];"
                )
                if cues:
                    fgraph = (
                        f"[0:v]{subtitle_filter('captions.ass')}[sub];"
                        f"{cov_chain}"
                        f"[sub][cov]overlay=x=0:y=0:eof_action=pass:shortest=0,format=yuv420p[vout]"
                    )
                else:
                    fgraph = (
                        f"{cov_chain}"
                        f"[0:v][cov]overlay=x=0:y=0:eof_action=pass:shortest=0,format=yuv420p[vout]"
                    )
                media.run([
                    media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
                    '-i', str(stitched), '-i', str(cover_img),
                    '-filter_complex', fgraph, '-map', '[vout]',
                    '-c:v', 'libx264', '-preset', 'medium', '-crf', '19',
                    '-pix_fmt', 'yuv420p', '-r', str(FPS), str(styled),
                ], cwd=work)
            else:
                media.run([
                    media.binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
                    '-i', str(stitched), '-vf', subtitle_filter('captions.ass'),
                    '-c:v', 'libx264', '-preset', 'medium', '-crf', '19',
                    '-pix_fmt', 'yuv420p', '-r', str(FPS), str(styled),
                ], cwd=work)
            visual_mp4 = styled

        # 6. Mix Qwen3-TTS voiceover + gently ducked BGM
        _update_export(pid, 'running', 92, '混音合成配音与轻柔 BGM…')
        bgm_path = _resolve_bgm_path(proj.get('bgm_file') or '')
        out_name = f'{pid}.mp4'
        final_out = EXPORTS / out_name
        tmp_out = EXPORTS / f'{pid}.tmp.mp4'
        actual_vid_ms = media.probe(visual_mp4).get('duration_ms') or total_ms
        final_ms = max(int(actual_vid_ms), total_ms)
        mix_cmd = _mix_outfit_audio(visual_mp4, narration_wav, bgm_path, final_ms) + [str(tmp_out)]
        media.run(mix_cmd)
        os.replace(tmp_out, final_out)
        fsize = final_out.stat().st_size
        _update_export(
            pid, 'done', 100, '成片导出完成',
            export_file=out_name, size=fsize, actual_ms=final_ms,
        )
    except Exception as exc:
        _update_export(pid, 'failed', 0, '导出失败', error=str(exc))
    finally:
        with _active_exports_lock:
            _active_exports.discard(pid)
        shutil.rmtree(work, ignore_errors=True)


def start_export(pid: str) -> dict:
    with _active_exports_lock:
        if pid in _active_exports:
            return get_project_dict(pid)
        _active_exports.add(pid)
    try:
        _update_export(pid, 'running', 2, '已加入导出队列…', error='')
        export_executor.submit(_run_export, pid)
    except Exception:
        with _active_exports_lock:
            _active_exports.discard(pid)
        raise
    return get_project_dict(pid)


def _read_json(handler) -> dict:
    size = int(handler.headers.get('Content-Length', '0') or 0)
    raw = handler.rfile.read(size) if size > 0 else b'{}'
    return json.loads(raw.decode('utf-8')) if raw.strip() else {}


def _parse_multipart(handler) -> tuple[dict[str, str], list[tuple[str, bytes]]]:
    ctype = handler.headers.get('Content-Type') or ''
    m = re.search(r'boundary=([^;\s]+)', ctype)
    if not m:
        raise ValueError('缺少 multipart boundary')
    boundary = m.group(1).strip('"').encode('utf-8')
    length = int(handler.headers.get('Content-Length', '0') or 0)
    if length <= 0 or length > 1024 * 1024 * 1024:
        raise ValueError('上传大小无效')
    body = handler.rfile.read(length)
    delim = b'--' + boundary
    fields: dict[str, str] = {}
    files: list[tuple[str, bytes]] = []
    for part in body.split(delim)[1:]:
        if part.startswith(b'--') or not part.strip():
            continue
        if part.startswith(b'\r\n'):
            part = part[2:]
        if part.endswith(b'\r\n'):
            part = part[:-2]
        sep = part.find(b'\r\n\r\n')
        if sep < 0:
            continue
        header_raw = part[:sep].decode('utf-8', errors='ignore')
        data = part[sep + 4:]
        nm = re.search(r'name="([^"]+)"', header_raw)
        fn = re.search(r'filename="([^"]*)"', header_raw)
        if not nm:
            continue
        if fn is not None:
            fname = Path(fn.group(1)).name
            if fname:
                files.append((fname, data))
        else:
            fields[nm.group(1)] = data.decode('utf-8', errors='ignore').strip()
    return fields, files


def _handle_upload(handler) -> dict:
    fields, files = _parse_multipart(handler)
    store = normalize_store(fields.get('store') or '')
    if not store:
        raise ValueError('请选择所属门店')
    category = str(fields.get('category') or 'model_tryon').strip()
    if category not in CATEGORY_TO_DIR:
        raise ValueError('无效的素材分类')
    shoot_date = str(fields.get('shoot_date') or '').strip()
    if category == 'model_tryon':
        if not shoot_date or _is_ignored_part(shoot_date):
            raise ValueError('上传「模特上身」素材请填写拍摄日期（如 12.16）')
        target_dir = ORIGINALS / store / CATEGORY_TO_DIR[category] / shoot_date
    else:
        target_dir = ORIGINALS / store / CATEGORY_TO_DIR[category]
    target_dir.mkdir(parents=True, exist_ok=True)
    saved = 0
    for fname, data in files:
        ext = Path(fname).suffix.lower()
        if ext not in EXT:
            continue
        safe = re.sub(r'[\\/:*?"<>|]+', '_', fname).strip() or f'{uid()[:8]}{ext}'
        dst = target_dir / safe
        if dst.exists():
            dst = target_dir / f'{dst.stem}_{uid()[:4]}{ext}'
        dst.write_bytes(data)
        saved += 1
    if saved == 0:
        raise ValueError('未检测到有效视频文件（支持 .mp4/.mov/.m4v/.mkv/.webm）')
    stats = scan()
    return {'saved': saved, 'scan': stats}


def handle(handler, method: str, llm=None) -> bool:
    url = urlsplit(handler.path)
    if url.path == '/outfit-library' and method == 'GET':
        handler.send_data(frontend_file('outfit_library.html').read_bytes(), mime='text/html; charset=utf-8')
        return True
    if url.path == '/model-outfits' and method == 'GET':
        handler.send_data(frontend_file('model_outfits.html').read_bytes(), mime='text/html; charset=utf-8')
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
            if action == 'scripts':
                handler.send_data({'items': list_writing_factory_scripts()})
                return True
            if action == 'bgm-tracks':
                handler.send_data({'items': list_bgm_tracks()})
                return True
            if action == 'subtitle-fonts':
                handler.send_data({'fonts': sub_style_mod.FONTS, 'default': DEFAULT_SUBTITLE_STYLE})
                return True
            if action.startswith('cover/'):
                aid = action.split('/', 1)[1]
                p = CACHE / f'{aid}.jpg'
                if not p.is_file():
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
                    rows = db.execute('SELECT * FROM projects ORDER BY updated_at DESC').fetchall()
                handler.send_data({'items': [_project_dict(r) for r in rows]})
                return True
            if action.startswith('projects/'):
                parts = action.split('/')
                pid = parts[1]
                if len(parts) == 2:
                    handler.send_data(get_project_dict(pid))
                    return True
                sub = parts[2]
                if len(parts) == 3 and sub in ('export-video', 'download'):
                    with closing(connect()) as db:
                        prow = db.execute('SELECT * FROM projects WHERE id=?', (pid,)).fetchone()
                    if not prow or not prow['export_file']:
                        raise LookupError('尚未生成可下载成片')
                    f = EXPORTS / prow['export_file']
                    if not f.is_file():
                        raise LookupError('导出文件不存在')
                    st_l = _safe_label(prow['store'] or '门店', 12)
                    dt_l = _safe_label(prow['shoot_date'] or '', 12)
                    stamp = _cn_stamp(prow['updated_at'] or prow['created_at'])
                    clean_name = '_'.join(x for x in ('模特穿搭', st_l, dt_l, stamp) if x) + '.mp4'
                    serve_file(handler, f, download=(sub == 'download'), filename=clean_name)
                    return True
                if len(parts) == 3 and sub == 'cover':
                    if query.get('meta') == '1':
                        handler.send_data(COVERS.meta_payload(pid))
                        return True
                    serve_file(handler, COVERS.render(pid))
                    return True
                if len(parts) == 3 and sub == 'jianying':
                    CACHE.mkdir(parents=True, exist_ok=True)
                    with tempfile.TemporaryDirectory(prefix='mo-jy-', dir=CACHE) as work:
                        archive, _ = export_jianying_package(pid, Path(work))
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
            if action == 'scan':
                handler.send_data(scan())
                return True
            if action == 'upload':
                handler.send_data(_handle_upload(handler))
                return True
            if action == 'delete-assets':
                body = _read_json(handler)
                ids = [str(x) for x in (body.get('ids') or []) if str(x).strip()]
                if not ids:
                    raise ValueError('请选择要删除的素材')
                deleted = 0
                with closing(connect()) as db:
                    for aid in ids:
                        row = db.execute('SELECT * FROM assets WHERE id=?', (aid,)).fetchone()
                        if not row:
                            continue
                        src = ORIGINALS / row['rel']
                        src.unlink(missing_ok=True)
                        (CACHE / f'{aid}.jpg').unlink(missing_ok=True)
                        (CACHE / f'{aid}-preview.mp4').unlink(missing_ok=True)
                        db.execute('DELETE FROM assets WHERE id=?', (aid,))
                        deleted += 1
                    db.commit()
                handler.send_data({'deleted': deleted})
                return True
            if action == 'projects':
                body = _read_json(handler)
                handler.send_data(create_project(body))
                return True
            if action.startswith('projects/'):
                parts = action.split('/')
                pid = parts[1]
                sub = parts[2] if len(parts) > 2 else ''
                if sub == 'update':
                    body = _read_json(handler)
                    proj = get_project_dict(pid)
                    fields = []
                    vals = []
                    if 'title' in body and str(body['title']).strip():
                        fields.append('title=?')
                        vals.append(str(body['title']).strip()[:60])
                    if 'script_text' in body:
                        stxt = str(body['script_text'] or '').strip()
                        if not stxt:
                            raise ValueError('口播文案不能为空')
                        fields.append('script_text=?')
                        vals.append(stxt)
                        fields.append('estimated_duration_ms=?')
                        vals.append(_estimate_script_ms(stxt))
                    if 'bgm_file' in body:
                        fields.append('bgm_file=?')
                        vals.append(str(body['bgm_file'] or '').strip())
                    if 'pace' in body and body['pace'] in PACE_PRESETS:
                        fields.append('pace=?')
                        vals.append(body['pace'])
                    if 'subtitle_style' in body and isinstance(body['subtitle_style'], dict):
                        cur_sub = dict(proj['subtitle_style'], **body['subtitle_style'])
                        fields.append('subtitle_style_json=?')
                        vals.append(dumps(sub_style_mod.validate(cur_sub)))
                    if 'shots' in body and isinstance(body['shots'], list):
                        fields.append('shots_json=?')
                        vals.append(dumps(body['shots']))
                    if fields:
                        fields.append('updated_at=?')
                        vals.append(now())
                        vals.append(pid)
                        with closing(connect()) as db:
                            db.execute(f"UPDATE projects SET {', '.join(fields)} WHERE id=?", vals)
                            db.commit()
                    handler.send_data(get_project_dict(pid))
                    return True
                if sub == 'reroll':
                    body = _read_json(handler)
                    proj = get_project_dict(pid)
                    pace = str(body.get('pace') or proj['pace'] or 't12_fast')
                    if pace not in PACE_PRESETS:
                        pace = 't12_fast'
                    target = proj['actual_duration_ms'] or proj['estimated_duration_ms'] or _estimate_script_ms(proj['script_text'])
                    shots, new_seed = plan_shots(proj['store'], proj['shoot_date'], target, pace=pace)
                    with closing(connect()) as db:
                        db.execute(
                            'UPDATE projects SET pace=?, seed=?, shots_json=?, updated_at=? WHERE id=?',
                            (pace, new_seed, dumps(shots), now(), pid),
                        )
                        db.commit()
                    handler.send_data(get_project_dict(pid))
                    return True
                if sub == 'replace-shot':
                    body = _read_json(handler)
                    proj = get_project_dict(pid)
                    idx = int(body.get('index', -1))
                    aid = str(body.get('asset_id') or '').strip()
                    shots = list(proj['shots'])
                    if not (0 <= idx < len(shots)):
                        raise ValueError('镜头索引无效')
                    with closing(connect()) as db:
                        arow = db.execute('SELECT * FROM assets WHERE id=?', (aid,)).fetchone()
                    if not arow:
                        raise LookupError('目标素材不存在')
                    asset = dict(arow)
                    want_ms = int(body.get('duration_ms') or shots[idx]['duration_ms'] or 1600)
                    rng = random.SystemRandom()
                    s0, s1, safe_e = _pick_clip_slice(asset, want_ms, {}, rng)
                    if 'start_ms' in body and body['start_ms'] is not None:
                        s0 = max(0, min(int(asset['duration_ms']) - 600, int(body['start_ms'])))
                        s1 = min(int(asset['duration_ms']), s0 + want_ms)
                        safe_e = int(asset['duration_ms'])
                    shots[idx] = _make_shot(asset, s0, s1, shots[idx].get('role_label') or CATEGORY_LABELS.get(asset['category'], '画面'), safe_end_ms=safe_e)
                    with closing(connect()) as db:
                        db.execute('UPDATE projects SET shots_json=?, updated_at=? WHERE id=?', (dumps(shots), now(), pid))
                        db.commit()
                    handler.send_data(get_project_dict(pid))
                    return True
                if sub == 'cover':
                    body = _read_json(handler)
                    cfg = COVERS.update_config(pid, body)
                    handler.send_data({'config': cfg, 'cover_url': f'{PREFIX}projects/{pid}/cover?t={uid()[:6]}'})
                    return True
                if sub == 'export':
                    handler.send_data(start_export(pid))
                    return True
                if sub == 'jianying-drafts':
                    body = _read_json(handler)
                    handler.send_data(JIANYING_JOBS.start(pid, body), 202)
                    return True
                if sub == 'delete':
                    with closing(connect()) as db:
                        prow = db.execute('SELECT export_file FROM projects WHERE id=?', (pid,)).fetchone()
                        if prow and prow['export_file']:
                            (EXPORTS / prow['export_file']).unlink(missing_ok=True)
                        db.execute('DELETE FROM projects WHERE id=?', (pid,))
                        db.commit()
                    handler.send_data({'deleted': pid})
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
        handler.send_data({'error': f'处理失败：{exc}'}, 500)
        return True
    return False
