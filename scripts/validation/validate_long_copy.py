"""Exercise the 70-second brief in a separate, named validation session."""
import json
import sqlite3
import time
from pathlib import Path
from urllib.request import urlopen
from scripts.validation.validate_imported_material import request


def main(title='70秒扩写微调验证 · 审美与搭配',output=Path('data/long-copy-live-validation.json')):
    report={}
    try:
        # Repeat the user's second-batch brief without changing their session.
        with sqlite3.connect('data/content_workbench.db') as db:
            raw=db.execute("SELECT plan_json FROM creative_v2_drafts WHERE batch_id='d928c18359aa42c8aae86fd9bc8c0cca' ORDER BY number LIMIT 1").fetchone()[0]
        brief=json.loads(raw)['normalized']['request'];assert brief['duration_seconds']==70
        report['brief']=brief
        session=request('/api/creative/sessions',{});sid=session['session_id'];report['session_id']=sid
        request('/api/creative/sessions/'+sid,{'title':title},'PUT')
        saved=request(f'/api/creative/sessions/{sid}/config',{'revision':session['config']['revision'],'values':brief},'PUT')
        task=request(f'/api/creative/sessions/{sid}/tasks',{'kind':'generate','config_revision':saved['config']['revision'],'request_key':'long-copy-'+str(time.time_ns())})
        report['task_id']=task['task_id'];print('使用原第二批70秒要求生成3篇，通过单个SSE连接等待',flush=True)
        event=None;current=task
        with urlopen(f'http://127.0.0.1:8788/api/creative/sessions/{sid}/tasks/{task["task_id"]}/stream',timeout=600) as response:
            for raw in response:
                line=raw.decode().strip()
                if line.startswith('event:'):event=line[6:].strip()
                elif line.startswith('data:') and event=='complete':current=json.loads(line[5:].strip());break
        report['task']=current
        assert current['status']=='done',current
        batch=request(f'/api/creative/sessions/{sid}/batches/{current["result"]["batch_id"]}');report['batch']=batch
        assert len(batch['drafts'])==3
        for draft in batch['drafts']:
            version=draft['current_version'];quality=version['quality']
            assert 56<=version['estimated_seconds']<=84
            assert quality['visual_dependency']['level']=='低'
            assert quality['editorial_checks']['focus']['passed']
            assert 3<=len(draft['plan']['reference_sources'])<=5
        report['passed']=True;print('3篇70秒文案已生成、检查并保存，等待人工复核扩写重心',flush=True)
    except Exception as error:
        report.update(passed=False,error=str(error));raise
    finally:output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')


if __name__=='__main__':main()
