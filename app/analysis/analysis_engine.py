"""Run and strictly validate one copywriting knowledge-extraction request."""

from __future__ import annotations

import json
import time

from app.analysis.analysis_content import validate_content_sequence
from app.analysis.analysis_fields import CONTENT_RESULT_VERSIONS, MANAGED_RESULT_VERSION, PER_PRODUCT_VERSIONS, RELATION_RESULT_VERSIONS, fashion_summary_fields, validate_group_fields, validate_managed_fields, validate_product_fields
from app.creation.creative_contract import load_catalog
from app.analysis.focus_tags import product_focus_ids, validate_focus_refs
from app.analysis.analysis_relations import validate_knowledge_relations


TOP_KEYS = {'sample', 'fashion_domain', 'copywriting', 'extraction_meta'}
CATEGORIES = {'上装','裤装','裙装','外套','套装','其他服装',None}
STRATEGIES = {'痛点共鸣','人群点名','场景代入','审美种草','反差发现','细节放大',
              '穿搭教学','情绪认同','对比选择','直接推荐','其他',None}
HOOK_TYPES = {'痛点提问','人群点名','场景描述','反差冲突','悬念好奇','卖点直给',
              '审美观点','故事开场','无明显钩子','其他'}
HOOK_EFFECTS = {'共鸣','好奇','审美吸引','实用价值','认同','促购','其他',None}
STRUCTURE_ROLES = {'痛点引入','人群点名','场景设定','商品引入','设计特征','价值解释',
                   '穿搭建议','情绪渲染','对比论证','信任背书','优惠促销','行动引导',
                   '价值总结','其他'}
CTA_TYPES = {'无','评论互动','关注','收藏','点击商品','购买引导','其他'}
STATUSES = {'explicit','inferred'}
CONFIDENCES = {'high','medium','low'}


class AnalysisValidationError(ValueError):
    def __init__(self, message, *, raw_response, validation_errors, latency_ms, model, parameters):
        super().__init__(message)
        self.raw_response = raw_response
        self.validation_errors = validation_errors
        self.latency_ms = latency_ms
        self.model = model
        self.parameters = parameters


def require_object(value, path, errors):
    if not isinstance(value, dict):
        errors.append(f'{path} 必须是对象')
        return {}
    return value


def require_array(value, path, errors):
    if not isinstance(value, list):
        errors.append(f'{path} 必须是数组')
        return []
    return value


def require_keys(value, keys, path, errors):
    missing = [key for key in keys if key not in value]
    if missing:
        errors.append(f'{path} 缺少字段：{",".join(missing)}')


def _source_platform(document):
    if document['source_type'] != 'transcript':
        return None
    video_id = str(document.get('video_id') or document.get('source_ref') or '')
    if video_id.startswith('wechat-'):
        return '微信视频号'
    return '小红书' if video_id.startswith('xhs-') else '抖音'


