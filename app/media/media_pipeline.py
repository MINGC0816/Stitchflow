"""Durable, independent download and ASR queues for the single server process."""
import json
import logging
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from app.collection.collection_store import now_iso

LOG=logging.getLogger(__name__)


class MediaPipeline:
    def __init__(self,store,transcripts,data,download,transcribe,download_workers=3,backlog=20):
        self.store,self.transcripts,self.data=store,transcripts,Path(data)
        self.download,self.transcribe=download,transcribe
        self.download_workers=max(1,min(6,int(download_workers)));self.backlog=max(1,int(backlog))
        self.changed=threading.Condition();self.stopping=False;self.threads=[];self.version=0;self.throttled_until=0
        with store.connection() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS media_pipeline_jobs(
              job_id TEXT PRIMARY KEY,video_id TEXT NOT NULL,mode TEXT NOT NULL,quality TEXT NOT NULL,
              status TEXT NOT NULL,download_status TEXT NOT NULL,asr_status TEXT NOT NULL,
              media_path TEXT,model TEXT,force INTEGER NOT NULL DEFAULT 0,transcription_task_id TEXT,
              error TEXT,created_at TEXT NOT NULL,finished_at TEXT);
              CREATE UNIQUE INDEX IF NOT EXISTS media_pipeline_active
              ON media_pipeline_jobs(video_id) WHERE status IN ('queued','running');''')

    def get(self,job):
        with self.store.connection() as db:
            db.row_factory=sqlite3.Row
            row=db.execute('SELECT * FROM media_pipeline_jobs WHERE job_id=?',(job,)).fetchone()
            return dict(row) if row else None

    @staticmethod
    def ensure_asr(db,job,video,path,model):
        existing=db.execute("SELECT task_id FROM transcription_tasks WHERE video_id=? AND status IN ('queued','running')",(video,)).fetchone()
        task=existing[0] if existing else uuid.uuid4().hex
        if not existing:
            db.execute("INSERT INTO transcription_tasks(task_id,video_id,media_path,model,status,stage,created_at) VALUES(?,?,?,?,'queued','已下载，等待转写',?)",(task,video,path,model,now_iso()))
        db.execute("UPDATE media_pipeline_jobs SET transcription_task_id=?,asr_status='queued' WHERE job_id=?",(task,job))
        return task

    def enqueue(self,video,*,mode='process',quality='standard',media_path=None,model='',force=False):
        if mode not in ('process','download','transcribe'):raise ValueError('处理方式无效。')
        if mode=='transcribe' and not media_path:raise ValueError('请先下载视频，再开始转写。')
        with self.changed,self.store.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            db.row_factory=sqlite3.Row
            old=db.execute("SELECT * FROM media_pipeline_jobs WHERE video_id=? AND status IN ('queued','running')",(video,)).fetchone()
            if old:
                # A second click may upgrade a download-only request, never
                # enqueue a competing writer for the same MP4 or audio file.
                if old['mode']=='download' and mode!='download':
                    db.execute("UPDATE media_pipeline_jobs SET mode='process',model=? WHERE job_id=?",(model,old['job_id']))
                result={'job':old['job_id'],'reused':True}
            else:
                job=uuid.uuid4().hex;ready=bool(media_path);stage='已下载，等待转写' if ready and mode!='download' else '等待下载'
                done=ready and mode=='download'
                db.execute('''INSERT INTO media_pipeline_jobs(job_id,video_id,mode,quality,status,download_status,asr_status,media_path,model,force,created_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?)''',(job,video,mode,quality,'done' if done else 'queued','done' if ready else 'queued',
                    'skipped' if mode=='download' else 'pending',media_path,model,int(force),now_iso()))
                db.execute('''INSERT INTO collection_tasks(task_id,source_input,source_type,filters_json,status,created_at,stage,video_id)
                    VALUES(?,?,'video_process',?,?,?,?,?)''',(job,video,json.dumps({'video_id':video,'mode':mode,'quality':quality}),
                    'done' if done else 'queued',now_iso(),'视频已下载' if done else stage,video))
                task=self.ensure_asr(db,job,video,media_path,model) if ready and mode!='download' else None
                if done:self.finish_in(db,job,'done','视频已下载')
                result={'job':job,'transcription_task_id':task}
        with self.changed:self.version+=1;self.changed.notify_all()
        return result

    def recover(self):
        """Only call at server startup, after old workers have exited."""
        with self.store.connection() as db:
            db.execute("UPDATE media_pipeline_jobs SET download_status='queued' WHERE status IN ('queued','running') AND download_status='running'")
            db.execute("UPDATE media_pipeline_jobs SET asr_status='queued' WHERE status IN ('queued','running') AND asr_status='running'")
            db.execute("UPDATE media_pipeline_jobs SET status='queued' WHERE status='running'")
            db.execute("UPDATE collection_tasks SET status='queued',completed_at=NULL,error=NULL,stage='服务重启，已恢复排队' WHERE task_id IN (SELECT job_id FROM media_pipeline_jobs WHERE status='queued')")
            db.execute("UPDATE transcription_tasks SET status='queued',finished_at=NULL,error=NULL,stage='服务重启，已恢复排队' WHERE task_id IN (SELECT transcription_task_id FROM media_pipeline_jobs WHERE status='queued')")

    def start(self):
        if self.threads:return
        for stage in ['download']*self.download_workers+['asr']:
            thread=threading.Thread(target=self.worker,args=(stage,),daemon=True,name='media-'+stage)
            self.threads.append(thread);thread.start()

    def close(self):
        with self.changed:self.stopping=True;self.changed.notify_all()
        for thread in self.threads:thread.join(timeout=2)

    def claim(self,stage):
        with self.store.connection() as db:
            db.execute('BEGIN IMMEDIATE');db.row_factory=sqlite3.Row
            if stage=='download':
                if time.monotonic()<self.throttled_until:
                    running=db.execute("SELECT COUNT(*) FROM media_pipeline_jobs WHERE download_status='running' AND status='running'").fetchone()[0]
                    if running:return None
                waiting=db.execute("SELECT COUNT(*) FROM media_pipeline_jobs WHERE status IN ('queued','running') AND mode!='download' AND download_status='done'").fetchone()[0]
                if waiting>=self.backlog:return None
                where="download_status='queued'"
            else:where="download_status='done' AND asr_status='queued'"
            row=db.execute("SELECT * FROM media_pipeline_jobs WHERE status IN ('queued','running') AND "+where+' ORDER BY created_at,rowid LIMIT 1').fetchone()
            if row:
                column='download_status' if stage=='download' else 'asr_status'
                db.execute(f"UPDATE media_pipeline_jobs SET {column}='running',status='running' WHERE job_id=?",(row['job_id'],))
                db.execute("UPDATE collection_tasks SET status='running' WHERE task_id=?",(row['job_id'],))
                return dict(row)

    def progress(self,job,message):
        self.store.set_task_stage(job,message)
        with self.changed:self.version+=1;self.changed.notify_all()

    def downloaded(self,row,path):
        relative=Path(path).resolve().relative_to(self.data.resolve()).as_posix()
        # Publish the asset and its successor ASR task in one short transaction.
        with self.store.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            current=db.execute('SELECT mode,model FROM media_pipeline_jobs WHERE job_id=?',(row['job_id'],)).fetchone()
            db.execute('''INSERT OR REPLACE INTO media_assets(video_id,file_path,byte_size,downloaded_at,source_task_id,usage_confirmed)
                VALUES(?,?,?,?,?,1)''',(row['video_id'],relative,Path(path).stat().st_size,now_iso(),row['job_id']))
            db.execute("UPDATE media_pipeline_jobs SET download_status='done',media_path=? WHERE job_id=?",(relative,row['job_id']))
            if current[0]!='download':
                self.ensure_asr(db,row['job_id'],row['video_id'],relative,current[1])
                db.execute("UPDATE collection_tasks SET stage='已下载，等待转写' WHERE task_id=?",(row['job_id'],))
            else:self.finish_in(db,row['job_id'],'done','下载完成')

    @staticmethod
    def finish_in(db,job,status,message,error=None):
        db.execute('UPDATE media_pipeline_jobs SET status=?,error=?,finished_at=? WHERE job_id=?',(status,error,now_iso(),job))
        db.execute('UPDATE collection_tasks SET status=?,stage=?,error=?,completed_at=? WHERE task_id=?',(status,message,error,now_iso(),job))

    def worker(self,stage):
        while True:
            with self.changed:
                if self.stopping:return
                row=self.claim(stage)
                if row is None:self.changed.wait();continue
            try:
                if stage=='download':
                    path=self.download(row,lambda msg:self.progress(row['job_id'],msg))
                    self.downloaded(row,path)
                else:
                    task=row['transcription_task_id']
                    def progress(msg):
                        self.transcripts.set_stage(task,msg,'running');self.progress(row['job_id'],msg)
                    progress('正在转写口播')
                    result=self.transcribe(row,progress)
                    self.transcripts.set_stage(task,'转写完成' if result['status']=='done' else '无有效口播','done')
                    with self.store.connection() as db:
                        db.execute("UPDATE media_pipeline_jobs SET asr_status=? WHERE job_id=?",(result['status'],row['job_id']))
                        self.finish_in(db,row['job_id'],'done','转写完成' if result['status']=='done' else '无有效口播')
            except Exception as error:
                if self.stopping:return  # Startup recovery will retry this stage.
                message=str(error).splitlines()[0][:350]
                if stage=='download' and ('429' in message or '限流' in message):
                    self.throttled_until=time.monotonic()+60
                LOG.warning('Media %s %s failed: %s',row['job_id'],stage,message)
                with self.store.connection() as db:
                    column='download_status' if stage=='download' else 'asr_status'
                    db.execute(f"UPDATE media_pipeline_jobs SET {column}='failed' WHERE job_id=?",(row['job_id'],))
                    self.finish_in(db,row['job_id'],'failed',('下载失败：' if stage=='download' else '已下载，转写失败：')+message,message)
                if stage=='asr':self.transcripts.set_stage(row['transcription_task_id'],'转写失败','failed',message)
            finally:
                with self.changed:self.version+=1;self.changed.notify_all()
