# 环境规格（组件服务与域名契约）

> 版本：v1.4 · 日期：2026-12-03 · 状态：生效
> 定位：环境对外可见的规格与契约——服务清单、域名、启停契约、资源分档；内部机制见 ../how/deployment.md
> 关联需求：FR-ENV-001 ~ FR-ENV-007、NFR-003、NFR-006、NFR-008、NFR-009

## 1. WHY

环境需要对用户与 Agent 暴露稳定的访问契约（域名、账号、可见性），契约变动会影响所有入口文档与接线脚本。

## 2. WHAT

### 2.1 服务清单与域名契约

| 组件 | 域名 | 启停 | 默认账号 |
|------|------|------|---------|
| Chronicler（supervisor） | http://app.localhost（`http://localhost` 同义别名） | 主入口 `python -m chronicler serve`（缺 .env 提示退出，ADR-0029） | 本地账密（create-admin）或 Keycloak OIDC |
| Caddy 统一入口 | -（反代） | autostart | - |
| Gitea | http://git.localhost | autostart | 初始化钩子创建管理员（秘密库 `gitea/GITEA_ADMIN_*`） |
| Jenkins | http://ci.localhost | autostart | 秘密库 `jenkins/JENKINS_ADMIN_*`（ADR-0045，.env 仅存 VAULT: 引用） |
| Keycloak | http://sso.localhost/admin | autostart | 秘密库 `keycloak/KEYCLOAK_ADMIN*` |
| PostgreSQL / Redis | -（内部） | autostart | 秘密库 `postgres/POSTGRES_*` |
| Outline 知识库 | http://kb.localhost | 按需部署 | Keycloak 登录（预置 boss/dev） |
| MkDocs 文档站 | http://docs.localhost | 按需部署 | - |
| OpenProject | http://req.localhost | 按需部署 | 首启创建管理员 |
| Uptime Kuma | http://status.localhost | 按需部署 | 首启创建管理员 |
| Qdrant | http://vectors.localhost/dashboard | 按需部署 | - |
| Ollama | http://llm.localhost | 按需部署 | - |
| noVNC 浏览器 | http://browser.localhost | 按需部署 | - |
| terminal-runtime (ATR) | http://term.localhost/ui | 按需部署（可选沙箱，ADR-0021） | - |
| SSHwifty Web 终端 | http://ssh.localhost | 按需部署（P0，ADR-0030） | 秘密库 `sshwifty/SSHWIFTY_SHAREDKEY` |
| 临时测试 VM | 无 Web 入口 | 按需创建并在任务结束销毁 | cloud-init 专用 SSH key |

> `*.localhost` 在现代浏览器自动解析到 127.0.0.1；不生效时写 hosts。

### 2.2 启停契约

根 docker-compose.yml 与 profile 已废除（ADR-0027）：组件 `plugin.yaml` 的 `autostart: true` 标记随 supervisor 启动自动拉起（FR-MGR-022），其余组件在首页工具面板按需部署/启停（admin；普通用户只读）。重负载组件（Android 构建、本地模型等）默认不自启（NFR-003）。

### 2.3 SSO 契约

Keycloak 预置 realm：组 `dev` / `boss`；token 的 `groups` claim 为各系统的角色映射依据。Chronicler 客户端经 Keycloak 组件的 `oidc.py` 能力注册（可选 OIDC 后端，ADR-0023/ADR-0047）。

### 2.4 资源分档（NFR-003）

| 场景 | CPU | 内存 | 磁盘 | 说明 |
|------|-----|------|------|------|
| 最小（autostart 核心，无 Android 构建） | 4C | 8 GB | 60 GB | Gitea+Jenkins+门户 |
| 推荐（含 Node/C++ 构建、知识库全量） | 8C | 16 GB | 150 GB | 日常团队使用 |
| 完整（含 Android 编译、本地 embedding） | 16C | 32 GB+ | 300 GB+ SSD | Android 构建建议独立节点或夜间构建 |

### 2.5 数据持久化契约（NFR-008、NFR-009）

- **部署与数据物理分离 + public/private/workspace 三层**（ADR-0012/0026/0054）：默认数据根是部署目录同级的 `<部署目录名>-data`，配置值不得等于、位于或包含部署目录；`public/` 为组件交换区，`private/<组件名>/` 仅挂载声明者，`workspace/` 存可由 git 重建的工作区。组件业务数据只用显式 bind mount，Compose 不提供仓库内 `./data` 兜底；升级只重建程序与容器，不动数据根。
- **Git 为事实源**（ADR-0013）：可文本化数据（配置、文档、需求、Prompt、报告、知识、任务元数据）以 Git 仓库为事实源；DB（Postgres 各库）与二进制数据（向量索引、镜像、构建产物）仅作可重建/可导出的运行时层。
- **备份**（ADR-0015/0027）：`python -m chronicler backup` 组件化编排（组件 `hooks/backup.py` 声明自身覆盖范围），操作见 ../runbooks/backup-restore.md。

### 2.6 宿主能力组件契约（FR-ENV-006、FR-ENV-007）

宿主能力组件使用 `driver: external`，不伪装为 Docker 服务。虚拟机组件公开稳定动作：
`probe`、`list`、`create <build-id>`、`status <build-id>`、`ip <build-id>`、`destroy <build-id>`；响应最后一行是
含 `ok`、`platform`、`backend` 的 JSON。`build-id`、VM 名称前缀和存储根共同构成资源边界。

组件可在 `plugin.yaml.actions` 自述管理员操作：操作 ID/标签、能力脚本、固定参数模板、字段类型与约束、超时和
危险标记。统一门户按声明生成表单；服务端只接受声明字段，将值代入完整占位参数后按组件名执行能力。客户端
不得提交脚本名、任意命令或声明外参数。危险操作在页面二次确认，所有执行通过统一能力审计记录且不记录参数值。

当前仅 `platforms: [linux]`，后端为 KVM/libvirt。未来 Windows 后端应保持相同动作和响应语义，内部改用
Hyper-V；平台不支持、宿主依赖缺失或权限不足时必须在 `probe` 阶段失败，禁止部分创建。平台后端选择见
[ADR-0052](../adr/0052-platform-vm-backends.md)，Linux 操作见 [VM Runbook](../runbooks/vm-linux.md)。

### 局域网单端口 Web 入口（FR-ENV-008、FR-ENV-009）

[ADR-0055](../adr/0055-nginx-lan-path-ingress.md) 定义路径发布模式。Chronicler 位于根路径，Jenkins 位于
`/jenkins/`，MkDocs 位于 `/docs/`，Gitea 位于 `/git/`，OpenProject 位于 `/openproject/`。
HTTPS 模式下可发布位于 `/sso/` 的 Keycloak。网关统一认证与应用原生认证的边界见
[ADR-0056](../adr/0056-lan-gateway-sso.md)。
未具备发布条件的组件在反向代理看板显示原因。

## 3. HOW

编排与部署机制见 ../how/deployment.md；组件目录（compose.yml + plugin.yaml）是可执行事实源（ADR-0027）。
