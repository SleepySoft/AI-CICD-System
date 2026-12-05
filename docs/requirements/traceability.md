# 追溯矩阵

> 版本：v1.17 · 日期：2026-11-12 · 状态：生效
> 定位：需求 ID ↔ 设计章节 ↔ 实现位置 ↔ 验证手段。Agent 做 gap 分析的输入；改代码必须同步本表。

## 功能需求（FR）

| 需求 ID | 标题 | 设计章节 | 实现位置 | 验证 |
|---------|------|---------|---------|------|
| FR-ENV-001 | Compose 统一编排 | what/environment.md §服务清单 | chronicler/components/*/compose.yml（组件化部署定义，ADR-0027；无根 compose） | `python -m chronicler test` |
| FR-ENV-002 | 统一域名入口 | what/environment.md §域名契约 | chronicler/components/caddy/Caddyfile | scripts/verify.sh |
| FR-ENV-003 | 统一门户导航 | what/environment.md §服务清单 | chronicler 首页（tools.yaml 注册表驱动，Homepage 已退役） | CI 沙箱（python -m chronicler sandbox，可达+认证探针）+ 人工抽查 |
| FR-ENV-004 | 状态监控 | what/environment.md §服务清单 | chronicler/components/uptime-kuma/ | 人工：Uptime Kuma 面板 |
| FR-ENV-005 | SSO 统一认证 | what/environment.md §局域网单端口 Web 入口；ADR-0056 | components/keycloak/ + app/routers/oidc.py + components/nginx/ | scripts/check-kc.sh；test_oidc_replay.py；runbooks/deploy.md §局域网统一认证 |
| FR-ENV-006 | 跨平台临时虚拟机能力 | what/environment.md §宿主能力组件契约；how/deployment.md §宿主能力组件 | chronicler/components/virtual-machines/（Linux/KVM 后端） | `python -m unittest chronicler.tests.test_vm_component`；docs/runbooks/vm-linux.md |
| FR-ENV-007 | 统一门户管理临时虚拟机 | what/environment.md §宿主能力组件契约；how/deployment.md §宿主能力组件 | components/virtual-machines/plugin.yaml + app/component_exec.py + app/tools.py + routers/tools.py + static/ | `python -m unittest chronicler.tests.test_component_actions chronicler.tests.test_component_exec chronicler.tests.test_vm_component`；docs/runbooks/vm-linux.md |
| FR-ENV-008 | 局域网单端口 Web 入口 | what/environment.md §局域网单端口 Web 入口 | chronicler/components/nginx/、jenkins/、mkdocs/、gitea/、openproject/ | test_ingress.py；按 runbooks/deploy.md 验证 |
| FR-ENV-009 | 反向代理发布管理 | how/deployment.md §受管路由加载 | app/ingress.py、routers/ingress.py、routers/auth.py | chronicler/tests/test_ingress.py |
| FR-CI-001 | push 自动触发流水线 | how/images-toolchain.md | chronicler/components/jenkins/（chronicler-selftest 流水线，GitHub SSH 直拉 + pollSCM 兜底） | 人工：push 后观察 Jenkins 新构建 |
| FR-CI-002 | 一次性容器内构建 | how/images-toolchain.md | chronicler/components/jenkins/（inbound agents） | 人工：构建日志 |
| FR-CI-003 | Allure 报告归档 | how/images-toolchain.md | chronicler/components/jenkins/（allure-jenkins-plugin） | 人工：Jenkins 报告页 |
| FR-CI-004 | Jenkins 配置即代码 | how/images-toolchain.md | chronicler/components/jenkins/casc.yaml + plugins.txt | 重建 Jenkins 容器 |
| FR-IMG-001 | C/C++ 工具链镜像 | how/images-toolchain.md | images/toolchain-cpp/ | scripts/build-images.sh |
| FR-IMG-002 | Android 工具链镜像 | how/images-toolchain.md | images/toolchain-android/ | scripts/build-images.sh |
| FR-IMG-003 | Node 工具链镜像 | how/images-toolchain.md | images/toolchain-node/ | scripts/build-images.sh |
| FR-IMG-004 | Python 测试镜像(Miniforge) | how/images-toolchain.md | images/test-python/ | scripts/build-images.sh |
| FR-IMG-005 | 浏览器自动化镜像 | how/images-toolchain.md | images/browsers/ | scripts/build-images.sh |
| FR-INIT-001 | 首次启动进入受限引导 | what/initialization.md §生命周期与可见性 | chronicler/app/main.py + initialization/lifecycle.py + security.py | chronicler/tests/test_initialization.py（受限 API、引导码） |
| FR-INIT-002 | 分步向导与状态恢复 | what/initialization.md §八阶段用户流程 | chronicler/app/initialization/static/ + store.py | chronicler/tests/test_initialization.py（草稿持久化）；人工刷新续接 |
| FR-INIT-003 | 环境预检 | what/initialization.md §八阶段用户流程；ADR-0054 | chronicler/app/data_paths.py + initialization/preflight.py、router.py、planner.py | `test_data_paths.py` + CICD 层1（目录重叠/运行期切换拒绝）；人工：Docker/端口故障注入 |
| FR-INIT-004 | 部署方案与依赖解析 | what/initialization.md §部署方案契约 | chronicler/app/initialization/planner.py + static/setup.js | chronicler/tests/test_initialization.py（依赖闭包/仅依赖组件/环/稳定摘要） |
| FR-INIT-005 | 配置收集与秘密保护 | what/initialization.md §组件 setup.yaml 契约、§计划与运行模型、§安全与错误呈现 | chronicler/app/initialization/catalog.py + config_store.py + router.py + static/setup.js | chronicler/tests/test_initialization.py（秘密元数据、一次性导出/口令不入下载文件、不回显、换行注入、DB 扫描） |
| FR-INIT-006 | 可审阅执行计划 | what/initialization.md §计划与运行模型 | chronicler/app/initialization/planner.py + orchestrator.py | chronicler/tests/test_initialization.py（输入摘要、陈旧计划拒绝） |
| FR-INIT-007 | 批量执行与实时进度 | what/initialization.md §执行语义 | chronicler/app/initialization/orchestrator.py + router.py（SSE） | 单测全量通过；真实组件批量部署按部署 runbook 验收 |
| FR-INIT-008 | 幂等重试与中断续接 | what/initialization.md §执行语义 | chronicler/app/initialization/store.py + orchestrator.py | 单测全量通过；进程强停续接为发布前黑盒项 |
| FR-INIT-009 | 组件自描述初始化契约 | what/initialization.md §组件 setup.yaml 契约 | chronicler/components/*/plugin.yaml + setup.yaml + hooks/initialize.py | chronicler/tests/test_initialization.py（15 个声明、核心无组件名边界）；容器 hook 由部署验收 |
| FR-INIT-010 | 初始化完成与环境设置中心 | what/initialization.md §生命周期与可见性 | chronicler/app/initialization/lifecycle.py + security.py + router.py | chronicler/tests/test_initialization.py（关闭与凭据重放） |
| FR-INIT-011 | 初始化记录与诊断 | what/initialization.md §计划与运行模型 | chronicler/app/initialization/store.py + router.py | 人工：history、SSE 与脱敏 diagnostics API |
| FR-INIT-012 | 恢复式重新初始化（旧数据保留与收敛，ADR-0039） | what/initialization.md §生命周期与可见性 | chronicler/app/initialization/config_store.py + orchestrator.py + preflight.py + scripts/reset-initialization.py | 单测（秘密留空保持）；人工：旧数据环境重跑初始化验收 |
| FR-INIT-013 | 秘密再导出与重置（按类型分级，ADR-0040/0051） | what/initialization.md §安全与错误呈现 | chronicler/app/vault/ + chronicler/app/initialization/config_store.py + router.py | chronicler/tests/test_vault.py（轮换/删除/降级/force 导入保护及保存失败）；人工：密钥再导出与口令重置验收 |
| FR-INIT-014 | 秘密加密快照与主密钥恢复（ADR-0041） | what/initialization.md §计划与运行模型；how/secrets-vault.md | chronicler/app/vault/（crypto+store+sync+exporter）+ scripts/vault-inspect.py | chronicler/tests/test_vault.py（快照无明文/错误密钥解密失败/重建一致/锁定与解锁/交接确认/persist 双写/导入与漂移） |
| FR-INIT-015 | 文件型秘密统一管理（签名证书/keystore，ADR-0042） | what/initialization.md §计划与运行模型 | chronicler/app/vault/（kind=file）+ scripts/vault-inspect.py | chronicler/tests/test_vault.py（文件恢复逐字节一致）；人工：过期告警与 CI 注入验收 |
| FR-INIT-016 | 秘密作用域分权与审计（ADR-0043） | what/initialization.md §安全与错误呈现 | chronicler/app/initialization/ + app 用户与审计 | 单测（越权拒读/审计脱敏/包口令）；人工：授权收回与分发包验收 |
| FR-INIT-017 | 接收者密钥体系与提交即加密（ADR-0044） | what/initialization.md §安全与错误呈现 | chronicler/app/initialization/（接收者登记/集合加解密） | 单测（集合外私钥不可解/免私钥提交/增补接收者重加密） |
| FR-INIT-018 | 配置变更与运行时初始化审计 | what/initialization.md §统一审计；runbooks/audit-log.md | chronicler/app/auditing.py + routers/audit.py + vault/ + initialization/ + main.py | chronicler/tests/test_vault.py、test_initialization.py、test_component_exec.py（权限/分页/指纹/来源/失败脱敏/运行关联） |
| FR-INIT-019 | 组件与工作区版本差异检测 | what/initialization.md §版本差异检查 | chronicler/app/compatibility.py + projects.py + routers/config.py + __main__.py | chronicler/tests/test_compatibility.py；`python -m chronicler check` |
| FR-KB-001 | Markdown vault 事实源 | what/knowledge.md §分区规范 | 已废弃（知识改由 shadow 仓/全局资产库承载，ADR-0028/FR-MGR-013/014） | - |
| FR-KB-002 | 来源分区与标注 | what/knowledge.md §frontmatter 契约 | 已废弃（同上，分区约定将迁入 shadow 仓结构） | - |
| FR-KB-003 | 语义检索（Qdrant） | what/knowledge.md §索引契约 | chronicler/components/qdrant/ | 人工：MCP 语义查询 |
| FR-KB-004 | Outline 分级可见 | what/knowledge.md §索引契约 | chronicler/components/outline/ + chronicler/components/keycloak/ | 人工：dev/boss 登录比对 |
| FR-REQ-001 | 需求条目化机器可读 | what/req-mgmt.md | docs/requirements/（本目录）+ Sphinx-Needs(规划) | 本文件自检 |
| FR-REQ-002 | 追踪矩阵自动生成 | what/req-mgmt.md | Sphinx-Needs(规划) | 待实现 |
| FR-REQ-003 | 需求管理界面 | what/req-mgmt.md | chronicler/components/openproject/ | 人工：OpenProject |
| FR-MGR-001 | 工具总览面板 | what/manager.md §前端页面 | chronicler/app/tools.py + chronicler/config/tools.yaml | scripts/verify-chronicler.sh |
| FR-MGR-002 | Agent 终端 | what/manager.md §前端页面 | chronicler/components/terminal-runtime/（可选隔离沙箱，ADR-0021） | 人工：部署 terminal-runtime 后访问 term.localhost/ui |
| FR-MGR-003 | 代码源管理 | what/manager.md §数据模型 | chronicler/（M2 规划） | 待实现（M2） |
| FR-MGR-004 | 任务多方式触发 | what/manager.md §数据模型 | chronicler/（M2-M3 规划） | 待实现（M3） |
| FR-MGR-005 | 一切皆 Run | what/manager.md §数据模型、§Shadow 治理准备与认知任务完成 | chronicler/app/runner.py（Prompt name/version/hash；source 全文/sealed 不落明文；状态悬挂扫描；认知状态与本次运行记录校验）+ chronicler/app/tasks.py | 单测 test_runtime_profile、test_text_encoding；人工查看 Run「提示词」与悬挂状态 |
| FR-MGR-006 | SSE 实时日志 | what/manager.md §API 概要 | chronicler/（M2 规划） | 待实现（M2） |
| FR-MGR-007 | 内置任务与正式 Prompt | what/manager.md §任务类型框架 | chronicler/app/registry.py（2 任务→2 Prompt 映射）+ chronicler/assets/prompts/（2 正式 Prompt）+ tasks.py + routers/config.py（ADR-0050） | `python -m unittest chronicler.tests.test_prompts`；启动迁移保留历史 Run；页面显示 2 个正式任务和 Prompt |
| FR-MGR-008 | 报告分级可见 | what/manager.md §权限规格 | chronicler/（M3 规划） | 待实现（M3） |
| FR-MGR-009 | 待审闭环 | what/manager.md §Git 发布与审核契约 | chronicler/（M4 规划；ADR-0033） | 待实现（M4）：创建 PR 后在审核页查看 diff 并批准/驳回 |
| FR-MGR-010 | CI 结果消费 | what/manager.md §数据模型 | chronicler/app/runner.py _ci_context（最小实现：快照记录同期构建） | 人工：Run 快照含 ci_context |
| FR-MGR-011 | Prompt 库版本化 | what/manager.md §数据模型 | chronicler/（M3 规划） | 待实现（M3） |
| FR-MGR-012 | 项目全景仪表盘 | what/manager.md §前端页面 | chronicler/（M3 规划） | 待实现（M3） |
| FR-MGR-013 | 项目影子库 | what/manager.md §Shadow 治理准备与认知任务完成；how/manager-architecture.md §2 | chronicler/app/projects.py（ensure_shadow_repo + 旧仓增补迁移）+ runner._commit_shadow（ADR-0028） | test_shadow_template.py（保留旧内容/幂等/拒绝部分治理与脏仓/阻止 git 逃逸）；test_text_encoding.py（认知完成校验） |
| FR-MGR-014 | 全局资产库 | what/manager.md §Git 发布与审核契约 | chronicler/（M4 规划；ADR-0033） | 待实现（M4）：项目经验提升产生全局库 PR，审核合并后进入默认分支 |
| FR-MGR-015 | 资源能力注入（skill 化） | what/manager.md §契约要点 | chronicler/app/registry.py（injectable_components）+ chronicler/components/\<name\>/SKILL.md（ADR-0024/0025） | 人工：触发 Run 后查 prompt 快照含 SKILL 路径 |
| FR-MGR-016 | 任务来源适配与降级 | what/manager.md §任务类型框架 | chronicler/（M3 规划） | 待实现（M3） |
| FR-MGR-017 | 分角色鉴权与可插拔鉴权后端 | what/manager.md §权限规格 | chronicler/app/auth.py + routers/users.py + routers/oidc.py（local/oidc 双后端，ADR-0023） | scripts/verify-chronicler.sh（401）；scripts/wire-chronicler.sh（oidc 接线） |
| FR-MGR-018 | 全局组件配置 | what/manager.md §数据模型 | chronicler/config/components.yaml + chronicler/app/registry.py | 人工：改 enabled 后观察 prompt 注入变化 |
| FR-MGR-019 | Agent harness 登记（命令模板） | what/manager.md §数据模型 | chronicler/config/harness.yaml + chronicler/app/registry.py + chronicler/app/routers/config.py + chronicler/app/runner.py + chronicler/app/tasks.py + chronicler/app/db.py（ADR-0021） | 人工：配置页增删改 harness 并触发 Run（agent-onboarding.md） |
| FR-MGR-020 | 工程实体与配置覆盖 | what/manager.md §数据模型 | chronicler/app/projects.py + chronicler/config/settings.yaml（全局默认 harness）+ chronicler/app/tasks.py + chronicler/app/db.py（任务级 harness/cwd 覆盖） | 人工：建工程+覆盖项触发 Run；配置页切全局默认后触发；任务级覆盖生效 |
| FR-MGR-021 | 工程分析策略配置 | what/manager.md §任务类型框架 | chronicler/（M3 规划） | 待实现（M3） |
| FR-MGR-022 | 组件生命周期管理 | what/manager.md §前端页面 | chronicler/app/tools.py + chronicler/components/（ADR-0027） | 人工：自启开关重启验证/日志/详情/一键部署 |
| FR-MGR-023 | 组件自检 | chronicler/app/testing.py | chronicler/app/testing.py + 组件 hooks/test.py | CI：Jenkins chronicler-selftest（push 触发）；本地 `python -m chronicler test [--deploy]` |
| FR-MGR-024 | 人机 Web 终端（Human Terminal） | what/manager.md §前端页面 | chronicler/components/sshwifty/（P0，ADR-0030）+ chronicler/app/terminal（P1 规划） | 人工：浏览器打开终端进入工作区，会话含注入上下文 |
| FR-MGR-025 | 手动会话上下文注入 | what/manager.md §前端页面（P1 Human Terminal） | chronicler/（P1 规划；ADR-0032） | 待实现（P1） |
| FR-MGR-026 | AI 产物 Git 发布策略 | what/manager.md §Git 发布与审核契约 | chronicler/app/registry.py + projects.py + runner.py + routers/config.py（direct 基础：main 直接提交/推送 + 独立发布状态；远端基线保护、review/local 待实现，ADR-0033） | `python -m unittest chronicler.tests.test_publication`（direct 不建任务分支）；基线冲突、review/local 待实现 |
| FR-MGR-027 | Run 有效输入快照与增量摘要 | what/manager.md §有效输入与增量契约 | chronicler/app/change_detection.py + runner.py + projects.py + 前端 Run 列表（ADR-0035） | `python -m unittest chronicler.tests.test_change_detection` |
| FR-MGR-028 | 增量感知的自动执行策略 | what/manager.md §有效输入与增量契约 | chronicler/app/tasks.py + routers/tasks.py + routers/runs.py + 前端任务配置/触发确认（ADR-0035） | `python -m unittest chronicler.tests.test_change_detection` |
| FR-MGR-029 | 结构化 Prompt Catalog 与运行 Profile | what/manager.md §Prompt Catalog 与运行 Profile | chronicler/app/runtime.py + prompt_catalog.py + assets/prompts/*.yaml + routers/config.py（ADR-0036） | `python -m unittest chronicler.tests.test_prompt_catalog chronicler.tests.test_runtime_profile` |
| FR-MGR-030 | sealed 原生发行与 Prompt 留痕保护 | what/manager.md §Prompt Catalog 与运行 Profile | scripts/build-chronicler.* + install-chronicler.* + chronicler/requirements-build.txt + runner.py（ADR-0036） | bundle-only 明文扫描 + 各平台 Nuitka standalone 黑盒启动测试 |
| FR-MGR-031 | 统一 Prompt 运行上下文注入 | what/prompt-context.md §标准字段与编写规则 | chronicler/app/prompt_context.py + runner.py + projects.py + assets/prompts/*（ADR-0049） | `python -m unittest chronicler.tests.test_prompt_context chronicler.tests.test_prompts` |
| FR-MGR-032 | 管理员显式清理可重建资源 | what/manager.md §危险资源清理；runbooks/resource-cleanup.md | chronicler/app/maintenance.py + routers/maintenance.py + static/_maintenance.html + components/gitea/hooks/repos.py | `python -m unittest chronicler.tests.test_maintenance` |
| FR-TASK-001 | 任务前端提交 | what/task-mgmt.md §角色分工 | chronicler/components/openproject/ | 人工：建包后 API 检索 |
| FR-TASK-002 | AI 任务领取 | what/task-mgmt.md §API 契约 | .agents/skills/openproject/（Manager M2 起自动化） | 人工：按 skill 领任务置 in progress |
| FR-TASK-003 | AI 状态回写 | what/task-mgmt.md §状态机 | .agents/skills/openproject/ + OpenProject workflow 配置 | 人工：回写成功且置 closed 被拒 |
| FR-TASK-004 | 任务↔提交关联 | what/task-mgmt.md §关联契约 | 提交信息约定 OP#<id> | 人工：抽查提交↔工作包互查 |
| FR-TASK-005 | 任务手工导出快照 | what/task-mgmt.md §关联契约 | scripts/export-openproject.sh | 人工：运行脚本看 INDEX.md |

## 非功能需求（NFR）

| 需求 ID | 标题 | 落实位置 | 验证 |
|---------|------|---------|------|
| NFR-001 | 全免费含商用 | why/licensing.md；镜像选型；Docker Desktop 可选路径注记（ADR-0020） | 人工：license 清单核查 |
| NFR-002 | 密钥不落明文 | .env.example / .gitignore；chronicler harness env ${VAR} 引用（ADR-0021/0023） | 仓库检索 + 人工核查 |
| NFR-003 | 资源可控/按需启停 | chronicler/components/*/plugin.yaml（autostart 标记）+ 首页工具面板 | docker ps + 首页组件状态 |
| NFR-004 | 一键部署可验证 | what/initialization.md §八阶段用户流程、§执行语义 | chronicler/app/initialization/ + chronicler/components/*/setup.yaml | Web 推荐方案部署；中断恢复黑盒测试为发布前验收项 |
| NFR-005 | 构建可复现 | images/*/Dockerfile 版本锁定 | 重建比对 digest |
| NFR-006 | 三形态同源 | scripts/build-images.sh + 封装脚本；supervisor 独立交付（ADR-0020，待实现） | 人工：封装脚本复用 compose |
| NFR-007 | Agent 成本可控 | chronicler harness 注册表 + chronicler/components/ollama/ | 人工：切换本地模型跑任务 |
| NFR-008 | 数据显式持久化 | chronicler/app/data_paths.py + config.py（同级外置根与重叠拒绝，ADR-0054）；各组件 compose.yml 强制 DATA_ROOT bind mounts；backup.py 使用外置根，VM 密钥使用独立外置 secrets 根 | `python -m pytest chronicler/tests/test_data_paths.py chronicler/tests/test_secret_deployment.py`；`python -m chronicler backup` |
| NFR-009 | 系统数据 Git 化 | docs/、shadow 仓（${DATA_ROOT}/public/shadow/，ADR-0028/0054）、chronicler/components/jenkins/casc.yaml；scripts/export-openproject.sh（ADR-0014） | 抽查数据可定位 Git 事实源 |
| NFR-010 | 初始化安全关闭 | what/initialization.md §生命周期与可见性、§安全与错误呈现 | chronicler/app/initialization/security.py + lifecycle.py | chronicler/tests/test_initialization.py（一次性码重放）；缺 `.env` 进入 repair 模式 |
