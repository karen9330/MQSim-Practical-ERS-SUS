#!/usr/bin/env python3
"""
Make a "rare burst" variant of an MQSim ASCII trace (diagnostic only, NOT the authors' trace).

The trace time axis (column 1, ns, relative to the first line) is cut into windows of W ns. Each window is selected
independently with probability F, using numpy.random.default_rng(SEED).random(n_windows) < F (window m is selected when
draw m < F). Every request (read or write) whose arrival falls in a selected window gets the window start as its arrival.
Nothing else changes: device, LBA, size, type, line order, number of lines.

Order of requests with the same time: file order is kept (stable). MQSim reads one line at a time and registers the next
line's event only after the current one fired; events with equal time run in insertion order (EventTree appends), so tied
requests are submitted in file order. Arrivals stay non-decreasing: a selected window's requests move to the window start,
which is >= every earlier window's times and <= every later request.

usage: python3 scripts/trace/burst_trace.py <in.trace> <out.trace> --window-us 3000 --frac 0.01 --seed 20261209 \
           [--executed-lines N]   (N = lines MQSim will actually execute, e.g. 90% of the file; only used for the report)
Writes <out.trace> and <out.trace>.burst_report.txt (selected windows, burst sizes, affected requests).
"""
import argparse, hashlib, sys
import numpy as np

ap = argparse.ArgumentParser()
ap.add_argument('inp'); ap.add_argument('out')
ap.add_argument('--window-us', type=float, required=True)
ap.add_argument('--frac', type=float, required=True)
ap.add_argument('--seed', type=int, required=True)
ap.add_argument('--executed-lines', type=int, default=None)
a = ap.parse_args()
W = int(round(a.window_us * 1000))

# pass 1: times
t = np.loadtxt(a.inp, dtype=np.int64, usecols=[0])
n = len(t)
if np.any(np.diff(t) < 0):
    sys.exit('input trace times are not non-decreasing')
t0 = int(t[0]); win = (t - t0) // W; nwin = int(win[-1]) + 1
pick = np.random.default_rng(a.seed).random(nwin) < a.frac
sel = pick[win]
new_t = np.where(sel, t0 + win * W, t)
assert np.all(np.diff(new_t) >= 0)

# pass 2: rewrite only column 1, keep the rest of each line byte-for-byte
h_in, h_out = hashlib.sha256(), hashlib.sha256()
typ = np.empty(n, np.int8); sec = np.empty(n, np.int64)
with open(a.inp, 'rb') as fi, open(a.out, 'wb') as fo:
    for i, line in enumerate(fi):
        h_in.update(line)
        sp = line.index(b' ')
        rest = line[sp:]
        f = rest.split()
        sec[i] = int(f[2]); typ[i] = int(f[3])
        out = str(int(new_t[i])).encode() + rest
        h_out.update(out); fo.write(out)
assert i + 1 == n

# ASCII trace type column: 0 = write, 1 = read (IO_Flow_Trace_Based: ASCIITraceWriteCode)
ex = a.executed_lines or n
mask_ex = np.arange(n) < ex
lines = [f'input  {a.inp}  sha256 {h_in.hexdigest()}', f'output {a.out}  sha256 {h_out.hexdigest()}',
         f'window {a.window_us} us, frac {a.frac}, seed {a.seed}, rng numpy.random.default_rng(seed).random(n_windows) < frac',
         f'lines {n} (unchanged), total sectors {int(sec.sum())} (unchanged), windows {nwin}, selected windows {int(pick.sum())}',
         'tie order: file order (stable)']
for label, m0 in (('whole file', np.ones(n, bool)), (f'first {ex} lines (executed by MQSim)', mask_ex)):
    m = sel & m0; r = m & (typ == 1); w = m & (typ == 0)
    ids = np.unique(win[m])
    lines.append(f'{label}:')
    lines.append(f'  bursts (selected windows containing >=1 request): {len(ids)}')
    if len(ids):
        per = np.bincount(win[m], minlength=nwin)[ids]
        kr = np.bincount(win[r], weights=sec[r] * 512, minlength=nwin)[ids] / 1024
        kw = np.bincount(win[w], weights=sec[w] * 512, minlength=nwin)[ids] / 1024
        lines.append(f'  requests per burst: mean {per.mean():.1f}, max {per.max()}')
        lines.append(f'  read KB per burst : mean {kr.mean():.0f}, max {kr.max():.0f}')
        lines.append(f'  write KB per burst: mean {kw.mean():.0f}, max {kw.max():.0f}')
    nr, nw = ((typ == 1) & m0).sum(), ((typ == 0) & m0).sum()
    lines.append(f'  affected reads  {r.sum()} of {nr} ({100 * r.sum() / max(nr, 1):.3f}%)')
    lines.append(f'  affected writes {w.sum()} of {nw} ({100 * w.sum() / max(nw, 1):.3f}%)')
    moved = (t != new_t) & m0
    lines.append(f'  requests whose time changed {moved.sum()}; max shift {(t - new_t)[m0].max() / 1000:.1f} us')
open(a.out + '.burst_report.txt', 'w').write('\n'.join(lines) + '\n')
np.save(a.out + '.selected_windows.npy', np.flatnonzero(pick))
print('\n'.join(lines))
