#!/usr/bin/env python3
"""Session-level budget carry-over: does a budget actually run out?

WHY THIS EXISTS
    Every experiment so far is episode-scoped: each task starts with a fresh
    ledger whose `tokens_spent` is a hand-set knob (cap x util). Budget pressure
    therefore never *emerges* -- it is always chosen. The paper defines the
    ledger at episode level (paper 3.1.1); this script extends the ledger's
    lifetime to a session and asks what changes.

    One session = a fixed order of the 30 tasks sharing ONE token cap and ONE
    cloud-call cap. Each step charges what the model actually consumed
    (prompt + completion), and the next step's request carries the cumulative
    total back to the scheduler. This is *carry-over*, not "回灌": the state
    lives in the driver, the decision stays in the Cangjie artifact.

ARMS
    reset   each task starts from cap x start_util (the historical convention)
    carry   the session starts once and accumulates measured consumption

WHAT IT CAN AND CANNOT SHOW
    Carry-over changes the eager gate, the message form and the cloud route --
    the three decisions that read utilisation. It does NOT change the
    score-driven k (topK=-50), which is a retrieval signal; only the
    budget-driven k (topK=0) shrinks as the ledger drains. Nothing here
    overturns the domination results in docs/13/14.

Usage:
    python experiments/session_experiment.py --dry-run
    python experiments/session_experiment.py --out experiments/results_session
"""

import argparse
import csv
import hashlib
import json
import math
import random
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKSPACE = HERE.parent
DEFAULT_ENGINE = WORKSPACE / "projects" / "agentbudget4cj" / "bin" / "agentbudget4cj.exe"

sys.path.insert(0, str(HERE))
import experiment as ex  # noqa: E402

NETS = {
    "wifi": ("wifi", 20, False, True),
    "weak_lan": ("weak", 1500, True, True),
    "offline": ("offline", 0, False, False),
}

# One preset = one cartesian sub-grid. The four together are the Phase 1 run
# (~2,040 single-step tasks).
PRESETS = {
    # The core contrast: three capacities, both k policies.
    "main": {"modes": ["budget"], "nets": ["wifi"],
             "caps": [8000, 16000, 64000], "starts": [0.25],
             "ks": [-50, 0], "orders": 5},
    # Does the starting point matter?
    "start": {"modes": ["budget"], "nets": ["wifi"],
              "caps": [8000, 16000], "starts": [0.0, 0.55],
              "ks": [-50], "orders": 3},
    # Already near the cap at step 1: a control, not part of the main curve.
    "sanity": {"modes": ["budget"], "nets": ["wifi"],
               "caps": [8000], "starts": [0.85],
               "ks": [-50, 0], "orders": 3},
    # Eager mode exercises the cloud-call cap (every task tries the cloud).
    "eager": {"modes": ["eager"], "nets": ["wifi"],
              "caps": [8000, 16000], "starts": [0.25],
              "ks": [-50], "orders": 3},
    # Phase 2: the same contrast under the three-agent loop, with the
    # cost-aware/guaranteed codec (`--msg-mode auto`).
    "mt": {"modes": ["budget"], "nets": ["wifi"],
           "caps": [8000, 16000], "starts": [0.25],
           "ks": [-50, 0], "orders": 3},
}

RUN_FIELDS = [
    "session_id", "arm", "mode", "net", "token_cap", "start_util", "top_k",
    "order_name", "order_seed",
    "step", "task_id", "task_pos", "task_difficulty", "gold_tool",
    "spent_before", "util_before", "tokens_left_before",
    "cloud_left_before", "cloud_used_before",
    "route", "msg_form", "tool_strategy", "k_used", "selected_tools",
    "gold_in_selected", "engine_tool_tokens", "engine_reason",
    "prompt_tokens", "completion_tokens", "charged_tokens", "codec_tokens",
    "codec_form", "codec_form2",
    "latency_ms", "cloud_call",
    "cloud_left_after", "spent_after", "util_after",
    "cum_successes", "cum_success_rate", "cum_charged",
    "success", "tool_correct", "failure_kind", "detail", "error",
]


# ---------------------------------------------------------------------------
# Orders
# ---------------------------------------------------------------------------

