"""Text-ranked offline ranges, deterministic multi-shot assembly, no image calls."""
import copy
import math

from app.video.video_project_store import ProjectConflict
from app.production.production_visual_layout import for_use
from app.video import video_story_template as story
from app.video.video_timing import valid as valid_timing, slice_selection
from app.video.video_garment_sequence import pairing, action, adaptive, presentation

VERSION='v2.4.copy-story'


def remaining(start,end,used):
    spans=[(start,end)]
    for a,b in sorted(used):
        spans=[part for lo,hi in spans for part in ((lo,min(hi,a)),(max(lo,b),hi)) if part[0]<part[1]]
    return spans


def union_length(catalog,used):
    assets={}
    for c in catalog:assets.setdefault(c['asset_id'],[]).append((c['start_ms'],c['end_ms']))
    total=0
    for aid,spans in assets.items():
        merged=[]
        for a,b in sorted(spans):
            if merged and a<=merged[-1][1]:merged[-1][1]=max(b,merged[-1][1])
            else:merged.append([a,b])
        total+=sum(hi-lo for a,b in merged for lo,hi in remaining(a,b,used.get(aid,[])))
    return total


def candidate_option(c,start,end,reason=None):
    return dict(clip_id=c['clip_id'],analysis_id=c['analysis_id'],asset_id=c['asset_id'],asset_name=c['asset_name'],
        fingerprint=c['fingerprint'],source_start_ms=start,source_end_ms=end,source_duration_ms=c['source_duration_ms'],
        usable_start_ms=c['start_ms'],usable_end_ms=c['end_ms'],boundary_state='offline_range',
        analysis_provenance=dict(analysis_id=c['analysis_id'],clip_id=c['clip_id'],
            matched_use_ids=[u.get('use_id',u.get('id')) for u in c.get('matched_uses',[])]),
        visual_key=c.get('visual_key',c['clip_id']),visual_group_id=c.get('visual_group_id',c['clip_id']),visual_conflicts=c.get('visual_conflicts',[]),selected_use_id=c.get('selected_use_id'),
        selected_use=copy.deepcopy(next((u for u in c.get('suitable_contents',[]) if u.get('use_id')==c.get('selected_use_id')),None)),
        matched_uses=copy.deepcopy(c.get('matched_uses',[])),matched_queries=copy.deepcopy(c.get('matched_queries',[])),
        presentation=presentation(c),garment=copy.deepcopy(c.get('garment',{})),
        reason=reason or c.get('reason') or '依据已有素材内容与用途推荐')


def visual_group(c):
    return c.get('visual_group_id') or c['clip_id']


def source_ranges(c,used):
    uses=c.get('suitable_contents',[])
    selected=next((u for u in uses if u.get('use_id')==c.get('selected_use_id')),None)
    if selected is None:selected=next(iter(c.get('matched_uses',[])),None)
    ranges=(selected or {}).get('action_ranges',[])
    spans=[]
    for r in ranges or [dict(start_ms=c['start_ms'],end_ms=c['end_ms'])]:
        spans.extend(remaining(max(c['start_ms'],r['start_ms'],c.get('source_start_ms',c['start_ms'])),min(c['end_ms'],r['end_ms'],c.get('source_end_ms',c['end_ms'])),used.get(c['asset_id'],[])))
    merged=[]
    for a,b in sorted(set(spans)):
        if merged and a<=merged[-1][1]:merged[-1][1]=max(b,merged[-1][1])
        else:merged.append([a,b])
    return [(a,b) for a,b in merged]


