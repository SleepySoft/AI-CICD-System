"""单入口发布清单。管理端只能选择组件自述的路由。"""
import hashlib
import ipaddress
import json
import os
import re
import tempfile
import threading
from urllib.parse import urlsplit

import httpx

from .config import Cfg
from .data_paths import validate_external_path
from .runtime import PROFILE

_NAME = re.compile(r"[a-z0-9][a-z0-9-]*")
_KEY = re.compile(r"[A-Z][A-Z0-9_]*")
_lock = threading.Lock()


def origin():
    raw = os.environ.get("LAN_IP")
    if not raw:
        return ""
    ip = ipaddress.IPv4Address(raw)
    if ip.is_unspecified or ip.is_loopback or ip.is_multicast or ip.is_link_local:
        raise ValueError("请输入服务器可由局域网访问的 IPv4 地址")
    port = int(os.environ.get("LAN_HTTP_PORT", "8088"))
    if not 1 <= port <= 65535:
        raise ValueError("统一入口端口超出范围")
    scheme = os.environ.get("LAN_SCHEME", "http")
    if scheme not in {"http", "https"}:
        raise ValueError("LAN_SCHEME 必须为 http 或 https")
    standard_port = 443 if scheme == "https" else 80
    return f"{scheme}://{ip}" + (f":{port}" if port != standard_port else "")


def describe(tools):
    routes = {}
    used_paths = set()
    for tool in tools:
        obj = tool.get("ingress")
        if not obj:
            continue
        name = tool["name"]
        path = obj["path"]
        service = tool.get("compose_service") or name
        port = obj["port"]
        forward = obj.get("forward", "preserve")
        if (not _NAME.fullmatch(name) or not _NAME.fullmatch(service)
                or not re.fullmatch(r"/[a-z][a-z0-9-]*/", path)
                or path in {"/api/", "/setup-assets/", "/vendor/", "/m/", "/start/"}
                or path in used_paths or type(port) is not int or not 1 <= port <= 65535
                or forward not in {"preserve", "strip"}):
            raise ValueError("组件路由声明无效或冲突")
        used_paths.add(path)
        routes[name] = {"path": path, "upstream": f"{service}:{port}"}
        if forward == "strip":
            routes[name]["forward"] = forward
        if obj.get("sandbox"):
            routes[name]["sandbox"] = True
    return routes


def compose_environment(tool):
    obj = tool.get("ingress")
    if not (obj or tool.get("ingress_environment")):
        return {}
    base = origin()
    if not base:
        return {}
    path = describe([tool])[tool["name"]]["path"] if obj else ""
    parsed = urlsplit(base)
    if obj and obj.get("https_only") and parsed.scheme != "https":
        return {}
    fields = (obj or {}).get("environment", {}) | tool.get("ingress_environment", {})
    result = {}
    for key, value in fields.items():
        if not _KEY.fullmatch(key):
            raise ValueError("组件入口环境变量名非法")
        result[key] = value.format(origin=base, authority=parsed.netloc, host=parsed.hostname,
                                   https="true" if parsed.scheme == "https" else "false",
                                   path=path, prefix=path.rstrip("/"))
    return result


def _location(gateway):
    return validate_external_path(
        Cfg.DATA_ROOT / "private" / gateway["name"] / "routes" / "routes.conf",
        install_root=PROFILE.install_root, label="网关配置")


def prepare(gateway):
    base = origin()
    if not base:
        raise ValueError("部署 Nginx 前必须配置局域网 IPv4")
    environment = {"LAN_SCHEME": urlsplit(base).scheme}
    if os.environ.get("LAN_SSO_REQUIRED") == "true" and environment["LAN_SCHEME"] != "https":
        raise ValueError("统一入口认证要求 HTTPS")
    if environment["LAN_SCHEME"] == "https":
        directory = os.environ.get("LAN_TLS_DIR")
        if not directory:
            raise ValueError("启用 HTTPS 前请设置 LAN_TLS_DIR")
        cert_dir = validate_external_path(directory, install_root=PROFILE.install_root, label="LAN_TLS_DIR")
        for filename in ("cert.pem", "key.pem"):
            path = validate_external_path(cert_dir / filename, install_root=PROFILE.install_root,
                                          label="TLS 凭据")
            data_root = Cfg.DATA_ROOT.resolve()
            if path == data_root or data_root in path.parents or not path.is_file():
                raise ValueError("TLS 凭据必须存在，且须存放在部署目录和 DATA_ROOT 之外")
        environment["LAN_TLS_DIR"] = str(cert_dir)
    _location(gateway).parent.mkdir(parents=True, exist_ok=True)
    return environment


def _catalog(tools):
    gateway = next((tool for tool in tools if tool.get("ingress_gateway")), None)
    base = origin()
    if not gateway or not base:
        raise ValueError("请先配置局域网 IPv4 与端口并部署 Nginx 组件")
    allowed = [tool for tool in tools if urlsplit(base).scheme == "https"
               or not (tool.get("ingress") or {}).get("https_only")]
    routes = describe(allowed)
    if os.environ.get("LAN_SSO_REQUIRED", "false") == "true":
        if urlsplit(base).scheme != "https":
            raise ValueError("统一入口认证要求 HTTPS")
        for tool in allowed:
            route = routes.get(tool["name"])
            if route and not tool["ingress"].get("identity_provider"):
                route["auth"] = "admin" if tool.get("visibility") == "admin" else "user"
    return gateway, routes


