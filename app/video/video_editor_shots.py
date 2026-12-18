"""Project-owned shots; sentence slots are a compatibility projection only."""
import copy
import json

from app.production.production_store import uid, now, dumps
from app.production.production_media import fingerprint
from app.video.video_project_store import integer, ProjectConflict, MAX_MS
from app.video.video_timing import valid as valid_timing, rate, source_at, slice_selection


def initialize(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS video_editor_shots(
          project_id TEXT NOT NULL REFERENCES video_projects(id) ON DELETE CASCADE,
          id TEXT NOT NULL,start_ms INTEGER NOT NULL,end_ms INTEGER NOT NULL,body TEXT NOT NULL,
          PRIMARY KEY(project_id,id));
        CREATE TABLE IF NOT EXISTS video_editor_state(
          project_id TEXT PRIMARY KEY REFERENCES video_projects(id) ON DELETE CASCADE,revision INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS video_editor_events(
          id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES video_projects(id) ON DELETE CASCADE,
          revision INTEGER NOT NULL,kind TEXT NOT NULL,body TEXT NOT NULL,created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS video_editor_recommendations(
          project_id TEXT PRIMARY KEY REFERENCES video_projects(id) ON DELETE CASCADE,body TEXT NOT NULL);
    ''')


def compact(shot):
    result={k:copy.deepcopy(v) for k,v in shot.items()
            if k not in ('position','duration_ms','segment_ids','text','kind','slot_ids')}
    if result.get('selection'):
        result['selection']={k:v for k,v in result['selection'].items() if k not in ('asset','status','slot_id')}
    return result


def validate(shots,total):
    cursor=0;ids=set()
    for shot in shots:
        if not isinstance(shot.get('id'),str) or not shot['id'] or shot['id'] in ids:
            raise ValueError('实际镜头标识无效或重复')
        if type(shot['start_ms']) is not int or type(shot['end_ms']) is not int or shot['start_ms']!=cursor or shot['end_ms']<=cursor:
            raise ValueError('实际镜头必须连续覆盖成片时间轴')
        s=shot.get('selection')
        if s and s.get('status')!='invalid' and (type(s.get('source_start_ms')) is not int or type(s.get('source_end_ms')) is not int or
                  s['source_start_ms']<0 or not valid_timing(s,shot['end_ms']-cursor)):
            raise ValueError('实际镜头的素材区间与成片时长不一致')
        cursor=shot['end_ms'];ids.add(shot['id'])
    if not shots or cursor!=total:raise ValueError('实际镜头未完整覆盖成片')


def derive(project):
    shots=[]
    for seg in project['segments']:
        for slot in seg['slots']:
            sel=slot['selection'];previous=shots[-1] if shots else None
            group=slot.get('shot_group_id');plan=slot.get('plan_id')
            same=previous and previous['end_ms']==slot['start_ms'] and (
                (not sel and not previous['selection']) or
                (sel and previous['selection'] and group and group==previous.get('item_id') and plan==previous.get('plan_id')
                 and sel['asset_id']==previous['selection']['asset_id']
                 and previous['selection']['source_end_ms']==sel['source_start_ms']
                 and abs(previous['selection'].get('playback_rate',1)-sel.get('playback_rate',1))<.001))
            if same:
                previous['end_ms']=slot['end_ms']
                if sel:previous['selection']['source_end_ms']=sel['source_end_ms']
                previous['slot_ids'].append(slot['id'])
            else:
                shots.append(dict(id=slot['id'],start_ms=slot['start_ms'],end_ms=slot['end_ms'],
                    selection=copy.deepcopy(sel),locked=False,plan_id=plan,item_id=group,
                    range_id=slot.get('range_id'),slot_ids=[slot['id']]))
    return shots


def decorate(store,db,project,shots,persisted=False):
    cache={}
    for i,shot in enumerate(shots):
        if shot.get('selection'):shot['selection'].pop('slot_id',None)
        shot.update(position=i,duration_ms=shot['end_ms']-shot['start_ms'],locked=bool(shot.get('locked')),
                    kind='shot' if shot.get('selection') else 'gap')
        covered=[s for s in project['segments'] if s['start_ms']<shot['end_ms'] and shot['start_ms']<s['end_ms']]
        shot.update(segment_ids=[s['id'] for s in covered],text=''.join(s['text'] for s in covered))
        if persisted and shot.get('selection'):
            sel=shot['selection'];aid=sel['asset_id']
            if aid not in cache:cache[aid]=store._asset(db,aid)
            asset=copy.deepcopy(cache[aid])
            if shot.get('fingerprint')==asset['fingerprint']:
                asset['metadata']['duration_ms']=max(asset['metadata'].get('duration_ms',0),shot.get('source_duration_ms') or 0)
            sel['asset']=asset;sel['status']=asset['status']
            if sel['source_end_ms']>asset['metadata'].get('duration_ms',0) or (shot.get('fingerprint') and shot['fingerprint']!=asset['fingerprint']):sel['status']='invalid'
        shot['slot_ids']=[t['id'] for s in project['segments'] for t in s['slots']
                          if t['start_ms']<shot['end_ms'] and shot['start_ms']<t['end_ms']]
    validate(shots,project['duration_ms'])
    project.update(shots=shots,shots_persisted=persisted,shot_count=len(shots),
                   selected_shot_count=sum(bool(s.get('selection')) for s in shots),
                   ready_shot_count=sum(bool(s.get('selection')) and s['selection']['status']=='ready' for s in shots))
    project['history']=history_state(db,project)
    event=db.execute("SELECT id FROM video_editor_events WHERE project_id=? AND revision=? AND kind='split' ORDER BY rowid DESC LIMIT 1",(project['id'],project['revision'])).fetchone()
    project['undo_split_id']=event['id'] if event else None
    rec=db.execute('SELECT body FROM video_editor_recommendations WHERE project_id=?',(project['id'],)).fetchone()
    context=json.loads(rec['body']) if rec else {}
    project['recommendations']=context.get('recommendations',[]) if context.get('script')==project['script'] and context.get('duration_ms')==project['duration_ms'] else []
    return project


def load(store,db,project):
    state=db.execute('SELECT revision FROM video_editor_state WHERE project_id=?',(project['id'],)).fetchone()
    persisted=bool(state and state['revision']==project['revision'])
    shots=[json.loads(r['body']) for r in db.execute('SELECT body FROM video_editor_shots WHERE project_id=? ORDER BY start_ms',(project['id'],))] if persisted else derive(project)
    return decorate(store,db,project,shots,persisted)


def save(db,project,shots):
    validate(shots,project['duration_ms'])
    db.execute('DELETE FROM video_editor_shots WHERE project_id=?',(project['id'],))
    db.executemany('INSERT INTO video_editor_shots VALUES(?,?,?,?,?)',[(project['id'],s['id'],s['start_ms'],s['end_ms'],dumps(compact(s))) for s in shots])
    db.execute('INSERT INTO video_editor_state VALUES(?,?) ON CONFLICT(project_id) DO UPDATE SET revision=excluded.revision',(project['id'],project['revision']))


def project_slots(db,project,shots):
    """Maintain the old API without making its sentence boundaries shot cuts."""
    validate(shots,project['duration_ms'])
    old={(t['start_ms'],t['end_ms']):t['id'] for s in project['segments'] for t in s['slots']}
    db.execute('DELETE FROM video_shot_slots WHERE segment_id IN (SELECT id FROM video_script_segments WHERE project_id=?)',(project['id'],))
    for seg in project['segments']:
        position=0
        for shot in shots:
            a=max(seg['start_ms'],shot['start_ms']);b=min(seg['end_ms'],shot['end_ms'])
            if a>=b:continue
            tid=old.get((a,b),uid())
            db.execute('INSERT INTO video_shot_slots VALUES(?,?,?,?)',(tid,seg['id'],position,b-a));position+=1
            sel=shot.get('selection')
            if sel:
                part=slice_selection(sel,shot['start_ms'],shot['end_ms'],a,b)
                db.execute('INSERT INTO video_shot_selections(slot_id,asset_id,source_start_ms,source_end_ms,selection_source,candidate_source,selected_at,playback_rate) VALUES(?,?,?,?,?,?,?,?)',(tid,sel['asset_id'],part['source_start_ms'],part['source_end_ms'],sel.get('selection_source','manual'),sel.get('candidate_source','library'),sel.get('selected_at',now()),part.get('playback_rate',1)))
                db.execute('INSERT INTO video_plan_slot_groups VALUES(?,?,?,?,?,?)',(tid,shot.get('plan_id') or 'editor',shot['id'],shot.get('range_id'),shot.get('source_duration_ms') or sel.get('asset',{}).get('metadata',{}).get('duration_ms'),shot.get('fingerprint') or sel.get('asset',{}).get('fingerprint')))


def roll_cut(store,db,project,body):
    """Move a cut, keeping left source in-point and right source out-point fixed."""
    shots=copy.deepcopy(project['shots'])
    idx=next((i for i,s in enumerate(shots) if s['id']==body.get('shot_id')),None)
    if idx is None or idx+1>=len(shots) or shots[idx+1]['id']!=body.get('right_shot_id'):
        raise ProjectConflict('相邻镜头已变化，请刷新')
    left,right=shots[idx:idx+2]
    if left.get('locked') or right.get('locked'):raise ProjectConflict('切点两侧有锁定镜头')
    if any(not s.get('selection') or s['selection'].get('status')!='ready' for s in (left,right)):
        raise ValueError('切点两侧必须有可用画面')
    at=integer(body.get('at_ms'),'切点位置',left['start_ms']+min(34,left['duration_ms']),right['end_ms']-min(34,right['duration_ms']))
    delta=at-left['end_ms']
    if delta==0:return shots
    left_rate=rate(left['selection'],left['end_ms']-left['start_ms']);right_rate=rate(right['selection'],right['end_ms']-right['start_ms'])
    left['end_ms']=right['start_ms']=at
    left['selection']['source_end_ms']+=round(delta*left_rate)
    right['selection']['source_start_ms']+=round(delta*right_rate)
    for s in (left,right):
        sel=s['selection'];sel['playback_rate']=(sel['source_end_ms']-sel['source_start_ms'])/(s['end_ms']-s['start_ms'])
    for s in (left,right):
        sel=s['selection'];asset=store._asset(db,sel['asset_id'])
        expected=s.get('fingerprint') or sel['asset']['fingerprint']
        if asset['status']!='ready' or asset['fingerprint']!=expected or fingerprint(store.asset_path(asset['path']))!=expected:
            raise ProjectConflict('源素材已变化，请重新选择')
        duration=max(asset['metadata']['duration_ms'],s.get('source_duration_ms') or 0) if s.get('fingerprint')==expected else asset['metadata']['duration_ms']
        if not 0<=sel['source_start_ms']<sel['source_end_ms']<=duration:raise ValueError('素材余量不足，无法移动到该切点')
        for other in shots:
            o=other.get('selection')
            if other['id']!=s['id'] and o and o['asset_id']==sel['asset_id'] and sel['source_start_ms']<o['source_end_ms'] and o['source_start_ms']<sel['source_end_ms']:
                raise ValueError('切点调整会重复使用其他镜头的源区间')
        sel.update(selection_source='manual',candidate_source='library',selected_at=now())
        s.update(options=[],plan_id=None,item_id=None,clip_id=None,range_id=None,fingerprint=expected,source_duration_ms=duration)
        s['duration_ms']=s['end_ms']-s['start_ms']
    validate(shots,project['duration_ms'])
    return shots


SPEEDS=(1,1.25,1.5,2)
HISTORY_LIMIT=50


def signature(shots):
    """What a person sees of the cut: order, timing, source ranges, locks."""
    out=[]
    for s in shots:
        sel=s.get('selection') or {}
        out.append([s['id'],s['start_ms'],s['end_ms'],sel.get('asset_id'),sel.get('source_start_ms'),sel.get('source_end_ms'),bool(s.get('locked')),s.get('privacy')])
    return json.dumps(out)


def record(db,project,before,after,op):
    """Undo history: every saved shot edit; a new edit clears what could be redone."""
    if signature(before)==signature(after):return
    body=dumps(dict(op=op,before=[compact(s) for s in before],after=[compact(s) for s in after]))
    db.execute("DELETE FROM video_editor_events WHERE project_id=? AND kind='redo'",(project['id'],))
    db.execute('INSERT INTO video_editor_events VALUES(?,?,?,?,?,?)',(uid(),project['id'],project['revision']+1,'history',body,now()))
    old=[r['id'] for r in db.execute("SELECT id FROM video_editor_events WHERE project_id=? AND kind='history' ORDER BY rowid DESC LIMIT -1 OFFSET ?",(project['id'],HISTORY_LIMIT))]
    db.executemany('DELETE FROM video_editor_events WHERE id=?',[(i,) for i in old])


def history_state(db,project):
    current=signature(project['shots'])
    def top(kind,side):
        row=db.execute('SELECT body FROM video_editor_events WHERE project_id=? AND kind=? ORDER BY rowid DESC LIMIT 1',(project['id'],kind)).fetchone()
        if not row:return None
        body=json.loads(row['body'])
        return body['op'] if signature(body[side])==current else None
    return dict(undo=top('history','after'),redo=top('redo','before'))


def step_history(db,project,direction):
    """Move one step back ('undo') or forward ('redo') through saved shot edits."""
    kind,side,other,into=('history','after','before','redo') if direction=='undo' else ('redo','before','after','history')
    row=db.execute('SELECT id,body FROM video_editor_events WHERE project_id=? AND kind=? ORDER BY rowid DESC LIMIT 1',(project['id'],kind)).fetchone()
    if not row:raise ProjectConflict('没有可撤销的编辑' if direction=='undo' else '没有可重做的编辑')
    body=json.loads(row['body'])
    if signature(body[side])!=signature(project['shots']):raise ProjectConflict('镜头已被其他操作修改，无法'+('撤销' if direction=='undo' else '重做'))
    db.execute('DELETE FROM video_editor_events WHERE id=?',(row['id'],))
    db.execute('INSERT INTO video_editor_events VALUES(?,?,?,?,?,?)',(uid(),project['id'],project['revision']+1,into,row['body'],now()))
    return copy.deepcopy(body[other])


def source_limit(store,db,shot):
    sel=shot['selection'];asset=store._asset(db,sel['asset_id'])
    if asset['status']!='ready':raise ValueError('素材不可用：'+asset['name'])
    if shot.get('fingerprint') and shot['fingerprint']!=asset['fingerprint']:raise ProjectConflict('源素材已变化，请重新选择')
    return max(asset['metadata']['duration_ms'],shot.get('source_duration_ms') or 0) if shot.get('fingerprint')==asset['fingerprint'] else asset['metadata']['duration_ms']


def check_source(store,db,shots,shot):
    sel=shot.get('selection')
    if not sel:return
    if not 0<=sel['source_start_ms']<sel['source_end_ms']<=source_limit(store,db,shot):raise ValueError('素材余量不足')
    for other in shots:
        o=other.get('selection')
        if other['id']!=shot['id'] and o and o['asset_id']==sel['asset_id'] and sel['source_start_ms']<o['source_end_ms'] and o['source_start_ms']<sel['source_end_ms']:
            raise ValueError('会重复使用其他镜头的同一段素材')


def retime(shot,start,end,keep):
    """Give a shot new timeline bounds at its current speed, keeping its source in-point ('in') or out-point ('out')."""
    sel=shot.get('selection');old=shot['end_ms']-shot['start_ms']
    if sel:
        r=rate(sel,old);length=round((end-start)*r)
        if keep=='in':sel['source_end_ms']=sel['source_start_ms']+length
        else:sel['source_start_ms']=sel['source_end_ms']-length
        sel['playback_rate']=(sel['source_end_ms']-sel['source_start_ms'])/(end-start)
        sel.update(selection_source='manual')
    shot.update(start_ms=start,end_ms=end,duration_ms=end-start,options=[])


def rescale_segments(db,project,new_total):
    """Proportionally rescale video_script_segments so their sum equals new_total."""
    segs=project['segments']
    if not segs:
        return
    old_total=sum(s['duration_ms'] for s in segs)
    if new_total==old_total:
        return
    if new_total<len(segs):
        raise ValueError('总时长不足以保留所有文案段落')
    cursor=0;elapsed=0
    for i,s in enumerate(segs):
        elapsed+=s['duration_ms']
        if i==len(segs)-1:
            end=new_total
        else:
            min_end=cursor+1
            max_end=new_total-(len(segs)-1-i)
            end=max(min_end,min(max_end,round(elapsed*new_total/old_total)))
        dur=end-cursor
        db.execute('UPDATE video_script_segments SET duration_ms=? WHERE id=?',(dur,s['id']))
        s['start_ms']=cursor;s['end_ms']=end;s['duration_ms']=dur
        cursor=end
    project['duration_ms']=new_total


def _asset_span_bounds(store,db,shots,shot,exclude_ids=None):
    """Verify shot's asset fingerprint and return (asset, expected_fp, limit_ms, min_src, max_src)."""
    sel=shot.get('selection')
    if not sel:
        return None,None,0,0,0
    asset=store._asset(db,sel['asset_id'])
    expected=shot.get('fingerprint') or sel.get('asset',{}).get('fingerprint') or asset['fingerprint']
    if asset['status']!='ready' or asset['fingerprint']!=expected or fingerprint(store.asset_path(asset['path']))!=expected:
        raise ProjectConflict('源素材已变化，请重新选择')
    limit=max(asset['metadata']['duration_ms'],shot.get('source_duration_ms') or 0) if shot.get('fingerprint')==expected else asset['metadata']['duration_ms']
    skip=set(exclude_ids or ())
    skip.add(shot['id'])
    min_src,max_src=0,limit
    for other in shots:
        if other['id'] in skip:
            continue
        o=other.get('selection')
        if not o or o['asset_id']!=sel['asset_id']:
            continue
        if o['source_end_ms']<=sel['source_start_ms']:
            min_src=max(min_src,o['source_end_ms'])
        elif o['source_start_ms']>=sel['source_end_ms']:
            max_src=min(max_src,o['source_start_ms'])
    return asset,expected,limit,min_src,max_src


def slip_shot(store,db,project,shots,i,body):
    """Slide [source_start_ms, source_end_ms] inside the original video without changing timeline duration."""
    shot=shots[i]
    sel=shot.get('selection')
    if not sel:
        raise ValueError('请先选择画面后再滑动内容')
    _,expected,limit,min_src,max_src=_asset_span_bounds(store,db,shots,shot)
    src_len=sel['source_end_ms']-sel['source_start_ms']
    max_start=max_src-src_len
    if min_src>max_start:
        raise ValueError('当前镜头已占满原片可用区间，没有可滑动的余量')
    new_start=integer(body.get('source_start_ms'),'原片入点',min_src,max_start)
    if new_start==sel['source_start_ms']:
        return shots
    sel['source_start_ms']=new_start
    sel['source_end_ms']=new_start+src_len
    sel.update(selection_source='manual',candidate_source='library',selected_at=now())
    shot.update(options=[],plan_id=None,item_id=None,clip_id=None,range_id=None,fingerprint=expected,source_duration_ms=limit)
    check_source(store,db,shots,shot)
    validate(shots,project['duration_ms'])
    return shots


def resize_shot(store,db,project,shots,i,body):
    """Lengthen or shorten one shot using real original source frames.
    Default mode ('roll_or_ripple'): roll the touching adjacent shot first so total video duration
    and narration/subtitle sync stay unchanged; if adjacent shot is missing/locked/at limit,
    absorb what it can and ripple only the remaining delta.
    Pass mode='ripple' for pure ripple behavior.
    """
    shot=shots[i]
    edge=body.get('edge') or 'right'
    if edge not in ('left','right'):
        raise ValueError('拉动方向无效')
    mode=body.get('mode') or 'roll_or_ripple'
    if mode not in ('roll_or_ripple','ripple'):
        raise ValueError('拉动模式无效')
    old_dur=shot['end_ms']-shot['start_ms']
    min_dur=min(500,old_dur)
    new_dur=integer(body.get('duration_ms'),'镜头时长',min_dur,MAX_MS)
    if new_dur==old_dur:
        return shots
    delta=new_dur-old_dur

    # Determine whether the touching adjacent shot can absorb part or all of delta (keeping total duration synced).
    adj_idx=(i+1) if edge=='right' else (i-1)
    adj=shots[adj_idx] if (mode!='ripple' and 0<=adj_idx<len(shots) and not shots[adj_idx].get('locked')) else None
    sel=shot.get('selection')
    same_asset_adj=bool(adj and sel and adj.get('selection') and adj['selection']['asset_id']==sel['asset_id'])

    # Pre-compute how much adj can shrink (when delta > 0) so same-asset split cuts can roll cleanly into adj.
    adj_old_dur=(adj['end_ms']-adj['start_ms']) if adj else 0
    adj_min_dur=min(500,adj_old_dur) if adj else 0
    adj_max_shrink=max(0,adj_old_dur-adj_min_dur) if adj else 0
    adj_r=rate(adj['selection'],adj_old_dur) if (adj and adj.get('selection')) else 1.0

    # Validate & compute shot's own new source span [ns, ne].
    if sel:
        _,expected,limit,min_src,max_src=_asset_span_bounds(store,db,shots,shot,exclude_ids={adj['id']} if (same_asset_adj and delta>0) else None)
        if same_asset_adj and delta>0:
            asel=adj['selection']
            # Only allow encroaching into adj's shrinkable span on the touching side.
            if asel['source_end_ms']<=sel['source_start_ms']:
                shrink_src=round(min(delta,adj_max_shrink)*adj_r)
                min_src=max(min_src,asel['source_end_ms']-shrink_src)
            elif asel['source_start_ms']>=sel['source_end_ms']:
                shrink_src=round(min(delta,adj_max_shrink)*adj_r)
                max_src=min(max_src,asel['source_start_ms']+shrink_src)
        r=rate(sel,old_dur)
        new_src_len=max(1,round(new_dur*r))
        avail_src=max_src-min_src
        if new_src_len>avail_src:
            raise ValueError(f'原始素材最长可拉到 {avail_src/r/1000:.2f} 秒')
        if edge=='right':
            ns=sel['source_start_ms']
            ne=ns+new_src_len
            if ne>max_src:
                ne=max_src
                ns=ne-new_src_len
        else:
            ne=sel['source_end_ms']
            ns=ne-new_src_len
            if ns<min_src:
                ns=min_src
                ne=ns+new_src_len
        sel['source_start_ms']=ns
        sel['source_end_ms']=ne
        sel['playback_rate']=(ne-ns)/new_dur
        sel.update(selection_source='manual',candidate_source='library',selected_at=now())
        shot.update(options=[],plan_id=None,item_id=None,clip_id=None,range_id=None,fingerprint=expected,source_duration_ms=limit)

    # Compute exact roll_delta absorbed by adj (0 when mode=='ripple' or adj unavailable/locked).
    roll_delta=0
    if adj is not None:
        if delta>0:
            roll_delta=min(delta,adj_max_shrink)
        else:
            # Shot shortened (delta < 0) -> adj grows by -roll_delta on its touching edge.
            asel=adj.get('selection')
            if not asel:
                roll_delta=delta
            else:
                try:
                    _,adj_exp,adj_lim,adj_min_src,adj_max_src=_asset_span_bounds(store,db,shots,adj)
                    if edge=='right':
                        # adj is shots[i+1], growing its LEFT edge (source_start decreases toward adj_min_src).
                        avail_grow_src=max(0,asel['source_start_ms']-adj_min_src)
                    else:
                        # adj is shots[i-1], growing its RIGHT edge (source_end increases toward adj_max_src).
                        avail_grow_src=max(0,adj_max_src-asel['source_end_ms'])
                    max_grow=int(avail_grow_src//adj_r) if adj_r>0 else 0
                    roll_delta=-min(-delta,max_grow)
                except (ProjectConflict,ValueError):
                    roll_delta=0

    ripple_delta=delta-roll_delta
    new_total=project['duration_ms']+ripple_delta
    if new_total<max(len(project['segments']),500) or new_total>MAX_MS:
        raise ValueError('调整后成片总时长超出允许范围')

    # Apply roll to adjacent shot (keeping its non-touching source edge fixed).
    if adj is not None and roll_delta!=0:
        adj_new_dur=adj_old_dur-roll_delta
        asel=adj.get('selection')
        if asel:
            _,adj_exp,adj_lim,_,_=_asset_span_bounds(store,db,shots,adj)
            adj_src_len=max(1,round(adj_new_dur*adj_r))
            if edge=='right':
                # adj is shots[i+1]: keep out-point fixed, move in-point.
                asel['source_start_ms']=asel['source_end_ms']-adj_src_len
            else:
                # adj is shots[i-1]: keep in-point fixed, move out-point.
                asel['source_end_ms']=asel['source_start_ms']+adj_src_len
            asel['playback_rate']=(asel['source_end_ms']-asel['source_start_ms'])/adj_new_dur
            asel.update(selection_source='manual',candidate_source='library',selected_at=now())
            adj.update(options=[],plan_id=None,item_id=None,clip_id=None,range_id=None,fingerprint=adj_exp,source_duration_ms=adj_lim)
        if edge=='right':
            adj['start_ms']+=roll_delta
            adj['duration_ms']=adj_new_dur
        else:
            adj['end_ms']-=roll_delta
            adj['duration_ms']=adj_new_dur
            shot['start_ms']-=roll_delta

    # Apply final timeline coordinates to shot and ripple any remaining delta to shots[i+1:].
    shot['end_ms']=shot['start_ms']+new_dur
    shot['duration_ms']=new_dur
    if ripple_delta!=0:
        for other in shots[i+1:]:
            other['start_ms']+=ripple_delta
            other['end_ms']+=ripple_delta

    check_source(store,db,shots,shot)
    if adj is not None and roll_delta!=0:
        check_source(store,db,shots,adj)
    validate(shots,new_total)
    return shots


def delete_shot(store,db,shots,i):
    """Remove a shot; a neighbour grows over its time (left first, then right)."""
    if len(shots)<2:raise ValueError('至少保留一个镜头')
    gone=shots[i];problems=[]
    for j,keep,label in ((i-1,'in','前一镜头'),(i+1,'out','后一镜头')):
        if not 0<=j<len(shots):continue
        if shots[j].get('locked'):problems.append(label+'已锁定');continue
        trial=copy.deepcopy(shots);n=trial[j]
        start,end=(n['start_ms'],gone['end_ms']) if j<i else (gone['start_ms'],n['end_ms'])
        retime(n,start,end,keep);del trial[i]
        try:check_source(store,db,trial,n)
        except ValueError as e:problems.append(label+'无法延长 '+format(gone['end_ms']-gone['start_ms'],',')+' 毫秒：'+str(e));continue
        return trial
    raise ValueError('删除后无法补位（'+'；'.join(problems)+'）。可先拖动切点或调整相邻镜头截取，或改用“清空画面”。')


def move_shot(shots,i,direction=None,to_index=None):
    """Move one shot to a new place in the order; shots in between keep their content and slide over."""
    j=i+direction if to_index is None and direction in (-1,1) else to_index
    if type(j) is not int or not 0<=j<len(shots) or j==i:raise ValueError('无法继续移动')
    a,b=sorted((i,j))
    if any(s.get('locked') for k,s in enumerate(shots[a:b+1],a) if k!=i):raise ProjectConflict('移动范围内有锁定镜头')
    shot=shots.pop(i);shots.insert(j,shot)
    start=min(s['start_ms'] for s in shots[a:b+1])
    for s in shots[a:b+1]:
        d=s['end_ms']-s['start_ms'];s.update(start_ms=start,end_ms=start+d,duration_ms=d);start+=d
    return shots


def set_speed(store,db,shots,shot,value):
    if isinstance(value,bool) or value not in SPEEDS:raise ValueError('播放速度须为 1、1.25、1.5 或 2 倍')
    sel=shot.get('selection')
    if not sel:raise ValueError('请先选择画面')
    d=shot['end_ms']-shot['start_ms'];length=round(d*value);limit=source_limit(store,db,shot)
    if length>limit:raise ValueError(f'素材只有 {limit/1000:.2f} 秒，按 {value} 倍需要 {length/1000:.2f} 秒')
    sel['source_start_ms']=min(sel['source_start_ms'],limit-length);sel['source_end_ms']=sel['source_start_ms']+length
    sel.update(playback_rate=value,selection_source='manual');shot['options']=[]
    check_source(store,db,shots,shot)
    return shots


def edit(store,db,project,body):
    shots=copy.deepcopy(project['shots']);op=body['op'];before=copy.deepcopy(shots)
    if op=='shot_history':
        return step_history(db,project,body.get('direction')),None
    if op=='shot_undo':
        event=db.execute("SELECT * FROM video_editor_events WHERE id=? AND project_id=? AND revision=? AND kind='split'",(body.get('event_id'),project['id'],project['revision'])).fetchone()
        if not event:raise ProjectConflict('拆分后已有其他编辑，无法撤销；请刷新工作台')
        return json.loads(event['body']),None
    if op=='shot_roll':return roll_cut(store,db,project,body),None
    if op=='shot_replace':
        from app.video.video_shot_replacement import replace
        return replace(store,db,project,body),None
    if op=='shot_recommendation':
        # 废案：整阶段重组；正式更换画面使用shot_replace，只编辑目标镜头区间。
        from app.video.video_fast_planning import recompose_saved
        return recompose_saved(store,db,project,body)
    shot=next((s for s in shots if s['id']==body.get('shot_id')),None)
    if shot is None:raise LookupError('项目中不存在该镜头')
    if op=='shot_lock':
        if type(body.get('locked')) is not bool:raise ValueError('锁定状态无效')
        if body['locked'] and not shot.get('selection'):raise ValueError('请先选择画面再锁定镜头')
        shot['locked']=body['locked']
        return shots,None
    if shot.get('locked'):raise ProjectConflict('镜头已锁定，请先解锁后编辑')
    i=shots.index(shot)
    if op=='shot_delete':return delete_shot(store,db,shots,i),None
    if op=='shot_resize':return resize_shot(store,db,project,shots,i,body),None
    if op=='shot_slip':return slip_shot(store,db,project,shots,i,body),None
    if op=='shot_move':return move_shot(shots,i,body.get('direction'),body.get('to_index')),None
    if op=='shot_speed':return set_speed(store,db,shots,shot,body.get('rate')),None
    if op=='shot_privacy':
        from app.video.video_privacy import validate as privacy
        shot['privacy']=privacy(body);return shots,None
    if op=='shot_split':
        at=integer(body.get('at_ms'),'镜头拆分位置',shot['start_ms']+1,shot['end_ms']-1)
        right=copy.deepcopy(shot);right.update(id=uid(),start_ms=at);old_end=shot['end_ms'];shot['end_ms']=at
        if shot.get('selection'):
            original=copy.deepcopy(shot['selection'])
            right['selection']=slice_selection(original,shot['start_ms'],old_end,at,old_end)
            shot['selection']=slice_selection(original,shot['start_ms'],old_end,shot['start_ms'],at)
        shot.pop('options',None);right.pop('options',None)
        shots.insert(shots.index(shot)+1,right)
        return shots,before
    if op=='shot_clear':
        shot.update(selection=None,options=[],plan_id=None,item_id=None,clip_id=None,fingerprint=None,source_duration_ms=None,visual_group_id=None,visual_conflicts=[])
        return shots,None
    if op not in ('shot_select','shot_option'):raise ValueError('不支持的镜头操作')
    option=None
    if op=='shot_option':
        choices=shot.get('options',[]);index=integer(body.get('option_index'),'备选序号',0,len(choices)-1);option=choices[index]
        if option.get('boundary_state')=='offline_range':
            from app.video.video_fast_matching import check_offline_option
            check_offline_option(db,option)
        elif option.get('boundary_state')!='sampled_review' or 'fine_review' not in option:raise ValueError('备选镜头尚未完成精裁核验')
        body=dict(option,candidate_source='semantic')
    asset=store._asset(db,body.get('asset_id'))
    from app.video.video_matching_policy import require_video_material
    require_video_material(asset)
    from app.production.production_stores import owns
    if not owns(asset,project.get('store_id')):raise ValueError('请选择本项目店铺的素材')
    if asset['status']!='ready':raise ValueError('素材不可用')
    if option:
        if fingerprint(store.asset_path(asset['path']))!=option['fingerprint']:raise ProjectConflict('备选源文件已变化，请重新匹配')
        asset['metadata']['duration_ms']=max(asset['metadata'].get('duration_ms',0),option.get('source_duration_ms',0))
        for other in shots:
            if other['id']==shot['id'] or not other.get('selection'):continue
            if ((option.get('visual_group_id') and option['visual_group_id']==other.get('visual_group_id')) or
                    other.get('visual_key',other.get('clip_id')) in option.get('visual_conflicts',[]) or option.get('visual_key',option.get('clip_id')) in other.get('visual_conflicts',[])):
                raise ValueError('该备选与其他已选镜头属于互斥的相似画面，请选择另一组')
    start=integer(body.get('source_start_ms'),'素材入点',0,asset['metadata']['duration_ms'])
    end=integer(body.get('source_end_ms'),'素材出点',1,asset['metadata']['duration_ms'])
    selection=dict(asset_id=asset['id'],source_start_ms=start,source_end_ms=end,playback_rate=body.get('playback_rate',1))
    rate(selection,shot['end_ms']-shot['start_ms'])
    if any(s['id']!=shot['id'] and s.get('selection') and s['selection']['asset_id']==asset['id'] and start<s['selection']['source_end_ms'] and s['selection']['source_start_ms']<end for s in shots):raise ValueError('该素材区间已在其他镜头使用，请换一个区间')
    shot.update(selection=dict(selection,selection_source='manual',candidate_source='semantic' if option else 'library',selected_at=now()),
                fingerprint=asset['fingerprint'],source_duration_ms=asset['metadata']['duration_ms'],clip_id=option.get('clip_id') if option else None,
                visual_key=option.get('visual_key') if option else None,visual_group_id=option.get('visual_group_id') if option else None,visual_conflicts=copy.deepcopy(option.get('visual_conflicts',[])) if option else [])
    if not option:shot.update(options=[],plan_id=None,item_id=None)
    return shots,None


def capture_adoption(store,db,project,previous,plan,rid):
    shots=project['shots'];items={i['id']:i for i in plan.get('items',[]) if i['kind']=='shot'}
    for s in shots:
        old=next((x for x in previous['shots'] if x['start_ms']==s['start_ms'] and x['end_ms']==s['end_ms'] and x.get('selection') and s.get('selection') and x['selection']['asset_id']==s['selection']['asset_id'] and x['selection']['source_start_ms']==s['selection']['source_start_ms']),None)
        if old:s.update(id=old['id'],locked=old.get('locked',False),options=old.get('options',[]),
                        fingerprint=old.get('fingerprint'),source_duration_ms=old.get('source_duration_ms'))
        item=items.get(s.get('item_id')) if s.get('plan_id')==rid else None
        if item:
            options=[copy.deepcopy(item),*copy.deepcopy(item.get('alternatives',[]))]
            selected=next((o for o in options if o['asset_id']==s['selection']['asset_id'] and o['source_start_ms']==s['selection']['source_start_ms'] and o['source_end_ms']==s['selection']['source_end_ms']),None)
            if selected is None:raise ValueError('采用镜头没有对应的已核验候选')
            s.update(options=options,fingerprint=selected['fingerprint'],source_duration_ms=selected['source_duration_ms'])
    save(db,project,shots)
    return decorate(store,db,project,shots,True)


def matching_snapshot(project,replace_unlocked=False):
    result=copy.deepcopy(project)
    if replace_unlocked:
        locked=[s for s in result['shots'] if s.get('locked')]
        for seg in result['segments']:
            for slot in seg['slots']:
                if not any(s['start_ms']<=slot['start_ms'] and slot['end_ms']<=s['end_ms'] for s in locked):slot['selection']=None
        result['filled_count']=sum(bool(t['selection']) for s in result['segments'] for t in s['slots'])
    return result
