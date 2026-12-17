"""Local end-to-end regression: real HTTP/SSE, SQLite and original corpus.
The local model endpoint returns deterministic protocol fixtures, not AI prose.
Run: FASHION_TEST_CORPUS=/path/to/markdown.zip python -m unittest -v test_open_creation
"""
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.request import Request,urlopen
from pathlib import Path
from zipfile import ZipFile
from collections import Counter
from app.creation.speech_budget import duration_budget
from app.creation.corpus_learning import validate_notes, originals
from app.creation.creative_quality import quality_problems

DRAFTS={
 'P1':'选衣服这件事，很多时候不是为了显年轻。像退休以后开始参加合唱团的姐姐，平时跟大家排练，正式演出又是另外一个场合。她想要的是站在队伍里不显得太随意，自己穿着也自在。我们选衣服的时候，先想想以后还能在哪些时候穿，不一定为了一次活动买一套平时用不上的衣服。合适自己的，才更容易经常穿。',
 'P2':'有的姐姐退休以后，生活跟上班的时候不太一样了。比如参加合唱团，平时排练穿得舒服一点就行，到了演出的时候又希望自己看起来有精神。选衣服不用急着把以前的风格都换掉，先看看家里哪些衣服还能搭，再添几件自己喜欢的。这样平时和朋友出去吃饭也能穿，不会演出结束以后就一直放在衣柜里。',
 'P3':'穿衣服有自己的选择。我们平时看衣服，不只是看好不好看，还要想想这件衣服穿出去会不会自在。退休以后，参加合唱团的姐姐有了新的活动，有时候希望穿得正式一点，又不想像以前上班一样拘谨。可以先考虑日常排练和演出的时候分别需要什么，再做选择。这样买回去的衣服，也能陪着自己过日常生活。'}
SHORT='衣服还是得选自己喜欢的，不必刻意打扮。'

class ModelFixture(BaseHTTPRequestHandler):
    calls=[];fail_partial=True;learning_gate=None;learning_started=threading.Event()
    def log_message(self,*args):pass
    def do_POST(self):
        raw=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        data=json.loads(raw['messages'][1]['content']);prompt=raw['messages'][0]['content']
        if 'originals' in data and 'request' in data:
            stage='retrieval';rows=data['originals'];r=next((x for x in rows if '搭配' in x['content']),rows[0]);items=[x for x in rows if x!=r][:5]
            def ref(x,reason,score):return {'source_id':x['source_id'],'quote':x['content'][:24],'reason':reason,'score':score}
            out={'content':[] if '无相关案例测试' in data['request']['product_description'] else [ref(r,'测试：实际原文中的选衣经历',90)],'expression':[ref(x,'测试：仅供表达',60) for x in items]}
        elif 'originals' in data:
            stage='learning';self.learning_started.set()
            if self.learning_gate is not None:self.learning_gate.wait(timeout=45)
            row=data['originals'][0];out={'insights':[{'insight':'测试学习记录，不是模型总结。','evidence':[{'source_id':row['source_id'],'quote':row['content'][:24]}]}]}
        elif 'insights' in data:
            stage='learning_merge';out={'insights':data['insights'][:4]}
        elif 'review_plan_ids' in data:
            stage='quality';by={d['plan_id']:d['content'] for d in data['drafts']};contract=data['brief']['writing_contract']
            out={'drafts':[{'plan_id':pid,'content':by[pid],'passed':True,'issues':[],'logic_findings':[],
              'checks':{k:{'passed':True,'issues':[]} for k in ('facts','delivery')},'requirement_checks':[{'id':c['id'],'passed':True,'evidence':by[pid][:5]} for c in contract['conditions']],
              'open_requirement_checks':[{'key':k,'passed':True,'reason':'测试协议：已核对完整自由输入'} for k in contract.get('open_requirements',{})],
              'editorial_checks':{k:{'passed':True,'reason':'测试协议'} for k in ('narration','focus','reference','batch')},
              'visual_dependency':{'level':'低','reason':'测试协议','evidence':[]},'edits':[]} for pid in data['review_plan_ids']]}
        elif 'preferred_repair_ids' in data:
            stage='batch_quality';out={'passed':True,'conflicts':[]}
        elif 'repair_mode' in data:
            stage='repair';pid=data['plan']['plan_id'];ranges=data['editable_ranges'];patches=[]
            for i,r in enumerate(ranges):patches.append({'range_id':r['id'],'before':r['before'],'after':(DRAFTS[pid] if pid=='P2' else SHORT) if i==0 else ''})
            out={'patches':patches,'change_summary':'测试修复'}
        elif 'current_text' in data:
            stage='edit_scope';out={'intent':'local_edit','intent_evidence':data['instruction'],'scope':'opening','sentence_ids':['S1'],'reason':'只改第一句','memory_updates':[],'brief_updates':{}}
        elif 'target_draft' in data:
            stage='revise';r=data['editable_ranges'][0];out={'patches':[{'range_id':r['id'],'before':r['before'],'after':'买衣服不一定是为了显年轻。'}],'change_summary':'修改第一句'}
        else:
            stage='generate';assert data['brief']['request']['content_type'] is None
            assert 'corpus_learning' in data['brief'];out={'drafts':[{'plan_id':p['plan_id'],'content':SHORT if self.fail_partial and p['plan_id']!='P1' else DRAFTS[p['plan_id']],'reference_source_ids':p['reference_source_ids']} for p in data['plans']]}
        self.calls.append((stage,data))
        result=json.dumps(out,ensure_ascii=False);payload=json.dumps({'choices':[{'delta':{'content':result},'finish_reason':'stop'}]},ensure_ascii=False)
        self.send_response(200);self.send_header('Content-Type','text/event-stream');self.end_headers();self.wfile.write(('data: '+payload+'\n\ndata: [DONE]\n\n').encode())

