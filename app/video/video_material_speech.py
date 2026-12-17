"""每款取一段连续口播：一次讲完一件衣服，而不是东拼一句西凑一句。

The recordings are themselves continuous monologues ("这个卫衣偏大一点…然后外面
给搭了一个蓝色羽绒服…"), so the natural unit is a RUN of adjacent clauses, not a
randomly chosen single sentence. A shot therefore takes consecutive clauses from
one recording, starting near the beginning of the speech, and stops before the
closing line ("这三件打包带走了哈") except on the final packing beat.

That keeps each beat internally coherent and keeps the closing sentence where it
belongs — at the very end of the video.
"""
MIN_TAIL_MS = 120
MIN_LEAD_MS = 100
MIN_CLAUSE_MS = 1000
MAX_RUN_MS = 26000

CLOSING = ('打包飞走', '飞走了', '下午就走', '就走喽', '这三套哈', '这三件哈', '这两件',
           '这三套', '这四件', '带走', '带走了', '装起来', '结账', '买单')
OPENING = ('开始配货', '先来一件', '给一个', '咱家一个', '今天新到', '来一件', '这个小姐',
           '这个卫衣', '这是一个', '咱家一个三年')


def merged(segments):
    """Rejoin only the rows the aligner split mid-word (…游走 / 了。)."""
    rows = []
    for seg in segments:
        start, end = int(seg['start_ms']), int(seg['end_ms'])
        text = str(seg.get('text') or '').strip()
        if not text or end <= start:
            continue
        if rows and start - rows[-1]['end_ms'] <= 300:
            tail = rows[-1]['text'].strip()
            dangling = len(tail) <= 6 and not tail.endswith(('，', ',', '。', '！', '？'))
            continuation = len(text) <= 4 and text.startswith(('了', '。', '的'))
            if dangling or continuation:
                rows[-1]['end_ms'] = end
                rows[-1]['text'] += text
                continue
        rows.append(dict(start_ms=start, end_ms=end, text=text))
    return rows


def is_closing(text):
    return any(word in (text or '') for word in CLOSING)


def is_opening(text):
    return any(word in (text or '') for word in OPENING)


def runs(segments, duration_ms=0):
    """Every contiguous run of clauses that reads as one continuous passage."""
    rows = merged(segments)
    usable = []
    for index, seg in enumerate(rows):
        if duration_ms and seg['end_ms'] > duration_ms + 400:
            continue
        if seg['end_ms'] - seg['start_ms'] < MIN_CLAUSE_MS * 0.4:
            continue
        usable.append(dict(seg, index=index, last=index == len(rows) - 1,
                           closing=is_closing(seg['text']),
                           opening=is_opening(seg['text'])))
    out = []
    for start in range(len(usable)):
        for end in range(start, len(usable)):
            run = usable[start:end + 1]
            # 一段里不能夹着收尾句，除非这段本身就是收尾（由 prefer 决定）。
            if any(c['closing'] for c in run[:-1]):
                break
            length = run[-1]['end_ms'] - run[0]['start_ms']
            if length > MAX_RUN_MS:
                break
            lead = max(0, run[0]['start_ms'] - MIN_LEAD_MS)
            tail = run[-1]['end_ms'] + MIN_TAIL_MS
            # 下一句紧邻时不能把气口伸进下一句，否则等于切在句子中间。
            if end + 1 < len(usable):
                tail = min(tail, usable[end + 1]['start_ms'])
            if duration_ms:
                tail = min(tail, duration_ms)
            out.append(dict(start_ms=lead, end_ms=tail, length=tail - lead,
                            first=run[0]['index'], clauses=len(run),
                            text=' '.join(c['text'] for c in run),
                            opening=run[0]['opening'], closing=run[-1]['closing'],
                            starts_at=run[0]['start_ms']))
    return out


