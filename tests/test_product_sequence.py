import unittest

from app.video import video_product_sequence as ps
from app.video.video_fast_matching import validate_timeline


def clip(cid, text, end=8000, asset=None, folder='打包熨烫视频', group=None, start=0):
    asset = asset or 'A-' + cid
    return dict(clip_id=cid, id=cid, analysis_id='R-' + asset, asset_id=asset, asset_name=asset + '.mov', fingerprint='f-' + asset,
                start_ms=start, end_ms=end, source_duration_ms=max(end, 60000), visual_content=text,
                source_directory='D:\\素材\\高新店\\' + folder, suitable_contents=[],
                content_key=cid, content_group_id=group or cid, content_conflicts=[])


OPENING = clip('open', '明亮服装店内，多名女子在落地镜前选衣、试穿，旁边女子交流。', folder='店铺空镜素材')
INTERIOR = clip('space', '镜头沿店内缓慢右移，从首饰柜转向白色接待柜台与标志墙。', folder='店铺空镜素材')
PULL_A = clip('pullA', '展示者提住木衣架挂钩，缓慢上移整套衣物。米杏色圆领开衫带同色纽扣，内搭白衬衫，下配蓝色牛仔裤。', folder='穿搭\\大学老师')
FOLD_A = clip('foldA', '工作人员重新提起米杏色毛绒针织开衫，展开后将两只长袖横折到胸前，再折合衣身压平。', end=14000)
PULL_B = clip('pullB', '工作人员提起已扣合的驼色绒毛开衫，衣身垂落摆动，再展开铺回台面。', end=6000)
IRON_B = clip('ironB', '驼色绒毛开衫挂在立架上，操作者牵住衣袖，将挂烫喷头从胸前移到下摆。', end=10000)
FOLD_OTHER = clip('foldX', '工作人员提起灰褐色长袖针织上衣，撑开后收拢袖身并折成方形。', end=9000)
PACK = clip('pack', '操作者将衣物托起送入淡黄色手提袋，整理袋口和提带。', end=12000)
LEAVE = clip('leave', '女子肩背、手提两只浅黄色购物袋，拉开玻璃门走向街边。', end=6000, folder='顾客出门素材')
CHECKOUT = clip('scan', '工作人员持扫码器逐件对准吊牌条码。', end=8000)


def merged(items):
    """Stage sequence with consecutive beats of one clip collapsed."""
    out = []
    for i in items:
        if not i.get('beat_of'):
            out.append(i)
    return out


def context(catalog, duration=40000):
    units = [dict(unit_id='N1', segment_ids=['s1'], original_text='文案', estimated_start_ms=0, estimated_end_ms=duration)]
    return dict(project=dict(duration_ms=duration), units=units, catalog=catalog, pools={'N1': []})


class StageTests(unittest.TestCase):
    def test_classifies_each_role(self):
        self.assertEqual(ps.stage(OPENING), 'opening')
        self.assertEqual(ps.stage(INTERIOR), 'opening')
        self.assertEqual(ps.stage(PULL_A), 'pull')
        self.assertEqual(ps.stage(PULL_B), 'pull')
        self.assertEqual(ps.stage(IRON_B), 'iron')
        self.assertEqual(ps.stage(FOLD_OTHER), 'pull_care')
        self.assertEqual(ps.stage(PACK), 'pack')
        self.assertEqual(ps.stage(LEAVE), 'leave')
        self.assertEqual(ps.stage(CHECKOUT), 'checkout')

    def test_leaving_scene_with_folding_sign_is_not_a_fold(self):
        c = clip('door', '女子携浅黄色双袋迈步，跨过条纹地垫走向街边，门外可见电动车与折叠标牌。', folder='顾客出门素材')
        self.assertEqual(ps.stage(c), 'leave')

    def test_multi_garment_fold_has_no_single_garment_role(self):
        c = clip('multi', '工作人员依次折叠蓝色牛仔裤、白色上衣和米杏色开衫，最后摆成三个衣叠。')
        self.assertIsNone(ps.stage(c))


