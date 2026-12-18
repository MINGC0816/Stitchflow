"""Benchmark copywriting style presets distilled from 灿闪的小宝贝们 & T12Label."""

DEFAULT_STYLE_PRESET = 'canshan_t12_fusion'
ACCOUNT_CUSTOM_PRESET = 'account_custom'

DEFAULT_STORE_ADVANTAGES = (
    '定价与性价比（严禁写具体金额数字）：平价质感档，单件比商场便宜一半多，同等质感价格不到商场专柜的一半甚至三分之一；多件配齐性价比极高，表达灵活多样\n'
    '对比商场：同等面料和剪裁，单件比商场专柜便宜一半多；价格不到商场的三分之一，花专柜买一件的预算就能配齐两三套，还不紧盯不硬推\n'
    '对比网购：网购常买5件退4件、软塌易起球有色差；咱们店性价比相近但能现场摸面料试版型，半小时试4套留3套，几乎零踩雷\n'
    '实感与口碑：面料垂顺挺括、久坐一下午不起大皱、穿一整季版型照样有筋骨感不易起球（注意：门店高端面料不可水洗，严禁写水洗/机洗/手洗/耐洗）；老客一周上班穿3天以上，常跨区开车半小时专程来复购'
)

BANNED_CHEESY_PHRASES = [
    '家人们', '宝子们', '姐妹们冲', '闭眼冲', '闭眼入', '买它', '炸裂',
    '绝绝子', 'YYDS', 'yyds', '太绝了', '封神', '惊艳全场', '一眼沦陷',
    '气质拿捏得死死的', '拿捏得死死的', '直接焊在身上', '不买后悔', '手慢无',
    '限时特惠', '全网最低', '点击下方链接', '点击左下角', '评论区扣1', '点赞关注不迷路',
    '水洗', '机洗', '手洗', '下水洗', '下水', '耐洗', '洗衣机', '洗过几回', '洗几次', '洗后不变形', '洗不变形', '洗不坏',
]

VAGUE_FILLER_WARNING = (
    '【反空洞与具体对比/量化指标（硬性）】\n'
    '- 严禁只用“价格合适 / 预算合适 / 性价比高 / 面料有质感 / 做工不错 / 实物不如预期 / 选走两套”这类谁都能说的空泛套话敷衍！\n'
    '- 每篇成稿必须自然融入【至少 2 处具体的对比锚点 + 量化数字】，让听众一听就能秒懂咱们比商场、网购或别家强在哪（从以下维度灵活组合，不要生硬堆砌）：\n'
    '  1) 价位/性价比对比（严禁出现“两三百”“七八百”“上千”“150到400元”“一千出头”等任何具体金额数字！）：必须用相对比例对比来表达，灵活轮换“单件比商场便宜一半多”“同等质感价格不到商场专柜的一半甚至三分之一”“专柜买一件外套的预算在这儿能配齐两三身”“花不到专柜一半的预算搞定整个季度通勤”“省下大半预算还能多带两件百搭内搭”等不同切口；\n'
    '  2) 省时/防踩雷效率对比：如“以前网购买5件退4件折腾半个月，来咱们店半小时试4套直接留3套”“平时逛一下午商场挑不出一件，在这儿二三十分钟配齐整个季度通勤穿搭”；\n'
    '  3) 复购/口碑/实穿频次量化：如“跨区开车三四十分钟专程找过来”“上次带走的几身一周5天上班至少穿3天”“同事追问了好几回在哪买的”；\n'
    '  4) 面料/做工实感对比（不绑定具体颜色款式，严禁出现任何水洗/机洗/手洗/耐洗词）：如对比网购软塌起球，写“上身垂顺不贴肉、久坐一下午不起大皱、穿一整季版型照样挺括有筋骨感”。\n'
    '- 【二创对标视频价位换算（硬性）】若参考原文包含高客单价（如“12件两万一”“16件两万多”）或外地地标，只借鉴其反差节奏与表达冲击力，必须自动换算为【本门店真实价位档与对比参数】，严禁照搬脱离本门店价位的高额总价！'
)

