# Stitchflow Linux 部署说明（gongsi / /home/chenming/Stitchflow）

从 Windows 桌面项目迁移到本机，运行环境由 conda 管理，模型在 CUDA GPU 上推理。

## 目录

| 路径 | 内容 | 来源 |
|---|---|---|
| `app/ frontend/ config/ prompts/ resources/ scripts/ tests/ docs/ requirements/` | 业务代码 | `00-code.tar` |
| `models/` | 4 个 Qwen3 权重 + yunet，11.7 GB | `02-models.tar` |
| `data/` | 生产素材、库媒资、音画参考、全部 SQLite | `03/04/05` |
| `material/` | 原始素材，2.3 GB | `01-material.tar` |
| `deps/` | 空（Windows 二进制已弃用，见下） | — |

## conda 环境

| 环境 | 用途 | 关键包 |
|---|---|---|
| `stitch-main` | Web 服务主运行时 | numpy 2.4.6、opencv-headless 4.11、onnxruntime 1.32、rapidocr、soundfile、imageio-ffmpeg |
| `stitch-asr` | Qwen3-ASR + ForcedAligner 子进程 | torch 2.10.0+cu128、transformers 4.57.6、qwen-asr 0.0.6 |
| `stitch-tts` | Qwen3-TTS 配音子进程 | torch 2.10.0+cu128、transformers 4.57.3、qwen-tts 0.1.1、sox |
| `stitch-embed` | Qwen3-Embedding 本地服务（:8791） | torch 2.10.0+cu128、transformers 4.57.6 |

全部位于 `~/miniconda3/envs/`。项目通过 `app/shared/venv_python.py` 解析解释器：
优先 `deps/<env>/Scripts/python.exe`（Windows）或 `deps/<env>/bin/python`（POSIX），
都不存在时回退到同名 conda 环境，可用 `STITCH_CONDA_PREFIX_<ENV>` 覆盖，
`CONDA_ROOT` 指定 miniconda 根目录（默认 `~/miniconda3`）。

## 运维命令

```bash
cd ~/Stitchflow
./start.sh     # 守护启动（keeper + web + embedding）
./status.sh    # 进程/端口/HTTP/GPU/磁盘
./stop.sh      # 全部停止
./run.sh       # 前台运行，便于看日志
```

- 端口：web `8788`（`FASHION_PORT` 可改），embedding `8791`（仅 127.0.0.1）。
- 日志：`data/logs/server.out`、`data/logs/keeper.log`、`data/logs/qwen-asr-worker.log`。
- 容器内 PID 1 是 sshd，**没有 systemd**，所以用 `keeper.sh` 做最小重启守护（5 秒退避）。

## 相对 Windows 版的改动

1. 新增 `app/shared/venv_python.py`，替换三处硬编码的 `Scripts/python.exe` 路径。
2. 新增 `run.sh / start.sh / stop.sh / status.sh / keeper.sh`。
3. `qwen3_forced_aligner.py`（sitepackage 内）把 `import nagisa` 改为可选导入 ——
   nagisa 依赖 dyNET，Linux 无预编译轮子；仅日语分词路径需要，中文流程不受影响。
4. `deps/` 原 Windows 二进制（`.dll/.pyd`，0 个 `.so`）未迁移，由 conda 环境替代。

## 已验证

| 项目 | 结果 |
|---|---|
| Web `/` 与 `/api/cases` | 200 |
| 页面渲染（对标账号 / 生产素材库 / 视频素材 / 音画学习 / 视频创作 / AI 创作） | 正常，162 条素材缩略图完整 |
| Qwen3-Embedding | GPU，1024 维，`/v1/embeddings` 正常 |
| Qwen3-ASR + ForcedAligner | GPU，中文识别 + 时间戳对齐成功 |
| Qwen3-TTS CustomVoice | GPU，合成 2.4s WAV 成功 |
| 测试套件 | 693 tests，36 项失败；与 Windows 基线**逐条完全一致**（0 差异），非迁移引入 |

---

# 全功能验收与缺陷修复记录（2026-12-08）

## 修复的缺陷

### 1. 中文字幕渲染成方块（严重，影响成片质量）

- **现象**：导出的成片字幕全部显示为 □□□ 方块。
- **根因**：`app/video/video_export.py` 把字体目录写死为 `C:/Windows/Fonts`，Linux 上该路径不存在；
  ASS 字体名 `Microsoft YaHei` 在 Linux 也没有对应字库，libass 回退到无中文字形的字体。
- **修复**：
  - 新增 `app/shared/subtitle_fonts.py`：按平台解析字体目录（Windows 返回原值，POSIX 用 fontconfig 找 CJK 字体）。
  - `video_export.py` 改用 `subtitle_filter()` 构造 `-vf`。
  - 通过 `~/.config/fontconfig/fonts.conf` 把 `Microsoft YaHei / SimHei / SimSun / KaiTi / FangSong`
    别名到 `Noto Sans CJK SC / Noto Serif CJK SC`。**ASS 内容与 Windows 保持逐字节一致**，
    因此 `tests/test_video_captions.py` 的字体契约不受影响。
  - 安装字体：`fonts-noto-cjk`、`fonts-wqy-zenhei`。