class MatchTests(unittest.TestCase):
    def test_same_garment_matches_and_other_garment_does_not(self):
        self.assertGreater(ps.garment_match(PULL_A, FOLD_A), 0)
        self.assertGreater(ps.garment_match(PULL_B, IRON_B), 0)
        self.assertEqual(ps.garment_match(PULL_A, FOLD_OTHER), 0)
        self.assertEqual(ps.garment_match(PULL_A, IRON_B), 0)

    def test_outfit_secondary_garment_does_not_pair(self):
        jeans = clip('jeans', '工作人员抓住蓝色水洗牛仔裤腰头提起翻面，再折回裤身并对折摆正。')
        self.assertEqual(ps.garment_match(PULL_A, jeans), 0)


class BuildTests(unittest.TestCase):
    def build(self, catalog, duration=40000):
        ctx = context(catalog, duration)
        return ps.build(ctx['project'], ctx, top_k=3)

    def test_order_opening_garments_then_pack_and_leave(self):
        result = self.build([LEAVE, CHECKOUT, FOLD_A, PACK, IRON_B, PULL_B, OPENING, INTERIOR, PULL_A, FOLD_OTHER], 55000)
        items = result['items']
        stages = [i['sequence_stage'] for i in merged(items)]
        self.assertEqual(stages[0], 'opening')
        middle = [i for i in merged(items) if i['sequence_stage'] in ('pull', 'iron', 'fold', 'pull_care')]
        self.assertTrue(middle)
        groups = {}
        for i in middle:
            groups.setdefault(i['garment_group'], []).append(i)
        for rows in groups.values():
            kinds = [i['sequence_stage'] for i in rows]
            self.assertIn(kinds, (['pull', 'fold'], ['pull', 'iron'], ['pull', 'fold', 'iron'], ['pull_care']))
        pairs = {tuple(i['clip_id'] for i in rows) for rows in groups.values() if len(rows) >= 2}
        self.assertIn(('pullA', 'foldA'), pairs)
        self.assertIn(('pullB', 'ironB'), pairs)
        self.assertEqual(stages[-3:], ['checkout', 'pack', 'leave'])
        validate_timeline(items, 55000)
        self.assertTrue(result['plan_complete'])
        self.assertEqual(result['ending']['state'], 'customer_response')

    def test_same_content_group_is_never_paired(self):
        pull = clip('p', '展示者提起驼色绒毛开衫并展开铺回。', asset='S', group='G1', end=5000)
        fold = clip('f', '工作人员将驼色绒毛开衫长袖横折，再对折成矩形。', asset='S', group='G1', start=5000, end=12000)
        with self.assertRaises(ps.SequenceUnavailable):
            self.build([OPENING, pull, fold, PACK, LEAVE], 20000)

    def test_missing_garment_pairs_is_reported(self):
        with self.assertRaises(ps.SequenceUnavailable):
            self.build([OPENING, PACK, LEAVE, CHECKOUT], 20000)

    def test_slow_fold_uses_bounded_speed(self):
        result = self.build([OPENING, PULL_A, FOLD_A, PULL_B, IRON_B, PACK, LEAVE], 30000)
        for item in result['items']:
            self.assertGreaterEqual(item.get('playback_rate', 1), 1)
            self.assertLessEqual(item.get('playback_rate', 1), ps.PULL_RATE)


if __name__ == '__main__':
    unittest.main()


