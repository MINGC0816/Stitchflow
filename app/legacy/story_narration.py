"""Narration and direct-speech checks for the shop's customer stories."""

import re


QUOTED = re.compile(r'“([^”\n]+)”|「([^」\n]+)」|『([^』\n]+)』|"([^"\n]+)"')
SPOKEN_PREFIX = re.compile(r'(?:说|问|回答|答道|喊|念|嘀咕|来了一句|接了一句)(?:了?一句)?\s*[:：，,]?\s*$')
SPOKEN_LINE = re.compile(
    r'(?:^|[。！？；\n])\s*(?:顾客|客人|店主|店员|老板娘|姐姐|妹妹|我|她|他)\s*[:：]\s*([^\n]+)'
    r'|(?:说|问|答|道|喊|嘀咕)\s*[:：]\s*([^“「『"\s][^。！？\n]*)'
)
OTHER_VIEWPOINT = re.compile(r'第三人称|旁观者视角|顾客(?:的)?(?:视角|第一人称|自述|口吻|独白)')
DIALOGUE_FORMAT = re.compile(
    r'(?:用|采用|写成|改成|安排|加入|加上|增加|写|保留|以|来一段)'
    r'\s*(?:一两句|几句|一句|一段|直接|一点|少量|真实的|人物|顾客|店主|点|一些|更多)*'
    r'\s*(?:对白|对话|台词|原话|直接引语)'
)
NEGATION = re.compile(r'不(?:要|用|必|能|想|加|写|宜)|别|禁止|避免|拒绝|减少|去掉|去除|删掉|删除|少用|取消')
REQUEST_PARTS = re.compile(r'[，,。；;！？\n]+')


def direct_speech(text):
    """Find marked dialogue while allowing ordinary quoted labels such as 「老钱风」."""
    results = []
    for match in QUOTED.finditer(text):
        quote = next(group for group in match.groups() if group is not None).strip()
        before = text[:match.start()].rstrip()
        after = text[match.end():].lstrip()
        leading_line = not before or before[-1] in '。！？!?' or '\n' in text[len(before):match.start()]
        speaker_follows = re.match(r'[，,]?\s*(?:我|她|他|顾客|店员|店主)\s*(?:说|问|答|回)', after)
        if before.endswith(('：', ':')) or SPOKEN_PREFIX.search(before) or speaker_follows:
            results.append(quote)
        elif leading_line and (len(quote) >= 7 or quote.endswith(('。', '！', '？', '!', '?'))):
            results.append(quote)
    for match in SPOKEN_LINE.finditer(text):
        line = next(group for group in match.groups() if group is not None).strip()
        if not line.startswith(('“', '「', '『', '"')):
            results.append(line)
    return list(dict.fromkeys(results))


def narration_policy(requirements):
    clauses = [clause for clause in REQUEST_PARTS.split(requirements) if not NEGATION.search(clause)]
    return {
        'store_first_person': not any(OTHER_VIEWPOINT.search(clause) for clause in clauses),
        'allow_new_dialogue': any(DIALOGUE_FORMAT.search(clause) for clause in clauses),
    }


def source_narration(text):
    narration = SPOKEN_LINE.sub('', QUOTED.sub('', text))
    return {'uses_store_voice': bool(re.search(r'(?<!自)我|咱(?:们|家)', narration)),
            'marked_direct_quotes': len(direct_speech(text))}


def narration_problems(content, policy, source_text=''):
    issues = []
    if not policy['allow_new_dialogue'] and any(quote not in source_text for quote in direct_speech(content)):
        issues.append('正文出现新增的顾客或店员直接台词。改成店主转述、自己的观察或人物动作，开头和结尾也不要用编出的台词。')
    if policy['store_first_person'] and not source_narration(content)['uses_store_voice']:
        issues.append('正文缺少店主或店员的讲述视角。开场从自己的接待回忆讲起，后文用自己的观察和顾客行动推进。')
    return issues
