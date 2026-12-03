"""层4 用的 bootstrap 服务（子进程启动，安装根 = cwd）。

源码模式（非 Nuitka）下 runtime.PROFILE 固定指向仓库目录，所以这里像测试夹具
一样把 install_root / components_root / 数据目录整体改到 cwd，避免碰仓库根。
"""
import argparse
import sys
from dataclasses import replace
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--repo", required=True)
    args = parser.parse_args()

    sys.path.insert(0, args.repo)

    from chronicler.app import runtime
    from chronicler.app.config import Cfg
    from chronicler.app.initialization import catalog, config_store, preflight, security, store
    from chronicler.app.vault import crypto
    from chronicler.app.vault import sync as vault_sync

    install_root = Path.cwd()
    profile = replace(runtime.PROFILE, install_root=install_root,
                      components_root=install_root / "components")
    for module in (config_store, preflight, vault_sync, crypto):
        if hasattr(module, "PROFILE"):
            module.PROFILE = profile
    Cfg.DATA_ROOT = install_root.parent / f"{install_root.name}-data"
    Cfg.DATA = Cfg.DATA_ROOT / "private" / "chronicler"
    Cfg.PUBLIC = Cfg.DATA_ROOT / "public"
    Cfg.WORKSPACE = Cfg.DATA_ROOT / "workspace"
    Cfg.COMPONENTS_DIR = install_root / "components"

    store.ensure_installation()
    code = security.issue_code()
    if not code:
        raise SystemExit(f"无法生成引导码：installation 已关闭？install_root={install_root}")
    print(f"CODE={code}", flush=True)
    print(f"INSTALL={install_root}", flush=True)

    from chronicler.app.main import create_app

    import uvicorn

    uvicorn.run(create_app("bootstrap"), host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
