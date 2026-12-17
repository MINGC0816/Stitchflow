"""Supplement the isolated corpus with one real reference and test actual Raw transfer."""
import argparse
import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from app.paths import PROJECT_ROOT
from app.shared.llm_settings import LLMSettings
from app.shared.video_evidence_v2 import settings
from app.production.production_service import ProductionService
from app.production.production_visual import ProductionVisual
from app.reference_av.reference_av_service import ReferenceAVService
from app.reference_av.reference_retrieval_v2 import ReferenceRetrieval


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--data-dir',type=Path,required=True)
    parser.add_argument('--video-id',default='wechat-14967448227001928069');parser.add_argument('--asset-id',default='d9a4fbe5b1ea4600b6cef2b9ed7a0a2e')
    args=parser.parse_args();root=args.data_dir.resolve();source=PROJECT_ROOT/'data'
    if root==source or not (root/'selected-assets.json').is_file():raise ValueError('请使用已准备的独立Raw试点目录')
    with closing(sqlite3.connect((source/'collections.db').as_uri()+'?mode=ro',uri=True)) as db:
        row=db.execute('SELECT file_path FROM media_assets WHERE video_id=?',(args.video_id,)).fetchone()
    if row is None:raise ValueError('指定真实参考不存在')
    media=(source/row[0]).resolve()
    if not media.is_relative_to(source):raise ValueError('参考路径不合法')
    dest=root/row[0];dest.parent.mkdir(parents=True,exist_ok=True)
    if not dest.exists():shutil.copy2(media,dest)
    llm=LLMSettings(root/'collections.db');ref=ReferenceAVService(root,llm);retrieval=ReferenceRetrieval(ref,root);ref.retrieval=retrieval
    prod=ProductionService(root);raw=ProductionVisual(prod,llm,ref);prod.visual=raw
    try:
        rid=ref.enqueue(args.video_id,settings({}))['run_id'];ref.executor.submit(lambda:None).result(timeout=1200)
        pre=ref.detail(rid)
        if pre['status']!='done':raise RuntimeError(pre.get('error') or '参考预处理失败')
        lid=ref.start_learning(rid)['learning_id'];ref.learning_executor.submit(lambda:None).result(timeout=1200)
        learning=ref.store.learning_get(lid)
        if learning['status']!='done':raise RuntimeError(learning.get('error') or '参考学习失败')
        retrieval.executor.submit(lambda:None).result(timeout=1200)
        request=raw.enqueue(args.asset_id,force=True,use_references=True);raw.futures[request['analysis_id']].result(timeout=1200)
        job=raw.get(request['analysis_id']);body=job['result']
        (root/('raw-result-'+job['id']+'.json')).write_text(json.dumps(job,ensure_ascii=False,indent=2),encoding='utf8')
        selected=body.get('reference_result',{}).get('experiences',[])
        summary=dict(status=job['status'],error=job['error'],reference_video_id=args.video_id,reference_preprocess_id=rid,learning_id=lid,
            learned_cases=len(learning['result'].get('cases',[])),asset_id=args.asset_id,analysis_id=job['id'],
            query_reused_from=body.get('query_reused_from'),selected_reference_count=len(selected),
            referenced_uses=sum(bool(u['experience_ids']) for c in body.get('clips',[]) for u in c['suitable_contents']),
            clip_count=len(body.get('clips',[])),quality_count=len(body.get('quality_observations',[])),index_status=body.get('index_status'))
        (root/'stage04-transfer-summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
        print(json.dumps(summary,ensure_ascii=False))
        if job['status']!='done':raise SystemExit(1)
    finally:raw.close();retrieval.close();ref.close()

if __name__=='__main__':main()
