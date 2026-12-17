import hashlib
import shutil
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path
from app.production.production_service import ProductionService

@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
class FolderImportTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root/'原始 素材'
        self.source.mkdir()
        (self.source/'子文件夹').mkdir()
        self.video = self.source/'原片.mp4'
        subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','color=red:s=320x180:r=24','-t','0.5','-c:v','libx264','-threads','1',str(self.video)],check=True)
        self.digest = hashlib.sha256(self.video.read_bytes()).hexdigest()
        self.service = ProductionService(self.root/'data')
    def wait(self):
        worker=self.service.folder_import.thread
        worker.join(30)
        self.assertFalse(worker.is_alive(),'folder import timed out')
        return self.service.folder_import.status()
    def test_recursive_and_repeat(self):
        shutil.copyfile(self.video,self.source/'子文件夹'/'重复.MP4')
        (self.source/'子文件夹'/'坏文件.mp4').write_bytes(b'not a video')
        (self.source/'note.txt').write_text('ignore')
        self.service.folder_import.start(str(self.source), True)
        result=self.wait()
        self.assertEqual((result['total'],result['imported'],result['duplicate'],result['failed']),(3,1,1,1),result)
        self.assertEqual(hashlib.sha256(self.video.read_bytes()).hexdigest(),self.digest)
        a=self.service.assets()['items'][0]
        self.assertEqual(hashlib.sha256(self.service.path(a['path']).read_bytes()).hexdigest(),self.digest)
        self.service.folder_import.start(str(self.source), True)
        result=self.wait()
        self.assertEqual((result['imported'],result['duplicate'],result['failed']),(0,2,1))
        self.assertEqual(self.service.assets()['total'],1)
    def test_nonrecursive(self):
        shutil.copyfile(self.video,self.source/'子文件夹'/'copy.mp4')
        self.service.folder_import.start(str(self.source), False)
        self.assertEqual(self.wait()['total'],1)
    def test_invalid_path(self):
        for path in ('', 'relative', str(self.root/'missing'), str(self.service.root)):
            with self.assertRaises(ValueError):self.service.folder_import.start(path)
    def test_original_upload_consumption(self):
        upload=self.root/'upload';shutil.copyfile(self.video,upload)
        self.service.import_asset(upload,'video.mp4')
        self.assertFalse(upload.exists())
        self.assertTrue(self.video.exists())
    def test_folder_no_videos(self):
        self.service.folder_import.start(str(self.source/'子文件夹'))
        result=self.wait()
        self.assertEqual((result['status'],result['total']),('done',0))

    def test_repeat_folder_import_only_queues_new_assets_and_assigns_store(self):
        source=self.root/'实体店素材'/'高新店'/'穿搭展示';source.mkdir(parents=True)
        shutil.copyfile(self.video,source/'new.mp4')
        # The fake hook checks ownership at enqueue time, without model calls.
        enqueued=[]
        def enqueue(identifier,**kwargs):
            asset=self.service.asset(identifier);self.assertEqual(asset['store_id'],'gaoxin')
            enqueued.append(identifier);return dict(asset_id=identifier)
        self.service.auto_process_uploads=True
        self.service.visual=SimpleNamespace(enqueue=enqueue,active_version='v2.0.raw')
        with self.service.store.connect(True) as db:
            db.executescript('CREATE TABLE production_visual_runs(id TEXT,asset_id TEXT,status TEXT,updated_at TEXT,body TEXT,version TEXT,created_at TEXT); CREATE TABLE production_visual_clips(analysis_id TEXT);')
        self.service.folder_import.start(str(source),store_id='jingsilu');first=self.wait()
        self.assertEqual((first['imported'],first['duplicate'],first['failed']),(1,0,0));self.assertEqual(len(enqueued),1)
        self.service.folder_import.start(str(source),store_id='jingsilu');second=self.wait()
        self.assertEqual((second['imported'],second['duplicate'],second['failed']),(0,1,0));self.assertEqual(len(enqueued),1)
        self.assertEqual(self.service.assets()['items'][0]['category'],'穿搭展示')
if __name__=='__main__':unittest.main()
