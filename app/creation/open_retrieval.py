"""Open semantic recall with grounded per-source evidence, no taxonomy gate."""
import re
from app.creation.creative_engine import call_json
from app.creation.corpus_learning import batches, digest
from collections import OrderedDict
from threading import Lock

_CACHE=OrderedDict()
_CACHE_LOCK=Lock()


def _engagement(row):
    m=row.get('metrics') or {}
    return int(m.get('shares') or 0)*3+int(m.get('favorites') or 0)*2+int(m.get('likes') or 0)


def _is_substantial_oral(row):
    text=re.sub(r'[\s\W_]+','',row.get('content') or '')
    return len(text)>=60


def _interleave_authors(sids,by_id,preferred_authors):
    if len(preferred_authors)<2:return sids
    pref_set=set(preferred_authors)
    buckets={a:[] for a in preferred_authors}
    others=[]
    for sid in sids:
        a=(by_id[sid].get('author') or '')
        if a in pref_set and _is_substantial_oral(by_id[sid]):
            buckets[a].append(sid)
        else:
            others.append(sid)
    result=[]
    while any(buckets.values()):
        for a in preferred_authors:
            if buckets[a]:result.append(buckets[a].pop(0))
    result.extend(others)
    return result


def _validated(items,by_id,limit):
    result={}
    if not isinstance(items,list):raise ValueError('语义召回列表无效。')
    for item in items[:limit]:
        if not isinstance(item,dict):continue
        sid=item.get('source_id');q=item.get('quote');why=item.get('reason');score=item.get('score')
        if (isinstance(sid,str) and sid in by_id and isinstance(q,str) and len(q.strip())>=4
            and q in by_id[sid]['content'] and isinstance(why,str) and why.strip()
            and type(score) is int and 0<=score<=100):
            result[sid]={'score':score,'quote':q,'reason':why.strip()[:400]}
    return result


def select_references(normalized,rows,trace,llm,prompt,recent,limit):
    request=normalized['request'];specified=request.get('reference_source_id')
    guide=normalized.get('style_preset_guide') or {}
    preferred_authors=list(guide.get('preferred_authors') or [])
    pref_set=set(preferred_authors)
    by_id={r['source_id']:r for r in rows};content={};style={};status='semantic'
    if not rows:return [],[],'no_material'
    # Deduplicate exact originals for recall, while respecting an explicitly selected source
    # and placing preferred benchmark authors' substantial viral oral scripts first.
    def _is_pref_oral(r):return bool(pref_set and (r.get('author') or '') in pref_set and _is_substantial_oral(r))
    seen=set();unique=[]
    for row in sorted(rows,key=lambda r:(r['source_id']!=specified,not _is_pref_oral(r),-_engagement(r) if _is_pref_oral(r) else 0,r['source_id'])):
        key=''.join(row['content'].split())
        if key not in seen:seen.add(key);unique.append(row)
    rows=unique
    inputs=[{'source_id':r['source_id'],'author':r.get('author',''),'content':r['content']} if preferred_authors else {'source_id':r['source_id'],'content':r['content']} for r in rows]
    provider=getattr(llm,'llm',llm)
    settings=provider.get() if hasattr(provider,'get') else {}
    fingerprint={k:settings.get(k) for k in ('model','base_url') if settings.get(k)} if isinstance(settings,dict) else {}
    cache_key=digest([request,normalized['writing_contract']['conditions'],preferred_authors,inputs,prompt,fingerprint]) if fingerprint else None
    with _CACHE_LOCK:
        cached=_CACHE.get(cache_key) if cache_key else None
        if cached is not None:_CACHE.move_to_end(cache_key)
    if cached is not None:
        content,style=cached;status='cached'
    else:
        try:
            if llm is None or not prompt:raise ValueError('未配置语义召回模型')
            # Full originals, not only the fixed-label shortlist. Chunk by context size.
            for group in batches(inputs):
                payload={'request':request,'explicit_conditions':normalized['writing_contract']['conditions'],'originals':group}
                if preferred_authors:payload['preferred_authors']=preferred_authors
                parsed=call_json(llm,prompt,payload,6500)
                if not isinstance(parsed,dict) or set(parsed)!={'content','expression'}:raise ValueError('语义召回格式无效。')
                subset={r['source_id']:r for r in group}
                found=_validated(parsed['content'],subset,max(12,limit));examples=_validated(parsed['expression'],subset,9)
                content.update(found);style.update(examples)
                if len(found)!=len(parsed['content']) or len(examples)!=len(parsed['expression']):status='fallback'
            if cache_key and status=='semantic':
                with _CACHE_LOCK:
                    _CACHE[cache_key]=(content,style);_CACHE.move_to_end(cache_key)
                    while len(_CACHE)>32:_CACHE.popitem(last=False)
        except (ValueError,RuntimeError,OSError) as exc:
            status='fallback'
            if hasattr(llm,'note'):llm.note('retrieval',{'message':'语义召回未完整完成，保留已核实引用，其他素材仅作表达参考','error':str(exc)[:300]})
    # No promotion from style to content. A requested original is respected but
    # remains expression-only when actual content relevance was not established.
    def content_rank(sid):
        base=content[sid]['score']
        bonus=18 if (_is_pref_oral(by_id[sid]) and base>=45) else 0
        return (-(base+bonus),-_engagement(by_id[sid]) if bonus else 0,recent.get(sid,0),sid)
    def style_rank(sid):
        pref=_is_pref_oral(by_id[sid])
        return (not pref,-style[sid]['score'],-_engagement(by_id[sid]) if pref else 0,recent.get(sid,0),sid)
    chosen=sorted(content,key=content_rank)[:limit]
    if specified in content and specified not in chosen:chosen=[specified]+chosen[:max(0,limit-1)]
    rest=[sid for sid in sorted(style,key=style_rank) if sid not in chosen]
    # Add neutral / benchmark expression examples only as necessary; never claim content relevance.
    kind=request.get('content_type');directions=request.get('directions',{})
    expression_keys={f['key'] for f in normalized['field_catalog']['fields'] if f['match_group']=='expression'}
    def fallback_rank(sid):
        row=by_id[sid];hits=sum(len(set(directions.get(k,[]))&set(row.get('signals',{}).get(k,[]))) for k in expression_keys)
        pref=_is_pref_oral(row)
        return (not pref,-_engagement(row) if pref else 0,bool(kind and kind not in row.get('content_types',[])),-hits,recent.get(sid,0),sid)
    rest.extend(sid for sid in sorted((r['source_id'] for r in rows),key=fallback_rank) if sid not in chosen and sid not in rest)
    if len(preferred_authors)>=2:
        rest=_interleave_authors(rest,by_id,preferred_authors)
    if specified and specified not in chosen:rest=[specified]+[sid for sid in rest if sid!=specified]
    rest=rest[:9]
    for t in trace:
        sid=t['source_id'];match=content.get(sid);expr=style.get(sid)
        t.update(eligible=bool(match),reference_scope='demand_reference' if match else 'expression_only',
                 match_level='原文内容语义相关' if match else '仅供表达参考',
                 reason=match['reason'] if match else expr['reason'] if expr else '指定原文，仅借表达' if sid==specified else '未确认内容相关，仅借语言与叙述方式',
                 reasons=[] if match else ['未确认具体内容关联'],
                 semantic_evidence=match or expr,primary_match=False,audience_complete=False)
    return [by_id[sid] for sid in chosen],[by_id[sid] for sid in rest],status
