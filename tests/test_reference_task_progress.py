"""Unified task history and incremental batch progress without model calls."""
import tempfile
from types import SimpleNamespace
from app.collection.collection_store import CollectionStore
from app.reference_av.reference_av_api import ReferenceAVAPI
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from app.reference_av.reference_av_service import ReferenceAVService

class TaskProgressTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service=ReferenceAVService(Path(self.tmp.name))
        self.addCleanup(self.service.close)

    def test_library_statistics_cover_all_pages_and_ignore_list_filters(self):
        rows=[dict(video_id=str(i),learning_status=status) for i,status in enumerate(['done']*12+['active','failed','pending'])]
        with patch.object(self.service,'_reference_rows',return_value=(rows,len(rows))):
            page=self.service.videos(page=2,page_size=10)
        expected=dict(total=15,done=12,active=1,pending=1,failed=1)
        self.assertEqual(len(page['items']),5)
        self.assertEqual(page['statistics'],expected)
        with patch.object(self.service,'_reference_rows',side_effect=[(rows,len(rows)),([rows[-1]],1)]) as listing:
            filtered=self.service.videos(q='特定标题',status='learning_pending',page_size=10)
        self.assertEqual(filtered['total'],1)
        self.assertEqual(filtered['statistics'],expected)
        self.assertEqual(listing.call_args_list[0].args,())

    def test_pagination_filter_and_history_beyond_100(self):
        for i in range(105):
            bid,_=self.service.store.batch_create('reference_prepare',[str(i)],{},False)
            self.service.store.batch_update(bid,status='done',completed=1,stage='完成')
        bid,_=self.service.store.batch_create('reference_prepare',['bad','good'],{},False)
        self.service.store.batch_update(bid,status='partial',completed=1,failed=[{'video_id':'bad','error':'fixture error'}])
        result=self.service.task_history(page=11,page_size=10)
        self.assertEqual(result['total'],106)
        self.assertEqual(len(result['items']),6)
        filtered=self.service.task_history(status='partial',q=bid)
        self.assertEqual(filtered['total'],1)
        item=filtered['items'][0]
        self.assertEqual(item['failed'][0]['video_id'],'bad')
        self.assertIn('2/2',item['detail'])
        self.assertTrue(item['completed_at'])
        self.assertEqual(self.service.task_history(status='running')['total'],0)

    def test_batch_reports_progress_before_slow_child_finishes(self):
        bid,_=self.service.store.batch_create('reference_prepare',['slow','fast'],{},False)
        gate=threading.Event()
        def enqueue(vid,config):
            if vid=='slow':gate.wait(5)
            return {'run_id':vid,'reused':False}
        with patch.object(self.service,'enqueue',side_effect=enqueue),patch.object(self.service,'detail',return_value={'status':'done'}):
            future=self.service.batch_executor.submit(self.service.execute_batch,bid)
            try:
                import time
                deadline=time.monotonic()+3
                while time.monotonic()<deadline and self.service.batch_get(bid)['completed']!=1:time.sleep(.02)
                current=self.service.batch_get(bid)
                self.assertEqual(current['completed'],1)
                self.assertEqual(current['status'],'running')
                self.assertFalse(future.done())
            finally:gate.set();future.result(timeout=5)
        self.assertEqual(self.service.batch_get(bid)['completed'],2)
        self.assertEqual(self.service.batch_get(bid)['status'],'done')

    def test_interrupted_batch_can_resume(self):
        bid,_=self.service.store.batch_create('reference_prepare',['a','b'],{},True)
        self.service.store.recover()
        with patch.object(self.service,'batch_enqueue',return_value={'status':'queued'}) as submit:
            self.service.batch_retry(bid)
            submit.assert_called_once_with(['a','b'],{},True)

    def test_task_metadata_for_all_types_and_historical_titles(self):
        catalog=CollectionStore(self.service.data/'collections.db')
        with catalog.connection() as db:
            db.executemany("INSERT INTO videos(video_id,source_url,title,first_seen_at,last_seen_at) VALUES(?,?,?,?,?)",[
                ('v-real','https://example.invalid/1','真实参考视频名称','2026-01-01','2026-01-01'),
                ('v-old','https://example.invalid/2','   ','2026-01-01','2026-01-01')])
        rid,_=self.service.store.create('v-real',{})
        lid,_=self.service.store.learning_create(rid,'v-real','fixture','fixture')
        visual,_=self.service.store.visual_create(rid,{},[])
        old,_=self.service.store.create('v-old',{})
        self.service.store.finish(old,{'source':{'title':'历史视频标题'}},{},[],[],[])
        missing,_=self.service.store.create('v-missing',{})
        bid,_=self.service.store.batch_create('reference_prepare',['v-real'],{},True)
        self.service.retrieval=SimpleNamespace(task_history=lambda limit: [dict(id='index1',kind='index',label='更新参考索引',object_id='',status='done',stage='完成',created_at='2026-01-01',updated_at='2026-01-02')])
        # Exercise the actual HTTP adapter, not just the store method.
        result=[]
        h=SimpleNamespace(path='/api/reference-av/tasks?page=1&page_size=10',send_data=lambda data,status=200:result.append((data,status)))
        self.assertTrue(ReferenceAVAPI(self.service,self.service.data).handle(h,'GET'))
        data,status=result[0];self.assertEqual(status,200)
        self.assertEqual(data['total'],7)
        by_id={next(item[k] for k in ('run_id','learning_id','visual_run_id','batch_id','id') if k in item):item for item in data['items']}
        for key,kind in [(rid,'参考视频预处理'),(lid,'音画学习'),(visual,'画面知识')]:
            self.assertEqual(by_id[key]['object_name'],'真实参考视频名称')
            self.assertEqual(by_id[key]['video_id'],'v-real')
            self.assertEqual(by_id[key]['task_type'],kind)
        self.assertEqual(by_id[old]['object_name'],'历史视频标题')
        self.assertEqual(by_id[missing]['object_name'],'v-missing')
        self.assertEqual(by_id[bid]['object_name'],'批量参考视频')
        self.assertEqual(by_id[bid]['task_type'],'批量准备参考库')
        self.assertEqual(by_id['index1']['object_name'],'参考视觉索引')
        self.assertEqual(by_id['index1']['task_type'],'更新参考索引')
        self.assertEqual(self.service.task_history(q='真实参考视频名称')['total'],3)
        self.assertEqual(self.service.task_history(q='历史视频标题')['total'],1)
        self.assertEqual(self.service.task_history(q='音画学习')['total'],1)
        # Catalog removal does not erase the title saved in historical evidence.
        with catalog.connection() as db:db.execute("DELETE FROM videos WHERE video_id='v-old'")
        self.assertEqual(self.service.task_history(q='历史视频标题')['items'][0]['object_name'],'历史视频标题')
