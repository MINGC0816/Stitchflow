"""Prepare isolated real-media fixtures for desktop browser acceptance."""
import json
import sqlite3
from pathlib import Path
from app.creation.creative_store import CreativeStore
from app.production.production_service import ProductionService
from app.production.production_media import binary,run
from app.video.video_project_store import VideoProjectStore
from app.video.video_editor_shots import save


def main():
    data=Path('data/shot-workbench-uiqa-20261202').resolve();data.mkdir(parents=True,exist_ok=True)
    production=ProductionService(data);projects=VideoProjectStore(production.store,CreativeStore(data/'content_workbench.db'))
    assets=[]
    for i,color in enumerate(('steelblue','tan','darkseagreen')):
        path=data/f'fixture-{i}.mp4'
        if not path.exists():run([binary('ffmpeg'),'-v','error','-y','-f','lavfi','-i',f'color={color}:s=180x320:r=15','-t','32','-c:v','libx264','-threads','1','-pix_fmt','yuv420p',str(path)])
        assets.append(production.import_asset(path,path.name)['asset'])
    script='\n'.join(['今天来了一位章丘的二胎宝妈，','平时忙着带两个孩子，没什么时间逛街，','今天终于有空，过来给自己挑挑衣服。','姐姐说，平时带娃穿着得舒服，','但也想穿得有点质感，不能光图方便。','我们就按她平时的需要帮她搭配，','带孩子出门能穿，偶尔跟朋友吃个饭也合适，','选的单品还能换着搭，不用每天费心想。','试下来姐姐特别满意，最后带走了十件。','她说，这一趟把自己的衣服也安排好了，真省心。','得到姐姐这份认可和信任，我也挺有成就感的。','难得出来一趟，能帮她选到合适的，就觉得特别值得。','爱孩子的同时，咱们也别忘了好好爱自己。'])
    project=projects.create(dict(name='镜头编辑验收',script=script,duration_ms=52750))
    def edit(op,**kw):
        nonlocal project
        project=projects.mutate(project['id'],dict(op=op,revision=project['revision'],**kw))
    for at in (7250,11000,17750,21250,25750,27500,29750,33750,38500,43250,48500):
        target=next(s for s in project['shots'] if s['start_ms']<at<s['end_ms'])
        edit('shot_split',shot_id=target['id'],at_ms=at)
    offsets=[0,0,0]
    for i,s in enumerate(project['shots']):
        k=i%3;start=offsets[k];offsets[k]+=s['duration_ms']
        edit('shot_select',shot_id=s['id'],asset_id=assets[k]['id'],source_start_ms=start,source_end_ms=offsets[k])
    s=project['shots'][2];options=[]
    for i in (2,0,1):
        start=s['selection']['source_start_ms'] if i==2 else 20000
        options.append(dict(asset_id=assets[i]['id'],source_start_ms=start,source_end_ms=start+s['duration_ms'],fingerprint=assets[i]['fingerprint'],source_duration_ms=32000,boundary_state='sampled_review',fine_review=dict(usable=True)))
    s['options']=options
    with production.store.connect(True) as db:save(db,project,project['shots'])
    export=projects.create(dict(name='跨句导出验收',script='甲乙。丙丁。',duration_ms=2000))
    export=projects.mutate(export['id'],dict(op='shot_select',revision=export['revision'],shot_id=export['shots'][0]['id'],asset_id=assets[0]['id'],source_start_ms=0,source_end_ms=2000))
    result=dict(data=str(data),project_id=project['id'],export_project_id=export['id'],asset_ids=[a['id'] for a in assets])
    (data/'fixture.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':main()
