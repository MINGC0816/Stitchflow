"""Shared V1.1 tag references and the creative request contract."""

from __future__ import annotations
from app.paths import CONFIG_DIR

import json
import uuid
from pathlib import Path
from typing import Literal, NotRequired, TypedDict

from app.analysis.analysis_fields import default_fields
from app.analysis.focus_tags import FOCUS_DIMENSION_IDS, MAX_FOCUS_TAGS, validate_focus_ids


ID_FILE = CONFIG_DIR / 'creative_v11_tag_ids.json'
_ANY_SUBCATEGORY = object()
MULTI_FIELDS = {
    'selling_point_ids': ('selling_points', '核心卖点', 5),
    'clothing_style_ids': ('fashion_style', '服饰风格', 3),
    'audience_ids': ('target_audience', '目标人群', 3),
    'wearing_scene_ids': ('wearing_scene', '穿着场景', 3),
    'language_expression_ids': ('language_expression', '文案表达', 2),
}
SINGLE_FIELDS = {
    'category_id': ('garment_category', '服饰品类'),
    'video_form_id': ('video_format', '视频形式'),
    'opening_hook_id': ('opening_hook', '开场方式'),
}
FACT_DIMENSIONS = ('fit_cut', 'design_details', 'visual_features', 'styling_experience')


class UserCreationRequestV1(TypedDict):
    product_description: str
    duration_seconds: int
    category_id: str | None
    category_level1: NotRequired[str | None]
    focus_tag_ids: list[str]
    selling_point_ids: list[str]
    clothing_style_ids: list[str]
    audience_ids: list[str]
    wearing_scene_ids: list[str]
    language_expression_ids: list[str]
    video_form_id: str | None
    opening_hook_id: str | None
    extra_requirements: str
    product_fact_ids: NotRequired[list[str]]
    product_facts_text: NotRequired[str]


class ResolvedCategoryV1(TypedDict):
    tag_id: str
    level1: str
    level2: str
    source: Literal['user', 'extracted']
    evidence_text: NotRequired[str]


class ProductFactV1(TypedDict):
    tag_id: str
    source: Literal['user', 'extracted']
    subject: Literal['main_product', 'styling_item']
    evidence_text: str
    confidence: NotRequired[Literal['high', 'low']]
    dimension: NotRequired[str]
    value: NotRequired[str]


class NormalizedCreationRequestV1(TypedDict):
    request: UserCreationRequestV1
    resolved_category: ResolvedCategoryV1 | None
    product_facts: list[ProductFactV1]
    forbidden_opening_hook_ids: list[str]
    unresolved_phrases: list[str]
    preferences: NotRequired[dict[str, list[dict]]]
    conflicts: NotRequired[list[dict]]
    suggested_selling_points: NotRequired[list[dict]]
    creation_requirements: NotRequired[list[dict]]
    unmapped_requirements: NotRequired[list[str]]


def dictionary_paths(groups=None):
    """Reuse the built-in V1.1 vocabulary, including duplicate labels in distinct scopes."""
    return {
        (dimension['id'], child['name'], value): dimension['name']
        for group in (default_fields() if groups is None else groups)
        for dimension in group['dimensions']
        for child in (dimension['subcategories'] or [{'name': None, 'values': dimension['values']}])
        for value in child['values']
    }


class V11TagCatalog:
    def __init__(self, canonical_ids):
        if not isinstance(canonical_ids, dict):
            raise ValueError('V1.1 标签 ID 映射必须为对象。')
        paths = dictionary_paths()
        checked = {}
        for tag_id, path in canonical_ids.items():
            if (not isinstance(tag_id, str) or not tag_id.strip() or not isinstance(path, list)
                    or len(path) != 3 or any(part is not None and not isinstance(part, str) for part in path)):
                raise ValueError('V1.1 标签 ID 映射格式错误。')
            key = tuple(path)
            if key not in paths or key in checked:
                raise ValueError(f'V1.1 标签 ID 与标准词表不一致：{tag_id} {path}')
            checked[key] = tag_id
        if checked.keys() != paths.keys():
            raise ValueError(f'V1.1 标签 ID 必须完整覆盖标准词表的 {len(paths)} 项。')
        self._index({
            checked[path]: {'id': checked[path], 'dimension_id': path[0],
                            'dimension': name, 'subcategory': path[1], 'value': path[2]}
            for path, name in paths.items()
        })

    def active(self, groups):
        """Use the live field paths, retaining the published IDs for built-in tags."""
        return self._with_tags(self._field_tags(groups))

    def with_fields(self, *snapshots):
        """Extend known identities without changing existing names on saved references."""
        tags = dict(self.tags)
        for groups in snapshots:
            for tag_id, tag in self._field_tags(groups).items():
                tags.setdefault(tag_id, tag)
        return self._with_tags(tags)

    def _field_tags(self, groups):
        tags = {}
        for path, name in dictionary_paths(groups).items():
            dimension_id, subcategory, value = path
            tag_id = self._ids_by_field.get(path)
            if tag_id is None:
                identity = json.dumps(path, ensure_ascii=False, separators=(',', ':'))
                tag_id = 'custom-' + uuid.uuid5(uuid.NAMESPACE_URL, 'fashion-workbench/field-tag/v1/' + identity).hex
            tags[tag_id] = {'id': tag_id, 'dimension_id': dimension_id, 'dimension': name,
                            'subcategory': subcategory, 'value': value}
        return tags

    def _with_tags(self, tags):
        clone = object.__new__(type(self))
        clone._index(tags)
        return clone

    def _index(self, tags):
        self.tags = tags
        self._ids_by_field = {(tag['dimension_id'], tag['subcategory'], tag['value']): tag['id']
                              for tag in tags.values()}
        self._by_path = {(tag['dimension'], tag['subcategory'], tag['value']): tag
                         for tag in self.tags.values()}
        self._by_label = {}
        for tag in self.tags.values():
            self._by_label.setdefault((tag['dimension'], tag['value']), []).append(tag)

    def resolve(self, tag_id, dimensions, label='标签'):
        tag = self.tags.get(tag_id) if isinstance(tag_id, str) else None
        if tag is None or tag['dimension_id'] not in dimensions:
            raise ValueError(f'{label}包含未知或跨维度的标签 ID。')
        return tag

    def options(self):
        return {
            'tags': list(self.tags.values()),
            'focus_dimensions': list(FOCUS_DIMENSION_IDS),
            'max_focus_tags': MAX_FOCUS_TAGS,
            'multi_fields': {
                key: {'dimension_id': dim, 'label': label, 'recommended': count}
                for key, (dim, label, count) in MULTI_FIELDS.items()
            },
            'single_fields': {key: {'dimension_id': dim, 'label': label}
                              for key, (dim, label) in SINGLE_FIELDS.items()},
        }

    def model_options(self, dimensions):
        return {tag['id']: [tag['dimension_id'], tag['subcategory'], tag['value']]
                for tag in self.tags.values() if tag['dimension_id'] in dimensions}

    def lookup(self, dimension, value, *, subcategory=_ANY_SUBCATEGORY):
        if not isinstance(dimension, str) or not isinstance(value, str):
            return None
        if subcategory is not _ANY_SUBCATEGORY:
            return self._by_path.get((dimension, subcategory, value))
        matches = self._by_label.get((dimension, value), ())
        return matches[0] if len(matches) == 1 else None


