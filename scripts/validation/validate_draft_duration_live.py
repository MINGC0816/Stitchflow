"""Isolated real-model duration repair; no sessions or source data are written."""
import copy
import json
from pathlib import Path

from app.creation.audience_creative import AudienceCreative
from app.creation.creation_rules import RULES
from app.legacy.creative_service import estimate_speech
from app.shared.llm_settings import LLMSettings
from app.creation.speech_budget import duration_budget


def main():
    source=json.loads(Path('data/imported-material-live-test.json').read_text(encoding='utf-8'))['batch']['drafts'][0]
    plan=copy.deepcopy(source['plan']);normalized=plan.pop('normalized')
    normalized['request']['duration_seconds']=50;normalized['duration_budget']=duration_budget(50)
    normalized['require_logic_findings']=True
    original=source['current_version']['content'];pid=plan['plan_id']
    service=AudienceCreative.__new__(AudienceCreative)
    service.prompts={stage:Path('prompts/audience_'+stage+'_v1.md').read_text(encoding='utf-8')+'\n'+RULES
        for stage in ('generate','quality','repair','repair_scope','batch_quality')}
    real=LLMSettings(Path('data/collections.db'));report={'target_seconds':50,'before_seconds':estimate_speech(original),'model_calls':[]}
    class Probe:
        def note(self,stage,payload):
            if stage in ('generation_retry','repair','draft_locked'):print(payload.get('message',stage),flush=True)
        def chat(self,messages,**kwargs):
            prompt=messages[0]['content'];p=json.loads(messages[1]['content'])
            if prompt.startswith('根据brief'):return json.dumps({'drafts':[{'plan_id':pid,'content':original}]},ensure_ascii=False)
            if prompt.startswith('作为口播编辑') and not p.get('readonly'):
                review=copy.deepcopy(source['current_version']['quality'])
                review.update(plan_id=pid,content=original,passed=True,issues=[],edits=[],logic_findings=[])
                return json.dumps({'drafts':[review]},ensure_ascii=False)
            report['model_calls'].append({'stage':'repair' if prompt.startswith('针对问题修复') else 'quality',
                'mode':p.get('repair_mode'),'has_problems':bool(p.get('problems') or p.get('brief',{}).get('generation_feedback'))})
            print('通过一次流式模型请求等待'+report['model_calls'][-1]['stage'],flush=True)
            return real.chat(messages,**kwargs)
    service.llm=Probe()
    try:
        drafts,reviews,history=service.generate_with_feedback(normalized,[plan])
        seconds=estimate_speech(reviews[0]['content'])
        assert 45<=seconds<=55,(seconds,reviews)
        assert report['model_calls'][0]['mode']=='duration'
        assert reviews[0]['visual_dependency']['level']=='低'
        report.update(passed=True,after_seconds=seconds,content=reviews[0]['content'],history=history)
        print('真实模型定向时长修复通过，最终约'+str(seconds)+'秒',flush=True)
    except Exception as error:
        report.update(passed=False,error=str(error));raise
    finally:
        Path('data/draft-duration-live-validation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')


if __name__=='__main__':main()
