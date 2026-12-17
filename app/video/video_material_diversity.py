"""Local candidate quotas and recent usage, over existing completed drafts.

Garment identity is tracked alongside source assets. Two shots from different
source videos can still show the same coat, so "don't repeat the outfit" has to
key on what is worn, not on which file it came from.
"""
import hashlib
import json

from app.production.production_visual_layout import for_use
from app.video import video_story_template as story

RECENT_PROJECTS=5


def recent_usage(store,project):
    """One latest completed draft per project, for this store/template/direction."""
    result=dict(job_ids=[],assets={},groups={},keys={},garments={})
    with store.connect() as db:
        rows=db.execute('''SELECT r.id,r.project_id,r.body,
              EXISTS(SELECT 1 FROM video_visual_plan_events e WHERE e.plan_id=r.id AND e.project_id=r.project_id AND e.kind='apply') adopted
            FROM video_visual_plan_runs r
            JOIN video_projects p ON p.id=r.project_id
            WHERE r.status='done'
              AND json_extract(r.input_json,'$.project.store_id')=?
              AND json_extract(r.input_json,'$.project.template_id')=?
              AND json_extract(r.input_json,'$.project.aspect_ratio')=?
            ORDER BY r.created_at DESC,r.rowid DESC''',(project.get('store_id'),project.get('template_id'),project.get('aspect_ratio','16:9')))
        seen={project.get('id')}
        for row in rows:
            if row['project_id'] in seen:continue
            seen.add(row['project_id']);items=json.loads(row['body']).get('items',[])
            if row['adopted']:
                saved=db.execute('''SELECT s.body FROM video_editor_shots s
                    JOIN video_editor_state st ON st.project_id=s.project_id
                    JOIN video_projects p ON p.id=s.project_id AND p.revision=st.revision
                    WHERE s.project_id=?''',(row['project_id'],)).fetchall()
                if saved:
                    shots=[json.loads(s['body']) for s in saved]
                    items=[dict(s,kind='shot',asset_id=s['selection']['asset_id']) for s in shots if s.get('selection')]
            items=[i for i in items if i.get('kind') in ('shot','fixed')]
            if not items:continue
            weight=RECENT_PROJECTS-len(result['job_ids']);result['job_ids'].append(row['id'])
            for name,field in [('assets','asset_id'),('groups','visual_group_id'),('keys','visual_key')]:
                for key in {i.get(field) for i in items if i.get(field)}:result[name][key]=result[name].get(key,0)+weight
            # Remember which outfits the last few videos already showed.
            for key in {garment_key(i) for i in items if garment_key(i)}:
                result['garments'][key]=result['garments'].get(key,0)+weight
            if len(result['job_ids'])==RECENT_PROJECTS:break
    return result


def annotate(clip,usage):
    content=for_use(clip,content=True)
    asset=usage.get('assets',{}).get(clip['asset_id'],0)
    group=usage.get('groups',{}).get(content.get('visual_group_id'),0)
    keys=usage.get('keys',{})
    group=max(group,keys.get(content.get('visual_key'),0),max((keys.get(k,0) for k in content.get('visual_conflicts',[])),default=0))
    outfit=garment_key(clip)
    worn=usage.get('garments',{}).get(outfit,0) if outfit else 0
    return dict(clip,recent_asset_usage=asset,recent_content_usage=group,garment_key=outfit,recent_garment_usage=worn,
        template_process_source=(
        '打包熨烫' in clip.get('source_directory','') or 'main' in clip.get('template_roles',[])))


# Colour x garment-type words that identify an outfit across source files.
_COLORS = ('米杏', '米白', '奶白', '燕麦', '象牙', '浅粉', '浅蓝', '浅灰', '浅驼',
           '深棕', '深灰', '深蓝', '酒红', '墨绿', '卡其', '驼色', '杏色',
           '白色', '黑色', '灰色', '蓝色', '棕色', '粉色', '绿色', '红色',
           '牛仔', '褐色')
