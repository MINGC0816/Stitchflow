"""Query association, explicit LLM selection and invalidation; numeric fixture only."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.reference_av.reference_retrieval_v2 import ReferenceRetrieval,documents,parse_matches,fair_limit
from app.shared.vector_index_v2 import IndexPendingError
from tests.test_vector_index_v2 import NumericClient


def case(i):
    return dict(global_id=f'learning:C{i}',learning_id='learning',case_id=f'C{i}',video_id='video',
                visual_content='画面'+str(i),visual_method='逐件展开并调整对象细节'+str(i),expression_intent='意图',applicability='成立条件',visual_usage='使用方式',
                original_text='原文',frame_groups=[['F000001']],review_status='candidate')


class Filter:
    def __init__(self):self.bad=False;self.calls=[]
    def get(self):return dict(base_url='http://fixture.invalid',model='filter-fixture',temperature=.3,max_tokens=4000,timeout_seconds=20)
    def chat(self,messages,**kwargs):
        self.calls.append(messages);payload=json.loads(messages[1]['content'][0]['text'])
        matches=[dict(query_id=q['query']['query_id'],experience_ids=[c['global_id'] for c in q['candidates'][:5]]) for q in payload['queries']]
        if self.bad:matches[0]['experience_ids']=['not-recalled']
        return dict(choices=[dict(finish_reason='stop',message=dict(content=json.dumps({'matches':matches})))])


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        self.cases=[case(i) for i in range(30)];self.filter=Filter();self.client=NumericClient()
        self.service=ReferenceRetrieval(SimpleNamespace(llm=self.filter),self.root,client=self.client)
        self.addCleanup(self.service.close)
        self.source=patch('app.reference_av.reference_retrieval_v2.effective_cases',side_effect=lambda _:copy.deepcopy(self.cases));self.source.start();self.addCleanup(self.source.stop)
        self.queries=[dict(query_id=f'Q{i}',start_frame_id='F000001',end_frame_id='F000009',visual_query='可见动作'+str(i)) for i in range(3)]
    def test_true_recall_then_explicit_filter_and_dedup_associations(self):
        self.service.build_reference_index();result=self.service.search_reference_experiences(self.queries,self.filter.get())
        self.assertEqual(len(result['experiences']),5)
        self.assertTrue(all(len(m['experience_ids'])==5 for m in result['matches']))
        self.assertTrue(all(len(rows)==20 for rows in result['retrieval_trace']['recall'].values()))
        self.assertEqual(len(self.filter.calls),1)
        self.assertEqual(result['experiences'][0]['applicability'],'成立条件')
        self.assertTrue(list((self.service.root/'retrieval').glob('*/result.json')))
    def test_update_empty_failure_and_old_index_never_returned(self):
        self.assertRaises(IndexPendingError,self.service.search_reference_experiences,self.queries,self.filter.get())
        self.service.build_reference_index();self.cases[0]['review_status']='rejected';self.cases.pop(0)
        with self.assertRaises(IndexPendingError):self.service.search_reference_experiences(self.queries,self.filter.get())
        self.service.build_reference_index();self.filter.bad=True
        with self.assertRaises(ValueError):self.service.search_reference_experiences(self.queries,self.filter.get())
        self.cases.clear()
        with self.assertRaises(IndexPendingError):self.service.search_reference_experiences(self.queries,self.filter.get())
        self.service.build_reference_index();before=len(self.client.calls)
        result=self.service.search_reference_experiences(self.queries,self.filter.get());self.assertEqual(result['experiences'],[]);self.assertEqual(before,len(self.client.calls))
    def test_fair_budget_does_not_drop_retained_associations(self):
        queries=[dict(query_id=f'Q{i}') for i in range(12)];selected={q['query_id']:[f'{i}:{j}' for j in range(5)] for i,q in enumerate(queries)}
        selected['Q11'][4]=selected['Q0'][0]
        matches,ids=fair_limit(queries,selected,40)
        self.assertEqual(len(ids),40);self.assertTrue(all(matches[q['query_id']] for q in queries))
        self.assertIn(selected['Q0'][0],matches['Q11'])
        with self.assertRaises(ValueError):parse_matches({'matches':[{'query_id':'q','experience_ids':['unknown']}]},{'q':{'known'}})

    def test_production_recall_pins_corpus_and_adds_no_filter_call(self):
        self.service.build_reference_index();snapshot=self.service.production_snapshot()
        self.cases=[case(100)];self.service.build_reference_index()
        result=self.service.recall_for_production(self.queries,snapshot)
        self.assertTrue(result['experiences'])
        self.assertTrue(all(e['case_id']!='C100' for e in result['experiences']))
        self.assertEqual(result['retrieval_trace']['generation_id'],snapshot['generation_id'])
        self.assertEqual(self.filter.calls,[])
        self.assertLessEqual(len(result['experiences']),12)
        self.assertTrue(all(len(m['experience_ids'])<=5 for m in result['matches']))
        snapshot['documents'][0]['text']='modified'
        with self.assertRaises(ValueError):self.service.recall_for_production(self.queries,snapshot)

    def test_method_embedding_recalls_action_structure_and_returns_complete_experience(self):
        match=self.cases[1];match.update(visual_content='厨房中整理餐具',visual_method='逐件展开对象并调整边缘',
            matching_reason='整理细节承接日常投入',target_expression='把每个细节做好',editing_method='保留逐件调整的完成节点')
        decoy=self.cases[0];decoy.update(visual_content='店员展示衣物',visual_method='快速抛出物品')
        self.client.mapping={self.queries[0]['visual_query']:[1.,0.],match['visual_method']:[1.,0.],decoy['visual_method']:[-1.,0.]}
        for c in self.cases[2:]:self.client.mapping[c['visual_method']]=[0.,1.]
        self.service.build_reference_index()
        self.assertEqual(self.client.calls[0],[c['visual_method'] for c in self.cases])
        snapshot=self.service.production_snapshot();result=self.service.recall_for_production(self.queries[:1],snapshot)
        self.assertEqual(result['retrieval_trace']['recall']['Q0'][0]['experience_id'],match['global_id'])
        self.assertEqual(result['experiences'][0],match)
        self.assertEqual(self.filter.calls,[])

    def test_production_snapshot_requires_current_method_documents(self):
        old=[dict(d,text=d['metadata']['visual_content']) for d in documents(self.cases)]
        self.service.index.build('reference_visual',old,self.client)
        with self.assertRaises(IndexPendingError):self.service.production_snapshot()
        self.service.build_reference_index()
        snapshot=self.service.production_snapshot()
        self.assertTrue(all(d['text']==d['metadata']['visual_method'] for d in snapshot['documents']))

    def test_production_recall_deduplicates_methods_preserving_query_links(self):
        for item in self.cases:
            item.update(experience_name='同一方法',visual_method='逐件整理',reusable_experience='用工作细节表达用心')
        self.service.build_reference_index();snapshot=self.service.production_snapshot()
        result=self.service.recall_for_production(self.queries,snapshot)
        self.assertEqual(len(result['experiences']),1)
        allowed={e['global_id'] for e in result['experiences']}
        self.assertTrue(all(set(m['experience_ids'])<=allowed for m in result['matches']))
    def test_background_job_final_read_without_polling(self):
        job=self.service.submit('build',{});self.service.executor.shutdown(wait=True)
        result=self.service.job(job['job_id']);self.assertEqual(result['status'],'done',result)

    def test_http_settings_build_and_final_job_without_polling(self):
        from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
        from urllib.request import Request,urlopen
        from urllib.error import HTTPError
        import threading
        from app.reference_av.reference_av_api import ReferenceAVAPI
        from app.paths import PROJECT_ROOT
        adapter=ReferenceAVAPI(SimpleNamespace(retrieval=self.service),PROJECT_ROOT)
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def send_data(self,value,status=200,mime='application/json'):
                raw=value if isinstance(value,bytes) else json.dumps(value).encode()
                self.send_response(status);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
            def do_GET(self):adapter.handle(self,'GET')
            def do_POST(self):adapter.handle(self,'POST')
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        base=f'http://127.0.0.1:{server.server_port}/api/reference-av/v2/'
        def post(path,body,headers=None):
            with urlopen(Request(base+path,data=json.dumps(body).encode(),headers={'Content-Type':'application/json',**(headers or {})})) as response:return json.load(response)
        config=post('embedding-settings',dict(base_url='http://127.0.0.1:8791/v1',model='Qwen3-Embedding-0.6B',api_key='fixture-key'))
        self.assertTrue(config['has_api_key']);self.assertNotIn('api_key',config)
        with self.assertRaises(HTTPError) as caught:post('embedding-settings',{}, {'Origin':'https://unrelated.invalid'})
        self.assertEqual(caught.exception.code,403)
        job=post('index/build',{});self.service.executor.shutdown(wait=True)
        with urlopen(base+'jobs/'+job['job_id']) as response:result=json.load(response)
        self.assertEqual(result['status'],'done')

    def test_learning_and_case_edit_update_only_the_vector_index(self):
        self.source.stop()  # This integration case uses the actual effective_cases implementation.
        from tests.test_reference_av_stage07 import seed
        from tests.test_reference_experiences_v2 import Fake
        from app.reference_av.reference_av_service import ReferenceAVService
        from app.shared.video_evidence_v2 import settings
        root=self.root/'integration';root.mkdir();seed(root)
        llm=Fake();reference=ReferenceAVService(root,llm);retrieval=ReferenceRetrieval(reference,root,client=NumericClient())
        reference.retrieval=retrieval;self.addCleanup(retrieval.close);self.addCleanup(reference.close)
        rid,_=reference.store.create('av-test',settings({}));reference.execute(rid)
        lid=reference.start_learning(rid)['learning_id']
        reference.learning_executor.shutdown(wait=True)
        retrieval.executor.submit(lambda:None).result(timeout=20)
        self.assertEqual(reference.store.learning_get(lid)['status'],'done')
        self.assertEqual(retrieval.status()['document_count'],1)
        count=len(llm.calls)
        edit=reference.edit_learning(rid,lid,'case','C1',dict(review_status='rejected',expected_revision=1))
        retrieval.executor.submit(lambda:None).result(timeout=20)
        self.assertEqual(retrieval.job(edit['index_job_id'])['status'],'done')
        self.assertEqual(retrieval.status()['document_count'],0);self.assertEqual(len(llm.calls),count)

if __name__=='__main__':unittest.main()
