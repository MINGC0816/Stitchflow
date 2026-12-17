"""Validate strategy references against the configured dictionary and source cards."""

from __future__ import annotations

from copy import deepcopy

from app.analysis.analysis_content import validate_content_sequence
from app.creation.creative_contract import load_catalog
from app.analysis.focus_tags import product_focus_ids, validate_focus_refs
from app.analysis.analysis_fields import validate_group_fields


VISUAL_DIMENSIONS = {'camera_design', 'subject_actions'}
CARD_FIELDS = {'name', 'categories', 'applicability', 'core_logic', 'flow',
               'key_relations', 'evidence'}


def _object(value, fields, path):
    if not isinstance(value, dict) or set(value) != fields:
        raise ValueError(f'{path} 字段应为 {", ".join(sorted(fields))}')
    return value


def _items(value, path):
    if not isinstance(value, list):
        raise ValueError(f'{path} 必须为数组')
    return value


def _text(value, path):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{path} 必须为非空文本')
    return value


def _tag(value, path):
    value = _object(value, {'dimension', 'value'}, path)
    return _text(value['dimension'], path), _text(value['value'], path)


def _tags(fields):
    return {(dimension, term) for dimension, selected in fields.items()
            for terms in (selected.values() if isinstance(selected, dict) else [selected])
            for term in terms}


class StrategyDictionary:
    def __init__(self, dictionary):
        self.field_groups = dictionary['fields']
        self.catalog = load_catalog().with_fields(self.field_groups)
        self.groups = {item['key']: item for item in dictionary['fields']}
        shooting = self.groups['shooting']['dimensions']
        fashion = self.groups['fashion']['dimensions']
        category = next((item for item in fashion if item['id'] == 'garment_category'), None)
        if not category or not category['subcategories'] or not dictionary['content_functions']:
            raise ValueError('策略生成需要配置服饰一、二级品类和内容功能字典')
        self.category = category['name']
        self.categories = {child['name']: child['values'] for child in category['subcategories']}
        self.visual_dimensions = {item['name'] for item in shooting if item['id'] in VISUAL_DIMENSIONS}
        self.functions = dictionary['content_functions']
        self.function_names = {item['name'] for item in self.functions}
        self.opening_functions = {item['name'] for item in self.functions if item['category'] == '吸引注意'}
        self.relation_types = {item['code']: item for item in dictionary['relation_types']}

    @staticmethod
    def _endpoint_matches(tag, endpoint, attributes):
        if not isinstance(tag, dict) or tag.get('dimension') != endpoint['dimension']:
            return False
        child, value = tag.get('subcategory'), tag.get('value')
        if not isinstance(value, str) or (child is not None and not isinstance(child, str)):
            return False
        if endpoint['subcategories'] and child not in endpoint['subcategories']:
            return False
        selected = attributes[endpoint['group_key']].get(tag['dimension'], [])
        if isinstance(selected, dict):
            return value in selected.get(child, [])
        return child is None and value in selected

    def _supported_relation(self, relation, attributes, original):
        if not isinstance(relation, dict) or not isinstance(relation.get('type_code'), str):
            return False
        relation_type = self.relation_types.get(relation['type_code'])
        quote = relation.get('evidence')
        if relation_type is None or not isinstance(quote, str) or not quote.strip() or quote not in original:
            return False
        sides = ('source', 'target')
        product_index = relation.get('product_index')
        if product_index is not None and (type(product_index) is not int or product_index < 0):
            return False
        if product_index is None and any(relation_type[side]['group_key'] == 'fashion' for side in sides):
            return False
        return all(self._endpoint_matches(relation.get(side), relation_type[side], attributes)
                   for side in sides)

    def prepare(self, card):
        attributes = card.get('attributes')
        if not isinstance(attributes, dict):
            raise ValueError('attributes 必须为对象')
        attributes = {'shooting': {}, **attributes}
        _object(attributes, {'fashion', 'shooting'}, 'attributes')
        for key, group in self.groups.items():
            errors = validate_group_fields(attributes[key], group)
            if errors:
                raise ValueError(errors[0])
        fashion = attributes['fashion']
        selected = fashion.get(self.category, {})
        categories = [(name, term) for name, terms in selected.items() for term in terms]
        if len(categories) != 1:
            raise ValueError('缺少唯一的服饰二级品类')
        level1, level2 = categories[0]
        if level1 not in self.categories or level2 not in self.categories[level1]:
            raise ValueError('服饰品类不在配置字典中')

        sequence = _items(card.get('content_sequence'), 'content_sequence')
        if not sequence:
            raise ValueError('缺少内容序列')
        original = ''.join(part['original_text'] for part in sequence if isinstance(part, dict)
                           and isinstance(part.get('original_text'), str))
        errors = validate_content_sequence(sequence, self.functions, original)
        if errors:
            raise ValueError(errors[0])
        relations = card.get('relations')
        relations = [] if relations is None else _items(relations, 'relations')
        relations = [item for item in relations if self._supported_relation(item, attributes, original)]
        focus = validate_focus_refs(card.get('focus_tags'), self.catalog,
                                    product_focus_ids(self.catalog, self.field_groups, fashion))
        normalized = {'card_id': card['card_id'], 'attributes': attributes, 'relations': relations,
                      'content_sequence': sequence, 'focus_tags': focus}
        return (level1, level2), normalized


