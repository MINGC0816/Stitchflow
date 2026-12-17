"""Atomic versioned SQLite generations with normalized float32 NumPy cosine search."""
import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime,timezone
from pathlib import Path
from uuid import uuid4

import numpy as np

from app.shared.embedding_v2 import canonical,model_identity,normalize

KINDS=('reference_visual','raw_usage','raw_visual')
VERSION='v2.0.retrieval'


class IndexPendingError(ValueError):pass


def documents_hash(documents):
    return hashlib.sha256(canonical(sorted(documents,key=lambda d:d['document_id'])).encode()).hexdigest()


def validate_documents(documents):
    if not isinstance(documents,list):raise ValueError('索引文档须为数组')
    seen=set()
    for d in documents:
        if not isinstance(d,dict) or set(d)!=set(('document_id','source_run_id','asset_or_video_id','clip_or_case_id','text','metadata')):
            raise ValueError('索引Document字段不正确')
        for k in ('document_id','source_run_id','asset_or_video_id','clip_or_case_id','text'):
            if not isinstance(d[k],str) or not d[k].strip():raise ValueError('索引Document引用/文本无效')
        if d['document_id'] in seen:raise ValueError('索引Document ID重复')
        if not isinstance(d['metadata'],dict):raise ValueError('索引metadata须为对象')
        seen.add(d['document_id'])
    canonical(documents)


