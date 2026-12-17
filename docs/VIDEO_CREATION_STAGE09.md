# 第09阶段 文案驱动的画面方案

> 2026-12-03 状态说明：历史设计与验收记录。旧的文案驱动画面规划流程归入废案，素材库、学习、编辑和导出中持续复用的部分按当前代码执行。当前方案见 [同店模板流程](video_match_v2/CURRENT_TEMPLATE_FLOW.md)，历史替代关系见 [废案索引](video_match_v2/ARCHIVED_DESIGNS.md)。

本阶段在原工作台中增加参考经验召回、生产素材片段理解和画面草案。正式选片仍由用户采用，导出使用原有时间轴和FFmpeg。

## 使用

1. 在“视频创作”中新建项目，粘贴文案或选择定稿。
2. 点击“生成画面方案”，填写可选的画面要求，选择本次生产素材范围，提交。
3. 等待后台理解尚未分析的素材并规划画面。刷新页面后，任务和结果仍可恢复。
4. 在画面方案中选择推荐或备选，播放实际建议区间。“查看参考”可播放来源视频并查看借鉴方法。
5. 点击“采用方案”填充空位，再用现有工作台调整入出点、预览和导出。已有选片作为固定条件保留。

生产素材库也支持勾选“分析所选”，提前建立可检索片段。单次最多选择20条，画面规划支持不超过3分钟、40段的文案；更长项目仍可以手动剪辑。原始视频文件不修改。

在生产素材库点击“已分析”筛选，再点卡片上的“查看片段”，可查看每段的时间、表达用途和使用建议，点击片段播放对应区间。“完整视频”切回自由播放，“素材信息”中保留编辑和重新关联。结果直接读取已保存的分析，无需重新提交。

音画学习、独立视觉理解、Raw片段分析及下游匹配统一提炼正向的表达用途、迁移方法和剪辑建议。不提取适用边界、适用条件、局限、不确定性、风险提示或质量问题等防御性说明，也不写入其他字段。历史记录通过一次性迁移实际删除这些旧字段，读取和下游传递不再执行动态过滤；素材建议使用 `usage_suggestions`。提示版本分别为 `stage08.6`、`stage08.visual.4`、`production.visual.3` 与 `visual.plan.4`。

支持直接访问 `/production-assets?visual_status=done`，指定素材可加 `&asset_id=素材ID`。对应API为 `GET /api/production/assets?visual_status=done` 和 `GET /api/production/assets/{id}/clips`，后者包含片段和分析状态、时间信息。

全部流程也可通过HTTP API操作。可执行请求示例见[API调用清单](visual-planning-api.http)，真实试点脚本同样只使用HTTP API提交、查询、采用和导出，不依赖浏览器操作。

## 数据和版本

本次删除防御性知识字段：升级后首次打开数据库时执行一次性迁移，删除历史结果、原始结果副本和方案快照中的相关字段；之后直接读取已保存结果。迁移前备份保存在对应数据库目录下的 `migrations/delete_visual_commentary_v1/`。用户输入的需求、画面要求及项目选片不参与清理。提示词版本已更新，后续分析不再提取这类说明。

`data/production/production.db`增量新增以下表：`production_visual_runs`、`production_visual_clips`、`video_visual_plan_runs`、`video_visual_plan_events`。原有表和数据保留。生产素材帧与局部复核帧保存于`data/production/visual/`。

参考经验读取`data/reference_av.db`中的真实案例，引用绑定具体学习版本。已排除和来源失效的记录不参与召回；独立的画面推导与原视频真实音画案例保留不同来源类型。没有参考时可以按当前文案规划，不能伪造案例。

生产素材使用文件指纹绑定结果。源文件改变时，旧片段不再参加有效检索。建议入出点来自实际视频时间范围，入点附近、内部和出点附近还会补帧复核；这属于抽样复核，用户仍可通过连续预览调整边界。

“直接呈现”“行为支撑”“氛围补充”描述画面在创作中的用途。泛文案不要求画面字面复现每句话，用户未要求的同款、同人条件不自动成为硬约束。

草案和正式项目分开保存。采用使用项目版本检查与单事务提交；相同请求重放不重复写入。跨文案段落的同一画面以同源连续子槽位保存，保留共同画面项引用，不改变原始文案。

当相关片段短于原定画面时长时，可把同一画面需求细分为2至3个镜头，用多个真实片段共同承接。候选会先跨批次重排，再对整条时间轴搜索组合，优先覆盖表达，随后减少相邻重复和素材重复；不会通过循环、拉伸或越界延长片段。

采用、后续换片和裁剪修改、导出引用作为事件保存。事件用于核查实际使用，不自动训练模型，也不把没选中的候选判错。不会自动覆盖已有人工编辑。

## 失败和恢复

原工作台继续可用。单条素材分析失败可重新勾选提交，成功窗口会复用。规划失败或服务重启后，可在对应历史方案中重试；项目版本变化时需重新生成。

当前模型配置变化后重新发起任务。接口异常、格式错误或虚构ID会形成失败记录，不回退为伪造的语义推荐。部分素材失败时，方案记录失败范围并使用其余有效素材；实际缺失的核心画面留作待选。

## 本地验证与试点

工程测试使用临时数据库、实际编码的视频和明确的模型测试响应；测试响应只验证协议与保护机制，不作为真实业务匹配结果。

```powershell
python -m unittest -v tests.test_visual_planning tests.test_production_assets tests.test_production_folder_import tests.test_video_project_stage2 tests.test_video_project_stage3 tests.test_video_export tests.test_video_portrait tests.test_reference_av_stage08 tests.test_reference_av_visual tests.test_network_access
node --test tests/js/test_video_composition.js tests/js/test_lan_uuid.js
```

真实试点清单与结果在`data/visual-stage09-pilot/`，验证脚本为`scripts/validation/validate_visual_planning_live.py`。脚本只建立明确命名的试点项目，不能自动改动原项目。试点文案用于功能验证，未标为用户正式定稿。

同一篇文案分别生成按文案规划和参考经验规划的草案，使用相同素材范围与Raw语义索引。人工评价关注实际可用片段、换片和裁剪调整，以及整条视频是否更合理。成对草案存在不代表知识效果已经通过人工验收。

## 更新包

```powershell
python -m scripts.maintenance.package_visual_stage09
```

生成`archives/stage09_visual_planning.zip`，仅包含明确列出的增量源码、提示逻辑、文档和测试。先关闭旧服务，备份数据库，再解压覆盖项目根目录；正常运行`Start.cmd`，默认启动局域网环境。包内不包含数据库、API密钥、素材、模型和用户配置。

本机这次更新前的生产数据库备份位于`data/migrations/stage09_20261127/production.db`。恢复备份会回到更新前的数据状态；正常升级只做增量建表，无需恢复备份。
