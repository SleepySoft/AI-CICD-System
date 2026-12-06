"""组件插件注册与生命周期管理（FR-MGR-001 状态/启停 + FR-MGR-022 自启/日志/详情/插件化）

插件化：chronicler/config/tools.d/*.yaml 一个文件一个组件；
`${DATA_ROOT}/private/chronicler/components/` 为用户目录（同名覆盖内置）。
自启开关持久化在 `${DATA_ROOT}/private/chronicler/config/autostart.yaml`（运行时覆盖层）。
docker 控制走本地 socket（ADR-0020：supervisor 与 dockerd 同环境）。
"""
import os
import re
import contextvars
from .auditing import record, stage, scope
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

import docker
import yaml
from fastapi import HTTPException

from .config import Cfg
from .runtime import PROFILE, component_python

_docker = None
_compose_lock = threading.Lock()
_ACTION_ID = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
_ACTION_FIELD = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_CAPABILITY_SCRIPT = re.compile(r"^[a-z][a-z0-9_-]*\.py$")


def _client() -> docker.DockerClient:
    global _docker
    if _docker is None:
        _docker = docker.from_env()
    return _docker


def _load_plugins_dir(d) -> dict:
    """扫描组件目录：<d>/<name>/plugin.yaml（ADR-0027 组件目录自包含）"""
    out = {}
    if d.is_dir():
        for child in sorted(d.iterdir()):
            f = child / "plugin.yaml"
            if child.is_dir() and f.is_file():
                with open(f, encoding="utf-8") as fh:
                    entry = yaml.safe_load(fh)
                if entry and entry.get("name"):
                    entry["_dir"] = str(child)
                    out[entry["name"]] = entry
    return out


def load_tools() -> list[dict]:
    """合并 内置 components/ + 用户 components/ + autostart 覆盖层，字段归一化"""
    merged = _load_plugins_dir(Cfg.COMPONENTS_DIR)
    merged.update(_load_plugins_dir(Cfg.DATA / "components"))
    overlay = _autostart_overlay()
    tools = []
    for t in merged.values():
        t.setdefault("autostart", False)
        t.setdefault("critical", False)
        t.setdefault("visibility", "all")
        t["driver"] = t.get("driver") or ("docker" if t.get("container") else "external")
        if t["name"] in overlay:
            t["autostart"] = overlay[t["name"]]
        tools.append(t)
    return tools


def get_tool(name: str) -> dict:
    tool = next((t for t in load_tools() if t["name"] == name), None)
    if not tool:
        raise HTTPException(status_code=404, detail="未知组件")
    return tool


# ---------- 自启开关与启动拉起 ----------

