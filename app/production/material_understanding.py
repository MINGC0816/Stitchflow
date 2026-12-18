"""整合素材库全面视觉理解引擎：阶段识别 + 衣物特征 + 精华动作区间 + 原声语段对齐。"""
from __future__ import annotations

import json
import tempfile
import threading
from pathlib import Path
from typing import Any

from app.production.production_media import binary, probe, run
from app.production.production_material_v2 import STAGE_KEYS, STAGE_NAME, stage_of
from app.production.production_store import dumps, now
from app.shared.visual_knowledge import KNOWLEDGE_STYLE
from app.shared.visual_model import call as vlm_call, strings as vstrings, text as vtext

VERSION = 'material.understanding.v1'
SAMPLE_FRAMES = 8
MAX_FRAME_BYTES = 900_000

ACTION_LABELS = {
    'pick_grab': '衣架拿取',
    'pick_compare': '并排比对',
    'display_full': '展开全貌',
    'detail_touch': '捏摸/翻里细节',
    'fold_action': '桌面铺平折叠',
    'iron_steam': '蒸汽熨烫',
    'pack_bag': '装袋封口',
    'pack_handover': '成袋展示/交付',
    'highlight': '动作精华',
}

PROMPT = """你在分析一家女装实体店的第一视角（POV）原始拍摄素材，用于「整合素材库」检索、同款配对与自动剪辑。
我会按时间顺序列出该视频抽样帧及其时间点（秒），以及该视频的现场原声口播时间段（如果有）。
请严格基于真实画面输出一个 JSON 对象，不要输出任何额外解释：
{
  "stage": "pick|fold|pack|iron",
  "stage_confidence": 0.92,
  "visual_summary": "一句话客观概括画面核心动作与衣物",
  "garments": [{"color": "单字颜色", "kind": "品类词", "details": ["可见细节"]}],
  "hands": ["操作者手部或袖口特征"],
  "highlights": [
    {
      "start_s": 1.2,
      "end_s": 5.4,
      "action_type": "pick_grab|pick_compare|display_full|detail_touch|fold_action|iron_steam|pack_bag|pack_handover",
      "description": "该段核心有效动作（避开开头拿稳镜头、空桌、抖动准备）",
      "score": 0.9
    }
  ]
}
规则：
- stage: pick=衣架前挑衣拿取, fold=桌面铺平/展示/折叠, pack=装袋/封口/贴标/提袋打包, iron=挂烫机熨烫。
- garments 最多 6 项；color 用 1~2 字（黑/白/灰/棕/米/卡其/蓝/绿/红/粉/紫/黄/咖），kind 用常见品类词（卫衣/毛衣/针织衫/开衫/马甲/外套/大衣/皮衣/衬衫/裤/牛仔裤/半裙/连衣裙）。
- highlights 必须返回 1~3 个最精华、连贯、无摆拍准备动作的区间（每段建议 2.0~7.0 秒，不可超出视频总时长）。
- 若提供了现场原声时间段，精华区间尽量包含完整的一句或几句讲解，不要把一句话拦腰切断。""" + KNOWLEDGE_STYLE


def _sample_timestamped_frames(source: Path, folder: Path, duration_ms: int, count: int = SAMPLE_FRAMES):
    dur_s = max(0.5, duration_ms / 1000.0)
    n = min(count, max(3, int(round(dur_s / 1.5)) + 1))
    frames = []
    for idx in range(n):
        at_s = round(dur_s * (idx + 0.5) / n, 2)
        target = folder / f'f{idx:02d}.jpg'
        run([
            binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
            '-ss', f'{at_s:.2f}', '-i', str(source), '-frames:v', '1',
            '-vf', 'scale=768:-2', '-q:v', '4', str(target),
        ], 90)
        if target.is_file() and 0 < target.stat().st_size <= MAX_FRAME_BYTES:
            frames.append((at_s, target))
    return frames


