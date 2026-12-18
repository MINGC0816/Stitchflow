"""款式配对：同一拍摄日内「配货 → 桌面」按时间相邻绑定，并用衣物标签校验。

A shooting day is one person and one session: clips are ordered by their file
timestamp, and each pick clip is paired with the next fold clip of that day.
The pairing is only accepted when both sides describe at least one garment of
the same colour and kind; otherwise the pair stays 待确认 for a human to fix.
"""
import json

from app.production.production_store import uid, now
from app.production.production_material_v2 import STAGE_NAME

MIN_SCORE = 1.0


def item_score(a, b):
    """Same colour+kind = 1; same kind (incl. spoken kinds) = 0.5.

    a, b are item dicts: {garments:[...], spoken_kinds:[...]}.
    Vision misreads 裤 as 裙 under some lighting, but both the pick and fold
    transcripts name 裤/牛仔裤. Spoken kinds therefore join the kind set so the
    outfit still pairs correctly even when the vision kind is wrong.
    """
    # 兼容两种入参：item dict（含 garments/spoken_kinds）或纯 garments 列表。
    ga = a.get('garments') if isinstance(a, dict) else a
    gb = b.get('garments') if isinstance(b, dict) else b
    sa = {(g.get('color') or '', g.get('kind') or '') for g in ga if g.get('kind')}
    sb = {(g.get('color') or '', g.get('kind') or '') for g in gb if g.get('kind')}
    exact = len(sa & sb)
    kinds_a = {k for _, k in sa} | set((a.get('spoken_kinds') if isinstance(a, dict) else None) or [])
    kinds_b = {k for _, k in sb} | set((b.get('spoken_kinds') if isinstance(b, dict) else None) or [])
    # 口播品类也一致的额外加分（跨裤/裙误判时仍能对齐）。
    spoken_overlap = kinds_a & kinds_b
    loose = len(spoken_overlap) - exact
    return exact + 0.5 * max(0, loose)


def share_colours(picks, folds):
    """Propagate a garment's spoken colour across its pick/fold pair, exactly.

    A pick clip may name the outfit without the colour while the fold clip names
    it (「水貂领的派克」 vs 「军绿色的鹅绒服」). Because they are the same outfit,
    the colour spoken on one side fills the *uncoloured or uncertain* guess on
    the other. The rule is conservative:

      * only colours the transcript actually said are propagated;
      * the fix is per garment FAMILY (outerwear / pants / tops), never across
        families, so 「绿鹅绒服」cannot recolour a 「针织衫」;
      * vision colour is only replaced when the other side names that family
        with a different colour from speech — never inventing a colour.
    """
    outer = ('外套', '大衣', '羽绒服', '棉服', '派克', '鹅绒')
    pants = ('裤', '长裤', '短裤', '牛仔裤')
    tops = ('针织衫', '毛衣', '打底衫', '打底', '针织', '开衫', '卫衣', '衬衫', '背心', '内搭')

    def family(kind):
        return 'outer' if kind in outer else 'pants' if kind in pants else 'tops' if kind in tops else None

    # 收集每侧「口播明确说出的家族颜色」。
    def speech_colours(items):
        out = {}
        for it in items:
            for g in it['garments']:
                fam = family(g.get('kind') or '')
                if fam and g.get('color_source') == 'speech' and g.get('color'):
                    out.setdefault(fam, set()).add(g['color'])
        return out

    fold_sc = speech_colours(folds)
    pick_sc = speech_colours(picks)

    def apply(items, other_sc):
        for it in items:
            for g in it['garments']:
                fam = family(g.get('kind') or '')
                if not fam or g.get('color_source') == 'speech':
                    continue
                if fam in other_sc:
                    spoken = other_sc[fam]
                    # 只在本侧颜色与口播冲突、且口播颜色唯一时覆盖。
                    if g.get('color') not in spoken and len(spoken) == 1:
                        g['color'] = next(iter(spoken))
                        g['color_source'] = 'cross'

    apply(picks, fold_sc)
    apply(folds, pick_sc)
    return picks, folds


