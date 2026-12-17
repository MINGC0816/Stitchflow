# 阶段3交付

> 2026-12-03 状态说明：历史阶段记录。文中的逐句语义匹配、深度匹配和旧交互方案归入废案；仍在复用的学习、Embedding、素材、时间轴及导出能力以当前实现为准。当前正式入口见 [同店模板流程](CURRENT_TEMPLATE_FLOW.md)，替代关系与保留位置见 [废案索引](ARCHIVED_DESIGNS.md)。

按用户指定完成官方Qwen3-Embedding-0.6B本地GPU部署、独立配置、SQLite/NumPy三类向量接口、参考视觉增量索引、真实召回和文本筛选。阶段3工程与真实试点通过；没有开始Raw用途分析或生产匹配。

新增：

- app/shared/embedding_v2.py：独立配置、真实Embedding客户端与规范化验证。
- app/shared/vector_index_v2.py：generation事务切换、复用、失效校验与余弦检索。
- app/reference_av/reference_retrieval_v2.py：参考索引、Query关联、候选筛选、公平去重和任务记录。
- prompts/video_match_v2/reference_filter.md：候选筛选提示词。
- scripts/maintenance/qwen_embedding_server.py、start_qwen_embedding.ps1、download_qwen_embedding.py：本地部署/下载/启动。
- scripts/validation/validate_reference_retrieval_v2.py：真实Embedding和筛选试点复现。
- requirements/embedding-v2.txt：隔离环境依赖版本。
- tests/test_vector_index_v2.py、tests/test_reference_retrieval_v2.py：13项新增测试。
- docs/video_match_v2/stage03_contract.md、stage03_delivery.md：接口与交付说明。

修改：

- app/server.py：复用原服务装配、一次启动恢复和关闭向量任务。
- app/reference_av/reference_av_service.py：V2学习完成和案例编辑后排队更新索引，仅重嵌入变化文本。
- app/reference_av/reference_av_api.py：新增独立Embedding配置、索引和检索HTTP接口。
- frontend/js/ui-common.js：在原设置入口增加独立Embedding表单。
- frontend/js/reference_av.js、frontend/pages/reference_av.html：参考索引操作和手动最终结果读取，无新增自动轮询。
- Start.cmd：已部署环境存在时顺带启动本地Qwen服务。

验证：基线18项、新增13项、相关回归61项、Node 12项通过；两个JS语法检查通过。真实Qwen单条/批量1024维；参考索引首次生成1条、重建复用1条；3条人工对照真实Raw的Query完成向量召回与真实文本模型筛选，均无可迁移经验；同源正对照保留1条。具体ID/文件和限制见stage03_contract.md。

模型权重/独立环境留在本机models/deps，未打包。当前新增独立Embedding配置显式指向127.0.0.1:8791，聊天及ASR配置未覆盖。试点用复制的阶段2数据目录运行，不写原业务数据。浏览器实际点击验收未执行。

增量包 `archives/video_match_v2_stage03_incremental.zip`，文件/包SHA256清单 `archives/video_match_v2_stage03_manifest.json`。根目录为app/frontend/prompts/tests/scripts/docs/requirements及Start.cmd。排除.env、数据库、data、模型、依赖环境、派生图片、原始响应、日志、缓存和历史ZIP。按阶段3开工文件哈希快照核对范围，保留已有未提交改动。

下一阶段为Raw完整理解、用途及双索引接入，使用已完成的本地向量服务。
