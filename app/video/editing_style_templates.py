"""账号级对标剪辑风格模板引擎：从「音画学习」多条参考视频中提炼可复用的剪辑逻辑。"""
from __future__ import annotations

import json
import sqlite3
import statistics
from pathlib import Path
from typing import Any

from app.paths import PROJECT_ROOT
from app.production.production_store import dumps, now


DEFAULT_LAISEN_ACCOUNT_NAME = 'Laisen韩国女装'


def _percentile(values: list[int], pct: float) -> int:
    if not values:
        return 3000
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((len(s) - 1) * pct))))
    return int(s[idx])


def _extract_patterns_from_learning(bodies: list[dict[str, Any]]) -> tuple[list[dict[str, str]], str, dict[str, Any]]:
    """Distill reusable editing rules & rhythm hints from av_learning_v2_results bodies."""
    patterns: list[dict[str, str]] = []
    seen = set()
    summaries = []
    has_interleave = False
    for body in bodies:
        oa = body.get('overall_analysis') if isinstance(body.get('overall_analysis'), dict) else {}
        for field, title in (
            ('visual_strategy', '视觉策略'),
            ('shot_organization', '镜头排布'),
            ('visual_rhythm', '节奏规律'),
        ):
            val = str(oa.get(field) or '').strip()
            if val and val not in seen:
                seen.add(val)
                patterns.append({'category': title, 'rule': val})
                if any(k in val for k in ('第一轮', '第二轮', '穿插', '打包', '反复', '逐件')):
                    has_interleave = True
        intent = str(oa.get('overall_intent') or '').strip()
        if intent:
            summaries.append(intent)
        for sa in (body.get('segment_analyses') or [])[:30]:
            if not isinstance(sa, dict):
                continue
            usage = str(sa.get('visual_usage') or '').strip()
            if usage and usage not in seen and len(patterns) < 8:
                seen.add(usage)
                patterns.append({'category': '动作衔接', 'rule': usage})
    summary = summaries[0] if summaries else '第一视角快节奏门店实拍：全貌引入 → 逐件手部细节展示 → 穿插装袋打包强化成交感。'
    return patterns, summary, {'supports_interleave': has_interleave or True}


