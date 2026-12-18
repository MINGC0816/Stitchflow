"""素材整合：第一视角素材按「配货 → 整理叠衣 → 打包」重排成原声成片。

The source footage keeps its own audio, with subtitles from its transcript. Pipeline:

  1. read the analysed clips of one store (production_visual_clips)
  2. classify every clip into a production stage from the real actions
  3. build an outfit identity per picked clip (colour + garment kind + details)
  4. pair the table-folding clips with those same outfits
  5. fill each stage until the requested duration, then render one MP4

Preview is one pre-rendered low-bitrate cut of the whole plan, so the browser
plays a single source instead of swapping sources per shot.
"""
import json
import math
import re
import threading
from datetime import date

from app.paths import PROJECT_ROOT

from app.production.production_store import uid, now, dumps
from app.production.production_media import binary, run, probe
from app.production.production_stores import STORES, store_id as validate_store
from app.video import video_export as encoding
from app.video.video_material_pairing import MIN_SCORE

VERSION = 'material.integration.2'
POV_CATEGORY = '第一视角'
POV_EDIT_ERROR = '此方案尚未通过第一视角、同批次同款及三个阶段核验，仅可查看历史记录。'

LAISEN_STYLE = {
    'id': 'laisen-store-edit-v1',
    'name': 'Laisen韩国女装',
    'platform': '小红书',
    'reference_video_id': 'xhs-6b16c0d90000000025038bc8',
    'learning_id': '793b98b36af84a77be4cfd7d8a23fb7d',
    'reference_shot_count': 22,
    'reference_median_ms': 2384,
    'pick_target_ms': 2400,
    'pick_min_ms': 2000,
    'pick_preferred_max_ms': 5000,
}

STAGES = (
    dict(key='pick', name='挑衣服（配货）', short='配货', hint='衣架前逐件拿起、翻看、比对这套衣服'),
    dict(key='fold', name='桌面整理叠衣', short='整理', hint='桌面上铺平、抚平、对折、叠放'),
    dict(key='pack', name='打包发货', short='打包', hint='装袋、封口、贴标、扫码、装箱'),
)
# 熨烫不是必选段：门店有时会插在配货之后，默认关闭。
OPTIONAL = dict(key='iron', name='熨烫整理', short='熨烫', hint='挂烫机蒸汽熨平衣身')

STAGE_KEYS = tuple(s['key'] for s in STAGES) + (OPTIONAL['key'],)
# 成片顺序：配货 → （可选）熨烫 → 整理叠衣 → 打包发货
ORDER = ('pick', 'iron', 'fold', 'pack')
STAGE_NAME = {s['key']: s['name'] for s in STAGES + (OPTIONAL,)}
SUBTYPE_NAME = {'rack': '从衣架挑取', 'compare': '并排比对', 'carry': '携衣移动',
                'flatten': '铺平抚平', 'pile': '折叠叠放',
                'seal': '胶带封口', 'bag': '装袋装箱', 'label': '贴单扫码', 'write': '书写标记',
                'steam': '蒸汽熨烫', 'ship': '发货送出', 'other': ''}

# 只按「动作」判定，不按衣物名词：整理阶段同样在摆弄衣服，
# 若用「外套/毛衣」加分，铺平抚平也会被判成配货。
RULES = (
    ('pack', 3, ('包裹', '快递', '装袋', '封口', '胶带', '气泡膜', '扫码', '条码', '贴单',
                 '打包', '装箱', '纸箱', '快递袋', '打包袋', '收纳袋', '手提袋', '记号笔',
                 '手写字迹', '书写', '写标记', '笔帽', '剪刀')),
    ('iron', 3, ('熨斗', '挂烫', '蒸汽', '喷气', '熨平', '熨烫')),
    ('fold', 2, ('折叠', '对折', '翻折', '折齐', '折好', '折起', '折成', '折放', '叠放', '叠好',
                 '叠齐', '铺平', '铺展', '铺直', '平铺', '摊平', '摊开', '抚平', '理顺', '按压',
                 '归拢', '收袖', '整理前片', '整理衣', '沿门襟', '捏住领尖', '向两侧整理')),
    ('pick', 1, ('挑选', '挑衣', '选衣', '翻找', '找出', '取下', '从架上', '衣架前', '货架前',
                 '挑出', '比对', '试穿', '走向', '走动', '转身', '拿起衣', '提起衣', '拎起衣',
                 '挂回', '逐件', '比划', '对着镜子')),
)

# 子动作：同一阶段内不要三段都在「写记号笔」这类重复画面。
SUBTYPES = {
    'pack': (('seal', ('胶带', '封口', '气泡膜', '缠绕', '绕圈', '剪断')),
             ('bag', ('装袋', '打包袋', '收纳袋', '快递袋', '装箱', '纸箱', '放入袋')),
             ('label', ('扫码', '条码', '贴单', '二维码', '标签', '单号')),
             ('write', ('记号笔', '书写', '手写字迹', '写标记', '笔帽'))),
    'fold': (('flatten', ('铺平', '铺展', '铺直', '平铺', '摊平', '摊开', '抚平', '理顺', '拉展')),
             ('pile', ('对折', '翻折', '折齐', '折好', '折起', '折成', '折放', '叠放', '叠好', '叠齐', '收袖'))),
    'pick': (('rack', ('取下', '取出', '从架', '衣架前', '货架前', '挑出', '翻找', '找出', '挂回')),
             ('compare', ('比对', '逐件', '比划', '对着镜子', '试穿', '并拢')),
             ('carry', ('走向', '走动', '转身', '携带', '提着', '提起', '拎起', '移到'))),
    'iron': (('steam', ('蒸汽', '喷气', '挂烫')),),
}

COLORS = ('黑', '白', '灰', '棕', '褐', '米', '蓝', '绿', '红', '粉', '紫', '黄', '驼', '咖', '橙', '杏')
KINDS = ('外套', '上衣', '裤子', '长裤', '短裤', '牛仔裤', '半裙', '裙', '衬衫', '毛衣', '针织衫',
         '针织', '马甲', '开衫', '背心', '卫衣', '风衣', '大衣', '羽绒服', '套装', '内搭')
DETAILS = ('绞花', '人字纹', '条纹', '格纹', '卷曲纹', '罗纹', '翻领', '圆领', '毛领', '拉链',
           '纽扣', '绒毛', '拼接', '破洞', '腰带', '抽绳', '牛仔', '无袖', '绗缝', '毛绒', '立领')
CLAUSE = re.compile(r'[^，。；、,;.!?！？]+')

MIN_SHOT_MS = 800
MIN_CLIP_MS = 700


def _text(clip):
    parts = [clip.get('visual_content') or '']
    for use in clip.get('suitable_contents') or ():
        if isinstance(use, dict):
            parts.append(use.get('content') or '')
    return ' '.join(parts)


def garment_items(text):
    """(colour, kind) pairs of every garment phrase — the outfit identity.

    A kind is taken once per clause, longest name first, so 牛仔裤 does not also
    yield 裤. The colour is the nearest one written before the kind.
    """
    items = set()
    for clause in CLAUSE.findall(text or ''):
        taken = []
        for kind in sorted(KINDS, key=len, reverse=True):
            start = clause.find(kind)
            if start < 0:
                continue
            end = start + len(kind)
            if any(start < b and e < end or (start >= b and end <= e) for b, e in taken):
                continue
            taken.append((start, end))
            before = clause[:start]
            nearest = max(((before.rfind(c), c) for c in COLORS if before.rfind(c) >= 0), default=None)
            colour = nearest[1] if nearest else next((c for c in COLORS if c in clause), '')
            items.add((colour, kind))
    return items


def garment_details(text):
    return {d for d in DETAILS if d in (text or '')}


def classify(clip):
    """Dominant stage, every matched stage, and per-stage action hits."""
    text = _text(clip)
    scores, hits = {}, {}
    for key, weight, words in RULES:
        count = sum(1 for word in words if word in text)
        if count:
            hits[key] = count
            scores[key] = count * weight
    if not scores:
        return None, [], {}
    order = {key: i for i, key in enumerate(STAGE_KEYS)}
    ranked = sorted(scores, key=lambda k: (-scores[k], order[k]))
    return ranked[0], ranked, hits


def subtype(stage, row):
    text = row.get('text') or ''
    for key, words in SUBTYPES.get(stage, ()):
        if any(word in text for word in words):
            return key
    return 'other'


DAY = re.compile(r'^(\d{4}-\d{2}-\d{2})')
HAND_FEATURES = ('银色戒指', '银戒指', '银戒', '深酒红色指甲', '深色指甲油', '深色美甲',
                 '深浅色美甲', '黑色美甲', '黑色宽袖', '黑色长袖', '罗纹袖口')
# 「柜台内的人 / 女子 / 顾客 / 另一人」这类第三人出镜的段落不是本人的操作镜头。
THIRD_PARTY = ('柜台内', '柜台后', '店员', '顾客', '女子', '另一人', '两人', '对方', '他人')
# 只有陈列、没有本人上手动过的镜头（货架掠影、空镜）也不是动作镜头。
HAND_ACTIONS = ('取出', '取下', '提起', '拿起', '托起', '抚平', '按压', '铺平', '铺展', '拉开',
                '整理', '折', '叠', '展示', '捏', '按', '提', '抓', '扶', '握', '书写', '贴', '剪', '封')
# 本人操作的可见痕迹；纯货架掠影里没有这些。
OPERATOR = ('双手', '右手', '左手', '单手', '拇指', '袖', '指', '戒', '美甲', '展示者', '操作者', '人物')


def shoot_day(row):
    """The shooting date groups footage of one day and therefore one person."""
    match = DAY.match(row.get('name') or '')
    return match.group(1) if match else ''


def hands(row):
    """Physical hand/wrist marks; two days of footage rarely share the same set."""
    text = row.get('text') or ''
    return frozenset(f for f in HAND_FEATURES if f in text)


def third_person(row):
    """Reject clips that show a customer/colleague, or only a shelf with no hand action."""
    text = row.get('text') or ''
    if any(word in text for word in THIRD_PARTY):
        # 有「柜台内/女子」也有本人手部特征时，仍以本人操作为主。
        if not any(f in text for f in ('银色戒指', '银戒指', '指甲', '美甲')):
            return True
    # 纯陈列／空镜：既没有手部动作，也没有本人操作痕迹，不进成片。
    if any(word in text for word in HAND_ACTIONS) and any(m in text for m in OPERATOR):
        return False
    return True


def clips(store, store_filter, category=''):
    """Every analysed clip of the store, with its asset row and browser proxy."""
    from app.production.material_catalog import clip_reviews, overlay

    rows = []
    with store.connect() as db:
        reviews = clip_reviews(db)
        excluded = {}
        if reviews:
            for r in db.execute('SELECT analysis_id,clip_id,asset_id,start_ms,end_ms FROM production_visual_clips'):
                if reviews.get((r['analysis_id'], r['clip_id']), {}).get('status') == 'excluded':
                    excluded.setdefault(r['asset_id'], []).append((r['start_ms'], r['end_ms']))
        for row in db.execute('''SELECT c.asset_id,c.clip_id,c.start_ms,c.end_ms,c.body,c.analysis_id,
                                        a.name,a.path,a.metadata,a.created_at,a.category
                                 FROM production_visual_clips c
                                 JOIN production_visual_runs r ON r.id=c.analysis_id AND r.status='done'
                                 JOIN video_assets a ON a.id=c.asset_id'''):
            meta = json.loads(row['metadata'])
            if store_filter and meta.get('store_id') != store_filter:
                continue
            if category and (row['category'] or '') != category:
                continue
            if meta.get('perspective') in ('pending', 'third_person'):
                continue
            review = reviews.get((row['analysis_id'], row['clip_id']))
            body = overlay(dict(json.loads(row['body']), start_ms=row['start_ms'], end_ms=row['end_ms']), review)
            if body is None or body['end_ms'] - body['start_ms'] < MIN_CLIP_MS:
                continue
            if any(body['start_ms'] < end and body['end_ms'] > start
                   for start,end in excluded.get(row['asset_id'], [])):
                continue
            primary, matched, hits = classify(body)
            if body.get('stage'):
                primary = body['stage']
                matched = [primary]
                hits = {primary: 3}
            if not primary:
                continue
            text = (body.get('visual_content') or '').strip()
            record = dict(name=row['name'], text=text)
            if third_person(record) and not body.get('stage'):
                continue
            rows.append(dict(asset_id=row['asset_id'], clip_id=row['clip_id'],
                             name=row['name'], path=row['path'], category=row['category'],
                             created_at=row['created_at'],
                             day=shoot_day(record), hands=hands(record),
                             duration_ms=meta.get('duration_ms') or 0,
                             has_audio=bool(meta.get('has_audio')),
                             cover=meta.get('cover'), preview=meta.get('preview'),
                             start_ms=body['start_ms'], end_ms=body['end_ms'],
                             outfit_id=body.get('outfit_id'), shoot_batch=meta.get('shoot_batch'),
                             orientation=meta.get('orientation'),
                             confirmed_stage=review.get('stage') if review and review['status']=='approved' else None,
                             stage=primary, matched=matched, hits=hits,
                             items=garment_items(text), details=garment_details(text),
                             text=text))
        manual_rows = db.execute('''SELECT v.id,v.name,v.path,v.metadata,v.category,v.fingerprint,r.body
                               FROM material_clip_reviews r JOIN video_assets v ON v.id=r.asset_id
                               WHERE r.analysis_id='manual:' || v.fingerprint''') if any(
                                   run.startswith('manual:') for run, _ in reviews) else ()
        for a in manual_rows:
            meta, review = json.loads(a['metadata']), json.loads(a['body'])
            if (meta.get('store_id') != store_filter or a['category'] != POV_CATEGORY
                    or meta.get('perspective') != 'first_person' or not meta.get('shoot_batch')):
                continue
            if review['status'] != 'approved':
                continue
            rows.append(dict(asset_id=a['id'], name=a['name'], path=a['path'],
                             preview=meta.get('preview'), cover=meta.get('cover'),
                             has_audio=meta.get('has_audio'), stage=review['stage'],
                             confirmed_stage=review['stage'], shoot_batch=meta['shoot_batch'],
                             orientation=meta.get('orientation'), outfit_id=review['outfit_id'],
                             start_ms=review['start_ms'], end_ms=review['end_ms'],
                             text=review['action']))
    return rows


