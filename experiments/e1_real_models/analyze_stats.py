#!/usr/bin/env python3
"""Statistics for the E1 real-model experiment.

Reads `experiments/e1_real_models/runs/*/runs.csv`, pairs the `-50` and fixed
`k=3` arms on (model, util, split, taskset, task_id, seed), and writes:

  summary/descriptive.csv  success rate + Wilson 95% CI per condition
  summary/mcnemar.csv       paired McNemar (exact), bootstrap CI, Cohen's h,
                            Holm-corrected p across the main family
  summary/README.md         the same tables in Markdown

The plan (analysis_plan.md) was written before the data were collected.
"""
import argparse
import csv
import glob
import math
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from scipy.stats import binomtest

HERE = Path(__file__).resolve().parent


def wilson(k, n, z=1.96):
    if n == 0:
        return 0.0, 0.0
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return max(0.0, centre - half), min(1.0, centre + half)


def is_true(v):
    return str(v).strip().lower() in ("true", "1", "yes")


def error_class(r):
    if (r.get("error") or "").strip():
        return "request failed"
    d = (r.get("detail") or "").strip()
    if d.startswith("wrong tool"):
        return "wrong tool"
    if d.startswith("missing args"):
        return "missing args"
    if d == "no tool call":
        return "no tool call"
    if d == "arguments not valid json":
        return "arguments not valid json"
    if d == "ok":
        return "ok"
    return d or "other"


def cohen_h(p1, p2):
    return 2 * math.asin(math.sqrt(p1)) - 2 * math.asin(math.sqrt(p2))