def _ordered_subsequence(functions, sequence):
    remaining = iter(part['function'] for part in sequence)
    return all(any(function == candidate for candidate in remaining) for function in functions)


class EvidenceIndex:
    def __init__(self, config, group, cards):
        self.config, self.group = config, group
        self.cards = {card['card_id']: card for card in cards}

    def _scope(self, cards):
        return {value for card in cards
                for value in card['attributes']['fashion'][self.config.category][self.group['categories']['level1']]}

    def publishable(self, strategy):
        ids = strategy['evidence']['source_card_ids']
        if len(ids) < 2:
            return False
        if self.group['categories']['level2']:
            return True
        return len(self._scope([self.cards[card_id] for card_id in ids])) >= 2

    def _validate_categories(self, categories, cards):
        if self.group['categories']['level2']:
            if categories != self.group['categories']:
                raise ValueError('categories 必须等于本组有来源支持的一、二级品类')
            return
        _object(categories, {'level1', 'level2'}, 'categories')
        level1 = self.group['categories']['level1']
        if categories['level1'] != level1:
            raise ValueError('通用策略的一、二级品类必须属于当前一级品类')
        leaves = self._scope(cards)
        claimed = [_text(value, 'categories.level2') for value in _items(categories['level2'], 'categories.level2')]
        if not claimed:
            if leaves != set(self.config.categories[level1]):
                raise ValueError('一级品类通用策略需要每个二级品类都有来源证据')
        elif set(claimed) != leaves or len(claimed) != len(leaves):
            raise ValueError('通用策略的二级品类必须与来源实际覆盖范围一致')
        else:
            categories['level2'] = sorted(claimed)

    @staticmethod
    def _ids(value, allowed, path):
        ids = list(dict.fromkeys(_text(item, path) for item in _items(value, path)))
        if not ids or not set(ids) <= allowed:
            raise ValueError(f'{path} 需引用至少一张可用的来源知识卡')
        return ids

    def equivalent_stage(self, function, order, other_function, other_order):
        return (function == other_function or
                (order == other_order == 1 and
                 {function, other_function} <= self.config.opening_functions))

    def _stage_support(self, order, function, cards):
        techniques, visuals = set(), set()
        for card in cards:
            for part in card['content_sequence']:
                if not self.equivalent_stage(function, order, part['function'], part['order']):
                    continue
                techniques.add(part['technique'])
                for relation in card['relations']:
                    if relation['evidence'] in part['original_text']:
                        for endpoint in (relation['source'], relation['target']):
                            visuals.add((endpoint['dimension'], endpoint['value']))
        return techniques, visuals

    def _validate_flow(self, value, cards):
        flow = _items(value, 'flow')
        if not flow:
            raise ValueError('flow 不能为空')
        functions = []
        for index, stage in enumerate(flow, 1):
            _object(stage, {'order', 'function', 'goal', 'techniques', 'visual_suggestions'}, f'flow[{index}]')
            if type(stage['order']) is not int or stage['order'] != index:
                raise ValueError(f'flow[{index}].order 应为 {index}')
            function = _text(stage['function'], f'flow[{index}].function')
            if function not in self.config.function_names:
                raise ValueError(f'flow[{index}] 包含未配置的内容功能 {function}')
            functions.append(function)
            _text(stage['goal'], f'flow[{index}].goal')
            techniques, visuals = self._stage_support(index, function, cards)
            for technique in _items(stage['techniques'], f'flow[{index}].techniques'):
                if _text(technique, 'technique') not in techniques:
                    raise ValueError(f'flow[{index}] 技巧缺少对应阶段证据：{technique}')
            for suggestion in _items(stage['visual_suggestions'], f'flow[{index}].visual_suggestions'):
                tag = _tag(suggestion, 'visual_suggestions')
                if tag[0] not in self.config.visual_dimensions or tag not in visuals:
                    raise ValueError(f'flow[{index}] 画面建议缺少对应片段镜头或动作关联证据：{tag}')
        evidenced = [_ordered_subsequence(functions, card['content_sequence']) for card in cards]
        if not self.group['categories']['level2'] and not all(evidenced):
            raise ValueError('通用策略的核心流程必须得到每张来源卡的顺序证据支持')
        if not any(evidenced):
            raise ValueError('flow 必须按至少一张来源知识卡的内容序列归纳')

    def validate(self, card, *, computed=False):
        _object(card, CARD_FIELDS, '策略卡')
        _text(card['name'], 'name')
        logic = _text(card['core_logic'], 'core_logic')
        evidence_fields = {'source_card_ids', 'examples'}
        if computed:
            evidence_fields.add('support_count')
        evidence = _object(card['evidence'], evidence_fields, 'evidence')
        ids = self._ids(evidence['source_card_ids'], self.cards.keys(), 'evidence.source_card_ids')
        cards = [self.cards[card_id] for card_id in ids]
        self._validate_categories(card['categories'], cards)
        if any(logic.strip() == part['original_text'].strip()
               for source in cards for part in source['content_sequence']):
            raise ValueError('core_logic 必须提炼说服机制')
        applicability = _object(card['applicability'], {'focus_tags', 'required', 'preferred'}, 'applicability')
        focus_ids = {tag['tag_id'] for source in cards for tag in source['focus_tags']}
        applicability['focus_tags'] = validate_focus_refs(
            applicability['focus_tags'], self.config.catalog, focus_ids, field='applicability.focus_tags')
        source_tags = [_tags(item['attributes']['fashion']) | _tags(item['attributes']['shooting']) for item in cards]
        conditions = set()
        for field, supported in [('required', set.intersection(*source_tags)),
                                 ('preferred', set.union(*source_tags))]:
            for condition in _items(applicability[field], f'applicability.{field}'):
                tag = _tag(condition, f'applicability.{field}')
                if tag not in supported or tag in conditions:
                    raise ValueError(f'applicability.{field} 条件重复或缺少来源证据：{tag}')
                conditions.add(tag)

        self._validate_flow(card['flow'], cards)
        relation_keys = set()
        for relation in _items(card['key_relations'], 'key_relations'):
            _object(relation, {'relation_type', 'source', 'target', 'source_card_ids'}, 'key_relations 项')
            key = tuple(_text(relation[name], f'key_relations.{name}')
                        for name in ('relation_type', 'source', 'target'))
            if key in relation_keys or key[0] not in self.config.relation_types:
                raise ValueError(f'关联重复或类型未配置：{key}')
            relation_keys.add(key)
            rel_ids = self._ids(relation['source_card_ids'], set(ids), 'key_relations.source_card_ids')
            for card_id in rel_ids:
                if not any(key == (item['type_code'], item['source']['value'], item['target']['value'])
                           for item in self.cards[card_id]['relations']):
                    raise ValueError(f'关联 {key} 在知识卡 {card_id} 中缺少符合定义的实例')
            relation['source_card_ids'] = rel_ids

        examples = _items(evidence['examples'], 'evidence.examples')
        if not examples:
            raise ValueError('evidence.examples 至少需要一段代表性原文')
        for example in examples:
            _object(example, {'card_id', 'sequence_order', 'text'}, 'evidence.examples 项')
            source = _text(example['card_id'], 'evidence.examples.card_id')
            order = example['sequence_order']
            text = _text(example['text'], 'evidence.examples.text')
            if source not in ids or type(order) is not int or not any(
                    part['order'] == order and part['original_text'] == text
                    for part in self.cards[source]['content_sequence']):
                raise ValueError(f'代表性原文与知识卡 {source} 的片段 {order} 不一致')
        evidence['source_card_ids'] = ids
        evidence['support_count'] = len(ids)
        return card

    def validate_output(self, output):
        _object(output, {'strategies'}, '模型输出')
        cards, seen = [], set()
        for index, card in enumerate(_items(output['strategies'], 'strategies')):
            try:
                card = self.validate(card)
                ids = set(card['evidence']['source_card_ids'])
                if ids & seen:
                    raise ValueError('一张知识卡只能归入一种主要创作方法')
                seen.update(ids)
                cards.append(card)
            except ValueError as exc:
                raise ValueError(f'strategies[{index}] {exc}') from None
        return cards


