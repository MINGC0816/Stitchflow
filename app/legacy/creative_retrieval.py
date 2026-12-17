"""[DEPRECATED / 已废弃] 旧版七字段需求解析与策略匹配辅助逻辑。

保留供 creative_service / strategy_retrieval 兼容和未来参考；
当前共享创作使用 common_creative / content_retrieval，勿新增业务依赖。
"""

from __future__ import annotations

import re

from app.creation.creative_contract import FACT_DIMENSIONS, MULTI_FIELDS, SINGLE_FIELDS, NormalizedCreationRequestV1


CREATION_PREFERENCES = {item[0] for item in MULTI_FIELDS.values()} | {
    'styling_experience', 'opening_hook', 'video_format',
}
REQUIREMENT_DIMENSIONS = CREATION_PREFERENCES | set(FACT_DIMENSIONS)
REQUIREMENT_ALIASES = {('wearing_scene', '上班通勤'): ('通勤',),
                       ('opening_hook', '痛点切入'): ('痛点',)}
REQUIREMENT_CUE = re.compile(
    r'(?P<exclude>不要(?!只)|不用|不以|不采用|不强调|不想|不需要|不适合|不提|不讲|避免|禁止|别|排除|无需)'
    r'(?:再|特别|直接|主要)?(?:用|以|使用|采用|讲解|介绍|强调|突出|讲|写|展示)?'
    r'|(?P<prefer>重点|突出|侧重|首选|优先|主讲|主要|强调|介绍|讲解|改用|改为|使用|采用|请用|希望|想要|讲)')
PRODUCT_NEGATION = re.compile(r'(?:不是|并非|没有|并不|不太|不够|不怎么|谈不上|看不出|未必|不|没)\s*(?:很|太|特别)?\s*$')
PRODUCT_UNCERTAINTY = re.compile(r'(?:可能(?:是)?|疑似|看起来像|看着像|不确定(?:是否|是不是)?|据说)\s*$')


def _evidenced_tag(catalog, value, dimensions, original):
    if not isinstance(value, dict):
        return None
    evidence = value.get('evidence')
    confidence = value.get('confidence')
    if (not isinstance(evidence, str) or not evidence.strip() or evidence not in original
            or confidence not in ('high', 'low')):
        return None
    try:
        tag = catalog.resolve(value.get('tag_id'), dimensions)
    except ValueError:
        return None
    return {**tag, 'evidence': evidence, 'confidence': confidence, 'source': 'product_description'}


def creation_requirements(catalog, text, proposals=()):
    """Ground requested tags in their quoted clause and keep its actual polarity."""
    proposed = {}
    for value in proposals:
        match = _evidenced_tag(catalog, value, REQUIREMENT_DIMENSIONS, text)
        if match and match['confidence'] == 'high' and value.get('polarity') == 'prefer':
            proposed.setdefault(match['id'], set()).add(match['evidence'])
    tags = [tag for tag in catalog.tags.values() if tag['dimension_id'] in REQUIREMENT_DIMENSIONS]
    signals, unmapped = {}, []
    for raw in re.split(r'[，。；！？,;!?\n]+|但(?:是)?|而是', text):
        clause = raw.strip()
        if not clause:
            continue
        cues = list(REQUIREMENT_CUE.finditer(clause))
        matched = False
        for tag in tags:
            dim, label = tag['dimension_id'], tag['value']
            for alias in (label, *REQUIREMENT_ALIASES.get((dim, label), ())):
                if alias == '痛点' and not any(word in clause for word in ('开头', '开场', '切入')):
                    continue
                for anchor in re.finditer(re.escape(alias), clause):
                    local = [cue for cue in cues if cue.end() <= anchor.start()]
                    polarity = local[-1].lastgroup if local else None
                    if not polarity and not cues and '不要只' not in clause:
                        bare = clause.strip('「」“”" ')
                        if (bare in (alias, alias + '穿搭', alias + '开场', alias + '形式')
                                or any(alias in proof and proof in clause for proof in proposed.get(tag['id'], ()))):
                            polarity = 'prefer'
                    if polarity == 'exclude' or (polarity == 'prefer' and dim in CREATION_PREFERENCES):
                        key = (tag['id'], polarity)
                        signals.setdefault(key, {'tag_id': tag['id'], 'polarity': polarity,
                            'source': 'extra_requirements', 'evidence': clause, 'confidence': 'high'})
                        matched = True
        if not matched:
            unmapped.append(clause)
    return list(signals.values()), list(dict.fromkeys(unmapped))


