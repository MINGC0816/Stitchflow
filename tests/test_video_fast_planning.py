"""Fast online matching: no visual calls, variable lengths, unique full coverage."""
import copy
import json
import unittest

from app.production.production_store import uid,now,dumps
from app.production.production_visual import ProductionVisual
from app.video.video_visual_planning import VisualPlanning
from app.video.video_export import build_plan
from app.video.video_project_store import ProjectConflict
from app.video.video_fast_matching import assemble,union_length
from tests import test_video_project_stage3 as fixtures
from tests.test_vector_index_v2 import NumericClient


class FastModel:
    def __init__(self):
        self.calls=[];self.fail=False
    def get(self):return dict(base_url='http://fixture.invalid',model='fast-fixture',temperature=.3,max_tokens=8092,timeout_seconds=30,has_api_key=True)
    def chat(self,messages,**kwargs):
        self.assert_text(messages)
        assert kwargs.get('stream') is True
        p=json.loads(messages[1]['content'][0]['text']);self.calls.append(p)
        if self.fail:raise RuntimeError('fixture model unavailable')
        if p['task']=='v2.retrieval.units':
            segments=p['segments'];middle=max(1,len(segments)//2)
            groups=[segments[:middle],segments[middle:]] if len(segments)>1 else [segments]
            body=dict(units=[dict(first_segment_id=g[0]['id'],last_segment_id=g[-1]['id'],expression_intent='门店服务与服装展示',visual_requirement='细节、服务、氛围',usage_queries=['合成用途'],visual_queries=['合成画面']) for g in groups])
        elif p['task'] in ('v2.fast.rank','v2.template.rank'):
            uses={c['clip_id']:c['uses'] for c in p['clips']}
            if 'segments' in p:
                from app.video.video_story_template import stages
                units=stages(dict(segments=p['segments'],duration_ms=p['project_duration_ms']),[]) if len(p['segments'])>=3 else [dict(segment_ids=[s['id']],estimated_start_ms=s['start_ms'],estimated_end_ms=s['end_ms']) for s in p['segments']]
                all_clips=sorted(p['clips'],key=lambda c:c['clip_id'])
                anchor=min(all_clips,key=lambda c:c['source_end_ms']-c['source_start_ms'])
                ending_length=min(anchor['source_end_ms']-anchor['source_start_ms'],units[-1]['estimated_end_ms']-units[-1]['estimated_start_ms'])
                ordered=[c for c in all_clips if c is not anchor];spans=[];cursor=0
                for c in ordered:
                    end=cursor+c['source_end_ms']-c['source_start_ms'];spans.append((c,cursor,end));cursor=end
                paragraphs=[]
                for u in units:
                    a=u['estimated_start_ms'];b=u['estimated_end_ms']-(ending_length if u is units[-1] else 0)
                    primary=[(c,min(b,hi)-max(a,lo)) for c,lo,hi in spans if a<hi and lo<b]
                    seen={c['clip_id'] for c,_ in primary}
                    choices=primary+([(anchor,ending_length)] if u is units[-1] else [])+[(c,max(1,b-a)) for c in all_clips if c['clip_id'] not in seen and (c is not anchor or u is not units[-1])]
                    paragraphs.append(dict(first_segment_id=u['segment_ids'][0],last_segment_id=u['segment_ids'][-1],purpose='门店服务与服装展示',visual_progression='逐件展示后呈现整理成果',candidates=[dict(clip_id=c['clip_id'],use_id=uses[c['clip_id']][0]['use_id'] if uses[c['clip_id']] else None,duration_ms=length,reason='既有用途可承接表达') for c,length in choices]))
                body=dict(ending=dict(state='outfit_complete',purpose='以整理好的衣物回应本篇文案',clip_id=anchor['clip_id'],use_id=uses[anchor['clip_id']][0]['use_id'] if uses[anchor['clip_id']] else None),paragraphs=paragraphs)
            else:
                body=dict(rankings=[dict(unit_id=u['unit_id'],candidates=[dict(clip_id=cid,use_id=uses[cid][0]['use_id'] if uses[cid] else None,reason='既有用途可承接表达',relation='support') for cid in u['candidate_ids'][:p['top_k']]]) for u in p['units']])
        else:raise AssertionError('Unexpected model task '+p['task'])
        return dict(choices=[dict(finish_reason='stop',message=dict(content=json.dumps(body,ensure_ascii=False)))])
    @staticmethod
    def assert_text(messages):
        assert all(x.get('type')!='image_url' for m in messages for x in m['content'] if isinstance(m['content'],list))


class FastPlanningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):fixtures.Stage3.setUpClass.__func__(cls)
    def setUp(self):
        fixtures.Stage3.setUp(self);self.model=FastModel();self.raw=ProductionVisual(self.production,self.model);self.addCleanup(self.raw.close)
        create=self.store.create
        self.store.create=lambda body:create(dict(store_id='gaoxin',template_id='customer_story',**body))
        self.production.visual=self.raw;self.raw.v2.client=NumericClient()
        for n,asset in enumerate(self.assets):
            rid=uid();duration=asset['metadata']['duration_ms'];bounds=[0,3000,6000,9000,duration] if n==0 else [0,duration]
            clips=[]
            for i,(a,b) in enumerate(zip(bounds,bounds[1:])):
                clips.append(dict(clip_id='C'+str(i+1),analysis_id=rid,asset_id=asset['id'],start_ms=a,end_ms=b,source_duration_ms=duration,
                    visual_content='合成画面：店内服装与服务',suitable_contents=[dict(use_id='U1',content='合成用途',experience_ids=[],evidence_frame_ids=[])]))
            body=dict(input=dict(source_sha256=asset['fingerprint'],enabled_indexes=['raw_usage','raw_visual']),clips=clips,quality_observations=[])
            with self.production.store.connect(True) as db:
                metadata=dict(asset['metadata'],store_id='gaoxin');db.execute('UPDATE video_assets SET metadata=? WHERE id=?',(dumps(metadata),asset['id']))
                db.execute('INSERT INTO production_visual_runs(id,asset_id,fingerprint,version,model_json,status,stage,body,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)',(rid,asset['id'],asset['fingerprint'],'v2.0.raw',dumps(self.model.get()),'done','fixture offline',dumps(body),now(),now()))
        for kind in ('raw_usage','raw_visual'):self.raw.v2.index.build(kind,self.raw.v2.documents(kind),self.raw.v2.client)
        self.plans=VisualPlanning(self.store,self.raw,None,self.model);self.addCleanup(self.plans.close)
        self.project=self.store.create(dict(script='顾客来到门店。认真挑选衣服。店员帮助搭配。大家都很满意。',duration_ms=12000,aspect_ratio='16:9'))

    def start(self,**extra):
        p=self.project;body=dict(request_id=uid(),expected_revision=p['revision'],asset_ids=[a['id'] for a in self.assets],matching_profile='fast',top_k=5,replace_unlocked=True,**extra)
        result=self.plans.start(p['id'],body);self.plans.futures[result['plan_id']].result(timeout=30)
        return self.plans.get(p['id'],result['plan_id'])

    def test_top_k_varied_lengths_full_multi_shot_no_visual_calls(self):
        before=self.store.get(self.project['id']);job=self.start();self.assertEqual(job['status'],'done',job.get('error'))
        result=job['result'];self.assertTrue(result['plan_complete']);self.assertEqual(result['online_image_calls'],0)
        self.assertEqual([c['task'] for c in self.model.calls],['v2.template.rank'])
        self.assertIsInstance(result['available_unique_ms'],int)
        self.assertTrue(all(len(r['candidates'])==5 for r in result['recommendations']))
        self.assertTrue(set(c['clip_id'] for c in result['recommendations'][0]['candidates'])&set(c['clip_id'] for c in result['recommendations'][1]['candidates']))
        self.assertEqual({uid for s in result['shots'] for uid in s['text_ids']},{u['unit_id'] for u in result['units']})
        self.assertEqual(self.store.get(before['id']),before)
        self.assertFalse(result['warnings'],result['warnings'])
        for candidate in result['recommendations'][0]['candidates']:
            self.assertFalse(candidate['matched_uses'])
            self.assertEqual(candidate['selected_use']['content'],'合成用途')
        ranking=next(p for p in self.model.calls if p['task']=='v2.template.rank')
        self.assertEqual(''.join(s['text'] for s in ranking['segments']),self.project['script'])
        self.assertTrue(ranking['clips'][0]['uses'])
        used={}
        for i in result['shots']:
            a,b=i['source_start_ms'],i['source_end_ms'];self.assertFalse(any(a<y and x<b for x,y in used.get(i['asset_id'],[])))
            used.setdefault(i['asset_id'],[]).append((a,b))

    def test_template_never_runs_archived_intent_or_vector_retrieval(self):
        from unittest.mock import patch
        retrieval=self.plans.fast.retrieval
        with patch.object(retrieval,'units',side_effect=AssertionError('Archived intent call')),patch.object(retrieval,'vector_pools',side_effect=AssertionError('Archived vector retrieval')):
            job=self.start()
        self.assertEqual(job['status'],'done',job.get('error'))
        self.assertEqual([c['task'] for c in self.model.calls],['v2.template.rank'])

    def test_next_project_reads_recent_draft_and_still_uses_one_generation_call(self):
        previous=self.start();self.assertEqual(previous['status'],'done')
        self.project=self.store.create(dict(script='顾客到店挑选衣服。认真搭配和整理。欢迎下次再来。',duration_ms=12000,aspect_ratio='16:9'))
        before=len(self.model.calls);job=self.start();self.assertEqual(job['status'],'done',job.get('error'))
        self.assertEqual(len(self.model.calls)-before,1)
        self.assertEqual(job['result']['context']['recent_usage']['job_ids'],[previous['id']])
        self.assertTrue(any(c['recent_asset_usage']>0 for c in self.model.calls[-1]['clips']))
        self.assertTrue(job['result']['plan_complete'])

    def test_adopt_and_saved_paragraph_choices_persist_and_export(self):
        job=self.start();r=job['result'];body=dict(request_id=uid(),expected_revision=self.project['revision'],draft_revision=r['draft_revision'])
        applied=self.plans.apply(self.project['id'],job['id'],body)
        self.assertEqual(self.plans.apply(self.project['id'],job['id'],body),applied)
        p=applied['project'];self.assertEqual(len(p['recommendations']),3);self.assertFalse(build_plan(p)['issues'])
        group=p['recommendations'][0];ids=[c['clip_id'] for c in group['candidates'][:2]][::-1]
        updated=self.store.mutate(p['id'],dict(op='shot_recommendation',revision=p['revision'],unit_id=group['unit_id'],candidate_ids=ids))
        self.assertEqual(self.store.get(p['id']),updated)
        self.assertEqual(updated['duration_ms'],p['duration_ms']);self.assertFalse(build_plan(updated)['issues'])
        self.assertEqual(updated['recommendations'][0]['preferred_clip_ids'],ids)

    def test_draft_recompose_optimistic_revision_and_locked_preservation(self):
        p=self.project;sid=p['shots'][0]['id']
        p=self.store.mutate(p['id'],dict(op='shot_split',revision=p['revision'],shot_id=sid,at_ms=2000))
        p=self.store.mutate(p['id'],dict(op='shot_select',revision=p['revision'],shot_id=sid,asset_id=self.assets[0]['id'],source_start_ms=10000,source_end_ms=12000))
        p=self.store.mutate(p['id'],dict(op='shot_lock',revision=p['revision'],shot_id=sid,locked=True));self.project=p
        job=self.start();g=job['result']['recommendations'][1]
        request=dict(draft_revision=1,unit_id=g['unit_id'],candidate_ids=[g['candidates'][0]['clip_id']])
        updated=self.plans.fast.recompose(p['id'],job['id'],request)
        self.assertTrue(updated['result']['plan_complete']);self.assertEqual(updated['result']['draft_revision'],2)
        with self.assertRaises(ProjectConflict):self.plans.fast.recompose(p['id'],job['id'],request)
        applied=self.plans.apply(p['id'],job['id'],dict(request_id=uid(),expected_revision=p['revision'],draft_revision=2))['project']
        fixed=next(s for s in applied['shots'] if s['id']==sid)
        self.assertTrue(fixed['locked']);self.assertEqual(fixed['selection']['source_start_ms'],10000)

    def test_exact_capacity_and_true_shortage(self):
        self.project=self.store.create(dict(script='服装展示。门店服务。',duration_ms=22000,aspect_ratio='16:9'));job=self.start()
        self.assertTrue(job['result']['plan_complete'],job.get('error'))
        self.project=self.store.create(dict(script='服装展示。门店服务。',duration_ms=23000,aspect_ratio='16:9'));job=self.start()
        self.assertFalse(job['result']['plan_complete']);self.assertEqual(job['result']['shortage_ms'],1000)
        with self.assertRaises(ValueError):self.plans.apply(self.project['id'],job['id'],dict(request_id=uid(),expected_revision=1))

    def test_model_failure_leaves_project_unchanged_for_retry(self):
        before=self.store.get(self.project['id']);self.model.fail=True;job=self.start()
        self.assertEqual(job['status'],'failed');self.assertEqual(self.store.get(self.project['id']),before)
        self.assertEqual(len(self.model.calls),1)

    def test_annotation_problems_still_produce_an_adoptable_video(self):
        chat=self.model.chat
        def damaged(messages,**kwargs):
            envelope=chat(messages,**kwargs);body=json.loads(envelope['choices'][0]['message']['content'])
            for row in body['paragraphs']:
                row['purpose']='不等于随便。';row['visual_progression']='好不好看。'
                for c in row['candidates']:c['reason']=None
            envelope['choices'][0]['message']['content']=json.dumps(body,ensure_ascii=False);return envelope
        self.model.chat=damaged;job=self.start()
        self.assertEqual(job['status'],'done',job.get('error'));self.assertTrue(job['result']['plan_complete']);self.assertEqual(len(self.model.calls),1)
        p=self.plans.apply(self.project['id'],job['id'],dict(request_id=uid(),expected_revision=self.project['revision'],draft_revision=1))['project']
        self.assertFalse(build_plan(p)['issues'])

    def test_retry_restores_original_response_even_after_usage_history_changes(self):
        first=self.start();old=self.project
        self.plans.update(first['id'],'failed','fixture parser error',{})
        self.project=self.store.create(dict(script='另一条服装展示。搭配整理。',duration_ms=8000,aspect_ratio='16:9'))
        second=self.start();self.assertEqual(second['status'],'done')
        calls=len(self.model.calls);self.model.fail=True
        self.plans.retry(old['id'],first['id']);self.plans.futures[first['id']].result(timeout=30)
        restored=self.plans.get(old['id'],first['id'])
        self.assertEqual(restored['status'],'done',restored.get('error'));self.assertTrue(restored['result']['plan_complete'])
        self.assertEqual(len(self.model.calls),calls);self.assertTrue(restored['result']['calls'][0]['reused'])

    def test_cached_opening_remains_valid_after_candidate_quota_rotation(self):
        from unittest.mock import patch
        from app.video.video_material_diversity import balanced_pool
        first=self.start();cid=first['result']['shots'][0]['clip_id']
        self.plans.update(first['id'],'failed','fixture prior parser',{});self.model.fail=True
        def rotated(unit,rows,limit,seed):return balanced_pool(unit,[c for c in rows if c['clip_id']!=cid],limit,seed)
        with patch('app.video.video_material_diversity.balanced_pool',side_effect=rotated):
            self.plans.retry(self.project['id'],first['id']);self.plans.futures[first['id']].result(timeout=30)
        restored=self.plans.get(self.project['id'],first['id'])
        self.assertEqual(restored['status'],'done');self.assertTrue(restored['result']['plan_complete'])
        self.assertEqual(restored['result']['shots'][0]['clip_id'],cid)
        self.assertEqual(restored['result']['context']['recovery_notes'],[]);self.assertEqual(len(self.model.calls),1)

    def test_assembly_guard_recovers_without_another_model_call(self):
        from unittest.mock import patch
        actual=assemble;count=0
        def once(*args,**kwargs):
            nonlocal count
            count+=1
            if count==1:raise ValueError('fixture assembly policy error')
            return actual(*args,**kwargs)
        with patch('app.video.video_fast_planning.assemble',side_effect=once):job=self.start()
        self.assertEqual(job['status'],'done',job.get('error'));self.assertTrue(job['result']['plan_complete']);self.assertEqual(len(self.model.calls),1)

    def test_repeated_assembly_policy_errors_still_generate_playable_media(self):
        from unittest.mock import patch
        with patch('app.video.video_fast_planning.assemble',side_effect=ValueError('fixture policy error')):job=self.start()
        self.assertEqual(job['status'],'done',job.get('error'));self.assertTrue(job['result']['plan_complete']);self.assertEqual(len(self.model.calls),1)
        p=self.plans.apply(self.project['id'],job['id'],dict(request_id=uid(),expected_revision=self.project['revision'],draft_revision=1))['project']
        self.assertFalse(build_plan(p)['issues'])

    def test_empty_model_object_is_recovered_and_reused_without_a_second_call(self):
        chat=self.model.chat
        def empty(messages,**kwargs):
            envelope=chat(messages,**kwargs);envelope['choices'][0]['message']['content']='{}';return envelope
        self.model.chat=empty;job=self.start();self.assertEqual(job['status'],'done',job.get('error'));self.assertTrue(job['result']['plan_complete'])
        self.plans.update(job['id'],'failed','fixture old parser',{})
        self.model.fail=True;self.plans.retry(self.project['id'],job['id']);self.plans.futures[job['id']].result(timeout=30)
        restored=self.plans.get(self.project['id'],job['id']);self.assertEqual(restored['status'],'done',restored.get('error'))
        self.assertTrue(restored['result']['plan_complete']);self.assertEqual(len(self.model.calls),1)

    def test_missing_ready_footage_keeps_an_editable_gap_draft_without_model_cost(self):
        from unittest.mock import patch
        with patch.object(self.plans.fast.retrieval,'catalog',return_value=([],[],{},{},[])):job=self.start()
        self.assertEqual(job['status'],'done',job.get('error'));self.assertFalse(job['result']['plan_complete'])
        self.assertEqual(job['result']['shortage_ms'],12000);self.assertEqual(self.model.calls,[])

    def test_local_processing_error_is_not_reported_as_model_unavailable(self):
        from unittest.mock import patch
        with patch.object(self.plans.fast.retrieval,'run',side_effect=ValueError('fixture local processing issue')):job=self.start()
        self.assertEqual(job['status'],'done',job.get('error'));self.assertTrue(job['result']['plan_complete'])
        self.assertEqual(self.model.calls,[])

    def test_changed_source_cannot_be_adopted(self):
        job=self.start();aid=job['result']['shots'][0]['asset_id'];asset=next(a for a in self.assets if a['id']==aid)
        with self.production.path(asset['path']).open('ab') as stream:stream.write(b'changed')
        with self.assertRaises(ProjectConflict):self.plans.apply(self.project['id'],job['id'],dict(request_id=uid(),expected_revision=1))

    def test_first_person_is_visible_in_library_but_absent_from_planning_and_recovery(self):
        from app.video.video_match_recovery import assemble_available
        aid=self.assets[0]['id']
        with self.production.store.connect(True) as db:
            metadata=json.loads(db.execute('SELECT metadata FROM video_assets WHERE id=?',(aid,)).fetchone()[0]);metadata['source_directory']='D:/实体店素材/高新店/第一视角/桃子'
            db.execute('UPDATE video_assets SET metadata=? WHERE id=?',(dumps(metadata),aid))
        self.assertEqual(self.production.assets()['total'],3)
        self.assertEqual(self.production.assets(dict(for_video='1'))['total'],2)
        self.project=self.store.create(dict(script='到店挑选。准备好带走。',duration_ms=8000,aspect_ratio='16:9'))
        job=self.start();self.assertEqual(job['status'],'done',job.get('error'));self.assertTrue(job['result']['plan_complete'])
        self.assertNotIn(aid,{c['asset_id'] for c in job['result']['context']['catalog']})
        self.assertNotIn(aid,{s['asset_id'] for s in job['result']['shots']})
        self.assertEqual(len(self.model.calls),1)
        blocked=dict(job['result']['context']['catalog'][0],source_directory='D:/高新店/第一视角')
        fallback=assemble_available(self.project,[blocked],[])
        self.assertFalse(fallback['shots']);self.assertEqual(fallback['shortage_ms'],8000)

    def test_old_draft_adoption_obeys_current_first_person_policy(self):
        job=self.start();aid=job['result']['shots'][0]['asset_id']
        self.production.update_asset(aid,dict(category='第一视角'))
        with self.assertRaisesRegex(ValueError,'第一视角'):
            self.plans.apply(self.project['id'],job['id'],dict(request_id=uid(),expected_revision=self.project['revision']))

    def test_union_capacity_never_double_counts_overlapping_candidates(self):
        catalog=[dict(asset_id='a',start_ms=0,end_ms=5000),dict(asset_id='a',start_ms=3000,end_ms=8000)]
        self.assertEqual(union_length(catalog,{}),8000)
        self.assertEqual(union_length(catalog,{'a':[(2000,4000)]}),6000)

    def test_free_long_ranges_precede_subsecond_source_fragments(self):
        c=lambda aid,end:dict(clip_id=aid,analysis_id=aid,asset_id=aid,asset_name=aid,fingerprint=aid,start_ms=0,end_ms=end,source_duration_ms=end)
        a,b=c('a',1250),c('b',8000)
        fixed=dict(id='fixed',start_ms=7250,end_ms=8250,locked=True,selection=dict(asset_id='a',source_start_ms=125,source_end_ms=1125,asset=dict(fingerprint='a',metadata=dict(duration_ms=1250))))
        units=[dict(unit_id='U1',segment_ids=['s1'],original_text='第一段',estimated_start_ms=0,estimated_end_ms=7250),dict(unit_id='U2',segment_ids=['s2'],original_text='第二段',estimated_start_ms=7250,estimated_end_ms=8250)]
        result=assemble(dict(duration_ms=8250,shots=[fixed]),units,dict(U1=[a,b],U2=[a,b]),[a,b])
        self.assertTrue(result['plan_complete'])
        self.assertTrue(all(s['duration_ms']>=1000 for s in result['shots']))


if __name__=='__main__':unittest.main()