- **验证**：重新导出成片，抽帧确认中文字幕正常显示（「姐姐说以前买上课穿的衣服」）。

### 2. stop.sh 杀不掉服务，导致 keeper 无限重启（严重）

- **现象**：`./stop.sh` 后端口仍被占用；keeper 每 5 秒拉起新实例，新实例报
  `OSError: [Errno 98] Address already in use`，形成重启风暴；导出任务被误标 `interrupted`。
- **根因**：`stop.sh` 用 `*"Stitchflow/server.py"*` 匹配命令行，但服务实际以相对路径
  `python server.py` 启动（工作目录才是项目根），匹配永远失败。
- **修复**：改为「工作目录 + 命令行」双重判定，按 pidfile 停 keeper（先停 keeper 防止其重启服务），
  逐个等待退出、超时 `kill -9`；`start.sh` 增加端口占用检查，拒绝在存活实例上再起一个；
  `keeper.sh` 增加快速失败退避（crash loop 时 5s→60s）。
- **验证**：start 幂等、stop 彻底（端口释放）、重复 stop 不报错、
  端口被占用时 start 返回 1 并提示；keeper.log 在正常运行期间为空。

### 3. 媒体 mtime 迁移失配（数据一致性）

- **现象**：音画学习页 165 条已完成分析全部显示「源已变化，需重做」，转写缓存 199 条全部失配。
- **根因**：tar 解包重置了文件 mtime，而项目用 `mtime_ns` 判断素材是否变更。
- **处理**：从 Windows 源导出精确 `(size, mtime_ns)` 映射并回填 20,273 个媒体文件（大小零差异）。
- **结论（重要）**：回填后 Linux 与 Windows 的 stale 数量**完全一致**（转写 1/198、音画 2/163），
  证明这些 stale 是源数据本来就有的（文件在 2026-12-07 被外部改动过），**不是迁移引入的**。
  待重做只需在 UI 点「重新预处理 / 重新转写」。

## 确认与迁移无关的现象

| 现象 | 结论 |
|---|---|
| 微信视频封面显示破损图标 | 封面是腾讯 CDN 临时签名 URL，已过期（HTTP 400）。Windows 端同样 400，源数据问题。 |
| 693 测试中 36 项失败 | 与 Windows 基线**逐条完全相同**（Compare-Object 0 差异），是源码在无 LLM 配置下的既有失败。 |
| 经 SSH 隧道访问时写操作 403 | `app/shared/network_access.py` 的 DNS 重绑定防护要求 Origin 端口与请求端口一致；隧道端口不同即被拒。**直连 8788 时正常**（已用服务端直连验证 201）。 |
| `/api/production/folder-import` 403 | 同上，源码要求 loopback 同源，属设计行为。 |
| 部分路由 GET 返回 404 | 这些路由只在 POST 或特定 `parts` 下注册；用正确方法与参数访问均正常（400 为参数校验，非缺陷）。 |

## 功能验证矩阵

| 功能 | 方式 | 结果 |
|---|---|---|
| 9 个页面渲染 | 浏览器 + 截图 | 全部 200，无控制台错误 |
| 对标账号 / 视频素材 / 生产素材库 | UI + API | 4 账号 / 251 视频 / 162 素材正确显示 |
| Qwen3-Embedding | `/v1/embeddings` | GPU，1024 维返回正常 |
| Qwen3-ASR + ForcedAligner | Web 转写接口 | 真实识别，29 段带时间戳 |
| Qwen3-TTS CustomVoice | 导出配音 | 合成成功，成片音轨 mean -19.4dB / max -3.8dB |
| 生产素材视觉分析 | `/api/production/visual-runs` | GPU 抽帧→LLM→V2 双索引，`done` |
| 向量检索 | `/api/production/raw-search` | 命中，score 0.7304 |
| 文案生成（含评审重试） | `/api/creative/sessions/{id}/tasks` | 3 篇 249 字草稿，整批复查通过 |
| 视频导出全链路 | `/api/video-projects/{id}/exports` | 1080×1920 H.264 + 48kHz AAC，54.77s，含字幕/配音/人脸贴纸 |
| 大模型连通性 | `/api/llm-settings/test` | `{"ok": true}` |
| 回归测试 | unittest 693 | 25 fail / 11 error / 10 skip，与基线逐条一致（零回归） |

## 追加的系统依赖

`fonts-noto-cjk`、`fonts-wqy-zenhei`、`fontconfig`、`sox`、`libsox-fmt-all`、`ffmpeg`。
字体别名写在 `~/.config/fontconfig/fonts.conf`，迁移到新机器时需要一并复制。

