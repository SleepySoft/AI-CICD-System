"""Linux/KVM 后端：只管理固定前缀和固定存储根下的临时 libvirt VM。"""
from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path


class VmError(RuntimeError):
    pass


_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
_PREFIX = re.compile(r"^[a-z0-9][a-z0-9-]{0,21}$")
_IPV4 = re.compile(r"\b((?:\d{1,3}\.){3}\d{1,3})/\d+\b")


def _integer(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.environ.get(name, str(default))
    try:
        value = int(raw)
    except ValueError as exc:
        raise VmError(f"{name} 必须是整数") from exc
    if not minimum <= value <= maximum:
        raise VmError(f"{name} 必须在 {minimum}~{maximum} 之间")
    return value


def _absolute(name: str, default: str) -> Path:
    path = Path(os.environ.get(name, default)).expanduser()
    if not path.is_absolute():
        raise VmError(f"{name} 必须是绝对路径")
    return path.resolve()


def _default_secrets_root() -> Path:
    deployment = Path(__file__).resolve().parents[4]
    configured = os.environ.get("CHRONICLER_SECRETS_DIR", "").strip()
    candidate = Path(configured).expanduser() if configured else deployment.parent / f"{deployment.name}-secrets"
    if not candidate.is_absolute():
        candidate = deployment / candidate
    candidate = candidate.resolve(strict=False)
    if (candidate == deployment or deployment in candidate.parents
            or candidate in deployment.parents):
        raise VmError("CHRONICLER_SECRETS_DIR 必须位于部署目录之外且不得包含部署目录")
    return candidate


@dataclass(frozen=True)
class Config:
    uri: str
    storage_root: Path
    base_image: Path
    ssh_public_key: Path
    network: str
    os_variant: str
    prefix: str
    memory_mb: int
    vcpus: int
    disk_gb: int

    @classmethod
    def from_environment(cls) -> "Config":
        prefix = os.environ.get("VM_NAME_PREFIX", "chronicler-ci").strip()
        if not _PREFIX.fullmatch(prefix):
            raise VmError("VM_NAME_PREFIX 只允许小写字母、数字和连字符，最长 22 字符")
        default_key = str(_default_secrets_root() / "virtual-machines/id_ed25519.pub")
        return cls(
            uri=os.environ.get("VM_LIBVIRT_URI", "qemu:///system").strip(),
            storage_root=_absolute("VM_STORAGE_ROOT", "/var/lib/libvirt/images/chronicler/runs"),
            base_image=_absolute(
                "VM_BASE_IMAGE",
                "/var/lib/libvirt/images/chronicler/noble-server-cloudimg-amd64.img",
            ),
            ssh_public_key=_absolute("VM_SSH_PUBLIC_KEY_PATH", default_key),
            network=os.environ.get("VM_NETWORK", "default").strip(),
            os_variant=os.environ.get("VM_OS_VARIANT", "ubuntu24.04").strip(),
            prefix=prefix,
            memory_mb=_integer("VM_DEFAULT_MEMORY_MB", 6144, 1024, 32768),
            vcpus=_integer("VM_DEFAULT_VCPUS", 4, 1, 16),
            disk_gb=_integer("VM_DEFAULT_DISK_GB", 60, 10, 500),
        )


class LinuxLibvirtBackend:
    required_commands = ("virsh", "virt-install", "qemu-img", "cloud-localds")

    def __init__(self, config: Config):
        self.config = config

    @classmethod
    def from_environment(cls) -> "LinuxLibvirtBackend":
        return cls(Config.from_environment())

    def _run(self, args: list[str], *, check: bool = True, timeout: int = 120) -> subprocess.CompletedProcess:
        try:
            result = subprocess.run(args, capture_output=True, encoding="utf-8", errors="replace",
                                    timeout=timeout)
        except FileNotFoundError as exc:
            raise VmError(f"缺少命令：{args[0]}") from exc
        except subprocess.TimeoutExpired as exc:
            raise VmError(f"命令超时：{args[0]}") from exc
        if check and result.returncode:
            detail = (result.stderr or result.stdout or f"exit {result.returncode}").strip()[-500:]
            raise VmError(f"{args[0]} 执行失败：{detail}")
        return result

    def _virsh(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        return self._run(["virsh", "--connect", self.config.uri, *args], check=check)

    def _identity(self, build_id: str) -> tuple[str, Path]:
        if not _ID.fullmatch(build_id):
            raise VmError("build-id 只允许小写字母、数字和连字符，最长 40 字符")
        name = f"{self.config.prefix}-{build_id}"
        root = self.config.storage_root
        directory = (root / name).resolve()
        if directory.parent != root:
            raise VmError("VM 存储路径越界")
        return name, directory

    def _exists(self, name: str) -> bool:
        return self._virsh("dominfo", name, check=False).returncode == 0

    def probe(self) -> dict:
        problems = []
        missing = [name for name in self.required_commands if not shutil.which(name)]
        if missing:
            problems.append("缺少命令：" + "、".join(missing))
        if not Path("/dev/kvm").exists():
            problems.append("/dev/kvm 不存在")
        if not self.config.base_image.is_file():
            problems.append(f"基础镜像不存在：{self.config.base_image}")
        if not self.config.ssh_public_key.is_file():
            problems.append(f"SSH 公钥不存在：{self.config.ssh_public_key}")
        if not self.config.storage_root.is_dir():
            problems.append(f"存储目录不存在：{self.config.storage_root}")
        elif not os.access(self.config.storage_root, os.W_OK | os.X_OK):
            problems.append(f"存储目录不可写：{self.config.storage_root}")
        if not missing:
            uri = self._virsh("uri", check=False)
            if uri.returncode:
                problems.append("libvirt 不可连接：" + (uri.stderr or "权限不足").strip()[-300:])
        if problems:
            raise VmError("；".join(problems))
        return {
            "ready": True,
            "uri": self.config.uri,
            "network": self.config.network,
            "storage_root": str(self.config.storage_root),
            "defaults": {"memory_mb": self.config.memory_mb, "vcpus": self.config.vcpus,
                         "disk_gb": self.config.disk_gb},
        }

    def _public_key(self) -> str:
        line = self.config.ssh_public_key.read_text(encoding="utf-8").strip()
        if "\n" in line or not line.startswith(("ssh-ed25519 ", "ssh-rsa ", "ecdsa-sha2-")):
            raise VmError("VM_SSH_PUBLIC_KEY_PATH 不是受支持的单行 OpenSSH 公钥")
        return line

    def _cleanup_partial(self, name: str, directory: Path) -> None:
        if self._exists(name):
            self._virsh("destroy", name, check=False)
            self._virsh("undefine", name, "--nvram", check=False)
            if self._exists(name):
                self._virsh("undefine", name, check=False)
        if directory.parent == self.config.storage_root and directory.is_dir():
            shutil.rmtree(directory)

    def create(self, build_id: str) -> dict:
        self.probe()
        name, directory = self._identity(build_id)
        self.config.storage_root.mkdir(parents=True, exist_ok=True)
        lock_path = self.config.storage_root / ".chronicler-vm.lock"
        with lock_path.open("a+", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if self._exists(name) or directory.exists():
                raise VmError(f"临时 VM 已存在：{name}")
            directory.mkdir(mode=0o770)
            disk = directory / "disk.qcow2"
            seed = directory / "seed.iso"
            user_data = directory / "user-data"
            meta_data = directory / "meta-data"
            network_data = directory / "network-config"
            key = json.dumps(self._public_key())
            user_data.write_text(
                "#cloud-config\n"
                "users:\n"
                "  - default\n"
                "  - name: chronicler\n"
                "    groups: [sudo]\n"
                "    sudo: ALL=(ALL) NOPASSWD:ALL\n"
                "    shell: /bin/bash\n"
                "    ssh_authorized_keys:\n"
                f"      - {key}\n"
                "ssh_pwauth: false\n"
                "disable_root: true\n",
                encoding="utf-8",
            )
            meta_data.write_text(f"instance-id: {name}\nlocal-hostname: {name}\n", encoding="utf-8")
            network_data.write_text(
                "version: 2\n"
                "ethernets:\n"
                "  primary:\n"
                "    match:\n"
                "      name: 'e*'\n"
                "    dhcp4: true\n"
                "    dhcp6: false\n",
                encoding="utf-8",
            )
            try:
                self._run(["qemu-img", "create", "-f", "qcow2", "-F", "qcow2", "-b",
                           str(self.config.base_image), str(disk), f"{self.config.disk_gb}G"])
                self._run(["cloud-localds", "--network-config", str(network_data),
                           str(seed), str(user_data), str(meta_data)])
                self._run([
                    "virt-install", "--connect", self.config.uri, "--name", name,
                    "--memory", str(self.config.memory_mb), "--vcpus", str(self.config.vcpus),
                    "--import", "--os-variant", self.config.os_variant, "--boot", "uefi",
                    "--disk", f"path={disk},format=qcow2,bus=virtio",
                    "--disk", f"path={seed},format=raw,bus=virtio,readonly=on",
                    "--network", f"network={self.config.network},model=virtio",
                    "--graphics", "none", "--noautoconsole", "--wait", "0",
                ], timeout=180)
            except Exception:
                self._cleanup_partial(name, directory)
                raise
        return {"id": build_id, "name": name, "state": "running",
                "directory": str(directory)}

    def status(self, build_id: str) -> dict:
        name, directory = self._identity(build_id)
        if not self._exists(name):
            return {"id": build_id, "name": name, "exists": False, "state": "absent"}
        state = self._virsh("domstate", name).stdout.strip().lower()
        return {"id": build_id, "name": name, "exists": True, "state": state,
                "directory": str(directory)}

    def list(self) -> dict:
        """只枚举本组件前缀且 build-id 合法的域，不接触其它 libvirt VM。"""
        result = self._virsh("list", "--all", "--name")
        marker = self.config.prefix + "-"
        instances = []
        for name in sorted(line.strip() for line in result.stdout.splitlines() if line.strip()):
            if not name.startswith(marker):
                continue
            build_id = name[len(marker):]
            if not _ID.fullmatch(build_id):
                continue
            state = self._virsh("domstate", name).stdout.strip().lower()
            item = {"id": build_id, "name": name, "state": state}
            address = self._ip_once(name)
            if address:
                item["ip"] = address
            instances.append(item)
        return {"instances": instances, "count": len(instances)}

    def _ip_once(self, name: str) -> str:
        result = self._virsh("domifaddr", name, "--source", "lease", "--full", check=False)
        if result.returncode:
            return ""
        match = _IPV4.search(result.stdout)
        return match.group(1) if match else ""

    def ip(self, build_id: str, wait_seconds: int = 0) -> dict:
        if wait_seconds < 0 or wait_seconds > 600:
            raise VmError("--wait 必须在 0~600 秒")
        name, _ = self._identity(build_id)
        if not self._exists(name):
            raise VmError(f"临时 VM 不存在：{name}")
        deadline = time.monotonic() + wait_seconds
        while True:
            address = self._ip_once(name)
            if address:
                return {"id": build_id, "name": name, "ip": address}
            if time.monotonic() >= deadline:
                raise VmError("尚未取得 VM IPv4 地址")
            time.sleep(2)

    def destroy(self, build_id: str) -> dict:
        name, directory = self._identity(build_id)
        lock_path = self.config.storage_root / ".chronicler-vm.lock"
        self.config.storage_root.mkdir(parents=True, exist_ok=True)
        with lock_path.open("a+", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            existed = self._exists(name) or directory.exists()
            self._cleanup_partial(name, directory)
        return {"id": build_id, "name": name, "removed": existed, "state": "absent"}
