"""Candidate source quotas and recent-draft weighting, without model requests."""
import copy
import json
from contextlib import contextmanager
from pathlib import Path
import sqlite3
import tempfile
import unittest

from app.video.video_material_diversity import annotate,balanced_pool,recent_usage
from app.video.video_fast_matching import assemble
from app.video.video_story_template import candidates,TEMPLATE_ID
from tests.test_store_story_template import clip


def unit(duration=12000):
    return dict(unit_id='U1',phase='main',segment_ids=['S1'],original_text='展示和整理衣物',estimated_start_ms=0,estimated_end_ms=duration)


class CandidateDiversityTests(unittest.TestCase):
    def test_different_sources_receive_slots_before_extra_ranges(self):
        rows=[dict(clip('crowded:'+str(i),'main',20000),asset_id='crowded') for i in range(8)]
        rows += [clip('source:'+str(i),'main',14000) for i in range(15)]
        pool=balanced_pool(unit(),candidates(unit(),rows,limit=None),12,'task')
        self.assertEqual(len(pool),12);self.assertEqual(len({c['asset_id'] for c in pool}),12)

    def test_duplicate_content_and_nested_ranges_free_slots_before_truncation(self):
        parent=clip('a','main',15000);child=dict(clip('child','main',5000),asset_id='a')
        duplicate=dict(clip('duplicate','main',14000),content_group_id=parent['content_group_id'])
        independent=clip('b','main',14000)
        pool=balanced_pool(unit(),[parent,child,duplicate,independent],3,'task')
        self.assertEqual(len(pool),2);self.assertEqual(len({c['content_group_id'] for c in pool}),2)

    def test_small_library_uses_independent_ranges_in_later_rounds(self):
        first=clip('a1','main',6000);second=dict(clip('a2','main',6000,start=6000),asset_id=first['asset_id']);other=clip('b','main',12000)
        pool=balanced_pool(unit(),[first,second,other],12,'task')
        self.assertEqual(len(pool),3);self.assertEqual(len({c['asset_id'] for c in pool[:2]}),2)

    def test_seed_rotates_true_ties_and_replays_stably(self):
        rows=[clip('source:'+str(i),'main',12000) for i in range(8)]
        first=lambda seed:balanced_pool(unit(),rows,3,seed)[0]['clip_id']
        self.assertEqual(first('same'),first('same'));self.assertGreater(len({first(str(i)) for i in range(10)}),1)

    def test_recent_sources_and_content_are_weighted_and_remain_available(self):
        old=clip('old','main',12000);new=clip('new','main',12000)
        usage=dict(assets={'old':5},groups={'content:old':5},keys={})
        rows=[annotate(c,usage) for c in [old,new]]
        self.assertEqual(balanced_pool(unit(),rows,1,'seed')[0]['clip_id'],'new')
        self.assertEqual(len(balanced_pool(unit(),rows,12,'seed')),2)
        pools={'U1':[dict(c,continuous_process=True) for c in rows]};p=dict(template_id=TEMPLATE_ID,duration_ms=12000,shots=[])
        result=assemble(p,[unit()],pools,rows)
        self.assertTrue(result['plan_complete']);self.assertEqual(result['shots'][0]['clip_id'],'new')
        fallback=assemble(p,[unit()],{'U1':[dict(rows[0],continuous_process=True)]},rows[:1])
        self.assertTrue(fallback['plan_complete']);self.assertEqual(fallback['shots'][0]['clip_id'],'old')
        explicit=assemble(p,[unit()],pools,rows,{'U1':['old']})
        self.assertTrue(explicit['plan_complete']);self.assertEqual(explicit['shots'][0]['clip_id'],'old')

    def test_directory_process_flag_does_not_exclude_equally_relevant_old_analysis(self):
        process=annotate(dict(clip('process','main',12000),source_directory='D:/高新店/打包熨烫视频/one.mov'),dict(assets={'process':5}))
        shop=annotate(dict(clip('shop','main',12000),template_roles=[]),{})
        self.assertEqual(balanced_pool(unit(),[shop,process],2,'seed')[0]['clip_id'],'shop')
        result=assemble(dict(template_id=TEMPLATE_ID,duration_ms=12000,shots=[]),[unit()],{'U1':[dict(c,continuous_process=True) for c in [shop,process]]},[shop,process])
        self.assertEqual(result['shots'][0]['clip_id'],'shop');self.assertTrue(result['plan_complete'])

    def test_new_uploads_with_explicit_main_role_join_process_pool(self):
        uploaded=annotate(clip('uploaded','main',12000),{})
        self.assertTrue(uploaded['template_process_source'])

    def test_opening_reserves_space_people_and_outfits_before_more_displays(self):
        rows=[dict(clip('display:'+str(i),'opening',20000),visual_content='双手展开针织上衣，近看领口纹理。') for i in range(15)]
        space=dict(clip('space','opening',4000),visual_content='镜头横移展开接待柜台与店内标志墙。',recent_asset_usage=10)
        people=dict(clip('people','opening',3500),visual_content='女子从衣架旁转身走来，店内有人自然交流。',recent_asset_usage=10)
        outfit=dict(clip('outfit','opening',5000),visual_content='人台上的整套搭配在镜头中清楚展开。')
        pool=balanced_pool(dict(unit(),phase='opening'),[*rows,space,people,outfit],6,'seed')
        self.assertTrue({'space','people','outfit'}<={c['clip_id'] for c in pool})
        self.assertEqual(len({c['clip_id'] for c in pool}),6)

    def test_closing_keeps_real_handover_despite_display_majority_and_usage(self):
        rows=[dict(clip('display:'+str(i),'closing',18000),visual_content='双手整理整套外套和长裤，逐件展开陈列。') for i in range(18)]
        handover=dict(clip('handover','closing',7304),visual_content='女子走近柜台，接袋提起转身，工作人员抬手送别。',recent_asset_usage=15,recent_content_usage=15)
        pool=balanced_pool(dict(unit(),phase='closing'),[*rows,handover],12,'latest')
        self.assertEqual(len(pool),12);self.assertIn('handover',{c['clip_id'] for c in pool})
        self.assertEqual(len({c['asset_id'] for c in pool}),12)

    def test_main_keeps_care_and_packing_with_display_available(self):
        rows=[dict(clip('display:'+str(i),'main',18000),visual_content='双手展开针织衣物，翻看袖口和领口。') for i in range(18)]
        care=dict(clip('care','main',8000),visual_content='工作人员收袖、对折，将外套折叠摆齐。')
        packing=dict(clip('packing','main',8000),visual_content='双手将衣物装入购物袋，整理提带。')
        pool=balanced_pool(unit(),[*rows,care,packing],12,'latest')
        self.assertTrue({'care','packing'}<={c['clip_id'] for c in pool})

    def test_background_counter_and_garment_smoothing_keep_display_role(self):
        from app.video.video_story_template import action_role
        display=dict(clip('display','closing',10000),visual_content='双手抚平毛衣并翻开领口，背景可见收银台和包装纸。')
        parcel=dict(display,visual_content='米色包裹放在桌上，双手拿记号笔写字，随后集中到地面。')
        self.assertEqual(action_role(display),'display');self.assertEqual(action_role(parcel),'parcel')
        device=dict(display,visual_content='黑色手持扫描器与白色卷曲纸条进入前景，后方横放键盘。')
        self.assertEqual(action_role(device),'display')
        self.assertEqual(action_role(dict(device,visual_content='工作人员拿扫描器扫描商品吊牌的条码，随后收款。')),'checkout')

    def test_retail_and_parcel_stories_use_their_actual_business_actions(self):
        from app.video.video_story_template import story_footage
        retail=dict(clip('retail','main',8000),visual_content='双手将选好的外套折叠收齐。')
        parcel=dict(clip('parcel','main',8000),visual_content='黑色包裹放在桌上，工作人员用记号笔书写。')
        rows=[retail,parcel]
        self.assertEqual(story_footage(dict(script='顾客试完留下两件，临走说下次新款发给她。'),rows),[retail])
        self.assertEqual(story_footage(dict(script='今天把这些订单打包发货。'),rows),rows)
        self.assertEqual(story_footage(dict(script='顾客带走两件。'),[parcel]),[parcel])

    def test_care_reservation_prefers_a_viewable_action_over_a_one_second_tail(self):
        from app.video.video_story_template import action_role
        short=dict(clip('short','main',1034),visual_content='双手对折裤腿并抚平。')
        full=dict(clip('full','main',4702),visual_content='双手展示裤装，随后向腰头方向翻折放开。')
        self.assertEqual(action_role(full),'care')
        pool=balanced_pool(unit(),[short,full],1,'seed')
        self.assertEqual(pool[0]['clip_id'],'full')

    def test_related_content_in_another_source_receives_history_weight(self):
        c=clip('new-source','main',12000);c['content_conflicts']=['old-key']
        weighted=annotate(c,dict(assets={},groups={},keys={'old-key':4}))
        self.assertEqual(weighted['recent_content_usage'],4);self.assertEqual(weighted['recent_asset_usage'],0)


class RecentUsageTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup);self.path=Path(folder.name)/'history.db'
        self.project=dict(store_id='gaoxin',template_id=TEMPLATE_ID,aspect_ratio='9:16')
        with self.connect() as db:
            db.executescript('CREATE TABLE video_projects(id TEXT PRIMARY KEY,revision INTEGER DEFAULT 1); CREATE TABLE video_visual_plan_runs(id TEXT,project_id TEXT,created_at TEXT,status TEXT,input_json TEXT,body TEXT); CREATE TABLE video_visual_plan_events(project_id TEXT,plan_id TEXT,kind TEXT); CREATE TABLE video_editor_shots(project_id TEXT,body TEXT); CREATE TABLE video_editor_state(project_id TEXT,revision INTEGER);')

    @contextmanager
    def connect(self):
        db=sqlite3.connect(self.path);db.row_factory=sqlite3.Row
        try:
            with db:yield db
        finally:db.close()

    def add(self,jid,pid,created,asset,**overrides):
        p=dict(self.project,**overrides);items=[dict(kind='shot',asset_id=asset,visual_group_id='group:'+asset,visual_key='key:'+asset)]*3
        with self.connect() as db:
            db.execute('INSERT OR IGNORE INTO video_projects(id) VALUES(?)',(pid,))
            db.execute('INSERT INTO video_visual_plan_runs VALUES(?,?,?,?,?,?)',(jid,pid,created,'done',json.dumps(dict(project=p)),json.dumps(dict(items=items))))

    def test_scope_latest_per_project_and_unique_usage_per_draft(self):
        self.add('a-old','a','01','old');self.add('a-new','a','03','latest');self.add('b','b','02','previous')
        self.add('other-store','c','04','other-store',store_id='jingsilu');self.add('other-template','d','05','other-template',template_id='other');self.add('other-ratio','e','06','other-ratio',aspect_ratio='16:9')
        usage=recent_usage(self,self.project)
        self.assertEqual(usage['job_ids'],['a-new','b']);self.assertEqual(usage['assets'],{'latest':5,'previous':4});self.assertEqual(usage['groups']['group:latest'],5)

    def test_five_projects_and_deleted_projects_are_excluded(self):
        for n in range(7):self.add('job'+str(n),'project'+str(n),str(n),'asset'+str(n))
        with self.connect() as db:db.execute("DELETE FROM video_projects WHERE id='project6'")
        usage=recent_usage(self,self.project)
        self.assertEqual(usage['job_ids'],['job5','job4','job3','job2','job1']);self.assertEqual(usage['assets']['asset5'],5);self.assertEqual(usage['assets']['asset1'],1)

    def test_adopted_project_uses_current_manual_selection(self):
        self.add('adopted','project','01','original')
        with self.connect() as db:
            db.execute("INSERT INTO video_visual_plan_events VALUES('project','adopted','apply')")
            db.execute("UPDATE video_projects SET revision=2 WHERE id='project'")
            db.execute("INSERT INTO video_editor_state VALUES('project',2)")
            db.execute('INSERT INTO video_editor_shots VALUES(?,?)',('project',json.dumps(dict(selection=dict(asset_id='edited'),visual_group_id='edited-content',visual_key='edited-key'))))
        usage=recent_usage(self,self.project)
        self.assertEqual(usage['assets'],{'edited':5});self.assertEqual(usage['groups'],{'edited-content':5})


if __name__=='__main__':unittest.main()
