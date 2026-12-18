"""Auto & customizable video covers for Stitchflow 博主讲解 (Blogger Explainer).

Reuses the exact editorial templates and rendering pipeline from video_cover.py
(magazine / douyin / collage, 9:16 & 3:4, HDR-to-SDR frame extraction, AI copy polish)
tailored to boutique blogger/founder outfit explanation videos (single or multi-clip).
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import threading
import uuid
from contextlib import closing
from pathlib import Path

from PIL import Image, ImageOps

from app.production.production_media import binary, run
from app.production.production_store import dumps, now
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
from app.video.video_export import _cn_stamp, _safe_label, hdr_to_sdr, source_transfer

COVER_AUTO_VERSION = 'v2-cv-still-hero'
HERO_TOP_RE = re.compile(r'毛衣|外套|大衣|马甲|羽绒|上衣|开衫|刺绣|毛领|羊绒|皮毛|针织|图案|拉毛|小立领|双排扣|第一套|第二套|第三套')
AVOID_COVER_CTX_RE = re.compile(r'后面|背面|背后|裤|裙|半腰头|微喇|阔腿|百褶')


def _score_asset_cover_candidates(
    asset_path: Path,
    kept_clips: list[dict],
    segs_for_asset: list[dict],
    is_first_asset: bool,
    fps_sample: float = 4.0,
) -> list[dict]:
    """Scan an asset at 4fps to rank completely still, sharp frames showing BOTH full blogger & full front garment."""
    intervals = [
        (int(c.get('source_start_ms') or 0), int(c.get('source_end_ms') or 0))
        for c in kept_clips
        if int(c.get('source_end_ms') or 0) > int(c.get('source_start_ms') or 0) + 300
    ]
    if not intervals or not asset_path.is_file():
        return []
    try:
        import tempfile
        import cv2
        import numpy as np
        from app.video import video_privacy as vp
    except Exception:
        return []

    tone = hdr_to_sdr(source_transfer(asset_path))
    vf = (tone if tone else '') + f'fps={fps_sample},scale=360:-2:flags=bicubic'
    with tempfile.TemporaryDirectory(prefix='blogger-cov-scan-') as tmp:
        out_pat = str(Path(tmp) / 'f_%05d.jpg')
        try:
            run(
                [
                    binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
                    '-i', str(asset_path), '-vf', vf, '-q:v', '4', out_pat,
                ],
                180,
            )
        except Exception:
            return []
        files = sorted(Path(tmp).glob('f_*.jpg'))
        if len(files) < 5:
            return []
        imgs = [cv2.imread(str(f)) for f in files]
        imgs = [im for im in imgs if im is not None and im.size > 0]
        if len(imgs) < 5:
            return []
        grays = [cv2.cvtColor(im, cv2.COLOR_BGR2GRAY) for im in imgs]
        ih, iw = imgs[0].shape[:2]

        wall_samples = [
            im[int(ih * 0.14):int(ih * 0.25), int(iw * 0.18):int(iw * 0.82)].reshape(-1, 3)
            for im in imgs[::max(1, len(imgs) // 12)]
        ]
        wall_med = np.median(np.concatenate(wall_samples, axis=0), axis=0).astype(np.float32)

        n_intro = max(1, min(len(imgs), int(3.5 * fps_sample)))
        intro_med = np.median(np.stack([im.astype(np.float32) for im in imgs[:n_intro]], axis=0), axis=0)

        try:
            det = cv2.FaceDetectorYN.create(str(vp.detector_model()), '', (iw, ih), 0.50, 0.3, 5000)
        except Exception:
            return []

        def _in_kept(ms: int) -> bool:
            for a, b in intervals:
                if a + 100 <= ms <= b - 100:
                    return True
            return False

        def _text_at(ms: int) -> str:
            parts = []
            for s in segs_for_asset:
                if int(s.get('start_ms') or 0) - 1500 <= ms <= int(s.get('end_ms') or 0) + 1500:
                    parts.append(str(s.get('display_text') or s.get('text') or ''))
            return ' '.join(parts)

        min_ms = 0
        if is_first_asset:
            min_ms = 6000
            for s in segs_for_asset:
                if s.get('keep') and HERO_TOP_RE.search(str(s.get('display_text') or s.get('text') or '')):
                    min_ms = max(4000, int(s.get('start_ms') or 0) + 1500)
                    break

        raw_cands = []
        all_eye_raw = []
        for idx in range(1, len(imgs) - 1):
            at_ms = int(round((idx + 0.5) * 1000.0 / fps_sample))
            if at_ms < min_ms or not _in_kept(at_ms):
                continue
            im = imgs[idx]
            g = grays[idx]

            d_prev = cv2.absdiff(g, grays[idx - 1]).astype(np.float32)
            d_next = cv2.absdiff(g, grays[idx + 1]).astype(np.float32)
            d_both = 0.5 * (d_prev + d_next)
            d_peak = np.maximum(d_prev, d_next)
            roi_b = d_both[int(ih * 0.30):int(ih * 0.95), :]
            roi_p = d_peak[int(ih * 0.30):int(ih * 0.95), :]
            mot_mean = float(roi_b.mean())
            mot_p95 = float(np.percentile(roi_p, 95))
            if mot_p95 > 44.0 or mot_mean > 8.5:
                continue

            _, faces = det.detect(im)
            if faces is None or len(faces) != 1:
                continue
            f = faces[0]
            fx, fy, fw, fh = float(f[0]) / iw, float(f[1]) / ih, float(f[2]) / iw, float(f[3]) / ih
            conf = float(f[-1])
            if conf < 0.85:
                continue
            if fx < 0.055 or (fx + fw) > 0.945 or fy < 0.24 or (fy + fh) > 0.65:
                continue
            if fw < 0.11 or fw > 0.34:
                continue

            face_cx = fx + 0.5 * fw
            if 0.415 < face_cx < 0.585:
                continue

            re_x, re_y = float(f[4]), float(f[5])
            le_x, le_y = float(f[6]), float(f[7])
            no_x, no_y = float(f[8]), float(f[9])
            rm_x, rm_y = float(f[10]), float(f[11])
            lm_x, lm_y = float(f[12]), float(f[13])
            eye_dist = max(4.0, abs(le_x - re_x))
            eye_y = 0.5 * (re_y + le_y)
            mouth_y = 0.5 * (rm_y + lm_y)

            yaw = abs(no_x - 0.5 * (re_x + le_x)) / eye_dist
            roll = abs(le_y - re_y) / eye_dist
            v_span = max(4.0, mouth_y - eye_y)
            pitch_ratio = (no_y - eye_y) / v_span
            if yaw > 0.28 or roll > 0.22 or pitch_ratio < 0.41 or pitch_ratio > 0.66:
                continue

            ew = max(3, int(eye_dist * 0.20))
            eh = max(2, int(eye_dist * 0.13))
            eye_vals = []
            for ex, ey in ((re_x, re_y), (le_x, le_y)):
                x0, x1 = max(0, int(ex - ew)), min(iw, int(ex + ew + 1))
                y0, y1 = max(0, int(ey - eh)), min(ih, int(ey + eh + 1))
                ec = g[y0:y1, x0:x1]
                if ec.size >= 12:
                    eye_vals.append(float(np.percentile(ec, 90)) - float(np.percentile(ec, 10)))
            eye_raw = float(min(eye_vals)) if len(eye_vals) == 2 else 0.0
            all_eye_raw.append(eye_raw)

            mw = max(4, int(abs(lm_x - rm_x) * 0.42))
            mh = max(3, int(eye_dist * 0.18))
            mc = g[
                max(0, int(mouth_y - mh)):min(ih, int(mouth_y + mh)),
                max(0, int(0.5 * (rm_x + lm_x) - mw)):min(iw, int(0.5 * (rm_x + lm_x) + mw)),
            ]
            mouth_dark = float((mc < 65).mean()) if mc.size >= 12 else 0.2

            face_crop = g[max(0, int(f[1])):min(ih, int(f[1] + f[3])), max(0, int(f[0])):min(iw, int(f[0] + f[2]))]
            face_sharp = float(cv2.Laplacian(face_crop, cv2.CV_64F).var()) if face_crop.size else 0.0
            f_d = d_both[max(0, int(f[1])):min(ih, int(f[1] + f[3])), max(0, int(f[0])):min(iw, int(f[0] + f[2]))]
            face_mot = float(f_d.mean()) if f_d.size else 10.0

            if face_cx < 0.50:
                gx0, gx1 = int(iw * max(0.35, fx + fw + 0.02)), int(iw * 0.95)
            else:
                gx0, gx1 = int(iw * 0.05), int(iw * min(0.65, fx - 0.02))
            if gx1 - gx0 < int(iw * 0.28):
                continue

            gy0, gy1 = int(ih * 0.44), int(ih * 0.88)
            g_bgr = im[gy0:gy1, gx0:gx1].astype(np.float32)
            g_gray = g[gy0:gy1, gx0:gx1]
            cdiff_wall = np.linalg.norm(g_bgr - wall_med.reshape(1, 1, 3), axis=2)
            cdiff_intro = np.linalg.norm(g_bgr - intro_med[gy0:gy1, gx0:gx1], axis=2)
            fg_wall = (cdiff_wall > 20.0).astype(np.float32)
            fg_lift = (cdiff_intro > 22.0).astype(np.float32)
            fg_any = np.maximum(fg_wall, fg_lift)
            mid_split = int(fg_any.shape[0] * 0.45)
            upper_cov = float(fg_any[:mid_split].mean())
            lower_cov = float(fg_any[mid_split:].mean())
            lift_cov = float(fg_lift.mean())
            if upper_cov < 0.28 or lower_cov < 0.42:
                continue

            g_db = d_both[gy0:gy1, gx0:gx1]
            g_dp = d_peak[gy0:gy1, gx0:gx1]
            gm_mean = float(g_db.mean())
            gm_p92 = float(np.percentile(g_dp, 92))
            if gm_p92 > 36.0 or gm_mean > 7.5:
                continue
            garm_sharp = float(cv2.Laplacian(g_gray, cv2.CV_64F).var())
            garm_luma = float(g_gray.mean())

            ctx = _text_at(at_ms)
            has_hero_top = bool(HERO_TOP_RE.search(ctx))
            avoid_ctx = bool(AVOID_COVER_CTX_RE.search(ctx))

            raw_cands.append(
                dict(
                    at_ms=at_ms, mot_mean=mot_mean, mot_p95=mot_p95,
                    gm_mean=gm_mean, gm_p92=gm_p92, face_mot=face_mot,
                    conf=conf, yaw=yaw, eye_raw=eye_raw, mouth_dark=mouth_dark,
                    face_sharp=face_sharp, garm_sharp=garm_sharp, garm_luma=garm_luma,
                    upper_cov=upper_cov, lower_cov=lower_cov, lift_cov=lift_cov,
                    fcx=face_cx, fx=fx, fw=fw, has_hero_top=has_hero_top, avoid_ctx=avoid_ctx,
                )
            )

        if not raw_cands:
            return []

        eye_ref = max(35.0, float(np.percentile(all_eye_raw, 85)))
        scored = []
        for c in raw_cands:
            eye_norm = min(1.12, c['eye_raw'] / eye_ref)
            if eye_norm < 0.78:
                continue
            still_score = (
                max(0.0, 1.0 - c['gm_p92'] / 34.0) * 0.38
                + max(0.0, 1.0 - c['mot_p95'] / 42.0) * 0.28
                + max(0.0, 1.0 - c['gm_mean'] / 7.5) * 0.22
                + max(0.0, 1.0 - c['face_mot'] / 8.0) * 0.12
            )
            mouth_score = max(0.0, 1.0 - max(0.0, c['mouth_dark'] - 0.15) / 0.35)
            edge_margin = min(c['fx'], 1.0 - (c['fx'] + c['fw']))
            margin_score = min(1.0, max(0.0, (edge_margin - 0.05) / 0.09))
            face_score = (
                min(1.0, c['conf']) * 0.22
                + max(0.0, 1.0 - c['yaw'] / 0.28) * 0.22
                + min(1.0, eye_norm) * 0.28
                + mouth_score * 0.14
                + margin_score * 0.08
                + min(1.0, c['face_sharp'] / 180.0) * 0.06
            )
            balance = 1.0 - min(1.0, abs(abs(c['fcx'] - 0.50) - 0.24) / 0.18)
            luma_factor = 1.0 if c['garm_luma'] >= 72.0 else (0.72 + 0.28 * c['garm_luma'] / 72.0)
            tex_factor = 1.0 if c['garm_sharp'] >= 65.0 else (0.78 + 0.22 * c['garm_sharp'] / 65.0)
            garm_score = (
                min(1.0, c['upper_cov'] / 0.70) * 0.30
                + min(1.0, c['lower_cov'] / 0.85) * 0.25
                + min(1.0, c['lift_cov'] / 0.60) * 0.22
                + balance * 0.13
                + min(1.0, c['garm_sharp'] / 180.0) * 0.10
            ) * luma_factor * tex_factor

            mult = 1.0
            if is_first_asset:
                mult *= 1.06
            if c['avoid_ctx']:
                mult *= 0.80
            elif c['has_hero_top']:
                mult *= 1.12
            total = (still_score * 0.42 + face_score * 0.32 + garm_score * 0.26) * mult
            scored.append(dict(at_ms=c['at_ms'], score=round(total, 4)))
        scored.sort(key=lambda x: x['score'], reverse=True)
        return scored[:6]


def _detect_outfit_count(project: dict) -> int:
    stats = project.get('stats') or {}
    chapters = stats.get('chapters') or []
    if chapters:
        return len(chapters)
    asset_ids = project.get('asset_ids') or []
    if len(asset_ids) >= 2:
        return len(asset_ids)
    kept_text = ' '.join(
        str(s.get('display_text') or s.get('text') or '')
        for s in (project.get('segments') or [])
        if s.get('keep')
    )
    found = set()
    for idx, token in ((1, '第一套'), (2, '第二套'), (3, '第三套'), (4, '第四套')):
        if token in kept_text:
            found.add(idx)
    if '三套' in kept_text:
        return max(len(found), 3)
    if '两套' in kept_text:
        return max(len(found), 2)
    return len(found)


def _pick_cover_clips(project: dict) -> list[tuple[int, dict]]:
    """Pick clean mid-explanation clips (preferring distinct outfits/assets) for cover background."""
    clips = list(enumerate((project.get('stats') or {}).get('clips') or []))
    if not clips:
        return []
    # Prefer clips >= 1.6s so the blogger is mid-sentence presenting an outfit rather than in a micro transition
    substantial = [(i, c) for i, c in clips if int(c.get('duration_ms') or 0) >= 1600]
    pool = substantial or clips

    picked: list[tuple[int, dict]] = []
    seen_assets = set()
    # Skip clip 0 if there is a clip 1+ in the same first asset (clip 1+ usually shows the garment held up clearly)
    ordered = sorted(
        pool,
        key=lambda pair: (0 if pair[0] >= 1 else 1, -int(pair[1].get('duration_ms') or 0)),
    )
    for i, c in ordered:
        aid = c.get('asset_id') or project.get('asset_id') or ''
        if aid and aid in seen_assets:
            continue
        if aid:
            seen_assets.add(aid)
        picked.append((i, c))
        if len(picked) >= 2:
            break

    if not picked:
        picked.append(clips[0])
    if len(picked) == 1 and len(clips) > 1:
        first_idx = picked[0][0]
        # Pick a clip from later in the timeline (e.g. second outfit) for collage template
        mid_target = clips[min(len(clips) - 1, max(1, len(clips) // 2))]
        if mid_target[0] != first_idx:
            picked.append(mid_target)
        else:
            for pair in clips:
                if pair[0] != first_idx:
                    picked.append(pair)
                    break
    return picked


def _brand_store(raw: str) -> str:
    s = str(raw or '').strip()
    if not s:
        return ''
    return s if s.lower().startswith('rare') else f'RaRe {s}'


def _default_badge(project: dict) -> str:
    store = _brand_store(project.get('store') or '')
    outfit_n = _detect_outfit_count(project)
    if store and outfit_n >= 2:
        return f'{store} · {outfit_n}套实穿讲解'
    if store:
        return f'{store} · 主理人穿搭讲解'
    if outfit_n >= 2:
        return f'{outfit_n}套买手店穿搭讲解'
    return '主理人实穿搭配讲解'


def _curated_copy_presets(project: dict) -> list[dict]:
    store = str(project.get('store') or '').strip() or '实体店'
    outfit_n = _detect_outfit_count(project)
    badge = _default_badge(project)
    n_txt = f'{outfit_n}套' if outfit_n >= 2 else '精选'
    return [
        dict(
            style='松弛杂志风',
            title=f'主理人{n_txt}实穿拆解',
            title2='高级耐看的日常衣橱',
            subtitle=f'{store}真实上身讲解 · 面料版型细节全公开',
            badge=badge,
        ),
        dict(
            style='高智通勤风',
            title=f'老顾客带走的{n_txt}穿搭',
            title2='松弛显贵不费力时髦',
            subtitle='兼顾保暖与比例修饰 · 通勤日常直接照穿',
            badge=badge,
        ),
        dict(
            style='质感买手风',
            title=f'{store}今日搭配实录',
            title2=f'{n_txt}冬日质感叠穿思路',
            subtitle='精选羊毛羊绒单品 · 每一套都经得起细看',
            badge=badge,
        ),
    ]


def default_config(project: dict) -> dict:
    presets = _curated_copy_presets(project)
    first = presets[0]
    picked = _pick_cover_clips(project)
    shot_index = picked[0][0] if picked else 0
    offset_ms = 0
    if picked:
        c = picked[0][1]
        span = max(0, int(c.get('source_end_ms') or 0) - int(c.get('source_start_ms') or 0))
        offset_ms = int(span * 0.48)
    return dict(
        template='magazine',
        ratio='9:16',
        title=first['title'],
        title2=first['title2'],
        subtitle=first['subtitle'],
        badge=first['badge'],
        source_mode='auto',
        shot_index=shot_index,
        offset_ms=offset_ms,
    )


class BloggerCovers:
    """Cover config, upload, AI copy polish, and canvas rendering for 博主讲解 projects."""

    def __init__(self, connect_fn, get_project_fn, originals_dir: Path, root_dir: Path):
        self._connect = connect_fn
        self._get_project = get_project_fn
        self.originals = originals_dir
        self.root = root_dir / 'covers'
        self.cache_dir = self.root / 'cache'
        self.upload_dir = self.root / 'uploads'
        self.frame_dir = self.root / 'frames'
        self.auto_dir = self.root / 'auto_picks'
        for d in (self.cache_dir, self.upload_dir, self.frame_dir, self.auto_dir):
            d.mkdir(parents=True, exist_ok=True)
        self._lock_guard = threading.Lock()
        self._key_locks: dict[str, threading.Lock] = {}
        self._table_ready = False

    def _ensure_table(self, db):
        if not self._table_ready:
            db.execute(
                """CREATE TABLE IF NOT EXISTS project_covers (
                    project_id TEXT PRIMARY KEY,
                    config TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )"""
            )
            self._table_ready = True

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
        if not re.fullmatch(r'[0-9a-fA-F_-]{8,40}', str(pid or '')):
            raise LookupError('精剪工程不存在')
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
                        run(
                            [
                                binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
                                '-ss', f'{at_ms / 1000:.3f}', '-i', str(asset_path),
                                '-frames:v', '1', '-vf', vf, '-q:v', '2', str(tmp),
                            ],
                            60,
                        )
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
        with closing(self._connect()) as db:
            self._ensure_table(db)
            row = db.execute('SELECT config FROM project_covers WHERE project_id=?', (pid,)).fetchone()
        return json.loads(row['config']) if row else None

    def delete_for_project(self, pid: str) -> None:
        with closing(self._connect()) as db:
            self._ensure_table(db)
            db.execute('DELETE FROM project_covers WHERE project_id=?', (pid,))
            db.commit()
        try:
            self._upload_path(pid).unlink(missing_ok=True)
        except Exception:
            pass

    def get_config(self, pid: str) -> dict:
        project = self._get_project(pid)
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
        if cfg['source_mode'] == 'auto':
            picks = self._pick_best_auto_frames(project, want_count=1)
            if picks:
                best_ci, best_c, best_at = picks[0]
                cfg['shot_index'] = best_ci
                cfg['offset_ms'] = max(0, best_at - int(best_c.get('source_start_ms') or 0))

        clips = (project.get('stats') or {}).get('clips') or []
        shots_meta = []
        for idx, c in enumerate(clips):
            ss = int(c.get('source_start_ms') or 0)
            se = int(c.get('source_end_ms') or 0)
            cues = c.get('cues') or []
            preview_txt = (cues[0].get('text') if cues else '') or ''
            chap = str(c.get('chapter_badge') or '').strip()
            label = f'片段 {idx + 1}'
            if chap:
                label += f' · {chap[:16]}'
            elif preview_txt:
                label += f' · {preview_txt[:14]}'
            shots_meta.append(
                dict(
                    index=idx,
                    label=label,
                    outfit=chap,
                    phase='talking',
                    asset_name=c.get('asset_name') or '',
                    source_start_ms=ss,
                    source_end_ms=se,
                    span_ms=max(0, se - ss),
                )
            )
        return dict(
            project_id=pid,
            project_name=project.get('name') or '博主讲解',
            config=cfg,
            defaults=defaults,
            presets=_curated_copy_presets(project),
            has_upload=self._valid_file(self._upload_path(pid)),
            shots=shots_meta,
            templates=TEMPLATES,
            ratios=[dict(id='9:16', name='9:16 抖音竖屏'), dict(id='3:4', name='3:4 小红书')],
            cover_url=f'/api/blogger/projects/{pid}/cover',
            download_url=f'/api/blogger/projects/{pid}/cover?download=1',
        )

    def suggest_copy(self, pid: str, llm=None) -> dict:
        """Generate 3 editorial cover copy options tailored to the blogger's actual spoken outfits."""
        project = self._get_project(pid)
        badge = _default_badge(project)
        fallback = _curated_copy_presets(project)
        store_name = str(project.get('store') or '').strip()
        outfit_n = _detect_outfit_count(project)
        chapters = [
            str(c.get('badge') or '')
            for c in ((project.get('stats') or {}).get('chapters') or [])
            if c.get('badge')
        ]
        kept_lines = [
            str(s.get('display_text') or s.get('text') or '').strip()
            for s in (project.get('segments') or [])
            if s.get('keep')
        ]
        sample_speech = ' '.join(kept_lines)[:650]

        try:
            if llm is None:
                from app.paths import PROJECT_ROOT
                from app.shared.llm_settings import LLMSettings
                llm = LLMSettings(PROJECT_ROOT / 'data/collections.db')
            prompt = (
                '你是一位高端女装买手店的小红书/抖音视觉总监，擅长给【主理人/博主真人口播穿搭讲解】视频写高级感、松弛感、有真实穿搭干货的封面标题。\n'
                '请根据下方门店信息、套装章节与博主真实口播内容，**创作 3 组不同风格的封面文案**。\n'
                '严格要求：\n'
                '1. 紧扣本条视频里真实讲到的职业/人群（如教师、老顾客）、风格（如老钱风、休闲通勤）与核心单品（如小湖羊外套、羊绒大衣、紫毛衣等），切忌空洞套话。\n'
                '2. 避免土味促销词（禁用“惊呆了”“必买”“爆款”“绝绝子”），用杂志编辑或头部女装主理人的克制高级语感。\n'
                '3. 每组包含 5 个字段：\n'
                '   - style：风格标签（4-5字，如“松弛杂志风”“高智通勤风”“主理人实穿”）\n'
                '   - title：主标题（6-10字，完整有记忆点）\n'
                '   - title2：高亮副标（6-10字，自然承接主标题点出单品或痛点）\n'
                '   - subtitle：底部氛围短句（10-16字，可用“ · ”分隔两个短语）\n'
                f'   - badge：门店角标（默认建议“{badge}”，保持简洁不超过12字）\n'
                '4. 只输出合法 JSON 数组，不要输出任何额外解释。\n\n'
                f'【门店】{store_name or "实体女装店"}（共 {outfit_n or 1} 套搭配）\n'
                f'【识别到的套装章节】{" / ".join(chapters) if chapters else "多套实穿女装搭配讲解"}\n'
                f'【博主精剪后口播文稿】\n{sample_speech}'
            )
            raw = llm.chat([{'role': 'user', 'content': prompt}], token_limit=700, stream=False)
            m = re.search(r'\[[\s\S]*\]', str(raw or ''))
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

    def auto_seed_copy(self, pid: str, llm=None) -> None:
        """Populate tailored LLM cover copy automatically when a project is first created."""
        if self._saved_config(pid) is not None:
            return
        res = self.suggest_copy(pid, llm=llm)
        items = res.get('items') or []
        if items and res.get('source') == 'llm':
            best = items[0]
            try:
                self.save_config(
                    pid,
                    dict(
                        title=best['title'],
                        title2=best['title2'],
                        subtitle=best['subtitle'],
                        badge=best['badge'],
                    ),
                )
            except Exception:
                pass

    def save_config(self, pid: str, body: dict) -> dict:
        project = self._get_project(pid)
        if body.get('reset'):
            with closing(self._connect()) as db:
                self._ensure_table(db)
                db.execute('DELETE FROM project_covers WHERE project_id=?', (pid,))
                db.commit()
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
        if source_mode == 'upload' and not self._upload_path(pid).is_file():
            raise ValueError('请先上传自定义封面底图')

        clips = (project.get('stats') or {}).get('clips') or []
        shot_index = int(body.get('shot_index', current.get('shot_index', 0)) or 0)
        shot_index = max(0, min(len(clips) - 1, shot_index)) if clips else 0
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
        with closing(self._connect()) as db:
            self._ensure_table(db)
            db.execute(
                """INSERT INTO project_covers(project_id, config, updated_at) VALUES(?,?,?)
                   ON CONFLICT(project_id) DO UPDATE SET config=excluded.config, updated_at=excluded.updated_at""",
                (pid, dumps(cfg), now()),
            )
            db.commit()
        return self.get_config(pid)

    def save_upload(self, pid: str, raw: bytes) -> dict:
        self._get_project(pid)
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

    def _clip_asset_info(self, project: dict, clip: dict) -> tuple[Path, str] | None:
        aid = clip.get('asset_id') or project.get('asset_id')
        if not aid:
            return None
        with closing(self._connect()) as db:
            row = db.execute('SELECT id, rel, hash FROM assets WHERE id=?', (aid,)).fetchone()
        if not row:
            return None
        path = self.originals / row['rel']
        if not path.is_file():
            return None
        return path, (row['hash'] or aid)

    def _clip_mirror_fix(self, project: dict, clip: dict) -> bool:
        aid = clip.get('asset_id') or project.get('asset_id')
        if not aid:
            return True
        with closing(self._connect()) as db:
            cols = {r[1] for r in db.execute('PRAGMA table_info(assets)').fetchall()}
            if 'mirror_fix' not in cols:
                return True
            row = db.execute('SELECT mirror_fix FROM assets WHERE id=?', (aid,)).fetchone()
        return bool(row['mirror_fix']) if row else True

    def _pick_best_auto_frames(self, project: dict, want_count: int = 1) -> list[tuple[int, dict, int]]:
        """Select optimal still, crisp, full-person + full-garment frames (cached on disk)."""
        clips_all = (project.get('stats') or {}).get('clips') or []
        if not clips_all:
            return []
        aids = project.get('asset_ids') or ([project['asset_id']] if project.get('asset_id') else [])
        if not aids:
            return []

        sig_payload = [
            COVER_AUTO_VERSION,
            aids,
            [(c.get('asset_id') or aids[0], int(c.get('source_start_ms') or 0), int(c.get('source_end_ms') or 0)) for c in clips_all],
        ]
        ckey = hashlib.sha256(json.dumps(sig_payload, ensure_ascii=False).encode('utf-8')).hexdigest()[:24]
        cfile = self.auto_dir / f'{ckey}.json'
        cached_picks = None
        if self._valid_file(cfile):
            try:
                cached_picks = json.loads(cfile.read_text(encoding='utf-8'))
            except Exception:
                cached_picks = None

        if cached_picks is None:
            with self._key_lock(f'autopick:{ckey}'):
                if self._valid_file(cfile):
                    try:
                        cached_picks = json.loads(cfile.read_text(encoding='utf-8'))
                    except Exception:
                        cached_picks = None
                if cached_picks is None:
                    segs_all = project.get('segments') or []
                    all_cands: list[dict] = []
                    for a_idx, aid in enumerate(aids):
                        a_clips = [(i, c) for i, c in enumerate(clips_all) if (c.get('asset_id') or aids[0]) == aid]
                        if not a_clips:
                            continue
                        info = self._clip_asset_info(project, a_clips[0][1])
                        if not info:
                            continue
                        src_path, _ = info
                        a_segs = [s for s in segs_all if (s.get('asset_id') or aids[0]) == aid]
                        scored = _score_asset_cover_candidates(
                            src_path,
                            [c for _, c in a_clips],
                            a_segs,
                            is_first_asset=(a_idx == 0),
                            fps_sample=4.0,
                        )
                        for item in scored:
                            at_ms = int(item['at_ms'])
                            matched_idx = a_clips[0][0]
                            for ci, c in a_clips:
                                if int(c.get('source_start_ms') or 0) <= at_ms <= int(c.get('source_end_ms') or 0):
                                    matched_idx = ci
                                    break
                            all_cands.append(dict(clip_index=matched_idx, asset_id=aid, at_ms=at_ms, score=float(item['score'])))
                    all_cands.sort(key=lambda x: x['score'], reverse=True)
                    chosen_list: list[dict] = []
                    for cand in all_cands:
                        if not chosen_list:
                            chosen_list.append(cand)
                        elif len(chosen_list) < 2:
                            first = chosen_list[0]
                            if cand['asset_id'] != first['asset_id'] or abs(cand['at_ms'] - first['at_ms']) >= 12000:
                                chosen_list.append(cand)
                        if len(chosen_list) >= 2:
                            break
                    cached_picks = chosen_list
                    try:
                        tmp_json = cfile.with_suffix('.tmp.json')
                        tmp_json.write_text(json.dumps(cached_picks, ensure_ascii=False), encoding='utf-8')
                        tmp_json.replace(cfile)
                    except Exception:
                        pass

        result: list[tuple[int, dict, int]] = []
        for item in (cached_picks or []):
            ci = int(item.get('clip_index') or 0)
            if 0 <= ci < len(clips_all):
                result.append((ci, clips_all[ci], int(item.get('at_ms') or 0)))
            if len(result) >= want_count:
                break

        if len(result) < want_count:
            for ci, c in _pick_cover_clips(project):
                if any(r[0] == ci for r in result):
                    continue
                ss = int(c.get('source_start_ms') or 0)
                se = int(c.get('source_end_ms') or ss)
                result.append((ci, c, ss + int(max(0, se - ss) * 0.48)))
                if len(result) >= want_count:
                    break
        return result

    def _resolve_sources(self, project: dict, cfg: dict) -> tuple[list[tuple], list[Image.Image]]:
        pid = project['id']
        if cfg['source_mode'] == 'upload':
            up = self._upload_path(pid)
            if self._valid_file(up):
                st = up.stat()
                with Image.open(up) as im:
                    return [('upload', f'{st.st_size}:{st.st_mtime_ns}', 0)], [im.copy()]

        clips_all = (project.get('stats') or {}).get('clips') or []
        chosen_frames: list[tuple[dict, int]] = []

        if cfg['source_mode'] == 'shot' and 0 <= cfg['shot_index'] < len(clips_all):
            c = clips_all[cfg['shot_index']]
            ss = int(c.get('source_start_ms') or 0)
            se = int(c.get('source_end_ms') or ss)
            at = min(max(ss, ss + int(cfg.get('offset_ms') or 0)), max(ss, se - 40))
            chosen_frames.append((c, at))

        want_n = 2 if cfg['template'] == 'collage' else 1
        if not chosen_frames:
            for _, c, at in self._pick_best_auto_frames(project, want_count=want_n):
                chosen_frames.append((c, at))

        if cfg['template'] == 'collage' and len(chosen_frames) == 1 and len(clips_all) > 1:
            first_aid = chosen_frames[0][0].get('asset_id')
            first_ss = chosen_frames[0][0].get('source_start_ms')
            for _, c, at in self._pick_best_auto_frames(project, want_count=2):
                if c.get('asset_id') != first_aid or c.get('source_start_ms') != first_ss:
                    chosen_frames.append((c, at))
                    break

        ident, imgs = [], []
        for c, at in chosen_frames[:2]:
            try:
                info = self._clip_asset_info(project, c)
                if not info:
                    continue
                path, fp = info
                mfix = self._clip_mirror_fix(project, c)
                ident.append(('frame', fp, at, int(mfix)))
                im = self._extract_frame(path, fp, at)
                if mfix:
                    im = im.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
                imgs.append(im)
            except Exception:
                pass
        return ident, imgs

    def _cache_sources_key(self, project: dict, cfg: dict) -> list:
        pid = project['id']
        clips_all = (project.get('stats') or {}).get('clips') or []
        key_sources = []
        if cfg['source_mode'] == 'upload' and self._valid_file(self._upload_path(pid)):
            st = self._upload_path(pid).stat()
            key_sources.append(('upload', st.st_size, st.st_mtime_ns))
        elif cfg['source_mode'] == 'shot' and 0 <= cfg['shot_index'] < len(clips_all):
            c = clips_all[cfg['shot_index']]
            key_sources.append(('shot', c.get('asset_id'), c.get('source_start_ms'), c.get('source_end_ms'), cfg.get('offset_ms'), int(self._clip_mirror_fix(project, c))))
        if not key_sources:
            want_n = 2 if cfg['template'] == 'collage' else 1
            for _, c, at in self._pick_best_auto_frames(project, want_count=want_n):
                key_sources.append(('auto-cv', COVER_AUTO_VERSION, c.get('asset_id'), at, int(self._clip_mirror_fix(project, c))))
        return key_sources

    def _render_to_file(self, project: dict, cfg: dict, w: int, h: int, out_path: Path, quality: int = 92) -> None:
        _, imgs = self._resolve_sources(project, cfg)
        if cfg['template'] == 'collage':
            img1 = imgs[0] if imgs else _placeholder_bg(w, h)
            img2 = imgs[1] if len(imgs) > 1 else None
            rendered = _render_collage(img1, img2, cfg, w, h)
        else:
            bg = _crop_cover(imgs[0], w, h) if imgs else _placeholder_bg(w, h)
            rendered = _render_douyin(bg, cfg) if cfg['template'] == 'douyin' else _render_magazine(bg, cfg)
        self._save_jpeg_atomic(rendered, out_path, quality=quality, optimize=True)

    def render(self, pid: str, *, thumb: bool = False) -> tuple[Path, str]:
        project = self._get_project(pid)
        cfg = self.get_config(pid)['config']
        w, h = RATIOS[cfg['ratio']]
        key_sources = self._cache_sources_key(project, cfg)
        digest = hashlib.sha256(
            json.dumps([RENDER_VERSION, 'blogger', cfg, key_sources], ensure_ascii=False).encode('utf-8')
        ).hexdigest()[:32]
        full_path = self.cache_dir / f'{digest}.jpg'
        thumb_path = self.cache_dir / f'{digest}-thumb.jpg'

        if not self._valid_file(full_path):
            with self._key_lock(f'cover:{digest}'):
                if not self._valid_file(full_path):
                    self._render_to_file(project, cfg, w, h, full_path, quality=92)

        if thumb:
            if not self._valid_file(thumb_path):
                with self._key_lock(f'cover-thumb:{digest}'):
                    if not self._valid_file(thumb_path):
                        with Image.open(full_path) as im:
                            tw = 240
                            th = max(1, round(im.height * tw / max(1, im.width)))
                            sm = im.resize((tw, th), Image.Resampling.LANCZOS)
                            self._save_jpeg_atomic(sm, thumb_path, quality=84, optimize=True)
            target = thumb_path
        else:
            target = full_path

        label = _safe_label(project.get('store') or '博主讲解', 16)
        stamp = _cn_stamp(project.get('updated_at') or project.get('created_at'))
        dl_name = f'封面_博主讲解_{label}_{cfg["ratio"].replace(":", "x")}_{stamp}.jpg'
        return target, dl_name

    def render_for_canvas(self, pid: str, width: int, height: int, thumb: bool = False) -> Path:
        """Render the project's cover natively at the exact export video canvas (width x height)."""
        project = self._get_project(pid)
        cfg = dict(self.get_config(pid)['config'])
        w, h = int(width), int(height)
        key_sources = self._cache_sources_key(project, cfg)
        digest = hashlib.sha256(
            json.dumps([RENDER_VERSION, 'blogger-canvas', w, h, cfg, key_sources], ensure_ascii=False).encode('utf-8')
        ).hexdigest()[:32]
        out_path = self.cache_dir / f'{digest}-{w}x{h}.jpg'
        if not self._valid_file(out_path):
            with self._key_lock(f'canvas:{digest}:{w}x{h}'):
                if not self._valid_file(out_path):
                    self._render_to_file(project, cfg, w, h, out_path, quality=94)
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
