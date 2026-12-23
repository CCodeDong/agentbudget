#!/usr/bin/env python3
"""
生成软著补正用的《软件说明书》（带界面截图 + 操作说明）。

WHY THIS REPLACES THE OLD MANUAL
    2026-11-21 收到补正通知书，原文要求：

      请在文档鉴别材料中补充该软件运行全部功能所对应的界面截图，
      并配合文字介绍软件根据操作，截图需真实、完整、清晰，
      功能操作介绍需详尽、全面，体现出与申请表中填写的软件主要功能
      和技术特点、源程序或源程序截图相符合的软件功能。

    也就是说 —— 旧说明书（9 页纯文字）不合格，**必须有界面截图 + 操作步骤**。

    所以这一版按「一个功能一节」组织：
      功能名 → 操作步骤（编号）→ 界面截图 → 界面元素说明 → 与申请表的对应

    最后一章专门做「申请表主要功能 ↔ 本说明书节次 ↔ 截图」的对照表，
    因为审查员要核的就是这三者一致。

图像缺失处理
    缺图不会中断生成，而是在文档里留一个醒目的占位说明，
    并在命令行打印缺失清单。这样可以先出文字部分，图补齐后再生成一次。

USAGE
    python tools/make_manual_v2.py --check    # 只看缺哪几张图
    python tools/make_manual_v2.py            # 生成 docx
"""

import argparse
import sys
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "deliverables" / "演示素材"
OUT = ROOT / "deliverables" / "软著登记"

SOFTWARE_NAME = "离线资料库软件"
VERSION = "V1.0"
TITLE = f"{SOFTWARE_NAME} {VERSION} 软件说明书"

