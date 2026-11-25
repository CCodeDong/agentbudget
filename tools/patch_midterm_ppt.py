#!/usr/bin/env python3
"""
中期答辩 PPT 内容修订（5 处）。

修订依据（全部经实验数据核对）：
  P10  数字标签错位。实测 codec_cost.json：
         natural 28.8 / structured 18.8 / summary@40 16.8
       原写「自然 28、摘要 18、结构化 17」——把最省的摘要写成了最贵的。
       改为按大小降序：自然 29、结构化 19、摘要 17。
  P12  去掉无限定的「第一个」，按开题定下的纪律加限定。
  P13  k=5 口径冲突：P11 的 776.0 来自 results_adaptive（开摘要，预算 40），
       本页 712.7 来自 results_ksweep（不开摘要）。补一句说明。
  P15  「约 28 字符」与 docs/12 §6 的「约 30 字符」不一致，统一为 30。
  P16  删除孤立成段的「。」（整份 PPT 唯一一处）。

做法：只改 <a:t> 的文本内容，不动任何版式、字号、位置。
输出：新文件，不覆盖原件。
"""

import shutil
import sys
import zipfile
from pathlib import Path

SRC = Path(
    r"C:\Users\86178\.dsh\attachments\v1\files\9e"
    r"\9ef238c72629fb728b2cf3a18821c85ef8798d1f553c14490ec9b6798599a583"
    r"\端侧多智能体系统的联合预算调度-中期答辩.pptx"
)
OUT = Path(
    r"C:\Users\86178\Documents\deepseek-harness\Project"
    r"\端侧多智能体系统的联合预算调度-中期答辩-修订版.pptx"
)

# slide 号 -> {run 索引: 新文本}
# 索引来自实测的 <a:t> 顺序（见工具输出的逐 run 清单）
EDITS = {
    10: {
        # 原：'同一条消息：自然 28、' + '摘要 18、结构化 17 token。'
        # 改成按 token 数降序，并修正取值
        10: "同一条消息：自然 29、结构化 19、",
        11: "摘要 17 token。",
    },
    12: {
        9: "在我们测过的范围内，这是第一个不被任何基线支配、同时支配多个基线的策略。",
    },
    13: {
        # 「注意」卡片补上 k=5 的口径说明，避免与 P11 的 776.0 冲突
        18: "这些数字都来自模拟端点，说的是机制，不是最终结论；P11 的 776.0 为开摘要口径，此处不开摘要。",
    },
    15: {
        7: "已渲染消息的回显，约 30 字符的",
    },
    16: {
        2: "",  # 孤立成段的「。」
    },
}


def patch_slide(xml: str, mapping: dict) -> tuple[str, int]:
    """按 <a:t> 出现顺序替换指定索引的文本。"""
    import re

    parts = re.split(r"(<a:t>)([^<]*)(</a:t>)", xml)
    # parts 形如 [pre, '<a:t>', text, '</a:t>', mid, '<a:t>', text, ...]
    idx = -1
    changed = 0
    out = []
    i = 0
    while i < len(parts):
        seg = parts[i]
        if seg == "<a:t>" and i + 3 < len(parts) + 1:
            idx += 1
            text = parts[i + 1]
            close = parts[i + 2]
            if idx in mapping:
                new = mapping[idx]
                if text != new:
                    changed += 1
                    text = new
            out.append(seg)
            out.append(text)
            out.append(close)
            i += 3
            continue
        out.append(seg)
        i += 1
    return "".join(out), changed


def main():
    if not SRC.exists():
        print(f"❌ 源文件不存在: {SRC}")
        return 1

    # 先复制到工作区（源在只读附件目录）
    OUT.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SRC, OUT)

    # 读全部条目
    with zipfile.ZipFile(SRC) as z:
        items = [(info, z.read(info.filename)) for info in z.infolist()]

    # 改写目标 slide
    new_items = []
    total = 0
    for info, data in items:
        name = info.filename
        hit = None
        for n in EDITS:
            if name == f"ppt/slides/slide{n}.xml":
                hit = n
                break
        if hit is not None:
            xml = data.decode("utf-8")
            xml2, changed = patch_slide(xml, EDITS[hit])
            if changed:
                print(f"  ✅ slide{hit}.xml  改了 {changed} 处")
                total += changed
            else:
                print(f"  ⚠️ slide{hit}.xml  未改动（索引可能不对）")
            data = xml2.encode("utf-8")
        new_items.append((info, data))

    # 写回（保留原压缩方式）
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
        for info, data in new_items:
            zi = zipfile.ZipInfo(info.filename, date_time=info.date_time)
            zi.compress_type = info.compress_type
            zi.external_attr = info.external_attr
            z.writestr(zi, data)

    print(f"\n  合计改动 {total} 处")
    print(f"  输出: {OUT.name}  ({OUT.stat().st_size/1024/1024:.2f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