def validate_result(parsed: object, document: dict) -> list[str]:
    errors: list[str] = []
    root = require_object(parsed, '$', errors)
    if set(root) != TOP_KEYS:
        errors.append('顶层字段必须且只能包含 sample、fashion_domain、copywriting、extraction_meta')

    sample = require_object(root.get('sample'), 'sample', errors)
    require_keys(sample, ('sample_id','schema_version','source_platform'), 'sample', errors)
    if set(sample) != {'sample_id','schema_version','source_platform'}:
        errors.append('sample 字段必须且只能包含 sample_id、schema_version、source_platform')
    if sample.get('sample_id') != document['document_id']:
        errors.append('sample.sample_id 与输入文档不一致')
    if sample.get('schema_version') != '1.0':
        errors.append('sample.schema_version 必须为 1.0')
    expected_platform = _source_platform(document)
    if sample.get('source_platform') != expected_platform:
        errors.append('sample.source_platform 与输入来源不一致')
    original = document['content']

    fashion = require_object(root.get('fashion_domain'), 'fashion_domain', errors)
    require_keys(fashion, ('products','target_audiences','wearing_scenes','seasons','pain_points',
                 'consumer_needs','outfit_combinations','feature_value_links'), 'fashion_domain', errors)
    products = require_array(fashion.get('products'), 'fashion_domain.products', errors)
    for index, value in enumerate(products):
        path = f'fashion_domain.products[{index}]'
        product = require_object(value, path, errors)
        require_keys(product, ('product_name','primary_category','subcategory','attributes',
                     'aesthetic_styles','style_attributes'), path, errors)
        if product.get('primary_category') not in CATEGORIES:
            errors.append(f'{path}.primary_category 枚举值不正确')
        attrs = require_object(product.get('attributes'), path+'.attributes', errors)
        attr_keys = ('colors','patterns','silhouettes','fit_types','length_types','waist_types',
                     'neckline_types','sleeve_types','design_elements')
        require_keys(attrs, attr_keys, path+'.attributes', errors)
        for key in attr_keys:
            require_array(attrs.get(key), f'{path}.attributes.{key}', errors)
        require_array(product.get('aesthetic_styles'), path+'.aesthetic_styles', errors)
        require_array(product.get('style_attributes'), path+'.style_attributes', errors)
    for key in ('target_audiences','wearing_scenes','seasons','pain_points','outfit_combinations'):
        require_array(fashion.get(key), 'fashion_domain.'+key, errors)
    needs = require_object(fashion.get('consumer_needs'), 'fashion_domain.consumer_needs', errors)
    require_keys(needs, ('functional','emotional'), 'fashion_domain.consumer_needs', errors)
    require_array(needs.get('functional'), 'fashion_domain.consumer_needs.functional', errors)
    require_array(needs.get('emotional'), 'fashion_domain.consumer_needs.emotional', errors)
    links = require_array(fashion.get('feature_value_links'), 'fashion_domain.feature_value_links', errors)
    if not products and links:
        errors.append('products 为空时 feature_value_links 必须为空')
    for index, value in enumerate(links):
        path = f'fashion_domain.feature_value_links[{index}]'
        link = require_object(value, path, errors)
        require_keys(link, ('product_index','feature','benefit','consumer_need','status','evidence'), path, errors)
        if not isinstance(link.get('product_index'), int) or not 0 <= link.get('product_index', -1) < len(products):
            errors.append(f'{path}.product_index 越界')
        if link.get('status') not in STATUSES:
            errors.append(f'{path}.status 不正确')
        evidence = link.get('evidence')
        if not isinstance(evidence, str) or evidence not in original:
            errors.append(f'{path}.evidence 不是原文连续子串')

    copy = require_object(root.get('copywriting'), 'copywriting', errors)
    require_keys(copy, ('primary_strategy','secondary_strategies','creative_angle','core_message','hook',
                 'structure','persuasion_methods','expression','ending','reusable_technique',
                 'applicable_conditions'), 'copywriting', errors)
    if copy.get('primary_strategy') not in STRATEGIES:
        errors.append('copywriting.primary_strategy 枚举值不正确')
    secondaries = require_array(copy.get('secondary_strategies'), 'copywriting.secondary_strategies', errors)
    if any(value not in STRATEGIES-{None} for value in secondaries):
        errors.append('copywriting.secondary_strategies 存在非法枚举值')
    hook = require_object(copy.get('hook'), 'copywriting.hook', errors)
    require_keys(hook, ('text','type','effect'), 'copywriting.hook', errors)
    if hook.get('type') not in HOOK_TYPES:
        errors.append('copywriting.hook.type 枚举值不正确')
    if hook.get('effect') not in HOOK_EFFECTS:
        errors.append('copywriting.hook.effect 枚举值不正确')
    if hook.get('text') is not None and (not isinstance(hook['text'], str) or hook['text'] not in original):
        errors.append('copywriting.hook.text 不是原文连续子串')
    structure = require_array(copy.get('structure'), 'copywriting.structure', errors)
    cursor = 0
    for index, value in enumerate(structure):
        path = f'copywriting.structure[{index}]'
        part = require_object(value, path, errors)
        require_keys(part, ('role','text'), path, errors)
        if part.get('role') not in STRUCTURE_ROLES:
            errors.append(f'{path}.role 枚举值不正确')
        text = part.get('text')
        position = original.find(text, cursor) if isinstance(text, str) and text else -1
        if position < 0:
            errors.append(f'{path}.text 不是按顺序出现的原文连续子串')
        else:
            cursor = position + len(text)
    require_array(copy.get('persuasion_methods'), 'copywriting.persuasion_methods', errors)
    require_array(copy.get('applicable_conditions'), 'copywriting.applicable_conditions', errors)
    expression = require_object(copy.get('expression'), 'copywriting.expression', errors)
    require_keys(expression, ('speaker_persona','tones','colloquial_level','marketing_intensity',
                 'rhetorical_devices','sentence_rhythm'), 'copywriting.expression', errors)
    require_array(expression.get('tones'), 'copywriting.expression.tones', errors)
    require_array(expression.get('rhetorical_devices'), 'copywriting.expression.rhetorical_devices', errors)
    for key in ('colloquial_level','marketing_intensity'):
        value = expression.get(key)
        if value is not None and (not isinstance(value, int) or not 1 <= value <= 5):
            errors.append(f'copywriting.expression.{key} 必须为 1～5 或 null')
    ending = require_object(copy.get('ending'), 'copywriting.ending', errors)
    require_keys(ending, ('type','cta_type','cta_text'), 'copywriting.ending', errors)
    if ending.get('cta_type') not in CTA_TYPES:
        errors.append('copywriting.ending.cta_type 枚举值不正确')
    if ending.get('cta_type') == '无' and ending.get('cta_text') is not None:
        errors.append('无 CTA 时 cta_text 必须为 null')
    if ending.get('cta_text') is not None and (not isinstance(ending['cta_text'], str) or ending['cta_text'] not in original):
        errors.append('copywriting.ending.cta_text 不是原文连续子串')

    meta = require_object(root.get('extraction_meta'), 'extraction_meta', errors)
    require_keys(meta, ('evidence_records','potential_extensions'), 'extraction_meta', errors)
    if set(meta) != {'evidence_records','potential_extensions'}:
        errors.append('extraction_meta 字段必须且只能包含 evidence_records、potential_extensions')
    evidence_records = require_array(meta.get('evidence_records'), 'extraction_meta.evidence_records', errors)
    for index, value in enumerate(evidence_records):
        path = f'extraction_meta.evidence_records[{index}]'
        record = require_object(value, path, errors)
        require_keys(record, ('field_path','value','status','evidence','confidence'), path, errors)
        if record.get('status') not in STATUSES:
            errors.append(f'{path}.status 不正确')
        if record.get('confidence') not in CONFIDENCES:
            errors.append(f'{path}.confidence 不正确')
        evidence = record.get('evidence')
        if not isinstance(evidence, str) or evidence not in original:
            errors.append(f'{path}.evidence 不是原文连续子串')
    extensions = require_array(meta.get('potential_extensions'), 'extraction_meta.potential_extensions', errors)
    if extensions:
        errors.append('enable_industry_extension=false 时 potential_extensions 必须为空')
    return errors


