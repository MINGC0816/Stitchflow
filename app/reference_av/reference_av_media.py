"""Real FFmpeg frame evidence. No model or network calls."""
import bisect
import importlib.util
import json
import math
import re
from pathlib import Path

from app.production.production_media import binary, run, probe


def settings(body):
    mode = body.get('mode', 'adaptive')
    detector = body.get('detector', 'auto')
    rate = body.get('rate', 1)
    threshold = body.get('threshold', 0.30)
    if mode not in ('fixed', 'shot', 'adaptive') or detector not in ('auto', 'ffmpeg', 'pyscenedetect'):
        raise ValueError('不支持的采样或检测模式')
    if type(rate) not in (int, float) or rate not in (1, 2):
        raise ValueError('固定采样频率须为1或2帧/秒')
    if type(threshold) not in (int, float) or not math.isfinite(threshold) or not 0.05 <= threshold <= 0.9:
        raise ValueError('FFmpeg场景检测阈值须为0.05～0.9')
    return dict(mode=mode, detector=detector, rate=int(rate), threshold=float(threshold))


def scan(path):
    # FFmpeg itself decodes every frame, including VFR, and emits actual PTS.
    out = run([binary('ffmpeg'), '-hide_banner', '-v', 'error', '-copyts', '-start_at_zero',
               '-i', str(path), '-map', '0:v:0', '-an', '-sn', '-dn',
               '-vf', "scale=320:320:force_original_aspect_ratio=decrease,select='gte(scene,0)',metadata=print:key=lavfi.scene_score:file=-",
               '-f', 'null', '-'], 1200).decode('utf-8', 'replace')
    rows = []
    for m in re.finditer(r'frame:\s*(\d+)\s+pts:\s*\S+\s+pts_time:\s*(\S+)\s*\nlavfi\.scene_score=(\S+)', out):
        n, t, score = int(m[1]), round(float(m[2])*1000), float(m[3])
        if n != len(rows) or (rows and t < rows[-1]['timestamp_ms']):
            raise ValueError('视频帧时间戳异常，无法可靠建立时间轴')
        rows.append(dict(index=n, timestamp_ms=t, score=score))
    if not rows or rows[0]['timestamp_ms'] < -1:
        raise ValueError('没有可用的非负视频时间戳')
    return rows


def detect(path, frames, duration, config):
    selected = config['detector']
    warnings = []
    if selected == 'auto':
        selected = 'pyscenedetect' if importlib.util.find_spec('scenedetect') else 'ffmpeg'
        if selected == 'ffmpeg':
            warnings.append('未安装 PySceneDetect，自动模式使用真实 FFmpeg 场景检测。')
    if selected == 'pyscenedetect':
        try:
            from scenedetect import open_video, SceneManager, ContentDetector
        except ImportError as exc:
            raise ValueError('PySceneDetect 未安装或缺少依赖，请安装 requirements-reference-av.txt 或选择 FFmpeg') from exc
        video = open_video(str(path))
        manager = SceneManager()
        manager.add_detector(ContentDetector(threshold=27.0, min_scene_len=1))
        count = manager.detect_scenes(video=video)
        if count != len(frames):
            raise ValueError('PySceneDetect 与 FFmpeg 解码帧数不一致，请选择 FFmpeg 检测')
        candidates = [frames[a.get_frames()]['timestamp_ms'] for a, _ in manager.get_scene_list() if 0 < a.get_frames() < len(frames)]
    else:
        candidates = [f['timestamp_ms'] for f in frames[1:] if f['score'] >= config['threshold']]
    # Avoid cuts less than 100 ms apart; keep real frame timestamps.
    cuts = []
    for t in sorted(set(candidates)):
        if t >= 100 and duration-t >= 1 and (not cuts or t-cuts[-1] >= 100):
            cuts.append(t)
    return cuts, selected, warnings


def snap_cuts(cuts, frames, duration):
    if not isinstance(cuts, list) or len(cuts) > 2000:
        raise ValueError('镜头边界列表无效')
    times = sorted(set(f['timestamp_ms'] for f in frames if 0 < f['timestamp_ms'] < duration))
    result = []
    for c in cuts:
        if type(c) is not int or not 0 < c < duration or not times:
            raise ValueError('镜头边界必须为视频范围内的整数毫秒')
        i = bisect.bisect_left(times, c)
        nearest = min(times[max(0, i-1):i+1], key=lambda t: abs(t-c))
        if result and nearest <= result[-1]:
            raise ValueError('边界须严格递增且不能落在同一帧')
        result.append(nearest)
    return result


