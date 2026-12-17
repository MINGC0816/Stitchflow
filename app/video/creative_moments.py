"""Score short, continuous action windows on low-resolution decoded frames."""
import json
import subprocess
from pathlib import Path
import cv2
import numpy as np
from app.production.production_media import binary

FPS = 5
VERSION = 4
NOMINAL_LENGTHS = [3.0, 3.4, 2.8, 3.0, 2.8, 2.8]


def features(source):
    cmd = [
        binary('ffmpeg'), '-nostdin', '-loglevel', 'error', '-threads', '3', '-i', str(source),
        '-map', '0:v:0', '-an',
        '-vf', 'fps=5,scale=96:144:force_original_aspect_ratio=increase,crop=96:144,format=gray',
        '-f', 'rawvideo', '-',
    ]
    metrics = []
    prev = None
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as process:
        while True:
            buf = process.stdout.read(96 * 144)
            if len(buf) != 96 * 144:
                break
            frame = np.frombuffer(buf, np.uint8).reshape(144, 96)
            center = frame[14:132, 9:87]
            sharp = cv2.Laplacian(center, cv2.CV_32F).var()
            contrast = center.std()
            exposure = np.mean((center > 12) & (center < 245))
            quality = min(1, sharp / 65) ** .35 * min(1, contrast / 26) * min(1, exposure / .78)
            move = shake = cut = 0
            if prev is not None:
                diff = cv2.absdiff(prev, frame)
                move = float(np.mean(diff[14:132, 9:87] > 14))
                shift, response = cv2.phaseCorrelate(prev.astype('float32'), frame.astype('float32'))
                shake = min(1, np.hypot(*shift) / 9) if response > .22 else 0
                cut = float(diff.mean() > 45 and move > .63)
            metrics.append([float(quality), move, float(shake), cut])
            prev = frame
        if process.wait():
            raise ValueError('解码失败，无法分析动作')
    if not metrics:
        raise ValueError('视频过短，未找到可用画面')
    return metrics


def analyze(source, cache, digest):
    import os
    path = cache / f'{digest}.motion1.json'
    if path.exists():
        try:
            raw = path.read_text(encoding='utf-8').strip()
            if raw:
                return json.loads(raw)
        except Exception:
            pass
        path.unlink(missing_ok=True)
    data = features(source)
    temp = path.with_suffix('.tmp')
    payload = json.dumps(np.round(data, 4).tolist())
    with temp.open('w', encoding='utf-8') as fh:
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())
    temp.replace(path)
    return data


def _real_cuts(frame):
    """Filter out false scene-cut flags caused by sustained foreground motion (e.g. walking past camera/door)."""
    n = len(frame)
    if n == 0:
        return np.zeros(0, dtype=bool)
    raw = frame[:, 3] > 0
    mv = frame[:, 1]
    out = np.zeros(n, dtype=bool)
    for i in range(n):
        if not raw[i]:
            continue
        # Clusters of cut flags within ±2 frames indicate continuous large foreground movement, not an edit cut.
        if raw[max(0, i - 2):min(n, i + 3)].sum() >= 2:
            continue
        prev_m = mv[i - 1] if i > 0 else 0.0
        next_m = mv[i + 1] if i + 1 < n else 0.0
        if prev_m >= 0.45 and next_m >= 0.45:
            continue
        out[i] = True
    return out


def active_span(frame, lo, hi, stage, duration):
    """Trim opening static/preparation motion and dead ending pauses inside [lo, hi]."""
    n = len(frame)
    lo = max(0.0, float(lo))
    hi = min(float(duration), float(hi))
    if n == 0 or stage == 0 or hi - lo < 2.2:
        return round(lo, 3), round(hi, 3)
    lo_idx = max(0, min(n - 1, round(lo * FPS)))
    hi_idx = max(lo_idx + 1, min(n, round(hi * FPS)))
    mv = frame[lo_idx:hi_idx, 1]
    if len(mv) < 10:
        return round(lo, 3), round(hi, 3)
    peak = float(np.percentile(mv, 85))
    if peak < 0.05:
        return round(lo, 3), round(hi, 3)
    # Stage 1 (拉衣服展示) needs stronger sustained motion to skip hand-reaching/positioning prep.
    ratio = 0.62 if stage == 1 else 0.45
    thresh = max(0.07, min(0.16, peak * ratio))
    run_len = 3  # 0.6s of continuous motion confirms real action onset (not a 0.2s twitch)
    min_frames = max(9, round(1.8 * FPS))  # preserve at least 1.8s of usable footage

    # Trim opening preparation
    trim_start = 0
    for i in range(0, len(mv) - run_len + 1):
        if np.all(mv[i:i + run_len] >= thresh):
            trim_start = i
            break
    # Trim dead tail pause
    tail_thresh = thresh * 0.78
    trim_end = len(mv)
    while trim_end - trim_start > min_frames and mv[trim_end - 1] < tail_thresh:
        trim_end -= 1
    if trim_end - trim_start < min_frames:
        return round(lo, 3), round(hi, 3)

    new_lo = max(lo, round((lo_idx + trim_start) / FPS, 3))
    new_hi = min(hi, float(duration), round((lo_idx + trim_end) / FPS, 3))
    if new_hi - new_lo < 1.6:
        return round(lo, 3), round(hi, 3)
    return new_lo, new_hi