def _autostart_path():
    p = Cfg.DATA / "config" / "autostart.yaml"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _autostart_overlay() -> dict:
    p = _autostart_path()
    if not p.is_file():
        return {}
    with open(p, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def set_autostart(name: str, enabled: bool) -> dict:
    tool = get_tool(name)
    overlay = _autostart_overlay()
    overlay[name] = bool(enabled)
    with open(_autostart_path(), "w", encoding="utf-8", newline="\n") as f:
        yaml.safe_dump(overlay, f, allow_unicode=True)
    return {"ok": True, "name": name, "autostart": bool(enabled), "critical": tool["critical"]}


def _render_env_if_masked() -> str | None:
    """ADR-0045：.env 含 VAULT: 糊化引用时，从秘密库渲染临时完整 env（0600，调用方用后删除）。"""
    env_file = PROFILE.install_root / ".env"
    if not env_file.is_file():
        return None
    text = env_file.read_text(encoding="utf-8")
    if "VAULT:" not in text:
        return None
    from .vault import sync as vault_sync
    rendered = vault_sync.resolve_env_text(text)  # 锁定/缺条目时抛错，让部署明确失败
    fd, tmp = tempfile.mkstemp(prefix=".env.render.")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(rendered)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    return tmp


def _compose_up_cmd(tool: dict) -> tuple[list, dict, str | None]:
    """构造组件 compose 拉起命令（args, env, 待清理的临时 env 文件或 None）。"""
    compose_file = Path(tool["_dir"]) / "compose.yml"
    if not compose_file.is_file():
        raise HTTPException(status_code=400, detail="组件无部署定义（缺 compose.yml）")
    env = {**os.environ,
           "REPO_ROOT": str(PROFILE.install_root),
           "COMPONENTS_ROOT": str(Cfg.COMPONENTS_DIR),
           "DATA_ROOT": str(Cfg.DATA_ROOT)}
    referenced = re.findall(r"(?<!\$)\$(?:\{([A-Za-z_][A-Za-z0-9_]*)(?=[}:?+\-])|([A-Za-z_][A-Za-z0-9_]*))",
                            compose_file.read_text(encoding="utf-8"))
    for braced, plain in referenced:
        key = braced or plain
        if key not in {"REPO_ROOT", "COMPONENTS_ROOT", "DATA_ROOT"}:
            env.pop(key, None)  # --env-file 是配置事实源，进程残留不能静默覆盖它。
    from .ingress import compose_environment, prepare
    if tool.get("ingress_gateway"):
        env.update(prepare(tool))
    env.update(compose_environment(tool))
    try:
        system_proxies = urllib.request.getproxies()
        info = _client().info()
        for key, protocol, info_key in (("HTTP_PROXY", "http", "HttpProxy"),
                                        ("HTTPS_PROXY", "https", "HttpsProxy")):
            proxy = str(system_proxies.get(protocol) or info.get(info_key) or "").strip()
            if proxy and key not in env:
                proxy = proxy if "://" in proxy else f"http://{proxy}"
                proxy = proxy.replace("://127.0.0.1", "://host.docker.internal", 1)
                proxy = proxy.replace("://localhost", "://host.docker.internal", 1)
                env[key] = proxy
    except docker.errors.DockerException:
        pass
    service = tool.get("compose_service") or tool["name"]
    with scope(consumer=tool["name"]):
        rendered = _render_env_if_masked()
        record("component.environment", tool["name"], source="vault-rendered-env" if rendered else "env-file")
    env_file = rendered or str(PROFILE.install_root / ".env")
    return (["docker", "compose", "-p", "aisystem", "--env-file", env_file,
             "-f", str(compose_file), "up", "-d", service], env, rendered)


def _compose_up(tool: dict) -> subprocess.CompletedProcess:
    """串行执行组件 Compose，避免同项目的网络创建与状态写入竞态。"""
    args, env, rendered = _compose_up_cmd(tool)
    try:
        with _compose_lock:
            _ensure_network()
            return subprocess.run(args, env=env, capture_output=True,
                                  encoding="utf-8", errors="replace", timeout=900)
    finally:
        if rendered:
            Path(rendered).unlink(missing_ok=True)  # 临时明文即用即删


def _ensure_network():
    try:
        _client().networks.get("aisystem")
    except docker.errors.NotFound:
        _client().networks.create("aisystem", driver="bridge")


def _clear_pending_quietly(name: str):
    """部署/拉起成功后消除该组件的「待传播」标记（vault 变更横幅数据源；vault 异常不阻断部署）"""
    try:
        from .vault import store as vault_store
        vault_store.clear_pending(name, actor="supervisor")
    except Exception:
        pass


def deploy_component(tool: dict) -> str:
    with stage("component.deploy", tool["name"]) as outcome:
        result = _deploy_component(tool)
        outcome["result"] = "skipped" if result == "skip" else "success"
        record("component.deploy.result", tool["name"],
               result="skipped" if result == "skip" else "success", method=result)
        return result


def _deploy_component(tool: dict) -> str:
    """部署组件（初始化执行用）：有部署钩子走钩子，否则无条件 compose up
    （compose 按配置哈希自行决定是否重建容器，确保秘密/配置漂移能落到已存在容器）。"""
    import subprocess
    from .db import audit
    name = tool["name"]
    if tool["driver"] != "docker":
        return "skip"
    hook = Path(tool["_dir"]) / "hooks" / "deploy.py" if tool.get("_dir") else None
    if hook and hook.is_file():
        r = subprocess.run([component_python(), str(hook), "up"],
                           cwd=str(PROFILE.install_root), capture_output=True,
                           encoding="utf-8", errors="replace", timeout=600)
        if r.returncode == 0:
            audit("supervisor", "tool.deploy_hook", name)
            _clear_pending_quietly(name)
            return "deploy-hook"
        raise RuntimeError((r.stderr or r.stdout or "组件部署 hook 失败").strip()[-2000:])
    if not (Path(tool["_dir"]) / "compose.yml").is_file():
        return "skip"
    r = _compose_up(tool)
    if r.returncode == 0:
        audit("supervisor", "tool.deploy", name)
        _clear_pending_quietly(name)
        return "compose-up"
    raise RuntimeError((r.stderr or r.stdout or f"Compose 退出码 {r.returncode}").strip()[-2000:])


def ensure_running(tool: dict, raise_on_error: bool = False) -> str:
    with stage("component.ensure_running", tool["name"]) as outcome:
        result = _ensure_running(tool, raise_on_error)
        outcome["result"] = {"skip": "skipped", "error": "failed"}.get(result, "success")
        record("component.ensure_running.result", tool["name"],
               result={"skip": "skipped", "error": "failed"}.get(result, "success"), method=result)
        return result


def _ensure_running(tool: dict, raise_on_error: bool = False) -> str:
    """确保组件运行：running→跳过；stopped/absent→compose up（现场从 vault 重渲染 env，
    配置哈希变化时自动重建容器）。返回动作：skip/deploy-hook/compose-up/error

    stopped 不直接 docker start：那会带着旧 env 起来，vault 轮换后秘密仍是旧值
    （2026-09-16 漂移事故教训）。"""
    import subprocess
    from .db import audit
    name, container = tool["name"], tool.get("container")
    if tool["driver"] != "docker" or not container:
        return "skip"
    try:
        if _client().containers.get(container).status == "running":
            return "skip"
    except docker.errors.NotFound:
        pass
    except docker.errors.DockerException as e:
        audit("supervisor", "tool.autostart_failed", name, type(e).__name__)
        if raise_on_error:
            raise RuntimeError(str(e)) from e
        return "error"
    # 组件自带部署钩子则优先（ADR-0027）；否则回落 docker compose
    hook = Path(tool["_dir"]) / "hooks" / "deploy.py" if tool.get("_dir") else None
    if hook and hook.is_file():
        r = subprocess.run([component_python(), str(hook), "up"],
                           cwd=str(PROFILE.install_root), capture_output=True,
                           encoding="utf-8", errors="replace", timeout=600)
        if r.returncode == 0:
            audit("supervisor", "tool.deploy_hook", name)
            _clear_pending_quietly(name)
            return "deploy-hook"
        detail = (r.stderr or r.stdout or "组件部署 hook 失败").strip()
        audit("supervisor", "tool.autostart_failed", name, f"deploy-hook exit={r.returncode}")
        if raise_on_error:
            raise RuntimeError(detail[-2000:])
        return "error"
    try:
        r = _compose_up(tool)
        if r.returncode == 0:
            audit("supervisor", "tool.autostart_compose", name)
            _clear_pending_quietly(name)
            return "compose-up"
        detail = (r.stderr or r.stdout or f"Compose 退出码 {r.returncode}").strip()
        audit("supervisor", "tool.autostart_failed", name, f"compose exit={r.returncode}")
        if raise_on_error:
            raise RuntimeError(detail[-2000:])
    except (subprocess.TimeoutExpired, FileNotFoundError) as e:
        audit("supervisor", "tool.autostart_failed", name, type(e).__name__)
        if raise_on_error:
            raise RuntimeError(str(e)) from e
    return "error"


def autostart_boot(max_wait_sec: int = 600, interval: int = 20):
    """supervisor 启动钩子（后台线程）：拉起所有标记自启的组件（FR-MGR-022）。
    dockerd 未就绪（如 Docker Desktop 未启动/启动慢）时先按平台尝试拉起引擎，
    随后每 20s 重试至多 10 分钟，而不是一次性放弃——supervisor 通常比 dockerd 先活。"""
    env_file = PROFILE.install_root / ".env"
    if not env_file.is_file():
        record("runtime.components_autostart.result", result="blocked", reason="env-file-missing")
        print(f"[ERROR] autostart 跳过：缺少首要依赖 {env_file}（请先 cp .env.example .env 并编辑 *_change_me）",
              file=sys.stderr)
        return "error"
    deadline = time.time() + max_wait_sec
    engine_launch_tried = False
    while True:
        try:
            _client().ping()
            record("runtime.docker_ready")
            break
        except docker.errors.DockerException:
            if time.time() > deadline:
                record("runtime.docker_ready", result="failed", reason="timeout")
                return "error"
            if not engine_launch_tried:
                launched = _try_start_docker_engine()
                record("runtime.docker_launch", result="success" if launched else "failed")
                engine_launch_tried = True
            time.sleep(interval)
    failed = False
    for t in load_tools():
        if t["autostart"]:
            failed = ensure_running(t) == "error" or failed
    return "error" if failed else "success"


def _try_start_docker_engine() -> bool:
    """引擎缺失时按平台主动拉起一次，避免 supervisor 干等 10 分钟。

    平台差异：
    - Windows：启动 Docker Desktop（可用 ``DOCKER_DESKTOP_EXE`` 覆盖默认安装路径）；
      引擎由应用自行拉起（com.docker.service）。
    - macOS：``open -a Docker``。
    - Linux/WSL：root 直启 systemd/service；普通用户尝试 ``sudo -n``（不交互，失败即放弃）。
    - 显式指向远程 ``DOCKER_HOST``（tcp/ssh）时不猜本机引擎。
    """
    host = (os.environ.get("DOCKER_HOST") or "").strip().lower()
    if host.startswith(("tcp://", "ssh://")):
        return False
    if sys.platform == "win32":
        candidates = []
        override = os.environ.get("DOCKER_DESKTOP_EXE")
        if override:
            candidates.append(Path(override))
        candidates.append(Path(r"C:\Program Files\Docker\Docker\Docker Desktop.exe"))
        local = os.environ.get("LOCALAPPDATA")
        if local:
            candidates.append(Path(local) / "Docker" / "Docker Desktop.exe")
        for exe in candidates:
            try:
                if exe.is_file():
                    print(f"[AUTOSTART] 启动 Docker Desktop：{exe}")
                    subprocess.Popen([str(exe)])
                    return True
            except OSError:
                continue
        print("[AUTOSTART] 找不到 Docker Desktop，请手动启动", file=sys.stderr)
        return False
    if sys.platform == "darwin":
        try:
            print("[AUTOSTART] 启动 Docker Desktop（open -a Docker）")
            subprocess.Popen(["open", "-a", "Docker"])
            return True
        except OSError:
            return False
    if sys.platform.startswith("linux"):
        euid = getattr(os, "geteuid", lambda: -1)()
        prefixes = [] if euid == 0 else ["sudo", "-n"]
        for args in (["systemctl", "start", "docker"], ["service", "docker", "start"]):
            try:
                r = subprocess.run(prefixes + args, capture_output=True, timeout=20)
            except (OSError, subprocess.TimeoutExpired):
                continue
            if r.returncode == 0:
                print(f"[AUTOSTART] 已启动 docker 服务：{' '.join(args)}")
                return True
        print("[AUTOSTART] 自动启动 docker 服务失败，请手动启动 dockerd", file=sys.stderr)
        return False
    return False

# ---------- 状态 / 启停 / 日志 / 详情 ----------

def container_status(name: str | None) -> str:
    if not name:
        return "external"
    try:
        c = _client().containers.get(name)
        return "running" if c.status == "running" else "stopped"
    except docker.errors.NotFound:
        return "absent"
    except docker.errors.DockerException:
        return "unknown"


def list_tools(user: dict) -> list[dict]:
    from . import ingress
    from .initialization import catalog

    all_tools = load_tools()
    setup_entries = catalog.load() if user["role"] == "admin" else {}
    platform = catalog.current_platform()
    published = {}
    try:
        gateway = ingress.status(all_tools)
        if gateway["state"] == "active":
            published = {r["name"]: gateway["origin"] + r["path"]
                         for r in gateway["routes"] if r["enabled"] and r.get("path")}
    except ValueError:
        pass
    out = []
    for t in all_tools:
        if t.get("visibility") == "admin" and user["role"] != "admin":
            continue
        item = dict(t)
        if os.environ.get("LAN_IP") and item.get("url"):
            item["url"] = published.get(t["name"], "")
        setup_entry = setup_entries.get(t["name"], {})
        setup = setup_entry.get("component", {})
        setup_block_reason = ""
        if setup_entry:
            if setup_entry.get("error"):
                setup_block_reason = "组件配置声明有误，请检查 setup.yaml"
            elif setup.get("dependency_only"):
                setup_block_reason = "选择依赖它的组件时，会自动加入部署计划"
            elif platform not in setup.get("platforms", []):
                setup_block_reason = "组件暂不支持当前平台"
        out.append({**item, "status": container_status(t.get("container")),
                    "setup_declared": bool(setup_entry),
                    "setup_configurable": bool(setup_entry) and not setup_block_reason,
                    "setup_block_reason": setup_block_reason})
    return out


def run_component_action(name: str, action_id: str, supplied: dict) -> dict:
    """执行 plugin.yaml 声明的受限组件操作；客户端不能提供脚本名或任意参数。"""
    tool = get_tool(name)
    if not _ACTION_ID.fullmatch(action_id):
        raise HTTPException(status_code=404, detail="未知组件操作")
    actions = tool.get("actions") or []
    action = next((item for item in actions if item.get("id") == action_id), None)
    if not action:
        raise HTTPException(status_code=404, detail="未知组件操作")
    script = str(action.get("capability") or "")
    if not _CAPABILITY_SCRIPT.fullmatch(script):
        raise HTTPException(status_code=500, detail="组件操作声明非法")
    fields = action.get("fields") or []
    allowed = {str(field.get("key")) for field in fields}
    unknown = set(supplied) - allowed
    if unknown:
        raise HTTPException(status_code=422, detail="未知操作参数：" + "、".join(sorted(unknown)))
    values = {}
    for field in fields:
        key = str(field.get("key") or "")
        if not _ACTION_FIELD.fullmatch(key):
            raise HTTPException(status_code=500, detail="组件操作字段声明非法")
        raw = supplied.get(key, field.get("default"))
        if field.get("required") and raw in (None, ""):
            raise HTTPException(status_code=422, detail=f"缺少参数：{field.get('label') or key}")
        if field.get("kind") == "integer":
            try:
                value = int(raw)
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=422, detail=f"{field.get('label') or key} 必须是整数") from exc
            if field.get("min") is not None and value < int(field["min"]):
                raise HTTPException(status_code=422, detail=f"{field.get('label') or key} 小于允许值")
            if field.get("max") is not None and value > int(field["max"]):
                raise HTTPException(status_code=422, detail=f"{field.get('label') or key} 超出允许值")
        else:
            value = str(raw or "")
            if len(value) > int(field.get("max_length", 128)):
                raise HTTPException(status_code=422, detail=f"{field.get('label') or key} 过长")
            pattern = field.get("pattern")
            if pattern and not re.fullmatch(str(pattern), value):
                raise HTTPException(status_code=422, detail=field.get("validation_message") or
                                    f"{field.get('label') or key} 格式无效")
        values[key] = str(value)
    args = []
    for template in action.get("args") or []:
        item = str(template)
        match = re.fullmatch(r"\{([a-z][a-z0-9_]*)\}", item)
        if match:
            if match.group(1) not in values:
                raise HTTPException(status_code=500, detail="组件操作参数模板非法")
            item = values[match.group(1)]
        elif "{" in item or "}" in item:
            raise HTTPException(status_code=500, detail="组件操作参数模板非法")
        args.append(item)
    timeout = max(1, min(int(action.get("timeout_sec", 120)), 600))
    from .component_exec import run_component_capability
    try:
        result = run_component_capability(name, script, args, timeout=timeout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise HTTPException(status_code=422, detail=f"组件操作失败：{type(exc).__name__}") from exc
    if not result.get("ok"):
        raise HTTPException(status_code=422, detail=result.get("error") or "组件操作失败")
    return result


def _get_container(tool: dict):
    container = tool.get("container")
    if not container or tool["driver"] != "docker":
        raise HTTPException(status_code=400, detail="该组件不由 docker 管理")
    try:
        return _client().containers.get(container)
    except docker.errors.NotFound:
        raise HTTPException(status_code=404, detail="容器未部署（对应 profile 未启用）")


def control_tool(name: str, action: str) -> dict:
    tool = get_tool(name)
    if action == "deploy":
        from .initialization import catalog
        if name in catalog.load():
            raise HTTPException(status_code=409, detail="请打开「配置与部署」向导，选择组件、填写配置并确认计划。")
        start_deploy(tool)  # 异步：前端轮询 deploy-log 看实时进度
        return {"ok": True, "name": name, "action": action, "via": "async"}
    c = _get_container(tool)
    if action == "start":
        c.start()
    elif action == "stop":
        c.stop(timeout=10)
    elif action == "restart":
        c.restart(timeout=10)
    else:
        raise HTTPException(status_code=400, detail="不支持的操作")
    return {"ok": True, "name": name, "action": action}


# ---------- 异步部署（实时进度） ----------

_deploy_tasks: dict = {}
_deploy_lock = threading.Lock()


def start_deploy(tool: dict):
    """后台线程执行 compose up -d，输出行实时收集供前端轮询"""
    name = tool["name"]
    with _deploy_lock:
        task = _deploy_tasks.get(name)
        if task and task["state"] == "running":
            raise HTTPException(status_code=409, detail="该组件正在部署中")
        _deploy_tasks[name] = {"state": "running", "lines": []}
    record("component.deploy.request", name, result="started")
    ctx = contextvars.copy_context()
    threading.Thread(target=ctx.run, args=(_deploy_worker, tool), daemon=True).start()


def _deploy_worker(tool: dict):
    import subprocess as sp
    name = tool["name"]
    task = _deploy_tasks[name]
    record("component.deploy", name, result="started")

    def emit(line: str):
        task["lines"].append(line)
        del task["lines"][:-200]  # 只保留最近 200 行

    emit(f"$ compose up（组件定义 {Path(tool['_dir']).name}/compose.yml）")
    rendered = None
    try:
        args, env, rendered = _compose_up_cmd(tool)
        with _compose_lock:
            _ensure_network()
            proc = sp.Popen(args, env=env, stdout=sp.PIPE, stderr=sp.STDOUT,
                            encoding="utf-8", errors="replace")
            for line in proc.stdout:
                emit(line.rstrip())
            proc.wait(timeout=900)
        if proc.returncode == 0:
            emit("✔ 部署完成")
            task["state"] = "done"
            from .db import audit
            audit("supervisor", "tool.deploy", name)
            record("component.deploy", name)
        else:
            emit(f"✘ 部署失败（exit {proc.returncode}）")
            task["state"] = "error"
            record("component.deploy", name, result="failed", exit_code=proc.returncode)
    except Exception as e:  # noqa: BLE001 - 部署线程兜底
        emit(f"✘ {type(e).__name__}: {e}")
        task["state"] = "error"
        record("component.deploy", name, result="failed", error_class=type(e).__name__)
    finally:
        if rendered:
            Path(rendered).unlink(missing_ok=True)  # 临时明文即用即删
        from .db import close
        close()


def deploy_status(name: str) -> dict:
    task = _deploy_tasks.get(name)
    if not task:
        return {"state": "idle", "lines": []}
    return {"state": task["state"], "lines": task["lines"]}


def tool_logs(name: str, tail: int = 300) -> str:
    c = _get_container(get_tool(name))
    tail = max(1, min(tail, 2000))
    return c.logs(tail=tail, timestamps=True).decode("utf-8", errors="replace")


def tool_detail(name: str) -> dict:
    tool = get_tool(name)
    info = {**tool}
    info["status"] = container_status(tool.get("container"))
    if tool["driver"] == "docker" and info["status"] not in ("absent", "unknown"):
        c = _get_container(tool)
        state = c.attrs["State"]
        started = state.get("StartedAt", "")
        uptime_sec = None
        if state.get("Running") and started:
            try:
                from datetime import datetime, timezone
                t0 = datetime.fromisoformat(started.replace("Z", "+00:00"))
                uptime_sec = int((datetime.now(timezone.utc) - t0).total_seconds())
            except ValueError:
                pass
        info["detail"] = {
            "image": c.image.tags[0] if c.image.tags else str(c.image.id)[:19],
            "started_at": started,
            "uptime_sec": uptime_sec,
            "restart_count": c.attrs.get("RestartCount", 0),
            "health": (state.get("Health") or {}).get("Status"),
            "ports": c.attrs.get("NetworkSettings", {}).get("Ports") or {},
        }
    return info
