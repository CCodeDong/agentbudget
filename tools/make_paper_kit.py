#!/usr/bin/env python3
"""
组装「论文工作包」——给负责论文产出的会话使用的自包含素材包。

原则
  1. **保持仓库的目录形态**（paper/、experiments/、projects/、docs/…），
     这样论文里的路径引用（`experiments/results*/`、`paper/figures/*.png`）仍然有效。
  2. 只放论文需要引用的东西：论文正文、参考文献、图、实验数据、设计文档、
     源码、复现脚本、冻结语料。
  3. 不放：移动应用的内容（上架/软著/文档）、构建产物、旧版备份。

输出：`<项目根>/论文工作包/`
"""

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KIT = ROOT / "论文工作包"

# 仓颉相关文档（24 份）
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
    "reproduce.py", "make_figures.py", "check_paper.py", "cov_report.py", "cj.ps1",
    "make_noise_figure_svg.py", "make_session_figure_svg.py", "verify_app_logic.py",
    "make_eval_corpus.py", "officegen.py", "md2docx.py",
]


def copytree(src: Path, dst: Path, exclude_dirs=()):
    n = 0
    for p in src.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(src)
        if any(part in exclude_dirs for part in rel.parts):
            continue
        t = dst / rel
        t.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, t)
        n += 1
    return n


def main():
    if KIT.exists():
        shutil.rmtree(KIT)
    KIT.mkdir(parents=True)

    # --- paper ---
    (KIT / "paper").mkdir(parents=True)
    for name in ("01-论文初稿.md", "02-参考文献.md"):
        shutil.copyfile(ROOT / "paper" / name, KIT / "paper" / name)
    copytree(ROOT / "paper" / "figures", KIT / "paper" / "figures")
    print("  ✅ paper/（正文 + 参考文献 + figures）")

    # --- docs（24 份仓颉相关） ---
    (KIT / "docs").mkdir()
    for name in DOCS:
        f = ROOT / "docs" / name
        if f.exists():
            shutil.copyfile(f, KIT / "docs" / name)
    print(f"  ✅ docs/（{len(DOCS)} 份）")

    # --- experiments（全部 26 套件 + 驱动 + MANIFEST） ---
    n = copytree(ROOT / "experiments", KIT / "experiments")
    print(f"  ✅ experiments/（{n} 个文件）")

    # --- eval-corpus（冻结语料） ---
    n = copytree(ROOT / "eval-corpus", KIT / "eval-corpus")
    print(f"  ✅ eval-corpus/（{n} 个文件）")

    # --- src（仓颉库源码） ---
    copytree(ROOT / "projects" / "agentbudget4cj" / "src",
             KIT / "projects" / "agentbudget4cj" / "src")
    for name in ("cjpm.toml", "cjpm.lock"):
        f = ROOT / "projects" / "agentbudget4cj" / name
        if f.exists():
            shutil.copyfile(f, KIT / "projects" / "agentbudget4cj" / name)
    print("  ✅ projects/agentbudget4cj/（src + cjpm.toml）")

    # --- tools（复现与绘图脚本） ---
    (KIT / "tools").mkdir()
    for name in TOOLS:
        f = ROOT / "tools" / name
        if f.exists():
            shutil.copyfile(f, KIT / "tools" / name)
    print(f"  ✅ tools/（{len(TOOLS)} 个脚本）")

    # --- 补充图（fig10/fig11 + PPT 用图） ---
    copytree(ROOT / "deliverables" / "仓颉项目1.5" / "图表",
             KIT / "deliverables" / "仓颉项目1.5" / "图表")
    print("  ✅ deliverables/仓颉项目1.5/图表/")

    # --- 补充：中期报告里已核过的数字清单 ---
    f = ROOT / "结题材料数字更新清单.md"
    if f.exists():
        shutil.copyfile(f, KIT / "参考-结题材料数字更新清单.md")
        print("  ✅ 参考-结题材料数字更新清单.md")

    total = sum(p.stat().st_size for p in KIT.rglob("*") if p.is_file())
    cnt = sum(1 for p in KIT.rglob("*") if p.is_file())
    print(f"\n  合计 {cnt} 个文件，{total/1024/1024:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
