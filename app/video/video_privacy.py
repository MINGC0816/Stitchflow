"""Face-cover stickers, shared by the editor preview and the export.

AUTO_DEFAULT is False: stickers are opt-in. Deliverables must not carry the
face-cover overlay unless someone explicitly turns it on for a shot, so a shot
with no privacy record, or one recorded before this default existed, renders
clean. Face detection is still available when a user enables it deliberately.

Faces are found once per source file (YuNet, every 200 ms of the source, cached
by fingerprint) in normalized display coordinates. A shot shows a sticker on
each face found at its source time only when auto stickers are on for that shot;
stickers placed by hand stay for the whole shot.
"""
import json
import os
import shutil
import subprocess
import threading
from pathlib import Path

from app.paths import PROJECT_ROOT
from app.production.production_media import binary

MODEL = PROJECT_ROOT / 'models/yunet/face_detection_yunet_2023mar.onnx'
STICKER = PROJECT_ROOT / 'data/production/privacy/face_sticker.png'
STEP_MS = 200          # one detection sample per 200 ms of source
SCORE = 0.6            # YuNet confidence kept
SUPPORT = 3            # a face must appear in 3 of the 5 nearby samples (drops one-off false hits)
NEAR = 0.06            # same face across samples: centres within 6% of the frame width
COVER = 0.8            # share of the sticker that is solid cloud
FACE = 1.75            # sticker solid diameter relative to the detected face width
HIDE_NEAR = 0.08       # an editor-hidden auto sticker suppresses detections within 8% of the frame
AUTO_DEFAULT = False   # stickers are opt-in; a shot renders clean unless enabled explicitly
_locks = {}


def cache_path(root, fp):
    return Path(root) / 'faces' / f'{fp}.json'


def detector_model():
    """A copy of MODEL that the ONNX importer can actually open.

    OpenCV's ONNX parser takes an ANSI path, so a project folder with Chinese
    characters in it (the normal case here) makes it fail with "Can't read ONNX
    file" even though the file is fine. Keep an ASCII copy under LOCALAPPDATA
    and load from that; the copy is refreshed when the source changes size.
    """
    text = str(MODEL)
    if text.isascii():
        return MODEL
    base = os.environ.get('LOCALAPPDATA') or str(Path.home() / 'AppData' / 'Local')
    target = Path(base) / 'FashionWorkbench' / 'yunet' / MODEL.name
    try:
        size = MODEL.stat().st_size
    except OSError:
        raise ValueError('缺少人脸检测模型：models/yunet') from None
    if not target.is_file() or target.stat().st_size != size:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(MODEL, target)
    return target


