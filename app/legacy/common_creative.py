"""[DEPRECATED / 已废弃] 旧共享策略创作，保留供兼容测试和未来参考。

当前人群优先入口为 audience_creative.AudienceCreative，不再使用本模块的策略、
动作证明、直接引语限制或参考原句防重合规则。
"""
from app.paths import PROMPTS_DIR
import json
import re
import copy
import threading
import math
from pathlib import Path
from app.creation.creative_engine import call_json, create_plans, follows_strategy, generate_drafts, quality_review, revise_draft, load_prompts
from app.legacy.creative_service import estimate_speech
from app.creation.speech_budget import CHARS_PER_SECOND
from app.legacy.content_catalog import validate_brief, MATERIALS, model_dictionary
from app.analysis.analysis_store import stable_hash
from app.legacy.content_retrieval import retrieve
from app.legacy.content_references import STORY, bind_story_references, copied_reference_span, story_style_sample
from app.legacy.story_narration import narration_policy, narration_problems

RULES = """
这是AI文案创作，不是真实事件整理。用户提供的是创作方向和可选参考资料，不需要先写故事。
即使资料为空或只有“无”，也必须按内容类型、目标、卖点、风格与时长主动构思完整文案。人物、到店原因、试穿、穿着反馈、转折和具体细节均可合理创作，保持前后一致、生活化。
用户明确指定的信息和禁止要求优先；未指定部分由你补全。参考案例借鉴方法，不照搬专属姓名、门店、原句或整段情节。
方案有实质差异；选用策略时落实方案采用的步骤，保持既定顺序。没有适用策略时自主构思，不伪造策略ID。
输出直接可念的自然口播，用具体事件、动作、观察和反馈推动内容，每句话提供有独立价值的故事信息。
时长按request.duration_seconds与duration_budget执行，每秒约4.5个计数字符；达到120秒的目标，成稿不得少于120秒。缺篇幅就丰富情节，而不是要求用户补素材。
"""

QUALITY_RULES = """
每篇输出增加checks：{"facts":{"passed":true,"issues":[]},"delivery":{"passed":true,"issues":[]}}。
facts在本流程表示需求一致性：核对用户明确指定的信息、选项、禁止要求以及故事内部一致性，创作人物和经历符合任务要求。
delivery检查口语自然、情节推进、方案差异、避免重复及目标时长。直接修正问题并返回完整成稿；篇幅不足就补全情节与细节，不索要素材，不改成素材分析。内部编辑意见不得写进口播。
passed为两项共同结果；issues仅列修正后仍待解决的具体问题，正文直接呈现故事与反馈。
"""

OPTIONAL_STORY_NODES = {'价值升华', '成交结果', '后续意愿'}

STORY_NARRATION_RULES = """
当需求有 story_narration 时，按这些规则策划、写稿和审稿：
- store_first_person 为 true：整篇是店主/店员对观众讲自己接待的一位客人。开头从今天接待、给客人找衣服、或自己先注意到什么讲起。用「我」或「我们」确立讲述人，顾客仍称「她」「这位姐姐」等。叙事限于我看到、做过或听顾客转述的事。少用「我」，按正常口播省略重复的主语。
- allow_new_dialogue 为 false：一段接待分享由同一个人连续讲完。策略写着「引用顾客评价」时，通过店主间接转述落实，例如「她平时上班总要跑来跑去，本来就想找一件能随时抬手的外套」。有细节就用动作和观察讲，少用连续的「她说」。方案、开头、转折、结尾都不为客人或店员编直接台词；只有本次资料明确提供的原话可以按需短引。参考文案和历史稿中的台词只是资料，不能当成本次原话。
- 原文以店主回忆和转述为主时，迁移这种叙述方式。即使是有张力的开头或顾客反馈，也可用一个具体动作和一句平实的转述承载。质检遇到直接对白或旁观者通篇讲述，改回符合此要求的口播，再摘录成稿落点。
"""

