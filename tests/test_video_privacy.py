"""Face-cover sticker rules shared by preview and export."""
import unittest
from app.video import video_privacy as pv


class StickerRulesTests(unittest.TestCase):
    data = dict(step_ms=200, samples=[[0, [[.3, .25, .2]]], [200, [[.3, .25, .2], [.94, .23, .2]]], [400, []]])

    def test_auto_faces_use_nearest_samples_and_neighbours(self):
        # Stickers are opt-in, so the sample must enable auto explicitly.
        found = pv.stickers(dict(privacy=dict(auto=True)), dict(self.data), 150)
        self.assertEqual(len(found), 2)
        self.assertAlmostEqual(found[0][2], .2 * pv.FACE / pv.COVER)

    def test_shot_without_privacy_settings_renders_clean(self):
        # The default deliverable carries no face-cover overlay.
        self.assertEqual(pv.stickers({}, dict(self.data), 150), [])
        self.assertEqual(pv.stickers(dict(privacy={}), dict(self.data), 150), [])

    def test_auto_default_is_off(self):
        self.assertIs(pv.AUTO_DEFAULT, False)
        self.assertEqual(pv.validate({})['auto'], False)

    def test_explicit_false_still_clean(self):
        shot = dict(privacy=dict(auto=False))
        self.assertEqual(pv.stickers(shot, dict(self.data), 150), [])

    def test_hidden_spot_suppresses_only_that_false_hit(self):
        shot = dict(privacy=dict(auto=True, hidden=[dict(x=.93, y=.24)], manual=[]))
        self.assertEqual([round(f[0], 2) for f in pv.stickers(shot, dict(self.data), 200)], [.3])

    def test_auto_off_keeps_manual_stickers(self):
        shot = dict(privacy=dict(auto=False, manual=[dict(x=.5, y=.4, size=.22)]))
        self.assertEqual(pv.stickers(shot, dict(self.data), 200), [(.5, .4, .22)])

    def test_validate_bounds_and_clears_hidden_when_auto_off(self):
        self.assertEqual(pv.validate(dict(auto=False, hidden=[dict(x=.1, y=.1)]))['hidden'], [])
        for bad in (dict(auto='yes'), dict(manual=[dict(x=2, y=.1, size=.2)]), dict(manual=[dict(x=.1, y=.1, size=.01)]), dict(hidden=[dict(x=-1, y=0)])):
            with self.assertRaises(ValueError):pv.validate(bad)
