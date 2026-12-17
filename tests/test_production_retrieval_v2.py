"""Real NumPy vector sorting with explicit mathematical/model protocol fixtures."""
import copy
import json
import tempfile
import unittest
import hashlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.production.production_clip_search import ClipSearch
from app.production.production_store import ProductionStore, dumps
from app.production.production_retrieval_v2 import ProductionRetrievalV2,anchors,parse_units,merge_order,overlap_groups,direction_order
from app.production.production_api import ProductionAPI
from app.shared.vector_index_v2 import VectorIndex, IndexPendingError
from tests.test_vector_index_v2 import NumericClient


class Model:
    def __init__(self):
        self.calls=[];self.output=None;self.decisions=None;self.fail_filter=False;self.callback=None
        self.config=dict(model='protocol-fixture',base_url='http://fixture.invalid',temperature=.3,max_tokens=8000,timeout_seconds=30,has_api_key=True)
    def get(self):return dict(self.config)
    def chat(self,messages,**kwargs):
        p=json.loads(messages[1]['content'][0]['text']);self.calls.append(p)
        if p['task']=='v2.retrieval.units':
            result=self.output or dict(units=[dict(first_segment_id=p['segments'][0]['id'],last_segment_id=p['segments'][-1]['id'],
                expression_intent='保留否定与转折',visual_requirement='可能辅助表达，仍待视觉核验',usage_queries=['usage'],visual_queries=['visual'])])
        else:
            if self.fail_filter:raise RuntimeError('fixture filter failure')
            result=self.decisions or dict(decisions=[dict(unit_id=c['unit_id'],clip_id=c['clip_id'],keep=True,reason='文字不足以确认冲突，保留待视觉判断') for c in p['candidates']])
        if self.callback:self.callback()
        return dict(choices=[dict(finish_reason='stop',message=dict(content=json.dumps(result,ensure_ascii=False)))])


