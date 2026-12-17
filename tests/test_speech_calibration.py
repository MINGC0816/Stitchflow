import unittest
from pathlib import Path
from app.legacy.creative_service import estimate_speech
from app.creation.speech_budget import duration_budget


class SpeechCalibrationTests(unittest.TestCase):
    def test_fifty_second_target_and_counter_agree(self):
        self.assertEqual(225,duration_budget(50)['target_chars'])
        self.assertEqual(50,estimate_speech('衣'*225))
        self.assertEqual(42.2,estimate_speech('衣'*190))

    def test_punctuation_does_not_add_time_and_upper_tolerance_unchanged(self):
        self.assertEqual(50,estimate_speech('衣'*225+'，。！？\n '*30))
        budget=duration_budget(50)
        self.assertEqual((48,55),(budget['min_seconds'],budget['max_seconds']))
        self.assertEqual((50,52),(budget['aim_min_seconds'],budget['aim_max_seconds']))

    def test_active_prompt_rules_use_same_calibration(self):
        from app.creation.creation_rules import RULES
        self.assertIn('每秒4.5',RULES)
        for stage in ('generate','quality','revision_quality'):
            text=(Path(__file__).resolve().parents[1]/'prompts'/f'audience_{stage}_v1.md').read_text(encoding='utf-8')
            self.assertNotIn('3.8',text)
            self.assertIn('4.5',text)

    def test_boundary_validation_does_not_use_rounded_display_seconds(self):
        from app.creation.creative_quality import quality_problems
        normalized={'request':{'duration_seconds':121},'writing_contract':{'conditions':[]}}
        for count in (536,588):
            content='衣'*count
            self.assertFalse(any(p.startswith('成稿约') for p in quality_problems({'content':content},normalized,content)))
