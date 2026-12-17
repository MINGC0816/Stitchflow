"""Publish an existing real benchmark as a reviewable draft, without new model calls."""
import argparse
import copy
import hashlib
import json
import sqlite3
from datetime import datetime,timezone,timedelta
from pathlib import Path
from urllib.request import Request,urlopen

from app.production.production_store import uid,now,dumps
from app.video.video_fast_matching import VERSION,validate_timeline,check_offline_option


def publish(folder,base='http://127.0.0.1:8788'):
    folder=Path(folder).resolve();receipt=folder/'published.json'
    if receipt.exists():return json.loads(receipt.read_text(encoding='utf8'))
    summary=json.loads((folder/'summary.json').read_text(encoding='utf8'))
    context=json.loads((folder/'context.json').read_text(encoding='utf8'))
    result=json.loads((folder/'result.json').read_text(encoding='utf8'))
    source=summary['source'];data=Path('data').resolve();database=data/'production/production.db'
    if not result.get('plan_complete'):raise ValueError('测试结果不是完整推荐，不能作为完整草案发布')
    validate_timeline(result['items'],summary['duration_ms'])
    with sqlite3.connect((data/'content_workbench.db').as_uri()+'?mode=ro',uri=True) as db:
        row=db.execute('SELECT content FROM creative_v2_versions WHERE version_id=? AND session_id=?',(source['source_version_id'],source['source_session_id'])).fetchone()
    if not row or row[0]!=''.join(u['original_text'] for u in context['units']):raise ValueError('真实定稿和测试原文不一致')
    with sqlite3.connect(database.as_uri()+'?mode=ro',uri=True) as db:
        db.row_factory=sqlite3.Row
        for item in result['shots']:check_offline_option(db,item)
    for saved in context['source_signatures'].values():
        path=(data/'production'/saved['path']).resolve();stat=path.stat()
        if stat.st_size!=saved['size'] or stat.st_mtime_ns!=saved['mtime_ns']:raise ValueError('测试后源素材已发生变化，请先核对')
    backup=data/'backups'/('publish-real-test-'+datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d-%H%M%S'))
    backup.mkdir(parents=True)
    with sqlite3.connect(database.as_uri()+'?mode=ro',uri=True) as src,sqlite3.connect(backup/'production.db') as out:src.backup(out)
    payload=dict(name=source['title'],source_session_id=source['source_session_id'],source_version_id=source['source_version_id'],duration_ms=summary['duration_ms'],aspect_ratio='9:16',speech_rate=4)
    request=Request(base+'/api/video-projects',data=dumps(payload).encode('utf8'),headers={'Content-Type':'application/json','Origin':base},method='POST')
    with urlopen(request,timeout=30) as response:project=json.load(response)
    if project['script']!=row[0] or project['duration_ms']!=summary['duration_ms']:raise ValueError('新建项目的原文或时长与真实测试不一致')
    mapping={'S'+str(n+1):seg['id'] for n,seg in enumerate(project['segments'])}
    def remap(value):
        if isinstance(value,list):return [remap(x) for x in value]
        if isinstance(value,dict):
            value=copy.deepcopy(value)
            if 'segment_ids' in value:value['segment_ids']=[mapping[x] for x in value['segment_ids']]
            for key in ('first_segment_id','last_segment_id'):
                if key in value:value[key]=mapping[value[key]]
            return {k:(v if k in ('segment_ids','first_segment_id','last_segment_id') else remap(v)) for k,v in value.items()}
        return value
    result=remap(result);context=remap(context)
    context.update(script=project['script'],duration_ms=project['duration_ms'],top_k=summary['top_k'],preferences={})
    result.update(context=context,draft_revision=1,elapsed_ms=round(summary['elapsed_seconds']*1000),real_test=True,
        real_test_source=source,calls=context['calls'],asset_failures=context['asset_failures'],warnings=context['warnings'])
    rid=uid();stamp=now();ids=sorted(context['source_signatures']);request_id='realtest_'+hashlib.sha256(str(folder).encode()).hexdigest()[:24]
    identity=dict(asset_ids=ids,top_k=summary['top_k'],brief='',expected_revision=project['revision'],retrieval_mode='dual',replace_unlocked=True,matching_profile='fast')
    inp=dict(algorithm_version=VERSION,matching_profile='fast',project=project,asset_ids=ids,top_k=summary['top_k'],brief='',retrieval_mode='dual',fixed=[],request=identity)
    model=context['calls'][0]['model']
    with sqlite3.connect(database) as db:
        db.execute('INSERT INTO video_visual_plan_runs VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(rid,project['id'],project['revision'],request_id,dumps(model),dumps(inp),'done','真实测试草案：Top-5 与完整推荐',dumps(result),None,stamp,stamp))
    published=dict(project_id=project['id'],plan_id=rid,title=source['title'],url=base+'/video-projects?id='+project['id'],backup=str(backup),source_test=str(folder),elapsed_seconds=summary['elapsed_seconds'],shots=len(result['shots']),duration_ms=summary['duration_ms'])
    receipt.write_text(json.dumps(published,ensure_ascii=False,indent=2),encoding='utf8');return published


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('folder');args=parser.parse_args();print(dumps(publish(args.folder)))
