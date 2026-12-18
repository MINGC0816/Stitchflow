"""Unit tests for benchmark copywriting style presets, retrieval boost, and combo-punch slots."""
import unittest
from app.creation.style_presets import (
    DEFAULT_STYLE_PRESET,
    preset_options,
    normalize_style_preset,
    style_preset_guide,
    slot_guidance,
    DEFAULT_STORE_ADVANTAGES,
    normalize_store_advantages,
)
from app.creation.open_retrieval import select_references
from app.creation.direct_writing import writing_slots


def _make_row(sid, author, content, *, shares=0, favorites=0, likes=0):
    return {
        'source_id': sid,
        'title': sid + ' 标题',
        'author': author,
        'content': content,
        'metrics': {'shares': shares, 'favorites': favorites, 'likes': likes},
        'content_types': ['顾客到店故事'],
        'signals': {},
        'audience_profiles': [],
        'expression_spans': [],
    }


def _normalized(preset='canshan_t12_fusion', content_type=None):
    return {
        'request': {
            'product_description': '大学老师平时通勤和上课，想买体面舒服、耐穿有质感的衣服',
            'extra_requirements': '',
            'duration_seconds': 45,
            'directions': {},
            'content_type': content_type,
            'primary_audience': None,
            'reference_source_id': None,
            'style_preset': preset,
        },
        'style_preset': preset,
        'style_preset_guide': style_preset_guide(preset),
        'writing_contract': {'conditions': [], 'focus_options': ['品质', '审美']},
        'field_catalog': {'fields': []},
    }