def purity(row, stage):
    own = row['hits'].get(stage, 0)
    other = sum(v for k, v in row['hits'].items() if k != stage)
    return own / max(1, own + other)


def item_overlap(a, b):
    """Same colour+kind scores 1; same kind in another colour scores half."""
    exact = len(a & b)
    loose = len({k for _, k in a} & {k for _, k in b}) - exact
    return exact + 0.5 * max(0, loose)


def cut(row, max_shot_ms):
    start, end = row['start_ms'], min(row['end_ms'], row['start_ms'] + max_shot_ms)
    if end - start < MIN_SHOT_MS:
        return None
    return dict(row, source_start_ms=start, source_end_ms=end, shot_ms=end - start)


def rank_key(stage, row):
    return (-round(purity(row, stage), 3), -(row['end_ms'] - row['start_ms']),
            row['created_at'], row['start_ms'])


def pick_outfits(pool, count, max_shot_ms):
    """Distinct outfits: different garment sets, different sub-actions, one clip each."""
    ordered = sorted(pool, key=lambda r: rank_key('pick', r))
    chosen, seen_items, seen_kind, seats = [], [], set(), set()
    for row in ordered:
        if len(chosen) >= count:
            break
        if row['asset_id'] in seats:
            continue
        kind = subtype('pick', row)
        crowded = len(ordered) > count * 3
        if crowded and kind in seen_kind:
            continue
        # 同一套衣服的片段算同一套造型，不重复占位。
        if crowded and any(item_overlap(row['items'], other) >= 1.5 for other in seen_items):
            continue
        shot = cut(row, max_shot_ms)
        if shot is None:
            continue
        seen_kind.add(kind)
        seen_items.append(row['items'])
        seats.add(row['asset_id'])
        chosen.append(dict(shot, subtype=kind))
    return chosen


def overlaps(a, b):
    """Two source ranges on the same file must not overlap, or the same picture repeats."""
    return not (a['source_end_ms'] <= b['start_ms'] or a['start_ms'] >= b['source_end_ms'])


def outfits_from(pick_pool, fold_pool, count, max_shot_ms):
    """Pick outfits that have BOTH a rack clip and a table clip of the same clothes.

    An outfit is a garment set; its rack clip and its table clip are chosen
    together, so the clothes taken off the rack are the clothes later folded.
    A rack clip and a table clip may come from the same source file only when
    their times do not overlap.
    """
    folds = [r for r in fold_pool if r['items'] or r.get('outfit_id')]
    chosen, used_items, used_assets = [], [], set()
    for row in sorted(pick_pool, key=lambda r: rank_key('pick', r)):
        if len(chosen) >= count or not (row['items'] or row.get('outfit_id')):
            continue
        if row['asset_id'] in used_assets:
            continue
        # 同一套衣服不重复成组。
        if any(item_overlap(row['items'], other) >= 1.5 for other in used_items):
            continue
        pick_shot = cut(row, max_shot_ms)
        if pick_shot is None:
            continue
        matches = []
        for fold in folds:
            # 需要一件「同色同品类」的精确对应，同类异色只能加分。
            exact = len(fold['items'] & row['items'])
            confirmed = row.get('outfit_id') and fold.get('outfit_id')
            if confirmed and (row['outfit_id'] != fold['outfit_id'] or
                              (row.get('shoot_batch') and fold.get('shoot_batch') and
                               row['shoot_batch'] != fold['shoot_batch'])):
                continue
            if exact < 1 and not confirmed:
                continue
            fold_shot = cut(fold, max_shot_ms)
            if fold_shot is None:
                continue
            # 同一素材的不同时间区间可以同时进片（同一套衣服的连续过程）。
            if fold['asset_id'] == row['asset_id'] and overlaps(pick_shot, fold_shot):
                continue
            score = (100 if confirmed else 0) + exact * 2 + item_overlap(fold['items'], row['items'])
            matches.append((score, -round(purity(fold, 'fold'), 3), fold_shot))
        if not matches:
            continue
        matches.sort(key=lambda x: (-x[0], x[1], x[2]['created_at'], x[2]['start_ms']))
        used_items.append(row['items'])
        used_assets.add(row['asset_id'])
        used_assets.add(matches[0][2]['asset_id'])
        chosen.append(dict(
            index=len(chosen) + 1,
            garments=sorted(''.join(i) for i in row['items']),
            pick=dict(pick_shot, subtype=subtype('pick', row), garments=sorted(''.join(i) for i in row['items'])),
            fold=dict(matches[0][2], subtype=subtype('fold', matches[0][2]),
                      outfits=[len(chosen) + 1], garments=sorted(''.join(i) for i in row['items'])),
        ))
    return chosen, used_assets


def matching_outfits(row, outfits):
    """Which picked outfits this clip's garments belong to (for the UI)."""
    names = []
    for index, outfit in enumerate(outfits):
        if item_overlap(row['items'], outfit['items']) >= 1:
            names.append(index + 1)
    return names


def best_day(rows):
    """Pick the shooting day whose footage can carry the whole flow.

    One day of shooting means one person, one light and one hand set, so the
    picked clothes, the folded clothes and the single packing clip belong to
    the same operator instead of a mixed bag of days.
    """
    days = {}
    for row in rows:
        days.setdefault(row['day'], []).append(row)
    scored = []
    for day, items in days.items():
        by_stage = {}
        for row in items:
            by_stage.setdefault(row['stage'], []).append(row)
        # 需要配货 + 整理 + 打包三段都够用，才可能构成完整流程。
        if not all(by_stage.get(k) for k in ('pick', 'fold', 'pack')):
            continue
        unique = len({row['asset_id'] for row in items})
        scored.append((len(by_stage['pick']) + len(by_stage['fold']) + len(by_stage['pack']),
                       unique, sum(row['end_ms'] - row['start_ms'] for row in items), day, items))
    if not scored:
        return rows, ''
    scored.sort(key=lambda x: (-x[0], -x[1], -x[2], x[3]))
    return scored[0][4], scored[0][3]


def pick_pack(pool, seats):
    """Exactly one shipping clip: the last beat of the video is a single hand-off."""
    candidates = []
    for row in pool:
        if row['asset_id'] in seats:
            continue
        shot = cut(row, 9000)
        if shot is None:
            continue
        # 发货镜头要能把包裹送出去：有「移向/放到/提起/松手」比单纯写字更像结尾。
        text = row['text']
        finish = sum(1 for w in ('移向', '放到', '提起', '松手', '交给', '递', '离开', '转身') if w in text)
        candidates.append((finish, -round(purity(row, 'pack'), 3), row['created_at'], shot))
    if not candidates:
        return []
    candidates.sort(key=lambda x: (-x[0], x[1], x[2], x[3]['start_ms']))
    shot = dict(candidates[0][3], subtype=subtype('pack', candidates[0][3]))
    # 成片最后一段是发货：画面里要把包裹提走/放出去，标签按结尾动作命名。
    shot['subtype'] = 'ship' if candidates[0][0] else shot['subtype']
    return [shot]


def plan_shots(rows, *, target_ms, per_stage_cap, max_shot_ms, stages):
    """One day, one person: pick -> fold -> a single shipping clip, ~target length."""
    rows, day = best_day(rows)
    pool = {key: sorted([r for r in rows if r['stage'] == key],
                        key=lambda r: rank_key(key, r)) for key in STAGE_KEYS}
    # 配货段只收本人在衣架前动手的镜头：展示柜空镜与纯陈列不进开头。
    picks_all = [r for r in pool['pick'] if subtype('pick', r) != 'other']
    rack = [r for r in picks_all if subtype('pick', r) in ('rack', 'compare')]
    carry = [r for r in picks_all if subtype('pick', r) == 'carry']
    # 真配货镜头不够撑时长时才允许用「携衣移动」补，它仍在店内、仍是本人在动。
    pool['pick'] = rack + carry
    stage_items = {key: [] for key in stages}

    # 先按目标时长估一个每阶段镜头数；造型成对选出，挑的和叠的必须是同一套衣服。
    quota = max(2, min(per_stage_cap, math.ceil(target_ms / max_shot_ms / max(1, len(stages)))))
    outfits, seats = outfits_from(pool['pick'], pool['fold'], quota, max_shot_ms)
    stage_items['pick'] = [dict(o['pick'], outfits=[o['index']], garments=o['garments'])
                           for o in outfits]
    stage_items['fold'] = [dict(o['fold'], garments=o['garments']) for o in outfits]

    if 'iron' in stages:
        stage_items['iron'] = []

    # 发货只留最后一个镜头，不再连续播七段「写记号笔」。
    stage_items['pack'] = pick_pack(pool['pack'], seats)
    for shot in stage_items['pack']:
        seats.add(shot['asset_id'])

    def total_ms():
        return sum(s['shot_ms'] for key in stages for s in stage_items[key])

    # 不够目标时长时只补配货与整理（发货保持单镜头），整理段仍只补已选造型。
    goal = target_ms * 0.94
    # 阶段配额：配货和整理各占一半，避免整理段堆 17 段、配货只有 3 段。
    pick_cap = max(3, math.ceil(target_ms / max_shot_ms / 2))
    # 整理段是主体，允许占到目标的 2/3；配货段按可用真配货镜头自然封顶。
    fold_cap = max(3, math.ceil(target_ms / max_shot_ms * 2 / 3))
    # 同一条素材可以出多个不重叠的片段；排他单位是「时间区间」而不是整条文件，
    # 否则素材再多也会被一刀切成一镜一片。
    used = set()
    for key in ORDER:
        if key not in stages:
            continue
        for shot in stage_items[key]:
            used.add((shot['asset_id'], shot['source_start_ms'], shot['source_end_ms']))
    def free(row, shot):
        return not any(a == shot['asset_id'] and not (shot['source_end_ms'] <= lo or shot['source_start_ms'] >= hi)
                       for a, lo, hi in used)
    chosen_items = outfits_items(stage_items['pick'])
    progressing = True
    while total_ms() < goal and progressing:
        progressing = False
        for key in [k for k in ('pick', 'fold') if k in stages]:
            limit = pick_cap if key == 'pick' else fold_cap
            if total_ms() >= goal or len(stage_items[key]) >= limit:
                continue
            if key == 'fold':
                # 补整理段只补已选造型里的衣服（同色同品类精确命中）。
                source = [r for r in pool['fold'] if any(len(r['items'] & o) >= 1 for o in chosen_items)]
            else:
                # 配货只补「在衣架前挑取」的镜头；携衣走动、放到桌面属于过渡，不进配货段。
                source = [r for r in pool['pick'] if subtype('pick', r) in ('rack', 'compare')]
            row = None
            for candidate in source:
                shot = cut(candidate, max_shot_ms)
                if shot is not None and free(candidate, shot):
                    row, picked_shot = candidate, shot
                    break
            if row is None:
                continue
            used.add((picked_shot['asset_id'], picked_shot['source_start_ms'], picked_shot['source_end_ms']))
            extra = dict(picked_shot, subtype=subtype(key, row))
            if key == 'fold':
                # 补进来的整理镜头也要写明它叠的是第几套，前后才对得上。
                owners = [i + 1 for i, items in enumerate(chosen_items)
                          if len(row['items'] & items) >= 1]
                extra['outfits'] = owners
            stage_items[key].append(extra)
            progressing = True

    # 统一去重：同一素材的时间区间不得重叠，否则同一画面会播出两次。
    taken = {}
    for key in ORDER:
        if key not in stages:
            continue
        kept = []
        for shot in stage_items[key]:
            spans = taken.setdefault(shot['asset_id'], [])
            if any(not (shot['source_end_ms'] <= lo or shot['source_start_ms'] >= hi) for lo, hi in spans):
                continue
            spans.append((shot['source_start_ms'], shot['source_end_ms']))
            kept.append(shot)
        stage_items[key] = kept

    # 顺序固定：配货 → （熨烫）→ 整理 → 最后一段发货。
    ordered, cursor = [], 0
    for key in ORDER:
        if key not in stages:
            continue
        for shot in stage_items[key]:
            frames = max(15, round(shot['shot_ms'] * 30 / 1000))
            ms = round(frames * 1000 / 30)
            clean = {k: v for k, v in shot.items()
                     if k not in ('items', 'details', 'hands', 'matched')}
            clean['asset_name'] = shot.get('asset_name') or shot.get('name') or ''
            ordered.append(dict(clean, stage=key, stage_name=STAGE_NAME[key],
                                subtype_name=SUBTYPE_NAME.get(shot.get('subtype'), ''),
                                start_ms=cursor, end_ms=cursor + ms,
                                duration_ms=ms, frames=frames))
            cursor += ms
    return ordered, stage_items, quota, outfits, day


