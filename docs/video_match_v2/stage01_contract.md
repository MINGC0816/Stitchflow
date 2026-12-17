# 阶段1合同：统一真实视频帧证据

> 2026-12-03 状态说明：历史阶段记录。文中的逐句语义匹配、深度匹配和旧交互方案归入废案；仍在复用的学习、Embedding、素材、时间轴及导出能力以当前实现为准。当前正式入口见 [同店模板流程](CURRENT_TEMPLATE_FLOW.md)，替代关系与保留位置见 [废案索引](ARCHIVED_DESIGNS.md)。

日期：2026-11-28。版本：`v2.0.preprocess`。本轮只接媒体预处理，不调用模型；Raw用途链路保持原版本。

## 入口与持久化

共享模块 `app.shared.video_evidence_v2`：

```python
settings(body) -> dict
decode_index(path) -> (decoded_index, duration_ms, timeline)
preprocess(path, video_id, run_id, directory, *, segments=(), config=None, manual_cuts=None) -> manifest
frame_interval(manifest, start_frame_id, end_frame_id) -> dict
image_file(directory, relative) -> Path
```

调用者先验证本地素材路径（参考使用原Service安全路径；Raw接入时使用ProductionService安全路径），给出新的受控版本目录；同一目录不得覆盖，失败重试创建新run_id。无ReferenceAV依赖的Raw调用示例：

```python
from app.shared.video_evidence_v2 import preprocess
manifest = preprocess(validated_asset_path, asset_id, new_run_id, new_version_directory)
```

默认FFmpeg scene=0.30、间隔1000ms、长边768、JPEG质量3；可显式配置长边512或200～10000ms间隔。不自动切换PySceneDetect。完整保留每个采样区间首尾、每个突变前后、全视频首尾及有效ASR边界。数量超过5000采样帧或100万解码帧明确失败，不压成150张。所有异常都不能发布done。

参考新请求默认V2：

```http
POST /api/reference-av/runs
Content-Type: application/json

{"video_ids":["已有视频ID"],"version":"v2.0.preprocess","detector":"ffmpeg","threshold":0.30,"interval_ms":1000,"long_edge":768}
```

批次仍为1～10条，响应仍为202及items；轮询 `GET /api/reference-av/runs/{run_id}`。新记录保存于 `data/reference_av/{run_id}/v2.0.preprocess/`。新增 `av_evidence_v2(run_id,body)`，与旧兼容表在同一事务发布，保留原表字段，不覆盖旧记录。旧结果按原路径读取；显式 `version=stage07.1` 可走旧HTTP预处理。直接使用旧 `reference_av_media.settings` 的内部调用仍走旧逻辑。

V2新帧从原图片路由读取：`GET /api/reference-av/runs/{run_id}/frames/{frame_id}`，帧ID必须存在于该run清单，服务端解析受控路径，继续使用Range响应。原视频路由和同源检查保留。

前端显示实际帧ID、毫秒时间、ASR轨和关联；采样选项锁定为本阶段V2参数。人工边界只影响展示/采样分区，不删除真实突变或关键帧。V2参考学习按钮暂时禁用，API也阻止进入旧提示词链路，阶段2再正式接入。

## 数据形态

以下仅示意字段，不是模型或真实验收输出：

```json
{
  "version":"v2.0.preprocess",
  "video_id":"已有视频ID",
  "run_id":"程序生成的运行ID",
  "duration_ms":1000,
  "source_sha256":"源文件SHA256",
  "timeline":{"origin_pts":0,"time_base":"1/1000","end_ms_exact":"1000","timeline":"first_displayed_frame_zero"},
  "frames":[{"frame_id":"F000001","frame_index":0,"pts":0,"relative_pts":0,"time_base":"1/1000","timestamp_ms":0,"image_path":"frames/F000001.jpg","shot_id":"S0001","score":0}],
  "segments":[{"segment_id":"T0","original_text":"ASR原文","effective_text":"有效逐段文本","text":"有效逐段文本","text_source":"raw_text","start_ms":0,"end_ms":1000,"frame_ids":["F000001"]}],
  "missing_asr_frames":[],
  "decoded_index":[]
}
```

磁盘manifest保存完整decoded_index；DB和HTTP的evidence保存其余清单（避免每次响应完整逐帧索引），result保留旧segments等字段。下一阶段从受控版本目录读取manifest，核验video_id/run_id/source_sha256/version，不能把不带run_id的F000001作为全局身份。

