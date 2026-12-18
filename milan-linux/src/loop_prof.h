// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// loop_prof.h - milan-mediad -Z: what each pass of a loop (loop.h) took, phase by phase, and what its core did
// meanwhile. Instrumentation only: it changes nothing the loops do, and nothing at all without -Z.
//
// A pass runs from the end of the loop's spin to the end of its work. For each pass, the loop thread records:
// - the arch counter (cntvct_el0, read in user space; CLOCK_MONOTONIC_RAW on a host) at each phase's end: the
//   talker's counter read, source ring, frame build, pace, send (the sendto's return) and counting; the
//   listener's counter read, RX poll, packet socket, ring (the AF_XDP descriptors), CRF and drain;
// - its own PMU counters (perf_event_open on this thread, any CPU, user, kernel and EL2, the group pinned):
//   CPU_CYCLES, INST_RETIRED, L1D_CACHE_REFILL, L2D_CACHE_REFILL, BUS_ACCESS and the Cortex-A53's LD_DEP_STALL
//   (0xE7, the cycles the Wr stage waits on a load miss; linux tools/perf/pmu-events/arch/arm64/arm/cortex-a53/
//   pipeline.json). They are read at the pass's start and end, so both the pass and the spin before it have
//   counts. All six are read in user space (mrs pmevcntr<n>_el0 through each event's mmap page), which needs sysctl
//   kernel.perf_user_access=1 (arm64, linux >= 5.17) and the events opened with config1 bit 1, "rdpmc"
//   (drivers/perf/arm_pmuv3.c). Otherwise cycles and instructions alone, one read() of the two per read; what a
//   read costs is measured when the counters open. AVB_LOOP_PROF=0: no PMU at all, the passes are timed only;
// - the gPTP time of its start, and how late its spin ended (after the time the spin waited for);
// - the prefetch the loop made in that spin, if any (loop_prefetch.h; AVB_LOOP_PREFETCH, which unlike this record
//   changes what the loop does): its ticks, its cycles (user-space reads only) and its lines, or that it was
//   skipped, under AVB_LOOP_PREFETCH_MIN_US left. The 10 s line counts both.
// A pass is slow when it ends more than AVB_LOOP_SLOW_US (default 60 us) after its spin was due, so a spin that
// ends late counts. A slow pass goes into a ring that the main thread empties into PROF_FILE (tmpfs) every 10 s
// (rtc_poll_tick), one line each; syslog gets one short line per loop, the counts of passes over 60, 100 and
// 150 us (busybox syslogd cuts a message at 256 bytes). The loop side makes no syscall per pass (but the read()
// above, and the re-arm below) and takes no lock.
//
// No counter interrupts a loop's core. One that did cost a loop up to 190 us: the interrupt feeds the kernel's
// entropy pool, whose per-CPU timer wakes ktimers, FIFO above the loops (image 6 fix4). The driver arms each counter
// to interrupt after 2^31 events, whatever the event is opened for, so 1.5 s of cycles at 1.4 GHz:
// - the cycles are opened 64 bits wide (config1 bit 0, "long"): the cycle counter is, and 2^63 cycles are 200 years;
// - the Cortex-A53's event counters are 32 bits wide (PMUv3 before v8.5), and the driver chains two into 64 bits only
//   for an event that user space does not read. So with user reads each event is re-armed long before 2^31: it is
//   opened as a sampling event of that period, and PERF_EVENT_IOC_PERIOD gives the counter the whole period again.
//   The loop does it itself, in its spin before the prefetch, one event at a time, each every PROF_REARM_EVERY_NS;
//   on the thread's own core the kernel runs it in the call, with no IPI. An A53 at 1.4 GHz retires at most two
//   instructions a cycle, so 2^31 takes 767 ms at least (the other events come slower);
// - with read(), the instructions are opened "long" too, on two chained counters.
//
// Reading a slow pass:
// - cycles per us far under the core's clock (the 10 s line gives it): the core did not run this thread in
//   non-secure EL0, EL1 or EL2 for that long. The PMU does not count in the secure world (firmware), and a
//   switch-out or an interrupt would show in the kernel's trace;
// - a low IPC with many L2 refills, bus accesses or load-miss stall cycles: a memory stall;
// - normal counts, with the time in "send": the driver or the hardware.

