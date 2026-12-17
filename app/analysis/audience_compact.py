"""Six corpus-backed fields; non-destructive, versioned projection of legacy data."""
import copy
import json
import re
from pathlib import Path
from app.analysis.audience_schema import as_list

VERSION='two_axes_v1'
CORE=('audience_tags','shopping_context','wearing_expectations','content_type','focus','tone')

def simplify_expectations(field):
    """Merge overlapping corpus labels while preserving the surviving IDs."""
    for origin,target in [('优雅气质','显气质'),('商务办公','日常通勤')]:
        if origin not in field['enum_ids'] or target not in field['enum_ids']:continue
        field['enum_redirects'][field['enum_ids'].pop(origin)]=field['enum_ids'][target]
        for category in field['subcategories']:
            if origin in category['values']:category['values'].remove(origin)
    if '日常通勤' in field['enum_ids']:
        field['enum_ids']['上班通勤']=field['enum_ids'].pop('日常通勤')
        for category in field['subcategories']:
            category['values']=['上班通勤' if v=='日常通勤' else v for v in category['values']]
    return field

def compact_groups(groups):
    from app.analysis.audience_fields import fields_from_groups
    old=fields_from_groups(groups)
    def field(key,name,group,description,parts,extra=(),single=False):
        categories=[];ids={};imports={}
        for category,keys in parts:
            labels=[]
            for source in keys:
                previous=old.get(source)
                if not previous:continue
                imports[source]={}
                for choice in previous['choices']:
                    label=choice['value'];identifier=choice['id']
                    # Conservative synonym merges, never collapse distinct traits.
                    rename={'极简克制':'简约大方',
                            '企业经营者':'经营者','个体经营者':'经营者',
                            '亲切聊天':'直白亲切','平实记录':'直白亲切',
                            '情绪感慨':'温暖感慨','克制表达':'克制有审美感','热情推荐':'热情口语'}
                    label=rename.get(label,label)
                    target=ids.get(label,identifier)
                    ids.setdefault(label,target);imports[source][identifier]=target
                    if label not in labels and not any(label in c['values'] for c in categories):labels.append(label)
                # Preserve earlier renames/merges as import paths too.
                for origin,target in previous.get('enum_redirects',{}).items():
                    from app.analysis.audience_fields import resolve_id
                    resolved=resolve_id(target,previous['enum_redirects'])
                    if resolved in imports[source]:imports[source][origin]=imports[source][resolved]
            if labels:categories.append({'name':category,'values':labels})
        if extra:
            labels=[]
            for identifier,label in extra:
                if label not in ids:ids[label]=key+'.'+identifier;labels.append(label)
            if labels:categories.append({'name':'其他' if categories else name,'values':labels})
        all_values=[v for c in categories for v in c['values']]
        return {'id':key,'semantic_key':key,'name':name,'type':'single' if single else 'multi',
                'values':all_values if single else [],'subcategories':[] if single else categories,
                'business_role':'direction','uses':['analysis','recall','creation'],
                'description':description,'match_group':group,'enum_ids':ids,'enum_redirects':{},'imports':imports}
    audience=field('audience_tags','人群标签','audience',
        '同一位主要穿衣人的身份、身材和明确年龄。分组只是方便选择，不从职业推测年龄或身材。推荐某身材能穿不等于顾客具有该身材。',
        [('身份',['occupation','life_role']),('身材',['body_traits']),('年龄（选填）',['age_band'])],
        [('pear','梨形身材'),('legal','法律从业者'),('it','IT从业者'),('overseas','长期海外生活'),('job_seeking','正在求职'),('business_travel','经常出差')])
    state=old.get('life_state',{})
    audience['imports']['life_state']={c['id']:audience['enum_ids'][c['value']] for c in state.get('choices',[]) if c['value'] in audience['enum_ids']}
    context=field('shopping_context','选衣处境','wearing',
        '原文明说的选衣经历或顾虑；不因职业或宝妈身份推测困扰，也不强求每篇出现困扰。',[],
        [('time','时间少、难逛店'),('returns','网购退换折腾'),('fit','难买到合身衣服'),('taste','难遇合审美的衣服'),
         ('pairing','衣服多但不会搭'),('online_gap','担心实物落差'),('pressure','试穿不买有压力'),('price','专柜价格负担高')])
    expectations=field('wearing_expectations','穿衣期待','wearing',
        '原文明确的穿衣效果、风格或使用场合。允许合并同义表述，保留得体、舒适、显瘦等不同需求。',
        [('风格与效果',['clothing_style','wearing_need']),('使用场合',['wearing_scene'])],
        [('change','尝试新风格')])
    simplify_expectations(expectations)
    content=field('content_type','内容类型','expression','按正文判断。逐件讲衣服是商品介绍，即使标题写顾客回购。',
                  [('类型',['content_type'])],single=True)
    focus=field('focus','表达重点','expression','门店希望表达的价值，用于主次与表达选择；不能单独证明人物或需求相关。',
                [('重点',['focus'])])
    tone=field('tone','讲述口吻','expression','依据正文语气选择，留空时沿用参考口吻，不按关键词机械归类。', [('口吻',['tone'])])
    # Comfort/convenience here are customer expectations, not extra promotional
    # sections. Their old choices continue to resolve through stable IDs.
    for label,target_label in [('舒适','舒适自在'),('省心','好搭省心')]:
        target=expectations['enum_ids'][target_label]
        identifier=focus['enum_ids'].pop(label,None)
        if identifier:
            focus['imports']['focus'].pop(identifier,None)
            expectations['imports'].setdefault('focus',{})[identifier]=target
            for category in focus['subcategories']:
                if label in category['values']:category['values'].remove(label)
    source=next(copy.deepcopy(g) for g in groups if any(d.get('source') for d in g['dimensions']))
    result=[{'key':'audience','name':'面向人群','dimensions':[audience,context,expectations]},
            {'key':'expression','name':'文案表达','dimensions':[content,focus,tone]},source]
    from app.analysis.audience_schema import FIELDS
    for group in groups:
        for dim in group['dimensions']:
            if not dim.get('source') and (dim.get('semantic_key') or dim['id']) not in FIELDS:
                result[0 if dim.get('match_group') in ('audience','wearing') else 1]['dimensions'].append(copy.deepcopy(dim))
    return result


