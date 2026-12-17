"""HTTP adapter for project planning; production asset API remains unchanged."""
from app.paths import frontend_file
import json
import mimetypes
from urllib.parse import urlsplit, parse_qs
from app.video.video_project_store import ProjectConflict
from app.video.video_filmstrip import filmstrip
from app.production.production_api import serve_file
from app.shared.network_access import same_origin_request
from app.video.video_export import VideoExports

PREFIX='/api/video-projects'
PAGES={'/video-projects':'video_projects.html','/video-projects.js':'video_projects.js','/video-projects.css':'video_projects.css','/video-composition.js':'video_composition.js'}
PAGES.update({'/video-editor-tools.js':'video_editor_tools.js','/video-shot-workbench.js':'video_shot_workbench.js','/video-shot-workbench.css':'video_shot_workbench.css'})
PAGES['/video-shot-replacement.js']='video_shot_replacement.js'
PAGES['/video-cover.js']='video_cover.js'

class VideoProjectAPI:
    def __init__(self,store,root,planning=None):
        self.store,self.root=store,root
        self.planning=planning
        self.exports=VideoExports(store)
        from app.video.video_jianying import JianyingDrafts
        self.jianying=JianyingDrafts(store)
        from app.video.video_cover import VideoCovers
        self.covers=VideoCovers(store)

    def handle(self,handler,method):
        from app.video import creative_library
        if creative_library.handle(handler,method,self.store): return True
        url=urlsplit(handler.path); path=url.path
        if path=='/video-face-sticker.png' and method=='GET':
            from app.video.video_privacy import STICKER
            serve_file(handler,STICKER);return True
        if path not in PAGES and path!=PREFIX and not path.startswith(PREFIX+'/'):
            return False
        try:
            if path in PAGES:
                if method!='GET': raise LookupError('页面不存在')
                name=PAGES[path]
                handler.send_data(frontend_file(name, self.root).read_bytes(),mime=mimetypes.guess_type(name)[0]+'; charset=utf-8')
                return True
            query={k:v[0] for k,v in parse_qs(url.query).items()}
            body={}
            parts=path[len(PREFIX):].strip('/').split('/') if path!=PREFIX else []
            if method=='POST':
                if not same_origin_request(handler):
                    handler.send_data({'error':'请从当前工作台页面提交'},403);return True
                size=int(handler.headers.get('Content-Length',0))
                if len(parts)==2 and parts[1]=='cover-upload':
                    if not 0<size<=15*1024**2:
                        raise ValueError('请上传不超过15 MB的图片')
                    raw=handler.rfile.read(size)
                    handler.send_data(self.covers.save_upload(parts[0],raw),200)
                    return True
                if handler.headers.get_content_type()!='application/json' or not 0<size<=2*1024**2:
                    raise ValueError('请提交不超过2 MB的JSON')
                body=json.loads(handler.rfile.read(size))
                if not isinstance(body,dict): raise ValueError('请求必须为对象')
            s=self.store
            if self.planning is not None and len(parts)>=2 and parts[1]=='visual-plans':
                if len(parts)==2 and method=='POST':
                    result,status=self.planning.start(parts[0],body),202
                elif len(parts)==2 and method=='GET': result,status=self.planning.history(parts[0]),200
                elif len(parts)==3 and method=='GET': result,status=self.planning.get(parts[0],parts[2]),200
                elif len(parts)==4 and parts[3]=='apply' and method=='POST': result,status=self.planning.apply(parts[0],parts[2],body),200
                elif len(parts)==4 and parts[3]=='retry' and method=='POST': result,status=self.planning.retry(parts[0],parts[2]),202
                elif len(parts)==4 and parts[3]=='compose' and method=='POST': result,status=self.planning.fast.recompose(parts[0],parts[2],body),200
                elif len(parts)==4 and parts[3]=='replace' and method=='POST': result,status=self.planning.fast.replace_shot(parts[0],parts[2],body),200
                else: raise LookupError('画面方案接口不存在')
                if query.get('wait')=='1' and method=='POST' and (len(parts)==2 or (len(parts)==4 and parts[3]=='retry')):
                    rid=result['plan_id'];future=self.planning.futures.get(rid)
                    if future is not None:future.result(timeout=3600)
                    result,status=self.planning.get(parts[0],rid),200
            elif method=='GET' and not parts: result,status=s.list(query),200
            elif method=='POST' and not parts: result,status=s.create(body),201
            elif method=='GET' and parts==['options']:
                from app.production.production_stores import STORES
                from app.video.video_story_template import TEMPLATE, CREATIVE_TEMPLATE
                from app.video.video_subtitle_style import FONTS
                result,status=dict(stores=list(STORES),templates=[CREATIVE_TEMPLATE,TEMPLATE],subtitle_fonts=FONTS),200
            elif method=='GET' and parts==['sources']: result,status=s.sources(query),200
            elif method=='GET' and parts==['source']: result,status=s.source(query.get('session',''),query.get('version','')),200
            elif method=='GET' and len(parts)==2 and parts[1]=='replacement-candidates' and self.planning is not None:
                result,status=self.planning.fast.replacement_candidates(parts[0],query),200
            elif method=='GET' and parts==['filmstrip']:
                serve_file(handler,filmstrip(s,query.get('asset_id','')))
                return True
            elif method=='GET' and len(parts)==3 and parts[1]=='candidates': result,status=s.candidates(parts[0],parts[2],query),200
            elif method=='GET' and len(parts)==2 and parts[1]=='export-check': result,status=self.exports.check(parts[0]),200
            elif method=='GET' and len(parts)==2 and parts[1]=='jianying-drafts': result,status=self.jianying.list(parts[0]),200
            elif method=='POST' and len(parts)==2 and parts[1]=='jianying-drafts': result,status=self.jianying.start(parts[0],body),202
            elif method=='GET' and len(parts)==3 and parts[1]=='jianying-drafts': result,status=self.jianying.get(parts[0],parts[2]),200
            elif method=='GET' and len(parts)==4 and parts[1]=='jianying-drafts' and parts[3]=='download':
                draft_file=self.jianying.download(parts[0],parts[2]);serve_file(handler,draft_file,download=True,filename=draft_file.name)
                return True
            elif method=='GET' and len(parts)==2 and parts[1]=='exports': result,status=self.exports.list(parts[0],query),200
            elif method=='POST' and len(parts)==2 and parts[1]=='exports': result,status=self.exports.start(parts[0],body),202
            elif method=='GET' and len(parts)==3 and parts[1]=='exports': result,status=self.exports.get(parts[0],parts[2]),200
            elif method=='GET' and len(parts)==4 and parts[1]=='exports' and parts[3]=='download':
                serve_file(handler,self.exports.download(parts[0],parts[2]),download=True,filename=self.exports.download_filename(parts[0],parts[2]))
                return True
            elif method=='GET' and len(parts)==2 and parts[1]=='cover':
                if query.get('canvas')=='1':
                    p=s.get(parts[0])
                    cw,ch=(1920,1080) if p.get('aspect_ratio')=='16:9' else (1080,1920)
                    cover_file=self.covers.render_for_canvas(parts[0],cw,ch,thumb=query.get('thumb')=='1')
                    dl_name=f"{parts[0]}-cover.jpg"
                else:
                    cover_file,dl_name=self.covers.render(parts[0],thumb=query.get('thumb')=='1')
                serve_file(handler,cover_file,download=query.get('download')=='1',filename=dl_name)
                return True
            elif method=='GET' and len(parts)==2 and parts[1]=='cover-config':
                result,status=self.covers.get_config(parts[0]),200
            elif method=='POST' and len(parts)==2 and parts[1]=='cover-config':
                result,status=self.covers.save_config(parts[0],body),200
            elif method=='POST' and len(parts)==2 and parts[1]=='cover-suggest':
                result,status=self.covers.suggest_copy(parts[0]),200
            elif method=='GET' and len(parts)==2 and parts[1]=='preview-audio':
                # Narration + music exactly as the export mixes them, for the editor preview.
                from app.video import video_narration as voice
                p=s.get(parts[0])
                serve_file(handler,voice.preview_track(s.asset_root,[dict(id=x.get('id'),text=x['text'],start_ms=x['start_ms'],end_ms=x['end_ms']) for x in p['segments']],p['duration_ms']))
                return True
            elif method=='GET' and len(parts)==2 and parts[1]=='preview-captions':
                # Exact ForcedAligner-synced cues matching preview-audio millisecond-for-millisecond.
                from app.video import video_narration as voice
                p=s.get(parts[0])
                result,status=voice.preview_captions(s.asset_root,[dict(id=x.get('id'),text=x['text'],start_ms=x['start_ms'],end_ms=x['end_ms']) for x in p['segments']],p['duration_ms']),200
            elif method=='GET' and len(parts)==3 and parts[1]=='faces':
                # Face samples for one source file (detected once, cached); the preview places stickers from them.
                from app.video import video_privacy as privacy
                with s.store.connect() as db:asset=s._asset(db,parts[2])
                lo=int(query.get('start',0));hi=int(query.get('end',asset['metadata']['duration_ms']))
                if not 0<=lo<hi or hi-lo>600000:raise ValueError('检测区间无效')
                result,status=privacy.faces(s.asset_root,asset,s.asset_path(asset['path']),lo,hi),200
            elif method=='GET' and len(parts)==1: result,status=s.get(parts[0]),200
            elif method=='POST' and len(parts)==2 and parts[1]=='edit-preview': result,status=s.preview_edit(parts[0],body),200
            elif method=='POST' and len(parts)==2 and parts[1]=='edit': result,status=s.mutate(parts[0],body),200
            else: raise LookupError('视频项目接口不存在')
            handler.send_data(result,status)
        except ProjectConflict as e: handler.send_data({'error':str(e)},409)
        except LookupError as e: handler.send_data({'error':str(e)},404)
        except (ValueError,TypeError,KeyError,OverflowError) as e: handler.send_data({'error':str(e)},400)
        except Exception as e: handler.send_data({'error':str(e)[-500:]},502)
        return True
