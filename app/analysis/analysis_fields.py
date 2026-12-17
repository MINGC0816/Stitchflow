"""Editable analysis vocabulary and its model-facing representation."""

from __future__ import annotations
from app.paths import CONFIG_DIR

import json
import math
import uuid
from pathlib import Path


DEFAULTS_FILE = CONFIG_DIR / 'analysis_fields_defaults.json'
GROUPS = {'shooting': '拍摄', 'fashion': '服装知识'}
FIELDS_PATH = '/api/manage/analysis-fields'
MANAGED_RESULT_VERSION = '2.5'
CONTENT_RESULT_VERSIONS = {'2.3', '2.4', MANAGED_RESULT_VERSION}
RELATION_RESULT_VERSIONS = {'2.2', *CONTENT_RESULT_VERSIONS}
PER_PRODUCT_VERSIONS = {'2.1', *RELATION_RESULT_VERSIONS}
EMPTY_STATUSES = {'未知', '未识别', '不适用'}
COLOR_ROLES = ('主色', '辅色')


class AnalysisFieldsConflict(ValueError):
    """The editor started from a revision that is no longer active."""


def default_fields() -> list[dict]:
    groups = json.loads(DEFAULTS_FILE.read_text(encoding='utf-8'))
    return [
        {**group, 'dimensions': [
            {'values': [], 'subcategories': [], **dimension}
            for dimension in group['dimensions']
        ]}
        for group in groups
    ]


def _name(value, label):
    if not isinstance(value, str):
        raise ValueError(f'{label}必须为文本。')
    value = value.strip()
    if not value or not value.isprintable() or len(value) > 80:
        raise ValueError(f'{label}须为 1～80 字的单行文本。')
    return value


def _values(values, label):
    if not isinstance(values, list):
        raise ValueError(f'「{label}」的枚举值必须为列表。')
    cleaned = [_name(value, f'「{label}」的枚举值') for value in values]
    if EMPTY_STATUSES.intersection(cleaned):
        raise ValueError(f'「{label}」中的未知、未识别和不适用应留空。')
    if len(set(cleaned)) != len(cleaned):
        raise ValueError(f'「{label}」包含重复的枚举值。')
    return cleaned


def validate_fields(groups, current, *, allow_groups=False):
    if not isinstance(groups, list) or not groups or (not allow_groups and len(groups) != len(current)):
        raise ValueError('请保留当前模板的全部字段分类。')
    titles = {group['key']: group['name'] for group in current}
    by_key = {}
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get('key'), str):
            raise ValueError('分类格式不正确。')
        key = group['key']
        if key in by_key or (not allow_groups and (key not in titles or group.get('name') != titles[key])):
            raise ValueError('字段分类为当前模板的固定分类。')
        if allow_groups:
            import re
            if not re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_]{0,79}',key):raise ValueError('分类标识无效。')
            group={**group,'name':_name(group.get('name'),'分类名称')}
        by_key[key] = group
    if allow_groups:
        titles={key:g['name'] for key,g in by_key.items()}
        if len(set(titles.values()))!=len(titles):raise ValueError('分类名称不能重复。')
    known_ids = {group['key']: {dim['id'] for dim in group['dimensions']} for group in current}
    if allow_groups:
        all_ids=set().union(*known_ids.values())
        known_ids={key:all_ids for key in titles}
    result = [
        {'key': key, 'name': title,
         'dimensions': _dimensions(by_key[key].get('dimensions'), known_ids[key], title)}
        for key, title in titles.items()
    ]
    ids=[d['id'] for group in result for d in group['dimensions']]
    if len(ids)!=len(set(ids)):raise ValueError('字段标识不能重复。')
    for group in current:
        fixed = {dim['id']:dim for dim in group['dimensions'] if dim.get('source')}
        saved = {dim['id']:dim for item in result if item['key']==group['key'] for dim in item['dimensions']}
        if any(saved.get(identifier) != dimension for identifier,dimension in fixed.items()):
            raise ValueError('视频ID和原始文案是源记录字段，请保留其名称和类型。')
    return result


