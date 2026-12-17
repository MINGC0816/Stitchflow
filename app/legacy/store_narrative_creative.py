"""[DEPRECATED / 已废弃] 旧版模板内门店叙事创作，保留供兼容和参考。

analysis_templates.py 仍初始化本类；共享创作入口使用 common_creative。
本标注不改变运行行为。
"""
from app.creation.creative_contract import validate_request
from app.creation.creative_engine import create_plans, generate_drafts, quality_review, revise_draft
from app.legacy.creative_service import CreativeService, estimate_speech


RULES = ('\n本次为门店叙事创作，不要求主推商品或具体品类。以 request.product_description 提供的'
         '真实故事、顾客与门店资料为事实来源。参考知识卡只学习叙事组织与表达手法；'
         '禁止将案例中的身份、引语、数量、价格、情绪或成交事实移植到新故事。'
         '缺少事实时不要补造人物、对话、购买或成交。严格落实用户要求的时长及额外要求。')


class StoreNarrativeCreativeService(CreativeService):
    def parse_brief(self, brief, *, catalog=None):
        request = validate_request(brief,catalog or self.active_catalog())
        return {'request':request, 'resolved_category':None, 'preferences':{}, 'product_facts':[],
                'suggested_selling_points':[], 'creation_requirements':[], 'conflicts':[],
                'unmapped_requirements':[], 'forbidden_opening_hook_ids':[]}

    def generate(self, brief, *, count=3, reference=None, instruction=''):
        normalized = self.parse_brief(brief)
        rows = self.strategy_store.analysis_rows(current_only=True)
        rows = [row for row in rows if 'source_data' in row['result'].get('managed_fields',{})]
        material = brief['product_description']+' '+brief.get('extra_requirements','')
        def relevance(row):
            values = row['result']['managed_fields']
            terms = [term for key,group in values.items() if key!='source_data' for value in group.values()
                     for term in (value if isinstance(value,list) else [value])
                     if isinstance(term,str) and term not in ('其他','未提及') and not term.startswith('无明显')]
            return (-sum(term in material for term in set(terms)),row['document_id'])
        rows.sort(key=relevance)
        cases = [{'case_id':row['document_id'], 'title':row['title'],
                  'fields':row['result']['managed_fields'],
                  'content_sequence':row['result']['content_sequence']} for row in rows[:4]]
        sources = {row['case_id'] for row in cases}
        strategies = []
        for card in self.strategy_store.list_cards(page=1,page_size=50,status='active')['items']:
            detail = self.strategy_store.card(card['strategy_id'])
            overlap = sources & {row['document_id'] for row in detail['sources']}
            if overlap:
                strategies.append((len(overlap), {'strategy_id':card['strategy_id'],
                    'strategy_name':card['strategy_name'], 'core_logic':card['creative_logic'],
                    'templates':detail['templates']}))
        strategies.sort(key=lambda pair:(-pair[0],pair[1]['strategy_id']))
        selected = [value for _,value in strategies[:3]]
        if hasattr(self.llm,'note'):
            self.llm.note('retrieval',{'strategies':selected,
                'cases':[{'case_id':case['case_id'],'title':case['title']} for case in cases],
                'retrieval_status':'strategy_selected' if selected else 'knowledge_fallback' if cases else 'material_only'})
        payload = {'brief':normalized,'strategies':selected,'knowledge_cases':cases,
                   'reference_draft':reference,'instruction':instruction}
        plans = create_plans(self.llm,self.prompts['plan']+RULES,payload,count)
        drafts = generate_drafts(self.llm,self.prompts['generate']+RULES,normalized,plans)
        reviewed = quality_review(self.llm,self.prompts['quality']+RULES,normalized,plans,drafts)
        target = brief['duration_seconds']
        outputs = []
        for plan,review in zip(plans,reviewed):
            seconds = estimate_speech(review['content'])
            outputs.append({'name':plan['name'],'strategy_id':plan['strategy_id'],
                'strategy_name':plan['strategy_name'] if plan['strategy_id'] else None,
                'creative_angle':plan['creative_angle'],'content':review['content'],
                'estimated_seconds':seconds,
                'quality':{'passed':review['passed'],'issues':review['issues'],
                           'duration_target_seconds':target,'duration_within_range':target*.65<=seconds<=target*1.35},
                'plan':{**plan,'reference_case_ids':[case['case_id'] for case in cases]}})
        return outputs

    def revise(self, brief, target, instruction, messages):
        return revise_draft(self.llm,self.prompts['revise']+RULES,self.parse_brief(brief),target,instruction,
                            recent_messages=messages)['content']
