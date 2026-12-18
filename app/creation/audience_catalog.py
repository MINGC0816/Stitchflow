"""Current, deduplicated original cases from the single audience analysis store."""
import json
from app.analysis.analysis_store import stable_hash
from app.analysis.audience_schema import SCHEMA_VERSION, source_quality
from app.analysis.audience_fields import fields_from_groups, person_fields, project_values, aliases_for, seed_groups, meaningful_values
from app.creation.audience_policy import field_policy
from app.analysis.audience_compact import project_field, context_evidence, migrate_brief
from app.creation.style_presets import ACCOUNT_CUSTOM_PRESET, normalize_style_preset, normalize_style_account_ids, normalize_store_advantages


class AudienceCatalog:
    def __init__(self,registry):self.registry=registry

    def snapshot(self):
        store=self.registry.context(self.registry.single_template_id).analysis_store
        config=store.managed_fields();definitions=fields_from_groups(config['groups'])
        aliases=aliases_for(definitions,[seed_groups(),*store.managed_field_history()])
        fields=[{**f,'aliases':aliases[key],'policy':field_policy(f)} for key,f in definitions.items()]
        material='audience_identity' in definitions or any(f.get('material_version') for f in definitions.values())
        if material:
            from app.analysis.material_schema import creation_focus
            focus=creation_focus();focus['policy']=field_policy(focus);fields.append(focus)
        legacy={}
        history=store.managed_field_history()
        for groups in [seed_groups(),*reversed(history)]:
            historical=fields_from_groups(groups)
            if groups==config['groups']:continue
            for key,f in historical.items():
                if key in legacy:
                    choices={c['value']:c for c in legacy[key]['choices']}
                    choices.update({c['value']:c for c in f['choices']})
                    f={**f,'choices':list(choices.values()),'values':list(choices)}
                legacy[key]=f
        translations={}
        for key,previous in legacy.items():
            translations[key]={}
            for label in previous['values']:
                mapped=[{'field':f['key'],'value':v} for f in fields for v in project_field({key:[label]},legacy,f)]
                identifier=next(c['id'] for c in previous['choices'] if c['value']==label)
                if mapped or any(identifier in f.get('imports',{}).get(key,{}) for f in fields):translations[key][label]=mapped
        for f in fields:
            for label,mapped in translations.get(f['key'],{}).items():
                target=next((m['value'] for m in mapped if m['field']==f['key']),None)
                if target:f['aliases'][label]=target
        people=person_fields(definitions)
        data={'fields':fields,'pinned':['focus'] if 'focus' in definitions else [],
              'person_fields':[key for key in people if 'creation' in definitions[key]['uses']],
              'recall_person_fields':[key for key in people if 'recall' in definitions[key]['uses']],
              'mechanisms':[],'nodes':[],'materials':{},'schema_version':SCHEMA_VERSION,
              'single_template':True,'primary_audience_fields':[key for key in people if 'creation' in definitions[key]['uses']],
              'legacy_fields':legacy,'legacy_choices':translations,
              'compact_schema':'audience_tags' in definitions,'material_schema':material,
              'analysis_field_keys':list(definitions),'field_groups':[{'key':g['key'],'name':g['name']} for g in config['groups']],
              'visual_target':'低' if material else None}
        return {**data,'revision':config['revision']}

    def knowledge(self,snapshot=None):
        context=self.registry.context(self.registry.single_template_id)
        store=context.analysis_store
        with store.connect() as db:
            entries=[dict(r) for r in db.execute('''SELECT d.document_id,d.title,d.content,d.video_id,
                a.analysis_id,a.result_json,a.content_hash,a.prompt_hash,a.parameters_json FROM analysis_documents d JOIN document_analyses a
                ON a.document_id=d.document_id AND a.content_hash=d.content_hash
                WHERE d.deleted_at IS NULL AND a.analysis_id=(SELECT a2.analysis_id FROM document_analyses a2
                WHERE a2.document_id=d.document_id AND a2.content_hash=d.content_hash
                ORDER BY a2.created_at DESC,a2.rowid DESC LIMIT 1) ORDER BY d.document_id''')]
            prompts={r['prompt_hash']:json.loads(r['fields_json']) for r in db.execute('SELECT prompt_hash,fields_json FROM analysis_prompt_versions WHERE fields_json IS NOT NULL')}
        snapshot=snapshot or self.snapshot()
        fields={f['key']:f for f in snapshot['fields']}
        people=person_fields(fields)
        metrics={}
        with self.registry.connect() as db:
            authors={r['video_id']:r['author'] for r in db.execute('SELECT video_id,author FROM videos')}
            try:
                for r in db.execute('''SELECT m.video_id,m.likes,m.favorites,m.shares FROM video_metrics m
                    WHERE m.rowid=(SELECT m2.rowid FROM video_metrics m2 WHERE m2.video_id=m.video_id ORDER BY m2.captured_at DESC,m2.rowid DESC LIMIT 1)'''):
                    metrics[r['video_id']]={'likes':int(r['likes'] or 0),'favorites':int(r['favorites'] or 0),'shares':int(r['shares'] or 0)}
            except Exception:
                metrics={}
        seen=set();rows=[]
        for row in entries:
            result=json.loads(row.pop('result_json'))
            imported=json.loads(row.pop('parameters_json')).get('workbook_import')
            if result.get('audience_schema_version')!=SCHEMA_VERSION:continue
            # A reviewed active import may intentionally retain a repeated section.
            # Keep its warning; don't override that decision with the noise heuristic.
            if source_quality(row['content']) and not (imported and imported.get('participation')=='active'):continue
            identity=row['video_id'] or stable_hash(row['content'])
            if identity in seen:continue
            seen.add(identity)
            old=fields_from_groups(prompts.get(row['prompt_hash'],seed_groups()))
            raw_by_key={key:result.get('managed_fields',{}).get(f['group_key'],{}).get(f['name']) for key,f in old.items()}
            signals={};supplement=[]
            for key,field in fields.items():
                if field['type'] not in ('single','multi'):continue
                signals[key]=meaningful_values(field,project_field(raw_by_key,old,field))
                if key=='shopping_context' and key not in old:
                    evidence=context_evidence(row['content'],field);supplement.extend(evidence)
                    signals[key]=list(dict.fromkeys([*signals[key],*[e['value'] for e in evidence]]))
            if not signals.get('content_type') or '无效素材' in signals['content_type']:continue
            profiles=[]
            for person in result['audience_profiles']:
                current={}
                for key in people:
                    projected=meaningful_values(fields[key],project_field(person['fields'],old,fields[key]))
                    current[key]=(projected[0] if projected else None) if fields[key]['type']=='single' else projected
                profiles.append({**person,'fields':current})
            rows.append({**row,'source_id':'A'+stable_hash(identity)[:24],
                'revision':stable_hash([row['analysis_id'],row['content_hash']]),
                'template_id':context.template_id,'template_name':'人群文案分析',
                'author':authors.get(row['video_id'],''),'metrics':metrics.get(row['video_id'],{}),'content_types':signals['content_type'],
                'signals':signals,'audience_profiles':profiles,
                'import_metadata':imported,
                'recommended_audience':[{'fields':{key:meaningful_values(fields[key],project_field(p['fields'],old,fields[key])) for key in people},'evidence':p['evidence']} for p in result.get('recommended_audience',[])],
                'sequence':result['content_sequence'],'classification_gaps':result['classification_gaps'],
                'projection_evidence':supplement,
                'material_schema':'audience_identity' in old or any(f.get('material_version') for f in old.values()),
                'expression_spans':result.get('expression_spans',[]),
                'enum_evidence':result.get('enum_evidence',[]),
                'field_evidence':result.get('extraction_meta',{}).get('evidence_records',[]),
                'enum_ids':{key:[next(c['id'] for c in fields[key]['choices'] if c['value']==v) for v in values]
                            for key,values in signals.items()}})
        return rows