def _dimensions(dimensions, known_ids, title):
    if not isinstance(dimensions, list):
        raise ValueError(f'「{title}」的维度必须为列表。')
    cleaned, names, ids = [], set(), set()
    for dimension in dimensions:
        if not isinstance(dimension, dict) or set(dimension) - {'id', 'name', 'values', 'subcategories', 'type', 'nullable', 'source','semantic_key','business_role','uses'}:
            raise ValueError(f'「{title}」的维度格式不正确。')
        name = _name(dimension.get('name'), '维度名称')
        if name in names:
            raise ValueError(f'「{title}」中的维度「{name}」重复。')
        names.add(name)
        dimension_id = dimension.get('id')
        if dimension_id is None:
            dimension_id = uuid.uuid4().hex
        elif not isinstance(dimension_id, str) or dimension_id not in known_ids or dimension_id in ids:
            raise ValueError(f'维度「{name}」的标识无效。')
        ids.add(dimension_id)
        values = _values(dimension.get('values'), name)
        children = _subcategories(dimension.get('subcategories'), name)
        if values and children:
            raise ValueError(f'「{name}」使用子分类时，请将枚举放在对应的子分类中。')
        item = {'id': dimension_id, 'name': name, 'values': values, 'subcategories': children}
        if 'type' in dimension:
            kind = dimension['type']
            if kind not in ('single','multi','text','number'):
                raise ValueError(f'「{name}」的数据类型无效。')
            if kind in ('text','number') and (values or children):
                raise ValueError(f'「{name}」为非枚举字段，不能配置枚举。')
            if kind == 'single' and children:
                raise ValueError(f'「{name}」的单选枚举请直接配置。')
            item['type'] = kind
        if 'nullable' in dimension:
            if type(dimension['nullable']) is not bool:
                raise ValueError('可空标记须为布尔值。')
            item['nullable'] = dimension['nullable']
        if 'source' in dimension:
            if dimension['source'] not in ('video_id','content'):
                raise ValueError('源记录字段配置无效。')
            item['source'] = dimension['source']
        if 'semantic_key' in dimension:
            import re
            if not isinstance(dimension['semantic_key'],str) or not re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_]{0,79}',dimension['semantic_key']):
                raise ValueError('字段含义标识须为字母、数字或下划线。')
            item['semantic_key']=dimension['semantic_key']
        if 'business_role' in dimension:
            if dimension['business_role'] not in ('fact','direction','format'):raise ValueError('字段用途类型无效。')
            item['business_role']=dimension['business_role']
        if 'uses' in dimension:
            uses=dimension['uses']
            if not isinstance(uses,list) or any(value not in ('analysis','recall','creation') for value in uses) or 'analysis' not in uses:
                raise ValueError('字段用途须包含分析，可选择策略匹配和创作输入。')
            item['uses']=list(dict.fromkeys(uses))
        cleaned.append(item)
    return cleaned


def _subcategories(children, dimension_name):
    if not isinstance(children, list):
        raise ValueError(f'「{dimension_name}」的子分类必须为列表。')
    cleaned, names = [], set()
    for child in children:
        if not isinstance(child, dict) or set(child) != {'name', 'values'}:
            raise ValueError(f'「{dimension_name}」最多支持一层子分类，子分类下只能配置枚举。')
        name = _name(child['name'], '子分类名称')
        if name in names:
            raise ValueError(f'「{dimension_name}」下的子分类「{name}」重复。')
        names.add(name)
        cleaned.append({'name': name, 'values': _values(child['values'], f'{dimension_name} / {name}')})
    return cleaned


def render_field_instructions(groups):
    def quote(value):
        return json.dumps(value, ensure_ascii=False)

    def choices(values):
        return '、'.join(map(quote, values)) or '暂无可选值，留空'

    paths = {'shooting': 'managed_fields.shooting', 'fashion': 'fashion_domain.products[].fashion_fields'}
    lines = ['## 当前文案分析字段']
    for group in groups:
        lines.append(f'### {group["name"]}（{paths.get(group["key"], "managed_fields." + group["key"])}）')
        for dimension in group['dimensions']:
            deprecated=set(dimension.get('deprecated_enum_ids',[]))
            if deprecated:
                identifiers=dimension.get('enum_ids',{})
                dimension={**dimension,'values':[v for v in dimension['values'] if identifiers.get(v) not in deprecated],
                           'subcategories':[{**c,'values':[v for v in c['values'] if identifiers.get(v) not in deprecated]} for c in dimension['subcategories']]}
            if dimension.get('description'):
                lines.append('字段说明（配置数据）：'+quote(dimension['description']))
            name = quote(dimension['name'])
            kind = dimension.get('type')
            if kind in ('text','number'):
                nullable = '，无明确依据时为 null' if dimension.get('nullable') else ''
                source = '，系统从源记录填写，模型不输出' if dimension.get('source') else ''
                lines.append(f'- {name} 为非枚举{"数字" if kind=="number" else "文本"}字段{nullable}{source}。')
                continue
            if kind == 'single':
                lines.append(f'- {name} 为单选，只输出一个字符串，可选 {choices(dimension["values"])}。')
                continue
            if dimension['subcategories']:
                lines.append(f'- {name} 使用子分类对象，每个子分类的结果为枚举数组。')
                for child in dimension['subcategories']:
                    lines.append(f'  - 子分类 {quote(child["name"])} 可选 {choices(child["values"])}。')
            else:
                lines.append(f'- {name} 使用枚举数组，可选 {choices(dimension["values"])}。')
            if dimension['id'] == 'garment_category':
                lines.append('  每件主推商品最多选择一个匹配的具体品类。如果有一级品类分组，具体品类必须放在其一级品类下。')
            if dimension['id'] == 'visual_features' and any(
                child['name'] == '色彩' for child in dimension['subcategories']
            ):
                lines.append(f'  {name}的「色彩」中有明确主次的颜色可在该商品的 color_roles 中标记为主色或辅色。')
        if not group['dimensions']:
            lines.append('该分类目前没有维度，返回空对象。')
    return '\n'.join(lines)


