"""Parse one copy-led story plan into the existing units and candidate pools."""
import copy
import math
import re

from app.production.production_intents import clean_prose


def prose(value, name='', limit=1000, fallback='展示素材中的主体与动作'):
    """Annotation cleanup never discards usable footage or requests a rewrite."""
    for text in (value,fallback):
        if isinstance(text,str):
            result=clean_prose(text)[0]
            if result:return result[:limit]
    return '展示素材中的主体与动作'


def number(value,default):
    try:
        result=float(value)
        return round(result) if math.isfinite(result) and not isinstance(value,bool) else default
    except (ValueError,TypeError,OverflowError):return default


def facts(clip,selected=None):
    use=next((u for u in clip.get('suitable_contents',[]) if u.get('use_id')==selected),{})
    for key in ('editing_method','matching_reason','visual_basis','content'):
        if isinstance(use.get(key),str) and clean_prose(use[key])[0]:return clean_prose(use[key])[0]
    return prose(clip.get('visual_content'))


def local_rows(text,catalog,hook_ids=()):
    hook_ids=set(hook_ids or ())
    def tokens(value):
        chars=re.findall(r'[\u4e00-\u9fff]|[a-z0-9]+',value.lower())
        return set(chars)|{a+b for a,b in zip(chars,chars[1:])}
    query=tokens(text)
    return sorted(catalog,key=lambda c:(c['clip_id'] not in hook_ids,-len(query&tokens(c.get('visual_content','')+' '+' '.join(u.get('content','') for u in c.get('suitable_contents',[]))))))


def candidate(clip,choice,duration):
    from app.video.video_fast_matching import source_ranges
    result=copy.deepcopy(clip);result.pop('source_start_ms',None);result.pop('source_end_ms',None)
    uses=clip.get('suitable_contents',[]);selected=choice.get('use_id')
    if not isinstance(selected,str):selected=None
    if selected not in {u.get('use_id') for u in uses}:selected=uses[0]['use_id'] if uses else None
    result.update(selected_use_id=selected,matched_uses=[],narrative_plan=True,continuous_process=False,relation='support')
    spans=source_ranges(result,{})
    if not spans:
        result['selected_use_id']=None;spans=source_ranges(result,{})
    if not spans:return None
    wanted=max(1,min(duration,number(choice.get('duration_ms'),min(6000,duration))))
    if 'source_start_ms' in choice or 'source_end_ms' in choice:
        a=number(choice.get('source_start_ms'),spans[0][0]);b=number(choice.get('source_end_ms'),a+wanted)
        overlap=[(max(lo,a),min(hi,b)) for lo,hi in spans if max(lo,a)<min(hi,b)]
        if overlap:lo,hi=max(overlap,key=lambda span:span[1]-span[0])
        else:
            lo,hi=max(spans,key=lambda span:span[1]-span[0]);lo=max(lo,min(a,hi-min(wanted,hi-lo)))
            hi=min(hi,lo+wanted)
        result.update(source_start_ms=lo,source_end_ms=hi)
        wanted=min(wanted,hi-lo)
    result.update(planned_duration_ms=wanted,reason=prose(choice.get('reason'),'配画方法',fallback=facts(clip,result['selected_use_id'])))
    return result


def extend_outfit(prepared,duration):
    from app.video.video_fast_matching import source_ranges
    from app.video.video_garment_sequence import action
    if action(prepared) in ('display_fold','arrange','fold'):return prepared
    base=dict(prepared);base.pop('source_start_ms',None);base.pop('source_end_ms',None)
    if max((hi-lo for lo,hi in source_ranges(base,{})),default=0)<6000:base.update(selected_use_id=None,matched_uses=[])
    span=next(((lo,hi) for lo,hi in source_ranges(base,{}) if hi-lo>=6000),None)
    if span:
        length=min(duration,8000,span[1]-span[0]);start=max(span[0],min(prepared.get('source_start_ms',span[0]),span[1]-length))
        prepared.update(source_start_ms=start,source_end_ms=start+length,planned_duration_ms=length,selected_use_id=base.get('selected_use_id'))
    return prepared


