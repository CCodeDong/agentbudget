#!/usr/bin/env python3
"""Aggregate the alpha-selection grid produced by `experiment.py`.

The harness already writes one `runs.csv` per (taskset, variant) directory and
one `summary.json` per selector. This script adds the cross-selector view the
calibration question needs:

  * gold-tool recall, mean k_used and mean engine tool tokens per selector;
  * a per-task flip matrix against alpha=50 (the historical default);
  * a per-kind table for the hard set (nosig / weak / ambig), because an
    aggregate tie can hide opposite movements inside the three failure modes.

It reads only; it never re-runs the engine. Directories are expected to be
named `<variant>_<taskset>` where variant is `lex`, `rrf`, `lowsignal` or
`rrf_lowsignal` (the comma-separated policy spelling with `_` for the path).

    python experiments/alpha_report.py \
        --root experiments/results_alpha/decision \
        --out  experiments/results_alpha/alpha_eval.csv
"""

import argparse
import csv
import json
import statistics
from pathlib import Path

HERE = Path(__file__).resolve().parent
TASKSETS = ("hard", "para", "zh", "en")


def _bool(v):
    return str(v).strip().lower() in ("true", "1", "yes")


def _int_or_none(v):
    if v is None or str(v).strip() == "":
        return None
    try:
        return int(float(v))
    except ValueError:
        return None


def _k_used(row):
    """Actual number of schemas, preferring the record over the reason string."""
    k = _int_or_none(row.get("k_used"))
    if k is not None:
        return k
    strat = (row.get("tool_strategy") or "")
    if strat.startswith("two-stage-top"):
        tail = strat[len("two-stage-top"):]
        if tail.isdigit():
            return int(tail)
    return 0


def _split_name(path):
    """`rrf_lowsignal_hard` -> ("rrf,lowsignal", "hard")."""
    name = path.name
    for ts in TASKSETS:
        suffix = "_" + ts
        if name.endswith(suffix):
            return name[: -len(suffix)].replace("_", ","), ts
    return name.replace("_", ","), ""


def _load(path):
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _selector(row):
    v = _int_or_none(row.get("top_k"))
    return 0 if v is None else v


def _summarise(dir_path, rows):
    variant, taskset = _split_name(dir_path)
    groups = {}
    for r in rows:
        groups.setdefault(_selector(r), []).append(r)
    out = []
    for selector, rs in sorted(groups.items()):
        n = len(rs)
        out.append({
            "taskset": taskset,
            "variant": variant,
            "selector": selector,
            "n": n,
            "gold": sum(1 for r in rs if _bool(r.get("gold_in_selected"))),
            "rate": round(sum(1 for r in rs if _bool(r.get("gold_in_selected"))) / n, 4)
            if n else 0.0,
            "success": round(sum(1 for r in rs if _bool(r.get("success"))) / n, 4)
            if n else 0.0,
            "mean_k": round(statistics.mean(_k_used(r) for r in rs), 3) if n else 0.0,
            "mean_tool_tokens": round(statistics.mean(
                _int_or_none(r.get("engine_tool_tokens")) or 0 for r in rs), 1)
            if n else 0.0,
        })
    return variant, taskset, out, groups


def _flips(dir_path, rows):
    """Per-task changes against the alpha=50 row, within one directory."""
    by_selector = {}
    for r in rows:
        by_selector.setdefault(_selector(r), {})[r["task_id"]] = r
    base = by_selector.get(-50)
    if not base:
        return []
    out = []
    for selector, rs in sorted(by_selector.items()):
        if selector == -50:
            continue
        for task_id, cur in sorted(rs.items()):
            ref = base.get(task_id)
            if ref is None:
                continue
            g0, g1 = _bool(ref.get("gold_in_selected")), _bool(cur.get("gold_in_selected"))
            s0, s1 = _bool(ref.get("success")), _bool(cur.get("success"))
            if g0 != g1 or s0 != s1:
                out.append({
                    "taskset": _split_name(dir_path)[1],
                    "variant": _split_name(dir_path)[0],
                    "selector": selector,
                    "task_id": task_id,
                    "kind": cur.get("task_kind") or ref.get("task_kind") or "",
                    "gold_50": g0, "gold_now": g1,
                    "success_50": s0, "success_now": s1,
                })
    return out


def _per_kind(dir_path, rows):
    variant, taskset = _split_name(dir_path)
    groups = {}
    for r in rows:
        kind = r.get("task_kind") or "all"
        groups.setdefault(_selector(r), {}).setdefault(kind, []).append(r)
    out = []
    for selector, kinds in sorted(groups.items()):
        for kind, rs in sorted(kinds.items()):
            n = len(rs)
            out.append({
                "taskset": taskset, "variant": variant, "selector": selector,
                "kind": kind, "n": n,
                "gold": sum(1 for r in rs if _bool(r.get("gold_in_selected"))),
                "success": sum(1 for r in rs if _bool(r.get("success"))),
                "mean_k": round(statistics.mean(_k_used(r) for r in rs), 3) if n else 0.0,
            })
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(HERE / "results_alpha" / "decision"),
                    help="directory containing <variant>_<taskset>/runs.csv")
    ap.add_argument("--out", default=str(HERE / "results_alpha" / "alpha_eval.csv"))
    args = ap.parse_args()

    root = Path(args.root)
    if not root.exists():
        raise SystemExit(f"no such root: {root}")

    eval_rows, flip_rows, kind_rows = [], [], []
    for runs in sorted(root.glob("*/runs.csv")):
        rows = _load(runs)
        variant, taskset, summary, _ = _summarise(runs.parent, rows)
        eval_rows.extend(summary)
        flip_rows.extend(_flips(runs.parent, rows))
        kind_rows.extend(_per_kind(runs.parent, rows))

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=[
            "taskset", "variant", "selector", "n", "gold", "rate",
            "success", "mean_k", "mean_tool_tokens"], extrasaction="ignore")
        w.writeheader()
        w.writerows(eval_rows)

    flip_path = out.with_name(out.stem + "_flips.csv")
    with flip_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=[
            "taskset", "variant", "selector", "task_id", "kind",
            "gold_50", "gold_now", "success_50", "success_now"])
        w.writeheader()
        w.writerows(flip_rows)

    kind_path = out.with_name(out.stem + "_per_kind.csv")
    with kind_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=[
            "taskset", "variant", "selector", "kind", "n", "gold",
            "success", "mean_k"])
        w.writeheader()
        w.writerows(kind_rows)

    print(f"[alpha] {len(eval_rows)} cells -> {out}")
    print(f"[alpha] {len(flip_rows)} flips -> {flip_path}")
    print(f"[alpha] {len(kind_rows)} per-kind rows -> {kind_path}")
    # A compact console table so a run can be checked without opening the CSV.
    for r in eval_rows:
        print(f"{r['taskset']:<8} {r['variant']:<14} sel={r['selector']:>4} "
              f"gold={r['gold']:>2}/{r['n']:<2} k={r['mean_k']:<5} "
              f"tok={r['mean_tool_tokens']:>6} succ={r['success']:<5}")


if __name__ == "__main__":
    main()
