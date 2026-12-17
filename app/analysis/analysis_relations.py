"""Editable relation type definitions for the analysis dictionary."""

from __future__ import annotations

import json
import re
import uuid


RELATION_TYPES_PATH = '/api/manage/analysis-relation-types'
RELATION_GROUPS = {
    'fashion_internal': '服饰内部',
    'fashion_shooting': '服饰与拍摄',
    'copy_video': '文案与视频组织',
}
VISUAL_DIMENSIONS = {'video_format', 'camera_design', 'subject_actions', 'shooting_scene', 'video_pacing'}


def scope(dimension_id, *subcategories):
    return {'dimension_id': dimension_id, 'subcategories': list(subcategories)}


# The examples describe a type's permissible scopes. They are not extracted evidence.
DEFAULT_TYPES = (
    ('A01', '腰位与身形修饰', scope('fit_cut', '腰位'),
     scope('selling_points', '身形修饰'), '高腰 → 显腿长'),
    ('A02', '松量与轮廓的身形修饰', scope('fit_cut', '松量与合身度', '裤型', '裙型与整体轮廓'),
     scope('selling_points', '身形修饰'), '宽松 → 遮肚子'),
    ('A03', '设计细节与身形修饰', scope('design_details', '领部设计', '袖肩设计', '腰摆与褶裥'),
     scope('selling_points', '身形修饰'), 'V领 → 修饰肩颈'),
    ('A04', '视觉形态与身形修饰', scope('visual_features', '形态与厚薄观感'),
     scope('selling_points', '身形修饰'), '垂坠感 → 显瘦'),
    ('A05', '比例搭配与身形修饰', scope('styling_experience', '比例与松紧搭配'),
     scope('selling_points', '身形修饰'), '上短下长 → 优化比例'),
    ('A06', '配色与层次搭配的审美效果', scope('styling_experience', '配色搭配', '层次与风格搭配'),
     scope('selling_points', '气质与审美效果'), '同色系搭配 → 显高级'),
    ('A07', '身高体型与身形修饰需求', scope('target_audience', '身高特征', '体型与尺码特征'),
     scope('selling_points', '身形修饰'), '小个子 → 显高'),
    ('A08', '职场场景与穿着需求', scope('wearing_scene', '职场与商务'),
     scope('selling_points', '搭配与穿着价值'), '上班通勤 → 百搭'),
    ('B01', '身形修饰卖点与镜头景别', scope('selling_points', '身形修饰'),
     scope('camera_design', '景别'), '显腿长 → 全身镜头'),
    ('B02', '身形修饰卖点与拍摄视角', scope('selling_points', '身形修饰'),
     scope('camera_design', '拍摄视角'), '遮胯 → 侧面展示'),
    ('B03', '领部或装饰细节与镜头景别', scope('design_details', '领部设计', '装饰与结构'),
     scope('camera_design', '景别'), 'V领 → 局部特写'),
    ('B04', '视觉纹理与镜头景别', scope('visual_features', '表面纹理与质感'),
     scope('camera_design', '景别'), '针织感 → 局部特写'),
    ('B05', '视觉形态与人物姿态', scope('visual_features', '形态与厚薄观感'),
     scope('subject_actions', '身体姿态'), '垂坠感 → 走动'),
    ('B06', '穿着价值与变化对比', scope('selling_points', '搭配与穿着价值'),
     scope('subject_actions', '变化与对比'), '一衣多穿 → 搭配切换'),
    ('B07', '比例搭配与镜头景别', scope('styling_experience', '比例与松紧搭配'),
     scope('camera_design', '景别'), '上短下长 → 全身镜头'),
    ('B08', '腰摆或装饰细节与服饰互动', scope('design_details', '腰摆与褶裥', '装饰与结构'),
     scope('subject_actions', '服饰互动'), '收腰 → 展示腰线'),
    ('B09', '穿着场景与拍摄场景', scope('wearing_scene'),
     scope('shooting_scene'), '上班通勤 → 办公室'),
    ('C01', '身高体型与需求情境开场', scope('target_audience', '身高特征', '体型与尺码特征'),
     scope('opening_hook', '需求与情境切入'), '小个子 → 痛点切入'),
    ('C02', '穿着场景与需求情境开场', scope('wearing_scene'),
     scope('opening_hook', '需求与情境切入'), '上班通勤 → 场景代入'),
    ('C03', '身形修饰卖点与结果对比开场', scope('selling_points', '身形修饰'),
     scope('opening_hook', '结果与对比切入'), '显瘦 → 结果先行'),
    ('C04', '身形修饰卖点与推荐结构', scope('selling_points', '身形修饰'),
     scope('copy_structure', '卖点与推荐型'), '显腿长 → 卖点→效果证明'),
    ('C05', '比例或配色搭配与教学结构', scope('styling_experience', '比例与松紧搭配', '配色搭配'),
     scope('copy_structure', '教学与清单型'), '上短下长 → 穿搭教学→效果总结'),
    ('C06', '视频形式与文案结构', scope('video_format'),
     scope('copy_structure'), '穿搭教学 → 穿搭教学→效果总结'),
    ('C07', '展示对比形式与切换节奏', scope('video_format', '展示与对比'),
     scope('video_pacing', '内容切换节奏'), '穿搭对比 → 前后对比切换'),
    ('C08', '服饰气质与表达语气', scope('fashion_style', '气质风格'),
     scope('language_expression', '语气与情绪'), '优雅 → 克制高级'),
)

