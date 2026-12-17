"""Run the bounded five-sample prompt evaluation; no automatic retries."""

from __future__ import annotations
from app.paths import PROJECT_ROOT

import argparse
import json
import os
from pathlib import Path

from app.analysis.analysis_service import AnalysisService
from app.analysis.analysis_store import AnalysisStore
from app.shared.llm_settings import LLMSettings


ROOT = PROJECT_ROOT
DEFAULT_REFS = ['03.json', '01.json', '05.json', '20.json', '40.json']


def main() -> int:
    parser = argparse.ArgumentParser(description='测试女装文案知识抽取提示词')
    parser.add_argument('--refs', nargs='+', default=DEFAULT_REFS)
    args = parser.parse_args()
    if not 1 <= len(args.refs) <= 5:
        raise ValueError('测试批次只能包含 1～5 篇文案。')
    database = ROOT / 'data' / 'collections.db'
    store = AnalysisStore(database)
    llm = LLMSettings(database)
    if os.environ.get('ANALYSIS_CHAT_TRANSPORT') == 'curl':
        llm.chat = llm.chat_curl
    model_override = os.environ.get('ANALYSIS_MODEL_OVERRIDE', '').strip()
    timeout_override = os.environ.get('ANALYSIS_TIMEOUT_OVERRIDE', '').strip()
    if model_override or timeout_override:
        original_get = llm.get
        def configured_get(*, include_key=False):
            config = original_get(include_key=include_key)
            if model_override:
                config['model'] = model_override
            if timeout_override:
                config['timeout_seconds'] = int(timeout_override)
            return config
        llm.get = configured_get
    service = AnalysisService(store, llm)
    documents = store.documents_by_refs(args.refs)
    outcomes = []
    for index, document in enumerate(documents, 1):
        queued = service.queue_document(document['document_id'], submit=False)
        if not queued.get('queued'):
            outcomes.append({'source_ref': document['source_ref'], **queued})
            continue
        print(json.dumps({'event': 'started', 'index': index, 'total': len(documents),
                          'source_ref': document['source_ref'], 'task_id': queued['task_id']},
                         ensure_ascii=False), flush=True)
        result = service.run_task(queued['task_id'])
        outcome = {'source_ref': document['source_ref'], **result}
        outcomes.append(outcome)
        print(json.dumps({'event': 'finished', **outcome}, ensure_ascii=False), flush=True)
        if result['status'] != 'done':
            print(json.dumps({'ok': False, 'stopped_after': index, 'outcomes': outcomes},
                             ensure_ascii=False), flush=True)
            return 2
    print(json.dumps({'ok': True, 'completed': len(outcomes), 'outcomes': outcomes},
                     ensure_ascii=False), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