def _speech_info(store, asset_id: str, duration_ms: int) -> dict[str, Any]:
    """Read local ASR transcript segments from material_transcripts if available."""
    with store.connect() as db:
        has_tbl = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='material_transcripts'").fetchone()
        if not has_tbl:
            return {'has_speech': False, 'speech_ratio': 0.0, 'transcript': '', 'runs': []}
        row = db.execute('SELECT body FROM material_transcripts WHERE asset_id=?', (asset_id,)).fetchone()
    if not row:
        return {'has_speech': False, 'speech_ratio': 0.0, 'transcript': '', 'runs': []}
    try:
        body = json.loads(row['body'])
    except Exception:
        return {'has_speech': False, 'speech_ratio': 0.0, 'transcript': '', 'runs': []}
    segs = body.get('segments') if isinstance(body, dict) else []
    if not isinstance(segs, list):
        segs = []
    runs = []
    speech_ms = 0
    texts = []
    for seg in segs:
        if not isinstance(seg, dict):
            continue
        txt = str(seg.get('text') or '').strip()
        st = int(seg.get('start_ms') or 0)
        en = int(seg.get('end_ms') or 0)
        if not txt or en <= st:
            continue
        runs.append({'start_ms': st, 'end_ms': en, 'text': txt})
        speech_ms += (en - st)
        texts.append(txt)
    ratio = round(min(1.0, speech_ms / max(1, duration_ms)), 3) if duration_ms else 0.0
    return {
        'has_speech': bool(runs),
        'speech_ratio': ratio,
        'transcript': ' '.join(texts)[:1000],
        'runs': runs,
    }


