"""Local directory imports: copy new files into the managed library, never move originals."""
import os
import json
import threading
from pathlib import Path
from copy import deepcopy
from app.production.production_store import uid, now, dumps
from app.production.production_stores import directory_store,store_id as validate_store

VIDEO_SUFFIXES = frozenset(('.mp4', '.mov', '.m4v', '.mkv', '.webm'))


def _link(path):
    return path.is_symlink() or getattr(path, 'is_junction', lambda: False)()


class FolderImport:
    def __init__(self, service):
        self.service = service
        self.lock = threading.Lock()
        self.job = None
        self.thread = None
        with self.service.store.connect(True) as db:
            db.execute('CREATE TABLE IF NOT EXISTS production_folder_jobs(id TEXT PRIMARY KEY, created_at TEXT NOT NULL, body TEXT NOT NULL)')
            for row in db.execute('SELECT id,body FROM production_folder_jobs').fetchall():
                job=json.loads(row['body'])
                if job.get('status') in ('running','scanning'):
                    job.update(status='interrupted',message='服务重启，导入已中断',updated_at=now())
                    db.execute('UPDATE production_folder_jobs SET body=? WHERE id=?',(dumps(job),row['id']))
            row=db.execute('SELECT body FROM production_folder_jobs ORDER BY created_at DESC,id DESC LIMIT 1').fetchone()
            if row:self.job=json.loads(row['body'])

    def _save(self):
        with self.service.store.connect(True) as db:
            db.execute('INSERT INTO production_folder_jobs(id,created_at,body) VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body',(self.job['id'],self.job['created_at'],dumps(self.job)))

    def history(self):
        with self.service.store.connect() as db:
            return [json.loads(row['body']) for row in db.execute('SELECT body FROM production_folder_jobs ORDER BY created_at DESC,id DESC')]

    def status(self):
        with self.lock:
            return deepcopy(self.job)

    def start(self, directory, recursive=True,store_id=None):
        selected=validate_store(store_id,optional=True)
        if not isinstance(directory, str) or not directory.strip():
            raise ValueError('请输入素材文件夹的完整路径')
        if not isinstance(recursive, bool):
            raise ValueError('是否包含子文件夹必须为布尔值')
        directory = Path(directory.strip().strip('"')).expanduser()
        if not directory.is_absolute() or not directory.is_dir():
            raise ValueError('文件夹不存在或不是本机绝对路径')
        directory = directory.resolve()
        if directory.is_relative_to(self.service.root):
            raise ValueError('请选择原始素材文件夹，而不是系统管理的 production 目录')
        with self.lock:
            if self.job and self.job['status'] in ('scanning', 'running'):
                raise ValueError('已有文件夹导入任务正在运行')
            stamp=now()
            self.job = dict(id=uid(), directory=str(directory), recursive=recursive,
                            store_id=selected,
                            status='scanning', total=0, processed=0, imported=0, duplicate=0,
                            failed=0, current='', errors=[], scan_warnings=[], message='正在扫描文件夹',
                            created_at=stamp, updated_at=stamp)
            self._save()
            result = deepcopy(self.job)
            self.thread=threading.Thread(target=self._run, args=(directory, recursive,selected), daemon=True)
            self.thread.start()
            return result

    def _update(self, **kwargs):
        with self.lock:
            self.job.update(kwargs)
            self.job['updated_at']=now()
            self._save()

    def _scan(self, directory, recursive):
        result = []
        def onerror(error):
            with self.lock:
                if len(self.job['scan_warnings']) < 100:
                    self.job['scan_warnings'].append(str(error))
        for base, dirs, files in os.walk(directory, followlinks=False, onerror=onerror):
            base = Path(base)
            dirs[:] = sorted(d for d in dirs if recursive and not _link(base/d)
                            and not (base/d).resolve().is_relative_to(self.service.root))
            for name in sorted(files):
                path = base/name
                if path.suffix.lower() in VIDEO_SUFFIXES and not _link(path) and path.is_file():
                    result.append(path)
        return result

    def _run(self, directory, recursive,store_id=None):
        try:
            files = self._scan(directory, recursive)
            self._update(status='running', total=len(files), message='正在导入素材')
            for file in files:
                relative = str(file.relative_to(directory))
                self._update(current=relative)
                try:
                    # Recheck paths in case a directory was moved during the scan.
                    if _link(file) or not file.resolve().is_relative_to(directory):
                        raise ValueError('文件路径发生变化')
                    result = self.service.import_asset(file, file.name, consume=False,store_id=directory_store(file) or store_id,
                                                       perspective='pending')
                    key = 'duplicate' if result['duplicate'] else 'imported'
                    with self.lock:
                        self.job[key] += 1
                except Exception as exc:
                    with self.lock:
                        self.job['failed'] += 1
                        if len(self.job['errors']) < 100:
                            self.job['errors'].append({'file': relative, 'error': str(exc)[-500:]})
                finally:
                    with self.lock:
                        self.job['processed'] += 1
                        self.job['updated_at']=now()
                        self._save()
            self._update(status='done', current='', message='导入结束' if files else '文件夹内没有支持的视频')
        except Exception as exc:
            self._update(status='failed', current='', message=str(exc)[-1000:])
