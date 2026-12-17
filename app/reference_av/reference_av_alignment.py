"""Deterministic intersection of independent video and transcript timelines."""
import math


def transcript_intervals(transcript, duration_ms, valid=True, *, strict=False):
    if not transcript:
        return [], 'missing', ['尚无转写结果；仅分析画面，不能视为无口播。']
    if not valid:
        return [], 'stale', ['转写与当前视频文件不一致；请先重新转写。']
    status = transcript.get('status')
    if status == 'no_speech':
        return [], 'no_speech', []
    if status != 'done':
        return [], 'missing', ['转写未完成；音画对齐不可用。']
    segments, warnings = [], []
    for s in transcript.get('segments', []):
        try:
            a, b = float(s['start']), float(s['end'])
            if not math.isfinite(a) or not math.isfinite(b):
                raise ValueError()
            start, end = round(a * 1000), round(b * 1000)
            if start < 0 or end <= start or start >= duration_ms or end > duration_ms + (0 if strict else 200):
                raise ValueError()
            if end > duration_ms:
                warnings.append(f'口播 {s["seq"]} 末端超出视频不足200ms，已截至视频结束。')
                end = duration_ms
            segments.append(dict(segment_id=f'T{s["seq"]}', seq=s['seq'], start_ms=start,
                                 end_ms=end, text=s['corrected_text'] if s.get('corrected_text') is not None else s['raw_text'],
                                 raw_text=s['raw_text'], corrected_text=s.get('corrected_text')))
        except (ValueError, TypeError, KeyError, OverflowError):
            warnings.append(f'口播 {s.get("seq", "?")} 时间无效，未参与对齐。')
    if transcript.get('corrected_text') and not any(s.get('corrected_text') is not None for s in segments):
        warnings.append('存在全文修正；未将全文修正自动分配到原时间区间。')
    return sorted(segments, key=lambda s: (s['start_ms'], s['end_ms'])), ('partial' if warnings and any('无效' in w for w in warnings) else 'done') if segments else 'missing', warnings


def align(shots, segments):
    rows = []
    for shot in shots:
        for seg in segments:
            a = max(shot['start_ms'], seg['start_ms'])
            b = min(shot['end_ms'], seg['end_ms'])
            if a < b:
                rows.append(dict(shot_id=shot['shot_id'], segment_id=seg['segment_id'], start_ms=a,
                                 end_ms=b, duration_ms=b-a))
    return rows
