"""Reverse-intent contracts using synthetic frame identities and no services."""
import copy
import unittest
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

from app.production.production_content_v2 import parse_usage,parse_queries
from app.production.production_intents import VERSION, clean_prose, experience_input
from app.production.production_service import ProductionService
from app.shared.vector_index_v2 import VectorIndex
from tests.test_vector_index_v2 import NumericClient,doc


class IntentTests(unittest.TestCase):
    def setUp(self):
        self.frames=[dict(frame_id=f'F{i+1:06d}',frame_index=i,relative_pts=i*1000,time_base='1/1000') for i in range(3)]
        self.manifest=dict(run_id='fixture',duration_ms=3000,frames=self.frames,decoded_index=self.frames,
                           timeline=dict(end_ms_exact='3000'))
        self.use=dict(content='认真准备每份订单。不能据此推断防水性能。',
            visual_basis='人工标记包裹；需要人工复核。',matching_reason='逐项处理细节，把用心落实为工作。',
            editing_method='按整理、贴签、标记连接。',experience_ids=['E1'],evidence_frame_ids=['F000002'])
        self.body=dict(quality_observations=[],clips=[dict(start_frame_id='F000001',end_frame_id='F000003',
            visual_content='双手整理袋口、贴签并标记包裹。',suitable_contents=[self.use])])
        self.retrieval=dict(experiences=[dict(global_id='E1')],matches=[dict(query_id='Q1',experience_ids=['E1'])])
        self.queries=[dict(query_id='Q1',start_frame_index=0,end_frame_index=2)]

    def parse(self,body=None):
        return parse_usage(body or self.body,self.manifest,self.frames,'analysis','asset',self.retrieval,self.queries)

    def test_same_call_preserves_garment_identity_and_action_cadence(self):
        self.body['clips'][0].update(garment=dict(local_id='G1',description='米白绞花上衣搭配灰色长裤'),presentation=dict(action='fold',pace='slow'))
        c=self.parse()['clips'][0]
        self.assertEqual(c['garment'],dict(local_id='G1',description='米白绞花上衣搭配灰色长裤'))
        self.assertEqual(c['presentation'],dict(action='fold',pace='slow'))
        self.body['clips'][0].update(garment=None,presentation={'action':'unrecognized'})
        self.assertEqual(len(self.parse()['clips']),1)

    def test_intent_has_support_transfer_editing_provenance_and_local_cleanup(self):
        result=self.parse();use=result['clips'][0]['suitable_contents'][0]
        self.assertEqual(result['knowledge_version'],VERSION)
        self.assertEqual(use['content'],'认真准备每份订单。')
        self.assertEqual(use['visual_basis'],'人工标记包裹；')
        self.assertEqual(result['cleanup']['removed_sentence_count'],2)
        self.assertEqual(use['experience_ids'],['E1'])
        self.assertEqual((result['clips'][0]['start_ms'],result['clips'][0]['end_ms']),(0,3000))

    def test_complete_sentence_removal_preserves_useful_descriptors(self):
        value='人工挑选不同颜色的无袖上衣。需谨慎使用。展示不对称领口与不透明面料。'
        cleaned,count=clean_prose(value)
        self.assertEqual(cleaned,'人工挑选不同颜色的无袖上衣。展示不对称领口与不透明面料。')
        self.assertEqual(count,1)

    def test_empty_cleaned_intent_is_skipped_while_visual_range_remains(self):
        self.use['content']='不能据此推断商品数量。'
        result=self.parse()
        self.assertEqual(result['clips'][0]['suitable_contents'],[])

    def test_visual_query_uses_the_same_local_sentence_cleanup(self):
        query=dict(query_id='Q1',start_frame_id='F000001',end_frame_id='F000003',
                   visual_query='工作人员逐件展开衣物并抚平边缘。需要人工复核。')
        result=parse_queries(dict(queries=[query],quality_observations=[]),self.manifest,self.frames)
        self.assertEqual(result['queries'][0]['visual_query'],'工作人员逐件展开衣物并抚平边缘。')

    def test_new_contract_requires_method_and_checks_real_reference_association(self):
        bad=copy.deepcopy(self.body);bad['clips'][0]['suitable_contents'][0].pop('editing_method')
        with self.assertRaises(ValueError):self.parse(bad)
        self.retrieval['matches'][0]['experience_ids']=[]
        with self.assertRaisesRegex(ValueError,'本次召回'):self.parse()

    def test_recalled_method_can_transfer_to_another_real_range_in_the_same_asset(self):
        self.queries[0].update(start_frame_index=0,end_frame_index=0)
        parsed=self.parse()
        use=parsed['clips'][0]['suitable_contents'][0]
        self.assertEqual(use['experience_ids'],['E1'])
        self.assertEqual(use['evidence_frame_ids'],['F000002'])

    def test_source_experience_keeps_method_and_original_words_separately(self):
        source=dict(global_id='E1',original_text='不用急着选。',visual_method='逐件整理',
                    matching_reason='连续动作承接用心',applicability='旧限制',frame_ids=['reference:F1'])
        payload=experience_input(source)
        self.assertEqual(payload['original_text'],source['original_text'])
        self.assertEqual(payload['visual_method'],'逐件整理')
        self.assertNotIn('applicability',payload);self.assertNotIn('frame_ids',payload)