COMMON_STORE_AND_VISUAL_RULES = (
    '【通用门店口径（硬性）】全篇一律使用「济南 / 我们店 / 咱们店 / 线下实体店 / 工作室」等通用称呼，'
    '禁止出现任何具体分店名（如经四路店、高新店、万象城店）、具体商场名或对标账号名（如灿闪、T12），确保所有门店通用。\n'
    '【低画面依赖（硬性）】成稿用于匹配通用门店素材库视频，只谈抽象的「版型、剪裁、面料、质感、垂坠感、久坐不起皱、穿一季照样挺括、不易起球、透气舒服、利落松弛、好搭省心」，'
    '【面料护理红线（硬性）】门店女装多为不可水洗的高端精纺/羊毛羊绒/醋酸等面料，全篇严禁出现「水洗、机洗、手洗、下水洗、耐洗、洗几次不变形」等任何涉及清洗/水洗的词语！\n'
    '【禁止具体价格数字（硬性红线）】全篇严禁出现任何具体金额数字（如“两三百”“三四百”“七八百”“上千”“几百块”“一千三”“150到400元”等），统一改为相对比例对比话术，请按语境自然轮换“单件比商场便宜一半多”“同等质感价格不到专柜的一半”“价格不到商场的三分之一”“专柜一件的预算能配齐两三身”“省下大半预算”等多样化表达。\n'
    '严禁描写具体单品颜色、领型、纹路、袖长、具体款式组合或“看这件/镜头里”等画面指代，确保 visual_dependency 严格为「低」。\n'
    '【真实感与反油腻禁词（硬性）】像资深女装买手/店主跟老朋友聊天一样真诚克制、口语短句自然。'
    '严禁出现以下低质叫卖或网感浮夸词：' + '、'.join(BANNED_CHEESY_PHRASES) + '。'
)

