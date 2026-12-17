"""Learn reusable copy-to-picture methods from existing transcript and frames."""
from collections import defaultdict

from app.shared.visual_model import call, text, strings
from app.shared.visual_knowledge import KNOWLEDGE_STYLE

PROMPT_VERSION = 'reference.experience.2'
SYSTEM = '''结合给定真实画面及已经确定的口播，学习可用于推断自有素材表达用途的配画经验。
输出JSON {"experiences":[{"transcript_segment_ids":["已有口播段ID"],"frame_ids":["已有证据帧ID"],"expression_intent":"这段文案表达的完整意思","visual_method":"原视频通过怎样的画面过程和组织承接这层意思，同类画面可以怎样用于表达"}]}。
一条经验可以包含相邻多段口播和多个镜头。围绕具体音画用法提炼，数组可以为空。visual_method聚焦可迁移的画面过程及组合方法，不提取字幕样式、配乐、配音或具体商品颜色款号。
口播原文已确定，仅选择已有口播ID；原文、经验ID、视频信息和时间由程序关联，不生成这些字段。
理解画面后直接提炼经验，不输出画面描述、动作、场景、角色、关系类别等额外字段。''' + KNOWLEDGE_STYLE


def learning_units(row):
    """Overlapping real evidence windows cover the entire preprocessed video."""
    speeches = row['result'].get('segments', [])
    if row['result'].get('transcript_status') not in ('done', 'partial') or not speeches:
        raise ValueError('请先准备已有的有效转写；音画经验学习不重新转写')
    frames = sorted(row['frames'], key=lambda f: f['timestamp_ms'])
    units, cursor = [], 0
    while cursor < len(frames):
        group = []
        for f in frames[cursor:]:
            if group and (len(group) >= 24 or f['timestamp_ms']-group[0]['timestamp_ms'] > 30000):
                break
            group.append(f)
        a, b = group[0]['timestamp_ms'], group[-1]['timestamp_ms']+1
        linked = [s for s in speeches if s['start_ms'] < b and a < s['end_ms']]
        if linked:
            units.append(dict(frames=group, transcript_segments=linked))
        if cursor+len(group) >= len(frames):
            break
        cursor += max(1, len(group)-2)
    if not units:
        raise ValueError('已有口播与真实证据帧没有可学习的对应区间')
    return units


def parse_experiences(body, unit):
    rows = body.get('experiences')
    if not isinstance(rows, list) or len(rows) > 40:
        raise ValueError('配画经验列表无效')
    frames = {f['frame_id']: f for f in unit['frames']}
    speeches = {s['segment_id']: s for s in unit['transcript_segments']}
    result = []
    for row in rows:
        tids = strings(row.get('transcript_segment_ids'), '口播引用', 40)
        fids = strings(row.get('frame_ids'), '帧引用', 24)
        if not tids or not fids or any(t not in speeches for t in tids) or any(f not in frames for f in fids):
            raise ValueError('配画经验引用了不存在的口播或证据帧')
        # Every linked speech must have observed frames in its actual interval.
        if any(not any(speeches[t]['start_ms'] <= frames[f]['timestamp_ms'] < speeches[t]['end_ms'] for f in fids) for t in tids):
            raise ValueError('配画经验的口播与证据帧没有真实时间对应')
        tids.sort(key=lambda t: speeches[t]['start_ms'])
        fids.sort(key=lambda f: frames[f]['timestamp_ms'])
        result.append(dict(transcript_segment_ids=tids, frame_ids=fids,
                           expression_intent=text(row.get('expression_intent'), '表达意图', 600),
                           visual_method=text(row.get('visual_method'), '配画方法', 1800)))
    return result


def analyze(llm, source, row, frame_dir, progress=None):
    from pathlib import Path
    model = llm.get()
    units, records, image_count = learning_units(row), [], 0
    for index, unit in enumerate(units):
        if progress:
            progress(index+1, len(units))
        body, _ = call(llm, 'reference_experiences', SYSTEM, unit, model,
                       [(f, Path(frame_dir)/(f['frame_id']+'.jpg')) for f in unit['frames']])
        records.extend(parse_experiences(body, unit))
        image_count += len(unit['frames'])
    frames = {f['frame_id']: f for f in row['frames']}
    speeches = {s['segment_id']: s for s in row['result']['segments']}
    visuals, cases, seen = [], [], set()
    for record in records:
        key = (tuple(record['transcript_segment_ids']), record['expression_intent'], record['visual_method'])
        if key in seen:
            continue
        seen.add(key)
        linked = []
        grouped = defaultdict(list)
        for fid in record['frame_ids']:
            grouped[frames[fid]['shot_id']].append(fid)
        for sid, fids in grouped.items():
            vid = 'V'+str(len(visuals)+1)
            visuals.append(dict(segment_id=vid, shot_id=sid, frame_ids=fids,
                                start_ms=frames[fids[0]]['timestamp_ms'], end_ms=frames[fids[-1]]['timestamp_ms']+1,
                                time_basis='observed_frames', review_status='candidate'))
            linked.append(vid)
        cases.append(dict(case_id='C'+str(len(cases)+1), schema_version=PROMPT_VERSION,
                          transcript_segment_ids=record['transcript_segment_ids'], visual_segment_ids=linked,
                          original_text=''.join(speeches[t]['text'] for t in record['transcript_segment_ids']),
                          expression_intent=record['expression_intent'], visual_method=record['visual_method'],
                          review_status='candidate'))
    return visuals, cases, image_count


def available_experiences(reference):
    if reference is None:
        return []
    with reference.store.db() as db:
        ids = [r[0] for r in db.execute("SELECT learning_id FROM av_learning_runs WHERE status='done' AND prompt_version=? ORDER BY created_at DESC,rowid DESC", (PROMPT_VERSION,))]
    chosen, results = set(), []
    for lid in ids:
        job = reference.store.learning_get(lid)
        source = reference.detail(job['preprocess_id'])
        if job['video_id'] in chosen or source.get('stale') or source['status'] != 'done':
            continue
        chosen.add(job['video_id'])
        visuals = {v['segment_id']: v for v in job['visual_segments'] if v.get('review_status') != 'rejected'}
        speech = {s['segment_id']: s for s in source['result']['segments']}
        for case in job['av_cases']:
            if case.get('schema_version') != PROMPT_VERSION or case.get('review_status') == 'rejected':
                continue
            linked = [visuals[v] for v in case['visual_segment_ids'] if v in visuals]
            if len(linked) != len(case['visual_segment_ids']) or not linked:
                continue
            results.append(dict(id=lid+':'+case['case_id'], learning_id=lid, preprocess_id=job['preprocess_id'],
                                video_id=job['video_id'], original_text=''.join(speech[t]['text'] for t in case['transcript_segment_ids']),
                                expression_intent=case['expression_intent'], visual_method=case['visual_method'],
                                start_ms=min(v['start_ms'] for v in linked), end_ms=max(v['end_ms'] for v in linked)))
    return results