_TYPES = ('羊羔绒', '打底衫', '针织衫', '阔腿裤', '长裤', '短裤', '半裙', '连衣裙',
          '羽绒', '棉服', '皮草', '开衫', '毛衣', '外套', '大衣', '马甲',
          '衬衫', 'T恤', '套装', '绒毛', '裤装', '裙装')


def garment_key(clip):
    """Stable outfit signature from the offline garment description.

    Returns '' when a clip has no garment description, so callers treat
    unlabelled footage as unknown rather than as a distinct outfit.
    """
    garment = clip.get('garment') or {}
    text = garment.get('description') if isinstance(garment, dict) else ''
    if not text:
        return ''
    colors = sorted({word for word in _COLORS if word in text})
    types = sorted({word for word in _TYPES if word in text})
    if not colors and not types:
        return ''
    return 'c:' + ','.join(colors) + '|t:' + ','.join(types)


def usage_cost(clip):
    """Penalty for reusing footage, and a heavier one for reusing the outfit.

    A repeated outfit is what a viewer notices across videos, so it outweighs
    a repeated source file.
    """
    return (2*(clip.get('recent_asset_usage',0)+clip.get('recent_content_usage',0))
            + 6*clip.get('recent_garment_usage',0))


def balanced_pool(unit,rows,limit,seed):
    """Give distinct sources a first slot; add independent ranges in later rounds."""
    duration=unit['estimated_end_ms']-unit['estimated_start_ms']
    required=max(6000,round(duration/3)) if unit['phase']=='main' else duration
    def order(c):
        fits=c['end_ms']-c['start_ms']>=required
        quality=4*story.role_score(c,unit['phase'])+2*fits
        tie=hashlib.sha256((str(seed)+'|'+c['clip_id']).encode()).hexdigest()
        opening_rank={'space':0,'people':0,'outfit':1,'display':2}.get(story.opening_view(c),3) if unit['phase']=='opening' else 0
        main_rank={'outfit':0,'detail':1,'service':2,'context':3}.get(story.display_kind(c),3) if unit['phase']=='main' else 0
        # Freshness outranks role fit. Ordering role first meant the same good
        # display clip won every video, so two customer stories shipped the same
        # footage even though 189 clips were available.
        reused=1 if usage_cost(c) else 0
        return (reused,opening_rank,main_rank,usage_cost(c)-quality,not fits,-(c['end_ms']-c['start_ms']),tie)
    sources={}
    for c in sorted(rows,key=order):
        bucket=sources.setdefault(c['asset_id'],[])
        # Overlapping parent/child analyses share a slot before quota truncation.
        if any(min(c['end_ms'],p['end_ms'])-max(c['start_ms'],p['start_ms'])>=.8*min(c['end_ms']-c['start_ms'],p['end_ms']-p['start_ms']) for p in bucket):continue
        bucket.append(c)
    result=[];groups=set();round_number=0
    while len(result)<limit:
        next_round=[bucket[round_number] for bucket in sources.values() if len(bucket)>round_number]
        if not next_round:break
        ordered=sorted(next_round,key=order)
        if round_number==0:
            roles={'opening':('space','people','outfit','space','people','outfit'),'main':('outfit','outfit','outfit','outfit','outfit','outfit','care','detail','packing','service'),'closing':('handover','checkout','packing','care','interaction')}.get(unit['phase'],())
            reserved=[];reserved_groups=set()
            for role in roles:
                options=[c for c in ordered if c not in reserved and (story.opening_view(c) if unit['phase']=='opening' else story.display_kind(c) if unit['phase']=='main' and role not in ('care','packing') else story.action_role(c))==role and (not for_use(c,content=True).get('visual_group_id') or for_use(c,content=True).get('visual_group_id') not in reserved_groups)]
                natural=[c for c in options if c['end_ms']-c['start_ms']>=2000]
                selected=next(iter(natural or options),None)
                if selected:
                    reserved.append(selected);reserved_groups.add(for_use(selected,content=True).get('visual_group_id'))
            ordered=reserved+[c for c in ordered if c not in reserved]
        for c in ordered:
            group=for_use(c,content=True).get('visual_group_id')
            if group and group in groups:continue
            result.append(c)
            if group:groups.add(group)
            if len(result)==limit:break
        round_number+=1
    return result
