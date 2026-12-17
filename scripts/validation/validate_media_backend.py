"""Offline API integration in a temporary database; never touches user media."""
from app.paths import PROJECT_ROOT
import importlib.util
import json
import os
import tempfile
from pathlib import Path


def main():
    with tempfile.TemporaryDirectory() as folder:
        previous=os.environ.get('FASHION_DATA_DIR');os.environ['FASHION_DATA_DIR']=folder
        spec=importlib.util.spec_from_file_location('media_backend_probe',PROJECT_ROOT / 'app' / 'server.py')
        app=importlib.util.module_from_spec(spec);spec.loader.exec_module(app)
        ids=['1234567890123456789','1234567890123456790'];downloads=[];asrs=[]
        try:
            with app.STORE.connection() as db:
                for video in ids:
                    db.execute("INSERT INTO videos(video_id,source_url,title,first_seen_at,last_seen_at) VALUES(?,?,?,?,?)",(video,video,'验收素材','2026-11-23','2026-11-23'))
            def dl(row,progress):
                downloads.append(row['video_id']);path=Path(folder)/('douyin-'+row['video_id']+'.mp4')
                path.write_bytes(b'0000ftyp'+b'0'*300);return path
            def asr(row,progress):asrs.append(row['video_id']);return {'status':'done'}
            app.PIPELINE.download=dl;app.PIPELINE.transcribe=asr;app.PIPELINE.start()
            status,result=app.admin_route_write('POST','/api/manage/videos/bulk-process',{'ids':ids})
            assert status==202,result
            jobs=[item['job'] for item in result['items']]
            with app.PIPELINE.changed:
                assert app.PIPELINE.changed.wait_for(lambda:all(app.PIPELINE.get(j)['status']=='done' for j in jobs),timeout=8)
            assert sorted(downloads)==ids and sorted(asrs)==ids
            rows=app.MANAGEMENT.list_tasks(scope='videos')['items']
            assert len(rows)==2 and all(row['status']=='done' for row in rows)
            listing=app.MANAGEMENT.list_videos()['items'];assert all(row['download_status']=='downloaded' for row in listing)
            print(json.dumps({'passed':True,'download_count':len(downloads),'asr_count':len(asrs),'unchanged_bulk_api_status':status}))
        finally:
            app.PIPELINE.close()
            for pool in (app.WORKER,app.TRANSCRIBE_WORKER,app.ANALYSIS_WORKER,app.STRATEGY_WORKER,app.CREATIVE_RUNS.executor,app.CONTENT.runs.executor):pool.shutdown(wait=True)
            if previous is None:os.environ.pop('FASHION_DATA_DIR',None)
            else:os.environ['FASHION_DATA_DIR']=previous


if __name__=='__main__':main()
