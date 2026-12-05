# AGENTS.md —— AI-CICD-System 项目上下文

## 项目定位

产品本体是 **Chronicler**（宿主侧 supervisor，ADR-0020/0022），Compose 栈是可选底座。核心方向分为程序控制的 CI/CD 分析与用户驱动的外部 Agent 工作。外部 Agent 通过 SKILL 取用规范、提示词和数据，并向系统回流经验。详见 [ADR-0053](docs/adr/0053-external-agent-skill-integration.md)。

当前实现分为两部分：

1. **Chronicler**（`chronicler/`）：宿主侧 Python 进程（FastAPI + SQLite + Vue3 CDN SPA），本地账密鉴权（admin/user），
   工程管理（git 链接）+ harness 登记（命令模板，ADR-0021）+ 任务执行（subprocess 拉起 agent CLI）+ 工具面板。
2. **环境底座**（可选）：Docker Compose 编排 Gitea / Jenkins / Keycloak / Qdrant / Outline / OpenProject 等；
   terminal-runtime/ATR 为 sandbox profile（可选隔离沙箱，ADR-0021）。WSL/VM 镜像是对 Compose 的封装。

## 规范资产引用（dev-standards）

本项目遵循 `C:\D\code\dev-standards` 规范资产库（AGENTS.md 只收核心子集，细则进库维护）：

- **军规第零条**：每改动完成即提交（中文 message），不主动 push，不 rebase；
- **军规第一条**：数据/备份/附件永不入部署目录，Docker 禁匿名卷/数据卷，显式物理映射（本项目落点：NFR-008/009、ADR-0054；默认数据根为部署目录同级 `<部署目录名>-data`）；
- **军规第四条**：踩坑二分法——绑定本工程设计的坑留在本文/项目文档；通用环境坑入规范库 `L4-pitfalls/`（本文「已知环境坑」中标注〔规范库〕的条目已有正式档案）；
- **军规第五条**：讨论、调查类文档落盘文件名带日期前缀（`YYYY-MM-DD-主题.md`）。

## 关键文档

- `docs/README.md` —— 文档索引（WHY→WHAT→HOW 分层 + 需求 ID 追溯 + 阅读路径）
- `docs/requirements/` —— 需求库（BR/UR/FR/NFR 带 ID，机器可读事实源）
- `docs/why|what|how/` —— 设计文档三层；决策史在 `docs/adr/`；操作手册在 `docs/runbooks/`
- `docs/01、02` —— 重构前的历史文档（状态：过时，仅供溯源）

## 项目技能（.agents/skills/）

Agent 行为规范的单一事实源，每个技能一个子目录（含 SKILL.md），今后会持续新增：

- `docs-management/` —— 项目文档管理规范：docs/ 按 WHY→WHAT→HOW 分层、按模块分文件，
  requirements/ 纵向需求 ID 体系（BR/UR/FR/NFR）+ 追溯矩阵，ADR 与 runbooks 正交轴。
  **凡是在 docs/ 下新建、修改、拆分文档，必须遵循该技能。**
- `openproject/` —— Agent 操作 OpenProject 的规范：API 认证与 curl 约定、状态流转
  （人提/AI 执行/AI 标记）、`OP#<id>` 提交关联、手工导出配套（ADR-0011/0014）。

新增技能：在 `.agents/skills/` 下建子目录（小写连字符命名），写 SKILL.md
（frontmatter 仅 name/description），并在本节登记一行。

## 硬性约定

- 所有脚本/配置文件统一 **LF 行尾**（.gitattributes 已强制；Windows 编辑后注意转换，
  或运行 `scripts/dev-sync.sh`）。
- **密钥绝不入库**：只提交 `.env.example`；`.env` 已在 .gitignore，且其中秘密字段为 `VAULT:`
  糊化占位（ADR-0045：真实值只在秘密库，启动时自动迁移存量明文）。例外：age 密文
  （`secrets/*.age`、导出包）可入库，主密钥 `secrets/master.key` 永不入库。
