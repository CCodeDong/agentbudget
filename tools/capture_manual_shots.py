#!/usr/bin/env python3
"""
软著补正用：在手机模拟器上拍齐说明书所需的界面截图。

WHY A SCRIPT
    补正要求「全部功能对应的界面截图」，需要 9 张，且必须**同一个设备形态**。
    手工一张张点容易漏；更重要的问题是**中间态**——比如键盘还弹着就截图，
    或者键盘挡住了底部标签栏导致后续点击全部点错。

    ⚠️ 这个脚本第一版就踩了那个坑：
       输入关键词 → 键盘弹出 → 底部「资料」「高级」标签被键盘遮住
       → 后续 tap 全打在键盘上（把文字敲成了「预算资料 哦7」）
       → 第 4–9 张全部拍成了同一个搜索页。

    两条修正：
      1. **把会弹键盘的步骤放到最后**，前面先拍不涉及输入的页面
      2. 每次输入后调用 dismiss_keyboard() 主动收起键盘再继续

    另外每张图拍完校验体积（过小说明拍到空白/动画帧），失败会报出是哪一步。

前置条件
    · 模拟器已启动（Pura 90 Pro，phone / API 26）
    · release 包已构建

USAGE
    python tools/capture_manual_shots.py
    python tools/capture_manual_shots.py --only 03     # 只重拍某一步
    python tools/capture_manual_shots.py --keep        # 不重装，沿用当前应用状态
"""

import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEV = Path(r"D:\develop\DevEco Studio")
HDC = DEV / "sdk" / "default" / "openharmony" / "toolchains" / "hdc.exe"
HAP = (ROOT / "app" / "offlinelib" / "entry" / "build" / "default"
       / "outputs" / "default" / "entry-default-signed.hap")
OUT = ROOT / "deliverables" / "演示素材" / "L13补正重拍"
BUNDLE = "com.xjtu.offlinelib"
ABILITY = "EntryAbility"

# ---- 坐标（手机屏 1256x2760，由实际截图量出来的，不是猜的）----
TAB_SEARCH = (197, 2576)
TAB_LIB = (626, 2576)
TAB_ADV = (1030, 2576)
SEARCH_INPUT = (503, 256)
SEARCH_BTN = (1094, 256)
LIB_ITEM = (432, 1439)      # 资料列表第一项（点开查看）
LIB_DELETE = (1072, 1440)   # 第一项的「删除」按钮
SELFTEST_BTN = (309, 2370)  # 高级页「运行设备内自测」
DETAIL_EDIT = (1108, 235)   # 详情页右上角「编辑」
BLANK = (628, 1600)         # 空白区域，用于收起键盘
PICK_PHOTO = (285, 1078)    # 资料页「从相册选图识别」
LIB_TEXTAREA = (626, 748)   # 资料页「粘贴或输入要入库的内容」多行框
LIB_ADD = (252, 1222)       # 资料页「加入资料库」

MIN_BYTES = 40_000


def run(cmd, timeout=180):
    return subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def hdc(*args, timeout=180):
    if not HDC.exists():
        raise SystemExit(f"hdc 不存在：{HDC}")
    r = run([str(HDC), *args], timeout=timeout)
    return (r.stdout or "") + (r.stderr or "")


def device_ok() -> bool:
    out = hdc("list targets")
    if not [t for t in out.splitlines() if t.strip() and "[Empty]" not in t]:
        return False
    return "ok" in hdc("shell", "echo ok")


def tap(x, y, wait=1.2):
    hdc("shell", f"uitest uiInput click {x} {y}")
    time.sleep(wait)


def dismiss_keyboard():
    """收起键盘。

    试过两种写法：
      · 点空白处 → 不可靠。列表页点空白不会让输入框失焦，键盘仍留在屏幕上
        （截图底部一条键盘，还带着"来自剪贴板"的候选条）
      · 按 BACK（keyEvent 4）→ 可靠。**键盘开着时 BACK 只关键盘，不会返回页面**。
        这也是系统的标准行为。

    调用时机很关键：必须在输入之后、键盘还开着时调用。
    如果键盘已经关了再按 BACK，就会触发页面返回 —— 所以只在输入后调用。
    """
    # 键值必须是**鸿蒙**的 KEYCODE_BACK = 2。
    # 之前用过 4（那是 Android 的 BACK），在鸿蒙上无效，键盘原样留着。
    hdc("shell", "uitest uiInput keyEvent 2")
    time.sleep(1.2)