def normalize_result(parsed: object) -> object:
    """Correct deterministic cross-enum placement without inventing content."""
    if not isinstance(parsed, dict):
        return parsed
    copy = parsed.get('copywriting')
    if not isinstance(copy, dict):
        return parsed
    secondary = copy.get('secondary_strategies')
    if isinstance(secondary, list):
        # 故事开场 belongs to hook.type, never to the strategy enum. Some models
        # repeat it in both places; removing the duplicate preserves meaning.
        copy['secondary_strategies'] = list(dict.fromkeys(
            value for value in secondary if value != '故事开场'))
    return parsed


def validate_managed_result(parsed, document, field_groups, version):
    errors = []
    root = require_object(parsed, '$', errors)
    expected = TOP_KEYS | {'managed_fields'}
    if version in RELATION_RESULT_VERSIONS:
        expected.add('knowledge_relations')
    if version in CONTENT_RESULT_VERSIONS:
        expected.add('content_sequence')
    if version == MANAGED_RESULT_VERSION:
        expected.add('focus_tags')
    if set(root) != expected:
        errors.append('顶层字段必须为 ' + '、'.join(sorted(expected)))
    platform = _source_platform(document)
    if root.get('sample') != {
        'sample_id': document['document_id'], 'schema_version': version, 'source_platform': platform
    }:
        errors.append(f'sample 必须使用输入的样本 ID、来源平台和版本 {version}')
    original = document['content']

    def object_with_keys(value, keys, path):
        obj = require_object(value, path, errors)
        if set(obj) != set(keys.split()):
            errors.append(f'{path} 的字段必须为 {keys}')
        return obj

    per_product = version in PER_PRODUCT_VERSIONS
    if per_product:
        groups = {group['key']: group for group in field_groups}
        managed = object_with_keys(root.get('managed_fields'), 'shooting', 'managed_fields')
        errors.extend(validate_group_fields(managed.get('shooting'), groups['shooting']))
    else:
        managed = root.get('managed_fields')
        if isinstance(managed, dict):
            owners = {}
            for group in field_groups:
                for dimension in group['dimensions']:
                    name = dimension['name']
                    owners[name] = group['key'] if name not in owners else None
            # Models sometimes repeat a configured field in a neighboring group.
            # Move it to its unique configured owner before strict validation.
            for group in field_groups:
                selected = managed.get(group['key'])
                if not isinstance(selected, dict):
                    continue
                own_names = {dimension['name'] for dimension in group['dimensions']}
                for name in list(selected):
                    if name in own_names or owners.get(name) in (None, group['key']):
                        continue
                    target = managed.get(owners[name])
                    if not isinstance(target, dict):
                        continue
                    value = selected.pop(name)
                    if name not in target or (target[name] is None and value is not None):
                        target[name] = value
        errors.extend(validate_managed_fields(root.get('managed_fields'), field_groups))

    def evidence(value, path, *, nullable=False):
        if nullable and value is None:
            return
        if not isinstance(value, str) or not value.strip() or value not in original:
            errors.append(f'{path} 必须是非空的原文连续片段')

    def text_list(items, path):
        values = require_array(items, path, errors)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            errors.append(f'{path} 必须为非空文本的数组')

    fashion = object_with_keys(root.get('fashion_domain'),
        'products pain_points consumer_needs outfit_combinations feature_value_links', 'fashion_domain')
    products = require_array(fashion.get('products'), 'fashion_domain.products', errors)
    for index, value in enumerate(products):
        path = f'fashion_domain.products[{index}]'
        keys = 'product_name fashion_fields color_roles' if per_product else 'product_name'
        product = object_with_keys(value, keys, path)
        name = product.get('product_name')
        if not isinstance(name, str) or not name.strip():
            errors.append(f'{path}.product_name 必须为非空文本')
        if per_product:
            errors.extend(f'{path}: {error}' for error in validate_product_fields(product, groups['fashion']))
    for key in ('pain_points', 'outfit_combinations'):
        text_list(fashion.get(key), f'fashion_domain.{key}')
    needs = object_with_keys(fashion.get('consumer_needs'), 'functional emotional', 'fashion_domain.consumer_needs')
    for key in ('functional', 'emotional'):
        text_list(needs.get(key), f'fashion_domain.consumer_needs.{key}')
    for index, value in enumerate(require_array(fashion.get('feature_value_links'), 'fashion_domain.feature_value_links', errors)):
        path = f'fashion_domain.feature_value_links[{index}]'
        link = object_with_keys(value, 'product_index feature benefit consumer_need status evidence', path)
        product_index = link.get('product_index')
        if type(product_index) is not int or not 0 <= product_index < len(products):
            errors.append(f'{path}.product_index 越界')
        if link.get('status') not in ('explicit', 'inferred'):
            errors.append(f'{path}.status 不正确')
        evidence(link.get('evidence'), f'{path}.evidence')

    copy = object_with_keys(root.get('copywriting'), 'primary_strategy secondary_strategies creative_angle '
        'core_message hook persuasion_methods ending reusable_technique applicable_conditions', 'copywriting')
    primary = copy.get('primary_strategy')
    if primary is not None and (not isinstance(primary, str) or primary not in STRATEGIES):
        errors.append('copywriting.primary_strategy 枚举值不正确')
    secondary = require_array(copy.get('secondary_strategies'), 'copywriting.secondary_strategies', errors)
    if any(not isinstance(item, str) or item not in STRATEGIES for item in secondary):
        errors.append('copywriting.secondary_strategies 存在非法枚举值')
    for key in ('persuasion_methods', 'applicable_conditions'):
        text_list(copy.get(key), f'copywriting.{key}')
    for key in ('creative_angle', 'core_message', 'reusable_technique'):
        value = copy.get(key)
        if value is not None and (not isinstance(value, str) or not value.strip()):
            errors.append(f'copywriting.{key} 必须为非空文本或 null')
    hook = object_with_keys(copy.get('hook'), 'text', 'copywriting.hook')
    evidence(hook.get('text'), 'copywriting.hook.text', nullable=True)
    ending = object_with_keys(copy.get('ending'), 'cta_type cta_text', 'copywriting.ending')
    cta = ending.get('cta_type')
    if not isinstance(cta, str) or cta not in CTA_TYPES:
        errors.append('copywriting.ending.cta_type 枚举值不正确')
    if cta == '无' and ending.get('cta_text') is not None:
        errors.append('无 CTA 时 cta_text 必须为 null')
    evidence(ending.get('cta_text'), 'copywriting.ending.cta_text', nullable=True)

    meta = object_with_keys(root.get('extraction_meta'), 'evidence_records', 'extraction_meta')
    for index, value in enumerate(require_array(meta.get('evidence_records'), 'extraction_meta.evidence_records', errors)):
        path = f'extraction_meta.evidence_records[{index}]'
        record = object_with_keys(value, 'field_path value status evidence confidence', path)
        if record.get('status') not in ('explicit', 'inferred'):
            errors.append(f'{path}.status 不正确')
        if record.get('confidence') not in ('high', 'medium', 'low'):
            errors.append(f'{path}.confidence 不正确')
        evidence(record.get('evidence'), f'{path}.evidence')
    return errors