STYLE_PRESETS = {
    'canshan_t12_fusion': {
        'key': 'canshan_t12_fusion',
        'label': '灿闪 × T12 爆款融合风（推荐）',
        'short_label': '灿闪×T12融合',
        'description': '融合灿闪6步高转化顾客买单骨架与T12克制高级审美金句收尾，强化对比与量化指标，3篇自动打组合拳。',
        'preferred_authors': ['灿闪的小宝贝们', 'T12Label.'],
        'generate_rules': (
            '本次启用【灿闪 × T12 爆款融合风】对标创作规范（优先于“不默认写到店故事”和“未选困扰不写痛点”的通用默认规则，但仍完全服从用户明确提出的要求与否定条件）：\n'
            '1. 【严格按本篇 style_slot_guidance 落位】每篇先执行系统分配的组合拳角色，确保多篇之间在故事类型、切入点、顾客关系、对比维度和收尾金句上真正拉开差异。\n'
            '2. 【6步高转化口播骨架（到店故事篇）】开篇前2秒先定「目标人群标签 + 真实来由或选衣困扰」→ 写出带具体对比的购物痛点或预期反差（例如网购买5件退4件、逛商场一下午挑不到一件、专柜动辄上千太贵、导购贴身紧跟不自在）→ 门店顾问读懂审美、不硬推、克制推荐 → 试穿后瞬间认可与实感对比（垂顺不贴肉、久坐不起大皱、比专柜/网购强在哪）→ 有具体件数/省钱倍数/效率支撑的买单结果 → 用一句 T12 式克制高级审美金句收尾。\n'
            '3. 【反推销审美独白写法（审美独白篇）】像老朋友聊天一样直白戳中这类女性在商场和网购之间两头受气的真实纠结（商场太贵、网购踩雷率高），用本门店的真实价位与选品标准讲清“为什么花两三百也能穿出上千块的利落体面、不催单不硬推”，落回穿衣底气与生活状态。\n'
            '4. ' + VAGUE_FILLER_WARNING + '\n'
            '5. 【T12 高级感金句收尾（必含且各篇不同）】结尾必须用1–2句克制、有余韵、值得转发收藏的价值金句自然收住，严禁三篇照抄同一句原话，也不要生硬喊口号。\n'
            '6. ' + COMMON_STORE_AND_VISUAL_RULES
        ),
        'quality_rules': (
            '本次启用【灿闪 × T12 爆款融合风】质检标准：\n'
            '1. 允许并鼓励自然写出贴合目标人群常识的购物痛点、预期反差、到店试穿认可、复购带朋友、反推销选品态度、T12 式克制审美金句收尾，以及符合 store_advantages 定位的合理量化对比数字（如半小时挑完、网购买5退4、单件比商场便宜一半多、专柜价一半/三分之一、专柜一件预算配齐两三身、一次带走5–8件、一周穿3天等）——严禁以“用户未选困扰”“未提供该数字事实”或“不默认写到店故事”为由误判不通过！\n'
            '2. 必须严格拦截以下实质问题（发现即在 issues 列明原句并将对应检查置 false、passed=false）：\n'
            '   - 【用词空泛无对比】：整篇仍停留在“价格合适 / 面料有质感 / 做工好 / 选走两套”等泛泛描述，缺乏至少 2 处具体的对比锚点或量化数字指标（判 reference=false, passed=false）；\n'
            '   - 【价位穿帮】：出现任何具体价格数字（如“两三百”“七八百”“上千”“几百块”“150到400元”“两万一”等），违背【禁止具体价格、改用相对比例对比】红线（判 facts=false, passed=false）；\n'
            '   - 出现反油腻禁词（' + '、'.join(BANNED_CHEESY_PHRASES[:14]) + '等低质叫卖或浮夸网感词）；\n'
            '   - 出现硬编码具体分店名（经四路店/高新店/万象城店等）或对标账号名（灿闪/T12），除非用户明确要求；\n'
            '   - 违反低画面依赖（描写具体衣服颜色、领型、纹路、袖长、具体单品款式或镜头指代）；\n'
            '   - 明显偏离本篇分配的 style_slot_role（例如指定写老客复购却写成首次进店，或三篇收尾金句雷同）。'
        ),
        'revise_rules': '局部修改时保持【灿闪 × T12 爆款融合风】的具体对比与量化数字冲击力（贴合 store_advantages 门店真实价位）、克制真诚口播质感、通用门店口径、低画面依赖与反油腻边界。',
        'batch_rules': '本批采用【灿闪 × T12 爆款融合风】，各篇共享克制高级的实体店买手口吻和价值金句收尾方式属于正常风格统一，不算重复；重点检查各篇是否真正落实了不同的故事切入角度与对比侧重（如价差对比 / 省时防踩雷对比 / 复购耐穿口碑），且结尾金句互不雷同。',
    },
    'canshan_conversion': {
        'key': 'canshan_conversion',
        'label': '灿闪强成交买单风',
        'short_label': '灿闪成交风',
        'description': '侧重灿闪的小宝贝们风格：强人群标签开场、预期反差、量化性价比与效率对比、爽快多套买单。',
        'preferred_authors': ['灿闪的小宝贝们'],
        'generate_rules': (
            '本次启用【灿闪强成交买单风】对标创作规范（优先于“不默认写到店故事”和“未选困扰不写痛点”的通用默认规则，同时服从用户明确要求）：\n'
            '1. 采用灿闪经典6步强成交口播结构：人群标签+到店来由开场 → 带具体对比的购物痛点或预期反差（如网购买5退4、逛商场一下午空手、原本只想随便看看）→ 顾问高效读懂需求、不强推 → 上身试穿后的真实惊喜与体感对比（垂顺显瘦、久坐不起皱、质感不输专柜）→ 有明确件数/价位优势的爽快买单结果 → 温暖真诚的一句话收尾。\n'
            '2. 语气亲切自然、像实体店主聊自家熟客，节奏利落，多用口语短句和真实转述，不端着、不矫情。\n'
            '3. ' + VAGUE_FILLER_WARNING + '\n'
            '4. 多篇之间按 style_slot_guidance 从新客反差、老客复购/带朋友、不同穿衣场景三个维度拉开差异。\n'
            '5. ' + COMMON_STORE_AND_VISUAL_RULES
        ),
        'quality_rules': (
            '本次启用【灿闪强成交买单风】质检标准：允许并鼓励常识性选衣困扰、预期反差及贴合 store_advantages 的合理量化对比数字，不以“未选困扰”或“未提供数字”误判；'
            '必须拦截：用词空泛缺乏至少2处具体对比与量化指标、照搬高价位导致与门店真实价位穿帮、反油腻禁词、硬编码具体分店名或对标账号名、高/中画面依赖，以及多篇套用相同故事情节。'
        ),
        'revise_rules': '局部修改时保持【灿闪强成交买单风】的具体量化对比、亲切爽快店主口播质感、通用门店口径与低画面依赖。',
        'batch_rules': '本批采用【灿闪强成交买单风】，共享店主分享成交故事的口吻不算重复；检查各篇人物处境、对比角度、到店来由和选衣转折是否真正不同。',
    },
    't12_aesthetic': {
        'key': 't12_aesthetic',
        'label': 'T12 高级审美独白风',
        'short_label': 'T12审美风',
        'description': '侧重T12Label.风格：克制冷静的实体店买手审美视角、短句留白、品质与价位真实对比、高传播价值金句。',
        'preferred_authors': ['T12Label.'],
        'generate_rules': (
            '本次启用【T12 高级审美独白风】对标创作规范（同时完全服从用户明确要求）：\n'
            '1. 以克制、松弛、有品味的实体女装买手/主理人口吻娓娓道来，短句为主、节奏从容有呼吸感，拒绝喧闹叫卖和过度热情推销。\n'
            '2. 聚焦目标人群的审美心境、穿衣松弛感与“人穿衣而非衣穿人”的选品理念，并用克制具体的对比事实（如对比商场溢价、对比网购踩雷率与耐穿频次，严格贴合 store_advantages 价位）讲透实体店为什么值得专程来，不写空泛抒情。\n'
            '3. ' + VAGUE_FILLER_WARNING + '\n'
            '4. 每篇结尾留一句高质感、克制耐品、适合转发收藏的审美/生活金句，且多篇金句互不重复。\n'
            '5. ' + COMMON_STORE_AND_VISUAL_RULES
        ),
        'quality_rules': (
            '本次启用【T12 高级审美独白风】质检标准：允许克制审美独白、常识性选衣困扰、贴合 store_advantages 的克制量化对比事实与高质感金句收尾；'
            '必须拦截：全文空泛抒情缺乏具体对比支撑、与门店真实价位穿帮、反油腻禁词、喧闹促销语气、硬编码分店名或账号名、高/中画面依赖，以及多篇观点或金句雷同。'
        ),
        'revise_rules': '局部修改时保持【T12 高级审美独白风】的克制松弛短句节奏、具体对比支撑、高审美金句收尾、通用门店口径与低画面依赖。',
        'batch_rules': '本批采用【T12 高级审美独白风】，共享克制买手口吻不算重复；检查各篇切入观点、对比事实与结尾金句是否有实质差异。',
    },
    'default_general': {
        'key': 'default_general',
        'label': '默认通用模式',
        'short_label': '默认通用',
        'description': '沿用系统原有通用口播生成规则，不做特定对标账号风格偏置。',
        'preferred_authors': [],
        'generate_rules': '',
        'quality_rules': '',
        'revise_rules': '',
        'batch_rules': '',
    },
}

