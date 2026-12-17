"""Controlled vocabulary for the strategy library.

Category values describe broad garment classes; concrete garment types belong
to a separate field and must never be mixed into this list.
"""

L1_STRATEGIES = (
    '痛点共鸣', '人群点名', '场景代入', '审美种草', '反差发现', '细节放大',
    '穿搭教学', '情绪认同', '对比选择', '直接推荐', '其他',
)

CATEGORIES = ('上装', '裤装', '裙装', '外套', '套装', '其他服装')
AUDIENCES = ('通勤女性', '小个子', '学生', '轻熟人群', '成熟女性', '宝妈', '其他')
NEEDS = ('百搭', '省心', '显比例', '舒适', '显瘦', '通勤', '保暖', '透气', '风格表达', '其他')


def validate_l1(value):
    if value not in L1_STRATEGIES:
        raise ValueError('一级创作策略不在固定词表中。')
    return value


def validate_terms(values, allowed, label):
    if not isinstance(values, list):
        raise ValueError(f'{label}必须是数组。')
    if any(not isinstance(x, str) or x not in allowed for x in values):
        raise ValueError(f'{label}包含未在词表中的值。')
    return list(dict.fromkeys(values))
