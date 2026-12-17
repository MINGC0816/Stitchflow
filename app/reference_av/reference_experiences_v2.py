"""Whole-reference learning; no legacy prompts, embeddings, or Raw inference."""
import hashlib
import io
import json
import re
from pathlib import Path

from app.paths import PROMPTS_DIR
from app.shared.video_evidence_v2 import VERSION as PREPROCESS, image_file
from app.shared.visual_model import call_v2, v2_request, v2_model_snapshot

VERSION='v2.0.reference'
PROMPT= PROMPTS_DIR/'video_match_v2/reference.md'
KNOWLEDGE_VERSION = 'av.expression.1'
BASE_FIELDS=('visual_content','expression_intent','matching_reason','reusable_experience','visual_usage')
METHOD_FIELDS=('experience_name','target_expression','visual_method','editing_method')
FIELDS=(*BASE_FIELDS,*METHOD_FIELDS,'applicability')  # Historical edits remain readable.


def prompt_hash():
    return digest([KNOWLEDGE_VERSION, PROMPT.read_text(encoding='utf8')])


# Apply to generated knowledge only. Source transcripts keep their exact words.
# Different styles, continuous actions and garment terms are affirmative content.
NEGATIVE_PROSE = re.compile(
    r'不(?!同|断|时|少|停|一|凡|懈|变|约而同|亦)|未(?!来)|没|'
    r'无(?!袖|领|缝|痕|边|比|穷|限|数|尽|垠|声)|并非|而非|'
    r'人工|待.{0,8}(?:复核|核实|确认)|需.{0,8}(?:复核|核实|确认)|'
    r'局限|风险|谨慎|适用条件|成立条件|限制|仅限|仅能|只能')


def clean_knowledge(parsed):
    """Drop complete commentary sentences locally; source speech stays verbatim."""
    removed=[]
    def clean(value,path):
        sentences=re.split(r'(?<=[。！？!?；;\n])',value)
        kept=[]
        for sentence in sentences:
            if NEGATIVE_PROSE.search(sentence):removed.append(path)
            else:kept.append(sentence)
        return ''.join(kept).strip()
    for key,value in parsed['overall_analysis'].items():
        if isinstance(value,list):
            parsed['overall_analysis'][key]=[text for i,item in enumerate(value) if (text:=clean(item,f'overall_analysis.{key}[{i}]'))]
        else:parsed['overall_analysis'][key]=clean(value,'overall_analysis.'+key)
    for i,segment in enumerate(parsed['segment_analyses']):
        for key in ('expression_intent','visual_content','matching_reason','visual_usage'):
            segment[key]=clean(segment[key],f'segment_analyses[{i}].{key}')
    for i,case in enumerate(parsed['cases']):
        case.pop('applicability',None)
        for key in (*BASE_FIELDS,*METHOD_FIELDS):
            if key in case:case[key]=clean(case[key],f'cases[{i}].{key}')
    return dict(removed_sentence_count=len(removed),fields=list(dict.fromkeys(removed)))


def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,allow_nan=False).encode()).hexdigest()


def strict_object(value,keys):
    if not isinstance(value,dict) or set(value)!=set(keys):raise ValueError('V2对象字段缺失或未知')


def text(value,empty=False):
    if not isinstance(value,str) or len(value)>6000 or (not empty and not value.strip()):raise ValueError('V2文本字段无效')
    return value.strip()


def refs(value,known,empty=False):
    if (not isinstance(value,list) or (not empty and not value) or any(not isinstance(x,str) for x in value)
            or len(set(value))!=len(value) or any(x not in known for x in value)):
        raise ValueError('V2引用无效、重复或未提供')
    return list(value)