def build_orders(n_tasks, n_orders, seed_base=2026):
    """Fixed task orders, with their seeds recorded.

    The task set is grouped by tool and all six hard tasks come first, so a
    single order would bake 'cloud budget is spent early' into the result.
    natural and reversed bracket the two extremes; the rest are shuffled.
    """
    orders = [
        {"name": "natural", "seed": None, "indices": list(range(n_tasks))},
        {"name": "reversed", "seed": None, "indices": list(range(n_tasks - 1, -1, -1))},
    ]
    for i in range(max(0, n_orders - 2)):
        seed = seed_base + i
        idx = list(range(n_tasks))
        random.Random(seed).shuffle(idx)
        orders.append({"name": f"shuffle{seed}", "seed": seed, "indices": idx})
    return orders[:max(1, n_orders)]


# ---------------------------------------------------------------------------
# Requests and accounting
# ---------------------------------------------------------------------------

def net_dict(name):
    tier, rtt, metered, lan = NETS[name]
    return {"name": f"{tier}{'_lan' if lan else '_nolan'}", "tier": tier, "rtt": rtt,
            "metered": metered, "lan": lan}


def session_request(state, task, cfg, cloud_cap):
    net = state["net"]
    return {
        "difficulty": task["difficulty"], "tier": net["tier"], "rtt_ms": net["rtt"],
        "metered": net["metered"], "lan": net["lan"],
        "tokens_spent": state["spent"], "token_cap": cfg["cap"],
        "cloud_calls_left": max(0, cloud_cap - state["cloud_used"]),
        "mode": cfg["mode"], "top_k": cfg["top_k"], "query": task["utterance"],
    }


def util_of(spent, cap):
    """Mirror Ledger.tokenUtilization: clamp to [0, 1]."""
    if cap <= 0:
        return 1.0
    return max(0.0, min(1.0, spent / cap))


def failure_kind(rec, dec, task, multiturn):
    if rec.get("error"):
        return "request_error"
    if rec.get("success"):
        return "none"
    if not dec["selected"] or task["gold_tool"] not in dec["selected"]:
        return "retrieval"
    if not rec.get("tool_correct", True):
        return "tool"
    # Right tool, right selection, still failed verification: in the multi-turn
    # loop that is a representation loss; single-step it is missing arguments.
    return "codec" if multiturn else "args"


def run_step(task, cfg, engine, dec, urls, model, net, state, arm, session_id,
             order, step, cloud_cap, cum, multiturn, msg_mode, summary_budget):
    """Run one task under the current ledger state and return (row, charge)."""
    if multiturn:
        rec = ex.run_multiturn(task, cfg["mode"], engine, dec, urls, model, net,
                               summary_budget, msg_mode)
    else:
        rec = ex.run_once(task, cfg["mode"], engine, dec, urls, model, net, None)
    prompt = int(rec.get("prompt_tokens") or 0)
    completion = int(rec.get("completion_tokens") or 0)
    charged = prompt + completion
    cloud_call = 1 if dec["route"] == "cloud" else 0
    spent_before = state["spent"]
    cloud_before = state["cloud_used"]
    spent_after = spent_before + charged
    cloud_after = cloud_before + cloud_call
    cum["successes"] += 1 if rec.get("success") else 0
    cum["charged"] += charged
    row = {
        "session_id": session_id, "arm": arm, "mode": cfg["mode"],
        "net": net["name"], "token_cap": cfg["cap"], "start_util": cfg["start_util"],
        "top_k": cfg["top_k"],
        "order_name": order, "order_seed": "" if order in ("natural", "reversed", "-")
                       else order.replace("shuffle", ""),
        "step": step, "task_id": task["id"], "task_pos": step,
        "task_difficulty": task["difficulty"], "gold_tool": task["gold_tool"],
        "spent_before": spent_before, "util_before": round(util_of(spent_before, cfg["cap"]), 6),
        "tokens_left_before": cfg["cap"] - spent_before,
        "cloud_left_before": max(0, cloud_cap - cloud_before),
        "cloud_used_before": cloud_before,
        "route": dec["route"], "msg_form": dec["msg_form"],
        "tool_strategy": dec["tool_strategy"], "k_used": dec["k_used"],
        "selected_tools": "|".join(sorted(dec["selected"])),
        "gold_in_selected": int(task["gold_tool"] in dec["selected"]),
        "engine_tool_tokens": dec["tool_tokens"], "engine_reason": dec["reason"],
        "prompt_tokens": prompt, "completion_tokens": completion,
        "charged_tokens": charged, "codec_tokens": rec.get("codec_tokens", ""),
        "codec_form": rec.get("codec_form", ""), "codec_form2": rec.get("codec_form2", ""),
        "latency_ms": rec.get("latency_ms", 0),
        "cloud_call": cloud_call,
        "cloud_left_after": max(0, cloud_cap - cloud_after),
        "spent_after": spent_after, "util_after": round(util_of(spent_after, cfg["cap"]), 6),
        "cum_successes": cum["successes"],
        "cum_success_rate": round(cum["successes"] / step, 6),
        "cum_charged": cum["charged"],
        "success": bool(rec.get("success")),
        "tool_correct": bool(rec.get("tool_correct", True)),
        "failure_kind": failure_kind(rec, dec, task, multiturn),
        "detail": (rec.get("detail") or "")[:100], "error": rec.get("error", "") or "",
    }
    return row, charged, cloud_call


