"""Structured LLM calls for creative planning, generation and revision."""

from __future__ import annotations

import json
import re
from pathlib import Path


class CreativeValidationError(ValueError):
    pass


def load_prompts(directory: Path):
    names=('plan','generate','quality','revise','parse')
    result={}
    for name in names:
        path=Path(directory)/f'creative_{name}_v1.md'
        text=path.read_text(encoding='utf-8-sig').strip()
        if not text:raise ValueError(f'创作提示词为空：{path.name}')
        result[name]=text
    return result


def parse_json(raw):
    value=(raw or '').strip();match=re.fullmatch(r'```(?:json)?\s*(.*?)\s*```',value,re.I|re.S)
    if match:value=match.group(1).strip()
    try:return json.loads(value)
    except json.JSONDecodeError as error:
        raise CreativeValidationError(f'模型没有返回合法 JSON：{error.msg}（位置 {error.pos}）') from None


def call_json(llm,prompt,payload,token_limit):
    messages=[{'role':'system','content':prompt},
              {'role':'user','content':json.dumps(payload,ensure_ascii=False)}]
    if hasattr(llm,'creative_chat'):
        raw=llm.creative_chat(prompt,messages,token_limit)
    else:
        raw=llm.chat(messages,token_limit=token_limit)
    try:
        return parse_json(raw)
    except CreativeValidationError as error:
        if hasattr(llm,'note'):
            llm.note('model_validation',{'error':str(error),'raw_output':raw})
        if not getattr(getattr(llm,'service',llm),'repair_json',False):raise
        # One bounded format repair, not a restart of retrieval or generation.
        # The same schema/content validators still apply to the repaired result.
        repair_messages=[*messages,{'role':'assistant','content':raw},
            {'role':'user','content':'上次结果JSON语法错误：'+str(error)+'。只修复JSON语法，保留所有字段和正文内容，不重新创作，不添加说明或代码围栏，返回完整合法JSON。'}]
        repaired=(llm.creative_chat(prompt,repair_messages,token_limit) if hasattr(llm,'creative_chat')
                  else llm.chat(repair_messages,token_limit=token_limit))
        return parse_json(repaired)


def follows_strategy(structure, flow):
    index = 0
    for stage in flow:
        prefix = f'【{stage["function"]}】'
        if index < len(structure) and structure[index].startswith(prefix) and structure[index][len(prefix):].strip():
            index += 1
        elif stage.get('required', True):
            return False
    return index == len(structure)


def create_plans(llm,prompt,payload,count,*,main_strategy_id=None):
    requested = {**payload, 'count': count}
    strategies = {x['strategy_id']: x for x in payload.get('strategies', []) if x.get('strategy_id')}
    main = strategies.get(main_strategy_id)
    if main_strategy_id is not None:
        if not main or not main.get('flow'):
            raise CreativeValidationError('主策略缺少可执行的流程骨架。')
        requested['main_strategy_id'] = main_strategy_id
    parsed=call_json(llm,prompt,requested,5000)
    if not isinstance(parsed,dict) or set(parsed)!={'plans'} or not isinstance(parsed['plans'],list):
        raise CreativeValidationError('创作计划输出必须且只能包含 plans。')
    if len(parsed['plans'])!=count:raise CreativeValidationError(f'创作计划数量必须为 {count}。')
    plans=[];ids=set();angles=set()
    for index,value in enumerate(parsed['plans']):
        if not isinstance(value,dict):raise CreativeValidationError(f'plans[{index}] 必须是对象。')
        plan_id=str(value.get('plan_id') or '').strip();strategy_id=value.get('strategy_id')
        strategy_name=str(value.get('strategy_name') or '').strip();angle=str(value.get('creative_angle') or '').strip()
        structure=value.get('structure');hook=str(value.get('hook_direction') or '').strip();diff=str(value.get('differentiation') or '').strip()
        if not plan_id or plan_id in ids:raise CreativeValidationError('plan_id 不能为空或重复。')
        if strategy_id is not None and (not isinstance(strategy_id, str) or strategy_id not in strategies):
            raise CreativeValidationError('计划引用了不存在的策略卡。')
        if main is not None and index == 0 and strategy_id != main_strategy_id:
            raise CreativeValidationError('首个创作方案必须使用已召回的主策略。')
        if not strategy_name or not angle or not hook or not diff:raise CreativeValidationError('创作计划文本字段不能为空。')
        if not isinstance(structure,list) or not structure or any(not isinstance(x,str) or not x.strip() for x in structure):
            raise CreativeValidationError('创作计划 structure 必须是非空字符串数组。')
        structure = [step.strip() for step in structure]
        name = value.get('name')
        if not isinstance(name, str) or not name.strip():
            name = angle
        plan = {'plan_id':plan_id,'strategy_id':strategy_id, 'name': name.strip()[:48],
            'strategy_name':strategy_name,'creative_angle':angle,'structure':structure,
            'hook_direction':hook,'differentiation':diff}
        if payload.get('writing_references'):
            plan['writing_references'] = value.get('writing_references')
        if main is not None and strategy_id == main_strategy_id:
            flow = main['flow']
            if not follows_strategy(structure, flow):
                raise CreativeValidationError('主策略方案必须逐项落实原始流程阶段及其顺序。')
            plan.update(strategy_name=main['strategy_name'], strategy_flow=flow,
                        strategy_core_logic=main['core_logic'])
        ids.add(plan_id);angles.add(angle.lower());plans.append(plan)
    if count>1 and len(angles)!=count:raise CreativeValidationError('多个方案的创作角度不能重复。')
    return plans


