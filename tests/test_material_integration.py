"""素材整合：阶段归类、人物归属、造型配对与时长控制的离线回归。"""
import unittest

from app.video import video_material_integration as mi


def body(visual, uses=()):
    return dict(visual_content=visual, suitable_contents=[dict(content=u) for u in uses])


def row(name, stage, start, end, text, asset=None, day='2026-11-23',
        created='2026-12-01T00:00:00.000+00:00'):
    return dict(asset_id=asset or (stage + name), clip_id='C1', name=name,
                path='assets/%s.mov' % (asset or stage + name), category='第一视角',
                created_at=created, duration_ms=end, has_audio=True, cover=None, preview=None,
                start_ms=start, end_ms=end, stage=stage, matched=[stage],
                hits={stage: 3}, text=text, day=day,
                hands=mi.hands(dict(text=text)),
                items=mi.garment_items(text), details=mi.garment_details(text))


class ClassifyTests(unittest.TestCase):
    def test_stage_order_is_fixed(self):
        self.assertEqual(mi.ORDER, ('pick', 'iron', 'fold', 'pack'))
        self.assertEqual([s['key'] for s in mi.STAGES], ['pick', 'fold', 'pack'])

    def test_classify_by_action(self):
        cases = [
            ('双手从衣架上取下灰色针织衫，并拢衣架走向柜台', 'pick'),
            ('在木桌上铺平针织衫，抚平肩胸后对折叠放', 'fold'),
            ('用透明胶带绕过包裹封口，贴好面单后扫码', 'pack'),
            ('挂烫机喷出蒸汽，熨平外套衣身', 'iron'),
            ('木桌上平铺米白马甲，双手抚平衣身前襟', 'fold'),
            ('俯拍桌面，右手拿记号笔在快递袋上写黑色标记', 'pack'),
        ]
        for visual, expect in cases:
            with self.subTest(visual=visual):
                primary, matched, _ = mi.classify(body(visual))
                self.assertEqual(primary, expect)
                self.assertIn(expect, matched)

    def test_unrelated_footage_is_dropped(self):
        primary, matched, hits = mi.classify(body('镜头扫过空荡的店门口街道'))
        self.assertIsNone(primary)
        self.assertEqual(matched, [])
        self.assertEqual(hits, {})

    def test_subtype_splits_repeated_actions(self):
        self.assertEqual(mi.subtype('pack', dict(text='右手用记号笔在包裹上书写黑色标记')), 'write')
        self.assertEqual(mi.subtype('pack', dict(text='揭开透明胶带绕过包裹封口')), 'seal')
        self.assertEqual(mi.subtype('fold', dict(text='双手抚平前襟后对折')), 'flatten')
        self.assertEqual(mi.subtype('pick', dict(text='从衣架取下外套')), 'rack')


class PersonTests(unittest.TestCase):
    def test_customer_shot_is_rejected(self):
        # 柜台接待顾客不是本人配货，必须剔除。
        self.assertTrue(mi.third_person(dict(text='柜台内的人扶正购物袋，女子接袋提起，转身走向衣架')))

    def test_shelf_only_shot_is_rejected(self):
        self.assertTrue(mi.third_person(dict(text='木质展示柜内，白色毛领夹克与灰色针织衫沿金属杆悬挂，底部摆有运动鞋')))

    def test_operator_shot_is_kept(self):
        self.assertFalse(mi.third_person(dict(text='戴银色戒指的双手在木桌上抚平针织衫')))

    def test_hands_features(self):
        # 返回命中的原始词，便于排查是哪个特征把人物归到一起。
        self.assertIn('银色戒指', mi.hands(dict(text='戴银色戒指的右手')))
        self.assertIn('深色美甲', mi.hands(dict(text='涂深色美甲的手')))
        self.assertFalse(mi.hands(dict(text='陈列柜里挂着外套')))


