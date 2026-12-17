"""[DEPRECATED / 已废弃] 旧版模板内策略卡生命周期服务。

策略库业务暂时废弃，代码及历史数据保留。server.py 和 analysis_templates.py
仍初始化本服务；共享策略库另见 content_strategy.py。本标注不改变运行行为。
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from app.legacy.strategy_taxonomy import L1_STRATEGIES

from app.analysis.analysis_store import stable_hash
from app.legacy.strategy_engine import StrategyValidationError, induce, match, merge, normalize_card, read_prompt, reinduce


class StrategyService:
    PROMPT_FILES = {
        'induction': 'strategy_induction_v1.md',
        'match': 'strategy_match_v1.md',
        'merge': 'strategy_merge_v1.md',
        'reinduction': 'strategy_reinduction_v1.md',
    }

    def __init__(self, store, llm, prompt_dir: Path, executor=None):
        self.store, self.llm, self.executor = store, llm, executor
        self.prompts = {key: read_prompt(Path(prompt_dir) / name)
                        for key, name in self.PROMPT_FILES.items()}
        self.store.register_prompts(self.prompts)

    def _config_hash(self):
        config = self.llm.get(include_key=True)
        if not config.get('api_key'):
            raise ValueError('尚未配置大模型 API Key。')
        return config, stable_hash({key: config[key] for key in
            ('base_url','model','temperature','max_tokens','timeout_seconds')})

    def queue_initialize(self, *, force=False, submit=True):
        analyses = self.store.analysis_rows()
        if not analyses: raise ValueError('没有可用于归纳的有效文案分析。')
        _, config_hash = self._config_hash()
        batch_hash = stable_hash({'documents': [(x['document_id'],x['analysis_id']) for x in analyses],
            'prompts': {key:value['hash'] for key,value in self.prompts.items()},
            'config': config_hash})
        queued = self.store.create_task('rebuild' if force else 'initialize',batch_hash=batch_hash,
            input_data={'document_ids':[x['document_id'] for x in analyses]},force=force)
        if queued.get('queued') and submit:
            if not self.executor: raise RuntimeError('策略任务执行器未启动。')
            self.executor.submit(self.run_task,queued['task_id'])
        return queued

    def on_analysis_completed(self, analysis_id, *, submit=True):
        rows=[x for x in self.store.analysis_rows() if x['analysis_id']==analysis_id]
        if not rows:return {'queued':False,'reason':'analysis_not_current'}
        _,config_hash=self._config_hash()
        batch_hash=stable_hash({'analysis_id':analysis_id,'prompt':self.prompts['match']['hash'],'config':config_hash})
        queued=self.store.create_task('match',batch_hash=batch_hash,analysis_id=analysis_id,
            input_data={'document_id':rows[0]['document_id']})
        if queued.get('queued') and submit:
            if not self.executor:raise RuntimeError('策略任务执行器未启动。')
            self.executor.submit(self.run_task,queued['task_id'])
        return queued

    def record_enqueue_failure(self,analysis_id,error):
        self.store.log_operation('auto_match_enqueue_failed',detail={
            'analysis_id':analysis_id,'error':str(error).splitlines()[0][:800]})

    def queue_reinduction(self,strategy_id,*,submit=True,force=True):
        card=self.store.card(strategy_id)
        if not card:raise LookupError('策略卡不存在。')
        source_ids=[x['document_id'] for x in card['sources']]
        batch_hash=stable_hash({'strategy_id':strategy_id,'version':card['version'],
            'sources':source_ids,'prompt':self.prompts['reinduction']['hash']})
        queued=self.store.create_task('reinduction',batch_hash=batch_hash,strategy_id=strategy_id,
            input_data={'document_ids':source_ids},force=force)
        if queued.get('queued') and submit:
            if not self.executor:raise RuntimeError('策略任务执行器未启动。')
            self.executor.submit(self.run_task,queued['task_id'])
        return queued

    def delete_document(self,document_id,*,submit=True,keep_document=False):
        if not self.store.analysis_rows([document_id]):raise LookupError('文案不存在或已删除。')
        affected=self.store.unlink_document(document_id, keep_document=keep_document)
        tasks=[]
        for strategy_id,state in affected.items():
            if state['support_count']>=2:
                tasks.append(self.queue_reinduction(strategy_id,submit=submit))
        return {'document_id':document_id,'affected':affected,'reinduction_tasks':tasks}

    def update_card(self,strategy_id,payload):
        existing=self.store.card(strategy_id)
        if not existing:raise LookupError('策略卡不存在。')
        merged={key:payload.get(key,existing.get(key)) for key in
                ('strategy_name','primary_strategy','applicable_categories','applicable_audiences',
                 'applicable_needs','creative_logic','structure','hook_patterns','writing_guidelines')}
        merged['source_sample_ids']=[x['document_id'] for x in existing['sources']]
        merged['templates']=existing.get('templates',[])
        card,errors=normalize_card(merged,set(merged['source_sample_ids']),require_templates=False)
        if errors:raise ValueError('；'.join(errors[:10]))
        card.pop('source_sample_ids',None)
        return self.store.update_card(strategy_id,card)

    def run_task(self,task_id):
        task=self.store.task(task_id)
        if not task:raise ValueError('策略任务不存在。')
        if task['status'] not in ('queued','interrupted'):
            return {'task_id':task_id,'status':task['status']}
        prompt_key={'initialize':'induction','rebuild':'induction','match':'match',
                    'reinduction':'reinduction'}[task['task_type']]
        self.store.set_task(task_id,'running','正在读取大模型配置',
            prompt_hash=self.prompts[prompt_key]['hash'])
        try:
            _,config_hash=self._config_hash()
            self.store.set_task(task_id,'running','正在处理策略卡',config_hash=config_hash)
            data=json.loads(task['input_json'] or '{}')
            if task['task_type'] in ('initialize','rebuild'):
                result,raw=self._run_build(data.get('document_ids',[]),rebuild=task['task_type']=='rebuild')
            elif task['task_type']=='match':
                result,raw=self._run_match(task['analysis_id'],data.get('document_id'))
            else:
                result,raw=self._run_reinduction(task['strategy_id'])
            self.store.set_task(task_id,'done','策略任务完成',result=result,raw_response=raw)
            return {'task_id':task_id,'status':'done',**result}
        except StrategyValidationError as error:
            self.store.set_task(task_id,'failed','策略 JSON 校验失败',error=error,
                                raw_response=error.raw_response,result={'validation_errors':error.errors})
            return {'task_id':task_id,'status':'failed','error':str(error)}
        except Exception as error:
            message=str(error).splitlines()[0][:800]
            self.store.set_task(task_id,'failed','策略任务失败',error=message)
            return {'task_id':task_id,'status':'failed','error':message}

    def _run_build(self,document_ids,rebuild=False):
        analyses=self.store.analysis_rows(document_ids)
        groups=defaultdict(list)
        for row in analyses:
            primary=row['result'].get('copywriting',{}).get('primary_strategy') or '其他'
            groups[primary if primary in L1_STRATEGIES else '其他'].append(row)
        candidates=[]; raws=[]
        for rows in groups.values():
            for offset in range(0,len(rows),8):
                outcome=induce(self.llm,self.prompts['induction'],rows[offset:offset+8])
                candidates.extend(outcome['cards']);raws.append(outcome['raw_response'])
        final=[]
        by_primary=defaultdict(list)
        for card in candidates:by_primary[card['primary_strategy']].append(card)
        for cards in by_primary.values():
            if len(cards)>1:
                outcome=merge(self.llm,self.prompts['merge'],cards)
                final.extend(outcome['cards']);raws.append(outcome['raw_response'])
            else:final.extend(cards)
        existing=self.store.list_cards(page=1,page_size=50)['items']
        touched=[];used_existing=set()
        for card in final:
            source_ids=card.pop('source_sample_ids')
            templates=card.pop('templates')
            best=None;best_score=0
            for old in existing:
                if old['strategy_id'] in used_existing:continue
                if old['manual_locked'] or old['status'] in ('disabled','archived'):continue
                if old['primary_strategy']!=card['primary_strategy']:continue
                detail=self.store.card(old['strategy_id'],include_versions=False)
                old_sources={x['document_id'] for x in detail['sources']}
                score=len(old_sources&set(source_ids))
                if score>best_score:best,best_score=old,score
            saved=self.store.save_card(card,source_ids,strategy_id=best['strategy_id'] if best else None,
                reason='策略库重建' if rebuild else '策略库初始化',replace_sources=bool(best))
            for template in templates:
                template['source_sample_ids']=[x for x in template.get('source_sample_ids',source_ids) if x in source_ids]
                if not template['source_sample_ids']:template['source_sample_ids']=source_ids
            self.store.replace_templates(saved['strategy_id'],templates)
            if best:used_existing.add(best['strategy_id'])
            touched.append(saved['strategy_id'])
        return {'strategy_count':len(touched),'strategy_ids':touched,
                'source_count':len(analyses)},'\n\n'.join(raws)

    def _run_match(self,analysis_id,document_id):
        rows=self.store.analysis_rows([document_id]); analysis=rows[0] if rows else None
        if not analysis or analysis['analysis_id']!=analysis_id:raise ValueError('分析结果已过期或文案已删除。')
        candidates=self.store.shortlist(analysis)
        if not candidates:
            return self._candidate_or_promote(analysis,'没有可用策略卡')
        outcome=match(self.llm,self.prompts['match'],analysis,candidates)
        matched=[x for x in outcome['matches'] if x['matched'] and x['confidence']>=0.65]
        for item in matched:
            self.store.link(item['strategy_id'],document_id,analysis_id,
                            confidence=item['confidence'],reason=item['reason'])
        if matched:
            return ({'matched_strategy_ids':[x['strategy_id'] for x in matched],
                     'candidate':False},outcome['raw_response'])
        result,raw=self._candidate_or_promote(analysis,'LLM 判断不属于已有策略')
        return result,outcome['raw_response']+'\n\n'+raw

    def _candidate_or_promote(self,analysis,reason):
        candidate=self.store.add_candidate(analysis,reason)
        pool=self.store.candidate_pool(candidate['primary_strategy'])
        if not pool:return {'matched_strategy_ids':[],'candidate':True},''
        rows=self.store.analysis_rows([x['document_id'] for x in pool])
        outcome=induce(self.llm,self.prompts['induction'],rows)
        cards=outcome['cards'];raw=outcome['raw_response']
        if len(cards)>1:
            merged=merge(self.llm,self.prompts['merge'],cards);cards=merged['cards'];raw+='\n\n'+merged['raw_response']
        strategy_ids=[];promoted=set()
        for card in cards:
            sources=card.pop('source_sample_ids')
            templates=card.pop('templates')
            promoted.update(sources)
            saved=self.store.save_card(card,sources,reason='候选池归纳新策略')
            for template in templates:
                template['source_sample_ids']=[x for x in template.get('source_sample_ids',sources) if x in sources]
                if not template['source_sample_ids']:template['source_sample_ids']=sources
            self.store.replace_templates(saved['strategy_id'],templates)
            strategy_ids.append(saved['strategy_id'])
        self.store.promote_candidates(list(promoted))
        return {'matched_strategy_ids':strategy_ids,'candidate':False,'promoted_from_pool':True},raw

    def _run_reinduction(self,strategy_id):
        card=self.store.card(strategy_id)
        if not card:raise LookupError('策略卡不存在。')
        if card['manual_locked'] or card['status'] in ('disabled','archived'):
            return {'strategy_id':strategy_id,'status':card['status'],'skipped':'人工维护或已停用'},''
        source_ids=[x['document_id'] for x in card['sources']]
        if not source_ids:
            self.store.set_status(strategy_id,'archived')
            return {'strategy_id':strategy_id,'status':'archived'},''
        if len(source_ids)<2:
            self.store.set_status(strategy_id,'review')
            return {'strategy_id':strategy_id,'status':'review'},''
        analyses=self.store.analysis_rows(source_ids)
        outcome=reinduce(self.llm,self.prompts['reinduction'],card,analyses)
        if outcome['insufficient']:
            self.store.set_status(strategy_id,'review')
            return {'strategy_id':strategy_id,'status':'review','insufficient':True},outcome['raw_response']
        new=outcome['card'];sources=new.pop('source_sample_ids');templates=new.pop('templates')
        saved=self.store.save_card(new,sources,strategy_id=strategy_id,reason='来源变化后局部重新归纳',
                                   replace_sources=True)
        for template in templates:
            template['source_sample_ids']=[x for x in template.get('source_sample_ids',sources) if x in sources]
            if not template['source_sample_ids']:template['source_sample_ids']=sources
        self.store.replace_templates(strategy_id,templates)
        return {'strategy_id':strategy_id,'status':saved['status'],'version':saved['version']},outcome['raw_response']
