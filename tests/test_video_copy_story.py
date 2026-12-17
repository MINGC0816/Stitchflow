"""Copy-led progression, action evidence and local assembly regressions."""
import copy
import unittest

from app.video.video_copy_story import parse
from app.video.video_fast_matching import assemble,source_ranges
from app.video.video_shot_replacement import pool
from app.video.video_story_template import TEMPLATE_ID,role_score,hook_candidates
from tests.test_store_story_template import clip


def segment(n,text,start,end):return dict(id='S'+str(n),text=text,start_ms=start,end_ms=end)


class CopyStoryTests(unittest.TestCase):
    def setUp(self):
        self.project=dict(template_id=TEMPLATE_ID,duration_ms=18000,shots=[],segments=[
            segment(1,'最后选好了这一身。',0,3000),segment(2,'她喜欢简洁的风格。',3000,6000),
            segment(3,'也会认真看看面料。',6000,11000),segment(4,'这套搭着穿正合心意。',11000,18000)])
        self.rows=[clip('result','closing',5000),clip('look','main',5000),clip('detail','main',20000),clip('outfit','main',8000),clip('packing','main',30000)]
        for c in self.rows:
            c['suitable_contents'][0]['action_ranges']=[dict(start_ms=c['start_ms'],end_ms=c['end_ms'])]
        # Reproduce the latest task's wrong crop: action is in the later part.
        self.rows[2]['suitable_contents'][0]['action_ranges']=[dict(start_ms=12000,end_ms=17000)]
        self.rows[1]['recent_asset_usage']=20;self.rows[4]['template_process_source']=True
        self.response=dict(paragraphs=[
            self.paragraph('S1','S1','选定结果引入',[('result',3000)]),
            self.paragraph('S2','S3','从风格展开到面料质感',[('look',3000),('detail',5000)]),
            self.paragraph('S4','S4','整体搭配回应满意的选择',[('outfit',7000)])])

    @staticmethod
    def paragraph(first,last,purpose,choices):
        return dict(first_segment_id=first,last_segment_id=last,purpose=purpose,
            visual_progression='选定成果引入，回顾选择细节，再回到成套展示回应满意的选择',
            candidates=[dict(clip_id=cid,use_id='U1',duration_ms=ms,reason=purpose+'，展示真实动作和衣物状态') for cid,ms in choices])

    def test_copy_drives_result_first_detail_then_outfit_closure(self):
        before=copy.deepcopy(self.project);units,pools=parse(self.project,self.response,self.rows)
        result=assemble(self.project,units,pools,self.rows)
        self.assertTrue(result['plan_complete'])
        self.assertEqual([s['clip_id'] for s in result['shots']],['result','look','detail','outfit'])
        self.assertEqual([s['duration_ms'] for s in result['shots']],[3000,3000,5000,7000])
        self.assertEqual(units[1]['segment_ids'],['S2','S3'])
        detail=result['shots'][2];self.assertEqual((detail['source_start_ms'],detail['source_end_ms']),(12000,17000))
        self.assertEqual(self.project,before)

    def test_continuous_process_respects_the_selected_action_even_for_old_drafts(self):
        c=dict(self.rows[2],continuous_process=True,selected_use_id='U1')
        self.assertEqual(source_ranges(c,{}),[(12000,17000)])
        self.assertEqual(source_ranges(c,{'detail':[(13000,15000)]}),[(12000,13000),(15000,17000)])

    def test_short_actions_use_other_planned_material_and_never_generic_packing(self):
        response=copy.deepcopy(self.response)
        response['paragraphs'][1]['candidates'][0]['duration_ms']=8000
        units,pools=parse(self.project,response,self.rows)
        # First action has only 3s; the next purpose-compatible detail fills 5s.
        pools['N2'][0]['suitable_contents'][0]['action_ranges']=[dict(start_ms=1000,end_ms=4000)]
        result=assemble(self.project,units,pools,self.rows)
        self.assertTrue(result['plan_complete'])
        self.assertEqual([s['clip_id'] for s in result['shots']],['result','look','detail','outfit'])
        self.assertEqual([s['duration_ms'] for s in result['shots']],[3000,3000,5000,7000])

    def test_purpose_shortage_stays_in_that_paragraph(self):
        units,pools=parse(self.project,self.response,self.rows);pools['N2']=pools['N2'][:1]
        result=assemble(self.project,units,pools,self.rows)
        self.assertFalse(result['plan_complete']);self.assertEqual(result['shortage_ms'],3000)
        self.assertEqual(result['shots'][-1]['clip_id'],'outfit')
        self.assertNotIn('packing',[s['clip_id'] for s in result['shots']])

    def test_short_clip_keeps_precedence_over_longer_lower_ranked_clip(self):
        units,pools=parse(self.project,self.response,self.rows)
        pools['N2'][0]['suitable_contents'][0]['action_ranges']=[dict(start_ms=1000,end_ms=2500)]
        result=assemble(self.project,units,pools,self.rows)
        self.assertEqual(result['shots'][1]['clip_id'],'look')
        self.assertEqual(result['shots'][1]['duration_ms'],1500)

    def test_multiple_action_ranges_use_the_span_that_fits_the_planned_action(self):
        units,pools=parse(self.project,self.response,self.rows)
        pools['N2'][1]['suitable_contents'][0]['action_ranges']=[dict(start_ms=1000,end_ms=2000),dict(start_ms=12000,end_ms=17000)]
        result=assemble(self.project,units,pools,self.rows)
        self.assertTrue(result['plan_complete'])
        detail=next(s for s in result['shots'] if s['clip_id']=='detail')
        self.assertEqual((detail['source_start_ms'],detail['source_end_ms']),(12000,17000))

    def test_planned_source_crop_preserves_the_chosen_result_state(self):
        response=copy.deepcopy(self.response)
        response['paragraphs'][-1]['candidates'][0].update(source_start_ms=1000,source_end_ms=8000)
        units,pools=parse(self.project,response,self.rows)
        result=assemble(self.project,units,pools,self.rows)
        self.assertEqual((result['shots'][-1]['source_start_ms'],result['shots'][-1]['source_end_ms']),(1000,8000))
        response['paragraphs'][1]['candidates'][1].update(source_start_ms=0,source_end_ms=5000)
        units,pools=parse(self.project,response,self.rows)
        self.assertEqual((pools['N2'][1]['source_start_ms'],pools['N2'][1]['source_end_ms']),(12000,17000))

    def test_replacement_candidates_prioritize_current_purpose_and_allow_manual_choices(self):
        units,pools=parse(self.project,self.response,self.rows)
        value=dict(units=units,pools=pools,catalog=self.rows)
        choices=pool(self.project,dict(start_ms=3000,phase='main'),value)
        self.assertEqual([c['clip_id'] for c in choices[:2]],['look','detail'])
        self.assertEqual({c['clip_id'] for c in choices},{c['clip_id'] for c in self.rows})

    def test_one_continuous_action_can_cross_sentences_with_correct_capacity(self):
        response=copy.deepcopy(self.response)
        response['paragraphs'][0]['candidates'][0]['duration_ms']=3000
        response['paragraphs'][1]['candidates']=[dict(clip_id='result',use_id='U1',duration_ms=2000,reason='延续选定衣物的展示'),dict(clip_id='outfit',use_id='U1',duration_ms=6000,reason='展开成套搭配')]
        response['paragraphs'][2]['candidates']=[dict(clip_id='detail',use_id='U1',duration_ms=7000,reason='回到衣物细节回应满意的选择')]
        self.rows[2]['suitable_contents'][0]['action_ranges']=[dict(start_ms=10000,end_ms=18000)]
        units,pools=parse(self.project,response,self.rows)
        result=assemble(self.project,units,pools,self.rows)
        self.assertTrue(result['plan_complete'])
        first=result['shots'][0];self.assertEqual(first['text_ids'],['N1','N2'])
        self.assertEqual((first['source_start_ms'],first['source_end_ms']),(0,5000))
        self.assertIsInstance(result['available_unique_ms'],int)

    def test_visual_description_survives_missing_or_different_role_tags(self):
        c=copy.deepcopy(self.rows[0]);c['template_roles']=['opening']
        self.assertGreaterEqual(role_score(c,'main'),4)
        c['template_roles']=[];self.assertGreaterEqual(role_score(c,'main'),4)

    def test_hook_keeps_space_people_and_outfits_while_filtering_work_and_decor_focus(self):
        dress=dict(self.rows[0],visual_content='镜头沿窗前衣杆缓慢移动，灰色针织与白色外套形成成套陈列，绿植衬托衣物。')
        packing=dict(self.rows[4],visual_content='穿浅米色外套的工作人员在台面折口封装快递袋，处理面单。')
        flowers=dict(self.rows[1],visual_content='花瓶干花位于中央，白灰衣物放在台面边缘。')
        self.assertEqual(hook_candidates([packing,flowers,dress]),[dress])

    def test_hook_admits_clothing_free_space_and_background_flowers_and_rejects_work_synonyms(self):
        make=lambda cid,text:dict(self.rows[0],clip_id=cid,visual_content=text,suitable_contents=[])
        counter=make('counter','镜头沿店内缓慢右移，展开接待柜台、标志墙与圆环吊灯。')
        people=make('people','女子在衣架旁转身走来，驼色夹克与深色阔腿裤随步伐展开。')
        wide=make('wide','镜头横移，花瓶位于桌沿，后方展开沙发、陈列区与选衣女子。')
        steam=make('steam','黑袖工作人员手持蒸汽喷头上下处理针织上衣。')
        bag=make('bag','工作人员一手撑开黑色袋口，一手托住叠件交替推入衣物。')
        fold=make('fold','工作人员提起上衣，随后收折衣身，将领口朝上放到叠件旁。')
        self.assertEqual(hook_candidates([counter,people,wide,steam,bag,fold]),[counter,people,wide])

    def test_hook_excludes_directory_scoped_first_person_even_when_picture_is_usable(self):
        c=dict(self.rows[0],source_directory='D:/实体店素材/经四路店/第一视角/桃子',visual_content='镜头顺畅浏览店内陈列和整套衣物。')
        self.assertEqual(hook_candidates([c]),[])

    def test_opening_view_uses_real_subject_and_keeps_departure_for_later(self):
        from app.video.video_story_template import opening_view
        rack=dict(self.rows[0],source_directory='D:/高新店/店铺空镜素材',visual_content='镜头靠近衣架上并排悬挂的灰色外套。',suitable_contents=[])
        detail=dict(rack,visual_content='女子拉齐毛绒外套下摆，翻开前襟展示内里。')
        departure=dict(rack,source_directory='D:/高新店/顾客出门素材',visual_content='女子侧身站在玻璃门旁，肩背浅黄色购物袋。')
        self.assertEqual(opening_view(rack),'display');self.assertEqual(opening_view(detail),'display')
        self.assertIsNone(opening_view(departure))

    def test_prop_pairing_is_separate_from_a_complete_clothing_outfit(self):
        from app.video.video_story_template import opening_view
        c=dict(self.rows[0],visual_content='白墙前衣架悬挂毛绒外套，前景玻璃圆桌搭配木色桌座和花瓶，镜头从插花横移到衣物。',suitable_contents=[])
        self.assertEqual(opening_view(c),'display')
        from app.video.video_story_template import display_kind
        departure=dict(c,source_directory='D:/高新店/顾客出门素材',visual_content='女子穿灰色大衣和长裤，提袋走过玻璃门。')
        self.assertEqual(display_kind(departure),'service')

    def test_one_outfit_with_two_detail_uses_remains_one_continuous_presentation(self):
        from app.video.video_story_template import visual_targets
        c=dict(clip('outfit','main',8000),source_directory='D:/高新店/韩系混搭叠穿属性')
        c['suitable_contents']=[dict(use_id='U1',content='上装细节',action_ranges=[dict(start_ms=0,end_ms=3000)]),dict(use_id='U2',content='整体搭配',action_ranges=[dict(start_ms=4000,end_ms=8000)])]
        p=dict(self.project,duration_ms=7000,segments=[segment(1,'这套衣服的整体搭配。',0,7000)])
        response=dict(paragraphs=[dict(first_segment_id='S1',last_segment_id='S1',candidates=[dict(clip_id='outfit',use_id='U1',source_start_ms=0,source_end_ms=3000,duration_ms=3000),dict(clip_id='outfit',use_id='U2',source_start_ms=4000,source_end_ms=8000,duration_ms=4000)])])
        units,pools=parse(p,response,[c],visual_targets=visual_targets(p));result=assemble(p,units,pools,[c])
        self.assertTrue(result['plan_complete']);self.assertEqual(len(result['shots']),1);self.assertEqual(result['shots'][0]['duration_ms'],7000)

    def test_two_second_customer_intro_gives_way_to_outfits_under_background_copy(self):
        from app.video.video_story_template import visual_targets
        p=dict(self.project,duration_ms=18000,segments=[segment(1,'她是一名老师，今天来到店里挑衣服。',0,18000)])
        person=dict(clip('person','opening',18000),visual_content='女子站在镜前试穿外套，店员与她交流。')
        outfits=[dict(clip('outfit'+str(n),'main',8000),source_directory='D:/高新店/韩系混搭叠穿属性',visual_content='整套针织上衣与长裤搭配展开。') for n in range(3)]
        for c in [person,*outfits]:c['suitable_contents'][0]['action_ranges']=[dict(start_ms=0,end_ms=c['end_ms'])]
        response=dict(paragraphs=[dict(first_segment_id='S1',last_segment_id='S1',candidates=[dict(clip_id='person',use_id='U1',duration_ms=18000)])])
        units,pools=parse(p,response,[person,*outfits],hook_candidate_ids=['person'],visual_targets=visual_targets(p))
        result=assemble(p,units,pools,[person,*outfits])
        self.assertTrue(result['plan_complete']);self.assertEqual(result['shots'][0]['clip_id'],'person')
        self.assertLessEqual(result['shots'][0]['end_ms'],4000)
        self.assertGreaterEqual(result['visual_balance']['outfit_ms'],12000)
        self.assertGreaterEqual(result['visual_balance']['outfit_sources'],2)

    def test_hook_constraints_apply_only_to_the_actual_first_choice(self):
        units,pools=parse(self.project,self.response,self.rows,hook_candidate_ids=['look'])
        self.assertEqual(units[0]['hook_candidate_ids'],['look'])
        self.assertEqual(pools['N1'][0]['clip_id'],'result')
        units,pools=parse(self.project,self.response,self.rows,hook_candidate_ids=['result'])
        self.assertEqual(pools['N1'][0]['clip_id'],'result')

    def test_hook_duration_fill_keeps_the_entire_hook_in_broll(self):
        units,pools=parse(self.project,self.response,self.rows)
        first=dict(units[0],estimated_end_ms=6000,hook_end_ms=6000,hook_candidate_ids=['result'])
        pools['N1'].append(dict(self.rows[-1],selected_use_id='U1',narrative_plan=True,planned_duration_ms=6000))
        result=assemble(dict(self.project,duration_ms=6000),[first],{'N1':pools['N1']},self.rows)
        self.assertEqual([s['clip_id'] for s in result['shots']],['result'])
        self.assertEqual(result['shortage_ms'],1000)

    def test_overlapping_evidence_windows_form_one_continuous_action(self):
        response=copy.deepcopy(self.response)
        self.rows[3]['suitable_contents'][0]['action_ranges']=[dict(start_ms=0,end_ms=4000),dict(start_ms=3000,end_ms=7000),dict(start_ms=6000,end_ms=8000)]
        response['paragraphs'][-1]['candidates'][0].update(source_start_ms=1000,source_end_ms=8000)
        units,pools=parse(self.project,response,self.rows)
        result=assemble(self.project,units,pools,self.rows)
        self.assertTrue(result['plan_complete']);self.assertEqual(result['shots'][-1]['duration_ms'],7000)

    def test_first_shot_replacement_offers_unused_clothing_broll(self):
        self.rows[0]['visual_content']='工作人员将衣物装入购物袋并整理提带。'
        units,pools=parse(self.project,self.response,self.rows)
        value=dict(units=units,pools=pools,catalog=self.rows)
        choices=pool(self.project,dict(start_ms=0,phase='opening'),value)
        self.assertNotIn('result',[c['clip_id'] for c in choices]);self.assertIn('look',[c['clip_id'] for c in choices])

    def test_bad_anchors_or_unknown_references_are_normalized(self):
        for change in ('missing_end','overlap','unknown_use','foreign_clip'):
            response=copy.deepcopy(self.response)
            if change=='missing_end':response['paragraphs'].pop()
            elif change=='overlap':response['paragraphs'][1]['first_segment_id']='S1'
            elif change=='unknown_use':response['paragraphs'][0]['candidates'][0]['use_id']='U99'
            else:response['paragraphs'][0]['candidates'][0]['clip_id']='foreign'
            with self.subTest(change=change):
                units,pools=parse(self.project,response,self.rows)
                self.assertEqual(units[0]['estimated_start_ms'],0);self.assertEqual(units[-1]['estimated_end_ms'],18000)
                self.assertEqual(''.join(u['original_text'] for u in units),''.join(s['text'] for s in self.project['segments']))
                self.assertTrue(all(c['clip_id'] in {r['clip_id'] for r in self.rows} for rows in pools.values() for c in rows))

    def test_annotation_cleanup_uses_existing_editing_facts(self):
        response=copy.deepcopy(self.response)
        for row in response['paragraphs']:
            row['purpose']='简单不等于随便。';row['visual_progression']='看衣服好不好看。'
            for c in row['candidates']:c['reason']='有点质感，不能光图方便。'
        self.rows[1]['suitable_contents'][0]['editing_method']='保留展开衣身、对齐袖子和摆放完成的动作。'
        units,pools=parse(self.project,response,self.rows)
        result=assemble(self.project,units,pools,self.rows)
        self.assertTrue(result['plan_complete']);self.assertEqual([s['clip_id'] for s in result['shots']],['result','look','detail','outfit'])
        self.assertEqual(pools['N2'][0]['reason'],'保留展开衣身、对齐袖子和摆放完成的动作。')

    def test_wrong_field_types_and_missing_paragraphs_still_cover_the_copy(self):
        for response in ({},dict(paragraphs='invalid'),dict(paragraphs=[dict(candidates=[dict(clip_id=['bad'],use_id=[],duration_ms='NaN')])])):
            units,pools=parse(self.project,response,self.rows)
            self.assertEqual(units[0]['estimated_start_ms'],0);self.assertEqual(units[-1]['estimated_end_ms'],18000)
            self.assertTrue(pools[units[0]['unit_id']])


if __name__=='__main__':unittest.main()
