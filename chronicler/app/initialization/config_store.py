"""初始化配置与短期秘密暂存；秘密不写草稿、计划、事件或日志。"""
import os
import hashlib
import re
import tempfile
import threading
from pathlib import Path

from ..runtime import PROFILE
from ..data_paths import configured_data_root
from ..auditing import record, operation

_secrets: dict[str, str] = {}
_generated_keys: set[str] = set()
_reveal_consumed = False
_reveal_lock = threading.Lock()
KEY = re.compile(r"^[A-Z][A-Z0-9_]*$")
GLOBAL_KEYS = {"TZ", "BASE_DOMAIN", "DATA_ROOT", "CHRONICLER_SECRET",
               "CHRONICLER_AUTH_BACKEND", "CHRONICLER_OIDC_SECRET"}
GLOBAL_SECRET_KEYS = {"CHRONICLER_SECRET"}
GLOBAL_VALUE_KEYS = GLOBAL_KEYS - GLOBAL_SECRET_KEYS - {"CHRONICLER_OIDC_SECRET"}


def normalize_data_root(value: object) -> str:
    """规范化 DATA_ROOT 并拒绝部署目录内或包含部署目录的路径。"""
    return str(configured_data_root(PROFILE.install_root, str(value or "")))


def set_secrets(values: dict[str, str]):
    for key, value in values.items():
        if not KEY.fullmatch(key):
            raise ValueError(f"非法秘密配置键：{key}")
        if any(char in str(value) for char in ("\r", "\n", "\0")):
            raise ValueError(f"秘密配置不得包含换行或空字符：{key}")
        if value:
            _secrets[key] = str(value)
            _generated_keys.discard(key)


def stage_generated(values: dict[str, str], selected_keys: set[str]):
    for key in _generated_keys - selected_keys:
        _secrets.pop(key, None)
    _generated_keys.intersection_update(selected_keys)
    set_secrets(values)
    _generated_keys.update(values)


def presence() -> dict[str, bool]:
    return {key: True for key in _secrets}


def configured_presence(components: dict) -> dict[str, bool]:
    """返回当前进程或现有 .env 中可用的秘密，不信任持久草稿中的旧 presence。
    糊化后的 .env（ADR-0045）中 VAULT: 引用以秘密库中是否存在该条目为准。"""
    result = presence()
    target = PROFILE.install_root / ".env"
    if target.is_file():
        secret_keys = GLOBAL_SECRET_KEYS | {field["key"] for entry in components.values()
                       for field in entry.get("component", {}).get("fields", [])
                       if field.get("kind") == "secret"}
        for line in target.read_text(encoding="utf-8").splitlines():
            clean = line.strip()
            if clean and not clean.startswith("#") and "=" in clean:
                key, _, value = clean.partition("=")
                key, value = key.strip(), value.strip()
                if key not in secret_keys or not value:
                    continue
                if value.startswith("VAULT:"):
                    if _vault_has(value[len("VAULT:"):]):
                        result[key] = True
                elif "change_me" not in value.lower().replace("-", "_"):
                    result[key] = True
    return result


def _vault_has(ref: str) -> bool:
    """糊化引用在秘密库中是否存在（锁定/异常视为不存在，由页面另行提示）。"""
    try:
        from ..vault import store as vault_store
        scope, _, name = ref.partition("/")
        return vault_store.find(scope, name) is not None
    except Exception:  # noqa: BLE001
        return False


def get_secret(key: str) -> str:
    return _secrets.get(key, "")


def reveal_once(keys: set[str]) -> dict[str, str]:
    """一次性返回本进程中新输入的指定秘密；持久化秘密永不反向读取。"""
    global _reveal_consumed
    with _reveal_lock:
        if _reveal_consumed:
            raise ValueError("本次初始化的凭据导出机会已使用，不能再次显示或导出")
        result = {key: _secrets[key] for key in keys if _secrets.get(key)}
        if not result:
            raise ValueError("没有可导出的新凭据；已有 .env 中的秘密不会被反向读取")
        _reveal_consumed = True
        return result


def redact(value: object) -> str:
    """移除当前进程已登记的秘密，避免 hook/容器异常写入事件与诊断。"""
    text = str(value)
    for secret in sorted((x for x in _secrets.values() if x), key=len, reverse=True):
        text = text.replace(secret, "[REDACTED]")
    return text


def consume_admin() -> tuple[str, str]:
    return _secrets.get("INIT_ADMIN_USERNAME", "admin"), _secrets.get("INIT_ADMIN_PASSWORD", "")


def component_keys(components: dict, *, secrets: bool | None = None) -> set[str]:
    return {field["key"] for entry in components.values()
            for field in entry["component"].get("fields", [])
            if secrets is None or (field.get("kind") == "secret") == secrets}


def allowed_keys(components: dict, *, include_globals: bool = True) -> set[str]:
    keys = component_keys(components)
    return keys | GLOBAL_KEYS if include_globals else keys - GLOBAL_KEYS


def _parse(path: Path) -> tuple[list[str], dict[str, int]]:
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    indexes = {}
    for i, line in enumerate(lines):
        clean = line.strip()
        if clean and not clean.startswith("#") and "=" in clean:
            indexes[clean.partition("=")[0].strip()] = i
    return lines, indexes