class ReferenceRuleTests(unittest.TestCase):
    def test_pull_fold_iron_of_one_garment_in_order(self):
        pull = clip('vp', '展示者提住衣架挂钩缓慢上移，灰色毛绒立领马甲敞襟，内搭灰色针织。', end=7000)
        iron = clip('vi', '灰色毛绒立领马甲挂在立架上，工作人员手持蒸汽喷头熨烫前片。', end=9000)
        fold = clip('vf', '工作人员拉上灰色毛绒立领马甲拉链，将两侧向中间横折，再对折成方形。', end=10000)
        ctx = context([OPENING, pull, iron, fold, CHECKOUT, PACK, LEAVE], 45000)
        stages = [i['sequence_stage'] for i in merged(ps.build(ctx['project'], ctx, top_k=2)['items'])]
        self.assertEqual(stages, ['opening', 'pull', 'fold', 'iron', 'checkout', 'pack', 'leave'])

    def test_set_tag_limits_product_stages_only(self):
        tagged = lambda c: dict(c, asset_tags=[ps.SET_TAG])
        catalog = [OPENING, LEAVE, tagged(PULL_A), tagged(FOLD_A), tagged(PACK), PULL_B, IRON_B, CHECKOUT]
        ctx = context(catalog, 30000)
        used = [i['clip_id'] for i in ps.build(ctx['project'], ctx, top_k=2)['items']]
        self.assertIn('open', used); self.assertIn('leave', used)
        self.assertNotIn('pullB', used); self.assertNotIn('ironB', used); self.assertNotIn('scan', used)


class DescriptionTests(unittest.TestCase):
    def test_other_folded_pieces_nearby_do_not_make_a_multi_garment_shot(self):
        c = clip('f', '工作人员抬起翻转黑色绒毛外套，将长袖收向中间并折叠，再把外套移到另两件叠装旁抚平。')
        self.assertIn(ps.stage(c), ('fold', 'pull_care'))

    def test_worker_clothing_is_not_the_garment(self):
        c = clip('i', '门店内，穿黑色上衣的工作人员扶住米白色绒面马甲下摆，手持挂烫头沿前襟往复移动。')
        self.assertEqual(ps.garments(c)[0][0], 'vest')
        self.assertIn('米', ps.garments(c)[0][1])


class LengthPreferenceTests(unittest.TestCase):
    def test_leaving_shot_prefers_a_clip_that_fills_its_slot(self):
        short = clip('leaveShort', '女子提袋跨过条纹地垫走出玻璃门。', end=1600, folder='顾客出门素材')
        ctx = context([OPENING, PULL_A, FOLD_A, PACK, short, LEAVE], 30000)
        ctx['pools'] = {'N1': [dict(short, model_selected=True)]}
        items = ps.build(ctx['project'], ctx, top_k=2)['items']
        self.assertEqual(items[-1]['clip_id'], 'leave')


class PaceAndToneTests(unittest.TestCase):
    def test_pull_shots_play_faster_and_nothing_is_graded(self):
        ctx = context([OPENING, PULL_A, FOLD_A, PULL_B, IRON_B, PACK, LEAVE], 40000)
        items = ps.build(ctx['project'], ctx, top_k=2)['items']
        pulls = [i for i in items if i['sequence_stage'] == 'pull']
        self.assertTrue(pulls)
        for i in pulls:
            self.assertAlmostEqual(i['playback_rate'], ps.PULL_RATE, places=2)
        # Footage is used as shot: no shot carries a brightness/tone adjustment.
        self.assertFalse(any('grade' in i for i in items))
        validate_timeline(items, 40000)


class ShortPullTests(unittest.TestCase):
    def test_short_pull_source_still_fills_the_timeline(self):
        short_pull = clip('sp', '展示者提住衣架挂钩缓慢上移，米杏色圆领开衫带同色纽扣。', end=5000, folder='穿搭')
        for duration in (30000, 33333, 36000):
            ctx = context([OPENING, short_pull, FOLD_A, PULL_B, IRON_B, CHECKOUT, PACK, LEAVE], duration)
            items = ps.build(ctx['project'], ctx, top_k=2)['items']
            validate_timeline(items, duration)
            for i in items:
                if i['sequence_stage'] == 'pull':
                    self.assertAlmostEqual(i['playback_rate'], ps.PULL_RATE, places=2)


class OnlyPullsAreFasterTests(unittest.TestCase):
    def test_non_pull_shots_play_at_normal_speed(self):
        ctx = context([OPENING, PULL_A, FOLD_A, PULL_B, IRON_B, CHECKOUT, PACK, LEAVE, FOLD_OTHER], 55000)
        for item in ps.build(ctx['project'], ctx, top_k=2)['items']:
            expected = ps.PULL_RATE if item['sequence_stage'] == 'pull' else 1
            self.assertAlmostEqual(item.get('playback_rate', 1), expected, places=2, msg=item['sequence_stage'])


