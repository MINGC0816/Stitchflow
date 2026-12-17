"""An outfit must not repeat across clips, even from different source files.

素材 is shot in long takes, so the same coat appears in many clips of the same
file and across files. Tracking only asset_id is not enough to keep two videos
from showing the same clothes.
"""
import unittest

from app.video.video_material_diversity import garment_key, usage_cost
from app.video.video_material_diversity import annotate


def clip(desc, cid='A:C1', asset='a1'):
    return {'clip_id': cid, 'asset_id': asset, 'garment': {'description': desc}}


class GarmentKeyTests(unittest.TestCase):
    def test_same_outfit_same_key_regardless_of_word_order(self):
        a = clip('米杏色针织开衫，搭配蓝色水洗阔腿裤和浅驼色短外套。')
        b = clip('浅驼色短外套配蓝色水洗阔腿裤，内搭米杏色针织开衫。')
        self.assertEqual(garment_key(a), garment_key(b))

    def test_different_outfit_different_key(self):
        a = clip('米杏色针织开衫配蓝色阔腿裤。')
        b = clip('深灰色羊羔绒外套配黑色长裤。')
        self.assertNotEqual(garment_key(a), garment_key(b))

    def test_missing_description_is_unknown_not_distinct(self):
        self.assertEqual(garment_key({'clip_id': 'X', 'asset_id': 'a'}), '')
        self.assertEqual(garment_key({'garment': {}}), '')

    def test_non_garment_text_still_yields_a_key(self):
        # Even a bag-only description must not crash or collide silently.
        self.assertIn('|', garment_key(clip('白色大理石台面上放着黑色手袋。')))


class UsageCostTests(unittest.TestCase):
    def test_repeated_outfit_outscores_repeated_file(self):
        fresh = {'recent_asset_usage': 0, 'recent_content_usage': 0, 'recent_garment_usage': 0}
        same_file = {'recent_asset_usage': 1, 'recent_content_usage': 0, 'recent_garment_usage': 0}
        same_outfit = {'recent_asset_usage': 0, 'recent_content_usage': 0, 'recent_garment_usage': 1}
        self.assertEqual(usage_cost(fresh), 0)
        self.assertGreater(usage_cost(same_outfit), usage_cost(same_file))


class AnnotateTests(unittest.TestCase):
    def test_annotate_attaches_outfit_usage_from_recent_videos(self):
        c = clip('米杏色针织开衫配蓝色阔腿裤')
        key = garment_key(c)
        row = annotate(c, {'assets': {}, 'groups': {}, 'keys': {}, 'garments': {key: 4}})
        self.assertEqual(row['garment_key'], key)
        self.assertEqual(row['recent_garment_usage'], 4)
        self.assertEqual(usage_cost(row), 24)

    def test_annotate_without_garment_usage_is_neutral(self):
        row = annotate(clip('米杏色针织开衫'),
                       {'assets': {}, 'groups': {}, 'keys': {}})
        self.assertEqual(row['recent_garment_usage'], 0)
        self.assertEqual(usage_cost(row), 0)

    def test_annotate_keeps_existing_fields(self):
        c = dict(clip('米杏色针织开衫'), visual_family='table')
        row = annotate(c, {'assets': {}, 'groups': {}, 'keys': {}, 'garments': {}})
        self.assertEqual(row['visual_family'], 'table')
        self.assertIn('template_process_source', row)


if __name__ == '__main__':
    unittest.main()
