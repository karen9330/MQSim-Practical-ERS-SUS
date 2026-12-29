#!/usr/bin/env bash
# =============================================================================
# Run each erase-suspension scheme on a workload.
#
#   WORKLOAD=fio  bash scripts/run.sh     # Fig 4: 4KB random, 70% read, QD16, 600 s
#   WORKLOAD=tpcc bash scripts/run.sh     # Fig 6: TPC-C trace replay
#   WORKLOAD=tpcc VARIANT=_FIXALL SCHEMES="BASE DES" OUT=runs/my_run bash scripts/run.sh
#
#   nohup caffeinate -i env WORKLOAD=fio bash scripts/run.sh > runs/fio.log 2>&1 &   # macOS: keep awake
#
# Options (environment variables):
#   WORKLOAD  fio | tpcc (required)
#   SCHEMES   default "BASE DES TES TESE IDEAL ES IES"
#   VARIANT   binary suffix: bin/MQSim_<scheme><VARIANT> (built by scripts/build.sh)
#   N         T-ES timeout in ms, default 64 (directory TES_<N> when not 64)
#   QFETCH    Queue_Fetch_Size, default 65535 (the authors' config uses 512)
#   OP        Overprovisioning_Ratio, default unchanged (0.127)
#   JOBS      parallel runs, default 2
#   OUT       result directory, default runs/Fig4_FIO or runs/Fig6_TPC-C
#   MAX_LOST  a run counts as finished if at most this many requests are missing, default 0
#   DRY=1     only create the run directories, do not simulate
#   tpcc only:
#   TRACE     trace file, default tpcc_0401_0403.trace
#   TRACE_DIR trace directory, default runs/fig6
#   OCC       Initial_Occupancy_Percentage, default 70
#   RELAY     Relay_Count, default 1 (from round 2 the logged latency is wrong; analyze with --lat-from-enqueue)
#
# Schemes:
#   BASE / ES / ESP / IES / IDEAL   bin/MQSim_<scheme><VARIANT>
#   DES                             bin/MQSim_DES<VARIANT> 0
#   TES  (authors' code)            bin/MQSim_DES<VARIANT> N
#   TESE (paper's text)             bin/MQSim_TESE<VARIANT> N
#
# A scheme is skipped if its stdout.txt shows a finished or aborted ("ERROR:") run;
# delete stdout.txt to rerun. Use a new OUT when you change VARIANT, QFETCH or TRACE.
# =============================================================================
set -euo pipefail

SELF="$(cd "$(dirname "$0")" && pwd)/$(basename "$0")"
cd "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
ROOT=$(pwd)

WORKLOAD=${WORKLOAD:-}
if [ "$WORKLOAD" = "table2" ]; then SCHEMES=${SCHEMES:-"BASE"}; else SCHEMES=${SCHEMES:-"BASE DES TES TESE IDEAL ES IES"}; fi
VARIANT=${VARIANT:-}
N=${N:-64}
QFETCH=${QFETCH:-65535}
JOBS=${JOBS:-2}
MAX_LOST=${MAX_LOST:-0}
TRACE_DIR=${TRACE_DIR:-$ROOT/runs/fig6}
LINK=tpcc_16disk_small.trace                     # File_Path in WL_tpcc.xml; linked to the trace in each run dir
DEFAULT_TRACE=tpcc_0401_0403.trace
TRACE=${TRACE:-$DEFAULT_TRACE}
if [ "$WORKLOAD" = "table2" ]; then OCC=${OCC:-99}; else OCC=${OCC:-70}; fi
OP=${OP:-}
T2=${T2:-}
T2_QD=${T2_QD:-32}
T2_SEC=${T2_SEC:-}
RELAY=${RELAY:-1}
MAG=${MAG:-30}
FIO_SEC=${FIO_SEC:-600}                         # NEW!!!!
CFG=LowLatency-SSD_240GB-Config.xml
variant_lc=$(echo "$VARIANT" | tr '[:upper:]' '[:lower:]')
if [ -n "$OP" ]; then
  case "$OP" in 0.[0-9]*) ;; *) echo "!! OP must be a fraction such as 0.07" >&2; exit 1;; esac
  op_sfx="_op${OP#0.}"
