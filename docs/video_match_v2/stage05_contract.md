# 阶段5合同：文案理解、双方向召回、统一候选

> 2026-12-03 状态说明：历史阶段记录。文中的逐句语义匹配、深度匹配和旧交互方案归入废案；仍在复用的学习、Embedding、素材、时间轴及导出能力以当前实现为准。当前正式入口见 [同店模板流程](CURRENT_TEMPLATE_FLOW.md)，替代关系与保留位置见 [废案索引](ARCHIVED_DESIGNS.md)。

版本 `v2.0.retrieval`，日期2026-11-30。依赖stage04_contract.md。候选尚未经过真实视觉可用性核验，不包含usable_ranges、key_ranges、shot或裁剪结果。

## 共用服务

```python
from app.production.production_retrieval_v2 import ProductionRetrievalV2
service = ProductionRetrievalV2(production.visual, llm)
result = service.retrieve_candidates(
    script, brief, asset_ids=None, retrieval_mode='dual', project_snapshot=None,
    explicit_constraints=[], model=None, directory=None, checkpoint=None)
```

生产库文案搜索调用同一服务。阶段7的规划入口应直接复用此服务，不重新实现文本扫描。旧VisualPlanning.execute本阶段保留原版本；旧search_contents仅用于显式旧版兼容，V2不调用它，不拼接KNOWLEDGE_STYLE。

asset_ids为唯一ID列表，None表示所有有效素材，服务层的[]表示明确空范围。HTTP提交层保持原合同，传asset_ids时必须非空。retrieval_mode只有usage_only、dual，默认dual；请求的有效素材未启用相应索引方向时明确报错，不静默改成另一种模式。brief保持完整用户要求；explicit_constraints为独立的最多20条非空限制，不从商品名称推断同款。

project_snapshot格式：

```json
{"script":"与script完全相同的原文", "duration_ms":12345,
 "segments":[{"id":"实际原段ID","text":"原段原文","duration_ms":12345}]}
```

必须完整按顺序拼回原文、原段ID唯一、存储时长为正整数；可带start_ms/end_ms但须与累计存储时长一致。合并原段后仍使用实际存储时长，不重估旧项目。没有快照时使用现有split_text保留所有字符，按完整有效字符累计比例及V2视频4字符/秒计算预计时间，标点/空白不计有效字符。只影响本次V2视频检索，不更改创作模块4.5字符/秒。

## 原文单元

script_units.md输入完整原文、用户要求、独立限制、原段/字符与预计时间锚点、项目时长和有效素材范围。模型只合并相邻原段，输出expression_intent、开放visual_requirement及两方向Query，程序严格核对全部原段按顺序恰好覆盖一次；全篇无法组织有效单元失败，某单元无需检索合法。

```text
unit_id / id                       U1（兼容现有UI的id别名）
first_segment_id / last_segment_id / segment_ids
original_text                     原文切片，含空白、标点和否定转折
start_char / end_char              Python Unicode字符索引，[start,end)
estimated_start_ms / estimated_end_ms
expression_intent / intent        同义兼容字段，不改原文
visual_requirement                开放表达要求，不规定镜头
usage_queries                     0～4条非空文本，同方向不得重复
visual_queries                    0～3条非空文本，同方向不得重复
candidates                        本单元初筛后候选
```

文案理解缓存按完整输入/原段/用户限制/可用范围/模型快照/提示词哈希定位，与召回模式及索引generation分离。同一文案和范围的usage_only/dual复用相同单元与Query；索引改变不必重新理解原文。每个任务仍有自己的步骤文件和真实响应副本。模型/提示/文案/原段或范围变化不会复用不相同的理解输入。

## 有效快照和检索

从阶段4选取ready源文件、指纹一致、done的当前V2分析及有效Document。明确记录不存在、文件缺失、无当前V2或源变化的asset_failures。索引按全部当前有效文档与Embedding身份核验，版本/模型/源快照不一致报待更新；有效空库与Embedding失败区分。全局索引过期不会伪装成所选范围的空结果。

向量打分前即按有效asset_ids筛选文档矩阵，使用阶段3的真实归一化float32余弦检索，不先取全库topK再过滤。用途每Query从前30个Document开始，clip不够20、用途重复过半或单素材集中度≥80%时扩到60、120，最多实际范围内Document数；记录每次实际深度和全部原始结果。视觉每Query前20个clip。扩大深度复用本次Query向量，不重复调用Embedding。

一个clip有多个用途仍只占一个位置，全部use_id、查询、相似度、Document引用、排名均保留。每个Query内部clip按最高用途相似度排序；方向内不同Query按列表轮流选取未见clip。direction_scores只保存各方向最高命中原始相似度，不相加，不当可用性/质量分数。相同相似度按全局clip_id稳定排序。

同素材交集/较短区间≥0.8建立连通overlap_group，仅用于工程去冗余。每个clip的真实区间和用途继续保留，不union、不删除成员；选取先覆盖不同组再补组内成员。用途目标14、视觉新增目标6；重复命中合并全部来源而不占新位置，其余按两路轮流补足，最多20个不同clip/单元。若重叠使组数较少，先补其他组，再补不同局部/完整范围成员。usage_only同样最多20；无召回不凑数。

