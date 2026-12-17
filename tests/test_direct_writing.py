import copy
import json
import unittest
from unittest.mock import patch

from tests import test_audience_workflow as workflow


class DirectWritingTests(unittest.TestCase):
    def setUp(self):
        self.fixture=workflow.AudienceTests();self.fixture.setUp();self.fixture.seed()
        self.service=self.fixture.hub.creative;self.model=self.fixture.model
        self.brief={'duration_seconds':50,'directions':{'occupation':['教师']}}

    def tearDown(self):self.fixture.tearDown()

    def record(self,alter=lambda prompt,p,result:result):
        self.calls=[];original=self.model.chat
        def chat(messages,**kwargs):
            prompt=messages[0]['content'];p=json.loads(messages[1]['content'])
            self.calls.append((prompt,copy.deepcopy(p)))
            return json.dumps(alter(prompt,p,json.loads(original(messages,**kwargs))),ensure_ascii=False)
        self.model.chat=chat

    def test_three_drafts_need_one_writing_three_reviews_one_diversity_call(self):
        self.record()
        with patch.object(self.service,'prepare_story_plans',side_effect=AssertionError('deprecated gate called')):
            outputs=self.service.generate(self.brief)
        self.assertEqual(3,len(outputs))
        stages=[prompt for prompt,p in self.calls if prompt.startswith(('根据brief','作为口播编辑','只读检查最终整批','为女装门店','检查创作构思'))]
        self.assertEqual(5,len(stages))
        self.assertEqual(1,sum(p.startswith('根据brief') for p in stages))
        self.assertFalse(any(p.startswith(('为女装门店','检查创作构思')) for p in stages))
        self.assertTrue(all(o['plan']['planning_history']==[] for o in outputs))
        generation=next(p for prompt,p in self.calls if prompt.startswith('根据brief'))
        self.assertTrue(all('logic_outline' not in p and 'story_core' not in p for p in generation['plans']))

    def test_missing_display_metadata_does_not_reject_copy(self):
        def alter(prompt,p,result):
            if prompt.startswith('根据brief'):
                for value in result['drafts']:
                    for key in ('name','creative_angle','reference_source_ids'):value.pop(key,None)
            return result
        self.record(alter);outputs=self.service.generate(self.brief)
        self.assertEqual(3,len(outputs));self.assertEqual('文案 01',outputs[0]['name'])
        self.assertTrue(outputs[0]['plan']['writing_references'])

    def test_real_logic_defect_still_blocks_and_repairs_only_that_draft(self):
        def alter(prompt,p,result):
            if prompt.startswith('作为口播编辑') and not p.get('readonly') and p['review_plan_ids']==['P2']:
                result['drafts'][0]['logic_findings']=[{'quote':workflow.TEXT[:12],
                    'problem':'前后人物经历矛盾','suggestion':'统一同一人物的经历','action':'replace'}]
            return result
        self.record(alter);outputs=self.service.generate(self.brief)
        self.assertEqual([0,1,0],[o['quality']['regeneration_count'] for o in outputs])
        repair=next(p for prompt,p in self.calls if prompt.startswith('针对问题修复'))
        self.assertEqual('logic',repair['repair_mode']);self.assertIn('经历矛盾',str(repair['problems']))
        self.assertEqual({'P1','P3'},{d['plan_id'] for d in repair['locked_drafts']})

    def test_continuation_passes_source_and_recent_copy_without_planning(self):
        self.record();self.service.llm.previous_story_plans=lambda:[{'name':'此前稿件','creative_angle':'复购故事'}]
        reference={'content':'上一稿的正文'}
        self.service.generate(self.brief,count=1,reference=reference)
        generation=next(p for prompt,p in self.calls if prompt.startswith('根据brief'))
        self.assertEqual(reference,generation['brief']['writing_context']['reference_draft'])
        self.assertEqual('此前稿件',generation['brief']['writing_context']['previous_drafts'][0]['name'])

    def test_metadata_cannot_point_at_unprovided_sources(self):
        def alter(prompt,p,result):
            if prompt.startswith('根据brief'):result['drafts'][0]['reference_source_ids']=['invented']
            return result
        self.record(alter);outputs=self.service.generate(self.brief)
        self.assertNotIn('invented',outputs[0]['plan']['reference_source_ids'])


