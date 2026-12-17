"""Analyze 20 distinct purchase-story reference videos with real AV evidence.

Selection is semantic/form-based: a ``买单分享`` title plus a completed,
determined transcript. It does not try to prove that a purchase really
occurred; this is a reference-content analysis task, not a transaction audit.
All model work waits on Future completion events and never polls job state.
"""
import json
import os
import sqlite3
import sys
import time
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# The application has one data environment.  A different root is supported
# only for explicit archival/replay work; normal runs write the live data that
# the frontend reads immediately.
OUT = Path(os.environ.get('ANALYSIS_DATA_ROOT', ROOT / 'data')).resolve()
PROMPT_VERSION = 'reference.experience.2'


def save(name, value):
    (OUT / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


class CompletionExecutor(ThreadPoolExecutor):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.completions = {}

    def submit(self, fn, *args, **kwargs):
        future = super().submit(fn, *args, **kwargs)
        if args:
            self.completions[args[0]] = future
        return future


def select_videos():
    """Select 20 different purchase-story videos, deterministically.

    The library currently contains 22 videos tagged with ``买单分享``. We keep
    the first 20 by library order so a rerun produces the same corpus. The
    title/tag is only a form-based seed; no claim of transaction authenticity
    is inferred.
    """
    db_path = OUT / 'collections.db'
    with sqlite3.connect(db_path) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute('''
          SELECT v.video_id,v.title,v.author,a.file_path,t.status AS transcript_status,
                 COUNT(s.seq) AS transcript_segments
          FROM videos v
          JOIN media_assets a ON a.video_id=v.video_id
          LEFT JOIN transcripts t ON t.video_id=v.video_id
          LEFT JOIN transcript_segments s ON s.video_id=v.video_id
          WHERE v.title LIKE '%买单分享%'
          GROUP BY v.video_id
          ORDER BY v.last_seen_at DESC,v.video_id
        ''').fetchall()
    candidates = [dict(r) for r in rows if r['transcript_status'] == 'done']
    selected = candidates[:20]
    if len(selected) < 20:
        raise RuntimeError(f'买单分享候选不足20条：{len(selected)}')
    if len({r['video_id'] for r in selected}) != 20:
        raise RuntimeError('买单分享选择结果包含重复视频')
    return selected


def latest_preprocess(ref, video_id):
    for row in ref.store.history(video_id):
        if row['status'] != 'done':
            continue
        detail = ref.detail(row['run_id'])
        if not detail.get('stale'):
            return detail
    return None


def latest_learning(ref, preprocess_id):
    with ref.store.db() as db:
        rows = db.execute('''
          SELECT learning_id FROM av_learning_runs
          WHERE preprocess_id=? AND prompt_version=? AND status='done'
          ORDER BY created_at DESC,rowid DESC
        ''', (preprocess_id, PROMPT_VERSION)).fetchall()
    return ref.store.learning_get(rows[0][0]) if rows else None


def main():
    sys.path.insert(0, str(ROOT))
    from app.shared.llm_settings import LLMSettings
    from app.reference_av.reference_av_service import ReferenceAVService

    selected = select_videos()
    save('sale20-selection.json', selected)
    llm = LLMSettings(OUT / 'collections.db')
    ref = ReferenceAVService(OUT, llm)

    prep_report = []
    prep_jobs = []
    ref.executor.shutdown(wait=True)
    ref.executor = CompletionExecutor(max_workers=2, thread_name_prefix='sale20-preprocess')
    for item in selected:
        started = time.monotonic()
        try:
            old = latest_preprocess(ref, item['video_id'])
            if old:
                prep_report.append(dict(video_id=item['video_id'], title=item['title'],
                                        preprocess_id=old['run_id'], status='reused',
                                        error=None, seconds=0.0))
                continue
            # Direct service calls bypass the HTTP settings normalizer, so
            # include every detector setting expected by ReferenceAVService.
            result = ref.enqueue(item['video_id'], {
                'mode': 'fixed', 'rate': 1, 'detector': 'ffmpeg', 'threshold': 0.30
            })
            rid = result['run_id']
            future = ref.executor.completions.get(rid)
            if future is None:
                future = Future(); future.set_result(None)
            prep_jobs.append((future, item, rid, started))
        except Exception as exc:
            prep_report.append(dict(video_id=item['video_id'], title=item['title'],
                                    preprocess_id=None, status='failed',
                                    error=str(exc)[:400], seconds=round(time.monotonic()-started, 1)))
    for future in as_completed([job[0] for job in prep_jobs]):
        future.result()
        _, item, rid, started = next(job for job in prep_jobs if job[0] is future)
        detail = ref.detail(rid)
        result = detail.get('result') or {}
        prep_report.append(dict(video_id=item['video_id'], title=item['title'],
                                preprocess_id=rid, status=detail['status'],
                                error=detail.get('error'), seconds=round(time.monotonic()-started, 1),
                                transcript_status=result.get('transcript_status'),
                                shots=result.get('shot_count'),
                                frames=result.get('frame_count')))
        save('sale20-preprocess.json', prep_report)
    save('sale20-preprocess.json', prep_report)

    # Only completed, non-stale preprocess versions enter model learning.
    learning_jobs = []
    learn_report = []
    ref.learning_executor.shutdown(wait=True)
    ref.learning_executor = CompletionExecutor(max_workers=2, thread_name_prefix='sale20-learning')
    by_id = {x['video_id']: x for x in prep_report}
    for item in selected:
        prep = by_id.get(item['video_id'])
        rid = prep.get('preprocess_id') if prep else None
        if not rid or prep.get('status') not in ('done', 'reused'):
            learn_report.append(dict(video_id=item['video_id'], title=item['title'],
                                     preprocess_id=rid, learning_id=None, status='skipped',
                                     error='预处理未完成', seconds=0.0))
            continue
        started = time.monotonic()
        try:
            old = latest_learning(ref, rid)
            if old:
                learn_report.append(dict(video_id=item['video_id'], title=item['title'],
                                         preprocess_id=rid, learning_id=old['learning_id'],
                                         status='reused', error=None,
                                         experiences=len(old.get('av_cases', [])), seconds=0.0))
                continue
            result = ref.start_learning(rid)
            lid = result['learning_id']
            future = ref.learning_executor.completions.get(lid)
            if future is None:
                future = Future(); future.set_result(None)
            learning_jobs.append((future, item, rid, lid, started))
        except Exception as exc:
            learn_report.append(dict(video_id=item['video_id'], title=item['title'],
                                     preprocess_id=rid, learning_id=None, status='failed',
                                     error=str(exc)[:400], seconds=round(time.monotonic()-started, 1)))
    for future in as_completed([job[0] for job in learning_jobs]):
        future.result()
        _, item, rid, lid, started = next(job for job in learning_jobs if job[0] is future)
        job = ref.store.learning_get(lid)
        learn_report.append(dict(video_id=item['video_id'], title=item['title'],
                                 preprocess_id=rid, learning_id=lid, status=job['status'],
                                 error=job.get('error'), experiences=len(job.get('av_cases', [])),
                                 seconds=round(time.monotonic()-started, 1)))
        save('sale20-learning.json', learn_report)
    save('sale20-learning.json', learn_report)
    save('sale20-summary.json', dict(selected=len(selected),
                                     preprocess=prep_report, learning=learn_report,
                                     note='按买单分享内容形态筛选，不推断成交真实性'))
    print(json.dumps(dict(selected=len(selected),
                          preprocess={s: sum(1 for x in prep_report if x['status'] == s)
                                      for s in sorted({x['status'] for x in prep_report})},
                          learning={s: sum(1 for x in learn_report if x['status'] == s)
                                    for s in sorted({x['status'] for x in learn_report})}),
               ensure_ascii=False), flush=True)
    ref.close()


if __name__ == '__main__':
    main()
