"""Run one or two real AV learning requests through the project HTTP API.

Uses completion responses (wait=1), with no task-status polling.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sqlite3
from urllib.request import Request, urlopen

from app.paths import PROJECT_ROOT
from app.reference_av.reference_experiences_v2 import BASE_FIELDS, METHOD_FIELDS, NEGATIVE_PROSE


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url',default='http://127.0.0.1:8788')
    parser.add_argument('--run-id',action='append',required=True)
    parser.add_argument('--reset',action='store_true')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if not 1<=len(args.run_id)<=2:parser.error('请选择一到两个预处理版本')
    base=args.base_url.rstrip('/');report=dict(base_url=base,requests=[],results=[])
    args.output.parent.mkdir(parents=True,exist_ok=True)
    def save():args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    def api(path,body=None):
        data=None if body is None else json.dumps(body).encode('utf8')
        request=Request(base+path,data=data,headers={'Content-Type':'application/json','Origin':base})
        with urlopen(request,timeout=900) as response:return json.load(response)
    def preserved():
        result={}
        with sqlite3.connect(PROJECT_ROOT/'data/reference_av.db') as db:
            result['preprocess_count']=db.execute('SELECT COUNT(*) FROM av_analysis_runs').fetchone()[0]
            result['frame_count']=db.execute('SELECT COUNT(*) FROM av_frames').fetchone()[0]
        with sqlite3.connect(PROJECT_ROOT/'data/video_match_v2_vectors.db') as db:
            result['production_indexes']=db.execute("SELECT kind,generation_id FROM vector_active WHERE kind IN ('raw_visual','raw_usage') ORDER BY kind").fetchall()
            result['production_index_documents']=db.execute("SELECT COUNT(*) FROM vector_documents d JOIN vector_generations g USING(generation_id) WHERE g.kind IN ('raw_visual','raw_usage')").fetchone()[0]
        return result
    report['preserved_before']=preserved();save()
    if args.reset:
        report['reset']=api('/api/reference-av/knowledge/reset',{'confirm':'reset_processed_knowledge'})
        report['preserved_after_reset']=preserved();save()
        if report['preserved_after_reset']!=report['preserved_before']:raise RuntimeError('保留项发生变化，请查看报告')
        print(json.dumps(dict(reset=report['reset']['deleted'],backup=report['reset']['backup']),ensure_ascii=False),flush=True)
    for rid in args.run_id:
        source=api('/api/reference-av/runs/'+rid)
        report['requests'].append(dict(run_id=rid,video_id=source['video_id'],
            title=source['snapshot']['source']['title'],frame_count=len(source['frames']),
            url=base+'/reference-av?video_id='+source['video_id']+'&run_id='+rid))
    save()
    def learn(request):
        job=api('/api/reference-av/runs/'+request['run_id']+'/learning?wait=1',{})
        return dict(request=request,job=job)
    with ThreadPoolExecutor(max_workers=len(args.run_id)) as executor:
        futures=[executor.submit(learn,request) for request in report['requests']]
        for future in futures:
            item=future.result();report['results'].append(item);save()
            job=item['job'];result=job['result']
            print(json.dumps(dict(title=item['request']['title'],status=job['status'],error=job.get('error'),
                learning_id=job['learning_id'],cases=len(result.get('cases',[])),
                calls=[dict(task=c['task'],reused=c.get('reused',False)) for c in result.get('calls',[])],
                cleanup=result.get('cleanup'),sample=result.get('cases',[])[:1]),ensure_ascii=False),flush=True)
    for item in report['results']:
        job=item['job']
        if job['status']!='done':raise RuntimeError('真实学习失败，详见报告')
        result=job['result'];texts=[]
        for segment in result['segment_analyses']:
            texts.extend(segment[k] for k in ('expression_intent','visual_content','matching_reason','visual_usage'))
        for case in result['cases']:
            texts.extend(case[k] for k in (*BASE_FIELDS,*METHOD_FIELDS))
        overall=result['overall_analysis'];texts.extend(v for v in overall.values() if isinstance(v,str))
        texts.extend(overall['reusable_experiences'])
        if any(NEGATIVE_PROSE.search(text) for text in texts):raise RuntimeError('知识正文清理检查失败')
    report['index']=api('/api/reference-av/v2/index/build?wait=1',{})
    report['passed']=True;save()
    print(json.dumps(dict(passed=True,report=str(args.output),index_status=report['index']['status']),ensure_ascii=False),flush=True)


if __name__=='__main__':main()
