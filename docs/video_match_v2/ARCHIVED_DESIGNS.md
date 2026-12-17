# 废案及历史设计索引

更新于 2026-12-03。当前正式方案见 [CURRENT_TEMPLATE_FLOW.md](CURRENT_TEMPLATE_FLOW.md)。

## 保留规则

原设计文档、仍存在的原实现和相关提示词保留并标记“废案”，记录替代关系。正式入口采用当前方案。此前已按要求删除或覆盖的部分如实登记；数据备份、历史验收记录与完整源码分别标注。

## 视频制作相关方案

| 方案 | 状态与停用原因 | 保留位置 | 当前替代 |
|---|---|---|---|
| 整理、叠放和包装交付统一放在展示之后；源时长等于成片时长 | 废案。前者拆散同套衣服的小过程，后者限制慢素材的动作提速 | 原规则与替代记录见`garment_sequence_and_speed_20261204.md` | 同套展示与叠放优先配套；源区间、成片时长和速度分别记录，预览编辑导出共用换算 |
| 顾客背景逐句配现场与泛素材，成套衣物较晚进入 | 废案。原53.75秒样例前22.75秒以现场素材为主，独立穿搭分类仅9秒 | 原任务缓存；`business_chain_audit_20261204.md`与`presentation_and_subtitle_style_20261204.md` | 顾客简短引入，口播背景可持续覆盖多套衣物，服务过程自然收尾；篇幅参考用于优先排序 |
| 开头通过服装关键词准入并强调衣物突出 | 废案。空间、柜台及人物被词表挡掉，工作过程又因措辞不同漏进开头 | `opening_recall_audit_20261204.md`及原请求、原选片；原提示词偏向保留在诊断记录 | `opening_view`按真实观看主体准备空间、人物、整体造型与展示候选，现有名额分配保留不同观看对象 |
| 候选只按阶段评分、时长和近期使用分配，顾客故事以任意成套成果收尾 | 废案。展示占据名额，把已有接袋送别挤出候选；模型将临走和认可也配成衣物展示 | `business_chain_audit_20261204.md`，原任务缓存及`data/story-selection-audit-20261204/before-request.json` | 池内排序继续复用，补充已有业务动作名额，按文案事件规划并区分到店服务和快递题材 |
| 手动更换只开放模型原段落候选 | 废案。用户难以调整到库里已有的其它合适画面 | `test_video_copy_story`旧行为记录、`business_chain_audit_20261204.md` | 模型推荐优先，同店同画幅其它现有素材可搜索与替换 |
| 说明清理为空、字段或引用格式有误即使整份选片失败 | 废案。原文中的否定表达被本地清理，连带丢弃已经生成的完整选片 | `archive/video_copy_story_strict.py.txt`；`matching_recovery_20261204.md` 和原任务缓存 | 本地补齐画面依据、归一化可修复字段并完成组装；模型不可用保留失败和重试入口 |
| 末镜类型、标签或语义判断冲突时整单失败 | 废案。关键词漏认柜台与标志墙，把“9感悟”已经生成的完整方案直接拦截 | `archive/video_story_ending_strict.py.txt`；`output_first_ending_recovery_20261204.md` 和原调用缓存 | 完整产出优先，类型判断用于现有素材内排序与调整；未知时保留模型选片，末镜不可用时安排其它合法片段 |
| 最后一段写收束理由，展示、包装和交付都作为宽泛closing候选 | 废案。原任务用“回看”理由在收装后重新展示衣物，段落说明掩盖整体结束状态的缺口 | `ending_diagnosis_20261204.md`；`data/ending-audit-20261204/report.json`、`ending.jpg` 与原任务调用缓存 | 同一次生成明确本条结束状态和末镜，核对真实局部画面并预留最后区间，见 `ending_fix_20261204.md` |
| 将开头数字钩子按交易结果字面配成装袋，预览每镜切源时清空再加载 | 废案。钩子应以服装与搭配吸引观看，花器配色与衣物审美混用会偏离主体；冷加载造成接点停顿 | `data/hook-playback-20261204/before-repair.json`、`playback-before.json`，诊断见 `hook_and_playback_20261204.md` | 钩子候选、主体与用途依据参与原一次规划；播放器预先准备下一镜并保留末帧接续 |
| 固定比例三阶段决定结构，来源标记硬筛选，整片段补时长 | 废案。遮蔽模型选材、截取偏离用途，难以形成配合文案的画面推进 | `production_fast_retrieval.py::run_template_archived`、`template_rank_archived.md`、`archive/video_fast_matching_v23.py.txt`；历史过程提案保留 | `FastRetrieval.run` 一次流式规划文案配画段落，组装遵循用途动作范围与计划顺序，见 `copy_story_matching_20261203.md` |
| 文案意图拆分 → 用途/画面双索引召回 → 逐表达单元排序 | 废案。固定视频模板只需要按店铺和阶段选材，逐句理解和语义召回增加了耗时与画面碎片化 | `production_fast_retrieval.py::run_archived`、`units`、`vector_pools`；`script_units.md`、`fast_rank.md`；历史阶段文档 | 本地安排三个阶段、准备阶段候选，一次模板选材 |
| 模板阶段仍走全文理解与双向语义召回 | 过渡实验废案。模板边界和角色已明确，可以由程序完成 | 原过渡逻辑保留在 `run_archived` 及相关方法条件分支 | 正式 `run` 使用 `video_story_template.stages` 与阶段候选 |
| 四秒分片，强调不同来源和画面变化 | 废案。容易形成短片拼接、同一素材交替回来，割裂连续服务过程 | `video_fast_matching.py` 的非模板分支及历史文档 | 模板阶段内按动作过程和可用时长组装 |
| 宽泛视觉相似组全片互斥 | 废案。相同桌面、风格下的不同衣物与动作被一起排除，不适合展示整理模板 | `production_visual_layout.py::similar`、原分组字段、`for_use(content=False)`；组装非模板分支 | 模板分支采用 `content_groups` 的实际内容重复关系，同时校验源时间重叠 |
| V2 深度匹配：候选看图复核、全局计划、精裁和再次复核 | 历史废案。此前按用户“把V2深度匹配相关的都删了”的要求移除了正式入口和相关实现；本次只登记原处理事实 | `stage00`～`stage05` 合同/交付文档；`data/backups/remove-deep-matching-20261202-180457/` 中的数据库与候选/计划数据备份 | 同店模板流程复用现有编辑与草案采用接口。该备份属于数据备份，本次没有恢复已删除源码 |
| 原槽位式编辑器与旧配画弹窗 | 历史实现保留供查阅，正式项目页使用镜头工作台 | `frontend/js/video_projects.js` 中旧编辑器/`visualDialog`；旧 HTML 节点；相关测试 | `VideoShotWorkbench`，继续使用既有项目、预览和导出数据 |
| “更换当前镜头”复用整个表达阶段重组 | 废案。局部操作会改变其他镜头，指定短画面可能被自动组装跳过 | `video_shot_workbench.js::drawRecommendationsArchived`、`composeParagraph`；`video_fast_planning.py::recompose`、`calculate_saved`；诊断见 `replacement_diagnosis_20261203.md` | 当前镜头区间内明确选择一个或多个源区间，凑齐时长后试看确认；统一使用 `video_shot_replacement.py::replace` |
| 固定顺序截取阶段前12条，模型排序后去重，跨任务各自选材 | 废案。少数源视频的重叠片段占满名额，相近任务反复使用同一批长片 | `production_fast_retrieval.py::template_pools_archived` 原实现；`diversity_audit_20261203.md` 和真实任务上下文 | `video_material_diversity.py::balanced_pool` 先分配不同源视频名额；`recent_usage` 使用近期已完成任务及当前采用后的编辑结果；组装阶段执行近期使用权重 |
| 重复导入也调用自动分析，借助enqueue复用或恢复结果 | 废案。分析输入版本变化会把文件跳过变成新分析，失败恢复也被混入导入操作 | 原自动分析调用继续用于新入库素材；旧条件与行为记录见 `duplicate_import_fix_20261203.md` | 重复文件直接完成跳过，已有分析与失败状态保留；用户通过分析或重试入口显式处理 |
| 预览字幕直接显示整段文案 | 已被分句字幕替代。整段信息量偏大，阅读节奏跟随整段时长 | 原显示方式为 `currentSentence.text`；行为记录见 `clause_subtitles_20261203.md`，原文案分段及导航继续保留 | `VideoComposition.buildCaptions` 按分句生成连续字幕时间，`captionAt` 按播放位置显示当前分句 |