def ensure_compact(store,prompt_file):
    """Archive once, then honor all future user edits; never reset on restart."""
    from app.analysis.analysis_store import stable_hash, utc_now
    from app.analysis.analysis_fields import render_field_instructions, MANAGED_RESULT_VERSION
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS audience_schema_migrations (version TEXT PRIMARY KEY,previous_json TEXT NOT NULL,current_json TEXT NOT NULL,created_at TEXT NOT NULL)')
        if db.execute('SELECT 1 FROM audience_schema_migrations WHERE version=?',(VERSION,)).fetchone():return
        active=store.active_prompt(db);groups=compact_groups(active['fields'])
        text=Path(prompt_file).read_text(encoding='utf-8-sig').strip()+'\n\n'+render_field_instructions(groups)
        digest=stable_hash({'version':MANAGED_RESULT_VERSION,'prompt_text':text,'fields':groups})
        db.execute('UPDATE analysis_prompt_versions SET is_active=0 WHERE is_active=1')
        db.execute('INSERT OR IGNORE INTO analysis_prompt_versions(prompt_hash,version,prompt_text,is_active,created_at,fields_json) VALUES(?,?,?,1,?,?)',
                   (digest,MANAGED_RESULT_VERSION,text,utc_now(),json.dumps(groups,ensure_ascii=False)))
        db.execute('UPDATE analysis_prompt_versions SET is_active=1 WHERE prompt_hash=?',(digest,))
        db.execute('INSERT INTO audience_schema_migrations VALUES(?,?,?,?)',
                   (VERSION,json.dumps(active['fields'],ensure_ascii=False),json.dumps(groups,ensure_ascii=False),utc_now()))


def project_field(raw_by_key,old,field):
    from app.analysis.audience_fields import project_values, resolve_id
    result=[]
    if field['key'] in old:
        result.extend(project_values(raw_by_key.get(field['key']),old[field['key']],field))
    active={c['id']:c['value'] for c in field['choices']}
    for source,mapping in field.get('imports',{}).items():
        previous=old.get(source)
        if not previous:continue
        by_label={c['value']:c['id'] for c in previous['choices']}
        for value in as_list(raw_by_key.get(source)):
            identifier=by_label.get(value)
            if identifier:
                identifier=resolve_id(identifier,previous.get('enum_redirects',{}))
                target=mapping.get(identifier)
                if target:target=resolve_id(target,field.get('enum_redirects',{}))
                label=active.get(target)
                if label and label not in result:result.append(label)
    return result


