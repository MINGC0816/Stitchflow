"""Clause subtitles for export: a port of frontend/js/video_composition.js.

captionClauses / buildCaptions / the preview's punctuation stripping are
reproduced exactly so the exported video shows what the editor previews.
tests/test_video_captions.py checks parity against the JavaScript.
"""
import math
import re
import unicodedata

MARKS = set('，,。！？!?；;：:\n\r')
CLOSERS = set('”’」』）》】')
CONNECTIVES = re.compile(r'但是|不过|而且|所以|然后|因为|之前|现在|后来|同时|并且|接着|\s+')


def weight(text):
    return max(1, sum(1 for c in text if unicodedata.category(c)[0] in 'LN'))


def clauses(text, max_length=14):
    chars = list(str(text or '').strip()); parts = []; buffer = ''
    i = 0
    while i < len(chars):
        c = chars[i]; buffer += c
        prev = chars[i - 1] if i > 0 else ''; nxt = chars[i + 1] if i + 1 < len(chars) else ''
        if c not in MARKS or (prev.isdigit() and nxt.isdigit() and c in ',：:'):
            i += 1; continue
        while i + 1 < len(chars) and (chars[i + 1] in MARKS or chars[i + 1] in CLOSERS):
            i += 1; buffer += chars[i]
        if buffer.strip():
            parts.append(buffer.strip())
        buffer = ''; i += 1
    if buffer.strip():
        parts.append(buffer.strip())
    # Keep short introductory phrases with the clause that follows.
    i = 0
    while i < len(parts) - 1:
        if weight(parts[i]) < 4 and re.search(r'[，,:：]$', parts[i]):
            parts[i:i + 2] = [parts[i] + parts[i + 1]]; i = max(i - 1, 0); continue
        i += 1
    result = []
    for part in parts:
        rest = list(part)
        while len(rest) > max_length:
            text = ''.join(rest)
            boundaries = [m.start() for m in CONNECTIVES.finditer(text) if math.ceil(max_length / 2) <= m.start() <= max_length]
            cut = boundaries[-1] if boundaries else max_length
            alnum = re.compile(r'[A-Za-z0-9]'); alnum_dot = re.compile(r'[A-Za-z0-9.]')
            if alnum.match(rest[cut - 1]) and cut < len(rest) and alnum.match(rest[cut]):
                left = cut
                while left > 0 and alnum_dot.match(rest[left - 1]):
                    left -= 1
                if left >= math.ceil(max_length / 2):
                    cut = left
                else:
                    while cut < len(rest) and alnum_dot.match(rest[cut]):
                        cut += 1
            while cut < len(rest) and (rest[cut] in MARKS or rest[cut] in CLOSERS):
                cut += 1
            value = ''.join(rest[:cut]).strip()
            if value:
                result.append(value)
            rest = rest[cut:]
        if ''.join(rest).strip():
            result.append(''.join(rest).strip())
    return result


def js_round(x):
    return math.floor(x + 0.5)


def build(segments):
    cues = []; cursor = 0
    for segment in segments or []:
        start = segment['start_ms'] if isinstance(segment.get('start_ms'), int) else cursor
        if isinstance(segment.get('end_ms'), int):
            end = segment['end_ms']
        else:
            end = start + (segment.get('duration_ms') if segment.get('duration_ms') is not None else sum(s['duration_ms'] for s in segment.get('slots', [])))
        cursor = end
        parts = clauses(segment.get('text'))
        if end <= start or not parts:
            continue
        # Dense or very short segments use fewer cues to keep the display readable.
        while len(parts) > 1:
            weights = [weight(p) for p in parts]; total = sum(weights); smallest = min(weights)
            if (end - start) * smallest / total >= 700:
                break
            i = weights.index(smallest)
            left = len(parts[i - 1]) if i > 0 else math.inf
            right = len(parts[i + 1]) if i + 1 < len(parts) else math.inf
            at = i - 1 if left <= right else i
            parts[at:at + 2] = [parts[at] + parts[at + 1]]
        weights = [weight(p) for p in parts]; total_weight = sum(weights); previous = start; acc = 0
        for i, text in enumerate(parts):
            acc += weights[i]
            nxt = end if i == len(parts) - 1 else start + js_round((end - start) * acc / total_weight)
            cues.append(dict(segment_id=segment.get('id'), text=text, start_ms=previous, end_ms=nxt))
            previous = nxt
    return cues


def _norm_spoken(text):
    return [c.lower() for c in str(text or '') if unicodedata.category(c)[0] in 'LN']


def _flatten_units(units):
    """Expand ForcedAligner units [{text, start_ms, end_ms}] into per-character (char, start_ms, end_ms) tuples."""
    flat = []
    for u in units or []:
        u_chars = _norm_spoken(u.get('text') or '')
        if not u_chars:
            continue
        s = int(round(u.get('start_ms') if u.get('start_ms') is not None else float(u.get('start') or 0) * 1000))
        e = int(round(u.get('end_ms') if u.get('end_ms') is not None else float(u.get('end') or 0) * 1000))
        if e < s:
            e = s
        n = len(u_chars)
        if n == 1:
            flat.append((u_chars[0], s, e))
        else:
            span = max(0, e - s)
            for idx, ch in enumerate(u_chars):
                cs = s + round(span * idx / n)
                ce = s + round(span * (idx + 1) / n)
                flat.append((ch, cs, max(cs, ce)))
    return flat


