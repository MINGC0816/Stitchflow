"""Structured LLM operations for reusable copywriting strategy cards."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from app.legacy.strategy_taxonomy import L1_STRATEGIES, CATEGORIES, AUDIENCES, NEEDS


CARD_FIELDS = (
    'strategy_name', 'primary_strategy', 'applicable_categories',
    'applicable_audiences', 'applicable_needs', 'creative_logic',
    'source_sample_ids',
)
LIST_FIELDS = (
    'applicable_categories', 'applicable_audiences', 'applicable_needs',
    'source_sample_ids',
)


class StrategyValidationError(ValueError):
    def __init__(self, message, *, raw_response='', errors=None):
        super().__init__(message)
        self.raw_response = raw_response
        self.errors = errors or [message]


def read_prompt(path: Path) -> dict:
    text = Path(path).read_text(encoding='utf-8-sig').strip()
    if not text:
        raise ValueError(f'策略提示词为空：{path.name}')
    import hashlib
    return {'name': path.stem, 'text': text,
            'hash': hashlib.sha256(text.encode('utf-8')).hexdigest(), 'version': '1.0'}


def parse_json(raw: str):
    value = (raw or '').strip()
    fenced = re.fullmatch(r'```(?:json)?\s*(.*?)\s*```', value, re.I | re.S)
    if fenced:
        value = fenced.group(1).strip()
    try:
        return json.loads(value)
    except json.JSONDecodeError as error:
        raise StrategyValidationError(
            f'模型没有返回合法 JSON：{error.msg}（位置 {error.pos}）',
            raw_response=raw) from None


def _clean_list(value, field, errors, limit=20):
    if not isinstance(value, list):
        errors.append(f'{field} 必须是数组')
        return []
    result = []
    for item in value[:limit]:
        if not isinstance(item, str) or not item.strip():
            errors.append(f'{field} 只能包含非空字符串')
            continue
        clean = item.strip()[:300]
        if clean not in result:
            result.append(clean)
    return result


def normalize_card(value, valid_source_ids=None, *, require_templates=True) -> tuple[dict, list[str]]:
    errors = []
    if not isinstance(value, dict):
        return {}, ['策略卡必须是对象']
    card = {}
    for field in ('strategy_name', 'primary_strategy', 'creative_logic'):
        item = value.get(field)
        if not isinstance(item, str) or not item.strip():
            errors.append(f'{field} 必须是非空字符串')
            card[field] = ''
        else:
            card[field] = item.strip()[:1000]
    for field in LIST_FIELDS:
        card[field] = _clean_list(value.get(field), field, errors,
                                  100 if field == 'source_sample_ids' else 20)
    if card['primary_strategy'] not in L1_STRATEGIES:
        errors.append('primary_strategy 必须属于固定 L1 词表')
    for field,allowed in (('applicable_categories',CATEGORIES),('applicable_audiences',AUDIENCES),('applicable_needs',NEEDS)):
        if any(value not in allowed for value in card[field]):
            errors.append(field+' 包含未标准化的值')
    if not card['source_sample_ids']:
        errors.append('source_sample_ids 不能为空')
    if valid_source_ids is not None:
        invalid = sorted(set(card['source_sample_ids']) - set(valid_source_ids))
        if invalid:
            errors.append('source_sample_ids 包含输入之外的来源：' + '、'.join(invalid[:5]))
    templates = value.get('templates')
    if not isinstance(templates, list) or (require_templates and not templates):
        if require_templates:
            errors.append('templates 至少需要一个 L3 创作模板')
        templates = []
    card['templates'] = []
    for index, template in enumerate(templates[:20]):
        prefix = f'templates[{index}]'
        if not isinstance(template, dict):
            errors.append(prefix + ' 必须是对象')
            continue
        normalized = {}
        for field in ('template_name',):
            item = template.get(field)
            if not isinstance(item, str) or not item.strip():
                errors.append(prefix + '.' + field + ' 必须是非空字符串')
                normalized[field] = ''
            else:
                normalized[field] = item.strip()[:160]
        for field in ('structure', 'hook_patterns', 'writing_guidelines'):
            normalized[field] = _clean_list(template.get(field), prefix + '.' + field, errors)
        if not normalized['structure']:
            errors.append(prefix + '.structure 至少需要一个可执行步骤')
        if not normalized['writing_guidelines']:
            errors.append(prefix + '.writing_guidelines 至少需要一条写作要求')
        template_sources = template.get('source_sample_ids', card['source_sample_ids'])
        normalized['source_sample_ids'] = _clean_list(template_sources, prefix + '.source_sample_ids', errors, 100)
        if not normalized['source_sample_ids']:
            normalized['source_sample_ids'] = list(card['source_sample_ids'])
        if not set(normalized['source_sample_ids']).issubset(set(card['source_sample_ids'])):
            errors.append(prefix + '.source_sample_ids 必须属于策略来源')
        card['templates'].append(normalized)
    return card, errors


def validate_strategy_output(parsed, valid_source_ids) -> list[dict]:
    if not isinstance(parsed, dict) or set(parsed) != {'strategies'}:
        raise StrategyValidationError('输出必须且只能包含 strategies')
    values = parsed.get('strategies')
    if not isinstance(values, list):
        raise StrategyValidationError('strategies 必须是数组')
    cards, errors = [], []
    for index, value in enumerate(values):
        card, current = normalize_card(value, valid_source_ids)
        if current:
            errors.extend(f'strategies[{index}].{message}' for message in current)
        cards.append(card)
    if errors:
        raise StrategyValidationError('策略卡结构校验失败：' + '；'.join(errors[:10]), errors=errors)
    return cards


def analysis_payload(row: dict) -> dict:
    result = row.get('result') or json.loads(row['result_json'])
    payload = {'sample_id': row['document_id'],
               'fashion_domain': result.get('fashion_domain', {}),
               'copywriting': result.get('copywriting', {})}
    if 'managed_fields' in result:
        payload['managed_fields'] = result['managed_fields']
    if 'focus_tags' in result:
        payload['focus_tags'] = result['focus_tags']
    if 'source_data' in result.get('managed_fields',{}):
        payload['content_sequence'] = result.get('content_sequence',[])
        payload['knowledge_relations'] = result.get('knowledge_relations',[])
    return payload


def card_payload(card: dict) -> dict:
    payload = {key: card.get(key, []) if key in LIST_FIELDS else card.get(key, '')
            for key in CARD_FIELDS if key != 'source_sample_ids'} | {
                'strategy_id': card.get('strategy_id'),
                'source_sample_ids': card.get('source_sample_ids', [])}
    payload['templates'] = [{key: item.get(key, []) if key != 'template_name' else item.get(key, '')
                             for key in ('template_name', 'structure', 'hook_patterns',
                                         'writing_guidelines', 'source_sample_ids')}
                            for item in card.get('templates', [])]
    return payload


def _call(llm, prompt, payload, *, token_limit=8000):
    messages = [{'role': 'system', 'content': prompt['text']},
                {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}]
    started = time.perf_counter()
    raw = llm.chat(messages, token_limit=token_limit)
    return raw, round((time.perf_counter() - started) * 1000)


def induce(llm, prompt, analyses: list[dict]) -> dict:
    payload = [analysis_payload(row) for row in analyses]
    raw, latency = _call(llm, prompt, payload)
    try:
        cards = validate_strategy_output(parse_json(raw), {x['sample_id'] for x in payload})
    except StrategyValidationError as error:
        error.raw_response = raw
        raise
    return {'cards': cards, 'raw_response': raw, 'latency_ms': latency}


def merge(llm, prompt, cards: list[dict]) -> dict:
    source_ids = {item for card in cards for item in card.get('source_sample_ids', [])}
    raw, latency = _call(llm, prompt, [card_payload(card) for card in cards])
    try:
        merged = validate_strategy_output(parse_json(raw), source_ids)
    except StrategyValidationError as error:
        error.raw_response = raw
        raise
    return {'cards': merged, 'raw_response': raw, 'latency_ms': latency}


def match(llm, prompt, analysis: dict, candidates: list[dict]) -> dict:
    payload = {'document': analysis_payload(analysis),
               'candidate_strategies': [card_payload(card) for card in candidates]}
    raw, latency = _call(llm, prompt, payload, token_limit=2500)
    parsed = parse_json(raw)
    if not isinstance(parsed, dict) or set(parsed) != {'matches'} or not isinstance(parsed['matches'], list):
        raise StrategyValidationError('匹配输出必须且只能包含 matches 数组', raw_response=raw)
    allowed, matches, errors = {x['strategy_id'] for x in candidates}, [], []
    for index, item in enumerate(parsed['matches']):
        if not isinstance(item, dict):
            errors.append(f'matches[{index}] 必须是对象'); continue
        strategy_id, matched = item.get('strategy_id'), item.get('matched')
        confidence, reason = item.get('confidence'), item.get('reason')
        if strategy_id not in allowed: errors.append(f'matches[{index}].strategy_id 不存在')
        if not isinstance(matched, bool): errors.append(f'matches[{index}].matched 必须是布尔值')
        if not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
            errors.append(f'matches[{index}].confidence 必须在 0～1')
        if not isinstance(reason, str) or not reason.strip(): errors.append(f'matches[{index}].reason 不能为空')
        if not errors or strategy_id in allowed:
            matches.append({'strategy_id': strategy_id, 'matched': matched,
                            'confidence': float(confidence) if isinstance(confidence, (int, float)) else 0,
                            'reason': str(reason or '')[:500]})
    if errors:
        raise StrategyValidationError('匹配结果校验失败：' + '；'.join(errors[:10]),
                                      raw_response=raw, errors=errors)
    return {'matches': matches, 'raw_response': raw, 'latency_ms': latency}


def reinduce(llm, prompt, existing: dict, analyses: list[dict]) -> dict:
    payload = {'existing_strategy': card_payload(existing),
               'remaining_sources': [analysis_payload(row) for row in analyses]}
    raw, latency = _call(llm, prompt, payload)
    parsed = parse_json(raw)
    if not isinstance(parsed, dict) or set(parsed) != {'insufficient', 'strategy'}:
        raise StrategyValidationError('重新归纳输出字段不正确', raw_response=raw)
    if not isinstance(parsed['insufficient'], bool):
        raise StrategyValidationError('insufficient 必须是布尔值', raw_response=raw)
    if parsed['insufficient']:
        return {'insufficient': True, 'card': None, 'raw_response': raw, 'latency_ms': latency}
    card, errors = normalize_card(parsed['strategy'], {x['document_id'] for x in analyses})
    if errors:
        raise StrategyValidationError('重新归纳结构校验失败：' + '；'.join(errors[:10]),
                                      raw_response=raw, errors=errors)
    return {'insufficient': False, 'card': card, 'raw_response': raw, 'latency_ms': latency}
