"""Stage 07 persistent, append-only analysis versions in an isolated SQLite DB."""
import json
from app.shared.visual_knowledge_migration import migrate
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import uuid4


def now():
    return datetime.now(timezone.utc).isoformat()


def dump(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


class ReferenceAVStore:
    def __init__(self, path):
        self.path = path
        with self.db() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS av_analysis_runs (
                run_id TEXT PRIMARY KEY, video_id TEXT NOT NULL, parent_id TEXT,
                config_json TEXT NOT NULL, cuts_json TEXT, status TEXT NOT NULL,
                stage TEXT NOT NULL, error TEXT, created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL, result_json TEXT
            );
            CREATE TABLE IF NOT EXISTS av_evidence_v2 (
                run_id TEXT PRIMARY KEY REFERENCES av_analysis_runs(run_id), body TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS av_learning_v2_results (
                learning_id TEXT PRIMARY KEY REFERENCES av_learning_runs(learning_id),
                body TEXT NOT NULL, original_body TEXT NOT NULL, model_json TEXT NOT NULL,
                input_json TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS av_runs_video ON av_analysis_runs(video_id, created_at DESC);
            CREATE TABLE IF NOT EXISTS av_source_snapshots (
                run_id TEXT PRIMARY KEY REFERENCES av_analysis_runs(run_id), body TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS av_shots (
                run_id TEXT REFERENCES av_analysis_runs(run_id), shot_id TEXT,
                start_ms INTEGER NOT NULL, end_ms INTEGER NOT NULL, PRIMARY KEY(run_id,shot_id)
            );
            CREATE TABLE IF NOT EXISTS av_frames (
                run_id TEXT REFERENCES av_analysis_runs(run_id), frame_id TEXT, shot_id TEXT NOT NULL,
                timestamp_ms INTEGER NOT NULL, frame_index INTEGER NOT NULL, PRIMARY KEY(run_id,frame_id)
            );
            CREATE TABLE IF NOT EXISTS av_alignments (
                run_id TEXT REFERENCES av_analysis_runs(run_id), shot_id TEXT, segment_id TEXT,
                start_ms INTEGER NOT NULL, end_ms INTEGER NOT NULL, PRIMARY KEY(run_id,shot_id,segment_id)
            );
            CREATE TABLE IF NOT EXISTS av_learning_runs (
                learning_id TEXT PRIMARY KEY, preprocess_id TEXT NOT NULL REFERENCES av_analysis_runs(run_id),
                video_id TEXT NOT NULL, status TEXT NOT NULL, stage TEXT NOT NULL, error TEXT,
                model_name TEXT NOT NULL, prompt_version TEXT NOT NULL, images_count INTEGER,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS av_learning_preprocess ON av_learning_runs(preprocess_id,created_at DESC);
            CREATE TABLE IF NOT EXISTS av_visual_segments (
                learning_id TEXT NOT NULL REFERENCES av_learning_runs(learning_id),
                segment_id TEXT NOT NULL, body TEXT NOT NULL, original_body TEXT NOT NULL,
                PRIMARY KEY(learning_id,segment_id)
            );
            CREATE TABLE IF NOT EXISTS av_expression_cases (
                learning_id TEXT NOT NULL REFERENCES av_learning_runs(learning_id),
                case_id TEXT NOT NULL, body TEXT NOT NULL, original_body TEXT NOT NULL,
                PRIMARY KEY(learning_id,case_id)
            );
            -- Independent visual understanding runs.  These tables are kept
            -- separate from the joint learning tables so a visual-only pass
            -- can be retried and reviewed without changing the AV result.
            CREATE TABLE IF NOT EXISTS av_visual_runs (
                visual_run_id TEXT PRIMARY KEY,
                source_run_id TEXT NOT NULL REFERENCES av_analysis_runs(run_id),
                model_json TEXT NOT NULL, plan_json TEXT NOT NULL,
                algorithm_version TEXT NOT NULL, status TEXT NOT NULL,
                stage TEXT NOT NULL, error TEXT, created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS av_visual_source ON av_visual_runs(source_run_id,created_at DESC);
            CREATE TABLE IF NOT EXISTS av_visual_shots (
                visual_run_id TEXT NOT NULL REFERENCES av_visual_runs(visual_run_id),
                shot_id TEXT NOT NULL, windows_json TEXT NOT NULL,
                review_status TEXT NOT NULL DEFAULT 'unreviewed',
                correction_text TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL,
                PRIMARY KEY(visual_run_id,shot_id)
            );
            -- User-facing batch orchestration.  Child analysis and learning
            -- runs remain append-only; this table only records the scope and
            -- the small exception summary shown to the user.
            CREATE TABLE IF NOT EXISTS av_batch_runs (
                batch_id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL,
                stage TEXT NOT NULL, video_ids_json TEXT NOT NULL,
                config_json TEXT NOT NULL, learn INTEGER NOT NULL DEFAULT 1,
                total INTEGER NOT NULL, completed INTEGER NOT NULL DEFAULT 0,
                skipped INTEGER NOT NULL DEFAULT 0, failed_json TEXT NOT NULL DEFAULT '[]',
                error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS av_batch_created ON av_batch_runs(created_at DESC);
            ''')
        migrate(self.path)

    @contextmanager
    def db(self):
        db=sqlite3.connect(self.path,timeout=20)
        db.row_factory=sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('PRAGMA journal_mode=WAL')
            with db: yield db
        finally: db.close()

    def recover(self):
        with self.db() as db:
            db.execute("UPDATE av_analysis_runs SET status='interrupted',stage='服务已重启，可重新执行',updated_at=? WHERE status IN ('queued','running')",(now(),))
            db.execute("UPDATE av_learning_runs SET status='interrupted',stage='服务已重启，请重新发起学习',updated_at=? WHERE status IN ('queued','running')",(now(),))
            db.execute("UPDATE av_visual_runs SET status='interrupted',stage='服务已重启，请重新发起视觉理解',updated_at=? WHERE status IN ('queued','running')",(now(),))
            db.execute("UPDATE av_batch_runs SET status='interrupted',stage='服务已重启，可重新处理失败项',updated_at=? WHERE status IN ('queued','running')",(now(),))

    def batch_create(self, kind, video_ids, config, learn=True):
        ids_json=dump(list(video_ids)); config_json=dump(config)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            active=db.execute('''SELECT batch_id FROM av_batch_runs
                WHERE kind=? AND status IN ('queued','running')
                  AND video_ids_json=? AND config_json=? AND learn=?
                ORDER BY created_at DESC LIMIT 1''',(kind,ids_json,config_json,int(bool(learn)))).fetchone()
            if active:return active[0],True
            bid=uuid4().hex; stamp=now()
            db.execute('''INSERT INTO av_batch_runs
                (batch_id,kind,status,stage,video_ids_json,config_json,learn,total,completed,skipped,failed_json,error,created_at,updated_at)
                VALUES(?,?,?,'等待批量处理',?,?,?,?,0,0,'[]',NULL,?,?)''',
                (bid,kind,'queued',ids_json,config_json,int(bool(learn)),len(video_ids),stamp,stamp))
            return bid,False

    @staticmethod
    def parse_batch(row):
        obj=dict(row)
        obj['video_ids']=json.loads(obj.pop('video_ids_json'))
        obj['config']=json.loads(obj.pop('config_json'))
        obj['failed']=json.loads(obj.pop('failed_json') or '[]')
        obj['learn']=bool(obj['learn'])
        return obj

    def batch_get(self, batch_id):
        with self.db() as db:
            row=db.execute('SELECT * FROM av_batch_runs WHERE batch_id=?',(batch_id,)).fetchone()
            if row is None:raise LookupError('批量任务不存在')
            return self.parse_batch(row)

    def task_history(self, limit=100):
        """Return a compact, cross-stage task list for the reference workspace."""
        rows=[]
        limit=-1 if limit is None else limit
        with self.db() as db:
            for row in db.execute('SELECT batch_id,status,stage,error,total,completed,skipped,failed_json,created_at,updated_at,video_ids_json FROM av_batch_runs ORDER BY created_at DESC LIMIT ?', (limit,)):
                item=dict(row);item.pop('video_ids_json',None);failed=json.loads(item.pop('failed_json') or '[]')
                item.update(kind='batch',label='批量准备参考库',object_id='',failed=failed,detail=f"{item['completed']+item['skipped']+len(failed)}/{item['total']} · 完成 {item['completed']} · 跳过 {item['skipped']} · 异常 {len(failed)}")
                rows.append(item)
            for row in db.execute('SELECT run_id,video_id,status,stage,error,created_at,updated_at FROM av_analysis_runs ORDER BY created_at DESC LIMIT ?', (limit,)):
                item=dict(row);item.update(kind='preprocess',label='参考视频预处理',object_id=item['video_id'],detail='');rows.append(item)
            for row in db.execute('SELECT learning_id,video_id,status,stage,error,created_at,updated_at FROM av_learning_runs ORDER BY created_at DESC LIMIT ?', (limit,)):
                item=dict(row);item.update(kind='learning',label='音画学习',object_id=item['video_id'],detail='');rows.append(item)
            for row in db.execute('''SELECT v.visual_run_id,a.video_id,v.status,v.stage,v.error,v.created_at,v.updated_at
                                    FROM av_visual_runs v LEFT JOIN av_analysis_runs a ON a.run_id=v.source_run_id
                                    ORDER BY v.created_at DESC LIMIT ?''', (limit,)):
                item=dict(row);item.update(kind='visual',label='画面知识',object_id=item.pop('video_id') or '',detail='');rows.append(item)
        rows.sort(key=lambda item:item.get('created_at') or '',reverse=True)
        return rows if limit==-1 else rows[:limit]

    def task_snapshot_titles(self, video_ids):
        """Recover real historical titles without reading media files or changing tasks."""
        names={}
        if not video_ids:return names
        with self.db() as db:
            for offset in range(0,len(video_ids),500):
                chunk=video_ids[offset:offset+500]
                marks=','.join('?' for _ in chunk)
                rows=db.execute(f'''SELECT a.video_id,s.body FROM av_source_snapshots s
                    JOIN av_analysis_runs a ON a.run_id=s.run_id
                    WHERE a.video_id IN ({marks}) ORDER BY a.created_at DESC,a.run_id DESC''',chunk)
                for row in rows:
                    vid=str(row['video_id'])
                    if vid in names:continue
                    try:
                        title=json.loads(row['body']).get('source',{}).get('title')
                        if isinstance(title,str) and title.strip():names[vid]=title.strip()
                    except (ValueError,TypeError,AttributeError):
                        continue
                    if all(vid in names for vid in chunk):break
        return names

    def batch_update(self, batch_id, **changes):
        allowed={'status','stage','completed','skipped','failed','error'}
        if set(changes)-allowed:raise ValueError('批量任务字段无效')
        values=[];sets=[]
        for key,value in changes.items():
            column='failed_json' if key=='failed' else key
            sets.append(column+'=?');values.append(dump(value) if key=='failed' else value)
        if not sets:return
        sets.append('updated_at=?');values.append(now());values.append(batch_id)
        with self.db() as db:
            db.execute('UPDATE av_batch_runs SET '+','.join(sets)+' WHERE batch_id=?',values)

    def create(self,video_id,config,parent=None,cuts=None):
        # Serialize check + insert even across HTTP request threads.
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            active=db.execute("SELECT run_id FROM av_analysis_runs WHERE video_id=? AND status IN ('queued','running')",(video_id,)).fetchone()
            if active:
                if cuts is not None: raise ValueError('该视频已有处理任务，请完成后再保存人工边界')
                return active[0],True
            rid=uuid4().hex
            stamp=now()
            db.execute('INSERT INTO av_analysis_runs VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                       (rid,video_id,parent,dump(config),dump(cuts) if cuts is not None else None,'queued','等待处理',None,stamp,stamp,None))
            return rid,False

    def update(self,rid,status,stage,error=None):
        with self.db() as db:
            db.execute('UPDATE av_analysis_runs SET status=?,stage=?,error=?,updated_at=? WHERE run_id=?',(status,stage,error,now(),rid))

    def finish(self,rid,snapshot,result,shots,frames,alignments,evidence=None):
        with self.db() as db:
            db.execute('INSERT INTO av_source_snapshots(run_id,body) VALUES(?,?)',(rid,dump(snapshot)))
            db.executemany('INSERT INTO av_shots(run_id,shot_id,start_ms,end_ms) VALUES(?,?,?,?)',[(rid,s['shot_id'],s['start_ms'],s['end_ms']) for s in shots])
            db.executemany('INSERT INTO av_frames(run_id,frame_id,shot_id,timestamp_ms,frame_index) VALUES(?,?,?,?,?)',[(rid,f['frame_id'],f['shot_id'],f['timestamp_ms'],f['frame_index']) for f in frames])
            db.executemany('INSERT INTO av_alignments(run_id,shot_id,segment_id,start_ms,end_ms) VALUES(?,?,?,?,?)',[(rid,a['shot_id'],a['segment_id'],a['start_ms'],a['end_ms']) for a in alignments])
            if evidence is not None:
                db.execute('INSERT INTO av_evidence_v2(run_id,body) VALUES(?,?)',(rid,dump(evidence)))
            db.execute("UPDATE av_analysis_runs SET status='done',stage='预处理完成',result_json=?,updated_at=? WHERE run_id=?",(dump(result),now(),rid))

    @staticmethod
    def parse(row):
        d=dict(row)
        for name in ('config','cuts','result'):
            if name+'_json' in d:
                v=d.pop(name+'_json'); d[name]=json.loads(v) if v is not None else None
        return d

    def get(self,rid):
        with self.db() as db:
            row=db.execute('SELECT * FROM av_analysis_runs WHERE run_id=?',(rid,)).fetchone()
            if row is None: raise LookupError('分析任务不存在')
            d=self.parse(row)
            if d['status']=='done':
                d['snapshot']=json.loads(db.execute('SELECT body FROM av_source_snapshots WHERE run_id=?',(rid,)).fetchone()[0])
                d['shots']=[dict(r, duration_ms=r['end_ms']-r['start_ms']) for r in db.execute('SELECT shot_id,start_ms,end_ms FROM av_shots WHERE run_id=? ORDER BY start_ms',(rid,))]
                d['frames']=[dict(r) for r in db.execute('SELECT frame_id,shot_id,timestamp_ms,frame_index FROM av_frames WHERE run_id=? ORDER BY frame_index',(rid,))]
                if d['result'].get('algorithm_version') == 'v2.0.preprocess':
                    evidence=db.execute('SELECT body FROM av_evidence_v2 WHERE run_id=?',(rid,)).fetchone()
                    if evidence is None: raise ValueError('V2帧清单缺失')
                    d['evidence']=json.loads(evidence[0])
                    d['frames']=d['evidence']['frames']
                d['alignments']=[dict(r,duration_ms=r['end_ms']-r['start_ms']) for r in db.execute('SELECT shot_id,segment_id,start_ms,end_ms FROM av_alignments WHERE run_id=? ORDER BY start_ms,shot_id,segment_id',(rid,))]
            return d

    def history(self,video_id):
        with self.db() as db:
            return [self.parse(r) for r in db.execute('SELECT run_id,video_id,parent_id,config_json,status,stage,error,created_at,updated_at FROM av_analysis_runs WHERE video_id=? ORDER BY created_at DESC LIMIT 100',(video_id,))]

    def latest(self, ids):
        if not ids: return {}
        with self.db() as db:
            marks=','.join('?' for _ in ids)
            rows=db.execute(f'''SELECT run_id,video_id,status,stage,created_at FROM av_analysis_runs r
                WHERE video_id IN ({marks}) AND run_id=(SELECT run_id FROM av_analysis_runs x WHERE x.video_id=r.video_id ORDER BY created_at DESC LIMIT 1)''',ids)
            return {r['video_id']:dict(r) for r in rows}

    # Stage 08: all model runs are append-only. Human edits change only the
    # reviewed body; original_body preserves model output for provenance.
    def latest_learning(self,preprocess_ids):
        if not preprocess_ids:return {}
        marks=','.join('?' for _ in preprocess_ids)
        with self.db() as db:
            rows=db.execute(f'''SELECT r.learning_id,r.preprocess_id,r.status,r.stage,r.error,
                r.created_at,COALESCE(json_array_length(v.body,'$.cases'),
                (SELECT COUNT(*) FROM av_expression_cases c WHERE c.learning_id=r.learning_id)) AS case_count
                FROM av_learning_runs r LEFT JOIN av_learning_v2_results v USING(learning_id)
                WHERE r.preprocess_id IN ({marks}) ORDER BY r.created_at DESC,r.rowid DESC''',preprocess_ids)
            result={}
            for row in rows:result.setdefault(row['preprocess_id'],dict(row))
            return result

    def learning_create(self,preprocess_id,video_id,model_name,prompt_version):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            active=db.execute("SELECT learning_id FROM av_learning_runs WHERE preprocess_id=? AND status IN ('queued','running')",(preprocess_id,)).fetchone()
            if active:return active[0],True
            lid=uuid4().hex; stamp=now()
            db.execute('INSERT INTO av_learning_runs (learning_id,preprocess_id,video_id,status,stage,model_name,prompt_version,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)',
                       (lid,preprocess_id,video_id,'queued','等待联合分析',model_name,prompt_version,stamp,stamp))
            return lid,False

    def learning_update(self,lid,status,stage,error=None):
        with self.db() as db:
            db.execute('UPDATE av_learning_runs SET status=?,stage=?,error=?,updated_at=? WHERE learning_id=?',
                       (status,stage,error,now(),lid))

    def learning_finish(self,lid,visuals,cases,images_count):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT status FROM av_learning_runs WHERE learning_id=?',(lid,)).fetchone()
            if row is None or row[0]!='running':raise ValueError('学习任务状态已变化，不能提交结果')
            db.executemany('INSERT INTO av_visual_segments (learning_id,segment_id,body,original_body) VALUES (?,?,?,?)',
                           [(lid,v['segment_id'],dump(v),dump(v)) for v in visuals])
            db.executemany('INSERT INTO av_expression_cases (learning_id,case_id,body,original_body) VALUES (?,?,?,?)',
                           [(lid,c['case_id'],dump(c),dump(c)) for c in cases])
            db.execute("UPDATE av_learning_runs SET status='done',stage='联合学习完成',error=NULL,images_count=?,updated_at=? WHERE learning_id=?",
                       (images_count,now(),lid))

    def learning_get(self,lid):
        with self.db() as db:
            row=db.execute('SELECT * FROM av_learning_runs WHERE learning_id=?',(lid,)).fetchone()
            if row is None:raise LookupError('音画学习任务不存在')
            obj=dict(row)
            if obj['prompt_version']=='v2.0.reference':
                saved=db.execute('SELECT * FROM av_learning_v2_results WHERE learning_id=?',(lid,)).fetchone()
                if saved is None:raise ValueError('V2学习输入记录缺失')
                obj.update(model=json.loads(saved['model_json']),input=json.loads(saved['input_json']),
                           revision=saved['revision'],result=json.loads(saved['body']),
                           original_result=json.loads(saved['original_body']))
                return obj
            if obj['status']=='done':
                obj['visual_segments']=[json.loads(r[0]) for r in db.execute('SELECT body FROM av_visual_segments WHERE learning_id=? ORDER BY segment_id',(lid,))]
                obj['av_cases']=[json.loads(r[0]) for r in db.execute('SELECT body FROM av_expression_cases WHERE learning_id=? ORDER BY case_id',(lid,))]
            return obj

    def learning_create_v2(self,preprocess_id,video_id,model,input_snapshot):
        from app.shared.visual_model import v2_model_snapshot
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            active=db.execute("SELECT learning_id FROM av_learning_runs WHERE preprocess_id=? AND status IN ('queued','running')",(preprocess_id,)).fetchone()
            if active:return active[0],True
            lid=uuid4().hex;stamp=now()
            db.execute('''INSERT INTO av_learning_runs
                (learning_id,preprocess_id,video_id,status,stage,model_name,prompt_version,created_at,updated_at)
                VALUES(?,?,?,'queued','等待完整参考学习',?,'v2.0.reference',?,?)''',
                (lid,preprocess_id,video_id,model['model'],stamp,stamp))
            db.execute('''INSERT INTO av_learning_v2_results
                (learning_id,body,original_body,model_json,input_json,revision,created_at,updated_at)
                VALUES(?,'{}','{}',?,?,1,?,?)''',(lid,dump(v2_model_snapshot(model)),dump(input_snapshot),stamp,stamp))
            return lid,False

    def learning_finish_v2(self,lid,result):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT status,prompt_version FROM av_learning_runs WHERE learning_id=?',(lid,)).fetchone()
            if row is None or tuple(row)!=('running','v2.0.reference'):raise ValueError('V2学习状态变化，不可提交')
            db.execute('UPDATE av_learning_v2_results SET body=?,original_body=?,updated_at=? WHERE learning_id=?',
                       (dump(result),dump(result),now(),lid))
            db.execute("UPDATE av_learning_runs SET status='done',stage='完整参考学习完成',images_count=?,updated_at=?,error=NULL WHERE learning_id=?",
                       (len(result['evidence_manifest']),now(),lid))

    def learning_edit_v2(self,lid,record_id,changes):
        from app.reference_av.reference_experiences_v2 import FIELDS,text
        if not isinstance(changes,dict) or not changes or set(changes)-set((*FIELDS,'review_status','expected_revision')):
            raise ValueError('V2案例修订字段无效')
        if set(changes)=={'expected_revision'}:raise ValueError('缺少修订内容')
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT * FROM av_learning_v2_results WHERE learning_id=?',(lid,)).fetchone()
            status=db.execute('SELECT status FROM av_learning_runs WHERE learning_id=?',(lid,)).fetchone()
            if row is None or status is None:raise LookupError('V2学习不存在')
            if status[0]!='done':raise ValueError('仅可修订已完成学习')
            if type(changes.get('expected_revision')) is not int or changes['expected_revision']!=row['revision']:
                raise ValueError('学习结果版本已变化，请刷新后重试')
            result=json.loads(row['body']);case=next((c for c in result['cases'] if c['case_id']==record_id),None)
            if case is None:raise LookupError('V2案例不存在')
            for key,value in changes.items():
                if key=='expected_revision':continue
                if key=='review_status':
                    if value not in ('candidate','verified','rejected','withdrawn'):raise ValueError('V2审核状态无效')
                    case[key]=value
                else:case[key]=text(value,empty=key=='applicability')
            db.execute('UPDATE av_learning_v2_results SET body=?,revision=revision+1,updated_at=? WHERE learning_id=?',
                       (dump(result),now(),lid))
            return dict(case,revision=row['revision']+1)

    def learning_history(self,preprocess_id):
        with self.db() as db:
            return [dict(r) for r in db.execute('SELECT learning_id,preprocess_id,status,stage,error,model_name,prompt_version,images_count,created_at,updated_at FROM av_learning_runs WHERE preprocess_id=? ORDER BY created_at DESC, rowid DESC LIMIT 30',(preprocess_id,))]

    def learning_edit(self,lid,kind,record_id,changes):
        if kind=='visual':
            table,id_col='av_visual_segments','segment_id'
            allowed={'visual_facts':1500,'visual_role':240,'matching_intents':None,
                     'transferable_experience':1500,
                     'actions':None,'scene':400,'review_status':None}
        elif kind=='case':
            table,id_col='av_expression_cases','case_id'
            allowed={'expression_intent':1500,'reason':1500,'transferable_experience':1500,'visual_method':1800,'review_status':None}
        else:raise ValueError('不支持的修正对象')
        if not isinstance(changes,dict) or not changes or set(changes)-set(allowed):
            raise ValueError('修正字段无效')
        for field,value in changes.items():
            if field=='review_status':
                if value not in ('candidate','verified','rejected'):raise ValueError('审核状态无效')
            elif field=='actions':
                if not isinstance(value,list) or len(value)>12 or any(not isinstance(v,str) or not v.strip() or len(v)>80 for v in value):
                    raise ValueError('动作列表无效')
            elif field=='matching_intents':
                if not isinstance(value,list) or len(value)>12 or any(not isinstance(v,str) or not v.strip() or len(v)>80 for v in value):
                    raise ValueError('可匹配意图无效')
            elif not isinstance(value,str) or len(value)>allowed[field] or (field!='scene' and not value.strip()):
                raise ValueError('修正文本无效')
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            status=db.execute('SELECT status FROM av_learning_runs WHERE learning_id=?',(lid,)).fetchone()
            if status is None:raise LookupError('学习任务不存在')
            if status[0]!='done':raise ValueError('只能修正已完成的学习结果')
            row=db.execute(f'SELECT body FROM {table} WHERE learning_id=? AND {id_col}=?',(lid,record_id)).fetchone()
            if row is None:raise LookupError('指定案例或视觉片段不存在')
            body=json.loads(row[0]);body.update(changes)
            db.execute(f'UPDATE {table} SET body=? WHERE learning_id=? AND {id_col}=?',(dump(body),lid,record_id))
            return body

    # Independent visual understanding ---------------------------------
    def visual_create(self,source_run_id,model_snapshot,plan,algorithm_version='stage08.visual.4'):
        """Create an append-only visual run and its ordered window plan."""
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            active=db.execute("SELECT visual_run_id FROM av_visual_runs WHERE source_run_id=? AND status IN ('queued','running')",(source_run_id,)).fetchone()
            if active:return active[0],True
            plan_json=dump(plan);model_json=dump(model_snapshot)
            existing=db.execute('''SELECT visual_run_id FROM av_visual_runs
                WHERE source_run_id=? AND model_json=? AND plan_json=? AND algorithm_version=? AND status='done'
                ORDER BY created_at DESC LIMIT 1''',(source_run_id,model_json,plan_json,algorithm_version)).fetchone()
            if existing:return existing[0],True
            rid=uuid4().hex; stamp=now()
            shots={}
            for window in plan:
                shots.setdefault(window['shot_id'],[]).append(dict(window,status='queued'))
            db.execute('''INSERT INTO av_visual_runs
                (visual_run_id,source_run_id,model_json,plan_json,algorithm_version,status,stage,error,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?)''',
                (rid,source_run_id,model_json,plan_json,algorithm_version,'queued','等待视觉理解',None,stamp,stamp))
            db.executemany('''INSERT INTO av_visual_shots
                (visual_run_id,shot_id,windows_json,review_status,correction_text,updated_at)
                VALUES(?,?,?,'unreviewed','',?)''',
                [(rid,sid,dump(windows),stamp) for sid,windows in shots.items()])
            return rid,False

    def visual_update(self,visual_run_id,status,stage,error=None):
        with self.db() as db:
            db.execute('UPDATE av_visual_runs SET status=?,stage=?,error=?,updated_at=? WHERE visual_run_id=?',
                       (status,stage,error,now(),visual_run_id))

    def visual_window_done(self,visual_run_id,shot_id,window_id,result):
        """Persist each successful window so a later retry resumes safely."""
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT windows_json FROM av_visual_shots WHERE visual_run_id=? AND shot_id=?',
                           (visual_run_id,shot_id)).fetchone()
            if row is None:raise LookupError('视觉镜头不存在')
            windows=json.loads(row[0]); target=next((w for w in windows if w.get('window_id')==window_id),None)
            if target is None:raise LookupError('视觉窗口不存在')
            target.update(result)
            target['status']='done'
            db.execute('UPDATE av_visual_shots SET windows_json=?,updated_at=? WHERE visual_run_id=? AND shot_id=?',
                       (dump(windows),now(),visual_run_id,shot_id))

    @staticmethod
    def _visual_summary(row,shots):
        windows=[w for shot in shots for w in shot['windows']]
        return dict(total_windows=len(windows),completed_windows=sum(w.get('status')=='done' for w in windows))

    def visual_get(self,visual_run_id):
        with self.db() as db:
            row=db.execute('SELECT * FROM av_visual_runs WHERE visual_run_id=?',(visual_run_id,)).fetchone()
            if row is None:raise LookupError('视觉理解任务不存在')
            obj=dict(row)
            obj['model']=json.loads(obj.pop('model_json'))
            obj['plan']=json.loads(obj.pop('plan_json'))
            shots=[]
            for r in db.execute('SELECT shot_id,windows_json,review_status,correction_text,updated_at FROM av_visual_shots WHERE visual_run_id=? ORDER BY shot_id',(visual_run_id,)):
                shots.append(dict(shot_id=r['shot_id'],windows=json.loads(r['windows_json']),
                                  review_status=r['review_status'],correction_text=r['correction_text'],updated_at=r['updated_at']))
            obj['shots']=shots
            obj.update(self._visual_summary(obj,shots))
            return obj

    def visual_history(self,source_run_id):
        with self.db() as db:
            ids=[r[0] for r in db.execute('SELECT visual_run_id FROM av_visual_runs WHERE source_run_id=? ORDER BY created_at DESC LIMIT 30',(source_run_id,))]
        result=[]
        for rid in ids:
            item=self.visual_get(rid)
            result.append({k:item[k] for k in ('visual_run_id','source_run_id','algorithm_version','status','stage','error','created_at','updated_at','total_windows','completed_windows')})
        return result

    def visual_review(self,visual_run_id,shot_id,review_status,correction_text=''):
        if review_status not in ('unreviewed','confirmed','corrected'):
            raise ValueError('视觉审核状态无效')
        correction_text=str(correction_text or '').strip()
        if review_status=='corrected' and not correction_text:
            raise ValueError('人工修正需要填写说明')
        if len(correction_text)>1200:raise ValueError('人工修正说明过长')
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            status=db.execute('SELECT status FROM av_visual_runs WHERE visual_run_id=?',(visual_run_id,)).fetchone()
            if status is None:raise LookupError('视觉理解任务不存在')
            if status[0]!='done':raise ValueError('只能审核已完成的视觉理解结果')
            row=db.execute('SELECT shot_id,windows_json,review_status,correction_text,updated_at FROM av_visual_shots WHERE visual_run_id=? AND shot_id=?',(visual_run_id,shot_id)).fetchone()
            if row is None:raise ValueError('视觉镜头不存在')
            stamp=now()
            db.execute('UPDATE av_visual_shots SET review_status=?,correction_text=?,updated_at=? WHERE visual_run_id=? AND shot_id=?',
                       (review_status,correction_text,stamp,visual_run_id,shot_id))
            return dict(shot_id=shot_id,windows=json.loads(row['windows_json']),review_status=review_status,
                        correction_text=correction_text,updated_at=stamp)
