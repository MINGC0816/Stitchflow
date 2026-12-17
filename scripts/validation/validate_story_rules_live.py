"""Real-model regression on the reported plan, with a contradictory control."""
import json
import sqlite3
from pathlib import Path

from app.creation.creation_rules import STORY_RULE
from app.creation.creative_engine import call_json
from app.shared.llm_settings import LLMSettings
from app.creation.story_planning import planning_problems


def main():
    report={}
    try:
        with sqlite3.connect('data/content_workbench.db') as db:
            task=db.execute('SELECT snapshot_json FROM creative_v2_tasks WHERE task_id=?',
                ('f674688655c6413a876a1e62b29b320d',)).fetchone()
            event=db.execute("SELECT payload_json FROM creative_v2_task_events WHERE task_id=? AND stage='plan_logic_exhausted' ORDER BY id DESC LIMIT 1",
                ('f674688655c6413a876a1e62b29b320d',)).fetchone()
        old=json.loads(event[0])['history'][-1]['plans']
        original=next(p for p in old if p['plan_id']=='P2')
        negative={'plan_id':'contradiction','story_core':'同一位顾客同一次到店的经历前后矛盾',
            'main_focus':None,'logic_outline':{'main_event':'顾客第一次到店，又说此前已在本店购物三次',
                'event_chain':['顾客明确说今天是第一次接触本店，此前从未到店或购买。',
                    '同一位顾客接着说上个月已经在本店买过三次，今天是第四次到店复购。'],
                'required_context':[]}}
        plans=[original,negative]
        prompt=Path('prompts/audience_plan_logic_v1.md').read_text(encoding='utf-8')+'\n'+STORY_RULE
        payload={'request':json.loads(task[0])['brief'],'plans':plans,'locked_plans':[]}
        print('使用新提示词，单次流式检查原失败构思与明确矛盾对照，不写入会话或素材',flush=True)
        result=call_json(LLMSettings(Path('data/collections.db')),prompt,payload,2500)
        problems=planning_problems(result,plans)
        report.update(review=result,problems=problems)
        assert not any(p['plan_id']=='P2' for p in problems),result
        assert any(p['plan_id']=='contradiction' for p in problems),result
        report['passed']=True
        print('原失败构思通过；明确矛盾被识别，验证通过',flush=True)
    except Exception as error:
        report.update(passed=False,error=str(error));raise
    finally:Path('data/story-rules-live-validation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')


if __name__=='__main__':main()
