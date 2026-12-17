"""Infer searchable meanings from real Raw frames and reference experiences."""
from app.shared.visual_model import text, strings
from app.shared.visual_knowledge import KNOWLEDGE_STYLE

VERSION = 'production.contents.1'
PROMPT = '''理解当前真实Raw画面，借鉴给定参考视频的配画经验，推断片段适合承接的文案内容。
输出JSON {"clips":[{"start_frame_id":"已有帧ID","end_frame_id":"已有帧ID","evidence_frame_ids":["已有帧ID"],"suitable_contents":[{"content":"适合表达的一个完整意思","experience_ids":["已有经验ID"]}]}]}。
先理解当前画面实际发生的过程，再选择确实可迁移的经验，给出适合这段素材的表达内容。
同一片段可以承接多个不同意思，每项应完整、具体，不写零散标签、不扩写同义句、不生成完整广告文案。
只输出当前片段真正能承接的内容；与参考画面不必同款同人。没有可借鉴经验的片段可以不返回。
边界选择已有真实帧；每窗口最多8个片段，clips可为空。原文、素材ID、片段ID和时间由程序关联。
不输出画面描述、动作、场景、景别、表达角色等额外字段。''' + KNOWLEDGE_STYLE

BOUNDARY = '''结合给定的真实局部帧，确定当前可用片段更合适的起止位置，保留能够承接suitable_contents的完整过程。
返回JSON {"start_frame_id":"已有帧ID","end_frame_id":"已有帧ID"}。仅选择给定真实帧，不生成时间。'''


def parse_clips(body, frames, window_id, experiences):
    rows = body.get('clips')
    if not isinstance(rows, list) or len(rows) > 8:
        raise ValueError('片段用途列表无效')
    known = {f['frame_id']: f for f in frames}
    refs = {e['id'] for e in experiences}
    result = []
    for row in rows:
        a, b = known.get(row.get('start_frame_id')), known.get(row.get('end_frame_id'))
        if not a or not b or b['timestamp_ms']-a['timestamp_ms'] < 500:
            raise ValueError('片段边界须引用实际帧且至少覆盖500毫秒')
        evidence = strings(row.get('evidence_frame_ids'), '证据帧', 24)
        if not evidence or any(f not in known or not a['timestamp_ms'] <= known[f]['timestamp_ms'] <= b['timestamp_ms'] for f in evidence):
            raise ValueError('片段证据帧无效')
        contents = row.get('suitable_contents')
        if not isinstance(contents, list) or not 1 <= len(contents) <= 12:
            raise ValueError('请返回片段适合表达的完整内容')
        uses = []
        for entry in contents:
            ids = strings(entry.get('experience_ids'), '经验引用', 20)
            if not ids or any(e not in refs for e in ids):
                raise ValueError('片段用途须引用本批已有参考经验')
            content = text(entry.get('content'), '适合表达的内容', 400)
            existing = next((u for u in uses if u['content'] == content), None)
            if existing:
                existing['experience_ids'] = list(dict.fromkeys(existing['experience_ids']+ids))
            else:
                uses.append(dict(content=content, experience_ids=ids))
        result.append(dict(clip_id=f'{window_id}-C{len(result)+1}', schema_version=VERSION,
                           start_ms=a['timestamp_ms'], end_ms=b['timestamp_ms'],
                           suitable_contents=uses, evidence_frame_ids=evidence, boundary_state='sampled_frames'))
    return result


def merge_clips(rows):
    result = []
    for clip in sorted(rows, key=lambda c: (c['start_ms'], c['end_ms'])):
        contents = {u['content'] for u in clip['suitable_contents']}
        target = next((c for c in result if
            (c['start_ms'], c['end_ms']) == (clip['start_ms'], clip['end_ms']) or
            ({u['content'] for u in c['suitable_contents']} == contents and
             c['start_ms'] < clip['end_ms'] and clip['start_ms'] < c['end_ms'])), None)
        if target is None:
            result.append(dict(clip, suitable_contents=[dict(u, experience_ids=list(u['experience_ids'])) for u in clip['suitable_contents']]))
            continue
        target['start_ms'] = min(target['start_ms'], clip['start_ms'])
        target['end_ms'] = max(target['end_ms'], clip['end_ms'])
        target['evidence_frame_ids'] = list(dict.fromkeys(target['evidence_frame_ids']+clip['evidence_frame_ids']))
        for use in clip['suitable_contents']:
            old = next((u for u in target['suitable_contents'] if u['content'] == use['content']), None)
            if old:
                old['experience_ids'] = list(dict.fromkeys(old['experience_ids']+use['experience_ids']))
            else:
                target['suitable_contents'].append(dict(use, experience_ids=list(use['experience_ids'])))
    for index, clip in enumerate(result):
        clip['clip_id'] = f'C{index+1}'
        for k, use in enumerate(clip['suitable_contents']):
            use['id'] = f'U{k+1}'
    return result
