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


    def test_random_three_outfits_plan_a_and_front_broll_shortfall(self):
        """When (store, style, career) has >3 outfits across batches, randomly pick 3;
        when outfits have NO ironing (only stage 1 + stage 3), group each outfit as Show + Organize/Fold (Plan A)
        with normal 2 opening B-roll shots; and when script genuinely exceeds core + 2 B-roll, prepend extra distinct B-roll."""
        brolls = []
        for idx in range(8):
            b = _make_item(f'b{idx}', f'daily_{idx}.mov', stage=0, duration_s=10.0, store='高新店',
                           moments=[dict(start=1.0, end=5.5, safe_start=0.5, safe_end=9.0, score=0.90 - idx * 0.01, tags=['泛素材'], visual='顾客在店内逛店挑衣试穿')])
            b['category'] = '店内日常' if idx % 2 == 0 else '顾客逛店'
            brolls.append(b)

        # 5 outfits across 2 batches under (高新店, 彩色系穿搭, 上班族) with NO ironing clips (like 12.16小宇):
        # - 第一套 & 第三套 fold ONLY tops (including a passive background mention '移到米白裤旁' that must NOT count as bottom folding)
        # - 第二套 folds BOTH top (绒毛马甲) and bottom (灰棕色长裤) -> allowed 2 folding shots (上装叠衣 + 下装叠衣)
        cust = []
        for bname, onames in [('批次A', ['第一套', '第二套', '第三套']), ('批次B', ['第一套', '第二套'])]:
            for oname in onames:
                cid = f'{bname}_{oname}'
                cust.append(_make_item(f's_{cid}', f's_{cid}.mov', stage=1, outfit=oname, batch=bname,
                                       style='彩色系穿搭', career='上班族', store='高新店', duration_s=10.0,
                                       moments=[dict(start=1.0, end=5.5, safe_start=0.5, safe_end=9.0, score=1.0, tags=['衣服展示'], visual='展示衣服')]))
                if oname == '第二套':
                    fold_moments = [
                        dict(start=4.0, end=8.5, safe_start=2.0, safe_end=15.0, score=0.95, tags=['衣服打包', '折叠压平'],
                             visual='女子将铺平的米杏色绒毛马甲对折并压平，再折成厚实方块'),
                        dict(start=24.0, end=28.5, safe_start=20.0, safe_end=35.0, score=0.94, tags=['衣服打包', '折叠压平'],
                             visual='女子把纵向对齐的灰棕色长裤从裤脚端折向中间，调整折边后再次折合腰部，压平形成方块，将腰头朝上摆在叠好的上装旁。'),
                    ]
                else:
                    fold_moments = [
                        dict(start=4.0, end=8.5, safe_start=2.0, safe_end=15.0, score=0.95, tags=['衣服打包', '整理'],
                             visual='女子在敞开的绒毛外套上整理粉色针织衫，收拢长袖并压平，移到台面上方的米白裤旁'),
                        dict(start=24.0, end=28.5, safe_start=20.0, safe_end=35.0, score=0.94, tags=['衣服打包', '折叠压平'],
                             visual='女子将灰粉绒毛外套两侧长袖逐一收向衣身并压平折线'),
                    ]
                cust.append(_make_item(f'f_{cid}', f'f_{cid}.mov', stage=3, outfit=oname, batch=bname,
                                       style='彩色系穿搭', career='上班族', store='高新店', duration_s=40.0,
                                       moments=fold_moments))
        cust.append(_make_item('pay1', 'pay1.mov', stage=4, outfit='', batch='批次A', style='彩色系穿搭', career='上班族', store='高新店', duration_s=12.0,
                               moments=[dict(start=2.0, end=6.5, safe_start=1.0, safe_end=10.0, score=0.9, tags=['顾客付款'], visual='顾客扫码付款')]))
        cust.append(_make_item('lv1', 'lv1.mov', stage=5, outfit='', batch='批次A', style='彩色系穿搭', career='上班族', store='高新店', duration_s=10.0,
                               moments=[dict(start=1.5, end=6.0, safe_start=0.5, safe_end=9.0, score=0.9, tags=['顾客离店'], visual='顾客提袋离店')]))

        normal_copy = '\n'.join([
            '高新店今天来了一位上班族姐姐，平时通勤穿搭想要既显精神又不会太死板的彩色系穿搭。',
            '她说以前在商场专柜随便买一件外套就要七八百，网购回来又总觉得版型软塌塌的不合身。',
            '关注我们门店有一阵子了，这次周末专门抽空过来亲自上身感受面料垂顺度和剪裁细节。',
            '我们按照她的日常工作场景和肤色帮她搭配了三套耐看又高级的彩色系通勤穿搭。',
            '上身之后姐姐特别满意，每一套都很衬气色，上班开会见客户或者周末约会都能轻松驾驭。',
            '半小时试穿完直接果断打包带走，同等质感价格不到商场专柜三分之一，省心体面又不为难预算。',
        ])
        extra_long_copy = normal_copy + '\n' + '\n'.join([
            '很多姐妹平时上班前总要在衣柜前面纠结半天，其实不是衣服太少，而是单品之间不好搭。',
            '像今天这样按色系和版型成套试穿，上衣外套裤子互相都能串着穿，一整个季节都不用发愁。',
            '而且我们店内不紧盯不硬推，合适再留，不合适我们主动帮您换更衬身形的款式。',
        ])

        def run_plan(copy_txt, seed, batch=''):
            fake_cat = dict(items=brolls + cust)
            opts = dict(store='高新店', copy=copy_txt, aspect_ratio='9:16', speech_rate=4.5, seed=seed)
            if batch:
                opts['batch'] = batch
            with mock.patch.object(cl, 'catalog', return_value=fake_cat), \
                 mock.patch.object(cl.learning, 'benchmark_profiles', return_value={}), \
                 mock.patch.object(cl.learning, 'choose_rhythm', return_value={}), \
                 mock.patch.object(cl.learning, 'score_beats', return_value={}):
                return cl.plan(opts)

        res1 = run_plan(normal_copy, 1)
        res2 = run_plan(normal_copy, 42)
        # Must select exactly 3 outfits from the 5 available
        self.assertEqual(res1['available_outfit_count'], 5)
        self.assertEqual(len(res1['outfits']), 3)
        show_ids_1 = tuple(c['id'] for c in res1['clips'] if c['role'] == 1)
        show_ids_2 = tuple(c['id'] for c in res2['clips'] if c['role'] == 1)
        self.assertEqual(len(show_ids_1), 3)
        self.assertNotEqual(show_ids_1, show_ids_2, 'Different seeds should sample different 3-outfit subsets')

        # Pin 批次A (mirrors 12.16小宇: 第一套 top-only, 第二套 top+bottom, 第三套 top-only)
        res_a = run_plan(normal_copy, 1, batch='批次A')
        non_open_a = [c for c in res_a['clips'] if c['role'] != 0]
        # 第一套: [1, 3] (1 fold ONLY!), 第二套: [1, 3(top), 3(bottom)], 第三套: [1, 3] (1 fold ONLY!), Pay(4), Leave(5)
        self.assertEqual([c['role'] for c in non_open_a], [1, 3, 1, 3, 3, 1, 3, 4, 5])
        self.assertIn('上装叠衣', non_open_a[3]['label'])
        self.assertIn('下装叠衣', non_open_a[4]['label'])
        self.assertLess(non_open_a[3]['end'], non_open_a[4]['start'])

        # Shortfall check: extra-long copy (> core_cap + 2*B-roll) prepends >=3 distinct opening B-roll clips
        res_long = run_plan(extra_long_copy, 1, batch='批次A')
        opens_long = [c for c in res_long['clips'] if c['role'] == 0]
        self.assertGreaterEqual(len(opens_long), 3, f'Expected prepended B-roll clips for genuine shortfall, got {opens_long}')
        self.assertEqual(len({c['id'] for c in opens_long}), len(opens_long), 'Prepended B-roll clips must be distinct')
        for c in res_long['clips']:
            self.assertLessEqual(c['length'], 5.3, f'Shot too long: {c}')
            self.assertGreaterEqual(c['length'], 2.4, f'Shot too short: {c}')


    def test_standard_ironing_batch_phase3_never_duplicates_single_garment_fold(self):
        """Even on standard batches WITH ironing (5-stage flow), Phase 3 folding must emit only 1 shot
        when the single folding file only folds one garment (e.g. only top), and 2 shots (上装 + 下装)
        when it folds both top and bottom."""
        brolls = [
            _make_item(f'b{i}', f'b{i}.mov', stage=0, duration_s=10.0, store='高新店',
                       moments=[dict(start=1.0, end=5.5, safe_start=0.5, safe_end=9.0, score=0.9, tags=['泛素材'], visual='顾客在店内逛店挑衣')])
            for i in range(4)
        ]
        for b in brolls:
            b['category'] = '顾客逛店'

        def build_cust(fold_moments):
            return [
                _make_item('s1', 's1.mov', stage=1, outfit='第一套', batch='批次X', career='大学老师', store='高新店', duration_s=10.0,
                           moments=[dict(start=1.0, end=5.5, safe_start=0.5, safe_end=9.0, score=1.0, tags=['衣服展示'], visual='展示第一套')]),
                _make_item('i1', 'i1.mov', stage=2, outfit='第一套', batch='批次X', career='大学老师', store='高新店', duration_s=12.0,
                           moments=[dict(start=2.0, end=6.5, safe_start=1.0, safe_end=11.0, score=1.0, tags=['衣服熨烫'], visual='挂烫第一套')]),
                _make_item('s2', 's2.mov', stage=1, outfit='第二套', batch='批次X', career='大学老师', store='高新店', duration_s=10.0,
                           moments=[dict(start=1.0, end=5.5, safe_start=0.5, safe_end=9.0, score=1.0, tags=['衣服展示'], visual='展示第二套')]),
                _make_item('i2', 'i2.mov', stage=2, outfit='第二套', batch='批次X', career='大学老师', store='高新店', duration_s=12.0,
                           moments=[dict(start=2.0, end=6.5, safe_start=1.0, safe_end=11.0, score=1.0, tags=['衣服熨烫'], visual='挂烫第二套')]),
                _make_item('f1', 'f1.mov', stage=3, outfit='第二套', batch='批次X', career='大学老师', store='高新店', duration_s=45.0,
                           moments=fold_moments),
                _make_item('pay1', 'pay1.mov', stage=4, outfit='', batch='批次X', career='大学老师', store='高新店', duration_s=10.0,
                           moments=[dict(start=1.0, end=5.5, safe_start=0.5, safe_end=9.0, score=0.9, tags=['顾客付款'], visual='顾客扫码付款')]),
                _make_item('lv1', 'lv1.mov', stage=5, outfit='', batch='批次X', career='大学老师', store='高新店', duration_s=10.0,
                           moments=[dict(start=1.0, end=5.5, safe_start=0.5, safe_end=9.0, score=0.9, tags=['顾客离店'], visual='顾客提袋离店')]),
            ]

        copy_txt = '\n'.join([
            '大学老师姐姐平时上课和开学术会议都需要穿得得体又不显老，今天第一次来高新店逛逛。',
            '她说以前在商场专柜买一件大衣动不动上千块，网购回来又总觉得面料软塌塌的没型。',
            '我们按她的肤色和气质挑了两套大地色系质感穿搭，不合适的不劝着留，只挑真正衬人的。',
            '上身之后姐姐非常满意，剪裁利落面料垂顺，价格还不到专柜一半，半小时试完直接果断打包带走。',
        ])

        # Case 1: Single folding file folds ONLY one jacket -> strictly 1 Phase 3 folding shot!
        top_only = [
            dict(start=4.0, end=8.5, safe_start=2.0, safe_end=15.0, score=0.95, tags=['衣服打包', '折叠压平'], visual='工作人员将浅蓝外套衣袖折向衣身并压平'),
            dict(start=22.0, end=26.5, safe_start=18.0, safe_end=32.0, score=0.94, tags=['衣服打包', '折叠压平'], visual='工作人员整理外套领口与双袖压平'),
        ]
        with mock.patch.object(cl, 'catalog', return_value=dict(items=brolls + build_cust(top_only))), \
             mock.patch.object(cl.learning, 'benchmark_profiles', return_value={}), \
             mock.patch.object(cl.learning, 'choose_rhythm', return_value={}), \
             mock.patch.object(cl.learning, 'score_beats', return_value={}):
            res_one = cl.plan(dict(store='高新店', copy=copy_txt, aspect_ratio='9:16', speech_rate=4.0))
        folds_one = [c for c in res_one['clips'] if c['role'] == 3]
        self.assertEqual(len(folds_one), 1, f'Single-garment Phase 3 folding must emit only 1 shot, got {folds_one}')

        # Case 2: Single folding file folds BOTH top + pants -> 2 Phase 3 folding shots (上装叠衣 + 下装叠衣)!
        top_and_bot = [
            dict(start=4.0, end=8.5, safe_start=2.0, safe_end=15.0, score=0.95, tags=['衣服打包', '折叠压平'], visual='工作人员将米杏色针织衫对折衣身并压平'),
            dict(start=24.0, end=28.5, safe_start=20.0, safe_end=35.0, score=0.94, tags=['衣服打包', '折叠压平'], visual='工作人员把灰棕色长裤从裤脚折向中间压平'),
        ]
        with mock.patch.object(cl, 'catalog', return_value=dict(items=brolls + build_cust(top_and_bot))), \
             mock.patch.object(cl.learning, 'benchmark_profiles', return_value={}), \
             mock.patch.object(cl.learning, 'choose_rhythm', return_value={}), \
             mock.patch.object(cl.learning, 'score_beats', return_value={}):
            res_two = cl.plan(dict(store='高新店', copy=copy_txt, aspect_ratio='9:16', speech_rate=4.0))
        folds_two = [c for c in res_two['clips'] if c['role'] == 3]
        self.assertEqual(len(folds_two), 2, f'Top+bottom Phase 3 folding should emit 2 shots, got {folds_two}')
        self.assertIn('上装叠衣', folds_two[0]['label'])
        self.assertIn('下装叠衣', folds_two[1]['label'])


if __name__ == '__main__':
    unittest.main()
