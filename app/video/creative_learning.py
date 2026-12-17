"""Use production visual runs, published vectors and full benchmark AV learnings in library 2."""
import hashlib
import json
import logging
import re
import threading
from collections import defaultdict

import numpy as np

from app.production.material_catalog import overlay
from app.shared.embedding_v2 import model_identity
from app.video import creative_moments

log = logging.getLogger(__name__)
planning = None
queue_lock = threading.Lock()
errors = {}
pending = set()

_enrich_lock = threading.Lock()
_enrich_cache = {}
_profile_lock = threading.Lock()
_profile_cache = {'stamp': None, 'data': None}


def states(rows):
    hashes = {r['hash'] for r in rows if r.get('hash')}
    runs = {}
    if not planning or not hashes:
        return runs
    placeholders = ','.join('?' for _ in hashes)
    with planning.store.connect() as db:
        for record in db.execute(
            f"""SELECT id,asset_id,fingerprint,status,stage,error,created_at,updated_at
                FROM production_visual_runs
                WHERE version='v2.0.raw' AND fingerprint IN ({placeholders})
                ORDER BY (status='done') DESC,created_at DESC,rowid DESC""",
            tuple(hashes),
        ):
            runs.setdefault(record['fingerprint'], dict(record))
    return runs


def retry_gateway_timeout(run_id, row, store, register):
    """Retry only an explicitly retryable gateway timeout, once per submission."""
    try:
        if planning.raw.get(run_id)['status'] != 'failed':
            return
        calls = planning.raw.root / run_id / 'calls'
        latest = max(calls.glob('*.json'), key=lambda p: p.stat().st_mtime_ns, default=None)
        if not latest:
            return
        response = json.loads(latest.read_text()).get('response') or {}
        if response.get('status') != 524 or response.get('retryable') is not True:
            return

        def resume():
            if states([row]).get(row['hash'], {}).get('id') == run_id:
                schedule(store, [row], register, retry=True, auto_retry=False)

        timer = threading.Timer(max(120, int(response.get('retry_after', 120))), resume)
        timer.daemon = True
        timer.start()
    except Exception:
        log.exception('Cannot schedule retry for %s', run_id)


def schedule(store, rows, register, retry=False, auto_retry=True):
    if not planning:
        return
    runs = states(rows)
    with queue_lock:
        todo = []
        for row in rows:
            digest = row.get('hash')
            if not digest or digest in pending:
                continue
            status = runs.get(digest, {}).get('status')
            if status in ('done', 'running', 'queued', 'index_pending'):
                continue
            if not retry and (status in ('failed', 'index_failed') or digest in errors):
                continue
            todo.append(row)
            pending.add(digest)

    def submit():
        for row in todo:
            digest = row['hash']
            try:
                asset_id = register(store, row)
                job = runs.get(digest, {})
                if job.get('status') == 'index_failed':
                    planning.raw.v2.retry_index(job['id'])
                else:
                    queued = planning.raw.enqueue(
                        asset_id, force=False, use_references=True,
                        enabled_indexes=('raw_usage', 'raw_visual'),
                    )
                    rid = queued['analysis_id']
                    future = planning.raw.futures.get(rid)
                    if auto_retry and future:
                        future.add_done_callback(lambda _, r=row, i=rid: retry_gateway_timeout(i, r, store, register))
                errors.pop(digest, None)
            except Exception:
                log.exception('Cannot enqueue creative asset %s', row['id'])
                errors[digest] = '提交失败，请检查模型及音画索引后重试'
            finally:
                with queue_lock:
                    pending.discard(digest)

    if todo:
        threading.Thread(target=submit, daemon=True, name='creative-learning').start()


