import json
import tempfile
import unittest
from pathlib import Path

from app.analysis.analysis_fields import AnalysisFieldsConflict, default_fields, validate_managed_fields
from app.analysis.analysis_service import AnalysisService
from app.creation.creative_contract import load_catalog
from app.analysis.analysis_store import AnalysisStore, stable_hash, utc_now
from app.legacy.strategy_engine import analysis_payload
from app.legacy.video_strategy_evidence import StrategyDictionary
from app.legacy.video_strategy_service import knowledge_card_from_analysis

SAMPLE_TEXT = '试试这条高腰阔腿牛仔裤。\n高腰设计显高又显腿长。'


class FakeModel:
    def __init__(self):
        self.result = {}
        self.system_prompt = ''

    def get(self, include_key=False):
        return {'api_key': 'test', 'base_url': 'http://localhost', 'model': 'test',
                'temperature': 0, 'max_tokens': 4096, 'timeout_seconds': 30}

    def validate(self, overrides, require_key=False):
        return {**self.get(), **overrides}

    def chat(self, messages, overrides=None, *, stream=False):
        self.system_prompt = messages[0]['content']
        return json.dumps(self.result, ensure_ascii=False)


def extraction(fashion, shooting=None, roles=None, *, content=SAMPLE_TEXT):
    return {
        'sample': {'sample_id': 'sample', 'schema_version': '2.5', 'source_platform': None},
        'managed_fields': {'shooting': shooting or {}},
        'fashion_domain': {
            'products': [{'product_name': '高腰阔腿牛仔裤', 'fashion_fields': fashion, 'color_roles': roles or {}}],
            'pain_points': [], 'outfit_combinations': [], 'feature_value_links': [],
            'consumer_needs': {'functional': [], 'emotional': []},
        },
        'copywriting': {
            'primary_strategy': None, 'secondary_strategies': [], 'creative_angle': None,
            'core_message': None, 'hook': {'text': None}, 'persuasion_methods': [],
            'ending': {'cta_type': '无', 'cta_text': None}, 'reusable_technique': None,
            'applicable_conditions': [],
        },
        'extraction_meta': {'evidence_records': []},
        'knowledge_relations': [],
        'content_sequence': [
            {'order': 1, 'function': '商品介绍', 'original_text': content,
             'technique': '介绍主推单品，用具体设计与穿着效果建立购买理由。'}
        ],
        'focus_tags': [],
    }


class AnalysisFieldsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = AnalysisStore(Path(folder.name) / 'test.db')
        self.model = FakeModel()
        self.service = AnalysisService(self.store, self.model)
        now, source = utc_now(), SAMPLE_TEXT
        with self.store.connect() as db:
            db.execute('''INSERT INTO analysis_documents
                (document_id,source_type,source_ref,title,content,content_hash,created_at,updated_at)
                VALUES ('sample','test_json','sample.json','样本',?,?,?,?)''',
                (source, stable_hash(source), now, now))

    def test_save_updates_subsequent_tasks_and_keeps_queued_snapshot(self):
        fields = self.store.managed_fields()
        self.assertEqual([8, 9], [len(group['dimensions']) for group in fields['groups']])
        old_task = self.service.queue_document('sample', submit=False)
        fashion = fields['groups'][1]['dimensions']
        fashion[0]['name'] = '基础品类'
        fashion[0]['subcategories'][2]['values'][0] = '牛仔长裤'
        fashion.append({'name': '季节', 'values': ['初秋'], 'subcategories': []})
        saved = self.service.save_fields(fields)
        with self.assertRaises(AnalysisFieldsConflict):
            self.service.save_fields(fields)
        restarted = AnalysisService(AnalysisStore(self.store.filename), self.model)
        self.assertEqual(restarted.store.managed_fields(), saved)
        new_task = restarted.queue_document('sample', submit=False)
        self.assertNotEqual(old_task['prompt_hash'], new_task['prompt_hash'])
        self.assertEqual(restarted.queue_document('sample', submit=False)['reason'], 'ongoing')

        self.model.result = extraction({
            '服饰品类': {'裤装': ['牛仔裤']}, '版型剪裁': {'腰位': ['高腰'], '裤型': ['阔腿']},
        })
        self.assertEqual(self.service.run_task(old_task['task_id'])['status'], 'done')
        self.assertIn('"服饰品类" 使用子分类对象', self.model.system_prompt)
        self.assertNotIn('"基础品类"', self.model.system_prompt)

        self.model.result = extraction({'基础品类': {'裤装': ['牛仔长裤']}, '版型剪裁': {'裤型': ['阔腿']}})
        outcome = restarted.run_task(new_task['task_id'])
        self.assertEqual(outcome['status'], 'done', outcome)
        self.assertIn('"季节" 使用枚举数组，可选 "初秋"', self.model.system_prompt)
        self.assertIn('"牛仔长裤"', self.model.system_prompt)
        result = self.store.latest('sample')['result']
        self.assertEqual(result['managed_fields']['fashion']['基础品类']['裤装'], ['牛仔长裤'])
        self.assertEqual(self.store.list_analyses()['items'][0]['categories'], ['裤装'])
        self.assertEqual(restarted.queue_document('sample', submit=False)['reason'], 'current')

    def test_rejects_invalid_taxonomy_without_losing_saved_fields(self):
        fields = self.store.managed_fields()
        fields['groups'][0]['name'] = '可以改名'
        with self.assertRaisesRegex(ValueError, '固定分类'):
            self.service.save_fields(fields)
        fields = self.store.managed_fields()
        fields['groups'][1]['dimensions'][0]['subcategories'][0]['subcategories'] = []
        with self.assertRaisesRegex(ValueError, '一层子分类'):
            self.service.save_fields(fields)
        self.assertEqual(self.store.managed_fields()['groups'], default_fields())

    def test_invalid_model_tags_fail_and_empty_fields_are_valid(self):
        fields = default_fields()
        self.assertEqual(validate_managed_fields({'fashion': {}, 'shooting': {}}, fields), [])
        self.model.result = extraction(
            {'服饰品类': {'裤装': ['衬衫']}}, {'开场钩子': {'需求与情境切入': ['自造枚举']}},
        )
        task = self.service.queue_document('sample', submit=False)
        outcome = self.service.run_task(task['task_id'])
        self.assertEqual(outcome['status'], 'failed')
        self.assertIn('服装知识 / 服饰品类 / 裤装', outcome['error'])
        self.assertIn('拍摄 / 开场钩子', outcome['error'])
        self.assertIsNone(self.store.latest('sample'))

    def test_product_fields_keep_colors_separate_and_list_main_product(self):
        self.model.result = extraction(
            {'服饰品类': {'裤装': ['牛仔裤']}, '视觉特征': {'色彩': ['蓝色']}},
            roles={'蓝色': '主色'},
        )
        self.model.result['fashion_domain']['products'].append({
            'product_name': '黑白衬衫',
            'fashion_fields': {'服饰品类': {'上装': ['衬衫']}, '视觉特征': {'色彩': ['白色', '黑色']}},
            'color_roles': {'白色': '主色', '黑色': '辅色'},
        })
        item = self.service.queue_document('sample', submit=False)
        outcome = self.service.run_task(item['task_id'])
        self.assertEqual(outcome['status'], 'done', outcome)
        result = self.store.latest('sample')['result']
        self.assertEqual(result['managed_fields']['fashion']['视觉特征']['色彩'], ['蓝色'])
        self.assertEqual(result['fashion_domain']['products'][1]['color_roles']['黑色'], '辅色')
        self.assertEqual(self.store.list_analyses()['items'][0]['products'], ['高腰阔腿牛仔裤'])

    def test_rejects_multiple_categories_and_roles_for_unselected_colors(self):
        self.model.result = extraction({
            '服饰品类': {'裤装': ['牛仔裤', '西装裤']}, '视觉特征': {'色彩': ['蓝色']},
        }, roles={'白色': '主色'})
        item = self.service.queue_document('sample', submit=False)
        outcome = self.service.run_task(item['task_id'])
        self.assertEqual(outcome['status'], 'failed')
        self.assertIn('最多选择一个具体品类', outcome['error'])
        self.assertIn('只能将该商品已选的色彩', outcome['error'])

    def test_saved_relation_type_changes_only_subsequent_task_prompts(self):
        old = self.service.queue_document('sample', submit=False)
        original = next(item for item in self.store.relations.list()['items'] if item['code'] == 'A01')
        updated = self.store.relations.save({
            **original, 'code': 'A01B', 'source': {'dimension_id': 'fit_cut', 'subcategories': ['腰位', '裤型']},
        }, original['id'])
        new = self.service.queue_document('sample', submit=False)
        self.assertNotEqual(old['prompt_hash'], new['prompt_hash'])
        self.assertEqual(new['prompt_hash'], self.store.current_task_prompt()['prompt_hash'])
        self.assertNotIn('A01B', self.store.prompt(old['prompt_hash'])['prompt_text'])
        self.assertIn('（"腰位" 或 "裤型"）', self.store.prompt(new['prompt_hash'])['prompt_text'])
        self.model.result = extraction({
            '服饰品类': {'裤装': ['牛仔裤']}, '版型剪裁': {'腰位': ['高腰']},
            '核心卖点': {'身形修饰': ['显高', '显腿长']},
        })
        self.model.result['knowledge_relations'] = [
            {'type_code': 'A01', 'source': {'subcategory': '腰位', 'value': '高腰'},
             'target': {'subcategory': '身形修饰', 'value': value},
             'product_index': 0, 'evidence': '高腰设计显高又显腿长'} for value in ('显高', '显腿长')
        ]
        outcome = self.service.run_task(old['task_id'])
        self.assertEqual(outcome['status'], 'done', outcome)
        for item in self.model.result['knowledge_relations']:
            item['type_code'] = 'A01B'
        outcome = self.service.run_task(new['task_id'])
        self.assertEqual(outcome['status'], 'done', outcome)
        result = self.store.latest('sample')['result']['knowledge_relations']
        self.assertEqual([item['target']['value'] for item in result], ['显高', '显腿长'])
        self.assertEqual(result[0]['product_category'], {'subcategory': '裤装', 'value': '牛仔裤'})
        self.assertEqual(result[0]['source']['dimension'], '版型剪裁')
        self.store.relations.delete(updated['id'])
        self.assertNotIn('A01B', self.store.current_task_prompt()['prompt_text'])
        self.assertTrue(self.service.queue_document('sample', submit=False)['queued'])

    def test_rejects_visual_relationships_and_unextracted_link_tags(self):
        self.model.result = extraction({
            '设计细节': {'领部设计': ['V领']},
            '版型剪裁': {'腰位': ['高腰']},
            '核心卖点': {'身形修饰': ['显瘦']},
        }, {'镜头设计': {'景别': ['局部特写']}})
        self.model.result['fashion_domain']['products'].append({
            'product_name': '另一条裤子', 'fashion_fields': {'核心卖点': {'身形修饰': ['显腿长']}},
            'color_roles': {},
        })
        self.model.result['knowledge_relations'] = [
            {'type_code': 'B03', 'source': {'subcategory': '领部设计', 'value': 'V领'},
             'target': {'subcategory': '景别', 'value': '局部特写'},
             'product_index': 0, 'evidence': '试试这条高腰阔腿牛仔裤'},
            {'type_code': 'A01', 'source': {'subcategory': '腰位', 'value': '高腰'},
             'target': {'subcategory': '身形修饰', 'value': '显腿长'},
             'product_index': 0, 'evidence': '高腰设计显高又显腿长'},
        ]
        item = self.service.queue_document('sample', submit=False)
        outcome = self.service.run_task(item['task_id'])
        self.assertEqual(outcome['status'], 'failed')
        self.assertIn('缺少画面或音视频证据', outcome['error'])
        self.assertIn('目标枚举必须已在对应字段和商品中提取', outcome['error'])

    def test_content_function_edits_update_later_prompts_and_validate_each_snapshot(self):
        manager = self.store.content_functions
        functions = manager.list()['items']
        self.assertEqual(len(functions), 12)
        old_fn = next(item for item in functions if item['name'] == '商品介绍')
        old = self.service.queue_document('sample', submit=False)
        saved = manager.save({'category': '建立认知', 'name': '主品亮相', 'criteria': '点明文案介绍的主推单品'},
                             old_fn['id'])
        new = self.service.queue_document('sample', submit=False)
        self.assertNotEqual(old['prompt_hash'], new['prompt_hash'])
        self.assertIn('点明文案介绍的主推单品', self.store.current_task_prompt()['prompt_text'])
        self.assertIn('说明介绍的是什么服饰', self.store.prompt(old['prompt_hash'])['prompt_text'])

        self.model.result = extraction({})
        result = self.service.run_task(old['task_id'])
        self.assertEqual(result['status'], 'done', result)
        head, tail = SAMPLE_TEXT.split('\n')
        self.model.result['content_sequence'] = [
            {'order': 1, 'function': saved['name'], 'original_text': head+'\n',
             'technique': '先点明商品名称，让观众快速知道介绍的对象。'},
            {'order': 2, 'function': '卖点强调', 'original_text': tail,
             'technique': '将剪裁特点转化为可感受的视觉收益。'},
        ]
        result = self.service.run_task(new['task_id'])
        self.assertEqual(result['status'], 'done', result)
        stored = self.store.latest('sample')['result']['content_sequence']
        self.assertEqual([part['function'] for part in stored], ['主品亮相', '卖点强调'])
        self.assertEqual(''.join(part['original_text'] for part in stored), SAMPLE_TEXT)

    def test_sequence_rejects_non_dictionary_function_and_changed_original(self):
        self.model.result = extraction({}, content=SAMPLE_TEXT.replace('。', '！', 1))
        self.model.result['content_sequence'][0]['function'] = '自造功能'
        task = self.service.queue_document('sample', submit=False)
        result = self.service.run_task(task['task_id'])
        self.assertEqual(result['status'], 'failed')
        self.assertIn('选择一个当前配置的内容功能', result['error'])
        self.assertIn('逐字一致', result['error'])

    def test_content_function_crud_keeps_the_dictionary_usable(self):
        manager = self.store.content_functions
        created = manager.save({'category': '吸引注意', 'name': '身材点名', 'criteria': '明确呼唤特定身材人群'})
        with self.assertRaisesRegex(ValueError, '已存在'):
            manager.save(created)
        self.assertIn(created, manager.list()['items'])
        manager.delete(created['id'])
        for item in manager.list()['items'][1:]:
            manager.delete(item['id'])
        remaining = manager.list()['items']
        with self.assertRaisesRegex(ValueError, '至少保留一个'):
            manager.delete(remaining[0]['id'])
        self.assertEqual(manager.list()['items'], remaining)

    def test_focus_uses_canonical_ids_with_a_renamed_dimension(self):
        fields = self.store.managed_fields()
        selling = next(d for group in fields['groups'] for d in group['dimensions'] if d['id'] == 'selling_points')
        selling['name'] = '商品核心价值'
        self.service.save_fields(fields)
        self.model.result = extraction({'商品核心价值': {'身形修饰': ['显高', '显腿长']},
                                        '目标人群': {'身高特征': ['小个子']},
                                        '穿着场景': {'职场与商务': ['上班通勤']}})
        tag = load_catalog().lookup('核心卖点', '显高')
        self.model.result['focus_tags'] = [{'tag_id': tag['id']}]
        self.model.result['extraction_meta']['evidence_records'] = [{
            'field_path': 'focus_tags[0]', 'value': tag['id'], 'status': 'explicit',
            'confidence': 'high', 'evidence': '高腰设计显高又显腿长。'}]
        source = '小个子通勤穿牛仔裤。\n高腰设计显高又显腿长。'
        with self.store.connect() as db:
            db.execute("UPDATE analysis_documents SET content=?,content_hash=? WHERE document_id='sample'",
                       (source, stable_hash(source)))
        self.model.result['content_sequence'][0]['original_text'] = source
        task = self.service.queue_document('sample', submit=False)
        outcome = self.service.run_task(task['task_id'])
        self.assertEqual(outcome['status'], 'done', outcome)
        stored = self.store.latest('sample')
        expected = [{'tag_id': tag['id'], 'dimension': '核心卖点', 'value': '显高'}]
        self.assertEqual(stored['result']['focus_tags'], expected)
        self.assertEqual(analysis_payload(stored)['focus_tags'], expected)
        self.assertIn('"商品核心价值"', self.model.system_prompt.split('## 创作重点可用标准 ID', 1)[1])

    def test_custom_focus_uses_queued_dictionary_snapshot_and_is_valid_for_strategies(self):
        fields = self.store.managed_fields()
        selling = next(d for group in fields['groups'] for d in group['dimensions'] if d['id'] == 'selling_points')
        label = '卷裤脚利落'
        selling['subcategories'][0]['values'].append(label)
        self.service.save_fields(fields)
        prompt = self.store.current_task_prompt()
        tag = load_catalog().active(prompt['fields']).lookup('核心卖点', label)
        self.assertIn(tag['id'], prompt['prompt_text'])
        source = f'这条牛仔裤{label}。'
        with self.store.connect() as db:
            db.execute("UPDATE analysis_documents SET content=?,content_hash=? WHERE document_id='sample'",
                       (source, stable_hash(source)))
        self.model.result = extraction({'服饰品类': {'裤装': ['牛仔裤']},
                                        '核心卖点': {'身形修饰': [label]}}, content=source)
        self.model.result['focus_tags'] = [{'tag_id': tag['id']}]
        self.model.result['extraction_meta']['evidence_records'] = [{
            'field_path': 'focus_tags[0]', 'value': tag['id'], 'status': 'explicit',
            'confidence': 'high', 'evidence': source}]
        queued = self.service.queue_document('sample', submit=False)
        updated = self.store.managed_fields()
        changed = next(d for group in updated['groups'] for d in group['dimensions'] if d['id'] == 'selling_points')
        changed['subcategories'][0]['values'].remove(label)
        self.service.save_fields(updated)
        outcome = self.service.run_task(queued['task_id'])
        self.assertEqual(outcome['status'], 'done', outcome)
        card = knowledge_card_from_analysis(self.store.latest('sample'))
        dictionary = {key: prompt[key] for key in ('fields', 'relation_types', 'content_functions')}
        _, prepared = StrategyDictionary(dictionary).prepare(card)
        self.assertEqual(prepared['focus_tags'], [{'tag_id': tag['id'], 'dimension': '核心卖点', 'value': label}])

    def test_focus_rejects_invalid_excess_and_unsupported_tags(self):
        catalog = load_catalog()
        tall = catalog.lookup('核心卖点', '显高')['id']
        slender = catalog.lookup('核心卖点', '显瘦')['id']
        wrong_scope = catalog.lookup('视频形式', '真人口播')['id']
        for ids, message in [
            ([wrong_scope], '跨维度'), ([slender], '当前主商品'), ([tall, tall], '重复'),
            ([tall] * 4, '最多 3 项'), ([tall], '原文证据'),
        ]:
            with self.subTest(ids=ids, message=message):
                self.model.result = extraction({'核心卖点': {'身形修饰': ['显高']}})
                self.model.result['focus_tags'] = [{'tag_id': tag_id} for tag_id in ids]
                task = self.service.queue_document('sample', submit=False)
                outcome = self.service.run_task(task['task_id'])
                self.assertEqual(outcome['status'], 'failed')
                self.assertIn(message, outcome['error'])

    def test_focus_cannot_borrow_a_companion_products_tag(self):
        tag = load_catalog().lookup('核心卖点', '显高')
        self.model.result = extraction({})
        self.model.result['fashion_domain']['products'].append({
            'product_name': '搭配裤装', 'fashion_fields': {'核心卖点': {'身形修饰': ['显高']}},
            'color_roles': {}})
        self.model.result['focus_tags'] = [{'tag_id': tag['id']}]
        task = self.service.queue_document('sample', submit=False)
        self.assertIn('当前主商品', self.service.run_task(task['task_id'])['error'])

    def test_previous_card_version_is_excluded_and_original_remains(self):
        self.model.result = extraction({})
        queued = self.service.queue_document('sample', submit=False)
        result = self.service.run_task(queued['task_id'])
        self.assertEqual(result['status'], 'done')
        with self.store.connect() as db:
            db.execute("UPDATE document_analyses SET prompt_version='2.4' WHERE analysis_id=?",
                       (result['analysis_id'],))
        self.assertIsNone(self.store.latest('sample'))
        self.assertEqual(self.store.list_analyses()['total'], 0)
        self.assertEqual(self.store.document('sample')['content'], SAMPLE_TEXT)

        old_id = result['analysis_id']
        history = self.store.list_analyses(include_history=True)
        self.assertEqual(history['total'], 1)
        self.assertEqual(history['items'][0]['analysis_id'], old_id)
        self.assertTrue(history['items'][0]['needs_rebuild'])
        self.assertEqual(history['items'][0]['focus_tags'], [])
        self.assertIsNone(self.store.analysis(old_id))
        self.assertTrue(self.store.analysis(old_id, include_history=True)['needs_rebuild'])

        queued = self.service.queue_document('sample', submit=False, force=True)
        rebuilt = self.service.run_task(queued['task_id'])
        self.assertEqual(rebuilt['status'], 'done')
        self.assertNotEqual(rebuilt['analysis_id'], old_id)
        with self.store.connect() as db:
            db.execute("UPDATE document_analyses SET created_at='2099-01-01' WHERE analysis_id=?",
                       (old_id,))
        history = self.store.list_analyses(include_history=True)
        self.assertEqual(history['total'], 1)
        self.assertEqual(history['items'][0]['analysis_id'], rebuilt['analysis_id'])
        self.assertFalse(history['items'][0]['needs_rebuild'])
