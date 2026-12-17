"""[DEPRECATED / 已废弃] 旧版模板内创作编排，保留供兼容和未来参考。

当前共享创作入口使用 common_creative.CommonCreative。server.py 和
analysis_templates.py 仍初始化本实现；estimate_speech 仍被当前链路复用。
本标注不改变运行行为，不应直接删除或注释整个模块。
"""

from __future__ import annotations

import re
from app.creation.speech_budget import CHARS_PER_SECOND

from app.creation.creative_contract import FACT_DIMENSIONS, load_catalog, validate_request
from app.creation.creative_engine import call_json, create_plans, generate_drafts, load_prompts, quality_review, revise_draft
from app.legacy.creative_retrieval import REQUIREMENT_DIMENSIONS, normalize_request, require_consistent_category
from app.legacy.strategy_retrieval import RetrievalLimits, retrieve_context


class CreativeService:
    def __init__(self, store, strategy_store, llm, prompt_dir, *, catalog=None, fields=None, field_history=None):
        self.store, self.strategy_store, self.llm = store, strategy_store, llm
        self.prompts = load_prompts(prompt_dir)
        self.catalog = catalog if catalog is not None else load_catalog()
        self.fields = fields
        self.field_history = field_history

    def active_catalog(self, snapshot=None):
        if not self.catalog:
            raise ValueError('缺少 V1.1 标签 ID 词表。')
        if snapshot is None and self.fields:
            snapshot = self.fields()
        return self.catalog.active(snapshot['groups']) if snapshot else self.catalog

    def saved_catalog(self, snapshot):
        history = self.field_history() if self.field_history else []
        if snapshot:
            history = [snapshot['groups'], *history]
        return self.catalog.with_fields(*history)

    def options(self):
        snapshot = self.fields() if self.fields else None
        catalog = self.active_catalog(snapshot)
        metadata = self.options_metadata() if hasattr(self, 'options_metadata') else {}
        return {**catalog.options(), **metadata, 'fact_dimensions': list(FACT_DIMENSIONS),
                'dictionary_revision': snapshot['revision'] if snapshot else None,
                'inactive_tags': [tag for key, tag in self.saved_catalog(snapshot).tags.items() if key not in catalog.tags]}

    def create_session(self):
        template = self.template_snapshot() if hasattr(self, 'template_snapshot') else None
        return self.store.create_session(validate_request({'duration_seconds': 30}, self.catalog, draft=True),
                                         template=template)

    def update_config(self, session_id, values, revision):
        # Keep saved IDs readable even after a dictionary entry is retired.
        # The active dictionary is validated again before sending a model task.
        snapshot = self.fields() if self.fields else None
        active = self.active_catalog(snapshot)
        try:
            clean = validate_request(values, active, draft=True)
        except ValueError:
            clean = validate_request(values, self.saved_catalog(snapshot), draft=True)
        return self.store.save_config(session_id, clean, revision)

    def parse_brief(self, brief, *, catalog=None):
        catalog = catalog or self.active_catalog()
        clean = validate_request(brief, catalog)
        dimensions = {'garment_category', 'selling_points', *FACT_DIMENSIONS}
        if clean['extra_requirements']:
            dimensions.update(REQUIREMENT_DIMENSIONS)
        tag_options = catalog.model_options(dimensions)
        parsed = call_json(self.llm, self.prompts['parse'],
                           {'product_description': clean['product_description'],
                            'product_facts_text': clean.get('product_facts_text', ''),
                            'extra_requirements': clean['extra_requirements'],
                            'tag_options': tag_options}, 2400)
        if (not isinstance(parsed, dict) or 'category' not in parsed
                or not isinstance(parsed.get('product_facts'), list)
                or not isinstance(parsed.get('unmapped_text'), list)
                or not isinstance(parsed.get('selling_points', []), list)
                or not isinstance(parsed.get('creation_requirements', []), list)):
            raise ValueError('商品解析返回了不正确的结构。')
        return normalize_request(clean, catalog, parsed)

    def retrieve_strategy(self, normalized, *, catalog=None, limits=RetrievalLimits(), multiple_versions=False):
        require_consistent_category(normalized)
        strategies, knowledge_rows = self.strategy_store.retrieval_snapshot()
        return retrieve_context(normalized, catalog or self.active_catalog(), strategies, knowledge_rows,
                                limits=limits, multiple_versions=multiple_versions)

    def generate(self, brief, *, count=3, reference=None, instruction=''):
        catalog = self.active_catalog()
        prompt_brief = self.parse_brief(brief, catalog=catalog)
        require_consistent_category(prompt_brief)
        if prompt_brief['resolved_category'] is None:
            raise ValueError('请先确定主商品的二级品类。')
        context = self.retrieve_strategy(prompt_brief, catalog=catalog)
        trace = context['retrieval_trace']
        selected = context['selected_strategy']
        strategies = []
        main_strategy_id = None
        if selected:
            card = selected['card']
            main_strategy_id = selected['strategy_id']
            strategies = [{'strategy_id': main_strategy_id, 'strategy_name': card['name'], **card}]
        cases = context['retrieved_knowledge_cards']
        if hasattr(self.llm, 'note'):
            self.llm.note('retrieval', {
                'strategies': [{'strategy_id': x['strategy_id'], 'strategy_name': x['strategy_name']}
                               for x in strategies],
                'cases': [{'case_id': x['case_id'], 'title': x['title']} for x in cases],
                'retrieval_status': context['retrieval_status'],
                'deciding_layer': trace['deciding_layer'],
                'selected_ranking': trace['selected_ranking'],
                'requirement_signals': trace['requirement_signals'],
                'input_conflicts': trace['input_conflicts'],
                'inference_conflicts': trace['inference_conflicts'],
            })
        if trace['input_conflicts']:
            labels = '、'.join(catalog.tags[tag_id]['value'] for tag_id in trace['conflicting_input_tag_ids'])
            raise ValueError(f'创作配置与额外要求存在冲突（{labels}）。请核对相关选项或修改额外要求。')
        ignored_facts = {item['extracted_tag_id'] for item in trace['inference_conflicts']
                         if item['reason'] == 'user_fact_over_extracted'}
        ignored_selling = {item['extracted_tag_id'] for item in trace['inference_conflicts']
                           if item['reason'] == 'extra_exclusion_over_extracted'}
        prompt_brief['product_facts'] = [item for item in prompt_brief['product_facts']
            if item['source'] == 'user' or item['subject'] != 'main_product' or item['tag_id'] not in ignored_facts]
        prompt_brief['suggested_selling_points'] = [item for item in prompt_brief['suggested_selling_points']
                                                  if item['id'] not in ignored_selling]
        payload = {'brief': prompt_brief, 'strategies': strategies, 'knowledge_cases': cases,
                   'reference_draft': reference, 'instruction': instruction}
        plans = create_plans(self.llm, self.prompts['plan'], payload, count, main_strategy_id=main_strategy_id)
        generated = generate_drafts(self.llm, self.prompts['generate'], prompt_brief, plans)
        reviewed = quality_review(self.llm, self.prompts['quality'], prompt_brief, plans, generated)
        values = []
        for plan, review in zip(plans, reviewed):
            content = review['content']
            seconds = estimate_speech(content)
            target = brief['duration_seconds']
            values.append({
                'name': plan['name'], 'strategy_id': plan['strategy_id'],
                'strategy_name': plan['strategy_name'] if plan['strategy_id'] else None,
                'creative_angle': plan['creative_angle'], 'content': content,
                'estimated_seconds': seconds,
                'quality': {'passed': review['passed'], 'issues': review['issues'],
                            'duration_target_seconds': target,
                            'duration_within_range': target * 0.65 <= seconds <= target * 1.35},
                'plan': {**plan, 'reference_case_ids': [item['case_id'] for item in cases]},
            })
        return values

    def revise(self, brief, target, instruction, messages):
        catalog = self.active_catalog()
        brief = validate_request(brief, catalog)
        normalized = normalize_request(brief, catalog, {'category': None, 'product_facts': [], 'unmapped_text': []})
        return revise_draft(self.llm, self.prompts['revise'], normalized, target, instruction,
                            recent_messages=messages)['content']


def estimate_speech(content,*,rounded=True):
    seconds=len(re.findall(r'[\u4e00-\u9fffA-Za-z0-9]', content)) / CHARS_PER_SECOND
    return round(seconds,1) if rounded else seconds

