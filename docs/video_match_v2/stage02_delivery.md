# 阶段2交付

> 2026-12-03 状态说明：历史阶段记录。文中的逐句语义匹配、深度匹配和旧交互方案归入废案；仍在复用的学习、Embedding、素材、时间轴及导出能力以当前实现为准。当前正式入口见 [同店模板流程](CURRENT_TEMPLATE_FLOW.md)，替代关系与保留位置见 [废案索引](ARCHIVED_DESIGNS.md)。

本阶段实现完整参考学习、三类结构化结果、案例查看/修订/排除及失败恢复；未开始向量索引、Raw推断或生产匹配。

修改范围：

| 文件 | 原因 |
|---|---|
| app/reference_av/reference_experiences_v2.py（新增） | 完整视频输入、容量处理、严格解析、有效案例读取 |
| prompts/video_match_v2/reference.md（新增） | V2独立运行时提示词 |
| app/reference_av/reference_av_service.py | V2学习分支、来源/模型快照、恢复任务 |
| app/reference_av/reference_av_store.py | 独立结果表、事务发布、原始/修订分离和版本锁 |
| app/reference_av/reference_av_api.py | 保留原学习路由，新增V2恢复路由 |
| app/shared/visual_model.py | V2完整HTTP容量、图片/请求追溯、原始响应及缓存 |
| app/shared/llm_settings.py | 返回完整API envelope的可选参数，旧默认不变；否则无法核查截断/用量 |
| frontend/js/reference_av.js | 开启V2学习、三类结果、条件/组合证据/修订与重试 |
| tests/test_reference_experiences_v2.py（新增） | V2协议、真实编码输入、容量/异常/恢复、持久化及HTTP测试 |
| tests/test_video_evidence_v2.py | 阶段1占位断言更新为现在实际的“未配置模型服务”分支，不移除其保护测试 |
| scripts/validation/validate_reference_v2.py（新增） | 可复现的真实配置、复制库/媒体试点 |
| docs/video_match_v2/stage02_contract.md（新增） | 本阶段与阶段3接口合同、真实验证证据和边界 |
| docs/video_match_v2/stage02_delivery.md（新增） | 本清单 |

验证：阶段2基线34项通过；加入V2及阶段1回归组合60项通过；最后针对V2新增HTTP与LLM的18项检查通过。Node 12项通过，reference_av.js语法检查通过。测试过程中修复了一个测试DB连接未关闭导致Windows临时目录清理失败的问题，最终检查不忽略该错误。

真实最终试点使用现有gpt-6.1-sol配置，high图片验证和14图全文联合均成功；3段分析、1个组合案例及整体分析持久化完成。完整标识、请求用量和本地结果路径见stage02_contract.md。没有模型或媒体阻塞；浏览器点击验收未执行。

原collections/reference_av/production/content_workbench四个业务数据库文件SHA256与本聊天开工核验一致。业务原文、已有学习、人工编辑、项目与配置未覆盖。仅在独立试点目录生成派生数据及复制库。

增量ZIP：`archives/video_match_v2_stage02_incremental.zip`；文件SHA256与包校验值：`archives/video_match_v2_stage02_manifest.json`。根目录直接为app/frontend/prompts/tests/scripts/docs，只包含本阶段文件，不包括.env、任何数据库、data、素材、原始响应、日志、缓存或先前ZIP。使用阶段2开始时文件哈希核对范围，保留工作区原有未提交改动。

本阶段无需新增第三方依赖，图片压缩使用已有Pillow。下一阶段为Embedding及参考检索，依赖effective_cases入口，不能将旧案例或失败结果当成V2索引输入。