# ---------------------------------------------------------------------------
# Running the arms
# ---------------------------------------------------------------------------

def run_reset(cfg, tasks, engine, urls, model, cloud_cap, net,
              multiturn, msg_mode, summary_budget):
    """Each task gets a fresh ledger at cap x start_util."""
    requests = []
    for t in tasks:
        state = {"spent": int(cfg["cap"] * cfg["start_util"]), "cloud_used": 0, "net": net}
        requests.append(session_request(state, t, cfg, cloud_cap))
    decisions = engine.plan_batch(requests)
    rows = []
    cum = {"successes": 0, "charged": 0}
    for i, (t, dec) in enumerate(zip(tasks, decisions), 1):
        state = {"spent": int(cfg["cap"] * cfg["start_util"]), "cloud_used": 0, "net": net}
        row, _, _ = run_step(t, cfg, engine, dec, urls, model, net, state, "reset",
                             f"reset|{cfg['id']}", "-", i, cloud_cap, cum,
                             multiturn, msg_mode, summary_budget)
        rows.append(row)
    return rows


def run_carry(cfg, tasks, orders, engine, urls, model, cloud_cap, net,
              multiturn, msg_mode, summary_budget):
    """All orders advance in lockstep so one process call serves every order."""
    states = {o["name"]: {"spent": int(cfg["cap"] * cfg["start_util"]),
                          "cloud_used": 0, "net": net} for o in orders}
    cums = {o["name"]: {"successes": 0, "charged": 0} for o in orders}
    rows = []
    for step in range(1, len(tasks) + 1):
        batch_tasks, batch_orders, requests = [], [], []
        for o in orders:
            t = tasks[o["indices"][step - 1]]
            batch_tasks.append(t)
            batch_orders.append(o["name"])
            requests.append(session_request(states[o["name"]], t, cfg, cloud_cap))
        decisions = engine.plan_batch(requests)
        for t, oname, dec in zip(batch_tasks, batch_orders, decisions):
            state = states[oname]
            row, charged, cloud_call = run_step(
                t, cfg, engine, dec, urls, model, net, state, "carry",
                f"carry|{cfg['id']}|{oname}", oname, step, cloud_cap, cums[oname],
                multiturn, msg_mode, summary_budget)
            rows.append(row)
            state["spent"] += charged
            state["cloud_used"] += cloud_call
    return rows


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------

