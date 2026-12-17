"""DEPRECATED pre-draft gate, retained for historical records; not in live writing."""
import copy

from app.creation.creative_engine import call_json


def model_json(service,stage,payload,limit,history):
    """One transport retry of the identical request; never restart planning."""
    for network_attempt in range(2):
        try:return call_json(service.llm,service.prompts[stage],payload,limit)
        except RuntimeError as error:
            record={'stage':stage,'network_attempt':network_attempt+1,'message':str(error)}
            history.append(record)
            if network_attempt:raise
            if hasattr(service.llm,'note'):
                service.llm.note('plan_transport_retry',{**record,'error':str(error),
                    'message':'构思模型连接中断，保留当前构思重试本次请求，不计入内容修正次数'})


def prepare_story_plans(service,normalized,context,fits,prior,count,reference):
    ids=['P'+str(i) for i in range(1,count+1)]
    accepted={};candidates={};history=[];last_problems=[];stop_reason=None
    def compact(plan):return {k:plan.get(k) for k in ('plan_id','story_core','main_focus','logic_outline')}
    def note(stage,payload):
        if hasattr(service.llm,'note'):service.llm.note(stage,payload)
    for attempt in range(1,4):
        pending=[pid for pid in ids if pid not in accepted]
        problems=[];network=[];raw=None;review=None
        # A valid candidate is kept while its audit is retried; only a genuine
        # content rejection removes it and sends that plan back to the writer.
        to_write=[pid for pid in pending if pid not in candidates]
        if to_write:
            payload={'brief':normalized,'count':len(to_write),'plan_ids':to_write,
                'cases':[{**row,'reference_fit':fits[row['source_id']]} for row in context['cases']],
                'style_references':[{**row,'reference_fit':fits[row['source_id']]} for row in context.get('style_cases',[])],
                'previous_plans':prior,'reference_draft':reference,'planning_feedback':copy.deepcopy(history),
                'locked_plans':[compact(accepted[pid]) for pid in ids if pid in accepted]}
            try:
                raw=model_json(service,'plan',payload,6500,network)
                values=raw.get('plans') if isinstance(raw,dict) else None
                if not isinstance(raw,dict) or set(raw)!={'plans'} or not isinstance(values,list):
                    raise ValueError('构思输出须为仅含plans数组的对象。')
                seen=set()
                for value in values:
                    pid=value.get('plan_id') if isinstance(value,dict) else None
                    if not isinstance(pid,str) or pid not in to_write:
                        problems.append({'plan_id':'整批','message':'构思返回了未请求的方案ID，只能返回：'+','.join(to_write)});continue
                    if pid in seen:
                        candidates.pop(pid,None)
                        problems.append({'plan_id':pid,'message':'构思方案ID重复。'});continue
                    seen.add(pid)
                    try:
                        plan=service.build_plans({'plans':[value]},normalized,context,fits,1)[0]
                        errors=outline_problems([plan])
                        if errors:problems.extend(errors)
                        else:
                            plan['generation_position']=ids.index(pid)+1
                            candidates[pid]=plan
                    except ValueError as error:problems.append({'plan_id':pid,'message':str(error)})
                for pid in to_write:
                    if pid not in seen:problems.append({'plan_id':pid,'message':'构思缺少本次要求的方案：'+pid})
            except RuntimeError as error:
                stop_reason='构思生成连接失败：'+str(error)
                problems.extend({'plan_id':pid,'message':stop_reason} for pid in to_write)
            except ValueError as error:
                problems.extend({'plan_id':pid,'message':str(error)} for pid in to_write)
        checking=[candidates[pid] for pid in pending if pid in candidates]
        if checking and not stop_reason:
            try:
                review=model_json(service,'plan_logic',{'request':normalized['request'],
                    'writing_contract':normalized['writing_contract'],
                    'plans':[compact(p) for p in checking],
                    'locked_plans':[compact(accepted[pid]) for pid in ids if pid in accepted]},4500,network)
                findings=planning_problems(review,checking)
                problems.extend(findings)
                global_error=any(p['plan_id']=='整批' for p in findings)
                for plan in checking:
                    pid=plan['plan_id']
                    if not global_error and not any(p['plan_id']==pid for p in findings):
                        accepted[pid]=copy.deepcopy(plan)
                    elif not global_error:candidates.pop(pid,None)
                if global_error:
                    # The response format is broken, not the story. Keep every
                    # candidate and report the format failure instead of replanning.
                    stop_reason='构思检查返回格式不正确：'+'；'.join(p['message'] for p in findings)
            except RuntimeError as error:
                stop_reason='构思检查连接失败：'+str(error)
                problems.extend({'plan_id':p['plan_id'],'message':stop_reason} for p in checking)
            except ValueError as error:
                stop_reason='构思检查格式错误：'+str(error)
                problems.extend({'plan_id':p['plan_id'],'message':stop_reason} for p in checking)
        last_problems=problems
        history.append(copy.deepcopy({'attempt':attempt,'plans':[compact(p) for p in checking],
            'raw_plans':raw,'review':review,'problems':problems,'network_errors':network,
            'locked_plan_ids':[pid for pid in ids if pid in accepted]}))
        if len(accepted)==count:
            note('plan_logic',{'message':'构思检查通过，开始写初稿','attempt':attempt,'review':review})
            return [accepted[pid] for pid in ids],history
        if stop_reason:break
        note('plan_logic_retry' if attempt<3 else 'plan_logic_exhausted',{
            'message':f'已锁定{len(accepted)}篇构思，仅修正未通过的构思' if attempt<3 else '构思修正结束，通过的方案继续生成',
            'problems':problems,'history':copy.deepcopy(history)})
    if accepted:
        summary={'requested_count':count,'failed_plan_ids':[pid for pid in ids if pid not in accepted],
            'problems':[p for p in last_problems if p['plan_id'] not in accepted]}
        history[-1]['partial_result']=summary
        note('plan_logic',{'message':f'保留{len(accepted)}/{count}篇已通过构思，继续生成文案',**summary})
        return [accepted[pid] for pid in ids if pid in accepted],history
    if stop_reason:raise ValueError(stop_reason+'；尚未生成初稿。')
    raise ValueError('构思内容修正2次仍未通过，尚未生成初稿：'+'；'.join(p['message'] for p in last_problems))
