# Runbook: 环境部署与初始化

> 版本：v1.6 · 日期：2026-12-03 · 状态：生效
> 适用：Windows / WSL2 / Linux，已装 Docker（可选底座）与 Python 3（supervisor）
> 克隆仓库需 `git clone --recurse-submodules`（ATR 子模块，ADR-0016）
> 关联：scripts/（up.sh / wire-sso.sh / verify*.sh / build-images.sh）、chronicler/scripts/install-service.sh；机制原理见 ../how/deployment.md；架构依据 ADR-0020/0021/0022/0023

## 目的

部署分两段，相互独立（ADR-0022：compose 栈降为可选底座，supervisor 为产品本体）：

1. **compose 底座（可选）**：为没有基础设施的团队提供 Gitea / Jenkins / Keycloak 等一体化环境；已有这些设施的团队可整段跳过。
2. **supervisor（Chronicler，产品本体）**：宿主侧进程，ADR-0020 起移出 Docker；v1 零外部服务依赖即可运行（SQLite + 本地账密，ADR-0023）。

## 一、首次 Web 初始化（推荐）

在仓库根目录执行；首次启动**不需要预先创建 `.env` 或管理员**：

默认数据根为仓库同级的 `AI-CICD-System-data/`。如需自定义，必须在首次启动前通过进程环境或 `.env`
设置绝对 `DATA_ROOT`；部署目录、其子目录及包含部署目录的祖先路径都会被拒绝。初始化页面只读展示
启动时确定的数据根，不能在线迁移。

1. 建虚拟环境并安装依赖（WSL/Linux）
   ```bash
   python3 -m venv chronicler/.venv
   chronicler/.venv/bin/pip install -r chronicler/requirements.txt
   ```
2. 启动唯一主入口
   ```bash
   chronicler/.venv/bin/python -m chronicler serve
   ```
   Windows 使用 `chronicler\.venv-win\Scripts\python.exe -m chronicler serve`。控制台会打印仅本机可见、
   带一次性引导码的 `/setup` 地址；不要转发该地址。
3. 在浏览器按八阶段向导完成预检、方案选择、配置、计划确认和部署。端口冲突是阻塞项；Windows 若
   `GITEA_SSH_PORT=2222` 落入系统排除区间，请按“常见问题”修改后重新检测。
4. 完成页出现后重启 Chronicler，使进程级配置生效；此后 `/setup` 仅管理员可访问。

中途关闭页面不会停止部署；重新打开控制台给出的地址可续接。失败后可重试失败步骤，若服务重启导致
尚未落盘的秘密丢失，则返回配置步骤重新输入并生成新计划。只有宿主本地管理员可显式重开引导：

```bash
chronicler/.venv/bin/python -m chronicler setup-recover
```

## 局域网单端口入口

1. 在自定义初始化方案启用 Nginx，填写服务器网卡的 IPv4 和统一 Web 端口。默认端口为 `8088`。已有实例在安装根的 `.env` 设置 `LAN_IP` 与 `LAN_HTTP_PORT` 后重启 Chronicler，从首页部署 Nginx。
2. 初次启用时，管理员从「反向代理」勾选要发布的组件并点击「应用路由」。存量 Jenkins 应先确认无运行任务，再通过工具面板重新部署，使其启用同一入口的 `/jenkins/` 和仅回环的维护端口。刷新看板应显示「Nginx 已加载配置」及探测结果。
3. 从另一台局域网设备打开入口和 Jenkins，检查登录、网页资源和作业链接。例如在 Linux 终端执行：

   ```bash
   curl --noproxy '*' -fsS http://192.168.50.240:8088/api/health
   curl --noproxy '*' -fsS -o /dev/null http://192.168.50.240:8088/jenkins/login
   ```

   这两个地址应返回成功响应。示例地址按机器实际 IP 和端口替换。

部署 MkDocs、Gitea 或 OpenProject 后，在同一页面勾选相应路由。分别验证
`/docs/` 的正文和样式、`/git/user/login` 的本地登录与 HTTP Git 克隆，以及
`/openproject/login` 的登录页与静态资源。Keycloak 登录按下面的 HTTPS 流程验证。

确认反代可达后，Linux 宿主可把 `CHRONICLER_HOST` 设为 Nginx 容器所用的宿主网关地址，重启后
`8600` 只接受宿主网关连接。通过 `docker exec aisystem-nginx-1 getent hosts host.docker.internal`
查看网关地址。反向代理本节使用 HTTP，供可信局域网使用。

回滚单条路由时取消勾选并再次应用。回滚整套入口时停止 Nginx，移除 `LAN_IP` 配置后重启 Chronicler，再用切换前的配置部署 Jenkins。组件数据仍使用原外置数据根。

## 局域网统一认证

