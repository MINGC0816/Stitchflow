"""Product-video sequence rules, modelled on the reference product video.

正式规则（2026-12-05，参考 material/17de3faf2e31cda3dc62ee5e14cb4bd8.mp4）：
  开头  顾客交流/试穿，或店内空间画面（店铺空镜）。
  中段  按衣物分组；同一件衣物依次出现：拉拽/提起展开 -> 熨烫（有则用）-> 折叠。
        同一源视频中连续拍下单件衣物“展开后折叠”的一个片段，也可单独构成一组。
  结尾  扫码核对已叠好的衣物（有则用）-> 打包装袋 -> 顾客提袋离店（始终最后一镜）。
  素材范围  资产标签含「成片素材」时，衣物、扫码与打包阶段只用带该标签的成套素材；
        开头与离店仍可使用本店其它素材。

The copy-led planning call still runs and its chosen clips are preferred, but
the playback order is decided here, deterministically, from offline knowledge.
Existing duplicate rules (content groups, conflicts, source overlap) stay in force.
"""
import re
from itertools import combinations, product

from app.production.production_visual_layout import for_use
from app.video.video_fast_matching import VERSION, candidate_option, source_ranges, validate_timeline
from app.video.video_garment_sequence import action

RULE_VERSION = 'product-sequence-4'
SET_TAG = '成片素材'

STAGES = ('opening', 'pull', 'iron', 'fold', 'pull_care', 'checkout', 'pack', 'leave')
PRODUCT_STAGES = ('pull', 'iron', 'fold', 'pull_care', 'checkout', 'pack')
PHASE_OF = dict(opening='opening', pull='main', iron='main', fold='main', pull_care='main', checkout='closing', pack='closing', leave='closing')
LABEL = dict(opening='开头：交流或店内空间', pull='衣物：拉拽展开', iron='衣物：熨烫', fold='衣物：折叠',
             pull_care='衣物：展开后折叠', checkout='结尾：扫码核对', pack='结尾：打包装袋', leave='结尾：顾客提袋离店')
# Screen time per stage, close to the reference's pacing.
# Screen time per stage (2026-12-05 tightened edit): pulls 2 s at 2x; folding and
# packing show only their first and last moments (2 x 2.5 s); ironing and the
# tag scan keep their 2 x 3 s cuts.
NATURAL = dict(opening=3000, pull=2000, iron=6000, fold=5000, pull_care=5000, checkout=6000, pack=5000, leave=4000)
# Stages shown only by their start and their finished state.
ENDS_ONLY = ('fold', 'pull_care', 'pack')
# Stages whose length never changes when the timeline is fitted.
FIXED = ('pull',)
# The opening only sets the scene: it never grows beyond this.
OPENING_MAX = 3500
# Longer stages are cut into several beats that jump forward through the action.
MAX_SHOT = 3200
MIN_BEAT = 1500
MINIMUM = 2500
# Only shots where a garment is pulled or moved to show it off play faster (1.2x);
# every other shot stays at 1x.
PULL_RATE = 2.0

GARMENT = '衣|裤|裙|外套|开衫|马甲|毛衣|针织|衬衫|夹克|大衣'
BAG = '购物袋|手提袋|提袋|双袋|托特包|大包|浅黄色袋|包装袋|服装袋|软袋'
MULTI = '依次|三件|几件|多件|两件|六组|五件|四组|分别|集中摆齐|分区'
FOLD = '折叠|对折|横折|折合|折好|折成|折起|折回|折短|折向|收折|叠齐|叠好|翻折|折齐'
IRON = '蒸汽|喷头|熨烫|挂烫'


def multi(text):
    """Several garments handled in one shot; "next to the other two" is background."""
    text = re.sub('另[两三几]件[^，。；]{0,8}|与另[^，。；]{0,10}|旁边[^，。；]{0,10}', '', text)
    # "依次" over parts of one garment (sleeves, front panels) is not several garments.
    text = re.sub('(两只长袖|两只袖子|长袖|袖子|衣袖|前襟|两侧|裤腿|纽扣)依次|依次(翻开|展开|折起|收起|扣合)?(前襟|两侧|长袖|袖子|纽扣)', '', text)
    return bool(re.search(MULTI, text))


class SequenceUnavailable(RuntimeError):
    """The footage cannot satisfy the product sequence; the caller falls back."""