def outfits_items(picks):
    """Garment sets of the already chosen pick clips (string back to tuples)."""
    result = []
    for shot in picks:
        items = set()
        for label in shot.get('garments') or []:
            for kind in sorted(KINDS, key=len, reverse=True):
                if label.endswith(kind):
                    result_colour = label[:len(label) - len(kind)]
                    items.add((result_colour, kind))
                    break
        result.append(items)
    return result


def tagged_rows(production, store_id):
    """Library v2 rows: stage from the folder, garments from the structured tags."""
    rows = []
    from app.production.material_catalog import clip_reviews

    with production.store.connect() as db:
        reviews = clip_reviews(db)
        analysis_ids = {key[0] for key in reviews}
        reviewed = {r['asset_id'] for r in db.execute(
            "SELECT id,asset_id FROM production_visual_runs WHERE status='done'")
                    if r['id'] in analysis_ids} if analysis_ids else set()
    page = 1
    while True:
        result = production.library.search(dict(store_id=store_id, page_size=100, page=page))
        rows.extend(tagged_pov_items((item for item in result['items'] if item['id'] not in reviewed), store_id))
        if page >= result['total_pages']:
            return rows
        page += 1


def tagged_pov_items(items, store_id):
    rows = []
    for item in items:
        tags = item['tags']
        if (item.get('store_id') != store_id or item.get('category') != POV_CATEGORY
                or item.get('perspective') in ('pending', 'third_person')):
            continue
        if tags.get('stage') not in ('pick', 'fold', 'pack'):
            continue
        rows.append(dict(
            asset_id=item['id'], name=item['name'], path=item['path'],
            cover=item.get('cover'), preview=item.get('preview'),
            has_audio=item.get('has_audio'), duration_ms=item.get('duration_ms') or 0,
            start_ms=0, end_ms=item.get('duration_ms') or 0,
            stage=tags['stage'], shoot_date=tags.get('shoot_date'),
            shoot_ts=tags.get('shoot_ts') or 0,
            garments=[dict(color=g.get('color') or '', kind=g.get('kind') or '',
                           details=g.get('details') or []) for g in tags.get('garments') or []],
            text=' '.join(f"{g.get('color','')}{g.get('kind','')}" for g in tags.get('garments') or [])))
    return rows


def plan_by_outfit(production, rows, *, store_id, target_ms, max_shot_ms, pick_ms, fold_ms,
                   pack_count, aspect_ratio, min_score=None, max_outfits=6):
    """三个阶段各自成段：先把所有配货播完，再叠衣服，最后打包。

    Order: [pick1 pick2 ...] -> [fold1 fold2 ...] -> [pack1 pack2 ...]
    Only outfits whose pick AND fold both exist and whose garment tags agree are
    kept: an outfit without matching table footage is dropped entirely, so the
    clothes folded on screen always include the clothes picked on screen.
    """
    pairs = production.pairing.list(store_id)
    by_asset = {r['asset_id']: r for r in rows}
    pack_rows = sorted([r for r in rows if r['stage'] == 'pack'],
                       key=lambda r: (r['shoot_ts'], r['asset_id']))
    outfits, pick_shots, fold_shots = [], [], []
    cursor = 0
    floor = MIN_SCORE if min_score is None else min_score

    def make(row, stage, want_ms, label, index):
        start = row['start_ms']
        end = min(row['end_ms'], start + want_ms)
        if end - start < MIN_SHOT_MS:
            end = row['end_ms']
        if end - start < MIN_SHOT_MS:
            return None
        frames = max(15, round((end - start) * 30 / 1000))
        ms = round(frames * 1000 / 30)
        # asset_duration_ms 保存素材本身的总长，后面按语句取段要用它做上界。
        return dict(row, stage=stage, stage_name=STAGE_NAME[stage], outfit_index=index,
                    shot_ms=end - start, source_start_ms=start, source_end_ms=end,
                    asset_duration_ms=row.get('end_ms') or row.get('duration_ms') or end,
                    start_ms=0, end_ms=ms, duration_ms=ms, frames=frames, label=label)

    for pair in pairs['items']:
        if pair['status'] == 'rejected':
            continue
        # 只有「配货+桌面」都存在、且衣物标签吻合的款式才进片。
        if pair['score'] < floor:
            continue
        if len(outfits) >= max_outfits:
            break
        pick = by_asset.get(pair['pick_asset_id'])
        fold = by_asset.get(pair['fold_asset_id'])
        if not pick or not fold:
            continue
        index = len(outfits) + 1
        pick_shot = make(pick, 'pick', pick_ms, f"款式{index} 配货", index)
        fold_shot = make(fold, 'fold', fold_ms, f"款式{index} 桌面整理", index)
        if not pick_shot or not fold_shot:
            continue
        pick_shots.append(pick_shot)
        fold_shots.append(fold_shot)
        outfits.append(dict(index=index, shoot_date=pair['shoot_date'],
                            status=pair['status'], score=pair['score'],
                            garments=[f"{g['color']}{g['kind']}" for g in pick['garments']],
                            pick_name=pick['name'], fold_name=fold['name'],
                            shot_ms=pick_shot['duration_ms'] + fold_shot['duration_ms']))

    if not outfits:
        raise ValueError('没有配对完整的款式：配货与桌面整理必须成对且衣物相符，'
                         '请先在整合素材库补全或人工指定')

    pack_shots, used_pack = [], []
    for row in pack_rows:
        if len(pack_shots) >= pack_count:
            break
        shot = make(row, 'pack', row['end_ms'] - row['start_ms'], '打包发货', None)
        if shot is None:
            continue
        pack_shots.append(shot)
        used_pack.append(row['asset_id'])

    # 三段各自连续：配货全部在前，叠衣在中，打包收尾。
    shots = pick_shots + fold_shots + pack_shots
    for shot in shots:
        shot['start_ms'] = cursor
        shot['end_ms'] = cursor + shot['duration_ms']
        cursor += shot['duration_ms']
    total = cursor
    return shots, outfits, total, used_pack


FLOW = tuple(stage['key'] for stage in STAGES)


def checked_sequence(shots, *, draft=False):
    groups = {stage: [] for stage in FLOW}
    for shot in shots:
        if (shot.get('stage') not in groups or not shot.get('shoot_batch')
                or not shot.get('outfit_id') or shot.get('confirmed_stage') != shot['stage']):
            return False
        key = (shot['shoot_batch'], shot['outfit_id'])
        if not groups[shot['stage']] or groups[shot['stage']][-1] != key:
            groups[shot['stage']].append(key)
    keys = groups['pick']
    order = [shot['stage'] for shot in shots]
    return (bool(keys) and len({batch for batch, _ in keys}) == 1
            and len(set(keys)) == len(keys)
            and keys == groups['fold'] and (not groups['pack'] if draft else keys == groups['pack'])
            and order == sorted(order, key=FLOW.index))


def confirmed_shots(rows, aspect, target_ms, max_shot_ms, max_outfits, *, use_style=True, draft=False):
    stages = FLOW[:2] if draft else FLOW
    orientation = 'portrait' if aspect == '9:16' else 'landscape'
    batches = {}
    for row in rows:
        stage = row.get('confirmed_stage')
        batch, outfit = row.get('shoot_batch'), row.get('outfit_id')
        if stage not in FLOW or not batch or not outfit:
            continue
        batches.setdefault(batch, {}).setdefault(outfit, {}).setdefault(stage, []).append(row)
    choices = []
    for batch, outfits in batches.items():
        complete = []
        for outfit, groups in sorted(outfits.items()):
            if not all(stage in groups for stage in stages):
                continue
            selected = []
            for stage in stages:
                preferred = LAISEN_STYLE['pick_target_ms'] if stage == 'pick' and use_style else max_shot_ms
                candidates = sorted(groups[stage], key=lambda row: (
                    0 if row.get('orientation') == orientation else 1,
                    abs((row['end_ms']-row['start_ms']) - preferred), row['asset_id'], row['start_ms']))
                for row in candidates:
                    shot = cut(row, row['end_ms'] - row['start_ms'])
                    if shot and not any(shot['asset_id'] == other['asset_id']
                                        and shot['source_start_ms'] < other['source_end_ms']
                                        and shot['source_end_ms'] > other['source_start_ms']
                                        for other in selected):
                        selected.append(shot)
                        break
            if len(selected) == len(stages):
                complete.append((outfit, selected))
        if complete:
            choices.append((batch, complete[:max_outfits]))
    if not choices:
        if draft:
            raise ValueError('暂无可核对的第一视角同款配货和整理片段')
        raise ValueError('暂无完整的第一视角同款流程。请在生产素材库审核配货、整理叠衣和打包发货片段，为三段填写同一拍摄批次和同款编号。')
    day, complete = max(choices, key=lambda choice: (len(choice[1]), choice[0]))
    outfits, groups, total = [], {stage: [] for stage in FLOW}, 0
    used = {}
    for identity, clips_for_outfit in complete:
        if outfits and total >= target_ms:
            break
        if any(any(shot['source_start_ms'] < end and shot['source_end_ms'] > start
                   for start, end in used.get(shot['asset_id'], [])) for shot in clips_for_outfit):
            continue
        index = len(outfits) + 1
        first, second = clips_for_outfit[:2]
        outfits.append(dict(index=index, shoot_date=day, status='paired', garments=[identity],
                            pick_name=first['name'], fold_name=second['name']))
        for shot in clips_for_outfit:
            start, end = shot['source_start_ms'], shot['source_end_ms']
            used.setdefault(shot['asset_id'], []).append((start, end))
            frames = round((end-start)*30/1000)
            shot.update(outfit_index=index, outfits=[index], garments=[identity],
                        shot_ms=end-start, stage_name=STAGE_NAME[shot['stage']],
                        speech_window=[start, end], frames=frames, duration_ms=round(frames*1000/30))
            groups[shot['stage']].append(shot)
            total += shot['duration_ms']
    ordered = [shot for stage in FLOW for shot in groups[stage]]
    cursor = 0
    for shot in ordered:
        shot['start_ms'] = cursor
        cursor += shot['duration_ms']
        shot['end_ms'] = cursor
    return ordered, outfits, day


INTEGRATION_ARCHIVE = PROJECT_ROOT / 'material'
STAGE_DIRECTORIES = dict(pick='配货', fold='整理', pack='打包')


def archive_root(store_id):
    store = next(s for s in STORES if s['id'] == store_id)
    return INTEGRATION_ARCHIVE / store['name'] / '素材整合'


def archive_rows(production, store_id, day):
    folder = archive_root(store_id) / day
    index = folder / '核对清单.json'
    if not index.is_file():
        return []
    with production.store.connect() as db:
        has_tags = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='material_tags'").fetchone()
        active_tagged = {r[0] for r in db.execute('SELECT asset_id FROM material_tags')} if has_tags else None
    approved = {(row['asset_id'], row['stage'], row['outfit_id'], row['start_ms'], row['end_ms']):row
                for row in clips(production.store, store_id, POV_CATEGORY)
                if row.get('confirmed_stage') and (active_tagged is None or row['asset_id'] in active_tagged)}
    rows = []
    for item in json.loads(index.read_text(encoding='utf-8')):
        stage, number = item['stage'], item['number']
        suffix = item['suffix']
        if stage not in STAGE_DIRECTORIES or type(number) is not int or number < 1 or suffix not in ('.mov','.mp4','.m4v','.mkv','.webm'):
            continue
        label = STAGE_DIRECTORIES[stage]
        file = folder / label / f'款式{number}_{label}{suffix}'
        if not file.is_file():
            continue
        stat = file.stat()
        if (stat.st_size, stat.st_mtime_ns) != (item['file_size'], item['file_mtime_ns']):
            continue
        identity = (item['asset_id'], stage, item['outfit_id'], item['start_ms'], item['end_ms'])
        row = approved.get(identity)
        if row:
            rows.append(dict(row, name=file.name, outfit_id=f'款式{number:03d} · '+item['description'],
                             shoot_batch=day))
    return rows