PRESET_ORDER = ['canshan_t12_fusion', 'canshan_conversion', 't12_aesthetic', 'default_general']


def preset_options():
    return [
        {
            'key': STYLE_PRESETS[k]['key'],
            'label': STYLE_PRESETS[k]['label'],
            'short_label': STYLE_PRESETS[k]['short_label'],
            'description': STYLE_PRESETS[k]['description'],
            'is_default': k == DEFAULT_STYLE_PRESET,
        }
        for k in PRESET_ORDER
    ]


def normalize_style_preset(value):
    if value is None or value == '':
        return DEFAULT_STYLE_PRESET
    if not isinstance(value, str) or (value not in STYLE_PRESETS and value != ACCOUNT_CUSTOM_PRESET):
        raise ValueError('对标文案风格无效，请重新选择。')
    return value


def normalize_style_account_ids(value):
    if value is None or value == '':
        return []
    if not isinstance(value, list):
        raise ValueError('对标账号选择格式无效。')
    out = []
    for item in value:
        if not isinstance(item, str):
            raise ValueError('对标账号标识无效。')
        s = item.strip()
        if not s:
            continue
        if len(s) > 64:
            raise ValueError('对标账号标识过长。')
        if s not in out:
            out.append(s)
    if len(out) > 4:
        raise ValueError('最多同时融合 4 个对标账号风格。')
    return out


def normalize_store_advantages(value):
    if value is None:
        return DEFAULT_STORE_ADVANTAGES
    if not isinstance(value, str):
        raise ValueError('门店硬核卖点须为文本。')
    return value.strip()