STORY_STYLE_RULES = """
有整篇 style_reference 时，先读完再动笔。writing_references 给的是内容上的借法，style_reference 给的是讲给观众听的口吻。用户明确指定的风格优先。
- 观察参考稿怎样介绍顾客、怎样接到她平时的习惯和来店原因、怎样从接待带到她的反馈或选择，以及收在哪儿。借叙述节奏、称呼的亲疏程度、细节密度和收尾的力度。原文是短句短行时，按意思自然断几行，避免把全文挤成一段。
- 讲一件值得说的小事，保留一两个真正让人听懂卖点的细节。店员可以一句带过平常的搭配过程。别把一项试穿拆成坐下、抬手、伸胳膊、背包、走两步、照镜子的连续演示。需要篇幅时，讲清她平时为什么在意、这次是怎么选的，再用她的反应收住。
- 计划里的步骤是信息点。用自己的句子把这些信息讲出来，不逐条扩写成动作分镜。原文中的人、地点、价格、成交件数、独特句子和具体事件都作为参考资料，不带入新稿。不要追求每段都有转折，也不要编一个象征性的末尾动作给故事收尾。
- 审稿先把整篇参考和成稿放在一起读。发现稿子的动作密度、句式、转折或收尾像在演示产品，就动正文改回店员给熟人讲这回接待的口吻。先修稿，再摘成稿的落点。稿子符合引语和时长规则仍需做这项对照。
"""


def with_story_narration(normalized):
    return {**normalized, 'resolved_content_type':STORY,
            'story_narration':narration_policy(normalized['request']['extra_requirements'])}


def strategy_for_writing(card, *, story, directions):
    flow = []
    for index, step in enumerate(card['steps'], 1):
        stage = {'order':index,'function':step['node'],'goal':step['goal'],'techniques':[step['instruction']]}
        if story:
            essential_result = step['node'] == '成交结果' and card['strategy_type'] == '成交证明'
            explicit_position = step['node'] in directions.get('opening', []) or (
                index == len(card['steps']) and card.get('ending') in directions.get('ending', []))
            stage.update(expression_function=step['function'], evidence=step['evidence'],
                         required=step['node'] not in OPTIONAL_STORY_NODES or essential_result or explicit_position)
        flow.append(stage)
    return {'strategy_id':card['strategy_id'],'strategy_name':card['name'],'core_logic':card['principle'],'flow':flow}


def check_story_references(plan, review):
    expected = {ref['reference_id'] for ref in plan.get('writing_references', [])}
    if not expected:
        return []
    reported = review.get('reference_checks')
    if not isinstance(reported, list):
        raise ValueError('质检未指出写作参考在成稿中的落点')
    seen = set()
    checks = []
    for item in reported:
        if not isinstance(item, dict):
            raise ValueError('写作参考质检格式不正确')
        identifier = item.get('reference_id')
        quote = item.get('draft_quote')
        if not isinstance(identifier, str) or identifier not in expected or identifier in seen:
            raise ValueError('质检引用了未知或重复的写作参考')
        if not isinstance(quote, str) or len(quote.strip()) < 4 or quote not in review['content']:
            raise ValueError('质检须逐字指出写作参考在成稿中的落点')
        seen.add(identifier)
        checks.append({'reference_id':identifier,'draft_quote':quote})
    if seen != expected:
        raise ValueError('质检未覆盖全部写作参考')
    return checks


def review_story_drafts(llm, prompt, normalized, plans, generated, originals):
    request = normalized['request']
    explicit = '\n'.join((request['product_description'], request['extra_requirements']))
    policy = normalized.get('story_narration')
    if policy:
        generated = [{**draft,'editorial_notes':[
            *draft.get('editorial_notes', []),
            *narration_problems(draft['content'], policy, request['product_description'])]}
            for draft in generated]
    reviewed = quality_review(llm, prompt, normalized, plans, generated)
    for retry in range(2):
        problems = {}
        for draft in reviewed:
            content = draft['content']
            issues = narration_problems(content, policy, request['product_description']) if policy else []
            span = copied_reference_span(content, originals, explicit)
            if span:
                issues.append('正文与旧文案逐字重合：'+span+'。请用新故事的动作和讲述方式重写整句。')
            if issues:
                problems[draft['plan_id']] = issues
        if not problems:
            return reviewed
        if retry:
            remaining = next(iter(problems.values()))
            raise ValueError('顾客故事口播仍需调整：'+' '.join(remaining))
        revised_plans = [plan for plan in plans if plan['plan_id'] in problems]
        drafts_to_rewrite = [{**draft,'editorial_notes':problems[draft['plan_id']]}
                             for draft in reviewed if draft['plan_id'] in problems]
        replacements = quality_review(llm, prompt, normalized, revised_plans, drafts_to_rewrite)
        by_id = {draft['plan_id']:draft for draft in replacements}
        reviewed = [by_id.get(draft['plan_id'], draft) for draft in reviewed]


