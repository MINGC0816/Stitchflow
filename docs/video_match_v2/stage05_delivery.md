# 阶段5交付记录

> 2026-12-03 状态说明：历史阶段记录。文中的逐句语义匹配、深度匹配和旧交互方案归入废案；仍在复用的学习、Embedding、素材、时间轴及导出能力以当前实现为准。当前正式入口见 [同店模板流程](CURRENT_TEMPLATE_FLOW.md)，替代关系与保留位置见 [废案索引](ARCHIVED_DESIGNS.md)。

日期2026-11-30，版本v2.0.retrieval。目标为文案理解、用途/画面两路向量召回、保守文本初筛及可追溯初始候选；下一阶段才做真实视觉可用性验证。

## 改动范围

- 新增app/production/production_retrieval_v2.py：原文锚点/单元、共用理解缓存、真实双向向量检索、方向内轮流排序、14/6与补充、重叠分组、文本初筛、源和generation快照、单轮补充召回。
- 修改app/production/production_clip_search.py：默认V2持久任务，显式列名写入，失败恢复成功步骤、内部Future一次等待、旧任务兼容读取、历史源指纹投影。
- 新增prompts/video_match_v2/script_units.md与candidate_text_filter.md；不使用旧用途全文扫描或KNOWLEDGE_STYLE。
- 修改frontend/js/content-search.js：模式选择、手动读取、来源/真实片段范围/起始证据帧缩略图、V2待核验标识、历史源变化保护。本阶段V2没有直接采用为镜头的按钮。
- 必要集成修改frontend/js/video_projects.js：项目搜索传原有段落及实际存储时长，避免把项目当独立文案重估；未替换VisualPlanning.execute或改旧规划算法。
- frontend/css/ui.css只让新增读取按钮所在行可换行。
- 新增tests/test_production_retrieval_v2.py、tests/js/test_content_search_v2.js。tests/test_content_matching.py中的三个旧流程构造点显式选旧版本，原断言保留，新默认V2另有独立测试。
- 新增scripts/validation/validate_retrieval_v2.py，受控试点、真实已有版本、同Raw同单元双模式对照，一次Future等待，不轮询。
- docs/video_match_v2/stage05_contract.md为下一阶段唯一新增检索合同；此文件记录验证和交付。

production_api.py原有POST/GET/retry委托已经满足新参数透传，无需重复修改；app/server.py已有ClipSearch装配会自然采用新默认。未修改参考学习、Raw视觉分析、音频生成、旧项目编辑、导出或采用流程。

## 自动化验证

阶段开始前21项旧文案匹配/Raw测试通过，17.648秒。

- 新检索+旧内容匹配+数学向量索引31项通过，11.513秒，其中16项新增检索测试。
- Raw、参考检索、素材/导入、知识迁移、旧规划44项通过，28.044秒。
- Python合计75项通过。覆盖原文/否定转折/空白、原项目时长、Query数/重复、白名单先于topK、真实NumPy排序、多用途去重/30→60→120深度、14/6补充、重叠不union、空库与失败区别、信息不足保留、全部排除、仅视觉定位、源/generation过期、补充轮次/整轮20个/已见关联排除、持久失败重试复用理解、旧历史和真实HTTP同源适配。
- Node 15项通过，含3项新增ContentSearch事件/请求测试；content-search.js、video_projects.js语法检查通过。
- 新Node测试用明确的最小DOM fixture验证：提交不自动查询进度、手动读取、方向与项目参数、源帧缩略图、真实媒体路径、V2不能被直接采用、历史源失效不加载替换文件。它不替代图形布局验收；按用户要求没有使用computer-use。

原4个业务数据库的SHA256仍与阶段0一致，主业务库/用户文案/人工编辑/配置未改动。测试数据库和真实验证任务在独立试点目录。

## 真实模型与素材对照

