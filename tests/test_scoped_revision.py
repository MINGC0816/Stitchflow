import copy
import json
import unittest
from unittest.mock import patch
from tests import test_audience_workflow as workflow
from app.creation.revision_control import edit_scope, apply_patches, segments, update_memory
from app.legacy.creative_service import estimate_speech


class BoundaryTests(unittest.TestCase):
    def test_opening_cannot_expand_to_full_and_suffix_is_exact(self):
        text='突兀开头。\n人物介绍。\n正文原样保留，包含标点。\n结尾。'
        scope=edit_scope('优化开头，全文保持原样',text,{'scope':'full','reason':'模型想改全文'})
        before=scope['ranges'][0]['before'];suffix=text[scope['ranges'][0]['end']:]
        changed,_=apply_patches(text,scope,{'patches':[{'range_id':'R1','before':before,'after':'自然开头。\n人物介绍。\n'}],'change_summary':'优化开头'})
        self.assertTrue(changed.endswith(suffix));self.assertEqual('开头',scope['label'])
        with self.assertRaises(ValueError):apply_patches(text,scope,{'draft':{'content':'全文重写'}})
        with self.assertRaises(ValueError):apply_patches(text,scope,{'patches':[{'range_id':'R2','before':'结尾。','after':'改掉结尾。'}],'change_summary':'越界'})

    def test_negative_scope_and_exact_phrase(self):
        text='开头。\n正文舒服。\n结尾。'
        scope=edit_scope('不改开头，只优化结尾',text,{'scope':'selection','sentence_ids':['S1'],'reason':'收尾衔接'})
        self.assertEqual('结尾',scope['label']);self.assertEqual(text.index('正文'),scope['ranges'][0]['start'])
        scope=edit_scope('把“舒服”换成“自在”',text,{'reason':'替换措辞'})
        changed,_=apply_patches(text,scope,{'patches':[{'range_id':'R1','before':'舒服','after':'自在'}],'change_summary':'替换词语'})
        self.assertEqual(text.replace('舒服','自在'),changed)

    def test_scope_needs_explicit_full_authorization(self):
        with self.assertRaises(ValueError):edit_scope('这里亲切一点','开头。正文。结尾。',{'scope':'full','reason':'全文更亲切'})
        with self.assertRaises(ValueError):edit_scope('局部改一下','开头。正文。结尾。',{'scope':'selection','sentence_ids':['S1','S2','S3'],'reason':'全部句子'})
        self.assertEqual('全文',edit_scope('全文润色','开头。正文。结尾。',{'scope':'full','reason':'用户要求全文'})['label'])

    def test_temporary_scope_not_persisted_and_explicit_preferences_can_be_removed(self):
        self.assertEqual([],update_memory([],'这次只改开头',[{'action':'add','ids':[],'quote':'这次只改开头'}]))
        added=update_memory([],'以后不要再补工作细节',[{'action':'add','ids':[],'quote':'以后不要再补工作细节'}])
        self.assertEqual(1,len(added))
        self.assertEqual([],update_memory(added,'取消之前的限制',[{'action':'remove','ids':[added[0]['id']],'quote':'取消之前的限制'}]))

    def test_whole_story_criticism_allows_full_semantic_reorganization(self):
        instruction='这个内容怎么感觉像在说梦话，一点逻辑也没有'
        text='开头。\n朋友问话。\n旧衣搭配。\n结尾。'
        decision={'scope':'selection','sentence_ids':['S2'],'intent':'global_revision','intent_evidence':'一点逻辑也没有','reason':'用户质疑整篇故事成立与否'}
        scope=edit_scope(instruction,text,decision)
        self.assertEqual('全文',scope['label']);self.assertEqual(text,scope['ranges'][0]['before'])

    def test_semantic_global_does_not_override_local_restrictions(self):
        text='开头。\n正文。\n结尾。'
        for instruction in ('这个开头像说梦话，只改开头','这段没有逻辑','不要全文重写，只改第一句'):
            decision={'scope':'full','intent':'global_revision','intent_evidence':instruction,'reason':'模型误认为全文'}
            if '这段' in instruction:
                with self.assertRaises(ValueError):edit_scope(instruction,text,decision)
            else:self.assertNotEqual('全文',edit_scope(instruction,text,decision)['label'])
        with self.assertRaises(ValueError):edit_scope('这里亲切一点',text,{'scope':'full','intent':'global_revision','intent_evidence':'并非用户原话','reason':'没有依据'})


