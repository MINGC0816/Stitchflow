"""Versioned field configuration shared by audience extraction, forms and retrieval.

The code vocabulary is a seed only. Stable field/enum IDs allow existing analyses
to be projected into a renamed vocabulary without rewriting original results.
"""
import copy
import uuid
from app.analysis.audience_schema import FIELDS, field_groups, as_list

MATCH_GROUPS={'audience':'人群条件','wearing':'穿衣需求','story':'故事情境','expression':'表达偏好'}
EXTRA={'description','match_group','enum_ids','enum_redirects','imports','default_enum_ids','deprecated_enum_ids','identity_enum_ids','empty_enum_ids','person_bound','material_version'}


def meaningful_values(field,raw):
    empty=set(field.get('empty_values',[]))|{'未明确','其他/未明确'}
    return [v for v in as_list(raw) if v not in empty]


def default_match(group,key):
    if key=='focus':return 'expression'
    if key in ('clothing_style','category'):return 'wearing'
    return {'audience':'audience','wearing':'wearing','content':'story','expression':'expression'}.get(group,'expression')


def values(dimension):
    return list(dimension.get('values',[]))+[v for child in dimension.get('subcategories',[]) for v in child['values']]


def seed_groups():
    groups=field_groups()
    for group in groups:
        for dim in group['dimensions']:
            if dim.get('source'):continue
            dim.update(description='',match_group=default_match(group['key'],dim['id']),
                enum_ids={c['value']:c['id'] for c in FIELDS[dim['id']]['choices']},enum_redirects={})
    return groups


def fields_from_groups(groups):
    fields={}
    for group in groups:
        for dim in group['dimensions']:
            if dim.get('source'):continue
            key=dim.get('semantic_key') or dim['id']
            ids=dim.get('enum_ids',{})
            legacy={c['value']:c['id'] for c in FIELDS.get(key,{}).get('choices',[])}
            choices=[]
            categories=dim.get('subcategories') or [{'name':group['name'],'values':dim.get('values',[])}]
            for child in categories:
                for label in child['values']:
                    choices.append({'id':ids.get(label) or legacy.get(label) or dim['id']+'.'+label,
                                    'value':label,'label':label,'category':child['name']})
            fields[key]={'key':key,'id':dim['id'],'name':dim['name'],'type':dim.get('type','multi'),
                'group':group['name'],'group_key':group['key'],'values':[c['value'] for c in choices],
                'choices':choices,'description':dim.get('description',''),
                'match_group':dim.get('match_group') or default_match(group['key'],key),
                'uses':dim.get('uses',['analysis','recall','creation']),
                'role':dim.get('business_role','direction'),'enum_redirects':dim.get('enum_redirects',{}),
                'imports':dim.get('imports',{})}
            fields[key]['person_bound']=dim.get('person_bound',False)
            empty_ids=set(dim.get('empty_enum_ids',[]))
            fields[key]['empty_values']=[c['value'] for c in choices if c['id'] in empty_ids or c['value'] in ('未明确','其他/未明确')]
            if dim.get('material_version'):fields[key]['material_version']=dim['material_version']
            for name in ('default_enum_ids','deprecated_enum_ids','identity_enum_ids'):
                if name in dim:fields[key][name]=list(dim[name])
            if 'default_enum_ids' in dim:
                fields[key]['default_values']=[c['value'] for c in choices if c['id'] in dim['default_enum_ids'] and c['id'] not in dim.get('deprecated_enum_ids',[])]
    return fields


def person_fields(fields):
    return [key for key,f in fields.items() if (f['match_group']=='audience' or f.get('person_bound')) and f['type'] in ('single','multi')]


