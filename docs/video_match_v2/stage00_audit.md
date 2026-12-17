# 阶段0精简核验

> 2026-12-03 状态说明：历史阶段记录。文中的逐句语义匹配、深度匹配和旧交互方案归入废案；仍在复用的学习、Embedding、素材、时间轴及导出能力以当前实现为准。当前正式入口见 [同店模板流程](CURRENT_TEMPLATE_FLOW.md)，替代关系与保留位置见 [废案索引](ARCHIVED_DESIGNS.md)。

日期：2026-11-28。用户随后明确要求精简审查、尽快进入正式开发，因此仅完成阶段1必要依赖核验，不把本报告视为全部模型能力验收。

- 基线 HEAD：`99eda4d40f36b3d720ab54ac39994c363e0cabb1`。开工已有大量目录迁移、删除及未跟踪文件，全部保留；以本轮开始的293个文件SHA256快照界定改动，不拿已有Git差异当本轮修改。
- Windows 10 / Python 3.11.9 / NumPy 2.4.6；Node、FFmpeg、FFprobe均在PATH，FFmpeg/FFprobe 9.0.2。
- `app.paths` 固定项目根、前端、配置及提示词路径；`app.server` 通过 `FASHION_DATA_DIR` 指定数据目录。导入入口会初始化多个服务和旧迁移，本轮未导入或启动真实服务。
- 真实数据库只读检查：collections.db 37表，198条下载媒体、198条完成转写；reference_av.db 11表、33次预处理、25次学习；production.db 13表、100条素材、140次分析、635条片段、1个视频项目；content_workbench.db 15表。完整列清单保留于本机临时核验目录，未输出私人原文或密钥。
- 运行配置的模型为 `gpt-6.1-sol`，max_tokens=8092，timeout=150秒，存在密钥；不等于源码默认值。未发现独立Embedding配置或实现。文本/图片/Embedding真实能力未验证，进入阶段2/3前必须分别验证，本轮不宣称可用。
- 已核实链路：`app.server` → ReferenceAVService / ProductionVisual / ClipSearch / VisualPlanning。真正学习实现是 `reference_experiences.py`，不是旧 `reference_av_learning.py`。
- 旧冲突确认：参考经验24帧/30秒窗口，要求转写与帧时间重叠；Raw无经验报错，10秒步长/12秒窗口、24经验分批、逐片段边界复核；用途强制引用经验并机械合并；ClipSearch每40条文本模型匹配，无向量；规划先固定时段、参考默认启用；visual_model用low和仅messages的14MB检查；视频共用创作4.5字符/秒、5秒槽位、竖屏导出。
- 历史迁移 `delete_visual_commentary_v1` 在两个旧Store构造时运行；V2使用独立表，禁止重跑迁移解决新需求。采用/版本冲突保护及媒体路径/同源安全机制继续复用。
- 实际页面 `/reference-av`、`/production-assets`、`/video-projects`；对应API `/api/reference-av/`、`/api/production/`、`/api/video-projects`。

基线命令：

```powershell
python -B -m unittest -v tests.test_reference_av_alignment tests.test_reference_av_media tests.test_reference_av_stage07 tests.test_reference_av_stage08 tests.test_reference_av_visual tests.test_production_assets tests.test_visual_planning tests.test_video_project_stage2 tests.test_video_project_stage3 tests.test_video_export tests.test_video_portrait tests.test_visual_knowledge
node --test tests/js/test_video_composition.js tests/js/test_lan_uuid.js
```

实际结果：Python 81项通过（45.881秒），Node 12项通过。测试使用临时目录及真实编码合成视频，模型分支使用测试替身，不作为真实模型验收。

阶段1必要依赖已核实。后续范围：阶段2改参考学习/专用模型调用及提示词；阶段3新增独立Embedding及SQLite/NumPy检索；阶段4接入Raw视觉与用途双索引；阶段5接入文案双向召回；阶段6新增候选视觉/质量处理；阶段7改规划与工作台并复用事务采用和导出；阶段8做真实端到端对照。各阶段开始仍须检查对应文件及实际接口。
