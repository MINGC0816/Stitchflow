"""Directory-backed creative catalog, 5-stage human-rhythm planner and native video-project adapter."""
import copy
import hashlib
import json
import math
import os
import random
import re
import shutil
import sqlite3
import tempfile
import threading
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from app.paths import PROJECT_ROOT, frontend_file
from app.production import production_media as media
from app.production.production_api import serve_file
from app.production.production_store import uid, now, dumps
from app.production.production_stores import STORES, directory_store, ensure_store
from app.shared.network_access import same_origin_request
from app.video import video_editor_shots as editor
from app.video import creative_moments as moments, creative_learning as learning
from app.video.video_project_store import split_text, chars, ProjectConflict, text_input, MAX_TEXT
from app.video.video_timing import valid as valid_timing

ROOT = PROJECT_ROOT / 'data/creative_library'
ORIGINALS = ROOT / 'originals'
CACHE = ROOT / 'cache'
DATABASE = ROOT / 'index.sqlite'
STAGES = ['泛素材', '衣服展示', '衣服熨烫', '衣服打包', '顾客付款', '顾客离店']
PAN_CATEGORIES = ('店内日常', '顾客逛店', '店内环境', '货架陈列', '门店门头')
PEOPLE_PAN_CATEGORIES = ('店内日常', '顾客逛店')
PEOPLE_BROLL_CUES = re.compile(
    r'顾客|女子|女士|小姐姐|人物|店员|身穿|试穿|试衣|逛店|挑衣|选衣|拨动|走入|走过|走出|行走|转身|交谈|交流|接待|微笑|挥手|坐着|站立|镜前|照镜|上身|背影|侧身|两名|多名|几名|两人|多人'
)
NO_PEOPLE_BROLL_CUES = re.compile(r'空镜|无人|无人物|纯陈列|静止陈列')
FIXED_OUTFITS = ('第一套', '第二套', '第三套', '第四套', '第五套')
OUTFIT_STAGES = (1, 2, 3)            # 每套专属：01 衣服展示(必传)、02 衣服熨烫(选传)、03 衣服打包(必传)
OUTFIT_REQUIRED_STAGES = (1, 3)      # 每套必传：衣服展示 + 衣服打包
BATCH_SHARED_STAGES = (4, 5)         # 批次(日期)共用：04 顾客付款、05 顾客离店
STAGE_FOLDERS = {
    1: '01_衣服展示',
    2: '02_衣服熨烫',
    3: '03_衣服打包',
    4: '04_顾客付款',
    5: '05_顾客离店',
}
OUTFIT_STAGE_FOLDER_SET = {STAGE_FOLDERS[s] for s in OUTFIT_STAGES}
BATCH_SHARED_FOLDER_SET = {STAGE_FOLDERS[s] for s in BATCH_SHARED_STAGES}
EXT = {'.mov', '.mp4', '.m4v', '.webm', '.mkv'}
PREFIX = '/api/creative-library/'
scan_lock = threading.Lock()
media_lock = threading.RLock()
scan_error = ''
ignored_files = []
queue_lock = threading.Lock()
scan_worker = None
scan_pending = False

STAGE_ALIASES = {
    1: ('01_衣服展示', '衣服展示', '01_展示', '展示', '服装展示', '01_服装展示'),
    2: ('02_衣服熨烫', '衣服熨烫', '02_熨烫', '熨烫'),
    3: ('03_衣服打包', '衣服打包', '03_打包', '04_统一打包', '统一打包', '一起打包视频', '打包', '折叠打包', '衣服整理', '整理叠衣', '整理'),
    4: ('04_顾客付款', '顾客付款', '04_付款', '付款', '收银', '结账'),
    5: ('05_顾客离店', '顾客离店', '05_离店', '离店', '出门', '顾客出门'),
}

CAREER_HINTS = {
    '老师': ('教师', '课堂', '班主任', '教学', '公开课', '上课', '校园', '讲台'),
    '教授': ('大学', '高校', '讲课', '学术', '校园', '学院'),
    '创业': ('出镜', '博主', '拍摄', '自媒体', '账号', '内容', '工作室'),
    '上班族': ('上班', '下班', '通勤', '办公室', '职场', '打工', '打工人', '写字楼', '白领', '工位', '工作日'),
    '体制': ('公务员', '单位', '机关', '体制内', '政务', '事业单位'),
    '国企': ('央企', '单位', '通勤', '职场', '部门'),
    '律师': ('律所', '开庭', '法务', '顾问', '委托人'),
    '宝妈': ('带娃', '接娃', '妈妈', '亲子', '全职妈妈'),
    '老板': ('主理人', '开店', '创业', '谈业务', '接待', '门店'),
    '经理': ('管理层', '高管', '商务', '出差', '职业经理人', '总监'),
    '规划师': ('设计', '空间', '审美', '建筑', '室内', '软装', '方案'),
    '灯光师': ('设计', '空间', '视觉', '审美', '展陈', '照明'),
    '税务': ('财务', '审计', '事务所', '会计', '报表'),
    '导师': ('培训', '讲师', '分享', '课程', '咨询'),
}

CAREER_ROLE_STEMS = (
    '空间规划师', '空间灯光师', '规划师', '灯光师', '设计师',
    '大学教授', '大学老师', '高中老师', '中学老师', '小学老师', '教授', '老师', '教师', '导师', '讲师',
    '自媒体', '博主', '律师', '宝妈', '税务', '国企', '体制', '职业经理人', '医美', '老板', '上班族',
)

CAREER_CLUSTERS = (
    ('design', ('空间规划师', '空间灯光师', '规划师', '灯光师', '设计师', '建筑师', '室内设计', '软装设计', '空间设计', '主案设计')),
    ('edu', ('中学老师', '高中老师', '小学老师', '大学老师', '大学教授', '行业导师', '老师', '教师', '教授', '导师', '讲师', '班主任', '课堂', '讲台')),
    ('corp', ('上班族', '上班', '下班', '通勤', '职场', '办公室', '打工', '打工人', '国企', '体制内中层', '税务管理', '律师', 'gap的职业经理人', '白领', '公务员', '体制内', '央企', '事业单位', '财务', '审计', '税务', '律所', '法务', '经理', '高管', '写字楼')),
    ('biz', ('自媒体创业', '医美老板', '连锁饭店老板', '自媒体', '博主', '创业', '主理人', '老板', '店长')),
    ('mom', ('二胎宝妈', '宝妈', '全职妈妈', '带娃', '接娃')),
)

# Strict stage-purity regexes:
# Strip garment pocket words first so ANY remaining '袋' in visual descriptions reliably indicates a packaging/shopping bag.
POCKET_RE = re.compile(r'斜插口袋|斜插袋|口袋|裤袋|斜袋|后袋|贴袋|插袋|胸袋|侧袋|袋盖')
WRAP_CUES = re.compile(r'薄纸.{0,16}封口|揭.{0,6}圆贴|纸包衣物|衣物包装')
ACTIVE_BAG_VIS = re.compile(
    r'(?<!包)装袋|装进.{0,10}袋|装入.{0,10}袋|送入.{0,10}袋|送向袋|归入.{0,10}袋|放入.{0,10}袋|塞入.{0,10}袋|'
    r'推入|滑入|补入|收进.{0,8}(?:衣物|衣料)|撑开.{0,12}袋|撑袋|拉开.{0,10}袋|展开.{0,12}袋|铺开.{0,12}袋|'
    r'入袋|套袋|封袋|封口|折合袋|按合袋|收拢袋口|拉齐开口|调整袋|整理袋|提拉袋|抚平袋|装满的?(?:手提袋|购物袋|袋)'
)
ACTIVE_BAG_TAG = re.compile(r'装入包装袋|装入购物袋|双套装袋|套袋|入袋|封袋|封口|(?<!包)装袋')
BAG_CUES = re.compile(r'(?<!包)装袋|装入.{0,6}袋|送入袋|归入.{0,8}袋|封袋|袋口|封口|套袋|入袋|放入.{0,5}袋|双套装袋')
STAGE3_PAY_CUES = re.compile(r'扫码设备|扫码核对|顾客付款|现金交接|收银|结账|刷卡|人民币')
PAY_CUES = re.compile(r'现金交接|顾客付款|付款|收银|结账|扫码|二维码|扫描器|纸币|支付|刷卡|人民币|清点')
GENERIC_CHECKOUT_CUES = re.compile(
    r'现金交接|递出.{0,8}纸币|伸手.{0,10}人民币|抬起纸币|粉红色纸币|百元纸币|清点|'
    r'手持扫码|扫描器|手持设备|吊牌.{0,6}扫码|扫码核对|二维码立牌|二维码台牌|橙色二维码|对准码面|收银|刷卡'
)
PERSON_CLASH_CUES = re.compile(r'戴帽子|红色针织|坐姿女子')
FOLD_CUES = re.compile(r'折入|对折|收袖|收回.{0,6}袖|折起|折短|折回|翻折|折拢|折下|折成|折叠|收折|叠衣|分段折|压平|按平|铺平')
PASSIVE_LAYOUT_CUES = re.compile(r'粘毛滚筒|滚筒|三叠布局|分开摆好|完成布局|摆着.{0,8}叠好|移位摆正|推至前方|保持单独成叠|整理结果|扫码设备|抽出.{0,8}吊牌')
IRON_END_CUES = re.compile(r'结束.{0,6}熨烫|放回支架|归置喷头')
PULL_CUES = re.compile(r'拖动|拖拉|平铺|展开|展示|提起|拉开|铺展')

# Garment-part cues for desktop folding/packing deduplication:
# Never emit 2 folding clips of the exact same garment (e.g. two shots of the same pink coat or blue jacket);
# only allow 2 folding clips within one outfit when distinct garments are folded (e.g. 上装 + 下装/裤裙, or 2 separate files).
TOP_FOLD_ANATOMY = re.compile(r'衣袖|双袖|长袖|袖子|衣身|领口|前襟|门襟|拉链|衣领|衣摆')
_TOP_WORDS = r'上衣|外套|马甲|针织衫|毛衣|衬衫|衬衣|卫衣|西装|大衣|羽绒服|棉服|棉衣|开衫|夹克|风衣|打底衫|T恤|背心|上装'
TOP_FOLD_ACTIVE = re.compile(
    rf'(?:折|叠|抚平|铺平|整理|提起|合拢|对齐|压平|拿起|展开|收拢|拉整|掀开|翻开)[^，。；]{{0,14}}(?:{_TOP_WORDS})|'
    rf'(?:{_TOP_WORDS})[^，。；]{{0,12}}(?:对折|折叠|折向|折合|折成|叠成|叠好|压平|抚平|收拢|铺平|收折)'
)
BOTTOM_FOLD_ANATOMY = re.compile(r'裤脚|裤腿|裤腰|裆部|腰头|裙摆|裙腰')
_BOTTOM_WORDS = r'长裤|阔腿裤|西装裤|西裤|牛仔裤|休闲裤|直筒裤|运动裤|针织裤|毛呢裤|工装裤|抽绳裤|裤子|半身裙|半裙|短裙|长裙|百褶裙|连衣裙|裙子|下装'
BOTTOM_FOLD_ACTIVE = re.compile(
    rf'(?:折|叠|抚平|铺平|铺回|整理|提起|拎起|拖到|对齐|压平|拿起|展开|收拢|翻折)[^，。；]{{0,14}}(?:{_BOTTOM_WORDS})|'
    rf'(?:{_BOTTOM_WORDS})[^，。；]{{0,12}}(?:对折|折叠|折向|折合|折成|叠成|叠好|压平|抚平|收拢|铺平|收折)'
)


def _fold_garment_part(window):
    """Classify which garment part a folding window actively folds: 'top', 'bottom', or '' (unknown/mixed)."""
    vis = str((window or {}).get('visual') or '').strip()
    tags_txt = ' '.join((window or {}).get('tags') or [])
    txt = vis or tags_txt
    if not txt:
        return ''
    # Strip passive background location references (e.g. '移到台面上方的米白裤旁', '摆在叠好的上装旁', '放到右侧灰棕裤叠上').
    cleaned = re.sub(r'(?:移到|放到|摆在|放在|推向|桌后摆有|台面上方铺着)[^，。；]+', '', txt)
    has_bot = bool(BOTTOM_FOLD_ANATOMY.search(cleaned) or BOTTOM_FOLD_ACTIVE.search(cleaned))
    has_top = bool(TOP_FOLD_ANATOMY.search(cleaned) or TOP_FOLD_ACTIVE.search(cleaned))
    if has_bot and not has_top:
        return 'bottom'
    if has_top and not has_bot:
        return 'top'
    return ''


def _outfit_fold_parts(s3_entries):
    """Return ordered list of distinct folding slots allowed for one outfit's stage-3 pool:
    - ['file', 'file'] when >=2 distinct source files exist (strictly 1 file per slot)
    - ['top', 'bottom'] or ['bottom', 'top'] (chronological) when a single file actively folds BOTH top & bottom
    - ['any'] when only a single garment (or unknown) is folded -> strictly 1 folding clip!
    - [] when no usable stage-3 windows exist.
    """
    if not s3_entries:
        return []
    distinct_files = {r['hash'] for _, r, _ in s3_entries if r.get('hash')}
    if len(distinct_files) >= 2:
        return ['file', 'file']
    part_earliest = {}
    for _, _, w in s3_entries:
        part = _fold_garment_part(w)
        if part in ('top', 'bottom'):
            st = float(w.get('start', 0.0))
            if part not in part_earliest or st < part_earliest[part]:
                part_earliest[part] = st
    if 'top' in part_earliest and 'bottom' in part_earliest:
        return sorted(('top', 'bottom'), key=lambda p: part_earliest[p])
    return ['any']


def _parse_stage(folder_name):
    clean = folder_name.strip()
    for idx, aliases in STAGE_ALIASES.items():
        if clean in aliases:
            return idx
    for idx in range(1, 6):
        if STAGES[idx] in clean:
            return idx
    for idx, aliases in STAGE_ALIASES.items():
        if any(not a[:2].isdigit() and a in clean for a in aliases):
            return idx
    for idx in range(1, 6):
        if clean.startswith(f'{idx:02}_'):
            return idx
    return None


def _clean_segment(value, label, limit=80):
    if not isinstance(value, str):
        raise ValueError(f'{label}不能为空')
    clean = value.strip()
    if not 1 <= len(clean) <= limit or clean in ('.', '..') or '/' in clean or '\\' in clean or any(ord(c) < 32 for c in clean):
        raise ValueError(f'{label}格式无效（1～{limit}字符，不可含斜杠）')
    return clean


def _canonical_target_parts(body):
    if not isinstance(body, dict):
        raise ValueError('请求参数格式无效')
    kind = str(body.get('kind') or ('pan' if str(body.get('type') or '') == '01_泛素材' else 'customer')).strip()
    store_val = _clean_segment(body.get('store'), '门店', 60)
    if kind == 'pan':
        cat = _clean_segment(body.get('category'), '泛素材分类', 40)
        if cat not in PAN_CATEGORIES:
            raise ValueError('泛素材分类仅支持：' + ' / '.join(PAN_CATEGORIES))
        return [store_val, '01_泛素材', cat]
    if kind != 'customer':
        raise ValueError('素材类型仅支持顾客素材或门店泛素材')
    style = _clean_segment(body.get('style'), '穿搭风格', 80)
    career = _clean_segment(body.get('career'), '职业人群', 80)
    batch = _clean_segment(body.get('batch'), '拍摄批次', 80)
    outfit_raw = str(body.get('outfit') or '').strip()
    if outfit_raw and outfit_raw not in FIXED_OUTFITS:
        raise ValueError('所属套装仅支持第一套至第五套或批次共用')
    raw_stage = body.get('stage')
    try:
        stage_num = int(raw_stage)
    except (TypeError, ValueError):
        stage_num = next((i for i in range(1, 6) if STAGES[i] == str(raw_stage or '').strip()), 0)
    if stage_num not in STAGE_FOLDERS:
        raise ValueError('拍摄阶段仅支持：' + ' / '.join(STAGES[1:]))
    if stage_num in BATCH_SHARED_STAGES:
        outfit_raw = ''
    elif not outfit_raw:
        raise ValueError('衣服展示、衣服熨烫、衣服打包必须归属到具体套装（第一套至第五套）')
    stage_folder = STAGE_FOLDERS[stage_num]
    return [store_val, '02_顾客素材', style, career, batch, *([outfit_raw] if outfit_raw else []), stage_folder]


