"""[DEPRECATED / 已废弃] 旧多模板字段合并与知识汇总，保留供兼容。

当前使用 audience_catalog 的统一词表和按原始视频去重的案例，不再合并多模板。
"""
import json
import re
from app.analysis.analysis_store import stable_hash

MECHANISMS = ['身份代入','痛点共鸣','反差制造','价值对比','成交证明','口碑信任','情绪共鸣','专业背书','直接推荐']
GOALS = ['吸引注意','建立信任','突出品质','突出性价比','突出审美','展示专业','促进到店','促进成交']
NODES = ['顾客身份','购买需求','过往经历','购物痛点','到店契机','现场体验','产品卖点','关键反转','顾客评价','成交结果','后续意愿','价值升华',
         '商品介绍','设计解释','效果展示','搭配示范','对比验证','总结推荐']
MATERIALS = {'customer':'真实顾客经历','transaction':'真实成交信息','review':'真实顾客评价',
             'price':'明确价格信息','comparison':'真实对比依据','experience':'真实体验过程','product':'商品资料','professional':'明确专业背书'}
ALIASES = {'customer_identity':'actual_customer','target_audience':'target_audience','purchase_scene':'scene',
 'wearing_scene':'scene','product_benefits':'selling_point','selling_points':'selling_point',
 'purchase_pain':'pain','core_contrast':'contrast','trust_proof':'trust','story_opening':'opening',
 'opening_hook':'opening','story_structure':'structure','copy_structure':'structure','story_language':'style',
 'language_expression':'style','story_ending':'ending','product_categories':'category','garment_category':'category'}
NAMES = {'content_type':'内容类型','goal':'内容目标','actual_customer':'顾客身份','target_audience':'目标人群',
 'scene':'购买或使用场景','selling_point':'核心卖点','pain':'主打痛点','contrast':'核心反差','trust':'信任证明',
 'opening':'开头方式','structure':'叙事结构','style':'语言风格','ending':'结尾方式','category':'产品品类'}
PINNED = ['goal','content_type','actual_customer','scene','selling_point','style']
EMPTY = {'未提及','未知','未识别','不适用','其他','无明显痛点','无明显转折','无明显反差','无明显变化','无明显证明'}


def terms(value):
    if isinstance(value,dict):
        return list(dict.fromkeys(term for values in value.values() for term in terms(values)))
    if isinstance(value,list):
        return list(dict.fromkeys(term for item in value for term in terms(item)))
    return [value] if isinstance(value,str) and value and value not in EMPTY else []


def model_dictionary(snapshot):
    return {key:([{name:value for name,value in field.items() if name!='choices'} for field in snapshot[key]]
                 if key=='fields' else snapshot[key]) for key in ('fields','mechanisms','nodes','materials')}


def semantics(dimension):
    fallback=dimension['id'] if re.match(r'^[A-Za-z]',dimension['id']) else 'field_'+dimension['id']
    key = dimension.get('semantic_key') or ALIASES.get(dimension['id'],fallback)
    role = dimension.get('business_role') or ('format' if key in ('opening','structure','style','ending','video_format','camera_design','video_pacing') else 'fact')
    uses = dimension.get('uses',['analysis','recall','creation'])
    return key,role,uses


