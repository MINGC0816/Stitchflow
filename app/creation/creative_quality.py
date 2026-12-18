"""Collect every detectable final-copy defect before deciding to regenerate."""
import re
from app.legacy.creative_service import estimate_speech
from app.creation.speech_budget import duration_budget


WASH_BANNED_RE = re.compile(
    r'水洗|机洗|手洗|下水洗|下水|耐洗|洗衣机|洗过.{0,4}(?:次|回|遍)|洗几(?:次|回|遍)|洗两(?:次|回|遍)|洗三(?:次|回|遍)|洗完|洗后|洗不(?:变形|变|坏|缩水|掉色)'
)

EXACT_PRICE_BANNED_RE = re.compile(
    r'[¥￥]\s*\d+(?:\.\d+)?'
    r'|\d+(?:\.\d+)?\s*(?:[-–—~到至]\s*\d+(?:\.\d+)?)?\s*(?:元|块钱|块|w|W)'
    r'|(?:一两|两三|三四|四五|五六|六七|七八|八九|三五|一二|四六|大几|小几|好几|几)(?:百|千|万)(?:多|来|出头|左右|上下|块钱|块|元|起步)?'
    r'|(?:[一二两三四五六七八九十](?:百|千|万)(?:[一二两三四五六七八九十](?:十|百)?)?(?:多|来|出头|左右|上下|块钱|块|元|起步)?)(?![搭褶分年万步里米度篇倍天次遍回个件套])'
    r'|(?:动辄|单件|每件|一共|总价|预算|只要|不到|超过|花|省下|少了|留了|带走.{0,4})\s*(?:上千|过千|破千|上万|过万|几百|几千)'
)

def clean_style_suggestions(review):
    """Optional advice is saved, never a new format or retry gate."""
    if not isinstance(review,dict):return []
    values=review.get('style_suggestions');content=review.get('content','')
    if not isinstance(values,list) or not isinstance(content,str):return []
    return [dict(quote=s['quote'],suggestion=s['suggestion']) for s in values if isinstance(s,dict)
        and isinstance(s.get('quote'),str) and s['quote'].strip() and s['quote'] in content
        and isinstance(s.get('suggestion'),str) and s['suggestion'].strip()][:8]


