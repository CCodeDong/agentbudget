#!/usr/bin/env python3
"""Error-propagation experiment: how much signal error flips a decision?

The scheduler consumes four *estimates*:

    score   lexical relevance of each tool (drives the adaptive k)
    token   token cost of a context (drives the eager gate and budget-driven k)
    rtt     round-trip time (drives cloud vs edge vs on-device placement)
    util    fraction of the token budget already spent (drives all three
            dimensions)

Each is a measurement, and every measurement carries error. This script asks a
single question per signal: at +/- pct percent error, what fraction of
scheduling decisions change? A decision is the tuple

    (route, msg_form, tool_strategy, sorted(selected tools))

and a flip is any difference in that tuple. The result is a dose-response
curve, not a success rate: with a deterministic mock model the single-step
success rate is essentially `gold in selected`, so the decision-level quantity
is strictly more informative and free of endpoint noise.

Design decisions that matter for reading the numbers:

  * The baseline is recomputed in the same process with the same binary. No
    historical suite is reused, because the pool, policy and binary all differ.
  * score/token error is injected inside the Cangjie artifact (`noise` and
    `tnoise` verbs), because those are the artifact's own estimators. rtt/util
    error is applied by this driver, because those are external observations.
  * `pct` is not part of the hash key, so 10/25/50% reuse the same draws and the
    levels form a nested dose-response rather than three independent runs.
  * The error is zero-mean and integer-stochastic-rounded: retrieval scores are
    single-digit integers, and a rounded product would erase a +/-10% error.
  * rtt baselines sit at 380 and 420 ms, on either side of the 400 ms viability
    threshold. At exactly 400 the flip rate would be 50% at every level and the
    curve would carry no information.

Usage:

    python experiments/noise_experiment.py \
        --signals score,token,rtt,util --pcts 10,25,50 --seeds 20 \
        --out experiments/results_noise

Self-checks run by default and abort with a non-zero exit code if a channel
invariant is violated (see `self_check`).
"""

import argparse
import csv
import hashlib
import json
import math
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKSPACE = HERE.parent
DEFAULT_ENGINE = WORKSPACE / "projects" / "agentbudget4cj" / "bin" / "agentbudget4cj.exe"

sys.path.insert(0, str(HERE))
import experiment as ex  # noqa: E402  (path set above)

NOISE_MOD = 2 ** 31

# net label -> (tier, rtt_ms, metered, lan)
#
# The cellular profiles straddle the 400 ms cloud-viability threshold on
# purpose. wifi and weak are controls: their viability does not depend on rtt,
# so a correct implementation must show zero route flips there.
NOISE_NETS = {
    "wifi": ("wifi", 20, False, True),
    "weak_lan": ("weak", 1500, True, True),
    "cellular380_lan": ("cellular", 380, True, True),
    "cellular420_lan": ("cellular", 420, True, True),
}

# Per-signal cell design. Each grid deliberately places cells on the decision
# thresholds; a uniform grid spends most runs in dead zones where no error can
# change anything, which flattens the curve for the wrong reason.
GRIDS = {
    # util=0.25 is an eager-path control: score error cannot matter there.
    "score": {"ks": [-50, 0, 3], "nets": ["wifi", "cellular380_lan"],
              "utils": [0.25, 0.55, 0.85]},
    # 0.30/0.40/0.48 are where a 50/25/10% over-estimate starts closing the
    # eager gate (3*estimate vs remaining tokens at cap=8000).
    "token": {"ks": [-50, 0, 3], "nets": ["wifi"],
              "utils": [0.25, 0.30, 0.40, 0.48, 0.55, 0.85, 0.90]},
    "rtt": {"ks": [-50], "nets": ["wifi", "weak_lan", "cellular380_lan",
                                  "cellular420_lan"], "utils": [0.55, 0.75]},
    # Paired bases straddle the 0.3 / 0.5 / 0.6 / 0.8 thresholds.
    "util": {"ks": [-50, 0], "nets": ["wifi", "cellular380_lan"],
             "utils": [0.28, 0.32, 0.48, 0.52, 0.58, 0.62, 0.78, 0.82]},
}

RUN_FIELDS = [
    "signal", "pct", "seed", "mode", "top_k", "net", "util", "task_id",
    "difficulty", "tier", "rtt_ms", "tokens_spent", "eligible_cloud",
    "base_route", "route", "base_msg_form", "msg_form",
    "base_tool_strategy", "tool_strategy", "base_k_used", "k_used",
    "base_selected", "selected", "base_tool_tokens", "tool_tokens",
    "route_flip", "msg_flip", "strategy_flip", "selected_flip", "decision_flip",
    "k_flip", "harmful_flip", "beneficial_flip",
    "base_gold_retained", "gold_retained",
]


