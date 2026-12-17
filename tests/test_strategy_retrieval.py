"""V1 retrieval rules using the official catalog and existing card shapes."""

import unittest

from app.legacy.creative_retrieval import normalize_request
from app.creation.creative_contract import validate_request
from app.legacy.strategy_retrieval import RetrievalLimits, retrieve_context
from tests.test_creative_contract import CATALOG, EMPTY, code, evidence


def ref(dimension, value):
    return {'dimension': dimension, 'value': value}


TALL = ref('核心卖点', '显高')
PETITE = ref('目标人群', '小个子')
HIGH_WAIST = ref('版型剪裁', '高腰')
COMMUTE = ref('穿着场景', '上班通勤')
STYLING = ref('搭配经验', '上短下长')
JEANS = code('garment_category', '牛仔裤')


def focus_ref(reference):
    return {**reference, 'tag_id': CATALOG.lookup(reference['dimension'], reference['value'])['id']}


def normalized(**overrides):
    parsed = overrides.pop('parsed', EMPTY)
    fields = {'product_description': '牛仔裤', 'duration_seconds': 30, 'category_id': JEANS, **overrides}
    return normalize_request(validate_request(fields, CATALOG), CATALOG, parsed)


def strategy(id, *, focus=(), preferred=(), required=(), leaves=('牛仔裤',), group='裤装',
             opening='商品介绍', sources=(), examples=(), links=()):
    return {'strategy_id': id, 'card': {
        'name': id,
        'categories': {'level1': group, 'level2': list(leaves)},
        'applicability': {'focus_tags': list(focus), 'required': list(required), 'preferred': list(preferred)},
        'core_logic': '用实际穿搭展示比例变化',
        'flow': [{'order': 1, 'function': opening}, {'order': 2, 'function': '效果证明'}],
        'key_relations': list(links),
        'evidence': {'source_card_ids': list(sources), 'support_count': len(sources), 'examples': list(examples)},
    }}


def knowledge(id, *, category='牛仔裤', group='裤装', first='商品介绍', text=None, waist=None,
              related=(), extra_parts=(), companion=None):
    fields = {'服饰品类': {group: [category]}, '核心卖点': {'身形修饰': ['显高']}}
    if waist:
        fields['版型剪裁'] = {'腰位': [waist]}
    products = [{'fashion_fields': fields}]
    if companion:
        products.append({'fashion_fields': {'服饰品类': {'裤装': [companion]}}})
    return {'document_id': id, 'title': id, 'analysis_id': f'analysis-{id}', 'result': {
        'fashion_domain': {'products': products},
        'focus_tags': [focus_ref(TALL)],
        'managed_fields': {'shooting': {}},
        'knowledge_relations': list(related),
        'content_sequence': [
            {'order': 1, 'function': first, 'original_text': text or f'{id} 展示牛仔裤。',
             'technique': '直入主题'},
            *extra_parts,
        ],
    }}


def retrieve(request, cards, rows=(), **options):
    return retrieve_context(request, CATALOG, cards, rows, **options)