class ResetTests(unittest.TestCase):
    def test_reset_removes_production_knowledge_and_preserves_media_projects_and_reference_index(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);service=ProductionService(root);rid='a'*32
            source=service.root/'assets/source.mp4';source.write_bytes(b'original-media')
            analysis=service.root/'visual'/rid;analysis.mkdir(parents=True);(analysis/'observations.json').write_text('{}')
            plan=service.root/'visual/plans/draft.json';plan.parent.mkdir();plan.write_text('saved draft')
            with service.store.connect(True) as db:
                db.executescript('''CREATE TABLE production_visual_runs(id TEXT,status TEXT);
                    CREATE TABLE production_visual_clips(analysis_id TEXT,body TEXT);
                    CREATE TABLE production_clip_search_runs(id TEXT);
                    CREATE TABLE saved_project(id TEXT,body TEXT);''')
                db.execute('INSERT INTO production_visual_runs VALUES(?,?)',(rid,'done'))
                db.execute('INSERT INTO production_visual_clips VALUES(?,?)',(rid,'{}'))
                db.execute("INSERT INTO production_clip_search_runs VALUES('search')")
                db.execute('INSERT INTO saved_project VALUES(?,?)',('project',json.dumps(dict(asset='source.mp4',start=3000,end=6000))))
            index=VectorIndex(root/'video_match_v2_vectors.db');client=NumericClient()
            for kind in ('reference_visual','raw_usage','raw_visual'):index.build(kind,[doc(kind)],client)
            reference=index.active('reference_visual')['generation_id']
            service.visual=SimpleNamespace(v2=SimpleNamespace(index=index))
            result=service.reset_visual_knowledge()
            self.assertEqual(result['deleted']['production_visual_runs'],1)
            self.assertEqual(result['deleted_index_documents'],dict(raw_usage=1,raw_visual=1))
            self.assertEqual(source.read_bytes(),b'original-media')
            self.assertEqual(plan.read_text(),'saved draft')
            self.assertFalse(analysis.exists())
            self.assertTrue((Path(result['backup'])/'visual'/rid/'observations.json').is_file())
            self.assertEqual(index.active('reference_visual')['generation_id'],reference)
            self.assertIsNone(index.active('raw_usage'));self.assertIsNone(index.active('raw_visual'))
            with service.store.connect() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM production_visual_clips').fetchone()[0],0)
                project=json.loads(db.execute('SELECT body FROM saved_project').fetchone()[0])
                self.assertEqual(project,dict(asset='source.mp4',start=3000,end=6000))


if __name__=='__main__':unittest.main()
