"""Durable fast drafts and paragraph recomposition over existing offline ranges."""
import copy
import json
import hashlib
import time

from app.production.production_store import uid,now,dumps
from app.production.production_media import fingerprint
from app.production.production_fast_retrieval import FastRetrieval,ModelUnavailable
from app.video.video_project_store import ProjectConflict,integer
from app.video.video_matching_policy import matching_asset_ids,source_orientation,require_video_material,first_person
from app.video import video_editor_shots as editor
from app.production.production_stores import store_id as validate_store,owns
from app.video.video_story_template import validate as validate_template
from app.video.video_fast_matching import VERSION,assemble,validate_timeline,preferred_ids,fixed_for_unit,check_offline_option


def context_for(project,context):
    if context.get('script')!=project['script'] or context.get('duration_ms')!=project['duration_ms']:
        raise ProjectConflict('文案或时长已变化，请重新匹配')
    if context.get('store_id')!=project.get('store_id') or context.get('template_id')!=project.get('template_id'):raise ProjectConflict('店铺或模板已变化，请重新匹配')


def source_checks(store,db,items,store_id=None):
    checked=set()
    for item in items:
        if item['kind']=='gap':continue
        asset=store._asset(db,item['asset_id'])
        require_video_material(asset)
        if not owns(asset,store_id):raise ProjectConflict('请选择本项目店铺的素材')
        if asset['status']!='ready' or asset['fingerprint']!=item['fingerprint']:raise ProjectConflict('源素材已变化，请重新匹配')
        if asset['id'] not in checked:
            if fingerprint(store.asset_path(asset['path']))!=item['fingerprint']:raise ProjectConflict('源文件内容已变化，请重新匹配')
            checked.add(asset['id'])
        if item['kind']=='shot':check_offline_option(db,item)


def canonical(project,items,plan_id):
    original={s['id']:s for s in project['shots']};shots=[]
    for i in items:
        if i['kind']=='gap':raise ValueError('实际素材时长不足，不能采用为完整推荐')
        if i['kind']=='fixed':
            old=original.get(i['editor_shot_id'])
            if old is None:
                # Unit edits can preserve a sliced part of an unlocked cross-unit shot.
                old=i.get('preserved_shot')
            if old is None:raise ProjectConflict('固定镜头已变化')
            shots.append(copy.deepcopy(old));continue
        shots.append(dict(id=plan_id+':'+i['id'],clip_id=i['clip_id'],start_ms=i['start_ms'],end_ms=i['end_ms'],locked=False,
            phase=i.get('phase'),
            visual_key=i.get('visual_key'),visual_group_id=i.get('visual_group_id'),visual_conflicts=copy.deepcopy(i.get('visual_conflicts',[])),
            selection=dict(asset_id=i['asset_id'],source_start_ms=i['source_start_ms'],source_end_ms=i['source_end_ms'],playback_rate=i.get('playback_rate',1),selection_source='ai_adopted',candidate_source='semantic',selected_at=now()),
            plan_id=plan_id,item_id=i['id'],options=[copy.deepcopy(i),*copy.deepcopy(i['alternatives'])],
            fingerprint=i['fingerprint'],source_duration_ms=i['source_duration_ms']))
    return shots


def save_context(db,project,context):
    db.execute('INSERT INTO video_editor_recommendations(project_id,body) VALUES(?,?) ON CONFLICT(project_id) DO UPDATE SET body=excluded.body',(project['id'],dumps(context)))