class StrategyRetrievalTests(unittest.TestCase):
    def test_multiple_focus_tags_rank_exact_matches_in_user_order(self):
        tall, petite = focus_ref(TALL), focus_ref(PETITE)
        request = normalized(selling_point_ids=[tall['tag_id']], audience_ids=[petite['tag_id']],
                             focus_tag_ids=[tall['tag_id'], petite['tag_id']])
        cards = [strategy('general'), strategy('tall', focus=[tall]), strategy('petite', focus=[petite]),
                 strategy('both', focus=[petite, tall]),
                 strategy('wrong-dimension', focus=[{**tall, 'dimension': '目标人群'}])]
        result = retrieve(request, cards)
        self.assertEqual([item['strategy_id'] for item in result['candidates']][:3], ['both', 'tall', 'petite'])
        self.assertEqual(result['retrieval_trace']['matched_focus'][0]['focus_hits'],
                         [tall['tag_id'], petite['tag_id']])
        self.assertFalse(result['candidates'][-1]['focus_hits'])

    def test_category_only_allows_strategy_without_adding_selling_point(self):
        request = normalized()
        cards = [strategy('specific', focus=[focus_ref(TALL)], required=[HIGH_WAIST]), strategy('general')]
        result = retrieve(request, cards)
        self.assertEqual(result['selected_strategy']['strategy_id'], 'general')
        self.assertEqual(request['request']['focus_tag_ids'], [])
        self.assertFalse(result['candidates'][0]['explicit_preference_hits'])

    def test_forbidden_opening_and_video_form_exclude_strategies_and_examples(self):
        request = normalized(extra_requirements='不要痛点开场。避免真人口播形式。')
        cards = [strategy('pain', opening='痛点唤起'), strategy('spoken', required=[ref('视频形式', '真人口播')]),
                 strategy('allowed')]
        result = retrieve(request, cards, [knowledge('forbidden', first='痛点唤起'), knowledge('allowed')])
        self.assertEqual(result['selected_strategy']['strategy_id'], 'allowed')
        self.assertEqual([item['strategy_id'] for item in result['retrieval_trace']['excluded_strategies']],
                         ['pain', 'spoken'])
        self.assertEqual([card['case_id'] for card in result['retrieved_knowledge_cards']], ['allowed'])

    def test_required_and_unknown_block_auto_execution(self):
        cards = [strategy('high', required=[HIGH_WAIST, PETITE])]
        result = retrieve(normalized(audience_ids=[code('target_audience', '小个子')]), cards, [knowledge('K1')])
        self.assertIsNone(result['selected_strategy'])
        self.assertEqual(result['retrieval_status'], 'needs_confirmation')
        self.assertTrue(result['retrieved_knowledge_cards'])
        trace = result['retrieval_trace']
        self.assertEqual(trace['unknown_conditions'][0]['tag_id'], code('fit_cut', '高腰'))
        self.assertEqual(trace['satisfied_conditions'][0]['tag_id'], code('target_audience', '小个子'))
        for waist, status in [('高腰', 'strategy_selected'), ('低腰', 'insufficient_knowledge')]:
            with self.subTest(waist=waist):
                result = retrieve(normalized(
                    product_description=f'{waist}牛仔裤', audience_ids=[code('target_audience', '小个子')],
                    parsed={**EMPTY, 'product_facts': [evidence('fit_cut', waist, waist)]}), cards)
                self.assertEqual(result['retrieval_status'], status)
        self.assertEqual(result['retrieval_trace']['excluded_strategies'][0]['conditions'][0]['state'], 'contradicted')

    def test_executable_general_category_precedes_unconfirmed_exact(self):
        cards = [strategy('other_leaf', leaves=('西装裤',)), strategy('unknown_exact', required=[HIGH_WAIST]),
                 strategy('general', leaves=()), strategy('wrong_group', group='外套', leaves=())]
        self.assertEqual(retrieve(normalized(), cards)['selected_strategy']['strategy_id'], 'general')
        cards.insert(0, strategy('exact_multi', leaves=('西装裤', '牛仔裤')))
        result = retrieve(normalized(), cards)
        self.assertEqual(result['selected_strategy']['strategy_id'], 'exact_multi')
        self.assertEqual(result['candidates'][1]['category_match'], 'level1_general')

    def test_knowledge_fallback_filters_companion_category_and_empty_data(self):
        rows = [knowledge('jeans'), knowledge('companion', category='针织开衫', group='外套', companion='牛仔裤')]
        result = retrieve(normalized(), [], rows)
        self.assertIsNone(result['selected_strategy'])
        self.assertEqual(result['retrieval_status'], 'knowledge_fallback')
        self.assertEqual([case['case_id'] for case in result['retrieved_knowledge_cards']], ['jeans'])
        self.assertEqual(retrieve(normalized(), [], rows[1:])['retrieval_status'], 'insufficient_knowledge')

    def test_sources_limit_duplicate_supplement_and_verbatim_evidence(self):
        quote = '高腰设计把视觉腰线往上移。'
        example = {'card_id': 'A', 'sequence_order': 2, 'text': quote}
        proof = {'order': 2, 'function': '效果证明', 'original_text': quote, 'technique': '解释腰位与比例'}
        relation = {'type_code': 'A01', 'product_index': 0, 'evidence': quote,
                    'source': {'dimension': '版型剪裁', 'subcategory': '腰位', 'value': '高腰'},
                    'target': {'dimension': '核心卖点', 'subcategory': '身形修饰', 'value': '显高'}}
        sources = [knowledge('A', text='共同开头。', extra_parts=[proof], related=[relation]),
                   knowledge('B', text='共同开头。'), knowledge('C', text='另一条来源的独立片段。')]
        supplement = knowledge('Z', text='这款选用了高腰设计。', waist='高腰')
        request = normalized(product_description='高腰牛仔裤',
                             parsed={**EMPTY, 'product_facts': [evidence('fit_cut', '高腰', '高腰')]})
        result = retrieve(request, [strategy('primary', sources=['A', 'B', 'C', 'missing'],
                                           examples=[example])], [*sources, supplement],
                          limits=RetrievalLimits(knowledge_cards=2))
        cards = result['retrieved_knowledge_cards']
        self.assertEqual([card['case_id'] for card in cards], ['A', 'Z'])
        self.assertEqual(result['retrieval_trace']['knowledge']['uncovered_feature_ids'], [])
        self.assertEqual(result['candidates'][0]['evidence_coverage'], 1)
        self.assertEqual(cards[0]['analysis_id'], 'analysis-A')
        self.assertEqual(cards[0]['content_sequence'][1], {**proof, 'source_card_id': 'A'})
        self.assertEqual(cards[0]['knowledge_relations'][0]['evidence'], quote)
        self.assertEqual(cards[0]['knowledge_relations'][0]['source_tag_id'], code('fit_cut', '高腰'))

    def test_invalid_ids_and_missing_fields(self):
        with self.assertRaises(ValueError):
            normalized(audience_ids=[code('selling_points', '显高')])
        request = normalized(category_id=None)
        self.assertEqual(retrieve(request, [strategy('unreachable')])['retrieval_status'], 'insufficient_knowledge')
        card = strategy('incomplete')
        card['card']['categories'].pop('level2')
        self.assertIsNone(retrieve(normalized(), [card])['selected_strategy'])
        card = strategy('unknown-requirement', required=[{'tag_id': 'invalid'}])
        self.assertEqual(retrieve(normalized(), [card])['retrieval_status'], 'needs_confirmation')

    def test_limits_stable_id_and_explicit_different_versions(self):
        cards = [strategy(f'S{n:02}') for n in range(14, 0, -1)]
        cards[0]['card']['flow'][0]['function'] = '效果先行'
        request = normalized()
        result = retrieve(request, cards)
        self.assertEqual(len(result['candidates']), 10)
        self.assertEqual(result['selected_strategy']['strategy_id'], 'S01')
        self.assertEqual(len(result['alternative_strategies']), 2)
        result = retrieve(request, cards, limits=RetrievalLimits(candidates=14), multiple_versions=True)
        self.assertEqual([item['strategy_id'] for item in result['alternative_strategies']], ['S14'])
        self.assertEqual(retrieve(normalized(duration_seconds=60), list(reversed(cards)))['candidates'],
                         retrieve(request, cards)['candidates'])

    def test_user_fact_overrides_a_conflicting_inference(self):
        low = code('fit_cut', '低腰')
        request = normalized(product_description='高腰牛仔裤', product_fact_ids=[low], parsed={
            **EMPTY, 'product_facts': [evidence('fit_cut', '高腰', '高腰')]})
        result = retrieve(request, [strategy('high', required=[HIGH_WAIST])])
        trace = result['retrieval_trace']
        self.assertEqual(trace['excluded_strategies'][0]['conditions'][0]['state'], 'contradicted')
        self.assertEqual(trace['inference_conflicts'][0]['reason'], 'user_fact_over_extracted')
        self.assertEqual(trace['inference_conflicts'][0]['selected_tag_ids'], [low])

    def test_only_validated_user_facts_count_as_confirmed(self):
        high = code('fit_cut', '高腰')
        cards = [strategy('high', required=[HIGH_WAIST])]
        true_request = normalized(product_fact_ids=[high])
        true_request['product_facts'] = []
        result = retrieve(true_request, cards)
        self.assertEqual(result['retrieval_trace']['satisfied_conditions'][0]['source'], 'user')
        fabricated = normalized(product_description='不是高腰的牛仔裤')
        fabricated['product_facts'] = [{'tag_id': high, 'subject': 'main_product',
                                        'source': 'user', 'evidence_text': '高腰'}]
        self.assertEqual(retrieve(fabricated, cards)['retrieval_status'], 'needs_confirmation')
        supplemented = normalized(product_facts_text='面料薄，采用高腰。', parsed={
            **EMPTY, 'product_facts': [evidence('fit_cut', '高腰', '采用高腰')]})
        trace = retrieve(supplemented, cards)['retrieval_trace']
        self.assertEqual(trace['satisfied_conditions'][0]['source'], 'extracted')
        negative = normalized(product_description='不是高腰的裤子', parsed={
            **EMPTY, 'product_facts': [evidence('fit_cut', '高腰', '高腰')]})
        self.assertEqual(retrieve(negative, cards)['retrieval_status'], 'needs_confirmation')

    def test_grounded_ai_selling_helps_rank_without_becoming_a_fact_or_focus(self):
        tall = focus_ref(TALL)
        slim = ref('核心卖点', '显瘦')
        parsed = {**EMPTY, 'selling_points': [evidence('selling_points', '显高', '显高'),
                                            evidence('selling_points', '显瘦', '显高')]}
        request = normalized(product_description='这条牛仔裤显高。', parsed=parsed)
        cards = [strategy('A-generic'), strategy('Z-tall', focus=[tall]), strategy('A-slim', preferred=[slim])]
        result = retrieve(request, cards)
        self.assertEqual(result['selected_strategy']['strategy_id'], 'Z-tall')
        self.assertEqual(result['retrieval_trace']['deciding_layer'], 'grounded_extraction')
        self.assertEqual(result['candidates'][0]['grounded_preference_hits'], [tall['tag_id']])
        self.assertEqual(request['request']['focus_tag_ids'], [])
        self.assertEqual(request['request']['selling_point_ids'], [])
        self.assertEqual(request['product_facts'], [])
        unknown = retrieve(request, [strategy('needs-high-waist', required=[HIGH_WAIST]),
                                     strategy('needs-selling-goal', required=[TALL])])
        self.assertEqual(len(unknown['retrieval_trace']['unknown_conditions']), 2)
        self.assertEqual(retrieve(normalized(product_description='牛仔裤搭配显高的上衣', parsed=parsed), cards)
                         ['selected_strategy']['strategy_id'], 'A-generic')

    def test_user_selling_point_beats_inference_and_conflicts_are_traced(self):
        tall = code('selling_points', '显高')
        slim = code('selling_points', '显瘦')
        request = normalized(product_description='这条牛仔裤不显高，但穿着显瘦。', selling_point_ids=[tall],
                             parsed={**EMPTY, 'selling_points': [evidence('selling_points', '显瘦', '显瘦'),
                                                                evidence('selling_points', '显高', '显高')]})
        cards = [strategy('slim', preferred=[ref('核心卖点', '显瘦')]), strategy('tall', preferred=[TALL])]
        result = retrieve(request, cards)
        self.assertEqual(result['selected_strategy']['strategy_id'], 'tall')
        self.assertEqual(result['candidates'][0]['explicit_preference_hits'], [tall])
        self.assertEqual(result['candidates'][1]['grounded_preference_hits'], [slim])
        self.assertEqual(result['retrieval_trace']['inference_conflicts'][0]['selected_tag_ids'], [tall])

    def test_first_focus_precedes_multiple_later_hits(self):
        tall, petite, commute, styling = (focus_ref(tag) for tag in (TALL, PETITE, COMMUTE, STYLING))
        ordered = [tag['tag_id'] for tag in (tall, petite, commute)]
        fields = dict(selling_point_ids=ordered[:1], audience_ids=ordered[1:2], wearing_scene_ids=ordered[2:])
        cards = [strategy('A-later', focus=[petite, commute]), strategy('B-first', focus=[tall]),
                 strategy('C-styling', focus=[styling])]
        result = retrieve(normalized(**fields, focus_tag_ids=ordered), cards)
        self.assertEqual(result['selected_strategy']['strategy_id'], 'B-first')
        self.assertEqual(result['retrieval_trace']['deciding_layer'], 'ordered_focus')
        result = retrieve(normalized(**fields, focus_tag_ids=ordered[1:]+ordered[:1]), cards)
        self.assertEqual(result['selected_strategy']['strategy_id'], 'A-later')
        result = retrieve(normalized(product_fact_ids=[styling['tag_id']], focus_tag_ids=[styling['tag_id']]), cards)
        self.assertEqual(result['selected_strategy']['strategy_id'], 'C-styling')

    def test_free_requirements_rank_block_and_do_not_assert_attributes(self):
        request = normalized(extra_requirements='重点讲通勤穿搭。主要介绍上短下长的搭配方法。'
                             '不要痛点开场、真人口播。结尾说一句谢谢。可搭配高腰裤。')
        cards = [strategy('z-commute', required=[COMMUTE], focus=[focus_ref(STYLING)]), strategy('a-general'),
                 strategy('b-pain', opening='痛点唤起'), strategy('c-spoken', required=[ref('视频形式', '真人口播')]),
                 strategy('d-waist', required=[HIGH_WAIST])]
        result = retrieve(request, cards)
        trace = result['retrieval_trace']
        self.assertEqual(result['selected_strategy']['strategy_id'], 'z-commute')
        self.assertEqual(trace['selected_ranking']['extra_requirement_hits'], sorted([
            code('wearing_scene', '上班通勤'), code('styling_experience', '上短下长')]))
        self.assertEqual({item['strategy_id'] for item in trace['excluded_strategies']}, {'b-pain', 'c-spoken'})
        self.assertEqual(trace['unknown_conditions'][0]['tag_id'], code('fit_cut', '高腰'))
        self.assertEqual(request['request']['focus_tag_ids'], [])
        self.assertIn('结尾说一句谢谢', request['unmapped_requirements'])
        self.assertIn('可搭配高腰裤', request['request']['extra_requirements'])

    def test_conflicting_selected_requirements_are_not_overwritten(self):
        selected = code('video_format', '真人口播')
        other = code('video_format', '纯画面展示')
        result = retrieve(normalized(video_form_id=selected, extra_requirements='请用纯画面展示。'), [strategy('any')])
        self.assertIsNone(result['selected_strategy'])
        self.assertEqual(result['retrieval_trace']['conflicting_input_tag_ids'], sorted([selected, other]))
        result = retrieve(normalized(video_form_id=selected, extra_requirements='希望真人口播或纯画面展示。'),
                          [strategy('any')])
        self.assertEqual(result['retrieval_status'], 'strategy_selected')

    def test_requested_selling_point_satisfies_goal_but_soft_facts_stay_unknown(self):
        fact = {**evidence('fit_cut', '高腰', '高腰'), 'confidence': 'low'}
        request = normalized(product_description='可能是高腰牛仔裤',
                             selling_point_ids=[code('selling_points', '显高')],
                             parsed={**EMPTY, 'product_facts': [fact]})
        result = retrieve(request, [strategy('particular', required=[HIGH_WAIST, TALL])])
        self.assertEqual(result['retrieval_status'], 'needs_confirmation')
        trace = result['retrieval_trace']
        self.assertEqual([item['tag_id'] for item in trace['unknown_conditions']], [code('fit_cut', '高腰')])
        self.assertEqual(trace['satisfied_conditions'][0]['reason'], 'explicit_selling_point_goal')
        self.assertEqual(trace['satisfied_conditions'][0]['tag_id'], code('selling_points', '显高'))
        self.assertEqual(retrieve(request, [strategy('goal', required=[TALL])])['retrieval_status'],
                         'strategy_selected')
        self.assertEqual(retrieve(normalized(), [strategy('goal', required=[TALL])])['retrieval_status'],
                         'needs_confirmation')

    def test_single_focus_and_conflicting_required_condition(self):
        tall = focus_ref(TALL)
        request = normalized(selling_point_ids=[tall['tag_id']], focus_tag_ids=[tall['tag_id']])
        candidates = [strategy('general', sources=['A', 'B', 'C']), strategy('matched', focus=[tall])]
        self.assertEqual(retrieve(request, candidates)['selected_strategy']['strategy_id'], 'matched')
        request = normalized(product_description='低腰牛仔裤', selling_point_ids=[tall['tag_id']],
                             focus_tag_ids=[tall['tag_id']], parsed={
                                 **EMPTY, 'product_facts': [evidence('fit_cut', '低腰', '低腰')]})
        result = retrieve(request, [strategy('general'), strategy('blocked', focus=[tall], required=[HIGH_WAIST])])
        self.assertEqual(result['selected_strategy']['strategy_id'], 'general')
        self.assertEqual(result['retrieval_trace']['excluded_strategies'][0]['strategy_id'], 'blocked')

    def test_conflicting_form_selections_require_confirmation(self):
        hook = code('opening_hook', '痛点切入')
        request = normalized(opening_hook_id=hook, extra_requirements='不要痛点开场')
        result = retrieve(request, [strategy('generic')], [knowledge('K1')])
        self.assertIsNone(result['selected_strategy'])
        self.assertEqual(result['retrieval_status'], 'needs_confirmation')
        self.assertEqual(result['retrieval_trace']['conflicting_input_tag_ids'], [hook])


if __name__ == '__main__':
    unittest.main()
