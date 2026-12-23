#!/usr/bin/env python3
"""
semantic_check.py —— 论文 / 数据 / 图表 / 引用 / 任务集 的一致性自检。

检查什么
  1. experiments/MANIFEST.json 声明的套件数、运行数，与磁盘上 runs.csv 的实际行数是否一致。
  2. 论文里是否还残留已被修正的旧数字（3,960 / 11 个套件 / 151,990 / 29 个单元测试 …）。
  3. 论文的正确数字是否出现（153,990 / 151,890 / 26 个套件 / 94 个 @Test）。
  4. 论文附录 D 引用的 9 张图是否都存在（paper/figures、figures_v2、figures_en）。
  5. 图 6（87 B）与图 9（−71.0%）的图内数字是否与正文一致。
  6. 参考文献 02-参考文献.md 的 A 类条数、含「待补」条数，是否和附录 D 的状态句一致。
  7. tasks/ 的三个 JSON 条数是否与 README 对齐。
  8. coverage/coverage.json 是否存在（覆盖率重测产物）。

用法
  python tools/semantic_check.py
  python tools/semantic_check.py --json
"""

import argparse
import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXP = ROOT / "experiments"
PAPER = ROOT / "paper" / "01-论文初稿.md"
REFS = ROOT / "paper" / "02-参考文献.md"

RESULTS = []


def add(name, ok, detail=""):
    RESULTS.append({"name": name, "ok": bool(ok), "detail": detail})


def read(p: Path):
    return p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""


def check_manifest():
    m = json.loads((EXP / "MANIFEST.json").read_text(encoding="utf-8"))
    suites = m["suites"]
    total = sum(s["runs"] for s in suites)
    add("manifest.suites", len(suites) == 26, f"{len(suites)} suites")
    add("manifest.total_runs", total == 153990 and m.get("total_runs") == 153990,
        f"sum={total} total_runs={m.get('total_runs')}")

    bad = []
    for s in suites:
        f = EXP / s["out"] / "runs.csv"
        if not f.exists():
            bad.append(f"{s['out']}: missing runs.csv")
            continue
        with f.open(encoding="utf-8", newline="") as fh:
            rd = csv.DictReader(fh)
            rows = list(rd)
            n = len(rows)
            # 会话套件：MANIFEST 的 runs 只数 carry 臂，reset 基线是额外的行
            # （MANIFEST 的 why 字段里写明：reset baseline adds 420 / 120 model runs）
            if s["out"].startswith("results_session") and "arm" in (rd.fieldnames or []):
                n = sum(1 for r in rows if (r.get("arm") or "") == "carry")
        if n != s["runs"]:
            bad.append(f"{s['out']}: disk {n} != manifest {s['runs']}")
    add("manifest.runs_rows", not bad, "; ".join(bad[:5]) or "all match")

    ext = [s for s in suites if s.get("external")]
    add("manifest.external", len(ext) == 11,
        f"{len(ext)} external, {sum(s['runs'] for s in ext)} runs")
    return m


def check_paper_numbers(paper):
    stale = {
        "3,960": False,
        "11 个套件": False,
        "151,990": False,
        "29 个单元测试": False,
        "docs/00`–`docs/15": False,
    }
    for k in stale:
        if k in paper:
            add(f"paper.stale[{k}]", False, "still present")
        else:
            add(f"paper.stale_absent[{k}]", True, "")
    want = ["153,990", "151,890", "26 个套件", "94 个 `@Test`"]
    for w in want:
        add(f"paper.has[{w}]", w in paper, "")
    add("paper.section6_10", "### 6.10" in paper, "")
    add("paper.appendixE", "附录 E" in paper, "")


def check_figures(paper):
    needed = [
        "fig1_pareto_k", "fig2_pool_size", "fig3_message_form", "fig4_routing",
        "fig5_retrieval_fix", "fig6_a2a_envelope", "fig7_summary_budget",
        "fig8_adaptive_k", "fig9_score_driven_k",
    ]
    miss = []
    for d in ("paper/figures", "figures_v2", "figures_en"):
        for n in needed:
            for ext in ("png", "pdf"):
                if not (ROOT / d / f"{n}.{ext}").exists():
                    miss.append(f"{d}/{n}.{ext}")
    add("figures.exist", not miss, "; ".join(miss[:6]) or "9 figures x png+pdf in 3 dirs")

    # fig9 的标注与正文
    add("fig9.text_-71.0", "−71.0%" in paper or "-71.0%" in paper, "")
    add("fig9.script_-71.0",
        "-71.0% vs 全量注入" in read(ROOT / "tools" / "make_figures.py"), "")
    # fig6 的信封
    add("fig6.text_87B", "87 B" in paper, "")
    add("fig6.script_fixed",
        "esc_v = len(enc(v)) - 2" in read(ROOT / "tools" / "make_figures.py"), "")


def check_refs(paper):
    t = read(REFS)
    parts = re.split(r"(?=^### \[A\d+\])", t, flags=re.M)[1:]
    add("refs.A_count", len(parts) == 18, f"{len(parts)} A entries")
    pending = [re.match(r"### (\[A\d+\])", e).group(1) for e in parts if "待补" in e]
    add("refs.pending_11", len(pending) == 11, f"{len(pending)}: {', '.join(pending)}")
    # 附录 D 状态句是否对得上（7 完整 / 11 有缺项）
    ok = ("7 条元数据完整" in paper and "11 条仍有缺项或来源不足" in paper)
    add("refs.appendixD_matches", ok, "appendix D states 7 complete / 11 pending")


def check_tasks():
    base = ROOT / "tasks"
    if not base.exists():
        add("tasks.dir", False, "tasks/ missing")
        return
    for name, want in (("taskbank_v1.json", 100), ("hard_set_v1.json", 32),
                       ("zh_set_v1.json", 30)):
        p = base / name
        if not p.exists():
            add(f"tasks.{name}", False, "missing")
            continue
        j = json.loads(p.read_text(encoding="utf-8"))
        add(f"tasks.{name}", j.get("count") == want and len(j.get("tasks", [])) == want,
            f"count={j.get('count')} len={len(j.get('tasks', []))}")


def check_coverage():
    cj = ROOT / "coverage" / "coverage.json"
    add("coverage.exists", cj.exists(), cj.name if cj.exists() else "missing")
    idx = ROOT / "coverage" / "index.html"
    add("coverage.index", idx.exists(), "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    paper = read(PAPER)
    check_manifest()
    check_paper_numbers(paper)
    check_figures(paper)
    check_refs(paper)
    check_tasks()
    check_coverage()

    if args.json:
        print(json.dumps(RESULTS, ensure_ascii=False, indent=2))
    else:
        n_ok = sum(1 for r in RESULTS if r["ok"])
        print(f"  semantic check: {n_ok}/{len(RESULTS)} passed\n")
        for r in RESULTS:
            mark = "✅" if r["ok"] else "❌"
            print(f"  {mark} {r['name']:<36} {r['detail']}")
        if n_ok != len(RESULTS):
            print("\n  ⚠️ 有未通过项")
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
