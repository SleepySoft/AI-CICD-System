"""层4：真浏览器走一遍初始化向导（headless Chrome + CDP）。

这一层只验证"界面能不能把人从解锁带到完成"：页面交互、步骤推进、计划渲染、
执行收尾。它不验证具体动作做得好不好——那是层1–3 的事。

依赖：Node（驱动脚本）+ Chrome。缺任一个就 skip，不让 CI 红。
"""
from __future__ import annotations

import json
import os
import queue
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.cicd

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[3]

ENV_EXAMPLE = """\
# 层4 用的最小模板（结构与仓库根 .env.example 一致）
TZ=Asia/Shanghai
BASE_DOMAIN=localhost
HTTP_PORT=80
DATA_ROOT=
"""

CHROME_CANDIDATES = [
    Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Google/Chrome/Application/chrome.exe",
    Path(os.environ.get("PROGRAMFILES(X86)", "C:/Program Files (x86)")) / "Google/Chrome/Application/chrome.exe",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
]


def _chrome() -> str | None:
    if os.environ.get("CICD_E2E_BROWSER"):
        return os.environ["CICD_E2E_BROWSER"]
    for candidate in CHROME_CANDIDATES:
        if candidate.is_file():
            return str(candidate)
    for name in ("google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _node() -> str | None:
    return shutil.which("node")


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture()
def bootstrap_server(tmp_path):
    """临时安装根上起一个 bootstrap 模式的 Chronicler，返回 (base_url, install_root)。"""
    install = tmp_path / "install"
    (install / "components").mkdir(parents=True)
    (install / ".env.example").write_text(ENV_EXAMPLE, encoding="utf-8")
    shutil.copy(HERE / "serve_bootstrap.py", install / "serve.py")

    port = _free_port()
    environment = dict(os.environ)
    environment["PYTHONPATH"] = os.pathsep.join(filter(None, [str(REPO_ROOT), environment.get("PYTHONPATH", "")]))
    process = subprocess.Popen(
        [sys.executable, str(install / "serve.py"), "--port", str(port), "--repo", str(REPO_ROOT)],
        cwd=str(install), env=environment,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
    )
    lines: queue.Queue[str] = queue.Queue()

    def _pump():
        for line in process.stdout:            # type: ignore[union-attr]
            lines.put(line.rstrip())

    threading.Thread(target=_pump, daemon=True).start()

    code = None
    log: list[str] = []
    deadline = time.time() + 40
    while code is None and time.time() < deadline:
        try:
            line = lines.get(timeout=0.5)
        except queue.Empty:
            if process.poll() is not None:
                break
            continue
        log.append(line)
        if line.startswith("CODE="):
            code = line.split("=", 1)[1].strip()
    if code is None:
        process.kill()
        pytest.fail("bootstrap 服务没有起来：\n" + "\n".join(log[-20:]))

    try:
        yield f"http://127.0.0.1:{port}", install, code
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()


@pytest.mark.skipif(_node() is None, reason="未安装 Node，跳过浏览器 e2e")
@pytest.mark.skipif(_chrome() is None, reason="未找到 Chrome/Chromium，跳过浏览器 e2e")
def test_wizard_walks_from_unlock_to_complete(bootstrap_server, tmp_path):
    base, install, code = bootstrap_server
    result_path = tmp_path / "e2e.json"

    completed = subprocess.run(
        [_node(), str(HERE / "wizard-e2e.mjs"),
         "--base", base, "--code", code, "--out", str(result_path)],
        cwd=str(HERE), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
    )
    assert completed.returncode == 0, (
        f"浏览器驱动失败（{completed.returncode}）\nstdout:\n{completed.stdout[-2000:]}\n"
        f"stderr:\n{completed.stderr[-3000:]}")

    result = json.loads(result_path.read_text(encoding="utf-8"))

    # 管理员密码可从页面生成，会话密钥由服务端生成
    assert result["emptyLegacyDomain"] is True
    assert result["secrets"] == {"sessionInput": False, "admin": True, "domain": "e2e.localhost.test"}

    # 计划页：摘要 + 动作清单（无组件时只有 Chronicler 自己的三步）
    assert "计划已生成" in result["plan"]["summary"]
    actions = result["plan"]["actions"]
    assert any("persist" in item.lower() or "保存" in item for item in actions), actions

    # 执行收尾：完成页
    assert result["run"]["title"] == "完成", result["run"]

    # 落盘契约（与层1 同一条缝，但从界面走过来）
    env_text = (install / ".env").read_text(encoding="utf-8")
    assert "BASE_DOMAIN=e2e.localhost.test" in env_text
    assert "VAULT:" in env_text                      # 秘密被糊化，不写明文
    assert "INIT_ADMIN_PASSWORD" not in env_text     # 管理员口令永不落 .env