def calculate_saved(store,db,project,body):
    row=db.execute('SELECT body FROM video_editor_recommendations WHERE project_id=?',(project['id'],)).fetchone()
    if not row:raise ValueError('本项目还没有段落 Top-K 推荐，请先匹配整篇文案')
    context=json.loads(row['body']);context_for(project,context)
    if context.get('sequence_rule'):
        raise ValueError('同套草案请使用同一衣物与动作的替换素材')
    unit=next((u for u in context['units'] if u['unit_id']==body.get('unit_id')),None)
    if not unit:raise ValueError('段落推荐引用无效')
    preferences=copy.deepcopy(context.get('preferences',{}));preferences[unit['unit_id']]=body.get('candidate_ids')
    preferred_ids(preferences,context['units'],context['catalog'])
    fixed=fixed_for_unit(project,unit)
    if sum(max(0,min(s['end_ms'],unit['estimated_end_ms'])-max(s['start_ms'],unit['estimated_start_ms'])) for s in fixed)>=unit['estimated_end_ms']-unit['estimated_start_ms']:
        raise ProjectConflict('本段覆盖的镜头已全部锁定，请先解锁需要调整的镜头')
    result=assemble(project,context['units'],context['pools'],context['catalog'],preferences,fixed,context['top_k'])
    if not result['plan_complete']:raise ValueError('保留其他镜头后，所选范围还缺 '+str(round(result['shortage_ms']/1000,3))+' 秒，请增加素材或重新匹配整篇')
    source_checks(store,db,result['items'],project.get('store_id'))
    originals={s['id']:s for s in fixed}
    for i in result['items']:
        if i['kind']=='fixed':i['preserved_shot']=originals[i['editor_shot_id']]
    context.update(preferences=preferences,recommendations=result['recommendations'])
    # Stable arrangement identity: preview and commit use the same planner.
    token=hashlib.sha256(json.dumps(dict(project_id=project['id'],revision=project['revision'],items=result['items'],preferences=preferences),sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    shots=canonical(project,result['items'],'edit:'+token[:32])
    return shots,context,token


def preview_saved(store,db,project,body):
    shots,context,token=calculate_saved(store,db,project,body)
    preview=editor.decorate(store,db,copy.deepcopy(project),shots,True)
    preview.update(recommendations=context['recommendations'],shots_persisted=False,is_preview=True)
    return dict(project=preview,preview_token=token,revision=project['revision'])


def recompose_saved(store,db,project,body):
    shots,context,token=calculate_saved(store,db,project,body)
    # Preserve compatibility with existing clients.
    if 'preview_token' in body and body['preview_token']!=token:
        raise ProjectConflict('预览方案已变化，请重新预览后保存')
    save_context(db,project,context)
    return shots,None


class FastPlanning:
    def __init__(self,owner):
        self.owner=owner;self.projects=owner.projects;self.store=owner.store;self.retrieval=FastRetrieval(owner)
        self.root=owner.raw.root/'plans-fast';self.root.mkdir(exist_ok=True)

    def replacement_project(self,job,choices):
        """Materialize the currently visible draft, including local option choices."""
        project=copy.deepcopy(job['input']['project']);items=copy.deepcopy(job['result']['items'])
        allowed={i['id'] for i in items if i['kind']=='shot'}
        if not isinstance(choices,dict) or any(k not in allowed for k in choices):raise ValueError('草案备选引用无效')
        shots=[]
        for i in items:
            if i['kind']=='shot':
                options=[copy.deepcopy(i),*copy.deepcopy(i['alternatives'])];index=choices.get(i['id'],0)
                if type(index) is not int or not 0<=index<len(options):raise ValueError('草案备选引用无效')
                chosen=options[index];i.update(chosen,playback_rate=chosen.get('playback_rate',1),alternatives=[o for n,o in enumerate(options) if n!=index])
                shots.append(dict(id=i['id'],start_ms=i['start_ms'],end_ms=i['end_ms'],phase=i.get('phase'),locked=False,
                    clip_id=i['clip_id'],fingerprint=i['fingerprint'],source_duration_ms=i['source_duration_ms'],
                    visual_key=i.get('visual_key'),visual_group_id=i.get('visual_group_id'),visual_conflicts=i.get('visual_conflicts',[]),
                    options=[copy.deepcopy(i),*copy.deepcopy(i['alternatives'])],
                    selection=dict(asset_id=i['asset_id'],source_start_ms=i['source_start_ms'],source_end_ms=i['source_end_ms'],playback_rate=i.get('playback_rate',1))))
            elif i['kind']=='fixed':
                old=next(s for s in project['shots'] if s['id']==i['editor_shot_id']);shots.append(copy.deepcopy(old))
            else:shots.append(dict(id=i['id'],start_ms=i['start_ms'],end_ms=i['end_ms'],selection=None,locked=False))
        project['shots']=shots
        return project,items

    def replacement_candidates(self,pid,query):
        from app.video.video_shot_replacement import candidates,context
        rid=query.get('plan_id')
        if rid:
            job=self.owner.get(pid,rid)
            if job['status']!='done' or job['stale'] or job.get('adopted_revision'):raise ProjectConflict('请重新打开当前草案')
            project,_=self.replacement_project(job,{})
            return candidates(project,query.get('shot_id'),job['result']['context'])
        with self.store.connect() as db:
            project=self.projects._view(db,pid)
            return candidates(project,query.get('shot_id'),context(db,project))

    def replace_shot(self,pid,rid,body):
        from app.video.video_shot_replacement import replace
        with self.owner.lock:
            job=self.owner.get(pid,rid);self.verify(job)
            if job['status']!='done' or job.get('adopted_revision') or job['stale']:raise ProjectConflict('请编辑当前尚未采用的草案')
            state=job['result']
            if body.get('draft_revision')!=state['draft_revision']:raise ProjectConflict('草案已变化，请重新打开更换画面')
            project,items=self.replacement_project(job,body.get('choices',{}))
            with self.store.connect() as db:shots=replace(self.projects,db,project,body,state['context'])
            target=next(i for i in items if i['id']==body.get('shot_id') or i.get('editor_shot_id')==body.get('shot_id'))
            changed=[s for s in shots if target['start_ms']<=s['start_ms'] and s['end_ms']<=target['end_ms']]
            replacements=[]
            for s in changed:
                option=copy.deepcopy(s['options'][0])
                replacements.append(dict(option,id=s['id'],kind='shot',start_ms=s['start_ms'],end_ms=s['end_ms'],duration_ms=s['end_ms']-s['start_ms'],phase=s.get('phase'),text_ids=target.get('text_ids',[]),alternatives=[]))
            index=items.index(target);items[index:index+1]=replacements
            validate_timeline(items,project['duration_ms'])
            gaps=[i for i in items if i['kind']=='gap'];state.update(items=items,shots=[i for i in items if i['kind']=='shot'],gaps=gaps,
                matched_count=sum(i['kind']=='shot' for i in items),gap_count=len(gaps),shortage_ms=sum(i['duration_ms'] for i in gaps),plan_complete=not gaps,draft_revision=state['draft_revision']+1)
            if not gaps:state['unresolved_issues']=[]
            if state.get('ending') and target['end_ms']==project['duration_ms']:
                state['ending'].update(clip_id=items[-1].get('clip_id'),protected=True)
            for group in state.get('recommendations',[]):group['used_item_ids']=[i['id'] for i in items if i['kind']=='shot' and group['unit_id'] in i.get('text_ids',[])]
            self.owner.update(rid,'done','当前镜头替换已保存',state)
            return self.owner.get(pid,rid)

    def start(self,pid,body):
        from app.video.video_visual_planning import request_key
        key=request_key(body.get('request_id'));ids=body.get('asset_ids');k=integer(body.get('top_k',5),'Top-K',1,10)
        if not isinstance(ids,list) or not 1<=len(ids)<=10000 or any(not isinstance(x,str) or not x for x in ids) or len(set(ids))!=len(ids):raise ValueError('请选择有效素材范围')
        brief=body.get('brief','')
        if not isinstance(brief,str) or len(brief)>2000:raise ValueError('画面要求无效')
        mode=body.get('retrieval_mode','dual')
        if mode not in ('dual','usage_only'):raise ValueError('召回方式无效')
        replace=body.get('replace_unlocked',True)
        if type(replace) is not bool:raise ValueError('匹配范围无效')
        identity=dict(asset_ids=ids,top_k=k,brief=brief,expected_revision=body.get('expected_revision'),retrieval_mode=mode,replace_unlocked=replace,matching_profile='fast')
        with self.owner.lock:
            with self.store.connect() as db:old=db.execute('SELECT id,input_json FROM video_visual_plan_runs WHERE project_id=? AND request_id=?',(pid,key)).fetchone()
            if old:
                if json.loads(old['input_json']).get('request')!=identity:raise ProjectConflict('同一请求ID不能用于不同匹配参数')
                return dict(plan_id=old['id'],reused=True)
            active=self.owner.active_plan(pid)
            if active:return active
            project=self.projects.get(pid)
            validate_store(project.get('store_id'));validate_template(project.get('template_id'))
            if integer(body.get('expected_revision'),'项目版本',1,2**63-2)!=project['revision']:raise ProjectConflict('项目已变化，请刷新')
            ids=matching_asset_ids(self.owner.raw.production,project,ids)
            fixed=[s for s in project['shots'] if s.get('selection') and (s.get('locked') or not replace)]
            for s in fixed:require_video_material(self.owner.raw.production.asset(s['selection']['asset_id']))
            if any(not owns(self.owner.raw.production.asset(s['selection']['asset_id']),project['store_id']) for s in fixed):raise ValueError('请先解锁或移除其他店铺的镜头')
            if sum(s['duration_ms'] for s in fixed)==project['duration_ms']:raise ValueError('全部镜头已锁定或保留，请先解锁需要重新匹配的镜头')
            model=self.owner.llm.get()
            if not model.get('has_api_key'):raise ValueError('请先配置模型服务')
            rid=uid();stamp=now();inp=dict(algorithm_version=VERSION,matching_profile='fast',project=project,asset_ids=ids,source_orientation=source_orientation(project),top_k=k,brief=brief,retrieval_mode=mode,fixed=fixed,request=identity)
            with self.store.connect(True) as db:
                db.execute('INSERT INTO video_visual_plan_runs VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(rid,pid,project['revision'],key,dumps(model),dumps(inp),'queued','等待快速匹配','{}',None,stamp,stamp))
            self.owner.futures[rid]=self.owner.executor.submit(self.owner.execute,pid,rid)
            return dict(plan_id=rid,reused=False)

    def verify(self,job):
        if self.projects.get(job['project_id'])['revision']!=job['revision']:raise ProjectConflict('项目已变化，请重新匹配')

    def recover_assembly(self,project,context,fixed,top_k,existing=None):
        """Keep real media/provenance; relax quality policy after a planner error."""
        from app.video.video_copy_story import parse
        catalog=[]
        for original in context.get('catalog',[]):
            if first_person(original):continue
            c=copy.deepcopy(original)
            c.update(selected_use_id=None,matched_uses=[],content_group_id=c['clip_id'],content_conflicts=[])
            catalog.append(c)
        if existing:
            preserved=[];original={s['id']:s for s in fixed}
            for item in existing['items']:
                if item['kind']=='fixed':preserved.append(copy.deepcopy(original[item['editor_shot_id']]))
                elif item['kind']=='shot':
                    preserved.append(dict(id=item['id'],clip_id=item['clip_id'],start_ms=item['start_ms'],end_ms=item['end_ms'],locked=True,
                        selection=dict(asset_id=item['asset_id'],source_start_ms=item['source_start_ms'],source_end_ms=item['source_end_ms'],playback_rate=item.get('playback_rate',1),
                            asset=dict(fingerprint=item['fingerprint'],metadata=dict(duration_ms=item['source_duration_ms'])))))
            fixed=preserved
        used_assets={s['selection']['asset_id'] for s in fixed if s.get('selection')}
        ordered=sorted(catalog,key=lambda c:c['asset_id'] in used_assets)
        response=dict(paragraphs=[dict(candidates=[dict(clip_id=c['clip_id'],duration_ms=6000) for c in ordered])])
        units,pools=parse(project,response,catalog)
        for rows in pools.values():
            for c in rows:c.update(selected_use_id=None,matched_uses=[])
        result=assemble(project,units,pools,catalog,fixed=fixed,top_k=top_k)
        context.update(units=units,pools=pools,catalog=catalog,preferences={})
        context.setdefault('recovery_notes',[]).append('assembly_local_recovery')
        return result

    def execute(self,pid,rid):
        job=self.owner.get(pid,rid);inp=job['input'];state=job['result'];folder=self.root/rid;folder.mkdir(exist_ok=True);started=time.monotonic()
        from app.video.video_product_sequence import build, SequenceUnavailable
        def stage(label):self.owner.update(rid,'running',label,state)
        try:
            self.verify(job)
            if 'context' in state and any(first_person(c) for c in state['context'].get('catalog',[])):state.pop('context')
            if 'context' not in state:
                context=self.retrieval.run(dict(inp['project'],_selection_seed=rid),inp['asset_ids'],inp['retrieval_mode'],inp['top_k'],inp['brief'],job['model'],folder,stage)
                context.update(top_k=inp['top_k'],preferences={},script=inp['project']['script'],duration_ms=inp['project']['duration_ms'],store_id=inp['project'].get('store_id'),template_id=inp['project'].get('template_id'))
                state['context']=context
            context=state['context'];stage('组合多个片段并检查完整时长')
            if not inp['fixed']:
                result=build(inp['project'],context,inp['top_k'],strict=True)
                context['sequence_rule']=result['sequence_rule']
            else:
                raise SequenceUnavailable('重新按套匹配前，请解锁本项目的保留镜头')
            state.update(result,calls=context['calls'],asset_failures=context['asset_failures'],warnings=context['warnings'],online_image_calls=0,draft_revision=1,elapsed_ms=round((time.monotonic()-started)*1000))
            self.verify(job)
            self.owner.update(rid,'done','Top-'+str(inp['top_k'])+' 与完整推荐已生成' if result['plan_complete'] else '配画草案已生成，待补 '+str(round(result['shortage_ms']/1000,3))+' 秒可用素材',state)
        except ProjectConflict:
            self.owner.update(rid,'interrupted','项目已更新，原版本任务已保留',state)
        except SequenceUnavailable as exc:
            self.owner.update(rid,'failed','缺少符合顺序的同套素材',state,error=str(exc))
        except ModelUnavailable as exc:
            self.owner.update(rid,'failed','模型返回不可用，已完成步骤保留',state,error=str(exc).splitlines()[0][:400])
        except Exception as exc:
            self.owner.update(rid,'failed','同套剪辑生成失败',state,error=str(exc).splitlines()[0][:400])

    def recompose(self,pid,rid,body):
        """废案：整阶段重新组装，正式更换画面入口为replace_shot。"""
        with self.owner.lock:
            job=self.owner.get(pid,rid);self.verify(job)
            if job['input'].get('algorithm_version')!=VERSION:raise ValueError('旧版草案请重新快速匹配后调整段落组合')
            if job['status']!='done' or job.get('adopted_revision'):raise ProjectConflict('请编辑尚未采用的匹配草案')
            state=job['result']
            if body.get('draft_revision')!=state['draft_revision']:raise ProjectConflict('草案已在其他页面调整，请刷新')
            context=state['context']
            if context.get('sequence_rule'):
                raise ValueError('同套草案请使用同一衣物与动作的替换素材')
            preferences=copy.deepcopy(context.get('preferences',{}));preferences[body.get('unit_id')]=body.get('candidate_ids')
            result=assemble(job['input']['project'],context['units'],context['pools'],context['catalog'],preferences,job['input']['fixed'],context['top_k'])
            context['preferences']=preferences;state.update(result,draft_revision=state['draft_revision']+1)
            self.owner.update(rid,'done','段落组合已更新' if result['plan_complete'] else '素材时长不足',state)
            return self.owner.get(pid,rid)

    def apply(self,pid,rid,body):
        from app.video.video_visual_planning import request_key
        key=request_key(body.get('request_id'))
        with self.store.connect(True) as db:
            event=db.execute('SELECT body FROM video_visual_plan_events WHERE project_id=? AND request_id=?',(pid,key)).fetchone()
            if event:
                old=json.loads(event['body'])
                if old['plan_id']!=rid or old['request']!=body:raise ProjectConflict('同一采用请求ID不能用于其他操作')
                return old['response']
            row=db.execute("SELECT * FROM video_visual_plan_runs WHERE id=? AND project_id=? AND status='done'",(rid,pid)).fetchone()
            if not row:raise ValueError('请先生成完成的匹配草案')
            project=self.projects._view(db,pid);state=json.loads(row['body']);inp=json.loads(row['input_json'])
            if inp.get('algorithm_version')!=VERSION:raise ProjectConflict('请重新匹配以应用视觉互斥和用途截取范围')
            if project['revision']!=row['revision'] or body.get('expected_revision')!=project['revision']:raise ProjectConflict('项目已变化，请重新匹配')
            if body.get('draft_revision',state['draft_revision'])!=state['draft_revision']:raise ProjectConflict('草案已更新，请刷新后采用')
            if not state['plan_complete']:raise ValueError('真实素材时长不足，请增加素材或调整预计时长')
            items=copy.deepcopy(state['items']);choices=body.get('choices',{})
            allowed={i['id'] for i in items if i['kind']=='shot'}
            if not isinstance(choices,dict) or any(k not in allowed for k in choices):raise ValueError('备选镜头引用无效')
            for i in items:
                if i['kind']!='shot':continue
                options=[copy.deepcopy(i),*i['alternatives']];n=choices.get(i['id'],0)
                if type(n) is not int or not 0<=n<len(options):raise ValueError('备选镜头不存在')
                chosen=options[n];i.update(chosen,playback_rate=chosen.get('playback_rate',1),alternatives=[o for j,o in enumerate(options) if j!=n])
            validate_timeline(items,project['duration_ms']);source_checks(self.projects,db,items,project.get('store_id'))
            shots=canonical(project,items,rid);editor.project_slots(db,project,shots)
            db.execute('UPDATE video_projects SET revision=revision+1,updated_at=? WHERE id=?',(now(),pid))
            updated=dict(project,revision=project['revision']+1);editor.save(db,updated,shots)
            context=copy.deepcopy(state['context']);context.update(recommendations=state['recommendations'],matching_profile='fast',plan_id=rid)
            save_context(db,updated,context);adopted=self.projects._view(db,pid)
            response=dict(project=adopted,applied_count=len(shots),slot_mapping=[])
            db.execute('INSERT INTO video_visual_plan_events VALUES(?,?,?,?,?,?,?)',(uid(),pid,rid,key,'apply',dumps(dict(plan_id=rid,request=body,response=response)),now()))
            return response
