"""Controlled vectors are mathematical/protocol fixtures, not semantic acceptance."""
import copy
import json
import tempfile
import threading
import unittest
from contextlib import closing
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import numpy as np
from app.shared.embedding_v2 import EmbeddingSettings,EmbeddingClient,normalize,model_identity
from app.shared.vector_index_v2 import VectorIndex,IndexPendingError,documents_hash


def doc(identifier,text='same',metadata=None):
    return dict(document_id=identifier,source_run_id='analysis1',asset_or_video_id='video1',clip_or_case_id=identifier,text=text,metadata=metadata or {})


class NumericClient:
    def __init__(self):
        self.config=dict(base_url='http://math.invalid/v1',model='numeric-fixture',query_instruction='',revision=1)
        self.calls=[];self.mapping={};self.last_trace=[];self.on_embed=None
    def snapshot(self):return dict(self.config)
    def embed(self,texts,**kwargs):
        self.calls.append(list(texts))
        if self.on_embed:self.on_embed()
        return np.stack([normalize(self.mapping.get(t,[1.,0.])) for t in texts])


class IndexTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        self.index=VectorIndex(self.root/'vectors.db');self.client=NumericClient()
    def test_normalization_stable_order_and_little_endian(self):
        self.client.mapping={'north':[0.,8.],'east':[10.,0.]}
        docs=[doc('z','east'),doc('b','north'),doc('a','east')]
        generation=self.index.build('reference_visual',docs,self.client)
        rows=self.index.search('reference_visual',[[1.,0.]],docs,self.client.snapshot())[0]
        self.assertEqual([r['document_id'] for r in rows],['a','z','b'])
        self.assertAlmostEqual(rows[0]['score'],1)
        with self.index.db() as db:
            blob=db.execute('SELECT vector FROM vector_documents WHERE generation_id=? AND document_id=?',(generation['generation_id'],'a')).fetchone()[0]
        self.assertEqual(blob,np.array([1.,0.],dtype='<f4').tobytes())
        for v in ([0,0],[float('nan'),1],[True,1]):
            with self.assertRaises(ValueError):normalize(v)
    def test_incremental_edit_rejection_deletion_and_model_switch(self):
        docs=[doc('a'),doc('b','other')];first=self.index.build('reference_visual',docs,self.client)
        self.assertEqual(first['embedded'],2)
        self.assertTrue(self.index.build('reference_visual',docs,self.client)['reused'])
        docs[0]['metadata']['applicability']='人工修改'
        with self.assertRaises(IndexPendingError):self.index.search('reference_visual',[[1,0]],docs,self.client.snapshot())
        self.assertEqual(self.index.build('reference_visual',docs,self.client)['embedded'],0)
        docs[0]['text']='changed';self.assertEqual(self.index.build('reference_visual',docs,self.client)['embedded'],1)
        docs.pop()
        with self.assertRaises(IndexPendingError):self.index.checked_generation('reference_visual',docs,self.client.snapshot())
        self.index.build('reference_visual',docs,self.client)
        self.client.config['model']='other-model'
        with self.assertRaises(IndexPendingError):self.index.checked_generation('reference_visual',docs,self.client.snapshot())
        self.assertEqual(self.index.build('reference_visual',docs,self.client)['embedded'],1)
    def test_atomic_failed_build_and_source_change(self):
        docs=[doc('a')];first=self.index.build('reference_visual',docs,self.client)
        changed=[doc('a','new')]
        with self.assertRaises(IndexPendingError):self.index.build('reference_visual',changed,self.client,source_check=lambda:'changed')
        self.assertEqual(self.index.active('reference_visual')['generation_id'],first['generation_id'])
        self.client.mapping['new']=[1.,0.,0.]
        changed.append(doc('old','same'))
        with self.assertRaises(ValueError):self.index.build('reference_visual',changed,self.client)
        self.assertEqual(self.index.active('reference_visual')['generation_id'],first['generation_id'])
    def test_concurrent_build_and_restart_do_not_publish_partial(self):
        first=self.index.build('reference_visual',[doc('a')],self.client)
        started=threading.Event();release=threading.Event();errors=[]
        self.client.on_embed=lambda:(started.set(),release.wait(10))
        def build():
            try:self.index.build('reference_visual',[doc('b','new')],self.client)
            except Exception as error:errors.append(error)
        thread=threading.Thread(target=build);thread.start();self.assertTrue(started.wait(5))
        try:
            other=VectorIndex(self.root/'vectors.db')
            self.assertEqual(other.active('reference_visual')['generation_id'],first['generation_id'])
            with self.assertRaisesRegex(ValueError,'正在构建'):other.build('reference_visual',[doc('c')],NumericClient())
        finally:release.set();thread.join(10)
        self.assertFalse(errors)
        with self.index.db() as db:db.execute("INSERT INTO vector_generations(generation_id,kind,provider_model_id,model,dimension,source_snapshot_hash,status,version,created_at) VALUES('unfinished','raw_usage','x','x',NULL,'x','building','v2.0.retrieval','now')")
        self.index.recover()
        with self.index.db() as db:self.assertEqual(db.execute("SELECT status FROM vector_generations WHERE generation_id='unfinished'").fetchone()[0],'interrupted')
    def test_empty_and_three_logical_kinds(self):
        result=self.index.build('raw_visual',[],self.client);self.assertEqual(result['dimension'],0)
        self.assertEqual(self.index.search('raw_visual',[[1,0]],[],self.client.snapshot()),[[]])
        self.index.build('raw_usage',[doc('a')],self.client)
        self.assertIsNone(self.index.active('reference_visual'))


class EmbeddingHTTPTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        self.mode='valid';self.calls=0;owner=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                owner.calls+=1;body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                if owner.mode=='429':self.send_response(429);self.end_headers();return
                self.send_response(200);self.send_header('Content-Type','application/json');self.end_headers()
                rows=[dict(index=i,embedding=[float(i+1),1.]) for i in range(len(body['input']))][::-1]
                if owner.mode=='duplicate':rows[-1]['index']=rows[0]['index']
                if owner.mode=='nan':rows[0]['embedding']=[float('nan'),1.]
                if owner.mode=='dimension':rows[0]['embedding']=[1.,2.,3.]
                self.wfile.write(json.dumps({'data':rows}).encode())
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        self.settings=EmbeddingSettings(self.root/'settings.db')
        self.settings.save(dict(base_url=f'http://127.0.0.1:{server.server_port}/v1',api_key='local-fixture-only'))
        self.client=EmbeddingClient(self.settings,self.root/'records')
    def test_order_single_batch_secret_and_revision(self):
        result=self.client.embed(['a','b']);self.assertTrue(np.allclose(result[0],normalize([1.,1.])))
        self.assertEqual(self.client.embed(['a']).shape,(1,2));self.assertNotIn('api_key',self.settings.get())
        with self.assertRaises(ValueError):self.settings.save({'expected_revision':1,'model':'changed'})
    def test_protocol_errors_and_bounded_retries(self):
        for mode in ('duplicate','nan','dimension'):
            self.mode=mode
            with self.assertRaises(ValueError):self.client.embed(['a','b'])
        self.mode='429';before=self.calls
        with patch('app.shared.embedding_v2.time.sleep'):
            with self.assertRaisesRegex(RuntimeError,'429'):self.client.embed(['a'])
        self.assertEqual(self.calls-before,3)

if __name__=='__main__':unittest.main()