- **操作与运行初始化审计**（FR-INIT-018）：统一记录在 `audit_log`，admin 页面「审计日志」及
  `GET /api/audit` 查询；配置/秘密逐项变更、启动阶段、秘密读取来源与结果须留痕并带关联编号。
  审计禁止写秘密值、请求正文、命令参数与原始异常输出；变更指纹使用密文哈希。操作见
  `docs/runbooks/audit-log.md`。
- **秘密库（vault，ADR-0041~0045）**：秘密值一律 age 密文存储，元数据透明可查；
  Web 管理页「秘密库」（admin 专属 tab），API `/api/vault/*`；全量导出 = 明文 manifest + 密文
  payload.age；本地浏览/验证用 `python scripts/vault-inspect.py list|verify|show|extract`；
  主密钥优先存 OS 钥匙串（keyring，无匙串环境回落 `<install_root>/secrets/master.key`，
  CHRONICLER_SECRETS_DIR 可覆盖）。变更自动重写密文快照 `secrets/secrets.age`（可入 git）。
  对接规则（docs/how/secrets-vault.md）：库非空而主密钥缺失/不匹配时锁定，须解锁密钥收养，
  程序不做任何清理操作。
  **待传播横幅**：vault 任何写变更（增/改/删）按 scope 标记「待传播」（`propagation_pending`，
  存量收养路径豁免），全部页面顶部悬挂 JIRA 式警告横幅（admin 可见，移动端 /m 同步显示）；
  组件重新部署成功或 users/oidc 能力成功自动消除，也可人工 dismiss（写审计）。
  API：`GET /api/vault/propagation`、`POST /api/vault/propagation/{scope}/dismiss`。
- **数据显式落宿主且与部署目录物理分离**（NFR-008/009，ADR-0012/0026/0054）：默认 `DATA_ROOT`
  为部署目录同级 `<部署目录名>-data`，任何等于、位于或包含部署目录的配置均拒绝；三层为
  `${DATA_ROOT}/public/`（组件交换区）、`${DATA_ROOT}/private/<组件>/`（仅挂载声明者）、
  `${DATA_ROOT}/workspace/`（工程克隆等可由 git 重建，不进备份）。组件 Compose 不得提供 `./data`
  兜底，缺少 `DATA_ROOT` 必须失败。机密永不落 data；禁止命名卷存业务数据；仓库 `/data/` 仅作旧残留防误提交忽略规则。
- 工程仓库地址只允许远端（Gitea 自托管或 GitHub 等第三方）；本地路径形态不存在——本地的是
  工作空间克隆（`${DATA_ROOT}/workspace/repos/<id>/`）。
- 组件全部免费（含商用）：Python 环境用 **Miniforge**（禁用 Anaconda/defaults 通道）。
- 新增环境服务/组件：`chronicler/components/<name>/` 一个目录装一切（ADR-0027）——
  `plugin.yaml`（注册：group/desc/url/container/autostart/critical/driver/data）+
  `setup.yaml`（初始化方案/依赖/仅依赖组件/字段/就绪检查）+ 可选 `SKILL.md`（能力注入，ADR-0025）+
  可选 `hooks/backup.py` / `hooks/deploy.py` / `hooks/initialize.py`；
  docker 组件另需 `compose.yml` 服务。旧入口沿用 `caddy/Caddyfile`，新局域网路径入口由组件在
  `plugin.yaml` 自述 `ingress`。经过子路径验收后才允许从 Nginx 看板发布，见 ADR-0055。
- **组件能力脚本**（ADR-0027 扩展）：`chronicler/components/<name>/hooks/<能力>.py` 存在即声明能力
  （ADR-0025），核心经 `app/component_exec.py` 按文件名发现并调用（`run_capability`），注入基础键 +
  依赖闭包自述字段（糊化 VAULT: 引用由秘密库解析）+ 容器名变量；脚本以 stdout 末行 JSON 汇报结果。
  现有能力：`users.py`（身份组件：重置密码）、`repos.py`（git 托管组件：幂等建仓）、
  `ci.py`（CI 组件：last-build 查询）、`oidc.py`（身份组件：幂等注册/更新 OIDC 客户端，ADR-0047）、
  `vm.py`（临时测试 VM：统一契约，当前 Linux/KVM 后端，ADR-0052）。核心禁止出现组件名/字段名硬编码。
