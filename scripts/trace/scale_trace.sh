#!/usr/bin/env bash
# =============================================================================
# Divide the arrival times of an MQSim trace by a factor to make a heavier load (diagnostic only).
#
#   bash scripts/trace/scale_trace.sh tpcc_0401_align.trace 1.5   # -> runs/fig6/tpcc_0401_align_x1.5.trace
#
# Only column 1 (arrival time, ns, rounded down) changes; device, address, size and type are kept.
# =============================================================================
set -euo pipefail
cd "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)/runs/fig6"
in=$1 x=$2
out="${in%.trace}_x${x}.trace"
awk -v x="$x" '{ printf "%.0f %s %s %s %s\n", int($1 / x), $2, $3, $4, $5 }' "$in" > "$out"
paste -d' ' "$in" "$out" | awk -v x="$x" '
  $2 != $7 || $3 != $8 || $4 != $9 || $5 != $10 { bad++ }  $6 < prev { back++ }  { prev = $6; last = $1; n++ }
  END { printf "%d lines, %.1f s -> %.1f s (%.0f IOPS), changed fields %d, time reversals %d\n", n, last/1e9, prev/1e9, n/(prev/1e9), bad, back
        exit (bad || back) }'
