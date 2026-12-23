#!/usr/bin/env python3
"""
Convert a SNIA IOTTA #131 TPC-C ETW trace (W2K8.TPCC.*.trace.csv.bz2) into an MQSim ASCII trace (Fig 6).

MQSim trace format (src/host/ASCII_Trace_Definition.h), 5 space-separated columns:
    <arrival (ns)> <device> <start LBA (sector)> <size (sectors)> <type: 0 = write, 1 = read>

Conversion:
  1. Keep DiskRead / DiskWrite events of the disks in --disks (default 0-15; 16+ are OS and tracing I/O).
  2. Arrival = TimeStamp - ElapsedTime (ETW records completion time), in us; events are re-sorted,
     shifted to start at 0 and converted to ns.
  3. Address: the SSD logical space is split into one equal region per disk; disk i uses region i and
     offsets beyond the region wrap around (modulo).
  4. Size: bytes / 512, rounded up, at least 1 sector.
  5. --align (off by default): start rounded down and size rounded up to 4KB (our choice, not in the paper).

Sorting streams the file through a heap that holds --window seconds of events. Events later than the window
are clamped to the previous output time and counted in the summary.

Usage:
  python3 scripts/trace/trace_handler.py traces/W2K8.TPCC.10-19-2007.04-01-PM.trace.csv.bz2 -o runs/fig6/segs/04-01.trace
  --duration 60   keep only the first 60 s
"""
import argparse
import heapq
import os
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from collections import defaultdict

SECTOR = 512
SECTORS_PER_PAGE = 8  # 4KB page


def logical_sectors_from_config(path):
    root = ET.parse(path).getroot()
    dev = root.find("Device_Parameter_Set")
    fl = dev.find("Flash_Parameter_Set")
    g = lambda node, tag: float(node.find(tag).text)
    # same as MQSim Logical_Address_Partitioning_Unit.cpp:137: round per plane, then sum
    # (rounding the total gives 32 extra sectors that MQSim wraps back to the start)
    planes = int(g(dev, "Flash_Channel_Count") * g(dev, "Chip_No_Per_Channel")
                 * g(fl, "Die_No_Per_Chip") * g(fl, "Plane_No_Per_Die"))
    sectors_per_page = g(fl, "Page_Capacity") / SECTOR
    op = g(dev, "Overprovisioning_Ratio")
    per_plane = int(g(fl, "Block_No_Per_Plane") * g(fl, "Page_No_Per_Block") * sectors_per_page * (1.0 - op))
    return planes * per_plane


def parse_disks(spec):
    """'0-15' or '0,1,2,9-15' -> sorted list"""
    out = set()
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-")
            out.update(range(int(a), int(b) + 1))
        elif part:
            out.add(int(part))
    return sorted(out)


def open_trace(path):
    if path.endswith(".bz2"):
        for tool in ("lbzip2", "pbzip2", "bzip2"):
            exe = shutil.which(tool)
            if exe:
                proc = subprocess.Popen([exe, "-dc", path], stdout=subprocess.PIPE,
                                        bufsize=1 << 20)
                return proc, iter(lambda: proc.stdout.readline(), b"")
        import bz2
        f = bz2.open(path, "rb")
        return None, f
    f = open(path, "rb")
    return None, f