# ---------------------------------------------------------------------------
# Deterministic integer jitter -- a bit-exact twin of src/noise.cj
# ---------------------------------------------------------------------------

def noise_draw(key_a, key_b, seed, salt):
    h = 2166136261
    for b in key_a.encode("utf-8"):
        h = (h * 16777619 + b) % NOISE_MOD
    h = (h + 31) % NOISE_MOD
    for b in key_b.encode("utf-8"):
        h = (h * 16777619 + b) % NOISE_MOD
    s = seed % NOISE_MOD
    h = (h + (s * 2654435761) % NOISE_MOD) % NOISE_MOD
    h = (h + salt) % NOISE_MOD
    h = (h * 1103515245 + 12345) % NOISE_MOD
    h = (h * 1103515245 + 12345) % NOISE_MOD
    return h


def jitter_int(raw, pct, seed, key_a, key_b, salt_a, salt_b):
    """Zero-mean +/-pct integer error; identity for pct<=0 or raw<=0."""
    if pct <= 0 or raw <= 0:
        return raw
    p = min(pct, 100)
    a = noise_draw(key_a, key_b, seed, salt_a)
    b = noise_draw(key_a, key_b, seed, salt_b)
    u = a % 2001 - 1000
    factor = 100000 + p * u
    scaled = raw * factor
    q, r = divmod(scaled, 100000)
    return q + (1 if (b % 100000) < r else 0)


# ---------------------------------------------------------------------------
# Grids and requests
# ---------------------------------------------------------------------------

def parse_ints(text):
    return [int(x) for x in str(text).split(",") if x.strip() != ""]


def parse_floats(text):
    return [float(x) for x in str(text).split(",") if x.strip() != ""]


def signal_configs(signal, args):
    g = GRIDS[signal]
    ks = args.ks if args.ks is not None else g["ks"]
    utils = args.utils if args.utils is not None else g["utils"]
    nets = g["nets"]
    modes = args.modes
    configs = []
    for mode in modes:
        for top_k in ks:
            for net in nets:
                for util in utils:
                    tier, rtt, metered, lan = NOISE_NETS[net]
                    configs.append({
                        "mode": mode, "top_k": top_k, "net": net,
                        "tier": tier, "rtt_ms": rtt, "metered": metered,
                        "lan": lan, "util": util,
                        "token_cap": args.token_cap,
                        "tokens_spent": int(round(args.token_cap * util)),
                        "cloud_calls_left": args.cloud_cap,
                    })
    return configs


def cfg_key(c):
    return f'{c["mode"]}|{c["top_k"]}|{c["net"]}|{c["util"]:.2f}'


def request_from(c, task):
    return {
        "difficulty": task["difficulty"], "tier": c["tier"],
        "rtt_ms": c["rtt_ms"], "metered": c["metered"], "lan": c["lan"],
        "tokens_spent": c["tokens_spent"], "token_cap": c["token_cap"],
        "cloud_calls_left": c["cloud_calls_left"], "mode": c["mode"],
        "top_k": c["top_k"], "query": task["utterance"],
    }


def decision_key(d):
    return (d["route"], d["msg_form"], d["tool_strategy"],
            tuple(sorted(d["selected"])))


def eligible_cloud(task, c):
    """Whether this cell can reach the cloud at all (thresholds in scheduler.cj).

    rtt flips can only show up on hard steps with headroom left; the rest of
    the grid is structurally zero and must not dilute the reported rate.
    """
    return task["difficulty"] >= 0.6 and c["util"] < 0.8 and c["cloud_calls_left"] > 0


# ---------------------------------------------------------------------------
# One signal / level / seed
# ---------------------------------------------------------------------------

def level_seeds(pct, args):
    base = list(range(args.seed_base, args.seed_base + args.seeds))
    return base if pct > 0 else base[:2]


