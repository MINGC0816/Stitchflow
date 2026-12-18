"""Dynamic copywriting style learning & caching from benchmark accounts' oral transcripts."""

from __future__ import annotations

import hashlib
import json
import re
import threading
from datetime import datetime, timezone
from typing import Any

from app.analysis.analysis_store import stable_hash
from app.creation.creative_engine import parse_json

PLATFORM_LABELS = {
    'wechat_channels': '视频号',
    'douyin': '抖音',
    'xiaohongshu': '小红书',
    'bilibili': 'B站',
}

LEARN_SYSTEM_PROMPT = """你是一位顶级女装实体店短视频文案总监。你的任务是深度分析某个对标账号的一批真实视频口播原文，提炼出它可迁移的「文案风格画像」（供其他门店在不同客户人群、不同穿衣场景下复用这种写法）。

严格要求：
1. 只提炼可迁移的【人设口吻、开头钩子套路、叙事推进骨架、句式节奏与对比手法、收口风格、3种差异化切入角度】，严禁照搬该账号的店名、账号名、外地地标、具体金额数字或具体衣服颜色款式！
2. 所有总结必须忠实于提供的样本原文：如果样本以“第一视角配货/整理”为主就如实总结第一视角配货节奏；如果样本以“买手克制审美独白”为主就如实总结克制独白；如果样本以“熟客成交故事”为主就如实总结故事成交骨架；如果样本以“专业穿搭讲解”为主就如实总结专业干货节奏。
3. 严禁输出空泛套话（如“语言自然流畅、很有感染力”），必须给出具体可执行的写法特征与句式结构公式。
4. sample_phrases 中的参考句式模板必须做泛化脱敏（去掉任何品牌名、店名、账号名、具体价格、具体服装颜色款式、以及水洗/机洗/手洗等禁用词），只保留节奏骨架与表达范式。
5. 严格返回合法 JSON，不要输出 markdown 代码围栏或额外说明，字段结构如下：
{
  "tagline": "一句话精准概括该账号的文案风格定位（18-42字）",
  "persona": "讲述人设与说话口吻特征（40-90字，说明像谁在说话、情绪温度、是否推销、口语习惯）",
  "opening_hooks": [
    "开头钩子公式1（具体写清前2-3秒怎么切入）",
    "开头钩子公式2",
    "开头钩子公式3"
  ],
  "structure_steps": [
    "第1步：...",
    "第2步：...",
    "第3步：...",
    "第4步：...",
    "第5步：..."
  ],
  "rhythm_traits": "句式长短、停顿呼吸感、口语连接词、对比/转述手法及信息密度特征（60-130字）",
  "closing_style": "该账号典型的结尾收口方式与情绪落点（40-90字）",
  "style_rules_summary": "给写手直接执行的3-4条核心模仿要点（90-180字）",
  "sample_phrases": [
    "脱敏后的代表性节奏/表达句式模板1",
    "脱敏后的代表性节奏/表达句式模板2",
    "脱敏后的代表性节奏/表达句式模板3"
  ],
  "slot_roles": [
    {"role": "第1篇差异化切入角色名（10-22字）", "guidance": "按该账号风格写第1篇时的具体切入角度、推进重点与收尾方式（55-120字）"},
    {"role": "第2篇差异化切入角色名（10-22字）", "guidance": "按该账号风格写第2篇时的具体切入角度、推进重点与收尾方式（55-120字）"},
    {"role": "第3篇差异化切入角色名（10-22字）", "guidance": "按该账号风格写第3篇时的具体切入角度、推进重点与收尾方式（55-120字）"}
  ]
}"""


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _clean_text(text: str) -> str:
    return re.sub(r'\s+', ' ', str(text or '')).strip()


def _norm_str_list(items: Any, *, limit: int = 6) -> list[str]:
    if not isinstance(items, list):
        return []
    out: list[str] = []
    for item in items:
        s = _clean_text(item)
        if s and s not in out:
            out.append(s)
        if len(out) >= limit:
            break
    return out


def _norm_slot_roles(items: Any) -> list[dict[str, str]]:
    if not isinstance(items, list):
        return []
    out: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        role = _clean_text(item.get('role'))
        guidance = _clean_text(item.get('guidance'))
        if role and guidance:
            out.append({'role': role[:48], 'guidance': guidance[:260]})
        if len(out) >= 3:
            break
    return out


