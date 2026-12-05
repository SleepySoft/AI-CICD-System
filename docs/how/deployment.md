# 部署与交付机制

> 版本：v1.5 · 日期：2026-12-03 · 状态：生效
> 定位：环境的交付形态与部署机制（WHY/WHAT 摘要见 ../why/vision.md、../what/environment.md）；操作步骤见 ../runbooks/deploy.md
> 关联需求：FR-ENV-006、FR-ENV-007、NFR-003、NFR-004、NFR-006

## 1. WHY / WHAT 摘要

产品本体是宿主侧 supervisor（Chronicler，ADR-0020/0022），容器栈为可选底座；容器栈事实源是组件目录
`chronicler/components/<name>/`（compose.yml + plugin.yaml，ADR-0027），WSL/VM 镜像只是封装。
服务清单、域名、启停契约、资源分档等见 ../what/environment.md。

## 2. HOW

### 2.1 交付形态

```
仓库根/
├── .env.example            # 全部可调参数（首要依赖：启动前须 cp 为 .env 并编辑 *_change_me）
├── chronicler/             # 产品本体：supervisor（主入口 `python -m chronicler serve`）
│   ├── app/                # FastAPI + SQLite + 组件注册表/生命周期（tools.py）
│   └── components/<name>/  # 组件目录：plugin.yaml + compose.yml（+ SKILL.md/hooks/）
├── images/                 # 各工具链 Dockerfile
└── scripts/                # 构建/接线/验证脚本
    ├── up.sh               # 底座接线（前置校验 .env 与 supervisor 健康；不拉起 supervisor）
    ├── wire-sso.sh / wire-chronicler.sh
    └── verify*.sh / check-kc.sh
```

WSL/VM 封装**复用同一组件定义**，不允许出现独立配置副本（NFR-006）。

部署目录只包含程序、声明和 `.env`；所有运行数据统一位于外置 `DATA_ROOT`。未配置时默认取部署目录
同级的 `<部署目录名>-data`，任何等于、位于或包含部署目录的路径都在启动、初始化保存和计划阶段被拒绝。
Chronicler 私有数据、public、workspace、备份及组件 bind mount 均从该根派生；VM 私钥使用独立外置
`<部署目录名>-secrets`，不落 data（ADR-0054）。

### 2.2 启动与接线机制

1. 前置：仓库根 `.env` 存在（`cp .env.example .env` 并编辑所有 `*_change_me`）；主入口 serve 会校验，缺失即提示并退出（ADR-0029）。
2. 启动 supervisor（唯一入口）：`python -m chronicler serve`（或 systemd 用户服务，install-service.sh）；启动钩子按 `plugin.yaml` 的 `autostart` 标记拉起组件（FR-MGR-022），dockerd 未就绪时每 20s 重试至多 10 分钟。
3. 组件拉起：容器存在→`start`；不存在→组件 `hooks/deploy.py`（若提供）否则由 Chronicler 注入已校验的绝对 `DATA_ROOT` 后执行 Compose（ADR-0027/0054）；缺少数据根时 Compose 直接失败。Keycloak 健康端点在 **9000** 端口。
4. 接线脚本完成运行时注册：`wire-sso.sh`（Gitea↔Keycloak + Gitea 管理员）、`wire-chronicler.sh`（可选 OIDC 后端）。
5. 验证脚本冒烟：`verify.sh`（环境）、`verify-chronicler.sh`（supervisor）、`check-kc.sh`（Keycloak）。

### 2.3 启停契约（替代旧 profile 机制）

根 docker-compose.yml 与 profile 已废除（ADR-0027）。启停由组件注册表统一管理：`autostart` 标记决定是否随 supervisor 启动；用户在首页工具面板按需部署/启停非自启组件（admin），普通用户只读。重负载组件（Android 构建、本地模型等）默认不自启（NFR-003）。

### 2.4 安装器（规划）

