"""层2：文件 → 计划（不依赖界面会话）。

解耦的后半段：**执行侧的输入只有三样**——`.env`（含 VAULT 引用）、组件声明目录、数据库里的草稿版本号。
本层刻意不打开任何 TestClient、不持有引导 cookie，只用 `config_store.load_environment` 复原上下文，
证明"关掉浏览器、换一个进程，仍然能生成同一份计划"。

这一层能抓住的回归：
- 有人把界面状态（草稿、会话、内存秘密）偷偷塞进执行链路；
- 有人改了 .env 的语义（如不再支持 VAULT 引用），离线恢复就失效；
- 计划哈希不只看配置，还混入了与配置无关的东西（不可重现）。
"""
from __future__ import annotations

import pytest

from chronicler.app.initialization import catalog, config_store, orchestrator, planner, store

pytestmark = pytest.mark.cicd


@pytest.fixture(autouse=True)
def _schema(sandbox):
    """层2 不经过 create_app，需要自己把初始化状态表建起来。"""
    store.ensure_installation()
    yield


def _component(sandbox):
    sandbox.component("demo", profiles=["recommended"], fields=[{
        "key": "DEMO_PORT", "label": "演示端口", "kind": "port", "default": 18080,
    }])
    return catalog.load()


def _offline_plan(sandbox, entries, profile="recommended", selections=None):
    """仅凭磁盘上的 .env 复原上下文并生成计划（模拟另一个进程）。

    刻意**不读草稿里的 values**：文件才是执行侧的契约。
    """
    config_store.clear()                       # 丢掉内存里的秘密（相当于重启进程）
    config_store.load_environment(entries)     # 只有 .env 参与
    draft = store.get_draft()
    values = {key: _env_value(sandbox, key) for key in config_store.GLOBAL_VALUE_KEYS
              if _env_value(sandbox, key) is not None}
    presence = config_store.configured_presence(entries)
    plan = planner.build(profile, selections or [], values, draft["revision"], presence)
    return plan, values, presence


def _env_value(sandbox, key):
    return sandbox.env_kv().get(key) if sandbox.env_path.exists() else None


def test_offline_context_rebuilds_plan_without_any_session(sandbox):
    entries = _component(sandbox)
    # 层1 的产物：一份已经落盘的 .env（不必来自界面）
    config_store.persist({"BASE_DOMAIN": "internal.example.org", "DATA_ROOT": "/srv/aisystem"}, entries)
    store.save_draft("config", "recommended", [], {}, {})

    plan, values, _ = _offline_plan(sandbox, entries)

    assert [item["name"] for item in plan["components"]] == ["demo"]
    assert values["BASE_DOMAIN"] == "internal.example.org"     # 值来自文件，不来自草稿
    assert plan["values"]["BASE_DOMAIN"] == "internal.example.org"
    assert plan["actions"][0]["phase"] == "persist"
    assert "plan_hash" in plan


def test_plan_hash_is_reproducible_across_process_restarts(sandbox):
    entries = _component(sandbox)
    config_store.persist({"BASE_DOMAIN": "internal.example.org"}, entries)
    store.save_draft("config", "recommended", [], {}, {})

    first, *_ = _offline_plan(sandbox, entries)
    second, *_ = _offline_plan(sandbox, entries)   # 又"重启"一次
    assert first["plan_hash"] == second["plan_hash"]
    assert first["environment_fingerprint"] == second["environment_fingerprint"]


def test_env_value_change_changes_plan_hash_but_not_components(sandbox):
    entries = _component(sandbox)
    config_store.persist({"BASE_DOMAIN": "a.example.org"}, entries)
    store.save_draft("config", "recommended", [], {}, {})
    first, *_ = _offline_plan(sandbox, entries)

    config_store.persist({"BASE_DOMAIN": "b.example.org"}, entries)
    second, *_ = _offline_plan(sandbox, entries)

    assert first["plan_hash"] != second["plan_hash"]
    assert [c["name"] for c in first["components"]] == [c["name"] for c in second["components"]]


def test_draft_values_never_leak_into_file_driven_plan(sandbox):
    """草稿里写着 A，文件里写着 B：执行侧必须看到 B（文件才是契约）。"""
    entries = _component(sandbox)
    config_store.persist({"BASE_DOMAIN": "from-file.example.org"}, entries)
    store.save_draft("config", "recommended", [], {"BASE_DOMAIN": "from-draft.example.org"}, {})

    plan, values, _ = _offline_plan(sandbox, entries)
    assert values["BASE_DOMAIN"] == "from-file.example.org"
    assert plan["configuration_hash"] != ""
    assert "from-draft.example.org" not in str(plan)


def test_secret_presence_comes_from_disk_not_memory(sandbox):
    sandbox.component("demo", profiles=["recommended"], fields=[{
        "key": "DEMO_API_TOKEN", "label": "演示令牌", "kind": "secret", "required": True,
        "secret_type": "api-token", "generate": "token", "generate_length": 24,
        "rotation_risk": "low", "help": "演示用令牌。",
    }])
    entries = catalog.load()
    config_store.set_secrets({"DEMO_API_TOKEN": "tok-on-disk", "CHRONICLER_SECRET": "s" * 24})
    config_store.persist({"BASE_DOMAIN": "localhost"}, entries)
    config_store.clear()                       # 进程内秘密清空，只剩文件

    presence = config_store.configured_presence(entries)
    assert presence["DEMO_API_TOKEN"] is True   # 从 VAULT: 引用解析出来
    assert presence["CHRONICLER_SECRET"] is True


def test_component_outside_platform_is_rejected_before_any_execution(sandbox):
    sandbox.component("foreign", platforms=["plan9"], profiles=["recommended"])
    entries = catalog.load()
    store.save_draft("config", "recommended", [], {}, {})
    with pytest.raises(planner.PlanError, match="不支持当前平台"):
        planner.build("recommended", [], {}, store.get_draft()["revision"], {})


def test_conflicting_components_are_rejected(sandbox):
    sandbox.component("a", profiles=["custom"], conflicts=["b"])
    sandbox.component("b", profiles=["custom"])
    with pytest.raises(planner.PlanError, match="冲突"):
        planner.build("custom", ["a", "b"], {}, store.get_draft()["revision"], {})


def test_catalog_change_makes_a_confirmed_plan_unusable(sandbox):
    """组件声明变了，旧计划必须失效——否则会按旧计划部署新声明。"""
    entries = _component(sandbox)
    store.save_draft("config", "recommended", [], {"BASE_DOMAIN": "localhost"}, {})
    plan = planner.build("recommended", [], {"BASE_DOMAIN": "localhost"},
                         store.get_draft()["revision"], {"CHRONICLER_SECRET": True})
    saved = orchestrator.save_plan(plan)

    sandbox.component("demo", profiles=["recommended"], fields=[{
        "key": "DEMO_PORT", "label": "演示端口", "kind": "port", "default": 18080,
    }, {
        "key": "DEMO_EXTRA", "label": "新增参数", "kind": "text", "default": "x",
    }])
    with pytest.raises(ValueError, match="组件声明已变化"):
        orchestrator.create_run(saved["id"])
