import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from app.analysis.analysis_store import AnalysisStore
from app.creation.creative_contract import ID_FILE, V11TagCatalog, load_catalog, validate_request
from app.creation.creative_engine import CreativeValidationError, create_plans
from app.legacy.creative_retrieval import normalize_request
from app.legacy.creative_service import CreativeService
from app.creation.creative_store import CreativeStore
from app.legacy.strategy_retrieval import retrieve_context


CODES = json.loads(ID_FILE.read_text(encoding='utf-8'))
CATALOG = load_catalog()
PROMPTS = Path(__file__).resolve().parents[1] / 'prompts'
EMPTY = {'category': None, 'product_facts': [], 'unmapped_text': []}


def tag(dimension, value):
    return next(row for row in CATALOG.tags.values()
                if row['dimension_id'] == dimension and row['value'] == value)


def code(dimension, value):
    return tag(dimension, value)['id']


def evidence(dimension, value, text):
    return {'tag_id': code(dimension, value), 'evidence': text, 'confidence': 'high'}


def brief(**fields):
    return validate_request({'product_description': '米白色针织开衫搭配牛仔裤，松弛通勤感。',
                             'duration_seconds': 30, **fields}, CATALOG)


def strategy(name, *, levels=('针织开衫',), required=(), opening='商品介绍', focus='百搭', count=2):
    return {'strategy_id': name, 'card': {'name': name,
        'categories': {'level1': '外套', 'level2': list(levels)},
        'applicability': {'focus_tags': [{'tag_id': code('selling_points', focus)}] if focus else [],
                          'required': list(required), 'preferred': []},
        'core_logic': '用实际穿搭展示可复用的搭配思路',
        'flow': [{'order': 1, 'function': opening, 'goal': '呈现商品', 'techniques': [],
                  'visual_suggestions': []}],
        'key_relations': [],
        'evidence': {'support_count': count, 'source_card_ids': [f'K{i+1}' for i in range(count)],
                     'examples': []}}}


def select_strategy(normalized, catalog, candidates):
    return retrieve_context(normalized, catalog, candidates, [])['selected_strategy']


