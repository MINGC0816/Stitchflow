"""Run against the installed workbench and its actually configured model.
Creates test sessions. Uses one SSE connection per generation; does not poll.
"""
import argparse
import json
import time
from urllib.request import Request,urlopen
from pathlib import Path
from app.creation.speech_budget import duration_budget
from app.legacy.creative_service import estimate_speech


def main():
    parser=argparse.ArgumentParser(description='开放创作真实模型验证（使用工作台现有模型设置，产生正常调用费用）')
    parser.add_argument('--base',default='http://127.0.0.1:8788')
    parser.add_argument('--report',default='open-creation-live-report.json')
    args=parser.parse_args();base=args.base.rstrip('/');report={'cases':[],'passed':False}
    def request(path,body=None,method=None):
        req=Request(base+path,data=json.dumps(body,ensure_ascii=False).encode() if body is not None else None,headers={'Content-Type':'application/json'},method=method)
        with urlopen(req,timeout=120) as response:return json.load(response)
    try:
        options=request('/api/creative/options');assert options['audience_first']
        catalog=request('/api/manage/cases');assert catalog['total']>=3,'请先完成至少3篇真实素材的有效分析。'
        knowledge=request('/api/manage/creation-knowledge');report['knowledge_at_start']={'active_version':knowledge['active_version'],'source_count':knowledge['source_count']}
        for text,extra,seconds in [('退休后加入社区合唱团的女性，准备参加第一次正式演出，平时衣服也希望用得上','从门店观察讲起，不刻意编造对话，不涉及具体商品细节',45),('在外地帮孩子照顾孙辈，偶尔和老朋友相聚的女性，想穿得舒适自在又有精神','直接分享选衣经验，不要顾客到店故事，不煽情',60)]:
            case={'brief':{'product_description':text,'extra_requirements':extra,'duration_seconds':seconds},'events':[]};report['cases'].append(case)
            session=request('/api/creative/sessions',{});sid=session['session_id'];case['session_id']=sid
            assert session['config']['values']['content_type'] is None
            saved=request(f'/api/creative/sessions/{sid}/config',{'values':case['brief'],'revision':session['config']['revision']},'PUT')
            task=request(f'/api/creative/sessions/{sid}/tasks',{'kind':'generate','config_revision':saved['config']['revision'],'request_key':'open-live-'+str(time.time_ns())});case['task_id']=task['task_id']
            final=None;event=''
            with urlopen(base+f'/api/creative/sessions/{sid}/tasks/{task["task_id"]}/stream',timeout=900) as response:
                for line in response:
                    line=line.decode().strip()
                    if line.startswith('event:'):event=line[6:].strip()
                    if line.startswith('data:'):
                        payload=json.loads(line[5:])
                        if event=='complete':final=payload;break
                        if payload.get('payload',{}).get('model_call'):
                            case['events'].append({'stage':payload['stage'],'status':payload['status']});print(payload['stage'],payload['status'],flush=True)
            case['task']=final;assert final and final['status']=='done',final
            batch=request(f'/api/creative/sessions/{sid}/batches/{final["result"]["batch_id"]}');case['batch']=batch
            assert batch['drafts'],'没有合格稿'
            assert not any(e['stage'] in ('plan','plan_logic','parse','learning','learning_merge') for e in case['events'])
            for d in batch['drafts']:
                version=d['current_version'];quality=version['quality'];plan=d['plan'];budget=duration_budget(seconds)
                assert quality['passed'] and quality['visual_dependency']['level']=='低'
                assert budget['min_seconds']<=estimate_speech(version['content'],rounded=False)<=budget['max_seconds']
                assert {x['key'] for x in quality['open_requirement_checks'] if x['passed']}=={'product_description','extra_requirements'}
                assert 3<=len(plan['reference_sources'])<=5
                assert plan['normalized']['request']['content_type'] is None
                assert plan['normalized']['corpus_learning']['status'] in ('active','no_knowledge','unavailable'),'创作不应触发语料学习'
            case['passed']=True
        report['passed']=True
    except Exception as exc:
        report['error']=str(exc);raise
    finally:Path(args.report).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print('真实模型接口流程验证通过；自然度及业务表达仍须人工阅读报告。',flush=True)

if __name__=='__main__':main()