EXTENDED_NOTES = {
    'A07': '记录人群关注的身形修饰需求。文案明确表达该需求时适用。',
    'A08': '记录职场场景下明确表达的搭配与穿着需求。',
    'B09': '记录素材中有依据的场景呈现方式。可作为拍摄参考。',
    'C07': '记录特定创作者或账号使用的切换节奏。复用时结合素材和账号定位判断。',
    'C08': '记录特定创作者或账号采用的表达语气。复用时结合素材和账号定位判断。',
}


def _text(value, label, maximum, *, required=False):
    if not isinstance(value, str):
        raise ValueError(f'{label}必须为文本。')
    clean = value.strip()
    if required and not clean:
        raise ValueError(f'请填写{label}。')
    if len(clean) > maximum:
        raise ValueError(f'{label}最多 {maximum} 字。')
    return clean


def _validate_scope(value, dimensions, label):
    if not isinstance(value, dict) or set(value) != {'dimension_id', 'subcategories'}:
        raise ValueError(f'{label}需选择一个维度，可选其中的子分类。')
    dimension_id = value['dimension_id']
    if not isinstance(dimension_id, str) or dimension_id not in dimensions:
        raise ValueError(f'{label}维度不存在，请从字段字典重新选择。')
    dimension = dimensions[dimension_id]
    if dimension.get('type') in ('text','number'):
        raise ValueError(f'{label}须选择枚举字段，原始资料不作为关联端点。')
    available = {child['name'] for child in dimension['subcategories']}
    selected = value['subcategories']
    if not isinstance(selected, list) or any(not isinstance(name, str) or name not in available for name in selected):
        raise ValueError(f'{label}包含不在「{dimension["name"]}」中的子分类。')
    if len(set(selected)) != len(selected):
        raise ValueError(f'{label}的子分类重复。')
    return scope(dimension_id, *selected)


def _validate_type(payload, fields):
    if not isinstance(payload, dict):
        raise ValueError('关联类型格式不正确。')
    code = _text(payload.get('code'), '编号', 20, required=True).upper()
    if not re.fullmatch(r'[A-Z0-9][A-Z0-9_-]{0,19}', code):
        raise ValueError('编号支持英文字母、数字、下划线和连字符，并以字母或数字开头。')
    group = payload.get('group')
    if not isinstance(group, str) or group not in RELATION_GROUPS:
        raise ValueError('请选择关联分类。')
    level = payload.get('level')
    if level not in ('core', 'extended'):
        raise ValueError('请选择核心关联或扩展关联。')
    dimensions = {d['id']: d for g in fields['groups'] for d in g['dimensions']}
    return {
        'code': code, 'name': _text(payload.get('name'), '类型名称', 80, required=True),
        'group': group, 'level': level,
        'source': _validate_scope(payload.get('source'), dimensions, '来源'),
        'target': _validate_scope(payload.get('target'), dimensions, '目标'),
        'example': _text(payload.get('example', ''), '示例', 300),
        'note': _text(payload.get('note', ''), '说明', 500),
    }


