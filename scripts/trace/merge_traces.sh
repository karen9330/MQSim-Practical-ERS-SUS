#!/usr/bin/env bash
# =============================================================================
# 把 traces/ 裡的 8 段 SNIA TPC-C 依錄製時間接成一個 MQSim trace
#
# 用法：
#   bash scripts/trace/merge_traces.sh                 # 產出 runs/fig6/tpcc_8seg.trace
#   ALIGN=1 bash scripts/trace/merge_traces.sh         # 產出 4KB 對齊的 runs/fig6/tpcc_8seg_align.trace
#                                                  # （和 trace_handler.py --align 相同：起點往下對齊、大小往上補）
#   SEGS="01-32 01-44" NAME=2seg bash scripts/trace/merge_traces.sh   # 只接指定的段，產出 tpcc_2seg.trace
#   JOBS=1 bash scripts/trace/merge_traces.sh          # 一次只轉 1 段（預設 2）
#
# 做法：
#   1. 每一段都用 trace_handler.py 重新轉換（同一套位址映射），放在 runs/fig6/segs/
#   2. 依 12-51 → 01-32 → 01-44 → 03-48 → 03-52 → 03-57 → 04-01 → 04-03 接起來，
#      段內的時間間隔完全保留；每段的起點平移到前一段最後一筆之後 GAP_NS
#      （原始 TimeStamp 每個檔案都從 0 附近重新開始，沒有跨檔案的絕對時間，
#        預設 20 us = 約 50K IOPS 的平均到達間隔）
#   3. 檢查筆數、時間遞增、位址範圍。runs/fig6/segs/ 會保留，改 GAP_NS 重跑時不必重新轉換
# =============================================================================
set -euo pipefail
cd "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
JOBS=${JOBS:-2}
GAP_NS=${GAP_NS:-20000}
SEGS=${SEGS:-"12-51 01-32 01-44 03-48 03-52 03-57 04-01 04-03"}
NAME=${NAME:-8seg}                               # 輸出檔名 tpcc_<NAME>.trace；改 SEGS 時請一起改 NAME
DIR=runs/fig6/segs
ALIGN=${ALIGN:-0}
OUT=runs/fig6/tpcc_${NAME}.trace
if [ "$ALIGN" = "1" ]; then OUT=runs/fig6/tpcc_${NAME}_align.trace; fi
END_LBA=468917119                                # MQSim 的最後一個 sector，請求不能碰到

for s in $SEGS; do
  f="traces/W2K8.TPCC.10-19-2007.${s}-PM.trace.csv.bz2"
  [ -f "$f" ] || { echo "!! 找不到 $f" >&2; exit 1; }
done
mkdir -p "$DIR"

echo ">> [$(date '+%H:%M')] 轉換 8 段（同時 ${JOBS} 個）"
todo=""
for s in $SEGS; do grep -q '輸出筆數' "$DIR/$s.log" 2>/dev/null && [ -f "$DIR/$s.trace" ] || todo="$todo $s"; done
echo ">> 需要轉換：${todo:- 無}"
[ -z "$todo" ] || printf '%s\n' $todo | xargs -P "$JOBS" -I{} sh -c \
  'python3 scripts/trace/trace_handler.py "traces/W2K8.TPCC.10-19-2007.{}-PM.trace.csv.bz2" -o "'"$DIR"'/{}.trace" > "'"$DIR"'/{}.log" 2>&1'

files=""
for s in $SEGS; do
  echo "-- $s: $(grep -E '輸出筆數|讀取比例|trace 長度|遲到' "$DIR/$s.log" | tr -s ' ' | tr '\n' ';')"
  files="$files $DIR/$s.trace"
done

echo ">> [$(date '+%H:%M')] 合併"
awk -v gap="$GAP_NS" -v align="$ALIGN" 'FNR==1 { off = (NR==1) ? 0 : last + gap; base = $1 }
     { t = $1 - base + off; if (align) { $3 -= $3 % 8; $4 = int(($4 + 7) / 8) * 8 } printf "%.0f %s %s %s %s\n", t, $2, $3, $4, $5; last = t }' $files > "$OUT"

echo ">> [$(date '+%H:%M')] 檢查"
want=$(cat $files | wc -l | tr -d ' ')
awk -v want="$want" -v lim="$END_LBA" -v align="$ALIGN" '
  align && ($3 % 8 || $4 % 8) { bad_align++ }
  $1 < prev { bad_time++ }  NF != 5 { bad_fmt++ }  $4 < 1 { bad_size++ }  $3 + $4 - 1 >= lim { bad_lba++ }
  { prev = $1; n++; r += $5 }
  END { printf "筆數 %d（預期 %d），%.1f 秒，平均 %.0f IOPS，read %.1f%%，時間倒退 %d，格式錯 %d，大小錯 %d，位址超界 %d，未對齊 %d\n",
               n, want, prev/1e9, n/(prev/1e9), 100*r/n, bad_time, bad_fmt, bad_size, bad_lba, bad_align
        exit (n != want || bad_time || bad_fmt || bad_size || bad_lba || bad_align) }' "$OUT"

ls -l "$OUT" | awk '{printf ">> 完成：%s（%.1f GB）\n", $NF, $5/1e9}'
