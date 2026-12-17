"""Acceptance fixtures for evidence-backed video strategy generation."""

from __future__ import annotations

import json
import tempfile
import unittest
import uuid
from pathlib import Path

from app.analysis.analysis_content import DEFAULT_FUNCTIONS
from app.analysis.analysis_fields import default_fields
from app.analysis.analysis_relations import AnalysisRelationStore, effective_relation_types
from app.analysis.analysis_service import AnalysisService
from app.analysis.analysis_store import AnalysisStore, stable_hash, utc_now
from app.shared.llm_settings import StructuredOutputUnsupported
from app.creation.creative_contract import load_catalog
from app.legacy.strategy_store import StrategyStore
from app.legacy.video_strategy_engine import VideoStrategyGenerator
from app.legacy.video_strategy_service import VideoStrategyService


def strategy_dictionary():
    """Build the production V1.1 dictionary without copying its taxonomies."""
    fields = default_fields()
    with tempfile.TemporaryDirectory() as folder:
        store = AnalysisStore(Path(folder) / 'dictionary.db')
        relation_store = AnalysisRelationStore(store)
        with store.connect() as db:
            relations = relation_store.items(db)
    return {
        'fields': fields,
        'content_functions': [
            {'category': category, 'name': name, 'criteria': criteria}
            for category, name, criteria in DEFAULT_FUNCTIONS
        ],
        'relation_types': effective_relation_types(relations, fields),
    }


DICTIONARY = strategy_dictionary()


def _dimension_id(identifier):
    for group in DICTIONARY['fields']:
        for dimension in group['dimensions']:
            if dimension['id'] == identifier:
                return dimension['name']
    raise AssertionError(f'missing dictionary dimension {identifier}')


def card(card_id, *, path='pain', has_focus=True, relations=None, shooting=None,
         audience=None):
    """Return one normalized knowledge card using the real field labels."""
    category = _dimension_id('garment_category')
    selling_points = _dimension_id('selling_points')
    fields = {
        category: {'裤装': ['牛仔裤']},
        selling_points: {'身形修饰': ['显高']},
    }
    if audience:
        fields[_dimension_id('target_audience')] = {'身高特征': [audience]}

    paths = {
        'pain': [
            ('痛点唤起', '小个子穿牛仔裤总显矮吗？', f'{card_id}：以身高困扰引发共鸣。'),
            ('设计解释', '高腰线把腰线往上提。', f'{card_id}：解释高腰设计如何优化比例。'),
            ('效果证明', '上身后腿看起来更长。', f'{card_id}：用上身效果佐证显高。'),
            ('总结推荐', '这条高腰牛仔裤值得试试。', f'{card_id}：总结显高效果并推荐。'),
        ],
        'result': [
            ('效果先行', '先看上身后的显高效果。', f'{card_id}：先展示穿着结果。'),
            ('对比证明', '换上后腰线明显提高。', f'{card_id}：用前后变化证明效果。'),
            ('总结推荐', '想显高可以试试这条。', f'{card_id}：根据对比结果直接推荐。'),
        ],
        'teaching': [
            ('搭配教学', '上衣塞进高腰牛仔裤。', f'{card_id}：示范上衣塞衣角的搭配方法。'),
            ('效果证明', '这样穿比例更利落。', f'{card_id}：展示搭配后的整体比例。'),
            ('总结推荐', '日常照着这样搭就可以。', f'{card_id}：总结可复用的搭配方法。'),
        ],
    }
    sequence = [
        {'order': index, 'function': function, 'original_text': text, 'technique': technique}
        for index, (function, text, technique) in enumerate(paths[path], 1)
    ]
    focus = [{'tag_id': load_catalog().lookup(selling_points, '显高')['id']}] if has_focus else []
    return {
        'card_id': card_id,
        'attributes': {'fashion': fields, 'shooting': shooting or {}},
        'relations': list(relations or []),
        'content_sequence': sequence,
        'focus_tags': focus,
    }


