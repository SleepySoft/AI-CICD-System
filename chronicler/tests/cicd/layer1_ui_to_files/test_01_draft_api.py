"""层1-A：界面提交 → API 契约（不落盘、不执行）。

这一层只回答一个问题：**用户在向导里点的、填的东西，经 API 之后到底变成了什么**。
关键约束（防回归）：
- 秘密值永不进入草稿/状态响应/数据库文件；
- 未知键、把秘密当普通值提交、格式不符，都必须 422 而不是静默吞掉；
- 运行中禁止改配置（409），避免"改了配置却按旧计划执行"。
"""
from __future__ import annotations

import json

import pytest

from chronicler.app.initialization import config_store, preflight, router as setup_router, store

pytestmark = pytest.mark.cicd


@pytest.fixture()
def docker_ok(monkeypatch):
    """预检不依赖本机 Docker：返回全 pass 的检查结果。"""
    monkeypatch.setattr(preflight, "run", lambda draft, require_docker=False, check_ports=False: {
        "ok": True, "checks": [{"name": "Docker", "status": "pass", "message": "stub"}]})


@pytest.fixture()
def plain_client(sandbox):
    """未解锁的客户端（模拟直接打开 /setup 页面而未持引导码）。"""
    from fastapi.testclient import TestClient
    from chronicler.app.main import create_app

    store.ensure_installation()
    with TestClient(create_app("bootstrap")) as client:
        yield client


def test_draft_requires_bootstrap_session(plain_client):
    assert plain_client.get("/api/setup/draft").status_code == 401
    assert plain_client.get("/api/setup/catalog").status_code == 200  # 目录本身是公开的


def test_port_preview_checks_dependency_and_unsaved_input(app_client, sandbox, monkeypatch):
    import socket

    sandbox.component("caddy", dependency_only=True, fields=[
        {"key": "HTTP_PORT", "kind": "port", "default": 80, "bind_address_key": "CADDY_BIND_IP"},
    ])
    sandbox.component("webapp", depends=["caddy"])
    sandbox.component("nginx", fields=[
        {"key": "LAN_HTTP_PORT", "kind": "port", "default": 8088, "bind_address_key": "LAN_IP"},
    ])
    monkeypatch.setattr(preflight, "_published_tcp_ports", lambda: {})
    monkeypatch.setattr(preflight, "_windows_excluded_tcp_ranges", lambda: [])
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        occupied = listener.getsockname()[1]
        sandbox.env_path.write_text(f"HTTP_PORT={occupied}\n", encoding="utf-8")
        selection = {"profile": "custom", "selections": ["nginx", "webapp"],
                     "values": {"LAN_IP": "127.0.0.1", "LAN_HTTP_PORT": occupied}}
        before = app_client.get("/api/setup/draft").json()["revision"]
        preview = app_client.post("/api/setup/preflight/ports", json=selection)
        assert preview.status_code == 200, preview.text
        checks = {item["component"]: item for item in preview.json()["checks"]}
        assert checks["caddy"]["status"] == checks["nginx"]["status"] == "block"
        assert "nginx" in checks["caddy"]["message"] and "caddy" in checks["nginx"]["message"]
        assert app_client.get("/api/setup/draft").json()["revision"] == before

        selection["selections"] = ["nginx"]
        preview = app_client.post("/api/setup/preflight/ports", json=selection)
        check, = preview.json()["checks"]
        assert check["status"] == "block"
        assert "宿主端口已被占用" in check["message"]


def test_admin_can_plan_component_reconfiguration_without_bootstrap_password(
        plain_client, sandbox, docker_ok, monkeypatch):
    from chronicler.app import auth

    sandbox.component("demo", profiles=["custom"])
    store.execute("UPDATE installation SET bootstrap_closed_at=1 WHERE id=1")
    monkeypatch.setattr(auth, "current_user",
                        lambda request: {"role": "admin", "username": "operator"})

    saved = plain_client.put("/api/setup/draft", json={
        "stage": "plan", "profile": "custom", "selections": ["demo"],
        "values": {}, "secrets": {"CHRONICLER_SECRET": "session-secret-for-test"},
    })
    assert saved.status_code == 200
    assert not saved.json()["secrets"].get("INIT_ADMIN_PASSWORD")

    response = plain_client.post("/api/setup/plan")
    assert response.status_code == 200, response.text
    plan = response.json()
    assert [item["name"] for item in plan["components"]] == ["demo"]
    assert "admin" not in {step["phase"] for step in plan["actions"]}


