"""The 18 职业人群 are first-class 人群身份 values, not free text.

Business gave a fixed roster; these tests pin the roster, the coarse-parent
expansion used by recall, and that the picker payload actually serves them.
"""
import unittest

from app.analysis.material_schema import (
    DEFINITIONS, OCCUPATIONS, OCCUPATION_PARENT, expand_identity,
)

EXPECTED = [
    '自媒体创业', '中学老师', '国美老板', '行业导师', '小学老师', '体制内中层',
    '税务管理', '上班族', '律师', '连锁饭店老板', '空间规划师', '空间灯光师',
    '国企', '高中老师', '二胎宝妈', '大学老师', '大学教授', 'gap的职业经理人',
]


def identity_labels():
    row = next(d for d in DEFINITIONS if d[0] == 'audience_identity')
    return row[5]


class OccupationRosterTests(unittest.TestCase):
    def test_exactly_the_agreed_eighteen(self):
        self.assertEqual(sorted(OCCUPATIONS), sorted(EXPECTED))
        self.assertEqual(len(OCCUPATIONS), 18)

    def test_every_occupation_is_selectable(self):
        labels = identity_labels()
        missing = [name for name in EXPECTED if name not in labels]
        self.assertEqual(missing, [])
        self.assertEqual(len(labels), len(set(labels)), '人群身份 出现重复枚举值')

    def test_coarse_categories_survive(self):
        # Existing cases are tagged with the coarse buckets; they must stay valid.
        labels = identity_labels()
        for coarse in ('体制内/国企', '老师', '宝妈', '个体户/小老板',
                       '自媒体', '其他白领', '其他/未明确'):
            self.assertIn(coarse, labels)

    def test_every_occupation_has_a_known_parent(self):
        labels = identity_labels()
        for name in OCCUPATIONS:
            self.assertIn(name, OCCUPATION_PARENT, f'{name} 缺少归类')
            self.assertIn(OCCUPATION_PARENT[name], labels,
                          f'{name} 的归类不在枚举内')


class OccupationExpansionTests(unittest.TestCase):
    def test_fine_choice_pulls_in_its_parent(self):
        self.assertEqual(expand_identity(['中学老师']), ['中学老师', '老师'])
        self.assertEqual(expand_identity(['律师']), ['律师', '其他白领'])
        self.assertEqual(expand_identity(['国企']), ['国企', '体制内/国企'])

    def test_coarse_choice_is_unchanged(self):
        for coarse in ('老师', '其他白领', '体制内/国企', '其他/未明确'):
            self.assertEqual(expand_identity([coarse]), [coarse])

    def test_no_duplicates_and_order_kept(self):
        self.assertEqual(expand_identity(['中学老师', '小学老师']),
                         ['中学老师', '老师', '小学老师'])
        self.assertEqual(expand_identity([]), [])
        self.assertEqual(expand_identity(None), [])

    def test_unknown_value_is_passed_through(self):
        # A user-maintained enum stays usable even without a parent mapping.
        self.assertEqual(expand_identity(['用户维护人群']), ['用户维护人群'])


class RetrievalExpansionTests(unittest.TestCase):
    """A fine pick must still reach cases tagged with the coarse parent."""

    def _normalized(self, picked):
        return {'request': {'directions': {'audience_identity': [picked]},
                            'content_type': '顾客到店故事'},
                'signals': {}, 'writing_contract': {'conditions': []}, 'exclusions': {}}

    def _directions(self, picked):
        from app.creation.material_retrieval import expand_identity as retrieval_expand
        from app.analysis.audience_schema import as_list
        field = {'uses': ['recall'], 'match_group': 'audience',
                 'values': identity_labels(),
                 'empty_values': ['其他/未明确'], 'choices': []}
        from app.analysis.audience_fields import meaningful_values
        expanded = retrieval_expand('audience_identity', [picked])
        return meaningful_values(field, expanded)

    def test_retrieval_reaches_coarse_tagged_case(self):
        got = self._directions('中学老师')
        self.assertIn('中学老师', got)
        self.assertIn('老师', got)
        self.assertNotIn('其他白领', got)

    def test_retrieval_keeps_unrelated_occupations_out(self):
        got = self._directions('律师')
        self.assertIn('其他白领', got)
        self.assertNotIn('老师', got)
        self.assertNotIn('二胎宝妈', got)

    def test_each_fine_pick_adds_at_most_one_parent(self):
        for name in OCCUPATIONS:
            got = self._directions(name)
            self.assertEqual(got, [name, OCCUPATION_PARENT[name]]
                             if OCCUPATION_PARENT[name] != name else [name],
                             f'{name} 扩写结果不符合预期')


if __name__ == '__main__':
    unittest.main()