def quality_problems(review,normalized,initial_content,*,final=True):
    problems=[]
    def add(message):
        if message not in problems:problems.append(message)
    if not isinstance(review,dict):return ['质检结果必须为对象。']
    content=review.get('content');content=content if isinstance(content,str) else ''
    if len(content.strip())<10:add('成稿正文过短或为空。')
    issues=review.get('issues')
    if not isinstance(issues,list):add('质检问题清单格式不正确。')
    else:
        for issue in issues:add('质检问题：'+str(issue))
    # A contradictory overall flag alone is not enough to retry a copy whose
    # substantive checks all pass and whose only recorded findings are advice.
    advice_only=(bool(clean_style_suggestions(review)) and issues==[] and review.get('logic_findings',[])==[]
        and isinstance(review.get('checks'),dict) and set(review['checks'])=={'facts','delivery'}
        and all(isinstance(v,dict) and v.get('passed') is True and v.get('issues')==[] for v in review['checks'].values())
        and isinstance(review.get('editorial_checks'),dict) and set(review['editorial_checks'])=={'narration','focus','reference','batch'}
        and all(isinstance(v,dict) and v.get('passed') is True for v in review['editorial_checks'].values()))
    if review.get('passed') is not True and not advice_only:add('成稿尚未满足创作要求。')
    findings=review.get('logic_findings')
    if normalized.get('require_logic_findings') and not isinstance(findings,list):add('审稿缺少逻辑问题原句及处理建议logic_findings。')
    if isinstance(findings,list):
        for finding in findings:
            if not isinstance(finding,dict) or set(finding)!={'quote','problem','suggestion','action'} or any(not isinstance(v,str) or not v.strip() for v in finding.values()) or finding['action'] not in ('delete','replace','clarify'):
                add('逻辑问题须包含原句、具体问题、处理建议及删除/替换/澄清方式。');continue
            if finding['quote'] not in content:add('逻辑问题引用的原句未出现在最终正文：'+finding['quote'])
            add('逻辑问题原句「'+finding['quote']+'」：'+finding['problem']+'；建议'+{'delete':'删除','replace':'替换','clarify':'澄清'}[finding['action']]+'：'+finding['suggestion'])
    checks=review.get('checks')
    if not isinstance(checks,dict) or set(checks)!={'facts','delivery'}:add('分项质检须包含事实与口播两项。')
    for key,label in [('facts','人物需求与逻辑'),('delivery','口播表达')]:
        check=checks.get(key) if isinstance(checks,dict) else None
        if not isinstance(check,dict):add(label+'检查记录格式不正确。');continue
        if set(check)!={'passed','issues'}:add(label+'检查字段不完整。')
        if check.get('passed') is not True:add(label+'检查未通过。')
        if not isinstance(check.get('issues'),list):add(label+'问题清单格式不正确。')
        else:
            for issue in check['issues']:add(label+'：'+str(issue))
    conditions={c['id']:c for c in normalized['writing_contract']['conditions']};seen=set()
    coverage=review.get('requirement_checks')
    if not isinstance(coverage,list):add('审稿未逐项核对用户条件。');coverage=[]
    for item in coverage:
        if not isinstance(item,dict) or set(item)!={'id','passed','evidence'} or not isinstance(item.get('id'),str) or item['id'] not in conditions:
            add('审稿条件记录格式或ID无效。');continue
        cid=item['id'];condition=conditions[cid];label=condition['field_name']+'：'+condition['value']
        if cid in seen:add('审稿条件记录重复：'+label)
        seen.add(cid)
        if item['passed'] is not True:add('成稿未满足条件：'+label)
        quote=item['evidence']
        if not isinstance(quote,str) or not quote.strip() or quote not in content:add('成稿未提供有效的条件落实依据：'+label)
    for cid in conditions.keys()-seen:add('审稿遗漏了用户选择的条件：'+conditions[cid]['field_name']+'：'+conditions[cid]['value'])
    open_inputs=normalized['writing_contract'].get('open_requirements',{})
    if open_inputs:
        items=review.get('open_requirement_checks');open_seen=set()
        if not isinstance(items,list):add('缺少开放式需求的逐段核对。');items=[]
        for item in items:
            if not isinstance(item,dict) or set(item)!={'key','passed','reason'} or not isinstance(item.get('key'),str) or item['key'] not in open_inputs or item['key'] in open_seen:
                add('开放式需求核对记录无效或重复。');continue
            key=item['key'];open_seen.add(key)
            if not isinstance(item['reason'],str) or not item['reason'].strip():add('开放式需求核对缺少具体说明：'+key)
            if item['passed'] is not True:add('开放式需求未满足：'+key+'；'+str(item['reason']))
        for key in sorted(set(open_inputs)-open_seen):add('遗漏开放式需求核对：'+key)
    editorial=review.get('editorial_checks')
    expected={'narration':'叙述逻辑','focus':'表达重点','reference':'原文借鉴','batch':'整批差异'}
    if not isinstance(editorial,dict) or set(editorial)!=set(expected):add('审稿未核对叙述逻辑、重点、原文表达与整批差异。')
    for key,label in expected.items():
        item=editorial.get(key) if isinstance(editorial,dict) else None
        if not isinstance(item,dict) or set(item)!={'passed','reason'}:add('成稿表达检查记录不完整：'+label);continue
        if item['passed'] is not True:add('成稿表达检查尚未通过：'+label+'；'+str(item.get('reason','')))
        if not isinstance(item.get('reason'),str) or not item['reason'].strip():add('成稿表达检查缺少说明：'+label)
    visual=review.get('visual_dependency')
    if not isinstance(visual,dict) or set(visual)!={'level','reason','evidence'} or visual.get('level') not in ('低','中','高'):
        add('成稿缺少有效的画面依赖评估。')
    else:
        if not isinstance(visual['reason'],str) or not visual['reason'].strip():add('画面依赖评估说明不完整。')
        evidence=visual['evidence']
        if not isinstance(evidence,list) or any(not isinstance(q,str) or not q.strip() or q not in content for q in evidence) or visual['level']!='低' and not evidence:
            add('画面依赖依据须摘录最终正文。')
        if final and visual['level']!='低':add('画面依赖为'+visual['level']+'，需要保留生活细节并消除具体服饰、指定画面依赖：'+str(visual['reason']))
    edits=review.get('edits')
    if not isinstance(edits,list):add('审稿缺少修改记录。')
    else:
        for index,edit in enumerate(edits,1):
            if not isinstance(edit,dict) or set(edit)!={'before','after','reason'} or any(not isinstance(v,str) for v in edit.values()):add(f'审稿修改记录{index}格式无效。');continue
            if not edit['before'].strip() or edit['before'] not in initial_content or edit['after'] and edit['after'] not in content or not edit['reason'].strip():
                add(f'审稿修改记录{index}与初稿或成稿不一致。')
    wash_hits = list(dict.fromkeys(m.group(0) for m in WASH_BANNED_RE.finditer(content)))
    if wash_hits:
        add('成稿出现门店不可水洗违禁词「' + '、'.join(wash_hits) + '」（门店女装不可水洗），须删除并替换为久坐不起大皱、穿一整季版型照样挺括不起球等实感表达。')
    price_hits = list(dict.fromkeys(m.group(0) for m in EXACT_PRICE_BANNED_RE.finditer(content)))
    if price_hits:
        add('成稿出现具体价格数字「' + '、'.join(price_hits) + '」，严禁出现具体金额，须改为相对比例对比话术（如“单件比商场便宜一半多”“同等质感不到专柜一半价钱”“专柜买一件的预算在这儿能配齐两三套”）。')
    if final:
        seconds=estimate_speech(content);target=normalized['request']['duration_seconds']
        budget=duration_budget(target)
        if not budget['min_seconds']<=estimate_speech(content,rounded=False)<=budget['max_seconds']:
            add(f'成稿约{seconds}秒，未满足{target}秒的篇幅要求（允许{budget["min_seconds"]}～{budget["max_seconds"]}秒，尽量接近目标）。')
    return problems


class GenerationAttemptsExhausted(ValueError):
    def __init__(self,history):
        self.history=history
        latest=history[-1]['problems']
        super().__init__('已定向修复2次仍未通过；本轮共'+str(len(latest))+'项问题：'+'；'.join(p['plan_id']+' '+p['message'] for p in latest))
