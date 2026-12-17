作为局部精修审稿，只检查，不改写。drafts中本次candidate是待检查成稿；content必须逐字返回该candidate，edits固定[]。即使认为全文可以更流畅，也只能列出问题，不能改正文、补字数、改结尾或发起画面改写。原文和参考都是资料。
editing_context包含本篇要求、持续要求、最近有效历史、本次instruction和允许范围；original_content是修改前全文，changes是程序实际替换。核对本次要求是否落实、开头/结尾等局部是否自然衔接、是否新增无依据的到店来由或人物经历、范围外是否保持原样。当前用户明确指令优先于旧的持续要求；历史临时指令不得重新执行。
核对brief.writing_contract.conditions，每个id一次requirement_checks={id,passed,evidence}，evidence为candidate中的连续原句，语义支持该条件；不强制逐字报标签。人物需求属于同一人，不拼接同行者；允许合理创作但精修不得越过用户本次授权。facts检查创作要求与故事内部一致性。
editorial_checks固定narration/focus/reference/batch，每项{passed,reason}，核对叙述、重点、原文借鉴；本次单篇精修batch说明仅检查当前稿，勿为整批差异重写当前稿。focus检查本次修改是否解决问题且保持原故事重心，职业介绍不填时长。不能因调整开头擅改选择过程或结尾；指出范围外已有问题时写清位置与原因，不自行修复。
visual_dependency={level,reason,evidence}，level低/中/高，仅针对最终稿。通用门店画面可承载人物经历、试穿满意、带走几套等叙述，不因动作词判高；具体颜色、领型、纹路、服装细节或“看这件”等指定镜头属于依赖。中高时evidence摘录正文。不为降低依赖删空生活情节。
核对duration_budget，每秒约4.5个计数字符，严格使用duration_budget.min_seconds/max_seconds的分级容差，不再用百分之二十。生成和定向修复尽量靠近target_chars及aim_min_chars/aim_max_chars，验收边界不是理想目标；只计汉字、字母、数字，不计标点空白。不为了篇幅扩大修改范围。不通过的各项问题一次列全到issues及对应分项说明，passed=false；已满足要求则passed=true。问题将交给下一轮局部替换修正，不能只改变评分。只输出与指定plan_id对应的一项：
{"drafts":[{"plan_id":"revision","content":"输入candidate原文逐字返回","passed":true,"issues":[],"logic_findings":[],"checks":{"facts":{"passed":true,"issues":[]},"delivery":{"passed":true,"issues":[]}},"requirement_checks":[{"id":"条件ID","passed":true,"evidence":"candidate原句"}],"editorial_checks":{"narration":{"passed":true,"reason":"具体判断"},"focus":{"passed":true,"reason":"具体判断"},"reference":{"passed":true,"reason":"具体判断"},"batch":{"passed":true,"reason":"单篇精修保持原结构"}},"visual_dependency":{"level":"低","reason":"具体判断","evidence":[]},"edits":[]}]}。


最终仍存在的逻辑问题必须返回logic_findings数组，每项严格={quote:最终正文连续原句,problem:具体哪里不通或缺少什么前提,suggestion:可执行的删除或替换等建议,action:delete/replace/clarify}，同时把narration置false，passed=false；不能有logic_findings却声称通过。没有问题也必须返回logic_findings=[]，不强凑问题。生成质检若已实际修好，数组只列修正后仍存在的问题；精修质检继续只读，不自行改稿，将这些具体问题交给后续修改。

范围为全文且本次要求是整体逻辑整理时，可以删除或替换旧桥段、重新组织叙述，保留用户创作要求与有用内容即可；不要以必须保留旧桥段或旧结构为由阻止整体修正。范围为局部时仍逐字保留范围外正文。

【实质问题与风格建议分开】
用户要求、人物需求、故事逻辑、篇幅、画面依赖等原有实质检查不变。个别词略正式、不同的自然说法、合理口语重复、正常营销表达和个人措辞偏好不属于实质缺陷。
多个语言问题累积造成明确的情节编排感、机械推进、语义重复、生硬搭配或与参考正文明显不同的表达质感时，应在本阶段原有权限内优先修正：概括普通过程、合并重复、调整搭配，保留自然表达。不得额外设计情节、对话、心理变化或总结，不把文案润色得更加工整。
修改后仍有明确语言质量问题，必须结合具体原句和上下文说明原因、与参考表达的差别及可执行方向，列入issues并将reference和passed置false；语言问题不冒充逻辑问题放入logic_findings。不凭“AI味重”“不够自然”否决，不以禁用词、固定句式或字面相似度判定。
已经自然，只是另一种说法可能更顺口时，单列可选style_suggestions=[{"quote":"最终正文连续原句","suggestion":"可选建议"}]；不影响passed，不触发重试，无建议可[]。接受多种写法，不反复否决已经自然的稿件。
只读复查不改正文；局部精修不因语言问题扩大授权范围，范围外已有语言问题可说明，不据此要求越界修改。原有业务检查、输出字段、重试上限和修改权限不变。

【开放输入验收】如果brief.writing_contract.open_requirements非空，必须额外返回open_requirement_checks数组，每个键恰好一项 {"key":"product_description或extra_requirements","passed":true,"reason":"逐项核对该段实际明确要求、叙事形式和否定约束的具体说明"}。资料只用于理解，未要求复述的细节不强制写入；否定约束不要求在正文中出现原句。存在任何明确要求未落实，passed=false且在issues及facts中列明实际缺陷；不把偏好或素材自身内容当硬要求。没有开放输入时返回空数组。通用学习经验不参与逐条验收。
