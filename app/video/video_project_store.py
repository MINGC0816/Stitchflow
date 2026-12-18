"""Video project planning. Source snapshots are immutable; time is integer ms."""
import math
import json
import re
from app.production.production_store import uid, now
from app.production.production_media import display_metadata
from app.creation.speech_budget import CHARS_PER_SECOND
from app.production.production_stores import STORES,store_id as validate_store,store_name,owns
from app.video.video_story_template import validate as validate_template
from app.video.video_matching_policy import first_person,require_video_material

MAX_TEXT = 12000
MAX_MS = 3600000

class ProjectConflict(ValueError):
    pass


def chars(text):
    return len(re.findall(r'[\u4e00-\u9fffA-Za-z0-9]', text))


def text_input(value, label, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f'{label}不能为空且不能超过{limit}字符')
    return value


def integer(value, label, low=1, high=MAX_MS):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{label}须为{low}～{high}的整数')
    return value


def split_text(text):
    """Preserve every character, including whitespace and punctuation."""
    parts = []
    start = 0
    for i, c in enumerate(text):
        if c in '。！？；!?;\n' or (c in '，、,' and i-start >= 32) or i-start >= 59:
            piece = text[start:i+1]
            if chars(piece):
                parts.append(piece)
                start = i+1
    tail = text[start:]
    if chars(tail):
        parts.append(tail)
    elif parts:
        parts[-1] += tail
    if not parts:
        raise ValueError('文案必须包含可口播的文字')
    return parts


def estimate(text):
    n = chars(text)
    if not n:
        raise ValueError('每个段落必须包含可口播的文字')
    return max(1, round(n * 1000 / CHARS_PER_SECOND))


