#!/usr/bin/env python3
"""
把 SNIA IOTTA #131 的 TPC-C ETW trace (W2K8.TPCC.*.trace.csv.bz2) 轉成 MQSim 的 ASCII trace

MQSim trace 格式 (src/host/ASCII_Trace_Definition.h), 每行 5 欄、空白分隔：
    <到達時間(ns)> <裝置編號> <起始 LBA(sector)> <大小(sector)> <類型: 0=寫, 1=讀>

處理方式：
  1. 只取 DiskRead / DiskWrite 事件, 且 DiskNum 在 --disks 內 (預設 0-15; 16、17 是 OS 與錄 trace 本身的 I/O)
  2. 到達時間 = TimeStamp - ElapsedTime (ETW 的 TimeStamp 是完成時間), 單位 µs
     依到達時間重新排序 (MQSim 要求時間單調遞增), 從 0 開始, 再 x1000 轉成 ns
     MQSim 實際上不看 XML 的 Time_Unit, 一律當成 ns
  3. 位址: SSD 邏輯空間切成 N 等份 (N = 選取的硬碟數）, 第 i 顆硬碟用第 i 份,
     offset(byte)/512 轉成 sector 後, 超出該份大小就取 modulo
  4. 大小: IOSize(byte)/512, 至少 1 個 sector
  5. 加 --align 時（預設不加）：起點往下對齊 4KB, 大小往上補到 4KB 的倍數, 讀寫都一樣
     這是我們自己的處理, 論文沒有提到

排序用串流方式: 檔案大致依完成時間排序, 用一個 heap 暫存 --window 秒內的事件
比目前讀到的時間早超過 window 的才輸出, 不用把整個檔案讀進記憶體
少數 ElapsedTime 比 window 還長的事件會遲到, 這些會被夾到上一筆輸出的時間, 並在最後統計中回報

用法：
  python3 scripts/trace/trace_handler.py traces/W2K8.TPCC.10-19-2007.04-01-PM.trace.csv.bz2 \
      -o runs/fig6/tpcc_16disk_small.trace
  # 只取前 60 秒：加 --duration 60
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
    # 和 MQSim 的 Logical_Address_Partitioning_Unit.cpp:137 一樣：每個 plane 各自取整數再加總
    # （先算全部再取整數會多出 32 個 sector，那些位址在 MQSim 裡會被 modulo 繞回前面）
    planes = int(g(dev, "Flash_Channel_Count") * g(dev, "Chip_No_Per_Channel")
                 * g(fl, "Die_No_Per_Chip") * g(fl, "Plane_No_Per_Die"))
    sectors_per_page = g(fl, "Page_Capacity") / SECTOR
    op = g(dev, "Overprovisioning_Ratio")
    per_plane = int(g(fl, "Block_No_Per_Plane") * g(fl, "Page_No_Per_Block") * sectors_per_page * (1.0 - op))
    return planes * per_plane


def parse_disks(spec):
    """'0-15' 或 '0,1,2,9-15' -> 排序過的 list"""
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
    ap.add_argument("input", help="W2K8.TPCC.*.trace.csv.bz2（或已解壓的 .csv）")
    ap.add_argument("-o", "--output", default="tpcc_16disk_small.trace", help="輸出的 MQSim trace 路徑")
    ap.add_argument("--config", default=os.path.join(os.path.dirname(__file__), "..", "..", "atc19",
                                                      "LowLatency-SSD_240GB-Config.xml"),
                    help="SSD config XML，用來計算邏輯容量")
    ap.add_argument("--logical-sectors", type=int, default=None,
                    help="直接指定 SSD 邏輯容量（sector 數），會覆蓋 --config 算出的值")
    ap.add_argument("--disks", default="0-15", help="要保留的 DiskNum，例如 0-15 或 0-7,9-15")
    ap.add_argument("--duration", type=float, default=None,
                    help="只輸出前幾秒（trace 時間），預設整個檔案")
    ap.add_argument("--window", type=float, default=10.0,
                    help="重新排序的暫存視窗（秒），預設 10")
    ap.add_argument("--align", action="store_true",
                    help="起點往下對齊 4KB、大小往上補到 4KB 的倍數（預設不對齊，保留原始位址）")
    args = ap.parse_args()

    disks = parse_disks(args.disks)
    disk_index = {d: i for i, d in enumerate(disks)}

    logical = args.logical_sectors or logical_sectors_from_config(args.config)
    # 保留最後一個 sector 不用：MQSim 的 IO_Flow_Trace_Based::Get_statistics() 遇到
    # 「請求的最後一個 sector 剛好是裝置最後一個 sector」會陷入無限迴圈
    region = ((logical - 1) // len(disks)) // SECTORS_PER_PAGE * SECTORS_PER_PAGE  # 對齊 4KB
    window_us = int(args.window * 1_000_000)
    duration_us = None if args.duration is None else int(args.duration * 1_000_000)

    print(f"輸入        : {args.input}")
    print(f"輸出        : {args.output}")
    print(f"保留硬碟    : {disks}")
    print(f"SSD 邏輯容量: {logical} sectors ({logical * SECTOR / 1e9:.1f} GB)")
    print(f"每顆硬碟區段: {region} sectors ({region * SECTOR / 1e9:.2f} GB)")
    print(f"截取長度    : {'整個檔案' if duration_us is None else f'{args.duration} 秒'}")
    print(f"對齊 4KB    : {'是' if args.align else '否'}")
    sys.stdout.flush()

    # 統計
    n_lines = 0
    n_events = 0
    n_skipped_disk = defaultdict(int)
    per_disk = defaultdict(lambda: [0, 0, 0])  # [reads, writes, max_end_sector]
    n_wrapped = 0          # offset 超出區段，取了 modulo
    n_clamped_end = 0      # 請求跨越區段尾端，起點往前移
    n_late = 0             # 遲到的事件（時間被夾到上一筆）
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
                continue  # header 區裡欄位名稱那兩行
            n_events += 1

            if disk not in disk_index:
                n_skipped_disk[disk] += 1
                continue

            is_read = f[0].strip() == b"DiskRead"
            typ = 1 if is_read else 0
            sectors = max(1, -(-size // SECTOR))  # 無條件進位
            off_sec = offset // SECTOR
            if args.align:
                off_sec -= off_sec % SECTORS_PER_PAGE
                sectors = -(-sectors // SECTORS_PER_PAGE) * SECTORS_PER_PAGE

            st = per_disk[disk]
            st[0 if is_read else 1] += 1
            st[2] = max(st[2], off_sec + sectors)

            # 位址映射：第 i 顆硬碟 -> 第 i 個區段，超出就取 modulo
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

            # 比目前時間早超過 window 的事件已經不會再有更早的進來, 可以輸出
            while heap and heap[0][0] < max_ts_seen - window_us:
                emit(heapq.heappop(heap))
                if stop:
                    break
            if stop:
                break

            if n_events % 2_000_000 == 0:
                rel = 0 if first_issue is None else (last_out_us - first_issue) / 1e6
                print(f"  已處理 {n_events:,} 個 disk 事件，輸出 {n_out:,} 筆，trace 時間 {rel:.1f}s，"
                      f"經過 {time.time() - t0:.0f}s")
                sys.stdout.flush()

        # 檔案讀完, 把 heap 剩下的全部輸出
        while heap and not stop:
            emit(heapq.heappop(heap))
    finally:
        out.close()
        if proc is not None:
            proc.kill()
            proc.wait()

    # 統計
    dur = 0 if first_issue is None else (last_out_us - first_issue) / 1e6
    print("\n================ 統計 ================")
    print(f"輸出筆數      : {n_out:,}")
    if n_out:
        print(f"讀取比例      : {n_out_read / n_out * 100:.1f}%")
        print(f"trace 長度    : {dur:.1f} 秒，平均 {n_out / max(dur, 1e-9):,.0f} IOPS")
    print(f"遲到被夾時間  : {n_late:,}（若很多，加大 --window）")
    print(f"offset 取 modulo: {n_wrapped:,}；跨區段尾端被往前移: {n_clamped_end:,}")
    print(f"被排除的硬碟  : {dict(sorted(n_skipped_disk.items()))}")
    print("各硬碟（讀 / 寫 / 最大位址 GB）：")
    for d in disks:
        r, w, mx = per_disk[d]
        print(f"  disk {d:2d}: {r:>10,} / {w:>10,} / {mx * SECTOR / 1e9:8.2f}")
    print(f"經過時間      : {time.time() - t0:.0f} 秒")
    print("注意：統計是到截取點為止；若有 --duration，各硬碟數字可能包含少量超出截取點但已讀入的事件。")


if __name__ == "__main__":
    main()