def stage(clip):
    """Classify one offline clip by its visible action; None when it has no role."""
    text = clip.get('visual_content', '') or ''
    folder = clip.get('source_directory', '') or ''
    if re.search('扫码|扫描.{0,8}(条码|吊牌)|条码', text):
        return 'checkout'
    if '顾客出门' in folder or (re.search(BAG, text) and re.search('玻璃门|店门|街边|走出|离店|离开|迈过|跨过|走向', text)):
        return 'leave'
    if re.search(BAG, text) and re.search('装入|装进|送入|推入|放入|收进|封口|封合|扣合|撑开|拉开|袋口|袋中|袋内|理顺|提带', text):
        return 'pack'
    if re.search('空镜', folder):
        return 'opening'
    if not re.search(GARMENT, text):
        return None
    if re.search(IRON, text):
        return 'iron' if not multi(text) else None
    act = action(clip)
    # Background stacks ("叠放在…") are not the folding action itself.
    active = re.sub('叠放在|叠放着|叠放的|折叠衣物|折叠织物|牛仔裤叠旁', '', text)
    if act in ('fold', 'display_fold') or re.search(FOLD, active):
        if multi(text):
            return None
        pulled = re.search('提起|提展|拉开|展开|拉齐|提腰|翻面|铺开|抚平|撑开', text)
        return 'pull_care' if pulled else 'fold'
    if re.search('提住|提起|提.{0,4}衣架|衣架挂钩|上移|上提|提近|拉开|拉齐|拉展|拖|展开|铺开|翻开|翻面', text):
        return 'pull' if not multi(text) else None
    return None


def empty_store_opening(clip):
    """Only unoccupied store scenery belongs in the automatic opening."""
    text = clip.get('visual_content', '')
    if re.search('顾客|人物|女子|女士|男子|店员|工作人员|操作者|展示者|试穿|试衣|双手|伸手|手部|手持|交流|交谈|背影|路人', text):
        return False
    folder = clip.get('source_directory', '')
    return bool(text and ('空镜' in folder or re.search(
        '店内空间|门店环境|服装店内|店铺空间|衣架.{0,30}绿植|绿植.{0,30}衣架|橱窗|陈列区|吊灯', text)))


def opening_kind(clip):
    """Conversation and fitting first, then the store interior."""
    text = clip.get('visual_content', '') or ''
    if re.search('交流|交谈|整理试穿者|试穿|试衣|落地镜', text) and re.search('女子|顾客|试穿者', text):
        return 0
    if re.search('女子|顾客|多名|两名', text):
        return 1
    return 2


KINDS = [('针织上衣', 'knit'), ('针织衫', 'knit'), ('毛衣', 'knit'), ('开衫', 'cardigan'), ('外套', 'outer'), ('夹克', 'outer'),
         ('大衣', 'outer'), ('马甲', 'vest'), ('衬衫', 'shirt'), ('上衣', 'top'), ('裤', 'pants'), ('裙', 'skirt')]
RELATED = {frozenset(('cardigan', 'outer')), frozenset(('cardigan', 'knit')), frozenset(('knit', 'top')), frozenset(('vest', 'outer'))}
COLOR_CHARS = '黑白灰棕褐米杏驼蓝绿红粉紫黄咖'
DETAILS = ('V领', '圆领', '翻领', '立领', '纽扣', '排扣', '贴袋', '亮片', '长绒', '绒毛', '毛绒', '拉链', '腰带', '牛仔', '水洗', '罗纹', '粗织', '花形扣', '蕾丝', '皮草', '羊羔')


def garments(clip):
    """Each garment phrase: (kind, colours, details), so outfits stay separable."""
    text = re.sub('穿[^，。；]{0,16}?的(工作人员|操作者|展示者|女子)|黑色长袖(工作人员|操作者|展示者)|黑袖|白色腕表|浅色腕表|灰纹|白色台面|白色灰纹|大理石纹', '', clip.get('visual_content', '') or '')
    pattern = '|'.join(k for k, _ in KINDS)
    result = []
    for m in re.finditer('([一-鿿A-Z]{0,12}?)(' + pattern + ')', text):
        prefix = m.group(1)[-8:]
        colors = {ch for ch in COLOR_CHARS if ch in prefix}
        if not colors:
            continue
        kind = dict(KINDS)[m.group(2)]
        window = text[max(0, m.start()):m.end() + 24]
        result.append((kind, colors, {d for d in DETAILS if d in window}))
    return result


def garment_match(pull, care):
    """Same garment across two clips: same (or related) kind and a shared colour."""
    if pull['clip_id'] == care['clip_id']:
        return 0
    if pull['asset_id'] == care['asset_id'] and care['start_ms'] < pull['end_ms']:
        return 0
    # Only each clip's main (first described) garment: an outfit's jeans do
    # not make the jeans' fold a follow-up of the cardigan being lifted.
    best = 0
    for kind_a, colors_a, details_a in garments(pull)[:1]:
        for kind_b, colors_b, details_b in garments(care)[:1]:
            shared = colors_a & colors_b
            if not shared:
                continue
            if kind_a == kind_b:
                score = 60 + 10 * len(shared) + 5 * len(details_a & details_b)
            elif frozenset((kind_a, kind_b)) in RELATED and len(details_a & details_b) >= 2:
                score = 55 + 10 * len(shared) + 5 * len(details_a & details_b)
            else:
                continue
            if pull['asset_id'] == care['asset_id']:
                score += 30
            best = max(best, score)
    return best


