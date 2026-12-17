#!/usr/bin/env python3
"""
导出「仓颉」内容到独立仓库，供推送到 AtomGit（西安交通大学开源社区）。

只含仓颉课程的内容：调度器库、实验、材料包、仓颉相关文档与脚本。
不含移动应用开发的内容（app/offlinelib、该项目材料包、上架/软著文档）。

输出目录：`<项目根>/atomgit-仓颉/`（已加入主仓库 .gitignore）

用法：
    python tools/export_atomgit.py
"""

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "atomgit-仓颉"

# ---- 直接整目录复制的（已排除构建产物） ----
DIRS = [
    "experiments",           # 实验驱动 + 数据（54 MB，含 results_noise）
]

# ---- 需要挑文件的目录 ----
DOCS = [
    "00-项目立项方案.md", "01-环境与构建工作流.md", "02-仓颉技术验证报告.md",
    "03-方案重定位-HarmonyOS可行性.md", "04-性能优化与stdx就绪.md",
    "05-实验管线接口.md", "06-实验管线验证结果.md", "07-压缩代价实验.md",
    "08-k扫描与Pareto前沿.md", "09-消息表示实验.md", "10-HarmonyOS应用设计.md",
    "11-HarmonyOS构建工作流.md", "12-摘要预算敏感性.md", "13-自适应k的负面结果.md",
    "14-得分驱动自适应k.md", "15-误差传导实验.md", "16-消息成本核算与必填参数保底.md",
    "17-会话级预算结转.md", "18-真实模型接入.md", "19-模糊与属性测试.md",
    "20-中文任务集.md", "21-算法优化.md", "立项PPT修订大纲-仓颉.md", "剩余9周工作盘点.md",
]

TOOLS = [
    "cj.ps1", "cov_report.py", "reproduce.py", "make_figures.py",
    "make_noise_figure_svg.py", "make_session_figure_svg.py",
    "make_cangjie_ppt.py", "make_cj_ppt_v3.py", "make_deliverables.py",
    "make_packages_1_5.py", "check_paper.py", "officegen.py", "md2docx.py",
    "gen_ppt_charts.py", "gen_ppt_diagrams.py",
]

ROOT_FILES = [
    "仓颉调研报告.md",
    "cangjie-stdx-1.0.5-windows-manual.md",
    "开题答辩-PPT文案-仓颉设计基础.md",
]

# ---- 构建产物 / 缓存，不导出 ----
EXCLUDE_PARTS = {"bin", "target", "_out", "__pycache__", ".hvigor", "oh_modules"}


def copy_tree(src: Path, dst: Path):
    n = 0
    for p in src.rglob("*"):
        if not p.is_file():
            continue
        if any(part in EXCLUDE_PARTS for part in p.relative_to(src).parts):
            continue
        rel = p.relative_to(src)
        if rel.name.endswith(".exe"):
            continue
        t = dst / rel
        t.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, t)
        n += 1
    return n


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)

    total = 0

    # projects/agentbudget4cj（不含 bin/target/_out）
    src = ROOT / "projects" / "agentbudget4cj"
    if src.exists():
        total += copy_tree(src, OUT / "projects" / "agentbudget4cj")
        print(f"  ✅ projects/agentbudget4cj")

    # deliverables/仓颉项目1.5
    src = ROOT / "deliverables" / "仓颉项目1.5"
    if src.exists():
        total += copy_tree(src, OUT / "deliverables" / "仓颉项目1.5")
        print(f"  ✅ deliverables/仓颉项目1.5")

    # experiments
    for d in DIRS:
        src = ROOT / d
        if src.exists():
            total += copy_tree(src, OUT / d)
            print(f"  ✅ {d}")

    # docs（挑）
    (OUT / "docs").mkdir(parents=True, exist_ok=True)
    cnt = 0
    for name in DOCS:
        f = ROOT / "docs" / name
        if f.exists():
            shutil.copyfile(f, OUT / "docs" / name)
            cnt += 1
    total += cnt
    print(f"  ✅ docs/{cnt} 份（仓颉相关）")

    # tools（挑）
    (OUT / "tools").mkdir(parents=True, exist_ok=True)
    cnt = 0
    for name in TOOLS:
        f = ROOT / "tools" / name
        if f.exists():
            shutil.copyfile(f, OUT / "tools" / name)
            cnt += 1
    total += cnt
    print(f"  ✅ tools/{cnt} 个（仓颉相关）")

    # samples
    src = ROOT / "samples"
    if src.exists():
        total += copy_tree(src, OUT / "samples")
        print("  ✅ samples")

    # paper（不含 _v0.2-备份）
    src = ROOT / "paper"
    if src.exists():
        n = 0
        for p in src.rglob("*"):
            if not p.is_file():
                continue
            rel = p.relative_to(src)
            if "_v0.2-备份" in rel.parts:
                continue
            t = OUT / "paper" / rel
            t.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, t)
            n += 1
        total += n
        print(f"  ✅ paper（{n} 文件，已排除 _v0.2-备份）")

    # 根目录的仓颉文档
    for name in ROOT_FILES:
        f = ROOT / name
        if f.exists():
            shutil.copyfile(f, OUT / name)
            total += 1
    print(f"  ✅ 根目录文档 {len(ROOT_FILES)} 份")

    print(f"\n  合计 {total} 个文件")
    size = sum(p.stat().st_size for p in OUT.rglob("*") if p.is_file()) / 1024 / 1024
    print(f"  仓库体积 {size:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