def make_shots(frames, duration, cuts, config):
    bounds = [0]+cuts+[duration]
    shots, samples = [], []
    times = [f['timestamp_ms'] for f in frames]
    for i, (a,b) in enumerate(zip(bounds,bounds[1:]), 1):
        lo = bisect.bisect_left(times, a) if a else 0
        hi = bisect.bisect_left(times, b)
        group = frames[lo:hi]
        if not group:
            raise ValueError('存在没有实际视频帧的镜头，请调整边界')
        shot_id = f'S{i:04d}'
        length = b-a
        mode = config['mode']
        if mode == 'fixed':
            step = 1000//config['rate']
            targets = list(range(((a+step-1)//step)*step, b, step)) or [(a+b)//2]
        elif mode == 'shot':
            targets = [a+length*x/4 for x in (1,2,3)]
        else:
            # Change score is a proxy, not semantic action recognition.
            moving = sum(f['score'] >= .02 for f in group[1:]) / max(1,len(group)-1)
            n = max(3, min(8, math.ceil(length/1000))) if length <= 8000 else math.ceil(length/1000)
            if length < 1000:
                n = min(3, max(1, math.ceil(length/300)))
            if moving > .12:
                n = max(n, math.ceil(length/500))
            elif moving < .015 and length >= 1000:
                n = max(3, math.ceil(length/2000))
            n = min(n, len(group))
            targets = [a+length*(k+.5)/n for k in range(n)]
        gt = [f['timestamp_ms'] for f in group]
        chosen = set()
        for t in targets:
            j = bisect.bisect_left(gt,t)
            idx = min(range(max(0,j-1),min(len(group),j+1)),key=lambda k:abs(gt[k]-t))
            chosen.add(idx)
        for j in sorted(chosen):
            f = group[j]
            samples.append(dict(frame_id=f'F{len(samples)+1:06d}', shot_id=shot_id,
                                timestamp_ms=f['timestamp_ms'], frame_index=f['index']))
        shots.append(dict(shot_id=shot_id, start_ms=a, end_ms=b, duration_ms=length))
    if len(samples) > 5000:
        raise ValueError('本次采样超过5000帧，请降低频率或使用较短参考视频')
    return shots, samples


def extract(path, samples, directory, long_edge=768, quality=3):
    if long_edge not in (512, 768) or type(quality) is not int or not 2 <= quality <= 31:
        raise ValueError('抽帧尺寸或JPEG质量无效')
    directory.mkdir(parents=True, exist_ok=True)
    if list(directory.glob('F*.jpg')):
        raise ValueError('抽帧目录已有图片，请使用新的版本目录')
    if any(f.get('frame_id') != f'F{i+1:06d}' or type(f.get('frame_index')) is not int or f['frame_index'] < 0
           or (i and f['frame_index'] <= samples[i-1]['frame_index']) for i,f in enumerate(samples)):
        raise ValueError('采样帧ID和解码序号须有序且唯一')
    # Chunk the select expressions to stay below Windows command-line limits.
    for offset in range(0,len(samples),150):
        batch=samples[offset:offset+150]
        # FFmpeg parses long left-associative sums recursively and can report
        # ENOMEM at filter initialization. Group terms to keep the tree shallow
        # without reducing the batch size or decoding the video more often.
        groups=[batch[i:i+25] for i in range(0,len(batch),25)]
        expr='+'.join('('+'+'.join(f'eq(n,{f["frame_index"]})' for f in group)+')' for group in groups)
        run([binary('ffmpeg'),'-hide_banner','-v','error','-y','-copyts','-start_at_zero','-i',str(path),
             '-map','0:v:0','-an','-sn','-dn','-vf',f"select='{expr}',scale=w='if(gte(dar,1),{long_edge},max(2,trunc({long_edge}*dar/2)*2))':h='if(gte(dar,1),max(2,trunc({long_edge}/dar/2)*2),{long_edge})',setsar=1",
             '-fps_mode','passthrough','-q:v',str(quality),'-frames:v',str(len(batch)),'-start_number',str(offset+1),str(directory/'F%06d.jpg')],1200)
    if len(list(directory.glob('F*.jpg'))) != len(samples):
        raise ValueError('实际提取的图片数量与采样计划不一致')
    for f in samples:
        if not (directory/(f['frame_id']+'.jpg')).is_file():
            raise ValueError('采样图片缺失')


def contact_sheet(samples, directory, destination):
    # Select one actual frame per shot, paginate at 48 shots per image.
    grouped={}
    for f in samples:
        grouped.setdefault(f['shot_id'],[]).append(f)
    reps=[items[len(items)//2] for items in grouped.values()]
    from shutil import copyfile
    temp=destination/'contact_input'
    temp.mkdir(exist_ok=True)
    names=[]
    try:
        for offset in range(0,len(reps),48):
            batch=reps[offset:offset+48]
            for i,f in enumerate(batch):
                copyfile(directory/(f['frame_id']+'.jpg'),temp/f'{i:03d}.jpg')
            rows=math.ceil(len(batch)/4)
            name=f'contact_sheet_{offset//48+1:03d}.jpg'
            run([binary('ffmpeg'),'-hide_banner','-v','error','-y','-framerate','1','-start_number','0','-i',str(temp/'%03d.jpg'),
                 '-vf',f'scale=192:144:force_original_aspect_ratio=decrease,pad=192:144:(ow-iw)/2:(oh-ih)/2,setsar=1,tile=4x{rows}:nb_frames={len(batch)}:padding=4:margin=4',
                 '-frames:v','1','-q:v','3',str(destination/name)],120)
            names.append(dict(name=name,shot_ids=[f['shot_id'] for f in batch]))
            for p in temp.glob('*.jpg'): p.unlink()
    finally:
        from shutil import rmtree
        rmtree(temp,ignore_errors=True)
    return names