# ---------------------------------------------------------------------------
# 功能章节定义
#
# 顺序刻意与申请表的「主要功能」1–6 一致，方便审查员逐条对照。
# 每节的 shots 可以有多个候选，取第一个存在的（便于先用旧图后用新图）。
# ---------------------------------------------------------------------------
SECTIONS = [
    {
        "no": "4.1",
        "func": "资料导入 —— 文本粘贴",
        "steps": [
            "启动应用后，点击底部「资料」标签进入资料页。",
            "页面顶部显示当前资料库统计：「资料 N 份」「片段 N 个」。",
            "在「标题（可留空）」输入框填写资料标题；留空时自动命名为「未命名资料」。",
            "在「粘贴或输入要入库的内容…」多行输入框中粘贴或输入正文。",
            "点击「加入资料库」按钮。",
            "入库成功后，该资料立即出现在下方资料列表，统计数字同步增加。",
        ],
        "shots": [
            ("资料页与导入表单", ["L13补正重拍/01-资料页-导入表单.jpeg",
                              "L10 资料管理与详情/01-资料页-新增导入文件.jpeg"]),
        ],
        "points": [
            "「从相册选图识别」与「加入资料库」为两个独立入口；前者只把识别结果填入输入框，不直接入库。",
            "入库时软件按内容长度自适应决定分块大小，因此「片段 N 个」可能大于 1。",
        ],
        "maps": "申请表主要功能 1「资料导入：支持粘贴文本」",
    },
    {
        "no": "4.2",
        "func": "资料导入 —— 相册选图识别",
        "steps": [
            "在「资料」页点击「从相册选图识别」按钮。",
            "软件随即提示「请在系统相册中选择图片…」，并由**系统**弹出相册选择界面（选择器由系统提供，应用不申请相册权限）。",
            "选择一张包含文字的图片。",
            "软件调用设备本机文字识别能力处理该图片。",
            "识别完成后，识别出的文字自动填入「粘贴或输入要入库的内容…」输入框，并提示「已填入下方输入框，确认后点『加入资料库』」。",
            "用户核对识别结果，确认无误后点击「加入资料库」正式入库。",
        ],
        "shots": [
            ("点击「从相册选图识别」后，软件提示由系统相册选择图片",
             ["L13补正重拍/09-相册选择器.jpeg"]),
            ("识别结果自动回填输入框（在具备识别能力的设备上运行）",
             ["L13补正重拍/11-OCR识别结果回填.jpeg"]),
            ("不具备识别能力的设备上，能力探测显示该项不可用，其余功能正常",
             ["L13补正重拍/07-高级页-能力探测.jpeg"]),
        ],
        "points": [
            "整个过程不申请相册读取权限：由系统界面让用户挑选，应用只获得用户选中的那一个文件的临时访问 URI。",
            "识别结果**不直接入库**，而是先填入输入框由用户确认，因为识别可能有误。",
            "文字识别使用**设备本机**的识别能力，图片不离开设备。若设备不具备该能力，软件按 4.10 的降级逻辑提示用户改用文本导入，**不会崩溃，也不会擅自改为上传**。",
            "本节第二张截图取自具备识别能力的设备（HarmonyOS 2in1），展示识别结果回填输入框的实际效果；第一、三张取自不具备该能力的环境，展示调用入口与降级表现。两者的差异正是 4.10 所述「能力缺失时降级」这一设计的体现。",
        ],
        "maps": "申请表主要功能 1「从系统相册选图识别」",
    },
    {
        "no": "4.3",
        "func": "资料导入 —— 文件选择器导入",
        "steps": [
            "在「资料」页点击「导入文件」按钮。",
            "系统弹出文件选择界面，软件已限定只显示 .txt / .md / .markdown 文件。",
            "选择一个文件。",
            "软件读取文件内容（单文件上限 4 MB）并以文件名为标题入库。",
            "入库结果以提示文字显示，资料列表同步更新。",
        ],
        "shots": [
            ("资料页中的导入入口", ["L13补正重拍/01-资料页-导入表单.jpeg",
                             "L10 资料管理与详情/01-资料页-新增导入文件.jpeg"]),
        ],
        "points": [
            "与相册一样，文件选择器同样不需要申请存储权限。",
            "超过 4 MB 的文件不予导入，避免一次读入内存过大。",
        ],
        "maps": "申请表主要功能 1「从文件选择器导入 txt/md」",
    },
    {
        "no": "4.4",
        "func": "全文检索与命中高亮",
        "steps": [
            "点击底部「搜索」标签。",
            "在顶部「搜索你的资料…」输入框输入关键词。",
            "点击「搜索」按钮（或按输入法回车）。",
            "软件在本机完成检索，返回命中片段列表。",
            "每条结果显示来源资料标题、相关度得分，以及**带红色加粗高亮的原文片段**。",
            "搜索过的关键词会出现在输入框下方的「最近」区域，点击可再次检索，「清空」可清除历史。",
        ],
        "shots": [
            ("检索结果与命中高亮", ["L13补正重拍/02-搜索结果.jpeg"]),
        ],
        "points": [
            "高亮位置由检索模块返回的命中区间决定，与原文逐字符对应。",
            "多个命中词之间保留原文全部内容，不省略、不拼接。",
        ],
        "maps": "申请表主要功能 2「全文检索：中英文混合检索，返回原文片段并高亮命中词」",
    },
    {
        "no": "4.5",
        "func": "自适应结果数量（得分分布驱动）",
        "steps": [
            "在「搜索」页保持「检索深度」开关为开（默认），此时右侧显示「按得分分布自适应」。",
            "执行一次检索。",
            "结果列表上方出现蓝色决策说明条，第一行形如：",
            "　　「返回 N 条 · 来源 score-gap · 限制方 information」",
            "其中「来源 score-gap」表示本次返回条数由**候选得分分布的断层位置**决定，而非固定值。",
            "关闭「检索深度」开关后重新检索，条数改为固定值，说明条中的「来源」随之变化。",
        ],
        "shots": [
            ("决策说明条：来源与限制方", ["L13补正重拍/02-搜索结果.jpeg"]),
        ],
        "points": [
            "算法观察相邻候选的相对得分落差，在最大且超过 5% 的断层处截断。",
            "得分分布平坦（无可信断层）时取上界，因为此时无法区分相关程度。",
            "该策略在真实语料 150 条查询上的实测结果见第六章。",
        ],
        "maps": "申请表主要功能 3「自适应结果数量：观察候选的得分分布，在明显断层处截断」",
    },
    {
        "no": "4.6",
        "func": "资源预算决策与限制方提示",
        "steps": [
            "同一决策说明条的第二行显示资源层判断，形如：",
            "　　「候选 M 条 · 资源约束：受时间预算限制」",
            "若内容层面决定的条数更大，而资源层面不足，界面会显示「限制方 resource」，表示本次是被资源限制。",
            "可用时间、可用内存、当前电量三者分别判断，取最小可承受条数。",
        ],
        "shots": [
            ("决策说明条：资源约束", ["L13补正重拍/02-搜索结果.jpeg"]),
        ],
        "points": [
            "「内容相关性」与「资源可用性」是两个独立信号，分别判断后取较小值。",
            "电量低于阈值时主动降低返回条数以降低耗电。",
            "界面上明确告知用户是哪一方在限制，而不是笼统给一个数字。",
        ],
        "maps": "申请表主要功能 4「资源预算决策：可用时间、内存、电量单独判断，与内容相关性分开」",
    },
    {
        "no": "4.7",
        "func": "资料管理 —— 列表、详情与编辑",
        "steps": [
            "点击「资料」标签查看资料列表，每项显示标题、来源类型与字符数。",
            "点击任一资料进入详情页，可查看完整正文。",
            "点击「编辑」进入编辑模式，正文变为可编辑状态。",
            "修改后点击保存，软件以新内容替换原资料（旧片段被替换，索引同步更新）。",
        ],
        "shots": [
            ("文档详情页", ["L13补正重拍/04-详情页.jpeg", "L10 资料管理与详情/02-文档详情页.jpeg"]),
            ("编辑模式", ["L13补正重拍/05-编辑模式.jpeg", "L10 资料管理与详情/04-编辑模式.jpeg"]),
        ],
        "points": [
            "编辑采用「替换」而非「追加」：旧资料的片段全部作废，新内容重新分块入库。",
        ],
        "maps": "申请表主要功能 5「资料管理：列表、详情查看与编辑」",
    },
    {
        "no": "4.8",
        "func": "资料管理 —— 删除与二次确认",
        "steps": [
            "在资料列表中点击某份资料的「删除」。",
            "界面弹出确认提示，要求再次确认。",
            "点击「确认删除」后该资料被移除；点击「取消」则不作改动。",
            "删除后统计数字同步减少，再次检索该资料的内容不会再命中。",
        ],
        "shots": [
            ("删除二次确认", ["L13补正重拍/06-删除确认.jpeg", "L10 资料管理与详情/03-删除两步确认.jpeg"]),
        ],
        "points": [
            "删除后相关片段在检索中立即不可见。",
            "为保持索引效率，删除采用标记方式，累积到阈值后自动压缩。",
        ],
        "maps": "申请表主要功能 5「删除确认、搜索历史」",
    },
    {
        "no": "4.9",
        "func": "数据持久化（重启后资料仍在）",
        "steps": [
            "确认资料库中已有若干资料。",
            "完全退出应用（从最近任务中清除）。",
            "重新启动应用。",
            "进入「资料」标签，此前导入的资料全部仍在，统计数字一致。",
            "直接检索此前导入的内容，仍可正常命中。",
        ],
        "shots": [
            ("重启后资料已恢复（提示「存档 已恢复 1 份资料」）",
             ["L13补正重拍/10-重启后资料仍在.jpeg"]),
        ],
        "points": [
            "资料以 JSON 形式保存在应用私有沙箱目录，重启时读回并重建索引，不持久化索引本身。",
            "读取时逐条校验，损坏条目跳过而非整体失败。",
        ],
        "maps": "申请表主要功能 6「数据持久化：资料在应用重启后保留」",
    },
    {
        "no": "4.10",
        "func": "设备能力探测与优雅降级",
        "steps": [
            "点击底部「高级」标签。",
            "页面顶部「设备能力探测（canIUse）」逐项显示本机是否具备 OCR、端侧检索、视觉基础能力等。",
            "在缺少 OCR 能力的设备上，各项显示红色叉号，而应用其余功能完全正常。",
            "此时若尝试相册识别，软件会明确提示该设备不支持，并建议改用文本导入。",
        ],
        "shots": [
            ("能力探测：本机不具备 OCR 时显示为红叉，其余功能正常",
             ["L13补正重拍/07-高级页-能力探测.jpeg",
              "L6手机形态与能力差异/03-无OCR设备-优雅降级.jpeg"]),
        ],
        "points": [
            "能力探测只使用 canIUse 查询，不静态导入任何 Kit 模块，因此不可能把应用拖崩。",
            "识别能力被设计为可替换接口而非硬依赖：不具备时降级，不是崩溃。",
        ],
        "maps": "申请表技术特点 4「能力缺失时降级：光学识别被设计为可替换接口而非硬依赖」",
    },
    {
        "no": "4.11",
        "func": "设备内自测",
        "steps": [
            "在「高级」页点击「运行设备内自测」按钮。",
            "软件依次执行 14 项断言，覆盖索引、切词、分块、相关度排序、高亮、自适应条数、预算决策、存储往返、坏数据容错、识别质量判定与流水线。",
            "按钮右侧显示结果：「全部通过：14 / 14」。",
            "若任一项未通过，将显示「有失败：N / 14」，并在下方逐条列出未通过项。",
        ],
        "shots": [
            ("设备内自测全部通过", ["L13补正重拍/08-自测结果.jpeg", "L12-release混淆验证/01-release包-自测14项全通过.jpeg"]),
        ],
        "points": [
            "自测在发布构建（启用代码混淆）下同样全部通过，说明混淆未破坏核心逻辑。",
        ],
        "maps": "申请表技术特点 1–5 的综合验证",
    },
]

