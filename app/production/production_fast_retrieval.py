"""Store/template selection. Archived intent retrieval stays available for reference.

正式：run -> local diverse candidates -> one copy-led story planning call.
废案：run_archived -> units -> vector_pools -> semantic ranking.
See docs/video_match_v2/ARCHIVED_DESIGNS.md.
"""
import copy
import json
import re
from pathlib import Path

from app.paths import PROMPTS_DIR
from app.production.production_retrieval_v2 import anchors,parse_units,direction_order,merge_order,overlap_groups
from app.reference_av.reference_experiences_v2 import digest
from app.shared.visual_model import call_v2
from app.production.production_intents import ranking_use
from app.production.production_intents import clean_prose
from app.production.production_visual_layout import load as load_layout,projection
from app.video import video_story_template as story
from app.video.video_fast_matching import source_ranges


def transport_interrupted(error):
    text = str(error).lower()
    return any(mark in text for mark in (
        'curl 28', 'timed out', '传输完成前中断', '流式连接在结果生成完毕前中断',
        'broken pipe', 'connection reset', '等待模型响应超过',
    ))


def previous_transport_failure(directory):
    for path in directory.glob('*.json'):
        try:
            record = json.loads(path.read_text(encoding='utf-8'))
        except (ValueError, OSError):
            continue
        if (record.get('status') == 'failed'
                and record.get('metadata', {}).get('task') == 'v2.template.rank'
                and transport_interrupted(record.get('error', ''))):
            return True
    return False


class ModelUnavailable(RuntimeError):
    """The model service did not provide a usable response."""


def tokens(value):
    words=re.findall(r'[a-z0-9]+|[\u4e00-\u9fff]',value.lower())
    return set(words)|{a+b for a,b in zip(words,words[1:])}


def lexical(unit,clips):
    query=tokens(unit['original_text']+' '+unit['expression_intent']+' '+unit['visual_requirement'])
    return sorted(clips,key=lambda c:(-len(query&tokens(c['visual_content']+' '+' '.join(u['content'] for u in c['suitable_contents']))),c['clip_id']))


def unique_order(clips):
    result=[]
    for c in clips:
        if any(c['asset_id']==p['asset_id'] and min(c['end_ms'],p['end_ms'])-max(c['start_ms'],p['start_ms'])>=.8*min(c['end_ms']-c['start_ms'],p['end_ms']-p['start_ms']) for p in result):continue
        result.append(c)
    return result


def _has_role(clip):
    """True when offline analysis actually classified this clip."""
    try:
        from app.video.video_product_sequence import stage as sequence_stage
        from app.video.video_story_template import display_kind
        return bool(sequence_stage(clip)) or bool(display_kind(clip))
    except Exception:
        return True