class OpenCreationTests(unittest.TestCase):
    def test_duration_boundaries(self):
        for target,lo,hi in [(30,27,33),(31,26,36),(60,55,65),(61,53,69),(120,112,128),(180,165.6,194.4)]:
            b=duration_budget(target);self.assertEqual((b['min_seconds'],b['max_seconds']),(lo,hi))
    def test_invalid_learning_evidence(self):
        with self.assertRaises(ValueError):validate_notes({'insights':[{'insight':'错误','evidence':[{'source_id':'1','quote':'不在原文中'}]}]},[{'source_id':'1','content':'实际正文'}])
    def test_missing_open_audit(self):
        result=quality_problems({}, {'request':{'duration_seconds':30},'writing_contract':{'conditions':[],'open_requirements':{'extra_requirements':'不要对话'}}}, '正文')
        self.assertTrue(any('遗漏开放式需求核对' in p for p in result))
    def test_http_full_workflow(self):
        from app.analysis.audience_schema import SCHEMA_VERSION, source_quality
        from app.analysis.analysis_store import stable_hash, utc_now
        from app.analysis.audience_fields import fields_from_groups
        from app.legacy.creative_service import estimate_speech
        with tempfile.TemporaryDirectory() as temp:
            os.environ['FASHION_DATA_DIR']=temp
            import app.server as server
            store=server.TEMPLATES.context(server.TEMPLATES.single_template_id).analysis_store
            p=store.active_prompt();fields=fields_from_groups(p['fields']);now=utc_now();rows=[]
            corpus=os.environ.get('FASHION_TEST_CORPUS')
            if corpus:
                with ZipFile(corpus) as z:
                    for name in z.namelist():
                        if name.endswith('.md'):
                            title,_,body=z.read(name).decode('utf-8-sig').partition('\n');rows.append((title,body.strip()))
                self.assertEqual(len(rows),198)
            else:rows=[(str(i),s) for i,s in enumerate(DRAFTS.values())]+[('补充','很多衣服买了以后还要考虑怎么搭配，能常穿才好。'),('补充2','以前网上买衣服反复退换，后来想自己试一试。'),('补充3','顾客说自己喜欢穿得自在，不用急着下决定。')]
            # Test-only analysis fixture: no real customer labels fabricated in production.
            with store.connect() as db:
                for i,(title,body) in enumerate(rows):
                    did='fixture'+str(i);h=stable_hash(body);managed={}
                    for f in fields.values():managed.setdefault(f['group_key'],{})[f['name']]=('无效素材' if source_quality(body) else '门店理念/经营') if f['key']=='content_type' else [] if f['type']=='multi' else None
                    result={'audience_schema_version':SCHEMA_VERSION,'managed_fields':managed,'audience_profiles':[],'recommended_audience':[],'content_sequence':[],'classification_gaps':[]}
                    db.execute('INSERT INTO analysis_documents(document_id,source_type,source_ref,title,content,content_hash,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)',(did,'test_json',did,title,body,h,now,now))
                    db.execute('INSERT INTO document_analyses(analysis_id,task_id,document_id,content_hash,prompt_hash,prompt_version,config_hash,model,parameters_json,raw_response,result_json,validation_json,latency_ms,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(did,did,did,h,p['prompt_hash'],p['version'],'fixture','fixture','{}','{}',json.dumps(result,ensure_ascii=False),'{}',0,now))
            catalog=server.CONTENT.catalog;actual=catalog.knowledge();print('真实语料测试输入：',len(rows),'篇；当前测试索引有效：',len(actual),'篇')
            self.assertGreaterEqual(len(actual),5)
            model=ThreadingHTTPServer(('127.0.0.1',0),ModelFixture);app=ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
            for instance in (model,app):threading.Thread(target=instance.serve_forever,daemon=True).start()
            base=f'http://127.0.0.1:{app.server_port}';server.LLM.save({'base_url':f'http://127.0.0.1:{model.server_port}/v1','api_key':'local-fixture-not-secret','model':'local-fixture','max_tokens':16000})
            ModelFixture.calls.clear();ModelFixture.fail_partial=True
            def request(path,body=None,method=None):
                r=Request(base+path,data=json.dumps(body,ensure_ascii=False).encode() if body is not None else None,headers={'Content-Type':'application/json'},method=method)
                with urlopen(r,timeout=20) as resp:return json.load(resp)
            def task(sid,rev,kind='generate',**kwargs):
                body={'kind':kind,'config_revision':rev,'request_key':'test-key-'+str(len(ModelFixture.calls))+'-'+kind,**kwargs}
                t=request(f'/api/creative/sessions/{sid}/tasks',body)
                with urlopen(base+f'/api/creative/sessions/{sid}/tasks/{t["task_id"]}/stream',timeout=30) as response:
                    event='';final=None
                    for line in response:
                        l=line.decode().strip()
                        if l.startswith('event:'):event=l[6:].strip()
                        if event=='complete' and l.startswith('data:'):final=json.loads(l[5:]);break
                self.assertIsNotNone(final);self.assertEqual(final['status'],'done',final);return final
            try:
                session=request('/api/creative/sessions',{});sid=session['session_id'];self.assertIsNone(session['config']['values']['content_type'])
                brief={'product_description':'退休后参加合唱团的女性，想穿得有精神，不刻意扮年轻','extra_requirements':'直接分享观察，不编造对话','duration_seconds':30}
                saved=request(f'/api/creative/sessions/{sid}/config',{'revision':session['config']['revision'],'values':brief},'PUT');rev=saved['config']['revision']
                preview=request('/api/creative/config/preview',{'config':brief});self.assertEqual(preview['normalized']['writing_contract']['open_requirements']['product_description'],brief['product_description']);self.assertTrue(preview['retrieval']['cases'])
                self.assertFalse(preview['normalized']['writing_contract']['conditions']);self.assertIsNone(preview['normalized']['request']['content_type'])
                test_none=request('/api/creative/config/preview',{'config':{**brief,'product_description':'无相关案例测试','reference_source_id':actual[0]['source_id']}})['retrieval']
                self.assertFalse(test_none['cases']);self.assertEqual(test_none['style_cases'][0]['source_id'],actual[0]['source_id']);self.assertTrue(all(t['reference_scope']=='expression_only' for t in test_none['trace']))
                # Start a real background request and deliberately hold its HTTP response.
                service=server.CONTENT.knowledge_learning
                # Serve the actual page/assets; the new tool is inside analyses, not navigation.
                for path,marker in [('/analyses','id="creation-knowledge"'),('/creation-knowledge.js','new EventSource'),('/creation-knowledge.css','.ck-drawer')]:
                    with urlopen(base+path,timeout=5) as resp:self.assertIn(marker,resp.read().decode())
                with urlopen(base+'/ui-common.js',timeout=5) as resp:self.assertNotIn("['/creation-knowledge'",resp.read().decode())
                # LAN HTTP compatibility and cache-busting paths must coexist with knowledge UI.
                for path, markers in [
                    ('/analyses', ['id="creation-knowledge"', '/creation-knowledge.js', '/creation-knowledge.css', '/ui-common.js?v=20261124-lan-uuid1', '/analysis-field-manager.js?v=20261124-lan-uuid1']),
                    ('/write', ['/ui-common.js?v=20261124-lan-uuid1', '/compose.js?v=20261124-lan-uuid1']),
                    ('/ui-common.js?v=20261124-lan-uuid1', ['getRandomValues', 'uuid(){']),
                    ('/compose.js?v=20261124-lan-uuid1', ['const idKey = () => UI.uuid();', 'draft.plan?.normalized?.corpus_learning']),
                    ('/analysis-field-manager.js?v=20261124-lan-uuid1', ['UI.uuid().replaceAll'])]:
                    with urlopen(base+path,timeout=5) as resp:
                        page=resp.read().decode()
                        for marker in markers:self.assertIn(marker,page)
                request('/api/manage/creation-knowledge/settings',{'auto_update':False},'PUT')
                with urlopen(base+'/api/manage/creation-knowledge/stream',timeout=5) as stream:
                    self.assertEqual(stream.readline().decode().strip(),'event: changed')
                    initial=int(stream.readline().decode().split(':',1)[1]);stream.readline()
                    request('/api/manage/creation-knowledge/settings',{'auto_update':False},'PUT')
                    self.assertEqual(stream.readline().decode().strip(),'event: changed')
                    self.assertGreater(int(stream.readline().decode().split(':',1)[1]),initial)
                ModelFixture.learning_started.clear();ModelFixture.learning_gate=threading.Event()
                learning=request('/api/manage/creation-knowledge/tasks',{'mode':'full'})['task']
                service.start()
                self.assertTrue(ModelFixture.learning_started.wait(10),'学习请求未启动')
                self.assertEqual(request('/api/manage/creation-knowledge')['current'],None)
                t=task(sid,rev);self.assertFalse(ModelFixture.learning_gate.is_set())
                batch=request(f'/api/creative/sessions/{sid}/batches/{t["result"]["batch_id"]}')
                self.assertEqual(len(batch['drafts']),2,t);self.assertEqual(batch['drafts'][0]['current_version']['content'],DRAFTS['P1'])
                self.assertEqual(batch['drafts'][1]['current_version']['content'],DRAFTS['P2']);self.assertEqual(t['result']['failed_plan_ids'],['P3'])
                for draft in batch['drafts']:
                    self.assertTrue(draft['current_version']['quality']['passed']);self.assertTrue(min(3,len(rows)//3)<=len(draft['plan']['reference_sources'])<=5)
                generation=next(data for stage,data in ModelFixture.calls if stage=='generate')
                references=[sid for plan in generation['plans'] for sid in plan['reference_source_ids']]
                self.assertEqual(len(references),len(set(references)))
                repairs=[data for stage,data in ModelFixture.calls if stage=='repair'];self.assertEqual(Counter(d['plan']['plan_id'] for d in repairs),{'P2':1,'P3':2});self.assertTrue(all(any(l['plan_id']=='P1' and l['content']==DRAFTS['P1'] for l in d['locked_drafts']) for d in repairs))
                first=batch['drafts'][0];v=first['current_version'];new=task(sid,rev,'revise',draft_id=first['draft_id'],version_id=v['version_id'],instruction='只修改第一句，其他不变')
                after=request(f'/api/creative/sessions/{sid}/drafts/{first["draft_id"]}')['current_version']['content'];self.assertEqual(after,'买衣服不一定是为了显年轻。'+v['content'].split('。',1)[1])
                self.assertTrue(all(not data['brief']['corpus_learning']['insights'] for stage,data in ModelFixture.calls if stage=='generate'))
                ModelFixture.learning_gate.set()
                deadline=__import__('time').monotonic()+30
                with service.changed:
                    while True:
                        state=request('/api/manage/creation-knowledge')
                        latest=next(t for t in state['tasks'] if t['task_id']==learning['task_id'])
                        if latest['status'] in ('done','failed'):break
                        remaining=deadline-__import__('time').monotonic();self.assertGreater(remaining,0);service.changed.wait(min(remaining,1))
                self.assertEqual(latest['status'],'done',latest)
                self.assertTrue(state['current']['usable_summary']);self.assertTrue(state['current']['insights'])
                version=request('/api/manage/creation-knowledge/versions/'+state['active_version'])
                evidence=version['insights'][0]['evidence'][0]
                source=request('/api/manage/creation-knowledge/sources/'+evidence['source_id']+'?version='+state['active_version'])
                self.assertIn(evidence['quote'],source['content'])
                learned_count=sum(stage=='learning' for stage,_ in ModelFixture.calls);ModelFixture.fail_partial=False
                t2=task(sid,rev);self.assertEqual(t2['result']['draft_count'],3);self.assertEqual(sum(stage=='learning' for stage,_ in ModelFixture.calls),learned_count)
                self.assertEqual([data['brief']['corpus_learning']['version'] for stage,data in ModelFixture.calls if stage=='generate' and data['brief']['corpus_learning'].get('version')][-1],state['active_version'])
                with server.CONTENT.store.connect() as db:self.assertGreater(db.execute('SELECT COUNT(*) FROM creation_knowledge_versions').fetchone()[0],0)
                print('HTTP/SSE model fixture calls:',dict(Counter(s for s,_ in ModelFixture.calls)))
            finally:
                if ModelFixture.learning_gate:ModelFixture.learning_gate.set()
                server.CONTENT.knowledge_learning.close();app.shutdown();model.shutdown();app.server_close();model.server_close();server.CONTENT.runs.executor.shutdown(wait=True)

if __name__=='__main__':unittest.main()
