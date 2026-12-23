#!/usr/bin/env python3
"""
Read copies + bursts on the ORIGINAL requests, with a separate (longer) gathering time for WRITES (diagnostic only, NOT the authors' trace).

Same construction as copies_origburst.py except how original WRITES are moved:
  - windows: the original time axis is cut into W = window-us windows; window m is selected when
    numpy.random.default_rng(SEED).random(nwin)[m] < FRAC (identical to burst_trace.py, so the same windows are selected);
  - original READS whose arrival is in a selected window [s, s+W) move to s (as before);
  - original WRITES whose arrival is in [s, s+Ww) of a selected window start s move to s; when several selected windows qualify,
    the earliest one is used (Ww = write-window-us >= W). With Ww == W this is exactly burst_trace.py;
  - the (m-1) copies of every read stay at (t_orig + j*floor(span/m)) mod span from the ORIGINAL times (never moved);
  - all lines are merged by (time, originals before copies, copy index, original line order), stably.
Moved writes can pass reads that are not moved, so original lines may change order locally. MQSim executes the first int(0.9*N')
lines; copies after the last executed original are dropped/added so that exactly the original lines 0..E-1 (E = int(0.9*N)) and the
copies before them execute. Aborts if an original line >= E would land before an executed original line.

Checks (any failure aborts):
  - with Ww == W the original times equal the given burst-only trace (same windows as burst_trace.py)
  - originals: every original line appears once with only its time changed; reads at their burst-only times; executed originals = 0..E-1
  - executed writes: same multiset of (device, LBA, size) as the burst-only trace; every write moved by at most Ww and never later
  - copies: identical placement to the given read-copy trace (re-built here and compared by sha256 when --check-rdcopy is given)
  - preconditioning inputs: distinct (type, LBA, size) and int(total sectors / lines) identical to the original
usage: python3 scripts/trace/writeburst_origburst.py <orig.trace> <burst.trace> <out.trace> --m 4 --window-us 3000 --write-window-us 9000 \
           --frac 0.01 --seed 20261209 [--percent 90] [--check-rdcopy <readcopy.trace>] [--expect-sha <sha256 of out>]
"""
import argparse, hashlib, sys
import numpy as np, pandas as pd

ap = argparse.ArgumentParser()
ap.add_argument('orig'); ap.add_argument('burst'); ap.add_argument('out')
ap.add_argument('--m', type=int, required=True); ap.add_argument('--percent', type=int, default=90)
ap.add_argument('--window-us', type=float, required=True); ap.add_argument('--write-window-us', type=float, required=True)
ap.add_argument('--frac', type=float, required=True); ap.add_argument('--seed', type=int, required=True)
ap.add_argument('--check-rdcopy', default=None); ap.add_argument('--expect-sha', default=None)
a = ap.parse_args()
def executed(n): return int((float(a.percent) / 100) * n)
rd_csv = lambda p: pd.read_csv(p, sep=' ', header=None, names=['t', 'dev', 'lba', 'sec', 'typ'], dtype=np.int64, engine='c')
def sha(p): h = hashlib.sha256(); f = open(p, 'rb'); [h.update(c) for c in iter(lambda: f.read(1 << 24), b'')]; return h.hexdigest()
W = int(round(a.window_us * 1000)); Ww = int(round(a.write_window_us * 1000))
if Ww < W: sys.exit('write window must be >= window')

o = rd_csv(a.orig); b = rd_csv(a.burst); N = len(o)
if len(b) != N or not o[['dev', 'lba', 'sec', 'typ']].equals(b[['dev', 'lba', 'sec', 'typ']]): sys.exit('burst trace is not the original with only times changed')
t_o = o.t.values; typ = o.typ.values
if np.any(np.diff(t_o) < 0): sys.exit('original times are not non-decreasing')
span = int(t_o[-1]); E = executed(N); rd = np.flatnonzero(typ == 1); wr = np.flatnonzero(typ == 0)

# window selection (burst_trace.py)
t0 = int(t_o[0]); win = (t_o - t0) // W; nwin = int(win[-1]) + 1
pick = np.random.default_rng(a.seed).random(nwin) < a.frac
starts = t0 + np.flatnonzero(pick).astype(np.int64) * W                   # sorted selected window starts
t_w = np.where(pick[win], t0 + win * W, t_o)                               # W-window rule for every line (= burst_trace.py)
if not np.array_equal(t_w, b.t.values): sys.exit('window selection does not reproduce the burst-only trace')
t_n = t_w.copy()
# writes: earliest selected start s with s <= t < s + Ww
tw = t_o[wr]; k = np.searchsorted(starts, tw - Ww, side='right')           # first start > t - Ww
ok = (k < len(starts)) & (starts[np.minimum(k, len(starts) - 1)] <= tw)
t_n[wr[ok]] = starts[k[ok]]
dw = t_o[wr] - t_n[wr]
assert (dw >= 0).all() and (dw < Ww).all()
assert np.array_equal(t_n[rd], b.t.values[rd])                             # reads exactly at burst-only times

