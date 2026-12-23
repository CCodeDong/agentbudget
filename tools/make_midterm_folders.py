#!/usr/bin/env python3
"""
组装两份「中期答辩提交材料」文件夹。

每份含三样（课程要求）：
  ① 中期答辩 PPT
  ② 项目中期报告（模板填写）
  ③ 代码仓进度截图

输出：
  中期提交-移动应用开发/
  中期提交-仓颉语言程序设计/
"""

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "中期报告" / "代码仓截图"

ATT_MOBILE_PPT = Path(
    r"C:\Users\86178\.dsh\attachments\v1\files\f1"
    r"\f19dffd45151ae3fe3d24997d79c04d011e073dda7d9c14bdbc5557c130fb55d"
    r"\离线资料库-中期答辩.pptx"
)
ATT_CANGJIE_PPT = Path(
    r"C:\Users\86178\.dsh\attachments\v1\files\df"
    r"\df25716aeb8d00b72cc86e1503daec9ee10d3c93bba527a3ad9125ae0c9c7aab"
    r"\第六组-仓颉开天辟地补天射日填海捣药造字组-端侧多智能体系统的联合预算调度-中期答辩-终版2(1).pptx"
)

REPO = "https://github.com/CCodeDong/agentbudget"

# (组, 文件名, 说明) —— 顺序即文件夹内顺序
COMMON = [
    ("common", "01-仓库主页", "仓库主页：README、目录结构、提交数、Contributors"),
    ("common", "02-提交历史", "提交历史：时间跨度与提交节奏"),
    ("common", "03-已合并PR", "3 个已合并 Pull Request（协作记录）"),
]
CANGJIE = [
    ("cangjie", "10-仓颉库目录", "projects/agentbudget4cj：仓颉调度器库"),
    ("cangjie", "11-仓颉源码", "src/*.cj：11 个源文件"),
    ("cangjie", "12-实验目录", "experiments：26 套件实验 + MANIFEST"),
    ("cangjie", "13-仓颉材料包", "deliverables/仓颉项目1.5"),
]
MOBILE = [
    ("mobile", "20-移动核心库", "projects/offlinelib-core：检索核心库"),
    ("mobile", "21-移动应用源码", "app/offlinelib：ArkTS 应用"),
    ("mobile", "22-移动材料包", "deliverables/移动项目1.5"),
    ("mobile", "23-评估语料", "eval-corpus：冻结检索语料（SHA256 清单）"),
]


def cp(src: Path, dst: Path):
    if not src.exists():
        print(f"    ❌ 缺失: {src.name}")
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    dst.chmod(0o666)
    print(f"    ✅ {dst.name}  ({dst.stat().st_size:,} B)")
    return True


def build(folder: str, course: str, report: str, ppt: Path, ppt_name: str,
          shot_list: list, extra: str = ""):
    d = ROOT / folder
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)

    print(f"\n[{folder}]")
    cp(ROOT / "中期报告" / report, d / report)
    cp(ppt, d / ppt_name)

    sd = d / "代码仓截图"
    sd.mkdir()
    rows = []
    for grp, name, desc in shot_list:
        src = SHOTS / grp / f"{name}.png"
        if src.exists():
            cp(src, sd / f"{name}.png")
            rows.append(f"| `{name}.png` | {desc} |")

    notes = f"""# {course} · 中期提交材料

> 组长：谢东承 ｜ 成员：李丛容、陈皖 ｜ 指导教师：谢涛

## 本文件夹内容

| 文件 / 目录 | 对应要求 | 说明 |
|---|---|---|
| `{report}` | ② 项目中期报告 | 用课程下发模板填写，四章齐全 |
| `{ppt_name}` | ① 中期答辩 PPT | 中期答辩用 |
| `代码仓截图/` | ③ 代码仓进度 | {len(rows)} 张 |

## 代码仓地址

{REPO}

- 仓库已设为 **Public**，无需账号即可访问；分支 `main`
- 截至中期，仓库 117 次提交、Contributors 3 人

## 代码仓截图清单

| 文件 | 内容 |
|---|---|
{chr(10).join(rows)}

## 口径说明

- 报告与 PPT 一致，按**中期时点**（第 12 周 / 2026-11-30）口径撰写
{extra}"""
    (d / "提交说明.md").write_text(notes, encoding="utf-8")
    print("    ✅ 提交说明.md")
    return d


def main():
    build(
        folder="中期提交-移动应用开发",
        course="移动应用开发",
        report="《移动应用开发》项目中期报告.docx",
        ppt=ATT_MOBILE_PPT,
        ppt_name="离线资料库-中期答辩.pptx",
        shot_list=COMMON + MOBILE,
        extra=("- **移动侧检索评估精确率统一写 84.7%**（与 PPT P10 一致）\n"
               "- 环境：MateBook Pro（2in1）已回收，当前真机矩阵为模拟器（phone / API 26）\n"),
    )
    build(
        folder="中期提交-仓颉语言程序设计",
        course="仓颉语言程序设计",
        report="《仓颉语言程序设计》项目中期报告.docx",
        ppt=ATT_CANGJIE_PPT,
        ppt_name="第六组-仓颉开天辟地补天射日填海捣药造字组-端侧多智能体系统的联合预算调度-中期答辩-终版2.pptx",
        shot_list=COMMON + CANGJIE,
        extra=("- 统计口径：8 个源文件 / 1,678 行 / 29 个功能测试 + 7 个基准 / 11 套件 / 3,960 次运行\n"),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
