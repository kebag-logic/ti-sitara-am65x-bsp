// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// gptp_time.h - gPTP time for the media plane.
//
// AVTP timestamps are gPTP time: the PHC of the AVB interface (the CPTS on the
// PB2), which flexptpd steers onto the grandmaster. Nothing steers the system
// clocks onto it (there is no phc2sys), and reading the PHC is a system call
// into the CPTS, too slow for every slot. So the real-time path reads
// CLOCK_MONOTONIC_RAW (a vDSO read) and maps it onto the PHC with a model
// measured once a second against the PHC itself (PTP_SYS_OFFSET_EXTENDED on
// CLOCK_MONOTONIC_RAW):
//
//     gPTP time = phc_ref + (CLOCK_MONOTONIC_RAW - mono_ref) * rate
//
// Each measurement re-anchors (phc_ref, mono_ref). The rate spans the latest
// measurements (a window of GPTP_RATE_WINDOW seconds), which averages out the
// read uncertainty and flexptpd's steering. A measurement the model missed by
// more than GPTP_STEP_NS is a clock step (flexptpd's first lock, a grandmaster
// change): the window starts over from it. The miss of each measurement, the
// residual, is the media clock's error, which the bridge reports.
//
// The model learns of a step only at its next measurement, up to a second
// later. flexptpd counts each step of the PHC as it makes it, in its block's
// header (gptp_shm.h), and gptp_time_watch() maps that count for the
// real-time path: one page, read-only, at an address that never changes,
// holding flexptpd's block or zeros, which the calibrating thread maps anew
// when flexptpd makes another block or removes it. gptp_phc_steps() is then
// one load, at every slot, with no system call and no lock: the talker sets
// tu from the slot a step comes in (talker.h), and the calibrating thread
// measures the PHC at once (milan_mediad.c).
//
// A step the model detects is not always one of the PHC: a servo that slews at
// hundreds of ppm also leaves the model more than GPTP_STEP_NS behind after a
// second. The model therefore counts apart, as its jumps, the steps that
// flexptpd counted too. The count is part of the model, so gptp_now_jumps()
// gives a time and the jumps in it together: the talker restarts its media
// clock at a jump, whatever its size or direction, and only then (talker.h).
//
// Without a PHC (a veth in the host tests) gPTP time is CLOCK_TAI.

#ifndef MILAN_GPTP_TIME_H
#define MILAN_GPTP_TIME_H

#include <stdatomic.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <time.h>

#include "gptp_shm.h"

#define GPTP_RATE_WINDOW 16             // measurements the rate spans
#define GPTP_STEP_NS 20000              // a miss this large is a step, not drift
#define GPTP_UNRATED_PPM 1000           // before a rate: the oscillators may differ this much (flexptpd: 488 ppm at most)

// The model the real-time path reads.
struct gptp_model {
	int64_t mono_ref;               // CLOCK_MONOTONIC_RAW at the anchor (ns)
	int64_t phc_ref;                // the PHC at the anchor (ns)
	double rate;                    // PHC ns per CLOCK_MONOTONIC_RAW ns
	uint32_t jumps;                 // steps of the PHC, counted by flexptpd, that the model has taken
};

struct gptp_point {
	int64_t mono;
	int64_t phc;
};

struct gptp_time {
	int phc_fd;                     // -1 without a PHC
	int phc_index;

	// The model twice, under a seqcount latch: the writer brings each copy up to date in turn, and a reader
	// takes the one not being written, so it never waits for the writer. The writer is an ordinary thread and
	// can be preempted in the middle; a reader is SCHED_FIFO, and one that spun for it would keep its core
	// from everything below it (the USB controller's interrupt thread, beside the playout).
	_Atomic uint32_t seq;           // the copy readers take: model[seq & 1]
	struct gptp_model model[2];

	// the calibrator's own state, off the real-time path
	struct gptp_point points[GPTP_RATE_WINDOW];
	unsigned n_points;
	unsigned head;
	int64_t residual_ns;            // the last measurement's miss
	int64_t spread_ns;              // its read window (its uncertainty)
	uint32_t steps;                 // steps detected
	uint32_t phc_steps;             // flexptpd's count (gptp_phc_steps) before the last measurement
	bool calibrated;

	// flexptpd's count of the PHC's steps (gptp_time_watch): the page the real-time path reads, at a fixed
	// address, and the block mapped there (its file), 0 for zeros
	const void *step_page;
	uint64_t step_dev, step_ino;
	char step_name[64];
};

// A model with no PHC and no measurement yet: gPTP time is CLOCK_TAI.
void gptp_time_init(struct gptp_time *g);