- plugin.yaml 可选测试自述（沙箱可达性测试与生产巡检消费）：`probe.expect: [状态码]`（入口期望码，默认
  200/301/302/303/307/308/401/403）、`sandbox.env: {VAR: value}`（沙箱专用环境覆盖，如兑上游镜像坑）、
  `auth: [{kind, ...}]`（可登录性自述：basic/bearer/token-grant 沙箱用现场生成秘密真验；
  sso 与 needs_hook 条目沙箱跳过，由生产巡检 scripts/verify-auth.py 用 realm 测试账号 dev 真登录）。
- 生产认证巡检：`python scripts/verify-auth.py`（可达+可登录全链路）；秘密漂移审计：
  `python scripts/audit-secret-drift.py`（容器 env vs 秘密库，只读哈希对比，漂移退出码 1）。
- **Chronicler 归 Chronicler，组件归组件**：核心初始化代码只实现通用 schema、校验、渲染、计划和执行，
  不得包含任何组件名、组件字段、端口、默认值或接线知识；这些信息全部由组件自己的 `plugin.yaml`、
  `setup.yaml`、资源和 hook 提供。秘密字段必须自述类型、生成长度、轮换风险和用途。跨组件配置由能力
  消费方 hook 拥有，通过声明依赖取得通用上下文，禁止身份服务等提供方硬编码消费者清单。
- 新增 agent：用户在宿主自装 harness 后，在 `chronicler/config/harness.yaml` 登记一条命令模板
  （ADR-0021；操作流程见 `docs/runbooks/agent-onboarding.md`）。
- 组件 compose 校验：先确保 `.env` 中 `DATA_ROOT` 是外置绝对路径，再执行
  `docker compose --env-file .env -f chronicler/components/<name>/compose.yml config -q`。

## 部署/验证

首次安装（原生 Linux、WSL 或 Windows Docker Desktop 均可，ADR-0020“跟随 dockerd 同环境”；当前主机为 **原生 Ubuntu Linux + dockerd**）：

```bash
python -m chronicler serve        # 无 .env 时进入受限 /setup 向导，批量生成配置并部署组件
```

底座编排：无根 docker-compose.yml（已废除，ADR-0027）；组件部署定义和初始化声明在各组件目录，
由 Web 初始化或 supervisor 按需拉起。`scripts/up.sh` 暂作存量环境过渡路径。

组件入口可达性测试（FR-ENV-003 自动化，sandbox 机制）：

```bash
python -m chronicler sandbox [--components a b] [--include-disabled] [--junit report.xml]
```

现拉、现部署、现测、现毁；与生产五通道隔离（独立 compose 项目 chronicle-sandbox /
程序化改写 compose 去除 external 网络与宿主端口 / 临时数据目录 / 按 setup.yaml 字段声明
现场生成一次性秘密，不读正式 .env 与秘密库）。Jenkins：SANDBOX_TESTS 参数 + junit 归档。
调试加 --keep --workdir <目录>，环境变量 SANDBOX_DEBUG=1 打印 compose config 渲染。
设计原理：docs/adr/0048 + docs/how/sandbox-testing.md；操作：docs/runbooks/testing.md。

supervisor（产品本体，跟随 dockerd 同环境）：

```bash
# WSL/Linux:
python3 -m venv chronicler/.venv && chronicler/.venv/bin/pip install -r chronicler/requirements.txt
chronicler/.venv/bin/python -m chronicler serve          # 首次打印一次性 /setup 链接

# Windows（本机当前）：
py -m venv chronicler\.venv-win; chronicler\.venv-win\Scripts\pip install -r chronicler\requirements.txt
chronicler\.venv-win\Scripts\python.exe -m chronicler serve   # 主入口；首次进入 /setup，监听 8600
```

详见 docs/runbooks/deploy.md。

## 已知环境坑（本机实测）

> 分流约定：标注〔规范库〕的条目为通用坑，正式档案在 dev-standards `L4-pitfalls/`（单一事实源在规范库，此处保留上下文摘要）；未标注的为绑定本工程设计的坑，留在本文。

