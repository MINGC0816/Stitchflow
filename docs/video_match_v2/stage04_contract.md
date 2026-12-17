# 阶段4合同：Raw完整理解、质量观察、用途与双索引

> 2026-12-03 状态说明：历史阶段记录。文中的逐句语义匹配、深度匹配和旧交互方案归入废案；仍在复用的学习、Embedding、素材、时间轴及导出能力以当前实现为准。当前正式入口见 [同店模板流程](CURRENT_TEMPLATE_FLOW.md)，替代关系与保留位置见 [废案索引](ARCHIVED_DESIGNS.md)。

日期：2026-11-30。版本 `v2.0.raw`。依赖阶段1真实帧、阶段3Embedding/参考检索。本阶段不生成文案生产方案、最终镜头或项目采用操作。

## 主入口与兼容

现有 `ProductionVisual` 默认active_version改为V2，enqueue/execute/clips/asset_result通过 `production_raw_v2.RawAnalysisV2` 执行。旧10秒/12秒窗口、按24条经验推断、强制经验引用、逐片段refine仅保留在显式 `default_version='production.contents.1'` 的兼容分支；新API没有默认回到旧逻辑的行为。

```http
POST /api/production/visual-runs
Content-Type: application/json

{"asset_ids":["已有素材ID"],"force":false,"use_references":true,
 "enabled_indexes":["raw_usage","raw_visual"]}
```

最多20条，force/use_references必须是布尔；返回202及逐素材analysis_id/error。索引方向默认都启用，API允许用户显式只启用一种，不能全部禁用。chat未配置则明确失败；参考库为空不报“先学习参考”。参考可用而Embedding/参考索引失败时任务失败，用户可以显式关闭参考另建直接模式，系统不静默替代经验。

```text
GET  /api/production/visual-runs/{analysis_id}
POST /api/production/visual-runs/{analysis_id}/retry-index
GET  /api/production/visual-runs/{analysis_id}/frames/{F000001}
GET  /api/production/assets/{asset_id}/clips
GET  /api/production/assets/{asset_id}/clips?analysis_id={历史analysis_id}
POST /api/production/raw-search
```

原路由、同源/JSON检查和媒体Range继续使用。图片ID必须属于该分析关联的真实预处理清单，模型不能提供文件路径。历史读取显式标historical，验证素材关联；旧版字段只读取，不伪装成V2。

## 输入快照、复用与状态

输入包含源SHA256、模型配置、三份提示词哈希、预处理参数、是否用参考、参考文档快照/Embedding空间标识及启用索引方向。处理中同源同配置复用；force=false仅复用依赖一致的已完成结果，失败/中断可恢复同一run。新增参考只影响下一次显式请求，不自动全量重分析旧Raw。

显式重新分析可复用相同源/模型/首遍提示/采样的预处理和已完成Query。每个复用的manifest、源哈希、run_id和全部图片哈希都再次核验；缺失或变化不复用。预处理run_id可能来自前一个分析，clip中preprocess_id单独标识；不能只比较F000001。直接模式可复用真实帧，但不把此前Query/参考提示当成其输入。

```text
queued → running → index_pending → done
             ↘ failed
                       ↘ index_failed
服务重启：未结束的queued/running/index_pending → interrupted
```

failed表示视觉/来源/检索错误；index_failed表示正式结构化结果已保存但向量未就绪。retry-index只验证原视频与帧快照、重建索引，不调用视觉模型。Embedding模型变化也走此路径，不迫使旧Raw视觉重分析。任务可通过内部Future一次等待完成，验证脚本没有状态轮询。

## 理解流程与容量

1. 使用 `video_evidence_v2.preprocess` 解码完整Raw（不补ASR），保留真实PTS、首尾/突变前后和1000ms基础帧。
2. 参考关闭或有效参考文档为空：一次正式视觉调用，独立生成质量观察和clips，actual_mode=direct。
3. 有参考库：首遍 `raw_visual_query.md` 输出有范围的Query及质量观察，程序换算真实范围并持久化；调用阶段3search_reference_experiences保留Query→候选→筛选结果；第二遍 `raw_usage.md` 联合完整图片、首遍结果与完整经验。无可迁移命中时记录references_no_matches，不声称使用了经验。
4. `raw_usage_direct.md` 与有参考正式输出使用同一JSON合同；不进行逐片段额外refine，不由程序猜用途。

新共享 `whole_video_v2.call_complete` 优先一次完整输入，按完整HTTP body检测12MB/150张；超限先压缩512px JPEG80，再调整普通过程帧到2000/4000ms。首尾、突变前后、Query及质量边界保留。仍超限按连续重叠批记录可观察事实（每图覆盖一次），最终以全文输入关系/全部局部事实/关键图联合复核；最多50批，最终无法可靠覆盖则incomplete/failed，不发布有效分析。记录实际图列表、压缩、间隔、批次及全部调用元信息。使用已在阶段2/本次真实接口验证的high，不静默改low。

## 正式数据

`production_visual_runs`、`production_visual_clips` 复用旧表，按version/schema_version区分，INSERT列名显式写出。V2 body顶层有version，旧清理迁移跳过V2记录，不删质量/适用信息；没有重置真实迁移标记。

