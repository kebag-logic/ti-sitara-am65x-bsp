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
//   CPU_CYCLES, INST_RETIRED, L2D_CACHE_REFILL and the Cortex-A53's LD_DEP_STALL (0xE7, the cycles the Wr stage
//   waits on a load miss; linux tools/perf/pmu-events/arch/arm64/arm/cortex-a53/pipeline.json). They are read at the
//   pass's start and end, so both the pass and the spin before it have counts, and always in user space (mrs), which
//   needs sysctl kernel.perf_user_access=1 (arm64, linux >= 5.17). With 0 there are no counts, the passes are timed
//   only: a read() would be a system call of the loop. What a read costs is measured when the counters open.
//   AVB_LOOP_PROF=0: no PMU at all;
// - the gPTP time of its start, and how late its spin ended (after the time the spin waited for);
// - the prefetch the loop made in that spin, if any (loop_prefetch.h; AVB_LOOP_PREFETCH, which unlike this record
//   changes what the loop does): its ticks, its cycles (user-space reads only) and its lines, or that it was
//   skipped, under AVB_LOOP_PREFETCH_MIN_US left. The 10 s line counts both.
// A pass is slow when it ends more than AVB_LOOP_SLOW_US (default 60 us) after its spin was due, so a spin that
// ends late counts. A slow pass goes into a ring that the main thread empties into PROF_FILE (tmpfs) every 10 s
// (rtc_poll_tick), one line each; syslog gets one short line per loop, the counts of passes over 60, 100 and
// 150 us (busybox syslogd cuts a message at 256 bytes). The loop side makes no system call, takes no lock and wakes
// nobody: the main thread looks at the counts and the ring on its own timer.
//
// That line also counts the system calls the loop made other than its socket's sendto and recvfrom ("other syscalls",
// prof_syscalls): 0 while it streams. It is the code that counts them, at every place a loop can make one; that the
// count is complete, the kernel's side says in tests/test_loop_syscalls.c (a seccomp filter on the loops' threads).
//
// No counter interrupts a loop's core, and none is ever re-armed. One that did interrupt cost a loop up to 190 us: the
// interrupt feeds the kernel's entropy pool, whose per-CPU timer wakes ktimers, FIFO above the loops (image 6 fix4).
// The driver (drivers/perf/arm_pmuv3.c) arms each counter to interrupt after half its range, whatever the event is
// opened for, and the Cortex-A53's event counters are 32 bits wide (PMUv3 before v8.5). Re-arming them in time took an
// ioctl each, which perf runs through its cross-call even on the caller's own CPU: 25 to 42 us, 80 at most (image 6
// fix5). So every event is opened 64 bits wide instead (config1 bit 0, "long"), where half the range is 200 years:
// - the cycles on the cycle counter, with the user read (config1 bit 1, "rdpmc");
// - each other event on two chained counters, of which only the upper one may interrupt. The driver refuses the user
//   read for such an event, but with the cycles' in the group it opens every counter to user space (PMUSERENR_EL0.ER).
//   The loop reads the lower counter, the event's count modulo 2^32, and takes differences modulo 2^32: right as long
//   as a pass and its spin see fewer than 2^32 events, 1.5 s at two a cycle at 1.4 GHz. The lower count goes on where
//   it was over a switch-out: the driver writes back the whole 64-bit value.
// The A53 has six event counters, so three pairs, and which is which is fixed: the driver gives pairs out in the
// group's order, from counters 0 and 1 on, and the pinned group needs all six or is not on the PMU at all. prof_open
// checks each against the kernel's own count (loop_prof.c check). L1D_CACHE_REFILL and BUS_ACCESS, which fix4 and fix5 had,
// found no place.
//
// Reading a slow pass:
// - cycles per us far under the core's clock (the 10 s line gives it): the core did not run this thread in
//   non-secure EL0, EL1 or EL2 for that long. The PMU does not count in the secure world (firmware), and a
//   switch-out or an interrupt would show in the kernel's trace;
// - a low IPC with many L2 refills or load-miss stall cycles: a memory stall;
// - normal counts, with the time in "send": the driver or the hardware.