class GarmentTests(unittest.TestCase):
    def test_colour_before_kind(self):
        items = mi.garment_items('取出深棕色毛领短外套和浅蓝色立领绗缝马甲')
        self.assertIn(('棕', '外套'), items)
        self.assertIn(('蓝', '马甲'), items)

    def test_longest_kind_wins(self):
        items = mi.garment_items('蓝色水洗牛仔裤铺在桌面')
        self.assertIn(('蓝', '牛仔裤'), items)
        self.assertNotIn(('蓝', '裤'), items)

    def test_overlap_scores_exact_and_loose(self):
        a = {('灰', '针织衫'), ('棕', '外套')}
        self.assertEqual(mi.item_overlap(a, {('灰', '针织衫')}), 1)
        self.assertEqual(mi.item_overlap(a, {('白', '外套')}), 0.5)
        self.assertEqual(mi.item_overlap(a, {('蓝', '长裤')}), 0)


class PairingTests(unittest.TestCase):
    def test_outfit_needs_same_clothes_on_the_table(self):
        picks = [row('p1', 'pick', 0, 6000, '从衣架取下棕色绒毛外套', asset='p1'),
                 row('p2', 'pick', 0, 6000, '从衣架取下蓝色牛仔裤', asset='p2')]
        folds = [row('f1', 'fold', 0, 6000, '木桌上铺平蓝色牛仔裤并抚平裤腿', asset='f1')]
        outfits, _ = mi.outfits_from(picks, folds, 4, 6000)
        self.assertEqual(len(outfits), 1)
        self.assertEqual(outfits[0]['pick']['asset_id'], 'p2')
        self.assertEqual(outfits[0]['fold']['asset_id'], 'f1')

    def test_same_file_needs_non_overlapping_times(self):
        picks = [row('s', 'pick', 0, 6000, '从衣架取下灰色针织衫', asset='s')]
        folds = [row('s', 'fold', 3000, 9000, '木桌上铺平灰色针织衫', asset='s')]
        self.assertEqual(mi.outfits_from(picks, folds, 4, 6000)[0], [])

    def test_same_file_allowed_when_times_differ(self):
        picks = [row('s', 'pick', 0, 6000, '从衣架取下灰色针织衫', asset='s')]
        folds = [row('s', 'fold', 14000, 20000, '木桌上铺平灰色针织衫', asset='s')]
        self.assertEqual(len(mi.outfits_from(picks, folds, 4, 6000)[0]), 1)


