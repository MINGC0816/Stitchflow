# 阶段2：完整参考视频学习合同

> 2026-12-03 状态说明：历史阶段记录。文中的逐句语义匹配、深度匹配和旧交互方案归入废案；仍在复用的学习、Embedding、素材、时间轴及导出能力以当前实现为准。当前正式入口见 [同店模板流程](CURRENT_TEMPLATE_FLOW.md)，替代关系与保留位置见 [废案索引](ARCHIVED_DESIGNS.md)。

版本 `v2.0.reference`，依赖 `stage01_contract.md` 的 `v2.0.preprocess`。本阶段只做参考学习、查看和修订；未接Embedding、Raw分析或最终匹配。

## 调用与结果

沿用 `POST /api/reference-av/runs/{run_id}/learning`，空JSON即可。V2预处理自动走 `reference_experiences_v2.py`；旧预处理继续原学习链路。要求当前有效V2预处理和完整有效的已有逐段ASR，不发起转写。

- 返回202：`{learning_id,preprocess_id,reused}`。同一预处理运行中的任务复用。
- `GET /api/reference-av/runs/{run_id}/learning` 返回历史与最新任务。
- `GET /api/reference-av/runs/{run_id}/learning/{learning_id}` 返回任务详情。
- `POST /api/reference-av/runs/{run_id}/learning/{learning_id}/retry` 恢复失败/中断V2任务；全部输入与配置必须完全一致，已通过结构校验的完成调用按请求SHA256复用，失败/非法响应重新调用。
- `POST /api/reference-av/runs/{run_id}/learning/{learning_id}/case/{case_id}` 修订案例。提交 `expected_revision` 和修改字段，字段允许 `visual_content/expression_intent/matching_reason/reusable_experience/applicability/visual_usage/review_status`。空applicability合法。状态为candidate、verified、rejected、withdrawn；修改ID、证据、原文或时间不被接受。版本冲突返回明确错误，避免覆盖其他编辑。

V2任务通过 `prompt_version=v2.0.reference` 区分。详情中：

```text
result.version
result.segment_analyses[]  # 每个原ASR段恰好一次；意图/画面/关系/用法
result.cases[]             # 程序生成case_id、原始/有效原文、有序证据、适用限制及审核状态
result.overall_analysis    # 全篇意图、策略、组织、节奏及可迁移推断
result.evidence_manifest[] # 本次实际输入图片的身份、真实PTS/时间等
result.sampling            # 原/实际帧数、压缩、采样间隔、关键帧、分批及覆盖范围
result.calls[]             # 完整HTTP body字节数/哈希、图片哈希清单、耗时、用量、detail、提示词哈希等
result.source_snapshot    # 参考ID、预处理ID、源文件/ASR哈希
result.detail_validation  # high实际图片探测结果
result.model / result.prompt_sha256
original_result           # 原始结构化结果，人工修订不改写
model / input / revision  # 运行配置、排队时输入快照及乐观锁版本
```

案例 `segment_ids/frame_ids/frame_groups` 使用真实输入ID。允许提前、延续、跨段及组合，不要求案例证据落在ASR段时间内。多帧必须有有序组合组，组内顺序、组并集和frame_ids一致；单帧可为空组。不强制案例数量，空cases表示有效空结果，failed表示调用或校验失败。未知/重复引用、漏ASR、非法组合、截断响应、非有限数字、重复JSON字段、未知结构字段均失败。

实际模型请求提供数据库保存的**完整原始ASR全文**、全文修正（如有）、全部原段与原/有效逐段文本、真实时间/帧关联、按时序真实图片。全文修正不擅自分配到逐段时间。相同实际帧在一次请求内只发一次，图片旁带frame_id/frame_index/PTS/time_base/timestamp_ms。提示词独立保存在 `prompts/video_match_v2/reference.md`，不引用旧KNOWLEDGE_STYLE。

## 容量与运行记录

优先全文+全视频一次联合调用。先用1张实际图片做high小请求验证，不支持时失败并显示错误，不静默改low。high验证通过才发完整任务。

按**完整实际HTTP JSON**（model/messages/temperature/max_tokens/response_format及base64）检测12,000,000字节和150张。超限先压缩至512px/JPEG80并保留原图，再将普通过程采样间隔调整到2000/4000ms；视频首尾、采样区间/突变前后、ASR边界帧优先保留。实际保留列表明确记录，不静默截尾。

