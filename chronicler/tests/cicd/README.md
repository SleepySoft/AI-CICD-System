# Chronicler 初始化测试（分层）

这里测的是 **AI-CICD-System / Chronicler 本体**的初始化链路，不是被它部署的业务系统。

## 为什么这样分层

初始化的架构里有一条关键缝：

```
界面 / API  →  文件（.env + vault）        ←  层1
                     ↓
                计划（plan_hash）            ←  层2
                     ↓
                执行编排（组件 DAG）          ←  层3
界面（真浏览器）  ──────────────────→       ←  层4
```

**界面配置和"从文件到执行初始化"是解耦的**：`config_store.persist()` 把白名单键写进 `.env`、秘密糊化成
`VAULT:scope/KEY`，而另一条链路只认这份文件——`config_store.load_environment()` 把 `.env` 载入进程环境、
从 vault 解密引用，再交给 `planner.build()`。中间没有会话状态。

所以测试按这条缝切开：层1 只关心"按下去之后文件对不对"，层2 只关心"给一份文件能不能独立长出计划"，
层3 用假执行器只关心调度语义。任何一层失败都能立刻定位到哪半条链路坏了，而不是"初始化挂了"。

## 各层覆盖

| 层 | 目录 | 覆盖 | 依赖 |
|---|---|---|---|
| 层1 | `layer1_ui_to_files/` | `/api/setup/*` 的鉴权、引导码一次性、draft 校验、秘密不进明文、`.env` 落盘契约（白名单 / 幂等 / 注释保留 / `VAULT:` 糊化 / chmod 600 / `INIT_ADMIN_*` 不落盘） | TestClient + 一次性引导 cookie |
| 层2 | `layer2_files_to_plan/` | 不经过 `create_app`、只凭磁盘 `.env` 复原上下文并 `planner.build()`；`plan_hash` 跨进程可重现；草稿值不污染文件驱动计划；平台/冲突/声明变更的失效判定 | 仅 `config_store` + `planner` + 状态库 |
| 层3 | `layer3_execution/` | `_run` 的相位顺序、依赖满足才执行、失败只阻塞下游（同组件内留 pending）、`retry` 不重跑成功步骤、`cancel`、`resume_active` 语义、错误摘要抹秘密 | 假执行器（不碰 Docker / PG） |
| 层4 | `layer4_ui_e2e/` | 真浏览器走 `/setup` 向导：解锁 → 选方案 → 填值 → 生成计划 →（可选）执行 | 真 Chrome CDP |

## 运行

```powershell
# 全部（层1–3，默认不含层4）
chronicler\.venv-win\Scripts\python.exe chronicler\tests\cicd\run.py

# 只跑某几层
chronicler\.venv-win\Scripts\python.exe chronicler\tests\cicd\run.py --layer 1,2

# 真浏览器 e2e（需要 Chrome + Node 22，见层4 目录说明）
chronicler\.venv-win\Scripts\python.exe chronicler\tests\cicd\run.py --layer 4
```

直接用 pytest 也可以：`python -m pytest chronicler\tests\cicd -q -m cicd`。

## 夹具约定

- 每层都从 `sandbox` fixture 起：安装根、组件目录、数据目录全部换到 `tmp_path`，`runtime.PROFILE` 用
  `dataclasses.replace` 逐模块替换，teardown 复原 `os.environ` 并重试删除（Windows 文件锁）。
- `app_client`：`ensure_installation()` → `security.issue_code()` → `TestClient(create_app("bootstrap"))`
  → `POST /api/setup/unlock`，等价于用户点开引导链接。
- `no_thread`：只把 **orchestrator 模块看到的** `threading.Thread` 换成空壳，让 `_run` 在当前线程同步跑。
  不能替换全局 `threading` 模块——`ThreadPoolExecutor` 的 worker 也用 `threading.Thread`，全局替换会让
  `as_completed` 永远等不到结果（层3 踩过这个坑）。

## 已知边界

- 层3 用假执行器，不验证 `docker compose` 真实部署；真机验证在 Jenkins `yiflow` 流水线和 240 手工部署里做。
- 层3 里 `_ensure_admin` 也被替换：管理员建表逻辑依赖真实业务库（PG），不在这里测。
- 层1 的 chmod 用例在 Windows 上跳过（POSIX 权限位不存在）。
- 组件声明校验很严（`catalog.py`）：secret 字段必须带 `secret_type` / `rotation_risk` /
  `generate_length`(16–128) / `generate` / 非空 `help`，否则整条被标记 `error`、`fields` 为空。
