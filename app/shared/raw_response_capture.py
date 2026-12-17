"""Local, opt-in byte-for-byte TikHub HTTP response archive.

Only response bodies are archived, never request headers, Authorization or
request bodies.  The unredacted response may itself contain personal data,
opaque pagination tokens and expiring signed media URLs. Treat it as sensitive.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path


def _private_dir(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    # On POSIX this also tightens any existing directory permissions.
    # Windows ACLs are not configured by chmod: keep archives on a private disk.
    if os.name == 'posix':
        folder.chmod(0o700)


def _write_private(path: Path, content: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, 'O_BINARY'):
        flags |= os.O_BINARY
    fd = os.open(str(path), flags, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())


def save_raw_response(
    folder: Path,
    *,
    request_no: int,
    method: str,
    endpoint: str,
    status: int | None,
    raw: bytes,
    complete: bool,
    content_type: str | None = None,
) -> tuple[Path, Path]:
    """Write exact response bytes plus non-secret metadata; no request parameters.

    JSON responses are saved as .response.json without re-encoding or parsing
    away any fields. Non-JSON responses get .response.bin.
    """
    folder = Path(folder)
    _private_dir(folder)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    endpoint_name = re.sub(r'[^A-Za-z0-9_-]', '_', endpoint.rsplit('/', 1)[-1])[:48]
    basename = f'{request_no:04d}_{stamp}_{endpoint_name}_{secrets.token_hex(3)}'
    try:
        json.loads(raw)
        suffix = '.response.json'
    except (ValueError, UnicodeDecodeError):
        suffix = '.response.bin'
    response_path = folder / (basename + suffix)
    meta_path = folder / (basename + '.meta.json')
    # NEVER save the API Key, request query, POST body, cookies, or HTTP headers.
    metadata = {
        'request_no': request_no,
        'captured_at_utc': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'method': method,
        'endpoint': endpoint,  # path only; no query values
        'http_status': status,
        'content_type': (content_type or '').split(';', 1)[0][:60] or None,
        'bytes': len(raw),
        'sha256': hashlib.sha256(raw).hexdigest(),
        'complete': complete,
        'response_file': response_path.name,
        'warning': 'FULL_UNREDACTED_RESPONSE_CONTAINS_SENSITIVE_DATA',
    }
    _write_private(response_path, raw)
    try:
        _write_private(meta_path, (json.dumps(metadata, ensure_ascii=True, indent=2) + '\n').encode('utf-8'))
    except OSError:
        # The response is still preserved and the calling program can report a warning.
        raise
    return response_path, meta_path