def test_component_plan_keeps_unrelated_config_and_vault_entries(
        plain_client, sandbox, docker_ok, monkeypatch):
    from chronicler.app import auth
    from chronicler.app.initialization import catalog, orchestrator
    from chronicler.app.vault import store as vault

    def fields(prefix):
        return [
            {"key": f"{prefix}_SETTING", "kind": "text"},
            {"key": f"{prefix}_PASSWORD", "kind": "secret", "secret_type": "password",
             "generate": "password", "generate_length": 20, "rotation_risk": "low",
             "help": "测试密码"},
        ]

    sandbox.component("target", depends=["dependency"], fields=fields("TARGET"))
    sandbox.component("dependency", dependency_only=True, fields=fields("DEP"))
    sandbox.component("other", fields=fields("OTHER"))
    entries = catalog.load()
    config_store.set_secrets({"OTHER_PASSWORD": "original-password",
                              "CHRONICLER_SECRET": "original-session-secret"})
    config_store.persist({"BASE_DOMAIN": "current.example", "OTHER_SETTING": "current"}, entries)
    config_store.clear()
    store.execute("UPDATE installation SET bootstrap_closed_at=1 WHERE id=1")
    monkeypatch.setattr(auth, "current_user", lambda request: {"role": "admin", "username": "operator"})

    # A previous full draft stages a different component's configuration and secrets.
    assert plain_client.put("/api/setup/draft", json={
        "profile": "full", "values": {"OTHER_SETTING": "stale", "BASE_DOMAIN": "stale.example"},
        "secrets": {"OTHER_PASSWORD": "staged-other-password", "CHRONICLER_SECRET": "staged-session-key"},
    }).status_code == 200
    assert plain_client.put("/api/setup/draft", json={
        "profile": "custom", "selections": ["target"],
        "values": {"TARGET_SETTING": "new", "DEP_SETTING": "new-dependency",
                   "OTHER_SETTING": "stale", "BASE_DOMAIN": "stale.example"},
        "secrets": {"TARGET_PASSWORD": "target-password", "DEP_PASSWORD": "dependency-password"},
    }).status_code == 200
    response = plain_client.post("/api/setup/plan")
    assert response.status_code == 200, response.text
    plan = response.json()
    assert not plan["include_globals"]
    assert plan["values"] == {"TARGET_SETTING": "new", "DEP_SETTING": "new-dependency"}

    orchestrator._run_action(1, plan, "", "persist")
    values = sandbox.env_kv()
    assert values["BASE_DOMAIN"] == "current.example"
    assert values["OTHER_SETTING"] == "current"
    assert values["TARGET_SETTING"] == "new"
    assert values["DEP_SETTING"] == "new-dependency"
    for scope, key, value in [
        ("other", "OTHER_PASSWORD", b"original-password"),
        ("infra", "CHRONICLER_SECRET", b"original-session-secret"),
        ("target", "TARGET_PASSWORD", b"target-password"),
        ("dependency", "DEP_PASSWORD", b"dependency-password"),
    ]:
        assert vault.decrypt_value(vault.find(scope, key)) == value


def test_bootstrap_code_is_single_use(plain_client, sandbox):
    from chronicler.app.initialization import security

    code = security.issue_code()
    assert plain_client.post("/api/setup/unlock", json={"code": code}).status_code == 200
    # 同一个码第二次必定失败（一次性能力），且错误信息不泄露哈希
    again = plain_client.post("/api/setup/unlock", json={"code": code})
    assert again.status_code in (401, 410)
    assert "bootstrap_token_hash" not in again.text