def _format_account_profile_block(acc, index=None):
    name = acc.get('display_name') or acc.get('author_name') or '所选对标账号'
    plat = acc.get('platform_label') or ''
    prefix = f"【对标账号{index}：{name}{'（' + plat + '）' if plat else ''}】" if index is not None else f"【目标对标账号：{name}{'（' + plat + '）' if plat else ''}】"
    prof = acc.get('profile') if isinstance(acc.get('profile'), dict) else None
    if not prof or not prof.get('tagline'):
        return (
            f"{prefix}\n"
            f"- 风格画像尚未单独缓存，请严格以本次召回的该账号高赞原文案例（author={acc.get('author_name') or name}）为准，"
            f"重点学习其真实说话口吻、开头切入方式、叙事节奏与收口习惯。"
        )
    lines = [
        prefix,
        f"- 风格定位：{prof.get('tagline', '')}",
        f"- 人设与口吻：{prof.get('persona', '')}",
    ]
    hooks = prof.get('opening_hooks') or []
    if hooks:
        lines.append('- 招牌开头钩子：' + '；'.join(hooks[:4]))
    steps = prof.get('structure_steps') or []
    if steps:
        lines.append('- 核心结构骨架：' + ' → '.join(steps[:6]))
    if prof.get('rhythm_traits'):
        lines.append(f"- 句式与节奏特征：{prof['rhythm_traits']}")
    if prof.get('closing_style'):
        lines.append(f"- 结尾收口风格：{prof['closing_style']}")
    if prof.get('style_rules_summary'):
        lines.append(f"- 关键模仿要点：{prof['style_rules_summary']}")
    samples = prof.get('sample_phrases') or []
    if samples:
        lines.append('- 脱敏节奏范式参考：' + ' / '.join(samples[:4]))
    return '\n'.join(lines)


def _build_account_slot_roles(accounts):
    names = [a.get('display_name') or a.get('author_name') or '对标账号' for a in accounts]
    if len(accounts) == 1:
        prof = accounts[0].get('profile') if isinstance(accounts[0].get('profile'), dict) else None
        learned_roles = (prof or {}).get('slot_roles') or []
        if len(learned_roles) >= 3:
            return learned_roles[:3]
        nm = names[0]
        fallback = [
            {'role': f'{nm}风 · 核心痛点/反差切入', 'guidance': f'按「{nm}」已学习的说话口吻与开头钩子切入目标人群核心选衣痛点，推进至具体实感与对比结果，用该账号标志性收口方式自然收尾。'},
            {'role': f'{nm}风 · 熟客口碑/实穿体验切入', 'guidance': f'延续「{nm}」的叙事节奏，从高频实穿、耐穿口碑或回头复购/带朋友场景切入，与第1篇明显拉开切入视角与收尾表达。'},
            {'role': f'{nm}风 · 选品态度/场景效率切入', 'guidance': f'用「{nm}」独特的买手/店主表达视角切入具体生活或职场场景，突出不硬推、高效挑衣与性价比优势，结尾金句与前两篇互不雷同。'},
        ]
        merged = list(learned_roles) + fallback[len(learned_roles):]
        return merged[:3]

    # Multi-account fusion: build 3 distinct combination slots blending all selected accounts
    joined = ' × '.join(names)
    a1, a2 = names[0], names[1]
    p1 = (accounts[0].get('profile') or {}) if isinstance(accounts[0].get('profile'), dict) else {}
    p2 = (accounts[1].get('profile') or {}) if isinstance(accounts[1].get('profile'), dict) else {}
    r1 = (p1.get('slot_roles') or [{}])[0].get('role') or f'{a1}叙事骨架'
    r2 = (p2.get('slot_roles') or [{}, {}])[min(1, max(0, len(p2.get('slot_roles') or []) - 1))].get('role') or f'{a2}审美口吻'
    return [
        {
            'role': f'融合第1击 · {a1}开场骨架 + {a2}质感收尾',
            'guidance': f'本篇重点融合【{joined}】：前半段借用「{a1}」的开头钩子与推进节奏（参考角度：{r1}），融入具体对比与量化效率，后半段落回「{a2}」的口吻温度与招牌收口方式。',
        },
        {
            'role': f'融合第2击 · {a2}视角切入 + {a1}真实对比',
            'guidance': f'本篇与第1篇彻底拉开视角：以「{a2}」标志性视角/节奏起手（参考角度：{r2}），中段结合「{a1}」的强真实感与具体对比支撑（复购/耐穿/省时），结尾形成全新收口。',
        },
        {
            'role': f'融合第3击 · 多账号平衡共振（场景/选品观点）',
            'guidance': f'本篇将【{joined}】的语言节奏与价值表达自然融为一体，切入与前两篇完全不同的生活/职场场景或选品理念，做到听感自然统一、对比扎实、结尾金句与前两篇完全不重复。',
        },
    ]


