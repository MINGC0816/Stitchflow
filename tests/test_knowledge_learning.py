"""Independent learning lifecycle regression. Uses actual SQLite, worker, and controlled LLM responses.
No API credentials; responses are protocol fixtures, not a prose-quality test.
"""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from app.creation.corpus_learning import digest, originals
from app.creation.creative_store import CreativeStore
from app.creation.knowledge_learning_service import KnowledgeLearning, read_active, filter_snapshot, hashes


def row(sid, text):
    return {'source_id':sid,'content':text,'content_types':['门店理念/经营'],'title':sid}


class Catalog:
    def __init__(self, rows):self.rows=rows
    def knowledge(self, *_):return [dict(r) for r in self.rows]


class Model:
    def __init__(self):
        self.calls=[];self.fail_summary=False;self.config={'base_url':'http://fixture/v1','model':'fixture','api_key':'fixture-secret','max_tokens':4096,'temperature':0.3}
    def get(self, include_key=False):
        result=self.config.copy()
        if not include_key:result['has_api_key']=bool(result.pop('api_key'))
        return result
    def chat(self,messages,**kwargs):
        data=json.loads(messages[1]['content']);self.calls.append(data)
        if 'insights' in data:
            if self.fail_summary:raise RuntimeError('测试：摘要响应失败')
            return json.dumps({'insights':data['insights']},ensure_ascii=False)
        return json.dumps({'insights':[{'insight':'学习到：'+r['content'][:40],'evidence':[{'source_id':r['source_id'],'quote':r['content'][:20]}]} for r in data['originals']]},ensure_ascii=False)


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=CreativeStore(Path(self.tmp.name)/'content.db')
        self.a=row('A','先考虑平时在哪些地方穿，避免买回来一直闲置。')
        self.b=row('B','不着急下决定，试穿以后自己觉得喜欢再选。')
        self.c=row('C','买衣服也要考虑衣柜里已经有的衣服能不能搭。')
        self.catalog=Catalog([self.a]);self.model=Model()
        self.svc=KnowledgeLearning(self.store,self.catalog,self.model,debounce=.15,scan_interval=.03)
        self.svc.set_auto(False)
    def tearDown(self):
        self.svc.close();self.tmp.cleanup()
    def wait_for(self,predicate,timeout=5):
        deadline=time.monotonic()+timeout
        with self.svc.changed:
            while True:
                state=self.svc.status()
                if predicate(state):return state
                remaining=deadline-time.monotonic()
                if remaining<=0:self.fail('等待状态超时: '+str(state.get('tasks')))
                self.svc.changed.wait(min(.05,remaining))
    def run_task(self,mode='incremental',expected='done'):
        task=self.svc.submit(mode)['task'];self.assertIsNotNone(task)
        self.svc.start()
        state=self.wait_for(lambda s:any(t['task_id']==task['task_id'] and t['status'] in ('done','failed') for t in s['tasks']))
        latest=next(t for t in state['tasks'] if t['task_id']==task['task_id']);self.assertEqual(latest['status'],expected,latest)
        return state,latest
    def test_manual_incremental_and_full(self):
        first,_=self.run_task();vid=first['active_version'];self.assertEqual(len(self.model.calls),2)
        self.catalog.rows.append(self.b)
        second,t=self.run_task();self.assertEqual(t['changed_count'],1)
        self.assertEqual(self.model.calls[2]['originals'],originals([self.b]));self.assertEqual(second['current']['note_count'],2)
        self.assertEqual(self.svc.version(second['active_version'])['changes']['added_sources'],1)
        count=len(self.model.calls);self.assertIsNone(self.svc.submit('incremental')['task']);self.assertEqual(len(self.model.calls),count)
        third,t=self.run_task('full');self.assertEqual(t['changed_count'],2);self.assertNotEqual(third['active_version'],second['active_version'])
        self.assertEqual(self.model.calls[count]['originals'],originals([self.a,self.b]))
        self.svc.restore(vid);self.assertFalse(self.svc.status()['auto_update']);self.assertEqual(read_active(self.store,self.catalog.rows)['version'],vid)
    def test_auto_debounce_and_disable(self):
        self.svc.start();time.sleep(.1);self.assertEqual(self.model.calls,[])
        self.svc.set_auto(True);first=self.wait_for(lambda s:s['current'] is not None);vid=first['active_version'];self.assertEqual(first['tasks'][0]['trigger'],'auto')
        self.catalog.rows.append(self.b);self.svc.signal();time.sleep(.04)
        self.catalog.rows.append(self.c);self.svc.signal();time.sleep(.04)
        self.assertEqual(self.svc.status()['active_version'],vid)
        second=self.wait_for(lambda s:s['active_version']!=vid);self.assertEqual(second['current']['source_count'],3)
        self.assertEqual(len([p for p in self.model.calls if 'originals' in p]),2)
        self.svc.set_auto(False);self.catalog.rows.pop();self.svc.signal();time.sleep(.25)
        self.assertEqual(self.svc.status()['active_version'],second['active_version']);self.assertEqual(self.svc.status()['pending']['removed'],1)
    def test_failed_summary_preserves_old_and_retry_reuses_batches(self):
        first,_=self.run_task();vid=first['active_version'];self.catalog.rows.append(self.b)
        self.model.fail_summary=True;failed,t=self.run_task(expected='failed');self.assertEqual(failed['active_version'],vid)
        before=len([p for p in self.model.calls if 'originals' in p]);self.model.fail_summary=False
        self.svc.retry(t['task_id']);done=self.wait_for(lambda s:s['active_version']!=vid)
        self.assertEqual(done['tasks'][0]['status'],'done');self.assertEqual(len([p for p in self.model.calls if 'originals' in p]),before)
    def test_deletion_and_revision_snapshot(self):
        self.catalog.rows.append(self.b);first,_=self.run_task('full');vid=first['active_version'];snap=read_active(self.store,self.catalog.rows)
        self.catalog.rows=[self.b];filtered=read_active(self.store,self.catalog.rows)
        self.assertTrue(filtered['insights']);self.assertEqual({e['source_id'] for n in filtered['insights'] for e in n['evidence']},{'B'})
        self.assertEqual(filter_snapshot(snap,self.catalog.rows)['insights'],filtered['insights'])
        self.assertEqual(self.svc.source('A',vid)['content'],self.a['content'])
        updated,t=self.run_task();self.assertEqual(t['changed_count'],0)
        self.assertEqual(updated['current']['source_count'],1);self.assertEqual(updated['current']['note_count'],1)
        self.catalog.rows=[];self.assertEqual(read_active(self.store,[])['insights'],[])
        final,_=self.run_task();self.assertEqual(final['current']['summary_count'],0)
        with self.assertRaises(ValueError):self.svc.restore(vid)
    def test_legacy_migration(self):
        # Separate pre-upgrade DB, with a legacy pointer and one unrelated batch.
        store=CreativeStore(Path(self.tmp.name)/'legacy.db');rs=originals([self.a])
        n={'insight':'旧版真实知识','evidence':[{'source_id':'A','quote':self.a['content']}]}
        with store.connect(write=True) as db:
            db.execute('CREATE TABLE corpus_learning_cache(cache_key TEXT PRIMARY KEY,result_json TEXT NOT NULL)')
            for k,v in [('active',{'version':'old','hashes':hashes(rs)}),('old',{'insights':[n],'learned_at':'2026-01-01T00:00:00+00:00','model':'fixture'}),('batch',[n]),('corrupt',None)]:
                db.execute('INSERT INTO corpus_learning_cache VALUES(?,?)',(k,json.dumps(v) if v is not None else '{'))
        migrated=KnowledgeLearning(store,self.catalog,self.model);state=migrated.status()
        self.assertEqual(state['current']['mode'],'migration');self.assertEqual(read_active(store,[self.a])['insights'],[n]);self.assertEqual(self.model.calls,[])
        again=KnowledgeLearning(store,self.catalog,self.model);self.assertEqual(again.status()['active_version'],state['active_version'])
    def test_restart_resume_successful_parts(self):
        self.catalog.rows.append(self.b);self.model.fail_summary=True
        state,t=self.run_task('full',expected='failed');self.svc.close()
        # Simulate process interruption after a successful learning batch, before summary.
        with self.store.connect(write=True) as db:
            db.execute("UPDATE creation_knowledge_tasks SET status='running',error=NULL,finished_at=NULL WHERE task_id=?",(t['task_id'],))
        count=len([p for p in self.model.calls if 'originals' in p]);self.model.fail_summary=False
        self.svc=KnowledgeLearning(self.store,self.catalog,self.model,debounce=.1,scan_interval=.03)
        self.assertEqual(self.svc.status()['tasks'][0]['status'],'queued');self.svc.start()
        final=self.wait_for(lambda s:s['current'] is not None);self.assertEqual(final['tasks'][0]['task_id'],t['task_id'])
        self.assertEqual(len([p for p in self.model.calls if 'originals' in p]),count)
    def test_missing_model_and_duplicate_tasks(self):
        self.model.config['api_key']='';self.svc.set_auto(True);self.svc.start();time.sleep(.1)
        self.assertEqual(self.svc.status()['tasks'],[])
        with self.assertRaises(ValueError):self.svc.submit('full')
        self.svc.close();self.svc.set_auto(False);self.model.config['api_key']='fixture-secret'
        a=self.svc.submit('full')['task'];b=self.svc.submit('full');self.assertTrue(b['already_running']);self.assertEqual(a['task_id'],b['task']['task_id'])
        self.assertEqual(read_active(self.store,self.catalog.rows)['insights'],[])

if __name__=='__main__':unittest.main()
