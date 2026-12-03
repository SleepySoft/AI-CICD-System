"""秘密库存储层：元数据透明，值只存 age 密文（FR-INIT-014/015）。

密文存于 chronicler.db（${DATA_ROOT}/private/chronicler/）——落盘的是密文而非明文，
与"机密（明文）永不落 data"约束一致；主密钥在 data/ 之外的 secrets/master.key。

锁定语义（docs/how/secrets-vault.md §3.5）：库中已有秘密而主密钥缺失或不匹配时，
一切写入/解密拒绝并抛 VaultLocked——绝不静默生成新密钥让旧数据变砖。
"""
import hashlib
import json
import re
import time

from ..db import execute, q, q1
from ..auditing import record, vault_mutation, stage
from . import crypto

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_SCOPE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
SECRET_TYPES = {"password", "client-secret", "encryption-key", "api-token", "access-key", "certificate"}
ROTATION_RISKS = {"low", "coordinated", "critical"}
KINDS = {"text", "file"}

META_COLS = ("id, name, scope, kind, secret_type, rotation_risk, summary, owner, "
             "expires_at, filename, size, sha256, created_by, created_at, updated_at")


class VaultLocked(RuntimeError):
    """库中已有秘密但主密钥缺失/不匹配。reason: master-key-missing | master-key-mismatch"""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__({"master-key-missing": "存在既有秘密数据，但主密钥缺失",
                          "master-key-mismatch": "存在既有秘密数据，但当前主密钥无法解密"}[reason])


# ---------- 锁定与钥匙 ----------

def count() -> int:
    return q1("SELECT COUNT(*) AS n FROM vault_secrets")["n"]


def _identity_verified() -> "crypto.x25519.Identity":
    """取可用主密钥：库空才允许生成新钥；库非空必须能解密抽样记录，否则锁定。"""
    identity = crypto.load_identity(report=lambda source, result, error_class="":
        record("vault.master_key.read", "master-key", source=source,
               result=result, error_class=error_class))
    n = count()
    if identity is None:
        if n:
            record("vault.master_key.verify", "master-key", result="blocked", reason="master-key-missing")
            raise VaultLocked("master-key-missing")
        with stage("vault.master_key.generate", "master-key", source="generated"):
            identity = crypto.generate_identity(report=lambda source, result:
                record("vault.master_key.write", "master-key", source=source, result=result))
        meta_set("key_acked", "")  # 新钥匙进入“未交接”状态
        return identity
    if n:
        sample = q1("SELECT ciphertext FROM vault_secrets ORDER BY id LIMIT 1")
        try:
            crypto.decrypt(sample["ciphertext"], identity)
        except Exception:
            record("vault.master_key.verify", "master-key", result="failed", reason="master-key-mismatch")
            raise VaultLocked("master-key-mismatch")
    record("vault.master_key.verify", "master-key")
    return identity


def lock_state() -> dict:
    """锁定状态探测（只读，供状态接口）。"""
    n = count()
    identity = crypto.load_identity()
    state = {"count": n, "has_key": identity is not None,
             "recipient": crypto.recipient_str(identity), "locked": False, "reason": "",
             "key_acked": bool(meta_get("key_acked"))}
    if n and identity is None:
        state.update(locked=True, reason="master-key-missing")
    elif n and identity is not None:
        sample = q1("SELECT ciphertext FROM vault_secrets ORDER BY id LIMIT 1")
        try:
            crypto.decrypt(sample["ciphertext"], identity)
        except Exception:
            state.update(locked=True, reason="master-key-mismatch")
    return state


def try_unlock(key_text: str) -> str:
    """收养 admin 提交的主密钥：验证能解密既有秘密后落盘。返回接收者公钥。"""
    identity = crypto.parse_identity(key_text)  # 格式错误抛 ValueError
    n = count()
    if n:
        sample = q1("SELECT ciphertext FROM vault_secrets ORDER BY id LIMIT 1")
        try:
            crypto.decrypt(sample["ciphertext"], identity)
        except Exception:
            raise ValueError("密钥与既有秘密数据不匹配")
    crypto.write_identity(identity, report=lambda source, result:
        record("vault.master_key.write", "master-key", source=source, result=result))
    return str(identity.to_public())


def ack_key(key_text: str) -> bool:
    """交接确认：admin 粘贴回主密钥证明已收存（prove possession）。"""
    identity = crypto.load_identity()
    if identity is None:
        return False
    import hmac
    if hmac.compare_digest(key_text.strip(), str(identity)):
        meta_set("key_acked", "1")
        return True
    return False


