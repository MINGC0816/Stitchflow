"""Persistent, single-worker silent 9:16 MP4 export for saved project revisions."""
import json
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from app.production.production_media import binary, fingerprint, probe, run, fit_filter
from app.production.production_store import uid, now, dumps
from app.video.video_project_store import integer, ProjectConflict
from app.video.video_timing import rate

FPS = 30
WIDTH, HEIGHT = 1080, 1920


def frame_at(ms):
    return (ms * FPS + 500) // 1000


CROSS_STAGE_TRANSITION_FRAMES = 10  # ~0.33s soft cross-dissolve across scene/outfit/stage cuts
INTRA_OUTFIT_TRANSITION_FRAMES = 6  # ~0.20s light cross-dissolve within same outfit


def transition_frames(prev_shot, next_shot):
    """Return even 30fps cross-dissolve frame count between two consecutive shots."""
    same_asset = prev_shot.get('asset_id') == next_shot.get('asset_id')
    if same_asset:
        gap_ms = next_shot.get('source_start_ms', 0) - prev_shot.get('source_end_ms', 0)
        same_rate = abs(float(prev_shot.get('playback_rate', 1) or 1) - float(next_shot.get('playback_rate', 1) or 1)) < 0.01
        if 0 <= gap_ms <= 120 and same_rate:
            return 0  # seamless continuation of the exact same clip
    has_meta = any(prev_shot.get(k) is not None or next_shot.get(k) is not None for k in ('stage', 'outfit', 'phase'))
    if has_meta:
        same_context = (
            prev_shot.get('outfit') == next_shot.get('outfit')
            and prev_shot.get('stage') == next_shot.get('stage')
            and prev_shot.get('phase') == next_shot.get('phase')
        )
        raw = INTRA_OUTFIT_TRANSITION_FRAMES if same_context else CROSS_STAGE_TRANSITION_FRAMES
    else:
        raw = INTRA_OUTFIT_TRANSITION_FRAMES if same_asset else CROSS_STAGE_TRANSITION_FRAMES
    max_safe = min(int(prev_shot.get('frames', 0)) // 3, int(next_shot.get('frames', 0)) // 3)
    clamped = min(raw, max_safe)
    return clamped - (clamped % 2)


def join_with_transitions(work, names, shots, t_frames, total_frames, output):
    """Join pre-rendered shots with centered xfade cross-dissolves while keeping exact total_frames."""
    inputs = []
    prep = []
    for i, name in enumerate(names):
        inputs += ['-i', str(work / name)]
        prep.append(f'[{i}:v]fps={FPS},settb=1/{FPS},setpts=PTS-STARTPTS,format=yuv420p[v{i}]')
    chain = []
    cur = '[v0]'
    cum = shots[0]['frames']
    for k, tf in enumerate(t_frames):
        nxt = f'[x{k}]'
        if tf > 0:
            offset_s = (cum - tf // 2) / FPS
            dur_s = tf / FPS
            chain.append(f'{cur}[v{k + 1}]xfade=transition=fade:duration={dur_s:.6f}:offset={offset_s:.6f},settb=1/{FPS}{nxt}')
        else:
            chain.append(f'{cur}[v{k + 1}]concat=n=2:v=1:a=0,fps={FPS},settb=1/{FPS},setpts=PTS-STARTPTS{nxt}')
        cur = nxt
        cum += shots[k + 1]['frames']
    chain.append(f'{cur}tpad=stop_mode=clone:stop_duration=0.25,fps={FPS},setsar=1,format=yuv420p[vout]')
    graph = ';'.join(prep + chain)
    run([
        binary('ffmpeg'), '-nostdin', '-v', 'error', '-y', *inputs,
        '-filter_complex', graph, '-map', '[vout]',
        '-r', str(FPS), '-frames:v', str(total_frames),
        '-c:v', 'libx264', '-bf', '0', '-preset', 'veryfast', '-crf', '20',
        '-threads', '2', '-video_track_timescale', '30000',
        '-an', '-movflags', '+faststart', str(output),
    ], 7200)


# Narration engine: 'qwen3' = local Qwen3-TTS (Vivian, closest to the benchmark voice); 'edge' = online Microsoft Xiaoxiao.
NARRATION_ENGINE = 'qwen3'
NARRATION_VOICE = 'zh-CN-XiaoxiaoNeural'


def subtitle_default():
    from app.video.video_subtitle_style import DEFAULT
    return dict(DEFAULT)


def build_captions(segments):
    from app.video.video_captions import build
    return build(segments)


# iPhone HDR clips (HLG / PQ, BT.2020, often Dolby Vision 8.4) shown as plain
# SDR come out pale with blown highlights. The standard BT.2408 mapping (HDR
# reference white 203 cd/m2 -> SDR white) shows them as shot. SDR sources are
# left untouched: no brightness, contrast or colour changes are applied.
HDR_TRANSFERS = {'arib-std-b67': 'arib-std-b67', 'smpte2084': 'smpte2084'}


def source_transfer(path):
    out = run([binary('ffprobe'), '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=color_transfer', '-of', 'json', str(path)], 60)
    streams = json.loads(out).get('streams') or [{}]
    return streams[0].get('color_transfer')


def hdr_to_sdr(transfer):
    tin = HDR_TRANSFERS.get(transfer)
    if not tin:
        return ''
    return (f'zscale=tin={tin}:min=bt2020nc:pin=bt2020:rin=tv:t=linear:npl=203,format=gbrpf32le,'
            'zscale=p=bt709,tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p,')


def build_plan(project):
    issues, shots = [], []
    for issue in project.get('unresolved_issues',[]):issues.append(dict(label='方案待处理',error=issue['reason']))
    segments=project['segments']
    if project.get('shots_persisted'):
        segments=[dict(id='shots',position=0,slots=[dict(s,position=i) for i,s in enumerate(project['shots'])])]
    for segment in segments:
        for slot in segment['slots']:
            label = f"镜头{slot['position']+1}" if project.get('shots_persisted') else f"第{segment['position']+1}段 / 槽位{slot['position']+1}"
            selected = slot['selection']
            frames = frame_at(slot['end_ms']) - frame_at(slot['start_ms'])
            error = None
            if not selected:
                error = '尚未选片'
            elif selected['status'] != 'ready':
                error = '素材缺失或截取区间无效'
            elif frames <= 0:
                error = '槽位过短，无法分配完整的30 FPS画面帧'
            if error:
                issues.append(dict(segment_id=segment['id'], slot_id=slot['id'],shot_id=slot['id'] if project.get('shots_persisted') else None,label=label,error=error))
                continue
            asset = selected['asset']
            entry=dict(slot_id=slot['id'],label=label,asset_id=asset['id'],path=asset['path'],preview_path=asset['metadata'].get('preview'),source_start_ms=selected['source_start_ms'],source_end_ms=selected['source_end_ms'],frames=frames,
                playback_rate=rate(selected,slot['end_ms']-slot['start_ms']),group_id=slot.get('shot_group_id'),source_duration_ms=asset['metadata']['duration_ms'],
                stage=slot.get('stage'),outfit=slot.get('outfit'),phase=slot.get('phase'),
                fingerprint=asset.get('fingerprint'),privacy=slot.get('privacy'),display_width=asset['metadata'].get('display_width'),display_height=asset['metadata'].get('display_height'))
            if not project.get('shots_persisted') and shots and shots[-1]['asset_id']==entry['asset_id'] and shots[-1]['source_end_ms']==entry['source_start_ms'] and abs(shots[-1]['playback_rate']-entry['playback_rate'])<.001:
                shots[-1]['source_end_ms']=entry['source_end_ms'];shots[-1]['frames']+=frames
            else:shots.append(entry)
    total = frame_at(project['duration_ms'])
    if not shots and not issues:
        issues.append(dict(label='项目', error='没有画面槽位'))
    if not issues and sum(s['frames'] for s in shots) != total:
        issues.append(dict(label='项目', error='时间轴帧数不一致'))
    return dict(project_id=project['id'], project_name=project['name'], revision=project['revision'],
        duration_ms=project['duration_ms'], total_frames=total, shots=shots, issues=issues,
        width=1920 if project.get('aspect_ratio')=='16:9' else WIDTH,height=1080 if project.get('aspect_ratio')=='16:9' else HEIGHT,
        aspect_ratio=project.get('aspect_ratio','9:16'),fit_mode='contain',
        # The script is burned in as the editor previews it (clause cues, project style).
        captions=build_captions(project.get('segments',[])),subtitle_style=project.get('subtitle_style') or subtitle_default(),
        # The same script lines are spoken (TTS) in the same time slots as the subtitles.
        narration=dict(engine=NARRATION_ENGINE,voice=NARRATION_VOICE,segments=[dict(text=s['text'],start_ms=s['start_ms'],end_ms=s['end_ms']) for s in project.get('segments',[])]))


def verify_output(path, frames, width=WIDTH, height=HEIGHT, audio=False):
    data = json.loads(run([binary('ffprobe'), '-v','error','-show_streams','-show_format','-of','json',str(path)],60))
    streams = data['streams']
    video = next((s for s in streams if s['codec_type']=='video'), {})
    sound = [s for s in streams if s['codec_type']=='audio']
    if audio and (len(sound)!=1 or sound[0].get('codec_name')!='aac' or abs(float(sound[0].get('duration',0))-frames/FPS)>0.1):
        raise ValueError('配音音轨规格或时长不符合预期')
    if (len(streams)!=(2 if audio else 1) or video.get('codec_name')!='h264' or video.get('width')!=width or
        video.get('height')!=height or video.get('avg_frame_rate')!='30/1' or
        video.get('sample_aspect_ratio')!='1:1' or video.get('pix_fmt')!='yuv420p' or
        int(video.get('nb_frames') or 0)!=frames or abs(float(video.get('duration',0))-frames/FPS)>0.001):
        raise ValueError('渲染输出规格或帧数不符合预期')



def _safe_label(text, max_len=24):
    import re
    s = str(text or '').strip()
    s = re.sub(r'^主题[：:]\s*', '', s)
    s = re.sub(r'^职业标签对照\s*[·\-—]\s*', '', s)
    s = re.sub(r'\s*[·\-—]\s*门店口播$', '', s)
    s = re.sub(r'[（(]成片[）)]$', '', s)
    parts = [p.strip() for p in re.split(r'[·|/\\]+', s) if p.strip()]
    picked = '_'.join(parts[:2]) if parts else s
    picked = re.sub(r'[\\/:*?"<>|\r\n\t]+', '_', picked)
    picked = re.sub(r'\s+', '', picked).strip('_-.')
    return picked[:max_len].strip('_-.') or '成片'


def _cn_stamp(iso_text=None):
    from datetime import datetime, timezone, timedelta
    tz_cn = timezone(timedelta(hours=8))
    dt = None
    if iso_text:
        try:
            dt = datetime.fromisoformat(str(iso_text).replace('Z', '+00:00')).astimezone(tz_cn)
        except Exception:
            dt = None
    if dt is None:
        dt = datetime.now(tz_cn)
    return dt.strftime('%Y%m%d_%H%M')


def fit_plan_to_duration(plan, target_ms):
    """Proportionally resize rendered shots (shrink OR expand, no duration cap) to match natural speech duration."""
    import copy
    old_total_ms = int(plan.get('duration_ms') or 0)
    shots = plan.get('shots') or []
    if not shots or old_total_ms < 6000 or abs(target_ms - old_total_ms) < 500 or target_ms < 3000:
        return plan
    new_total_frames = frame_at(target_ms)
    min_frames = 18
    if new_total_frames < len(shots) * min_frames:
        return plan
    old_frames = [int(s['frames']) for s in shots]
    old_sum = sum(old_frames) or 1
    raw = [max(min_frames, round(f * new_total_frames / old_sum)) for f in old_frames]
    diff = new_total_frames - sum(raw)
    order = sorted(range(len(raw)), key=lambda idx: -raw[idx])
    step = 1 if diff > 0 else -1
    for idx in order:
        if diff == 0:
            break
        if step < 0 and raw[idx] <= min_frames:
            continue
        raw[idx] += step
        diff -= step
    if diff != 0:
        raw[order[0]] = max(min_frames, raw[order[0]] + diff)
    out = copy.deepcopy(plan)
    for s, nf in zip(out['shots'], raw):
        old_s = int(s['source_start_ms'])
        old_e = int(s['source_end_ms'])
        src_dur = int(s.get('source_duration_ms') or old_e)
        prate = float(s.get('playback_rate', 1) or 1)
        out_ms = max(100, round((nf / FPS) * 1000))
        want_src_ms = max(100, round(out_ms * prate))
        old_span = max(1, old_e - old_s)
        if want_src_ms < old_span:
            mid = (old_s + old_e) // 2
            ns = max(old_s, mid - want_src_ms // 2)
            ne = min(old_e, ns + want_src_ms)
            ns = max(old_s, ne - want_src_ms)
            s['source_start_ms'] = ns
            s['source_end_ms'] = ne
        elif want_src_ms > old_span:
            # Expand symmetrically inside available source footage first; if source is shorter, gently slow playback_rate.
            extra = want_src_ms - old_span
            ns = max(0, old_s - extra // 2)
            ne = min(src_dur, ns + want_src_ms)
            ns = max(0, ne - want_src_ms)
            s['source_start_ms'] = ns
            s['source_end_ms'] = ne
            actual_span = max(1, ne - ns)
            s['playback_rate'] = round(actual_span / out_ms, 6)
        s['frames'] = nf
    out['total_frames'] = sum(s['frames'] for s in out['shots'])
    out['duration_ms'] = round(out['total_frames'] * 1000 / FPS)
    return out


tighten_plan_to_duration = fit_plan_to_duration


class VideoExports:
    def __init__(self, projects):
        self.projects, self.store = projects, projects.store
        self.root = projects.asset_root / 'exports'
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.completions={}
        self.worker = None
        with self.store.connect(True) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS video_export_jobs (
                id TEXT PRIMARY KEY, project_id TEXT NOT NULL, revision INTEGER NOT NULL,
                snapshot TEXT NOT NULL, status TEXT NOT NULL, progress INTEGER NOT NULL DEFAULT 0,
                stage TEXT NOT NULL, error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                output_size INTEGER)''')
            db.execute('CREATE INDEX IF NOT EXISTS video_exports_project ON video_export_jobs(project_id,created_at)')
            db.execute('INSERT OR IGNORE INTO production_migrations VALUES(4,?)',(now(),))
            # The application runs one local service instance. Never report an interrupted job as complete.
            db.execute("UPDATE video_export_jobs SET status='interrupted',stage='服务已重启',error='导出中断，请重新导出',updated_at=? WHERE status IN ('running','queued')",(now(),))

    def _check(self, db, pid):
        p = self.projects._view(db,pid)
        plan = build_plan(p)
        try:
            binary('ffmpeg'); binary('ffprobe')
        except ValueError as e:
            plan['issues'].append(dict(label='运行环境',error=str(e)))
        for shot in plan['shots']:
            row = db.execute('SELECT fingerprint FROM video_assets WHERE id=?',(shot['asset_id'],)).fetchone()
            shot['fingerprint'] = row[0]
        return plan

    def check(self,pid):
        with self.store.connect() as db:
            db.execute('BEGIN')
            plan = self._check(db,pid)
        return {k:v for k,v in plan.items() if k!='shots'} | {'ready':not plan['issues'], 'shot_count':len(plan['shots'])}

    def start(self,pid,body):
        revision=integer(body.get('revision'),'项目版本',1,2**63-2)
        with self.store.connect(True) as db:
            plan=self._check(db,pid)
            if revision!=plan['revision']:
                raise ProjectConflict('项目版本已变化，请刷新导出检查')
            if plan['issues']:
                raise ValueError('无法导出：'+ '；'.join(x['label']+' '+x['error'] for x in plan['issues'][:5]))
            existing=db.execute("SELECT id FROM video_export_jobs WHERE project_id=? AND revision=? AND status IN ('queued','running')",(pid,revision)).fetchone()
            if existing:
                jid=existing[0]
            else:
                jid=uid();ts=now()
                db.execute('INSERT INTO video_export_jobs(id,project_id,revision,snapshot,status,stage,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)',
                    (jid,pid,revision,dumps(plan),'queued','等待渲染',ts,ts))
        self._wake()
        return self.get(pid,jid)

    def _public(self,row):
        item=dict(row);plan=json.loads(item.pop('snapshot'))
        item.update(project_name=plan['project_name'],duration_ms=plan['duration_ms'],total_frames=plan['total_frames'],shot_count=len(plan['shots']),
                    width=plan.get('width',1920),height=plan.get('height',1080),aspect_ratio=plan.get('aspect_ratio','16:9'))
        if item['status']=='done':
            if self._output(item['id']).is_file():
                item['download_url']=f"/api/video-projects/{item['project_id']}/exports/{item['id']}/download"
            else:
                item.update(status='missing',error='成片文件缺失，请重新导出')
        return item

    def list(self,pid,query):
        page=integer(int(query.get('page',1)),'页码',1,1000000);size=10
        with self.store.connect() as db:
            self.projects._project(db,pid)
            total=db.execute('SELECT count(*) FROM video_export_jobs WHERE project_id=?',(pid,)).fetchone()[0]
            rows=db.execute('SELECT * FROM video_export_jobs WHERE project_id=? ORDER BY created_at DESC,id LIMIT ? OFFSET ?',(pid,size,(page-1)*size)).fetchall()
        return dict(items=[self._public(r) for r in rows],total=total,page=page,total_pages=max(1,(total+size-1)//size))

    def get(self,pid,jid):
        with self.store.connect() as db:
            row=db.execute('SELECT * FROM video_export_jobs WHERE id=? AND project_id=?',(jid,pid)).fetchone()
        if row is None: raise LookupError('导出记录不存在')
        return self._public(row)

    def _output(self,jid):
        # IDs are generated internally; still constrain the filesystem path.
        if len(jid)!=32 or any(c not in '0123456789abcdef' for c in jid): raise LookupError('导出记录不存在')
        path=(self.root / (jid+'.mp4')).resolve()
        if not path.is_relative_to(self.root.resolve()): raise LookupError('导出文件路径无效')
        return path

    def download(self,pid,jid):
        job=self.get(pid,jid)
        if job['status']!='done': raise ValueError('成片尚不可下载')
        return self._output(jid)

    def download_filename(self,pid,jid):
        from app.production.production_stores import store_name
        job=self.get(pid,jid)
        label=_safe_label(job.get('project_name'))
        store=''
        with self.store.connect() as db:
            row=db.execute('SELECT store_id FROM video_project_v2_settings WHERE project_id=?',(pid,)).fetchone()
            if row and row['store_id']:
                store=_safe_label(store_name(row['store_id']), 12)
        rev=f"V{job.get('revision') or 1}"
        stamp=_cn_stamp(job.get('created_at'))
        parts=[p for p in (label, store, rev, stamp) if p]
        return '_'.join(parts) + '.mp4'

    def _update(self,jid,status,progress,stage,error=None,size=None):
        with self.store.connect(True) as db:
            previous=db.execute('SELECT project_id,status,revision FROM video_export_jobs WHERE id=?',(jid,)).fetchone()
            db.execute('UPDATE video_export_jobs SET status=?,progress=?,stage=?,error=?,output_size=?,updated_at=? WHERE id=?',
                (status,progress,stage,error,size,now(),jid))
            if previous and previous['status']!='done' and status=='done' and getattr(self.projects,'visual_feedback',None) is not None:
                self.projects.visual_feedback(db,previous['project_id'],'export',None,dict(export_id=jid,revision=previous['revision'],output_size=size))
        if status in ('done','failed','interrupted'):
            with self.lock:self.completions.setdefault(jid,threading.Event()).set()

    def await_completion(self,pid,jid,timeout=7200):
        """One completion-event wait; no progress queries or FFmpeg polling."""
        with self.lock:
            current=self.get(pid,jid)
            if current['status'] in ('done','failed','interrupted'):return current
            event=self.completions.setdefault(jid,threading.Event())
        if not event.wait(timeout):raise TimeoutError('导出仍未返回最终结果')
        return self.get(pid,jid)

    def _wake(self):
        with self.lock:
            if self.worker is None or not self.worker.is_alive():
                self.worker=threading.Thread(target=self._work,daemon=True,name='video-export')
                self.worker.start()

    def _work(self):
        while True:
            with self.lock:
                with self.store.connect(True) as db:
                    job=db.execute("SELECT * FROM video_export_jobs WHERE status='queued' ORDER BY created_at,id LIMIT 1").fetchone()
                    if job is None:
                        self.worker=None
                        return
                    db.execute("UPDATE video_export_jobs SET status='running',stage='检查原始素材',updated_at=? WHERE id=?",(now(),job['id']))
            jid=job['id']
            try:
                self._render(jid,json.loads(job['snapshot']))
            except Exception as e:
                self._update(jid,'failed',0,'渲染失败',str(e)[-1800:])

    def _render(self,jid,plan):
        paths={}
        for shot in plan['shots']:
            key=shot['asset_id']
            if key not in paths:
                p=self.projects.asset_path(shot['path'])
                if fingerprint(p)!=shot['fingerprint']: raise ValueError(shot['label']+'：原始文件内容已变化，请重新关联正确素材')
                paths[key]=(p,probe(p)['duration_ms'],hdr_to_sdr(source_transfer(p)))
            if shot['source_end_ms']>max(paths[key][1],shot.get('source_duration_ms',0)): raise ValueError(shot['label']+'：实际素材时长不足')
        width,height=plan['width'],plan['height']
        with tempfile.TemporaryDirectory(prefix=jid+'-',dir=self.root) as tmp:
            work=Path(tmp);names=[]
            narration=plan.get('narration')
            speech=None; narration_report=[]
            if narration and narration.get('segments'):
                from app.video import video_narration as voice
                self._update(jid,'running',2,'生成连续自然节奏配音')
                speech,narration_report=voice.build(
                    narration['segments'],self.root.parent/'narration_cache',work,
                    narration.get('voice') or NARRATION_VOICE,narration.get('engine') or 'edge',
                    fit_duration=True,
                )
                spoken_end=voice.speech_end_ms(narration_report)
                if spoken_end > 0 and plan['duration_ms'] >= 6000 and abs((spoken_end + voice.OUTRO_TAIL_MS) - plan['duration_ms']) >= 500:
                    plan = fit_plan_to_duration(plan, spoken_end + voice.OUTRO_TAIL_MS)
            total=plan['total_frames'];done=0
            shots = plan['shots']
            # Tiered cross-dissolve transitions (even 30fps frame counts, clamped safely inside tightened shots):
            t_frames = []
            for i in range(len(shots) - 1):
                tf = transition_frames(shots[i], shots[i + 1])
                cap = max(0, ((min(shots[i]['frames'], shots[i + 1]['frames']) - 4) // 2) * 2)
                t_frames.append(min(tf, cap))
            for i,shot in enumerate(shots):
                name=f'shot-{i:06d}.mp4';names.append(name)
                pre = t_frames[i - 1] // 2 if i > 0 else 0
                post = t_frames[i] // 2 if i < len(shots) - 1 else 0
                count = shot['frames'] + pre + post
                prate = float(shot.get('playback_rate', 1) or 1)
                pre_src_ms = round((pre / FPS) * prate * 1000)
                ss_ms = max(0, shot['source_start_ms'] - pre_src_ms) if pre_src_ms > 0 else shot['source_start_ms']
                avail_s = max(0.05, (paths[shot['asset_id']][1] - ss_ms) / 1000.0)
                needed_s = max((shot['source_end_ms'] - ss_ms) / 1000.0, (count / FPS) * prate)
                duration = min(avail_s, needed_s)
                stage=f"防抖渲染镜头 {i+1}/{len(shots)} · {shot['label']}"
                self._update(jid,'running',min(94,done*95//total),stage)
                tone=paths[shot['asset_id']][2]  # HDR->SDR decode only; SDR sources unchanged
                base_vf=f"trim=duration={duration:.3f},setpts=(PTS-STARTPTS)/{prate:.9f},fps=30,{tone}{fit_filter(width, height, pad=True)}"
                # Gentle 2-pass vidstab stabilization removes handheld micro-shake without cropping subjects.
                stab_filter=''
                if count >= 24:
                    trf = work / f'shot-{i:06d}.trf'
                    try:
                        run([binary('ffmpeg'),'-nostdin','-v','error','-y','-ss',f"{ss_ms/1000:.3f}",'-i',str(paths[shot['asset_id']][0]),
                             '-map','0:v:0','-an','-sn','-dn','-vf',f"{base_vf},vidstabdetect=shakiness=5:accuracy=9:result={trf}",
                             '-frames:v',str(count),'-f','null','-'], 600)
                        if trf.exists() and trf.stat().st_size > 0:
                            stab_filter=f",vidstabtransform=input={trf}:smoothing=10:optzoom=1:zoomspeed=0.05:interpol=bicubic,unsharp=3:3:0.25:3:3:0.0"
                    except Exception:
                        stab_filter=''
                args=[binary('ffmpeg'),'-nostdin','-v','error','-y','-ss',f"{ss_ms/1000:.3f}",'-i',str(paths[shot['asset_id']][0]),
                    '-map','0:v:0','-an','-sn','-dn','-vf',f"{base_vf}{stab_filter},scale=out_range=tv,format=yuv420p,setparams=range=limited,tpad=stop_mode=clone:stop_duration=0.6",
                    '-frames:v',str(count),'-c:v','libx264','-bf','0','-preset','veryfast','-crf','20','-threads','2','-filter_threads','1','-video_track_timescale','30000','-map_metadata','-1','-map_chapters','-1',str(work/name)]
                self._encode(args,work,jid,stage,done,total,count)
                verify_output(work/name,count,width,height)
                done+=shot['frames']
            output=work/'output.mp4'
            if any(t > 0 for t in t_frames):
                self._update(jid,'running',95,'合成柔和叠化转场并校验成片')
                join_with_transitions(work, names, shots, t_frames, total, output)
            else:
                self._update(jid,'running',95,'拼接并校验成片')
                manifest=work/'concat.txt'
                lines=[];cursor=0
                for name,shot in zip(names,shots):
                    end=cursor+shot['frames']
                    micros=round(end*1000000/FPS)-round(cursor*1000000/FPS)
                    lines.append(f"file '{name}'\nduration {micros/1000000:.6f}\n")
                    cursor=end
                manifest.write_text(''.join(lines),encoding='utf-8')
                run([binary('ffmpeg'),'-nostdin','-v','error','-y','-f','concat','-safe','1','-i',str(manifest),'-map','0:v:0','-c','copy','-an','-movflags','+faststart',str(output)],7200)
            verify_output(output,total,width,height)
            # Face-cover stickers are opt-in; skip the whole pass when no shot
            # enabled them, so a clean deliverable costs no detection time.
            from app.video import video_privacy as privacy
            if any((s.get('privacy') or {}).get('auto') is True for s in plan['shots']):
                self._update(jid,'running',96,'检测人脸并添加遮脸贴纸')
                covered=work/'covered.mp4'
                privacy.apply(self.root.parent,plan,output,covered,lambda shot:self.projects.asset_path(shot['path']))
                verify_output(covered,total,width,height);output=covered

            cues=plan.get('captions') or []
            if cues and narration_report:
                from app.video import video_narration as voice
                aligned=voice.aligned_cues(narration_report)
                if aligned:
                    cues=aligned
            cover_img=None
            # Ghost-free cover intro for real videos (>= 3s): 0.45s crisp hold + 0.35s silky upward curtain reveal
            # (100% opaque smoothstep slide-up -> zero alpha ghosting / double-exposure!).
            # Ultra-short test clips (< 3s) keep a compact 3-frame (0.10s) cover so timing/color tests stay exact.
            try:
                from app.video.video_cover import VideoCovers
                cover_src=VideoCovers(self.projects).render_for_canvas(plan['project_id'],width,height)
                if cover_src and cover_src.is_file():
                    cover_img=work/'cover.jpg'
                    cover_img.write_bytes(cover_src.read_bytes())
            except Exception:
                cover_img=None
            def _cover_overlay_graph(base_label):
                if total>=90:
                    hold_s,slide_s=0.45,0.35
                    cframes=int(round((hold_s+slide_s)*FPS))
                    u=f"clip((t-{hold_s:.3f})/{slide_s:.3f},0,1)"
                    y_expr=f"-{height}*(({u})*({u})*(3-2*({u})))"
                    return (
                        f"[1:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
                        f"crop={width}:{height},setsar=1,format=yuv420p,"
                        f"loop=loop={cframes-1}:size=1:start=0,setpts=N/{FPS}/TB[cov];"
                        f"[{base_label}][cov]overlay=x=0:y='{y_expr}':eof_action=pass:shortest=0,format=yuv420p[vout]"
                    )
                return (
                    f"[1:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
                    f"crop={width}:{height},setsar=1,format=yuv420p[cov];"
                    f"[{base_label}][cov]overlay=0:0:enable='lt(n,3)',format=yuv420p[vout]"
                )
            if cues:
                from app.video.video_captions import ass
                from app.shared.subtitle_fonts import subtitle_filter
                self._update(jid,'running',97,'烧录首帧封面与口播字幕' if cover_img else '烧录口播字幕')
                (work/'captions.ass').write_text(ass(cues,plan.get('subtitle_style') or subtitle_default(),width,height),encoding='utf-8')
                captioned=work/'captioned.mp4'
                if cover_img is not None:
                    fgraph=f"[0:v]{subtitle_filter()}[sub];"+_cover_overlay_graph('sub')
                    run([binary('ffmpeg'),'-nostdin','-v','error','-y','-i',output.name,'-i',cover_img.name,
                        '-filter_complex',fgraph,'-map','[vout]','-an','-r',str(FPS),'-frames:v',str(total),
                        '-c:v','libx264','-bf','0','-preset','veryfast','-crf','20','-video_track_timescale','30000','-movflags','+faststart','captioned.mp4'],7200,cwd=str(work))
                else:
                    run([binary('ffmpeg'),'-nostdin','-v','error','-y','-i',output.name,'-map','0:v:0','-an',
                        '-vf',subtitle_filter(),'-frames:v',str(total),
                        '-c:v','libx264','-bf','0','-preset','veryfast','-crf','20','-video_track_timescale','30000','-movflags','+faststart','captioned.mp4'],7200,cwd=str(work))
                verify_output(captioned,total,width,height);output=captioned
            elif cover_img is not None:
                self._update(jid,'running',97,'写入首帧封面')
                with_cover=work/'with_cover.mp4'
                fgraph=_cover_overlay_graph('0:v')
                run([binary('ffmpeg'),'-nostdin','-v','error','-y','-i',output.name,'-i',cover_img.name,
                    '-filter_complex',fgraph,'-map','[vout]','-an','-r',str(FPS),'-frames:v',str(total),
                    '-c:v','libx264','-bf','0','-preset','veryfast','-crf','20','-video_track_timescale','30000','-movflags','+faststart','with_cover.mp4'],7200,cwd=str(work))
                verify_output(with_cover,total,width,height);output=with_cover
            if speech is not None:
                from app.video import video_narration as voice
                self._update(jid,'running',98,'混音合成最终成片')
                music=voice.background_track(self.root.parent/'bgm')
                voiced=work/'voiced.mp4'
                run(voice.mix_args(output,speech,music,plan['duration_ms'])+[str(voiced)],7200)
                verify_output(voiced,total,width,height,audio=True);output=voiced
                cover_note='首帧封面、' if cover_img else ''
                stage=f'已生成带{cover_note}配音和字幕的成片'+('（含背景音乐）' if music else '')
            else:
                stage='已生成带首帧封面和字幕的成片' if (cues and cover_img) else ('已生成带口播字幕的成片' if cues else ('已生成带首帧封面的视频' if cover_img else '已生成静音画面视频'))
            target=self._output(jid);output.replace(target)
            self._update(jid,'done',100,stage,size=target.stat().st_size)

    def _encode(self,args,work,jid,stage,done,total,count):
        # One blocking process completion; report completed-shot boundaries only.
        error=work/'stderr.txt'
        with error.open('wb') as log:
            p=subprocess.Popen(args,stdout=subprocess.DEVNULL,stderr=log,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            try:
                p.wait(timeout=7200)
                if p.returncode: raise ValueError(error.read_text(errors='replace')[-1600:] or 'FFmpeg渲染失败')
            finally:
                if p.returncode is None:p.kill();p.wait()
