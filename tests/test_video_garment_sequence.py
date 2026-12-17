"""Outfit correspondence, complete accelerated actions and source-time edits."""
import copy
import unittest

from app.video.video_garment_sequence import pairing,pair_score,adaptive,action,prepare_motion
from app.video.video_fast_matching import assemble,validate_timeline,fixed_for_unit
from app.video.video_fast_planning import canonical,FastPlanning
from app.video.video_timing import source_at
from tests.test_store_story_template import clip


def garment(cid,kind,source,start,length,description='米白色绞花圆领上衣搭配灰色长裤',local='G1'):
    c=clip(cid,'main',length,start)
    c.update(asset_id=source,store_id='gaoxin',visual_content=description,garment=dict(local_id=local,description=description),
        presentation=dict(action=kind,pace='slow' if kind=='fold' else 'normal'))
    c['suitable_contents'][0]['action_ranges']=[dict(start_ms=start,end_ms=start+length)]
    return c


class GarmentSequenceTests(unittest.TestCase):
    def test_scan_and_static_folded_clothes_remain_checkout_and_dragging_is_arrange(self):
        self.assertEqual(action(dict(visual_content='工作人员持扫码器对准条码，六组折叠衣物分两列摆放。')),'other')
        self.assertEqual(action(dict(visual_content='展示者提衣架，沿地面缓慢上移整套衣物。')),'arrange')
        self.assertEqual(action(dict(visual_content='工作人员依次折好灰色上衣与深灰长裤。')),'fold')
        c=garment('a','arrange','one',0,10000);c.update(source_start_ms=2000,source_end_ms=8000,planned_duration_ms=6000)
        prepare_motion(c,10000)
        self.assertEqual((c['source_start_ms'],c['source_end_ms'],c['planned_duration_ms']),(0,10000,6000))
    def test_correspondence_uses_source_identity_and_distinctive_clothes(self):
        a=garment('a','display','one',0,4000);b=garment('b','fold','one',4000,9000)
        self.assertEqual(pair_score(a,b),100)
        self.assertGreater(pair_score(a,dict(b,asset_id='two')),0)
        self.assertEqual(pair_score(a,dict(b,garment=dict(local_id='G2',description=b['visual_content']))),0)
        self.assertEqual(pair_score(a,garment('c','fold','two',0,9000,'黑色条纹衬衫搭配蓝色牛仔裤')),0)
        self.assertEqual(pair_score(a,dict(b,store_id='jingsilu')),0)
        plain=garment('p','display','one',0,4000,'灰色上衣')
        self.assertEqual(pair_score(plain,garment('q','fold','two',0,9000,'灰色上衣')),0)

    def test_local_assembly_keeps_the_pair_and_completes_the_accelerated_action(self):
        a=garment('a','display','one',0,4000);b=garment('b','fold','one',4000,9000)
        c=garment('c','display','two',0,5000,'黑色条纹衬衫搭配蓝色牛仔裤')
        rows=[a,c,b]
        ranked=[dict(a,planned_duration_ms=4000),dict(c,planned_duration_ms=5000),dict(b,planned_duration_ms=5000)]
        unit=dict(unit_id='N1',phase='main',narrative_plan=True,segment_ids=['S1'],original_text='挑好这一套，再看看另一套。',
            estimated_start_ms=0,estimated_end_ms=14000,visual_targets=dict(intro_ms=0,display_end_ms=14000))
        result=assemble(dict(template_id='customer_story',duration_ms=14000,shots=[]),[unit],{'N1':ranked},rows)
        self.assertTrue(result['plan_complete'])
        self.assertEqual([i['clip_id'] for i in result['shots']],['a','b','c'])
        folded=result['shots'][1]
        self.assertEqual((folded['source_start_ms'],folded['source_end_ms'],folded['duration_ms']),(4000,13000,5000))
        self.assertEqual(folded['playback_rate'],1.8)
        self.assertEqual(folded['paired_with_clip_id'],'a')
        adopted=canonical(dict(shots=[]),result['items'],'test')
        self.assertEqual(adopted[1]['selection']['playback_rate'],1.8)
        changed=copy.deepcopy(result['items']);changed[2].update(asset_id='one',source_start_ms=12000,source_end_ms=17000,source_duration_ms=20000)
        with self.assertRaisesRegex(ValueError,'重复'):validate_timeline(changed,14000)

    def test_action_speed_is_local_and_partial_preservation_maps_source_time(self):
        c=garment('a','fold','one',0,9000)
        self.assertEqual(adaptive(c,0,9000,5000),(5000,9000,1.8))
        self.assertEqual(adaptive(dict(c,presentation={'action':'display'}),0,9000,5000),(5000,5000,1))
        shot=dict(id='s',start_ms=0,end_ms=5000,duration_ms=5000,selection=dict(asset_id='one',source_start_ms=1000,source_end_ms=10000,playback_rate=1.8))
        fixed=fixed_for_unit(dict(shots=[shot]),dict(estimated_start_ms=1000,estimated_end_ms=4000))
        self.assertEqual([(s['selection']['source_start_ms'],s['selection']['source_end_ms']) for s in fixed],[(1000,2800),(8200,10000)])
        self.assertEqual(source_at(shot['selection'],0,5000,2500),5500)

    def test_regular_alternative_resets_the_previous_accelerated_speed(self):
        item=dict(id='shot',kind='shot',clip_id='slow',asset_id='a',fingerprint='a',source_duration_ms=10000,
            start_ms=0,end_ms=5000,duration_ms=5000,source_start_ms=0,source_end_ms=9000,playback_rate=1.8)
        alternative=dict(item,clip_id='regular',asset_id='b',fingerprint='b',source_end_ms=5000)
        alternative.pop('playback_rate');item['alternatives']=[alternative]
        job=dict(input=dict(project=dict(shots=[])),result=dict(items=[item]))
        project,items=FastPlanning.__new__(FastPlanning).replacement_project(job,{'shot':1})
        self.assertEqual(project['shots'][0]['selection']['playback_rate'],1)
        validate_timeline(items,5000)


if __name__=='__main__':unittest.main()