def pull_strength(clip):
    """A visible pull, drag or lift beats incidental straightening."""
    text = clip.get('visual_content', '') or ''
    found = re.search('提起|提住|提.{0,4}衣架|上移|上提|拖|拽|拉开|展开|铺开|提近', text)
    if not found:
        return 1
    # The pull opens the shot rather than following other hand work.
    return 3 if found.start() <= 30 else 2


def span_of(clip, length, align):
    """A source range of `length` inside the clip, at its start or end."""
    lo, hi = max(source_ranges(dict(clip, selected_use_id=None, matched_uses=[]), {}), key=lambda s: s[1] - s[0])
    length = min(length, hi - lo)
    return (lo, lo + length) if align == 'start' else (hi - length, hi)


def capacity(clip):
    return max((b - a for a, b in source_ranges(dict(clip, selected_use_id=None, matched_uses=[]), {})), default=0)


def screen_capacity(clip, kind):
    """Screen time a clip can fill; pull shots consume source at PULL_RATE."""
    room = capacity(clip)
    return int(room / PULL_RATE) if kind == 'pull' else room


class Ledger:
    """Tracks content groups, conflicts and used source ranges like validate_timeline."""

    def __init__(self):
        self.groups = set(); self.blocked = set(); self.keys = set(); self.assets = {}

    def free(self, c, *others):
        if c['visual_group_id'] in self.groups or c['visual_key'] in self.blocked:
            return False
        if any(k in self.keys for k in c.get('visual_conflicts', [])):
            return False
        if any(not compatible(c, o) for o in others):
            return False
        return not any(c['start_ms'] < y and x < c['end_ms'] for x, y in self.assets.get(c['asset_id'], []))

    def take(self, c):
        self.groups.add(c['visual_group_id']); self.blocked.update(c.get('visual_conflicts', []))
        self.keys.add(c['visual_key']); self.assets.setdefault(c['asset_id'], []).append((c['start_ms'], c['end_ms']))


def compatible(a, b):
    """Two clips may share one timeline (distinct content, no source overlap)."""
    if a['visual_group_id'] == b['visual_group_id']:
        return False
    if a['visual_key'] in b.get('visual_conflicts', []) or b['visual_key'] in a.get('visual_conflicts', []):
        return False
    return a['asset_id'] != b['asset_id'] or a['end_ms'] <= b['start_ms'] or b['end_ms'] <= a['start_ms']


GARMENT_TAG = re.compile(r'^衣物(\d+)[:：](.+)$')


def garment_tags(clip):
    """Explicit garment grouping from asset tags such as 衣物1:米杏开衫 (order, name)."""
    result = []
    for tag in clip.get('asset_tags') or []:
        m = GARMENT_TAG.match(str(tag).strip())
        if m:
            result.append((int(m.group(1)), m.group(2).strip()))
    return result


def kinship(a, b):
    """Same-garment likelihood inside an explicit group (colour words may differ)."""
    best = 0
    for kind_a, colors_a, details_a in garments(a)[:1]:
        for kind_b, colors_b, details_b in garments(b)[:1]:
            if kind_a == kind_b:
                score = 3
            elif frozenset((kind_a, kind_b)) in RELATED:
                score = 2
            else:
                continue
            best = max(best, score + len(colors_a & colors_b) + len(details_a & details_b))
    return best


def in_set(clip):
    return SET_TAG in (clip.get('asset_tags') or [])