```text
body.version / input / input_key
body.preprocess {directory,run_id,manifest_hash,image_hashes}
body.actual_mode
body.query_step {result:{queries,quality_observations},sampling,calls}
body.reference_result {matches,experiences,retrieval_trace}
body.initial_quality_observations
body.formal_result {clips,quality_observations}
body.clips / quality_observations / sampling / calls
body.index_status / index_generations / index_model / index_builds
```

clip字段：

```json
{"clip_id":"C1","asset_id":"素材ID","analysis_id":"分析ID",
 "schema_version":"v2.0.raw","preprocess_id":"真实预处理run_id",
 "start_frame_id":"F000001","end_frame_id":"F000005",
 "start_ms":0,"end_ms":4034,"start_frame_index":0,"end_frame_index":120,
 "start_ms_exact":"0","end_ms_exact":"12100/3","precision_limited":true,
 "source_duration_ms":5000,"boundary_state":"initial_real_frame_range",
 "visual_content":"实际可见人物/对象/动作及服装特征",
 "suitable_contents":[{"use_id":"U1","id":"U1","content":"明确用途",
  "experience_ids":[],"evidence_frame_ids":["F000001","F000005"]}]}
```

示例仅说明字段，不是验收输出。时间按阶段1 [start_ms,end_ms) 规则，以end_frame_id后的真实解码帧为排他终点；末帧用已验证流末端，不能把末帧PTS直接作为结束或加虚构1ms。整数ms向外取整时保留精确分数及精度标记。source_duration_ms来自真实帧manifest；下游使用该已验证末端，不能用旧probe四舍五入时长否定最后1ms的实际帧区间。

每项用途的证据独立验证且处于clip范围内；经验必须来自本次实际筛选并与某个关联Query的证据范围相交。无引用合法。相同范围/描述内相同用途只去重并合并合法证据，不跨不同范围自动union；不同范围保持独立clip。suitable_contents=[]与clips=[]均为有效成功结果，最新有效空结果不会误显示旧片段。

质量观察为真实帧起止、换算区间与description，没有全素材评分；首遍与正式观察分开保存。轻微晃动、普通构图、笑或看镜头不被程序永久判坏，是否保留由完整视觉分析决定。单帧区间可保存，不承诺连续动作或可满足最终镜头时长；后续候选阶段还要复核。

## 双索引与有效读取

```python
production.visual.clips(asset_ids)    # 仅ready、源SHA匹配、V2已发布有效分析
production.visual.v2.documents('raw_usage')
production.visual.v2.documents('raw_visual')
production.visual.v2.search(queries, kind='raw_usage', asset_ids=white_list, limit=30)
```

- raw_usage：每项content一个Document，ID `analysis_id:clip_id:use_id`。
- raw_visual：每片段visual_content一个Document，ID `analysis_id:clip_id`，包括空用途但有视觉价值的clip。
- metadata保留素材、分析/预处理版本、源指纹、真实范围、用途证据和质量观察，source_run_id指向原分析；只对指定content或visual_content向量化。

正式结果及片段行事务保存后，先以activate=false完整构建两种generation；两种都ready、空间/非空维度一致并复核源快照后，同事务activate_bundle切换两条active，再标记分析done。某一种失败保留两个旧active，run停在index_failed，不把未索引新片段当完成。显式禁用一方向仍清除该素材在该方向的旧文档，其他素材的有效文档保留。最新成功空clip会从双索引移除该素材旧记录。

检索先核对全局有效文档/模型/版本与索引快照，再在实际打分矩阵中按asset_ids白名单筛选后取topK；不先取全局topK再过滤。源丢失或指纹变化不返回旧片段，索引与当前业务不一致时显示待更新。非空Embedding异常与有效空库结果明确区分。

```http
POST /api/production/raw-search
Content-Type: application/json

{"queries":["检查衣服细节"],"kind":"raw_visual","asset_ids":["素材ID"],"limit":30}
```

返回results数组，每个Query一组 `{document_id,score,metadata}`。这是独立Raw向量检索，不是文案全局编排。文案双方向召回由阶段5接入本合同。

## 页面与验证

原素材库新增参考开关、明确重新分析、仅重试索引、历史版本、客观画面、用途级帧链接、质量范围和“搜索画面/用途”。Raw分析与新检索入口不自动轮询，提交后手动读取最终结果。旧文案选片入口在本阶段保留，阶段5再替换其主链路。

命令行：

```powershell
python -B -m unittest -v tests.test_raw_analysis_v2 tests.test_vector_index_v2 tests.test_reference_retrieval_v2
python -B -m unittest -v tests.test_production_assets tests.test_production_folder_import tests.test_visual_knowledge tests.test_visual_planning tests.test_content_matching
node --check frontend/js/production.js
node --test tests/js/test_video_composition.js tests/js/test_lan_uuid.js
python -B -m scripts.validation.validate_raw_v2 --data-dir data/video-match-v2-stage04-pilot-20261130
```

旧视觉规划/文案匹配测试fixture显式指定旧版本，原兼容断言保留；新增Raw测试使用默认V2，不能靠测试模型名称触发旧分支。真实模型、接口、素材与调用记录见stage04_delivery.md。原始响应和私人素材只在本地受控目录，不入包。
