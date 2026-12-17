"""Positive generation contracts and actual deletion of historical commentary."""
import json
from contextlib import closing
import tempfile
import sqlite3
import unittest
from pathlib import Path

from app.shared.visual_knowledge import KNOWLEDGE_STYLE
from app.shared.visual_knowledge_migration import RETIRED_FIELDS, TARGETS, VERSION, migrate
from app.reference_av import reference_av_learning as learning, reference_av_visual as visual
from app.reference_av.reference_av_retrieval import PROMPT as RECALL
from app.reference_av.reference_av_store import ReferenceAVStore
from app.production.production_visual import PROMPT as RAW, parse_clips
from app.video import video_visual_planning as planning


class KnowledgeContractTests(unittest.TestCase):
    def assert_current(self, value):
        if isinstance(value, dict):
            self.assertFalse(set(value) & RETIRED_FIELDS)
            for item in value.values():
                self.assert_current(item)
        elif isinstance(value, list):
            for item in value:
                self.assert_current(item)

    def test_every_prompt_uses_positive_knowledge_contract(self):
        for prompt in (learning.SYSTEM, visual.SYSTEM, RAW, RECALL, planning.NEEDS,
                       planning.LAYOUT, planning.MATCH, planning.REVIEW, planning.RANK):
            with self.subTest(prompt=prompt[:30]):
                self.assertIn(KNOWLEDGE_STYLE, prompt)
                for field in RETIRED_FIELDS:
                    self.assertNotIn('"'+field+'"', prompt)

    def test_raw_response_exposes_positive_suggestions_only(self):
        frames=[{'frame_id':'F1','timestamp_ms':0},{'frame_id':'F2','timestamp_ms':1500}]
        row=dict(start_frame_id='F1',end_frame_id='F2',evidence_frame_ids=['F1','F2'],
                 action='翻看衣物',scene='门店',subjects=['手','衣服'],shot_size='近景',
                 suitable_contents=[{'content':'对品质认真把关','experience_ids':['K1']}],
                 usage_conditions='old restrictions',quality_issues=['old issue'],
                 applicability_limits='old boundary')
        clips=parse_clips({'clips':[row]},frames,'S1',[{'id':'K1'}])
        self.assert_current(clips)
        self.assertEqual(clips[0]['suitable_contents'],row['suitable_contents'])
        self.assertNotIn('action',clips[0])
        self.assertNotIn('scene',clips[0])
        self.assertEqual((clips[0]['start_ms'],clips[0]['end_ms']),(0,1500))

    def test_migration_deletes_all_stored_copies_and_preserves_user_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'knowledge.db'
            old={'method':'细节特写支撑品质态度','start_ms':100,'end_ms':3000,
                 'nested':[{'conditions':'old boundary','uncertainty':'old commentary',
                            'transferable_experience':'暂不建议迁移'}]}
            original=json.dumps(old)
            user_input=json.dumps({'brief':'保留用户要求','conditions':['只用门店画面']})
            with closing(sqlite3.connect(path)) as db, db:
                for table,columns in TARGETS.items():
                    fields=','.join('"'+col+'" TEXT' for col in columns)
                    if table=='video_visual_plan_runs':fields+=',input_json TEXT'
                    db.execute(f'CREATE TABLE "{table}"({fields})')
                    values=[original for _ in columns]
                    if table=='video_visual_plan_runs':values.append(user_input)
                    db.execute(f'INSERT INTO "{table}" VALUES({",".join("?" for _ in values)})',values)
            self.assertGreater(migrate(path),0)
            with closing(sqlite3.connect(path)) as db, db:
                for table,columns in TARGETS.items():
                    for column in columns:
                        cleaned=json.loads(db.execute(f'SELECT "{column}" FROM "{table}"').fetchone()[0])
                        self.assert_current(cleaned)
                        self.assertEqual(cleaned['start_ms'],100)
                        self.assertEqual(cleaned['method'],old['method'])
                        self.assertEqual(cleaned['nested'][0]['transferable_experience'],'')
                self.assertEqual(db.execute('SELECT input_json FROM video_visual_plan_runs').fetchone()[0],user_input)
            backup=path.parent/'migrations'/VERSION/path.name
            with closing(sqlite3.connect(backup)) as db:
                self.assertEqual(db.execute('SELECT original_body FROM av_visual_segments').fetchone()[0],original)
            before=backup.read_bytes()
            self.assertEqual(migrate(path),0)
            self.assertEqual(backup.read_bytes(),before)

    def test_existing_reference_store_is_migrated_before_read(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'reference.db'
            store=ReferenceAVStore(path)
            source,_=store.create('source',{})
            lid,_=store.learning_create(source,'source','fixture','old-version')
            store.learning_update(lid,'running','fixture')
            store.learning_finish(lid,[{'segment_id':'V1','visual_facts':'翻看衣物',
                'transferable_experience':'用手部近景承接对细节的重视','review_status':'candidate'}],[],1)
            rid,_=store.visual_create(source,{},[{'window_id':'W1','shot_id':'S0001','frames':[]}],visual.ALGORITHM)
            with store.db() as db:
                db.execute('DELETE FROM visual_knowledge_migrations')
                body=json.loads(db.execute('SELECT body FROM av_visual_segments').fetchone()[0])
                body.update(applicability_limits='old boundary')
                raw=json.dumps(body)
                db.execute('UPDATE av_visual_segments SET body=?,original_body=?',(raw,raw))
                db.execute('UPDATE av_visual_shots SET windows_json=?',
                           (json.dumps([{'window_id':'W1','limitations':'old commentary'}]),))
            store=ReferenceAVStore(path)
            self.assert_current(store.learning_get(lid))
            self.assert_current(store.visual_get(rid))
            self.assert_current(store.learning_edit(lid,'visual','V1',{'review_status':'verified'}))
            with store.db() as db:
                self.assert_current(json.loads(db.execute('SELECT original_body FROM av_visual_segments').fetchone()[0]))
            with self.assertRaisesRegex(ValueError,'修正字段无效'):
                store.learning_edit(lid,'visual','V1',{'applicability_limits':'new boundary'})

    def test_existing_production_store_is_migrated_before_read(self):
        from app.production.production_store import ProductionStore
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'production.db'
            with closing(sqlite3.connect(path)) as db, db:
                db.execute('CREATE TABLE production_visual_clips(body TEXT)')
                db.execute('INSERT INTO production_visual_clips VALUES(?)',
                           (json.dumps({'action':'翻看衣物','quality_issues':['old issue']}),))
            store=ProductionStore(path)
            with store.connect() as db:
                self.assertEqual(json.loads(db.execute('SELECT body FROM production_visual_clips').fetchone()[0]),
                                 {'action':'翻看衣物'})

    def test_invalid_history_aborts_without_partial_deletion(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'broken.db'
            raw=json.dumps({'method':'保留知识','conditions':'old boundary'})
            with closing(sqlite3.connect(path)) as db, db:
                db.execute('CREATE TABLE production_visual_clips(body TEXT)')
                db.executemany('INSERT INTO production_visual_clips VALUES(?)',[(raw,),('invalid json',)])
            with self.assertRaises(ValueError):migrate(path)
            with closing(sqlite3.connect(path)) as db, db:
                self.assertEqual(db.execute('SELECT body FROM production_visual_clips ORDER BY rowid LIMIT 1').fetchone()[0],raw)


if __name__=='__main__':
    unittest.main()
