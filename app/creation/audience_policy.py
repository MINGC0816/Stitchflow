"""Separate soft reference matching from mandatory writing requirements.

Policies use stable field identities, so renaming an enum never changes its job.
Custom fields inherit the policy of their configured matching group.
"""
from app.analysis.audience_schema import as_list
from app.analysis.audience_fields import meaningful_values


POLICIES = {
    'audience': ('人物条件', '同一位主要穿衣人的条件，允许素材部分匹配；成稿同时满足，通过人物与经历自然体现。'),
    'wearing': ('穿衣需求', '用于寻找相近需求；成稿落实所选需求，不把每项都扩写成独立问题和解决过程。'),
    'story': ('故事条件', '用于寻找相近经历；成稿按用户条件调整人物关系、来由和结果，保持前后一致。'),
    'expression': ('表达偏好', '用于参考口吻和表达；成稿在行文中执行，不把偏好名称写成正文。'),
}


def field_policy(field):
    group = field['match_group']
    role, guidance = POLICIES[group]
    if field['key'] == 'focus':
        role = '表达重点'
        guidance = '所选重点都自然体现；每篇确定一个主重点，其余用同一故事中的评价、选择或结果带出，不逐项证明。'
    return {'match_group': group, 'role': role, 'recall': 'prefer',
            'creation': 'required', 'guidance': guidance}


def writing_contract(request, signals, fields):
    """Never weaken the brief when references fail to cover its conditions."""
    selected = dict(request['directions'])
    if request.get('content_type'): selected['content_type'] = [request['content_type']]
    conditions = []
    for key, values in selected.items():
        field = fields.get(key)
        if not field or 'creation' not in field['uses']:
            continue
        policy = field_policy(field)
        for value in meaningful_values(field,values):
            choice = next(c for c in field['choices'] if c['value'] == value)
            conditions.append({'id': choice['id'], 'field': key, 'field_name': field['name'],
                               'value': value, 'role': policy['role'], 'guidance': policy['guidance']})
    return {'conditions': conditions, 'focus_options': selected.get('focus', []),
            'open_requirements': {k:request[k] for k in ('product_description','extra_requirements') if request.get(k) and request[k] not in ('无','暂无','没有')},
            'rule': '召回匹配可降级，成稿要求不降级。逐项语义满足，无需逐字报标签；人群条件属于同一位主要穿衣人。'}
