"""Live direction-only creation regression. No true-story prerequisites."""
import json,os,sys,threading,uuid,html
from pathlib import Path
from datetime import datetime
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tests.narrative_acceptance import prepare_fixtures,make_session,CST
from app.creation.creative_store import encode
from app.analysis.analysis_store import utc_now
from app.shared.llm_settings import LLMSettings
from urllib.request import getproxies

folder=ROOT/'data/acceptance_runs'/('creative_direction_'+datetime.now(CST).strftime('%Y%m%d_%H%M%S'))
folder.mkdir(parents=True);os.environ['FASHION_DATA_DIR']=str(folder/'data')
for scheme,address in getproxies().items():
    if scheme in ('http','https'):os.environ.setdefault(scheme.upper()+'_PROXY',address)
import app.server as app
prepare_fixtures(app)
base=LLMSettings(ROOT/'data/collections.db');calls=[]
class Model:
    def chat(self,messages,*,token_limit=None,stream=True,**options):
        assert stream
        phase=next((phase for phase,prompt in app.CONTENT.creative.prompts.items() if messages[0]['content'].startswith(prompt)),'model')
        record={'phase':phase,'stream':True,'messages':messages};calls.append(record)
        try:
            for attempt in range(3):
                try:
                    record['response']=base.chat_curl(messages,token_limit=token_limit,stream=True)
                    return record['response']
                except RuntimeError as error:
                    if 'curl: (35)' not in str(error) or 'handshake' not in str(error) or attempt==2:raise
        finally:(folder/'model_calls.json').write_text(json.dumps(calls,ensure_ascii=False,indent=2),encoding='utf-8')
    def note(self,*args):pass
app.CONTENT.creative.llm=Model()
results=[]
def save():
    (folder/'report.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
    page='<html lang="zh"><meta charset="utf-8"><title>只选方向的创作测试</title><style>body{max-width:1000px;margin:40px auto;font:16px/1.8 system-ui}pre{white-space:pre-wrap;padding:20px;background:#f5f7fa}</style><h1>无需真实经历的 AI 创作测试</h1>'
    for row in results:
        page+='<h2>'+html.escape(row['id']+' · '+row['status'])+'</h2><p><a href="/write?session='+row['session_id']+'">查看保存的创作会话</a></p><pre>'+html.escape(json.dumps(row,ensure_ascii=False,indent=2))+'</pre>'
    (folder/'report.html').write_text(page,encoding='utf-8')
class Handler(app.Handler):
    def do_GET(self):
        if self.path=='/acceptance':self.send_data((folder/'report.html').read_bytes(),mime='text/html; charset=utf-8');return
        super().do_GET()
http=app.ThreadingHTTPServer(('127.0.0.1',18800),Handler)
threading.Thread(target=http.serve_forever,daemon=True).start()
print(str(folder),flush=True)
for identifier,material,seconds in [('C01 无资料50秒','无',50),('C02 空资料两分钟以上','',150)]:
    case={'id':identifier,'title':identifier,'brief':{'product_description':material,'duration_seconds':seconds,
        'content_type':'顾客故事','directions':{'goal':['突出审美','突出品质'],'selling_point':['显高级','层次感']},
        'extra_requirements':'直接创作自然的门店顾客故事，人物、情节和细节由你构思，像店主在聊天，不要写作说明。'}}
    sid,tid=make_session(app,case);row={'id':identifier,'input':case['brief'],'session_id':sid,'status':'running'}
    results.append(row);save()
    try:
        outputs=app.CONTENT.creative.generate(case['brief'],count=1)
        with app.CONTENT.store.connect(write=True) as db:
            task=dict(db.execute('SELECT * FROM creative_v2_tasks WHERE task_id=?',(tid,)).fetchone())
            saved=app.CONTENT.store.save_batch(db,task,outputs,None)
            db.execute("UPDATE creative_v2_tasks SET status='done',result_json=?,finished_at=? WHERE task_id=?",(encode(saved),utc_now(),tid))
        assert len(outputs)==1
        assert max(seconds*.8,120 if seconds>=120 else 0)<=outputs[0]['estimated_seconds']<=seconds*1.2
        assert not any(term in outputs[0]['content'] for term in ['素材不足','不能推断','没有提供评价','请补充素材'])
        row.update(status='passed',drafts=outputs)
    except Exception as error:
        row.update(status='failed',error=str(error))
        with app.CONTENT.store.connect(write=True) as db:db.execute("UPDATE creative_v2_tasks SET status='failed',error=?,finished_at=? WHERE task_id=?",(str(error)[:600],utc_now(),tid))
    save();print(identifier+' '+row['status']+' '+row.get('error',''),flush=True)
print('COMPLETE http://127.0.0.1:18800/acceptance',flush=True)
threading.Event().wait()