def _validate_strict_dir_parts(dir_parts):
    if len(dir_parts) == 3 and dir_parts[1] == '01_泛素材':
        _clean_segment(dir_parts[0], '门店', 60)
        if dir_parts[2] not in PAN_CATEGORIES:
            raise ValueError('泛素材分类仅支持：' + ' / '.join(PAN_CATEGORIES))
        return
    if len(dir_parts) in (6, 7) and dir_parts[1] == '02_顾客素材':
        _clean_segment(dir_parts[0], '门店', 60)
        _clean_segment(dir_parts[2], '穿搭风格', 80)
        _clean_segment(dir_parts[3], '职业人群', 80)
        _clean_segment(dir_parts[4], '拍摄批次', 80)
        if len(dir_parts) == 7 and dir_parts[5] not in FIXED_OUTFITS:
            raise ValueError('所属套装仅支持第一套至第五套或批次共用')
        if dir_parts[-1] not in STAGE_FOLDERS.values():
            raise ValueError('拍摄阶段仅支持固定的五个阶段')
        if len(dir_parts) == 7 and dir_parts[-1] in BATCH_SHARED_FOLDER_SET:
            raise ValueError('04_顾客付款 与 05_顾客离店 为该批次所有套装共用素材，请直接归入批次共用目录')
        if len(dir_parts) == 6 and dir_parts[-1] not in BATCH_SHARED_FOLDER_SET:
            raise ValueError('01_衣服展示、02_衣服熨烫、03_衣服打包 必须归属到具体套装（第一套至第五套）')
        return
    raise ValueError('目录层级不符合规范')


def enqueue_scan():
    global scan_worker, scan_pending

    def drain():
        global scan_worker, scan_pending
        while True:
            with queue_lock:
                if not scan_pending:
                    scan_worker = None
                    return
                scan_pending = False
            scan()
            if learning.planning:
                learning.schedule(learning.planning.projects, catalog(details=False)['items'], register)

    with queue_lock:
        scan_pending = True
        if scan_worker is None:
            scan_worker = threading.Thread(target=drain, daemon=True)
            scan_worker.start()


def fields(parts):
    if len(parts) == 3 and parts[1] == '01_泛素材':
        store, _, category = parts
        return dict(store=store, category=category, style='', career='', batch='', outfit='', stage=0)
    if len(parts) == 7 and parts[1] == '02_顾客素材':
        store, _, style, career, batch, outfit, step = parts
        stage = _parse_stage(step)
        if stage is not None:
            return dict(store=store, category='顾客素材', style=style, career=career, batch=batch, outfit=outfit, stage=stage)
    if len(parts) == 6 and parts[1] == '02_顾客素材':
        store, _, style, career, batch, step = parts
        stage = _parse_stage(step)
        if stage is not None:
            return dict(store=store, category='顾客素材', style=style, career=career, batch=batch, outfit='', stage=stage)
    raise ValueError('请按店铺和拍摄阶段选择素材目录')


def connect():
    ROOT.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DATABASE, timeout=30)
    db.execute('CREATE TABLE IF NOT EXISTS entries (id TEXT PRIMARY KEY, rel TEXT UNIQUE, stamp TEXT, info TEXT, edit TEXT)')
    return db


def scan():
    global scan_error, ignored_files
    with scan_lock:
        scan_error = ''
        skipped_paths = []
        try:
            CACHE.mkdir(parents=True, exist_ok=True)
            curated_path = Path(__file__).with_name('creative_library_review.json')
            reviewed_path = Path(__file__).with_name('creative_moment_reviews.json')
            curated = json.loads(curated_path.read_text(encoding='utf-8')) if curated_path.exists() else {}
            reviewed = json.loads(reviewed_path.read_text(encoding='utf-8')) if reviewed_path.exists() else {}
            with closing(connect()) as db:
                seen = set()
                if ORIGINALS.exists():
                    for file in sorted(ORIGINALS.rglob('*')):
                        if file.suffix.lower() not in EXT or not file.is_file() or file.is_symlink():
                            continue
                        rel = file.relative_to(ORIGINALS).as_posix()
                        try:
                            meta = fields(rel.split('/')[:-1])
                        except ValueError:
                            skipped_paths.append(rel)
                            continue
                        identifier = hashlib.sha256(rel.encode()).hexdigest()[:32]
                        seen.add(identifier)
                        stamp = f'{file.stat().st_size}:{file.stat().st_mtime_ns}'
                        existing = db.execute('SELECT stamp,info FROM entries WHERE id=?', (identifier,)).fetchone()
                        previous = json.loads(existing[1]) if existing and existing[0] == stamp else {}
                        cover_file = CACHE / (identifier + '.jpg')
                        if previous.get('analysis_version') == moments.VERSION and not previous.get('error'):
                            if not cover_file.is_file() or cover_file.stat().st_size == 0:
                                try:
                                    cover_file.unlink(missing_ok=True)
                                    media.cover(file, cover_file)
                                except Exception:
                                    pass
                            continue
                        row = dict(meta, id=identifier, name=file.name, relative=rel)
                        try:
                            info = previous.get('media') or media.probe(file)
                            digest = previous.get('hash') or media.fingerprint(file)
                            if not cover_file.is_file() or cover_file.stat().st_size == 0 or not previous:
                                cover_file.unlink(missing_ok=True)
                                media.cover(file, cover_file)
                            evidence = moments.analyze(file, CACHE, digest)
                            segments = reviewed.get(digest) or moments.source_segments(ROOT.parent / 'production/production.db', digest, row['stage'])
                            windows = moments.select_windows(evidence, info['duration_ms'] / 1000, row['stage'], segments)
                            row.update(moments=windows, analysis_version=moments.VERSION, frames=len(evidence))
                            if not windows:
                                row['warning'] = '未发现连续有效画面，可手动指定入点或区间'
                            row.update(
                                hash=digest,
                                duration=info['duration_ms'] / 1000,
                                width=info['display_width'],
                                height=info['display_height'],
                                media=info,
                            )
                        except Exception as exc:
                            row.update(error=str(exc)[-250:])
                        db.execute(
                            'INSERT INTO entries VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET stamp=excluded.stamp,info=excluded.info',
                            (identifier, rel, stamp, dumps(row), dumps(curated.get(rel, {}))),
                        )
                        db.commit()
                for (identifier,) in db.execute('SELECT id FROM entries').fetchall():
                    if identifier not in seen:
                        db.execute('DELETE FROM entries WHERE id=?', (identifier,))
                db.commit()
            ignored_files = skipped_paths[:100]
        except Exception as exc:
            scan_error = str(exc)


def _orientation(row):
    m = row.get('media') or {}
    if m.get('orientation'):
        return m['orientation']
    return 'portrait' if (row.get('height') or 0) >= (row.get('width') or 0) else 'landscape'


def catalog(*, details=True):
    with closing(connect()) as db:
        rows = []
        for info, edit in db.execute('SELECT info,edit FROM entries ORDER BY rel'):
            r = json.loads(info)
            e = json.loads(edit)
            r.update(
                labels=e.get('labels', []),
                start=e.get('start'),
                disabled=bool(e.get('disabled')),
                orientation=_orientation(r),
            )
            has_custom_moments = 'moments' in e and isinstance(e.get('moments'), list)
            r['highlight_confirmed'] = bool(e.get('highlight_confirmed') or has_custom_moments)
            if has_custom_moments:
                r['custom_moments'] = True
                r['moments'] = [
                    dict(
                        start=round(float(m['start']), 3),
                        end=round(float(m['end']), 3),
                        safe_start=round(float(m['start']), 3),
                        safe_end=round(float(m['end']), 3),
                        score=2.0,
                        tags=list(dict.fromkeys([*(m.get('tags') or []), STAGES[r['stage']], *r['labels']])),
                        verified=True,
                    )
                    for m in e['moments']
                    if m.get('end', 0) > m.get('start', 0)
                ]
            windows = r.get('moments', [])
            for window in windows:
                window.setdefault('safe_start', window['start'])
                window.setdefault('safe_end', window['end'])
                if not window.get('verified'):
                    window['tags'] = list(dict.fromkeys(window['tags'] + [STAGES[r['stage']], *r['labels']]))
            if not r['labels'] and windows:
                r['labels'] = windows[0]['tags']
            r['manual'] = bool(e.get('manual') and e.get('start') is not None)
            r['ready'] = bool(r.get('hash') and (windows or r['manual']) and not r['disabled'])
            rows.append(r)
    if details:
        learning.enrich(rows, CACHE)
    dirs = set()
    if ORIGINALS.exists():
        dirs = {p.relative_to(ORIGINALS).as_posix() for p in ORIGINALS.glob('*') if p.is_dir()}
        for directory in ORIGINALS.glob('*/02_顾客素材/*/*'):
            if directory.is_dir():
                dirs.add(directory.relative_to(ORIGINALS).as_posix())
    for r in rows:
        dirs.add(r['relative'].rsplit('/', 1)[0])
    store_names = []
    for s in STORES:
        if s['name'] not in store_names:
            store_names.append(s['name'])
    for d in sorted(dirs):
        top = d.split('/', 1)[0].strip()
        if top and top not in store_names:
            store_names.append(top)
    benchmarks = learning.benchmark_profiles()['accounts'] if details else []
    return dict(
        items=rows,
        directories=sorted(dirs),
        stores=store_names,
        stages=STAGES,
        panCategories=list(PAN_CATEGORIES),
        fixedOutfits=list(FIXED_OUTFITS),
        stageFolders=[dict(stage=i, label=STAGES[i], folder=STAGE_FOLDERS[i]) for i in range(1, 6)],
        benchmarks=benchmarks,
        ignoredFiles=list(ignored_files),
        running=bool(scan_worker) or scan_lock.locked(),
        scanError=scan_error,
    )


def _outfit_order(name):
    match = re.search(r'\d+|[一二三四五六七八九十]', name or '')
    token = match[0] if match else ''
    return (int(token) if token.isdigit() else '一二三四五六七八九十'.find(token) + 1, name or '')


def _career_terms(career):
    if not career:
        return []
    terms = [career]
    for key, hints in CAREER_HINTS.items():
        if key in career:
            terms.extend(hints)
    return list(dict.fromkeys(t for t in terms if t))


def _career_clusters_of(text):
    if not text:
        return set()
    out = set()
    for cid, terms in CAREER_CLUSTERS:
        if any(t in text for t in terms):
            out.add(cid)
    return out


def _career_match_tier(career, copy_text):
    """Return strict career match tier:
    3 = exact career folder name appears in copy (e.g. '空间规划师')
    2 = shared explicit role stem appears in both career and copy (e.g. '老师'),
        or generic office-worker phrasing ('上班'/'下班'/'通勤'/'白领'/'职场') matching '上班族'
    1 = semantically related career cluster (e.g. design cluster: 空间规划师 <-> 空间灯光师)
    0 = generic store fallback
    """
    if not career or not copy_text:
        return 0
    if career in copy_text:
        return 3
    for stem in CAREER_ROLE_STEMS:
        if stem in career and stem in copy_text:
            return 2
    if career == '上班族' and any(w in copy_text for w in ('上班', '下班', '通勤', '白领', '职场', '打工人', '办公室', '写字楼')):
        return 2
    c_clusters = _career_clusters_of(career)
    t_clusters = _career_clusters_of(copy_text)
    if c_clusters and (c_clusters & t_clusters):
        return 1
    return 0


def _desired_outfit_count(copy):
    if not copy:
        return None
    mapping = {'一': 1, '两': 2, '二': 2, '三': 3, '四': 4, '五': 5}
    # Prefer explicit final purchase/selection counts over incidental mentions ("有一套没选，最后留下两套").
    for pat in (
        r'(?:留下|选了|带走|拿下|买了|定了|挑了|一共|总共|最后|最终).{0,4}?([一二两三四五\d])\s*(?:套|身)',
        r'([一二两三四五\d])\s*(?:套|身)',
    ):
        matches = list(re.finditer(pat, copy))
        if matches:
            tok = matches[-1].group(1)
            val = int(tok) if tok.isdigit() else mapping.get(tok)
            if val and 1 <= val <= 5:
                return val
    return None


def _segment_durations(parts, speech_rate):
    """Allocate natural spoken milliseconds to each script part without any duration cap."""
    rate_val = max(2.5, min(6.5, float(speech_rate or 4.5)))
    total_chars = sum(chars(p) for p in parts)
    if total_chars <= 0:
        return [2500 for _ in parts], 2500 * len(parts)
    total_ms = max(len(parts) * 500, round(total_chars * 1000 / rate_val))
    durs = []
    cursor = 0
    acc = 0
    for i, part in enumerate(parts):
        acc += chars(part)
        if i == len(parts) - 1:
            end = total_ms
        else:
            remaining = len(parts) - i - 1
            raw = round(acc * total_ms / total_chars)
            end = max(cursor + 400, min(total_ms - remaining * 400, raw))
        durs.append(end - cursor)
        cursor = end
    return durs, total_ms


def _order_outfits_for_copy(outfit_names, group, copy):
    if not copy or len(outfit_names) <= 1:
        return sorted(outfit_names, key=_outfit_order)
    positions = {}
    for name in outfit_names:
        terms = set()
        for r in group:
            if r['outfit'] != name:
                continue
            for lbl in r.get('labels', []):
                if len(lbl) >= 2 and lbl not in STAGES:
                    terms.add(lbl)
            for m in r.get('moments', []):
                for t in m.get('tags', []):
                    if len(t) >= 2 and t not in STAGES and t not in ('连续动作', '稳定画面', '细节清晰', '画面片段'):
                        terms.add(t)
        first_pos = None
        for t in terms:
            idx = copy.find(t)
            if idx >= 0 and (first_pos is None or idx < first_pos):
                first_pos = idx
        positions[name] = (0 if first_pos is not None else 1, first_pos if first_pos is not None else 999999, _outfit_order(name))
    return sorted(outfit_names, key=lambda n: positions[n])


def _window_roles(stage, window, duration_s=0.0, all_stage4_are_bag=False, allow_bag_on_table_fold=False):
    """Classify a single window into strict roles so packaging/bags NEVER leak into folding."""
    raw_tags = [t for t in (window.get('tags') or []) if t not in ('包装袋', '衣服打包')]
    tag_str = ' '.join(raw_tags)
    vis_str = str(window.get('visual') or '').strip()
    vis_np = POCKET_RE.sub('', vis_str)

    if stage == 3:
        # Human/curated verified windows trust their explicit segment tags over drifted VLM overlap text.
        if window.get('verified'):
            if STAGE3_PAY_CUES.search(tag_str):
                return [(4, window)]
            tag_np = POCKET_RE.sub('', tag_str)
            if ACTIVE_BAG_TAG.search(tag_np) or ('袋' in tag_np):
                return [('bag', window)]
            return [(3, window)]

        if vis_str:
            has_pay = bool(STAGE3_PAY_CUES.search(vis_np))
            has_bag_any = ('袋' in vis_np) or bool(WRAP_CUES.search(vis_np))
            has_active_bag = (has_bag_any and bool(ACTIVE_BAG_VIS.search(vis_np))) or bool(re.search(r'揭.{0,6}圆贴.{0,4}封口', vis_np))
            has_fold = bool(FOLD_CUES.search(vis_np))
            if has_pay:
                return [(4, window)]
            if has_active_bag:
                return [('bag', window)]
            if has_bag_any:
                if allow_bag_on_table_fold and has_fold and not PASSIVE_LAYOUT_CUES.search(vis_np):
                    return [(3, window)]
                return []
            if PASSIVE_LAYOUT_CUES.search(vis_np) and not has_fold:
                return []
            if has_fold or ('整理' in vis_np and not PASSIVE_LAYOUT_CUES.search(vis_np)):
                return [(3, window)]
            return []

        # Unanalyzed stage 3: never trust file-level polluted tags on long multi-stage recordings.
        if STAGE3_PAY_CUES.search(tag_str):
            return [(4, window)]
        if duration_s >= 30.0:
            w_start = float(window.get('start', 0.0))
            w_end = float(window.get('end', 0.0))
            fold_cutoff = duration_s * (0.46 if duration_s >= 135.0 else 0.62)
            if w_end <= fold_cutoff and not PASSIVE_LAYOUT_CUES.search(tag_str):
                clamped = dict(window, safe_end=min(float(window.get('safe_end', w_end)), round(fold_cutoff, 3)))
                if clamped['safe_end'] > float(clamped.get('safe_start', w_start)) + 1.2:
                    return [(3, clamped)]
            elif w_start >= duration_s * 0.72:
                clamped = dict(window, safe_start=max(float(window.get('safe_start', w_start)), round(duration_s * 0.72, 3)))
                if float(clamped.get('safe_end', w_end)) > clamped['safe_start'] + 1.2:
                    return [('bag', clamped)]
            return []
        if ACTIVE_BAG_TAG.search(tag_str):
            return [('bag', window)]
        if not PASSIVE_LAYOUT_CUES.search(tag_str):
            return [(3, window)]
        return []

    if stage == 4:
        text = tag_str + ' ' + vis_np
        if PAY_CUES.search(text):
            return [(4, window)]
        if ('袋' in vis_np) or ACTIVE_BAG_TAG.search(tag_str):
            # Never disguise bag-stuffing as customer payment (role 4); keep it strictly in 'bag' fallback pool.
            return [('bag', window)]
        return [(4, window)]

    return [(stage, window)]


