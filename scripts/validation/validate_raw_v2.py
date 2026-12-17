"""Selected real Raw direct/reference comparison. Await each task once; no status polling."""
import argparse
import json
from pathlib import Path

from app.production.production_service import ProductionService
from app.production.production_visual import ProductionVisual
from app.reference_av.reference_av_service import ReferenceAVService
from app.reference_av.reference_retrieval_v2 import ReferenceRetrieval
from app.shared.llm_settings import LLMSettings
from app.reference_av.reference_av_media import contact_sheet


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--data-dir',type=Path,required=True)
    args=parser.parse_args();root=args.data_dir.resolve();selected=json.loads((root/'selected-assets.json').read_text(encoding='utf8'))
    llm=LLMSettings(root/'collections.db');reference=ReferenceAVService(root,llm);retrieval=ReferenceRetrieval(reference,root);reference.retrieval=retrieval
    production=ProductionService(root);raw=ProductionVisual(production,llm,reference);production.visual=raw
    report=dict(assets=[],model=llm.get()['model'],status='done',reference_case_count=len(retrieval.current_documents()))
    try:
        for asset in selected:
            results=[]
            for mode in (False,True):
                request=raw.enqueue(asset['asset_id'],force=True,use_references=mode)
                raw.futures[request['analysis_id']].result(timeout=900)
                job=raw.get(request['analysis_id']);body=job['result']
                (root/('raw-result-'+job['id']+'.json')).write_text(json.dumps(job,ensure_ascii=False,indent=2),encoding='utf8')
                result=dict(analysis_id=job['id'],use_references=mode,status=job['status'],error=job['error'],actual_mode=body.get('actual_mode'),
                            clip_count=len(body.get('clips',[])),use_count=sum(len(c['suitable_contents']) for c in body.get('clips',[])),
                            quality_count=len(body.get('quality_observations',[])),index_status=body.get('index_status'),
                            index_generations=body.get('index_generations'),calls=[{k:m.get(k) for k in ('task','images','request_bytes','elapsed_ms','usage')} for m in body.get('calls',[])])
                if body.get('preprocess'):
                    manifest,folder=raw.v2.evidence(body);sample=manifest['frames']
                    # Every actual sampled frame is available for manual comparison; no model output is used to draw images.
                    sheets=contact_sheet([dict(f,shot_id=f['frame_id']) for f in sample],folder/'frames',folder)
                    result.update(manifest=str(folder/'manifest.json'),sheets=[str(folder/s['name']) for s in sheets],source_sha256=manifest['source_sha256'])
                if job['status']!='done':report['status']='failed'
                results.append(result)
            report['assets'].append(dict(asset_id=asset['asset_id'],duration_ms=asset['duration_ms'],comparisons=results))
        if report['status']=='done':
            report['search']={kind:raw.v2.search(['检查服装细节和整理商品','整理包装袋并做好出货准备'],kind,[a['asset_id'] for a in selected],10) for kind in ('raw_usage','raw_visual')}
        (root/'stage04-summary.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
        print(json.dumps(dict(status=report['status'],model=report['model'],reference_case_count=report['reference_case_count'],assets=report['assets']),ensure_ascii=False))
        if report['status']!='done':raise SystemExit(1)
    finally:raw.close();retrieval.close();reference.close()

if __name__=='__main__':main()
