# 阶段3合同：本地Qwen向量服务与参考视觉检索

> 2026-12-03 状态说明：历史阶段记录。文中的逐句语义匹配、深度匹配和旧交互方案归入废案；仍在复用的学习、Embedding、素材、时间轴及导出能力以当前实现为准。当前正式入口见 [同店模板流程](CURRENT_TEMPLATE_FLOW.md)，替代关系与保留位置见 [废案索引](ARCHIVED_DESIGNS.md)。

日期：2026-11-30。版本：`v2.0.embedding` / `v2.0.retrieval`。依赖阶段2的有效V2案例。本轮按用户指定部署**本地Qwen**，不使用聊天服务密钥试探Embedding；不生成Raw用途或视频方案。

## 本地部署

模型：官方 [Qwen/Qwen3-Embedding-0.6B](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B)，固定revision `97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3`。官方实现参考 [Qwen3-Embedding](https://github.com/QwenLM/Qwen3-Embedding)。本机32GB内存、RTX 5060 Ti 16GB显存、torch 2.10.0+cu128；服务实际运行于CUDA。

权重保存在 `models/qwen3-embedding-0.6b/`，model.safetensors为1,191,586,416字节，不入增量包。权重SHA256：`0437e45c94563b09e13cb7a64478fc406947a93cb34a7e05870fc8dcd48e23fd`。独立环境 `deps/qwen-embedding-env/` 复用已有CUDA torch，安装transformers 4.57.6/huggingface_hub 0.36.2，不修改ASR环境。使用官方last-token pooling、左侧padding、float16 GPU推理与归一化；无生成/聊天模拟向量。

```powershell
python -m venv --system-site-packages deps/qwen-embedding-env
deps/qwen-embedding-env/Scripts/python.exe -m pip install -r requirements/embedding-v2.txt
deps/qwen-embedding-env/Scripts/python.exe -m scripts.maintenance.download_qwen_embedding
powershell -NoProfile -File scripts/maintenance/start_qwen_embedding.ps1
```

本地地址 `http://127.0.0.1:8791/v1`，模型ID `Qwen3-Embedding-0.6B`，输出1024维，不需要API Key。`GET /health`、`GET /v1/models`，`POST /v1/embeddings`。服务仅绑定本机，input须1～64条，单条最多8192 tokens，请求最多2MB，超限明确拒绝而非截断。每次微批4条，最后真实token的hidden state取float32后归一化。8192是本部署输入上限，不宣称是模型的最大上下文。

启动脚本后台隐藏窗口并写本地日志；`Start.cmd` 在环境和权重均已存在时启动此服务，然后沿用原应用启动方式。脚本为子进程清空继承的PYTHONPATH，避免现有deps里的不同huggingface_hub/tokenizers污染独立环境。无需改变已有ASR或聊天模型配置。当前服务已启动，不需再次下载。

## 独立配置与客户端

`app.shared.embedding_v2.EmbeddingSettings(data/video_match_v2_settings.db)` 使用独立SQLite表本地保存地址、模型、密钥、超时和Query指令。`get()`仅返回has_api_key，保存空Key保留原Key，clear_api_key显式清除，expected_revision保护并发修改。没有自动引用聊天服务Key的逻辑。

库默认目标仍为text-embedding-3-small；**本机实际配置已显式改为用户要求的本地Qwen**。设置入口为原“大模型设置”内的“Embedding设置”，也可从音画学习页的V2参考视觉索引打开。

```python
from app.shared.embedding_v2 import EmbeddingSettings, EmbeddingClient
settings = EmbeddingSettings(data / 'video_match_v2_settings.db')
client = EmbeddingClient(settings, data / 'video_match_v2/embedding_calls')
matrix = client.embed(['仅客观可见画面描述'])         # Document无Query前缀
queries = client.embed(['需要匹配的真实画面'], query=True)
```

Qwen的Query单独附英文任务指令；Document始终只嵌入visual_content，不混入原文、意图、条件或完整案例。provider/model标识包含base_url、model、query_instruction，避免混用不同查询空间。配置改变只重建向量，不调用视觉模型。

真实调用 `/embeddings`，Base URL仅追加该路径，不重复/v1。按data.index恢复顺序，检查数量、唯一索引、维度一致、有限数值、非零范数。归一化为little-endian float32。最多2次重试，仅用于连接/超时和408/429/部分5xx；普通协议错误不重试。模型不支持、限流或超时均明确失败，不生成替代向量。完整本地响应和用量等保存在受控数据目录，不输出密钥，不入包。并发调用的追溯列表使用线程局部存储。

## 索引合同

`app.shared.vector_index_v2.VectorIndex(data/video_match_v2_vectors.db)`：

```text
vector_generations(generation_id, kind, provider_model_id, model, dimension,
  source_snapshot_hash, status, version, created_at, error)
vector_documents(generation_id, document_id, source_run_id, asset_or_video_id,
  clip_or_case_id, text, text_hash, vector BLOB, metadata JSON)
vector_active(kind PRIMARY KEY, generation_id)
vector_events(id, kind, event, body, created_at)
```

kind固定 `reference_visual/raw_usage/raw_visual`。后两种只预留同一Document接口，本阶段未生成Raw索引业务数据。

```python
document = {
  'document_id': 'learning_id:C1', 'source_run_id': 'learning_id',
  'asset_or_video_id': 'video_id', 'clip_or_case_id': 'C1',
  'text': '仅visual_content', 'metadata': complete_current_case
}
index.build(kind, documents, client, source_check=callable_returning_current_documents_hash)
index.search(kind, query_vectors, current_documents, client.snapshot(), limit=20)
```

文档ID+文本哈希+kind+provider/model标识一致时复用已确认向量。仅修改适用条件等metadata也更新generation，但不重嵌入未变文本。新增文档只计算新增文本。源变化、删除、排除/撤销或版本更新都会改变业务快照；查询发现业务/索引不一致返回“待更新”，记录vector_events，不返回旧失效项。

新generation状态building，向量完整后在同一事务写入全部Document、ready和active指针。失败保留上一active，部分generation不暴露；每种kind最多一个building，跨实例并发也由SQLite唯一索引约束。应用启动一次recover将上次未发布generation标记interrupted，普通新索引实例不擅自中断其他构建。查询要求模型标识、版本、维度和业务快照匹配，以单位向量矩阵乘法做余弦排序，同分按document_id稳定排列，不使用相似度硬阈值。

参考源唯一入口仍为阶段2 `effective_cases(reference)`，最新成功且当前有效的V2案例才进入索引。完成新V2学习/人工案例修订后自动排队更新参考索引；这些任务串行执行，不会启动旧Raw视觉分析。失败的新分析不替换上一有效结果；最新成功版本全部排除时不复活旧案例。

## 参考检索服务

```python
from app.reference_av.reference_retrieval_v2 import ReferenceRetrieval
retrieval = ReferenceRetrieval(reference_service, data)
retrieval.build_reference_index()
result = retrieval.search_reference_experiences(
  [{'query_id':'Q1','start_frame_id':'F000001','end_frame_id':'F000024',
    'visual_query':'真实可见人物/对象/行为/过程描述'}],
  llm.get(), limit_total=40)
```

Query的帧ID/描述/顺序由接口校验；调用方（阶段4）负责根据同一Raw预处理run的实际帧清单确认身份及区间，不能只凭F000001跨素材关联。最多200个Query，不能重复query_id。

每Query真实Embedding召回前20（案例少于20则返回实际数量），每4个Query批量文本筛选，候选含完整案例、原文、applicability、visual_usage及组合证据。提示词位于 `prompts/video_match_v2/reference_filter.md`；不复用旧关键词/文本召回。验证每Query恰好出现一次、最多5条且全部来自该Query召回集合。允许有效空结果，Embedding失败和筛选失败分别报错，绝不把未经筛选候选当成已确认经验。

返回：

```json
{"matches":[{"query_id":"Q1","experience_ids":["learning_id:C1"]}],
 "experiences":["完整去重案例对象"],
 "retrieval_trace":{"request_id":"...","generation_id":"...","queries":[],
  "recall":{"Q1":[{"experience_id":"learning_id:C1","score":0.5}]},
  "filtered":{"Q1":["learning_id:C1"]},"embedding_calls":[],"calls":[],"status":"done"}}
```

全局最多40条，按各Query排序逐轮分配，先给每Query保留不同候选，再补后续排名；重复案例只返回一份，但所有最终保留Query的关联都保留。结束前再次检查源快照、Embedding和筛选模型配置，发生变化不发布结果。检索记录位于 `data/video_match_v2/retrieval/{request_id}/result.json` 及calls目录。

## HTTP/UI

沿用原同源/JSON校验与原应用装配：

| 方法 | 路径（前缀/api/reference-av/v2） | 功能 |
|---|---|---|
| GET/POST | /embedding-settings | 独立配置读取/保存 |
| POST | /embedding-test | 未保存表单的单条+批量真实能力测试 |
| GET | /index | 当前源数量、active及待更新状态 |
| POST | /index/build | 返回202及job_id |
| POST | /search | body.queries，返回202及job_id |
| GET | /jobs/{job_id} | 读取持久化最终结果/错误 |

任务保存在retrieval_jobs，queued/running/done/failed/interrupted状态明确。新增UI**不自动轮询**：提交索引任务后，用户点击“读取任务结果”查看。开发验证同样不查询模型/下载的中间进度。旧功能既有任务展示逻辑未在本阶段重写。

## 验证与边界

- 阶段3基线18项通过；新增13项向量/检索/HTTP测试通过；阶段1/2与LLM回归61项通过。Node 12项通过，两个修改JS语法检查通过。
- 数学与协议测试使用明确数值fixture，不当作真实语义验收。覆盖归一化、little-endian、稳定排序、data.index、非有限值/重复/维度错误、限流3次尝试、文本复用、metadata修订、删除/模型切换、构建失败/并发/重启、空库、Query关联、全局40条公平分配、候选外引用拒绝及最终HTTP读取。
- 本机Qwen真实单条与批量：shape(1,1024)/(2,1024)，范数约1，单条与同文本批量余弦0.999997；不是零/随机向量。
- 真实试点复用阶段2的1条有效参考案例，另取真实Raw素材 `f68b7520f259429982e995f4c10b5b9e`、`39d8b989864144d48022b6678904d55b`、`f14bae1e0e7043bd87745e3f7cdc2177` 的实际首/中/尾证据人工整理3条视觉描述（包装袋展开/整理、桌面衣物整理）。这些是手工试验输入，不是阶段4模型理解结果。
- 初次索引生成1条真实向量，原样重建embedded=0。3条Raw Query各召回实际1个参考案例，实际文本筛选均为空。人工对照判断合理：参考案例是门前多人持衣/托盘站立的等待情境，不能直接当桌面包装经验。额外同源画面正对照保留1条，证明链路不是恒定空返回。只有1条参考案例，尚不构成大样本召回质量结论。
- 试点目录 `data/video-match-v2-stage03-pilot-20261130/`：manual-query-provenance.json记录原素材/run/帧/哈希，stage03-summary-initial.json记录首次构建，stage03-summary.json记录最终试验，retrieval-result.json及positive-control-result.json保存真实召回和筛选。原始响应/私人素材不入包。
- 未做浏览器实际点击验收，已做真实HTTP与JS检查。原业务库未用于写入试点；新增独立本地配置/服务日志是本部署运行数据，不打包。

复现：

```powershell
python -B -m unittest -v tests.test_vector_index_v2 tests.test_reference_retrieval_v2
node --check frontend/js/ui-common.js
node --check frontend/js/reference_av.js
python -B -m scripts.validation.validate_reference_retrieval_v2 --data-dir data/video-match-v2-stage03-pilot-20261130 --positive-control data/video-match-v2-stage03-pilot-20261130/positive-control.json
```

下一阶段使用本合同的EmbeddingClient、VectorIndex三种kind及search_reference_experiences；不重新设计向量接口、不把旧参考记录当作V2。Raw源白名单/ready/文件指纹、Raw两类document构造及视觉理解由阶段4接入。
