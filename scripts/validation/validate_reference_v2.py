"""One selected real reference, copied DB/media, configured provider, no main DB writes."""
import argparse
import json
import shutil
import sqlite3
import time
from pathlib import Path
from uuid import uuid4
from contextlib import closing

from app.paths import PROJECT_ROOT
from app.reference_av.reference_av_service import ReferenceAVService
from app.shared.llm_settings import LLMSettings
from app.shared.video_evidence_v2 import settings


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--video-id',default='wechat-14821228931253344281')
    parser.add_argument('--output-dir',type=Path)
    args=parser.parse_args()
    source=PROJECT_ROOT/'data';root=(args.output_dir or source/('video-match-v2-stage02-'+uuid4().hex)).resolve()
    root.mkdir(parents=True,exist_ok=False)
    original=sqlite3.connect((source/'collections.db').as_uri()+'?mode=ro',uri=True)
    try:
        row=original.execute('SELECT file_path FROM media_assets WHERE video_id=?',(args.video_id,)).fetchone()
        if row is None:raise ValueError('试点参考视频不存在')
        media=(source/row[0]).resolve()
        if not media.is_relative_to(source.resolve()) or not media.is_file():raise ValueError('试点视频路径不合法')
        with closing(sqlite3.connect(root/'collections.db')) as copied:original.backup(copied)
    finally:original.close()
    dest=root/row[0];dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(media,dest)
    llm=LLMSettings(root/'collections.db');service=ReferenceAVService(root,llm)
    def wait(getter,identifier):
        for _ in range(6000):
            value=getter(identifier)
            if value['status'] not in ('queued','running'):return value
            time.sleep(.1)
        raise TimeoutError('试点任务超时')
    try:
        rid=service.enqueue(args.video_id,settings({}))['run_id'];pre=wait(service.detail,rid)
        if pre['status']!='done':raise RuntimeError(pre.get('error') or '预处理失败')
        lid=service.start_learning(rid)['learning_id'];job=wait(service.store.learning_get,lid)
        result=job.get('result',{})
        summary=dict(status=job['status'],error=job.get('error'),video_id=args.video_id,preprocess_id=rid,learning_id=lid,
                     prompt_version=job['prompt_version'],model=job['model']['model'],
                     asr_segments=len(result.get('segment_analyses',[])),cases=len(result.get('cases',[])),
                     images=job.get('images_count'),calls=result.get('calls',[]),output_directory=str(root))
        (root/'pilot-summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
        # Full raw/private results are deliberately local and excluded from the delivery archive.
        (root/'learning-result.json').write_text(json.dumps(job,ensure_ascii=False,indent=2),encoding='utf8')
        print(json.dumps({k:v for k,v in summary.items() if k!='calls'},ensure_ascii=False))
        if job['status']!='done':raise SystemExit(1)
    finally:service.close()

if __name__=='__main__':main()