class CreativeContractTests(unittest.TestCase):
    def test_complete_dictionary_and_required_mapping(self):
        self.assertEqual(len(CATALOG.options()['tags']), 383)
        self.assertEqual(len({item['dimension_id'] for item in CATALOG.options()['tags']}), 17)
        with self.assertRaisesRegex(ValueError, '完整覆盖'):
            V11TagCatalog({})
        with self.assertRaisesRegex(ValueError, '词表不一致'):
            V11TagCatalog({**CODES, 'fake': ['garment_category', '裤装', '针织开衫']})
        with self.assertRaisesRegex(ValueError, '权威 V1.1'):
            validate_request(brief(), None)

    def test_request_validation_and_defaults(self):
        empty = brief()
        self.assertEqual(empty['focus_tag_ids'], [])
        self.assertEqual(empty['selling_point_ids'], [])
        self.assertIsNone(empty['category_id'])
        self.assertIsNone(empty['opening_hook_id'])
        for invalid in (
            {'product_description': ' '}, {'duration_seconds': 1.5}, {'duration_seconds': True},
            {'category_id': 'made-up'}, {'category_id': code('wearing_scene', '约会')},
            {'category_level1': '无效品类'}, {'focus_tag_ids': ['invalid']},
            {'focus_tag_ids': [code('language_expression', '闺蜜分享')]},
            {'focus_tag_ids': [code('selling_points', '显高')]}, 
            {'language_expression_ids': [code('fashion_style', '法式')]},
            {'wearing_scene_ids': [code('shooting_scene', '办公室')]},
            {'clothing_style_ids': [code('fashion_style', '法式')] * 2},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                brief(**invalid)

    def test_published_ids_are_shared_by_the_form_and_validator(self):
        request = brief(category_id='F01-02-007', clothing_style_ids=['F02-02-001'],
                        audience_ids=['F06-01-006'], language_expression_ids=['S17-02-004'])
        expected = {
            'F01-02-007': ('garment_category', '外套', '针织开衫'),
            'F02-02-001': ('fashion_style', '文化与审美流派', '韩系'),
            'F06-01-006': ('target_audience', '身份与阶段', '成熟女性'),
            'S17-02-004': ('language_expression', '语气与情绪', '克制高级'),
        }
        tags = {row['id']: (row['dimension_id'], row['subcategory'], row['value'])
                for row in CATALOG.options()['tags'] if row['id'] in expected}
        self.assertEqual(tags, expected)
        self.assertEqual(request['language_expression_ids'], ['S17-02-004'])
        with self.assertRaises(ValueError):
            brief(audience_ids=['S17-02-004'])

    def test_main_category_precedes_companion_and_preserves_manual_choice(self):
        model = {**EMPTY, 'category': evidence('garment_category', '牛仔裤', '牛仔裤'),
                 'product_facts': [evidence('visual_features', '米色', '米白色')],
                 'unmapped_text': ['松弛通勤感', 'invented']}
        normalized = normalize_request(brief(), CATALOG, model)
        self.assertEqual(normalized['resolved_category'], {
            'tag_id': 'F01-02-007', 'level1': '外套', 'level2': '针织开衫',
            'source': 'extracted', 'evidence_text': '针织开衫'})
        self.assertEqual(normalized['product_facts'][0]['evidence_text'], '米白色')
        self.assertEqual(normalized['product_facts'][0]['subject'], 'main_product')
        self.assertEqual(normalized['product_facts'][0]['confidence'], 'low')
        self.assertEqual(normalized['unresolved_phrases'], ['松弛通勤感'])
        manual = normalize_request(brief(category_id=code('garment_category', '牛仔裤')), CATALOG, model)
        self.assertEqual(manual['resolved_category']['level2'], '牛仔裤')
        self.assertEqual(manual['resolved_category']['source'], 'user')
        self.assertEqual(manual['conflicts'][0]['inferred']['value'], '针织开衫')

    def test_focus_order_and_removal_are_enforced(self):
        tall, petite = code('selling_points', '显高'), code('target_audience', '小个子')
        request = brief(selling_point_ids=[tall], audience_ids=[petite], focus_tag_ids=[petite, tall])
        self.assertEqual(request['focus_tag_ids'], [petite, tall])
        self.assertEqual(validate_request({'audience_ids': []}, CATALOG, current=request)['focus_tag_ids'], [tall])
        with self.assertRaisesRegex(ValueError, '重复'):
            brief(selling_point_ids=[tall], focus_tag_ids=[tall, tall])
        with self.assertRaisesRegex(ValueError, '最多 3 项'):
            brief(selling_point_ids=[tall], focus_tag_ids=[tall] * 4)
        with self.assertRaisesRegex(ValueError, '未知字段'):
            brief(primary_intent={'mode': 'auto', 'tag_id': None})

    def test_opening_exclusion_and_waist_three_states(self):
        high_waist = {'dimension': '版型剪裁', 'value': '高腰'}
        forced = strategy('forced', opening='痛点唤起', count=10)
        fitted = strategy('fitted', required=[high_waist], count=8)
        general = strategy('general')
        text = '低腰针织开衫'
        extra = '不以痛点开头'
        select = lambda request, parsed, cards: select_strategy(normalize_request(request, CATALOG, parsed),
                                                                 CATALOG, cards)
        request = brief(product_description=text, category_id=code('garment_category', '针织开衫'),
                        extra_requirements=extra, selling_point_ids=[code('selling_points', '显高')])
        normalized = normalize_request(request, CATALOG, EMPTY)
        self.assertEqual(normalized['forbidden_opening_hook_ids'], [code('opening_hook', '痛点切入')])
        self.assertIsNone(select(request, EMPTY, [forced]))
        self.assertEqual(select(request, EMPTY, [fitted, general])['strategy_id'], 'general')
        self.assertIsNone(select(request, EMPTY, [fitted]))
        low = {**EMPTY, 'product_facts': [evidence('fit_cut', '低腰', '低腰')]}
        self.assertIsNone(select(request, low, [fitted]))
        supported = brief(product_description='高腰针织开衫', category_id=request['category_id'])
        high = {**EMPTY, 'product_facts': [evidence('fit_cut', '高腰', '高腰')]}
        self.assertEqual(select(supported, high, [fitted])['strategy_id'], 'fitted')
        self.assertEqual(select(supported, high, [fitted, general])['strategy_id'], 'general')

    def test_generation_consumes_v1_input_and_source_evidence(self):
        class LLM:
            def __init__(self):
                self.calls = []

            def chat(self, messages, *, token_limit):
                payload = json.loads(messages[-1]['content'])
                self.calls.append(payload)
                if 'tag_options' in payload:
                    response = EMPTY
                elif 'strategies' in payload:
                    self_test.assertEqual(payload['brief']['resolved_category']['level2'], '针织开衫')
                    self_test.assertEqual(payload['brief']['request']['duration_seconds'], 30)
                    self_test.assertEqual(payload['main_strategy_id'], 'chosen')
                    response = {'plans': [{
                        'plan_id': 'p1', 'strategy_id': 'chosen', 'strategy_name': '搭配建议',
                        'creative_angle': '展示通勤搭配', 'structure': ['【商品介绍】介绍商品'],
                        'hook_direction': '场景导入', 'differentiation': '讲清具体用法'}]}
                else:
                    self_test.assertEqual(payload['plans'][0]['strategy_flow'][0]['function'], '商品介绍')
                    draft = {'plan_id': 'p1', 'content': '这件针织开衫可以搭配你已有的牛仔裤。'}
                    if 'drafts' in payload:
                        draft.update(passed=True, issues=[])
                    response = {'drafts': [draft]}
                return json.dumps(response, ensure_ascii=False)

        self_test = self
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / 'creative.db'
            AnalysisStore(db)
            store = CreativeStore(db)
            strategy_store = Mock()
            strategy_store.retrieval_snapshot.return_value = ([strategy('chosen')], [{
                'document_id': 'K1', 'analysis_id': 'A1', 'title': '开衫搭配',
                'result': {'fashion_domain': {'products': [
                    {'fashion_fields': {'服饰品类': {'外套': ['针织开衫']}}}]},
                    'content_sequence': [{'order': 1, 'function': '商品介绍',
                                          'original_text': '这件针织开衫适合叠穿。', 'technique': '直接展示商品'}]},
            }])
            llm = LLM()
            service = CreativeService(store, strategy_store, llm, PROMPTS, catalog=CATALOG)
            tall = code('selling_points', '显高')
            result = service.generate(brief(selling_point_ids=[tall], focus_tag_ids=[tall]), count=1)
            self.assertEqual(result[0]['strategy_id'], 'chosen')
            self.assertEqual(result[0]['plan']['reference_case_ids'], ['K1'])
            planning = llm.calls[1]
            self.assertEqual(planning['brief']['request']['focus_tag_ids'], [tall])
            self.assertEqual(planning['knowledge_cases'][0]['text_excerpt'], '这件针织开衫适合叠穿。')
    def test_category_conflict_stops_generation_before_retrieval(self):
        model = Mock(spec=['chat'])
        model.chat.return_value = json.dumps({
            **EMPTY, 'category': evidence('garment_category', '针织开衫', '针织开衫')})
        strategy_store = Mock()
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / 'creative.db'
            AnalysisStore(db)
            store = CreativeStore(db)
            service = CreativeService(store, strategy_store, model, PROMPTS, catalog=CATALOG)
            request = brief(category_id=code('garment_category', '牛仔裤'))
            with self.assertRaisesRegex(ValueError, '牛仔裤.*针织开衫.*冲突'):
                service.generate(request, count=1)
            strategy_store.retrieval_snapshot.assert_not_called()
            self.assertEqual(model.chat.call_count, 1)

    def test_facts_from_pairing_do_not_satisfy_main_product_conditions(self):
        cases = [
            ('针织开衫搭配高腰牛仔裤', '高腰'),
            ('针织开衫搭配高腰牛仔裤', '针织开衫搭配高腰牛仔裤'),
            ('针织开衫可与高腰牛仔裤搭配', '高腰'),
        ]
        for description, proof in cases:
            with self.subTest(description=description, proof=proof):
                request = brief(product_description=description,
                                category_id=code('garment_category', '针织开衫'))
                parsed = {**EMPTY, 'product_facts': [{
                    **evidence('fit_cut', '高腰', proof), 'subject': 'main_product'}]}
                normalized = normalize_request(request, CATALOG, parsed)
                self.assertEqual(normalized['product_facts'][0]['subject'], 'styling_item')
                candidate = strategy('needs-waist', required=[{'dimension': '版型剪裁', 'value': '高腰'}])
                result = retrieve_context(normalized, CATALOG, [candidate], [])
                self.assertEqual(result['retrieval_status'], 'needs_confirmation')
        request = brief(product_description='高腰牛仔裤，搭配针织开衫',
                        category_id=code('garment_category', '牛仔裤'))
        parsed = {**EMPTY, 'product_facts': [evidence('fit_cut', '高腰', '高腰')]}
        self.assertEqual(normalize_request(request, CATALOG, parsed)['product_facts'][0]['subject'],
                         'main_product')

    def test_planning_cannot_drop_or_reorder_the_main_strategy(self):
        model = Mock(spec=['chat'])
        compiled = strategy('chosen')['card']
        compiled['flow'].append({'order': 2, 'function': '效果证明', 'goal': '展示效果'})
        payload = {'strategies': [{**compiled, 'strategy_id': 'chosen', 'strategy_name': '选中策略'}]}
        step = {'plan_id': 'p1', 'strategy_id': 'chosen', 'strategy_name': '模型名称',
                'creative_angle': '搭配两件单品', 'structure': ['【商品介绍】介绍开衫', '【效果证明】比较两套搭配'],
                'hook_direction': '开衫搭配', 'differentiation': '强调色彩层次'}
        for invalid, message in [
            ({**step, 'strategy_id': None}, '首个创作方案必须使用'),
            ({**step, 'structure': list(reversed(step['structure']))}, '流程阶段及其顺序'),
            ({**step, 'structure': step['structure'][:1]}, '流程阶段及其顺序'),
        ]:
            model.chat.return_value = json.dumps({'plans': [invalid]})
            with self.assertRaisesRegex(CreativeValidationError, message):
                create_plans(model, '计划', payload, 1, main_strategy_id='chosen')
        model.chat.return_value = json.dumps({'plans': [step]})
        plan = create_plans(model, '计划', payload, 1, main_strategy_id='chosen')[0]
        self.assertEqual(plan['strategy_name'], '选中策略')
        self.assertEqual(plan['strategy_flow'], compiled['flow'])


if __name__ == '__main__':
    unittest.main()