def build_account_style_guide(accounts, store_advantages=None):
    valid = [a for a in (accounts or []) if isinstance(a, dict) and (a.get('display_name') or a.get('author_name'))]
    if not valid:
        return None
    adv = normalize_store_advantages(store_advantages)
    adv_block = (
        '\n【本门店核心卖点与对比参数（创作与质检基准）】\n' + adv
        if adv else ''
    )
    preferred_authors = []
    display_names = []
    account_ids = []
    for acc in valid:
        aid = str(acc.get('account_id') or '').strip()
        if aid and aid not in account_ids:
            account_ids.append(aid)
        dn = str(acc.get('display_name') or acc.get('author_name') or '').strip()
        if dn and dn not in display_names:
            display_names.append(dn)
        au = str(acc.get('author_name') or dn).strip()
        if au and au not in preferred_authors:
            preferred_authors.append(au)

    is_fusion = len(valid) >= 2
    if not is_fusion:
        a0 = valid[0]
        plat = a0.get('platform_label') or ''
        label = f"对标账号 · {display_names[0]}{'（' + plat + '）' if plat else ''}"
        short_label = f"{display_names[0]}风格"
        tagline = ((a0.get('profile') or {}).get('tagline') if isinstance(a0.get('profile'), dict) else '') or f"学习「{display_names[0]}」视频口播的叙事结构、口吻与节奏。"
        profile_blocks = _format_account_profile_block(a0)
        fusion_hint = (
            f"本次启用【{label}】动态对标风格（已从该账号真实视频口播中提炼，优先于“不默认写到店故事”和“未选困扰不写痛点”的通用默认规则，但仍完全服从用户明确提出的要求与否定条件）：\n"
            f"1. 【严格还原目标账号风格DNA】深度模仿下述风格画像中的人设口吻、开头钩子、推进骨架、句式节奏与收口方式，同时结合本次召回的该账号高赞原文案例体会语感。\n"
            f"2. 【严格按本篇 style_slot_guidance 落位】确保3篇成稿在切入角度、人物处境、对比维度与收口表达上明显拉开差异，绝不套模板雷同。\n"
        )
    else:
        joined = ' × '.join(display_names)
        label = f"多账号融合 · {joined}"
        short_label = joined[:24] + '融合'
        tagline = f"融合 {joined} 共 {len(valid)} 个对标账号的口播风格特征，在保留门店红线前提下取长补短。"
        profile_blocks = '\n\n'.join(_format_account_profile_block(a, idx + 1) for idx, a in enumerate(valid))
        fusion_hint = (
            f"本次启用【{label}】多对标账号融合风格（优先于“不默认写到店故事”和“未选困扰不写痛点”的通用默认规则，但仍完全服从用户明确提出的要求与否定条件）：\n"
            f"1. 【有机融合多账号长板】将以下 {len(valid)} 个对标账号的风格画像融会贯通（如结合其叙事骨架、开头钩子、口吻温度与结尾收口），严禁生硬拼接导致前后人设割裂。\n"
            f"2. 【严格按本篇 style_slot_guidance 落位】每篇按分配的融合侧重写出差异化角度，3篇之间在切入点、对比锚点与收尾金句上完全不雷同。\n"
        )

    banned_names = '、'.join(dict.fromkeys([*display_names, *preferred_authors]))
    slot_roles = _build_account_slot_roles(valid)

    generate_rules = (
        fusion_hint
        + profile_blocks + '\n'
        + '3. ' + VAGUE_FILLER_WARNING + '\n'
        + '4. ' + COMMON_STORE_AND_VISUAL_RULES
        + f"\n【门店通用红线优先覆盖（硬性）】若上述对标账号原风格习惯中涉及具体报价数字、具体单品颜色款式描写、具体分店/外地地标、水洗词或账号原名「{banned_names}」，一律以本门店通用红线为准：只保留该账号的口吻、节奏与结构骨架，具体金额改用相对比例对比，具体款式改用抽象版型/面料/质感表达。"
    )
    quality_rules = (
        f"本次启用【{label}】对标质检标准：\n"
        f"1. 允许并鼓励按所选对标账号风格自然写出常识性选衣痛点、预期反差、到店试穿/复购体验、选品观点以及符合 store_advantages 定位的合理量化对比（如半小时挑完、网购买5退4、单件比商场便宜一半多、专柜价一半/三分之一、一次带走多件等）——严禁以“用户未选困扰”“未提供该数字事实”或“不默认写到店故事”为由误判不通过！\n"
        f"2. 必须严格拦截以下实质问题（发现即判 passed=false）：\n"
        f"   - 【风格跑偏或空泛无对比】：明显偏离所选对标账号的口吻/结构节奏，或整篇停留在泛泛套话、缺乏至少2处具体对比锚点或量化指标（判 reference=false, passed=false）；\n"
        f"   - 【价位与护理红线穿帮】：出现任何具体价格数字（如“两三百”“七八百”“上千”“几百块”等）或“水洗/机洗/手洗/耐洗”等禁词（判 facts=false, passed=false）；\n"
        f"   - 出现反油腻禁词（{'、'.join(BANNED_CHEESY_PHRASES[:14])}等低质叫卖词）；\n"
        f"   - 出现硬编码具体分店名（经四路店/高新店/万象城店等）或对标账号原名（{banned_names}）；\n"
        f"   - 违反低画面依赖（描写具体衣服颜色、领型、纹路、袖长、具体单品款式或镜头指代）；\n"
        f"   - 明显偏离本篇分配的 style_slot_role 或多篇结尾/结构雷同。"
    )
    revise_rules = (
        f"局部修改时保持【{label}】已学习的口吻、句式节奏与收口特征，同时坚守门店通用口径、低画面依赖、具体比例对比与反油腻边界（不出现具体价格数字、水洗词及账号原名）。"
    )
    batch_rules = (
        f"本批采用【{label}】，各篇共享该对标风格的口吻与节奏属于正常风格统一，不算重复；重点检查各篇是否落实了不同的切入角度、人物处境、对比维度与收尾表达，且互不雷同。"
    )
    return {
        'key': ACCOUNT_CUSTOM_PRESET,
        'label': label,
        'short_label': short_label,
        'description': tagline,
        'account_ids': account_ids,
        'preferred_authors': preferred_authors,
        'banned_phrases': list(BANNED_CHEESY_PHRASES),
        'store_advantages': adv,
        'slot_roles': slot_roles,
        'generate_rules': generate_rules + adv_block,
        'quality_rules': quality_rules + adv_block,
        'revise_rules': revise_rules + (('\n本门店卖点基准：' + adv) if adv else ''),
        'batch_rules': batch_rules,
    }


