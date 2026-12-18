"""素材库 v2：按文件夹阶段 + 文件名时间的结构化入库、标签与检索。

Directory layout the importer understands (both forms):

    12.3/配货/2026-12-04 204450.mov            ← 阶段取目录名，时间取文件名
    12.3/经四路店/2026-12-04/配货/xxx.mov       ← 阶段与日期都取路径

The stage always comes from the folder, never guessed from picture text: an
"整理" clip therefore cannot be mistaken for a "配货" clip.
"""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from app.production.production_store import uid, now, dumps
from app.production.production_stores import STORES

VERSION = 'material.library.v2'

FIXED_OUTFITS = ('第一套', '第二套', '第三套', '第四套', '第五套')
UPLOAD_STAGES = (
    dict(key='pick', name='配货', folder='01_配货', hint='衣架前逐件取下这套衣服'),
    dict(key='fold', name='桌面整理', folder='02_桌面整理', hint='桌面上铺平、抚平、折叠这套衣服'),
    dict(key='pack', name='打包发货', folder='03_打包发货', hint='装袋、写单、封箱、交付'),
)

STAGES = (
    dict(key='pick', name='配货', hint='衣架前逐件取下这套衣服'),
    dict(key='fold', name='桌面整理', hint='桌面上铺平、抚平、折叠这套衣服'),
    dict(key='pack', name='打包发货', hint='装袋、写单、封箱、交付'),
)
OPTIONAL_STAGE = dict(key='iron', name='熨烫', hint='挂烫机蒸汽熨平衣身')
STAGE_KEYS = tuple(s['key'] for s in STAGES) + (OPTIONAL_STAGE['key'],)
STAGE_NAME = {s['key']: s['name'] for s in STAGES + (OPTIONAL_STAGE,)}

# 目录名 → 阶段。中英文都认，方便不同批次的命名习惯。
STAGE_ALIASES = {
    '配货': 'pick', '挑衣': 'pick', '挑衣服': 'pick', '选款': 'pick', 'pick': 'pick',
    '桌面': 'fold', '整理': 'fold', '叠衣': 'fold', '叠衣服': 'fold', '桌面整理': 'fold', '整理叠衣': 'fold',
    'fold': 'fold', 'table': 'fold',
    '打包': 'pack', '发货': 'pack', '打包发货': 'pack', 'pack': 'pack', 'ship': 'pack',
    '熨烫': 'iron', 'iron': 'iron',
}

# 文件名时间戳：2026-12-04 204450 / 2026-12-04_204450 / 2026-12-04-20-44-50
STAMP_PATTERNS = (
    re.compile(r'(\d{4})-(\d{2})-(\d{2})[ _](\d{2})(\d{2})(\d{2})'),
    re.compile(r'(\d{4})-(\d{2})-(\d{2})[ _](\d{2})-(\d{2})-(\d{2})'),
    re.compile(r'(\d{4})(\d{2})(\d{2})[ _](\d{2})(\d{2})(\d{2})'),
)
DATE_ONLY = re.compile(r'(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)')
STAGE_PREFIX = re.compile(r'^\d+[_\-.\s、]+')
OUTFIT_PATTERN = re.compile(r'^(?:第([一二三四五六七八九十两\d]+)套|套装\s*(\d+))$')
CN_NUM = {'一': 1, '二': 2, '两': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9, '十': 10}


def _parse_cn_int(token):
    token = (token or '').strip()
    if token.isdigit():
        return int(token)
    if token in CN_NUM:
        return CN_NUM[token]
    if token.startswith('十') and len(token) == 2 and token[1] in CN_NUM:
        return 10 + CN_NUM[token[1]]
    if len(token) == 2 and token[0] in CN_NUM and token[1] == '十':
        return CN_NUM[token[0]] * 10
    if len(token) == 3 and token[0] in CN_NUM and token[1] == '十' and token[2] in CN_NUM:
        return CN_NUM[token[0]] * 10 + CN_NUM[token[2]]
    return None


def stage_of(path):
    """Nearest directory whose name is a known stage (supports '01_配货', '01-配货', '配货'); None when absent."""
    for part in reversed(Path(str(path).replace('\\', '/')).parts):
        cleaned = STAGE_PREFIX.sub('', part.strip())
        key = STAGE_ALIASES.get(cleaned) or STAGE_ALIASES.get(cleaned.lower())
        if key:
            return key
    return None


_MEDIA_EXTS = ('.mp4', '.mov', '.m4v', '.mkv', '.webm', '.avi', '.ts')


def _strip_media_filename(parts):
    if parts and Path(parts[-1]).suffix.lower() in _MEDIA_EXTS:
        return parts[:-1]
    return parts


