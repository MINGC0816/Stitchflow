"""Stage 08: evidence-bound visual observations. No transcript or copywriting input.

A frame timestamp is a measured fact. Observation intervals are only bounded by
sampled frame timestamps and MUST NOT be treated as precise action cut points.
"""
import base64
import json
from pathlib import Path

from app.shared.llm_settings import StructuredOutputUnsupported
from app.shared.visual_knowledge import KNOWLEDGE_STYLE

ALGORITHM = 'stage08.visual.4'
MAX_WINDOWS = 180
MAX_IMAGES = 6
MAX_OBSERVATIONS = 8

SYSTEM = '''你是服装行业泛文案的视频表达知识提炼员。目标是把真实画面整理成以后可以用于文案匹配的可迁移知识。
根据按实际时间排列的画面，归纳主体动作、景别和构图能承担的表达作用，以及搭配新文案的具体用法。
例如手部翻看与面料特写可承接关注品质，整理货品可表达用心经营，陈列与空间镜头可营造轻松选择的氛围。学习行为支撑与氛围表达，拓展同一素材的复用方式。
description用一句话定位画面；重点填写visual_role、matching_intents和transferable_knowledge，说明如何取景、搭配文案和组合镜头。匹配围绕泛文案意图，具体商品作为画面背景。
输出纯JSON对象：{"summary":"这组画面可复用的表达角色","observations":[{"description":"一句简短的画面内容","visual_role":"画面表达角色","matching_intents":["可匹配的泛文案意图"],"transferable_knowledge":"迁移到新文案的画面方法与组合建议","action":"画面动作","scene":"环境","subjects":["主体"],"objects":["物体"],"camera":"景别与角度","start_frame_id":"F000001","end_frame_id":"F000002","evidence_frame_ids":["F000001","F000002"]}]}。
同一窗口可有1～8项观察。帧ID选自本次输入，首尾帧属于evidence_frame_ids。只返回以上字段。''' + KNOWLEDGE_STYLE