def outline_problems(plans):
    problems=[]
    for plan in plans:
        outline=plan.get('logic_outline')
        if not isinstance(outline,dict) or set(outline)!={'main_event','event_chain','required_context'}:
            problems.append({'plan_id':plan['plan_id'],'message':'构思缺少核心事情、事件衔接和必要前提logic_outline。'});continue
        if not isinstance(outline['main_event'],str) or not outline['main_event'].strip():
            problems.append({'plan_id':plan['plan_id'],'message':'必须先明确这篇值得分享的一件事。'})
        for key,minimum,maximum in [('event_chain',1,4),('required_context',0,3)]:
            values=outline[key]
            if not isinstance(values,list) or not minimum<=len(values)<=maximum or any(not isinstance(v,str) or not v.strip() for v in values):
                problems.append({'plan_id':plan['plan_id'],'message':key+'须为简短、具体的构思要点数组，不能以符合逻辑等评价代替事情。'})
    return problems


def planning_problems(result,plans):
    if not isinstance(result,dict) or set(result)!={'plans'} or not isinstance(result['plans'],list):
        return [{'plan_id':'整批','message':'生成前的故事逻辑检查须逐篇返回plans。'}]
    expected={p['plan_id'] for p in plans};seen=set();problems=[]
    for review in result['plans']:
        if not isinstance(review,dict) or set(review)!={'plan_id','passed','problems'} or not isinstance(review['plan_id'],str) or review['plan_id'] not in expected or review['plan_id'] in seen:
            problems.append({'plan_id':'整批','message':'故事逻辑检查的方案ID无效或重复。'});continue
        pid=review['plan_id'];seen.add(pid)
        if not isinstance(review['passed'],bool) or not isinstance(review['problems'],list):
            problems.append({'plan_id':pid,'message':'故事逻辑检查字段格式无效。'});continue
        for problem in review['problems']:
            if not isinstance(problem,dict) or set(problem)!={'point','problem','suggestion'} or any(not isinstance(v,str) or not v.strip() for v in problem.values()):
                problems.append({'plan_id':pid,'message':'构思问题须指出具体情节点、为什么不成立和删改建议。'});continue
            problems.append({'plan_id':pid,'message':'构思「'+problem['point']+'」：'+problem['problem']+'；建议：'+problem['suggestion']})
        if not review['passed'] and not review['problems']:problems.append({'plan_id':pid,'message':'故事逻辑未通过，须给出具体原因。'})
    for pid in expected-seen:problems.append({'plan_id':pid,'message':'未完成本篇生成前的故事逻辑检查。'})
    return problems
