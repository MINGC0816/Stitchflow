"""One controlled label, one source quotation, one explicit subject."""
from app.analysis.audience_schema import as_list
from app.analysis.audience_fields import meaningful_values


def validate_enum_evidence(result,fields,text):
    records=result.get('enum_evidence')
    if not isinstance(records,list):return ['新分析须逐项提供枚举依据enum_evidence']
    profiles={p['person_id']:p for p in result['audience_profiles']}
    recommendations={'R'+str(i):r for i,r in enumerate(result.get('recommended_audience',[]),1)}
    managed={(key,label) for key,f in fields.items() if f['type'] in ('single','multi')
             for label in meaningful_values(f,result['managed_fields'][f['group_key']].get(f['name']))}
    covered=set();subjects=set();errors=[];seen=set()
    for item in records:
        if not isinstance(item,dict) or set(item)!={'field','value','subject_type','subject_id','quote'}:
            errors.append('枚举依据字段不完整');continue
        key=item['field'];label=item['value'];kind=item['subject_type'];subject=item['subject_id'];quote=item['quote']
        if isinstance(key,str) and key in fields and isinstance(label,str) and label in fields[key]['values'] and not meaningful_values(fields[key],[label]):continue
        if not all(isinstance(v,str) for v in item.values()) or key not in fields or label not in fields[key]['values']:
            errors.append('枚举依据未引用当前词表');continue
        if not quote.strip() or quote not in text:errors.append('枚举依据须摘录连续原文');continue
        identity=(key,label,kind,subject)
        if identity in seen:errors.append('枚举依据重复');continue
        seen.add(identity)
        if kind=='整篇表达':
            if subject!='document' or fields[key]['match_group']=='audience' or (key,label) not in managed:
                errors.append('整篇表达不能冒充人物身份依据');continue
        elif kind=='明确推荐对象':
            person=recommendations.get(subject)
            if not person or label not in as_list(person['fields'].get(key)):
                errors.append('推荐对象依据与对应人群不一致');continue
            subjects.add((subject,key,label))
        elif kind in ('主要穿衣人','购买人','同行人'):
            person=profiles.get(subject)
            if not person or kind not in person['roles']:
                errors.append('枚举依据引用的人物或角色无效');continue
            if (fields[key]['match_group']=='audience' or fields[key].get('person_bound')) and label not in as_list(person['fields'].get(key)):
                errors.append('人物标签依据与人物字段不一致');continue
            if fields[key]['match_group']!='audience' and (key,label) not in managed:
                errors.append('人物需求依据未对应分析枚举');continue
            subjects.add((subject,key,label))
        else:errors.append('枚举依据主体类型无效');continue
        covered.add((key,label))
    if managed-covered:errors.append('存在没有逐项原句依据的分析枚举')
    required={(identifier,key,label) for identifier,p in {**profiles,**recommendations}.items()
              for key,raw in p['fields'].items() for label in meaningful_values(fields[key],raw)}
    if required-subjects:errors.append('存在没有对应人物或推荐对象依据的人群标签')
    return errors