仍超限则连续局部批次（最多140张，容量不足再缩小），相邻批次重叠2张，每批带全文和全局帧关系；先要求覆盖本批全部图片的可观察事实，再提供完整全文、全部局部事实和关键图联合分析。超过50批、局部覆盖缺失或最终联合关键证据无法放入容量时，任务failed并给出incomplete原因，不发布有效案例。容量极大的视频需要显式调整输入；不承诺任意长度都可成功。

原始API完整响应、解析结果和调用元信息只保存在受控本地 `data/reference_av/{run_id}/v2.0.preprocess/calls/{learning_id}/`，文件名用请求哈希前32位，缓存复用另核验完整SHA256。该内容不入增量包，不打印密钥/base64。LLMSettings仅增加可选return_envelope，旧默认行为保持；V2检查finish_reason=stop和JSON完整性，保留真实用量。Windows较长路径的问题已缩短文件名处理，试点失败记录保留。

## 持久化与下一阶段读取

新增独立表：

```sql
av_learning_v2_results(
  learning_id TEXT PRIMARY KEY REFERENCES av_learning_runs(learning_id),
  body TEXT NOT NULL, original_body TEXT NOT NULL,
  model_json TEXT NOT NULL, input_json TEXT NOT NULL,
  revision INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
)
```

排队时事务保存任务和输入。发布前复核媒体SHA256/文件位置/转写、manifest、全部输入JPEG哈希、模型配置、提示词哈希，变化不发布done。三类结果与任务done同事务保存，旧结果和编辑不覆盖。V2表不在旧清理迁移目标中；重启读取保留applicability等字段。

阶段3读取唯一入口：

```python
from app.reference_av.reference_experiences_v2 import effective_cases
cases = effective_cases(reference_service)
```

只取done、版本为V2、源与ASR未变、manifest/图片未变、模型配置匹配的每个视频最新成功学习；新学习失败不替换上一有效结果。输出完整案例、`global_id=learning_id:case_id`、video_id/preprocess_id/version。rejected/withdrawn不输出；candidate保留AI候选标记，verified为人工确认。最新成功结果案例全部排除时不复活更老版本。这里不创建索引、不生成向量，阶段3另实现检索。

## 验证

基线34项通过（stage07、stage08、visual、visual_knowledge）。修改后60项组合测试通过；最终新增HTTP用例后再执行V2与LLM针对性检查，结果见stage02_delivery.md。

```powershell
python -B -m unittest -v tests.test_reference_experiences_v2 tests.test_video_evidence_v2 tests.test_reference_av_stage07 tests.test_reference_av_stage08 tests.test_reference_av_visual tests.test_visual_knowledge tests.test_llm_stream
node --check frontend/js/reference_av.js
node --test tests/js/test_video_composition.js tests/js/test_lan_uuid.js
python -B -m scripts.validation.validate_reference_v2 --video-id wechat-14821228931253344281 --output-dir data/<新的试点目录>
```

测试覆盖全文与原段差异、提前/延续、组合/空案例、字段与ID错误、全ASR覆盖、截断与完整body容量、压缩/增间隔、局部覆盖和最终联合、容量不可满足时失败、模型/图片变化、失败恢复缓存、修订版本冲突、原始结果保护、重启、有效语料筛选，以及真实HTTP详情/修订/重试。协议容量压力使用合成帧身份和真实编码JPEG，是工程测试，不冒充真实长视频模型验收。

真实已转写女装参考试点：`wechat-14821228931253344281`，7034ms、14张、3段。预处理 `db97d0e6149e484b9e6c003c3349cad9`，学习 `638e53f67e95430ba9573da0341bbda9`，实际模型 `gpt-6.1-sol`。high探测：118367字节、5766ms、665 tokens；完整联合：1757767字节、41140ms、9899 tokens。成功返回3段分析、1个跨3段/3组证据的组合案例和整体分析。查看了全部14张有序证据及原文/模型结果，案例对应门前持衣与托盘持续站立的等待情境，包含必要限制，未将单帧当成完整持续过程。

最终试点索引：`data/video-match-v2-stage02-final-20261128/pilot-summary.json`，完整结构化结果为同目录learning-result.json，原始响应位于其中参考预处理版本的calls目录。试点复制业务DB/媒体到新目录，不修改原库；这些私人数据不入包。较早试点完整原文未单独提供、以及一个长路径失败试点均保留记录，不作为最终验收结果。

旧页面/任务状态/新结果由真实HTTP测试覆盖，前端JS语法检查通过；本轮未进行浏览器实际点击验收。现有运行中的服务需按原方式重启后加载新代码，不自动中断用户服务。下一阶段仍只使用本合同的有效案例入口。