# 技术特点章节（无截图，纯文字，保留原说明书的论证）
TECH_SECTIONS = [
    ("5.1 不依赖词典的中文切词",
     "手机端没有可用的中文分词词典，也无需为此引入数十兆词表。本软件采用"
     "「单字 + 相邻二元组」方式切词：「离线资料库」切为 离/线/资/料/库 与 "
     "离线/线资/资料/料库。不做分词也能达到可用召回率，代价是索引词项数约为"
     "文本字数的两倍。英文与数字按非字母数字切分并统一转小写。"),
    ("5.2 BM25 相关度排序与倒排索引",
     "以倒排索引定位候选片段，用 BM25（k1=1.5，b=0.75）计算相关度并排序。"
     "排序结果直接决定返回顺序与高亮位置。"),
    ("5.3 分块随内容长度自适应",
     "≤1000 字整篇一块；1000–20000 字用 240 字/块、重叠 40 字；>20000 字用 "
     "400 字/块、重叠 60 字。相邻块保留重叠，避免关键词被切在边界导致漏检。"),
    ("5.4 增量删除与索引压缩",
     "删除采用标记方式，耗时只与被删资料的片段数成正比；标记比例超过 20% 时"
     "自动执行物理压缩。实测在 1000 份资料库中删除 10 份：标记删除约 7.6 ms，"
     "而立即全量重建约 7,322 ms。"),
    ("5.5 存储容错",
     "资料以 JSON 持久化，只保存资料本身不保存索引，启动时重建。读取时逐条校验，"
     "损坏条目跳过并继续，返回被跳过的条数——一份存档中某条损坏不应导致用户"
     "失去其余全部资料。"),
]


