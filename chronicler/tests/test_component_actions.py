"""组件声明式 Web 操作：参数白名单、能力绑定与错误边界。"""
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml
from fastapi import HTTPException
from fastapi.testclient import TestClient

from chronicler.app import db, tools
from chronicler.app.auth import require_admin
from chronicler.app.config import Cfg
from chronicler.app.initialization import store
from chronicler.app.main import create_app


class ComponentActionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.components = root / "components"
        component = self.components / "demo"
        (component / "hooks").mkdir(parents=True)
        (component / "plugin.yaml").write_text(yaml.safe_dump({
            "name": "demo", "desc": "demo", "group": "测试", "driver": "external",
            "actions": [{
                "id": "inspect", "label": "检查", "capability": "demo.py",
                "args": ["inspect", "{build_id}", "--wait", "{wait_seconds}"],
                "fields": [
                    {"key": "build_id", "label": "构建 ID", "required": True,
                     "pattern": "^[a-z0-9-]+$"},
                    {"key": "wait_seconds", "label": "等待秒数", "kind": "integer",
                     "default": 10, "min": 0, "max": 30},
                ],
            }],
        }, allow_unicode=True), encoding="utf-8")
        (component / "setup.yaml").write_text(yaml.safe_dump({
            "schema_version": 1, "profiles": [], "depends_on": [], "conflicts_with": [],
            "platforms": ["linux"], "fields": [], "readiness": {"kind": "process"},
        }), encoding="utf-8")
        (component / "hooks" / "demo.py").write_text(textwrap.dedent("""\
            import json, sys
            print(json.dumps({"ok": True, "args": sys.argv[1:]}))
        """), encoding="utf-8")
        self.components_patch = patch.object(Cfg, "COMPONENTS_DIR", self.components)
        self.data_patch = patch.object(Cfg, "DATA", root / "data")
        self.components_patch.start()
        self.data_patch.start()
        db.close()
        db.init()

    def tearDown(self):
        db.close()
        self.data_patch.stop()
        self.components_patch.stop()
        self.tmp.cleanup()

    def test_declared_action_binds_only_validated_fields(self):
        result = tools.run_component_action("demo", "inspect", {
            "build_id": "build-7", "wait_seconds": 20,
        })
        self.assertEqual(["inspect", "build-7", "--wait", "20"], result["args"])

    def test_unknown_or_invalid_parameters_are_rejected(self):
        for supplied in (
            {"build_id": "build-7", "unexpected": "x"},
            {"build_id": "../prod"},
            {"build_id": "build-7", "wait_seconds": 31},
        ):
            with self.assertRaises(HTTPException) as raised:
                tools.run_component_action("demo", "inspect", supplied)
            self.assertEqual(422, raised.exception.status_code)

    def test_client_cannot_choose_an_undeclared_action(self):
        with self.assertRaises(HTTPException) as raised:
            tools.run_component_action("demo", "destroy", {"build_id": "build-7"})
        self.assertEqual(404, raised.exception.status_code)

    def test_admin_web_api_executes_declared_action(self):
        store.init_schema()
        store.ensure_installation("ready")
        store.execute("UPDATE installation SET bootstrap_closed_at=1 WHERE id=1")
        app = create_app("normal")
        app.dependency_overrides[require_admin] = lambda: {"username": "admin", "role": "admin"}
        with TestClient(app) as client:
            response = client.post("/api/tools/demo/actions/inspect", json={
                "params": {"build_id": "api-9", "wait_seconds": 5},
            })
        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual(["inspect", "api-9", "--wait", "5"], response.json()["args"])


if __name__ == "__main__":
    unittest.main()