def _validate_profile(raw: Any, display_name: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError('风格学习输出格式无效。')
    tagline = _clean_text(raw.get('tagline'))[:90]
    persona = _clean_text(raw.get('persona'))[:220]
    hooks = _norm_str_list(raw.get('opening_hooks'), limit=5)
    steps = _norm_str_list(raw.get('structure_steps'), limit=7)
    rhythm = _clean_text(raw.get('rhythm_traits'))[:280]
    closing = _clean_text(raw.get('closing_style'))[:220]
    summary = _clean_text(raw.get('style_rules_summary'))[:360]
    samples = _norm_str_list(raw.get('sample_phrases'), limit=5)
    slot_roles = _norm_slot_roles(raw.get('slot_roles'))
    if not tagline or not persona or not steps:
        raise ValueError(f'账号「{display_name}」风格提炼缺少核心字段，请重试。')
    return {
        'tagline': tagline,
        'persona': persona,
        'opening_hooks': hooks,
        'structure_steps': steps,
        'rhythm_traits': rhythm,
        'closing_style': closing,
        'style_rules_summary': summary,
        'sample_phrases': samples,
        'slot_roles': slot_roles,
    }


class AccountStyleProfileService:
    """Manages benchmark-account style profiles backed by SQLite + collections.db."""

    def __init__(self, store, registry, llm=None):
        self.store = store
        self.registry = registry
        self.llm = llm
        self._locks_guard = threading.Lock()
        self._account_locks: dict[str, threading.Lock] = {}
        self._ensure_schema()

    def _lock_for(self, account_id: str) -> threading.Lock:
        with self._locks_guard:
            lock = self._account_locks.get(account_id)
            if lock is None:
                lock = threading.Lock()
                self._account_locks[account_id] = lock
            return lock

    def _ensure_schema(self):
        with self.store.connect(write=True) as db:
            db.execute(
                '''CREATE TABLE IF NOT EXISTS benchmark_account_style_profiles (
                    account_id TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL DEFAULT '',
                    author_name TEXT NOT NULL DEFAULT '',
                    platform TEXT NOT NULL DEFAULT '',
                    group_name TEXT NOT NULL DEFAULT '',
                    transcript_count INTEGER NOT NULL DEFAULT 0,
                    sample_count INTEGER NOT NULL DEFAULT 0,
                    transcript_fingerprint TEXT NOT NULL DEFAULT '',
                    profile_json TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'ready',
                    error_message TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT ''
                )'''
            )

    def _load_cached_map(self) -> dict[str, dict[str, Any]]:
        with self.store.connect() as db:
            rows = db.execute('SELECT * FROM benchmark_account_style_profiles').fetchall()
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            item = dict(r)
            try:
                item['profile'] = json.loads(item.get('profile_json') or '{}')
            except Exception:
                item['profile'] = {}
            out[item['account_id']] = item
        return out

    def _raw_accounts_with_transcripts(self) -> list[dict[str, Any]]:
        with self.registry.connect() as db:
            accounts = [
                dict(r)
                for r in db.execute(
                    '''SELECT account_id, sec_uid, display_name, platform, group_name, status, updated_at
                       FROM benchmark_accounts
                       WHERE deleted_at IS NULL
                       ORDER BY updated_at DESC, account_id ASC'''
                ).fetchall()
            ]
            videos = [
                dict(r)
                for r in db.execute(
                    '''SELECT v.video_id, v.title, v.author, v.author_sec_uid, v.platform, v.published_at,
                              COALESCE(NULLIF(TRIM(t.corrected_text), ''), TRIM(t.raw_text), '') AS transcript_text
                       FROM videos v
                       LEFT JOIN transcripts t ON t.video_id = v.video_id'''
                ).fetchall()
            ]
            metrics: dict[str, dict[str, int]] = {}
            try:
                for r in db.execute(
                    '''SELECT m.video_id, m.likes, m.favorites, m.shares
                       FROM video_metrics m
                       WHERE m.rowid = (
                           SELECT m2.rowid FROM video_metrics m2
                           WHERE m2.video_id = m.video_id
                           ORDER BY m2.captured_at DESC, m2.rowid DESC LIMIT 1
                       )'''
                ).fetchall():
                    metrics[r['video_id']] = {
                        'likes': int(r['likes'] or 0),
                        'favorites': int(r['favorites'] or 0),
                        'shares': int(r['shares'] or 0),
                    }
            except Exception:
                metrics = {}

        by_sec: dict[str, list[dict[str, Any]]] = {}
        by_name_plat: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for v in videos:
            v['metrics'] = metrics.get(v['video_id'], {'likes': 0, 'favorites': 0, 'shares': 0})
            sec = str(v.get('author_sec_uid') or '').strip()
            if sec:
                by_sec.setdefault(sec, []).append(v)
            by_name_plat.setdefault((str(v.get('author') or '').strip(), str(v.get('platform') or '').strip()), []).append(v)

        result: list[dict[str, Any]] = []
        for acc in accounts:
            sec = str(acc.get('sec_uid') or '').strip()
            disp = str(acc.get('display_name') or '').strip()
            plat = str(acc.get('platform') or '').strip()
            matched = by_sec.get(sec) if sec else None
            if not matched:
                matched = by_name_plat.get((disp, plat), [])
            author_counts: dict[str, int] = {}
            transcripts: list[dict[str, Any]] = []
            seen_txt: set[str] = set()
            for v in matched:
                a_str = str(v.get('author') or '').strip()
                if a_str:
                    author_counts[a_str] = author_counts.get(a_str, 0) + 1
                txt = _clean_text(v.get('transcript_text'))
                if len(txt) >= 30:
                    key = re.sub(r'\W+', '', txt)
                    if key and key not in seen_txt:
                        seen_txt.add(key)
                        transcripts.append({
                            'video_id': v['video_id'],
                            'title': str(v.get('title') or '').strip(),
                            'author': a_str or disp,
                            'content': txt,
                            'metrics': v['metrics'],
                            'published_at': str(v.get('published_at') or ''),
                        })
            author_name = max(author_counts, key=author_counts.get) if author_counts else disp
            fp_src = '|'.join(sorted(f"{t['video_id']}:{len(t['content'])}" for t in transcripts))
            fp = hashlib.sha256(fp_src.encode('utf-8')).hexdigest()[:16] if transcripts else ''
            result.append({
                'account_id': acc['account_id'],
                'display_name': disp or author_name,
                'author_name': author_name,
                'platform': plat,
                'platform_label': PLATFORM_LABELS.get(plat, plat or '其他'),
                'group_name': str(acc.get('group_name') or '').strip(),
                'video_count': len(matched),
                'transcript_count': len(transcripts),
                'transcript_fingerprint': fp,
                'transcripts': transcripts,
            })

        result.sort(key=lambda x: (-x['transcript_count'], -x['video_count'], x['display_name']))
        return result

    def _public_account_entry(self, acc: dict[str, Any], cached: dict[str, Any] | None) -> dict[str, Any]:
        prof = (
            cached.get('profile')
            if cached and cached.get('status') == 'ready' and isinstance(cached.get('profile'), dict) and cached['profile'].get('tagline')
            else None
        )
        learned = bool(prof)
        stale = bool(
            learned
            and cached.get('transcript_fingerprint')
            and acc['transcript_fingerprint']
            and cached['transcript_fingerprint'] != acc['transcript_fingerprint']
        )
        return {
            'account_id': acc['account_id'],
            'display_name': acc['display_name'],
            'author_name': acc['author_name'],
            'platform': acc['platform'],
            'platform_label': acc['platform_label'],
            'group_name': acc['group_name'],
            'video_count': acc['video_count'],
            'transcript_count': acc['transcript_count'],
            'can_learn': acc['transcript_count'] > 0,
            'learned': learned,
            'stale': stale,
            'status': (cached.get('status') if cached else ('unlearned' if acc['transcript_count'] > 0 else 'no_transcript')),
            'error_message': (cached.get('error_message') or '') if cached else '',
            'learned_transcript_count': int(cached.get('transcript_count') or 0) if cached else 0,
            'sample_count': int(cached.get('sample_count') or 0) if cached else 0,
            'updated_at': (cached.get('updated_at') or '') if cached else '',
            'profile': prof,
        }

    def list_accounts(self) -> list[dict[str, Any]]:
        cached_map = self._load_cached_map()
        raw = self._raw_accounts_with_transcripts()
        return [self._public_account_entry(acc, cached_map.get(acc['account_id'])) for acc in raw]

    def get_accounts(self, account_ids: list[str]) -> list[dict[str, Any]]:
        wanted = [str(aid).strip() for aid in (account_ids or []) if str(aid).strip()]
        if not wanted:
            return []
        by_id = {item['account_id']: item for item in self.list_accounts()}
        return [by_id[aid] for aid in wanted if aid in by_id]

    def _select_samples(self, transcripts: list[dict[str, Any]], max_samples: int = 16) -> list[dict[str, Any]]:
        def eng(t: dict[str, Any]) -> int:
            m = t.get('metrics') or {}
            return int(m.get('likes') or 0) + int(m.get('favorites') or 0) * 3 + int(m.get('shares') or 0) * 5

        substantial = [t for t in transcripts if len(t['content']) >= 65]
        pool = substantial if len(substantial) >= 4 else transcripts
        ranked = sorted(pool, key=lambda t: (-eng(t), -min(len(t['content']), 600), t['video_id']))
        selected = ranked[:max_samples]
        if len(ranked) > max_samples and all(eng(t) == 0 for t in selected):
            step = len(ranked) / max_samples
            selected = [ranked[min(len(ranked) - 1, int(i * step))] for i in range(max_samples)]
        return selected

    def learn_account(self, account_id: str, *, llm=None, force: bool = False) -> dict[str, Any]:
        aid = str(account_id or '').strip()
        if not aid:
            raise ValueError('对标账号标识无效。')
        with self._lock_for(aid):
            raw_map = {a['account_id']: a for a in self._raw_accounts_with_transcripts()}
            acc = raw_map.get(aid)
            if not acc:
                raise LookupError('未找到对应的对标账号。')
            if acc['transcript_count'] == 0:
                raise ValueError(f"对标账号「{acc['display_name']}」暂无可用口播文案，请先在视频素材/口播文案中转写后再学习。")

            cached = self._load_cached_map().get(aid)
            if (
                not force
                and cached
                and cached.get('status') == 'ready'
                and isinstance(cached.get('profile'), dict)
                and cached['profile'].get('tagline')
                and cached.get('transcript_fingerprint') == acc['transcript_fingerprint']
            ):
                return self._public_account_entry(acc, cached)

            provider = llm or self.llm
            if provider is None:
                raise RuntimeError('未配置大模型服务，无法学习对标账号风格。')
            chat_client = getattr(provider, 'llm', provider)

            samples = self._select_samples(acc['transcripts'], max_samples=16)
            payload = {
                'account_name': acc['display_name'],
                'platform': acc['platform_label'],
                'group_name': acc['group_name'],
                'total_transcripts': acc['transcript_count'],
                'sample_count': len(samples),
                'oral_script_samples': [
                    {
                        'index': idx + 1,
                        'title': s['title'][:60],
                        'likes': s['metrics'].get('likes', 0),
                        'favorites': s['metrics'].get('favorites', 0),
                        'shares': s['metrics'].get('shares', 0),
                        'content': s['content'][:550],
                    }
                    for idx, s in enumerate(samples)
                ],
            }
            messages = [
                {'role': 'system', 'content': LEARN_SYSTEM_PROMPT},
                {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)},
            ]
            try:
                raw_out = chat_client.chat(messages, token_limit=3000)
                parsed = parse_json(raw_out)
                profile = _validate_profile(parsed, acc['display_name'])
            except Exception as err:
                ts = _utc_now()
                with self.store.connect(write=True) as db:
                    db.execute(
                        '''INSERT INTO benchmark_account_style_profiles
                           (account_id, display_name, author_name, platform, group_name,
                            transcript_count, sample_count, transcript_fingerprint,
                            profile_json, status, error_message, updated_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(account_id) DO UPDATE SET
                             display_name=excluded.display_name,
                             author_name=excluded.author_name,
                             platform=excluded.platform,
                             group_name=excluded.group_name,
                             status=CASE WHEN benchmark_account_style_profiles.profile_json != '{}' THEN benchmark_account_style_profiles.status ELSE 'failed' END,
                             error_message=excluded.error_message,
                             updated_at=excluded.updated_at''',
                        (
                            aid, acc['display_name'], acc['author_name'], acc['platform'], acc['group_name'],
                            acc['transcript_count'], len(samples), acc['transcript_fingerprint'],
                            '{}', 'failed', str(err)[:400], ts,
                        ),
                    )
                raise

            ts = _utc_now()
            with self.store.connect(write=True) as db:
                db.execute(
                    '''INSERT INTO benchmark_account_style_profiles
                       (account_id, display_name, author_name, platform, group_name,
                        transcript_count, sample_count, transcript_fingerprint,
                        profile_json, status, error_message, updated_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(account_id) DO UPDATE SET
                         display_name=excluded.display_name,
                         author_name=excluded.author_name,
                         platform=excluded.platform,
                         group_name=excluded.group_name,
                         transcript_count=excluded.transcript_count,
                         sample_count=excluded.sample_count,
                         transcript_fingerprint=excluded.transcript_fingerprint,
                         profile_json=excluded.profile_json,
                         status='ready',
                         error_message='',
                         updated_at=excluded.updated_at''',
                    (
                        aid, acc['display_name'], acc['author_name'], acc['platform'], acc['group_name'],
                        acc['transcript_count'], len(samples), acc['transcript_fingerprint'],
                        json.dumps(profile, ensure_ascii=False), 'ready', '', ts,
                    ),
                )
            fresh_cached = self._load_cached_map().get(aid)
            return self._public_account_entry(acc, fresh_cached)

    def ensure_learned(self, account_ids: list[str], *, llm=None) -> list[dict[str, Any]]:
        """Return ready style entries for selected accounts, auto-learning unlearned ones on demand."""
        wanted = [str(aid).strip() for aid in (account_ids or []) if str(aid).strip()]
        if not wanted:
            return []
        out: list[dict[str, Any]] = []
        cached_map = self._load_cached_map()
        raw_map = {a['account_id']: a for a in self._raw_accounts_with_transcripts()}
        for aid in wanted:
            acc = raw_map.get(aid)
            if not acc:
                continue
            cached = cached_map.get(aid)
            entry = self._public_account_entry(acc, cached)
            if not entry['learned'] and acc['transcript_count'] > 0 and (llm or self.llm) is not None:
                entry = self.learn_account(aid, llm=llm, force=False)
            out.append(entry)
        return out

    def supplement_cases(self, account_ids: list[str], existing_rows: list[dict[str, Any]], *, min_per_author: int = 12) -> list[dict[str, Any]]:
        """Supplement retrieval pool with raw transcripts for selected accounts that have few analyzed cases."""
        wanted = [str(aid).strip() for aid in (account_ids or []) if str(aid).strip()]
        if not wanted:
            return existing_rows
        raw_map = {a['account_id']: a for a in self._raw_accounts_with_transcripts()}
        existing_vids = {r.get('video_id') for r in existing_rows if r.get('video_id')}
        existing_by_author: dict[str, int] = {}
        for r in existing_rows:
            a = str(r.get('author') or '').strip()
            if a:
                existing_by_author[a] = existing_by_author.get(a, 0) + 1

        extras: list[dict[str, Any]] = []
        for aid in wanted:
            acc = raw_map.get(aid)
            if not acc or not acc['transcripts']:
                continue
            author = acc['author_name']
            have = existing_by_author.get(author, 0)
            if have >= min_per_author:
                continue
            need = max(0, min_per_author - have)
            samples = self._select_samples(acc['transcripts'], max_samples=max(need + 6, 16))
            added_here = 0
            for t in samples:
                if t['video_id'] in existing_vids or len(t['content']) < 55:
                    continue
                existing_vids.add(t['video_id'])
                extras.append({
                    'document_id': 'transcript_' + t['video_id'],
                    'source_id': 'T' + stable_hash(t['video_id'])[:24],
                    'video_id': t['video_id'],
                    'title': t['title'] or f"{acc['display_name']} 口播样本",
                    'content': t['content'],
                    'author': author,
                    'metrics': t['metrics'],
                    'content_types': ['对标口播样本'],
                    'signals': {},
                    'audience_profiles': [],
                    'recommended_audience': [],
                    'sequence': [],
                    'classification_gaps': [],
                    'projection_evidence': [],
                    'expression_spans': [],
                    'enum_evidence': [],
                    'field_evidence': [],
                    'enum_ids': {},
                    'revision': stable_hash([t['video_id'], len(t['content'])]),
                    'template_id': 'transcript_direct',
                    'template_name': '对标口播样本',
                })
                added_here += 1
                if added_here >= need:
                    break
        return [*existing_rows, *extras] if extras else existing_rows