def _font(run, name="宋体", size=10.5, bold=False, color=None):
    run.font.name = name
    run.font.size = Pt(size)
    run.font.bold = bold
    if color:
        run.font.color.rgb = color
    run._element.rPr.rFonts.set(qn("w:eastAsia"), name)


def add_heading(doc, text, level=1):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(12 if level == 1 else 8)
    p.paragraph_format.space_after = Pt(6)
    size = {1: 16, 2: 13, 3: 11.5}[level]
    _font(p.add_run(text), "黑体", size, bold=True)
    return p


def add_para(doc, text, bold_prefix=None):
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(4)
    p.paragraph_format.first_line_indent = Cm(0)
    if bold_prefix:
        _font(p.add_run(bold_prefix), "宋体", 10.5, bold=True)
    _font(p.add_run(text), "宋体", 10.5)
    return p


def add_steps(doc, steps):
    for i, s in enumerate(steps, 1):
        p = doc.add_paragraph()
        p.paragraph_format.left_indent = Cm(0.6)
        p.paragraph_format.space_after = Pt(2)
        if s.startswith("　"):
            _font(p.add_run(s), "Consolas", 9.5)
        else:
            _font(p.add_run(f"({i}) "), "宋体", 10.5, bold=True)
            _font(p.add_run(s), "宋体", 10.5)


