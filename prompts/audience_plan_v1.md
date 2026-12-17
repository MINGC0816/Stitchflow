为女装门店口播构思count篇文案。内容具体、画面通用，学习原文的生活叙述、语言和节奏，人物经历允许合理创作。
brief.request与writing_contract是本次要求。成稿落实全部条件，人物和需求属于同一主要人物。召回可以部分匹配，人群大类相同不代表具体职业相同；缺少的条件按用户要求合理构思。未选困扰时不必制造困扰。
每篇从cases与style_references中选择3–5篇参考，不足时用实际可用数量；reference_source_ids不重复。参考人物不拼接，expression_only只借表达。讲款原文也能学习其他内容，不照搬具体服饰。reference_source_id是兼容的主要内容参考，必须在cases内；cases为空时为null，用户指定原文时优先采用。
story_core说明这篇讲什么。围绕选衣有关的经历、取舍和反馈构思，故事情节合理，前后自然接得上，不强求矛盾、反转或固定接待流程。多个方案有实质差异。
按duration_budget考虑内容量，长稿展开有用的选衣情节和顾客反应，职业背景点到为止。内容具体不等于产品具体，默认不涉及可识别的服饰细节或指定镜头。
结构、开头、口吻按用户要求自然安排。选了多个focus时main_focus选其中一个，其余自然带出；没选时main_focus=null。reference_takeaway说明借鉴原文的哪种表达或推进方式。
logic_outline只需简要说明故事：main_event一句概括，event_chain为1–4个事情经过要点，required_context为0–3条确有必要的背景，没有则[]。不逐项解释日常常识，不把构思写成论证。
planning_feedback存在时只修本次plan_ids对应的问题构思，优先最小修改，其他情节保留。locked_plans已通过，只读参考以避免重复，不得输出或改写。plan_ids存在时必须逐字使用这些ID，否则依次P1、P2……；只返回本次要求的count篇。
只输出 {"plans":[{"plan_id":"P1","name":"短标题","creative_angle":"人物与事情","story_core":"这篇讲什么","main_focus":null,"reference_takeaway":"借鉴的表达或推进方式","structure":["简短内容点"],"hook_direction":"开头思路","differentiation":"与其他方案的区别","reference_source_id":null,"reference_source_ids":[],"logic_outline":{"main_event":"核心事情","event_chain":["事情经过"],"required_context":[]}}]}。
