"""结构化视觉打标：抽样真实帧，只产出可检索的衣物与手部标签。

No prose is generated. The model is asked for colour + garment kind + details,
which is exactly what the pairing and the search need. The stage is NOT taken
from the model: the folder already labels it, and a disagreement is recorded in
`stage_hint` for a human to see instead of silently overriding the folder.
"""
import json
import tempfile
from pathlib import Path

from app.production.production_media import binary, run
from app.production.production_material_v2 import STAGE_KEYS
from app.shared.visual_model import call, text as vtext, strings
from app.shared.visual_knowledge import KNOWLEDGE_STYLE

VERSION = 'material.labels.1'
FRAMES = 10

PROMPT = '''你在为一间女装实体店的第一视角素材打标签，用于后续按款式检索和剪辑。
只看画面里真实出现的衣物，输出JSON：
{"garments":[{"color":"颜色","kind":"品类","details":["细节"]}],"hands":["手部特征"],"stage_hint":"pick|fold|pack"}
规则：
- garments 只写画面中主角衣物（被拿起、被整理、被装进袋子那几件），最多 6 项；颜色用一个字（黑/白/灰/棕/米/蓝/绿/红/粉/紫/黄），品类用一个词（卫衣/毛衣/针织衫/开衫/马甲/外套/大衣/衬衫/裤/牛仔裤/裙）。
- details 只写确实看得到的特征，如 连帽/抽绳/毛领/菱格/绗缝/条纹/牛仔/破洞，没有就给空数组。
- hands 描述操作者的手部或袖子特征，如 银色戒指/深色美甲/黑色长袖/白色内袖，没有就给空数组。
- stage_hint 是画面判断的阶段：pick=在衣架前取下衣服，fold=桌面铺平折叠，pack=装袋写单封箱。
- 不要输出画面描述、镜头语言、推荐或文案。''' + KNOWLEDGE_STYLE

MAX_FRAMES_BYTES = 950000


def sample_frames(source, folder, count=FRAMES):
    """Evenly spaced small JPEG frames; kept under the model's size limit."""
    from app.production.production_media import probe
    folder = Path(folder)
    duration = probe(source)['duration_ms'] / 1000
    out = []
    for index in range(count):
        target = folder / ('f%02d.jpg' % index)
        at = duration * (index + 0.5) / count
        run([binary('ffmpeg'), '-v', 'error', '-y', '-ss', '%.3f' % at,
             '-i', str(source), '-frames:v', '1', '-vf', 'scale=768:-2', '-q:v', '4', str(target)], 120)
        if target.is_file() and 0 < target.stat().st_size <= MAX_FRAMES_BYTES:
            out.append(target)
    return out


def parse(body):
    if not isinstance(body, dict):
        raise ValueError('标签结果必须是 JSON 对象')
    garments = []
    rows = body.get('garments')
    if rows is not None:
        if not isinstance(rows, list) or len(rows) > 12:
            raise ValueError('衣物列表无效')
        for row in rows:
            if not isinstance(row, dict):
                continue
            colour = vtext(row.get('color'), '颜色', 12, empty=True)
            kind = vtext(row.get('kind'), '品类', 20, empty=True)
            if not kind:
                continue
            details = strings(row.get('details') or [], '衣物细节', 8)
            garments.append(dict(color=colour, kind=kind, details=details))
    hands = strings(body.get('hands') or [], '手部特征', 8)
    hint = vtext(body.get('stage_hint'), '阶段判断', 12, empty=True)
    if hint and hint not in STAGE_KEYS:
        hint = ''
    return dict(garments=garments, hands=hands, stage_hint=hint)


def label_one(service, asset_id, llm=None, model=None):
    """Label one asset: sample frames, ask the model, store structured tags."""
    asset = service.asset(asset_id)
    meta = asset['metadata']
    source = service.path(asset['path'])
    llm = llm or getattr(service, 'llm', None)
    if llm is None:
        raise ValueError('视觉打标需要可用的模型配置')
    model = model or llm.get()
    if not model.get('has_api_key'):
        raise ValueError('请先配置模型服务，再运行视觉打标')
    with tempfile.TemporaryDirectory(prefix='label-') as tmp:
        frames = sample_frames(source, tmp)
        if not frames:
            raise ValueError('无法从素材中抽到有效帧')
        payload = dict(asset=dict(name=asset['name'], duration_ms=meta.get('duration_ms')))
        response, metric = call(llm, 'material_label', PROMPT, payload,
                                model, images=[(dict(index=i), path) for i, path in enumerate(frames)])
    parsed = parse(response)
    tags = service.library.tags(asset_id) or {}
    service.library.tag(asset_id, garments=parsed['garments'], hands=parsed['hands'],
                        stage_hint=parsed['stage_hint'],
                        note=('画面阶段与文件夹一致' if parsed['stage_hint'] == tags.get('stage')
                              else ('画面更像 ' + parsed['stage_hint'] if parsed['stage_hint'] else None)))
    return dict(asset_id=asset_id, name=asset['name'], **parsed,
                metric=metric, frames=len(frames), store_stage=tags.get('stage'))


def label_assets(service, asset_ids=None, limit=None):
    """Submit labelling for the given assets (default: every untagged pick/fold clip)."""
    if asset_ids is None:
        rows = service.library.search({'page_size': 100})
        asset_ids = [item['id'] for item in rows['items']
                     if not item['tags']['garments'] and item['tags']['stage'] in ('pick', 'fold')]
    if not isinstance(asset_ids, list):
        raise ValueError('素材编号列表无效')
    ids = [a for a in asset_ids if isinstance(a, str)]
    if not ids:
        raise ValueError('没有需要打标的素材')
    if limit is not None:
        ids = ids[:int(limit)]
    # 视觉调用经由 curl 子进程，串行执行才稳定；并发会互相打断管道。
    from concurrent.futures import ThreadPoolExecutor
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='material-label')

    def run_all():
        done, errors = [], []
        for asset_id in ids:
            try:
                done.append(label_one(service, asset_id))
            except Exception as exc:
                errors.append(dict(asset_id=asset_id, error=str(exc)[:300]))
        return dict(labelled=len(done), errors=errors, items=done)

    return dict(queued=len(ids), asset_ids=ids, futures=[pool.submit(run_all)])