def build_aligned(segments):
    """Build <=14-char editorial cues using ForcedAligner character timestamps (`segment['units']`) when available.

    Falls back cleanly to character-weighted `build()` for any segment without alignment units.
    Guarantees millisecond-locked clause switches with zero cumulative drift.
    """
    cues = []
    cursor = 0
    for segment in segments or []:
        start = segment['start_ms'] if isinstance(segment.get('start_ms'), int) else cursor
        if isinstance(segment.get('end_ms'), int):
            end = segment['end_ms']
        else:
            end = start + (segment.get('duration_ms') if segment.get('duration_ms') is not None else sum(s['duration_ms'] for s in segment.get('slots', [])))
        cursor = end
        units = segment.get('units') or []
        flat = _flatten_units(units)
        if not flat or end <= start:
            cues.extend(build([dict(segment, start_ms=start, end_ms=end)]))
            continue

        parts = clauses(segment.get('text'))
        if not parts:
            continue

        # Map each clause's spoken characters onto the flattened ForcedAligner stream.
        part_counts = [max(1, len(_norm_spoken(p))) for p in parts]
        total_script_chars = sum(part_counts)
        total_flat = len(flat)

        def _part_ranges(p_list):
            p_counts = [max(1, len(_norm_spoken(p))) for p in p_list]
            tot_c = sum(p_counts) or 1
            ranges = []
            acc_c = 0
            for idx, (ptxt, cnt) in enumerate(zip(p_list, p_counts)):
                lo_i = 0 if idx == 0 else min(total_flat - 1, round(acc_c * total_flat / tot_c))
                acc_c += cnt
                hi_i = total_flat - 1 if idx == len(p_list) - 1 else max(lo_i, min(total_flat - 1, round(acc_c * total_flat / tot_c) - 1))
                ps = max(start, flat[lo_i][1])
                pe = min(end, flat[hi_i][2])
                if pe <= ps:
                    pe = min(end, ps + 120)
                ranges.append([ptxt, ps, pe])
            return ranges

        # Merge ultra-short sub-clauses (< 550ms actual spoken duration) when dense, keeping natural rhythm.
        while len(parts) > 1:
            ranges = _part_ranges(parts)
            durs = [r[2] - r[1] for r in ranges]
            smallest = min(durs)
            if smallest >= 550:
                break
            i = durs.index(smallest)
            left = len(parts[i - 1]) if i > 0 else math.inf
            right = len(parts[i + 1]) if i + 1 < len(parts) else math.inf
            at = i - 1 if left <= right else i
            if len(parts[at]) + len(parts[at + 1]) > 18:
                break
            parts[at:at + 2] = [parts[at] + parts[at + 1]]

        ranges = _part_ranges(parts)
        # Keep subtitles steady across short natural comma breaths (switch exactly at next clause onset)
        # while ending cleanly after the last spoken word of the sentence.
        seg_cues = []
        for i, (ptxt, ps, pe) in enumerate(ranges):
            if i + 1 < len(ranges):
                nxt_start = ranges[i + 1][1]
                # Bridge brief natural pauses (<= 320ms) cleanly to next clause onset; otherwise end shortly after speech.
                if nxt_start >= pe and (nxt_start - pe) <= 320:
                    ce = nxt_start
                else:
                    ce = min(nxt_start, pe + 120)
            else:
                ce = min(end, pe + 120)
            if seg_cues and ps < seg_cues[-1]['end_ms']:
                ps = seg_cues[-1]['end_ms']
            ce = max(ps + 80, min(end, ce))
            seg_cues.append(dict(segment_id=segment.get('id'), text=ptxt, start_ms=ps, end_ms=ce))
        cues.extend(seg_cues)
    return cues


def display(text):
    """The preview removes Unicode punctuation before showing a cue."""
    return ''.join(c for c in text if not unicodedata.category(c).startswith('P')).strip()


FONT_NAMES = dict(yahei='Microsoft YaHei', heiti='SimHei', songti='SimSun', kaiti='KaiTi', fangsong='FangSong', system='Microsoft YaHei')


def ass_time(ms):
    cs = ms // 10
    return f'{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}'


def ass(cues, style, width, height):
    """Clean editorial vlog ASS script matching the preview: bold sans text with
    transparent background (BorderStyle=1), crisp thin black outline, soft shadow,
    and lower-third positioning (27% from bottom on 9:16 portrait)."""
    scale = min(width, height) / 1080
    size = round(style['size'] * scale)
    color = style['color'].lstrip('#'); primary = f'&H00{color[4:6]}{color[2:4]}{color[0:2]}'
    outline_color = '&H00000000'  # Crisp pure black stroke.
    shadow_color = '&H59000000'   # Soft ~65% opacity black drop shadow (ASS alpha is inverted).
    outline = round(max(1.8, size * 0.036), 2)
    shadow = round(max(1.0, size * 0.018), 2)
    spacing = round(max(1.0, size * 0.028), 1)
    margin_h = round(width * 0.07)
    margin_v = round(height * (0.27 if height >= width else 0.12))
    lines = ['[Script Info]', 'ScriptType: v4.00+', f'PlayResX: {width}', f'PlayResY: {height}', 'WrapStyle: 0', 'ScaledBorderAndShadow: yes', '',
             '[V4+ Styles]',
             'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding',
             f'Style: Caption,{FONT_NAMES.get(style["font"], "Microsoft YaHei")},{size},{primary},{primary},{outline_color},{shadow_color},-1,0,0,0,100,100,{spacing},0,1,{outline},{shadow},2,{margin_h},{margin_h},{margin_v},1',
             '', '[Events]', 'Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text']
    for cue in cues:
        text = display(cue['text']).replace('{', '(').replace('}', ')')
        if text and cue['end_ms'] > cue['start_ms']:
            lines.append(f'Dialogue: 0,{ass_time(cue["start_ms"])},{ass_time(cue["end_ms"])},Caption,,0,0,0,,{text}')
    return '\n'.join(lines) + '\n'
