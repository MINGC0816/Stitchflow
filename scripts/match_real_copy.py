"""Run one real-copy semantic recall against the full analyzed clip corpus."""
import json
import sqlite3
import time
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'data' / 'real-video-acceptance-20261128'
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))


def main():
    from app.production.production_clip_search import search_contents
    from validate_real_video import services

    clips = json.loads((OUT / 'clips.json').read_text(encoding='utf-8'))
    with sqlite3.connect(OUT / 'content_workbench.db') as db:
        row = db.execute('''
          SELECT v.content FROM creative_v2_versions v
          JOIN creative_v2_sessions s ON v.version_id=s.final_version_id
          WHERE s.title=?
        ''', ('9感悟',)).fetchone()
    if not row or not row[0].strip():
        raise RuntimeError('找不到已定稿的真实文案：9感悟')
    script = row[0]
    llm, ref, prod, raw = services()
    started = time.monotonic()
    try:
        result = search_contents(llm, script, '', clips, llm.get())
        report = dict(title='9感悟', script=script, corpus_clips=len(clips),
                      result=result, seconds=round(time.monotonic() - started, 1),
                      source='真实定稿文案 + 全量已分析生产素材')
        (OUT / 'full-real-copy-match.json').write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({
            'title': report['title'], 'corpus_clips': report['corpus_clips'],
            'units': len(result.get('units', [])),
            'matched_units': result.get('matched_count'),
            'calls': len(result.get('calls', [])),
            'seconds': report['seconds'],
        }, ensure_ascii=False), flush=True)
    finally:
        ref.close(); raw.close()


if __name__ == '__main__':
    main()