def parse(body,segments,frames):
    strict_object(body,('segment_analyses','cases','overall_analysis'))
    tids={s['segment_id']:s for s in segments};fids={f['frame_id']:f for f in frames}
    analyses=body['segment_analyses'];cases=body['cases'];overall=body['overall_analysis']
    if not isinstance(analyses,list) or not analyses:raise ValueError('逐段分析必须完整覆盖全部原ASR段')
    seen=set();result=[]
    for a in analyses:
        grouped='segment_ids' in a
        id_key='segment_ids' if grouped else 'segment_id'
        keys=(id_key,'expression_intent','visual_content','matching_reason','visual_usage')
        strict_object(a,(*keys,'frame_ids') if 'frame_ids' in a else keys)
        group=refs(a['segment_ids'],tids) if grouped else [a['segment_id']]
        if any(not isinstance(tid,str) or tid not in tids or tid in seen for tid in group):raise ValueError('ASR段分析重复或引用未知段')
        positions=[list(tids).index(tid) for tid in group]
        if positions!=list(range(positions[0],positions[0]+len(group))):raise ValueError('表达单元须引用相邻有序ASR段')
        seen.update(group)
        item={k:text(a[k]) for k in keys if k!=id_key}
        if 'frame_ids' in a:
            item['frame_ids']=refs(a['frame_ids'],fids,empty=True)
            if item['frame_ids']!=sorted(item['frame_ids'],key=lambda f:fids[f]['frame_index']):raise ValueError('逐段画面帧须按真实顺序')
        for tid in group:
            result.append(dict(item,segment_id=tid,**({'expression_segment_ids':list(group)} if grouped else {})))
    if seen!=set(tids):raise ValueError('逐段分析必须完整覆盖全部原ASR段')
    result.sort(key=lambda a:list(tids).index(a['segment_id']))
    if not isinstance(cases,list) or len(cases)>500:raise ValueError('V2案例列表无效')
    output=[];unique=set()
    for c in cases:
        case_fields=(*BASE_FIELDS,*METHOD_FIELDS) if 'experience_name' in c else (*BASE_FIELDS,'applicability')
        strict_object(c,('segment_ids','frame_ids','frame_groups',*case_fields))
        ts=refs(c['segment_ids'],tids);fs=refs(c['frame_ids'],fids)
        if ts!=sorted(ts,key=lambda t:list(tids).index(t)):raise ValueError('案例原段须按原文顺序')
        if fs!=sorted(fs,key=lambda f:fids[f]['frame_index']):raise ValueError('案例帧须按真实顺序')
        groups=c['frame_groups']
        if not isinstance(groups,list) or (len(fs)>1 and not groups):raise ValueError('组合案例缺少有序组成证据')
        flat=[]
        for group in groups: flat.extend(refs(group,fids))
        if groups and (flat!=fs or len(flat)!=len(set(flat))):raise ValueError('组合证据并集或顺序不符合案例帧')
        fields={k:text(c[k],empty=k=='applicability') for k in case_fields}
        key=digest(dict(segment_ids=ts,frame_ids=fs,**fields))
        if key in unique:raise ValueError('重复案例')
        unique.add(key)
        output.append(dict(case_id=f'C{len(output)+1}',segment_ids=ts,frame_ids=fs,frame_groups=groups,
                           original_text=''.join(tids[t].get('original_text',tids[t]['text']) for t in ts),
                           effective_text=''.join(tids[t]['text'] for t in ts),review_status='candidate',**fields))
    strict_object(overall,('overall_intent','visual_strategy','shot_organization','visual_rhythm','reusable_experiences'))
    experiences=overall['reusable_experiences']
    if not isinstance(experiences,list) or len(experiences)>100:raise ValueError('整体经验列表无效')
    return dict(segment_analyses=result,cases=output,overall_analysis={**{k:text(v) for k,v in overall.items() if k!='reusable_experiences'},
                'reusable_experiences':[text(e) for e in experiences]})


def load_manifest(row,directory):
    if row['status']!='done' or row.get('stale') or row['result'].get('algorithm_version')!=PREPROCESS:
        raise ValueError('V2学习必须使用当前有效V2预处理')
    m=json.loads((Path(directory)/'manifest.json').read_text(encoding='utf-8'))
    if (m.get('version')!=PREPROCESS or m.get('run_id')!=row['run_id'] or m.get('video_id')!=row['video_id']
            or m.get('source_sha256')!=row['snapshot']['sha256'] or m.get('frames')!=row['frames']
            or m.get('segments')!=row['result']['segments']):
        raise ValueError('V2清单与数据库来源快照不一致')
    if row['result']['transcript_status']!='done' or not m['segments']:
        raise ValueError('请先准备完整有效的已有逐段转写；V2学习不会自动转写')
    return m


