"""Production assets only; no collection or creative state is modified."""
import json
import math
import shutil
import sqlite3
import time
import re
from contextlib import closing
from pathlib import Path

from app.production.production_content_index import VERSION as CONTENT_INDEX_VERSION
import app.production.production_media as media
from app.production.production_store import ProductionStore, uid, now, dumps
from app.production.production_folder_import import FolderImport
from app.production.production_stores import STORES,directory_store,ensure_store,store_id as validate_store,store_name


class ProductionService:
    def __init__(self, data, *, auto_process_uploads=False):
        self.root = Path(data).resolve() / 'production'
        for name in ('assets', 'uploads'):
            (self.root / name).mkdir(parents=True, exist_ok=True)
        self.store = ProductionStore(self.root / 'production.db')
        self.auto_process_uploads=auto_process_uploads
        self.folder_import = FolderImport(self)
        # v2：文件夹阶段 + 文件名时间的结构化标签，供素材整合与检索使用。
        from app.production.production_material_v2 import MaterialLibrary
        self.library = MaterialLibrary(self.store)
        from app.production.material_catalog import MaterialCatalog
        self.catalog = MaterialCatalog(self)
        from app.production.material_understanding import MaterialUnderstandingService
        self.understanding = MaterialUnderstandingService(self)

    def path(self, relative):
        path = (self.root / relative).resolve()
        if not path.is_relative_to(self.root) or not path.is_file():
            raise LookupError('媒体文件不存在，请重新导入或关联')
        return path

    def reset_visual_knowledge(self):
        """Clear derived production understanding through the app API.

        Original uploaded media, metadata, aliases, projects and source
        timelines stay intact.  The prior SQLite state and generated visual
        evidence are archived before the derived rows are removed.
        """
        with self.store.connect() as db:
            active=db.execute("SELECT COUNT(*) FROM production_visual_runs WHERE status IN ('queued','running','index_pending')").fetchone()[0]
            if active: raise ValueError('生产素材仍在处理中，请完成后再清空')
        stamp=time.strftime('%Y%m%d-%H%M%S')
        backup=self.root.parent/'backups'/f'reset-production-knowledge-api-{stamp}'
        backup.mkdir(parents=True,exist_ok=False)
        target=backup/'production.db'
        with closing(sqlite3.connect(self.store.filename)) as src, closing(sqlite3.connect(target)) as dst:src.backup(dst)
        index=getattr(getattr(getattr(self,'visual',None),'v2',None),'index',None)
        vector_path=Path(index.path) if index is not None else self.root.parent/'video_match_v2_vectors.db'
        if vector_path.exists():
            with closing(sqlite3.connect(vector_path)) as src, closing(sqlite3.connect(backup/'video_match_v2_vectors.db')) as dst:src.backup(dst)
        visual_root=self.root/'visual'
        moved=[]
        if visual_root.exists():
            for folder in visual_root.iterdir():
                if not re.fullmatch(r'[0-9a-f]{32}',folder.name) or not folder.is_dir():continue
                source=folder.resolve();destination=(backup/'visual'/folder.name).resolve()
                if (source.parent!=visual_root.resolve() or source.name!=folder.name or
                        not destination.is_relative_to(backup.resolve())):
                    raise ValueError('生产分析归档路径超出范围')
                destination.parent.mkdir(parents=True,exist_ok=True)
                shutil.move(str(source),str(destination));moved.append(folder.name)
        visual_root.mkdir(parents=True,exist_ok=True)
        counts={}
        with self.store.connect() as db:
            tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for table in ('production_visual_runs','production_visual_clips','production_clip_search_runs'):
                counts[table]=db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] if table in tables else 0
            for table in ('production_visual_clips','production_clip_search_runs','production_visual_runs'):
                if table in tables:db.execute(f'DELETE FROM {table}')
        index_counts={}
        if vector_path.exists():
            with closing(sqlite3.connect(vector_path,timeout=30)) as db,db:
                db.execute('PRAGMA foreign_keys=ON')
                for kind in ('raw_usage','raw_visual'):
                    index_counts[kind]=db.execute('SELECT COUNT(*) FROM vector_documents d JOIN vector_generations g USING(generation_id) WHERE g.kind=?',(kind,)).fetchone()[0]
                db.execute("DELETE FROM vector_documents WHERE generation_id IN (SELECT generation_id FROM vector_generations WHERE kind IN ('raw_usage','raw_visual'))")
                db.execute("DELETE FROM vector_active WHERE kind IN ('raw_usage','raw_visual')")
                db.execute("DELETE FROM vector_generations WHERE kind IN ('raw_usage','raw_visual')")
                db.execute("DELETE FROM vector_events WHERE kind IN ('raw_usage','raw_visual')")
        return dict(status='done',backup=str(backup),deleted=counts,deleted_index_documents=index_counts,
                    moved_visual=moved,preserved='原始生产视频、元数据、别名、项目、剪辑区间与音画经验')

    def asset(self, identifier, db=None):
        if db is None:
            with self.store.connect() as conn:
                return self.asset(identifier, conn)
        row = db.execute('SELECT * FROM video_assets WHERE id=?', (identifier,)).fetchone()
        if row is None:
            alias=db.execute('SELECT asset_id FROM production_asset_aliases WHERE alias_id=?',(identifier,)).fetchone()
            if alias:return self.asset(alias['asset_id'],db)
        if not row:
            raise LookupError('生产素材不存在')
        a = dict(row)
        for key in ('metadata', 'tags'):
            a[key] = json.loads(a[key])
        a.update(store_id=a['metadata'].get('store_id'),store_name=store_name(a['metadata'].get('store_id')))
        a['metadata'].update(media.display_metadata(a['metadata']))
        a['status'] = 'ready' if (self.root / a['path']).is_file() else 'missing'
        if getattr(self, 'visual', None) is not None:
            recent = db.execute('''SELECT r.id,r.status,r.updated_at,json_extract(r.body,'$.knowledge_version') AS knowledge_version,
                (SELECT COUNT(*) FROM production_visual_clips c WHERE c.analysis_id=r.id) clip_count
                FROM production_visual_runs r WHERE r.asset_id=? AND r.version=? ORDER BY r.created_at DESC,r.rowid DESC LIMIT 1''', (identifier, self.visual.active_version)).fetchone()
            a['visual_status'] = recent['status'] if recent else 'missing'
            a['visual_analysis_id'] = recent['id'] if recent else None
            a['visual_clip_count'] = recent['clip_count'] if recent else 0
            a['visual_updated_at'] = recent['updated_at'] if recent else None
            a['visual_knowledge_version'] = recent['knowledge_version'] if recent else None
        return a

    def assets(self, query=None):
        q = query or {}
        with self.store.connect() as db:
            rows = [self.asset(r[0], db) for r in db.execute('SELECT id FROM video_assets ORDER BY created_at DESC,id')]
        if str(q.get('for_video',''))=='1':
            from app.video.video_matching_policy import first_person
            rows=[a for a in rows if not first_person(a)]
        facets = {'stores':list(STORES),'categories': sorted({a['category'] for a in rows if a['category']}),
                  'tags': sorted({t for a in rows for t in a['tags'] if t})}
        library_total = len(rows)
        visual_status = q.get('visual_status', '')
        if visual_status not in ('', 'done', 'missing', 'queued', 'running', 'failed', 'interrupted','index_pending','index_failed'):
            raise ValueError('分析状态筛选无效')
        visual_counts = {}
        for asset in rows:
            status = asset.get('visual_status', 'missing')
            visual_counts[status] = visual_counts.get(status, 0) + 1
        rows = [a for a in rows if (not q.get('q') or q['q'].lower() in (a['name']+' '+a['description']+' '+' '.join(a.get('tags') or [])).lower())
                and (not q.get('category') or q['category'] == a['category'])
                and (not q.get('tag') or q['tag'] in a['tags'])
                and (not q.get('orientation') or q['orientation'] == a['metadata']['orientation'])
                and (not q.get('store_id') or q['store_id']==a['store_id'])
                and (not visual_status or a.get('visual_status', 'missing') == visual_status)]
        sort = q.get('sort', 'newest')
        if sort == 'name':
            rows.sort(key=lambda a: a['name'])
        elif sort == 'duration':
            rows.sort(key=lambda a: a['metadata']['duration_ms'], reverse=True)
        page, size = max(1, int(q.get('page', 1))), min(100, max(1, int(q.get('page_size', 20))))
        return {'items': rows[(page-1)*size:page*size], 'total': len(rows), 'page': page, 'page_size': size,
                'total_pages': max(1, math.ceil(len(rows)/size)), 'facets': facets, 'library_total': library_total,
                'visual_counts': visual_counts}

    def task_history(self, page=1, page_size=10, status='', q=''):
        from app.shared.workbench_store import pagination, paged
        page,page_size=pagination(page,page_size)
        items=self.visual.history(-1) if getattr(self,'visual',None) is not None else []
        for folder in self.folder_import.history():
            items.append(dict(kind='import',label='文件夹导入',id=folder.get('id',''),object_id=folder.get('id',''),object_name=folder.get('directory',''),
                              status=folder.get('status'),stage=folder.get('message') or '',error=folder.get('message') if folder.get('status')=='failed' else '',created_at=folder.get('created_at'),
                              failures=folder.get('errors',[]),scan_warnings=folder.get('scan_warnings',[]),
                              updated_at=folder.get('updated_at'),detail=f"{folder.get('processed',0)} / {folder.get('total',0)} 个视频 · 新增 {folder.get('imported',0)} · 跳过 {folder.get('duplicate',0)} · 失败 {folder.get('failed',0)}"))
        search=getattr(self,'clip_search',None)
        if search is not None:
            for task in search.list()['items']:
                script=str(task.get('input',{}).get('script') or '').strip()
                items.append(dict(kind='clip_search',label='文案选片',id=task['id'],object_id=task['id'],object_name=script[:80] or task['id'],status=task['status'],stage={'queued':'等待检索','running':'正在检索素材','done':'检索完成','failed':'检索失败','interrupted':'检索中断'}.get(task['status'],task['status']),error=task.get('error'),created_at=task.get('created_at'),updated_at=task.get('updated_at'),detail=f"{task.get('unit_count',0)} 段文案 · {task.get('clip_count',0)} 个片段"))
        for item in items:
            item['task_type']=item.get('label') or '生产素材任务'
            item['object_name']=item.get('object_name') or item.get('object_id') or '生产素材任务'
            item['completed_at']=item.get('updated_at') if item.get('status') not in ('queued','running','scanning','index_pending') else None
        term=q.strip().casefold()
        items=[i for i in items if (not status or i.get('status')==status) and (not term or term in ' '.join(str(i.get(k) or '') for k in ('object_name','object_id','asset_id','task_type','stage','detail','error','id')).casefold())]
        items.sort(key=lambda item:(item.get('created_at') or '',item.get('id') or item.get('object_id') or ''),reverse=True)
        return paged(items[(page-1)*page_size:page*page_size],len(items),page,page_size)

    def import_asset(self, temporary, filename, relink=None, *, consume=True,store_id=None,source_path=None,perspective=None,shoot_batch=None):
        source=source_path or (str(Path(temporary).resolve()) if not consume else None)
        fallback=validate_store(store_id,optional=True)
        selected=(directory_store(source) if source else None) or directory_store(temporary) or fallback
        from app.production.material_catalog import ANGLES, source_context
        if perspective and perspective not in ANGLES.values():
            raise ValueError('请选择有效视角')
        result=self._import_asset(temporary,filename,relink,consume=consume)
        self._tag_from_source(result['asset']['id'], source, filename, duplicate=result['duplicate'])
        if selected:
            self.assign_store(result['asset']['id'],selected,source=source)
            result['asset']=self.asset(result['asset']['id'])
        if not result['duplicate'] and not relink:
            context = source_context(source)
            self._set_import_context(result['asset']['id'], source, context.get('perspective') or perspective,
                                     context.get('shoot_batch') or shoot_batch)
            result['asset'] = self.asset(result['asset']['id'])
        # A duplicate is a completed import skip, including failed or missing
        # understanding. Explicit analysis/retry actions own reprocessing.
        if result['duplicate'] or not self.auto_process_uploads:return result
        identifier=result['asset']['id']
        try:
            visual=getattr(self,'visual',None)
            if visual is None:raise RuntimeError('素材已保存，自动理解服务尚未就绪')
            queued=visual.enqueue(identifier,force=False,use_references=True,enabled_indexes=('raw_usage','raw_visual'))
            result['processing']=dict(queued)
            result['processing'].setdefault('status','queued')
            self._auto_processing_error(identifier,None)
        except Exception as exc:
            error=(str(exc).splitlines() or [type(exc).__name__])[0][:600]
            self._auto_processing_error(identifier,error)
            result['processing']=dict(status='failed',error=error)
        result['asset']=self.asset(identifier)
        if result['processing'].get('analysis_id') and result['processing']['analysis_id']==result['asset'].get('visual_analysis_id'):
            result['processing']['status']=result['asset']['visual_status']
        return result

    def import_material_library_video(self, temporary, *, rel_path, strict=False, fallback_store_id=None, rebuild_pairs=True):
        """Structured & folder upload entrypoint dedicated to 整合素材库 (POV pick/fold/pack)."""
        from datetime import datetime, timezone
        from app.production.production_material_v2 import (
            FIXED_OUTFITS, UPLOAD_STAGES, folder_date, outfit_of, shoot_time, stage_of,
        )
        raw_rel = str(rel_path or '').replace('\\', '/').strip().strip('/')
        parts = [p.strip() for p in raw_rel.split('/') if p.strip()]
        if len(parts) < 2 or any(p in ('.', '..') or any(ord(c) < 32 for c in p) for p in parts):
            raise ValueError('上传归档路径无效')
        if any(p.lower().startswith(('示例', 'example', '.')) for p in parts):
            return dict(ok=True, skipped=True, reason='已自动跳过示例模板目录')
        filename = parts[-1]
        if Path(filename).suffix.lower() not in ('.mp4', '.mov', '.m4v', '.mkv', '.webm'):
            raise ValueError('请选择 MP4、MOV、M4V、MKV 或 WebM 视频')
        strict_stage_map = {s['folder']: s['key'] for s in UPLOAD_STAGES}
        if strict:
            if len(parts) not in (4, 5):
                raise ValueError('归档目录层级须为：门店 / 拍摄日期 / [所属套装] / 拍摄阶段 / 视频文件')
            store_seg = parts[0]
            date_seg = parts[1]
            if len(parts) == 5:
                outfit_seg, stage_seg = parts[2], parts[3]
                if outfit_seg not in FIXED_OUTFITS:
                    raise ValueError('所属套装仅支持：' + ' / '.join(FIXED_OUTFITS) + ' 或当日共用')
                outfit_index = FIXED_OUTFITS.index(outfit_seg) + 1
            else:
                outfit_seg, stage_seg = '', parts[2]
                outfit_index = None
            try:
                dt_obj = datetime.strptime(date_seg, '%Y-%m-%d').replace(tzinfo=timezone.utc)
            except ValueError:
                raise ValueError('拍摄日期格式须为 YYYY-MM-DD（如 2026-12-16）')
            shoot_date = dt_obj.strftime('%Y-%m-%d')
            if stage_seg not in strict_stage_map:
                raise ValueError('拍摄阶段仅支持固定的三个阶段：01_配货 / 02_桌面整理 / 03_打包发货')
            stage = strict_stage_map[stage_seg]
            sid = ensure_store(store_seg)
        else:
            dir_only = '/'.join(parts[:-1])
            sid = directory_store(dir_only)
            if not sid and fallback_store_id:
                try:
                    sid = validate_store(fallback_store_id)
                except ValueError:
                    sid = ensure_store(fallback_store_id)
            if not sid and len(parts) >= 3 and not re.match(r'^\d', parts[0]) and not stage_of(parts[0]) and not outfit_of(parts[0])[0]:
                sid = ensure_store(parts[0])
            if not sid:
                raise ValueError('未从文件夹路径识别到门店，请选择包含门店名称的目录或先选定门店')
            stage = stage_of(dir_only)
            # 文件夹模式若未建阶段子目录（如直接放在「第三套/」下），允许先入库并交由视觉理解自动识别阶段
            fdate, _ = folder_date(dir_only)
            ndate, _ = shoot_time(filename)
            shoot_date = fdate or ndate
            if not shoot_date:
                cur_yr = datetime.now(timezone.utc).year
                for seg in reversed(parts[:-1]):
                    m_short = re.fullmatch(r'(\d{1,2})[.\-_](\d{1,2})', seg)
                    if m_short:
                        try:
                            shoot_date = datetime(cur_yr, int(m_short[1]), int(m_short[2]), tzinfo=timezone.utc).strftime('%Y-%m-%d')
                            break
                        except ValueError:
                            pass
            if not shoot_date:
                shoot_date = datetime.now(timezone.utc).strftime('%Y-%m-%d')
            outfit_seg, outfit_index = outfit_of(dir_only)
            outfit_seg = outfit_seg or ''

        sname = store_name(sid)
        result = self._import_asset(temporary, filename, consume=True)
        identifier = result['asset']['id']
        with self.store.connect(True) as db:
            asset = self.asset(identifier, db)
            meta = dict(asset['metadata'])
            meta.update(
                store_id=sid,
                store_name=sname,
                perspective='first_person',
                shoot_batch=shoot_date,
                source_directory='/'.join(parts[:-1]),
                outfit=outfit_seg,
            )
            if outfit_index:
                meta['outfit_index'] = outfit_index
            else:
                meta.pop('outfit_index', None)
            db.execute(
                'UPDATE video_assets SET metadata=?, category=? WHERE id=?',
                (dumps(meta), '第一视角', identifier),
            )
        _, nstamp = shoot_time(filename)
        fstamp = int(datetime.strptime(shoot_date, '%Y-%m-%d').replace(tzinfo=timezone.utc).timestamp() * 1000)
        prior = self.library.tags(identifier)
        self.library.tag(
            identifier,
            stage=stage,
            shoot_date=shoot_date,
            shoot_ts=nstamp or fstamp,
            garments=(prior.get('garments') or ()) if prior else (),
            hands=(prior.get('hands') or ()) if prior else (),
        )
        effective_stage = stage or (prior.get('stage') if prior else None)
        pairs = getattr(self, 'pairing', None)
        if rebuild_pairs and pairs is not None:
            try:
                pairs.rebuild(sid)
            except Exception:
                pass
        return dict(
            ok=True,
            asset_id=identifier,
            duplicate=bool(result['duplicate']),
            store_id=sid,
            store_name=sname,
            shoot_date=shoot_date,
            outfit=outfit_seg,
            outfit_index=outfit_index,
            stage=effective_stage,
            stage_pending=not bool(effective_stage),
        )

    def _set_import_context(self, identifier, source, perspective, shoot_batch):
        from app.production.material_catalog import ANGLES
        with self.store.connect(True) as db:
            asset = self.asset(identifier, db)
            metadata = asset['metadata']
            if perspective:
                metadata['perspective'] = perspective
            if shoot_batch:
                metadata['shoot_batch'] = str(shoot_batch).strip()[:100]
            if source:
                metadata.setdefault('source_directory', str(Path(source).parent))
            category = asset['category']
            if perspective and (not category or perspective != 'pending'):
                category = next(name for name, key in ANGLES.items() if key == perspective)
            db.execute('UPDATE video_assets SET metadata=?,category=? WHERE id=?',
                       (dumps(metadata), category, identifier))

    def _tag_from_source(self, identifier, source, filename, *, duplicate=False):
        """Stage, folder date, and outfit index from the folder structure (falling back to filename timestamp)."""
        try:
            from app.production.production_material_v2 import describe
            info = describe(source, filename)
            prior = self.library.tags(identifier) if duplicate else None
            if (info['stage'] or info['shoot_date']) and not prior:
                self.library.tag(identifier, stage=info['stage'],
                                 shoot_date=info['shoot_date'], shoot_ts=info['shoot_ts'])
            if info.get('outfit_index') or info.get('outfit'):
                with self.store.connect(True) as db:
                    asset = self.asset(identifier, db)
                    meta = asset['metadata']
                    changed = False
                    if info.get('outfit') and not meta.get('outfit'):
                        meta['outfit'] = info['outfit']; changed = True
                    if info.get('outfit_index') and not meta.get('outfit_index'):
                        meta['outfit_index'] = info['outfit_index']; changed = True
                    if changed:
                        db.execute('UPDATE video_assets SET metadata=? WHERE id=?', (dumps(meta), identifier))
        except Exception:
            # 标签失败不影响入库：素材仍可用，只是缺少阶段/日期筛选。
            pass

    def assign_store(self,identifier,value,source=None):
        selected=validate_store(value)
        with self.store.connect(True) as db:
            asset=self.asset(identifier,db);metadata=asset['metadata']
            if metadata.get('store_id') and metadata['store_id']!=selected:
                raise ValueError('相同素材已有店铺归属，请在素材编辑中调整店铺')
            metadata.update(store_id=selected,store_name=store_name(selected))
            if source:
                from app.production.material_catalog import ANGLES, source_context
                metadata.setdefault('source_directory', str(Path(source).parent))
                for key, value in source_context(source).items():
                    metadata.setdefault(key, value)
                parts=Path(source).parts;name=store_name(selected)
                perspective = metadata.get('perspective')
                if not asset['category'] and perspective:
                    category = next(name for name, key in ANGLES.items() if key == perspective)
                    db.execute('UPDATE video_assets SET category=? WHERE id=?',(category,asset['id']))
                elif not asset['category'] and name in parts and len(parts)>parts.index(name)+2:
                    db.execute('UPDATE video_assets SET category=? WHERE id=?',(parts[parts.index(name)+1],asset['id']))
            db.execute('UPDATE video_assets SET metadata=? WHERE id=?',(dumps(metadata),asset['id']))

    def _auto_processing_error(self,identifier,error):
        with self.store.connect(True) as db:
            row=db.execute('SELECT metadata FROM video_assets WHERE id=?',(identifier,)).fetchone()
            metadata=json.loads(row[0])
            if error:metadata['auto_processing_error']=error
            else:metadata.pop('auto_processing_error',None)
            db.execute('UPDATE video_assets SET metadata=? WHERE id=?',(dumps(metadata),identifier))

    def _import_asset(self, temporary, filename, relink=None, *, consume=True):
        temporary = Path(temporary)
        created = []
        try:
            if Path(filename).suffix.lower() not in ('.mp4', '.mov', '.m4v', '.mkv', '.webm'):
                raise ValueError('请选择 MP4、MOV、M4V、MKV 或 WebM 视频')
            digest = media.fingerprint(temporary)
            with self.store.connect() as db:
                existing = db.execute('SELECT id FROM video_assets WHERE fingerprint=?', (digest,)).fetchone()
                if relink:
                    a = self.asset(relink, db)
                    if a['fingerprint'] != digest:
                        raise ValueError('重新关联须为相同指纹的原始文件，避免改变已有截取结果')
                    identifier = relink
                elif existing:
                    return {'asset': self.asset(existing[0], db), 'duplicate': True}
                else:
                    identifier = uid()
                relative = f'assets/{identifier}{Path(filename).suffix.lower()}'
                if relink:
                    relative = a['path']
                target = self.root / relative
            info = media.probe(temporary)
            if not target.exists():
                created.append(target)
                shutil.copyfile(temporary, target)
                if not consume and media.fingerprint(target) != digest:
                    raise ValueError('复制过程中原始文件发生变化，请重新导入')
            info['cover'] = f'assets/{identifier}.jpg'
            cover_path = self.root / info['cover']
            if not cover_path.exists():
                created.append(cover_path)
                media.cover(target, cover_path)
            # Browsers need a compatible playback file for MOV/HEVC/ProRes, etc.
            info['preview'] = relative
            if target.suffix.lower() != '.mp4' or info['codec'] != 'h264' or info.get('rotation') or info.get('sample_aspect_ratio') != 1:
                info['preview'] = f'assets/{identifier}-preview.mp4'
                preview = self.root / info['preview']
                if not preview.exists():
                    created.append(preview)
                    media.preview(target, preview)
            with self.store.connect(True) as db:
                existing = db.execute('SELECT id FROM video_assets WHERE fingerprint=?', (digest,)).fetchone()
                if existing and not relink:
                    for path in created:
                        path.unlink(missing_ok=True)
                    created.clear()
                    return {'asset': self.asset(existing[0], db), 'duplicate': True}
                if relink:
                    info.update({k:v for k,v in a['metadata'].items() if k in ('store_id','store_name','source_directory')})
                    db.execute('UPDATE video_assets SET path=?,metadata=? WHERE id=?', (relative, dumps(info), identifier))
                else:
                    db.execute('INSERT INTO video_assets(id,fingerprint,name,path,metadata,created_at) VALUES(?,?,?,?,?,?)',
                               (identifier, digest, Path(filename).name, relative, dumps(info), now()))
                return {'asset': self.asset(identifier, db), 'duplicate': False}
        except Exception:
            for path in created:
                path.unlink(missing_ok=True)
            raise
        finally:
            if consume:
                temporary.unlink(missing_ok=True)

    def update_asset(self, identifier, body):
        tags = body.get('tags', [])
        if not isinstance(tags, list) or any(not isinstance(t, str) for t in tags):
            raise ValueError('标签须为字符串数组')
        with self.store.connect(True) as db:
            a = self.asset(identifier, db)
            name = str(body.get('name', a['name'])).strip()
            if not name:
                raise ValueError('素材名称不能为空')
            metadata=a['metadata']
            if 'store_id' in body:
                selected=validate_store(body['store_id'])
                metadata.update(store_id=selected,store_name=store_name(selected))
            if 'perspective' in body:
                perspective=body['perspective']
                if perspective not in ('','first_person','third_person','pending'):
                    raise ValueError('请选择有效视角')
                if perspective == 'first_person':
                    body=dict(body, category='第一视角')
                elif perspective and (body.get('category', a['category']) in ('', '第一视角')
                                      or 'category' not in body and a['category'] == '待确认视角'):
                    body=dict(body, category='第三视角' if perspective == 'third_person' else '待确认视角')
                metadata['perspective']=perspective
            if 'shoot_batch' in body:
                metadata['shoot_batch']=str(body['shoot_batch'] or '').strip()[:100]
            db.execute('UPDATE video_assets SET metadata=? WHERE id=?',(dumps(metadata),identifier))
            db.execute('UPDATE video_assets SET name=?,category=?,description=?,tags=? WHERE id=?',
                       (name, str(body.get('category', a['category'])), str(body.get('description', a['description'])), dumps(tags), identifier))
        return self.asset(identifier)