class RevisionContextTests(unittest.TestCase):
    def setUp(self):
        self.fixture=workflow.AudienceTests();self.fixture.setUp();self.fixture.seed()
        self.hub=self.fixture.hub;self.service=self.hub.creative;self.model=self.fixture.model
        session=self.service.create_session();self.sid=session['session_id']
        config=self.service.update_config(self.sid,{'duration_seconds':50,'directions':{'occupation':['教师']}},session['config']['revision'])
        self.revision=config['config']['revision']
        with patch.object(self.hub.runs.executor,'submit',side_effect=lambda fn,*args:fn(*args)):
            task=self.hub.runs.create(self.sid,'scope-generate',{'kind':'generate','config_revision':self.revision})
        self.drafts=self.hub.store.batch(self.sid,task['result']['batch_id'])['drafts'];self.draft=self.drafts[0]
        self.v1=self.draft['current_version']['version_id'];self.original=self.model.chat;self.calls=[];self.fail_audit=False
        def chat(messages,**kwargs):
            prompt=messages[0]['content'];p=json.loads(messages[1]['content']);self.calls.append((prompt,p))
            if prompt.startswith('确定本次精修'):
                updates=[{'action':'add','ids':[],'quote':p['instruction']}] if '以后' in p['instruction'] else []
                return json.dumps({'scope':'selection','sentence_ids':['S1'],'reason':'仅改开头','memory_updates':updates,'brief_updates':{}},ensure_ascii=False)
            if prompt.startswith('按instruction'):
                return json.dumps({'patches':[{'range_id':r['id'],'before':r['before'],'after':'姐妹们，'+r['before']} for r in p['editable_ranges']],'change_summary':'开头自然引入'},ensure_ascii=False)
            result=json.loads(self.original(messages,**kwargs))
            if prompt.startswith('作为局部精修审稿') and self.fail_audit:
                result['drafts'][0]['content']+='偷偷改写结尾。'
            return json.dumps(result,ensure_ascii=False)
        self.model.chat=chat

    def tearDown(self):self.fixture.tearDown()

    def revise(self,instruction,draft_id=None):
        did=draft_id or self.draft['draft_id'];current=self.hub.store.draft(self.sid,did)['current_version']
        with patch.object(self.hub.runs.executor,'submit',side_effect=lambda fn,*args:fn(*args)):
            return self.hub.runs.create(self.sid,'revise-'+str(len(self.calls))+'-'+str(current['number']),{'kind':'revise','config_revision':self.revision,
                'draft_id':did,'version_id':current['version_id'],'instruction':instruction})

    def test_end_to_end_opening_only_and_saved_summary(self):
        before=self.hub.store.draft(self.sid,self.draft['draft_id'])['current_version']['content']
        task=self.revise('优化开头，这个开头太突兀了');self.assertEqual('done',task['status'],task)
        draft=self.hub.store.draft(self.sid,self.draft['draft_id']);after=draft['current_version']['content']
        end=segments(before)[1]['end'];self.assertTrue(after.endswith(before[end:]))
        self.assertEqual('姐妹们，'+before[:end],after[:-len(before[end:])])
        self.assertIn('范围外正文逐字保留',draft['current_version']['summary'])
        self.assertEqual(1,len(draft['editing_context']['recent_rounds']))
        self.assertEqual([],draft['editing_context']['persistent_requirements'])

    def test_readonly_audit_violation_retries_with_feedback_and_saves_nothing(self):
        self.fail_audit=True;task=self.revise('优化开头');self.assertEqual('failed',task['status'])
        edits=[p for prompt,p in self.calls if prompt.startswith('按instruction')];self.assertEqual(3,len(edits))
        self.assertIn('只读约束',str(edits[1]['revision_feedback']))
        self.assertEqual(self.v1,self.hub.store.draft(self.sid,self.draft['draft_id'])['current_version']['version_id'])

    def test_memory_isolated_across_drafts_failure_and_restore(self):
        self.assertEqual('done',self.revise('优化开头，以后不要再补工作细节')['status'])
        item=self.hub.store.draft(self.sid,self.draft['draft_id']);self.assertEqual(1,len(item['editing_context']['persistent_requirements']))
        other=self.hub.store.draft(self.sid,self.drafts[1]['draft_id']);self.assertEqual([],other['editing_context']['persistent_requirements'])
        self.fail_audit=True;self.assertEqual('failed',self.revise('优化开头，以后不要写额外总结')['status']);self.fail_audit=False
        self.assertEqual(1,len(self.hub.store.draft(self.sid,self.draft['draft_id'])['editing_context']['persistent_requirements']))
        current=self.hub.store.draft(self.sid,self.draft['draft_id'])['current_version']
        self.hub.store.edit(self.sid,self.draft['draft_id'],current['version_id'],restore_id=self.v1,estimate=estimate_speech)
        restored=self.hub.store.draft(self.sid,self.draft['draft_id']);self.assertEqual([],restored['editing_context']['persistent_requirements'])
        self.assertEqual([],restored['editing_context']['recent_rounds'])

    def test_manual_edit_inherits_memory_and_recent_history_is_bounded(self):
        self.assertEqual('done',self.revise('优化开头，以后不要再补工作细节')['status'])
        current=self.hub.store.draft(self.sid,self.draft['draft_id'])['current_version']
        self.hub.store.edit(self.sid,self.draft['draft_id'],current['version_id'],content=current['content']+'谢谢姐妹。',estimate=estimate_speech)
        for _ in range(3):self.assertEqual('done',self.revise('优化开头')['status'])
        item=self.hub.store.draft(self.sid,self.draft['draft_id']);context=item['editing_context']
        self.assertEqual(1,len(context['persistent_requirements']));self.assertEqual(3,len(context['recent_rounds']))
        self.assertEqual(1,context['earlier_summary']['round_count'])
        latest_scope=[p for prompt,p in self.calls if prompt.startswith('确定本次精修')][-1]
        self.assertIn('谢谢姐妹。',latest_scope['current_text'])

    def test_session_form_changes_do_not_override_this_draft_brief(self):
        config=self.service.update_config(self.sid,{'duration_seconds':90,'directions':{'occupation':['医护人员']}},self.revision)
        self.revision=config['config']['revision'];self.assertEqual('done',self.revise('优化开头')['status'])
        scope=[p for prompt,p in self.calls if prompt.startswith('确定本次精修')][-1]
        self.assertEqual(50,scope['context']['base_brief']['duration_seconds'])
        self.assertEqual(['教师'],scope['context']['base_brief']['directions']['occupation'])