def _explicit_main_product(catalog, original):
    """Keep a named main garment separate from a following pairing suggestion."""
    match = re.search(r'(?:搭配|配上|内搭|下搭|外搭)(?!的)(?=\s*[^，。；、！？,.!?;\n\s])', original)
    if not match:
        return None
    leading = original[:match.start()]
    matches = [tag for tag in catalog.tags.values()
               if tag['dimension_id'] == 'garment_category' and tag['value'] in leading]
    matches = [tag for tag in matches
               if not any(tag['value'] != other['value'] and tag['value'] in other['value']
                          for other in matches)]
    if len(matches) != 1:
        return None
    return {**matches[0], 'evidence': matches[0]['value'], 'confidence': 'high',
            'source': 'product_description'}


def _styling_spans(original):
    patterns = (
        r'(?:搭配|配上|内搭|下搭|外搭)(?!的)([^，。；、！？,.!?;\n]+)',
        r'(?:与|和|跟)([^，。；、！？,.!?;\n]+?)(?:搭配|配穿)',
    )
    return [match.span(1) for pattern in patterns for match in re.finditer(pattern, original)]


def _evidence_subject(original, tag, styling_spans):
    evidence = tag['evidence']
    anchors = [match.span() for match in re.finditer(re.escape(tag['value']), evidence)]
    spans = anchors or [(0, len(evidence))]
    ownership = set()
    for found in re.finditer(re.escape(evidence), original):
        for start, end in spans:
            start, end = start + found.start(), end + found.start()
            if any(left <= start and end <= right for left, right in styling_spans):
                ownership.add('styling_item')
            elif any(left < end and start < right for left, right in styling_spans):
                return None
            else:
                ownership.add('main_product')
    return next(iter(ownership)) if len(ownership) == 1 else None


def denied_product_tag(original, tag):
    spans = _styling_spans(original)
    return any((PRODUCT_NEGATION.search(original[max(0, match.start() - 16):match.start()])
                or re.match(r'(?:效果)?(?:不明显|不突出)', original[match.end():]))
               and not any(left <= match.start() < right for left, right in spans)
               for match in re.finditer(re.escape(tag['value']), original))


def assessed_product_tag(catalog, value, dimensions, original):
    tag = _evidenced_tag(catalog, value, dimensions, original)
    if not tag:
        return None
    subject = _evidence_subject(original, tag, _styling_spans(original))
    if subject is None:
        return None
    if value.get('subject') == 'styling_item':
        subject = 'styling_item'
    if denied_product_tag(original, tag):
        return None
    qualified = any(PRODUCT_UNCERTAINTY.search(original[max(0, match.start() - 16):match.start()])
                    for match in re.finditer(re.escape(tag['value']), original))
    return {**tag, 'source': 'extracted', 'subject': subject,
            'confidence': tag['confidence'] if not qualified and tag['value'] in tag['evidence'] else 'low'}


def require_consistent_category(normalized):
    conflict = next((item for item in normalized.get('conflicts') or []
                     if isinstance(item, dict) and item.get('field') == 'category_id'), None)
    if conflict:
        selected, inferred = conflict['selected']['value'], conflict['inferred']['value']
        raise ValueError(f'所选品类「{selected}」与商品描述中的主商品「{inferred}」冲突。'
                         '请核对服饰品类或明确商品描述后再生成。')


