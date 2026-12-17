import json
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from app.analysis.analysis_store import AnalysisStore
from app.analysis.analysis_service import ANALYSIS_PROMPT
from scripts.maintenance.cleanup_legacy_creative import LEGACY_TABLES, clean
from app.creation.creative_api import CreativeAPI
from app.creation.creative_contract import load_catalog, validate_request
from app.creation.creative_runs import CreativeRuns
from app.legacy.creative_service import CreativeService
from app.creation.creative_store import CreativeConflict, CreativeStore
from app.legacy.strategy_store import StrategyStore
from tests.test_strategy_retrieval import COMMUTE, HIGH_WAIST, STYLING, TALL, focus_ref, knowledge, strategy


CATALOG = load_catalog()
PROMPTS = Path(__file__).resolve().parents[1] / 'prompts'


class FixtureLLM:
    def __init__(self):
        self.calls = []
        self.fail_next = False
        self.pause_revision = None

    def chat(self, messages, *, token_limit=None, stream=True):
        if stream is not True:
            raise AssertionError('model calls must stream')
        system, payload = messages[0]['content'], json.loads(messages[1]['content'])
        self.calls.append(payload)
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError('模拟模型连接中断')
        if '解析一件主推女装' in system:
            description = payload['product_description']
            category = '牛仔裤' if '牛仔裤' in description else '西装裤'
            tag = CATALOG.lookup('服饰品类', category)['id']
            data = {'category': {'tag_id': tag, 'evidence': category, 'confidence': 'high'},
                    'product_facts': [], 'selling_points': [], 'unmapped_text': []}
        elif '创作策划' in system:
            angles = ['通勤穿搭', '版型细节', '衣橱搭配']
            flows = {card['strategy_id']: card for card in payload['strategies']}
            data = {'plans': []}
            for i in range(payload['count']):
                strategy = flows.get(payload.get('main_strategy_id')) if i == 0 else None
                steps = ([f'【{step["function"]}】展示商品信息' for step in strategy['flow']]
                         if strategy else ['介绍商品', '展示卖点', '自然收尾'])
                data['plans'].append({'plan_id': f'P{i+1}', 'name': angles[i],
                    'strategy_id': strategy['strategy_id'] if strategy else None,
                    'strategy_name': strategy['strategy_name'] if strategy else angles[i],
                    'creative_angle': angles[i], 'structure': steps,
                    'hook_direction': '以商品特征切入', 'differentiation': '围绕' + angles[i] + '展开'})
        elif '质检编辑' in system:
            data = {'drafts': [{**draft, 'passed': True, 'issues': []} for draft in payload['drafts']]}
        elif '修改编辑' in system:
            if self.pause_revision:
                started, release = self.pause_revision
                started.set()
                if not release.wait(5):
                    raise RuntimeError('测试等待超时')
            target = payload['target_draft']
            data = {'draft': {'content': '今天通勤怎么穿？\n\n' + target['content'],
                              'strategy_id': target['strategy_id']}}
        elif '文案作者' in system:
            data = {'drafts': [{'plan_id': plan['plan_id'],
                'content': plan['creative_angle'] + '，先看看这条直筒牛仔裤。\n\n'
                           '从腰线到裤脚，参考自己的日常衣橱搭配。\n\n'
                           '想简单一点，可以选一件常穿的上衣，让整套穿搭更利落。'}
                for plan in payload['plans']]}
        else:
            raise AssertionError('unexpected prompt')
        return json.dumps(data, ensure_ascii=False)


class CreativeModuleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / 'creative.db'
        AnalysisStore(self.db)
        self.store = CreativeStore(self.db)
        self.model = FixtureLLM()
        self.service = CreativeService(self.store, StrategyStore(self.db), self.model, PROMPTS)
        self.runs = CreativeRuns(self.store, self.service, self.model)
        self.service.llm = self.runs
        self.api = CreativeAPI(self.store, self.service, self.runs)
        self.brief = {'product_description': '深蓝高腰直筒牛仔裤，适合通勤', 'duration_seconds': 30,
                      'category_id': CATALOG.lookup('服饰品类', '牛仔裤')['id']}

    def tearDown(self):
        self.runs.executor.shutdown(wait=True)
        self.tmp.cleanup()

    def call(self, method, endpoint, body=None, **query):
        status, result = self.api.dispatch(method, '/api/creative/' + endpoint,
                                           {key: [value] for key, value in query.items()}, body)
        self.assertIn(status, (200, 201, 202))
        return result

    def work(self):
        item = self.call('POST', 'sessions', {})
        path = 'sessions/' + item['session_id']
        result = self.call('PUT', path + '/config', {'values': self.brief, 'revision': 1})
        return item['session_id'], path, result['config']['revision']

    def submit(self, sid, path, revision, key, **params):
        return self.call('POST', path + '/tasks',
                         {'kind': 'generate', 'config_revision': revision, 'request_key': key, **params})

    def wait(self, sid, job):
        def finished():
            return self.runs.get(sid, job['task_id'])['status'] in ('done', 'failed', 'interrupted')
        with self.runs.changed:
            self.assertTrue(self.runs.changed.wait_for(finished, timeout=5))
        return self.runs.get(sid, job['task_id'])

    def batch(self, sid, path, revision, key='generation-1'):
        task = self.wait(sid, self.submit(sid, path, revision, key))
        self.assertEqual(task['status'], 'done', task['error'])
        return self.call('GET', path + '/batches/' + task['result']['batch_id'])

    def test_session_listing_edit_archive_delete_restore_and_config_revision(self):
        sid, path, revision = self.work()
        other = self.call('POST', 'sessions', {})
        self.call('PUT', path, {'title': '秋季通勤牛仔裤', 'pinned': True})
        pinned = self.call('GET', 'sessions', page_size='1')
        self.assertEqual(pinned['items'][0]['session_id'], sid)
        self.assertEqual(pinned['total_pages'], 2)
        self.assertEqual(self.call('GET', 'sessions', q='秋季')['total'], 1)
        self.assertEqual(self.call('GET', 'sessions', q='直筒')['total'], 1)
        saved = self.call('PUT', path + '/config',
                          {'values': {**self.brief, 'product_facts_text': '金属纽扣'}, 'revision': revision})
        self.assertEqual(saved['title'], '秋季通勤牛仔裤')
        with self.assertRaises(CreativeConflict):
            self.call('PUT', path + '/config', {'values': self.brief, 'revision': revision})
        self.call('PUT', path, {'archived': True, 'pinned': False})
        self.assertEqual(self.call('GET', 'sessions', scope='archived')['total'], 1)
        self.assertEqual(self.call('GET', 'sessions', scope='active')['items'][0]['session_id'], other['session_id'])
        self.call('DELETE', path, {})
        with self.assertRaises(LookupError):
            self.call('GET', path)
        self.assertEqual(self.call('GET', 'sessions', scope='deleted')['total'], 1)
        self.assertEqual(self.call('POST', path + '/restore', {})['archived'], 1)
        opened = self.call('PUT', path, {'archived': False})
        self.assertEqual(opened['config']['values']['product_facts_text'], '金属纽扣')
        self.assertEqual(self.call('GET', 'sessions', scope='active')['total'], 2)

    def test_generate_select_regenerate_continue_and_open_another_session(self):
        sid, path, revision = self.work()
        first = self.batch(sid, path, revision)
        duplicate = self.submit(sid, path, revision, 'generation-1')
        self.assertEqual(first['task_id'], duplicate['task_id'])
        self.assertEqual(3, len(first['drafts']))
        self.assertEqual(3, len({draft['creative_angle'] for draft in first['drafts']}))
        self.assertTrue(all(draft['current_version']['quality']['passed'] for draft in first['drafts']))
        self.assertIsNone(first['drafts'][0]['strategy_name'])
        draft = first['drafts'][1]
        self.call('PUT', path + '/view', {'stage': 'refine', 'draft_id': draft['draft_id']})
        restored = CreativeStore(self.db).session(sid)
        self.assertEqual(restored['stage'], 'refine')
        self.assertEqual(restored['selected_draft_id'], draft['draft_id'])
        _, second_path, _ = self.work()
        with self.assertRaises(LookupError):
            self.call('GET', second_path + '/drafts/' + draft['draft_id'])
        with self.assertRaises(LookupError):
            self.call('PUT', second_path + '/view', {'stage': 'refine', 'draft_id': draft['draft_id']})
        again = self.batch(sid, path, revision, 'regenerate-2')
        self.assertEqual(again['number'], 2)
        task = self.wait(sid, self.submit(sid, path, revision, 'continue-3', kind='continue',
                         draft_id=draft['draft_id'], version_id=draft['current_version']['version_id']))
        self.assertEqual(task['status'], 'done')
        new = self.call('GET', path + '/batches/' + task['result']['batch_id'])
        self.assertEqual(len(new['drafts']), 1)
        self.assertEqual(new['reference_version_id'], draft['current_version']['version_id'])
        self.assertEqual(self.call('GET', path)['draft_count'], 7)
        self.assertEqual(self.call('GET', path + '/batches/' + first['batch_id']), first)
        self.assertEqual(self.call('GET', second_path)['draft_count'], 0)

    def test_revision_history_manual_restore_and_finalize(self):
        sid, path, revision = self.work()
        draft = self.batch(sid, path, revision)['drafts'][0]
        draft_id = draft['draft_id']
        original = draft['current_version']
        endpoint = path + '/drafts/' + draft_id
        self.call('PUT', path + '/view', {'stage': 'refine', 'draft_id': draft_id})
        task = self.wait(sid, self.submit(sid, path, revision, 'revision-1', kind='revise',
            draft_id=draft_id, version_id=original['version_id'], instruction='优化开头'))
        self.assertEqual(task['status'], 'done')
        changed = self.call('GET', endpoint)['current_version']
        self.assertEqual(changed['method'], 'ai')
        self.assertEqual(changed['task_id'], task['task_id'])
        self.assertEqual(changed['number'], 2)
        self.assertEqual(changed['source_version_id'], original['version_id'])
        manual = self.call('POST', endpoint + '/versions',
                          {'version_id': changed['version_id'], 'content': '这是一段手动编辑的完整文案。'})
        confirmed = self.call('POST', endpoint + '/final', {'version_id': manual['version_id']})
        self.assertEqual(confirmed['final_version']['content'], manual['content'])
        self.assertEqual(self.call('GET', 'sessions', scope='active')['total'], 0)
        with self.assertRaises(CreativeConflict):
            self.call('POST', endpoint + '/versions', {'version_id': changed['version_id'], 'content': '过期编辑'})
        restored = self.call('POST', endpoint + '/restore',
                            {'version_id': manual['version_id'], 'restore_version_id': original['version_id']})
        self.assertEqual(restored['number'], 4)
        self.assertEqual(restored['content'], original['content'])
        self.assertEqual([item['method'] for item in self.call('GET', endpoint + '/versions')['items']],
                         ['restored', 'manual', 'ai', 'generated'])
        self.assertEqual(self.call('GET', path)['final_version']['version_id'], manual['version_id'])
        messages = self.call('GET', endpoint + '/messages')['items']
        self.assertEqual({msg['role'] for msg in messages}, {'system', 'assistant', 'user'})

    def test_failed_task_retry_and_atomic_result_save(self):
        sid, path, revision = self.work()
        self.model.fail_next = True
        failed = self.wait(sid, self.submit(sid, path, revision, 'failed-1'))
        self.assertEqual(failed['status'], 'failed')
        self.assertIn('连接中断', failed['error'])
        self.assertEqual(self.call('GET', path)['draft_count'], 0)
        retry = self.call('POST', path + '/tasks/' + failed['task_id'] + '/retry', {'request_key': 'retry-001'})
        completed = self.wait(sid, retry)
        self.assertEqual(completed['status'], 'done')
        self.assertEqual(self.call('GET', path)['draft_count'], 3)
        save = self.store.save_batch

        def fail_after_insert(*args):
            save(*args)
            raise ValueError('测试回滚')

        with patch.object(self.store, 'save_batch', side_effect=fail_after_insert):
            failed_save = self.wait(sid, self.submit(sid, path, revision, 'save-fail'))
        self.assertEqual(failed_save['status'], 'failed')
        self.assertEqual(self.call('GET', path)['draft_count'], 3)

    def test_conflicting_edit_while_ai_works_preserves_manual_version(self):
        sid, path, revision = self.work()
        draft = self.batch(sid, path, revision)['drafts'][0]
        endpoint = path + '/drafts/' + draft['draft_id']
        original = draft['current_version']
        started, release = self.model.pause_revision = (threading.Event(), threading.Event())
        job = self.submit(sid, path, revision, 'revision-conflict', kind='revise',
                          draft_id=draft['draft_id'], version_id=original['version_id'], instruction='优化开头')
        self.assertTrue(started.wait(5))
        try:
            with self.assertRaises(CreativeConflict):
                self.submit(sid, path, revision, 'other-job')
            self.assertEqual(self.call('GET', path)['latest_task']['task_id'], job['task_id'])
            self.call('POST', endpoint + '/versions', {'version_id': original['version_id'], 'content': '先保存手动修改。'})
        finally:
            release.set()
        failed = self.wait(sid, job)
        self.assertEqual(failed['status'], 'failed')
        self.assertIn('版本已更新', failed['error'])
        self.assertEqual(self.call('GET', endpoint)['current_version']['content'], '先保存手动修改。')

    def test_duration_and_empty_config_validation(self):
        self.assertEqual(30, validate_request(self.brief, CATALOG)['duration_seconds'])
        with self.assertRaisesRegex(ValueError, '商品信息'):
            validate_request({**self.brief, 'product_description': ''}, CATALOG)
        with self.assertRaisesRegex(ValueError, '视频时长'):
            validate_request({**self.brief, 'duration_seconds': 0}, CATALOG)
        with self.assertRaisesRegex(ValueError, '一级品类不一致'):
            validate_request({**self.brief, 'category_level1': '外套'}, CATALOG)
        config = {**self.brief, 'category_id': None, 'category_level1': '外套'}
        with self.assertRaisesRegex(ValueError, '外套.*牛仔裤.*冲突'):
            self.service.generate(config)
        self.assertFalse(self.call('POST', 'sessions', {})['config']['values']['product_description'])

    def test_saved_config_reaches_retrieval_and_model_with_ordered_styling_focus(self):
        sid, path, revision = self.work()
        tall = focus_ref(TALL)['tag_id']
        styling = focus_ref(STYLING)['tag_id']
        waist = CATALOG.lookup('版型剪裁', '高腰')['id']
        values = {**self.brief, 'product_description': '这条牛仔裤显高。', 'selling_point_ids': [tall],
                  'product_fact_ids': [waist, styling], 'focus_tag_ids': [styling, tall],
                  'extra_requirements': '重点讲通勤穿搭。不要痛点开场。结尾用一句谢谢。'}
        saved = self.call('PUT', path + '/config', {'values': values, 'revision': revision})
        self.assertEqual(saved['config']['values']['focus_tag_ids'], [styling, tall])
        cards = [strategy('selling-focus', focus=[focus_ref(TALL)]),
                 strategy('styling-focus', focus=[focus_ref(STYLING)], required=[HIGH_WAIST, COMMUTE], sources=['K1']),
                 strategy('blocked-opening', opening='痛点唤起', focus=[focus_ref(STYLING)])]
        with patch.object(self.service.strategy_store, 'retrieval_snapshot', return_value=(cards, [knowledge('K1')])):
            task = self.wait(sid, self.submit(sid, path, saved['config']['revision'], 'integrated-001'))
        self.assertEqual(task['status'], 'done', task['error'])
        self.assertEqual(len(self.model.calls), 4)
        self.assertEqual(self.model.calls[0]['extra_requirements'], values['extra_requirements'])
        planning = self.model.calls[1]
        self.assertEqual(planning['main_strategy_id'], 'styling-focus')
        self.assertEqual(planning['brief']['request']['focus_tag_ids'], [styling, tall])
        self.assertEqual(planning['brief']['request']['extra_requirements'], values['extra_requirements'])
        self.assertEqual(planning['brief']['preferences']['styling_experience_ids'][0]['value'], '上短下长')
        self.assertEqual(planning['knowledge_cases'][0]['case_id'], 'K1')
        events = self.call('GET', path + '/tasks/' + task['task_id'] + '/events')['items']
        trace = next(event['payload'] for event in events if event['stage'] == 'retrieval')
        self.assertEqual(trace['deciding_layer'], 'ordered_focus')
        self.assertEqual(trace['selected_ranking']['focus_hits'], [styling])

    def test_conflicting_config_stops_before_planning_and_records_reason(self):
        sid, path, revision = self.work()
        config = {**self.brief, 'video_form_id': CATALOG.lookup('视频形式', '真人口播')['id'],
                  'extra_requirements': '请用纯画面展示。'}
        saved = self.call('PUT', path + '/config', {'values': config, 'revision': revision})
        task = self.wait(sid, self.submit(sid, path, saved['config']['revision'], 'conflict-001'))
        self.assertEqual(task['status'], 'failed')
        self.assertRegex(task['error'], '冲突.*真人口播.*纯画面展示')
        self.assertEqual(len(self.model.calls), 1)
        events = self.call('GET', path + '/tasks/' + task['task_id'] + '/events')['items']
        self.assertTrue(any(event['payload'].get('input_conflicts') for event in events))

    def test_focus_requires_selected_eligible_tags_and_at_most_three(self):
        tall = focus_ref(TALL)['tag_id']
        styling = focus_ref(STYLING)['tag_id']
        commute = focus_ref(COMMUTE)['tag_id']
        petite = CATALOG.lookup('目标人群', '小个子')['id']
        values = {**self.brief, 'product_fact_ids': [styling], 'selling_point_ids': [tall],
                  'audience_ids': [petite], 'wearing_scene_ids': [commute]}
        confirmed = validate_request({**values, 'focus_tag_ids': [styling, tall]}, CATALOG)
        self.assertEqual(confirmed['focus_tag_ids'], [styling, tall])
        self.assertEqual(validate_request({'product_fact_ids': []}, CATALOG, current=confirmed)['focus_tag_ids'], [tall])
        with self.assertRaisesRegex(ValueError, '请求已选择'):
            validate_request({**values, 'product_fact_ids': [], 'focus_tag_ids': [styling]}, CATALOG)
        with self.assertRaisesRegex(ValueError, '最多 3 项'):
            validate_request({**values, 'focus_tag_ids': [styling, tall, petite, commute]}, CATALOG)

    def test_custom_managed_tag_syncs_to_options_tasks_retrieval_and_history(self):
        analysis = AnalysisStore(self.db)
        original = analysis.configure_fields(ANALYSIS_PROMPT, initialize=True)
        self.service.fields = analysis.managed_fields
        self.service.field_history = analysis.managed_field_history
        sid, path, revision = self.work()
        snapshot = analysis.managed_fields()
        selling = next(dim for group in snapshot['groups'] for dim in group['dimensions']
                       if dim['id'] == 'selling_points')
        label = '适合卷裤脚'
        subgroup = selling['subcategories'][0]
        subgroup['values'].append(label)
        saved = analysis.configure_fields(ANALYSIS_PROMPT, snapshot)
        options = self.call('GET', 'options')
        tag = next(tag for tag in options['tags'] if tag['value'] == label)
        self.assertEqual(options['dictionary_revision'], saved['revision'])
        self.assertEqual(self.service.active_catalog().lookup('核心卖点', '显高'), CATALOG.lookup('核心卖点', '显高'))
        values = {**self.brief, 'selling_point_ids': [tag['id']], 'focus_tag_ids': [tag['id']]}
        config = self.call('PUT', path + '/config', {'values': values, 'revision': revision})['config']
        focus = {'tag_id': tag['id'], 'dimension': tag['dimension'], 'value': label}
        candidate = strategy('custom', focus=[focus], preferred=[{'dimension': tag['dimension'], 'value': label}])
        with patch.object(self.service.strategy_store, 'retrieval_snapshot', return_value=([candidate], [])):
            finished = self.wait(sid, self.submit(sid, path, config['revision'], 'custom-001'))
        self.assertEqual(finished['status'], 'done', finished['error'])
        self.assertIn(tag['id'], self.model.calls[0]['tag_options'])
        self.assertEqual(self.model.calls[1]['main_strategy_id'], 'custom')
        self.assertEqual(self.model.calls[1]['brief']['request']['focus_tag_ids'], [tag['id']])

        analysis.configure_fields(ANALYSIS_PROMPT, {'revision': saved['revision'], 'groups': original['groups']})
        options = self.call('GET', 'options')
        self.assertNotIn(tag, options['tags'])
        self.assertIn(tag, options['inactive_tags'])
        kept = self.call('PUT', path + '/config', {'values': {**values, 'duration_seconds': 25},
                                                 'revision': config['revision']})['config']
        self.assertEqual(kept['values']['focus_tag_ids'], [tag['id']])
        with self.assertRaisesRegex(ValueError, '未知或跨维度'):
            self.submit(sid, path, kept['revision'], 'custom-002')

        restored = analysis.managed_fields()
        restored['groups'] = saved['groups']
        analysis.configure_fields(ANALYSIS_PROMPT, restored)
        self.assertIn(tag, self.call('GET', 'options')['tags'])

    def test_cleanup_preview_scope_foreign_keys_and_repeatable(self):
        with self.store.connect(write=True) as db:
            for name, _ in LEGACY_TABLES:
                db.execute(f'CREATE TABLE {name}(id INTEGER PRIMARY KEY)')
                db.execute(f'INSERT INTO {name} VALUES (1)')
            db.execute("CREATE TABLE protected(id INTEGER REFERENCES creative_sessions(id))")
        with self.assertRaises(RuntimeError):
            clean(self.db, apply=True)
        with self.store.connect(write=True) as db:
            db.execute('DROP TABLE protected')
            db.execute('CREATE TABLE untouched (value TEXT)')
            db.execute("INSERT INTO untouched VALUES ('保留')")
        sid, _, _ = self.work()
        self.assertEqual(len(clean(self.db)), 6)
        self.assertEqual(len(clean(self.db, apply=True)), 6)
        self.assertEqual(clean(self.db, apply=True), [])
        self.assertEqual(self.store.session(sid)['session_id'], sid)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT value FROM untouched').fetchone()[0], '保留')


if __name__ == '__main__':
    unittest.main()

