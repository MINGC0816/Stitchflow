import copy
import json
import unittest
from unittest.mock import patch

from app.legacy.creative_service import estimate_speech
from app.creation.creative_quality import quality_problems
from app.creation.draft_batch import batch_problems
from app.creation.speech_budget import duration_budget, CHARS_PER_SECOND
from tests import test_generation_feedback as feedback
from tests import test_audience_workflow as workflow


class LockingTests(unittest.TestCase):
    setUp=feedback.FeedbackTests.setUp
    tearDown=feedback.FeedbackTests.tearDown

    def hook(self,alter):
        original=self.model.chat;self.calls=[]
        def chat(messages,**kwargs):
            prompt=messages[0]['content'];payload=json.loads(messages[1]['content'])
            self.calls.append((prompt,copy.deepcopy(payload)))
            result=json.loads(original(messages,**kwargs))
            return json.dumps(alter(prompt,payload,result),ensure_ascii=False)
        self.model.chat=chat

    def test_duration_only_repairs_one_copy_and_never_rewrites_locked_peers(self):
        short=workflow.TEXT[:110]
        def alter(prompt,p,result):
            if prompt.startswith('根据brief'):
                next(d for d in result['drafts'] if d['plan_id']=='P2')['content']=short
            if prompt.startswith('针对问题修复'):
                self.assertEqual('P2',p['plan']['plan_id']);self.assertEqual('duration',p['repair_mode'])
                self.assertEqual({'P1','P3'},{d['plan_id'] for d in p['locked_drafts']})
                r=p['editable_ranges'][-1]
                result={'patches':[{'range_id':r['id'],'before':r['before'],'after':r['before']+workflow.TEXT[len(short):]}],'change_summary':'只扩写原有情节'}
            return result
        self.hook(alter);outputs=self.service.generate(self.brief)
        self.assertEqual([0,1,0],[o['quality']['regeneration_count'] for o in outputs])
        self.assertTrue(all(o['content']==workflow.TEXT for o in outputs))
        self.assertEqual(1,sum(prompt.startswith('根据brief') for prompt,_ in self.calls))
        self.assertEqual(1,sum(prompt.startswith('针对问题修复') for prompt,_ in self.calls))
        audits=[p for prompt,p in self.calls if workflow.is_quality(prompt)]
        self.assertEqual([['P1','P2','P3'],['P2']],[p['review_plan_ids'] for p in audits])
        self.assertTrue(all(p['readonly'] for p in audits))

    def test_failed_one_after_two_repairs_saves_and_displays_the_other_two(self):
        def alter(prompt,p,result):
            if workflow.is_quality(prompt) and 'P2' in p['review_plan_ids']:
                next(d for d in result['drafts'] if d['plan_id']=='P2').update(passed=False,issues=['第二篇持续存在表达问题'])
            return result
        self.hook(alter);hub=self.fixture.hub;session=self.service.create_session();sid=session['session_id']
        config=self.service.update_config(sid,self.brief,session['config']['revision'])
        with patch.object(hub.runs.executor,'submit',side_effect=lambda fn,*args:fn(*args)):
            task=hub.runs.create(sid,'partial-locking',{'kind':'generate','config_revision':config['config']['revision']})
        self.assertEqual('done',task['status'],task)
        self.assertEqual(2,task['result']['draft_count']);self.assertTrue(task['result']['partial'])
        batch=hub.store.batch(sid,task['result']['batch_id'])
        self.assertEqual(['P1','P3'],[d['plan']['plan_id'] for d in batch['drafts']])
        self.assertEqual([1,3],[d['number'] for d in batch['drafts']])
        self.assertEqual(['老师到店1','老师到店3'],[d['name'] for d in batch['drafts']])
        self.assertEqual(['P2'],batch['generation_summary']['failed_plan_ids'])
        self.assertIn('持续存在',str(batch['generation_summary']['problems']))
        self.assertEqual(2,sum(prompt.startswith('针对问题修复') for prompt,_ in self.calls))
        self.assertEqual(3,sum(workflow.is_quality(prompt) for prompt,_ in self.calls))
        self.assertTrue(all(d['current_version']['content']==workflow.TEXT for d in batch['drafts']))

    def test_final_diversity_prefers_repaired_copy_and_protects_peers(self):
        batch_calls=[]
        def alter(prompt,p,result):
            if workflow.is_quality(prompt) and 'P2' in p['review_plan_ids'] and not p['brief'].get('generation_feedback'):
                next(d for d in result['drafts'] if d['plan_id']=='P2').update(passed=False,issues=['第二篇语句不自然'])
            if prompt.startswith('只读检查最终整批'):
                batch_calls.append(p)
                if len(batch_calls)==1:
                    return {'passed':False,'conflicts':[{'plan_ids':['P1','P2'],'reason':'两篇故事相同',
                        'quotes':{'P1':workflow.TEXT[:12],'P2':workflow.TEXT[:12]}}]}
            return result
        self.hook(alter);outputs=self.service.generate(self.brief)
        self.assertEqual([0,2,0],[o['quality']['regeneration_count'] for o in outputs])
        repairs=[p for prompt,p in self.calls if prompt.startswith('针对问题修复')]
        self.assertEqual(['P2','P2'],[p['plan']['plan_id'] for p in repairs])
        self.assertEqual('duplicate',repairs[-1]['repair_mode'])
        self.assertEqual(['P2'],batch_calls[0]['preferred_repair_ids'])
        self.assertEqual(workflow.TEXT,outputs[0]['content']);self.assertEqual(workflow.TEXT,outputs[2]['content'])

    def test_local_repair_keeps_all_other_sentences_exactly(self):
        def alter(prompt,p,result):
            if workflow.is_quality(prompt) and 'P2' in p['review_plan_ids'] and not p['brief'].get('generation_feedback'):
                next(d for d in result['drafts'] if d['plan_id']=='P2').update(passed=False,issues=['开头语句不自然'])
            if prompt.startswith('针对问题修复'):
                self.assertEqual('language',p['repair_mode']);self.assertEqual(1,len(p['editable_ranges']))
                r=p['editable_ranges'][0]
                result={'patches':[{'range_id':r['id'],'before':r['before'],'after':r['before'].replace('今天接待的是','今天来店里的是')}],'change_summary':'只改首句措辞'}
            return result
        self.hook(alter);outputs=self.service.generate(self.brief)
        self.assertEqual(workflow.TEXT.replace('今天接待的是','今天来店里的是'),outputs[1]['content'])
        self.assertEqual(workflow.TEXT,outputs[0]['content']);self.assertEqual(workflow.TEXT,outputs[2]['content'])

    def test_repair_cannot_write_outside_authorized_range(self):
        def alter(prompt,p,result):
            if workflow.is_quality(prompt) and 'P2' in p['review_plan_ids']:
                next(d for d in result['drafts'] if d['plan_id']=='P2').update(passed=False,issues=['开头不自然'])
            if prompt.startswith('针对问题修复'):
                return {'patches':[{'range_id':'R999','before':'不存在','after':'篡改结尾'}],'change_summary':'越界尝试'}
            return result
        self.hook(alter);outputs=self.service.generate(self.brief)
        self.assertEqual(['P1','P3'],[o['plan']['plan_id'] for o in outputs])
        self.assertIn('越界',str(outputs[0]['plan']['generation_summary']['problems']))

    def test_initial_generation_and_checks_share_exact_rule_contract(self):
        self.hook(lambda prompt,p,r:r);self.service.generate(self.brief)
        from app.creation.creation_rules import RULES
        prompts=[prompt for prompt,p in self.calls if prompt.startswith('根据brief') or workflow.is_quality(prompt)]
        self.assertEqual(2,len(prompts))
        self.assertTrue(all(RULES in prompt for prompt in prompts))
        budgets=[p['brief']['duration_budget'] for prompt,p in self.calls if prompt.startswith('根据brief') or workflow.is_quality(prompt)]
        self.assertTrue(all(b==duration_budget(50) for b in budgets))
        self.assertEqual((45,55,48,52),(budgets[0]['min_seconds'],budgets[0]['max_seconds'],budgets[0]['aim_min_seconds'],budgets[0]['aim_max_seconds']))

    def test_partial_results_survive_batch_audit_transport_failure(self):
        def alter(prompt,p,r):
            if workflow.is_quality(prompt) and 'P2' in p['review_plan_ids']:
                next(d for d in r['drafts'] if d['plan_id']=='P2').update(passed=False,issues=['第二篇问题'])
            if prompt.startswith('只读检查最终整批'):raise RuntimeError('差异复查连接中断')
            return r
        self.hook(alter);outputs=self.service.generate(self.brief)
        self.assertEqual(2,len(outputs));self.assertFalse(outputs[0]['quality']['batch_diversity_passed'])
        self.assertIn('连接中断',str(outputs[0]['plan']['generation_summary']['warnings']))

    def test_all_accepted_copies_survive_three_failed_batch_checks(self):
        def alter(prompt,p,r):
            if prompt.startswith('只读检查最终整批'):raise RuntimeError('差异复查连接中断')
            return r
        self.hook(alter);outputs=self.service.generate(self.brief)
        self.assertEqual(3,len(outputs))
        self.assertEqual(3,sum(prompt.startswith('只读检查最终整批') for prompt,_ in self.calls))
        self.assertEqual(1,sum(prompt.startswith('根据brief') for prompt,_ in self.calls))
        self.assertEqual(0,sum(prompt.startswith('针对问题修复') for prompt,_ in self.calls))
        self.assertTrue(all(o['quality']['regeneration_count']==0 for o in outputs))
        self.assertFalse(outputs[0]['quality']['batch_diversity_passed'])

    def test_model_length_rejection_still_selects_duration_only_repair(self):
        from app.creation.draft_batch import repair_mode
        normalized=self.service.parse_brief(self.brief)
        review=json.loads(self.model.chat([{'role':'system','content':self.service.prompts['quality']},
            {'role':'user','content':json.dumps({'brief':normalized,'plans':[{'plan_id':'P1'}]})}]))['drafts'][0]
        review.update(content=workflow.TEXT[:100],passed=False,issues=['字数不足，时长偏短'])
        review['checks']['delivery'].update(passed=False,issues=['时长不足'])
        self.assertEqual('duration',repair_mode(review,normalized,review['content']))
        review['editorial_checks']['focus'].update(passed=False,reason='职业背景挤占选衣故事')
        self.assertEqual('logic',repair_mode(review,normalized,review['content']))


