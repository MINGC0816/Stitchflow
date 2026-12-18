"""Original-case creation with explicit audience intent and unrestricted fiction."""
from app.paths import PROMPTS_DIR
import copy
import re
import threading
from contextlib import contextmanager
from pathlib import Path
from app.analysis.analysis_store import stable_hash
from app.creation.audience_catalog import validate_brief
from app.creation.audience_retrieval import retrieve
from app.creation.audience_policy import writing_contract
from app.creation.creative_engine import call_json, generate_drafts, quality_review, revise_draft, inspect_draft_batch
from app.legacy.creative_service import estimate_speech
from app.creation.creative_quality import quality_problems, GenerationAttemptsExhausted, clean_style_suggestions
from app.creation.speech_budget import duration_budget
from app.creation.creation_rules import RULES, STORY_RULE, STYLE_EXAMPLES
from app.creation.style_presets import ACCOUNT_CUSTOM_PRESET, DEFAULT_STYLE_PRESET, DEFAULT_STORE_ADVANTAGES, preset_options, style_preset_guide
from app.creation.account_style_profiles import AccountStyleProfileService


class AudienceCreative:
    scoped_revisions=True
    # Some configured gateways accept JSON mode but then stall. Keep ordinary
    # streaming and repair syntax once if needed; semantic validation stays strict.
    repair_json=True

    def __init__(self,store,catalog,llm,style_profiles=None):
        self.store,self.catalog,self.llm=store,catalog,llm
        self.style_profiles=style_profiles if style_profiles is not None else (AccountStyleProfileService(store,catalog.registry,llm) if getattr(catalog,'registry',None) is not None else None)
        self.schema_local=threading.local()
        folder=PROMPTS_DIR
        self.prompts={stage:(folder/('audience_'+stage+'_v1.md')).read_text(encoding='utf-8')
                      for stage in ('parse','retrieval','learning','learning_merge','plan','generate','quality','revise','edit_scope','revision_quality','plan_logic','repair','repair_scope','batch_quality')}
        for stage in ('plan','generate','quality','repair','revise','revision_quality'):
            self.prompts[stage]+='\n'+RULES
        self.prompts['generate']+='\n'+STYLE_EXAMPLES
        self.prompts['plan_logic']+='\n'+STORY_RULE

    def active_catalog(self):return getattr(self.schema_local,'snapshot',None) or self.catalog.snapshot()

    @contextmanager
    def use_catalog(self,snapshot):
        previous=getattr(self.schema_local,'snapshot',None)
        self.schema_local.snapshot=snapshot
        try:yield
        finally:self.schema_local.snapshot=previous
    def options(self):
        snapshot=self.active_catalog()
        if snapshot.get('compact_schema'):
            rows=self.catalog.knowledge(snapshot)
            for field in snapshot['fields']:
                if field['match_group']!='audience':continue
                for choice in field['choices']:
                    choice['indexed_case_count']=sum(any(choice['value'] in p['fields'].get(field['key'],[]) for p in row['audience_profiles'] if '主要穿衣人' in p['roles']) for row in rows)
        return {**snapshot,'dictionary_revision':snapshot['revision'],'common':True,'audience_first':True,'tags':[],'inactive_tags':[],'style_presets':preset_options(),'benchmark_style_accounts':self.list_style_accounts(),'default_style_preset':DEFAULT_STYLE_PRESET,'default_store_advantages':DEFAULT_STORE_ADVANTAGES}

    def list_style_accounts(self):
        return self.style_profiles.list_accounts() if self.style_profiles else []

    def learn_style_account(self,account_id,*,force=False):
        if not self.style_profiles:
            raise RuntimeError('当前环境未初始化对标账号库。')
        return self.style_profiles.learn_account(account_id,llm=self.llm,force=bool(force))
    def validate_config(self,values,*,draft=False,catalog=None):return validate_brief(values,catalog or self.active_catalog(),draft=draft)
    def create_session(self):return self.store.create_session(self.validate_config({},draft=True))
    def update_config(self,sid,values,revision):
        clean=self.validate_config(values,draft=True)
        result=self.store.save_config(sid,clean,revision)
        audience=[value for key in self.active_catalog()['person_fields'] for value in clean['directions'].get(key,[])]
        if audience:
            title=' · '.join(audience)[:60]+' · 门店口播'
            with self.store.connect(write=True) as db:
                db.execute('UPDATE creative_v2_sessions SET title=? WHERE session_id=? AND title_edited=0',(title,sid))
                result['title']=db.execute('SELECT title FROM creative_v2_sessions WHERE session_id=?',(sid,)).fetchone()[0]
        return result

    def parse_brief(self,brief,*,catalog=None,ensure_learned=False):
        dictionary=catalog or self.active_catalog()
        fields={f['key']:f for f in dictionary['fields'] if f['type'] in ('single','multi')}
        people=dictionary['person_fields']
        request=self.validate_config(brief,catalog=dictionary)
        text=request['product_description'];requirements=request['extra_requirements']
        signals={};exclusions={};evidence=[];conflicts=[]
        # The complete natural-language brief is authoritative. No taxonomy
        # extraction call: it can erase novel needs and promote guesses to rules.
        explicit=copy.deepcopy(request['directions'])
        for key,values in explicit.items():
            if set(values)&set(exclusions.get(key,[])):conflicts.append({'field':key,'message':fields[key]['name']+'同时被选择和排除'})
        audience={key:explicit.get(key,signals.get(key,[])) for key in people if explicit.get(key) or signals.get(key)}
        return {'request':request,'signals':signals,'exclusions':exclusions,'evidence':evidence,
            'facts':[] if not text or text in ('无','暂无','没有') else [{'kind':'reference','text':text,'evidence':text}],
            'conflicts':conflicts,'inferred_primary':None,'audience_conditions':audience,'readiness':{'ready':not conflicts,'issues':conflicts},
            'catalog_revision':dictionary['revision'],'field_catalog':dictionary,
            'writing_contract':writing_contract(request,signals,fields),
            'require_logic_findings':True,
            'style_preset':request['style_preset'],
            'style_account_ids':request.get('style_account_ids',[]),
            'store_advantages':request['store_advantages'],
            'style_preset_guide':self._resolve_style_guide(request,ensure_learned=ensure_learned),
            'duration_budget':duration_budget(request['duration_seconds'])}

    def _resolve_style_guide(self,request,*,ensure_learned=False):
        preset=request.get('style_preset')
        adv=request.get('store_advantages')
        if preset==ACCOUNT_CUSTOM_PRESET:
            aids=request.get('style_account_ids') or []
            if not self.style_profiles or not aids:
                return None
            accounts=self.style_profiles.ensure_learned(aids,llm=self.llm) if ensure_learned else self.style_profiles.get_accounts(aids)
            return style_preset_guide(preset,adv,accounts=accounts)
        return style_preset_guide(preset,adv)

    def recall(self,normalized,knowledge=None,*,limit=6):
        recent=self.llm.recent_case_usage() if hasattr(self.llm,'recent_case_usage') else {}
        rows=knowledge if knowledge is not None else self.catalog.knowledge(normalized['field_catalog'])
        aids=normalized.get('style_account_ids') or []
        if aids and self.style_profiles:
            rows=self.style_profiles.supplement_cases(aids,rows)
        return retrieve(normalized,rows,llm=self.llm,prompt=self.prompts['retrieval'],recent=recent,limit=limit)

    def preview(self,brief):
        normalized=self.parse_brief(brief)
        result=self.recall(normalized) if not normalized['conflicts'] else {'cases':[],'strategies':[],'trace':[],'status':'input_conflict','explanation':'请先解决条件冲突。'}
        return {'normalized':normalized,'retrieval':result}

    def generate(self,brief,*,count=3,reference=None,instruction=''):
        effective=copy.deepcopy(brief)
        if instruction:effective['extra_requirements']='\n'.join(filter(None,[effective.get('extra_requirements',''),instruction]))
        normalized=self.parse_brief(effective,ensure_learned=True)
        if normalized['conflicts']:raise ValueError('请调整冲突的创作条件。')
        knowledge=self.catalog.knowledge(normalized['field_catalog'])
        from app.creation.knowledge_learning_service import read_active
        normalized['corpus_learning']=read_active(self.store,knowledge)
        context=self.recall(normalized,knowledge,limit=max(6,min(18,count*3)))
        if hasattr(self.llm,'note'):self.llm.note('retrieval',{**context,'normalized':normalized})
        prior=self.llm.previous_story_plans() if hasattr(self.llm,'previous_story_plans') else []
        fits={item['source_id']:item for item in context['trace'] if item['selected'] or item.get('style_selected')}
        from app.creation.direct_writing import writing_slots
        plans=writing_slots(normalized,context,fits,count)
        normalized['writing_context']={'previous_drafts':prior,'reference_draft':reference}
        planning_history=[]
        generated,reviewed,attempt_history=self.generate_with_feedback(normalized,plans)
        outputs=[]
        plan_by_id={p['plan_id']:p for p in plans}
        for draft,review in zip(generated,reviewed):
            plan=plan_by_id[draft['plan_id']]
            seconds=estimate_speech(review['content']);target=normalized['request']['duration_seconds']
            outputs.append({'name':plan['name'],'creative_angle':plan['creative_angle'],'strategy_id':None,'strategy_name':None,
                'content':review['content'],'estimated_seconds':seconds,
                'quality':{key:review[key] for key in ('passed','issues','checks','requirement_checks','editorial_checks','edits','visual_dependency')},
                'plan':{**plan,'generation_position':plan.get('generation_position',next(i for i,p in enumerate(plans,1) if p['plan_id']==plan['plan_id'])),
                        'normalized':normalized,'retrieval':context,'initial_content':draft['content'],
                        'prompt_hashes':{k:stable_hash(v) for k,v in self.prompts.items()},'planning_history':planning_history}})
            outputs[-1]['quality'].update(duration_within_range=True,duration_target_seconds=target)
            outputs[-1]['quality']['open_requirement_checks']=review.get('open_requirement_checks',[])
            outputs[-1]['quality']['logic_findings']=review.get('logic_findings',[])
            outputs[-1]['quality']['style_suggestions']=clean_style_suggestions(review)
            attempts=review.get('_content_attempts',1)
            outputs[-1]['quality'].update(generation_attempt=attempts,regeneration_count=attempts-1,
                duration_budget=normalized['duration_budget'],batch_diversity_passed=review.get('_batch_diversity_passed',True))
            outputs[-1]['plan']['generation_attempts']=attempt_history
            if review.get('_batch_summary'):outputs[-1]['plan']['generation_summary']=review['_batch_summary']
            if review.get('visual_rewrite'):outputs[-1]['quality']['visual_rewrite']=review['visual_rewrite']
        return outputs

    def build_plans(self,parsed,normalized,context,fits,count):
        # Deprecated: retained for old records/tests, not used by direct writing.
        if not isinstance(parsed,dict) or set(parsed)!={'plans'} or not isinstance(parsed['plans'],list) or len(parsed['plans'])!=count:raise ValueError('创作方案数量或结构不正确。')
        sources={row['source_id']:row for row in context['cases']};plans=[];seen=set()
        for value in parsed['plans']:
            keys={'plan_id','name','creative_angle','structure','hook_direction','differentiation','reference_source_id',
                  'main_focus','story_core','reference_takeaway'}
            if not isinstance(value,dict):raise ValueError('创作方案须为对象。')
            missing=keys-set(value);extra=set(value)-keys-{'reference_source_ids','logic_outline'}
            if missing or extra:
                raise ValueError('创作方案字段不正确：缺少 '+','.join(sorted(missing))+'；多余 '+','.join(sorted(extra)))
            for key in keys-{'structure','reference_source_id','main_focus'}:
                if not isinstance(value[key],str) or not value[key].strip():raise ValueError('创作方案文本不能为空。')
            if value['plan_id'] in seen:raise ValueError('创作方案ID重复。')
            seen.add(value['plan_id'])
            if not isinstance(value['structure'],list) or not value['structure'] or any(not isinstance(v,str) or not v.strip() for v in value['structure']):raise ValueError('方案内容点无效。')
            source_id=value['reference_source_id']
            focus=normalized['writing_contract']['focus_options']
            if (focus and value['main_focus'] not in focus) or (not focus and value['main_focus'] is not None):
                raise ValueError('每篇须从所选表达重点中确定一个主重点；未选择时自主构思并返回null。')
            if sources and source_id not in sources or not sources and source_id is not None:raise ValueError('方案须选择有效的主要参考原文。')
            if normalized['request'].get('reference_source_id') and source_id!=normalized['request']['reference_source_id']:raise ValueError('方案未采用指定原文。')
            plan={**value,'strategy_id':None,'strategy_name':'原文案例创作'}
            if source_id:
                row=sources[source_id]
                plan['reference_fit']=fits[source_id]
                plan['style_reference']={key:row[key] for key in ('source_id','title','content','author')}
                plan['writing_references']=[{'reference_id':source_id,'source_id':source_id,'title':row['title'],
                    'quote':row['content'],'technique':' → '.join(p['function'] for p in row['sequence']),
                    'application':value['creative_angle']}]
            elif context.get('style_cases'):
                row=context['style_cases'][0]
                plan['reference_fit']=fits[row['source_id']]
                plan['style_reference']={**{key:row[key] for key in ('source_id','title','content','author')},'reference_scope':'expression_only'}
                plan['writing_references']=[{'reference_id':row['source_id'],'source_id':row['source_id'],
                    'title':row['title'],'quote':row['content'],'technique':'仅借口吻、短句、转述和收尾',
                    'reference_scope':'expression_only','application':'人物和事件按用户要求自主构思'}]
            if normalized['field_catalog'].get('material_schema'):
                pool={r['source_id']:r for r in [*context['cases'],*context.get('style_cases',[])]}
                ids=value.get('reference_source_ids',[])
                if not isinstance(ids,list) or any(not isinstance(s,str) or s not in pool for s in ids) or len(set(ids))!=len(ids) or len(ids)>5:
                    raise ValueError('多篇参考须来自本次召回且不重复，最多5篇。')
                ids=list(dict.fromkeys(([source_id] if source_id else [])+ids))[:5]
                # Fill a sparse model selection with available originals, never invented cases.
                for sid in pool:
                    if len(ids)>=min(3,len(pool)):break
                    if sid not in ids:ids.append(sid)
                plan['reference_source_ids']=ids
                plan['reference_sources']=[{**{k:pool[sid][k] for k in ('source_id','title','content','author')},
                    'reference_fit':fits[sid],'expression_spans':pool[sid].get('expression_spans',[])} for sid in ids]
                plan['writing_references']=[{'reference_id':r['source_id'],'source_id':r['source_id'],'title':r['title'],
                    'quote':r['content'],'reference_scope':r['reference_fit']['reference_scope'],
                    'technique':'综合借鉴故事推进、口语、节奏和反馈；具体服饰不照搬','application':value['reference_takeaway']} for r in plan['reference_sources']]
            plans.append(plan)
        return plans

    def prepare_story_plans(self,normalized,context,fits,prior,count,reference):
        # Deprecated: the live generation path no longer calls this gate.
        from app.creation.story_planning import prepare_story_plans
        return prepare_story_plans(self,normalized,context,fits,prior,count,reference)

    def generate_with_feedback(self,normalized,plans):
        from app.creation.draft_batch import generate_with_feedback
        return generate_with_feedback(self,normalized,plans)

    @staticmethod
    def validate_visual(review):
        value=review.get('visual_dependency')
        if not isinstance(value,dict) or set(value)!={'level','reason','evidence'} or value['level'] not in ('低','中','高'):
            raise ValueError('成稿缺少有效的画面依赖评估。')
        if not isinstance(value['reason'],str) or not value['reason'].strip() or not isinstance(value['evidence'],list):
            raise ValueError('画面依赖评估说明不完整。')
        if any(not isinstance(s,str) or not s.strip() or s not in review['content'] for s in value['evidence']) or value['level']!='低' and not value['evidence']:
            raise ValueError('画面依赖依据须摘录最终正文。')
        return value

    def review_final(self,normalized,plans,drafts,plan_id):
        review=quality_review(self.llm,self.prompts['quality'],normalized,plans,drafts,review_plan_ids=[plan_id])[0]
        visual=self.validate_visual(review)
        if visual['level']!='低':
            # One blocking/streamed rewrite, never polling or an unbounded retry.
            brief={**normalized,'visual_rewrite':visual}
            rewritten=[{'plan_id':d['plan_id'],'content':review['content']} if d['plan_id']==plan_id else d for d in drafts]
            previous=review
            review=quality_review(self.llm,self.prompts['quality'],brief,plans,rewritten,review_plan_ids=[plan_id])[0]
            self._require_quality(review,normalized,previous['content'])
            review['visual_rewrite']={'previous_assessment':visual,'previous_content':previous['content'],'edits':review['edits']}
            # Edits audited against the intermediate draft are kept separately.
            original=next(d['content'] for d in drafts if d['plan_id']==plan_id)
            review['edits']=[] if original==review['content'] else [{'before':original,'after':review['content'],'reason':'保留人物生活情节，消除具体服饰及指定画面依赖'}]
        if self.validate_visual(review)['level']!='低':
            raise ValueError('改写后仍依赖具体服饰或指定画面，未保存为成稿，请重试。')
        return review

    @staticmethod
    def _require_quality(review,normalized,initial_content):
        AudienceCreative.validate_visual(review)
        checks=review.get('checks',{})
        if set(checks)!={'facts','delivery'} or not review['passed'] or review['issues'] or not all(c.get('passed') and not c.get('issues') for c in checks.values()):raise ValueError('成稿尚未满足创作要求，请重试。')
        conditions={item['id']:item for item in normalized['writing_contract']['conditions']}
        coverage=review.get('requirement_checks')
        if not isinstance(coverage,list):raise ValueError('审稿未逐项核对用户条件。')
        seen=set()
        for item in coverage:
            if not isinstance(item,dict) or set(item)!={'id','passed','evidence'} or not isinstance(item['id'],str) or item['id'] not in conditions or item['id'] in seen:
                raise ValueError('审稿条件记录不完整或重复。')
            if item['passed'] is not True or not isinstance(item['evidence'],str) or not item['evidence'].strip() or item['evidence'] not in review['content']:
                raise ValueError('成稿未提供有效的条件落实依据：'+conditions[item['id']]['field_name'])
            seen.add(item['id'])
        if seen!=set(conditions):raise ValueError('审稿遗漏了用户选择的条件。')
        editorial=review.get('editorial_checks')
        if not isinstance(editorial,dict) or set(editorial)!={'narration','focus','reference','batch'}:raise ValueError('审稿未核对叙述逻辑、重点、原文表达与整批差异。')
        for item in editorial.values():
            if not isinstance(item,dict) or set(item)!={'passed','reason'} or item['passed'] is not True or not isinstance(item['reason'],str) or not item['reason'].strip():
                raise ValueError('成稿表达检查尚未通过。')
        edits=review.get('edits')
        if not isinstance(edits,list):raise ValueError('审稿缺少修改记录。')
        for edit in edits:
            if not isinstance(edit,dict) or set(edit)!={'before','after','reason'} or any(not isinstance(v,str) for v in edit.values()) or not edit['before'].strip() or edit['before'] not in initial_content or (edit['after'] and edit['after'] not in review['content']) or not edit['reason'].strip():
                raise ValueError('审稿修改记录与初稿或成稿不一致。')

    def revise(self,brief,target,instruction,messages):
        from app.creation.revision_control import segments, edit_scope, apply_patches, update_memory
        context=copy.deepcopy(target.get('editing_context') or {'base_brief':brief,'persistent_requirements':[],'recent_rounds':[]})
        original=target['content'];decision=call_json(self.llm,self.prompts['edit_scope'],{
            'instruction':instruction,'current_text':original,'sentences':segments(original),
            'context':context,'field_dictionary':self.active_catalog()['fields']},3500)
        scope=edit_scope(instruction,original,decision)
        memory=update_memory(context['persistent_requirements'],instruction,decision.get('memory_updates',[]))
        base=copy.deepcopy(context.get('base_brief') or brief)
        updates=decision.get('brief_updates',{})
        if not isinstance(updates,dict) or set(updates)-{'directions','content_type','duration_seconds','extra_requirements'}:raise ValueError('本篇创作要求更新字段无效。')
        for key,value in updates.items():
            if key=='directions':
                if not isinstance(value,dict):raise ValueError('本篇创作条件更新须为对象。')
                base[key]={**base.get(key,{}),**value}
            else:base[key]=value
        base=self.validate_config(base)
        effective=copy.deepcopy(base)
        effective['extra_requirements']='\n'.join(filter(None,[effective.get('extra_requirements',''),
            '本篇持续要求：'+'；'.join(m['text'] for m in memory) if memory else '']))
        normalized=self.parse_brief(effective,ensure_learned=True)
        # A revision keeps the original learning snapshot, excluding newly invalidated evidence.
        from app.creation.knowledge_learning_service import filter_snapshot
        normalized['corpus_learning']=filter_snapshot(target.get('corpus_learning'),self.catalog.knowledge(normalized['field_catalog']))
        target={**target,'corpus_learning':normalized['corpus_learning']}
        if normalized['conflicts']:raise ValueError('请调整冲突的创作条件。')
        editing={**context,'base_brief':base,'persistent_requirements':memory,'instruction':instruction,'scope':scope}
        if hasattr(self.llm,'note'):self.llm.note('edit_scope',{'message':'本次仅修改：'+scope['label'],'scope':scope,'persistent_requirements':memory})
        history=[];plan={'plan_id':'revision','style_reference':target.get('style_reference'),'reference_sources':target.get('reference_sources',[])}
        for attempt in range(1,4):
            problems=[];candidate=None;changes=[];review=None
            try:
                proposal=call_json(self.llm,self.prompts['revise'],{'brief':normalized,'target_draft':target,
                    'instruction':instruction,'editing_context':editing,'editable_ranges':scope['ranges'],
                    'revision_feedback':copy.deepcopy(history)},4500)
                candidate,changes=apply_patches(original,scope,proposal)
                parsed=call_json(self.llm,self.prompts['revision_quality'],{'brief':normalized,'plans':[plan],
                    'drafts':[{'plan_id':'revision','content':candidate}],'review_plan_ids':['revision'],
                    'editing_context':editing,'original_content':original,'changes':changes},7000)
                values=parsed.get('drafts') if isinstance(parsed,dict) else None
                if not isinstance(values,list) or len(values)!=1 or not isinstance(values[0],dict) or values[0].get('plan_id')!='revision':
                    raise ValueError('精修质检结果格式不正确。')
                review=values[0]
                if review.get('content')!=candidate:problems.append('质检越过只读约束改写了正文；只能提出问题，由局部替换阶段修正。')
                problems.extend(quality_problems(review,normalized,candidate))
                if review.get('edits'):problems.append('精修质检不能自行改稿，edits必须为空；请将修改建议列为问题。')
            except (ValueError,RuntimeError) as error:problems.append(str(error))
            history.append({'attempt':attempt,'problems':problems,'candidate':candidate,'review':review})
            if not problems:
                review['passed']=True
                summary=('调整'+scope['label']+'；范围外正文逐字保留') if scope['label']!='全文' else '按要求调整全文'
                if not changes:summary='正文保持原样；已更新本篇修改上下文'
                quality={k:review[k] for k in ('passed','issues','checks','requirement_checks','editorial_checks','edits','visual_dependency')}
                quality['open_requirement_checks']=review.get('open_requirement_checks',[])
                quality['logic_findings']=review.get('logic_findings',[])
                quality['style_suggestions']=clean_style_suggestions(review)
                quality.update(duration_within_range=True,duration_target_seconds=base['duration_seconds'],
                    revision_attempt=attempt,revision_history=history,revision_context={
                        'base_brief':base,'persistent_requirements':memory,'scope':scope['label'],
                        'changes':changes,'summary':summary,'source_version_id':target.get('version_id')})
                return {'content':candidate,'quality':quality,'summary':summary}
            if hasattr(self.llm,'note'):self.llm.note('revision_retry' if attempt<3 else 'revision_exhausted',{
                'message':f'精修发现{len(problems)}项问题'+(f'，在原范围内重新修改（第{attempt}/2次）' if attempt<3 else '，已达到2次修改上限'),
                'problems':[{'plan_id':'精修','message':p} for p in problems],'history':copy.deepcopy(history)})
        raise ValueError('精修在原范围内重试2次仍未通过：'+'；'.join(history[-1]['problems']))
