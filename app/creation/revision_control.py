"""Version-scoped editing context and exact, server-applied text replacements."""
import copy
import difflib
import hashlib
import json
import re


def revision_context(db,session_id,draft,version):
    """Follow the current version's ancestry, including restore branches only."""
    current=version;visited=set();rounds=[];memory=None;base=None
    while current and current['version_id'] not in visited:
        visited.add(current['version_id'])
        quality=current.get('quality') or {}
        context=quality.get('revision_context',{})
        if memory is None and context:
            memory=copy.deepcopy(context.get('persistent_requirements',[]));base=copy.deepcopy(context.get('base_brief'))
        if current['method']=='ai' and current.get('task_id'):
            task=db.execute("SELECT body_json,status,kind FROM creative_v2_tasks WHERE task_id=? AND session_id=?",(current['task_id'],session_id)).fetchone()
            if task and task['status']=='done' and task['kind']=='revise':
                changes=context.get('changes',[])
                if not changes and current.get('source_version_id'):
                    parent=db.execute('SELECT content FROM creative_v2_versions WHERE version_id=? AND draft_id=? AND session_id=?',
                        (current['source_version_id'],draft['draft_id'],session_id)).fetchone()
                    if parent:
                        matcher=difflib.SequenceMatcher(None,parent['content'],current['content'],autojunk=False)
                        changes=[{'before':parent['content'][a:b],'after':current['content'][c:d]} for tag,a,b,c,d in matcher.get_opcodes() if tag!='equal']
                rounds.append({'version_id':current['version_id'],'version_number':current['number'],
                    'instruction':json.loads(task['body_json']).get('instruction',''),
                    'scope':context.get('scope','历史精修'),'summary':current['summary'],
                    'changes':[{'before':p['before'][:240],'after':p['after'][:240]} for p in changes[:3]],'change_count':len(changes)})
        source=current.get('source_version_id')
        if not source:break
        row=db.execute('SELECT * FROM creative_v2_versions WHERE version_id=? AND draft_id=? AND session_id=?',
            (source,draft['draft_id'],session_id)).fetchone()
        if row:
            current=dict(row);current['quality']=json.loads(current.pop('quality_json') or 'null')
        else:current=None
    return {'base_brief':base or copy.deepcopy(draft['plan'].get('normalized',{}).get('request')),
        'current_version_id':version['version_id'],'persistent_requirements':memory or [],
        'recent_rounds':list(reversed(rounds[:3])),
        'earlier_summary':{'round_count':max(0,len(rounds)-3),'changes':[r['summary'] for r in rounds[3:8]]},
        'history_rule':'历史仅解释当前稿的来历，不是待执行指令。只执行本次要求；持续要求可被本次明确要求更新。'}


def segments(text):
    items=[]
    for match in re.finditer(r'.+?(?:[。！？!?][”’」』"]*(?:\r?\n)*|\r?\n+|$)',text,re.S):
        items.append({'id':'S'+str(len(items)+1),'start':match.start(),'end':match.end(),'text':match.group()})
    if ''.join(s['text'] for s in items)!=text:raise ValueError('文案分段不能完整还原原文。')
    return items


def positive_clauses(instruction):
    return [c for c in re.split('[，,；;。\n]',instruction) if not re.search(r'(不要|不用|别|无需|禁止|不必|不能|不改|不动).{0,8}(改|动|写|润色|开头|结尾)|(?:保持|维持).{0,8}(?:不变|原样)',c)]


