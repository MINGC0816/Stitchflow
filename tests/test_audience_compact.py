"""Acceptance for six fields, archival migration and bounded sparse retrieval."""
import copy
import json
from app.analysis.audience_compact import ensure_compact, CORE, context_evidence, project_field
from app.analysis.audience_fields import fields_from_groups
from app.creation.audience_retrieval import retrieve
from app.analysis.audience_schema import empty_person, validate_result
from tests import test_audience_workflow as workflow

class CompactTests(workflow.AudienceTests):
    def setUp(self):
        super().setUp();self.seed('teacher')
        self.old=self.context.analysis_store.managed_fields()
        ensure_compact(self.context.analysis_store,self.context.analysis.prompt_file)

    def test_six_fields_and_two_business_groups(self):
        o=self.hub.creative.options()
        self.assertEqual(set(CORE),{f['key'] for f in o['fields']})
        self.assertEqual(['面向人群','文案表达','原始资料'],[g['name'] for g in self.context.analysis_store.managed_fields()['groups']])
        self.assertEqual(['audience_tags'],o['person_fields'])

    def test_original_results_and_analyses_are_not_rewritten(self):
        original=self.context.analysis_store.latest('teacher')['result']
        self.assertEqual('教师',original['managed_fields']['audience']['职业身份'])
        row=self.hub.catalog.knowledge()[0]
        self.assertEqual(['教师'],row['signals']['audience_tags'])
        self.assertEqual(['教师'],row['audience_profiles'][0]['fields']['audience_tags'])
        self.assertEqual(1,len(self.hub.catalog.knowledge()))

    def test_old_config_is_translated_without_dropping_requirements(self):
        n=self.hub.creative.parse_brief({'directions':{'occupation':['自由职业者'],'age_band':['18—29岁'],
            'body_traits':['偏瘦'],'focus':['服务','舒适'],'tone':['热情推荐'],'ending':['感谢顾客']}})
        d=n['request']['directions']
        self.assertEqual({'自由职业者','18—29岁','偏瘦'},set(d['audience_tags']))
        self.assertEqual(['服务'],d['focus']);self.assertEqual(['舒适自在'],d['wearing_expectations'])
        self.assertEqual(['热情口语'],d['tone']);self.assertIn('感谢顾客',n['request']['extra_requirements'])
        self.assertEqual(0,len(retrieve(n,self.hub.catalog.knowledge())['cases']))

    def test_repeated_restart_preserves_user_edits(self):
        config=self.context.analysis_store.managed_fields()
        dim=config['groups'][0]['dimensions'][0];dim['name']='顾客人群';dim['subcategories'][0]['values'].append('科研人员')
        self.context.analysis.save_fields(config)
        before=self.context.analysis_store.managed_fields()
        ensure_compact(self.context.analysis_store,self.context.analysis.prompt_file)
        self.assertEqual(before,self.context.analysis_store.managed_fields())

    def test_merges_keep_stable_import_ids_after_rename(self):
        config=self.context.analysis_store.managed_fields();dim=config['groups'][0]['dimensions'][0]
        identifier=dim['enum_ids']['教师'];dim['subcategories'][0]['values'][0]='教育工作者';dim['enum_ids']['教育工作者']=dim['enum_ids'].pop('教师')
        self.context.analysis.save_fields(config)
        self.assertEqual(['教育工作者'],self.hub.catalog.knowledge()[0]['signals']['audience_tags'])
        self.assertEqual(['教育工作者'],self.hub.creative.parse_brief({'directions':{'occupation':['教师']}})['audience_conditions']['audience_tags'])
        self.assertEqual(identifier,self.hub.creative.options()['fields'][0]['choices'][0]['id'])

    def test_busy_work_or_buyer_identity_is_not_person_occupation(self):
        fields={f['key']:f for f in self.hub.creative.options()['fields']}
        old=fields_from_groups(self.old['groups'])
        self.assertEqual([],project_field({'life_state':['工作忙碌']},old,fields['audience_tags']))
        result=retrieve(self.hub.creative.parse_brief({'directions':{'audience_tags':['自由职业者','18—29岁','偏瘦'],'focus':['服务','顾客信任']}}),self.hub.catalog.knowledge())
        self.assertEqual([],result['cases']);self.assertTrue(all(not t['selected'] for t in result['trace']))

    def test_context_has_exact_quotes_and_no_occupation_inference(self):
        field=next(f for f in self.hub.creative.options()['fields'] if f['key']=='shopping_context')
        self.assertEqual([],context_evidence('她是一位老师，也是两个孩子的妈妈。',field))
        text='平时工作特别忙，网上买了退，退了再买。'
        evidence=context_evidence(text,field)
        self.assertEqual({'时间少、难逛店','网购退换折腾'},{e['value'] for e in evidence})
        self.assertTrue(all(e['quote'] in text for e in evidence))

    def test_partial_audience_still_works_without_padding(self):
        n=self.hub.creative.parse_brief({'directions':{'audience_tags':['教师','高个子']}})
        rows=self.hub.catalog.knowledge();unrelated=copy.deepcopy(rows[0]);unrelated.update(source_id='unrelated')
        unrelated['audience_profiles'][0]['fields']['audience_tags']=['医护人员'];unrelated['signals']['audience_tags']=['医护人员']
        result=retrieve(n,[*rows,unrelated])
        self.assertEqual(1,len(result['cases']));self.assertTrue(result['trace'][0]['adaptation_required'])
        self.assertFalse(result['trace'][1]['eligible'])

    def test_compact_generation_uses_same_contract(self):
        output=self.hub.creative.generate({'duration_seconds':50,'directions':{'audience_tags':['教师']}})[0]
        self.assertEqual(['教师'],output['plan']['normalized']['audience_conditions']['audience_tags'])
        self.assertTrue(output['quality']['requirement_checks'])

    def test_mixed_legacy_life_states_do_not_lose_unmerged_conditions(self):
        n=self.hub.creative.parse_brief({'directions':{'life_state':['经常出差','工作忙碌']}})
        self.assertIn('经常出差',n['audience_conditions']['audience_tags'])
        self.assertIn('工作忙碌',n['request']['extra_requirements'])

    def test_retired_merged_enum_cannot_silently_become_a_free_text_condition(self):
        config=self.context.analysis_store.managed_fields();dim=config['groups'][0]['dimensions'][0]
        dim['subcategories'][0]['values'].remove('教师');self.context.analysis.save_fields(config)
        with self.assertRaises(ValueError):self.hub.creative.parse_brief({'directions':{'occupation':['教师']}})

    def test_recommended_body_is_not_assigned_to_actual_customer(self):
        groups=self.context.analysis_store.managed_fields()['groups']
        text='这件衣服微胖姐妹也能穿。'
        result=workflow.extraction(text)
        result['managed_fields']={g['key']:{d['name']:None if d.get('type')=='single' else {s['name']:[] for s in d['subcategories']} if d.get('subcategories') else [] for d in g['dimensions']} for g in groups}
        result['managed_fields']['expression']['内容类型']='商品穿搭介绍'
        result['managed_fields']['audience']['人群标签']['身材']=['微胖']
        result['audience_profiles']=[]
        result['recommended_audience']=[{'fields':{'audience_tags':['微胖']},'evidence':text}]
        doc={'document_id':'doc','video_id':None,'content':text,'source_type':'test_text'}
        self.assertEqual([],validate_result(result,doc,{'fields':groups}))
        result['recommended_audience']=[]
        self.assertTrue(any('非主要穿衣人' in e for e in validate_result(result,doc,{'fields':groups})))

for name in list(vars(workflow.AudienceTests)):
    if name.startswith('test_') and name not in CompactTests.__dict__:setattr(CompactTests,name,None)