def _flow_for(cards, functions):
    """Create stages with only techniques observed at that function/order."""
    stages = []
    for order, function in enumerate(functions, 1):
        techniques = list(dict.fromkeys(
            part['technique']
            for source in cards
            for part in source['content_sequence']
            if (part['function'] == function or
                (order == 1 and function in {'痛点唤起', '悬念制造', '效果先行', '场景代入'}
                 and part['order'] == 1 and part['function'] in
                 {'痛点唤起', '悬念制造', '效果先行', '场景代入'}))
        ))
        stages.append({
            'order': order,
            'function': function,
            'goal': f'完成「{function}」阶段的创作任务。',
            'techniques': techniques,
            'visual_suggestions': [],
        })
    return stages


def strategy(name, cards, functions, *, focus_tags=None, required=None,
             preferred=None, source_ids=None, examples=None, key_relations=None,
             core_logic=None):
    source_ids = list(source_ids if source_ids is not None else
                      [item['card_id'] for item in cards])
    source_cards = {item['card_id']: item for item in cards}
    if examples is None:
        examples = [
            {'card_id': card_id,
             'sequence_order': source_cards[card_id]['content_sequence'][0]['order'],
             'text': source_cards[card_id]['content_sequence'][0]['original_text']}
            for card_id in source_ids
        ]
    return {
        'name': name,
        'categories': {'level1': '裤装', 'level2': ['牛仔裤']},
        'applicability': {
            'focus_tags': (focus_tags if focus_tags is not None else
                           [{'tag_id': load_catalog().lookup('核心卖点', '显高')['id']}]),
            'required': list(required or []),
            'preferred': list(preferred or []),
        },
        'core_logic': core_logic or '先明确显高需求，再解释设计如何形成视觉变化，并以实际穿着效果支撑判断。',
        'flow': _flow_for([source_cards[card_id] for card_id in source_ids], functions),
        'key_relations': list(key_relations or []),
        'evidence': {'source_card_ids': source_ids, 'examples': examples},
    }


class ScriptedLLM:
    """Deterministic fake matching the application's chat(messages, ...) API."""

    def __init__(self, respond):
        self.respond = respond
        self.calls = []

    def get(self, include_key=False):
        return {'base_url': 'https://example.test/v1', 'api_key': 'test-key',
                'model': 'fake-video', 'temperature': 0, 'max_tokens': 4096,
                'timeout_seconds': 30}

    def chat(self, messages, *, overrides=None, response_format=None):
        payload = json.loads(messages[1]['content'])
        call = {'payload': payload, 'overrides': overrides,
                'response_format': response_format, 'system': messages[0]['content']}
        self.calls.append(call)
        return json.dumps(self.respond(call), ensure_ascii=False)


def output(*cards):
    return {'strategies': list(cards)}