def _columns(item):
    return (item['code'], item['name'], item['group'], item['level'],
            json.dumps(item['source'], ensure_ascii=False), json.dumps(item['target'], ensure_ascii=False),
            item['example'], item['note'])


def _relation_item(row):
    item = dict(row)
    item['group'] = item.pop('group_key')
    item['source'] = json.loads(item.pop('source_json'))
    item['target'] = json.loads(item.pop('target_json'))
    return item


def _scope_display(scope, dimensions):
    dimension = dimensions.get(scope['dimension_id'])
    if dimension is None:
        return '字段字典中找不到该维度', True
    children = scope['subcategories']
    if not children:
        return f'{dimension["name"]} · 整个维度', False
    names = {child['name'] for child in dimension['subcategories']}
    alternatives = ' 或 '.join(name if name in names else f'{name}（已移除）' for name in children)
    return f'{dimension["name"]} · {alternatives}', any(name not in names for name in children)


def effective_relation_types(items, field_groups):
    dimensions = {d['id']: (group['key'], d) for group in field_groups for d in group['dimensions']}

    def resolve(endpoint):
        match = dimensions.get(endpoint['dimension_id'])
        if not match:
            return None
        group_key, dimension = match
        names = {child['name'] for child in dimension['subcategories']}
        if any(name not in names for name in endpoint['subcategories']):
            return None
        return {**endpoint, 'group_key': group_key, 'dimension': dimension['name']}

    effective = []
    for item in items:
        source, target = resolve(item['source']), resolve(item['target'])
        if source and target:
            effective.append({**item, 'source': source, 'target': target})
    return effective


def render_relation_instructions(items):
    def quote(value):
        return json.dumps(value, ensure_ascii=False)

    def describe(endpoint):
        group = {'fashion':'服装知识','shooting':'拍摄'}.get(endpoint['group_key'],endpoint['group_key'])
        children = ' 或 '.join(map(quote, endpoint['subcategories'])) or '整个维度'
        return f'{group} / {quote(endpoint["dimension"])}（{children}）'

    lines = ['## 当前知识关联类型']
    if not items:
        lines.append('当前没有可用的关联类型。knowledge_relations 返回空数组。')
    for item in items:
        level = '扩展' if item['level'] == 'extended' else '核心'
        line = (f'- {item["code"]} {quote(item["name"])}（{level}，{RELATION_GROUPS[item["group"]]}）'
                f'，来源 {describe(item["source"])} → 目标 {describe(item["target"])}。')
        if any(item[side]['dimension_id'] in VISUAL_DIMENSIONS for side in ('source', 'target')):
            line += '此类型需要音视频证据。当前仅有文案时留空。'
        if item['example']:
            line += f'范围示例 {quote(item["example"])}。'
        if item['note']:
            line += f'适用说明 {quote(item["note"])}。'
        lines.append(line)
    return '\n'.join(lines)


def validate_knowledge_relations(relations, types, fields, result, original):
    """Check one extracted pair per relationship against the task's dictionary."""
    if not isinstance(relations, list):
        return [], ['knowledge_relations 必须为数组']
    by_code = {item['code']: item for item in types}
    shooting = result['managed_fields']['shooting']
    products = result['fashion_domain']['products']
    category_name = next((dimension['name'] for group in fields for dimension in group['dimensions']
                          if dimension['id'] == 'garment_category'), None)
    valid, errors, seen = [], [], set()
    for index, value in enumerate(relations):
        try:
            relation, identity = _validate_relation(value, by_code, shooting, products, category_name, original)
            if identity in seen:
                raise ValueError('关联重复')
            seen.add(identity)
            valid.append(relation)
        except ValueError as error:
            errors.append(f'knowledge_relations[{index}] {error}')
    return valid, errors


