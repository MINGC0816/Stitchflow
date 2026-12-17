"""素材库 v2：路径解析、结构化标签检索、款式配对与时长预算的离线回归。"""
import unittest

from app.production import production_material_v2 as lib
from app.video import video_material_pairing as pairing


class StageParseTests(unittest.TestCase):
    def test_stage_from_folder(self):
        self.assertEqual(lib.stage_of('配货/2026-12-04 204450.mov'), 'pick')
        self.assertEqual(lib.stage_of('桌面/2026-12-05 181147.mov'), 'fold')
        self.assertEqual(lib.stage_of('打包/2026-12-03 142315.mov'), 'pack')
        self.assertEqual(lib.stage_of('熨烫/x.mov'), 'iron')

    def test_stage_english_alias(self):
        self.assertEqual(lib.stage_of('pick/a.mov'), 'pick')
        self.assertEqual(lib.stage_of('table/a.mov'), 'fold')
        self.assertEqual(lib.stage_of('ship/a.mov'), 'pack')

    def test_three_level_layout(self):
        self.assertEqual(lib.stage_of('12.3/经四路店/2026-12-04/配货/a.mov'), 'pick')

    def test_unknown_folder(self):
        self.assertIsNone(lib.stage_of('随机/a.mov'))
        self.assertIsNone(lib.stage_of('a.mov'))

    def test_shoot_time_from_filename(self):
        date, ts = lib.shoot_time('2026-12-04 204450.mov')
        self.assertEqual(date, '2026-12-04')
        self.assertIsInstance(ts, int)
        # 同一天内时间越晚，时间戳越大。
        self.assertLess(lib.shoot_time('2026-12-05 181004.mov')[1],
                        lib.shoot_time('2026-12-05 185706.mov')[1])

    def test_shoot_time_other_formats(self):
        self.assertEqual(lib.shoot_time('2026-12-04_204450.mov')[0], '2026-12-04')
        self.assertEqual(lib.shoot_time('20261204 204450.mov')[0], '2026-12-04')

    def test_describe_uses_folder_stage_and_name_time(self):
        info = lib.describe('配货/2026-12-04 204450.mov', '2026-12-04 204450.mov')
        self.assertEqual(info['stage'], 'pick')
        self.assertEqual(info['shoot_date'], '2026-12-04')
        self.assertEqual(info['stage_source'], 'folder')


def g(colour, kind):
    return dict(color=colour, kind=kind, details=[])


def clip(asset, ts, garments):
    return dict(asset_id=asset, shoot_ts=ts, garments=garments)


class PairingTests(unittest.TestCase):
    def test_best_evidence_beats_nearest(self):
        # 配货1是绿开衫；最近的桌面是米针织，但正确的桌面在后面第二条。
        picks = [clip('p1', 100, [g('绿', '开衫')]), clip('p2', 200, [g('米', '毛衣')])]
        folds = [clip('f1', 300, [g('米', '针织衫')]), clip('f2', 400, [g('绿', '开衫')])]
        pairs, lonely_picks, lonely_folds = pairing.pair_day(picks, folds)
        result = {p['asset_id']: (f['asset_id'], s) for p, f, s in pairs}
        self.assertEqual(result['p1'][0], 'f2', '绿开衫应配绿开衫，而不是最近的米针织')
        self.assertEqual(result['p2'][0], 'f1')
        self.assertEqual(lonely_picks, [])
        self.assertEqual(lonely_folds, [])

    def test_no_garment_overlap_still_pairs_in_time_order(self):
        picks = [clip('p1', 100, [g('绿', '开衫')])]
        folds = [clip('f1', 200, [g('红', '裙')])]
        pairs, _, _ = pairing.pair_day(picks, folds)
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0][2], 0.0)

    def test_fold_before_pick_is_penalised(self):
        picks = [clip('p1', 200, [])]
        folds = [clip('f_before', 100, []), clip('f_after', 300, [])]
        pairs, _, _ = pairing.pair_day(picks, folds)
        self.assertEqual(pairs[0][1]['asset_id'], 'f_after')

    def test_score_exact_and_loose(self):
        self.assertEqual(pairing.item_score([g('灰', '卫衣')], [g('灰', '卫衣')]), 1)
        self.assertEqual(pairing.item_score([g('灰', '卫衣')], [g('白', '卫衣')]), 0.5)
        self.assertEqual(pairing.item_score([g('灰', '卫衣')], [g('灰', '裤')]), 0)

    def test_one_fold_used_once(self):
        picks = [clip('p1', 100, [g('灰', '卫衣')]), clip('p2', 200, [g('灰', '卫衣')])]
        folds = [clip('f1', 300, [g('灰', '卫衣')])]
        pairs, lonely_picks, _ = pairing.pair_day(picks, folds)
        self.assertEqual(len(pairs), 1)
        self.assertEqual(len(lonely_picks), 1)


if __name__ == '__main__':
    unittest.main()


