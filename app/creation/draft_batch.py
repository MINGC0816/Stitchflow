"""Bounded per-draft repairs. Accepted text never goes back to a writer."""
import copy
import re

from app.creation.creative_engine import call_json, inspect_draft_batch
from app.creation.creative_quality import quality_problems, GenerationAttemptsExhausted
from app.legacy.creative_service import estimate_speech
from app.creation.revision_control import segments, apply_patches


def repair_mode(review,normalized,content):
    """Choose narrow edits only when the other quality dimensions are valid."""
    problems=quality_problems(review,normalized,content)
    # A model may reject explicitly for length, in addition to the server's
    # numeric check. Remove only length findings and revalidate every other rule.
    without_length=copy.deepcopy(review)
    def is_length(message):
        return isinstance(message,str) and bool(re.search(r'时长|篇幅|字数|\d+\s*秒',message))
    if isinstance(without_length.get('issues'),list):
        without_length['issues']=[p for p in without_length['issues'] if not is_length(p)]
    checks=without_length.get('checks')
    if isinstance(checks,dict):
        for check in checks.values():
            if isinstance(check,dict) and isinstance(check.get('issues'),list) and check['issues'] and all(is_length(p) for p in check['issues']):
                check.update(passed=True,issues=[])
    without_length['passed']=True
    non_duration=[p for p in quality_problems(without_length,normalized,content) if not p.startswith('成稿约')]
    if any(p.startswith('成稿约') for p in problems) and not non_duration:return 'duration'
    if review.get('logic_findings'):return 'logic'
    checks=review.get('checks');editorial=review.get('editorial_checks')
    if not isinstance(checks,dict) or not isinstance(editorial,dict):return 'requirements'
    facts=checks.get('facts');coverage=review.get('requirement_checks')
    if any('开放式需求' in p for p in problems) or not isinstance(facts,dict) or facts.get('passed') is not True or not isinstance(coverage,list) or any(not isinstance(c,dict) or c.get('passed') is not True for c in coverage):
        return 'requirements'
    if any(not isinstance(editorial.get(k),dict) or editorial[k].get('passed') is not True for k in ('narration','focus')):
        return 'logic'
    visual=review.get('visual_dependency')
    if isinstance(visual,dict) and visual.get('level') in ('中','高'):return 'visual'
    if not isinstance(editorial.get('batch'),dict) or editorial['batch'].get('passed') is not True:return 'duplicate'
    return 'language'


def repair_one(service,brief,plan,draft,review,problems,locked,mode):
    text=draft['content'];parts=segments(text)
    payload={'brief':brief,'plan':plan,'draft':draft,'review':review,'problems':problems,
        'locked_drafts':locked,'repair_mode':mode,'estimated_seconds':estimate_speech(text)}
    if mode in ('visual','language','duplicate'):
        result=call_json(service.llm,service.prompts['repair_scope'],{**payload,'sentences':parts},2000)
        ids=result.get('sentence_ids') if isinstance(result,dict) else None
        by_id={p['id']:p for p in parts}
        if not isinstance(ids,list) or not ids or any(not isinstance(i,str) or i not in by_id for i in ids) or len(ids)!=len(set(ids)):
            raise ValueError('问题修复须定位到有效且不重复的句子。')
        selected=[by_id[i] for i in ids]
        if len(selected)==len(parts) and len(parts)>2:
            raise ValueError('局部语句修复不能扩大到全文，请只定位问题语句。')
    elif mode=='duration':selected=parts
    else:selected=[{'start':0,'end':len(text),'text':text}]
    ranges=[{'id':'R'+str(i),'start':p['start'],'end':p['end'],'before':p['text']} for i,p in enumerate(sorted(selected,key=lambda p:p['start']),1)]
    result=call_json(service.llm,service.prompts['repair'],{**payload,'editable_ranges':ranges},7000)
    candidate,changes=apply_patches(text,{'ranges':ranges},result)
    return {'plan_id':plan['plan_id'],'content':candidate},changes


