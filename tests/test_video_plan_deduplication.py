"""Admission checks against SQLite without media or external model requests."""
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from app.creation.creative_store import CreativeStore
from app.production.production_store import ProductionStore
from app.video.video_project_store import VideoProjectStore, ProjectConflict
from app.video.video_visual_planning import VisualPlanning

class PlanDeduplicationTests(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        store = ProductionStore(root / 'production.db')
        self.projects = VideoProjectStore(store, CreativeStore(root / 'creative.db'))
        create=self.projects.create
        self.projects.create=lambda body:create(dict(store_id='gaoxin',template_id='customer_story',**body))
        self.project = self.projects.create(dict(script='认真选衣。'))
        raw = SimpleNamespace(root=root, production=Mock())
        raw.production.asset.return_value = dict(status='ready', store_id='gaoxin',metadata=dict(orientation='portrait'))
        model = Mock()
        model.get.return_value = dict(has_api_key=True, model='fixture')
        self.plans = VisualPlanning(self.projects, raw, None, model)
        self.addCleanup(self.plans.close)
        submit = patch.object(self.plans.executor, 'submit')
        self.submit = submit.start()
        self.addCleanup(submit.stop)

    def request(self, key, **changes):
        return dict(request_id=key, expected_revision=1, asset_ids=['fixture_asset'], **changes)

    def active_count(self, pid):
        with self.projects.store.connect() as db:
            return db.execute("SELECT count(*) FROM video_visual_plan_runs WHERE project_id=? AND status IN ('queued','running')", (pid,)).fetchone()[0]

    def test_default_is_fast_and_other_profiles_are_rejected(self):
        with self.assertRaisesRegex(ValueError,'仅支持快速匹配'):
            self.plans.start(self.project['id'],self.request('removed_mode',matching_profile='deep'))
        self.submit.assert_not_called()
        started=self.plans.start(self.project['id'],self.request('default_fast'))
        job=self.plans.get(self.project['id'],started['plan_id'])
        self.assertEqual(job['input']['matching_profile'],'fast')
        self.assertFalse(hasattr(self.plans,'v2'))

    def test_simultaneous_submissions_create_one_fast_job(self):
        project = self.projects.create(dict(script='细心挑选。'))
        barrier = threading.Barrier(6)

        def start(index):
            barrier.wait(timeout=10)
            return self.plans.start(project['id'], self.request(f'concurrent_{index}'))
        before = self.submit.call_count
        with ThreadPoolExecutor(max_workers=6) as executor:
            results = list(executor.map(start, range(6)))
        self.assertEqual(len({r['plan_id'] for r in results}), 1)
        self.assertEqual(sum((not r['reused'] for r in results)), 1)
        self.assertEqual(self.active_count(project['id']), 1)
        self.assertEqual(self.submit.call_count, before + 1)

    def test_running_job_is_reused_even_when_new_request_changes_settings(self):
        pid = self.project['id']
        first = self.plans.start(pid, self.request('first_request'))
        self.plans.update(first['plan_id'], 'running', 'fixture')
        again = self.plans.start(pid, self.request('second_request', brief='新要求'))
        self.assertEqual(again, dict(plan_id=first['plan_id'], reused=True))
        self.assertEqual(self.submit.call_count, 1)
        with self.assertRaises(ProjectConflict):
            self.plans.start(pid, self.request('first_request', brief='同ID不同输入'))

    def test_retry_cannot_bypass_active_fast_job(self):
        for terminal in ('failed', 'interrupted'):
            with self.subTest(terminal=terminal):
                pid = self.projects.create(dict(script='认真服务。'))['id']
                old = self.plans.start(pid, self.request('old_request'))
                self.plans.update(old['plan_id'], terminal, 'fixture')
                active = self.plans.start(pid, self.request('new_request'))
                before = self.submit.call_count
                for _ in range(2):
                    self.assertEqual(self.plans.retry(pid, old['plan_id']), dict(plan_id=active['plan_id'], reused=True))
                self.assertEqual(self.plans.get(pid, old['plan_id'])['status'], terminal)
                self.assertEqual(self.submit.call_count, before)
                self.assertEqual(self.active_count(pid), 1)

    def test_terminal_job_releases_project_and_other_projects_are_independent(self):
        pid = self.project['id']
        for status in ('done', 'failed', 'interrupted'):
            first = self.plans.start(pid, self.request(f'before_{status}'))
            self.plans.update(first['plan_id'], status, 'fixture')
            second = self.plans.start(pid, self.request(f'after_{status}'))
            self.assertNotEqual(first['plan_id'], second['plan_id'])
            self.assertFalse(second['reused'])
            self.plans.update(second['plan_id'], 'done', 'fixture')
        self.plans.start(pid, self.request('project_one'))
        other = self.projects.create(dict(script='另一会话。'))['id']
        result = self.plans.start(other, self.request('project_two'))
        self.assertFalse(result['reused'])
        self.assertEqual(self.active_count(pid), 1)
        self.assertEqual(self.active_count(other), 1)

    def test_start_and_retry_race_admits_one_job(self):
        pid = self.project['id']
        old = self.plans.start(pid, self.request('old_request'))
        self.plans.update(old['plan_id'], 'failed', 'fixture')
        barrier = threading.Barrier(2)

        def start():
            barrier.wait(timeout=10)
            return self.plans.start(pid, self.request('new_request'))

        def retry():
            barrier.wait(timeout=10)
            return self.plans.retry(pid, old['plan_id'])
        with patch.object(self.plans.fast, 'verify'):
            with ThreadPoolExecutor(max_workers=2) as executor:
                futures = [executor.submit(start), executor.submit(retry)]
                results = [f.result(timeout=20) for f in futures]
        self.assertEqual(results[0]['plan_id'], results[1]['plan_id'])
        self.assertEqual(self.active_count(pid), 1)
        self.assertEqual(self.submit.call_count, 2)
if __name__ == '__main__':
    unittest.main()