class StagedOrderTests(unittest.TestCase):
    """三段式：所有配货在前，所有整理在中，打包收尾；配对不上就整款剔除。"""

    def setUp(self):
        from app.video import video_material_integration as integration
        self.integration = integration

    def rows(self):
        return [
            dict(asset_id='p1', name='p1.mov', stage='pick', shoot_ts=1,
                 garments=[dict(color='灰', kind='卫衣')], start_ms=0, end_ms=20000,
                 duration_ms=20000, has_audio=True, cover=None, preview=None, path='a.mov'),
            dict(asset_id='p2', name='p2.mov', stage='pick', shoot_ts=2,
                 garments=[dict(color='棕', kind='马甲')], start_ms=0, end_ms=20000,
                 duration_ms=20000, has_audio=True, cover=None, preview=None, path='b.mov'),
            dict(asset_id='f1', name='f1.mov', stage='fold', shoot_ts=3,
                 garments=[dict(color='灰', kind='卫衣')], start_ms=0, end_ms=30000,
                 duration_ms=30000, has_audio=True, cover=None, preview=None, path='c.mov'),
            dict(asset_id='k1', name='k1.mov', stage='pack', shoot_ts=4, garments=[],
                 start_ms=0, end_ms=8000, duration_ms=8000, has_audio=True,
                 cover=None, preview=None, path='d.mov'),
        ]

    def fake(self, pairs):
        class P:
            def list(self, store_id): return dict(items=pairs)
        prod = type('Prod', (), {})()
        prod.pairing = P()
        return prod

    def test_three_stages_are_grouped(self):
        pairs = [dict(pick_asset_id='p1', fold_asset_id='f1', status='paired', score=2.0,
                      shoot_date='2026-12-04')]
        shots, outfits, _total, packs = self.integration.plan_by_outfit(
            self.fake(pairs), self.rows(), store_id='s', target_ms=60000,
            max_shot_ms=6000, pick_ms=5000, fold_ms=9000, pack_count=1, aspect_ratio='9:16')
        self.assertEqual([s['stage'] for s in shots], ['pick', 'fold', 'pack'])
        self.assertEqual(len(outfits), 1)

    def test_unpaired_outfit_is_dropped_entirely(self):
        # p2 没有配对的桌面素材：整款不进片，不能只播配货。
        pairs = [dict(pick_asset_id='p1', fold_asset_id='f1', status='paired', score=2.0,
                      shoot_date='2026-12-04'),
                 dict(pick_asset_id='p2', fold_asset_id='missing', status='paired', score=2.0,
                      shoot_date='2026-12-04')]
        shots, outfits, _total, _packs = self.integration.plan_by_outfit(
            self.fake(pairs), self.rows(), store_id='s', target_ms=60000,
            max_shot_ms=6000, pick_ms=5000, fold_ms=9000, pack_count=1, aspect_ratio='9:16')
        self.assertEqual(len(outfits), 1)
        self.assertNotIn('p2', [s['asset_id'] for s in shots])

    def test_low_confidence_pair_is_excluded(self):
        # 得分低于阈值的款式（如款式7）不参与，避免前后衣服对不上。
        pairs = [dict(pick_asset_id='p1', fold_asset_id='f1', status='unconfirmed', score=0.5,
                      shoot_date='2026-12-04')]
        with self.assertRaises(ValueError):
            self.integration.plan_by_outfit(
                self.fake(pairs), self.rows(), store_id='s', target_ms=60000,
                max_shot_ms=6000, pick_ms=5000, fold_ms=9000, pack_count=1, aspect_ratio='9:16')


class SpeechSnapTests(unittest.TestCase):
    """剪辑点必须落在完整句子上，不能把人说的话切一半。"""

    def setUp(self):
        from app.video import video_material_speech as speech
        self.speech = speech

    def segs(self):
        return [dict(start_ms=480, end_ms=6480, text='开始配货，来一件这个……小卫衣，'),
                dict(start_ms=7120, end_ms=10640, text='搭配了一个咱家这个糯叽叽的小裤子，'),
                dict(start_ms=10640, end_ms=13840, text='人字纹的，这个每个人基本人手一条，'),
                dict(start_ms=14320, end_ms=19760, text='然后搭配了个小蓝羽绒服，非常好看啊，')]

    def test_snap_takes_one_whole_clause(self):
        start, end, did, text = self.speech.snap(self.segs(), 26243, 4900, 3000)
        self.assertTrue(did)
        # 取到的必须正好是某一段从句的起止，不跨段。
        spans = {(max(0, s['start_ms'] - 100), s['end_ms'] + 120) for s in self.segs()}
        self.assertIn((start, end), spans)
        self.assertTrue(text)

    def test_never_mid_sentence(self):
        for want in (2000, 4000, 6000, 9000):
            start, end, did, _ = self.speech.snap(self.segs(), 26243, want, 1200)
            if not did:
                continue
            for seg in self.segs():
                self.assertFalse(seg['start_ms'] + 80 < start < seg['end_ms'] - 80,
                                 'start 落在句子中间')
                self.assertFalse(seg['start_ms'] + 80 < end < seg['end_ms'] - 80,
                                 'end 落在句子中间')

    def test_split_tail_is_merged(self):
        rows = self.speech.merged([dict(start_ms=19760, end_ms=20480, text='这一套游走'),
                                   dict(start_ms=20480, end_ms=21000, text='了。')])
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]['text'].endswith('了。'))

    def test_no_speech_is_flagged_not_cut(self):
        start, end, did, text = self.speech.snap([], 9000, 5000, 3000)
        self.assertFalse(did)
        self.assertEqual(text, '')

    def test_missing_speech_shot_is_dropped(self):
        rows = [dict(asset_id='a', source_start_ms=0, source_end_ms=9000,
                     asset_duration_ms=9000, duration_ms=9000),
                dict(asset_id='b', source_start_ms=0, source_end_ms=6000,
                     asset_duration_ms=20000, duration_ms=6000)]
        transcripts = {'a': {'segments': []}, 'b': {'segments': self.segs()}}
        kept, snapped = self.speech.plan_windows(
            rows, transcripts, lambda s: 5000, lambda s: 3000)
        self.assertEqual([s['asset_id'] for s in kept], ['b'])
        self.assertEqual(snapped, 1)