def meta_get(key: str) -> str:
    row = q1("SELECT value FROM vault_meta WHERE key=?", (key,))
    return row["value"] if row else ""


def meta_set(key: str, value: str):
    execute("INSERT INTO vault_meta(key, value) VALUES (?,?)"
            " ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def _auto_snapshot():
    """每次变更后自动重写密文快照（ADR-0045 强制项）；失败不阻断主流程。"""
    try:
        from . import exporter
        exporter.write_snapshot()
    except Exception as exc:  # noqa: BLE001
        record("vault.snapshot", "secrets.age", result="failed", error_class=type(exc).__name__)
    else:
        record("vault.snapshot", "secrets.age")


# ---------- 元数据 CRUD ----------

def validate_meta(name: str, scope: str, kind: str, secret_type: str, rotation_risk: str):
    if not _NAME_RE.match(name or ""):
        raise ValueError("名称需为英数开头，可含 . _ -，最长 64 字符")
    if not _SCOPE_RE.match(scope or ""):
        raise ValueError("作用域需为小写英数/连字符，最长 64 字符")
    if kind not in KINDS:
        raise ValueError(f"kind 仅支持 {'/'.join(sorted(KINDS))}")
    if secret_type not in SECRET_TYPES:
        raise ValueError(f"secret_type 仅支持 {'/'.join(sorted(SECRET_TYPES))}")
    if rotation_risk not in ROTATION_RISKS:
        raise ValueError(f"rotation_risk 仅支持 {'/'.join(sorted(ROTATION_RISKS))}")


def list_meta(scope: str = "") -> list[dict]:
    if scope:
        return q(f"SELECT {META_COLS} FROM vault_secrets WHERE scope=? ORDER BY scope, name", (scope,))
    return q(f"SELECT {META_COLS} FROM vault_secrets ORDER BY scope, name")


def get_meta(sid: int) -> dict | None:
    return q1(f"SELECT {META_COLS} FROM vault_secrets WHERE id=?", (sid,))


def all_rows() -> list[dict]:
    return q("SELECT * FROM vault_secrets ORDER BY scope, name")


def get_row(sid: int) -> dict | None:
    return q1("SELECT * FROM vault_secrets WHERE id=?", (sid,))


def find(scope: str, name: str) -> dict | None:
    return q1("SELECT * FROM vault_secrets WHERE scope=? AND name=?", (scope, name))


@vault_mutation("create")
def create(kind: str, name: str, scope: str, plain: bytes, actor: str,
           secret_type: str = "password", rotation_risk: str = "coordinated",
           summary: str = "", owner: str = "", expires_at: float | None = None,
           filename: str = "", mark_pending: bool = True) -> int:
    validate_meta(name, scope, kind, secret_type, rotation_risk)
    if not plain:
        raise ValueError("值不能为空")
    if find(scope, name):
        raise ValueError(f"同名秘密已存在：{scope}/{name}")
    identity = _identity_verified()
    digest = hashlib.sha256(plain).hexdigest()
    now = time.time()
    sid = execute(
        "INSERT INTO vault_secrets(name, scope, kind, secret_type, rotation_risk, summary, owner,"
        " expires_at, filename, size, sha256, ciphertext, created_by, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (name, scope, kind, secret_type, rotation_risk, summary, owner, expires_at, filename,
         len(plain), digest, crypto.encrypt(plain, identity), actor, now, now))
    if mark_pending:
        _mark_pending(scope, name)
    _auto_snapshot()
    return sid


def upsert(kind: str, name: str, scope: str, plain: bytes, actor: str,
           mark_pending: bool = True, **meta) -> str:
    """双写/导入用：不存在则建，值同则跳过，值异则轮换。返回 created|updated|unchanged。
    mark_pending=False 用于存量收养路径（启动迁移 / import-env）：值本來就是运行事实，无需提示传播。"""
    row = find(scope, name)
    digest = hashlib.sha256(plain).hexdigest()
    if row and row["sha256"] == digest:
        return "unchanged"
    if row:
        from ..auditing import scope as audit_scope, context
        with audit_scope(actor=context().get("actor") or actor):
            replace_value(row["id"], plain, mark_pending=mark_pending)
        return "updated"
    create(kind=kind, name=name, scope=scope, plain=plain, actor=actor,
           mark_pending=mark_pending, **meta)
    return "created"


def is_protected(row: dict) -> bool:
    """长期数据加密密钥须经专门的数据迁移，常规秘密操作不能替换或删除。"""
    return row.get("secret_type") == "encryption-key" and row.get("rotation_risk") == "critical"