所有显示时间以首个实际显示帧为零点，`pts`保留源PTS，`relative_pts`仅用于本地归零时间轴，`time_base`用精确分数。帧身份来自解码显示顺序，ffprobe帧数与FFmpeg场景扫描帧数须一致；没有平均FPS推算。时间舍入相同的不同帧保留；内部比较使用Fraction。显示分区遇到亚毫秒边界向外取整，可能重叠并标记precision_limited，精确依据仍是帧序号，不能把展示轨当成动作真值。

`frame_interval`中end_frame_id为最后包含帧，排他终点使用其后一实际解码帧PTS（不是下一采样帧）；最后帧使用已验证末帧时长/流末端。输出整数ms向外取整，另带精确时间及precision_limited；重复PTS无法确定正区间时失败，不凭空加1ms。

ASR沿用原段，不拆分、不自动转写；有逐段修正则text/effective_text取修正，original_text保留raw_text，仅全文修正不会伪造逐段时间。V2使用严格范围，不沿用旧版200ms截尾容差；无ASR、过期、无效时间有明确状态/警告，越界或无帧不生成假关联。frame_ids按精确时间满足[start_ms,end_ms)，同一存储帧可由多个段引用。ASR时间相交不代表语义绑定。

运行结束再次核验媒体SHA256、文件位置、大小/mtime与完整转写快照；过程中变化不得发布。读取V2结果也核验源SHA256。源、用户数据库、既有项目和编辑不覆盖。新表不在旧清理迁移目标内，质量/适用条件字段重启保持测试通过。

## 验证与已知边界

- 开发前基线：81项Python、12项Node通过。
- 修改后回归：前述81项加 `tests.test_media_pipeline`，91项通过（46.570秒）。
- 最后变更后针对性验证：新增9项 + alignment 3项 + stage07 4项，共16项通过（6.626秒）。
- `node --check frontend/js/reference_av.js` 通过；原2个Node文件12项通过。
- 真实编码与确定性分支测试覆盖CFR/VFR、横竖屏、旋转+非方形像素、512图片、40ms连续突变、单镜头首尾、ASR切换点/两帧间、同ms帧身份、最近帧等距选择、下一解码帧排他结束、源变化、非法ID/路径、数量限制、缺图、重试/重启、V2字段保留及原数据库保护。同ms与等距分支使用精确构造的索引，源变化分支使用测试替身，其余媒体/图片测试实际调用FFmpeg。
- 原HTTP页面、V2默认提交、详情、图片和视频Range、非法帧、跨源拒绝由stage07集成测试真实HTTP验证。未启动用户真实服务，未做浏览器实际点击验收，不宣称界面人工验收完成。
- 无模型、Embedding或新增第三方依赖，模型能力不属于本阶段验收。大型文件仍需两次完整解码（ffprobe、FFmpeg），加按批抽图；已有超时和数量限制，尚无磁盘空间配额设置，磁盘不足按失败返回。

真实本机试点（只生成独立派生文件，未写业务数据库）：

| 输入 | ID | 时长ms | 解码帧 | 采样帧 | ASR段 |
|---|---|---:|---:|---:|---:|
| 参考 | wechat-14821228931253344281 | 7034 | 211 | 14 | 3 |
| Raw | 71c06d95995b44e9b98f95bc424c5c75 | 967 | 29 | 2 | 0 |

结果索引：`data/video-match-v2-stage01/pilot-summary.json`（含run_id、源哈希、manifest和总览图位置）。实际查看参考总览及Raw首尾JPEG，方向/显示比例正常。Raw试点是库内短桌面视频，仅验证媒体链路，不代表女装用途有效。私人图片、manifest及原始转写不入交付包。

复现测试：

```powershell
python -B -m unittest -v tests.test_video_evidence_v2 tests.test_reference_av_alignment tests.test_reference_av_stage07
python -B -m unittest -v tests.test_reference_av_media tests.test_media_pipeline
node --check frontend/js/reference_av.js
node --test tests/js/test_video_composition.js tests/js/test_lan_uuid.js
```

下一阶段唯一媒体合同即本文件：只消费V2版本、受控manifest、真实帧及有效ASR，不使用旧窗口或旧KNOWLEDGE_STYLE。模型输入容量、真实视觉能力、完整三类参考结果由阶段2实现和验收。