def session_rows(rows, cloud_cap):
    groups = {}
    for r in rows:
        if r["arm"] != "carry":
            continue
        groups.setdefault(r["session_id"], []).append(r)
    out = []
    for sid, rs in groups.items():
        rs.sort(key=lambda r: r["step"])
        n = len(rs)
        succ = sum(1 for r in rs if r["success"])
        dep = next((r["step"] for r in rs if r["spent_after"] >= r["token_cap"]), "")
        post = [r for r in rs if dep != "" and r["step"] > dep]
        tail = rs[-10:]
        hard = [r for r in rs if r["task_difficulty"] >= 0.6]
        pre_hard = [r for r in hard if dep == "" or r["step"] <= dep]
        post_hard = [r for r in hard if dep != "" and r["step"] > dep]
        first = rs[0]
        out.append({
            "session_id": sid, "arm": "carry", "mode": first["mode"],
            "net": first["net"], "token_cap": first["token_cap"],
            "start_util": first["start_util"], "top_k": first["top_k"],
            "order_name": first["order_name"],
            "runs": n, "success_count": succ,
            "success_rate": round(succ / n, 4),
            "tail10_success_rate": round(sum(1 for r in tail if r["success"]) / len(tail), 4),
            "depletion_step": dep,
            "post_depletion_tasks": len(post),
            "post_depletion_success_rate": round(sum(1 for r in post if r["success"]) / len(post), 4) if post else "",
            "charged_total": sum(r["charged_tokens"] for r in rs),
            "prompt_total": sum(r["prompt_tokens"] for r in rs),
            "completion_total": sum(r["completion_tokens"] for r in rs),
            "cloud_calls": sum(r["cloud_call"] for r in rs),
            "cloud_depletion_step": next((r["step"] for r in rs if r["cloud_left_after"] == 0), ""),
            "overspend": max(0, rs[-1]["spent_after"] - first["token_cap"]),
            "final_util": rs[-1]["util_after"],
            "eager_steps": sum(1 for r in rs if r["tool_strategy"] == "eager"),
            "two_stage_steps": sum(1 for r in rs if r["tool_strategy"].startswith("two-stage")),
            "natural_steps": sum(1 for r in rs if r["msg_form"] == "natural"),
            "summary_steps": sum(1 for r in rs if r["msg_form"] == "summary"),
            "structured_steps": sum(1 for r in rs if r["msg_form"] == "structured"),
            "hard_cloud_rate": round(sum(r["cloud_call"] for r in hard) / len(hard), 4) if hard else "",
            "hard_cloud_rate_pre": round(sum(r["cloud_call"] for r in pre_hard) / len(pre_hard), 4) if pre_hard else "",
            "hard_cloud_rate_post": round(sum(r["cloud_call"] for r in post_hard) / len(post_hard), 4) if post_hard else "",
        })
    return sorted(out, key=lambda r: (r["token_cap"], r["start_util"], r["top_k"], r["order_name"]))


def config_summary(sessions):
    groups = {}
    for s in sessions:
        key = (s["mode"], s["net"], s["token_cap"], s["start_util"], s["top_k"])
        groups.setdefault(key, []).append(s)
    out = []
    for key in sorted(groups):
        ss = groups[key]
        deps = [s["depletion_step"] for s in ss if s["depletion_step"] != ""]
        out.append({
            "mode": key[0], "net": key[1], "token_cap": key[2],
            "start_util": key[3], "top_k": key[4], "orders": len(ss),
            "runs": sum(s["runs"] for s in ss),
            "success_rate": round(sum(s["success_rate"] for s in ss) / len(ss), 4),
            "tail10_success_rate": round(sum(s["tail10_success_rate"] for s in ss) / len(ss), 4),
            "depletion_rate": round(len(deps) / len(ss), 4),
            "mean_depletion_step": round(sum(deps) / len(deps), 2) if deps else "",
            "mean_charged": round(sum(s["charged_total"] for s in ss) / len(ss), 1),
            "mean_cloud_calls": round(sum(s["cloud_calls"] for s in ss) / len(ss), 2),
            "mean_final_util": round(sum(s["final_util"] for s in ss) / len(ss), 4),
            "post_depletion_success_rate": round(stat_mean(
                [s["post_depletion_success_rate"] for s in ss
                 if s["post_depletion_success_rate"] != ""]), 4),
        })
    return out


def stat_mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def paired_rows(carry_sessions, reset_rows, orders, tasks):
    """carry - reset on the same task set and order."""
    reset_by_task = {}
    for r in reset_rows:
        reset_by_task.setdefault(
            (r["mode"], r["net"], r["token_cap"], r["start_util"], r["top_k"]), {})[r["task_id"]] = r
    out = []
    for s in carry_sessions:
        key = (s["mode"], s["net"], s["token_cap"], s["start_util"], s["top_k"])
        base = reset_by_task.get(key)
        if not base:
            continue
        order = next(o for o in orders if o["name"] == s["order_name"])
        ids = [tasks[i]["id"] for i in order["indices"]]
        rs = [base[tid] for tid in ids if tid in base]
        if not rs:
            continue
        reset_succ = sum(1 for r in rs if r["success"]) / len(rs)
        reset_tail = sum(1 for r in rs[-10:] if r["success"]) / len(rs[-10:])
        reset_charged = sum(r["charged_tokens"] for r in rs)
        out.append({
            "mode": s["mode"], "net": s["net"],
            "token_cap": s["token_cap"], "start_util": s["start_util"],
            "top_k": s["top_k"], "order_name": s["order_name"],
            "carry_success_rate": s["success_rate"], "reset_success_rate": round(reset_succ, 4),
            "delta_success_rate": round(s["success_rate"] - reset_succ, 4),
            "carry_tail10": s["tail10_success_rate"], "reset_tail10": round(reset_tail, 4),
            "delta_tail10": round(s["tail10_success_rate"] - reset_tail, 4),
            "carry_charged_total": s["charged_total"], "reset_charged_total": reset_charged,
            "delta_charged_total": s["charged_total"] - reset_charged,
            "carry_depletion_step": s["depletion_step"],
        })
    return out


