# 快速匹配任务去重

> 2026-12-03 状态：继续复用。项目级任务去重与模板选材共用原任务表和采用接口；选材策略的替代关系见 [废案索引](ARCHIVED_DESIGNS.md)。

同一视频项目同时接纳一个快速匹配任务。并发提交、新请求编号和恢复操作共用项目锁及活动任务检查；同一请求编号对应固定输入。

快速匹配继续使用现有 video_visual_plan_runs 和 video_visual_plan_events，生成草案后通过采用接口写入原项目时间轴。

回归检查：`python -m unittest tests.test_video_plan_deduplication tests.test_video_fast_planning`。