def payload(manifest,frames):
    safe=[{k:f[k] for k in ('frame_id','frame_index','timestamp_ms','pts','time_base')} for f in frames]
    ids={f['frame_id'] for f in frames}
    segments=[dict(s,frame_ids=[fid for fid in s['frame_ids'] if fid in ids]) for s in manifest['segments']]
    return dict(video_id=manifest['video_id'],preprocess_id=manifest['run_id'],duration_ms=manifest['duration_ms'],
                original_text=manifest.get('full_asr_text',''.join(s['original_text'] for s in manifest['segments'])),
                full_corrected_text=manifest.get('full_corrected_text'),
                effective_text=''.join(s['text'] for s in manifest['segments']),segments=segments,
                frames=safe,timeline=manifest['timeline'])


def image_hashes(manifest,directory):
    return {f['frame_id']:hashlib.sha256(image_file(directory,f['image_path']).read_bytes()).hexdigest() for f in manifest['frames']}


def required_ids(m):
    indices={0,m['decoded_index'][-1]['frame_index']}
    for shot in m['shots']:indices.update((shot['start_frame_index'],shot['end_frame_index']))
    ids={f['frame_id'] for f in m['frames'] if f['frame_index'] in indices}
    for seg in m['segments']:
        if seg['frame_ids']:ids.update((seg['frame_ids'][0],seg['frame_ids'][-1]))
    return ids


def joint_keys(images,manifest,limit=150):
    """Final visual anchors; complete frame observations remain in the joint input."""
    by_id={f['frame_id']:item for item in images for f in [item[0]]}
    chosen={images[0][0]['frame_id'],images[-1][0]['frame_id']}
    for segment in manifest['segments']:
        center=(segment['start_ms']+segment['end_ms'])/2
        chosen.add(min(images,key=lambda item:abs(item[0]['timestamp_ms']-center))[0]['frame_id'])
    def spread(rows,count):
        if count>=len(rows):return rows
        if count==1:return rows[:1]
        return [rows[round(i*(len(rows)-1)/(count-1))] for i in range(count)]
    ordered=lambda ids:sorted(ids,key=lambda fid:by_id[fid][0]['frame_index'])
    if len(chosen)>limit:chosen=set(spread(ordered(chosen),limit))
    required=[fid for fid in ordered(required_ids(manifest)&set(by_id)) if fid not in chosen]
    chosen.update(spread(required,min(len(required),limit-len(chosen))))
    extra=[f['frame_id'] for f,_ in images if f['frame_id'] not in chosen]
    chosen.update(spread(extra,min(len(extra),limit-len(chosen))))
    return [by_id[fid] for fid in ordered(chosen)]


