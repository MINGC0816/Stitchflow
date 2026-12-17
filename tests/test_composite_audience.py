"""Composite audience conditions must survive form storage and same-person recall."""
import copy
from tests import test_audience_workflow as workflow
from app.analysis.audience_schema import empty_person
from app.creation.audience_retrieval import retrieve


class CompositeAudienceTests(workflow.AudienceTests):
    def case(self,identifier,profiles):
        signals={key:list(dict.fromkeys(v for p in profiles for v in (p[key] if isinstance(p.get(key),list) else [p[key]] if p.get(key) else []))) for key in empty_person()}
        return {'source_id':identifier,'title':identifier,'content':'一位姐姐到店选衣服。','content_types':['顾客接待分享'],
            'signals':signals,'audience_profiles':[{'roles':['主要穿衣人'],'fields':p} for p in profiles]}

    def brief(self,**extra):
        return {'directions':{'occupation':['教师'],'age_band':['40—49岁'],
            'body_traits':['偏瘦','小个子'],'life_state':['工作忙碌']},**extra}

    def person(self,**values):return {**empty_person(),**values}

    def test_profile_is_composed_without_a_single_anchor(self):
        normalized=self.hub.creative.parse_brief(self.brief())
        self.assertIsNone(normalized['request']['primary_audience'])
        self.assertIsNone(normalized['inferred_primary'])
        self.assertEqual(self.brief()['directions'],normalized['audience_conditions'])

    def test_full_profile_ranks_above_partial_people(self):
        target=self.person(occupation='教师',age_band='40—49岁',body_traits=['偏瘦','小个子'],life_state=['工作忙碌'])
        teacher=self.person(occupation='教师')
        body=self.person(body_traits=['偏瘦','小个子'])
        rows=[self.case('body',[body]),self.case('teacher',[teacher]),self.case('full',[target])]
        result=retrieve(self.hub.creative.parse_brief(self.brief()),rows)
        self.assertEqual('full',result['cases'][0]['source_id'])
        self.assertEqual(1,result['exact_audience_count'])
        partial=next(t for t in result['trace'] if t['source_id']=='teacher')
        self.assertFalse(partial['audience_complete']);self.assertTrue(partial['adaptation_required'])
        self.assertEqual(['偏瘦','小个子'],partial['missing_audience_conditions']['body_traits'])

    def test_traits_from_two_recipients_cannot_form_one_match(self):
        teacher=self.person(occupation='教师',age_band='40—49岁',life_state=['工作忙碌'])
        companion=self.person(body_traits=['偏瘦','小个子'])
        result=retrieve(self.hub.creative.parse_brief(self.brief()),[self.case('split',[teacher,companion])])
        self.assertEqual(0,result['exact_audience_count'])
        self.assertFalse(result['trace'][0]['audience_complete'])

    def test_multi_select_body_requires_all_selected_traits(self):
        person=self.person(occupation='教师',age_band='40—49岁',body_traits=['偏瘦'],life_state=['工作忙碌'])
        result=retrieve(self.hub.creative.parse_brief(self.brief()),[self.case('partial',[person])])
        self.assertEqual(['小个子'],result['trace'][0]['missing_audience_conditions']['body_traits'])

    def test_old_body_anchor_no_longer_overrides_other_dimensions(self):
        brief=self.brief(primary_audience={'field':'body_traits','value':'偏瘦'})
        self.assertEqual(['偏瘦','小个子'],self.hub.creative.parse_brief(brief)['audience_conditions']['body_traits'])
        partial=self.person(body_traits=['偏瘦'])
        teacher=self.person(occupation='教师',age_band='40—49岁',life_state=['工作忙碌'])
        result=retrieve(self.hub.creative.parse_brief(brief),[self.case('body_only',[partial]),self.case('teacher',[teacher])])
        self.assertEqual('teacher',result['cases'][0]['source_id'])

    def test_combined_selection_persists_with_descriptive_title(self):
        session=self.hub.creative.create_session()
        result=self.hub.creative.update_config(session['session_id'],self.brief(),session['config']['revision'])
        saved=self.hub.store.session(session['session_id'])
        self.assertEqual(self.brief()['directions'],saved['config']['values']['directions'])
        self.assertIn('教师',result['title']);self.assertIn('偏瘦',result['title'])


for name in list(vars(workflow.AudienceTests)):
    if name.startswith('test_') and name not in CompositeAudienceTests.__dict__:
        setattr(CompositeAudienceTests,name,None)
