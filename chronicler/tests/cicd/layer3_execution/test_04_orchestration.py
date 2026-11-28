"""层3：计划 → 执行编排（假执行器，不碰 Docker/网络）。

这里测的是"从文件出发的执行引擎"本身：
   persist（写 .env）→ admin（建管理员）→ 每个组件 deploy/ready/configure/verify → finalize

用假执行器替换真实动作，只观察**调度语义**：
- 依赖满足才执行；一个组件失败，下游必须被 blocked 而不是照跑；
- retry 只重置未完成的步骤，已成功的步骤不重跑（否则会重复部署）；
- cancel 停在当前步骤，运行标记 canceled；
- 错误摘要里的秘密必须被抹掉。
"""
from __future__ import annotations

import pytest

from chronicler.app.initialization import catalog, config_store, orchestrator, planner, store

pytestmark = pytest.mark.cicd


@pytest.fixture()
def ctx(sandbox, no_thread, monkeypatch):
    """记录执行轨迹的上下文（所有替换都走 monkeypatch，测试结束自动还原）。"""
    store.ensure_installation()
    calls: list[tuple[str, str]] = []
    failing: set[str] = set()

    def fake_deploy(tool):
        calls.append((tool["name"], "deploy"))
        if tool["name"] in failing:
            raise RuntimeError(f"deploy 失败：{tool['name']}")

    def fake_ready(name, timeout):
        calls.append((name, "ready"))

    def fake_hook(name, action):
        calls.append((name, {"apply": "configure", "check": "verify"}[action]))

    monkeypatch.setattr(orchestrator, "deploy_component", fake_deploy)
    monkeypatch.setattr(orchestrator, "_wait_ready", fake_ready)
    monkeypatch.setattr(orchestrator, "_hook", fake_hook)
    monkeypatch.setattr(orchestrator, "get_tool",
                        lambda name: {"name": name, "driver": "docker", "container": f"c-{name}"})
    # 业务库（PG）在这个测试里不参与：层3 只测调度语义。
    # 审计写业务库（audit_log）；层3 只测调度语义，不需要审计落库。
    class _NullContext:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    for module in (orchestrator, config_store):
        monkeypatch.setattr(module, "record", lambda *a, **k: None)
        monkeypatch.setattr(module, "scope", _NullContext, raising=False)
        monkeypatch.setattr(module, "stage", _NullContext, raising=False)
        monkeypatch.setattr(module, "operation", _NullContext, raising=False)
    monkeypatch.setattr(orchestrator, "_ensure_admin", lambda: calls.append(("", "admin")))
    orchestrator.db.init()                       # 先建好 SQLite 表（含 audit_log）
    monkeypatch.setattr(orchestrator.db, "init", lambda *a, **k: None)
    yield {"calls": calls, "failing": failing}


def _plan_for(sandbox, profile="custom", selections=("demo",), values=None, secrets=None):
    store.save_draft("plan", profile, list(selections), values or {}, {})
    draft = store.get_draft()
    plan = planner.build(profile, list(selections), values or {}, draft["revision"], None)
    saved = orchestrator.save_plan(plan)
    config_store.clear()
    config_store.set_secrets(secrets or {"INIT_ADMIN_PASSWORD": "admin-pass-1234",
                                         "CHRONICLER_SECRET": "s" * 24})
    run_id = orchestrator.create_run(saved["id"])
    return run_id, plan


def _steps(run_id):
    return store.all_("SELECT component,phase,status,attempt,error_summary FROM setup_steps "
                      "WHERE run_id=? ORDER BY ordinal", (run_id,))


def test_full_run_produces_env_admin_and_ordered_phases(sandbox, ctx):
    sandbox.component("db", dependency_only=True)
    sandbox.component("app", depends=["db"], profiles=["custom"])
    entries = catalog.load()
    run_id, plan = _plan_for(sandbox, selections=["app"], values={"BASE_DOMAIN": "localhost"})

    orchestrator._run(run_id, plan)

    assert store.one("SELECT status FROM setup_runs WHERE id=?", (run_id,))["status"] == "success"
    statuses = {(step["component"], step["phase"]): step["status"] for step in _steps(run_id)}
    for component in ("", "db", "app"):
        for phase in ("persist", "admin", "finalize") if component == "" else ("deploy", "ready", "configure", "verify"):
            assert statuses[(component, phase)] == "success", (component, phase)

    # 同一组件内部相位必须有序；依赖组件的 deploy 必须早于被依赖组件之外的任何 app 相位
    per_component = [name for name, phase in ctx["calls"]]
    for component in ("db", "app"):
        phases = [phase for name, phase in ctx["calls"] if name == component]
        assert phases == ["deploy", "ready", "configure", "verify"]
    assert per_component.index("db") < per_component.index("app")

    assert sandbox.env_path.is_file()
    assert sandbox.env_kv()["BASE_DOMAIN"] == "localhost"
    installation = store.one("SELECT lifecycle,active_run_id,completed_plan_hash FROM installation WHERE id=1")
    assert installation["lifecycle"] == "ready"
    assert installation["active_run_id"] is None
    assert installation["completed_plan_hash"] == plan["plan_hash"]


