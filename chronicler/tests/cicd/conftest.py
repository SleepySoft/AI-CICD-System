"""CICD 初始化测试的分层夹具（tests/cicd 专用）。

关键约定：**配置（界面）与执行（文件）解耦**，测��按这条缝切开：
  层1 UI/API → 文件（.env/vault）      层2 文件 → 计划（无界面会话）
  层3 计划 → 执行（假执行器）          层4 界面 e2e（真浏览器）

本夹具只做一件事：把安装根、组件目录、数据目录全部换成临时目录，
让任何一层测试都不会读写仓库根目录下的 .env / data。
"""
from __future__ import annotations

import gc
import os
import shutil
import time
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from chronicler.app import db
from chronicler.app import runtime
from chronicler.app.config import Cfg
from chronicler.app.initialization import catalog, config_store, preflight, security, store
from chronicler.app.vault import crypto
from chronicler.app.vault import sync as vault_sync

REPO_ROOT = Path(__file__).resolve().parents[3]
COMPONENTS_SRC = REPO_ROOT / "chronicler" / "components"

# .env.example 是"界面落地"的唯一模板来源：persist 在 .env 不存在时以它为底稿。
ENV_EXAMPLE = """\
# ============================================================
# AISystem 环境变量（测试用模板，结构对齐仓库根 .env.example）
# ============================================================
# ---------- 全局 ----------
TZ=Asia/Shanghai
BASE_DOMAIN=localhost
HTTP_PORT=80
DATA_ROOT=
# ---------- PostgreSQL ----------
POSTGRES_USER=aisys
POSTGRES_PASSWORD=aisys_pg_change_me
"""


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "cicd: 初始化（界面/API → 文件 → 计划 → 执行）分层测试")


class Sandbox:
    """一次测试的独立安装根：install_root/.env + components/ + data/。"""

    def __init__(self, root: Path):
        self.root = root
        self.install_root = root / "install"
        self.components = root / "components"
        self.data_root = root / "install-data"
        self.data = self.data_root / "private" / "chronicler"
        self.public = self.data_root / "public"
        self.workspace = self.data_root / "workspace"
        for path in (self.install_root, self.components, self.data, self.public, self.workspace):
            path.mkdir(parents=True, exist_ok=True)
        (self.install_root / ".env.example").write_text(ENV_EXAMPLE, encoding="utf-8")

    @property
    def env_path(self) -> Path:
        return self.install_root / ".env"

    def env_text(self) -> str:
        return self.env_path.read_text(encoding="utf-8")

    def env_kv(self) -> dict[str, str]:
        result = {}
        for line in self.env_text().splitlines():
            clean = line.strip()
            if clean and not clean.startswith("#") and "=" in clean:
                key, _, value = clean.partition("=")
                result[key.strip()] = value.strip()
        return result

    def component(self, name: str, *, profiles=None, depends=None, fields=None,
                  dependency_only=False, platforms=None, conflicts=None, group="测试组件",
                  readiness=None):
        """造一个最小可用组件声明（setup.yaml + plugin.yaml）。"""
        path = self.components / name
        path.mkdir(parents=True, exist_ok=True)
        (path / "plugin.yaml").write_text(yaml.safe_dump({
            "name": name, "group": group, "desc": f"{name} 描述",
        }, allow_unicode=True), encoding="utf-8")
        (path / "setup.yaml").write_text(yaml.safe_dump({
            "schema_version": 1,
            "profiles": profiles or [],
            "depends_on": depends or [],
            "dependency_only": dependency_only,
            "conflicts_with": conflicts or [],
            "platforms": platforms if platforms is not None else [catalog.current_platform()],
            "fields": fields or [],
            "readiness": readiness or {"kind": "container-health", "timeout_sec": 30},
        }, allow_unicode=True), encoding="utf-8")
        return name


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    box = Sandbox(tmp_path)
    profile = replace(runtime.PROFILE, install_root=box.install_root,
                      components_root=box.components)
    # PROFILE 是 frozen dataclass：各使用方按模块名导入，逐个替换模块级引用。
    # crypto 必须一起换——vault 快照（secrets/secrets.age）的路径由它决定，
    # 漏掉就会把仓库自己的 secrets.age 重写掉。
    for module in (config_store, preflight, vault_sync, crypto):
        if hasattr(module, "PROFILE"):
            monkeypatch.setattr(module, "PROFILE", profile)
    monkeypatch.setattr(Cfg, "DATA", box.data)
    monkeypatch.setattr(Cfg, "DATA_ROOT", box.data_root)
    monkeypatch.setattr(Cfg, "PUBLIC", box.public)
    monkeypatch.setattr(Cfg, "WORKSPACE", box.workspace)
    monkeypatch.setattr(Cfg, "COMPONENTS_DIR", box.components)

    before = dict(os.environ)
    config_store.clear()
    try:
        yield box
    finally:
        config_store.clear()
        db.close()
        for key in set(os.environ) - set(before):
            os.environ.pop(key, None)
        for key, value in before.items():
            os.environ[key] = value
        gc.collect()
        # Windows：SQLite 句柄与 TestClient worker 线程释放有延迟，重试删除
        for _ in range(30):
            try:
                shutil.rmtree(box.root, ignore_errors=False)
                break
            except (PermissionError, OSError):
                gc.collect()
                db.close()
                time.sleep(0.2)


@pytest.fixture()
def app_client(sandbox):
    """带一次性引导会话的 TestClient（等价于用户点开控制台引导链接）。"""
    from fastapi.testclient import TestClient
    from chronicler.app.main import create_app

    store.ensure_installation()
    code = security.issue_code()
    with TestClient(create_app("bootstrap")) as client:
        response = client.post("/api/setup/unlock", json={"code": code})
        assert response.status_code == 200, response.text
        yield client


@pytest.fixture()
def no_thread(monkeypatch):
    """把 orchestrator 的后台线程换成不执行的空壳，测试里手动同步跑 _run。

    注意：只能替换 orchestrator 模块看到的 threading，**不能动全局 threading 模块**——
    ThreadPoolExecutor 的 worker 线程也是用 threading.Thread 创建的，全局替换会让
    as_completed 永久等不到结果（层3 就是这么踩坑的）。
    """
    import threading as real_threading

    import chronicler.app.initialization.orchestrator as orchestrator

    class _InertThread:
        def __init__(self, target=None, args=(), daemon=None, name=None):
            self.target, self.args = target, args

        def start(self):
            return None

        def is_alive(self):
            return False

        def join(self, timeout=None):
            return None

    class _ThreadingShim:
        Thread = _InertThread

        def __getattr__(self, name):
            return getattr(real_threading, name)

    monkeypatch.setattr(orchestrator, "threading", _ThreadingShim())
    return True
