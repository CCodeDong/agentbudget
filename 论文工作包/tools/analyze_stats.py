#!/usr/bin/env python3
"""
Statistical analysis for agentbudget experiment runs.

What it does
  1. Success rate with Wilson 95% CI (per group).
  2. Paired comparison between two groups matched by task_id:
       - exact McNemar test (two-sided binomial on discordant pairs)
       - paired (cluster) bootstrap CI for the risk difference
       - Cohen's h effect size
  3. Holm–Bonferroni correction across a family of comparisons.

Usage
  python tools/analyze_stats.py --suite results_score_k --group top_k
  python tools/analyze_stats.py --runs experiments/.../runs.csv --group top_k --compare -50 3
  python tools/analyze_stats.py --suite results_pool5_fixed --group mode --json

Notes
  * "success" is parsed from the runs.csv column of the same name.
  * If a task_id appears more than once inside a group (e.g. multiple seeds),
    the group is collapsed to the task-level mean before the paired test,
    and the bootstrap resamples task clusters (not individual rows).
  * Pure stdlib; no pandas/scipy needed.
"""

import argparse
import csv
import json
import math
import random
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXP = ROOT / "experiments"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def wilson_ci(k, n, z=1.959963984540054):
    """Wilson score interval for a proportion."""
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    den = 1 + z * z / n
    center = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, center - half), min(1.0, center + half))


def mcnemar_exact(b, c):
    """Two-sided exact McNemar p-value from discordant counts (b, c).

    Under H0 the discordant pairs are Binomial(b+c, 0.5).
    """
    n = b + c
    if n == 0:
        return 1.0
    # two-sided exact p = sum of probabilities <= p(b) under Bin(n, .5)
    probs = [math.comb(n, i) * (0.5 ** n) for i in range(n + 1)]
    obs = probs[b]
    p = sum(p for p in probs if p <= obs + 1e-12)
    return min(1.0, p)


def cohens_h(p1, p2):
    """Cohen's h effect size for two proportions."""
    try:
        return 2 * (math.asin(math.sqrt(p1)) - math.asin(math.sqrt(p2)))
    except ValueError:
        return 0.0


def paired_bootstrap(task_vals_a, task_vals_b, n_boot=5000, seed=2026):
    """Cluster bootstrap CI for mean(a) - mean(b), resampling tasks."""
    keys = sorted(set(task_vals_a) | set(task_vals_b))
    if not keys:
        return (0.0, 0.0)
    rng = random.Random(seed)
    diffs = []
    n = len(keys)
    for _ in range(n_boot):
        idx = [keys[rng.randrange(n)] for _ in range(n)]
        a = sum(task_vals_a.get(k, 0.0) for k in idx) / n
        b = sum(task_vals_b.get(k, 0.0) for k in idx) / n
        diffs.append(a - b)
    diffs.sort()
    lo = diffs[int(0.025 * len(diffs))]
    hi = diffs[int(0.975 * len(diffs))]
    return (lo, hi)


def holm(pvals):
    """Holm–Bonferroni adjusted p-values (same order as input)."""
    m = len(pvals)
    order = sorted(range(m), key=lambda i: pvals[i])
    adj = [0.0] * m
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, (m - rank) * pvals[i])
        adj[i] = min(1.0, running)
    return adj