class EditingStyleTemplateStore:
    """Persistent account-level editing style templates learned from reference_av.db."""

    def __init__(self, store, *, collections_db: Path | None = None, reference_db: Path | None = None):
        self.store = store
        self.collections_db = collections_db or (PROJECT_ROOT / 'data' / 'collections.db')
        self.reference_db = reference_db or (PROJECT_ROOT / 'data' / 'reference_av.db')
        with self.store.connect(True) as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS editing_style_templates(
                  template_id TEXT PRIMARY KEY,
                  account_id TEXT NOT NULL,
                  account_name TEXT NOT NULL,
                  platform TEXT NOT NULL DEFAULT 'xiaohongshu',
                  sample_video_count INTEGER NOT NULL DEFAULT 0,
                  learned_video_count INTEGER NOT NULL DEFAULT 0,
                  rhythm_json TEXT NOT NULL DEFAULT '{}',
                  structure_json TEXT NOT NULL DEFAULT '{}',
                  patterns_json TEXT NOT NULL DEFAULT '[]',
                  audio_json TEXT NOT NULL DEFAULT '{}',
                  summary TEXT NOT NULL DEFAULT '',
                  source_videos_json TEXT NOT NULL DEFAULT '[]',
                  updated_at TEXT NOT NULL
                );
            ''')

    def _row_to_dict(self, row) -> dict[str, Any] | None:
        if not row:
            return None
        d = dict(row)
        for src_k, dst_k in (
            ('rhythm_json', 'rhythm'),
            ('structure_json', 'structure'),
            ('patterns_json', 'patterns'),
            ('audio_json', 'audio'),
            ('source_videos_json', 'source_videos'),
        ):
            try:
                d[dst_k] = json.loads(d.pop(src_k) or ('[]' if 'patterns' in dst_k or 'videos' in dst_k else '{}'))
            except Exception:
                d[dst_k] = [] if ('patterns' in dst_k or 'videos' in dst_k) else {}
        return d

    def get(self, template_id: str) -> dict[str, Any] | None:
        if not template_id:
            return None
        with self.store.connect() as db:
            row = db.execute('SELECT * FROM editing_style_templates WHERE template_id=?', (template_id,)).fetchone()
        return self._row_to_dict(row)

    def _query_benchmark_accounts(self) -> list[dict[str, Any]]:
        if not self.collections_db.is_file():
            return []
        try:
            cdb = sqlite3.connect(self.collections_db)
            cdb.row_factory = sqlite3.Row
            rows = cdb.execute(
                'SELECT account_id, display_name, platform, sec_uid FROM benchmark_accounts WHERE deleted_at IS NULL ORDER BY display_name'
            ).fetchall()
            accounts = [dict(r) for r in rows]
            for acc in accounts:
                vrows = cdb.execute('SELECT video_id, title FROM videos WHERE author_sec_uid=?', (acc['sec_uid'],)).fetchall()
                acc['video_ids'] = [v['video_id'] for v in vrows]
                acc['video_titles'] = {v['video_id']: v['title'] for v in vrows}
            cdb.close()
            return accounts
        except Exception:
            return []

    def learn_from_account(self, *, account_id: str | None = None, account_name: str | None = None) -> dict[str, Any]:
        accounts = self._query_benchmark_accounts()
        acc = None
        for a in accounts:
            if account_id and a['account_id'] == account_id:
                acc = a
                break
            if account_name and account_name.lower() in (a['display_name'] or '').lower():
                acc = a
                break
        if acc is None:
            raise LookupError('未找到对应的对标账号，请先在「对标账号」页确认账号存在。')

        vids = acc['video_ids']
        shot_durations: list[int] = []
        preprocessed_vids: list[str] = []
        learned_bodies: list[dict[str, Any]] = []
        learned_vids: list[str] = []

        if vids and self.reference_db.is_file():
            rdb = sqlite3.connect(self.reference_db)
            rdb.row_factory = sqlite3.Row
            marks = ','.join('?' * len(vids))
            runs = rdb.execute(
                f"SELECT run_id, video_id FROM av_analysis_runs WHERE video_id IN ({marks}) AND status='done' ORDER BY created_at DESC",
                vids,
            ).fetchall()
            latest_run_by_vid = {}
            for r in runs:
                latest_run_by_vid.setdefault(r['video_id'], r['run_id'])
            preprocessed_vids = list(latest_run_by_vid.keys())
            if latest_run_by_vid:
                rids = list(latest_run_by_vid.values())
                rmarks = ','.join('?' * len(rids))
                srows = rdb.execute(
                    f'SELECT start_ms, end_ms FROM av_shots WHERE run_id IN ({rmarks})',
                    rids,
                ).fetchall()
                for sr in srows:
                    dur = int(sr['end_ms'] or 0) - int(sr['start_ms'] or 0)
                    if 600 <= dur <= 20000:
                        shot_durations.append(dur)
            lruns = rdb.execute(
                f"SELECT r.learning_id, r.video_id, res.body FROM av_learning_runs r "
                f"JOIN av_learning_v2_results res ON res.learning_id=r.learning_id "
                f"WHERE r.video_id IN ({marks}) AND r.status='done' ORDER BY r.created_at DESC",
                vids,
            ).fetchall()
            for lr in lruns:
                if lr['video_id'] not in learned_vids:
                    learned_vids.append(lr['video_id'])
                    try:
                        learned_bodies.append(json.loads(lr['body']))
                    except Exception:
                        pass
            rdb.close()

        median_ms = int(statistics.median(shot_durations)) if shot_durations else 2600
        p25_ms = _percentile(shot_durations, 0.25) if shot_durations else 1800
        p75_ms = _percentile(shot_durations, 0.75) if shot_durations else 4500

        pick_target = max(2000, min(4200, int(round(median_ms * 1.0))))
        fold_target = max(3800, min(7500, int(round(p75_ms * 1.15))))
        pack_target = max(2800, min(5500, int(round(median_ms * 1.35))))
        rhythm = {
            'observed_shots': len(shot_durations),
            'median_shot_ms': median_ms,
            'p25_shot_ms': p25_ms,
            'p75_shot_ms': p75_ms,
            'pick_target_ms': pick_target,
            'pick_min_ms': max(1600, min(2200, p25_ms)),
            'pick_max_ms': max(4500, min(6500, pick_target + 2200)),
            'fold_target_ms': fold_target,
            'fold_min_ms': 2800,
            'fold_max_ms': max(6500, min(9500, fold_target + 2500)),
            'pack_target_ms': pack_target,
            'pack_min_ms': 2200,
            'pack_max_ms': max(5000, min(7500, pack_target + 2200)),
            'max_single_shot_ms': max(7500, min(10000, fold_target + 2500)),
        }
        patterns, summary, struct_hint = _extract_patterns_from_learning(learned_bodies)
        structure = {
            'default_layout': 'three_stage',
            'supports_interleave': bool(struct_hint.get('supports_interleave', True)),
            'interleave_group_size': 2,
            'opening_ratio': 0.10,
            'pick_ratio': 0.32,
            'fold_ratio': 0.44,
            'pack_ratio': 0.24,
        }
        audio = {
            'keep_original_speech': True,
            'bgm_enabled': True,
            'bgm_lufs': -25,
            'snap_to_speech_clause': True,
        }
        source_videos = [
            {'video_id': vid, 'title': acc['video_titles'].get(vid) or vid, 'learned': vid in learned_vids}
            for vid in preprocessed_vids[:12]
        ]
        tid = 'account-' + acc['account_id']
        with self.store.connect(True) as db:
            db.execute('''
                INSERT INTO editing_style_templates(
                  template_id, account_id, account_name, platform, sample_video_count, learned_video_count,
                  rhythm_json, structure_json, patterns_json, audio_json, summary, source_videos_json, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(template_id) DO UPDATE SET
                  account_name=excluded.account_name, sample_video_count=excluded.sample_video_count,
                  learned_video_count=excluded.learned_video_count, rhythm_json=excluded.rhythm_json,
                  structure_json=excluded.structure_json, patterns_json=excluded.patterns_json,
                  audio_json=excluded.audio_json, summary=excluded.summary,
                  source_videos_json=excluded.source_videos_json, updated_at=excluded.updated_at
            ''', (
                tid, acc['account_id'], acc['display_name'], acc['platform'] or 'xiaohongshu',
                len(preprocessed_vids), len(learned_vids),
                dumps(rhythm), dumps(structure), dumps(patterns), dumps(audio),
                summary, dumps(source_videos), now(),
            ))
        return self.get(tid) or {}

    def ensure_default_laisen(self) -> dict[str, Any] | None:
        with self.store.connect() as db:
            existing = db.execute("SELECT template_id FROM editing_style_templates WHERE account_name LIKE '%Laisen%' LIMIT 1").fetchone()
        if existing:
            return self.get(existing['template_id'])
        try:
            return self.learn_from_account(account_name=DEFAULT_LAISEN_ACCOUNT_NAME)
        except Exception:
            return None

    def list_templates(self) -> dict[str, Any]:
        self.ensure_default_laisen()
        with self.store.connect() as db:
            rows = db.execute('SELECT * FROM editing_style_templates ORDER BY learned_video_count DESC, updated_at DESC').fetchall()
        items = [self._row_to_dict(r) for r in rows]
        learnable = []
        for acc in self._query_benchmark_accounts():
            learnable.append({
                'account_id': acc['account_id'],
                'account_name': acc['display_name'],
                'platform': acc['platform'],
                'video_count': len(acc['video_ids']),
            })
        return {'items': items, 'learnable_accounts': learnable}
