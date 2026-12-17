"""Copy the reported V1 into a named validation session; edit through real API."""
import json
import uuid
from pathlib import Path
from urllib.request import urlopen
from app.creation.creative_store import CreativeStore, encode, utc_now
from app.creation.revision_control import segments
from scripts.validation.validate_imported_material import request


def main():
    report={};store=CreativeStore(Path('data/content_workbench.db'))
    try:
        with store.connect() as db:
            source=store._draft(db,'e38844aafd564836937f9f49c8cd9d22','79269cbd8eae4fb7bb27dd08b526441a')
            version=store._version(db.execute('SELECT * FROM creative_v2_versions WHERE draft_id=? AND number=1',(source['draft_id'],)).fetchone())
        original=version['content'];brief=source['plan']['normalized']['request']
        session=request('/api/creative/sessions',{});sid=session['session_id'];report['session_id']=sid
        request('/api/creative/sessions/'+sid,{'title':'局部精修与上下文验收 · 只改开头'},'PUT')
        config=request(f'/api/creative/sessions/{sid}/config',{'revision':session['config']['revision'],'values':brief},'PUT')
        task_id=uuid.uuid4().hex;now=utc_now()
        # A labelled copy of an existing generated source; no new model generation.
        with store.connect(write=True) as db:
            db.execute("INSERT INTO creative_v2_tasks(task_id,session_id,request_key,kind,status,body_json,snapshot_json,created_at,finished_at) VALUES (?,?,?,'generate','done','{}',?,?,?)",
                (task_id,sid,'validation-source-copy',encode({'origin':'copy_existing_version_for_validation','source_version_id':version['version_id']}),now,now))
            result=store.save_batch(db,{'session_id':sid,'task_id':task_id},[{
                **{k:source[k] for k in ('name','creative_angle','strategy_id','strategy_name')},
                'content':original,'estimated_seconds':version['estimated_seconds'],'quality':version['quality'],
                'plan':{**source['plan'],'validation_source_version_id':version['version_id']}}],None)
            db.execute('UPDATE creative_v2_tasks SET result_json=? WHERE task_id=?',(encode(result),task_id))
        draft=store.batch(sid,result['batch_id'])['drafts'][0];report['draft_id']=draft['draft_id']
        instruction='优化开头，这个开头太突兀了，后面的正文保持原样。以后精修这篇时，不要再增加无关的工作细节。'
        task=request(f'/api/creative/sessions/{sid}/tasks',{'kind':'revise','config_revision':config['config']['revision'],
            'draft_id':draft['draft_id'],'version_id':draft['current_version']['version_id'],'instruction':instruction,'request_key':'scope-live-'+uuid.uuid4().hex})
        report.update(task_id=task['task_id'],instruction=instruction,original=original)
        print('使用原稿V1测试只改开头和明确持续要求，通过单个SSE连接等待',flush=True)
        event=None;current=task
        with urlopen(f'http://127.0.0.1:8788/api/creative/sessions/{sid}/tasks/{task["task_id"]}/stream',timeout=600) as response:
            for raw in response:
                line=raw.decode().strip()
                if line.startswith('event:'):event=line[6:].strip()
                elif line.startswith('data:') and event=='complete':current=json.loads(line[5:]);break
        report['task']=current;assert current['status']=='done',current
        final=request(f'/api/creative/sessions/{sid}/drafts/{draft["draft_id"]}');report['draft']=final
        content=final['current_version']['content'];end=segments(original)[1]['end']
        assert content!=original
        assert content.endswith(original[end:]),'范围外正文有变化'
        assert final['editing_context']['persistent_requirements']
        assert len(final['editing_context']['recent_rounds'])==1
        assert final['current_version']['quality']['visual_dependency']['level']=='低'
        report.update(passed=True,protected_suffix_exact=True,protected_suffix=original[end:])
        print('真实模型精修通过：开头已改变，后文逐字一致，持续要求和有效修改历史已保存',flush=True)
    except Exception as error:
        report.update(passed=False,error=str(error));raise
    finally:Path('data/scoped-revision-live.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')


if __name__=='__main__':main()