有候选时以最多40个关联/批做保守文本初筛，candidate_text_filter.md输入全文、brief、明确限制、相关单元、visual_content和命中用途。仅排除文字已确定的冲突/不相关/违反限制/源不可用；信息不足保留，不压到6、不凭文字宣称质量或同款、不裁剪。每个unit_id+clip_id恰好一个布尔keep和具体reason，缺失/重复/未知关联为失败。保留原始召回、合并顺序、入筛候选与全部排除依据；初筛全部排除为有效成功。

发布前再次核验全部源Document快照、两方向generation、Embedding配置、chat模型与提示词。并发变化失败，不发布混合快照结果。

## 返回值

```text
version / input_key / retrieval_mode
units / candidates
retrieval_trace.units[]             每单元两路Query、实际深度和完整结果、轮流顺序、合并事件、overlap_group
retrieval_trace.recalled_candidates 初筛前集合
retrieval_trace.text_decisions      每个关联的布尔决定与依据
asset_failures[]                    asset_id / reason
index_generations                  raw_usage、dual时额外raw_visual；有效未建空库可为null
embedding_identity / prompt_hashes / calls
asset_ids / explicit_constraints / clip_count / matched_count / stage
```

candidate字段：

```text
unit_id / clip_id（analysis_id:局部clip_id）/ analysis_id
asset_id / asset_name / fingerprint
start_ms / end_ms / source_duration_ms
preprocess_id / start_frame_id / end_frame_id
visual_content
matched_uses[]                     原use_id/id/content/experience_ids/证据帧及其hits
matched_queries[]                  direction/query_index/query/similarity/document_id/rank
direction_scores                   各方向最高原始余弦值，仅供追踪
recall_sources                     usage / visual，可同时命中
quality_observations / experience_ids / experiences
overlap_group / text_filter_state / reason
suitable_contents                  matched_uses去掉hits的UI兼容投影
```

仅视觉命中时matched_uses可空，仍保留阶段4真实预处理/帧定位和区间。阶段6通过analysis_id取得Raw的evidence清单，再按preprocess_id及frame_id核对，不只比较F000001。阶段4已有图片接口GET /api/production/visual-runs/{analysis_id}/frames/{frame_id}，媒体Range接口保持不变。

## 持久任务和页面

```http
POST /api/production/clip-search-runs
{"request_id":"唯一8到80字符ID","script":"原文","brief":"用户要求",
 "asset_ids":["实际素材ID"],"retrieval_mode":"dual","explicit_constraints":[],
 "project_snapshot":null}

GET  /api/production/clip-search-runs/{search_id}
GET  /api/production/clip-search-runs
POST /api/production/clip-search-runs/{search_id}/retry
```

返回202及search_id/reused，输入version默认v2.0.retrieval。复用原production_clip_search_runs表、显式INSERT列名，无破坏性迁移；queued/running/done/failed/interrupted。request_id相同但文案、范围、模式、快照或限制不同会拒绝。失败保留已完成单元，retry复用完全相同的成功步骤和调用响应；chat配置变化要求新建任务。服务重启中断未完成任务，旧任务按原版本读取和重试。

内部futures[search_id].result(timeout=...)提供一次等待最终返回，验证脚本不轮询。前端提交后仅显示“读取结果”，不设置进度定时器。模式显式可选，展示用途/画面来源、实际片段范围与真实源预览，不显示假匹配分数。V2只显示初始候选，暂不提供直接“使用片段”；旧版历史原有按钮保留。项目搜索传入原有段落及存储时长。本阶段未改旧规划生成算法。

GET读取done的V2历史时只做显示投影，不写回历史：逐素材重新核对真实文件指纹，candidate.source_state=current/missing/changed、source_stale_count；index_current表示召回generation是否仍active。历史源变化时仍可读文字，页面禁止把当前新文件当旧候选播放。历史索引标识不声称重新执行过检索。

## 阶段6补充召回

```python
extra = service.supplemental_recall(
    script, brief, asset_ids, retrieval_mode,
    units, failed_unit_ids,
    adjusted_queries={"U1":{"usage_queries":["调整的用途"],"visual_queries":["调整的画面"]}},
    excluded_associations=[{"unit_id":"U1","clip_id":"analysis:C1","fingerprint":"源SHA256"}],
    index_generations=initial_result['index_generations'],
    round_number=1, previous_candidates=all_previously_recalled_candidates,
    explicit_constraints=[], directory=controlled_round_directory)
```

只执行这一轮，不自动循环。round_number必须1或2，生产阶段控制累计轮数。failed_unit_ids只能引用给定units；调整Query恰好覆盖失败单元且满足同样数量/文本规则。原文/表达任务保持不变。

previous_candidates必须包含前轮已经召回的全部关联，包括初筛排除项；它们与excluded_associations一起按unit_id+全局clip_id+fingerprint排除，相同源同单元不重复，换单元或指纹变化可重新判断。generation必须与本轮当前快照完全一致，变化时报待更新。各失败单元轮流分配预算，整轮初筛前至多20个新关联，而不是每个单元各20。返回units（调整后的失败单元）、candidates、完整retrieval_trace、asset_failures、index_generations、calls和round_number。

生产阶段负责保留历史判定、传齐之前候选并合并本轮结果；本阶段不发起候选视觉核验、不自动重试补充、不生成最终规划。