def run_cell(signal, pct, seed, args, tasks, engine, configs, baseline):
    meta = []
    requests = []
    for c in configs:
        for t in tasks:
            r = request_from(c, t)
            if signal == "rtt":
                r["rtt_ms"] = jitter_int(c["rtt_ms"], pct, seed, t["id"], c["net"], 31, 32)
            elif signal == "util":
                spent = jitter_int(c["tokens_spent"], pct, seed, t["id"],
                                    f'{c["net"]}|{c["util"]:.2f}', 41, 42)
                r["tokens_spent"] = max(0, min(r["token_cap"], spent))
            meta.append((c, t, r))
            requests.append(r)

    if signal == "score":
        verbs = [f"noise|{pct}|{seed}"]
    elif signal == "token":
        verbs = [f"tnoise|{pct}|{seed}"]
    else:
        verbs = []

    decisions = engine.plan_batch(requests, pre_verbs=verbs)
    rows = []
    for (c, t, r), d in zip(meta, decisions):
        if "error" in d:
            raise RuntimeError(f"engine error on {signal}/{pct}/{seed}: {d['error']}")
        b = baseline[(cfg_key(c), t["id"])]
        bkey = decision_key(b)
        dkey = decision_key(d)
        bsel = set(b["selected"])
        dsel = set(d["selected"])
        gold = t["gold_tool"]
        base_gold = gold in bsel
        gold_now = gold in dsel
        rows.append({
            "signal": signal, "pct": pct, "seed": seed, "mode": c["mode"],
            "top_k": c["top_k"], "net": c["net"], "util": c["util"],
            "task_id": t["id"], "difficulty": t["difficulty"], "tier": c["tier"],
            "rtt_ms": r["rtt_ms"], "tokens_spent": r["tokens_spent"],
            "eligible_cloud": int(eligible_cloud(t, c)),
            "base_route": b["route"], "route": d["route"],
            "base_msg_form": b["msg_form"], "msg_form": d["msg_form"],
            "base_tool_strategy": b["tool_strategy"],
            "tool_strategy": d["tool_strategy"],
            "base_k_used": b["k_used"], "k_used": d["k_used"],
            "base_selected": "|".join(sorted(bsel)),
            "selected": "|".join(sorted(dsel)),
            "base_tool_tokens": b["tool_tokens"],
            "tool_tokens": d["tool_tokens"],
            "route_flip": int(b["route"] != d["route"]),
            "msg_flip": int(b["msg_form"] != d["msg_form"]),
            "strategy_flip": int(b["tool_strategy"] != d["tool_strategy"]),
            "selected_flip": int(bsel != dsel),
            "decision_flip": int(bkey != dkey),
            "k_flip": int(b["k_used"] != d["k_used"]),
            "harmful_flip": int(base_gold and not gold_now),
            "beneficial_flip": int((not base_gold) and gold_now),
            "base_gold_retained": int(base_gold),
            "gold_retained": int(gold_now),
        })
    return rows


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------

def wilson(k, n, z=1.96):
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1.0 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def summarise(rows):
    groups = {}
    for r in rows:
        key = (r["signal"], r["pct"], r["net"], r["top_k"], r["util"])
        g = groups.setdefault(key, {
            "signal": r["signal"], "pct": r["pct"], "net": r["net"],
            "top_k": r["top_k"], "budget_util": r["util"], "runs": 0,
            "decision_flip": 0, "route_flip": 0, "msg_flip": 0,
            "strategy_flip": 0, "selected_flip": 0, "k_flip": 0,
            "harmful_flip": 0, "gold_retained": 0,
        })
        g["runs"] += 1
        for f in ("decision_flip", "route_flip", "msg_flip", "strategy_flip",
                  "selected_flip", "k_flip", "harmful_flip", "gold_retained"):
            g[f] += r[f]
    out = []
    for key in sorted(groups):
        g = groups[key]
        n = g["runs"]
        g["decision_flip_rate"] = round(g["decision_flip"] / n, 6)
        g["harmful_rate"] = round(g["harmful_flip"] / n, 6)
        g["gold_retention"] = round(g["gold_retained"] / n, 6)
        out.append(g)
    return out


def primary_filter(signal, r):
    if signal == "score":
        return r["top_k"] == -50
    if signal == "token":
        return r["top_k"] == 0
    if signal == "rtt":
        # Only cellular cells can change viability with rtt; wifi/weak are
        # controls and including them here would halve the reported rate by
        # construction rather than by sensitivity.
        return r["eligible_cloud"] == 1 and r["net"].startswith("cellular")
    return True


def curve_rows(rows):
    """Dose-response per signal: overall, plus the informative subset."""
    out = []
    scopes = {}
    for r in rows:
        scopes.setdefault((r["signal"], r["pct"], "overall"), []).append(r)
        if primary_filter(r["signal"], r):
            scopes.setdefault((r["signal"], r["pct"], "primary"), []).append(r)
    for (signal, pct, scope) in sorted(scopes):
        rs = scopes[(signal, pct, scope)]
        n = len(rs)
        k = sum(r["decision_flip"] for r in rs)
        h = sum(r["harmful_flip"] for r in rs)
        lo, hi = wilson(k, n)
        out.append({
            "signal": signal, "pct": pct, "subset": scope, "n": n,
            "decision_flip_rate": round(k / n, 6) if n else 0.0,
            "ci_low": round(lo, 6), "ci_high": round(hi, 6),
            "harmful_rate": round(h / n, 6) if n else 0.0,
        })
    return out


