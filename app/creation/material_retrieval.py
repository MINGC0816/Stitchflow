"""Content first, language second. No picture-dependency filter on originals."""
from app.analysis.audience_schema import as_list
from app.analysis.audience_fields import meaningful_values, person_fields
from app.analysis.material_schema import OCCUPATION_PARENT, expand_identity as _expand_identity


def expand_identity(recall_field, values):
    """A pick of 中学老师 also matches cases tagged with its coarse parent 老师.

    Only applied to the identity dimension: other dimensions have no taxonomy.
    """
    return _expand_identity(values)

def retrieve_material(normalized,knowledge,*,recent=None,limit=6,llm=None,prompt=None):
    rows=[r for r in knowledge if '无效素材' not in r['content_types']]
    request=normalized['request'];recent=recent or {}
    fields={f['key']:f for f in normalized['field_catalog']['fields']}
    recall={k:f for k,f in fields.items() if 'recall' in f['uses']}
    content=[k for k,f in recall.items() if f['match_group']!='expression' and k!='content_type']
    expression=[k for k,f in recall.items() if f['match_group']=='expression' and k!='content_type']
    identity_fields=[k for k in content if fields[k]['match_group']=='audience']
    bound=set(person_fields(fields))
    directions={k:meaningful_values(recall[k],v) for k,v in {**normalized.get('signals',{}),**request['directions']}.items() if k in recall}
    if 'audience_identity' in directions:
        directions['audience_identity']=meaningful_values(recall['audience_identity'],expand_identity('audience_identity',directions['audience_identity']))
    wanted={k:directions[k] for k in content if directions.get(k)}
    wanted={k:v for k,v in wanted.items() if v}
    kind=request['content_type'];chosen=request.get('reference_source_id')
    if chosen and chosen not in {r['source_id'] for r in rows}:raise ValueError('指定参考不存在或属于无效素材。')
    trace=[]
    for row in rows:
        profiles=[p['fields'] for p in row.get('audience_profiles',[]) if '主要穿衣人' in p['roles']]
        profiles.extend(p['fields'] for p in row.get('recommended_audience',[]))
        def score_profile(profile):
            identity=sum(len(set(wanted.get(k,[]))&set(as_list(profile.get(k)))) for k in identity_fields)
            complete=sum(set(v).issubset(as_list(profile.get(k))) for k,v in wanted.items())
            hits=sum(len(set(v)&set(as_list(profile.get(k)))) for k,v in wanted.items())
            return identity,complete,hits
        best=max(profiles,key=score_profile,default={})
        supported={**row['signals'],**{k:as_list(best.get(k)) for k in content if k in bound}} if row.get('material_schema') and profiles else {**row['signals'],**{k:as_list(best.get(k)) for k in identity_fields}}
        # New analyses bind all four content dimensions to the same person.
        overlaps={k:sorted(set(v)&set(supported.get(k,[]))) for k,v in wanted.items()}
        identity=any(overlaps.get(k) for k in identity_fields)
        needs=sum(bool(overlaps.get(k)) for k in content if k not in identity_fields)
        hits=sum(len(v) for v in overlaps.values())
        explicit=row['source_id']==chosen
        eligible=bool(not wanted or identity or needs or explicit)
        scope='whole_story' if identity or not wanted else 'demand_reference'
        if not eligible:scope='expression_only'
        expression_hits=sum(bool(set(as_list(directions.get(k)))&set(row['signals'].get(k,[]))) for k in expression)
        missing={k:sorted(set(v)-set(supported.get(k,[]))) for k,v in wanted.items() if set(v)-set(supported.get(k,[]))}
        changes=[]
        for c in normalized['writing_contract']['conditions']:
            if c['value'] not in supported.get(c['field'],[]):changes.append({**c,'reference_values':supported.get(c['field'],[]),'action':'adjust' if supported.get(c['field']) else 'add'})
        exclusions={k:sorted(set(meaningful_values(recall[k],v))&set(row['signals'].get(k,[]))) for k,v in normalized.get('exclusions',{}).items() if k in recall and set(meaningful_values(recall[k],v))&set(row['signals'].get(k,[]))}
        matched=[{'field':k,'values':v,'source':'快捷字段重合（非语义关联证明）'} for k,v in overlaps.items() if v]
        item={'source_id':row['source_id'],'case_id':row['source_id'],'name':row['title'],'eligible':eligible,'selected':False,'style_selected':False,
              'matches':matched,'reasons':[] if eligible else ['未命中人群身份、场景、困扰或效果，仅表达相近不足以构成内容关联'],
              'reference_scope':scope,'match_level':'人群大类参考' if identity else '具体需求参考（身份未匹配）' if needs else '自由构思参考' if not wanted else '仅供表达参考',
              'matched_audience_dimensions':int(identity),'audience_complete':identity,'primary_match':identity,
              'missing_audience_conditions':missing,'required_changes':changes,'excluded_reference_values':exclusions,
              'adaptation_required':bool(missing or changes),'category_notice':'大类相同不代表具体职业相同，需核对人物与需求原句。',
              'reason':'；'.join(fields[k]['name']+'：'+'、'.join(v) for k,v in overlaps.items() if v) or '仅供语言、节奏与转述方式参考'}
        trace.append(item)
    # Rank from complete free-text intent and actual originals, not enum-gated candidates.
    from app.creation.open_retrieval import select_references
    selected,style,semantic_status=select_references(normalized,rows,trace,llm,prompt,recent,limit)
    chosen_ids={r['source_id'] for r in selected};style_ids={r['source_id'] for r in style}
    for t in trace:
        t['selected']=t['source_id'] in chosen_ids;t['style_selected']=t['source_id'] in style_ids
        if t['style_selected'] and not t['selected']:t['reference_scope']='expression_only'
    coverage=[{'field':k,'field_name':fields[k]['name'],'value':v,
               'case_count':sum(any(v in as_list(p['fields'].get(k)) for p in row.get('audience_profiles',[]) if '主要穿衣人' in p['roles']) if k in identity_fields else v in row['signals'].get(k,[]) for row in rows)} for k,vs in wanted.items() for v in vs]
    explanation=('找到'+str(len(selected))+'篇内容参考；依据原文理解需求、经历或观点，允许部分匹配。' if selected else '未确认有相关内容案例；按用户要求自主构思，表达参考另列。')
    if semantic_status=='fallback':explanation+='语义召回未完成，本次仅保守使用可核实的内容关联及表达参考。'
    return {'cases':selected,'style_cases':style,'trace':trace,'strategies':[],'writing_references':[],
            'content_type':kind,'primary_audience':None,'audience_conditions':wanted,'audience_coverage':coverage,
            'status':'cases_selected' if selected else 'no_relevant_case','explanation':explanation,
            'exact_audience_count':sum(t['eligible'] and t['primary_match'] for t in trace),
            'selection_policy_version':'open_semantic_v2','semantic_status':semantic_status,'match_levels':list(dict.fromkeys(t['match_level'] for t in trace if t['selected']))}
