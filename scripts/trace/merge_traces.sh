#!/usr/bin/env bash
# =============================================================================
# Concatenate SNIA TPC-C segments (Fig 6) into one MQSim trace, in recording order.
#
#   SEGS="04-01 04-03" NAME=0401_0403 bash scripts/trace/merge_traces.sh   # -> runs/fig6/tpcc_0401_0403.trace (Fig 6)
#   bash scripts/trace/merge_traces.sh                                     # all 8 segments -> tpcc_8seg.trace
#   ALIGN=1 ...                                                            # 4KB-aligned -> tpcc_<NAME>_align.trace
#
# Each segment is converted by trace_handler.py into runs/fig6/segs/ (kept and reused), then segments are
# joined with their internal timing kept; each starts GAP_NS (default 20 us) after the previous one ends.
# The result is checked for line count, increasing time and address range.
# Needs traces/W2K8.TPCC.10-19-2007.<seg>-PM.trace.csv.bz2.
# =============================================================================
set -euo pipefail
cd "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
JOBS=${JOBS:-2}
GAP_NS=${GAP_NS:-20000}
SEGS=${SEGS:-"12-51 01-32 01-44 03-48 03-52 03-57 04-01 04-03"}
NAME=${NAME:-8seg}                               # output tpcc_<NAME>.trace; change it together with SEGS
DIR=runs/fig6/segs
ALIGN=${ALIGN:-0}
OUT=runs/fig6/tpcc_${NAME}.trace
if [ "$ALIGN" = "1" ]; then OUT=runs/fig6/tpcc_${NAME}_align.trace; fi
END_LBA=468917119                                # last MQSim sector; requests must not touch it

for s in $SEGS; do
  f="traces/W2K8.TPCC.10-19-2007.${s}-PM.trace.csv.bz2"
  [ -f "$f" ] || { echo "!! $f not found" >&2; exit 1; }
done
mkdir -p "$DIR"

echo ">> [$(date '+%H:%M')] converting segments (${JOBS} at a time)"
todo=""
for s in $SEGS; do grep -q 'Output lines' "$DIR/$s.log" 2>/dev/null && [ -f "$DIR/$s.trace" ] || todo="$todo $s"; done
echo ">> to convert:${todo:- none}"
[ -z "$todo" ] || printf '%s\n' $todo | xargs -P "$JOBS" -I{} sh -c \
  'python3 scripts/trace/trace_handler.py "traces/W2K8.TPCC.10-19-2007.{}-PM.trace.csv.bz2" -o "'"$DIR"'/{}.trace" > "'"$DIR"'/{}.log" 2>&1'

files=""
for s in $SEGS; do
  echo "-- $s: $(grep -E 'Output lines|Read ratio|Trace length|Late' "$DIR/$s.log" | tr -s ' ' | tr '\n' ';')"
  files="$files $DIR/$s.trace"
done

echo ">> [$(date '+%H:%M')] merging"
awk -v gap="$GAP_NS" -v align="$ALIGN" 'FNR==1 { off = (NR==1) ? 0 : last + gap; base = $1 }
     { t = $1 - base + off; if (align) { $3 -= $3 % 8; $4 = int(($4 + 7) / 8) * 8 } printf "%.0f %s %s %s %s\n", t, $2, $3, $4, $5; last = t }' $files > "$OUT"

echo ">> [$(date '+%H:%M')] checking"
want=$(cat $files | wc -l | tr -d ' ')
awk -v want="$want" -v lim="$END_LBA" -v align="$ALIGN" '
  align && ($3 % 8 || $4 % 8) { bad_align++ }
  $1 < prev { bad_time++ }  NF != 5 { bad_fmt++ }  $4 < 1 { bad_size++ }  $3 + $4 - 1 >= lim { bad_lba++ }
  { prev = $1; n++; r += $5 }
  END { printf "%d lines (expected %d), %.1f s, %.0f IOPS, read %.1f%%, time reversals %d, bad format %d, bad size %d, out of range %d, unaligned %d\n",
               n, want, prev/1e9, n/(prev/1e9), 100*r/n, bad_time, bad_fmt, bad_size, bad_lba, bad_align
        exit (n != want || bad_time || bad_fmt || bad_size || bad_lba || bad_align) }' "$OUT"

ls -l "$OUT" | awk '{printf ">> done: %s (%.1f GB)\n", $NF, $5/1e9}'