class CutsAndGarmentTagTests(unittest.TestCase):
    def test_shots_are_short_opening_and_exit_are_single(self):
        ctx = context([OPENING, PULL_A, FOLD_A, PULL_B, IRON_B, CHECKOUT, PACK, LEAVE], 34000)
        items = ps.build(ctx['project'], ctx, top_k=2)['items']
        validate_timeline(items, 34000)
        for i in items:
            if i['sequence_stage'] not in ('opening', 'leave'):
                self.assertLessEqual(i['duration_ms'], ps.MAX_SHOT)
        self.assertEqual(sum(i['sequence_stage'] == 'opening' for i in items), 1)
        self.assertLessEqual(items[0]['duration_ms'], ps.OPENING_MAX)
        self.assertEqual(sum(i['sequence_stage'] == 'leave' for i in items), 1)
        self.assertEqual(items[-1]['sequence_stage'], 'leave')

    def test_beats_move_forward_through_one_action(self):
        ctx = context([OPENING, PULL_A, FOLD_A, PULL_B, IRON_B, CHECKOUT, PACK, LEAVE], 34000)
        items = ps.build(ctx['project'], ctx, top_k=2)['items']
        for prev, cur in zip(items, items[1:]):
            if cur.get('beat_of'):
                self.assertEqual(cur['beat_of'], prev['id'])
                self.assertEqual(cur['clip_id'], prev['clip_id'])
                self.assertGreaterEqual(cur['source_start_ms'], prev['source_end_ms'])

    def test_explicit_garment_tags_choose_garments_and_order(self):
        tag = lambda c, *t: dict(c, asset_tags=[ps.SET_TAG, *t])
        jacket_pull = clip('jp', '展示者提住衣架挂钩缓慢上移，浅粉米色圆领毛绒短外套带花形扣。', end=9000, folder='穿搭')
        jacket_fold = clip('jf', '女子把浅驼毛绒外套两只长袖依次横折到衣身上，再将衣身对折成长方形。', end=6000)
        catalog = [OPENING, LEAVE, tag(PACK), tag(CHECKOUT),
                   tag(PULL_A, '衣物1:米杏开衫'), tag(FOLD_A, '衣物1:米杏开衫'),
                   tag(jacket_pull, '衣物2:驼色毛绒外套'), tag(jacket_fold, '衣物2:驼色毛绒外套'),
                   tag(PULL_B), tag(IRON_B)]
        ctx = context(catalog, 30000)
        items = merged(ps.build(ctx['project'], ctx, top_k=2)['items'])
        middle = [(i['clip_id'], i['sequence_stage']) for i in items if i['phase'] == 'main']
        self.assertEqual(middle, [('pullA', 'pull'), ('foldA', 'fold'), ('jp', 'pull'), ('jf', 'fold')])

    def test_sleeves_folded_in_turn_is_one_garment(self):
        c = clip('s', '女子把浅驼毛绒外套两只长袖依次横折到衣身上，双掌抚平，再将衣身对折成厚实长方形。')
        self.assertIn(ps.stage(c), ('fold', 'pull_care'))


class TightenedEditTests(unittest.TestCase):
    def build(self, duration=None):
        catalog = [OPENING, PULL_A, FOLD_A, PULL_B, IRON_B, CHECKOUT, PACK, LEAVE]
        ctx = context(catalog, duration or 40000)
        return ps.build(ctx['project'], ctx, top_k=2)['items']

    def test_pulls_are_single_two_second_shots_at_2x(self):
        for i in self.build():
            if i['sequence_stage'] == 'pull':
                self.assertEqual(i['duration_ms'], 2000)
                self.assertAlmostEqual(i['playback_rate'], 2.0, places=2)
                self.assertFalse(i.get('beat_of'))

    def test_fold_and_pack_show_only_start_and_finished_state(self):
        items = self.build()
        for kind in ('fold', 'pack'):
            shots = [i for i in items if i['sequence_stage'] == kind]
            self.assertEqual(len(shots), 2, kind)
            clip = next(c for c in (FOLD_A, PACK) if c['clip_id'] == shots[0]['clip_id'])
            self.assertEqual(shots[0]['source_start_ms'], clip['start_ms'])
            self.assertEqual(shots[1]['source_end_ms'], clip['end_ms'])


