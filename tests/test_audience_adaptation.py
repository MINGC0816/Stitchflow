"""Sparse references must not narrow the brief or bypass the editorial audit."""
import copy
import json
from app.creation.audience_retrieval import retrieve
from app.analysis.audience_schema import empty_person
from tests import test_audience_workflow as workflow
from app.shared.llm_settings import StructuredOutputUnsupported
from app.creation.creative_engine import call_json, CreativeValidationError


class AdaptationTests(workflow.AudienceTests):
    def case(self,identifier,**values):
        signals=values.pop('signals',{})
        kind=values.pop('kind','顾客接待分享')
        return {'source_id':identifier,'title':identifier,'content':'今天老师来选衣服，试完满意带走。',
                'content_types':[kind],'signals':signals,
                'audience_profiles':[{'roles':['主要穿衣人'],'fields':{**empty_person(),**values}}]}

    def brief(self):
        return {'duration_seconds':50,'directions':{'occupation':['教师'],'body_traits':['高个子','偏瘦'],
                'wearing_need':['好搭省心'],'focus':['审美','性价比','搭配','服务']}}

    def test_sparse_recall_keeps_every_writing_requirement(self):
        normalized=self.hub.creative.parse_brief(self.brief());before=copy.deepcopy(normalized)
        result=retrieve(normalized,[self.case('teacher',occupation='教师')])
        self.assertEqual(before,normalized)
        self.assertEqual('部分人群匹配',result['trace'][0]['match_level'])
        changes=result['trace'][0]['required_changes']
        self.assertEqual({'高个子','偏瘦'},{c['value'] for c in changes if c['field']=='body_traits'})
        self.assertEqual(self.brief()['directions']['focus'],normalized['writing_contract']['focus_options'])
        self.assertEqual(9,len(normalized['writing_contract']['conditions']))

    def test_complete_partial_need_story_type_then_cross_type(self):
        normalized=self.hub.creative.parse_brief(self.brief())
        rows=[self.case('other_type',occupation='教师',body_traits=['高个子','偏瘦'],kind='商品穿搭介绍'),
              self.case('type_only'),self.case('story',signals={'focus':['审美']}),
              self.case('needs',signals={'wearing_need':['好搭省心']}),
              self.case('partial',occupation='教师'),
              self.case('full',occupation='教师',body_traits=['高个子','偏瘦'])]
        result=retrieve(normalized,rows)
        self.assertEqual(['full','partial','needs'],[r['source_id'] for r in result['cases']])
        self.assertEqual([0,1,2],[next(t['match_tier'] for t in result['trace'] if t['source_id']==r['source_id']) for r in result['cases']])
        self.assertEqual('demand_reference',next(t['reference_scope'] for t in result['trace'] if t['source_id']=='needs'))

    def test_excluded_reference_content_is_adapted_not_a_hard_filter(self):
        normalized=self.hub.creative.parse_brief(self.brief());normalized['exclusions']={'visit_source':['直播']}
        result=retrieve(normalized,[self.case('only',occupation='教师',signals={'visit_source':['直播']})])
        self.assertEqual(1,len(result['cases']))
        self.assertEqual({'visit_source':['直播']},result['trace'][0]['excluded_reference_values'])

    def test_cross_type_is_only_used_after_same_type_and_limited_to_expression(self):
        normalized=self.hub.creative.parse_brief(self.brief())
        rows=[self.case('cross',kind='商品穿搭介绍'),self.case('same')]
        self.assertEqual([],retrieve(normalized,rows,limit=1)['cases'])
        self.assertEqual('same',retrieve(normalized,rows,limit=1)['style_cases'][0]['source_id'])
        result=retrieve(normalized,rows[:1]);self.assertEqual('expression_only',result['trace'][0]['reference_scope'])

    def test_selected_reference_is_included_outside_rerank_shortlist(self):
        normalized=self.hub.creative.parse_brief(self.brief());normalized['request']['reference_source_id']='chosen'
        rows=[self.case('teacher'+str(i),occupation='教师') for i in range(14)]+[self.case('chosen',kind='商品穿搭介绍')]
        result=retrieve(normalized,rows,llm=self.model,prompt='从完整原文')
        self.assertEqual('chosen',result['cases'][0]['source_id'])
        self.assertTrue(next(t for t in result['trace'] if t['source_id']=='chosen').get('reason'))

    def test_clothing_style_and_category_are_needs_not_tone(self):
        fields={f['key']:f for f in self.hub.catalog.snapshot()['fields']}
        self.assertEqual('wearing',fields['clothing_style']['policy']['match_group'])
        self.assertEqual('wearing',fields['category']['policy']['match_group'])
        self.assertEqual('表达重点',fields['focus']['policy']['role'])

    def test_creation_only_condition_still_requires_audit(self):
        snapshot=self.hub.catalog.snapshot()
        next(f for f in snapshot['fields'] if f['key']=='body_traits')['uses']=['analysis','creation']
        with self.hub.creative.use_catalog(snapshot):normalized=self.hub.creative.parse_brief(self.brief())
        result=retrieve(normalized,[self.case('teacher',occupation='教师')])
        self.assertEqual({'occupation':['教师']},result['audience_conditions'])
        self.assertEqual({'高个子','偏瘦'},{c['value'] for c in result['trace'][0]['required_changes'] if c['field']=='body_traits'})

    def audited_output(self):
        self.seed()
        output=self.hub.creative.generate({'duration_seconds':50,'directions':{'occupation':['教师']}})[0]
        return output,{'content':output['content'],**output['quality']}

    def test_audit_retains_coverage_and_concrete_editorial_judgments(self):
        output,review=self.audited_output()
        self.assertEqual(2,len(review['requirement_checks']))
        self.assertEqual({'narration','focus','reference','batch'},set(review['editorial_checks']))
        self.assertEqual('direct_writing_v1',output['plan']['workflow']);self.assertIn('reference_fit',output['plan'])

    def test_audit_cannot_omit_a_condition_or_invent_a_quote(self):
        output,review=self.audited_output();normalized=output['plan']['normalized']
        missing=copy.deepcopy(review);missing['requirement_checks'].pop()
        with self.assertRaisesRegex(ValueError,'遗漏'):self.hub.creative._require_quality(missing,normalized,output['content'])
        fake=copy.deepcopy(review);fake['requirement_checks'][0]['evidence']='成稿中并不存在的依据'
        with self.assertRaisesRegex(ValueError,'依据'):self.hub.creative._require_quality(fake,normalized,output['content'])

    def test_editorial_failure_cannot_pass_with_generic_quality_flags(self):
        output,review=self.audited_output();review['editorial_checks']['narration']['passed']=False
        with self.assertRaisesRegex(ValueError,'表达检查'):self.hub.creative._require_quality(review,output['plan']['normalized'],output['content'])

    def test_editorial_edits_must_refer_to_real_initial_and_final_text(self):
        output,review=self.audited_output()
        review['edits']=[{'before':'聊起来才知道她很高','after':'她个子高挑','reason':'把外形观察与交谈信息分开'}]
        with self.assertRaisesRegex(ValueError,'修改记录'):self.hub.creative._require_quality(review,output['plan']['normalized'],output['content'])

    def test_each_review_sees_the_batch_but_returns_one_audited_draft(self):
        self.seed();calls=[];original=self.model.chat
        def record(messages,**kwargs):
            if messages[0]['content'].startswith('作为口播编辑'):
                calls.append(json.loads(messages[1]['content']))
            return original(messages,**kwargs)
        self.model.chat=record
        self.hub.creative.generate({'duration_seconds':50,'directions':{'occupation':['教师']}})
        self.assertEqual(3,len(calls))
        self.assertTrue(all(len(call['drafts'])==3 and len(call['plans'])==3 for call in calls))
        self.assertEqual([['P1'],['P2'],['P3']],[call['review_plan_ids'] for call in calls])

    def test_audience_calls_request_json_mode_with_explicit_unsupported_fallback(self):
        # JSON mode remains available to compatible adapters, but is not enabled
        # by default for the current audience gateway.
        self.hub.creative.structured_json=True
        calls=[]
        def chat(messages,**kwargs):
            calls.append(kwargs)
            if 'response_format' in kwargs:raise StructuredOutputUnsupported('not supported')
            return '{}'
        self.model.chat=chat
        self.assertEqual('{}',self.hub.runs.creative_chat(self.hub.creative.prompts['quality'],[],500))
        self.assertEqual({'type':'json_object'},calls[0]['response_format'])
        self.assertNotIn('response_format',calls[1]);self.assertEqual(2,len(calls))

    def test_invalid_json_is_recorded_for_diagnosis_without_being_accepted(self):
        class InvalidModel:
            def __init__(self):self.notes=[]
            def chat(self,*args,**kwargs):return '{"drafts": [broken]}'
            def note(self,stage,payload):self.notes.append((stage,payload))
        model=InvalidModel()
        with self.assertRaises(CreativeValidationError):call_json(model,'prompt',{},100)
        self.assertEqual('model_validation',model.notes[0][0])
        self.assertIn('broken',model.notes[0][1]['raw_output'])

    def test_audience_repairs_json_once_without_weakening_content_validation(self):
        class RepairModel:
            repair_json=True
            def __init__(self,second):self.calls=[];self.second=second
            def chat(self,messages,**kwargs):
                self.calls.append(messages)
                return self.second if len(self.calls)>1 else '{"drafts": [broken]}'
        model=RepairModel('{"drafts":[]}')
        self.assertEqual({'drafts':[]},call_json(model,'prompt',{},100))
        self.assertEqual(2,len(model.calls));self.assertEqual('assistant',model.calls[1][-2]['role'])
        invalid=RepairModel('{still broken}')
        with self.assertRaises(CreativeValidationError):call_json(invalid,'prompt',{},100)
        self.assertEqual(2,len(invalid.calls))


for name in list(vars(workflow.AudienceTests)):
    if name.startswith('test_') and name not in AdaptationTests.__dict__:
        setattr(AdaptationTests,name,None)
