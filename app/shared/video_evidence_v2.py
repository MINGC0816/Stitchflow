"""Versioned, local-only frame evidence shared by reference and Raw workflows."""
import bisect
import json
import math
import re
from fractions import Fraction
from pathlib import Path

from app.production.production_media import binary, run, probe, fingerprint
from app.reference_av.reference_av_media import scan as scene_scan, extract

VERSION = 'v2.0.preprocess'


def settings(body):
    config = dict(version=VERSION, detector='ffmpeg', threshold=body.get('threshold', .30),
                  interval_ms=body.get('interval_ms', 1000), long_edge=body.get('long_edge', 768),
                  quality=3, max_frames=5000)
    if body.get('version', VERSION) != VERSION or body.get('detector', 'ffmpeg') not in ('ffmpeg', 'auto'):
        raise ValueError('V2预处理仅支持明确的FFmpeg检测')
    if (type(config['threshold']) not in (int, float) or not math.isfinite(config['threshold'])
            or not .05 <= config['threshold'] <= .9):
        raise ValueError('场景阈值无效')
    if type(config['interval_ms']) is not int or not 200 <= config['interval_ms'] <= 10000:
        raise ValueError('采样间隔须为200～10000ms')
    if type(config['long_edge']) is not int or config['long_edge'] not in (512, 768):
        raise ValueError('长边须为512或768')
    return config


def frame_time(frame):
    return Fraction(frame['relative_pts']) * Fraction(frame['time_base']) * 1000


def decode_index(path):
    """Join actual ffprobe PTS to FFmpeg scene scores by decoded frame identity."""
    data = json.loads(run([binary('ffprobe'), '-v', 'error', '-select_streams', 'v:0',
        '-show_frames', '-show_streams', '-show_entries',
        'stream=time_base,duration_ts,start_pts:frame=pts,best_effort_timestamp,duration,pkt_duration',
        '-of', 'json', str(path)], 1200))
    stream = data['streams'][0]
    time_base = Fraction(stream['time_base'])
    source = data.get('frames', [])
    if not source or len(source) > 1_000_000:
        raise ValueError('视频无帧或超过100万解码帧限制')
    scores = scene_scan(path)
    if len(scores) != len(source):
        raise ValueError('FFprobe与FFmpeg实际解码帧数不一致')
    origin = int(source[0].get('pts', source[0].get('best_effort_timestamp')))
    frames = []
    for i, (row, score) in enumerate(zip(source, scores)):
        pts = int(row.get('pts', row.get('best_effort_timestamp')))
        if i and pts < frames[-1]['pts']:
            raise ValueError('真实PTS不是显示顺序，无法可靠抽帧')
        relative = pts-origin
        frames.append(dict(index=i, frame_index=i, pts=pts, relative_pts=relative,
                           time_base=str(time_base), timestamp_ms=round(relative*time_base*1000),
                           score=score['score']))
    # Use the last decoded frame's actual duration, or the verified stream end.
    last_duration = source[-1].get('duration', source[-1].get('pkt_duration'))
    end = (frames[-1]['relative_pts']+int(last_duration))*time_base*1000 if last_duration else None
    if end is None and stream.get('duration_ts') is not None:
        end = (int(stream.get('start_pts', origin))+int(stream['duration_ts'])-origin)*time_base*1000
    if end is None or end <= frame_time(frames[-1]):
        raise ValueError('无法验证视频末帧的排他终点')
    duration = math.ceil(end)
    if duration <= 0:
        raise ValueError('视频时长无效')
    return frames, duration, dict(origin_pts=origin, time_base=str(time_base),
                                 end_ms_exact=str(end), timeline='first_displayed_frame_zero')