def choose(pool, want_ms, prefer):
    """Prefer a run that starts at the beginning of what the person is saying."""
    if prefer == 'closing':
        # 收尾段必须整段收完整：挑「结尾就是收尾句」的段落，并从该段最早处开始。
        closing = [c for c in pool if c['closing']]
        if closing:
            longest = max(c['length'] for c in closing)
            head = [c for c in closing if c['length'] >= longest * 0.6]
            return max(head, key=lambda c: (c['clauses'], c['length']))
        return max(pool, key=lambda c: (c['clauses'], c['length']))
    usable = [c for c in pool if not c['closing']]
    if not usable:
        usable = [c for c in pool if True]
    # 任何非收尾段都必须从该素材口播的开头讲起：这样每一段都是「这一件衣服」
    # 的介绍开头，而不是从素材中段突然插进一句无关的话。
    if prefer == 'opening':
        head = [c for c in usable if c['opening']] or usable
        earliest = min(c['starts_at'] for c in head)
        head = [c for c in head if c['starts_at'] <= earliest + 800]
        return min(head, key=lambda c: (abs(c['length'] - want_ms), c['starts_at']))
    earliest = min(c['starts_at'] for c in usable)
    head = [c for c in usable if c['starts_at'] <= earliest + 800]
    return min(head, key=lambda c: (abs(c['length'] - want_ms), c['starts_at']))


def snap(segments, duration_ms, want_ms, min_ms=None, prefer='detail', single_clause=False, max_ms=None):
    """One whole clause (single_clause) or one continuous passage (default).

    single_clause 用于快节奏段：只取一个完整从句，天然就是一句「讲货」，
    不把连续讲解拼成一大段，贴近 Laisen 的高频短切。
    """
    candidates = runs(segments, duration_ms)
    if single_clause:
        pool = [c for c in candidates if c['clauses'] == 1 and c['length'] >= (min_ms or 900)]
        compact = [c for c in pool if max_ms and c['length'] <= max_ms]
        if compact:
            pool = compact
        elif not pool:
            pool = [c for c in candidates if c['clauses'] == 1 and c['length'] >= 900]
    else:
        pool = [c for c in candidates if c['length'] >= (min_ms or MIN_CLAUSE_MS)]
        if not pool:
            pool = [c for c in candidates if c['length'] >= 800]
    if not pool:
        return 0, 0, False, ''
    best = choose(pool, want_ms, prefer)
    return best['start_ms'], best['end_ms'], True, best['text']


def plan_windows(shots, transcripts, want_of, min_of=None, prefer_of=None, single_of=None, max_of=None):
    """Snap each shot to a whole clause or a passage, then re-time the timeline."""
    snapped = 0
    for shot in shots:
        data = transcripts.get(shot['asset_id']) or {}
        want = want_of(shot)
        limit = shot.get('asset_duration_ms') or shot.get('end_ms') or 0
        prefer = prefer_of(shot) if prefer_of else 'detail'
        single = single_of(shot) if single_of else False
        maximum = max_of(shot) if max_of else None
        segments = data.get('segments') or []
        lower = 0
        window = shot.get('speech_window')
        if window:
            lower, upper = window
            limit = upper - lower
            segments = [dict(row, start_ms=row['start_ms'] - lower, end_ms=row['end_ms'] - lower)
                        for row in segments if lower <= row['start_ms'] < row['end_ms'] <= upper]
        start, end, did, text = snap(segments, limit, want,
                                     (min_of(shot) if min_of else None), prefer, single)
        if not did:
            shot['spoken'] = ''
            if not window:
                shot['speech_missing'] = True
            continue
        shot['source_start_ms'] = start + lower
        shot['source_end_ms'] = end + lower
        shot['spoken'] = text
        snapped += 1
        frames = max(15, round((end - start) * 30 / 1000))
        shot['shot_ms'] = end - start
        shot['frames'] = frames
        shot['duration_ms'] = round(frames * 1000 / 30)
    kept = [shot for shot in shots if not shot.get('speech_missing')]
    cursor = 0
    for shot in kept:
        shot['start_ms'] = cursor
        shot['end_ms'] = cursor + shot['duration_ms']
        cursor += shot['duration_ms']
    return kept, snapped