class VectorIndex:
    def __init__(self,path):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.db() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS vector_generations(
              generation_id TEXT PRIMARY KEY,kind TEXT NOT NULL,provider_model_id TEXT NOT NULL,
              model TEXT NOT NULL,dimension INTEGER,source_snapshot_hash TEXT NOT NULL,status TEXT NOT NULL,
              version TEXT NOT NULL,created_at TEXT NOT NULL,error TEXT);
            CREATE UNIQUE INDEX IF NOT EXISTS vector_one_build ON vector_generations(kind) WHERE status='building';
            CREATE INDEX IF NOT EXISTS vector_generations_lookup ON vector_generations(kind,status,provider_model_id,version);
            CREATE TABLE IF NOT EXISTS vector_documents(
              generation_id TEXT NOT NULL REFERENCES vector_generations(generation_id),document_id TEXT NOT NULL,
              source_run_id TEXT NOT NULL,asset_or_video_id TEXT NOT NULL,clip_or_case_id TEXT NOT NULL,
              text TEXT NOT NULL,text_hash TEXT NOT NULL,vector BLOB NOT NULL,metadata TEXT NOT NULL,
              PRIMARY KEY(generation_id,document_id));
            -- Cache lookups during rebuilds filter by document; without this each lookup scans the table.
            CREATE INDEX IF NOT EXISTS vector_documents_by_document ON vector_documents(document_id,text_hash);
            CREATE TABLE IF NOT EXISTS vector_active(kind TEXT PRIMARY KEY,generation_id TEXT NOT NULL REFERENCES vector_generations(generation_id));
            CREATE TABLE IF NOT EXISTS vector_events(id TEXT PRIMARY KEY,kind TEXT NOT NULL,event TEXT NOT NULL,body TEXT NOT NULL,created_at TEXT NOT NULL);
            ''')

    @contextmanager
    def db(self):
        db=sqlite3.connect(self.path,timeout=30);db.row_factory=sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON');db.execute('PRAGMA journal_mode=WAL')
            with db:yield db
        finally:db.close()

    def recover(self):
        """Call once during application startup, never during a concurrent build."""
        with self.db() as db:db.execute("UPDATE vector_generations SET status='interrupted',error='服务重启，尚未发布' WHERE status='building'")

    def active(self,kind):
        if kind not in KINDS:raise ValueError('未知索引kind')
        with self.db() as db:
            row=db.execute('SELECT g.* FROM vector_active a JOIN vector_generations g ON g.generation_id=a.generation_id WHERE a.kind=?',(kind,)).fetchone()
            return dict(row) if row else None

    def event(self,kind,event,body):
        with self.db() as db:db.execute('INSERT INTO vector_events(id,kind,event,body,created_at) VALUES(?,?,?,?,?)',
            (uuid4().hex,kind,event,canonical(body),datetime.now(timezone.utc).isoformat()))

    def build(self,kind,documents,client,*,source_check=None,progress=None,activate=True):
        if kind not in KINDS:raise ValueError('未知索引kind')
        validate_documents(documents);snapshot=documents_hash(documents);config=client.snapshot();identity=model_identity(config)
        previous=self.active(kind)
        if previous and previous['source_snapshot_hash']==snapshot and previous['provider_model_id']==identity and previous['version']==VERSION:
            return dict(previous,reused=True,embedded=0,reused_documents=len(documents))
        gid=uuid4().hex
        try:
            with self.db() as db:
                db.execute('''INSERT INTO vector_generations
                    (generation_id,kind,provider_model_id,model,dimension,source_snapshot_hash,status,version,created_at)
                    VALUES(?,?,?,?,NULL,?,'building',?,?)''',(gid,kind,identity,config['model'],snapshot,VERSION,datetime.now(timezone.utc).isoformat()))
        except sqlite3.IntegrityError:raise ValueError('该类索引正在构建，请使用现有任务') from None
        try:
            saved={};needed=[];dimension=None
            # Fast O(1) bulk cache load from the active generation (hits ~99.9% of documents in one query).
            active_cache={};active_dim=None
            if previous and previous['status']=='ready' and previous['provider_model_id']==identity and previous['version']==VERSION:
                active_dim=previous['dimension']
                with self.db() as db:
                    for row in db.execute('SELECT document_id,text_hash,vector FROM vector_documents WHERE generation_id=?',(previous['generation_id'],)):
                        active_cache[(row['document_id'],row['text_hash'])]=row['vector']
            missed=[]
            for d in documents:
                th=hashlib.sha256(d['text'].encode()).hexdigest()
                blob=active_cache.get((d['document_id'],th))
                if blob is not None:
                    arr=np.frombuffer(blob,dtype='<f4')
                    if dimension is None:dimension=active_dim
                    if len(arr)!=dimension or active_dim!=dimension:raise ValueError('已有向量维度不一致，请更换明确模型版本')
                    saved[d['document_id']]=normalize(arr,dimension)
                else:
                    missed.append((d,th))
            if missed:
                with self.db() as db:
                    for d,th in missed:
                        cached=db.execute('''SELECT d.vector,g.dimension FROM vector_documents d
                            JOIN vector_generations g ON d.generation_id=g.generation_id
                            WHERE g.kind=? AND g.status='ready' AND g.provider_model_id=? AND g.version=?
                              AND d.document_id=? AND d.text_hash=? ORDER BY g.created_at DESC LIMIT 1''',
                            (kind,identity,VERSION,d['document_id'],th)).fetchone()
                        if cached:
                            arr=np.frombuffer(cached['vector'],dtype='<f4')
                            if dimension is None:dimension=cached['dimension']
                            if len(arr)!=dimension or cached['dimension']!=dimension:raise ValueError('已有向量维度不一致，请更换明确模型版本')
                            saved[d['document_id']]=normalize(arr,dimension)
                        else:needed.append(d)
            for offset in range(0,len(needed),64):
                batch=needed[offset:offset+64]
                if progress:progress(f'生成向量 {offset+1}～{offset+len(batch)}/{len(needed)}')
                matrix=client.embed([d['text'] for d in batch],snapshot=config)
                if len(matrix)!=len(batch):raise ValueError('Embedding文档数量不匹配')
                for d,arr in zip(batch,matrix):
                    arr=normalize(arr,dimension)
                    if dimension is None:dimension=len(arr)
                    saved[d['document_id']]=arr
            if client.snapshot()!=config:raise ValueError('构建期间Embedding配置变化')
            if source_check and source_check()!=snapshot:raise IndexPendingError('构建期间源案例变化，待更新')
            with self.db() as db:
                db.execute('BEGIN IMMEDIATE')
                state=db.execute('SELECT status FROM vector_generations WHERE generation_id=?',(gid,)).fetchone()
                if state is None or state[0]!='building':raise ValueError('索引构建状态变化，不可发布')
                db.executemany('''INSERT INTO vector_documents
                    (generation_id,document_id,source_run_id,asset_or_video_id,clip_or_case_id,text,text_hash,vector,metadata)
                    VALUES(?,?,?,?,?,?,?,?,?)''',[(gid,d['document_id'],d['source_run_id'],d['asset_or_video_id'],d['clip_or_case_id'],
                        d['text'],hashlib.sha256(d['text'].encode()).hexdigest(),saved[d['document_id']].astype('<f4').tobytes(),canonical(d['metadata'])) for d in documents])
                db.execute("UPDATE vector_generations SET status='ready',dimension=? WHERE generation_id=?",(dimension or 0,gid))
                if activate:db.execute('INSERT INTO vector_active(kind,generation_id) VALUES(?,?) ON CONFLICT(kind) DO UPDATE SET generation_id=excluded.generation_id',(kind,gid))
            self.event(kind,'published' if activate else 'prepared',dict(generation_id=gid,embedded=len(needed),reused_documents=len(documents)-len(needed)))
            if activate:
                self.prune_inactive(kinds=(kind,),keep_per_model=3 if kind=='reference_visual' else 1)
            with self.db() as db:prepared=dict(db.execute('SELECT * FROM vector_generations WHERE generation_id=?',(gid,)).fetchone())
            return dict(prepared,reused=False,embedded=len(needed),reused_documents=len(documents)-len(needed))
        except Exception as error:
            with self.db() as db:db.execute("UPDATE vector_generations SET status='failed',error=? WHERE generation_id=? AND status='building'",(type(error).__name__,gid))
            raise

    def prune_inactive(self,kinds=None,keep_per_model=1):
        """Delete vector_documents belonging to superseded non-active generations so SQLite never bloats O(N^2).
        Always retains the active generation, any building generation, and the newest `keep_per_model` ready
        generations per (kind, provider_model_id)."""
        target_kinds=tuple(kinds) if kinds else KINDS
        with self.db() as db:
            keep=set(r[0] for r in db.execute('SELECT generation_id FROM vector_active'))
            keep.update(r[0] for r in db.execute("SELECT generation_id FROM vector_generations WHERE status='building'"))
            for kind in target_kinds:
                by_model={}
                for r in db.execute(
                    "SELECT generation_id,provider_model_id FROM vector_generations WHERE kind=? AND status='ready' ORDER BY created_at DESC,rowid DESC",
                    (kind,),
                ):
                    lst=by_model.setdefault(r['provider_model_id'],[])
                    if len(lst)<max(1,int(keep_per_model)):
                        lst.append(r['generation_id'])
                        keep.add(r['generation_id'])
            placeholders=','.join('?' for _ in target_kinds)
            old_gids=[
                r[0] for r in db.execute(
                    f"SELECT generation_id FROM vector_generations WHERE kind IN ({placeholders})",
                    target_kinds,
                )
                if r[0] not in keep
            ]
            if not old_gids:
                return 0
            db.execute('BEGIN IMMEDIATE')
            removed=0
            for offset in range(0,len(old_gids),100):
                batch=old_gids[offset:offset+100]
                ph=','.join('?' for _ in batch)
                cur=db.execute(f'DELETE FROM vector_documents WHERE generation_id IN ({ph})',batch)
                removed+=cur.rowcount
            return removed

    def activate_bundle(self,generations):
        if not generations or set(generations)-set(KINDS):raise ValueError('索引bundle无效')
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE');models=set();dimensions=set()
            for kind,gid in generations.items():
                row=db.execute('SELECT * FROM vector_generations WHERE generation_id=?',(gid,)).fetchone()
                if row is None or row['kind']!=kind or row['status']!='ready' or row['version']!=VERSION:raise ValueError('bundle包含未完成或错误索引')
                models.add(row['provider_model_id'])
                if row['dimension']:dimensions.add(row['dimension'])
            if len(models)!=1:raise ValueError('不能发布不同Embedding空间的索引bundle')
            if len(dimensions)>1:raise ValueError('同一Embedding空间的非空索引维度不一致')
            for kind,gid in generations.items():
                db.execute('INSERT INTO vector_active(kind,generation_id) VALUES(?,?) ON CONFLICT(kind) DO UPDATE SET generation_id=excluded.generation_id',(kind,gid))
        self.prune_inactive(kinds=tuple(generations.keys()),keep_per_model=1)

    def checked_generation(self,kind,documents,config,*,generation_id=None):
        validate_documents(documents)
        if generation_id is None:active=self.active(kind)
        else:
            with self.db() as db:
                row=db.execute('SELECT * FROM vector_generations WHERE generation_id=? AND kind=?',(generation_id,kind)).fetchone()
                active=dict(row) if row else None
        snapshot=documents_hash(documents)
        if (active is None or active['status']!='ready' or active['version']!=VERSION
                or active['source_snapshot_hash']!=snapshot or active['provider_model_id']!=model_identity(config)):
            self.event(kind,'pending',dict(active_generation=active['generation_id'] if active else None,requested_source_hash=snapshot))
            raise IndexPendingError('索引待更新，请先更新参考视觉索引')
        return active

    def search(self,kind,query_vectors,documents,config,limit=20,allowed_document_ids=None,*,generation_id=None):
        generation=self.checked_generation(kind,documents,config,generation_id=generation_id)
        with self.db() as db:
            rows=db.execute('SELECT document_id,vector,metadata FROM vector_documents WHERE generation_id=? ORDER BY document_id',(generation['generation_id'],)).fetchall()
        if allowed_document_ids is not None:
            allowed=set(allowed_document_ids);rows=[r for r in rows if r['document_id'] in allowed]
        if not rows:return [[] for _ in query_vectors]
        if type(limit) is not int or limit<1:raise ValueError('召回数量无效')
        matrix=np.stack([normalize(np.frombuffer(r['vector'],dtype='<f4'),generation['dimension']) for r in rows])
        ids=np.array([r['document_id'] for r in rows]);results=[]
        for vector in query_vectors:
            scores=matrix@normalize(vector,generation['dimension'])
            order=np.lexsort((ids,-scores))[:limit]
            results.append([dict(document_id=rows[i]['document_id'],score=float(scores[i]),metadata=json.loads(rows[i]['metadata'])) for i in order])
        return results
