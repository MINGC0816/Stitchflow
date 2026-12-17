# 阶段4交付

> 2026-12-03 状态说明：历史阶段记录。文中的逐句语义匹配、深度匹配和旧交互方案归入废案；仍在复用的学习、Embedding、素材、时间轴及导出能力以当前实现为准。当前正式入口见 [同店模板流程](CURRENT_TEMPLATE_FLOW.md)，替代关系与保留位置见 [废案索引](ARCHIVED_DESIGNS.md)。

日期2026-11-30。完成默认V2 Raw主链路、无参考单次理解、参考辅助两遍流程、质量观察、用途级证据、Raw用途/视觉双索引及独立检索。未开发文案单元规划或最终镜头编排。

## 文件范围

新增：

- app/production/production_raw_v2.py：入队快照、复用、完整分析、有效片段、双索引和Raw检索。
- app/production/production_content_v2.py：Query、质量、clips、用途证据及经验关联严格解析。
- app/shared/whole_video_v2.py：完整视觉调用、容量/关键帧/局部事实与联合复核。
- prompts/video_match_v2/raw_visual_query.md、raw_usage.md、raw_usage_direct.md：三份独立业务提示词。
- scripts/validation/validate_raw_v2.py：3条真实Raw的直接/参考模式对照；Future一次等待，无状态轮询。
- scripts/validation/validate_raw_reference_transfer_v2.py：以现有参考学习功能补充一个真实样本，验证实际经验命中和用途引用。
- tests/test_raw_analysis_v2.py：13项Raw测试，使用实际编码视频和明确协议fixture。
- docs/video_match_v2/stage04_contract.md、stage04_delivery.md：接口、真实结果、范围及交付。

修改：

- app/production/production_visual.py：默认V2，显式保留旧兼容分支、原入口/历史读取和任务Future。
- app/production/production_service.py：按实际分析版本展示状态，区分索引未就绪。
- app/production/production_api.py：参考开关、索引重试、帧读取、Raw检索及历史查询。
- app/shared/vector_index_v2.py：支持先准备generation、双方向事务切换和打分前白名单过滤，原默认行为保留。
- app/shared/visual_knowledge_migration.py：明确跳过V2 JSON，旧迁移仍处理旧记录，保护新字段。
- frontend/js/production.js、frontend/css/production.css：模式/重分析/索引重试、历史、画面和用途证据、质量观察、双方向检索；新增控件避免挤压。Raw任务不自动轮询。
- tests/test_visual_planning.py：旧版fixture显式指定production.contents.1，保留旧断言；默认V2由新增测试独立覆盖。

## 工程验证

- 修改前：production_assets、production_folder_import、visual_knowledge共16项通过。
- 最终A组：Raw/向量/参考检索/素材/旧知识共42项通过（22.049秒）。
- 最终B组：旧视觉规划/旧文案匹配17项通过（13.033秒）；Python合计59项，含13项新增Raw测试。
- Node 12项通过，production.js语法检查通过。
- 覆盖无参考与空库、无经验不强制引用、真实Query关联、首遍复用、证据去重/非法ID、不同区间不union、空用途/空片段、源/模型变化、两个active原子保留、索引独立重试无视觉调用、白名单、历史和V2字段重启保护。

页面曾在隔离测试库检查模式开关、片段/证据及两方向查询，随后按用户要求停止computer-use，后续全部改为命令行/HTTP验证。最后的控件换行与历史源变化展示通过源码/语法与HTTP检查，未再执行浏览器图形检查。测试页面为明确的合成fixture，不能当真实模型验收。临时UI服务已关闭。

## 真实素材对照

独立目录 `data/video-match-v2-stage04-pilot-20261130/`，复制源库/选定媒体，原业务库不用于写入试点。chat为实际gpt-6.1-sol，Embedding为本地Qwen3-Embedding-0.6B。原始API响应、完整结构化结果、图片和日志留在该受控目录，不入包。

