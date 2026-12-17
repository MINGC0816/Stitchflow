"""Stage 08: one multimodal request produces separately verifiable visual facts and AV cases.

The input is existing *real* Stage-07 frames and an ASR snapshot. No synthetic
frames, guessed timestamps, fabricated speech, or second model invocation.
"""
import base64
import json
import re
from collections import defaultdict
from pathlib import Path
from app.shared.visual_knowledge import KNOWLEDGE_STYLE

PROMPT_VERSION = 'stage08.6'
MAX_DURATION_MS = 180_000
MAX_IMAGES = 32
MAX_IMAGE_BYTES = 950_000
MAX_TOTAL_BYTES = 12_000_000
RELATIONS = {'direct', 'behavior_support', 'atmosphere'}

SYSTEM = '''你是服装行业泛文案的视频表达知识提炼员。目标是学习以后能用于文案匹配、选片和编排的画面方法。
根据按时间排列的画面和对齐口播，提炼画面的表达作用、可匹配意图、迁移方法，以及原视频怎样用画面承接文案。
直接呈现、行为支撑、氛围补充都属于有效的音画关系。例如翻看面料可支撑重视品质，整理货品可承接用心经营，安静陈列可营造自由选择的氛围。
重点说明动作、景别、画面顺序和节奏如何服务表达，以及换一篇泛文案时怎样复用。具体商品作为画面背景，经验围绕经营理念、品质态度、服务、体验和信任等意图归纳。
视觉段可在一个镜头内按表达作用细分。frame_ids选自输入并属于对应shot_id；时间由程序使用帧PTS确定。
案例关联已返回的视觉段与真实ASR段，同一画面与口播可多对多关联。仅输出有内容的片段和案例，数组可为空。
transferable_experience、visual_role和matching_intents是未来匹配的主要知识；visual_facts用一句话定位画面内容。
仅返回一个合法JSON对象，不要Markdown或额外解释。格式：
{"visual_segments":[{"id":"V1","shot_id":"S0001","frame_ids":["F000001"],"visual_facts":"一句简短的画面内容","visual_role":"画面承担的表达角色","matching_intents":["可匹配的泛文案意图"],"transferable_experience":"怎样把画面方法迁移到新文案","actions":["动作"],"scene":"场景"}],"av_cases":[{"id":"C1","transcript_segment_ids":["T0"],"visual_segment_ids":["V1"],"expression_intent":"原文表达意图","relation_type":"direct|behavior_support|atmosphere","reason":"画面如何承接表达","transferable_experience":"可复用的画面方法与编排方式"}]}
relation_type选择direct/behavior_support/atmosphere。只返回以上字段。''' + KNOWLEDGE_STYLE