def trajectory_rows(rows):
    groups = {}
    for r in rows:
        key = (r["arm"], r["mode"], r["net"], r["token_cap"], r["start_util"],
               r["top_k"], r["step"])
        g = groups.setdefault(key, {"n": 0, "util": 0.0, "charged": 0, "succ": 0,
                                    "eager": 0, "summary": 0, "structured": 0,
                                    "cloud": 0, "k": 0})
        g["n"] += 1
        g["util"] += r["util_before"]
        g["charged"] += r["charged_tokens"]
        g["succ"] += 1 if r["success"] else 0
        g["eager"] += 1 if r["tool_strategy"] == "eager" else 0
        g["summary"] += 1 if r["msg_form"] == "summary" else 0
        g["structured"] += 1 if r["msg_form"] == "structured" else 0
        g["cloud"] += r["cloud_call"]
        g["k"] += r["k_used"]
    out = []
    for key in sorted(groups, key=lambda x: (x[0], x[1], x[2], x[3], x[4], x[5], str(x[6]))):
        arm, mode, net, cap, start, k, step = key
        g = groups[key]
        if g["n"] == 0:
            continue
        out.append({
            "arm": arm, "mode": mode, "net": net,
            "token_cap": cap, "start_util": start, "top_k": k,
            "step": step, "n": g["n"],
            "mean_util_before": round(g["util"] / g["n"], 4),
            "mean_charged": round(g["charged"] / g["n"], 1),
            "success_rate": round(g["succ"] / g["n"], 4),
            "eager_rate": round(g["eager"] / g["n"], 4),
            "summary_rate": round(g["summary"] / g["n"], 4),
            "structured_rate": round(g["structured"] / g["n"], 4),
            "cloud_rate": round(g["cloud"] / g["n"], 4),
            "mean_k": round(g["k"] / g["n"], 2),
        })
    return out


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------

def check_invariants(rows, cloud_cap):
    problems = []
    last = {}
    for r in rows:
        sid = r["session_id"]
        if r["arm"] == "carry" and sid in last:
            if r["spent_before"] != last[sid]:
                problems.append(f"{sid} step {r['step']}: spent_before != previous spent_after")
        if r["spent_after"] != r["spent_before"] + r["charged_tokens"]:
            problems.append(f"{sid} step {r['step']}: spent arithmetic")
        if r["charged_tokens"] != r["prompt_tokens"] + r["completion_tokens"]:
            problems.append(f"{sid} step {r['step']}: charged != prompt + completion")
        if r["cloud_call"] != (1 if r["route"] == "cloud" else 0):
            problems.append(f"{sid} step {r['step']}: cloud_call != route")
        if r["cloud_used_before"] > cloud_cap:
            problems.append(f"{sid} step {r['step']}: cloud over cap")
        last[sid] = r["spent_after"]
    return problems


def check_depletion(rows):
    """Pressure cells must actually exhaust; the large cap must not."""
    problems = []
    carry = [r for r in rows if r["arm"] == "carry"]
    by_cfg = {}
    for r in carry:
        by_cfg.setdefault((r["token_cap"], r["start_util"], r["top_k"]), []).append(r)
    for (cap, start, k), rs in by_cfg.items():
        # A shortened run (--limit) cannot be expected to drain a full-size
        # budget; depletion assertions only apply to the 30-task grid.
        if max(r["step"] for r in rs) < 25:
            continue
        if cap == 8000 and abs(start - 0.25) < 1e-9:
            if not any(r["spent_after"] >= cap for r in rs):
                problems.append(f"cap={cap} start={start} k={k}: never depleted")
        if cap == 64000 and abs(start - 0.25) < 1e-9:
            if any(r["spent_after"] >= cap for r in rs):
                problems.append(f"cap={cap} start={start} k={k}: unexpectedly depleted")
    # post-depletion the budget-aware scheduler must have degraded. The eager
    # arm deliberately ignores the budget (it is the MCP-default baseline), so
    # it is exempt from these assertions.
    for r in carry:
        if r["mode"] == "eager":
            continue
        if r["spent_after"] >= r["token_cap"] and r["spent_before"] >= r["token_cap"]:
            if r["tool_strategy"] == "eager":
                problems.append(f"{r['session_id']} step {r['step']}: eager after depletion")
            if r["msg_form"] != "structured":
                problems.append(f"{r['session_id']} step {r['step']}: non-structured after depletion")
            if r["top_k"] == 0 and r["k_used"] != 1:
                problems.append(f"{r['session_id']} step {r['step']}: budget k != 1 after depletion")
    return problems


