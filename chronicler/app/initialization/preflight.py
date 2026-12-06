"""初始化环境预检：目录、Docker/Compose、组件声明与计划端口。"""
import errno
import ipaddress
import shutil
import socket
import subprocess
import tempfile
import platform
import re
from pathlib import Path

import docker

from ..config import Cfg
from ..runtime import PROFILE
from ..tools import load_tools
from . import catalog, planner


def _check_dir(name: str, path: Path) -> dict:
    try:
        path.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(prefix=".chronicler-write-", dir=path, delete=True):
            pass
        return {"name": name, "status": "pass", "message": f"可写：{path}"}
    except OSError as exc:
        return {"name": name, "status": "block", "message": f"不可写：{path}；请检查目录权限（{exc}）"}


def _published_tcp_ports() -> dict | None:
    from collections import defaultdict

    published = defaultdict(list)
    try:
        client = docker.from_env()
        try:
            for container in client.containers.list():
                bindings = container.attrs.get("NetworkSettings", {}).get("Ports") or {}
                for target, hosts in bindings.items():
                    if target.endswith("/tcp"):
                        for host in hosts or []:
                            address = ipaddress.ip_address(host["HostIp"] or "0.0.0.0")
                            published[int(host["HostPort"])].append((address, container.name))
        finally:
            client.close()
    except (docker.errors.DockerException, ValueError, KeyError):
        return None
    return published


def _overlaps(address, other) -> bool:
    return address.version == other.version and (address == other or address.is_unspecified or other.is_unspecified)


def _probe(address, port: int):
    family = socket.AF_INET if address.version == 4 else socket.AF_INET6
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        if family == socket.AF_INET6:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        sock.bind((str(address), port))


def _linux_tcp_listener(address, port: int) -> bool:
    if platform.system() != "Linux":
        return False
    try:
        result = subprocess.run(
            ["ss", "-H", "-ltn", f"-{address.version}", f"sport = :{port}"],
            capture_output=True, text=True, timeout=2, check=True,
        )
        for line in result.stdout.splitlines():
            host = line.split()[3].rsplit(":", 1)[0].strip("[]").split("%", 1)[0]
            if host == "*" or _overlaps(address, ipaddress.ip_address(host)):
                return True
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        pass
    return False


def saved_port_values(entries: dict) -> dict:
    from .config_store import _parse

    keys = {key for entry in entries.values() for field in entry["component"].get("fields", [])
            if field.get("kind") == "port" for key in (field["key"], field.get("bind_address_key")) if key}
    env_file = PROFILE.install_root / ".env"
    lines, indexes = _parse(env_file if env_file.is_file() else PROFILE.install_root / ".env.example")
    return {key: lines[indexes[key]].partition("=")[2].strip().strip("'\"")
            for key in keys & indexes.keys()}