class StylePresetTests(unittest.TestCase):
    def test_preset_options_and_normalization(self):
        opts = preset_options()
        self.assertEqual(4, len(opts))
        self.assertEqual(DEFAULT_STYLE_PRESET, opts[0]['key'])
        self.assertTrue(opts[0]['is_default'])
        self.assertEqual('canshan_t12_fusion', normalize_style_preset(None))
        self.assertEqual('canshan_t12_fusion', normalize_style_preset(''))
        self.assertEqual('default_general', normalize_style_preset('default_general'))
        self.assertIsNone(style_preset_guide('default_general'))
        guide = style_preset_guide('canshan_t12_fusion')
        self.assertEqual(['灿闪的小宝贝们', 'T12Label.'], guide['preferred_authors'])
        self.assertIn('家人们', guide['banned_phrases'])
        with self.assertRaises(ValueError):
            normalize_style_preset('nonexistent_preset')

    def test_open_retrieval_prioritizes_and_interleaves_benchmark_authors(self):
        long_cs1 = '今天店里来了一位大学老师姐姐，她说平时网上买衣服总是踩雷，版型看着好看上身却不贴合，今天原本只想随便进来逛逛，没想到试了两身就特别满意，最后干脆带走了三套，穿衣服最重要的就是那份舒服和底气。'
        long_cs2 = '前几天来买过衣服的一位老师老客又回来了，还带着同事一起过来挑换季衣服，她说上次带走的那几身最近天天轮着穿，版型利落又好打理，同事问了好几次在哪买的，所以今天专门带人一起来选。'
        long_t12_1 = '其实我们开实体女装店这些年一直坚持一件事，进店从不催单也不硬推。真正懂穿衣的女性挑衣服，看重的从来不是花哨设计，而是面料贴身时的松弛感与利落剪裁。衣服的存在感弱一点，穿它的人才会更显贵。'
        long_t12_2 = '很多成熟的职场姐姐来到店里都会说，衣橱里其实不缺衣服，缺的是每天出门不用纠结、随手拿起来就能穿得体面又舒服的那几件。好衣服穿的不是标签，是你走出去时从容自在的状态。'
        short_bgm = '秋天穿搭分享'  # < 60 chars, should not outrank substantial oral scripts
        long_rk = '这是其他普通账号的一段非常长的门店口播文案，介绍顾客进店挑选衣服的过程，试穿之后觉得很不错，最后开开心心地买了两件衣服带回家，大家平时买衣服也可以多来实体店看看版型和做工。'

        rows = [
            _make_row('RK1', 'R.kings', long_rk, shares=999, favorites=999, likes=999),
            _make_row('CS_SHORT', '灿闪的小宝贝们', short_bgm, shares=5000, favorites=5000, likes=5000),
            _make_row('CS1', '灿闪的小宝贝们', long_cs1, shares=80, favorites=120, likes=300),
            _make_row('CS2', '灿闪的小宝贝们', long_cs2, shares=40, favorites=60, likes=150),
            _make_row('T12_1', 'T12Label.', long_t12_1, shares=150, favorites=200, likes=500),
            _make_row('T12_2', 'T12Label.', long_t12_2, shares=70, favorites=90, likes=210),
        ]
        trace = [{'source_id': r['source_id']} for r in rows]
        norm = _normalized('canshan_t12_fusion')
        # Without LLM (fallback path), style_cases should prioritize substantial viral benchmark scripts and interleave both authors
        chosen, style, status = select_references(norm, rows, trace, llm=None, prompt='', recent={}, limit=6)
        self.assertEqual([], chosen)
        self.assertEqual('fallback', status)
        top4_ids = [r['source_id'] for r in style[:4]]
        # Interleaved: CS1 (top 灿闪), T12_1 (top T12), CS2, T12_2 — skipping CS_SHORT and outranking RK1
        self.assertEqual(['CS1', 'T12_1', 'CS2', 'T12_2'], top4_ids)

    def test_writing_slots_combo_punch_and_balanced_authors(self):
        long_cs = '今天店里来了一位大学老师姐姐，她说平时网上买衣服总是踩雷，版型看着好看上身却不贴合，今天原本只想随便进来逛逛，没想到试了两身就特别满意，最后干脆带走了三套，穿衣服最重要的就是那份舒服和底气。'
        long_t12 = '其实我们开实体女装店这些年一直坚持一件事，进店从不催单也不硬推。真正懂穿衣的女性挑衣服，看重的从来不是花哨设计，而是面料贴身时的松弛感与利落剪裁。衣服的存在感弱一点，穿它的人才会更显贵。'
        style = [
            _make_row(f'CS{i}', '灿闪的小宝贝们', long_cs + str(i), shares=100 - i) for i in range(1, 5)
        ] + [
            _make_row(f'T{i}', 'T12Label.', long_t12 + str(i), shares=100 - i) for i in range(1, 5)
        ]
        fits = {r['source_id']: {'source_id': r['source_id'], 'reference_scope': 'expression_only', 'reason': '表达参考'} for r in style}
        norm = _normalized('canshan_t12_fusion')
        slots = writing_slots(norm, {'cases': [], 'style_cases': style}, fits, 3)
        self.assertEqual(3, len(slots))
        self.assertIn('新客到店反差', slots[0]['style_slot_role'])
        self.assertIn('老客复购', slots[1]['style_slot_role'])
        self.assertIn('反推销审美独白', slots[2]['style_slot_role'])
        # Each slot should get balanced references including both authors
        for slot in slots:
            authors = {r['author'] for r in slot['reference_sources']}
            self.assertIn('灿闪的小宝贝们', authors)
            self.assertIn('T12Label.', authors)

        # When user explicitly forces store story, P3 adapts to a third store story angle
        norm_story = _normalized('canshan_t12_fusion', content_type='顾客到店故事')
        role3, _ = slot_guidance('canshan_t12_fusion', 2, 3, norm_story)
        self.assertIn('特定场合深度选衣', role3)

        # Default general mode does not inject style_slot_role
        norm_gen = _normalized('default_general')
        slots_gen = writing_slots(norm_gen, {'cases': [], 'style_cases': style}, fits, 2)
        self.assertNotIn('style_slot_role', slots_gen[0])


    def test_store_advantages_default_override_and_guide(self):
        self.assertIn('单件比商场便宜一半多', DEFAULT_STORE_ADVANTAGES)
        self.assertNotIn('两三百', DEFAULT_STORE_ADVANTAGES)
        self.assertNotIn('150–400元', DEFAULT_STORE_ADVANTAGES)
        self.assertEqual(DEFAULT_STORE_ADVANTAGES, normalize_store_advantages(None))
        self.assertEqual('', normalize_store_advantages('   '))
        self.assertEqual('单件200-350元', normalize_store_advantages(' 单件200-350元 '))
        self.assertEqual(5000, len(normalize_store_advantages('测' * 5000)))
        guide_default = style_preset_guide('canshan_t12_fusion')
        self.assertIn('单件比商场便宜一半多', guide_default['store_advantages'])
        self.assertIn('至少 2 处具体的对比锚点', guide_default['generate_rules'])
        self.assertIn('用词空泛无对比', guide_default['quality_rules'])
        guide_custom = style_preset_guide('canshan_t12_fusion', '单件199-399元，买三套不到一千元')
        self.assertIn('买三套不到一千元', guide_custom['generate_rules'])
        self.assertIn('买三套不到一千元', guide_custom['quality_rules'])


    def test_custom_account_single_and_fusion_style_guide(self):
        from app.creation.style_presets import ACCOUNT_CUSTOM_PRESET, normalize_style_account_ids, build_account_style_guide
        self.assertEqual(ACCOUNT_CUSTOM_PRESET, normalize_style_preset(ACCOUNT_CUSTOM_PRESET))
        self.assertEqual(['a1', 'a2'], normalize_style_account_ids(['a1', 'a2', 'a1']))
        with self.assertRaises(ValueError):
            normalize_style_account_ids(['a1', 'a2', 'a3', 'a4', 'a5'])

        acc1 = {
            'account_id': 'a1', 'display_name': 'R.kings', 'author_name': 'R.kings', 'platform_label': '视频号',
            'profile': {
                'tagline': '店主复盘接待反转口碑种草', 'persona': '亲近真诚店主',
                'opening_hooks': ['人物报到式'], 'structure_steps': ['定身份', '讲顾虑', '试穿反转', '口碑收口'],
                'rhythm_traits': '口语短句', 'closing_style': '顾客复购承诺收尾',
                'slot_roles': [
                    {'role': '角色A', 'guidance': '指导A'},
                    {'role': '角色B', 'guidance': '指导B'},
                    {'role': '角色C', 'guidance': '指导C'},
                ],
            },
        }
        acc2 = {
            'account_id': 'a2', 'display_name': 'T12Label.', 'author_name': 'T12Label.', 'platform_label': '视频号',
            'profile': {
                'tagline': '克制买手审美独白', 'persona': '冷静克制主理人',
                'opening_hooks': ['审美观点切入'], 'structure_steps': ['拆解痛点', '选品标准', '金句收尾'],
                'rhythm_traits': '短句留白', 'closing_style': '高余韵金句',
                'slot_roles': [],
            },
        }
        g_single = build_account_style_guide([acc1])
        self.assertEqual(['R.kings'], g_single['preferred_authors'])
        self.assertIn('严禁出现任何具体金额数字', g_single['generate_rules'])
        role0, guide0 = slot_guidance(ACCOUNT_CUSTOM_PRESET, 0, 3, {'style_preset_guide': g_single})
        self.assertEqual(('角色A', '指导A'), (role0, guide0))

        g_fusion = build_account_style_guide([acc1, acc2])
        self.assertEqual(['R.kings', 'T12Label.'], g_fusion['preferred_authors'])
        self.assertIn('多账号融合', g_fusion['label'])
        self.assertEqual(3, len(g_fusion['slot_roles']))
        role1, _ = slot_guidance(ACCOUNT_CUSTOM_PRESET, 1, 3, {'style_preset_guide': g_fusion})
        self.assertIn('融合第2击', role1)