// Find the interface's PHC (ETHTOOL_GET_TS_INFO) and open it. 0, also when the
// interface has none; -errno when it has one that cannot be opened.
int gptp_time_open(struct gptp_time *g, const char *ifname);
void gptp_time_close(struct gptp_time *g);

// Measure the PHC against CLOCK_MONOTONIC_RAW and update the model; call
// about once a second, off the real-time path. 0, or -errno.
int gptp_time_calibrate(struct gptp_time *g);

// Update the model from one measurement: the PHC read at mono. The part of
// gptp_time_calibrate() after the read, exposed for the tests.
void gptp_time_feed(struct gptp_time *g, int64_t mono, int64_t phc);

// Watch flexptpd's count of the PHC's steps in its block /dev/shm/<name>: a
// page of zeros, then the block's first page if it exists (above). Before the
// real-time path reads gptp_phc_steps(). 0, or -errno.
int gptp_time_watch(struct gptp_time *g, const char *name);

// The calibrating thread, at each tick: the block mapped anew when flexptpd
// made another (it restarted), zeros when it removed it. True when what the
// real-time path reads changed.
bool gptp_time_watch_follow(struct gptp_time *g);

// flexptpd's count of the PHC's steps now: one more as a step begins, one
// more once it is done; 0 with no block, or without gptp_time_watch(). Any
// change, another block's included, is a discontinuity of gPTP time.
static inline uint32_t gptp_phc_steps(const struct gptp_time *g)
{
	if (g->step_page == NULL) {
		return 0;
	}
	const void *word = (const char *)g->step_page + offsetof(struct gptp_shm_block, steps);
	return atomic_load_explicit((const _Atomic uint32_t *)word, memory_order_relaxed);
}

// The clock identity of the system whose flexptpd writes the block on the
// watched page, which milan-ctrld names as the grandmaster while there is none
// (gptp_shm.h). 0 with no block, or while its writer kept it busy for every
// retry.
uint64_t gptp_own_identity(const struct gptp_time *g);

static inline int64_t ts_ns(const struct timespec *ts)
{
	return (int64_t)ts->tv_sec * 1000000000 + ts->tv_nsec;
}

static inline struct timespec ns_ts(int64_t ns)
{
	struct timespec ts = {(time_t)(ns / 1000000000), (long)(ns % 1000000000)};
	return ts;
}

// The rate of the latest model (PHC ns per CLOCK_MONOTONIC_RAW ns), for the calibrating thread itself: copy 0,
// which it wrote last.
static inline double gptp_time_rate(const struct gptp_time *g)
{
	return g->model[0].rate;
}

// The model's gPTP time at a CLOCK_MONOTONIC_RAW reading, and the jumps in it.
static inline int64_t gptp_at_jumps(const struct gptp_time *g, int64_t mono, uint32_t *jumps)
{
	struct gptp_model m;

	// a retry only when the writer moved to the other copy during this read: it never waits for the writer
	for (;;) {
		uint32_t before = atomic_load_explicit(&g->seq, memory_order_acquire);

		m = g->model[before & 1u];
		atomic_thread_fence(memory_order_acquire);

		if (atomic_load_explicit(&g->seq, memory_order_relaxed) == before) {
			break;
		}
	}

	*jumps = m.jumps;
	return m.phc_ref + (int64_t)((double)(mono - m.mono_ref) * m.rate);
}

static inline int64_t gptp_at(const struct gptp_time *g, int64_t mono)
{
	uint32_t jumps;
	return gptp_at_jumps(g, mono, &jumps);
}

// gPTP time now, in ns, and the jumps in it (none without a PHC).
static inline int64_t gptp_now_jumps(const struct gptp_time *g, uint32_t *jumps)
{
	struct timespec ts;

	if (g->phc_fd < 0 || !g->calibrated) {
		clock_gettime(CLOCK_TAI, &ts);
		*jumps = 0;
		return ts_ns(&ts);
	}

	clock_gettime(CLOCK_MONOTONIC_RAW, &ts);
	return gptp_at_jumps(g, ts_ns(&ts), jumps);
}

static inline int64_t gptp_now(const struct gptp_time *g)
{
	uint32_t jumps;
	return gptp_now_jumps(g, &jumps);
}

// Sleep until gPTP time `t` (ns). The wait is measured in gPTP time now and
// slept on CLOCK_MONOTONIC, which no clock step moves: an absolute sleep on a
// clock that gets stepped could last days. It never ends before `t` in gPTP
// time: what the monotonic sleep left of the wait is slept again, its last
// 20 us spun. Only a gPTP time that went back past the whole wait (a step)
// ends it at once, with `t` still ahead. Returns how far ahead `t` was (ns,
// negative when already past), so a caller can tell a time base that jumped.
int64_t gptp_sleep_until(const struct gptp_time *g, int64_t t);

#endif // MILAN_GPTP_TIME_H