def validate_timeline(items,duration):
    cursor=0;used={};ids=set();groups=set();blocked=set();previous=None
    for i in items:
        if i['id'] in ids or i['start_ms']!=cursor or i['end_ms']<=cursor:raise ValueError('推荐时间轴不连续或镜头标识重复')
        ids.add(i['id']);cursor=i['end_ms']
        if i['kind']=='gap':continue
        if i['source_start_ms']<0 or not valid_timing(i,i['end_ms']-i['start_ms']) or i['source_end_ms']>i['source_duration_ms']:
            raise ValueError('推荐素材区间与镜头时长不一致')
        aid=i['asset_id'];a=i['source_start_ms'];b=i['source_end_ms']
        if any(a<y and x<b for x,y in used.get(aid,[])):raise ValueError('推荐重复使用了同一段源画面')
        used.setdefault(aid,[]).append((a,b))
        group=i.get('visual_group_id')
        # A beat is a later cut of the same action directly after its previous
        # beat (source moving forward, no overlap): not a repeated picture.
        beat=bool(i.get('beat_of')) and previous is not None and i['beat_of']==previous['id'] and i.get('clip_id')==previous.get('clip_id') and a>=previous['source_end_ms']
        previous=i
        if group and not beat:
            if i['kind']!='fixed' and (group in groups or i.get('visual_key',i.get('clip_id')) in blocked):raise ValueError('推荐重复使用了同组视觉画面')
            groups.add(group)
            blocked.update(i.get('visual_conflicts',[]))
    if cursor!=duration:raise ValueError('推荐时长未完整覆盖文案')


def preferred_ids(preferences,units,catalog):
    if not isinstance(preferences,dict):raise ValueError('段落组合选择必须是对象')
    allowed_units={u['unit_id'] for u in units};allowed_clips={c['clip_id'] for c in catalog}
    for key,ids in preferences.items():
        if key not in allowed_units or not isinstance(ids,list) or len(ids)>30 or any(not isinstance(x,str) or x not in allowed_clips for x in ids) or len(set(ids))!=len(ids):
            raise ValueError('段落候选引用、顺序或数量无效')
    return preferences


def fixed_for_unit(project,unit):
    """Keep other parts and entire locked shots; only open the requested unit."""
    fixed=[];a=unit['estimated_start_ms'];b=unit['estimated_end_ms']
    for shot in project['shots']:
        if shot.get('locked') or shot['end_ms']<=a or b<=shot['start_ms']:
            fixed.append(copy.deepcopy(shot));continue
        for lo,hi in ((shot['start_ms'],min(shot['end_ms'],a)),(max(shot['start_ms'],b),shot['end_ms'])):
            if lo>=hi:continue
            s=copy.deepcopy(shot);s.update(id=shot['id']+('L' if hi<=a else 'R'),start_ms=lo,end_ms=hi,duration_ms=hi-lo)
            if s.get('selection'):
                s['selection']=slice_selection(shot['selection'],shot['start_ms'],shot['end_ms'],lo,hi)
            s.pop('options',None);fixed.append(s)
    return fixed


