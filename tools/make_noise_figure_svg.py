#!/usr/bin/env python3
"""Render fig10 (error propagation) as a dependency-free SVG.

The figure machine has no working numpy/matplotlib combination, and the claim
only needs a small two-panel line chart, so this emits SVG directly. The SVG
opens in any browser, embeds in PPT, and can be rasterised with headless Edge
if a PNG is required.

Panel A: decision flip rate vs injected signal error (primary cells).
Panel B: the harmful subset -- flips that actually lose the gold tool.
"""

import argparse
import csv
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKSPACE = HERE.parent

SERIES = [
    ("score", "retrieval score", "#2f6fb0"),
    ("token", "token estimate", "#d1495b"),
    ("rtt", "network RTT", "#2a9d8f"),
    ("util", "budget util", "#e0a13b"),
]

W, H = 1040, 660


def read_curve(path):
    rows = []
    with Path(path).open(encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r["subset"] != "primary":
                continue
            rows.append({
                "signal": r["signal"], "pct": int(r["pct"]), "n": int(r["n"]),
                "flip": float(r["decision_flip_rate"]),
                "lo": float(r["ci_low"]), "hi": float(r["ci_high"]),
                "harmful": float(r["harmful_rate"]),
            })
    return rows


def nice_max(v):
    for m in (0.02, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8):
        if v <= m:
            return m
    return 1.0


def panel(x, y, w, h, ymax, yticks, fmt, title, rows, field):
    out = [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="#ffffff" '
           f'stroke="#c9d1d9" stroke-width="1"/>']
    # horizontal grid + y ticks
    for t in yticks:
        py = y + h - (t / ymax) * h
        out.append(f'<line x1="{x}" y1="{py:.1f}" x2="{x + w}" y2="{py:.1f}" '
                   f'stroke="#eaeef2" stroke-width="1"/>')
        out.append(f'<text x="{x - 10}" y="{py + 4:.1f}" text-anchor="end" '
                   f'font-size="12" fill="#57606a">{fmt(t)}</text>')
    # x ticks (linear 0..50)
    for pct in (0, 10, 25, 50):
        px = x + (pct / 50.0) * w
        out.append(f'<line x1="{px:.1f}" y1="{y + h}" x2="{px:.1f}" y2="{y + h + 5}" '
                   f'stroke="#8b949e"/>')
        out.append(f'<text x="{px:.1f}" y="{y + h + 20}" text-anchor="middle" '
                   f'font-size="12" fill="#57606a">{pct}%</text>')
    out.append(f'<text x="{x + w / 2:.1f}" y="{y + h + 42}" text-anchor="middle" '
               f'font-size="13" fill="#24292f">injected signal error</text>')
    out.append(f'<text x="{x}" y="{y - 10}" font-size="14" font-weight="600" '
               f'fill="#24292f">{title}</text>')

    for sig, label, colour in SERIES:
        pts = sorted([r for r in rows if r["signal"] == sig], key=lambda r: r["pct"])
        if not pts:
            continue
        coords = []
        for r in pts:
            px = x + (r["pct"] / 50.0) * w
            py = y + h - (min(r[field], ymax) / ymax) * h
            coords.append((px, py, r))
        out.append('<polyline fill="none" stroke="%s" stroke-width="2" '
                   'points="%s"/>' % (colour, " ".join(f"{px:.1f},{py:.1f}"
                                                       for px, py, _ in coords)))
        for px, py, r in coords:
            if field == "flip":
                hi = y + h - (min(r["hi"], ymax) / ymax) * h
                lo = y + h - (min(r["lo"], ymax) / ymax) * h
                out.append(f'<line x1="{px:.1f}" y1="{lo:.1f}" x2="{px:.1f}" '
                           f'y2="{hi:.1f}" stroke="{colour}" stroke-width="1.2"/>')
                out.append(f'<line x1="{px - 4:.1f}" y1="{hi:.1f}" '
                           f'x2="{px + 4:.1f}" y2="{hi:.1f}" stroke="{colour}" '
                           f'stroke-width="1.2"/>')
                out.append(f'<line x1="{px - 4:.1f}" y1="{lo:.1f}" '
                           f'x2="{px + 4:.1f}" y2="{lo:.1f}" stroke="{colour}" '
                           f'stroke-width="1.2"/>')
            out.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="3.5" '
                       f'fill="{colour}"/>')
    return out


def main():
    ap = argparse.ArgumentParser(description="render fig10 error-propagation SVG")
    ap.add_argument("--curve", default=str(WORKSPACE / "experiments" / "results_noise"
                                          / "curve.csv"))
    # Kept next to the data it plots, not in paper/: the paper tree is
    # gitignored, so a figure stored there would not travel with the repo.
    ap.add_argument("--out", default=str(WORKSPACE / "experiments" / "results_noise"
                                        / "fig10_noise_propagation.svg"))
    args = ap.parse_args(sys.argv[1:])
    rows = read_curve(args.curve)
    if not rows:
        raise SystemExit(f"no primary rows in {args.curve}")

    flip_max = nice_max(max(r["flip"] for r in rows))
    harm_max = nice_max(max(r["harmful"] for r in rows))
    yt_flip = [flip_max * i / 5 for i in range(6)]
    yt_harm = [harm_max * i / 4 for i in range(5)]

    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
           f'viewBox="0 0 {W} {H}" font-family="Segoe UI, Helvetica, Arial, sans-serif">',
           f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
           f'<text x="60" y="34" font-size="18" font-weight="700" fill="#24292f">'
           f'Signal error vs scheduling-decision flips</text>',
           f'<text x="60" y="54" font-size="12" fill="#57606a">'
           f'primary cells, 20 seeds per level, 95% Wilson interval</text>']

    svg += panel(90, 90, 880, 300, flip_max, yt_flip,
                 lambda v: f"{v:.0%}" if v < 1 else "100%",
                 "A. Any decision change (route / message form / tool strategy / selected set)",
                 rows, "flip")
    svg += panel(90, 480, 880, 110, harm_max, yt_harm,
                 lambda v: f"{v:.1%}",
                 "B. Harmful flips only (the gold tool is lost)", rows, "harmful")

    # legend, top-right of panel A
    lx, ly = 640, 100
    for i, (sig, label, colour) in enumerate(SERIES):
        yy = ly + i * 18
        svg.append(f'<line x1="{lx}" y1="{yy}" x2="{lx + 22}" y2="{yy}" '
                   f'stroke="{colour}" stroke-width="2.5"/>')
        svg.append(f'<circle cx="{lx + 11}" cy="{yy}" r="3.5" fill="{colour}"/>')
        svg.append(f'<text x="{lx + 30}" y="{yy + 4}" font-size="12" '
                   f'fill="#24292f">{label}</text>')

    svg.append('</svg>')
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(svg) + "\n", encoding="utf-8")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