def windows(shots, frames):
    """Small ordered 6-second evidence windows; sample max six real stored frames."""
    result = []
    by_shot = {}
    for f in frames:
        by_shot.setdefault(f['shot_id'], []).append(f)
    for shot in shots:
        sid = shot['shot_id']
        rows = sorted(by_shot.get(sid, []), key=lambda x: x['timestamp_ms'])
        if not rows:
            raise ValueError(f'{sid} 缺少第07阶段的真实证据帧')
        start = shot['start_ms']
        for i, a in enumerate(range(start, shot['end_ms'], 6000)):
            group = [f for f in rows if a <= f['timestamp_ms'] < min(a+6000, shot['end_ms'])]
            if not group:
                # Some very short windows may have no sampled frame; do not invent images.
                continue
            if len(group) > MAX_IMAGES:
                indices = [(k*(len(group)-1))//(MAX_IMAGES-1) for k in range(MAX_IMAGES)]
                selected = [group[j] for j in indices]
            else:
                selected = group
            result.append({'window_id':f'{sid}-W{i+1:04d}', 'shot_id':sid,
                           'start_ms':a, 'end_ms':min(a+6000,shot['end_ms']),
                           'frames':[{'frame_id':x['frame_id'],'timestamp_ms':x['timestamp_ms']} for x in selected]})
            if len(result) > MAX_WINDOWS:
                raise ValueError('视频证据窗口超过180组，请选择较短的视频或减少第07阶段的镜头划分')
    return result


def _text(value, name, limit=380):
    if not isinstance(value,str) or len(value.strip()) > limit:
        raise ValueError(f'视觉模型字段 {name} 的类型或长度不合法')
    return value.strip()


def _text_list(value, name):
    if not isinstance(value,list) or len(value)>12:
        raise ValueError(f'视觉模型字段 {name} 不合法')
    return [_text(v,name,90) for v in value]


def _knowledge_text(value, name, limit=500, fallback=''):
    if value is None:
        return fallback
    return _text(value, name, limit)


def validate_response(raw, window):
    """Reject ungrounded IDs, fabricated intervals and malformed model results."""
    if not isinstance(raw,str) or len(raw)>50000:
        raise ValueError('模型响应为空或过长')
    clean=raw.strip()
    if clean.startswith('```'):
        lines=clean.splitlines()
        if len(lines)>2 and lines[-1].strip()=='```':clean='\n'.join(lines[1:-1]).strip()
    try: data=json.loads(clean)
    except ValueError: raise ValueError('模型没有返回有效JSON，结果未保存为视觉事实') from None
    if not isinstance(data,dict) or not isinstance(data.get('observations'),list):
        raise ValueError('模型没有返回有效的视觉观察结构')
    obs=data['observations']
    if not 1<=len(obs)<=MAX_OBSERVATIONS:
        raise ValueError('每个视觉窗口应返回1～8项观察')
    index={f['frame_id']:(i,f['timestamp_ms']) for i,f in enumerate(window['frames'])}
    cleaned=[]
    for item in obs:
        if not isinstance(item,dict):raise ValueError('视觉观察项目必须是对象')
        ev=item.get('evidence_frame_ids')
        if not isinstance(ev,list) or not ev or len(ev)>MAX_IMAGES or len(set(ev))!=len(ev):
            raise ValueError('视觉观察缺少有效证据帧')
        if any(not isinstance(fid,str) or fid not in index for fid in ev):
            raise ValueError('模型引用了不存在的证据帧')
        start=item.get('start_frame_id');end=item.get('end_frame_id')
        if start not in ev or end not in ev or index[start][0]>index[end][0]:
            raise ValueError('视觉区间必须由有效证据帧确定')
        if any(not index[start][0]<=index[fid][0]<=index[end][0] for fid in ev):
            raise ValueError('证据帧超出视觉区间范围')
        cleaned.append(dict(description=_text(item.get('description'),'description'),
                            visual_role=_knowledge_text(item.get('visual_role'),'visual_role',180,'未归纳表达角色'),
                            matching_intents=_text_list(item.get('matching_intents',[]),'matching_intents'),
                            transferable_knowledge=_knowledge_text(item.get('transferable_knowledge'),'transferable_knowledge'),
                            action=_text(item.get('action'),'action',160),
                            scene=_text(item.get('scene'),'scene',160),
                            subjects=_text_list(item.get('subjects'),'subjects'),
                            objects=_text_list(item.get('objects'),'objects'),
                            camera=_text(item.get('camera'),'camera',160),
                            start_frame_id=start,end_frame_id=end,
                            observed_start_ms=index[start][1],observed_end_ms=index[end][1],
                            evidence_frame_ids=ev,
                            time_basis='single_frame_only' if index[start][0]==index[end][0] else 'sampled_frames_only'))
    return {'summary':_text(data.get('summary'),'summary',500), 'observations':cleaned}


def analyze_window(llm, source_dir, window, model_snapshot):
    """Send only actual local JPEG bytes, with no transcript, subtitle text or API key logging."""
    messages=[{'role':'system','content':SYSTEM}]
    parts=[{'type':'text','text':'请按画面顺序提炼表达作用、匹配意图和复用方法。画面帧ID：'+
            '、'.join(f"{f['frame_id']}@{f['timestamp_ms']}ms" for f in window['frames'])}]
    for f in window['frames']:
        path=Path(source_dir)/(f['frame_id']+'.jpg')
        if not path.is_file() or not path.resolve().is_relative_to(Path(source_dir).resolve()):
            raise ValueError('第07阶段的证据帧文件不存在')
        binary=path.read_bytes()
        if not binary.startswith(b'\xff\xd8') or not binary.endswith(b'\xff\xd9'):
            raise ValueError('第07阶段证据图片无效')
        if len(binary)>6*1024*1024:raise ValueError('证据图片过大，已拒绝发送模型')
        parts.append({'type':'text','text':f"证据帧 {f['frame_id']} · {f['timestamp_ms']}ms"})
        parts.append({'type':'image_url','image_url':{'url':'data:image/jpeg;base64,'+base64.b64encode(binary).decode('ascii'),'detail':'low'}})
    messages.append({'role':'user','content':parts})
    overrides={k:model_snapshot[k] for k in ('base_url','model','temperature','max_tokens','timeout_seconds') if k in model_snapshot}
    try:
        raw=llm.chat(messages,stream=True,token_limit=3500,overrides=overrides,response_format={'type':'json_object'})
    except StructuredOutputUnsupported:
        raw=llm.chat(messages,stream=True,token_limit=3500,overrides=overrides)
    return validate_response(raw,window)
