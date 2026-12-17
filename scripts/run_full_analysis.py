"""Run the complete analysis pipeline against the live application data.

The frontend and this script share ``data/``.  Results are therefore visible
in the production library as soon as each completed item is committed.  Model
calls are blocking and the runner waits on Future completion events; it never
polls a model/job status endpoint.
"""
import json
import os
import sys
import time
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'data'


def save_manifest(stage, status, **extra):
    path = OUT / 'full-analysis-manifest.json'
    try:
        body = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    except (OSError, ValueError):
        body = {}
    body.setdefault('started_at', time.strftime('%Y-%m-%dT%H:%M:%S%z'))
    body['updated_at'] = time.strftime('%Y-%m-%dT%H:%M:%S%z')
    body[stage] = dict(status=status, **extra)
    path.write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding='utf-8')


def read_manifest():
    path = OUT / 'full-analysis-manifest.json'
    try:
        return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    except (OSError, ValueError):
        return {}


class CompletionExecutor(ThreadPoolExecutor):
    """Keep the Future returned for each durable analysis id.

    ``ProductionVisual`` commits its result from the worker itself.  Waiting
    on these Futures lets the runner persist a report only after that commit,
    without repeatedly asking the service whether a job is still running.
    """
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.completions = {}

    def submit(self, fn, *args, **kwargs):
        future = super().submit(fn, *args, **kwargs)
        if args:
            self.completions[args[0]] = future
        return future


def run_production():
    """Analyze all current production assets in the live data directory."""
    sys.path.insert(0, str(ROOT))
    from app.shared.llm_settings import LLMSettings
    from app.reference_av.reference_av_service import ReferenceAVService
    from app.production.production_service import ProductionService
    from app.production.production_visual import ProductionVisual

    llm = LLMSettings(OUT / 'collections.db')
    ref = ReferenceAVService(OUT, llm)
    production = ProductionService(OUT)
    visual = ProductionVisual(production, llm, ref)
    visual.executor.shutdown(wait=True)
    visual.executor = CompletionExecutor(max_workers=4, thread_name_prefix='live-production')

    report_path = OUT / 'production-analysis.json'
    try:
        report = json.loads(report_path.read_text(encoding='utf-8')) if report_path.exists() else []
    except (OSError, ValueError):
        report = []
    by_asset = {row.get('asset_id'): row for row in report if row.get('asset_id')}
    with production.store.connect() as db:
        asset_ids = [row[0] for row in db.execute(
            'SELECT id FROM video_assets ORDER BY created_at DESC,id')]

    jobs = []
    for asset_id in asset_ids:
        started = time.monotonic()
        try:
            result = visual.enqueue(asset_id)
            run_id = result['analysis_id']
            future = visual.executor.completions.get(run_id)
            if future is None:  # A valid, current completed run was reused.
                future = Future()
                future.set_result(None)
            jobs.append((future, asset_id, run_id, started))
        except Exception as exc:
            asset = production.asset(asset_id)
            by_asset[asset_id] = dict(asset_id=asset_id, name=asset['name'],
                                      analysis_id=None, status='failed',
                                      error=str(exc)[:400], clips=0, calls=[],
                                      seconds=round(time.monotonic() - started, 1))

    futures = [job[0] for job in jobs]
    for future in as_completed(futures):
        future.result()
        _, asset_id, run_id, started = next(job for job in jobs if job[0] is future)
        job = visual.get(run_id)
        result = job.get('result') or {}
        by_asset[asset_id] = dict(
            asset_id=asset_id,
            name=production.asset(asset_id)['name'],
            analysis_id=run_id,
            status=job['status'],
            error=job.get('error'),
            clips=len(result.get('clips', [])),
            calls=result.get('calls', []),
            seconds=round(time.monotonic() - started, 1),
        )
        report_path.write_text(json.dumps(
            [by_asset[aid] for aid in asset_ids if aid in by_asset],
            ensure_ascii=False, indent=2), encoding='utf-8')

    report_path.write_text(json.dumps(
        [by_asset[aid] for aid in asset_ids if aid in by_asset],
        ensure_ascii=False, indent=2), encoding='utf-8')
    visual.close()
    ref.close()
    return report_path


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / 'scripts'))

    # Do not use a stale manifest as a gate: assets may have been imported or
    # reference knowledge may have changed since the previous run.  The
    # durable enqueue path reuses current completed rows and only schedules
    # work that is missing, failed, or bound to an older knowledge hash.
    save_manifest('production', 'running', note='全量生产素材，完成事件等待，不轮询；结果直接写入当前数据')
    started = time.monotonic()
    try:
        run_production()
        save_manifest('production', 'done', seconds=round(time.monotonic() - started, 1))
    except BaseException as exc:
        save_manifest('production', 'failed', error=str(exc)[:500], seconds=round(time.monotonic() - started, 1))
        raise

    save_manifest('reference_sale20', 'running', note='20条成交叙事参考视频，完成事件等待，不轮询；结果直接写入当前数据')
    started = time.monotonic()
    try:
        # The reference runner reads ANALYSIS_DATA_ROOT at import time.  Keep
        # this assignment explicit so a shell with an old override cannot
        # accidentally write a hidden acceptance directory.
        os.environ['ANALYSIS_DATA_ROOT'] = str(OUT)
        from analyze_sale_share20 import main as analyze_sale_share20
        analyze_sale_share20()
        save_manifest('reference_sale20', 'done', seconds=round(time.monotonic() - started, 1))
    except BaseException as exc:
        save_manifest('reference_sale20', 'failed', error=str(exc)[:500], seconds=round(time.monotonic() - started, 1))
        raise

    print(json.dumps({'status': 'done', 'manifest': str(OUT / 'full-analysis-manifest.json')}, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