def _windows_excluded_tcp_ranges() -> list[tuple[int, int]]:
    if platform.system() != "Windows":
        return []
    try:
        result = subprocess.run(
            ["netsh", "interface", "ipv4", "show", "excludedportrange", "protocol=tcp"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=10,
        )
        if result.returncode:
            return []
        return [(int(start), int(end)) for start, end in
                re.findall(r"^\s*(\d+)\s+(\d+)(?:\s+\*)?\s*$", result.stdout, re.MULTILINE)]
    except (OSError, subprocess.SubprocessError):
        return []


def _available_port_suggestion(port: int, excluded: list[tuple[int, int]],
                               preferred: object = None, *, address, used_ports) -> int | None:
    preferred_port = int(preferred) if str(preferred).isdigit() else None
    start = 8080 if port < 1024 else port + 1
    candidates = ([preferred_port] if preferred_port else []) + list(range(start, min(65536, start + 512)))
    checked = set()
    for candidate in candidates:
        if (candidate in checked or candidate in used_ports or not 1 <= candidate <= 65535
                or any(start <= candidate <= end for start, end in excluded)):
            continue
        checked.add(candidate)
        try:
            _probe(address, candidate)
            return candidate
        except OSError:
            continue
    return None


def port_checks(draft: dict, entries: dict | None = None) -> list[dict]:
    entries = entries if entries is not None else catalog.load()
    selected, _ = planner._selected(draft["profile"], draft["selections"], entries)
    saved = saved_port_values(entries)
    values = {**saved, **draft["values"]}
    targets = {}
    checks = []
    for name in sorted(selected):
        for field in entries[name]["component"].get("fields", []):
            if field.get("kind") != "port":
                continue
            key = field["key"]
            label = field.get("label") or key
            value = values.get(key)
            if value in (None, "") and key not in draft["values"]:
                value = field.get("default")
            if value in (None, "") and not field.get("required"):
                continue
            result = {"name": f"{name} · {label}（{key}）", "field_key": key, "component": name}
            if not re.fullmatch(r"[0-9]{1,5}", str(value)) or not 1 <= int(value) <= 65535:
                checks.append({**result, "status": "block", "message": "请输入 1–65535 之间的整数端口"})
                continue
            bind_key = field.get("bind_address_key")
            try:
                address = ipaddress.ip_address(str(values.get(bind_key) or "0.0.0.0").strip("[]"))
            except ValueError:
                checks.append({**result, "status": "block", "message": f"{bind_key} 必须是有效的 IP 地址"})
                continue
            port = int(value)
            result["name"] += f" · {address}:{port}"
            targets.setdefault(port, []).append((address, result, field.get("default")))

    if not targets:
        return checks
    excluded = _windows_excluded_tcp_ranges()
    docker_ports = _published_tcp_ports()
    published = docker_ports or {}
    containers = {tool["name"]: tool.get("container") for tool in load_tools()} if published else {}
    for port, bindings in sorted(targets.items()):
        for address, result, preferred in bindings:
            conflicts = [other["name"] for other_address, other, _ in bindings
                         if result is not other and _overlaps(address, other_address)]
            reserved = next(((start, end) for start, end in excluded
                             if start <= port <= end and address.version == 4), None)
            owners = {name for bound, name in published.get(port, ()) if _overlaps(address, bound)}
            expected = containers.get(result["component"])
            if conflicts:
                reason = "与计划中的宿主端口冲突：" + "、".join(conflicts)
            elif owners - {expected}:
                reason = "已被 Docker 容器占用：" + "、".join(sorted(owners - {expected}))
            elif owners:
                checks.append({**result, "status": "pass", "message": "端口已由该组件使用，可复用"})
                continue
            elif reserved:
                reason = f"Windows 已保留 TCP 端口范围 {reserved[0]}-{reserved[1]}"
            else:
                try:
                    _probe(address, port)
                except OSError as exc:
                    if isinstance(exc, PermissionError):
                        if not _linux_tcp_listener(address, port):
                            checks.append({**result, "status": "warn", "message": "当前进程无权试绑该端口，无法确认可用"})
                            continue
                        exc = OSError(errno.EADDRINUSE, "宿主端口已被占用")
                    if exc.errno == errno.EADDRNOTAVAIL:
                        checks.append({**result, "status": "block", "message": "绑定 IP 不在本机，请检查地址"})
                        continue
                    reason = "宿主端口已被占用" if exc.errno == errno.EADDRINUSE else f"无法绑定端口（{exc}）"
                    if exc.errno == errno.EADDRINUSE and docker_ports is None:
                        reason += "，当前无法读取 Docker，无法确认是否为该组件已在使用"
                else:
                    checks.append({**result, "status": "pass", "message": "端口可用"})
                    continue
            suggestion = _available_port_suggestion(port, excluded, preferred, address=address,
                                                    used_ports=targets.keys() | published.keys())
            remedy = f"建议把 {result['field_key']} 改为 {suggestion}" if suggestion else "请调整端口配置"
            checks.append({**result, "status": "block", "message": f"{reason}；{remedy}"})
    return checks


def requires_docker(selected: set[str]) -> bool:
    return bool(selected) and any(tool["name"] in selected and tool["driver"] == "docker"
                                  for tool in load_tools())


def _check_docker() -> list[dict]:
    checks = []
    try:
        client = docker.from_env()
        try:
            version = client.version().get("Version", "unknown")
        finally:
            client.close()
        checks.append({"name": "Docker", "status": "pass", "message": f"Docker {version} 可用"})
    except (OSError, docker.errors.DockerException) as exc:
        detail = str(exc).lower()
        if isinstance(exc, PermissionError) or "permission denied" in detail or "permissionerror" in detail:
            message = ("所选组件需要 Docker。Chronicler 进程没有访问 Docker 的权限；"
                       "Linux 上请检查 Docker socket 的权限和服务进程的用户组。")
        else:
            message = "所选组件需要 Docker。Chronicler 无法连接 Docker 服务，请检查 Docker 是否已启动。"
        checks.append({"name": "Docker", "status": "block", "message": message})

    executable = shutil.which("docker")
    if executable:
        try:
            result = subprocess.run([executable, "compose", "version", "--short"], capture_output=True,
                                    encoding="utf-8", errors="replace", timeout=15)
            if result.returncode:
                raise RuntimeError((result.stderr or result.stdout).strip())
            checks.append({"name": "Docker Compose", "status": "pass",
                           "message": f"Compose {result.stdout.strip()} 可用"})
        except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
            checks.append({"name": "Docker Compose", "status": "block",
                           "message": f"Compose 不可用；请安装 Docker Compose v2（{exc}）"})
    else:
        checks.append({"name": "Docker Compose", "status": "block",
                       "message": "找不到 docker 命令；请安装 Docker Desktop 或 Docker Engine + Compose v2"})
    return checks


def run(draft: dict, require_docker: bool = False, check_ports: bool = False) -> dict:
    checks = _check_docker() if require_docker else []
    checks.append(_check_dir("安装目录", PROFILE.install_root))
    try:
        from .config_store import normalize_data_root
        requested_root = Path(normalize_data_root(draft.get("values", {}).get("DATA_ROOT", Cfg.DATA_ROOT)))
        if requested_root != Cfg.DATA_ROOT:
            raise ValueError("数据根与当前进程不一致；请停止服务、修改外置 DATA_ROOT 后重启")
        checks.append(_check_dir("外置数据目录", requested_root))
    except ValueError as exc:
        checks.append({"name": "外置数据目录", "status": "block", "message": str(exc)})
    entries = catalog.load()
    invalid = [name for name, entry in entries.items() if entry["error"]]
    checks.append({"name": "组件声明", "status": "block" if invalid else "pass",
                   "message": "无效组件：" + "、".join(invalid) if invalid else f"{len(entries)} 个组件声明有效"})
    if check_ports:
        try:
            checks.extend(port_checks(draft, entries))
        except (TypeError, ValueError) as exc:
            checks.append({"name": "端口配置", "status": "block", "message": f"端口值无效：{exc}"})
    return {"ok": not any(item["status"] == "block" for item in checks), "checks": checks}
