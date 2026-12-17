# 阶段1交付清单

> 2026-12-03 状态说明：历史阶段记录。文中的逐句语义匹配、深度匹配和旧交互方案归入废案；仍在复用的学习、Embedding、素材、时间轴及导出能力以当前实现为准。当前正式入口见 [同店模板流程](CURRENT_TEMPLATE_FLOW.md)，替代关系与保留位置见 [废案索引](ARCHIVED_DESIGNS.md)。

本轮修改6个已有文件、新增2个源码/测试文件及3个说明文件。工作区其他未提交改动属于开工前现状，未纳入包内。

| 文件 | 原因 |
|---|---|
| app/shared/video_evidence_v2.py | 统一精确PTS、采样、manifest、排他边界与受控图片入口 |
| app/reference_av/reference_av_media.py | 复用实际解码序号抽图，增加512/768与目录/ID检查 |
| app/reference_av/reference_av_alignment.py | V2严格ASR范围，保留旧版默认容差 |
| app/reference_av/reference_av_service.py | 接入V2、源快照保护及旧模型链路隔离 |
| app/reference_av/reference_av_store.py | 新增V2清单表与原事务发布/历史读取 |
| app/reference_av/reference_av_api.py | 新请求默认V2，保持旧路由和安全检查 |
| frontend/js/reference_av.js | 明确V2采样参数，暂时禁用旧学习入口 |
| tests/test_video_evidence_v2.py | 新增9项真实媒体和协议/故障分支验证 |
| docs/video_match_v2/stage00_audit.md | 精简依赖核验与旧链路差异 |
| docs/video_match_v2/stage01_contract.md | API、持久化、采样、测试及下一阶段合同 |
| docs/video_match_v2/stage01_delivery.md | 本清单 |

核对本轮开工哈希快照，除上表6个已有文件外没有其他已有源码发生变化。4个真实业务数据库（collections、reference_av、production、content_workbench）处理前后文件SHA256均一致。

增量包位于 `archives/video_match_v2_stage01_incremental.zip`，根目录直接为app/frontend/tests/docs；SHA256清单与包校验值为同目录 `video_match_v2_stage01_manifest.json`。不包含.env、数据库、素材、派生图、私人原文、模型响应、日志或缓存。

结果：阶段1工程、真实媒体及HTTP验证通过；浏览器点击验收未执行。真实模型能力留给阶段2，Embedding留给阶段3。本轮未启动后续阶段。
