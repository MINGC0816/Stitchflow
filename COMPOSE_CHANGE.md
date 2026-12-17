# 给 clipflow-ssh-dev 的 ssh 服务加 8788 端口映射

## 影响边界

| 对象 | 影响 |
|---|---|
| `clipflow-ssh-dev-ssh-1` 容器 | **会重建**，dunyu 会话断开（已授权） |
| `/home` 数据 | **不受影响**，在 volume `clipflow-ssh-dev_home`（dunyu 73G + chenming 74G） |
| `clipflow-ubuntu-*` 四个容器 | **不碰**，用 `--no-deps` 只重建 ssh |
| Windows 宿主配置 | **不改**任何东西（netsh / 防火墙都不动） |
| Windows 上别人的服务 | 不受影响 |

## 为什么不用 docker build

你已执行的 `docker commit clipflow-ssh-dev-ssh-1 clipflow-ssh-dev:password-lan`
已经把当前容器的完整文件系统（含 ffmpeg / fonts-noto-cjk / sox）打成镜像，
**直接用它即可，不需要 docker build，也不需要联网装包。**

## 改动（2 行）

编辑 compose 文件里 `ssh` 服务：

```yaml
services:
  ssh:
    image: clipflow-ssh-dev:password-lan      # ① 换成 commit 出的镜像
    ports:
      - "192.168.0.133:2222:22"               # 原有，保持不动
      - "192.168.0.133:8788:8788"             # ② 新增
```

若原来是 `"2222:22"` 或 `${SSH_PORT}:22`，**保留原写法，只追加 8788 那行**。

## 执行（在 compose 文件所在目录）

```powershell
# 备份
Copy-Item docker-compose.yml docker-compose.yml.bak

# 只重建 ssh，不动 db/api/worker
docker compose up -d --no-deps ssh

# 确认端口
docker ps --filter name=clipflow-ssh-dev-ssh-1 --format "table {{.Names}}`t{{.Ports}}"

# 启动应用（容器重建后 Yes 不会自动跑）
docker exec -it clipflow-ssh-dev-ssh-1 bash -lc "cd ~/Stitchflow && ./start.sh"
```

## 验证

```powershell
curl.exe -s -o NUL -w "page:%{http_code}`n"  http://192.168.0.133:8788/
curl.exe -s -o NUL -w "write:%{http_code}`n" -X POST http://192.168.0.133:8788/api/creative/sessions -H "Content-Type: application/json" -H "Origin: http://192.168.0.133:8788" -d "{\"title\":\"probe\"}"
```
期望 `page:200` / `write:201`。

## 回滚

```powershell
Copy-Item docker-compose.yml.bak docker-compose.yml -Force
docker compose up -d --no-deps ssh
```

## 重建前基线（用于重建后核对数据未丢）

```
collections.db        37 tables   md5 125e6eef7b24eeba116e9f44df92bc10
content_workbench.db  15 tables   md5 d1c5905998360c9d0bd7cffe3119b026
reference_av.db       14 tables
production.db         21 tables
创作会话数            52
```
