"""Stage 03 tests, including real FFmpeg media; no production data is touched."""
import hashlib
import shutil
import tempfile
import unittest
from pathlib import Path
from app.creation.creative_store import CreativeStore
from app.production.production_service import ProductionService
from app.production.production_media import binary, run
from app.video.video_project_store import VideoProjectStore, ProjectConflict
from app.video.video_filmstrip import filmstrip


class Stage3(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            binary('ffmpeg'); binary('ffprobe')
        except ValueError as e:
            raise unittest.SkipTest(str(e))
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name)
        cls.files = []
        for name, pattern, seconds in [('A','testsrc2=size=320x180:rate=30',12),('B','color=blue:size=640x360:rate=25',9),('short','color=red:size=320x180:rate=30',1)]:
            path=cls.root/(name+'.mp4')
            run([binary('ffmpeg'),'-v','error','-y','-f','lavfi','-i',pattern,'-t',str(seconds),'-c:v','libx264','-threads','1','-pix_fmt','yuv420p',str(path)])
            cls.files.append(path)

    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.data=Path(temp.name)
        self.production=ProductionService(self.data)
        self.creative=CreativeStore(self.data/'creative.db')
        self.store=VideoProjectStore(self.production.store,self.creative)
        self.assets=[]
        for p in self.files:
            f=self.data/p.name;shutil.copyfile(p,f)
            self.assets.append(self.production.import_asset(f,p.name)['asset'])
        self.p=self.store.create({'script':'我们一直认真挑选衣服。希望每个顾客都能自在地挑选适合自己的衣服。'})
        self.s=self.p['segments'][0];self.t=self.s['slots'][0]

    def edit(self,op,p=None,s=None,t=None,**kw):
        p=p or self.p;s=s or self.s;t=t or self.t
        return self.store.mutate(p['id'],dict(revision=p['revision'],op=op,segment_id=s['id'],slot_id=t['id'],**kw))

    def fill(self,p=None,s=None,t=None,asset=None,start=2000):
        p=p or self.p;s=s or self.s;t=t or self.t;asset=asset or self.assets[0]
        return self.edit('select_asset',p,s,t,asset_id=asset['id'],source_start_ms=start,source_end_ms=start+t['duration_ms'],candidate_source='fixed_rules')

    def test_candidates_and_filters_no_mutation(self):
        self.production.update_asset(self.assets[0]['id'],{'name':'A.mp4','category':'门店','tags':['整理']})
        args=(self.p['id'],self.t['id'])
        recommended=self.store.candidates(*args,{})
        self.assertEqual(recommended['total'],2)
        self.assertEqual(self.store.candidates(*args,{'mode':'all'})['total'],3)
        self.assertEqual(self.store.candidates(*args,{'tag':'整理'})['total'],1)
        self.assertEqual(self.store.candidates(*args,{'q':'门店'})['total'],1)
        self.assertEqual(self.store.get(self.p['id']),self.p)
        with self.assertRaises(LookupError):self.store.candidates(self.p['id'],'wrong',{})

    def test_confirm_replace_clear_restore(self):
        p=self.fill();shot=p['segments'][0]['slots'][0]
        self.assertEqual(shot['selection']['source_start_ms'],2000)
        self.assertEqual(shot['selection']['selection_source'],'manual')
        self.assertEqual(shot['selection']['candidate_source'],'fixed_rules')
        self.assertEqual(p['filled_count'],1);self.assertEqual(p['ready_count'],1)
        self.assertEqual(self.store.list({})['items'][0]['filled_count'],1)
        reopened=VideoProjectStore(self.production.store,self.creative)
        self.assertEqual(reopened.get(p['id']),p)
        before=hashlib.sha256(self.production.path(self.assets[0]['path']).read_bytes()).hexdigest()
        p=self.fill(p,asset=self.assets[1],start=1000)
        self.assertEqual(p['segments'][0]['slots'][0]['selection']['asset_id'],self.assets[1]['id'])
        p=self.edit('clear_asset',p)
        self.assertIsNone(p['segments'][0]['slots'][0]['selection'])
        self.assertEqual(p['duration_ms'],self.p['duration_ms'])
        self.assertEqual(p['segments'][1]['start_ms'],self.p['segments'][1]['start_ms'])
        self.assertEqual(before,hashlib.sha256(self.production.path(self.assets[0]['path']).read_bytes()).hexdigest())

    def test_invalid_boundaries_and_revision(self):
        for start,end,asset in [(-1,1000,self.assets[0]),(0,1,self.assets[0]),(0,self.t['duration_ms'],self.assets[2]),(10000,10000+self.t['duration_ms'],self.assets[1])]:
            with self.assertRaises(ValueError):self.edit('select_asset',asset_id=asset['id'],source_start_ms=start,source_end_ms=end)
        with self.assertRaises(LookupError):self.edit('select_asset',asset_id='bad',source_start_ms=0,source_end_ms=self.t['duration_ms'])
        p=self.fill()
        with self.assertRaises(ProjectConflict):self.edit('clear_asset')
        self.assertEqual(self.store.get(p['id']),p)

    def test_split_and_merge_preserve_continuous_selection(self):
        p=self.fill();d=self.t['duration_ms']//2
        p=self.edit('split_slot',p,duration_ms=d);slots=p['segments'][0]['slots']
        self.assertEqual(len(slots),2)
        self.assertEqual(slots[0]['selection']['source_end_ms'],2000+d)
        self.assertEqual(slots[1]['selection']['source_start_ms'],2000+d)
        self.assertEqual(slots[1]['selection']['source_end_ms'],2000+self.t['duration_ms'])
        p=self.edit('merge_slot',p)
        self.assertEqual(p['segments'][0]['slots'][0]['selection']['source_end_ms'],2000+self.t['duration_ms'])
        self.assertEqual(p['duration_ms'],self.p['duration_ms'])

    def test_structure_protection_and_reorder(self):
        p=self.fill()
        with self.assertRaises(ValueError):self.edit('segment_duration',p,duration_ms=8000)
        with self.assertRaises(ValueError):self.edit('split_segment',p,at=4)
        p=self.edit('split_slot',p,duration_ms=500)
        s=p['segments'][0];t=s['slots'][1]
        p=self.fill(p,s,t,asset=self.assets[1],start=1000)
        with self.assertRaises(ValueError):self.edit('merge_slot',p)
        with self.assertRaises(ValueError):self.edit('resize_slots',p,duration_ms=600)
        p=self.edit('move_slot',p,direction=1)
        self.assertEqual(p['segments'][0]['slots'][0]['id'],t['id'])
        self.assertEqual(p['segments'][0]['slots'][0]['selection']['asset_id'],self.assets[1]['id'])
        self.assertEqual(p['segments'][0]['slots'][1]['id'],self.t['id'])
        self.assertEqual(p['duration_ms'],self.p['duration_ms'])

    def test_missing_asset_and_protected_reference(self):
        p=self.fill();file=self.production.path(self.assets[0]['path']);file.unlink()
        p=self.store.get(p['id']);self.assertEqual(p['filled_count'],1);self.assertEqual(p['ready_count'],0)
        self.assertEqual(p['segments'][0]['slots'][0]['selection']['status'],'missing')
        self.assertEqual(self.store.candidates(p['id'],self.t['id'],{})['total'],1)
        with self.assertRaises(ValueError):self.fill(p)
        import sqlite3
        with self.assertRaises(sqlite3.IntegrityError):
            with self.production.store.connect(True) as db: db.execute('DELETE FROM video_assets WHERE id=?',(self.assets[0]['id'],))
        self.edit('delete',p)
        with self.production.store.connect() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM video_shot_selections').fetchone()[0],0)

    def test_candidate_used_priority_and_project_isolation(self):
        p=self.fill();s=p['segments'][1];t=s['slots'][0]
        rows=self.store.candidates(p['id'],t['id'],{})['items']
        self.assertTrue(rows[-1]['used_in_project']);self.assertEqual(rows[-1]['id'],self.assets[0]['id'])
        other=self.store.create({'script':'一个独立的项目。'})
        with self.assertRaises(LookupError):self.store.candidates(other['id'],self.t['id'],{})
        with self.assertRaises(LookupError):self.edit('clear_asset',other)

    def test_upgrade_existing_stage2_database(self):
        # Remove only the newly-added table/migration from the isolated fixture,
        # reproducing the stage-02 schema with existing projects and assets.
        with self.production.store.connect(True) as db:
            db.execute('DROP TABLE video_shot_selections')
            db.execute('DELETE FROM production_migrations WHERE version=3')
        upgraded=VideoProjectStore(self.production.store,self.creative)
        self.assertEqual(upgraded.get(self.p['id']),self.p)
        with self.production.store.connect() as db:
            self.assertEqual([r[0] for r in db.execute('SELECT version FROM production_migrations ORDER BY version')],[1,2,3])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM video_assets').fetchone()[0],3)
        VideoProjectStore(self.production.store,self.creative)
        self.assertEqual(upgraded.get(self.p['id']),self.p)

    def test_filmstrip_cache_real_frames(self):
        path=filmstrip(self.store,self.assets[0]['id'])
        self.assertTrue(path.is_file())
        self.assertEqual(path,filmstrip(self.store,self.assets[0]['id']))
        import json
        data=json.loads(run([binary('ffprobe'),'-v','error','-show_streams','-of','json',str(path)]))
        self.assertEqual((data['streams'][0]['width'],data['streams'][0]['height']),(640,142))
        self.assertTrue(len(path.read_bytes())>1000)

if __name__=='__main__':unittest.main()