def delivery_problems(content):
    """Catch conspicuous editorial leakage even when the model approves it."""
    sentences=[sentence.strip() for sentence in re.split(r'[。！？!?\n]+',content) if sentence.strip()]
    internal=re.compile(r'素材(?:中|里|没有|未|只|记|给|提)|不(?:替|代替)(?:她|他|顾客|对方)|(?:不能|无法)(?:据此|凭此|推断|推定)')
    explanations=[sentence for sentence in sentences if internal.search(sentence)]
    issues=[]
    if len(explanations)>=3 and len(explanations)>=len(sentences)*.15:
        issues.append('多处将内部事实审查说明写进口播，须删去重复限制说明，让内容继续推进')
    if re.search(r'(?:这个词|这几个字).{0,16}(?:交代|对应|指向)',content):
        issues.append('成稿混入点评用词的写作说明，须改成直接面向观众的口播')
    paragraphs=[re.sub(r'\s+','',paragraph) for paragraph in re.split(r'\n\s*\n',content)]
    substantial=[paragraph for paragraph in paragraphs if len(paragraph)>=40]
    if len(set(substantial))<len(substantial):issues.append('存在整段重复内容，须删除重复并以已有资料重新组织')
    return issues


def editorial_notes(content):
    notes=delivery_problems(content)
    if re.search(r'观察的对象|两个观察角度',content):
        notes.append('检查抽象的观察框架表述是否应改成具体、自然的讲述；结合上下文判断，不按个别词语直接判错')
    return notes


def duration_budget(seconds):
    minimum=max(seconds*.8,120 if seconds>=120 else 0)
    maximum=seconds*1.2
    return {'target_seconds':seconds,'min_seconds':minimum,'max_seconds':maximum,
            'target_chars':round(seconds*CHARS_PER_SECOND),'min_chars':math.ceil(minimum*CHARS_PER_SECOND),'max_chars':math.floor(maximum*CHARS_PER_SECOND)}


