"""Actual shot persistence, cross-sentence editing, locking and export."""
import copy
import unittest
from app.video.video_export import build_plan
from app.video.video_project_store import ProjectConflict,VideoProjectStore
from app.video.video_editor_shots import matching_snapshot,capture_adoption
from tests import test_video_project_stage3 as fixtures


class EditorShotsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):fixtures.Stage3.setUpClass.__func__(cls)

    def setUp(self):
        fixtures.Stage3.setUp(self)
        self.project=self.store.create(dict(script='甲乙。丙丁。',duration_ms=4000))

    def change(self,op,**values):
        self.project=self.store.mutate(self.project['id'],dict(op=op,revision=self.project['revision'],**values))
        return self.project

    def fill_shot(self):
        return self.change('shot_select',shot_id=self.project['shots'][0]['id'],asset_id=self.assets[0]['id'],source_start_ms=2000,source_end_ms=6000)

    def test_accelerated_shot_survives_sentence_projection_split_roll_and_trim(self):
        p=self.change('shot_select',shot_id=self.project['shots'][0]['id'],asset_id=self.assets[0]['id'],source_start_ms=1000,source_end_ms=8200,playback_rate=1.8)
        self.assertEqual(p['ready_shot_count'],1)
        self.assertTrue(all(t['selection']['status']=='ready' for s in p['segments'] for t in s['slots']))
        self.assertEqual(self.store.get(p['id']),p)
        self.assertEqual(build_plan(p)['shots'][0]['playback_rate'],1.8)
        p=self.change('shot_split',shot_id=p['shots'][0]['id'],at_ms=2000)
        self.assertEqual(p['shots'][0]['selection']['source_end_ms'],4600)
        self.assertEqual(p['shots'][1]['selection']['source_start_ms'],4600)
        p=self.change('shot_roll',shot_id=p['shots'][0]['id'],right_shot_id=p['shots'][1]['id'],at_ms=2500)
        self.assertEqual(p['shots'][0]['selection']['source_end_ms'],5500)
        self.assertEqual(p['shots'][1]['selection']['source_start_ms'],5500)
        p=self.change('shot_select',shot_id=p['shots'][1]['id'],asset_id=self.assets[0]['id'],source_start_ms=6500,source_end_ms=9200,playback_rate=1.8)
        self.assertEqual(p['ready_shot_count'],2)
        self.assertFalse(build_plan(p)['issues'])

    def test_cross_sentence_shot_persists_and_exports_once(self):
        p=self.fill_shot()
        self.assertEqual(p['shot_count'],1)
        self.assertEqual(len(p['shots'][0]['segment_ids']),2)
        self.assertEqual(sum(len(s['slots']) for s in p['segments']),2)
        self.assertEqual(self.store.get(p['id']),p)
        self.assertEqual(VideoProjectStore(self.production.store,self.creative).get(p['id']),p)
        plan=build_plan(p)
        self.assertFalse(plan['issues']);self.assertEqual(len(plan['shots']),1)
        self.assertEqual(plan['shots'][0]['frames'],120)
        self.assertEqual(plan['shots'][0]['source_start_ms'],2000)

    def test_split_crosses_sentence_and_undo_restores_exact_shot(self):
        original=copy.deepcopy(self.fill_shot()['shots'][0]);script=self.project['script']
        p=self.change('shot_split',shot_id=original['id'],at_ms=1200)
        a,b=p['shots'];self.assertEqual(a['selection']['source_end_ms'],b['selection']['source_start_ms'])
        self.assertEqual(len(b['segment_ids']),2);self.assertEqual(p['script'],script)
        self.assertEqual(p['duration_ms'],4000);self.assertEqual(len(build_plan(p)['shots']),2)
        p=self.change('shot_undo',event_id=p['undo_split_id'])
        self.assertEqual(len(p['shots']),1)
        self.assertEqual({k:v for k,v in p['shots'][0].items() if k!='slot_ids'},{k:v for k,v in original.items() if k!='slot_ids'})
        self.assertIsNone(p['undo_split_id'])

    def test_lock_blocks_whole_shot_and_legacy_bypass(self):
        self.fill_shot();sid=self.project['shots'][0]['id'];p=self.change('shot_lock',shot_id=sid,locked=True)
        for op,extra in [('shot_split',dict(at_ms=1000)),('shot_clear',{}),('shot_select',dict(asset_id=self.assets[1]['id'],source_start_ms=0,source_end_ms=4000))]:
            with self.assertRaises(ProjectConflict):self.change(op,shot_id=sid,**extra)
        with self.assertRaises(ProjectConflict):self.change('clear_asset',segment_id=p['segments'][0]['id'],slot_id=p['segments'][0]['slots'][0]['id'])
        self.assertEqual(self.store.get(p['id']),p)
        self.assertEqual(matching_snapshot(p,True)['filled_count'],p['filled_count'])
        self.change('shot_lock',shot_id=sid,locked=False)
        self.assertEqual(matching_snapshot(self.project,True)['filled_count'],0)

    def test_replacement_preserves_other_shots_and_rejects_overlap(self):
        self.fill_shot();sid=self.project['shots'][0]['id'];self.change('shot_split',shot_id=sid,at_ms=2000)
        old=copy.deepcopy(self.project['shots'][1])
        self.change('shot_select',shot_id=sid,asset_id=self.assets[1]['id'],source_start_ms=1000,source_end_ms=3000)
        self.assertEqual(self.project['shots'][1],old)
        with self.assertRaises(ValueError):self.change('shot_select',shot_id=sid,asset_id=self.assets[0]['id'],source_start_ms=4000,source_end_ms=6000)
        with self.assertRaises(ValueError):self.change('shot_select',shot_id=sid,asset_id=self.assets[1]['id'],source_start_ms=0,source_end_ms=1000)

    def test_undo_requires_exact_revision_missing_media_blocks_export(self):
        self.fill_shot();sid=self.project['shots'][0]['id'];p=self.change('shot_split',shot_id=sid,at_ms=2000);event=p['undo_split_id']
        self.change('shot_lock',shot_id=sid,locked=True)
        with self.assertRaises(ProjectConflict):self.change('shot_undo',event_id=event)
        self.production.path(self.assets[0]['path']).unlink();self.project=self.store.get(self.project['id'])
        self.assertTrue(build_plan(self.project)['issues'])

    def test_read_is_non_mutating_and_distinct_manual_shots_stay_distinct(self):
        p=self.project
        with self.production.store.connect() as db:before=db.execute('SELECT count(*) FROM video_editor_shots').fetchone()[0]
        self.assertEqual(self.store.get(p['id']),p)
        with self.production.store.connect() as db:self.assertEqual(db.execute('SELECT count(*) FROM video_editor_shots').fetchone()[0],before)
        for seg in p['segments']:
            t=seg['slots'][0]
            p=self.store.mutate(p['id'],dict(op='select_asset',revision=p['revision'],segment_id=seg['id'],slot_id=t['id'],asset_id=self.assets[0]['id'],source_start_ms=seg['start_ms'],source_end_ms=seg['end_ms']))
        self.assertEqual(len(p['shots']),2)

    def test_adopted_alternative_uses_its_own_source_fingerprint(self):
        previous=copy.deepcopy(self.project)
        p=self.change('shot_select',shot_id=self.project['shots'][0]['id'],asset_id=self.assets[1]['id'],source_start_ms=2000,source_end_ms=6000)
        main=dict(id='I1',kind='shot',asset_id=self.assets[0]['id'],source_start_ms=0,source_end_ms=4000,fingerprint=self.assets[0]['fingerprint'],source_duration_ms=12000)
        alt=dict(asset_id=self.assets[1]['id'],source_start_ms=2000,source_end_ms=6000,fingerprint=self.assets[1]['fingerprint'],source_duration_ms=9000)
        main['alternatives']=[alt]
        p['shots'][0].update(plan_id='proposal',item_id='I1')
        with self.production.store.connect(True) as db:
            adopted=capture_adoption(self.store,db,p,previous,dict(items=[main]),'proposal')
        self.assertEqual(adopted['shots'][0]['fingerprint'],self.assets[1]['fingerprint'])
        self.assertFalse(build_plan(self.store.get(p['id']))['issues'])