def validate_replacement(row: dict | None, plain: bytes):
    if row and is_protected(row) and row["sha256"] != hashlib.sha256(plain).hexdigest():
        record("vault.replacement_rejected", f"{row['scope']}/{row['name']}",
               result="blocked", reason="protected-encryption-key")
        raise ValueError(f"{row['scope']}/{row['name']} 是已初始化的数据加密密钥，不可直接替换；须先备份并迁移加密数据")


@vault_mutation("metadata")
def update_meta(sid: int, fields: dict) -> bool:
    row = get_meta(sid)
    if row and is_protected(row) and any(
            key in fields and fields[key] != row[key] for key in ("secret_type", "rotation_risk")):
        raise ValueError("数据加密密钥的类型和风险级别不可降级")
    allowed = {"summary", "owner", "expires_at", "secret_type", "rotation_risk"}
    sets, args = [], []
    for key in allowed & fields.keys():
        if key == "secret_type" and fields[key] not in SECRET_TYPES:
            raise ValueError("secret_type 非法")
        if key == "rotation_risk" and fields[key] not in ROTATION_RISKS:
            raise ValueError("rotation_risk 非法")
        sets.append(f"{key}=?")
        args.append(fields[key])
    if not sets:
        return False
    sets.append("updated_at=?")
    args.append(time.time())
    args.append(sid)
    execute(f"UPDATE vault_secrets SET {', '.join(sets)} WHERE id=?", tuple(args))
    return True


@vault_mutation("replace")
def replace_value(sid: int, plain: bytes, mark_pending: bool = True) -> None:
    """轮换值：旧值随密文覆盖不可恢复（recover 语义见 ADR-0040）。"""
    if not plain:
        raise ValueError("值不能为空")
    row = get_meta(sid)
    validate_replacement(row, plain)
    if row and row["sha256"] == hashlib.sha256(plain).hexdigest():
        return
    identity = _identity_verified()
    execute("UPDATE vault_secrets SET ciphertext=?, size=?, sha256=?, updated_at=? WHERE id=?",
            (crypto.encrypt(plain, identity), len(plain),
             hashlib.sha256(plain).hexdigest(), time.time(), sid))
    if mark_pending and row:
        _mark_pending(row["scope"], row["name"])
    _auto_snapshot()


def decrypt_value(row: dict) -> bytes:
    target = f"{row['scope']}/{row['name']}"
    try:
        identity = _identity_verified()
        value = crypto.decrypt(row["ciphertext"], identity)
    except Exception as exc:
        record("vault.secret.read", target, source="vault", result="failed", error_class=type(exc).__name__)
        raise
    record("vault.secret.read", target, source="vault")
    return value


@vault_mutation("delete")
def delete(sid: int, mark_pending: bool = True) -> dict | None:
    row = get_meta(sid)
    if row and is_protected(row):
        raise ValueError("已初始化的数据加密密钥不可直接删除；须先备份并迁移加密数据")
    if row:
        execute("DELETE FROM vault_secrets WHERE id=?", (sid,))
        if mark_pending:
            _mark_pending(row["scope"], row["name"])
        _auto_snapshot()
    return row


# ---------------------------------------------------------------- 待传播标记（维护横幅）

PENDING_META_KEY = "propagation_pending"


def _mark_pending(scope: str, name: str):
    """vault 写变更后标记「待传播」：该秘密的组件需重新部署/对齐后才生效。
    存量收养路径（启动迁移/import-env，mark_pending=False）不标记——值本来就是运行事实。"""
    pending = json.loads(meta_get(PENDING_META_KEY) or "{}")
    entry = pending.setdefault(scope, {"keys": [], "at": 0})
    if name not in entry["keys"]:
        entry["keys"].append(name)
    entry["at"] = time.time()
    meta_set(PENDING_META_KEY, json.dumps(pending, ensure_ascii=False))


def pending_propagation() -> dict:
    """{scope: {keys: [...], at: ts}}——供横幅/组件面板展示"""
    return json.loads(meta_get(PENDING_META_KEY) or "{}")


def clear_pending(scope: str, actor: str = ""):
    """传播完成（重新部署/能力对齐/人工确认）后消除标记"""
    pending = pending_propagation()
    if scope in pending:
        del pending[scope]
        meta_set(PENDING_META_KEY, json.dumps(pending, ensure_ascii=False))
        if actor:
            from ..db import audit
            audit(actor, "vault.propagation_done", scope)