def normalize_request(request, catalog, parsed) -> NormalizedCreationRequestV1:
    original = request['product_description']
    styling_spans = _styling_spans(original)
    extracted = (_explicit_main_product(catalog, original)
                 or _evidenced_tag(catalog, parsed['category'], ('garment_category',), original))
    if extracted and _evidence_subject(original, extracted, styling_spans) != 'main_product':
        extracted = None
    category = catalog.tags.get(request['category_id'])
    conflicts = []
    level1 = request.get('category_level1')
    if extracted and extracted['confidence'] == 'high':
        if category is None:
            if level1 is not None and extracted['subcategory'] != level1:
                conflicts.append({'field': 'category_id', 'selected': {'value': level1}, 'inferred': extracted})
            else:
                category = extracted
        elif category['id'] != extracted['id']:
            conflicts.append({'field': 'category_id', 'selected': category, 'inferred': extracted})
    resolved_category = None
    if category:
        resolved_category = {'tag_id': category['id'], 'level1': category['subcategory'],
                             'level2': category['value'],
                             'source': 'user' if request['category_id'] else 'extracted'}
        if 'evidence' in category:
            resolved_category['evidence_text'] = category['evidence']

    fact_text = '\n'.join(filter(None, (original, request.get('product_facts_text'))))
    facts = {}
    for value in parsed['product_facts']:
        tag = assessed_product_tag(catalog, value, FACT_DIMENSIONS, fact_text)
        if tag:
            subject, confidence = tag['subject'], tag['confidence']
            key = tag['id'], subject
            existing = facts.get(key)
            if not existing or (existing['confidence'] == 'low' and confidence == 'high'):
                facts[key] = {'tag_id': tag['id'], 'source': 'extracted', 'subject': subject,
                              'evidence_text': tag['evidence'], 'confidence': confidence,
                              'dimension': tag['dimension'], 'value': tag['value']}
    for tag_id in request.get('product_fact_ids', []):
        tag = catalog.tags[tag_id]
        facts[tag_id, 'main_product'] = {'tag_id': tag_id, 'source': 'user', 'subject': 'main_product',
            'evidence_text': tag['value'], 'confidence': 'high', 'dimension': tag['dimension'], 'value': tag['value']}
    preferences = {key: [catalog.tags[tag_id] for tag_id in request[key]] for key in MULTI_FIELDS}
    preferences['styling_experience_ids'] = [catalog.tags[tag_id] for tag_id in request.get('product_fact_ids', [])
                                            if catalog.tags[tag_id]['dimension_id'] == 'styling_experience']
    preferences.update({key: [catalog.tags[request[key]]] if request[key] else []
                        for key in SINGLE_FIELDS if key != 'category_id'})
    signals, unmapped_requirements = creation_requirements(
        catalog, request['extra_requirements'], parsed.get('creation_requirements', []))
    excluded = [signal['tag_id'] for signal in signals if signal['polarity'] == 'exclude'
                and catalog.tags[signal['tag_id']]['dimension_id'] == 'opening_hook']
    unmapped = list(dict.fromkeys(text for text in parsed['unmapped_text']
                                  if isinstance(text, str) and text.strip() and text in original))
    selling = {}
    for value in parsed.get('selling_points', []):
        tag = assessed_product_tag(catalog, value, ('selling_points',), original)
        if tag and tag['confidence'] == 'high' and tag['subject'] == 'main_product':
            selling[tag['id']] = tag
    return {'request': request, 'resolved_category': resolved_category,
            'preferences': preferences, 'product_facts': list(facts.values()),
            'forbidden_opening_hook_ids': excluded, 'unresolved_phrases': unmapped, 'conflicts': conflicts,
            'suggested_selling_points': list(selling.values()), 'creation_requirements': signals,
            'unmapped_requirements': unmapped_requirements}