def load_catalog(path=ID_FILE):
    path = Path(path)
    if not path.is_file():
        return None
    return V11TagCatalog(json.loads(path.read_text(encoding='utf-8-sig'),
                                    object_pairs_hook=_unique_object))


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'V1.1 标签 ID 重复：{key}')
        result[key] = value
    return result


V1_FIELDS = frozenset(UserCreationRequestV1.__annotations__)


def _text(value, label, *, required=False):
    if not isinstance(value, str) or len(value) > 2000 or (required and not value.strip()):
        requirement = '非空且不超过 2000 字' if required else '不超过 2000 字'
        raise ValueError(f'{label}须为{requirement}的文本。')
    return value.strip()


def validate_request(values, catalog, *, current=None, draft=False) -> UserCreationRequestV1:
    if not isinstance(values, dict):
        raise ValueError('创作配置必须为对象。')
    if catalog is None:
        raise ValueError('缺少权威 V1.1 标签 ID 词表，创作配置 V1 暂不可提交。')
    if set(values) - V1_FIELDS:
        raise ValueError('创作配置包含未知字段：' + '、'.join(sorted(set(values) - V1_FIELDS)))
    provided_focus = 'focus_tag_ids' in values
    values = {**(current or {}), **values}
    duration = values.get('duration_seconds')
    if type(duration) is not int or duration <= 0:
        raise ValueError('视频时长须为正整数秒。')
    result = {'product_description': _text(values.get('product_description', '' if draft else None),
                                           '商品信息', required=not draft),
              'duration_seconds': duration,
              'extra_requirements': _text(values.get('extra_requirements', ''), '额外要求')}
    for key, (dim, label) in SINGLE_FIELDS.items():
        tag_id = values.get(key)
        if tag_id is not None:
            catalog.resolve(tag_id, (dim,), label)
        result[key] = tag_id
    if 'category_level1' in values:
        level1 = values['category_level1']
        category = catalog.tags.get(result['category_id'])
        if level1 is not None:
            if not isinstance(level1, str) or not any(
                    tag['dimension_id'] == 'garment_category' and tag['subcategory'] == level1
                    for tag in catalog.tags.values()):
                raise ValueError('服饰一级品类不在当前品类词表。')
            if category and category['subcategory'] != level1:
                raise ValueError('二级品类与所选一级品类不一致。')
        result['category_level1'] = level1
    for key, (dim, label, _) in MULTI_FIELDS.items():
        ids = values.get(key, [])
        if not isinstance(ids, list):
            raise ValueError(f'{label}须为标签 ID 数组。')
        for tag_id in ids:
            catalog.resolve(tag_id, (dim,), label)
        if len(set(ids)) != len(ids):
            raise ValueError(f'{label}包含重复标签。')
        result[key] = ids.copy()
    if 'product_facts_text' in values:
        result['product_facts_text'] = _text(values['product_facts_text'], '商品事实')
    if 'product_fact_ids' in values:
        facts = values['product_fact_ids']
        if not isinstance(facts, list) or len(facts) > 30:
            raise ValueError('商品事实标签最多可选 30 项。')
        for tag_id in facts:
            catalog.resolve(tag_id, FACT_DIMENSIONS, '商品事实')
        if len(set(facts)) != len(facts):
            raise ValueError('商品事实包含重复标签。')
        waist = [tag_id for tag_id in facts if catalog.tags[tag_id]['dimension_id'] == 'fit_cut'
                 and catalog.tags[tag_id]['subcategory'] == '腰位']
        if len(waist) > 1:
            raise ValueError('主商品只能选择一种腰位，请核对商品事实。')
        result['product_fact_ids'] = facts.copy()
    selected = {tag_id for field in MULTI_FIELDS for tag_id in result[field]}
    selected.update(result.get('product_fact_ids', []))
    focus = values.get('focus_tag_ids', [])
    if current and not provided_focus:
        focus = [tag_id for tag_id in focus if tag_id in selected]
    result['focus_tag_ids'] = validate_focus_ids(
        focus, catalog, selected, field='focus_tag_ids')
    return result
