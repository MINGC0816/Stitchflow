"""JSON and real-image requests shared by visual indexing and planning."""
import base64
import hashlib
import json
import time
from pathlib import Path


def object_response(raw):
    value = raw.strip()
    if value.startswith('```'):
        value = value.split('\n', 1)[1].rsplit('```', 1)[0].strip()
    obj = json.loads(value)
    if not isinstance(obj, dict):
        raise ValueError('模型须返回JSON对象')
    return obj


def text(value, name, limit=1200, empty=False):
    if not isinstance(value, str) or len(value) > limit or (not empty and not value.strip()):
        raise ValueError(name + '格式无效')
    return value.strip()


def strings(value, name, limit=20):
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError(name + '须为短文本列表')
    return list(dict.fromkeys(text(v, name, 240) for v in value))


def call(llm, task, instruction, payload, model, images=()):
    current = llm.get()
    if any(current.get(k) != model.get(k) for k in ('model', 'base_url')):
        raise ValueError('模型配置已变化，请重新生成')
    content = [{'type': 'text', 'text': json.dumps({'task': task, **payload}, ensure_ascii=False)}]
    for frame, path in images:
        data = path.read_bytes()
        if not data.startswith(b'\xff\xd8\xff') or len(data) > 950000:
            raise ValueError('真实证据图片无效或过大')
        content.extend([{'type': 'text', 'text': json.dumps(frame, ensure_ascii=False)},
                        {'type': 'image_url', 'image_url': {'url': 'data:image/jpeg;base64,' + base64.b64encode(data).decode(), 'detail': 'low'}}])
    messages = [{'role': 'system', 'content': instruction}, {'role': 'user', 'content': content}]
    size = len(json.dumps(messages, ensure_ascii=False).encode())
    if size > 14000000:
        raise ValueError('本次视觉请求过大')
    started = time.monotonic()
    raw = llm.chat(messages, stream=True, overrides=model)
    return object_response(raw), dict(task=task, images=len(images), request_bytes=size, prompt_sha256=hashlib.sha256(instruction.encode()).hexdigest(),
                                      elapsed_ms=round((time.monotonic()-started)*1000))


V2_MODEL_KEYS = ('base_url','model','temperature','max_tokens','timeout_seconds','updated_at')


def v2_model_snapshot(config):
    return {k:config.get(k) for k in V2_MODEL_KEYS}


def v2_request(task, instruction, payload, model, images=(), *, detail='high', token_limit=None, stream=True):
    if detail not in ('high','low'):
        raise ValueError('视觉detail须显式指定high或low')
    content=[{'type':'text','text':json.dumps({'task':task,**payload},ensure_ascii=False,allow_nan=False)}]
    ids=set(); evidence=[]
    for frame,source in images:
        fid=frame['frame_id']
        if fid in ids:raise ValueError('同一真实帧不能重复发送')
        ids.add(fid)
        data=source if isinstance(source,bytes) else Path(source).read_bytes()
        if not data.startswith(b'\xff\xd8\xff'):raise ValueError('证据须为真实JPEG')
        evidence.append(dict(frame_id=fid,frame_index=frame['frame_index'],timestamp_ms=frame['timestamp_ms'],
                             image_sha256=hashlib.sha256(data).hexdigest(),bytes=len(data)))
        safe={k:frame[k] for k in ('frame_id','frame_index','timestamp_ms','pts','time_base') if k in frame}
        content.extend([{'type':'text','text':json.dumps(safe,ensure_ascii=False)},
            {'type':'image_url','image_url':{'url':'data:image/jpeg;base64,'+base64.b64encode(data).decode(),'detail':detail}}])
    messages=[{'role':'system','content':instruction},{'role':'user','content':content}]
    body=dict(model=model['model'],messages=messages,temperature=model['temperature'],
              max_tokens=min(token_limit,model['max_tokens']) if token_limit else model['max_tokens'],
              response_format={'type':'json_object'})
    body['stream']=stream
    encoded=json.dumps(body,ensure_ascii=False,allow_nan=False).encode('utf-8')
    return body,dict(task=task,images=len(images),image_manifest=evidence,detail=detail,
                     request_bytes=len(encoded),request_sha256=hashlib.sha256(encoded).hexdigest(),
                     prompt_sha256=hashlib.sha256(instruction.encode()).hexdigest(),model=v2_model_snapshot(model))