def safe_bounds(frame, start, end, lo, hi, duration, verified=False):
    """Expand a window to the largest cut-free, usable-quality span inside [lo, hi]."""
    n = len(frame)
    if n == 0:
        return round(float(lo), 3), round(float(hi), 3)
    cuts = _real_cuts(frame)
    lo_idx = max(0, min(n - 1, round(lo * FPS)))
    hi_idx = max(lo_idx + 1, min(n, round(hi * FPS)))
    s_idx = max(lo_idx, min(hi_idx - 1, round(start * FPS)))
    e_idx = max(s_idx + 1, min(hi_idx, round(end * FPS)))
    left = s_idx
    while left > lo_idx:
        prev = left - 1
        if not verified and (cuts[left] or frame[prev, 0] < .12):
            break
        left = prev
    right = e_idx
    while right < hi_idx:
        if not verified and (cuts[right] or frame[right, 0] < .12):
            break
        right += 1
    safe_start = max(float(lo), round(left / FPS, 3))
    safe_end = min(float(hi), float(duration), round(right / FPS, 3))
    if safe_end <= safe_start:
        safe_start, safe_end = round(float(start), 3), round(float(end), 3)
    return safe_start, safe_end


def select_windows(metrics, duration, stage, segments, max_windows=12, nominal_override=None):
    scores = []
    frame = np.asarray(metrics)
    cuts = _real_cuts(frame)
    nominal = float(nominal_override) if nominal_override else NOMINAL_LENGTHS[stage]
    for seg in segments or [dict(start=0, end=duration, tags=[])]:
        lo = max(0.0, float(seg['start']))
        hi = min(float(duration), float(seg['end']))
        if hi - lo < .65:
            continue
        if not seg.get('verified'):
            lo, hi = active_span(frame, lo, hi, stage, duration)
        length = min(nominal, hi - lo)
        step = .2 if hi - lo <= 25 else .4
        starts = list(np.arange(lo, hi - length, step)) + [hi - length]
        for start in starts:
            first = round(start * FPS)
            span = frame[first:first + max(3, round(length * FPS))]
            if len(span) < 3:
                continue
            q, m, s, _ = span.T
            span_cuts = cuts[first:first + len(span)]
            if q.mean() < .15 or (span_cuts[1:].any() and not seg.get('verified')):
                continue
            activity = np.minimum(m / .12, 1)
            still = np.mean(m < .012)
            if stage and still > .78 and not seg.get('verified'):
                continue
            if stage == 0:
                value = .70 * q.mean() + .30 * activity.mean() - .40 * s.mean()
            elif stage == 5:
                # Stage 5 (顾客离店): prefer the actual push-door & walk-out climax near the end,
                # rather than static doorway posing at the start.
                value = (
                    .30 * q.mean()
                    - .12 * float(span_cuts[1:].mean())
                    + .35 * activity.mean()
                    + .25 * float(np.mean(m >= 0.45))
                    - .06 * s.mean()
                    + .40 * (start + length) / max(duration, .1)
                )
            else:
                value = (
                    .35 * q.mean() - .12 * float(span_cuts[1:].mean())
                    + .45 * activity.mean()
                    + .20 * np.mean((m > .025) & (m < .55))
                    - .18 * s.mean() - .25 * np.mean(m > .65)
                )
            if stage == 1 and len(m) >= 3:
                # Strongly reward starting directly in motion (skipping staged/posed opening frames).
                lead_m = float(m[:3].mean())
                if lead_m >= .12:
                    value += .18
                elif lead_m < .06:
                    value -= .25
            if seg.get('verified'):
                value += .35
            tags = list(seg.get('tags') or [])
            tags.append('连续动作' if still < .35 else '稳定画面')
            if q.mean() > .75:
                tags.append('细节清晰')
            s_lo, s_hi = safe_bounds(frame, start, start + length, lo, hi, duration, bool(seg.get('verified')))
            item = dict(
                start=round(float(start), 3),
                end=round(float(start + length), 3),
                safe_start=s_lo,
                safe_end=s_hi,
                score=round(float(value), 3),
                tags=list(dict.fromkeys(tags)),
                verified=bool(seg.get('verified')),
            )
            if seg.get('clip_id'):
                item['clip_id'] = seg['clip_id']
            if seg.get('visual'):
                item['visual'] = seg['visual']
            scores.append(item)
    selected = []
    ordered = sorted(scores, key=lambda x: -x['score'])
    representatives = {}
    for item in ordered:
        key_tags = tuple(t for t in item['tags'] if t not in ('细节清晰', '连续动作', '稳定画面'))
        key = (item.get('clip_id', ''), key_tags)
        representatives.setdefault(key, item)
    for item in [*representatives.values(), *ordered]:
        if all(min(item['end'], r['end']) - max(item['start'], r['start']) < .35 for r in selected):
            selected.append(item)
        if len(selected) >= max_windows:
            break
    if not selected and duration >= 1.0:
        a_lo, a_hi = active_span(frame, 0.0, duration, stage, duration)
        length = min(nominal, max(1.0, a_hi - a_lo))
        start = max(a_lo, a_hi - length) if stage == 5 else a_lo
        selected.append(dict(
            start=round(float(start), 3),
            end=round(float(min(a_hi, start + length)), 3),
            safe_start=a_lo,
            safe_end=a_hi,
            score=0.5,
            tags=['稳定画面'],
            verified=False,
        ))
    return selected