def plan(catalog, duration, preferred=()):
    """Choose the ordered clips and their screen lengths; raises SequenceUnavailable."""
    rank = {cid: n for n, cid in enumerate(preferred)}
    rows = [for_use(c, content=True) for c in catalog]
    scoped = any(in_set(c) for c in rows)
    by_stage = {s: [] for s in STAGES}
    for c in rows:
        s = stage(c)
        if not s or capacity(c) < 1500:
            continue
        if scoped and s in PRODUCT_STAGES and not in_set(c):
            continue
        by_stage[s].append(c)

    def order(c):
        return (rank.get(c['clip_id'], len(rank)), c.get('recent_asset_usage', 0) + c.get('recent_content_usage', 0), c['clip_id'])

    ledger = Ledger()
    if not by_stage['leave'] and not by_stage['pack']:
        raise SequenceUnavailable('没有打包或顾客离店画面')
    if not by_stage['opening']:
        raise SequenceUnavailable('没有交流或店内空间画面')

    def first(pool, key):
        chosen = next((c for c in sorted(pool, key=key) if ledger.free(c)), None)
        if chosen:
            ledger.take(chosen)
        return chosen

    # Opening: one short conversation/fitting (or interior) shot that sets the scene.
    start = []
    for c in sorted(by_stage['opening'], key=lambda c: (opening_kind(c), capacity(c) < NATURAL['opening'], order(c))):
        if ledger.free(c):
            ledger.take(c); start.append([c, min(capacity(c), NATURAL['opening']), 'opening']); break

    # Middle: per garment, pull -> fold (if any) -> iron (if any).
    groups = []; seen_garments = []
    folds = by_stage['fold'] + by_stage['pull_care']

    def strongest(pool):
        return sorted(pool, key=lambda c: (-pull_strength(c), order(c)[0], abs(capacity(c) - 6000), order(c)[1:]))

    explicit = {}
    for c in by_stage['pull'] + folds + by_stage['iron']:
        for key in garment_tags(c):
            explicit.setdefault(key, []).append(c)
    if explicit:
        # The user chose the garments: exactly these, in tag order.
        for key in sorted(explicit):
            pool = explicit[key]; ids = {c['clip_id'] for c in pool}
            pull = next((c for c in strongest([c for c in by_stage['pull'] if c['clip_id'] in ids]) if ledger.free(c)), None)
            if pull is None:
                single = next((c for c in folds if c['clip_id'] in ids and stage(c) == 'pull_care' and ledger.free(c)), None)
                if single:
                    ledger.take(single); groups.append([(single, 'pull_care')])
                continue

            def pick(candidates, *taken):
                ranked = sorted(candidates, key=lambda f: (-kinship(pull, f), order(f)))
                return next((f for f in ranked if f['clip_id'] in ids and ledger.free(f, pull, *taken)), None)
            fold = pick(folds)
            iron = pick(by_stage['iron'], *([fold] if fold else []))
            if not fold and not iron:
                continue
            group = [(pull, 'pull')] + ([(fold, 'fold')] if fold else []) + ([(iron, 'iron')] if iron else [])
            for c, _ in group:
                ledger.take(c)
            groups.append(group)
    else:
        def repeated(c):
            return any(garment_match(c, g) > 0 or garment_match(g, c) > 0 for g in seen_garments)

        def follow(p, pool, *taken):
            options = sorted(((garment_match(p, f), f) for f in pool), key=lambda x: (-x[0], order(x[1])))
            return next((f for score, f in options if score > 0 and ledger.free(f, p, *taken)), None)

        for p in strongest(by_stage['pull']):
            if not ledger.free(p) or repeated(p):
                continue
            fold = follow(p, folds)
            iron = follow(p, by_stage['iron'], *([fold] if fold else []))
            if not iron and not fold:
                continue
            group = [(p, 'pull')] + ([(fold, 'fold')] if fold else []) + ([(iron, 'iron')] if iron else [])
            for c, _ in group:
                ledger.take(c)
            groups.append(group); seen_garments.append(p)
        for c in sorted(by_stage['pull_care'], key=order):
            if ledger.free(c) and not repeated(c):
                ledger.take(c); groups.append([(c, 'pull_care')]); seen_garments.append(c)
        # Fuller garment stories first (pull+fold+iron), then model preference.
        groups.sort(key=lambda g: (-len(g), min(order(c)[0] for c, _ in g)))
    if not groups:
        raise SequenceUnavailable('没有可配对的衣物拉拽与折叠/熨烫画面')

    # Ending: scan the folded haul, pack it, the customer leaves last. Scan and
    # packing prefer footage of the garments featured above, for continuity.
    featured = [c for g in groups for c, _ in g]

    def shows_featured(c):
        return max((kinship(f, c) for f in featured), default=0)

    ending = []
    for name, key in (('checkout', lambda c: (-shows_featured(c), order(c)[0], -min(capacity(c), NATURAL['checkout']), order(c)[1:])),
                      ('pack', lambda c: (-shows_featured(c), order(c)[0], -min(capacity(c), NATURAL['pack']), order(c)[1:])),
                      # The final shot must hold its full length; model preference second.
                      ('leave', lambda c: (-min(capacity(c), NATURAL['leave']), order(c)))):
        chosen = first(by_stage[name], key)
        if chosen:
            ending.append([chosen, min(capacity(chosen), NATURAL[name]), name])

    budget = duration - sum(x[1] for x in start) - sum(x[1] for x in ending)
    middle = []
    for g in groups:
        # Leave room: a new garment needs at least two readable shots.
        if sum(x[1] for x in middle) + MINIMUM * len(g) > budget and middle:
            break
        for c, kind in g:
            middle.append([c, min(screen_capacity(c, kind), NATURAL[kind]), kind])
    fit(middle, budget, [ending])
    return start + middle + ending


