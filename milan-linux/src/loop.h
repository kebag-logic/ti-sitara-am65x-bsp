// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// loop.h - milan-mediad -Z: the talker and the listener as run-to-completion loops, one thread per direction that
// never sleeps while it streams, each polling its own AF_XDP socket's NAPI from its own calls (busy mode, xsk.h).
//
// One `struct loop` per thread, shared with milan-mediad's main thread, which decides the mode (rtc_poll.h
// "socket"): the thread runs as without -Z (LOOP_PENDING) until told LOOP_ON, then sets busy mode on its socket
// itself and spins instead of sleeping; LOOP_OFF takes it back. Its work per slot goes into a histogram the main
// thread reads (loop_stats): the real headroom of a core that reads 100 % busy by design.

#ifndef MILAN_LOOP_H
#define MILAN_LOOP_H

#include <errno.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <sys/syscall.h>
#include <unistd.h>

#include "loop_prof.h"
#include "xsk.h"

enum loop_mode {
	LOOP_PENDING = 0,  // as without -Z, the thread publishes its tid and NAPI id
	LOOP_ON,           // the main thread's checks passed: busy mode and spin
	LOOP_OFF,          // a check failed, or stop: as without -Z for good
};

enum loop_busy {
	LOOP_BUSY_NO = 0,  // the socket is not in busy mode (also: back out of it)
	LOOP_BUSY_YES,     // set, at the NAPI id published
	LOOP_BUSY_FAILED,  // the thread could not set it (xsk_set_busy: errno in `err`)
};

// The loops wake no other thread: what they hand over they store (release), and who takes it looks on its own timer on
// the housekeeping CPU. A wake from a loop waits for the run queue lock of the other thread's CPU, up to 112 us with
// that CPU loaded (image 6 fix5: a 358 us gap on the wire). The timers of the two threads they used to wake:
#define LOOP_PITCH_POLL_MS 50u   // milan-pitch, the gadget's feedback: the talker's servo posts every 50 ms (talker.c)
#define LOOP_FILTER_POLL_MS 10u  // milan-rx-filter, the bindings' memberships and filter (as milan-crf-mcast's)

#define LOOP_BINS 256u    // work per slot, 1 us bins: 0..254 us, the last bin everything from 255 us
#define LOOP_BIN_NS 1000

struct loop {
	const char *name;          // "talker", "listener": for the log
	_Atomic int mode;          // enum loop_mode, written by the main thread
	_Atomic int busy;          // enum loop_busy, written by the loop thread
	_Atomic int err;           // errno of a failed xsk_set_busy
	_Atomic int tid;           // the loop thread's tid, 0 until it runs
	_Atomic unsigned napi_id;  // the NAPI id its socket's queue has, 0 for none (or no AF_XDP socket)
	_Atomic bool published;    // tid and napi_id are final
	// the work per slot, written by the loop thread only (plain load + store, no read-modify-write)
	_Atomic uint64_t passes;   // slots done in busy mode
	_Atomic uint64_t work_max_ns;
	_Atomic uint32_t bins[LOOP_BINS];
	// the listener's CRF input stepped inline (crf_rx.h cfg.loop): the main thread clears `crf_inline` and waits
	// for `crf_busy` 0 before it gives the input its thread back (crf_rx_spawn). Sequentially consistent, both.
	atomic_bool crf_inline;
	atomic_bool crf_busy;
	// each pass's phases and PMU counters, slow passes to a file (loop_prof.h): opened with busy mode
	struct loop_prof prof;
};

// the loop thread, once its socket is bound (xs NULL: none, which the main thread's check refuses)
static inline void loop_publish(struct loop *l, const struct xsk *xs)
{
	atomic_store(&l->tid, (int)syscall(SYS_gettid));
	atomic_store(&l->napi_id, xs != NULL ? xsk_napi_id(xs) : 0u);
	atomic_store(&l->published, true);
}

