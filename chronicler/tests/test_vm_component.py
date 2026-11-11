"""临时 VM 组件的安全边界与平台无关契约单测。"""
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


HOOK = Path(__file__).parents[1] / "components" / "virtual-machines" / "hooks" / "linux_libvirt.py"
SPEC = importlib.util.spec_from_file_location("chronicler_vm_linux_libvirt", HOOK)
vm = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
sys.modules[SPEC.name] = vm
SPEC.loader.exec_module(vm)


class VirtualMachineComponentTest(unittest.TestCase):
    def config(self, root: Path):
        base = root / "base.qcow2"
        key = root / "id.pub"
        base.write_bytes(b"qcow2-placeholder")
        key.write_text("ssh-ed25519 AAAATEST chronicler-test\n", encoding="utf-8")
        return vm.Config(
            uri="qemu:///system", storage_root=root / "runs", base_image=base,
            ssh_public_key=key, network="default", os_variant="ubuntu22.04",
            prefix="chronicler-ci", memory_mb=6144, vcpus=4, disk_gb=60,
        )

    def test_identity_is_confined_to_prefix_and_storage_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            backend = vm.LinuxLibvirtBackend(self.config(Path(tmp)))
            name, directory = backend._identity("build-42")
            self.assertEqual("chronicler-ci-build-42", name)
            self.assertEqual(backend.config.storage_root, directory.parent)
            for unsafe in ("../prod", "Prod", "a_b", "", "a" * 41):
                with self.assertRaises(vm.VmError):
                    backend._identity(unsafe)

    def test_environment_limits_resources_and_requires_absolute_paths(self):
        with patch.dict(os.environ, {
            "VM_SSH_PUBLIC_KEY_PATH": "/tmp/id.pub",
            "VM_STORAGE_ROOT": "relative/runs",
        }, clear=True):
            with self.assertRaisesRegex(vm.VmError, "绝对路径"):
                vm.Config.from_environment()
        with patch.dict(os.environ, {
            "VM_SSH_PUBLIC_KEY_PATH": "/tmp/id.pub",
            "VM_DEFAULT_MEMORY_MB": "65536",
        }, clear=True):
            with self.assertRaisesRegex(vm.VmError, "1024~32768"):
                vm.Config.from_environment()

    def test_ip_parser_only_returns_ipv4_lease(self):
        with tempfile.TemporaryDirectory() as tmp:
            backend = vm.LinuxLibvirtBackend(self.config(Path(tmp)))
            result = type("Result", (), {
                "returncode": 0,
                "stdout": " vnet0 52:54:00:00:00:01 ipv4 192.168.122.77/24\n",
            })()
            with patch.object(backend, "_virsh", return_value=result):
                self.assertEqual("192.168.122.77", backend._ip_once("test"))

    def test_list_only_returns_owned_valid_domains(self):
        with tempfile.TemporaryDirectory() as tmp:
            backend = vm.LinuxLibvirtBackend(self.config(Path(tmp)))

            def fake_virsh(*args, **_kwargs):
                if args[:3] == ("list", "--all", "--name"):
                    stdout = "chronicler-ci-build-2\nproduction-db\nchronicler-ci-BAD\n"
                elif args[0] == "domstate":
                    stdout = "running\n"
                else:
                    stdout = ""
                return type("Result", (), {"returncode": 0, "stdout": stdout, "stderr": ""})()

            with patch.object(backend, "_virsh", side_effect=fake_virsh), \
                    patch.object(backend, "_ip_once", return_value="192.168.122.44"):
                result = backend.list()
            self.assertEqual(1, result["count"])
            self.assertEqual("build-2", result["instances"][0]["id"])
            self.assertEqual("192.168.122.44", result["instances"][0]["ip"])

    def test_create_builds_overlay_seed_and_scoped_domain(self):
        with tempfile.TemporaryDirectory() as tmp:
            backend = vm.LinuxLibvirtBackend(self.config(Path(tmp)))
            backend.config.storage_root.mkdir()
            calls = []

            def fake_run(args, **_kwargs):
                calls.append(args)
                return type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()

            with patch.object(backend, "probe", return_value={"ready": True}), \
                    patch.object(backend, "_exists", return_value=False), \
                    patch.object(backend, "_run", side_effect=fake_run):
                result = backend.create("build-7")
            directory = backend.config.storage_root / "chronicler-ci-build-7"
            self.assertEqual("chronicler-ci-build-7", result["name"])
            self.assertTrue((directory / "user-data").is_file())
            self.assertTrue((directory / "meta-data").is_file())
            network_config = (directory / "network-config").read_text(encoding="utf-8")
            self.assertIn("dhcp4: true", network_config)
            self.assertEqual(["qemu-img", "cloud-localds", "virt-install"],
                             [item[0] for item in calls])
            self.assertIn(str(backend.config.base_image), calls[0])
            self.assertIn("--network-config", calls[1])
            self.assertIn("network=default,model=virtio", calls[2])
            self.assertIn(f"path={directory / 'seed.iso'},format=raw,bus=virtio,readonly=on",
                          calls[2])
            self.assertIn("uefi", calls[2])

    def test_destroy_is_idempotent_and_removes_only_instance_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            backend = vm.LinuxLibvirtBackend(self.config(Path(tmp)))
            backend.config.storage_root.mkdir()
            _, directory = backend._identity("build-8")
            directory.mkdir()
            (directory / "owned").write_text("test", encoding="utf-8")
            sibling = backend.config.storage_root / "keep"
            sibling.write_text("keep", encoding="utf-8")
            with patch.object(backend, "_exists", return_value=False):
                result = backend.destroy("build-8")
                again = backend.destroy("build-8")
            self.assertTrue(result["removed"])
            self.assertFalse(again["removed"])
            self.assertFalse(directory.exists())
            self.assertEqual("keep", sibling.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
