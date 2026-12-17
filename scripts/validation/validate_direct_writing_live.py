"""One SSE connection verifies the user's 70-second brief end to end."""
import json
import sqlite3
import time
from pathlib import Path
from urllib.request import urlopen
from scripts.validation.validate_imported_material import request
from app.creation.speech_budget import duration_budget


def main():
    report={};started=time.monotonic()
    try:
        with sqlite3.connect('data/content_workbench.db') as db:
            row=db.execute('SELECT snapshot_json FROM creative_v2_tasks WHERE task_id=?',
                ('f674688655c6413a876a1e62b29b320d',)).fetchone()
        brief=json.loads(row[0])['brief'];report['brief']=brief
        session=request('/api/creative/sessions',{});sid=session['session_id'];report['session_id']=sid
        request('/api/creative/sessions/'+sid,{'title':'直接生成验收 · 70秒 · 审美品质搭配'},'PUT')
        saved=request(f'/api/creative/sessions/{sid}/config',{'revision':session['config']['revision'],'values':brief},'PUT')
        task=request(f'/api/creative/sessions/{sid}/tasks',{'kind':'generate','config_revision':saved['config']['revision'],
            'request_key':'direct-writing-'+str(time.time_ns())})
        report['task_id']=task['task_id'];event=None;events=[];current=task
        print('单个SSE连接等待70秒创作任务完成',flush=True)
        with urlopen(f'http://127.0.0.1:8788/api/creative/sessions/{sid}/tasks/{task["task_id"]}/stream',timeout=600) as response:
            for raw in response:
                line=raw.decode().strip()
                if line.startswith('event:'):event=line[6:].strip()
                elif line.startswith('data:'):
                    data=json.loads(line[5:].strip())
                    if event=='complete':current=data;break
                    if event=='task':
                        events.append(data)
                        if data.get('payload',{}).get('model_call'):print(data['stage']+'调用完成',flush=True)
        report['task']=current;report['events']=events
        assert current['status']=='done',current
        batch=request(f'/api/creative/sessions/{sid}/batches/{current["result"]["batch_id"]}');report['batch']=batch
        assert batch['drafts']
        budget=duration_budget(brief['duration_seconds'])
        for draft in batch['drafts']:
            version=draft['current_version'];quality=version['quality']
            assert budget['min_seconds']<=version['estimated_seconds']<=budget['max_seconds']
            assert quality['passed'] and not quality['logic_findings']
            assert quality['visual_dependency']['level']=='低'
            assert 3<=len(draft['plan']['reference_sources'])<=5
            assert draft['plan']['planning_history']==[]
        with sqlite3.connect('data/content_workbench.db') as db:
            rows=db.execute('SELECT stage,payload_json FROM creative_v2_task_events WHERE task_id=? ORDER BY id',
                (task['task_id'],)).fetchall()
        calls=[{'stage':stage,**json.loads(raw)} for stage,raw in rows if json.loads(raw).get('model_call')]
        assert not any(c['stage'] in ('plan','plan_logic') for c in calls)
        report.update(passed=True,model_calls=calls,elapsed_seconds=round(time.monotonic()-started,1))
        print('已保存'+str(len(batch['drafts']))+'篇合格稿；模型调用'+str(len(calls))+'次，详见报告',flush=True)
    except Exception as error:
        report.update(passed=False,error=str(error));raise
    finally:Path('data/direct-writing-live-validation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')


if __name__=='__main__':main()