def _garment_tokens(garments):
    tokens = set()
    for g in garments or []:
        if isinstance(g, dict):
            c = str(g.get('color') or '').strip()
            k = str(g.get('kind') or '').strip()
            lbl = str(g.get('label') or '').strip()
            if c and k:
                tokens.add(c + k)
            if k:
                tokens.add(k)
            if lbl:
                tokens.add(lbl.split('·')[0])
        elif isinstance(g, str) and g.strip():
            tokens.add(g.strip().split('·')[0])
    return tokens


_PICK_RACK_RE = re.compile(r'衣架|挂杆|悬挂|挂着|取拿|挑款|挑衣|取下|取出|拨选')
_TABLE_FOLD_RE = re.compile(r'平铺|铺在|铺开|台面|桌面|叠衣|折叠')


def _pick_stage_best_window(u_dict, stage, dur, production=None, asset_id=None):
    """Select the highlight window that truly matches the target stage (e.g. rack pick vs table fold)."""
    if not u_dict:
        return None
    bw = u_dict.get('best_window') or {}
    hls = u_dict.get('highlights') or []
    if u_dict.get('confirmed'):
        bs, be = int(bw.get('start_ms') or 0), int(bw.get('end_ms') or 0)
        if 0 <= bs < be <= dur and (be - bs) >= MIN_SHOT_MS:
            return bs, be, bw.get('reason') or '人工确认精华区间', bool(bw.get('speech_snapped'))

    cands = []
    for h in hls:
        hs, he = int(h.get('start_ms') or 0), int(h.get('end_ms') or 0)
        if 0 <= hs < he <= dur and (he - hs) >= MIN_SHOT_MS:
            cands.append((hs, he, float(h.get('score') or 0.8), str(h.get('description') or ''), False))
    bs, be = int(bw.get('start_ms') or 0), int(bw.get('end_ms') or 0)
    if 0 <= bs < be <= dur and (be - bs) >= MIN_SHOT_MS:
        cands.append((bs, be, 0.90, str(bw.get('reason') or ''), bool(bw.get('speech_snapped'))))

    if not cands:
        return None

    if stage == 'pick':
        def pick_score(c):
            hs, he, sc, desc, _snapped = c
            has_rack = bool(_PICK_RACK_RE.search(desc))
            has_table = bool(_TABLE_FOLD_RE.search(desc))
            adj = sc + (0.35 if has_rack else 0.0) - (0.30 if (has_table and not has_rack) else 0.0)
            if dur >= 30000 and hs <= 22000:
                adj += 0.12
            return adj
        best = max(cands, key=pick_score)
        if dur >= 30000 and best[0] > 25000 and not _PICK_RACK_RE.search(best[3]):
            init_s, init_e = 1500, min(dur, 7000)
            snapped = False
            if production is not None and asset_id:
                try:
                    from app.production.material_understanding import snap_window_to_speech, _speech_info
                    sp = _speech_info(production.store, asset_id, dur)
                    if sp.get('runs'):
                        init_s, init_e, snapped = snap_window_to_speech(init_s, init_e, dur, sp)
                except Exception:
                    pass
            return init_s, init_e, '配货前段衣架挑款区间', snapped
        s0, e0, snapped = best[0], best[1], best[4]
        if not snapped and production is not None and asset_id:
            try:
                from app.production.material_understanding import snap_window_to_speech, _speech_info
                sp = _speech_info(production.store, asset_id, dur)
                if sp.get('runs'):
                    s0, e0, snapped = snap_window_to_speech(s0, e0, dur, sp)
            except Exception:
                pass
        return s0, e0, best[3] or '配货衣架精华区间', snapped

    if stage == 'fold':
        def fold_score(c):
            hs, he, sc, desc, _snapped = c
            has_table = bool(_TABLE_FOLD_RE.search(desc))
            has_rack = bool(_PICK_RACK_RE.search(desc))
            return sc + (0.20 if has_table else 0.0) - (0.25 if (has_rack and not has_table) else 0.0)
        best = max(cands, key=fold_score)
        s0, e0, snapped = best[0], best[1], best[4]
        if not snapped and production is not None and asset_id:
            try:
                from app.production.material_understanding import snap_window_to_speech, _speech_info
                sp = _speech_info(production.store, asset_id, dur)
                if sp.get('runs'):
                    s0, e0, snapped = snap_window_to_speech(s0, e0, dur, sp)
            except Exception:
                pass
        return s0, e0, best[3] or '桌面整理精华区间', snapped

    if 0 <= bs < be <= dur and (be - bs) >= MIN_SHOT_MS:
        return bs, be, bw.get('reason') or '视觉理解精华区间', bool(bw.get('speech_snapped'))
    best = max(cands, key=lambda c: c[2])
    return best[0], best[1], best[3] or '视觉理解精华区间', best[4]


def library_day_rows(production, store_id, day, *, draft=False):
    """Build confirmed-compatible POV stage rows directly from 整合素材库 (material_tags + understanding + pairs).

    Respects explicit outfit folders (第一套~第六套) for pick/fold/pack binding so every outfit's
    three stages stay strictly aligned.
    """
    with production.store.connect() as db:
        u_table = db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='material_visual_understanding'"
        ).fetchone()
        u_map = {}
        if u_table:
            for ur in db.execute(
                'SELECT asset_id, stage, garments_json, best_window_json, highlights_json, visual_summary, confirmed, status FROM material_visual_understanding'
            ).fetchall():
                try:
                    bw = json.loads(ur['best_window_json'] or '{}')
                except Exception:
                    bw = {}
                try:
                    hls = json.loads(ur['highlights_json'] or '[]')
                except Exception:
                    hls = []
                u_map[ur['asset_id']] = dict(
                    stage=ur['stage'], garments_json=ur['garments_json'],
                    best_window=bw, highlights=hls,
                    visual_summary=ur['visual_summary'],
                    confirmed=bool(ur['confirmed']), status=ur['status'],
                )
        sql = """
            SELECT a.id, a.name, a.path, a.category, a.metadata,
                   t.stage, t.shoot_date, t.shoot_ts, t.garments, t.note
            FROM material_tags t
            JOIN video_assets a ON a.id = t.asset_id
            WHERE json_extract(a.metadata, '$.store_id') = ?
              AND t.shoot_date = ?
              AND a.category = ?
              AND t.stage IN ('pick', 'fold', 'pack')
            ORDER BY COALESCE(t.shoot_ts, 0), a.name
        """
        raw_rows = db.execute(sql, (store_id, day, POV_CATEGORY)).fetchall()

    has_explicit_outfits = any(json.loads(r['metadata'] or '{}').get('outfit_index') for r in raw_rows)
    archived = [] if has_explicit_outfits else archive_rows(production, store_id, day)
    needed = FLOW[:2] if draft else FLOW
    if archived and all(any(r.get('stage') == st for r in archived) for st in needed):
        return archived

    by_stage = {'pick': [], 'fold': [], 'pack': []}
    by_id = {}
    for r in raw_rows:
        meta = json.loads(r['metadata'] or '{}')
        if meta.get('perspective') in ('pending', 'third_person'):
            continue
        dur = int(meta.get('duration_ms') or 0)
        if dur < MIN_SHOT_MS:
            continue
        stage = r['stage']
        garments = json.loads(r['garments'] or '[]')
        u = u_map.get(r['id'])
        if u is not None:
            try:
                ug = json.loads(u['garments_json'] or '[]')
                if ug:
                    garments = ug
            except Exception:
                pass
        start_ms, end_ms = 0, dur
        has_bw = False
        picked_win = _pick_stage_best_window(u, stage, dur, production, r['id']) if u is not None else None
        if picked_win is not None:
            start_ms, end_ms = picked_win[0], picked_win[1]
            has_bw = True
        if not has_bw:
            stage_cap = {'pick': 5500, 'fold': 11000, 'pack': 6500}.get(stage, 8000)
            if dur > stage_cap + 1000:
                init_start = min(800, max(0, dur - stage_cap))
                init_end = min(dur, init_start + stage_cap)
                try:
                    from app.production.material_understanding import snap_window_to_speech, _speech_info
                    sp = _speech_info(production.store, r['id'], dur)
                    if sp.get('runs'):
                        start_ms, end_ms, _ = snap_window_to_speech(init_start, init_end, dur, sp)
                    else:
                        start_ms, end_ms = init_start, init_end
                except Exception:
                    start_ms, end_ms = init_start, init_end
        item = dict(
            asset_id=r['id'],
            name=r['name'],
            path=r['path'],
            cover=meta.get('cover'),
            preview=meta.get('preview'),
            has_audio=meta.get('has_audio', True),
            duration_ms=dur,
            start_ms=start_ms,
            end_ms=end_ms,
            orientation=meta.get('orientation') or 'portrait',
            stage=stage,
            shoot_date=day,
            shoot_ts=int(r['shoot_ts'] or 0),
            outfit=meta.get('outfit') or '',
            outfit_index=meta.get('outfit_index'),
            garments=garments,
            text=(u['visual_summary'] if u is not None and u['visual_summary'] else (r['note'] or r['name'])),
        )
        by_stage[stage].append(item)
        by_id[r['id']] = item

    archived_by_outfit = {}
    for ar in archived:
        if ar.get('stage') in ('pick', 'fold'):
            archived_by_outfit.setdefault(ar['outfit_id'], {})[ar['stage']] = ar
    archived_pairs = [
        (oid, grp['pick'], grp['fold'])
        for oid, grp in sorted(archived_by_outfit.items())
        if 'pick' in grp and 'fold' in grp
    ]

    outfit_triples = []
    if archived_pairs:
        for idx, (oid, p_row, f_row) in enumerate(archived_pairs, 1):
            outfit_triples.append((idx, oid, dict(p_row), dict(f_row)))
    else:
        used_pick, used_fold = set(), set()
        pair_list = []
        with production.store.connect() as db:
            has_pairs = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='material_pairs'").fetchone()
            if has_pairs:
                pcols = {r[1] for r in db.execute('PRAGMA table_info(material_pairs)')}
                extra = [c for c in ('anchor_garment', 'pick_start_ms', 'pick_end_ms', 'fold_start_ms', 'fold_end_ms') if c in pcols]
                sel = ', '.join(['pick_asset_id', 'fold_asset_id', 'status', 'shoot_date', 'outfit_index'] + extra)
                pair_list = [dict(r) for r in db.execute(
                    f"SELECT {sel} FROM material_pairs WHERE store_id=? AND shoot_date=? AND status != 'rejected' ORDER BY outfit_index",
                    (store_id, day),
                ).fetchall()]
        for pair in pair_list:
            p_row = by_id.get(pair.get('pick_asset_id'))
            f_row = by_id.get(pair.get('fold_asset_id'))
            if p_row and f_row and p_row['asset_id'] not in used_pick and f_row['asset_id'] not in used_fold:
                used_pick.add(p_row['asset_id'])
                used_fold.add(f_row['asset_id'])
                pr, fr = dict(p_row), dict(f_row)
                if pair.get('pick_start_ms') is not None and pair.get('pick_end_ms'):
                    ps, pe = int(pair['pick_start_ms']), int(pair['pick_end_ms'])
                    # 若已有更靠前的衣架挑款精华区间，避免被后半段桌面旧对齐区间覆盖
                    cur_ps = int(pr.get('start_ms') or 0)
                    keep_rack = (pr['duration_ms'] >= 30000 and cur_ps <= 22000 and ps > 25000)
                    if not keep_rack and 0 <= ps < pe <= pr['duration_ms'] and (pe - ps) >= MIN_SHOT_MS:
                        pr['start_ms'], pr['end_ms'], pr['hero_aligned'] = ps, pe, True
                if pair.get('fold_start_ms') is not None and pair.get('fold_end_ms'):
                    fs, fe = int(pair['fold_start_ms']), int(pair['fold_end_ms'])
                    if 0 <= fs < fe <= fr['duration_ms'] and (fe - fs) >= MIN_SHOT_MS:
                        fr['start_ms'], fr['end_ms'], fr['hero_aligned'] = fs, fe, True
                oi = pr.get('outfit_index') or fr.get('outfit_index') or pair.get('outfit_index') or (len(outfit_triples) + 1)
                oid = f"款式{int(oi):02d}"
                if pair.get('anchor_garment'):
                    oid = f"款式{int(oi):02d} · {pair['anchor_garment'][:18]}"
                outfit_triples.append((int(oi), oid, pr, fr))

        rem_picks = [r for r in by_stage['pick'] if r['asset_id'] not in used_pick]
        rem_folds = [r for r in by_stage['fold'] if r['asset_id'] not in used_fold]
        for p_row in rem_picks:
            if not rem_folds:
                break
            p_oi = p_row.get('outfit_index')
            p_toks = _garment_tokens(p_row.get('garments'))
            best_i = None
            best_score = -1e18
            for i, f_row in enumerate(rem_folds):
                f_oi = f_row.get('outfit_index')
                if p_oi and f_oi and p_oi != f_oi:
                    continue
                f_toks = _garment_tokens(f_row.get('garments'))
                overlap = len(p_toks & f_toks)
                dt = f_row['shoot_ts'] - p_row['shoot_ts']
                if 0 <= dt <= 3600_000:
                    time_score = 10.0 - dt / 360_000.0
                elif dt > 0:
                    time_score = max(-5.0, 2.0 - dt / 7200_000.0)
                else:
                    time_score = -6.0 - abs(dt) / 3600_000.0
                same_bonus = 100.0 if (p_oi and f_oi and p_oi == f_oi) else 0.0
                score = same_bonus + overlap * 20.0 + time_score - i * 0.05
                if score > best_score:
                    best_score = score
                    best_i = i
            if best_i is None:
                continue
            f_row = rem_folds.pop(best_i)
            oi = p_oi or f_row.get('outfit_index') or (len(outfit_triples) + 1)
            outfit_triples.append((int(oi), f'款式{int(oi):02d}', dict(p_row), dict(f_row)))

    if not outfit_triples:
        return []

    outfit_triples.sort(key=lambda t: (t[0] or 999, t[1]))

    packs = [dict(r) for r in by_stage['pack']]
    if not draft and not packs:
        return []

    packs_by_oi = {}
    fallback_packs = []
    for pk in packs:
        poi = pk.get('outfit_index')
        if poi and int(poi) not in packs_by_oi:
            packs_by_oi[int(poi)] = pk
        else:
            fallback_packs.append(pk)

    used_pack_ids = set()
    rows = []
    for oi, oid, p_row, f_row in outfit_triples:
        pk = None
        if not draft:
            if oi and int(oi) in packs_by_oi and packs_by_oi[int(oi)]['asset_id'] not in used_pack_ids:
                pk = dict(packs_by_oi[int(oi)])
                used_pack_ids.add(pk['asset_id'])
            else:
                for cand in fallback_packs:
                    if cand['asset_id'] not in used_pack_ids:
                        pk = dict(cand)
                        used_pack_ids.add(pk['asset_id'])
                        break
            if pk is None:
                continue
        for st, item in (('pick', p_row), ('fold', f_row)):
            item.update(stage=st, confirmed_stage=st, shoot_batch=day, outfit_id=oid)
            rows.append(item)
        if not draft and pk is not None:
            pk.update(stage='pack', confirmed_stage='pack', shoot_batch=day, outfit_id=oid)
            rows.append(pk)
    return rows