def call_v2(llm, task, instruction, payload, model, directory, images=(), *, detail='high', token_limit=None, stream=True):
    """Exact complete HTTP body budgeting; raw envelopes stay in controlled local data."""
    if v2_model_snapshot(llm.get())!=v2_model_snapshot(model):
        raise ValueError('模型配置变化，请重新发起V2分析')
    body,meta=v2_request(task,instruction,payload,model,images,detail=detail,token_limit=token_limit,stream=stream)
    if meta['request_bytes']>12_000_000 or meta['images']>150:
        raise ValueError('V2完整请求超过12MB或150张；未截断输入')
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    cache=directory/(meta['request_sha256'][:32]+'.json')
    started=time.monotonic(); envelope=None
    try:
        if cache.exists():
            previous=json.loads(cache.read_text(encoding='utf-8'))
            if previous.get('status')=='done' and previous.get('metadata',{}).get('request_sha256')==meta['request_sha256']:
                envelope=previous['response'];meta['reused']=True
                meta['original_elapsed_ms']=previous['metadata'].get('original_elapsed_ms',previous['metadata'].get('elapsed_ms'))
        if envelope is None:
            # Keep failed/invalid/interrupted envelopes before the retry replaces
            # the cache head. Successful requests still reuse their exact cache.
            if cache.exists():
                import shutil
                from uuid import uuid4
                attempts = directory / 'attempts'
                attempts.mkdir(exist_ok=True)
                shutil.copy2(cache, attempts / (cache.stem + '-' + uuid4().hex + '.json'))
            cache.write_text(json.dumps(dict(metadata=meta,status='running'),ensure_ascii=False),encoding='utf-8')
            request_options=dict(overrides=model,token_limit=token_limit,
                                 response_format=body['response_format'],return_envelope=True)
            if hasattr(llm,'chat_curl') and (not stream or task.startswith('v2.raw.')):
                envelope=llm.chat_curl(body['messages'],force_nonstream=not stream,**request_options)
            else:
                envelope=llm.chat(body['messages'],stream=stream,**request_options)
        meta['elapsed_ms']=round((time.monotonic()-started)*1000)
        # Persist before parsing or checking finish_reason, including malformed/truncated replies.
        cache.write_text(json.dumps(dict(metadata=meta,response=envelope,status='received'),ensure_ascii=False),encoding='utf-8')
        choices=envelope.get('choices')
        if not isinstance(choices,list) or len(choices)!=1 or choices[0].get('finish_reason')!='stop':
            raise ValueError('V2模型响应未正常结束（截断/拒绝/格式异常）')
        raw=choices[0]['message']['content']
        if not isinstance(raw,str):raise ValueError('V2模型须返回JSON文本')
        def pairs(rows):
            result={}
            for key,value in rows:
                if key in result:raise ValueError('JSON存在重复字段')
                result[key]=value
            return result
        try:
            parsed=json.loads(raw,object_pairs_hook=pairs,
                              parse_constant=lambda x: (_ for _ in ()).throw(ValueError('JSON含非有限数字')))
        except json.JSONDecodeError as exc:
            raise ValueError(f'模型返回的JSON格式不完整（第{exc.lineno}行，第{exc.colno}列；响应结束标记：{choices[0].get("finish_reason")}）') from None
        if not isinstance(parsed,dict):raise ValueError('V2模型须返回JSON对象')
        meta['usage']=envelope.get('usage');meta['finish_reason']='stop'
        if v2_model_snapshot(llm.get())!=v2_model_snapshot(model):raise ValueError('调用期间模型配置变化')
        cache.write_text(json.dumps(dict(metadata=meta,response=envelope,parsed=parsed,status='done'),ensure_ascii=False,allow_nan=False),encoding='utf-8')
        return parsed,meta
    except Exception as exc:
        meta['elapsed_ms']=round((time.monotonic()-started)*1000)
        cache.write_text(json.dumps(dict(metadata=meta,response=envelope,status='failed',error_type=type(exc).__name__,error=str(exc)[:500]),ensure_ascii=False),encoding='utf-8')
        # Provider error strings can contain user input/URLs. Keep the UI error bounded and local.
        raise