STRICT_RULE_VERSION = 'same-outfit-1'
OUTFIT_ROLES = ('pull', 'fold', 'iron')


def reviewed_rows(catalog):
    rows = [for_use(c, content=True) for c in catalog]
    for c in rows:
        if c.get('sequence_role') not in OUTFIT_ROLES or not c.get('outfit_id'):
            continue
        # Consecutive reviewed actions may look alike while showing different,
        # non-overlapping portions of the same continuous source.
        adjacent = {other['visual_key'] for other in rows
                    if other.get('outfit_id') == c['outfit_id']
                    and other.get('sequence_role') in OUTFIT_ROLES
                    and other['sequence_role'] != c['sequence_role']
                    and other['asset_id'] == c['asset_id']
                    and (other['end_ms'] <= c['start_ms'] or c['end_ms'] <= other['start_ms'])}
        c['visual_conflicts'] = [key for key in c.get('visual_conflicts', []) if key not in adjacent]
        c['visual_group_id'] = 'outfit:' + c['outfit_id'] + ':' + c['sequence_role']
    return rows


# Labels describe the outfit's suitability for a scene.
# Specific audience names also serve as optional exact labels on reviewed outfits.
OCCUPATION_PROFILES = (
    ('自媒体创业', r'自媒体|内容创作者|短视频博主|直播博主', ('出镜', '质感', '易搭配')),
    ('中学老师', r'中学(?:老师|教师)|初中(?:老师|教师)', ('教师', '日常教学', '得体休闲', '活动方便')),
    ('医美老板', r'医美(?:老板|负责人|主理人)|医美机构创始人', ('见客户', '质感', '利落')),
    ('行业导师', r'行业导师|职业导师|培训导师', ('授课分享', '得体休闲', '利落', '质感')),
    ('小学老师', r'小学(?:老师|教师)|小学班主任', ('教师', '日常教学', '得体休闲', '活动方便')),
    ('体制内中层', r'体制内中层|机关中层|事业单位中层', ('体制内办公', '低调', '利落', '低饱和')),
    ('税务管理', r'税务管理|税务干部|税务人员|税务岗', ('体制内办公', '正式办公', '低调', '利落')),
    ('上班族', r'(?<!体制内)(?<!体制内 )(?<!国企)(?<!国企 )上班族|普通职员', ('通勤', '易搭配', '利落')),
    ('律师', r'律师|律所|法律顾问', ('正式办公', '通勤', '利落', '质感')),
    ('连锁饭店老板', r'连锁(?:饭店|餐饮|餐厅)(?:老板|负责人|主理人)', ('门店巡查', '活动方便', '易搭配')),
    ('空间规划师', r'空间规划师|空间设计师', ('现场勘察', '活动方便', '利落')),
    ('空间灯光师', r'空间灯光师|灯光设计师|照明设计师', ('现场调试', '活动方便', '低饱和')),
    ('国企', r'国企|国有企业|央企', ('国企办公', '体制内办公', '通勤', '低调', '利落')),
    ('高中老师', r'高中(?:老师|教师)|高中班主任', ('教师', '日常教学', '得体休闲', '活动方便')),
    ('二胎宝妈', r'二胎宝妈|二胎妈妈|二孩妈妈|两个孩子的妈妈', ('带娃出行', '接送孩子', '活动方便', '易搭配')),
    ('大学老师', r'大学(?:老师|教师|讲师)|高校(?:老师|教师|讲师)', ('教师', '日常教学', '授课分享', '得体休闲')),
    ('大学教授', r'大学教授|高校教授|大学副教授|高校副教授', ('教师', '授课分享', '低调', '质感')),
    ('GAP职业过渡', r'(?<![A-Za-z])(?i:gap)(?![A-Za-z])|职业空档|职业过渡|求职过渡', ('日常出行', '易搭配', '通勤')),
)
OUTFIT_PROFILES = (
    (r'宝妈|妈妈|带娃|带孩子|接娃|接送孩子|亲子', ('带娃出行', '接送孩子', '活动方便', '易搭配')),
    (r'小学老师|小学教师|班主任|讲台|板书|上课|讲课|课堂|日常教学|教师|老师',
     ('教师', '日常教学', '得体休闲', '活动方便')),
    (r'体制内|公务员|事业单位|机关|政务|窗口工作', ('体制内办公', '低调', '利落', '低饱和')),
    (r'白领|律所|律师|职场|通勤', ('白领', '通勤', '利落', '质感')),
    (r'盛世花城|回访|回头客|来逛|逛店', ('日常逛店', '轻松', '试穿')),
)
OUTFIT_NEEDS = (
    (r'正式会议|开会|汇报|见客户', ('正式办公', '利落', '低调')),
    (r'耐脏|好打理|不用打理', ('易打理', '耐脏')),
    (r'舒适|不拘谨|活动|走动', ('活动方便', '得体休闲')),
    (r'简单|耐看|低调|不张扬', ('低调', '低饱和', '易搭配')),
    (r'质感|面料|做工', ('质感',)),
)


