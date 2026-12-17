"""Canonical focus tags shared by analysis, strategy generation and creative input."""

import json


FOCUS_DIMENSION_IDS = ('selling_points', 'wearing_scene', 'target_audience',
                       'styling_experience', 'fashion_style')
MAX_FOCUS_TAGS = 3


def focus_options(catalog, groups):
    """Associate canonical IDs with field names in the current analysis dictionary."""
    dimensions = {dim['id']: dim for group in groups if group['key'] == 'fashion'
                  for dim in group['dimensions']}
    options = {}
    for tag in catalog.tags.values():
        if tag['dimension_id'] not in FOCUS_DIMENSION_IDS:
            continue
        dim = dimensions.get(tag['dimension_id'])
        if not dim:
            continue
        values = (dim.get('values', []) if tag['subcategory'] is None else
                  next((child['values'] for child in dim['subcategories']
                        if child['name'] == tag['subcategory']), []))
        if tag['value'] in values:
            options[tag['id']] = (dim['name'], tag['subcategory'], tag['value'])
    return options


def render_focus_options(catalog, groups):
    return '## 创作重点可用标准 ID\n' + json.dumps(focus_options(catalog, groups), ensure_ascii=False)


def product_focus_ids(catalog, groups, fields):
    ids = set()
    for tag_id, (dimension, subcategory, value) in focus_options(catalog, groups).items():
        selected = fields.get(dimension, [])
        terms = selected.get(subcategory, []) if isinstance(selected, dict) else selected
        if isinstance(terms, list) and value in terms:
            ids.add(tag_id)
    return ids


def validate_focus_ids(values, catalog, allowed, *, field):
    if not isinstance(values, list) or len(values) > MAX_FOCUS_TAGS:
        raise ValueError(f'{field} 必须为最多 {MAX_FOCUS_TAGS} 项的数组')
    seen = set()
    for tag_id in values:
        catalog.resolve(tag_id, FOCUS_DIMENSION_IDS, field)
        if tag_id in seen:
            raise ValueError(f'{field} 包含重复标签')
        if tag_id not in allowed:
            raise ValueError(f'{field} 必须引用当前主商品或请求已选择的标签：{tag_id}')
        seen.add(tag_id)
    return list(values)


def validate_focus_refs(values, catalog, allowed, *, field='focus_tags'):
    if not isinstance(values, list) or len(values) > MAX_FOCUS_TAGS:
        raise ValueError(f'{field} 必须为最多 {MAX_FOCUS_TAGS} 项的数组')
    ids = []
    for ref in values:
        if not isinstance(ref, dict) or set(ref) not in ({'tag_id'}, {'tag_id', 'dimension', 'value'}):
            raise ValueError(f'{field} 每项必须使用标准 tag_id')
        ids.append(ref['tag_id'])
    ids = validate_focus_ids(ids, catalog, allowed, field=field)
    result = []
    for ref, tag_id in zip(values, ids):
        tag = catalog.tags[tag_id]
        canonical = {key: tag[key] for key in ('dimension', 'value')} | {'tag_id': tag_id}
        if 'dimension' in ref and ref != canonical:
            raise ValueError(f'{field} 标签名称与标准 ID 不一致：{tag_id}')
        result.append(canonical)
    return result
