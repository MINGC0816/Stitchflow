"""Independent OpenAI-compatible embedding configuration and validated real vectors."""
import hashlib
import json
import math
import sqlite3
import time
import threading
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

import numpy as np

VERSION='v2.0.embedding'
DEFAULTS=dict(base_url='',model='text-embedding-3-small',api_key='',timeout_seconds=60,query_instruction='')
QWEN_INSTRUCTION='Given a description of visible people, objects and actions, retrieve video cases showing similar visual content and processes.'


def canonical(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=False,allow_nan=False)


def model_identity(config):
    # Query formatting is part of the vector space contract, credentials/timeouts are not.
    return hashlib.sha256(canonical({k:config[k] for k in ('base_url','model','query_instruction')}).encode()).hexdigest()


def normalize(vector,dimension=None):
    if (not isinstance(vector,(list,tuple,np.ndarray)) or not len(vector)
            or any(type(x) not in (int,float,np.float32,np.float64) for x in vector)):
        raise ValueError('Embedding向量必须是有限数字数组')
    array=np.asarray(vector,dtype=np.float64)
    if array.ndim!=1 or (dimension is not None and len(array)!=dimension) or not np.isfinite(array).all():
        raise ValueError('Embedding维度不一致或含非有限值')
    norm=float(np.linalg.norm(array))
    if not math.isfinite(norm) or norm<=0:raise ValueError('Embedding向量范数须为正')
    return np.asarray(array/norm,dtype='<f4')


class EmbeddingSettings:
    def __init__(self,path):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute('CREATE TABLE IF NOT EXISTS embedding_settings(id INTEGER PRIMARY KEY CHECK(id=1),body TEXT NOT NULL,revision INTEGER NOT NULL)')
            db.execute('INSERT OR IGNORE INTO embedding_settings(id,body,revision) VALUES(1,?,1)',(canonical(DEFAULTS),))

    def get(self,include_key=False):
        with closing(sqlite3.connect(self.path)) as db:
            raw,revision=db.execute('SELECT body,revision FROM embedding_settings WHERE id=1').fetchone()
        config=json.loads(raw);config['revision']=revision
        if not include_key:config['has_api_key']=bool(config.pop('api_key'))
        return config

    def validate(self,values):
        if not isinstance(values,dict) or set(values)-set((*DEFAULTS,'clear_api_key','expected_revision')):
            raise ValueError('Embedding配置字段无效')
        result=self.get(include_key=True);result.pop('revision')
        for k in DEFAULTS:
            if k in values and not (k=='api_key' and values[k]==''):result[k]=values[k]
        if values.get('clear_api_key'):result['api_key']=''
        base=result['base_url']
        if not isinstance(base,str):raise ValueError('Embedding地址无效')
        parsed=urlsplit(base)
        if (parsed.scheme not in ('http','https') or not parsed.netloc or parsed.username or parsed.password
                or parsed.query or parsed.fragment):raise ValueError('请填写完整Embedding Base URL')
        if parsed.path.rstrip('/').endswith('/embeddings'):raise ValueError('请填写Base URL，不包含/embeddings')
        result['base_url']=base.rstrip('/')
        if not isinstance(result['model'],str) or not result['model'] or len(result['model'])>160 or any(c.isspace() for c in result['model']):
            raise ValueError('Embedding模型名称无效')
        if type(result['timeout_seconds']) is not int or not 5<=result['timeout_seconds']<=600:raise ValueError('Embedding超时须为5～600秒')
        for k,limit in [('api_key',2000),('query_instruction',2000)]:
            if not isinstance(result[k],str) or len(result[k])>limit:raise ValueError('Embedding配置文本无效')
        return result

    def save(self,values):
        result=self.validate(values)
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute('BEGIN IMMEDIATE')
            revision=db.execute('SELECT revision FROM embedding_settings WHERE id=1').fetchone()[0]
            if values.get('expected_revision',revision)!=revision:raise ValueError('Embedding配置已变化，请刷新')
            db.execute('UPDATE embedding_settings SET body=?,revision=revision+1 WHERE id=1',(canonical(result),))
        return self.get()


