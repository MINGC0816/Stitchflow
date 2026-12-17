# 项目目录约定

## 模块与依赖

后端使用明确的包路径，例如 `from app.creation.direct_writing import writing_slots`。不通过修改 `sys.path` 或复制兼容模块来找业务代码。

`app/server.py` 负责装配服务与分发 HTTP 请求。功能代码放到相应子包中；共享工具放到 `app/shared/`。旧策略与旧创作流程保留在 `app/legacy/`，供兼容和历史测试使用，新创作功能不向其中增加依赖。

文件路径统一从 `app.paths` 获取。业务模块的目录层级不决定数据库、提示词、配置或模型的位置；ASR 隔离进程的 worker 与客户端位于同一媒体包中。

前端页面、脚本和样式分别放入 `frontend/pages/`、`frontend/js/`、`frontend/css/`。HTTP 层通过既有白名单映射到这些文件，外部访问地址不变。

## 新增文件

- 业务代码：对应的 `app/<功能>/` 子包。
- 单元或集成测试：`tests/test_*.py`；浏览器脚本测试：`tests/js/`。
- 维护命令：`scripts/maintenance/`；需要服务或真实模型的验收脚本：`scripts/validation/`。
- 提示词：`prompts/`；随代码管理的静态配置：`config/`。
- 运行结果、日志和本地迁移备份：`data/`，不提交到 Git。
- 历史交付物：`archives/`，不参与应用运行，也不提交到 Git。

## 本次整理

迁移保留了当前工作区中尚未提交的修改，没有重置工作区或删除旧业务模块。数据库、原始素材、模型和已安装依赖没有随源码搬迁。

旧根目录启动命令 `python server.py` 和两个 Windows 启动脚本继续可用。其他业务模块使用新包路径导入；维护脚本使用模块命令运行。

迁移前源码备份和文件映射保存在 `data/migrations/project_layout_20261125_114256/`。迁移前后的测试结果保存在 `data/project-layout-baseline.json` 和 `data/project-layout-after.json`，用于区分已有失败与目录调整引入的失败。
