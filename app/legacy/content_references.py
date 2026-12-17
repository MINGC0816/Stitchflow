"""Grounded writing references built from the existing customer-story analyses."""

import re
import unicodedata
from app.legacy.story_narration import source_narration

STORY = '顾客故事'
MIN_COPY_SPAN = 14
SENTENCE_BREAKS = re.compile(r'[。！？!?；;\n]+')

SELLING_ALIASES = {'显高级': '高级感'}
SELLING_CUES = {
    '高级感': ('高级', '有质感', '更有质感', '低调耐看', '细腻'),
    '层次感': ('层次感', '有层次', '叠穿', '层叠', '色阶', '深浅'),
    '面料质感': ('面料摸', '上手摸', '触感', '手感', '质地', '纹理', '料子摸'),
    '颜色高级': ('颜色更耐看', '颜色也比镜头里更耐看', '色调很耐看', '低调耐看'),
    '版型剪裁': ('版型', '剪裁', '肩线', '裤腿', '腰线'),
}
GOAL_CUES = {
    '突出审美': ('审美', '搭配', '色调', '色系', '配色', '颜色', '层次', '风格', '版型'),
    '突出品质': ('质感', '质地', '触感', '面料', '剪裁', '耐穿', '做工', '材质'),
}
STYLE_SEGMENTS = {'场景代入', '悬念制造', '效果先行', '总结推荐'}


def selling_key(value):
    return SELLING_ALIASES.get(value, value)


def matching_selling_points(values, supported, excerpt=''):
    known = {selling_key(value) for value in supported}
    return {value for value in values if selling_key(value) in known
            or any(cue in excerpt for cue in SELLING_CUES.get(selling_key(value), (value,)))}


def passage_score(text, directions):
    selling = matching_selling_points(directions.get('selling_point', []), [], text)
    goals = sum(any(cue in text for cue in GOAL_CUES.get(goal, ()))
                for goal in directions.get('goal', []))
    return len(selling), goals


def rank_story_cases(knowledge, directions, selected, limit=6):
    """Prioritize relevant passages over the order of a strategy's source list."""
    linked = {source['source_id'] for card in selected for source in card['sources']}
    relevant = []
    for row in knowledge:
        if STORY not in row.get('content_types', []) or not row.get('sequence'):
            continue
        signals = row['signals']
        excerpts = [part['original_text'] for part in row['sequence']]
        score = (
            sum(any(value in signals.get(key, []) for value in directions.get(key, []))
                for key in ('actual_customer', 'scene', 'opening', 'style')),
            max(passage_score(text, directions) for text in excerpts),
            len(matching_selling_points(directions.get('selling_point', []), signals.get('selling_point', []))),
            row['source_id'] in linked,
        )
        relevant.append((score, row))
    relevant.sort(key=lambda item: item[0], reverse=True)
    return [row for _, row in relevant[:limit]]


def story_references(cases, directions):
    """Keep reusable opening, proof and ending passages beside their verbatim text."""
    references = []
    for row in cases:
        parts = row['sequence']
        narration = source_narration(row['content'])
        main = sorted(parts, key=lambda part: passage_score(part['original_text'], directions), reverse=True)
        support = [part for part in main if passage_score(part['original_text'], directions) > (0, 0)
                   or part['function'] not in STYLE_SEGMENTS]
        choices = {part['order']: part for part in [parts[0], *support[:2], parts[-1]]}
        for order, part in sorted(choices.items()):
            references.append({
                'reference_id': f"{row['source_id']}:{order}",
                'source_id': row['source_id'],
                'title': row['title'].split('#', 1)[0].strip() or row['title'],
                'quote': part['original_text'],
                'function': part['function'],
                'technique': part['technique'],
                'source_narration': narration,
            })
    return references


def story_style_sample(case):
    lines = [line.strip() for line in case['content'].splitlines() if line.strip()]
    return {
        'source_id': case['source_id'],
        'title': case['title'].split('#', 1)[0].strip() or case['title'],
        'content': case['content'],
        'short_lines': len(lines) >= 5 and sum(len(line) <= 30 for line in lines) * 2 >= len(lines),
    }


def bind_story_references(plans, candidates, cases=()):
    by_id = {reference['reference_id']: reference for reference in candidates}
    by_source = {case['source_id']: case for case in cases}
    for plan in plans:
        choices = plan.get('writing_references')
        if not isinstance(choices, list) or not 1 <= len(choices) <= 2:
            raise ValueError('每篇顾客故事须选择一到两段写作参考')
        used = set()
        bound = []
        for choice in choices:
            if not isinstance(choice, dict):
                raise ValueError('写作参考格式不正确')
            identifier = choice.get('reference_id')
            use = choice.get('application')
            if not isinstance(identifier, str) or identifier not in by_id or identifier in used:
                raise ValueError('方案引用了未知或重复的原文片段')
            if not isinstance(use, str) or not use.strip() or len(use.strip()) > 300:
                raise ValueError('每项写作参考须说明在本方案中的用法')
            used.add(identifier)
            bound.append({**by_id[identifier], 'application': use.strip()})
        plan['writing_references'] = bound
        primary = by_source.get(bound[0].get('source_id'))
        if primary:
            plan['style_reference'] = story_style_sample(primary)


def copied_reference_span(content, originals, user_text=''):
    """Find verbatim reference language even when whitespace or punctuation was changed."""
    def normalize(text):
        return ''.join(character for character in unicodedata.normalize('NFKC', text)
                       if character.isalnum()).casefold()

    user_text = normalize(user_text)
    sentences = {normalize(sentence) for sentence in SENTENCE_BREAKS.split(content)}
    normalized = normalize(content)
    spans = {normalized[start:start+MIN_COPY_SPAN] for start in range(len(normalized)-MIN_COPY_SPAN+1)}
    for original in originals:
        for sentence in SENTENCE_BREAKS.split(original):
            text = normalize(sentence)
            if len(text) >= 8 and text in sentences and text not in user_text:
                return text
        text = normalize(original)
        for start in range(len(text)-MIN_COPY_SPAN+1):
            span = text[start:start+MIN_COPY_SPAN]
            if span in spans and span not in user_text:
                return span
    return None
