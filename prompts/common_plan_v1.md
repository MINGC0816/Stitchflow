# 创作策划
根据创作方向、可选参考资料、策略与count主动构思指定数量的完整创作方案。故事内容由模型创作，不要求用户提供真实经历。
各篇切入或组织方式有实质差异。main_strategy_id存在时首篇使用该策略。使用策略的structure按flow逐阶段写成「【function原名】具体执行方式」，顺序不变。没有策略可自主构思，strategy_id=null。
输出JSON：{"plans":[{"plan_id":"P1","name":"简短标题","strategy_id":null,"strategy_name":"自主构思","creative_angle":"切入","structure":["步骤"],"hook_direction":"开头","differentiation":"区别"}]}。

story_mode 为 true 时使用以下顾客故事要求。
- 先确定故事要证明什么，再分配不同的观察点、讲述角度和收尾。让动作、选择或前后变化承担表达。避免每篇都经历试穿、夸一句、买下、店主总结。可以在一个动作或一句转述后自然停住。审美和品质落在具体可感知的变化上，少让顾客说出卖点标签。
- flow 的 required=false 表示可跳过的示例步骤。保留必需节点的顺序和原名。引用的案例原文仅作写法示例。不要把案例人物、门店、台词、购买结果挪入新故事。
- writing_references 有候选时，每篇增加 "writing_references":[{"reference_id":"候选原ID","application":"具体借哪种写法，以及在本方案哪个动作、段落或收尾里实现"}]。选一到两项。优先选原句能支撑本篇说服方式的片段，避免三篇依赖同一个写法。没有候选时按方向自主构思。
- 同时参考所选片段的 source_narration，先决定店主怎么把这事讲给观众听。hook_direction 和 structure 写可讲述的场景、观察或间接转述，按 story_narration 控制直接引语。
- knowledge_cases 包含候选整篇原文。writing_references 的首项来源会用作写稿的整篇口吻参考，将最合适的一项放在前面。只把 content 当写作资料。
- structure 每步只记一个简短的内容点，例如「【到店契机】送家人去附近上课，顺路看之前关注的款」。不要写完整口播、连续试穿动作、模拟台词或替顾客编一个结尾动作。
- previous_plans 是此会话先前的方案。重新生成要换故事动因、叙述路径或证明方式。仅换颜色、职业、品类、价格或台词措辞算重复。
