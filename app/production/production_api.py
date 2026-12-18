"""Small HTTP adapter, including streaming uploads and RFC single byte ranges."""
from app.paths import frontend_file
import json
import mimetypes
import re
from pathlib import Path
from concurrent.futures import wait
from urllib.parse import urlsplit, parse_qs, unquote, quote

from app.production.production_store import uid
from app.shared.network_access import same_origin_request

PREFIX = '/api/production/'


def serve_file(handler, path, download=False, *, filename=None):
    size = path.stat().st_size
    start, end, partial = 0, size-1, False
    request_range = handler.headers.get('Range')
    if request_range:
        match = re.fullmatch(r'bytes=(\d*)-(\d*)', request_range)
        if match and (match[1] or match[2]):
            partial = True
            if not match[1]:
                start = max(0, size-int(match[2]))
            else:
                start = int(match[1])
                end = min(end, int(match[2])) if match[2] else end
        if not partial or start > end or start >= size:
            handler.send_response(416)
            handler.send_header('Content-Range', f'bytes */{size}')
            handler.send_header('Content-Length', '0')
            handler.end_headers()
            return
    handler.send_response(206 if partial else 200)
    handler.send_header('Content-Type', mimetypes.guess_type(path.name)[0] or 'application/octet-stream')
    handler.send_header('Accept-Ranges', 'bytes')
    handler.send_header('X-Content-Type-Options', 'nosniff')
    if partial:
        handler.send_header('Content-Range', f'bytes {start}-{end}/{size}')
    if download:
        disposition = 'attachment; filename="video.mp4"'
        if filename:
            ext = Path(filename).suffix or '.mp4'
            ascii_name = re.sub(r'[^A-Za-z0-9._-]+', '_', filename).strip('._')
            if not ascii_name or not ascii_name.lower().endswith(ext.lower()):
                ascii_name = 'stitchflow' + ext
            disposition = f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(filename, safe="")}'
        handler.send_header('Content-Disposition', disposition)
    handler.send_header('Content-Length', str(end-start+1))
    handler.end_headers()
    try:
        with path.open('rb') as stream:
            stream.seek(start)
            remaining = end-start+1
            while remaining:
                chunk = stream.read(min(1024*1024, remaining))
                if not chunk:
                    break
                handler.wfile.write(chunk)
                remaining -= len(chunk)
    except (BrokenPipeError, ConnectionResetError):
        pass