def saved_component_values(components: dict) -> dict[str, str]:
    fields = [field for entry in components.values() for field in entry["component"].get("fields", [])]
    secret_keys = GLOBAL_SECRET_KEYS | {"CHRONICLER_OIDC_SECRET"} | {
        field["key"] for field in fields if field.get("kind") == "secret"
    }
    keys = {field["key"] for field in fields} - secret_keys
    lines, indexes = _parse(PROFILE.install_root / ".env")
    values = {key: lines[indexes[key]].partition("=")[2].strip() for key in keys & indexes.keys()}
    return {key: value for key, value in values.items() if value and not value.startswith("VAULT:")}


def load_environment(components: dict, *, include_globals: bool = True):
    """把已持久化的白名单配置载入当前进程，供重试和中断续接使用。
    糊化引用（VAULT:scope/KEY，ADR-0045）在此从秘密库解密为真实值。"""
    target = PROFILE.install_root / ".env"
    if not target.is_file():
        record("config.environment_load", ".env", result="skipped", reason="file-missing")
        return
    allowed = allowed_keys(components, include_globals=include_globals)
    for line in target.read_text(encoding="utf-8").splitlines():
        clean = line.strip()
        if clean and not clean.startswith("#") and "=" in clean:
            key, _, value = clean.partition("=")
            if key.strip() in allowed:
                resolved = _resolve_ref(value.strip())
                if key.strip() == "DATA_ROOT":
                    resolved = normalize_data_root(resolved)
                os.environ[key.strip()] = resolved
                from ..vault.sync import secret_field_map
                if key.strip() in secret_field_map(components) and not value.strip().startswith("VAULT:"):
                    record("runtime.secret_load", key.strip(), source="env-file",
                           result="success" if value.strip() and "change_me" not in value.lower() else "missing")


def _resolve_ref(value: str) -> str:
    """VAULT: 引用从秘密库取值；锁定/缺库时保留占位（调用方会以明确错误失败）。"""
    if not value.startswith("VAULT:"):
        return value
    try:
        from ..vault import sync as vault_sync
        return vault_sync.resolve_ref(value[len("VAULT:"):])
    except Exception:  # noqa: BLE001
        return value


@operation("config.persist")
def persist(values: dict, components: dict, *, include_globals: bool = True, only_updates: bool = False) -> Path:
    """合并 .env.example/.env，保留未知键和注释，同目录原子替换。"""
    target = PROFILE.install_root / ".env"
    source = target if target.is_file() else PROFILE.install_root / ".env.example"
    lines, indexes = _parse(source)
    previous_values = {key: lines[index].partition("=")[2].strip() for key, index in indexes.items()}
    allowed = allowed_keys(components, include_globals=include_globals)
    updates = {k: str(v) for k, v in values.items() if k in allowed and v is not None}
    if "DATA_ROOT" in updates:
        updates["DATA_ROOT"] = normalize_data_root(updates["DATA_ROOT"])
    updates.update({k: v for k, v in _secrets.items()
                    if k in allowed and not k.startswith("INIT_ADMIN_")})
    if only_updates and not updates and target.is_file():
        load_environment(components, include_globals=include_globals)
        return target
    invalid = [key for key, value in updates.items() if any(char in value for char in ("\r", "\n", "\0"))]
    if invalid:
        raise ValueError("配置值不得包含换行或空字符：" + "、".join(sorted(invalid)))
    from ..vault import sync as vault_sync
    fields = vault_sync.secret_field_map(components)
    changed = {key: previous_values.get(key) != value for key, value in updates.items()}
    from ..vault import store as vault_store
    for key, value in updates.items():
        old_value = previous_values.get(key, "")
        if key in fields and old_value.startswith(vault_sync.VAULT_PREFIX) and not value.startswith(vault_sync.VAULT_PREFIX):
            old_scope, _, old_name = old_value[len(vault_sync.VAULT_PREFIX):].partition("/")
            row = vault_store.find(old_scope, old_name)
            if row:
                changed[key] = row["sha256"] != hashlib.sha256(value.encode("utf-8")).hexdigest()
    if target.is_file():
        for key, value in updates.items():
            meta = fields.get(key, {})
            if (meta.get("secret_type") == "encryption-key" and meta.get("rotation_risk") == "critical"
                    and key in indexes):
                previous = lines[indexes[key]].partition("=")[2].strip()
                if (previous and "change_me" not in previous.lower()
                        and _resolve_ref(previous) != _resolve_ref(value)):
                    raise ValueError(f"已配置的数据加密密钥不可直接更换：{key}")
    for key, value in sorted(updates.items()):
        line = f"{key}={value}"
        if key in indexes:
            lines[indexes[key]] = line
        else:
            lines.append(line)
    target.parent.mkdir(parents=True, exist_ok=True)
    # ADR-0045：写盘前糊化秘密字段（VAULT: 引用），真实值只在秘密库
    # 秘密先持久化成功才写引用；锁定或密钥冲突不能留下悬空引用。
    secret_values = updates if only_updates else {
        line.partition("=")[0].strip(): line.partition("=")[2].strip()
        for line in lines if "=" in line and not line.lstrip().startswith("#")
    }
    vault_sync.sync_env_secrets(secret_values, components)
    masked = vault_sync.mask_env_text("\n".join(lines).rstrip() + "\n", components,
                                     keys=set(updates) if only_updates else None)
    fd, temp_name = tempfile.mkstemp(prefix=".env.", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(masked)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, target)
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
    for key, value in updates.items():
        os.environ[key] = value
        record("config.field.update", key, source="setup-input",
               result="success" if changed[key] else "unchanged",
               secret=key in fields, previous_present=key in previous_values)
    load_environment(components, include_globals=include_globals)
    return target


def clear():
    global _reveal_consumed
    with _reveal_lock:
        _secrets.clear()
        _generated_keys.clear()
        _reveal_consumed = False