def _classify_windows(row, all_stage4_are_bag=False, allow_bag_on_table_fold=False):
    """Yield (role, window) pairs with STRICT purity so bagging never contaminates folding."""
    stage = row['stage']
    dur = float(row.get('duration') or 0.0)
    windows = row.get('moments') or []
    if row.get('manual'):
        start = float(row['start'])
        tags = next((m['tags'] for m in windows if m['start'] <= start < m['end']), row.get('labels') or [])
        nominal = moments.NOMINAL_LENGTHS[stage]
        windows = [dict(
            start=start,
            end=min(dur, start + nominal),
            safe_start=start,
            safe_end=dur,
            tags=tags,
            score=2.0,
            verified=True,
        )]

    for window in windows:
        for role, w_out in _window_roles(
            stage, window, duration_s=dur,
            all_stage4_are_bag=all_stage4_are_bag,
            allow_bag_on_table_fold=allow_bag_on_table_fold,
        ):
            yield role, w_out


def _window_single_cap_ms(row, window):
    """Max 1.0x single-shot milliseconds that `_fit_window` can reliably extract from `(row, window)`."""
    dur_ms = int((row.get('media') or {}).get('duration_ms') or round(float(row.get('duration') or 0) * 1000))
    if dur_ms <= 0:
        return 0
    if dur_ms <= 16000:
        return max(800, dur_ms - 100)
    s_lo = max(0, round(float(window.get('safe_start', window['start'])) * 1000))
    s_hi = min(dur_ms, round(float(window.get('safe_end', window['end'])) * 1000))
    span = max(0, s_hi - s_lo)
    pad_lo = max(0, s_lo - 1000)
    pad_hi = min(dur_ms, s_hi + 1000)
    return min(dur_ms - 100, max(span, pad_hi - pad_lo - 100))


