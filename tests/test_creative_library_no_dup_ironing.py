import unittest
from unittest import mock

from app.video import creative_library as cl


def _make_item(
    item_id,
    name,
    *,
    stage,
    outfit='',
    duration_s=15.0,
    moments=None,
    career='国企',
    style='大地色系质感穿搭',
    batch='12.11-12.12微微',
    store='万象城店',
):
    dur_ms = int(round(duration_s * 1000))
    if moments is None:
        moments = [
            dict(
                start=1.0,
                end=min(duration_s - 0.5, 4.5),
                safe_start=0.5,
                safe_end=min(duration_s - 0.2, 6.5),
                score=0.90,
                tags=[cl.STAGES[stage]],
                visual='挂烫机熨烫衣服展示' if stage == 2 else cl.STAGES[stage],
            )
        ]
    return dict(
        id=item_id,
        hash='h_' + item_id,
        name=name,
        relative=f'{store}/02_顾客素材/{style}/{career}/{batch}/{outfit}/{cl.STAGES[stage]}/{name}' if stage else f'{store}/01_泛素材/货架陈列/{name}',
        store=store,
        career=career if stage else '',
        style=style if stage else '',
        batch=batch if stage else '',
        outfit=outfit if stage else '',
        stage=stage,
        duration=duration_s,
        orientation='portrait',
        ready=True,
        labels=[cl.STAGES[stage]],
        media=dict(duration_ms=dur_ms, width=1080, height=1920, fps=30.0, codec='h264', has_audio=True),
        moments=moments,
    )


