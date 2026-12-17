from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.analysis.analysis_relations import AnalysisRelationStore
from app.analysis.analysis_service import AnalysisService
from app.analysis.analysis_store import AnalysisStore


class AnalysisRelationTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.analysis_store = AnalysisStore(Path(folder.name) / 'analysis.db')
        self.service = AnalysisService(self.analysis_store, None)
        self.relations = AnalysisRelationStore(self.analysis_store)

    def test_seeded_types_and_examples_match_dictionary_scopes(self):
        data = self.relations.list()
        dimensions = {dimension['id']: dimension for group in data['fields']['groups']
                      for dimension in group['dimensions']}
        self.assertEqual(Counter(item['group'] for item in data['items']),
                         {'fashion_internal': 8, 'fashion_shooting': 9, 'copy_video': 8})
        self.assertEqual({item['code'] for item in data['items'] if item['level'] == 'extended'},
                         {'A07', 'A08', 'B09', 'C07', 'C08'})
        for item in data['items']:
            for side, example in zip(('source', 'target'), item['example'].split(' → ', 1)):
                with self.subTest(type=item['code'], side=side):
                    endpoint = item[side]
                    dimension = dimensions[endpoint['dimension_id']]
                    chosen = endpoint['subcategories']
                    children = {child['name']: child['values'] for child in dimension['subcategories']}
                    options = set(dimension['values'])
                    for name in chosen or list(children):
                        options.update(children[name])
                    self.assertIn(example, options)
        b03 = next(item for item in data['items'] if item['code'] == 'B03')
        self.assertEqual(b03['source']['subcategories'], ['领部设计', '装饰与结构'])

    def test_create_edit_and_delete_type_without_reseeding(self):
        b03 = next(item for item in self.relations.list()['items'] if item['code'] == 'B03')
        created = self.relations.save({**b03, 'code': 'd01', 'name': '设计细节特写'})
        self.assertEqual(created['code'], 'D01')
        self.assertEqual(created['source'], b03['source'])
        with self.assertRaisesRegex(ValueError, '已存在'):
            self.relations.save({**created, 'code': 'D01'})
        target = {**created['target'], 'subcategories': []}
        updated = self.relations.save({**created, 'target': target}, created['id'])
        self.assertEqual(updated['target'], target)
        self.relations.delete(created['id'])
        self.relations.delete(b03['id'])
        restarted = AnalysisRelationStore(self.analysis_store)
        self.assertEqual(len(restarted.list()['items']), 24)
        with self.assertRaises(LookupError):
            restarted.delete(b03['id'])

    def test_retains_type_when_dictionary_scope_changes_until_edited(self):
        data = self.relations.list()
        b03 = next(item for item in data['items'] if item['code'] == 'B03')
        costume = next(dimension for group in data['fields']['groups'] for dimension in group['dimensions']
                       if dimension['id'] == 'design_details')
        costume['subcategories'][0]['name'] = '领口设计'
        self.service.save_fields(data['fields'])
        self.assertIn(b03, self.relations.list()['items'])
        self.assertNotIn('B03', {item['code'] for item in self.analysis_store.current_task_prompt()['relation_types']})
        with self.assertRaisesRegex(ValueError, '子分类'):
            self.relations.save(b03, b03['id'])
        b03['source']['subcategories'][0] = '领口设计'
        self.assertEqual(self.relations.save(b03, b03['id']), b03)