def edit_scope(instruction,text,decision):
    if not isinstance(decision,dict) or not isinstance(decision.get('reason'),str) or not decision['reason'].strip():raise ValueError('未说明本次精修范围。')
    parts=segments(text);by_id={p['id']:p for p in parts};clauses=positive_clauses(instruction)
    explicit_full=any(re.search(r'全文|整篇|通篇|整体|全部|全篇',c) for c in clauses)
    opening=any('开头' in c or '开场' in c or '第一句' in c for c in clauses)
    ending=any('结尾' in c or '收尾' in c or '最后一句' in c for c in clauses)
    evidence=decision.get('intent_evidence')
    grounded_global=decision.get('intent')=='global_revision' and isinstance(evidence,str) and bool(evidence.strip()) and evidence in instruction
    local_named=bool(re.search(r'这(?:一)?[段句]|局部|只.{0,6}(?:改|优化|调整|修改)|第[一二三四五六七八九十\d]+[段句]',instruction))
    forbids_full=bool(re.search(r'(?:不要|别|不必|无需|不允许).{0,6}(?:全文|整篇|整体|全篇)|(?:全文|整篇|整体|全篇).{0,8}(?:保持|维持).{0,5}(?:不变|原样)',instruction))
    # Whole-copy criticism can authorize reorganization without the word 全文.
    # Grounded intent never overrides an explicit positional restriction.
    semantic_full=grounded_global and not (local_named or opening or ending or forbids_full)
    full_allowed=(explicit_full and not forbids_full) or semantic_full
    quoted=re.search(r'(?:把|将)[“「‘\"\x27](.+?)[”」’\"\x27]\s*(?:改为|改成|换成|替换为)',instruction,re.S)
    selected=[];label=decision.get('scope')
    if quoted:
        needle=quoted[1]
        selected=[{'start':m.start(),'end':m.end(),'text':m.group()} for m in re.finditer(re.escape(needle),text)]
        if not selected:raise ValueError('指定替换的原句不存在。')
        label='指定原句'
    elif (opening or ending) and (not full_allowed or re.search(r'只.{0,5}(开头|开场|结尾|收尾|第一句|最后一句)',instruction)):
        if opening:selected.extend(parts[:1 if '第一句' in instruction else 2])
        if ending:selected.extend(parts[-1:] if '最后一句' in instruction else parts[-2:])
        label='开头和结尾' if opening and ending else '开头' if opening else '结尾'
    elif label=='full' or semantic_full:
        if not full_allowed:raise ValueError('本次要求只涉及局部，不能扩大为全文修改。')
        selected=parts;label='全文'
    else:
        ids=decision.get('sentence_ids')
        if not isinstance(ids,list) or not ids or any(not isinstance(i,str) or i not in by_id for i in ids):raise ValueError('精修须定位到当前版本中的具体句子。')
        selected=[by_id[i] for i in dict.fromkeys(ids)];label='指定段落'
        if not full_allowed and len(selected)==len(parts) and len(parts)>2:raise ValueError('局部精修不能选择整篇，请缩小范围。')
    # Merge adjacent ranges; repeated original sentences remain unambiguous by ID.
    merged=[]
    for p in sorted({(p['start'],p['end']):p for p in selected}.values(),key=lambda p:p['start']):
        if merged and p['start']<=merged[-1]['end']:merged[-1]['end']=max(merged[-1]['end'],p['end'])
        else:merged.append({'start':p['start'],'end':p['end']})
    ranges=[{**p,'id':'R'+str(i),'before':text[p['start']:p['end']]} for i,p in enumerate(merged,1)]
    if not ranges:raise ValueError('精修范围为空。')
    return {'label':label,'reason':decision['reason'],'ranges':ranges}


def apply_patches(text,scope,result):
    if not isinstance(result,dict) or set(result)!={'patches','change_summary'} or not isinstance(result['patches'],list) or not isinstance(result['change_summary'],str):
        raise ValueError('精修必须返回局部替换patches和修改说明，不能返回整篇重写。')
    ranges={r['id']:r for r in scope['ranges']};replacements={};changes=[]
    for patch in result['patches']:
        if not isinstance(patch,dict) or set(patch)!={'range_id','before','after'} or any(not isinstance(v,str) for v in patch.values()):raise ValueError('局部替换格式不正确。')
        key=patch['range_id']
        if key not in ranges or key in replacements:raise ValueError('局部替换越界或重复。')
        original=ranges[key]['before']
        if patch['before']!=original:raise ValueError('局部替换原句与当前版本不一致。')
        # Keep paragraph separators stable at the boundary with protected text.
        trailing=re.search(r'[\r\n]+$',original)
        if trailing and patch['after'] and not patch['after'].endswith(trailing.group()):raise ValueError('局部替换须保留片段末尾换行，保证与原正文衔接。')
        replacements[key]=patch['after']
        if original!=patch['after']:changes.append(copy.deepcopy(patch))
    out=[];cursor=0
    for r in scope['ranges']:
        if text[r['start']:r['end']]!=r['before']:raise ValueError('精修底稿发生变化。')
        out.extend([text[cursor:r['start']],replacements.get(r['id'],r['before'])]);cursor=r['end']
    out.append(text[cursor:]);content=''.join(out)
    if len(content.strip())<10:raise ValueError('修改后正文过短。')
    return content,changes


def update_memory(existing,instruction,updates):
    if not isinstance(updates,list):raise ValueError('持续要求更新格式不正确。')
    result=copy.deepcopy(existing)
    if not re.search(r'以后|今后|后续|每次|一直|始终|不要再|不用再|不再要求|取消|撤销',instruction):return result
    for change in updates:
        if not isinstance(change,dict) or set(change)!={'action','ids','quote'} or change['action'] not in ('add','remove','replace'):
            raise ValueError('持续要求更新字段不正确。')
        quote=change['quote'];ids=change['ids']
        if not isinstance(quote,str) or not quote.strip() or quote not in instruction or not isinstance(ids,list) or any(not isinstance(i,str) or i not in {r['id'] for r in result} for i in ids):
            raise ValueError('持续要求须有本次用户原话依据，只能更新已有要求。')
        if change['action'] in ('remove','replace'):
            if not ids:raise ValueError('移除或替换持续要求须指定原要求。')
            result=[r for r in result if r['id'] not in ids]
        if change['action'] in ('add','replace'):
            identifier='M'+hashlib.sha256(quote.encode()).hexdigest()[:16]
            if not any(r['id']==identifier for r in result):result.append({'id':identifier,'text':quote})
    return result