def add_picture_block(doc, caption, candidates, missing: list):
    """插入一张图；找不到就在原位留醒目占位。"""
    path = None
    for rel in candidates:
        p = SHOTS / rel
        if p.exists():
            path = p
            break
    if path is None:
        missing.append((caption, candidates))
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(6)
        _font(p.add_run(f"［待补图：{caption}］"), "宋体", 10.5, bold=True,
              color=RGBColor(0xC0, 0x39, 0x2B))
        _font(doc.add_paragraph().add_run(
            f"候选路径：{' / '.join(candidates)}"), "Consolas", 8.5,
            color=RGBColor(0x88, 0x88, 0x88))
        return False

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(6)
    # 手机竖屏图按宽度 6.5cm 插入；横屏图按 14cm
    try:
        from PIL import Image  # 可能没装
        with Image.open(path) as im:
            portrait = im.height > im.width
    except Exception:
        portrait = "3120x2080" not in str(path)
    width = Cm(6.5) if portrait else Cm(14)
    p.add_run().add_picture(str(path), width=width)

    cap = doc.add_paragraph()
    cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
    cap.paragraph_format.space_after = Pt(8)
    _font(cap.add_run(f"图 {caption}"), "宋体", 9, color=RGBColor(0x55, 0x55, 0x55))
    return True


