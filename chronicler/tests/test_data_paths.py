"""数据根必须与部署目录完全分离。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from chronicler.app.data_paths import DataPathError, configured_data_root, default_data_root


class DataPathsTest(unittest.TestCase):
    def test_default_is_sibling_of_deployment(self):
        with tempfile.TemporaryDirectory() as temporary:
            install = Path(temporary) / "chronicler"
            self.assertEqual(default_data_root(install), Path(temporary) / "chronicler-data")
            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(configured_data_root(install), Path(temporary) / "chronicler-data")

    def test_rejects_deployment_and_descendants_even_when_relative(self):
        with tempfile.TemporaryDirectory() as temporary:
            install = Path(temporary) / "chronicler"
            install.mkdir()
            for value in (install, install / "data", "data"):
                with self.subTest(value=value), self.assertRaises(DataPathError):
                    configured_data_root(install, str(value))

    def test_rejects_ancestor_that_contains_deployment(self):
        with tempfile.TemporaryDirectory() as temporary:
            install = Path(temporary) / "chronicler"
            install.mkdir()
            with self.assertRaises(DataPathError):
                configured_data_root(install, temporary)

    def test_accepts_and_canonicalizes_disjoint_external_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            install = base / "deploy" / "chronicler"
            external = base / "state" / "../state"
            install.mkdir(parents=True)
            self.assertEqual(configured_data_root(install, str(external)), base / "state")

    def test_component_compose_files_have_no_in_tree_data_fallback(self):
        root = Path(__file__).resolve().parents[2]
        for compose in (root / "chronicler" / "components").glob("*/compose.yml"):
            with self.subTest(compose=compose):
                text = "\n".join(line for line in compose.read_text(encoding="utf-8").splitlines()
                                 if not line.lstrip().startswith("#"))
                self.assertNotIn("${DATA_ROOT:-./data}", text)
                if "DATA_ROOT" in text:
                    self.assertIn("${DATA_ROOT:?", text)


if __name__ == "__main__":
    unittest.main()