def check_replay(rows, engine, cloud_cap, sample=5):
    carry = [r for r in rows if r["arm"] == "carry"]
    if not carry:
        return []
    picks = [carry[(i * len(carry)) // sample] for i in range(sample)]
    requests = []
    for r in picks:
        task = next(t for t in ex.TASKS if t["id"] == r["task_id"])
        requests.append({
            "difficulty": task["difficulty"], "tier": r["net"].startswith("wifi") and "wifi" or "weak",
            "rtt_ms": 20 if r["net"].startswith("wifi") else 1500,
            "metered": not r["net"].startswith("wifi"), "lan": r["net"].endswith("_lan"),
            "tokens_spent": r["spent_before"], "token_cap": r["token_cap"],
            "cloud_calls_left": r["cloud_left_before"], "mode": r["mode"],
            "top_k": r["top_k"], "query": task["utterance"],
        })
    decisions = engine.plan_batch(requests)
    problems = []
    for r, d in zip(picks, decisions):
        if (r["route"], r["msg_form"], r["tool_strategy"], r["k_used"]) != \
                (d["route"], d["msg_form"], d["tool_strategy"], d["k_used"]):
            problems.append(f"replay mismatch at {r['session_id']} step {r['step']}")
    return problems


COMPAT = [
    ("results_pool15_fixed", [0.25, 0.55, 0.85], [3]),
    ("results_score_k", [0.6, 0.75, 0.9], [-50, 0, 3]),
    ("results_adaptive", [0.6, 0.75, 0.9], [0, 3]),
]


def check_compat(engine):
    """Decision-level regression against the historical suites (no model)."""
    problems = []
    net = net_dict("wifi")
    for suite, utils, ks in COMPAT:
        path = HERE / suite / "runs.csv"
        if not path.exists():
            problems.append(f"{suite}: runs.csv missing")
            continue
        ref = list(csv.DictReader(path.open(encoding="utf-8")))
        for util in utils:
            spent = int(8000 * util)
            for k in ks:
                rows = [r for r in ref
                        if r["mode"] == "budget" and r["net"] == "wifi_lan"
                        and abs(float(r["budget_util"]) - util) < 1e-9
                        and (("top_k" not in r) or abs(float(r["top_k"]) - k) < 1e-9)]
                if not rows:
                    continue
                requests = []
                for r in rows:
                    task = next(t for t in ex.TASKS if t["id"] == r["task_id"])
                    requests.append({
                        "difficulty": task["difficulty"], "tier": net["tier"],
                        "rtt_ms": net["rtt"], "metered": net["metered"], "lan": net["lan"],
                        "tokens_spent": spent, "token_cap": 8000, "cloud_calls_left": 10,
                        "mode": "budget", "top_k": k, "query": task["utterance"],
                    })
                decs = engine.plan_batch(requests)
                for r, d in zip(rows, decs):
                    want = (r["route"], r["msg_form"], r["tool_strategy"],
                            tuple(sorted(x for x in r["selected_tools"].split("|") if x)))
                    got = (d["route"], d["msg_form"], d["tool_strategy"],
                           tuple(sorted(d["selected"])))
                    if want != got:
                        problems.append(
                            f"{suite} util={util} k={k} {r['task_id']}: "
                            f"ref={want} got={got}")
    return problems


# ---------------------------------------------------------------------------
# IO
# ---------------------------------------------------------------------------

INT_FIELDS = {
    "step", "task_pos", "token_cap", "top_k", "prompt_tokens",
    "completion_tokens", "charged_tokens", "cloud_call", "cloud_left_before",
    "cloud_left_after", "cloud_used_before", "spent_before", "spent_after",
    "cum_successes", "cum_charged", "engine_tool_tokens", "k_used",
    "gold_in_selected",
}
FLOAT_FIELDS = {
    "start_util", "util_before", "util_after", "task_difficulty",
    "latency_ms", "cum_success_rate",
}
BOOL_FIELDS = {"success", "tool_correct"}


def load_runs(path):
    """Re-read a previous runs.csv with the types the aggregators expect."""
    rows = []
    with Path(path).open(encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            for k in INT_FIELDS:
                r[k] = int(float(r[k])) if r.get(k, "") != "" else 0
            for k in FLOAT_FIELDS:
                r[k] = float(r[k]) if r.get(k, "") != "" else 0.0
            for k in BOOL_FIELDS:
                r[k] = str(r.get(k, "")).lower() == "true"
            rows.append(r)
    return rows


def write_csv(path, fields, rows):
    with Path(path).open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fields})


def sha256(path):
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

def build_configs(presets):
    configs = []
    for name in presets:
        p = PRESETS[name]
        for mode in p["modes"]:
            for net in p["nets"]:
                for cap in p["caps"]:
                    for start in p["starts"]:
                        for k in p["ks"]:
                            cid = f"{name}|{mode}|{net}|{cap}|{start}|{k}"
                            configs.append({
                                "id": cid, "preset": name, "mode": mode, "net": net,
                                "cap": cap, "start_util": start, "top_k": k,
                                "orders": p["orders"],
                            })
    return configs


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass
    ap = argparse.ArgumentParser(description="session-level budget carry-over")
    ap.add_argument("--engine", default=str(DEFAULT_ENGINE))
    ap.add_argument("--edge-url", default="http://127.0.0.1:8100/v1")
    ap.add_argument("--cloud-url", default="http://127.0.0.1:8100/v1")
    ap.add_argument("--model", default="mock-small-model")
    ap.add_argument("--presets", default="main,start,sanity,eager")
    ap.add_argument("--arms", default="reset,carry")
    ap.add_argument("--cloud-cap", type=int, default=10)
    ap.add_argument("--limit", type=int, default=0, help="cap tasks per session (0 = all)")
    ap.add_argument("--orders", type=int, default=0, help="override order count")
    ap.add_argument("--multiturn", action="store_true",
                    help="run the planner->executor->verifier loop per step")
    ap.add_argument("--msg-mode", default="auto",
                    help="legacy|guaranteed|auto (multi-turn only)")
    ap.add_argument("--summary-budget", type=int, default=40)
    ap.add_argument("--out", default=str(HERE / "results_session"))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-self-check", action="store_true")
    ap.add_argument("--from-runs", action="store_true",
                    help="re-aggregate an existing --out/runs.csv instead of re-running")
    args = ap.parse_args(ex._normalize_argv(sys.argv[1:]))

    presets = [p.strip() for p in args.presets.split(",") if p.strip()]
    bad = [p for p in presets if p not in PRESETS]
    if bad:
        ap.error(f"unknown preset(s) {bad}; choose from {sorted(PRESETS)}")
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    if any(a not in ("reset", "carry") for a in arms):
        ap.error("--arms takes reset,carry")
    if args.msg_mode not in ("legacy", "guaranteed", "auto"):
        ap.error("--msg-mode takes legacy|guaranteed|auto")
    tasks = ex.TASKS[:args.limit] if args.limit > 0 else list(ex.TASKS)
    configs = build_configs(presets)

    n_runs = 0
    for c in configs:
        orders = args.orders or c["orders"]
        if "reset" in arms:
            n_runs += len(tasks)
        if "carry" in arms:
            n_runs += len(tasks) * orders
    if args.dry_run:
        print(f"presets={presets} arms={arms} tasks={len(tasks)} configs={len(configs)}")
        print(f"planned task runs: {n_runs}")
        for c in configs:
            print(f"  {c['id']}  orders={args.orders or c['orders']}")
        return 0

    # per config we may request fewer orders
    all_orders = {n: build_orders(len(tasks), n, 2026) for n in {c["orders"] for c in configs}}
    if args.orders:
        all_orders[args.orders] = build_orders(len(tasks), args.orders, 2026)

    engine = None
    if args.from_runs:
        rows = load_runs(Path(args.out) / "runs.csv")
        saved = json.loads((Path(args.out) / "orders.json").read_text(encoding="utf-8"))
        all_orders = {int(k): v for k, v in saved.items()}
        print(f"[session] re-aggregating {len(rows)} rows from {args.out}", flush=True)
    else:
        engine = ex.DecisionEngine(Path(args.engine), pool_limit=0)
        urls = {"edge": args.edge_url, "cloud": args.cloud_url}
        rows = []
        for c in configs:
            o = all_orders[args.orders or c["orders"]]
            net = net_dict(c["net"])
            print(f"[session] {c['id']} orders={len(o)}", flush=True)
            if "reset" in arms:
                rows += run_reset(c, tasks, engine, urls, args.model, args.cloud_cap,
                                  net, args.multiturn, args.msg_mode,
                                  args.summary_budget)
            if "carry" in arms:
                rows += run_carry(c, tasks, o, engine, urls, args.model,
                                  args.cloud_cap, net, args.multiturn,
                                  args.msg_mode, args.summary_budget)

    problems = []
    if not args.no_self_check:
        problems += check_invariants(rows, args.cloud_cap)
        problems += check_depletion(rows)
        if engine is not None:
            problems += check_replay(rows, engine, args.cloud_cap)
            problems += check_compat(engine)
    if problems:
        for p in problems[:20]:
            print(f"[session] CHECK FAILED: {p}", file=sys.stderr)
        print(f"[session] {len(problems)} violation(s); refusing to write", file=sys.stderr)
        return 2

    sessions = session_rows(rows, args.cloud_cap)
    reset_rows = [r for r in rows if r["arm"] == "reset"]
    summary = config_summary(sessions)
    paired = paired_rows(sessions, reset_rows, all_orders[max(all_orders)], tasks)
    traj = trajectory_rows(rows)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    write_csv(out / "runs.csv", RUN_FIELDS, rows)
    write_csv(out / "sessions.csv",
              ["session_id", "arm", "mode", "net", "token_cap", "start_util",
               "top_k", "order_name", "runs", "success_count", "success_rate",
               "tail10_success_rate", "depletion_step", "post_depletion_tasks",
               "post_depletion_success_rate", "charged_total", "prompt_total",
               "completion_total", "cloud_calls", "cloud_depletion_step",
               "overspend", "final_util", "eager_steps", "two_stage_steps",
               "natural_steps", "summary_steps", "structured_steps",
               "hard_cloud_rate", "hard_cloud_rate_pre", "hard_cloud_rate_post"],
              sessions)
    write_csv(out / "summary.csv",
              ["mode", "net", "token_cap", "start_util", "top_k", "orders",
               "success_rate", "tail10_success_rate", "depletion_rate",
               "mean_depletion_step", "mean_charged", "mean_cloud_calls",
               "mean_final_util", "post_depletion_success_rate"], summary)
    write_csv(out / "paired.csv",
              ["mode", "net", "token_cap", "start_util", "top_k", "order_name",
               "carry_success_rate", "reset_success_rate", "delta_success_rate",
               "carry_tail10", "reset_tail10", "delta_tail10",
               "carry_charged_total", "reset_charged_total", "delta_charged_total",
               "carry_depletion_step"], paired)
    write_csv(out / "trajectory.csv",
              ["arm", "mode", "net", "token_cap", "start_util", "top_k", "step", "n",
               "mean_util_before", "mean_charged", "success_rate", "eager_rate",
               "summary_rate", "structured_rate", "cloud_rate", "mean_k"], traj)
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "orders.json").write_text(json.dumps(
        {k: v for k, v in all_orders.items()}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    meta = {
        "engine": str(Path(args.engine).resolve()),
        "engine_sha256": sha256(args.engine),
        "git_head": git_head(),
        "python": sys.version.split()[0],
        "presets": presets, "arms": arms, "tasks": len(tasks),
        "cloud_cap": args.cloud_cap, "rows": len(rows),
        "accounting": "charged = prompt_tokens + completion_tokens",
    }
    (out / "run_meta.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8")

    print(f"[session] wrote {len(rows)} rows, {len(sessions)} sessions to {out}")
    for s in summary:
        dep = s["mean_depletion_step"]
        print(f"  cap={s['token_cap']:>6} start={s['start_util']:.2f} k={s['top_k']:>3} "
              f"succ={s['success_rate']:.3f} tail10={s['tail10_success_rate']:.3f} "
              f"dep={dep if dep != '' else '-'} charged={s['mean_charged']:.0f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