class RawFixture:
    def __init__(self,root):
        self.root=root/'visual';self.root.mkdir();self.store=ProductionStore(root/'production.db');self.rows=[];self.stale=set();self.disabled=set()
        self.client=NumericClient();self.index=VectorIndex(root/'vectors.db');self.v2=self;self.production=self
    def asset(self,aid):
        if aid not in {c['asset_id'] for c in self.rows}:raise LookupError('not found')
        return dict(id=aid,path='assets/'+aid+'.mp4',status='missing' if aid in self.stale else 'ready')
    def path(self,relative):return self.root.parent/relative
    def selected(self,ids=None):
        return {c['asset_id']:dict(result=dict(input=dict(enabled_indexes=['raw_usage'] if c['asset_id'] in self.disabled else ['raw_usage','raw_visual']))) for c in self.rows if c['asset_id'] not in self.stale and (ids is None or c['asset_id'] in ids)}
    def clips(self,ids):return copy.deepcopy([c for c in self.rows if c['asset_id'] not in self.stale and (ids is None or c['asset_id'] in ids)])
    def documents(self,kind):
        result=[]
        for c in self.clips(None):
            if kind=='raw_visual' and c['asset_id'] in self.disabled:continue
            entries=[(c['id'],c['visual_content'],c)] if kind=='raw_visual' else [(c['id']+':'+u['use_id'],u['content'],dict(c,matching_use=u)) for u in c['suitable_contents']]
            for did,content,meta in entries:result.append(dict(document_id=did,source_run_id=c['analysis_id'],asset_or_video_id=c['asset_id'],clip_or_case_id=c['clip_id'],text=content,metadata=meta))
        return result
    def add(self,i,asset=None,uses=1,start=None,end=None):
        aid=asset or f'A{i}';start=i*2000 if start is None else start;end=start+1000 if end is None else end
        content=('synthetic-'+aid).encode();source=self.path('assets/'+aid+'.mp4');source.parent.mkdir(exist_ok=True);source.write_bytes(content)
        row=dict(id=f'R{i}:C1',analysis_id=f'R{i}',clip_id='C1',asset_id=aid,asset_name=aid+'.mp4',fingerprint=hashlib.sha256(content).hexdigest(),
            start_ms=start,end_ms=end,visual_content='picture-'+str(i),preprocess_id=f'R{i}',start_frame_id='F000001',end_frame_id='F000002',source_duration_ms=999999,
            suitable_contents=[dict(use_id=f'U{u}',id=f'U{u}',content=f'use-{i}-{u}',experience_ids=[],evidence_frame_ids=['F000001']) for u in range(uses)],quality_observations=[])
        self.rows.append(row)
        with self.store.connect(True) as db:
            db.execute('INSERT OR IGNORE INTO video_assets(id,fingerprint,name,path,metadata,created_at) VALUES(?,?,?,?,?,?)',(aid,'fp-'+aid,aid+'.mp4','synthetic.mp4','{}','fixture'))
        return row
    def build(self):
        for kind in ('raw_usage','raw_visual'):self.index.build(kind,self.documents(kind),self.client)


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name);self.raw=RawFixture(self.root);self.model=Model();self.service=ProductionRetrievalV2(self.raw,self.model)
    def retrieve(self,**kwargs):return self.service.retrieve_candidates('不是催促成交，而是让她慢慢挑。','',kwargs.pop('asset_ids',list(dict.fromkeys(c['asset_id'] for c in self.raw.rows))),**kwargs)
    def test_original_coverage_negation_whitespace_and_project_duration(self):
        script='  不是催促。\n而是尊重！  '
        seg=anchors(script);self.assertEqual(''.join(s['text'] for s in seg),script)
        out=dict(units=[dict(first_segment_id=seg[0]['id'],last_segment_id=seg[-1]['id'],expression_intent='不是催促而是尊重',visual_requirement='不规定镜头',usage_queries=[],visual_queries=[])])
        unit=parse_units(out,script,seg)[0];self.assertEqual(unit['original_text'],script);self.assertEqual(script[unit['start_char']:unit['end_char']],script)
        self.assertEqual(unit['estimated_end_ms'],len('不是催促而是尊重')*250)
        project=dict(script=script,segments=[dict(id='stored',text=script,duration_ms=9876)])
        self.assertEqual(anchors(script,project)[0]['end_ms'],9876)
        bad=copy.deepcopy(out);bad['units']*=2
        with self.assertRaises(ValueError):parse_units(bad,script,seg)
        with self.assertRaises(ValueError):anchors(script,dict(segments=[dict(id='S',text='改写',duration_ms=1)]))
    def test_query_counts_empty_text_duplicates_and_unknown_segments(self):
        script='甲。乙。';seg=anchors(script)
        base=dict(first_segment_id='S1',last_segment_id='S2',expression_intent='表达',visual_requirement='开放',usage_queries=[],visual_queries=[])
        for key,value in [('usage_queries',['a']*5),('visual_queries',['a','b','c','d']),('usage_queries',[' ']),('visual_queries',[' A ','a']),('last_segment_id','fake')]:
            with self.subTest(key=key),self.assertRaises(ValueError):parse_units(dict(units=[dict(base,**{key:value})]),script,seg)
        self.assertEqual(parse_units(dict(units=[base]),script,seg)[0]['visual_queries'],[])
    def test_real_vector_whitelist_before_topk_and_visual_only_location(self):
        for i in range(25):
            c=self.raw.add(i,uses=0 if i==24 else 1)
            self.raw.client.mapping[c['visual_content']]=[1,.5] if i==24 else [1,0]
        self.raw.client.mapping.update(usage=[1,0],visual=[1,0]);self.raw.build()
        result=self.retrieve(asset_ids=['A24']);c=result['candidates'][0]
        self.assertEqual(c['asset_id'],'A24');self.assertEqual(c['matched_uses'],[]);self.assertEqual(c['recall_sources'],['visual']);self.assertEqual(c['preprocess_id'],'R24');self.assertEqual(c['start_frame_id'],'F000001')
        self.assertNotIn('usable_ranges',c);self.assertEqual(c['end_ms'],49000)
    def test_many_uses_do_not_consume_clip_slots_and_expand_to_120(self):
        a=self.raw.add(0,uses=110);b=self.raw.add(1)
        for u in a['suitable_contents']:self.raw.client.mapping[u['content']]=[1,0]
        self.raw.client.mapping[b['suitable_contents'][0]['content']]=[1,.1]
        self.raw.client.mapping['usage']=[1,0];self.raw.build()
        result=self.retrieve(retrieval_mode='usage_only');self.assertEqual(len(result['candidates']),2)
        first=result['candidates'][0];self.assertEqual(len(first['matched_uses']),110)
        self.assertEqual([a['depth'] for a in result['retrieval_trace']['units'][0]['usage']['attempts']],[30,60,111])
        self.assertEqual(first['matched_queries'][0]['similarity'],1.)
    def test_quota_14_6_and_same_total_capacity(self):
        groups={f'C{i}':f'O{i}' for i in range(45)};usage=[f'C{i}' for i in range(25)];visual=[f'C{i}' for i in range(25,45)]
        dual,_=merge_order(usage,visual,groups,'dual');self.assertEqual(dual,usage[:14]+visual[:6])
        only,_=merge_order(usage,visual,groups,'usage_only');self.assertEqual(only,usage[:20])
        filled,_=merge_order(usage[:3],visual,groups,'dual');self.assertEqual(len(filled),20);self.assertEqual(len(set(filled)),20)
        self.assertEqual(direction_order([['a','b','c'],['a','d','c']]),['a','d','b','c'])

    def test_identical_units_reused_across_modes_and_scores_are_max_not_sum(self):
        self.raw.add(0,uses=2);self.raw.add(1);self.raw.build()
        a=self.retrieve(retrieval_mode='usage_only');b=self.retrieve(retrieval_mode='dual')
        self.assertEqual([{k:v for k,v in u.items() if k!='candidates'} for u in a['units']],[{k:v for k,v in u.items() if k!='candidates'} for u in b['units']])
        self.assertEqual(len([p for p in self.model.calls if p['task']=='v2.retrieval.units']),1)
        c=next(c for c in b['candidates'] if c['asset_id']=='A0');self.assertEqual(c['direction_scores'],dict(usage=1.,visual=1.));self.assertEqual(len(c['matched_uses']),2)
    def test_overlap_groups_do_not_union_or_hide_members(self):
        a=self.raw.add(1,asset='same',start=0,end=1000);b=self.raw.add(2,asset='same',start=100,end=900);c=self.raw.add(3,start=0,end=1000)
        groups=overlap_groups(self.raw.rows);self.assertEqual(groups[a['id']],groups[b['id']]);self.assertNotEqual(groups[a['id']],groups[c['id']])
        ids,_=merge_order([a['id'],b['id'],c['id']],[],groups,'usage_only');self.assertEqual(ids,[a['id'],c['id'],b['id']])
        self.raw.build();out=self.retrieve();self.assertEqual(len(out['candidates']),3)
        self.assertEqual({(x['start_ms'],x['end_ms']) for x in out['candidates'] if x['asset_id']=='same'},{(0,1000),(100,900)})
    def test_empty_library_success_index_failure_not_disguised_as_empty(self):
        out=self.retrieve();self.assertEqual(out['candidates'],[]);self.assertEqual(len(self.model.calls),1)
        self.raw.add(0)
        with self.assertRaises(IndexPendingError):self.retrieve()
        self.raw.build();self.raw.client.embed=lambda *a,**k:(_ for _ in ()).throw(RuntimeError('embedding failure'))
        with self.assertRaisesRegex(RuntimeError,'embedding'):self.retrieve()
    def test_insufficient_text_is_kept_and_full_decision_coverage_required(self):
        self.raw.add(0);self.raw.build();out=self.retrieve();self.assertEqual(len(out['candidates']),1);self.assertEqual(out['candidates'][0]['text_filter_state'],'kept')
        self.model.decisions=dict(decisions=[])
        with self.assertRaises(ValueError):self.retrieve()
        self.model.decisions=dict(decisions=[dict(unit_id='U1',clip_id='fake',keep=True,reason='unknown')])
        with self.assertRaises(ValueError):self.retrieve()
    def test_all_excluded_is_success_and_keeps_raw_recall_trace(self):
        c=self.raw.add(0);self.raw.build();self.model.decisions=dict(decisions=[dict(unit_id='U1',clip_id=c['id'],keep=False,reason='明确违背输入要求')])
        out=self.retrieve();self.assertEqual(out['candidates'],[]);self.assertEqual(len(out['retrieval_trace']['recalled_candidates']),1)
    def test_disabled_visual_requires_explicit_usage_only(self):
        self.raw.add(0);self.raw.disabled.add('A0');self.raw.build()
        with self.assertRaisesRegex(ValueError,'usage_only'):self.retrieve()
        self.assertTrue(self.retrieve(retrieval_mode='usage_only')['candidates'])
    def test_stale_source_and_changed_generation_fail_before_publication(self):
        self.raw.add(0);self.raw.build();self.raw.stale.add('A0')
        with self.assertRaises(IndexPendingError):self.retrieve()
        self.raw.build();out=self.retrieve();self.assertEqual(out['candidates'],[]);self.assertEqual(out['asset_failures'][0]['reason'],'source_missing')
        self.raw.stale.clear();self.raw.build();self.model.callback=lambda:self.raw.stale.add('A0')
        with self.assertRaises(IndexPendingError):self.retrieve()
    def test_durable_api_retry_reuses_units_and_old_history_is_readable(self):
        self.raw.add(0);self.raw.build();search=ClipSearch(self.raw,self.model);self.addCleanup(search.close)
        api=ProductionAPI(SimpleNamespace(clip_search=search),self.root);self.model.fail_filter=True
        request=dict(request_id='stage05_fixture',script='不催促。慢慢选。',asset_ids=['A0'])
        item,status=api.dispatch('POST',['clip-search-runs'],{},request);self.assertEqual(status,202)
        search.futures[item['search_id']].result(20);job=search.get(item['search_id']);self.assertEqual(job['status'],'failed');self.assertEqual(job['result']['stage'],'units_ready')
        self.model.fail_filter=False;search.retry(job['id']);search.futures[job['id']].result(20)
        final=search.get(job['id']);self.assertEqual(final['status'],'done',final['error']);self.assertEqual(len([p for p in self.model.calls if p['task']=='v2.retrieval.units']),1)
        self.assertEqual(search.start(request)['search_id'],job['id'])
        with self.assertRaises(ValueError):search.start(dict(request,retrieval_mode='usage_only'))
        with self.raw.store.connect(True) as db:
            db.execute('INSERT INTO production_clip_search_runs(id,request_id,input_json,model_json,status,body,error,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)',('old','old-request',dumps(dict(version='old',script='旧文案')), '{}','done',dumps(dict(units=[],legacy=True)),None,'old','old'))
        self.assertTrue(search.get('old')['result']['legacy']);self.assertEqual(search.get(job['id'])['input']['version'],'v2.0.retrieval')
        self.raw.path('assets/A0.mp4').write_bytes(b'changed')
        history=search.get(job['id']);self.assertEqual(history['result']['candidates'][0]['source_state'],'changed');self.assertEqual(history['result']['source_stale_count'],1)


    def test_real_http_submission_result_and_same_origin(self):
        from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
        from urllib.request import Request,urlopen
        from urllib.error import HTTPError
        from app.paths import PROJECT_ROOT
        import threading
        self.raw.add(0);self.raw.build();search=ClipSearch(self.raw,self.model);self.addCleanup(search.close)
        api=ProductionAPI(SimpleNamespace(clip_search=search),PROJECT_ROOT)
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def send_data(self,value,status=200,mime='application/json'):
                data=value if isinstance(value,bytes) else json.dumps(value).encode()
                self.send_response(status);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
            def do_POST(self):api.handle(self,'POST')
            def do_GET(self):api.handle(self,'GET')
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler);threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        base=f'http://127.0.0.1:{server.server_port}';body=json.dumps(dict(request_id='real_http_fixture',script='原文。',asset_ids=['A0'],retrieval_mode='dual')).encode()
        with urlopen(Request(base+'/api/production/clip-search-runs',data=body,headers={'Content-Type':'application/json','Origin':base})) as r:self.assertEqual(r.status,202);rid=json.load(r)['search_id']
        search.futures[rid].result(20)
        with urlopen(base+'/api/production/clip-search-runs/'+rid) as r:job=json.load(r)
        self.assertEqual(job['status'],'done',job['error']);self.assertTrue(job['result']['candidates'])
        with self.assertRaises(HTTPError) as caught:urlopen(Request(base+'/api/production/clip-search-runs',data=body,headers={'Content-Type':'application/json','Origin':'http://other.invalid'}))
        self.assertEqual(caught.exception.code,403)


if __name__=='__main__':unittest.main()
