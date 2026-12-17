"""Acceptance cases for the supplied store narrative field template."""
import copy
import json
import unittest

from app.analysis.analysis_engine import AnalysisValidationError, analyze_document
from app.legacy.store_narrative import default_fields
from tests import test_analysis_templates as fixtures

TEXT = '今天一位教师从短视频找到我们，想给日常通勤添衣。她原来在商场专柜买衣服，觉得价格太高，来店试穿了衬衫和裤装，一共买了3件。'


def extraction(text=TEXT, quantity=3):
    fields = {}
    for group in default_fields():
        values = {}
        for dimension in group['dimensions']:
            if dimension.get('source'):
                continue
            choices = dimension['values']
            if dimension['type']=='number':
                value = quantity
            elif dimension['type']=='single':
                value = next((choice for choice in choices if choice=='未提及' or choice.startswith('无明显')),None)
            else:
                value = ['未提及'] if '未提及' in choices else []
            values[dimension['name']] = value
        fields[group['key']] = values
    fields['customer_profile'].update({'内容类型':'顾客故事','顾客身份':'教师','购买场景':['日常通勤'],'到店来源':'短视频种草'})
    fields['story_conflict'].update({'原有购物渠道':['商场专柜'],'购买痛点':['价格太高'],'关键转折点':'试穿上身'})
    fields['product_value'].update({'产品品类':['衬衫','裤装'],'成交结果':'多件成交','信任证明':['当场购买','多件购买']})
    return {'sample':{'sample_id':'story','schema_version':'2.5','source_platform':None},'managed_fields':fields,
        'knowledge_relations':[], 'content_sequence':[{'order':1,'function':'场景代入','original_text':text,
            'technique':'从具体顾客身份和到店需求切入，用选购经历呈现认可门店的过程。'}],
        'extraction_meta':{'evidence_records':[] if quantity is None else [
            {'field_path':'managed_fields.source_data.成交件数','evidence':'一共买了3件'}]}}


