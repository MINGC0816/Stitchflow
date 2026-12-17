"""Template ownership through extraction, strategies and persisted creation."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from app.analysis.analysis_store import stable_hash, utc_now
from app.analysis.analysis_templates import AnalysisTemplates
from app.collection.collection_store import CollectionStore
from app.media.transcription_store import TranscriptStore
from app.shared.workbench_store import WorkbenchStore
from tests.test_analysis_fields import extraction, SAMPLE_TEXT
from tests.test_creative_module import FixtureLLM
from tests.test_video_strategy_v1 import card, output, strategy


class TemplateModel(FixtureLLM):
    def __init__(self):
        super().__init__()
        self.strategy_label = '模板内显高策略'
        self.extracted = None

    def get(self, include_key=False):
        return {'api_key': 'test-only', 'base_url': 'http://example.test/v1',
                'model': 'fixture', 'temperature': 0, 'max_tokens': 8000, 'timeout_seconds': 30}

    def validate(self, overrides, require_key=False):
        return {**self.get(), **overrides}

    def chat(self, messages, *, token_limit=None, stream=True, overrides=None, response_format=None):
        if stream is not True:
            raise AssertionError('Model requests must stream')
        payload = json.loads(messages[1]['content'])
        if isinstance(payload, dict) and 'knowledge_cards' in payload:
            return json.dumps(output(strategy(self.strategy_label, payload['knowledge_cards'],
                ['痛点唤起', '设计解释', '效果证明'])), ensure_ascii=False)
        if self.extracted is not None and 'sample_id' in payload:
            value = copy.deepcopy(self.extracted)
            value['sample'] = {**value['sample'], 'sample_id': payload['sample_id'],
                               'source_platform': payload['source_platform']}
            return json.dumps(value, ensure_ascii=False)
        return super().chat(messages, token_limit=token_limit, stream=stream)


class AnalysisTemplatesTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.filename = Path(self.folder.name) / 'collections.db'
        self.collection = CollectionStore(self.filename)
        self.accounts = WorkbenchStore(self.collection)
        self.transcripts = TranscriptStore(self.filename)
        self.model = TemplateModel()
        bootstrap = SimpleNamespace(llm=self.model, analysis_executor=None, strategy_executor=None)
        self.default = AnalysisTemplates._build(bootstrap, self.filename)
        self.registry = AnalysisTemplates(self.filename, self.default, self.model, None, None)
        self.a = self.new('模板 A')
        self.b = self.new('模板 B')

    def tearDown(self):
        for context in self.registry.contexts.values():
            context.creative_runs.executor.shutdown(wait=True)
        self.folder.cleanup()

    def new(self, name, **values):
        record = self.registry.create({'name': name, **values})
        return self.registry.context(record['template_id'])

    def document(self, context, identifier, text=SAMPLE_TEXT):
        now = utc_now()
        with context.analysis_store.connect() as db:
            db.execute('''INSERT INTO analysis_documents
                (document_id,source_type,source_ref,title,content,content_hash,created_at,updated_at)
                VALUES (?,'test_json',?,?,?,?,?,?)''',
                (identifier, identifier, identifier, text, stable_hash(text), now, now))

    def seed(self, context, identifier):
        source = card(identifier)
        text = ''.join(part['original_text'] for part in source['content_sequence'])
        self.document(context, identifier, text)
        task = context.analysis_store.queue(identifier, self.model.get())
        result = {'managed_fields': {'shooting': source['attributes']['shooting']},
                  'fashion_domain': {'products': [{'fashion_fields': source['attributes']['fashion']}]},
                  'knowledge_relations': source['relations'], 'content_sequence': source['content_sequence'],
                  'focus_tags': source['focus_tags']}
        return context.analysis_store.complete(task['task_id'], {
            'parsed': result, 'model': 'fixture', 'parameters': {}, 'raw_response': json.dumps(result),
            'validation': {'valid': True, 'errors': []}, 'latency_ms': 1})

    def test_config_bundle_versions_and_configuration_only_copy(self):
        original_b = self.registry.version(self.b.template_id, 1)['config']
        fields = self.a.analysis_store.managed_fields()
        fields['groups'][0]['dimensions'][0]['name'] = 'A 的独立字段'
        self.a.analysis.save_fields(fields)
        self.assertEqual(2, self.registry.snapshot(self.a.template_id)['template_version'])
        function = self.a.analysis_store.content_functions.list()['items'][0]
        self.a.analysis_store.content_functions.save({**function, 'name': 'A 的独立功能'}, function['id'])
        relation = self.a.relations.list_page(1, 10)['items'][0]
        self.a.relations.save({**relation, 'name': 'A 的独立关联'}, relation['id'])
        latest = self.registry.snapshot(self.a.template_id)
        self.assertEqual(3, latest['template_version'])
        self.assertEqual(original_b, self.registry.version(self.b.template_id, 1)['config'])
        self.assertEqual(1, self.registry.metadata(self.b.template_id)['template_version'])
        self.seed(self.a, 'ONLY-A')
        self.a.creative.create_session()
        clone = self.new('A 的配置副本', source_template_id=self.a.template_id)
        self.assertEqual(self.registry.version(self.a.template_id, 3)['config'],
                         self.registry.version(clone.template_id, 1)['config'])
        self.assertEqual(0, clone.analysis_store.list_analyses()['total'])
        self.assertEqual(0, clone.creative_store.list_sessions()['total'])
        self.assertEqual([], clone.strategy_store.video_strategies())

    def test_queued_analysis_pins_config_version_and_cannot_cross_templates(self):
        self.document(self.a, 'SAME-ID')
        self.document(self.b, 'SAME-ID')
        queued = self.a.analysis.queue_document('SAME-ID', submit=False)
        fields = self.a.analysis_store.managed_fields()
        fields['groups'][0]['dimensions'][0]['name'] = '排队之后的新名称'
        self.a.analysis.save_fields(fields)
        self.assertEqual(2, self.registry.snapshot(self.a.template_id)['template_version'])
        self.model.extracted = extraction({'服饰品类': {'裤装': ['牛仔裤']}})
        self.a.analysis.set_strategy_service(None)
        completed = self.a.analysis.run_task(queued['task_id'])
        self.assertEqual('done', completed['status'], completed)
        saved = self.a.analysis_store.analysis(completed['analysis_id'])
        self.assertEqual(self.a.template_id, saved['template_id'])
        self.assertEqual(1, saved['template_version'])
        self.assertIsNone(self.b.analysis_store.analysis(completed['analysis_id']))
        self.assertIsNone(self.b.analysis_store.task(queued['task_id']))
        self.assertEqual(0, self.b.analysis_store.list_analyses()['total'])

    def test_account_binding_routes_shared_transcript_and_rebinding_keeps_history(self):
        account = self.accounts.create_account({'profile_url': 'https://www.douyin.com/user/MS4wLjABAAAA-template-test',
            'display_name': '模板测试账号', 'analysis_template_id': self.a.template_id})
        video = {'id': '1234567890123456789', 'url': 'https://www.douyin.com/video/1234567890123456789',
                 'title': '绑定测试', 'author_sec_uid': 'MS4wLjABAAAA-template-test'}
        self.collection.save_candidates('fixture', [video], [video])
        self.accounts.link_collected_videos('fixture', account['account_id'])
        self.transcripts.save({'video_id': video['id'], 'media_path': 'fixture.mp4', 'media_size': 1,
            'media_mtime_ns': 1, 'model': 'fixture', 'language': 'Chinese', 'duration': 150,
            'status': 'done', 'raw_text': SAMPLE_TEXT, 'segments': []})
        self.assertIs(self.a, self.registry.for_video(video['id']))
        queued = self.registry.queue_transcript(video['id'], submit=False)
        self.assertIsNotNone(self.a.analysis_store.task(queued['task_id']))
        self.assertIsNone(self.default.analysis_store.task(queued['task_id']))
        self.accounts.update_account(account['account_id'], {'analysis_template_id': self.b.template_id})
        self.assertIs(self.b, self.registry.for_video(video['id']))
        again = self.registry.queue_transcript(video['id'], submit=False)
        self.assertNotEqual(queued['task_id'], again['task_id'])
        self.assertIsNotNone(self.a.analysis_store.task(queued['task_id']))
        self.assertIsNotNone(self.b.analysis_store.task(again['task_id']))
        self.assertEqual(self.b.template_id, self.registry.video_statuses([video['id']])[video['id']]['analysis_template_id'])
        with self.assertRaises(ValueError):
            self.accounts.update_account(account['account_id'], {'analysis_template_id': 'f' * 32})

    def test_same_strategy_id_is_independent_and_creation_retrieves_own_sources(self):
        for context, label in ((self.a, 'A 专用策略'), (self.b, 'B 专用策略')):
            self.seed(context, 'SHARED-1')
            self.seed(context, 'SHARED-2')
            self.model.strategy_label = label
            task = context.video_strategies.queue_generate(['SHARED-1', 'SHARED-2'], submit=False)
            finished = context.video_strategies.run_task(task['task_id'])
            self.assertEqual('done', finished['status'], finished)
            self.assertEqual('ST001', finished['result']['strategy_ids'][0])
        self.assertEqual('A 专用策略', self.a.strategy_store.video_strategy('ST001')['name'])
        self.assertEqual('B 专用策略', self.b.strategy_store.video_strategy('ST001')['name'])
        self.assertEqual([], self.default.strategy_store.video_strategies())
        sid = self.a.creative.create_session()['session_id']
        category = self.a.creative.active_catalog().lookup('服饰品类', '牛仔裤')['id']
        tall = self.a.creative.active_catalog().lookup('核心卖点', '显高')['id']
        config = self.a.creative.update_config(sid, {'product_description': '高腰牛仔裤，日常通勤穿',
            'duration_seconds': 150, 'category_id': category, 'selling_point_ids': [tall],
            'focus_tag_ids': [tall]}, 1)['config']
        task = self.a.creative_runs.create(sid, 'template-generation', {
            'kind': 'generate', 'config_revision': config['revision']})
        with self.a.creative_runs.changed:
            self.assertTrue(self.a.creative_runs.changed.wait_for(
                lambda: self.a.creative_runs.get(sid, task['task_id'])['status'] in ('done','failed'), timeout=10))
        finished = self.a.creative_runs.get(sid, task['task_id'])
        self.assertEqual('done', finished['status'], finished)
        plan_call = next(call for call in self.model.calls if 'strategies' in call)
        self.assertEqual('A 专用策略', plan_call['strategies'][0]['strategy_name'])
        self.assertNotIn('B 专用策略', json.dumps(self.model.calls, ensure_ascii=False))
        with self.assertRaises(LookupError):
            self.b.creative_store.session(sid)
        with self.assertRaises(LookupError):
            self.b.creative_runs.get(sid, task['task_id'])

    def test_invalid_templates_do_not_fall_back_and_reload_retains_ownership(self):
        for identifier in ('../collections', 'f' * 32):
            with self.assertRaises((ValueError, LookupError)):
                self.registry.context(identifier)
        with self.assertRaises(ValueError):
            self.registry.create({'name': '模板 A'})
        self.seed(self.a, 'RELOAD-ME')
        identifier = self.a.template_id
        self.a.creative_runs.executor.shutdown(wait=True)
        del self.registry.contexts[identifier]
        reloaded = self.registry.context(identifier)
        self.assertEqual(1, reloaded.analysis_store.list_analyses()['total'])
        self.assertEqual(identifier, reloaded.analysis_store.list_analyses()['items'][0]['template_id'])
        self.assertEqual(0, self.b.analysis_store.list_analyses()['total'])

    def test_returning_to_a_saved_configuration_selects_its_original_version(self):
        original = self.a.analysis_store.managed_fields()
        edited = copy.deepcopy(original)
        edited['groups'][0]['dimensions'][0]['name'] = '新版字段名称'
        current = self.a.analysis.save_fields(edited)
        self.assertEqual(2, self.registry.snapshot(self.a.template_id)['template_version'])
        self.a.analysis.save_fields({'groups': original['groups'], 'revision': current['revision']})
        self.assertEqual(1, self.registry.snapshot(self.a.template_id)['template_version'])
        listed = next(row for row in self.registry.list()['items'] if row['template_id'] == self.a.template_id)
        self.assertEqual(1, listed['version'])
        self.assertEqual(2, len(self.registry.history(self.a.template_id)['items']))


if __name__ == '__main__':
    unittest.main()
