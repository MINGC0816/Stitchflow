"""No model calls: full production task history and durable import records."""
import tempfile
from pathlib import Path
from app.production.production_service import ProductionService
from app.production.production_visual import ProductionVisual
from app.production.production_api import ProductionAPI
from app.production.production_store import now


def test_production_task_history_pages_search_and_old_titles():
    with tempfile.TemporaryDirectory() as tmp:
        service=ProductionService(tmp)
        service.visual=ProductionVisual(service,None)
        try:
            with service.store.connect(True) as db:
                db.execute("INSERT INTO video_assets(id,fingerprint,name,path,metadata,created_at) VALUES('a','fingerprint','真实素材名称','assets/a.mp4','{}',?)",(now(),))
                db.executemany('INSERT INTO production_visual_runs VALUES(?,?,?,?,?,?,?,?,?,?,?)',[(f'r{i:03}', 'a' if i!=0 else 'deleted', 'f','v2.0.raw','{}','done' if i%2 else 'failed','完成','{}',None,f'2026-01-01T00:{i//60:02}:{i%60:02}',now()) for i in range(105)])
            api=ProductionAPI(service,Path(tmp))
            result,code=api.dispatch('GET',['tasks'],{'page':'11','page_size':'10'}, {})
            assert code==200 and result['total']==105 and len(result['items'])==5
            assert result['items'][-1]['object_name']=='deleted'
            filtered=service.task_history(status='done',q='真实素材名称')
            assert filtered['total']==52 and filtered['items'][0]['task_type']=='理解生产素材' and filtered['items'][0]['completed_at']
            assert service.task_history(q='not found')['total_pages']==1
            assert service.task_history(page_size=50)['page_size']==50
        finally:service.visual.executor.shutdown(wait=True)


def test_folder_history_survives_new_jobs_and_restart():
    with tempfile.TemporaryDirectory() as tmp:
        service=ProductionService(Path(tmp)/'data');folder=Path(tmp)/'source';folder.mkdir()
        for _ in range(2):
            service.folder_import.start(str(folder));service.folder_import.thread.join(5)
        reopened=ProductionService(Path(tmp)/'data')
        assert reopened.task_history(q='文件夹导入')['total']==2
        assert all(i['status']=='done' for i in reopened.task_history()['items'])
        with reopened.folder_import.lock:
            reopened.folder_import.job['status']='running';reopened.folder_import._save()
        another=ProductionService(Path(tmp)/'data')
        assert another.task_history(status='interrupted')['total']==1