def _extend_unique(target, values):
    for value in values:
        if value not in target:
            target.append(deepcopy(value))


def preserve_candidates(strategies, candidates, evidence):
    """Keep candidate evidence when the model chooses a merged strategy."""
    assigned = set()
    for strategy in strategies:
        ids = set(strategy['evidence']['source_card_ids'])
        for index, candidate in enumerate(candidates):
            candidate_ids = set(candidate['evidence']['source_card_ids'])
            if not candidate_ids & ids:
                continue
            if not candidate_ids <= ids:
                raise ValueError('合并不能拆分候选方法的来源')
            assigned.add(index)
            _extend_unique(strategy['evidence']['examples'], candidate['evidence']['examples'])
            relations = {(item['relation_type'], item['source'], item['target']): item
                         for item in strategy['key_relations']}
            for relation in candidate['key_relations']:
                key = (relation['relation_type'], relation['source'], relation['target'])
                if key in relations:
                    _extend_unique(relations[key]['source_card_ids'], relation['source_card_ids'])
                else:
                    strategy['key_relations'].append(deepcopy(relation))
            for stage in candidate['flow']:
                if not (stage['techniques'] or stage['visual_suggestions']):
                    continue
                matching = [target for target in strategy['flow'] if evidence.equivalent_stage(
                    target['function'], target['order'], stage['function'], stage['order'])]
                if not matching:
                    raise ValueError('合并后的流程缺少承接候选技巧或画面证据的阶段')
                target = min(matching, key=lambda item: (item['function'] != stage['function'],
                                                         abs(item['order'] - stage['order'])))
                for field in ('techniques', 'visual_suggestions'):
                    _extend_unique(target[field], stage[field])
        evidence.validate(strategy, computed=True)
    expected = {card_id for candidate in candidates for card_id in candidate['evidence']['source_card_ids']}
    used = {card_id for strategy in strategies for card_id in strategy['evidence']['source_card_ids']}
    if len(assigned) != len(candidates) or expected != used:
        raise ValueError('合并必须完整保留候选方法的来源，且只能使用候选来源')
    return strategies