class ProductionAPI:
    def __init__(self, service, root):
        self.service, self.root = service, root

    def handle(self, handler, method):
        url = urlsplit(handler.path)
        path = url.path
        if not (path.startswith(PREFIX) or path.startswith('/production-media/') or
                path in ('/production-assets', '/production.js', '/production.css',
                         '/material-library', '/material_library.js', '/material_library.css')):
            return False
        try:
            if method == 'GET' and path in ('/production-assets', '/production.js', '/production.css',
                                            '/material-library', '/material_library.js', '/material_library.css'):
                name = {'/production-assets': 'creative_library.html',
                        '/material-library': 'material_library.html'}.get(path, path[1:])
                handler.send_data(frontend_file(name, self.root).read_bytes(), mime=mimetypes.guess_type(name)[0]+'; charset=utf-8')
                return True
            if method == 'GET' and path.startswith('/production-media/'):
                relative = unquote(path.removeprefix('/production-media/'))
                if not relative.startswith('assets/') or not relative.lower().endswith(('.jpg', '.mp4', '.mov', '.m4v', '.mkv', '.webm')):
                    raise LookupError('媒体文件不存在')
                serve_file(handler, self.service.path(relative), 'download' in parse_qs(url.query))
                return True
            if path == PREFIX+'folder-import':
                # This endpoint reads an explicitly selected server-side folder.
                # Require a loopback peer and the same browser origin for writes.
                origin = f'http://127.0.0.1:{handler.server.server_port}'
                if (handler.client_address[0] != '127.0.0.1' or
                    handler.headers.get('Host') != origin.removeprefix('http://') or
                    (method == 'POST' and handler.headers.get('Origin') != origin)):
                    handler.send_data({'error': '请在本机 127.0.0.1 工作台中导入文件夹'}, 403)
                    return True
            body = {}
            if method != 'GET':
                if not same_origin_request(handler):
                    handler.send_data({'error': '请从当前工作台页面提交'}, 403)
                    return True
                size = int(handler.headers.get('Content-Length', 0))
                if path == PREFIX+'materials/upload' and method == 'POST':
                    q = parse_qs(url.query)
                    rel_path = q.get('path', [''])[0]
                    strict = q.get('strict', [''])[0] == '1'
                    skip_rebuild = q.get('skip_rebuild', [''])[0] == '1'
                    fallback_store = q.get('store_id', [''])[0] or None
                    if any(p.strip().lower().startswith(('示例', 'example', '.')) for p in rel_path.replace('\\', '/').split('/') if p.strip()):
                        rem = size
                        while rem > 0:
                            chunk = handler.rfile.read(min(1024*1024, rem))
                            if not chunk:
                                break
                            rem -= len(chunk)
                        handler.send_data({'ok': True, 'skipped': True, 'reason': '已自动跳过示例模板目录'}, 200)
                        return True
                    if not 0 < size <= 8*1024**3:
                        raise ValueError('单文件大小须在 0～8 GB 之间')
                    temporary = self.service.root/'uploads'/uid()
                    temporary.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        with temporary.open('wb') as stream:
                            remaining = size
                            while remaining:
                                block = handler.rfile.read(min(1024*1024, remaining))
                                if not block:
                                    raise ValueError('上传中断')
                                stream.write(block)
                                remaining -= len(block)
                        result = self.service.import_material_library_video(
                            temporary,
                            rel_path=rel_path,
                            strict=strict,
                            fallback_store_id=fallback_store,
                            rebuild_pairs=not skip_rebuild,
                        )
                        handler.send_data(result, 201)
                    finally:
                        temporary.unlink(missing_ok=True)
                    return True
                if path == PREFIX+'assets/import' and method == 'POST':
                    if not 0 < size <= 8*1024**3:
                        raise ValueError('单文件大小须在 0～8 GB 之间')
                    temporary = self.service.root/'uploads'/uid()
                    try:
                        with temporary.open('wb') as stream:
                            remaining = size
                            while remaining:
                                block = handler.rfile.read(min(1024*1024, remaining))
                                if not block:
                                    raise ValueError('上传中断')
                                stream.write(block)
                                remaining -= len(block)
                        result = self.service.import_asset(temporary, unquote(handler.headers.get('X-Filename', 'video.mp4')),
                                                           parse_qs(url.query).get('relink', [None])[0],store_id=handler.headers.get('X-Store-Id'),source_path=unquote(handler.headers.get('X-Source-Path','')) or None,
                                                           perspective=handler.headers.get('X-Perspective'),
                                                           shoot_batch=unquote(handler.headers.get('X-Shoot-Batch','')) or None)
                        handler.send_data(result, 201)
                    finally:
                        temporary.unlink(missing_ok=True)
                    return True
                if method in ('POST', 'PUT'):
                    if handler.headers.get_content_type() != 'application/json' or not 0 < size <= 2*1024**2:
                        raise ValueError('请提交不超过 2 MB 的 JSON')
                    body = json.loads(handler.rfile.read(size))
                    if not isinstance(body, dict):
                        raise ValueError('请求必须为对象')
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            frame_route=re.fullmatch(PREFIX+r'visual-runs/([0-9a-f]{32})/frames/(F\d{6})',path)
            if method=='GET' and frame_route:
                from app.shared.video_evidence_v2 import image_file
                rid,fid=frame_route.groups();visual=self.service.visual;job=visual.get(rid)
                if job['version']!='v2.0.raw':raise LookupError('该历史版本没有V2图片接口')
                manifest,folder=visual.v2.evidence(job['result'])
                frame=next((f for f in manifest['frames'] if f['frame_id']==fid),None)
                if frame is None:raise LookupError('真实证据帧不存在')
                serve_file(handler,image_file(folder,frame['image_path']));return True
            result, status = self.dispatch(method, path.removeprefix(PREFIX).strip('/').split('/'), query, body)
            handler.send_data(result, status)
        except LookupError as e:
            handler.send_data({'error': str(e)}, 404)
        except (ValueError, TypeError, KeyError) as e:
            handler.send_data({'error': str(e)}, 400)
        except Exception as e:
            handler.send_data({'error': str(e)[-1000:]}, 502)
        return True

    def dispatch(self, method, parts, query, body):
        s = self.service
        if len(parts) == 3 and parts[:2] == ['materials', 'confirmed'] and method == 'POST':
            return s.catalog.confirm_source(parts[2], body), 200
        if len(parts) == 3 and parts[:2] == ['materials', 'clips']:
            if method == 'GET':
                return s.catalog.clips(parts[2]), 200
            if method == 'POST':
                return s.catalog.review(parts[2], body), 200
        library = getattr(s, 'library', None)
        if library is not None:
            understanding = getattr(s, 'understanding', None)
            if understanding is not None:
                if parts == ['materials', 'understand'] and method == 'POST':
                    ids = body.get('asset_ids')
                    if ids is not None and (not isinstance(ids, list) or any(not isinstance(i, str) for i in ids)):
                        raise ValueError('素材编号列表无效')
                    res = understanding.start_batch(
                        asset_ids=ids,
                        store_id=(body.get('store_id') or '').strip() or None,
                        only_missing=bool(body.get('only_missing', True)),
                        allow_vlm=bool(body.get('allow_vlm', True)),
                    )
                    return res, 202
                if parts == ['materials', 'understand', 'status'] and method == 'GET':
                    return understanding.batch_status(store_id=(query.get('store_id') or '').strip() or None), 200
                if parts == ['materials', 'detail'] and method == 'GET':
                    aid = (query.get('asset_id') or '').strip()
                    if len(aid) != 32:
                        raise ValueError('素材编号无效')
                    return understanding.detail(aid), 200
                if parts == ['materials', 'highlights'] and method == 'POST':
                    aid = (body.get('asset_id') or '').strip()
                    if len(aid) != 32:
                        raise ValueError('素材编号无效')
                    return {'asset_id': aid, 'understanding': understanding.update_manual(aid, body)}, 200
            if parts == ['materials', 'facets'] and method == 'GET':
                return library.facets(store_id=(query.get('store_id') or '').strip()), 200
            if parts == ['materials'] and method == 'GET':
                return library.search(query), 200
            if len(parts) == 2 and parts[0] == 'materials' and method == 'DELETE':
                return library.remove(parts[1]), 200
            if parts == ['materials', 'delete'] and method == 'POST':
                return library.remove_many((body or {}).get('asset_ids') or []), 200
            if parts == ['materials', 'tag'] and method == 'POST':
                asset_id = body.get('asset_id')
                if not isinstance(asset_id, str) or len(asset_id) != 32:
                    raise ValueError('素材编号无效')
                library.tag(asset_id, stage=body.get('stage'), shoot_date=body.get('shoot_date'),
                            garments=body.get('garments') or [], hands=body.get('hands') or [],
                            note=body.get('note'))
                return {'asset_id': asset_id, 'tags': library.tags(asset_id)}, 200
            if parts == ['materials', 'label'] and method == 'POST':
                # Structured visual labels for a chosen set of clips (or all untagged).
                from app.production.production_label import label_assets
                ids = body.get('asset_ids')
                if ids is not None and (not isinstance(ids, list) or any(not isinstance(i, str) for i in ids)):
                    raise ValueError('素材编号列表无效')
                result = label_assets(s, ids, limit=body.get('limit'))
                if query.get('wait') == '1':
                    for future in result.pop('futures', []) or []:
                        future.result()
                return result, 202
            pairs = getattr(s, 'pairing', None)
            if pairs is not None:
                if parts == ['materials', 'pairs'] and method == 'GET':
                    return pairs.list(query.get('store_id') or ''), 200
                if parts == ['materials', 'pairs', 'rebuild'] and method == 'POST':
                    return pairs.rebuild((body or {}).get('store_id')), 200
                if parts == ['materials', 'pairs', 'bind'] and method == 'POST':
                    return pairs.bind((body or {}).get('pair_id'), (body or {}).get('fold_asset_id')), 200
        if parts == ['knowledge', 'reset'] and method == 'POST':
            if body.get('confirm') != 'reset_processed_knowledge':
                raise ValueError('请明确确认清空生产素材知识')
            return s.reset_visual_knowledge(), 200
        if parts == ['tasks'] and method == 'GET':
            return s.task_history(query.get('page',1),query.get('page_size',10),query.get('status',''),query.get('q','')), 200
        search = getattr(s, 'clip_search', None)
        if search is not None:
            if parts == ['clip-search-runs'] and method == 'GET':
                return search.list(query.get('request_id')), 200
            if parts == ['clip-search-runs'] and method == 'POST':
                return search.start(body), 202
            if len(parts)==2 and parts[0]=='clip-search-runs' and method=='GET':
                return search.get(parts[1]), 200
            if len(parts)==3 and parts[0]=='clip-search-runs' and parts[2]=='retry' and method=='POST':
                return search.retry(parts[1]), 202
        visual = getattr(s, 'visual', None)
        if visual is not None:
            if parts == ['visual-runs'] and method == 'POST':
                ids = body.get('asset_ids')
                if type(body.get('force',False)) is not bool or type(body.get('use_references',True)) is not bool:
                    raise ValueError('重新分析参数无效')
                if not isinstance(ids, list) or not 1 <= len(ids) <= 20 or any(not isinstance(x, str) for x in ids):
                    raise ValueError('请选择1至20条生产素材')
                items = []
                for aid in dict.fromkeys(ids):
                    try:
                        items.append(visual.enqueue(aid, force=body.get("force",False),use_references=body.get('use_references',True),enabled_indexes=body.get('enabled_indexes',('raw_usage','raw_visual'))))
                    except (ValueError, LookupError) as exc:
                        items.append({'asset_id': aid, 'error': str(exc)})
                if query.get('wait') == '1':
                    # A failed/interrupted run is requeued by RawAnalysisV2.enqueue
                    # and intentionally returned as ``reused``.  ``wait=1`` must
                    # still wait for that newly submitted future; only omit IDs
                    # that have no active future (for example an already-done
                    # reused result).
                    futures=[visual.futures.get(item.get('analysis_id')) for item in items if item.get('analysis_id')]
                    futures=[future for future in futures if future is not None]
                    if futures:
                        wait(futures)
                        for future in futures:future.result()
                    for item in items:
                        if item.get('analysis_id'):
                            try:
                                job=visual.get(item['analysis_id'])
                                item.update(status=job['status'],stage=job['stage'],error=job.get('error'))
                            except Exception:pass
                    return {'items': items}, 200
                return {'items': items}, 202
            if len(parts) == 2 and parts[0] == 'visual-runs' and method == 'GET':
                future=visual.futures.get(parts[1])
                if query.get('wait')=='1' and future is not None:future.result()
                return visual.get(parts[1]), 200
            if len(parts)==3 and parts[0]=='visual-runs' and parts[2]=='retry-index' and method=='POST':
                result=visual.v2.retry_index(parts[1])
                if query.get('wait')=='1':
                    future=visual.futures.get(result['analysis_id'])
                    if future is not None:future.result()
                    return dict(result,status=visual.get(result['analysis_id'])['status']),200
                return result,202
            if parts==['raw-search'] and method=='POST':
                ids=body.get('asset_ids')
                if body.get('store_id'):
                    from app.production.production_stores import store_id
                    selected=store_id(body['store_id'])
                    with s.store.connect() as db:allowed={r[0] for r in db.execute("SELECT id FROM video_assets WHERE json_extract(metadata,'$.store_id')=?",(selected,))}
                    ids=sorted(allowed if ids is None else allowed.intersection(ids))
                return {'results':visual.v2.search(body.get('queries'),body.get('kind','raw_usage'),ids,body.get('limit',30))},200
            if len(parts) == 3 and parts[0] == 'assets' and parts[2] == 'clips' and method == 'GET':
                return visual.asset_result(parts[1],query.get('analysis_id')), 200
        if parts == ['folder-import']:
            if method == 'GET':
                if query.get('wait')=='1' and s.folder_import.thread is not None:s.folder_import.thread.join()
                return {'job': s.folder_import.status()}, 200
            if method == 'POST':
                job=s.folder_import.start(body.get('directory'), body.get('recursive', True),body.get('store_id'))
                if query.get('wait')=='1':
                    if s.folder_import.thread is not None:s.folder_import.thread.join()
                    return {'job':s.folder_import.status()},200
                return {'job': job}, 202
        if parts == ['assets'] and method == 'GET':
            return s.assets(query), 200
        if parts[0] == 'assets' and len(parts) == 2:
            if method == 'GET':
                return s.asset(parts[1]), 200
            if method == 'PUT':
                return s.update_asset(parts[1], body), 200
        raise LookupError('生产素材接口不存在')
