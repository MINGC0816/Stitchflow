"""Local cover cache.

WeChat Channels covers are signed CDN links (wxapp.tc.qq.com) that expire
("token not exist"), so a stored cover_url stops rendering after a while while the
downloaded MP4 stays valid. This module derives a JPEG poster from the local MP4
and caches it next to the media, so the UI always has a durable thumbnail.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

COVER_DIR = 'library_media/covers'
FFMPEG = shutil.which('ffmpeg') or 'ffmpeg'
# Timestamps tried in order: a frame inside the video first, then the very first frame.
SEEK_CANDIDATES = ('1', '0')


def cover_path(data_dir: Path, video_id: str) -> Path:
    return Path(data_dir) / COVER_DIR / f'{video_id}.jpg'


def _extract(source: Path, target: Path, seek: str) -> bool:
    part = target.with_suffix('.part.jpg')
    command = [FFMPEG, '-y', '-loglevel', 'error', '-ss', seek, '-i', str(source),
               '-frames:v', '1', '-vf', 'scale=480:-2', '-q:v', '3', str(part)]
    try:
        completed = subprocess.run(command, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        part.unlink(missing_ok=True)
        return False
    if completed.returncode != 0 or not part.is_file() or part.stat().st_size < 1024:
        part.unlink(missing_ok=True)
        return False
    part.replace(target)
    return True


def ensure_cover(data_dir: Path, video_id: str, media_relative: str | None) -> Path | None:
    """Return the cached cover, extracting it from the local MP4 when missing."""
    if not video_id or not media_relative:
        return None
    target = cover_path(data_dir, video_id)
    if target.is_file() and target.stat().st_size > 1024:
        return target
    root = Path(data_dir).resolve()
    try:
        source = (root / media_relative).resolve()
    except OSError:
        return None
    if not source.is_relative_to(root) or not source.is_file():
        return None
    target.parent.mkdir(parents=True, exist_ok=True)
    for seek in SEEK_CANDIDATES:
        if _extract(source, target, seek):
            return target
    return None
