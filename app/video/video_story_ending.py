"""One explicit, footage-backed ending for each copy-led plan."""
import re

STATES=('purchase_complete','outfit_complete','customer_response','store_atmosphere')


def visual_state(candidate,catalog):
    """Prefer a narrow offline child clip over a multi-minute process summary."""
    a=candidate.get('source_start_ms',candidate['start_ms']);b=candidate.get('source_end_ms',candidate['end_ms'])
    local=[c for c in catalog if c['asset_id']==candidate['asset_id'] and c['start_ms']<=a<b<=c['end_ms']]
    clip=min(local,key=lambda c:c['end_ms']-c['start_ms']) if local else candidate
    text=clip.get('visual_content','')
    from app.video.video_story_template import action_role
    role=action_role(clip)
    if role=='parcel':return 'parcel'
    if role=='handover':return 'customer_response'
    if re.search('(顾客|女子|人物|女士|两人|小姐姐).{0,30}(接过|提袋|离开|离店|出门|微笑|笑着|点头|交谈|交流|挥手)|送客|送别|告别|交付',text):return 'customer_response'
    if re.search('包装|纸包|包裹|购物袋|手提袋|装袋|装入|收袋|撑袋|封口|封装|面单|打包|衣包|分装|环包|圆贴|贴签',text) and re.search('衣物|衣服|服装|外套|裤装|上衣|针织|购物袋|手提袋',text):return 'purchase_complete'
    if re.search('全景|门店外观|店门|店铺空间|店内空间|空镜|沿.{0,10}通道|落地窗|窗前|店内过道|接待柜台|接待台|标志墙|收银台|首饰柜',text) and not re.search('双手|手臂|折叠|抚平|翻开|展示者|工作人员|挑选者|取出|取下|手持|提衣|携衣',text):return 'store_atmosphere'
    if re.search('衣物|衣服|服装|搭配|外套|上衣|针织|长裤|裙|裤装',text):
        if re.search('袖口|裤脚|领口|面料|纹理|内里|纽扣',text) and not re.search('整体|整套|成套|布局|陈列|并排|排列|归位|完成|摆齐|正面|轮廓|展开',text):return 'clothing_detail'
        return 'outfit_complete'
    return None


def resolve(units,pools,ending,catalog):
    """Quality hints adjust available footage; uncertainty keeps the model choice."""
    from app.video.video_fast_matching import source_ranges
    unit=units[-1];rows=pools[unit['unit_id']];ending=dict(ending) if isinstance(ending,dict) else {};adjustments=[]
    usable=[c for c in rows if source_ranges(c,{})]
    if not usable:return None
    anchor=next((c for c in usable if c['clip_id']==ending.get('clip_id') and c.get('selected_use_id')==ending.get('use_id')),None)
    if anchor is None:
        anchor=usable[-1];adjustments.append('ending_reference_fallback')
    state=ending.get('state') if ending.get('state') in STATES else visual_state(anchor,catalog)
    def length_for(c):return min(c['planned_duration_ms'],unit['estimated_end_ms']-unit['estimated_start_ms'],max(b-a for a,b in source_ranges(c,{})))
    length=length_for(anchor)
    # Inspect primary, time-bearing choices rather than unused alternatives.
    purchase_seen=False
    for u in units:
        budget=u['estimated_end_ms']-u['estimated_start_ms']-(length if u is unit else 0)
        for c in pools[u['unit_id']]:
            if u is unit and c is anchor:continue
            if budget<=0:break
            take=min(budget,c['planned_duration_ms'],max((b-a for a,b in source_ranges(c,{})),default=0))
            if take>0 and visual_state(c,catalog)=='purchase_complete':purchase_seen=True
            budget-=take
    recap=bool(re.search('回顾|回想|回头看|想起|再看当时|当时|曾经',unit['original_text']))
    actual=visual_state(anchor,catalog)
    if actual and actual!=state:
        state=actual;adjustments.append('ending_label_follows_selected_footage')
    if purchase_seen and actual=='outfit_complete' and not recap:
        replacement=next((c for c in reversed(usable) if visual_state(c,catalog) in ('purchase_complete','customer_response','store_atmosphere')),None)
        if replacement is not None:
            anchor=replacement;state=visual_state(anchor,catalog);actual=state;length=length_for(anchor);adjustments.append('ending_candidate_adjusted')
            # Within a purchase closing, complete outfit discussion before the
            # collection and handover footage already chosen for this paragraph.
            if state=='purchase_complete':rows.sort(key=lambda c:visual_state(c,catalog)=='purchase_complete')
        else:
            adjustments.append('ending_model_choice_kept_available_footage')
    elif actual is None:adjustments.append('ending_visual_type_unknown_model_choice_kept')
    purpose=anchor.get('reason') if adjustments and actual is not None else ending.get('purpose')
    return dict(anchor=anchor,length=length,state=state,purpose=purpose,adjustments=adjustments)


def validate_execution(items,unit,catalog):
    """Record quality observations without discarding a playable composition."""
    if unit.get('ending_state')!='outfit_complete' or re.search('回顾|回想|回头看|想起|再看当时|当时|曾经',unit['original_text']):return []
    by_id={c['clip_id']:c for c in catalog}
    for shot in items[:-1]:
        c=by_id.get(shot.get('clip_id'))
        if c and visual_state(dict(c,source_start_ms=shot['source_start_ms'],source_end_ms=shot['source_end_ms']),catalog)=='purchase_complete':
            return ['purchase_to_outfit_return']
    return []


def alternatives(unit,rows,catalog):
    """Prefer the requested outcome, keeping usable choices as a final fallback."""
    from app.video.video_fast_matching import source_ranges
    state=unit.get('ending_state');result=[];seen=set()
    def rank(c):
        kind=visual_state(c,catalog)
        return 0 if kind==state else 1 if kind in ('customer_response','store_atmosphere') else 2 if kind is None else 3 if kind=='outfit_complete' else 4
    extras=[]
    for c in catalog:
        uses=c.get('suitable_contents',[])
        candidate=dict(c,selected_use_id=uses[0]['use_id'] if uses else None,planned_duration_ms=unit['ending_duration_ms'],reason=c.get('visual_content') or '以本店现有画面承接故事结尾')
        if source_ranges(candidate,{}):extras.append(candidate)
    for c in sorted([*rows,*extras],key=rank):
        if c['clip_id'] in seen:continue
        seen.add(c['clip_id']);result.append(c)
    return result
