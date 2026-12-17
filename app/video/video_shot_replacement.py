"""Replace one timeline interval with explicit, offline-backed source ranges."""
import copy
import hashlib
import json

from app.production.production_media import fingerprint
from app.production.production_store import now
from app.production.production_stores import owns
from app.production.production_visual_layout import for_use
from app.video.video_fast_matching import candidate_option, check_offline_option
from app.video.video_matching_policy import source_orientation,first_person,require_video_material
from app.video.video_project_store import ProjectConflict, integer
from app.video import video_story_template as story
from app.video.video_timing import rate


def context(db,project):
    row=db.execute('SELECT body FROM video_editor_recommendations WHERE project_id=?',(project['id'],)).fetchone()
    value=json.loads(row['body']) if row else {}
    from app.video.video_fast_planning import context_for
    context_for(project,value)
    return value


def target(project,shot_id):
    shot=next((s for s in project['shots'] if s['id']==shot_id),None)
    if shot is None:raise ProjectConflict('当前镜头已变化，请重新打开更换画面')
    return shot


def pool(project,shot,value):
    if value.get('sequence_rule') == 'career_outfits':
        rows=[c for c in value.get('catalog',[]) if not first_person(c)]
        shot_outfit=shot.get('outfit','')
        shot_role=str(shot.get('role',''))
        shot_stage=shot.get('stage')
        def rank(c):
            same_outfit=bool(shot_outfit and c.get('outfit')==shot_outfit)
            same_role=bool(shot_role and str(c.get('role',''))==shot_role)
            same_stage=shot_stage is not None and c.get('stage')==shot_stage
            return (
                0 if (same_outfit and same_role) else
                1 if same_role else
                2 if (same_outfit and same_stage) else
                3 if same_stage else
                4 if same_outfit else
                5 if c.get('stage')==0 else 6,
                c.get('asset_name',''),
                c.get('start_ms',0),
            )
        return sorted(rows,key=rank)
    if value.get('sequence_rule') == 'same-outfit-1':
        from app.video.video_product_sequence import empty_store_opening, reviewed_rows, stage
        rows = reviewed_rows(c for c in value['catalog'] if not first_person(c))
        current = next((c for c in rows if c['clip_id'] == shot.get('clip_id')), None)
        if not current:
            return []
        if current.get('sequence_role'):
            rows = [c for c in rows if c.get('outfit_id') == current.get('outfit_id')
                    and c.get('sequence_role') == current['sequence_role']]
        elif shot.get('phase') == 'closing':
            rows = [c for c in rows if stage(c) == 'leave']
        else:
            rows = [c for c in rows if empty_store_opening(c)]
        return rows
    unit=next((u for u in value['units'] if u['estimated_start_ms']<=shot['start_ms']<u['estimated_end_ms']),None)
    if unit and unit.get('narrative_plan'):
        # Keep the planner's recommendations first; manual editing can use the
        # remaining same-store, same-direction footage already in this context.
        rows=list(value['pools'].get(unit['unit_id'],[]));seen={c['clip_id'] for c in rows}
        rows.extend(c for c in value['catalog'] if c['clip_id'] not in seen)
        hook_end=project.get('segments',[{}])[0].get('end_ms',1)
        if shot['start_ms']<hook_end:
            selected=story.hook_candidates(rows);seen={c['clip_id'] for c in selected}
            rows=selected+[c for c in story.hook_candidates(value['catalog']) if c['clip_id'] not in seen]
        if unit.get('ending_state') and shot.get('end_ms')==project['duration_ms']:
            from app.video.video_story_ending import visual_state
            selected=[c for c in rows if visual_state(c,value['catalog'])==unit['ending_state']];seen={c['clip_id'] for c in selected}
            preferred=selected+[c for c in value['catalog'] if c['clip_id'] not in seen and visual_state(c,value['catalog'])==unit['ending_state']]
            seen={c['clip_id'] for c in preferred};rows=preferred+[c for c in rows if c['clip_id'] not in seen]
        return [for_use(c,content=True) for c in rows if not first_person(c)]
    phase=shot.get('phase') or next((u.get('phase') for u in value['units'] if u['estimated_start_ms']<=shot['start_ms']<u['estimated_end_ms']),None)
    rows=value['catalog']
    if phase:rows=story.candidates(dict(phase=phase),rows)
    return [for_use(c,content=True) for c in rows if not first_person(c)]


def candidates(project,shot_id,value):
    shot=target(project,shot_id)
    result=[]
    for c in pool(project,shot,value):
        result.append(dict(candidate_option(c,c['start_ms'],c['end_ms'],c.get('reason') or c.get('visual_content')),action_ranges=[r for u in c.get('suitable_contents',[]) for r in u.get('action_ranges',[])]))
    return dict(shot_id=shot['id'],start_ms=shot['start_ms'],end_ms=shot['end_ms'],candidates=result)