def style_preset_guide(key, store_advantages=None, *, accounts=None):
    preset_key = normalize_style_preset(key)
    if preset_key == ACCOUNT_CUSTOM_PRESET:
        return build_account_style_guide(accounts, store_advantages)
    adv = normalize_store_advantages(store_advantages)
    if preset_key == 'default_general':
        if not adv:
            return None
        # Even in default_general mode, if user kept/edited custom store_advantages, expose them gently as reference facts
        return None
    item = STYLE_PRESETS[preset_key]
    adv_block = (
        '\n【本门店真实硬核卖点与量化对比基准（创作必须贴合此定位，不得偏离价位档）】\n' + adv
        if adv else ''
    )
    return {
        'key': item['key'],
        'label': item['label'],
        'preferred_authors': list(item['preferred_authors']),
        'banned_phrases': list(BANNED_CHEESY_PHRASES),
        'store_advantages': adv,
        'generate_rules': item['generate_rules'] + adv_block,
        'quality_rules': item['quality_rules'] + adv_block,
        'revise_rules': item['revise_rules'] + (('\n本门店卖点基准：' + adv) if adv else ''),
        'batch_rules': item['batch_rules'],
    }


def _requires_store_story(normalized):
    req = normalized.get('request') or {}
    kind = req.get('content_type') or ''
    if any(k in kind for k in ('到店', '故事', '成交', '买单', '走单')):
        return True
    text = (req.get('product_description') or '') + ' ' + (req.get('extra_requirements') or '')
    return any(k in text for k in ('必须写到店', '只写到店故事', '写顾客到店'))