def test_unknown_value_key_is_rejected(app_client, sandbox):
    sandbox.component("demo", profiles=["recommended"])
    response = app_client.put("/api/setup/draft", json={
        "stage": "config", "profile": "recommended", "selections": [],
        "values": {"NOT_A_DECLARED_KEY": "x"},
        "secrets": {},
    })
    assert response.status_code == 422
    assert "未知或必须作为秘密提交的配置键" in response.json()["detail"]
    assert "NOT_A_DECLARED_KEY" in response.json()["detail"]


def test_data_root_cannot_overlap_or_switch_during_setup(app_client, sandbox):
    inside = app_client.put("/api/setup/draft", json={
        "stage": "config", "profile": "chronicler-only", "selections": [],
        "values": {"DATA_ROOT": str(sandbox.install_root / "data")}, "secrets": {},
    })
    assert inside.status_code == 422
    assert "部署目录之外" in inside.json()["detail"]

    switched = app_client.put("/api/setup/draft", json={
        "stage": "config", "profile": "chronicler-only", "selections": [],
        "values": {"DATA_ROOT": str(sandbox.root / "another-data")}, "secrets": {},
    })
    assert switched.status_code == 422
    assert "运行期间不能切换数据根" in switched.json()["detail"]

    draft = app_client.get("/api/setup/draft").json()
    assert draft["values"]["DATA_ROOT"] == str(sandbox.data_root)


def test_secret_declared_field_cannot_be_submitted_as_value(app_client, sandbox):
    sandbox.component("demo", fields=[{
        "key": "DEMO_API_TOKEN", "label": "演示令牌", "kind": "secret",
        "secret_type": "api-token", "generate": "token", "generate_length": 24,
        "rotation_risk": "low", "help": "演示用令牌。",
    }])
    response = app_client.put("/api/setup/draft", json={
        "stage": "config", "profile": "custom", "selections": ["demo"],
        "values": {"DEMO_API_TOKEN": "leak-if-accepted"},
        "secrets": {},
    })
    assert response.status_code == 422
    assert "DEMO_API_TOKEN" in response.json()["detail"]
    # 拒绝之后也不能残留在任何状态里
    assert "leak-if-accepted" not in app_client.get("/api/setup/draft").text


def test_unknown_secret_key_is_rejected(app_client, sandbox):
    response = app_client.put("/api/setup/draft", json={
        "stage": "config", "profile": "custom", "selections": [],
        "values": {}, "secrets": {"SOMETHING_ELSE": "v"},
    })
    assert response.status_code == 422
    assert "未知秘密配置键" in response.json()["detail"]


def test_secret_pattern_and_newline_are_rejected(app_client, sandbox):
    sandbox.component("demo", fields=[{
        "key": "DEMO_PASSWORD", "label": "演示口令", "kind": "secret",
        "secret_type": "password", "generate": "password", "generate_length": 24,
        "pattern": "^[a-z]{8,}$",
        "validation_message": "只允许 8 位以上小写字母",
        "rotation_risk": "low", "help": "演示用口令。",
    }])
    bad_pattern = app_client.put("/api/setup/draft", json={
        "stage": "config", "profile": "custom", "selections": ["demo"],
        "values": {}, "secrets": {"DEMO_PASSWORD": "ABC12345"},
    })
    assert bad_pattern.status_code == 422
    assert "只允许 8 位以上小写字母" in bad_pattern.json()["detail"]

    newline = app_client.put("/api/setup/draft", json={
        "stage": "config", "profile": "custom", "selections": ["demo"],
        "values": {}, "secrets": {"CHRONICLER_SECRET": "abcdefgh\nINJECTED=1"},
    })
    assert newline.status_code == 422
    assert "换行" in newline.json()["detail"]