def assemble(project,units,pools,catalog,preferences=None,fixed=None,top_k=5):
    from app.video.video_material_diversity import usage_cost
    templated=story.enabled(project)
    catalog=[for_use(c,content=templated) for c in catalog];pools={uid:[for_use(c,content=templated) for c in rows] for uid,rows in pools.items()}
    pair_map=pairing(catalog) if any(u.get('visual_targets') for u in units) else {}
    preferences=preferred_ids(preferences or {},units,catalog);catalog_by_id={c['clip_id']:c for c in catalog}
    fixed=sorted(copy.deepcopy(fixed if fixed is not None else [s for s in project['shots'] if s.get('locked')]),key=lambda s:s['start_ms'])
    ending_unit=next((u for u in reversed(units) if u.get('ending_clip_id')),None);terminal=None;terminal_start=None
    if ending_unit and not any(f['end_ms']==project['duration_ms'] for f in fixed):
        terminal=next(c for c in pools[ending_unit['unit_id']] if c['clip_id']==ending_unit['ending_clip_id'] and c.get('selected_use_id')==ending_unit.get('ending_use_id'))
        lo,hi=max(source_ranges(terminal,{}),key=lambda span:span[1]-span[0])
        length=min(ending_unit['ending_duration_ms'],hi-lo)
        start=project['duration_ms']-length
        start=max([start,*[f['end_ms'] for f in fixed if f['start_ms']<project['duration_ms'] and f['end_ms']>start]])
        terminal_start=start;terminal=dict(terminal,source_start_ms=hi-(project['duration_ms']-start),source_end_ms=hi)
    items=[];used={};used_groups=set();blocked=set();previous_end=0;used_garments=set()
    for f in fixed:
        if f['start_ms']<previous_end or f['end_ms']>project['duration_ms']:raise ValueError('固定镜头时间重叠或超出成片')
        previous_end=f['end_ms'];s=f.get('selection')
        if not s:
            items.append(dict(id='fixed:'+f['id'],kind='gap',start_ms=f['start_ms'],end_ms=f['end_ms'],duration_ms=f['end_ms']-f['start_ms'],reason='保留其他位置的未选画面',text_ids=[]));continue
        aid=s['asset_id'];a=s['source_start_ms'];b=s['source_end_ms']
        if any(a<y and x<b for x,y in used.get(aid,[])):raise ValueError('固定镜头重复使用同一段源画面，请先调整')
        used.setdefault(aid,[]).append((a,b))
        original=catalog_by_id.get(f.get('clip_id'))
        if original is None:original=next((c for c in catalog if c['asset_id']==aid and c['start_ms']<=a<b<=c['end_ms']),None)
        group=f.get('visual_group_id') or (visual_group(original) if original else None)
        if group:used_groups.add(group)
        if original:blocked.update(f.get('visual_conflicts',original.get('visual_conflicts',[])))
        if original and original.get('garment_key'):used_garments.add(original['garment_key'])
        items.append(dict(id='fixed:'+f['id'],kind='fixed',editor_shot_id=f['id'],slot_id=f['slot_ids'][0] if f.get('slot_ids') else f['id'],
            start_ms=f['start_ms'],end_ms=f['end_ms'],duration_ms=f['end_ms']-f['start_ms'],asset_id=aid,
            clip_id=original['clip_id'] if original else None,visual_key=f.get('visual_key',original.get('visual_key')) if original else None,visual_conflicts=f.get('visual_conflicts',original.get('visual_conflicts',[])) if original else [],
            fingerprint=f.get('fingerprint') or s['asset']['fingerprint'],source_start_ms=a,source_end_ms=b,playback_rate=s.get('playback_rate',1),
            source_duration_ms=f.get('source_duration_ms') or s['asset']['metadata']['duration_ms'],visual_group_id=group,text_ids=[],reason='保留已锁定或其他位置的镜头',alternatives=[]))
    required=project['duration_ms']-sum(i['end_ms']-i['start_ms'] for i in items)
    available=union_length(catalog,used);windows=[]
    for u in units:
        spans=remaining(u['estimated_start_ms'],u['estimated_end_ms'],[(f['start_ms'],f['end_ms']) for f in fixed])
        for a,b in spans:
            if terminal and u is ending_unit and b>terminal_start:
                if a<terminal_start:windows.append((u,a,terminal_start))
                windows.append((dict(u,_ending_only=True),max(a,terminal_start),b))
            else:windows.append((u,a,b))
    # Explicit choices get first use of available source ranges; chronology is restored below.
    windows.sort(key=lambda row:(bool(row[0].get('_ending_only')),not bool(preferences.get(row[0]['unit_id'])),row[1]))
    for unit,a,b in windows:
        uid=unit['unit_id'];priority=preferences.get(uid,[]);ranked=pools.get(uid,[])
        if unit.get('_ending_only'):
            from app.video.video_story_ending import alternatives
            priority=[];ranked=[terminal,*[c for c in alternatives(unit,ranked,catalog) if c['clip_id']!=terminal['clip_id']]]
        elif terminal and unit is ending_unit:ranked=[c for c in ranked if c['clip_id']!=terminal['clip_id']]
        narrative=bool(unit.get('narrative_plan'))
        order=list(dict.fromkeys([*priority,*[c['clip_id'] for c in ranked],*([c['clip_id'] for c in catalog] if not templated or unit.get('visual_targets') else [])]))
        family_used=None
        rank_by_id={c['clip_id']:c for c in ranked};cursor=a;preferred_cursor=0;last_asset=None
        reserved={};reserved_groups={}
        for future in units:
            if future['estimated_start_ms']<b:continue
            for rank,candidate in enumerate(pools.get(future['unit_id'],[])[:2]):
                for cid in [candidate.get('visual_key',candidate['clip_id']),*candidate.get('visual_conflicts',[])]:reserved[cid]=min(reserved.get(cid,rank),rank)
                group=visual_group(candidate);reserved_groups[group]=min(reserved_groups.get(group,rank),rank)
        previous=next((i for i in reversed(items) if i['end_ms']==cursor and i['kind']=='shot'),None)
        if previous and not priority and previous.get('playback_rate',1)==1:
            intro_continuation=cursor<unit.get('hook_end_ms',0) and bool(unit.get('visual_targets'))
            candidate=next((c for c in ranked if c['clip_id']==previous['clip_id'] and c.get('selected_use_id')==previous.get('selected_use_id')),None)
            outfit_continuation=bool(unit.get('visual_targets')) and story.display_kind(catalog_by_id.get(previous['clip_id'],{}))=='outfit' and any(c['clip_id']==previous['clip_id'] for c in ranked[:1])
            if outfit_continuation:
                candidate=dict(catalog_by_id[previous['clip_id']],selected_use_id=None,planned_duration_ms=ranked[0].get('planned_duration_ms',b-cursor))
                previous.update(selected_use_id=None,selected_use=None,matched_uses=[])
            if intro_continuation and previous['clip_id'] in unit.get('hook_candidate_ids',[]):
                known=catalog_by_id.get(previous['clip_id'])
                if known:candidate=dict(known,selected_use_id=previous.get('selected_use_id'))
            if narrative and not intro_continuation and not outfit_continuation and (not ranked or candidate is not ranked[0]):candidate=None
            if candidate:
                # Carry a continuous tail across a text-unit boundary as
                # the same shot, rather than returning to its visual group.
                span=next(((lo,hi) for lo,hi in source_ranges(candidate,used) if lo==previous['source_end_ms']),None)
                if span:
                    capacities={}
                    for free_clip in catalog:
                        free_clip=rank_by_id.get(free_clip['clip_id'],free_clip);group=visual_group(free_clip)
                        if group in used_groups or free_clip.get('visual_key',free_clip['clip_id']) in blocked:continue
                        capacities[group]=max(capacities.get(group,0),max((hi-lo for lo,hi in source_ranges(free_clip,used)),default=0))
                    needed=sum(end-start for _,start,end in windows)-sum(i['duration_ms'] for i in items if i['kind']=='shot')
                    take=min(b-cursor,span[1]-span[0],candidate.get('planned_duration_ms',b-cursor)) if narrative else min(max(0,needed-sum(capacities.values())),b-cursor,span[1]-span[0])
                    if take:
                        previous['source_end_ms']+=take;previous['end_ms']+=take;previous['duration_ms']+=take
                        if uid not in previous['text_ids']:previous['text_ids'].append(uid)
                        used.setdefault(candidate['asset_id'],[]).append((span[0],span[0]+take));cursor+=take
        while cursor<b:
            left=b-cursor;choices=[]
            targets=unit.get('visual_targets',{});display_active=targets.get('intro_ms',0)<=cursor<targets.get('display_end_ms',0) and not unit.get('_ending_only')
            wanted=priority[preferred_cursor] if preferred_cursor<len(priority) else None
            previous=next((i for i in reversed(items) if i['end_ms']==cursor and i['kind']=='shot'),None)
            companions={r['clip_id']:r['score'] for r in pair_map.get((previous or {}).get('clip_id'),[])}
            for n,cid in enumerate(order):
                c=rank_by_id.get(cid,catalog_by_id[cid])
                if narrative and cursor<unit.get('hook_end_ms',0) and cid not in unit.get('hook_candidate_ids',[]):continue
                reserved_ending=terminal and not unit.get('_ending_only') and (visual_group(c)==visual_group(terminal) or c.get('visual_key',cid) in terminal.get('visual_conflicts',[]) or terminal.get('visual_key',terminal['clip_id']) in c.get('visual_conflicts',[]))
                if reserved_ending:continue
                if visual_group(c) in used_groups or c.get('visual_key',cid) in blocked:continue
                # One outfit appears at most once per video: repeating the same
                # coat inside one customer story reads as a continuity error.
                if c.get('garment_key') and c['garment_key'] in used_garments:continue
                for position,(lo,hi) in enumerate(source_ranges(c,used)):
                    if hi<=lo:continue
                    # Preserve the order the editor selected; otherwise encourage variety.
                    future_rank=min(reserved.get(c.get('visual_key',cid),n),reserved_groups.get(visual_group(c),n))
                    adjusted_rank=n+3*max(0,n-future_rank)
                    if templated and not narrative:adjusted_rank+=usage_cost(c)
                    if templated and not narrative and unit.get('phase')=='main' and family_used and story.family(c)!=family_used:adjusted_rank+=4
                    if narrative:adjusted_rank=n
                    late_rank=0
                    if targets and cursor>=targets['display_end_ms'] and not unit.get('_ending_only') and not c.get('model_selected'):
                        late_rank=1+{'care':0,'checkout':1,'packing':2}.get(story.action_role(c),4)
                    pair_rank=0 if cid in companions and display_active else 1
                    key=(0 if cid==wanted else 1 if cid in priority[preferred_cursor:] else 2,pair_rank,
                         {'outfit':0,'detail':0,'service':1,'context':2}.get(story.display_kind(c),2) if display_active else late_rank,
                         adjusted_rank,max(0,min(left,c.get('planned_duration_ms',left))-(hi-lo)) if narrative else c['asset_id']==last_asset,n,position,-(hi-lo),lo)
                    choices.append((key,c,lo,hi))
            if not choices:
                items.append(dict(id='gap:'+uid+':'+str(cursor),kind='gap',start_ms=cursor,end_ms=b,duration_ms=b-cursor,text_ids=[uid],reason='本段表达对应的可用动作还需补充' if narrative else '视觉差异充足的可用候选还需补充'));break
            # 废案：template_process_source硬过滤会把有效旧分析及模型首选排除。
            main_target=max(6000,round((b-a)/3))
            minimum=(left if left<=main_target*1.5 else min(6000,left)) if templated and unit.get('phase')=='main' else left if templated else min(1000,left)
            natural=[x for x in choices if x[3]-x[2]>=minimum]
            if not natural:natural=[x for x in choices if x[3]-x[2]>=min(1000,left)]
            if natural and not narrative:choices=natural
            # 废案：非模板路径默认四秒切片；模板按阶段组织连续动作过程。
            _,c,lo,hi=min(choices,key=lambda x:x[0]);target=4000
            if narrative:
                target=c.get('planned_duration_ms',left)
                if c['clip_id'] in companions:target=min(target,6000)
            elif templated:
                if unit.get('phase')=='main':
                    process_target=max(6000,round((b-a)/3))
                    target=hi-lo if hi-lo<=process_target*1.5 else process_target
                else:target=left
            other_capacity={}
            for _,candidate,start,end in choices:
                group=visual_group(candidate)
                if group!=visual_group(c):other_capacity[group]=max(other_capacity.get(group,0),end-start)
            remaining_required=left if narrative else sum(end-start for _,start,end in windows)-sum(i['duration_ms'] for i in items if i['kind']=='shot')
            required_take=max(0,remaining_required-sum(other_capacity.values()))
            target=max(target,required_take)
            if wanted:target=max(34,min(hi-lo if templated else 5000,math.ceil(left/max(1,len(priority)-preferred_cursor))))
            target=max(target,required_take)
            if targets and cursor<targets['intro_ms'] and story.opening_view(c)=='people':target=min(target,targets.get('intro_limit_ms',6000))
            take=min(left,hi-lo,target)
            if 0<left-take<1000 and (not templated or required_take==0):
                if hi-lo>=left:take=left
                elif take>1000:take=left-1000
            if not narrative and templated and required_take==0 and unit.get('phase') in ('main','closing') and take<hi-lo:lo=hi-take
            if unit.get('_ending_only') and take<hi-lo:lo=hi-take
            c_rank=rank_by_id.get(c['clip_id']);fallback=c_rank is None
            reason=(c_rank or {}).get('reason') or '补足时长：采用所选范围内尚未使用的泛素材画面'
            source_end=lo+take;speed=1
            if targets and not unit.get('_ending_only'):
                # Actual source consumption, rather than compressed screen
                # time, remains the basis of duplicate checks and provenance.
                _,proposed_end,proposed_speed=adaptive(c,lo,hi,take)
                outstanding=sum(end-start for _,start,end in windows)-sum(i['duration_ms'] for i in items if i['kind']=='shot')
                if union_length(catalog,used)-(proposed_end-lo)>=max(0,outstanding-take):source_end=proposed_end;speed=proposed_speed
            option=candidate_option(c,lo,source_end,reason)
            if speed!=1:option['playback_rate']=speed
            if previous and c['clip_id'] in companions:option['paired_with_clip_id']=previous['clip_id']
            items.append(dict(option,id='shot:'+uid+':'+str(cursor),kind='shot',start_ms=cursor,end_ms=cursor+take,duration_ms=take,
                text_ids=[uid],phase=unit.get('phase'),narrative_plan=narrative,visual_progression=unit.get('visual_progression'),alternatives=[],coverage_fallback=fallback))
            if unit.get('phase')=='main':family_used=story.family(c)
            used.setdefault(c['asset_id'],[]).append((lo,source_end));used_groups.add(visual_group(c));blocked.update(c.get('visual_conflicts',[]));cursor+=take;last_asset=c['asset_id']
            if c.get('garment_key'):used_garments.add(c['garment_key'])
            if wanted and c['clip_id']==wanted:preferred_cursor+=1
            elif wanted and not any(x[1]['clip_id']==wanted for x in choices):preferred_cursor+=1
    items.sort(key=lambda x:x['start_ms'])
    validate_timeline(items,project['duration_ms'])
    # Same-duration shot options are separate from variable-duration paragraph recommendations.
    for item in items:
        if item['kind']!='shot':continue
        other={}
        for i in items:
            if i is item or i['kind']=='gap':continue
            other.setdefault(i['asset_id'],[]).append((i['source_start_ms'],i['source_end_ms']))
        other_groups={i.get('visual_group_id') for i in items if i is not item and i['kind']!='gap'}
        other_blocked={cid for i in items if i is not item for cid in i.get('visual_conflicts',[])}
        alts=[];seen={item['clip_id']}
        alternative_rows=pools.get(item['text_ids'][0],[]) if top_k>1 else []
        if ending_unit and item['end_ms']==project['duration_ms']:
            from app.video.video_story_ending import visual_state
            alternative_rows=sorted(alternative_rows,key=lambda c:visual_state(c,catalog)!=ending_unit.get('ending_state'))
        for c in alternative_rows:
            if c['clip_id'] in seen or visual_group(c) in other_groups or c.get('visual_key',c['clip_id']) in other_blocked:continue
            spans=source_ranges(c,other)
            span=next(((a,b) for a,b in spans if b-a>=item['duration_ms']),None)
            if span:
                alts.append(candidate_option(c,span[0],span[0]+item['duration_ms'],c.get('reason')));seen.add(c['clip_id'])
            if len(alts)>=top_k-1:break
        item['alternatives']=alts
    shortage=sum(i['duration_ms'] for i in items if i['kind']=='gap')
    ending_observations=[]
    actual_ending_state=None
    if terminal and not shortage:
        from app.video.video_story_ending import validate_execution,visual_state
        ending_observations=validate_execution(items,ending_unit,catalog)
        last=items[-1];last_clip=catalog_by_id.get(last.get('clip_id'))
        if last_clip:actual_ending_state=visual_state(dict(last_clip,source_start_ms=last['source_start_ms'],source_end_ms=last['source_end_ms']),catalog)
    shortage_reason=('本条配画方案的可用动作还差 ' if any(u.get('narrative_plan') for u in units) else '满足视觉互斥和可用范围的画面还缺 ')+str(round(shortage/1000,3))+' 秒，请增加适合本段的候选或重新匹配'
    recommendations=[]
    for unit in units:
        candidates=pools.get(unit['unit_id'],[])[:top_k]
        recommendations.append(dict(unit_id=unit['unit_id'],segment_ids=unit['segment_ids'],text=unit['original_text'],
            phase=unit.get('phase'),phase_label=unit.get('phase_label'),visual_progression=unit.get('visual_progression'),
            start_ms=unit['estimated_start_ms'],end_ms=unit['estimated_end_ms'],top_k=top_k,
            candidates=[dict(candidate_option(c,c['start_ms'],c['end_ms']),rank=n+1,relation=c.get('relation','support')) for n,c in enumerate(candidates)],
            preferred_clip_ids=preferences.get(unit['unit_id'],[]),
            used_item_ids=[i['id'] for i in items if unit['unit_id'] in i['text_ids'] and i['kind']=='shot']))
    balance=dict(outfit_ms=0,detail_ms=0,service_ms=0,context_ms=0);outfits=set()
    for item in items:
        c=catalog_by_id.get(item.get('clip_id'))
        if c:
            kind=story.display_kind(c);balance[kind+'_ms']+=item['duration_ms']
            if kind=='outfit':outfits.add(c['asset_id'])
    balance['outfit_sources']=len(outfits)
    return dict(version=VERSION,matching_profile='fast',top_k=top_k,units=units,items=items,recommendations=recommendations,visual_balance=balance,
        shots=[i for i in items if i['kind']=='shot'],gaps=[i for i in items if i['kind']=='gap'],matched_count=sum(i['kind']=='shot' for i in items),
        gap_count=sum(i['kind']=='gap' for i in items),shortage_ms=shortage,available_unique_ms=available,required_free_ms=required,
        plan_complete=shortage==0,review_pending=False,ending=dict(state=actual_ending_state or ending_unit['ending_state'],requested_state=ending_unit['ending_state'],purpose=ending_unit['ending_purpose'],clip_id=items[-1].get('clip_id'),protected=bool(terminal),
            anchor_kept=bool(terminal and items[-1].get('clip_id')==terminal['clip_id']),adjustments=ending_unit.get('ending_adjustments',[]),quality_observations=ending_observations) if ending_unit else None,
        unresolved_issues=[] if not shortage else [dict(id='source-shortage',issue_type='time',reason=shortage_reason)])