def folder_date(path):
    """(date 'YYYY-MM-DD', epoch_ms) parsed from directory segments (ignoring filename and 示例 folders)."""
    parts = Path(str(path).replace('\\', '/')).parts
    dir_parts = _strip_media_filename(parts)
    for part in reversed(dir_parts):
        name = part.strip()
        if not name or '示例' in name:
            continue
        m = DATE_ONLY.search(name)
        if not m:
            continue
        try:
            moment = datetime(int(m[1]), int(m[2]), int(m[3]), tzinfo=timezone.utc)
        except ValueError:
            continue
        return moment.strftime('%Y-%m-%d'), int(moment.timestamp() * 1000)
    return None, None


def outfit_of(path):
    """(outfit_label, outfit_index) parsed from folder segments like '第一套' / '第三套' / '套装2'."""
    parts = Path(str(path).replace('\\', '/')).parts
    dir_parts = _strip_media_filename(parts)
    for part in reversed(dir_parts):
        name = part.strip()
        m = OUTFIT_PATTERN.match(name)
        if not m:
            continue
        num = _parse_cn_int(m.group(1) or m.group(2))
        if num and num > 0:
            return name, num
    return None, None


def shoot_time(filename):
    """(date 'YYYY-MM-DD', epoch_ms) parsed from the file name, or (None, None)."""
    name = Path(str(filename).replace('\\', '/')).name
    for pattern in STAMP_PATTERNS:
        m = pattern.search(name)
        if not m:
            continue
        try:
            parts = [int(g) for g in m.groups()]
            moment = datetime(*parts, tzinfo=timezone.utc)
        except ValueError:
            continue
        return moment.strftime('%Y-%m-%d'), int(moment.timestamp() * 1000)
    m = DATE_ONLY.search(name)
    if m:
        try:
            moment = datetime(int(m[1]), int(m[2]), int(m[3]), tzinfo=timezone.utc)
        except ValueError:
            return None, None
        return moment.strftime('%Y-%m-%d'), int(moment.timestamp() * 1000)
    return None, None


def describe(source_path, filename):
    """Everything the importer needs to label one uploaded file (folder date takes priority over filename date)."""
    source = source_path or filename
    stage = stage_of(source) or stage_of(filename)
    fdate, fstamp = folder_date(source)
    ndate, nstamp = shoot_time(filename)
    date = fdate or ndate
    stamp = nstamp or fstamp
    outfit, outfit_index = outfit_of(source)
    return dict(stage=stage, shoot_date=date, shoot_ts=stamp,
                outfit=outfit, outfit_index=outfit_index,
                stage_source='folder' if stage else '',
                date_source='folder' if fdate else ('filename' if ndate else ''))


