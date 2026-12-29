#!/usr/bin/env bash
# =============================================================================
# Build one MQSim binary per erase-suspension scheme (D-ES and the authors' T-ES share one).
#
#   bash scripts/build.sh                          # all schemes
#   ONLY="BASE DES" bash scripts/build.sh          # selected schemes
#   FIXALL=1 ONLY="IES" bash scripts/build.sh      # all bug fixes -> bin/MQSim_IES_FIXALL
#
# Options (non-default values are appended to the binary name; an existing binary is never overwritten):
#   FIXALL=1  all bug fixes below                                    -> _FIXALL
#   FIX=1     FIX_CHIP_BUFFER_MERGE + FIX_PARTIAL_READ_CHECK          -> _FIX
#   FIXW=1    resubmit writes parked behind a GC barrier              -> _FIXW
#   FIXR=1    resubmit reads parked behind a GC barrier               -> _FIXR
#   FIXG=1    a resumed GC submits its erase                          -> _FIXG
#   FIXO=1    check GC locks when overfull writes resume (needs FIXW) -> _FIXO
#   FIXU=1    host reads ahead of partial-write update reads          -> _FIXU
#   FIXL=1    free an unused list (no behavior change)                -> _FIXL
#   FIXD=1    virtual destructors, no SIGTRAP at exit                 -> _FIXD
#   OPTS=1    skip blocked writes in the DRAM wait queue (speed only) -> _OPTS
#   RING=<n>  CHIP_BUFFER_SIZE, default 2048                          -> _R<n>
#   BPMAG=<n> BACK_PRESSUER_BUF_MAG, default 128                      -> _M<n>
#   DBG=1     stall and buffer counters (no behavior change)          -> _DBG
#   GCW=1     GC/WA timeline every 60 s (no behavior change)          -> _GCW
#   NRL=1     no per-request .log_read/.log_write                     -> _NRL
#   TAG=<s>   append _<s>
#
# Binaries:
#   MQSim_BASE   Baseline, erase cannot be interrupted
#   MQSim_ES     ES, suspend/resume anywhere
#   MQSim_ESP    ES with a 100 us resume penalty
#   MQSim_IES    I-ES, abort the current erase step and redo it on resume
#   MQSim_DES    D-ES / T-ES: 5th argument 0 = D-ES, N = T-ES with N ms timeout
#   MQSim_TESE   T-ES as in the paper's text: any erase older than N ms switches all chips to D-ES
#   MQSim_IDEAL  Ideal-ES, suspend/resume with zero cost
#
# src/sim/Sim_Defs.h is edited during the build and always restored afterwards.
# =============================================================================
set -euo pipefail

cd "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
ONLY=${ONLY:-}
FIXALL=${FIXALL:-0}
if [ "$FIXALL" = "1" ]; then FIX=1; FIXW=1; FIXR=1; FIXG=1; FIXO=1; FIXU=1; FIXL=1; FIXD=1; fi
FIX=${FIX:-0}
if [ "$FIX" = "1" ]; then FIX_VAL=true; SUFFIX=_FIX; else FIX_VAL=false; SUFFIX=; fi
FIXW=${FIXW:-0}
if [ "$FIXW" = "1" ]; then FIXW_VAL=true; SUFFIX="${SUFFIX}_FIXW"; else FIXW_VAL=false; fi
FIXR=${FIXR:-0}
if [ "$FIXR" = "1" ]; then FIXR_VAL=true; SUFFIX="${SUFFIX}_FIXR"; else FIXR_VAL=false; fi
FIXG=${FIXG:-0}
if [ "$FIXG" = "1" ]; then FIXG_VAL=true; SUFFIX="${SUFFIX}_FIXG"; else FIXG_VAL=false; fi
FIXO=${FIXO:-0}
if [ "$FIXO" = "1" ]; then
  if [ "$FIXW" != "1" ]; then echo "!! FIXO=1 needs FIXW=1 (or FIXALL=1)" >&2; exit 1; fi
  FIXO_VAL=true; SUFFIX="${SUFFIX}_FIXO"
