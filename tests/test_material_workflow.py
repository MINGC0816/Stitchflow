"""8+1 schema, person-scoped partial recall, multi-source writing and saved audits."""
import copy
import json
import unittest
from unittest.mock import patch
from app.analysis.audience_fields import fields_from_groups, person_fields
from app.analysis.audience_schema import validate_result, as_list
from app.analysis.analysis_store import stable_hash, utc_now
from app.analysis.material_schema import ensure_material, DEFINITIONS
from tests import test_audience_workflow as workflow


def extraction(payload,groups):
    text=payload['text'];fields=fields_from_groups(groups)
    values={'audience_identity':['教育科研'],'wearing_scene':['日常通勤'],'desired_effect':['省心好搭'],
            'content_type':'顾客到店故事','tone':'店员自然聊天'}
    managed={g['key']:{d['name']:values.get(d.get('semantic_key',d['id']),None if d['type']=='single' else []) for d in g['dimensions']} for g in groups}
    people={k:values.get(k,[]) for k in person_fields(fields)}
    r={'sample':{'sample_id':payload['sample_id'],'schema_version':'2.5','source_platform':payload['source_platform']},
       'audience_schema_version':'audience_v1','managed_fields':managed,'audience_profiles':[
           {'person_id':'P1','roles':['主要穿衣人'],'fields':people,'evidence':text}],
       'recommended_audience':[],'classification_gaps':[],'knowledge_relations':[],
       'content_sequence':[{'order':1,'function':'人物介绍','original_text':text}],
       'extraction_meta':{'evidence_records':[]},'expression_spans':[text],'enum_evidence':[]}
    for k,f in fields.items():
        for v in as_list(values.get(k)):
            r['enum_evidence'].append({'field':k,'value':v,'subject_type':'主要穿衣人' if k in people else '整篇表达',
                                      'subject_id':'P1' if k in people else 'document','quote':text})
    return r


