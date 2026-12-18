"""HTTP adapter for the 素材整合 module under 视频创作."""
import json
import mimetypes
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit, parse_qs

from app.paths import frontend_file
from app.production.production_api import serve_file
from app.shared.network_access import same_origin_request

PREFIX = '/api/material-integration'
PAGES = {'/material-integration': 'material_integration.html',
         '/material-integration.js': 'material_integration.js',
         '/material-integration.css': 'material_integration.css'}


class MaterialIntegrationAPI:
    def __init__(self, service, root):
        self.service, self.root = service, root

    def handle(self, handler, method):
        url = urlsplit(handler.path)
        path = url.path
        if path not in PAGES and path != PREFIX and not path.startswith(PREFIX + '/'):
            return False
        try:
            if path in PAGES:
                if method != 'GET':
                    raise LookupError('页面不存在')
                name = PAGES[path]
                handler.send_data(frontend_file(name, self.root).read_bytes(),
                                  mime=mimetypes.guess_type(name)[0] + '; charset=utf-8')
                return True
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            s = self.service
            parts = path[len(PREFIX):].strip('/').split('/') if path != PREFIX else []
            if parts and parts[0] == 'plans':
                parts = parts[1:]
            body = {}
            if method == 'POST':
                if not same_origin_request(handler):
                    handler.send_data({'error': '请从当前工作台页面提交'}, 403)
                    return True
                size = int(handler.headers.get('Content-Length', 0))
                if len(parts) == 2 and parts[1] == 'cover-upload':
                    if not 0 < size <= 15 * 1024 ** 2:
                        raise ValueError('请上传不超过 15 MB 的图片')
                    raw = handler.rfile.read(size)
                    handler.send_data(s.covers.save_upload(parts[0], raw), 200)
                    return True
                if handler.headers.get_content_type() != 'application/json' or not 0 < size <= 512 * 1024:
                    raise ValueError('请提交不超过 512 KB 的 JSON')
                body = json.loads(handler.rfile.read(size))
                if not isinstance(body, dict):
                    raise ValueError('请求必须为对象')
            if method == 'GET' and not parts:
                result, status = s.list(query), 200
            elif method == 'GET' and parts == ['style-templates']:
                result, status = s.styles.list_templates(), 200
            elif method == 'POST' and parts == ['style-templates', 'learn']:
                result, status = s.styles.learn_from_account(
                    account_id=body.get('account_id'),
                    account_name=body.get('account_name'),
                ), 200
            elif method == 'GET' and parts == ['options']:
                result, status = s.options(), 200
            elif method == 'POST' and not parts:
                result, status = s.create(body), 201
            elif method == 'GET' and len(parts) == 2 and parts[1] == 'captions':
                result, status = s.captions(parts[0]), 200
            elif method == 'POST' and len(parts) == 2 and parts[1] == 'edit':
                result, status = s.edit(parts[0], body), 201
            elif method == 'POST' and len(parts) == 2 and parts[1] == 'speed':
                result, status = s.respeed(parts[0], body), 201
            elif method == 'POST' and len(parts) == 2 and parts[1] == 'delete':
                result, status = s.delete(parts[0]), 200
            elif method == 'GET' and len(parts) == 2 and parts[1] == 'cover':
                if query.get('canvas') == '1':
                    p = s.get(parts[0])
                    cw, ch = (1920, 1080) if p.get('aspect_ratio') == '16:9' else (1080, 1920)
                    cover_file = s.covers.render_for_canvas(parts[0], cw, ch, thumb=query.get('thumb') == '1')
                    dl_name = f'{parts[0]}-cover.jpg'
                else:
                    cover_file, dl_name = s.covers.render(parts[0], thumb=query.get('thumb') == '1')
                serve_file(handler, cover_file, download=query.get('download') == '1', filename=dl_name)
                return True
            elif method == 'GET' and len(parts) == 2 and parts[1] == 'cover-config':
                result, status = s.covers.get_config(parts[0]), 200
            elif method == 'POST' and len(parts) == 2 and parts[1] == 'cover-config':
                result, status = s.covers.save_config(parts[0], body), 200
            elif method == 'POST' and len(parts) == 2 and parts[1] == 'cover-suggest':
                result, status = s.covers.suggest_copy(parts[0]), 200
            elif method == 'POST' and len(parts) == 2 and parts[1] == 'subtitle-style':
                result, status = s.set_subtitle_style(parts[0], body), 200
            elif method == 'GET' and len(parts) == 2 and parts[1] == 'jianying':
                with TemporaryDirectory(prefix='jianying-', dir=s.root) as work:
                    archive = s.jianying(parts[0], Path(work))
                    serve_file(handler, archive, download=True, filename=archive.name)
                return True
            elif method == 'GET' and len(parts) == 2 and parts[1] == 'jianying-drafts':
                result, status = s.jianying_jobs.list(parts[0]), 200
            elif method == 'POST' and len(parts) == 2 and parts[1] == 'jianying-drafts':
                result, status = s.jianying_jobs.start(parts[0], body), 202
            elif method == 'GET' and len(parts) == 3 and parts[1] == 'jianying-drafts':
                result, status = s.jianying_jobs.get(parts[0], parts[2]), 200
            elif method == 'GET' and len(parts) == 4 and parts[1] == 'jianying-drafts' and parts[3] == 'download':
                archive = s.jianying_jobs.download(parts[0], parts[2])
                serve_file(handler, archive, download=True, filename=archive.name)
                return True
            elif method == 'GET' and len(parts) == 2 and parts[1] == 'download':
                plan_info = s.get(parts[0])
                from app.video.video_export import _safe_label, _cn_stamp
                mi_store = _safe_label(plan_info.get('store_name') or '', 12)
                mi_name = '_'.join(p for p in ('素材整合', mi_store, _cn_stamp(plan_info.get('updated_at') or plan_info.get('created_at'))) if p) + '.mp4'
                serve_file(handler, s.download(parts[0]), download=True, filename=mi_name)
                return True
            elif method == 'GET' and len(parts) == 2 and parts[1] == 'preview':
                # Whole-plan low-bitrate cut: one source for the player, ranged for seeking.
                serve_file(handler, s.preview_file(parts[0]))
                return True
            elif method == 'GET' and len(parts) == 2 and parts[1] == 'exports':
                result, status = s.exports(parts[0]), 200
            elif method == 'POST' and len(parts) == 2 and parts[1] == 'exports':
                result, status = s.start_export(parts[0]), 202
            elif method == 'GET' and len(parts) == 3 and parts[1] == 'exports':
                result, status = s.export(parts[2]), 200
            elif method == 'GET' and len(parts) == 1:
                result, status = s.get(parts[0]), 200
            else:
                raise LookupError('素材整合接口不存在')
            handler.send_data(result, status)
        except LookupError as exc:
            handler.send_data({'error': str(exc)}, 404)
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            handler.send_data({'error': str(exc)}, 400)
        except Exception as exc:
            handler.send_data({'error': str(exc)[-500:]}, 502)
        return True