def normalize_groups(proposed,current,history=()):
    from app.analysis.analysis_fields import validate_fields
    if not isinstance(proposed,list):raise ValueError('请提交完整字段配置。')
    raw=copy.deepcopy(proposed)
    for group in raw:
        for dim in group.get('dimensions',[]):
            for key in EXTRA:dim.pop(key,None)
    clean=validate_fields(raw,current,allow_groups=True)
    old={d['id']:d for g in current for d in g['dimensions']}
    seen_keys=set()
    for original,group in zip(proposed,clean):
        # validate_fields keeps configured group order, not caller order.
        original=next(g for g in proposed if g['key']==group['key'])
        for index,dim in enumerate(group['dimensions']):
            source=original['dimensions'][index];previous=old.get(dim['id'])
            if dim.get('source'):continue
            key=(previous.get('semantic_key') or previous['id']) if previous else 'field_'+dim['id']
            if previous and source.get('semantic_key',key)!=key:raise ValueError('字段标识不可修改，请直接修改展示名称。')
            if key in seen_keys:raise ValueError('字段含义标识重复。')
            seen_keys.add(key);dim['semantic_key']=key
            description=source.get('description','')
            if not isinstance(description,str) or len(description)>1000:raise ValueError('字段说明须为不超过1000字的文本。')
            match=source.get('match_group',default_match(group['key'],key))
            if match not in MATCH_GROUPS:raise ValueError('请选择有效的匹配位置。')
            dim.update(description=description.strip(),match_group=match)
            if dim.get('type') in ('text','number'):dim['uses']=['analysis']
            old_ids=previous.get('enum_ids',{}) if previous else {}
            if previous and not old_ids:
                old_ids={c['value']:c['id'] for c in FIELDS.get(key,{}).get('choices',[])}
            archived={}
            if previous:
                for version in reversed(list(history)):
                    for historical_group in version:
                        for historical in historical_group['dimensions']:
                            if historical['id']==dim['id']:archived.update(historical.get('enum_ids',{}))
            old_ids={**archived,**old_ids}
            incoming=source.get('enum_ids',{})
            if not isinstance(incoming,dict):raise ValueError('枚举标识配置无效。')
            incoming={label.strip():identifier for label,identifier in incoming.items() if isinstance(label,str)}
            assigned={};seen_ids=set()
            for label in values(dim):
                identifier=incoming.get(label) or old_ids.get(label)
                if identifier is not None and identifier not in old_ids.values():raise ValueError('枚举标识不可伪造或跨字段复用。')
                identifier=identifier or dim['id']+'.'+uuid.uuid4().hex
                if identifier in seen_ids:raise ValueError('同一枚举标识不能对应多个名称，请使用合并枚举。')
                seen_ids.add(identifier);assigned[label]=identifier
            dim['enum_ids']=assigned
            redirects=dict(previous.get('enum_redirects',{})) if previous else {}
            incoming_redirects=source.get('enum_redirects',{})
            if not isinstance(incoming_redirects,dict):raise ValueError('枚举合并配置无效。')
            known=set(old_ids.values())|set(redirects)|set(redirects.values())
            for origin,target in incoming_redirects.items():
                if redirects.get(origin)==target:continue
                if origin not in known or target not in seen_ids or origin in seen_ids or origin==target:raise ValueError('枚举合并须选择当前字段中保留的目标枚举。')
                redirects[origin]=target
            for origin in redirects:
                resolve_id(origin,redirects)
            dim['enum_redirects']=redirects
            if previous and previous.get('imports'):dim['imports']=copy.deepcopy(previous['imports'])
            if 'person_bound' in source:
                if type(source['person_bound']) is not bool:raise ValueError('人物归属配置无效。')
                dim['person_bound']=source['person_bound']
            elif previous and 'person_bound' in previous:dim['person_bound']=previous['person_bound']
            if previous and 'material_version' in previous:dim['material_version']=previous['material_version']
            for name in ('default_enum_ids','deprecated_enum_ids','identity_enum_ids','empty_enum_ids'):
                if name in source or previous and name in previous:
                    configured=source.get(name,previous.get(name,[]) if previous else [])
                    if not isinstance(configured,list) or any(not isinstance(v,str) or v not in known|seen_ids for v in configured):raise ValueError('默认或历史枚举配置无效。')
                    dim[name]=list(dict.fromkeys(resolve_id(v,redirects) for v in configured if resolve_id(v,redirects) in seen_ids))
            if key=='content_type':
                if dim.get('type')!='single' or not assigned:raise ValueError('内容形式须保留为至少一项的单选字段。')
                dim['uses']=['analysis','recall','creation']
                dim['match_group']='expression'
    if 'content_type' not in seen_keys:raise ValueError('请保留内容形式字段，其他业务字段可以停用。')
    return clean


def resolve_id(identifier,redirects):
    seen=set()
    while identifier in redirects:
        if identifier in seen:raise ValueError('枚举合并不能形成循环。')
        seen.add(identifier);identifier=redirects[identifier]
    return identifier


def project_values(raw,old_field,field):
    old_ids={c['value']:c['id'] for c in old_field['choices']}
    active={c['id']:c['value'] for c in field['choices']}
    projected=[]
    for value in meaningful_values(old_field,raw):
        if not isinstance(value,str):continue
        identifier=old_ids.get(value)
        if identifier:
            value=active.get(resolve_id(identifier,field.get('enum_redirects',{})))
        elif value not in field['values']:value=None
        if value is not None and value in meaningful_values(field,[value]) and value not in projected:projected.append(value)
    return projected


def aliases_for(fields,history):
    """Old labels resolve only through an explicit stable ID or merge mapping."""
    aliases={key:{} for key in fields}
    for groups in history:
        for key,old_field in fields_from_groups(groups).items():
            if key not in fields:continue
            for value in old_field['values']:
                if value in fields[key]['values']:
                    aliases[key][value]=value
                    continue
                target=project_values([value],old_field,fields[key])
                if target:aliases[key][value]=target[0]
    return aliases