def _detect_frame(det, frame, cv2):
    h, w = frame.shape[:2]
    if w > 1080:
        frame = cv2.resize(frame, (1080, round(h * 1080 / w))); h, w = frame.shape[:2]
    hits = []
    def run(img, scale=1.0, oy=0):
        det.setInputSize((img.shape[1], img.shape[0])); _, found = det.detect(img)
        for r in ([] if found is None else found):
            hits.append(((r[0] + r[2] / 2) / scale / w, ((r[1] + r[3] / 2) / scale + oy) / h, max(r[2], r[3]) / scale / w, float(r[14])))
    run(frame)
    band = max(1, h // 3)
    for y0 in range(0, h, band):      # 2x upscaled bands catch small background faces
        run(cv2.resize(frame[y0:y0 + band], None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC), 2, y0)
    kept = []
    for f in sorted(hits, key=lambda f: -f[3]):
        if all((f[0] - k[0]) ** 2 + (f[1] - k[1]) ** 2 > (0.5 * max(f[2], k[2])) ** 2 for k in kept):
            kept.append(f)
    return [[round(float(v), 4) for v in f] for f in kept]


def _ensure(root, asset, path, start_ms, end_ms):
    """Raw detections for every STEP_MS sample in [start_ms - 2 steps, end_ms + 2 steps], cached per file."""
    import cv2
    target = cache_path(root, asset['fingerprint'])
    data = json.loads(target.read_text(encoding='utf8')) if target.is_file() else dict(step_ms=STEP_MS, raw={})
    raw = data['raw']
    lo = max(0, (int(start_ms) // STEP_MS - 2) * STEP_MS); hi = (int(end_ms) // STEP_MS + 3) * STEP_MS
    need = [t for t in range(lo, hi, STEP_MS) if str(t) not in raw]
    if not need:
        return data
    if not MODEL.is_file():
        raise ValueError('缺少人脸检测模型：models/yunet')
    cap = cv2.VideoCapture(str(path)); det = None
    cap.set(cv2.CAP_PROP_POS_MSEC, max(0, need[0] - 100))
    pending = list(need)
    while pending:
        ok, frame = cap.read()
        if not ok:
            for t in pending: raw[str(t)] = []
            break
        t_frame = cap.get(cv2.CAP_PROP_POS_MSEC)
        if t_frame + 1 < pending[0]:
            continue
        if det is None:
            h, w = frame.shape[:2]; det = cv2.FaceDetectorYN_create(str(detector_model()), '', (w, h), SCORE, 0.3, 5000)
        faces_found = _detect_frame(det, frame, cv2)
        while pending and pending[0] <= t_frame + 1:
            raw[str(pending.pop(0))] = faces_found
        if pending and pending[0] - t_frame > 2 * STEP_MS:
            cap.set(cv2.CAP_PROP_POS_MSEC, max(0, pending[0] - 100))
    cap.release()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix('.part'); tmp.write_text(json.dumps(data), encoding='utf8'); tmp.replace(target)
    return data


def _supported(raw, t):
    """Faces at sample t seen in at least SUPPORT of the 5 samples around it (drops one-off false hits)."""
    keep = []
    for f in raw.get(str(t), []):
        seen = sum(any((f[0] - g[0]) ** 2 + (f[1] - g[1]) ** 2 < NEAR ** 2 for g in raw.get(str(t + k * STEP_MS), [])) for k in range(-2, 3))
        if seen >= SUPPORT:
            keep.append(f[:3])
    return keep


def faces(root, asset, path, start_ms=0, end_ms=None):
    """Supported face samples for one source range: {'step_ms', 'samples': [[t_ms, [[cx, cy, w], ...]], ...]}."""
    fp = asset['fingerprint']; end_ms = end_ms if end_ms is not None else asset.get('metadata', {}).get('duration_ms', start_ms)
    lock = _locks.setdefault(fp, threading.Lock())
    with lock:
        data = _ensure(root, asset, path, start_ms, end_ms)
    lo = max(0, int(start_ms) // STEP_MS * STEP_MS)
    return dict(step_ms=STEP_MS, samples=[[t, _supported(data['raw'], t)] for t in range(lo, int(end_ms) + STEP_MS, STEP_MS)])


def at_source(data, source_ms):
    """Faces at a source time: union of the nearest sample and its neighbours."""
    by_t = data.get('_by_t') or {t: f for t, f in data['samples']}; data['_by_t'] = by_t
    step = data['step_ms']; t0 = round(source_ms / step) * step; out = []
    for t in (t0 - step, t0, t0 + step):
        for f in by_t.get(t, []):
            if all((f[0] - g[0]) ** 2 + (f[1] - g[1]) ** 2 > (0.5 * max(f[2], g[2])) ** 2 for g in out):
                out.append(f)
    return out


def stickers(shot, data, source_ms):
    """[(cx, cy, size)] in normalized source-frame units (size relative to width)."""
    privacy = shot.get('privacy') or {}
    hidden = privacy.get('hidden', [])
    # Opt-in: anything other than an explicit True keeps the frame clean.
    found = ([(f[0], f[1], f[2] * FACE / COVER) for f in at_source(data, source_ms)
              if all((f[0] - h['x']) ** 2 + (f[1] - h['y']) ** 2 > HIDE_NEAR ** 2 for h in hidden)]
             if privacy.get('auto') is True and data is not None else [])
    manual = [(m['x'], m['y'], m['size']) for m in privacy.get('manual', [])]
    return found + manual


def validate(body):
    auto = body.get('auto', AUTO_DEFAULT)
    if type(auto) is not bool:
        raise ValueError('自动遮脸设置无效')
    manual = body.get('manual', [])
    if not isinstance(manual, list) or len(manual) > 12:
        raise ValueError('手动贴纸最多 12 个')
    clean = []
    for m in manual:
        try:
            x, y, s = float(m['x']), float(m['y']), float(m['size'])
        except (KeyError, TypeError, ValueError):
            raise ValueError('手动贴纸位置无效')
        if not (0 <= x <= 1 and 0 <= y <= 1 and 0.03 <= s <= 0.8):
            raise ValueError('手动贴纸位置无效')
        clean.append(dict(x=round(x, 4), y=round(y, 4), size=round(s, 4)))
    hidden = body.get('hidden', [])
    if not isinstance(hidden, list) or len(hidden) > 20:
        raise ValueError('隐藏的自动贴纸最多 20 个')
    spots = []
    for h in hidden:
        try:
            x, y = float(h['x']), float(h['y'])
        except (KeyError, TypeError, ValueError):
            raise ValueError('隐藏位置无效')
        if not (0 <= x <= 1 and 0 <= y <= 1):
            raise ValueError('隐藏位置无效')
        spots.append(dict(x=round(x, 4), y=round(y, 4)))
    return dict(auto=auto, manual=clean, hidden=spots if auto else [])


def apply(root, plan, video, out, asset_path):
    """Composite stickers onto the rendered (uncaptioned) video; returns stickers drawn."""
    import cv2
    import numpy as np
    width, height = plan['width'], plan['height']
    data = {}
    for i, s in enumerate(plan['shots']):
        # Only detect faces for shots that explicitly enabled stickers.
        if (s.get('privacy') or {}).get('auto') is True:
            data[i] = faces(root, dict(fingerprint=s['fingerprint']), asset_path(s), s['source_start_ms'], s['source_end_ms'])
    sticker = cv2.imread(str(STICKER), cv2.IMREAD_UNCHANGED).astype(np.float32)
    cap = cv2.VideoCapture(str(video))
    enc = subprocess.Popen([binary('ffmpeg'), '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', f'{width}x{height}', '-r', '30', '-i', '-',
                            '-vf', 'setsar=1', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20', '-pix_fmt', 'yuv420p', '-bf', '0', '-video_track_timescale', '30000', str(out)],
                           stdin=subprocess.PIPE)
    frames = []
    for i, s in enumerate(plan['shots']):
        frames += [(i, s)] * s['frames']
    cursor = {}; drawn = 0
    for i, (index, shot) in enumerate(frames):
        ok, frame = cap.read()
        if not ok:
            break
        k = cursor.setdefault(index, i)
        source_ms = shot['source_start_ms'] + (i - k + .5) / 30 * 1000 * shot['playback_rate']
        dw, dh = shot.get('display_width') or width, shot.get('display_height') or height
        scale = min(width / dw, height / dh); ox, oy = (width - dw * scale) / 2, (height - dh * scale) / 2
        for cx, cy, size in stickers(shot, data.get(index), source_ms):
            px = round(size * dw * scale)
            if px < 8:
                continue
            img = cv2.resize(sticker, (px, px), interpolation=cv2.INTER_AREA)
            x0, y0 = round(ox + cx * dw * scale - px / 2), round(oy + cy * dh * scale - px / 2)
            fx0, fy0, fx1, fy1 = max(0, x0), max(0, y0), min(width, x0 + px), min(height, y0 + px)
            if fx1 <= fx0 or fy1 <= fy0:
                continue
            part = img[fy0 - y0:fy1 - y0, fx0 - x0:fx1 - x0]; a = part[..., 3:4] / 255
            roi = frame[fy0:fy1, fx0:fx1].astype(np.float32)
            frame[fy0:fy1, fx0:fx1] = (part[..., :3] * a + roi * (1 - a)).astype(np.uint8); drawn += 1
        enc.stdin.write(frame.tobytes())
    cap.release(); enc.stdin.close()
    if enc.wait():
        raise ValueError('遮脸贴纸合成失败')
    return drawn