#ifndef MILAN_LOOP_PROF_H
#define MILAN_LOOP_PROF_H

#include <stdatomic.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <time.h>

#define PROF_PHASES 6u          // the counter read, four marks, the last phase to the pass's end
#define PROF_EV 6u              // the PMU events, in prof_ev_name's order (cycles first)
#define PROF_RING 256u          // slow passes the ring holds between two of the main thread's reads (10 s)
#define PROF_SLOW_US 60u        // AVB_LOOP_SLOW_US's default
#define PROF_OVER 3u            // the 10 s counts: over the slow threshold, 100 us, 150 us
#define PROF_LINE 640u          // a slow pass's line in PROF_FILE: its buffer (rtc_poll.c)
#define PROF_SAY 190u           // a syslog line's buffer: under busybox syslogd's 256 bytes with its header
#define PROF_FILE "/run/avb/loop-slow.log"
#define PROF_FILE_MAX (16u << 20) // bytes: then it becomes PROF_FILE ".1" (the one before goes) and starts again
#define PROF_PERIOD 0x7fffffffu // a 32-bit counter's events between two re-arms, at most: the driver's own limit
#define PROF_REARM_EVERY_NS 400000000 // each event's re-arm,
#define PROF_REARM_LATE_NS 40000000   // put off this long at most while the spin
#define PROF_REARM_LEFT_NS 30000      // has less than this left

enum prof_mode {
	PROF_OFF = 0,           // not opened (yet)
	PROF_RDPMC,             // every counter, read in user space
	PROF_READ_CI,           // cycles and instructions, one read()
	PROF_NONE,              // no counters: AVB_LOOP_PROF=0, or perf_event_open failed or they do not count (`err`)
};

// the prefetch in a pass's spin (loop_prefetch.h)
enum { PROF_PF_OFF = 0, PROF_PF_DONE, PROF_PF_SKIPPED };

// one slow pass, as the loop thread recorded it; times in the arch counter's ticks
struct prof_rec {
	uint64_t pass;                  // its number since the counters opened
	int64_t gptp_ns;                // its start, on gPTP time
	int64_t late_ns;                // its spin's end after the time the spin waited for
	uint32_t phase[PROF_PHASES];    // each phase's ticks
	uint32_t spin_ticks;            // from the previous pass's end to this one's start
	uint8_t have;                   // bit 0: `work` holds counts, bit 1: `spin` does, bit 2: `pf_cycles` does
	uint8_t pf;                     // the prefetch in the spin before it: PROF_PF_*
	uint16_t pf_lines;              // the lines it issued
	uint32_t pf_ticks;              // what it took
	uint64_t pf_cycles;
	uint32_t rearm_ticks;           // a counter's re-arm in that spin: what it took (0: none)
	uint64_t work[PROF_EV];         // counter deltas over the pass
	uint64_t spin[PROF_EV];         // and over the spin before it
};

struct loop_prof {
	// set before the loop thread runs (talker.c, listener.c): the phases' names, PROF_PHASES of them
	const char *const *names;

	// the loop thread's when it opens the counters (prof_open), then read-only; the main thread reads them after
	// `ready` (acquire)
	_Atomic bool ready;
	_Atomic int mode;               // enum prof_mode
	int err;                        // errno of a failed open, or of counters that do not count
	bool pmu_on;                    // AVB_LOOP_PROF (default 1): the PMU counters
	unsigned n_ev;                  // counters read: PROF_EV, 2 (PROF_READ_CI), 0
	uint32_t read_ns;               // one counter read's cost, measured at open
	uint64_t hz;                    // the arch counter's ticks per second
	uint64_t ns_q32;                // ns per tick << 32
	unsigned slow_us;               // AVB_LOOP_SLOW_US
	bool pf_on;                     // AVB_LOOP_PREFETCH (default 1): the prefetch in the spin (loop_prefetch.h)
	unsigned pf_min_us;             // AVB_LOOP_PREFETCH_MIN_US (default 20): only with this much of the spin left
	int64_t over_ns[PROF_OVER];     // slow_us, 100 us, 150 us

