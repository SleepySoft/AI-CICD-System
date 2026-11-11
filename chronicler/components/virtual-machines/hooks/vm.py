"""跨平台 VM 能力入口；当前注册 Linux/KVM 后端，CLI 契约保持平台无关。"""
from __future__ import annotations

import argparse
import json
import os
import platform
from pathlib import Path

try:
    from .linux_libvirt import LinuxLibvirtBackend, VmError
except ImportError:  # 直接按文件执行
    from linux_libvirt import LinuxLibvirtBackend, VmError


def _out(payload: dict, code: int = 0) -> int:
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    return code


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description="Chronicler 临时 VM 控制")
    commands = root.add_subparsers(dest="command", required=True)
    commands.add_parser("probe")
    commands.add_parser("list")
    for name in ("create", "status", "destroy"):
        item = commands.add_parser(name)
        item.add_argument("build_id")
    ip = commands.add_parser("ip")
    ip.add_argument("build_id")
    ip.add_argument("--wait", type=int, default=0)
    return root


def _load_install_env() -> None:
    """直接执行 hook 时补读安装根 .env；component_exec 已注入的值优先。"""
    env_file = Path(__file__).resolve().parents[4] / ".env"
    if not env_file.is_file():
        return
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key.startswith("VM_") and value and not value.startswith("VAULT:"):
            os.environ.setdefault(key, value)


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if platform.system() != "Linux":
        return _out({"ok": False, "platform": platform.system().lower(),
                     "backend": "unavailable",
                     "error": "当前版本仅实现 Linux/KVM 后端"}, 2)
    try:
        _load_install_env()
        backend = LinuxLibvirtBackend.from_environment()
        if args.command == "probe":
            result = backend.probe()
        elif args.command == "list":
            result = backend.list()
        elif args.command == "create":
            result = backend.create(args.build_id)
        elif args.command == "status":
            result = backend.status(args.build_id)
        elif args.command == "ip":
            result = backend.ip(args.build_id, wait_seconds=args.wait)
        else:
            result = backend.destroy(args.build_id)
        return _out({"ok": True, "platform": "linux", "backend": "libvirt", **result})
    except VmError as exc:
        return _out({"ok": False, "platform": "linux", "backend": "libvirt",
                     "error": str(exc)}, 1)
    except Exception as exc:  # noqa: BLE001 - CLI 必须给调用方稳定 JSON，细节只给类型
        return _out({"ok": False, "platform": "linux", "backend": "libvirt",
                     "error": f"{type(exc).__name__}: VM 操作失败"}, 1)


if __name__ == "__main__":
    raise SystemExit(main())
