import json
import unittest
from pathlib import Path
from unittest.mock import patch
from app.analysis.analysis_store import stable_hash, utc_now
from app.analysis.material_workbook_import import convert_card, restore_quote, import_workbook
from tests import test_material_workflow as material


class WorkbookImportTests(unittest.TestCase):
    def setUp(self):
        self.fixture=material.MaterialTests();self.fixture.setUp();self.store=self.fixture.context.analysis_store
        self.prompt=self.store.current_task_prompt()

    def tearDown(self):self.fixture.tearDown()

    def card(self,number=2,**values):
        row={label:'未明确' for _,label,*_ in __import__('app.analysis.material_schema', fromlist=['*']).DEFINITIONS}
        row.update({'知识卡ID':f'WOMEN-{number:03}','来源文件':f'{number:03}.txt','建议直接入库':'是','素材状态':'可用于召回',
            '人物需求归属':'顾客自己选衣','人物与需求原句':'上班想省心好搭。','可借鉴表达片段':'上班想省心好搭。',
            '相似模板组':'','门店地名原词':'','审核备注':'','原始完整文案':'今天顾客来挑衣服。\n上班想省心好搭。',
            '穿衣场景':'日常通勤','期望效果':'省心好搭','内容类型':'顾客到店故事'})
        row.update(values);return row

    def doc(self,card):
        text=card['原始完整文案'];now=utc_now();did=card['知识卡ID']
        with self.store.connect() as db:db.execute("INSERT INTO analysis_documents(document_id,source_type,source_ref,title,content,content_hash,created_at,updated_at) VALUES (?,'test_text',?,?,?,?,?,?)",(did,did,did,text,stable_hash(text),now,now))
        return self.store.document(did)

    def test_literal_quote_restoration_and_reject_paraphrase(self):
        self.assertEqual('上班\n想省心。',restore_quote('她说上班\n想省心。','上班想省心。'))
        with self.assertRaises(ValueError):restore_quote('她说想省心。','她想显瘦。')

    def test_sisters_needs_are_not_attached_to_teacher(self):
        card=self.card(42,人群身份='教育科研',核心困扰='身材版型不合',期望效果='显瘦修饰、舒适松弛',
            人物与需求原句='',可借鉴表达片段='',原始完整文案='姐姐是老师，\n想买几身简约耐看的衣服，\n日常上班都能穿。\n妹妹是梨形身材，\n需求是上身显瘦，\n舒服感的舒适款。')
        result=convert_card(card,self.doc(card),self.prompt);a,b=result['audience_profiles']
        self.assertEqual(['教育科研'],a['fields']['audience_identity']);self.assertEqual([],a['fields']['core_problem'])
        self.assertEqual([],b['fields']['audience_identity']);self.assertEqual(['身材版型不合'],b['fields']['core_problem'])

    def test_product_benefit_is_not_a_customer_need(self):
        card=self.card(9,内容类型='顾客走单分享')
        result=convert_card(card,self.doc(card),self.prompt)
        self.assertEqual([],result['audience_profiles'][0]['fields']['wearing_scene'])
        self.assertEqual(['日常通勤'],result['recommended_audience'][0]['fields']['wearing_scene'])

    def test_import_is_atomic_idempotent_and_archives_excluded_rows(self):
        active=self.card();invalid=self.card(5,内容类型='无效素材',建议直接入库='否',人物与需求原句='',可借鉴表达片段='',原始完整文案='无效关键词，噪声测试。')
        self.doc(active);self.doc(invalid)
        path=Path(self.fixture.fixture.tmp.name)/'input.xlsx';path.write_bytes(b'test-import-digest')
        with patch('app.analysis.material_workbook_import.read_cards',return_value=[active,invalid]):
            first=import_workbook(self.store,path,apply=True);second=import_workbook(self.store,path,apply=True)
        self.assertEqual(1,first['inserted']);self.assertEqual(0,second['inserted']);self.assertEqual(2,second['unchanged'])
        with self.store.connect() as db:
            self.assertEqual(1,db.execute('SELECT count(*) FROM document_analyses').fetchone()[0])
            self.assertEqual(2,db.execute('SELECT count(*) FROM material_workbook_imports').fetchone()[0])
            self.assertEqual(active['原始完整文案'],db.execute('SELECT content FROM analysis_documents WHERE document_id=?',(active['知识卡ID'],)).fetchone()[0])
        self.assertEqual(1,len(self.fixture.hub.catalog.knowledge()))

    def test_bad_final_row_leaves_no_partial_import(self):
        a=self.card();b=self.card(6,穿衣场景='不在字典中',原始完整文案='另一位顾客来挑衣服。')
        self.doc(a);self.doc(b);path=Path(self.fixture.fixture.tmp.name)/'input.xlsx';path.write_bytes(b'test')
        with patch('app.analysis.material_workbook_import.read_cards',return_value=[a,b]):
            with self.assertRaises(ValueError):import_workbook(self.store,path,apply=True)
        with self.store.connect() as db:self.assertEqual(0,db.execute('SELECT count(*) FROM document_analyses').fetchone()[0])

    def test_reviewed_repeated_copy_is_available_with_warning(self):
        card=self.card(2,原始完整文案='上班想省心好搭。'*6,审核备注='原文存在重复段落，保留提醒')
        self.doc(card);path=Path(self.fixture.fixture.tmp.name)/'input.xlsx';path.write_bytes(b'test-reviewed-repeat')
        with patch('app.analysis.material_workbook_import.read_cards',return_value=[card]):import_workbook(self.store,path,apply=True)
        rows=self.fixture.hub.catalog.knowledge()
        self.assertEqual(1,len(rows));self.assertIn('重复段落',rows[0]['import_metadata']['notes'])