def generate_drafts(llm,prompt,brief,plans):
    parsed=call_json(llm,prompt,{'brief':brief,'plans':plans},7000)
    return _draft_list(parsed,plans,quality=False)


def inspect_draft_batch(parsed,plans):
    """Retain usable drafts and collect all structural problems in the batch."""
    values=parsed.get('drafts') if isinstance(parsed,dict) else None
    problems=[];valid={};expected={p['plan_id']:p for p in plans};seen=set()
    if not isinstance(parsed,dict) or set(parsed)!={'drafts'} or not isinstance(values,list):
        return [],[{'plan_id':'整批','stage':'generate','message':'文案输出必须且只能包含drafts数组。'}]
    for index,value in enumerate(values,1):
        pid=value.get('plan_id') if isinstance(value,dict) else None
        if not isinstance(pid,str) or pid not in expected:
            problems.append({'plan_id':'整批','stage':'generate','message':f'第{index}项方案ID无效。'});continue
        if pid in seen:
            valid.pop(pid,None);problems.append({'plan_id':pid,'stage':'generate','message':'方案ID重复。'});continue
        seen.add(pid)
        try:valid[pid]=_draft_list({'drafts':[value]},[expected[pid]])[0]
        except CreativeValidationError as error:problems.append({'plan_id':pid,'stage':'generate','message':str(error)})
    for pid in expected.keys()-seen:problems.append({'plan_id':pid,'stage':'generate','message':'生成文案遗漏了本方案。'})
    return [valid[p['plan_id']] for p in plans if p['plan_id'] in valid],problems


def quality_review(llm,prompt,brief,plans,drafts,*,review_plan_ids=None):
    payload={'brief':brief,'plans':plans,'drafts':drafts}
    expected=plans
    if review_plan_ids is not None:
        payload['review_plan_ids']=review_plan_ids
        expected=[plan for plan in plans if plan['plan_id'] in review_plan_ids]
    parsed=call_json(llm,prompt,payload,7000)
    return _draft_list(parsed,expected,quality=True)


def _draft_list(parsed,plans,quality=False):
    if not isinstance(parsed,dict) or set(parsed)!={'drafts'} or not isinstance(parsed['drafts'],list):
        raise CreativeValidationError('文案输出必须且只能包含 drafts。')
    expected={x['plan_id'] for x in plans};result=[];seen=set()
    for value in parsed['drafts']:
        if not isinstance(value,dict):raise CreativeValidationError('drafts 项必须是对象。')
        plan_id=value.get('plan_id');content=value.get('content')
        if plan_id not in expected or plan_id in seen:raise CreativeValidationError('drafts.plan_id 不存在或重复。')
        if not isinstance(content,str) or len(content.strip())<10:raise CreativeValidationError('生成文案过短或为空。')
        item={'plan_id':plan_id,'content':content.strip()}
        if quality:
            if not isinstance(value.get('passed'),bool) or not isinstance(value.get('issues'),list):
                raise CreativeValidationError('质检字段不正确。')
            item.update(passed=value['passed'],issues=[str(x)[:300] for x in value['issues']])
            if 'reference_checks' in value:
                item['reference_checks'] = value['reference_checks']
            # Audience creation validates these additional semantic audit records
            # itself. Legacy workflows retain their existing quality contract.
            for key in ('requirement_checks','open_requirement_checks','editorial_checks','edits','visual_dependency','logic_findings','style_suggestions'):
                if key in value:item[key]=value[key]
            if 'checks' in value:
                checks=value['checks']
                if not isinstance(checks,dict) or set(checks)!={'facts','delivery'}:
                    raise CreativeValidationError('分项质检须包含事实与口播两项。')
                for check in checks.values():
                    if not isinstance(check,dict) or set(check)!={'passed','issues'} or type(check['passed']) is not bool or not isinstance(check['issues'],list) or any(not isinstance(issue,str) for issue in check['issues']):
                        raise CreativeValidationError('分项质检格式不正确。')
                    if not check['passed'] and not check['issues']:
                        raise CreativeValidationError('未通过的分项质检须说明原因。')
                if value['passed'] != all(check['passed'] for check in checks.values()):
                    raise CreativeValidationError('质检总结果与分项结果不一致。')
                item['checks']=checks
        result.append(item);seen.add(plan_id)
    if seen!=expected:raise CreativeValidationError('生成文案没有覆盖全部创作计划。')
    order={x['plan_id']:i for i,x in enumerate(plans)}
    return sorted(result,key=lambda x:order[x['plan_id']])


def revise_draft(llm,prompt,brief,draft,instruction,*,recent_messages=()):
    parsed=call_json(llm,prompt,{'brief':brief,'target_draft':draft,'instruction':instruction,
                                'recent_messages': list(recent_messages)},4500)
    if not isinstance(parsed,dict) or set(parsed)!={'draft'} or not isinstance(parsed['draft'],dict):
        raise CreativeValidationError('修改输出必须且只能包含 draft。')
    value=parsed['draft'];content=value.get('content')
    if not isinstance(content,str) or len(content.strip())<10:raise CreativeValidationError('修改后的文案过短或为空。')
    strategy_id=value.get('strategy_id')
    if strategy_id not in (None,draft.get('strategy_id')):
        raise CreativeValidationError('定向修改不能擅自改变策略 ID。')
    # A revise intent is deliberately narrow. Changing angle or strategy belongs
    # to replan, so model drift here is ignored even if it returns new labels.
    return {'content':content.strip(),'creative_angle':draft['creative_angle'],
            'strategy_id':draft.get('strategy_id'),'strategy_name':draft['strategy_name']}