if __name__=='__main__':unittest.main()


class EditorShotOpsTests(EditorShotsTests):
    """Delete, reorder, speed and undo/redo of any shot edit."""

    def split(self,at):
        self.fill_shot();return self.change('shot_split',shot_id=self.project['shots'][0]['id'],at_ms=at)

    def test_delete_lets_left_neighbour_grow_and_undo_redo_walk_history(self):
        p=self.split(1500);a,b=p['shots']
        self.assertEqual(p['history']['undo'],'shot_split')
        p=self.change('shot_delete',shot_id=b['id'])
        self.assertEqual(len(p['shots']),1)
        only=p['shots'][0];self.assertEqual((only['id'],only['start_ms'],only['end_ms']),(a['id'],0,4000))
        self.assertEqual((only['selection']['source_start_ms'],only['selection']['source_end_ms']),(2000,6000))
        self.assertEqual(p['history'],dict(undo='shot_delete',redo=None))
        p=self.change('shot_history',direction='undo')
        self.assertEqual([s['id'] for s in p['shots']],[a['id'],b['id']])
        self.assertEqual(p['history'],dict(undo='shot_split',redo='shot_delete'))
        p=self.change('shot_history',direction='redo')
        self.assertEqual(len(p['shots']),1);self.assertEqual(p['history']['redo'],None)
        self.assertFalse(build_plan(p)['issues'])

    def test_new_edit_clears_redo(self):
        p=self.split(1500);p=self.change('shot_history',direction='undo')
        self.assertEqual(p['history']['redo'],'shot_split')
        p=self.change('shot_speed',shot_id=p['shots'][0]['id'],rate=1.25)
        self.assertIsNone(p['history']['redo'])
        with self.assertRaises(ProjectConflict):self.change('shot_history',direction='redo')

    def test_move_swaps_order_and_keeps_each_source_range(self):
        p=self.split(1000);a,b=p['shots']
        p=self.change('shot_move',shot_id=a['id'],direction=1)
        first,second=p['shots']
        self.assertEqual((first['id'],first['start_ms'],first['end_ms']),(b['id'],0,3000))
        self.assertEqual((second['id'],second['start_ms'],second['end_ms']),(a['id'],3000,4000))
        self.assertEqual((second['selection']['source_start_ms'],second['selection']['source_end_ms']),(2000,3000))
        self.assertFalse(build_plan(p)['issues'])
        with self.assertRaises(ValueError):self.change('shot_move',shot_id=first['id'],direction=-1)

    def test_move_to_index_slides_the_shots_between(self):
        self.fill_shot();p=self.change('shot_split',shot_id=self.project['shots'][0]['id'],at_ms=1000)
        p=self.change('shot_split',shot_id=p['shots'][1]['id'],at_ms=2500);a,b,c=p['shots']
        p=self.change('shot_move',shot_id=c['id'],to_index=0)
        self.assertEqual([(s['id'],s['start_ms'],s['end_ms']) for s in p['shots']],[(c['id'],0,1500),(a['id'],1500,2500),(b['id'],2500,4000)])
        self.assertFalse(build_plan(p)['issues'])

    def test_speed_rescales_source_range(self):
        p=self.fill_shot();shot=p['shots'][0]
        p=self.change('shot_speed',shot_id=shot['id'],rate=1.25)
        sel=p['shots'][0]['selection']
        self.assertEqual((sel['source_start_ms'],sel['source_end_ms'],sel['playback_rate']),(2000,7000,1.25))
        self.assertEqual(build_plan(p)['shots'][0]['playback_rate'],1.25)
        for bad in (True,3,0.5):
            with self.assertRaises(ValueError):self.change('shot_speed',shot_id=shot['id'],rate=bad)

    def test_locked_shot_cannot_be_deleted_or_moved(self):
        p=self.split(1500);a,b=p['shots']
        p=self.change('shot_lock',shot_id=a['id'],locked=True)
        for op,extra in (('shot_delete',{}),('shot_move',dict(direction=1))):
            with self.assertRaises(ProjectConflict):self.change(op,shot_id=a['id'],**extra)
        with self.assertRaises(ValueError):self.change('shot_delete',shot_id=b['id'])


class EditorPrivacyTests(EditorShotOpsTests):
    def test_privacy_settings_persist_reach_the_export_plan_and_undo(self):
        p=self.fill_shot();shot=p['shots'][0]
        p=self.change('shot_privacy',shot_id=shot['id'],auto=True,manual=[dict(x=.5,y=.3,size=.22)],hidden=[dict(x=.9,y=.2)])
        self.assertEqual(p['shots'][0]['privacy'],dict(auto=True,manual=[dict(x=.5,y=.3,size=.22)],hidden=[dict(x=.9,y=.2)]))
        self.assertEqual(self.store.get(p['id'])['shots'][0]['privacy'],p['shots'][0]['privacy'])
        self.assertEqual(build_plan(p)['shots'][0]['privacy'],p['shots'][0]['privacy'])
        self.assertEqual(p['history']['undo'],'shot_privacy')
        p=self.change('shot_history',direction='undo')
        self.assertIsNone(p['shots'][0].get('privacy'))
