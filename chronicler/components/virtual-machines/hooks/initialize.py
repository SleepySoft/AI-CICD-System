"""虚拟机组件初始化钩子：配置和验证都只做只读 probe，不自动提权安装宿主软件。"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in {"apply", "check"}:
        print("用法: initialize.py apply|check", file=sys.stderr)
        return 2
    hook = Path(__file__).with_name("vm.py")
    result = subprocess.run(
        [sys.executable, str(hook), "probe"],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    lines = (result.stdout or "").strip().splitlines()
    payload = {}
    if lines:
        try:
            payload = json.loads(lines[-1])
        except json.JSONDecodeError:
            pass
    if result.returncode or not payload.get("ok"):
        message = payload.get("error") or (result.stderr or "VM probe 失败").strip()
        print(message, file=sys.stderr)
        return 1
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
