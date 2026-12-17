"""Prepare reference inputs locally; writing needs no separate planning call."""
import copy
import re
from app.creation.style_presets import slot_guidance

def _terms(text):
    text=re.sub(r"[^\w]", "",text)
    return {text[i:i+3] for i in range(max(0,len(text)-2))}

def _similar(a,b):
    return len(a&b)/max(1,len(a|b))


def writing_slots(normalized,context,fits,count):
    if count<1:return []
    content=context['cases'];style=context.get('style_cases',[])
    pool=list({r['source_id']:r for r in [*content,*style]}.values())
    focus=normalized['writing_contract']['focus_options'];slots=[]
    specified=normalized['request'].get('reference_source_id')
    terms={r['source_id']:_terms(r['content']) for r in pool}
    allocated=[[] for _ in range(count)];used=set()
    # Only an explicit user-selected reference may be shared across drafts.
    for row in pool:
        if row['source_id']==specified:
            for refs in allocated:refs.append(row)
            used.add(specified)
    def relevance(row,candidates):
        evidence=fits[row['source_id']].get('semantic_evidence') or {}
        score=evidence.get('score')
        if type(score) is int:return score
        scores=[(fits[r['source_id']].get('semantic_evidence') or {}).get('score') for r in candidates]
        base=min((s for s in scores if type(s) is int),default=105)-5
        return base-5*candidates.index(row)
    def add_best(index,candidates):
        available=[r for r in candidates if r['source_id'] not in used]
        if not available:return False
        def rank(row):
            sid=row['source_id']
            similarity=max((_similar(terms[sid],terms[r['source_id']]) for r in allocated[index]),default=0)
            return -relevance(row,candidates)+6*similarity,candidates.index(row)
        row=min(available,key=rank)
        allocated[index].append(row);used.add(row['source_id'])
        return True
    # Deal references round by round so each draft gets its own content basis
    # before any draft takes additional sources. Never reuse originals to fill up.
    guide=normalized.get('style_preset_guide') or {}
    preferred_authors=list(guide.get('preferred_authors') or [])
    reference_goal=5 if count==1 else min(4,max(3,len(pool)//count))
    for round_index in range(reference_goal):
        for index,refs in enumerate(allocated):
            if len(refs)>round_index:continue
            # When benchmark authors are configured, ensure each draft gets balanced viral style examples
            # from each preferred author before filling remaining slots.
            added=False
            if preferred_authors and round_index>=max(1,reference_goal-len(preferred_authors)):
                present_authors={r.get('author') for r in refs}
                for author in preferred_authors:
                    if author in present_authors:continue
                    author_style=[r for r in style if r.get('author')==author]
                    author_content=[r for r in content if r.get('author')==author]
                    if add_best(index,author_content) or add_best(index,author_style):
                        added=True;break
            if added:continue
            candidates=style if round_index==reference_goal-1 and style else content
            if not add_best(index,candidates):
                add_best(index,content if candidates is style else style)
    for i,ordered in enumerate(allocated):
        refs=[{**{k:r[k] for k in ('source_id','title','content','author')},
            'reference_fit':fits[r['source_id']],'expression_spans':r.get('expression_spans',[]),'person_evidence':[{'roles':p.get('roles',[]),'evidence':p.get('evidence','')} for p in r.get('audience_profiles',[])]} for r in ordered]
        slot_role,slot_guide=slot_guidance(normalized.get('style_preset'),i,count,normalized)
        slot={'plan_id':'P'+str(i+1),'generation_position':i+1,'name':f'文案 {i+1:02}',
            'creative_angle':slot_role or '按本次要求创作','main_focus':focus[i%len(focus)] if focus else None,
            'strategy_id':None,'strategy_name':None,'reference_sources':refs,
            'reference_source_ids':[r['source_id'] for r in refs],
            'required_reference_source_id':specified,
            'workflow':'direct_writing_v1'}
        if slot_role and slot_guide:
            slot['style_slot_role']=slot_role
            slot['style_slot_guidance']=slot_guide
        set_references(slot,refs)
        slots.append(slot)
    return slots


def set_references(slot,refs):
    slot['reference_sources']=copy.deepcopy(refs)
    slot['reference_source_ids']=[r['source_id'] for r in refs]
    if refs:
        first=refs[0];slot['style_reference']={k:first[k] for k in ('source_id','title','content','author')}
        slot['reference_fit']=first['reference_fit']
    slot['writing_references']=[{'reference_id':r['source_id'],'source_id':r['source_id'],
        'title':r['title'],'quote':r['content'],'reference_scope':r['reference_fit']['reference_scope'],
        'technique':'学习故事推进、口语、节奏和反馈，具体服饰不照搬',
        'application':'本次文案表达参考'} for r in refs]


def consume_metadata(slots,parsed,valid_ids):
    """Optional display metadata must never invalidate otherwise usable copy."""
    if not isinstance(parsed,dict) or not isinstance(parsed.get('drafts'),list):return
    by_id={p['plan_id']:p for p in slots}
    for value in parsed['drafts']:
        if not isinstance(value,dict):continue
        pid=value.get('plan_id')
        if not isinstance(pid,str) or pid not in valid_ids:continue
        slot=by_id[pid]
        for key,limit in [('name',80),('creative_angle',300)]:
            text=value.get(key)
            if isinstance(text,str) and text.strip():slot[key]=text.strip()[:limit]
        ids=value.get('reference_source_ids');refs={r['source_id']:r for r in slot['reference_sources']}
        required=slot.get('required_reference_source_id')
        if isinstance(ids,list) and min(3,len(refs))<=len(ids)<=5 and all(isinstance(s,str) and s in refs for s in ids) and len(set(ids))==len(ids) and (not required or required in ids):
            set_references(slot,[refs[s] for s in ids])
