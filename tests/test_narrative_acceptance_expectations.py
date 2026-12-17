"""Validate the declared narrative test oracle before judging model output."""
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest

from app.legacy.content_retrieval import retrieve
from app.creation.content_workbench import LegacyContentWorkbench as ContentWorkbench
from tests import test_analysis_templates as base
from tests.narrative_acceptance import prepare_fixtures,build_cases


class NarrativeExpectationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.context=base.AnalysisTemplatesTests()
        cls.context.setUp()
        cls.hub=ContentWorkbench(cls.context.registry,cls.context.model,Path(cls.context.folder.name)/'acceptance.db')
        cls.app=SimpleNamespace(TEMPLATES=cls.context.registry,CONTENT=cls.hub)
        cls.fixtures=prepare_fixtures(cls.app)

    @classmethod
    def tearDownClass(cls):
        cls.hub.library.executor.shutdown(wait=True);cls.hub.runs.executor.shutdown(wait=True)
        cls.context.tearDown()

    def test_declared_positive_and_negative_candidate_sets_are_achievable(self):
        available={
            'P01':['customer','experience','product'],
            'P02':['customer','experience','product','review'],
            'P03':['customer','experience','product','transaction'],
            'P04':['customer','experience','product','price','comparison'],
            'P05':['customer','experience','product'],
            'P06':['customer','experience','product','review'],
            'N07':['customer','experience','product'],
            'N08':['customer','experience','product'],
            'N09':['customer','experience','product'],
            'N12':['customer'],
            'P13':['customer','experience','product'],
            'N14':['customer','experience','product'],
            'P15':['customer','experience','product'],
            'P16':['customer','experience','product','review'],
        }
        aliases={card['strategy_id']:key for key,card in self.fixtures['cards'].items()}
        cards=self.hub.library.list(size=50)['items'];knowledge=self.hub.catalog.knowledge()
        for case in build_cases():
            if case['id'] not in available:continue
            with self.subTest(case=case['id']):
                rows=knowledge
                if case['id']=='N14':rows=[row for row in rows if row['source_id']!=self.fixtures['sources']['pain']['source_id']]
                normalized={'request':copy.deepcopy(case['brief']),'facts':[{'kind':kind} for kind in available[case['id']]],
                            'signals':{'content_type':['顾客故事']},'exclusions':{}}
                if case['id']=='P06':normalized['exclusions']={'opening':['购物痛点','痛点切入']}
                result=retrieve(normalized,cards,rows,catalog=self.hub.catalog.snapshot())
                eligible={aliases[row['strategy_id']] for row in result['trace'] if row['eligible']}
                self.assertEqual(set(case['expected']['eligible']),eligible)
                if case['expected']['main']:
                    self.assertIn(aliases[result['strategies'][0]['strategy_id']],case['expected']['main'])

    def test_general_method_keeps_only_matching_reference_cases(self):
        case=next(case for case in build_cases() if case['id']=='P13')
        normalized={'request':case['brief'],'facts':[{'kind':'product'},{'kind':'customer'},{'kind':'experience'}],
                    'signals':{},'exclusions':{}}
        result=retrieve(normalized,self.hub.library.list(size=50)['items'],self.hub.catalog.knowledge(),catalog=self.hub.catalog.snapshot())
        self.assertEqual(self.fixtures['cards']['E']['strategy_id'],result['strategies'][0]['strategy_id'])
        self.assertTrue(result['cases'])
        self.assertTrue(all('顾客故事' in row['content_types'] for row in result['cases']))
        self.assertEqual(2,len(result['strategies'][0]['sources']))
        self.assertTrue(case['expected']['strict_story_cases'])

    def test_general_method_can_be_used_without_same_type_full_case(self):
        case=next(case for case in build_cases() if case['id']=='P13')
        normalized={'request':case['brief'],'facts':[{'kind':'product'}],'signals':{},'exclusions':{}}
        card=copy.deepcopy(self.fixtures['cards']['E'])
        product=self.fixtures['sources']['product']
        card['sources']=[source for source in card['sources'] if source['source_id']==product['source_id']]
        result=retrieve(normalized,[card],self.hub.catalog.knowledge(),catalog=self.hub.catalog.snapshot())
        self.assertEqual(card['strategy_id'],result['strategies'][0]['strategy_id'])
        self.assertEqual([],result['cases'])


if __name__=='__main__':unittest.main()