class MaterialTests(unittest.TestCase):
    def setUp(self):
        self.fixture=workflow.AudienceTests();self.fixture.setUp()
        self.hub=self.fixture.hub;self.context=self.fixture.context
        ensure_material(self.context.analysis_store,self.context.analysis.prompt_file)
        self.groups=self.context.analysis_store.managed_fields()['groups']

    def tearDown(self):self.fixture.tearDown()

    def seed(self,n):
        store=self.context.analysis_store;text=workflow.TEXT+str(n);now=utc_now()
        with store.connect() as db:
            db.execute("INSERT INTO analysis_documents(document_id,source_type,source_ref,title,content,content_hash,created_at,updated_at) VALUES (?,'test_text',?,?,?,?,?,?)",(str(n),str(n),str(n),text,stable_hash(text),now,now))
        original=self.fixture.model.chat
        def chat(messages,**kwargs):
            payload=json.loads(messages[1]['content'])
            if 'sample_id' in payload:return json.dumps(extraction(payload,self.groups),ensure_ascii=False)
            return original(messages,**kwargs)
        with patch.object(self.fixture.model,'chat',side_effect=chat):
            job=self.context.analysis.queue_document(str(n),submit=False)
            result=self.context.analysis.run_task(job['task_id'])
        self.assertEqual('done',result['status'],result)

    def test_schema_and_user_maintenance_survive_restart(self):
        options=self.hub.creative.options()
        self.assertEqual(9,len(options['analysis_field_keys']))
        fields={f['key']:f for f in options['fields']}
        for key,_,_,_,_,labels,_ in DEFINITIONS:self.assertEqual(labels,fields[key]['values'])
        self.assertNotIn('换季添衣',fields['wearing_scene']['values'])
        self.assertIn('换季/降温添衣',fields['visit_trigger']['values'])
        config=self.context.analysis_store.managed_fields();config['groups'][0]['dimensions'][0]['values'].append('用户自定义人群')
        self.context.analysis.save_fields(config)
        ensure_material(self.context.analysis_store,self.context.analysis.prompt_file)
        self.assertIn('用户自定义人群',self.hub.creative.options()['fields'][0]['values'])

    def test_full_analysis_form_recall_generate_and_revision_save(self):
        for i in range(5):self.seed(i)
        status,session=self.hub.api.dispatch('POST','/api/creative/sessions',{},{});sid=session['session_id']
        status,saved=self.hub.api.dispatch('PUT',f'/api/creative/sessions/{sid}/config',{},
            {'revision':session['config']['revision'],'values':{'directions':{'audience_identity':['教育科研']},'duration_seconds':50}})
        config=saved['config']['values']
        preview=self.hub.creative.preview(config);self.assertEqual(5,len(preview['retrieval']['cases']))
        outputs=self.hub.creative.generate(config,count=1)
        plan=outputs[0]['plan'];self.assertGreaterEqual(len(plan['reference_sources']),3)
        self.assertEqual('低',outputs[0]['quality']['visual_dependency']['level'])
        # Run synchronously through the actual task persistence boundary, no model polling.
        with patch.object(self.hub.runs.executor,'submit',side_effect=lambda fn,*args:fn(*args)):
            task=self.hub.runs.create(sid,'material-generation',{'kind':'generate','config_revision':saved['config']['revision']})
            self.assertEqual('done',task['status'],task)
            batch=self.hub.store.batch(sid,task['result']['batch_id'])
            draft=batch['drafts'][0];version=draft['current_version']
            self.assertEqual('低',version['quality']['visual_dependency']['level'])
            task=self.hub.runs.create(sid,'material-revision',{'kind':'revise','config_revision':saved['config']['revision'],
                'draft_id':draft['draft_id'],'version_id':version['version_id'],'instruction':'亲切一些'})
            self.assertEqual('done',task['status'],task)
            self.assertEqual('低',self.hub.store.draft(sid,draft['draft_id'])['current_version']['quality']['visual_dependency']['level'])

    def test_prior_material_upgrade_preserves_custom_fields_and_ids(self):
        config=self.context.analysis_store.managed_fields()
        dims={d.get('semantic_key',d['id']):d for g in config['groups'] for d in g['dimensions']}
        dims['audience_identity']['values'].append('用户维护人群')
        dims['wearing_scene']['values'].append('换季添衣')
        problem=dims['core_problem'];index=problem['values'].index('预算/性价比顾虑')
        problem['values'][index]='价格溢价';problem['enum_ids']['价格溢价']=problem['enum_ids'].pop('预算/性价比顾虑')
        identifier=problem['enum_ids']['价格溢价'];problem['values'].append('品质耐穿顾虑')
        dims['visit_trigger']['values'].remove('换季/降温添衣')
        self.context.analysis.save_fields(config)
        from app.analysis.material_schema import VERSION
        with self.context.analysis_store.connect() as db:db.execute('DELETE FROM audience_schema_migrations WHERE version=?',(VERSION,))
        ensure_material(self.context.analysis_store,self.context.analysis.prompt_file)
        fields={f['key']:f for f in self.hub.creative.options()['fields']}
        self.assertIn('用户维护人群',fields['audience_identity']['values'])
        self.assertEqual(identifier,next(c['id'] for c in fields['core_problem']['choices'] if c['value']=='预算/性价比顾虑'))
        self.assertNotIn('品质耐穿顾虑',fields['core_problem']['values'])
        self.assertNotIn('换季添衣',fields['wearing_scene']['values'])
        self.assertIn('换季/降温添衣',fields['visit_trigger']['values'])

    def test_unknown_identity_and_product_copy_remain_useful(self):
        self.seed(1);row=self.hub.catalog.knowledge()[0]
        row['audience_profiles']=[];row['signals']['audience_identity']=[]
        row['content_types']=['商品上新/讲款'];row['content']='杏黄色小V领衫，带纹路的长袖，偏长遮肉。'
        normalized=self.hub.creative.parse_brief({'directions':{'audience_identity':['设计艺术'],'wearing_scene':['日常通勤']}})
        from app.creation.material_retrieval import retrieve_material
        result=retrieve_material(normalized,[row]);self.assertEqual(1,len(result['cases']))
        self.assertFalse(result['trace'][0]['primary_match'])
        normalized=self.hub.creative.parse_brief({'directions':{'audience_identity':['设计艺术']}})
        result=retrieve_material(normalized,[row]);self.assertEqual([],result['cases']);self.assertEqual(1,len(result['style_cases']))

    def test_no_cross_person_combination(self):
        self.seed(1);row=self.hub.catalog.knowledge()[0]
        person=row['audience_profiles'][0];person['fields']['wearing_scene']=[]
        row['audience_profiles'].append({'roles':['同行人'],'fields':{'audience_identity':['金融法律'],'wearing_scene':['商务会议/面试']}})
        n=self.hub.creative.parse_brief({'directions':{'audience_identity':['教育科研'],'wearing_scene':['商务会议/面试']}})
        from app.creation.material_retrieval import retrieve_material
        trace=retrieve_material(n,[row])['trace'][0]
        self.assertEqual({'wearing_scene':['商务会议/面试']},trace['missing_audience_conditions'])

    def test_visual_rewrite_is_bounded_and_audited(self):
        n=self.hub.creative.parse_brief({});drafts=[{'plan_id':'P1','content':workflow.TEXT}];plans=[{'plan_id':'P1'}]
        def review(level):
            return {'plan_id':'P1','content':workflow.TEXT,'passed':True,'issues':[],
                'checks':{k:{'passed':True,'issues':[]} for k in ('facts','delivery')},'requirement_checks':[{'id':c['id'],'passed':True,'evidence':workflow.TEXT} for c in n['writing_contract']['conditions']],
                'editorial_checks':{k:{'passed':True,'reason':'符合'} for k in ('narration','focus','reference','batch')},
                'edits':[],'visual_dependency':{'level':level,'reason':'评估说明','evidence':[workflow.TEXT] if level!='低' else []}}
        with patch('app.creation.audience_creative.quality_review',side_effect=[[review('高')],[review('低')]]) as call:
            result=self.hub.creative.review_final(n,plans,drafts,'P1');self.assertEqual(2,call.call_count)
            self.assertIn('visual_rewrite',result)
        with patch('app.creation.audience_creative.quality_review',return_value=[review('高')]) as call:
            with self.assertRaises(ValueError):self.hub.creative.review_final(n,plans,drafts,'P1')
            self.assertEqual(2,call.call_count)
        with self.assertRaises(ValueError):self.hub.creative.validate_visual({'content':'正文'})