else FIXO_VAL=false; fi
RING=${RING:-2048}                               # must be a multiple of 8 and >= 16
case "$RING" in *[!0-9]*|"") echo "!! RING must be a number" >&2; exit 1;; esac
if [ "$RING" -lt 16 ] || [ $((RING % 8)) -ne 0 ]; then echo "!! RING must be a multiple of 8 and >= 16" >&2; exit 1; fi
if [ "$RING" != "2048" ]; then SUFFIX="${SUFFIX}_R${RING}"; fi
BPMAG=${BPMAG:-128}
case "$BPMAG" in *[!0-9]*|"") echo "!! BPMAG must be a positive integer" >&2; exit 1;; esac
if [ "$BPMAG" -lt 1 ]; then echo "!! BPMAG must be >= 1" >&2; exit 1; fi
if [ "$BPMAG" != "128" ]; then SUFFIX="${SUFFIX}_M${BPMAG}"; fi
FIXU=${FIXU:-0}
if [ "$FIXU" = "1" ]; then FIXU_VAL=true; SUFFIX="${SUFFIX}_FIXU"; else FIXU_VAL=false; fi
FIXL=${FIXL:-0}
if [ "$FIXL" = "1" ]; then FIXL_VAL=true; SUFFIX="${SUFFIX}_FIXL"; else FIXL_VAL=false; fi
FIXD=${FIXD:-0}
if [ "$FIXD" = "1" ]; then FIXD_VAL=true; SUFFIX="${SUFFIX}_FIXD"; else FIXD_VAL=false; fi
# With FIXALL=1 the fix part becomes _FIXALL, keeping _R<n>/_M<n>: _FIX_FIXW_FIXR_FIXG_FIXO_R16_FIXU_FIXL_FIXD -> _FIXALL_R16
if [ "$FIXALL" = "1" ]; then
  rest="${SUFFIX#_FIX_FIXW_FIXR_FIXG_FIXO}"
  SUFFIX="_FIXALL${rest%_FIXU_FIXL_FIXD}"
fi
OPTS=${OPTS:-0}
if [ "$OPTS" = "1" ]; then OPTS_VAL=true; SUFFIX="${SUFFIX}_OPTS"; else OPTS_VAL=false; fi
MP=${MP:-0}                                      # MULTI_PROCESS_IO_GEN
if [ "$MP" = "1" ]; then MP_VAL=true; SUFFIX="${SUFFIX}_MP"; else MP_VAL=false; fi
ACT=${ACT:-0}                                    # ACT_SIMULATION (also enables ACT_STRESS_CHECK_ENABLE)
if [ "$ACT" = "1" ]; then
  if [ "$MP" = "1" ]; then echo "!! ACT=1 cannot be combined with MP=1" >&2; exit 1; fi
  ACT_VAL=true; SUFFIX="${SUFFIX}_ACT"
  STRESS_VAL=true
else ACT_VAL=false; STRESS_VAL=false; fi
ACTN=${ACTN:-}                                   # ACT_MULTI_SERVICE_THREADS with ACT_SERVICE_THREADS=<n> (needs ACT=1)
if [ -n "$ACTN" ]; then
  if [ "$ACT" != "1" ]; then echo "!! ACTN needs ACT=1" >&2; exit 1; fi
  case "$ACTN" in *[!0-9]*) echo "!! ACTN must be a positive integer" >&2; exit 1;; esac
  if [ "$ACTN" -lt 1 ]; then echo "!! ACTN must be >= 1" >&2; exit 1; fi
  ACTN_VAL=true; ACTN_NUM=$ACTN; SUFFIX="${SUFFIX}_ACTN${ACTN}"
else ACTN_VAL=false; ACTN_NUM=40; fi
SRMAG=${SRMAG:-1}                                # ACT_SMALL_READ_MAG (needs ACT=1)
case "$SRMAG" in *[!0-9]*|"") echo "!! SRMAG must be a positive integer" >&2; exit 1;; esac
if [ "$SRMAG" -lt 1 ]; then echo "!! SRMAG must be >= 1" >&2; exit 1; fi
if [ "$SRMAG" != "1" ]; then
  if [ "$ACT" != "1" ]; then echo "!! SRMAG needs ACT=1" >&2; exit 1; fi
  SUFFIX="${SUFFIX}_SR${SRMAG}"
