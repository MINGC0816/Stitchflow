"""Auto & customizable video covers for Stitchflow 素材整合 (POV Material Integration).

Reuses the exact editorial templates and rendering pipeline from video_cover.py
(magazine / douyin / collage, 9:16 & 3:4, HDR-to-SDR frame extraction, AI copy polish)
tailored to first-person store picking/folding/packing plans.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import threading
import uuid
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


def _pick_cover_shots(plan: dict) -> list[tuple[int, dict]]:
    """Prefer clear pick/fold shots from distinct outfits for the cover background."""
    shots = list(enumerate(plan.get('shots') or []))
    if not shots:
        return []
    preferred = [(i, s) for i, s in shots if s.get('stage') in ('pick', 'fold')]
    if not preferred:
        preferred = shots
    picked: list[tuple[int, dict]] = []
    seen_outfits = set()
    seen_assets = set()
    # First pass: prefer fold (desktop spread of clothes) or pick from distinct outfits
    ordered = sorted(preferred, key=lambda pair: (0 if pair[1].get('stage') == 'fold' else 1, pair[0]))
    for i, s in ordered:
        oid = s.get('outfit_index')
        aid = s.get('asset_id')
        if oid and oid in seen_outfits:
            continue
        if aid and aid in seen_assets:
            continue
        if oid:
            seen_outfits.add(oid)
        if aid:
            seen_assets.add(aid)
        picked.append((i, s))
        if len(picked) >= 2:
            break
    if not picked:
        picked.append(shots[0])
    if len(picked) == 1:
        first_aid = picked[0][1].get('asset_id')
        for i, s in preferred + shots:
            if s.get('asset_id') != first_aid:
                picked.append((i, s))
                break
    return picked


def _brand_store(raw: str) -> str:
    s = str(raw or '').strip()
    if not s:
        return ''
    return s if s.lower().startswith('rare') else f'RaRe {s}'


def _default_badge(plan: dict) -> str:
    store = _brand_store(plan.get('store_name') or '')
    outfit_n = int(plan.get('outfit_count') or len(plan.get('outfits') or []) or 0)
    if store and outfit_n >= 2:
        return f'{store} · {outfit_n}套实拍配货'
    if store:
        return f'{store} · 第一视角实拍'
    if outfit_n >= 2:
        return f'{outfit_n}套买手店实拍配货'
    return '第一视角实拍配货'


def _curated_copy_presets(plan: dict) -> list[dict]:
    store = str(plan.get('store_name') or '').strip()
    outfit_n = int(plan.get('outfit_count') or len(plan.get('outfits') or []) or 0)
    badge = _default_badge(plan)
    n_txt = f'{outfit_n}套' if outfit_n >= 2 else '精选'
    store_prefix = store if store else '实体店'
    return [
        dict(
            style='松弛杂志风',
            title=f'沉浸式第一视角配货',
            title2=f'{n_txt}高质感穿搭发出',
            subtitle=f'{store_prefix}真实配货整理打包 · 每一件都耐看实穿',
            badge=badge,
        ),
        dict(
            style='高质感种草',
            title=f'今日份{store_prefix}打包实录',
            title2='从衣架挑款到整洁装袋',
            subtitle=f'{n_txt}氛围感搭配逐件整理 · 温暖奔赴姐妹手中',
            badge=badge,
        ),
        dict(
            style='极简轻奢风',
            title='买手店真实配货日常',
            title2='质感看得见的极简衣橱',
            subtitle=f'精选{n_txt}实拍搭配 · 细节经得起近镜头考验',
            badge=badge,
        ),
    ]


def default_config(plan: dict) -> dict:
    first = _curated_copy_presets(plan)[0]
    picked = _pick_cover_shots(plan)
    shot_index = picked[0][0] if picked else 0
    offset_ms = 0
    if picked:
        s = picked[0][1]
        span = max(0, int(s.get('source_end_ms') or 0) - int(s.get('source_start_ms') or 0))
        offset_ms = int(span * 0.55)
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


class MaterialIntegrationCovers:
    """Cover config, upload, AI copy polish, and canvas rendering for 素材整合 plans."""

    def __init__(self, integration):
        self.integration = integration
        self.production = integration.production
        self.store = integration.store
        self.root = self.production.root / 'covers' / 'material_integration'
        self.cache_dir = self.root / 'cache'
        self.upload_dir = self.root / 'uploads'
        self.frame_dir = self.root / 'frames'
        for d in (self.cache_dir, self.upload_dir, self.frame_dir):
            d.mkdir(parents=True, exist_ok=True)
        self._lock_guard = threading.Lock()
        self._key_locks: dict[str, threading.Lock] = {}
        with self.store.connect(True) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS material_integration_covers (
                plan_id TEXT PRIMARY KEY,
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
            raise LookupError('方案不存在')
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
            row = db.execute('SELECT config FROM material_integration_covers WHERE plan_id=?', (pid,)).fetchone()
        return json.loads(row['config']) if row else None

    def delete_for_plan(self, pid: str) -> None:
        with self.store.connect(True) as db:
            db.execute('DELETE FROM material_integration_covers WHERE plan_id=?', (pid,))
        try:
            self._upload_path(pid).unlink(missing_ok=True)
        except Exception:
            pass

    def get_config(self, pid: str) -> dict:
        plan = self.integration.get(pid)
        defaults = default_config(plan)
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
        for idx, s in enumerate(plan.get('shots') or []):
            ss, se = int(s.get('source_start_ms') or 0), int(s.get('source_end_ms') or 0)
            stage_label = str(s.get('stage_name') or s.get('stage') or '')
            outfit_idx = s.get('outfit_index')
            label = f'第{outfit_idx}套 · {stage_label}' if outfit_idx else (stage_label or f'镜头 {idx + 1}')
            shots_meta.append(dict(
                index=idx,
                label=label,
                outfit=f'第{outfit_idx}套' if outfit_idx else '',
                phase=str(s.get('stage') or ''),
                asset_name=s.get('asset_name') or '',
                source_start_ms=ss,
                source_end_ms=se,
                span_ms=max(0, se - ss),
            ))
        plan_title = f"素材整合 · {plan.get('store_name') or ''}".strip(' ·')
        return dict(
            project_id=pid,
            project_name=plan_title,
            config=cfg,
            defaults=defaults,
            presets=_curated_copy_presets(plan),
            has_upload=self._valid_file(self._upload_path(pid)),
            shots=shots_meta,
            templates=TEMPLATES,
            ratios=[dict(id='9:16', name='9:16 抖音竖屏'), dict(id='3:4', name='3:4 小红书')],
            cover_url=f'/api/material-integration/plans/{pid}/cover',
            download_url=f'/api/material-integration/plans/{pid}/cover?download=1',
        )

    def suggest_copy(self, pid: str) -> dict:
        """Generate 3 editorial cover copy options tailored to the POV plan using configured LLM."""
        plan = self.integration.get(pid)
        badge = _default_badge(plan)
        fallback = _curated_copy_presets(plan)
        store_name = str(plan.get('store_name') or '').strip()
        outfit_lines = []
        for o in (plan.get('outfits') or [])[:8]:
            gs = '、'.join(str(g) for g in (o.get('garments') or [])[:4])
            if gs:
                outfit_lines.append(f"第{o.get('index')}套：{gs}")
        try:
            cap_res = self.integration.captions(pid)
            sample_speech = ' '.join(c.get('text') or '' for c in (cap_res.get('cues') or [])[:12])[:400]
        except Exception:
            sample_speech = ''

        try:
            from app.shared.llm_settings import LLMSettings
            llm_db = self.production.root.parent / 'collections.db'
            llm = LLMSettings(llm_db)
            prompt = (
                '你是一位高端女装买手店的小红书/抖音视觉总监，擅长给【第一视角沉浸式配货/整理/打包发货】视频写高级感、松弛感、自然流畅的封面标题。\n'
                '请根据下方门店信息、配货套装与现场原声内容，**创作 3 组不同风格的封面文案**。\n'
                '严格要求：\n'
                '1. 每一行都必须是完整、通顺、像杂志封面或头部博主一样有格调的中文，不要截断半句话。\n'
                '2. 避免土味营销词（不要用“惊呆了”“必买”“爆款”），突出沉浸式第一视角、面料质感、配色氛围与治愈打包感。\n'
                '3. 每组包含 5 个字段：\n'
                '   - style：风格标签（4-5字，如“松弛杂志风”“高质感种草”“极简轻奢风”）\n'
                '   - title：主标题（6-10字，完整有画面感）\n'
                '   - title2：高亮副标（6-10字，自然承接主标题）\n'
                '   - subtitle：底部氛围短句（10-16字，一句完整高级的话，可用“ · ”分隔两个短语）\n'
                f'   - badge：门店角标（默认建议“{badge}”，可微调但保持简洁不超过12字）\n'
                '4. 只输出合法 JSON 数组，不要输出任何额外解释或 markdown 代码块。\n\n'
                f'【门店】{store_name or "实体女装店"}（共 {plan.get("outfit_count") or len(outfit_lines)} 套）\n'
                f'【本视频套装单品】\n' + ('\n'.join(outfit_lines) or '多套冬日/通勤女装实拍搭配') + '\n'
                f'【现场原声片段】\n{sample_speech or "第一视角衣架挑款、桌面平整折叠与装袋发货"}'
            )
            raw = llm.chat([{'role': 'user', 'content': prompt}], token_limit=600, stream=False)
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
        plan = self.integration.get(pid)
        if body.get('reset'):
            with self.store.connect(True) as db:
                db.execute('DELETE FROM material_integration_covers WHERE plan_id=?', (pid,))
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

        shots = plan.get('shots') or []
        shot_index = int(body.get('shot_index', current.get('shot_index', 0)) or 0)
        shot_index = max(0, min(len(shots) - 1, shot_index)) if shots else 0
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
                '''INSERT INTO material_integration_covers(plan_id, config, updated_at) VALUES(?,?,?)
                   ON CONFLICT(plan_id) DO UPDATE SET config=excluded.config, updated_at=excluded.updated_at''',
                (pid, dumps(cfg), now()),
            )
        return self.get_config(pid)

    def save_upload(self, pid: str, raw: bytes) -> dict:
        self.integration.get(pid)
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

    def _shot_asset_info(self, shot: dict) -> tuple[Path, str] | None:
        aid = shot.get('asset_id')
        if not aid:
            return None
        asset = self.production.asset(aid)
        path = self.production.path(asset['path'])
        return path, (asset.get('fingerprint') or aid)

    def _resolve_sources(self, plan: dict, cfg: dict) -> tuple[list[tuple], list[Image.Image]]:
        pid = plan['id']
        if cfg['source_mode'] == 'upload':
            up = self._upload_path(pid)
            if self._valid_file(up):
                st = up.stat()
                with Image.open(up) as im:
                    return [('upload', f'{st.st_size}:{st.st_mtime_ns}', 0)], [im.copy()]

        shots_all = plan.get('shots') or []
        chosen_frames: list[tuple[dict, int]] = []

        if cfg['source_mode'] == 'shot' and 0 <= cfg['shot_index'] < len(shots_all):
            s = shots_all[cfg['shot_index']]
            ss = int(s.get('source_start_ms') or 0)
            se = int(s.get('source_end_ms') or ss)
            at = min(max(ss, ss + int(cfg.get('offset_ms') or 0)), max(ss, se - 40))
            chosen_frames.append((s, at))

        if not chosen_frames:
            for _, s in _pick_cover_shots(plan):
                ss = int(s.get('source_start_ms') or 0)
                se = int(s.get('source_end_ms') or ss)
                chosen_frames.append((s, ss + int(max(0, se - ss) * 0.55)))

        if cfg['template'] == 'collage' and len(chosen_frames) == 1 and len(shots_all) > 1:
            first_aid = chosen_frames[0][0].get('asset_id')
            for _, s in _pick_cover_shots(plan) + list(enumerate(shots_all)):
                if s.get('asset_id') != first_aid:
                    ss = int(s.get('source_start_ms') or 0)
                    se = int(s.get('source_end_ms') or ss)
                    chosen_frames.append((s, ss + int(max(0, se - ss) * 0.55)))
                    break

        ident, imgs = [], []
        for s, at in chosen_frames[:2]:
            try:
                info = self._shot_asset_info(s)
                if not info:
                    continue
                path, fp = info
                ident.append(('frame', fp, at))
                imgs.append(self._extract_frame(path, fp, at))
            except Exception:
                pass
        return ident, imgs

    def _cache_sources_key(self, plan: dict, cfg: dict) -> list:
        pid = plan['id']
        shots_all = plan.get('shots') or []
        key_sources = []
        if cfg['source_mode'] == 'upload' and self._valid_file(self._upload_path(pid)):
            st = self._upload_path(pid).stat()
            key_sources.append(('upload', st.st_size, st.st_mtime_ns))
        elif cfg['source_mode'] == 'shot' and 0 <= cfg['shot_index'] < len(shots_all):
            s = shots_all[cfg['shot_index']]
            key_sources.append(('shot', s.get('asset_id'), s.get('source_start_ms'), s.get('source_end_ms'), cfg.get('offset_ms')))
        if not key_sources:
            for _, s in _pick_cover_shots(plan)[:2]:
                key_sources.append(('auto', s.get('asset_id'), s.get('source_start_ms'), s.get('source_end_ms')))
        return key_sources

    def _render_to_file(self, plan: dict, cfg: dict, w: int, h: int, out_path: Path, quality: int = 92) -> None:
        _, imgs = self._resolve_sources(plan, cfg)
        if cfg['template'] == 'collage':
            img1 = imgs[0] if imgs else _placeholder_bg(w, h)
            img2 = imgs[1] if len(imgs) > 1 else None
            rendered = _render_collage(img1, img2, cfg, w, h)
        else:
            bg = _crop_cover(imgs[0], w, h) if imgs else _placeholder_bg(w, h)
            rendered = _render_douyin(bg, cfg) if cfg['template'] == 'douyin' else _render_magazine(bg, cfg)
        self._save_jpeg_atomic(rendered, out_path, quality=quality, optimize=True)

    def render(self, pid: str, *, thumb: bool = False) -> tuple[Path, str]:
        plan = self.integration.get(pid)
        cfg = self.get_config(pid)['config']
        w, h = RATIOS[cfg['ratio']]
        key_sources = self._cache_sources_key(plan, cfg)
        digest = hashlib.sha256(json.dumps([RENDER_VERSION, 'mi', cfg, key_sources], ensure_ascii=False).encode('utf-8')).hexdigest()[:32]
        full_path = self.cache_dir / f'{digest}.jpg'
        thumb_path = self.cache_dir / f'{digest}-thumb.jpg'

        if not self._valid_file(full_path):
            with self._key_lock(f'cover:{digest}'):
                if not self._valid_file(full_path):
                    self._render_to_file(plan, cfg, w, h, full_path, quality=92)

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

        label = _safe_label(plan.get('store_name') or '素材整合', 16)
        stamp = _cn_stamp(plan.get('updated_at') or plan.get('created_at'))
        dl_name = f'封面_素材整合_{label}_{cfg["ratio"].replace(":", "x")}_{stamp}.jpg'
        return target, dl_name

    def render_for_canvas(self, pid: str, width: int, height: int, thumb: bool = False) -> Path:
        """Render the plan's cover natively at the exact export video canvas (width x height)."""
        plan = self.integration.get(pid)
        cfg = dict(self.get_config(pid)['config'])
        w, h = int(width), int(height)
        key_sources = self._cache_sources_key(plan, cfg)
        digest = hashlib.sha256(json.dumps([RENDER_VERSION, 'mi-canvas', w, h, cfg, key_sources], ensure_ascii=False).encode('utf-8')).hexdigest()[:32]
        out_path = self.cache_dir / f'{digest}-{w}x{h}.jpg'
        if not self._valid_file(out_path):
            with self._key_lock(f'canvas:{digest}:{w}x{h}'):
                if not self._valid_file(out_path):
                    self._render_to_file(plan, cfg, w, h, out_path, quality=94)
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