def build(t_orig_lines):
    parts = [pd.DataFrame({'t': t_orig_lines, 'kind': 0, 'j': 0, 'src': np.arange(N)})]
    for j in range(1, a.m):
        parts.append(pd.DataFrame({'t': (t_o[rd] + j * (span // a.m)) % span, 'kind': 1, 'j': j, 'src': rd}))
    M = pd.concat(parts, ignore_index=True).sort_values(['t', 'kind', 'j', 'src'], kind='stable', ignore_index=True)
    orig = M.kind.values == 0; src = M.src.values
    pos_ex = np.flatnonzero(orig & (src < E)); P = int(pos_ex[-1]) + 1      # cut just after the last executed original
    if (orig[:P] & (src[:P] >= E)).any(): sys.exit('a non-executed original line would execute; stop')
    K = int((M.kind.values[:P] == 1).sum()); target = P
    n = int(np.ceil(target / (a.percent / 100))) - 2
    while executed(n) < target: n += 1
    if executed(n) != target: sys.exit('no file length gives the required executed count')
    cur = len(M); dropped = added = 0
    if n < cur:
        tail = np.flatnonzero(M.kind.values == 1); tail = tail[tail >= P]; need = cur - n
        if need > len(tail): sys.exit('not enough copies after the cutoff to drop')
        M = M.drop(index=tail[-need:]).reset_index(drop=True); dropped = need
    elif n > cur:
        need = n - cur; last_reads = rd[-need:] if need <= len(rd) else np.resize(rd, need)
        M = pd.concat([M, pd.DataFrame({'t': int(M.t.values[-1]), 'kind': 1, 'j': a.m, 'src': last_reads})], ignore_index=True); added = need
    assert executed(len(M)) == target
    return M, target, K, dropped, added
def render(M):
    out = o.iloc[M.src.values].reset_index(drop=True); out['t'] = M.t.values; return out
def text(df): return df.to_csv(sep=' ', header=False, index=False, lineterminator='\n').encode()

if a.check_rdcopy:                                                          # copy placement = read_copies.py
    M_rc = build(t_o)[0]; h = hashlib.sha256(text(render(M_rc))).hexdigest(); del M_rc
    if h != sha(a.check_rdcopy): sys.exit(f'could not reproduce {a.check_rdcopy}; stop')
M, target, K, dropped, added = build(t_n)
out = render(M); assert np.all(np.diff(out.t.values) >= 0)
isorig = M.kind.values == 0
assert isorig.sum() == N and np.array_equal(np.sort(M.src.values[isorig]), np.arange(N))
ex = M.iloc[:target]; exo = ex[ex.kind.values == 0]
assert np.array_equal(np.sort(exo.src.values), np.arange(E))                   # executed originals = original lines 0..E-1
assert (o.typ.values[ex.src.values[ex.kind.values == 1]] == 1).all()            # only read copies added
key3 = lambda d: np.sort(d[['dev', 'lba', 'sec']].to_records(index=False))
bw = b.iloc[:E]; bw = bw[bw.typ == 0]; ow = out.iloc[:target]; ow = ow[ow.typ == 0]
assert len(bw) == len(ow) and np.array_equal(key3(bw), key3(ow))                # same executed writes (device, LBA, size)
key = lambda d: d[['typ', 'lba', 'sec']].drop_duplicates().sort_values(['typ', 'lba', 'sec']).values
assert np.array_equal(key(o), key(out))
avg_in, avg_out = int(o.sec.sum() // N), int(out.sec.sum() // len(out))
if avg_in != avg_out: sys.exit(f'Average_request_size_sector changes ({avg_in} -> {avg_out}); stop')

txt = text(out); open(a.out, 'wb').write(txt); h_out = hashlib.sha256(txt).hexdigest(); del txt
if a.expect_sha and h_out != a.expect_sha: sys.exit(f'output sha {h_out} != expected {a.expect_sha}')
# burst content of the executed part: bytes arriving exactly at each selected start
exs = np.flatnonzero(np.arange(N) < E)
at_start = np.isin(t_n[:E], starts)
rkb = np.bincount(np.searchsorted(starts, t_n[:E][at_start & (typ[:E] == 1)]), weights=o.sec.values[:E][at_start & (typ[:E] == 1)], minlength=len(starts)) / 2
wkb = np.bincount(np.searchsorted(starts, t_n[:E][at_start & (typ[:E] == 0)]), weights=o.sec.values[:E][at_start & (typ[:E] == 0)], minlength=len(starts)) / 2
used = starts < t_o[E - 1]
mw = int((t_n[wr] != t_o[wr])[wr < E].sum()); mr = int((t_n[rd] != t_o[rd])[rd < E].sum())
reord = int((np.diff(exo.src.values) < 0).sum())
rep = [f'original {a.orig} sha256 {sha(a.orig)}', f'burst    {a.burst} sha256 {sha(a.burst)}', f'output   {a.out} sha256 {h_out}',
       f'm {a.m}; window {W} ns, frac {a.frac}, seed {a.seed} (same windows as burst_trace.py: {int(pick.sum())} selected); reads gathered from [s, s+{W}) ns, '
       f'writes from [s, s+{Ww}) ns (earliest selected window); copies at (t_orig + j*floor(span/m)) mod span, never moved',
       f'lines: output {len(M)} (copies {len(M) - N}; dropped {dropped} / added {added} copies after the cutoff)',
       f'executed lines {target} = {E} original + {K} copies; executed originals = lines 0..{E - 1}; executed writes {len(ow)} same (device, LBA, size) multiset as burst-only',
       f'executed originals moved: writes {mw}, reads {mr}; write displacement max {dw.max() / 1e6:.3f} ms; executed originals out of file order: {reord} adjacent pairs',
       f'per selected window in the executed span ({int(used.sum())}): original read KB at start mean {rkb[used].mean():.0f}, write KB at start mean {wkb[used].mean():.0f} '
       f'(p50 {np.median(wkb[used]):.0f}, max {wkb[used].max():.0f})',
       f'preconditioning inputs: distinct (type, LBA, size) identical; Average_request_size_sector {avg_in} -> {avg_out}']
open(a.out + '.report.txt', 'w').write('\n'.join(rep) + '\n'); print('\n'.join(rep))
