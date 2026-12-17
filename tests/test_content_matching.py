"""New content index and retrieval, with isolated, explicitly synthetic fixtures."""
import json
import unittest
from unittest.mock import patch

from app.reference_av.reference_experiences import learning_units, parse_experiences, available_experiences
from app.production.production_content_index import parse_clips, merge_clips, VERSION
from app.production.production_clip_search import ClipSearch, search_contents
from tests import test_visual_planning as fixtures
finished=fixtures.finished


class ContentMatchingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.PipelineTests.setUpClass.__func__(cls)

    def setUp(self):
        fixtures.PipelineTests.setUp(self)

    def test_search_persists_exact_script_and_never_reanalyzes_media_or_references(self):
        indexed=self.raw.enqueue(self.asset['id'])
        self.assertEqual(finished(lambda:self.raw.get(indexed['analysis_id']))['status'],'done')
        search=ClipSearch(self.raw,self.model,default_version='production.contents.1');self.production.clip_search=search;self.addCleanup(search.close)
        script='  认真挑衣。\n慢慢比较！  '
        before=self.projects.get(self.project['id'])
        calls=len(self.model.tasks)
        body=dict(request_id='content_search_fixture',script=script)
        job=search.start(body);result=finished(lambda:search.get(job['search_id']))
        self.assertEqual(result['status'],'done',result['error'])
        self.assertEqual(result['input']['script'],script)
        self.assertEqual(''.join(u['original_text'] for u in result['result']['units']),script)
        for u in result['result']['units']:
            self.assertEqual(script[u['start_char']:u['end_char']],u['original_text'])
        self.assertEqual(result['result']['matched_count'],1)
        candidate=result['result']['units'][0]['candidates'][0]
        self.assertTrue(candidate['suitable_contents'][0]['experience_ids'])
        self.assertEqual(candidate['experiences'],self.experiences)
        self.assertEqual(self.model.tasks[calls:],['content_search_units','content_search_match','content_search_rank'])
        self.assertEqual(self.projects.get(self.project['id']),before)
        self.assertEqual(search.start(body)['search_id'],job['search_id'])
        with self.assertRaises(ValueError):search.start(dict(body,script='另一篇文案'))
        # A stored successful result survives a fresh search service instance.
        search.close()
        restored=ClipSearch(self.raw,self.model,default_version='production.contents.1');self.addCleanup(restored.close)
        self.assertEqual(restored.get(job['search_id'])['result'],result['result'])

    def test_search_api_submits_and_reads_persistent_background_result(self):
        from app.production.production_api import ProductionAPI
        indexed=self.raw.enqueue(self.asset['id'])
        self.assertEqual(finished(lambda:self.raw.get(indexed['analysis_id']))['status'],'done')
        search=ClipSearch(self.raw,self.model,default_version='production.contents.1');self.addCleanup(search.close)
        self.production.clip_search=search
        api=ProductionAPI(self.production,self.root)
        request=dict(request_id='fixture_search_api',script='选衣服时多看细节。',asset_ids=[self.asset['id']])
        submitted,status=api.dispatch('POST',['clip-search-runs'],{},request)
        self.assertEqual(status,202)
        result=finished(lambda:api.dispatch('GET',['clip-search-runs',submitted['search_id']],{}, {})[0])
        self.assertEqual(result['status'],'done',result['error'])
        self.assertEqual(result['result']['matched_count'],1)
        with self.assertRaises(ValueError):
            api.dispatch('POST',['clip-search-runs'],{},dict(request,script=''))

    def test_all_batches_are_compared_and_one_clip_is_not_duplicated_by_uses(self):
        base=dict(asset_id='fixture',asset_name='fixture.mp4',analysis_id='analysis',fingerprint='digest',
                  start_ms=0,end_ms=1500,suitable_contents=[dict(id='U1',content='细致选衣',experience_ids=['K1'])])
        clips=[dict(base,id=f'clip-{i}') for i in range(81)]
        result=search_contents(self.model,'认真挑选。','',clips,self.model.get())
        self.assertEqual(self.model.tasks.count('content_search_match'),3)
        self.assertEqual(len(result['units'][0]['candidates']),3)
        self.assertEqual(result['clip_count'],81)

    def test_empty_semantic_matches_are_successful(self):
        model=self.model
        original=model.chat
        def empty(messages,**kwargs):
            payload=json.loads(messages[1]['content'][0]['text'])
            if payload['task']=='content_search_match':return '{"matches":[]}'
            return original(messages,**kwargs)
        with patch.object(model,'chat',side_effect=empty):
            result=search_contents(model,'文案。','',[dict(id='C1',suitable_contents=[])],model.get())
        self.assertEqual(result['matched_count'],0)

    def test_foreign_experience_and_content_ids_are_rejected(self):
        frames=[dict(frame_id='F1',timestamp_ms=0),dict(frame_id='F2',timestamp_ms=1500)]
        body=dict(clips=[dict(start_frame_id='F1',end_frame_id='F2',evidence_frame_ids=['F1','F2'],
                  suitable_contents=[dict(content='表达完整意思',experience_ids=['made-up'])])])
        with self.assertRaises(ValueError):parse_clips(body,frames,'W1',[dict(id='K1')])
        clip=dict(id='C1',suitable_contents=[dict(id='U1',content='选衣')])
        original=self.model.chat
        def forged(messages,**kwargs):
            payload=json.loads(messages[1]['content'][0]['text'])
            if payload['task']=='content_search_match':
                return json.dumps(dict(matches=[dict(unit_id='U1',candidates=[dict(clip_id='C1',content_ids=['fake'],reason='fixture')])]))
            return original(messages,**kwargs)
        with patch.object(self.model,'chat',side_effect=forged),self.assertRaises(ValueError):
            search_contents(self.model,'认真选衣。','',[clip],self.model.get())

    def test_knowledge_update_creates_new_run_and_old_index_is_not_relabelled(self):
        first=self.raw.enqueue(self.asset['id']);finished(lambda:self.raw.get(first['analysis_id']))
        self.experiences[0]['visual_method']='更新后的真实配画方法（fixture）'
        second=self.raw.enqueue(self.asset['id'])
        self.assertNotEqual(first['analysis_id'],second['analysis_id'])
        self.assertEqual(finished(lambda:self.raw.get(second['analysis_id']))['status'],'done')
        with self.production.store.connect(True) as db:
            db.execute("UPDATE production_visual_runs SET version='old-index' WHERE id=?",(second['analysis_id'],))
            db.execute("UPDATE production_visual_runs SET version='old-index' WHERE id=?",(first['analysis_id'],))
        self.assertEqual(self.raw.clips([self.asset['id']]),[])

    def test_existing_transcript_and_frame_ids_are_the_only_source_of_reference_text_and_time(self):
        unit=dict(frames=[dict(frame_id='F1',timestamp_ms=1000,shot_id='S1')],
                  transcript_segments=[dict(segment_id='T0',start_ms=500,end_ms=1500,text='已有且修正过的原文。')])
        body=dict(experiences=[dict(transcript_segment_ids=['T0'],frame_ids=['F1'],expression_intent='认真选衣',
                                   visual_method='通过细节表达用心',original_text='伪造原文',start_ms=-100)])
        result=parse_experiences(body,unit)
        self.assertNotIn('original_text',result[0]);self.assertNotIn('start_ms',result[0])
        body['experiences'][0]['transcript_segment_ids']=['fake']
        with self.assertRaises(ValueError):parse_experiences(body,unit)

    def test_long_reference_units_cover_tail_and_merge_only_equivalent_overlapping_intervals(self):
        frames=[dict(frame_id=f'F{i}',timestamp_ms=i*1000,shot_id='S1') for i in range(100)]
        row=dict(frames=frames,result=dict(transcript_status='done',segments=[dict(segment_id='T0',start_ms=0,end_ms=100000,text='已有口播')]))
        units=learning_units(row)
        self.assertGreater(len(units),1)
        self.assertEqual({f['frame_id'] for u in units for f in u['frames']},{f['frame_id'] for f in frames})
        base=dict(clip_id='temp',schema_version=VERSION,start_ms=0,end_ms=2000,evidence_frame_ids=['F1'],
                  suitable_contents=[dict(content='认真选衣',experience_ids=['K1'])])
        rows=merge_clips([base,dict(base,start_ms=1000,end_ms=3000),dict(base,start_ms=5000,end_ms=6000)])
        self.assertEqual([(c['start_ms'],c['end_ms']) for c in rows],[(0,3000),(5000,6000)])
        self.assertEqual(base['end_ms'],2000)
