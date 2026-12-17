import unittest

from app.legacy.strategy_taxonomy import CATEGORIES, L1_STRATEGIES, validate_l1, validate_terms


class StrategyTaxonomyTests(unittest.TestCase):
    def test_fixed_l1(self):
        self.assertEqual(11, len(L1_STRATEGIES))
        self.assertEqual('穿搭教学', validate_l1('穿搭教学'))
        with self.assertRaises(ValueError):
            validate_l1('回忆切入的穿搭教学')

    def test_categories_do_not_accept_product_type(self):
        self.assertEqual(['裤装'], validate_terms(['裤装', '裤装'], CATEGORIES, '品类'))
        with self.assertRaises(ValueError):
            validate_terms(['西装裤'], CATEGORIES, '品类')


if __name__ == '__main__':
    unittest.main()