---

# 局域网访问配置（2026-12-09）

## 结论：需要两步，缺一不可

| 步骤 | 内容 | 在哪做 |
|---|---|---|
| ① 应用层放行 | 把用户实际浏览的 `host:port` 加进 `FASHION_ALLOWED_HOSTS` | **已完成** |
| ② 网络层发布 | 让宿主机把容器的 8788 映射到局域网 | **必须在宿主机** |

## 为什么需要 ①

`app/shared/network_access.py` 原本只信任 `local_hosts()`（loopback + 本机名 + 本机网卡地址）
与 `getsockname()`。运行在容器里时，`getsockname()` 返回的是 `172.19.0.2`，
**永远拿不到宿主机的 `192.168.0.133`**，所以即使宿主做了端口映射，
所有写操作仍会被 403 拒绝。实测：

```
Host=192.168.0.133:8788 -> 403   (修复前)
Host=8e31e7bcffbb:8788  -> 201   (容器名，在 local_hosts 里)
```

## ① 的做法

新增 `FASHION_ALLOWED_HOSTS`，逗号分隔，支持 `host` 或 `host:port`：

- `host:port` → 精确匹配该组合
- 仅 `host` → 该主机任意端口都放行

配置写在项目根 `.env.local`，由 `run.sh` 自动加载：

```bash
FASHION_ALLOWED_HOSTS=192.168.0.133:8788,127.0.0.1:8788,localhost:8788,127.0.0.1:18788
```

**安全性没有被削弱**：Host 仍必须是预置的已知值，且浏览器 `Origin` 必须与 `Host` 完全一致
（协议、主机、端口都要对得上），因此 DNS 重绑定与跨站请求依旧被拦。

新增测试 `tests/test_network_access_published.py`（10 项），覆盖：放行、未配置拒绝、
Origin 不匹配、端口绑定、仅主机名放行、多条目与空白、loopback 不受影响。

## ② 的做法（宿主机执行，任选其一）

容器完整 ID：`8e31e7bcffbbe10e39789835964e5572cab7d600029783b7bb9cb0286e5d8f0e`

**方式 A：给现有容器加映射（需重建容器，数据在 /home/chenming 里不受影响）**

```bash
# 1) 找到原来的启动方式，记录它的挂载与端口
docker inspect 8e31e7bcffbb --format '{{json .HostConfig.PortBindings}} {{json .HostConfig.Binds}}'

# 2) 提交为镜像再带新端口启动（保住容器内改动）
docker commit 8e31e7bcffbb stitchflow:lan
docker run -d --name stitchflow \
  -p 8788:8788 -p 2222:22 \
  -v <原来的数据挂载> \
  stitchflow:lan

# 3) 新容器里启动服务
docker exec -it stitchflow bash -lc 'cd ~/Stitchflow && ./start.sh'
```

**方式 B：不动容器，用 socat/iptables 转发（最快，无需重建）**

```bash
# 把宿主 8788 转发到容器 172.19.0.2:8788
sudo socat TCP-LISTEN:8788,fork,reuseaddr TCP:172.19.0.2:8788
# 或
sudo iptables -t nat -A PREROUTING -p tcp --dport 8788 -j DNAT --to-destination 172.19.0.2:8788
```

**方式 C：`docker-proxy` 已存在时直接补一条规则**

如果宿主机已有 `docker-proxy` 进程但没映射 8788，说明容器创建时就没写这条 `-p`，
只能走方式 A 或 B。

## 验证清单

宿主机改完后，在局域网任意一台机器上：

```bash
curl -I http://192.168.0.133:8788/                      # 期望 200
curl -s -o /dev/null -w '%{http_code}\n' \
  -X POST http://192.168.0.133:8788/api/creative/sessions \
  -H 'Content-Type: application/json' \
  -H 'Origin: http://192.168.0.133:8788' \
  -d '{"title":"lan-probe"}'                            # 期望 201
```

浏览器打开 `http://192.168.0.133:8788/`，点「新建」应能成功创建会话。

## 当前可用的访问方式（宿主机未改之前）

| 方式 | 地址 | 读写 |
|---|---|---|
| SSH 本地转发 | `http://127.0.0.1:18788` | **全部正常**（已加入白名单） |
| 容器内 | `http://127.0.0.1:8788`（gongsi 上） | 全部正常 |

SSH 转发命令：

```bash
ssh -N -L 18788:127.0.0.1:8788 -p 2222 chenming@192.168.0.133
```

## 注意

- 容器内 `AllowTcpForwarding local` 且 `GatewayPorts no`，**容器无法自建反向隧道**把端口暴露到宿主机，
  这条路走不通。
- 容器内的 `chenming` 没有宿主机 SSH 凭据，无法远程代宿主机操作。