def load(root):
    rows = []
    for path in sorted(glob.glob(str(root / "runs" / "*" / "runs.csv"))):
        with open(path, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                r["model"] = (r.get("model_name") or "").split(":")[0]
                r["seed"] = str(r.get("seed") or "")
                r["split"] = r.get("split") or "unknown"
                r["taskset"] = r.get("taskset") or "unknown"
                r["success_b"] = is_true(r.get("success"))
                r["gold_b"] = is_true(r.get("gold_in_selected"))
                rows.append(r)
    return rows


def descriptive(rows):
    groups = defaultdict(list)
    for r in rows:
        key = (r["model"], r["split"], r["taskset"], r["budget_util"],
               r["top_k"])
        groups[key].append(r)
    out = []
    for key, rs in sorted(groups.items()):
        n = len(rs)
        k = sum(1 for r in rs if r["success_b"])
        lo, hi = wilson(k, n)
        errs = Counter(error_class(r) for r in rs)
        ptoks = [float(r.get("prompt_tokens") or 0) for r in rs]
        ks = [float(r.get("k_used") or 0) for r in rs]
        out.append({
            "model": key[0], "split": key[1], "taskset": key[2],
            "budget_util": key[3], "top_k": key[4], "n": n,
            "success_n": k, "success_rate": round(k / n, 4) if n else 0.0,
            "wilson_low": round(lo, 4), "wilson_high": round(hi, 4),
            "gold_rate": round(sum(1 for r in rs if r["gold_b"]) / n, 4) if n else 0.0,
            "mean_prompt_tokens": round(sum(ptoks) / n, 1) if n else 0.0,
            "mean_k_used": round(sum(ks) / n, 2) if n else 0.0,
            "wrong_tool": errs.get("wrong tool", 0),
            "missing_args": errs.get("missing args", 0),
            "no_tool_call": errs.get("no tool call", 0),
            "bad_json": errs.get("arguments not valid json", 0),
            "request_failed": errs.get("request failed", 0),
        })
    return out


def compare(rows, rng, n_boot=10000):
    """Paired -50 vs k=3 within each (model, split, taskset, util)."""
    # pair key -> {top_k: row}
    cells = defaultdict(dict)
    for r in rows:
        key = (r["model"], r["split"], r["taskset"], r["budget_util"],
               r["task_id"], r["seed"])
        cells[key][r["top_k"]] = r
    groups = defaultdict(list)
    for key, arms in cells.items():
        if "-50" in arms and "3" in arms:
            groups[key[:4]].append((arms["-50"], arms["3"]))
    out = []
    for gkey, pairs in sorted(groups.items()):
        model, split, taskset, util = gkey
        n = len(pairs)
        s50 = [1 if a["success_b"] else 0 for a, b in pairs]
        s3 = [1 if b["success_b"] else 0 for a, b in pairs]
        p50, p3 = sum(s50) / n, sum(s3) / n
        b = sum(1 for x, y in zip(s50, s3) if x == 1 and y == 0)
        c = sum(1 for x, y in zip(s50, s3) if x == 0 and y == 1)
        if b + c == 0:
            pval = 1.0
        else:
            pval = binomtest(min(b, c), b + c, 0.5, alternative="two-sided").pvalue
        # paired bootstrap over tasks (keep all seeds of a resampled task)
        by_task = defaultdict(list)
        for (a, b_row), key in zip(pairs, [None] * n):
            by_task[a["task_id"]].append((1 if a["success_b"] else 0,
                                          1 if b_row["success_b"] else 0))
        tasks = sorted(by_task)
        diffs = []
        for _ in range(n_boot):
            pick = rng.integers(0, len(tasks), len(tasks))
            xs, ys = [], []
            for i in pick:
                for x, y in by_task[tasks[i]]:
                    xs.append(x)
                    ys.append(y)
            diffs.append(np.mean(xs) - np.mean(ys))
        lo, hi = np.percentile(diffs, [2.5, 97.5])
        out.append({
            "model": model, "split": split, "taskset": taskset,
            "budget_util": util, "n_pairs": n,
            "success_50": round(p50, 4), "success_3": round(p3, 4),
            "diff_50_minus_3": round(p50 - p3, 4),
            "boot_low": round(float(lo), 4), "boot_high": round(float(hi), 4),
            "b_50_win": b, "c_3_win": c,
            "mcnemar_p": round(float(pval), 6),
            "cohen_h": round(cohen_h(p50, p3), 4),
        })
    # Holm across the main family: model x split(dev/test) x util, taskset="all"
    # We report every taskset but correct only the pre-registered main family.
    return out


def holm(rows):
    """Holm-correct within each (model, split, util) family over tasksets?"""
    # Pre-registered main family = one comparison per (model, split, util) on
    # the pooled taskset; the per-taskset rows are secondary and uncorrected.
    # We compute pooled rows separately in `pooled_compare`.
    return rows


def pooled_compare(rows, rng, n_boot=10000):
    pooled = []
    for r in rows:
        q = dict(r)
        q["taskset"] = "all"
        pooled.append(q)
    return compare(pooled, rng, n_boot)


def write_csv(path, rows):
    if not rows:
        return
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def md_table(rows, cols):
    lines = ["| " + " | ".join(cols) + " |",
             "|" + "|".join(["---"] * len(cols)) + "|"]
    for r in rows:
        lines.append("| " + " | ".join(str(r.get(c, "")) for c in cols) + " |")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs-root", default=str(HERE))
    ap.add_argument("--out", default=str(HERE / "summary"))
    args = ap.parse_args()
    root = Path(args.runs_root)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    rows = load(root)
    if not rows:
        raise SystemExit(f"no runs found under {root / 'runs'}")
    desc = descriptive(rows)
    write_csv(out / "descriptive.csv", desc)

    rng = np.random.default_rng(20261223)
    per_ts = compare(rows, rng)
    pooled = pooled_compare(rows, rng)
    # Holm on the pre-registered family: model x split x util (pooled taskset)
    fam = [r for r in pooled if r["split"] in ("dev", "test")]
    order = sorted(range(len(fam)), key=lambda i: fam[i]["mcnemar_p"])
    m = len(order)
    running = 0.0
    for rank, i in enumerate(order):
        adj = min(1.0, fam[i]["mcnemar_p"] * (m - rank))
        running = max(running, adj)
        fam[i]["holm_p"] = round(running, 6)
    write_csv(out / "mcnemar.csv", per_ts)
    write_csv(out / "mcnemar_pooled.csv", pooled)

    lines = ["# E1 summary（由 analyze_stats.py 生成）", "",
             "主指标：success；CI = Wilson 95%；配对 = 同 (model, util, split, taskset, task, seed) 的 -50 vs k=3。", "",
             "## 主比较（合并 taskset，Holm 校正）", ""]
    lines.append(md_table(fam, ["model", "split", "budget_util", "n_pairs",
                                "success_50", "success_3", "diff_50_minus_3",
                                "boot_low", "boot_high", "mcnemar_p", "holm_p",
                                "cohen_h"]))
    lines += ["", "## 按任务集（次要分析，不校正）", ""]
    lines.append(md_table(per_ts, ["model", "split", "taskset", "budget_util",
                                   "n_pairs", "success_50", "success_3",
                                   "diff_50_minus_3", "boot_low", "boot_high",
                                   "mcnemar_p", "cohen_h"]))
    lines += ["", "## 各条件成功率 + Wilson CI", ""]
    lines.append(md_table(desc, ["model", "split", "taskset", "budget_util",
                                 "top_k", "n", "success_n", "success_rate",
                                 "wilson_low", "wilson_high", "gold_rate",
                                 "mean_prompt_tokens", "wrong_tool",
                                 "missing_args", "no_tool_call", "request_failed"]))
    (out / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[stats] {len(rows)} rows -> {out}")


if __name__ == "__main__":
    main()