else op_sfx=; fi
WL_IN=                                          # source XML name (empty = same as WL)

WL_SRC=$ROOT/atc19
case "$WORKLOAD" in
  fio)
    WL=WL_FIO_RND_4KB_Mixed_QD16.xml
    default_out="$ROOT/runs/Fig4_FIO"
    ;;
  tpcc)
    WL=WL_tpcc.xml
    default_out="$ROOT/runs/Fig6_TPC-C"
    ;;
  starve)
    WL=WL_FIO_Starvation.xml
    default_out="$ROOT/runs/starve${variant_lc}"
    if [ "$QFETCH" != "512" ]; then default_out="${default_out}_qfetch${QFETCH}"; fi
    default_out="${default_out}${op_sfx}"
    ;;
  act)
    WL=WL_FIO_RND_4KB_Mixed_QD16.xml               # QD set to 3 in the copy (the ACT generator asserts QD == 3)
    case "$MAG" in *[!0-9]*|""|0) echo "!! MAG must be a positive integer" >&2; exit 1;; esac
    case "$VARIANT" in *_ACT*) ;; *) echo "!! WORKLOAD=act needs an ACT binary: VARIANT must contain _ACT (build with ACT=1)" >&2; exit 1;; esac
    default_out="$ROOT/runs/Fig5_ACT"
    ;;
  table2)
    # read %, address distribution, size (sectors), QD, default seconds
    case "$T2" in
      seqrd)   t2=(100 STREAMING      512 "$T2_QD" 60)  ;;
      seqwr)   t2=(0   STREAMING      512 "$T2_QD" 600) ;;
      rndrd1)  t2=(100 RANDOM_UNIFORM 8   1        60)  ;;
      rndwr1)  t2=(0   RANDOM_UNIFORM 8   1        600) ;;
      rndrd32) t2=(100 RANDOM_UNIFORM 8   32       60)  ;;
      rndwr32) t2=(0   RANDOM_UNIFORM 8   32       600) ;;
      *) echo "!! WORKLOAD=table2 needs T2=seqrd | seqwr | rndrd1 | rndwr1 | rndrd32 | rndwr32" >&2; exit 1 ;;
    esac
    case "$T2_QD" in *[!0-9]*|""|0) echo "!! T2_QD must be a positive integer" >&2; exit 1;; esac
    case "$OCC" in *[!0-9]*|"") echo "!! OCC must be an integer" >&2; exit 1;; esac
    T2_SEC=${T2_SEC:-${t2[4]}}
    case "$T2_SEC" in *[!0-9]*|""|0) echo "!! T2_SEC must be a positive integer (seconds)" >&2; exit 1;; esac
    WL_IN=WL_FIO_RND_4KB_Mixed_QD16.xml
    WL=WL_table2_${T2}.xml
    default_out="$ROOT/runs/table2_${T2}${variant_lc}"
    if [ "$QFETCH" != "512" ]; then default_out="${default_out}_qfetch${QFETCH}"; fi
    default_out="${default_out}${op_sfx}"
    if [ "$OCC" != "99" ]; then default_out="${default_out}_occ${OCC}"; fi
    if [ "$T2_SEC" != "${t2[4]}" ]; then default_out="${default_out}_${T2_SEC}s"; fi
    if [ "${t2[1]}" = "STREAMING" ] && [ "$T2_QD" != "32" ]; then default_out="${default_out}_qd${T2_QD}"; fi
    ;;
  *)
    echo "!! Set WORKLOAD=fio | tpcc" >&2; exit 1 ;;