def sample_frames(frames, duration_ms, segments, config, manual_cuts=None):
    """Sampling sections are evidence mechanics, never semantic video clips."""
    times = [frame_time(f) for f in frames]
    cut_indices = {i for i,f in enumerate(frames) if i and f['score'] >= config['threshold']}
    if manual_cuts is not None:
        for value in manual_cuts:
            if type(value) is not int or not 0 < value < duration_ms:
                raise ValueError('人工边界无效')
            j = bisect.bisect_left(times, value)
            i = min(range(max(0,j-1), min(len(times),j+1)), key=lambda k: (abs(times[k]-value), k))
            if i: cut_indices.add(i)
    bounds = [0]+sorted(cut_indices)+[len(frames)]
    selected, shots, shot_for = set(), [], {}
    for n,(lo,hi) in enumerate(zip(bounds,bounds[1:]),1):
        sid = f'S{n:04d}'
        for i in range(lo,hi): shot_for[i] = sid
        selected.update((lo, hi-1))
        target = times[lo]
        while target <= times[hi-1]:
            j = bisect.bisect_left(times, target, lo, hi)
            selected.add(min(range(max(lo,j-1),min(hi,j+1)), key=lambda k:(abs(times[k]-target),k)))
            target += config['interval_ms']
        a = math.floor(times[lo]); end = times[hi] if hi<len(frames) else Fraction(duration_ms)
        b = math.ceil(end)
        shots.append(dict(shot_id=sid,start_ms=a,end_ms=b,duration_ms=b-a,
                          start_frame_index=lo,end_frame_index=hi-1,
                          precision_limited=(times[lo].denominator!=1 or end.denominator!=1)))
    missing = []
    if len({s.get('segment_id') for s in segments}) != len(segments):
        raise ValueError('ASR段ID重复')
    for seg in segments:
        if (not isinstance(seg.get('segment_id'),str) or not isinstance(seg.get('text'),str)
                or type(seg.get('start_ms')) is not int or type(seg.get('end_ms')) is not int
                or seg['start_ms'] >= seg['end_ms']):
            raise ValueError('ASR段ID、文本或时间无效')
        lo = bisect.bisect_left(times, seg['start_ms'])
        hi = bisect.bisect_left(times, seg['end_ms'])
        if seg['start_ms'] < 0 or seg['end_ms'] > duration_ms or lo >= hi:
            missing.append(dict(segment_id=seg['segment_id'], reason='区间越界或段内无实际帧'))
        else: selected.update((lo,hi-1))
    if len(selected) > config['max_frames']:
        raise ValueError('采样超过5000帧；请显式调整间隔或缩短输入，关键帧不会被删除')
    samples = [dict(frames[i],frame_id=f'F{n:06d}',shot_id=shot_for[i],
                    image_path=f'frames/F{n:06d}.jpg') for n,i in enumerate(sorted(selected),1)]
    for seg in segments:
        seg['original_text'] = seg.get('raw_text', seg.get('text', ''))
        seg['effective_text'] = seg['text']
        seg['text_source'] = 'segment_corrected_text' if seg.get('corrected_text') is not None else 'raw_text'
        seg['frame_ids'] = ([] if any(m['segment_id']==seg['segment_id'] for m in missing) else
                            [f['frame_id'] for f in samples if seg['start_ms'] <= frame_time(f) < seg['end_ms']])
    return shots, samples, missing


def frame_interval(manifest, start_frame_id, end_frame_id):
    """Inclusive evidence end ID -> exclusive next *decoded* frame timestamp."""
    by_id = {f['frame_id']: f for f in manifest['frames']}
    if start_frame_id not in by_id or end_frame_id not in by_id:
        raise ValueError('边界引用了不属于本次运行的帧')
    a,b = by_id[start_frame_id],by_id[end_frame_id]
    if a['frame_index'] > b['frame_index']:
        raise ValueError('起止帧顺序无效')
    full = manifest['decoded_index']
    next_i = b['frame_index']+1
    end = frame_time(full[next_i]) if next_i<len(full) else Fraction(manifest['timeline']['end_ms_exact'])
    start = frame_time(a)
    if end <= frame_time(b):
        raise ValueError('真实帧时间重复，无法确定排他动作终点')
    return dict(start_ms=math.floor(start),end_ms=math.ceil(end),
                start_frame_index=a['frame_index'],end_frame_index=b['frame_index'],
                precision_limited=(start.denominator != 1 or end.denominator != 1),
                start_ms_exact=str(start),end_ms_exact=str(end))


def image_file(directory, relative):
    base = Path(directory).resolve(); path = (base/relative).resolve()
    if not path.is_relative_to(base) or not re.fullmatch(r'frames/F\d{6}\.jpg', relative) or not path.is_file():
        raise ValueError('证据图片路径无效或图片缺失')
    return path


def preprocess(path, video_id, run_id, directory, *, segments=(), config=None, manual_cuts=None):
    """Caller supplies a validated local source path and a fresh version directory."""
    if not isinstance(video_id,str) or not video_id or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',run_id):
        raise ValueError('视频ID或运行ID无效')
    path = Path(path).resolve(strict=True); directory = Path(directory)
    config = settings(config or {})
    if directory.exists():
        raise ValueError('版本目录已存在；重试必须使用新run_id')
    digest = fingerprint(path)
    metadata = probe(path)
    frames,duration,timeline = decode_index(path)
    if abs(metadata['duration_ms']-duration)>max(250,duration*.01):
        raise ValueError('容器时长与真实解码末端不一致')
    segments = [dict(s) for s in segments]
    shots,samples,missing = sample_frames(frames,duration,segments,config,manual_cuts)
    directory.mkdir(parents=True,exist_ok=False)
    extract(path,samples,directory/'frames',config['long_edge'],config['quality'])
    if fingerprint(path) != digest:
        raise ValueError('抽帧期间源视频变化，结果不可发布')
    metadata['duration_ms'] = duration
    manifest = dict(version=VERSION,video_id=video_id,run_id=run_id,duration_ms=duration,
                    source_sha256=digest,parameters=config,timeline=timeline,metadata=metadata,
                    frames=samples,decoded_index=frames,segments=segments,missing_asr_frames=missing,shots=shots)
    (directory/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    (directory/'frame_index.json').write_text(json.dumps(frames),encoding='utf-8')
    return manifest
