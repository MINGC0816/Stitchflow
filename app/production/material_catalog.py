"""Shared source provenance and reviewed clip metadata for production. """
import json
import re
from pathlib import PurePosixPath

from app.production.production_store import dumps, now

ANGLES = {'第一视角': 'first_person', '第三视角': 'third_person', '待确认视角': 'pending'}
BATCH = re.compile(r'^\d{4}-\d{2}-\d{2}(?:[-_ ].+)?$')


def asset_scene_labels(tags):
    return list(dict.fromkeys(tag[3:].strip() for tag in tags
                              if tag.startswith(('职业：', '场景：', '职业:', '场景:'))
                              and tag[3:].strip() and tag[3:].strip() != '待核对'))


def outfit_labels(styles):
    if not isinstance(styles, list) or len(styles) > 12 or any(
            not isinstance(tag, str) or not tag.strip() or len(tag.strip()) > 30 for tag in styles):
        raise ValueError('适合职业或场景最多填写 12 个标签，每个不超过 30 字')
    return list(dict.fromkeys(tag.strip() for tag in styles))


def source_context(source):
    if not source:
        return {}
    parts = PurePosixPath(str(source).replace(chr(92), '/')).parts[:-1]
    info = {}
    for part in parts:
        if BATCH.fullmatch(part):
            info['shoot_batch'] = part[:100]
        if part in ANGLES:
            info['perspective'] = ANGLES[part]
    return info


def clip_reviews(db, asset_id=None):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='material_clip_reviews'").fetchone():
        return {}
    sql = 'SELECT analysis_id,clip_id,body FROM material_clip_reviews'
    rows = db.execute(sql if asset_id is None else sql + ' WHERE asset_id=?',
                      () if asset_id is None else (asset_id,))
    return {(r[0], r[1]): json.loads(r[2]) for r in rows}


def overlay(clip, review):
    if not review:
        return dict(clip)
    if review['status'] == 'excluded':
        return None
    result = dict(clip, start_ms=review['start_ms'], end_ms=review['end_ms'])
    if review.get('action'):
        result['visual_content'] = review['action']
    for key in ('stage', 'outfit_id', 'sequence_role', 'outfit_styles'):
        if review.get(key):
            result[key] = review[key]
    return result