## 学习和预处理的历史方向

| 方向 | 状态 | 当前处理 |
|---|---|---|
| 参考经验以原画面描述做Embedding，主要寻找相似画面 | 已被替代的设计。此前已改写实现，完整旧版源码未在本次恢复 | `reference_retrieval_v2.py` 以 `visual_method` 建立参考经验文档，寻找可迁移的方法 |
| 生产预处理把文案用途提前作为经验检索 Query | 已被替代的设计方向，按现存记录登记 | 先生成真实视觉 Query，召回完整经验，再在用途生成中结合真实画面完成迁移 |
| 用额外模型调用过滤经验、复核用途或重写防御性套话 | 已被替代的设计方向 | 经验取舍和用途推导在同一次生成中完成，正文采用肯定具体的提示词与本地清理 |

上述学习和素材索引能力继续服务离线理解及素材库独立搜索。它们与“在线视频制作是否需要逐句语义召回”分别管理。

## 历史文档的阅读方式

`stage00_audit.md` 至 `stage05_delivery.md` 以及 `VIDEO_CREATION_STAGE09*` 保留当时设计与验收结论。深度匹配、逐句意图配画和槽位式工作流按本索引标记状态；其中仍被复用的素材、索引、时间轴、来源校验及导出能力以当前代码为准。

项目中其它已废弃业务实现集中在 `app/legacy/`，具体定位见 `docs/project-structure.md`。这里记录视频制作与素材学习领域的替代关系。
