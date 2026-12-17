"""The ranking request must stay small without losing what the assembler needs.

The provider aborts long pre-fills, so candidates are capped; but the opening
hooks the prompt reads by id and the reviewed 成套动作 must always survive, or
assembly fails only after the model call has already been paid for.
"""
import unittest

from app.production.production_fast_retrieval import FastRetrieval


def clip(cid, role=None, stage_text='', directory=''):
    return {'clip_id': cid, 'sequence_role': role, 'visual_content': stage_text,
            'source_directory': directory, 'start_ms': 0, 'end_ms': 5000,
            'suitable_contents': [{'use_id': 'U1', 'content': '用途'}]}


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.retrieval = FastRetrieval.__new__(FastRetrieval)

    def test_reviewed_clips_always_survive(self):
        rows = [clip(f'R{n}', role='pull') for n in range(5)]
        rows += [clip(f'X{n}') for n in range(100)]
        kept = self.retrieval.budget_clips(rows)
        ids = {c['clip_id'] for c in kept}
        self.assertTrue({f'R{n}' for n in range(5)} <= ids)

    def test_hooks_always_survive(self):
        rows = [clip(f'X{n}') for n in range(100)]
        hooks = ['X90', 'X95', 'X99']
        kept = self.retrieval.budget_clips(rows, hooks)
        ids = {c['clip_id'] for c in kept}
        self.assertTrue(set(hooks) <= ids)

    def test_leaving_beats_always_survive(self):
        leaving = [clip('L1', stage_text='顾客提着购物袋走出玻璃门离开门店'),
                   clip('L2', stage_text='顾客提袋跨过店门走向街边')]
        leaving[0]['source_directory'] = 'D:/高新店/顾客出门'
        rows = leaving + [clip(f'X{n}') for n in range(100)]
        kept = self.retrieval.budget_clips(rows)
        ids = {c['clip_id'] for c in kept}
        self.assertIn('L1', ids)

    def test_result_is_bounded(self):
        rows = [clip(f'X{n}') for n in range(200)]
        kept = self.retrieval.budget_clips(rows)
        self.assertLessEqual(len(kept), max(FastRetrieval.CLIP_BUDGET, 0) + 50)

    def test_original_order_preserved(self):
        rows = [clip(f'X{n}') for n in range(50)]
        kept = self.retrieval.budget_clips(rows)
        positions = [int(c['clip_id'][1:]) for c in kept]
        self.assertEqual(positions, sorted(positions))

    def test_no_duplicates(self):
        rows = [clip(f'X{n}') for n in range(80)]
        kept = self.retrieval.budget_clips(rows, ['X5', 'X7'])
        ids = [c['clip_id'] for c in kept]
        self.assertEqual(len(ids), len(set(ids)))

    def test_small_input_is_untouched(self):
        rows = [clip('A'), clip('B'), clip('C')]
        kept = self.retrieval.budget_clips(rows)
        self.assertEqual([c['clip_id'] for c in kept], ['A', 'B', 'C'])


class PayloadShapeTests(unittest.TestCase):
    def _clip(self):
        return {'clip_id': 'A:C1', 'asset_id': 'as1', 'visual_content': '画面',
                'start_ms': 0, 'end_ms': 5000, 'suitable_contents': [
                    {'use_id': 'U1', 'content': '用途', 'visual_basis': '依据',
                     'editing_method': '推进'}]}

    def test_bookkeeping_fields_are_dropped(self):
        payload = FastRetrieval.ranking_payload(self._clip(), {}, {}, {})
        for field in ('asset_id', 'recent_asset_usage', 'recent_content_usage',
                      'presentation'):
            self.assertNotIn(field, payload)

    def test_decision_fields_are_kept(self):
        payload = FastRetrieval.ranking_payload(self._clip(), {}, {}, {})
        for field in ('clip_id', 'visual_content', 'source_start_ms',
                      'source_end_ms', 'display_role', 'visual_family',
                      'outfit_id', 'uses'):
            self.assertIn(field, payload)
        self.assertEqual(payload['uses'][0]['use_id'], 'U1')
        self.assertIn('action_ranges', payload['uses'][0])

    def test_per_use_prose_only_for_sensitive_beats(self):
        plain = FastRetrieval.ranking_payload(self._clip(), {}, {}, {})
        self.assertNotIn('visual_basis', plain['uses'][0])
        self.assertNotIn('editing_method', plain['uses'][0])
        reviewed = dict(self._clip(), sequence_role='pull')
        kept = FastRetrieval.ranking_payload(reviewed, {}, {}, {})
        self.assertEqual(kept['uses'][0]['visual_basis'], '依据')
        self.assertEqual(kept['uses'][0]['editing_method'], '推进')


if __name__ == '__main__':
    unittest.main()
