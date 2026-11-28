"""分层测试的统一入口。

    python chronicler/tests/cicd/run.py                # 层1–3
    python chronicler/tests/cicd/run.py --layer 1,2
    python chronicler/tests/cicd/run.py --layer 4      # 真浏览器 e2e
    python chronicler/tests/cicd/run.py --layer all -x # 含层4，遇错即停

只做一件事：把层次映射到目录，拼好 pytest 参数交给同一个解释器跑。
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]          # .../chronicler/tests/cicd → 仓库根

LAYERS = {
    "1": ("layer1_ui_to_files", "界面 / API → 文件"),
    "2": ("layer2_files_to_plan", "文件 → 计划（无界面会话）"),
    "3": ("layer3_execution", "计划 → 执行编排（假执行器）"),
    "4": ("layer4_ui_e2e", "真浏览器走初始化向导"),
}
DEFAULT_LAYERS = ("1", "2", "3")


def _parse(raw: str) -> list[str]:
    if raw.strip().lower() == "all":
        return list(LAYERS)
    picked = [item.strip() for item in raw.split(",") if item.strip()]
    unknown = [item for item in picked if item not in LAYERS]
    if unknown:
        raise SystemExit(f"未知层次：{', '.join(unknown)}（可选 1/2/3/4/all）")
    return picked


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Chronicler 初始化分层测试")
    parser.add_argument("--layer", default=",".join(DEFAULT_LAYERS),
                        help="要跑的层次，逗号分隔，或 all（默认 1,2,3）")
    parser.add_argument("-x", "--failfast", action="store_true", help="遇到失败立即停止")
    parser.add_argument("-k", dest="keyword", default="", help="按名称过滤")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    targets = []
    for layer in _parse(args.layer):
        directory = HERE / LAYERS[layer][0]
        if not directory.is_dir():
            print(f"[skip] 层{layer} 尚未编写：{directory.name}", flush=True)
            continue
        targets.append(str(directory))
    if not targets:
        print("没有可运行的层次。", flush=True)
        return 0

    command = [sys.executable, "-m", "pytest", *targets, "-q", "-m", "cicd"]
    if args.failfast:
        command.append("-x")
    if args.keyword:
        command.extend(["-k", args.keyword])
    if args.verbose:
        command.append("-v")

    print("=== Chronicler 初始化测试 ===", flush=True)
    for layer in _parse(args.layer):
        print(f"  层{layer}  {LAYERS[layer][1]}", flush=True)
    print("  ", " ".join(command), flush=True)
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(REPO_ROOT), env.get("PYTHONPATH", "")]))
    return subprocess.call(command, cwd=str(REPO_ROOT), env=env)


if __name__ == "__main__":
    raise SystemExit(main())