def choose_frames(shots, frames, segments, limit=MAX_IMAGES):
    """Prefer coverage of every physical shot, then ASR and temporal changes."""
    groups = defaultdict(list)
    for f in frames:
        groups[f['shot_id']].append(f)
    if len(shots) > limit:
        raise ValueError(f'视频有{len(shots)}个镜头，超过单次分析可覆盖的{limit}个；请先处理较短视频')
    selected = {}
    def add(frame):
        if frame is not None and len(selected) < limit:
            selected[frame['frame_id']] = frame
    for s in shots:
        group = groups.get(s['shot_id'], [])
        if not group:
            raise ValueError('镜头缺少真实证据帧')
        add(group[len(group)//2])
    # Cover ASR midpoints where possible, without making the transcript the
    # sole source of visual evidence.
    ordered = sorted(frames, key=lambda f:f['timestamp_ms'])
    for s in segments:
        mid = (s['start_ms']+s['end_ms'])/2
        if ordered:
            add(min(ordered,key=lambda f:abs(f['timestamp_ms']-mid)))
    for s in shots:
        group = groups[s['shot_id']]
        add(group[0]); add(group[-1])
    # Uniformly fill the remaining slots across real sampled frames.
    for k in range(min(limit, len(ordered))):
        index=round(k*(len(ordered)-1)/max(1,min(limit,len(ordered))-1))
        add(ordered[index])
    return sorted(selected.values(),key=lambda f:f['timestamp_ms'])


def request_messages(source, row, frame_dir):
    result = row['result']
    if result['metadata']['duration_ms'] > MAX_DURATION_MS:
        raise ValueError('当前仅支持不超过180秒的参考视频单次联合学习，请选择较短视频')
    speech = result['transcript_status'] in ('done','partial')
    segments = result['segments'] if speech else []
    chosen = choose_frames(row['shots'],row['frames'],segments)
    if not chosen:
        raise ValueError('当前预处理版本没有可用证据帧')
    info = {
        'video_id':row['video_id'], 'duration_ms':result['metadata']['duration_ms'],
        'sampling_note':'画面按实际帧PTS排列，引用frame_ids定位画面；程序负责对应时间',
        'shots':[{k:s[k] for k in ('shot_id','start_ms','end_ms')} for s in row['shots']],
        'transcript_status':result['transcript_status'],
        'transcript_segments':[{k:s[k] for k in ('segment_id','start_ms','end_ms','text')} for s in segments],
        'frames':[{k:f[k] for k in ('frame_id','shot_id','timestamp_ms')} for f in chosen],
    }
    content = [{'type':'text','text':'请提炼可迁移的画面方法与音画表达经验。\n'+json.dumps(info,ensure_ascii=False)}]
    total=0
    for f in chosen:
        path=Path(frame_dir)/(f['frame_id']+'.jpg')
        if not path.is_file(): raise ValueError('预处理证据帧文件缺失：'+f['frame_id'])
        data=path.read_bytes()
        if not data.startswith(b'\xff\xd8\xff') or len(data)>MAX_IMAGE_BYTES:
            raise ValueError('证据帧格式或大小不符合要求：'+f['frame_id'])
        total+=len(data)
        if total>MAX_TOTAL_BYTES: raise ValueError('证据帧数据过大，请减少单次视频范围')
        content.append({'type':'text','text':f"实际证据帧 {f['frame_id']} · {f['timestamp_ms']}ms · {f['shot_id']}"})
        content.append({'type':'image_url','image_url':{'url':'data:image/jpeg;base64,'+base64.b64encode(data).decode('ascii'),'detail':'low'}})
    if not speech:
        content[0]['text']='当前没有可靠口播分段：只能输出visual_segments，av_cases必须为空。\n'+content[0]['text']
    return [{'role':'system','content':SYSTEM},{'role':'user','content':content}], chosen


def _string(value, name, maxlen=1500, allow_empty=False):
    if not isinstance(value,str) or (not allow_empty and not value.strip()) or len(value)>maxlen:
        raise ValueError(f'模型返回的{name}无效')
    return value.strip()


def _ids(value, allowed, field, min_items=1):
    if not isinstance(value,list) or not min_items<=len(value)<=40 or len(value)!=len(set(map(str,value))):
        raise ValueError(f'模型返回的{field}无效')
    if any(not isinstance(v,str) or v not in allowed for v in value):
        raise ValueError(f'模型引用了不存在的{field}')
    return value


def _tags(value, name):
    if value is None:
        return []
    if not isinstance(value,list) or len(value)>12 or any(not isinstance(v,str) or not v.strip() or len(v)>80 for v in value):
        raise ValueError(f'模型返回的{name}无效')
    return [v.strip() for v in value]


def parse_response(text, row, selected):
    """Fail closed on fabricated evidence, unaligned cases or malformed output."""
    if not isinstance(text,str) or len(text)>450_000:
        raise ValueError('模型输出过大或格式无效')
    cleaned=text.strip()
    if cleaned.startswith('```'):
        cleaned=re.sub(r'^```(?:json)?\s*|\s*```$', '', cleaned, flags=re.I).strip()
    try: body=json.loads(cleaned)
    except (TypeError,ValueError): raise ValueError('模型没有返回有效的JSON分析结果') from None
    if not isinstance(body,dict) or not isinstance(body.get('visual_segments'),list) or not isinstance(body.get('av_cases'),list):
        raise ValueError('模型结果缺少视觉片段或音画案例数组')
    if len(body['visual_segments'])>150 or len(body['av_cases'])>150:
        raise ValueError('模型返回的片段或案例数量异常')
    shots={s['shot_id']:s for s in row['shots']}
    frames={f['frame_id']:f for f in selected}
    speeches={s['segment_id']:s for s in row['result']['segments']} if row['result']['transcript_status'] in ('done','partial') else {}
    visuals={}
    for item in body['visual_segments']:
        if not isinstance(item,dict): raise ValueError('视觉片段必须为对象')
        vid=_string(item.get('id'),'视觉片段ID',40)
        if not re.fullmatch('V[1-9][0-9]*',vid) or vid in visuals: raise ValueError('视觉片段ID重复或无效')
        sid=item.get('shot_id')
        if sid not in shots: raise ValueError('视觉片段引用不存在的镜头')
        evidence=_ids(item.get('frame_ids'),frames,'视觉证据帧')
        if any(frames[f]['shot_id']!=sid for f in evidence):
            raise ValueError(f'视觉片段{vid}引用了其他镜头的证据帧，拒绝建立错误关联')
        # Stage-07 FFmpeg PTS is authoritative. Ignore any legacy timing fields
        # returned by a model; do not infer precise action start/end from stills.
        evidence=sorted(evidence,key=lambda f:(frames[f]['timestamp_ms'],f))
        timestamps=[frames[f]['timestamp_ms'] for f in evidence]
        start,end=min(timestamps),max(timestamps)+1  # Inclusive observed PTS as half-open interval.
        shot=shots[sid]
        if not shot['start_ms']<=start<end<=shot['end_ms']:
            raise ValueError(f'视觉片段{vid}的真实证据帧时间不在所属镜头内')
        acts=item.get('actions')
        if not isinstance(acts,list) or len(acts)>12: raise ValueError('视觉动作列表无效')
        acts=[_string(x,'动作名称',80) for x in acts]
        visuals[vid]=dict(segment_id=vid,shot_id=sid,start_ms=start,end_ms=end,frame_ids=evidence,
                          visual_facts=_string(item.get('visual_facts'),'视觉事实'),
                          visual_role=_string(item.get('visual_role') or '未归纳表达角色','画面表达角色',240),
                          matching_intents=_tags(item.get('matching_intents'),'可匹配意图'),
                          transferable_experience=_string(item.get('transferable_experience') or '', '可迁移经验',1500,True),
                          actions=acts,scene=_string(item.get('scene'),'场景',400,True),
                          time_basis='observed_frames',review_status='candidate')
    cases={}
    for item in body['av_cases']:
        if not isinstance(item,dict):raise ValueError('音画案例必须为对象')
        cid=_string(item.get('id'),'案例ID',40)
        if not re.fullmatch('C[1-9][0-9]*',cid) or cid in cases: raise ValueError('案例ID重复或无效')
        tids=_ids(item.get('transcript_segment_ids'),speeches,'口播分段')
        vids=_ids(item.get('visual_segment_ids'),visuals,'视觉片段')
        if item.get('relation_type') not in RELATIONS: raise ValueError('音画关系类型无效')
        # Coarse AV alignment uses the *real* Stage-07 shot/ASR intersections,
        # not made-up action boundaries nor the narrow timestamp range of stills.
        # This only supports a candidate relationship; semantics remain reviewable.
        aligned={(a['shot_id'],a['segment_id']) for a in row.get('alignments',[])}
        if 'alignments' not in row:
            aligned={(shot_id,tid) for shot_id,shot in shots.items() for tid,sp in speeches.items()
                     if max(shot['start_ms'],sp['start_ms'])<min(shot['end_ms'],sp['end_ms'])}
        if not any((visuals[v]['shot_id'],t) in aligned for t in tids for v in vids):
            raise ValueError('音画案例的引用不在任何真实镜头与口播对齐关系中')
        cases[cid]=dict(case_id=cid,transcript_segment_ids=tids,visual_segment_ids=vids,
                        expression_intent=_string(item.get('expression_intent'),'表达意图'),
                        relation_type=item['relation_type'],reason=_string(item.get('reason'),'音画关系依据'),
                        transferable_experience=_string(item.get('transferable_experience'),'可迁移经验'),
                        review_status='candidate')
    return list(visuals.values()),list(cases.values())


def analyze(llm, source, row, frame_dir):
    messages,selected=request_messages(source,row,frame_dir)
    # Never pretend that a text-only provider accepted the images. Provider
    # incompatibility is a failed job, not an empty or fabricated result.
    raw=llm.chat(messages, stream=True)
    visuals,cases=parse_response(raw,row,selected)
    return visuals,cases,len(selected)