def parse(project,response,catalog,hook_candidate_ids=None,require_ending=False,facts_catalog=None,visual_targets=None):
    """Anchor paragraphs to original sentences; retain model order and evidence."""
    from app.video.video_fast_matching import source_ranges
    from app.video.video_fast_matching import union_length
    response=response if isinstance(response,dict) else {}
    paragraphs=response.get('paragraphs')
    segments=project['segments'];by_segment={s['id']:i for i,s in enumerate(segments)}
    paragraphs=[p for p in paragraphs if isinstance(p,dict)] if isinstance(paragraphs,list) else []
    if not paragraphs:paragraphs=[{}]
    if len(paragraphs)>8:paragraphs=[*paragraphs[:7],paragraphs[-1]]
    paragraph_refs={}
    for row in paragraphs:
        values=row.get('candidates',[])
        for cid in {c.get('clip_id') for c in values if isinstance(c,dict) and isinstance(c.get('clip_id'),str)} if isinstance(values,list) else ():
            paragraph_refs[cid]=paragraph_refs.get(cid,0)+1
    existing={c['clip_id']:c for c in catalog};units=[];pools={};cursor=0
    for n,row in enumerate(paragraphs):
        if cursor>=len(segments):break
        last=by_segment.get(row.get('last_segment_id')) if isinstance(row.get('last_segment_id'),str) else None
        if n==len(paragraphs)-1:last=len(segments)-1
        if last is not None and last<cursor:continue
        if last is None:last=cursor
        covered=segments[cursor:last+1];uid='N'+str(len(units)+1)
        duration=covered[-1]['end_ms']-covered[0]['start_ms'];original=''.join(s['text'] for s in covered)
        choices=row.get('candidates');choices=choices if isinstance(choices,list) else []
        chosen=[];seen=set()
        for choice in choices:
            if not isinstance(choice,dict) or not isinstance(choice.get('clip_id'),str):continue
            cid=choice['clip_id'];c=existing.get(cid)
            if c is None:continue
            if cid in seen:
                from app.video.video_story_template import display_kind
                whole_outfit=bool(visual_targets) and display_kind(c)=='outfit'
                if chosen and chosen[-1]['clip_id']==cid and (whole_outfit or chosen[-1].get('selected_use_id')==choice.get('use_id')):
                    previous=chosen[-1];next_choice=candidate(c,choice,duration)
                    if next_choice:
                        requested=min(duration,previous['planned_duration_ms']+next_choice['planned_duration_ms'])
                        base=dict(previous);base.pop('source_start_ms',None);base.pop('source_end_ms',None)
                        if whole_outfit:base.update(selected_use_id=None,matched_uses=[])
                        span=next(((lo,hi) for lo,hi in source_ranges(base,{}) if hi-lo>=requested),None)
                        if span:
                            end=min(span[1],max(previous.get('source_end_ms',span[0]),next_choice.get('source_end_ms',span[0])))
                            end=max(end,span[0]+requested)
                            previous.update(source_start_ms=end-requested,source_end_ms=end,planned_duration_ms=requested)
                            if whole_outfit:previous.update(selected_use_id=None,matched_uses=[])
                        elif next_choice.get('source_end_ms',0)>previous.get('source_end_ms',0):chosen[-1]=next_choice
                continue
            prepared=candidate(c,choice,duration)
            if prepared:prepared['model_selected']=True;chosen.append(prepared);seen.add(cid)
        # Preserve valid model choices, supplement only an actual capacity gap.
        if visual_targets:
            from app.video.video_story_template import display_kind
            from app.video.video_garment_sequence import prepare_motion
            for prepared in chosen:
                prepare_motion(prepared,duration)
                if display_kind(prepared)=='outfit' and prepared['planned_duration_ms']<6000 and paragraph_refs.get(prepared['clip_id'],0)==1:
                    extend_outfit(prepared,duration)
        capacity=sum(max(b-a for a,b in source_ranges(c,{})) for c in chosen)
        if not chosen or capacity<duration:
            for c in local_rows(original,catalog,hook_candidate_ids if n==0 else ()):
                if c['clip_id'] in seen:continue
                prepared=candidate(c,{},duration)
                if prepared:
                    chosen.append(prepared);seen.add(c['clip_id']);capacity+=max(b-a for a,b in source_ranges(prepared,{}))
                if capacity>=duration:break
        fallback=facts(chosen[0],chosen[0].get('selected_use_id')) if chosen else '展示本店的现有画面'
        purpose=prose(row.get('purpose'),'文案表达',240,fallback=prose(original,fallback=fallback))
        progression=prose(row.get('visual_progression'),'画面推进',600,fallback=fallback)
        phase='opening' if n==0 and len(paragraphs)>1 else 'closing' if n==len(paragraphs)-1 and len(paragraphs)>1 else 'main'
        units.append(dict(unit_id=uid,id=uid,narrative_plan=True,phase=phase,phase_label=purpose,
            segment_ids=[s['id'] for s in covered],first_segment_id=covered[0]['id'],last_segment_id=covered[-1]['id'],
            original_text=original,expression_intent=purpose,intent=purpose,
            visual_requirement=progression,visual_progression=progression,
            estimated_start_ms=covered[0]['start_ms'],estimated_end_ms=covered[-1]['end_ms']))
        if visual_targets:
            from app.video.video_story_template import display_kind
            units[-1]['visual_targets']=dict(visual_targets)
            # A copy paragraph can carry the customer's background while the
            # picture has already moved into different complete outfits.
            for c in local_rows(original,catalog):
                intro=covered[0]['start_ms']<visual_targets['intro_ms'] and c['clip_id'] in (hook_candidate_ids or [])
                display=covered[0]['start_ms']<visual_targets['display_end_ms'] and display_kind(c) in ('outfit','detail')
                if c['clip_id'] not in seen and (intro or display):
                    prepared=candidate(c,{},duration)
                    if prepared:prepare_motion(prepared,duration)
                    if prepared and display_kind(prepared)=='outfit':extend_outfit(prepared,duration)
                    if prepared:chosen.append(prepared);seen.add(c['clip_id'])
            if covered[0]['start_ms']<visual_targets['intro_ms'] and hook_candidate_ids:
                units[-1].update(hook_candidate_ids=list(hook_candidate_ids),hook_end_ms=visual_targets['intro_ms'])
        elif n==0 and hook_candidate_ids:
            units[-1].update(hook_candidate_ids=list(hook_candidate_ids),hook_end_ms=segments[0]['end_ms'])
        pools[uid]=chosen;cursor=last+1
    ending=response.get('ending')
    if require_ending or ending is not None:
        from app.video.video_story_ending import resolve,visual_state
        if not isinstance(ending,dict) and pools[units[-1]['unit_id']]:
            rows=pools[units[-1]['unit_id']]
            eligible=[c for c in rows if max(b-a for a,b in source_ranges(c,{}))>=min(3000,project['duration_ms'])] or rows
            preferred={'purchase_complete':0,'customer_response':1,'store_atmosphere':2,'outfit_complete':3}
            anchor=min(eligible,key=lambda c:(preferred.get(visual_state(c,facts_catalog or catalog),4),max(b-a for a,b in source_ranges(c,{}))))
            other=[c for c in catalog if c['clip_id']!=anchor['clip_id']]
            anchor['planned_duration_ms']=max(anchor['planned_duration_ms'],project['duration_ms']-union_length(other,{}))
            ending=dict(state=visual_state(anchor,facts_catalog or catalog),clip_id=anchor['clip_id'],use_id=anchor.get('selected_use_id'),purpose=facts(anchor,anchor.get('selected_use_id')))
        resolved=resolve(units,pools,ending,facts_catalog if facts_catalog is not None else catalog)
        if resolved:
            anchor=resolved['anchor'];purpose=resolved['purpose']
            purpose=clean_prose(purpose)[0] if isinstance(purpose,str) else ''
            units[-1].update(ending_state=resolved['state'],ending_purpose=purpose or units[-1]['expression_intent'],
                ending_clip_id=anchor['clip_id'],ending_use_id=anchor.get('selected_use_id'),ending_duration_ms=resolved['length'],ending_adjustments=resolved['adjustments'])
    return units,pools