class StoreNarrativeTests(unittest.TestCase):
    setUp = fixtures.AnalysisTemplatesTests.setUp
    tearDown = fixtures.AnalysisTemplatesTests.tearDown
    new = fixtures.AnalysisTemplatesTests.new
    document = fixtures.AnalysisTemplatesTests.document

    def narrative(self):
        return self.new('门店叙事',analysis_mode='store_narrative')

    def test_exact_groups_types_and_reused_configurations(self):
        context = self.narrative()
        config = context.analysis_store.managed_fields()
        groups = config['groups']
        self.assertEqual('store_narrative',config['analysis_mode'])
        self.assertEqual(['内容与顾客画像','痛点与故事冲突','产品价值与成交结果','文案表现方式','原始资料'],[group['name'] for group in groups])
        self.assertEqual([4,4,5,4,3],[len(group['dimensions']) for group in groups])
        dimensions = [dimension for group in groups for dimension in group['dimensions']]
        self.assertEqual(11,sum(dimension['type']=='single' for dimension in dimensions))
        self.assertEqual(6,sum(dimension['type']=='multi' for dimension in dimensions))
        by_name = {dimension['name']:dimension for dimension in dimensions}
        self.assertEqual(['视频ID','原始文案','成交件数'],[dimension['name'] for dimension in groups[-1]['dimensions']])
        self.assertEqual('number',by_name['成交件数']['type'])
        self.assertTrue(by_name['成交件数']['nullable'])
        self.assertEqual([],by_name['成交件数']['values'])
        self.assertEqual('video_id',by_name['视频ID']['source'])
        self.assertEqual('content',by_name['原始文案']['source'])
        self.assertEqual(self.default.analysis_store.content_functions.list(),context.analysis_store.content_functions.list())
        self.assertEqual(0,context.relations.list_page(1,10)['total'])
        self.assertGreater(self.default.relations.list_page(1,10)['total'],0)
        self.assertEqual(['shooting','fashion'],[group['key'] for group in self.default.analysis_store.managed_fields()['groups']])

    def test_extraction_keeps_entire_story_and_typed_source_data(self):
        context = self.narrative()
        self.document(context,'story',TEXT)
        with context.analysis_store.connect() as db:
            db.execute("UPDATE analysis_documents SET video_id='1234567890123456789' WHERE document_id='story'")
        self.model.extracted = extraction()
        context.analysis.set_strategy_service(None)
        queued = context.analysis.queue_document('story',submit=False)
        finished = context.analysis.run_task(queued['task_id'])
        self.assertEqual('done',finished['status'],finished)
        saved = context.analysis_store.analysis(finished['analysis_id'])
        raw = saved['result']['managed_fields']['source_data']
        self.assertEqual({'视频ID':'1234567890123456789','原始文案':TEXT,'成交件数':3},raw)
        self.assertEqual(['衬衫','裤装'],saved['result']['managed_fields']['product_value']['产品品类'])
        self.assertEqual('教师',saved['result']['managed_fields']['customer_profile']['顾客身份'])
        self.assertNotIn('fashion_domain',saved['result'])
        self.assertEqual(5,len(saved['field_groups']))
        self.assertEqual(1,context.analysis_store.list_analyses()['total'])
        self.assertEqual(0,self.default.analysis_store.list_analyses()['total'])

    def test_missing_transaction_count_stays_null(self):
        context = self.narrative()
        text = '一位老顾客来店里试穿了好几件，觉得挺好，最后带走一整套。'
        self.document(context,'story',text)
        self.model.extracted = extraction(text,None)
        outcome = analyze_document(self.model,context.analysis_store.current_task_prompt(),context.analysis_store.document('story'))
        self.assertIsNone(outcome['parsed']['managed_fields']['source_data']['成交件数'])

    def test_rejects_wrong_cardinality_numeric_strings_boolean_and_unproved_count(self):
        context = self.narrative()
        self.document(context,'story',TEXT)
        bad_values = [
            ('customer_profile','顾客身份',['教师']),
            ('customer_profile','购买场景','日常通勤'),
            ('customer_profile','购买场景',['未提及','日常通勤']),
            ('source_data','成交件数','3'),
            ('source_data','成交件数',True),
            ('source_data','成交件数',-1),
        ]
        for group,name,value in bad_values:
            with self.subTest(field=name,value=value):
                body = extraction()
                body['managed_fields'][group][name] = value
                self.model.extracted = body
                with self.assertRaises(AnalysisValidationError):
                    analyze_document(self.model,context.analysis_store.current_task_prompt(),context.analysis_store.document('story'))
        self.model.extracted = extraction()
        self.model.extracted['extraction_meta']['evidence_records'] = []
        with self.assertRaisesRegex(AnalysisValidationError,'原文依据'):
            analyze_document(self.model,context.analysis_store.current_task_prompt(),context.analysis_store.document('story'))

    def test_edit_copy_reload_preserves_narrative_shape_and_fixed_source_fields(self):
        context = self.narrative()
        config = context.analysis_store.managed_fields()
        config['groups'][0]['dimensions'][0]['values'].append('自定义内容')
        saved = context.analysis.save_fields(config)
        self.assertEqual('store_narrative',saved['analysis_mode'])
        clone = self.new('叙事副本',source_template_id=context.template_id)
        self.assertEqual(saved['groups'],clone.analysis_store.managed_fields()['groups'])
        self.assertEqual('store_narrative',self.registry.metadata(clone.template_id)['analysis_mode'])
        invalid = copy.deepcopy(saved)
        invalid['groups'][-1]['dimensions'][0]['name'] = '另一个视频字段'
        with self.assertRaisesRegex(ValueError,'源记录字段'):
            context.analysis.save_fields(invalid)
        invalid = copy.deepcopy(saved)
        invalid['groups'][-1]['dimensions'][2]['values'] = ['三件']
        with self.assertRaisesRegex(ValueError,'不能配置枚举'):
            context.analysis.save_fields(invalid)
        clone.creative_runs.executor.shutdown(wait=True)
        del self.registry.contexts[clone.template_id]
        restarted = self.registry.context(clone.template_id)
        self.assertEqual(saved['groups'],restarted.analysis_store.managed_fields()['groups'])

    def test_creation_uses_narrative_material_without_main_product(self):
        context = self.narrative()
        sid = context.creative.create_session()['session_id']
        saved = context.creative.update_config(sid,{'product_description':TEXT,'duration_seconds':150},1)
        task = context.creative_runs.create(sid,'story-creation',{'kind':'generate','config_revision':saved['config']['revision']})
        with context.creative_runs.changed:
            self.assertTrue(context.creative_runs.changed.wait_for(
                lambda:context.creative_runs.get(sid,task['task_id'])['status'] in ('done','failed'),timeout=10))
        finished = context.creative_runs.get(sid,task['task_id'])
        self.assertEqual('done',finished['status'],finished)
        self.assertEqual('store_narrative',context.creative.options()['analysis_mode'])
        plan = next(call for call in self.model.calls if 'knowledge_cases' in call)
        self.assertIsNone(plan['brief']['resolved_category'])
        self.assertEqual(150,plan['brief']['request']['duration_seconds'])


if __name__ == '__main__':
    unittest.main()
