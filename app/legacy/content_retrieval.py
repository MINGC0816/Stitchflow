"""[DEPRECATED / 已废弃] 策略优先的召回流程，保留供兼容和未来参考。

当前 CommonCreative 仍调用 retrieve；后续改为原文案例召回。
本标注针对策略优先的编排，不表示原文匹配能力应被删除。
"""
from app.legacy.content_catalog import MATERIALS
from app.legacy.content_references import STORY, matching_selling_points, rank_story_cases, story_references

NODE_MATERIALS = {'顾客身份':'customer','过往经历':'customer','顾客评价':'review','成交结果':'transaction',
                  '现场体验':'experience','对比验证':'comparison'}
TYPE_MATERIALS = {'成交证明':'transaction','口碑信任':'review','价值对比':'comparison','专业背书':'professional'}


def retrieve(normalized, cards, knowledge, limit=3, catalog=None, *, creative=False):
    brief = normalized['request']
    explicit = brief['directions']
    grounded = normalized['signals']
    available = {fact['kind'] for fact in normalized['facts']}
    excluded = normalized['exclusions']
    kind = brief.get('content_type') or next(iter(grounded.get('content_type',[])),None)
    if not kind and creative and any(STORY in row.get('content_types', []) for row in knowledge):
        kind = STORY
    story = creative and kind == STORY
    directions = {**grounded, **explicit}
    sources = {row['source_id']:row for row in knowledge}
    ranked, trace = [], []
    for card in cards:
        reasons, matches = [], []
        identifier = card['strategy_id']
        if card['status']!='active':reasons.append('策略未启用')
        if not kind:reasons.append('内容类型尚未明确')
        elif not card.get('general') and kind not in card['content_types']:reasons.append('不适用于当前内容类型')
        material_needs = set(card.get('necessary_materials',[]))
        if card['strategy_type'] in TYPE_MATERIALS:material_needs.add(TYPE_MATERIALS[card['strategy_type']])
        for step in card['steps']:
            if step['node'] in NODE_MATERIALS:material_needs.add(NODE_MATERIALS[step['node']])
        missing = [] if creative else sorted(material_needs-available)
        if missing:reasons.append('缺少必要素材：'+'、'.join(MATERIALS.get(key,key) for key in missing))
        for field,values in card.get('required_conditions',{}).items():
            actual = set(explicit.get(field,[]) or grounded.get(field,[]))
            if not actual.intersection(values) and (not creative or actual):reasons.append('不满足必要条件：'+field+' / '+'、'.join(values))
        signals = card['conditions']
        if catalog:
            definitions={field['key']:field for field in catalog['fields']}
            for key,values in {**card['conditions'],**card.get('required_conditions',{})}.items():
                if key not in definitions or 'recall' not in definitions[key]['uses'] or any(value not in definitions[key]['values'] for value in values):
                    reasons.append('字段定义已变更，需要复核策略条件：'+key)
        signals = {**signals,'opening':[card['opening']] if card['opening'] else [],
                   'ending':[card['ending']] if card['ending'] else [],'goal':card['goals']}
        for field,values in excluded.items():
            if set(signals.get(field,[])).intersection(values):reasons.append('违反禁止要求：'+field+' / '+'、'.join(values))
        opening = explicit.get('opening',[])
        if opening and card['opening'] not in opening:reasons.append('开头方式与明确要求不一致')
        stale = [source for source in card['sources'] if source['source_id'] not in sources or
                 sources[source['source_id']]['revision']!=source['revision']]
        if stale:reasons.append('来源知识卡已更新或不可用，需重新归纳')
        if not card['sources']:reasons.append('缺少来源证据')
        # Each layer has a clear business meaning; source counts never override
        # an explicit objective, preference or a missing mandatory fact.
        score = []
        for fields in (['goal'],['selling_point','pain','contrast','trust'],['scene','actual_customer','target_audience'],
                       ['opening','structure','style','ending'],sorted(set(explicit)-{'content_type','goal','selling_point','pain','contrast','trust','scene','actual_customer','target_audience','opening','structure','style','ending'})):
            hits = 0
            for field in fields:
                overlap = set(explicit.get(field,[])) & set(signals.get(field,[]))
                if story and field == 'selling_point':
                    overlap = matching_selling_points(explicit.get(field, []), signals.get(field, []))
                hits += len(overlap)
                if overlap:matches.append({'field':field,'values':sorted(overlap),'source':'用户明确选择'})
            score.append(hits)
        inferred = sum(len(set(values)&set(signals.get(field,[]))) for field,values in grounded.items() if field not in explicit)
        score.extend([inferred,len(card['sources'])])
        item = {'strategy_id':identifier,'name':card['name'],'eligible':not reasons,
                'reasons':reasons,'matches':matches,'missing_materials':missing,'ranking':score}
        trace.append(item)
        if not reasons:ranked.append((tuple(score),identifier,card))
    ranked.sort(key=lambda row:(tuple(-value for value in row[0]),row[1]))
    selected, deferred, seen, methods, goals = [], [], set(), set(), set()
    while ranked and len(selected) < limit:
        if story:
            uncovered = set(directions.get('goal', [])) - goals
            index = max(range(len(ranked)), key=lambda i: len(uncovered.intersection(ranked[i][2]['goals'])))
        else:
            index = 0
        _, _, card = ranked.pop(index)
        signature = (card['strategy_type'],card.get('contrast'),tuple(step['node'] for step in card['steps']))
        method = (card['strategy_type'], card.get('contrast'), frozenset(source['source_id'] for source in card['sources']),
                  tuple(sorted((field, tuple(sorted(values))) for field, values in card.get('required_conditions', {}).items())))
        if story and method in methods:
            continue
        if signature in seen:
            if not story:
                deferred.append(card)
                continue
            if not uncovered.intersection(card['goals']):
                continue
        selected.append(card)
        seen.add(signature)
        methods.add(method)
        goals.update(card['goals'])
    if not story and len(selected) < limit:
        selected.extend(deferred[:limit-len(selected)])
    selected_ids = {card['strategy_id'] for card in selected}
    for item in trace:item['selected']=item['strategy_id'] in selected_ids
    # Cases support the already selected strategies; they do not decide which
    # strategies are allowed into the candidate set.
    case_ids = list(dict.fromkeys(source['source_id'] for card in selected for source in card['sources']))
    # A reusable method may have evidence from several content types. Keep all
    # evidence on the saved strategy for audit, but only use matching complete
    # cases as writing context. Missing matching examples does not disable an
    # otherwise applicable method.
    cases = (rank_story_cases(knowledge, directions, selected) if story else
             [sources[key] for key in case_ids if key in sources and kind in sources[key].get('content_types',[])][:6])
    references = story_references(cases, directions) if story else []
    return {'strategies':selected,'cases':cases,'trace':trace,
            'content_type':kind,'writing_references':references,
            'status':'strategy_selected' if selected else 'no_compatible_strategy',
            'explanation':'已按目标、重点、场景与表达要求排序' if selected else
            ('将参考相关原文片段构思' if references else '没有合适的策略，将按创作方向自主构思' if creative
             else '没有满足适用范围、必要素材与禁止要求的策略，将仅依据本次素材策划')}