- 历史 WSL 环境有原生 dockerd（docker.socket enabled+active），非常规 Docker Desktop shim（2026-08-27 实测复核）；
  容器常驻使 VM 不易被空闲回收，`.wslconfig` 设 `vmIdleTimeout=-1` 作双保险。
- WSL 中 http_proxy（Clash）会拦截 127.0.0.1 的 curl → 脚本一律 `curl --noproxy '*'`。〔规范库：ClashTUN劫持本机内网流量〕
- Keycloak 26 健康端点在 **9000** 端口（非 8080）。
- Gitea CLI 拒绝 root：`docker exec -u git`。
- Jenkins 插件 ID 是 `allure-jenkins-plugin`（不是 `allure`）。
- PowerShell 内联 wsl 命令避免 `$()`/`*` 转义问题 → 写成 scripts/*.sh 再执行。
- Gitea webhook 投递后 Jenkins gitea 插件按 URL 匹配任务，内外网域名不一致会静默不触发；
  且 Docker 容器内 *.localhost 按 RFC6761 强制回环（extra_hosts 也难覆盖）→ SCM 源用内网名
  （http://gitea:3000）+ 多分支任务加 PeriodicFolderTrigger 兑底（本机实测，2026-08-29）。
- Jenkins API 的 POST 需要 crumb+cookie jar；URL 含 `[]` 要加 `curl -g`；JCasC jobs 脚本写错会导致 Jenkins 崩溃循环（RestartCount 飚升）——看 `docker logs` 的 InitReactorRunner 错误。
- Windows 本机 `*.localhost` 可能被代理 fake-ip/DNS 劫持 → 用 `scripts/fix-hosts.ps1`（需管理员）
  把子域名钉到 127.0.0.1；写 hosts 用 `[System.IO.File]::AppendAllText`（Add-Content 预读编码会报“流不可读”）。
- 〔规范库：Windows保留端口区间〕Windows Docker 下端口若落入 Hyper-V/WSL 排除区间（本机 2180-2279 覆盖 2222），容器 start 报
  `ports are not available ... forbidden by its access permissions`，但 netstat 看不到任何占用 →
  用 `netsh interface ipv4 show excludedportrange protocol=tcp` 查区间，把 `.env` 对应端口
  （如 `GITEA_SSH_PORT`）改到区间外（本机实测，2026-09-01）。
- 〔规范库：compose-env按compose文件目录解析〕旧版 `.env` 使用 `DATA_ROOT=./data` 时会按 Compose 文件目录解析并把数据落入组件目录。
  ADR-0054 后组件 Compose 已删除相对兜底，手动操作必须显式提供与部署目录不重叠的绝对 `DATA_ROOT`；受支持入口由 Chronicler 校验并注入（旧版问题本机实测，2026-09-01）。
- Windows 侧 Python subprocess 捕获输出必须显式 `encoding="utf-8", errors="replace"`
  （`text=True` 用 GBK 解码，遇 UTF-8 提交信息 stdout 变 None，2026-08-27 实测）。〔规范库：Windows控制台子进程编码〕
- **重置克隆删除残留**（2026-09-27 Windows 回归验证）：只读文件可使 `shutil.rmtree(ignore_errors=True)`
  静默留下损坏目录，随后同步再次提示「请重置克隆」。显式重置须验证路径属于该工程工作区、
  对删除遇到的只读文件清除只读位后重试，清理失败须报告原因并停止同步；操作见
  `docs/runbooks/dev-debug.md`「重置损坏的工程克隆」。
- **git 向上逃逸**（2026-09-05 实测事故）：`${DATA_ROOT}/workspace/repos/<id>` 的 `.git` 残缺/丢失后，
  `git -C <克隆目录> ...` 会向上解析到宿主源码库执行——sync_project 的 `reset --hard origin/<branch>`
  曾因此打在主仓库上、抹掉未推送提交（reflog 可找回）。已在 sync_project 加守卫
  （toplevel==自身才允许操作，否则 409 引导「重置克隆」；程序永不自行删除目录）。
  教训：任何对子目录的 git 写操作，先验证它是独立仓库。
- Windows 部署时建议 Docker Desktop 随登录自启（Settings → General → Start when you sign in），
  否则栈和 SSO 全不可用。supervisor 自启钩子会先按平台拉起缺失的引擎（Windows 启动 Docker
  Desktop；Linux/WSL 用 systemd/service；macOS `open -a Docker`），再带 dockerd 就绪重试
  （10 分钟窗口）兜底启动慢的场景（2026-09-03 实测：引擎未起时 80 端口 Caddy 入口全灭，
  仅宿主 8600 直连可用；处置见 docs/runbooks/dev-debug.md）。
- Clash Verge（本机实测，2026-09-01）：TUN 开关开着但 Wintun 网卡可能 Disconnected（核心以 sidecar
  模式启动、非管理员 → TUN 未接管 L3）；出站模式实际可能仍是 rule；PowerShell 会话默认无
  HTTP_PROXY/HTTPS_PROXY → curl/pip/git/codex 等直连被墙（developers.openai.com 403）。
  处置见 docs/runbooks/proxy-clash.md；设代理 env 时 NO_PROXY 必须含内网段
  （10.*、192.168.*、172.16-31.*、*.localhost）。
- **openproject:15 首次 seed 禁 zh-CN**（2026-09-15 实测 + 上游已知）：`OPENPROJECT_DEFAULT__LANGUAGE=zh-CN`
  时空库首启 seed 必炸 `RecordInvalid 名称重复`后容器退出；生产库是早前用英文 seed 的存量，不踩此路径。
  沙箱测试经 plugin.yaml `sandbox.env` 覆盖为 en 兑过（组件自述，核心零硬编码）。
- 〔规范库：DockerDesktop-compose-down删不净〕**compose down 在 Docker Desktop Windows 上经常删不净**（2026-09-15 实测：14 容器剩 8）：
  原因未完全定位（疑似逐个 stop 的宽限耗时/WSL 后端偶发挂起），沙箱销毁 = down（600s）+
  按 `com.docker.compose.project` 标签强制兑底清理，双保险，实测零残留。
- **认证链实测四坑**（2026-09-16 全链路排障实录）：〔规范库：ClashTUN劫持本机内网流量，①见该档案〕
  ① httpx `trust_env=True` 会读 Windows 系统代理（Clash）注册表设置，127.0.0.1 请求被代理劫持返 502
  且 caddy 无日志——Python HTTP 客户端一律 `trust_env=False`（同 curl --noproxy '*' 军规）；
  ② keycloak 在 http 下也打 Secure 会话 Cookie（AUTH_SESSION_ID/KC_RESTART），浏览器因 localhost
  可信特例照常工作，脚本严格按 RFC 拒发 → “Cookie not found” 400，测试侧需手动重栽 cookie；
  ③ gitea `DISABLE_REGISTRATION=true` 会连 OIDC 新用户自动注册一起关，需
  `ALLOW_ONLY_EXTERNAL_REGISTRATION=true` + `oauth2_client.ENABLE_AUTO_REGISTRATION=true`
  + `ACCOUNT_LINKING=auto` 三连，否则 SSO 首登静默跳回登录页/卡 link_account；
  ④ keycloak realm 用户模板 temporary:true + KC26 默认 VERIFY_PROFILE 必填动作都会中断 SSO 首登，
  realm 模板已改 temporary:false 并禁用 VERIFY_PROFILE。
- **秘密漂移事故**（2026-09-16）：vault 与运行容器大面积漂移（postgres/sshwifty 为占位或旧值、
  outline 容器 OIDC 秘密 29 位 vs keycloak 客户端 40 位、.env POSTGRES_USER=admin vs 实际 aisys、
  gitea 认证源残留占位秘密 `gitea-oidc-secret-change-me`）→ outline SSO 直接坏、gitea SSO 回调静默失败。
  处置：vault 回填容器真值（postgres/sshwifty）、outline/gitea 按 vault 渲染重建、gitea 认证源
  update-oauth 对齐 + initialize 钩子加漂移自愈、.env POSTGRES_USER 改回 aisys。
  遗留债：postgres 真实密码仍是占位值 `aisys_pg_change_me`（轮换需协调全部依赖组件，未执行）；
  keycloak 容器 env KEYCLOAK_ADMIN_PASSWORD 与 vault 不一致但无害（仅首建 admin 时用，重建自愈）。
  防线：scripts/audit-secret-drift.py + verify-auth.py；initialize 钩子必须幂等且覆盖更新（ADR-0047）。
- **import 即泄漏生产 .env**（2026-09-15 沙箱实测）：`app/config.py` 的 `_load_dotenv()` 在 import 时
  把仓库根 `.env` 全量 `os.environ.setdefault` 进进程环境，而 docker compose 插值优先级是
  「进程环境 > --env-file」——沙箱子进程若不清洗，生产值（如 HTTP_PORT=80）静默覆盖沙箱 env，
  容器直接绑到生产端口。沙箱 Compose 类已将 compose 引用的变量从子进程环境剔除；
  任何新代码从 chronicler 进程拉起 docker compose 都必须同样处理。
- **Outline 旧账号密文不匹配**（2026-09-27）：容器与 vault 密钥一致且 dev 登录正常，仍有旧 boss 的
  jwtSecret / accessToken / refreshToken 无法解密，触发 fatal 与页面加载失败。部分账号可解密时禁止
  直接全局回退密钥；先做只读诊断和加密备份，再恢复目标账号认证数据，见 `docs/runbooks/outline-auth.md`。
  ADR-0051：既有 encryption-key + critical 禁止直接替换/删除/降级；存量 .env 冲突阻止启动迁移；
  Compose 剔除进程中的同名配置插值变量；Outline 启动前检查既有认证密文。
- 前端资源已本地化（chronicler/app/static/vendor/，vue/element-plus/icons 版本钉死）：
  勿改回 CDN 引用（公司网络/代理下 unpkg 加载不稳，曾实测登录页渲染原始 {{ }}、
  图标按钮不可见但可点，2026-09-01）。图标按钮依赖 app.js 全局注册 ElementPlusIconsVue。
- **旧 Shadow 治理资源与上游编码**（2026-09-27）：旧仓有 `.git` 不代表已具备认知治理模板。
  `ensure_shadow_repo` 增补迁移干净旧仓，保留现有资产、基线为空；部分治理损坏须显式修复。
  Codex 默认以 Shadow 为 workspace-write 根，源仓只读，Git 提交由 supervisor 完成。
  Windows PowerShell 5.1 文件/输出/管道编码须统一，运行 `scripts/fix-powershell-utf8.ps1`；
  已写坏的 `?`/U+FFFD 无法由 UTF-8 重读恢复。详见 `docs/runbooks/dev-debug.md`。

## 路线图（Manager）

M2 代码源管理 + harness 执行器（宿主直起，ADR-0021）→ M3 内置任务（项目分析/文档更新/日报/综合报告/项目经验沉淀，5 任务复用 4 个 Prompt 家族，ADR-0034）
→ M4 待审闭环 → M5 CI 综合报告 → M6 supervisor Nuitka 保密打包。详见 docs/what/manager.md §里程碑。
M6 边界：核心发行包采用构建时固化的 sealed Profile（ADR-0036），内置 Prompt 为结构化加密 bundle；组件不编入 Chronicler，仍从安装根 `components/` 外置加载。

## 文档同步债（剩余）

- 仓库名 `AI-CICD-System` 与 Chronicler 新定位不符，更名再议（ADR-0022 记录在案）。
- 文档文件命名仍沿用 manager.md（what/how/functional），随模块更名统一改。
- 初始化将收归 Web 初始化界面、启动脚本（up.sh/wire-sso.sh/wire-chronicler.sh/verify*.sh 等）
  待回收至 recycled/（ADR-0037/0038）；实现采用独立 `chronicler.app.initialization` 模块、受限引导
  模式与组件自有 `setup.yaml`，设计见 docs/what/initialization.md 和
  docs/how/initialization-architecture.md；实施时须同步更新本文「部署/验证」章节与 docs/runbooks/deploy.md。
