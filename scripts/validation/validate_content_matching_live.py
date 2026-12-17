"""Explicitly scoped live model pilot; reuses existing confirmed transcript data."""
import argparse
import hashlib
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from app.paths import PROJECT_ROOT
from app.shared.llm_settings import LLMSettings
from app.reference_av.reference_av_service import ReferenceAVService
from app.production.production_service import ProductionService
from app.production.production_visual import ProductionVisual
from app.production.production_clip_search import ClipSearch


def wait(get):
    previous=None
    while True:
        job=get()
        status=(job['status'],job.get('stage'))
        if status!=previous:
            print(status,flush=True);previous=status
        if job['status'] not in ('queued','running'):
            if job['status']!='done':raise RuntimeError(job.get('error') or job['status'])
            return job
        time.sleep(1)


def transcript_digest(path):
    with closing(sqlite3.connect(path)) as db:
        data=[(table,db.execute(f'SELECT * FROM {table} ORDER BY rowid').fetchall()) for table in ('transcripts','transcript_segments')]
    return hashlib.sha256(repr(data).encode()).hexdigest()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--preprocess-id',required=True)
    parser.add_argument('--asset-id',required=True)
    parser.add_argument('--script',required=True)
    parser.add_argument('--data',type=Path,default=PROJECT_ROOT/'data')
    args=parser.parse_args()
    data=args.data.resolve();collection=data/'collections.db'
    before=transcript_digest(collection)
    model=LLMSettings(collection)
    reference=ReferenceAVService(data,model)
    production=ProductionService(data)
    raw=ProductionVisual(production,model,reference);production.visual=raw
    search=ClipSearch(raw,model)
    output={}
    try:
        learning=reference.start_learning(args.preprocess_id)
        output['learning']=wait(lambda:reference.store.learning_get(learning['learning_id']))
        index=raw.enqueue(args.asset_id)
        output['index']=wait(lambda:raw.get(index['analysis_id']))
        request=search.start(dict(request_id='live_'+str(time.time_ns()),script=args.script,asset_ids=[args.asset_id]))
        output['search']=wait(lambda:search.get(request['search_id']))
        assert before==transcript_digest(collection),'Existing transcript changed'
        output['existing_transcript_unchanged']=True
    finally:
        folder=data/'content-matching-pilot';folder.mkdir(exist_ok=True)
        (folder/'latest.json').write_text(json.dumps(output,ensure_ascii=False,indent=2),encoding='utf-8')
        search.close();raw.close();reference.close()
    print(json.dumps(dict(learning_id=learning['learning_id'],analysis_id=index['analysis_id'],search_id=request['search_id'],
        experiences=len(output['learning']['av_cases']),clips=len(output['index']['result'].get('clips',[])),
        matched_units=output['search']['result']['matched_count'],existing_transcript_unchanged=True)),flush=True)


if __name__=='__main__':
    main()