def build(missing: list):
    doc = Document()
    for s in doc.sections:
        s.top_margin = Cm(2.2)
        s.bottom_margin = Cm(2.0)
        s.left_margin = Cm(2.4)
        s.right_margin = Cm(2.0)

    # ---- 封面 ----
    for _ in range(4):
        doc.add_paragraph()
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _font(p.add_run(TITLE), "黑体", 22, bold=True)
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _font(p.add_run("（补正版 · 含界面截图与操作说明）"), "宋体", 12)
    for _ in range(3):
        doc.add_paragraph()
    for line in ["软件名称：离线资料库软件", "版本号：V1.0",
                 "著作权人：谢东承", "开发方式：单独开发",
                 "补正通知书流水号：2026R11L3771548",
                 "补正期限：2026 年 11 月 21 日"]:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _font(p.add_run(line), "宋体", 11)
    doc.add_page_break()

    # ---- 一、软件概述 ----
    add_heading(doc, "一、软件概述", 1)
    add_para(doc, "本软件是一款运行于 HarmonyOS 设备的个人资料检索工具。用户把课堂讲义、"
                  "书页照片、笔记片段导入后，可用自然语言描述记得的内容，软件在本机完成"
                  "全文检索并返回原文片段与高亮位置。")
    add_para(doc, "全程离线：软件不申请任何系统权限，不发起任何网络请求，不向任何服务器"
                  "传输数据。全部资料仅保存在应用本机私有目录内。")
    add_para(doc, "本文档按「一个功能一节」组织，每节给出操作步骤与对应的界面截图，"
                  "第七章给出与登记申请表中「软件主要功能」「软件的技术特点」的逐条对应关系。")

    # ---- 二、运行环境 ----
    add_heading(doc, "二、运行环境", 1)
    add_para(doc, "操作系统：HarmonyOS NEXT（API 12 及以上）。")
    add_para(doc, "设备形态：手机、平板。")
    add_para(doc, "运行内存：2 GB 及以上。可用存储：50 MB 及以上（随资料量增长）。")
    add_para(doc, "网络：不需要。软件不申请网络权限。")
    add_para(doc, "开发语言与工具：ArkTS / TypeScript，DevEco Studio 26.0，HarmonyOS SDK API 26。")

    # ---- 三、启动与主界面 ----
    add_heading(doc, "三、软件启动与主界面构成", 1)
    add_heading(doc, "3.1 启动", 2)
    add_steps(doc, [
        "在设备桌面点击「离线资料库」图标启动应用。",
        "首次启动时，软件自动放入一份示例资料，便于用户立即体验检索。",
    ])
    add_heading(doc, "3.2 主界面构成", 2)
    add_para(doc, "主界面底部为三个标签页，分别对应三类操作：")
    add_steps(doc, [
        "「搜索」：检索入口，含关键词输入框、检索深度开关、最近关键词与结果列表。",
        "「资料」：资料库管理，含导入表单、资料列表与统计。",
        "「高级」：设备能力探测、识别质量测试、设备内自测与研究结论说明。",
    ])
    add_picture_block(doc, "主界面（搜索页）", ["L13补正重拍/00-搜索页.jpeg",
                                        "L6手机形态与能力差异/01-手机形态-搜索页.jpeg"], missing)

    # ---- 四、功能与操作说明 ----
    add_heading(doc, "四、功能与操作说明", 1)
    add_para(doc, "本章逐项说明软件的六项主要功能与三项辅助功能，每项给出操作步骤、"
                  "界面截图与界面元素说明。")
    for sec in SECTIONS:
        add_heading(doc, f"{sec['no']} {sec['func']}", 2)
        add_para(doc, "【操作步骤】")
        add_steps(doc, sec["steps"])
        for caption, candidates in sec["shots"]:
            add_picture_block(doc, caption, candidates, missing)
        add_para(doc, "【界面元素说明】")
        for pt in sec["points"]:
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(0.6)
            p.paragraph_format.space_after = Pt(2)
            _font(p.add_run("· " + pt), "宋体", 10.5)

    # ---- 五、技术特点 ----
    add_heading(doc, "五、技术特点说明", 1)
    for title, body in TECH_SECTIONS:
        add_heading(doc, title, 2)
        add_para(doc, body)

    # ---- 六、实测数据 ----
    add_heading(doc, "六、实测数据", 1)
    add_para(doc, "以下数据均可由软件附带的评估脚本重新生成。")
    add_heading(doc, "6.1 检索策略对比（150 条真实查询）", 2)
    add_para(doc, "语料为 64 个真实文档、2,295 个片段；查询由语料自动生成，均带已知答案。")
    for line in [
        "固定 3 条：召回率 100%、MRR 0.973、精确率 59.8%、平均返回 3.0 条",
        "自适应条数：召回率 100%、MRR 0.973、精确率 89.4%、平均返回 1.8 条",
    ]:
        p = doc.add_paragraph()
        p.paragraph_format.left_indent = Cm(0.6)
        p.paragraph_format.space_after = Pt(2)
        _font(p.add_run("· " + line), "宋体", 10.5)
    add_para(doc, "即：在召回率与排序质量相同的前提下，自适应策略精确率高出约 30 个百分点，"
                  "平均少返回约 40% 的条目。")
    add_heading(doc, "6.2 增量删除与全量重建", 2)
    add_para(doc, "1,000 份资料库删除 10 份：标记删除约 7.6 ms，立即全量重建约 7,322 ms。")
    add_heading(doc, "6.3 设备内自测", 2)
    add_para(doc, "14 项断言在发布构建（启用代码混淆）下全部通过。")

    # ---- 七、与申请表的对应关系 ----
    add_heading(doc, "七、软件功能与登记申请表的对应关系", 1)
    add_para(doc, "本章逐条对照申请表中填写的「软件的主要功能」与「软件的技术特点」，"
                  "说明其在本说明书中的位置与对应截图。")
    add_heading(doc, "7.1 软件的主要功能", 2)
    rows = [(s["maps"], f"{s['no']} {s['func']}") for s in SECTIONS]
    t = doc.add_table(rows=1, cols=2)
    t.style = "Table Grid"
    hdr = t.rows[0].cells
    for i, txt in enumerate(["申请表「主要功能」第 1–6 项", "本说明书对应章节"]):
        hdr[i].text = ""
        _font(hdr[i].paragraphs[0].add_run(txt), "宋体", 10, bold=True)
    for a, b in rows:
        cells = t.add_row().cells
        for i, txt in enumerate([a, b]):
            cells[i].text = ""
            _font(cells[i].paragraphs[0].add_run(txt), "宋体", 9.5)
    add_para(doc, "")
    add_heading(doc, "7.2 软件的技术特点", 2)
    rows2 = [
        ("技术特点 1：不依赖词典的中文切词", "5.1 节"),
        ("技术特点 2：BM25 相关度排序与倒排索引、增量删除", "5.2、5.4 节，6.2 节"),
        ("技术特点 3：分块随内容长度自适应", "5.3 节"),
        ("技术特点 4：能力缺失时降级", "4.10 节"),
        ("技术特点 5：存储容错", "5.5 节"),
        ("主要功能 1：资料导入（文本/相册/文件）", "4.1、4.2、4.3 节"),
        ("主要功能 2：全文检索与高亮", "4.4 节"),
        ("主要功能 3：自适应结果数量", "4.5 节，6.1 节"),
        ("主要功能 4：资源预算决策", "4.6 节"),
        ("主要功能 5：资料管理（列表/详情/编辑/删除/历史）", "4.7、4.8 节"),
        ("主要功能 6：数据持久化", "4.9 节"),
    ]
    t2 = doc.add_table(rows=1, cols=2)
    t2.style = "Table Grid"
    hdr = t2.rows[0].cells
    for i, txt in enumerate(["申请表条目", "本说明书对应章节"]):
        hdr[i].text = ""
        _font(hdr[i].paragraphs[0].add_run(txt), "宋体", 10, bold=True)
    for a, b in rows2:
        cells = t2.add_row().cells
        for i, txt in enumerate([a, b]):
            cells[i].text = ""
            _font(cells[i].paragraphs[0].add_run(txt), "宋体", 9.5)

    # ---- 八、附注 ----
    add_heading(doc, "八、附注", 1)
    for line in [
        "本软件不申请任何系统权限，不发起任何网络请求。",
        "本软件不包含生成式人工智能功能，不生成文本或图像内容。",
        "图片文字识别调用设备本机能力，图片不离开设备。",
        "软件全部数据处理均在本机完成。",
    ]:
        p = doc.add_paragraph()
        p.paragraph_format.left_indent = Cm(0.6)
        p.paragraph_format.space_after = Pt(2)
        _font(p.add_run("· " + line), "宋体", 10.5)

    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / f"{SOFTWARE_NAME}{VERSION}-软件说明书-补正版.docx"
    doc.save(str(out))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="只列出缺图")
    args = ap.parse_args()

    missing = []
    if args.check:
        for sec in SECTIONS:
            for caption, cands in sec["shots"]:
                if not any((SHOTS / c).exists() for c in cands):
                    missing.append((caption, cands))
        # 主界面那张
        if not any((SHOTS / c).exists() for c in
                   ["L13补正重拍/00-搜索页.jpeg", "L6手机形态与能力差异/01-手机形态-搜索页.jpeg"]):
            missing.append(("主界面（搜索页）", ["L13补正重拍/00-搜索页.jpeg"]))
        print("=" * 70)
        print("补正版说明书 —— 缺图清单")
        print("=" * 70)
        if not missing:
            print("  全部图片就位，可以生成文档。")
        else:
            print(f"  缺 {len(missing)} 张：")
            for cap, cands in missing:
                print(f"    · {cap}")
                print(f"      需要之一：{' / '.join(cands)}")
        return 0

    out = build(missing)
    print("=" * 70)
    print(f"已生成：{out.relative_to(ROOT)}")
    print("=" * 70)
    if missing:
        print(f"  [注意] 有 {len(missing)} 张图缺失，文档中已留占位：")
        for cap, cands in missing:
            print(f"    · {cap}")
        print("  补齐图片后重新运行本脚本即可。")
    else:
        print("  全部图片已插入。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
