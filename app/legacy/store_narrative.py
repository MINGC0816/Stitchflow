"""The user-defined store narrative dictionary and its extraction contract."""
from app.paths import PROMPTS_DIR
import copy
from pathlib import Path

MODE = 'store_narrative'
PROMPT = PROMPTS_DIR / 'store_narrative_v1.md'


def field(identifier, name, kind, values=(), **metadata):
    return {'id': identifier, 'name': name, 'type': kind, 'values': list(values),
            'subcategories': [], **metadata}


FIELDS = [
    {'key': 'customer_profile', 'name': '内容与顾客画像', 'dimensions': [
        field('content_type', '内容类型', 'single', ['顾客故事','成交分享','产品种草','试穿体验','穿搭分享','门店日常','口碑反馈','其他']),
        field('customer_identity', '顾客身份', 'single', ['教师','医护人员','公务员/事业单位','企业白领','企业管理者','个体经营者','自由职业者','宝妈','学生','退休人士','其他','未提及']),
        field('purchase_scene', '购买场景', 'multi', ['日常通勤','商务办公','正式场合','约会聚会','日常休闲','旅游度假','换季添衣','衣橱升级','特殊活动','随意逛店','未提及']),
        field('visit_source', '到店来源', 'single', ['路过发现','短视频种草','直播间种草','小红书种草','朋友圈/社群','熟人推荐','老客复购','主动搜索','其他','未提及']),
    ]},
    {'key': 'story_conflict', 'name': '痛点与故事冲突', 'dimensions': [
        field('shopping_channel', '原有购物渠道', 'multi', ['商场专柜','品牌门店','普通服装店','线上电商','直播间','其他','未提及']),
        field('purchase_pain', '购买痛点', 'multi', ['价格太高','版型不合适','面料质感差','款式普通','容易撞款','缺少高级感','不会搭配','选择困难','尺码不合适','缺少适合场合的衣服','无明显痛点']),
        field('turning_point', '关键转折点', 'single', ['偶然发现','试穿上身','店员搭配','价格对比','品质对比','朋友推荐','看到实物','其他','无明显转折']),
        field('core_contrast', '核心反差', 'single', ['价格反差','品质反差','版型反差','审美反差','购买数量反差','预期反差','无明显反差']),
    ]},
    {'key': 'product_value', 'name': '产品价值与成交结果', 'dimensions': [
        field('product_categories', '产品品类', 'multi', ['外套','西装','衬衫','针织衫','T恤','裤装','半身裙','连衣裙','套装','多品类','未提及']),
        field('product_benefits', '产品卖点', 'multi', ['面料质感','版型剪裁','显瘦修身','设计独特','颜色高级','舒适好穿','百搭实用','显气质','高级感','性价比','搭配专业','服务体验','门店氛围']),
        field('customer_emotion', '顾客情绪变化', 'single', ['失望到惊喜','犹豫到认可','好奇到满意','无期待到惊艳','满意到更加认可','始终满意','无明显变化']),
        field('transaction_result', '成交结果', 'single', ['单件成交','多件成交','整套成交','大单成交','预订留货','未成交','未提及']),
        field('trust_proof', '信任证明', 'multi', ['主动好评','当场购买','多件购买','推荐朋友','再次复购','主动分享','价格对比','专业身份背书','无明显证明']),
    ]},
    {'key': 'copy_expression', 'name': '文案表现方式', 'dimensions': [
        field('story_opening', '开头方式', 'single', ['顾客身份','购买需求','购物痛点','成交结果','顾客评价','意外发现','悬念反转']),
        field('story_structure', '叙事结构', 'single', ['痛点解决型','低预期反转型','对比认可型','试穿惊喜型','种草到店型','老客复购型','意外成交型','日常记录型']),
        field('story_language', '语言风格', 'single', ['真实纪实','亲切口语','情绪走心','高级克制','轻松幽默','直接种草']),
        field('story_ending', '结尾方式', 'single', ['品质价值升华','信任情感升华','性价比强调','产品卖点总结','顾客反馈','到店引导','自然结束']),
    ]},
    {'key': 'source_data', 'name': '原始资料', 'dimensions': [
        field('source_video_id', '视频ID', 'text', source='video_id', nullable=True),
        field('source_copy', '原始文案', 'text', source='content'),
        field('transaction_quantity', '成交件数', 'number', nullable=True),
    ]},
]


def default_fields():
    return copy.deepcopy(FIELDS)


def seed(store, source):
    """Only reuse definitions that still mean the same thing in this template."""
    from app.analysis.analysis_content import DEFAULT_FUNCTIONS
    reusable_names = {row[1] for row in DEFAULT_FUNCTIONS}
    functions = [row for row in source.content_functions.list()['items'] if row['name'] in reusable_names]
    with store.connect() as db:
        db.execute('DELETE FROM analysis_relation_types')
        db.execute('DELETE FROM analysis_content_functions')
        db.executemany('INSERT INTO analysis_content_functions VALUES (?,?,?,?)',
                       [(row['id'],row['category'],row['name'],row['criteria']) for row in functions])


