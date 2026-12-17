"""[DEPRECATED / 已废弃] 旧版商品知识与策略重建，保留供参考。

当前统一人群案例重建请使用 rebuild_audience_cases.py。
"""

from __future__ import annotations
from app.paths import PROJECT_ROOT

import argparse
import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from app.analysis.analysis_service import AnalysisService
from app.analysis.analysis_store import AnalysisStore
from app.shared.llm_settings import LLMSettings
from app.legacy.strategy_store import StrategyStore
from app.legacy.video_strategy_service import VideoStrategyService


ROOT = PROJECT_ROOT


def main() -> int:
    parser = argparse.ArgumentParser(description='基于现有原文重建带创作重点的知识卡')
    parser.add_argument('--rebuild-focus-strategies', action='store_true',
                        help='知识卡就绪后，使用新版知识卡归纳策略')
    args = parser.parse_args()
    database = ROOT / 'data' / 'collections.db'
    store = AnalysisStore(database)
    llm = LLMSettings(database)
    if os.environ.get('ANALYSIS_CHAT_TRANSPORT') == 'curl':
        llm.chat = llm.chat_curl
    service = AnalysisService(store, llm)
    service.sync_history_without_queueing()
    with store.connect() as db:
        documents = [dict(row) for row in db.execute('''SELECT * FROM analysis_documents
            WHERE source_type IN ('test_json','transcript') AND deleted_at IS NULL
            ORDER BY CASE source_type WHEN 'test_json' THEN 0 ELSE 1 END,source_ref''')]

    queued, skipped = [], []
    for document in documents:
        outcome = service.queue_document(document['document_id'], submit=False)
        item = {'document_id': document['document_id'], 'source_type': document['source_type'],
                'source_ref': document['source_ref'], 'title': document['title']}
        if outcome.get('queued'):
            queued.append({**item, 'task_id': outcome['task_id']})
        else:
            skipped.append({**item, 'reason': outcome.get('reason')})
    print(json.dumps({'event':'queued','documents':len(documents),'queued':len(queued),
                      'skipped':len(skipped),'concurrency':1}, ensure_ascii=False), flush=True)

    results = []
    with ThreadPoolExecutor(max_workers=1) as executor:
        futures = {executor.submit(service.run_task, item['task_id']): item for item in queued}
        for future in as_completed(futures):
            item = futures[future]
            try:
                outcome = future.result()
            except Exception as error:
                outcome = {'status':'failed','error':str(error).splitlines()[0][:500]}
            results.append({**item, **outcome})

    done = sum(row.get('status') == 'done' for row in results)
    failed = [row for row in results if row.get('status') != 'done']
    unfinished = [item for item in skipped if item.get('reason') != 'current']
    summary = {'ok': not failed and not unfinished, 'documents': len(documents), 'queued': len(queued),
               'skipped': len(skipped), 'done': done, 'failed': len(failed),
               'unfinished': unfinished, 'failures': [{'source_type':row['source_type'],'source_ref':row['source_ref'],
                             'error':row.get('error')} for row in failed]}
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    if not summary['ok']:
        return 2
    if args.rebuild_focus_strategies:
        if not documents:
            print(json.dumps({'ok': False, 'error': '没有可重建的原始文案'}, ensure_ascii=False))
            return 2
        strategies = VideoStrategyService(store, StrategyStore(database), llm)
        task = strategies.queue_generate([row['document_id'] for row in documents], submit=False)
        outcome = strategies.run_task(task['task_id']) if task['queued'] else strategies.task(task['task_id'])
        print(json.dumps({'event': 'focus_strategy_rebuild', **outcome}, ensure_ascii=False), flush=True)
        return 0 if outcome['status'] == 'done' else 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