aisys-installer（Python/Textual TUI + FastAPI 管理页）：环境探测 → 组件勾选 → 域名/端口/管理员/LLM Key 收集 → 分步部署（失败给原因与修复建议，断点续装）→ 冒烟测试 → 打印访问清单。

### 2.5 宿主能力组件

`driver: external` 表示能力由宿主提供，不存在可由 Chronicler 启停的容器。初始化器跳过 Docker deploy/ready，
由组件自己的 initialize hook 在 configure/verify 阶段检查宿主依赖。核心只理解 driver 和 hook 契约，不包含
KVM、Hyper-V 或组件名称分支。

管理员门户通过 `plugin.yaml.actions` 渲染声明式操作。`routers/tools.py` 只接收 action ID 与字段值，
`tools.run_component_action` 完成白名单、类型、范围和正则校验，再由 `component_exec.run_component_capability`
按组件目录锁定脚本执行。参数模板只允许完整 `{field}` 占位，不支持 shell、拼接表达式或客户端指定脚本。

虚拟机组件结构：

```text
components/virtual-machines/
├── plugin.yaml / setup.yaml   # Linux 平台和资源配置声明
├── SKILL.md                   # Agent 的安全调用说明
└── hooks/
    ├── vm.py                  # 稳定 CLI/JSON 契约与平台分派（含安全范围内实例列表）
    ├── linux_libvirt.py       # KVM/libvirt 实现
    └── initialize.py          # 初始化时只读 probe
```

Linux 每次 `create` 在固定存储根下创建 qcow2 差分盘与 cloud-init seed，通过 `virt-install` 定义并启动 VM；
`destroy` 只接受合法 build-id，反向校验名称前缀和实例目录后销毁定义及派生目录。组件不自动执行 apt 或提权，
默认 Linux 基线为 Ubuntu 24.04 LTS；宿主准备由 runbook 脚本显式完成。未来 Windows 后端进入同一组件并复用
`vm.py` 契约，不复制 CI 流程。

### 受管路由加载

反代组件使用 Docker 内部 DNS 查找已声明的上游，并通过宿主网关访问 Chronicler。
发布 API 以文件版本做并发检查，把受管清单原子写入 `${DATA_ROOT}/private/nginx/routes`。
Nginx 容器验证候选配置并热加载。看板对比实际生效的版本与清单，并探测已发布入口。
组件可声明上游是否需要保留前缀。Gitea 去掉前缀时转发原始 URI，保留转义字符和查询参数。
MkDocs 页面使用浏览器沙箱，以隔离报告和文档内的脚本。依赖同源存储或请求的增强功能可能受限。
开启入口认证后，Nginx 在转发应用请求前通过内部子请求验证 Chronicler 会话和角色。
身份提供方参与登录流程，其路由保持可达。应用上游请求剔除 Chronicler 的会话和引导 Cookie。
Keycloak 的 HTTP 根路径也设置为 `/sso`，使公开发现文档和内网回源路径一致。
Chronicler 关闭通用访问日志，避免回调查询中的授权码写入启动日志，操作审计仍由应用记录。

## 3. 决策与备选

| 决策点 | 选择 | ADR |
|--------|------|-----|
| 运行拓扑 | 宿主侧 supervisor，跟随 dockerd 同环境 | ../adr/0020-manager-out-of-docker-supervisor.md |
| 产品定位 | Chronicler supervisor + 可选底座 | ../adr/0022-product-positioning-chronicler.md |
| 组件形态 | 组件目录自包含 + 钩子契约 | ../adr/0027-component-directory-hooks.md |
| 启动入口 | 主入口 serve 前置校验 .env，缺失即退出；up.sh 只做底座接线 | ../adr/0029-supervisor-single-entry-env-prereq.md |
| 反向代理 | Caddy（自动 HTTPS、配置极简） | 无（无被认真考虑的备选，未达 ADR 阈值） |
| 临时 VM 平台 | 统一契约 + 平台后端；首期 Linux/KVM | ../adr/0052-platform-vm-backends.md |
