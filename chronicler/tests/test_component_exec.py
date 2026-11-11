"""组件能力执行器测试（ADR-0027 能力脚本约定）：发现、环境注入、JSON 契约。"""
import json
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

from chronicler.app import component_exec
from chronicler.app import db
from chronicler.app.config import Cfg


class ComponentExecTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.components = Path(self.tmp.name) / "components"
        self.components.mkdir()
        self.patch_components = patch.object(Cfg, "COMPONENTS_DIR", self.components)
        self.patch_components.start()
        self.patch_data = patch.object(Cfg, "DATA", Path(self.tmp.name) / "data")
        self.patch_data.start()
        db.close()
        db.init()

    def tearDown(self):
        db.close()
        self.patch_data.stop()
        self.patch_components.stop()
        self.tmp.cleanup()

    def _add_component(self, name: str, script: str = "echo.py"):
        comp = self.components / name
        (comp / "hooks").mkdir(parents=True)
        (comp / "plugin.yaml").write_text(
            f"name: {name}\ndesc: t\ngroup: 测试\nurl: ''\ncontainer: ''\n", encoding="utf-8")
        (comp / "hooks" / script).write_text(textwrap.dedent("""\
            import json, os, sys
            print(json.dumps({"ok": True, "args": sys.argv[1:],
                              "field": os.environ.get("DEMO_TOKEN", ""),
                              "container": os.environ.get("CHRONICLER_COMPONENT_CONTAINER", "")}))
            """), encoding="utf-8")

    def test_no_provider_returns_none(self):
        assert component_exec.run_capability("nope.py", []) is None

    def test_discovery_and_json_contract(self):
        self._add_component("demo")
        result = component_exec.run_capability("echo.py", ["a", "b"])
        assert result is not None and result["ok"] and result["args"] == ["a", "b"]

    def test_capability_is_generic_over_component_names(self):
        """核心不含组件名：任意提供同名脚本的组件都能被发现。"""
        self._add_component("whatever")
        assert component_exec.find_capability("echo.py") == "whatever"

    def test_capability_accepts_extra_environment(self):
        self._add_component("demo")
        result = component_exec.run_capability(
            "echo.py", [], env={"DEMO_TOKEN": "secret-value"})
        assert result is not None and result["ok"] and result["field"] == "secret-value"
        self.assertNotIn("secret-value", json.dumps(db.q("SELECT * FROM audit_log")))

    def test_named_capability_does_not_select_another_provider(self):
        self._add_component("alpha")
        self._add_component("beta")
        result = component_exec.run_component_capability("beta", "echo.py", ["named"])
        self.assertTrue(result["ok"])
        self.assertEqual(["named"], result["args"])

    def test_named_capability_rejects_path_escape(self):
        self._add_component("demo")
        with self.assertRaisesRegex(ValueError, "非法组件能力路径"):
            component_exec.run_component_capability("demo", "../echo.py", [])


if __name__ == "__main__":
    unittest.main()