class FastRetrieval:
    def __init__(self,owner):self.owner=owner;self.raw=owner.raw;self.llm=owner.llm

    def template_pools_archived(self,units,catalog,k):
        """废案：先截前12条、模型排序后去重；现由balanced_pool分配源视频名额。"""
        return {u['unit_id']:[dict(c,matched_uses=[],matched_queries=[],recall_sources=['template'],reason='按模板阶段选择连贯画面',relation='support') for c in story.candidates(u,catalog)[:max(12,k)]] for u in units}

    def catalog(self,ids):
        """Read each offline job once; hash only adopted sources, not the entire library repeatedly."""
        from app.video.video_matching_policy import first_person
        from app.production.material_catalog import clip_reviews, overlay, asset_scene_labels
        allowed=set(ids);clips=[];all_clips=[];jobs={};failures=[];signatures={}
        layout=load_layout(self.raw.root)
        with self.raw.store.connect() as db:
            reviews=clip_reviews(db)
            rows=db.execute("SELECT id,asset_id,fingerprint,body FROM production_visual_runs WHERE version='v2.0.raw' AND status='done' ORDER BY created_at DESC,rowid DESC").fetchall()
        for row in rows:
            aid=row['asset_id']
            if aid in jobs:continue
            try:
                asset=self.raw.production.asset(aid)
                if first_person(asset) or asset['metadata'].get('perspective')=='pending':continue
                if asset['status']!='ready' or row['fingerprint']!=asset['fingerprint']:continue
                body=json.loads(row['body']);duration=asset['metadata'].get('duration_ms',0)
                source=self.raw.production.path(asset['path']);stat=source.stat()
                projected=[]
                for c in body.get('clips',[]):
                    c=overlay(c,reviews.get((row['id'],c['clip_id'])))
                    if c is None:continue
                    c['outfit_styles'] = list(dict.fromkeys(
                        (c.get('outfit_styles') or []) + asset_scene_labels(asset.get('tags') or [])))
                    source_duration=c.get('source_duration_ms') or duration
                    start=max(0,int(c['start_ms']));end=min(int(c['end_ms']),int(source_duration))
                    if end<=start:continue
                    entry=dict(c,id=row['id']+':'+c['clip_id'],clip_id=row['id']+':'+c['clip_id'],analysis_id=row['id'],
                        store_id=asset.get('store_id'),source_directory=asset['metadata'].get('source_directory',''),asset_tags=list(asset.get('tags') or []),
                        asset_id=aid,asset_name=asset['name'],fingerprint=row['fingerprint'],start_ms=start,end_ms=end,source_duration_ms=int(source_duration),
                        visual_content=c.get('visual_content',''),suitable_contents=c.get('suitable_contents',[]),
                        quality_observations=body.get('quality_observations',[]))
                    projected.append(projection(entry,layout))
                jobs[aid]=dict(id=row['id'],body=body,clips=projected)
                all_clips.extend(projected)
                if aid in allowed:
                    clips.extend(projected);signatures[aid]=dict(path=asset['path'],fingerprint=row['fingerprint'],size=stat.st_size,mtime_ns=stat.st_mtime_ns)
            except (ValueError,KeyError,LookupError,OSError):continue
        for aid in ids:
            try:
                asset=self.raw.production.asset(aid)
                if first_person(asset) or asset['metadata'].get('perspective')=='pending' or asset['status']!='ready':
                    continue
                fingerprint=asset['fingerprint']
                source_id='reviewed:'+fingerprint
                confirmed=[(key,r) for (ref,key),r in reviews.items() if ref==source_id and r['status']=='approved']
                if not confirmed:
                    continue
                source=self.raw.production.path(asset['path'])
                stat=source.stat()
                for key,review in confirmed:
                    cid=source_id+':'+key
                    styles = list(dict.fromkeys(
                        (review.get('outfit_styles') or []) + asset_scene_labels(asset.get('tags') or [])))
                    clips.append(dict(review,id=cid,clip_id=cid,analysis_id=source_id,asset_id=aid,
                                      asset_name=asset['name'],fingerprint=fingerprint,
                                      source_duration_ms=asset['metadata']['duration_ms'],
                                      store_id=asset['store_id'],outfit_styles=styles,
                                      visual_content=review['action'],suitable_contents=[]))
                signatures[aid]=dict(path=asset['path'],fingerprint=fingerprint,size=stat.st_size,mtime_ns=stat.st_mtime_ns)
            except (ValueError,KeyError,LookupError,OSError):
                continue
        for aid in ids:
            if aid not in signatures:failures.append(dict(asset_id=aid,reason='没有可用的现有离线分析或源文件已缺失'))
        return clips,all_clips,jobs,signatures,failures

    def cached_response(self,folder):
        """A retry restores its original response, independent of new usage history."""
        paths=sorted((folder/'calls').glob('*.json'),key=lambda p:p.stat().st_mtime_ns,reverse=True)
        entries=[]
        for path in paths:
            try:
                saved=json.loads(path.read_text(encoding='utf8'));meta=saved.get('metadata',{})
                if meta.get('task')!='v2.template.rank':continue
                value=saved.get('parsed')
                if not isinstance(value,dict):
                    raw=saved.get('response',{}).get('choices',[{}])[0].get('message',{}).get('content','')
                    try:value=json.loads(raw)
                    except (ValueError,TypeError):value={}
                if isinstance(value,dict) and (value or saved.get('status')=='done'):entries.append((saved.get('status')=='done',value,dict(meta,reused=True)))
            except (OSError,ValueError,TypeError,IndexError,AttributeError):continue
        if entries:
            _,response,meta=max(entries,key=lambda e:e[0]);return response,meta
        return None

    def units(self,p,brief,model,folder,calls,warnings):
        """废案：在线理解全文并按表达意图拆单元；当前模板流程直接使用stages。"""
        segments=anchors(p['script'],p)
        payload=dict(script=p['script'],brief=brief,explicit_constraints=[],segments=segments,project_duration_ms=p['duration_ms'],available_assets=[])
        if story.enabled(p):payload['video_template']=story.TEMPLATE
        try:
            prompt=(PROMPTS_DIR/'video_match_v2/script_units.md').read_text(encoding='utf8')
            response,m=call_v2(self.llm,'v2.retrieval.units',prompt,payload,model,folder/'calls')
            result=parse_units(response,p['script'],segments);calls.append(m);return story.stages(p,result) if story.enabled(p) else result
        except Exception:
            warnings.append('全文理解暂不可用，按已有文案段落继续匹配')
            units=[]
            for n,s in enumerate(segments):
                uid='U'+str(n+1);units.append(dict(unit_id=uid,id=uid,segment_ids=[s['id']],first_segment_id=s['id'],last_segment_id=s['id'],
                    original_text=s['text'],start_char=s['start_char'],end_char=s['end_char'],estimated_start_ms=s['start_ms'],estimated_end_ms=s['end_ms'],
                    expression_intent=s['text'],visual_requirement=s['text'],usage_queries=[s['text']],visual_queries=[s['text']]))
            return story.stages(p,units) if story.enabled(p) else units

    def vector_pools(self,units,catalog,all_clips,jobs,mode,warnings):
        """废案：用途/画面双向语义召回；原实现保留，正式模板入口采用阶段候选。"""
        by_id={c['clip_id']:c for c in catalog};orders={u['unit_id']:{} for u in units};docs={}
        hits={u['unit_id']:{} for u in units}
        try:
            config=self.raw.v2.client.snapshot()
            for direction,kind,key,depth in [('usage','raw_usage','usage_queries',30),('visual','raw_visual','visual_queries',20)]:
                if direction=='visual' and mode!='dual':continue
                entries=[]
                for c in all_clips:
                    job=jobs[c['asset_id']]
                    if kind not in job['body']['input'].get('enabled_indexes',[]):continue
                    # Preserve existing index document identities/metadata exactly.
                    original=next(x for x in job['body']['clips'] if job['id']+':'+x['clip_id']==c['clip_id'])
                    original=dict(original,source_duration_ms=c['source_duration_ms'])
                    meta=dict(original,id=c['clip_id'],fingerprint=c['fingerprint'],version='v2.0.raw',quality_observations=c['quality_observations'])
                    values=[(c['clip_id'],c['visual_content'],meta)] if direction=='visual' else [(c['clip_id']+':'+u['use_id'],u['content'],dict(meta,matching_use=u)) for u in c['suitable_contents']]
                    for did,text,metadata in values:entries.append(dict(document_id=did,source_run_id=c['analysis_id'],asset_or_video_id=c['asset_id'],clip_or_case_id=original['clip_id'],text=text,metadata=metadata))
                docs[kind]=sorted(entries,key=lambda d:(d['asset_or_video_id'],d['document_id']))
                # The old document order is source asset/clip order; checked_generation hashes content deterministically.
                self.raw.v2.index.checked_generation(kind,docs[kind],config)
                queries=list(dict.fromkeys(q for u in units for q in u[key]))
                if not queries:continue
                vectors=self.raw.v2.client.embed(queries,query=True,snapshot=config)
                allowed=[d['document_id'] for d in docs[kind] if d['asset_or_video_id'] in {c['asset_id'] for c in catalog}]
                results=self.raw.v2.index.search(kind,vectors,docs[kind],config,depth,allowed_document_ids=allowed)
                mapped={q:rows for q,rows in zip(queries,results)}
                for unit in units:
                    lists=[]
                    for q in unit[key]:
                        ids=[]
                        for r in mapped[q]:
                            m=r['metadata'];cid=m['analysis_id']+':'+m['clip_id']
                            if cid in by_id:
                                if cid not in ids:ids.append(cid)
                                entry=hits[unit['unit_id']].setdefault(cid,dict(uses={},queries=[]))
                                query_hit=dict(direction=direction,query=q,similarity=r['score'],document_id=r['document_id'])
                                entry['queries'].append(query_hit)
                                if direction=='usage':
                                    use=m['matching_use'];use_key=use.get('use_id',use.get('id'))
                                    use=next((u for u in by_id[cid]['suitable_contents'] if u['use_id']==use_key),use)
                                    saved=entry['uses'].setdefault(use_key,dict(copy.deepcopy(use),hits=[]))
                                    saved['hits'].append(query_hit)
                        lists.append(ids)
                    orders[unit['unit_id']][direction]=direction_order(lists)
        except Exception:
            warnings.append('向量索引暂不可用，使用已有描述进行文本召回，不重建离线索引')
        groups=overlap_groups([dict(c,id=c['clip_id']) for c in catalog]);pools={}
        for unit in units:
            directions=orders[unit['unit_id']];ids,_=merge_order(directions.get('usage',[]),directions.get('visual',[]),groups,mode)
            known=set(ids);rows=[by_id[cid] for cid in ids]
            rows.extend(c for c in lexical(unit,catalog) if c['clip_id'] not in known)
            candidates=[]
            rows=unique_order(rows)
            if unit.get('phase'):rows=story.candidates(unit,rows)
            for c in rows[:30]:
                entry=hits[unit['unit_id']].get(c['clip_id'],dict(uses={},queries=[]))
                candidates.append(dict(copy.deepcopy(c),matched_uses=list(entry['uses'].values()),
                    matched_queries=entry['queries'],recall_sources=list(dict.fromkeys(q['direction'] for q in entry['queries'])),
                    reason='根据已有画面描述、用途和文案相关性召回',relation='support'))
            pools[unit['unit_id']]=candidates
        return pools

    def rank(self,p,units,pools,k,model,folder,calls,warnings):
        prompt='template_rank_archived.md' if story.enabled(p) else 'fast_rank.md'
        instruction=(PROMPTS_DIR/'video_match_v2'/prompt).read_text(encoding='utf8')
        for offset in range(0,len(units),6):
            batch=units[offset:offset+6];catalog={c['clip_id']:c for u in batch for c in pools[u['unit_id']]}
            detailed={(c['clip_id'],v['use_id']) for u in batch for c in pools[u['unit_id']] for v in c.get('matched_uses',[])}
            group_field='content_group_id' if story.enabled(p) else 'visual_group_id'
            group_ids=list(dict.fromkeys(g for c in catalog.values() for g in [c.get(group_field),*[u.get(group_field) for u in c['suitable_contents']]] if g))
            labels={gid:'G'+str(i+1) for i,gid in enumerate(group_ids)}
            payload=dict(script=p['script'],video_template=story.TEMPLATE if story.enabled(p) else None,top_k=k,units=[dict(unit_id=u['unit_id'],phase=u.get('phase'),text=u['original_text'],intent=u['expression_intent'],visual_requirement=u['visual_requirement'],duration_ms=u['estimated_end_ms']-u['estimated_start_ms'],candidate_ids=[c['clip_id'] for c in pools[u['unit_id']]]) for u in batch],
                clips=[dict(clip_id=c['clip_id'],visual_content=c['visual_content'],
                    visual_group_id=labels.get(c.get(group_field)),visual_family=story.family(c),template_roles=c.get('template_roles',[]),
                    uses=[dict({key:value for key,value in ranking_use(u).items() if key!='experience_ids'} if (c['clip_id'],u['use_id']) in detailed else dict(use_id=u['use_id'],content=u['content']),visual_group_id=labels.get(u.get(group_field)),action_ranges=[[r['start_ms'],r['end_ms']] for r in u.get('action_ranges',[])[:1]]) for u in c['suitable_contents']],
                    duration_ms=c['end_ms']-c['start_ms'],recent_asset_usage=c.get('recent_asset_usage',0),recent_content_usage=c.get('recent_content_usage',0)) for c in catalog.values()])
            for unit in payload['units']:
                unit['matched_uses']=[dict(clip_id=c['clip_id'],use_ids=[u.get('use_id',u.get('id')) for u in c.get('matched_uses',[])]) for c in pools[unit['unit_id']]]
            try:
                response,m=call_v2(self.llm,'v2.template.rank' if story.enabled(p) else 'v2.fast.rank',instruction,payload,model,folder/'calls');calls.append(m)
                rankings=response.get('rankings');assert isinstance(rankings,list)
                seen_units=set()
                for row in rankings:
                    uid=row['unit_id'];assert uid in {u['unit_id'] for u in batch} and uid not in seen_units;seen_units.add(uid)
                    existing={c['clip_id']:c for c in pools[uid]};chosen=[];seen=set()
                    for choice in row['candidates']:
                        cid=choice['clip_id'];assert cid in existing and cid not in seen;seen.add(cid)
                        reason=choice.get('reason');assert isinstance(reason,str) and 0<len(reason)<=1000
                        reason=clean_prose(reason)[0] or '采用该片段的主体、动作与场景承接本段表达'
                        relation=choice.get('relation','support');assert relation in ('direct','support','atmosphere')
                        selected=choice.get('use_id')
                        assert selected is None or selected in {u['use_id'] for u in existing[cid]['suitable_contents']}
                        chosen.append(dict(existing[cid],reason=reason,relation=relation,selected_use_id=selected))
                    chosen.extend(c for c in pools[uid] if c['clip_id'] not in seen)
                    pools[uid]=unique_order(chosen)
            except Exception:warnings.append('阶段选材暂不可用，保留模板候选顺序' if story.enabled(p) else '部分候选排序暂不可用，保留文本召回顺序和完整候选')
        return pools

    # The provider aborts long pre-fills and the ranking prompt only emits ~9
    # clips per call, so shipping every candidate was ~100KB for little gain.
    # We trim the broad middle, never the beats the assembler needs later.
    CLIP_BUDGET = 36

    def budget_clips(self, rows, hook_ids=()):
        """Bound the candidate list while keeping every structurally required clip.

        Never dropped: reviewed 成套动作 (sequence_role), opening hooks the prompt
        reads by id, leaving beats the product sequence requires, and context
        footage used for the intro. The rest is capped, preserving the original
        order so planning sees the same shape it used to. When offline annotation
        is too coarse to classify a clip we keep it rather than guess.
        """
        from app.video.video_product_sequence import stage as sequence_stage
        hooks=set(hook_ids)

        def reused(clip):
            return bool(clip.get('recent_asset_usage') or clip.get('recent_content_usage'))

        def structural(clip):
            """Beats the assembler cannot do without, ignoring freshness."""
            if clip.get('sequence_role') or clip['clip_id'] in hooks:
                return True
            try:
                return sequence_stage(clip) in ('leave','opening')
            except Exception:
                return True

        def required(clip):
            # A stale clip is only kept ahead of fresh footage when nothing fresh
            # can cover the beat; otherwise the same opening/leaving footage
            # reappears in every video.
            return structural(clip) and not reused(clip)

        kept=[c for c in rows if required(c)]
        # Unclassified clips may be anything the assembler still needs.
        unclassified=[c for c in rows if not required(c) and not structural(c) and not _has_role(c)]
        kept.extend(unclassified)
        seen={c['clip_id'] for c in kept}
        order={c['clip_id']:n for n, c in enumerate(rows)}
        # Second pass: fresh footage fills the budget before stale footage does.
        for clip in rows:
            if len(kept) >= self.CLIP_BUDGET:break
            if clip['clip_id'] in seen or reused(clip):continue
            kept.append(clip);seen.add(clip['clip_id'])
        # Third pass: stale clips return only for beats nothing fresh can cover.
        # Filling spare budget with them is what made two videos identical.
        for clip in rows:
            if len(kept) >= self.CLIP_BUDGET:break
            if clip['clip_id'] in seen or not structural(clip):continue
            kept.append(clip);seen.add(clip['clip_id'])
        return sorted(kept, key=lambda c: order.get(c['clip_id'], 0))

    @staticmethod
    def ranking_payload(clip, group_labels, keys, pairs):
        """Only what the ranking prompt actually reads.

        The model answers with clip_id/use_id and never echoes the input back, so
        the long per-use prose (visual_basis, editing_method) and the bookkeeping
        fields (asset_id, recent_*_usage) stay local. Dropping them cuts the
        request ~27%, which matters because the provider aborts long pre-fills.
        """
        uses=[]
        for use in clip['suitable_contents']:
            entry=dict(use_id=use['use_id'],content=use['content'],
                       action_ranges=[list(span) for span in
                                      source_ranges(dict(clip,selected_use_id=use['use_id']),{})])
            # The prompt needs this guidance where in/out points are most sensitive:
            # the reviewed成套动作 (pull/fold/iron) and the service beat that closes
            # the story. Sending it for every display clip was 30KB of the request.
            if clip.get('sequence_role') or story.action_role(clip) in ('care','packing','checkout','handover'):
                if use.get('visual_basis'):entry['visual_basis']=use['visual_basis']
                if use.get('editing_method'):entry['editing_method']=use['editing_method']
            uses.append(entry)
        return dict(clip_id=clip['clip_id'],visual_content=clip['visual_content'],
            source_start_ms=clip['start_ms'],source_end_ms=clip['end_ms'],
            visual_family=story.family(clip),display_role=story.display_kind(clip),
            garment=clip.get('garment',{}),outfit_id=clip.get('outfit_id'),
            sequence_role=clip.get('sequence_role'),outfit_styles=clip.get('outfit_styles',[]),
            paired_candidates=pairs.get(clip['clip_id'],[]),
            visual_group_id=group_labels.get(clip.get('content_group_id')),
            conflicting_clip_ids=[keys[key] for key in clip.get('content_conflicts',[]) if key in keys],
            uses=uses)

    def reference_methods(self, project, brief, warnings):
        retrieval=getattr(getattr(self.owner,'reference',None),'retrieval',None)
        if retrieval is None:
            return []
        query=' '.join(filter(None,(project.get('source_title') or project.get('name'),brief,project['script'])))
        try:
            snapshot=retrieval.production_snapshot()
            result=retrieval.recall_for_production(
                [dict(query_id='copy',start_frame_id='F000001',end_frame_id='F000001',visual_query=query[:6000])],
                snapshot,limit_total=5,per_query=5)
            cases=result['experiences']
        except Exception:
            # A newly learned corpus can be searchable by text while its index is building.
            try:
                query_terms={term for term in tokens(query) if len(term)>1}
                def score(doc):
                    case=doc['metadata']
                    text=' '.join(str(case.get(key,'') or '') for key in
                                  ('experience_name','visual_method','reusable_experience'))
                    return len(query_terms & tokens(text))
                docs=retrieval.current_documents()
                cases=[doc['metadata'] for doc in sorted(docs,key=score,reverse=True)[:5] if score(doc)]
            except Exception:
                warnings.append('对标视频经验暂时无法读取，已根据本店素材独立匹配')
                return []
            if not cases:
                warnings.append('对标视频经验索引暂不可用，未找到适配的文字经验')
        return [dict(id=c['global_id'],name=c.get('experience_name'),
                     visual_method=c.get('visual_method'),editing_method=c.get('reusable_experience')) for c in cases]

    def run(self,p,ids,mode,k,brief,model,folder,checkpoint):
        """One streamed call plans copy-led paragraphs and their ordered footage."""
        if not story.enabled(p):raise ValueError('请选择视频模板后匹配')
        from app.video.video_material_diversity import recent_usage,annotate,balanced_pool
        from app.video.video_copy_story import parse
        from app.video.video_fast_matching import source_ranges
        calls=[];warnings=[]
        checkpoint('读取本店已有素材知识')
        catalog,_,_,signatures,failures=self.catalog(ids)
        usage=recent_usage(self.raw.store,p);catalog=[annotate(c,usage) for c in catalog]
        # Template roles collect reference footage; the whole copy determines
        # the actual paragraphs, boundaries and playback order.
        candidates={};story_catalog=story.story_footage(p,catalog)
        for unit in story.stages(p,[]):
            for c in balanced_pool(unit,story.candidates(unit,story_catalog,limit=None),max(12,k),p.get('_selection_seed',p['id'])):
                candidates.setdefault(c['clip_id'],c)
        targets=story.visual_targets(p)
        hook_unit=dict(phase='opening',estimated_start_ms=0,estimated_end_ms=targets['intro_ms'])
        hook_rows=balanced_pool(hook_unit,story.customer_candidates(story_catalog),12,p.get('_selection_seed',p['id']))
        for c in hook_rows:candidates.setdefault(c['clip_id'],c)
        if not candidates:candidates={c['clip_id']:c for c in catalog[:36]}
        # Give copy-specific footage its own quota before broad template candidates.
        focus=' '.join(filter(None,(p.get('source_title') or p.get('name'),brief,p['script'])))
        segments=p['segments']
        queries=[focus]+[s['text'] for s in segments if s.get('text')][:12]
        focused={}
        eligible=[c for c in story_catalog if story.action_role(c)!='parcel']
        for query in queries:
            unit=dict(original_text=query,expression_intent='',visual_requirement='')
            # Rank a fresh clip above an equally relevant recently used one, so
            # the same copy-matching footage does not win every customer story.
            ranked=sorted(unique_order(lexical(unit,eligible)),
                          key=lambda c:(1 if (c.get('recent_asset_usage') or c.get('recent_content_usage')) else 0))
            for c in ranked[:3]:
                focused.setdefault(c['clip_id'],c)
        focused=dict(list(focused.items())[:18])
        reviewed={c['clip_id']:c for c in story_catalog if c.get('sequence_role')}
        # Recently used reviewed clips stay available but must not crowd out fresh
        # footage: sort them last so budget_clips keeps the new ones.
        rows=list({**reviewed,**focused,**candidates}.values())
        rows.sort(key=lambda c:(1 if (c.get('recent_asset_usage') or c.get('recent_content_usage')) else 0))
        candidates.update(focused)
        from app.video.video_garment_sequence import pairing,presentation
        pairs=pairing(story_catalog);by_id={c['clip_id']:c for c in story_catalog}
        for c in list(rows):
            for paired in pairs.get(c['clip_id'],[])[:1]:
                companion=by_id[paired['clip_id']]
                if companion['clip_id'] not in candidates:candidates[companion['clip_id']]=companion;rows.append(companion)
        rows=self.budget_clips(rows,[c['clip_id'] for c in hook_rows])
        group_labels={c.get('content_group_id'):'G'+str(n+1) for n,c in enumerate(rows) if c.get('content_group_id')}
        keys={c.get('content_key',c['clip_id']):c['clip_id'] for c in rows}
        from app.video.video_product_sequence import outfit_style_weights
        methods=self.reference_methods(p,brief,warnings)
        payload=dict(script=p['script'],copy_title=p.get('source_title') or p.get('name'),brief=brief,
            requested_outfit_styles=outfit_style_weights(p),learned_visual_methods=methods,video_template=dict(story.TEMPLATE,visual_targets=targets),
            project_duration_ms=p['duration_ms'],hook_candidate_ids=[c['clip_id'] for c in hook_rows],
            segments=[dict(id=s['id'],text=s['text'],start_ms=s['start_ms'],end_ms=s['end_ms']) for s in p['segments']],
            clips=[self.ranking_payload(c,group_labels,keys,pairs) for c in rows])
        instruction=(PROMPTS_DIR/'video_match_v2/template_rank.md').read_text(encoding='utf8')
        checkpoint('结合整篇文案安排画面推进与收束')
        recovery_notes=[];cached=self.cached_response(folder);meta={}
        if cached:
            response,meta=cached;calls.append(meta);parse_catalog=catalog
            # Usage history rotates quotas; a cached, still-eligible opening
            # keeps its original footage while current source rules still apply.
            payload['hook_candidate_ids']=[c['clip_id'] for c in story.customer_candidates(catalog)]
        elif not rows:
            response={};parse_catalog=catalog;recovery_notes.append('local_footage_plan')
        else:
            def recover_transport():
                checkpoint('模型响应超时或连接中断，使用现有素材继续匹配')
                recovery_notes.append('transport_local_recovery')
                warnings.append('模型响应超时或连接中断，本次使用已有画面分析和文案规则匹配；同套顺序和素材校验照常执行。')
                return {}, catalog

            if previous_transport_failure(folder/'calls'):
                response,parse_catalog=recover_transport()
            else:
                try:
                    response,meta=call_v2(self.llm,'v2.template.rank',instruction,payload,model,folder/'calls')
                except Exception as exc:
                    if transport_interrupted(exc):
                        response,parse_catalog=recover_transport()
                    elif '模型流式响应的数据格式不正确' in str(exc):
                        checkpoint('流式响应异常，改用普通响应继续匹配')
                        try:
                            response,meta=call_v2(self.llm,'v2.template.rank',instruction,payload,model,folder/'calls',stream=False)
                        except Exception as fallback:
                            if not transport_interrupted(fallback):
                                raise ModelUnavailable(str(fallback)) from fallback
                            response,parse_catalog=recover_transport()
                        else:
                            recovery_notes.append('nonstream_retry')
                            calls.append(meta);parse_catalog=rows
                    else:
                        raise ModelUnavailable(str(exc)) from exc
                else:
                    calls.append(meta);parse_catalog=rows
        try:
            units,pools=parse(p,response,parse_catalog,hook_candidate_ids=payload['hook_candidate_ids'],require_ending=True,facts_catalog=catalog,visual_targets=targets)
        except Exception:
            units,pools=parse(p,{},catalog,hook_candidate_ids=payload['hook_candidate_ids'],require_ending=True,facts_catalog=catalog,visual_targets=targets);recovery_notes.append('plan_local_recovery')
        return dict(catalog=catalog,units=units,pools=pools,source_signatures=signatures,asset_failures=failures,
            calls=calls,warnings=warnings,online_image_calls=0,recent_usage=usage,recovery_notes=recovery_notes,reference_method_ids=[m['id'] for m in methods],prompt_hash=meta.get('prompt_sha256',digest(instruction)))

    def run_template_archived(self,p,ids,mode,k,brief,model,folder,checkpoint):
        """废案：本地固定三阶段，再排序补时长。见ARCHIVED_DESIGNS.md。"""
        if not story.enabled(p):raise ValueError('请选择视频模板后匹配')
        calls=[];warnings=[]
        from app.video.video_material_diversity import recent_usage,annotate,balanced_pool
        checkpoint('读取本店已有素材知识')
        catalog,_,_,signatures,failures=self.catalog(ids)
        usage=recent_usage(self.raw.store,p)
        catalog=[annotate(c,usage) for c in catalog]
        units=story.stages(p,[])
        checkpoint('按开头、主段、结尾准备候选')
        # 废案：按固定顺序先截前12条，再在排序后去重，会挤占不同源视频的名额。
        # 原实现见docs/video_match_v2/ARCHIVED_DESIGNS.md；当前先收拢同源范围再分配名额。
        pools={u['unit_id']:[dict(c,matched_uses=[],matched_queries=[],recall_sources=['template'],reason='按模板阶段选择连贯画面',relation='support') for c in balanced_pool(u,story.candidates(u,catalog,limit=None),max(12,k),p.get('_selection_seed',p['id']))] for u in units}
        checkpoint('按模板选择本店画面')
        pools=self.rank(p,units,pools,k,model,folder,calls,warnings)
        return dict(catalog=catalog,units=units,pools=pools,source_signatures=signatures,asset_failures=failures,calls=calls,warnings=warnings,online_image_calls=0,recent_usage=usage,prompt_hash=digest((PROMPTS_DIR/'video_match_v2/template_rank_archived.md').read_text(encoding='utf8')))

    def run_archived(self,p,ids,mode,k,brief,model,folder,checkpoint):
        """【废案】原逐句意图/双向召回流程，保留供查阅与研究。正式API使用run。"""
        calls=[];warnings=[]
        checkpoint('读取已有离线片段')
        catalog,all_clips,jobs,signatures,failures=self.catalog(ids)
        checkpoint('理解全文表达')
        units=self.units(p,brief,model,folder,calls,warnings)
        checkpoint('快速召回不同片段')
        pools=self.vector_pools(units,catalog,all_clips,jobs,mode,warnings)
        checkpoint('按段落排序 Top-'+str(k))
        pools=self.rank(p,units,pools,k,model,folder,calls,warnings)
        return dict(catalog=catalog,units=units,pools=pools,source_signatures=signatures,asset_failures=failures,calls=calls,warnings=warnings,
            online_image_calls=0,prompt_hash=digest((PROMPTS_DIR/'video_match_v2/fast_rank.md').read_text(encoding='utf8')))