def batch_problems(parsed,drafts,preferred):
    if not isinstance(parsed,dict) or set(parsed)!={'passed','conflicts'} or not isinstance(parsed['passed'],bool) or not isinstance(parsed['conflicts'],list):
        raise ValueError('整批差异复查结构不正确。')
    if parsed['passed']!= (not parsed['conflicts']):raise ValueError('整批差异判断与问题列表不一致。')
    by_id={d['plan_id']:d['content'] for d in drafts};order={pid:i for i,pid in enumerate(by_id)}
    problems=[];chosen=set()
    for conflict in parsed['conflicts']:
        if not isinstance(conflict,dict) or set(conflict)!={'plan_ids','reason','quotes'}:raise ValueError('整批差异冲突字段不完整。')
        ids=conflict['plan_ids'];quotes=conflict['quotes']
        if not isinstance(ids,list) or len(ids)<2 or any(not isinstance(i,str) or i not in by_id for i in ids) or len(set(ids))!=len(ids):
            raise ValueError('整批差异冲突须引用至少两篇有效文案。')
        if not isinstance(conflict['reason'],str) or not conflict['reason'].strip() or not isinstance(quotes,dict) or set(quotes)!=set(ids) or any(not isinstance(q,str) or not q.strip() or q not in by_id[i] for i,q in quotes.items()):
            raise ValueError('整批差异冲突须提供各篇正文依据和具体原因。')
        # Cover overlapping conflicts with as few reopened drafts as possible.
        target=max(ids,key=lambda i:(i in chosen,i in preferred,order[i]));chosen.add(target)
        problems.append({'plan_id':target,'stage':'batch_quality','message':'整批实质重复：'+conflict['reason'],
            'conflict':copy.deepcopy(conflict)})
    return problems