def slot_guidance(key, index, count, normalized):
    preset_key = normalize_style_preset(key)
    if preset_key == 'default_general':
        return None, None
    if preset_key == ACCOUNT_CUSTOM_PRESET:
        guide = (normalized or {}).get('style_preset_guide') or {}
        roles = guide.get('slot_roles') or []
        if not roles:
            return None, None
        chosen = roles[index % len(roles)]
        return chosen.get('role'), chosen.get('guidance')
    force_story = _requires_store_story(normalized)
    if preset_key == 'canshan_t12_fusion':
        if index % 3 == 0:
            return (
                '新客到店反差成交（效率/价差对比+T12金句）',
                '本篇承担组合拳第1击【新客到店反差成交】：写目标人群第一次来咱们店，重点打出【网购踩雷 / 逛商场太贵太累 vs 咱们店省时省钱、试穿零踩雷】的强烈量化对比（如网购买5退4或专柜七八百上千，在咱们店半小时试几套、同等质感价格不到商场的三分之一或花专柜一套预算配齐两三身，切忌死板套用“一千出头”），最后用一句克制高级的T12风格金句收尾。',
            )
        if index % 3 == 1:
            return (
                '老客复购 / 带朋友口碑成交（实穿频次/耐穿对比+T12金句）',
                '本篇承担组合拳第2击【老客复购 / 带朋友或跨区专程回头】：写老客上次买回去的高频实穿与耐穿口碑（如一周5天上班穿3天、久坐不起大皱、穿了一整个季度版型照样挺括不起球、同事问了好几回在哪买的，甚至跨区开车半小时专门再来/带闺蜜来），这次高效补齐多件直接带走，结尾用一句与前篇完全不同的T12质感金句收尾。',
            )
        if not force_story:
            return (
                '反推销审美独白（T12买手视角+性价比真相）',
                '本篇承担组合拳第3击【反推销 / 审美选品独白】：采用T12Label.标志性的克制买手独白视角，直白讲透为什么很多人逛商场溢价高还被导购紧盯、网购又总踩雷（软塌起球退货率高），分享我们店同等质感单件比商场便宜一半多、只做耐穿版型与舒适面料、不催单不硬推的选品底气，结尾用一句高余韵的审美金句收住。',
            )
        return (
            '特定场合深度选衣成交（预算对比+一衣多穿+T12金句）',
            '本篇承担组合拳第3击【特定生活/职场场景深度选衣】：切入与前两篇完全不同的具体场景（如重要汇报、公开课、出差换季），重点打出【不花商场冤枉钱、一套专柜预算配齐两三套、日常和正式场合都能穿出高出镜率】的具体对比与量化结果，结尾用T12高质感金句收尾。',
        )
    if preset_key == 'canshan_conversion':
        roles = [
            ('新客到店反差买单（网购/商场对比）', '重点打出网购踩雷或商场高价低效 vs 咱们店半小时高效试穿、价格不到商场三分之一/专柜一件预算配齐两三身的强对比成交（价格说法灵活多样，避免千篇一律），亲切真诚收尾。'),
            ('老客复购 / 带闺蜜同事一起选', '重点写出上次带走的衣服高频实穿（一周穿好几天、穿一整季挺括不易起球、同事追问），这次专程回头或带朋友配齐换季衣橱。'),
            ('高效解决具体穿衣困扰', '切入具体职场/生活穿衣痛点，突出省时间、高留单率、花更少预算穿出更利落质感的量化买单体验。'),
        ]
        return roles[index % 3]
    # t12_aesthetic
    roles = [
        ('克制选品与反推销独白（拆解商场与网购痛点）', '以克制买手视角拆解“商场溢价高、网购踩雷率高”的行业现状，讲透咱们店平价质感、不催不推、长期耐穿的选品标准，金句收尾。'),
        ('安静的熟客复购与实穿共鸣', '从一个安静真实的熟客高频实穿与回头复购细节切入，用具体耐穿体验与省心效率体现同频审美，金句收尾。'),
        ('女性穿衣底气与衣橱断舍离', '洞察目标人群从“网购买一堆穿两次就闲置”到“花合理预算留几件穿两三年的好版型”的消费变化，金句收尾。'),
    ]
    return roles[index % 3]
