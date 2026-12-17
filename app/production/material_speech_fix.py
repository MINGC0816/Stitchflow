"""口播衣物标签：从 ASR 原文精确提取「颜色 + 品类」，作为配对的主要依据。

视觉打标在服装颜色上不可靠（军绿被看成棕、脏脏牛仔裤被看成灰），但店主
口播会把每件衣服的颜色、品类、特征都说清楚（「橘色小条纹打底衫」「军绿色
飞行夹克」「脏脏牛仔裤」）。因此口播文字才是配对最可信的来源。

本模块只做「精确、可解释」的提取：一个颜色词只绑定到它紧邻的一个品类词，
绝不跨句、绝不凭空补色。
"""
import re

# 颜色词 → 规范色（单字）。按长度降序，长词优先匹配（军绿色 > 绿）。
COLOR_SYNONYMS = [
    ('军绿色', '绿'), ('军绿', '绿'), ('墨绿', '绿'), ('湖蓝', '蓝'), ('藏青', '蓝'),
    ('深蓝', '蓝'), ('浅蓝', '蓝'), ('水蓝', '蓝'), ('米白', '米'), ('米色', '米'),
    ('奶白', '白'), ('乳白', '白'), ('深灰', '灰'), ('浅灰', '灰'), ('花灰', '灰'),
    ('焦糖', '棕'), ('咖色', '棕'), ('深咖', '棕'), ('浅咖', '棕'), ('驼色', '驼'),
    ('橘色', '橘'), ('橘', '橘'), ('橙色', '橙'),
    ('绿色', '绿'), ('棕色', '棕'), ('灰色', '灰'), ('黑色', '黑'), ('白色', '白'),
    ('红色', '红'), ('粉色', '粉'), ('紫色', '紫'), ('黄色', '黄'), ('蓝色', '蓝'),
    ('杏色', '杏'),
]

# 品类词，按长度降序，长词优先（牛仔裤 > 裤，打底衫 > 打底）。
KIND_WORDS = [
    '牛仔裤', '针织衫', '羽绒服', '打底衫', '飞行夹克', '派克服', '派克', '鹅绒服',
    '棉服', '长裤', '短裤', '半裙', '外套', '大衣', '卫衣', '毛衣', '针织', '开衫',
    '马甲', '马夹', '衬衫', '打底', '背心', '裙子', '裙', '裤', '套装', '内搭',
]

# 服装「别名 → 规范品类」，把口播里的俗称归一，便于配货/整理两侧对齐。
KIND_ALIAS = {
    '飞行夹克': '夹克', '派克服': '夹克', '派克': '夹克', '鹅绒服': '夹克',
    '打底衫': '打底', '牛仔裤': '牛仔裤', '脏脏裤': '牛仔裤',
}

# 颜色词前后的品类匹配窗口（字符数）。同一句内足够，跨句不匹配。
NEAR_WINDOW = 18


def _find_kind(text):
    """返回 text 中第一个命中的品类词及其位置，长词优先。"""
    for kind in KIND_WORDS:
        idx = text.find(kind)
        if idx >= 0:
            return idx, kind
    return None, None


def normalize_kind(kind):
    return KIND_ALIAS.get(kind, kind)


def spoken_garments(text):
    """(colour, kind) pairs，每对来自一个「颜色词 + 紧邻品类词」的绑定。

    规则：对每个颜色词，先往后找最近品类，找不到再往前找；
    命中后把该品类在文本里做标记避免重复绑定同一个词。
    """
    if not text:
        return []
    pairs = []
    # 按颜色词出现顺序扫描，长词优先于短词（同一位置）。
    hits = []
    for word, norm in COLOR_SYNONYMS:
        start = 0
        while True:
            idx = text.find(word, start)
            if idx < 0:
                break
            hits.append((idx, len(word), norm, word))
            start = idx + 1
    hits.sort(key=lambda x: (x[0], -x[1]))
    used_spans = []  # 已占用的品类词区间，避免一个品类被多个颜色绑定
    for idx, wlen, norm, word in hits:
        after = text[idx + wlen: idx + wlen + NEAR_WINDOW]
        before = text[max(0, idx - NEAR_WINDOW): idx]
        kind = None
        # 先向后找
        kidx, k = _find_kind(after)
        if k:
            kind = k
            abs_kidx = idx + wlen + kidx
        else:
            # 向前找最近品类
            bidx, bk = _find_kind(before)
            if bk:
                kind = bk
                abs_kidx = max(0, idx - NEAR_WINDOW) + bidx
        if not kind:
            continue
        abs_kend = abs_kidx + len(kind)
        # 这个品类词若已被别的颜色占用，跳过（一件衣服只对应一个颜色）
        if any(not (abs_kend <= s or abs_kidx >= e) for s, e in used_spans):
            continue
        used_spans.append((abs_kidx, abs_kend))
        pairs.append((norm, normalize_kind(kind)))
    return pairs


def spoken_kinds(text):
    """口播里出现过的品类词（去重、归一化），不要求有颜色。

    用于配对时补足「这件衣服被提到了」这个事实：配货段说「脏脏牛仔裤」
    没颜色，桌面段说「脏脏裤」也没颜色，但两侧都提到「裤」这个品类，
    依然可以判定是同一件。
    """
    if not text:
        return []
    seen, out = [], []
    for kind in KIND_WORDS:
        start = 0
        while True:
            idx = text.find(kind, start)
            if idx < 0:
                break
            nk = normalize_kind(kind)
            if nk not in seen:
                seen.append(nk)
                out.append(nk)
            start = idx + 1
    return out


def merge_garments(visual, spoken):
    """视觉标签 + 口播标签合并：口播明确说过的颜色+品类，覆盖视觉的同品类。

    只改「颜色」，不改品类；口播提到而视觉没有的品类，作为新条目补入。
    用于配对时，两边的口播标签会高度一致（同一套衣服讲两遍）。
    """
    result = []
    for item in visual:
        kind = item.get('kind') or ''
        spoken_color = None
        for color, spoken_kind in spoken:
            # 品类归一后精确对齐，不做家族宽泛匹配。
            if normalize_kind(kind) == normalize_kind(spoken_kind):
                spoken_color = color
                break
        if spoken_color and (item.get('color') or '') != spoken_color:
            item = dict(item, color=spoken_color, color_source='speech')
        result.append(item)
    have = {normalize_kind(i.get('kind') or '') for i in result}
    for color, kind in spoken:
        if normalize_kind(kind) not in have:
            result.append(dict(color=color, kind=kind, details=[], color_source='speech'))
            have.add(normalize_kind(kind))
    return result