esac
OUT=${OUT:-$default_out}
case "$OUT" in /*) ;; *) OUT="$ROOT/$OUT" ;; esac
WL_IN=${WL_IN:-$WL}
# runs/fig6 holds the traces and must not be used as a result directory
if [ "${OUT%/}" = "${TRACE_DIR%/}" ]; then echo "!! Result directory equals the trace directory (${OUT}); set OUT=" >&2; exit 1; fi
export WORKLOAD SCHEMES VARIANT N QFETCH JOBS MAX_LOST TRACE_DIR TRACE OCC RELAY MAG OUT WL

binary_for() {
  case $1 in
    TES) echo "$ROOT/bin/MQSim_DES$VARIANT" ;;     # the authors' T-ES shares the D-ES binary
    *)   echo "$ROOT/bin/MQSim_$1$VARIANT" ;;
  esac
}
arg_for() {
  local a
  case $1 in
    DES)      a=0 ;;                               # 0 = always D-ES
    TES|TESE|LTES|PA60|PA70|PA80|PA90) a=$N ;;
    *)        a= ;;
  esac
  # ACT binaries read the multiplier as the 6th argument, so the 5th must be present (0 when unused)
  if [ "$WORKLOAD" = "act" ]; then a="${a:-0} $MAG"; fi
  echo "$a"
}
dir_for() {
  case $1 in
    TES|TESE|LTES|PA60|PA70|PA80|PA90) if [ "$N" = "64" ]; then echo "$OUT/$1"; else echo "$OUT/${1}_${N}"; fi ;;
    *)        echo "$OUT/$1" ;;
  esac
}

# Print "generated serviced" summed over flows (MQSim prints its end message even when it stalls)
req_counts() {
  awk '/total requests generated:/ { g += $(NF-3); s = $0; sub(/.*serviced:/, "", s); v += s + 0; n++ }
       END { if (n) print g, v }' "$1"
}
finished() {
  local gen svc
  [ -f "$1" ] || return 1
  read -r gen svc <<< "$(req_counts "$1")" || return 1
  [ -n "${svc:-}" ] && [ "$gen" -gt 0 ] && [ $((gen - svc)) -le "$MAX_LOST" ]
}
run_result() {
  local gen svc
  if grep -q "Assertion failed" "$1"; then
    echo "not finished (assert): $(grep -m1 'Assertion failed' "$1" | cut -c1-120)"
  elif finished "$1"; then
    read -r gen svc <<< "$(req_counts "$1")"
    echo "finished (${gen} generated, $((gen - svc)) missing)"
  elif grep -q "ERROR:" "$1"; then
    echo "did not finish: $(grep -m1 'ERROR:' "$1" | cut -c1-120)"
  elif [ -n "$(req_counts "$1")" ]; then
    read -r gen svc <<< "$(req_counts "$1")"
    echo "not finished (stalled): ${gen} generated, only ${svc} serviced"
  else
    echo "no normal exit, see stdout.txt"
  fi
}

# ---------------------------------------------------------------- run one scheme
if [ "${1:-}" = "__one" ]; then
  s=$2; dir=$(dir_for "$s"); bin=$(binary_for "$s"); arg=$(arg_for "$s")
  if finished "$dir/stdout.txt"; then
    echo "[$(date '+%m-%d %H:%M')] skip $(basename "$dir") ($(run_result "$dir/stdout.txt"); delete stdout.txt to rerun)"; exit 0
  fi
  if [ -f "$dir/stdout.txt" ] && grep -q "ERROR:" "$dir/stdout.txt"; then
    echo "[$(date '+%m-%d %H:%M')] skip $(basename "$dir") (previous run aborted; delete stdout.txt to rerun)"; exit 0
  fi
  cd "$dir"
  echo "[$(date '+%m-%d %H:%M')] start $(basename "$dir"): $(basename "$bin") ${arg}"
  start=$(date +%s)
  set +e
  "$bin" -i "$CFG" -w "$WL" $arg < /dev/null > stdout.txt 2>&1
  rc=$?
  set -e
  echo "[$(date '+%m-%d %H:%M')] end $(basename "$dir") exit=${rc}, $(( ($(date +%s) - start) / 60 )) min, $(run_result stdout.txt)"
  exit 0
fi

# ---------------------------------------------------------------- prepare run directories
# Set every <tag>value</tag> in an XML file and check that it changed
set_xml() {
  local file=$1 tag=$2 val=$3
  sed -i.sedtmp -E "s#<${tag}>[^<]+</${tag}>#<${tag}>${val}</${tag}>#g" "$file" && rm -f "$file.sedtmp"   # works on macOS and Linux
  grep -q "<${tag}>${val}</${tag}>" "$file" || { echo "!! Failed to set ${tag} in $file" >&2; exit 1; }
}

if [ "$WORKLOAD" = "tpcc" ]; then
  [ -f "$TRACE_DIR/$TRACE" ] || { echo "!! $TRACE_DIR/${TRACE} not found; convert it with scripts/trace/trace_handler.py" >&2; exit 1; }
fi
for s in $SCHEMES; do
  bin=$(binary_for "$s")
  [ -x "$bin" ] || { echo "!! ${bin} not found; build it with scripts/build.sh" >&2; exit 1; }
  dir=$(dir_for "$s")
  mkdir -p "$dir"
  cp "$ROOT/atc19/$CFG" "$dir/"
  cp "$WL_SRC/$WL_IN" "$dir/$WL"
  set_xml "$dir/$CFG" Queue_Fetch_Size "$QFETCH"
  if [ "$WORKLOAD" = "fio" ]; then                            #NEW!!!!
    set_xml "$dir/$WL" Stop_Time "${FIO_SEC}000000000"
  fi
  if [ -n "$OP" ]; then set_xml "$dir/$CFG" Overprovisioning_Ratio "$OP"; fi
  if [ "$WORKLOAD" = "starve" ]; then
    # fix the broken closing tag of the authors' file in the copy only
    sed -i.sedtmp 's#</<Generated_Aligned_Addresses>#</Generated_Aligned_Addresses>#' "$dir/$WL" && rm -f "$dir/$WL.sedtmp"
    if grep -q "</<" "$dir/$WL"; then echo "!! Failed to fix the tag in $dir/$WL" >&2; exit 1; fi
  fi
  if [ "$WORKLOAD" = "act" ]; then
    set_xml "$dir/$WL" Average_No_of_Reqs_in_Queue 3
  fi
  if [ "$WORKLOAD" = "table2" ]; then
    set_xml "$dir/$WL" Read_Percentage "${t2[0]}"
    set_xml "$dir/$WL" Address_Distribution "${t2[1]}"
    set_xml "$dir/$WL" Average_Request_Size "${t2[2]}"
    set_xml "$dir/$WL" Average_No_of_Reqs_in_Queue "${t2[3]}"
    set_xml "$dir/$WL" Stop_Time "${T2_SEC}000000000"
    set_xml "$dir/$WL" Initial_Occupancy_Percentage "$OCC"
  fi
  if [ "$WORKLOAD" = "tpcc" ]; then
    # the commented-out synthetic block is also changed; harmless
    set_xml "$dir/$WL" Initial_Occupancy_Percentage "$OCC"
    set_xml "$dir/$WL" Relay_Count "$RELAY"
    ln -sf "$TRACE_DIR/$TRACE" "$dir/$LINK"        # link instead of copying the large trace
    [ -f "$dir/$LINK" ] || { echo "!! Failed to link the trace for $(basename "$dir")" >&2; exit 1; }
  fi
done
echo ">> workload: ${WORKLOAD}, results: $OUT"
if [ "$WORKLOAD" = "tpcc" ]; then echo ">> trace: $TRACE_DIR/${TRACE} (${RELAY} round(s)), occupancy ${OCC}%"; fi
if [ "$WORKLOAD" = "table2" ]; then echo ">> Table 2 ${T2}: ${t2[0]}% read, ${t2[1]}, $((t2[2] / 2))KB, QD ${t2[3]}, ${T2_SEC} s, occupancy ${OCC}%"; fi
if [ -n "$OP" ]; then echo ">> Overprovisioning_Ratio set to ${OP} (authors' config: 0.127)"; fi
if [ "$WORKLOAD" = "act" ]; then echo ">> ACT ${MAG}x: 128KB read / 128KB write $((24 * MAG))/s each, 1.5KB read $((2000 * MAG))/s"; fi
echo ">> schemes: ${SCHEMES} (suffix '${VARIANT}', Queue_Fetch_Size ${QFETCH}, T-ES N=${N}ms, up to ${JOBS} at a time)"

if [ "${DRY:-0}" = "1" ]; then echo ">> DRY=1: directories created, nothing run"; exit 0; fi
printf '%s\n' $SCHEMES | xargs -P "$JOBS" -I{} bash "$SELF" __one {}

echo ">> all done, results in $OUT/"