def load_runs(path: Path):
    rows = []
    with path.open(encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            s = (r.get("success") or "").strip().lower()
            r["_success"] = 1 if s in ("true", "1", "yes") else 0
            rows.append(r)
    return rows


def collapse_by_task(rows):
    """task_id -> mean success (float)."""
    acc = defaultdict(list)
    for r in rows:
        acc[r.get("task_id") or r.get("task") or "unknown"].append(r["_success"])
    return {k: sum(v) / len(v) for k, v in acc.items()}


def group_rows(rows, field):
    g = defaultdict(list)
    for r in rows:
        g[r.get(field, "")].append(r)
    return g


# ---------------------------------------------------------------------------
# analysis
# ---------------------------------------------------------------------------

def analyze(rows, fields, compare=None):
    if isinstance(fields, str):
        fields = [fields]
    key = lambda r: tuple(r.get(f) or "" for f in fields)

    groups = defaultdict(list)
    for r in rows:
        groups[key(r)].append(r)

    out = {"groups": [], "comparisons": [], "fields": fields}
    for k, rs in sorted(groups.items(), key=lambda kv: str(kv[0])):
        n = len(rs)
        succ = sum(x["_success"] for x in rs)
        lo, hi = wilson_ci(succ, n)
        out["groups"].append({
            "key": " / ".join(k) if len(k) > 1 else k[0],
            "n": n,
            "success": succ,
            "rate": succ / n if n else 0.0,
            "ci_lo": lo,
            "ci_hi": hi,
        })

    # pairwise comparisons
    labels = [g["key"] for g in out["groups"]]
    pairs = []
    if compare:
        pairs = [(compare[0], compare[1])]
    else:
        # compare first vs each other
        if len(labels) >= 2:
            pairs = [(labels[0], labels[i]) for i in range(1, len(labels))]

    by_label = {}
    for k, rs in groups.items():
        lbl = " / ".join(k) if len(k) > 1 else k[0]
        by_label[lbl] = rs

    for a, b in pairs:
        if a not in by_label or b not in by_label:
            print(f"  ⚠️ 组不存在: {a!r} / {b!r}")
            continue
        av = collapse_by_task(by_label[a])
        bv = collapse_by_task(by_label[b])
        common = sorted(set(av) & set(bv))
        if not common:
            continue
        # discordant pairs on the collapsed (task-level) outcome
        b_cnt = sum(1 for k in common if av[k] > 0.5 and bv[k] <= 0.5)
        c_cnt = sum(1 for k in common if av[k] <= 0.5 and bv[k] > 0.5)
        p = mcnemar_exact(b_cnt, c_cnt)
        lo, hi = paired_bootstrap(av, bv)
        out["comparisons"].append({
            "a": a, "b": b, "tasks": len(common),
            "discordant_a_only": b_cnt, "discordant_b_only": c_cnt,
            "mcnemar_p": p,
            "risk_diff": sum(av[k] for k in common) / len(common)
                         - sum(bv[k] for k in common) / len(common),
            "ci_lo": lo, "ci_hi": hi,
            "cohens_h": cohens_h(
                sum(av[k] for k in common) / len(common),
                sum(bv[k] for k in common) / len(common)),
        })

    if len(out["comparisons"]) > 1:
        ps = [c["mcnemar_p"] for c in out["comparisons"]]
        adj = holm(ps)
        for c, p_adj in zip(out["comparisons"], adj):
            c["mcnemar_p_holm"] = p_adj
    return out


def print_table(res):
    print(f"  group by: {', '.join(res['fields'])}")
    print(f"  {'group':<34} {'n':>6} {'success':>10} {'rate':>8}  95% CI")
    for g in res["groups"]:
        print(f"  {g['key']:<34} {g['n']:>6} {g['success']:>4}/{g['n']:<5} "
              f"{g['rate']:>8.3f}  [{g['ci_lo']:.3f}, {g['ci_hi']:.3f}]")
    for c in res["comparisons"]:
        print(f"  paired {c['a']} vs {c['b']}: n={c['tasks']}")
        print(f"    discordant a-only={c['discordant_a_only']} b-only={c['discordant_b_only']} "
              f"McNemar p={c['mcnemar_p']:.4g}")
        print(f"    risk diff={c['risk_diff']:+.3f} "
              f"[{c['ci_lo']:+.3f}, {c['ci_hi']:+.3f}]  Cohen h={c['cohens_h']:+.3f}")
        if "mcnemar_p_holm" in c:
            print(f"    Holm-adjusted p={c['mcnemar_p_holm']:.4g}")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--suite", help="suite dir name under experiments/")
    src.add_argument("--runs", help="path to a runs.csv")
    ap.add_argument("--group", default="mode",
                    help="comma-separated field(s) to group by (default: mode)")
    ap.add_argument("--compare", nargs=2, metavar=("A", "B"),
                    help="explicit pair of group keys to compare")
    ap.add_argument("--filter", action="append", default=[], metavar="FIELD=VALUE",
                    help="keep only rows where FIELD == VALUE (repeatable)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    path = EXP / args.suite / "runs.csv" if args.suite else Path(args.runs)
    if not path.exists():
        print(f"  ❌ runs.csv 不存在: {path}")
        return 1
    rows = load_runs(path)
    for flt in args.filter:
        if "=" not in flt:
            print(f"  ❌ --filter 需要 FIELD=VALUE 形式: {flt}")
            return 1
        fld, val = flt.split("=", 1)
        rows = [r for r in rows if (r.get(fld) or "") == val]
    if not rows:
        print("  ❌ 过滤后没有行")
        return 1
    fields = [f.strip() for f in args.group.split(",") if f.strip()]
    res = analyze(rows, fields, args.compare)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"  runs: {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}  ({len(rows)} rows)")
        print_table(res)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