def outfit_style_weights(project):
    title = project.get('source_title') or project.get('name') or ''
    script = project.get('script') or ''
    weights = {}
    for occupation, pattern, labels in OCCUPATION_PROFILES:
        weight = 8 if re.search(pattern, title) else 4 if re.search(pattern, script) else 0
        if weight:
            weights[occupation] = weight * 3
            for label in labels:
                weights[label] = max(weights.get(label, 0), weight)
    for pattern, labels in OUTFIT_PROFILES:
        weight = 6 if re.search(pattern, title) else 3 if re.search(pattern, script) else 0
        if weight:
            for index, label in enumerate(labels):
                weights[label] = max(weights.get(label, 0), weight * (2 if index == 0 else 1))
    for pattern, labels in OUTFIT_NEEDS:
        if re.search(pattern, title + ' ' + script):
            for label in labels:
                weights[label] = weights.get(label, 0) + 2
    return weights


def reviewed_plan(project, catalog, preferred):
    """Use only reviewed outfit/role IDs. Choose whole groups before fitting time."""
    rows = reviewed_rows(catalog)
    rank = {cid: n for n, cid in enumerate(preferred)}
    style_weights = outfit_style_weights(project)

    def usage(c):
        return c.get('recent_asset_usage', 0) + c.get('recent_content_usage', 0)

    def preference(c):
        fit_score = sum(style_weights.get(label, 0) for label in set(c.get('outfit_styles', [])))
        return -fit_score, rank.get(c['clip_id'], len(rank)), usage(c), c['clip_id']

    groups = {}
    for c in rows:
        role = c.get('sequence_role')
        if c.get('outfit_id') and role in OUTFIT_ROLES and capacity(c) >= (3000 if role == 'pull' else 2500):
            groups.setdefault(c['outfit_id'], {}).setdefault(role, []).append(c)

    complete = []
    for roles in groups.values():
        if not all(role in roles for role in OUTFIT_ROLES):
            continue
        for shots in product(*(sorted(roles[role], key=preference) for role in OUTFIT_ROLES)):
            if all(compatible(a, b) for a, b in combinations(shots, 2)):
                complete.append(shots)
                break

    def relevance(shots):
        styles = {tag for c in shots for tag in c.get('outfit_styles', [])}
        return sum(style_weights.get(tag, 0) for tag in styles)

    def group_order(shots):
        return (-relevance(shots), sum(c['clip_id'] not in rank for c in shots),
                sum(usage(c) for c in shots), min(preference(c) for c in shots))

    complete.sort(key=group_order)
    opening = sorted((c for c in rows if empty_store_opening(c) and capacity(c) >= 2000), key=preference)
    leaving = sorted((c for c in rows if stage(c) == 'leave' and capacity(c) >= 2500), key=preference)
    if not opening or not leaving:
        missing = [label for candidates, label in ((opening, '无人出镜的店内空镜'), (leaving, '顾客出门片段')) if not candidates]
        raise SequenceUnavailable('当前门店及画幅缺少' + '、'.join(missing))
    if len(complete) < 2:
        names = dict(pull='拖拉', fold='叠衣', iron='熨烫')
        details = []
        for outfit, roles in groups.items():
            missing = [names[role] for role in OUTFIT_ROLES if role not in roles]
            if missing:
                details.append(outfit + '缺' + '、'.join(missing))
            elif not any(shots[0]['outfit_id'] == outfit for shots in complete):
                details.append(outfit + '的动作片段重叠或重复')
        message = f'当前门店及画幅只有{len(complete)}套完整衣物，需要至少两套'
        if details:
            message += '。' + '；'.join(details[:5])
        raise SequenceUnavailable(message)
    duration = project['duration_ms']
    for count in range(min(3, len(complete)), 1, -1):
        for chosen in combinations(complete, count):
            if count == 3 and style_weights and any(not relevance(shots) for shots in chosen):
                continue
            middle_clips = [c for shots in chosen for c in shots]
            if not all(compatible(a, b) for a, b in combinations(middle_clips, 2)):
                continue
            for start in opening:
                if any(not compatible(start, c) for c in middle_clips):
                    continue
                for end in leaving:
                    if any(not compatible(end, c) for c in [start, *middle_clips]):
                        continue
                    intro = [[start, min(3000, capacity(start)), 'opening']]
                    outro = [[end, min(4000, capacity(end)), 'leave']]
                    middle = [[c, capacity(c) if role == 'pull' else min(NATURAL[role], capacity(c)), role]
                              for shots in chosen for c, role in zip(shots, OUTFIT_ROLES)]
                    budget = duration - intro[0][1] - outro[0][1]
                    if count == 3 and sum(x[1] for x in middle) > budget:
                        continue
                    try:
                        fit(middle, budget, [outro], growth_limit=duration)
                    except SequenceUnavailable:
                        continue
                    return intro + middle + outro
    raise SequenceUnavailable('完整衣物套组的时长无法覆盖本篇口播，请调整口播时长或补充同套素材')


