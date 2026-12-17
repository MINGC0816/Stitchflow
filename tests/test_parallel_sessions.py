"""Task concurrency with temporary data and no model requests."""
import tempfile
import threading
import unittest
from pathlib import Path

from app.creation.creative_runs import CreativeRuns
from app.creation.creative_store import CreativeConflict, CreativeStore


class ParallelSessions(unittest.TestCase):
    def test_four_sessions_overlap_and_keep_results_and_failures_separate(self):
        barrier = threading.Barrier(5)
        release = threading.Event()

        class Service:
            def validate_config(self, values):
                return values

            def generate(self, brief, **kwargs):
                barrier.wait(timeout=5)
                if not release.wait(timeout=5):
                    raise RuntimeError('fixture timeout')
                name = brief['product_description']
                if name == 'failure':
                    raise ValueError('fixture failure')
                return [dict(name=name, creative_angle=name, strategy_id=None,
                             strategy_name=None, plan={}, content=name,
                             estimated_seconds=10, quality={'passed': True})]

        with tempfile.TemporaryDirectory() as folder:
            store = CreativeStore(Path(folder) / 'tasks.db')
            runs = CreativeRuns(store, Service(), object())
            try:
                sessions = [store.create_session({'product_description': name})['session_id']
                            for name in ('first', 'second', 'third', 'failure')]
                tasks = [runs.create(sid, 'parallel-key', {'kind': 'generate', 'config_revision': 1})
                         for sid in sessions]
                barrier.wait(timeout=5)  # All four entered generation before any can finish.
                with self.assertRaises(CreativeConflict):
                    runs.create(sessions[0], 'duplicate-key', {'kind': 'generate', 'config_revision': 1})
                self.assertEqual(4, sum(item['latest_task']['status'] == 'running'
                                        for item in store.list_sessions()['items']))
            finally:
                release.set()
                runs.executor.shutdown(wait=True)
            for name, sid, task in zip(('first', 'second', 'third', 'failure'), sessions, tasks):
                result = runs.get(sid, task['task_id'])
                self.assertEqual('failed' if name == 'failure' else 'done', result['status'])
                if name != 'failure':
                    batch = store.batch(sid, result['result']['batch_id'])
                    self.assertEqual(name, batch['drafts'][0]['current_version']['content'])


if __name__ == '__main__':
    unittest.main()