def test_draft_tracks_revision_and_secret_presence_only(app_client, sandbox):
    sandbox.component("demo", profiles=["recommended"])
    first = app_client.put("/api/setup/draft", json={
        "stage": "config", "profile": "recommended", "selections": [],
        "values": {"BASE_DOMAIN": "localhost"},
        "secrets": {"INIT_ADMIN_PASSWORD": "pass-1234", "CHRONICLER_SECRET": "s" * 24},
    })
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["values"]["BASE_DOMAIN"] == "localhost"
    assert body["secrets"]["INIT_ADMIN_PASSWORD"] is True  # 只记"有值"，不记值
    assert "pass-1234" not in first.text

    second = app_client.put("/api/setup/draft", json={
        "stage": "plan", "profile": "recommended", "selections": [],
        "values": {"BASE_DOMAIN": "localhost"}, "secrets": {},
    })
    assert second.json()["revision"] == body["revision"] + 1
    assert second.json()["stage"] == "plan"
    # 第二次没再提交秘密，但同一进程内的暂存仍有效（presence=True）；
    # 跨进程时会回落到 .env/vault 的实际存在性——这就是层2 的入口条件。
    assert second.json()["secrets"]["INIT_ADMIN_PASSWORD"] is True
    assert "pass-1234" not in second.text


def test_secret_plaintext_never_reaches_database(app_client, sandbox):
    from chronicler.app.config import Cfg

    sandbox.component("demo", profiles=["recommended"])
    app_client.put("/api/setup/draft", json={
        "stage": "config", "profile": "recommended", "selections": [],
        "values": {"BASE_DOMAIN": "localhost"},
        "secrets": {"INIT_ADMIN_PASSWORD": "super-secret-plaintext",
                    "CHRONICLER_SECRET": "another-plaintext-secret"},
    })
    blob = Cfg.db_path().read_bytes()
    assert b"super-secret-plaintext" not in blob
    assert b"another-plaintext-secret" not in blob


def test_status_never_exposes_values(app_client, sandbox):
    app_client.put("/api/setup/draft", json={
        "stage": "config", "profile": "custom", "selections": [],
        "values": {"BASE_DOMAIN": "internal.example.org"}, "secrets": {},
    })
    body = app_client.get("/api/setup/status").text
    assert "internal.example.org" not in body
    assert app_client.get("/api/setup/status").json()["progress"]["stage"] == "config"


def test_draft_edit_is_blocked_while_run_in_progress(app_client, sandbox):
    store.execute("INSERT INTO setup_runs(plan_id,status,started_at) VALUES(1,'running',1)")
    response = app_client.put("/api/setup/draft", json={
        "stage": "config", "profile": "custom", "selections": [],
        "values": {"BASE_DOMAIN": "localhost"}, "secrets": {},
    })
    assert response.status_code == 409
    assert "部署正在执行" in response.json()["detail"]
    store.execute("UPDATE setup_runs SET status='failed' WHERE status='running'")


def test_plan_requires_admin_password(app_client, sandbox, docker_ok):
    sandbox.component("demo", profiles=["recommended"])
    app_client.put("/api/setup/draft", json={
        "stage": "plan", "profile": "recommended", "selections": [],
        "values": {"BASE_DOMAIN": "localhost"}, "secrets": {},
    })
    response = app_client.post("/api/setup/plan")
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert "本地恢复管理员密码" in detail
    assert "会话签名密钥" not in detail


def test_plan_generates_system_secrets_and_requires_manual_password(app_client, sandbox, docker_ok):
    sandbox.component("demo", profiles=["recommended"], fields=[{
        "key": "DEMO_API_TOKEN", "label": "演示令牌", "kind": "secret", "required": True,
        "secret_type": "api-token", "generate": "token", "generate_length": 24,
        "rotation_risk": "low", "help": "演示用令牌。",
    }, {
        "key": "DEMO_ADMIN_PASSWORD", "label": "演示管理员密码", "kind": "secret", "required": True,
        "secret_type": "password", "generate": "password", "generate_length": 20,
        "rotation_risk": "low", "help": "演示登录密码。",
    }])
    body = {
        "stage": "plan", "profile": "recommended", "selections": [],
        "values": {}, "secrets": {"INIT_ADMIN_PASSWORD": "pass-1234"},
    }
    app_client.put("/api/setup/draft", json=body)
    response = app_client.post("/api/setup/plan")
    assert response.status_code == 422
    assert "演示管理员密码" in response.json()["detail"]
    assert not config_store.get_secret("DEMO_API_TOKEN")

    body["secrets"]["DEMO_ADMIN_PASSWORD"] = "manual-test-password"
    assert app_client.put("/api/setup/draft", json=body).status_code == 200
    plan = app_client.post("/api/setup/plan")
    assert plan.status_code == 200, plan.text
    generated_token = config_store.get_secret("DEMO_API_TOKEN")
    assert len(generated_token) == 24 and generated_token not in plan.text
    assert len(config_store.get_secret("CHRONICLER_SECRET")) == 48
    assert app_client.post("/api/setup/plan").status_code == 200
    assert config_store.get_secret("DEMO_API_TOKEN") == generated_token
    config_store.clear()
    execute = app_client.post(f"/api/setup/plans/{plan.json()['id']}/execute")
    assert execute.status_code == 409 and "重新生成计划" in execute.json()["detail"]