LAYOUT_MODES = (
    dict(key='three_stage', name='三段式（配货 → 整理叠衣 → 打包）', hint='先集中展示挑衣配货，再统一桌面整理叠衣，最后打包发货'),
    dict(key='laisen_interleaved', name='Laisen 多轮穿插节奏', hint='每 2 套完成配货+整理并穿插打包画面，贴合对标账号快节奏推进'),
)


def _apply_understanding_and_style(production, shots, style_template, max_shot_ms):
    """Tighten overly long uncut shots using material_visual_understanding + style rhythm while keeping speech intact."""
    understanding = getattr(production, 'understanding', None)
    if understanding is None or not shots:
        return shots
    rhythm = (style_template or {}).get('rhythm') or {}
    stage_caps = {
        'pick': min(int(rhythm.get('pick_max_ms') or 5000), max(max_shot_ms, 5500)),
        'fold': min(int(rhythm.get('fold_max_ms') or 9000), max(max_shot_ms + 3000, 9000)),
        'pack': min(int(rhythm.get('pack_max_ms') or 6500), max(max_shot_ms + 1500, 6500)),
        'iron': min(int(rhythm.get('pack_max_ms') or 6500), 6500),
    }
    umap = understanding.get_many(list({s['asset_id'] for s in shots}))
    updated = []
    frame_cursor = 0
    for s in shots:
        shot = dict(s)
        u = umap.get(shot['asset_id'])
        if u and u.get('status') == 'done':
            cap = stage_caps.get(shot['stage'], max_shot_ms)
            cur_len = int(shot['source_end_ms']) - int(shot['source_start_ms'])
            dur_total = int(shot.get('duration_ms') or shot.get('source_end_ms') or 0)
            try:
                asset_meta = production.asset(shot['asset_id'])['metadata']
                dur_total = max(dur_total, int(asset_meta.get('duration_ms') or 0))
            except Exception:
                pass
            picked = _pick_stage_best_window(u, shot['stage'], max(dur_total, int(shot['source_end_ms'])), production, shot['asset_id'])
            if picked is not None:
                bw_s, bw_e, bw_reason, is_snapped = picked
                if u.get('confirmed') or cur_len > cap + 1500:
                    ns = max(0, bw_s)
                    ne = bw_e
                    if ne - ns > cap + 1500 and not is_snapped:
                        ne = ns + cap
                    shot['source_start_ms'] = ns
                    shot['source_end_ms'] = ne
                    shot['highlight_reason'] = bw_reason
        rate = float(shot.get('edit_speed') or 1.0)
        raw_dur = max(200, int(shot['source_end_ms']) - int(shot['source_start_ms']))
        frames = max(1, round(raw_dur * 30 / 1000 / rate))
        tl_start = round(frame_cursor * 1000 / 30)
        frame_cursor += frames
        tl_end = round(frame_cursor * 1000 / 30)
        dur_ms = tl_end - tl_start
        shot['shot_ms'] = dur_ms
        shot['duration_ms'] = dur_ms
        shot['frames'] = frames
        shot['start_ms'] = tl_start
        shot['end_ms'] = tl_end
        shot['timeline_start_ms'] = tl_start
        shot['timeline_end_ms'] = tl_end
        shot['playback_rate'] = raw_dur * 30 / 1000 / frames
        updated.append(shot)
    return updated


def _apply_interleaved_layout(shots, group_size=2):
    """Reorder outfits into Laisen-style multi-round cadence: (pick N -> fold N -> pack 1) repeated."""
    group_size = max(1, min(4, int(group_size or 2)))
    picks = [s for s in shots if s['stage'] == 'pick']
    folds = [s for s in shots if s['stage'] == 'fold']
    packs = [s for s in shots if s['stage'] == 'pack']
    others = [s for s in shots if s['stage'] not in ('pick', 'fold', 'pack')]
    outfit_order = list(dict.fromkeys(s.get('outfit_index') for s in picks if s.get('outfit_index')))
    if not outfit_order:
        return shots
    reordered = []
    used_pack_ids = set()
    for i in range(0, len(outfit_order), group_size):
        chunk = set(outfit_order[i:i + group_size])
        reordered.extend(s for s in picks if s.get('outfit_index') in chunk)
        reordered.extend(s for s in others if s.get('outfit_index') in chunk)
        reordered.extend(s for s in folds if s.get('outfit_index') in chunk)
        # 每轮结束后紧接本轮套装对应的打包镜头，保证每轮起承转合一一对应
        chunk_packs = [s for s in packs if s.get('outfit_index') in chunk and id(s) not in used_pack_ids]
        for pk in chunk_packs:
            reordered.append(pk)
            used_pack_ids.add(id(pk))
    used_ids = {id(s) for s in reordered}
    for s in picks + others + folds:
        if id(s) not in used_ids:
            reordered.append(s)
    for pk in packs:
        if id(pk) not in used_pack_ids:
            reordered.append(pk)
    frame_cursor = 0
    out = []
    for s in reordered:
        shot = dict(s)
        raw_dur = max(200, int(shot['source_end_ms']) - int(shot['source_start_ms']))
        rate = float(shot.get('edit_speed') or 1.0)
        frames = max(1, round(raw_dur * 30 / 1000 / rate))
        tl_start = round(frame_cursor * 1000 / 30)
        frame_cursor += frames
        tl_end = round(frame_cursor * 1000 / 30)
        dur_ms = tl_end - tl_start
        shot['frames'] = frames
        shot['duration_ms'] = dur_ms
        shot['shot_ms'] = dur_ms
        shot['start_ms'] = tl_start
        shot['end_ms'] = tl_end
        shot['timeline_start_ms'] = tl_start
        shot['timeline_end_ms'] = tl_end
        shot['playback_rate'] = raw_dur * 30 / 1000 / frames
        out.append(shot)
    return out


def build(production, body):
    store_id = validate_store(body.get('store_id'))
    if str(body.get('category') or '').strip() not in ('', POV_CATEGORY):
        raise ValueError('素材整合仅支持第一视角视频')
    category = POV_CATEGORY
    target_ms = body.get('target_ms', 120000)
    if type(target_ms) is not int or not 20000 <= target_ms <= 360000:
        raise ValueError('目标时长须为 20000～360000 毫秒')
    per_stage_cap = body.get('per_stage_cap', 10)
    if type(per_stage_cap) is not int or not 2 <= per_stage_cap <= 24:
        raise ValueError('每阶段片段上限须为 2～24')
    max_shot_ms = body.get('max_shot_ms', 6000)
    if type(max_shot_ms) is not int or not 1500 <= max_shot_ms <= 12000:
        raise ValueError('单镜头时长须为 1500～12000 毫秒')
    aspect = body.get('aspect_ratio', '9:16')
    if aspect not in ('9:16', '16:9'):
        raise ValueError('画幅仅支持 9:16 或 16:9')
    ordered_stages = list(FLOW)
    enabled = body.get('stages') or ordered_stages
    if not isinstance(enabled, list) or set(enabled) != set(ordered_stages):
        raise ValueError('素材整合仅支持配货、整理叠衣、打包发货三个阶段')
    max_outfits = body.get('max_outfits', 6)
    if type(max_outfits) is not int or not 1 <= max_outfits <= 12:
        raise ValueError('款数上限须为 1～12')
    draft = body.get('verification_draft') is True
    day = str(body.get('date') or '')
    try:
        if date.fromisoformat(day).isoformat() != day:
            raise ValueError
    except ValueError as e:
        raise ValueError('请选择拍摄日期') from e
    rows = library_day_rows(production, store_id, day, draft=draft)
    if not rows:
        if draft:
            raise ValueError(f'{day} 暂无可用的第一视角「配货 + 整理叠衣」素材，请切换拍摄日期或先在整合素材库补齐阶段标注')
        raise ValueError(f'{day} 暂无完整的「配货 + 整理叠衣 + 打包发货」三段第一视角素材；可切换有完整三段素材的日期，或勾选「生成同款核对预览（仅配货和整理）」')
    shots, outfits, day = confirmed_shots(rows,
                                          aspect, target_ms, max_shot_ms, min(max_outfits, per_stage_cap),
                                          use_style=not body.get('no_speech_snap'), draft=draft)
    pick_ms = fold_ms = max_shot_ms
    pack_count = len(outfits)
    used_pack = [shot for shot in shots if shot['stage'] == 'pack']

    layout_mode = str(body.get('layout_mode') or 'three_stage').strip()
    if layout_mode not in ('three_stage', 'laisen_interleaved'):
        raise ValueError('剪辑结构模式无效')
    bgm_enabled = body.get('bgm_enabled', True) is not False
    style_template = None
    if not body.get('no_speech_snap'):
        from app.video.editing_style_templates import EditingStyleTemplateStore
        style_store = EditingStyleTemplateStore(production.store)
        req_tid = (body.get('style_template_id') or '').strip()
        style_template = style_store.get(req_tid) if req_tid else style_store.ensure_default_laisen()
    if not checked_sequence(shots, draft=draft):
        raise ValueError('需要同批次、同款且依次完整的配货、整理和打包镜头')
    if body.get('use_highlights', True) is not False:
        shots = _apply_understanding_and_style(production, shots, style_template, max_shot_ms)
    if layout_mode == 'laisen_interleaved':
        gsize = int(((style_template or {}).get('structure') or {}).get('interleave_group_size') or 2)
        shots = _apply_interleaved_layout(shots, group_size=gsize)
    style = None if body.get('no_speech_snap') else dict(
        LAISEN_STYLE,
        template_id=(style_template or {}).get('template_id') or LAISEN_STYLE['id'],
        name=(style_template or {}).get('account_name') or LAISEN_STYLE['name'],
        sample_video_count=(style_template or {}).get('sample_video_count', 1),
        learned_video_count=(style_template or {}).get('learned_video_count', 1),
        rhythm=(style_template or {}).get('rhythm') or {},
        patterns=(style_template or {}).get('patterns') or [],
        summary=(style_template or {}).get('summary') or '',
        verified_pick_shots=sum(shot['stage'] == 'pick' for shot in shots),
    )
    quota = len(shots)
    stage_items = {'pick': [s for s in shots if s['stage'] == 'pick'],
                   'fold': [s for s in shots if s['stage'] == 'fold'],
                   'pack': [s for s in shots if s['stage'] == 'pack']}

    stages = []
    for key in ordered_stages:
        items = stage_items.get(key) or []
        if not items:
            stages.append(dict(key=key, name=STAGE_NAME[key], items=[],
                               note='没有识别到该阶段的画面'))
            continue
        stages.append(dict(key=key, name=STAGE_NAME[key], items=[
            dict(asset_id=r['asset_id'], asset_name=r.get('name') or r.get('asset_name') or '',
                 path=r.get('path'), cover=r.get('cover'), preview=r.get('preview'),
                 has_audio=r.get('has_audio'),
                 source_start_ms=r['source_start_ms'], source_end_ms=r['source_end_ms'],
                 shot_ms=r['shot_ms'],
                 outfits=[r['outfit_index']] if r.get('outfit_index') else [],
                 garments=[f"{g['color']}{g['kind']}" for g in r.get('garments') or []
                           if isinstance(g, dict)] + [g for g in r.get('garments') or []
                                                      if isinstance(g, str)],
                 text=(r.get('label') or '')[:220])
            for r in items]))

    matched = sum(1 for o in outfits if o['status'] == 'paired')
    # 输出前剔除配对用的内部字段，保持 JSON 可序列化。
    clean_shots = []
    for shot in shots:
        item = {k: v for k, v in shot.items()
                if k not in ('garments', 'text', 'label') or isinstance(v, (str, int, float, list))}
        item['asset_name'] = shot.get('name') or shot.get('asset_name') or ''
        item['garment_labels'] = [f"{g['color']}{g['kind']}" for g in shot.get('garments') or []
                                  if isinstance(g, dict)]
        clean_shots.append(item)
    return dict(version=VERSION, store_id=store_id,
                store_name=next(s['name'] for s in STORES if s['id'] == store_id),
                category=category, aspect_ratio=aspect, target_ms=target_ms,
                per_stage_cap=per_stage_cap, max_shot_ms=max_shot_ms, quota=quota,
                pick_ms=pick_ms, fold_ms=fold_ms, pack_count=pack_count,
                stages=stages, shots=clean_shots,
                duration_ms=sum(s['duration_ms'] for s in shots),
                total_frames=sum(s['frames'] for s in shots),
                outfit_count=len(outfits), outfits=outfits,
                matched_fold_count=matched, pack_used=len(used_pack),
                shoot_day=day, archive_date=day, editing_style=style, layout_mode=layout_mode,
                bgm_enabled=bgm_enabled, verified_flow=not draft, verification_draft=draft,
                person=('同一拍摄日素材，同一位拍摄者' if day else ''))