def generate_with_feedback(service,normalized,plans):
    ids=[p['plan_id'] for p in plans];by_id={p['plan_id']:p for p in plans}
    accepted={};drafts={};reviews={};modes={};history=[];attempts={pid:0 for pid in ids};repaired=set()
    failures=[]
    def note(stage,payload):
        if hasattr(service.llm,'note'):service.llm.note(stage,payload)
    def snapshot():
        return [{'plan_id':pid,'content':accepted[pid]['content'] if pid in accepted else drafts[pid]['content']}
            for pid in ids if pid in accepted or pid in drafts]
    for attempt in range(1,4):
        pending=[pid for pid in ids if pid not in accepted]
        brief=copy.deepcopy(normalized)
        if history:
            brief['generation_feedback']={'attempt':attempt,'max_regenerations':2,
                'previous_attempts':copy.deepcopy(history),'problems':copy.deepcopy(failures),
                'previous_drafts':copy.deepcopy(history[-1]['drafts']),
                'previous_reviews':copy.deepcopy(history[-1]['reviews']),
                'instruction':'仅修复指定问题稿，按具体问题定向修改；locked_drafts只读，不能重新生成或覆盖。'}
        locked=[{'plan_id':pid,'content':accepted[pid]['content']} for pid in ids if pid in accepted]
        brief['locked_drafts']=copy.deepcopy(locked)
        problems=[];round_reviews=[];changes=[]
        missing=[pid for pid in pending if pid not in drafts]
        if missing:
            for pid in missing:
                attempts[pid]+=1
                if attempt>1:repaired.add(pid)
            try:
                requested=[by_id[pid] for pid in missing]
                parsed=call_json(service.llm,service.prompts['generate'],{'brief':brief,'plans':requested,'locked_drafts':locked},7000)
                generated,errors=inspect_draft_batch(parsed,requested)
                if any(p.get('workflow')=='direct_writing_v1' for p in requested):
                    from app.creation.direct_writing import consume_metadata
                    consume_metadata(requested,parsed,{d['plan_id'] for d in generated})
                drafts.update({d['plan_id']:d for d in generated});problems.extend(errors)
            except (ValueError,RuntimeError) as error:
                problems.extend({'plan_id':pid,'stage':'generate','message':str(error)} for pid in missing)
            note('generate',{'attempt':attempt,'plans':[by_id[pid] for pid in missing],
                'drafts':[drafts[pid] for pid in missing if pid in drafts],'locked_plan_ids':list(accepted)})
        ready=[]
        for pid in pending:
            if pid not in drafts:continue
            if attempt>1 and modes.get(pid) not in (None,'audit'):
                attempts[pid]+=1;repaired.add(pid)
                mode=modes[pid]
                try:
                    draft,edits=repair_one(service,brief,by_id[pid],drafts[pid],reviews.get(pid,{}),
                        [p for p in failures if p['plan_id']==pid],locked,mode)
                    drafts[pid]=draft;changes.append({'plan_id':pid,'mode':mode,'patches':edits})
                    note('repair',{'attempt':attempt,'plan_id':pid,'mode':mode,'changes':edits,
                        'message':pid+' 已按具体问题修复，其他合格稿保持锁定'})
                except (ValueError,RuntimeError) as error:
                    problems.append({'plan_id':pid,'stage':'repair','message':str(error)});continue
            ready.append(pid)
        audit_snapshot=snapshot()
        audit_plans=[{k:p[k] for k in ('plan_id','style_reference','reference_sources','style_slot_role','style_slot_guidance') if k in p} for p in plans]
        batch_items={};audit_error=None
        if ready:
            prompt=service.prompts['quality']+'\n本次为批量只读质检，逐篇独立判断，只返回review_plan_ids中的全部稿件；content逐字返回，edits=[]，不改写。问题逐项列明供定向修复。整批实质重复另行判断，batch仅记录本篇是否存在明显模板化，勿同时否决多篇相似稿。'
            try:
                parsed=call_json(service.llm,prompt,{'brief':brief,'plans':audit_plans,'drafts':audit_snapshot,
                    'review_plan_ids':ready,'locked_drafts':locked,'readonly':True},max(7000,3500*len(ready)))
                items=parsed.get('drafts') if isinstance(parsed,dict) else None
                if not isinstance(items,list):raise ValueError('批量质检缺少drafts。')
                duplicate=set()
                for item in items:
                    if not isinstance(item,dict) or not isinstance(item.get('plan_id'),str) or item['plan_id'] not in ready:continue
                    pid=item['plan_id']
                    if pid in batch_items:duplicate.add(pid)
                    batch_items[pid]=item
                for pid in duplicate:batch_items.pop(pid,None)
            except RuntimeError as error:
                if len(ready)>1:
                    per_errors=[]
                    for single_pid in ready:
                        try:
                            single_parsed=call_json(service.llm,prompt,{'brief':brief,
                                'plans':[p for p in audit_plans if p.get('plan_id')==single_pid] or audit_plans,
                                'drafts':audit_snapshot,'review_plan_ids':[single_pid],
                                'locked_drafts':locked,'readonly':True},4000)
                            s_items=single_parsed.get('drafts') if isinstance(single_parsed,dict) else None
                            if isinstance(s_items,list):
                                for item in s_items:
                                    if isinstance(item,dict) and item.get('plan_id')==single_pid:
                                        batch_items[single_pid]=item
                                        break
                        except (ValueError,RuntimeError) as single_err:
                            per_errors.append(str(single_err))
                    if len(batch_items)<len(ready):
                        audit_error=per_errors[0] if per_errors else str(error)
                else:
                    audit_error=str(error)
            except ValueError as error:
                audit_error=str(error)
        for pid in ready:
            draft=drafts[pid]
            try:
                review=batch_items.get(pid)
                if review is None:raise ValueError(audit_error or '批量质检遗漏或重复指定稿。')
                if review.get('content')!=draft['content'] or review.get('edits')!=[]:
                    raise ValueError('只读质检不能改写正文。')
                detected=quality_problems(review,normalized,draft['content'])
                if not detected:review['passed']=True
                reviews[pid]=review;round_reviews.append(review)
                problems.extend({'plan_id':pid,'stage':'quality','message':message} for message in detected)
                if not detected:
                    accepted[pid]=copy.deepcopy(review);accepted[pid]['_content_attempts']=attempts[pid]
                    note('draft_locked',{'plan_id':pid,'attempt':attempt,'message':pid+' 质检通过并锁定，后续不再改写'})
                else:
                    modes[pid]=repair_mode(review,normalized,draft['content'])
                    if isinstance(review.get('content'),str) and len(review['content'].strip())>=10:
                        drafts[pid]={'plan_id':pid,'content':review['content']}
                note('quality',{'attempt':attempt,'plan_id':pid,'review':review})
            except (ValueError,RuntimeError) as error:
                # A failed audit is retried against the identical candidate.
                modes[pid]='audit'
                problems.append({'plan_id':pid,'stage':'quality','message':str(error)})
        batch_review=None;batch_attempted=False
        if len(accepted)==len(ids):
            batch_attempted=True
            try:
                final=snapshot()
                batch_review=({'passed':True,'conflicts':[]} if len(ids)==1 else
                    call_json(service.llm,service.prompts['batch_quality'],{'brief':normalized,
                        'drafts':final,'preferred_repair_ids':[pid for pid in ids if pid in repaired]},4000))
                conflicts=batch_problems(batch_review,final,repaired)
                for problem in conflicts:
                    pid=problem['plan_id']
                    if pid in accepted:
                        drafts[pid]={'plan_id':pid,'content':accepted[pid]['content']};del accepted[pid]
                    modes[pid]='duplicate'
                problems.extend(conflicts)
                note('batch_quality',{'attempt':attempt,'review':batch_review,'problems':conflicts,
                    'message':'整批差异复查通过' if not conflicts else '仅解锁冲突中的指定稿，优先调整修复过的稿件'})
            except (ValueError,RuntimeError) as error:
                # Invalid/unavailable batch judgment cannot unlock every draft.
                problems.append({'plan_id':'整批','stage':'batch_quality','message':str(error)})
        failures=problems
        history.append(copy.deepcopy({'attempt':attempt,'drafts':snapshot(),'reviews':round_reviews,
            'problems':problems,'locked_plan_ids':list(accepted),'pending_plan_ids':[pid for pid in ids if pid not in accepted],
            'changes':changes,'batch_review':batch_review,'batch_attempted':batch_attempted}))
        if not problems and len(accepted)==len(ids):
            return [drafts[pid] for pid in ids],[accepted[pid] for pid in ids],history
        note('generation_retry' if attempt<3 else 'generation_exhausted',{
            'attempt':attempt,'retry_number':min(attempt,2),'max_regenerations':2,
            'message':f'已锁定{len(accepted)}篇，汇总{len(problems)}项问题，仅修复问题稿（第{attempt}/2次）' if attempt<3 else f'两次修复结束，准备展示{len(accepted)}篇合格稿，未通过稿保留问题说明。',
            'locked_plan_ids':list(accepted),'problems':problems,'history':copy.deepcopy(history)})
    if not accepted:raise GenerationAttemptsExhausted(history)
    # The retry budget is exhausted: publish passing copies even if peers failed.
    final=[{'plan_id':pid,'content':accepted[pid]['content']} for pid in ids if pid in accepted]
    diversity_passed=True;warnings=[]
    if history[-1]['batch_attempted']:
        # Reuse the final all-copy judgment; dropping its conflicting target
        # cannot introduce another conflict. Do not add a fourth network retry.
        unavailable=[p for p in failures if p['plan_id']=='整批' and p['stage']=='batch_quality']
        if unavailable:
            diversity_passed=False
            warnings.extend('单篇质检已通过，整批差异复查暂未完成：'+p['message'] for p in unavailable)
    elif len(final)>1:
        try:
            check=call_json(service.llm,service.prompts['batch_quality'],{'brief':normalized,'drafts':final,
                'preferred_repair_ids':[pid for pid in ids if pid in repaired]},4000)
            conflicts=batch_problems(check,final,repaired)
            # No more writes after two retries; withhold only the conflicting copy.
            for problem in conflicts:accepted.pop(problem['plan_id'],None)
            failures.extend(conflicts)
            history[-1]['partial_batch_review']=check
        except (ValueError,RuntimeError) as error:
            diversity_passed=False
            warnings.append('单篇质检已通过，整批差异复查暂未完成：'+str(error))
    failed_ids=[pid for pid in ids if pid not in accepted]
    summary={'requested_count':len(ids),'accepted_count':len(accepted),'partial':True,
        'failed_plan_ids':failed_ids,'problems':[p for p in failures if p['plan_id'] in failed_ids],
        'warnings':warnings,'batch_diversity_passed':diversity_passed}
    history[-1]['partial_result']=summary
    note('generation_partial',{'message':f'两次修复结束，已保留{len(accepted)}/{len(ids)}篇合格稿',**summary})
    for review in accepted.values():
        review['_batch_summary']=summary;review['_batch_diversity_passed']=diversity_passed
    return [drafts[pid] for pid in ids if pid in accepted],[accepted[pid] for pid in ids if pid in accepted],history
