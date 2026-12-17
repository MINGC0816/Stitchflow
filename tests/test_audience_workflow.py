"""The supported single-schema, strategy-free audience creation workflow."""
import copy
import json
import tempfile
import time
import threading
from concurrent.futures import ThreadPoolExecutor
import unittest
from pathlib import Path
from types import SimpleNamespace
from app.analysis.analysis_store import AnalysisStore, stable_hash, utc_now
from app.analysis.analysis_service import AnalysisService
from app.analysis.analysis_templates import AnalysisTemplates
from app.collection.collection_store import CollectionStore
from app.shared.workbench_store import WorkbenchStore
from app.creation.content_workbench import ContentWorkbench
from app.analysis.audience_schema import FIELDS, PERSON_FIELDS, SCHEMA_VERSION, field_groups, empty_person, validate_result, source_quality
from app.creation.audience_catalog import validate_brief
from app.creation.audience_retrieval import retrieve


def extraction(text,occupation='教师',companions=False):
    managed={g['key']:{d['name']:None if d.get('type')=='single' else [] for d in g['dimensions']}
             for g in field_groups() if g['key']!='source_data'}
    managed['source_data']={}
    managed['content']['内容形式']='顾客接待分享'
    managed['content']['表达重点']=['品质','审美']
    person={'person_id':'P1','roles':['主要穿衣人','购买人'],
            'fields':{**empty_person(),'occupation':occupation},'evidence':text}
    managed['audience']['职业身份']=occupation
    people=[person]
    if companions:people.append({'person_id':'P2','roles':['同行人'],
        'fields':{**empty_person(),'occupation':'金融从业者'},'evidence':text})
    return {'sample':{'sample_id':'doc','schema_version':'2.5','source_platform':None},
        'audience_schema_version':SCHEMA_VERSION,'managed_fields':managed,'audience_profiles':people,
        'classification_gaps':[],'knowledge_relations':[],
        'content_sequence':[{'order':1,'function':'人物介绍','original_text':text}],
        'extraction_meta':{'evidence_records':[]}}


TEXT=('今天接待的是一位老师姐姐，平时工作忙，难得抽空过来挑衣服。'
      '她一直喜欢简约大方的款式，上班穿得体，平时也能搭。'
      '我们顺着她的喜好配了几套，颜色柔和，版型也很衬她的气质。'
      '姐姐试完很满意，觉得不用再自己到处挑，能一次把日常穿搭配齐。'
      '最后选走三套，还准备下次带同事一起来。'
      '她说这样回去直接搭着穿就行，早上出门也不用再对着衣柜犹豫。'
      '她还特意跟我们确认了搭配，平时常穿的衣服也能接着穿，回去不用另外再买一整套。'
      '收到这样的认可心里很暖，我们一直认真选款，希望每次来都能让姐妹们找到合心意的衣服。')


def is_quality(prompt):
    return any(line.startswith('作为口播编辑') for line in prompt.splitlines())