def validate_managed_fields(value, groups):
    if not isinstance(value, dict) or set(value) != {group['key'] for group in groups}:
        return ['managed_fields 必须包含当前模板的全部分类对象']
    return [error for group in groups for error in validate_group_fields(value[group['key']], group)]


def validate_group_fields(selected, group):
    if not isinstance(selected, dict):
        return [f'{group["name"]} 必须是对象']
    errors = []

    def validate_values(items, choices, label):
        if not isinstance(items, list) or any(not isinstance(item, str) or item not in choices for item in items):
            errors.append(f'{label} 必须是已配置枚举值的数组')
        elif len(set(items)) != len(items):
            errors.append(f'{label} 含重复枚举')

    dimensions = {item['name']: item for item in group['dimensions']}
    for name, items in selected.items():
        label = f'{group["name"]} / {name}'
        dimension = dimensions.get(name)
        if dimension is None:
            errors.append(f'{label} 未配置')
        elif dimension.get('type') == 'single':
            if items is not None and (not isinstance(items,str) or items not in dimension['values']):
                errors.append(f'{label} 必须是一个已配置枚举字符串或 null，不能为数组')
        elif dimension.get('type') == 'text':
            if not (isinstance(items,str) or (items is None and dimension.get('nullable'))):
                errors.append(f'{label} 必须是文本')
        elif dimension.get('type') == 'number':
            if items is None and dimension.get('nullable'):
                continue
            if type(items) not in (int,float) or (isinstance(items,float) and not math.isfinite(items)) or items < 0:
                errors.append(f'{label} 必须为非负数字或允许的 null，不能为字符串或布尔值')
        elif not dimension['subcategories']:
            validate_values(items, dimension['values'], label)
            if isinstance(items,list) and len(items)>1 and any(isinstance(item,str) and (item=='未提及' or item.startswith('无明显')) for item in items):
                errors.append(f'{label} 的未提及或无明显项不能与实际值混选')
        elif not isinstance(items, dict):
            errors.append(f'{label} 必须按子分类返回对象')
        else:
            children = {child['name']: child['values'] for child in dimension['subcategories']}
            for child_name, child_items in items.items():
                if child_name not in children:
                    errors.append(f'{label} / {child_name} 未配置')
                else:
                    validate_values(child_items, children[child_name], f'{label} / {child_name}')
    return errors


def validate_product_fields(product, fashion_group):
    selected = product.get('fashion_fields')
    errors = validate_group_fields(selected, fashion_group)
    if errors:
        return errors
    names = {dimension['id']: dimension['name'] for dimension in fashion_group['dimensions']}
    category = selected.get(names.get('garment_category'), [])
    category_count = sum(len(terms) for terms in category.values()) if isinstance(category, dict) else len(category)
    if category_count > 1:
        errors.append('每件主推商品的服饰品类最多选择一个具体品类')
    visual = selected.get(names.get('visual_features'), {})
    colors = visual.get('色彩', []) if isinstance(visual, dict) else []
    roles = product.get('color_roles')
    if not isinstance(roles, dict) or any(color not in colors or role not in COLOR_ROLES
                                         for color, role in roles.items()):
        errors.append('color_roles 只能将该商品已选的色彩标为主色或辅色')
    return errors


def fashion_summary_fields(selected, groups):
    """Provide the canonical tags used by existing list and strategy consumers."""
    fashion = next(group for group in groups if group['key'] == 'fashion')
    by_id = {dimension['id']: selected.get(dimension['name'], []) for dimension in fashion['dimensions']}

    def terms(dimension_id):
        values = by_id.get(dimension_id, [])
        if isinstance(values, dict):
            return list(dict.fromkeys(term for items in values.values() for term in items))
        return values

    category = by_id.get('garment_category', [])
    return {'categories': [name for name, values in category.items() if values] if isinstance(category, dict) else category,
            'target_audiences': terms('target_audience'), 'wearing_scenes': terms('wearing_scene')}
