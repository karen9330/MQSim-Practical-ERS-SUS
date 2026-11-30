#!/usr/bin/env python3
"""
比較兩組結果的尾延遲（例如修正前 / 修正後），讀各自的 tail_latency.csv（scripts/analysis.py 產生）

圖：上排 read、下排 write；每欄一個百分位數（99.9% / 99.99% / 99.999% / Max）
    x 軸是方案，每個方案兩根長條（A 淺色、B 深色），y 軸對數，長條上標 B 相對 A 的變化

用法：
  python scripts/compare.py --a runs/fig4 --b runs/fio/fio_fixall_dbg \
         --labels "Original" "All fixes (FIXALL)" --out runs/fio/compare_fig4_vs_fixall
  只畫兩組都有的方案，順序依 --schemes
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
COLOR_A, COLOR_B = "#86b6ef", "#1c5cab"     # 同一色相：淺 = 前，深 = 後
INK, MUTED = "#0b0b0b", "#52514e"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--a", required=True, help="第一組結果目錄（含 tail_latency.csv）")
    ap.add_argument("--b", required=True, help="第二組結果目錄（含 tail_latency.csv）")
    ap.add_argument("--labels", nargs=2, default=["A", "B"], help="兩組的圖例名稱")
    ap.add_argument("--schemes", default="BASE ES IES DES TES IDEAL", help="要畫的方案，空白分隔")
    ap.add_argument("--title", default="", help="圖下方的說明文字")
    ap.add_argument("--out", required=True, help="輸出檔名（不含副檔名），會產生 .png / .pdf / .csv")
    args = ap.parse_args()

    a = pd.read_csv(os.path.join(args.a, "tail_latency.csv")).set_index(["scheme", "op"])
    b = pd.read_csv(os.path.join(args.b, "tail_latency.csv")).set_index(["scheme", "op"])
    schemes = [s for s in args.schemes.split() if (s, "read") in a.index and (s, "read") in b.index]

    # 數值表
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
            # 兩根長條之間留 2px 的空隙（以資料座標近似：寬度略小於半格）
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
        # 每一排用同一個 y 範圍：最小值的一半到最大值的 3 倍（留空間給百分比標籤）
        vals = [v for m in METRICS for s in schemes for v in (a.loc[(s, op), m], b.loc[(s, op), m])]
        axes[i][0].set_ylim(min(vals) / 2, max(vals) * 3)
    handles, labels = axes[0][0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=2, frameon=False, bbox_to_anchor=(0.5, 1.0))
    if args.title:
        fig.text(0.5, 0.005, args.title, ha="center", va="bottom", color=MUTED)
    fig.tight_layout(rect=(0, 0.03, 1, 0.95))
    for ext in ("png", "pdf"):
        fig.savefig(f"{args.out}.{ext}", dpi=200)
    print(f"圖已存到 {args.out}.png / .pdf，數值表 {args.out}.csv")


if __name__ == "__main__":
    main()