class MaterialCatalog:
    def __init__(self, production):
        self.production = production
        self.store = production.store
        with self.store.connect(True) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS material_clip_reviews(
                asset_id TEXT NOT NULL, analysis_id TEXT NOT NULL, clip_id TEXT NOT NULL,
                body TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(analysis_id, clip_id))''')

    def confirm_source(self, asset_id, body):
        asset = self.production.asset(asset_id)
        stage = str(body.get('stage', ''))
        sequence = body.get('sequence_role', '')
        outfit = str(body['outfit_id']).strip()[:80]
        action = str(body['action']).strip()[:500]
        start, end = int(body['start_ms']), int(body['end_ms'])
        if not outfit or not action:
            raise ValueError('请填写同款编号与实际动作')
        if sequence:
            from app.video.video_matching_policy import require_video_material
            require_video_material(asset)
            if sequence not in ('pull', 'fold', 'iron') or not asset['store_id'] or asset['status'] != 'ready':
                raise ValueError('请选择可用门店素材和同套剪辑动作')
        elif (stage not in ('pick', 'fold', 'pack') or not asset['store_id']
              or asset['category'] != '第一视角' or not asset['metadata'].get('shoot_batch')):
            raise ValueError('请先保存店铺、第一视角、拍摄批次和整合阶段')
        minimum = 3000 if sequence == 'pull' else 2500 if sequence else 1500
        if not 0 <= start < end <= asset['metadata']['duration_ms'] or end-start < minimum:
            raise ValueError(f'请在原片范围内选择至少 {minimum / 1000:g} 秒的完整动作')
        source_id = ('reviewed:' if sequence else 'manual:') + asset['fingerprint']
        key = f'{sequence or stage}:{outfit}'
        review = dict(status='approved', start_ms=start, end_ms=end, stage=stage,
                      outfit_id=outfit, action=action)
        if sequence:
            review.update(sequence_role=sequence, outfit_styles=outfit_labels(body.get('outfit_styles', [])))
        with self.store.connect(True) as db:
            db.execute('INSERT INTO material_clip_reviews VALUES(?,?,?,?,?) '
                       'ON CONFLICT(analysis_id,clip_id) DO UPDATE SET body=excluded.body,updated_at=excluded.updated_at',
                       (asset['id'], source_id, key, dumps(review), now()))
        return review

    def clips(self, asset_id):
        asset = self.production.asset(asset_id)
        with self.store.connect() as db:
            run = db.execute("SELECT id FROM production_visual_runs WHERE asset_id=? AND "
                             "fingerprint=? AND status='done' ORDER BY created_at DESC,rowid DESC LIMIT 1",
                             (asset['id'], asset['fingerprint'])).fetchone()
            entries = []
            if run:
                reviews = clip_reviews(db, asset['id'])
                rows = db.execute('SELECT clip_id,start_ms,end_ms,body FROM production_visual_clips '
                                  'WHERE analysis_id=? ORDER BY start_ms,clip_id', (run['id'],))
                for row in rows:
                    body = json.loads(row['body'])
                    entries.append(dict(clip_id=row['clip_id'], start_ms=row['start_ms'],
                                        end_ms=row['end_ms'], action=body.get('visual_content', ''),
                                        review=reviews.get((run['id'], row['clip_id']))))
            manual = [review for (run_id, _), review in clip_reviews(db, asset['id']).items()
                      if run_id in ('manual:' + asset['fingerprint'], 'reviewed:' + asset['fingerprint'])]
        return dict(asset=asset, analysis_id=run['id'] if run else None, clips=entries, manual=manual)

    def review(self, asset_id, body):
        data = self.clips(asset_id)
        if not data['analysis_id'] or body['analysis_id'] != data['analysis_id']:
            raise ValueError('画面分析已变化，请重新打开片段')
        clip = next((c for c in data['clips'] if c['clip_id'] == body['clip_id']), None)
        if not clip:
            raise LookupError('素材片段不存在')
        status = body['status']
        with self.store.connect(True) as db:
            identity = (data['analysis_id'], clip['clip_id'])
            if status == 'pending':
                db.execute('DELETE FROM material_clip_reviews WHERE analysis_id=? AND clip_id=?', identity)
            else:
                if status not in ('approved', 'excluded'):
                    raise ValueError('片段审核状态不支持')
                start, end = int(body.get('start_ms', clip['start_ms'])), int(body.get('end_ms', clip['end_ms']))
                if not clip['start_ms'] <= start < end <= clip['end_ms'] or end-start < 200:
                    raise ValueError('请在原片段内至少保留 0.2 秒')
                stage = str(body.get('stage') or '')
                if stage not in ('','pick','fold','pack'):
                    raise ValueError('请选择有效的整合阶段')
                review = dict(status=status, start_ms=start, end_ms=end, stage=stage,
                              outfit_id=str(body.get('outfit_id') or '').strip()[:80],
                              action=str(body.get('action') or '').strip()[:500])
                existing = clip.get('review') or {}
                role = body.get('sequence_role', existing.get('sequence_role', ''))
                styles = body.get('outfit_styles', existing.get('outfit_styles', []))
                if role not in ('', 'pull', 'fold', 'iron') or (role and not review['outfit_id']):
                    raise ValueError('请填写同款编号并选择有效的同套动作')
                if role:
                    review.update(sequence_role=role, outfit_styles=outfit_labels(styles))
                db.execute('INSERT INTO material_clip_reviews VALUES(?,?,?,?,?) '
                           'ON CONFLICT(analysis_id,clip_id) DO UPDATE SET body=excluded.body,updated_at=excluded.updated_at',
                           (data['asset']['id'], *identity, dumps(review), now()))
        return self.clips(asset_id)
