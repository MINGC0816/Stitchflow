"""Shared V2 script understanding and vector candidate recall; no shot decisions."""
import copy
import json
import shutil
import threading
from pathlib import Path

from app.paths import PROMPTS_DIR
from app.production.production_store import uid
from app.production.production_intents import ranking_use
from app.reference_av.reference_experiences_v2 import digest
from app.shared.embedding_v2 import model_identity
from app.shared.vector_index_v2 import VERSION, documents_hash, IndexPendingError
from app.shared.visual_model import call_v2, text, v2_model_snapshot
from app.shared.whole_video_v2 import invalidate
from app.video.video_project_store import split_text, chars

MODES=('usage_only','dual')


def constraints_input(value):
    if not isinstance(value,list) or len(value)>20:raise ValueError('明确限制须为最多20条文本')
    result=[text(v,'明确限制',500) for v in value]
    if len(set(result))!=len(result):raise ValueError('明确限制重复')
    return result


def anchors(script,project_snapshot=None):
    text(script,'完整文案',12000)
    if project_snapshot is not None:
        if not isinstance(project_snapshot,dict):raise ValueError('项目快照须为对象')
        if project_snapshot.get('script',script)!=script:raise ValueError('项目快照与完整文案不一致')
        rows=project_snapshot.get('segments')
        if not isinstance(rows,list) or not rows:raise ValueError('项目快照缺少原有段落')
    else:rows=[dict(id=f'S{i+1}',text=s) for i,s in enumerate(split_text(script))]
    result=[];cursor=0;elapsed=0;seen=set();count=chars(script)
    if not count:raise ValueError('文案没有有效字符')
    total=max(1,count*250)  # V2 video estimate: 4 effective characters / second.
    for row in rows:
        if not isinstance(row,dict):raise ValueError('原文段格式无效')
        sid=text(row.get('id'),'原文段ID',120);value=row.get('text')
        if sid in seen or not isinstance(value,str) or not value or script[cursor:cursor+len(value)]!=value:raise ValueError('原文段必须唯一并完整保持原文')
        if project_snapshot is not None:
            duration=row.get('duration_ms')
            if type(duration) is not int or duration<=0:raise ValueError('项目原段时长无效')
            end=elapsed+duration
            if row.get('start_ms',elapsed)!=elapsed or row.get('end_ms',end)!=end:raise ValueError('项目原段时间不连续')
        else:end=chars(script[:cursor+len(value)])*total//count
        result.append(dict(id=sid,text=value,start_char=cursor,end_char=cursor+len(value),start_ms=elapsed,end_ms=end))
        seen.add(sid);cursor+=len(value);elapsed=end
    if cursor!=len(script):raise ValueError('原文段未完整覆盖文案')
    if project_snapshot is not None and project_snapshot.get('duration_ms',elapsed)!=elapsed:raise ValueError('项目总时长与原段存储时长不一致')
    return result


def parse_units(body,script,segments):
    rows=body.get('units');result=[];cursor=0;positions={s['id']:i for i,s in enumerate(segments)}
    fields={'first_segment_id','last_segment_id','expression_intent','visual_requirement','usage_queries','visual_queries'}
    if set(body)!={'units'} or not isinstance(rows,list) or not 1<=len(rows)<=len(segments):raise ValueError('表达单元列表无效')
    for row in rows:
        if not isinstance(row,dict) or set(row)!=fields:raise ValueError('表达单元字段无效')
        a,b=positions.get(row['first_segment_id']),positions.get(row['last_segment_id'])
        if a is None or b is None or a!=cursor or b<a:raise ValueError('表达单元须按顺序完整覆盖原段一次')
        queries={}
        for key,limit in (('usage_queries',4),('visual_queries',3)):
            values=row[key]
            if not isinstance(values,list) or len(values)>limit:raise ValueError('Query数量超限')
            values=[text(q,key,500) for q in values]
            if len(set(q.casefold() for q in values))!=len(values):raise ValueError('同方向Query重复')
            queries[key]=values
        start,end=segments[a]['start_char'],segments[b]['end_char'];unit_id=f'U{len(result)+1}'
        intent=text(row['expression_intent'],'表达意图',1200)
        result.append(dict(unit_id=unit_id,id=unit_id,first_segment_id=segments[a]['id'],last_segment_id=segments[b]['id'],
            segment_ids=[s['id'] for s in segments[a:b+1]],original_text=script[start:end],start_char=start,end_char=end,
            estimated_start_ms=segments[a]['start_ms'],estimated_end_ms=segments[b]['end_ms'],
            expression_intent=intent,intent=intent,visual_requirement=text(row['visual_requirement'],'画面表达要求',1600),**queries))
        cursor=b+1
    if cursor!=len(segments):raise ValueError('表达单元未覆盖文案尾部')
    return result


