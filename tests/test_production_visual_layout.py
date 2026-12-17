"""Visual exclusion and real use windows; all fixtures stay local."""
import copy
import unittest
from app.video.video_fast_matching import assemble,validate_timeline
from app.production.production_visual_layout import evidence_ranges,projection
from app.production.production_content_v2 import parse_usage
from tests import test_production_intents as intent_fixtures


def clip(name,group,start=0,end=4000,asset=None):
    return dict(clip_id=name,analysis_id=name,asset_id=asset or name,asset_name=name,
        fingerprint=name,start_ms=start,end_ms=end,source_duration_ms=end,
        visual_group_id=group,suitable_contents=[])


def plan(clips,duration):
    unit=dict(unit_id='U1',segment_ids=['S1'],original_text='按喜好选衣并搭配。',estimated_start_ms=0,estimated_end_ms=duration)
    return assemble(dict(duration_ms=duration,shots=[]),[unit],{'U1':clips},clips)


class VisualLayoutTests(unittest.TestCase):
    def test_same_visual_group_is_exclusive_across_files_and_alternatives(self):
        a,b,c=clip('a','same'),clip('b','same'),clip('c','other')
        result=plan([a,b,c],8000)
        self.assertTrue(result['plan_complete'])
        self.assertEqual([s['clip_id'] for s in result['shots']],['a','c'])
        for item in result['shots']:
            groups={s['visual_group_id'] for s in result['shots'] if s is not item}
            self.assertTrue(all(a['visual_group_id'] not in groups for a in item['alternatives']))

    def test_different_visual_groups_in_one_file_remain_available(self):
        a=clip('a','wide',0,2000,'one-file');b=clip('b','detail',2000,4000,'one-file')
        result=plan([a,b],4000)
        self.assertTrue(result['plan_complete'])
        self.assertEqual(len(result['shots']),2)
        self.assertEqual({s['asset_id'] for s in result['shots']},{'one-file'})

    def test_visual_similarity_does_not_spread_through_a_chain(self):
        a,b,c=clip('a','A',end=2000),clip('b','B',end=2000),clip('c','C',end=2000)
        a['visual_conflicts']=['b'];b['visual_conflicts']=['a','c'];c['visual_conflicts']=['b']
        result=plan([a,b,c],4000)
        self.assertEqual([s['clip_id'] for s in result['shots']],['a','c'])

    def test_selected_use_takes_completed_outfit_instead_of_opening(self):
        a=clip('a','outfit',end=22000)
        a['suitable_contents']=[dict(use_id='U1',content='配好一整套',action_ranges=[dict(start_ms=19000,end_ms=22000)]),dict(use_id='U2',content='挑选外套',action_ranges=[dict(start_ms=0,end_ms=4000)])]
        a['selected_use_id']='U1';a['matched_uses']=[a['suitable_contents'][1]]
        result=plan([a],3000);s=result['shots'][0]
        self.assertEqual((s['source_start_ms'],s['source_end_ms']),(19000,22000))
        self.assertEqual(s['selected_use']['content'],'配好一整套')
        self.assertTrue(s['matched_uses'])

    def test_visual_identity_follows_selected_use_window_in_one_long_clip(self):
        a=clip('a','whole',end=8000)
        a['suitable_contents']=[dict(use_id='wide',visual_key='a@wide',visual_group_id='wide',visual_conflicts=[],action_ranges=[dict(start_ms=0,end_ms=4000)]),dict(use_id='detail',visual_key='a@detail',visual_group_id='detail',visual_conflicts=[],action_ranges=[dict(start_ms=4000,end_ms=8000)])]
        units=[dict(unit_id='U1',segment_ids=['S1'],original_text='店内全景',estimated_start_ms=0,estimated_end_ms=4000),dict(unit_id='U2',segment_ids=['S2'],original_text='整理领口特写',estimated_start_ms=4000,estimated_end_ms=8000)]
        pools=dict(U1=[dict(a,selected_use_id='wide')],U2=[dict(a,selected_use_id='detail')])
        result=assemble(dict(duration_ms=8000,shots=[]),units,pools,[a])
        self.assertTrue(result['plan_complete'])
        self.assertEqual([s['visual_group_id'] for s in result['shots']],['wide','detail'])
        self.assertEqual([s['source_start_ms'] for s in result['shots']],[0,4000])

    def test_group_capacity_cannot_be_filled_by_returning_to_same_image(self):
        result=plan([clip('a','same'),clip('b','same')],8000)
        self.assertEqual(result['shortage_ms'],4000)
        self.assertEqual(len(result['shots']),1)

    def test_later_best_match_is_preserved_over_earlier_lower_ranked_use(self):
        a,b,c=clip('a','A'),clip('b','B'),clip('c','C')
        units=[dict(unit_id='U1',segment_ids=['S1'],original_text='先逛店',estimated_start_ms=0,estimated_end_ms=8000),dict(unit_id='U2',segment_ids=['S2'],original_text='展示成套搭配',estimated_start_ms=8000,estimated_end_ms=12000)]
        result=assemble(dict(duration_ms=12000,shots=[]),units,dict(U1=[a,b,c],U2=[b]),[a,b,c])
        self.assertEqual([s['clip_id'] for s in result['shots']],['a','c','b'])

    def test_timeline_validation_enforces_visual_exclusion(self):
        result=plan([clip('a','A'),clip('b','B')],8000)
        result['items'][1]['visual_group_id']='A'
        with self.assertRaisesRegex(ValueError,'同组视觉'):validate_timeline(result['items'],8000)

    def test_existing_knowledge_is_supplemented_without_rewriting(self):
        a=clip('run:C1','before',end=22000)
        a['suitable_contents']=[dict(use_id='U1',content='配好一整套',evidence_frame_ids=['F1','F2'])]
        original=copy.deepcopy(a)
        manifest=dict(frames=[dict(frame_id='F1',timestamp_ms=1000),dict(frame_id='F2',timestamp_ms=21000)])
        ranges=evidence_ranges(a,manifest)
        result=projection(a,{'clips':{'run:C1':dict(group_id='after',uses=ranges)}})
        self.assertEqual(a,original)
        self.assertEqual(result['suitable_contents'][0]['content'],'配好一整套')
        self.assertEqual(result['suitable_contents'][0]['action_ranges'][0]['start_ms'],18000)

    def test_model_action_ranges_are_validated_against_real_frames(self):
        fixture=intent_fixtures.IntentTests();fixture.setUp()
        use=fixture.body['clips'][0]['suitable_contents'][0]
        use['action_ranges']=[dict(start_frame_id='F000002',end_frame_id='F000003')]
        result=fixture.parse()
        self.assertEqual(result['clips'][0]['suitable_contents'][0]['action_ranges'][0]['start_ms'],1000)
        use['action_ranges'][0]['end_frame_id']='fabricated'
        with self.assertRaises(ValueError):fixture.parse()


if __name__=='__main__':unittest.main()