class ReviewedSequenceTests(unittest.TestCase):
    def test_only_reviewed_complete_groups_and_adjacent_actions(self):
        def reviewed(c, outfit, role, styles=()):
            return dict(c, outfit_id=outfit, sequence_role=role, outfit_styles=styles)

        pull = reviewed(clip('adjPull', '黑色外套展开', asset='adjacent', group='similar'),
                        '黑色', 'pull', ['白领'])
        fold = reviewed(clip('adjFold', '黑色外套折好', start=8000, end=17000,
                             asset='adjacent', group='similar'), '黑色', 'fold')
        pull['content_conflicts'] = [fold['clip_id']]
        fold['content_conflicts'] = [pull['clip_id']]
        iron = reviewed(clip('adjIron', '黑色外套熨烫'), '黑色', 'iron')
        cream = [reviewed(c, '米杏', role) for c, role in zip(
            (PULL_A, FOLD_A, clip('ironA', '米杏开衫熨烫')), ps.OUTFIT_ROLES)]
        incomplete = [reviewed(PULL_B, '驼色', 'pull'),
                      reviewed(IRON_B, '另一套驼色', 'iron')]
        ctx = context([OPENING, INTERIOR, LEAVE, PACK, CHECKOUT, pull, fold, iron, *cream, *incomplete], 35000)
        draft = ps.build(dict(ctx['project'], source_title='白领通勤'), ctx, strict=True)
        self.assertEqual(draft['items'][0]['clip_id'], INTERIOR['clip_id'])
        self.assertEqual(
            [(None, 'opening'), ('黑色', 'pull'), ('黑色', 'fold'), ('黑色', 'iron'),
             ('米杏', 'pull'), ('米杏', 'fold'), ('米杏', 'iron'), (None, 'leave')],
            [(i.get('outfit_id'), i['sequence_stage']) for i in merged(draft['items'])])
        pull_shots = [i for i in draft['items'] if i['sequence_stage'] == 'pull']
        self.assertEqual([('adjPull', 0, 8000), ('pullA', 0, 8000)],
                         [(i['clip_id'], i['source_start_ms'], i['source_end_ms']) for i in pull_shots])
        self.assertTrue(all(i.get('playback_rate', 1) == 1 for i in pull_shots))
        with self.assertRaises(ps.SequenceUnavailable):
            ps.build(ctx['project'], dict(ctx, catalog=[INTERIOR, LEAVE, *cream, *incomplete]), strict=True)

    def test_copy_audiences_favor_different_outfit_labels(self):
        samples = [
            ('宝妈接孩子', '每天走动，衣服想好打理', '带娃出行'),
            ('小学老师', '课堂上板书，想穿得得体', '小学老师'),
            ('体制内上班族', '下午要开会汇报', '体制内办公'),
        ]
        for title, copy, label in samples:
            with self.subTest(title=title):
                weights = ps.outfit_style_weights(dict(source_title=title, script=copy))
                self.assertEqual(max(weights, key=weights.get), label)
        weights = ps.outfit_style_weights(dict(source_title='体制内上班族', script='下午要开会汇报'))
        self.assertGreater(weights['正式办公'], 0)

    def test_each_supported_occupation_has_an_exact_outfit_label(self):
        titles = ('自媒体创业', '中学老师', '医美老板', '行业导师', '小学老师', '体制内中层',
                  '税务管理', '上班族', '律师', '连锁饭店老板', '空间规划师', '空间灯光师',
                  '国企', '高中老师', '二胎宝妈', '大学老师', '大学教授', 'gap的职业过渡')
        for title, (label, _, _) in zip(titles, ps.OCCUPATION_PROFILES, strict=True):
            with self.subTest(title=title):
                weights = ps.outfit_style_weights(dict(source_title=title, script='希望衣服简单耐看'))
                self.assertEqual(max(weights, key=weights.get), label)