目录data/video-match-v2-stage04-pilot-20261130，沿用阶段4同一组3条真实Raw的当前有效分析：12个clip、17个用途Document、12个视觉Document。chat实际gpt-6.1-sol，Embedding实际本地Qwen3-Embedding-0.6B（1024维），没有重新分析Raw或重学参考。

两篇完整已有文案从原content_workbench.db只读选取并固定版本，不生成合成文案冒充业务验收：

| 文案版本 | 真实来源 | 表达单元 | usage_only任务/保留关联 | dual任务/保留关联 |
|---|---|---:|---|---|
| 5f9c605825894258b6fa35a1f95ddc3c | 9感悟，已有定稿，二胎妈妈选衣 | 7 | ac966ef4c3434b58a8022ddbee7b654c / 62 | 7263e2484f634ed79321487643fb714d / 62 |
| 1c409e4fce8445b79677775c072a9073 | 已保存的盛世花城顾客回访稿，非定稿标识 | 6 | e2f5be6f4e00438f86b7cd173203faf0 / 51 | 760b2f8ecd244ea383f392fbbd487e84 / 50 |

四个任务均done、无error，每单元最多20个不同clip。本样本实际每单元8～10个；表中62/51等是跨单元关联数，不能解释成独立clip数量或匹配质量。每篇两种模式的原文单元和两类Query完全相同；dual的理解调用缓存实际复用，elapsed=0/reused=true，未重新改写文案分段。第一篇1次真实理解+每模式3批初筛，第二篇1次理解+每模式2批初筛；共2次实际理解、10次实际文本初筛和本地向量请求。实际用途深度最多17、视觉最多12，按实际库大小取值，没有声称完成了真实大库30/60/120对比；该扩展算法由数学向量测试覆盖。

人工再次对照商品与包装源视频的全部采样联系表，以及26组（13单元×2模式）的前5/前10候选：

- 商品Raw确实展示米白图案毛衣、卡其裤、毛领外套及细节/相邻组合关系。两模式中，9感悟U2（舒适与质感）与回访稿U3（选择/质感）的前5各5个均为可辅助该表达的商品画面；前10实际只有8个，8个均属于商品支持方向。这不是舒适度、价格或试穿满意的视觉证明。
- 9感悟U4（单品互相组合）可明确承担组合关系的C1/C8，两模式均列前两位；前5中2个、前10实际8个中2个符合这一较窄目标。其余细节画面保留为可能辅助候选，不能把保守保留当全部精准命中。
- 设备桌面两个clip在两篇全部13个单元中均被文本初筛排除。包装书写/地面包裹在少数服务、满意、信任和收束单元被保守保留，最多是服务过程辅助线索，不证明顾客认可。地面包裹301ms片段尤其需要阶段6核验持续时间和表达适配。
- 素材没有顾客互动/试穿反馈、价格信息、回访行为或店员口头劝退画面。相关文案事实没有被本阶段宣称已经找到真实匹配画面，下一阶段允许视觉核验后无合适候选。
- 两模式结果接近，排序和一项文本初筛存在变化；12个真实clip不足20，不能据此声称双向普遍优于仅用途，也不能据保留数量评价效果。14/6及同容量20的确定性规则另由大于20个数学fixture验证。

证据保留在独立试点的stage05-inputs.json、stage05-summary.json、stage05-search-{id}.json、stage05-manual-review.json及受控calls目录，均不入包。stage05-final-read.json使用最终源码经真实HTTP读取4个已完成任务并校验：全部源当前有效、generation仍active、无过期关联，候选真实起始帧Range返回206及JPEG头。最后读取不调用模型，也不查询中间进度。

## 交付与后续

正式交付为archives/video_match_v2_stage05_incremental.zip及stage05_manifest.json。按阶段开始前SHA快照核对，只打包本阶段修改/新增源码、提示词、测试和合同；不含数据库、data、原视频、图片、原始响应、密钥、模型权重或历史ZIP。

下一阶段使用stage05_contract.md中的candidates与supplemental_recall进行真实视觉核验。阶段5不输出usable_ranges、不裁剪、不生成最终方案；没有自动补充循环。
