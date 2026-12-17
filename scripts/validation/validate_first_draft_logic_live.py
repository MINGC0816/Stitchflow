"""Run a fresh 70-second batch and retain its actual initial drafts for review."""
import json
from pathlib import Path
from scripts.validation.validate_long_copy import main

path=Path('data/first-draft-logic-live.json')
main(title='初稿逻辑前置验证 · 70秒',output=path)
r=json.loads(path.read_text(encoding='utf-8'))
for d in r['batch']['drafts']:
    plan=d['plan'];history=plan['planning_history']
    assert history[-1]['problems']==[] and history[-1]['review']
    assert all(p['passed'] and not p['problems'] for p in history[-1]['review']['plans'])
    assert plan['logic_outline']['main_event']
r['first_drafts']=[{'name':d['name'],'initial_content':d['plan']['initial_content'],
    'generation_attempt':d['current_version']['quality']['generation_attempt'],
    'editorial_edits':d['current_version']['quality']['edits']} for d in r['batch']['drafts']]
path.write_text(json.dumps(r,ensure_ascii=False,indent=2),encoding='utf-8')
print('已核对先通过构思检查再写初稿，原始初稿已保留待人工阅读',flush=True)