# 外套类关键词：同一件外套可能被不同称呼（派克/鹅绒服/飞行夹克），
# 但「派克」和「鹅绒服」是明显不同的品类，冲突时判定为不对应。
OUTER_KINDS = ('鹅绒服', '羽绒服', '派克', '飞行夹克', '夹克', '棉服', '大衣', '风衣')


def outer_conflict(pick_text, fold_text):
    """配货与桌面段口播里都提了外套，但品类词互不兼容 → 不对应。

    同一件外套可能被叫「派克」又被叫「飞行夹克」（兼容），但「派克」和
    「鹅绒服」是不同的外套。返回 True 表示明显不是同一件。
    """
    pk = {w for w in OUTER_KINDS if w in (pick_text or '')}
    fd = {w for w in OUTER_KINDS if w in (fold_text or '')}
    if not pk or not fd:
        return False  # 一侧没提外套，无法判定冲突
    # 兼容组：夹克家族
    jacket = {'飞行夹克', '夹克'}
    parka = {'派克', '派克服'}
    down = {'鹅绒服', '羽绒服', '棉服'}
    def groups(kinds):
        out = set()
        if kinds & jacket: out.add('夹克')
        if kinds & parka: out.add('派克')
        if kinds & down: out.add('羽绒/鹅绒')
        return out
    a, b = groups(pk), groups(fd)
    # 一组里同时出现且属于不同大类 → 冲突
    return bool(a) and bool(b) and a.isdisjoint(b)


def pair_day(picks, folds):
    """Pair pick clips with fold clips of one day by best evidence, not nearest only.

    The nearest fold clip is not always the right one: an operator may fold the
    previous outfit before the new one. Every (pick, fold) edge is scored by
    garment overlap first (exact colour+kind > same kind > none) and by time
    distance second, then assigned greedily from the strongest evidence.
    Returns [(pick, fold, score)] plus the leftovers on both sides.
    """
    picks = sorted(picks, key=lambda r: (r.get('shoot_ts') or 0, r['asset_id']))
    folds = sorted(folds, key=lambda r: (r.get('shoot_ts') or 0, r['asset_id']))
    edges = []
    for pi, pick in enumerate(picks):
        for fi, fold in enumerate(folds):
            same_outfit = (
                pick.get('outfit_index')
                and fold.get('outfit_index')
                and pick.get('outfit_index') == fold.get('outfit_index')
            )
            diff_outfit = (
                pick.get('outfit_index')
                and fold.get('outfit_index')
                and pick.get('outfit_index') != fold.get('outfit_index')
            )
            # 双方都明确归属不同套装文件夹时，严禁跨套错误配对
            if diff_outfit:
                continue
            score = item_score(pick, fold) + (3.0 if same_outfit else 0.0)
            gap = (fold.get('shoot_ts') or 0) - (pick.get('shoot_ts') or 0)
            # 桌面整理通常发生在配货之后；更早的只在没有别的候选时才排上来。
            penalty = 0 if gap >= 0 else 1
            edges.append((-score, penalty, abs(gap), pi, fi))
    edges.sort()
    used_picks, used_folds, pairs = set(), set(), []
    for neg_score, _penalty, _gap, pi, fi in edges:
        if pi in used_picks or fi in used_folds:
            continue
        used_picks.add(pi)
        used_folds.add(fi)
        pairs.append((picks[pi], folds[fi], -neg_score))
    pairs.sort(key=lambda row: (row[0].get('outfit_index') or row[1].get('outfit_index') or 999, row[0].get('shoot_ts') or 0))
    return (pairs,
            [p for i, p in enumerate(picks) if i not in used_picks],
            [f for i, f in enumerate(folds) if i not in used_folds])