def validate_result(parsed, document, prompt):
    from app.analysis.analysis_fields import validate_group_fields
    from app.analysis.analysis_content import validate_content_sequence
    from app.analysis.analysis_engine import _source_platform
    errors = []
    expected = {'sample','managed_fields','knowledge_relations','content_sequence','extraction_meta'}
    if not isinstance(parsed, dict) or set(parsed) != expected:
        return ['门店叙事结果必须包含 sample、managed_fields、knowledge_relations、content_sequence、extraction_meta']
    if parsed['sample'] != {'sample_id':document['document_id'], 'schema_version':'2.5',
                           'source_platform':_source_platform(document)}:
        errors.append('样本 ID、版本或来源平台与输入不一致')
    selected = parsed['managed_fields']
    groups = prompt['fields']
    if not isinstance(selected,dict) or set(selected) != {group['key'] for group in groups}:
        return errors + ['叙事字段分类须与当前模板完全一致']
    for group in groups:
        values = selected[group['key']]
        if not isinstance(values,dict):
            errors.append(group['name'] + '必须是对象')
            continue
        # The original text and video identity come from storage, so the model
        # neither spends output tokens copying them nor becomes their authority.
        for dimension in group['dimensions']:
            if dimension.get('source'):
                values[dimension['name']] = document.get(dimension['source'])
        if set(values) != {dimension['name'] for dimension in group['dimensions']}:
            errors.append(group['name'] + '须包含所有配置字段')
        errors.extend(validate_group_fields(values,group))
    records = parsed['extraction_meta']
    if not isinstance(records,dict) or set(records) != {'evidence_records'} or not isinstance(records['evidence_records'],list):
        errors.append('提取依据须为 evidence_records 数组')
        records = []
    else:
        records = records['evidence_records']
        for record in records:
            if (not isinstance(record,dict) or set(record) != {'field_path','evidence'} or
                    not isinstance(record.get('field_path'),str) or not isinstance(record.get('evidence'),str) or
                    not record['evidence'] or record['evidence'] not in document['content']):
                errors.append('字段依据须逐字引用连续原文')
    for group in groups:
        for dimension in group['dimensions']:
            if dimension.get('type','multi') != 'number':
                continue
            quantity = selected[group['key']].get(dimension['name']) if isinstance(selected[group['key']],dict) else None
            path = f'managed_fields.{group["key"]}.{dimension["name"]}'
            if quantity is not None and not any(isinstance(row,dict) and row.get('field_path')==path for row in records):
                errors.append('成交件数为数字时须提供原文依据')
    if prompt['content_functions']:
        errors.extend(validate_content_sequence(parsed['content_sequence'], prompt['content_functions'], document['content']))
    elif parsed['content_sequence'] != []:
        errors.append('当前未配置内容功能，内容序列须为空数组')
    errors.extend(validate_relations(parsed['knowledge_relations'], selected, prompt, document['content']))
    return errors


def validate_relations(relations, selected, prompt, original):
    if not isinstance(relations,list):
        return ['知识关联须为数组']
    errors = []
    definitions = {item['code']:item for item in prompt['relation_types']}
    for item in relations:
        if not isinstance(item,dict) or set(item) != {'type_code','source','target','evidence'}:
            errors.append('叙事关联格式不正确')
            continue
        definition = definitions.get(item['type_code']) if isinstance(item['type_code'],str) else None
        if definition is None:
            errors.append('不得使用当前模板未配置的关联类型')
            continue
        if not isinstance(item['evidence'],str) or not item['evidence'] or item['evidence'] not in original:
            errors.append('关联须逐字引用原文依据')
        for side in ('source','target'):
            scope = definition[side]
            endpoint = item[side]
            if not isinstance(endpoint,dict) or set(endpoint) != {'subcategory','value'}:
                errors.append('关联端点格式不正确')
                continue
            value = selected.get(scope['group_key'],{}).get(scope['dimension'])
            if isinstance(value,dict):
                category = endpoint['subcategory']
                if not isinstance(category,str) or (scope['subcategories'] and category not in scope['subcategories']):
                    errors.append('关联子类不符合配置范围')
                    continue
                value = value.get(category,[])
            elif endpoint['subcategory'] is not None:
                errors.append('直接枚举的关联子类须为空')
            values = value if isinstance(value,list) else [value]
            if endpoint['value'] is None or endpoint['value'] not in values:
                errors.append('关联须引用已提取的字段值')
    return errors
