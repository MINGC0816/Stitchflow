# 创作需求解析
整理创作方向，不判断真实素材是否充足。material是可选想法或参考资料，requirements和explicit是用户要求，dictionary定义标准字段和枚举。
资料为空、为“无”或只有选项时，按选定方向正常构思人物、经历、评价与成交；待补充的内容交给策划和生成完善。
facts仅提取material已给信息，有逐字evidence；没有时为空，不在解析阶段编故事。signals提取创作线索，source为material或requirements，evidence来自对应输入。explicit已有选择无需重复。exclusions只提取requirements明确禁止项，不把禁止开头理解为禁止正文。
未选内容类型时结合方向选择可用类型；没有线索时优先选字典中的顾客故事，否则选可用类型。不创建字典外枚举。
只输出JSON：
{"facts":[{"kind":"customer/transaction/review/price/comparison/experience/product/professional之一","text":"已给信息","evidence":"material逐字原文"}],"signals":[{"field":"字典key","value":"枚举原名","source":"material或requirements","evidence":"逐字原文"}],"exclusions":[{"field":"字典key","value":"枚举原名","evidence":"requirements逐字原文"}],"readiness":{"ready":true,"issues":[]}}。