class TestNoDuplicateIroning(unittest.TestCase):
    def _run_plan(self, items, copy_text):
        fake_cat = dict(items=items)
        with mock.patch.object(cl, 'catalog', return_value=fake_cat), \
             mock.patch.object(cl.learning, 'benchmark_profiles', return_value={}), \
             mock.patch.object(cl.learning, 'choose_rhythm', return_value={}), \
             mock.patch.object(cl.learning, 'score_beats', return_value={}):
            return cl.plan(dict(store='万象城店', copy=copy_text, aspect_ratio='9:16', speech_rate=4.5))

    def test_two_outfits_never_duplicate_ironing_file(self):
        """Mimics Wanxiangcheng Guoqi batch: Outfit 1 has 2 ironing files, Outfit 2 has 4 (one with top-2 moments)."""
        items = [
            _make_item('b1', 'b1.mov', stage=0, duration_s=9.0),
            _make_item('b2', 'b2.mov', stage=0, duration_s=9.0),
            # 第一套: 1 show (3.6s) + 2 ironing files (each with multiple high-scoring moments)
            _make_item('o1_s', '182120.mov', stage=1, outfit='第一套', duration_s=3.7,
                       moments=[dict(start=0.2, end=3.5, safe_start=0.0, safe_end=3.6, score=1.1, tags=['衣服展示'], visual='展示衣服')]),
            _make_item('o1_i1', '183743.mov', stage=2, outfit='第一套', duration_s=14.0,
                       moments=[
                           dict(start=7.6, end=10.4, safe_start=7.0, safe_end=13.5, score=0.98, tags=['衣服熨烫'], visual='挂烫机熨烫上衣'),
                           dict(start=3.0, end=6.0, safe_start=2.0, safe_end=6.8, score=0.92, tags=['衣服熨烫'], visual='挂烫机熨烫袖口'),
                       ]),
            _make_item('o1_i2', '183820.mov', stage=2, outfit='第一套', duration_s=15.0,
                       moments=[
                           dict(start=9.8, end=12.6, safe_start=8.5, safe_end=14.5, score=0.84, tags=['衣服熨烫'], visual='挂烫机熨烫裤装'),
                           dict(start=2.0, end=5.0, safe_start=1.0, safe_end=7.0, score=0.75, tags=['衣服熨烫'], visual='熨烫细节'),
                       ]),
            # 第二套: 1 show (9s) + 4 ironing files where o2_i4 has the two highest scores
            _make_item('o2_s', '190016.mov', stage=1, outfit='第二套', duration_s=9.5,
                       moments=[dict(start=1.5, end=5.5, safe_start=0.5, safe_end=8.5, score=1.14, tags=['衣服展示'], visual='展示整套')]),
            _make_item('o2_i1', '165641.mov', stage=2, outfit='第二套', duration_s=10.0,
                       moments=[dict(start=4.0, end=7.5, safe_start=0.5, safe_end=9.5, score=0.93, tags=['衣服熨烫'], visual='熨烫马甲')]),
            _make_item('o2_i2', '191745.mov', stage=2, outfit='第二套', duration_s=23.0,
                       moments=[dict(start=15.0, end=19.0, safe_start=13.5, safe_end=21.5, score=0.94, tags=['衣服熨烫'], visual='熨烫衬衫')]),
            _make_item('o2_i3', '192357.mov', stage=2, outfit='第二套', duration_s=11.0,
                       moments=[dict(start=3.0, end=6.0, safe_start=0.5, safe_end=10.0, score=0.95, tags=['衣服熨烫'], visual='熨烫长裤')]),
            _make_item('o2_i4', '192610.mov', stage=2, outfit='第二套', duration_s=24.0,
                       moments=[
                           dict(start=18.0, end=21.0, safe_start=17.0, safe_end=23.0, score=0.999, tags=['衣服熨烫'], visual='熨烫外套'),
                           dict(start=12.0, end=15.0, safe_start=11.0, safe_end=16.5, score=0.998, tags=['衣服熨烫'], visual='熨烫领口'),
                       ]),
            # Stage 3, 4, 5
            _make_item('f1', '175725.mov', stage=3, outfit='第二套', duration_s=55.0,
                       moments=[
                           dict(start=15.0, end=19.0, safe_start=13.0, safe_end=22.0, score=0.98, tags=['衣服打包', '折叠压平'], visual='桌面叠放衣服', verified=True),
                           dict(start=40.0, end=44.0, safe_start=38.0, safe_end=47.0, score=0.97, tags=['衣服打包', '折叠压平'], visual='桌面叠放裤子', verified=True),
                       ]),
            _make_item('p1', '181523.mov', stage=4, outfit='第二套', duration_s=14.0,
                       moments=[dict(start=5.5, end=8.8, safe_start=4.5, safe_end=10.5, score=0.80, tags=['顾客付款'], visual='顾客扫码付款')]),
            _make_item('l1', '180225.mov', stage=5, outfit='第二套', duration_s=7.0,
                       moments=[dict(start=1.5, end=4.8, safe_start=0.5, safe_end=6.0, score=0.88, tags=['顾客离店'], visual='顾客提袋离店')]),
        ]
        copy_text = (
            '国企上班的姐姐，网购买五件退四件，今天第一次来我们店。\n'
            '她说图片看着挺括，收到却软塌塌的，钱没少花，留下也觉得不值。\n'
            '关注我们一阵子了，这次干脆来试试。\n'
            '姐姐就喜欢简单耐看的，上班穿有质感就行。\n'
            '我们按她的喜好推荐，不合适的不劝着留。\n'
            '上身之后她特别满意，面料垂顺，剪裁也利落，不是图片里好看、穿着却没精神。\n'
            '她以前在专柜看中的动不动七八百，同等质感在这儿两三百就能选。\n'
            '半小时试了四套，最后留下三套。\n'
            '姐姐说，这回不用回家再忙着退快递了。\n'
            '值得留下的衣服，是穿上安心，也不让预算为难。'
        )
        res = self._run_plan(items, copy_text)
        clips = res['clips']

        o1_irons = [c for c in clips if c['outfit'] == '第一套' and c['role'] == 2]
        o2_irons = [c for c in clips if c['outfit'] == '第二套' and c['role'] == 2]

        # Outfit 1 has only 2 ironing files -> must use at most 2 ironing shots and 0 duplicate files
        self.assertEqual(len(o1_irons), 2, f'Expected 2 ironing clips for Outfit 1, got {o1_irons}')
        self.assertEqual(len({c['id'] for c in o1_irons}), 2, f'Duplicate ironing file in Outfit 1: {o1_irons}')

        # Outfit 2 has 4 ironing files -> every ironing shot must come from a distinct file
        self.assertGreaterEqual(len(o2_irons), 2)
        self.assertEqual(len({c['id'] for c in o2_irons}), len(o2_irons), f'Duplicate ironing file in Outfit 2: {o2_irons}')

    def test_extreme_fallback_no_ping_pong_and_forward_time(self):
        """When a single outfit has 2 ironing files but an ultra-long script forces 3 ironing slots,
        never ping-pong A -> B -> A; any repeated file must be contiguous and forward-in-time."""
        items = [
            _make_item('b1', 'b1.mov', stage=0, duration_s=8.0),
            _make_item('o1_s', 's1.mov', stage=1, outfit='第一套', duration_s=5.0,
                       moments=[dict(start=0.5, end=4.5, safe_start=0.0, safe_end=4.9, score=1.0, tags=['衣服展示'], visual='展示衣服')]),
            _make_item('o1_iA', 'ironA.mov', stage=2, outfit='第一套', duration_s=28.0,
                       moments=[
                           dict(start=18.0, end=22.0, safe_start=15.0, safe_end=26.0, score=0.99, tags=['衣服熨烫'], visual='挂烫机熨烫上衣后段'),
                           dict(start=4.0, end=8.0, safe_start=1.0, safe_end=12.0, score=0.96, tags=['衣服熨烫'], visual='挂烫机熨烫上衣前段'),
                       ]),
            _make_item('o1_iB', 'ironB.mov', stage=2, outfit='第一套', duration_s=28.0,
                       moments=[
                           dict(start=17.0, end=21.0, safe_start=14.0, safe_end=25.0, score=0.90, tags=['衣服熨烫'], visual='挂烫机熨烫裤子后段'),
                           dict(start=3.0, end=7.0, safe_start=1.0, safe_end=11.0, score=0.85, tags=['衣服熨烫'], visual='挂烫机熨烫裤子前段'),
                       ]),
            _make_item('f1', 'fold1.mov', stage=3, outfit='第一套', duration_s=20.0,
                       moments=[dict(start=5.0, end=10.0, safe_start=3.0, safe_end=12.0, score=0.95, tags=['衣服打包', '折叠压平'], visual='桌面叠衣', verified=True)]),
        ]
        # ~48s script with only 1 outfit -> forces 3 ironing slots across 2 files
        long_copy = '。\n'.join([
            '国企上班的姐姐来选通勤装，想找版型挺括又有质感的一套衣服',
            '平时上班开会见领导都需要利落得体，但又不想穿得死板显老气',
            '网购过很多次图片很好看收到却软塌塌，退换来回特别折腾费时间',
            '这次专门抽空来实体店亲自试穿摸面料，对比了剪裁和垂坠感',
            '上身之后效果非常满意，细节做工扎实，两三百块钱穿出专柜质感',
            '以后换季买通勤装就认准这儿，省心体面又不会让预算为难',
        ])
        res = self._run_plan(items, long_copy)
        irons = [c for c in res['clips'] if c['outfit'] == '第一套' and c['role'] == 2]
        ids = [c['id'] for c in irons]
        # No non-contiguous repeat (i.e. A -> B -> A is forbidden)
        seen_closed = set()
        prev = None
        for cid in ids:
            if cid != prev:
                self.assertNotIn(cid, seen_closed, f'Non-contiguous ping-pong detected: {ids}')
                if prev is not None:
                    seen_closed.add(prev)
                prev = cid
        # Any contiguous repeat of the same file must move forward in time
        for a, b in zip(irons, irons[1:]):
            if a['id'] == b['id']:
                self.assertGreaterEqual(b['source_start_ms'], a['source_end_ms'], f'Backward jump: {a} -> {b}')


    def test_opening_broll_prioritizes_people_daily_and_shopping_and_falls_back(self):
        """Opening B-roll must prefer 店内日常 & 顾客逛店 (with people in frame) over empty 店内环境/货架陈列,
        and cleanly fall back when a store has none."""
        # Verify strict validation accepts the new pan categories
        cl._validate_strict_dir_parts(['高新店', '01_泛素材', '店内日常'])
        cl._validate_strict_dir_parts(['高新店', '01_泛素材', '顾客逛店'])

        base_cust = [
            _make_item('o1_s', 's1.mov', stage=1, outfit='第一套', duration_s=5.0, store='高新店', career='空间规划师',
                       moments=[dict(start=0.5, end=4.5, safe_start=0.0, safe_end=4.9, score=1.0, tags=['衣服展示'], visual='展示衣服')]),
            _make_item('o1_i', 'i1.mov', stage=2, outfit='第一套', duration_s=10.0, store='高新店', career='空间规划师',
                       moments=[dict(start=1.0, end=5.0, safe_start=0.5, safe_end=9.0, score=0.95, tags=['衣服熨烫'], visual='挂烫机熨烫')]),
            _make_item('f1', 'f1.mov', stage=3, outfit='第一套', duration_s=18.0, store='高新店', career='空间规划师',
                       moments=[dict(start=4.0, end=8.0, safe_start=2.0, safe_end=11.0, score=0.95, tags=['衣服打包', '折叠压平'], visual='桌面叠衣', verified=True)]),
        ]
        # High-scoring empty shelf/env B-roll vs lower-scoring 店内日常 & 顾客逛店 with people
        empty_b1 = _make_item('env1', 'env1.mov', stage=0, duration_s=9.0, store='高新店',
                              moments=[dict(start=1.0, end=5.0, safe_start=0.5, safe_end=8.5, score=1.50, tags=['陈列'], visual='店内货架陈列空镜')])
        empty_b1['category'] = '店内环境'
        empty_b2 = _make_item('shelf1', 'shelf1.mov', stage=0, duration_s=9.0, store='高新店',
                              moments=[dict(start=1.0, end=5.0, safe_start=0.5, safe_end=8.5, score=1.45, tags=['货架'], visual='衣架毛绒外套陈列')])
        empty_b2['category'] = '货架陈列'

        daily_p = _make_item('daily1', 'daily1.mov', stage=0, duration_s=9.0, store='高新店',
                             moments=[dict(start=1.0, end=5.0, safe_start=0.5, safe_end=8.5, score=0.75, tags=['泛素材'], visual='店员在店内整理衣服并微笑接待顾客')])
        daily_p['category'] = '店内日常'
        shop_p = _make_item('shop1', 'shop1.mov', stage=0, duration_s=9.0, store='高新店',
                            moments=[dict(start=1.0, end=5.0, safe_start=0.5, safe_end=8.5, score=0.72, tags=['泛素材'], visual='两位女士在衣架前挑衣逛店试穿外套')])
        shop_p['category'] = '顾客逛店'

        copy_txt = '空间规划师姐姐平时上班见客户多，喜欢质感简单耐看的穿搭，今天来门店挑了一套垂顺挺括的新款，试完非常满意直接打包带走。'

        # Case A: Has 店内日常 & 顾客逛店 -> both opening clips must be chosen from those two!
        fake_cat_a = dict(items=[empty_b1, empty_b2, daily_p, shop_p] + base_cust)
        with mock.patch.object(cl, 'catalog', return_value=fake_cat_a), \
             mock.patch.object(cl.learning, 'benchmark_profiles', return_value={}), \
             mock.patch.object(cl.learning, 'choose_rhythm', return_value={}), \
             mock.patch.object(cl.learning, 'score_beats', return_value={}):
            res_a = cl.plan(dict(store='高新店', copy=copy_txt, aspect_ratio='9:16', speech_rate=4.5))
        open_a = [c for c in res_a['clips'] if c['role'] == 0]
        self.assertGreaterEqual(len(open_a), 1)
        for oc in open_a:
            self.assertIn(oc['id'], ('daily1', 'shop1'), f'Expected 店内日常/顾客逛店 opening clip, got {oc}')
        self.assertEqual(len({c['id'] for c in open_a}), len(open_a), 'Opening B-roll must not duplicate the same file')

        # Case B: No 店内日常 / 顾客逛店 -> cleanly falls back to 店内环境 / 货架陈列
        fake_cat_b = dict(items=[empty_b1, empty_b2] + base_cust)
        with mock.patch.object(cl, 'catalog', return_value=fake_cat_b), \
             mock.patch.object(cl.learning, 'benchmark_profiles', return_value={}), \
             mock.patch.object(cl.learning, 'choose_rhythm', return_value={}), \
             mock.patch.object(cl.learning, 'score_beats', return_value={}):
            res_b = cl.plan(dict(store='高新店', copy=copy_txt, aspect_ratio='9:16', speech_rate=4.5))
        open_b = [c for c in res_b['clips'] if c['role'] == 0]
        self.assertGreaterEqual(len(open_b), 1)
        for oc in open_b:
            self.assertIn(oc['id'], ('env1', 'shelf1'))


if __name__ == '__main__':
    unittest.main()
