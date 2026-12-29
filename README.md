# Practical Erase Suspension: Reproduction Artifact

## 1. Overview

This repository is a modified fork of the authors' MQSim-based simulator for "Practical Erase Suspension for Modern Low-latency SSDs" (USENIX ATC '19). It documents how we reproduced Figure 4 (FIO) and Figure 6 (TPC-C) of the paper, and an additional R/W burst experiment on the TPC-C trace.

| Result | Directory | Figure |
|---|---|---|
| Fig 4: FIO 4KB random, 70% read, QD16 | `runs/Fig4_FIO` | `runs/Fig4_FIO/Fig4_FIO_tail_latency.png` |
| Fig 6: TPC-C trace | `runs/Fig6_TPC-C` | `runs/Fig6_TPC-C/Fig6_TPC-C_tail_latency.png` |
| Fig 6 plus Ideal-ES on the R/W burst trace | `runs/Fig6_TPC-C_RWburst` | `runs/Fig6_TPC-C_RWburst/Fig6_TPC-C_RWburst_tail_latency.png` |

`runs/` and the raw SNIA traces (`traces/*.bz2`) are not tracked by git. Every result above can be regenerated with the commands in this file.

For MQSim itself (command-line usage and every configuration parameter), see the original MQSim README: [README_MQSim.md](README_MQSim.md).

## 2. Environment and Dependencies

MQSim is a discrete-event simulator. Simulated time is computed by the simulator and does not depend on how fast the host executes it. Equivalent simulator builds, configurations and inputs are therefore expected to produce equivalent results on different machines. The host only affects how long a run takes and how much disk space it needs.

Requirements:

- A C++11 compiler and `make`
- bash (all scripts are bash scripts)
- `bzip2` to read the compressed SNIA traces (`lbzip2` or `pbzip2` is used if installed)
- Python 3 with `numpy`, `pandas` and `matplotlib`

Platform setup:

| Platform | Setup |
|---|---|
| macOS | Xcode Command Line Tools (`xcode-select --install`), which provide `make` and `g++` |
| Linux | `sudo apt install build-essential bzip2 python3 python3-pip` (or the equivalent for your distribution) |
| Windows | WSL 2 with Ubuntu, then the Linux setup. Clone the repository inside the WSL file system, so the scripts keep Unix line endings and run at full speed |

Python packages:

```
pip install numpy pandas matplotlib
```

## 3. Dataset and Trace Preparation

`runs/fig6/` holds the generated traces and is the default trace directory of `scripts/run.sh`. Experiment results go to separate directories (`runs/Fig4_FIO`, `runs/Fig6_TPC-C`, ...).

### 3.1 FIO Workload

Fig 4 uses MQSim's synthetic generator, configured by `atc19/WL_FIO_RND_4KB_Mixed_QD16.xml`. No trace is needed.

### 3.2 TPC-C Trace