def overlap_groups(clips):
    """Connected high-overlap groups retain each original interval and identity."""
    parent={c['id']:c['id'] for c in clips}
    def find(x):
        while x!=parent[x]:parent[x]=parent[parent[x]];x=parent[x]
        return x
    assets={}
    for c in clips:assets.setdefault(c['asset_id'],[]).append(c)
    for rows in assets.values():
        rows=sorted(rows,key=lambda c:(c['start_ms'],c['end_ms'],c['id']))
        for i,a in enumerate(rows):
            for b in rows[i+1:]:
                if b['start_ms']>=a['end_ms']:break
                short=min(a['end_ms']-a['start_ms'],b['end_ms']-b['start_ms'])
                intersection=min(a['end_ms'],b['end_ms'])-max(a['start_ms'],b['start_ms'])
                if short>0 and intersection/short>=.8:
                    x,y=find(a['id']),find(b['id']);parent[max(x,y)]=min(x,y)
    return {cid:'O:'+find(cid) for cid in sorted(parent)}


def direction_order(lists):
    """Round robin query lists; similarity is local to a direction and query."""
    output=[];seen=set();positions=[0]*len(lists)
    while True:
        added=False
        for i,rows in enumerate(lists):
            while positions[i]<len(rows) and rows[positions[i]] in seen:positions[i]+=1
            if positions[i]<len(rows):
                cid=rows[positions[i]];positions[i]+=1;seen.add(cid);output.append(cid);added=True
        if not added:return output


def merge_order(usage,visual,groups,mode,limit=20):
    selected=[];seen=set();covered=set();events=[]
    def take(order,target,direction,unique_groups):
        added=0
        for cid in order:
            if len(selected)>=limit or added>=target:break
            if cid in seen or unique_groups and groups[cid] in covered:continue
            seen.add(cid);selected.append(cid);covered.add(groups[cid]);added+=1
            events.append(dict(clip_id=cid,direction=direction,group_pass='distinct' if unique_groups else 'additional_members'))
        return added
    take(usage,14 if mode=='dual' else limit,'usage',True)
    if mode=='dual':take(visual,6,'visual',True)
    # Remaining distinct groups precede any extra member of an already covered group.
    remaining=direction_order([usage,visual] if mode=='dual' else [usage])
    take(remaining,limit,'fill',True);take(remaining,limit,'fill',False)
    return selected,events