#ifndef MILAN_LOOP_PROF_H
#define MILAN_LOOP_PROF_H

#include <stdatomic.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <time.h>

#define PROF_PHASES 6u          // the counter read, four marks, the last phase to the pass's end
#define PROF_EV 4u              // the PMU events, in prof_ev_name's order (cycles first)
#define PROF_RING 256u          // slow passes the ring holds between two of the main thread's reads (10 s)
#define PROF_SLOW_US 60u        // AVB_LOOP_SLOW_US's default
#define PROF_OVER 3u            // the 10 s counts: over the slow threshold, 100 us, 150 us
#define PROF_LINE 640u          // a slow pass's line in PROF_FILE: its buffer (rtc_poll.c)
#define PROF_SAY 190u           // a syslog line's buffer: under busybox syslogd's 256 bytes with its header
#define PROF_FILE "/run/avb/loop-slow.log"
#define PROF_FILE_MAX (16u << 20) // bytes: then it becomes PROF_FILE ".1" (the one before goes) and starts again

enum prof_mode {
	PROF_OFF = 0,           // not opened (yet)
	PROF_RDPMC,             // every counter, read in user space
	PROF_NONE,              // no counters: AVB_LOOP_PROF=0, or they did not open, or cannot be read here (`err`)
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
	unsigned n_ev;                  // counters read: PROF_EV or 0
	uint32_t read_ns;               // one counter read's cost, measured at open
	uint64_t hz;                    // the arch counter's ticks per second
	uint64_t ns_q32;                // ns per tick << 32
	unsigned slow_us;               // AVB_LOOP_SLOW_US
	bool pf_on;                     // AVB_LOOP_PREFETCH (default 1): the prefetch in the spin (loop_prefetch.h)
	unsigned pf_min_us;             // AVB_LOOP_PREFETCH_MIN_US (default 20): only with this much of the spin left
	int64_t over_ns[PROF_OVER];     // slow_us, 100 us, 150 us

	// the loop thread's only
	int fd[PROF_EV];
	void *page;                     // the cycles' perf_event_mmap_page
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

	// written by the loop thread alone (plain load + store), read by the main thread
	_Atomic uint64_t passes;
	_Atomic uint64_t over[PROF_OVER];
	_Atomic uint64_t cycles;        // over every pass and spin with counts, against
	_Atomic uint64_t cycle_ticks;   // the ticks they took: the core's cycles per us
	_Atomic uint64_t drops;         // slow passes the full ring had no room for
	_Atomic uint64_t pf_done;       // prefetches made,
	_Atomic uint64_t pf_skipped;    // and not made: under pf_min_us of the spin left
	_Atomic uint64_t syscalls;      // the loop's system calls but its socket's sendto and recvfrom (prof_syscalls)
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

// Event i's count from `was` to `now`: the cycles 64 bits wide, the others their pair's lower 32.
static inline uint64_t prof_since(unsigned i, uint64_t now, uint64_t was)
{
	return i == 0u ? now - was : (uint32_t)(now - was);
}

// The loop thread: it makes n system calls here that are not its socket's sendto or recvfrom. p NULL: not in busy
// mode, not counted. Every place a loop can make one while it is in busy mode has this beside it.
static inline void prof_syscalls(struct loop_prof *p, unsigned n)
{
	if (p != NULL) {
		atomic_store_explicit(&p->syscalls, atomic_load_explicit(&p->syscalls, memory_order_relaxed) + n,
				      memory_order_relaxed);
	}
}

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
// The cycles only with the counters (PROF_RDPMC).
struct prof_pf {
	uint64_t t;
	uint64_t c;
	bool c_ok;
};
void prof_pf_begin(struct loop_prof *p, struct prof_pf *m);
void prof_pf_end(struct loop_prof *p, const struct prof_pf *m, unsigned lines);

// The loop thread, in an idle wait between two runs of slots: the next pass is recorded without the spin before it.
static inline void prof_idle(struct loop_prof *p)
{
	p->t_end = 0;
	p->c_end_ok = false;
}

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
	uint64_t passes, over[PROF_OVER], cycles, cycle_ticks, pf_done, pf_skipped, syscalls;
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