def snap_window_to_speech(start_ms: int, end_ms: int, duration_ms: int, speech: dict[str, Any],
                          target_max_ms: int = 8000) -> tuple[int, int, bool]:
    """Adjust [start_ms, end_ms] to respect complete speech clauses when speech exists."""
    start_ms = max(0, min(start_ms, max(0, duration_ms - 500)))
    end_ms = max(start_ms + 500, min(end_ms, duration_ms))
    runs = speech.get('runs') or []
    if not runs:
        return start_ms, end_ms, False
    overlapping = [r for r in runs if r['end_ms'] > start_ms + 120 and r['start_ms'] < end_ms - 120]
    if not overlapping:
        mid = (start_ms + end_ms) // 2
        best = min(runs, key=lambda r: abs(((r['start_ms'] + r['end_ms']) // 2) - mid))
        overlapping = [best]
    chosen = [overlapping[0]]
    for r in overlapping[1:]:
        if r['end_ms'] - chosen[0]['start_ms'] <= target_max_ms:
            chosen.append(r)
        else:
            break
    snapped_s = max(0, chosen[0]['start_ms'] - 100)
    snapped_e = min(duration_ms, chosen[-1]['end_ms'] + 160)
    if snapped_e - snapped_s < 1200:
        snapped_e = min(duration_ms, max(snapped_e, snapped_s + 2200))
    return snapped_s, snapped_e, True


def _infer_stage_from_text(text: str) -> str | None:
    t = str(text or '')
    if any(k in t for k in ('打包', '装袋', '纸袋', '封口', '贴标', '快递', '发货', '装箱', '提袋')):
        return 'pack'
    if any(k in t for k in ('熨烫', '挂烫', '蒸汽')):
        return 'iron'
    if any(k in t for k in ('叠', '铺平', '桌面', '抚平', '折', '平铺', '整理')):
        return 'fold'
    if any(k in t for k in ('衣架', '挑', '配货', '取下', '挂架', '拿取', '选中')):
        return 'pick'
    return None


def _hybrid_understand_from_existing(store, asset: dict[str, Any], duration_ms: int,
                                     speech: dict[str, Any], existing_tags: dict[str, Any]) -> dict[str, Any]:
    """Synthesize structured visual understanding from existing visual clips, tags, and ASR when VLM is unavailable."""
    aid = asset['id']
    folder_stage = existing_tags.get('stage') or stage_of(asset.get('name', ''))
    with store.connect() as db:
        clips = db.execute(
            'SELECT start_ms, end_ms, body FROM production_visual_clips WHERE asset_id=? ORDER BY start_ms ASC',
            (aid,),
        ).fetchall()
    parsed_clips = []
    summaries = []
    inferred_stage = None
    for r in clips:
        try:
            cb = json.loads(r['body'])
        except Exception:
            cb = {}
        vc = str(cb.get('visual_content') or cb.get('action') or cb.get('summary') or '').strip()
        if vc:
            summaries.append(vc)
            if not inferred_stage:
                inferred_stage = _infer_stage_from_text(vc)
        st = max(0, int(r['start_ms'] or 0))
        en = min(duration_ms, int(r['end_ms'] or duration_ms))
        if en - st >= 800:
            parsed_clips.append({'start_ms': st, 'end_ms': en, 'desc': vc})

    stage = folder_stage or existing_tags.get('stage_hint') or inferred_stage or _infer_stage_from_text(asset.get('name', '')) or 'pick'
    default_action = {
        'pick': 'pick_grab', 'fold': 'fold_action', 'pack': 'pack_bag', 'iron': 'iron_steam',
    }.get(stage, 'highlight')

    ideal_ms = {'pick': 3400, 'fold': 5200, 'pack': 4200, 'iron': 4000}.get(stage, 4500)
    highlights = []
    if parsed_clips:
        for c in parsed_clips[:3]:
            st, en = c['start_ms'], c['end_ms']
            if en - st > ideal_ms + 1800:
                trim_s = min(en - ideal_ms, st + (500 if st == 0 else 0))
                st, en = trim_s, min(en, trim_s + ideal_ms)
            has_sp = any(r['end_ms'] > st and r['start_ms'] < en for r in (speech.get('runs') or []))
            highlights.append({
                'start_ms': st,
                'end_ms': en,
                'action_type': default_action,
                'label': ACTION_LABELS.get(default_action, '动作精华'),
                'description': c['desc'] or f'{STAGE_NAME.get(stage, "画面")}核心动作段',
                'score': 0.85 if has_sp else 0.78,
                'has_speech': has_sp,
            })
    if not highlights:
        lead_trim = min(700, int(duration_ms * 0.08)) if duration_ms > 3000 else 0
        st = lead_trim
        en = min(duration_ms, st + ideal_ms) if duration_ms > ideal_ms + 1200 else duration_ms
        has_sp = bool(speech.get('has_speech'))
        highlights.append({
            'start_ms': st,
            'end_ms': max(st + 600, en),
            'action_type': default_action,
            'label': ACTION_LABELS.get(default_action, '动作精华'),
            'description': (summaries[0] if summaries else f'{STAGE_NAME.get(stage, "第一视角")}精华动作'),
            'score': 0.75,
            'has_speech': has_sp,
        })

    garments = []
    for g in (existing_tags.get('garments') or []):
        if isinstance(g, dict):
            garments.append(g)
        elif isinstance(g, str) and g.strip():
            garments.append({'color': '', 'kind': g.strip(), 'details': [], 'label': g.strip()})

    best = max(highlights, key=lambda h: h.get('score', 0))
    snap_s, snap_e, snapped = snap_window_to_speech(
        best['start_ms'], best['end_ms'], duration_ms, speech, target_max_ms=max(6500, ideal_ms + 2500)
    )
    return {
        'stage': stage if stage in STAGE_KEYS else 'pick',
        'stage_confidence': 0.9 if folder_stage else 0.75,
        'visual_summary': (summaries[0] if summaries else (existing_tags.get('note') or f'{STAGE_NAME.get(stage, "第一视角")}素材'))[:240],
        'garments': garments,
        'hands': list(existing_tags.get('hands') or []),
        'highlights': highlights,
        'best_window': {
            'start_ms': snap_s,
            'end_ms': snap_e,
            'action_type': best['action_type'],
            'reason': '已按原声完整语段对齐精华区间' if snapped else '已截取动作核心精华区间',
            'speech_snapped': snapped,
        },
        'speech': speech,
        'source': 'hybrid_clip_asr',
    }


def _parse_vlm_response(body: dict[str, Any], duration_ms: int, speech: dict[str, Any],
                        folder_stage: str | None) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise ValueError('视觉理解返回格式无效')
    stage_raw = str(body.get('stage') or '').strip().lower()
    stage = stage_raw if stage_raw in STAGE_KEYS else (folder_stage or 'pick')
    try:
        conf = max(0.0, min(1.0, float(body.get('stage_confidence') or 0.85)))
    except Exception:
        conf = 0.85
    garments = []
    for row in (body.get('garments') or [])[:6]:
        if not isinstance(row, dict):
            continue
        color = vtext(row.get('color'), '颜色', 12, empty=True)
        kind = vtext(row.get('kind'), '品类', 20, empty=True)
        if not kind:
            continue
        details = vstrings(list(row.get('details') or [])[:6], '细节', 6)
        label = color + kind + (('·' + '/'.join(details)) if details else '')
        garments.append({'color': color, 'kind': kind, 'details': details, 'label': label})
    hands = vstrings(list(body.get('hands') or [])[:6], '手部特征', 6)
    summary = vtext(body.get('visual_summary'), '画面概述', 240, empty=True) or f'{STAGE_NAME.get(stage, "")}动作素材'
    highlights = []
    for h in (body.get('highlights') or [])[:4]:
        if not isinstance(h, dict):
            continue
        try:
            st = max(0, int(round(float(h.get('start_s', 0)) * 1000)))
            en = min(duration_ms, int(round(float(h.get('end_s', duration_ms / 1000)) * 1000)))
        except Exception:
            continue
        if en - st < 600:
            continue
        act = str(h.get('action_type') or 'highlight').strip()
        if act not in ACTION_LABELS:
            act = 'highlight'
        desc = vtext(h.get('description'), '动作描述', 120, empty=True) or ACTION_LABELS[act]
        try:
            sc = max(0.1, min(1.0, float(h.get('score') or 0.85)))
        except Exception:
            sc = 0.85
        has_sp = any(r['end_ms'] > st and r['start_ms'] < en for r in (speech.get('runs') or []))
        highlights.append({
            'start_ms': st, 'end_ms': en, 'action_type': act,
            'label': ACTION_LABELS[act], 'description': desc,
            'score': round(sc, 3), 'has_speech': has_sp,
        })
    if not highlights:
        lead = min(600, int(duration_ms * 0.08)) if duration_ms > 2500 else 0
        highlights.append({
            'start_ms': lead, 'end_ms': min(duration_ms, lead + 4500),
            'action_type': 'highlight', 'label': '动作精华',
            'description': summary[:60], 'score': 0.8, 'has_speech': bool(speech.get('has_speech')),
        })
    best = max(highlights, key=lambda h: h.get('score', 0))
    snap_s, snap_e, snapped = snap_window_to_speech(best['start_ms'], best['end_ms'], duration_ms, speech)
    return {
        'stage': folder_stage or stage,
        'stage_hint': stage,
        'stage_confidence': conf,
        'visual_summary': summary,
        'garments': garments,
        'hands': hands,
        'highlights': highlights,
        'best_window': {
            'start_ms': snap_s, 'end_ms': snap_e, 'action_type': best['action_type'],
            'reason': 'VLM 精华识别 + 原声完整句对齐' if snapped else 'VLM 视觉精华动作识别',
            'speech_snapped': snapped,
        },
        'speech': speech,
        'source': 'vlm',
    }


class MaterialUnderstandingService:
    """Visual understanding store + background batch analyzer for 整合素材库."""

    def __init__(self, production, llm=None):
        self.production = production
        self.store = production.store
        self.llm = llm
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._batch = {
            'running': False, 'total': 0, 'completed': 0, 'failed': 0,
            'current_asset': None, 'last_error': None, 'source_counts': {},
            'updated_at': None,
        }
        with self.store.connect(True) as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS material_visual_understanding(
                  asset_id TEXT PRIMARY KEY REFERENCES video_assets(id) ON DELETE CASCADE,
                  stage TEXT,
                  stage_confidence REAL NOT NULL DEFAULT 0,
                  visual_summary TEXT,
                  garments_json TEXT NOT NULL DEFAULT '[]',
                  hands_json TEXT NOT NULL DEFAULT '[]',
                  highlights_json TEXT NOT NULL DEFAULT '[]',
                  best_window_json TEXT NOT NULL DEFAULT '{}',
                  speech_json TEXT NOT NULL DEFAULT '{}',
                  source TEXT NOT NULL DEFAULT 'hybrid_clip_asr',
                  confirmed INTEGER NOT NULL DEFAULT 0,
                  status TEXT NOT NULL DEFAULT 'done',
                  error TEXT,
                  version TEXT NOT NULL DEFAULT 'material.understanding.v1',
                  updated_at TEXT NOT NULL
                );
            ''')

    def _row_to_dict(self, row) -> dict[str, Any] | None:
        if not row:
            return None
        d = dict(row)
        for field, key in (
            ('garments_json', 'garments'),
            ('hands_json', 'hands'),
            ('highlights_json', 'highlights'),
            ('best_window_json', 'best_window'),
            ('speech_json', 'speech'),
        ):
            try:
                d[key] = json.loads(d.pop(field) or ('{}' if 'window' in field or 'speech' in field else '[]'))
            except Exception:
                d[key] = {} if ('window' in field or 'speech' in field) else []
        d['confirmed'] = bool(d.get('confirmed'))
        return d

    def get(self, asset_id: str) -> dict[str, Any] | None:
        with self.store.connect() as db:
            row = db.execute('SELECT * FROM material_visual_understanding WHERE asset_id=?', (asset_id,)).fetchone()
        return self._row_to_dict(row)

    def get_many(self, asset_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not asset_ids:
            return {}
        marks = ','.join('?' * len(asset_ids))
        with self.store.connect() as db:
            rows = db.execute(f'SELECT * FROM material_visual_understanding WHERE asset_id IN ({marks})', asset_ids).fetchall()
        return {r['asset_id']: self._row_to_dict(r) for r in rows}

    def stats(self, store_id: str | None = None) -> dict[str, Any]:
        with self.store.connect() as db:
            where = "WHERE t.asset_id IS NOT NULL AND COALESCE(a.category,'') NOT IN ('店铺空镜','店铺空镜素材','第三视角','韩系混搭叠穿属性')"
            params: list[Any] = []
            if store_id:
                where += " AND json_extract(a.metadata,'$.store_id')=?"
                params.append(store_id)
            total = db.execute(
                f'SELECT COUNT(*) FROM video_assets a LEFT JOIN material_tags t ON t.asset_id=a.id {where}',
                params,
            ).fetchone()[0]
            understood = db.execute(
                f"SELECT COUNT(*) FROM video_assets a LEFT JOIN material_tags t ON t.asset_id=a.id "
                f"JOIN material_visual_understanding u ON u.asset_id=a.id {where} AND u.status='done'",
                params,
            ).fetchone()[0]
            confirmed = db.execute(
                f"SELECT COUNT(*) FROM video_assets a LEFT JOIN material_tags t ON t.asset_id=a.id "
                f"JOIN material_visual_understanding u ON u.asset_id=a.id {where} AND u.confirmed=1",
                params,
            ).fetchone()[0]
        return {'total': total, 'understood': understood, 'pending': max(0, total - understood), 'confirmed': confirmed}

    def save_understanding(self, asset_id: str, data: dict[str, Any], *, confirmed: bool = False) -> dict[str, Any]:
        ts = now()
        with self.store.connect(True) as db:
            db.execute('''
                INSERT INTO material_visual_understanding(
                  asset_id, stage, stage_confidence, visual_summary, garments_json, hands_json,
                  highlights_json, best_window_json, speech_json, source, confirmed, status, error, version, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(asset_id) DO UPDATE SET
                  stage=excluded.stage, stage_confidence=excluded.stage_confidence,
                  visual_summary=excluded.visual_summary, garments_json=excluded.garments_json,
                  hands_json=excluded.hands_json, highlights_json=excluded.highlights_json,
                  best_window_json=excluded.best_window_json, speech_json=excluded.speech_json,
                  source=excluded.source, confirmed=CASE WHEN excluded.confirmed=1 THEN 1 ELSE material_visual_understanding.confirmed END,
                  status=excluded.status, error=excluded.error, version=excluded.version, updated_at=excluded.updated_at
            ''', (
                asset_id, data.get('stage'), float(data.get('stage_confidence') or 0.8),
                data.get('visual_summary') or '', dumps(data.get('garments') or []),
                dumps(data.get('hands') or []), dumps(data.get('highlights') or []),
                dumps(data.get('best_window') or {}), dumps(data.get('speech') or {}),
                data.get('source') or 'hybrid_clip_asr', 1 if confirmed else 0,
                data.get('status') or 'done', data.get('error'), VERSION, ts,
            ))
        lib = getattr(self.production, 'library', None)
        if lib is not None:
            existing = lib.tags(asset_id) or {}
            garment_dicts = []
            seen_lbl = set()
            for g in (data.get('garments') or []):
                if isinstance(g, dict):
                    lbl = str(g.get('label') or (str(g.get('color') or '') + str(g.get('kind') or ''))).strip()
                    if lbl and lbl not in seen_lbl:
                        seen_lbl.add(lbl)
                        garment_dicts.append({
                            'color': str(g.get('color') or ''),
                            'kind': str(g.get('kind') or lbl),
                            'details': list(g.get('details') or []),
                            'label': lbl,
                        })
                elif isinstance(g, str) and g.strip():
                    lbl = g.strip()
                    if lbl not in seen_lbl:
                        seen_lbl.add(lbl)
                        garment_dicts.append({'color': '', 'kind': lbl, 'details': [], 'label': lbl})
            target_stage = data.get('stage') if (confirmed or not existing.get('stage')) else existing.get('stage')
            lib.tag(
                asset_id,
                stage=target_stage,
                shoot_date=existing.get('shoot_date'),
                shoot_ts=existing.get('shoot_ts'),
                garments=garment_dicts or existing.get('garments') or [],
                hands=data.get('hands') or existing.get('hands') or [],
                stage_hint=data.get('stage_hint') or data.get('stage'),
                note=data.get('visual_summary') or existing.get('note'),
            )
        return self.get(asset_id) or {}

    def analyze_one(self, asset_id: str, *, allow_vlm: bool = True) -> dict[str, Any]:
        asset = self.production.asset(asset_id)
        path = self.production.path(asset['path'])
        duration_ms = int((asset.get('metadata') or {}).get('duration_ms') or probe(path)['duration_ms'])
        lib = getattr(self.production, 'library', None)
        existing_tags = (lib.tags(asset_id) if lib else None) or {}
        folder_stage = existing_tags.get('stage') or stage_of(asset.get('name', ''))
        speech = _speech_info(self.store, asset_id, duration_ms)

        result = None
        vlm_err = None
        if allow_vlm and self.llm is not None:
            try:
                with tempfile.TemporaryDirectory(prefix='mat-vlm-') as td:
                    frames = _sample_timestamped_frames(path, Path(td), duration_ms)
                    if frames:
                        model = dict(self.llm.get())
                        model['max_tokens'] = 1600
                        model['temperature'] = 0.2
                        payload = {
                            'file_name': asset.get('name', ''),
                            'duration_s': round(duration_ms / 1000.0, 2),
                            'speech_runs': [
                                {'start_s': round(r['start_ms'] / 1000.0, 2), 'end_s': round(r['end_ms'] / 1000.0, 2), 'text': r['text']}
                                for r in (speech.get('runs') or [])[:12]
                            ],
                        }
                        images = [
                            ({'frame_index': i + 1, 'timestamp_s': round(at, 2), 'timestamp_ms': int(round(at * 1000))}, fp)
                            for i, (at, fp) in enumerate(frames)
                        ]
                        raw_body, _meta = vlm_call(
                            self.llm, 'material_visual_understanding', PROMPT, payload, model, images=images,
                        )
                        result = _parse_vlm_response(raw_body, duration_ms, speech, folder_stage)
            except Exception as exc:
                vlm_err = str(exc)[:300]

        if result is None:
            result = _hybrid_understand_from_existing(self.store, asset, duration_ms, speech, existing_tags)
            if vlm_err:
                result['error'] = f'VLM暂不可用，已自动融合现有视觉切片与原声标注（{vlm_err[:120]}）'
        return self.save_understanding(asset_id, result, confirmed=False)

    def update_manual(self, asset_id: str, body: dict[str, Any]) -> dict[str, Any]:
        asset = self.production.asset(asset_id)
        duration_ms = int((asset.get('metadata') or {}).get('duration_ms') or 0)
        current = self.get(asset_id) or self.analyze_one(asset_id, allow_vlm=False)
        stage = body.get('stage', current.get('stage'))
        if stage and stage not in STAGE_KEYS:
            raise ValueError('阶段无效')
        garments = current.get('garments') or []
        if 'garments' in body and isinstance(body['garments'], list):
            garments = []
            for item in body['garments'][:12]:
                if isinstance(item, dict) and (item.get('label') or item.get('kind')):
                    garments.append(item)
                elif isinstance(item, str) and item.strip():
                    garments.append({'color': '', 'kind': item.strip(), 'details': [], 'label': item.strip()})
        best = dict(current.get('best_window') or {})
        if 'start_ms' in body or 'end_ms' in body:
            st = max(0, int(body.get('start_ms', best.get('start_ms', 0))))
            en = int(body.get('end_ms', best.get('end_ms', duration_ms or st + 3000)))
            if duration_ms > 0:
                en = min(duration_ms, en)
            if en - st < 500:
                raise ValueError('精华片段至少保留 0.5 秒')
            best.update(start_ms=st, end_ms=en, reason='已人工微调确认')
        updated = dict(
            current,
            stage=stage,
            visual_summary=str(body.get('visual_summary', current.get('visual_summary') or '')).strip()[:240],
            garments=garments,
            best_window=best,
            source='manual_confirmed' if current.get('source') == 'hybrid_clip_asr' else current.get('source'),
            error=None,
        )
        return self.save_understanding(asset_id, updated, confirmed=True)

    def detail(self, asset_id: str) -> dict[str, Any]:
        asset = self.production.asset(asset_id)
        lib = getattr(self.production, 'library', None)
        tags = (lib.tags(asset_id) if lib else None) or {}
        understanding = self.get(asset_id)
        return {'asset': asset, 'tags': tags, 'understanding': understanding}

    def batch_status(self, store_id: str | None = None) -> dict[str, Any]:
        with self._lock:
            return dict(self._batch, stats=self.stats(store_id))

    def start_batch(self, *, asset_ids: list[str] | None = None, store_id: str | None = None,
                    only_missing: bool = True, allow_vlm: bool = True) -> dict[str, Any]:
        with self._lock:
            if self._batch['running']:
                return dict(self._batch, reused=True, stats=self.stats(store_id))
        if asset_ids:
            targets = [a for a in dict.fromkeys(asset_ids) if isinstance(a, str) and len(a) == 32]
            if only_missing and targets:
                with self.store.connect() as db:
                    marks = ','.join('?' * len(targets))
                    done_set = {
                        r[0] for r in db.execute(
                            f"SELECT asset_id FROM material_visual_understanding WHERE status='done' AND asset_id IN ({marks})",
                            targets,
                        ).fetchall()
                    }
                targets = [a for a in targets if a not in done_set]
        else:
            with self.store.connect() as db:
                where = "WHERE t.asset_id IS NOT NULL AND COALESCE(a.category,'') NOT IN ('店铺空镜','店铺空镜素材','第三视角','韩系混搭叠穿属性')"
                params: list[Any] = []
                if store_id:
                    where += " AND json_extract(a.metadata,'$.store_id')=?"
                    params.append(store_id)
                if only_missing:
                    where += " AND NOT EXISTS (SELECT 1 FROM material_visual_understanding u WHERE u.asset_id=a.id AND u.status='done')"
                rows = db.execute(
                    f'SELECT a.id FROM video_assets a LEFT JOIN material_tags t ON t.asset_id=a.id {where} ORDER BY a.created_at DESC',
                    params,
                ).fetchall()
                targets = [r['id'] for r in rows]
        if not targets:
            return dict(self.batch_status(store_id), total=0, message='当前筛选范围内所有素材均已完成视觉理解')

        with self._lock:
            self._batch = {
                'running': True, 'total': len(targets), 'completed': 0, 'failed': 0,
                'current_asset': None, 'last_error': None, 'source_counts': {},
                'updated_at': now(),
            }

        def worker():
            vlm_ok = allow_vlm
            consecutive_vlm_fail = 0
            for aid in targets:
                with self._lock:
                    self._batch['current_asset'] = aid
                    self._batch['updated_at'] = now()
                try:
                    res = self.analyze_one(aid, allow_vlm=vlm_ok)
                    src = res.get('source') or 'hybrid_clip_asr'
                    if vlm_ok and src != 'vlm':
                        consecutive_vlm_fail += 1
                        if consecutive_vlm_fail >= 2:
                            vlm_ok = False
                    else:
                        consecutive_vlm_fail = 0
                    with self._lock:
                        self._batch['completed'] += 1
                        sc = self._batch['source_counts']
                        sc[src] = sc.get(src, 0) + 1
                        if res.get('error'):
                            self._batch['last_error'] = res['error']
                        self._batch['updated_at'] = now()
                except Exception as exc:
                    with self._lock:
                        self._batch['failed'] += 1
                        self._batch['last_error'] = str(exc)[:200]
                        self._batch['updated_at'] = now()
            pairing = getattr(self.production, 'pairing', None)
            if pairing is not None:
                rebuild_stores = [store_id] if store_id else []
                if not rebuild_stores and targets:
                    try:
                        with self.store.connect() as db:
                            marks = ','.join('?' * len(targets))
                            rebuild_stores = [
                                r[0] for r in db.execute(
                                    f"SELECT DISTINCT json_extract(metadata,'$.store_id') FROM video_assets WHERE id IN ({marks}) AND json_extract(metadata,'$.store_id') IS NOT NULL",
                                    targets,
                                ).fetchall() if r[0]
                            ]
                    except Exception:
                        rebuild_stores = []
                for rsid in rebuild_stores:
                    try:
                        pairing.rebuild(rsid)
                    except Exception:
                        pass
            with self._lock:
                self._batch['running'] = False
                self._batch['current_asset'] = None
                self._batch['updated_at'] = now()

        t = threading.Thread(target=worker, daemon=True, name='material-understanding')
        self._worker = t
        t.start()
        return self.batch_status(store_id)
