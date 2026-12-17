"""Complete-video visual calls with recorded compression, sampling and joint fallback."""
import io
import json
from pathlib import Path

from app.shared.visual_model import call_v2,v2_request
from app.shared.video_evidence_v2 import image_file


def invalidate(directory,metric):
    path=Path(directory)/(metric['request_sha256'][:32]+'.json')
    if path.exists():
        body=json.loads(path.read_text(encoding='utf8'));body['status']='invalid_schema'
        path.write_text(json.dumps(body,ensure_ascii=False),encoding='utf8')


def call_complete(llm,task,instruction,manifest,folder,model,payload,records):
    frames=manifest['frames'];by_id={f['frame_id']:f for f in frames}
    images=[(f,image_file(folder,f['image_path'])) for f in frames]
    critical={frames[0]['frame_id'],frames[-1]['frame_id']}
    bounds={i for s in manifest['shots'] for i in (s['start_frame_index'],s['end_frame_index'])}
    critical.update(f['frame_id'] for f in frames if f['frame_index'] in bounds)
    for row in payload.get('queries',[])+payload.get('quality_observations',[]):
        critical.update(fid for fid in (row.get('start_frame_id'),row.get('end_frame_id')) if fid in by_id)
    def data(items):
        return dict(payload,video_id=manifest['video_id'],preprocess_id=manifest['run_id'],duration_ms=manifest['duration_ms'],
                    frames=[{k:f[k] for k in ('frame_id','frame_index','timestamp_ms','pts','time_base')} for f,_ in items])
    # On a retry after a gateway timeout, retain shot boundaries and sample
    # the full timeline more sparsely. Keep the high-resolution source evidence.
    frame_limit=150
    if task.startswith('v2.raw.'):
        for record in Path(records).glob('*.json'):
            try:
                previous=json.loads(record.read_text(encoding='utf8'))
            except (OSError,ValueError):
                continue
            response=previous.get('response') or {}
            if previous.get('status')=='failed' and response.get('status')==524:
                frame_limit=64
                break
    def fits(items,body,prompt=instruction):
        _,metric=v2_request(task,prompt,body,model,items)
        return len(items)<=frame_limit and metric['request_bytes']<=12_000_000
    calls=[]
    def invoke(name,prompt,body,items):
        try:
            value,metric=call_v2(llm,name,prompt,body,model,records,items)
        except (RuntimeError, OSError) as exc:
            # Raw analysis can retry transport failures without losing the prepared evidence.
            message=str(exc).lower()
            retryable=('流式', 'ssl connection timeout', 'empty reply', 'closed connection',
                       'timed out', '传输完成前中断', 'broken pipe')
            if not task.startswith('v2.raw.') or not any(term in message for term in retryable):
                raise
            value,metric=call_v2(llm,name,prompt,body,model,records,items,stream=False)
        calls.append(metric);return value
    sampling=dict(original_frame_count=len(frames),critical_frame_ids=sorted(critical),compression='original',interval_ms=1000,batches=[])
    if not fits(images,data(images)):
        from PIL import Image
        compact=[]
        for f,path in images:
            with Image.open(path) as im:
                im=im.convert('RGB');im.thumbnail((512,512));buffer=io.BytesIO();im.save(buffer,'JPEG',quality=80)
                compact.append((f,buffer.getvalue()))
        images=compact;sampling['compression']='512px JPEG80'
    original=list(images)
    if not fits(images,data(images)):
        for interval in (2000,4000):
            images=[];last=-interval
            for item in original:
                f=item[0]
                if f['frame_id'] in critical or f['timestamp_ms']-last>=interval:images.append(item);last=f['timestamp_ms']
            sampling['interval_ms']=interval
            if fits(images,data(images)):break
    # For highly fragmented footage, mandatory frames take precedence.
    frame_limit=150
    if fits(images,data(images)):
        response=invoke(task,instruction,data(images),images)
    else:
        local_prompt=('按完整视频的本批有序图片记录可见人物、对象、动作和拍摄质量现象，只输出JSON '
            '{"observations":[{"frame_ids":["本批图片ID"],"visual_content":"可见过程或质量现象"}]}。每个本批图片ID恰好覆盖一次，组内有序。')
        observations=[];cursor=0
        while cursor<len(images):
            batch=images[cursor:cursor+min(140,frame_limit)];body=data(batch);body['global_frames']=data(images)['frames']
            while batch and not fits(batch,body,local_prompt):batch=batch[:-1];body=data(batch);body['global_frames']=data(images)['frames']
            if not batch or (len(batch)<3 and cursor+len(batch)<len(images)):raise ValueError('incomplete：完整视频局部证据超过容量')
            observed=invoke(task+'.local',local_prompt,body,batch)
            try:
                if not isinstance(observed,dict) or set(observed)!={'observations'} or not isinstance(observed['observations'],list):raise ValueError('局部观察结构无效')
                known=[f['frame_id'] for f,_ in batch];seen=[]
                for row in observed['observations']:
                    if not isinstance(row,dict) or set(row)!={'frame_ids','visual_content'}:raise ValueError('局部观察字段无效')
                    ids=row['frame_ids']
                    if (not isinstance(ids,list) or not ids or any(not isinstance(i,str) or i not in known for i in ids)
                            or ids!=sorted(ids,key=known.index) or not isinstance(row['visual_content'],str) or not row['visual_content'].strip()):raise ValueError('局部观察引用无效')
                    seen.extend(ids)
                if len(seen)!=len(known) or set(seen)!=set(known):raise ValueError('局部观察没有完整覆盖本批证据')
            except Exception:invalidate(records,calls[-1]);raise
            observations.append(observed);sampling['batches'].append(known)
            if len(observations)>50:raise ValueError('incomplete：超过50个局部批次')
            if cursor+len(batch)>=len(images):break
            cursor+=len(batch)-2
        keys=[item for i,item in enumerate(images) if item[0]['frame_id'] in critical or i%100==0 or i==len(images)-1]
        body=data(keys);body.update(local_observations=observations,global_frames=data(images)['frames'])
        if not fits(keys,body):raise ValueError('incomplete：完整联合复核超过容量，未发布结果')
        response=invoke(task+'.joint',instruction,body,keys)
    sampling['actual_frame_ids']=[f['frame_id'] for f,_ in images];sampling['actual_frame_count']=len(images)
    return response,calls,sampling,[by_id[f['frame_id']] for f,_ in images]
