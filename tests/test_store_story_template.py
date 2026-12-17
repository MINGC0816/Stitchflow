"""Store boundaries and continuous story assembly, without provider calls."""
import copy
import json
import unittest

from app.production.production_stores import directory_store
from app.video.video_matching_policy import matching_asset_ids
from app.video.video_story_template import TEMPLATE_ID,stages,candidates
from app.video.video_fast_matching import assemble
from tests import test_video_project_stage3 as fixtures


def clip(cid,role,duration,start=0,family='table'):
    return dict(clip_id=cid,analysis_id=cid,asset_id=cid,asset_name=cid,fingerprint=cid,
        start_ms=start,end_ms=start+duration,source_duration_ms=start+duration,
        visual_content='双手在桌面展开衣服，逐件抚平并整理叠放。',template_roles=[role],visual_family=family,
        visual_group_id='same-shooting-style',content_group_id='content:'+cid,suitable_contents=[dict(use_id='U1',content='细心准备衣物',action_ranges=[dict(start_ms=start,end_ms=min(start+1000,start+duration))])])


class StoryAssemblyTests(unittest.TestCase):
    def test_template_keeps_introduction_two_continuous_processes_and_closing(self):
        rows=[clip('intro','opening',6000,family='people'),clip('fold-first','main',15000),clip('fold-second','main',15000),clip('exit','closing',6000,family='people')]
        units=[dict(unit_id='U1',phase='opening',segment_ids=['S1'],original_text='顾客来了。',estimated_start_ms=0,estimated_end_ms=5000),dict(unit_id='U2',phase='main',segment_ids=['S2'],original_text='分享选衣经历和顾客反馈。',estimated_start_ms=5000,estimated_end_ms=35000),dict(unit_id='U3',phase='closing',segment_ids=['S3'],original_text='欢迎下次再来。',estimated_start_ms=35000,estimated_end_ms=40000)]
        pools={u['unit_id']:candidates(u,rows) for u in units}
        result=assemble(dict(template_id=TEMPLATE_ID,duration_ms=40000,shots=[]),units,pools,rows)
        self.assertTrue(result['plan_complete'])
        self.assertEqual([s['clip_id'] for s in result['shots']],['intro','fold-first','fold-second','exit'])
        self.assertEqual([s['duration_ms'] for s in result['shots']],[5000,15000,15000,5000])
        self.assertTrue(all(s['source_end_ms']<=s['usable_end_ms'] for s in result['shots']))
        self.assertEqual([r['phase'] for r in result['recommendations']],['opening','main','closing'])

    def test_an_empty_phase_stays_visible_instead_of_filling_with_another_role(self):
        c=clip('fold','main',10000)
        unit=dict(unit_id='U1',phase='closing',segment_ids=['S1'],original_text='再见。',estimated_start_ms=0,estimated_end_ms=5000)
        result=assemble(dict(template_id=TEMPLATE_ID,duration_ms=5000,shots=[]),[unit],{'U1':[]},[c])
        self.assertEqual(result['shortage_ms'],5000)
        self.assertFalse(result['shots'])

    def test_three_phases_keep_original_text_and_main_duration(self):
        segments=[dict(id='S'+str(i),text=t,start_ms=i*5000,end_ms=(i+1)*5000) for i,t in enumerate(['顾客到店。','\n分享经历。','\n展示搭配。','\n满意反馈。','\n欢迎再来。'])]
        project=dict(segments=segments,duration_ms=25000);before=copy.deepcopy(project)
        result=stages(project,[])
        self.assertEqual([u['phase'] for u in result],['opening','main','closing'])
        self.assertEqual(''.join(u['original_text'] for u in result),''.join(s['text'] for s in segments))
        self.assertGreater(result[1]['estimated_end_ms']-result[1]['estimated_start_ms'],12500)
        self.assertEqual(project,before)

    def test_directory_ownership_is_explicit(self):
        self.assertEqual(directory_store('D:/实体店素材/高新店/打包熨烫/one.mov'),'gaoxin')
        self.assertEqual(directory_store('D:/实体店素材/万象城店/第一视角/two.mov'),'wanxiangcheng')
        self.assertIsNone(directory_store('D:/其他目录/one.mov'))


class StoreBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):fixtures.Stage3.setUpClass.__func__(cls)
    def setUp(self):
        fixtures.Stage3.setUp(self)
        for asset,sid in zip(self.assets,['gaoxin','jingsilu','wanxiangcheng']):
            self.production.update_asset(asset['id'],dict(store_id=sid))
        self.project=self.store.create(dict(script='顾客到店。展示搭配。收尾。',store_id='gaoxin',template_id=TEMPLATE_ID,aspect_ratio='16:9'))

    def test_project_persists_store_and_template_and_scope_intersects_orientation(self):
        loaded=self.store.get(self.project['id'])
        self.assertEqual((loaded['store_id'],loaded['template_id']),('gaoxin',TEMPLATE_ID))
        ids=matching_asset_ids(self.production,loaded,[a['id'] for a in self.assets])
        self.assertEqual(ids,[self.assets[0]['id']])
        self.assertEqual(self.production.assets({'store_id':'jingsilu'})['total'],1)

    def test_manual_replacement_rejects_another_store(self):
        shot=self.project['shots'][0]
        with self.assertRaisesRegex(ValueError,'本项目店铺'):
            self.store.mutate(self.project['id'],dict(op='shot_select',revision=self.project['revision'],shot_id=shot['id'],asset_id=self.assets[1]['id'],source_start_ms=0,source_end_ms=shot['duration_ms']))

    def test_store_switch_clears_old_store_selection_and_keeps_text(self):
        p=self.project;shot=p['shots'][0]
        p=self.store.mutate(p['id'],dict(op='shot_select',revision=p['revision'],shot_id=shot['id'],asset_id=self.assets[0]['id'],source_start_ms=0,source_end_ms=shot['duration_ms']))
        p=self.store.mutate(p['id'],dict(op='project_settings',revision=p['revision'],store_id='jingsilu',template_id=TEMPLATE_ID))
        self.assertEqual(p['store_id'],'jingsilu');self.assertEqual(p['script'],self.project['script'])
        self.assertTrue(all(s.get('selection') is None for s in p['shots']))


if __name__=='__main__':unittest.main()
