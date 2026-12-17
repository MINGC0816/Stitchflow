"""Shared strategy/form/recall acceptance, including a third configured type."""
import copy
import json
import unittest
from pathlib import Path
from unittest.mock import patch
from app.creation.content_workbench import LegacyContentWorkbench as ContentWorkbench
from app.legacy.content_retrieval import retrieve
from app.legacy.content_catalog import validate_brief
from tests import test_analysis_templates as fixtures
from app.legacy.store_narrative import default_fields

TEXT='这件衬衫可以搭配针织背心。用一衣多搭的方法，把同一件衬衫穿进不同的日常组合。'


class Model(fixtures.TemplateModel):
    def chat(self,messages,*,token_limit=None,stream=True,overrides=None,response_format=None):
        if stream is not True:raise AssertionError('All model calls must stream')
        payload=json.loads(messages[1]['content']);system=messages[0]['content']
        self.calls.append({'system':system,'payload':payload})
        if '共用文案策略归纳' in system:
            rows=payload['knowledge_cards'];row=rows[0]
            condition={'outfit_method':['一衣多搭']} if row['signals'].get('outfit_method') else {}
            value={'strategies':[{'name':'组合场景展示法','strategy_type':'直接推荐','goals':['展示专业'],
                'content_types':row['content_types'],'conditions':condition,'required_conditions':{},
                'contrast':None,'opening':None,'ending':None,'general':False,'necessary_materials':[],
                'steps':[{'node':'价值升华','function':'总结推荐','goal':'展示可复用价值','instruction':'围绕已有素材呈现同一对象的不同使用方式',
                          'evidence':[{'source_id':row['source_id'],'quote':row['content']}]}],
                'principle':'用已提供的不同使用方式解释价值，并以具体组合帮助观众理解。','source_ids':[row['source_id']]}]}
        elif '创作需求解析' in system:
            value={'facts':[{'kind':'product','text':'衬衫搭配资料','evidence':payload['material']}],
                   'signals':[],'exclusions':[],'readiness':{'ready':True,'issues':[]}}
            fields={field['key']:field for field in payload['dictionary']['fields']}
            if 'outfit_method' in fields and '一衣多搭' in payload['material']:
                value['signals'].append({'field':'outfit_method','value':'一衣多搭','source':'material','evidence':'一衣多搭'})
        elif '创作策划' in system:
            cards=payload['strategies'];value={'plans':[]}
            for index in range(payload['count']):
                card=cards[index%len(cards)] if cards else None
                value['plans'].append({'plan_id':'P'+str(index+1),'name':'方案'+str(index+1),
                    'strategy_id':card['strategy_id'] if card else None,'strategy_name':card['strategy_name'] if card else '素材策划',
                    'creative_angle':'切入'+str(index+1),'structure':['【'+step['function']+'】结合本次素材展示价值' for step in card['flow']] if card else ['介绍资料','呈现价值'],
                    'hook_direction':'从素材切入','differentiation':'不同的组织方向'+str(index+1)})
        elif '文案作者' in system:
            value={'drafts':[{'plan_id':plan['plan_id'],'content':('把常穿的衬衫与衣橱里已有的衣服组合，先观察层次，再调整整体比例。'*22)} for plan in payload['plans']]}
        elif '质检编辑' in system:
            value={'drafts':[{**draft,'passed':True,'issues':[],
                'checks':{'facts':{'passed':True,'issues':[]},'delivery':{'passed':True,'issues':[]}}} for draft in payload['drafts']]}
        elif 'sample_id' in payload and self.extracted:
            value=copy.deepcopy(self.extracted);value['sample']={'sample_id':payload['sample_id'],'schema_version':'2.5','source_platform':payload['source_platform']}
        else:raise AssertionError('Unknown model phase')
        return json.dumps(value,ensure_ascii=False)


