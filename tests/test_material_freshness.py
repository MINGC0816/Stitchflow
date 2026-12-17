"""Fresh footage must outrank recently used footage.

Two customer stories generated a minute apart shipped 14 of 17 identical shots
even though 189 clips were available, because role fit was ordered ahead of
reuse and the reviewed/focused paths bypassed freshness entirely.
"""
import unittest

from app.video.video_material_diversity import balanced_pool


def clip(cid, asset, reused, start=0, end=8000, text='衣物展示：米杏色开衫'):
    return {'clip_id': cid, 'asset_id': asset, 'start_ms': start, 'end_ms': end,
            'visual_content': text, 'source_duration_ms': end,
            'recent_asset_usage': reused, 'recent_content_usage': 0,
            'suitable_contents': [{'use_id': 'U1', 'content': '展示'}]}


class FreshnessOrderTests(unittest.TestCase):
    unit = {'unit_id': 'u', 'phase': 'main', 'estimated_start_ms': 0, 'estimated_end_ms': 12000}

    def test_fresh_clips_fill_the_pool_before_reused_ones(self):
        reused = [clip(f'R{n}', f'ra{n}', 5) for n in range(8)]
        fresh = [clip(f'F{n}', f'fa{n}', 0) for n in range(8)]
        pool = balanced_pool(self.unit, reused + fresh, 6, 'seed')
        ids = [c['clip_id'] for c in pool]
        self.assertEqual([i for i in ids if i.startswith('R')], [])

    def test_pool_falls_back_to_reused_when_fresh_is_exhausted(self):
        reused = [clip(f'R{n}', f'ra{n}', 5) for n in range(4)]
        fresh = [clip(f'F{n}', f'fa{n}', 0) for n in range(2)]
        pool = balanced_pool(self.unit, reused + fresh, 6, 'seed')
        ids = [c['clip_id'] for c in pool]
        self.assertEqual(len([i for i in ids if i.startswith('F')]), 2)
        self.assertEqual(len([i for i in ids if i.startswith('R')]), 4)

    def test_all_fresh_keeps_original_role_priority(self):
        fresh = [clip(f'F{n}', f'fa{n}', 0) for n in range(6)]
        pool = balanced_pool(self.unit, fresh, 4, 'seed')
        self.assertEqual(len(pool), 4)
        self.assertTrue(all(c['recent_asset_usage'] == 0 for c in pool))

    def test_no_duplicate_assets_in_pool(self):
        rows = [clip(f'F{n}', 'same', 0) for n in range(4)]
        rows += [clip(f'G{n}', f'other{n}', 0) for n in range(4)]
        pool = balanced_pool(self.unit, rows, 6, 'seed')
        assets = [c['asset_id'] for c in pool]
        self.assertEqual(len(assets), len(set(assets)))


if __name__ == '__main__':
    unittest.main()