class Pairing:
    """Durable outfit pairs for one store; re-runnable after re-analysis."""

    def __init__(self, store, library, owner=None):
        self.store, self.library = store, library
        self.store_owner = owner
        self._captions = None

    def _rows(self, store_id, date):
        with self.store.connect() as db:
            rows = db.execute('''SELECT a.id,a.name,a.metadata,t.stage,t.shoot_ts,t.garments
                                 FROM material_tags t JOIN video_assets a ON a.id=t.asset_id
                                 WHERE JSON_EXTRACT(a.metadata,'$.store_id')=? AND t.shoot_date=?
                                 ORDER BY t.shoot_ts,a.name''', (store_id, date)).fetchall()
        items = []
        for row in rows:
            meta = json.loads(row['metadata'] or '{}')
            garments = json.loads(row['garments'] or '[]')
            # 去掉历史遗留的 color_source 字段，只保留纯视觉标签。
            garments = [{k: v for k, v in g.items() if k != 'color_source'} for g in garments]
            spoken = self._spoken_kinds(row['id'])
            items.append(dict(asset_id=row['id'], name=row['name'], stage=row['stage'],
                              shoot_ts=row['shoot_ts'], garments=garments,
                              spoken_kinds=spoken, outfit_index=meta.get('outfit_index')))
        return items

    def _spoken_text(self, asset_id):
        """口播全文，用于外套品类冲突判定。"""
        try:
            from app.video.video_material_captions import Captions
            if getattr(self, '_captions', None) is None:
                self._captions = Captions(self.store_owner, self.store_owner.root)
            data = self._captions.cached_transcript(asset_id)
            if not data:
                return ''
            return ' '.join(seg.get('text') or '' for seg in data.get('segments') or [])
        except Exception:
            return ''

    def _spoken_kinds(self, asset_id):
        """口播里出现过的品类词（归一化去重），用于跨「裤/裙」等视觉误判对齐。"""
        try:
            from app.production.material_speech_fix import spoken_kinds
            from app.video.video_material_captions import Captions
            if getattr(self, '_captions', None) is None:
                self._captions = Captions(self.store_owner, self.store_owner.root)
            data = self._captions.cached_transcript(asset_id)
            if not data:
                return []
            text = ' '.join(seg.get('text') or '' for seg in data.get('segments') or [])
            return spoken_kinds(text)
        except Exception:
            return []

    def _recolour_by_speech(self, asset_id, garments):
        """Fix vision colour guesses with the spoken colour words."""
        try:
            from app.production.material_speech_fix import merge_garments, spoken_garments
            from app.video.video_material_captions import Captions
            if getattr(self, '_captions', None) is None:
                from app.production.production_service import ProductionService
                self._captions = Captions(self.store_owner, self.store_owner.root)
            data = self._captions.transcript(asset_id)
            text = ' '.join(seg.get('text') or '' for seg in data.get('segments') or [])
            return merge_garments(garments, spoken_garments(text), text)
        except Exception:
            return garments

    def dates(self, store_id):
        with self.store.connect() as db:
            return [r[0] for r in db.execute(
                '''SELECT DISTINCT t.shoot_date FROM material_tags t
                   JOIN video_assets a ON a.id=t.asset_id
                   WHERE JSON_EXTRACT(a.metadata,'$.store_id')=? AND t.shoot_date IS NOT NULL
                   ORDER BY t.shoot_date DESC''', (store_id,))]

    def rebuild(self, store_id):
        """Pair every shooting day of one store; keep manual bindings intact."""
        if not store_id:
            raise ValueError('请先选择店铺')
        created = []
        for date in self.dates(store_id):
            items = self._rows(store_id, date)
            picks = [r for r in items if r['stage'] == 'pick']
            folds = [r for r in items if r['stage'] == 'fold']
            pairs, lonely_picks, lonely_folds = pair_day(picks, folds)
            with self.store.connect(True) as db:
                manual = {r['outfit_index']: dict(r) for r in db.execute(
                    "SELECT * FROM material_pairs WHERE store_id=? AND shoot_date=? AND status='manual'",
                    (store_id, date))}
                db.execute("DELETE FROM material_pairs WHERE store_id=? AND shoot_date=? AND status!='manual'",
                           (store_id, date))
                used_indices = set(manual.keys())
                for seq_idx, (pick, fold, score) in enumerate(pairs, start=1):
                    p_oi = pick.get('outfit_index')
                    f_oi = fold.get('outfit_index')
                    same_outfit = bool(p_oi and f_oi and p_oi == f_oi)
                    pref_idx = p_oi or f_oi or seq_idx
                    if pref_idx in manual:
                        continue
                    while pref_idx in used_indices:
                        pref_idx += 1
                    used_indices.add(pref_idx)
                    stamp = now()
                    if same_outfit:
                        status, note = 'paired', f'同套目录绑定（第{p_oi}套）'
                    else:
                        conflict = outer_conflict(self._spoken_text(pick['asset_id']),
                                                  self._spoken_text(fold['asset_id']))
                        if conflict:
                            status, note = 'rejected', '配货与桌面整理的外套品类不一致，已放弃'
                        elif score >= MIN_SCORE:
                            status, note = 'paired', '衣物标签相符'
                        else:
                            status, note = 'unconfirmed', '衣物标签未对上，请人工确认'
                    db.execute('''INSERT INTO material_pairs
                        (id,store_id,shoot_date,outfit_index,pick_asset_id,fold_asset_id,status,score,note,created_at,updated_at)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
                        (uid(), store_id, date, pref_idx, pick['asset_id'], fold['asset_id'],
                         status, score, note, stamp, stamp))
            created.append(dict(date=date, paired=len(pairs),
                                unconfirmed=sum(1 for _, _, s in pairs if s < MIN_SCORE),
                                lonely_picks=len(lonely_picks), lonely_folds=len(lonely_folds)))
        return dict(store_id=store_id, days=created)

    def list(self, store_id):
        with self.store.connect() as db:
            rows = db.execute('''SELECT p.*,pa.name AS pick_name,fa.name AS fold_name
                                 FROM material_pairs p
                                 JOIN video_assets pa ON pa.id=p.pick_asset_id
                                 JOIN video_assets fa ON fa.id=p.fold_asset_id
                                 WHERE p.store_id=? ORDER BY p.shoot_date,p.outfit_index''',
                              (store_id,)).fetchall()
            lonely = db.execute('''SELECT a.id,a.name,t.stage,t.shoot_date,t.shoot_ts FROM material_tags t
                                   JOIN video_assets a ON a.id=t.asset_id
                                   WHERE JSON_EXTRACT(a.metadata,'$.store_id')=?
                                     AND t.stage IN ('pick','fold')
                                     AND a.id NOT IN (SELECT pick_asset_id FROM material_pairs WHERE store_id=?)
                                     AND a.id NOT IN (SELECT fold_asset_id FROM material_pairs WHERE store_id=?)
                                   ORDER BY t.shoot_date,t.shoot_ts''', (store_id, store_id, store_id)).fetchall()
        return dict(items=[dict(r) for r in rows],
                    lonely=[dict(r) for r in lonely])

    def bind(self, pair_id, fold_asset_id):
        """Manual fix: attach another fold clip to an existing outfit."""
        with self.store.connect(True) as db:
            row = db.execute('SELECT * FROM material_pairs WHERE id=?', (pair_id,)).fetchone()
            if row is None:
                raise LookupError('配对记录不存在')
            target = db.execute('SELECT asset_id FROM material_tags WHERE asset_id=?', (fold_asset_id,)).fetchone()
            if target is None:
                raise LookupError('所选素材不存在')
            db.execute('''UPDATE material_pairs SET fold_asset_id=?,status='manual',
                          note='人工指定整理素材',updated_at=? WHERE id=?''', (fold_asset_id, now(), pair_id))
        return self.list(row['store_id'])