	// the loop thread's only
	int fd[PROF_EV];
	void *page[PROF_EV];
	unsigned np;                    // marks so far in this pass
	uint64_t t0;                    // this pass's start (ticks)
	uint64_t stamp[PROF_PHASES];    // each phase's end
	int64_t gptp_ns, late_ns;
	uint64_t c0[PROF_EV];           // counters at this pass's start
	bool c0_ok;
	uint64_t t_end;                 // the previous pass's end (ticks), 0 before the first
	uint64_t c_end[PROF_EV];        // its counters
	bool c_end_ok;
	uint8_t pf;                     // this pass's prefetch, PROF_PF_*, and its cost (prof_pf_end)
	uint16_t pf_lines;
	uint32_t pf_ticks;
	uint64_t pf_cycles;
	bool pf_cycles_ok;
	unsigned rearm_ev;              // the event to re-arm next (0: none to, the cycles are 64 bits wide),
	uint64_t rearm_at[PROF_EV];     // and when each is due (ticks)
	uint32_t rearm_ticks;           // this pass's re-arm, what it took

	// written by the loop thread alone (plain load + store), read by the main thread
	_Atomic uint64_t passes;
	_Atomic uint64_t over[PROF_OVER];
	_Atomic uint64_t cycles;        // over every pass and spin with counts, against
	_Atomic uint64_t cycle_ticks;   // the ticks they took: the core's cycles per us
	_Atomic uint64_t drops;         // slow passes the full ring had no room for
	_Atomic uint64_t pf_done;       // prefetches made,
	_Atomic uint64_t pf_skipped;    // and not made: under pf_min_us of the spin left
	_Atomic uint64_t rearms;        // counters re-armed,
	_Atomic uint64_t rearm_max;     // and the longest it took (ticks)
	// the ring: single producer (the loop thread), single consumer (the main thread)
	_Atomic uint32_t head, tail;
	struct prof_rec ring[PROF_RING];
};

#if defined(__aarch64__)
static inline uint64_t prof_ticks(void)
{
	uint64_t v;
	// isb: not read ahead of the code before it
	__asm__ volatile("isb\n\tmrs %0, cntvct_el0" : "=r"(v) : : "memory");
	return v;
}
#else
static inline uint64_t prof_ticks(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC_RAW, &ts);
	return (uint64_t)ts.tv_sec * 1000000000u + (uint64_t)ts.tv_nsec;
}
#endif

static inline int64_t prof_ns(const struct loop_prof *p, uint64_t ticks)
{
	return (int64_t)(((unsigned __int128)ticks * p->ns_q32) >> 32);
}

// The loop thread, when it goes into busy mode (loop_follow): the clock, the settings, the counters. Never
// fails: without counters (PROF_NONE, `err`) the passes are still timed. prof_close closes them.
void prof_open(struct loop_prof *p);
void prof_close(struct loop_prof *p);
// The loop thread, each pass: at its start (the spin's end), its gPTP time and lateness once it has them, at each
// phase's end, and at its end. p NULL: nothing (not in busy mode).
void prof_begin(struct loop_prof *p);
static inline void prof_when(struct loop_prof *p, int64_t gptp_ns, int64_t late_ns)
{
	if (p != NULL) {
		p->gptp_ns = gptp_ns;
		p->late_ns = late_ns;
	}
}
static inline void prof_mark(struct loop_prof *p)
{
	if (p != NULL && p->np < PROF_PHASES - 1u) {
		p->stamp[p->np++] = prof_ticks();
	}
}
void prof_end(struct loop_prof *p);