class EmbeddingClient:
    def __init__(self,settings,record_dir=None):self.settings=settings;self.record_dir=Path(record_dir) if record_dir else None;self._thread=threading.local()

    @property
    def last_trace(self):return getattr(self._thread,'trace',[])

    @last_trace.setter
    def last_trace(self,value):self._thread.trace=value

    def snapshot(self):return self.settings.get()

    def embed(self,texts,*,query=False,snapshot=None):
        if not isinstance(texts,list) or any(not isinstance(t,str) or not t.strip() for t in texts):raise ValueError('Embedding输入须为非空字符串数组')
        if not texts:return np.empty((0,0),dtype='<f4')
        config=self.settings.get(include_key=True);public=self.snapshot()
        if snapshot is not None and public!=snapshot:raise ValueError('Embedding配置已变化')
        if not config['base_url']:raise ValueError('请先配置独立Embedding服务')
        inputs=[f"Instruct: {config['query_instruction']}\nQuery:{t}" if query and config['query_instruction'] else t for t in texts]
        vectors=[];dimension=None;self.last_trace=[]
        for offset in range(0,len(inputs),64):
            batch=inputs[offset:offset+64]
            body=json.dumps(dict(model=config['model'],input=batch),ensure_ascii=False,allow_nan=False).encode()
            trace=dict(model=config['model'],provider_model_id=model_identity(config),query=query,input_count=len(batch),
                       input_hashes=[hashlib.sha256(t.encode()).hexdigest() for t in batch],request_bytes=len(body),attempts=[])
            started=time.monotonic();envelope=None
            try:
                for attempt in range(3):
                    status=None
                    try:
                        headers={'Content-Type':'application/json'}
                        if config['api_key']:headers['Authorization']='Bearer '+config['api_key']
                        request=Request(config['base_url']+'/embeddings',data=body,headers=headers,method='POST')
                        with urlopen(request,timeout=config['timeout_seconds']) as response:
                            status=response.status;envelope=json.loads(response.read())
                        trace['attempts'].append(dict(status=status));break
                    except HTTPError as error:
                        trace['attempts'].append(dict(status=error.code))
                        if error.code not in (408,429,500,502,503,504) or attempt==2:
                            raise RuntimeError(f'Embedding服务返回HTTP {error.code}（模型 {config["model"]}）') from None
                    except (URLError,TimeoutError,OSError):
                        trace['attempts'].append(dict(status='transport_error'))
                        if attempt==2:raise RuntimeError('Embedding连接失败或超时') from None
                    time.sleep(.25*2**attempt)
                rows=envelope.get('data') if isinstance(envelope,dict) else None
                if not isinstance(rows,list) or len(rows)!=len(batch):raise ValueError('Embedding返回数量不匹配')
                ordered={}
                for row in rows:
                    if not isinstance(row,dict) or type(row.get('index')) is not int or not 0<=row['index']<len(batch) or row['index'] in ordered:
                        raise ValueError('Embedding data.index无效或重复')
                    arr=normalize(row.get('embedding'),dimension)
                    if dimension is None:dimension=len(arr)
                    ordered[row['index']]=arr
                vectors.extend(ordered[i] for i in range(len(batch)))
                trace.update(status='done',dimension=dimension,usage=envelope.get('usage'))
            except Exception:
                trace['status']='failed';raise
            finally:
                trace['elapsed_ms']=round((time.monotonic()-started)*1000);self.last_trace.append(trace)
                if self.record_dir:
                    from uuid import uuid4
                    self.record_dir.mkdir(parents=True,exist_ok=True)
                    (self.record_dir/(uuid4().hex+'.json')).write_text(canonical(dict(metadata=trace,response=envelope)),encoding='utf8')
        if self.snapshot()!=public:raise ValueError('Embedding调用期间配置变化')
        return np.stack(vectors).astype('<f4')