def slot_durations(duration):
    count = max(1, math.ceil(duration / 5000))
    return [(i+1)*duration//count - i*duration//count for i in range(count)]


class VideoProjectStore:
    def __init__(self, production_store, creative_store):
        self.store, self.creative = production_store, creative_store
        self.asset_root = self.store.filename.parent.resolve()
        with self.store.connect(True) as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS video_projects (
              id TEXT PRIMARY KEY, name TEXT NOT NULL, script TEXT NOT NULL,
              source_session_id TEXT, source_version_id TEXT, source_title TEXT,
              revision INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS video_script_segments (
              id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES video_projects(id) ON DELETE CASCADE,
              position INTEGER NOT NULL, text TEXT NOT NULL, duration_ms INTEGER NOT NULL CHECK(duration_ms>0));
            CREATE INDEX IF NOT EXISTS video_segments_project ON video_script_segments(project_id,position);
            CREATE TABLE IF NOT EXISTS video_shot_slots (
              id TEXT PRIMARY KEY, segment_id TEXT NOT NULL REFERENCES video_script_segments(id) ON DELETE CASCADE,
              position INTEGER NOT NULL, duration_ms INTEGER NOT NULL CHECK(duration_ms>0));
            CREATE INDEX IF NOT EXISTS video_slots_segment ON video_shot_slots(segment_id,position);
            ''')
            db.execute('INSERT OR IGNORE INTO production_migrations VALUES(2,?)', (now(),))
            db.execute('''CREATE TABLE IF NOT EXISTS video_shot_selections (
                slot_id TEXT PRIMARY KEY REFERENCES video_shot_slots(id) ON DELETE CASCADE,
                asset_id TEXT NOT NULL REFERENCES video_assets(id) ON DELETE RESTRICT,
                source_start_ms INTEGER NOT NULL CHECK(source_start_ms>=0),
                source_end_ms INTEGER NOT NULL CHECK(source_end_ms>source_start_ms),
                selection_source TEXT NOT NULL DEFAULT 'manual',
                candidate_source TEXT NOT NULL DEFAULT 'unknown',
                selected_at TEXT NOT NULL)''')
            db.execute('CREATE INDEX IF NOT EXISTS video_selections_asset ON video_shot_selections(asset_id)')
            if 'playback_rate' not in {r[1] for r in db.execute('PRAGMA table_info(video_shot_selections)')}:
                db.execute('ALTER TABLE video_shot_selections ADD COLUMN playback_rate REAL NOT NULL DEFAULT 1')
            db.execute('INSERT OR IGNORE INTO production_migrations VALUES(3,?)', (now(),))
            db.execute('''CREATE TABLE IF NOT EXISTS video_project_v2_settings(
                project_id TEXT PRIMARY KEY REFERENCES video_projects(id) ON DELETE CASCADE,
                aspect_ratio TEXT NOT NULL,speech_rate REAL,time_basis TEXT NOT NULL,
                unresolved_json TEXT NOT NULL DEFAULT '[]')''')
            db.execute('''CREATE TABLE IF NOT EXISTS video_plan_slot_groups(
                slot_id TEXT PRIMARY KEY REFERENCES video_shot_slots(id) ON DELETE CASCADE,
                plan_id TEXT NOT NULL,shot_id TEXT NOT NULL,range_id TEXT,source_duration_ms INTEGER,fingerprint TEXT)''')
            columns={r[1] for r in db.execute('PRAGMA table_info(video_project_v2_settings)')}
            for column in ('store_id','template_id'):
                if column not in columns:db.execute('ALTER TABLE video_project_v2_settings ADD COLUMN '+column+' TEXT')
            if 'subtitle_style' not in columns:db.execute('ALTER TABLE video_project_v2_settings ADD COLUMN subtitle_style TEXT')
            from app.video.video_editor_shots import initialize
            initialize(db)

    def sources(self, query):
        q = str(query.get('q',''))[:200].strip()
        page = integer(int(query.get('page',1)), '页码', 1, 1000000)
        size = 20
        where = '''s.deleted_at IS NULL AND (instr(s.title,?)>0 OR instr(v.content,?)>0 OR ?='')'''
        source = '''creative_v2_sessions s JOIN creative_v2_versions v ON v.session_id=s.session_id AND v.version_id=s.final_version_id'''
        with self.creative.connect() as db:
            total = db.execute(f'SELECT COUNT(*) FROM {source} WHERE {where}', (q,q,q)).fetchone()[0]
            rows = db.execute(f'''SELECT s.session_id,s.title,s.finalized_at,v.version_id,v.number,v.content,v.estimated_seconds
                FROM {source} WHERE {where} ORDER BY s.finalized_at DESC,s.session_id LIMIT ? OFFSET ?''', (q,q,q,size,(page-1)*size))
            items = [dict(r) for r in rows]
        return dict(items=items,total=total,page=page,page_size=size,total_pages=max(1,math.ceil(total/size)))

    def source(self, session_id, version_id):
        # Only the currently confirmed version is eligible to create a new project.
        session = self.creative.session(session_id)
        final = session['final_version']
        if not final or final['version_id'] != version_id:
            raise ProjectConflict('定稿版本已变化，请重新选择当前定稿')
        return dict(session_id=session_id, version_id=version_id, title=session['title'], content=final['content'])

    def _project(self, db, pid):
        p = db.execute('SELECT * FROM video_projects WHERE id=?', (pid,)).fetchone()
        if p is None:
            raise LookupError('视频项目不存在')
        return dict(p)

    def asset_path(self, relative):
        if not isinstance(relative, str) or not relative.startswith('assets/'):
            raise LookupError('素材文件路径无效')
        path = (self.asset_root / relative).resolve()
        if not path.is_relative_to(self.asset_root / 'assets') or not path.is_file():
            raise LookupError('素材文件缺失，请到生产素材库重新关联')
        return path

    def _asset(self, db, identifier):
        row = db.execute('SELECT id,fingerprint,name,path,metadata,category,tags,description,created_at FROM video_assets WHERE id=?', (identifier,)).fetchone()
        if not row:
            raise LookupError('生产素材不存在')
        a = dict(row)
        a['metadata'] = json.loads(a['metadata'])
        a['metadata'].update(display_metadata(a['metadata']))
        a.update(store_id=a['metadata'].get('store_id'),store_name=store_name(a['metadata'].get('store_id')))
        a['tags'] = json.loads(a['tags'])
        try:
            self.asset_path(a['path'])
            self.asset_path(a['metadata'].get('preview') or a['path'])
            a['status'] = 'ready'
        except LookupError:
            a['status'] = 'missing'
        return a

    def asset(self, identifier):
        with self.store.connect() as db:
            return self._asset(db, identifier)

    def candidates(self, pid, slot_id, query):
        # Independent, deterministic provider; browsing is read-only.
        mode = query.get('mode', 'recommended')
        if mode not in ('recommended', 'all'):
            raise ValueError('素材范围无效')
        page = integer(int(query.get('page', 1)), '页码', 1, 1000000)
        size = integer(int(query.get('page_size', 12)), '每页数量', 1, 48)
        q = str(query.get('q', ''))[:200].strip().casefold()
        category = str(query.get('category', ''))[:200]
        tag = str(query.get('tag', ''))[:200]
        orientation = query.get('orientation', '')
        with self.store.connect() as db:
            db.execute('BEGIN')
            slot = db.execute("SELECT t.duration_ms FROM video_shot_slots t JOIN video_script_segments s ON t.segment_id=s.id WHERE t.id=? AND s.project_id=?", (slot_id,pid)).fetchone()
            if not slot:
                raise LookupError('项目中不存在该画面槽位')
            target = slot['duration_ms']
            selected_store=self._view(db,pid).get('store_id')
            used = {r[0] for r in db.execute("SELECT z.asset_id FROM video_shot_selections z JOIN video_shot_slots t ON z.slot_id=t.id JOIN video_script_segments s ON s.id=t.segment_id WHERE s.project_id=? AND t.id<>?", (pid,slot_id))}
            rows = [self._asset(db, r[0]) for r in db.execute('SELECT id FROM video_assets ORDER BY created_at DESC,id')]
            rows=[a for a in rows if owns(a,selected_store) and not first_person(a)]
            facets = {'categories': sorted({a['category'] for a in rows if a['category']}),
                      'tags': sorted({t for a in rows for t in a['tags'] if t})}
            items = []
            for a in rows:
                if not owns(a,selected_store):continue
                a['eligible'] = a['status']=='ready' and a['metadata'].get('duration_ms',0)>=target
                a['used_in_project'] = a['id'] in used
                a['suggested_start_ms'] = 0
                if mode=='recommended' and not a['eligible']:
                    continue
                if category and a['category']!=category or tag and tag not in a['tags']:
                    continue
                if orientation and a['metadata']['orientation'] != orientation:
                    continue
                if q and q not in ' '.join([a['name'],a['description'],a['category'],*a['tags']]).casefold():
                    continue
                items.append(a)
            if mode=='recommended':
                items.sort(key=lambda a: (a['metadata']['orientation'] != 'portrait', a['used_in_project']))
            total=len(items)
            return dict(items=items[(page-1)*size:page*size],total=total,page=page,page_size=size,
                total_pages=max(1,math.ceil(total/size)),library_total=len(rows),facets=facets,
                target_duration_ms=target,provider='fixed_rules' if mode=='recommended' else 'library')

    def _selection(self, db, slot, cache):
        row = db.execute('SELECT * FROM video_shot_selections WHERE slot_id=?', (slot['id'],)).fetchone()
        if row is None:
            return None
        selection = dict(row)
        identifier = selection['asset_id']
        if identifier not in cache:
            cache[identifier] = self._asset(db,identifier)
        selection['asset'] = cache[identifier]
        group=db.execute('SELECT * FROM video_plan_slot_groups WHERE slot_id=?',(slot['id'],)).fetchone()
        if group and group['fingerprint']==cache[identifier]['fingerprint'] and group['source_duration_ms']:
            cache[identifier]['metadata']['duration_ms']=max(cache[identifier]['metadata'].get('duration_ms',0),group['source_duration_ms'])
        selection['status'] = cache[identifier]['status']
        from app.video.video_timing import valid as valid_timing
        if (not valid_timing(selection,slot['duration_ms']) or
                selection['source_end_ms']>cache[identifier]['metadata'].get('duration_ms',0)):
            selection['status'] = 'invalid'
        return selection

    def _save_selection(self, db, slot, body):
        identifier=body.get('asset_id')
        if not isinstance(identifier,str) or not identifier:
            raise ValueError('请选择真实生产素材')
        a = self._asset(db, identifier)
        require_video_material(a)
        ownership=db.execute('SELECT cfg.store_id FROM video_shot_slots t JOIN video_script_segments s ON s.id=t.segment_id LEFT JOIN video_project_v2_settings cfg ON cfg.project_id=s.project_id WHERE t.id=?',(slot['id'],)).fetchone()
        if ownership and not owns(a,ownership['store_id']):raise ValueError('请选择本项目店铺的素材')
        if a['status']!='ready':
            raise ValueError('素材不可用，请到生产素材库重新关联')
        duration=a['metadata'].get('duration_ms',0)
        start=integer(body.get('source_start_ms'),'素材入点',0,duration)
        end=integer(body.get('source_end_ms'),'素材出点',1,duration)
        if end-start!=slot['duration_ms']:
            raise ValueError('素材截取时长必须等于槽位时长')
        source=body.get('candidate_source','unknown')
        if source not in ('unknown','fixed_rules','library','semantic'):
            raise ValueError('候选素材来源无效')
        db.execute("INSERT INTO video_shot_selections(slot_id,asset_id,source_start_ms,source_end_ms,selection_source,candidate_source,selected_at) VALUES(?,?,?,?,?,?,?) ON CONFLICT(slot_id) DO UPDATE SET asset_id=excluded.asset_id,source_start_ms=excluded.source_start_ms,source_end_ms=excluded.source_end_ms,selection_source=excluded.selection_source,candidate_source=excluded.candidate_source,selected_at=excluded.selected_at,playback_rate=1",
            (slot['id'],a['id'],start,end,'manual',source,now()))

    def _view(self, db, pid):
        p = self._project(db,pid)
        segments, total, slot_count = [], 0, 0
        filled_count, ready_count, cache = 0, 0, {}
        for row in db.execute('SELECT * FROM video_script_segments WHERE project_id=? ORDER BY position,id',(pid,)):
            s = dict(row)
            s['start_ms'] = total
            s['end_ms'] = total+s['duration_ms']
            slots, offset = [], 0
            for slot in db.execute('SELECT * FROM video_shot_slots WHERE segment_id=? ORDER BY position,id',(s['id'],)):
                v = dict(slot)
                v.update(offset_ms=offset,start_ms=total+offset,end_ms=total+offset+v['duration_ms'])
                offset += v['duration_ms']
                v['selection'] = self._selection(db,v,cache)
                group=db.execute('SELECT plan_id,shot_id,range_id FROM video_plan_slot_groups WHERE slot_id=?',(v['id'],)).fetchone()
                if group:v.update(shot_group_id=group['shot_id'],plan_id=group['plan_id'],range_id=group['range_id'])
                filled_count += v['selection'] is not None
                ready_count += v['selection'] is not None and v['selection']['status']=='ready'
                slots.append(v)
            if offset != s['duration_ms'] or not slots:
                raise RuntimeError('槽位时间数据不一致')
            s['slots'] = slots
            s['filled_count'] = sum(t['selection'] is not None for t in slots)
            s['ready_count'] = sum(t['selection'] is not None and t['selection']['status']=='ready' for t in slots)
            slot_count += len(slots)
            segments.append(s)
            total = s['end_ms']
        if ''.join(s['text'] for s in segments) != p['script']:
            raise RuntimeError('文案分段与快照不一致')
        p.update(segments=segments,duration_ms=total,slot_count=slot_count,segment_count=len(segments),time_basis='estimated',filled_count=filled_count,ready_count=ready_count)
        config=db.execute('SELECT * FROM video_project_v2_settings WHERE project_id=?',(pid,)).fetchone()
        p.update(aspect_ratio=config['aspect_ratio'] if config else '9:16',speech_rate=config['speech_rate'] if config else None,
            time_basis=config['time_basis'] if config else 'stored_legacy',unresolved_issues=json.loads(config['unresolved_json']) if config else [])
        p.update(store_id=config['store_id'] if config else None,template_id=config['template_id'] if config else None)
        from app.video.video_subtitle_style import validate as subtitle_style
        p['subtitle_style']=subtitle_style(json.loads(config['subtitle_style']) if config and config['subtitle_style'] else {})
        p['store_name']=store_name(p['store_id'])
        from app.video.video_editor_shots import load
        return load(self,db,p)

    def get(self,pid):
        with self.store.connect() as db:
            db.execute('BEGIN')
            return self._view(db,pid)

    def list(self,query):
        q = str(query.get('q',''))[:200].strip()
        page = integer(int(query.get('page',1)), '页码', 1, 1000000)
        size = 20
        with self.store.connect() as db:
            db.execute('BEGIN')
            where = '(instr(name,?)>0 OR ?=\'\')'
            params=(q,q)
            selected_store=validate_store(query.get('store_id'),optional=True)
            if selected_store:
                where+=' AND EXISTS(SELECT 1 FROM video_project_v2_settings cfg WHERE cfg.project_id=p.id AND cfg.store_id=?)';params=(*params,selected_store)
            scope=query.get('scope','')
            if scope not in ('','final','manual','incomplete','complete'):
                raise ValueError('项目筛选无效')
            if scope in ('final','manual'):
                where += ' AND '+('COALESCE(p.source_version_id,\'\')<>\'\'' if scope=='final' else 'COALESCE(p.source_version_id,\'\')=\'\'')
            elif scope in ('incomplete','complete'):
                slots='(SELECT COUNT(*) FROM video_shot_slots t JOIN video_script_segments s ON s.id=t.segment_id WHERE s.project_id=p.id)'
                filled='(SELECT COUNT(*) FROM video_shot_selections z JOIN video_shot_slots t ON t.id=z.slot_id JOIN video_script_segments s ON s.id=t.segment_id WHERE s.project_id=p.id)'
                where += ' AND '+(filled+'<'+slots if scope=='incomplete' else slots+'>0 AND '+filled+'='+slots)
            total = db.execute(f'SELECT COUNT(*) FROM video_projects p WHERE {where}',params).fetchone()[0]
            rows = db.execute(f'''SELECT p.id,p.name,p.source_title,p.source_version_id,p.updated_at,p.revision,
               (SELECT store_id FROM video_project_v2_settings cfg WHERE cfg.project_id=p.id) store_id,
               (SELECT COUNT(*) FROM video_script_segments s WHERE s.project_id=p.id) segment_count,
               (SELECT COALESCE(SUM(duration_ms),0) FROM video_script_segments s WHERE s.project_id=p.id) duration_ms,
               (SELECT COUNT(*) FROM video_shot_slots t JOIN video_script_segments s ON s.id=t.segment_id WHERE s.project_id=p.id) slot_count,
               (SELECT COUNT(*) FROM video_shot_selections z JOIN video_shot_slots t ON t.id=z.slot_id JOIN video_script_segments s ON s.id=t.segment_id WHERE s.project_id=p.id) filled_count
               FROM video_projects p WHERE {where} ORDER BY updated_at DESC,id LIMIT ? OFFSET ?''',(*params,size,(page-1)*size))
            rows = list(rows)
            latest_exports = {}
            if rows:
                has_exports = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='video_export_jobs'").fetchone()
                if has_exports:
                    pids = [r['id'] for r in rows]
                    marks = ','.join('?' * len(pids))
                    exp_rows = db.execute(
                        f"SELECT id,project_id,revision,output_size,created_at FROM video_export_jobs "
                        f"WHERE status='done' AND project_id IN ({marks}) ORDER BY created_at DESC,id DESC",
                        pids,
                    ).fetchall()
                    export_dir = (self.asset_root / 'exports').resolve()
                    for er in exp_rows:
                        pid = er['project_id']
                        if pid in latest_exports:
                            continue
                        jid = er['id']
                        if len(jid) == 32 and all(c in '0123456789abcdef' for c in jid) and (export_dir / f'{jid}.mp4').is_file():
                            latest_exports[pid] = dict(
                                id=jid,
                                revision=er['revision'],
                                output_size=er['output_size'],
                                created_at=er['created_at'],
                                download_url=f'/api/video-projects/{pid}/exports/{jid}/download',
                            )
            return dict(items=[dict(r,store_name=store_name(r['store_id']),latest_export=latest_exports.get(r['id'])) for r in rows],stores=list(STORES),total=total,page=page,page_size=size,total_pages=max(1,math.ceil(total/size)))

    def _slots(self, db, sid, duration):
        for i,d in enumerate(slot_durations(duration)):
            db.execute('INSERT INTO video_shot_slots VALUES(?,?,?,?)',(uid(),sid,i,d))

    def _segment(self, db, pid, pos, text, duration):
        sid=uid()
        db.execute('INSERT INTO video_script_segments VALUES(?,?,?,?,?)',(sid,pid,pos,text,duration))
        self._slots(db,sid,duration)
        return sid

    def create(self,body):
        session_id,version_id=body.get('source_session_id'),body.get('source_version_id')
        if session_id or version_id:
            if not isinstance(session_id,str) or not isinstance(version_id,str):
                raise ValueError('请提供完整定稿引用')
            source=self.source(session_id,version_id)
            script=source['content']
        else:
            source={}
            script=body.get('script')
        script=text_input(script,'文案',MAX_TEXT)
        name=text_input(body.get('name') or source.get('title') or '新视频项目','项目名称',200).strip()
        parts=split_text(script)
        ratio=body.get('aspect_ratio','9:16');rate=body.get('speech_rate',4)
        selected_store=validate_store(body.get('store_id'),optional=True);template=validate_template(body.get('template_id'),optional=True)
        if ratio not in ('9:16','16:9') or type(rate) not in (int,float) or not math.isfinite(rate) or not .5<=rate<=12:raise ValueError('比例或口播速度无效')
        measured_durs=None
        time_basis='specified_duration' if 'duration_ms' in body else 'speech_rate'
        if 'duration_ms' in body:
            total=integer(body['duration_ms'],'项目总时长',len(parts),MAX_MS)
        else:
            import sys
            use_clone=body.get('use_cloned_voice_timing',True) and (bool(body.get('_force_cloned_voice_timing')) or 'unittest' not in sys.modules)
            if use_clone:
                try:
                    from app.video import video_narration as voice
                    measured=voice.measure_segments(parts,self.asset_root)
                except Exception:
                    measured=None
                if measured and len(measured[0])==len(parts) and measured[1]>=len(parts):
                    measured_durs,total=measured
                    time_basis='cloned_voice'
                    ch=chars(script)
                    if ch>0 and total>0:
                        rate=round(max(0.5,min(12.0,ch/(total/1000.0))),2)
            if measured_durs is None:
                total=max(len(parts),round(chars(script)*1000/rate))
        if total>MAX_MS:raise ValueError('项目总时长不能超过60分钟')
        pid=uid()
        with self.store.connect(True) as db:
            ts=now()
            db.execute('''INSERT INTO video_projects(id,name,script,source_session_id,source_version_id,source_title,created_at,updated_at)
                          VALUES(?,?,?,?,?,?,?,?)''',(pid,name,script,source.get('session_id'),source.get('version_id'),source.get('title'),ts,ts))
            db.execute('INSERT INTO video_project_v2_settings(project_id,aspect_ratio,speech_rate,time_basis,unresolved_json) VALUES(?,?,?,?,?)',
                (pid,ratio,rate,time_basis,'[]'))
            db.execute('UPDATE video_project_v2_settings SET store_id=?,template_id=? WHERE project_id=?',(selected_store,template,pid))
            if measured_durs is not None:
                for i,(part,duration) in enumerate(zip(parts,measured_durs)):
                    self._segment(db,pid,i,part,int(duration))
            else:
                previous=0
                for i,part in enumerate(parts):
                    boundary=previous+chars(part)
                    duration=boundary*total//chars(script)-previous*total//chars(script)
                    if duration<=0:raise ValueError('指定总时长不足以保留每个原文段')
                    self._segment(db,pid,i,part,duration)
                    previous=boundary
            return self._view(db,pid)

    def preview_edit(self,pid,body):
        from app.video.video_fast_planning import preview_saved
        from app.video.video_editor_shots import roll_cut, decorate
        with self.store.connect() as db:
            db.execute('BEGIN')
            p=self._view(db,pid)
            if integer(body.get('revision'),'项目版本',1,2**63-2)!=p['revision']:
                raise ProjectConflict('项目已变化，请刷新后重试')
            if body.get('op')=='shot_recommendation':
                return preview_saved(self,db,p,body)
            if body.get('op')=='shot_roll':
                shots=roll_cut(self,db,p,body)
                return dict(project=dict(decorate(self,db,p,shots,True),shots_persisted=False,is_preview=True),revision=p['revision'])
            raise ValueError('不支持预览该操作')

    def mutate(self,pid,body):
        from app.video import video_editor_shots as editor
        with self.store.connect(True) as db:
            p=self._view(db,pid)
            if integer(body.get('revision'),'项目版本',1,2**63-2)!=p['revision']:
                raise ProjectConflict('项目已在其他页面修改，请刷新后重试')
            op=body.get('op')
            if op=='subtitle_style':
                from app.video.video_subtitle_style import validate as subtitle_style
                style=subtitle_style(body.get('style'))
                db.execute('UPDATE video_project_v2_settings SET subtitle_style=? WHERE project_id=?',(json.dumps(style,ensure_ascii=False),pid))
                return self._view(db,pid)
            shot_edit=isinstance(op,str) and op.startswith('shot_')
            if not shot_edit and op not in ('rename','delete','acknowledge_issues') and any(s.get('locked') for s in p['shots']):
                raise ProjectConflict('项目包含已锁定镜头，请在镜头工作台解锁后编辑')
            changed_shots=None;split_before=None
            if shot_edit:
                changed_shots,split_before=editor.edit(self,db,p,body)
                new_total=changed_shots[-1]['end_ms'] if changed_shots else p['duration_ms']
                if new_total!=p['duration_ms']:
                    editor.rescale_segments(db,p,new_total)
                editor.project_slots(db,p,changed_shots)
                if op!='shot_history':editor.record(db,p,p['shots'],changed_shots,op)
            elif op=='rename':
                name=text_input(body.get('name'),'项目名称',200).strip()
                db.execute('UPDATE video_projects SET name=? WHERE id=?',(name,pid))
            elif op=='delete':
                db.execute('DELETE FROM video_projects WHERE id=?',(pid,))
                return {'id':pid,'deleted':True}
            elif op=='acknowledge_issues':
                note=text_input(body.get('note'),'预览/处理说明',1000)
                ids=body.get('issue_ids')
                if not isinstance(ids,list) or not ids or len(set(ids))!=len(ids) or any(i not in {x['id'] for x in p['unresolved_issues']} for i in ids):raise ValueError('处理事项引用无效')
                remaining=[x for x in p['unresolved_issues'] if x['id'] not in ids]
                db.execute('UPDATE video_project_v2_settings SET unresolved_json=? WHERE project_id=?',(json.dumps(remaining,ensure_ascii=False),pid))
            elif op=='project_settings':
                selected_store=validate_store(body.get('store_id',p['store_id']),optional=True)
                template=validate_template(body.get('template_id',p['template_id']),optional=True)
                ratio=body.get('aspect_ratio',p['aspect_ratio']);rate=body.get('speech_rate',p['speech_rate'] or 4)
                if ratio not in ('9:16','16:9') or type(rate) not in (int,float) or not math.isfinite(rate) or not .5<=rate<=12:raise ValueError('比例或速度无效')
                fallback=round(chars(p['script'])*1000/rate) if 'speech_rate' in body and rate!=p['speech_rate'] else p['duration_ms']
                total=integer(body.get('duration_ms',fallback),'总时长',len(p['segments']),MAX_MS)
                if p['filled_count'] and (ratio!=p['aspect_ratio'] or total!=p['duration_ms']):raise ValueError('已有选片；修改总时长/比例请另建项目，避免移动已确认画面')
                if total!=p['duration_ms']:
                    elapsed=0
                    for s in p['segments']:
                        end=elapsed+chars(s['text']);duration=end*total//chars(p['script'])-elapsed*total//chars(p['script'])
                        if duration<=0:raise ValueError('时长不足以保留原文段')
                        db.execute('UPDATE video_script_segments SET duration_ms=? WHERE id=?',(duration,s['id']))
                        db.execute('DELETE FROM video_shot_slots WHERE segment_id=?',(s['id'],));self._slots(db,s['id'],duration);elapsed=end
                db.execute('''INSERT INTO video_project_v2_settings(project_id,aspect_ratio,speech_rate,time_basis,unresolved_json) VALUES(?,?,?,?,?)
                    ON CONFLICT(project_id) DO UPDATE SET aspect_ratio=excluded.aspect_ratio,speech_rate=excluded.speech_rate,time_basis=excluded.time_basis''',
                    (pid,ratio,rate,'specified_duration' if 'duration_ms' in body else 'speech_rate',json.dumps(p['unresolved_issues'],ensure_ascii=False)))
                db.execute('UPDATE video_project_v2_settings SET store_id=?,template_id=? WHERE project_id=?',(selected_store,template,pid))
                if selected_store!=p['store_id'] or template!=p['template_id']:
                    import copy
                    changed_shots=copy.deepcopy(p['shots'])
                    for shot in changed_shots:
                        if shot.get('selection') and not owns(self._asset(db,shot['selection']['asset_id']),selected_store):shot['selection']=None
                        shot.update(options=[],plan_id=None,item_id=None,clip_id=None,visual_group_id=None,visual_conflicts=[])
                    editor.project_slots(db,p,changed_shots)
                    db.execute('DELETE FROM video_editor_recommendations WHERE project_id=?',(pid,))
            else:
                segs=p['segments']
                index=next((i for i,s in enumerate(segs) if s['id']==body.get('segment_id')),None)
                if index is None:
                    raise LookupError('项目中不存在该段落')
                s=segs[index]; sid=s['id']; slots=s['slots']
                if op=='split_segment':
                    if any(t['selection'] for t in slots):
                        raise ValueError('本段已有选片。请先清空本段素材再重新拆分文案，避免丢失已确认的镜头')
                    at=integer(body.get('at'),'拆分位置',1,len(s['text'])-1)
                    a,b=s['text'][:at],s['text'][at:]
                    if not chars(a) or not chars(b):
                        raise ValueError('拆分后两段都必须包含可口播文字')
                    d=s['duration_ms']
                    if d<2: raise ValueError('段落时长不足以拆分')
                    da=max(1,min(d-1,round(d*chars(a)/(chars(a)+chars(b)))))
                    db.execute('UPDATE video_script_segments SET position=position+1 WHERE project_id=? AND position>?',(pid,index))
                    db.execute('UPDATE video_script_segments SET text=?,duration_ms=? WHERE id=?',(a,da,sid))
                    db.execute('DELETE FROM video_shot_slots WHERE segment_id=?',(sid,))
                    self._slots(db,sid,da)
                    self._segment(db,pid,index+1,b,d-da)
                elif op=='merge_segment':
                    if index+1>=len(segs): raise ValueError('没有下一段可合并')
                    nxt=segs[index+1]; duration=s['duration_ms']+nxt['duration_ms']
                    db.execute('UPDATE video_script_segments SET text=?,duration_ms=? WHERE id=?',(s['text']+nxt['text'],duration,sid))
                    db.execute('UPDATE video_shot_slots SET segment_id=?,position=position+? WHERE segment_id=?',(sid,len(slots),nxt['id']))
                    db.execute('DELETE FROM video_script_segments WHERE id=?',(nxt['id'],))
                    db.execute('UPDATE video_script_segments SET position=position-1 WHERE project_id=? AND position>?',(pid,index+1))
                elif op=='segment_duration':
                    duration=integer(body.get('duration_ms'),'段落时长',1,MAX_MS)
                    if p['duration_ms']-s['duration_ms']+duration>MAX_MS: raise ValueError('项目总时长不能超过60分钟')
                    if duration!=s['duration_ms'] and any(t['selection'] for t in slots):
                        raise ValueError('本段已有选片。请先清空本段素材再调整段落时长')
                    if duration<len(slots): raise ValueError('时长小于槽位数量，无法调整')
                    # Keep the existing slots and distribute proportionally, preserving exact total.
                    elapsed=0; previous=0
                    for i,slot in enumerate(slots):
                        elapsed+=slot['duration_ms']
                        boundary=duration if i==len(slots)-1 else max(previous+1,min(duration-(len(slots)-i-1),round(elapsed*duration/s['duration_ms'])))
                        db.execute('UPDATE video_shot_slots SET duration_ms=? WHERE id=?',(boundary-previous,slot['id']))
                        previous=boundary
                    db.execute('UPDATE video_script_segments SET duration_ms=? WHERE id=?',(duration,sid))
                else:
                    j=next((i for i,t in enumerate(slots) if t['id']==body.get('slot_id')),None)
                    if j is None: raise LookupError('该段落中不存在此槽位')
                    t=slots[j]; tid=t['id']
                    if op=='select_asset':
                        self._save_selection(db,t,body)
                        db.execute('DELETE FROM video_plan_slot_groups WHERE slot_id=?',(tid,))
                    elif op=='clear_asset':
                        db.execute('DELETE FROM video_shot_selections WHERE slot_id=?',(tid,))
                        db.execute('DELETE FROM video_plan_slot_groups WHERE slot_id=?',(tid,))
                    elif op=='move_slot':
                        direction=integer(body.get('direction'),'移动方向',-1,1)
                        if direction==0 or not 0<=j+direction<len(slots):
                            raise ValueError('不能跨文案段落移动镜头')
                        nxt=slots[j+direction]
                        db.execute('UPDATE video_shot_slots SET position=? WHERE id=?',(j+direction,tid))
                        db.execute('UPDATE video_shot_slots SET position=? WHERE id=?',(j,nxt['id']))
                    elif op=='split_slot':
                        d=integer(body.get('duration_ms'),'前一槽位时长',1,t['duration_ms']-1)
                        db.execute('UPDATE video_shot_slots SET position=position+1 WHERE segment_id=? AND position>?',(sid,j))
                        db.execute('UPDATE video_shot_slots SET duration_ms=? WHERE id=?',(d,tid))
                        new_id=uid()
                        db.execute('INSERT INTO video_shot_slots VALUES(?,?,?,?)',(new_id,sid,j+1,t['duration_ms']-d))
                        if t['selection']:
                            old=t['selection']; boundary=old['source_start_ms']+round(d*old.get('playback_rate',1))
                            db.execute('UPDATE video_shot_selections SET source_end_ms=? WHERE slot_id=?',(boundary,tid))
                            db.execute('INSERT INTO video_shot_selections(slot_id,asset_id,source_start_ms,source_end_ms,selection_source,candidate_source,selected_at,playback_rate) VALUES(?,?,?,?,?,?,?,?)',
                                (new_id,old['asset_id'],boundary,old['source_end_ms'],old['selection_source'],old['candidate_source'],old['selected_at'],old.get('playback_rate',1)))
                    elif op in ('merge_slot','resize_slots'):
                        if j+1>=len(slots): raise ValueError('没有下一槽位')
                        nxt=slots[j+1]; total=t['duration_ms']+nxt['duration_ms']
                        if op=='merge_slot':
                            a,b=t['selection'],nxt['selection']
                            if a or b:
                                if not (a and b and a['asset_id']==b['asset_id'] and a['source_end_ms']==b['source_start_ms'] and abs(a.get('playback_rate',1)-b.get('playback_rate',1))<.001):
                                    raise ValueError('合并会改变已选画面，请先清空两个槽位，或使用同一素材的连续区间')
                                db.execute('UPDATE video_shot_selections SET source_end_ms=? WHERE slot_id=?',(b['source_end_ms'],tid))
                            db.execute('UPDATE video_shot_slots SET duration_ms=? WHERE id=?',(total,tid))
                            db.execute('DELETE FROM video_shot_slots WHERE id=?',(nxt['id'],))
                            db.execute('UPDATE video_shot_slots SET position=position-1 WHERE segment_id=? AND position>?',(sid,j+1))
                        else:
                            d=integer(body.get('duration_ms'),'前一槽位时长',1,total-1)
                            if d!=t['duration_ms'] and (t['selection'] or nxt['selection']):
                                raise ValueError('相邻槽位已有选片，请先清空相关素材再调整时长')
                            db.execute('UPDATE video_shot_slots SET duration_ms=? WHERE id=?',(d,tid))
                            db.execute('UPDATE video_shot_slots SET duration_ms=? WHERE id=?',(total-d,nxt['id']))
                    else: raise ValueError('不支持的编辑操作')
            db.execute('UPDATE video_projects SET revision=revision+1,updated_at=? WHERE id=?',(now(),pid))
            if changed_shots is not None:
                editor.save(db,dict(p,revision=p['revision']+1),changed_shots)
                if split_before is not None:
                    db.execute('INSERT INTO video_editor_events VALUES(?,?,?,?,?,?)',(uid(),pid,p['revision']+1,'split',json.dumps([editor.compact(s) for s in split_before],ensure_ascii=False),now()))
            elif p['shots_persisted'] and op in ('rename','acknowledge_issues'):
                editor.save(db,dict(p,revision=p['revision']+1),p['shots'])
            updated = self._view(db,pid)
            if getattr(self,'visual_feedback',None) is not None:
                self.visual_feedback(db,pid,op,p,dict(updated,review_note=note) if op=='acknowledge_issues' else updated)
            return updated