EVENT_RE = re.compile(rb"^\s*Disk(Read|Write),")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help="W2K8.TPCC.*.trace.csv.bz2 (or the decompressed .csv)")
    ap.add_argument("-o", "--output", default="tpcc_16disk_small.trace", help="output MQSim trace path")
    ap.add_argument("--config", default=os.path.join(os.path.dirname(__file__), "..", "..", "atc19",
                                                      "LowLatency-SSD_240GB-Config.xml"),
                    help="SSD config XML, used for the logical capacity")
    ap.add_argument("--logical-sectors", type=int, default=None,
                    help="SSD logical capacity in sectors (overrides --config)")
    ap.add_argument("--disks", default="0-15", help="DiskNum values to keep, e.g. 0-15 or 0-7,9-15")
    ap.add_argument("--duration", type=float, default=None,
                    help="keep only the first N seconds of trace time (default: whole file)")
    ap.add_argument("--window", type=float, default=10.0,
                    help="re-sort window in seconds, default 10")
    ap.add_argument("--align", action="store_true",
                    help="round start down and size up to 4KB (default: keep original addresses)")
    args = ap.parse_args()

    disks = parse_disks(args.disks)
    disk_index = {d: i for i, d in enumerate(disks)}

    logical = args.logical_sectors or logical_sectors_from_config(args.config)
    # leave the last sector unused: MQSim's IO_Flow_Trace_Based::Get_statistics() loops forever
    # when a request ends exactly on the device's last sector
    region = ((logical - 1) // len(disks)) // SECTORS_PER_PAGE * SECTORS_PER_PAGE  # 4KB aligned
    window_us = int(args.window * 1_000_000)
    duration_us = None if args.duration is None else int(args.duration * 1_000_000)

    print(f"Input            : {args.input}")
    print(f"Output           : {args.output}")
    print(f"Disks kept       : {disks}")
    print(f"SSD logical size : {logical} sectors ({logical * SECTOR / 1e9:.1f} GB)")
    print(f"Region per disk  : {region} sectors ({region * SECTOR / 1e9:.2f} GB)")
    print(f"Duration         : {'whole file' if duration_us is None else f'{args.duration} s'}")
    print(f"4KB aligned      : {'yes' if args.align else 'no'}")
    sys.stdout.flush()

    n_lines = 0
    n_events = 0
    n_skipped_disk = defaultdict(int)
    per_disk = defaultdict(lambda: [0, 0, 0])  # [reads, writes, max_end_sector]
    n_wrapped = 0          # offset beyond the region, wrapped
    n_clamped_end = 0      # request crossing the region end, start moved back
    n_late = 0             # late events (time clamped to the previous output)
    n_out = 0
    n_out_read = 0
    first_issue = None
    last_out_us = None
    max_ts_seen = 0

    heap = []  # (issue_us, seq, lba, sectors, type)
    seq = 0
    stop = False
    t0 = time.time()

    proc, lines = open_trace(args.input)
    out = open(args.output, "w", buffering=1 << 20)

    def emit(item):
        nonlocal n_out, n_out_read, first_issue, last_out_us, n_late, stop
        issue_us, _, lba, sectors, typ = item
        if first_issue is None:
            first_issue = issue_us
        if last_out_us is not None and issue_us < last_out_us:
            n_late += 1
            issue_us = last_out_us
        rel = issue_us - first_issue
        if duration_us is not None and rel > duration_us:
            stop = True
            return
        last_out_us = issue_us
        out.write(f"{rel * 1000} 0 {lba} {sectors} {typ}\n")
        n_out += 1
        n_out_read += typ

    try:
        for raw in lines:
            n_lines += 1
            if not EVENT_RE.match(raw):
                continue
            f = raw.split(b",", 9)
            try:
                ts = int(f[1])
                offset = int(f[5], 16)
                size = int(f[6], 16)
                elapsed = int(f[7])
                disk = int(f[8])
            except ValueError:
                continue  # the two column-name lines in the header
            n_events += 1

            if disk not in disk_index:
                n_skipped_disk[disk] += 1
                continue

            is_read = f[0].strip() == b"DiskRead"
            typ = 1 if is_read else 0
            sectors = max(1, -(-size // SECTOR))  # round up
            off_sec = offset // SECTOR
            if args.align:
                off_sec -= off_sec % SECTORS_PER_PAGE
                sectors = -(-sectors // SECTORS_PER_PAGE) * SECTORS_PER_PAGE

            st = per_disk[disk]
            st[0 if is_read else 1] += 1
            st[2] = max(st[2], off_sec + sectors)

            # address mapping: disk i -> region i, wrap around beyond the region
            if off_sec >= region:
                n_wrapped += 1
            in_reg = off_sec % region
            if in_reg + sectors > region:
                n_clamped_end += 1
                in_reg = region - sectors
            lba = disk_index[disk] * region + in_reg

            issue = ts - elapsed
            heapq.heappush(heap, (issue, seq, lba, sectors, typ))
            seq += 1
            max_ts_seen = max(max_ts_seen, ts)

            # events older than the window can no longer be preceded by new ones
            while heap and heap[0][0] < max_ts_seen - window_us:
                emit(heapq.heappop(heap))
                if stop:
                    break
            if stop:
                break

            if n_events % 2_000_000 == 0:
                rel = 0 if first_issue is None else (last_out_us - first_issue) / 1e6
                print(f"  {n_events:,} disk events processed, {n_out:,} written, trace time {rel:.1f}s, "
                      f"elapsed {time.time() - t0:.0f}s")
                sys.stdout.flush()

        # end of file: flush the heap
        while heap and not stop:
            emit(heapq.heappop(heap))
    finally:
        out.close()
        if proc is not None:
            proc.kill()
            proc.wait()

    dur = 0 if first_issue is None else (last_out_us - first_issue) / 1e6
    print("\n================ Summary ================")
    print(f"Output lines     : {n_out:,}")
    if n_out:
        print(f"Read ratio       : {n_out_read / n_out * 100:.1f}%")
        print(f"Trace length     : {dur:.1f} s, {n_out / max(dur, 1e-9):,.0f} IOPS")
    print(f"Late (clamped)   : {n_late:,} (increase --window if many)")
    print(f"Wrapped offsets  : {n_wrapped:,}; moved back at region end: {n_clamped_end:,}")
    print(f"Excluded disks   : {dict(sorted(n_skipped_disk.items()))}")
    print("Per disk (reads / writes / max address GB):")
    for d in disks:
        r, w, mx = per_disk[d]
        print(f"  disk {d:2d}: {r:>10,} / {w:>10,} / {mx * SECTOR / 1e9:8.2f}")
    print(f"Elapsed          : {time.time() - t0:.0f} s")
    print("Note: counts stop at the cut-off; with --duration a few events past it may be included per disk.")


if __name__ == "__main__":
    main()
