"""Publish the real ``9感悟`` full-corpus match into the live UI store.

The match was already completed with the real finalized copy and the current
production clip corpus.  This script makes that result a normal durable
``production_clip_search_runs`` row, so the existing frontend drawer can open
it by search id instead of reading an acceptance-only JSON file.
"""
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIVE = ROOT / 'data'
SOURCE = LIVE / 'real-video-acceptance-20261128' / 'full-real-copy-match.json'
REQUEST_ID = 'live_9ganwu_full_20261128'
sys.path.insert(0, str(ROOT))


def main():
    from app.production.production_store import dumps, now, uid
    from app.shared.llm_settings import LLMSettings
    from app.production.production_content_index import VERSION
    from app.production.production_service import ProductionService
    from app.reference_av.reference_av_service import ReferenceAVService
    from app.production.production_visual import ProductionVisual

    source = json.loads(SOURCE.read_text(encoding='utf-8'))
    if source.get('title') != '9感悟':
        raise ValueError('来源结果不是《9感悟》')
    result = source.get('result') or {}
    if not result.get('units'):
        raise ValueError('来源结果没有文案单元')

    llm = LLMSettings(LIVE / 'collections.db')
    ref = ReferenceAVService(LIVE, llm)
    production = ProductionService(LIVE)
    visual = ProductionVisual(production, llm, ref)
    try:
        with production.store.connect() as db:
            asset_ids = [r[0] for r in db.execute('SELECT id FROM video_assets ORDER BY created_at DESC,id')]
        # This is read-only corpus discovery; it does not call a model.
        current_clips = visual.clips(asset_ids)
        if len(current_clips) != source.get('corpus_clips'):
            raise ValueError(f'当前可用片段数 {len(current_clips)} 与测试结果 {source.get("corpus_clips")} 不一致')
        result = dict(result, asset_ids=sorted({c['asset_id'] for c in current_clips}),
                      corpus_clips=len(current_clips), version=VERSION)
    finally:
        visual.close()
        ref.close()

    input_json = dict(script=source['script'], brief='', asset_ids=result['asset_ids'], version=VERSION)
    model = llm.get()
    stamp = now()
    with sqlite3.connect(LIVE / 'production' / 'production.db') as db:
        row = db.execute('SELECT id FROM production_clip_search_runs WHERE request_id=?', (REQUEST_ID,)).fetchone()
        search_id = row[0] if row else uid()
        values = (search_id, REQUEST_ID, dumps(input_json), dumps(model), 'done', dumps(result), None, stamp, stamp)
        if row:
            db.execute('''UPDATE production_clip_search_runs
                          SET input_json=?,model_json=?,status=?,body=?,error=?,updated_at=? WHERE id=?''',
                       (values[2], values[3], values[4], values[5], values[6], values[8], search_id))
        else:
            db.execute('INSERT INTO production_clip_search_runs VALUES(?,?,?,?,?,?,?,?,?)', values)
        db.commit()
    print(json.dumps(dict(search_id=search_id, request_id=REQUEST_ID,
                          title='9感悟', corpus_clips=result['corpus_clips'],
                          units=len(result['units']), matched_count=result.get('matched_count', 0),
                          url=f'/production-assets?search_id={search_id}'), ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