Fig 6 uses the TPC-C disk traces from SNIA IOTTA (http://iotta.snia.org/traces/131). The paper does not say which segments or disks it used or how they were combined, so the following choices are ours (implemented in `scripts/trace/trace_handler.py` and `scripts/trace/merge_traces.sh`):

- Segments: `W2K8.TPCC.10-19-2007.04-01-PM.trace.csv.bz2` (143.1 s) and `W2K8.TPCC.10-19-2007.04-03-PM.trace.csv.bz2` (226.6 s), two consecutive recordings.
- Disks 0 to 15 are kept; disks 16 and above are OS and tracing I/O.
- Arrival time = ETW `TimeStamp - ElapsedTime` (ETW records completion time). Events are re-sorted by arrival time.
- The 240 GB logical space is split into 16 equal regions (15.01 GB each). Disk *i* uses region *i*, and offsets beyond the region wrap around.
- Request sizes are rounded up to whole sectors, and addresses are not 4KB aligned.
- The two segments are joined in recording order, 20 us apart, keeping the timing within each segment.

The trace is built in Section 5.1. `merge_traces.sh` converts each segment into `runs/fig6/segs/` (kept for reuse) and checks the merged file for line count, increasing timestamps and address range. Resulting trace `runs/fig6/tpcc_0401_0403.trace`:

| Property | Value |
|---|---|
| Lines | 17,903,682 (MQSim executes the first 90%: 16,113,313 requests) |
| Length | 369.7 s, about 48,400 IOPS |
| Reads | 65.0% |

### 3.3 R/W Burst Trace

This trace is our own construction. It investigates the combined effect of higher read density and bursty arrivals on Ideal-ES tail latency. It does not attempt to reproduce the authors' workload, which is unknown. The R/W burst run differs from the Fig 6 Ideal-ES run only in this trace: binary and configuration are the same.

Starting from `tpcc_0401_0403.trace`, three modifications are applied:

1. **Read bursts**: the time axis is cut into 3 ms windows, and a random 1% of them are selected (seed 20261209, 1,245 windows). Reads arriving in a selected window are moved to the window start.
2. **Increased read density**: every read gets 3 copies, so the number of reads is four times the original. The copies are spread evenly over the trace and are not moved into bursts.
3. **Write bursts**: writes arriving within 9 ms after a selected window start are moved to that start.

The trace is built in Section 5.4. `burst_trace.py` first writes an intermediate trace in which reads and writes of the selected 3 ms windows are moved. `writeburst_origburst.py` then builds the final trace from the original and the intermediate traces and checks it against them.

Resulting trace `runs/fig6/tpcc_0401_0403_rd4_origburst3ms1pct_w9ms.trace`: 52,990,460 lines.

## 4. Experimental Configuration

`scripts/run.sh` copies the XML files below into one directory per scheme and changes only the fields listed as "set by `run.sh`".

### 4.1 SSD Configuration

`atc19/LowLatency-SSD_240GB-Config.xml` (authors' file):

| Parameter | Value |
|---|---|
| Geometry | 4 channels x 4 chips, 1 die, 8 planes, 683 blocks/plane, 768 pages/block, 4 KB pages |
| Flash timing | read 3.3 us, program 108 us, erase 5 ms |
| Erase suspension | `Suspend_Erase_Time` 100 us |
| Over-provisioning | 0.127 (240 GB logical) |
| Mapping | page-level, CWDP plane allocation |
| GC | greedy victim selection, `GC_Exec_Threshold` 0.1, `GC_Hard_Threshold` 0.05, preemptible GC disabled |
| DRAM cache | 64 MB, `ADVANCED` caching mechanism, shared |
| Host interface | NVMe, PCIe 4 lanes x 1 GB/s, `IO_Queue_Depth` 65535 |
| `Queue_Fetch_Size` | authors' file: 512, **our experiments: 65535** (set by `run.sh`, default `QFETCH=65535`) |
| Chip buffer (`CHIP_BUFFER_SIZE`, `Sim_Defs.h`) | 2048 entries per chip |
| Back-pressure budget (`BACK_PRESSUER_BUF_MAG`, `Sim_Defs.h`) | 128, i.e. 131,072 sectors |
| Erase step (`ERS_TIME_PER_LOOP`, `Sim_Defs.h`) | 1 ms, so a 5 ms erase has five steps |

Rows marked `Sim_Defs.h` are compile-time parameters; all other rows come from the XML file.

### 4.2 Workload Configuration

| | Fig 4 (`atc19/WL_FIO_RND_4KB_Mixed_QD16.xml`) | Fig 6 (`atc19/WL_tpcc.xml`) |
|---|---|---|
| Requests | 4 KB, 70% read, uniform random, aligned | TPC-C trace |
| Arrival | QD16, closed loop | trace timestamps, open loop |
| Length | 600 s | 90% of the trace (`Percentage_To_Be_Executed`), 1 round (`Relay_Count`, set by `run.sh`) |
| Initial occupancy | 99% in the XML; MQSim lowers it to 90% for synthetic workloads | 70% (set by `run.sh`, default `OCC=70`) |
| Caching mode | `WRITE_CACHE` | `WRITE_CACHE` |
| Seed | 798 | n/a |

For the TPC-C runs, `run.sh` links the selected trace into each run directory under the name the XML expects (`tpcc_16disk_small.trace`).

### 4.3 Erase Suspension Policies

The policies are selected by macros in `src/sim/Sim_Defs.h` (set by `build.sh`). The behavior below is that of the released code with our build settings.

| Name in figures | Binary and argument | Behavior in the code |
|---|---|---|
| Baseline | `MQSim_BASE_FIXALL` | Erases are never suspended (`ERS_CANCEL_ENABLE` false). |
| ES | `MQSim_ESP_FIXALL` | Suspends at any point. The read pays `Suspend_Erase_Time` (100 us). The erase keeps its progress, but every resume adds 100 us before it progresses again, and a suspension within that time makes no progress. |
| I-ES | `MQSim_IES_FIXALL` | Suspends immediately. The read pays 100 us. The progress of the interrupted 1 ms step is lost: the remaining time is rounded up to the next step boundary. |
| D-ES | `MQSim_DES_FIXALL 0` | The suspension takes effect at the end of the current 1 ms step, so no progress is lost but the read waits up to one step. No suspension during the last step, so a 5 ms erase is suspended at most four times. |
| T-ES | `MQSim_DES_FIXALL 64` | Behaves like I-ES until the oldest write waiting for a DRAM slot has waited 64 ms (checked when a new request arrives), then all chips use D-ES until that write completes. |
| Ideal-ES | `MQSim_IDEAL_FIXALL` | Suspends at any point with zero suspension latency and no lost progress. |

Common rules for all suspending policies: only host reads trigger a suspension (GC reads do not), a chip with a command already suspended is not suspended again, and an erase that would finish within `Preferred_suspend_erase_time_for_read` (100 us) is not suspended, except under Ideal-ES.

Differences between the paper's description and the released implementation:

- **ES**: the paper's Table 1 lists a 100 us erase suspension penalty. The released ES (`MQSim_ES`) charges it only to the read, and a resume costs nothing. Our ES (`MQSim_ESP`) adds the 100 us penalty to every resume.

### 4.4 Simulator Modifications (`FIXALL`)

`FIXALL=1` enables the following fixes for bugs we found in the released code. Each is a macro in `src/sim/Sim_Defs.h` that defaults to `false`, so the original behavior can still be built.

| Option | Macro | Fix |
|---|---|---|
| `FIX` | `FIX_CHIP_BUFFER_MERGE` | A write to an LPA already in the chip buffer is merged instead of losing its sectors (sub-page writes only, as in TPC-C). |
| `FIX` | `FIX_PARTIAL_READ_CHECK` | A read partly covered by the cache gets the same GC-lock and mapping check as a cache miss. |
| `FIXW` | `FIX_BARRIER_WRITE_REDISPATCH` | A write parked behind a GC barrier is resubmitted on unlock instead of deleted, so its back-pressure budget is released and does not leak over the run. |
| `FIXR` | `FIX_BARRIER_READ_REDISPATCH` | A read parked behind a GC barrier is resubmitted on unlock instead of lost. |
| `FIXG` | `FIX_GC_RESUME_SUBMIT_ERASE` | A resumed GC submits its erase, which avoids leaked GC slots and deadlocks. |
| `FIXO` | `FIX_OVERFULL_RESUME_BARRIER` | A write resumed after its plane ran out of space respects the GC barrier, which avoids the "Inconsistency found when moving a page for GC/WL!" abort (requires `FIXW`). |
| `FIXU` | `FIX_USER_READ_PRIORITY` | Host reads are queued ahead of update reads for partial-page writes, which avoids ms-scale read delays not caused by erases. |
| `FIXL` | `FIX_DESTAGE_LIST_LEAK` | Frees a list leaked on every destage call. No behavior change. |
| `FIXD` | `FIX_VIRTUAL_DTORS` | Virtual destructors, so runs exit normally instead of with SIGTRAP (exit code 133). Results are unchanged. |

## 5. Reproduction Procedure

Run the steps in order from a fresh clone. Simulation and analysis are separate steps: start a simulation, wait until it has finished, then run the analysis.

`scripts/run.sh` prepares one directory per scheme under `OUT`, runs up to `JOBS` schemes in parallel (default 2), and skips a scheme whose `stdout.txt` already shows a finished or aborted run (delete that `stdout.txt` to rerun). `scripts/analysis.py` reads the per-request logs, writes `tail_latency.csv` and draws the figure.

The commands below use `caffeinate -i`, which keeps macOS awake during long runs. On Linux and WSL, drop `caffeinate -i` and disable sleep in the power settings instead.

### 5.1 Preparation

**Build the binaries.** `scripts/build.sh` builds one binary per scheme into `bin/`. It sets the compile-time macros in `src/sim/Sim_Defs.h`, runs `make`, copies the result to `bin/MQSim_<scheme><suffix>`, and always restores `Sim_Defs.h` afterwards. An existing binary is never overwritten, so delete it to rebuild. Build output goes to `bin/build_<scheme><suffix>.log`. All experiments in this README use the binaries with every bug fix enabled (`FIXALL=1`, see Section 4.4):

```
mkdir -p runs
FIXALL=1 ONLY="BASE ESP IES DES IDEAL" bash scripts/build.sh
```

This produces `bin/MQSim_BASE_FIXALL`, `bin/MQSim_ESP_FIXALL`, `bin/MQSim_IES_FIXALL`, `bin/MQSim_DES_FIXALL` and `bin/MQSim_IDEAL_FIXALL`. T-ES has no separate binary: it is `MQSim_DES_FIXALL` run with a timeout argument. The R/W burst experiment uses the same `MQSim_IDEAL_FIXALL` as Fig 6.

**Build the TPC-C trace.** Download the two TPC-C segments (Section 3.2) into `traces/`, then:

```
# place W2K8.TPCC.10-19-2007.04-01-PM.trace.csv.bz2 and W2K8.TPCC.10-19-2007.04-03-PM.trace.csv.bz2 in traces/
SEGS="04-01 04-03" NAME=0401_0403 bash scripts/trace/merge_traces.sh
```

The TPC-C trace is only needed for Sections 5.3 and 5.4.

### 5.2 Reproducing Figure 4 (FIO)

```
nohup caffeinate -i env WORKLOAD=fio VARIANT=_FIXALL SCHEMES="BASE ESP IES DES TES IDEAL" \
    bash scripts/run.sh > runs/Fig4_FIO.log 2>&1 &
```

After the run log ends with `>> all done`:

```
python3 scripts/analysis.py --dir runs/Fig4_FIO --schemes "BASE ESP IES DES TES IDEAL"
```

### 5.3 Reproducing Figure 6 (TPC-C)

```
nohup caffeinate -i env WORKLOAD=tpcc VARIANT=_FIXALL SCHEMES="BASE ESP IES DES TES IDEAL" \
    bash scripts/run.sh > runs/Fig6_TPC-C.log 2>&1 &
```

I-ES is by far the slowest scheme on TPC-C (about 14 hours on our machine; the other schemes take minutes). After the run log ends with `>> all done`:

```
python3 scripts/analysis.py --dir runs/Fig6_TPC-C --schemes "BASE ESP IES DES TES IDEAL" --title "TPC-C"
```

### 5.4 R/W Burst Experiment

Build the R/W burst trace (Section 3.3) from the TPC-C trace:

```
cd runs/fig6
python3 ../../scripts/trace/burst_trace.py tpcc_0401_0403.trace tpcc_0401_0403_burst3ms1pct.trace \
    --window-us 3000 --frac 0.01 --seed 20261209 --executed-lines 16113313
python3 ../../scripts/trace/writeburst_origburst.py tpcc_0401_0403.trace tpcc_0401_0403_burst3ms1pct.trace \
    tpcc_0401_0403_rd4_origburst3ms1pct_w9ms.trace --m 4 --window-us 3000 --write-window-us 9000 \
    --frac 0.01 --seed 20261209
cd ../..
```

Then run Ideal-ES on it:

```
nohup caffeinate -i env WORKLOAD=tpcc TRACE=tpcc_0401_0403_rd4_origburst3ms1pct_w9ms.trace \
    VARIANT=_FIXALL SCHEMES="IDEAL" OUT=runs/Fig6_TPC-C_rd4ob_w9ms_fixall \
    bash scripts/run.sh > runs/Fig6_TPC-C_rd4ob_w9ms_fixall.log 2>&1 &
```

After both this run and the Fig 6 run have finished, draw Fig 6 with the R/W burst result as an extra scheme (`RWB`):

```
mkdir -p runs/Fig6_TPC-C_RWburst
for s in BASE ESP IES DES TES IDEAL; do ln -s ../Fig6_TPC-C/$s runs/Fig6_TPC-C_RWburst/$s; done
ln -s ../Fig6_TPC-C_rd4ob_w9ms_fixall/IDEAL runs/Fig6_TPC-C_RWburst/RWB
python3 scripts/analysis.py --dir runs/Fig6_TPC-C_RWburst --schemes "BASE ESP IES DES TES IDEAL RWB" --title "TPC-C + R/W burst"
```

## 6. Experimental Results

Files produced by each experiment:

| File | Content |
|---|---|
| `runs/<experiment>.log` | `run.sh` output: start and end of each scheme and its completion status |
| `<OUT>/<scheme>/stdout.txt` | MQSim output, including the request counts and erase-suspension counters |
| `<OUT>/<scheme>/<workload>.IO_Flow.No_0.log_read` / `log_write` | one line per request: completion time (us), latency (us), size, LBA, arrival and enqueue time (ns) |
| `<OUT>/tail_latency.csv` | 99.9% / 99.99% / 99.999% / Max read and write latency per scheme, plus erase-suspension counters |
| `<OUT>/<OUT name>_tail_latency.png` / `.pdf` | the figure |
| `<OUT>/cache/` | latency histograms cached by `analysis.py` (recomputed when a log changes) |

## 7. Improvement Implementation

### 7.1 Progress-aware T-ES (PA-TES)

PA-TES adds a progress threshold `P` to the erase-age-based timeout mechanism. When an eligible read requests erase suspension, use D-ES if the timeout has been triggered or the current erase-step progress is at least `P`; otherwise, use I-ES.

`P` is the percentage of the current erase step's execution time already completed. `build.sh` enables `ERS_PROGRESS_AWARE_ENABLE`, keeps Local T-ES disabled, and sets `ERS_PROGRESS_THRESHOLD` in `src/sim/Sim_Defs.h` for each variant:

| Scheme | Progress threshold | Binary |
|---|---:|---|
| `PA60` | 60% | `MQSim_PA60` |
| `PA70` | 70% | `MQSim_PA70` |
| `PA80` | 80% | `MQSim_PA80` |
| `PA90` | 90% | `MQSim_PA90` |

### 7.2 Reproducing the PA-TES Experiments (FIO)

Run from the repository root after installing the dependencies in Section 2. We use the 4 KB random, 70% read, QD16 FIO workload described in Section 4.2. No external trace is needed.

Unlike the reproduction experiments in Section 5, the PA-TES experiments use `FIXALL=0`, `OPTS=0`, and `QFETCH=512`.

**Build the binaries.** In a fresh shell, compile the four PA-TES variants and the reference policies with optional fixes and optimizations disabled:

```bash
mkdir -p runs
FIXALL=0 OPTS=0 ONLY="BASE ESP IES DES IDEAL PA60 PA70 PA80 PA90" \
    bash scripts/build.sh
```

`TES` shares `MQSim_DES` with D-ES, as in Section 5.1. If an existing binary is skipped, use a fresh build tag (e.g. add `TAG=pa600_v2` when building and set `VARIANT=_pa600_v2` when running).

**Run the experiments.** Run all schemes for 600 seconds of simulated time, with timeout `N=64 ms` and one simulation job at a time:

```bash
WORKLOAD=fio VARIANT="" SCHEMES="BASE ESP IES DES TES PA60 PA70 PA80 PA90 IDEAL" \
    FIO_SEC=600 QFETCH=512 N=64 JOBS=1 OUT=runs/formal_600s \
    bash scripts/run.sh
```

Wait until the script finishes. Verify that each scheme has a completion summary and matching generated/serviced request counts before analyzing the results:

```bash
grep -H -E 'total requests generated|Simulation complete' runs/formal_600s/*/stdout.txt
```

Check the PA-TES threshold in each variant's `stdout.txt`. As in Section 5, existing completed or aborted runs may be skipped; use a new `OUT` directory when changing settings.

### 7.3 Threshold Sensitivity and Policy Comparison

**Threshold sensitivity.** Compare the four progress thresholds with I-ES, D-ES and the released T-ES. By default, `analysis.py` reports P99.9, P99.99, P99.999 and Max read/write latencies.

```bash
python3 scripts/analysis.py --dir runs/formal_600s \
    --schemes "IES DES TES PA60 PA70 PA80 PA90" --jobs 1 \
    --title "Progress-aware T-ES - 600s FIO"
```

Save the output before the next analysis, which otherwise overwrites the same CSV and figures:

```bash
mkdir -p runs/formal_600s/threshold_comparison
cp runs/formal_600s/{tail_latency.csv,formal_600s_tail_latency.png,formal_600s_tail_latency.pdf} \
    runs/formal_600s/threshold_comparison/
```

**Policy comparison.** Compare the selected threshold (PA60) with the six original policies using the same simulation outputs:

```bash
python3 scripts/analysis.py --dir runs/formal_600s \
    --schemes "BASE ESP IES DES TES PA60 IDEAL" --jobs 1 \
    --title "Comparison of Erase Suspension Policies"
```

```bash
mkdir -p runs/formal_600s/policy_comparison
cp runs/formal_600s/{tail_latency.csv,formal_600s_tail_latency.png,formal_600s_tail_latency.pdf} \
    runs/formal_600s/policy_comparison/
```

| Result | Directory |
|---|---|
| Simulation outputs | `runs/formal_600s/<scheme>/` |
| Threshold comparison (CSV, PNG, PDF) | `runs/formal_600s/threshold_comparison/` |
| Policy comparison (CSV, PNG, PDF) | `runs/formal_600s/policy_comparison/` |

The figures may differ in layout from the original presentation because the plotting script has since been updated.

## 8. References

- S. Kim, J. Bae, H. Jang, W. Jin, J. Gong, S. Lee, T. J. Ham, J. W. Lee. "Practical Erase Suspension for Modern Low-latency SSDs." USENIX ATC '19. https://www.usenix.org/conference/atc19/presentation/kim-shine
- Authors' simulator: https://github.com/SNU-ARC/MQSim-Practical-ERS-SUS
- MQSim: https://github.com/CMU-SAFARI/MQSim
- SNIA IOTTA TPC-C traces: http://iotta.snia.org/traces/131