CONTEXT_PATTERNS={
 'shopping_context.time':r'工作.{0,6}忙|抽不出.{0,6}时间|没有时间逛|很少有.{0,8}逛街|很少有空出门|挤出.{0,8}小时|大部分时间.{0,12}孩子',
 'shopping_context.returns':r'买.{0,4}退.{0,4}买|来回退换|十件.{0,3}退九件|衣服.{0,6}全部退掉|买了退',
 'shopping_context.fit':r'很难买到合身|版型总是穿不出|最怕上身翻车|担心.{0,8}穿不出效果',
 'shopping_context.taste':r'总找不到合心意|没选到|找不到.{0,12}品质|没找到.{0,15}质感|很难遇到一眼合心意|眼花缭乱',
 'shopping_context.pairing':r'衣服.{0,8}不少[，。\s]*但.{0,12}不知道穿什么|缺的不是衣服|不知道自己适合什么|出门还是不知道穿什么',
 'shopping_context.online_gap':r'担心.{0,18}(?:实物|品质|质量)|怕品质不好|图片和实物差距|实物达不到预期',
 'shopping_context.pressure':r'试.{0,6}不买.{0,12}(?:压力|尴尬)|最怕导购.{0,8}跟|不敢随心试穿',
}

def context_evidence(text,field):
    from app.analysis.audience_fields import resolve_id
    active={c['id']:c['value'] for c in field['choices']};found=[]
    for identifier,pattern in CONTEXT_PATTERNS.items():
        identifier=resolve_id(identifier,field.get('enum_redirects',{}))
        match=re.search(pattern,text)
        if identifier in active and match:
            found.append({'field':field['key'],'value':active[identifier],'quote':match.group(),'method':'corpus_phrase_v1'})
    return found


def migrate_brief(value,catalog):
    """Translate saved choices without rewriting the historical config record."""
    if not any(f['key']=='audience_tags' for f in catalog['fields']):return value
    from app.analysis.audience_fields import fields_from_groups
    from app.analysis.audience_schema import field_groups
    old=fields_from_groups(field_groups())
    # Historical renamed labels and custom fields are supplied by the catalog.
    for key,field in catalog.get('legacy_fields',{}).items():old[key]=field
    brief=copy.deepcopy(value);directions=brief.get('directions',{})
    if not isinstance(directions,dict):return brief
    primary=brief.get('primary_audience')
    if primary and isinstance(primary,dict) and primary.get('field') in old:
        directions.setdefault(primary['field'],[])
        if primary.get('value') not in directions[primary['field']]:directions[primary['field']].append(primary['value'])
        brief['primary_audience']=None
    translated={};consumed=set()
    for field in catalog['fields']:
        key=field['key']
        if key in directions:
            translated[key]=[v for v in directions[key] if v in field['values'] or v in field.get('aliases',{}) or v not in old.get(key,{}).get('values',[])]
            consumed.add(key)
        projected=project_field(directions,old,field)
        if projected:translated[key]=list(dict.fromkeys([*translated.get(key,[]),*projected]))
        for source in field.get('imports',{}):
            if source in directions and source!=key:consumed.add(source)
    extra=[]
    for key,values in directions.items():
        for value in values:
            if any(project_field({key:[value]},old,f) for f in catalog['fields']):continue
            if key in translated and value in translated[key]:continue
            if key in old:
                identifier=next((c['id'] for c in old[key]['choices'] if c['value']==value),None)
                imported=any(identifier in f.get('imports',{}).get(key,{}) for f in catalog['fields'])
                if imported:translated.setdefault(key,[]).append(value)  # Retired target: fail, don't hide in prose.
                elif value in old[key]['values']:extra.append(old[key]['name']+'：'+value)
                else:translated.setdefault(key,[]).append(value)
            elif key not in translated:translated[key]=values
    if extra:brief['extra_requirements']='\n'.join(filter(None,[brief.get('extra_requirements',''),'历史会话保留要求：'+'；'.join(extra)]))
    brief['directions']=translated
    return brief
