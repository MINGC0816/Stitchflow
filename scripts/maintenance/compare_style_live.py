"""Reuse the named session as baseline; recall afresh and record new writing."""
import copy
import json
import time
from pathlib import Path
from urllib.request import Request,urlopen

from app.creation.audience_creative import AudienceCreative
from app.creation.creation_rules import RULES
from app.creation.direct_writing import writing_slots
from app.shared.llm_settings import LLMSettings
from app.legacy.creative_service import estimate_speech


def main():
    folder=Path(Path('data/style_comparison_active.txt').read_text(encoding='utf-8'))
    baseline=json.loads((folder/'baseline.json').read_text(encoding='utf-8'))
    brief=baseline['drafts'][0]['plan']['normalized']['request']
    req=Request('http://127.0.0.1:8788/api/creative/config/preview',
        data=json.dumps({'config':brief},ensure_ascii=False).encode(),headers={'Content-Type':'application/json'})
    with urlopen(req,timeout=120) as response:preview=json.load(response)
    normalized=preview['normalized'];context=preview['retrieval']
    fits={t['source_id']:t for t in context['trace'] if t['selected'] or t.get('style_selected')}
    plans=writing_slots(normalized,context,fits,3)
    normalized['writing_context']={'previous_drafts':[],'reference_draft':None}
    service=AudienceCreative.__new__(AudienceCreative)
    service.prompts={stage:Path('prompts/audience_'+stage+'_v1.md').read_text(encoding='utf-8')+
        ('\n'+RULES if stage not in ('repair_scope','batch_quality') else '')
        for stage in ('generate','quality','repair','repair_scope','batch_quality')}
    real=LLMSettings(Path('data/collections.db'));config=real.get()
    report={'brief':brief,'model':{k:config[k] for k in ('model','temperature','max_tokens')},
        'calls':[],'events':[],'retrieval':context,'input_slots':copy.deepcopy(plans)}
    def save():
        (folder/'new_result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    class Probe:
        repair_json=True
        def chat(self,messages,**kwargs):
            stage=next((k for k,p in service.prompts.items() if messages[0]['content'].startswith(p)),'model')
            begin=time.monotonic();call={'stage':stage,'request_chars':sum(len(m['content']) for m in messages)}
            report['calls'].append(call)
            try:
                result=real.chat(messages,**kwargs)
                call.update(response_chars=len(result),duration_seconds=round(time.monotonic()-begin,2))
                print(stage+'完成',flush=True)
                return result
            except Exception as error:
                call.update(error=str(error),duration_seconds=round(time.monotonic()-begin,2));raise
            finally:save()
        def note(self,stage,payload):
            report['events'].append({'stage':stage,'payload':copy.deepcopy(payload)});save()
    service.llm=Probe();started=time.monotonic()
    (folder/'new_prompts.json').write_text(json.dumps(service.prompts,ensure_ascii=False,indent=2),encoding='utf-8')
    try:
        drafts,reviews,history=service.generate_with_feedback(normalized,plans)
        report.update(passed=True,drafts=drafts,reviews=reviews,history=history,elapsed_seconds=round(time.monotonic()-started,1))
    except Exception as error:report.update(passed=False,error=str(error));raise
    finally:
        save();write_report(folder,baseline,report)


def write_report(folder,baseline,result):
    old=[d['versions'][-1]['content'] for d in baseline['drafts']]
    new=[r['content'] for r in result.get('reviews',[])]
    initial=next((e['payload']['drafts'] for e in result['events'] if e['stage']=='generate' and e['payload'].get('drafts')),[])
    lines=['# 门店口播表达微调对比','',
        '原会话：体制内/国企 · 日常通勤 · 得体不老气 · 适度设计感 · 简约有质感 · 门店口播','',
        '旧版使用原会话现有三篇；新版使用相同40秒需求，重新召回素材。原会话及素材库未改写。','',
        f"新版运行：{'完成' if result.get('passed') else '失败'}；调用{len(result['calls'])}次；耗时{result.get('elapsed_seconds','—')}秒。",'',
        '这是一轮样本对比，供人工判断表达变化。参考素材和生成随机性会影响结果，不能据此证明普遍改善。','',
        '## 需求','',json.dumps(result['brief'],ensure_ascii=False,indent=2),'',
        '## 文案对照','']
    for i in range(max(len(old),len(new))):
        before=old[i] if i<len(old) else '';after=new[i] if i<len(new) else ''
        lines.extend([f'### 文案 {i+1:02}', '',f'旧版 · 估算{estimate_speech(before)}秒','',before,'',
            f'新版 · 估算{estimate_speech(after)}秒','',after or '未产出合格稿',''])
        (folder/f'旧版_{i+1:02}.md').write_text(before+'\n',encoding='utf-8')
        if after:(folder/f'新版_{i+1:02}.md').write_text(after+'\n',encoding='utf-8')
    for d in initial:(folder/('新版初稿_'+d['plan_id']+'.md')).write_text(d['content']+'\n',encoding='utf-8')
    lines.extend(['## 检查与修改记录',''])
    for review in result.get('reviews',[]):
        lines.extend([f"### {review['plan_id']}",'',
            json.dumps({k:review.get(k) for k in ('passed','issues','logic_findings','visual_dependency','style_suggestions','edits')},ensure_ascii=False,indent=2),''])
    lines.extend(['## 调用记录','',json.dumps(result['calls'],ensure_ascii=False,indent=2),'',
        '完整需求、召回原文与匹配说明、初稿、逐轮问题及修复记录见 new_result.json；新旧完整提示词分别保存在 new_prompts.json 和 baseline_prompts.json。'])
    (folder/'对比报告.md').write_text('\n'.join(lines),encoding='utf-8')
    print(str(folder/'对比报告.md'),flush=True)


if __name__=='__main__':main()
