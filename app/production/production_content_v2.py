"""Strict Raw query/use parsing; frame-derived boundaries and per-use evidence."""
from app.shared.video_evidence_v2 import frame_interval
from app.production.production_intents import VERSION as INTENT_VERSION, DETAIL_FIELDS, clean_prose

VERSION='v2.0.raw'


def obj(value,keys):
    if not isinstance(value,dict) or set(value)!=set(keys):raise ValueError('Raw V2结构字段缺失或未知')


def text(value):
    if not isinstance(value,str) or not value.strip() or len(value)>6000:raise ValueError('Raw V2文本无效')
    return value.strip()


def ids(value,known,empty=False):
    if (not isinstance(value,list) or (not empty and not value) or any(not isinstance(i,str) for i in value)
            or len(set(value))!=len(value) or any(i not in known for i in value)):raise ValueError('Raw V2引用无效、重复或未知')
    return list(value)


def boundary(row,manifest,provided):
    if row.get('start_frame_id') not in provided or row.get('end_frame_id') not in provided:raise ValueError('边界必须属于本次实际输入帧')
    return dict(start_frame_id=row['start_frame_id'],end_frame_id=row['end_frame_id'],
                **frame_interval(manifest,row['start_frame_id'],row['end_frame_id']))


def quality(rows,manifest,provided):
    if not isinstance(rows,list) or len(rows)>500:raise ValueError('质量观察列表无效')
    result=[]
    for row in rows:
        obj(row,('start_frame_id','end_frame_id','description'))
        result.append(dict(**boundary(row,manifest,provided),description=text(row['description'])))
    return result


def parse_queries(body,manifest,frames):
    obj(body,('queries','quality_observations'));known={f['frame_id']:f for f in frames}
    if not isinstance(body['queries'],list) or len(body['queries'])>200:raise ValueError('Raw Query列表无效')
    queries=[];seen=set()
    for row in body['queries']:
        obj(row,('query_id','start_frame_id','end_frame_id','visual_query'))
        qid=text(row['query_id'])
        if qid in seen or len(qid)>200:raise ValueError('Query ID重复或过长')
        seen.add(qid);interval=boundary(row,manifest,known)
        query,_=clean_prose(text(row['visual_query']))
        if query:queries.append(dict(query_id=qid,visual_query=query,**interval))
    return dict(queries=queries,quality_observations=quality(body['quality_observations'],manifest,known))


def parse_usage(body,manifest,frames,analysis_id,asset_id,retrieval=None,queries=()):
    obj(body,('quality_observations','clips'));known={f['frame_id']:f for f in frames}
    if not isinstance(body['clips'],list) or len(body['clips'])>500:raise ValueError('Raw clips列表无效')
    experiences={e['global_id']:e for e in (retrieval or {}).get('experiences',[])}
    linked={ref for m in (retrieval or {}).get('matches',[]) for ref in m['experience_ids']}
    clips=[];same={};removed=0
    for row in body['clips']:
        obj(row,('start_frame_id','end_frame_id','visual_content','suitable_contents',*(k for k in ('template_roles','visual_family','garment','presentation') if k in row)))
        interval=boundary(row,manifest,known);visual,count=clean_prose(text(row['visual_content']));removed+=count;uses=row['suitable_contents']
        if not isinstance(uses,list) or len(uses)>100:raise ValueError('用途列表无效')
        if not visual:continue
        key=(row['start_frame_id'],row['end_frame_id'],visual)
        if key not in same:
            clip=dict(clip_id=f'C{len(clips)+1}',asset_id=asset_id,analysis_id=analysis_id,
                      schema_version=VERSION,preprocess_id=manifest['run_id'],visual_content=visual,
                      source_duration_ms=manifest['duration_ms'],
                      suitable_contents=[],boundary_state='initial_real_frame_range',**interval)
            clip['knowledge_version']=INTENT_VERSION
            clips.append(clip);same[key]=clip
        clip=same[key]
        garment=row.get('garment')
        if isinstance(garment,dict):
            description=garment.get('description');local_id=garment.get('local_id')
            if isinstance(description,str):
                description,count=clean_prose(description[:1000]);removed+=count
                if description:clip['garment']=dict(description=description,local_id=local_id[:100] if isinstance(local_id,str) else '')
        presentation=row.get('presentation')
        if isinstance(presentation,dict) and presentation.get('action') in ('display','arrange','fold','display_fold','other'):
            clip['presentation']=dict(action=presentation['action'],pace='slow' if presentation.get('pace')=='slow' else 'normal')
        if 'template_roles' in row:
            roles=row['template_roles']
            if not isinstance(roles,list) or len(roles)>3 or any(r not in ('opening','main','closing') for r in roles):raise ValueError('模板角色须为opening、main、closing列表')
            clip['template_roles']=list(dict.fromkeys(roles))
        if 'visual_family' in row:
            if row['visual_family'] not in ('table','rack','people','mannequin','interior'):raise ValueError('拍摄风格无效')
            clip['visual_family']=row['visual_family']
        for use in uses:
            base=('content','experience_ids','evidence_frame_ids')
            obj(use,(*base,*DETAIL_FIELDS,*(['action_ranges'] if 'action_ranges' in use else [])))
            evidence=ids(use['evidence_frame_ids'],known);references=ids(use['experience_ids'],experiences,empty=True)
            for fid in evidence:
                if not clip['start_frame_index']<=known[fid]['frame_index']<=clip['end_frame_index']:raise ValueError('用途证据不在clip范围内')
            for ref in references:
                if ref not in linked:raise ValueError('用途经验引用须来自本次召回')
            details={}
            for key in DETAIL_FIELDS:
                details[key],count=clean_prose(text(use[key]));removed+=count
            content,count=clean_prose(text(use['content']));removed+=count
            if not content:continue
            ranges=[]
            for action in use.get('action_ranges',[]):
                obj(action,('start_frame_id','end_frame_id'))
                span=boundary(action,manifest,known)
                if not clip['start_ms']<=span['start_ms']<span['end_ms']<=clip['end_ms']:
                    raise ValueError('用途动作范围须处于对应片段内')
                ranges.append(span)
            existing=next((u for u in clip['suitable_contents'] if u['content']==content and
                           all(u.get(key)==value for key,value in details.items())),None)
            if existing:
                existing['evidence_frame_ids']=sorted(set(existing['evidence_frame_ids']+evidence),key=lambda fid:known[fid]['frame_index'])
                existing['experience_ids']=list(dict.fromkeys(existing['experience_ids']+references))
            else:
                uid=f'U{len(clip["suitable_contents"])+1}'
                clip['suitable_contents'].append(dict(use_id=uid,id=uid,content=content,experience_ids=references,
                                                      evidence_frame_ids=sorted(evidence,key=lambda fid:known[fid]['frame_index']),
                                                      **({'action_ranges':ranges} if ranges else {}),**details))
    return dict(clips=clips,quality_observations=quality(body['quality_observations'],manifest,known),
                cleanup=dict(removed_sentence_count=removed),
                knowledge_version=INTENT_VERSION)
