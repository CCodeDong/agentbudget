#!/usr/bin/env python3
"""Two-hop codec scan: does the verifier still see the required arguments?

Replays the planner -> executor -> verifier chain on the real planner payloads
(no model calls), across truncation budgets, for three arms:

    legacy      the historical `codec` verb: plain truncating summary
    guaranteed  `codec2` summary with the required-name header
    auto        `codec2` auto: cheapest form that keeps every required name

plus `natural` and `structured` as reference lines.

`intact` means every required parameter name appears in the SECOND message,
which is exactly the contract the mock verifier checks. It says nothing about
whether the values are correct; this is a representation test, not an agent
test.

Usage:
    python experiments/codec_guarantee_scan.py
"""

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
EXE = ROOT / "projects" / "agentbudget4cj" / "bin" / "agentbudget4cj.exe"
SCRATCH = HERE / "_tmp"

sys.path.insert(0, str(HERE))
from experiment import TASKS, TOOLS  # noqa: E402

BUDGETS = [20, 40, 60, 80, 120]


def payloads():
    """Mirror the planner: the gold tool's parameters with placeholder values."""
    by_name = {t["name"]: t for t in TOOLS}
    out = []
    for task in TASKS:
        tool = by_name[task["gold_tool"]]
        args = {p: f"<{p} from task>" for p in tool["params"]}
        out.append((task, json.dumps(args)))
    return out


def render(requests):
    """requests: list of dicts with verb-specific fields.

    Returns [(rendered, tokens, form)] in input order.
    """
    SCRATCH.mkdir(parents=True, exist_ok=True)
    inp = SCRATCH / "guarantee_in.txt"
    outp = SCRATCH / "guarantee_out.txt"
    lines = []
    for r in requests:
        reqcsv = ",".join(r["required"]) if r["required"] else "-"
        if r["verb"] == "codec":
            lines.append(f'codec|{r["form"]}|{r["budget"]}|{r["frm"]}|{r["to"]}|'
                         f'{r["intent"]}|{r["payload"]}')
        else:
            lines.append(f'codec2|{r["form"]}|{r["budget"]}|{r["frm"]}|{r["to"]}|'
                         f'{r["intent"]}|{reqcsv}|{r["payload"]}')
    inp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if outp.exists():
        outp.unlink()
    subprocess.run(f'cmd /c ""{EXE}" < "{inp}" > "{outp}" 2>&1"', shell=True, check=False)
    raw = outp.read_text(encoding="utf-8", errors="replace").splitlines()
    if len(raw) != len(requests):
        raise RuntimeError(f"engine returned {len(raw)} lines for {len(requests)}")
    out = []
    for r, line in zip(requests, raw):
        parts = line.split("\t")
        if r["verb"] == "codec":
            if len(parts) < 2:
                raise RuntimeError(f"bad codec response: {line[:120]}")
            out.append((parts[0], int(parts[1]), r["form"]))
        else:
            if len(parts) < 3:
                raise RuntimeError(f"bad codec2 response: {line[:120]}")
            out.append((parts[0], int(parts[1]), parts[2]))
    return out


def main():
    if not EXE.exists():
        print(f"engine not found: {EXE}")
        return 1
    pl = payloads()
    n = len(pl)

    jobs = []
    for arm, budget in ([(a, b) for a in ("legacy", "guaranteed", "auto") for b in BUDGETS]
                        + [("natural", 40), ("structured", 40)]):
        for task, payload in pl:
            if arm == "legacy":
                verb, form = "codec", "summary"
            elif arm == "guaranteed":
                verb, form = "codec2", "summary"
            elif arm == "auto":
                verb, form = "codec2", "auto"
            else:
                verb, form = "codec2", arm
            jobs.append({"arm": arm, "budget": budget, "verb": verb, "form": form,
                         "required": list(task["required_args"]), "payload": payload,
                         "task": task, "frm": "planner", "to": "executor",
                         "intent": "instruction"})

    hop1 = render(jobs)
    exec_out = ["EXECUTED: " + r for r, _, _ in hop1]
    hop2_reqs = []
    for j, eo in zip(jobs, exec_out):
        hop2_reqs.append({**j, "frm": "executor", "to": "verifier",
                          "intent": "result", "payload": eo})
    hop2 = render(hop2_reqs)

    agg = {}
    for j, (_, t1, f1), (msg2, t2, f2) in zip(jobs, hop1, hop2):
        key = (j["arm"], j["budget"])
        a = agg.setdefault(key, {"n": 0, "intact": 0, "tok": 0,
                                 "form1": {}, "form2": {}})
        a["n"] += 1
        a["tok"] += t1 + t2
        a["form1"][f1] = a["form1"].get(f1, 0) + 1
        a["form2"][f2] = a["form2"].get(f2, 0) + 1
        if all(name in msg2 for name in j["task"]["required_args"]):
            a["intact"] += 1

    print(f"{'arm':<11} {'budget':>6} {'chain tok':>10} {'intact':>12}  forms")
    print("-" * 72)
    rows = []
    for key in sorted(agg, key=lambda k: (k[0], k[1])):
        a = agg[key]
        pct = 100 * a["intact"] / a["n"]
        print(f"{key[0]:<11} {key[1]:>6} {a['tok'] / a['n']:>10.2f} "
              f"{a['intact']:>4}/{a['n']:<3} ({pct:>5.1f}%)  "
              f"hop1={a['form1']} hop2={a['form2']}")
        rows.append({
            "arm": key[0], "budget": key[1],
            "mean_chain_tokens": round(a["tok"] / a["n"], 2),
            "intact": a["intact"], "intact_pct": round(pct, 1),
            "forms_hop1": a["form1"], "forms_hop2": a["form2"],
        })

    out = HERE / "results_codec_cost"
    out.mkdir(exist_ok=True)
    path = out / "codec_guarantee.json"
    path.write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nwrote {path}")

    legacy = {r["budget"]: r for r in rows if r["arm"] == "legacy"}
    expect = {20: 0.0, 40: 0.0, 60: 40.0, 80: 100.0, 120: 100.0}
    bad = [b for b in BUDGETS if abs(legacy[b]["intact_pct"] - expect[b]) > 0.1]
    if bad:
        print(f"\nREGRESSION: legacy intact% differs from codec_chain.json at {bad}",
              file=sys.stderr)
        return 2
    print("legacy arm reproduces codec_chain.json (0/0/40/100/100)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
