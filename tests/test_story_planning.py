import copy
import json
import unittest
from unittest.mock import patch
from tests import test_audience_workflow as workflow
from app.creation.story_planning import planning_problems


@unittest.skip("Deprecated planning gate; direct writing is covered in test_direct_writing")
class PlanningGateTests(unittest.TestCase):
    def setUp(self):
        self.fixture=workflow.AudienceTests();self.fixture.setUp();self.fixture.seed()
        self.service=self.fixture.hub.creative;self.original=self.fixture.model.chat;self.calls=[];self.checks=0
        self.brief={'duration_seconds':50,'directions':{'occupation':['教师']}}

    def tearDown(self):self.fixture.tearDown()

    def hook(self,alter):
        def chat(messages,**kwargs):
            prompt=messages[0]['content'];payload=json.loads(messages[1]['content'])
            stage='check' if prompt.startswith('检查创作构思') else 'plan' if prompt.startswith('为女装门店') else 'generate' if prompt.startswith('根据brief') else 'other'
            self.calls.append((stage,copy.deepcopy(payload)))
            result=json.loads(self.original(messages,**kwargs))
            if stage=='check':self.checks+=1
            return json.dumps(alter(stage,payload,result),ensure_ascii=False)
        self.fixture.model.chat=chat

    def test_all_plans_checked_before_first_draft_and_feedback_changes_planning(self):
        def alter(stage,payload,result):
            if stage=='check' and self.checks==1:
                for r in result['plans'][:2]:r.update(passed=False,problems=[{'point':'朋友设问','problem':'未交代问话缘由','suggestion':'删掉无作用问答，围绕复购展开'}])
            return result
        self.hook(alter);outputs=self.service.generate(self.brief)
        first_draft=next(i for i,(s,_) in enumerate(self.calls) if s=='generate')
        self.assertEqual(2,sum(s=='check' for s,_ in self.calls[:first_draft]))
        second_plan=[p for s,p in self.calls if s=='plan'][1]
        self.assertEqual({'P1','P2'},{p['plan_id'] for p in second_plan['planning_feedback'][0]['problems']})
        self.assertTrue(all(len(o['plan']['planning_history'])==2 for o in outputs))
        first_payload=self.calls[first_draft][1]
        self.assertTrue(all(p['logic_outline']['main_event'] and p['logic_outline']['event_chain'] for p in first_payload['plans']))

    def test_rejected_concepts_never_generate_a_draft(self):
        def alter(stage,payload,result):
            if stage=='check':
                for r in result['plans']:r.update(passed=False,problems=[{'point':'按家里旧衣搭配','problem':'店员并不知道旧衣情况','suggestion':'换成自然成立的到店交流'}])
            return result
        self.hook(alter)
        with self.assertRaisesRegex(ValueError,'尚未生成初稿'):self.service.generate(self.brief)
        self.assertEqual(3,self.checks);self.assertFalse(any(s=='generate' for s,_ in self.calls))

    def test_missing_logic_outline_is_replanned_before_check_or_generation(self):
        def alter(stage,payload,result):
            if stage=='plan' and not payload['planning_feedback']:result['plans'][0].pop('logic_outline')
            return result
        self.hook(alter);self.service.generate(self.brief)
        self.assertEqual(2,sum(s=='plan' for s,_ in self.calls));self.assertEqual(2,self.checks)

    def test_pass_flag_does_not_override_concrete_planning_problem(self):
        plans=[{'plan_id':'P1'}]
        result={'plans':[{'plan_id':'P1','passed':True,'problems':[{'point':'朋友问话','problem':'没有必要前提','suggestion':'删除'}]}]}
        self.assertTrue(planning_problems(result,plans))

    def test_one_rejected_plan_does_not_rewrite_or_block_the_other_two(self):
        def alter(stage,p,result):
            if stage=='check':
                for row in result['plans']:
                    if row['plan_id']=='P2':row.update(passed=False,problems=[{'point':'同一人物前后经历','problem':'前后矛盾','suggestion':'只修正矛盾的这句'}])
            return result
        self.hook(alter);hub=self.fixture.hub;session=self.service.create_session();sid=session['session_id']
        saved=self.service.update_config(sid,self.brief,session['config']['revision'])
        with patch.object(hub.runs.executor,'submit',side_effect=lambda fn,*args:fn(*args)):
            task=hub.runs.create(sid,'partial-plan-test',{'kind':'generate','config_revision':saved['config']['revision']})
        self.assertEqual('done',task['status'],task)
        plans=[p for stage,p in self.calls if stage=='plan']
        self.assertEqual([['P1','P2','P3'],['P2'],['P2']],[p['plan_ids'] for p in plans])
        self.assertTrue(all({p['plan_id'] for p in request['locked_plans']}=={'P1','P3'} for request in plans[1:]))
        checks=[p for stage,p in self.calls if stage=='check']
        self.assertEqual([['P1','P2','P3'],['P2'],['P2']],[[p['plan_id'] for p in request['plans']] for request in checks])
        batch=hub.store.batch(sid,task['result']['batch_id'])
        self.assertEqual(['P1','P3'],[d['plan']['plan_id'] for d in batch['drafts']])
        self.assertEqual([1,3],[d['number'] for d in batch['drafts']])
        self.assertTrue(task['result']['partial']);self.assertEqual(3,task['result']['requested_count'])
        self.assertEqual(['P2'],batch['generation_summary']['failed_plan_ids'])

    def test_network_retry_keeps_exact_plans_and_does_not_consume_content_repairs(self):
        original=self.fixture.model.chat;audits=[];writes=[]
        def chat(messages,**kwargs):
            prompt=messages[0]['content'];p=json.loads(messages[1]['content'])
            if prompt.startswith('为女装门店'):writes.append(copy.deepcopy(p))
            if prompt.startswith('检查创作构思'):
                audits.append(copy.deepcopy(p))
                if len(audits)==1:raise RuntimeError('SSL/TLS connection timeout')
            return original(messages,**kwargs)
        self.fixture.model.chat=chat;outputs=self.service.generate(self.brief)
        self.assertEqual(1,len(writes));self.assertEqual(2,len(audits));self.assertEqual(audits[0],audits[1])
        history=outputs[0]['plan']['planning_history'];self.assertEqual(1,len(history))
        self.assertEqual(1,len(history[0]['network_errors']));self.assertEqual([],history[0]['problems'])

    def test_network_exhaustion_reports_connection_error_not_two_logic_repairs(self):
        original=self.fixture.model.chat;audits=[];writes=[]
        def chat(messages,**kwargs):
            prompt=messages[0]['content']
            if prompt.startswith('为女装门店'):writes.append(messages)
            if prompt.startswith('检查创作构思'):
                audits.append(messages);raise RuntimeError('SSL/TLS connection timeout')
            return original(messages,**kwargs)
        self.fixture.model.chat=chat
        with self.assertRaisesRegex(ValueError,'构思检查连接失败') as error:self.service.generate(self.brief)
        self.assertNotIn('修正2次',str(error.exception));self.assertEqual(1,len(writes));self.assertEqual(2,len(audits))

    def test_format_failure_names_fields_and_raw_plan_reaches_feedback(self):
        def alter(stage,p,result):
            if stage=='plan' and not p['planning_feedback']:result['plans'][1].pop('story_core')
            return result
        self.hook(alter);self.service.generate(self.brief)
        second=[p for stage,p in self.calls if stage=='plan'][1]
        self.assertEqual(['P2'],second['plan_ids'])
        self.assertIn('story_core',str(second['planning_feedback'][0]['problems']))
        self.assertIn('raw_plans',second['planning_feedback'][0])

    def test_logic_prompt_has_one_story_standard_and_no_case_bans(self):
        from app.creation.creation_rules import STORY_RULE, RULES
        prompt=self.service.prompts['plan_logic']
        self.assertIn(STORY_RULE,prompt);self.assertNotIn(RULES,prompt)
        for stage in ('plan','generate','quality','revision_quality'):
            self.assertIn(STORY_RULE,self.service.prompts[stage])
            self.assertNotIn('不能替计划脑补人物带了旧衣、照片',self.service.prompts[stage])
            self.assertNotIn('是不是特意回家换过',self.service.prompts[stage])