class PlanTests(unittest.TestCase):
    def pool(self):
        items = [
            row('p1', 'pick', 0, 8000, '从衣架取下棕色毛绒外套', asset='p1'),
            row('p2', 'pick', 0, 8000, '从衣架取下蓝色牛仔裤后并拢衣架比对', asset='p2'),
            row('f1', 'fold', 0, 8000, '木桌上铺平棕色毛绒外套并抚平前襟', asset='f1'),
            row('f2', 'fold', 0, 8000, '木桌上抚平蓝色牛仔裤的裤腿并折叠', asset='f2'),
            row('k1', 'pack', 0, 9000, '双手提起包裹移向陈列架，松手后放稳', asset='k1'),
            row('k2', 'pack', 0, 9000, '拿记号笔在快递袋上书写标记', asset='k2'),
        ]
        return items

    def test_pack_is_a_single_final_shot(self):
        shots, stage_items, _, _, _ = mi.plan_shots(self.pool(), target_ms=30000,
                                                    per_stage_cap=8, max_shot_ms=6000,
                                                    stages=['pick', 'fold', 'pack'])
        self.assertEqual(len(stage_items['pack']), 1)
        self.assertEqual(shots[-1]['stage'], 'pack', '发货必须是最后一段')

    def test_pack_prefers_the_hand_off(self):
        _shots, stage_items, _, _, _ = mi.plan_shots(self.pool(), target_ms=30000,
                                                     per_stage_cap=8, max_shot_ms=6000,
                                                     stages=['pick', 'fold', 'pack'])
        self.assertEqual(stage_items['pack'][0]['asset_id'], 'k1')

    def test_stations_are_ordered(self):
        shots, _, _, _, _ = mi.plan_shots(self.pool(), target_ms=30000, per_stage_cap=8,
                                          max_shot_ms=6000, stages=['pick', 'fold', 'pack'])
        order = [s['stage'] for s in shots]
        self.assertEqual(order, sorted(order, key=lambda k: mi.ORDER.index(k)))

    def test_no_repeated_source_range(self):
        shots, _, _, _, _ = mi.plan_shots(self.pool(), target_ms=60000, per_stage_cap=8,
                                          max_shot_ms=6000, stages=['pick', 'fold', 'pack'])
        spans = {}
        for shot in shots:
            for lo, hi in spans.setdefault(shot['asset_id'], []):
                self.assertTrue(shot['source_end_ms'] <= lo or shot['source_start_ms'] >= hi)
            spans[shot['asset_id']].append((shot['source_start_ms'], shot['source_end_ms']))

    def test_single_source_day(self):
        rows = self.pool() + [
            row('x1', 'pick', 0, 8000, '从衣架取下米白毛衣', asset='x1', day='2026-11-18'),
            row('x2', 'fold', 0, 8000, '木桌上铺平米白毛衣', asset='x2', day='2026-11-18'),
            row('x3', 'pack', 0, 8000, '双手提起包裹放到地面', asset='x3', day='2026-11-18'),
        ]
        _shots, _stage_items, _, _, day = mi.plan_shots(rows, target_ms=30000, per_stage_cap=8,
                                                        max_shot_ms=6000,
                                                        stages=['pick', 'fold', 'pack'])
        self.assertTrue(day)
        picked = [r for r in rows if r['day'] != day]
        self.assertNotIn('x1', [s.get('asset_id') for s in _shots])
        self.assertTrue(picked)

    def test_fold_shots_carry_outfit_index(self):
        shots, _, _, outfits, _ = mi.plan_shots(self.pool(), target_ms=30000, per_stage_cap=8,
                                                max_shot_ms=6000, stages=['pick', 'fold', 'pack'])
        self.assertTrue(outfits)
        folds = [s for s in shots if s['stage'] == 'fold']
        self.assertTrue(all(s.get('outfits') for s in folds))
        self.assertTrue(all(s['asset_name'] for s in shots))

    def test_duration_tracks_target(self):
        for target in (60000, 120000):
            shots, _, _, _, _ = mi.plan_shots(self.pool(), target_ms=target, per_stage_cap=8,
                                              max_shot_ms=6000, stages=['pick', 'fold', 'pack'])
            total = sum(s['shot_ms'] for s in shots)
            # 素材有限时允许填不满，但目标越长不会更短。
            self.assertGreater(total, 0)
        short, _, _, _, _ = mi.plan_shots(self.pool(), target_ms=30000, per_stage_cap=8,
                                          max_shot_ms=6000, stages=['pick', 'fold', 'pack'])
        long, _, _, _, _ = mi.plan_shots(self.pool(), target_ms=120000, per_stage_cap=8,
                                         max_shot_ms=6000, stages=['pick', 'fold', 'pack'])
        self.assertGreaterEqual(sum(s['shot_ms'] for s in long), sum(s['shot_ms'] for s in short))




class EditPlanTests(unittest.TestCase):
    def setUp(self):
        import json
        from unittest.mock import Mock

        self.service = object.__new__(mi.MaterialIntegration)
        plan = dict(shots=[
            dict(stage='pick', source_start_ms=1000, source_end_ms=5000, outfit_index=1),
            dict(stage='fold', source_start_ms=0, source_end_ms=2000, outfit_index=1),
        ], stages=[dict(key='pick'), dict(key='fold')], outfits=[dict(index=1)])
        self.service._row = Mock(return_value=dict(body=json.dumps(plan)))
        self.service._save = Mock(side_effect=lambda edited: edited)
        self.service._require_pov = Mock()

    def test_split_and_speed_retime_all_tracks(self):
        plan = self.service.edit('original', dict(shots=[
            dict(source=0, in_ms=1000, out_ms=3000, speed=2),
            dict(source=0, in_ms=3000, out_ms=5000, speed=1),
            dict(source=1, in_ms=0, out_ms=2000, speed=0.5),
        ]))
        self.assertEqual([s['start_ms'] for s in plan['shots']], [0, 1000, 3000])
        self.assertEqual(plan['duration_ms'], 7000)
        self.assertEqual(plan['total_frames'], 210)
        self.assertEqual(plan['matched_fold_count'], 1)
        self.assertIsNone(plan['speed'])
        self.assertEqual(plan['edited_from'], 'original')

    def test_rejects_overlaps_and_cross_stage_order(self):
        pick = dict(source=0, in_ms=1000, out_ms=4000, speed=1)
        with self.assertRaisesRegex(ValueError, '重叠'):
            self.service.edit('original', dict(shots=[pick, dict(pick, in_ms=3000)]))
        with self.assertRaisesRegex(ValueError, '同一阶段'):
            self.service.edit('original', dict(shots=[dict(source=1, in_ms=0, out_ms=1000, speed=1), pick]))
        self.service._save.assert_not_called()




