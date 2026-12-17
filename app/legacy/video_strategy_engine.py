"""Group knowledge cards and generate evidence-checked video strategies."""

from __future__ import annotations
from app.paths import PROMPTS_DIR

import json
import logging
from collections import defaultdict
from pathlib import Path

from app.shared.llm_settings import StructuredOutputUnsupported
from app.legacy.strategy_engine import parse_json, read_prompt
from app.legacy.video_strategy_evidence import EvidenceIndex, StrategyDictionary, preserve_candidates
from app.legacy.video_strategy_schema import response_format


LOG = logging.getLogger(__name__)
PROMPT_DIR = PROMPTS_DIR
PROMPT_FILES = {
    'induction': 'video_strategy_induction_v1.md',
    'merge': 'video_strategy_merge_v1.md',
}


class VideoStrategyGenerator:
    def __init__(self, llm, prompt_dir=None, *, batch_size=20, model=None, retries=1):
        if type(batch_size) is not int or not 1 <= batch_size <= 20:
            raise ValueError('batch_size 必须为 1～20 的整数')
        if type(retries) is not int or not 0 <= retries <= 5:
            raise ValueError('retries 必须为 0～5 的整数')
        if model is not None and (not isinstance(model, str) or not 1 <= len(model) <= 120
                                  or any(ch.isspace() for ch in model)):
            raise ValueError('model 必须为不含空白的模型名称')
        self.llm = llm
        self.batch_size = batch_size
        self.model = model
        self.retries = retries
        self.prompts = {phase: read_prompt(Path(prompt_dir or PROMPT_DIR) / filename)
                        for phase, filename in PROMPT_FILES.items()}
        self._formats = [response_format(), {'type': 'json_object'}, None]

    def _ask(self, phase, payload, formats):
        messages = [{'role': 'system', 'content': self.prompts[phase]['text']},
                    {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}]
        while True:
            kwargs = {'overrides': {'model': self.model}} if self.model else {}
            if formats[0] is not None:
                kwargs['response_format'] = formats[0]
            try:
                return self.llm.chat(messages, **kwargs)
            except StructuredOutputUnsupported:
                if len(formats) == 1:
                    raise
                LOG.info('模型拒绝结构化输出模式 %s，尝试兼容模式', formats.pop(0)['type'])

    def _run_phase(self, phase, batch, payload, evidence, formats, errors, candidates=()):
        repair = {}
        for attempt in range(self.retries + 1):
            raw = ''
            try:
                raw = self._ask(phase, {**payload, **repair}, formats)
                strategies = evidence.validate_output(parse_json(raw))
                if candidates:
                    strategies = preserve_candidates(strategies, candidates, evidence)
                return strategies
            except (ValueError, RuntimeError) as exc:
                message = str(exc).split('\n', 1)[0][:1000]
                repair = {'validation_error': message, 'previous_output': raw[:16000]}
                LOG.warning('策略生成 %s 失败 group=%s batch=%s attempt=%s %s',
                            phase, payload['group'], batch, attempt + 1, message)
        errors.append({'group': payload['group'], 'phase': phase, 'batch': batch, 'error': message})
        return None

    def generate(self, knowledge_cards, dictionary):
        """Generate final strategies from the specified normalized knowledge cards."""
        config = StrategyDictionary(dictionary)
        groups = defaultdict(list)
        skipped, errors, strategies = [], [], []
        seen = set()
        formats = list(self._formats)
        parent_groups = defaultdict(list)
        parent_leaves = defaultdict(set)
        for card in knowledge_cards:
            card_id = card.get('card_id') if isinstance(card, dict) else None
            try:
                if not isinstance(card_id, str) or not card_id.strip() or card_id in seen:
                    raise ValueError('知识卡 ID 缺失或重复')
                seen.add(card_id)
                key, normalized = config.prepare(card)
                groups[key].append(normalized)
                level1, level2 = key
                parent_groups[level1].append(normalized)
                parent_leaves[level1].add(level2)
            except ValueError as exc:
                skipped.append({'card_id': card_id, 'reason': str(exc)})
                LOG.info('跳过知识卡 %s %s', card_id, exc)

        for (level1, level2), cards in groups.items():
            group = {'categories': {'level1': level1, 'level2': [level2]}}
            strategies.extend(self._generate_group(group, cards, dictionary, config, formats, errors))
        for level1, cards in parent_groups.items():
            if len(parent_leaves[level1]) < 2:
                continue
            group = {'categories': {'level1': level1, 'level2': []}}
            strategies.extend(self._generate_group(group, cards, dictionary, config, formats, errors))
        return {'strategies': strategies, 'skipped': skipped, 'errors': errors}

    def _generate_group(self, group, cards, dictionary, config, formats, errors):
        if len(cards) < 2:
            LOG.info('策略分组样本不足 group=%s count=%s', group, len(cards))
            return []
        payload = {'group': group, 'dictionary': dictionary}
        candidates = []
        for index, offset in enumerate(range(0, len(cards), self.batch_size), 1):
            batch_cards = cards[offset:offset + self.batch_size]
            LOG.info('归纳策略 group=%s batch=%s count=%s', group, index, len(batch_cards))
            outcome = self._run_phase('induction', index,
                                      {**payload, 'knowledge_cards': batch_cards},
                                      EvidenceIndex(config, group, batch_cards), formats, errors)
            if outcome is not None:
                candidates.extend(outcome)
        evidence = EvidenceIndex(config, group, cards)
        if len(candidates) > 1:
            LOG.info('比较策略候选 group=%s count=%s', group, len(candidates))
            candidates = self._run_phase('merge', None,
                                         {**payload, 'knowledge_cards': [], 'candidates': candidates},
                                         evidence, formats, errors, candidates) or []
        return [card for card in candidates if evidence.publishable(card)]
