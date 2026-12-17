"""Two stored real scripts, same Raw corpus, usage/dual; single Future wait per run."""
import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from app.paths import PROJECT_ROOT
from app.production.production_service import ProductionService
from app.production.production_visual import ProductionVisual
from app.production.production_clip_search import ClipSearch
from app.production.production_store import uid
from app.shared.llm_settings import LLMSettings


def file_hash(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--data-dir',type=Path,required=True)
    parser.add_argument('--version-ids',nargs=2,required=True);args=parser.parse_args();root=args.data_dir.resolve()
    if root==PROJECT_ROOT/'data' or not (root/'selected-assets.json').is_file():raise ValueError('请使用已准备的独立Raw试点目录')
    originals=[PROJECT_ROOT/'data'/p for p in ('collections.db','reference_av.db','production/production.db','content_workbench.db')]
    before={str(p):file_hash(p) for p in originals};inputs=[]
    with closing(sqlite3.connect((PROJECT_ROOT/'data/content_workbench.db').as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row
        for vid in args.version_ids:
            row=db.execute('''SELECT v.version_id,v.content,v.method,s.title,s.final_version_id FROM creative_v2_versions v
                JOIN creative_v2_sessions s ON v.session_id=s.session_id WHERE v.version_id=? AND s.deleted_at IS NULL''',(vid,)).fetchone()
            if row is None:raise ValueError('真实文案版本不存在')
            inputs.append(dict(row))
    (root/'stage05-inputs.json').write_text(json.dumps(inputs,ensure_ascii=False,indent=2),encoding='utf8')
    ids=[r['asset_id'] for r in json.loads((root/'selected-assets.json').read_text(encoding='utf8'))]
    llm=LLMSettings(root/'collections.db');prod=ProductionService(root);raw=ProductionVisual(prod,llm);prod.visual=raw
    search=ClipSearch(raw,llm);report=dict(status='done',model=llm.get()['model'],asset_ids=ids,scripts=[])
    try:
        for inp in inputs:
            comparison=[];original_units=None
            for mode in ('usage_only','dual'):
                request=search.start(dict(request_id='stage05_'+uid(),script=inp['content'],brief='',asset_ids=ids,retrieval_mode=mode))
                search.futures[request['search_id']].result(timeout=1800)
                job=search.get(request['search_id']);body=job['result']
                (root/('stage05-search-'+job['id']+'.json')).write_text(json.dumps(job,ensure_ascii=False,indent=2),encoding='utf8')
                comparison.append(dict(search_id=job['id'],mode=mode,status=job['status'],error=job['error'],
                    units=[dict(unit_id=u['unit_id'],original_text=u['original_text'],expression_intent=u['expression_intent'],
                        usage_queries=u['usage_queries'],visual_queries=u['visual_queries'],
                        top10=[{k:c[k] for k in ('clip_id','asset_id','start_ms','end_ms','visual_content','recall_sources','reason')} for c in u.get('candidates',[])[:10]],
                        candidate_count=len(u.get('candidates',[]))) for u in body.get('units',[])],
                    candidate_count=len(body.get('candidates',[])),index_generations=body.get('index_generations'),calls=body.get('calls',[])))
                if job['status']!='done':report['status']='failed'
                else:
                    current=[{k:v for k,v in u.items() if k!='candidates'} for u in body['units']]
                    if original_units is None:original_units=current
                    else:assert current==original_units,'Mode comparison must use identical original units/queries'
            report['scripts'].append(dict(version_id=inp['version_id'],title=inp['title'],is_final=inp['version_id']==inp['final_version_id'],comparisons=comparison))
        report['original_business_db_unchanged']={str(p):file_hash(p)==before[str(p)] for p in originals}
        assert all(report['original_business_db_unchanged'].values())
        report['current_raw_clips']=len(raw.v2.clips(ids));report['embedding_model']=raw.v2.client.snapshot()['model']
        (root/'stage05-summary.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
        print(json.dumps(dict(status=report['status'],model=report['model'],embedding_model=report['embedding_model'],
            raw_clips=report['current_raw_clips'],scripts=[dict(version_id=s['version_id'],comparisons=[{k:r[k] for k in ('search_id','mode','status','candidate_count','error')} for r in s['comparisons']]) for s in report['scripts']]),ensure_ascii=False))
        if report['status']!='done':raise SystemExit(1)
    finally:search.close();raw.close()


if __name__=='__main__':main()
