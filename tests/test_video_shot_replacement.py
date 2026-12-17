"""Explicit local replacements, using real fixture media and existing offline runs."""
import copy
import unittest

from app.production.production_store import uid,now,dumps
from app.video.video_fast_matching import VERSION,candidate_option
from app.video.video_fast_planning import save_context
from app.video.video_project_store import ProjectConflict
from app.video.video_export import build_plan
from tests import test_video_fast_planning as fast_fixtures


class ShotReplacementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):fast_fixtures.FastPlanningTests.setUpClass.__func__(cls)

    def setUp(self):
        fast_fixtures.FastPlanningTests.setUp(self)
        p=self.store.create(dict(script='开头。展示。整理。结尾。',duration_ms=8000,aspect_ratio='16:9'))
        p=self.store.mutate(p['id'],dict(op='shot_select',revision=p['revision'],shot_id=p['shots'][0]['id'],asset_id=self.assets[1]['id'],source_start_ms=0,source_end_ms=8000))
        p=self.store.mutate(p['id'],dict(op='shot_split',revision=p['revision'],shot_id=p['shots'][0]['id'],at_ms=2000))
        p=self.store.mutate(p['id'],dict(op='shot_split',revision=p['revision'],shot_id=p['shots'][1]['id'],at_ms=6000))
        self.project=p;self.target=p['shots'][1]
        catalog,*_=self.plans.fast.retrieval.catalog([a['id'] for a in self.assets])
        self.context=dict(script=p['script'],duration_ms=p['duration_ms'],store_id=p['store_id'],template_id=p['template_id'],catalog=catalog,
            units=[dict(unit_id='U1',phase='main',estimated_start_ms=0,estimated_end_ms=8000)],recommendations=[],top_k=5)
        with self.production.store.connect(True) as db:save_context(db,p,self.context)
        self.long=next(c for c in catalog if c['asset_id']==self.assets[0]['id'] and c['start_ms']==0)
        self.short=next(c for c in catalog if c['asset_id']==self.assets[2]['id'])
        self.parts=[dict(clip_id=self.long['clip_id'],source_start_ms=0,source_end_ms=3000),dict(clip_id=self.short['clip_id'],source_start_ms=0,source_end_ms=1000)]

    def request(self,parts=None):return dict(op='shot_replace',revision=self.project['revision'],shot_id=self.target['id'],parts=copy.deepcopy(self.parts if parts is None else parts))

    def test_accelerated_part_fills_target_using_its_screen_duration(self):
        self.project=self.store.mutate(self.project['id'],dict(op='shot_roll',revision=self.project['revision'],shot_id=self.target['id'],right_shot_id=self.project['shots'][-1]['id'],at_ms=4000))
        parts=[dict(clip_id=self.long['clip_id'],source_start_ms=0,source_end_ms=3000,duration_ms=2000,playback_rate=1.5)]
        p=self.store.mutate(self.project['id'],self.request(parts))
        self.assertEqual(p['shots'][1]['duration_ms'],2000)
        self.assertEqual(p['shots'][1]['selection']['source_end_ms'],3000)
        self.assertEqual(p['shots'][1]['selection']['playback_rate'],1.5)
        self.assertFalse(build_plan(p)['issues'])

    def test_saved_short_parts_fill_only_current_shot_and_export(self):
        before=copy.deepcopy(self.project);p=self.store.mutate(p_id:=before['id'],self.request())
        self.assertEqual(len(p['shots']),4);self.assertEqual(p['duration_ms'],8000)
        for old,new in [(before['shots'][0],p['shots'][0]),(before['shots'][-1],p['shots'][-1])]:
            self.assertEqual(new['id'],old['id']);self.assertEqual(new['selection'],old['selection']);self.assertEqual((new['start_ms'],new['end_ms']),(old['start_ms'],old['end_ms']))
        self.assertEqual([(s['start_ms'],s['end_ms']) for s in p['shots'][1:3]],[(2000,5000),(5000,6000)])
        self.assertEqual(p['shots'][2]['selection']['asset_id'],self.assets[2]['id'])
        self.assertTrue(all(s.get('visual_group_id') and s['options'][0]['analysis_provenance'] for s in p['shots'][1:3]))
        self.assertEqual(self.store.get(p_id),p);self.assertFalse(build_plan(p)['issues'])
        self.assertEqual(self.model.calls,[])

    def test_insufficient_excess_out_of_bounds_and_repeated_parts_leave_project_unchanged(self):
        cases=[self.parts[:1],self.parts+[self.parts[1]], [dict(self.parts[0],source_end_ms=4000)], [self.parts[0],dict(self.parts[0],source_end_ms=1000)]]
        for parts in cases:
            with self.subTest(parts=parts),self.assertRaises(ValueError):self.store.mutate(self.project['id'],self.request(parts))
            self.assertEqual(self.store.get(self.project['id']),self.project)

    def test_store_orientation_and_lock_are_validated(self):
        with self.production.store.connect(True) as db:
            asset=self.store._asset(db,self.assets[0]['id']);metadata=dict(asset['metadata'],store_id='jingsilu');db.execute('UPDATE video_assets SET metadata=? WHERE id=?',(dumps(metadata),asset['id']))
        with self.assertRaisesRegex(ValueError,'店铺'):self.store.mutate(self.project['id'],self.request())
        with self.production.store.connect(True) as db:
            metadata.update(store_id='gaoxin',orientation='portrait',display_width=180,display_height=320,width=180,height=320);db.execute('UPDATE video_assets SET metadata=? WHERE id=?',(dumps(metadata),asset['id']))
        with self.assertRaisesRegex(ValueError,'画幅'):self.store.mutate(self.project['id'],self.request())
        p=self.store.mutate(self.project['id'],dict(op='shot_lock',revision=self.project['revision'],shot_id=self.target['id'],locked=True));self.project=p
        with self.assertRaises(ProjectConflict):self.store.mutate(p['id'],self.request())

    def test_first_person_is_filtered_from_old_context_and_rejected_on_direct_selection(self):
        from app.video.video_shot_replacement import candidates
        value=copy.deepcopy(self.context)
        for c in value['catalog']:
            if c['asset_id']==self.assets[0]['id']:c['source_directory']='D:/高新店/第一视角/桃子'
        choices=candidates(self.project,self.target['id'],value)['candidates']
        self.assertNotIn(self.assets[0]['id'],{c['asset_id'] for c in choices})
        self.production.update_asset(self.assets[0]['id'],dict(category='第一视角'))
        with self.assertRaisesRegex(ValueError,'第一视角'):
            self.store.mutate(self.project['id'],self.request())
        with self.assertRaisesRegex(ValueError,'第一视角'):
            self.store.mutate(self.project['id'],dict(op='shot_select',revision=self.project['revision'],shot_id=self.target['id'],asset_id=self.assets[0]['id'],source_start_ms=0,source_end_ms=4000))
        self.assertEqual(self.model.calls,[])

    def test_content_group_conflict_with_another_source_is_rejected(self):
        p=copy.deepcopy(self.project);p['shots'][0]['visual_group_id']='same-content'
        value=copy.deepcopy(self.context)
        for c in value['catalog']:
            if c['clip_id']==self.long['clip_id']:c['content_group_id']='same-content'
        from app.video.video_shot_replacement import replace
        with self.production.store.connect() as db,self.assertRaisesRegex(ValueError,'内容重复'):replace(self.store,db,p,self.request(),value)

    def test_narrative_manual_replacement_can_reach_footage_beyond_model_choices(self):
        from app.video.video_shot_replacement import candidates,replace
        value=copy.deepcopy(self.context);value['units'][0]['narrative_plan']=True
        value['pools']={'U1':[self.short]}
        available=candidates(self.project,self.target['id'],value)['candidates']
        self.assertEqual(available[0]['clip_id'],self.short['clip_id'])
        self.assertIn(self.long['clip_id'],{c['clip_id'] for c in available})
        choice=next(c for c in available if c['clip_id']==self.long['clip_id'])
        self.assertEqual(choice['reason'],self.long['visual_content'])
        with self.production.store.connect() as db:shots=replace(self.store,db,self.project,self.request(),value)
        self.assertEqual(shots[0]['selection'],self.project['shots'][0]['selection'])
        self.assertEqual(shots[-1]['selection'],self.project['shots'][-1]['selection'])
        self.assertEqual(len(shots),4)

    def draft(self):
        p=self.project;rid=uid();items=[]
        source=next(c for c in self.context['catalog'] if c['asset_id']==self.assets[1]['id'])
        for i,s in enumerate(p['shots']):
            if i==1:items.append(dict(candidate_option(source,2000,6000),id=s['id'],kind='shot',start_ms=2000,end_ms=6000,duration_ms=4000,phase='main',text_ids=['U1'],alternatives=[]))
            else:items.append(dict(id='fixed:'+s['id'],kind='fixed',editor_shot_id=s['id'],asset_id=s['selection']['asset_id'],fingerprint=source['fingerprint'],source_start_ms=s['selection']['source_start_ms'],source_end_ms=s['selection']['source_end_ms'],source_duration_ms=9000,start_ms=s['start_ms'],end_ms=s['end_ms'],duration_ms=s['duration_ms'],text_ids=[]))
        state=dict(context=self.context,items=items,recommendations=[],draft_revision=1,plan_complete=True)
        inp=dict(project=p,algorithm_version=VERSION)
        with self.production.store.connect(True) as db:db.execute('INSERT INTO video_visual_plan_runs VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(rid,p['id'],p['revision'],uid(),dumps(self.model.get()),dumps(inp),'done','fixture',dumps(state),None,now(),now()))
        return rid,items

    def test_draft_replacement_matches_saved_result_preserves_neighbors_and_adopts(self):
        rid,before=self.draft();body=dict(self.request(),draft_revision=1,choices={})
        job=self.plans.fast.replace_shot(self.project['id'],rid,body)
        self.assertEqual(job['result']['draft_revision'],2);self.assertEqual(job['result']['items'][0],before[0]);self.assertEqual(job['result']['items'][-1],before[-1])
        self.assertEqual([s['duration_ms'] for s in job['result']['items'][1:3]],[3000,1000])
        self.assertEqual(len(job['result']['shots']),2);self.assertEqual(job['result']['unresolved_issues'],[])
        self.assertEqual(self.store.get(self.project['id']),self.project)
        with self.assertRaises(ProjectConflict):self.plans.fast.replace_shot(self.project['id'],rid,body)
        applied=self.plans.apply(self.project['id'],rid,dict(request_id=uid(),expected_revision=self.project['revision'],draft_revision=2))['project']
        self.assertEqual(len(applied['shots']),4);self.assertEqual(applied['shots'][2]['selection']['asset_id'],self.assets[2]['id']);self.assertFalse(build_plan(applied)['issues'])
        self.assertEqual(self.model.calls,[])


if __name__=='__main__':unittest.main()