同一输入的直接/参考两组共六组均done、双索引ready：

| Raw ID | 内容/时长 | 直接模式 clips/用途/质量 | 参考流程 clips/用途/质量 |
|---|---|---|---|
| 71c06d95995b44e9b98f95bc424c5c75 | 桌面扫动、设备陈设，967ms | 1 / 1 / 1 | 2 / 2 / 2 |
| d9a4fbe5b1ea4600b6cef2b9ed7a0a2e | 毛衣、长裤、毛领外套的组合与细节，43187ms | 6 / 7 / 2 | 10 / 12 / 8 |
| 1758efbbc5344e2c944d4d7d714a0aec | 包装袋书写、收笔、转向中断及地面包裹，8303ms旧probe值 | 2 / 2 / 2 | 2 / 3 / 4 |

直接模式每条仅1次完整视觉调用；有参考流程每条首遍Query+第二遍正式，共2次视觉调用，另有实际参考向量召回/文本筛选。图片分别2/45/10张，全部在一次完整请求容量内，无旧10秒窗口或片段refine。两模式复用相同实际预处理manifest与图片清单。详细analysis_id及哈希在stage04-summary.json，完整结果为raw-result-{analysis_id}.json。

人工对照有序源帧：商品款式/领口袖口/绒感/内里等与图片相符；包装袋素材6003～7037ms快速转向/模糊范围未被机械并入前后操作片段；同时保留普通构图和轻微晃动的潜在用途。没有笑场样本，使用真实动作转移中断样本覆盖该类场景。桌面短片被保留为设备陈设/工作环境的潜在视觉用途，不声称展示了扫码操作。单帧或34ms片段仅作初步视觉记录，后续候选阶段仍需检查连续性和时长。未以clip数量或JSON丰富度判断效果更好。

起初参考库只有门前持衣等待的1条案例，与三条Raw均不适合迁移，实际筛选为空，正式用途没有伪造经验引用。为验证真正命中分支，在同一隔离试点使用现有阶段2功能学习参考 `wechat-14967448227001928069`：

- 参考预处理 `c9af3e12b4204054ba8e02dc37da8735`，学习 `a08d0e35ddc14fe5a000f4c64f153b9d`，形成4条实际案例。
- 对同一商品Raw重新检索，首遍Query复用自 `afe9c30393a14f6f95255910a8e847d9`。
- 新Raw分析 `cf41a27b45f44d578b7f8e8756efafac`：命中1条完整经验，2项用途实际引用；8个clips，7条质量观察，双索引ready。
- 命中经验 `a08d0e35ddc14fe5a000f4c64f153b9d:C4` 为上衣/下装组合、调整和替换的展示关系；Raw中的三件商品相邻摆放及重新调整可作局部迁移，未把站立试穿或顾客心理归给桌面细节。
- 原有直接模式为同源对照，不宣称经验让所有用途都更好；适用条件和实际证据保留。

补充结果索引 `stage04-transfer-summary.json`。最后独立重建向量验证 `stage04-final-index-validation.json`：3素材当前12个clips、17个用途Document、12个视觉Document，双方向实际检索成功；新增视觉调用记录数为0，证明仅索引重试。该补充参考仅为真实试点输入，未新增另一套参考学习功能。

## 交付与下一步

增量包 `archives/video_match_v2_stage04_incremental.zip`；文件/包SHA256清单 `archives/video_match_v2_stage04_manifest.json`。按本阶段开始前文件哈希核对，根目录直接是app/frontend/prompts/tests/scripts/docs，不包含.env、数据库、data、原视频、图片、原始模型响应、日志、模型权重、缓存或历史ZIP。

源视频、旧历史、人工编辑和chat/Embedding配置未覆盖。原服务重启后加载新默认V2逻辑；旧版分析作为历史继续读取。下一阶段使用stage04_contract.md中的有效clip、用途/视觉Document及Raw向量检索接口，实现文案理解和双方向召回。
