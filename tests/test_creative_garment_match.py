"""Unit tests for creative_library garment-consistency matching."""
import unittest
from app.video import creative_library as cl


class GarmentConsistencyTests(unittest.TestCase):
    def test_strips_background_table_bag_and_sleeve_noise(self):
        colors, types = cl._garment_features(
            "黑袖、戴金色手链的工作人员在白色灰纹台面撑开带白标贴和白按扣的黑色包装袋"
        )
        self.assertEqual(colors, set())
        self.assertEqual(types, set())

    def test_brown_plush_and_khaki_pants_matches_brown_plush_not_blue_knit(self):
        stage1 = cl._garment_features("灰棕色毛绒拼接针织外套与卡其色长裤铺在白色灰纹地面上")
        plush_fold = cl._garment_features("工作人员提起棕灰长毛绒衣物，双手顺毛抚平并调整两侧")
        khaki_fold = cl._garment_features("工作人员将卡其长裤提起收拢，折好后放在左上方")
        blue_fold = cl._garment_features("工作人员取出浅蓝长袖针织衫，折回长袖、收拢两侧并抚平")

        self.assertGreater(cl._garment_match_score(stage1, plush_fold), 2.0)
        self.assertGreater(cl._garment_match_score(stage1, khaki_fold), 2.0)
        self.assertLess(cl._garment_match_score(stage1, blue_fold), -2.0)

    def test_cream_knit_and_taupe_pants_matches_same_outfit_not_camel_coat_or_blue_knit(self):
        stage1 = cl._garment_features("米白针织上衣与灰褐长裤在白色灰纹地面上倒向平铺")
        cream_fold = cl._garment_features("工作人员在白色灰纹台面上取出米白针织上衣，收袖折短压平")
        taupe_fold = cl._garment_features("工作人员提起灰褐色长裤，重叠裤腿并折短")
        camel_fold = cl._garment_features("工作人员展开浅驼色翻领外套，整理前襟纽扣")
        blue_fold = cl._garment_features("工作人员提起浅蓝灰针织上衣，展开绒感衣身")

        self.assertGreater(cl._garment_match_score(stage1, cream_fold), 2.5)
        self.assertGreater(cl._garment_match_score(stage1, taupe_fold), 2.5)
        self.assertLess(cl._garment_match_score(stage1, camel_fold), -2.0)
        self.assertLess(cl._garment_match_score(stage1, blue_fold), -2.0)



    def test_classify_windows_keeps_bagging_and_scanning_out_of_folding(self):
        row = {
            "stage": 3,
            "duration": 234.0,
            "moments": [
                {"start": 62.0, "end": 74.0, "tags": ["抚平"], "visual": "工作人员提起棕灰长毛绒衣物，双手顺毛抚平并调整两侧，再收拢移到左下方。"},
                {"start": 88.0, "end": 116.0, "tags": ["整理"], "visual": "工作人员持黑色扫码设备，逐件抽出吊牌扫码再整理衣面。"},
                {"start": 168.0, "end": 198.0, "tags": ["整理"], "visual": "工作人员铺开第三只黑袋，将卡其裤送入袋中。"},
            ],
        }
        roles = [role for role, _ in cl._classify_windows(row)]
        self.assertEqual(roles, [3, 4, "bag"])