def validate_brief(value,catalog,*,draft=False):
    if isinstance(value,dict):
        if catalog.get('material_schema'):
            from app.analysis.material_schema import translate_brief
            value=translate_brief(value,catalog)
        else:value=migrate_brief(value,catalog)
    fields={f['key']:f for f in catalog['fields']}
    people=catalog.get('primary_audience_fields',catalog.get('person_fields',[]))
    def canonical(key,label):
        field=fields[key]
        return label if label in field['values'] else field.get('aliases',{}).get(label,label)
    allowed={'product_description','extra_requirements','duration_seconds','directions','content_type','primary_audience','reference_source_id','style_preset','style_account_ids','store_advantages'}
    if not isinstance(value,dict) or set(value)-allowed:raise ValueError('创作需求字段不正确。')
    result={}
    for key in ('product_description','extra_requirements'):
        item=value.get(key,'')
        if not isinstance(item,str):raise ValueError('补充资料或要求须为文本。')
        result[key]=item.strip()
    duration=value.get('duration_seconds',50)
    if type(duration) is not int or not 1<=duration<=3600:raise ValueError('时长须为1～3600的整数秒。')
    result['duration_seconds']=duration
    directions=value.get('directions',{})
    if not isinstance(directions,dict):raise ValueError('创作条件须为对象。')
    clean={}
    for key,values in directions.items():
        if key not in fields or 'creation' not in fields[key]['uses'] or not isinstance(values,list) or any(not isinstance(v,str) for v in values):raise ValueError('创作条件已停用或无效：'+key)
        values=[canonical(key,v) for v in values]
        if any(v not in fields[key]['values'] for v in values):raise ValueError('创作枚举已停用或无效：'+fields[key]['name'])
        values=list(dict.fromkeys(meaningful_values(fields[key],values)))
        if fields[key]['type']=='single' and len(values)>1:raise ValueError(fields[key]['name']+'最多选一项。')
        if values:clean[key]=values.copy()
    primary=value.get('primary_audience')
    if primary is not None:
        if not isinstance(primary,dict) or set(primary)!={'field','value'} or primary['field'] not in people:raise ValueError('主要人群字段已停用，请重新选择。')
        primary={**primary,'value':canonical(primary['field'],primary['value'])}
        if primary['value'] not in fields[primary['field']]['values']:raise ValueError('主要人群枚举已停用，请重新选择。')
        if fields[primary['field']]['type']=='single' and clean.get(primary['field']) and clean[primary['field']]!=[primary['value']]:raise ValueError('主要人群与补充人群条件冲突。')
        # Compatibility for old sessions: the old anchor becomes an ordinary
        # audience condition; it no longer has a separate matching priority.
        clean[primary['field']]=list(dict.fromkeys([primary['value'],*clean.get(primary['field'],[])]))
    types=fields['content_type']
    kind=value.get('content_type') or next(iter(clean.get('content_type',[])),None)
    if kind is not None:
        if not isinstance(kind,str):raise ValueError('内容形式须为文本。')
        kind=canonical('content_type',kind)
    if kind is not None and kind not in types['values']:raise ValueError('内容形式已停用，请重新选择。')
    if kind=='无效素材':raise ValueError('无效素材仅用于分析分类，不能作为创作类型。')
    if clean.get('content_type') and clean['content_type']!=[kind]:raise ValueError('内容形式选择冲突。')
    ref=value.get('reference_source_id')
    if ref is not None and (not isinstance(ref,str) or not 1<=len(ref)<=80):raise ValueError('参考原文标识无效。')
    style_preset=normalize_style_preset(value.get('style_preset'))
    style_account_ids=normalize_style_account_ids(value.get('style_account_ids')) if style_preset==ACCOUNT_CUSTOM_PRESET else []
    if style_preset==ACCOUNT_CUSTOM_PRESET and not style_account_ids and not draft:
        raise ValueError('请至少选择一个要学习的对标账号。')
    store_advantages=normalize_store_advantages(value.get('store_advantages'))
    result.update(primary_audience=primary,directions=clean,content_type=kind,reference_source_id=ref,style_preset=style_preset,style_account_ids=style_account_ids,store_advantages=store_advantages)
    return result