def source_segments(database, digest, stage):
    """Reuse human-approved sequence reviews first, then VLM time-coded descriptions."""
    import sqlite3
    from contextlib import closing
    if not database.exists():
        return []
    role_for_stage = {1: ('pull', '拖拉展示'), 2: ('iron', '蒸汽熨烫'), 3: ('fold', '折叠整理')}
    with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as db:
        # 1. Prefer human-approved sequence_role intervals from material_clip_reviews!
        if stage in role_for_stage:
            wanted_role, role_tag = role_for_stage[stage]
            rev_rows = db.execute(
                """SELECT m.body FROM material_clip_reviews m
                   JOIN video_assets a ON a.id=m.asset_id WHERE a.fingerprint=?""",
                (digest,),
            ).fetchall()
            approved = []
            for (body_s,) in rev_rows:
                b = json.loads(body_s or '{}')
                if b.get('status') == 'approved' and b.get('sequence_role') == wanted_role:
                    s_ms = int(b.get('start_ms') or 0)
                    e_ms = int(b.get('end_ms') or 0)
                    if e_ms - s_ms >= 700:
                        tags = [t for t in [b.get('outfit_id', ''), role_tag] if t]
                        approved.append(dict(start=s_ms / 1000, end=e_ms / 1000, tags=tags, verified=True))
            if approved:
                return approved

        # 2. Fallback to VLM clip descriptions in production_visual_clips.
        vocabulary = [
            ('陈列', '橱窗', '门店', '试穿', '环境', '挂衣', '货架'),
            ('提起', '展开', '拉开', '拖动', '平铺', '展示', '面料', '细节', '翻看', '上身'),
            ('蒸汽', '喷头', '挂烫', '熨烫'),
            ('折叠', '收折', '叠衣', '叠放', '收袖', '对折', '压平', '装入', '封口', '袋口', '装袋', '打包'),
            ('收银', '扫码', '付款', '条码', '核对', '现金', '结账'),
            ('提袋', '迈过', '走出', '玻璃门', '离店', '推门'),
        ][stage]
        rows = db.execute(
            """SELECT c.start_ms,c.end_ms,c.body FROM production_visual_clips c
               JOIN video_assets a ON a.id=c.asset_id WHERE a.fingerprint=?""",
            (digest,),
        ).fetchall()
    result = []
    for start, end, body in rows:
        desc = json.loads(body).get('visual_content', '')
        tags = [word for word in vocabulary if word in desc]
        if tags and end - start >= 700:
            result.append(dict(start=start / 1000, end=end / 1000, tags=tags, verified=False, visual=desc))
    return result
