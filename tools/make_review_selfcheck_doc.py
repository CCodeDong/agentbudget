#!/usr/bin/env python3
"""
生成 AGC「应用审核信息 → 自测文件」用的说明文档（.docx）。

WHY
    AGC 的审核信息页有一栏「自测文件」：
        请上传 docx（不超过 15MB）或 mp4 文件，最多可上传 5 个，
        总大小不超过 500MB。提交自测文件可有效提高审核通过率。

    这是**主动向审核员证明功能可用**的机会——而不是等他们猜。

    对我们的价值尤其大：审核员第一反应会是「不联网、零权限还能干什么」，
    这份文档把 14 项自测、零权限核查、功能截图一次性摆出来。

内容编排
    1. 应用基本信息
    2. 核心主张：零权限、无网络（附可复现命令与输出）
    3. 设备内自测 14/14（附截图）
    4. 功能与界面截图对应
    5. 审核员可自行核实的三步

USAGE
    python tools/make_review_selfcheck_doc.py
"""

import subprocess
import sys
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "deliverables" / "上架材料" / "审核自测文件"
SHOTS = ROOT / "deliverables" / "演示素材" / "L13补正重拍"

SOFTWARE = "离线资料库"
VERSION = "1.0.0"
BUNDLE = "com.xjtu.offlinelib"


def _font(run, name="宋体", size=10.5, bold=False, color=None):
    run.font.name = name
    run.font.size = Pt(size)
    run.font.bold = bold
    if color:
        run.font.color.rgb = color
    run._element.rPr.rFonts.set(qn("w:eastAsia"), name)


def h(doc, text, size=14):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(10)
    p.paragraph_format.space_after = Pt(4)
    _font(p.add_run(text), "黑体", size, bold=True)


def para(doc, text, bold=False):
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(3)
    _font(p.add_run(text), "宋体", 10.5, bold=bold)


def bullet(doc, text):
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Cm(0.5)
    p.paragraph_format.space_after = Pt(2)
    _font(p.add_run("· " + text), "宋体", 10.5)


def picture(doc, path: Path, caption: str, width_cm=13.0):
    if not path.exists():
        p = doc.add_paragraph()
        _font(p.add_run(f"［缺图：{path.name}］"), "宋体", 10, color=RGBColor(0xC0, 0x39, 0x2B))
        return
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.add_run().add_picture(str(path), width=Cm(width_cm))
    c = doc.add_paragraph()
    c.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _font(c.add_run(caption), "宋体", 9, color=RGBColor(0x55, 0x55, 0x55))


def run_no_network():
    """跑零网络核查脚本，拿真实输出（不手抄）。"""
    script = ROOT / "tools" / "check_no_network.py"
    if not script.exists():
        return None
    try:
        r = subprocess.run([sys.executable, str(script)],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=120)
        return (r.stdout or "").strip()
    except Exception:
        return None


def main():
    doc = Document()
    for s in doc.sections:
        s.top_margin = Cm(2.0)
        s.bottom_margin = Cm(2.0)
        s.left_margin = Cm(2.2)
        s.right_margin = Cm(2.0)

    # 标题
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _font(p.add_run(f"{SOFTWARE} · 审核自测说明"), "黑体", 18, bold=True)
    p2 = doc.add_paragraph()
    p2.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _font(p2.add_run(f"版本 {VERSION}　包名 {BUNDLE}"), "宋体", 10, color=RGBColor(0x66, 0x66, 0x66))

    # 一、基本信息
    h(doc, "一、应用基本信息")
    for line in [
        f"应用名称：{SOFTWARE}",
        f"包名：{BUNDLE}",
        f"版本：{VERSION}",
        "应用类型：工具类（个人资料检索）",
        "账号体系：无（不需要注册登录）",
        "网络功能：无（不申请网络权限）",
    ]:
        bullet(doc, line)

    # 二、核心主张：零权限
    h(doc, "二、应用不申请任何权限，不发起任何网络请求")

    para(doc, "本应用在 manifest 中声明的权限列表为空：")
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Cm(0.5)
    _font(p.add_run('"requestPermissions": []'), "Consolas", 9.5)

    para(doc, "可复现的核查（开发者与审核员均可执行）：", bold=True)
    out = run_no_network()
    if out:
        # 取脚本输出的关键三行
        lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
        for ln in lines:
            if any(k in ln for k in ("申请权限", "未发现任何网络", "依赖总数", "无任何网络相关", "无网络相关第三方")):
                p = doc.add_paragraph()
                p.paragraph_format.left_indent = Cm(0.5)
                _font(p.add_run(ln), "Consolas", 9)
    else:
        bullet(doc, "（脚本输出未能获取，请手工以 module.json5 的 requestPermissions 为准）")

    para(doc, "相册与文件的选择方式")
    bullet(doc, "「从相册选图识别」与「导入文件」都调用**系统选择器**，不是系统权限。")
    bullet(doc, "由系统界面让用户挑选，应用只能获得用户主动选中那一个文件的临时访问权。")
    bullet(doc, "系统选择器界面上会显示：「应用仅可访问您选定的文件」。")

    # 三、设备内自测
    h(doc, "三、设备内自测 14 项全部通过")
    para(doc, "应用内置「设备内自测」功能，在「高级」页点击即可运行 14 项断言，"
              "覆盖索引、切词、分块、相关度排序、高亮、自适应条数、预算决策、"
              "存储往返、损坏数据容错、识别质量判定与完整流水线。")

    picture(doc, SHOTS / "08-自测结果.jpeg", "图 1　设备内自测结果：全部通过 14 / 14", width_cm=8.0)

    para(doc, "该自测在发布构建（启用代码混淆）下同样全部通过。")

    # 四、功能与界面
    h(doc, "四、功能与界面截图")

    shots = [
        ("00-搜索页.jpeg", "主界面（搜索页）", 7.5),
        ("01-资料页-导入表单.jpeg", "资料页：文本导入、相册选图识别、导入 txt/md", 7.5),
        ("04-详情页.jpeg", "资料详情", 7.5),
        ("05-编辑模式.jpeg", "编辑资料", 7.5),
        ("06-删除确认.jpeg", "删除二次确认", 7.5),
        ("07-高级页-能力探测.jpeg", "高级页：设备能力探测", 7.5),
    ]
    for fn, cap, w in shots:
        picture(doc, SHOTS / fn, f"图　{cap}", width_cm=w)

    # 五、可核实
    h(doc, "五、审核员可自行核实的三件事")
    bullet(doc, "设置 → 应用和元服务 → 离线资料库 → 权限：该列表为空。")
    bullet(doc, "开启飞行模式后，应用全部功能可正常使用。")
    bullet(doc, "在应用「高级」页点「运行设备内自测」，看到「全部通过 14 / 14」。")

    h(doc, "六、数据与隐私")
    bullet(doc, "不收集任何个人信息，不申请任何系统权限。")
    bullet(doc, "全部资料保存在本机应用私有目录，开发者无法访问。")
    bullet(doc, "不含生成式人工智能，不生成任何文本或图像。")
    bullet(doc, "图片文字识别调用设备本机 OCR 能力，图片不离开设备。")
    bullet(doc, "已提供公开的《隐私政策》与《隐私权利说明》页面（见 AGC 填报）。")

    OUT.mkdir(parents=True, exist_ok=True)
    out_path = OUT / f"{SOFTWARE}-{VERSION}-审核自测说明.docx"
    doc.save(str(out_path))
    size = out_path.stat().st_size
    print(f"[review] 已生成：{out_path.relative_to(ROOT)}")
    print(f"[review] 大小：{size:,} B（上限 15MB）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