def conflicts(a,b):
    return bool((a.get('visual_group_id') and a['visual_group_id']==b.get('visual_group_id')) or
        b.get('visual_key',b.get('clip_id')) in a.get('visual_conflicts',[]) or
        a.get('visual_key',a.get('clip_id')) in b.get('visual_conflicts',[]))


def replace(store,db,project,body,value=None):
    """Every submitted part is used; source lengths must exactly fill the target."""
    from app.video.video_editor_shots import validate
    shot=target(project,body.get('shot_id'))
    if shot.get('locked'):raise ProjectConflict('请先解锁当前镜头')
    value=value if value is not None else context(db,project)
    allowed={c['clip_id']:c for c in pool(project,shot,value)}
    all_clips={c['clip_id']:for_use(c,content=True) for c in value['catalog']}
    parts=body.get('parts')
    if not isinstance(parts,list) or not 1<=len(parts)<=30 or any(not isinstance(p,dict) for p in parts):raise ValueError('请选择1～30段替换画面')
    others=[copy.deepcopy(s) for s in project['shots'] if s['id']!=shot['id']]
    checks=[]
    for other in others:
        sel=other.get('selection')
        if sel:
            known=all_clips.get(other.get('clip_id'),{})
            checks.append(dict(other,visual_key=other.get('visual_key') or known.get('visual_key'),visual_group_id=other.get('visual_group_id') or known.get('visual_group_id'),visual_conflicts=other.get('visual_conflicts') or known.get('visual_conflicts',[]),asset_id=sel['asset_id'],source_start_ms=sel['source_start_ms'],source_end_ms=sel['source_end_ms']))
    additions=[];cursor=shot['start_ms'];verified=set()
    identity=hashlib.sha256(json.dumps(parts,sort_keys=True).encode()).hexdigest()[:16]
    for n,part in enumerate(parts):
        c=allowed.get(part.get('clip_id'))
        if c is None:raise ValueError('请选择当前阶段的有效离线画面')
        asset=store._asset(db,c['asset_id'])
        require_video_material(asset)
        if not owns(asset,project.get('store_id')):raise ValueError('请选择本项目店铺的素材')
        if asset['metadata'].get('orientation')!=source_orientation(project):raise ValueError('请选择符合项目画幅的素材')
        if asset['status']!='ready' or asset['fingerprint']!=c['fingerprint']:raise ProjectConflict('源素材已变化，请重新选择')
        if asset['id'] not in verified:
            if fingerprint(store.asset_path(asset['path']))!=c['fingerprint']:raise ProjectConflict('源文件内容已变化，请重新选择')
            verified.add(asset['id'])
        start=integer(part.get('source_start_ms'),'素材入点',c['start_ms'],c['end_ms']-1)
        end=integer(part.get('source_end_ms'),'素材出点',start+1,c['end_ms'])
        option=candidate_option(c,start,end,'用户选择的替换画面');check_offline_option(db,option)
        if end>max(asset['metadata']['duration_ms'],c['source_duration_ms']):raise ValueError('素材截取超出源文件时长')
        for other in checks:
            if conflicts(option,other):raise ValueError('该画面与其他已选片段内容重复，请选择另一画面')
            if other.get('asset_id')==asset['id'] and start<other['source_end_ms'] and other['source_start_ms']<end:raise ValueError('该源区间已使用，请调整截取或选择另一画面')
        length=integer(part.get('duration_ms',end-start),'成片使用时长',1,project['duration_ms'])
        timing=dict(source_start_ms=start,source_end_ms=end,playback_rate=part.get('playback_rate',1))
        speed=rate(timing,length)
        if speed!=1:option['playback_rate']=speed
        if cursor+length>shot['end_ms']:raise ValueError('替换组合超出目标时长，请截取最后一段')
        additions.append(dict(id=shot['id'] if n==0 else shot['id']+':replace:'+identity+':'+str(n),start_ms=cursor,end_ms=cursor+length,
            phase=shot.get('phase') or next((u.get('phase') for u in value['units'] if u['estimated_start_ms']<=shot['start_ms']<u['estimated_end_ms']),None),
            locked=False,clip_id=c['clip_id'],fingerprint=c['fingerprint'],source_duration_ms=c['source_duration_ms'],
            visual_key=option['visual_key'],visual_group_id=option['visual_group_id'],visual_conflicts=copy.deepcopy(option['visual_conflicts']),
            options=[option],selection=dict(asset_id=asset['id'],source_start_ms=start,source_end_ms=end,playback_rate=speed,selection_source='manual',candidate_source='library',selected_at=now())))
        cursor+=length;checks.append(option)
    if cursor!=shot['end_ms']:raise ValueError('替换组合还差 '+str(round((shot['end_ms']-cursor)/1000,3))+' 秒，请继续选择画面')
    position=next(i for i,s in enumerate(project['shots']) if s['id']==shot['id'])
    shots=copy.deepcopy(project['shots']);shots[position:position+1]=additions
    validate(shots,project['duration_ms'])
    return shots
