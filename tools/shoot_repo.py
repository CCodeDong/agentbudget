#!/usr/bin/env python3
"""
给代码仓（GitHub）拍"进度截图"，用于中期答辩的「代码仓进度」材料。

实现
  用系统自带的 Chrome 无头模式（--headless=new --screenshot），**不依赖 playwright**。
  只截首屏视口，所以按页面用不同的 window-size 控制"露出来多少行"。

用法
  python tools/shoot_repo.py            # 截图全部
  python tools/shoot_repo.py cangjie    # 只截仓颉那组
  python tools/shoot_repo.py mobile     # 只截移动那组
  python tools/shoot_repo.py common     # 只截两门课共用的

输出：中期报告/代码仓截图/<组>/<文件名>.png
"""

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "中期报告" / "代码仓截图"
CHROME = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
REPO = "https://github.com/CCodeDong/agentbudget"

# (组, 文件名, URL, 宽, 高, 说明)
SHOTS = [
    # ---- 两门课共用：仓库整体 ----
    ("common", "01-仓库主页", REPO, 1400, 1600,
     "仓库主页：README、目录结构、提交数、Contributors"),
    ("common", "02-提交历史", f"{REPO}/commits/main", 1400, 2200,
     "提交历史：时间跨度与提交节奏"),
    ("common", "03-已合并PR", f"{REPO}/pulls?q=is%3Apr+is%3Aclosed", 1400, 1400,
     "3 个已合并的 Pull Request（协作记录）"),

    # ---- 仓颉语言程序设计 ----
    ("cangjie", "10-仓颉库目录", f"{REPO}/tree/main/projects/agentbudget4cj", 1400, 1200,
     "projects/agentbudget4cj：仓颉调度器库"),
    ("cangjie", "11-仓颉源码", f"{REPO}/tree/main/projects/agentbudget4cj/src", 1400, 1500,
     "src/*.cj：11 个源文件"),
    ("cangjie", "12-实验目录", f"{REPO}/tree/main/experiments", 1400, 1500,
     "experiments：26 套件实验 + MANIFEST"),
    ("cangjie", "13-仓颉材料包", f"{REPO}/tree/main/deliverables/%E4%BB%93%E9%A2%89%E9%A1%B9%E7%9B%AE1.5", 1400, 1300,
     "deliverables/仓颉项目1.5"),

    # ---- 移动应用开发 ----
    ("mobile", "20-移动核心库", f"{REPO}/tree/main/projects/offlinelib-core", 1400, 1300,
     "projects/offlinelib-core：检索核心库"),
    ("mobile", "21-移动应用源码", f"{REPO}/tree/main/app/offlinelib/entry/src/main/ets", 1400, 1400,
     "app/offlinelib：ArkTS 应用"),
    ("mobile", "22-移动材料包", f"{REPO}/tree/main/deliverables/%E7%A7%BB%E5%8A%A8%E9%A1%B9%E7%9B%AE1.5", 1400, 1400,
     "deliverables/移动项目1.5"),
    ("mobile", "23-评估语料", f"{REPO}/tree/main/eval-corpus", 1400, 1400,
     "eval-corpus：冻结检索语料（SHA256 清单）"),
]


def shoot(name: str, url: str, w: int, h: int, outdir: Path):
    out = outdir / f"{name}.png"
    args = [
        str(CHROME),
        "--headless=new",
        "--disable-gpu",
        "--no-sandbox",
        "--hide-scrollbars",
        "--force-device-scale-factor=1",
        "--disable-features=Translate,BackForwardCache",
        f"--window-size={w},{h}",
        "--virtual-time-budget=25000",
        f"--screenshot={out}",
        url,
    ]
    try:
        proc = subprocess.run(args, capture_output=True, timeout=150)
    except subprocess.TimeoutExpired:
        # Chrome 可能已经写出截图但进程没退出；文件在就算成功
        ok = out.exists() and out.stat().st_size > 0
        return ok, out, -1
    ok = out.exists() and out.stat().st_size > 0
    return ok, out, proc.returncode


def main():
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    groups = {"common", "cangjie", "mobile"} if which == "all" else {which}

    if not CHROME.exists():
        print(f"❌ 找不到 Chrome: {CHROME}")
        return 1

    total = okn = 0
    for grp, name, url, w, h, desc in SHOTS:
        if grp not in groups:
            continue
        outdir = OUT / grp
        outdir.mkdir(parents=True, exist_ok=True)
        total += 1
        # 已存在且非空就跳过（--force 强制重截）
        existing = outdir / f"{name}.png"
        if existing.exists() and existing.stat().st_size > 0 and "--force" not in sys.argv:
            okn += 1
            print(f"  ⏭ [{grp}] {name}.png  已存在 {existing.stat().st_size/1024:.0f} KB")
            continue
        t0 = time.time()
        ok, out, rc = shoot(name, url, w, h, outdir)
        dt = time.time() - t0
        if ok:
            okn += 1
            print(f"  ✅ [{grp}] {name}.png  {out.stat().st_size/1024:.0f} KB  ({dt:.1f}s)")
        else:
            print(f"  ❌ [{grp}] {name}  失败 (rc={rc}, {dt:.1f}s)")
    print(f"\n  成功 {okn}/{total}")
    return 0 if okn == total else 2


if __name__ == "__main__":
    sys.exit(main())