def verify_shot(path, frames, width, height, audio=True):
    """Codec, canvas, frame count and audio sync for one rendered shot."""
    data = json.loads(run([binary('ffprobe'), '-v', 'error', '-show_streams', '-show_format',
                           '-of', 'json', str(path)], 180))
    streams = data.get('streams') or []
    video = next((s for s in streams if s['codec_type'] == 'video'), {})
    sound = [s for s in streams if s['codec_type'] == 'audio']
    expect = frames / 30
    if video.get('codec_name') != 'h264' or int(video.get('width') or 0) != width or int(video.get('height') or 0) != height:
        raise ValueError('成片画面规格不符合预期')
    if abs(float(video.get('duration') or 0) - expect) > 0.05 or int(video.get('nb_frames') or 0) != frames:
        raise ValueError('成片帧数与方案不一致')
    if audio and (len(sound) != 1 or abs(float(sound[0].get('duration') or 0) - expect) > 0.12):
        raise ValueError('原声音轨缺失或与画面不同步')


def _decodable_audio_map(source):
    """Return ffmpeg stream specifier (e.g. '0:a:1') for first decodable audio stream, skipping Apple 'apac'."""
    try:
        raw = run([binary('ffprobe'), '-v', 'error', '-select_streams', 'a',
                   '-show_entries', 'stream=codec_name,codec_tag_string', '-of', 'json', str(source)], 30)
        streams = json.loads(raw).get('streams') or []
        for idx, st in enumerate(streams):
            cname = str(st.get('codec_name') or '').strip().lower()
            ctag = str(st.get('codec_tag_string') or '').strip().lower()
            if cname and cname not in ('none', 'apac') and ctag != 'apac':
                return f'0:a:{idx}'
        return None
    except Exception:
        return '0:a:0'


def render_shot(source, info, tone, shot, width, height, target, *, preview=False, pcm=False):
    """One shot: project frame rules, original audio. preview = small and fast; pcm = lossless intermediate for zero-drift concat."""
    seconds = shot['frames'] / 30
    rate = shot.get('playback_rate', 1)
    source_seconds = (shot['source_end_ms'] - shot['source_start_ms']) / 1000
    audio_filter = 'aresample=48000,aformat=channel_layouts=stereo'

    if preview:
        graph = ('%sscale=%d:%d:force_original_aspect_ratio=decrease:flags=fast_bilinear,setsar=1,'
                 'pad=%d:%d:(ow-iw)/2:(oh-ih)/2:color=black,format=yuv420p'
                 % (tone, width, height, width, height))
    else:
        back = ("scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,gblur=sigma=26,"
                "eq=brightness=-0.08" % (width, height, width, height))
        front = "scale=%d:%d:force_original_aspect_ratio=decrease:flags=bicubic,setsar=1" % (width, height)
        graph = ("%ssplit=2[bg][fg];[bg]%s[b];[fg]%s[f];[b][f]overlay=(W-w)/2:(H-h)/2,format=yuv420p"
                 % (tone, back, front))
    args = [binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
            '-ss', '%.3f' % (shot['source_start_ms'] / 1000), '-t', '%.3f' % source_seconds,
            '-i', str(source)]
    audio = _decodable_audio_map(source) if info.get('has_audio') else None
    if audio is None:
        args += ['-f', 'lavfi', '-t', '%.3f' % seconds, '-i', 'anullsrc=r=48000:cl=stereo']
    if rate != 1:
        graph = f'setpts=(PTS-STARTPTS)/{rate},fps=30,tpad=stop=2:stop_mode=clone,' + graph
        if audio:
            audio_filter += f',atempo={max(0.5, rate)}'
    else:
        graph = graph + ',tpad=stop_mode=clone:stop_duration=0.4'
    audio_filter += f',apad=whole_dur={seconds:.6f},atrim=0:{seconds:.6f},asetpts=N/SR/TB'
    args += ['-map', '0:v:0', '-map', audio or '1:a:0', '-vf', graph,
             '-r', '30', '-frames:v', str(shot['frames']),
             '-af', audio_filter]
    if pcm:
        # Uncompressed PCM (1600 exact samples/frame @ 30fps) prevents cumulative ~34ms/shot AAC concat drift!
        if preview:
            args += ['-c:v', 'libx264', '-bf', '0', '-preset', 'ultrafast', '-crf', '30',
                     '-threads', '2', '-pix_fmt', 'yuv420p',
                     '-c:a', 'pcm_s16le', '-ar', '48000', '-ac', '2']
        else:
            args += ['-c:v', 'libx264', '-bf', '0', '-preset', 'veryfast', '-crf', '21',
                     '-threads', '3', '-pix_fmt', 'yuv420p', '-video_track_timescale', '30000',
                     '-c:a', 'pcm_s16le', '-ar', '48000', '-ac', '2']
        args += ['-map_metadata', '-1', '-map_chapters', '-1', str(target)]
    else:
        if preview:
            args += ['-c:v', 'libx264', '-bf', '0', '-preset', 'ultrafast', '-crf', '30',
                     '-threads', '2', '-pix_fmt', 'yuv420p',
                     '-c:a', 'aac', '-b:a', '96k', '-ar', '48000', '-ac', '2']
        else:
            args += ['-c:v', 'libx264', '-bf', '0', '-preset', 'veryfast', '-crf', '21',
                     '-threads', '3', '-pix_fmt', 'yuv420p', '-video_track_timescale', '30000',
                     '-c:a', 'aac', '-b:a', '160k', '-ar', '48000', '-ac', '2']
        args += ['-t', '%.3f' % seconds, '-movflags', '+faststart',
                 '-map_metadata', '-1', '-map_chapters', '-1', str(target)]
    run(args, 1800)


