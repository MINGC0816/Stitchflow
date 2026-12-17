import json
import tempfile
import unittest
import uuid
from pathlib import Path

from app.analysis.analysis_store import AnalysisStore, stable_hash, utc_now
from app.legacy.strategy_service import StrategyService
from app.legacy.strategy_store import StrategyStore


def result(primary='痛点共鸣', category='上装', audience='通勤女性', need='省心'):
    return {
        'fashion_domain': {
            'products': [{'primary_category': category}],
            'target_audiences': [audience], 'pain_points': ['每天搭配困难'],
            'consumer_needs': {'functional': [need], 'emotional': []},
        },
        'copywriting': {
            'primary_strategy': primary, 'creative_angle': '从具体困难切入',
            'reusable_technique': '先说穿搭困难，再给商品解法',
            'structure': [{'role': '痛点引入', 'text': '不知道穿什么'}],
        },
    }


class FakeLLM:
    def __init__(self): self.allow_match=True

    def get(self, include_key=False):
        return {'base_url':'https://example.test/v1','api_key':'test-key','model':'fake',
                'temperature':0.2,'max_tokens':8000,'timeout_seconds':30}

    def chat(self, messages, token_limit=None, overrides=None):
        system, payload = messages[0]['content'], json.loads(messages[1]['content'])
        if '策略分类专家' in system:
            return json.dumps({'matches':[{'strategy_id':item['strategy_id'],'matched':self.allow_match,
                'confidence':0.91 if self.allow_match else 0.2,'reason':'切入方式、说服逻辑和结构一致' if self.allow_match else '创作机制不同'}
                for item in payload['candidate_strategies'][:1]]},ensure_ascii=False)
        if '维护专家' in system:
            ids=[item['sample_id'] for item in payload['remaining_sources']]
            return json.dumps({'insufficient':False,'strategy':self.card(ids,'删除来源后重新归纳')},ensure_ascii=False)
        if '策略库编辑' in system:
            ids=list(dict.fromkeys(x for card in payload for x in card['source_sample_ids']))
            return json.dumps({'strategies':[self.card(ids)]},ensure_ascii=False)
        ids=[item['sample_id'] for item in payload]
        return json.dumps({'strategies':[self.card(ids)]},ensure_ascii=False)

    @staticmethod
    def card(ids, logic='先描述具体穿搭困难，再引出商品解决方案'):
        return {'strategy_name':'日常穿搭困难切入法','primary_strategy':'痛点共鸣',
            'applicable_categories':['上装'],'applicable_audiences':['通勤女性'],
            'applicable_needs':['省心'],'creative_logic':logic,
            'templates':[{'template_name':'穿搭困扰解决模板',
                'structure':['提出具体困难','引入商品','解释解决价值'],
                'hook_patterns':['每天上班都不知道穿什么？'],
                'writing_guidelines':['必须给出具体生活场景'],
                'source_sample_ids':ids}], 'source_sample_ids':ids}


class StrategyModuleTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.db=Path(self.temp.name)/'test.db'
        AnalysisStore(self.db)
        self.store=StrategyStore(self.db)
        prompt_dir=Path(__file__).resolve().parents[1]/'prompts'
        self.llm=FakeLLM()
        self.service=StrategyService(self.store,self.llm,prompt_dir)
        self.analysis_ids=[]
        for number in (1,2): self.analysis_ids.append(self.insert_analysis(f'doc_{number}'))

    def tearDown(self): self.temp.cleanup()

    def insert_analysis(self,document_id):
        analysis_id=uuid.uuid4().hex; task_id=uuid.uuid4().hex; now=utc_now(); body=result()
        with self.store.connect() as db:
            db.execute('''INSERT INTO analysis_documents
                (document_id,source_type,source_ref,title,content,content_hash,metadata_json,created_at,updated_at)
                VALUES (?,'test_json',?,?,?,?,'{}',?,?)''',
                (document_id,document_id,document_id,'原始文案 '+document_id,stable_hash(document_id),now,now))
            db.execute('''INSERT INTO analysis_prompt_versions
                (prompt_hash,version,prompt_text,is_active,created_at) VALUES ('p','1','prompt',1,?)
                ON CONFLICT(prompt_hash) DO NOTHING''',(now,))
            db.execute('''INSERT INTO analysis_tasks
                (task_id,document_id,content_hash,prompt_hash,config_hash,config_json,status,stage,created_at)
                VALUES (?,?,?,'p','c','{}','done','done',?)''',(task_id,document_id,stable_hash(document_id),now))
            db.execute('''INSERT INTO document_analyses
                (analysis_id,task_id,document_id,content_hash,prompt_hash,prompt_version,config_hash,
                 model,parameters_json,raw_response,result_json,validation_json,latency_ms,created_at)
                VALUES (?,?,?,?,'p','1','c','fake','{}','{}',?,'{}',1,?)''',
                (analysis_id,task_id,document_id,stable_hash(document_id),json.dumps(body,ensure_ascii=False),now))
        return analysis_id

    def run_initialization(self):
        queued=self.service.queue_initialize(submit=False)
        self.assertTrue(queued['queued'])
        outcome=self.service.run_task(queued['task_id'])
        self.assertEqual('done',outcome['status'])
        return self.store.card('ST001')

    def test_initialize_is_idempotent_and_keeps_relations(self):
        card=self.run_initialization()
        self.assertEqual(2,card['support_count'])
        self.assertEqual(1,len(card['templates']))
        self.assertEqual({'doc_1','doc_2'},set(card['templates'][0]['source_document_ids']))
        self.assertEqual({'doc_1','doc_2'},{x['document_id'] for x in card['sources']})
        duplicate=self.service.queue_initialize(submit=False)
        self.assertFalse(duplicate['queued'])
        self.assertEqual(1,self.store.list_cards()['total'])

    def test_incremental_match_links_multiple_lifecycle_steps(self):
        self.run_initialization()
        third=self.insert_analysis('doc_3')
        queued=self.service.on_analysis_completed(third,submit=False)
        outcome=self.service.run_task(queued['task_id'])
        self.assertEqual(['ST001'],outcome['matched_strategy_ids'])
        self.assertEqual(3,self.store.card('ST001')['support_count'])

    def test_delete_reinduces_reviews_and_archives(self):
        self.run_initialization()
        third=self.insert_analysis('doc_3')
        task=self.service.on_analysis_completed(third,submit=False)
        self.service.run_task(task['task_id'])
        removed=self.service.delete_document('doc_3',submit=False)
        re_task=removed['reinduction_tasks'][0]['task_id']
        self.service.run_task(re_task)
        card=self.store.card('ST001')
        self.assertEqual(2,card['support_count'])
        self.assertEqual(2,card['version'])
        self.service.delete_document('doc_2',submit=False)
        self.assertEqual('review',self.store.card('ST001')['status'])
        self.service.delete_document('doc_1',submit=False)
        self.assertEqual('archived',self.store.card('ST001')['status'])

    def test_manual_edit_increments_version(self):
        card=self.run_initialization()
        updated=self.service.update_card('ST001',{'strategy_name':'通勤穿搭困难切入法'})
        self.assertEqual(2,updated['version'])
        self.assertEqual('通勤穿搭困难切入法',updated['strategy_name'])
        self.assertEqual(1,updated['manual_locked'])
        with self.assertRaisesRegex(ValueError,'人工维护'):
            self.store.save_card(updated,['doc_1','doc_2'],strategy_id='ST001')

    def test_delete_knowledge_card_keeps_original_document_and_task(self):
        self.run_initialization()
        with self.store.connect() as db:
            db.execute("UPDATE analysis_tasks SET analysis_id=? WHERE document_id='doc_1'", (self.analysis_ids[0],))
        self.service.delete_document('doc_1', submit=False, keep_document=True)
        with self.store.connect() as db:
            doc = db.execute("SELECT content,deleted_at FROM analysis_documents WHERE document_id='doc_1'").fetchone()
            task = db.execute("SELECT status,stage,analysis_id FROM analysis_tasks WHERE document_id='doc_1'").fetchone()
            self.assertEqual(tuple(doc), ('原始文案 doc_1', None))
            self.assertEqual(tuple(task), ('done', '知识卡已删除', None))
            self.assertIsNone(db.execute("SELECT 1 FROM document_analyses WHERE document_id='doc_1'").fetchone())
        self.assertEqual(self.store.card('ST001')['support_count'], 1)

    def test_unmatched_documents_enter_pool_and_form_new_card(self):
        self.run_initialization();self.llm.allow_match=False
        third=self.insert_analysis('doc_3')
        task=self.service.on_analysis_completed(third,submit=False)
        first=self.service.run_task(task['task_id'])
        self.assertTrue(first['candidate'])
        fourth=self.insert_analysis('doc_4')
        task=self.service.on_analysis_completed(fourth,submit=False)
        second=self.service.run_task(task['task_id'])
        self.assertTrue(second['promoted_from_pool'])
        self.assertEqual(2,self.store.list_cards()['total'])


if __name__=='__main__': unittest.main()
