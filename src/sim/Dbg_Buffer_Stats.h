#ifndef DBG_BUFFER_STATS_H
#define DBG_BUFFER_STATS_H

// Diagnostics for the write buffers of Data_Cache_Manager_Flash_Advanced (only compiled when DBG_BUFFER_STATS is true).
// Nothing here changes simulator behavior: it only records time-weighted occupancy, blocking episodes and per-write timestamps.

#include "Sim_Defs.h"

#if (DBG_BUFFER_STATS)
#include <cstdint>
#include <unordered_map>

#define DBG_MAX_CHIP_BUFFERS (32)
#define DBG_RING_BUCKETS (8)   // occupancy buckets (pages): 0, 1-7, 8-15, 16-63, 64-255, 256-1023, 1024..full-1, full

// Per-write device-side timestamps (ns), handed from the device to the host by NVMe command id
struct Dbg_Write_Trace
{
	sim_time_type Init;             // SQE arrived at the device (User_Request::STAT_InitiationTime)
	sim_time_type Data_arrived;     // write data DMA finished, request segmented and handed to the cache
	sim_time_type Last_dram_submit; // last DRAM write for this request was requested (after all pages were accepted)
	sim_time_type Last_dram_start;  // that DRAM write started (it may wait for the shared DRAM channel)
	sim_time_type Device_done;      // cache reported the request as serviced
	unsigned int Ring_rejects;      // how many times one of its pages found its chip buffer full
};
extern std::unordered_map<uint16_t, Dbg_Write_Trace> gDbgWriteTrace;

extern size_t gnDbgRingRejectTr;        // page insertions rejected because the chip buffer was full
extern size_t gnDbgRingBlockedReq;      // write requests that had at least one rejected page
extern size_t gnDbgFlushedWritePages;   // user pages flushed from chip buffers to flash (step 3)
extern size_t gnDbgEvictWritePages;     // dirty cache slots evicted and written to flash
extern size_t gnDbgCompletedWritePages; // USERIO/CACHE programs reported back to the data cache
extern size_t gnDbgRedispatchedWrite;   // FIX_BARRIER_WRITE_REDISPATCH: parked writes re-translated and submitted
extern size_t gnDbgRedispatchedRead;    // FIX_BARRIER_READ_REDISPATCH: parked reads re-translated and submitted

void Dbg_ring_update(unsigned int chip, unsigned int new_occupancy, unsigned int ring_capacity);
void Dbg_bp_update(size_t depth, size_t limit, size_t leaked);
void Dbg_bp_flush_pending(bool pending);
void Dbg_buffer_report();

// Periodic (60 simulated seconds) cumulative report, for per-window throughput analysis
extern size_t gnDbgHostWritePages;        // user write pages handed to the data cache (one per transaction at arrival)
extern size_t gnDbgCoalesceCacheHit;      // write pages absorbed by an existing cache slot (step 1, no new flash write)
extern size_t gnDbgCoalesceRingDup;       // write pages dropped because the LPA was already waiting in its chip buffer (step 2)
extern size_t gnDbgGCWritePagesDone;      // GC page movements whose program completed
extern size_t gnDbgGCStarted;             // GC victims selected
extern sim_time_type gDbgNextWindow;
void Dbg_window_report();                 // prints one DBG_WIN line with cumulative values (defined in GC_and_WL_Unit_Base.cpp)
void Dbg_window_final();                  // same, at the end of the simulation
void Dbg_buffer_cumulative(long double& bp_area, size_t& bp_window_max, long double& ring_area, unsigned int& ring_window_max,
	sim_time_type& bp_at_limit_ns, sim_time_type& flush_pending_ns);//closes open intervals at the current time; resets the window maxima
#define DBG_WINDOW_NS (60ULL * 1000000000ULL)
#define DBG_WINDOW_CHECK() { if (Simulator->Time() >= gDbgNextWindow) Dbg_window_report(); }
#endif

#endif // !DBG_BUFFER_STATS_H
