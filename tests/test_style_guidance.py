import copy
import unittest
from tests import test_direct_writing as direct
from app.creation.creative_quality import quality_problems


class StyleTests(direct.DirectWritingTests):
    def test_style_advice_alone_is_saved_without_extra_calls(self):
        def alter(prompt,p,r):
            if prompt.startswith('作为口播编辑'):
                d=r['drafts'][0];d['style_suggestions']=[{'quote':d['content'][:10],'suggestion':'这句可以更顺口'}]
                d['passed']=False  # Contradictory aggregate flag must not trigger a rewrite.
            return r
        self.record(alter);outputs=self.service.generate(self.brief)
        self.assertEqual(3,len(outputs));self.assertTrue(all(o['quality']['passed'] for o in outputs))
        self.assertTrue(all(o['quality']['style_suggestions'] for o in outputs))
        self.assertFalse(any(p.startswith('针对问题修复') for p,_ in self.calls))
        self.assertEqual(1,sum(p.startswith('根据brief') for p,_ in self.calls))

    def test_style_advice_cannot_hide_real_logic_or_duration_problems(self):
        self.record();output=self.service.generate(self.brief)[0]
        review={'content':output['content'],**copy.deepcopy(output['quality'])}
        review['style_suggestions']=[{'quote':review['content'][:10],'suggestion':'可以更顺口'}]
        review['logic_findings']=[{'quote':review['content'][:10],'problem':'同一人物经历矛盾','suggestion':'统一人物经历','action':'replace'}]
        problems=quality_problems(review,output['plan']['normalized'],output['content'])
        self.assertTrue(any('逻辑问题' in p for p in problems))
        review['logic_findings']=[];review['content']=review['content'][:60]
        self.assertTrue(any('成稿约' in p for p in quality_problems(review,output['plan']['normalized'],output['content'])))

    def test_invalid_optional_advice_does_not_create_a_format_retry(self):
        def alter(prompt,p,r):
            if prompt.startswith('作为口播编辑'):r['drafts'][0]['style_suggestions']='invalid optional advice'
            return r
        self.record(alter);outputs=self.service.generate(self.brief)
        self.assertTrue(all(o['quality']['style_suggestions']==[] for o in outputs))
        self.assertFalse(any(p.startswith('针对问题修复') for p,_ in self.calls))
