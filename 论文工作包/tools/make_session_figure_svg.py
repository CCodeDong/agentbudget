#!/usr/bin/env python3
"""Render fig11 (session budget carry-over) as a dependency-free SVG.

Reads only `experiments/results_session/trajectory.csv`, so the figure can be
regenerated without re-running the experiment.

A. utilisation trajectory by capacity (carry), with the reset baseline and the
   scheduler's internal thresholds drawn as reference lines;
B. per-step success rate for the same cells;
C. decision mix for the tightest capacity: eager injection, structured form
   and cloud routing switching off as the ledger drains.
"""

import argparse
import csv
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKSPACE = HERE.parent
W, H = 1100, 1160

COLORS = {8000: "#d1495b", 16000: "#2f6fb0", 64000: "#2a9d8f"}
DASH = {}


def load(path):
    rows = []
    with Path(path).open(encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if abs(float(r["start_util"]) - 0.25) > 1e-9:
                continue
            rows.append({
                "arm": r["arm"], "mode": r["mode"], "cap": int(r["token_cap"]),
                "k": int(r["top_k"]), "step": int(r["step"]),
                "util": float(r["mean_util_before"]),
                "succ": float(r["success_rate"]),
                "eager": float(r["eager_rate"]),
                "structured": float(r["structured_rate"]),
                "cloud": float(r["cloud_rate"]),
            })
    return rows


def panel(x, y, w, h, ymax, yticks, fmt, title, series, refs=()):
    out = [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="#ffffff" '
           f'stroke="#c9d1d9"/>']
    for t in yticks:
        py = y + h - (t / ymax) * h
        out.append(f'<line x1="{x}" y1="{py:.1f}" x2="{x+w}" y2="{py:.1f}" '
                   f'stroke="#eaeef2"/>')
        out.append(f'<text x="{x-10}" y="{py+4:.1f}" text-anchor="end" font-size="12" '
                   f'fill="#57606a">{fmt(t)}</text>')
    for val, label in refs:
        py = y + h - (val / ymax) * h
        out.append(f'<line x1="{x}" y1="{py:.1f}" x2="{x+w}" y2="{py:.1f}" '
                   f'stroke="#b6bec6" stroke-dasharray="4 4"/>')
        out.append(f'<text x="{x+w-4}" y="{py-3:.1f}" text-anchor="end" font-size="10" '
                   f'fill="#8b949e">{label}</text>')
    steps = [1, 5, 10, 15, 20, 25, 30]
    for s in steps:
        px = x + (s / 30.0) * w
        out.append(f'<line x1="{px:.1f}" y1="{y+h}" x2="{px:.1f}" y2="{y+h+5}" '
                   f'stroke="#8b949e"/>')
        out.append(f'<text x="{px:.1f}" y="{y+h+20}" text-anchor="middle" '
                   f'font-size="12" fill="#57606a">{s}</text>')
    out.append(f'<text x="{x+w/2:.1f}" y="{y+h+42}" text-anchor="middle" font-size="13" '
               f'fill="#24292f">session step</text>')
    out.append(f'<text x="{x}" y="{y-10}" font-size="14" font-weight="600" '
               f'fill="#24292f">{title}</text>')
    for label, colour, pts, dashed in series:
        if not pts:
            continue
        coords = " ".join(f"{x+(s/30.0)*w:.1f},{y+h-(min(v,ymax)/ymax)*h:.1f}"
                          for s, v in pts)
        dash = ' stroke-dasharray="5 4"' if dashed else ""
        out.append(f'<polyline fill="none" stroke="{colour}" stroke-width="2" '
                   f'points="{coords}"{dash}/>')
    return out


def legend(x, y, entries):
    out = []
    for i, (label, colour, dashed) in enumerate(entries):
        yy = y + i * 18
        dash = ' stroke-dasharray="5 4"' if dashed else ""
        out.append(f'<line x1="{x}" y1="{yy}" x2="{x+22}" y2="{yy}" '
                   f'stroke="{colour}" stroke-width="2.5"{dash}/>')
        out.append(f'<text x="{x+30}" y="{yy+4}" font-size="12" fill="#24292f">{label}</text>')
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trajectory", default=str(WORKSPACE / "experiments"
                                                / "results_session" / "trajectory.csv"))
    ap.add_argument("--out", default=str(WORKSPACE / "experiments" / "results_session"
                                         / "fig11_session_carryover.svg"))
    args = ap.parse_args(sys.argv[1:])
    rows = load(args.trajectory)

    def series(arm, cap, k, field):
        pts = sorted([(r["step"], r[field]) for r in rows
                      if r["arm"] == arm and r["mode"] == "budget"
                      and r["cap"] == cap and r["k"] == k],
                     key=lambda p: p[0])
        return pts

    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
           f'viewBox="0 0 {W} {H}" font-family="Segoe UI, Helvetica, Arial, sans-serif">',
           f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
           '<text x="60" y="34" font-size="18" font-weight="700" fill="#24292f">'
           'Session-level budget carry-over</text>',
           '<text x="60" y="54" font-size="12" fill="#57606a">'
           'start util 0.25, score-driven k (topK=-50), 5 task orders pooled</text>']

    # A. utilisation
    ser = []
    for cap in (8000, 16000, 64000):
        ser.append((f"cap {cap} carry", COLORS[cap], series("carry", cap, -50, "util"), False))
    reset_util = series("reset", 8000, -50, "util")
    ser.append(("reset (fixed)", "#8b949e", reset_util, True))
    svg += panel(90, 100, 900, 280, 1.0, [0, 0.2, 0.4, 0.6, 0.8, 1.0],
                 lambda v: f"{v:.0%}",
                 "A. Token utilisation before each step",
                 ser, refs=[(0.3, "0.3 form"), (0.5, "0.5 eager gate"),
                            (0.6, "0.6 structured"), (0.8, "0.8 cloud")])
    svg += legend(700, 112, [(f"cap {c}", COLORS[c], False) for c in (8000, 16000, 64000)]
                  + [("reset", "#8b949e", True)])

    # B. success -- score-driven k stays flat, budget-driven k loses tools
    ser = []
    for cap in (8000, 16000):
        ser.append((f"cap {cap} k=-50", COLORS[cap],
                    series("carry", cap, -50, "succ"), False))
        ser.append((f"cap {cap} k=0", COLORS[cap],
                    series("carry", cap, 0, "succ"), True))
    ser.append(("reset", "#8b949e", series("reset", 8000, -50, "succ"), True))
    svg += panel(90, 470, 900, 280, 1.0, [0, 0.25, 0.5, 0.75, 1.0],
                 lambda v: f"{v:.0%}", "B. Success rate per step", ser)
    svg += legend(640, 482, [("solid = k=-50", "#57606a", False),
                             ("dashed = k=0 / reset", "#57606a", True)])

    # C. decision mix at the tight capacity
    ser = [
        ("eager injection", "#d1495b", series("carry", 8000, -50, "eager"), False),
        ("structured form", "#2f6fb0", series("carry", 8000, -50, "structured"), False),
        ("cloud route", "#e0a13b", series("carry", 8000, -50, "cloud"), False),
    ]
    svg += panel(90, 840, 900, 260, 1.0, [0, 0.25, 0.5, 0.75, 1.0],
                 lambda v: f"{v:.0%}",
                 "C. Decision mix, cap 8000 (share of orders at that step)", ser)
    svg += legend(700, 852, [(l, c, False) for l, c, _, _ in ser])

    svg.append("</svg>")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(svg) + "\n", encoding="utf-8")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
