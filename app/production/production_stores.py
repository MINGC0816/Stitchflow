"""Store ownership comes from the selected store or original directory."""
import hashlib
import json
import threading
from pathlib import Path

from app.paths import PROJECT_ROOT

BUILTIN_STORES = (
    dict(id='gaoxin', name='高新店'),
    dict(id='jingsilu', name='经四路店'),
    dict(id='wanxiangcheng', name='万象城店'),
)
CUSTOM_STORES_FILE = PROJECT_ROOT / 'data/production/custom_stores.json'
_store_lock = threading.RLock()
STORES = [dict(s) for s in BUILTIN_STORES]


def _load_custom_stores():
    with _store_lock:
        if not CUSTOM_STORES_FILE.exists():
            return
        try:
            items = json.loads(CUSTOM_STORES_FILE.read_text(encoding='utf-8'))
        except Exception:
            return
        if not isinstance(items, list):
            return
        known_ids = {s['id'] for s in STORES}
        known_names = {s['name'] for s in STORES}
        for item in items:
            if not isinstance(item, dict):
                continue
            sid = str(item.get('id') or '').strip()
            sname = str(item.get('name') or '').strip()
            if sid and sname and sid not in known_ids and sname not in known_names:
                STORES.append(dict(id=sid, name=sname))
                known_ids.add(sid)
                known_names.add(sname)


_load_custom_stores()


def _save_custom_stores():
    builtin_ids = {s['id'] for s in BUILTIN_STORES}
    custom = [dict(id=s['id'], name=s['name']) for s in STORES if s['id'] not in builtin_ids]
    CUSTOM_STORES_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = CUSTOM_STORES_FILE.with_suffix('.json.tmp')
    tmp.write_text(json.dumps(custom, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(CUSTOM_STORES_FILE)


def ensure_store(name, *, persist=True):
    if not isinstance(name, str):
        raise ValueError('门店名称不能为空')
    clean = name.strip()
    if not 1 <= len(clean) <= 60 or clean in ('.', '..') or '/' in clean or '\\' in clean or any(ord(c) < 32 for c in clean):
        raise ValueError('门店名称无效（1～60 字符，不可包含斜杠）')
    with _store_lock:
        _load_custom_stores()
        for s in STORES:
            if s['name'] == clean or s['id'] == clean or s['name'].lower() == clean.lower():
                return s['id']
        sid = 'store_' + hashlib.sha1(clean.encode('utf-8')).hexdigest()[:8]
        while any(s['id'] == sid for s in STORES):
            sid = sid + 'x'
        STORES.append(dict(id=sid, name=clean))
        if persist:
            _save_custom_stores()
        return sid


def store_id(value, optional=False):
    if optional and value in (None, ''):
        return None
    _load_custom_stores()
    if value not in {s['id'] for s in STORES}:
        raise ValueError('请选择高新店、经四路店、万象城店或已创建门店')
    return value


def store_name(value):
    _load_custom_stores()
    return next((s['name'] for s in STORES if s['id'] == value), '')


def directory_store(path):
    _load_custom_stores()
    raw_parts = Path(str(path).replace(chr(92), '/')).parts
    parts = {p.lower() for p in raw_parts}
    aliases = {'wanxaingcheng': 'wanxiangcheng'}
    parts.update(aliases[p] for p in list(parts) if p in aliases)
    matches = [s['id'] for s in STORES if s['name'].lower() in parts or s['id'].lower() in parts]
    return matches[0] if len(matches) == 1 else None


def owns(asset, selected):
    return not selected or asset.get('store_id', asset.get('metadata', {}).get('store_id')) == selected
