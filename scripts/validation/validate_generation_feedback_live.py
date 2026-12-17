"""Isolated fault injection: prove concrete feedback reaches the real model.

The first product-bound draft and rejection are controlled test fixtures. Only
subsequent corrective generation/review calls use the configured model. No
creative sessions, knowledge cards, or transcripts are written by this probe.
"""
import copy
import json
from pathlib import Path
from app.creation.audience_creative import AudienceCreative
from app.shared.llm_settings import LLMSettings


def main():
    prior=json.loads(Path('data/imported-material-live-test.json').read_text(encoding='utf-8'))
    plan=copy.deepcopy(prior['batch']['drafts'][0]['plan']);normalized=plan.pop('normalized')
    for key in ('retrieval','initial_content','prompt_hashes','generation_attempts'):plan.pop(key,None)
    service=AudienceCreative.__new__(AudienceCreative)
    service.prompts={stage:Path('prompts/audience_'+stage+'_v1.md').read_text(encoding='utf-8') for stage in ('generate','quality')}
    real=LLMSettings(Path('data/collections.db'));report={'real_requests':0,'feedback_requests':[]}
    bad='今天一位自由职业者来选衣服。看这件杏黄色的小V领衫，上面有纹路，长袖偏长，穿上显白。'
    class Probe:
        def __init__(self):self.attempt=0
        def note(self,stage,payload):
            if stage=='generation_retry':print(payload['message'],flush=True)
        def chat(self,messages,**kwargs):
            p=json.loads(messages[1]['content']);generation=messages[0]['content'].startswith('根据brief')
            if generation:self.attempt+=1
            if self.attempt==1:
                if generation:return json.dumps({'drafts':[{'plan_id':plan['plan_id'],'content':bad}]},ensure_ascii=False)
                return json.dumps({'drafts':[{'plan_id':plan['plan_id'],'content':bad,'passed':False,
                    'issues':['绑定杏黄色小V领和纹路长袖，无法匹配通用视频','缺少自由职业者的生活细节'],
                    'checks':{'facts':{'passed':True,'issues':[]},'delivery':{'passed':False,'issues':['具体服饰依赖']}},
                    'requirement_checks':[{'id':c['id'],'passed':False,'evidence':bad} for c in normalized['writing_contract']['conditions']],
                    'editorial_checks':{k:{'passed':False,'reason':'需要按原始要求补足生活情节与搭配反馈'} for k in ('narration','focus','reference','batch')},
                    'visual_dependency':{'level':'高','reason':'绑定具体服饰','evidence':['杏黄色的小V领衫']},'edits':[]}]},ensure_ascii=False)
            feedback=p['brief'].get('generation_feedback');assert feedback and feedback['problems'] and feedback['previous_drafts']
            if generation:
                report['feedback_requests'].append({'attempt':self.attempt,'problems':feedback['problems'],'previous_drafts':feedback['previous_drafts']})
                print('已将具体问题和上一稿交给真实模型修正',flush=True)
            report['real_requests']+=1
            return real.chat(messages,**kwargs)
    service.llm=Probe()
    try:
        drafts,reviews,history=service.generate_with_feedback(normalized,[plan])
        assert len(history) in (2,3) and not history[-1]['problems']
        assert reviews[0]['visual_dependency']['level']=='低'
        content=reviews[0]['content']
        assert not any(s in content for s in ('杏黄色','小V领','纹路','长袖'))
        report.update(passed=True,drafts=drafts,reviews=reviews,history=history)
        print('真实模型收到问题后完成修正，最终复查通过',flush=True)
    except Exception as error:
        report.update(passed=False,error=str(error));raise
    finally:Path('data/generation-feedback-live.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')


if __name__=='__main__':main()
