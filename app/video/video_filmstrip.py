"""On-demand cached thumbnail strip; sample actual source times, not fake frames."""
import hashlib
import tempfile
import threading
from pathlib import Path
from app.production.production_media import binary, run, fit_filter

_LOCKS = [threading.Lock() for _ in range(16)]
COUNT = 8


def filmstrip(store, asset_id):
    asset = store.asset(asset_id)
    if asset['status'] != 'ready':
        raise ValueError('素材不可用')
    source = store.asset_path(asset['metadata'].get('preview') or asset['path'])
    duration = asset['metadata']['duration_ms']
    stat = source.stat()
    key = hashlib.sha256(f'portrait-v1:{asset_id}:{stat.st_size}:{stat.st_mtime_ns}:{duration}'.encode()).hexdigest()
    directory = store.asset_root / 'filmstrips'
    directory.mkdir(exist_ok=True)
    target = directory / (key + '.jpg')
    with _LOCKS[int(key[:2],16)%len(_LOCKS)]:
        if target.is_file():
            return target
        with tempfile.TemporaryDirectory(dir=directory) as temp:
            root = Path(temp)
            for i in range(COUNT):
                seconds = duration * i / COUNT / 1000
                run([binary('ffmpeg'), '-v', 'error', '-y', '-threads', '1', '-ss', f'{seconds:.6f}', '-i', str(source), '-map', '0:v:0', '-frames:v', '1', '-vf', fit_filter(80,142,pad=True), '-q:v', '4', '-threads', '1', str(root/f'{i}.jpg')], 30)
                if not (root/f'{i}.jpg').is_file():
                    # Very short videos may end before the final requested sample.
                    (root/f'{i}.jpg').write_bytes((root/f'{max(0,i-1)}.jpg').read_bytes())
            strip = root/'strip.jpg'
            run([binary('ffmpeg'), '-v', 'error', '-y', '-framerate', '1', '-i', str(root/'%d.jpg'), '-vf', f'tile={COUNT}x1', '-frames:v', '1', '-q:v', '4', '-threads', '1', str(strip)], 30)
            strip.replace(target)
    return target