def _validate_relation(value, by_code, shooting, products, category_name, original):
    if not isinstance(value, dict) or set(value) != {'type_code', 'source', 'target', 'product_index', 'evidence'}:
        raise ValueError('需要类型编号、来源、目标、商品索引和证据')
    code = value['type_code']
    relation_type = by_code.get(code) if isinstance(code, str) else None
    if relation_type is None:
        raise ValueError('类型编号未在本次任务配置中启用')
    source, target = relation_type['source'], relation_type['target']
    if source['dimension_id'] in VISUAL_DIMENSIONS or target['dimension_id'] in VISUAL_DIMENSIONS:
        raise ValueError('当前只提供文案，缺少画面或音视频证据')
    evidence = value['evidence']
    if not isinstance(evidence, str) or not evidence.strip() or evidence not in original:
        raise ValueError('证据必须是非空的原文连续片段')
    product_index = value['product_index']
    needs_product = 'fashion' in (source['group_key'], target['group_key'])
    if product_index is None:
        if needs_product:
            raise ValueError('服装关联需要指定所属商品')
        product_fields = {}
    elif type(product_index) is int and 0 <= product_index < len(products):
        product_fields = products[product_index]['fashion_fields']
    else:
        raise ValueError('商品索引无效')

    picked = {'shooting': shooting, 'fashion': product_fields}
    source_tag = _validate_relation_tag(value['source'], source, picked[source['group_key']], '来源')
    target_tag = _validate_relation_tag(value['target'], target, picked[target['group_key']], '目标')
    category = product_fields.get(category_name, [])
    if isinstance(category, dict):
        product_category = next(({'subcategory': name, 'value': terms[0]}
                                 for name, terms in category.items() if terms), None)
    else:
        product_category = {'subcategory': None, 'value': category[0]} if category else None
    identity = (code, product_index, source_tag['subcategory'], source_tag['value'],
                target_tag['subcategory'], target_tag['value'])
    return {
        **value, 'type_name': relation_type['name'], 'level': relation_type['level'],
        'source': source_tag, 'target': target_tag, 'product_category': product_category,
    }, identity


def _validate_relation_tag(tag, endpoint, fields, label):
    if not isinstance(tag, dict) or set(tag) != {'subcategory', 'value'}:
        raise ValueError(f'{label}须包含一个子分类和一个枚举值')
    child, term = tag['subcategory'], tag['value']
    if not isinstance(term, str) or not (child is None or isinstance(child, str)):
        raise ValueError(f'{label}须填写单个枚举，普通维度的子分类填 null')
    if endpoint['subcategories'] and child not in endpoint['subcategories']:
        raise ValueError(f'{label}子分类超出该关联类型的范围')
    selected = fields.get(endpoint['dimension'], [])
    if isinstance(selected, dict):
        allowed = selected.get(child, [])
    else:
        allowed = selected if child is None else []
    if term not in allowed:
        raise ValueError(f'{label}枚举必须已在对应字段和商品中提取')
    return {'dimension': endpoint['dimension'], **tag}


