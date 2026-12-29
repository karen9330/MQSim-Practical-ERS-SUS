#!/usr/bin/env python3
"""
Tail-latency analysis for Fig 4 / Fig 6: read and write 99.9% / 99.99% / 99.999% / Max per scheme,
plotted in the layout of the paper's figures.

Input:  <dir>/<scheme>/<WL>.IO_Flow.No_0.log_read / _write (WL is auto-detected, or set with --wl).
        Columns: completion (us), latency (us), size (sectors), LBA, arrival (ns), enqueue (ns).
Method: logs are read in chunks into a latency histogram; percentiles use nearest rank.
        Histograms are cached in <dir>/cache/ and recomputed when a log changes.
Output: <dir>/tail_latency.csv and <dir>/<dirname>_tail_latency.png / .pdf

Usage:
  python scripts/analysis.py --dir runs/Fig4_FIO
  python scripts/analysis.py --dir runs/Fig6_TPC-C --schemes "BASE ESP IES DES TES IDEAL" --title "TPC-C"
  --skip N              drop requests completed in the first N seconds
  --lat-from-enqueue    latency = completion - enqueue time (needed when Relay_Count > 1)
  --pcts "95 99 99.9"   other percentiles (output names get a _p<pcts> suffix)
"""
import argparse
import os
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)   # repo root (this file is in scripts/)
WL = None          # set in main() (--wl or auto-detected)
SCHEMES = ["BASE", "ES", "IES", "DES", "TES", "IDEAL"]
LABELS = {
    "BASE": "Baseline", "ES": "ES", "IES": "I-ES",
    "DES": "D-ES", "TES": "T-ES", "IDEAL": "Ideal-ES",
    "TESE_64": "T-ES(erase, 64ms)",
    "TESE": "T-ES(erase, 64ms)",
    "TES16": "T-ES(16ms)",
    "ESP": "ES",
    "RWB": "Ideal-ES (R/W burst)",
    "LTES": "Local T-ES(64ms)",
    "PA60": "PA-TES(60%)",
    "PA70": "PA-TES(70%)",
    "PA80": "PA-TES(80%)",
    "PA90": "PA-TES(90%)"
}
PCTS = [0.999, 0.9999, 0.99999]
PCT_NAMES = ["99.9%", "99.99%", "99.999%"]
CHUNK = 10_000_000


def log_path(root, scheme, op):
    return os.path.join(root, scheme, f"{WL}.IO_Flow.No_0.log_{op}")


def detect_wl(root, scheme):
    d = os.path.join(root, scheme)
    names = [f[:-len(".IO_Flow.No_0.log_read")] for f in os.listdir(d) if f.endswith(".IO_Flow.No_0.log_read")]
    if len(names) != 1:
        sys.exit(f"!! Cannot detect the workload name in {d} (found {names}); use --wl")
    return names[0]