def test_dependency_failure_blocks_downstream_instead_of_running(sandbox, ctx):
    sandbox.component("db", dependency_only=True)
    sandbox.component("app", depends=["db"], profiles=["custom"])
    _plan_for(sandbox, selections=["app"])
    ctx["failing"].add("db")
    run_id = store.one("SELECT id FROM setup_runs ORDER BY id DESC LIMIT 1")["id"]
    plan = orchestrator.get_plan(store.one("SELECT plan_id FROM setup_runs WHERE id=?", (run_id,))["plan_id"])

    orchestrator._run(run_id, plan)

    assert store.one("SELECT status FROM setup_runs WHERE id=?", (run_id,))["status"] == "failed"
    statuses = {(step["component"], step["phase"]): step["status"] for step in _steps(run_id)}
    # 同组件内：deploy 失败后其余相位停在 pending（retry 时会被重新调度）
    assert statuses[("db", "deploy")] == "failed"
    assert statuses[("db", "ready")] == "pending"
    # 下游组件：整条被 blocked，一步都不许跑
    assert statuses[("app", "deploy")] == "blocked"
    assert statuses[("app", "verify")] == "blocked"
    assert ("app", "deploy") not in ctx["calls"]


def test_retry_keeps_successful_steps_and_finishes(sandbox, ctx):
    sandbox.component("db", dependency_only=True)
    sandbox.component("app", depends=["db"], profiles=["custom"])
    _plan_for(sandbox, selections=["app"])
    ctx["failing"].add("app")
    run_id = store.one("SELECT id FROM setup_runs ORDER BY id DESC LIMIT 1")["id"]
    plan = orchestrator.get_plan(store.one("SELECT plan_id FROM setup_runs WHERE id=?", (run_id,))["plan_id"])

    orchestrator._run(run_id, plan)
    before = {(step["component"], step["phase"]): step for step in _steps(run_id)}
    assert before[("app", "deploy")]["status"] == "failed"
    assert before[("db", "verify")]["status"] == "success"

    ctx["failing"].clear()
    orchestrator.retry(run_id)
    retry_plan = orchestrator.get_plan(store.one("SELECT plan_id FROM setup_runs WHERE id=?", (run_id,))["plan_id"])
    orchestrator._run(run_id, retry_plan)

    after = {(step["component"], step["phase"]): step for step in _steps(run_id)}
    assert after[("db", "verify")]["attempt"] == before[("db", "verify")]["attempt"]  # 成功步骤没重跑
    assert after[("app", "deploy")]["attempt"] == before[("app", "deploy")]["attempt"] + 1
    assert store.one("SELECT status FROM setup_runs WHERE id=?", (run_id,))["status"] == "success"


def test_cancel_stops_the_run(sandbox, ctx):
    sandbox.component("slow", profiles=["custom"])
    _plan_for(sandbox, selections=["slow"])
    run_id = store.one("SELECT id FROM setup_runs ORDER BY id DESC LIMIT 1")["id"]
    plan = orchestrator.get_plan(store.one("SELECT plan_id FROM setup_runs WHERE id=?", (run_id,))["plan_id"])
    orchestrator.cancel(run_id)

    orchestrator._run(run_id, plan)

    assert store.one("SELECT status FROM setup_runs WHERE id=?", (run_id,))["status"] == "canceled"
    # persist 之前就被取消：组件一步都没动
    assert [step["status"] for step in _steps(run_id) if step["component"]] == ["pending"] * 4


def test_chronicler_only_run_needs_no_components(sandbox, ctx):
    """只装 Chronicler 本体（无组件）：persist + admin + finalize 就能走完，不需要 Docker。"""
    _plan_for(sandbox, profile="chronicler-only", selections=[])
    run_id = store.one("SELECT id FROM setup_runs ORDER BY id DESC LIMIT 1")["id"]
    plan = orchestrator.get_plan(store.one("SELECT plan_id FROM setup_runs WHERE id=?", (run_id,))["plan_id"])

    orchestrator._run(run_id, plan)

    assert store.one("SELECT status FROM setup_runs WHERE id=?", (run_id,))["status"] == "success"
    assert sandbox.env_path.is_file()
    assert ("", "admin") in ctx["calls"]
    assert not [call for call in ctx["calls"] if call[0]]


def test_step_error_summary_redacts_secrets(sandbox, ctx):
    sandbox.component("leaky", profiles=["custom"])
    secret = "extremely-secret-value-42"
    _plan_for(sandbox, selections=["leaky"], secrets={"INIT_ADMIN_PASSWORD": secret,
                                                      "CHRONICLER_SECRET": "s" * 24})
    run_id = store.one("SELECT id FROM setup_runs ORDER BY id DESC LIMIT 1")["id"]
    plan = orchestrator.get_plan(store.one("SELECT plan_id FROM setup_runs WHERE id=?", (run_id,))["plan_id"])

    def leaky_deploy(tool):
        raise RuntimeError(f"连接失败，凭据 {secret} 无效")

    orchestrator.deploy_component = leaky_deploy
    orchestrator._run(run_id, plan)

    blob = str(_steps(run_id)) + str(store.all_("SELECT message FROM setup_events WHERE run_id=?", (run_id,)))
    assert secret not in blob
    assert "[REDACTED]" in blob