def test_draft_reports_lan_origin_without_legacy_suffix(app_client, monkeypatch):
    monkeypatch.setenv("LAN_IP", "192.168.50.240")
    monkeypatch.setenv("LAN_HTTP_PORT", "8443")
    monkeypatch.setenv("LAN_SCHEME", "https")
    monkeypatch.delenv("BASE_DOMAIN", raising=False)
    draft = app_client.get("/api/setup/draft").json()
    assert draft["lan_origin"] == "https://192.168.50.240:8443"
    assert "BASE_DOMAIN" not in draft["values"]


def test_plan_is_persisted_and_replayable(app_client, sandbox, docker_ok):
    sandbox.component("demo", profiles=["recommended"])
    app_client.put("/api/setup/draft", json={
        "stage": "plan", "profile": "recommended", "selections": [],
        "values": {"BASE_DOMAIN": "localhost"},
        "secrets": {"INIT_ADMIN_PASSWORD": "pass-1234", "CHRONICLER_SECRET": "s" * 24},
    })
    planned = app_client.post("/api/setup/plan")
    assert planned.status_code == 200, planned.text
    plan = planned.json()
    assert plan["components"][0]["name"] == "demo"
    assert plan["actions"][0]["phase"] == "persist"
    assert plan["actions"][-1]["phase"] == "finalize"
    again = app_client.get(f"/api/setup/plans/{plan['id']}")
    assert again.status_code == 200
    assert again.json()["plan_hash"] == plan["plan_hash"]


def test_credentials_export_requires_a_plan_first(app_client, sandbox, docker_ok):
    app_client.put("/api/setup/draft", json={
        "stage": "config", "profile": "custom", "selections": [],
        "values": {}, "secrets": {"INIT_ADMIN_PASSWORD": "pass-1234"},
    })
    response = app_client.post("/api/setup/secrets/export")
    assert response.status_code == 409
    assert "请先成功生成当前配置的执行计划" in response.json()["detail"]


def test_diagnostics_contains_no_config_values(app_client, sandbox):
    app_client.put("/api/setup/draft", json={
        "stage": "config", "profile": "custom", "selections": [],
        "values": {"BASE_DOMAIN": "secret-domain.example"}, "secrets": {},
    })
    body = app_client.get("/api/setup/diagnostics").text
    assert "secret-domain.example" not in body
    assert "诊断响应不包含配置值" in body


def test_execute_rejects_plan_from_older_draft(app_client, sandbox, docker_ok, no_thread):
    from chronicler.app.initialization import orchestrator, planner

    sandbox.component("demo", profiles=["recommended"])
    draft = store.save_draft("plan", "recommended", [], {"BASE_DOMAIN": "localhost"}, {})
    plan = planner.build("recommended", [], {"BASE_DOMAIN": "localhost"}, draft["revision"])
    saved = orchestrator.save_plan(plan)
    store.save_draft("config", "recommended", [], {"BASE_DOMAIN": "changed"}, {})
    response = app_client.post(f"/api/setup/plans/{saved['id']}/execute")
    assert response.status_code == 409
    assert "配置已变化" in response.json()["detail"]