class MaterialIntegration:
    """Plan storage, one whole-plan preview, and one background renderer."""

    def __init__(self, production):
        self.production, self.store = production, production.store
        self.root = production.root / 'material_integration'
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.worker = None
        self.preview_jobs = {}
        self.caption_lock = threading.Lock()
        from app.video.editing_style_templates import EditingStyleTemplateStore
        self.styles = EditingStyleTemplateStore(self.store)
        from app.video.material_integration_cover import MaterialIntegrationCovers
        self.covers = MaterialIntegrationCovers(self)
        from app.video.video_jianying import AsyncJianyingJobs
        self.jianying_jobs = AsyncJianyingJobs(
            self.root / 'jianying_packages',
            self.jianying_package,
            lambda pid, jid: f'/api/material-integration/plans/{pid}/jianying-drafts/{jid}/download',
            thread_name='mi-jianying',
        )
        with self.store.connect(True) as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS material_integration_plans(
                  id TEXT PRIMARY KEY, store_id TEXT NOT NULL, store_name TEXT NOT NULL,
                  version TEXT NOT NULL, body TEXT NOT NULL,
                  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS material_integration_exports(
                  id TEXT PRIMARY KEY, plan_id TEXT NOT NULL, status TEXT NOT NULL,
                  progress INTEGER NOT NULL DEFAULT 0, stage TEXT NOT NULL, error TEXT,
                  output_size INTEGER, body TEXT NOT NULL, created_at TEXT NOT NULL,
                  updated_at TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS material_exports_plan
                  ON material_integration_exports(plan_id,created_at);''')
            db.execute("UPDATE material_integration_exports SET status='interrupted',stage='服务已重启',"
                       "error='渲染中断，请重新生成成片',updated_at=? "
                       "WHERE status IN ('queued','running')", (now(),))

    # ---- plans -----------------------------------------------------------
    def create(self, body):
        return self._save(build(self.production, body))

    def _is_pov_plan(self, plan):
        asset_ids = {shot['asset_id'] for shot in plan['shots']}
        if not asset_ids or any(shot['stage'] not in ('pick', 'fold', 'pack') for shot in plan['shots']):
            return False
        with self.store.connect() as db:
            for asset_id in asset_ids:
                try:
                    asset = self.production.asset(asset_id, db)
                except LookupError:
                    return False
                if (asset['category'] != POV_CATEGORY or asset['store_id'] != plan['store_id']
                        or asset['metadata'].get('perspective') in ('pending', 'third_person')):
                    return False
        return True

    def _require_pov(self, plan):
        if not plan.get('verified_flow') or (plan.get('layout_mode') != 'laisen_interleaved' and not checked_sequence(plan['shots'])) or not self._is_pov_plan(plan):
            raise ValueError(POV_EDIT_ERROR)

    def respeed(self, pid, body):
        speed = float(body['speed'])
        if speed not in (0.5, 0.75, 1, 1.25, 1.5, 2):
            raise ValueError('请选择支持的倍速')
        plan = json.loads(self._row(pid)['body'])
        self._require_pov(plan)
        if speed == plan.get('speed', 1) and all(
                shot.get('edit_speed', plan.get('speed', 1)) == speed for shot in plan['shots']):
            return self.get(pid)
        plan['speed'] = speed
        for shot in plan['shots']:
            shot['edit_speed'] = speed
        return self._save(self._retime(plan))

    def edit(self, pid, body):
        plan = json.loads(self._row(pid)['body'])
        self._require_pov(plan)
        originals = plan['shots']
        edits = body['shots']
        if not isinstance(edits, list) or not 1 <= len(edits) <= 150:
            raise ValueError('剪辑方案须保留 1～150 个镜头')
        shots, used = [], {}
        for edit in edits:
            index = edit['source']
            if type(index) is not int or not 0 <= index < len(originals):
                raise ValueError('镜头不存在，请重新打开方案')
            shot = dict(originals[index])
            lower, upper = int(edit['in_ms']), int(edit['out_ms'])
            speed = float(edit['speed'])
            if speed not in (0.5, 0.75, 1, 1.25, 1.5, 2):
                raise ValueError('请选择支持的镜头倍速')
            if not shot['source_start_ms'] <= lower < upper <= shot['source_end_ms']:
                raise ValueError('截取点超出原镜头区间')
            if upper - lower < 200:
                raise ValueError('每段素材至少保留 0.2 秒')
            ranges = used.setdefault(index, [])
            if any(lower < end and upper > start for start, end in ranges):
                raise ValueError('同一镜头的分段不能重叠')
            ranges.append((lower, upper))
            shot.update(source_start_ms=lower, source_end_ms=upper, edit_speed=speed)
            shots.append(shot)
        if plan.get('layout_mode') != 'laisen_interleaved':
            if [ORDER.index(s['stage']) for s in shots] != sorted(ORDER.index(s['stage']) for s in shots):
                raise ValueError('镜头只能在同一阶段内调整顺序')
            if plan.get('verified_flow') and not checked_sequence(shots):
                raise ValueError('请保留每套衣服的配货、整理和打包，并保持三个阶段的款式顺序一致')
        plan['shots'] = shots
        plan['edited_from'] = pid
        speeds = {shot['edit_speed'] for shot in shots}
        plan['speed'] = speeds.pop() if len(speeds) == 1 else None
        picked = {s.get('outfit_index') for s in shots if s['stage'] == 'pick'}
        folded = {s.get('outfit_index') for s in shots if s['stage'] == 'fold'}
        plan['outfits'] = [o for o in plan.get('outfits', []) if o['index'] in picked | folded]
        plan['outfit_count'] = len(plan['outfits'])
        plan['matched_fold_count'] = sum(o['index'] in picked & folded for o in plan['outfits'])
        return self._save(self._retime(plan))

    @staticmethod
    def _retime(plan):
        cursor = 0
        for shot in plan['shots']:
            source_ms = shot['source_end_ms'] - shot['source_start_ms']
            frames = max(1, round(source_ms * 30 / 1000 / shot['edit_speed']))
            start = round(cursor * 1000 / 30)
            cursor += frames
            end = round(cursor * 1000 / 30)
            shot.update(frames=frames, start_ms=start, end_ms=end, duration_ms=end - start,
                        shot_ms=end - start, playback_rate=source_ms * 30 / 1000 / frames)
        plan.update(total_frames=cursor, duration_ms=round(cursor * 1000 / 30),
                    quota=len(plan['shots']))
        for stage in plan['stages']:
            stage['items'] = [dict(shot, outfits=shot.get('outfits') or
                                   ([shot['outfit_index']] if shot.get('outfit_index') else []))
                              for shot in plan['shots'] if shot['stage'] == stage['key']]
        return plan

    def _save(self, plan):
        pid, stamp = uid(), now()
        with self.store.connect(True) as db:
            db.execute('INSERT INTO material_integration_plans VALUES(?,?,?,?,?,?,?)',
                       (pid, plan['store_id'], plan['store_name'], VERSION, dumps(plan), stamp, stamp))
        self.start_preview(pid)
        return self.get(pid)

    def _row(self, pid):
        with self.store.connect() as db:
            row = db.execute('SELECT * FROM material_integration_plans WHERE id=?', (pid,)).fetchone()
        if row is None:
            raise LookupError('素材整合方案不存在')
        return row

    def get(self, pid):
        row = self._row(pid)
        plan = json.loads(row['body'])
        plan.update(id=row['id'], created_at=row['created_at'], updated_at=row['updated_at'])
        plan['can_edit'] = bool(plan.get('verified_flow') and (plan.get('layout_mode') == 'laisen_interleaved' or checked_sequence(plan['shots'])) and self._is_pov_plan(plan))
        from app.video.video_subtitle_style import FONTS as SUBTITLE_FONTS
        plan['subtitle_style'] = plan.get('subtitle_style') or encoding.subtitle_default()
        plan['subtitle_fonts'] = SUBTITLE_FONTS
        plan['cover_url'] = '/api/material-integration/plans/%s/cover' % pid
        out = self._output(pid)
        plan['output'] = (dict(exists=True, size=out.stat().st_size,
                               url='/api/material-integration/plans/%s/download' % pid)
                          if out.is_file() else dict(exists=False))
        proxy = self._preview_path(pid)
        plan['preview'] = dict(ready=proxy.is_file(), building=pid in self.preview_jobs,
                               url='/api/material-integration/plans/%s/preview' % pid,
                               size=proxy.stat().st_size if proxy.is_file() else 0)
        return plan

    def set_subtitle_style(self, pid, style):
        from app.video.video_subtitle_style import validate as validate_subtitle_style
        clean = validate_subtitle_style(style)
        with self.store.connect(True) as db:
            row = db.execute('SELECT body FROM material_integration_plans WHERE id=?', (pid,)).fetchone()
            if row is None:
                raise LookupError('素材整合方案不存在')
            plan = json.loads(row['body'])
            plan['subtitle_style'] = clean
            db.execute('UPDATE material_integration_plans SET body=?,updated_at=? WHERE id=?',
                       (dumps(plan), now(), pid))
        return self.get(pid)

    def list(self, query):
        page = max(1, int(query.get('page', 1) or 1))
        size = 20
        with self.store.connect() as db:
            total = db.execute('SELECT COUNT(*) FROM material_integration_plans').fetchone()[0]
            rows = db.execute('SELECT * FROM material_integration_plans ORDER BY created_at DESC,id DESC '
                              'LIMIT ? OFFSET ?', (size, (page - 1) * size)).fetchall()
        items = []
        for row in rows:
            plan = json.loads(row['body'])
            items.append(dict(id=row['id'], store_name=row['store_name'], created_at=row['created_at'],
                              stage_count=sum(1 for s in plan['stages'] if s['items']),
                              shot_count=len(plan['shots']), duration_ms=plan['duration_ms'],
                              aspect_ratio=plan['aspect_ratio'], edited=bool(plan.get('edited_from')),
                              outfit_count=plan.get('outfit_count'),
                              matched_fold_count=plan.get('matched_fold_count'),
                              preview_ready=self._preview_path(row['id']).is_file(),
                              stages=[dict(key=s['key'], name=s['name'], count=len(s['items']))
                                      for s in plan['stages']],
                              output=self._output(row['id']).is_file()))
        return dict(items=items, total=total, page=page, total_pages=max(1, (total + size - 1) // size))

    def options(self):
        stores = []
        lib_counts = {}
        with self.store.connect() as db:
            for r in db.execute(
                '''SELECT json_extract(a.metadata,'$.store_id') AS sid, t.shoot_date AS day, t.stage, COUNT(*) AS cnt
                   FROM material_tags t JOIN video_assets a ON a.id=t.asset_id
                   WHERE a.category=? AND t.shoot_date IS NOT NULL AND t.stage IN ('pick','fold','pack')
                   GROUP BY sid, day, t.stage''',
                (POV_CATEGORY,),
            ).fetchall():
                lib_counts.setdefault(r['sid'], {}).setdefault(r['day'], {st: 0 for st in FLOW})[r['stage']] = r['cnt']
        for store in STORES:
            root = archive_root(store['id'])
            archived_map = {}
            for folder in sorted(root.glob('????-??-??'), reverse=True):
                rows = archive_rows(self.production, store['id'], folder.name)
                archived_map[folder.name] = {stage: sum(row['stage'] == stage for row in rows) for stage in FLOW}
            store_lib = lib_counts.get(store['id'], {})
            all_days = sorted(set(archived_map.keys()) | set(store_lib.keys()), reverse=True)
            dates = []
            total_assets = 0
            for d in all_days:
                ac = archived_map.get(d, {st: 0 for st in FLOW})
                lc = store_lib.get(d, {st: 0 for st in FLOW})
                merged = {st: max(ac.get(st, 0), lc.get(st, 0)) for st in FLOW}
                n = sum(merged.values())
                total_assets += n
                dates.append(dict(date=d, assets=n, counts=ac, library_counts=lc, merged_counts=merged))
            stores.append(dict(store, dates=dates, assets=total_assets))
        return dict(stores=stores, categories=[POV_CATEGORY], stages=[dict(s) for s in STAGES], layout_modes=[dict(m) for m in LAYOUT_MODES], style_templates=self.styles.list_templates())

    # ---- whole-plan preview ----------------------------------------------
    def _preview_path(self, pid):
        if len(pid) != 32 or any(c not in '0123456789abcdef' for c in pid):
            raise LookupError('方案不存在')
        return (self.root / (pid + '-preview.mp4')).resolve()

    def preview_file(self, pid):
        self._row(pid)
        path = self._preview_path(pid)
        if not path.is_file():
            raise LookupError('预览正在生成，请稍候再试')
        return path

    def start_preview(self, pid):
        path = self._preview_path(pid)
        if path.is_file() or pid in self.preview_jobs:
            return dict(ready=path.is_file(), building=pid in self.preview_jobs)
        self.preview_jobs[pid] = True
        threading.Thread(target=self._build_preview, args=(pid,),
                         daemon=True, name='material-preview').start()
        return dict(ready=False, building=True)

    def _build_preview(self, pid):
        target = self._preview_path(pid)
        work = self.root / (pid + '-pv')
        work.mkdir(parents=True, exist_ok=True)
        names = []
        try:
            plan = self.get(pid)
            width, height = (540, 960) if plan['aspect_ratio'] == '9:16' else (960, 540)
            tone_cache = {}
            for index, shot in enumerate(plan['shots']):
                name = 'p%04d.mov' % index
                asset = self.production.asset(shot['asset_id'])
                source = self.production.path(asset['path'])
                info = probe(source)
                if shot['asset_id'] not in tone_cache:
                    tone_cache[shot['asset_id']] = encoding.hdr_to_sdr(encoding.source_transfer(source))
                render_shot(source, info, tone_cache[shot['asset_id']], shot, width, height, work / name, preview=True, pcm=True)
                names.append(name)
            manifest = work / 'concat.txt'
            manifest.write_text(''.join(
                "file '%s'\n" % name for name in names), encoding='utf-8')
            out_mov = work / 'preview.mov'
            run([binary('ffmpeg'), '-nostdin', '-v', 'error', '-y', '-f', 'concat', '-safe', '1',
                 '-i', str(manifest), '-map', '0:v:0', '-map', '0:a:0', '-c', 'copy', str(out_mov)], 3600)
            out = work / 'preview.mp4'
            run([binary('ffmpeg'), '-nostdin', '-v', 'error', '-y', '-i', str(out_mov),
                 '-map', '0:v:0', '-map', '0:a:0', '-c:v', 'copy',
                 '-c:a', 'aac', '-b:a', '96k', '-ar', '48000', '-ac', '2',
                 '-movflags', '+faststart', str(out)], 3600)
            verify_shot(out, plan['total_frames'], width, height)
            out.replace(target)
        except Exception:
            target.unlink(missing_ok=True)
        finally:
            for name in names:
                (work / name).unlink(missing_ok=True)
            (work / 'concat.txt').unlink(missing_ok=True)
            (work / 'preview.mov').unlink(missing_ok=True)
            (work / 'preview.mp4').unlink(missing_ok=True)
            try:
                work.rmdir()
            except OSError:
                pass
            self.preview_jobs.pop(pid, None)

    def captions(self, pid):
        from app.video.video_material_captions import Captions

        plan = json.loads(self._row(pid)['body'])
        cache = self.root / (pid + '-captions-v3.json')
        with self.caption_lock:
            if cache.is_file():
                return json.loads(cache.read_text(encoding='utf-8'))
            cues, failures = Captions(self.production, self.production.root).cues(
                plan['shots'], include_transitions=not (plan.get('verified_flow') or plan.get('verification_draft')))
            result = dict(cues=cues, failures=len(failures))
            if not failures:
                temporary = cache.with_suffix('.tmp')
                temporary.write_text(dumps(result), encoding='utf-8')
                temporary.replace(cache)
            return result

    def jianying_package(self, pid, work, name=None, use_preview=False):
        from app.video import video_jianying
        import shutil

        plan = self.get(pid)
        self._require_pov(plan)
        plan['captions'] = self.captions(pid)['cues']
        plan['subtitle_style'] = plan.get('subtitle_style') or encoding.subtitle_default()
        plan['width'], plan['height'] = ((1080, 1920) if plan['aspect_ratio'] == '9:16'
                                         else (1920, 1080))
        paths, sizes, durations = {}, {}, {}
        for shot in plan['shots']:
            aid = shot['asset_id']
            if aid not in paths:
                asset = self.production.asset(aid)
                source = self.production.path(asset['path'])
                prev_rel = asset.get('preview_path') or asset.get('preview')
                if use_preview and prev_rel:
                    try:
                        cand = self.production.path(prev_rel)
                        if cand.is_file():
                            source = cand
                    except Exception:
                        pass
                paths[aid] = source
                info = probe(source)
                sizes[aid] = (info['width'], info['height'])
                durations[aid] = info['duration_ms']
            shot['source_duration_ms'] = durations[aid]
        draft_name = name or f"素材整合-{plan['store_name']}-{pid[:8]}"

        def _build(folder, title):
            built = video_jianying.write_draft(plan, paths, sizes, folder, title)
            try:
                cov_path, _ = self.covers.render(pid, thumb=False)
                if cov_path and cov_path.is_file():
                    shutil.copy2(cov_path, folder / 'draft_cover.jpg')
            except Exception:
                pass
            return built

        return video_jianying.package_draft(work, draft_name, _build, use_preview=use_preview)

    def jianying(self, pid, work):
        archive, _ = self.jianying_package(pid, work)
        return archive

    # ---- export ----------------------------------------------------------
    def start_export(self, pid):
        self._require_pov(json.loads(self._row(pid)['body']))
        with self.store.connect(True) as db:
            existing = db.execute("SELECT id FROM material_integration_exports "
                                  "WHERE plan_id=? AND status IN ('queued','running')", (pid,)).fetchone()
            if existing:
                return self.export(existing['id'])
            jid, stamp = uid(), now()
            db.execute('INSERT INTO material_integration_exports VALUES(?,?,?,?,?,?,?,?,?,?)',
                       (jid, pid, 'queued', 0, '等待渲染', None, None, dumps({}), stamp, stamp))
        self._wake()
        return self.export(jid)

    def export(self, jid):
        with self.store.connect() as db:
            row = db.execute('SELECT * FROM material_integration_exports WHERE id=?', (jid,)).fetchone()
        if row is None:
            raise LookupError('渲染任务不存在')
        item = dict(row)
        item.pop('body', None)
        if item['status'] == 'done':
            path = self._output(item['plan_id'])
            if path.is_file():
                item['download_url'] = '/api/material-integration/plans/%s/download' % item['plan_id']
            else:
                item.update(status='missing', error='成片文件缺失，请重新渲染')
        return item

    def exports(self, pid):
        with self.store.connect() as db:
            rows = db.execute('SELECT id FROM material_integration_exports WHERE plan_id=? '
                              'ORDER BY created_at DESC,id DESC LIMIT 20', (pid,)).fetchall()
        return dict(items=[self.export(r['id']) for r in rows])

    def _output(self, pid):
        if len(pid) != 32 or any(c not in '0123456789abcdef' for c in pid):
            raise LookupError('方案不存在')
        path = (self.root / (pid + '.mp4')).resolve()
        if not path.is_relative_to(self.root.resolve()):
            raise LookupError('成片路径无效')
        return path

    def download(self, pid):
        plan = self.get(pid)
        if not plan['output']['exists']:
            raise ValueError('成片尚未生成')
        return self._output(pid)

    def delete(self, pid):
        output = self._output(pid)
        with self.lock:
            pjob = self.preview_jobs.get(pid)
            if pjob and pjob.get('status') in ('queued', 'running'):
                raise ValueError('该方案正在生成预览，请完成后再删除')
            with self.store.connect(True) as db:
                row = db.execute('SELECT id FROM material_integration_plans WHERE id=?', (pid,)).fetchone()
                if not row:
                    raise LookupError('方案不存在')
                busy = db.execute(
                    "SELECT id FROM material_integration_exports WHERE plan_id=? AND status IN ('queued','running') LIMIT 1",
                    (pid,),
                ).fetchone()
                if busy:
                    raise ValueError('该方案正在渲染成片，请完成后再删除')
                jids = [r['id'] for r in db.execute(
                    'SELECT id FROM material_integration_exports WHERE plan_id=?', (pid,)
                ).fetchall()]
                db.execute('DELETE FROM material_integration_exports WHERE plan_id=?', (pid,))
                db.execute('DELETE FROM material_integration_plans WHERE id=?', (pid,))
            self.preview_jobs.pop(pid, None)
        try:
            self.covers.delete_for_plan(pid)
        except Exception:
            pass
        import shutil
        for path in [output, self.root / (pid + '-preview.mp4'), self.root / (pid + '-preview.part.mp4'),
                     *self.root.glob(pid + '-captions*.json')]:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        for jid in jids:
            work = self.root / (jid + '-work')
            if work.is_dir():
                shutil.rmtree(work, ignore_errors=True)
        return dict(ok=True, id=pid)

    def _update(self, jid, status, progress, stage, error=None, size=None):
        with self.store.connect(True) as db:
            db.execute('UPDATE material_integration_exports SET status=?,progress=?,stage=?,error=?,'
                       'output_size=?,updated_at=? WHERE id=?',
                       (status, progress, stage, error, size, now(), jid))

    def _wake(self):
        with self.lock:
            if self.worker is None or not self.worker.is_alive():
                self.worker = threading.Thread(target=self._work, daemon=True,
                                               name='material-integration')
                self.worker.start()

    def _work(self):
        while True:
            with self.lock:
                with self.store.connect() as db:
                    job = db.execute("SELECT * FROM material_integration_exports WHERE status='queued' "
                                     "ORDER BY created_at,id LIMIT 1").fetchone()
                if job is None:
                    self.worker = None
                    return
            jid = job['id']
            try:
                self._update(jid, 'running', 1, '检查源素材')
                self._render(jid, job['plan_id'], self.get(job['plan_id']))
            except Exception as exc:
                self._update(jid, 'failed', 0, '渲染失败', str(exc)[-1500:])

    def _caption(self, jid, output, plan, work, width, height):
        """Burn opening cover (same ghost-free curtain reveal as video creation) and editorial subtitles."""
        from app.video.video_captions import ass
        from app.shared.subtitle_fonts import subtitle_filter
        total = int(plan['total_frames'])
        self._update(jid, 'running', 96, '准备首帧封面与原声字幕')
        cues, failures = [], 0
        try:
            result = self.captions(plan['id'])
            cues, failures = result['cues'], result['failures']
        except Exception:
            cues, failures = [], 0

        cover_img = None
        try:
            cover_src = self.covers.render_for_canvas(plan['id'], width, height)
            if cover_src and cover_src.is_file():
                cover_img = work / 'cover.jpg'
                cover_img.write_bytes(cover_src.read_bytes())
        except Exception:
            cover_img = None

        if not cues and cover_img is None:
            return None, 0, failures, False

        def _cover_overlay_graph(base_label):
            # 0.10s (3帧) 利落直切进正文，保留首帧封面且不遮挡开头动作与人声
            return (
                f"[1:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},setsar=1,format=yuv420p[cov];"
                f"[{base_label}][cov]overlay=0:0:enable='lt(n,3)',format=yuv420p[vout]"
            )

        captioned = work / 'captioned.mp4'
        style = plan.get('subtitle_style') or encoding.subtitle_default()
        if cues:
            (work / 'captions.ass').write_text(ass(cues, style, width, height), encoding='utf-8')
            self._update(jid, 'running', 98, '烧录首帧封面与原生字幕' if cover_img else '烧录原生字幕')
            if cover_img is not None:
                fgraph = f'[0:v]{subtitle_filter()}[sub];' + _cover_overlay_graph('sub')
                run([binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
                     '-i', output.name, '-i', cover_img.name,
                     '-filter_complex', fgraph, '-map', '[vout]', '-map', '0:a:0',
                     '-c:a', 'copy', '-r', '30', '-frames:v', str(total),
                     '-c:v', 'libx264', '-bf', '0', '-preset', 'veryfast', '-crf', '21',
                     '-video_track_timescale', '30000', '-movflags', '+faststart', str(captioned)],
                    7200, cwd=str(work))
            else:
                run([binary('ffmpeg'), '-nostdin', '-v', 'error', '-y', '-i', output.name,
                     '-map', '0:v:0', '-map', '0:a:0', '-vf', subtitle_filter(), '-c:a', 'copy',
                     '-frames:v', str(total), '-c:v', 'libx264', '-bf', '0',
                     '-preset', 'veryfast', '-crf', '21', '-video_track_timescale', '30000',
                     '-movflags', '+faststart', str(captioned)],
                    7200, cwd=str(work))
        else:
            self._update(jid, 'running', 98, '写入首帧封面')
            fgraph = _cover_overlay_graph('0:v')
            run([binary('ffmpeg'), '-nostdin', '-v', 'error', '-y',
                 '-i', output.name, '-i', cover_img.name,
                 '-filter_complex', fgraph, '-map', '[vout]', '-map', '0:a:0',
                 '-c:a', 'copy', '-r', '30', '-frames:v', str(total),
                 '-c:v', 'libx264', '-bf', '0', '-preset', 'veryfast', '-crf', '21',
                 '-video_track_timescale', '30000', '-movflags', '+faststart', str(captioned)],
                7200, cwd=str(work))
        verify_shot(captioned, total, width, height)
        return captioned, len(cues), failures, cover_img is not None

    def _render(self, jid, pid, plan):
        width, height = (1080, 1920) if plan['aspect_ratio'] == '9:16' else (1920, 1080)
        sources = {}
        for shot in plan['shots']:
            if shot['asset_id'] not in sources:
                asset = self.production.asset(shot['asset_id'])
                path = self.production.path(asset['path'])
                sources[shot['asset_id']] = (path, probe(path),
                                             encoding.hdr_to_sdr(encoding.source_transfer(path)))
            if shot['source_end_ms'] > sources[shot['asset_id']][1]['duration_ms'] + 40:
                raise ValueError('%s 的截取区间超出素材时长' % shot['asset_name'])
        work = self.root / (jid + '-work')
        work.mkdir(parents=True, exist_ok=True)
        names, done, total = [], 0, plan['total_frames']
        try:
            for index, shot in enumerate(plan['shots']):
                name = 'shot-%06d.mov' % index
                names.append(name)
                source, info, tone = sources[shot['asset_id']]
                self._update(jid, 'running', min(92, 2 + done * 90 // max(1, total)),
                             '渲染片段 %d/%d · %s' % (index + 1, len(plan['shots']),
                                                     STAGE_NAME.get(shot['stage'], '')))
                render_shot(source, info, tone, shot, width, height, work / name, pcm=True)
                verify_shot(work / name, shot['frames'], width, height)
                done += shot['frames']
            self._update(jid, 'running', 95, '帧级零漂移拼接原声成片')
            manifest = work / 'concat.txt'
            manifest.write_text(''.join("file '%s'\n" % name for name in names), encoding='utf-8')
            output_mov = work / 'output.mov'
            run([binary('ffmpeg'), '-nostdin', '-v', 'error', '-y', '-f', 'concat', '-safe', '1',
                 '-i', str(manifest), '-map', '0:v:0', '-map', '0:a:0', '-c', 'copy', str(output_mov)], 7200)
            verify_shot(output_mov, plan['total_frames'], width, height)
            output = output_mov
            # 轻背景音乐：保留素材现场原声，在原声下方轻混柔和店铺 BGM（人声说话自动轻压）
            bgm_mixed = False
            if plan.get('bgm_enabled', True) is not False:
                from app.video import video_narration as voice
                music = voice.background_track(self.root.parent / 'bgm')
                if music:
                    self._update(jid, 'running', 96, '混入轻背景音乐（保留现场原声）')
                    mixed = work / 'mixed_bgm.mp4'
                    exact_s = plan['total_frames'] / 30
                    seconds = '%.6f' % exact_s
                    music_inputs, bed = voice.music_bed(music, round(exact_s * 1000), 1)
                    voice_chain = f'[0:a]loudnorm=I=-16:TP=-1.5:LRA=11,aresample={voice.SAMPLE_RATE},aformat=channel_layouts=stereo,asetpts=N/SR/TB'
                    duck = 'sidechaincompress=threshold=0.05:ratio=2.4:attack=25:release=320:knee=4'
                    graph = f'{bed};{voice_chain},asplit=2[v][key];[m]volume=-6dB[mlow];[mlow][key]{duck}[duck];[v][duck]amix=inputs=2:normalize=0,alimiter=limit=0.95,atrim=0:{seconds},asetpts=N/SR/TB[a]'
                    run([binary('ffmpeg'), '-nostdin', '-v', 'error', '-y', '-i', str(output), *music_inputs,
                         '-filter_complex', graph, '-map', '0:v:0', '-map', '[a]',
                         '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k', '-ar', str(voice.SAMPLE_RATE),
                         '-ac', '2', '-movflags', '+faststart', str(mixed)], 7200)
                    verify_shot(mixed, plan['total_frames'], width, height)
                    output = mixed
                    bgm_mixed = True
            if not bgm_mixed:
                encoded = work / 'output.mp4'
                run([binary('ffmpeg'), '-nostdin', '-v', 'error', '-y', '-i', str(output),
                     '-map', '0:v:0', '-map', '0:a:0', '-c:v', 'copy',
                     '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-ac', '2',
                     '-movflags', '+faststart', str(encoded)], 7200)
                verify_shot(encoded, plan['total_frames'], width, height)
                output = encoded
            # 首帧封面 + 原生字幕：与视频创作同款无重影封面揭幕 + 短句杂志风字幕。
            captioned, cue_count, failures, has_cover = self._caption(jid, output, plan, work,
                                                                      width, height)
            if captioned is not None:
                output = captioned
            output.replace(self._output(pid))
            cover_tag = '带首帧封面' if has_cover else ''
            bgm_tag = '（含轻 BGM）' if bgm_mixed else ''
            note = ('已生成%s原声成片%s · %d 段镜头 · %.1f 秒 · %d 条原生字幕'
                    % (cover_tag, bgm_tag, len(plan['shots']), plan['duration_ms'] / 1000, cue_count))
            if failures:
                note += ('（%d 段无口播）' % failures)
            self._update(jid, 'done', 100, note, size=self._output(pid).stat().st_size)
        finally:
            for name in names:
                (work / name).unlink(missing_ok=True)
            for extra_name in ('concat.txt', 'output.mov', 'output.mp4', 'mixed_bgm.mp4', 'cover.jpg', 'captions.ass', 'captioned.mp4'):
                (work / extra_name).unlink(missing_ok=True)
            try:
                work.rmdir()
            except OSError:
                pass
