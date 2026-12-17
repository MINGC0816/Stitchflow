"""Creative writing accepts direction-only briefs, without true-story gates."""
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from app.legacy.common_creative import CommonCreative, check_story_references, delivery_problems, duration_budget, review_story_drafts
from app.legacy.content_catalog import validate_brief
from app.legacy.content_references import bind_story_references, copied_reference_span, matching_selling_points
from app.creation.creative_engine import follows_strategy
from app.legacy.story_narration import direct_speech, narration_policy, narration_problems, source_narration
from app.creation.content_workbench import LegacyContentWorkbench as ContentWorkbench
from tests import test_analysis_templates as base
from tests.narrative_acceptance import prepare_fixtures


class CommonCreationGuardsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.context=base.AnalysisTemplatesTests();cls.context.setUp()
        cls.hub=ContentWorkbench(cls.context.registry,cls.context.model,Path(cls.context.folder.name)/'creative.db')
        cls.fixtures=prepare_fixtures(SimpleNamespace(TEMPLATES=cls.context.registry,CONTENT=cls.hub))

    @classmethod
    def tearDownClass(cls):
        cls.hub.library.executor.shutdown(wait=True);cls.hub.runs.executor.shutdown(wait=True)
        cls.context.tearDown()

    def setUp(self):
        self.service=CommonCreative(self.hub.store,self.hub.library,self.hub.catalog,self.context.model)

    def test_empty_or_placeholder_material_can_create_customer_story(self):
        for material in ['', '无']:
            brief={'product_description':material,'duration_seconds':50,'content_type':'顾客故事',
                   'directions':{'opening':['顾客评价'],'trust':['主动好评']}}
            parsed={'facts':[],'signals':[],'exclusions':[],
                    'readiness':{'ready':False,'issues':[{'field':'product_description','message':'旧的错误检查','suggestion':'补真实故事'}]}}
            with self.subTest(material=material),patch('app.legacy.common_creative.call_json',return_value=parsed):
                self.assertEqual(material,validate_brief(brief,self.hub.catalog.snapshot())['product_description'])
                preview=self.service.preview(brief)
                self.assertTrue(preview['normalized']['readiness']['ready'])
                self.assertEqual([],preview['normalized']['readiness']['issues'])
                self.assertIn(self.fixtures['cards']['B']['strategy_id'],[c['strategy_id'] for c in preview['retrieval']['strategies']])
                self.assertNotIn(self.fixtures['cards']['F']['strategy_id'],[c['strategy_id'] for c in preview['retrieval']['strategies']])

    def test_missing_sale_or_price_can_be_conceived_by_model(self):
        for directions,alias in [({'opening':['成交结果'],'trust':['多件购买']},'C'),
                                 ({'contrast':['价格反差']},'D')]:
            brief={'product_description':'无','duration_seconds':150,'content_type':'顾客故事','directions':directions}
            with self.subTest(alias=alias),patch('app.legacy.common_creative.call_json',return_value={'facts':[],'signals':[],'exclusions':[],'readiness':{'ready':True,'issues':[]}}):
                preview=self.service.preview(brief)
                self.assertIn(self.fixtures['cards'][alias]['strategy_id'],[c['strategy_id'] for c in preview['retrieval']['strategies']])

    def test_banned_opening_still_respected(self):
        brief={'product_description':'','duration_seconds':50,'content_type':'顾客故事',
               'directions':{'opening':['购物痛点']},'extra_requirements':'不要购物痛点开头'}
        parsed={'facts':[],'signals':[],'exclusions':[{'field':'opening','value':'购物痛点','evidence':'不要购物痛点开头'}],
                'readiness':{'ready':True,'issues':[]}}
        with patch('app.legacy.common_creative.call_json',return_value=parsed):
            self.assertEqual('opening',self.service.preview(brief)['normalized']['conflicts'][0]['field'])

    def test_internal_explanations_are_not_natural_copy(self):
        self.assertTrue(delivery_problems('素材没有提供评价。不能据此推断成交。我们不替她回答。'))
        self.assertEqual([],delivery_problems('她试了灰色针织衫，笑着说这套上班穿省心，最后带走了三件。'))

    def test_duration_follows_user_choice(self):
        self.assertEqual(40,duration_budget(50)['min_seconds'])
        self.assertEqual(120,duration_budget(150)['min_seconds'])

    def test_direction_only_story_can_recall_existing_verified_passages(self):
        brief = {'product_description':'无','duration_seconds':50,
                 'directions':{'goal':['突出品质']}}
        parsed = {'facts':[],'signals':[],'exclusions':[],'readiness':{'ready':True,'issues':[]}}
        with patch('app.legacy.common_creative.call_json',return_value=parsed):
            result = self.service.preview(brief)['retrieval']
        self.assertEqual('顾客故事', result['content_type'])
        self.assertTrue(result['writing_references'])
        originals = {case['source_id']:case['content'] for case in result['cases']}
        self.assertTrue(all(ref['quote'] in originals[ref['source_id']] for ref in result['writing_references']))

    def test_story_selling_aliases_keep_layering_as_distinct_evidence(self):
        choices = ['显高级', '层次感']
        self.assertEqual({'显高级'}, matching_selling_points(choices, ['高级感']))
        self.assertEqual({'层次感'}, matching_selling_points(choices, [], '深浅叠穿'))

    def test_story_reference_binding_and_quality_require_verbatim_evidence(self):
        original = {'reference_id':'K:1','quote':'进门先把两个衣架并到一处','technique':'用动作开场'}
        plan = {'writing_references':[{'reference_id':'K:1','application':'开头用整理袖口的动作引出故事'}]}
        bind_story_references([plan], [original])
        self.assertEqual(original['quote'], plan['writing_references'][0]['quote'])
        review = {'content':'她进来还在卷袖口。','reference_checks':[{'reference_id':'K:1','draft_quote':'进门先把两个衣架并到一处'}]}
        with self.assertRaisesRegex(ValueError, '成稿中的落点'):
            check_story_references(plan, review)
        review['reference_checks'][0]['draft_quote'] = review['content']
        self.assertEqual(review['reference_checks'], check_story_references(plan, review))

    def test_story_writer_and_editor_receive_the_selected_complete_reference(self):
        brief = {'product_description':'无','duration_seconds':15,'content_type':'顾客故事',
                 'directions':{},'extra_requirements':''}
        normalized = {'request':brief,'facts':[],'signals':{},'exclusions':{},'conflicts':[]}
        source = {'source_id':'K','title':'口播原文#标签','content':'姐姐来店里了。\n她上次选过一套。\n这回带着朋友来。','signals':{}}
        excerpt = {'reference_id':'K:2','source_id':'K','quote':'她上次选过一套。'}
        plan = {'plan_id':'P1','name':'新稿','strategy_id':None,'creative_angle':'朋友到店',
                'writing_references':[{'reference_id':'K:2','application':'用已有穿着感受衔接本次来店'}]}
        text = '今天我给一位回头客挑外套。她说上次那件通勤一直在穿，这回想选件浅色的。帮她搭了两套，她选了平时上班也能穿的那件，回去还想搭着原来的衣服一起穿。'
        draft = {'plan_id':'P1','content':text}
        review = {**draft,'passed':True,'issues':[],'reference_checks':[{'reference_id':'K:2','draft_quote':'她说上次那件通勤一直在穿'}],
                  'checks':{key:{'passed':True,'issues':[]} for key in ('facts','delivery')}}
        retrieval = {'content_type':'顾客故事','writing_references':[excerpt],
                     'cases':[source],'strategies':[]}
        with patch.object(self.service,'parse_brief',return_value=normalized), \
             patch.object(self.service,'recall',return_value=retrieval), \
             patch('app.legacy.common_creative.create_plans',return_value=[plan]) as planner, \
             patch('app.legacy.common_creative.generate_drafts',return_value=[draft]) as writer, \
             patch('app.legacy.common_creative.quality_review',return_value=[review]) as editor:
            outputs = self.service.generate(brief,count=1)
        self.assertEqual(source['content'],planner.call_args.args[2]['knowledge_cases'][0]['content'])
        self.assertEqual(source['content'],writer.call_args.args[3][0]['style_reference']['content'])
        self.assertEqual(source['content'],editor.call_args.args[3][0]['style_reference']['content'])
        self.assertEqual('K',outputs[0]['plan']['style_reference']['source_id'])

    def test_story_can_omit_an_optional_ending_but_not_its_proof(self):
        flow = [{'function':'现场体验'},{'function':'价值升华','required':False}]
        self.assertTrue(follows_strategy(['【现场体验】用动作呈现搭配后的变化'], flow))
        self.assertFalse(follows_strategy(['【价值升华】讲门店理念'], flow))

    def test_reference_copy_guard_ignores_punctuation_but_allows_user_text(self):
        original = '到家行李还没收拾完，说大降温先拿几件应急的。'
        copy = '到家行李还没收拾完，\n说大降温先拿几件应急的！'
        self.assertTrue(copied_reference_span(copy, [original]))
        self.assertTrue(copied_reference_span('今儿的版型是真的能打！', ['今儿的版型是真的能打。']))
        self.assertIsNone(copied_reference_span(copy, [original], user_text=original))
        self.assertIsNone(copied_reference_span('她拎着包先去了店里，说楼下风太大了。', [original]))

    def test_story_review_rewrites_only_the_draft_that_copied_reference(self):
        original = '到家行李还没收拾完，说大降温先拿几件应急的。'
        brief = {'request':{'product_description':'无','extra_requirements':''}}
        plans = [{'plan_id':'P1'}, {'plan_id':'P2'}]
        drafts = [{'plan_id':'P1','content':original}, {'plan_id':'P2','content':'原本就用了另一个动作开场。'}]
        rewritten = {'plan_id':'P1','content':'她拎着包先去了店里，说楼下风太大了。'}
        with patch('app.legacy.common_creative.quality_review',side_effect=[drafts,[rewritten]]) as review:
            final = review_story_drafts(None, '', brief, plans, drafts, [original])
        self.assertEqual([rewritten,drafts[1]],final)
        self.assertEqual([plans[0]],review.call_args.args[3])

    def test_story_defaults_to_store_narration_and_rejects_invented_quotes(self):
        policy = narration_policy('')
        narrative = '今天我接待了一位回头客。她说上班走动多，想找件抬手方便的外套。'
        self.assertEqual([], narration_problems(narrative, policy))
        script = '“我想要轻松一点的。”她看着衣架。我给她拿了一件外套，她说：“这个不扯。”'
        self.assertEqual(['我想要轻松一点的。', '这个不扯。'], direct_speech(script))
        self.assertEqual(1, len(narration_problems(script, policy)))
        self.assertTrue(narration_problems('一位顾客来了，她试过外套就离开了。', policy))
        self.assertFalse(source_narration('顾客：我想要轻一点的。')['uses_store_voice'])
        self.assertFalse(direct_speech('我拿了一件「老钱风」外套给她试。'))

    def test_story_can_keep_supplied_quotes_and_explicit_user_formats(self):
        quote = '袖子抬得起来。'
        content = '我让她抬手试试，她只说一句：“'+quote+'”'
        self.assertEqual([], narration_problems(content, narration_policy(''), quote))
        self.assertEqual([], narration_problems('她走进店里说：“我要试外套。”', narration_policy('用第三人称，加入一段对话')))
        self.assertEqual(narration_policy(''), narration_policy('不要写成对话，不用第三人称'))

    def test_model_approval_does_not_bypass_story_narration_check(self):
        brief = {'request':{'product_description':'无','extra_requirements':''},'story_narration':narration_policy('')}
        plan = {'plan_id':'P1'}
        wrong = {'plan_id':'P1','content':'“我要试外套。”她进了店。'}
        right = {'plan_id':'P1','content':'我在店里整理外套时，正好碰见她进来想挑一件。'}
        with patch('app.legacy.common_creative.quality_review', side_effect=[[wrong],[right]]) as review:
            self.assertEqual([right], review_story_drafts(None, '', brief, [plan], [wrong], []))
        self.assertEqual(2, review.call_count)
        self.assertEqual(2, len(review.call_args.args[4][0]['editorial_notes']))


if __name__=='__main__':unittest.main()