// the loop thread, at the top of each slot and of each idle wait: takes up the mode the main thread set, and is
// true while the thread runs as a loop (busy mode on its socket). It alone writes `busy`. Going into busy mode it
// opens its PMU counters (prof_open), going out it closes them.
static inline bool loop_follow(struct loop *l, struct xsk *xs)
{
	if (l == NULL) {
		return false;
	}
	int m = atomic_load(&l->mode);
	int b = atomic_load_explicit(&l->busy, memory_order_relaxed);
	if (m == LOOP_ON && b == LOOP_BUSY_NO) {
		errno = 0;
		if (xs != NULL && xsk_set_busy(xs, true) != 0u) {
			prof_open(&l->prof);
			atomic_store(&l->busy, LOOP_BUSY_YES);
			return true;
		}
		atomic_store(&l->err, errno != 0 ? errno : ENODEV);
		atomic_store(&l->busy, LOOP_BUSY_FAILED);
		return false;
	}
	if (m != LOOP_ON && b == LOOP_BUSY_YES) {
		(void)xsk_set_busy(xs, false);
		prof_close(&l->prof);
		atomic_store(&l->busy, LOOP_BUSY_NO);
	}
	return m == LOOP_ON && b == LOOP_BUSY_YES;
}

// the loop thread: its record while it is in busy mode, for prof_syscalls(); NULL otherwise
static inline struct loop_prof *loop_prof_on(struct loop *l)
{
	return l != NULL && atomic_load_explicit(&l->busy, memory_order_relaxed) == LOOP_BUSY_YES ? &l->prof : NULL;
}

// the loop thread: one slot's work, from the end of its spin to the end of its send or receive
static inline void loop_work(struct loop *l, int64_t ns)
{
	if (ns < 0) {
		ns = 0;
	}
	uint64_t b = (uint64_t)ns / LOOP_BIN_NS;
	if (b >= LOOP_BINS) {
		b = LOOP_BINS - 1u;
	}
	_Atomic uint32_t *bin = &l->bins[b];
	atomic_store_explicit(bin, atomic_load_explicit(bin, memory_order_relaxed) + 1u, memory_order_relaxed);
	if ((uint64_t)ns > atomic_load_explicit(&l->work_max_ns, memory_order_relaxed)) {
		atomic_store_explicit(&l->work_max_ns, (uint64_t)ns, memory_order_relaxed);
	}
	atomic_store_explicit(&l->passes, atomic_load_explicit(&l->passes, memory_order_relaxed) + 1u,
			      memory_order_relaxed);
}

// the main thread: the work since the last call, from a copy of the bins it keeps in `prev`
struct loop_snap {
	uint32_t bins[LOOP_BINS];
	uint64_t passes;
};
struct loop_stats {
	uint64_t passes;   // in the interval
	unsigned p50_us;   // upper edge of the bin, so "at most"
	unsigned p999_us;
	uint64_t max_ns;   // since the start
};
static inline void loop_stats(struct loop *l, struct loop_snap *prev, struct loop_stats *s)
{
	uint32_t d[LOOP_BINS];
	uint64_t n = 0;
	for (unsigned i = 0; i < LOOP_BINS; ++i) {
		uint32_t v = atomic_load_explicit(&l->bins[i], memory_order_relaxed);
		d[i] = v - prev->bins[i];
		prev->bins[i] = v;
		n += d[i];
	}
	uint64_t p = atomic_load_explicit(&l->passes, memory_order_relaxed);
	s->passes = p - prev->passes;
	prev->passes = p;
	s->max_ns = atomic_load_explicit(&l->work_max_ns, memory_order_relaxed);
	s->p50_us = s->p999_us = 0;
	uint64_t acc = 0;
	bool half = false;
	for (unsigned i = 0; i < LOOP_BINS && n > 0; ++i) {
		acc += d[i];
		if (!half && acc * 2u >= n) {
			s->p50_us = i + 1u;
			half = true;
		}
		if (acc * 1000u >= n * 999u) {
			s->p999_us = i + 1u;
			break;
		}
	}
}

#endif // MILAN_LOOP_H