class ContentWorkbenchTests(unittest.TestCase):
    setUp=fixtures.AnalysisTemplatesTests.setUp
    new=fixtures.AnalysisTemplatesTests.new
    document=fixtures.AnalysisTemplatesTests.document
    def tearDown(self):
        if hasattr(self,'hub'):
            self.hub.library.executor.shutdown(wait=True);self.hub.runs.executor.shutdown(wait=True)
        fixtures.AnalysisTemplatesTests.tearDown(self)

    def setup_third(self):
        self.model=Model();self.registry.llm=self.model
        groups=[{'key':'lesson','name':'穿搭教程分析','dimensions':[
            {'id':'content_type','name':'教程类型','type':'single','values':['穿搭教程'],'subcategories':[],
             'semantic_key':'content_type','business_role':'direction','uses':['analysis','recall','creation']},
            {'id':'outfit_method','name':'搭配方法','type':'multi','values':['一衣多搭','叠穿'],'subcategories':[],
             'business_role':'direction','uses':['analysis','recall','creation']}]},default_fields()[-1]]
        context=self.new('第三种内容',analysis_mode='structured',groups=groups)
        self.hub=ContentWorkbench(self.registry,self.model,Path(self.folder.name)/'content.db')
        self.document(context,'lesson',TEXT)
        self.model.extracted={'sample':{},'managed_fields':{'lesson':{'教程类型':'穿搭教程','搭配方法':['一衣多搭']},'source_data':{'成交件数':None}},
            'knowledge_relations':[],'content_sequence':[{'order':1,'function':'搭配教学','original_text':TEXT,'technique':'以同一件衣服的组合展示帮助读者理解复用方法'}],
            'extraction_meta':{'evidence_records':[]}}
        queued=context.analysis.queue_document('lesson',submit=False)
        completed=context.analysis.run_task(queued['task_id'])
        self.assertEqual('done',completed['status'],completed)
        return context

    def generate_strategy(self):
        queued=self.hub.library.queue()
        with self.hub.library.changed:
            self.assertTrue(self.hub.library.changed.wait_for(lambda:self.hub.library.tasks()['items'][0]['status'] in ('done','failed'),timeout=10))
        task=self.hub.library.tasks()['items'][0]
        self.assertEqual('done',task['status'],task)
        return self.hub.library.get(task['result']['strategy_ids'][0])

    def test_third_template_full_flow_without_new_code_or_form(self):
        context=self.setup_third()
        catalog=self.hub.catalog.snapshot();field=next(field for field in catalog['fields'] if field['key']=='outfit_method')
        self.assertEqual(['一衣多搭','叠穿'],field['values'])
        card=self.generate_strategy()
        self.assertEqual(['穿搭教程'],card['content_types'])
        self.assertEqual({'outfit_method':['一衣多搭']},card['conditions'])
        brief={'product_description':TEXT,'duration_seconds':150,'directions':{'content_type':['穿搭教程'],'goal':['展示专业'],'outfit_method':['一衣多搭']}}
        preview=self.hub.creative.preview(brief)
        self.assertEqual('strategy_selected',preview['retrieval']['status'])
        self.assertEqual(card['strategy_id'],preview['retrieval']['strategies'][0]['strategy_id'])
        self.assertEqual(context.template_id,preview['retrieval']['cases'][0]['template_id'])
        session=self.hub.creative.create_session()
        saved=self.hub.creative.update_config(session['session_id'],brief,1)
        task=self.hub.runs.create(session['session_id'],'third-template-case',{'kind':'generate','config_revision':saved['config']['revision']})
        with self.hub.runs.changed:
            self.assertTrue(self.hub.runs.changed.wait_for(lambda:self.hub.runs.get(session['session_id'],task['task_id'])['status'] in ('done','failed'),timeout=15))
        finished=self.hub.runs.get(session['session_id'],task['task_id'])
        self.assertEqual('done',finished['status'],finished)
        batch=self.hub.store.batch(session['session_id'],finished['result']['batch_id'])
        self.assertEqual(3,len(batch['drafts']))
        self.assertTrue(all(draft['plan']['normalized']['request']['duration_seconds']==150 for draft in batch['drafts']))
        self.assertTrue(all(draft['strategy_id']==card['strategy_id'] for draft in batch['drafts']))

    def test_strategy_first_scope_material_and_negative_gates(self):
        self.setup_third();card=self.generate_strategy();knowledge=self.hub.catalog.knowledge()
        normalized={'request':{'content_type':'穿搭教程','directions':{'goal':['展示专业']}},'facts':[], 'signals':{},'exclusions':{}}
        bad=copy.deepcopy(card);bad['strategy_id']='bad';bad['strategy_type']='成交证明'
        wrong=copy.deepcopy(card);wrong['strategy_id']='wrong';wrong['content_types']=['顾客故事']
        outcome=retrieve(normalized,[bad,wrong,card],knowledge)
        self.assertEqual([card['strategy_id']],[row['strategy_id'] for row in outcome['strategies']])
        self.assertIn('缺少必要素材',outcome['trace'][0]['reasons'][0])
        self.assertIn('不适用于',outcome['trace'][1]['reasons'][0])
        normalized['exclusions']={'outfit_method':['一衣多搭']}
        self.assertEqual([],retrieve(normalized,[card],knowledge)['strategies'])

    def test_new_analysis_template_does_not_copy_or_version_shared_library_and_sessions(self):
        self.setup_third();card=self.generate_strategy();sid=self.hub.creative.create_session()['session_id']
        clone=self.new('第四个分析模板',source_template_id=self.a.template_id)
        self.assertEqual(1,self.hub.library.list()['total'])
        self.assertEqual(card['version'],self.hub.library.get(card['strategy_id'])['version'])
        self.assertEqual(sid,self.hub.store.session(sid)['session_id'])
        self.assertEqual(0,clone.analysis_store.list_analyses()['total'])

    def test_semantic_binding_distinguishes_actual_identity_and_target_audience(self):
        self.setup_third();catalog=self.hub.catalog.snapshot()
        self.assertTrue(any(field['key']=='target_audience' for field in catalog['fields']))
        narrative=self.new('顾客故事分析',analysis_mode='store_narrative')
        catalog=self.hub.catalog.snapshot()
        self.assertTrue(any(field['key']=='actual_customer' for field in catalog['fields']))
        config=narrative.analysis_store.managed_fields()
        dim=config['groups'][0]['dimensions'][1];dim['uses']=['analysis']
        narrative.analysis.save_fields(config)
        self.assertNotIn('creation',next(field for field in self.hub.catalog.snapshot()['fields'] if field['key']=='actual_customer')['uses'])

    def test_changed_or_deleted_evidence_blocks_recall_and_duplicate_names_do_not_duplicate_method(self):
        context=self.setup_third();card=self.generate_strategy()
        changed={**card,'name':'同样方法换个名字','source_ids':[source['source_id'] for source in card['sources']]}
        saved=self.hub.library.save(changed)
        self.assertEqual(card['strategy_id'],saved['strategy_id']);self.assertEqual(1,self.hub.library.list()['total'])
        with context.analysis_store.connect() as db:db.execute("UPDATE analysis_documents SET content_hash='changed' WHERE document_id='lesson'")
        normalized={'request':{'content_type':'穿搭教程','directions':{}},'facts':[],'signals':{},'exclusions':{}}
        result=retrieve(normalized,[card],self.hub.catalog.knowledge())
        self.assertEqual([],result['strategies']);self.assertTrue(any('来源知识卡' in reason for reason in result['trace'][0]['reasons']))

    def test_parser_rejects_facts_without_material_evidence(self):
        self.setup_third()
        invalid={'facts':[{'kind':'transaction','text':'买了六件','evidence':'买了六件'}],'signals':[],'exclusions':[],'readiness':{'ready':True,'issues':[]}}
        with patch('app.legacy.common_creative.call_json',return_value=invalid):
            with self.assertRaisesRegex(ValueError,'本次素材'):
                self.hub.creative.parse_brief({'product_description':TEXT,'duration_seconds':150})

    def test_explicit_goal_outranks_source_count(self):
        self.setup_third();card=self.generate_strategy();knowledge=self.hub.catalog.knowledge()
        desired=copy.deepcopy(card);desired['strategy_id']='desired';desired['goals']=['建立信任']
        popular=copy.deepcopy(card);popular['strategy_id']='popular';popular['goals']=['促进到店']
        popular['sources']=[]
        for index in range(10):
            row={**knowledge[0],'source_id':'extra'+str(index)};knowledge.append(row)
            popular['sources'].append({'source_id':row['source_id'],'revision':row['revision']})
        normalized={'request':{'content_type':'穿搭教程','directions':{'goal':['建立信任']}},'facts':[],'signals':{},'exclusions':{}}
        result=retrieve(normalized,[popular,desired],knowledge,limit=1)
        self.assertEqual('desired',result['strategies'][0]['strategy_id'])

    def test_changed_business_dictionary_requires_strategy_review(self):
        self.setup_third();card=self.generate_strategy();catalog=self.hub.catalog.snapshot()
        next(field for field in catalog['fields'] if field['key']=='outfit_method')['values']=[]
        normalized={'request':{'content_type':'穿搭教程','directions':{}},'facts':[],'signals':{},'exclusions':{}}
        result=retrieve(normalized,[card],self.hub.catalog.knowledge(),catalog=catalog)
        self.assertEqual([],result['strategies']);self.assertTrue(any('字段定义已变更' in reason for reason in result['trace'][0]['reasons']))

    def test_same_nodes_but_different_execution_are_not_merged(self):
        self.setup_third();card=self.generate_strategy()
        different=copy.deepcopy(card);different['name']='不同的执行方法';different['steps'][0]['instruction']='固定同一对象，通过使用顺序解释组合方法'
        saved=self.hub.library.save(different)
        self.assertNotEqual(card['strategy_id'],saved['strategy_id']);self.assertEqual(2,self.hub.library.list()['total'])

    def test_actual_identity_conflict_and_forbidden_opening_are_visible(self):
        self.setup_third();self.new('顾客故事字段',analysis_mode='store_narrative')
        brief={'product_description':'今天一位教师来店里选衣服。','duration_seconds':150,'content_type':'顾客故事',
               'directions':{'actual_customer':['医护人员'],'opening':['购物痛点']},'extra_requirements':'不要购物痛点开头'}
        parsed={'facts':[],'signals':[{'field':'actual_customer','value':'教师','source':'material','evidence':'教师'}],
                'exclusions':[{'field':'opening','value':'购物痛点','evidence':'不要购物痛点开头'}],'readiness':{'ready':True,'issues':[]}}
        with patch('app.legacy.common_creative.call_json',return_value=parsed):normalized=self.hub.creative.parse_brief(brief)
        self.assertEqual({'opening'},{conflict['field'] for conflict in normalized['conflicts']})

    def test_generation_can_invent_price_for_creative_copy(self):
        self.setup_third();self.generate_strategy()
        brief={'product_description':TEXT,'duration_seconds':150,'content_type':'穿搭教程','directions':{}}
        reviewed=[{'plan_id':'P1','content':'售价399元。'+'现有衣服可以通过组合整理出不同的穿搭方式。'*28,'passed':True,'issues':[],
                   'checks':{'facts':{'passed':True,'issues':[]},'delivery':{'passed':True,'issues':[]}}}]
        with patch('app.legacy.common_creative.quality_review',return_value=reviewed):
            outputs=self.hub.creative.generate(brief,count=1)
            self.assertIn('399元',outputs[0]['content'])

    def test_template_configuration_can_extend_strategy_mechanisms_and_nodes(self):
        context=self.setup_third();card=self.generate_strategy()
        config=context.analysis_store.managed_fields()
        config['groups'][0]['dimensions'].extend([
            {'name':'教程说服方法','type':'single','values':['教学拆解'],'subcategories':[],
             'semantic_key':'strategy_mechanism','business_role':'direction','uses':['analysis','recall']},
            {'name':'教程步骤','type':'multi','values':['组合拆解'],'subcategories':[],
             'semantic_key':'step_node','business_role':'direction','uses':['analysis','recall']}])
        context.analysis.save_fields(config)
        catalog=self.hub.catalog.snapshot()
        self.assertIn('教学拆解',catalog['mechanisms']);self.assertIn('组合拆解',catalog['nodes'])
        changed=copy.deepcopy(card);changed['strategy_type']='教学拆解';changed['steps'][0]['node']='组合拆解'
        saved=self.hub.library.save(changed)
        self.assertEqual('教学拆解',saved['strategy_type']);self.assertEqual('组合拆解',saved['steps'][0]['node'])


if __name__=='__main__':unittest.main()