class LaisenTimingTests(unittest.TestCase):
    def test_short_complete_clause_preferred_to_long_opening(self):
        from app.video.video_material_speech import snap

        segments = [
            dict(start_ms=0, end_ms=8100, text='这个卫衣这一款的版型比较宽松。'),
            dict(start_ms=8300, end_ms=10600, text='这个外套袖口有纹理。'),
        ]
        style = mi.LAISEN_STYLE
        args = dict(duration_ms=11000, want_ms=style['pick_target_ms'],
                    min_ms=style['pick_min_ms'], max_ms=style['pick_preferred_max_ms'],
                    prefer='opening', single_clause=True)
        start, end, found, text = snap(segments, **args)
        self.assertTrue(found)
        self.assertIn('袖口', text)
        self.assertLessEqual(end - start, 5000)

        start, end, found, text = snap(segments[:1], **args)
        self.assertTrue(found)
        self.assertIn('版型', text)
        self.assertGreater(end - start, 5000)

if __name__ == '__main__':
    unittest.main()


class PovPolicyTests(unittest.TestCase):
    def test_only_pov_in_supported_stages_reaches_tagged_candidates(self):
        def material(identifier, category, stage, store='jingsilu'):
            return dict(id=identifier, name=identifier, path='assets/example.mp4',
                        category=category, store_id=store, tags=dict(stage=stage))
        rows = mi.tagged_pov_items([
            material('good', '第一视角', 'pick'),
            material('empty', '', 'pick'),
            material('third', '顾客出门素材', 'pack'),
            material('iron', '第一视角', 'iron'),
            material('different-store', '第一视角', 'fold', 'gaoxin'),
        ], 'jingsilu')
        self.assertEqual([r['asset_id'] for r in rows], ['good'])

    def test_generation_rejects_iron_and_non_pov_category(self):
        with self.assertRaisesRegex(ValueError, '仅支持配货'):
            mi.build(None, dict(store_id='jingsilu', stages=['pick', 'fold', 'pack', 'iron']))
        with self.assertRaisesRegex(ValueError, '仅支持第一视角'):
            mi.build(None, dict(store_id='jingsilu', category='店铺空镜素材'))


class ConfirmedFlowTests(unittest.TestCase):
    def candidate(self, stage, outfit='A', batch='B', orientation='portrait'):
        return dict(stage=stage, confirmed_stage=stage, outfit_id=outfit, shoot_batch=batch,
                    orientation=orientation, name=stage, asset_id=stage+outfit+batch,
                    start_ms=0, end_ms=8000)

    def test_only_complete_same_batch_same_outfit_is_used(self):
        candidates = [self.candidate(stage) for stage in mi.FLOW] + [
            self.candidate('pick', 'X'), self.candidate('fold', 'X'),
            self.candidate('pack', 'X', batch='another'),
        ]
        shots, outfits, _ = mi.confirmed_shots(candidates, '9:16', 120000, 3000, 6)
        self.assertEqual([shot['stage'] for shot in shots], list(mi.FLOW))
        self.assertTrue(mi.checked_sequence(shots))
        self.assertEqual([shot['source_end_ms'] for shot in shots], [8000]*3)
        self.assertEqual(len(outfits), 1)
        self.assertFalse(mi.checked_sequence([shots[0], shots[2], shots[1]]))

    def test_missing_packing_rejects_and_does_not_use_landscape(self):
        candidates = [self.candidate('pick'), self.candidate('fold'),
                      self.candidate('pack', orientation='landscape')]
        with self.assertRaisesRegex(ValueError, '暂无完整'):
            mi.confirmed_shots(candidates, '9:16', 120000, 6000, 6)