class ReferenceDistributionTests(unittest.TestCase):
    def slots(self,content_scores,style_scores=(),*,count=3,specified=None):
        from app.creation.direct_writing import writing_slots
        rows=[];fits={}
        for kind,scores in [('c',content_scores),('s',style_scores)]:
            for i,score in enumerate(scores):
                sid=f'{kind}{i}'
                rows.append({'source_id':sid,'title':sid,'author':'',
                             'content':chr(0x4e00+len(rows))*30})
                fits[sid]={'reference_scope':'demand_reference' if kind=='c' else 'expression_only',
                           'semantic_evidence':{'score':score} if score is not None else None}
        context={'cases':[r for r in rows if r['source_id'].startswith('c')],
                 'style_cases':[r for r in rows if r['source_id'].startswith('s')]}
        normalized={'request':{'reference_source_id':specified},'writing_contract':{'focus_options':[]}}
        return writing_slots(normalized,context,fits,count)

    def assert_disjoint(self,slots,except_ids=()):
        seen=set()
        for slot in slots:
            ids=set(slot['reference_source_ids'])-set(except_ids)
            self.assertFalse(seen & ids)
            seen.update(ids)

    def test_no_common_core_even_for_the_highest_scoring_source(self):
        slots=self.slots([96,94,88,82,80],[89,84,79,None,None])
        self.assert_disjoint(slots)
        self.assertTrue(all(len(p['reference_source_ids'])==3 for p in slots))
        self.assertEqual(1,sum('c0' in p['reference_source_ids'] for p in slots))
        self.assertEqual(3,len({p['reference_source_ids'][0] for p in slots}))
        self.assertTrue(all(any(r['reference_fit']['reference_scope']=='demand_reference'
                                for r in p['reference_sources']) for p in slots))

    def test_content_is_dealt_fairly_before_supplementary_references(self):
        slots=self.slots([98,96,94,92,90,88,86,84,82],[90,88,86])
        self.assert_disjoint(slots)
        self.assertTrue(all(len(p['reference_source_ids'])==4 for p in slots))
        self.assertTrue(all(sum(s.startswith('c') for s in p['reference_source_ids'])==3 for p in slots))
        self.assertEqual(['c0','c1','c2'],[p['reference_source_ids'][0] for p in slots])

    def test_sparse_pool_is_not_repeated_to_fill_reference_count(self):
        slots=self.slots([95],[90])
        self.assert_disjoint(slots)
        self.assertEqual(2,sum(len(p['reference_sources']) for p in slots))
        style_only=self.slots([],[90,85])
        self.assert_disjoint(style_only)
        self.assertEqual(2,sum(len(p['reference_sources']) for p in style_only))

    def test_only_explicit_user_reference_may_be_shared(self):
        slots=self.slots([96,94,88,82],[89,None],specified='s1')
        self.assert_disjoint(slots,except_ids={'s1'})
        for slot in slots:
            self.assertIn('s1',slot['reference_source_ids'])
            ref=next(r for r in slot['reference_sources'] if r['source_id']=='s1')
            self.assertEqual('expression_only',ref['reference_fit']['reference_scope'])

    def test_single_draft_retains_five_references(self):
        slot=self.slots([96,94,88,82,80],[89,84],count=1)[0]
        self.assertEqual(5,len(slot['reference_source_ids']))
        self.assertEqual(4,sum(s.startswith('c') for s in slot['reference_source_ids']))

    def test_fallback_expression_does_not_outrank_scored_examples(self):
        slots=self.slots([96,94,88,82],[89,84,79,None,None],count=1)
        self.assertTrue(all(not {'s3','s4'}.intersection(p['reference_source_ids']) for p in slots))


class ExpandedRecallTests(unittest.TestCase):
    def test_multi_draft_recall_keeps_more_than_six_grounded_content_sources(self):
        from app.creation.open_retrieval import select_references
        rows=[{'source_id':f'R{i}','content':f'实际顾客选衣经历原文{i}',
               'signals':{},'content_types':[]} for i in range(21)]
        def evidence(row):
            return {'source_id':row['source_id'],'quote':row['content'],
                    'reason':'具体选衣经历参考','score':90}
        response={'content':[evidence(r) for r in rows[:12]],
                  'expression':[evidence(r) for r in rows[12:]]}
        normalized={'request':{},'writing_contract':{'conditions':[]},'field_catalog':{'fields':[]}}
        trace=[{'source_id':r['source_id']} for r in rows]
        with patch('app.creation.open_retrieval.call_json',return_value=response) as call:
            content,style,status=select_references(normalized,rows,trace,object(),'召回提示',{},9)
        self.assertEqual('semantic',status)
        self.assertEqual(9,len(content));self.assertEqual(9,len(style))
        self.assertEqual(1,call.call_count)
        self.assertFalse({r['source_id'] for r in content}&{r['source_id'] for r in style})