def fit(middle, budget, others, growth_limit=6000):
    """Shrink or grow screen lengths so the timeline exactly fills the copy."""
    over = sum(x[1] for x in middle) - budget
    while over > 0:
        flexible = [x for x in middle if x[1] > MINIMUM and x[2] not in FIXED]
        if not flexible:
            break
        cut = max(1, over // len(flexible))
        for x in flexible:
            step = min(cut, x[1] - MINIMUM, over); x[1] -= step; over -= step
            if over <= 0:
                break
    if over > 0:
        raise SequenceUnavailable('衣物镜头过多，无法装入时长')
    shortage = -over
    for bucket in [middle, *others]:
        for x in bucket:
            grow = 0 if x[2] in FIXED else min(shortage, screen_capacity(x[0], x[2]) - x[1], growth_limit)
            if grow > 0:
                x[1] += grow; shortage -= grow
            if shortage <= 0:
                return
    if shortage > 0:
        raise SequenceUnavailable('可用衣物画面不足 ' + str(round(shortage / 1000, 3)) + ' 秒')


def unit_at(units, at):
    return next((u for u in units if u['estimated_start_ms'] <= at < u['estimated_end_ms']), units[-1] if units else None)


def beats(length):
    """Split one stage's screen time into cuts of at most MAX_SHOT."""
    n = max(1, -(-length // MAX_SHOT))
    while n > 1 and length // n < MIN_BEAT:
        n -= 1
    return [length // n + (1 if i < length % n else 0) for i in range(n)]


def placements(clip, kind, lengths, rate):
    """Source ranges for each beat, moving forward through the action.

    One beat: pull/opening start at the action's start, other stages end on
    the completed result. Several beats: evenly spread from start to finish,
    so each cut jumps ahead to a later moment of the same action.
    """
    lo, hi = max(source_ranges(dict(clip, selected_use_id=None, matched_uses=[]), {}), key=lambda s: s[1] - s[0])
    sources = [round(n * rate) for n in lengths]
    spare = (hi - lo) - sum(sources)
    if spare < 0:
        raise SequenceUnavailable('素材时长不足以切分')
    if len(lengths) == 1:
        start = lo if kind in ('opening', 'pull') else hi - sources[0]
        return [(start, start + sources[0])]
    gap = spare // (len(lengths) - 1); result = []; at = lo
    for i, src in enumerate(sources):
        if i == len(sources) - 1:
            at = hi - src  # the last beat lands on the finished state
        result.append((at, at + src)); at += src + gap
    return result


def build(project, context, top_k=5, *, strict=False):
    """Full draft in the existing result format; validates like the fast assembler."""
    units = context['units']; catalog = context['catalog']; pools = context.get('pools', {})
    duration = project['duration_ms']
    preferred = [c['clip_id'] for u in units for c in pools.get(u['unit_id'], []) if c.get('model_selected')]
    shots = reviewed_plan(project, catalog, preferred) if strict else plan(catalog, duration, preferred)
    items = []; cursor = 0; group_no = 0
    for c, length, kind in shots:
        # Only pulls/show-offs are sped up; every other shot plays at 1x.
        rate = PULL_RATE if kind == 'pull' and not strict else 1
        # The opening sets the scene and the exit closes the story: single shots.
        if kind in ('opening', 'leave', 'pull'):
            lengths = [length]
        elif kind in ENDS_ONLY:
            # First moment (laid down / packing starts) and the finished state.
            lengths = [length // 2, length - length // 2] if length >= 2 * MIN_BEAT else [length]
        else:
            lengths = beats(length)
        if kind in ('pull', 'pull_care'):
            group_no += 1
        previous = None
        for n, (lo, hi) in zip(lengths, placements(c, kind, lengths, rate)):
            unit = unit_at(units, cursor)
            option = candidate_option(c, lo, hi, LABEL[kind])
            if rate != 1:
                option['playback_rate'] = (hi - lo) / n
            item = dict(option, id='shot:' + (unit['unit_id'] if unit else 'S') + ':' + str(cursor), kind='shot',
                        start_ms=cursor, end_ms=cursor + n, duration_ms=n,
                        text_ids=[unit['unit_id']] if unit else [], phase=PHASE_OF[kind], sequence_stage=kind,
                        garment_group=group_no if PHASE_OF[kind] == 'main' else None,
                        narrative_plan=True, alternatives=[], coverage_fallback=False)
            if strict:
                item.update(outfit_id=c.get('outfit_id'), outfit_styles=c.get('outfit_styles', []))
            if previous:
                item['beat_of'] = previous['id']
            items.append(item); previous = item; cursor += n
    if cursor != duration:
        raise SequenceUnavailable('时长无法精确对齐')
    validate_timeline(items, duration)
    if strict:
        draft = result(project, units, pools, items, top_k)
        draft['sequence_rule'] = STRICT_RULE_VERSION
        draft['ending']['purpose'] = '顾客出门收尾'
        return draft
    alternatives(items, catalog, top_k)
    return result(project, units, pools, items, top_k)


def alternatives(items, catalog, top_k):
    """Same-stage, same-length options that keep the duplicate rules intact."""
    rows = [for_use(c, content=True) for c in catalog]
    for item in items:
        if item.get('playback_rate', 1) != 1 or item.get('beat_of') or any(i.get('beat_of') == item['id'] for i in items):
            continue
        ledger = Ledger()
        for other in items:
            if other is not item:
                ledger.take(dict(visual_group_id=other['visual_group_id'], visual_key=other['visual_key'], visual_conflicts=other['visual_conflicts'],
                                 asset_id=other['asset_id'], start_ms=other['source_start_ms'], end_ms=other['source_end_ms']))
        alts = []
        for c in rows:
            if len(alts) >= top_k - 1:
                break
            if c['clip_id'] == item['clip_id'] or stage(c) != item['sequence_stage'] or capacity(c) < item['duration_ms']:
                continue
            lo, hi = span_of(c, item['duration_ms'], 'end')
            probe = dict(c, start_ms=lo, end_ms=hi)
            if ledger.free(probe):
                alts.append(candidate_option(c, lo, hi, LABEL[item['sequence_stage']]))
        item['alternatives'] = alts


def result(project, units, pools, items, top_k):
    last = items[-1]
    recommendations = [dict(unit_id=u['unit_id'], segment_ids=u['segment_ids'], text=u['original_text'], phase=u.get('phase'),
                            phase_label=u.get('phase_label'), visual_progression=u.get('visual_progression'),
                            start_ms=u['estimated_start_ms'], end_ms=u['estimated_end_ms'], top_k=top_k,
                            candidates=[dict(candidate_option(c, c['start_ms'], c['end_ms']), rank=n + 1, relation=c.get('relation', 'support'))
                                        for n, c in enumerate(pools.get(u['unit_id'], [])[:top_k])],
                            preferred_clip_ids=[], used_item_ids=[i['id'] for i in items if u['unit_id'] in i['text_ids']]) for u in units]
    state = 'customer_response' if last['sequence_stage'] == 'leave' else 'purchase_complete'
    balance = dict(outfit_ms=0, detail_ms=0, service_ms=0, context_ms=0,
                   outfit_sources=len({i['asset_id'] for i in items if i['sequence_stage'] in ('pull', 'pull_care')}))
    for i in items:
        key = {'opening': 'context_ms', 'pull': 'outfit_ms', 'pull_care': 'outfit_ms', 'iron': 'detail_ms', 'fold': 'detail_ms'}.get(i['sequence_stage'], 'service_ms')
        balance[key] += i['duration_ms']
    return dict(version=VERSION, sequence_rule=RULE_VERSION, matching_profile='fast', top_k=top_k, units=units, items=items,
                recommendations=recommendations, visual_balance=balance, shots=list(items), gaps=[], matched_count=len(items), gap_count=0,
                shortage_ms=0, available_unique_ms=sum(i['source_end_ms'] - i['source_start_ms'] for i in items), required_free_ms=project['duration_ms'],
                plan_complete=True, review_pending=False,
                ending=dict(state=state, requested_state=state, purpose='扫码打包后顾客提袋离店' if state == 'customer_response' else '打包装袋完成',
                            clip_id=last['clip_id'], protected=True, anchor_kept=True, adjustments=[], quality_observations=[]),
                unresolved_issues=[])
