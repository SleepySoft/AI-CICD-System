"""层1-B：配置写入文件（.env + vault）的契约。

这一层是解耦的**前半段**：不管配置是谁给的（向导、API、脚本），
只要经过 persist，落地结果必须满足同一组契约——这组契约就是层2 的输入格式。

重点：秘密不能以明文进 .env（ADR-0045 糊化成 VAULT: 引用），
管理员口令根本不进 .env（它是"一次性凭据"，不是环境变量）。
"""
from __future__ import annotations

import hashlib
import os
import sys

import pytest

from chronicler.app.initialization import catalog, config_store
from chronicler.app.vault import store as vault_store
from chronicler.app.vault import sync as vault_sync

pytestmark = pytest.mark.cicd


def _components(sandbox):
    sandbox.component("demo", fields=[{
        "key": "DEMO_API_TOKEN", "label": "演示令牌", "kind": "secret", "required": True,
        "secret_type": "api-token", "generate": "token", "generate_length": 24,
        "rotation_risk": "low", "help": "演示用令牌。",
    }])
    return catalog.load()


def test_persist_bootstraps_env_from_example_keeping_comments(sandbox):
    entries = catalog.load()
    assert not sandbox.env_path.exists()
    target = config_store.persist({"BASE_DOMAIN": "localhost", "TZ": "UTC"}, entries)
    assert target == sandbox.env_path
    text = sandbox.env_text()
    assert "# ============================================================" in text       # 注释结构保留
    assert "POSTGRES_USER=aisys" in text                                              # 未提交的键原样保留
    assert sandbox.env_kv()["TZ"] == "UTC"
    assert sandbox.env_kv()["BASE_DOMAIN"] == "localhost"
    assert text.endswith("\n")


def test_persist_updates_existing_and_appends_new_keys(sandbox):
    entries = catalog.load()
    config_store.persist({"BASE_DOMAIN": "localhost"}, entries)
    # 第二次：改一个已存在的、加一个白名单内的新键
    config_store.persist({"BASE_DOMAIN": "internal.example.org", "DATA_ROOT": "/srv/aisystem"}, entries)
    text = sandbox.env_text()
    assert text.count("BASE_DOMAIN=") == 1        # 不重复追加
    assert sandbox.env_kv()["BASE_DOMAIN"] == "internal.example.org"
    assert sandbox.env_kv()["DATA_ROOT"] == "/srv/aisystem"
    assert "POSTGRES_PASSWORD=aisys_pg_change_me" in text  # 依然没被动过
    assert "# ---------- PostgreSQL ----------" in text    # 注释仍在原位


def test_persist_ignores_keys_outside_the_allowlist(sandbox):
    """persist 只写白名单键：随便塞一个组件没声明的键不进 .env（防注入/防串配置）。"""
    entries = catalog.load()
    config_store.persist({"HTTP_PORT": "9090", "EVIL_KEY": "x"}, entries)
    kv = sandbox.env_kv()
    assert kv["HTTP_PORT"] == "80"      # 模板值未被覆盖（键不属于任何组件声明）
    assert "EVIL_KEY" not in kv


def test_persist_is_idempotent(sandbox):
    entries = catalog.load()
    config_store.persist({"BASE_DOMAIN": "localhost"}, entries)
    first = sandbox.env_text()
    config_store.persist({"BASE_DOMAIN": "localhost"}, entries)
    assert sandbox.env_text() == first


def test_persist_rejects_newline_injection(sandbox):
    entries = catalog.load()
    config_store.persist({"BASE_DOMAIN": "ok"}, entries)
    with pytest.raises(ValueError, match="换行"):
        config_store.persist({"BASE_DOMAIN": "evil\nINJECTED=1"}, entries)
    assert "INJECTED" not in sandbox.env_text()


def test_secret_is_masked_in_env_and_lives_in_vault(sandbox):
    entries = _components(sandbox)
    config_store.set_secrets({"DEMO_API_TOKEN": "tok-live-abcdef"})
    config_store.persist({}, entries)
    text = sandbox.env_text()
    assert "tok-live-abcdef" not in text                        # 明文绝不落 .env
    assert f"DEMO_API_TOKEN={vault_sync.VAULT_PREFIX}demo/DEMO_API_TOKEN" in text
    row = vault_store.find("demo", "DEMO_API_TOKEN")
    assert row, "秘密必须双写进 vault"
    assert row["sha256"] == hashlib.sha256(b"tok-live-abcdef").hexdigest()


def test_admin_credentials_never_land_in_env(sandbox):
    entries = catalog.load()
    config_store.set_secrets({"INIT_ADMIN_USERNAME": "root-ops",
                              "INIT_ADMIN_PASSWORD": "admin-pass-1234"})
    config_store.persist({}, entries)
    text = sandbox.env_text()
    assert "admin-pass-1234" not in text
    assert "INIT_ADMIN_PASSWORD" not in text
    assert "INIT_ADMIN_USERNAME" not in text
    # 但仍在进程内可用：执行阶段要靠它建管理员
    assert config_store.consume_admin() == ("root-ops", "admin-pass-1234")


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 不区分 POSIX 文件模式")
def test_env_file_is_readable_only_by_owner(sandbox):
    entries = catalog.load()
    config_store.persist({"BASE_DOMAIN": "localhost"}, entries)
    assert oct(os.stat(sandbox.env_path).st_mode)[-3:] == "600"


def test_critical_encryption_key_cannot_be_rotated_in_place(sandbox):
    sandbox.component("demo", fields=[{
        "key": "DEMO_DATA_KEY", "label": "数据加密密钥", "kind": "secret", "required": True,
        "secret_type": "encryption-key", "generate": "hex", "generate_length": 64,
        "rotation_risk": "critical", "help": "静态数据加密密钥，更换会使旧数据不可解。",
    }])
    entries = catalog.load()
    config_store.set_secrets({"DEMO_DATA_KEY": "k" * 64})
    config_store.persist({}, entries)
    assert f"DEMO_DATA_KEY={vault_sync.VAULT_PREFIX}demo/DEMO_DATA_KEY" in sandbox.env_text()

    config_store.set_secrets({"DEMO_DATA_KEY": "r" * 64})
    with pytest.raises(ValueError, match="不可直接更换"):
        config_store.persist({}, entries)


def test_load_environment_reads_back_masked_secret(sandbox):
    """文件 → 进程环境：层2/层3 只依赖这一步，不依赖界面会话。"""
    entries = _components(sandbox)
    config_store.set_secrets({"DEMO_API_TOKEN": "tok-roundtrip"})
    config_store.persist({"BASE_DOMAIN": "localhost"}, entries)
    config_store.clear()

    saved = {key: os.environ.pop(key) for key in ("DEMO_API_TOKEN", "BASE_DOMAIN") if key in os.environ}
    try:
        config_store.load_environment(entries)
        assert os.environ["BASE_DOMAIN"] == "localhost"
        assert os.environ["DEMO_API_TOKEN"] == "tok-roundtrip"   # VAULT: 引用被还原
    finally:
        os.environ.update(saved)