class DurationTests(unittest.TestCase):
    def test_tier_boundaries(self):
        for seconds,tolerance in [(10,3),(30,3),(31,5),(50,5),(60,5),(61,8),(70,8),(120,8),(121,9.68),(180,14.4)]:
            with self.subTest(seconds=seconds):
                budget=duration_budget(seconds)
                self.assertAlmostEqual(tolerance,budget['tolerance_seconds'])
                self.assertEqual(round(seconds*CHARS_PER_SECOND),budget['target_chars'])

    def test_duration_validator_uses_tiers_and_excludes_punctuation(self):
        for target in (30,31,50,60,61,70,120,121,180):
            budget=duration_budget(target)
            for count,valid in [(budget['min_chars'],True),(budget['max_chars'],True),
                (budget['min_chars']-2,False),(budget['max_chars']+2,False)]:
                with self.subTest(target=target,count=count):
                    content='衣'*count+'，。！？ \n'*40
                    normalized={'request':{'duration_seconds':target},'writing_contract':{'conditions':[]}}
                    messages=quality_problems({'content':content},normalized,content)
                    self.assertEqual(not valid,any(p.startswith('成稿约') for p in messages))
                    self.assertEqual(round(count/CHARS_PER_SECOND,1),estimate_speech(content))

    def test_invalid_batch_quotes_cannot_unlock_good_drafts(self):
        drafts=[{'plan_id':'P1','content':'第一篇正文'},{'plan_id':'P2','content':'第二篇正文'}]
        with self.assertRaisesRegex(ValueError,'正文依据'):
            batch_problems({'passed':False,'conflicts':[{'plan_ids':['P1','P2'],'reason':'重复','quotes':{'P1':'不存在','P2':'第二篇'}}]},drafts,{'P2'})
