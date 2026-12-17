"""Run: python -m unittest -v test_video_project_stage2 (isolated DBs only)."""
import tempfile
import unittest
from pathlib import Path
from app.creation.creative_store import CreativeStore
from app.production.production_store import ProductionStore, now
from app.production.production_service import ProductionService
from app.video.video_project_store import VideoProjectStore, ProjectConflict, split_text, chars


def seed_final(creative):
    s=creative.create_session({})['session_id']; ts=now()
    with creative.connect(write=True) as db:
        db.execute("INSERT INTO creative_v2_tasks(task_id,session_id,request_key,kind,status,body_json,snapshot_json,created_at) VALUES('task',?,'key','generate','done','{}','{}',?)",(s,ts))
        db.execute("INSERT INTO creative_v2_batches(batch_id,session_id,task_id,number,created_at) VALUES('batch',?,'task',1,?)",(s,ts))
        db.execute("INSERT INTO creative_v2_drafts(draft_id,session_id,batch_id,number,name,creative_angle,plan_json) VALUES('draft',?,'batch',1,'方案','日常','{}')",(s,))
        db.execute("INSERT INTO creative_v2_versions(version_id,session_id,draft_id,number,content,method,summary,estimated_seconds,created_at) VALUES('version',?,'draft',1,'做服装这么多年，我们始终认真选货。希望每个顾客自在挑选。','generated','测试',6,?)",(s,ts))
        db.execute("UPDATE creative_v2_sessions SET title='门店理念',final_version_id='version',finalized_at=? WHERE session_id=?",(ts,s))
    return s

class Stage2(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name)
        self.creative=CreativeStore(root/'creative.db'); self.production=ProductionStore(root/'production.db')
        self.store=VideoProjectStore(self.production,self.creative)
    def project(self): return self.store.create({'name':'测试项目','script':'我们一直认真挑选衣服。希望每个顾客都能自在地挑选适合自己的衣服。'})
    def check(self,p):
        self.assertEqual(''.join(s['text'] for s in p['segments']),p['script']); elapsed=0
        for s in p['segments']:
            self.assertEqual(s['start_ms'],elapsed); offset=0
            for t in s['slots']:
                self.assertEqual(t['offset_ms'],offset); self.assertEqual(t['start_ms'],elapsed+offset); offset+=t['duration_ms']; self.assertGreater(t['duration_ms'],0)
            self.assertEqual(offset,s['duration_ms']); elapsed+=offset
        self.assertEqual(elapsed,p['duration_ms'])
    def edit(self,p,op,**kw):
        return self.store.mutate(p['id'],dict(revision=p['revision'],op=op,**kw))
    def test_split_preserves_whitespace(self):
        text=' 你好。\r\n\n 今天我们认真挑选。！？  '; self.assertEqual(''.join(split_text(text)),text)
        with self.assertRaises(ValueError): split_text('……')
    def test_create_and_list(self):
        p=self.project();self.check(p);self.assertEqual(self.store.list({'q':'测试'})['total'],1);self.assertEqual(self.store.get(p['id']),p)
        with self.assertRaises(ValueError): self.store.create({'script':'！？'})

    def test_subtitle_style_persists_without_invalidating_matching_revision(self):
        p=self.project();style=dict(font='kaiti',size=72,color='#ffcc00')
        updated=self.edit(p,'subtitle_style',style=style)
        self.assertEqual(updated['subtitle_style'],dict(font='kaiti',size=72,color='#FFCC00'))
        self.assertEqual(updated['revision'],p['revision']);self.assertEqual(updated['shots'],p['shots'])
        self.assertEqual(self.store.get(p['id'])['subtitle_style'],updated['subtitle_style'])
        for invalid in [dict(font='custom'),dict(size=0),dict(size=True),dict(color='red')]:
            with self.assertRaises(ValueError):self.edit(p,'subtitle_style',style=invalid)
    def test_workspace_scope_filters(self):
        self.project()
        sid=seed_final(self.creative)
        self.store.create({'source_session_id':sid,'source_version_id':'version'})
        self.assertEqual(self.store.list({'scope':'manual'})['total'],1)
        self.assertEqual(self.store.list({'scope':'final'})['total'],1)
        self.assertEqual(self.store.list({'scope':'incomplete'})['total'],2)
        self.assertEqual(self.store.list({'scope':'complete'})['total'],0)
        self.assertEqual(self.store.list({'scope':'manual','q':'not found'})['total'],0)
        with self.assertRaises(ValueError): self.store.list({'scope':'invalid'})
    def test_final_snapshot(self):
        sid=seed_final(self.creative); self.assertEqual(self.store.sources({'q':'门店'})['total'],1)
        p=self.store.create({'source_session_id':sid,'source_version_id':'version'});self.check(p)
        with self.creative.connect(write=True) as db: db.execute('UPDATE creative_v2_sessions SET final_version_id=NULL WHERE session_id=?',(sid,))
        self.assertEqual(self.store.get(p['id'])['script'],p['script'])
        with self.assertRaises(ProjectConflict): self.store.create({'source_session_id':sid,'source_version_id':'version'})
    def test_segment_operations(self):
        p=self.project();s=p['segments'][0];total=p['duration_ms'];p=self.edit(p,'split_segment',segment_id=s['id'],at=4);self.check(p);self.assertEqual(p['duration_ms'],total)
        p=self.edit(p,'merge_segment',segment_id=s['id']);self.check(p);self.assertEqual(p['duration_ms'],total)
        p=self.edit(p,'segment_duration',segment_id=s['id'],duration_ms=7111);self.check(p);self.assertEqual(p['segments'][0]['duration_ms'],7111)
    def test_slot_operations(self):
        p=self.project();s=p['segments'][0];t=s['slots'][0];kw=dict(segment_id=s['id'],slot_id=t['id']);total=p['duration_ms']
        p=self.edit(p,'split_slot',**kw,duration_ms=400);self.check(p);p=self.edit(p,'resize_slots',**kw,duration_ms=600);self.check(p);p=self.edit(p,'merge_slot',**kw);self.check(p);self.assertEqual(p['duration_ms'],total)
    def test_conflict_and_invalid_transaction(self):
        p=self.project();s=p['segments'][0];n=self.edit(p,'rename',name='改名');self.assertEqual(n['name'],'改名')
        with self.assertRaises(ProjectConflict): self.edit(p,'rename',name='旧页面')
        with self.assertRaises(ValueError): self.edit(n,'split_slot',segment_id=s['id'],slot_id=s['slots'][0]['id'],duration_ms=0)
        self.assertEqual(self.store.get(p['id']),n)
    def test_delete_cascade(self):
        p=self.project();self.edit(p,'delete');self.assertEqual(self.store.list({})['total'],0)
        with self.production.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM video_shot_slots').fetchone()[0],0)
    def test_migration_preserves_assets(self):
        with self.production.connect(True) as db: db.execute("INSERT INTO video_assets(id,fingerprint,name,path,metadata,created_at) VALUES('a','f','raw','assets/raw.mp4','{}',?)",(now(),))
        VideoProjectStore(self.production,self.creative)
        with self.production.connect() as db:
            self.assertEqual(db.execute('SELECT name FROM video_assets').fetchone()[0],'raw');self.assertTrue({1,2}.issubset({r[0] for r in db.execute('SELECT version FROM production_migrations')}))

if __name__=='__main__': unittest.main()
