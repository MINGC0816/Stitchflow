import copy
import json
import unittest
from unittest.mock import patch
from tests import test_audience_workflow as workflow
from app.creation.creative_quality import quality_problems, GenerationAttemptsExhausted


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.fixture=workflow.AudienceTests();self.fixture.setUp();self.fixture.seed()
        self.service=self.fixture.hub.creative;self.model=self.fixture.model
        self.brief={'duration_seconds':50,'directions':{'occupation':['教师']}}

    def tearDown(self):self.fixture.tearDown()

    def run_model(self,alter):
        original=self.model.chat;self.calls=[];self.notes=[]
        def chat(messages,**kwargs):
            prompt=messages[0]['content'];payload=json.loads(messages[1]['content'])
            result=json.loads(original(messages,**kwargs))
            if prompt.startswith('根据brief'):stage='generate'
            elif prompt.startswith('作为口播编辑'):stage='quality'
            elif prompt.startswith('针对问题修复'):stage='repair'
            else:stage='other'
            self.calls.append((stage,copy.deepcopy(payload)))
            return json.dumps(alter(stage,payload,result),ensure_ascii=False)
        self.model.chat=chat;self.model.note=lambda stage,payload:self.notes.append((stage,copy.deepcopy(payload)))

    def test_collects_all_plans_and_sends_specific_feedback_to_model(self):
        def alter(stage,payload,result):
            if stage=='quality' and not payload['brief'].get('generation_feedback'):
                r=result['drafts'][0];pid=r['plan_id'];r['issues']=['模型问题-'+pid];r['passed']=False
                if pid=='P1':r['requirement_checks'][0].update(passed=False,evidence='不存在的原句')
                if pid=='P2':r['editorial_checks']['narration']={'passed':False,'reason':'把陪同者的需求写给顾客'}
                if pid=='P3':r['visual_dependency']={'level':'高','reason':'依赖指定服饰细节','evidence':[workflow.TEXT]}
            return result
        self.run_model(alter)
        with patch.object(self.service.llm,'note',side_effect=lambda stage,payload:self.notes.append((stage,copy.deepcopy(payload)))):
            outputs=self.service.generate(self.brief)
        generations=[p for stage,p in self.calls if stage=='generate'];self.assertEqual(1,len(generations))
        repairs=[p for stage,p in self.calls if stage=='repair'];self.assertEqual(3,len(repairs))
        feedback=repairs[0]['brief']['generation_feedback']
        self.assertEqual({'P1','P2','P3'},{p['plan_id'] for p in feedback['problems']})
        messages=' '.join(p['message'] for p in feedback['problems'])
        for expected in ['模型问题-P1','模型问题-P2','模型问题-P3','陪同者','指定服饰','依据']:
            self.assertIn(expected,messages)
        self.assertEqual(3,len(feedback['previous_drafts']));self.assertEqual(3,len(feedback['previous_reviews']))
        first_retry=next(i for i,(stage,p) in enumerate(self.calls) if stage=='repair')
        self.assertEqual(3,sum(stage=='quality' for stage,_ in self.calls[:first_retry]))
        self.assertTrue(all(o['quality']['regeneration_count']==1 for o in outputs))
        self.assertEqual(1,len([p for stage,p in self.notes if stage=='generation_retry']))

    def test_retries_twice_then_preserves_all_diagnostics_and_saves_nothing(self):
        def alter(stage,payload,result):
            if stage=='quality':
                r=result['drafts'][0];r['passed']=False;r['issues']=['持续问题-'+r['plan_id']]
            return result
        self.run_model(alter)
        hub=self.fixture.hub;session=self.service.create_session();sid=session['session_id']
        config=self.service.update_config(sid,self.brief,session['config']['revision'])
        with patch.object(hub.runs.executor,'submit',side_effect=lambda fn,*args:fn(*args)):
            task=hub.runs.create(sid,'feedback-exhausted',{'kind':'generate','config_revision':config['config']['revision']})
        self.assertEqual('failed',task['status']);self.assertIn('定向修复2次',task['error'])
        self.assertEqual(1,sum(stage=='generate' for stage,_ in self.calls));self.assertEqual(6,sum(stage=='repair' for stage,_ in self.calls));self.assertEqual(9,sum(stage=='quality' for stage,_ in self.calls))
        self.assertEqual(0,hub.store.batches(sid)['total'])
        _,events=hub.runs.events(sid,task['task_id']);exhausted=[e for e in events if e['stage']=='generation_exhausted']
        self.assertEqual(1,len(exhausted));self.assertEqual(3,len(exhausted[0]['payload']['history']))
        for pid in ['P1','P2','P3']:self.assertTrue(any(pid in p['message'] for p in exhausted[0]['payload']['problems']))

    def test_collects_broken_and_missing_drafts_and_reviews_remaining_draft(self):
        def alter(stage,payload,result):
            if stage=='generate' and not payload['brief'].get('generation_feedback'):
                result['drafts'][0]['content']='';result['drafts'].pop()
            return result
        self.run_model(alter);self.service.generate(self.brief)
        generations=[p for stage,p in self.calls if stage=='generate'];feedback=generations[1]['brief']['generation_feedback']
        self.assertEqual({'P1','P3'},{p['plan_id'] for p in feedback['problems']})
        self.assertEqual(['P2'],[r['plan_id'] for r in feedback['previous_reviews']])

    def test_transport_failure_reaudits_same_copy_without_regeneration(self):
        original=self.model.chat;calls=[];audits=[]
        def chat(messages,**kwargs):
            p=json.loads(messages[1]['content']);stage=messages[0]['content']
            if stage.startswith('根据brief'):calls.append(copy.deepcopy(p))
            if stage.startswith('作为口播编辑'):audits.append(copy.deepcopy(p))
            if stage.startswith('作为口播编辑') and p['review_plan_ids']==['P1'] and not p['brief'].get('generation_feedback'):
                raise RuntimeError('质检连接中断')
            return original(messages,**kwargs)
        self.model.chat=chat;outputs=self.service.generate(self.brief)
        self.assertEqual(1,len(calls));self.assertEqual(4,len(audits))
        self.assertEqual(['P1'],audits[-1]['review_plan_ids'])
        feedback=audits[-1]['brief']['generation_feedback']
        self.assertIn('质检连接中断',str(feedback['problems']));self.assertEqual(2,len(feedback['previous_reviews']))
        self.assertEqual(0,outputs[0]['quality']['regeneration_count'])
        self.assertEqual(calls[0]['plans'][0]['plan_id'],audits[-1]['review_plan_ids'][0])

    def test_successful_retry_saves_only_final_batch_with_feedback_history(self):
        def alter(stage,payload,result):
            if stage=='quality' and not payload['brief'].get('generation_feedback') and payload['review_plan_ids']==['P1']:
                result['drafts'][0].update(passed=False,issues=['请修正第一篇的表达重心'])
            return result
        self.run_model(alter);hub=self.fixture.hub;session=self.service.create_session();sid=session['session_id']
        config=self.service.update_config(sid,self.brief,session['config']['revision'])
        with patch.object(hub.runs.executor,'submit',side_effect=lambda fn,*args:fn(*args)):
            task=hub.runs.create(sid,'feedback-success',{'kind':'generate','config_revision':config['config']['revision']})
        self.assertEqual('done',task['status']);self.assertEqual(1,hub.store.batches(sid)['total'])
        batch=hub.store.batch(sid,task['result']['batch_id']);self.assertEqual(3,len(batch['drafts']))
        for index,draft in enumerate(batch['drafts']):
            self.assertEqual(1 if index==0 else 0,draft['current_version']['quality']['regeneration_count'])
            history=draft['plan']['generation_attempts'];self.assertEqual(2,len(history))
            self.assertTrue(history[0]['problems']);self.assertEqual([],history[1]['problems'])
        _,events=hub.runs.events(sid,task['task_id'])
        retry=next(e for e in events if e['stage']=='generation_retry')
        self.assertIn('表达重心',str(retry['payload']['problems']))

    def test_one_review_collects_condition_editorial_visual_duration_and_edits(self):
        normalized=self.service.parse_brief(self.brief)
        review={'content':'这是一个太短的顾客选衣故事。','passed':False,'issues':['人物混用'],
            'checks':{'facts':{'passed':False,'issues':['身份不符']},'delivery':None},
            'requirement_checks':[],
            'editorial_checks':{k:{'passed':False,'reason':k+'问题'} for k in ['narration','focus','reference','batch']},
            'visual_dependency':{'level':'高','reason':'绑定指定服饰','evidence':['这是一个']},
            'edits':[{'before':'不存在','after':'也不存在','reason':'改了'}]}
        problems=quality_problems(review,normalized,workflow.TEXT);text=' '.join(problems)
        for term in ['人物混用','身份不符','遗漏','叙述逻辑','表达重点','原文借鉴','整批差异','画面依赖','篇幅','修改记录','口播表达检查记录']:
            self.assertIn(term,text)

    def test_concrete_logic_findings_block_pass_and_reach_model_feedback(self):
        def alter(stage,payload,result):
            if stage=='quality' and not payload['brief'].get('generation_feedback'):
                r=result['drafts'][0]
                r['logic_findings']=[{'quote':r['content'][:12],'problem':'问话缺少自然前提','suggestion':'删掉牵强问答，展开老客复购反馈','action':'delete'}]
            return result
        self.run_model(alter);outputs=self.service.generate(self.brief)
        second=[p for stage,p in self.calls if stage=='repair'][0]
        feedback=str(second['brief']['generation_feedback']['problems'])
        for word in ('逻辑问题原句','问话缺少自然前提','建议删除','老客复购反馈'):self.assertIn(word,feedback)
        self.assertEqual(1,outputs[0]['quality']['regeneration_count'])
        for stage,payload in self.calls:
            if stage=='quality':self.assertTrue(all('story_core' not in p and 'creative_angle' not in p for p in payload['plans']))

    def test_missing_logic_audit_cannot_silently_pass(self):
        normalized=self.service.parse_brief(self.brief)
        result=json.loads(self.model.chat([{'role':'system','content':self.service.prompts['quality']},
            {'role':'user','content':json.dumps({'brief':normalized,'plans':[{'plan_id':'P1'}]})}]))['drafts'][0]
        result.pop('logic_findings')
        self.assertIn('logic_findings',' '.join(quality_problems(result,normalized,workflow.TEXT)))
