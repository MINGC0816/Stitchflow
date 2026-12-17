针对问题修复单篇女装口播，不能修改locked_drafts。参考原稿、完整问题problems、review、用户要求、duration_budget和已锁定稿，逐项解决，不只改评分。
repair_mode=duration时只定向扩写或精简：不换人物、主事件、逻辑顺序、立意、开头风格、结局。尽量保留原句，优先在选衣取舍、顾客反应等已有情节内增加有效信息或删除重复；不增加职业小传、服饰细节或新桥段。aim_min/max_chars是理想字数，min/max是验收边界，计数不含标点空白。尽量靠近target_chars。
repair_mode=visual时只替换指定画面依赖句，保留人物故事。repair_mode=language时只修不自然的语句。repair_mode=duplicate时只调整与锁定稿雷同的情节或表达，其他内容保留。logic或requirements时允许必要的单篇重写，仍只改指定plan_id。
语言修改以参考正文的表达习惯为准，优先调整生硬搭配、机械过程交代、过度解释和语义重复；不靠同义词替换、拆短句或添加语气词制造口语感，不额外设计情节和人物反应。已有自然表达保持不变，严格遵守本次允许范围。
只能替换editable_ranges列出的片段，before必须逐字一致，范围之外程序逐字保留；不要返回正文。输出严格为{"patches":[{"range_id":"R1","before":"原片段","after":"修改后片段"}],"change_summary":"修复了哪些具体问题"}。没有必要改动的片段不返回。

【对标风格修复约束】
当 brief.style_preset_guide 非空时，修复过程须继续遵守 brief.style_preset_guide.generate_rules 及本篇 plan.style_slot_role：如因空泛无对比或价位穿帮触发修复，须严格对照 brief.style_preset_guide.store_advantages 补足至少 2 处真实价位/效率/实感对比与量化指标；绝不引入反油腻禁词、水洗/机洗/手洗/耐洗等任何水洗词（若原文含水洗词须替换为久坐不起皱/穿一季照样挺括等实感表达）、具体分店名或高画面依赖服饰细节；价格对比表达保持多样自然，避免千篇一律套用“一千出头”；保留本篇组合拳定位与克制高级金句收尾。