class ProductionRetrievalV2:
    def __init__(self,raw,llm):
        self.raw=raw.v2;self.production=raw.production;self.llm=llm
        self.root=raw.root/'retrieval';self.root.mkdir(exist_ok=True)
        self.units_lock=threading.RLock()

    def prompt_hashes(self):
        return {n:digest((PROMPTS_DIR/'video_match_v2'/n).read_text(encoding='utf8')) for n in ('script_units.md','candidate_text_filter.md')}

    def snapshot(self,asset_ids,mode):
        if mode not in MODES:raise ValueError('retrieval_mode须为usage_only或dual')
        if asset_ids is not None and (not isinstance(asset_ids,list) or len(asset_ids)>10000 or any(not isinstance(a,str) or not a for a in asset_ids) or len(set(asset_ids))!=len(asset_ids)):raise ValueError('素材范围无效')
        selected=self.raw.selected(asset_ids);failures=[]
        ids=asset_ids
        if ids is None:
            with self.production.store.connect() as db:ids=[r[0] for r in db.execute('SELECT id FROM video_assets ORDER BY id')]
        for aid in ids:
            try:
                a=self.production.asset(aid)
                if a['status']!='ready':reason='source_missing'
                elif aid not in selected:reason='no_current_v2_analysis_or_source_changed'
                else:continue
            except LookupError:reason='asset_not_found'
            failures.append(dict(asset_id=aid,reason=reason))
        kinds=['raw_usage']+(['raw_visual'] if mode=='dual' else [])
        for job in selected.values():
            if any(k not in job['result']['input']['enabled_indexes'] for k in kinds):raise ValueError('所选素材未启用请求方向，请显式选择usage_only或更新相应索引')
        config=self.raw.client.snapshot();docs={};gens={}
        for kind in kinds:
            docs[kind]=self.raw.documents(kind);active=self.raw.index.active(kind)
            if docs[kind] or active:
                active=self.raw.index.checked_generation(kind,docs[kind],config)
                gens[kind]=active['generation_id']
            else:gens[kind]=None
        allowed=set(selected)
        clips=self.raw.clips(list(allowed));by_id={c['id']:c for c in clips}
        return dict(docs=docs,config=config,generations=gens,clips=by_id,asset_failures=failures,
                    allowed_documents={k:[d['document_id'] for d in ds if d['asset_or_video_id'] in allowed] for k,ds in docs.items()})

    def check_snapshot(self,snapshot,asset_ids,mode):
        current=self.snapshot(asset_ids,mode)
        if (current['generations']!=snapshot['generations'] or current['config']!=snapshot['config']
                or {k:documents_hash(v) for k,v in current['docs'].items()}!={k:documents_hash(v) for k,v in snapshot['docs'].items()}):
            raise IndexPendingError('召回期间Raw源、索引或Embedding配置变化，请重新召回')

    def model_call(self,task,prompt,payload,model,directory,parser):
        instruction=(PROMPTS_DIR/'video_match_v2'/prompt).read_text(encoding='utf8')
        body,metric=call_v2(self.llm,task,instruction,payload,model,directory)
        try:parsed=parser(body)
        except Exception:invalidate(directory,metric);raise
        return parsed,metric

    def recall_unit(self,unit,snapshot,mode,excluded):
        clips=snapshot['clips'];groups=overlap_groups(list(clips.values()));hits={};trace={};orders={}
        for direction,kind,queries,initial in (('usage','raw_usage',unit['usage_queries'],30),('visual','raw_visual',unit['visual_queries'] if mode=='dual' else [],20)):
            if not queries or not snapshot['allowed_documents'][kind]:orders[direction]=[];trace[direction]=dict(queries=queries,attempts=[]);continue
            vectors=self.raw.client.embed(queries,query=True,snapshot=snapshot['config']);size=len(snapshot['allowed_documents'][kind]);attempts=[]
            depths=[min(initial,size)]
            if direction=='usage':depths+= [min(n,size) for n in (60,120) if min(n,size)>depths[-1]]
            results=[]
            for depth in dict.fromkeys(depths):
                results=self.raw.index.search(kind,vectors,snapshot['docs'][kind],snapshot['config'],depth,allowed_document_ids=snapshot['allowed_documents'][kind])
                attempts.append(dict(depth=depth,results=copy.deepcopy(results)))
                references=[r['metadata']['analysis_id']+':'+r['metadata']['clip_id'] for rows in results for r in rows]
                eligible=[cid for cid in references if cid in clips and (unit['unit_id'],cid,clips[cid]['fingerprint']) not in excluded]
                assets=[clips[cid]['asset_id'] for cid in eligible]
                duplicated=len(set(eligible))<len(eligible)/2
                concentrated=bool(assets) and max(assets.count(a) for a in set(assets))/len(assets)>=.8
                if direction!='usage' or len(set(eligible))>=20 and not duplicated and not concentrated:break
            lists=[]
            for qi,rows in enumerate(results):
                per_query={}
                for rank,row in enumerate(rows):
                    meta=row['metadata'];cid=meta['analysis_id']+':'+meta['clip_id']
                    if cid not in clips or (unit['unit_id'],cid,clips[cid]['fingerprint']) in excluded:continue
                    entry=hits.setdefault(cid,dict(uses={},queries=[]))
                    query_hit=dict(direction=direction,query_index=qi,query=queries[qi],similarity=row['score'],document_id=row['document_id'],rank=rank+1)
                    entry['queries'].append(query_hit)
                    if direction=='usage':
                        use=meta['matching_use'];key=use['use_id'];saved=entry['uses'].setdefault(key,dict(use,hits=[]))
                        saved['hits'].append(query_hit)
                    per_query[cid]=max(per_query.get(cid,float('-inf')),row['score'])
                lists.append(sorted(per_query,key=lambda c:(-per_query[c],c)))
            orders[direction]=direction_order(lists);trace[direction]=dict(queries=queries,attempts=attempts,round_robin_order=orders[direction])
        order,events=merge_order(orders['usage'],orders['visual'],groups,mode)
        candidates=[]
        for cid in order:
            c=clips[cid];entry=hits[cid];uses=list(entry['uses'].values());directions=list(dict.fromkeys(h['direction'] for h in entry['queries']))
            candidate={k:copy.deepcopy(c[k]) for k in ('analysis_id','asset_id','asset_name','fingerprint','start_ms','end_ms','visual_content','preprocess_id','start_frame_id','end_frame_id','source_duration_ms')}
            candidate.update(unit_id=unit['unit_id'],clip_id=cid,matched_uses=uses,matched_queries=entry['queries'],
                direction_scores={d:max(h['similarity'] for h in entry['queries'] if h['direction']==d) for d in directions},
                suitable_contents=[{k:v for k,v in u.items() if k!='hits'} for u in uses],
                quality_observations=c.get('quality_observations',[]),experience_ids=sorted({e for u in uses for e in u['experience_ids']}),
                experiences=c.get('experiences',[]),overlap_group=groups[cid],recall_sources=directions,
                text_filter_state='pending',reason='向量召回候选，待文本初筛及视觉核验')
            candidates.append(candidate)
        trace.update(merge_events=events,selected_clip_ids=order,overlap_groups={c:groups[c] for c in hits},
                     excluded_associations=[list(x) for x in sorted(excluded) if x[0]==unit['unit_id']])
        return candidates,trace

    def filter_candidates(self,script,brief,units,candidates,constraints,model,directory):
        calls=[];decisions=[];by_unit={u['unit_id']:u for u in units}
        for offset in range(0,len(candidates),40):
            batch=candidates[offset:offset+40];expected={(c['unit_id'],c['clip_id']) for c in batch}
            def parse(body):
                rows=body.get('decisions');seen=set();result=[]
                if set(body)!={'decisions'} or not isinstance(rows,list) or len(rows)!=len(expected):raise ValueError('文本初筛须覆盖每个候选关联一次')
                for row in rows:
                    if not isinstance(row,dict) or set(row)!={'unit_id','clip_id','keep','reason'}:raise ValueError('文本初筛字段无效')
                    key=(row['unit_id'],row['clip_id'])
                    if key not in expected or key in seen or type(row['keep']) is not bool:raise ValueError('文本初筛引用、布尔值或重复关联无效')
                    result.append(dict(row,reason=text(row['reason'],'初筛依据',1600)));seen.add(key)
                return result
            payload=dict(script=script,brief=brief,explicit_constraints=constraints,
                units=[by_unit[x] for x in dict.fromkeys(c['unit_id'] for c in batch)],
                candidates=[dict({k:c[k] for k in ('unit_id','clip_id','visual_content','asset_name')},
                                 matched_uses=[ranking_use(u) for u in c['matched_uses']]) for c in batch])
            rows,metric=self.model_call('v2.retrieval.text_filter','candidate_text_filter.md',payload,model,directory,parse)
            decisions.extend(rows);calls.append(metric)
        indexed={(d['unit_id'],d['clip_id']):d for d in decisions};kept=[]
        for c in candidates:
            d=indexed[(c['unit_id'],c['clip_id'])];c.update(text_filter_state='kept' if d['keep'] else 'excluded',reason=d['reason'])
            if d['keep']:kept.append(c)
        return kept,decisions,calls

    def retrieve_candidates(self,script,brief,asset_ids=None,retrieval_mode='dual',project_snapshot=None,*,explicit_constraints=None,model=None,directory=None,checkpoint=None):
        text(brief,'用户要求',4000,empty=True);constraints=constraints_input([] if explicit_constraints is None else explicit_constraints)
        segments=anchors(script,project_snapshot);snapshot=self.snapshot(asset_ids,retrieval_mode)
        model=model or self.llm.get();directory=Path(directory or self.root/uid());prompts=self.prompt_hashes()
        signature=digest(dict(version=VERSION,script=script,brief=brief,segments=segments,constraints=constraints,
            asset_ids=asset_ids,mode=retrieval_mode,model=v2_model_snapshot(model),prompts=prompts,
            generations=snapshot['generations'],embedding=model_identity(snapshot['config'])))
        saved=directory/'steps.json';steps={}
        if saved.exists():
            prior=json.loads(saved.read_text(encoding='utf8'))
            if prior.get('input_key')==signature:steps=prior
        if not steps.get('units'):
            payload=dict(script=script,brief=brief,explicit_constraints=constraints,segments=segments,
                project_duration_ms=segments[-1]['end_ms'],available_assets=[dict(asset_id=aid,asset_name=next(c['asset_name'] for c in snapshot['clips'].values() if c['asset_id']==aid),clip_count=sum(c['asset_id']==aid for c in snapshot['clips'].values())) for aid in sorted({c['asset_id'] for c in snapshot['clips'].values()})])
            # Understanding is shared across modes; retrieval/index changes do not rewrite the original units.
            unit_directory=self.root/'units'/digest(dict(payload=payload,model=v2_model_snapshot(model),prompt=prompts['script_units.md']))
            with self.units_lock:
                units,metric=self.model_call('v2.retrieval.units','script_units.md',payload,model,unit_directory,lambda b:parse_units(b,script,segments))
                directory.mkdir(parents=True,exist_ok=True)
                shutil.copy2(unit_directory/(metric['request_sha256'][:32]+'.json'),directory/(metric['request_sha256'][:32]+'.json'))
            steps=dict(input_key=signature,units=units,calls=[metric]);directory.mkdir(parents=True,exist_ok=True)
            saved.write_text(json.dumps(steps,ensure_ascii=False),encoding='utf8')
        units=copy.deepcopy(steps['units']);calls=list(steps['calls']);traces=[];candidates=[]
        if checkpoint:checkpoint(dict(version=VERSION,input_key=signature,units=units,calls=calls,stage='units_ready'))
        for unit in units:
            recalled,trace=self.recall_unit(unit,snapshot,retrieval_mode,set());candidates.extend(recalled);traces.append(dict(unit_id=unit['unit_id'],**trace))
        recalled=copy.deepcopy(candidates)
        candidates,decisions,metrics=self.filter_candidates(script,brief,units,candidates,constraints,model,directory);calls.extend(metrics)
        self.check_snapshot(snapshot,asset_ids,retrieval_mode)
        if v2_model_snapshot(self.llm.get())!=v2_model_snapshot(model) or self.prompt_hashes()!=prompts:raise ValueError('召回期间模型或提示词变化')
        for unit in units:unit['candidates']=[c for c in candidates if c['unit_id']==unit['unit_id']]
        return dict(version=VERSION,input_key=signature,retrieval_mode=retrieval_mode,units=units,candidates=candidates,
            retrieval_trace=dict(units=traces,recalled_candidates=recalled,text_decisions=decisions),asset_failures=snapshot['asset_failures'],
            index_generations=snapshot['generations'],embedding_identity=model_identity(snapshot['config']),prompt_hashes=prompts,calls=calls,
            asset_ids=asset_ids,explicit_constraints=constraints,clip_count=len(snapshot['clips']),matched_count=sum(bool(u['candidates']) for u in units),stage='candidates_ready')

