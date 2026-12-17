# 参考经验辅助的生产素材用途索引

## 当前流程

已有参考视频及已有转写 → 配画经验 → 真实Raw结合经验推断表达用途 → 文案召回片段。

参考学习直接读取预处理版本里与源视频对应的已有转写，包括已有人工修正文案。不调用ASR，不让模型生成原文。原文、来源ID与时间由程序关联。缺少对应转写时提示准备已有转写。

模型只提炼 `expression_intent` 和 `visual_method`，选择真实口播段和证据帧。新学习版本是 `reference.experience.2`。按最多24张真实帧、约30秒的重叠单元覆盖全视频。来源表仍为 `reference_av.db` 的学习记录、案例和证据帧记录。

Raw分析版本为 `production.contents.1`。在真实镜头内使用12秒窗口、2秒重叠；每秒抽帧，结合全部有效新版参考经验分批推断片段用途。模型返回 `suitable_contents`，每项包含完整表达意思及所借鉴的真实经验ID。不输出动作、场景、画面描述、景别或防御性说明。片段边界在真实局部帧上补充复核，可调整到真实帧时间。相同用途的重叠区间及相同区间的不同用途合并；不跨空白区间合并。

生产分析任务保存所用经验快照和指纹。经验更新后可以主动更新素材用途；日常文案召回读取已完成索引，不重新学习参考、不重新分析Raw。旧分析记录保留历史，新索引只读取对应版本，不将旧标签冒充新用途。

## 使用

1. 音画学习中选择已预处理参考视频，点击学习。已有历史结果可重新学习为新版配画经验。
2. 生产素材库选择素材，点击“分析表达用途”，或按当前分类等条件点击“分析当前筛选范围”。分析按20条提交任务，召回范围不受20条限制。
3. 点击素材查看片段用途、播放真实区间、展开对应参考经验。
4. 在素材库或视频创作中点击“根据文案找片段”。输入完整文案和可选画面要求，默认检索全部已建立用途索引的素材；素材库勾选素材时使用所选范围。
5. 查看按完整意思组织的文案单元、候选片段和命中用途，播放原区间。在视频项目内可转入空槽位的原有裁剪工作台，确认后保存；短片段可先在工作台拆分槽位再使用。

召回任务和结果持久化，页面使用本地记录恢复上次任务。召回不修改正式项目。现有画面方案也改为读取用途索引匹配；候选采用、手动编辑、预览和导出保持原有流程。

## 接口

- `POST /api/production/visual-runs`：`asset_ids`（每批1至20条），可选 `force`。
- `GET /api/production/visual-runs/{id}`：分析进度、经验快照及结果。
- `GET /api/production/assets/{id}/clips`：当前有效用途片段与对应参考经验。
- `POST /api/production/clip-search-runs`：`request_id`、`script`、可选 `brief` 和 `asset_ids`。省略范围检索全部有效索引。
- `GET /api/production/clip-search-runs/{id}`：任务及持久化结果。
- `POST /api/production/clip-search-runs/{id}/retry`：失败或中断重试。

模型按全文组织连续表达单元，程序还原原文字串。用途候选每40个片段分批语义比较，随后跨批重排；同一片段多个用途合并为一个候选，每单元最多5个。允许没有候选，不输出匹配百分比。

新增 `production_clip_search_runs` 表保存后台召回任务；用途记录仍保存在现有片段JSON内，没有复制独立知识库。原始素材、既有剪辑和用户配置均不替换。

## 验证

隔离测试中的模型返回值是明确的测试夹具，不作为真实分析成果：

```powershell
python -m unittest tests.test_content_matching tests.test_visual_knowledge tests.test_visual_planning tests.test_reference_av_stage08
node --test tests/js/test_video_composition.js tests/js/test_lan_uuid.js
```

真实模型验证只处理明确指定的一条参考预处理记录、一条Raw和一篇文案，使用现有模型设置，新增可追溯分析版本，检查转写表内容未变：

```powershell
python -m scripts.validation.validate_content_matching_live --preprocess-id 已有预处理ID --asset-id 已有素材ID --script "真实测试文案"
```

记录保存在 `data/content-matching-pilot/latest.json`。功能验证与业务效果分开：少量链路跑通不代表用途推断、同义召回或参考经验增益已完成业务验收。扩量前按固定素材、文案做真实候选评价及有无参考经验的同条件比较。

本次直接修改项目，不生成增量更新包。