class MaterialLibrary:
    """Tag storage and filtered search over the production library."""

    def __init__(self, store):
        self.store = store
        with self.store.connect(True) as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS material_tags(
                  asset_id TEXT PRIMARY KEY REFERENCES video_assets(id) ON DELETE CASCADE,
                  stage TEXT, shoot_date TEXT, shoot_ts INTEGER,
                  garments TEXT NOT NULL DEFAULT '[]', hands TEXT NOT NULL DEFAULT '[]',
                  stage_hint TEXT, note TEXT,
                  version TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS material_tags_stage ON material_tags(stage,shoot_date);
                CREATE TABLE IF NOT EXISTS material_pairs(
                  id TEXT PRIMARY KEY, store_id TEXT NOT NULL, shoot_date TEXT NOT NULL,
                  outfit_index INTEGER NOT NULL, pick_asset_id TEXT NOT NULL,
                  fold_asset_id TEXT NOT NULL, status TEXT NOT NULL, score REAL NOT NULL DEFAULT 0,
                  note TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                  UNIQUE(store_id,shoot_date,outfit_index));''')

    # ---- tags -----------------------------------------------------------
    def tag(self, asset_id, *, stage=None, shoot_date=None, shoot_ts=None,
            garments=(), hands=(), stage_hint=None, note=None):
        with self.store.connect(True) as db:
            db.execute('''INSERT INTO material_tags
                (asset_id,stage,shoot_date,shoot_ts,garments,hands,stage_hint,note,version,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(asset_id) DO UPDATE SET
                  stage=COALESCE(excluded.stage,material_tags.stage),
                  shoot_date=COALESCE(excluded.shoot_date,material_tags.shoot_date),
                  shoot_ts=COALESCE(excluded.shoot_ts,material_tags.shoot_ts),
                  garments=excluded.garments,hands=excluded.hands,
                  stage_hint=COALESCE(excluded.stage_hint,material_tags.stage_hint),
                  note=COALESCE(excluded.note,material_tags.note),
                  version=excluded.version,updated_at=excluded.updated_at''',
                (asset_id, stage, shoot_date, shoot_ts, dumps(list(garments)),
                 dumps(list(hands)), stage_hint, note, VERSION, now()))

    def tags(self, asset_id):
        with self.store.connect() as db:
            row = db.execute('SELECT * FROM material_tags WHERE asset_id=?', (asset_id,)).fetchone()
        if row is None:
            return None
        item = dict(row)
        item['garments'] = json.loads(item['garments'])
        item['hands'] = json.loads(item['hands'])
        return item

    # ---- search ---------------------------------------------------------
    def search(self, query):
        """Filter by stage / date / outfit / garment / duration / keyword."""
        store_id = (query.get('store_id') or '').strip()
        stage = (query.get('stage') or '').strip()
        if stage and stage not in STAGE_KEYS:
            raise ValueError('阶段筛选无效')
        date = (query.get('date') or '').strip()
        garment = (query.get('garment') or '').strip()
        colour = (query.get('colour') or '').strip()
        kind = (query.get('kind') or '').strip()
        keyword = (query.get('q') or '').strip()
        outfit = query.get('outfit')
        page = max(1, int(query.get('page', 1) or 1))
        size = min(100, max(1, int(query.get('page_size', 20) or 20)))
        # 默认只看已打标的 v2 素材：没有标签的旧素材不混进款式检索。
        where, params = [
            "t.asset_id IS NOT NULL",
            "COALESCE(a.category,'') NOT IN ('店铺空镜','店铺空镜素材','第三视角','韩系混搭叠穿属性')",
        ], []
        if store_id:
            where.append("json_extract(a.metadata,'$.store_id')=?"); params.append(store_id)
        if stage:
            where.append('t.stage=?'); params.append(stage)
        if date:
            where.append('t.shoot_date=?'); params.append(date)
        if keyword:
            where.append('instr(a.name,?)>0'); params.append(keyword)
        if outfit:
            where.append('''(a.id IN (SELECT pick_asset_id FROM material_pairs WHERE outfit_index=?)
                                      OR a.id IN (SELECT fold_asset_id FROM material_pairs WHERE outfit_index=?))''')
            params.extend([int(outfit), int(outfit)])
        sql = f'''SELECT a.id,a.name,a.path,a.metadata,a.category,t.stage,t.shoot_date,t.shoot_ts,
                         t.garments,t.hands,t.stage_hint,t.note
                  FROM video_assets a LEFT JOIN material_tags t ON t.asset_id=a.id
                  WHERE {' AND '.join(where)} ORDER BY t.shoot_ts IS NULL, t.shoot_ts, a.name'''
        with self.store.connect() as db:
            rows = db.execute(sql, tuple(params)).fetchall()
        items = []
        for row in rows:
            meta = json.loads(row['metadata'])
            tags = dict(stage=row['stage'], shoot_date=row['shoot_date'], shoot_ts=row['shoot_ts'],
                        garments=json.loads(row['garments'] or '[]'),
                        hands=json.loads(row['hands'] or '[]'),
                        stage_hint=row['stage_hint'], note=row['note'])
            if garment and not any(garment in (g.get('color') or '') + (g.get('kind') or '')
                                   for g in tags['garments']):
                continue
            if colour and not any(g.get('color') == colour for g in tags['garments']):
                continue
            if kind and not any(g.get('kind') == kind for g in tags['garments']):
                continue
            items.append(dict(id=row['id'], name=row['name'], category=row['category'],
                              duration_ms=meta.get('duration_ms') or 0,
                              orientation=meta.get('orientation'), perspective=meta.get('perspective'),
                              cover=meta.get('cover'), preview=meta.get('preview'),
                              path=meta.get('preview') or row['path'],
                              has_audio=bool(meta.get('has_audio')),
                              store_id=meta.get('store_id'), store_name=meta.get('store_name'),
                              outfit=meta.get('outfit') or '', outfit_index=meta.get('outfit_index'),
                              tags=tags))
        total = len(items)
        start = (page - 1) * size
        page_items = items[start:start + size]
        u_stats = {'total': total, 'understood': 0, 'pending': total, 'confirmed': 0}
        with self.store.connect() as db:
            has_u = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='material_visual_understanding'").fetchone()
            if has_u:
                all_ids = [it['id'] for it in items]
                if all_ids:
                    amarks = ','.join('?' * len(all_ids))
                    u_done = db.execute(f"SELECT COUNT(*), SUM(CASE WHEN confirmed=1 THEN 1 ELSE 0 END) FROM material_visual_understanding WHERE status='done' AND asset_id IN ({amarks})", all_ids).fetchone()
                    u_stats = {
                        'total': len(all_ids),
                        'understood': int(u_done[0] or 0),
                        'pending': max(0, len(all_ids) - int(u_done[0] or 0)),
                        'confirmed': int(u_done[1] or 0),
                    }
                page_ids = [it['id'] for it in page_items]
                if page_ids:
                    pmarks = ','.join('?' * len(page_ids))
                    urows = db.execute(f"SELECT asset_id, stage, stage_confidence, visual_summary, best_window_json, highlights_json, speech_json, source, confirmed, status FROM material_visual_understanding WHERE asset_id IN ({pmarks})", page_ids).fetchall()
                    umap = {}
                    for ur in urows:
                        try: bw = json.loads(ur['best_window_json'] or '{}')
                        except Exception: bw = {}
                        try: hls = json.loads(ur['highlights_json'] or '[]')
                        except Exception: hls = []
                        try: sp = json.loads(ur['speech_json'] or '{}')
                        except Exception: sp = {}
                        umap[ur['asset_id']] = {
                            'understood': ur['status'] == 'done',
                            'confirmed': bool(ur['confirmed']),
                            'source': ur['source'],
                            'stage': ur['stage'],
                            'stage_confidence': ur['stage_confidence'],
                            'visual_summary': ur['visual_summary'],
                            'best_window': bw,
                            'highlights_count': len(hls),
                            'has_speech': bool(sp.get('has_speech')),
                        }
                    for it in page_items:
                        it['understanding'] = umap.get(it['id'])
        return dict(items=page_items, total=total, page=page,
                    page_size=size, total_pages=max(1, (total + size - 1) // size),
                    understanding_stats=u_stats)

    def facets(self, store_id=''):
        """Values the UI can offer as filters (scoped to the selected store so empty dates never appear)."""
        sid = (store_id or '').strip()
        where = ["COALESCE(a.category,'') NOT IN ('店铺空镜','店铺空镜素材','第三视角','韩系混搭叠穿属性')"]
        params = []
        if sid:
            where.append("json_extract(a.metadata,'$.store_id')=?")
            params.append(sid)
        cond = ' AND '.join(where)
        join_sql = f'FROM material_tags t JOIN video_assets a ON a.id=t.asset_id WHERE {cond}'
        with self.store.connect() as db:
            stages = {r[0]: r[1] for r in db.execute(
                f'SELECT t.stage, COUNT(*) {join_sql} AND t.stage IS NOT NULL GROUP BY t.stage', params)}
            dates = [r[0] for r in db.execute(
                f'SELECT DISTINCT t.shoot_date {join_sql} AND t.shoot_date IS NOT NULL ORDER BY t.shoot_date DESC', params)]
            garments = set()
            for (body,) in db.execute(f'SELECT t.garments {join_sql}', params):
                for item in json.loads(body or '[]'):
                    if isinstance(item, dict):
                        if item.get('color') and item.get('kind'):
                            garments.add(f"{item['color']}{item['kind']}")
                        elif item.get('label'):
                            garments.add(str(item['label']).split('·')[0])
                    elif isinstance(item, str) and item.strip():
                        garments.add(item.strip().split('·')[0])
        return dict(stages=[dict(key=k, name=STAGE_NAME.get(k, k), count=stages.get(k, 0))
                            for k in STAGE_KEYS],
                    dates=dates, garments=sorted(garments),
                    stores=[dict(id=s['id'], name=s['name']) for s in STORES],
                    fixed_outfits=list(FIXED_OUTFITS),
                    upload_stages=[dict(s) for s in UPLOAD_STAGES])

    def remove(self, asset_id):
        """Remove one video from 整合素材库 (tags, visual understanding, and outfit pairs)."""
        aid = (asset_id or '').strip()
        if len(aid) != 32 or any(c not in '0123456789abcdef' for c in aid):
            raise ValueError('素材编号无效')
        with self.store.connect(True) as db:
            exists = db.execute('SELECT 1 FROM material_tags WHERE asset_id=?', (aid,)).fetchone()
            if not exists:
                raise LookupError('该素材不在整合素材库中或已被删除')
            db.execute('DELETE FROM material_tags WHERE asset_id=?', (aid,))
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            removed_understanding = 0
            if 'material_visual_understanding' in tables:
                removed_understanding = db.execute(
                    'DELETE FROM material_visual_understanding WHERE asset_id=?', (aid,)
                ).rowcount
            removed_pairs = 0
            if 'material_pairs' in tables:
                removed_pairs = db.execute(
                    'DELETE FROM material_pairs WHERE pick_asset_id=? OR fold_asset_id=?', (aid, aid)
                ).rowcount
        return dict(deleted=True, asset_id=aid,
                    removed_understanding=removed_understanding, removed_pairs=removed_pairs)

    def remove_many(self, asset_ids):
        """Batch remove videos from 整合素材库."""
        if not isinstance(asset_ids, list) or not asset_ids:
            raise ValueError('请至少选择一条素材')
        deleted, failed = [], []
        for aid in dict.fromkeys(asset_ids):
            try:
                self.remove(aid)
                deleted.append(aid)
            except Exception as exc:
                failed.append({'asset_id': aid, 'error': str(exc)})
        return dict(deleted=deleted, count=len(deleted), failed=failed)
