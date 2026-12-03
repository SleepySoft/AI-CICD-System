"""运行数据路径契约：数据根必须与部署目录物理分离。"""
from __future__ import annotations

import os
from pathlib import Path


class DataPathError(ValueError):
    """数据路径与部署目录重叠。"""


def _resolved(path: str | os.PathLike[str], *, base: Path) -> Path:
    value = Path(os.path.expandvars(os.path.expanduser(str(path))))
    if not value.is_absolute():
        value = base / value
    return value.resolve(strict=False)


def default_data_root(install_root: Path) -> Path:
    """默认数据根：部署目录的同级 `<部署目录名>-data`。"""
    root = install_root.resolve(strict=False)
    return root.parent / f"{root.name}-data"


def validate_external_path(path: str | os.PathLike[str], *, install_root: Path,
                           label: str = "数据目录") -> Path:
    """规范化路径并拒绝与部署目录任一方向重叠。"""
    deployment = install_root.resolve(strict=False)
    candidate = _resolved(path, base=deployment)
    overlaps = (candidate == deployment or deployment in candidate.parents
                or candidate in deployment.parents)
    if overlaps:
        raise DataPathError(
            f"{label}必须位于部署目录之外且不得包含部署目录：{candidate}；"
            f"部署目录：{deployment}"
        )
    return candidate


def configured_data_root(install_root: Path, value: str | None = None) -> Path:
    """返回经校验的数据根；未配置时固定回落到部署目录同级目录。"""
    raw = value if value is not None else os.environ.get("DATA_ROOT", "")
    return validate_external_path(raw or default_data_root(install_root),
                                  install_root=install_root, label="DATA_ROOT")
