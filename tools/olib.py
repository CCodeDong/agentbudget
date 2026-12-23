#!/usr/bin/env python3
"""
离线资料库核心（offlinelib-core）的构建、测试与基准入口。

WHY THIS SCRIPT
    这个工程刻意**零 npm 依赖** —— 不装 jest、不装 @types/node。
    但它需要一个 TypeScript 编译器，而当前环境没有全局 tsc。
    所以这个脚本负责**找到 DevEco Studio 自带的 tsc** 并调用它。

    这样别人克隆仓库后**只需要装 Node（>= 20）**，不需要 npm install，
    一条命令就能复现全部测试。这直接对应老师那条批评——
    "检索技术路线无法核实"的解法是**别人能一条命令跑出来**。

USAGE
    python tools/olib.py test        # 编译 + 跑全部单元测试
    python tools/olib.py build       # 只编译
    python tools/olib.py bench       # 编译 + 跑微基准
    python tools/olib.py eval        # 真实语料检索评估
    python tools/olib.py clean       # 清掉 dist/
    python tools/olib.py dev         # 同 test（别名）
"""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / "projects" / "offlinelib-core"
DIST = CORE / "dist"

# 按优先级找 tsc：项目内 -> DevEco 的几处 -> PATH
TSC_CANDIDATES = [
    CORE / "node_modules" / "typescript" / "bin" / "tsc",
    Path(r"D:\DevEco\DevEco Studio\tools\hvigor\hvigor-ohos-plugin\node_modules\typescript\bin\tsc"),
    Path(r"D:\DevEco\DevEco Studio\tools\hvigor\hvigor\node_modules\typescript\bin\tsc"),
    Path(r"D:\DevEco\DevEco Studio\tools\arktsdoc\node_modules\typescript\bin\tsc"),
    Path(r"D:\develop\DevEco Studio\tools\hvigor\hvigor-ohos-plugin\node_modules\typescript\bin\tsc"),
    Path(r"D:\develop\DevEco Studio\tools\hvigor\hvigor\node_modules\typescript\bin\tsc"),
    Path(r"D:\develop\DevEco Studio\tools\arktsdoc\node_modules\typescript\bin\tsc"),
]


def find_tsc():
    for p in TSC_CANDIDATES:
        if p.exists():
            return p
    which = shutil.which("tsc")
    return Path(which) if which else None


def run_node(args, cwd):
    """跑 node 并**继承 stdio**。

    注意不要用 capture_output：当前沙箱禁止管道通信，
    `subprocess.run(..., capture_output=True)` 会以 EPERM 失败。
    继承 stdio 既规避了限制，也让测试输出直接可见。
    """
    return subprocess.run(["node", *args], cwd=str(cwd)).returncode


def build():
    tsc = find_tsc()
    if tsc is None:
        print("[olib] 找不到 TypeScript 编译器。")
        print("         可以装全局 tsc (npm i -g typescript)，")
        print("         或确认 DevEco Studio 装在 D:\\develop\\DevEco Studio。")
        return 2
    print(f"[olib] tsc = {tsc}")
    code = run_node([str(tsc), "-p", str(CORE / "tsconfig.json")], CORE)
    print(f"[olib] 编译退出码 = {code}")
    return code


def test():
    code = build()
    if code != 0:
        return code
    test_dir = DIST / "test"
    if not test_dir.exists():
        print(f"[olib] 找不到测试目录：{test_dir}")
        return 2
    # 逐个跑，而不是用 `node --test`：--test 会为每个文件 spawn 子进程，
    # 而当前沙箱禁止管道通信，会以 EPERM 失败。
    files = sorted(test_dir.glob("*.test.js"))
    if not files:
        print(f"[olib] {test_dir} 下没有 *.test.js")
        return 2
    worst = 0
    for f in files:
        print(f"[olib] 运行 {f.name}")
        rc = run_node([str(f)], CORE)
        if rc != 0:
            worst = rc
    print(f"[olib] 共 {len(files)} 个测试文件，"
          f"{'全部通过' if worst == 0 else '有失败'}")
    return worst


def bench():
    """跑微基准。

    数值只用于比较两种实现的相对差距，**不代表手机上的性能**。
    """
    code = build()
    if code != 0:
        return code
    entry = DIST / "bench" / "bench.js"
    if not entry.exists():
        print(f"[olib] 找不到基准入口：{entry}")
        return 2
    return run_node([str(entry)], CORE)


def eval_corpus():
    """用**冻结语料** `eval-corpus/` 评估检索质量。

    这一步回答的是老师那条批评："全文检索技术路线无法核实"——
    核实的标准不是"代码能跑"，而是"在真实资料上检索得准"。

    为什么要冻结语料：早期版本直接扫仓库根目录的 markdown，
    于是**仓库内容一变，指标就漂**（2026-11-04 整理目录后精确率从 89.4% 变成 59.9%，
    两个数各自都真实，但被测文档不是同一批）。冻结后这个数字才可比、可复现。
    语料与清单由 `tools/make_eval_corpus.py` 生成。
    """
    code = build()
    if code != 0:
        return code
    entry = DIST / "eval" / "corpus_eval.js"
    if not entry.exists():
        print(f"[olib] 找不到评估入口：{entry}")
        return 2

    corpus = ROOT / "eval-corpus"
    if not corpus.exists():
        print("[olib] 找不到冻结语料 eval-corpus/")
        print("         先运行：python tools\\make_eval_corpus.py")
        return 2
    n = len(list(corpus.rglob("*.md")))
    print(f"[olib] 语料 = eval-corpus/（冻结快照，{n} 篇）")
    return run_node([str(entry), str(corpus)], CORE)


def clean():
    if DIST.exists():
        shutil.rmtree(DIST)
        print(f"[olib] 已删除 {DIST}")
    else:
        print("[olib] dist/ 不存在，无需清理")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", nargs="?", default="test",
                    choices=["test", "build", "clean", "dev", "bench", "eval"])
    args = ap.parse_args()

    if not CORE.exists():
        print(f"[olib] 工程不存在：{CORE}")
        return 2

    handlers = {"test": test, "dev": test, "build": build, "clean": clean, "bench": bench, "eval": eval_corpus}
    return handlers[args.cmd]()


if __name__ == "__main__":
    sys.exit(main())
