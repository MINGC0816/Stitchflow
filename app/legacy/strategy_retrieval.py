"""[DEPRECATED / 已废弃] 旧版 V1 策略召回，保留供兼容和未来参考。

旧版 creative_service 仍依赖本模块；策略库业务已标记废弃，勿新增业务依赖。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.analysis.focus_tags import FOCUS_DIMENSION_IDS
from app.creation.creative_contract import FACT_DIMENSIONS, MULTI_FIELDS, validate_request
from app.legacy.creative_retrieval import assessed_product_tag, creation_requirements, denied_product_tag, require_consistent_category
from app.creation.knowledge_retrieval import retrieve_knowledge_cards


OPENING_FUNCTIONS = {
    '痛点唤起': '痛点切入',
    '场景代入': '场景代入',
    '效果先行': '结果先行',
    '悬念制造': '悬念制造',
}
RANK_LAYERS = ('executable', 'category', 'ordered_focus', 'user_preferences', 'extra_requirements',
               'grounded_extraction', 'weak_extraction', 'creation_format', 'required_count',
               'source_count', 'evidence_coverage', 'strategy_id')


@dataclass(frozen=True)
class RetrievalLimits:
    candidates: int = 10
    recommendations: int = 3
    knowledge_cards: int = 4
    segments_per_card: int = 3

    def __post_init__(self):
        values = (self.candidates, self.recommendations, self.knowledge_cards, self.segments_per_card)
        if any(type(n) is not int or n < 1 for n in values) or self.recommendations > self.candidates:
            raise ValueError('召回数量须为正整数，推荐数量不能超过候选数量。')


def reference_tag(catalog, ref):
    """Resolve label-based cards once at the boundary, then compare standard IDs."""
    if not isinstance(ref, dict):
        return None
    if 'tag_id' in ref:
        tag_id = ref['tag_id']
        tag = catalog.tags.get(tag_id) if isinstance(tag_id, str) else None
        if (tag and ref.get('dimension', tag['dimension']) == tag['dimension']
                and ref.get('dimension_id', tag['dimension_id']) == tag['dimension_id']
                and ref.get('value', tag['value']) == tag['value']):
            return tag
        return None
    return catalog.lookup(ref.get('dimension'), ref.get('value'))


def focus_ids_for(catalog, refs):
    return {tag['id'] for ref in refs or [] if (tag := reference_tag(catalog, ref))
            and 'tag_id' in ref and tag['dimension_id'] in FOCUS_DIMENSION_IDS}


def strategy_opening_id(catalog, flow):
    if not flow:
        return None
    label = OPENING_FUNCTIONS.get(flow[0].get('function'))
    tag = catalog.lookup('开场钩子', label)
    return tag['id'] if tag else None


@dataclass(frozen=True)
class RetrievalCriteria:
    category: dict | None
    focus_ids: tuple[str, ...]
    explicit_preferences: frozenset[str]
    selling_points: frozenset[str]
    explicit_facts: frozenset[str]
    extracted_facts: frozenset[str]
    inferred_facts: frozenset[str]
    extra_preferences: frozenset[str]
    inferred_selling_points: frozenset[str]
    video_form: str | None
    opening_hook: str | None
    forbidden: frozenset[str]
    requirement_signals: tuple[dict, ...]
    input_conflicts: tuple[dict, ...]
    inference_conflicts: tuple[dict, ...]

    @property
    def confirmed_facts(self):
        return self.explicit_facts | self.extracted_facts


def _criteria(normalized, catalog):
    request = validate_request(normalized['request'], catalog)
    category_id = request['category_id']
    category = catalog.tags.get(category_id)
    if category is None:
        resolved = normalized.get('resolved_category') or {}
        tag = reference_tag(catalog, resolved) if isinstance(resolved, dict) else None
        if (tag and tag['dimension_id'] == 'garment_category'
                and resolved.get('level1') == tag['subcategory'] and resolved.get('level2') == tag['value']):
            category = tag

    explicit_preferences = {tag_id for key in MULTI_FIELDS for tag_id in request[key]}
    focus_ids = tuple(request['focus_tag_ids'])

    explicit_facts = set(request.get('product_fact_ids', []))
    evidenced_facts, inferred_facts = set(), set()
    original = request['product_description']
    fact_text = '\n'.join(filter(None, (original, request.get('product_facts_text'))))
    for fact in normalized.get('product_facts') or []:
        if not isinstance(fact, dict) or fact.get('source') != 'extracted' or fact.get('subject') != 'main_product':
            continue
        tag = assessed_product_tag(catalog, {**fact, 'evidence': fact.get('evidence_text')}, FACT_DIMENSIONS, fact_text)
        if not tag or tag['subject'] != 'main_product':
            continue
        (evidenced_facts if tag['confidence'] == 'high' else inferred_facts).add(tag['id'])

    inference_conflicts = []
    explicit_waist = _waist_ids(catalog, explicit_facts)
    if explicit_waist:
        rejected = _waist_ids(catalog, evidenced_facts | inferred_facts) - explicit_waist
        evidenced_facts -= rejected
        inferred_facts -= rejected
        for tag_id in sorted(rejected):
            inference_conflicts.append({'reason': 'user_fact_over_extracted',
                                        'selected_tag_ids': sorted(explicit_waist), 'extracted_tag_id': tag_id})

    signals, _ = creation_requirements(catalog, request['extra_requirements'],
                                         normalized.get('creation_requirements') or [])
    extra = {item['tag_id'] for item in signals if item['polarity'] == 'prefer'}
    forbidden = {item['tag_id'] for item in signals if item['polarity'] == 'exclude'}
    selling_points = set(request['selling_point_ids'])
    inferred_selling = set()
    for value in normalized.get('suggested_selling_points') or []:
        if not isinstance(value, dict) or value.get('source') != 'extracted' or value.get('subject') != 'main_product':
            continue
        tag = assessed_product_tag(catalog, {**value, 'tag_id': value.get('id')}, ('selling_points',), original)
        if tag and tag['confidence'] == 'high' and tag['subject'] == 'main_product':
            inferred_selling.add(tag['id'])
    for tag_id in sorted(inferred_selling & forbidden):
        inference_conflicts.append({'reason': 'extra_exclusion_over_extracted', 'extracted_tag_id': tag_id})
    for tag_id in sorted(selling_points):
        if denied_product_tag(original, catalog.tags[tag_id]):
            inference_conflicts.append({'reason': 'user_selling_goal_over_description', 'selected_tag_ids': [tag_id]})

    video_form, hook = request['video_form_id'], request['opening_hook_id']
    # Styling methods are selectable preferences. Objective product facts can coexist with instructions to omit them.
    selected = explicit_preferences | ({video_form, hook} - {None})
    selected |= {tag_id for tag_id in explicit_facts if catalog.tags[tag_id]['dimension_id'] == 'styling_experience'}
    conflicts = [{'reason': 'selected_tag_forbidden', 'tag_ids': [tag_id]} for tag_id in sorted(selected & forbidden)]
    conflicts += [{'reason': 'contradictory_extra_requirements', 'tag_ids': [tag_id]}
                  for tag_id in sorted(extra & forbidden)]
    forms = {}
    for dimension, field in (('video_format', video_form), ('opening_hook', hook)):
        ids = {item['tag_id'] for item in signals if item['polarity'] == 'prefer'
               and catalog.tags[item['tag_id']]['dimension_id'] == dimension
               and not re.search(r'或|任选|二选一', item['evidence'])}
        if field:
            ids.add(field)
        if len(ids) > 1:
            conflicts.append({'reason': 'incompatible_creation_forms', 'tag_ids': sorted(ids)})
        forms[dimension] = field or (next(iter(ids)) if len(ids) == 1 else None)
    return RetrievalCriteria(
        category=category, focus_ids=focus_ids, explicit_preferences=frozenset(explicit_preferences),
        selling_points=frozenset(selling_points), explicit_facts=frozenset(explicit_facts),
        extracted_facts=frozenset(evidenced_facts), inferred_facts=frozenset(inferred_facts),
        extra_preferences=frozenset(extra - forbidden),
        inferred_selling_points=frozenset(inferred_selling - selling_points - forbidden),
        video_form=forms['video_format'], opening_hook=forms['opening_hook'], forbidden=frozenset(forbidden),
        requirement_signals=tuple(signals), input_conflicts=tuple(conflicts), inference_conflicts=tuple(inference_conflicts))


def _waist_ids(catalog, ids):
    return {tag_id for tag_id in ids if (catalog.tags[tag_id]['dimension_id'],
            catalog.tags[tag_id]['subcategory']) == ('fit_cut', '腰位')}


def check_required(condition, catalog, criteria):
    tag = reference_tag(catalog, condition)
    record = {'condition': condition, 'tag_id': tag['id'] if tag else None}
    if tag is None:
        return {**record, 'state': 'unknown', 'reason': 'unresolved_tag'}
    tag_id, dim = tag['id'], tag['dimension_id']
    if tag_id in criteria.forbidden:
        return {**record, 'state': 'contradicted', 'reason': 'forbidden_requirement', 'source': 'extra_requirements'}
    selected = {'opening_hook': criteria.opening_hook, 'video_format': criteria.video_form,
                'garment_category': criteria.category['id'] if criteria.category else None}.get(dim)
    if selected:
        state = 'satisfied' if tag_id == selected else 'contradicted'
        reason = 'resolved_product_category' if dim == 'garment_category' else 'explicit_creation_form'
        if dim != 'garment_category' and selected in criteria.extra_preferences:
            reason = 'extra_requirement_form'
        return {**record, 'state': state, 'reason': reason, 'evidence_ids': [selected]}
    if (dim, tag['subcategory']) == ('fit_cut', '腰位'):
        waist = _waist_ids(catalog, criteria.confirmed_facts)
        if len(waist) == 1:
            state = 'satisfied' if tag_id in waist else 'contradicted'
            source = 'user' if waist & criteria.explicit_facts else 'extracted'
            return {**record, 'state': state, 'reason': 'confirmed_waist_position', 'source': source,
                    'evidence_ids': sorted(waist)}
    elif tag_id in criteria.confirmed_facts:
        reason = 'grounded_styling_method' if dim == 'styling_experience' else 'grounded_main_product_fact'
        return {**record, 'state': 'satisfied', 'reason': reason,
                'source': 'user' if tag_id in criteria.explicit_facts else 'extracted', 'evidence_ids': [tag_id]}
    if dim == 'selling_points' and tag_id in criteria.explicit_preferences:
        return {**record, 'state': 'satisfied', 'reason': 'explicit_selling_point_goal', 'source': 'user',
                'evidence_ids': [tag_id]}
    if dim in ('target_audience', 'wearing_scene', 'fashion_style', 'language_expression') and tag_id in criteria.explicit_preferences:
        return {**record, 'state': 'satisfied', 'reason': 'explicit_preference', 'evidence_ids': [tag_id]}
    if tag_id in criteria.extra_preferences:
        return {**record, 'state': 'satisfied', 'reason': 'explicit_requirement', 'source': 'extra_requirements',
                'evidence_ids': [tag_id]}
    return {**record, 'state': 'unknown', 'reason': 'insufficient_evidence'}


def _category_match(scope, catalog, category):
    if not isinstance(scope, dict) or scope.get('level1') != category['subcategory']:
        return None
    leaves = scope.get('level2')
    if leaves == []:
        return 'level1_general'
    if isinstance(leaves, list) and any(
            (tag := catalog.lookup(category['dimension'], label, subcategory=scope['level1']))
            and tag['id'] == category['id'] for label in leaves):
        return 'level2_exact'
    return None


def _source_ids(card):
    return {item for item in (card.get('evidence') or {}).get('source_card_ids') or []
            if isinstance(item, str) and item}


def _support(card, rows):
    ids = _source_ids(card)
    covered = {item.get('card_id') for item in (card.get('evidence') or {}).get('examples') or []
               if isinstance(item, dict) and isinstance(item.get('card_id'), str)
               and item['card_id'] in ids and type(item.get('sequence_order')) is int
               and item['sequence_order'] > 0 and isinstance(item.get('text'), str)
               and any(isinstance(part, dict) and part.get('order') == item['sequence_order']
                       and part.get('original_text') == item['text']
                       for part in rows.get(item['card_id'], {}).get('content_sequence') or [])}
    return len(ids), len(covered)


def rank_strategies(strategies, catalog, criteria, knowledge_by_id, *, limit):
    eligible, excluded = [], []
    if criteria.category is None:
        return eligible, excluded
    for item in strategies:
        strategy_id, card = item['strategy_id'], item['card']
        tier = _category_match(card.get('categories'), catalog, criteria.category)
        if tier is None:
            excluded.append({'strategy_id': strategy_id, 'reason': 'category_mismatch'})
            continue
        applicability = card.get('applicability') or {}
        required = applicability.get('required') or []
        checks = [check_required(r, catalog, criteria) for r in required]
        opening_id = strategy_opening_id(catalog, card.get('flow') or [])
        conflict = [c for c in checks if c['state'] == 'contradicted']
        if opening_id and (opening_id in criteria.forbidden
                           or (criteria.opening_hook and opening_id != criteria.opening_hook)):
            conflict.append({'state': 'contradicted', 'tag_id': opening_id, 'reason': 'opening_flow_conflict'})
        if conflict:
            excluded.append({'strategy_id': strategy_id, 'reason': 'condition_contradicted', 'conditions': conflict})
            continue

        executable = all(c['state'] == 'satisfied' for c in checks)
        focus = focus_ids_for(catalog, applicability.get('focus_tags'))
        focus_hits = [tag_id for tag_id in criteria.focus_ids if tag_id in focus]
        preferred = {tag['id'] for ref in applicability.get('preferred') or []
                     if (tag := reference_tag(catalog, ref))}
        requested = criteria.explicit_preferences | criteria.explicit_facts | criteria.extra_preferences
        preferences = preferred | focus | {c['tag_id'] for c in checks
                                           if c['state'] == 'satisfied' and c['tag_id'] in requested}
        if opening_id:
            preferences.add(opening_id)
        explicit_hits = preferences & (criteria.explicit_preferences | criteria.explicit_facts)
        extra_hits = preferences & (criteria.extra_preferences - {criteria.video_form, criteria.opening_hook}) - explicit_hits
        grounded_hits = preferences & (criteria.extracted_facts | criteria.inferred_selling_points) - explicit_hits - extra_hits
        inferred_hits = preferences & criteria.inferred_facts - explicit_hits - grounded_hits - extra_hits
        format_hits = {tag for tag in (criteria.video_form, criteria.opening_hook) if tag
                       and (tag == opening_id or tag in preferred or any(c['tag_id'] == tag for c in checks))}
        support_count, evidence_coverage = _support(card, knowledge_by_id)
        rank = (-int(executable), -int(tier == 'level2_exact'),
                tuple(-int(tag_id in focus) for tag_id in criteria.focus_ids),
                -len(explicit_hits), -len(extra_hits), -len(grounded_hits), -len(inferred_hits), -len(format_hits),
                len(checks) if not criteria.focus_ids else 0,
                -support_count, -evidence_coverage, strategy_id)
        trace = {'strategy_id': strategy_id, 'executable': executable, 'category_match': tier,
                 'category_tag_id': criteria.category['id'], 'focus_hits': focus_hits,
                 'conditions': checks,
                 'explicit_preference_hits': sorted(explicit_hits),
                 'extra_requirement_hits': sorted(extra_hits | (format_hits & criteria.extra_preferences)),
                 'grounded_preference_hits': sorted(grounded_hits), 'inferred_preference_hits': sorted(inferred_hits),
                 'format_hits': sorted(format_hits), 'support_count': support_count,
                 'evidence_coverage': evidence_coverage, 'rank_key': list(rank)}
        eligible.append((rank, item, trace))

    eligible.sort(key=lambda entry: entry[0])
    return [(item, trace) for _, item, trace in eligible[:limit]], sorted(excluded, key=lambda x: x['strategy_id'])


def _recommendations(ranked, selected, limit, multiple_versions):
    alternatives = []
    seen_flows = set()
    for item, trace in ranked:
        flow = tuple(stage.get('function') for stage in (item['card'].get('flow') or []))
        if item == selected:
            seen_flows.add(flow)
            continue
        if multiple_versions and (not trace['executable'] or flow in seen_flows):
            continue
        if len(alternatives) >= limit:
            break
        seen_flows.add(flow)
        alternatives.append({**item, 'executable': trace['executable']})
    return alternatives


def retrieve_context(normalized, catalog, strategies, knowledge_rows, *,
                     limits=RetrievalLimits(), multiple_versions=False):
    """Return one executable strategy and verbatim knowledge evidence for a normalized brief."""
    require_consistent_category(normalized)
    criteria = _criteria(normalized, catalog)
    knowledge_rows = list(knowledge_rows)
    by_card_id = {row['document_id']: row['result'] for row in knowledge_rows}
    ranked, excluded = rank_strategies(strategies, catalog, criteria, by_card_id, limit=limits.candidates)
    conflicts = sorted({tag_id for item in criteria.input_conflicts for tag_id in item['tag_ids']})
    selected = next((item for item, trace in ranked if trace['executable']), None) if not conflicts else None
    traces = [trace for _, trace in ranked]
    alternatives = ([] if conflicts else _recommendations(
        ranked, selected, limits.recommendations - int(selected is not None), multiple_versions))
    knowledge, evidence_trace = retrieve_knowledge_cards(
        knowledge_rows, catalog, criteria, selected, limits.knowledge_cards, limits.segments_per_card,
        focus_ids_for=focus_ids_for, opening_id=strategy_opening_id)
    if conflicts:
        status, reason = 'needs_confirmation', '创作配置与额外要求中存在冲突，请核对。'
    elif selected:
        status, reason = 'strategy_selected', '选择分层排名最高且必要条件全部满足的策略。'
    elif ranked:
        status, reason = 'needs_confirmation', '候选策略存在未知必要条件，需补充确认。'
    elif knowledge:
        status, reason = 'knowledge_fallback', '没有匹配的可执行策略，使用同二级品类的知识卡。'
    else:
        status = 'insufficient_knowledge'
        reason = '没有足够的同品类知识卡证据。' if criteria.category else '尚未确定主商品品类。'
    deciding_layer = None
    if selected and len(traces) > 1:
        deciding_layer = next((layer for layer, a, b in zip(RANK_LAYERS, traces[0]['rank_key'], traces[1]['rank_key'])
                               if a != b), None)
    trace = {
        'matched_categories': [{key: item[key] for key in ('strategy_id', 'category_match', 'category_tag_id')}
                               for item in traces],
        'matched_focus': [{key: item[key] for key in ('strategy_id', 'focus_hits')} for item in traces],
        'satisfied_conditions': [{'strategy_id': item['strategy_id'], **check}
                                 for item in traces for check in item['conditions'] if check['state'] == 'satisfied'],
        'unknown_conditions': [{'strategy_id': item['strategy_id'], **check}
                               for item in traces for check in item['conditions'] if check['state'] == 'unknown'],
        'excluded_strategies': excluded, 'selection_reason': reason,
        'ranking_order': list(RANK_LAYERS), 'deciding_layer': deciding_layer,
        'selected_ranking': traces[0] if selected else None,
        'requirement_signals': list(criteria.requirement_signals),
        'input_conflicts': list(criteria.input_conflicts), 'inference_conflicts': list(criteria.inference_conflicts),
        'knowledge': evidence_trace, 'conflicting_input_tag_ids': conflicts,
    }
    return {'selected_strategy': selected, 'alternative_strategies': alternatives,
            'candidates': traces, 'retrieved_knowledge_cards': knowledge,
            'retrieval_status': status, 'retrieval_trace': trace}