class HighlightStrictnessTests(unittest.TestCase):
    def test_active_span_trims_opening_prep_and_ending_pause(self):
        import numpy as np
        from app.video import creative_moments as cm
        # 5fps x 6s = 30 frames: 0.0-1.4s prep (m<=0.06), 1.6-4.8s active pull (m=0.25), 5.0-5.8s stop (m=0.05)
        frames = []
        for i in range(30):
            mv = 0.04 if i < 8 else (0.25 if i < 24 else 0.04)
            frames.append([0.8, mv, 0.1, 0.0])
        lo, hi = cm.active_span(np.asarray(frames), 0.0, 6.0, stage=1, duration=6.0)
        self.assertGreaterEqual(lo, 1.4)
        self.assertLessEqual(hi, 5.0)
        self.assertGreaterEqual(hi - lo, 2.5)

    def test_fit_window_never_bleeds_outside_strict_highlight_and_allows_shorter_cut(self):
        row = {"media": {"duration_ms": 8000}, "manual": False}
        win = {"start": 2.0, "end": 4.8, "safe_start": 2.0, "safe_end": 4.8, "strict": True}
        # Asking for 5500ms must NOT bleed outside [2000, 4800]; with allow_shorter=True it returns 2800ms strictly inside.
        fit = cl._fit_window(row, win, 5500, [], role=1, allow_shorter=True)
        self.assertIsNotNone(fit)
        self.assertGreaterEqual(fit["source_start_ms"], 2000)
        self.assertLessEqual(fit["source_end_ms"], 4800)
        self.assertEqual(fit["duration_ms"], 2800)
        self.assertTrue(fit["shortened"])
        # With allow_shorter=False it refuses rather than overflowing.
        self.assertIsNone(cl._fit_window(row, win, 5500, [], role=1, allow_shorter=False))




class TransitionAndSnappingTests(unittest.TestCase):
    def test_tiered_transition_frames(self):
        from app.video import video_export as ve
        s0 = {"asset_id": "a1", "source_start_ms": 0, "source_end_ms": 3000, "frames": 90, "playback_rate": 1.0, "stage": 0, "outfit": "", "phase": "opening"}
        s1 = {"asset_id": "a2", "source_start_ms": 1000, "source_end_ms": 4000, "frames": 90, "playback_rate": 1.0, "stage": 1, "outfit": "第一套", "phase": "display"}
        s2 = {"asset_id": "a3", "source_start_ms": 10000, "source_end_ms": 13000, "frames": 90, "playback_rate": 1.0, "stage": 3, "outfit": "第一套", "phase": "folding"}
        s3_cont = {"asset_id": "a3", "source_start_ms": 13000, "source_end_ms": 16000, "frames": 90, "playback_rate": 1.0, "stage": 3, "outfit": "第一套", "phase": "folding"}
        s4_jump = {"asset_id": "a3", "source_start_ms": 20000, "source_end_ms": 23000, "frames": 90, "playback_rate": 1.0, "stage": 3, "outfit": "第一套", "phase": "folding"}
        # Cross stage/outfit -> 10 frames (~0.33s)
        self.assertEqual(ve.transition_frames(s0, s1), 10)
        self.assertEqual(ve.transition_frames(s1, s2), 10)
        # Contiguous same-asset continuation -> 0 frames (seamless straight join)
        self.assertEqual(ve.transition_frames(s2, s3_cont), 0)
        # Intra-outfit non-contiguous cut -> 6 frames (~0.20s)
        self.assertEqual(ve.transition_frames(s3_cont, s4_jump), 6)

    def test_slots_snap_to_nearby_sentence_boundaries(self):
        parts = ["第一句开场白说完啦", "第二句接着讲店里选款", "第三句介绍第一套外套", "第四句继续说细节", "第五句介绍第二套搭配", "第六句结尾带走"]
        seg_durs = [3300, 3900, 3600, 5200, 6000, 4000]
        total_ms = sum(seg_durs)
        slots = cl._build_five_stage_slots(
            total_ms, parts, seg_durs, ["第一套", "第二套"],
            {"第一套": {1: 3500, 3: 10000}, "第二套": {1: 3500, 3: 10000}},
            has_broll=True, has_pay_or_bag=True, has_leave=True, rhythm={},
        )
        self.assertEqual(sum(s["duration_ms"] for s in slots), total_ms)
        # Verify at least one interior cut snapped cleanly onto a sentence boundary.
        sentence_ends = set()
        acc = 0
        for d in seg_durs[:-1]:
            acc += d
            sentence_ends.add(acc)
        cuts = [s["end_ms"] for s in slots[:-1]]
        self.assertTrue(any(c in sentence_ends for c in cuts), f"cuts={cuts} ends={sentence_ends}")


if __name__ == "__main__":
    unittest.main()