def _read(path):
    if not path.is_file():
        return "", []
    data = path.read_text(encoding="utf-8")
    first = data.partition("\n")[0]
    if not first.startswith("# routes: "):
        raise ValueError("网关配置文件缺少受管清单")
    return hashlib.sha256(data.encode()).hexdigest(), json.loads(first.removeprefix("# routes: "))


def _render(routes, enabled):
    enabled = sorted(enabled)
    revision = hashlib.sha256(json.dumps(
        {name: routes[name] for name in enabled}, sort_keys=True).encode()).hexdigest()
    lines = [f"# routes: {json.dumps(enabled)}",
             f'location = /_gateway/revision {{ return 200 "{revision}"; }}']
    for name in enabled:
        route = routes[name]
        path = route["path"]
        forwarding = ["    proxy_pass $route_upstream$request_uri;"]
        if route.get("forward") == "strip":
            # Match the raw URI to retain percent encoding and the query string.
            forwarding = [
                '    set $route_uri "";',
                f'    if ($request_uri ~ "^{path.rstrip("/")}(/.*)$") {{ set $route_uri $1; }}',
                '    if ($route_uri = "") { return 400; }',
                '    proxy_pass $route_upstream$route_uri;',
            ]
        security = []
        if route.get("auth"):
            security.extend([f"    auth_request /_gateway/auth/{route['auth']};",
                             "    error_page 401 = @gateway_login;"])
        if route.get("sandbox"):
            security.append('    add_header Content-Security-Policy "sandbox allow-scripts" always;')
        lines.extend([
            f"location = {path.rstrip('/')} {{ return 308 {path}$is_args$args; }}",
            f"location ^~ {path} {{",
            f"    set $route_upstream http://{route['upstream']};",
            "    set $gateway_upstream_cookie $gateway_without_bootstrap;",
            *forwarding,
            f"    proxy_cookie_path ~^/$ {path};",
            "    proxy_hide_header Service-Worker-Allowed;",
            "    proxy_ignore_headers X-Accel-Redirect;",
            *security,
            "}",
        ])
    return "\n".join(lines) + "\n", revision


def status(tools, *, probe=False):
    if not origin():
        return {"origin": "", "state": "unconfigured", "routes": []}
    gateway, routes = _catalog(tools)
    revision, enabled = _read(_location(gateway))
    expected = _render(routes, set(enabled))[1] if set(enabled) <= routes.keys() and revision else None
    state = "offline"
    health = {}
    try:
        cert_dir = os.environ.get("LAN_TLS_DIR")
        ca_file = os.path.join(cert_dir, "ca.pem") if cert_dir else ""
        verify = True
        if origin().startswith("https://") and os.path.isfile(ca_file):
            import ssl
            verify = ssl.create_default_context(cafile=ca_file)
        with httpx.Client(base_url=origin(), timeout=2, trust_env=False, verify=verify) as client:
            if client.get("/_gateway/health").text == "ok\n":
                response = client.get("/_gateway/revision") if revision else None
                state = "active" if response is None or (
                    response.status_code == 200 and response.text == expected) else "pending"
                if state == "pending" and client.get("/_gateway/rejected").text.strip() == revision:
                    state = "rejected"
                if state == "active" and probe:
                    for tool in tools:
                        name = tool["name"]
                        if name not in enabled or name not in routes:
                            continue
                        suffix = tool["ingress"].get("probe", "")
                        if not re.fullmatch(r"[a-zA-Z0-9/_-]*", suffix):
                            continue
                        try:
                            result = client.get(routes[name]["path"] + suffix)
                            health[name] = result.status_code
                        except httpx.RequestError:
                            health[name] = 0
    except httpx.RequestError:
        pass
    return {
        "origin": origin(), "state": state, "revision": revision,
        "routes": [{
            "name": tool["name"], "label": tool.get("desc") or tool["name"],
            "enabled": tool["name"] in enabled,
            "http_status": health.get(tool["name"]),
            "blocked_reason": tool.get("ingress_blocked", ""),
            **routes.get(tool["name"], {}),
        } for tool in tools if tool.get("url") or tool["name"] in routes],
    }


def publish(tools, enabled, revision):
    gateway, routes = _catalog(tools)
    if len(enabled) != len(set(enabled)) or not set(enabled) <= routes.keys():
        raise ValueError("只能发布已声明的组件路由")
    target = _location(gateway)
    with _lock:
        current, _ = _read(target)
        if revision != current:
            raise FileExistsError("路由配置已变更，请刷新看板")
        content, _ = _render(routes, enabled)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(dir=target.parent, prefix=".routes-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(content)
            os.chmod(temporary, 0o644)
            os.replace(temporary, target)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    return hashlib.sha256(content.encode()).hexdigest()