class CommonCreative:
    def __init__(self,store,library,catalog,llm):
        self.store,self.library,self.catalog,self.llm=store,library,catalog,llm
        self.prompts=load_prompts(PROMPTS_DIR)
        for phase in ('plan','generate','quality','revise'):
            self.prompts[phase]=PROMPTS_DIR.joinpath('common_'+phase+'_v1.md').read_text(encoding='utf-8')
        self.prompts['parse']=PROMPTS_DIR.joinpath('common_brief_v1.md').read_text(encoding='utf-8')
        self.parsed_cache={};self.cache_lock=threading.Lock()

    def active_catalog(self):
        return self.catalog.snapshot()

    def validate_config(self,values,*,draft=False):
        return validate_brief(values,self.catalog.snapshot(),draft=draft)

    def options(self):
        snapshot=self.catalog.snapshot()
        return {**snapshot,'common':True,'dictionary_revision':snapshot['revision'],'tags':[],'inactive_tags':[]}

    def create_session(self):
        return self.store.create_session(self.validate_config({'duration_seconds':150},draft=True))

    def update_config(self,session_id,values,revision):
        return self.store.save_config(session_id,self.validate_config(values,draft=True),revision)

    def parse_brief(self,brief,*,catalog=None):
        dictionary=catalog or self.catalog.snapshot()
        request=validate_brief(brief,dictionary)
        cache_key=stable_hash([request,dictionary['revision'],self.prompts['parse']])
        with self.cache_lock:
            if cache_key in self.parsed_cache:return copy.deepcopy(self.parsed_cache[cache_key])
        parsed=call_json(self.llm,self.prompts['parse'],{'material':request['product_description'],
            'requirements':request['extra_requirements'],'explicit':request['directions'],
            'duration_seconds':request['duration_seconds'],'duration_budget':duration_budget(request['duration_seconds']),
            'dictionary':model_dictionary(dictionary)},5000)
        if not isinstance(parsed,dict) or set(parsed)!={'facts','signals','exclusions','readiness'} or any(not isinstance(parsed[key],list) for key in ('facts','signals','exclusions')):raise ValueError('需求解析结构不正确')
        fields={field['key']:field for field in dictionary['fields']}
        facts=[];signals={};exclusions={};evidence=[];conflicts=[]
        for fact in parsed['facts']:
            if not isinstance(fact,dict) or set(fact)!={'kind','text','evidence'} or fact.get('kind') not in MATERIALS:raise ValueError('事实类型无效')
            if not isinstance(fact['text'],str) or not fact['text'].strip():raise ValueError('事实摘要不能为空')
            quote=fact['evidence']
            if not isinstance(quote,str) or not quote or quote not in request['product_description']:raise ValueError('事实须有本次素材的逐字依据')
            facts.append(fact)
        for kind in ('signals','exclusions'):
            for item in parsed[kind]:
                if not isinstance(item,dict) or set(item)!=({'field','value','source','evidence'} if kind=='signals' else {'field','value','evidence'}):raise ValueError('需求线索格式不正确')
                field=item['field'];value=item['value']
                if field not in fields or value not in fields[field]['values']:raise ValueError('需求线索未引用标准字段或枚举')
                origin=item.get('source','requirements')
                if origin not in ('material','requirements'):raise ValueError('需求线索来源无效')
                source=request['product_description'] if origin=='material' else request['extra_requirements']
                quote=item['evidence']
                if not isinstance(quote,str) or not quote or quote not in source:raise ValueError('需求线索缺少原文依据')
                target=signals if kind=='signals' else exclusions
                target.setdefault(field,[])
                if value not in target[field]:target[field].append(value)
                evidence.append({**item,'source':origin,'polarity':'prefer' if kind=='signals' else 'exclude'})
        for field,values in request['directions'].items():
            if set(values)&set(exclusions.get(field,[])):conflicts.append({'field':field,'message':fields[field]['name']+'同时被选择和禁止'})
        for field,values in signals.items():
            if field not in request['directions'] and set(values)&set(exclusions.get(field,[])):
                signals[field]=[value for value in values if value not in exclusions[field]]
        readiness={'ready':True,'issues':[]}
        normalized={'request':request,'facts':facts,'signals':signals,'exclusions':exclusions,'evidence':evidence,'conflicts':conflicts,
                'readiness':readiness,
                'duration_budget':duration_budget(request['duration_seconds']),
                'catalog_revision':dictionary['revision']}
        with self.cache_lock:
            if len(self.parsed_cache)>=32:self.parsed_cache.pop(next(iter(self.parsed_cache)))
            self.parsed_cache[cache_key]=copy.deepcopy(normalized)
        return normalized

    def recall(self,normalized):
        cards=self.library.list(size=50)['items']
        # Paginate the whole candidate set; strategy IDs or arbitrary first-page
        # order must not decide recall eligibility.
        page=2
        while len(cards)<self.library.list(size=50)['total']:
            cards.extend(self.library.list(page=page,size=50)['items']);page+=1
        return retrieve(normalized,cards,self.catalog.knowledge(),catalog=self.catalog.snapshot(),creative=True)

    def preview(self,brief):
        normalized=self.parse_brief(brief)
        recalled=self.recall(normalized) if not normalized['conflicts'] else {'strategies':[],'cases':[],'trace':[],'status':'input_conflict','explanation':'请先解决输入冲突'}
        return {'normalized':normalized,'retrieval':recalled}

    def generate(self,brief,*,count=3,reference=None,instruction=''):
        # Continuation instructions also need checking, before any planning.
        effective=copy.deepcopy(brief)
        if instruction:effective['extra_requirements']='\n'.join(filter(None,[effective.get('extra_requirements',''),instruction]))
        normalized=self.parse_brief(effective)
        if normalized['conflicts']:raise ValueError('请核对创作需求：'+'；'.join(item['message'] for item in normalized['conflicts']))
        context=self.recall(normalized)
        if hasattr(self.llm,'note'):
            self.llm.note('retrieval',{'strategies':[{'strategy_id':card['strategy_id'],'strategy_name':card['name']} for card in context['strategies']],
                'cases':[{'case_id':row['source_id'],'title':row['title']} for row in context['cases']],
                'retrieval_status':context['status'],'trace':context['trace'],'explanation':context['explanation'],'normalized':normalized})
        story = context['content_type'] == STORY
        writing_references = context['writing_references']
        strategies = [strategy_for_writing(card, story=story, directions=normalized['request']['directions'])
                      for card in context['strategies']]
        payload={'brief':normalized,'strategies':strategies,'knowledge_cases':context['cases'],
                 'reference_draft':reference,'instruction':instruction}
        if story:
            previous = self.llm.previous_story_plans() if hasattr(self.llm,'previous_story_plans') and not reference else []
            payload.update(story_mode=True, writing_references=writing_references, previous_plans=previous)
            payload['knowledge_cases'] = [{**story_style_sample(row),
                                           'signals':row['signals']} for row in context['cases']]
            normalized = with_story_narration(normalized)
            payload['brief'] = normalized
        narration_rules = STORY_NARRATION_RULES+STORY_STYLE_RULES if story else ''
        main=strategies[0]['strategy_id'] if strategies else None
        plans=create_plans(self.llm,self.prompts['plan']+RULES+narration_rules,payload,count,main_strategy_id=main)
        by_id={card['strategy_id']:card for card in strategies}
        for plan in plans:
            if plan['strategy_id']:
                card=by_id[plan['strategy_id']]
                if not follows_strategy(plan['structure'], card['flow']):
                    raise ValueError('创作方案未按所选策略逐步执行')
        if writing_references:
            bind_story_references(plans, writing_references, context['cases'])
        writing_plans = plans
        if story:
            writing_plans = [{key:value for key,value in plan.items()
                              if key not in ('strategy_flow','strategy_core_logic')} for plan in plans]
        generated=generate_drafts(self.llm,self.prompts['generate']+RULES+narration_rules,normalized,writing_plans)
        generated=[{**draft,'estimated_seconds':estimate_speech(draft['content']),
                    'editorial_notes':editorial_notes(draft['content'])} for draft in generated]
        quality_prompt = self.prompts['quality']+RULES+QUALITY_RULES+narration_rules
        if story:
            originals = [row['content'] for row in context['cases']]
            originals.extend(proof['quote'] for card in context['strategies']
                             for step in card['steps'] for proof in step['evidence'])
            reviewed = review_story_drafts(self.llm, quality_prompt, normalized, writing_plans, generated, originals)
        else:
            reviewed = quality_review(self.llm, quality_prompt, normalized, plans, generated)
        self.require_quality(reviewed)
        outputs=[]
        for plan,review in zip(plans,reviewed):
            seconds=estimate_speech(review['content']);target=brief['duration_seconds']
            reference_checks = check_story_references(plan, review)
            minimum=max(target*.8,120 if target>=120 else 0)
            if not minimum<=seconds<=target*1.2:raise ValueError(f'成稿估算{seconds}秒，未满足目标{target}秒的时长范围，请调整后重试')
            outputs.append({'name':plan['name'],'strategy_id':plan['strategy_id'],
                'strategy_name':by_id[plan['strategy_id']]['strategy_name'] if plan['strategy_id'] else None,
                'creative_angle':plan['creative_angle'],'content':review['content'],'estimated_seconds':seconds,
                'quality':{'passed':True,'issues':review['issues'],'checks':review['checks'],'duration_target_seconds':target,'duration_within_range':minimum<=seconds<=target*1.2},
                'plan':{**plan,'reference_checks':reference_checks,'retrieval':context,'normalized':normalized}})
        return outputs

    def revise(self,brief,target,instruction,messages):
        effective=copy.deepcopy(brief)
        if instruction:effective['extra_requirements']='\n'.join(filter(None,[effective.get('extra_requirements',''),instruction]))
        normalized=self.parse_brief(effective)
        if normalized['conflicts']:raise ValueError('请先解决素材与创作方向的冲突')
        kind = normalized['request']['content_type'] or next(iter(normalized['signals'].get('content_type', [])), None)
        story = (kind or target.get('resolved_content_type')) == STORY
        if story:
            normalized = with_story_narration(normalized)
        narration_rules = STORY_NARRATION_RULES+STORY_STYLE_RULES if story else ''
        content=revise_draft(self.llm,self.prompts['revise']+RULES+narration_rules,normalized,target,instruction,recent_messages=messages)['content']
        plan = {'plan_id':'revision'}
        style_reference = target.get('style_reference') if story else None
        if style_reference:
            plan['style_reference'] = style_reference
        plans = [plan]
        drafts=[{'plan_id':'revision','content':content}]
        prompt=self.prompts['quality']+RULES+QUALITY_RULES+narration_rules
        originals = [style_reference['content']] if style_reference else []
        reviewed=review_story_drafts(self.llm,prompt,normalized,plans,drafts,originals) if story else quality_review(self.llm,prompt,normalized,plans,drafts)
        self.require_quality(reviewed)
        result = reviewed[0]['content']
        seconds=estimate_speech(result);target=brief['duration_seconds']
        if not max(target*.8,120 if target>=120 else 0)<=seconds<=target*1.2:raise ValueError('修改稿未满足目标时长，请调整要求')
        return result

    @staticmethod
    def require_quality(reviewed):
        for review in reviewed:
            checks=review.get('checks')
            if not isinstance(checks,dict) or set(checks)!={'facts','delivery'}:
                raise ValueError('文案质检缺少事实或口播分项，请重试')
            for name,label in [('facts','需求'),('delivery','口播')]:
                check=checks[name]
                if not isinstance(check,dict) or type(check.get('passed')) is not bool or not isinstance(check.get('issues'),list):
                    raise ValueError('文案分项质检格式不正确')
                if not check['passed']:
                    raise ValueError('文案'+label+'质检未通过：'+'；'.join(str(issue) for issue in check['issues'])[:400])
            if not review['passed']:raise ValueError('文案质检未通过：'+'；'.join(review['issues'])[:400])
            problems=delivery_problems(review['content'])
            if problems:raise ValueError('文案口播质检未通过：'+'；'.join(problems))