if __name__ == '__main__':
    unittest.main()

    def test_wash_terms_hard_blocked_and_price_diversity(self):
        from app.creation.creative_quality import quality_problems, WASH_BANNED_RE
        from app.creation.style_presets import DEFAULT_STORE_ADVANTAGES, slot_guidance
        # Ensure default store advantages and slot guidance never recommend washing
        self.assertNotIn('一千出头', DEFAULT_STORE_ADVANTAGES)
        for preset in ('canshan_t12_fusion', 'canshan_conversion', 't12_aesthetic'):
            for idx in range(3):
                _, guide = slot_guidance(preset, idx, 3, {'request': {}})
                if guide:
                    self.assertIsNone(WASH_BANNED_RE.search(guide), f'Unexpected wash term in {preset}[{idx}]: {guide}')
        # Ensure deterministic quality_problems rejects any wash-related draft
        normalized = {
            'request': {'duration_seconds': 50},
            'writing_contract': {'conditions': [], 'open_requirements': {}},
        }
        bad_review = {
            'passed': True,
            'content': '今天来店里的小姐姐选了两套通勤装，她说价格不到商场的三分之一，而且水洗几次也不变形。' * 3,
            'issues': [],
            'logic_findings': [],
            'checks': {'facts': {'passed': True, 'issues': []}, 'delivery': {'passed': True, 'issues': []}},
            'requirement_checks': [],
            'editorial_checks': {
                'narration': {'passed': True, 'reason': 'ok'},
                'focus': {'passed': True, 'reason': 'ok'},
                'reference': {'passed': True, 'reason': 'ok'},
                'batch': {'passed': True, 'reason': 'ok'},
            },
            'visual_dependency': {'level': '低', 'reason': 'ok', 'evidence': []},
            'edits': [],
        }
        probs = quality_problems(bad_review, normalized, bad_review['content'], final=True)
        self.assertTrue(any('不可水洗违禁词' in p for p in probs), probs)

