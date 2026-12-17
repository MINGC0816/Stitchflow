"""Last-resort assembly from the same scoped, offline-backed media."""
from app.video.video_fast_matching import VERSION,candidate_option,remaining,union_length,validate_timeline


def assemble_available(project,catalog,fixed,top_k=5):
    """Independent of narrative policies; source frames and timeline stay real."""
    from app.video.video_matching_policy import first_person
    catalog=[c for c in catalog if not first_person(c)]
    duration=project['duration_ms'];items=[];used={};cursor=0
    for f in sorted(fixed,key=lambda s:s['start_ms']):
        if f['start_ms']<cursor or f['end_ms']>duration:continue
        cursor=f['end_ms']
        s=f.get('selection')
        if not s:continue
        aid=s['asset_id'];a=s['source_start_ms'];b=s['source_end_ms']
        if any(a<y and x<b for x,y in used.get(aid,[])):continue
        used.setdefault(aid,[]).append((a,b))
        items.append(dict(id='fixed:'+f['id'],kind='fixed',editor_shot_id=f['id'],start_ms=f['start_ms'],end_ms=f['end_ms'],duration_ms=f['end_ms']-f['start_ms'],
            asset_id=aid,fingerprint=s['asset']['fingerprint'],source_start_ms=a,source_end_ms=b,source_duration_ms=s['asset']['metadata']['duration_ms'],
            text_ids=[],alternatives=[],reason='保留当前已选画面'))
    fixed_spans=[(i['start_ms'],i['end_ms']) for i in items]
    required=duration-sum(b-a for a,b in fixed_spans);available=union_length(catalog,used)
    for start,end in remaining(0,duration,fixed_spans):
        at=start
        while at<end:
            choices=[]
            for n,c in enumerate(catalog):
                for lo,hi in remaining(c['start_ms'],c['end_ms'],used.get(c['asset_id'],[])):
                    if hi>lo:choices.append(((c['asset_id'] in used,n,-(hi-lo)),c,lo,hi))
            if not choices:
                items.append(dict(id='gap:recovery:'+str(at),kind='gap',start_ms=at,end_ms=end,duration_ms=end-at,text_ids=['R1'],reason='待补可用素材'));break
            _,c,lo,hi=min(choices,key=lambda r:r[0]);take=min(end-at,hi-lo,6000)
            if 0<end-at-take<1000 and hi-lo>=end-at:take=end-at
            source=dict(c,selected_use_id=None,matched_uses=[],visual_key=c['clip_id'],visual_group_id='recovery:'+str(at),visual_conflicts=[])
            option=candidate_option(source,lo,lo+take,c.get('visual_content') or '采用本店现有画面')
            items.append(dict(option,id='shot:recovery:'+str(at),kind='shot',start_ms=at,end_ms=at+take,duration_ms=take,text_ids=['R1'],phase='main',alternatives=[]))
            used.setdefault(c['asset_id'],[]).append((lo,lo+take));at+=take
    items.sort(key=lambda i:i['start_ms']);validate_timeline(items,duration)
    unit=dict(unit_id='R1',id='R1',narrative_plan=True,phase='main',phase_label='本店选衣与搭配',original_text=project['script'],
        expression_intent=project['script'],visual_requirement='使用本店已有画面的主体与动作承接讲述',segment_ids=[s['id'] for s in project['segments']],estimated_start_ms=0,estimated_end_ms=duration)
    gaps=[i for i in items if i['kind']=='gap'];shots=[i for i in items if i['kind']=='shot'];shortage=sum(i['duration_ms'] for i in gaps)
    return dict(version=VERSION,matching_profile='fast',top_k=top_k,units=[unit],items=items,shots=shots,gaps=gaps,recommendations=[],
        matched_count=len(shots),gap_count=len(gaps),shortage_ms=shortage,available_unique_ms=available,required_free_ms=required,plan_complete=shortage==0,
        review_pending=False,ending=None,unresolved_issues=[] if not shortage else [dict(id='source-shortage',issue_type='time',reason='待补 '+str(round(shortage/1000,3))+' 秒可用素材')])