def input_text(x, y, text):
    tap(x, y, wait=0.6)
    hdc("shell", f"uitest uiInput inputText {x} {y} {text}")
    time.sleep(0.8)


def clear_and_type(text):
    """清空搜索框再输入。长按选不全，用退格更稳。"""
    tap(*SEARCH_INPUT, wait=0.6)
    # 退 30 次足以清空一行搜索词
    for _ in range(30):
        hdc("shell", "uitest uiInput keyEvent 2055")  # KEYCODE_DEL
    time.sleep(0.4)
    hdc("shell", f"uitest uiInput inputText {SEARCH_INPUT[0]} {SEARCH_INPUT[1]} {text}")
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
        print(f"    [!] {name} 只有 {size:,} B，可能拍到空白/动画帧")
        return False
    print(f"    [OK] {name}  {size:,} B")
    return True


# ---------------------------------------------------------------------------
# 步骤表：**不弹键盘的在前，弹键盘的在后**
# ---------------------------------------------------------------------------
# 步骤表
#
# ⚠️ 设计要点：**每一步都重启应用**，不依赖上一步留下的界面状态。
#
#    踩过的两个坑都在这里：
#    · 输入关键词后键盘弹出，挡住底部标签栏 → 后续 tap 全打在键盘上
#    · 详情页是**全屏页面，没有底部标签栏** → 从详情页 tap 标签栏会打空，
#      于是"删除确认""高级页""自测"三张全拍成了详情页（文件大小完全一样）
#
#    重启虽然慢（每步约 10 秒），但状态确定，不会一个错带崩后面全部。
# ---------------------------------------------------------------------------
STEPS = [
    ("01", "搜索页（初始状态）", "00-搜索页"),
    ("02", "资料页（导入表单 + 示例资料）", "01-资料页-导入表单"),
    ("03", "文档详情页", "04-详情页"),
    ("04", "编辑模式", "05-编辑模式"),
    ("05", "删除二次确认", "06-删除确认"),
    ("06", "高级页（能力探测 + 自测入口）", "07-高级页-能力探测"),
    ("07", "设备内自测结果", "08-自测结果"),
    ("08", "搜索结果（高亮 + 决策条 + 搜索历史）", "02-搜索结果"),
    ("09", "系统相册选择器（无需权限）", "09-相册选择器"),
    ("10", "文本导入后重启，资料仍在", "10-重启后资料仍在"),
]


def fresh_start():
    """重启应用，回到首页标签视图。"""
    hdc("shell", f"aa force-stop {BUNDLE}")
    time.sleep(2)
    hdc("shell", f"aa start -b {BUNDLE} -a {ABILITY}")
    time.sleep(9)