class ContentCatalog:
    def __init__(self, registry):
        self.registry = registry

    def snapshot(self):
        fields = {'goal':{'key':'goal','name':'内容目标','role':'direction','values':GOALS.copy(),'choices':[], 'uses':['creation','recall']},
                  'content_type':{'key':'content_type','name':'内容类型','role':'direction','values':[], 'choices':[], 'uses':['creation','recall']}}
        templates = self.registry.list()['items']
        for template in templates:
            context = self.registry.context(template['template_id'])
            groups = context.analysis_store.managed_fields()['groups']
            for group in groups:
                for dimension in group['dimensions']:
                    if dimension.get('source') or dimension.get('type') in ('number','text'):
                        continue
                    key,role,uses = semantics(dimension)
                    entry = fields.setdefault(key,{'key':key,'name':NAMES.get(key,dimension['name']),
                        'role':role,'values':[],'choices':[],'uses':[]})
                    entry['uses'] = list(dict.fromkeys([*entry['uses'],*uses]))
                    choices = dimension['subcategories'] or [{'name':None,'values':dimension['values']}]
                    for child in choices:
                        for value in child['values']:
                            if value in EMPTY:continue
                            if value not in entry['values']:
                                entry['values'].append(value)
                                entry['choices'].append({'value':value,'category':child['name'] or group['name']})
            fallback = '商品讲解' if template['analysis_mode']=='product' else template['name']
            if fallback not in fields['content_type']['values']:fields['content_type']['values'].append(fallback)
        for entry in fields.values():
            represented={choice['value'] for choice in entry['choices']}
            entry['choices'].extend({'value':value,'category':'常用选项'} for value in entry['values'] if value not in represented)
        nodes=list(dict.fromkeys([*NODES,*fields.get('step_node',{}).get('values',[])]))
        mechanisms=list(dict.fromkeys([*MECHANISMS,*fields.get('strategy_mechanism',{}).get('values',[])]))
        data = {'fields':list(fields.values()),'mechanisms':mechanisms,'nodes':nodes,'materials':MATERIALS,'pinned':PINNED}
        data['revision'] = stable_hash(data)
        return data

    def knowledge(self):
        rows = []
        for template in self.registry.list()['items']:
            context = self.registry.context(template['template_id'])
            store = context.analysis_store
            with store.connect() as db:
                entries = [dict(row) for row in db.execute('''SELECT d.document_id,d.title,d.content,d.video_id,
                    a.analysis_id,a.result_json,a.prompt_hash,a.content_hash FROM analysis_documents d
                    JOIN document_analyses a ON a.document_id=d.document_id WHERE d.deleted_at IS NULL
                    AND a.content_hash=d.content_hash AND a.analysis_id=(SELECT a2.analysis_id
                    FROM document_analyses a2 WHERE a2.document_id=d.document_id AND a2.content_hash=d.content_hash
                    ORDER BY a2.created_at DESC,a2.rowid DESC LIMIT 1)''')]
            for row in entries:
                result = json.loads(row.pop('result_json'))
                groups = store.prompt(row['prompt_hash']).get('fields',[])
                signals = {}
                for group in groups:
                    selected = [result.get('managed_fields',{}).get(group['key'],{})]
                    if group['key']=='fashion' and result.get('fashion_domain',{}).get('products'):
                        selected = [product.get('fashion_fields',{}) for product in result['fashion_domain']['products']]
                    for dimension in group['dimensions']:
                        key,role,uses = semantics(dimension)
                        if 'recall' not in uses or dimension.get('source'):continue
                        values = terms([item.get(dimension['name']) for item in selected if isinstance(item,dict)])
                        if values:signals[key]=list(dict.fromkeys([*signals.get(key,[]),*values]))
                kind = signals.get('content_type') or ['商品讲解' if template['analysis_mode']=='product' else template['name']]
                identifier = 'K'+stable_hash([template['template_id'],row['document_id']])[:24]
                rows.append({**row,'source_id':identifier,'template_id':template['template_id'],
                    'template_name':template['name'],'content_types':kind,'signals':signals,
                    'sequence':result.get('content_sequence',[]),'revision':stable_hash([row['analysis_id'],row['content_hash']])})
        return rows


def validate_brief(value, catalog, *, draft=False):
    if not isinstance(value,dict) or set(value)-{'product_description','duration_seconds','extra_requirements','directions','content_type'}:
        raise ValueError('创作需求字段不正确。')
    result = {}
    for key,label in [('product_description','创作想法或参考资料'),('extra_requirements','额外要求')]:
        text = value.get(key,'')
        if not isinstance(text,str):raise ValueError(label+'须为文本。')
        result[key]=text.strip()
    duration = value.get('duration_seconds',150)
    if type(duration) is not int or not 1<=duration<=3600:raise ValueError('目标时长须为1～3600的整数秒。')
    result['duration_seconds']=duration
    fields = {field['key']:field for field in catalog['fields']}
    directions = value.get('directions',{})
    if not isinstance(directions,dict):raise ValueError('创作方向须为对象。')
    clean = {}
    for key,values in directions.items():
        if key not in fields or 'creation' not in fields[key]['uses']:raise ValueError('创作字段已移除，请重新选择：'+key)
        if not isinstance(values,list) or any(not isinstance(item,str) or item not in fields[key]['values'] for item in values):
            raise ValueError('创作选项不在当前词表中：'+fields[key]['name'])
        if len(set(values))!=len(values):raise ValueError('创作选项不能重复。')
        if key in ('content_type','actual_customer','opening','ending') and len(values)>1:raise ValueError(fields[key]['name']+'最多选一项。')
        if values:clean[key]=values
    result['directions']=clean
    content_type = value.get('content_type') or next(iter(clean.get('content_type',[])),None)
    if content_type is not None and content_type not in fields['content_type']['values']:raise ValueError('内容类型无效。')
    if content_type and clean.get('content_type') and clean['content_type']!=[content_type]:raise ValueError('内容类型选择冲突。')
    result['content_type']=content_type
    if content_type:result['directions']['content_type']=[content_type]
    return result