class AnalysisRelationStore:
    def __init__(self, analysis_store):
        self.analysis_store = analysis_store
        self._initialize()

    def _initialize(self):
        with self.analysis_store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='analysis_relation_types'").fetchone():
                return
            db.execute('''CREATE TABLE analysis_relation_types (
                id TEXT PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                group_key TEXT NOT NULL,
                level TEXT NOT NULL,
                source_json TEXT NOT NULL,
                target_json TEXT NOT NULL,
                example TEXT NOT NULL,
                note TEXT NOT NULL
            )''')
            groups = dict(zip('ABC', RELATION_GROUPS))
            for code, name, source, target, example in DEFAULT_TYPES:
                item = {'code': code, 'name': name, 'group': groups[code[0]],
                        'level': 'extended' if code in EXTENDED_NOTES else 'core',
                        'source': source, 'target': target, 'example': example,
                        'note': EXTENDED_NOTES.get(code, '')}
                db.execute('INSERT INTO analysis_relation_types VALUES (?,?,?,?,?,?,?,?,?)',
                           (code.lower(), *_columns(item)))

    @staticmethod
    def items(db):
        return [_relation_item(row) for row in db.execute('SELECT * FROM analysis_relation_types ORDER BY rowid')]

    def list(self):
        with self.analysis_store.connect() as db:
            db.execute('BEGIN')
            fields = self.analysis_store.managed_fields(db)
            items = self.items(db)
        return {'items': items, 'groups': [{'key': key, 'name': name} for key, name in RELATION_GROUPS.items()],
                'fields': fields}

    def list_page(self, page, size, *, category='', keyword=''):
        if category and category not in RELATION_GROUPS:
            raise ValueError('关联分类不存在。')
        with self.analysis_store.connect() as db:
            db.execute('BEGIN')
            fields = self.analysis_store.managed_fields(db)['groups']
            dimensions = {dimension['id']: dimension for group in fields for dimension in group['dimensions']}
            counts = dict(db.execute('SELECT group_key, COUNT(*) FROM analysis_relation_types GROUP BY group_key'))
            groups = [{'key': key, 'name': name, 'count': counts.get(key, 0)}
                      for key, name in RELATION_GROUPS.items()]
            where, args = [], []
            if category:
                where.append('group_key=?')
                args.append(category)
            keyword = keyword.strip()
            if keyword:
                terms = [f'instr(lower({column}), lower(?))' for column in ('code', 'name', 'example', 'note')]
                args.extend([keyword] * len(terms))
                matches = [key for key, dimension in dimensions.items()
                           if keyword.casefold() in dimension['name'].casefold()]
                for column in ('source_json', 'target_json'):
                    terms.append(f"EXISTS (SELECT 1 FROM json_each({column}, '$.subcategories') "
                                 "WHERE instr(lower(value), lower(?)))")
                    args.append(keyword)
                    if matches:
                        slots = ','.join('?' for _ in matches)
                        terms.append(f"json_extract({column}, '$.dimension_id') IN ({slots})")
                        args.extend(matches)
                where.append('(' + ' OR '.join(terms) + ')')
            condition = ' WHERE ' + ' AND '.join(where) if where else ''
            total = db.execute('SELECT COUNT(*) FROM analysis_relation_types' + condition, args).fetchone()[0]
            pages = max(1, (total + size - 1) // size)
            page = min(page, pages)
            items = [_relation_item(row) for row in db.execute('SELECT * FROM analysis_relation_types'
                + condition + ' ORDER BY rowid LIMIT ? OFFSET ?', (*args, size, (page - 1) * size))]
        for item in items:
            item['source_label'], source_broken = _scope_display(item['source'], dimensions)
            item['target_label'], target_broken = _scope_display(item['target'], dimensions)
            item['has_broken_scope'] = source_broken or target_broken
        return {'items': items, 'groups': groups, 'total_all': sum(counts.values()),
                'total': total, 'page': page, 'page_size': size, 'total_pages': pages}

    def save(self, payload, type_id=None):
        with self.analysis_store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if type_id and not db.execute('SELECT 1 FROM analysis_relation_types WHERE id=?', (type_id,)).fetchone():
                raise LookupError('关联类型不存在。')
            item = _validate_type(payload, self.analysis_store.managed_fields(db))
            if db.execute('SELECT 1 FROM analysis_relation_types WHERE code=? AND id!=?',
                          (item['code'], type_id or '')).fetchone():
                raise ValueError(f'关联类型编号「{item["code"]}」已存在。')
            if type_id:
                db.execute('''UPDATE analysis_relation_types SET code=?,name=?,group_key=?,level=?,
                    source_json=?,target_json=?,example=?,note=? WHERE id=?''', (*_columns(item), type_id))
            else:
                type_id = uuid.uuid4().hex
                db.execute('INSERT INTO analysis_relation_types VALUES (?,?,?,?,?,?,?,?,?)',
                           (type_id, *_columns(item)))
        return {'id': type_id, **item}

    def delete(self, type_id):
        with self.analysis_store.connect() as db:
            deleted = db.execute('DELETE FROM analysis_relation_types WHERE id=?', (type_id,)).rowcount
            if not deleted:
                raise LookupError('关联类型不存在。')
        return {'deleted': True}
