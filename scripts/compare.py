#!/usr/bin/env python3
"""
Compare the tail latency of two result sets (e.g. before / after a fix) from their tail_latency.csv
(written by scripts/analysis.py).

Figure: read on top, write below; one column per percentile (99.9% / 99.99% / 99.999% / Max).
Two bars per scheme (A light, B dark) on a log axis, labeled with the change of B relative to A.

Usage:
  python scripts/compare.py --a runs/Fig4_FIO --b runs/Fig4_FIO_fixall \
         --labels "Original" "All fixes" --out runs/compare_fig4
Only schemes present in both sets are plotted, in --schemes order.
"""
import argparse
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

NAMES = {"BASE": "Baseline", "ES": "ES", "IES": "I-ES", "DES": "D-ES", "TES": "T-ES",
         "TESE": "T-ES(erase)", "IDEAL": "Ideal-ES"}
METRICS = ["99.9%", "99.99%", "99.999%", "Max"]
COLOR_A, COLOR_B = "#86b6ef", "#1c5cab"     # one hue: light = A, dark = B
INK, MUTED = "#0b0b0b", "#52514e"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--a", required=True, help="first result directory (with tail_latency.csv)")
    ap.add_argument("--b", required=True, help="second result directory (with tail_latency.csv)")
    ap.add_argument("--labels", nargs=2, default=["A", "B"], help="legend names of the two sets")
    ap.add_argument("--schemes", default="BASE ES IES DES TES IDEAL", help="schemes to plot, space separated")
    ap.add_argument("--title", default="", help="caption below the figure")
    ap.add_argument("--out", required=True, help="output name without extension (.png / .pdf / .csv)")
    args = ap.parse_args()

    a = pd.read_csv(os.path.join(args.a, "tail_latency.csv")).set_index(["scheme", "op"])
    b = pd.read_csv(os.path.join(args.b, "tail_latency.csv")).set_index(["scheme", "op"])
    schemes = [s for s in args.schemes.split() if (s, "read") in a.index and (s, "read") in b.index]

    rows = []
    for op in ("read", "write"):
        for s in schemes:
            r = {"scheme": s, "op": op, "count_a": a.loc[(s, op), "count"], "count_b": b.loc[(s, op), "count"]}
            for m in METRICS:
                r[f"{m}_a"], r[f"{m}_b"] = a.loc[(s, op), m], b.loc[(s, op), m]
                r[f"{m}_change%"] = round(100 * (r[f"{m}_b"] / r[f"{m}_a"] - 1), 1)
            rows.append(r)
    table = pd.DataFrame(rows)
    table.to_csv(args.out + ".csv", index=False)
    pd.set_option("display.width", 250)
    print(table.to_string(index=False))

    plt.rcParams.update({"font.size": 10, "axes.edgecolor": MUTED, "axes.labelcolor": INK,
                         "xtick.color": MUTED, "ytick.color": MUTED})
    fig, axes = plt.subplots(2, 4, figsize=(15, 6.6), sharey="row")
    x = range(len(schemes))
    w = 0.38
    for i, op in enumerate(("read", "write")):
        for j, m in enumerate(METRICS):
            ax = axes[i][j]
            va = [a.loc[(s, op), m] for s in schemes]
            vb = [b.loc[(s, op), m] for s in schemes]
            # small gap between the two bars
            ax.bar([k - w / 2 - 0.01 for k in x], va, w, color=COLOR_A, label=args.labels[0], zorder=2)
            ax.bar([k + w / 2 + 0.01 for k in x], vb, w, color=COLOR_B, label=args.labels[1], zorder=2)
            for k, (p, q) in enumerate(zip(va, vb)):
                ch = 100 * (q / p - 1)
                ax.text(k + w / 2 + 0.01, q * 1.08, f"{ch:+.0f}%", ha="center", va="bottom", fontsize=7.5, color=MUTED)
            ax.set_yscale("log")
            ax.set_xticks(list(x))
            ax.set_xticklabels([NAMES.get(s, s) for s in schemes], rotation=30, ha="right")
            ax.grid(axis="y", which="major", color="#d8d7d2", linewidth=0.6, zorder=0)
            ax.spines[["top", "right"]].set_visible(False)
            ax.tick_params(length=0)
            if i == 0:
                ax.set_title(m, color=INK)
            if j == 0:
                ax.set_ylabel(f"{op.capitalize()} latency (µs)")
        # one y range per row: half the minimum to 3x the maximum (room for the labels)
        vals = [v for m in METRICS for s in schemes for v in (a.loc[(s, op), m], b.loc[(s, op), m])]
        axes[i][0].set_ylim(min(vals) / 2, max(vals) * 3)
    handles, labels = axes[0][0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=2, frameon=False, bbox_to_anchor=(0.5, 1.0))
    if args.title:
        fig.text(0.5, 0.005, args.title, ha="center", va="bottom", color=MUTED)
    fig.tight_layout(rect=(0, 0.03, 1, 0.95))
    for ext in ("png", "pdf"):
        fig.savefig(f"{args.out}.{ext}", dpi=200)
    print(f"figure saved to {args.out}.png / .pdf, table {args.out}.csv")


if __name__ == "__main__":
    main()