// prof_end's bookkeeping, apart for the tests: the pass that started at t0 with stamp[0..np) ended at t_end with
// counters c (c_ok), after the previous one's t_end and c_end: the counts, and the ring when it is slow.
void prof_account(struct loop_prof *p, uint64_t t_end, const uint64_t *c, bool c_ok);

// A user-space counter read (perf_event_mmap_page): the event's offset and the counter's raw value, pmc_width bits
// of it (tools/lib/perf/mmap.c).
static inline uint64_t prof_pmc_count(int64_t offset, uint64_t raw, unsigned width)
{
	int64_t v = (int64_t)(raw << (64u - width)) >> (64u - width);
	return (uint64_t)(offset + v);
}

// The loop thread, its spin's prefetch (loop_prefetch.h): when the spin has `left_ns` to go, whether to make it now
// (prefetch on, pf_min_us or more left); a skip is counted.
bool prof_pf_due(struct loop_prof *p, int64_t left_ns);
// Around the prefetch: its start, then its end with the lines it issued; the cost goes to the next pass's record.
// The cycles only when the counters are read in user space (PROF_RDPMC); a read() would cost more than the prefetch.
struct prof_pf {
	uint64_t t;
	uint64_t c;
	bool c_ok;
};
void prof_pf_begin(struct loop_prof *p, struct prof_pf *m);
void prof_pf_end(struct loop_prof *p, const struct prof_pf *m, unsigned lines);

// The loop thread, in its spin: whether a counter's re-arm is due (cheap: the last pass's end against its time).
static inline bool prof_rearm_due(const struct loop_prof *p)
{
	return p != NULL && p->rearm_ev != 0u && p->t_end >= p->rearm_at[p->rearm_ev];
}
// Then, with `left_ns` of the spin to go: re-arms that one, or puts it off (PROF_REARM_LEFT_NS, PROF_REARM_LATE_NS).
void prof_rearm(struct loop_prof *p, int64_t left_ns);
// The loop thread, in an idle wait between two runs of slots: its counters re-armed as they come due, and the next
// pass recorded without the spin before it.
void prof_idle(struct loop_prof *p);
// prof_rearm's two halves around the system call, apart for the tests: the event to re-arm now (0: none), and its
// bookkeeping, re-armed at t in `ticks`.
unsigned prof_rearm_pick(const struct loop_prof *p, int64_t left_ns);
void prof_rearm_done(struct loop_prof *p, uint64_t t, uint64_t ticks);

// The main thread: the oldest slow pass not yet taken, false when none.
bool prof_take(struct loop_prof *p, struct prof_rec *r);
// The main thread: one line for a slow pass ("<loop> slow pass ...") into buf; its length.
size_t prof_format(const struct loop_prof *p, const char *loop, const struct prof_rec *r, char *buf, size_t len);
// The main thread: how the counters were opened ("<loop> loop PMU: ..."), and what is recorded and done in the spin
// ("<loop> loop: ..."), each one line of syslog.
size_t prof_describe(const struct loop_prof *p, const char *loop, char *buf, size_t len);
size_t prof_settings(const struct loop_prof *p, const char *loop, char *buf, size_t len);

// The main thread's syslog line every 10 s: what its counts moved by, and the slow passes written and lost.
struct prof_sum {
	uint64_t passes, over[PROF_OVER], cycles, cycle_ticks, pf_done, pf_skipped, rearms;
	uint64_t written, lost;
	int file_err;                   // errno of the file's last failure, 0: none
};
size_t prof_summary(const struct loop_prof *p, const char *loop, const struct prof_sum *s, char *buf, size_t len);

// The main thread's file of slow passes: appended to, a line each; at `max` bytes it becomes "<path>.1".
struct prof_file {
	const char *path;
	uint64_t max;
	int fd;                         // -1: not open
	uint64_t size;
	int err;                        // errno of the last failure, 0 once a line is written
};
// One line, its newline added; opens the file when it is not. False when it could not be written (`err`).
bool prof_file_line(struct prof_file *f, const char *line);
void prof_file_close(struct prof_file *f);
extern const char *const prof_ev_name[PROF_EV];

#endif // MILAN_LOOP_PROF_H