def benchmark_profiles():
    """Load real benchmark account profiles, shot rhythms and overall analyses from reference_av."""
    empty = dict(accounts=[], by_video={}, by_account={})
    if not planning or not getattr(planning, 'reference', None):
        return empty
    ref = planning.reference
    try:
        with ref.store.db() as db:
            stamp_row = db.execute(
                "SELECT COUNT(*), COALESCE(MAX(updated_at),'') FROM av_learning_runs WHERE status='done'"
            ).fetchone()
            stamp = (stamp_row[0], stamp_row[1])
            with _profile_lock:
                if _profile_cache['stamp'] == stamp and _profile_cache['data'] is not None:
                    return _profile_cache['data']
            rows = db.execute(
                """SELECT r.learning_id, r.preprocess_id, r.video_id, s.body AS snap, l.body AS learn
                   FROM av_learning_runs r
                   LEFT JOIN av_source_snapshots s ON s.run_id = r.preprocess_id
                   LEFT JOIN av_learning_v2_results l ON l.learning_id = r.learning_id
                   WHERE r.status='done'
                   ORDER BY r.created_at DESC, r.rowid DESC"""
            ).fetchall()
            shot_rows = db.execute(
                "SELECT run_id, start_ms, end_ms FROM av_shots ORDER BY run_id, start_ms"
            ).fetchall()
    except Exception:
        log.exception('Failed to load benchmark profiles')
        return empty

    shots_by_run = defaultdict(list)
    for sr in shot_rows:
        dur = (sr['end_ms'] - sr['start_ms']) / 1000.0
        if dur >= .35:
            shots_by_run[sr['run_id']].append(dur)

    by_video = {}
    acc_videos = defaultdict(list)
    acc_shots = defaultdict(list)
    acc_cases = defaultdict(int)
    acc_rhythms = defaultdict(list)
    acc_orgs = defaultdict(list)

    for r in rows:
        vid = r['video_id']
        if vid in by_video:
            continue
        snap = json.loads(r['snap']) if r['snap'] else {}
        src = snap.get('source') or {}
        author = (src.get('author') or '对标账号').strip()
        title = (src.get('title') or '').strip()
        learn = json.loads(r['learn']) if r['learn'] else {}
        overall = learn.get('overall_analysis') or {}
        cases = [c for c in (learn.get('cases') or []) if c.get('review_status') in ('candidate', 'verified')]
        durs = shots_by_run.get(r['preprocess_id'], [])
        total_s = round(sum(durs), 1) if durs else 0.0
        med_s = round(float(np.median(durs)), 2) if durs else 0.0
        info = dict(
            video_id=vid,
            learning_id=r['learning_id'],
            author=author,
            title=title,
            case_count=len(cases),
            shot_count=len(durs),
            total_s=total_s,
            median_shot_s=med_s,
            overall_intent=overall.get('overall_intent', ''),
            visual_strategy=overall.get('visual_strategy', ''),
            shot_organization=overall.get('shot_organization', ''),
            visual_rhythm=overall.get('visual_rhythm', ''),
        )
        by_video[vid] = info
        acc_videos[author].append(info)
        acc_cases[author] += len(cases)
        # Collect cut-shot durations from multi-shot videos (>=3 cuts) for real editing cadence.
        if len(durs) >= 3:
            acc_shots[author].extend(durs)
        if info['visual_rhythm']:
            acc_rhythms[author].append(info['visual_rhythm'])
        if info['shot_organization']:
            acc_orgs[author].append(info['shot_organization'])

    accounts = []
    by_account = {}
    for author, vids in sorted(acc_videos.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        sdurs = acc_shots.get(author, [])
        if sdurs:
            arr = np.asarray(sdurs, dtype=float)
            med = float(np.median(arr))
            p25 = float(np.percentile(arr, 25))
            p75 = float(np.percentile(arr, 75))
        else:
            med, p25, p75 = 2.8, 2.0, 4.0
        # Derive human-like shot rhythm targets bounded to comfortable short-video editing ranges.
        target_s = round(max(2.0, min(4.2, med if med <= 4.5 else 3.6)), 2)
        min_s = round(max(1.5, min(target_s - .5, p25)), 2)
        max_s = round(min(5.6, max(target_s + 1.4, min(p75, 5.4))), 2)
        totals = [v['total_s'] for v in vids if v['total_s'] > 0]
        avg_total = round(sum(totals) / len(totals), 1) if totals else 45.0
        brisk = target_s <= 2.9
        if target_s <= 2.3:
            style_label = '快节奏多切镜'
        elif target_s <= 3.1:
            style_label = '轻快紧凑切镜'
        else:
            style_label = '稳重过程叙事'
        profile = dict(
            author=author,
            video_count=len(vids),
            case_count=acc_cases[author],
            avg_total_s=avg_total,
            median_shot_s=round(med, 2),
            target_shot_s=target_s,
            min_shot_s=min_s,
            max_shot_s=max_s,
            brisk_actions=brisk,
            style_label=style_label,
            summary=f'{author}（{len(vids)} 条学习 / {acc_cases[author]} 条经验 · {style_label}，单镜约 {min_s:.1f}～{max_s:.1f} 秒）',
            sample_rhythm=(acc_rhythms[author][0][:160] if acc_rhythms[author] else ''),
            sample_org=(acc_orgs[author][0][:160] if acc_orgs[author] else ''),
        )
        accounts.append(profile)
        by_account[author] = profile

    data = dict(accounts=accounts, by_video=by_video, by_account=by_account)
    with _profile_lock:
        _profile_cache['stamp'] = stamp
        _profile_cache['data'] = data
    return data


def enrich(rows, cache):
    if not planning or not rows:
        return
    runs = states(rows)
    clips = defaultdict(list)
    review_hashes = defaultdict(list)
    active = {job['id']: digest for digest, job in runs.items() if job['status'] == 'done'}
    if active:
        placeholders = ','.join('?' for _ in active)
        with planning.store.connect() as db:
            for r in db.execute(
                f"""SELECT c.analysis_id,c.clip_id,c.body,m.body AS review
                    FROM production_visual_clips c LEFT JOIN material_clip_reviews m
                    ON c.analysis_id=m.analysis_id AND c.clip_id=m.clip_id
                    WHERE c.analysis_id IN ({placeholders})""",
                tuple(active.keys()),
            ):
                digest = active.get(r['analysis_id'])
                if not digest:
                    continue
                review_hashes[digest].append((r['clip_id'], r['review'] or ''))
                clip = overlay(json.loads(r['body']), json.loads(r['review']) if r['review'] else None)
                if not clip:
                    continue
                uses = [
                    dict(
                        id=u['use_id'],
                        text=u['content'],
                        experience_ids=u.get('experience_ids', []),
                        edit=u.get('editing_method', ''),
                    )
                    for u in clip.get('suitable_contents', [])
                ]
                clips[digest].append(
                    dict(
                        id=clip['clip_id'],
                        start=clip['start_ms'] / 1000,
                        end=clip['end_ms'] / 1000,
                        visual=clip['visual_content'],
                        uses=uses,
                        approved=bool(r['review']),
                    )
                )

    terms = (
        '陈列|橱窗|店内|试穿|衣架|挂衣|环境|货架|镜子|走动|逛店',
        '展示|展开|提起|平铺|拖动|拉开|提住|上移|面料|细节|质感|版型|翻看|领口|袖口|上身|试穿|穿搭',
        '熨烫|蒸汽|挂烫|喷头|整理',
        '折叠|叠衣|收折|整理|压平|装入|封口|袋口|装袋|入袋|打包|套袋',
        '收银|扫码|付款|现金|核对|条码|结账|支付|交接|装袋|入袋',
        '走出|离店|推门|迈过|提袋|出门|告别|离开',
    )

    for row in rows:
        digest = row.get('hash')
        if not digest:
            continue
        job = runs.get(digest, {})
        row['learning'] = dict(
            status=job.get('status', 'waiting'),
            run_id=job.get('id'),
            stage=job.get('stage', '等待视觉分析'),
            error=job.get('error') or '',
            created_at=job.get('created_at') or '',
            updated_at=job.get('updated_at') or '',
            clips=clips[digest],
        )
        if digest in errors:
            row['learning'].update(status='failed', stage=errors[digest], error=errors[digest])
        if not clips[digest] or row['manual'] or row.get('custom_moments'):
            continue

        rev_sig = hashlib.sha256(
            json.dumps(review_hashes.get(digest, []), sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()[:16]
        base_moments = row.get('moments', [])
        base_sig = hashlib.sha256(
            json.dumps([(m['start'], m['end'], m.get('verified', False)) for m in base_moments]).encode()
        ).hexdigest()[:12]
        ckey = (row['id'], job.get('id'), rev_sig, base_sig, row['stage'], tuple(row.get('labels') or ()))

        with _enrich_lock:
            cached_windows = _enrich_cache.get(ckey)

        if cached_windows is None:
            all_clips = clips[digest]
            # Drop whole-file synopsis clips when finer time-specific sub-clips exist.
            finer = [
                c for c in all_clips
                if not (
                    row['duration'] > 25
                    and (c['end'] - c['start']) > .70 * row['duration']
                    and any((o['end'] - o['start']) < .55 * (c['end'] - c['start']) for o in all_clips)
                )
            ]
            passive_fold_re = re.compile(r'粘毛滚筒|滚筒|三叠布局|分开摆好|完成布局|摆着.{0,8}叠好|移位摆正|推至前方|保持单独成叠|整理结果')
            active_fold_re = re.compile(r'折入|对折|收袖|折起|折短|折回|翻折|折叠|叠衣|分段折')
            segments = []
            for clip in finer:
                vis = clip['visual']
                if row['stage'] == 3 and passive_fold_re.search(vis) and not active_fold_re.search(vis):
                    continue
                tags = list(dict.fromkeys(re.findall(terms[row['stage']], vis)))
                if not tags:
                    use_text = ' '.join(u['text'] for u in clip['uses'])
                    tags = list(dict.fromkeys(re.findall(terms[row['stage']], use_text)))
                if not tags and row['duration'] <= 15 and clip['end'] - clip['start'] >= 1.2:
                    tags = ['画面片段']
                if tags:
                    segments.append(
                        dict(
                            start=clip['start'],
                            end=clip['end'],
                            tags=tags,
                            verified=clip['approved'],
                            clip_id=clip['id'],
                            visual=vis,
                        )
                    )
            path = cache / (digest + '.motion1.json')
            ai_windows = []
            if segments and path.exists():
                try:
                    raw_motion = path.read_text(encoding="utf-8").strip()
                    motion_data = json.loads(raw_motion) if raw_motion else None
                except Exception:
                    motion_data = None
                    path.unlink(missing_ok=True)
                if motion_data is not None:
                    ai_windows = creative_moments.select_windows(
                        motion_data,
                        row['duration'],
                        row['stage'],
                        segments,
                        max_windows=12,
                    )
            # Merge hand-verified windows with non-overlapping AI-understood windows so long clips stay rich.
            merged = []
            verified_base = [dict(w) for w in base_moments if w.get('verified')]
            for w in verified_base:
                w.setdefault('safe_start', w['start'])
                w.setdefault('safe_end', w['end'])
                merged.append(w)
            for w in ai_windows:
                if any(min(w['end'], m['end']) - max(w['start'], m['start']) >= .35 for m in merged):
                    for m in merged:
                        if min(w['end'], m['end']) - max(w['start'], m['start']) >= .35:
                            m.setdefault('visual', w.get('visual', ''))
                            m.setdefault('clip_id', w.get('clip_id', ''))
                            if w.get('safe_start') is not None:
                                m['safe_start'] = min(m.get('safe_start', m['start']), w['safe_start'])
                                m['safe_end'] = max(m.get('safe_end', m['end']), w['safe_end'])
                    continue
                w['tags'] = list(dict.fromkeys([*w['tags'], *row['labels']]))
                merged.append(w)
            if not merged:
                merged = [dict(w) for w in base_moments]
            cached_windows = merged
            with _enrich_lock:
                if len(_enrich_cache) > 2000:
                    _enrich_cache.clear()
                _enrich_cache[ckey] = cached_windows

        if cached_windows:
            row.update(moments=[dict(w) for w in cached_windows], ready=not row['disabled'])
            row.pop('warning', None)


def published_vectors(index, config, run_ids):
    vectors = {}
    versions = {}
    clean_ids = [rid for rid in run_ids if rid]
    with index.db() as db:
        db.execute('BEGIN')
        for kind in ('raw_visual', 'raw_usage'):
            generation = db.execute(
                """SELECT g.* FROM vector_active a JOIN vector_generations g
                   ON g.generation_id=a.generation_id WHERE a.kind=?""",
                (kind,),
            ).fetchone()
            if not generation or generation['provider_model_id'] != model_identity(config):
                raise ValueError('素材向量与当前模型不匹配')
            versions[kind] = generation['generation_id']
            if not clean_ids:
                continue
            placeholders = ','.join('?' for _ in clean_ids)
            for doc in db.execute(
                f"""SELECT source_run_id,document_id,vector FROM vector_documents
                    WHERE generation_id=? AND source_run_id IN ({placeholders})""",
                (generation['generation_id'], *clean_ids),
            ):
                vectors[doc['document_id']] = np.frombuffer(doc['vector'], dtype='<f4')
    return vectors, versions


def recall_benchmark_methods(retrieval, snapshot, query_texts, profiles, benchmark_account='', limit_total=18):
    """Recall top benchmark AV methods fairly across all beats from active reference_visual vectors."""
    index = retrieval.index
    config = snapshot['embedding_model']
    with index.db() as db:
        docs = db.execute(
            """SELECT document_id, source_run_id, asset_or_video_id, metadata, vector
               FROM vector_documents WHERE generation_id=?""",
            (snapshot['generation_id'],),
        ).fetchall()
    if not docs:
        return [], []

    by_video = profiles['by_video']
    filtered = []
    for d in docs:
        meta = json.loads(d['metadata']) if d['metadata'] else {}
        vid = meta.get('video_id') or d['asset_or_video_id']
        vinfo = by_video.get(vid, {})
        author = vinfo.get('author') or meta.get('author') or ''
        if benchmark_account and author != benchmark_account:
            continue
        filtered.append((d['document_id'], meta, author, vinfo, np.frombuffer(d['vector'], dtype='<f4')))
    if not filtered:
        return [], []

    q_vecs = retrieval.client.embed([q[:1200] for q in query_texts], query=True, snapshot=config)
    mat = np.stack([item[4] for item in filtered], axis=0)
    sims = q_vecs @ mat.T  # shape (Q, N)
    max_sims = sims.max(axis=0)

    # Fair round-robin selection across beats so opening, outfit, AND closing beats all get benchmark methods.
    per_beat_orders = [np.argsort(-sims[qi]) for qi in range(len(query_texts))]
    picked_idxs = []
    seen_idxs = set()
    per_video_cap = defaultdict(int)
    for rank in range(min(10, len(filtered))):
        for order in per_beat_orders:
            idx = int(order[rank])
            if idx in seen_idxs:
                continue
            vid = filtered[idx][1].get('video_id', '')
            if per_video_cap[vid] >= 3:
                continue
            seen_idxs.add(idx)
            per_video_cap[vid] += 1
            picked_idxs.append(idx)
            if len(picked_idxs) >= limit_total:
                break
        if len(picked_idxs) >= limit_total:
            break

    video_scores = defaultdict(float)
    for idx in np.argsort(-max_sims)[:40]:
        vid = filtered[int(idx)][1].get('video_id', '')
        video_scores[vid] = max(video_scores[vid], float(max_sims[int(idx)]))

    methods = []
    for idx in picked_idxs:
        doc_id, meta, author, vinfo, _ = filtered[idx]
        sc = float(max_sims[idx])
        vid = meta.get('video_id', '')
        methods.append(
            dict(
                id=meta.get('global_id', doc_id),
                global_id=meta.get('global_id', doc_id),
                video_id=vid,
                author=author or vid,
                video_title=vinfo.get('title', ''),
                name=meta.get('experience_name', ''),
                experience_name=meta.get('experience_name', ''),
                target_expression=meta.get('target_expression', ''),
                method=meta.get('visual_method', ''),
                visual_method=meta.get('visual_method', ''),
                editing=meta.get('editing_method', ''),
                editing_method=meta.get('editing_method', ''),
                recall_score=round(sc, 4),
                beat_scores=[round(float(sims[qi, idx]), 4) for qi in range(len(query_texts))],
            )
        )
    top_videos = []
    for vid, sc in sorted(video_scores.items(), key=lambda kv: -kv[1])[:4]:
        vinfo = by_video.get(vid)
        if vinfo:
            top_videos.append(
                dict(
                    video_id=vid,
                    author=vinfo['author'],
                    title=vinfo['title'],
                    score=round(sc, 4),
                    shot_organization=vinfo['shot_organization'],
                    visual_rhythm=vinfo['visual_rhythm'],
                    median_shot_s=vinfo['median_shot_s'],
                    total_s=vinfo['total_s'],
                )
            )
    return methods, top_videos


def choose_rhythm(profiles, benchmark_account, top_videos):
    """Derive target shot cadence from the chosen or best-matched benchmark account."""
    if benchmark_account and benchmark_account in profiles['by_account']:
        p = profiles['by_account'][benchmark_account]
        return dict(
            benchmark_account=benchmark_account,
            target_shot_s=p['target_shot_s'],
            min_shot_s=p['min_shot_s'],
            max_shot_s=p['max_shot_s'],
            brisk_actions=p['brisk_actions'],
            style_label=p['style_label'],
            summary=p['summary'],
        )
    if top_videos:
        top_author = top_videos[0]['author']
        p = profiles['by_account'].get(top_author)
        if p:
            return dict(
                benchmark_account=top_author,
                target_shot_s=p['target_shot_s'],
                min_shot_s=p['min_shot_s'],
                max_shot_s=p['max_shot_s'],
                brisk_actions=p['brisk_actions'],
                style_label=p['style_label'],
                summary='自动对齐 ' + p['summary'],
            )
    return dict(
        benchmark_account='',
        target_shot_s=3.0,
        min_shot_s=2.0,
        max_shot_s=4.5,
        brisk_actions=False,
        style_label='均衡节奏',
        summary='默认均衡剪辑节奏（单镜约 2.0～4.5 秒）',
    )


def score_beats(rows, beats, copy='', benchmark_account=''):
    """Score every clip window against each narrative beat's local sentences and benchmark AV methods."""
    profiles = benchmark_profiles()
    rhythm = choose_rhythm(profiles, benchmark_account, [])
    trace = dict(
        methods=[],
        benchmark_videos=[],
        benchmark_account=benchmark_account,
        rhythm=rhythm,
        status='未启用音画检索',
    )
    if not planning or not rows:
        return trace
    retrieval = planning.reference.retrieval
    beat_queries = [b['text'].strip() or '门店服装搭配展示与整理' for b in beats] if beats else [copy.strip() or '门店服装搭配展示、整理装袋与顾客离店']
    try:
        snapshot = retrieval.production_snapshot()
        methods, top_videos = recall_benchmark_methods(
            retrieval, snapshot, beat_queries, profiles, benchmark_account=benchmark_account, limit_total=12
        )
        rhythm = choose_rhythm(profiles, benchmark_account, top_videos)
        trace.update(
            generation=snapshot['generation_id'],
            rhythm=rhythm,
            benchmark_videos=top_videos,
            status=(
                f"已检索 {len(methods)} 条对标音画经验" + (f"（{benchmark_account}）" if benchmark_account else "")
                if methods else '暂无有效对标经验'
            ),
            methods=[
                dict(
                    id=m['id'],
                    video_id=m['video_id'],
                    author=m['author'],
                    video_title=m['video_title'],
                    name=m['name'],
                    method=m['method'],
                    editing=m['editing'],
                    recall_score=m['recall_score'],
                )
                for m in methods
            ],
        )
        config = snapshot['embedding_model']
        vectors, trace['indexes'] = published_vectors(
            retrieval.index, config, {r.get('learning', {}).get('run_id') for r in rows}
        )
        sent_texts = []
        beat_spans = []
        for b in beats:
            sents = [s.strip() for s in (b.get('sentences') or []) if s.strip()]
            if not sents:
                sents = [b.get('text', '').strip() or '门店服装穿搭展示']
            start_i = len(sent_texts)
            sent_texts.extend(s[:1000] for s in sents)
            beat_spans.append((b, start_i, len(sent_texts), sents))
        method_texts = [
            (m['visual_method'] + (' ' + m['editing_method'] if m.get('editing_method') else ''))[:1000]
            for m in methods
        ]
        all_queries = sent_texts + method_texts
        queries = retrieval.client.embed(all_queries, query=True, snapshot=config) if all_queries else np.zeros((0, 1))
    except Exception:
        log.exception('Creative retrieval unavailable')
        trace['status'] = '音画或素材索引暂不可用，已按本地标签和动作匹配'
        return trace

    n_sents = len(sent_texts)
    action_patterns = (
        '陈列|店内|橱窗|逛店|到货|试穿|环境|货架|入店|街区|门头',
        '展示|展开|触碰|捏摸|翻里|质感|陈列|穿搭|上身|版型|配色|细节|单品|搭配',
        '熨烫|蒸汽|挂烫|平整|整理',
        '折叠|收折|叠衣|叠放|收袖|对折|压平|整理|桌面',
        '付款|收银|结账|扫码|支付|成交|核对|交付|现金',
        '离开|离店|出门|走出|提袋|微笑|告别',
    )

    for row in rows:
        learn = row.get('learning', {})
        run_id = learn.get('run_id')
        if not run_id:
            continue
        stage = row['stage']
        for clip in learn.get('clips', []):
            key = run_id + ':' + clip['id']
            visual = vectors.get(key)
            if visual is None:
                continue
            visual_scores = queries @ visual
            usage_mats = []
            for u in clip['uses']:
                uvec = vectors.get(key + ':' + u['id'])
                if uvec is not None:
                    usage_mats.append((u, queries[:n_sents] @ uvec if n_sents else np.zeros(0)))

            method_candidates = []
            for mi, m in enumerate(methods):
                affinity = float(visual_scores[n_sents + mi])
                method_text = m['experience_name'] + ' ' + m['visual_method'] + ' ' + m.get('editing_method', '')
                linked = any(m['global_id'] in u.get('experience_ids', []) for u in clip['uses'])
                if not linked and affinity < .38:
                    continue
                base_w = (.22 if linked else 0.0) + max(0.0, affinity - .36) * .80 + .03 / (mi + 1)
                method_candidates.append((base_w, m, linked, method_text))

            for window in row['moments']:
                overlap = min(window['end'], clip['end']) - max(window['start'], clip['start'])
                if overlap < .45 * max(0.1, window['end'] - window['start']):
                    continue
                if any(
                    other['end'] - other['start'] < .75 * (clip['end'] - clip['start'])
                    and min(window['end'], other['end']) - max(window['start'], other['start']) >= .75 * (window['end'] - window['start'])
                    for other in learn['clips']
                ):
                    continue

                tags_text = ' '.join(window['tags'])
                is_bag = stage in (3, 4) and bool(re.search('装袋|装入.{0,6}袋|封袋|袋口|封口|套袋|入袋|放入.{0,5}袋', tags_text))
                action_re = '装袋|入袋|打包|装盒|购物袋|提袋|交付' if is_bag else action_patterns[stage]

                beat_scores = window.setdefault('beat_scores', {})
                best_overall = window.get('semantic') or {}
                for b_idx, (b, lo, hi, sents) in enumerate(beat_spans):
                    best_sim = 0.0
                    best_si = 0
                    best_use = {}
                    if usage_mats and hi > lo:
                        for u, uscores in usage_mats:
                            combined = .42 * visual_scores[lo:hi] + .58 * uscores[lo:hi]
                            local_i = int(combined.argmax())
                            val = float(combined[local_i])
                            if val > best_sim:
                                best_sim = val
                                best_si = local_i
                                best_use = u
                    elif hi > lo:
                        local_i = int(visual_scores[lo:hi].argmax())
                        best_sim = float(visual_scores[lo + local_i])
                        best_si = local_i

                    best_m = None
                    for base_w, m, linked, mtext in method_candidates:
                        if not re.search(action_re, mtext):
                            continue
                        beat_aff = m['beat_scores'][b_idx] if b_idx < len(m.get('beat_scores', [])) else 0.0
                        w_val = base_w + max(0.0, beat_aff - .35) * .65
                        if best_m is None or w_val > best_m[0]:
                            best_m = (w_val, m, linked)

                    sim_part = max(0.0, best_sim - .30) * 1.95 if copy.strip() else 0.0
                    method_part = best_m[0] if best_m else 0.0
                    weight = sim_part + method_part
                    prev = beat_scores.get(b['id'])
                    if prev and weight <= prev.get('bonus', 0):
                        continue
                    entry = dict(
                        bonus=round(weight, 4),
                        similarity=round(best_sim, 4),
                        run_id=run_id,
                        clip_id=clip['id'],
                        sentence=sents[best_si] if (copy.strip() and sents) else '',
                        usage=best_use.get('text', ''),
                        visual=clip['visual'],
                        edit=best_use.get('edit', '') or (best_m[1]['editing_method'] if best_m else ''),
                        reference_id=best_m[1]['global_id'] if best_m else None,
                        reference=best_m[1]['experience_name'] if best_m else '',
                        reference_author=best_m[1]['author'] if best_m else '',
                        linked=bool(best_m and best_m[2]),
                    )
                    beat_scores[b['id']] = entry
                    if weight > best_overall.get('bonus', -1):
                        best_overall = entry
                if best_overall:
                    window['semantic'] = best_overall
    return trace


def score(rows, copy, benchmark_account=''):
    """Backward-compatible single-beat scoring entry point."""
    sents = [s.strip() for s in re.split(r'[。！？；\n]', copy) if s.strip()]
    beats = [dict(id='all', stage=None, sentences=sents, text=copy)]
    return score_beats(rows, beats, copy=copy, benchmark_account=benchmark_account)