Nginx 的 `/start/` 提供服务导航和公开家庭 CA 下载。只将公开根证书和对应的 SHA-256 指纹文本分别
保存为 `${DATA_ROOT}/private/nginx/public/home-ca.crt` 和 `fingerprint.txt`。指纹文件只写
冒号分隔的 32 字节十六进制指纹，例如用 `openssl x509 -in home-ca.crt -noout -fingerprint -sha256 | cut -d= -f2`
生成。访问设备应通过独立可信渠道核对指纹。下架下载时移走该公开证书和指纹文件。

1. 先完成 Chronicler 初始化并保留一个本地应急管理员。使用局域网 CA 签发含服务器 IP SAN 的证书，让客户端安装公开的 CA 根证书。把 `cert.pem`、`key.pem` 和 CA 的公开 `ca.pem` 放入外置 TLS 目录。CA 签发私钥单独保存。
2. 在宿主配置 `LAN_SCHEME=https`、`LAN_TLS_DIR=<绝对路径>`。重建 Nginx、Keycloak 和已发布组件以更新它们的对外网址。单端口保持原值。先发布 `/sso/` 并确认 HTTPS 发现文档的 issuer、授权和令牌地址都包含 `/sso/`。发布前必须更换或停用 realm 模板的演示账号。
3. 给 Chronicler 注册 OIDC 客户端，精确回调为 `https://<入口>/api/auth/oidc/callback`。配置 `CHRONICLER_PUBLIC_URL`、`CHRONICLER_AUTH_BACKEND=oidc`、`KC_PUBLIC_URL` 和 `KC_INTERNAL_URL`，并通过秘密库配置 `CHRONICLER_OIDC_SECRET`。公开 Keycloak URL 以 `/sso` 结尾。若令牌回源也用公开 HTTPS 地址，设置 `KC_HOST_HEADER=<入口主机和端口>` 和 `KC_CA_FILE=<外置 ca.pem 路径>`。
4. 先验证 Chronicler 登录，再设置 `LAN_SSO_REQUIRED=true` 并重启 Chronicler。用管理员账号重新应用原路由清单。切换前保留一份旧清单用于回滚。匿名浏览器应被引导登录，登录后可以访问已发布组件。Gitea 应复用同一浏览器中的 Keycloak 会话。入口认证不会替代 OpenProject 的应用账号。

回滚时将 `LAN_SSO_REQUIRED` 设置为 `false`，重启 Chronicler 并重新应用路由，让网关恢复为组件原有认证。保留服务器证书和客户端信任。

## 二、旧脚本过渡路径（暂保留）

已有 `.env` 的存量环境仍可使用以下路径；脚本将在 Web 初始化完成全部发布验收后回收：

1. `bash scripts/up.sh`：底座接线、SSO 接线和冒烟验证，不拉起 supervisor。
2. `bash scripts/build-images.sh`（Windows：`scripts\build-images.ps1`）：构建可选工具链镜像。
3. Chronicler 自身 OIDC 客户端接线（ADR-0047，栈就绪后执行一次；`<CHRONICLER_OIDC_SECRET>` 从秘密库管理页查看）：
   ```bash
   python -c "from chronicler.app import component_exec; print(component_exec.run_capability('oidc.py', ['upsert-client','chronicler','<CHRONICLER_OIDC_SECRET>','http://app.localhost','/api/auth/oidc/callback']))"
   ```
   老的 `scripts/wire-chronicler.sh` 在糊化 .env（ADR-0045）后已不可用（`source .env` 取到 VAULT: 占位）。

访问入口：无底座时直连 http://127.0.0.1:8600 ；两段并存时经 Caddy 访问
http://app.localhost （Caddy 已反代到 host.docker.internal:8600，caddy 服务带
`extra_hosts: host-gateway`）。

## 账号密码重置

忘记本地 admin 密码，或需要重置统一登录用户密码时，按
[账号密码重置手册](password-reset.md) 操作（含 Windows/WSL 终端菜单与 Web 管理员入口）。

## 验证

```bash
bash scripts/verify-chronicler.sh                    # supervisor 冒烟（直连 + 经 Caddy + 401 检查）
bash scripts/verify.sh && bash scripts/check-kc.sh   # 底座冒烟（仅在部署了底座时）
```

预期输出：verify-chronicler.sh 中 `/api/health` 返回 200、未登录访问受保护 API 返回 401、
app.localhost 经 Caddy 可达、`DOCKER-SOCK-OK`；各入口可达（域名清单见 ../what/environment.md）。

## 常见问题

