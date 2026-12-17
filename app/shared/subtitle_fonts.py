"""Locate a font directory FFmpeg's subtitles filter can resolve CJK text from.

Windows ships C:/Windows/Fonts together with the Microsoft CJK families that
video_captions.py names (Microsoft YaHei, SimHei, ...). POSIX hosts usually have
neither, so this module reports a real font directory and the family that
fontconfig maps the Windows names onto. Family names in the ASS file are left
untouched: a fontconfig alias (see the deployment notes) redirects them to an
installed CJK font, which keeps the generated captions identical to Windows.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

WINDOWS_FONT_DIR = 'C:/Windows/Fonts'

# Families that cover Simplified Chinese, most preferred first.
CJK_FAMILIES = (
    'Noto Sans CJK SC',
    'Noto Sans SC',
    'WenQuanYi Zen Hei',
    'Source Han Sans SC',
    'AR PL UMing CN',
)


def _fc_match_file(family: str) -> str | None:
    if not shutil.which('fc-match'):
        return None
    try:
        out = subprocess.run(['fc-match', '-f', '%{file}', family],
                             capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    path = (out.stdout or '').strip()
    return path if path and Path(path).is_file() else None


@lru_cache(maxsize=1)
def resolve() -> dict:
    """Return {'fontsdir': str, 'family': str} for burning subtitles here."""
    configured_dir = os.environ.get('FASHION_SUBTITLE_FONTSDIR')
    configured_family = os.environ.get('FASHION_SUBTITLE_FONT')
    if configured_dir:
        return {'fontsdir': configured_dir, 'family': configured_family or 'Microsoft YaHei'}

    if sys.platform == 'win32':
        return {'fontsdir': WINDOWS_FONT_DIR, 'family': 'Microsoft YaHei'}

    for family in CJK_FAMILIES:
        found = _fc_match_file(family)
        if found:
            return {'fontsdir': str(Path(found).parent), 'family': family}

    if shutil.which('fc-match'):
        # Ask fontconfig to resolve the very name the ASS file uses.
        found = _fc_match_file('Microsoft YaHei') or _fc_match_file('sans-serif')
        if found:
            return {'fontsdir': str(Path(found).parent), 'family': 'Microsoft YaHei'}

    return {'fontsdir': WINDOWS_FONT_DIR, 'family': 'Microsoft YaHei'}


def subtitle_filter(captions_name: str = 'captions.ass') -> str:
    """Build the FFmpeg -vf chain that burns subtitles with a usable font."""
    fontsdir = resolve()['fontsdir']
    # FFmpeg's filter parser treats ':' and ',' inside an argument as syntax.
    escaped = fontsdir.replace('\\', '/').replace(':', r'\:').replace(',', r'\,')
    return f"subtitles={captions_name}:fontsdir='{escaped}',format=yuv420p"
