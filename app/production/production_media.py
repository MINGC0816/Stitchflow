"""Safe, non-destructive media inspection and browser playback preparation."""
import hashlib
import json
import math
import os
import shutil
import subprocess
import threading
from pathlib import Path

_FP_LOCK = threading.Lock()
_FP_CACHE = {}


def binary(name):
    executable = os.environ.get('FASHION_' + name.upper()) or shutil.which(name)
    if not executable:
        raise ValueError(f'未找到 {name}，请安装并加入 PATH')
    return executable


def run(args, timeout=600, cwd=None):
    result = subprocess.run(args, capture_output=True, timeout=timeout, cwd=cwd,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        raise ValueError(result.stderr.decode('utf-8', errors='replace')[-1800:])
    return result.stdout


def probe(path, audio=False):
    data = json.loads(run([binary('ffprobe'), '-v', 'error', '-show_format', '-show_streams', '-of', 'json', str(path)], 60))
    streams = data.get('streams', [])
    stream = next((s for s in streams if s['codec_type'] == ('audio' if audio else 'video')), None)
    if stream is None:
        raise ValueError('文件不包含可解码的' + ('音频' if audio else '视频'))
    duration = round(float(stream.get('duration') or data['format'].get('duration') or 0) * 1000)
    if duration <= 0:
        raise ValueError('媒体时长无效')
    result = {'duration_ms': duration, 'size': Path(path).stat().st_size,
              'codec': stream['codec_name'], 'has_audio': any(s['codec_type'] == 'audio' for s in streams)}
    if not audio:
        w, h = int(stream['width']), int(stream['height'])
        if w <= 0 or h <= 0:
            raise ValueError('视频尺寸无效')
        try:
            n, d = stream.get('sample_aspect_ratio', '1:1').split(':')
            aspect = float(n) / float(d)
            if not math.isfinite(aspect) or aspect <= 0:
                aspect = 1
        except (ValueError, ZeroDivisionError, AttributeError):
            aspect = 1
        rotation = next((x['rotation'] for x in stream.get('side_data_list', []) if 'rotation' in x), stream.get('tags', {}).get('rotate', 0))
        rotation = float(rotation) % 360
        # Phone videos may be stored horizontally with a display rotation matrix.
        display_w, display_h = w * aspect, h
        if abs(rotation % 180 - 90) < 1:
            display_w, display_h = display_h, display_w
        elif abs(rotation % 180) > 1 and abs(rotation % 180 - 180) > 1:
            angle = math.radians(rotation)
            display_w, display_h = (abs(display_w*math.cos(angle))+abs(display_h*math.sin(angle)),
                                    abs(display_w*math.sin(angle))+abs(display_h*math.cos(angle)))
        num, den = stream.get('avg_frame_rate', '0/1').split('/')
        result.update(width=w, height=h, display_width=max(1,round(display_w)), display_height=max(1,round(display_h)),
                      rotation=rotation, sample_aspect_ratio=aspect, fps=float(num) / float(den) if float(den) else 0)
        result.update(display_metadata(result))
    # Actually decode a frame/sample, rather than trusting only the file extension.
    # Validate the requested stream. Phone MOVs may carry an Apple audio codec
    # absent from FFmpeg while their video stream is fully usable.
    run([binary('ffmpeg'), '-v', 'error', '-i', str(path), '-map', '0:a:0' if audio else '0:v:0',
         '-vn' if audio else '-an', '-sn', '-dn', '-t', '0.1', '-f', 'null', '-'], 60)
    return result


def fingerprint(path):
    p = Path(path)
    key = None
    try:
        st = p.stat()
        # Cache SHA-256 for real media files (>=64KB) keyed on exact stat identity;
        # any modification changes size/mtime/ctime/inode and recomputes cleanly.
        if st.st_size >= 65536:
            key = (str(p.resolve()), st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    except OSError:
        key = None
    if key is not None:
        with _FP_LOCK:
            cached = _FP_CACHE.get(key)
        if cached is not None:
            return cached
    digest = hashlib.sha256()
    with p.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    value = digest.hexdigest()
    if key is not None:
        with _FP_LOCK:
            if len(_FP_CACHE) > 4096:
                _FP_CACHE.clear()
            _FP_CACHE[key] = value
    return value


def display_metadata(info):
    """Also works for legacy 16:9 assets without a metadata migration."""
    w = info.get('display_width') or info.get('width') or 1
    h = info.get('display_height') or info.get('height') or 1
    return dict(display_width=w, display_height=h,
                orientation='portrait' if h>w else 'landscape' if w>h else 'square')


def fit_filter(width, height, *, pad=False):
    """Square-pixel aspect-preserving fit; FFmpeg autorotates before filters.

    Use display aspect ratio (dar), not coded pixel dimensions. Round to even
    dimensions for yuv420p and never stretch source images to the output canvas.
    """
    scale = (f"scale=w='if(gte(dar,{width}/{height}),{width},max(2,trunc({height}*dar/2)*2))'"
             f":h='if(gte(dar,{width}/{height}),max(2,trunc({width}/dar/2)*2),{height})':flags=bicubic,setsar=1")
    if pad:
        scale += f',pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black'
    return scale


def cover(source, target):
    run([binary('ffmpeg'), '-v', 'error', '-y', '-i', str(source), '-map', '0:v:0', '-an', '-frames:v', '1',
         '-vf', fit_filter(480,480), '-threads','1', str(target)], 60)


def preview(source, target):
    run([binary('ffmpeg'), '-v', 'error', '-y', '-i', str(source), '-map', '0:v:0',
         '-vf', fit_filter(960,960), '-c:v', 'libx264', '-preset', 'veryfast',
         '-crf', '24', '-pix_fmt', 'yuv420p', '-an', '-threads', '2', '-movflags', '+faststart', str(target)], 7200)