| 现象 | 原因 | 处置 |
|------|------|------|
| WSL 中 curl 127.0.0.1 被代理拦截（2026-08 实测） | Clash http_proxy | 脚本一律 `curl --noproxy '*'`（权威清单见 AGENTS.md） |
| Keycloak 健康检查失败（2026-08 实测） | 健康端点在 9000 而非 8080 | 用 `http://localhost:9000/health` |
| `docker exec` Gitea CLI 报权限错（2026-08 实测） | Gitea CLI 拒绝 root | `docker exec -u git` |
| gitea 容器停在 Created、autostart 报 `ports are not available ... forbidden by its access permissions`（2026-09-01 实测） | Windows 排除端口区间覆盖 `GITEA_SSH_PORT`（本机 2180-2279 含 2222） | `netsh interface ipv4 show excludedportrange protocol=tcp` 查区间；`.env` 改 `GITEA_SSH_PORT` 到区间外，再在首页工具面板「部署」gitea；手工 Compose 必须显式传外置绝对 `DATA_ROOT` |
| 空闲约 60s 后容器全停（2026-08 实测） | WSL2 回收 VM | `.wslconfig` 设 `vmIdleTimeout=-1` |
| app.localhost 经 Caddy 访问 502 | supervisor 未启动或 Caddy 无 host-gateway | 先确认 `curl --noproxy '*' http://127.0.0.1:8600/api/health` 通；检查 compose 中 caddy 的 `extra_hosts` |
| 已初始化实例启动后进入 repair（2026-09-03） | 初始化关闭记录存在，但仓库根 `.env` 丢失 | 从备份恢复 `.env` 后重启；系统不会自动重开未认证引导入口 |
| 直接 `python -m chronicler serve` 后 `http://localhost:8600` 打不开，只有控制台打印的 `0.0.0.0:8600` 可访问（2026-09-03 实测） | 旧实现只监听 IPv4 `0.0.0.0`；部分客户端把 `localhost` 解析到 `::1` 后不回落，而 uvicorn 单独绑 `::` 在 Windows 又默认纯 IPv6 | 用当前代码重启（默认已双栈监听 `0.0.0.0` + `[::]`，见 chronicler/app/serving.py）；重启后 `localhost`/`127.0.0.1`/`[::1]` 均可达，健康检查 `curl --noproxy '*' http://127.0.0.1:8600/api/health` |

## 2026-09-04 初始化故障中断记录

本次 Windows Docker Desktop 初始化运行 `run_id=1` 已失败结束，无活动运行需要取消；不要清理
`data/`，后续应从同一失败运行重试。中断时 Postgres、Redis、Caddy、terminal-runtime、Keycloak、
MkDocs、Sshwifty、Uptime Kuma 和 Gitea 已运行，Outline 因配置错误退出，OpenProject 尚在启动检查中。

已定位并写入代码、但仍需完整回归的修复：

1. 并行组件首次部署会同时创建 `aisystem` 网络并产生 409；Compose 调用现已串行化，所有组件改为
   显式使用同一个外部默认网络，避免各自落入 `aisystem_default`。
2. terminal-runtime 原构建上下文指向组件目录，无法复制仓库根的 `third_party/terminal-runtime-skill`；
   现改用仓库根上下文，并向 BuildKit 传递 Docker/系统代理。镜像已成功构建并健康运行。
3. 部署失败原先只记录“请查看 Docker 日志”；初始化执行器现保留经过秘密脱敏的 Compose 尾部错误。
4. Gitea hook 明确报错 `name is reserved [name: admin]`；组件字段现禁止保留名 `admin`，恢复时须将
   `GITEA_ADMIN_USER` 改回 `gitea_admin` 或其它合法名称后重新生成计划。
5. Outline 日志明确报错 `SECRET_KEY must be a hexadecimal number`；两个长期加密字段现改为生成并校验
   64 位十六进制值。由于旧秘密已写入 `.env`，恢复时必须在配置页重新生成这两个字段并生成新计划。

恢复验证顺序：先重启 Chronicler 载入当前代码；修正 Gitea 用户名和两个 Outline 密钥；重新生成计划；
确认 `docker network inspect aisystem` 中各目标容器均已连接；再点击失败页“重试失败步骤”。若 OpenProject
仍未健康，先执行 `docker logs --tail 200 aisystem-openproject-1`，不要在未知状态下反复创建新运行。

## 回滚

```bash
# 底座：保留数据（数据在外置 ${DATA_ROOT}/ 下，停止不影响）
# 在 Chronicler 首页工具面板停止组件（或 docker stop aisystem-<name>-1）；无根 compose，无 docker compose down
# supervisor：先停服务（若注册了 systemd 用户服务）
systemctl --user stop chronicler && systemctl --user disable chronicler
# 彻底清空属于不可恢复运维，不由初始化向导提供；先按 backup-restore.md 留底，
# 再停服务并人工核对外置 DATA_ROOT，禁止以部署目录或未展开变量作为删除目标。
```