fi
TAG=${TAG:-}
DBG=${DBG:-0}
if [ "$DBG" = "1" ]; then DBG_VAL=true; SUFFIX="${SUFFIX}_DBG"; else DBG_VAL=false; fi
GCW=${GCW:-0}
if [ "$GCW" = "1" ]; then GCW_VAL=true; SUFFIX="${SUFFIX}_GCW"; else GCW_VAL=false; fi
NRL=${NRL:-0}
if [ "$NRL" = "1" ]; then NRL_VAL=true; SUFFIX="${SUFFIX}_NRL"; else NRL_VAL=false; fi
if [ -n "$TAG" ]; then SUFFIX="${SUFFIX}_${TAG}"; fi

DEFS=src/sim/Sim_Defs.h

# Back up Sim_Defs.h and restore it on exit
cp "$DEFS" "$DEFS.bak"
trap 'mv "$DEFS.bak" "$DEFS"; echo ">> Sim_Defs.h restored"' EXIT

mkdir -p bin

# sed -i.sedtmp works with both BSD (macOS) and GNU sed
# Set "#define NAME (number)"
set_num() {
  local name=$1 val=$2
  sed -i.sedtmp -E "s/^([[:space:]]*#define[[:space:]]+${name}[[:space:]]+)\([0-9]+\)/\1(${val})/" "$DEFS" && rm -f "$DEFS.sedtmp"
  if ! grep -qE "^[[:space:]]*#define[[:space:]]+${name}[[:space:]]+\(${val}\)" "$DEFS"; then
    echo "!! Failed to set ${name}=${val}" >&2
    exit 1
  fi
}

# Set "#define NAME (true|false)"
set_macro() {
  local name=$1 val=$2
  sed -i.sedtmp -E "s/^([[:space:]]*#define[[:space:]]+${name}[[:space:]]+)\((true|false)\)/\1(${val})/" "$DEFS" && rm -f "$DEFS.sedtmp"
  if ! grep -qE "^[[:space:]]*#define[[:space:]]+${name}[[:space:]]+\(${val}\)" "$DEFS"; then
    echo "!! Failed to set ${name}=${val}" >&2
    exit 1
  fi
}