class VideoStrategyV1AcceptanceTests(unittest.TestCase):
    def generate(self, llm, cards, **options):
        return VideoStrategyGenerator(llm, **options).generate(cards, DICTIONARY)

    def test_same_category_and_method_can_merge_different_focus_combinations(self):
        catalog = load_catalog()
        tall = {'tag_id': catalog.lookup('核心卖点', '显高')['id']}
        petite = {'tag_id': catalog.lookup('目标人群', '小个子')['id']}
        first, second = card('same-flow-1'), card('same-flow-2', audience='小个子')
        second['focus_tags'] = [petite, tall]
        sources = [first, second]
        llm = ScriptedLLM(lambda _call: output(strategy('共同说服逻辑', sources,
                          ['痛点唤起', '设计解释', '效果证明'], focus_tags=[tall, petite])))
        result = self.generate(llm, sources)
        self.assertEqual(result['errors'], [])
        self.assertEqual(len(llm.calls), 1)
        self.assertEqual(len(result['strategies']), 1)
        self.assertEqual([ref['tag_id'] for ref in result['strategies'][0]['applicability']['focus_tags']],
                         [tall['tag_id'], petite['tag_id']])
        self.assertEqual(result['strategies'][0]['evidence']['support_count'], 2)

    def test_strategy_focus_requires_a_source_card_focus(self):
        source = [card('focus-1'), card('focus-2')]
        petite = {'tag_id': load_catalog().lookup('目标人群', '小个子')['id']}
        llm = ScriptedLLM(lambda _call: output(strategy('缺少支持', source, ['痛点唤起'],
                                                        focus_tags=[petite])))
        result = self.generate(llm, source, retries=0)
        self.assertEqual(result['strategies'], [])
        self.assertIn('applicability.focus_tags', result['errors'][0]['error'])

    def test_general_strategy_uses_the_categories_proven_by_its_sources(self):
        sources = self._general_sources(['牛仔裤', '西装裤'])
        functions = ['痛点唤起', '设计解释', '效果证明']

        def respond(call):
            payload = call['payload']
            batch = payload['knowledge_cards'] or sources
            leaves = [next(iter(source['attributes']['fashion']['服饰品类']['裤装'])) for source in batch]
            draft = self._general_draft(batch, functions, leaves)
            return output(draft)

        result = self.generate(ScriptedLLM(respond), sources, batch_size=1)
        self.assertEqual(result['errors'], [])
        self.assertEqual(len(result['strategies']), 1)
        general = result['strategies'][0]
        self.assertEqual(general['applicability']['focus_tags'], [])
        self.assertEqual(set(general['categories']['level2']), {'牛仔裤', '西装裤'})
        self.assertEqual(general['evidence']['support_count'], 2)

    def test_general_strategy_requires_full_coverage_for_parent_category(self):
        functions = ['痛点唤起', '设计解释', '效果证明']
        partial = self._general_sources(['牛仔裤', '西装裤'])
        draft = self._general_draft(partial, functions, [])
        rejected = self.generate(ScriptedLLM(lambda _call: output(draft)), partial, retries=0)
        self.assertEqual(rejected['strategies'], [])
        self.assertIn('每个二级品类', rejected['errors'][0]['error'])

        full_leaves = next(child['values'] for group in DICTIONARY['fields']
                           for dimension in group['dimensions'] if dimension['id'] == 'garment_category'
                           for child in dimension['subcategories'] if child['name'] == '裤装')
        complete = self._general_sources(full_leaves)
        draft = self._general_draft(complete, functions, [])
        published = self.generate(ScriptedLLM(lambda _call: output(draft)), complete)
        self.assertEqual(published['errors'], [])
        self.assertEqual(published['strategies'][0]['categories'], {'level1': '裤装', 'level2': []})
        self.assertEqual(published['strategies'][0]['evidence']['support_count'], len(full_leaves))

    def test_general_strategy_cannot_publish_without_a_shared_flow(self):
        sources = self._general_sources(['牛仔裤', '西装裤'], paths=['pain', 'result'])
        draft = self._general_draft(sources, ['痛点唤起', '设计解释', '效果证明'], ['牛仔裤', '西装裤'])
        rejected = self.generate(ScriptedLLM(lambda _call: output(draft)), sources, retries=0)
        self.assertEqual(rejected['strategies'], [])
        self.assertIn('每张来源卡的顺序证据', rejected['errors'][0]['error'])

    @staticmethod
    def _general_sources(leaves, paths=None):
        sources = []
        for index, leaf in enumerate(leaves):
            source = card(f'G{index}', path=paths[index] if paths else 'pain')
            focus_value = '显瘦' if index % 2 else '显高'
            source['attributes']['fashion']['服饰品类']['裤装'] = [leaf]
            source['attributes']['fashion']['核心卖点']['身形修饰'] = [focus_value]
            source['focus_tags'] = [{'tag_id': load_catalog().lookup('核心卖点', focus_value)['id']}]
            for part in source['content_sequence']:
                part['original_text'] = part['original_text'].replace('牛仔裤', leaf)
            sources.append(source)
        return sources

    @staticmethod
    def _general_draft(sources, functions, leaves):
        draft = strategy('围绕穿搭问题展示效果', sources, functions,
                         core_logic='从穿搭困扰切入，用适用的设计依据解释单品如何帮助解决问题，再展示结果。')
        draft['categories']['level2'] = leaves
        draft['applicability']['focus_tags'] = []
        return draft

    def test_a_same_method_different_opening_wording_becomes_one_strategy(self):
        sources = [card('A1'), card('A2')]

        def respond(_call):
            return output(strategy('痛点解释与效果证明', sources,
                                   ['痛点唤起', '设计解释', '效果证明'],
                                   source_ids=['A1', 'A2', 'A2']))

        llm = ScriptedLLM(respond)
        result = self.generate(llm, sources)
        self.assertEqual([], result['errors'])
        self.assertEqual(1, len(result['strategies']))
        generated = result['strategies'][0]
        self.assertEqual({'A1', 'A2'}, set(generated['evidence']['source_card_ids']))
        self.assertEqual(2, generated['evidence']['support_count'])
        self.assertEqual(sources[0]['content_sequence'][0]['technique'],
                         generated['flow'][0]['techniques'][0])
        self.assertEqual(sources[1]['content_sequence'][0]['technique'],
                         generated['flow'][0]['techniques'][1])
        self.assertEqual({'name', 'categories', 'applicability', 'core_logic', 'flow',
                          'key_relations', 'evidence'}, set(generated))

    def test_b_same_group_can_produce_distinct_persuasion_paths(self):
        sources = [card('B1'), card('B2'), card('B3', path='result'), card('B4', path='result'),
                   card('B5', path='teaching'), card('B6', path='teaching')]

        paths = {
            '痛点解决型': ['痛点唤起', '设计解释', '效果证明'],
            '效果先行型': ['效果先行', '对比证明', '总结推荐'],
            '搭配教学型': ['搭配教学', '效果证明', '总结推荐'],
        }
        drafts = [
            strategy('痛点解决型', sources[:2], paths['痛点解决型']),
            strategy('效果先行型', sources[2:4], paths['效果先行型'],
                     core_logic='先呈现显高结果，通过换装前后的腰线差异证明视觉改善。'),
            strategy('搭配教学型', sources[4:], paths['搭配教学型'],
                     core_logic='先给出可照做的搭配动作，再直接展示整体比例。'),
        ]

        result = self.generate(ScriptedLLM(lambda _call: output(*drafts)), sources)
        self.assertEqual([], result['errors'])
        self.assertEqual(paths, {item['name']: [stage['function'] for stage in item['flow']]
                                 for item in result['strategies']})
        self.assertEqual({'B1', 'B2'}, set(result['strategies'][0]['evidence']['source_card_ids']))
        self.assertEqual({'B3', 'B4'}, set(result['strategies'][1]['evidence']['source_card_ids']))
        self.assertEqual({'B5', 'B6'}, set(result['strategies'][2]['evidence']['source_card_ids']))

    def test_c_missing_relations_and_shooting_do_not_block_valid_cards(self):
        sources = [card('C1', relations=[], shooting={}),
                   card('C2', relations=[], shooting={}),
                   card('C3', has_focus=False)]

        def respond(_call):
            valid = sources[:2]
            return output(strategy('无关联依赖的显高方法', valid,
                                   ['痛点唤起', '设计解释', '效果证明']))

        result = self.generate(ScriptedLLM(respond), sources)
        self.assertEqual(1, len(result['strategies']))
        self.assertEqual({'C1', 'C2'}, set(result['strategies'][0]['evidence']['source_card_ids']))
        self.assertEqual([], result['skipped'])
        self.assertEqual([], result['errors'])
        self.assertTrue(all(not stage['visual_suggestions']
                            for stage in result['strategies'][0]['flow']))

    def test_d_cross_batch_duplicates_merge_evidence_and_keep_one_strategy(self):
        sources = [card(f'D{index}') for index in range(1, 5)]

        def respond(call):
            payload = call['payload']
            if 'candidates' in payload:
                ids = list(dict.fromkeys(
                    card_id for candidate in payload['candidates']
                    for card_id in candidate['evidence']['source_card_ids']))
                merged = strategy('跨批次合并的痛点解决型', sources,
                                  ['痛点唤起', '设计解释', '效果证明'], source_ids=ids)
                representative = payload['candidates'][0]
                merged['flow'] = representative['flow']
                merged['evidence']['examples'] = representative['evidence']['examples']
                return output(merged)
            batch = payload['knowledge_cards']
            return output(strategy('痛点解决候选', batch,
                                   ['痛点唤起', '设计解释', '效果证明']))

        llm = ScriptedLLM(respond)
        result = self.generate(llm, sources, batch_size=2)
        self.assertEqual([], result['errors'])
        self.assertEqual(['induction', 'induction', 'merge'],
                         ['merge' if 'candidates' in call['payload'] else 'induction'
                          for call in llm.calls])
        self.assertEqual(1, len(result['strategies']))
        merged = result['strategies'][0]
        self.assertEqual({'D1', 'D2', 'D3', 'D4'}, set(merged['evidence']['source_card_ids']))
        self.assertEqual(4, merged['evidence']['support_count'])
        self.assertEqual(4, len(merged['evidence']['examples']))
        self.assertEqual(4, len(merged['flow'][0]['techniques']))

    def test_e_invalid_condition_source_and_relation_are_repaired(self):
        sources = [card('E1'), card('E2')]
        valid = strategy('可修复的显高策略', sources,
                         ['痛点唤起', '设计解释', '效果证明'])
        invalid_condition = strategy('未经支持的显高策略', sources,
                                     ['痛点唤起', '设计解释', '效果证明'],
                                     required=[{'dimension': '核心卖点', 'value': '跨品类适用'}])
        invalid_relation = strategy('未经支持的显高策略', sources,
                                    ['痛点唤起', '设计解释', '效果证明'])
        invalid_relation['key_relations'] = [{
            'relation_type': 'A01', 'source': '高腰', 'target': '凭空生成的效果',
            'source_card_ids': ['E1'],
        }]
        invalid_source = strategy('来源不真实的策略', sources,
                                  ['痛点唤起', '设计解释', '效果证明'])
        invalid_source['evidence']['source_card_ids'] = ['MISSING-CARD']

        attempts = [invalid_condition, invalid_relation, invalid_source, valid]
        llm = ScriptedLLM(lambda _call: output(attempts[min(len(llm.calls) - 1, 3)]))

        result = self.generate(llm, sources, retries=3)
        self.assertEqual([], result['errors'])
        self.assertEqual(4, len(llm.calls))
        self.assertTrue(all('validation_error' in call['payload'] and
                            'previous_output' in call['payload'] for call in llm.calls[1:]))
        self.assertEqual(2, result['strategies'][0]['evidence']['support_count'])

    def test_e_persistent_malformed_source_is_reported_and_not_returned(self):
        sources = [card('E3'), card('E4')]
        invalid = strategy('来源不真实的策略', sources,
                           ['痛点唤起', '设计解释', '效果证明'],
                           examples=[{'card_id': 'E3', 'sequence_order': 1,
                                      'text': '这段话不在对应知识卡中'}])
        llm = ScriptedLLM(lambda _call: output(invalid))
        result = self.generate(llm, sources, retries=1)
        self.assertEqual([], result['strategies'])
        self.assertEqual(1, len(result['errors']))
        self.assertEqual({'group', 'phase', 'batch', 'error'}, set(result['errors'][0]))
        self.assertEqual('induction', result['errors'][0]['phase'])
        self.assertEqual(2, len(llm.calls))

    def test_f_singleton_and_no_shared_method_may_return_no_strategy(self):
        singleton_llm = ScriptedLLM(lambda _call: self.fail('singleton must not call the model'))
        singleton = self.generate(singleton_llm, [card('F1')])
        self.assertEqual([], singleton['strategies'])
        self.assertEqual([], singleton_llm.calls)

        different = [card('F2'), card('F3', path='result')]
        empty_llm = ScriptedLLM(lambda _call: output())
        no_common = self.generate(empty_llm, different)
        self.assertEqual([], no_common['strategies'])
        self.assertEqual([], no_common['errors'])

    def test_visual_suggestion_requires_relation_in_the_same_stage(self):
        camera = _dimension_id('camera_design')
        selling_points = _dimension_id('selling_points')
        source = card('V1', shooting={camera: {'景别': ['全身镜头']}})
        source['relations'] = [{
            'type_code': 'B01',
            'source': {'dimension': selling_points, 'subcategory': '身形修饰', 'value': '显高'},
            'target': {'dimension': camera, 'subcategory': '景别', 'value': '全身镜头'},
            'product_index': 0,
            'evidence': source['content_sequence'][2]['original_text'],
        }]
        sources = [source, card('V2')]
        supported = strategy('效果有镜头证据的痛点法', sources,
                             ['痛点唤起', '设计解释', '效果证明'], key_relations=[{
                                 'relation_type': 'B01', 'source': '显高', 'target': '全身镜头',
                                 'source_card_ids': ['V1'],
                             }])
        suggestion = {'dimension': camera, 'value': '全身镜头'}
        supported['flow'][2]['visual_suggestions'] = [suggestion]
        result = self.generate(ScriptedLLM(lambda _call: output(supported)), sources)
        self.assertEqual([suggestion], result['strategies'][0]['flow'][2]['visual_suggestions'])
        supported['flow'][0]['visual_suggestions'] = [suggestion]
        rejected = self.generate(ScriptedLLM(lambda _call: output(supported)), sources, retries=0)
        self.assertEqual([], rejected['strategies'])
        self.assertIn('画面建议', rejected['errors'][0]['error'])

    def test_explicit_format_rejection_falls_back_to_next_format(self):
        sources = [card('JSON1'), card('JSON2')]
        candidate = strategy('显高痛点法', sources, ['痛点唤起', '设计解释', '效果证明'])

        def respond(call):
            if call['response_format']:
                raise StructuredOutputUnsupported('unsupported format')
            return output(candidate)

        llm = ScriptedLLM(respond)
        result = self.generate(llm, sources, model='fixture-override', retries=0)
        self.assertEqual([], result['errors'])
        self.assertEqual(1, len(result['strategies']))
        self.assertEqual(['json_schema', 'json_object', None],
                         [(call['response_format'] or {}).get('type') for call in llm.calls])
        self.assertTrue(all(call['overrides'] == {'model': 'fixture-override'} for call in llm.calls))

    def test_integration_persists_traceable_card_and_reuses_completed_task(self):
        with tempfile.TemporaryDirectory() as folder:
            database = Path(folder) / 'video-strategies.db'
            analysis_store = AnalysisStore(database)
            analysis_llm = ScriptedLLM(lambda _call: output())
            AnalysisService(analysis_store, analysis_llm)
            strategy_store = StrategyStore(database)

            source_cards = [card('DOC-I1'), card('DOC-I2')]
            now = utc_now()
            prompt_hash = analysis_store.current_task_prompt()['prompt_hash']
            analysis_ids = {}
            with analysis_store.connect() as db:
                for source in source_cards:
                    card_id = source['card_id']
                    original = ''.join(part['original_text']
                                       for part in source['content_sequence'])
                    content_hash = stable_hash(original)
                    task_id, analysis_id = uuid.uuid4().hex, uuid.uuid4().hex
                    analysis_ids[card_id] = analysis_id
                    raw_result = {
                        'managed_fields': {'shooting': source['attributes']['shooting']},
                        'fashion_domain': {'products': [{
                            'fashion_fields': source['attributes']['fashion'],
                        }]},
                        'knowledge_relations': source['relations'],
                        'content_sequence': source['content_sequence'],
                        'focus_tags': source['focus_tags'],
                    }
                    db.execute('''INSERT INTO analysis_documents
                        (document_id,source_type,source_ref,title,content,content_hash,
                         metadata_json,created_at,updated_at)
                        VALUES (?,?,?,?,?,?,'{}',?,?)''',
                        (card_id, 'test_json', card_id, card_id, original,
                         content_hash, now, now))
                    db.execute('''INSERT INTO analysis_tasks
                        (task_id,document_id,content_hash,prompt_hash,config_hash,config_json,
                         status,stage,created_at)
                        VALUES (?,?,?,?,'test-config','{}','done','done',?)''',
                        (task_id, card_id, content_hash, prompt_hash, now))
                    db.execute('''INSERT INTO document_analyses
                        (analysis_id,task_id,document_id,content_hash,prompt_hash,prompt_version,
                         config_hash,model,parameters_json,raw_response,result_json,
                         validation_json,latency_ms,created_at)
                        VALUES (?,?,?,?,?,'2.5','test-config','fixture','{}','{}',?,'{}',1,?)''',
                        (analysis_id, task_id, card_id, content_hash, prompt_hash,
                         json.dumps(raw_result, ensure_ascii=False), now))

            def respond(call):
                normalized_cards = call['payload']['knowledge_cards']
                return output(strategy('集成生成的痛点解决型', normalized_cards,
                                       ['痛点唤起', '设计解释', '效果证明']))

            model = ScriptedLLM(respond)
            service = VideoStrategyService(analysis_store, strategy_store, model)
            queued = service.queue_generate(['DOC-I1', 'DOC-I2'], submit=False)
            self.assertTrue(queued['queued'])
            completed = service.run_task(queued['task_id'])
            self.assertEqual('done', completed['status'])
            result = json.loads(strategy_store.task(queued['task_id'])['result_json'])
            self.assertEqual(1, result['strategy_count'])
            strategy_id = result['strategy_ids'][0]
            saved = strategy_store.video_strategy(strategy_id)
            self.assertEqual({'name', 'categories', 'applicability', 'core_logic', 'flow',
                              'key_relations', 'evidence'}, set(saved))
            self.assertEqual({'DOC-I1', 'DOC-I2'},
                             set(saved['evidence']['source_card_ids']))
            self.assertEqual(2, saved['evidence']['support_count'])

            with strategy_store.connect() as db:
                linked = db.execute('''SELECT document_id,analysis_id FROM strategy_sources
                    WHERE strategy_id=?''', (strategy_id,)).fetchall()
            self.assertEqual({(card_id, analysis_id)
                              for card_id, analysis_id in analysis_ids.items()},
                             {(row['document_id'], row['analysis_id']) for row in linked})
            cached = service.queue_generate(['DOC-I1', 'DOC-I2'], submit=False)
            self.assertFalse(cached['queued'])
            self.assertEqual('existing', cached['reason'])
            self.assertEqual(queued['task_id'], cached['task']['task_id'])
            self.assertIsNone(strategy_store.card(strategy_id))

            def invalid_response(call):
                invalid = respond(call)
                invalid['strategies'][0]['evidence']['source_card_ids'] = ['不存在']
                return invalid

            model.respond = invalid_response
            invalid_task = service.queue_generate(['DOC-I1', 'DOC-I2'], submit=False,
                                                  retries=0, force=True)
            rejected = service.run_task(invalid_task['task_id'])
            self.assertEqual('failed', rejected['status'])
            self.assertEqual([], rejected['result']['strategy_ids'])
            with strategy_store.connect() as db:
                self.assertEqual(1, db.execute('SELECT COUNT(*) FROM strategy_cards').fetchone()[0])

            strategy_store.unlink_document('DOC-I1', keep_document=True)
            self.assertIsNone(strategy_store.video_strategy(strategy_id))


if __name__ == '__main__':
    unittest.main()
