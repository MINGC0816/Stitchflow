import json
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import patch

from app.analysis.analysis_store import AnalysisStore
from app.creation.creative_store import CreativeStore
from app.creation.creative_runs import CreativeRuns
from app.legacy.creative_service import CreativeService
from app.shared.llm_settings import LLMSettings
from app.legacy.strategy_store import StrategyStore
from test_creative_module import FixtureLLM


class CreativeRunTests(unittest.TestCase):
    def test_reasoning_callback_preserves_returned_text(self):
        with tempfile.TemporaryDirectory() as folder:
            llm=LLMSettings(Path(folder)/'db.sqlite')
            llm.save({'api_key':'test-key'})
            payload={'choices':[{'message':{'content':'{"ok":true}','reasoning_content':'真实返回的推理'}}]}
            class Response:
                headers = Message()
                headers['Content-Type'] = 'application/json'
                def __enter__(self):return self
                def __exit__(self,*args):pass
            captured=[]
            with patch('app.shared.llm_settings.urlopen',return_value=Response()), patch.object(llm,'_read_json_tolerant',return_value=payload):
                result=llm.chat([{'role':'user','content':'test'}],response_callback=captured.append)
            self.assertEqual('{"ok":true}',result)
            self.assertEqual(['真实返回的推理'],captured)

    def test_run_persists_ordered_events_and_deduplicates(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / 'db.sqlite'
            AnalysisStore(db)
            store, llm = CreativeStore(db), FixtureLLM()
            service = CreativeService(store, StrategyStore(db), llm, Path(__file__).resolve().parents[1] / 'prompts')
            runs = CreativeRuns(store, service, llm)
            service.llm = runs
            sid = service.create_session()['session_id']
            service.update_config(sid, {'product_description': '高腰牛仔裤', 'duration_seconds': 30}, 1)
            body = {'kind': 'generate', 'config_revision': 2}
            task = runs.create(sid, 'request-123', body)
            runs.executor.shutdown(wait=True)
            result, events = runs.events(sid, task['task_id'])
            self.assertEqual('done', result['status'], result['error'])
            self.assertEqual([e['stage'] for e in events if e['status'] == 'done'],
                             ['parse', 'retrieval', 'plan', 'generate', 'quality', 'workflow'])
            self.assertEqual(runs.events(sid, task['task_id'], events[-2]['id'])[1], events[-1:])
            self.assertEqual(task['task_id'], runs.create(sid, 'request-123', body)['task_id'])


if __name__=='__main__':unittest.main()