def sensitivity_rows(curve):
    out = []
    keys = sorted({(c["signal"], c["subset"]) for c in curve})
    for signal, subset in keys:
        pts = [c for c in curve if c["signal"] == signal and c["subset"] == subset]
        pts.sort(key=lambda c: c["pct"])
        rates = {c["pct"]: c["decision_flip_rate"] for c in pts}

        def first_over(threshold):
            for c in pts:
                if c["pct"] > 0 and c["decision_flip_rate"] >= threshold:
                    return c["pct"]
            return ""

        slope = ""
        if 10 in rates and 50 in rates:
            slope = round((rates[50] - rates[10]) / 4.0, 6)
        out.append({
            "signal": signal, "subset": subset,
            "first_pct_over_5": first_over(0.05),
            "first_pct_over_10": first_over(0.10),
            "slope_per_10pct": slope,
        })
    return out


# ---------------------------------------------------------------------------
# Self-checks
# ---------------------------------------------------------------------------

def self_check(rows):
    problems = []
    for r in rows:
        tag = (f'{r["signal"]} pct={r["pct"]} seed={r["seed"]} '
               f'{r["net"]} k={r["top_k"]} util={r["util"]} {r["task_id"]}')
        if r["pct"] == 0 and r["decision_flip"]:
            problems.append(f"pct=0 is not identity: {tag}")
        if r["signal"] in ("score", "token"):
            if r["route_flip"] or r["msg_flip"]:
                problems.append(f"{r['signal']} changed route/msg: {tag}")
        if r["signal"] == "rtt":
            if r["msg_flip"] or r["strategy_flip"] or r["selected_flip"]:
                problems.append(f"rtt changed a non-placement decision: {tag}")
            if r["net"] in ("wifi", "weak_lan") and (
                    r["route_flip"] or r["decision_flip"]):
                problems.append(f"rtt flipped an rtt-insensitive network: {tag}")
        if r["signal"] == "score" and abs(r["util"] - 0.25) < 1e-9 and r["decision_flip"]:
            problems.append(f"score error leaked into the eager path: {tag}")
        if r["signal"] == "rtt" and not r["eligible_cloud"] and r["decision_flip"]:
            problems.append(f"rtt flipped an ineligible step: {tag}")
    return problems


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------

def write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({k: r[k] for k in fields})


