"""HTTP adapter with ID-bound, range-capable media routes."""
from app.paths import frontend_file
import json
import re
from urllib.parse import urlsplit,parse_qs
from app.production.production_api import serve_file
from app.shared.network_access import same_origin_request
from app.reference_av.reference_av_media import settings
from app.shared import video_evidence_v2 as evidence_v2

PREFIX='/api/reference-av/'
STATIC={'/reference-av':('reference_av.html','text/html'),'/reference_av.js':('reference_av.js','application/javascript'),'/reference_av.css':('reference_av.css','text/css')}


class ReferenceAVAPI:
    def __init__(self,service,root): self.service,self.root=service,root

    def handle(self,h,method):
        url=urlsplit(h.path); path=url.path; q=parse_qs(url.query)
        if path not in STATIC and not path.startswith(PREFIX): return False
        try:
            if method=='GET' and path in STATIC:
                name,mime=STATIC[path]; h.send_data(frontend_file(name, self.root).read_bytes(),mime=mime+'; charset=utf-8'); return True
            if method=='POST':
                if not same_origin_request(h):
                    h.send_data({'error':'请从当前工作台页面提交'},403); return True
                if h.headers.get_content_type()!='application/json':
                    h.send_data({'error':'请求必须使用 JSON'},415); return True
                size=int(h.headers.get('Content-Length','0'))
                if not 0<size<=65536: raise ValueError('请求长度不正确')
                body=json.loads(h.rfile.read(size))
                if not isinstance(body,dict): raise ValueError('请求格式错误')
            s=self.service
            if path==PREFIX+'knowledge/reset' and method=='POST':
                if body.get('confirm')!='reset_processed_knowledge': raise ValueError('请明确确认清空音画学习知识')
                h.send_data(s.reset_learning_knowledge()); return True
            if path==PREFIX+'v2/embedding-settings' and method in ('GET','POST'):
                h.send_data(s.retrieval.settings.get() if method=='GET' else s.retrieval.settings.save(body))
            elif path==PREFIX+'v2/embedding-test' and method=='POST':
                h.send_data(s.retrieval.test_embedding(body))
            elif path==PREFIX+'v2/index' and method=='GET':
                h.send_data(s.retrieval.status())
            elif path==PREFIX+'v2/index/build' and method=='POST':
                result=s.retrieval.submit('build',body)
                if q.get('wait',['0'])[0]=='1':
                    future=s.retrieval.futures.get(result['job_id'])
                    if future is not None:future.result()
                    h.send_data(s.retrieval.job(result['job_id']),200)
                else:
                    h.send_data(result,202)
            elif path==PREFIX+'v2/search' and method=='POST':
                h.send_data(s.retrieval.submit('search',body),202)
            elif re.fullmatch(PREFIX+r'v2/jobs/[0-9a-f]{32}',path) and method=='GET':
                h.send_data(s.retrieval.job(path.rsplit('/',1)[-1]))
            elif method=='GET' and path==PREFIX+'videos':
                h.send_data(s.videos(q.get('q',[''])[0],q.get('page',['1'])[0],q.get('status',[''])[0],q.get('page_size',['30'])[0]))
            elif method=='GET' and path==PREFIX+'tasks':
                h.send_data(s.task_history(q.get('page',['1'])[0],q.get('page_size',['10'])[0],q.get('status',[''])[0],q.get('q',[''])[0]))
            elif method=='GET' and path==PREFIX+'runs':
                h.send_data({'items':s.store.history(q.get('video_id',[''])[0])})
            elif re.fullmatch(PREFIX+r'batches/[0-9a-f]{32}',path) and method=='GET':
                h.send_data(s.batch_get(path.rsplit('/',1)[-1]))
            elif re.fullmatch(PREFIX+r'batches/[0-9a-f]{32}/retry',path) and method=='POST':
                result=s.batch_retry(path.split('/')[-2])
                if q.get('wait',['0'])[0]=='1':
                    future=s.batch_futures.get(result['batch_id'])
                    if future is not None:future.result()
                    h.send_data(s.batch_get(result['batch_id']),200)
                else:
                    h.send_data(result,202)
            elif method=='POST' and path==PREFIX+'batches':
                if body.get('all'):
                    ids=s.available_video_ids(body.get('q',''),body.get('status',''))
                else:
                    ids=body.get('video_ids')
                if not isinstance(ids,list) or not ids or len(ids)>2000:
                    raise ValueError('当前范围没有可处理的视频，或超过2000条限制')
                config=settings(body) if body.get('version')=='stage07.1' else evidence_v2.settings(body)
                result=s.batch_enqueue(ids,config,bool(body.get('learn',True)))
                if q.get('wait',['0'])[0]=='1':
                    future=s.batch_futures.get(result['batch_id'])
                    if future is not None:future.result()
                    result=s.batch_get(result['batch_id'])
                    h.send_data(result,200)
                else:
                    h.send_data(result,202)
            elif method=='GET' and path==PREFIX+'video':
                _,_,file,_=s.source(q.get('video_id',[''])[0]); serve_file(h,file)
            elif method=='POST' and path==PREFIX+'runs':
                ids=body.get('video_ids')
                if not isinstance(ids,list) or not 1<=len(ids)<=10 or any(not isinstance(v,str) or not v or len(v)>200 for v in ids):
                    raise ValueError('请选择1～10条参考视频')
                config=settings(body) if body.get('version')=='stage07.1' else evidence_v2.settings(body); items=[]
                for vid in dict.fromkeys(ids):
                    try: items.append(s.enqueue(vid,config))
                    except (LookupError,ValueError,OSError) as e: items.append({'video_id':vid,'error':str(e)})
                h.send_data({'items':items},202)
            elif method=='GET' and path==PREFIX+'visual-runs':
                source_id=q.get('source_run_id',[''])[0]
                if not re.fullmatch(r'[0-9a-f]{32}',source_id):raise ValueError('source_run_id 无效')
                h.send_data(s.visual_history(source_id))
            elif method=='POST' and path==PREFIX+'visual-runs':
                source_id=body.get('source_run_id')
                if not isinstance(source_id,str) or not re.fullmatch(r'[0-9a-f]{32}',source_id):
                    raise ValueError('source_run_id 无效')
                h.send_data(s.visual_enqueue(source_id),202)
            else:
                visual_match=re.fullmatch(PREFIX+r'visual-runs/([0-9a-f]{32})(?:/(retry|shots/(S[0-9]{1,8})/review))?',path)
                if visual_match:
                    visual_id,action,shot_id=visual_match.groups()
                    if method=='GET' and action is None:
                        h.send_data(s.visual_detail(visual_id))
                    elif method=='POST' and action=='retry':
                        h.send_data(s.visual_retry(visual_id),202)
                    elif method=='POST' and action=='shots/'+shot_id+'/review':
                        h.send_data(s.visual_review(visual_id,shot_id,body.get('review_status'),body.get('correction_text','')))
                    else: raise LookupError('接口不存在')
                    return True
                learning_retry=re.fullmatch(PREFIX+r'runs/([0-9a-f]{32})/learning/([0-9a-f]{32})/retry',path)
                if learning_retry and method=='POST':
                    h.send_data(s.retry_learning_v2(*learning_retry.groups()),202)
                    return True
                learn=re.fullmatch(PREFIX+r'runs/([0-9a-f]{32})/learning(?:/([0-9a-f]{32})(?:/(visual|case)/(V[1-9]\d*|C[1-9]\d*))?)?',path)
                if learn:
                    rid,lid,kind,record_id=learn.groups()
                    if method=='GET' and lid is None:
                        h.send_data(s.learning_result(rid))
                    elif method=='POST' and lid is None:
                        result=s.start_learning(rid)
                        if q.get('wait',['0'])[0]=='1':
                            future=s.learning_futures.get(result['learning_id'])
                            if future is not None:future.result()
                            h.send_data(s.store.learning_get(result['learning_id']),200)
                        else:h.send_data(result,202)
                    elif method=='GET' and lid is not None and kind is None:
                        job=s.store.learning_get(lid)
                        if job['preprocess_id']!=rid: raise LookupError('学习任务与预处理版本不匹配')
                        if q.get('wait',['0'])[0]=='1' and job['status'] in ('queued','running'):
                            future=s.learning_futures.get(lid)
                            if future is not None:future.result()
                            job=s.store.learning_get(lid)
                        h.send_data(job)
                    elif method=='POST' and lid is not None and kind is not None and record_id.startswith('V' if kind=='visual' else 'C'):
                        h.send_data(s.edit_learning(rid,lid,kind,record_id,body))
                    else:raise LookupError('接口不存在')
                    return True
                match=re.fullmatch(PREFIX+r'runs/([0-9a-f]{32})(?:/(retry|revise|video|frames/F\d{6}|contact/contact_sheet_\d{3}\.jpg))?',path)
                if not match: raise LookupError('接口不存在')
                rid,action=match.groups()
                if method=='GET' and action is None: h.send_data(s.detail(rid))
                elif method=='POST' and action=='retry': h.send_data(s.retry(rid),202)
                elif method=='POST' and action=='revise': h.send_data(s.revise(rid,body.get('cuts')),202)
                elif method=='GET' and action:
                    row=s.detail(rid)
                    if row['status']!='done': raise LookupError('分析尚未完成')
                    if action=='video':
                        if row.get('stale_media'): raise LookupError('原视频已变化，无法播放历史证据')
                        _,_,file,_=s.source(row['video_id'])
                    elif action.startswith('frames/'):
                        fid=action.split('/')[1]
                        if not any(f['frame_id']==fid for f in row['frames']): raise LookupError('证据帧不存在')
                        if row['result'].get('algorithm_version')==evidence_v2.VERSION:
                            frame=next(f for f in row['frames'] if f['frame_id']==fid)
                            file=evidence_v2.image_file(s.root/rid/evidence_v2.VERSION,frame['image_path'])
                        else:
                            file=s.root/rid/'frames'/(fid+'.jpg')
                    elif action.startswith('contact/'):
                        name=action.split('/')[1]
                        if not any(x['name']==name for x in row['result']['contact_sheets']): raise LookupError('总览图不存在')
                        file=s.root/rid/name
                    else: raise LookupError('接口不存在')
                    if not file.is_file(): raise LookupError('证据文件不存在')
                    serve_file(h,file)
                else: raise LookupError('接口不存在')
        except (ValueError,TypeError,KeyError) as e: h.send_data({'error':str(e)[:500]},400)
        except LookupError as e: h.send_data({'error':str(e)[:500]},404)
        except Exception as e: h.send_data({'error':str(e)[:500]},500)
        return True