def analyze(llm,manifest,directory,model,progress=None):
    directory=Path(directory);calls=[];instruction=PROMPT.read_text(encoding='utf-8')
    images=[(f,image_file(directory,f['image_path'])) for f in manifest['frames']]
    base=payload(manifest,manifest['frames'])
    logdir=directory/'calls'/manifest['learning_id']
    def invoke(task,prompt,data,imgs,limit=None):
        if progress:progress(task)
        if task=='v2.reference.local':
            # A new learning run can reuse an exact successful local request
            # from a previous failed joint run over the same preprocessing.
            import shutil
            _,request=v2_request(task,prompt,data,model,imgs,token_limit=limit)
            name=request['request_sha256'][:32]+'.json'
            if not (logdir/name).exists() and logdir.parent.exists():
                for prior in logdir.parent.iterdir():
                    source=prior/name
                    if prior==logdir or not source.is_file():continue
                    try:saved=json.loads(source.read_text(encoding='utf8'))
                    except (OSError,ValueError):continue
                    if saved.get('status')=='done' and saved.get('metadata',{}).get('request_sha256')==request['request_sha256']:
                        logdir.mkdir(parents=True,exist_ok=True);shutil.copy2(source,logdir/name);break
        response,meta=call_v2(llm,task,prompt,data,model,logdir,imgs,token_limit=limit,stream=True)
        calls.append(meta);return response
    def invalid_last():
        record=logdir/(calls[-1]['request_sha256'][:32]+'.json')
        saved=json.loads(record.read_text(encoding='utf-8'));saved['status']='invalid_schema'
        record.write_text(json.dumps(saved,ensure_ascii=False),encoding='utf-8')
    def fits(imgs,data=base,prompt=instruction):
        _,meta=v2_request('v2.reference.full',prompt,data,model,imgs,stream=True)
        return meta['images']<=150 and meta['request_bytes']<=12_000_000
    def compact_frames(rows):
        return [{k:f[k] for k in ('frame_id','frame_index','timestamp_ms','shot_id') if k in f} for f in rows]
    sampling=dict(original_frame_count=len(images),compression='original JPEG',interval_ms=manifest['parameters']['interval_ms'],
                  required_frame_ids=sorted(required_ids(manifest)),batches=[])
    if not fits(images):
        from PIL import Image
        # Capacity degradation is generic: first shrink images, then thin the
        # non-required evidence interval.  Required ASR/shot boundary frames
        # are retained at every level.
        compressed=None
        for edge,quality in ((512,80),(384,72),(256,60)):
            candidate=[]
            for f,p in images:
                with Image.open(p) as im:
                    im=im.convert('RGB');im.thumbnail((edge,edge));buffer=io.BytesIO();im.save(buffer,format='JPEG',quality=quality)
                    candidate.append((f,buffer.getvalue()))
            compressed=candidate
            sampling['compression']=f'{edge}px JPEG quality{quality}; original evidence retained'
            if fits(candidate):break
        images=compressed
    required=required_ids(manifest)
    all_images=list(images)
    if not fits(images):
        for interval in (2000,4000):
            selected=[];previous=-interval
            for item in all_images:
                f=item[0]
                if f['frame_id'] in required or f['timestamp_ms']-previous>=interval:
                    selected.append(item);previous=f['timestamp_ms']
            images=selected;sampling['interval_ms']=interval
            if fits(images):break
    sampled_frames=[f for f,_ in images];final_payload=payload(manifest,sampled_frames)
    transport_fallback=False
    if fits(images,final_payload):
        try:
            body=invoke('v2.reference.full',instruction,final_payload,images)
            eligible=sampled_frames
        except Exception as exc:
            message=str(exc).lower()
            if not any(token in message for token in ('remote end closed','connection reset','timed out','curl: (28)','curl: (56)','流式传输中断','流式连接在结果生成完毕前中断')):
                raise
            # Provider-side request timeout/close: fall through to the same
            # local coverage path used for oversized inputs.
            transport_fallback=True
            sampling['degraded_reason']='provider_transport_fallback'
    if not fits(images,final_payload) or transport_fallback:
        local_prompt=('完整原文提供表达背景。基于本批真实有序图片输出局部动作、细节与场景，统一用肯定句。'
            '只输出JSON {"observations":[{"frame_ids":["已有帧ID"],"visual_content":"真实可见事实"}]}。'
            '每个本批图片ID恰好覆盖一次，可将连续同类帧合组；组内有序。')
        observations=[];offset=0;batch_count=0
        local_limit=80 if transport_fallback else 140
        while offset<len(images):
            batch=images[offset:offset+local_limit]
            data=payload(manifest,[f for f,_ in batch]);data['global_frames']=compact_frames(base['frames'])
            while batch and not fits(batch,data,local_prompt):
                batch=batch[:-1];data=payload(manifest,[f for f,_ in batch]);data['global_frames']=compact_frames(base['frames'])
            # A one/two-frame local batch is a valid last-resort degradation;
            # rejecting it would turn a capacity issue into a hard failure.
            if not batch:raise ValueError('incomplete：局部请求容量不足')
            try:
                local=invoke('v2.reference.local',local_prompt,data,batch)
            except Exception as exc:
                message=str(exc).lower()
                if not any(token in message for token in ('remote end closed','connection reset','timed out','curl: (28)','curl: (56)','流式传输中断','流式连接在结果生成完毕前中断')) or len(batch)<=1:
                    raise
                # A provider timeout on a local batch is itself a signal to
                # halve the batch and retry, while preserving ordered coverage.
                local_limit=max(1,len(batch)//2)
                continue
            known={f['frame_id']:f for f,_ in batch};covered=[]
            try:
                strict_object(local,('observations',))
                if not isinstance(local['observations'],list):raise ValueError('局部观察列表无效')
                for obs in local['observations']:
                    strict_object(obs,('frame_ids','visual_content'))
                    covered.extend(refs(obs['frame_ids'],known));text(obs['visual_content'])
                if set(covered)!=set(known) or len(covered)!=len(known):raise ValueError('incomplete：局部观察漏帧或重复帧')
            except Exception:
                invalid_last();raise
            observations.append(local)
            sampling['batches'].append(dict(frame_ids=list(known),start_ms=batch[0][0]['timestamp_ms'],end_ms=batch[-1][0]['timestamp_ms']))
            batch_count+=1
            if batch_count>50:raise ValueError('incomplete：超过50批限制，未发布成功')
            if offset+len(batch)>=len(images):break
            offset+=max(1,len(batch)-2)
        keys=[item for i,item in enumerate(images) if item[0]['frame_id'] in required or i%100==0 or i==len(images)-1]
        final_payload=payload(manifest,[f for f,_ in keys]);final_payload.update(local_observations=observations,global_frames=compact_frames(base['frames']))
        if not fits(keys,final_payload):
            keys=joint_keys(images,manifest)
            final_payload=payload(manifest,[f for f,_ in keys]);final_payload.update(local_observations=observations,global_frames=compact_frames(base['frames']))
            while len(keys)>1 and not fits(keys,final_payload):
                keys=joint_keys(images,manifest,max(1,len(keys)//2))
                final_payload=payload(manifest,[f for f,_ in keys]);final_payload.update(local_observations=observations,global_frames=compact_frames(base['frames']))
        if not fits(keys,final_payload):raise ValueError('incomplete：完整联合复核的关键证据超过容量')
        sampling['joint_frame_ids']=[f['frame_id'] for f,_ in keys]
        body=invoke('v2.reference.joint',instruction,final_payload,keys)
        eligible=sampled_frames
    try:parsed=parse(body,manifest['segments'],eligible)
    except Exception:
        invalid_last();raise
    cleanup=clean_knowledge(parsed)
    sampling['actual_frame_ids']=[f['frame_id'] for f in eligible]
    sampling['actual_frame_count']=len(eligible)
    return dict(version=VERSION,knowledge_version=KNOWLEDGE_VERSION,**parsed,cleanup=cleanup,
                evidence_manifest=eligible,sampling=sampling,calls=calls,source_snapshot=dict(video_id=manifest['video_id'],preprocess_id=manifest['run_id'],
                source_sha256=manifest['source_sha256'],asr_sha256=digest(manifest['segments'])),
                prompt_sha256=prompt_hash(),model=v2_model_snapshot(model))


def effective_cases(reference):
    """Versioned eligible corpus for stage3; no index is built here."""
    with reference.store.db() as db:
        ids=[r[0] for r in db.execute("SELECT learning_id FROM av_learning_runs WHERE prompt_version=? AND status='done' ORDER BY created_at DESC,rowid DESC",(VERSION,))]
    seen=set();result=[]
    for lid in ids:
        job=reference.store.learning_get(lid);row=reference.detail(job['preprocess_id'])
        if row['video_id'] in seen or row.get('stale') or row['status']!='done':continue
        directory=reference.root/job['preprocess_id']/PREPROCESS
        try:
            manifest=load_manifest(row,directory)
            if digest(manifest)!=job['input']['manifest_sha256'] or image_hashes(manifest,directory)!=job['input']['image_hashes']:continue
        except (OSError,ValueError,KeyError):continue
        if reference.llm and job['model']!=v2_model_snapshot(reference.llm.get()):continue
        seen.add(row['video_id'])
        for case in job['result']['cases']:
            if case['review_status'] not in ('candidate','verified'):continue
            result.append(dict(case,global_id=lid+':'+case['case_id'],learning_id=lid,preprocess_id=job['preprocess_id'],
                               video_id=row['video_id'],version=VERSION))
    return result