def engine_sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git_head():
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=WORKSPACE,
                             capture_output=True, text=True, check=False)
        return out.stdout.strip() if out.returncode == 0 else ""
    except OSError:
        return ""


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass

    ap = argparse.ArgumentParser(description="signal-error -> decision-flip study")
    ap.add_argument("--engine", default=str(DEFAULT_ENGINE))
    ap.add_argument("--signals", default="score,token,rtt,util")
    ap.add_argument("--pcts", default="10,25,50")
    ap.add_argument("--seeds", type=int, default=20)
    ap.add_argument("--seed-base", type=int, default=0)
    ap.add_argument("--modes", default="budget", help="comma-separated scheduler modes")
    ap.add_argument("--ks", default=None,
                    help="override the per-signal k grid (e.g. -50,0,3)")
    ap.add_argument("--utils", default=None,
                    help="override the per-signal budget-utilisation grid")
    ap.add_argument("--token-cap", type=int, default=8000)
    ap.add_argument("--cloud-cap", type=int, default=10)
    ap.add_argument("--limit", type=int, default=0, help="cap tasks (0 = all)")
    ap.add_argument("--out", default=str(HERE / "results_noise"))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-self-check", action="store_true")
    args = ap.parse_args(ex._normalize_argv(sys.argv[1:]))

    args.modes = [m.strip() for m in args.modes.split(",") if m.strip()]
    signals = [s.strip() for s in args.signals.split(",") if s.strip()]
    pcts = [p for p in parse_ints(args.pcts) if p > 0]
    args.ks = parse_ints(args.ks) if args.ks is not None else None
    args.utils = parse_floats(args.utils) if args.utils is not None else None

    unknown = [s for s in signals if s not in GRIDS]
    if unknown:
        ap.error(f"unknown signal(s): {unknown}; choose from {sorted(GRIDS)}")

    tasks = ex.TASKS[:args.limit] if args.limit > 0 else list(ex.TASKS)
    for s in signals:
        if s not in GRIDS:
            raise SystemExit(f"no grid for signal {s}")

    # Union of every signal's cells: one baseline batch serves all of them.
    configs_by_signal = {s: signal_configs(s, args) for s in signals}
    union = {}
    for s in signals:
        for c in configs_by_signal[s]:
            union[cfg_key(c)] = c
    union_configs = [union[k] for k in sorted(union)]

    n_decisions = 0
    for s in signals:
        cfgs = configs_by_signal[s]
        for pct in [0] + pcts:
            n_decisions += len(level_seeds(pct, args)) * len(cfgs) * len(tasks)
    if args.dry_run:
        print(f"signals={signals} pcts={pcts} seeds={args.seeds} tasks={len(tasks)}")
        print(f"union cells={len(union_configs)}, decisions={n_decisions}")
        print(f"engine={args.engine}")
        return 0

    engine = ex.DecisionEngine(Path(args.engine), pool_limit=0)

    # Baseline: the same cells with every signal at its measured value.
    print(f"[noise] baseline: {len(union_configs)} cells x {len(tasks)} tasks")
    base_requests = []
    base_index = []
    for c in union_configs:
        for t in tasks:
            base_requests.append(request_from(c, t))
            base_index.append((c, t))
    base_decisions = engine.plan_batch(base_requests)
    baseline = {}
    for (c, t), d in zip(base_index, base_decisions):
        if "error" in d:
            raise RuntimeError(f"baseline error: {d['error']}")
        baseline[(cfg_key(c), t["id"])] = d

    rows = []
    for s in signals:
        cfgs = configs_by_signal[s]
        for pct in [0] + pcts:
            seeds = level_seeds(pct, args)
            print(f"[noise] {s} pct={pct}: {len(seeds)} seeds x {len(cfgs)} cells "
                  f"x {len(tasks)} tasks")
            for seed in seeds:
                rows.extend(run_cell(s, pct, seed, args, tasks, engine, cfgs, baseline))

    problems = [] if args.no_self_check else self_check(rows)
    if problems:
        for p in problems[:20]:
            print(f"[noise] SELF-CHECK FAILED: {p}", file=sys.stderr)
        print(f"[noise] {len(problems)} violation(s); refusing to write results",
              file=sys.stderr)
        return 2

    summary = summarise(rows)
    curve = curve_rows(rows)
    sensitivity = sensitivity_rows(curve)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    write_csv(out / "runs.csv", RUN_FIELDS, rows)
    write_csv(out / "summary.csv",
              ["signal", "pct", "net", "top_k", "budget_util", "runs",
               "decision_flip", "decision_flip_rate", "route_flip", "msg_flip",
               "strategy_flip", "selected_flip", "k_flip", "harmful_flip",
               "harmful_rate", "gold_retained", "gold_retention"], summary)
    write_csv(out / "curve.csv",
              ["signal", "pct", "subset", "n", "decision_flip_rate",
               "ci_low", "ci_high", "harmful_rate"], curve)
    write_csv(out / "sensitivity.csv",
              ["signal", "subset", "first_pct_over_5", "first_pct_over_10",
               "slope_per_10pct"], sensitivity)
    # Machine-readable twin of summary.csv; tools/reproduce.py reads this to
    # recover the grid a suite claims to cover.
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8")

    meta = {
        "engine": str(Path(args.engine).resolve()),
        "engine_sha256": engine_sha256(args.engine),
        "git_head": git_head(),
        "python": sys.version.split()[0],
        "signals": signals,
        "pcts": pcts,
        "seeds": args.seeds,
        "seed_base": args.seed_base,
        "modes": args.modes,
        "token_cap": args.token_cap,
        "cloud_cap": args.cloud_cap,
        "tasks": len(tasks),
        "grids": {s: GRIDS[s] for s in signals},
        "rows": len(rows),
        "noise_algorithm": "fnv1a+lcg, uniform +/-pct, stochastic rounding",
    }
    with (out / "run_meta.json").open("w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")

    print(f"[noise] wrote {len(rows)} rows to {out}")
    for c in curve:
        if c["subset"] == "primary":
            print(f'  {c["signal"]:5s} pct={c["pct"]:3d} '
                  f'flip={c["decision_flip_rate"]:.3f} '
                  f'ci=[{c["ci_low"]:.3f},{c["ci_high"]:.3f}] n={c["n"]}')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