def check_offline_option(db,option):
    """Validate persisted offline provenance without claiming a new visual review."""
    proof=option.get('analysis_provenance',{})
    from json import loads
    creative_id='creative:'+option['fingerprint']
    if proof.get('analysis_id')==creative_id and proof.get('clip_id','').startswith('creative:'):
        if not 0<=option['source_start_ms']<option['source_end_ms']<=option['source_duration_ms']:
            raise ValueError('推荐区间超出素材时长')
        return
    source_id='reviewed:'+option['fingerprint']
    if proof.get('analysis_id')==source_id and proof.get('clip_id','').startswith(source_id+':'):
        key=proof['clip_id'][len(source_id)+1:]
        row=db.execute('SELECT body FROM material_clip_reviews WHERE asset_id=? AND analysis_id=? AND clip_id=?',
                       (option['asset_id'],source_id,key)).fetchone()
        review=loads(row['body']) if row else {}
        if (review.get('status')!='approved' or not review.get('sequence_role')
                or not review['start_ms']<=option['source_start_ms']<option['source_end_ms']<=review['end_ms']):
            raise ProjectConflict('已确认的同套片段已变化，请重新匹配')
        return
    row=db.execute("SELECT asset_id,fingerprint,body,status FROM production_visual_runs WHERE id=?",(proof.get('analysis_id'),)).fetchone()
    if row is None or row['status']!='done' or row['asset_id']!=option['asset_id'] or row['fingerprint']!=option['fingerprint']:
        raise ProjectConflict('素材离线分析已变化，请重新匹配')
    clips=loads(row['body']).get('clips',[])
    expected=proof.get('analysis_id','')+':'
    clip=next((c for c in clips if expected+c['clip_id']==proof.get('clip_id')),None)
    if clip is None or not clip['start_ms']<=option['source_start_ms']<option['source_end_ms']<=clip['end_ms']:
        raise ValueError('推荐区间超出已有离线分析片段')