def _pool_capacity(entries):
    """Return `(max_single_ms, total_non_overlapping_ms, distinct_count)` for a list of `(role, row, w)`."""
    if not entries:
        return 0, 0, 0
    max_single = max((_window_single_cap_ms(r, w) for _, r, w in entries), default=0)
    by_file = defaultdict(list)
    for _, r, w in entries:
        dur_ms = int((r.get('media') or {}).get('duration_ms') or round(float(r.get('duration') or 0) * 1000))
        if dur_ms <= 16000:
            lo, hi = 0, max(0, dur_ms - 100)
        else:
            lo = max(0, round(float(w.get('safe_start', w['start'])) * 1000) - 500)
            hi = min(dur_ms, round(float(w.get('safe_end', w['end'])) * 1000) + 500)
        if hi > lo:
            by_file[r['hash']].append((lo, hi))
    total_ms = 0
    distinct_spans = 0
    for intervals in by_file.values():
        intervals.sort()
        merged = []
        for lo, hi in intervals:
            if not merged or lo > merged[-1][1]:
                merged.append([lo, hi])
            else:
                merged[-1][1] = max(merged[-1][1], hi)
        for lo, hi in merged:
            span = hi - lo
            total_ms += span
            distinct_spans += max(1, span // 3200)
    return max_single, total_ms, max(1, distinct_spans)


def _broll_priority_tier(row, w):
    """Rank opening B-roll (stage 0) clips:
    0 = 店内日常 / 顾客逛店 with people in frame (or pending VLM visual text)
    1 = 店内日常 / 顾客逛店 without explicit people cue in VLM text, OR other pan clip with explicit people in frame
    2 = other pan clips (店内环境 / 货架陈列 / 门店门头 empty B-roll)
    """
    cat = str(row.get('category') or '').strip()
    vis = str((w or {}).get('visual') or '').strip()
    tags_txt = ' '.join((w or {}).get('tags') or []) + ' ' + ' '.join(row.get('labels') or [])
    full_txt = f'{vis} {tags_txt}'
    has_people = bool(PEOPLE_BROLL_CUES.search(full_txt))
    explicit_empty = bool(NO_PEOPLE_BROLL_CUES.search(vis)) and not has_people
    is_people_cat = cat in PEOPLE_PAN_CATEGORIES
    if is_people_cat:
        if has_people or (not vis and not explicit_empty):
            return 0
        return 1
    if has_people and not explicit_empty:
        return 1
    return 2


def _pool_file_caps(entries):
    """Return descending max 1.0x single-shot capacity (ms) per distinct source file (`row['hash']`)."""
    if not entries:
        return []
    by_file = {}
    for _, r, w in entries:
        h = r['hash']
        cap = _window_single_cap_ms(r, w)
        if cap > by_file.get(h, 0):
            by_file[h] = cap
    return sorted((c for c in by_file.values() if c >= 1000), reverse=True)


def _split_budget(total_ms, count, min_each=2200, max_each=4200):
    """Split a duration cleanly into `count` balanced millisecond shots."""
    if count <= 1:
        return [total_ms]
    out = []
    cur = 0
    for i in range(count):
        nxt = total_ms if i == count - 1 else round((i + 1) * total_ms / count)
        out.append(nxt - cur)
        cur = nxt
    return out


def _overlapping_sentences(start_ms, end_ms, parts, seg_starts, seg_durs):
    if not parts:
        return []
    out = []
    for i, part in enumerate(parts):
        s0 = seg_starts[i]
        s1 = s0 + seg_durs[i]
        if s1 > start_ms and s0 < end_ms:
            clean = part.strip()
            if clean:
                out.append(clean)
    return out


def _reconcile_slot_durations(slots, target_total_ms, parts, seg_starts, seg_durs):
    """Elastically adjust slot durations to match `target_total_ms` without exceeding any slot's source capacity."""
    if not slots:
        return slots
    if target_total_ms > 0:
        for soft_cap in (4600, 5200, 6400, 999999):
            diff = target_total_ms - sum(s['duration_ms'] for s in slots)
            if diff == 0:
                break
            for _ in range(8):
                diff = target_total_ms - sum(s['duration_ms'] for s in slots)
                if diff == 0:
                    break
                if diff > 0:
                    growable = [
                        s for s in slots
                        if min(soft_cap, s['cap_ms']) - s['duration_ms'] > 20
                    ]
                    if not growable:
                        break
                    headrooms = [min(soft_cap, s['cap_ms']) - s['duration_ms'] for s in growable]
                    total_room = sum(headrooms)
                    if total_room <= 0:
                        break
                    allocated = 0
                    for idx, (s, room) in enumerate(zip(growable, headrooms)):
                        add = min(room, diff - allocated if idx == len(growable) - 1 else round(diff * room / total_room))
                        if add > 0:
                            s['duration_ms'] += add
                            allocated += add
                    if allocated == 0:
                        growable[0]['duration_ms'] += min(headrooms[0], diff)
                else:
                    need = -diff
                    shrinkable = [s for s in slots if s['duration_ms'] - s['min_ms'] > 20]
                    if not shrinkable:
                        break
                    slack = [s['duration_ms'] - s['min_ms'] for s in shrinkable]
                    total_slack = sum(slack)
                    if total_slack <= 0:
                        break
                    removed = 0
                    for idx, (s, room) in enumerate(zip(shrinkable, slack)):
                        sub = min(room, need - removed if idx == len(shrinkable) - 1 else round(need * room / total_slack))
                        if sub > 0:
                            s['duration_ms'] -= sub
                            removed += sub
                    if removed == 0:
                        shrinkable[0]['duration_ms'] -= min(slack[0], need)

    cursor = 0
    for s in slots:
        s['start_ms'] = cursor
        s['end_ms'] = cursor + s['duration_ms']
        cursor = s['end_ms']
        s['sentences'] = _overlapping_sentences(s['start_ms'], s['end_ms'], parts, seg_starts, seg_durs)
    return slots


def _build_five_stage_slots(total_ms, parts, seg_durs, outfits, caps, rhythm):
    """Build strict irreversible 5-stage store service timeline (~4.0s per shot with gentle flex):
    Stage 1: 开场泛素材 (优先店内日常/顾客逛店有人出镜；若素材总时长不足文案时长，自动在最前面追加泛素材补齐)
    Stage 2: 依次各套「展示 + 熨烫」(最多 3 套，每镜约 4s 左右，严禁混入叠衣/打包)
    Stage 3: 桌面叠衣整理 (1~2 段叠衣精华，每段约 4s 左右；仅无叠衣时用装袋兜底)
    Stage 4: 顾客付款 (1 段，约 3.5~4s)
    Stage 5: 顾客提袋离店 (1 段，约 3.5~4s，严格位于末尾)
    """
    seg_starts = []
    c = 0
    for d in seg_durs:
        seg_starts.append(c)
        c += d

    TARGET_MS = 4000
    SOFT_MAX_MS = 4800

    broll_single, broll_total, broll_cnt = caps['broll']
    broll_fcaps = caps.get('broll_files') or ([broll_single] if broll_single >= 1200 else [])
    fold_single, fold_total_cap, fold_spans = caps['fold']
    bag_single, bag_total_cap, bag_spans = caps['bag']
    pay_single, pay_total_cap, pay_spans = caps['pay']
    leave_single, _, _ = caps['leave']
    has_broll = broll_single >= 1200
    has_fold = fold_single >= 1200
    has_bag = bag_single >= 1200
    has_pay = pay_single >= 1200
    has_leave = leave_single >= 1200

    outfit_caps = caps['outfits']
    outfit_labels = caps.get('outfit_labels') or {}

    def make_slot(dur_ms, cap_ms, beat_id, outfit, role, label, min_ms=2200, **extra):
        eff_cap = max(1000, cap_ms)
        eff_min = min(min_ms, eff_cap)
        clamped = max(eff_min, min(eff_cap, round(dur_ms)))
        item = dict(
            beat_id=beat_id,
            outfit=outfit,
            role=role,
            label=label,
            duration_ms=clamped,
            cap_ms=eff_cap,
            min_ms=eff_min,
        )
        item.update(extra)
        return item

    # Determine initial per-outfit ironing counts (1~2 distinct files, ~4s each).
    iron_counts = []
    for okey in outfits:
        oc = outfit_caps.get(okey, {})
        i_single, i_total, i_spans = oc.get(2, (0, 0, 0))
        i_fcaps = oc.get('2_files') or ([i_single] if i_single >= 1000 else [])
        if i_single < 1000:
            iron_counts.append(0)
        elif len(i_fcaps) >= 2 and (total_ms <= 0 or total_ms >= 26000):
            iron_counts.append(2)
        else:
            iron_counts.append(1)

    # Plan A (no-ironing batches with per-outfit desktop folding/organizing, e.g. 12.16小宇):
    # Group each outfit's own stage-3 organizing/folding clips directly after that outfit's stage-1 display,
    # mirroring the per-outfit rhythm of ironing batches (开场泛素材2镜 → 第一套[展示+整理叠衣] → 第二套[...] → 第三套[...] → 付款 → 离店).
    any_iron = any(c > 0 for c in iron_counts)
    any_outfit_fold = any(outfit_caps.get(ok, {}).get(3, (0, 0, 0))[0] >= 1000 for ok in outfits)
    grouped_outfit_fold = (not any_iron) and any_outfit_fold

    outfit_fold_counts = []
    outfit_fold_parts_list = []
    for okey in outfits:
        if not grouped_outfit_fold:
            outfit_fold_counts.append(0)
            outfit_fold_parts_list.append([])
            continue
        oc = outfit_caps.get(okey, {})
        f_single, f_total, f_spans = oc.get(3, (0, 0, 0))
        f_parts = list(oc.get('3_parts') or (['any'] if f_single >= 1000 else []))
        outfit_fold_parts_list.append(f_parts)
        if f_single < 1000 or not f_parts:
            outfit_fold_counts.append(0)
        elif len(f_parts) >= 2 and f_spans >= 2 and f_total >= 8000 and (total_ms <= 0 or total_ms >= 34000):
            outfit_fold_counts.append(2)
        else:
            outfit_fold_counts.append(1)

    fold_parts = list(caps.get('fold_parts') or (['any'] if has_fold else []))
    n_fold = 0
    use_bag_fallback = False
    if grouped_outfit_fold:
        n_fold = 0
    elif has_fold:
        if (total_ms > 0 and total_ms < 26000) or len(fold_parts) < 2 or fold_spans < 2 or fold_total_cap < 5600:
            n_fold = 1
        else:
            n_fold = 2
    elif has_bag:
        use_bag_fallback = True
        n_fold = 1 if ((total_ms > 0 and total_ms < 32000) or bag_spans < 2 or bag_total_cap < 5600) else 2

    def build_core(cur_iron_counts, cur_outfit_fold_counts, cur_n_fold):
        slots = []
        # --- PHASE 2: Outfits Show (1) + Iron (2) [or Per-Outfit Organizing/Folding (3) when no ironing], ~4s per shot ---
        for oi, okey in enumerate(outfits):
            disp = outfit_labels.get(okey, okey if isinstance(okey, str) else okey[1])
            oc = outfit_caps.get(okey, {})
            show_single, _, _ = oc.get(1, (0, 0, 0))
            iron_single, _, _ = oc.get(2, (0, 0, 0))
            ofold_single, ofold_total, _ = oc.get(3, (0, 0, 0))
            show_fcaps = oc.get('1_files') or ([show_single] if show_single >= 1000 else [])
            iron_fcaps = oc.get('2_files') or ([iron_single] if iron_single >= 1000 else [])
            if show_single >= 1000:
                sc_ms = min(SOFT_MAX_MS, show_fcaps[0] if show_fcaps else show_single)
                slots.append(make_slot(
                    min(TARGET_MS, sc_ms),
                    sc_ms,
                    f'outfit:{oi}:1',
                    disp,
                    1,
                    f'{disp} · 衣服展示',
                    min_ms=min(2400, sc_ms),
                    outfit_key=okey,
                ))
            ni = cur_iron_counts[oi]
            if ni > 0 and iron_single >= 1000:
                for ii in range(ni):
                    fcap = iron_fcaps[ii] if ii < len(iron_fcaps) else iron_single
                    ic_ms = min(SOFT_MAX_MS, fcap)
                    slots.append(make_slot(
                        min(TARGET_MS, ic_ms),
                        ic_ms,
                        f'outfit:{oi}:2',
                        disp,
                        2,
                        f'{disp} · 衣服熨烫',
                        min_ms=min(2400, ic_ms),
                        outfit_key=okey,
                    ))
            nf = cur_outfit_fold_counts[oi]
            if nf > 0 and ofold_single >= 1000:
                per_of_cap = min(SOFT_MAX_MS, ofold_single, max(2600, ofold_total // nf))
                f_parts = outfit_fold_parts_list[oi] if oi < len(outfit_fold_parts_list) else []
                for fi in range(nf):
                    fpart = f_parts[fi] if (nf >= 2 and fi < len(f_parts)) else ''
                    if fpart == 'top':
                        lbl = f'{disp} · 上装叠衣'
                    elif fpart == 'bottom':
                        lbl = f'{disp} · 下装叠衣'
                    else:
                        lbl = f'{disp} · 整理叠衣' if nf == 1 else f'{disp} · 整理叠衣 {fi + 1}'
                    slots.append(make_slot(
                        min(TARGET_MS, per_of_cap),
                        per_of_cap,
                        f'outfit:{oi}:3',
                        disp,
                        3,
                        lbl,
                        min_ms=min(2400, per_of_cap),
                        outfit_key=okey,
                        fold_index=fi,
                        fold_total=nf,
                        fold_part=fpart,
                    ))

        # --- PHASE 3: 衣服打包 (1~2 段叠衣精华 ~4s/段; 仅不同文件或上装+下装才排2段，单件严禁重复；仅无叠衣时用装袋兜底) ---
        if cur_n_fold > 0 and not use_bag_fallback:
            per_slot_cap = min(SOFT_MAX_MS, fold_single, max(2600, fold_total_cap // cur_n_fold))
            for fi in range(cur_n_fold):
                fpart = fold_parts[fi] if (cur_n_fold >= 2 and fi < len(fold_parts)) else ''
                if fpart == 'top':
                    lbl = '衣服打包 · 上装叠衣'
                elif fpart == 'bottom':
                    lbl = '衣服打包 · 下装叠衣'
                else:
                    lbl = '衣服打包 · 叠衣精华' if cur_n_fold == 1 else f'衣服打包 · 叠衣精华 {fi + 1}'
                slots.append(make_slot(
                    min(TARGET_MS, per_slot_cap),
                    per_slot_cap,
                    f'fold:{fi}',
                    '',
                    3,
                    lbl,
                    min_ms=min(2600, per_slot_cap),
                    fold_index=fi,
                    fold_total=cur_n_fold,
                    fold_part=fpart,
                ))
        elif cur_n_fold > 0 and use_bag_fallback:
            per_slot_cap = min(SOFT_MAX_MS, bag_single, max(2400, bag_total_cap // cur_n_fold))
            for fi in range(cur_n_fold):
                slots.append(make_slot(
                    min(TARGET_MS, per_slot_cap),
                    per_slot_cap,
                    f'pack_fb:{fi}',
                    '',
                    'bag',
                    '衣服打包（装袋兜底）',
                    min_ms=min(2400, per_slot_cap),
                    pack_index=fi,
                    pack_total=cur_n_fold,
                ))

        # --- PHASE 4: 顾客付款 ---
        if has_pay:
            pay_is_fallback = bool(caps.get('pay_is_fallback'))
            if pay_is_fallback:
                cap_pay = min(3400, pay_single)
                want_pay = min(cap_pay, 2600 if total_ms <= 0 or total_ms >= 24000 else 2200)
                min_pay = min(1850, cap_pay)
            else:
                cap_pay = min(SOFT_MAX_MS, pay_single)
                want_pay = min(cap_pay, 3800 if total_ms <= 0 or total_ms >= 24000 else 2800)
                min_pay = min(2200, cap_pay)
            slots.append(make_slot(want_pay, cap_pay, 'close:pay', '', 4, '顾客付款', min_ms=min_pay))

        # --- PHASE 5: 顾客离店 (strictly FINAL shot) ---
        if has_leave:
            cap_leave = min(SOFT_MAX_MS, leave_single)
            want_leave = min(cap_leave, 3800 if total_ms <= 0 or total_ms >= 24000 else 2800)
            slots.append(make_slot(want_leave, cap_leave, 'close:leave', '', 5, '顾客离店', min_ms=min(2200, cap_leave)))

        return slots

    core_slots = build_core(iron_counts, outfit_fold_counts, n_fold)
    # If script duration is shorter than core + natural opening B-roll (2 shots for normal >=32s videos, 1 for short),
    # trim secondary ironing/folding shots first so remaining shots stay comfortably around ~3.5s-4.0s.
    if total_ms > 0:
        want_open_cnt = 2 if (has_broll and len(broll_fcaps) >= 2 and total_ms >= 32000) else (1 if has_broll else 0)
        min_open_reserve = sum(min(3400, f) for f in broll_fcaps[:want_open_cnt]) if want_open_cnt else 0
        while sum(s['duration_ms'] for s in core_slots) + min_open_reserve > total_ms + 1200:
            reduced = False
            for oi in range(len(iron_counts) - 1, -1, -1):
                if iron_counts[oi] > 1:
                    iron_counts[oi] -= 1
                    reduced = True
                    break
            if not reduced:
                for oi in range(len(outfit_fold_counts) - 1, -1, -1):
                    if outfit_fold_counts[oi] > 1:
                        outfit_fold_counts[oi] -= 1
                        reduced = True
                        break
            if not reduced and n_fold > 1:
                n_fold -= 1
                reduced = True
            if not reduced:
                break
            core_slots = build_core(iron_counts, outfit_fold_counts, n_fold)

    core_ms = sum(s['duration_ms'] for s in core_slots)
    if total_ms <= 0:
        default_open = (min(TARGET_MS, broll_fcaps[0]) + (min(TARGET_MS, broll_fcaps[1]) if len(broll_fcaps) >= 2 else 0)) if has_broll else 0
        total_ms = core_ms + default_open

    # --- PHASE 1: 开场泛素材（常规固定 2 段；仅当正片 + 2 段泛素材仍短于真实口播时长时，才按最小数量在开头追加泛素材兜底！） ---
    open_slots = []
    if has_broll:
        need_open_ms = max(0, total_ms - core_ms)
        core_cap_ms = sum(s['cap_ms'] for s in core_slots)
        core_min_ms = sum(s['min_ms'] for s in core_slots)
        max_broll_slots = max(1, len(broll_fcaps))
        two_open_cap = sum(min(SOFT_MAX_MS, f) for f in broll_fcaps[:2]) if len(broll_fcaps) >= 2 else 0
        if len(broll_fcaps) < 2 or total_ms < 28000 or (total_ms - core_min_ms) < 5200:
            n_open = 1
        elif total_ms <= core_cap_ms + two_open_cap:
            n_open = 2
        else:
            extra_open_ms = max(0, total_ms - core_cap_ms)
            n_open = min(max_broll_slots, max(3, (extra_open_ms + 4599) // 4600))
        open_budget = max(min(2400, broll_single) * n_open, min(need_open_ms, n_open * TARGET_MS))
        open_pieces = _split_budget(open_budget, n_open)
        for oi, piece in enumerate(open_pieces):
            fcap = broll_fcaps[oi] if oi < len(broll_fcaps) else broll_single
            ocap = min(SOFT_MAX_MS, fcap)
            lbl = '泛素材 · 开场' if oi == 0 else (f'泛素材 · 店内氛围' if n_open == 2 else f'泛素材 · 店内氛围 {oi + 1}')
            open_slots.append(make_slot(
                min(piece, ocap),
                ocap,
                'open',
                '',
                0,
                lbl,
                min_ms=min(2200, ocap),
            ))

    raw_slots = open_slots + core_slots

    # If the store still has fewer total B-roll files than needed for a very long script,
    # allow slots' hard cap to relax gently up to their true single-file capacity so total_ms is still met cleanly.
    if total_ms > 0 and sum(s['cap_ms'] for s in raw_slots) < total_ms:
        for s in raw_slots:
            if s['role'] == 0:
                s['cap_ms'] = max(s['cap_ms'], min(7000, broll_single))
            elif s['role'] in (1, 2):
                oc = outfit_caps.get(s.get('outfit_key', s['outfit']), {})
                fc = oc.get(f"{s['role']}_files") or []
                single = fc[0] if fc else oc.get(s['role'], (0, 0, 0))[0]
                s['cap_ms'] = max(s['cap_ms'], min(6800, single))
            elif s['role'] == 3:
                oc = outfit_caps.get(s.get('outfit_key'), {}) if s.get('outfit_key') else {}
                of_single = oc.get(3, (0, 0, 0))[0] if oc else fold_single
                s['cap_ms'] = max(s['cap_ms'], min(6000, of_single or fold_single))

    return _reconcile_slot_durations(raw_slots, total_ms, parts, seg_starts, seg_durs)


def _fit_window(row, window, target_ms, used_spans, role, allow_speedup=False):
    """Fit a source window strictly inside its core action range at 1.0x natural speed (like 0a5a94ec)."""
    dur_ms = int(row['media']['duration_ms'])
    if dur_ms < target_ms:
        return None
    # Keep 1.0x natural speed as primary choice (matching 0a5a94ec's crisp, calm feel).
    pref_rates = [1.0, 1.12] if allow_speedup else [1.0]

    w_start = round(float(window['start']) * 1000)
    w_end = round(float(window['end']) * 1000)
    w_mid = (w_start + w_end) // 2
    s_lo = max(0, round(float(window.get('safe_start', window['start'])) * 1000))
    s_hi = min(dur_ms, round(float(window.get('safe_end', window['end'])) * 1000))
    if s_hi <= s_lo:
        s_lo, s_hi = w_start, w_end

    def free_intervals(lo, hi):
        spans = [(lo, hi)]
        for ua, ub in sorted(used_spans):
            nxt = []
            for a, b in spans:
                if ub <= a or ua >= b:
                    nxt.append((a, b))
                else:
                    if ua > a:
                        nxt.append((a, ua))
                    if ub < b:
                        nxt.append((ub, b))
            spans = nxt
        return spans

    # STRICT CORE-ACTION BOUNDARIES:
    # 1. Try exact cut-safe verified/VLM span [s_lo, s_hi].
    # 2. Allow a gentle ±1.0s breathing margin around [s_lo, s_hi] ONLY if needed to fit target_ms.
    # 3. Only allow whole-file [0, dur_ms] for SHORT videos (<= 16s) where the whole clip is one action!
    #    NEVER jump randomly into 174s or 266s of a 274s unverified raw video!
    search_bounds = [(s_lo, s_hi)]
    pad_lo = max(0, s_lo - 1000)
    pad_hi = min(dur_ms, s_hi + 1000)
    if pad_lo < s_lo or pad_hi > s_hi:
        search_bounds.append((pad_lo, pad_hi))
    if dur_ms <= 16000 and (pad_lo > 0 or pad_hi < dur_ms):
        search_bounds.append((0, dur_ms))

    for bi, (lo, hi) in enumerate(search_bounds):
        avail_spans = free_intervals(lo, hi)
        for rate_try in pref_rates:
            src_len = round(target_ms * rate_try)
            if src_len < target_ms or src_len > dur_ms:
                continue
            best_pos = None
            best_dist = None
            for a, b in avail_spans:
                if b - a < src_len:
                    continue
                if row.get('manual'):
                    cand_start = max(a, min(b - src_len, w_start))
                else:
                    cand_start = max(a, min(b - src_len, w_mid - src_len // 2))
                dist = abs((cand_start + src_len // 2) - w_mid)
                if best_dist is None or dist < best_dist:
                    best_dist = dist
                    best_pos = (cand_start, cand_start + src_len)
            if best_pos is not None:
                src_s, src_e = best_pos
                actual_rate = (src_e - src_s) / target_ms
                if 1.0 <= actual_rate <= 2.0 and valid_timing(
                    dict(source_start_ms=src_s, source_end_ms=src_e, playback_rate=actual_rate), target_ms
                ):
                    return dict(
                        source_start_ms=src_s,
                        source_end_ms=src_e,
                        playback_rate=round(actual_rate, 4),
                        in_safe_span=(bi == 0),
                    )
    return None


def _clip_entry_from_fit(row, window, role, label, slot, fit, beat_sem, alternatives):
    clip_outfit = (slot.get('outfit') or row.get('outfit', '')) if role in (1, 2) else slot.get('outfit', '')
    return dict(
        id=row['id'],
        stage=row['stage'],
        role=role,
        outfit=clip_outfit,
        label=label,
        start=round(fit['source_start_ms'] / 1000, 3),
        end=round(fit['source_end_ms'] / 1000, 3),
        source_start_ms=fit['source_start_ms'],
        source_end_ms=fit['source_end_ms'],
        playback_rate=fit['playback_rate'],
        length=round(slot['duration_ms'] / 1000, 3),
        duration_ms=slot['duration_ms'],
        timeline_start_ms=slot['start_ms'],
        timeline_end_ms=slot['end_ms'],
        sentences=slot.get('sentences', []),
        relative=row['relative'],
        tags=window.get('tags', []),
        match=beat_sem or window.get('semantic'),
        alternatives=alternatives,
    )


def _measure_cloned_voice_durations(parts, *, force=False):
    """Measure exact natural speaking durations for `parts` using the active cloned Qwen3-TTS voice.
    Skipped automatically during unit tests unless `force=True`, and gracefully returns None on failure.
    """
    if not parts:
        return None
    import sys
    if not force and 'unittest' in sys.modules:
        return None
    try:
        from app.video import video_narration as voice
        return voice.measure_segments(parts, ROOT.parent / 'production')
    except Exception:
        return None


def plan(opts):
    cat = catalog()
    all_ready = [r for r in cat['items'] if r['ready'] and r['store'] == opts.get('store')]
    if not all_ready:
        raise ValueError('所选门店没有已解析的素材')

    aspect_ratio = opts.get('aspect_ratio') or '9:16'
    wanted_orient = 'portrait' if aspect_ratio == '9:16' else 'landscape'
    orient_warning = []

    # Group by (career, style) across batches unless user explicitly pinned a single batch,
    # so we can accurately count ALL outfits for (store, style, career) and randomly pick 3 when > 3.
    pin_batch = bool(opts.get('batch'))
    groups = defaultdict(list)
    for r in all_ready:
        if r['stage'] and all(not opts.get(k) or r[k] == opts[k] for k in ('career', 'batch', 'style', 'outfit')):
            gkey = (r['career'], r['style'], r['batch']) if pin_batch else (r['career'], r['style'])
            groups[gkey].append(r)
    if not groups:
        raise ValueError('所选范围没有已解析的顾客素材')

    oriented_broll = [r for r in all_ready if r['stage'] == 0 and r.get('orientation') == wanted_orient]
    broll_rows = oriented_broll if oriented_broll else [r for r in all_ready if r['stage'] == 0]

    copy_text = (opts.get('copy') or '').strip()
    project_name = (opts.get('project_name') or '').strip()
    match_text = '\n'.join(x for x in (copy_text, project_name) if x)
    benchmark_account = (opts.get('benchmark_account') or '').strip()
    speech_rate = max(2.5, min(6.5, float(opts.get('speech_rate') or 4.5)))
    overrides = opts.get('overrides') or {}

    def valid_outfits_of(group):
        group_has_stage3 = any(r['stage'] == 3 for r in group)
        raw = sorted({(r['batch'], r['outfit']) for r in group if r['outfit']}, key=lambda x: (x[0], _outfit_order(x[1])))
        valid = []
        g_skip = []
        for bname, oname in raw:
            o_rows = [r for r in group if r['batch'] == bname and r['outfit'] == oname]
            roles = {r['stage'] for r in o_rows}
            batch_has_stage3 = any(r['stage'] == 3 and r['batch'] == bname for r in group)
            lbl = oname if len({x[0] for x in raw}) <= 1 else f'{bname}/{oname}'
            if 1 not in roles:
                g_skip.append(lbl + ' 缺少01_衣服展示，已跳过整套')
                continue
            if not (roles & {2, 3}) and not batch_has_stage3 and not group_has_stage3:
                g_skip.append(lbl + ' 缺少02_衣服熨烫或03_衣服打包，已跳过整套')
                continue
            valid.append((bname, oname))
        return valid, g_skip

    def row_text_rank(r):
        if not match_text:
            return 0.0
        score = 0.0
        if r['career'] and r['career'] in match_text:
            score += 16.0
        if r['style'] and r['style'] in match_text:
            score += 6.0
        for hint in _career_terms(r['career']):
            if hint != r['career'] and hint in match_text:
                score += 2.5
        for lbl in r.get('labels', []):
            if lbl and len(lbl) >= 2 and lbl not in STAGES and lbl in match_text:
                score += min(4.0, len(lbl) + 0.5)
        return score

    def group_relevance(group):
        career = group[0]['career']
        career_tier = _career_match_tier(career, match_text)
        valid_outs, _ = valid_outfits_of(group)
        n_valid = len(valid_outs)
        has_fold_or_pack = 1 if any(r['stage'] in (3, 4) for r in group) else 0
        has_leave_clip = 1 if any(r['stage'] == 5 for r in group) else 0
        has_multi = 1 if n_valid >= 2 else 0
        orient_fit = 1 if sum(1 for r in group if r.get('orientation') == wanted_orient) >= (len(group) / 2) else 0
        outfit_fit = 2 if n_valid >= 3 else (1 if n_valid >= 2 else 0)
        coverage = len({(r['batch'], r['outfit'], r['stage']) for r in group if r['outfit'] and r['stage'] <= 3})
        text_score = max((row_text_rank(r) for r in group), default=0.0)
        return (
            career_tier,
            1 if n_valid > 0 else 0,
            has_fold_or_pack,
            orient_fit,
            has_multi,
            outfit_fit,
            has_leave_clip,
            text_score,
            coverage,
            len({r['stage'] for r in group}),
        )

    ranked_groups = sorted(groups.values(), key=group_relevance, reverse=True)
    parts = split_text(copy_text) if copy_text else []
    duration_source = 'speech_rate'
    effective_rate = speech_rate
    if parts:
        measured = (
            _measure_cloned_voice_durations(parts, force=bool(opts.get('_force_cloned_voice_timing')))
            if opts.get('use_cloned_voice_timing', True)
            else None
        )
        if measured:
            seg_durs, total_ms = measured
            duration_source = 'cloned_voice'
            ch_cnt = chars(copy_text)
            if ch_cnt > 0 and total_ms > 0:
                effective_rate = round(max(2.5, min(6.5, ch_cnt / (total_ms / 1000.0))), 2)
        else:
            seg_durs, total_ms = _segment_durations(parts, speech_rate)
    else:
        seg_durs, total_ms = ([], 0)

    chosen = None
    all_valid_outfits = []
    skipped = []
    for candidate_group in ranked_groups:
        valid_outfits, g_skipped = valid_outfits_of(candidate_group)
        if valid_outfits:
            chosen = list(candidate_group)
            all_valid_outfits = list(valid_outfits)
            skipped = list(orient_warning) + g_skipped
            break
    if not chosen:
        raise ValueError('没有符合条件的完整套装素材（每套至少需含衣服展示及熨烫/打包）。')

    if match_text and _career_match_tier(chosen[0]['career'], match_text) < 2:
        skipped.append(f"当前门店无与文案完全同名的职业目录，已锁定最相近职业：{chosen[0]['career']} / {chosen[0]['style']}")

    # Target up to 3 outfits for (store, style, career):
    # - <= 3 available outfits -> keep ALL available outfits
    # - > 3 available outfits -> randomly pick 3 (unless preview/explicit outfit filter pins them)
    outfits = list(all_valid_outfits)
    if not opts.get('outfit') and len(outfits) > 3:
        pinned_from_preview = []
        if opts.get('preview'):
            by_cid = {r['id']: r for r in chosen}
            seen_pk = set()
            for item in opts['preview']:
                cid = item[0] if isinstance(item, (list, tuple)) and item else None
                rr = by_cid.get(cid)
                if rr and rr['stage'] in (1, 2) and rr['outfit']:
                    pk = (rr['batch'], rr['outfit'])
                    if pk in outfits and pk not in seen_pk:
                        seen_pk.add(pk)
                        pinned_from_preview.append(pk)
        if pinned_from_preview:
            outfits = sorted(pinned_from_preview[:3], key=lambda x: (x[0], _outfit_order(x[1])))
        else:
            rng = random.Random(opts['seed']) if opts.get('seed') is not None else random
            outfits = sorted(rng.sample(outfits, 3), key=lambda x: (x[0], _outfit_order(x[1])))

    chosen_batches = sorted({b for b, _ in outfits})
    single_batch_selected = len(chosen_batches) == 1
    outfit_labels = {}
    for oi, (bname, oname) in enumerate(outfits):
        if single_batch_selected:
            outfit_labels[(bname, oname)] = oname
        else:
            outfit_labels[(bname, oname)] = FIXED_OUTFITS[oi] if oi < len(FIXED_OUTFITS) else f'第{oi + 1}套'

    outfits_set = set(outfits)
    # Retain ALL stage 3/4/5 files of the selected outfits' batches (and group fallback if selected batches lack 3/4/5).
    selected_batch_set = set(chosen_batches)
    active_chosen = [
        r for r in chosen
        if (r['stage'] in (1, 2) and (r['batch'], r['outfit']) in outfits_set)
        or (r['stage'] in (3, 4, 5) and r['batch'] in selected_batch_set)
    ]
    for st_need in (3, 4, 5):
        if not any(r['stage'] == st_need for r in active_chosen):
            active_chosen.extend(r for r in chosen if r['stage'] == st_need)

    stage4_rows = [r for r in active_chosen if r['stage'] == 4]
    all_stage4_bag = bool(stage4_rows) and all(
        (('袋' in POCKET_RE.sub('', str(w.get('visual') or ''))) or ACTIVE_BAG_TAG.search(' '.join(w.get('tags', []))))
        and not PAY_CUES.search(' '.join(w.get('tags', [])) + ' ' + str(w.get('visual') or ''))
        for r in stage4_rows for w in (r.get('moments') or [])
    )

    pool_options = []
    for r in active_chosen:
        row_roles = list(_classify_windows(r, all_stage4_are_bag=all_stage4_bag, allow_bag_on_table_fold=False))
        if r['stage'] == 3:
            # 1) If human/curated verified pure-folding windows exist on this file, trust ONLY verified windows for role=3
            #    (and clamp safe_start/safe_end tightly around verified bounds so drifted VLM spans never stretch them into bagging).
            ver_folds = []
            ver_raw = [w for role, w in row_roles if role == 3 and w.get('verified')]
            if ver_raw:
                ver_folds = [
                    (
                        3,
                        dict(
                            w,
                            safe_start=max(0.0, max(float(w.get('safe_start', w['start'])), float(w['start']) - 1.5)),
                            safe_end=min(float(r['duration']), min(float(w.get('safe_end', w['end'])), float(w['end']) + 2.2)),
                        ),
                    )
                    for w in ver_raw
                ]
                row_roles = ver_folds + [(role, w) for role, w in row_roles if role != 3]
            elif float(r.get('duration') or 0.0) >= 135.0:
                # 2) On >=135s combined folding+bagging recordings (VLM subsampled at 2s intervals), VLM timestamps can drift
                #    into the second-half bag-stuffing section. Keep pure folding strictly in the first 48% when early windows exist.
                cutoff_s = round(float(r['duration']) * 0.48, 3)
                early_folds = []
                for role, w in row_roles:
                    if role == 3 and float(w['start']) <= cutoff_s - 1.5:
                        w_clamped = dict(
                            w,
                            end=min(float(w['end']), cutoff_s),
                            safe_end=min(float(w.get('safe_end', w['end'])), cutoff_s),
                        )
                        if w_clamped['safe_end'] > float(w_clamped.get('safe_start', w_clamped['start'])) + 1.2:
                            early_folds.append((3, w_clamped))
                if early_folds:
                    row_roles = early_folds + [(role, w) for role, w in row_roles if role != 3]
        for role, w in row_roles:
            pool_options.append((role, r, w))

    # Safety fallback ONLY if strict bag-free folding yielded 0 windows for a batch that DOES have stage 3 files
    # (e.g. an untouched empty bag sat on the table edge during folding, with no active bag-stuffing).
    if not any(role == 3 for role, _, _ in pool_options) and any(r['stage'] == 3 for r in active_chosen):
        for r in active_chosen:
            if r['stage'] != 3:
                continue
            for role, w in _classify_windows(r, all_stage4_are_bag=all_stage4_bag, allow_bag_on_table_fold=True):
                if role == 3:
                    pool_options.append((role, r, w))

    broll_options = [(0, r, w) for r in broll_rows for _, w in _classify_windows(r)]

    # Measure exact 1.0x source capacities per phase and per (batch, outfit) so NO slot ever starves or overflows.
    outfit_caps = {}
    avail_roles_by_outfit = {}
    for okey in outfits:
        bname, oname = okey
        s1_entries = [x for x in pool_options if x[0] == 1 and x[1]['batch'] == bname and x[1]['outfit'] == oname]
        s2_entries = [x for x in pool_options if x[0] == 2 and x[1]['batch'] == bname and x[1]['outfit'] == oname]
        s3_entries = [x for x in pool_options if x[0] == 3 and x[1]['batch'] == bname and x[1]['outfit'] == oname]
        outfit_caps[okey] = {
            1: _pool_capacity(s1_entries),
            2: _pool_capacity(s2_entries),
            3: _pool_capacity(s3_entries),
            '1_files': _pool_file_caps(s1_entries),
            '2_files': _pool_file_caps(s2_entries),
            '3_files': _pool_file_caps(s3_entries),
            '3_parts': _outfit_fold_parts(s3_entries),
        }
        roles_here = set()
        if s1_entries:
            roles_here.add(1)
        if s2_entries:
            roles_here.add(2)
        if s3_entries or any(x[0] == 3 for x in pool_options):
            roles_here.add(3)
        avail_roles_by_outfit[okey] = roles_here

    fold_entries = [x for x in pool_options if x[0] == 3]
    bag_entries = [x for x in pool_options if x[0] == 'bag']
    pay_entries = [x for x in pool_options if x[0] == 4]
    leave_entries = [x for x in pool_options if x[0] == 5]

    # Same-store generic checkout fallback (2~3s cash handover / barcode scanner / QR stand) when chosen batch has no 04_顾客付款.
    pay_is_fallback = False
    if not pay_entries:
        chosen_hashes = {r.get('hash') for r in active_chosen if r.get('hash')}
        chosen_style = chosen[0].get('style') or ''
        fb_candidates = []
        for r_cand in all_ready:
            if r_cand['stage'] != 4 or r_cand.get('hash') in chosen_hashes:
                continue
            valid_pay_ws = []
            for role_c, w_c in _classify_windows(r_cand, all_stage4_are_bag=False):
                if role_c != 4:
                    continue
                w_txt = ' '.join(w_c.get('tags') or []) + ' ' + str(w_c.get('visual') or '')
                if GENERIC_CHECKOUT_CUES.search(w_txt) and _window_single_cap_ms(r_cand, w_c) >= 1800:
                    valid_pay_ws.append(w_c)
            if not valid_pay_ws:
                continue
            best_w = max(
                valid_pay_ws,
                key=lambda w_c: (
                    0 if PERSON_CLASH_CUES.search(str(w_c.get('visual') or '')) else 1,
                    1 if re.search(r'现金交接|递出.{0,8}纸币|抬起纸币|粉红色纸币|百元纸币|人民币|清点', ' '.join(w_c.get('tags') or []) + ' ' + str(w_c.get('visual') or '')) else 0,
                    0 if re.search(r'平铺.{0,6}衣物|吊牌', str(w_c.get('visual') or '') + ' ' + ' '.join(w_c.get('tags') or [])) else 1,
                    1 if w_c.get('verified') else 0,
                    float(w_c.get('score', 0.0)),
                ),
            )
            best_txt = ' '.join(best_w.get('tags') or []) + ' ' + str(best_w.get('visual') or '')
            rank_key = (
                0 if PERSON_CLASH_CUES.search(str(best_w.get('visual') or '')) else 1,
                1 if re.search(r'现金交接|递出.{0,8}纸币|抬起纸币|粉红色纸币|百元纸币|人民币|清点', best_txt) else 0,
                0 if re.search(r'平铺.{0,6}衣物|吊牌', best_txt) else 1,
                1 if _window_single_cap_ms(r_cand, best_w) >= 2300 else 0,
                1 if r_cand.get('orientation') == wanted_orient else 0,
                1 if (chosen_style and r_cand.get('style') == chosen_style) else 0,
                1 if best_w.get('verified') else 0,
            )
            fb_candidates.append((rank_key, r_cand, valid_pay_ws))

        fb_candidates.sort(key=lambda x: x[0], reverse=True)
        seen_fb_hashes = set()
        added_fb = []
        for _, r_cand, valid_pay_ws in fb_candidates:
            h = r_cand.get('hash') or r_cand['id']
            if h in seen_fb_hashes:
                continue
            seen_fb_hashes.add(h)
            rr = dict(r_cand, outfit='')
            active_chosen.append(rr)
            for w_c in valid_pay_ws:
                entry = (4, rr, w_c)
                pool_options.append(entry)
                pay_entries.append(entry)
            added_fb.append(r_cand)
            if len(added_fb) >= 2:
                break
        if pay_entries and added_fb:
            pay_is_fallback = True
            skipped.append(f'当前批次未拍04_顾客付款，已从同店借用通用收银短镜（{added_fb[0]["career"]}/{added_fb[0]["batch"]}）')

    caps = dict(
        broll=_pool_capacity(broll_options),
        broll_files=_pool_file_caps(broll_options),
        outfits=outfit_caps,
        outfit_labels=outfit_labels,
        fold=_pool_capacity(fold_entries),
        fold_parts=_outfit_fold_parts(fold_entries),
        bag=_pool_capacity(bag_entries),
        pay=_pool_capacity(pay_entries),
        pay_is_fallback=pay_is_fallback,
        leave=_pool_capacity(leave_entries),
    )
    has_pay_or_bag = bool(bag_entries or pay_entries)
    has_leave = bool(leave_entries)

    # Detect whether folding clips are per-outfit (multiple outfits have own stage 3) vs shared multi-outfit stage 3.
    outfits_with_own_fold = {(r['batch'], r['outfit']) for role, r, _ in fold_entries if (r['batch'], r['outfit']) in outfits_set}
    per_outfit_folding = len(outfits_with_own_fold) >= 2
    outfit_fold_spans = {}
    for okey in outfits:
        bname, oname = okey
        s3_e = [x for x in fold_entries if x[1]['batch'] == bname and x[1]['outfit'] == oname]
        if s3_e:
            outfit_fold_spans[okey] = (
                min(float(w.get('safe_start', w['start'])) for _, _, w in s3_e),
                max(float(w.get('safe_end', w['end'])) for _, _, w in s3_e),
            )
    outfit_order_index = {okey: idx for idx, okey in enumerate(outfits)}
    fold_span_lo = min((float(w.get('safe_start', w['start'])) for _, _, w in fold_entries), default=0.0)
    fold_span_hi = max((float(w.get('safe_end', w['end'])) for _, _, w in fold_entries), default=0.0)
    bag_span_lo = min((0.5 * (float(w['start']) + float(w['end'])) for _, _, w in bag_entries), default=0.0)
    bag_span_hi = max((0.5 * (float(w['start']) + float(w['end'])) for _, _, w in bag_entries), default=0.0)

    profiles = learning.benchmark_profiles()
    prelim_rhythm = learning.choose_rhythm(profiles, benchmark_account, [])
    slots = _build_five_stage_slots(total_ms, parts, seg_durs, outfits, caps, prelim_rhythm)

    # Beat-local benchmark & semantic scoring.
    beat_map = {}
    for s in slots:
        bid = s['beat_id']
        if bid not in beat_map:
            beat_map[bid] = dict(id=bid, role=s['role'], sentences=[], text='')
        for sent in s.get('sentences', []):
            if sent not in beat_map[bid]['sentences']:
                beat_map[bid]['sentences'].append(sent)
    beat_defs = []
    for b in beat_map.values():
        b['text'] = '。'.join(b['sentences'])
        beat_defs.append(b)

    score_rows = active_chosen + broll_rows
    trace = learning.score_beats(score_rows, beat_defs, copy=copy_text, benchmark_account=benchmark_account)

    used_spans = defaultdict(list)
    used_hashes_by_outfit_role = defaultdict(set)
    used_broll_hashes = set()
    used_broll_cats = set()
    last_end_by_hash = {}
    by_id = {r['id']: r for r in score_rows}
    clips = []

    def score_candidate(role, row, w, slot, fit=None, prev_clip_id=None):
        bid = slot['beat_id']
        beat_sem = (w.get('beat_scores') or {}).get(bid) or w.get('semantic') or {}
        tags = w.get('tags') or []
        vis_str = str(w.get('visual') or '')
        slot_text = ' '.join(slot.get('sentences') or []) or copy_text
        text_hits = sum(1 for t in tags if t and len(t) >= 2 and t not in STAGES and t in slot_text)
        safe_len = max(0.0, float(w.get('safe_end', w['end'])) - float(w.get('safe_start', w['start'])))
        target_s = slot['duration_ms'] / 1000.0

        prior = 0.0
        if w.get('verified'):
            prior += 1.15
        if role == 0:
            b_tier = _broll_priority_tier(row, w)
            if b_tier == 0:
                prior += 1.40
                if PEOPLE_BROLL_CUES.search(vis_str + ' ' + ' '.join(tags)):
                    prior += 0.65
                if row.get('category') in PEOPLE_PAN_CATEGORIES and row.get('category') not in used_broll_cats:
                    prior += 0.25
            elif b_tier == 1:
                prior += 0.55
        elif role == 1:
            if row['duration'] <= 28:
                prior += .75
            elif row['duration'] > 60 and not w.get('verified'):
                prior -= .90
            if PULL_CUES.search(' '.join(tags)):
                prior += .40
        elif role == 2:
            if IRON_END_CUES.search(vis_str):
                prior -= .55
        elif role == 3:
            if FOLD_CUES.search(vis_str + ' ' + ' '.join(tags)):
                prior += .70
            if '折叠压平' in tags:
                prior += .20
            # Chronological zone alignment for 2-shot folding highlights so Shot 1 and Shot 2 show distinct actions/garments.
            ft = int(slot.get('fold_total') or 1)
            fi = int(slot.get('fold_index') or 0)
            okey_fold = slot.get('outfit_key')
            if okey_fold and okey_fold in outfit_fold_spans:
                z_base_lo, z_base_hi = outfit_fold_spans[okey_fold]
            elif not per_outfit_folding:
                z_base_lo, z_base_hi = fold_span_lo, fold_span_hi
            else:
                z_base_lo, z_base_hi = 0.0, 0.0
                # For shared tail folding when multiple outfits have own stage 3, gently keep outfit order (第一套 -> 第二套 -> 第三套).
                r_okey = (row.get('batch'), row.get('outfit'))
                if ft >= 2 and r_okey in outfit_order_index:
                    o_idx = outfit_order_index[r_okey]
                    target_o = min(len(outfits) - 1, round(fi * max(1, len(outfits) - 1) / max(1, ft - 1)))
                    if o_idx == target_o:
                        prior += .45
            if ft >= 2 and (z_base_hi - z_base_lo) >= 10.0 and fit:
                span_total = z_base_hi - z_base_lo
                z_lo = z_base_lo + span_total * (fi / ft)
                z_hi = z_base_lo + span_total * ((fi + 1) / ft)
                z_mid = 0.5 * (z_lo + z_hi)
                c_sec = 0.5 * (fit['source_start_ms'] + fit['source_end_ms']) / 1000.0
                if (z_lo - 1.0) <= c_sec <= (z_hi + 1.0):
                    prior += 1.45
                prior -= min(2.4, abs(c_sec - z_mid) / max(6.0, span_total / ft) * 1.10)

        if slot['role'] in ('pay_pack', 'bag', 4):
            w_all_txt = ' '.join(tags) + ' ' + vis_str
            if role == 4:
                if GENERIC_CHECKOUT_CUES.search(w_all_txt):
                    prior += .75
                if pay_is_fallback:
                    if re.search(r'现金交接|递出.{0,8}纸币|抬起纸币|粉红色纸币|百元纸币|人民币|清点', w_all_txt):
                        prior += 1.40
                    if re.search(r'平铺.{0,6}衣物|吊牌', w_all_txt):
                        prior -= 1.60
                    if PERSON_CLASH_CUES.search(vis_str):
                        prior -= 1.25
            if role == 'bag' and ACTIVE_BAG_VIS.search(POCKET_RE.sub('', vis_str)):
                prior += .55
            pt = int(slot.get('pack_total') or 1)
            pi = int(slot.get('pack_index') or 0)
            if role == 'bag' and pt >= 2 and (bag_span_hi - bag_span_lo) >= 8.0 and fit:
                b_span = bag_span_hi - bag_span_lo
                z_lo = bag_span_lo + b_span * (pi / pt)
                z_hi = bag_span_lo + b_span * ((pi + 1) / pt)
                z_mid = 0.5 * (z_lo + z_hi)
                c_sec = 0.5 * (fit['source_start_ms'] + fit['source_end_ms']) / 1000.0
                if (z_lo - 0.5) <= c_sec <= (z_hi + 0.5):
                    prior += 1.65
                prior -= min(2.4, abs(c_sec - z_mid) / max(5.0, b_span / pt) * 1.25)

        continuity = 0.0
        outfit_key = (slot.get('outfit_key') or slot.get('outfit') or '', role)
        reused_in_outfit_role = role in (1, 2) and row['hash'] in used_hashes_by_outfit_role[outfit_key]
        if reused_in_outfit_role:
            if prev_clip_id and row['id'] == prev_clip_id:
                # Last-resort contiguous continuation on the same file when all distinct files are exhausted.
                continuity -= 3.5
            else:
                # Hard anti-ping-pong penalty: never jump A -> B -> A back to an earlier garment.
                continuity -= 9.0
        elif prev_clip_id and row['id'] == prev_clip_id:
            continuity -= (2.0 if role == 0 else .15)
        if fit and row['hash'] in last_end_by_hash:
            prev_end = last_end_by_hash[row['hash']]
            okey_fold = slot.get('outfit_key')
            fold_span_here = (
                (outfit_fold_spans[okey_fold][1] - outfit_fold_spans[okey_fold][0])
                if (role == 3 and okey_fold and okey_fold in outfit_fold_spans)
                else (fold_span_hi - fold_span_lo)
            )
            if role == 3 and fold_span_here >= 14.0:
                # Encourage >=8s separation between 2 folding highlight clips so we never slice 2 halves of the exact same garment!
                if fit['source_start_ms'] >= prev_end + 8000:
                    continuity += .95
                elif fit['source_start_ms'] >= prev_end:
                    continuity -= 1.10
                else:
                    continuity -= 2.60
            elif fit['source_start_ms'] >= prev_end:
                continuity += (.75 if role in (3, 'bag') else (.15 if reused_in_outfit_role else .35))
            else:
                continuity -= (2.40 if role in (3, 'bag') else (3.50 if reused_in_outfit_role else .95))

        val = (
            float(w.get('score', 0.0))
            + float(beat_sem.get('bonus', 0.0)) * 1.15
            + min(2.5, text_hits * .30)
            + prior
            + (.20 if safe_len >= target_s else -.15)
            + continuity
        )
        return val, beat_sem

    def candidate_tiers(slot):
        role = slot['role']
        outfit = slot['outfit']
        if role == 0:
            t0_unused = [x for x in broll_options if _broll_priority_tier(x[1], x[2]) == 0 and x[1]['hash'] not in used_broll_hashes]
            t1_unused = [x for x in broll_options if _broll_priority_tier(x[1], x[2]) == 1 and x[1]['hash'] not in used_broll_hashes]
            t2_unused = [x for x in broll_options if _broll_priority_tier(x[1], x[2]) >= 2 and x[1]['hash'] not in used_broll_hashes]
            t_used = [x for x in broll_options if x[1]['hash'] in used_broll_hashes]
            tiers_out = [t for t in (t0_unused, t1_unused, t2_unused, t_used) if t]
            tiers_out.append([x for x in pool_options if x[0] == 1])
            return tiers_out
        if role == 'bag':
            return [[x for x in pool_options if x[0] == 'bag']]
        if role == 4:
            return [[x for x in pool_options if x[0] == 4]]
        if role == 'pay_pack':
            return [[x for x in pool_options if x[0] in ('bag', 4)]]
        if role == 5:
            return [[x for x in pool_options if x[0] == 5]]
        if role == 3:
            # Phase 3 Desktop Folding: NEVER fall back to bagging/payment!
            okey = slot.get('outfit_key')
            fpart = slot.get('fold_part') or ''
            if isinstance(okey, tuple) and len(okey) == 2:
                own = [x for x in pool_options if x[0] == 3 and x[1]['batch'] == okey[0] and x[1]['outfit'] == okey[1]]
                if own:
                    if fpart in ('top', 'bottom'):
                        part_hits = [x for x in own if _fold_garment_part(x[2]) == fpart]
                        if part_hits:
                            return [part_hits, own]
                    if fpart == 'file':
                        used_here = used_hashes_by_outfit_role[(okey, 3)]
                        unused = [x for x in own if x[1]['hash'] not in used_here]
                        if unused:
                            return [unused, own]
                    return [own]
            all_fold = [x for x in pool_options if x[0] == 3]
            if per_outfit_folding and outfit:
                own = [x for x in all_fold if x[1]['outfit'] == outfit]
                if own:
                    return [own, all_fold]
            if fpart in ('top', 'bottom'):
                part_hits = [x for x in all_fold if _fold_garment_part(x[2]) == fpart]
                if part_hits:
                    return [part_hits, all_fold]
            if fpart == 'file':
                used_here = used_hashes_by_outfit_role[('', 3)]
                unused = [x for x in all_fold if x[1]['hash'] not in used_here]
                if unused:
                    return [unused, all_fold]
            return [all_fold]
        if outfit:
            # Phase 2 Per-outfit Show (1) & Iron (2): strictly lock to that exact (batch, outfit)!
            # Tier 0: unused source files only (enforce 1-file-per-shot).
            # Tier 1: already-used files only as a last-resort fallback if every distinct file is exhausted.
            okey = slot.get('outfit_key')
            if isinstance(okey, tuple) and len(okey) == 2:
                own = [x for x in pool_options if x[1]['batch'] == okey[0] and x[1]['outfit'] == okey[1] and x[0] == role]
            else:
                own = [x for x in pool_options if x[1]['outfit'] == outfit and x[0] == role]
            used_here = used_hashes_by_outfit_role[(okey or outfit, role)]
            unused = [x for x in own if x[1]['hash'] not in used_here]
            reused = [x for x in own if x[1]['hash'] in used_here]
            out_tiers = []
            if unused:
                out_tiers.append(unused)
            if reused:
                out_tiers.append(reused)
            return out_tiers or [own]
        return [[x for x in pool_options if x[0] == role]]

    for idx, slot in enumerate(slots):
        target_ms = slot['duration_ms']
        prev_clip_id = clips[-1]['id'] if clips else None
        chosen_item = None
        alts = []

        ov = overrides.get(str(idx))
        if ov and ov.get('id') in by_id:
            orow = by_id[ov['id']]
            ostart = round(float(ov.get('start', 0)) * 1000)
            orate = float(ov.get('playback_rate') or 1.0)
            osrc_len = round(target_ms * orate)
            if 0 <= ostart and ostart + osrc_len <= int(orow['media']['duration_ms']):
                fit = dict(source_start_ms=ostart, source_end_ms=ostart + osrc_len, playback_rate=round(osrc_len / target_ms, 4), in_safe_span=True)
                owin = next((w for w in orow.get('moments', []) if abs(w['start'] - ov['start']) < .8), None) or dict(start=ov['start'], end=ov['start'] + target_ms / 1000, tags=orow.get('labels', []), score=1.0)
                _, bsem = score_candidate(slot['role'], orow, owin, slot, fit=fit, prev_clip_id=prev_clip_id)
                chosen_item = (slot['role'], orow, owin, fit, bsem)

        tiers = candidate_tiers(slot)
        scored_pool = []
        seen_keys = set()
        for tier_idx, tier in enumerate(tiers):
            tier_hits = []
            for role, row, w in tier:
                k = (row['id'], round(w['start'], 2))
                if k in seen_keys:
                    continue
                fit = _fit_window(row, w, target_ms, used_spans[row['hash']], role, allow_speedup=False)
                if fit is None:
                    continue
                seen_keys.add(k)
                sc, bsem = score_candidate(role, row, w, slot, fit=fit, prev_clip_id=prev_clip_id)
                sc -= tier_idx * 4.0
                if not fit['in_safe_span']:
                    sc -= .30
                tier_hits.append((sc, role, row, w, fit, bsem))
            if not tier_hits and tier_idx == 0 and ((slot['role'] in (1, 2, 3) and slot.get('outfit')) or slot['role'] == 0):
                # Before falling back to lower tiers, try a gentle ±2.0s expand on Tier 0 candidates.
                for role, row, w in tier:
                    k = (row['id'], round(w['start'], 2))
                    if k in seen_keys:
                        continue
                    w_loose = dict(
                        w,
                        safe_start=max(0.0, float(w.get('safe_start', w['start'])) - 2.0),
                        safe_end=min(float(row['duration']), float(w.get('safe_end', w['end'])) + 2.0),
                    )
                    fit = _fit_window(row, w_loose, target_ms, used_spans[row['hash']], role, allow_speedup=False)
                    if fit is None:
                        continue
                    seen_keys.add(k)
                    sc, bsem = score_candidate(role, row, w, slot, fit=fit, prev_clip_id=prev_clip_id)
                    sc -= 0.45
                    tier_hits.append((sc, role, row, w, fit, bsem))
            tier_hits.sort(key=lambda x: -x[0])
            scored_pool.extend(tier_hits)
            if tier_hits and len(scored_pool) >= 6:
                break

        if chosen_item is None and scored_pool:
            _, role, row, w, fit, bsem = scored_pool[0]
            chosen_item = (role, row, w, fit, bsem)
        elif chosen_item is None:
            # If verified span was slightly shorter than target_ms, try fitting on whole short clip or adjacent core span.
            for tier in tiers:
                for role, row, w in tier:
                    # Never expand a pure folding window into the packing tail of a long stage-3 recording!
                    max_expand_end = row['duration']
                    if role == 3 and not w.get('visual') and row['duration'] >= 30.0:
                        max_expand_end = round(row['duration'] * 0.66, 3)
                    w_loose = dict(
                        w,
                        safe_start=max(0, w.get('safe_start', w['start']) - 2.0),
                        safe_end=min(max_expand_end, w.get('safe_end', w['end']) + 2.0),
                    )
                    fit = _fit_window(row, w_loose, target_ms, used_spans[row['hash']], role, allow_speedup=False)
                    if fit is None:
                        fit = _fit_window(row, w_loose, target_ms, [], role, allow_speedup=False)
                    if fit:
                        sc, bsem = score_candidate(role, row, w, slot, fit=fit, prev_clip_id=prev_clip_id)
                        chosen_item = (role, row, w, fit, bsem)
                        break
                if chosen_item:
                    break

        if chosen_item is None:
            skipped.append(f"{slot['label']} 缺少足够时长的核心素材")
            continue

        role, row, w, fit, bsem = chosen_item
        used_spans[row['hash']].append((fit['source_start_ms'], fit['source_end_ms']))
        last_end_by_hash[row['hash']] = max(last_end_by_hash.get(row['hash'], 0), fit['source_end_ms'])
        if slot['role'] == 0 and role == 0:
            used_broll_hashes.add(row['hash'])
            if row.get('category'):
                used_broll_cats.add(row['category'])
        if slot['role'] in (1, 2) and slot.get('outfit'):
            used_hashes_by_outfit_role[(slot.get('outfit_key') or slot['outfit'], slot['role'])].add(row['hash'])
        elif slot['role'] == 3:
            used_hashes_by_outfit_role[(slot.get('outfit_key') or slot.get('outfit') or '', 3)].add(row['hash'])

        for sc, arole, arow, aw, afit, absem in scored_pool:
            if arow['id'] == row['id'] and abs(afit['source_start_ms'] - fit['source_start_ms']) < 600:
                continue
            alts.append(dict(
                id=arow['id'],
                name=arow['name'],
                stage=arow['stage'],
                role=arole,
                outfit=arow.get('outfit', ''),
                start=round(afit['source_start_ms'] / 1000, 3),
                end=round(afit['source_end_ms'] / 1000, 3),
                playback_rate=afit['playback_rate'],
                tags=aw.get('tags', [])[:4],
                reference=(absem or {}).get('reference', ''),
                score=round(sc, 3),
            ))
            if len(alts) >= 5:
                break

        lbl = slot['label']
        if slot['role'] == 'pay_pack':
            tags = w.get('tags', [])
            if role == 'bag':
                lbl = '打包装袋'
            elif '现金交接' in tags or '顾客付款' in tags:
                lbl = '顾客付款'
            else:
                lbl = '付款核对'
        clips.append(_clip_entry_from_fit(row, w, role, lbl, slot, fit, bsem, alts))

    if not clips:
        raise ValueError('未能生成有效镜头方案，请检查素材时长或目录结构')

    # Chronological forward ordering: within any contiguous run of shots from the exact same
    # (source file, role) — including multi-shot desktop folding or multi-shot bagging from a shared stage-3 file —
    # sort their source intervals forward in time so physical store actions never play backwards!
    i = 0
    while i < len(clips):
        j = i + 1
        while (
            j < len(clips)
            and clips[j]['id'] == clips[i]['id']
            and clips[j]['role'] == clips[i]['role']
            and (clips[i]['role'] in (3, 'bag') or clips[j]['outfit'] == clips[i]['outfit'])
            and str(i) not in overrides
            and str(j) not in overrides
        ):
            j += 1
        if j - i > 1:
            run_slices = sorted(
                [(c['source_start_ms'], c['source_end_ms'], c['playback_rate'], c['tags'], c['match']) for c in clips[i:j]],
                key=lambda x: x[0],
            )
            for k_idx, (ss, se, pr, tgs, mt) in enumerate(run_slices):
                c = clips[i + k_idx]
                d_ms = int(c['duration_ms'])
                file_dur = int(by_id[c['id']]['media']['duration_ms'])
                pr_clamped = max(1.0, min(2.0, float(pr or 1.0)))
                want_len = max(d_ms, round(d_ms * pr_clamped))
                if ss + want_len > file_dur:
                    ss = max(0, file_dur - want_len)
                new_se = ss + want_len
                exact_pr = 1.0 if new_se - ss == d_ms else (new_se - ss) / d_ms
                c.update(
                    source_start_ms=ss,
                    source_end_ms=new_se,
                    start=round(ss / 1000, 3),
                    end=round(new_se / 1000, 3),
                    playback_rate=exact_pr,
                    tags=tgs,
                    match=mt,
                )
        i = j

    # If any slot had to be skipped, reconcile remaining clip timeline positions and total duration cleanly.
    if len(clips) < len(slots) and total_ms > 0:
        cur_sum = sum(c['duration_ms'] for c in clips)
        if cur_sum != total_ms and clips:
            cursor_fix = 0
            for ci, c in enumerate(clips):
                c['timeline_start_ms'] = cursor_fix
                c['timeline_end_ms'] = cursor_fix + c['duration_ms']
                cursor_fix = c['timeline_end_ms']

    if not fold_entries and bag_entries:
        skipped.append('当前批次无纯叠衣片段，衣服打包阶段已用装袋片段兜底')
    elif not fold_entries and not bag_entries:
        skipped.append('当前批次缺少03_衣服打包素材')
    if not pay_entries:
        skipped.append('当前批次无04_顾客付款素材，已跳过付款镜头')
    if not has_leave:
        skipped.append('当前批次无05_顾客离店素材，已跳过离店镜头')
    for okey in outfits:
        if 2 not in avail_roles_by_outfit.get(okey, set()):
            skipped.append(outfit_labels[okey] + ' 衣服熨烫')

    actual_total_s = round(sum(c['duration_ms'] for c in clips) / 1000, 2)
    est_speech_s = round(total_ms / 1000, 2) if parts else actual_total_s
    return dict(
        store=chosen[0]['store'],
        career=chosen[0]['career'],
        style=chosen[0]['style'],
        batch=chosen_batches[0] if len(chosen_batches) == 1 else ' / '.join(chosen_batches),
        outfits=[outfit_labels[k] for k in outfits],
        available_outfit_count=len(all_valid_outfits),
        clips=clips,
        skipped=list(dict.fromkeys(skipped)),
        learning=trace,
        speech_rate=effective_rate,
        effective_speech_rate=effective_rate,
        duration_source=duration_source,
        segment_durations=seg_durs,
        aspect_ratio=aspect_ratio,
        benchmark_account=benchmark_account,
        estimated_speech_s=est_speech_s,
        total_duration_s=actual_total_s,
    )


def proxy(row):
    source = ORIGINALS / row['relative']
    if source.suffix.lower() == '.mp4' and row['media']['codec'] == 'h264':
        return source
    target = CACHE / (row['hash'] + '.mp4')
    with media_lock:
        if not target.exists():
            tmp = target.with_suffix('.partial.mp4')
            media.preview(source, tmp)
            tmp.replace(target)
    return target


def register(store, row):
    digest = row['hash']
    with media_lock:
        with store.store.connect() as db:
            existing = db.execute('SELECT id,metadata FROM video_assets WHERE fingerprint=?', (digest,)).fetchone()
            if existing and store._asset(db, existing[0])['status'] == 'ready':
                meta = json.loads(existing[1] or '{}')
                if not meta.get('perspective'):
                    meta['perspective'] = 'first_person' if '第一视角' in row.get('relative', '') else 'third_person'
                    meta['creative_library'] = {k: row.get(k, '') for k in ('store', 'career', 'style', 'batch', 'outfit', 'stage')}
                    with store.store.connect(True) as wdb:
                        wdb.execute('UPDATE video_assets SET metadata=? WHERE id=?', (dumps(meta), existing[0]))
                return existing[0]
            if existing:
                raise ValueError('相同原片已登记但文件缺失，请先重新关联')
        source = ORIGINALS / row['relative']
        if media.fingerprint(source) != digest:
            raise ValueError('素材已变化，请重新扫描')
        dest = store.asset_root / 'assets' / 'creative-library'
        dest.mkdir(parents=True, exist_ok=True)
        original = dest / (digest + source.suffix.lower())
        preview = proxy(row)
        playback = original if preview == source else dest / (digest + '-preview.mp4')
        cover = dest / (digest + '.jpg')
        for src, target in [(source, original), (preview, playback), (CACHE / (row['id'] + '.jpg'), cover)]:
            if not target.exists():
                os.link(src, target)
        relative = lambda p: p.relative_to(store.asset_root).as_posix()
        meta = dict(
            row['media'],
            preview=relative(playback),
            cover=relative(cover),
            store_id=directory_store(source),
            source_directory=str(source.parent),
            perspective='first_person' if '第一视角' in row.get('relative', '') else 'third_person',
            creative_library={k: row.get(k, '') for k in ('store', 'career', 'style', 'batch', 'outfit', 'stage')},
        )
        tags = [row[k] for k in ('store', 'career', 'style', 'batch', 'outfit') if row[k]] + [STAGES[row['stage']], *row['labels']]
        with store.store.connect(True) as db:
            db.execute(
                'INSERT OR IGNORE INTO video_assets(id,fingerprint,name,path,metadata,category,tags,created_at) VALUES(?,?,?,?,?,?,?,?)',
                (uid(), digest, source.name, relative(original), dumps(meta), '生产素材库2', dumps(tags), now()),
            )
            return db.execute('SELECT id FROM video_assets WHERE fingerprint=?', (digest,)).fetchone()[0]


def _build_replacement_catalog(store, rows_for_context, p):
    """Build video_editor_recommendations context so /video-projects supports 1-click shot replacement."""
    catalog_clips = []
    for r in rows_for_context:
        if not r.get('ready'):
            continue
        try:
            aid = register(store, r)
        except Exception:
            continue
        dur_ms = int(r['media']['duration_ms'])
        run_id = (r.get('learning') or {}).get('run_id') or ('creative:' + r['hash'])
        windows = r.get('moments') or [dict(start=0, end=dur_ms / 1000, safe_start=0, safe_end=dur_ms / 1000, tags=r.get('labels', []))]
        for wi, w in enumerate(windows):
            s_ms = max(0, round(float(w.get('safe_start', w['start'])) * 1000))
            e_ms = min(dur_ms, round(float(w.get('safe_end', w['end'])) * 1000))
            if e_ms - s_ms < 500:
                s_ms, e_ms = 0, dur_ms
            cid = f"creative:{r['id']}:{wi}"
            tags = w.get('tags') or r.get('labels') or []
            desc = (w.get('visual') or '').strip() or ' · '.join(tags) or STAGES[r['stage']]
            classified_roles = _window_roles(r['stage'], w, duration_s=float(r.get('duration') or 0.0))
            role = classified_roles[0][0] if classified_roles else r['stage']
            catalog_clips.append(dict(
                clip_id=cid,
                analysis_id='creative:' + r['hash'],
                asset_id=aid,
                asset_name=r['name'],
                fingerprint=r['hash'],
                start_ms=s_ms,
                end_ms=e_ms,
                source_start_ms=max(s_ms, round(float(w['start']) * 1000)),
                source_end_ms=min(e_ms, round(float(w['end']) * 1000)),
                source_duration_ms=dur_ms,
                visual_content=desc,
                reason=f"{r.get('outfit') or '店内'} · {STAGES[r['stage']]} · {'/'.join(tags[:4])}",
                stage=r['stage'],
                outfit=r.get('outfit', ''),
                role=str(role),
                batch=r.get('batch', ''),
                tags=tags,
                visual_key=f"creative:{r['hash']}:{wi}",
                visual_group_id='',
                visual_conflicts=[],
                suitable_contents=[dict(use_id='u0', content=desc, action_ranges=[dict(start_ms=s_ms, end_ms=e_ms)])],
                matched_uses=[],
                matched_queries=[],
                garment={},
                analysis_run_id=run_id,
            ))
    return catalog_clips


def _preserve_locked_shots(old_shots, new_shots, total_ms, store, rows_by_id):
    locked = sorted([copy.deepcopy(s) for s in old_shots if s.get('locked')], key=lambda s: s['start_ms'])
    if not locked:
        return new_shots
    gaps = []
    cur = 0
    for ls in locked:
        if ls['start_ms'] > cur:
            gaps.append((cur, ls['start_ms']))
        cur = max(cur, ls['end_ms'])
    if cur < total_ms:
        gaps.append((cur, total_ms))

    filled = list(locked)
    for g_start, g_end in gaps:
        g_cur = g_start
        overlapping = [s for s in new_shots if s['end_ms'] > g_start and s['start_ms'] < g_end]
        if not overlapping:
            overlapping = [new_shots[0]]
        for idx, ns in enumerate(overlapping):
            if g_cur >= g_end:
                break
            piece_end = g_end if idx == len(overlapping) - 1 else min(g_end, ns['end_ms'])
            piece_dur = piece_end - g_cur
            if piece_dur <= 0:
                continue
            sel = copy.deepcopy(ns['selection'])
            speed = max(1.0, min(2.0, float(sel.get('playback_rate') or 1.0)))
            src_dur = int(ns.get('source_duration_ms') or sel['source_end_ms'])
            src_len = max(piece_dur, round(piece_dur * speed))
            if src_len > src_dur:
                src_len = piece_dur
            if sel['source_start_ms'] + src_len > src_dur:
                sel['source_start_ms'] = max(0, src_dur - src_len)
            sel['source_end_ms'] = sel['source_start_ms'] + src_len
            sel['playback_rate'] = 1.0 if src_len == piece_dur else src_len / piece_dur
            shot_copy = copy.deepcopy(ns)
            shot_copy.update(id=uid(), start_ms=g_cur, end_ms=piece_end, locked=False, selection=sel)
            filled.append(shot_copy)
            g_cur = piece_end
    filled.sort(key=lambda s: s['start_ms'])
    return filled


def apply_project(store, opts):
    source_pid = opts.get('project_id')
    old = store.get(source_pid) if source_pid else None
    if old:
        opts = dict(
            opts,
            copy=old['script'],
            project_name=opts.get('project_name') or old.get('name') or '',
            aspect_ratio=opts.get('aspect_ratio') or old.get('aspect_ratio') or '9:16',
            speech_rate=opts.get('speech_rate') or (old.get('speech_rate') if (old.get('speech_rate') and 3.5 <= float(old.get('speech_rate')) <= 5.0) else 4.5),
        )
    p = plan(opts)
    clips = p['clips']
    if opts.get('preview') and opts['preview'] != [[c['id'], c['start'], c['length']] for c in clips]:
        raise ProjectConflict('分析结果已更新，请重新生成选片方案后采用')

    cat = catalog()
    rows = {r['id']: r for r in cat['items']}
    store_id = directory_store(p['store'])
    if not store_id:
        raise ValueError('请选择已登记的店铺')
    if old and old['store_id'] and old['store_id'] != store_id:
        raise ValueError('请选择当前项目的店铺')

    script = text_input(old['script'] if old else opts.get('copy', ''), '口播文案', MAX_TEXT)
    if old and old['revision'] != opts.get('revision'):
        raise ProjectConflict('项目版本已变化，请重新打开')

    has_locked = bool(old and any(s.get('locked') for s in old['shots']))
    speech_rate = float(p.get('speech_rate') or 4.5)
    aspect_ratio = p.get('aspect_ratio') or '9:16'
    parts = split_text(script)

    context_rows = [
        r for r in cat['items']
        if r['ready'] and r['store'] == p['store']
        and (r['stage'] == 0 or (r['career'] == p['career'] and r['style'] == p['style']))
    ]
    # Also include any cross-batch supplemented clips used in p['clips'].
    seen_ctx = {r['id'] for r in context_rows}
    for c in clips:
        if c['id'] not in seen_ctx and c['id'] in rows:
            context_rows.append(rows[c['id']])
            seen_ctx.add(c['id'])

    rec_catalog = _build_replacement_catalog(store, context_rows, p)
    rec_by_asset_start = {}
    for rc in rec_catalog:
        rec_by_asset_start.setdefault(rc['asset_id'], []).append(rc)

    shots = []
    total = 0
    for clip in clips:
        r = rows[clip['id']]
        aid = register(store, r)
        duration = int(clip.get('duration_ms') or round(clip['length'] * 1000))
        file_dur = int(r['media']['duration_ms'])
        speed = max(1.0, min(2.0, float(clip.get('playback_rate') or 1.0)))
        want_len = max(duration, round(duration * speed))
        if want_len > file_dur:
            want_len = duration
        src_start = int(clip.get('source_start_ms') if clip.get('source_start_ms') is not None else round(clip['start'] * 1000))
        src_start = max(0, min(src_start, max(0, file_dur - want_len)))
        src_end = src_start + want_len
        speed = 1.0 if want_len == duration else want_len / duration
        matched_rc = min(
            rec_by_asset_start.get(aid, []),
            key=lambda rc: abs(rc['source_start_ms'] - src_start),
            default=None,
        )
        phase_map = {0: 'opening', 1: 'display', 2: 'ironing', 3: 'folding', 'bag': 'packing', 4: 'payment', 5: 'closing'}
        shots.append(dict(
            id=uid(),
            start_ms=total,
            end_ms=total + duration,
            locked=False,
            phase=phase_map.get(clip.get('role'), 'display'),
            stage=clip['stage'],
            outfit=clip.get('outfit', ''),
            role=str(clip.get('role', clip['stage'])),
            label=clip.get('label', ''),
            clip_id=matched_rc['clip_id'] if matched_rc else f"creative:{r['id']}:0",
            source_duration_ms=int(r['media']['duration_ms']),
            fingerprint=r['hash'],
            selection=dict(
                asset_id=aid,
                source_start_ms=src_start,
                source_end_ms=src_end,
                playback_rate=speed,
            ),
        ))
        total += duration

    if has_locked:
        old_total = old['duration_ms']
        shots = _preserve_locked_shots(old['shots'], shots, old_total, store, rows)
        total = old_total

    pid = source_pid or uid()
    with store.store.connect(True) as db:
        ts = now()
        time_basis = 'specified_duration' if has_locked else (p.get('duration_source') or 'speech_rate')
        if old:
            if store._project(db, pid)['revision'] != old['revision']:
                raise ProjectConflict('项目版本已变化，请重新打开')
            db.execute('UPDATE video_projects SET revision=revision+1,updated_at=? WHERE id=?', (ts, pid))
            if not has_locked:
                db.execute('DELETE FROM video_script_segments WHERE project_id=?', (pid,))
            db.execute(
                """UPDATE video_project_v2_settings
                   SET aspect_ratio=?,speech_rate=?,store_id=?,template_id='career_outfits',time_basis=?,unresolved_json='[]'
                   WHERE project_id=?""",
                (aspect_ratio, speech_rate, store_id, time_basis, pid),
            )
        else:
            title = f"{p['store']} · {p['career']} · {p['batch']}"
            db.execute('INSERT INTO video_projects(id,name,script,created_at,updated_at) VALUES(?,?,?,?,?)', (pid, title, script, ts, ts))
            db.execute(
                """INSERT INTO video_project_v2_settings(project_id,aspect_ratio,speech_rate,time_basis,store_id,template_id)
                   VALUES(?,?,?,?,?,'career_outfits')""",
                (pid, aspect_ratio, speech_rate, time_basis, store_id),
            )

        if has_locked:
            segments = [dict(id=s['id'], start_ms=s['start_ms'], end_ms=s['end_ms'], slots=[]) for s in old['segments']]
        else:
            p_durs = p.get('segment_durations')
            if isinstance(p_durs, list) and len(p_durs) == len(parts) and all(int(d) > 0 for d in p_durs):
                seg_durs = [int(d) for d in p_durs]
            else:
                seg_durs, _ = _segment_durations(parts, speech_rate)
            if sum(seg_durs) != total and seg_durs:
                scale = total / sum(seg_durs)
                scaled = [max(300, round(d * scale)) for d in seg_durs]
                scaled[-1] = max(300, total - sum(scaled[:-1]))
                seg_durs = scaled
            cursor = 0
            segments = []
            for i, (part, dur_ms) in enumerate(zip(parts, seg_durs)):
                end = total if i == len(parts) - 1 else cursor + dur_ms
                if end <= cursor:
                    raise ValueError('文案过长，素材时长不足')
                sid = uid()
                db.execute('INSERT INTO video_script_segments VALUES(?,?,?,?,?)', (sid, pid, i, part, end - cursor))
                segments.append(dict(id=sid, start_ms=cursor, end_ms=end, slots=[]))
                cursor = end

        project = dict(id=pid, revision=store._project(db, pid)['revision'], segments=segments, duration_ms=total)
        editor.project_slots(db, project, shots)
        editor.save(db, project, shots)

        rec_body = dict(
            sequence_rule='career_outfits',
            script=script,
            duration_ms=total,
            store_id=store_id,
            template_id='career_outfits',
            batch=p['batch'],
            career=p['career'],
            style=p['style'],
            outfits=p['outfits'],
            units=[],
            pools={},
            catalog=rec_catalog,
        )
        db.execute(
            'INSERT INTO video_editor_recommendations(project_id,body) VALUES(?,?) ON CONFLICT(project_id) DO UPDATE SET body=excluded.body',
            (pid, dumps(rec_body)),
        )

        db.execute(
            """CREATE TABLE IF NOT EXISTS creative_project_matches(
                 project_id TEXT NOT NULL REFERENCES video_projects(id) ON DELETE CASCADE,
                 revision INTEGER NOT NULL,options TEXT NOT NULL,plan TEXT NOT NULL,
                 PRIMARY KEY(project_id,revision))"""
        )
        filters = {k: opts.get(k, '') for k in ('store', 'career', 'style', 'batch', 'outfit', 'benchmark_account', 'aspect_ratio')}
        filters['speech_rate'] = speech_rate
        db.execute('INSERT OR REPLACE INTO creative_project_matches VALUES(?,?,?,?)', (pid, project['revision'], dumps(filters), dumps(p)))
        store._view(db, pid)
    return dict(id=pid, skipped=p['skipped'])


def delete_entries(ids):
    """Delete one or more creative_library entries, original files, and local covers.

    Hard-linked copies already registered under data/production/assets/creative-library/
    are intentionally preserved so existing video projects remain playable.
    """
    if isinstance(ids, str):
        ids = [ids]
    if not isinstance(ids, list) or not 1 <= len(ids) <= 200:
        raise ValueError('请选择 1～200 条素材片段进行删除')
    clean_ids = []
    seen = set()
    for raw_id in ids:
        if not isinstance(raw_id, str) or not re.fullmatch(r'[0-9a-f]{32}', raw_id):
            raise ValueError('素材 ID 无效')
        if raw_id not in seen:
            seen.add(raw_id)
            clean_ids.append(raw_id)
    deleted = []
    with scan_lock, media_lock:
        originals_root = ORIGINALS.resolve()
        with closing(connect()) as db:
            placeholders = ','.join('?' * len(clean_ids))
            rows = db.execute(
                f'SELECT id, rel, info FROM entries WHERE id IN ({placeholders})',
                clean_ids,
            ).fetchall()
            if not rows:
                raise LookupError('素材不存在或已删除')
            removed_hashes = set()
            for entry_id, rel, info_raw in rows:
                info = json.loads(info_raw or '{}')
                if info.get('hash'):
                    removed_hashes.add(info['hash'])
                target = ORIGINALS.joinpath(*rel.split('/'))
                if target.resolve().is_relative_to(originals_root):
                    try:
                        target.unlink(missing_ok=True)
                    except OSError:
                        pass
                try:
                    (CACHE / (entry_id + '.jpg')).unlink(missing_ok=True)
                except OSError:
                    pass
                db.execute('DELETE FROM entries WHERE id=?', (entry_id,))
                deleted.append(dict(id=entry_id, relative=rel, name=info.get('name') or Path(rel).name))
            db.commit()
            if removed_hashes:
                still_used = set()
                for (info_raw,) in db.execute('SELECT info FROM entries'):
                    h = json.loads(info_raw or '{}').get('hash')
                    if h:
                        still_used.add(h)
                for h in removed_hashes - still_used:
                    try:
                        (CACHE / (h + '.mp4')).unlink(missing_ok=True)
                    except OSError:
                        pass
    return dict(ok=True, deleted=len(deleted), ids=[d['id'] for d in deleted], items=deleted)


def move_entry(body):
    """Move an existing creative_library clip to a new canonical classification directory without re-uploading."""
    if not isinstance(body, dict):
        raise ValueError('请求参数格式无效')
    entry_id = str(body.get('id') or '').strip()
    if not re.fullmatch(r'[0-9a-f]{32}', entry_id):
        raise ValueError('素材 ID 无效')
    target_dir_parts = _canonical_target_parts(body)
    ensure_store(target_dir_parts[0])
    meta = fields(target_dir_parts)
    with scan_lock, media_lock:
        originals_root = ORIGINALS.resolve()
        with closing(connect()) as db:
            row = db.execute('SELECT rel, stamp, info, edit FROM entries WHERE id=?', (entry_id,)).fetchone()
            if not row:
                raise LookupError('素材不存在或已删除')
            old_rel, _, old_info_raw, old_edit_raw = row
            old_info = json.loads(old_info_raw or '{}')
            old_edit = json.loads(old_edit_raw or '{}')
            fname = Path(old_rel).name
            new_rel = '/'.join([*target_dir_parts, fname])
            if new_rel == old_rel:
                return dict(ok=True, old_id=entry_id, id=entry_id, relative=old_rel, unchanged=True, **meta, stage_label=STAGES[meta['stage']])
            src_file = ORIGINALS.joinpath(*old_rel.split('/'))
            dst_file = ORIGINALS.joinpath(*new_rel.split('/'))
            if not src_file.resolve().is_relative_to(originals_root) or not dst_file.resolve().is_relative_to(originals_root):
                raise ValueError('目录无效')
            if not src_file.exists():
                raise LookupError('原片文件不存在，请先重新解析')
            if dst_file.exists():
                raise ValueError(f'目标归属目录下已存在同名视频：{fname}')
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src_file), str(dst_file))
            cur_parent = src_file.parent
            while cur_parent != ORIGINALS and cur_parent.resolve().is_relative_to(originals_root):
                if cur_parent.name in ('01_泛素材', '02_顾客素材') or cur_parent.parent == ORIGINALS:
                    break
                try:
                    if not any(cur_parent.iterdir()):
                        cur_parent.rmdir()
                        cur_parent = cur_parent.parent
                    else:
                        break
                except OSError:
                    break
            new_id = hashlib.sha256(new_rel.encode()).hexdigest()[:32]
            old_cover = CACHE / f'{entry_id}.jpg'
            new_cover = CACHE / f'{new_id}.jpg'
            if old_cover.exists():
                try:
                    shutil.move(str(old_cover), str(new_cover))
                except OSError:
                    pass
            stamp = f'{dst_file.stat().st_size}:{dst_file.stat().st_mtime_ns}'
            new_info = dict(old_info, **meta, id=new_id, name=fname, relative=new_rel)
            old_stage = old_info.get('stage')
            new_stage = meta['stage']
            digest = new_info.get('hash')
            if old_stage != new_stage and digest:
                try:
                    reviewed_path = Path(__file__).with_name('creative_moment_reviews.json')
                    reviewed = json.loads(reviewed_path.read_text(encoding='utf-8')) if reviewed_path.exists() else {}
                    evidence = moments.analyze(dst_file, CACHE, digest)
                    segments = reviewed.get(digest) or moments.source_segments(ROOT.parent / 'production/production.db', digest, new_stage)
                    windows = moments.select_windows(evidence, float(new_info.get('duration') or 0), new_stage, segments)
                    new_info['moments'] = windows
                    if windows:
                        new_info.pop('warning', None)
                    else:
                        new_info['warning'] = '未发现连续有效画面，可手动指定入点或区间'
                except Exception:
                    pass
            if old_stage != new_stage and isinstance(old_edit.get('labels'), list):
                stale_label = STAGES[old_stage] if isinstance(old_stage, int) and 0 <= old_stage < len(STAGES) else ''
                if stale_label:
                    old_edit['labels'] = [x for x in old_edit['labels'] if x != stale_label]
            db.execute('DELETE FROM entries WHERE id=?', (entry_id,))
            db.execute(
                'INSERT OR REPLACE INTO entries VALUES(?,?,?,?,?)',
                (new_id, new_rel, stamp, dumps(new_info), dumps(old_edit)),
            )
            db.commit()
    return dict(ok=True, old_id=entry_id, id=new_id, relative=new_rel, **meta, stage_label=STAGES[meta['stage']])


def handle(handler, method, store):
    url = urlsplit(handler.path)
    if url.path == '/creative-library' and method == 'GET':
        handler.send_data(frontend_file('creative_library.html').read_bytes(), mime='text/html; charset=utf-8')
        return True
    if not url.path.startswith(PREFIX):
        return False
    action = url.path[len(PREFIX):]
    try:
        if method == 'POST' and not same_origin_request(handler):
            handler.send_data({'error': '请从当前工作台提交'}, 403)
            return True
        if method == 'POST' and action == 'upload':
            q = parse_qs(url.query)
            rel = q.get('path', [''])[0]
            strict = q.get('strict', [''])[0] == '1'
            auto_shared = q.get('auto_shared', [''])[0] == '1'
            parts = rel.split('/')
            if any(not s.strip() or s in ('.', '..') or '\\' in s or len(s) > 220 for s in parts):
                raise ValueError('目录无效')
            parts = [s.strip() for s in parts]
            # Auto-lift 04_顾客付款 / 05_顾客离店 from per-outfit subfolder to batch-shared level during folder imports.
            if auto_shared and len(parts) == 8 and parts[1] == '02_顾客素材' and parts[6] in BATCH_SHARED_FOLDER_SET:
                parts = parts[:5] + parts[6:]
            if strict:
                _validate_strict_dir_parts(parts[:-1])
            fields(parts[:-1])
            if Path(parts[-1]).suffix.lower() not in EXT:
                raise ValueError('不支持此店铺或文件类型')
            ensure_store(parts[0])
            target = ORIGINALS.joinpath(*parts)
            if not target.resolve().is_relative_to(ORIGINALS.resolve()):
                raise ValueError('目录无效')
            length = int(handler.headers.get('Content-Length', 0))
            if not 0 < length <= 8 * 1024 ** 3:
                raise ValueError('文件大小无效')
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=target.parent) as tmp:
                while length:
                    block = handler.rfile.read(min(length, 1024 ** 2))
                    if not block:
                        raise ValueError('上传中断')
                    tmp.write(block)
                    length -= len(block)
                tmp.flush()
                try:
                    os.link(tmp.name, target)
                except FileExistsError:
                    if auto_shared and parts[-2] in BATCH_SHARED_FOLDER_SET:
                        result = {'ok': True, 'duplicate': True, 'path': '/'.join(parts)}
                        handler.send_data(result)
                        return True
                    raise ValueError('目标目录已存在同名文件')
            enqueue_scan()
            result = {'ok': True, 'path': '/'.join(parts)}
        elif method == 'POST':
            length = int(handler.headers.get('Content-Length', 0))
            if not 0 < length <= 262144:
                raise ValueError('请求大小无效')
            body = json.loads(handler.rfile.read(length))
            if action == 'plan':
                result = plan(body)
            elif action == 'project':
                result = apply_project(store, body)
            elif action == 'retry-learning':
                learning.schedule(store, catalog()['items'], register, retry=True)
                result = {'ok': True}
            elif action == 'scan':
                enqueue_scan()
                result = {'ok': True}
            elif action == 'delete':
                target_ids = body.get('ids') if 'ids' in body else body.get('id')
                result = delete_entries(target_ids)
            elif action == 'move':
                result = move_entry(body)
            elif action == 'edit':
                labels = body.get('labels', [])
                if not isinstance(labels, list) or any(not isinstance(v, str) for v in labels):
                    raise ValueError('标签无效')
                start = body.get('start')
                if start is not None and (type(start) not in (int, float) or not 0 <= start < 36000):
                    raise ValueError('入点无效')
                has_moments_key = 'moments' in body and body.get('moments') is not None
                custom_moments = body.get('moments')
                clean_moments = []
                with closing(connect()) as db:
                    saved = db.execute('SELECT info FROM entries WHERE id=?', (body['id'],)).fetchone()
                    if not saved:
                        raise LookupError('素材不存在')
                    dur = float(json.loads(saved[0]).get('duration', 0))
                    if start is not None and start >= dur:
                        raise ValueError('入点超出原片时长')
                    if has_moments_key:
                        if not isinstance(custom_moments, list) or len(custom_moments) > 20:
                            raise ValueError('精选区间最多 20 段')
                        for cm in custom_moments:
                            ms = float(cm.get('start', 0))
                            me = float(cm.get('end', 0))
                            if not (0 <= ms < me <= dur + 0.1):
                                raise ValueError('精选区间起止时间无效或超出原片时长')
                            mtags = [str(t).strip()[:60] for t in (cm.get('tags') or []) if str(t).strip()][:20]
                            clean_moments.append(dict(start=round(ms, 3), end=round(min(me, dur), 3), tags=mtags))
                    edit = dict(
                        manual=bool(body.get('manual', True)),
                        labels=[s.strip()[:100] for s in labels if s.strip()][:60],
                        start=start,
                        disabled=bool(body.get('disabled')),
                    )
                    if has_moments_key:
                        edit['moments'] = clean_moments
                    if 'highlight_confirmed' in body:
                        edit['highlight_confirmed'] = bool(body.get('highlight_confirmed'))
                    elif has_moments_key:
                        edit['highlight_confirmed'] = bool(clean_moments)
                    if not db.execute('UPDATE entries SET edit=? WHERE id=?', (dumps(edit), body['id'])).rowcount:
                        raise LookupError('素材不存在')
                    db.commit()
                result = {'ok': True}
            else:
                raise LookupError('接口不存在')
        elif method == 'GET' and re.fullmatch(r'match/[0-9a-f]{32}', action):
            with store.store.connect() as db:
                exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='creative_project_matches'").fetchone()
                row = db.execute(
                    'SELECT options FROM creative_project_matches WHERE project_id=? ORDER BY revision DESC LIMIT 1',
                    (action.split('/')[1],),
                ).fetchone() if exists else None
                result = json.loads(row[0]) if row else {}
        elif method == 'GET' and action == 'catalog':
            result = catalog()
        elif method == 'GET' and re.fullmatch(r'(cover|source)/[0-9a-f]{32}', action):
            kind, aid = action.split('/')
            row = next((r for r in catalog(details=False)['items'] if r['id'] == aid), None)
            if not row or not row.get('hash'):
                raise LookupError('素材尚未解析')
            serve_file(handler, CACHE / (aid + '.jpg') if kind == 'cover' else proxy(row))
            return True
        else:
            raise LookupError('接口不存在')
        handler.send_data(result)
    except Exception as exc:
        handler.send_data(
            {'error': str(exc)[-500:]},
            409 if isinstance(exc, ProjectConflict) else 404 if isinstance(exc, LookupError) else 400,
        )
    return True