def build_hist(path, skip_us, from_enqueue=False):
    """Return hist, where hist[v] = number of requests with latency v us"""
    if from_enqueue:
        usecols = [0, 5]
    else:
        usecols = [0, 1] if skip_us > 0 else [1]
    hist = np.zeros(1, dtype=np.int64)
    reader = pd.read_csv(path, sep=r"\s+", header=None, usecols=usecols,
                         dtype=np.int64, chunksize=CHUNK, engine="c")
    for chunk in reader:
        if from_enqueue:
            lat = np.maximum(chunk[0].to_numpy() - chunk[5].to_numpy() // 1000, 0)
        else:
            lat = chunk[1].to_numpy()
        if skip_us > 0:
            lat = lat[chunk[0].to_numpy() >= skip_us]
        if lat.size == 0:
            continue
        h = np.bincount(lat)
        if h.size > hist.size:
            h[:hist.size] += hist
            hist = h
        else:
            hist[:h.size] += h
    return hist


def cache_path(root, scheme, op, skip_s, from_enqueue):
    tag = "_enq" if from_enqueue else ""
    return os.path.join(root, "cache", f"hist_{scheme}_{op}_skip{skip_s:g}{tag}.npz")


def load_hist(job):
    root, scheme, op, skip_s, recompute, wl, from_enqueue = job
    global WL
    WL = wl                                     # also needed in worker processes
    path = log_path(root, scheme, op)
    cache = cache_path(root, scheme, op, skip_s, from_enqueue)
    if not os.path.exists(path):
        # log moved away, only the cache is left (main() checked that it exists)
        return scheme, op, np.load(cache)["hist"], "cache, no log"
    st = os.stat(path)
    os.makedirs(os.path.dirname(cache), exist_ok=True)

    if not recompute and os.path.exists(cache):
        c = np.load(cache)
        if int(c["size"]) == st.st_size and float(c["mtime"]) == st.st_mtime:
            return scheme, op, c["hist"], "cache"

    t0 = time.time()
    hist = build_hist(path, int(skip_s * 1_000_000), from_enqueue)
    np.savez(cache, hist=hist, size=st.st_size, mtime=st.st_mtime)
    return scheme, op, hist, f"{time.time() - t0:.0f}s"


def parse_pcts(s):
    """'95 99 99.9' -> ([0.95, 0.99, 0.999], ['95%', '99%', '99.9%'])"""
    vals = [float(x) for x in s.replace(",", " ").split()]
    if not vals or any(not (0 < v < 100) for v in vals):
        sys.exit("!! --pcts needs numbers between 0 and 100, e.g. \"95 99 99.9\"")
    return [v / 100 for v in vals], [f"{v:g}%" for v in vals]


def tail_stats(hist):
    n = int(hist.sum())
    cum = np.cumsum(hist)
    # nearest rank: first position where cum >= p*n
    pct = [int(np.searchsorted(cum, p * n, side="left")) for p in PCTS]
    mx = int(np.flatnonzero(hist)[-1])
    mean = float((np.arange(hist.size) * hist).sum() / n)
    return n, mean, pct, mx


def stdout_dnf(root, scheme):
    """Return the failure line if stdout.txt reports an ACT stress-test failure, else None"""
    try:
        with open(os.path.join(root, scheme, "stdout.txt"), errors="replace") as f:
            for line in f:
                if "Stress Test Fail" in line:
                    return line.strip()[:120]
    except OSError:
        pass
    return None


def stdout_counters(root, scheme):
    """Erase-suspension counters from stdout.txt"""
    out = {}
    try:
        txt = open(os.path.join(root, scheme, "stdout.txt"), errors="replace").read()
    except OSError:
        return out
    for key in ("gnERSCancelCount", "gnDefERSCount", "gnTotalERSCount"):
        m = re.search(rf"{key}:\s*(\d+)", txt)
        if m:
            out[key] = int(m.group(1))
    return out


# Fixed y ranges (us) per figure, following the paper: (low, high); high None = next power of 10.
# Fig 6 write starts at 10 (paper: 100) because most write latencies are below 100 us.
# notes: label for bars clipped at the top, (scheme, op) -> (text, min, max of the clipped values);
#        clipped values outside that range are not labeled and a warning is printed.
FIG_PRESETS = {
    "fig4": {"read": (100, 10_000), "write": (100, 100_000), "notes": {}},
    "fig5": {"read": (10, 10_000), "write": (10, 10_000), "notes": {}},
    "fig6": {"read": (100, 10_000), "write": (10, 100_000),
             "notes": {("IES", "read"): ("> 20 ms", 20_000, None), ("IES", "write"): ("≈ 4 s", 3_500_000, 4_500_000)}},
}
DEFAULT_PRESET = {"read": (100, None), "write": (100, None), "notes": {}}   # other workloads


def figure_of(wl):
    """Which figure a workload belongs to: WL_tpcc = Fig 6; the FIO XML = Fig 4 (Fig 5 with 95/99/99.9)"""
    if wl == "WL_tpcc":
        return "fig6"
    if wl == "WL_FIO_RND_4KB_Mixed_QD16":
        return "fig5" if PCT_NAMES == ["95%", "99%", "99.9%"] else "fig4"
    return None


def plot(df, schemes, out_base, title, show_max=True, preset=DEFAULT_PRESET, dnf=()):
    """Paper layout: one column wide (3.33 x 1.1 in), legend on top, log y axis with 100 / 1000 / 10000 ticks,
    light horizontal grid, (a)(b) captions below. The title is only printed, not drawn.
    Schemes in dnf are drawn as light bars up to the top with a vertical "Did not finish"."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import to_rgba
    from matplotlib.ticker import FixedLocator, NullLocator, FuncFormatter

    plt.rcParams.update({"font.family": ["Arial", "Helvetica", "DejaVu Sans"], "font.size": 6.5,
                         "pdf.fonttype": 42, "axes.linewidth": 0.5})
    cols = PCT_NAMES + (["Max"] if show_max else [])
    ticklabels = [c if c != "Max" else "Max." for c in cols]
    palette = ["#4c4c4c", "#e07b39", "#3b75af", "#519e3e",
               "#c03d3e", "#8d69b8", "#d4a017", "#4fb3bf"]
    scheme_colors = {
        "BASE": "#4c4c4c",
        "ES": "#e07b39",
        "ESP": "#e07b39",
        "IES": "#3b75af",
        "DES": "#519e3e",
        "TES": "#c03d3e",
        "IDEAL": "#8d69b8",
        "PA60": "#d4a017",
        "PA70": "#4fb3bf",
        "PA80": "#d97bb0",
        "PA90": "#8c8c8c"
    }
    colors = [scheme_colors.get(s, palette[i % len(palette)])
              for i, s in enumerate(schemes)]
    fig, axes = plt.subplots(1, 2, figsize=(3.33, 1.12))
    x = np.arange(len(cols))
    group = 0.84
    w = group / len(schemes)

    for ax, op, sub in zip(axes, ["read", "write"], ["(a) Read tail latency", "(b) Write tail latency"]):
        lo, hi = preset[op]
        d = df[df["op"] == op].set_index("scheme")
        # bars below the low limit are not shown; DNF schemes have no values and do not set the top
        ok_schemes = [s for s in schemes if s not in dnf]
        v = d.loc[ok_schemes, cols].to_numpy(dtype=float) if ok_schemes else np.zeros(0)
        v = v[v > 0]
        top = hi if hi else (max(lo * 10, 10 ** np.ceil(np.log10(v.max() * 1.05))) if v.size else lo * 10)
        for i, s in enumerate(schemes):
            xs = x - group / 2 + w * (i + 0.5)
            if s in dnf:
                ax.bar(xs, np.full(len(cols), top), w, label=LABELS.get(s, s),
                       color=to_rgba(colors[i % len(colors)], 0.25), edgecolor="black", linewidth=0.35, zorder=3)
                continue
            vals = d.loc[s, cols].to_numpy(dtype=float)
            shown = np.minimum(vals, hi) if hi else vals
            ax.bar(xs, shown, w, label=LABELS.get(s, s),
                   color=colors[i % len(colors)], edgecolor="black", linewidth=0.35, zorder=3)
            clipped = vals[vals > hi] if hi else vals[:0]
            if clipped.size:
                # bars above the top are clipped; only schemes listed in FIG_PRESETS notes get a label above them
                note = preset["notes"].get((s, op))
                ok = note is not None and clipped.min() >= note[1] and (note[2] is None or clipped.max() <= note[2])
                if ok:
                    for xv, v in zip(xs, vals):
                        if v > hi:
                            ax.text(xv, hi * 1.06, note[0], ha="center", va="bottom", fontsize=4.2, color="black",
                                    clip_on=False, zorder=4)
        # adjacent DNF schemes share one "Did not finish" per group, centered on them
        runs, cur = [], []
        for i, s in enumerate(schemes):
            if s in dnf:
                cur.append(i)
            elif cur:
                runs.append(cur)
                cur = []
        if cur:
            runs.append(cur)
        for r in runs:
            off = -group / 2 + w * ((r[0] + r[-1]) / 2 + 0.5)
            for xc in x + off:
                ax.text(xc, np.sqrt(lo * top), "Did not finish", rotation=90, ha="center", va="center",
                        fontsize=4.2, color="#333333", zorder=4)
        ax.set_yscale("log")
        ax.set_ylim(lo, top)
        decades = [10 ** k for k in range(int(round(np.log10(lo))), int(round(np.log10(top))) + 1)]
        ax.yaxis.set_major_locator(FixedLocator(decades))
        ax.yaxis.set_minor_locator(NullLocator())
        ax.yaxis.set_major_formatter(FuncFormatter(lambda val, _: f"{int(round(val))}"))
        ax.set_xticks(x)
        ax.set_xticklabels(ticklabels)
        ax.tick_params(axis="both", length=0, pad=1.5, labelsize=5.8)
        ax.tick_params(axis="x", labelsize=5.2)
        ax.set_xlabel(sub, fontsize=8.5, labelpad=1.5)
        ax.grid(axis="y", which="major", color="#d0d0d0", linewidth=0.5, zorder=0)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color("#a0a0a0")
        ax.set_xlim(-0.5, len(cols) - 0.5)
    axes[0].set_ylabel("Latency (µs)", fontsize=7, labelpad=1)

    # place the two panels from the measured tick-label widths so long ticks never push the y label out
    fig.canvas.draw()
    rend = fig.canvas.get_renderer()
    fw = fig.bbox.width
    def ytick_w(ax):
        return max(t.get_window_extent(rend).width for t in ax.get_yticklabels() if t.get_text()) / fw
    ylab_w = axes[0].yaxis.label.get_window_extent(rend).width / fw
    left = ylab_w + ytick_w(axes[0]) + 0.025
    gap = ytick_w(axes[1]) + 0.04
    right = 0.995
    pw = (right - left - gap) / 2
    b, h = 0.30, 0.50
    axes[0].set_position([left, b, pw, h])
    axes[1].set_position([left + pw + gap, b, pw, h])

    handles, labels = axes[0].get_legend_handles_labels()
    many = len(schemes) > 6                                       # smaller legend for 7+ schemes
    fig.legend(handles, labels, loc="upper center", bbox_to_anchor=((left + right) / 2, 1.0), ncol=len(schemes), frameon=False,
               fontsize=5.3 if many else 6.5, handlelength=0.8, handleheight=0.8, handletextpad=0.25,
               columnspacing=0.45 if many else 0.8, borderaxespad=0.1)
    for ext in ("png", "pdf"):
        fig.savefig(f"{out_base}.{ext}", dpi=300)
    print(f"figure saved to {out_base}.png / .pdf ({title})")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", default=os.path.join(ROOT, "runs", "fig4"), help="directory with one subdirectory per scheme")
    ap.add_argument("--wl", default="", help="workload name (log file prefix); auto-detected by default")
    ap.add_argument("--title", default="", help="title printed with the figure path")
    ap.add_argument("--schemes", default=" ".join(SCHEMES), help="schemes to analyze, space separated")
    ap.add_argument("--skip", type=float, default=0.0, help="drop requests completed in the first N seconds")
    ap.add_argument("--jobs", type=int, default=2, help="logs read in parallel, default 2")
    ap.add_argument("--recompute", action="store_true", help="ignore the cache and reread the logs")
    ap.add_argument("--lat-from-enqueue", action="store_true",
                    help="latency = completion - enqueue time (needed for trace replay with Relay_Count > 1)")
    ap.add_argument("--pcts", default="99.9 99.99 99.999",
                    help="percentiles, default \"99.9 99.99 99.999\"; other values add _p<pcts> to output names")
    ap.add_argument("--no-max", action="store_true", help="do not plot Max (the CSV keeps it)")
    ap.add_argument("--dnf", default="",
                    help="schemes to mark as Did not finish without logs; schemes whose stdout.txt has "
                         "\"Stress Test Fail\" are marked automatically")
    args = ap.parse_args()

    global PCTS, PCT_NAMES
    PCTS, PCT_NAMES = parse_pcts(args.pcts)
    pct_tag = "" if PCT_NAMES == ["99.9%", "99.99%", "99.999%"] else "_p" + "-".join(n.rstrip("%") for n in PCT_NAMES)

    root = os.path.abspath(args.dir)
    schemes = args.schemes.split()
    dnf = {s: "--dnf" for s in args.dnf.split()}
    for s in schemes:
        if s not in dnf:
            reason = stdout_dnf(root, s)
            if reason:
                dnf[s] = reason
    unknown = [s for s in dnf if s not in schemes]
    if unknown:
        sys.exit(f"!! --dnf schemes {unknown} are not in --schemes")
    done = [s for s in schemes if s not in dnf]
    if not done:
        sys.exit("!! Every scheme is DNF; nothing to plot")
    for s, reason in dnf.items():
        print(f"  {s}: Did not finish ({reason})")
    global WL
    # detect the workload from the first scheme that still has logs
    WL = args.wl or detect_wl(root, next((s for s in done if os.path.isdir(os.path.join(root, s)) and any(
        f.endswith(".IO_Flow.No_0.log_read") for f in os.listdir(os.path.join(root, s)))), done[0]))
    print(f"workload: {WL}")
    for s in done:
        for op in ("read", "write"):
            if not os.path.exists(log_path(root, s, op)):
                if args.recompute or not os.path.exists(cache_path(root, s, op, args.skip, args.lat_from_enqueue)):
                    sys.exit(f"!! {log_path(root, s, op)} not found (and no usable cache)")
                print(f"  note: {s} {op} log is missing, using the cache")

    jobs = [(root, s, op, args.skip, args.recompute, WL, args.lat_from_enqueue) for s in done for op in ("read", "write")]
    print(f"reading {len(jobs)} logs ({args.jobs} at a time, skip = {args.skip:g} s) ...")
    hists = {}
    with ProcessPoolExecutor(max_workers=args.jobs) as ex:
        for s, op, h, how in ex.map(load_hist, jobs):
            hists[(s, op)] = h
            print(f"  {s:6s} {op:5s} done ({how})")
            sys.stdout.flush()

    rows = []
    for s in schemes:
        cnt = stdout_counters(root, s)
        for op in ("read", "write"):
            if s in dnf:
                # DNF: no percentiles (the log only covers the part before the failure)
                row = {"scheme": s, "op": op, "count": np.nan, "mean": np.nan}
                row.update({c: np.nan for c in PCT_NAMES + ["Max"]})
            else:
                n, mean, pct, mx = tail_stats(hists[(s, op)])
                row = {"scheme": s, "op": op, "count": n, "mean": round(mean, 1)}
                row.update(dict(zip(PCT_NAMES, pct)))
                row["Max"] = mx
            row["dnf"] = dnf.get(s, "")
            row.update(cnt)
            rows.append(row)
    df = pd.DataFrame(rows)

    suffix = ("" if args.skip == 0 else f"_skip{args.skip:g}") + pct_tag
    csv = os.path.join(root, f"tail_latency{suffix}.csv")
    df.to_csv(csv, index=False)

    pd.set_option("display.width", 200)
    print("\nTail latency (us):")
    print(df[["scheme", "op", "count", "mean"] + PCT_NAMES + ["Max"]].to_string(index=False))
    print("\nstdout counters:")
    print(df[df["op"] == "read"].drop(columns=["op", "count", "mean", "dnf"] + PCT_NAMES + ["Max"])
          .to_string(index=False))
    print(f"\ntable saved to {csv}")

    if args.title:
        title = args.title
    elif WL == "WL_FIO_RND_4KB_Mixed_QD16":
        title = "4KB random, 70% read, QD16"
    else:
        title = WL
    if args.skip:
        title += f" (skip first {args.skip:g}s)"
    fig = figure_of(WL)
    print(f"y range: {fig or 'other workload (low 100, high auto)'}")
    plot(df, schemes, os.path.join(root, f"{os.path.basename(root)}_tail_latency{suffix}"), title, show_max=not args.no_max,
         preset=FIG_PRESETS.get(fig, DEFAULT_PRESET), dnf=set(dnf))


if __name__ == "__main__":
    main()
