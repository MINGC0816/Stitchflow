"""Reproducible offline calibration against reviewed originals and real media."""
from app.paths import PROJECT_ROOT
import json
import random
import re
import shutil
import sqlite3
import statistics
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT=PROJECT_ROOT
OUT=ROOT/'data'/'speech_calibration_20261124'
COUNT=re.compile(r'[\u4e00-\u9fffA-Za-z0-9]')


def metrics(rows,rate):
    errors=[abs(r['chars']/rate-r['duration']) for r in rows]
    within=sum(error<=(3 if r['duration']<=30 else 5 if r['duration']<=60 else 8 if r['duration']<=120 else r['duration']*.08) for r,error in zip(rows,errors))
    return {'count':len(rows),'mae_seconds':round(statistics.mean(errors),2),
        'median_absolute_error_seconds':round(statistics.median(errors),2),
        'within_tolerance_count':within,'within_tolerance_pct':round(100*within/len(rows),1)}


def probe(row):
    path=ROOT/'data'/row['media_path']
    row['file_exists']=path.is_file()
    if not path.is_file():return row
    result=subprocess.run([shutil.which('ffprobe'),'-v','error','-show_entries','format=duration',
        '-of','json',str(path)],capture_output=True,text=True,timeout=30)
    if result.returncode:row['probe_error']='ffprobe无法读取';return row
    row['video_seconds']=float(json.loads(result.stdout)['format']['duration'])
    row['video_audio_difference_seconds']=round(abs(row['video_seconds']-row['duration']),3)
    return row


def main():
    OUT.mkdir(exist_ok=True)
    with sqlite3.connect(ROOT/'data/collections.db') as db:
        db.row_factory=sqlite3.Row
        db.execute('ATTACH DATABASE ? AS cards',(str(ROOT/'data/analysis_templates/a0d1e2f30415263748596a7b8c9d0e1f.db'),))
        rows=[dict(r) for r in db.execute('''SELECT tr.video_id,tr.raw_text,tr.duration,tr.media_path,v.author,v.title,
            json_extract(i.row_json,'$.内容类型') AS kind FROM transcripts tr
            JOIN cards.analysis_documents d ON d.video_id=tr.video_id
            JOIN cards.material_workbook_imports i ON i.document_id=d.document_id
            LEFT JOIN videos v ON v.video_id=tr.video_id
            WHERE i.participation='active' AND d.deleted_at IS NULL AND tr.status='done' ORDER BY tr.video_id''')]
        for row in rows:
            row['chars']=len(COUNT.findall(row['raw_text']))
            segs=db.execute('SELECT start,end FROM transcript_segments WHERE video_id=? ORDER BY start',(row['video_id'],)).fetchall()
            row['speech_span_seconds']=round(max(s['end'] for s in segs)-min(s['start'] for s in segs),3) if segs else None
            row['chars_per_second']=row['chars']/row['duration']
    stories=[r for r in rows if r['kind']=='顾客到店故事']
    rng=random.Random(20261124);audit=[];training=[]
    # Proportional account strata: 63/20/12 originals -> 20/6/4 audited;
    # 13/4/3 training, all remaining 75 originals held out from fitting.
    for author,audit_count,train_count in [('R.kings',20,13),('灿闪的小宝贝们',6,4),('T12Label.',4,3)]:
        group=[r for r in stories if r['author']==author];rng.shuffle(group)
        audit.extend(group[:audit_count]);training.extend(group[:train_count])
    train_ids={r['video_id'] for r in training}
    heldout=[r for r in stories if r['video_id'] not in train_ids]
    fitted=statistics.median(r['chars_per_second'] for r in training)
    rate=round(fitted,1)
    with ThreadPoolExecutor(max_workers=4) as pool:audited=list(pool.map(probe,audit))
    for row in audited:row['split']='calibration' if row['video_id'] in train_ids else 'heldout'
    report={'selection':'审核表active，原始ASR正文；按账号比例抽30篇顾客故事核对视频，20篇拟合、其余75篇顾客故事验证',
        'seed':20261124,'counting_rule':'只计汉字、英文字母和数字，不计标点空白，与原公式相同',
        'target':'视频完整音轨时长，包含自然停顿；语音首尾区间另列，不用纯发声时间冒充成片时长',
        'approved_count':len(rows),'story_count':len(stories),'training_count':len(training),'audited_count':len(audited),
        'training_median_cps':fitted,'proposed_cps':rate,'old_cps':3.8,
        'media_verified':all(r.get('file_exists') and 'video_seconds' in r and r['video_audio_difference_seconds']<=.5 for r in audited),
        'heldout_old':metrics(heldout,3.8),'heldout_new':metrics(heldout,rate),
        'all_approved_old':metrics(rows,3.8),'all_approved_new':metrics(rows,rate),
        'by_kind':{kind:{'count':len(sub),'median_cps':round(statistics.median(r['chars_per_second'] for r in sub),3)}
            for kind in sorted({r['kind'] for r in rows}) if (sub:=[r for r in rows if r['kind']==kind])},
        'by_author':{author:{'count':len(sub),'median_cps':round(statistics.median(r['chars_per_second'] for r in sub),3)}
            for author in sorted({r['author'] for r in stories}) if (sub:=[r for r in stories if r['author']==author])},
        'audited_samples':audited,'population':rows}
    (OUT/'calibration.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k not in ('audited_samples','population')},ensure_ascii=False))


if __name__=='__main__':main()
