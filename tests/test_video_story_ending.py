"""Footage-backed story endings, pinned after the actual narrative sequence."""
import copy
import unittest

from app.video.video_copy_story import parse
from app.video.video_fast_matching import assemble
from app.video.video_story_ending import visual_state
from tests.test_store_story_template import clip
from tests.test_video_copy_story import segment
from tests import test_video_copy_story as copy_fixtures


class EndingTests(unittest.TestCase):
    def setUp(self):
        self.project=dict(template_id='customer_story',duration_ms=18000,shots=[],segments=[segment(1,'来看看这次挑选。',0,6000),segment(2,'认真搭配喜欢的衣服。',6000,12000),segment(3,'最后选好带走，买到合心意就值得。',12000,18000)])
        self.rows=[clip('look','main',6000),clip('detail','main',6000),clip('outfit','closing',6000),clip('bag','closing',8000)]
        self.rows[-1]['visual_content']='工作人员将衣物装入购物袋，整理提带，将两袋收齐放稳。'
        for c in self.rows:c['suitable_contents'][0]['action_ranges']=[dict(start_ms=0,end_ms=c['end_ms'])]
        self.response=dict(ending=dict(state='purchase_complete',purpose='以选购收齐带走回应整条顾客故事',clip_id='bag',use_id='U1'),paragraphs=[
            copy_fixtures.CopyStoryTests.paragraph('S1','S1','浏览服装',[('look',6000)]),
            copy_fixtures.CopyStoryTests.paragraph('S2','S2','认真选择与搭配',[('detail',6000)]),
            copy_fixtures.CopyStoryTests.paragraph('S3','S3','收齐选好的衣物',[('outfit',2000),('bag',4000)])])

    def run_plan(self,response=None,rows=None):
        rows=rows or self.rows;units,pools=parse(self.project,response or self.response,rows,require_ending=True)
        return assemble(self.project,units,pools,rows),units,pools

    def test_last_shot_is_the_declared_purchase_result_with_full_duration(self):
        result,_,_=self.run_plan()
        self.assertTrue(result['plan_complete']);self.assertEqual(result['shots'][-1]['clip_id'],'bag')
        self.assertEqual((result['shots'][-1]['start_ms'],result['shots'][-1]['end_ms']),(14000,18000))
        self.assertEqual(result['shots'][-1]['source_end_ms'],8000)
        self.assertTrue(result['ending']['protected'])

    def test_terminal_candidate_is_pinned_even_when_followed_by_alternatives(self):
        response=copy.deepcopy(self.response)
        response['paragraphs'][-1]['candidates'].reverse()
        result,_,_=self.run_plan(response)
        self.assertTrue(result['plan_complete'])
        self.assertEqual([s['clip_id'] for s in result['shots'][-2:]],['outfit','bag'])

    def test_pack_then_new_outfit_is_adjusted_using_existing_candidates(self):
        response=copy.deepcopy(self.response)
        response['ending'].update(state='outfit_complete',clip_id='outfit')
        response['paragraphs'][-1]['candidates']=[dict(clip_id='bag',use_id='U1',duration_ms=3000,reason='选购收装'),dict(clip_id='outfit',use_id='U1',duration_ms=3000,reason='回看搭配成果')]
        result,_,_=self.run_plan(response)
        self.assertTrue(result['plan_complete']);self.assertEqual(result['shots'][-1]['clip_id'],'bag')
        self.assertIn('ending_candidate_adjusted',result['ending']['adjustments'])

    def test_claimed_end_state_is_checked_against_actual_footage(self):
        response=copy.deepcopy(self.response);response['ending']['state']='outfit_complete'
        result,_,_=self.run_plan(response)
        self.assertTrue(result['plan_complete']);self.assertEqual(result['ending']['state'],'purchase_complete')

    def test_parcel_handwriting_and_cup_packaging_are_separate_from_purchase_completion(self):
        parcel=dict(self.rows[0],visual_content='米黄色包裹放在桌上，双手用记号笔书写后移到地面。')
        cups=dict(self.rows[0],visual_content='柜台上五杯饮品，独立包装吸管和粉色纸包放在两边。')
        self.assertEqual(visual_state(parcel,[parcel]),'parcel')
        self.assertIsNone(visual_state(cups,[cups]))

    def test_background_counter_does_not_turn_active_clothing_selection_into_environment(self):
        c=dict(self.rows[0],visual_content='挑选者取出针织外套，归齐衣架后携衣走向收银台。')
        self.assertEqual(visual_state(c,[c]),'outfit_complete')

    def test_outfit_story_can_end_with_outfit_when_no_purchase_process_was_used(self):
        response=copy.deepcopy(self.response)
        response['ending'].update(state='outfit_complete',clip_id='outfit')
        response['paragraphs'][-1]['candidates']=[dict(clip_id='outfit',use_id='U1',duration_ms=6000,reason='整套衣物回应搭配讲解')]
        result,_,_=self.run_plan(response)
        self.assertTrue(result['plan_complete']);self.assertEqual(result['shots'][-1]['clip_id'],'outfit')

    def test_explicit_recap_in_original_copy_can_support_a_return(self):
        self.project['segments'][-1]['text']='最后回顾一下这次选好的搭配。'
        response=copy.deepcopy(self.response)
        response['ending'].update(state='outfit_complete',clip_id='outfit')
        response['paragraphs'][-1]['candidates']=[dict(clip_id='bag',use_id='U1',duration_ms=3000,reason='选购收装'),dict(clip_id='outfit',use_id='U1',duration_ms=3000,reason='随原文回顾搭配')]
        result,_,_=self.run_plan(response)
        self.assertTrue(result['plan_complete']);self.assertEqual(result['shots'][-1]['clip_id'],'outfit')

    def test_narrow_child_clip_locates_the_actual_stage_of_a_long_source(self):
        parent=dict(self.rows[-1],start_ms=0,end_ms=100000,source_duration_ms=100000)
        child=dict(self.rows[0],asset_id=parent['asset_id'],start_ms=0,end_ms=6000)
        chosen=dict(parent,source_start_ms=1000,source_end_ms=5000)
        self.assertEqual(visual_state(chosen,[parent,child]),'outfit_complete')
        chosen.update(source_start_ms=90000,source_end_ms=95000)
        self.assertEqual(visual_state(chosen,[parent,child]),'purchase_complete')

    def test_shortage_before_the_ending_keeps_the_selected_ending_intact(self):
        result,units,pools=self.run_plan();pools['N2']=[]
        result=assemble(self.project,units,pools,self.rows)
        self.assertFalse(result['plan_complete']);self.assertEqual(result['shots'][-1]['clip_id'],'bag')
        self.assertEqual(result['shots'][-1]['duration_ms'],4000)

    def test_ending_source_is_reserved_from_earlier_alternatives(self):
        result,units,pools=self.run_plan()
        pools['N1'].insert(0,copy.deepcopy(pools['N3'][-1]))
        result=assemble(self.project,units,pools,self.rows)
        self.assertTrue(result['plan_complete'])
        self.assertEqual(sum(s['clip_id']=='bag' for s in result['shots']),1)
        self.assertEqual(result['shots'][-1]['clip_id'],'bag')

    def test_ending_alternatives_keep_usable_secondary_choices_available(self):
        _,units,pools=self.run_plan()
        extra=clip('unused-outfit','closing',6000);extra['suitable_contents'][0]['action_ranges']=[dict(start_ms=0,end_ms=6000)]
        self.rows.append(extra);pools['N3'].append(dict(extra,selected_use_id='U1',planned_duration_ms=4000,reason='展示现有衣物'))
        result=assemble(self.project,units,pools,self.rows)
        self.assertIn('unused-outfit',[c['clip_id'] for c in result['shots'][-1]['alternatives']])

    def test_final_locked_shot_is_preserved_as_an_explicit_editor_choice(self):
        _,units,pools=self.run_plan()
        c=self.rows[2]
        fixed=dict(id='locked-end',start_ms=14000,end_ms=18000,locked=True,selection=dict(asset_id=c['asset_id'],source_start_ms=0,source_end_ms=4000,asset=dict(fingerprint=c['fingerprint'],metadata=dict(duration_ms=c['end_ms']))))
        result=assemble(dict(self.project,shots=[fixed]),units,pools,self.rows)
        self.assertEqual(result['items'][-1]['kind'],'fixed');self.assertEqual(result['items'][-1]['asset_id'],'outfit')
        self.assertFalse(result['ending']['protected'])

    def test_final_replacement_candidates_follow_this_storys_end_state(self):
        from app.video.video_shot_replacement import pool
        _,units,pools=self.run_plan()
        value=dict(units=units,pools=pools,catalog=self.rows)
        choices=pool(self.project,dict(start_ms=14000,end_ms=18000,phase='closing'),value)
        self.assertEqual(choices[0]['clip_id'],'bag');self.assertIn('outfit',[c['clip_id'] for c in choices])

    def test_actual_fallback_sequence_is_checked_too(self):
        from app.video.video_story_ending import validate_execution
        units=[dict(ending_state='outfit_complete',original_text='买到合心意就值得。')]
        items=[dict(clip_id='bag',source_start_ms=0,source_end_ms=3000),dict(clip_id='outfit',source_start_ms=0,source_end_ms=3000)]
        self.assertEqual(validate_execution(items,units[0],self.rows),['purchase_to_outfit_return'])

    def test_unknown_visual_type_keeps_the_models_usable_ending(self):
        response=copy.deepcopy(self.response);response['ending']['state']='store_atmosphere'
        self.rows[-1]['visual_content']='镜头平稳停在明亮的空间，灯光在浅色墙面留下柔和光影。'
        result,_,_=self.run_plan(response)
        self.assertTrue(result['plan_complete']);self.assertEqual(result['shots'][-1]['clip_id'],'bag')
        self.assertIn('ending_visual_type_unknown_model_choice_kept',result['ending']['adjustments'])

    def test_reception_counter_regression_is_environment(self):
        c=dict(self.rows[-1],visual_content='镜头沿店内缓慢右移，从黑色多层首饰柜转向白色接待柜台与标志墙。灰色显示器和台面器皿依次展开。')
        self.assertEqual(visual_state(c,[c]),'store_atmosphere')

    def test_missing_ending_reference_uses_the_existing_final_candidates(self):
        response=copy.deepcopy(self.response);response['ending']['clip_id']='missing'
        result,_,_=self.run_plan(response)
        self.assertTrue(result['plan_complete']);self.assertIn('ending_reference_fallback',result['ending']['adjustments'])

    def test_blocked_terminal_uses_other_footage_instead_of_aborting(self):
        _,units,pools=self.run_plan()
        ambient=clip('ambient','closing',6000);ambient['visual_content']='镜头展示明亮的接待柜台与标志墙。'
        ambient['suitable_contents'][0]['action_ranges']=[dict(start_ms=0,end_ms=6000)]
        self.rows.append(ambient);c=self.rows[-2]
        fixed=dict(id='locked-bag',start_ms=0,end_ms=4000,locked=True,selection=dict(asset_id=c['asset_id'],source_start_ms=0,source_end_ms=4000,asset=dict(fingerprint=c['fingerprint'],metadata=dict(duration_ms=c['end_ms']))))
        result=assemble(dict(self.project,shots=[fixed]),units,pools,self.rows)
        self.assertTrue(result['plan_complete']);self.assertEqual(result['shots'][-1]['clip_id'],'ambient')
        self.assertFalse(result['ending']['anchor_kept'])


if __name__=='__main__':unittest.main()
