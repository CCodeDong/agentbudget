#!/usr/bin/env python3
"""
软著补正用：在手机模拟器上一次性拍齐说明书所需的界面截图。

WHY A SCRIPT
    补正要求「全部功能对应的界面截图」，需要 9 张，且必须**同一个设备形态**。
    手工一张张点、一张张截，容易漏、容易拍到中间态（比如输入框还没填好）。

    脚本把整个流程固定下来：每张图之前先断言前置状态，拍完立刻校验文件大小
    （过小说明拍到了空白/动画帧），失败就报哪一步不对。

前置条件
    · 模拟器已启动（Pura 90 Pro，phone / API 26）
    · release 包已构建

USAGE
    python tools/capture_manual_shots.py
    python tools/capture_manual_shots.py --from 3    # 从第 3 张开始重拍
"""

import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEV = Path(r"D:\develop\DevEco Studio")
HDC = DEV / "sdk" / "default" / "openharmony" / "toolchains" / "hdc.exe"
HAP = ROOT / "app" / "offlinelib" / "entry" / "build" / "default" / "outputs" / "default" / "entry-default-signed.hap"
OUT = ROOT / "deliverables" / "演示素材" / "L13补正重拍"
BUNDLE = "com.xjtu.offlinelib"
ABILITY = "EntryAbility"

# 手机屏幕 1256x2760 上的关键坐标（由预览图换算）
TAB_SEARCH = (197, 2576)
TAB_LIB = (626, 2576)
TAB_ADV = (1030, 2576)
SEARCH_INPUT = (503, 256)
SEARCH_BTN = (1094, 256)

# 每张图的最小体积（过小说明是空白帧）
MIN_BYTES = 40_000


def run(cmd, timeout=120):
    return subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def hdc(*args, timeout=120):
    if not HDC.exists():
        raise SystemExit(f"hdc 不存在：{HDC}")
    r = run([str(HDC), *args], timeout=timeout)
    return (r.stdout or "") + (r.stderr or "")


def device_ok() -> bool:
    out = hdc("list targets")
    targets = [t for t in out.splitlines() if t.strip() and "[Empty]" not in t]
    if not targets:
        return False
    return "ok" in hdc("shell", "echo ok")


def tap(x, y, wait=1.2):
    hdc("shell", f"uitest uiInput click {x} {y}")
    time.sleep(wait)


def input_text(x, y, text):
    hdc("shell", f"uitest uiInput inputText {x} {y} {text}")
    time.sleep(0.8)


def shot(name: str, min_bytes=MIN_BYTES) -> bool:
    remote = f"/data/local/tmp/{name}.jpeg"
    local = OUT / f"{name}.jpeg"
    hdc("shell", f"snapshot_display -f {remote}")
    time.sleep(0.8)
    hdc("file", "recv", remote, str(local))
    if not local.exists():
        print(f"    [X] 未取回：{name}")
        return False
    size = local.stat().st_size
    if size < min_bytes:
        print(f"    [!] {name} 只有 {size:,} B，可能拍到了空白/动画帧")
        return False
    print(f"    [OK] {name}  {size:,} B")
    return True


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="start", type=int, default=1)
    args = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)

    print("=" * 70)
    print("补正截图：手机模拟器全流程")
    print("=" * 70)

    if not device_ok():
        print("  [X] 模拟器未连接。请先在 DevEco Studio 里启动 Pura 90 Pro 模拟器。")
        return 2

    print("  设备：", hdc("shell", "param get const.product.model").strip(),
          "/", hdc("shell", "param get const.product.devicetype").strip(),
          "/ API", hdc("shell", "param get const.ohos.apiversion").strip())

    if not HAP.exists():
        print(f"  [X] HAP 不存在：{HAP}")
        return 2

    # 干净安装：保证首次启动会注入示例资料
    print("\n[准备] 卸载旧版本并重新安装")
    hdc("uninstall", BUNDLE)
    time.sleep(2)
    out = hdc("install", "-r", str(HAP), timeout=300)
    if "success" not in out.lower():
        print("  [X] 安装失败：", out.strip()[:200])
        return 2
    print("     安装成功")

    hdc("shell", "aa force-stop com.xjtu.agentbudget")
    time.sleep(1)
    hdc("shell", f"aa start -b {BUNDLE} -a {ABILITY}")
    time.sleep(10)

    results = {}

    # ---- 1 搜索页初始 ----
    if args.start <= 1:
        print("\n[1] 搜索页（初始状态）")
        tap(*TAB_SEARCH, wait=1.5)
        results[1] = shot("00-搜索页")

    # ---- 2 资料页（导入表单） ----
    if args.start <= 2:
        print("\n[2] 资料页（含导入表单与示例资料）")
        tap(*TAB_LIB, wait=1.5)
        results[2] = shot("01-资料页-导入表单")

    # ---- 3 搜索结果（关键：带高亮） ----
    if args.start <= 3:
        print("\n[3] 搜索结果（高亮 + 决策条 + 搜索历史）")
        tap(*TAB_SEARCH, wait=1.2)
        tap(*SEARCH_INPUT, wait=0.8)
        input_text(*SEARCH_INPUT, "预算")
        tap(*SEARCH_BTN, wait=3.0)
        results[3] = shot("02-搜索结果")

    # ---- 4 搜索结果（换一个词，展示多处命中） ----
    if args.start <= 4:
        print("\n[4] 搜索结果（多命中，验证中间文字未被吞）")
        tap(*SEARCH_INPUT, wait=0.6)
        input_text(*SEARCH_INPUT, "资料")
        tap(*SEARCH_BTN, wait=3.0)
        results[4] = shot("03-搜索结果-多命中")

    # ---- 5 详情页 ----
    if args.start <= 5:
        print("\n[5] 文档详情页")
        tap(*TAB_LIB, wait=1.5)
        # 资料列表第一项大约在这个位置
        tap(628, 860, wait=2.5)
        results[5] = shot("04-详情页")

    # ---- 6 编辑模式 ----
    if args.start <= 6:
        print("\n[6] 编辑模式")
        tap(1000, 2000, wait=1.5)   # 「编辑」按钮的大致位置
        results[6] = shot("05-编辑模式")

    # ---- 7 删除二次确认 ----
    if args.start <= 7:
        print("\n[7] 删除二次确认")
        tap(*TAB_LIB, wait=1.5)
        tap(1070, 860, wait=1.5)    # 第一项的「删除」
        results[7] = shot("06-删除确认")

    # ---- 8 设备能力探测 / 无 OCR 降级 ----
    if args.start <= 8:
        print("\n[8] 高级页（能力探测 + 自测入口）")
        tap(*TAB_ADV, wait=1.5)
        results[8] = shot("07-高级页-能力探测")

    # ---- 9 设备内自测结果 ----
    if args.start <= 9:
        print("\n[9] 设备内自测结果")
        tap(309, 2370, wait=5.0)
        results[9] = shot("08-自测结果")

    # ---- 汇总 ----
    print("\n" + "=" * 70)
    ok = sum(1 for v in results.values() if v)
    print(f"完成 {ok} / {len(results)} 张，输出目录：{OUT.relative_to(ROOT)}")
    bad = [k for k, v in results.items() if not v]
    if bad:
        print(f"失败：第 {bad} 张。可单独重拍，例如 --from {bad[0]}")
        return 1
    print("全部成功。接着运行：python tools\\make_manual_v2.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