class Model:
    def get(self,include_key=False):return {'api_key':'fixture','base_url':'http://example.test/v1','model':'fixture','temperature':0,'max_tokens':8000,'timeout_seconds':30}
    def validate(self,overrides,require_key=False):return {**self.get(),**overrides}
    def chat(self,messages,**kwargs):
        prompt=messages[0]['content'];p=json.loads(messages[1]['content'])
        if 'originals' in p and 'request' in p:
            return json.dumps({'content':[{'source_id':row['source_id'],'quote':row['content'][:24],
                'reason':'测试协议：选取已提供的原文','score':90} for row in p['originals']],
                'expression':[]},ensure_ascii=False)
        if 'sample_id' in p:
            r=extraction(p['text']);r['sample'].update(sample_id=p['sample_id'],source_platform=p['source_platform']);return json.dumps(r,ensure_ascii=False)
        if prompt.startswith('整理用户'):return '{"signals":[],"exclusions":[]}'
        if prompt.startswith('确定本次精修'):
            return json.dumps({'scope':'selection','sentence_ids':['S1'],'reason':'仅修改指定句子','memory_updates':[],'brief_updates':{}},ensure_ascii=False)
        if prompt.startswith('从完整原文'):return json.dumps({'ranking':[{'source_id':r['source_id'],'reason':'同样围绕人群和顾客认可展开'} for r in reversed(p['cases'])]},ensure_ascii=False)
        if prompt.startswith('检查创作构思'):return json.dumps({'plans':[{'plan_id':v['plan_id'],'passed':True,'problems':[]} for v in p['plans']]})
        if prompt.startswith('为女装门店'):
            return json.dumps({'plans':[{'plan_id':p.get('plan_ids',['P'+str(n) for n in range(1,p['count']+1)])[i-1],'name':'老师到店'+p.get('plan_ids',['P'+str(n) for n in range(1,p['count']+1)])[i-1][1:],
                'creative_angle':'忙碌教师到店搭配'+str(i),'structure':['介绍人物','分享搭配与认可'],
                'story_core':'老师抽空来配衣服，满意后准备再带同事来',
                'logic_outline':{'main_event':'老师到店搭配后满意，准备带同事再来','event_chain':['老师抽空挑衣服，按喜好搭配，试完满意带走并约下次再来'],'required_context':[]},
                'main_focus':next(iter(p['brief']['writing_contract']['focus_options']),None),
                'reference_takeaway':'分享搭配后的认可与下次到店意愿',
                'hook_direction':'今天的老师姐姐','differentiation':'不同接待缘由'+str(i),
                'reference_source_id':p['cases'][(i-1)%len(p['cases'])]['source_id'] if p['cases'] else None} for i in range(1,p['count']+1)]},ensure_ascii=False)
        if prompt.startswith('按instruction') and 'editable_ranges' in p:
            return json.dumps({'patches':[{'range_id':r['id'],'before':r['before'],'after':r['before']} for r in p['editable_ranges']],'change_summary':'保持原文'},ensure_ascii=False)
        if prompt.startswith('按instruction'):return json.dumps({'draft':{'content':TEXT,'strategy_id':None}},ensure_ascii=False)
        if prompt.startswith('根据brief'):
            return json.dumps({'drafts':[{'plan_id':v['plan_id'],'content':TEXT,'name':'老师到店'+v['plan_id'][1:],'creative_angle':'老师到店搭配','reference_source_ids':v.get('reference_source_ids',[])} for v in p['plans']]},ensure_ascii=False)
        if prompt.startswith('只读检查最终整批'):return '{"passed":true,"conflicts":[]}'
        if prompt.startswith('定位本篇口播'):return json.dumps({'sentence_ids':[p['sentences'][0]['id']],'reason':'首句表达待调整'})
        if prompt.startswith('针对问题修复'):
            return json.dumps({'patches':[],'change_summary':'保留正文，仅复核已解决的问题'})
        drafts=[{'plan_id':plan['plan_id'],'content':TEXT} for plan in p['plans'] if 'review_plan_ids' not in p or plan['plan_id'] in p['review_plan_ids']]
        if is_quality(prompt) or prompt.startswith('作为局部精修审稿'):
            for draft in drafts:
                if prompt.startswith('作为局部精修审稿') or p.get('readonly'):draft['content']=next(d['content'] for d in p['drafts'] if d['plan_id']==draft['plan_id'])
                draft.update(logic_findings=[],visual_dependency={'level':'低','reason':'人物故事可配通用门店画面','evidence':[]},passed=True,issues=[],checks={'facts':{'passed':True,'issues':[]},'delivery':{'passed':True,'issues':[]}},
                    requirement_checks=[{'id':c['id'],'passed':True,'evidence':draft['content'] if prompt.startswith('作为局部精修审稿') or p.get('readonly') else '今天接待的是一位老师姐姐'} for c in p['brief']['writing_contract']['conditions']],
                    open_requirement_checks=[{'key':key,'passed':True,'reason':'测试协议：已核对自由输入'} for key in p['brief']['writing_contract'].get('open_requirements',{})],
                    editorial_checks={key:{'passed':True,'reason':'老师选走三套并准备带同事来，围绕顾客认可讲述'} for key in ('narration','focus','reference','batch')},edits=[])
        return json.dumps({'drafts':drafts},ensure_ascii=False)


class AudienceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'collections.db'
        self.model=Model();CollectionStore(self.path);WorkbenchStore(CollectionStore(self.path))
        store=AnalysisStore(self.path);service=AnalysisService(store,self.model)
        default=SimpleNamespace(analysis_store=store,analysis=service,relations=store.relations,strategy_store=None,creative=None)
        self.registry=AnalysisTemplates(self.path,default,self.model,None,None)
        # These tests exercise legacy vocabulary compatibility. Compact-schema
        # acceptance has its own fixtures and migrates this same legacy store.
        self.registry.legacy_audience_schema=True
        self.hub=ContentWorkbench(self.registry,self.model,Path(self.tmp.name)/'creative.db')
        self.context=self.registry.context()

    def tearDown(self):
        self.hub.runs.executor.shutdown(wait=True);self.tmp.cleanup()

    def seed(self,name='doc',occupation='教师',companions=False):
        store=self.context.analysis_store
        text='老师和家人来店里选衣服。'+name
        now=utc_now()
        with store.connect() as db:db.execute('''INSERT INTO analysis_documents
            (document_id,source_type,source_ref,title,content,content_hash,created_at,updated_at)
            VALUES (?,'test_text',?,?,?,?,?,?)''',(name,name,name,text,stable_hash(text),now,now))
        queued=store.queue(name,self.model.get())
        result=extraction(text,occupation,companions);result['sample']['sample_id']=name
        errors=validate_result(result,store.document(name),store.active_prompt())
        self.assertEqual([],errors)
        store.complete(queued['task_id'],{'parsed':result,'model':'fixture','parameters':{},'raw_response':json.dumps(result),'validation':{'valid':True},'latency_ms':1})
        return self.hub.catalog.knowledge()[-1]

    def normalized(self,primary=None,**directions):
        brief={'primary_audience':primary or {'field':'occupation','value':'教师'},'directions':directions}
        return self.hub.creative.parse_brief(brief)

    def test_single_schema_and_no_strategy_dependency(self):
        self.assertEqual(1,len(self.registry.list()['items']))
        self.assertEqual('audience',self.context.analysis_store.analysis_mode)
        self.assertFalse(hasattr(self.hub,'library'))
        self.assertEqual(410,self.hub.get('/api/manage/strategies',{})[0])
        with self.assertRaises(ValueError):self.registry.create({'name':'another'})

    def test_analysis_model_response_is_validated_and_persisted(self):
        self.seed()
        store=self.context.analysis_store
        task=store.queue('doc',self.model.get(),force=True)
        result=self.context.analysis.run_task(task['task_id'])
        self.assertEqual('done',result['status'],result)
        self.assertEqual(1,len(self.hub.catalog.knowledge()))

    def test_concurrent_analysis_claim_does_not_duplicate_model_call(self):
        self.seed()
        task=self.context.analysis_store.queue('doc',self.model.get(),force=True)
        started=threading.Event();release=threading.Event();calls=[];original=self.model.chat
        def blocked(*args,**kwargs):
            calls.append(1);started.set();release.wait(3);return original(*args,**kwargs)
        self.model.chat=blocked
        with ThreadPoolExecutor(max_workers=2) as executor:
            first=executor.submit(self.context.analysis.run_task,task['task_id'])
            self.assertTrue(started.wait(2))
            second=executor.submit(self.context.analysis.run_task,task['task_id']).result(timeout=2)
            self.assertEqual('running',second['status']);release.set()
            self.assertEqual('done',first.result(timeout=3)['status'])
        self.assertEqual(1,len(calls))

    def test_companion_cannot_supply_recipient_identity(self):
        self.seed(companions=True)
        cases=self.hub.catalog.knowledge()
        result=retrieve(self.normalized({'field':'occupation','value':'金融从业者'}),cases)
        self.assertFalse(result['trace'][0]['primary_match'])
        self.assertTrue(result['trace'][0]['adaptation_required'])

    def test_model_reranking_cannot_override_primary_audience(self):
        self.seed('a','教师');self.seed('b','医护人员')
        result=retrieve(self.normalized(),self.hub.catalog.knowledge(),llm=self.model,prompt='从完整原文')
        self.assertEqual('教师',result['cases'][0]['signals']['occupation'][0])

    def test_lifestyle_can_be_primary_audience(self):
        n=self.normalized({'field':'life_state','value':'工作忙碌'})
        self.assertEqual('life_state',n['request']['primary_audience']['field'])

    def test_empty_input_has_no_fabricated_parse_evidence(self):
        n=self.hub.creative.parse_brief({'product_description':'无'})
        self.assertEqual([],n['evidence']);self.assertEqual({},n['signals'])
        self.assertTrue(n['readiness']['ready'])

    def test_unknown_enums_and_conflicting_people_are_rejected(self):
        with self.assertRaises(ValueError):self.hub.creative.validate_config({'directions':{'occupation':['瞎编职业']}})
        with self.assertRaises(ValueError):self.hub.creative.validate_config({'primary_audience':{'field':'occupation','value':'教师'},'directions':{'occupation':['医护人员']}})

    def test_noise_filter_and_unknown_vocabulary(self):
        self.assertTrue(source_quality('念奴娇。'))
        self.assertTrue(source_quality('我的英\n雄，\n我的英雄，我的英雄，我的英雄，我的英雄。'))
        self.assertTrue(source_quality('女装穿搭、服装介绍、商品讲解、直播口播相关词汇。'))
        self.assertIsNone(source_quality(TEXT))
        result=extraction(TEXT);result['audience_profiles'][0]['fields']['occupation']='校长专属人群'
        doc={'document_id':'doc','video_id':None,'content':TEXT,'source_type':'test_text'}
        self.assertIn('人物枚举无效：occupation',validate_result(result,doc,{}))

    def test_unknown_recipient_does_not_inherit_companion_occupation(self):
        result=extraction(TEXT,occupation=None,companions=True)
        result['managed_fields']['audience']['职业身份']='金融从业者'
        doc={'document_id':'doc','video_id':None,'content':TEXT,'source_type':'test_text'}
        self.assertIn('人群字段混入非主要穿衣人信息：occupation',validate_result(result,doc,{}))

    def test_recent_usage_rotates_equally_relevant_cases(self):
        self.seed('a');self.seed('b')
        cases=self.hub.catalog.knowledge();service=self.hub.creative
        first=service.recall(self.normalized(),cases)['cases'][0]['source_id']
        result=retrieve(self.normalized(),cases,llm=service.llm,prompt=service.prompts['retrieval'],recent={first:3})
        self.assertNotEqual(first,result['cases'][0]['source_id'])

    def test_explicit_reference_is_honored_and_invalid_reference_rejected(self):
        self.seed('a');self.seed('b','医护人员')
        cases=self.hub.catalog.knowledge();source=next(r for r in cases if r['signals']['occupation']==['医护人员'])
        n=self.hub.creative.parse_brief({'reference_source_id':source['source_id'],'primary_audience':{'field':'occupation','value':'教师'}})
        self.assertEqual(source['source_id'],self.hub.creative.recall(n,cases,limit=1)['cases'][0]['source_id'])
        n['request']['reference_source_id']='missing'
        with self.assertRaises(ValueError):self.hub.creative.recall(n,cases)

    def test_generate_and_revise_with_original_reference(self):
        self.seed()
        outputs=self.hub.creative.generate({'primary_audience':{'field':'occupation','value':'教师'},'duration_seconds':50})
        self.assertEqual(3,len(outputs));self.assertTrue(all(o['strategy_id'] is None for o in outputs))
        self.assertTrue(outputs[0]['plan']['style_reference']['content'])
        result=self.hub.creative.revise({'duration_seconds':50},{'content':TEXT,'creative_angle':'教师','strategy_id':None,'strategy_name':None,'style_reference':outputs[0]['plan']['style_reference']},'亲切一些',[])
        self.assertEqual(TEXT,result['content']);self.assertEqual('低',result['quality']['visual_dependency']['level'])

    def test_persisted_task_round_trip_and_reference_history(self):
        self.seed();session=self.hub.creative.create_session();sid=session['session_id']
        config=self.hub.creative.update_config(sid,{'primary_audience':{'field':'occupation','value':'教师'}},session['config']['revision'])
        task=self.hub.runs.create(sid,'audience-test-key',{'kind':'generate','config_revision':config['config']['revision']})
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            current=self.hub.runs.get(sid,task['task_id'])
            if current['status'] not in ('queued','running'):break
            time.sleep(.02)
        self.assertEqual('done',current['status'],current)
        self.assertEqual(3,self.hub.store.batches(sid)['items'][0]['draft_count'])


if __name__=='__main__':unittest.main()
