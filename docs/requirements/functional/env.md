# 功能需求：环境编排（ENV）

> 版本：v1.3 · 日期：2026-11-12 · 状态：生效
> 定位：组件编排、统一入口、门户与监控的功能需求；规格见 `../../what/environment.md`

### FR-ENV-001 Docker Compose 统一编排
- 状态: 生效 | 上层: UR-001, NFR-006 | 优先级: P0
- 描述: 全部服务由组件目录定义（`chronicler/components/<name>/compose.yml` + `plugin.yaml` 注册，ADR-0027）；supervisor 按 `autostart` 标记拉起，或由用户在首页工具面板按需部署。
- 验收: 组件 compose 校验通过（`docker compose --env-file .env -f <组件 compose.yml> config -q`）；autostart 标记的组件随 supervisor 启动自动拉起（FR-MGR-022）。

### FR-ENV-002 统一域名入口
- 状态: 生效 | 上层: UR-006 | 优先级: P0
- 描述: 所有 Web 系统经 Caddy 反代以 `*.localhost` 子域名访问。
- 验收: 浏览器访问 git/ci/sso/app 等子域名均可达对应服务。

### FR-ENV-003 统一门户导航
- 状态: 生效 | 上层: UR-006 | 优先级: P1
- 描述: 统一门户入口集成于 Chronicler 首页（分组卡片 + 实时状态 + 跳转链接，复用 tools 注册表）；独立 Homepage 服务已退役。管理操作（启停）仅 admin；导航入口全员可见。
- 验收: 登录 Chronicler 首页可见全部启用组件入口及实时状态；user 角色无启停按钮。

### FR-ENV-004 状态监控
- 状态: 生效 | 上层: NFR-004 | 优先级: P2
- 描述: Uptime Kuma 监控各服务健康状态并告警。
- 验收: 状态页展示核心服务存活；停掉任一服务后出现 down 告警。

### FR-ENV-005 SSO 统一认证
- 状态: 生效 | 上层: UR-006 | 优先级: P0
- 描述: Keycloak 提供 OIDC，预置 realm 与 dev/boss 组；Gitea、Outline、Manager 接入。
- 验收: 一次 Keycloak 登录可进入各子系统；组映射正确。

### FR-ENV-006 跨平台临时虚拟机能力
- 状态: 生效 | 上层: UR-002, NFR-003, NFR-006 | 优先级: P1
- 描述: Chronicler 通过统一组件能力管理隔离的临时测试 VM，平台后端可替换；首期支持 Linux 宿主的 KVM/libvirt，并限制为组件名称前缀和存储根下的派生资源。
- 验收: Linux/KVM 宿主可依次执行 probe、create、status/ip、destroy；每次 create 使用只读基础镜像的独立差分盘，destroy 后 VM 定义和该实例目录均不存在；非 Linux 平台返回明确的不支持结果而不执行变更。

### FR-ENV-007 统一门户管理临时虚拟机
- 状态: 生效 | 上层: UR-002, NFR-003 | 优先级: P1
- 描述: 管理员可在 Chronicler 统一门户执行虚拟机组件自述的受限生命周期操作，核心不得硬编码组件名、脚本路径或 VM 参数。
- 验收: admin 可从组件卡片执行环境检查、实例列表、创建、状态/IP 查询和销毁；普通用户看不到该组件；未声明操作、未知参数、非法构建 ID 与越界等待时间均在执行能力脚本前被拒绝；销毁要求二次确认并写入审计。

### FR-ENV-008 局域网单端口 Web 入口
- 状态: 生效 | 上层: UR-001 | 优先级: P0
- 描述: 用户通过同一局域网 IPv4 和端口，以路径访问已适配并发布的 Web 组件。
- 验收: 局域网客户端无额外 DNS 配置即可打开 Chronicler 和已发布组件，对外链接保留组件路径。

### FR-ENV-009 反向代理发布管理
- 状态: 生效 | 上层: UR-001 | 优先级: P0
- 描述: 管理员审阅组件路由、切换发布状态并查看加载结果。
- 验收: 普通用户无管理权限，路由修改产生审计，过期修改被拒绝，网关拒绝新配置时继续使用上一份配置。