def do_step(step_id: str) -> bool:
    """每个步骤都从"应用刚启动"这个确定状态开始。"""
    fresh_start()

    if step_id == "01":
        tap(*TAB_SEARCH, wait=1.5)
        return shot("00-搜索页")

    if step_id == "02":
        tap(*TAB_LIB, wait=1.5)
        return shot("01-资料页-导入表单")

    if step_id == "03":
        tap(*TAB_LIB, wait=1.5)
        tap(*LIB_ITEM, wait=2.5)
        return shot("04-详情页")

    if step_id == "04":
        tap(*TAB_LIB, wait=1.5)
        tap(*LIB_ITEM, wait=2.5)
        tap(*DETAIL_EDIT, wait=2.0)
        return shot("05-编辑模式")

    if step_id == "05":
        tap(*TAB_LIB, wait=1.5)
        tap(*LIB_DELETE, wait=1.5)
        return shot("06-删除确认")

    if step_id == "06":
        tap(*TAB_ADV, wait=1.5)
        return shot("07-高级页-能力探测")

    if step_id == "07":
        tap(*TAB_ADV, wait=1.5)
        tap(*SELFTEST_BTN, wait=5.0)
        return shot("08-自测结果")

    if step_id == "08":
        tap(*TAB_SEARCH, wait=1.2)
        clear_and_type("预算")
        tap(*SEARCH_BTN, wait=3.0)
        dismiss_keyboard()
        return shot("02-搜索结果")

    if step_id == "09":
        # 相册选择器由**系统**弹出，应用不申请任何权限。
        # 模拟器相册可能是空的，但选择器界面上那句
        # "应用仅可访问您选定的图片和视频"正是要展示的东西。
        tap(*TAB_LIB, wait=1.5)
        tap(*PICK_PHOTO, wait=4.5)
        ok = shot("09-相册选择器")
        hdc("shell", "uitest uiInput keyEvent 2")   # 退出系统界面，避免影响后续
        time.sleep(1.5)
        return ok

    if step_id == "10":
        # ① 用粘贴文本导入一份新资料
        tap(*TAB_LIB, wait=1.5)
        tap(*LIB_TEXTAREA, wait=0.8)
        hdc("shell", f"uitest uiInput inputText {LIB_TEXTAREA[0]} {LIB_TEXTAREA[1]} "
                     "离线资料库是一款全程离线的个人资料检索工具")
        time.sleep(1.0)
        dismiss_keyboard()
        tap(*LIB_ADD, wait=3.5)
        # ② 重启应用 —— 验证持久化
        fresh_start()
        # ③ 回到资料页：应显示 2 份，且提示"已恢复"
        tap(*TAB_LIB, wait=2.0)
        return shot("10-重启后资料仍在")

    print(f"    [!] 未知步骤 {step_id}")
    return False


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", help="只跑某一步，如 03")
    ap.add_argument("--keep", action="store_true", help="不重装应用")
    args = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    print("=" * 70)
    print("补正截图：手机模拟器")
    print("=" * 70)

    if not device_ok():
        print("  [X] 模拟器未连接。请先在 DevEco Studio 里启动 Pura 90 Pro 模拟器。")
        return 2

    print("  设备：", hdc("shell", "param get const.product.model").strip(),
          "/", hdc("shell", "param get const.product.devicetype").strip(),
          "/ API", hdc("shell", "param get const.ohos.apiversion").strip())

    if not args.keep:
        if not HAP.exists():
            print(f"  [X] HAP 不存在：{HAP}")
            return 2
        print("\n[准备] 干净安装（保证首次启动注入示例资料）")
        hdc("uninstall", BUNDLE)
        time.sleep(2)
        out = hdc("install", "-r", str(HAP), timeout=300)
        if "success" not in out.lower():
            print("  [X] 安装失败：", out.strip()[:200])
            return 2
        print("     安装成功")

    # 无论是否 --keep 都重启应用。
    #
    # ⚠️ 这一点踩过坑：只用 --keep 跳过安装、不重启应用时，
    # 应用会停在上次那张「搜索页 + 键盘弹着」的状态，
    # 底部标签栏被键盘遮住，第一个 tap 就打在键盘上，
    # 于是「详情页」拍出来还是搜索页。→ 重启是必须的。
    print("\n[准备] 重启应用（保证从首页开始）")
    hdc("shell", "aa force-stop com.xjtu.agentbudget")
    hdc("shell", "aa force-stop " + BUNDLE)
    time.sleep(2)
    hdc("shell", f"aa start -b {BUNDLE} -a {ABILITY}")
    time.sleep(10)

    todo = [s for s in STEPS if (not args.only or s[0] == args.only)]
    results = {}
    for sid, desc, _fname in todo:
        print(f"\n[{sid}] {desc}")
        results[sid] = do_step(sid)

    print("\n" + "=" * 70)
    ok = sum(1 for v in results.values() if v)
    print(f"完成 {ok} / {len(results)} 张 → {OUT.relative_to(ROOT)}")
    bad = [k for k, v in results.items() if not v]
    if bad:
        print(f"失败步骤：{bad}，可用 --only <步骤号> 重拍")
        return 1
    print("接着运行：python tools\\make_manual_v2.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