# Arguments: scheme CANCEL CANCEL_TO DEFER_SUS IDEAL_SUS SUS_FAST12 TO_BY_ERASE_AGE [FAST12_RESUME_PENALTY] [LOCAL_TES] [PROGRESS_AWARE] [THRESHOLD]
build() {
  local scheme=$1 out="$1$SUFFIX"
  if [ -n "$ONLY" ] && ! [[ " $ONLY " == *" $scheme "* ]]; then
    return 0
  fi
  echo "=================================================="
  if [ -e "bin/MQSim_${out}" ]; then
    echo ">> bin/MQSim_${out} exists, skipped (delete it or set TAG=<s> to rebuild)"
    return 0
  fi
  echo ">> building ${scheme}"

  set_macro ERS_CANCEL_ENABLE    "$2"
  set_macro ERS_CANCEL_TO_ENABLE "$3"
  set_macro ERS_DEFER_SUS_ENABLE "$4"
  set_macro ERS_IDEAL_SUS_ENABLE "$5"
  set_macro ERS_SUS_FAST12       "$6"
  set_macro ERS_TO_BY_ERASE_AGE  "$7"
  set_macro ERS_FAST12_RESUME_PENALTY "${8:-false}"
  set_macro ERS_LOCAL_TES_ENABLE "${9:-false}"
  set_macro ERS_PROGRESS_AWARE_ENABLE "${10:-false}"
  set_num ERS_PROGRESS_THRESHOLD "${11:-80}"
  set_macro FIX_CHIP_BUFFER_MERGE  "$FIX_VAL"
  set_macro FIX_PARTIAL_READ_CHECK "$FIX_VAL"
  set_macro DBG_STALL_COUNTERS     "$DBG_VAL"
  set_macro DBG_BUFFER_STATS       "$DBG_VAL"
  set_macro FIX_BARRIER_WRITE_REDISPATCH "$FIXW_VAL"
  set_macro FIX_BARRIER_READ_REDISPATCH "$FIXR_VAL"
  set_macro FIX_GC_RESUME_SUBMIT_ERASE "$FIXG_VAL"
  set_macro FIX_OVERFULL_RESUME_BARRIER "$FIXO_VAL"
  set_macro FIX_USER_READ_PRIORITY "$FIXU_VAL"
  set_macro FIX_DESTAGE_LIST_LEAK  "$FIXL_VAL"
  set_macro FIX_VIRTUAL_DTORS      "$FIXD_VAL"
  set_macro OPT_DESTAGE_SKIP_BLOCKED "$OPTS_VAL"
  set_macro DBG_GC_TIMELINE        "$GCW_VAL"
  set_macro DBG_NO_REQ_LOG         "$NRL_VAL"
  set_num   CHIP_BUFFER_SIZE       "$RING"
  set_num   BACK_PRESSUER_BUF_MAG  "$BPMAG"
  set_macro ACT_SIMULATION       "$ACT_VAL"
  set_macro ACT_STRESS_CHECK_ENABLE "$STRESS_VAL"
  set_macro ACT_MULTI_SERVICE_THREADS "$ACTN_VAL"
  set_num   ACT_SERVICE_THREADS "$ACTN_NUM"
  set_num   ACT_SMALL_READ_MAG "$SRMAG"
  set_macro MULTI_PROCESS_IO_GEN "$MP_VAL"
  # needed by trace preconditioning (Fig 6); no effect on Fig 4, which is RANDOM_UNIFORM anyway
  set_macro SET_PRECONDION_TO_UNIFORM_RND true

  # print the settings for a quick check
  grep -E "#define (ERS_CANCEL_ENABLE|ERS_CANCEL_TO_ENABLE|ERS_DEFER_SUS_ENABLE|ERS_TO_BY_ERASE_AGE|ERS_LOCAL_TES_ENABLE|ERS_PROGRESS_AWARE_ENABLE|ERS_PROGRESS_THRESHOLD|ERS_IDEAL_SUS_ENABLE|ERS_SUS_FAST12|ERS_FAST12_RESUME_PENALTY|FIX_CHIP_BUFFER_MERGE|FIX_PARTIAL_READ_CHECK|DBG_STALL_COUNTERS|DBG_BUFFER_STATS|FIX_BARRIER_WRITE_REDISPATCH|FIX_BARRIER_READ_REDISPATCH|FIX_GC_RESUME_SUBMIT_ERASE|FIX_OVERFULL_RESUME_BARRIER|FIX_USER_READ_PRIORITY|FIX_DESTAGE_LIST_LEAK|FIX_VIRTUAL_DTORS|OPT_DESTAGE_SKIP_BLOCKED|DBG_GC_TIMELINE|DBG_NO_REQ_LOG|CHIP_BUFFER_SIZE|BACK_PRESSUER_BUF_MAG|ACT_SIMULATION|ACT_STRESS_CHECK_ENABLE|ACT_MULTI_SERVICE_THREADS|ACT_SERVICE_THREADS|ACT_SMALL_READ_MAG|MULTI_PROCESS_IO_GEN|SET_PRECONDION_TO_UNIFORM_RND)[[:space:]]" "$DEFS"

  make clean > /dev/null
  if ! make -j3 > "bin/build_${out}.log" 2>&1; then
    echo "!! Build of ${scheme} failed, see bin/build_${out}.log" >&2
    exit 1
  fi
  cp MQSim "bin/MQSim_${out}"
  echo ">> built bin/MQSim_${out}"
}

#            CANCEL CANCEL_TO DEFER_SUS IDEAL_SUS SUS_FAST12 TO_BY_ERASE_AGE RESUME_PENALTY LOCAL_TES PROGRESS_AWARE THRESHOLD
#            若 PROGRESS_AWARE為false 則THRESHOLD的數值不影響模擬結果
build  BASE  false  false     false     false     false      false           false          false     false          80
build  ES    true   false     false     false     true       false           false          false     false          80
build  IES   true   false     false     false     false      false           false          false     false          80
build  DES   true   true      true      false     false      false           false          false     false          80
build  IDEAL true   false     false     true      false      false           false          false     false          80
build  TESE  true   true      true      false     false      true            false          false     false          80
build  ESP   true   false     false     false     true       false           true           false     false          80
build  LTES  true   true      true      false     false      true            false          true      false          80
build  PA60  true   true      true      false     false      true            false          false     true           60
build  PA70  true   true      true      false     false      true            false          false     true           70
build  PA80  true   true      true      false     false      true            false          false     true           80
build  PA90  true   true      true      false     false      true            false          false     true           90

echo "=================================================="
echo ">> all done:"
ls -la bin/MQSim_*
