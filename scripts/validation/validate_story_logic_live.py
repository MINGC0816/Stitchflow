"""Re-run the reported whole-story criticism on the actual plan 03, preserving versions."""
import json
import uuid
from pathlib import Path
from urllib.request import urlopen
from scripts.validation.validate_imported_material import request

SID='e38844aafd564836937f9f49c8cd9d22'
DID='452ec4b4cff74a649c52f027c4db6179'


def main():
    report={'session_id':SID,'draft_id':DID}
    try:
        session=request('/api/creative/sessions/'+SID)
        before=request(f'/api/creative/sessions/{SID}/drafts/{DID}')
        report['before']=before['current_version']
        instruction='这个内容怎么感觉像在说梦话，一点逻辑也没有'
        task=request(f'/api/creative/sessions/{SID}/tasks',{'kind':'revise','config_revision':session['config']['revision'],
            'draft_id':DID,'version_id':before['current_version']['version_id'],'instruction':instruction,'request_key':'logic-live-'+uuid.uuid4().hex})
        report['transport_attempts']=[]
        for transport_attempt in range(2):
            report['task_id']=task['task_id'];event=None;current=task
            print('对原会话方案03执行相同的整体逻辑反馈，保留旧版本，单个SSE连接等待',flush=True)
            with urlopen(f'http://127.0.0.1:8788/api/creative/sessions/{SID}/tasks/{task["task_id"]}/stream',timeout=600) as response:
                for raw in response:
                    line=raw.decode().strip()
                    if line.startswith('event:'):event=line[6:].strip()
                    elif line.startswith('data:') and event=='complete':current=json.loads(line[5:]);break
            report['transport_attempts'].append(current)
            if current['status']=='done':break
            if transport_attempt==0 and any(word in (current.get('error') or '').lower() for word in ('timeout','connection','ssl','tls','连接')):
                print('模型网关连接失败，原稿未改；重试一次未产生版本的任务',flush=True)
                task=request(f'/api/creative/sessions/{SID}/tasks/{task["task_id"]}/retry',{'request_key':'logic-transport-retry-'+uuid.uuid4().hex})
            else:break
        report['task']=current;assert current['status']=='done',current
        draft=request(f'/api/creative/sessions/{SID}/drafts/{DID}');report['draft']=draft
        quality=draft['current_version']['quality']
        assert quality['revision_context']['scope']=='全文'
        assert quality['logic_findings']==[]
        assert quality['visual_dependency']['level']=='低'
        assert draft['current_version']['content']!=before['current_version']['content']
        history=request(f'/api/creative/sessions/{SID}/drafts/{DID}/versions');assert history['total']>=3
        report.update(passed=True,old_versions_preserved=True)
        print('整体逻辑反馈已按全文处理并保存新版，等待人工阅读确认',flush=True)
    except Exception as error:
        report.update(passed=False,error=str(error));raise
    finally:Path('data/story-logic-live.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')


if __name__=='__main__':main()