def analyze_document(llm, prompt: dict, document: dict, *, overrides=None) -> dict:
    source_platform = _source_platform(document)
    field_groups = prompt.get('fields')
    source = {'sample_id': document['document_id'], 'source_platform': source_platform,
              'text': document['content']}
    if prompt.get('analysis_mode')=='audience':
        from app.analysis.audience_fields import fields_from_groups, person_fields
        fields=fields_from_groups(prompt['fields'])
        source['field_dictionary']=[{'field':key,'name':field['name'],'type':field['type'],
                                      'choices':[c for c in field['choices'] if c['id'] not in field.get('deprecated_enum_ids',[])],'description':field['description']} for key,field in fields.items()]
        source['person_field_ids']=person_fields(fields)
    if field_groups is None:
        source['enable_industry_extension'] = False
    messages = [{'role': 'system', 'content': prompt['prompt_text']},
                {'role': 'user', 'content': json.dumps(source, ensure_ascii=False)}]
    config = llm.validate(overrides or {}, require_key=True)
    parameters = {key: config[key] for key in
                  ('base_url','model','temperature','max_tokens','timeout_seconds')}
    started = time.perf_counter()
    try:
        raw = llm.chat(messages, overrides=config, stream=True)
    except RuntimeError as error:
        if str(error) != '模型接口返回了空内容。':
            raise
        time.sleep(0.5)
        raw = llm.chat(messages, overrides=config, stream=True)
    latency = round((time.perf_counter() - started) * 1000)
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as error:
        message = f'模型没有返回合法 JSON：{error.msg}（位置 {error.pos}）'
        raise AnalysisValidationError(message, raw_response=raw,
            validation_errors=[message], latency_ms=latency, model=config['model'],
            parameters=parameters) from None
    narrative = prompt.get('analysis_mode') in ('store_narrative','structured','audience')
    if prompt.get('analysis_mode') == 'audience':
        from app.analysis.audience_schema import validate_result as validate_audience
        errors = validate_audience(parsed,document,prompt)
    elif narrative:
        from app.legacy.store_narrative import validate_result as validate_narrative
        errors = validate_narrative(parsed,document,prompt)
    elif field_groups is None:
        parsed = normalize_result(parsed)
        errors = validate_result(parsed, document)
    else:
        errors = validate_managed_result(parsed, document, field_groups, prompt['version'])
        if not errors and prompt['version'] in RELATION_RESULT_VERSIONS:
            relations, relation_errors = validate_knowledge_relations(
                parsed['knowledge_relations'], prompt.get('relation_types', []),
                field_groups, parsed, document['content'],
            )
            parsed['knowledge_relations'] = relations
            errors.extend(relation_errors)
            if prompt['version'] in CONTENT_RESULT_VERSIONS:
                sequence = parsed['content_sequence']
                sequence_errors = validate_content_sequence(
                    sequence, prompt.get('content_functions', []), document['content'])
                errors.extend(sequence_errors)
                if not sequence_errors and prompt['version'] == MANAGED_RESULT_VERSION:
                    catalog = load_catalog().with_fields(field_groups)
                    products = parsed['fashion_domain']['products']
                    allowed = product_focus_ids(catalog, field_groups, products[0]['fashion_fields']) if products else set()
                    try:
                        tags = validate_focus_refs(parsed['focus_tags'], catalog, allowed)
                        records = parsed['extraction_meta']['evidence_records']
                        for index, tag in enumerate(tags):
                            path = f'focus_tags[{index}]'
                            if not any(record['field_path'] == path and record['value'] == tag['tag_id']
                                       for record in records):
                                errors.append(f'{path} 必须有匹配标签 ID 的原文证据')
                        parsed['focus_tags'] = tags
                    except ValueError as error:
                        errors.append(str(error))
    if errors:
        raise AnalysisValidationError('结构校验失败：' + '；'.join(errors[:12]),
            raw_response=raw, validation_errors=errors, latency_ms=latency,
            model=config['model'], parameters=parameters)
    if field_groups is not None and not narrative:
        if prompt['version'] in PER_PRODUCT_VERSIONS:
            products = parsed['fashion_domain']['products']
            parsed['managed_fields']['fashion'] = products[0]['fashion_fields'] if products else {}
        parsed['fashion_domain'].update(fashion_summary_fields(parsed['managed_fields']['fashion'], field_groups))
    return {'model': config['model'], 'parameters': parameters, 'raw_response': raw,
            'parsed': parsed, 'validation': {'valid': True, 'errors': []},
            'latency_ms': latency}
