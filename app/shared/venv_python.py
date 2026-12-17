"""Resolve the interpreter of a bundled model environment on any host.

Windows deployments ship several `deps/<env>/Scripts/python.exe` virtualenvs.
Linux deployments here use dedicated conda environments instead, so this helper
prefers, in order:
  1. deps/<env>/Scripts/python.exe   (Windows virtualenv)
  2. deps/<env>/bin/python           (POSIX virtualenv)
  3. conda env named by STITCH_CONDA_PREFIX_<ENV>, else stitch-<suffix>
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

# deps/ env name -> conda env name used when no virtualenv is present.
CONDA_ENV = {
    'qwen-asr-env': 'stitch-asr',
    'qwen-tts-env': 'stitch-tts',
    'qwen-embedding-env': 'stitch-embed',
    'main-env': 'stitch-main',
}


def _conda_python(conda_env: str) -> Path | None:
    override = os.environ.get('STITCH_CONDA_PREFIX_' + conda_env.upper().replace('-', '_'))
    if override:
        candidate = Path(override) / 'bin' / 'python'
        if candidate.is_file():
            return candidate
    root = os.environ.get('CONDA_ROOT') or str(Path.home() / 'miniconda3')
    candidate = Path(root) / 'envs' / conda_env / 'bin' / 'python'
    return candidate if candidate.is_file() else None


def venv_python(root: Path, env_name: str) -> Path:
    """Return the interpreter that provides env_name's packages."""
    base = Path(root) / 'deps' / env_name
    if sys.platform == 'win32':
        candidate = base / 'Scripts' / 'python.exe'
        if candidate.is_file():
            return candidate
    else:
        candidate = base / 'bin' / 'python'
        if candidate.is_file():
            return candidate
    conda = _conda_python(CONDA_ENV.get(env_name, 'stitch-' + env_name.replace('qwen-', '').replace('-env', '')))
    if conda:
        return conda
    return base / ('Scripts/python.exe' if sys.platform == 'win32' else 'bin/python')
